"""Eye LEDs (`/api/eyes/*`, the cockpit "Eyes" card on the Audio tab).

The eyes show the robot's own (firmware) look until an app streams LED frames; the cockpit can then show a solid
colour or an animated expression, for a time or until released. Releasing just stops the frames and the firmware
takes the eyes back by itself a moment later.

Errors are the cockpit's usual JSON (`ok: false`, `detail`, `error: {code, message, hint, ...}`); bad arguments
are 400 with `LED_*` codes.
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter
from pydantic import Field

from nebi.domains.led import DEFAULT_HOLD_S, DEFAULT_REFRESH_HZ, LedController, led_error
from nebi_cockpit.deps import ClientDep, ManagerDep
from nebi_cockpit.errors import error_responses
from nebi_cockpit.schemas import _Body

router = APIRouter(prefix="/api/eyes", tags=["eyes"])

# Swatches shown in the cockpit (name, hex).
PRESETS: list[dict[str, str]] = [
    {"name": "White", "hex": "#ffffff"},
    {"name": "Red", "hex": "#ff2a1a"},
    {"name": "Orange", "hex": "#ff7a00"},
    {"name": "Yellow", "hex": "#ffd000"},
    {"name": "Green", "hex": "#20e050"},
    {"name": "Cyan", "hex": "#00d2ff"},
    {"name": "Blue", "hex": "#0040ff"},
    {"name": "Purple", "hex": "#8a2cff"},
    {"name": "Pink", "hex": "#ff2d92"},
    {"name": "Off", "hex": "#000000"},
]


class EyesColorBody(_Body):
    r: int = Field(default=0, description="Each channel goes from 0 to 255.")
    g: int = 210
    b: int = 255
    w: int = 0
    hex: str | None = Field(default=None, description="`#rrggbb` or `#rrggbbww`, instead of the four channels.")
    hold_sec: float | None = Field(
        default=DEFAULT_HOLD_S,
        description="How many seconds to keep the colour, 24 hours at most. Null keeps it until `/api/eyes/release`.",
    )
    brightness: float = Field(default=1.0, description="From 0 to 1.")
    refresh_hz: float = Field(
        default=DEFAULT_REFRESH_HZ,
        description="How often the colour is sent while it is held, from 5 to 50 times a second. A higher rate lets less of a "
        "standing robot's own eye animation through (https://github.com/mmaudet/nebi/issues/10).",
    )


class EyesExpressionBody(_Body):
    name: str = "happy"
    loops: int = Field(default=2, ge=0, description="How many times to play it. 0 repeats until `/api/eyes/release`.")
    brightness: float = Field(default=1.0, description="From 0 to 1.")


def _rgbw(body: EyesColorBody) -> tuple[int, int, int, int]:
    if body.hex is None:
        return body.r, body.g, body.b, body.w
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})([0-9a-fA-F]{2})?", body.hex.strip())
    if not m:
        raise led_error("LED_BAD_COLOR", f"Colour {body.hex!r} is not a hex colour.", "Use #rrggbb or #rrggbbww.",
                        hex=body.hex)
    h = m.group(1)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(m.group(2) or "00", 16)


@router.get("")
async def api_eyes(manager: ManagerDep) -> dict[str, Any]:
    """What the eyes show (`status`), and the expressions and colours to choose from. It answers without a robot too."""
    c = manager.client
    connected = c is not None and c.connected
    return {
        "ok": True,
        "connected": connected,
        "status": c.system.eyes_status() if c is not None and connected else {"mode": "firmware"},
        "expressions": LedController.list_expressions(),
        "presets": PRESETS,
    }


@router.post("/color", responses=error_responses("LED_BAD_COLOR", "LED_BAD_HOLD", "LED_BAD_BRIGHTNESS", "LED_BAD_REFRESH"))
async def api_eyes_color(body: EyesColorBody, client: ClientDep) -> dict[str, Any]:
    """Show one colour on both eyes, for a time or until `/api/eyes/release`. Black keeps them dark. The answer is the `status` of
    `/api/eyes`."""
    return await client.system.set_color(
        *_rgbw(body), hold_sec=body.hold_sec, brightness=body.brightness, refresh_hz=body.refresh_hz
    )


@router.post("/expression", responses=error_responses("LED_UNKNOWN_EXPRESSION", "LED_BAD_LOOPS", "LED_BAD_BRIGHTNESS"))
async def api_eyes_expression(body: EyesExpressionBody, client: ClientDep) -> dict[str, Any]:
    """Play one of the `expressions` of `/api/eyes`. The answer is the `status` of `/api/eyes`."""
    return await client.system.play_expression(body.name, loops=body.loops, brightness=body.brightness)


@router.post("/release")
async def api_eyes_release(client: ClientDep) -> dict[str, Any]:
    """Give the eyes back to the robot, which takes them a moment later."""
    return await client.system.release()
