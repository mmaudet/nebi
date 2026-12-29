"""Safety precheck run before every command, top-level and nested (see spec_model.MotionKind).

Rules:
  * body / stunt commands are refused while the emergency stop is on (except `mode manual`): no option overrides that, a
    person releases it;
  * body / stunt commands are refused while the robot reports being carried, and the refusal says why; only
    `--ignore-carried` overrides that (`--force` never does);
  * when the carried state is unknown body moves get a warning, stunts are refused unless `--ignore-carried`.
    The robot link itself has no lift/carry signal, so the state is unknown unless an extension registered a
    CarriedStateProvider (agent/extensions.py) that tells it. nebi's own source (`nebi up --carried-source`,
    carried_source.py) only locks: it says that the robot is carried, or that the state is unknown, never that it is
    free, so turning it on adds refusals and takes none away;
  * gimbal / express / rest commands are never blocked by the carried check;
  * `drive` / `move` are speed-capped when a person is close ahead (the precheck sets `_speed_cap`, the
    handlers apply it); people come from an extension's PeopleProvider.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, NamedTuple

from nebi.exceptions import NebiError, NebiRobotPausedError
from nebi_cli import spec as S
from nebi_cli.errors import AgentError
from nebi_cli.util import num, warn_once

if TYPE_CHECKING:
    from collections.abc import Callable

    from nebi.client import AsyncNebiClient
    from nebi_cli.extensions import AgentHooks

logger = logging.getLogger(__name__)

CARRY_CHECKED = ("body", "stunt")
PEOPLE_SPEED_CAP = 0.3  # max stick deflection for drive/move with a person close ahead
PEOPLE_CLOSE_M = 1.2
PEOPLE_AHEAD = ("ahead", "front-left", "front-right")
CARRIED_TIMEOUT_S = 1.0
NO_COMMAND_RELEASES_IT = "No command releases it."
NO_CARRIED_SOURCE = (
    "no carried-state source (the robot link reports no lift/carry signal; an installed extension can provide one, or "
    "`nebi up --carried-source` turns on nebi's own, see `nebi status`)"
)


def paused_error(err: NebiError) -> AgentError:
    """A refusal for the emergency stop (`NebiRobotPausedError`, code `ROBOT_PAUSED`), as the `nebi` command gives it: nebi-lib's
    message and hint, and that no command releases the stop. The only place where this is said, so that `nebi sit` (refused by
    nebi-lib) and `nebi drive` (refused by the precheck) read alike."""
    hint = f"{err.hint} {NO_COMMAND_RELEASES_IT}" if err.hint else NO_COMMAND_RELEASES_IT
    return AgentError(err.code, err.message, hint=hint, exit_code=S.EXIT_SAFETY)


def robot_paused(refused: str) -> AgentError:
    """The refusal of a command that `refused` says: the precheck's, or a command that ends the link."""
    return paused_error(NebiRobotPausedError(refused))


class SpeedCap(NamedTuple):
    limit: float
    reason: str


class SafetyGate:
    def __init__(self, hooks: AgentHooks, client: Callable[[], AsyncNebiClient | None]) -> None:
        self._hooks = hooks
        self._client = client

    async def carried_state(self) -> tuple[bool | None, str]:
        """(True/False, source) from the extension provider, or (None, why) when it cannot be determined."""
        provider = self._hooks.carried
        if provider is None:
            return None, NO_CARRIED_SOURCE
        try:
            return await asyncio.wait_for(provider.carried_state(), CARRIED_TIMEOUT_S)
        except Exception as exc:  # a broken/slow provider means "unknown", never a crash
            logger.debug("carried-state provider failed", exc_info=True)
            return None, f"carried-state source failed ({type(exc).__name__})"

    async def people_now(self, timeout: float = 0.6) -> list[dict[str, Any]]:
        """People/pets from the extension provider ([] when none is registered or it fails)."""
        provider = self._hooks.people
        if provider is None:
            return []
        try:
            return [p for p in await asyncio.wait_for(provider.people(), timeout) if isinstance(p, dict)]
        except Exception:  # nobody known to be around
            logger.debug("people provider failed", exc_info=True)
            return []

    async def precheck(self, command: str, a: dict[str, Any], *, kind: str | None = None) -> None:
        """Raise ROBOT_PAUSED / BEING_CARRIED / CARRIED_UNKNOWN per the rules above; add warnings and `_speed_cap` to `a`."""
        spec = S.COMMANDS_BY_NAME.get(command)
        if kind is None:
            kind = spec.motion_kind if spec else ""
        if kind not in CARRY_CHECKED:
            return
        if command == "move" and not any(float(a.get(k) or 0.0) for k in ("forward", "strafe", "yaw")):
            return  # gimbal-only move
        client = self._client()
        ends_a_mission = command == "mode" and a.get("mode") == "manual"  # what the robot does by itself may go on after Resume
        if client is not None and client.motion.may_be_paused and not ends_a_mission:
            raise robot_paused("move")
        warnings: list[str] = a.setdefault("_warnings", [])
        ignore = bool(a.get("ignore_carried"))
        carried, why = await self.carried_state()
        if carried:
            if not ignore:
                raise AgentError(
                    "BEING_CARRIED",
                    f"Refusing to move: the robot is being carried / held in the air ({why}).",
                    hint="Wait until it is put down (`nebi wait --for put_down` when available). Only if a human is holding it on "
                    "purpose, re-run with --ignore-carried (--force does not override this).",
                    exit_code=S.EXIT_SAFETY,
                )
            warn_once(warnings, f"Robot reports being carried ({why}); moving anyway because of --ignore-carried.")
        elif carried is None:
            if kind == "stunt" and not ignore:
                raise AgentError(
                    "CARRIED_UNKNOWN",
                    f"Refusing `{command}`: cannot tell whether the robot is being held ({why}).",
                    hint="Re-run with --ignore-carried if you can see the robot is on the floor (a carried-state "
                    "source comes from an installed extension, or from `nebi up --carried-source`, which only tells when the "
                    "robot is carried; see `nebi status`).",
                    exit_code=S.EXIT_SAFETY,
                )
            warn_once(warnings, f"carried-check unavailable: {why}")
        if command in ("drive", "move"):
            close = [
                p for p in await self.people_now()
                if num(p.get("distance_m"), 9.0) < PEOPLE_CLOSE_M and p.get("direction") in PEOPLE_AHEAD
            ]
            if close:
                p = close[0]
                a["_speed_cap"] = SpeedCap(PEOPLE_SPEED_CAP, f"A {p.get('type', 'person')} is {p.get('distance_m')} m {p.get('direction')}")
