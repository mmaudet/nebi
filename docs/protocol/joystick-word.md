# The joystick word

nebi drives the robot with one 64-bit number, the joystick word, sent as `/cmd/rc/joystick`. It carries the sticks, the
stunts and a few switches that matter for safety. This note says what the bits do, and where nebi names them
differently from the [reference][joy]. nebi's own layout is the `JOY_*` constants in
[`types.py`](../../nebi-lib/src/nebi/types.py). How the statuses and sources are written is explained in the
[index](README.md).

## What the bits do

- Bits 0 to 38 hold four sticks, bits 39 to 49 the roll and the height, bit 50 a jump and bits 51 to 53 a flip (1 front,
  2 back, 3 left, 4 right). nebi puts them where the reference does. (documented, [joystick][joy])
- The reference asks for 50 words a second. After 500 ms with no new word, the robot counts the joystick as lost.
  (documented, [joystick][joy] and [quick start][quick])
- A jump flag is held for 10 words and a flip for 9. After a jump the robot ignores a new one for about 0.42 s, after a
  flip for about 2.5 s, and does not queue it. (documented, [joystick][joy]) nebi holds them the same way. (code,
  `jump` and `flip` in [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py))
- Bit 62 with bit 50 makes a standing long jump. It needs the robot to be nearly still, or the robot does an ordinary
  jump. (documented, [joystick][joy]) Bit 62 alone did nothing visible: no turn, one try, standing. (observed, LZ100
  V26.11.19.01, 2026-12-20, [issue 10][i10] and [issue 34][i34])
- Bit 63 is `no_liveview`, the preview switch, inverted. nebi clears it from every word, so the live view stays on.
  (documented, [joystick][joy]; code, `JOYSTICK_WIRE_MASK` in [`types.py`](../../nebi-lib/src/nebi/types.py))

## The emergency stop, bit 58

- The reference calls it `ispause`. (documented, [joystick][joy]) The robot's `is_paused` follows it: 1 within 0.2 s of
  setting the bit, 0 within 0.2 s of clearing it, in four changes seated and two standing. (observed, LZ100
  V26.11.19.01, 2026-12-20, [issue 10][i10])
- Standing, the robot kept balancing in place at the same height for 4 s, in one try. The pause does not cut the
  motors. Nobody tried it while the robot walks, jumps or sits. (observed, LZ100 V26.11.19.01, 2026-12-20,
  [issue 10][i10])
- A pause did not survive a reconnection: paused, link closed for 2 s, then a new nebi session whose bit starts at 0,
  and the first status already read `is_paused` 0. Whether the end of the session or the new bit released it is not
  known. (observed, LZ100 V26.11.19.01, 2026-12-20, [issue 10][i10])
- Stand up moved a paused robot and ended its pause. The robot was folded with `is_paused` true when somebody clicked
  Stand up in the cockpit. The status showed `MOTOR_RESET` with the pause still reported, then `BALANCING` 2 s later
  with the pause gone. Nobody clicked Resume, and the cockpit's log has no `POST /api/motion/resume`. What ended the
  pause, the stand bit or something else in the firmware, is not known, and nobody tried another move during a pause.
  (observed, LZ100 V26.11.19.01, 2026-12-21, cockpit at 2bc9cec, [issue 93][i93] and
  [its record on issue 10][i10c])
- nebi flips the bit once when a stop is asked and none holds. A second E-STOP changes nothing, and only Resume flips
  it back (the cockpit's button, or `POST /api/motion/resume`). A client keeps the bit across its own reconnections, and
  a new client starts at 0. The answer says what the robot reports (`is_paused` true, false or empty), and when it is
  not true, it warns that the robot may still move. (code, `PauseSwitch` in
  [`_pause.py`](../../nebi-lib/src/nebi/domains/_pause.py), `emergency_stop` and `resume` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py); [issue 19][i19])
- A stop outlives the link. If it was asked while the robot was out of reach, or if the robot comes back without the
  pause, nebi sends it in the next session, half a second after its start or a little later, once the robot has said
  that it is not paused. A client that lost the link goes on trying to reconnect as long as a stop waits, where it
  otherwise gives up after five attempts. Resume takes the stop back, and a release never goes out later by itself.
  (code, `PauseSwitch`, and `_auto_reconnect_loop` in [`client.py`](../../nebi-lib/src/nebi/client.py); ran on the
  simulator, 2026-12-20; [issue 66][i66]) Not tried on a robot.
- The cockpit does the same when somebody connects anew, and keeps the stop for the same robot, by its serial number. A
  stop asked before the first connection, or while a connection is being made, goes to the robot that is then
  connected. So does one for a robot that gave no serial number. The stop is lost when the cockpit or the `nebi up`
  process ends. (code, `emergency_stop` in
  [`connection_manager.py`](../../nebi-cockpit/src/nebi_cockpit/connection_manager.py); ran on the simulator,
  2026-12-20; [issue 66][i66])
- While the stop holds, nebi-lib refuses every request that moves the robot, with a `NebiRobotPausedError` (code
  `ROBOT_PAUSED`) whose hint names Resume, and sends nothing: no change of the stand bit, no stunt, no stick. The
  requests are standing up, folding, a jump, a flip, a turn, a stick that is not centred or another height (a value
  that is not a number is neither), a switch to any mission or sub-mode other than Camera Manual (the pet mission, ego
  interaction, self-calibration, the RL control, Spotlight), the start of a game and its input, and a trajectory replay.
  The cockpit's page and its HTTP API get the refusal from there, and so do the `nebi` command and nebi-ai, which calls
  its commands. What ends a movement goes through: E-STOP, Resume, centred sticks, Camera Manual and closing the
  session. Resume starts nothing by itself, because nothing was sent. (code, `_refuse_while_paused` in
  [`_base.py`](../../nebi-lib/src/nebi/domains/_base.py) and the controllers that call it; ran
  on the simulator, 2026-12-21; [issue 93][i93] and [its record on issue 10][i10c]) Only standing up is known to move a
  paused robot. The refusal of every other request is a precaution. (assumption) Not refused, because they move nothing
  by themselves: the speed gear (Standard, the one that nebi sends) and the flags of the word, which change how a
  centred stick is read, a target that is selected or released, a game or a replay that is paused or ended, and the
  settings of the LEDs, the sound and the camera. (assumption) The dock and the undock are not in the list of refused
  requests: since [issue 122][i122] the Pet mission with sub-mode 1 or 2, which is what they sent, is refused at any time
  with `DOCK_UNSUPPORTED`, and before this check, by `return_to_dock`, `undock`, `set_mission` and `request_mission`. The
  [note on camera sub-modes](camera-sub-modes.md#where-nebi-differs) says why. (code, `set_mission` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py), which calls `refuse_dock_request` in
  [`_mission.py`](../../nebi-lib/src/nebi/domains/_mission.py) before `_refuse_while_paused`)
- A stop is looked at again after every wait that comes before what a request sends. A stand-up from a folded robot
  whose latch is at 0 (the remote folded it) raises the bit for about 100 ms and then drops it, which is the edge that
  stood the LZ100 up: a stop that is asked between the two steps, or while the request waits for the lock of the bit,
  refuses the drop, and the bit stays raised, which a folded robot ignores. A game's start looks again once the robot
  has answered its mission request, which takes up to 2.5 s. (code, `_set_stand_fold_bit` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py) and `_control` in
  [`games.py`](../../nebi-lib/src/nebi/domains/games.py); ran on the simulator, 2026-12-22; [issue 93][i93] and
  [its record on issue 10][i10c])
- The simulator does what that robot did. A stand-up that reaches a folded robot whose pause is on stands it up and ends
  the pause, at once, where the robot took about 2 s from `MOTOR_RESET` to `BALANCING`. The refusal above means that
  nebi's own clients never send that stand-up during a pause, so a test has to feed the simulator a frame itself. (code,
  `apply_joystick_state` in [`robot.py`](../../nebi-lib/src/nebi/sim/robot.py); ran on the simulator, 2026-12-21;
  [issue 93][i93] and [its record on issue 10][i10c])
- The `nebi` command refuses a motion command while the stop holds, with `ROBOT_PAUSED`, except `nebi mode manual`,
  which ends what the robot does by itself. Since [issue 93][i93] it refuses `nebi sit` too, as nebi-lib does. It also
  refuses a `nebi up` that would replace the connection (another robot, or `--reconnect`), because a new session starts
  with the bit at 0 and could release the pause, and `nebi down`, also while the robot is out of reach, because the stop
  would end with the process. No command releases it. Whoever refuses, nebi-lib (`nebi sit`) or the precheck (`nebi
  drive`), the words are the same: the message and the hint of the `NebiRobotPausedError`, then that no command releases
  it. (code, `precheck` and `paused_error` in [`safety_ops.py`](../../nebi-cli/src/nebi_cli/safety_ops.py),
  `_refuse_while_paused` and `shutdown` in [`session_ops.py`](../../nebi-cli/src/nebi_cli/session_ops.py); ran on the
  simulator, 2026-12-20 to 2026-12-22)
- Whether the robot reads the bit as a level or reacts to its changes is not known: both fit what was measured. (code,
  the docstring of `PauseSwitch`) This is why nebi flips the bit once and leaves it alone.

## Stand and fold, bit 59

- The reference calls it `islock`: 0 requests standing, 1 requests folding. (documented, [joystick][joy])
- A new session that began with the bit at 0 stood a folded robot up. (observed by upstream, 2026-11-16, according to
  the docstring of [`latch.py`](../../nebi-lib/src/nebi/latch.py); the model and the firmware are not recorded there)
  Upstream's explanation is that the robot remembers the last value it received, across sessions. (assumption)
- So nebi puts the last value it sent to that robot in every word, from the first heartbeat, and keeps it in a file
  between runs. (code, `read_latch` in [`latch.py`](../../nebi-lib/src/nebi/latch.py)) To fold, it raises the bit and
  keeps it. To stand, it lowers the bit, after raising it for a moment when it was already 0, so that the robot sees a
  change. (code, `sit` and `stand` in [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py)) The dead-man layers and
  this latch are described in the [nebi README](../../nebi-lib/README.md#architecture). Since [issue 124][i124], a person
  who says whether the robot is seated or standing puts that answer in the first heartbeat in place of the value of the
  file, which [a session that does not drive](#a-session-that-does-not-drive) sets out.

## A session that does not drive

- A session sends joystick words even when nothing drives. The transport puts one in each heartbeat, every 200 ms,
  and in each acknowledgement. While the controller has sent no word for 0.25 s, that word is the hold word: the sticks
  centred and the one-shot triggers cleared, with the stand or fold bit, the pause bit, the gear, the height and the
  roll as they were. So every session of nebi sends words, `nebi tools status` and `nebi tools tap` included, and the
  simulator's `last_joystick_ts` moves for any client. (code, `send_heartbeat_probe`, `send_ack_only`,
  `joystick_hold_word` and `JOYSTICK_HOLD_AFTER_S` in [`ucp.py`](../../nebi-lib/src/nebi/transport/ucp.py); ran on the
  simulator, 2026-12-31; [issue 112][i112])
- The docstring of `send_heartbeat_probe` says that the robot publishes each of these words as `/cmd/rc/joystick`.
  (assumption) Nobody checked it on an LZ100.
- A frame of the motion layer is a word that `MotionController` sends: a stick, a stand or a fold, a stunt, a pause, or
  the neutral frame at the end of a session that sent a frame before. `close()`, a lost link and the hand-off to the
  home network send that neutral frame only when the session sent a frame, with the stream or with one command. A
  session that sent none ends with the hold words alone. Before [issue 112][i112] the neutral frame went out whatever
  the session had done. (code, `neutral_at_session_end` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py), `_teardown_session_only` and `_on_ucp_link_lost` in
  [`client.py`](../../nebi-lib/src/nebi/client.py); ran on the simulator, 2026-12-31; [issue 112][i112])
- The hold word is not harmless. It carries the stand or fold bit at the last value that nebi sent to this robot, and
  the pause bit at 0, from the first heartbeat, before the robot has reported any posture. So a session that does not
  drive can stand up, fold or unpause a robot that something else changed since nebi last sent to it, the official app
  or a button of the robot or of its remote. The simulator does all three: it stands up a folded robot when the latch
  says 0, folds a standing one when the latch says 1, and releases a pause that another controller set, because it
  toggles the pause at each change of bit 58. (code, `read_latch` in [`latch.py`](../../nebi-lib/src/nebi/latch.py),
  `prepare_new_session` in [`ucp.py`](../../nebi-lib/src/nebi/transport/ucp.py), `apply_joystick_state` in
  [`robot.py`](../../nebi-lib/src/nebi/sim/robot.py); ran on the simulator, 2026-12-31, the tests named `known_hazard` in
  [`test_tools_tap.py`](../../nebi-cli/tests/test_tools_tap.py); [issue 112][i112]) Nobody checked it on an LZ100 with a
  session that sends no frame. The code records two stand-ups of a real robot at a reconnect: the docstring of
  [`latch.py`](../../nebi-lib/src/nebi/latch.py) (seen 2026-11-16) and a comment in `ucp.py` (2026-11-17), and a pause did
  not survive a reconnection (observed, LZ100 V26.11.19.01, 2026-12-20, [issue 10][i10], above). This is a property of
  every session of nebi, `nebi tools status` and `nebi tools tap` included, and the simulator pins it as a known hazard so
  that a change of the transport turns the tests over. A change of the transport is a ticket of its own. What to check
  before a session that drives nothing is in the [protocol of the passive recording](passive-recording.md#before-you-run-it).
- Since [issue 123][i123], every session says what its first heartbeat carries, and saying it changes nothing on the wire.
  One line, which the library logs as `nebi.first_heartbeat` and the commands and the cockpit print, gives bit 59 and bit 58
  as sent and where each comes from. Bit 59 comes from the entry of this robot in the latch file (`own`, with its age), from
  the entry that was saved last for another address when there is none for this one (`borrowed`), or from nothing (`none`,
  so 0: a loopback address and the simulator keep no latch). Bit 58 is 0 in a new session, and 1 when the same client
  reconnects with its pause on. The facts are also in the reply of the `nebi up` that makes a session (`first_heartbeat`; a
  later `nebi up` of the same session leaves them out) and in that of `nebi status`, in the answer of `POST /api/connection`
  and in `/api/status` (`connection.first_heartbeat`), in the report of `nebi tools status` and `nebi tools tap`, and in
  what `nebi setup-wifi` prints (`provision.first_heartbeats`). `kept_stop` says that the cockpit or the daemon keeps a stop
  for this robot, which goes out once the session is up, so after this heartbeat: `waiting` until it went out, `sent` after
  that, and null when there is none for this robot and after Resume. The line that the library logs says it too, in the
  words of `waiting` and with "if it is meant for this robot", since the program tells its client before the connection,
  when the serial number of the robot that answers is not always known yet. (code, `first_heartbeat` in
  [`first_heartbeat.py`](../../nebi-lib/src/nebi/first_heartbeat.py), `read_latch` in
  [`latch.py`](../../nebi-lib/src/nebi/latch.py), `connect` in [`ucp.py`](../../nebi-lib/src/nebi/transport/ucp.py),
  `_attach` and `connection_summary` in
  [`connection_manager.py`](../../nebi-cockpit/src/nebi_cockpit/connection_manager.py); ran on the simulator, 2027-01-01;
  [issue 123][i123])
- The client also warns, once per session, when the first posture report that reads FOLDED or BALANCING differs from what
  the heartbeats carried: FOLDED with bit 59 at 0, or BALANCING with it at 1, the pair that the motion layer uses to
  reconcile the latch (`latch_for_posture`). The warning names both values, changes no bit and sends nothing, and what it
  says of the difference depends on where bit 59 came from. With the robot's own entry, the robot may have been changed
  outside nebi since nebi last sent to it. With a borrowed entry, with none, or with no latch for the address, bit 59 was
  a guess and not a value that nebi sent to this robot. (code, `first_report_warning` in
  [`first_heartbeat.py`](../../nebi-lib/src/nebi/first_heartbeat.py), `_check_first_posture_report` in
  [`client.py`](../../nebi-lib/src/nebi/client.py), `_reconcile_latch` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py); ran on the simulator, 2027-01-01; [issue 123][i123]) It cannot
  tell a change before the session from a change by the first heartbeat itself. The simulator obeys a joystick word at
  once, so a robot that the app changed with words obeys the first heartbeat before its first report reaches the client,
  and the report agrees with it: no warning. The warning fires on the simulator for a robot whose posture was set without
  a word, which is how the tests model a button of the robot. (ran on the simulator, 2027-01-01, `test_first_heartbeat.py`
  in [nebi-lib](../../nebi-lib/tests/test_first_heartbeat.py) and
  [nebi-cli](../../nebi-cli/tests/test_first_heartbeat.py)) Whether an LZ100 acts on the first heartbeat before its first
  status arrives is not checked ([issue 10][i10]), and the warning only helps if a robot reports its posture before it acts
  on the first heartbeat.
- Since [issue 124][i124], a person can say where the robot is, and bit 59 of the first heartbeat is then their answer, not a
  guess from the latch: seated is 1 (fold) and standing is 0 (stand). `nebi up`, `nebi tools status` and `nebi tools tap`
  take `--posture seated|standing`, and without it they ask on a terminal, pre-selected from the latch entry with its age
  and where it comes from, so that Enter keeps it. The connection dialog of the cockpit asks at every connect and posts
  `posture` in `POST /api/connection`, and a program tells its client with `AsyncNebiClient.note_posture_answer()` or
  `connect_flow(posture=...)`. The answer is also where the joystick state of the session starts, and nebi saves it as
  the entry of the robot when the robot has a key, so that a reconnect of the same process starts from it. The facts of
  the first heartbeat then say `answer` as the source of bit 59. A session with no answer, because nobody was asked (a
  script, an agent, `POST /api/connection` without `posture`, a command without a terminal), keeps the latch as before
  and says so: "Nobody said whether the robot is seated or standing", on stderr and in the log of the cockpit, and in the
  reply, which is `posture_warning` and `warnings` for `nebi up`, `posture_warning` in the report of the two tools, and
  `warnings` in the answer of `POST /api/connection`. The built-in simulator is no robot and is asked nothing. A wrong
  answer is not refused: it is sent, and the warning of the first posture report appears when that report differs, in
  words that name the answer. The question does not cover the pause, which starts at 0 as before, nor the two routes that
  connect to a robot for another purpose, `nebi setup-wifi` and the cockpit's wake-up over Bluetooth. (code,
  `PostureAnswer` and `answered` in [`latch.py`](../../nebi-lib/src/nebi/latch.py), `posture_default` and
  `unanswered_warning` in [`first_heartbeat.py`](../../nebi-lib/src/nebi/first_heartbeat.py), `connect` in
  [`ucp.py`](../../nebi-lib/src/nebi/transport/ucp.py), [`posture.py`](../../nebi-cli/src/nebi_cli/posture.py), `_connect` in
  [`routes_connection.py`](../../nebi-cockpit/src/nebi_cockpit/routes_connection.py); ran on the simulator, 2027-01-02;
  [issue 124][i124]) On the simulator a right answer keeps the robot where it is, whatever the latch says: the
  app folded the robot and the latch says standing, and the answer seated keeps it folded with bit 59 at 1; the app
  stood it up and the latch says folded, and the answer standing keeps it standing with bit 59 at 0; and when the latch
  is right, the matching answer changes nothing. (ran on the simulator, 2027-01-02, the four cases in
  [`test_tools_tap.py`](../../nebi-cli/tests/test_tools_tap.py)) What an LZ100 does with the first heartbeat, with an
  answer or without one, is not checked ([issue 10][i10]), and a person's answer can be wrong. Learning the posture
  before the first heartbeat, so that nobody has to be asked, is not part of this change ([issue 10][i10]).

## Where nebi differs

- Channels 1 and 2. The reference calls bits 11 to 21 turning speed and bits 22 to 32 gimbal yaw. nebi calls them
  sideways movement (`lx`) and yaw rate (`rx`). `nebi drive left` and `right` and the A and D keys use the first. `nebi
  turn`, the 180° button and the left and right arrow keys use the second. (documented, [joystick][joy]; code, `turn` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py) and `DRIVE_AXES` in
  [`locomotion_ops.py`](../../nebi-cli/src/nebi_cli/locomotion_ops.py)) Which of the two turns the body on an LZ100 was
  not recorded: the timed turn is waiting for its check on the robot. ([issue 34][i34] and [issue 72][i72])
- Bits 56 and 57. The reference calls them `nav_flag`, a navigation level with three values: off (0), obstacle
  avoidance (1) and automatic jumping (2). nebi puts its speed gear there: Soft 0, Standard 1, Sport 2. So Soft would
  send "off" and Sport "automatic jumping", as the reference reads them. (documented, [joystick][joy]; code,
  `SpeedGearWire` in [`types.py`](../../nebi-lib/src/nebi/types.py)) What an LZ100 does with each value was not
  recorded. ([issue 72][i72]) The reference puts the speed gear on bits 54 and 55, which it calls `max_speed` (see
  below), so the gear of nebi may not be the gear of the robot. (documented, [joystick][joy]; assumption) Since
  [issue 122][i122], `set_speed_gear` refuses Soft and Sport with `SPEED_GEAR_UNSUPPORTED` and sends nothing, so only
  Standard and Default, which goes out as Standard, reach the robot.
  `nebi gear soft`, `nebi gear sport` and `POST /api/motion/speed_gear` with 1 or 3 give the same refusal, and the
  cockpit's Soft and Sport buttons are off, with a title that says they are not verified. (code, `set_speed_gear` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py)) `nebi state` shows `gear` from nebi's own setting, not from
  a reading of the robot. (code, `compact_state` in [`views.py`](../../nebi-cli/src/nebi_cli/views.py))
- Bits 54 and 55. The reference calls them `max_speed` and ties them to the speed gear. (documented,
  [joystick][joy]) nebi calls them a posture command: it writes 1 during the short first step of a stand sequence that
  starts with bit 59 at 0, and 2 when it folds the robot. (code, `_set_stand_fold_bit` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py)) What the robot does with it was not recorded.
  ([issue 72][i72])
- Bits 60 and 61. With bit 60 at 0 the robot reads the camera's vertical stick as an angle, and at 1 as a speed. Bit 61
  is the third-person mode. (documented, [joystick][joy]) The reference names them `pitch_input_is_stick` and
  `third_person_mode`, asks for "version 2" support before the second reading of bit 60 is used, and describes no effect
  of bit 61. (documented, [joystick][joy]) nebi called the first one an action button until [issue 122][i122], and
  `JoystickState` and `JOY_PITCH_IS_STICK_BIT` now name it like the reference. It always sends 0: no client sets it, and
  nothing in nebi confirms "version 2". It calls the second one the roll mode (`roll_mode`), which the library and the
  `/ws/control` socket of the cockpit still take. The simulator then tilts the body with `lx`. On the wire `lx` stays on
  its own channel, so a robot should go on driving with it (assumption). The cockpit's page no longer sets it: its "Roll
  tilt" switch is off, with a title that says it is not verified, so the page sends `roll_mode` false. (code,
  `JoystickState` in [`types.py`](../../nebi-lib/src/nebi/types.py), `parse_joystick` in
  [`ws_routes.py`](../../nebi-cockpit/src/nebi_cockpit/ws_routes.py); [issue 72][i72] and [issue 122][i122])
- The reference words bit 59 as a request. nebi's code treats a change of the bit as the trigger, and raises it for a
  moment before it lowers it. (code, comments in `stand` and `sit`) Whether the LZ100 follows the level or the change
  was not recorded. ([issue 75][i75]) On a folded robot, the raise before the lowering does nothing, whichever it follows:
  a raised bit asks for a fold and the robot is folded already. The answer would only let `stand` drop the raise, which
  it could if the robot follows the level and could not if it follows the change. (assumption; code, `stand` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py))

## Not checked

- Which stick turns the body, and which one moves it sideways, on an LZ100.
- Where the speed gear of an LZ100 is set: the reference puts it on bits 54 and 55, and nebi sent its gears on bits 56
  and 57 (after [issue 72][i72] and [issue 122][i122]; the check is on [issue 10][i10]).
- What an LZ100 does with each value of `nav_flag`, and above all with 0 (Soft) and 2 (Sport), which nebi no longer
  sends (the check is on [issue 10][i10]). The check asks for the sticks centred, a clear floor in case a value makes the
  robot move by itself, the `obstacle_avoidance_flags` of the scheduler status read back after each value, and the gear
  set back to Standard at the end. Whether a 2 on those bits had a part in the two spontaneous jumps recorded on
  [issue 10][i10], on 2026-12-19 and 2026-12-20, is not known: the records do not say which gear was set (after
  [issue 72][i72] and [issue 122][i122]).
- Whether the robot reports the gear that nebi sets. The [user guide][ug] gives the scheduler status a field of 14 bytes,
  `sub_mode_state`, and one byte of its Manual layout holds the current speed gear. (documented, [user guide][ug]) nebi's
  decoder of that status reads the mode, the sub-mode, the three flags and `obstacle_avoidance_flags`, and none of those
  bytes. (code, `_on_status_scheduler_status` in [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py)) Which bits of
  the word that byte follows is not known.
- Whether bit 61 does anything on an LZ100, and what "version 2" of bit 60 means (after [issue 122][i122]; the checks
  are on [issue 10][i10]).
- What the pause does while the robot walks, jumps or sits.
- What ended the pause of 2026-12-21: the stand bit of Stand up, or the firmware once the robot balanced (after
  [issue 93][i93] and [its record on issue 10][i10c]).
- What a paused robot does with each other move, a stick, a jump, a flip, a mission, a turn or a fold. nebi refuses them
  all during a pause, so none was tried (after [issue 93][i93] and [its record on issue 10][i10c]).
- Whether a pause survives a reconnection that keeps bit 58 at 1 (after [issue 19][i19]).
- Whether the robot reads bits 58 and 59 as levels or as changes.
- What the robot does with a session whose joystick words are all hold words, as those of `nebi tools status` and `nebi
  tools tap` are, and whether it reports a fault for it, `0xF0030402` ("Control lost", documented, [fault list][hms])
  above all (after [issue 112][i112] and [issue 10][i10]).
- Whether the hold words of such a session stand up, fold or unpause an LZ100 whose posture or pause something else
  changed, as the simulator does (after [issue 112][i112]).
- Whether the first status report of an LZ100 reaches nebi before or after the robot acts on the first heartbeat. On the
  simulator the robot acts first when the app changed it with words, and then the report agrees with the heartbeat and
  nebi's warning stays silent (after [issue 123][i123]). The warning only helps if a robot reports its posture before it
  acts on the first heartbeat, which nobody has checked on an LZ100 ([issue 10][i10]). The same doubt covers the pause:
  nebi says what bit 58 carried, and has no warning for a pause that something else set.
- Whether an LZ100 keeps its posture when bit 59 of the first heartbeat is the answer of a person and the latch says
  the opposite, as the simulator does, and what it does with a wrong answer (after [issue 124][i124] and
  [issue 10][i10]). The answer is a better source for bit 59 than the latch, not a proof that the robot stays where it
  is.
- Whether the first frames of a session can change the pause, and whether a change of bit 58 releases a pause that the
  remote or the phone app set. nebi assumes both, so it listens to the robot for half a second before it sends a stop
  that waited.

[joy]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/rc/joystick
[quick]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#quick-start
[ug]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/MONDO%20SDK%20User%20Guide.en.md
[hms]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/hms-fault-codes.en.md
[i10]: https://github.com/mmaudet/nebi/issues/10
[i10c]: https://github.com/mmaudet/nebi/issues/10#issuecomment-7937426329
[i19]: https://github.com/mmaudet/nebi/issues/19
[i34]: https://github.com/mmaudet/nebi/issues/34
[i66]: https://github.com/mmaudet/nebi/issues/66
[i72]: https://github.com/mmaudet/nebi/issues/72
[i75]: https://github.com/mmaudet/nebi/issues/75
[i93]: https://github.com/mmaudet/nebi/issues/93
[i112]: https://github.com/mmaudet/nebi/issues/112
[i122]: https://github.com/mmaudet/nebi/issues/122
[i123]: https://github.com/mmaudet/nebi/issues/123
[i124]: https://github.com/mmaudet/nebi/issues/124
