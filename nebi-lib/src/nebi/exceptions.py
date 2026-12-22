"""Structured error hierarchy for `nebi` across BLE, Split-Socket Wi-Fi, UCP, Zenoh, and Provisioning."""

from __future__ import annotations

import asyncio
from typing import Any

# Python 3.10: asyncio.TimeoutError is its own class (merged into the builtin TimeoutError in 3.11). Timeouts
# derive from both so `except asyncio.TimeoutError` and `except TimeoutError` catch them on every version.
_TIMEOUT_BASES: tuple[type[BaseException], ...] = (
    (TimeoutError,) if asyncio.TimeoutError is TimeoutError else (TimeoutError, asyncio.TimeoutError)
)


class NebiError(Exception):
    """Base structured exception carrying machine-readable error code, connection stage, and recovery hint."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        stage: str = "unknown",
        recoverable: bool = True,
        hint: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.stage = stage
        self.recoverable = recoverable
        self.hint = hint
        self.details: dict[str, Any] = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "stage": self.stage,
            "recoverable": self.recoverable,
            "hint": self.hint,
            "details": self.details,
        }


class NebiNotConnectedError(NebiError, RuntimeError):
    """Raised when an operation requires an active robot session, or when the session is disconnected.

    Also a `RuntimeError` so code written against the old bare `RuntimeError("... is not open")` keeps working.
    """

    def __init__(
        self,
        message: str = "Robot client is not connected.",
        *,
        stage: str = "disconnected",
        hint: str = "Connect first: Home Wi-Fi LAN IP, Nebi's SoftAP, BLE bootstrap (needed after every power-on), or the Simulator.",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            "NOT_CONNECTED",
            message,
            stage=stage,
            recoverable=True,
            hint=hint,
            details=details,
        )


class NebiFollowUnavailableError(NebiError):
    """Raised when something asks for Follow (camera sub-mode 2) or for a retired `CameraSubMode.FOLLOW_*` name.

    Code `FOLLOW_NOT_AVAILABLE`. Follow drives the robot, and nobody has checked it on a robot, so nebi does not offer it
    yet. `retired_name` is the old name that was asked for, if any: nebi numbered the camera sub-modes differently
    from the robot's reference (https://github.com/Mondo-Robotics/Beni-SDK) before, and the message then says so.
    """

    def __init__(self, retired_name: str | None = None, *, hint: str | None = None) -> None:
        message = "Follow is not available yet: it drives the robot, and nobody has checked it on a robot."
        if retired_name:
            message = (
                f"CameraSubMode.{retired_name} is retired: nebi's old numbering of the camera sub-modes was not the robot's "
                f"(on the robot, 1 is Spotlight and 2 is Follow). {message}"
            )
        default_hint = (
            "Use CameraSubMode.SPOTLIGHT to keep a target in frame (the camera follows it, the robot does not), "
            "or CameraSubMode.MANUAL."
        )
        super().__init__(
            "FOLLOW_NOT_AVAILABLE",
            message,
            recoverable=False,
            hint=default_hint if hint is None else hint,
            details={"retired_name": retired_name} if retired_name else None,
        )


class NebiRobotPausedError(NebiError):
    """Raised for a request that moves the robot while an emergency stop holds (code `ROBOT_PAUSED`).

    `refused` says what was asked, as a verb phrase ("stand up", "fold", "move"). The message and the hint are written here
    and nowhere else: the cockpit gives them as they are, and the `nebi` command adds that no command releases the stop. Only
    a person releases it, with Resume.
    """

    def __init__(self, refused: str) -> None:
        super().__init__(
            "ROBOT_PAUSED",
            f"Refusing to {refused}: the emergency stop is on.",
            stage="motion",
            hint="Ask the person to check the robot, then to click Resume in the cockpit.",
        )


class NebiDiscoveryError(NebiError):
    """Raised when robot discovery or network interface binding fails."""


class NebiBleError(NebiError):
    """Raised on BLE GATT discovery, 5-second button authorization, or V0 framing errors."""


class NebiHandshakeError(NebiError):
    """Raised when HTTP health probing, UCP `ucp:sync`->`ucp:ack`, or the Zenoh-over-UCP tunnel `0xA4`->`0xA5` fails."""


class NebiLinkLostError(NebiError):
    """Raised when an active UCP/Zenoh link drops (`ucp:leav` or 3.5s heartbeat silence)."""


class NebiIdentityError(NebiError):
    """Raised when nebi's persistent MD-TS identity file cannot be loaded (code `IDENTITY_CORRUPT`)."""


class NebiWifiProvisionError(NebiError):
    """Raised when transactional AP->STA Home Wi-Fi provisioning fails or rolls back via `nm_switch_watchdog`."""


class NebiRpcTimeoutError(NebiError, *_TIMEOUT_BASES):  # type: ignore[misc]
    """Raised when a Zenoh Protobuf request-response call exceeds its timeout.

    Also a `TimeoutError` (== `asyncio.TimeoutError`) so existing `except asyncio.TimeoutError` callers still work.
    """

    def __init__(
        self,
        code: str = "RPC_TIMEOUT",
        message: str = "Robot RPC timed out.",
        **kwargs: Any,
    ) -> None:
        super().__init__(code, message, **kwargs)
