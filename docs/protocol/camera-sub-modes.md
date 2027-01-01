# Camera sub-modes and mission acknowledgement

The robot runs one mission at a time, and the camera mission has sub-modes: Manual, Spotlight and Follow. This note
says what each one does, what nebi sends, and what the robot's answer to a request proves. To use them, read the
[tracking guide](../guides/tracking.md). How the statuses and sources are written is explained in the
[index](README.md).

## What the robot does

- The reference exposes two missions, 1 (Camera) and 3 (Pet). (documented, [mission request][req])
- The camera sub-modes are 0 Manual, 1 Spotlight and 2 Follow. (documented, [mission request][req])
- In Manual you drive with the joystick. In Spotlight the camera keeps the selected target in frame and the joystick
  still drives. (documented, [camera modes][guide])
- Being in sub-mode 0 does not make the robot obey. When it is acting on its own, in an interaction or in a fallback
  replay, it can ignore a manual command. (documented, [camera modes][guide])
- In Spotlight the body stayed in place while the camera kept a person in frame, for 10 s with the person standing
  still and for 14.5 s with the person walking until they left the picture. The mode and the tracking held in every
  sample, the camera turned by 147 degrees, and the person was 0.054 of the picture's width from the centre on average.
  (observed, LZ100 V26.11.19.01, 2026-12-20, [issue 10][i10])
- On one earlier try the robot moved at the moment Spotlight started, at 0.14 m/s. (observed, LZ100 V26.11.19.01,
  2026-12-19, [issue 10][i10]) A standing robot at rest
  [swings as much](../guides/lz100-v26-11.md#a-standing-robot-is-never-still), so it was probably the balancing.
  (assumption)
- Follow makes the robot drive after the target, trailing it (`mode_params[0]` is 0) or alongside (1).
  (documented, [mission request][req]) It was not checked on the robot. (the open item of [issue 10][i10])
- A camera that follows somebody does not show that Spotlight is on. In Manual, with nothing selected, a standing
  robot turns its camera towards a person by itself: 226 degrees of camera movement in 22 s. (observed, LZ100
  V26.11.19.01, 2026-12-20, [issue 10][i10]) The sub-mode in the [scheduler status](scheduler-status.md) tells them
  apart.
- When Spotlight loses its target, tracking stops at once, and the robot goes back to Manual by itself about 5 s later.
  Seen in one try. (observed, LZ100 V26.11.19.01, 2026-12-20, [issue 10][i10])

## What an acknowledgement proves

- A `result_code` of 0 says the request was accepted. It does not say that the mode is on. (documented,
  [request ack][ack])
- After a result of 0, read `current_mission_id` and `current_sub_mode` in the same answer, then the scheduler status
  for as long as the mode matters. (documented, [mission request][req])
- Manual was acknowledged with result 0, mission 1 and sub-mode 0, four times. Spotlight, sent as sub-mode 1, was
  acknowledged with sub-mode 1, and the scheduler status reported 1 for 6, 8 and 10 s. (observed, LZ100 V26.11.19.01,
  2026-12-19, [issue 10][i10])
- nebi checks both answers. A non-zero result raises `MISSION_REJECTED`. An answer that shows another sub-mode than the
  one asked for raises `SUB_MODE_NOT_APPLIED`. (code, `require_accepted` and `require_applied` in
  [`_mission.py`](../../nebi-lib/src/nebi/domains/_mission.py))

## What nebi sends

- Manual (0), Spotlight (1) and ego interaction (6). Spotlight carries nine zero bytes of `mode_params`, and Manual
  carries none unless a caller asks for a drive mode. (code, `set_follow_mode` in
  [`tracking.py`](../../nebi-lib/src/nebi/domains/tracking.py) and `start_manual_camera_mode` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py))
- Follow is refused before anything is sent, with `FOLLOW_NOT_AVAILABLE`. Any other number is refused with
  `UNKNOWN_SUB_MODE`. (code, `request_mission` in [`_mission.py`](../../nebi-lib/src/nebi/domains/_mission.py))
- nebi used to number the sub-modes differently and sent Spotlight as 5. The robot acknowledged it with sub-mode 0 and
  stayed in Manual, in six tries, seated and standing. (observed, LZ100 V26.11.19.01, 2026-12-19, [issue 10][i10]) The
  old names `FOLLOW_TRAIL`, `FOLLOW_PARALLEL`, `FOLLOW_LEAD` and `FOLLOW_ORBIT` still import, and never become a number.
  (code, `CameraSubMode` in [`types.py`](../../nebi-lib/src/nebi/types.py))
- Sub-mode 6, ego interaction, is not in the reference. The reference has an `ego_active` flag in the scheduler status,
  apart from the mission. nebi sends 6 for `nebi mode ego` and for the cockpit's Pet mode button. (code,
  `start_ego_mode` in [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py)) What it does on the LZ100 was not
  checked.

## Where nebi differs

- Pet sub-modes. nebi sends 0 for companion mode. It used to send 1 to return to the dock and 2 to leave it, and since
  [issue 122][i122] `return_to_dock` and `undock` refuse with `DOCK_UNSUPPORTED` and send nothing. (code, `PetSubMode` in
  [`types.py`](../../nebi-lib/src/nebi/types.py), `return_to_dock` and `undock` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py)) The reference lists 0 (idle) and 2 (return to the base and
  dock) for the Pet mission, and no 1, and it says nothing of leaving a dock. (documented, [mission request][req]) So
  nebi's "leave the dock" sent what the reference calls docking, and its "return to the dock" sent a number that the
  reference does not list. Not checked on the LZ100. ([issue 72][i72]) `nebi dock`, `nebi undock`, `POST
  /api/motion/dock` and `/undock` (which answer 501) and the cockpit's two buttons (off, with a title that says they
  are not verified) give the same refusal, and nebi-ai has no tool for either. The plan for after a check with a base is
  that `dock` sends 2. ([issue 122][i122])
- The requests that carry any mission are not refused. `set_mission`, `POST /api/motion/mission` and the cockpit's
  System tab send the Pet sub-mode that they are given, 1 and 2 included. (code, `set_mission` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py))
- Follow is the one sub-mode of the reference that nebi does not send: it answers `FOLLOW_NOT_AVAILABLE`, because
  Follow drives the robot and nobody has checked it on a robot. (code, `NebiFollowUnavailableError` in
  [`exceptions.py`](../../nebi-lib/src/nebi/exceptions.py))

## Not checked

- Follow, trailing and alongside, on the robot.
- What the drive mode and the control orientation of Manual do on the LZ100. nebi does not send them by default.
- Docking with a base: which sub-mode of the Pet mission an LZ100 docks with, whether it arrives, and how it leaves a
  dock, which the reference does not say (after [issue 72][i72] and [issue 122][i122]).

[req]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/mission/request
[ack]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/mission/request_ack
[guide]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#camera-mode-guide
[i10]: https://github.com/mmaudet/nebi/issues/10
[i72]: https://github.com/mmaudet/nebi/issues/72
[i122]: https://github.com/mmaudet/nebi/issues/122
