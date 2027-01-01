from __future__ import annotations

import json
from typing import Any

from maa.context import ContextEventSink
from maa.tasker import TaskerEventSink

from runtime.i18n import locale_fields, message_fields, tr


EVENT_PREFIX = "@maasvwb-event "


def emit_event(event: str, message: str, **details: Any) -> None:
    level = {"failed": "error", "blocked": "warning", "partial": "warning",
             "succeeded": "success"}.get(str(details.get("state")), "info")
    payload = {"event": event, "message": message, "level": level, **message_fields(message),
               **locale_fields(), **details}
    print(EVENT_PREFIX + json.dumps(payload, ensure_ascii=False), flush=True)


def emit_deck_update(
    remaining: dict[str, int],
    name_map: dict[str, str],
    **metadata: Any,
) -> None:
    entries = [
        {"card_id": cid, "name": name_map.get(cid, cid), "remaining": count}
        for cid, count in sorted(remaining.items())
    ]
    # Named lower bounds are not additive when one loss has many candidates.
    total = metadata.pop("deck_total", sum(remaining.values()))
    emit_event("deck_update", tr("runner.estimatedDeckSize", total), entries=entries, total=total, **metadata)


class JsonTaskEventSink(TaskerEventSink):
    def on_raw_notification(self, _tasker, msg: str, details: dict[str, Any]) -> None:
        if not msg.startswith("Tasker.Task."):
            return
        state = msg.rsplit(".", 1)[-1].lower()
        entry = details.get("entry", "")
        labels = {
            "starting": tr("runner.maaTaskStarted"),
            "succeeded": tr("runner.maaTaskCompleted"),
            "failed": tr("runner.maaTaskFailed"),
        }
        emit_event("maa_task", labels.get(state, msg), state=state, name=entry)


class JsonContextEventSink(ContextEventSink):
    def on_raw_notification(self, _context, msg: str, details: dict[str, Any]) -> None:
        if not (
            msg.startswith("Node.PipelineNode.")
            or msg.startswith("Node.WaitFreezes.")
        ):
            return
        state = msg.rsplit(".", 1)[-1].lower()
        name = details.get("name", "")
        emit_event("maa_node", f"{name}: {state}", state=state, name=name)
