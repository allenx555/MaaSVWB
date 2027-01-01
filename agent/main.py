import os
import sys
from pathlib import Path

from runtime.i18n import DEFAULT, configure, select_game, tr


def configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def main():
    configure_utf8_stdio()
    configure(os.environ.get("MAASVWB_UI_LOCALE"))
    try:
        select_game(os.environ.get("MAASVWB_GAME_LOCALE", DEFAULT))
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    if sys.argv[1:] == ["--self-check"]:
        from runtime.paths import resolve_project_root
        from runtime.self_check import check_runtime
        check_runtime(resolve_project_root(), "agent")
        return 0
    if len(sys.argv) < 2:
        print(tr("runner.usageMaasvwbAgentSocketId"))
        print(tr("runner.maaframeworkClientSuppliesSocketId"))
        return 1

    from maa.agent.agent_server import AgentServer
    from maa.tasker import Tasker

    from actions.registry import ACTIONS

    project_root = (
        Path(sys.executable).resolve().parent.parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parents[1]
    )
    Tasker.set_log_dir(project_root / "debug")
    for name, action in ACTIONS.items():
        AgentServer.custom_action(name)(action)

    socket_id = sys.argv[-1]

    AgentServer.start_up(socket_id)
    AgentServer.join()
    AgentServer.shut_down()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
