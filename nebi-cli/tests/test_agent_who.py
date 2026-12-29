"""`nebi who` with known faces: each face's head yaw and pitch, and whether it looks at the robot, in its result and its summary.

OpenCV and the YuNet and SFace models are not part of the tests (they need the `pet` extra and a download into the user's
cache), so the real `pet_ops` code runs against stand-ins for these alone: a `cv2` module that decodes any bytes to a picture
of 640 x 480 pixels and builds the detector and the recognizer (which `pet_ops` loads from empty model files, so that nothing
is downloaded), a detector that returns the rows that OpenCV documents for `FaceDetectorYN.detect`, a recognizer whose
features are two numbers, and the camera frame. The command is the real one, called through the daemon's API on the simulator.

The three faces, whose angles were worked out by hand as in test_head_gaze.py (eyes 100 px apart, mouth 80 px under them, the
nose tip 0.55 of the way down when the head is level):

* left of the picture, nose 50 px left of the middle of the eyes: yaw -50 / 100 * 92 = -46, pitch 0;
* middle, nose on the middle line and 44 px down: yaw 0, pitch 0, and it is Alice's face;
* right of the picture, nose 20 px right of the middle of the eyes and 60 px down, 0.75 of the way: yaw 20 / 100 * 92 = 18.4,
  pitch (0.55 - 0.75) * 95 = -19. It looks at the robot: a small turn, and a head tilted down.
"""

from __future__ import annotations

import json
import sys
import types
from collections.abc import Iterator
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from nebi_cli import pet_ops
from nebi_cli import spec as S
from nebi_cli.cli import build_parser, ns_to_args
from nebi_cli.daemon import create_agent_app


def yunet_row(box_x: float, middle_x: float, nose: tuple[float, float], score: float) -> list[float]:
    """A row of OpenCV's FaceDetectorYN: the box (x, y, width, height), the right eye, the left eye, the tip of the nose, the
    right and the left corner of the mouth, then the score. The eyes are 100 px apart around `middle_x`, at y = 100, and the
    corners of the mouth 60 px apart, at y = 180."""
    right_eye, left_eye = (middle_x - 50, 100), (middle_x + 50, 100)
    right_mouth, left_mouth = (middle_x - 30, 180), (middle_x + 30, 180)
    return [box_x, 60, 128, 160, *right_eye, *left_eye, *nose, *right_mouth, *left_mouth, score]


ROW_LEFT = yunet_row(box_x=40, middle_x=120, nose=(70, 144), score=0.93)
ROW_MIDDLE = yunet_row(box_x=250, middle_x=320, nose=(320, 144), score=0.97)
ROW_RIGHT = yunet_row(box_x=450, middle_x=520, nose=(540, 160), score=0.90)

ALICE_FEATURE = [1.0, 0.0]
STRANGER_FEATURE = [0.0, 1.0]


class FakeDetector:
    def __init__(self, rows: list[list[float]]) -> None:
        self.rows = rows

    def setInputSize(self, size: tuple[int, int]) -> None:
        assert size == (640, 480)

    def detect(self, img: Any) -> tuple[int, Any]:
        if not self.rows:
            return 0, None  # what OpenCV gives for a picture without a face
        return len(self.rows), np.array(self.rows, dtype=np.float32)


class FakeRecognizer:
    def alignCrop(self, img: Any, row: Any) -> Any:
        return row

    def feature(self, row: Any) -> Any:
        """Alice's feature for the face of ROW_MIDDLE, a stranger's for any other face."""
        is_alice = np.array_equal(row, np.asarray(ROW_MIDDLE, dtype=np.float32))
        return np.array([ALICE_FEATURE if is_alice else STRANGER_FEATURE], dtype=np.float32)

    def match(self, a: Any, b: Any, flag: int) -> float:
        return float(np.dot(a.ravel(), b.ravel()))  # the cosine of two features of length 1


class FakeCv2(types.ModuleType):
    """The part of OpenCV that `pet_ops` uses: it decodes a picture, and builds the YuNet detector and the SFace recognizer."""

    IMREAD_COLOR = 1

    def __init__(self, name: str, detector: FakeDetector) -> None:
        super().__init__(name)
        self.detector = detector
        self.score_thresholds: list[float] = []  # the score threshold that each detector was built with
        self.FaceDetectorYN = types.SimpleNamespace(create=self._build_detector)
        self.FaceRecognizerSF = types.SimpleNamespace(create=lambda model, config: FakeRecognizer())

    def imdecode(self, buf: Any, flag: int) -> Any:
        return np.zeros((480, 640, 3), dtype=np.uint8)

    def _build_detector(
        self, model: str, config: str, input_size: tuple[int, int], score_threshold: float, nms_threshold: float, top_k: int
    ) -> FakeDetector:
        self.score_thresholds.append(score_threshold)
        return self.detector


class WhoSession:
    """The daemon on the simulator, with Alice known and `detector.rows` in front of the camera."""

    def __init__(self, http: TestClient, cv2: FakeCv2, frames: list[int]) -> None:
        self.http = http
        self.cv2 = cv2
        self.detector = cv2.detector
        self.frames = frames  # one entry for each frame that a command asked the camera for

    def __call__(self, cmd: str, **args: Any) -> dict[str, Any]:
        return self.http.post("/agent/call", json={"command": cmd, "args": args}).json()


@pytest.fixture()
def who(tmp_path, monkeypatch) -> Iterator[WhoSession]:
    (tmp_path / "faces.json").write_text(json.dumps({"Alice": [ALICE_FEATURE]}))
    monkeypatch.setattr(pet_ops, "FACES_FILE", tmp_path / "faces.json")
    monkeypatch.setattr(pet_ops, "MEMORY_FILE", tmp_path / "memory.json")
    models = tmp_path / "models"
    models.mkdir()
    for model in (pet_ops.YUNET, pet_ops.SFACE):  # there already, empty: `pet_ops` downloads only the models that it lacks
        (models / model).write_bytes(b"")
    monkeypatch.setattr(pet_ops, "MODELS_DIR", models)
    cv2 = FakeCv2("cv2", FakeDetector([ROW_LEFT, ROW_MIDDLE, ROW_RIGHT]))
    frames: list[int] = []

    async def fake_frame(manager: Any, client: Any, timeout: float = 3.0) -> tuple[bytes, bool]:
        frames.append(1)
        return b"a camera frame", True

    monkeypatch.setitem(sys.modules, "cv2", cv2)
    monkeypatch.setattr(pet_ops, "fresh_frame", fake_frame)

    app, _runtime = create_agent_app(port=0)
    with TestClient(app) as http:
        session = WhoSession(http, cv2, frames)
        assert session("connect", sim=True)["ok"]
        yield session


def looking(reply: dict[str, Any]) -> list[bool]:
    assert reply["ok"], reply
    return [face["looking_at_robot"] for face in reply["result"]["faces"]]


def test_who_gives_the_yaw_and_pitch_of_each_face_and_whether_it_looks_at_the_robot(who: WhoSession) -> None:
    r = who("who")
    assert r["ok"], r
    faces = r["result"]["faces"]
    assert [set(face) for face in faces] == [
        {"name", "confidence", "where", "size", "head_yaw_deg", "head_pitch_deg", "looking_at_robot"}
    ] * 3
    assert [(f["name"], f["where"]) for f in faces] == [(None, "left"), ("Alice", "center"), (None, "right")]
    assert [f["head_yaw_deg"] for f in faces] == [-46.0, 0.0, 18.4]
    assert [f["head_pitch_deg"] for f in faces] == [0.0, 0.0, -19.0]
    assert looking(r) == [False, True, True]
    assert r["result"]["summary"] == (
        "sees someone unknown (left, not looking at the robot, yaw -46°, pitch 0°), "
        "Alice (center, looking at the robot, yaw 0°, pitch 0°), "
        "someone unknown (right, looking at the robot, yaw 18°, pitch -19°)"
    )
    assert r["result"]["hint"] == "Introduce an unknown face with `nebi meet <name>`."


def test_the_limits_of_who_decide_what_looks_and_never_the_angles(who: WhoSession) -> None:
    assert looking(who("who")) == [False, True, True]
    # a head may turn 50 degrees: the face at -46 looks now, and still reads -46
    wide = who("who", max_yaw=50)
    assert looking(wide) == [True, True, True]
    assert wide["result"]["faces"][0]["head_yaw_deg"] == -46.0
    # an angle can be given with its unit
    assert looking(who("who", max_yaw="50deg")) == [True, True, True]
    # YuNet's scores are 0.93, 0.97 and 0.90: only the middle one reaches 0.95
    assert looking(who("who", min_score=0.95)) == [False, True, False]
    # a head tilted down by 25 degrees or more: the face at -19 is not enough
    assert looking(who("who", max_pitch=-25)) == [False, False, False]


def test_who_refuses_a_limit_that_cannot_be_one_before_it_asks_for_a_frame(who: WhoSession) -> None:
    refused = [
        ({"max_yaw": -1}, "--max-yaw is a number of degrees from 0 up (got -1)."),
        ({"min_score": 1.5}, "--min-score is YuNet's score for a face, from 0 to 1 (got 1.5)."),
        ({"min_score": -0.1}, "--min-score is YuNet's score for a face, from 0 to 1 (got -0.1)."),
    ]
    for bad, message in refused:
        r = who("who", **bad)
        assert r["ok"] is False and r["error"]["code"] == "BAD_ARGUMENT" and r["exit_code"] == S.EXIT_USAGE, (bad, r)
        assert r["error"]["message"] == message, (bad, r)
    assert who.frames == []
    assert who("who", max_yaw=0, min_score=0)["ok"]  # the bounds themselves are limits
    assert len(who.frames) == 1


def test_who_builds_a_detector_for_faces_scoring_0_8_or_more_as_the_help_of_min_score_says(who: WhoSession) -> None:
    assert who("who")["ok"]
    assert who.cv2.score_thresholds == [0.8]  # the one detector that `nebi who` built was given this score threshold
    schema = S.schema_dict("who")["commands"][0]
    help_of = {arg["name"]: arg["help"] for arg in schema["args"]}
    assert "keeps only faces that score 0.8 or more, so a limit under 0.8 changes nothing" in help_of["min_score"]


def test_who_without_a_face_says_so(who: WhoSession) -> None:
    who.detector.rows = []
    r = who("who")
    assert r["ok"], r
    assert r["result"]["faces"] == []
    assert r["result"]["summary"] == "no faces in view"
    assert "hint" not in r["result"]


def test_the_limits_of_who_come_from_its_flags_and_nothing_else() -> None:
    cmd = S.COMMANDS_BY_NAME["who"]
    parser = build_parser()
    assert ns_to_args(cmd, parser.parse_args(["who"])) == {}  # without a flag, the defaults are those of head_gaze.py
    args = ns_to_args(cmd, parser.parse_args(["who", "--max-yaw", "30", "--max-pitch", "40deg", "--min-score", "0.7"]))
    assert args == {"max_yaw": 30.0, "max_pitch": 40.0, "min_score": 0.7}
    schema = S.schema_dict("who")["commands"][0]
    assert [a["name"] for a in schema["args"]] == ["max_yaw", "max_pitch", "min_score"]
    assert "not calibrated" in schema["notes"] and "LZ100" in schema["notes"]
    # the full address, since upstream's issue with that number is another one
    assert "https://github.com/mmaudet/nebi/issues/10" in schema["notes"]
