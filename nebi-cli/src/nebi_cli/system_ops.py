"""System and raw-protocol commands: params, remote, topics, pub, req."""

from __future__ import annotations

import json
from typing import Any

from google.protobuf.json_format import MessageToDict

from nebi.catalog.registry import CATALOG, normalize_topic
from nebi.domains.system import param_values
from nebi.types import MissionId, PetSubMode
from nebi_cli import spec as S
from nebi_cli.errors import AgentError, bad_arg
from nebi_cli.registry import Args, CommandGroup, command

# Topics `pub` / `req` refuse without --force; the refusal's hint says what each one does, and `nebi topics` marks them.
# A text says what the topic's name says. Some say more, and nebi-lib's code backs it: media.py (`format_storage`, for the
# storage operation), _pause.py (the emergency stop's bit of the joystick word), tracking.py (`set_pnl_mode` and its PNL_*
# modes, for the positioning service), types.py (`MissionId`, whose mission 4 is the self-calibration) and wifi.py (what the
# Wi-Fi requests carry, and the stages of a change of network).
# tests/test_agent_raw_topics.py fails when a topic whose name tells of such an operation (reset, activation, calibration,
# upgrade, network, cloud endpoint, keys) is neither here nor justified there.
DESTRUCTIVE_TOPICS: dict[str, str] = {
    "/cmd/system/factory_reset_req": "performs a factory reset",
    "/cmd/ota/upgrade_control_req": "controls an OTA upgrade",
    "/cmd/storage/op_req": "runs a storage operation, which can format the SD card or the internal storage",
    "/cmd/security/device_deactivate_req": "deactivates the device",
    "/cmd/common/accessory_deactivate_req": "deactivates an accessory",
    "/cmd/rc/joystick": "sets the sticks and the bit of the emergency stop, so it can move the robot or release its pause",
    "/cmd/rc/joystick_calib_req": "requests a joystick calibration",
    "/cmd/pnl/mode_ctrl_req": "switches the positioning mode: 1, 3 and 4 are calibration modes, and every switch resets the VIO",
    "/cmd/mission/request": "requests the self-calibration (mission_id 4)",
    "/cmd/nm/wifi_switch_to_ap_req": "moves the robot from its Wi-Fi network to its own hotspot",
    "/cmd/nm/wifi_switch_to_station_req": "moves the robot from its hotspot to a Wi-Fi network",
    "/cmd/nm/wifi_connect_req": "gives the robot the name and password of a Wi-Fi network to join, which can cut this link",
    "/cmd/nm/wifi_provision_start_req": "starts a change of Wi-Fi network, and its message can carry another MQTT endpoint for the robot",
    "/cmd/nm/wifi_provision_commit_req": "moves the robot to the Wi-Fi network it was given, and replies can get lost meanwhile",
    "/cmd/md_gateway/mqtt_endpoint_update_req": "changes the robot's MQTT endpoint",
    "/cmd/security/device_activate_req": "activates the device",
    "/cmd/security/e2e_provision_req": "provisions the device for end-to-end security",
}
MISSION_REQUEST = "/cmd/mission/request"  # destructive for the self-calibration mission, and for nebi's dock and undock
# The other request of `/cmd/mission/request` that needs --force: the Pet mission with sub_mode 1 or 2, which is what nebi's dock
# and undock would send. The library refuses both (`DOCK_UNSUPPORTED`), because nobody has checked either on an LZ100 with a base
# (https://github.com/mmaudet/nebi/issues/10), and `pub` and `req` publish on the bus without going through that refusal: this is
# the way for whoever checks a robot with a base, and it asks for --force as the self-calibration does.
DOCK_REQUEST_WHAT = (
    "requests the Pet mission with sub_mode 1 or 2, which nebi's dock and undock would send: nebi refuses both in its own "
    "commands, and nobody has checked either on an LZ100 with a base"
)


def parse_fields(raw: Any) -> dict[str, Any]:
    """`fields` argument of pub/req: a JSON object (or its text)."""
    if raw in (None, ""):
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            raise bad_arg(f"fields is not valid JSON: {exc}") from None
    if not isinstance(raw, dict):
        raise AgentError("BAD_ARGUMENT", "fields must be a JSON object.", exit_code=S.EXIT_USAGE)
    return raw


def _unknown_topic(exc: KeyError) -> AgentError:
    return AgentError("UNKNOWN_TOPIC", str(exc), hint="`nebi topics <search>` lists valid topics.", exit_code=S.EXIT_USAGE)


def _require_force_for_destructive(a: Args, fields: dict[str, Any]) -> None:
    """CONFIRM_REQUIRED for a destructive topic without --force, before anything is sent.

    The topic is read the way the catalog reads it (`app/` / `device/` prefix, no leading slash), so no spelling that
    reaches the bus gets past this."""
    if a.get("force"):
        return
    path = normalize_topic(a["topic"])
    what = DESTRUCTIVE_TOPICS.get(path)
    if path == MISSION_REQUEST:
        mission, sub_mode = fields.get("mission_id"), fields.get("sub_mode")
        if mission == MissionId.PET and sub_mode in (PetSubMode.DOCK, PetSubMode.UNDOCK):
            what = DOCK_REQUEST_WHAT
        elif mission != MissionId.SELF_CALIBRATION:
            what = None
    if what is None:
        return
    raise AgentError(
        "CONFIRM_REQUIRED",
        f"{path} is destructive, so it was not sent.",
        hint=f"It {what}. Re-run with --force only if that is really intended.",
        exit_code=S.EXIT_SAFETY,
    )


class SystemCommands(CommandGroup):
    @command("params")
    async def params(self, a: Args) -> dict[str, Any]:
        c = self.client()
        if a.get("set") is not None:
            vals = a["set"]
            if not isinstance(vals, dict):
                raise bad_arg("--set must be a JSON object.")
            res = await c.system.set_parameters(vals)
            return {"set": vals, "response": res}
        keys = [k.strip() for k in (a.get("keys") or "").split(",") if k.strip()] or None
        return {"params": param_values(await c.system.get_parameters(keys))}

    @command("remote")
    async def remote(self, a: Args) -> dict[str, Any]:
        c = self.client()
        return await c.system.vibrate_remote(slot=int(a.get("slot") or 0), level=int(a.get("level") or 2))

    @command("topics")
    async def topics(self, a: Args) -> dict[str, Any]:
        q = (a.get("search") or "").lower()
        items = [
            {
                "topic": t.path,
                "type": t.message,
                "app_can_publish": t.app_sends,
                "app_receives": t.app_receives,
                **({"needs_force": True} if t.path in DESTRUCTIVE_TOPICS else {}),
            }
            for t in CATALOG.topics.values()
            if not q or q in t.path.lower() or q in t.message.lower()
        ]
        return {"count": len(items), "topics": items}

    @command("pub")
    async def pub(self, a: Args) -> dict[str, Any]:
        c = self.client()
        fields = parse_fields(a.get("fields"))
        _require_force_for_destructive(a, fields)
        try:
            seq = c.bus.publish(a["topic"], **fields)
        except KeyError as exc:
            raise _unknown_topic(exc) from exc
        return {"topic": a["topic"], "seq": seq}

    @command("req")
    async def req(self, a: Args) -> dict[str, Any]:
        c = self.client()
        fields = parse_fields(a.get("fields"))
        _require_force_for_destructive(a, fields)
        try:
            rsp = await c.bus.request(a["topic"], a.get("response") or None, timeout=float(a.get("timeout") or 3.0), **fields)
        except KeyError as exc:
            raise _unknown_topic(exc) from exc
        return {"topic": a["topic"], "response": MessageToDict(rsp, preserving_proto_field_name=True)}
