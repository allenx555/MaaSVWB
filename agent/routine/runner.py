from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import logging
import subprocess
from typing import Callable

from routine.config import Plan
from routine.device import Blocked, Cancelled, Transient
from routine.journal import Journal
from runtime.events import emit_event

CODES = {"succeeded": 0, "failed": 1, "partial": 2, "blocked": 3, "cancelled": 130}
LABELS = {"succeeded": "所选项目已完成", "partial": "部分项目未确认", "blocked": "需要人工检查",
          "failed": "执行失败", "cancelled": "已停止"}


def failure_reason(error: Exception) -> str:
    """Keep the cause on one line. Subprocess arguments can contain ADB paths and serials."""
    if isinstance(error, subprocess.CalledProcessError):
        return f"外部命令执行失败（退出码 {error.returncode}）"
    if isinstance(error, subprocess.TimeoutExpired):
        return f"外部命令超时（{error.timeout} 秒）"
    detail = error.strerror if isinstance(error, OSError) and error.strerror else error
    detail = " ".join(str(detail).split())
    if not detail:
        return type(error).__name__
    if isinstance(error, (RuntimeError, ValueError, Blocked)):
        return detail
    return f"{type(error).__name__}（{detail}）"


@dataclass(frozen=True)
class Outcome:
    state: str
    message: str
    reason: str
    frame: int = 0


class RoutineRunner:
    """A host owns one run. Its single synchronous callback only computes business results."""
    def __init__(self, plan: Plan, journal: Journal, stopped: Callable[[], bool], *, replay: bool = False):
        self.plan = plan
        self.journal = journal
        self.stopped = stopped
        self.replay = replay
        self.seq = 0
        self.task_id: int | None = None
        self.results: dict[str, Outcome] = {}
        self.state: str | None = None
        self.reason = ""
        self.missions: dict = {}
        self.matches: list[dict] = []
        self.finished = False
        self.retryable = False
        self.retries: list[str] = []
        self._executing = False
        self.event("run_started", "开始离线回放" if replay else "开始执行计划", plan=asdict(plan))

    def event(self, name: str, message: str, **details) -> None:
        self.seq += 1
        emit_event(name, message, protocol=1, run_id=self.journal.run_id, seq=self.seq,
                   timestamp=datetime.now(timezone.utc).isoformat(), task_id=self.task_id,
                   replay=self.replay, platform=self.journal.platform, region=self.journal.region, **details)

    def record(self, name: str, outcome: Outcome) -> None:
        self.results[name] = outcome
        self.journal.item(name, outcome.state, asdict(outcome))
        self.event("item_finished", outcome.message, item_id=name, state=outcome.state,
                   reason=outcome.reason, frame=outcome.frame)

    def execute(self, handlers: dict[str, Callable[[], Outcome]], check: Callable[[], None],
                finish: Callable[[], None], *, recover: Callable[[], bool] | None = None,
                select_next: Callable[[tuple[str, ...]], str] | None = None) -> bool:
        if self._executing or self.finished:
            return False
        self._executing = True
        active = ""
        failure: Outcome | None = None
        try:
            pending = list(self.plan.tasks)
            while pending:
                check()
                if select_next is None:
                    name = pending.pop(0)
                else:
                    name = select_next(tuple(pending))
                    check()
                    pending.remove(name)
                # A completed action can also satisfy a later item in this queue.
                if name in self.results and self.results[name].state == "succeeded":
                    continue
                active = name
                self.journal.item(name, "running", {})
                self.event("item_started", f"正在执行 {name}", item_id=name, state="running")
                result = handlers[name]()
                self.record(name, result)
                active = ""
                if result.state in ("succeeded", "partial"):
                    continue
                failure = failure or result
                if (recover is not None and result.state in ("failed", "blocked")
                        and any(key not in self.results for key in pending)):
                    check()
                    if recover():
                        continue
                self.state, self.reason = result.state, result.message
                return False
            check()
            finish()
            check()
            if failure:
                self.state, self.reason = failure.state, failure.message
            else:
                self.state = "partial" if any(r.state == "partial" for r in self.results.values()) else "succeeded"
        except (Blocked, Cancelled) as error:
            # A later disconnect must not retry an earlier failed task.
            self.retryable = isinstance(error, Transient) and failure is None
            self.state = "cancelled" if isinstance(error, Cancelled) else "blocked"
            self.reason = str(error) or LABELS[self.state]
        except Exception as error:
            logging.exception("执行计划异常")
            self.state, self.reason = "failed", failure_reason(error)
        if active and self.state:
            self.record(active, Outcome(self.state, self.reason, self.state))
        return self.state == "succeeded"

    def begin_retry(self) -> None:
        """Reuse the slot and account, retaining evidence for completed items."""
        if self.finished or not self.retryable or any(r.state == "partial" for r in self.results.values()):
            raise Blocked("执行结果需要人工核对，未补跑")
        self.journal.check_retry()
        self.retries.append(self.reason)
        self.results = {name: item for name, item in self.results.items() if item.state == "succeeded"}
        self.retryable = self._executing = False
        self.state, self.reason, self.task_id = None, "", None
        self.event("schedule_retry", f"开始第 {len(self.retries)} 次补跑", attempt=len(self.retries))

    def finish(self, framework_ok: bool, *, cancelled: bool = False, error: str = "") -> int:
        if self.finished:
            return CODES[self.state or "failed"]
        # A safety guard may revoke the lease before a late stop file arrives.
        if self.state != "blocked":
            if cancelled or self.stopped():
                self.state, self.reason = "cancelled", LABELS["cancelled"]
            elif error:
                if self.state == "failed" and self.reason and self.reason != error:
                    error = f"{self.reason} · {error}"
                self.state, self.reason = "failed", error
            elif self.state is None or (self.state == "succeeded" and not framework_ok):
                self.state = "failed"
                self.reason = "执行计划未返回任务结果" if framework_ok else "Maa 任务未成功，请检查本地日志"
        state = self.state
        for name in self.plan.tasks:
            if name not in self.results:
                self.record(name, Outcome("skipped", "未执行", state))
        self.results = {name: self.results[name] for name in self.plan.tasks}
        message = LABELS[state]
        if len(self.results) > 1 and state != "succeeded":
            counts = Counter(item.state for item in self.results.values())
            labels = {"succeeded": "已核实", "partial": "未确认", "blocked": "受阻",
                      "failed": "失败", "skipped": "未执行", "cancelled": "停止"}
            message += " · " + "，".join(f"{label} {counts[key]}" for key, label in labels.items() if counts[key])
        if self.reason and LABELS[state] != self.reason:
            message += " · " + self.reason
        result: dict = dict(state=state, reason=self.reason, mission_summary=self.missions, matches=self.matches,
                            items={name: asdict(value) for name, value in self.results.items()})
        if self.journal.trigger:
            result.update(retry_count=len(self.retries), retry_reasons=self.retries)
        self.journal.finish(state, result, export=not self.replay)
        self.finished = True
        self.event("run_finished", message, **result)
        return CODES[state]
