# The method of this file, `estimate_head_gaze`, and the values of its constants are ported from the `HeadGazeEstimator` class of
# beni-lab (https://github.com/saphid/beni-lab, file beni-droid/src/beni_droid/addressee_detector.py). beni-lab is distributed
# under the MIT License, whose copyright and permission notice follow. The rest of nebi is under the Apache License 2.0 (see
# LICENSE and NOTICE).
#
# MIT License
#
# Copyright (c) 2026 saphid and beni-lab contributors
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

"""Where a head is turned, from the five points that YuNet finds in a face: its yaw, its pitch, and whether the person looks
at the robot. Pure stdlib, so that it runs, and is tested, without OpenCV (the `pet` extra).

Ported from beni-lab's `HeadGazeEstimator.detect_faces`: the arithmetic from the five points of one face to its yaw, its pitch
and its "looking" flag, with its constants. Not ported: the detector (nebi runs its own YuNet, in `pet_ops.py`), the decoding
and the resizing of the picture, the `facing` flag, the filters on the size and the score of a face before it is estimated,
the sorting of the faces (the ones that look first, then the largest), and the rest of beni-lab's file.

The estimate reads the head, not the person's eyes: five face points do not say where the person's eyes look. The picture's
axes are the usual ones: x grows to the right and y grows down, both in pixels of the same picture.

* `yaw_deg` is 0 when the tip of the nose is in line with the middle of the eyes. It is positive when the nose is to the right
  of that middle in the picture and negative when it is to the left, 75 degrees at most either way.
* `pitch_deg` is 0 when the tip of the nose is 0.55 of the way from the line of the eyes to the line of the mouth. It is
  positive when the nose is higher (the head tilts up) and negative when it is lower (the head tilts down), 55 degrees at
  most either way.
* A face looks at the robot when the absolute yaw is at most the `max_yaw_deg` of `LookingLimits`, the pitch is at most its
  `max_pitch_deg` and YuNet's score is at least its `min_score`. The pitch has no lower bound, so with the default limit a
  head tilted down at any angle still looks.

Neither angle corrects for roll, a head tilted toward a shoulder: the yaw is read along the picture's x axis and the pitch
along its y axis.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = [
    "DEFAULT_LOOKING_LIMITS",
    "DETECTOR_MIN_SCORE",
    "LOOKING_MAX_PITCH_DEG",
    "LOOKING_MAX_YAW_DEG",
    "LOOKING_MIN_SCORE",
    "FaceDetection",
    "FacePoints",
    "HeadGaze",
    "LookingLimits",
    "estimate_head_gaze",
]

Point = tuple[float, float]

# NOT CALIBRATED. Every value below is beni-lab's. beni-lab is built for the LZ110, according to its README; the file that the
# values come from does not say what they were tuned on. No check of them on an LZ100, the reference robot of this fork
# (README.md), is recorded. The check with that robot's camera, at 1 m and 2 m, facing it and turned away, is still to be
# recorded on https://github.com/mmaudet/nebi/issues/10: until then, nothing should rely on `looking`.

# Yaw: the nose's offset from the middle of the eyes, in eye distances, times this gives degrees. beni-lab reads an offset of
# 0.48 eye distances as a head turned about 45 degrees (0.48 * 92 = 44.2). The result is clamped to +-YAW_LIMIT_DEG.
YAW_DEG_PER_EYE_DISTANCE = 92.0
YAW_LIMIT_DEG = 75.0

# Pitch: beni-lab takes the tip of the nose to sit NEUTRAL_NOSE_RATIO of the way from the line of the eyes (0) to the line of
# the mouth (1) on a head that is neither up nor down. Each 1.0 that it sits under that is PITCH_DEG_PER_RATIO degrees of
# head tilted down. The result is clamped to +-PITCH_LIMIT_DEG.
NEUTRAL_NOSE_RATIO = 0.55
PITCH_DEG_PER_RATIO = 95.0
PITCH_LIMIT_DEG = 55.0

# Lower bounds, in pixels of the picture, for the distance between the eyes and for the distance from the eyes to the mouth, so
# that points that fall together divide by something. beni-lab resizes the picture to 320 pixels wide before it looks for faces;
# nebi gives the picture as it is, whatever its width.
MIN_EYE_DISTANCE_PX = 4.0
MIN_EYE_TO_MOUTH_PX = 4.0

# When a face looks at the robot: the defaults of `LookingLimits`, which a caller can set. The score limit is YuNet's score for
# the face, from 0 to 1.
LOOKING_MAX_YAW_DEG = 22.0
LOOKING_MAX_PITCH_DEG = 26.0
LOOKING_MIN_SCORE = 0.56

# The score that nebi's detector asks of a face: `_load_face_models` in `pet_ops.py` gives it to YuNet as its score threshold, so
# every face that `nebi who` sees scores at least this much, and a `min_score` under it excludes none of them.
DETECTOR_MIN_SCORE = 0.8


@dataclass(frozen=True)
class FacePoints:
    """The five points YuNet finds in a face, each as (x, y) in pixels of the picture.

    The names are YuNet's. The estimate uses only the middle and the distance of the two eyes, and the height of the two
    corners of the mouth, so the order of the two eyes, and of the two corners, does not matter.
    """

    right_eye: Point
    left_eye: Point
    nose_tip: Point
    right_mouth_corner: Point
    left_mouth_corner: Point


# A row of what OpenCV's `FaceDetectorYN.detect` returns for a face holds 15 numbers: the box (x, y, width, height), the x and y
# of the right eye, the left eye, the tip of the nose, the right corner of the mouth and the left corner of the mouth, in that
# order, then the score. The order is the one that OpenCV documents in modules/objdetect/include/opencv2/objdetect/face.hpp
# (https://github.com/opencv/opencv). `FaceDetection.from_yunet_row` is the one place that reads it.
_YUNET_ROW_LENGTH = 15


@dataclass(frozen=True)
class FaceDetection:
    """One face that YuNet finds, as far as the head gaze needs it: its five points and its score, from 0 to 1."""

    points: FacePoints
    score: float

    @classmethod
    def from_yunet_row(cls, row: Sequence[float]) -> FaceDetection:
        """The points and the score of one row of what OpenCV's `FaceDetectorYN.detect` returns for a face."""
        if len(row) < _YUNET_ROW_LENGTH:
            raise ValueError(
                f"a row of YuNet holds {_YUNET_ROW_LENGTH} numbers, with the five points at 4 to 13 and the score at 14: "
                f"this one holds {len(row)}"
            )
        points = FacePoints(
            right_eye=(float(row[4]), float(row[5])),
            left_eye=(float(row[6]), float(row[7])),
            nose_tip=(float(row[8]), float(row[9])),
            right_mouth_corner=(float(row[10]), float(row[11])),
            left_mouth_corner=(float(row[12]), float(row[13])),
        )
        return cls(points=points, score=float(row[14]))


@dataclass(frozen=True)
class LookingLimits:
    """When a face looks at the robot: its yaw is within `max_yaw_deg` of straight at the camera, its pitch is at most
    `max_pitch_deg` and YuNet's score for it is at least `min_score`. The defaults are the named values above, beni-lab's, and
    these three are what to change to calibrate it.

    The pitch limit is signed (up is positive), so a negative one asks for a head tilted down. The three are the `--max-yaw`,
    `--max-pitch` and `--min-score` of `nebi who`, and the messages that refuse the two that can be refused name those flags.
    """

    max_yaw_deg: float = LOOKING_MAX_YAW_DEG
    max_pitch_deg: float = LOOKING_MAX_PITCH_DEG
    min_score: float = LOOKING_MIN_SCORE

    def __post_init__(self) -> None:
        if self.max_yaw_deg < 0:
            raise ValueError(f"--max-yaw is a number of degrees from 0 up (got {self.max_yaw_deg:g}).")
        if not 0.0 <= self.min_score <= 1.0:
            raise ValueError(f"--min-score is YuNet's score for a face, from 0 to 1 (got {self.min_score:g}).")


DEFAULT_LOOKING_LIMITS = LookingLimits()


@dataclass(frozen=True)
class HeadGaze:
    """Where a head is turned, in degrees (see the module's docstring for the signs), and whether it looks at the robot."""

    yaw_deg: float
    pitch_deg: float
    looking: bool


def _clamp(value: float, limit: float) -> float:
    return max(-limit, min(limit, value))


def estimate_head_gaze(detection: FaceDetection, limits: LookingLimits = DEFAULT_LOOKING_LIMITS) -> HeadGaze:
    """The yaw and the pitch of the head of one face, and whether it looks at the robot under `limits`."""
    points = detection.points
    right_eye_x, right_eye_y = points.right_eye
    left_eye_x, left_eye_y = points.left_eye
    nose_x, nose_y = points.nose_tip
    mouth_right_y = points.right_mouth_corner[1]
    mouth_left_y = points.left_mouth_corner[1]

    eye_mid_x = 0.5 * (right_eye_x + left_eye_x)
    eye_mid_y = 0.5 * (right_eye_y + left_eye_y)
    mouth_mid_y = 0.5 * (mouth_right_y + mouth_left_y)
    eye_dist = max(MIN_EYE_DISTANCE_PX, math.hypot(left_eye_x - right_eye_x, left_eye_y - right_eye_y))
    eye_to_mouth = max(MIN_EYE_TO_MOUTH_PX, mouth_mid_y - eye_mid_y)

    nose_dx_norm = (nose_x - eye_mid_x) / eye_dist
    yaw_deg = _clamp(nose_dx_norm * YAW_DEG_PER_EYE_DISTANCE, YAW_LIMIT_DEG)

    nose_v_ratio = (nose_y - eye_mid_y) / eye_to_mouth
    pitch_deg = _clamp((NEUTRAL_NOSE_RATIO - nose_v_ratio) * PITCH_DEG_PER_RATIO, PITCH_LIMIT_DEG)

    looking = abs(yaw_deg) <= limits.max_yaw_deg and pitch_deg <= limits.max_pitch_deg and detection.score >= limits.min_score
    return HeadGaze(yaw_deg=yaw_deg, pitch_deg=pitch_deg, looking=looking)
