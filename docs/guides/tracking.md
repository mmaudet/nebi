# Tracking a person: select, Spotlight, and how to stop

The Follow tab of the cockpit mixes three things. This guide covers two: selecting a person, and Spotlight, where only
the camera moves. It also says how to stop them. Follow, where the robot would drive after the person, is refused by
nebi (`FOLLOW_NOT_AVAILABLE`) until it has been checked on a robot.

Facts are marked as in the [protocol notes](../protocol/README.md#how-a-fact-is-written): *observed* is a check on an
LZ100 on firmware V26.11.19.01 with its date ([issue 10][i10]), *documented* is Mondo's public reference, *code* is what
nebi does, and *assumption* is what nobody checked. Every command below ran on the simulator (`nebi up --sim`); the
checks on a robot are listed [at the end](#what-was-checked-on-a-robot).

## Select a person

In the cockpit:

1. Open the **Follow** tab. **Visible targets** lists the people and pets that the robot detects, each with a number.
2. Click **Lock** beside one, or click the person in the video. A click on an empty part of the picture selects that
   point instead.
3. The row reads **Locked**, and the video shows a "Tracking #" badge with the number.

On the command line:

```bash
nebi targets          # who is in view, with their numbers
nebi track 3          # select number 3, from that list
nebi track 0.5,0.6    # select a point of the image: x,y from 0 to 1, 0,0 is the top left
```

`nebi track` alone does not hold. With no cockpit page open and no `nebi follow` running, nebi releases the target 2
seconds later, and says so in a warning. (code, the follow watchdog below)

If it fails, `TARGET_NOT_IN_VIEW` means that the number is not in the list, that the list is older than 2 seconds, or
that the robot reports that target as lost: nothing is sent then, and the message says which. Run `nebi targets` again,
which leaves out the entries that the robot reports as lost, or `nebi look --annotate` for a picture with the boxes,
their numbers and a grid. `SELECTION_REFUSED` means that the robot refused. (code, `lock_target` in
`nebi.domains.tracking` and `targets` in `nebi_cli.perceive_ops`;
[target selection note](../protocol/target-selection.md))

On an LZ100, tracking started within half a second of the selection. (observed, 2026-12-19 and 2026-12-20,
[target selection note](../protocol/target-selection.md))

## Spotlight: the camera follows, the body stays

Spotlight keeps the selected person in the picture by turning the camera. The robot does not drive after them: it
drives when you drive it. (documented, [camera modes][guide]; observed, 2026-12-20)

In the cockpit, select a person, then choose **Spotlight** ("Keeps the target framed") under **Follow mode**. **Manual**
("You drive") leaves it. On the command line:

```bash
nebi follow spotlight --for 30s     # keep the person in frame for 30 s, then release them
nebi follow spotlight               # the same until you press Ctrl+C
```

- With nobody selected, `nebi follow` selects the nearest person, or the nearest pet if no person is in view, and says
  so. It skips an entry that the robot reports as lost. With nobody in view, or only lost entries, it answers
  `NO_TARGET`. If the robot does not start tracking within 3 s, it answers `TRACKING_NOT_STARTED`. (code, `follow` in
  `nebi_cli.locomotion_ops`)
- It runs in the foreground and ends with `stopped_reason` `duration`, `interrupted` (Ctrl+C) or `released` (the target
  was lost, somebody released it or put the robot in another mode, or another follow took its place). With `--for`, or
  while the follow is still starting, Ctrl+C is an error, `INTERRUPTED`, and the exit code is 130. (code,
  `_follow_in_foreground` in `nebi_cli.cli`)
- When it ends, the target is released and the camera goes back to Manual. Whoever drives the robot goes on driving, and
  a robot that somebody put in another mode, such as companion or ego, stays in it. (code, `_end_follow` in
  `nebi_cli.locomotion_ops`)
- `--detach` returns at once. The follow then lasts only while a cockpit page is open or a script sends heartbeats.
- A paused robot is refused: `ROBOT_PAUSED`. (code, `SafetyGate` in `nebi_cli.safety_ops`) nebi-lib refuses the Follow and
  Spotlight modes of a paused robot too, for the cockpit's routes as well, and lets Manual through. (code,
  `set_follow_mode` in `nebi.domains.tracking`)
- The camera following somebody does not prove that Spotlight is on. In Manual, with nothing selected, a standing robot
  turns its camera towards a person by itself. (observed, 2026-12-20) Check `mode` in `nebi state`, which reads
  `SPOTLIGHT`, or the chip at the top left of the video, which reads "Camera · Spotlight".

## What stops a follow

- **Unlock** cancels the selection: the button in the Follow tab, the unlock icon under the video, or the key `U`.
  (code, `unlock_target` in `nebi.domains.tracking`) After a target that was lost, the LZ100 went back to Manual by
  itself about 5 s later. (observed, 2026-12-20) Whether it does after an Unlock was not recorded.
- **Manual** leaves Spotlight: the button in the Follow tab, or `nebi unfollow`, which also centres the sticks and
  releases the target. (code, `unfollow` in `nebi_cli.locomotion_ops`)
- **Ctrl+C** on `nebi follow`, or the end of its `--for`.
- **Another `nebi follow`** takes the place of the one that runs, which ends with `stopped_reason: released`, or with
  `FOLLOW_CANCELLED` when it is still starting. If the new one then fails as it starts, no `nebi follow` holds the
  robot any more: the follow watchdog below releases it, unless a cockpit page answers. (code, `follow` in
  `nebi_cli.locomotion_ops`)
- **The follow watchdog.** With no cockpit page that answers, no `nebi follow` and no heartbeat for 2 seconds, the
  cockpit centres the sticks, asks for Manual and releases the target, and tries again every second until the robot
  shows it. A robot that somebody put in another mode in the meantime stays in it: only its target is released. A page
  that is open counts, even if it did not start the follow. After `nebi stop`, `nebi unfollow` or the end of a
  `nebi follow`, nothing counts any more: when the robot has not shown the release about 2 seconds later, the watchdog
  asks for it again. It does not sit the robot and does not touch the emergency stop. It watches only what this cockpit
  started: a follow started from the robot's remote or from the phone app is left alone. (code, `follow_watchdog.py` in
  `nebi-cockpit`) `control` in the cockpit's `/api/status` shows whether it is armed, and why it last stopped something.
- **`nebi stop`** centres the sticks, asks for Manual, releases the target, silences speech and pauses the robot's idle
  life. It does not wait for the robot: `nebi state` shows whether the target is released. Docking, companion and ego
  go on: there, a robot only loses a target that nebi selected. A `nebi follow` that is still starting is given up:
  `FOLLOW_CANCELLED`. (code, `stop` and `follow` in `nebi_cli.locomotion_ops`)
- **The emergency stop** (the E-STOP button, Esc twice, or `nebi estop`) pauses the robot, and **Resume** in the cockpit
  releases it. Asked while the robot is out of reach, it goes out when the robot is connected again. nebi does not
  release the target on a pause, but `nebi unfollow` and `nebi mode manual` still work on a paused robot. Whether the
  robot ends Spotlight on a pause was not checked. What a pause does to the body, and when nebi sends a stop again, is
  in the [joystick word note](../protocol/joystick-word.md#the-emergency-stop-bit-58). A `nebi follow` that is still
  starting gives up, and releases what it asked for, unless somebody selected a target or asked for Spotlight since:
  that is theirs. (code, `follow` in `nebi_cli.locomotion_ops`)

## What was checked on a robot

On the LZ100, V26.11.19.01 ([issue 10][i10]). The numbers are in the notes on the
[camera sub-modes](../protocol/camera-sub-modes.md) and on [selecting a target](../protocol/target-selection.md).

- 2026-12-19: Spotlight went on and held, standing. Manual, then the cancel of the selection, left the robot in Manual
  with no target.
- 2026-12-20: Spotlight with a person standing still, then walking until they left the picture. The camera turned and
  kept them near the centre, and the body did not drive.
- 2026-12-20: when the person left the picture, tracking stopped at once, and the robot was back in Manual 5 s later.
  It did not select them again when they came back.

Not checked on a robot:

- Follow.
- A person who comes back within 4 s of being lost.
- The watchdog: [issue 10][i10] records no page closed and no `nebi follow` killed on a robot. It does not say either
  whether `nebi follow`, `nebi track`, `nebi unfollow` and `nebi stop` were used. They ran on the simulator for this
  guide.
- What the Detect and Positioning menus of the Follow tab do. The Detect menu is off in the page until it is checked. See
  [Where nebi differs](../protocol/target-selection.md#where-nebi-differs).

[i10]: https://github.com/mmaudet/nebi/issues/10
[guide]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#camera-mode-guide
