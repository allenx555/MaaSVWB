"""One calendar occurrence owns one journal, including any delayed attempts."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import time

from routine.device import Blocked, Cancelled, DeviceLease, Transient, device_lock
from routine.notifications import report
from routine.runner import RoutineRunner, failure_reason
from routine.schedule import Schedule


def _check_schedule(schedule: Schedule, run: RoutineRunner, *, ahead: int = 0) -> None:
    if run.stopped():
        raise Cancelled()
    run.journal.check_retry()
    try:
        current = Schedule.load(run.journal.folder, schedule.id)
    except (OSError, ValueError) as error:
        raise Blocked("计划已删除或不可读，取消本次执行") from error
    if current != schedule or not current.enabled:
        raise Blocked("计划已停用或修改，取消本次执行")
    now = datetime.now(timezone.utc) + timedelta(minutes=ahead)
    if schedule.trigger(now) != run.journal.trigger:
        raise Blocked("超出本次计划窗口，取消执行")


def _wait(schedule: Schedule, run: RoutineRunner) -> None:
    minutes = schedule.retry_delay_minutes
    _check_schedule(schedule, run, ahead=minutes)
    run.event("schedule_wait", f"{run.reason}，{minutes} 分钟后补跑", delay_minutes=minutes)
    until = time.monotonic() + minutes * 60
    while (left := until - time.monotonic()) > 0:
        time.sleep(min(1, left))
        _check_schedule(schedule, run)


def _run_slot(schedule: Schedule, run: RoutineRunner, attempt: Callable[[DeviceLease], int]) -> int:
    for number in range(schedule.retry_count + 1):
        if number:
            _wait(schedule, run)  # Only the slot journal survives between attempts.
            _check_schedule(schedule, run)
            run.begin_retry()
        if run.stopped():
            raise Cancelled()
        try:
            with device_lock(run.journal.folder, schedule.serial) as lease:
                # Initial registration can race with a disable while the
                # journal or device lock is being acquired, just like a retry.
                _check_schedule(schedule, run)
                run.journal.recover_interrupted()
                try:
                    code = attempt(lease)
                except Transient:
                    run.retryable = True
                    raise
                finally:
                    # Stop lending before dropping the account, then let the
                    # outer context release the device for manual takeover.
                    try:
                        lease.close()
                    finally:
                        run.journal.release_account(retry=run.retryable and number < schedule.retry_count)
                if code == 130 or run.stopped():
                    raise Cancelled()
                if not run.retryable:
                    return run.finish(code == 0)
        except Transient as error:
            run.state, run.reason, run.retryable = "blocked", str(error), True
        if (run.journal.action_started or any(item.state == "partial" for item in run.results.values())):
            break
    return run.finish(False)


def execute_slot(schedule: Schedule, run: RoutineRunner, attempt: Callable[[DeviceLease], int]) -> int:
    try:
        run.journal.reserve_trigger()
    except Blocked as error:
        # Disabled, late and duplicate triggers must not replace a real result.
        run.state, run.reason = "blocked", str(error)
        return run.finish(False)

    try:
        code = _run_slot(schedule, run, attempt)
    except (Cancelled, KeyboardInterrupt):
        code = run.finish(False, cancelled=True)
    except Blocked as error:
        run.state, run.reason, run.retryable = "blocked", str(error), False
        code = run.finish(False)
    except Exception as error:
        code = run.finish(False, error=failure_reason(error))
    report(schedule, run)
    return code
