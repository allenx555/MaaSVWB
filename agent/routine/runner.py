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
from runtime.i18n import message_fields, tr

CODES = {"succeeded": 0, "failed": 1, "partial": 2, "blocked": 3, "cancelled": 130}


def result_label(state: str) -> str:
    return tr(f"run.result.{state}")


def failure_reason(error: Exception) -> str:
    """Keep the cause on one line. Subprocess arguments can contain ADB paths and serials."""
    if isinstance(error, subprocess.CalledProcessError):
        return tr("runner.subprocessCode", error.returncode)
    if isinstance(error, subprocess.TimeoutExpired):
        return tr("runner.subprocessTimeout", error.timeout)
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

    def details(self) -> dict:
        return {**asdict(self), **message_fields(self.message)}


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
        self.event("run_started", tr("run.replay") if replay else tr("run.started"), plan=asdict(plan))

    def event(self, name: str, message: str, **details) -> None:
        self.seq += 1
        emit_event(name, message, protocol=1, run_id=self.journal.run_id, seq=self.seq,
                   timestamp=datetime.now(timezone.utc).isoformat(), task_id=self.task_id,
                   replay=self.replay, platform=self.journal.platform, region=self.journal.region, **details)

    def record(self, name: str, outcome: Outcome) -> None:
        self.results[name] = outcome
        self.journal.item(name, outcome.state, outcome.details())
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
        returning_for: Outcome | None = None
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
                self.event("item_started", tr("run.itemStarted", name), item_id=name, state="running")
                result = handlers[name]()
                self.record(name, result)
                active = ""
                if result.state in ("succeeded", "partial"):
                    continue
                failure = failure or result
                if (recover is not None and result.state in ("failed", "blocked")
                        and any(key not in self.results for key in pending)):
                    returning_for = result
                    check()
                    recovered = recover()
                    returning_for = None
                    if recovered:
                        continue
                self.state, self.reason = result.state, result.message
                return False
            check()
            returning_for = failure if self.plan.finish == "home" else None
            finish()
            returning_for = None
            check()
            if failure:
                self.state, self.reason = failure.state, failure.message
            else:
                self.state = "partial" if any(r.state == "partial" for r in self.results.values()) else "succeeded"
        except (Blocked, Cancelled) as error:
            # A later disconnect must not retry an earlier failed task.
            self.retryable = isinstance(error, Transient) and failure is None
            self.state = "cancelled" if isinstance(error, Cancelled) else "blocked"
            self.reason = str(error) or result_label(self.state)
        except Exception as error:
            logging.exception(tr("runner.dailyExecutionError"))
            self.state, self.reason = "failed", failure_reason(error)
        # Only a failed return belongs to the preceding item. Keep the stop
        # state and exit code, and never attach this context to the next task.
        if returning_for and self.state in ("blocked", "failed"):
            self.reason = tr("run.returnHomeFailed", returning_for.message, self.reason)
        if active and self.state:
            self.record(active, Outcome(self.state, self.reason, self.state))
        return self.state == "succeeded"

    def begin_retry(self) -> None:
        """Retry within the same scheduled run, retaining completed items."""
        if self.finished or not self.retryable or any(r.state == "partial" for r in self.results.values()):
            raise Blocked(tr("runner.manualReviewRequiredNoRetry"))
        self.journal.check_retry()
        self.retries.append(self.reason)
        self.results = {name: item for name, item in self.results.items() if item.state == "succeeded"}
        self.retryable = self._executing = False
        self.state, self.reason, self.task_id = None, "", None
        self.event("schedule_retry", tr("run.retry", len(self.retries)), attempt=len(self.retries))

    def finish(self, framework_ok: bool, *, cancelled: bool = False, error: str = "") -> int:
        if self.finished:
            return CODES[self.state or "failed"]
        # A safety guard may revoke the lease before a late stop file arrives.
        if self.state != "blocked":
            if cancelled or self.stopped():
                self.state, self.reason = "cancelled", result_label("cancelled")
            elif error:
                if self.state == "failed" and self.reason and self.reason != error:
                    error = f"{self.reason} · {error}"
                self.state, self.reason = "failed", error
            elif self.state is None or (self.state == "succeeded" and not framework_ok):
                self.state = "failed"
                self.reason = tr("runner.planNoResult") if framework_ok else tr("runner.maaFailure")
        state = self.state
        for name in self.plan.tasks:
            if name not in self.results:
                self.record(name, Outcome("skipped", tr("status.skipped"), state))
        self.results = {name: self.results[name] for name in self.plan.tasks}
        message = result_label(state)
        if len(self.results) > 1 and state != "succeeded":
            counts = Counter(item.state for item in self.results.values())
            labels = {"succeeded": tr("status.succeeded"), "partial": tr("status.partial"), "blocked": tr("run.blocked"),
                      "failed": tr("run.failed"), "skipped": tr("status.skipped"), "cancelled": tr("run.stopped")}
            message += " · " + tr("run.separator").join(f"{label} {counts[key]}" for key, label in labels.items() if counts[key])
        if self.reason and result_label(state) != self.reason:
            message += " · " + self.reason
        result: dict = dict(state=state, reason=self.reason, mission_summary=self.missions, matches=self.matches,
                            items={name: value.details() for name, value in self.results.items()})
        if self.journal.trigger:
            result.update(retry_count=len(self.retries), retry_reasons=self.retries)
        self.journal.finish(state, result, export=not self.replay)
        self.finished = True
        self.event("run_finished", message, **result)
        return CODES[state]
