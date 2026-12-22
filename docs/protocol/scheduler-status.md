# Scheduler status

The robot says which mode it is in, whether it stands and whether it is paused on one topic, `/status/scheduler/status`.
When you need to know what the robot is doing now, read it, and do not rely on the answer to a request. This note says
what each field means and which ones nebi reads. How the statuses and sources are written is explained in the
[index](README.md).

## How often

About ten times a second, with a robot standing and one person in view. (observed, LZ100 V26.11.19.01, 2026-12-20,
[issue 10][i10])

## The fields nebi reads

- `current_mode` and `sub_mode` are the mission and its sub-mode. For the camera mission, 0 is Manual, 1 Spotlight and
  2 Follow. Read them to check that Spotlight is on, because the answer to a request only says that the request was
  accepted. (documented, [scheduler status][sched] and [camera modes][guide]) `nebi state` shows them as `mission` and
  `mode`. (code, `compact_state` in [`views.py`](../../nebi-cli/src/nebi_cli/views.py))
- `is_locked` is not a lock. It is 0 when the robot stands, and 1 when it does not stand, is changing posture or is in
  an abnormal state. It describes the robot as it is, whichever button was pressed last.
  (documented, [scheduler status][sched]) It was true while the robot was folded and false while it balanced.
  (observed, LZ100 V26.11.19.01, 2026-12-19, [issue 10][i10]) `nebi state` shows it as `locomotion_locked`. (code,
  `compact_state`)
- `is_paused` is 0 in normal operation and 1 under an emergency stop. (documented, [scheduler status][sched]) It follows
  the pause bit of the [joystick word](joystick-word.md) within 0.2 s. (observed, LZ100 V26.11.19.01, 2026-12-20,
  [issue 10][i10]) nebi keeps "nothing reported yet" apart from "not paused": until the robot sends the field,
  `is_paused` is empty. (code, `_on_status_scheduler_status` in
  [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py))

## The fields nebi does not read

- `request_source`: who asked for the mode, 0 a client, 1 the remote controller, 2 the voice, 3 the robot's own
  behaviour, 4 safety handling. (documented, [scheduler status][sched])
- `ego_active`: whether the robot's autonomous interaction is on, apart from the mission. (documented,
  [scheduler status][sched]) It read 1 throughout the eye checks, in Camera Manual. (observed, LZ100 V26.11.19.01,
  2026-12-19 and 2026-12-20, [comment 2 of issue 10][c2]) The jumps that nobody asked for, and the recordings of the
  [gesture](recordings.md), have no established cause. Nobody checked whether this flag has a part in them.
- `sub_mode_state`: 14 bytes of extra state. In Follow, its first byte tells trailing from parallel. (documented,
  [scheduler status][sched] and [mission request][req])
- `obstacle_avoidance_flags`: whether obstacle avoidance was requested, whether it is in effect, and whether the user's
  control interfered. (documented, [scheduler status][sched])
- `timestamp_ns`: the robot's own clock, in nanoseconds. (documented, [scheduler status][sched]) It counts from the
  robot's start: 135.8 s on a robot that had just started. (observed, LZ100 V26.11.19.01, 2026-12-20,
  [issue 54][i54]) Dating the eye frames on this clock instead of the host's made no difference to the eyes. (observed,
  LZ100 V26.11.19.01, 2026-12-20, [comment 2 of issue 10][c2])

## Before a motion command

The reference asks to check that the robot stands (`is_locked` 0), that it is not paused (`is_paused` 0) and that it is
in Camera Manual or Spotlight. (documented, [camera modes][guide])

The `nebi` command does the same with other data. It refuses to move the robot while its own stop holds
(`ROBOT_PAUSED`, which nebi-lib also gives to the cockpit and to any other client, see the
[joystick word note](joystick-word.md#the-emergency-stop-bit-58)), and unless `--force` is given, when the posture says
that the robot does not stand (`NOT_STANDING`).
It warns when the robot is in a mode other than Manual or ego, since the robot may then override the command. (code,
`precheck` in [`safety_ops.py`](../../nebi-cli/src/nebi_cli/safety_ops.py) and `require_mobile` in
[`motion.py`](../../nebi-cli/src/nebi_cli/motion.py)) The posture comes from the robot's posture report, and not from
`is_locked`.

## Where nebi differs

- nebi also takes `is_locked` from `/status/function/status`, a topic that the reference does not list. What it says on
  an LZ100 was not recorded. (code, `_on_status_function_status` in
  [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py); [issue 75][i75])

## Not checked

- What the scheduler status holds while nobody is in view.
- What `request_source` reads when the robot starts a mode by itself.

[sched]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/status/scheduler/status
[req]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/mission/request
[guide]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#camera-mode-guide
[i10]: https://github.com/mmaudet/nebi/issues/10
[i54]: https://github.com/mmaudet/nebi/issues/54
[i75]: https://github.com/mmaudet/nebi/issues/75
[c2]: https://github.com/mmaudet/nebi/issues/10#issuecomment-7883837037
