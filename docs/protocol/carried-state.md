# Carried state

How nebi can tell that the robot is lifted, carried or shoved, from what the robot reports of its own pitch, roll and
speed. This note says what the robot's status holds, what nebi's source does with it, where its limits come from, and
what nobody checked: no fact below was checked on a robot that was lifted, carried or shoved, and the limits were not
checked on an LZ100 at all. How the statuses and sources are written is explained in the [index](README.md).

## What the robot reports

- The robot status, `/status/robot/status`, carries the speed of the body in cm/s, its pitch and its roll in 0.1
  degrees, and a body state: 0 released or unpowered, 1 standing up, 2 folding, 3 active. (documented, [robot
  status][ref-status])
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

The carried-state source is off by default.

- `nebi up --carried-source` and `nebi-cockpit serve --carried-source` turn it on, and it stays on until the daemon or
  the cockpit ends. An extension that provides the carried state keeps its place, and the option then warns that it is
  ignored. (code, `enable_carried_source` in [`runtime.py`](../../nebi-cli/src/nebi_cli/runtime.py))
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
  and a speed under 0.22 m/s. A status that is not calm starts the 2.5 s again. (code, `CarryInterlock.update`)
- The answer is unknown, and `nebi status` says so, with no link to the robot, before the first status, and after a
  second without a status when the robot was free. A robot that was locked stays locked when the statuses stop. (code,
  `CarriedSource.carried_state`)
- While the answer is that the robot is carried, `drive`, `turn`, `move`, `jump`, `flip` and the other commands of the
  body are refused with `BEING_CARRIED`, which says what the interlock read. `--ignore-carried` overrides it, and
  `--force` does not. (code, `SafetyGate.precheck` in [`safety_ops.py`](../../nebi-cli/src/nebi_cli/safety_ops.py))
- The idle life does body moves only when the carried state is known to be not carried, which it never was without an
  extension. With the source on, it may do them. (code, `IdleLoop` in [`idle_ops.py`](../../nebi-cli/src/nebi_cli/idle_ops.py))
- The simulator can be tipped, shaken and pushed, with `tilt`, `shake`, `push` and `put_down`, which add to the pitch, the
  roll and the speed of its status. Its status goes out about 12 times a second. (code, `Handling` in
  [`handling.py`](../../nebi-lib/src/nebi/sim/handling.py) and `_simulation_loop` in
  [`robot.py`](../../nebi-lib/src/nebi/sim/robot.py))

## Where the limits come from

- Every limit and every time above is the value of the `SafetyInterlock` class of [beni-lab][bl], at its commit
  [f1673e9][bl-safety] of 2026-12-09, which is under the MIT License. The notice stays in the header of
  `carry_interlock.py` and is listed in `NOTICE`. (code, beni-lab's `safety.py`)
- beni-lab's README calls its robot the LZ110, and its file does not say what the values were tuned on. (code, beni-lab's
  [`README.md`][bl-readme] and `safety.py`)
- beni-lab's comment says that the chassis pitches up to about 42 degrees in a stand or a sit that was asked for, which
  is why the tilt limit rises to 44 degrees for 3 s after a change of posture. That a stand or a sit does so, on an
  LZ100 too, is an assumption. (assumption; the comment of `grant_posture_grace` in beni-lab's [`safety.py`][bl-safety])
- The speed limit, 0.34 m/s, is 0.07 m/s above the largest speed read on a standing LZ100 at rest, 0.27 m/s. (code,
  `SPEED_LIMIT_MPS` in `carry_interlock.py`; observed, as above)

## Where nebi differs

- beni-lab's file has a mode for a robot that is not physical, which releases at once, and a pause of every check for a
  flip. nebi ports neither: it always releases after 2.5 s of calm, and it does not pause the check for a flip. A jump
  or a flip is not a stick, so the interlock does not know that it was asked for. On the simulator a jump did not lock
  the robot and a flip did, on a tilt (a pitch of 352.1 degrees), and it let go after the calm that follows. What an
  LZ100 reports while it jumps or flips was not checked. (code, run on the simulator on 2026-12-29; no ticket yet)
- A stick that something else holds, such as the remote controller or the official app, is not a command for the
  interlock, so what it does to the robot reads as a shove. (assumption; no ticket yet)
- A robot that is lifted and held level and still reads as not carried: nothing in the four triggers looks at it. The
  acceleration of the sensor batch is the signal that the reference documents for it, and nebi does not decode it. (code,
  `telemetry.py` has no decoder for that topic; assumption for the rest; no ticket yet)

## Not checked

- Everything above on an LZ100: what its status reads when it is lifted, carried level, tipped, shaken, shoved or put
  down, and whether the interlock locks and lets go as in the simulator. The check is still to be recorded on [issue
  10][i10].
- Whether a robot that nobody carries is ever locked: standing still, after a stand or a sit, after a jump or a flip, or
  on a floor that is not level. The speed swings above are the only check at rest, and they leave 0.07 m/s of margin.
  The pitch and the roll of a standing LZ100 at rest were not recorded for this.
- How many statuses an LZ100 sends in a second, and whether it leaves gaps. The reference gives no rate for its status,
  and the sway needs 4 within 1.6 s.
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
[bl-readme]: https://github.com/saphid/beni-lab/blob/f1673e948809d21e4ab8f5f312b8a1cb10b48286/README.md
[i10]: https://github.com/mmaudet/nebi/issues/10
