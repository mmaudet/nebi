"""POST /api/motion/jump and /api/motion/flip refuse a body without "confirm": true, before they look for a robot."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from nebi_cockpit.app import create_app

# route, the body fields it takes, the posture the simulator shows while it does it
STUNTS = [
    ("/api/motion/jump", {"height": 0.8}, "JUMPING"),
    ("/api/motion/flip", {"direction": 2}, "FLIPPING"),
]
STUNT_PARAMS = [pytest.param(path, fields, posture, id=path.rsplit("/", 1)[1]) for path, fields, posture in STUNTS]


def _unconfirmed_bodies(fields):
    """Every way to ask for a stunt without confirming it: no body, an empty one, the fields alone, an explicit false."""
    return {"no body": None, "empty body": {}, "fields only": fields, "confirm false": {**fields, "confirm": False}}


UNCONFIRMED = [
    pytest.param(path, body, id=f"{path.rsplit('/', 1)[1]}-{name}")
    for path, fields, _posture in STUNTS
    for name, body in _unconfirmed_bodies(fields).items()
]


def _post(client, path, body):
    return client.post(path) if body is None else client.post(path, json=body)


def _posture(client) -> str:
    return str(client.get("/api/status").json()["telemetry"]["posture_name"])


def _wait_for_posture(client, name: str, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _posture(client) == name:
            return True
        time.sleep(0.02)
    return False


@pytest.fixture()
def sim():
    """A client of the cockpit on the simulator; its `calls` lists the jumps and flips that reached the motion controller."""
    app = create_app(start_simulator=True)
    with TestClient(app) as client:
        motion = app.state.manager.client.motion
        calls: list[str] = []
        for name in ("jump", "flip"):

            def spy(*args, _name=name, _real=getattr(motion, name), **kwargs):
                calls.append(_name)
                return _real(*args, **kwargs)

            setattr(motion, name, spy)
        client.calls = calls
        yield client


@pytest.mark.parametrize(("path", "body"), UNCONFIRMED)
def test_a_stunt_without_confirm_is_refused_and_the_robot_stays_balancing(sim, path, body) -> None:
    r = _post(sim, path, body)

    assert r.status_code == 400
    answer = r.json()
    assert answer["ok"] is False
    assert answer["error"]["code"] == "CONFIRM_REQUIRED"
    assert '"confirm": true' in answer["error"]["hint"]  # says what to add
    assert sim.calls == []  # the robot was not even asked
    assert _posture(sim) == "BALANCING"


@pytest.mark.parametrize(("path", "fields", "posture"), STUNT_PARAMS)
def test_a_confirmed_stunt_reaches_the_robot(sim, path, fields, posture) -> None:
    r = sim.post(path, json={**fields, "confirm": True})

    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert len(sim.calls) == 1
    assert _wait_for_posture(sim, posture), f"the simulator never showed {posture}"


@pytest.mark.parametrize(("path", "fields", "posture"), STUNT_PARAMS)
def test_confirm_is_asked_before_a_robot_is_looked_for(path, fields, posture) -> None:
    with TestClient(create_app(start_simulator=False)) as client:
        assert client.get("/api/health").json()["connected"] is False

        r = client.post(path)
        assert r.status_code == 400 and r.json()["error"]["code"] == "CONFIRM_REQUIRED"

        r = client.post(path, json={**fields, "confirm": True})  # confirmed: now it is the missing robot that is refused
        assert r.status_code == 503 and r.json()["error"]["code"] == "NOT_CONNECTED"


def test_a_malformed_body_is_still_a_422(sim) -> None:
    r = sim.post("/api/motion/jump", content='{"height": NaN}', headers={"content-type": "application/json"})
    assert r.status_code == 422
    assert sim.calls == []
