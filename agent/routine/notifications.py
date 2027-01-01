"""Local scheduled results. Never send screen contents or device identifiers."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import subprocess

from routine.runner import RoutineRunner, result_label
from routine.schedule import Schedule, Trigger
from runtime.i18n import tr


# Static script and an environment variable keep all runtime data out of code.
_BALLOON = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
$icon = New-Object System.Windows.Forms.NotifyIcon
try {
    $icon.Icon = [System.Drawing.SystemIcons]::Information
    $icon.Visible = $true
    $icon.ShowBalloonTip(5000, 'MaaSVWB', $env:MAASVWB_NOTICE, [System.Windows.Forms.ToolTipIcon]::Info)
    Start-Sleep -Seconds 6
} finally {
    $icon.Dispose()
}
"""


def notify_windows(message: str) -> None:
    if os.name != "nt":
        raise OSError("Windows notification unavailable")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    subprocess.run(
        [str(shell), "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", _BALLOON],
        env={**os.environ, "MAASVWB_NOTICE": message}, check=True, timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _slot_time(schedule: Schedule, trigger: Trigger | None) -> str:
    # Show the original slot even if a long run or a retry finishes much later.
    if trigger is not None:
        try:
            at = datetime.fromisoformat(trigger.scheduled_for)
            if at.tzinfo is not None:
                return at.astimezone(schedule.zone).strftime("%H:%M")
        except (ValueError, OverflowError):
            pass
    return f"{schedule.hour:02}:{schedule.minute:02}"


def report(schedule: Schedule, run: RoutineRunner) -> None:
    """Best effort only. The full result has already been written atomically."""
    done = sum(item.state == "succeeded" for item in run.results.values())
    label = result_label(run.state or "failed")
    slot = _slot_time(schedule, run.journal.trigger)
    summary = tr("notification.summary", slot, label, done, len(run.results))
    if run.state == "blocked":
        # Only use fixed descriptions on the lock screen, never raw error text.
        if run.retryable:
            summary += tr("runner.checkDeviceConnectionWhetherBusy")
        elif "登录" in run.reason or "验证" in run.reason:
            summary += tr("runner.checkLoginVerificationPrompts")
    if run.retries:
        summary += tr("runner.retries", len(run.retries))
    finished = datetime.now(timezone.utc).isoformat()
    if schedule.notify_result:
        try:
            notify_windows(summary)
        except (OSError, subprocess.SubprocessError, KeyError):
            logging.warning(tr("runner.couldNotRequestWindowsNotification"))
            summary += tr("runner.notificationRequestFailed")
    try:
        directory = run.journal.folder / "schedule-results"
        directory.mkdir(exist_ok=True)
        temporary = directory / f"{run.journal.run_id}.tmp"
        data = dict(run_id=run.journal.run_id, finished=finished, summary=summary, state=run.state,
                    retry_count=len(run.retries))
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temporary.replace(directory / f"{schedule.id}.json")
    except OSError:
        logging.warning(tr("runner.couldNotSaveScheduleSummary"))
