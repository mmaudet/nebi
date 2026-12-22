"""Cockpit `/ws/intercom` bridge (browser PCM <-> robot Opus) against the simulator."""

from __future__ import annotations

import array
import json
import math
import time

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from nebi.intercom import INTERCOM_FRAME_BYTES, INTERCOM_FRAME_SAMPLES
from nebi_cockpit.cli import main


def _tone(n_frames: int, freq: float = 440.0, amp: int = 9000) -> bytes:
    total = n_frames * INTERCOM_FRAME_SAMPLES
    return array.array("h", [int(amp * math.sin(2 * math.pi * freq * i / 48000)) for i in range(total)]).tobytes()


def test_intercom_websocket_bridge() -> None:
    from fastapi.testclient import TestClient

    from nebi_cockpit.app import create_app

    app = create_app(start_simulator=True)
    with TestClient(app) as tc:
        assert tc.get("/api/health").json()["connected"] is True
        with tc.websocket_connect("/ws/intercom") as ws:
            hello = ws.receive_json()
            assert hello["type"] == "hello" and hello["sample_rate"] == 48000
            assert hello["frame_samples"] == INTERCOM_FRAME_SAMPLES

            ws.send_json({"type": "start"})
            state: dict = {}
            for _ in range(10):
                state = ws.receive_json()
                if state.get("type") == "state" and state.get("joined"):
                    break
            assert state["active"] is True and state["connected"] is True

            pcm = _tone(10)

            got = 0
            for _ in range(200):
                msg = ws.receive()
                if msg.get("bytes"):
                    assert len(msg["bytes"]) == INTERCOM_FRAME_BYTES
                    got += 1
                    if got >= 5:
                        break
            assert got >= 5  # robot mic -> browser

            ws.send_json({"type": "talk", "on": True})
            ws.send_bytes(pcm)  # browser mic -> robot speaker (only while talking)
            tx = 0
            for _ in range(400):
                msg = ws.receive()
                if msg.get("text"):
                    st = json.loads(msg["text"])
                    if st.get("type") == "state":
                        assert st["talking"] is True
                        tx = st.get("tx_frames", 0)
                        if tx >= 10:
                            break
            assert tx >= 10  # 10 x 20 ms frames encoded and published on /data/audio/playback_data

            ws.send_json({"type": "stop"})


def _level(frame: bytes, freq: float = 440.0) -> float:
    """The amplitude of a sine wave of `freq` in one frame of PCM."""
    samples = array.array("h", frame)
    angles = [2 * math.pi * freq * i / 48000 for i in range(len(samples))]
    cos = sum(s * math.cos(a) for s, a in zip(samples, angles, strict=True))
    sin = sum(s * math.sin(a) for s, a in zip(samples, angles, strict=True))
    return 2 * math.hypot(cos, sin) / len(samples)


def _listen(ws: WebSocketTestSession, heard: list[bytes], frames: int) -> None:
    """Add what the robot's microphone says to `heard`, until there are `frames` frames of it."""
    deadline = time.monotonic() + 15
    while len(heard) < frames and time.monotonic() < deadline:
        if frame := ws.receive().get("bytes"):
            heard.append(frame)


# Frames of the simulator's microphone that pass before the tone is said. The first 10 (200 ms) are a chirp, and Opus rings when
# the echo of a tone comes with it: the tone came back at 2.2 to 3.9 times its level on the CI's Linux, at 0.6 on a Mac.
_FRAMES_BEFORE_THE_TONE = 25
_TONE_FRAMES = 25  # 0.5 s
# Frames heard from the start of the tone: its echo ends 18 frames (360 ms) after it, and the next chirp is 3 s after the first.
_FRAMES_FROM_THE_TONE = 80


@pytest.mark.parametrize(
    ("options", "echoed"),
    [(["--sim"], True), (["--sim", "--no-intercom-echo"], False), (["--no-intercom-echo"], False)],
    ids=["echo by default", "no echo", "no echo, connected later"],
)
def test_the_simulator_gives_back_what_is_said_through_the_intercom_unless_the_option_says_not(
    monkeypatch: pytest.MonkeyPatch, options: list[str], echoed: bool
) -> None:
    """By default the simulator's microphone hears its speaker 360 ms late, at 0.6 of its level."""
    served: list[FastAPI] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **_: served.append(app))
    main(["serve", *options])
    said = 9000  # the amplitude of the tone
    heard: list[bytes] = []
    with TestClient(served[0], base_url="http://127.0.0.1:8000") as tc:
        if "--sim" not in options:
            assert tc.post("/api/connection", json={"mode": "simulator"}).status_code == 200
        with tc.websocket_connect("/ws/intercom") as ws:
            ws.send_json({"type": "start"})
            ws.send_json({"type": "talk", "on": True})
            _listen(ws, heard, _FRAMES_BEFORE_THE_TONE)
            ws.send_bytes(_tone(_TONE_FRAMES, amp=said))
            _listen(ws, heard, _FRAMES_BEFORE_THE_TONE + _FRAMES_FROM_THE_TONE)
            assert served[0].state.manager.simulator.intercom_rx_frames >= _TONE_FRAMES, "the tone did not reach the speaker"
    assert len(heard) == _FRAMES_BEFORE_THE_TONE + _FRAMES_FROM_THE_TONE, "the microphone stopped"
    assert all(any(frame) for frame in heard[-50:]), "the room tone is gone"  # with the echo or without it
    loudest = max(_level(frame) for frame in heard[_FRAMES_BEFORE_THE_TONE:]) / said
    if echoed:
        assert 0.4 < loudest < 0.85, f"the tone comes back at {loudest:.2f} of its level, not about 0.6"
    else:
        assert loudest < 0.1, f"the tone comes back at {loudest:.2f} of its level, not at all"
