"""Head yaw, pitch and looking, from face points whose answers were worked out by hand (nebi_cli.head_gaze).

The face of these tests, in pixels of the picture: the eyes at (100, 100) and (200, 100), 100 px apart with their middle at
x = 150, and the corners of the mouth at (120, 180) and (180, 180), 80 px under the eyes. A nose tip at (150, 144) is on the
middle line and 44 px down, which is 0.55 of the 80 px: a head turned neither sideways nor up or down. Each test moves
the nose tip, and says in a comment what the method gives on these round numbers:

    yaw   = (nose x - 150) / 100 * 92             degrees, 75 at most either way
    pitch = (0.55 - (nose y - 100) / 80) * 95     degrees, 55 at most either way
    looks = |yaw| <= 22 and pitch <= 26 and score >= 0.56

"Left" and "right" are those of the picture: a nose to the left of the middle of the eyes is a head turned toward the left of
the picture.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from nebi_cli.head_gaze import FaceDetection, FacePoints, HeadGaze, LookingLimits, estimate_head_gaze

SCORE = 0.9  # above the 0.56 that a face needs, unless a test is about the score

STRAIGHT = FacePoints(
    right_eye=(100.0, 100.0),
    left_eye=(200.0, 100.0),
    nose_tip=(150.0, 144.0),
    right_mouth_corner=(120.0, 180.0),
    left_mouth_corner=(180.0, 180.0),
)


def nose_at(x: float, y: float) -> FacePoints:
    return replace(STRAIGHT, nose_tip=(x, y))


def gaze_of(points: FacePoints, score: float = SCORE, **limits: float) -> HeadGaze:
    """The head gaze of a face with these points and this score, under the limits of looking given by keyword (the defaults of
    `LookingLimits` for the others)."""
    return estimate_head_gaze(FaceDetection(points, score), LookingLimits(**limits))


def test_a_face_turned_to_the_camera_looks_at_the_robot() -> None:
    gaze = gaze_of(STRAIGHT)
    assert gaze.yaw_deg == pytest.approx(0.0)
    assert gaze.pitch_deg == pytest.approx(0.0)
    assert gaze.looking is True


def test_a_face_turned_left_has_a_negative_yaw_and_does_not_look_at_the_robot() -> None:
    # nose 50 px left of the middle: -50 / 100 * 92 = -46
    gaze = gaze_of(nose_at(100.0, 144.0))
    assert gaze.yaw_deg == pytest.approx(-46.0)
    assert gaze.pitch_deg == pytest.approx(0.0)
    assert gaze.looking is False


def test_a_face_turned_right_has_a_positive_yaw_and_does_not_look_at_the_robot() -> None:
    # nose 50 px right of the middle: 50 / 100 * 92 = 46
    gaze = gaze_of(nose_at(200.0, 144.0))
    assert gaze.yaw_deg == pytest.approx(46.0)
    assert gaze.pitch_deg == pytest.approx(0.0)
    assert gaze.looking is False


def test_a_small_turn_still_looks_at_the_robot() -> None:
    # nose 20 px off the middle: 20 / 100 * 92 = 18.4, under the 22 degrees
    to_the_left = gaze_of(nose_at(130.0, 144.0))
    assert to_the_left.yaw_deg == pytest.approx(-18.4)
    assert to_the_left.looking is True
    to_the_right = gaze_of(nose_at(170.0, 144.0))
    assert to_the_right.yaw_deg == pytest.approx(18.4)
    assert to_the_right.looking is True
    # 25 px: 25 / 100 * 92 = 23, over the 22 degrees
    too_far = gaze_of(nose_at(175.0, 144.0))
    assert too_far.yaw_deg == pytest.approx(23.0)
    assert too_far.looking is False


def test_a_head_tilted_down_at_the_robot_has_a_negative_pitch_and_still_looks() -> None:
    # nose 52 px under the eyes: 52 / 80 = 0.65 of the way down, (0.55 - 0.65) * 95 = -9.5
    gaze = gaze_of(nose_at(150.0, 152.0))
    assert gaze.yaw_deg == pytest.approx(0.0)
    assert gaze.pitch_deg == pytest.approx(-9.5)
    assert gaze.looking is True
    # 68 / 80 = 0.85 of the way down, (0.55 - 0.85) * 95 = -28.5: the pitch has no lower bound for looking
    steep = gaze_of(nose_at(150.0, 168.0))
    assert steep.pitch_deg == pytest.approx(-28.5)
    assert steep.looking is True


def test_a_head_tilted_up_looks_at_the_robot_up_to_26_degrees() -> None:
    # 24 / 80 = 0.30 of the way down, (0.55 - 0.30) * 95 = 23.75, under the 26 degrees
    gentle = gaze_of(nose_at(150.0, 124.0))
    assert gentle.pitch_deg == pytest.approx(23.75)
    assert gentle.looking is True
    # 20 / 80 = 0.25 of the way down, (0.55 - 0.25) * 95 = 28.5, over the 26 degrees
    high = gaze_of(nose_at(150.0, 120.0))
    assert high.pitch_deg == pytest.approx(28.5)
    assert high.looking is False


def test_the_angles_stop_at_75_and_55_degrees() -> None:
    # nose 100 px off the middle: 100 / 100 * 92 = +-92, held at +-75
    assert gaze_of(nose_at(250.0, 144.0)).yaw_deg == pytest.approx(75.0)
    assert gaze_of(nose_at(50.0, 144.0)).yaw_deg == pytest.approx(-75.0)
    # nose 100 px under the eyes: 1.25 of the way down, (0.55 - 1.25) * 95 = -66.5, held at -55
    assert gaze_of(nose_at(150.0, 200.0)).pitch_deg == pytest.approx(-55.0)
    # nose 40 px over the eyes: -0.5 of the way down, (0.55 + 0.5) * 95 = 99.75, held at 55
    assert gaze_of(nose_at(150.0, 60.0)).pitch_deg == pytest.approx(55.0)


def test_a_face_that_scores_under_the_limit_does_not_look_at_the_robot() -> None:
    assert gaze_of(STRAIGHT, 0.56).looking is True
    assert gaze_of(STRAIGHT, 0.55).looking is False


def test_the_limits_of_looking_can_be_set() -> None:
    # yaw 46: it looks only with a limit of 46 or more
    turned = nose_at(200.0, 144.0)
    assert gaze_of(turned).looking is False
    assert gaze_of(turned, max_yaw_deg=50.0).looking is True
    assert gaze_of(turned, max_yaw_deg=45.0).looking is False
    # yaw 23 exactly (25 / 100 * 92): a limit of the same number still lets it look, a smaller one does not
    edge = nose_at(175.0, 144.0)
    assert gaze_of(edge, max_yaw_deg=23.0).looking is True
    assert gaze_of(edge, max_yaw_deg=22.9).looking is False
    # pitch -9.5: a limit under it asks for a head tilted down by more than that
    down = nose_at(150.0, 152.0)
    assert gaze_of(down, max_pitch_deg=-9.0).looking is True
    assert gaze_of(down, max_pitch_deg=-10.0).looking is False
    # up 28.5 looks with a limit of 30
    up = nose_at(150.0, 120.0)
    assert gaze_of(up, max_pitch_deg=30.0).looking is True
    # a limit equal to the pitch of the head still lets it look, and a hair under it does not (the limit is read from the
    # answer, since 0.55 and 0.65 are not exact in binary and the hand-worked -9.5 sits a few bits off)
    own = gaze_of(down).pitch_deg
    assert gaze_of(down, max_pitch_deg=own).looking is True
    assert gaze_of(down, max_pitch_deg=own - 0.001).looking is False
    # score
    assert gaze_of(STRAIGHT, 0.5, min_score=0.5).looking is True
    assert gaze_of(STRAIGHT, 0.95, min_score=0.96).looking is False
    # the limits change what looks and never the angles
    assert gaze_of(turned, max_yaw_deg=50.0).yaw_deg == pytest.approx(46.0)


def test_without_limits_a_face_looks_under_the_values_of_beni_lab() -> None:
    assert LookingLimits() == LookingLimits(max_yaw_deg=22.0, max_pitch_deg=26.0, min_score=0.56)
    turned = FaceDetection(nose_at(175.0, 144.0), SCORE)  # yaw 23, over 22
    assert estimate_head_gaze(turned).looking is False
    assert estimate_head_gaze(turned, LookingLimits(max_yaw_deg=23.0)).looking is True


@pytest.mark.parametrize(
    ("limits", "message"),
    [
        ({"max_yaw_deg": -1.0}, "--max-yaw is a number of degrees from 0 up (got -1)."),
        ({"max_yaw_deg": -0.5}, "--max-yaw is a number of degrees from 0 up (got -0.5)."),
        ({"min_score": 1.5}, "--min-score is YuNet's score for a face, from 0 to 1 (got 1.5)."),
        ({"min_score": -0.1}, "--min-score is YuNet's score for a face, from 0 to 1 (got -0.1)."),
    ],
)
def test_limits_that_cannot_be_limits_are_refused_with_the_flag_that_names_them(limits: dict[str, float], message: str) -> None:
    with pytest.raises(ValueError) as refused:
        LookingLimits(**limits)
    assert str(refused.value) == message


def test_the_bounds_themselves_and_a_negative_pitch_are_limits() -> None:
    assert LookingLimits(max_yaw_deg=0.0, min_score=0.0) == LookingLimits(0.0, 26.0, 0.0)
    assert LookingLimits(min_score=1.0).min_score == 1.0
    assert LookingLimits(max_pitch_deg=-40.0).max_pitch_deg == -40.0  # the pitch limit is signed: it asks for a head tilted down


def test_the_order_of_the_eyes_and_of_the_corners_of_the_mouth_does_not_matter() -> None:
    turned_and_down = nose_at(200.0, 152.0)
    swapped = FacePoints(
        right_eye=turned_and_down.left_eye,
        left_eye=turned_and_down.right_eye,
        nose_tip=turned_and_down.nose_tip,
        right_mouth_corner=turned_and_down.left_mouth_corner,
        left_mouth_corner=turned_and_down.right_mouth_corner,
    )
    gaze = gaze_of(swapped)
    assert gaze.yaw_deg == pytest.approx(46.0)
    assert gaze.pitch_deg == pytest.approx(-9.5)
    assert gaze == gaze_of(turned_and_down)


def test_the_distance_between_the_eyes_is_the_real_one_when_the_head_is_rolled() -> None:
    # Eyes at (100, 70) and (180, 130): 80 px across and 60 px down, so 100 px apart (a 3-4-5 triangle), with their middle at
    # (140, 100). A nose tip at (165, 144) is 25 px right of that middle, 25 / 100 * 92 = 23, and 44 px under it, which is
    # 44 / 80 = 0.55 of the way down to the mouth at y = 180: no pitch. The method does not correct for the roll.
    rolled = FacePoints(
        right_eye=(100.0, 70.0),
        left_eye=(180.0, 130.0),
        nose_tip=(165.0, 144.0),
        right_mouth_corner=(120.0, 180.0),
        left_mouth_corner=(180.0, 180.0),
    )
    gaze = gaze_of(rolled)
    assert gaze.yaw_deg == pytest.approx(23.0)
    assert gaze.pitch_deg == pytest.approx(0.0)


def test_points_that_fall_together_do_not_divide_by_zero() -> None:
    # Both eyes at (100, 100) and both corners of the mouth at y = 100: the distances are held at 4 px. A nose tip at
    # (102, 102) is 2 / 4 = 0.5 eye distance to the right, 0.5 * 92 = 46, and 2 / 4 = 0.5 of the way down, (0.55 - 0.5) * 95 = 4.75.
    points = FacePoints(
        right_eye=(100.0, 100.0),
        left_eye=(100.0, 100.0),
        nose_tip=(102.0, 102.0),
        right_mouth_corner=(100.0, 100.0),
        left_mouth_corner=(100.0, 100.0),
    )
    gaze = gaze_of(points)
    assert gaze.yaw_deg == pytest.approx(46.0)
    assert gaze.pitch_deg == pytest.approx(4.75)


def test_a_yunet_row_gives_its_five_points_and_its_score_in_the_order_that_opencv_documents() -> None:
    # box x, y, width, height; right eye; left eye; tip of the nose; right corner of the mouth; left corner of the mouth; score
    row = [10, 20, 100, 120, 31, 32, 61, 62, 41, 42, 33, 34, 59, 60, 0.875]  # 0.875 = 7/8, exact in float32 too
    expected = FaceDetection(
        points=FacePoints(
            right_eye=(31.0, 32.0),
            left_eye=(61.0, 62.0),
            nose_tip=(41.0, 42.0),
            right_mouth_corner=(33.0, 34.0),
            left_mouth_corner=(59.0, 60.0),
        ),
        score=0.875,
    )
    assert FaceDetection.from_yunet_row(row) == expected
    # what OpenCV returns is a row of float32
    assert FaceDetection.from_yunet_row(np.array(row, dtype=np.float32)) == expected


@pytest.mark.parametrize("numbers", [0, 13, 14], ids=["empty", "stops inside the points", "stops before the score"])
def test_a_yunet_row_that_stops_before_the_score_is_refused(numbers: int) -> None:
    row = [10, 20, 100, 120, 31, 32, 61, 62, 41, 42, 33, 34, 59, 60, 0.875]
    with pytest.raises(ValueError, match=rf"holds 15 numbers.*this one holds {numbers}$"):
        FaceDetection.from_yunet_row(row[:numbers])
