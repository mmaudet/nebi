# Carried state

How nebi can tell that the robot is lifted, carried or shoved, from what the robot reports of its own pitch, roll and
speed. This note says what the robot's status holds, what nebi's source does with it, where its limits come from, and
what nobody checked: no fact below was checked on a robot that was lifted, carried or shoved, and the limits were not
checked on an LZ100 at all. How the statuses and sources are written is explained in the [index](README.md).

## What the robot reports

- The robot status, `/status/robot/status`, carries the speed of the body in cm/s, its pitch and its roll in 0.1
  degrees, and a body state: 0 released or unpowered, 1 standing up, 2 folding, 3 active. (documented, [robot
  status][ref-status]) nebi's own table gives 2 another meaning: see "Where nebi differs".
- The trip distance of the same status also counts the small continuous balancing movements of a robot that stands
  upright. (documented, [robot status][ref-status])
- A second topic gives the acceleration, the angular velocity and the attitude of the body, in samples of 100 Hz sent
  in packets of 25 Hz. (documented, [sensor batch][ref-batch])
- Mondo's reference and its list of fault codes, read on 2026-12-29, describe no field, topic or code as telling that
  the robot is lifted, carried, shaken, shoved or falling. The nearest are the fault of a flip that failed, with an
  abnormal attitude or a fall after landing, and `abnormal_flags` of the robot status, a number of body abnormalities
  that is 0 for none, whose bits the reference does not explain. It also says that status updates may have gaps.
  (documented, [reference][ref] and [fault codes][hms])
- With no command sent, the speed of a standing LZ100 swings by up to 0.20 m/s either way, and once read 0.27. Its
  signed mean over one second stayed below 0.09 m/s, in three recordings at rest, 78 s in all. (observed, LZ100
  V26.11.19.01, 2026-12-19 and 2026-12-20, [issue 10][i10]; the
  [guide](../guides/lz100-v26-11.md#a-standing-robot-is-never-still) has them)

## What nebi does

The carried-state source is off by default, and it only locks: it says that the robot is carried, or that it does not
know, and never that the robot is free.

- `nebi up --carried-source` turns it on and saves the choice with the target, in `~/.config/pynebi/agent.json`, so
  that a bare `nebi up` and the `nebi up` that other commands run on their own keep it. `nebi up --no-carried-source`
  forgets the choice. `nebi-cockpit serve --carried-source` turns it on in the cockpit and saves nothing. A source that
  is on stays on until the daemon or the cockpit ends, so turning it off takes effect at the next start of the daemon,
  and the command warns about it when the source is on. An extension that provides the carried state keeps its place, and the option then
  warns that it is ignored. `nebi status` says whether the daemon has the source on, `carried_source`, and whether the
  choice is saved, `saved_carried_source`. (code, `cmd_up` in [`cli.py`](../../nebi-cli/src/nebi_cli/cli.py) and
  `enable_carried_source` in [`runtime.py`](../../nebi-cli/src/nebi_cli/runtime.py))
- It reads `pitch_deg`, `roll_deg`, `velocity_mps` and `robot_state` of the telemetry, which nebi decodes from the status
  above, to 0.1 degree and 0.01 m/s. (code, the decoder of `/status/robot/status` in
  [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py))
- Each new status goes to the interlock with the speed without its sign, whether a stick of the body is off its centre
  (the left stick, the yaw and the body roll, looked at every 20 ms), whether `robot_state` changed since the last
  status, and whether the robot has a task of its own: docked, tracking, a game, a mission other than the camera's or
  idle's, or a camera mode other than Manual. (code, `CarriedSource.poll` in
  [`carried_source.py`](../../nebi-cli/src/nebi_cli/carried_source.py) and `autonomy_reason` in
  [`idle_ops.py`](../../nebi-cli/src/nebi_cli/idle_ops.py))
- The interlock locks on the first of four triggers that fires. A **tilt**: the pitch or the roll reaches 22 degrees, or
  44 for 3 s after the posture changed. A **jolt**: with no command and no change of posture, the pitch and the roll
  move 11.5 degrees or more between two statuses that come at most 0.5 s apart, to a tilt of 10 degrees or more that is
  larger than the one before. A **sway**: with no command, no change of posture and no task of its own, 3 of the steps
  between the statuses of the last 1.6 s are swings, out of at least 4 statuses; a swing is a step of 5 degrees of roll,
  or of 11 degrees of pitch and roll together. A **speed**: the same conditions, and 0.34 m/s or more. After a command,
  the jolt, the sway and the speed wait for 1.8 s. (code, `CarryInterlock.update` in
  [`carry_interlock.py`](../../nebi-cli/src/nebi_cli/carry_interlock.py))
- It lets go after 2.5 s in a row of calm statuses: a pitch under 17.5 degrees, a roll under 9.5, no step of 5.5 or more
  and a speed under 0.22 m/s. A status that is not calm starts the 2.5 s again, and so does a gap of more than 0.5 s
  between two statuses: the 2.5 s are counted over statuses that follow each other. (code, `CarryInterlock.update`)
- A jump or a flip that was sent does not lock the robot. nebi's motion controller keeps which of the two was sent last
  in the session and when, whoever sent it: `nebi`, a button of the cockpit, the gamepad or a script. The interlock
  pauses its checks for 1.5 s after a jump and 5.0 s after a flip, counted from the send. In that time it keeps its lock
  as it was and records no status, and a calm spell that was running starts again after the pause. This says what was
  sent, and not what the robot did with it. (code, `MotionController.last_stunt` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py), `CarriedSource.poll` and `CarryInterlock.grant_stunt_grace`)
- The answer is that the robot is carried, with what the interlock read, only while the interlock is locked. Otherwise
  it is unknown, never "not carried": `nebi status` says `carried: null`, and the reason says that no sign of being
  carried does not say that the robot is free, since nobody checked what an LZ100 reports when it is lifted. It is
  unknown too with no link to the robot, before the first status, and after a second without a status when the robot was
  free. A robot that was locked stays locked when the statuses stop. (code, `CarriedSource.carried_state`)
- So turning the source on can only add refusals. With the robot calm, a stunt is refused with `CARRIED_UNKNOWN` unless
  `--ignore-carried` is given, as with no source; a body move goes through with a warning that the carried check is
  unavailable; and the idle life does no body move, since it does them only when the carried state is known to be not
  carried, which it never was without an extension. (code, `SafetyGate.precheck` in
  [`safety_ops.py`](../../nebi-cli/src/nebi_cli/safety_ops.py) and `IdleLoop` in
  [`idle_ops.py`](../../nebi-cli/src/nebi_cli/idle_ops.py))
- While the answer is that the robot is carried, `drive`, `turn`, `move`, `jump`, `flip` and the other commands of the
  body are refused with `BEING_CARRIED`, which says what the interlock read. `--ignore-carried` overrides it, and
  `--force` does not. (code, `SafetyGate.precheck`)
- The simulator can be tipped, shaken and pushed, with `tilt`, `shake`, `push` and `put_down`, which add to the pitch, the
  roll and the speed of its status. Its status goes out about 12 times a second. It changes `robot_state` at once when it
  stands up or sits down, with no transition and no lean. Its flip turns the pitch or the roll through a full circle in
  0.75 s, and its jump only changes its posture. (code, `Handling` in
  [`handling.py`](../../nebi-lib/src/nebi/sim/handling.py), `_simulation_loop` in
  [`robot.py`](../../nebi-lib/src/nebi/sim/robot.py) and `step_physics` in
  [`physics.py`](../../nebi-lib/src/nebi/sim/physics.py))

## Where the limits come from

- Every limit and every time of the interlock above, except those of a stunt, is the value of the `SafetyInterlock`
  class of [beni-lab][bl], at its commit [f1673e9][bl-safety] of 2026-12-09, which is under the MIT License.
  (assumption; beni-lab's [`safety.py`][bl-safety] and [`LICENSE`][bl-licence])
- The notice of that license stays in the header of `carry_interlock.py` and is listed in `NOTICE`. (code,
  `carry_interlock.py` and the `NOTICE` files)
- beni-lab's README calls its robot the LZ110, and its file does not say what the values were tuned on. (assumption;
  beni-lab's [`README.md`][bl-readme] and [`safety.py`][bl-safety])
- beni-lab's comment says that the chassis pitches up to about 42 degrees in a stand or a sit that was asked for, which
  is why the tilt limit rises to 44 degrees for 3 s after a change of posture. That a stand or a sit does so, on an
  LZ100 too, is an assumption. (assumption; the comment of `grant_posture_grace` in beni-lab's [`safety.py`][bl-safety])
- The two times of a stunt, 1.5 s for a jump and 5.0 s for a flip, are the ones that beni-lab's action sets for its
  interlock before it sends the stunt. It sets two more after it, and waits 0.95 s after a jump. A comment there says
  that physical LZ110 flips are pulses of 9 frames that take about 2.6 to 3.4 s. (assumption; beni-lab's
  [`actions.py`][bl-actions])
- The speed limit, 0.34 m/s, is 0.07 m/s above the largest speed read on a standing LZ100 at rest, 0.27 m/s. (code,
  `SPEED_LIMIT_MPS` in `carry_interlock.py`; observed, as above)

## Where nebi differs

- Mondo's reference calls the body state 2 "folding". nebi's `RobotPostureState` names it `JOINT_POS_CTRL`, a scripted
  pose while the robot stands up, and its [GLOSSARY](../../GLOSSARY.md) names it so too. The comment of that enum records it
  as verified live on an LZ110, firmware V26.10.28.04, on 2026-11-16; nothing else records it. The carried-state source
  does not depend on which of the two is right: it takes every change of `robot_state` for a stand or a sit.
  (documented, [robot status][ref-status], for the reference; observed, LZ110 V26.10.28.04, 2026-11-16, recorded only in
  the comment of `RobotPostureState` in [`types.py`](../../nebi-lib/src/nebi/types.py), for nebi's table; no ticket yet)
- beni-lab's interlock counts the calm spell of its release across a gap between two statuses, so a robot that is silent
  for a while and then sends one calm status can be let go at once. nebi restarts the spell after a gap of more than
  0.5 s, so the 2.5 s are made of statuses that follow each other. (code, `CarryInterlock.update` and `REPORT_GAP_MAX_S`;
  assumption for beni-lab, [`safety.py`][bl-safety]; no ticket yet)
- beni-lab pauses every check, with `flip_grace_until`, for a stunt that its own action sends. The action sets the pause
  to 1.5 s ahead for a jump and 5.0 s for a flip before it sends the stunt, waits for it (0.95 s after a jump, up to 3.8
  s after a flip on a physical robot), and sets the pause again, 1.0 s ahead for a jump and 2.0 s for a flip. During the
  pause its interlock answers "not locked". nebi sets the pause once, from the moment the stunt was sent, to 1.5 s for a
  jump and 5.0 s for a flip, and keeps its lock as it was. It does not wait for a stunt to end, so it has no second
  setting, and the pause that follows a jump is shorter than beni-lab's, which is about 1.95 s from the send. What an
  LZ100 reports while it jumps or flips was not checked. (code, `CarryInterlock.grant_stunt_grace`; assumption for
  beni-lab, [`actions.py`][bl-actions] and [`safety.py`][bl-safety]; no ticket yet)
- A jump or a flip that something else sends, such as the remote controller or the official app, is not seen by nebi,
  so what it does to the robot may read as a tilt, a jolt or a shove. (assumption; no ticket yet)
- beni-lab's file has a mode for a robot that is not physical, which releases at once, a callback when the interlock
  engages, and log lines. nebi ports none of them: it always releases after 2.5 s of calm, and it logs nothing of it.
  (code, `carry_interlock.py`; assumption for beni-lab, [`safety.py`][bl-safety]; no ticket yet)
- beni-lab's interlock answers whether it is locked, and a robot that it does not lock is the usual case. nebi's source
  answers that the robot is carried or that it does not know, and never that it is free. A later ticket, once the check
  on an LZ100 is recorded, may let it answer that the robot is free, which would take away the `CARRIED_UNKNOWN` refusal
  of stunts and let the idle life do body moves. (code, `CarriedSource.carried_state`; assumption for beni-lab,
  [`safety.py`][bl-safety]; no ticket yet)
- A stick that something else holds, such as the remote controller or the official app, is not a command for the
  interlock, so what it does to the robot reads as a shove. (assumption; no ticket yet)
- A robot that is lifted and held level and still reads as not carried: nothing in the four triggers looks at it. The
  acceleration of the sensor batch is the signal that the reference documents for it, and nebi does not decode it. (code,
  `telemetry.py` has no decoder for that topic; assumption for the rest; no ticket yet)

## Not checked

- Everything above on an LZ100: what its status reads when it is lifted, carried level, tipped, shaken, shoved or put
  down, and whether the interlock locks and lets go as in the simulator. The check is still to be recorded on [issue
  10][i10].
- Whether a robot that nobody carries is ever locked: standing still, after a stand or a sit, after the pause of a jump
  or a flip, or on a floor that is not level. The speed swings above are the only check at rest, and they leave 0.07 m/s
  of margin to the speed limit. The pitch and the roll of a standing LZ100 at rest were not recorded for this.
- Whether a robot that is carried and then put down is let go. The release tests the raw speed of one status against 0.22
  m/s, which is 0.02 m/s over the 0.20 that a resting LZ100 swings by, and below the 0.27 that was read once. The
  [guide](../guides/lz100-v26-11.md#a-standing-robot-is-never-still) advises a mean over one second, which the release
  does not take. So a robot at rest may fail the calm test on a status, and start its 2.5 s again, more often than the
  simulator shows.
- What an LZ100 reports while it jumps or flips, and whether 1.5 s and 5.0 s from the send cover it: beni-lab's comment
  gives 2.6 to 3.4 s for a physical LZ110 flip.
- How many statuses an LZ100 sends in a second, and whether it leaves gaps. The reference gives no rate for its status,
  the sway needs 4 within 1.6 s, and a gap of more than 0.5 s starts the release again. The simulator's rate is about 12
  a second; the rate of the poll of the source, every 20 ms, follows from it and not from the robot.
- What `robot_state` does when an LZ100 is lifted. Any change of it gives the grace of 3 s, which hides the jolt, the
  sway and the speed, and a tilt of less than 44 degrees.
- Whether the swing count and the calm limits fit a robot that is carried by hand: they are beni-lab's, and its file
  does not say what they rest on.

[ref]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md
[ref-status]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/status/robot/status
[ref-batch]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/data/robot/sdk_sensor_batch
[hms]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/hms-fault-codes.en.md
[bl]: https://github.com/saphid/beni-lab
[bl-safety]: https://github.com/saphid/beni-lab/blob/f1673e948809d21e4ab8f5f312b8a1cb10b48286/beni-droid/src/beni_droid/safety.py
[bl-actions]: https://github.com/saphid/beni-lab/blob/f1673e948809d21e4ab8f5f312b8a1cb10b48286/beni-droid/src/beni_droid/actions.py
[bl-readme]: https://github.com/saphid/beni-lab/blob/f1673e948809d21e4ab8f5f312b8a1cb10b48286/README.md
[bl-licence]: https://github.com/saphid/beni-lab/blob/f1673e948809d21e4ab8f5f312b8a1cb10b48286/LICENSE
[i10]: https://github.com/mmaudet/nebi/issues/10
