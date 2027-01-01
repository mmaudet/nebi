"""Status, discovery, BLE bootstrap, connection switching and simulator QA routes."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter

from nebi.md_ts import DEFAULT_IDENTITY_STORE
from nebi.network import discover_robots, list_network_interfaces
from nebi_cockpit.deps import ManagerDep, SimulatorDep
from nebi_cockpit.errors import error_responses
from nebi_cockpit.schemas import (
    BleBootstrapBody,
    BleProvisionHomeWifiBody,
    ConnectionSwitchBody,
    DiscoveryScanBody,
    SimLinkDropBody,
    SimPairingButtonBody,
)

# Of the routes that connect. A link can fail in more ways than these: they are the ones that a caller can do something about.
_CONNECT_ERRORS = (
    "BLE_AUTH_REQUIRED",
    "ZENOH_AUTH_REQUIRED",
    "LINK_OP_CANCELLED",
    "LAN_ROBOT_NOT_FOUND",
    "NO_ROBOT_FOUND",
    "USB_NETWORK_NOT_FOUND",
    "BLE_DEVICE_NOT_FOUND",
    "UCP_HANDSHAKE_TIMEOUT",
)

router = APIRouter(prefix="/api")


async def _interfaces() -> list[dict[str, Any]]:
    # `ifconfig` subprocess: keep it off the event loop
    found = await asyncio.to_thread(list_network_interfaces, include_loopback=False)
    return [i.to_dict() for i in found]


@router.get("/health", tags=["status"])
async def api_health(manager: ManagerDep) -> dict[str, Any]:
    """Is the cockpit there (`ok`), and is a robot connected (`connected`)? `stage` and `flow` say where the link is."""
    conn = manager.connection_summary()
    return {
        "ok": True,
        "connected": bool(manager.client and manager.client.connected),
        "stage": conn["stage"],
        "flow": conn["flow"],
    }


@router.get("/status", tags=["status"])
async def api_status(manager: ManagerDep) -> dict[str, Any]:
    """Everything the cockpit page shows. `/ws/control` pushes the same object about 15 times a second.

    - `connected`, and `connection`: the link, with its stage, its last error and the robot's address.
      `connection.first_heartbeat` says what the first heartbeat of the session in force carried: bit 59 (stand or fold) and
      bit 58 (the pause) as sent, where each came from (for bit 59 the latch entry of this robot, another robot's, or none, and
      how old it is), and `kept_stop`, about the emergency stop that the cockpit keeps for a robot out of reach and sends once
      its session is up: "waiting" while it is kept for this session, "sent" once it went out, and null when there is none and
      after Resume. The whole object is null before a heartbeat was sent.
      `connection.first_report_warning` is a text when the first posture report of the session disagreed with it (FOLDED with
      bit 59 at 0, or BALANCING with it at 1), and null otherwise. It says whether bit 59 was a value that nebi sent to this
      robot or a guess, and it only helps if a robot reports its posture before it acts on the first heartbeat, which nobody
      has checked on an LZ100 (https://github.com/mmaudet/nebi/issues/10).
    - `telemetry`: what the robot reports. Null when no robot was connected. Two of its fields come from the robot's scheduler
      status. `ego_active` is true or false: whether the robot's own interaction is on, apart from the mission.
      `obstacle_avoidance_flags` is a number, as the robot sends it: nebi does not read its bits. Each is null, and not false
      or 0, when the latest status does not carry it, and while no status of the session has come.
    - `video`: the frames decoded so far, and their size.
    - `control`: what keeps a lock or Spotlight alive, see `POST /api/control/heartbeat`.
    - `maintenance`: whether the server was started with `--allow-maintenance`.
    - `estop_unconfirmed`: an emergency stop was asked for, and the robot does not report the pause.
    - `estop_waiting`: an emergency stop waits for a robot that is out of reach, also when another one is connected."""
    return manager.status_dict()


@router.get("/network/interfaces", tags=["discovery"])
async def api_network_interfaces() -> dict[str, Any]:
    """This computer's network interfaces, without the loopback. `bind_interface` takes their names."""
    return {"interfaces": await _interfaces()}


@router.post("/discovery/scan", tags=["discovery"])
async def api_discovery_scan(body: DiscoveryScanBody, manager: ManagerDep) -> dict[str, Any]:
    """Look for robots on the network and over Bluetooth. `robots` holds those that were found, the running simulator included.
    The answer also gives this computer's interfaces and the Wi-Fi network it is on."""
    found = await discover_robots(
        include_ble=body.include_ble,
        include_lan=body.include_lan,
        deep_lan_scan=body.deep_lan_scan,
        simulator=manager.simulator,
        timeout=body.timeout,
    )
    return {
        "robots": [x.to_dict() for x in found],
        "interfaces": await _interfaces(),
        "current_wifi_ssid": await manager.wifi_ssid.refresh_now(),
        "md_ts_identity": DEFAULT_IDENTITY_STORE.summary_dict(),
    }


@router.post("/ble/bootstrap", tags=["connection"], responses=error_responses("BLE_AUTH_REQUIRED", "LINK_OP_CANCELLED"))
async def api_ble_bootstrap(body: BleBootstrapBody, manager: ManagerDep) -> dict[str, Any]:
    """Pair with the robot over Bluetooth and return the name and password of its hotspot, in `credentials`. The cockpit stays
    connected the way it was. If the robot waits for its button, hold it for 3 to 5 seconds. `/api/status` then shows the stage
    `ble_awaiting_button_auth`, unless a robot is connected: the stage is the one of that link."""
    return await manager.ble_bootstrap(body)


@router.post("/ble/provision_home_wifi", tags=["connection"], responses=error_responses(*_CONNECT_ERRORS))
async def api_ble_provision_home_wifi(body: BleProvisionHomeWifiBody, manager: ManagerDep) -> dict[str, Any]:
    """Pair with the robot over Bluetooth, put it on your Wi-Fi and connect to it there: what it needs after a power-on. The
    current link is closed first, and the button is the one of `/api/ble/bootstrap`. The answer also holds the password of the
    robot's hotspot."""
    return await manager.provision_home_wifi_via_ble(body)


@router.post("/connection", tags=["connection"], responses=error_responses(*_CONNECT_ERRORS))
async def api_switch_connection(body: ConnectionSwitchBody, manager: ManagerDep) -> dict[str, Any]:
    """Close the current link and connect another way. The answer is the one of `/api/status`, whose `connection.first_heartbeat`
    says what the first heartbeat of the new session carried. After a connection over Bluetooth, it also holds the name and
    password of the robot's hotspot (`ble_credentials`). A newer request takes over: the older one then answers
    `LINK_OP_CANCELLED`."""
    return await manager.switch_connection(body)


@router.post("/connection/disconnect", tags=["connection"], responses=error_responses("LINK_OP_CANCELLED"))
async def api_disconnect_connection(manager: ManagerDep) -> dict[str, Any]:
    """Close the link, or give up the connection that is being made. The answer is the one of `/api/status`."""
    return await manager.disconnect()


@router.post("/connection/retry", tags=["connection"], responses=error_responses(*_CONNECT_ERRORS))
async def api_retry_connection(manager: ManagerDep) -> dict[str, Any]:
    """Connect again the way that was last asked. When nothing was asked yet, that is the simulator."""
    return await manager.switch_connection(manager.last_conn_request)


# --- Simulator QA / hardware-flow emulation ---


@router.post("/sim/pairing_button", tags=["simulator"])
async def api_sim_pairing_button(body: SimPairingButtonBody, manager: ManagerDep) -> dict[str, Any]:
    """Simulator: hold the button that allows a Bluetooth pairing or, with `reset`, forget what was allowed. The simulator is
    started if needed, but the cockpit does not connect to it."""
    sim = await manager.ensure_simulator_started()
    if body.reset:
        sim.reset_ble_auth(require_button=body.require_button)
    else:
        sim.press_pairing_button()
    return {
        "ok": True,
        "authorized": sim.ble_peripheral.authorized,
        "require_button_auth": sim.ble_peripheral.require_button_auth,
    }


@router.post("/sim/link_drop", tags=["simulator"])
async def api_sim_link_drop(body: SimLinkDropBody, sim: SimulatorDep) -> dict[str, Any]:
    """Simulator: cut the link for `duration_sec` seconds, to see how the cockpit recovers. 400 when no simulator runs."""
    sim.simulate_link_drop(body.duration_sec)
    return {"ok": True, "duration_sec": body.duration_sec}
