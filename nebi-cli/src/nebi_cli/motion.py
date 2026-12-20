"""Motion gate: the motion lock, motion epochs and the bounded joystick hold every moving command uses.

  * `lock` serialises commands that drive the joystick or the firmware motion player.
  * `epoch` is bumped by every new motion and by `stop`; a running hold notices the change and returns
    "stopped" (that is how `nebi stop` from another CLI process preempts a drive).
  * Every hold ends with all sticks at neutral (`neutral()`), whatever happens.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from nebi_cli.errors import STANDING, AgentError
from nebi_cli.spec_model import EXIT_FAILED, EXIT_SAFETY

if TYPE_CHECKING:
    from nebi.client import AsyncNebiClient

logger = logging.getLogger(__name__)

HOLD_TICK_S = 0.04  # joystick re-send period while holding axes (well inside the motion domain's AXIS_TTL)


def done_after(seconds: float) -> Callable[[float], str | None]:
    """`until` callback for MotionGate.hold_axes: stop with "done" after a fixed time."""
    return lambda el: "done" if el >= seconds else None


def neutral(c: AsyncNebiClient) -> None:
    """Centre all sticks (latched state too, so nothing resumes after a reconnect). Never raises."""
    try:
        c.motion.neutral()
    except Exception:  # called from finally blocks; a dead link must not mask the original outcome
        logger.debug("neutral() failed", exc_info=True)


def require_mobile(c: AsyncNebiClient, force: bool, warnings: list[str]) -> None:
    """Refuse locomotion while charging-locked or (unless --force) not standing; warn about autonomous modes."""
    t = c.telemetry
    if t.charging and t.is_locked:
        raise AgentError(
            "ROBOT_CHARGING_LOCKED",
            "Locomotion is locked while the USB-C charging cable is plugged in.",
            hint="Unplug the charging cable (or `nebi undock` if on the dock), then `nebi stand`.",
            exit_code=EXIT_SAFETY,
        )
    if t.posture_name not in STANDING and not force:
        raise AgentError(
            "NOT_STANDING",
            f"Robot is {t.posture_name}, it must be standing/balancing to move.",
            hint="Run `nebi stand` first.",
            exit_code=EXIT_FAILED,
        )
    if t.sub_mode_name not in ("MANUAL", "EGO_INTERACTION") or t.mission_name not in ("CAMERA", "IDLE"):
        warnings.append(
            f"Robot is in {t.mission_name}/{t.sub_mode_name}; manual driving may be overridden. "
            "Run `nebi mode manual` (or `nebi unfollow`) for full manual control."
        )


class MotionGate:
    """Motion lock + epochs, shared by every command that moves the robot."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self._epoch = 0

    @property
    def epoch(self) -> int:
        return self._epoch

    def new_epoch(self) -> int:
        """Start a new motion (or stop): any hold running under an older epoch ends with "stopped"."""
        self._epoch += 1
        return self._epoch

    def is_current(self, epoch: int) -> bool:
        return self._epoch == epoch

    async def hold_axes(
        self,
        c: AsyncNebiClient,
        axes: dict[str, float],
        *,
        epoch: int,
        until: Callable[[float], str | None],
        max_s: float,
    ) -> tuple[str, float]:
        """Hold joystick axes (lx/ly/rx/ry/roll/height) until `until(elapsed)` returns a stop reason, a newer
        epoch, or max_s. Returns (reason, elapsed); the sticks are neutral afterwards in every case."""
        t0 = time.monotonic()
        reason = "timeout"
        try:
            while True:
                el = time.monotonic() - t0
                if self._epoch != epoch or c.motion.may_be_paused:  # an emergency stop ends it: Resume must not set it going again
                    reason = "stopped"
                    break
                if not c.connected:
                    reason = "link_lost"
                    break
                r = until(el)
                if r:
                    reason = r
                    break
                if el >= max_s:
                    reason = "timeout"
                    break
                c.motion.set_axes(lx=axes.get("lx"), ly=axes.get("ly"), rx=axes.get("rx"), ry=axes.get("ry"),
                                  roll=axes.get("roll"), height=axes.get("height"))
                await asyncio.sleep(HOLD_TICK_S)
        finally:
            neutral(c)
        return reason, time.monotonic() - t0
