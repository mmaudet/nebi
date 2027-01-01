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
- nebi sets `telemetry.is_locked` from this status alone. A status that leaves the field out reads as standing, as a
  number that is missing reads 0, and the refusals of `stand` and of driving read the value as before. (code,
  `_on_status_scheduler_status` in [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py); [issue 114][i114])
- `/status/function/status` has an `is_locked` field too. (code, `FunctionStatusData` in
  [`function_status.proto`](../../nebi-lib/proto/md/protocol/status/function_status.proto))
- The [reference][ref] has no entry for that topic, so nothing says that its `is_locked` agrees with the one of the
  scheduler status. (inferred from a search of the reference for the topic, made on 2026-12-31)
- nebi keeps the function status's value apart, in `telemetry.function_status_is_locked`, which nothing reads:
  `nebi state --full` and `telemetry` of `GET /api/status` show it. It is empty until a function status that carries
  the field arrives, it follows the latest one, so that a status that leaves the field out empties it, and it is empty
  again when the session ends, as `is_paused` is. The simulator sends no function status. (code,
  `_on_status_function_status` in [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py), `_teardown_session_only` in
  [`client.py`](../../nebi-lib/src/nebi/client.py); [issue 114][i114])
- `is_paused` is 0 in normal operation and 1 under an emergency stop. (documented, [scheduler status][sched]) It follows
  the pause bit of the [joystick word](joystick-word.md) within 0.2 s. (observed, LZ100 V26.11.19.01, 2026-12-20,
  [issue 10][i10]) nebi keeps "nothing reported yet" apart from "not paused": until the robot sends the field,
  `is_paused` is empty. (code, `_on_status_scheduler_status` in
  [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py))
- `ego_active` and `obstacle_avoidance_flags` are fields 8 and 9 of the schema. Nothing read them until
  [issue 102][i102]. (code, `SchedulerStatusData` in
  [`scheduler_status.proto`](../../nebi-lib/proto/md/protocol/status/scheduler_status.proto))
- `ego_active` says whether the robot's autonomous interaction is on, apart from the mission: 0 no, 1 yes. (documented,
  [scheduler status][sched]) It read 1 throughout the eye checks, in Camera Manual. (observed, LZ100 V26.11.19.01,
  2026-12-19 and 2026-12-20, [comment 2 of issue 10][c2]) The jumps that nobody asked for, and the recordings of the
  [gesture](recordings.md), have no established cause. Nobody checked whether this flag has a part in them.
- nebi keeps `ego_active` as `telemetry.ego_active`, true or false. It is empty when the latest status does not carry
  the field, and again when the session ends, as for `is_paused`: the page then shows `--`, and the API and `nebi state`
  show null. `GET /api/status` has it in `telemetry`, the cockpit shows it as "Ego active" in the Robot status of the
  System tab, and `nebi state` shows it as `ego_active`, like the `state` that every reply carries, the one of
  `nebi status` too. (code, `_on_status_scheduler_status` in
  [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py), `_teardown_session_only` in
  [`client.py`](../../nebi-lib/src/nebi/client.py), `status_dict` in
  [`connection_manager.py`](../../nebi-cockpit/src/nebi_cockpit/connection_manager.py), `renderStatusGrid` in
  [`telemetry.js`](../../nebi-cockpit/src/nebi_cockpit/static/js/telemetry.js) and `compact_state` in
  [`views.py`](../../nebi-cli/src/nebi_cli/views.py); [issue 102][i102])
- The notes of [open_ineb][ineb] say that the robot starts its own follow when it gets motion 132 (behind) or 133
  (beside) on `/cmd/motion/play_cmd`, only with `ego_active` at 1 and a person locked a moment before, and that this
  happens standing, with no driving input. The project is for rooted robots. Nobody checked any of it here: it is why
  the flag is shown, and the second part of [issue 102][i102] is meant to try it. The repository has no licence, so
  nothing is copied from it. (assumption; the follow, `ego_active` and the locked person: [section 5][ineb5];
  standing: [section 1][ineb1]; rooted: the [README][ineb-readme])
- `obstacle_avoidance_flags` is one byte of flags. Bit 0 says that obstacle avoidance was requested, bit 1 that it is in
  effect and bit 2 that the user's control interfered. Bit 3 says that the four-state representation is supported, which
  the reference does not explain, and bits 4 to 7 read 0. (documented, [scheduler status][sched])
- nebi keeps the flags as the number that the robot sends, in `telemetry.obstacle_avoidance_flags`, and reads none of
  its bits. It is empty like `ego_active` (`--` on the page, null in the API and in `nebi state`), and 0 is a reading.
  It is shown where `ego_active` is: in `telemetry` of `GET /api/status`, in the cockpit as "Obstacle flags", and as
  `obstacle_avoidance_flags` in the `state` of `nebi state` and of every other reply. (code, same functions as for
  `ego_active`; [issue 102][i102])

## The fields nebi does not read

- `request_source`: who asked for the mode, 0 a client, 1 the remote controller, 2 the voice, 3 the robot's own
  behaviour, 4 safety handling. (documented, [scheduler status][sched])
- `sub_mode_state`: 14 bytes of extra state. In Follow, its first byte tells trailing from parallel. (documented,
  [scheduler status][sched] and [mission request][req])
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

- Until [issue 114][i114], nebi also took `is_locked` from `/status/function/status`, so that whichever of the two
  topics arrived last decided whether the robot stood. It no longer does: the bullet on `/status/function/status`
  above says where that value goes. (code, `_on_status_function_status`; [issue 75][i75])
- The simulator sets `ego_active` to 1 only in camera sub-mode 6, the ego interaction, and to 0 otherwise, where an
  LZ100 read 1 in Camera Manual. It reports 0 for `obstacle_avoidance_flags`, or the number that a test sets, and models
  none of the bits that the reference documents. So a test on the simulator says nothing about what either field reads
  on a robot. No ticket yet. (code, `publish_slow_telemetry` in
  [`sim/telemetry.py`](../../nebi-lib/src/nebi/sim/telemetry.py); observed, LZ100 V26.11.19.01, 2026-12-19 and
  2026-12-20, [comment 2 of issue 10][c2]; documented, [scheduler status][sched])

## Not checked

- What the scheduler status holds while nobody is in view.
- What `request_source` reads when the robot starts a mode by itself.
- Whether the firmware sends `ego_active` at 0 or leaves the field out when the flag is off, what it reads outside
  Camera Manual, and what it reads in sub-mode 6: only a 1 was seen. The page shows `--` for a field that a status
  leaves out, and off for a 0.
- What an LZ100 reports in `obstacle_avoidance_flags`, if it sends the field at all, bit by bit, and whether bit 0
  follows the `nav_flag` that nebi sends in the joystick word, where its speed gear sits (see the
  [joystick word note](joystick-word.md#where-nebi-differs)). Since [issue 122][i122] nebi sends 1 there, the value of
  Standard, and refuses the two other gears until this is read back on a robot ([issue 10][i10]).
- Whether a follow, by camera sub-mode 2 or by motion 132 or 133, needs `ego_active` at 1, as the notes of open_ineb say
  of the motions ([issue 102][i102]).
- Whether an LZ100 sends `/status/function/status` at all, and what its `is_locked` holds next to the one of the
  scheduler status. `nebi state --full` shows both, and the [recording of what the robot sends by
  itself](passive-recording.md) settles it ([issue 114][i114]).

[ref]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md
[sched]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/status/scheduler/status
[req]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/mission/request
[guide]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#camera-mode-guide
[i10]: https://github.com/mmaudet/nebi/issues/10
[i54]: https://github.com/mmaudet/nebi/issues/54
[i75]: https://github.com/mmaudet/nebi/issues/75
[i102]: https://github.com/mmaudet/nebi/issues/102
[i114]: https://github.com/mmaudet/nebi/issues/114
[i122]: https://github.com/mmaudet/nebi/issues/122
[c2]: https://github.com/mmaudet/nebi/issues/10#issuecomment-7883837037
[ineb]: https://github.com/k5njm/open_ineb/blob/d942b4459a0ab4215892241986f9e596291c804e/docs/behaviors.md
[ineb1]: https://github.com/k5njm/open_ineb/blob/d942b4459a0ab4215892241986f9e596291c804e/docs/behaviors.md#1-the-core-architecture-ego-mode--cmdmotionplay_cmd
[ineb5]: https://github.com/k5njm/open_ineb/blob/d942b4459a0ab4215892241986f9e596291c804e/docs/behaviors.md#5-follow--tracking-mode-triggers-speed-obstacle-avoidance--stair-climbing
[ineb-readme]: https://github.com/k5njm/open_ineb/blob/d942b4459a0ab4215892241986f9e596291c804e/README.md
