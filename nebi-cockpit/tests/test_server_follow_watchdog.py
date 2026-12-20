"""The follow watchdog: a lock, Spotlight or follow that went through this cockpit needs a live control client.

In process, on the simulator, with a short timeout instead of the real 2 s. The robot is
`manager.simulator`: its `tracking_enabled`, `mission_id` and `sub_mode` are what the robot would be doing.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nebi.simulator import MockNebiRobot
from nebi.types import CameraSubMode, MissionId
from nebi_cockpit.app import create_app

TIMEOUT_S = 0.5
RETRY_S = 0.2
LOCK_POINT = {"x": 0.5, "y": 0.5}


def _wait_for(pred: Callable[[], object], timeout: float = 4.0) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.01)
    return bool(pred())


def _control(client: TestClient) -> dict[str, Any]:
    control: dict[str, Any] = client.get("/api/status").json()["control"]
    return control


def _lock(client: TestClient) -> None:
    assert client.post("/api/tracking/lock_point", json=LOCK_POINT).status_code == 200
    sim = client.app.state.manager.simulator
    assert _wait_for(lambda: sim.tracking_enabled)  # like the robot, it starts a moment after the acknowledgement


def _spotlight(client: TestClient) -> None:
    body = {"mission_id": int(MissionId.CAMERA), "sub_mode": int(CameraSubMode.SPOTLIGHT)}
    assert client.post("/api/motion/mission", json=body).status_code == 200


def _in_manual_without_target(sim: MockNebiRobot) -> bool:
    return not sim.tracking_enabled and sim.mission_id == int(MissionId.CAMERA) and sim.sub_mode == int(CameraSubMode.MANUAL)


@pytest.fixture()
def app_client() -> Iterator[tuple[Any, TestClient]]:
    app = create_app(start_simulator=True)
    watchdog = app.state.manager.watchdog
    watchdog.timeout_s, watchdog.retry_s, watchdog.poll_s = TIMEOUT_S, RETRY_S, 0.02
    with TestClient(app) as client:
        yield app, client


def test_status_carries_the_control_object_and_a_lock_through_the_server_arms_it(app_client) -> None:
    _, client = app_client
    assert _control(client) == {"armed": False, "clients": 0, "last_stop": None}
    _lock(client)
    assert _control(client)["armed"] is True


def test_a_lock_with_no_page_and_no_heartbeat_is_released_and_the_reason_kept(app_client, caplog) -> None:
    app, client = app_client
    sim = app.state.manager.simulator
    caplog.set_level(logging.WARNING)
    _lock(client)
    assert sim.tracking_enabled
    assert _wait_for(lambda: _in_manual_without_target(sim))
    assert _wait_for(lambda: _control(client)["armed"] is False)
    stop = _control(client)["last_stop"]
    assert stop["reason"] and abs(stop["at"] - time.time()) < 30
    assert any(stop["reason"] in record.getMessage() for record in caplog.records)


# ---------------------------------------------------------------- what keeps it alive


def _answer(ws) -> None:
    ws.send_text(json.dumps({"type": "heartbeat"}))


def _keep_answering(ws, seconds: float, every: float = 0.1) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        _answer(ws)
        time.sleep(every)


def test_a_page_that_answers_keeps_the_lock_and_losing_it_ends_the_lock(app_client) -> None:
    app, client = app_client
    sim = app.state.manager.simulator
    with client.websocket_connect("/ws/control") as ws:
        _lock(client)
        _keep_answering(ws, 4 * TIMEOUT_S)  # far more than the timeout
        assert sim.tracking_enabled
        assert _control(client)["armed"] is True and _control(client)["clients"] == 1
        # the page freezes: still connected, no longer answering
        assert _wait_for(lambda: _in_manual_without_target(sim))


def test_a_page_that_stays_connected_without_answering_does_not_keep_the_lock(app_client) -> None:
    app, client = app_client
    sim = app.state.manager.simulator
    with client.websocket_connect("/ws/control") as ws:
        _lock(client)
        # other messages are not answers, and an unknown message is ignored as before
        ws.send_text(json.dumps({"type": "joystick", "lx": 0.0, "ly": 0.0, "rx": 0.0, "ry": 0.0}))
        ws.send_text(json.dumps({"type": "no-such-message"}))
        assert _wait_for(lambda: _in_manual_without_target(sim))
        assert _control(client)["clients"] == 0  # connected, but not a live client


def test_a_page_that_closes_ends_the_lock(app_client) -> None:
    app, client = app_client
    sim = app.state.manager.simulator
    with client.websocket_connect("/ws/control") as ws:
        _answer(ws)
        _lock(client)
        _answer(ws)
    assert _wait_for(lambda: _in_manual_without_target(sim))


# ---------------------------------------------------------------- what it never touches


def test_a_lock_the_cockpit_did_not_request_survives_without_any_client(app_client) -> None:
    app, client = app_client
    sim = app.state.manager.simulator
    # started from the robot's remote or the phone app: the simulator is told directly, nothing goes through the cockpit
    sim.tracking_enabled, sim.locked_target_id, sim.sub_mode = True, 101, int(CameraSubMode.SPOTLIGHT)
    time.sleep(4 * TIMEOUT_S)
    assert sim.tracking_enabled and sim.sub_mode == int(CameraSubMode.SPOTLIGHT)
    assert _control(client)["armed"] is False and _control(client)["last_stop"] is None


# ---------------------------------------------------------------- shutdown and disconnect


def _locked_cockpit(timeout_s: float = 60.0):
    """A cockpit whose watchdog would not act for `timeout_s`: whatever releases the lock is the shutdown or disconnect."""
    app = create_app(start_simulator=True)
    app.state.manager.watchdog.timeout_s = timeout_s
    return app


def test_stopping_the_cockpit_during_a_lock_leaves_the_robot_in_manual_without_a_target() -> None:
    app = _locked_cockpit()
    with TestClient(app) as client:
        sim = app.state.manager.simulator
        _lock(client)
        _spotlight(client)
        assert sim.tracking_enabled and sim.sub_mode == int(CameraSubMode.SPOTLIGHT)
    assert _in_manual_without_target(sim)
    assert "shut down" in app.state.manager.watchdog.last_stop["reason"]


def test_disconnecting_during_a_lock_releases_it_first() -> None:
    app = _locked_cockpit()
    with TestClient(app) as client:
        sim = app.state.manager.simulator
        _lock(client)
        assert client.post("/api/connection/disconnect").status_code == 200
        assert _in_manual_without_target(sim)
        assert _control(client)["armed"] is False and "robot link" in _control(client)["last_stop"]["reason"]


def test_disconnecting_while_the_link_is_down_releases_the_lock_on_the_next_connection() -> None:
    app = _locked_cockpit()
    with TestClient(app) as client:
        sim = app.state.manager.simulator
        _lock(client)
        app.state.manager.client._connected = False  # the Wi-Fi is gone
        assert client.post("/api/connection/disconnect").status_code == 200
        assert sim.tracking_enabled and _control(client)["armed"] is True  # nothing could be sent
        assert client.post("/api/connection", json={"mode": "simulator"}).status_code == 200
        assert _wait_for(lambda: _in_manual_without_target(sim))
        assert _wait_for(lambda: _control(client)["armed"] is False)


def test_a_release_that_fails_or_hangs_never_prevents_the_shutdown(monkeypatch) -> None:
    app = _locked_cockpit()
    app.state.manager.watchdog.close_bound_s = 0.3
    started = time.monotonic()
    with TestClient(app) as client:
        sim = app.state.manager.simulator
        robot = app.state.manager.client
        _lock(client)

        async def hang(*_args, **_kwargs):
            await asyncio.sleep(60)

        monkeypatch.setattr(robot.tracking, "unlock_target", hang)
        started = time.monotonic()
    assert time.monotonic() - started < 5  # bounded: 0.3 s for the release, not the 60 s of the hung request
    assert app.state.manager.client is None  # and the link was closed
    assert sim.tracking_enabled  # the hung step was given up on, which is all a bound can do


def test_with_the_real_timings_a_lock_nobody_controls_ends_within_three_seconds() -> None:
    app = create_app(start_simulator=True)  # the shipped 2 s, not the shortened ones of the other tests
    with TestClient(app) as client:
        sim = app.state.manager.simulator
        _lock(client)
        started = time.monotonic()
        assert _wait_for(lambda: _in_manual_without_target(sim), timeout=3.0)
        assert time.monotonic() - started > 1.5  # and not before the 2 s are over


def test_heartbeats_alone_keep_the_lock(app_client) -> None:
    app, client = app_client
    sim = app.state.manager.simulator
    _lock(client)
    deadline = time.monotonic() + 4 * TIMEOUT_S
    while time.monotonic() < deadline:
        beat = client.post("/api/control/heartbeat")
        assert beat.status_code == 200 and beat.json()["control"]["armed"] is True
        time.sleep(0.1)
    assert sim.tracking_enabled
    assert _wait_for(lambda: _in_manual_without_target(sim))  # the script died: no more heartbeats
