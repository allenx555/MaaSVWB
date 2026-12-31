"""One action list for AgentServer, local Resource and packaged self-check."""
from maa.custom_action import CustomAction
from actions.device_action import DeviceAction
from routine.device import DeviceLease

from actions.execute_dungeon import ExecuteDungeon
from actions.execute_liquefy import ExecuteLiquefy
from actions.execute_routine import ExecuteRoutine
from actions.execute_solution import ExecuteSolution
from actions.execute_tracker import ExecuteDeckTracker
from routine.runner import RoutineRunner

ACTIONS: dict[str, type[CustomAction]] = {
    "ExecuteSolution": ExecuteSolution,
    "ExecuteDungeon": ExecuteDungeon,
    "ExecuteLiquefy": ExecuteLiquefy,
    "ExecuteDeckTracker": ExecuteDeckTracker,
    "ExecuteRoutine": ExecuteRoutine,
}


def instances(run: RoutineRunner | None = None, *, lease: DeviceLease | None = None) -> dict[str, CustomAction]:
    actions = {name: ExecuteRoutine(run) if action is ExecuteRoutine else action()
               for name, action in ACTIONS.items()}
    for instance in actions.values():
        if isinstance(instance, DeviceAction):
            instance.lease = lease
    return actions
