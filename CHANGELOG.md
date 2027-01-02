# Changelog

This file lists what the fork [mmaudet/nebi](https://github.com/mmaudet/nebi) changes from
[lukaville/nebi](https://github.com/lukaville/nebi). Upstream has no changelog at b0b73b3, the commit the fork starts
from. Section 4(b) of the Apache License 2.0 asks that modified files carry a notice that they were changed; this file
records the fork's changes, next to the git history. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the fork publishes nothing to PyPI, so nothing below is a
release.

## Fork changes since upstream b0b73b3

### Added

- A banner under the README title: this is a maintained fork of lukaville/nebi, it publishes nothing to PyPI, and its
  reference robot is an LZ100 on firmware V26.11.19.01 (#1).
- `CHANGELOG.md`, this file (#1).
- `CLAUDE.md` and `docs/agents/` (issue tracker, triage labels, domain docs): the instructions for coding agents (#1).
- `GLOSSARY.md`, the words of the protocol and of the code, and `docs/adr/0001-maintained-fork.md`, the decisions that
  make this a maintained fork (#1).
- `docs/upstream.md`: the log of the contacts with upstream and of the follow-ups planned (#1).
- A line in the READMEs of nebi-ai, nebi-voice and nebi-patch saying that the package is frozen in this fork (#1).
- Guides in `docs/guides/`: from the box to a cockpit on the home Wi-Fi, Spotlight and how to stop it, and what an LZ100
  on V26.11 does differently, with troubleshooting by symptom (#29, #30, #32). Notes on the protocol in
  `docs/protocol/`: what Mondo's reference says, what nebi does and what was seen on a real robot (#31).
- `docs/cockpit-api.md`, every route of the cockpit and its WebSockets, written by `scripts/cockpit_api_doc.py` from the
  OpenAPI schema, which now describes the routes, their fields and their error codes. `scripts/check.sh` fails when the
  page is out of date (#28).
- nebi-cockpit: the follow watchdog releases a target that was selected through this cockpit, and ends its Spotlight,
  2 s after the last control client is gone (an open page, a `nebi follow` that runs, or a script that calls `POST
  /api/control/heartbeat`). `/api/status` says in `control` whether it watches something and why it last stopped (#20).
- nebi-lib: `AsyncNebiClient.add_publish_listener()` calls a function for every message that the client publishes (#20).
- nebi-cockpit: a red banner with a Resume button while the robot is paused by an emergency stop, `POST
  /api/motion/resume`, and `telemetry.is_paused` and `estop_unconfirmed` in `/api/status` (#19).
- nebi-lib: `motion.stop_asked` and `motion.stop_waits` say whether an emergency stop has not ended, and whether it has
  not been sent yet (#66).
- nebi-lib: `tracking.is_tracking` says whether the robot tracks a target, and `tracking.has_target` whether it does or
  may be about to (#73).
- nebi-lib: `MotionController.turn()`, the timed turn that the cockpit and `nebi turn` share (#34).
- nebi-lib and nebi-cockpit: `refresh_hz`, from 5 to 50, in `set_color()` and `POST /api/eyes/color`: how often a held
  eye colour is sent (#50).
- nebi-cli: `nebi follow` runs until Ctrl+C or for `--for 30s`, and releases the target when it ends. `--detach` returns
  at once, as before. Through `nebi run` and the agent API a follow needs a duration, so nebi-ai's `robot_follow` tool,
  which gives none, is refused (#33).
- A smoke test of the cockpit's page in Chromium, against the simulator: `scripts/check-ui.sh`, and a CI job (#16).
- `scripts/audit.sh`: pip-audit on every package of `uv.lock`, in CI too. CI also runs every Monday, and
  `.github/dependabot.yml` asks for one pull request a week for the lock and one for the GitHub Actions (#7, #8).
- nebi-lib: a probe of target selection and Spotlight for a real robot, in `nebi-lib/tests/robot`. It is skipped unless
  `NEBI_ROBOT_HOST` is set (#12).
- nebi-cockpit: `serve --no-intercom-echo` starts the simulator without the echo of its intercom: its microphone no
  longer gives back, 360 ms later, what is said through its speaker, also for a simulator connected later from the
  page. The echo stays the default, and the room tone and the chirp every 3 s are there in both cases (#94).
- nebi-lib, nebi-cockpit and nebi-cli: the telemetry keeps `ego_active` and `obstacle_avoidance_flags` of the robot's
  scheduler status, and shows them: in `telemetry` of `/api/status`, in the Robot status of the cockpit's System tab
  ("Ego active" and "Obstacle flags"), and in the `state` of `nebi state` and of every other reply. A field that a
  status leaves out, or that the end of a session empties, is null (`--` on the page). The flags are the number that the
  robot sends, and nothing reads their bits. The simulator reports 0 for them, or the number that a test sets (#102,
  first part).
- A warning in the README and a section in the guide on the LZ100: this fork has checked nebi on firmware V26.11.19.01
  only, and according to open_ineb V26.12 cannot be undone. `docs/protocol/firmware-v26-12.md` is the protocol note with
  what open_ineb says and that nobody checked it, and `docs/guides/lz100-v26-12-checklist.md` the checklist for an owner
  whose robot runs V26.12, with where to report (#99).
- The protocol note `docs/protocol/firmware-v26-12.md` says how an update reaches a robot, and a short section of
  `docs/guides/lz100-v26-12-checklist.md`, which the README and the LZ100 page link, says a line of it to an owner who
  wants to stay on V26.11. The note gives each fact its status and its source: how the Mondo app gets a package from
  Mondo's cloud and pushes it to the robot, which port the upload service has (the sources give 8080, 8085 and 8088),
  what V26.12 needs, what the boot script does, what open_ineb and Mondo's reference say of the robot's link to Mondo's
  cloud, when nebi sends a firmware upload or an upgrade, and what nobody checked. The section says that the Mondo app
  should stay closed where it can reach the robot, and does not recommend blocking the robot's internet access: a real
  robot is still to be checked with it (#105).
- nebi-cli: `nebi who` gives, for each face, the yaw and the pitch of the head in degrees (`head_yaw_deg`,
  `head_pitch_deg`) and whether it looks at the robot (`looking_at_robot`). A face looks when its yaw is within 22
  degrees, its pitch at most 26 (so a head tilted down always passes) and YuNet's score at least 0.56, and `--max-yaw`,
  `--max-pitch` and `--min-score` set these three limits. nebi's detector keeps only faces that score 0.8 or more, so a
  score limit under that changes nothing. The method and the values are those of `HeadGazeEstimator` in beni-lab (MIT),
  ported in `nebi-cli/src/nebi_cli/head_gaze.py` with its notice, and listed in `NOTICE`. They are not calibrated: no
  check of them on an LZ100 is recorded, and the check with the robot's camera, at 1 m and 2 m, facing it and turned
  away, is still to be recorded on https://github.com/mmaudet/nebi/issues/10. Tried on known face points, and on the
  simulator with stand-ins for OpenCV (#108).
- nebi-lib: the simulator can be tipped, shaken and pushed by hand. `MockNebiRobot.tilt()`, `shake()`, `push()` and
  `put_down()` add to the pitch, the roll and the speed that its status reports say, and change nothing else. The numbers
  are round, and were not compared with an LZ100 (#107).
- nebi-cli and nebi-cockpit: a carried-state source of nebi's own, which is off by default. `nebi up --carried-source`
  turns it on and saves the choice with the target, in `~/.config/pynebi/agent.json`, so that a bare `nebi up` and the
  `nebi up` that other commands run on their own keep it; `nebi up --no-carried-source` forgets the choice, and a source
  that is on stays on until the daemon ends, so it is off at the next start. `nebi-cockpit serve --carried-source` turns
  it on in the cockpit and saves nothing. It only locks: it answers that the robot is carried, or that it does not
  know, and never that the robot is free, since nobody checked on an LZ100 what its reports are when it is lifted. So
  turning it on can only add refusals: a stunt still needs `--ignore-carried`, a body move still gets its warning, and
  the idle life still does no body move. It tells from the pitch, the roll and the speed that the robot reports when it
  is tipped or lifted (22 degrees, or 44 for 3 s after the posture changes), jolted (11.5 degrees in one report, to a
  tilt of 10), shaken (3 swings in 1.6 s) or shoved (0.34 m/s that nobody commanded), and lets go after 2.5 s of calm
  that are made of reports that follow each other, so that a gap of more than 0.5 s starts them again. A command, the
  1.8 s after it and the 3 s after a change of posture keep a jolt, a shake and a speed from locking it, and a task of
  the robot's own keeps a shake and a speed from it; a tilt always locks it. A jump or a flip that was sent, by `nebi`,
  by a button of the cockpit, by the gamepad or by a script, pauses its checks for 1.5 s after a jump and 5.0 s after a
  flip, from the send. It does not see a stick or a stunt that something else sends, or a robot that is lifted and
  held level and still. An extension that provides the carried state keeps its place. The method and the values are
  those of `SafetyInterlock` in beni-lab (MIT), ported in `nebi-cli/src/nebi_cli/carry_interlock.py` with its notice, and
  listed in `NOTICE`. They are not calibrated: no check of them on an LZ100 is recorded, and it is still to be recorded
  on https://github.com/mmaudet/nebi/issues/10. Tried on the simulator (#107).
- nebi-lib: `MotionController.last_stunt` says which jump or flip was sent last in the session and when, as a
  `SentStunt` (its kind and the `time.monotonic()` just before its first frame), whoever sent it: `nebi`, a button of
  the cockpit, the gamepad or a script. A stunt that the emergency stop refuses is not recorded, and a new session
  forgets it. It says what was sent, and not what the robot did with it (#107).
- nebi-cli: `nebi status` has a `carried_state` with the source of the carried state (null when nobody tells it), whether
  the robot is carried (true, or null when that is not known, for nebi's own source; false too for an extension) and the
  words of the source (#107).
- nebi-cli: `nebi status` has `carried_source`, whether the daemon has nebi's own carried-state source on, and
  `saved_carried_source`, whether `nebi up --carried-source` is saved, with or without a daemon (#107).
- nebi-cli: `nebi tools tap` writes one JSON line for each message that the robot sends by itself: the arrival time,
  the topic, the sequence number and the fields that the message sets. A field that it leaves out is not written, so
  an optional field that is absent is not read as 0, and one that is set to 0 is, and a `bytes` field is cut at 256
  bytes. The file is new and readable by its owner only, in `taps/` of `~/.cache/pynebi` unless `-o FILE` says
  otherwise, and the command prints the count of messages per topic, received and sent. It ends after `--duration`
  seconds (600; 0 for no limit) or on Ctrl-C, and also when the link is lost or a write fails, and then it exits with 1.
  It connects over the direct link with no joystick stream and no video, and sends no command of its own: no frame of
  the motion layer, and nothing under `/cmd/vt/`. Its own messages are the three of the connection,
  `/cmd/common/get_version_req`, `/cmd/robot/sn_req` and `/status/hms/query_active`. Its session is a session like any
  other all the same: the heartbeats of the transport carry the hold word, as in every nebi session, `nebi tools status`
  included, with the stand or fold bit at the last value that nebi sent to this robot and the pause bit at 0. So on a
  robot whose posture or pause something else changed since (the official app, a button), connecting can stand it up,
  fold it or release the pause. The simulator does all three, and its tests pin them as known hazards of the transport.
  It is not checked on an LZ100. The protocol, which starts with a precondition, is in
  `docs/protocol/passive-recording.md`. The recording settles the six points of
  https://github.com/mmaudet/nebi/issues/75 that depend on what an LZ100 sends, each with its condition: the unit of a
  box, the kind flag (only with an animal in view), the function status, the recording version, the severity of a fault
  (only if a fault is active) and the lost entry (only if the robot keeps one while nothing is selected), and, after
  https://github.com/mmaudet/nebi/issues/113, whether a snapshot answers the query of the connection. It cannot check
  topics that nebi does not list, bit 59, the Detect numbers or standing up with the cable plugged in. The command says
  when it ends that the file may hold private details, so that it is read before any part of it is posted. Tried on the
  simulator (#112).
- nebi-lib, nebi-cockpit and nebi-cli: the telemetry keeps `function_status_is_locked`, the `is_locked` of
  `/status/function/status`, a topic that Mondo's reference does not list. It is null until a function status that
  carries the field arrives, follows the latest status (one that leaves the field out empties it) and is null again when
  the session ends. Nothing reads it: `telemetry` of `GET /api/status` has it and `nebi state --full` shows it, so that
  the passive recording of `nebi tools tap` can be compared with `is_locked`. The simulator sends no function status
  (#114).
- nebi-lib: `TargetState`, the three states of an entry of `/data/tracking/target_data` (`CANDIDATE` 0, `TRACKED` 1,
  `LOST` 2), and `DetectedTarget.target_state`, the number that the robot gives an entry, kept as it came and 0 when the
  entry leaves it out. `DetectedTarget.is_lost` says whether the robot reports the entry as the target that the user
  selected and lost. `telemetry.targets` of `GET /api/status` and `nebi state --full` have the state; `nebi targets`,
  `nebi look` and `nebi state` do not show it (#114).
- nebi-lib: the simulator declares `record_response_version` 2 in its camera status, and answers a recording request
  with the state 2 after a start and 0 after a stop. `MockNebiRobot.record_response_version` sets the version, or leaves
  it out with `None`, and a box that a test gives the simulator with a `"target_state"` of its own is sent with that
  state, which is how a test makes the robot report a lost entry. The simulator never loses a target by itself (#114).
- nebi-lib: `nebi.first_heartbeat`, the facts of the first heartbeat of a session. `first_heartbeat()` makes a
  `FirstHeartbeat` (with `to_dict()` and `line()`) from the joystick word that was sent and the `LatchRead` that gave its
  bit 59, `first_report_warning()` makes the warning for a first posture report that differs from it, and
  `shown_on_stderr()` prints the logger of the module on stderr, for a program that sets no logging of its own.
  `PauseSource` says where bit 58 came from, and `KeptStop`, which `FirstHeartbeat.kept_stop` holds, says whether an
  emergency stop that a program keeps for the robot waits for the session or went out (#123).
- nebi-lib: `AsyncNebiClient.first_heartbeat` and `AsyncNebiClient.first_report_warning` hold the facts of the session's
  first heartbeat and the warning for its first posture report. `AsyncNebiClient.note_kept_stop()` tells the client that
  the program keeps an emergency stop for the robot, so that the facts and the line that the library logs say it, and
  `connect_flow(kept_stop=...)` tells it before the connection (#123).
- nebi-lib: `nebi.latch.read_latch()` gives the value of bit 59 with where it came from, as a `LatchRead` with a
  `LatchSource` (`OWN`, `BORROWED` or `NONE`), and `latch_for_posture()` says which value of bit 59 a posture report
  agrees with. The motion controller reads its reports with the same function (#123).
- nebi-lib: `PostureAnswer`, the answer of the person who connects (`seated` is bit 59 at 1, `standing` is 0), and
  `LatchSource.ANSWER`. `AsyncNebiClient.note_posture_answer()` tells the client the answer before the connection, and
  `connect_flow(posture=...)` and `FlowRequest.posture` do it for a flow. `nebi.first_heartbeat.posture_default()` gives
  what a question can pre-select, the latch entry of an address with its age and source, `unanswered_warning()` and
  `warn_unanswered()` the warning of a session that nobody answered for, and `nebi.types.usual_host()` the address that a
  flow usually connects to (#124).
- nebi-cockpit: `posture`, `seated` or `standing`, in the body of `POST /api/connection`, `warnings` in the answer of
  `POST /api/connection` and of `POST /api/connection/retry`, and `GET /api/connection/latch`, which gives the entry to
  pre-select for an address or a flow (#124).
- nebi-cli: `--posture seated|standing` for `nebi up`, `nebi tools status` and `nebi tools tap`, and `posture_warning` in
  the reply of `nebi up` and in the report of the two tools (#124).

### Changed

- `SECURITY.md`: vulnerabilities are reported through this repository's private vulnerability reporting, in place of the
  placeholder URL (#1).
- `.github/workflows/publish.yml`: both jobs run only in lukaville/nebi, since the fork publishes nothing (#1).
- Every package needs Python 3.11 or later, where upstream still supports 3.10. The classifiers no longer name Windows,
  which no CI job runs on (#3).
- The six packages are one uv workspace with a committed `uv.lock`, from which `scripts/dev-setup.sh` and CI install
  (#4).
- CI: the GitHub Actions are pinned to a commit, and a job stops after 20 minutes (#6, #41).
- nebi-lib: `CameraSubMode` follows the robot's own numbers: Manual 0, Spotlight 1, Follow 2. The names `FOLLOW_TRAIL`,
  `FOLLOW_PARALLEL`, `FOLLOW_LEAD` and `FOLLOW_ORBIT` still import, but using one raises `FOLLOW_NOT_AVAILABLE`, and so
  does asking for Follow. The cockpit offers Spotlight and Manual, and `nebi follow`, whose style was trail by default,
  takes `spotlight` only (#12).
- The emergency stop is a pause that Resume in the cockpit releases. A second press used to release it, and no longer
  does. No command of `nebi` releases it, and those that move the robot answer `ROBOT_PAUSED` meanwhile. A client that
  reconnects by itself keeps the pause bit, which nobody tried on a robot. A new client starts with the bit at 0, and an
  LZ100 was no longer paused then, in one try (#10, #19).
- An emergency stop asked while the robot is out of reach waits for it, and goes out when the same robot is connected
  again, unless Resume takes it back first. It used to be refused and forgotten. The page shows it, and `/api/status`
  says it in `estop_waiting`. As long as it waits, the client goes on trying to reconnect, unless somebody has
  disconnected or turned the automatic reconnection off. A robot that comes back without its pause is stopped again.
  `nebi estop` does the same while a cockpit or a `nebi up` runs; otherwise it has to connect first, and fails if it
  cannot. `nebi down` is refused as long as a stop waits, since it would end with the process. Tried on the simulator
  only (#66).
- nebi-lib: while an emergency stop holds, every request of its controllers that moves the robot is refused with
  `NebiRobotPausedError` (code `ROBOT_PAUSED`), whose hint names Resume: standing up, folding, a jump, a flip, a turn, a
  stick that is not centred, another height, a mission or sub-mode other than Camera Manual, the start of a game and a
  replay. A request made during the stop sends nothing, and one that the stop interrupts sends nothing more. What ends a
  movement goes through. The page, the HTTP API (a 409), `nebi` and nebi-ai get that refusal, and `/ws/control` drops a
  refused stick without an answer; `nebi pub` and `nebi req`, which go around the controllers, do not. On an LZ100,
  Stand up stood a folded robot up during its pause and ended the pause (observed, #10), and the simulator now does the
  same. Standing up is the only request known to move a paused robot: the other refusals are a precaution, tried on the
  simulator only (#93).
- nebi-cli: `nebi sit` is refused during an emergency stop, where it was allowed. `nebi say --nod` sends no nod during a
  stop, and the speech goes on. A gesture of `nebi body` that a stop interrupts does not set the height back: it stays
  where the gesture left it, and the answer says so (#93).
- nebi-cli: `nebi stop` also releases the target, and ends Spotlight and a `nebi follow`, whoever started them. Its
  answer says so in `releasing_target`. A robot that docks, or that is in companion or ego mode, goes on, and only loses
  a target that nebi selected (#73).
- nebi-lib: the warning that the robot moves, before pet mode, looks at its mean speed over the last second, and comes
  above 0.10 m/s. The balancing of a standing LZ100 was enough for a warning (observed, #10, #69).
- nebi-lib: `emergency_stop()` and `turn_around()` return a dict that says what happened, where they returned a sequence
  number. `POST /api/motion/estop` answers `"ok": false` when the robot does not report the pause (#19, #34).
- The 180° button and `nebi turn around` hold the yaw stick for as long as a half-turn should take, and the page has to
  keep asking for it. Whether that stick turns the body of an LZ100 was not checked (#72). They used to pulse bit 62 of
  the joystick word, which did nothing visible alone on an LZ100, in one try (#10, #34).
- nebi-cockpit: the Space key no longer makes the robot jump: outside text fields and dialogs, it does nothing (#17).
  Jump and the flips ask for a second click within 2 s, and their routes for `"confirm": true` (#18).
- nebi-cli: `nebi mode calibrate` needs `--force`, and so do `nebi pub` and `nebi req` for the topics that can destroy
  something, lock the owner out or move the robot past its pause. `nebi topics` marks them with `needs_force` (#22, #42,
  #19).
- nebi-cli: `nebi pair-ble` and `nebi setup-wifi` print `password_set` instead of the password of the robot's hotspot,
  which `--show-secrets` prints (#26).
- README: the two lines that name the robot that nebi was tested on say that the LZ110 with firmware V26.10.28 was
  upstream's test, and name this fork's, an LZ100 with firmware V26.11.19.01 (#99).
- nebi-cli: the summary of `nebi who` says, for each face, whether it looks at the robot and the yaw and the pitch of its
  head in whole degrees, as in `sees Alice (center, looking at the robot, yaw 4°, pitch -3°)`. It was
  `sees Alice (center)` (#108).
- nebi-cli: the refusal `BEING_CARRIED` and the warning of `--ignore-carried` say what the source of the carried state
  read, as in `Refusing to move: the robot is being carried / held in the air (interlock: picked up or tipped (pitch
  30.0, roll 0.0 degrees)).`, and the text of an unknown carried state, with the hint of `CARRIED_UNKNOWN`, names `nebi up
  --carried-source` and says that it only tells when the robot is carried. The idle life still does body moves only when
  the carried state is known to be not carried, which nebi's own source never says (#107).
- nebi-cockpit: the Detect menu of the Follow tab is off, with a title that says it is not verified. The topic that it
  sends is not in Mondo's reference, and what 0, 1 and 2 select was not checked. The route and the command still send
  the number that they are given (#111).
- nebi-cli and nebi-cockpit: photos are no longer offered. The guide of `nebi`, the examples of `nebi photo`, the
  capabilities of `nebi info`, the shortcut help and the empty album of the cockpit do not mention them, and
  `nebi photo` refuses before it lists anything on the robot's media server. The command, the route and the key P stay
  (#111).
- nebi-lib: `close()`, a lost link and the hand-off to the home network end a session that sent no joystick frame
  without one. They sent a neutral frame whatever the session had done, so `nebi tools status` ended with a frame of the
  motion layer although it had sent none. `MotionController.neutral_at_session_end()` centres the sticks and sends the
  frame only when the session sent one before, with the stream or with one command, so a session that drove still ends
  with its neutral frame; `neutral()` is as it was. The heartbeats of the transport carry the hold word in every
  session, so the simulator's `last_joystick_ts` moves for any client. What the robot does with a session that sends no
  frame of the motion layer is not checked (#112).
- nebi-lib: the severity word of a fault comes from the robot, when the robot sends a number. A `severity` in an event,
  or an entry of `severities` in a snapshot, from 0 to 3 gives "Info", "Warning", "Error" or "Fatal", the numbering of
  Mondo's reference, which `Severity` in `nebi.catalog.faults` holds. An event that leaves `severity` out, a snapshot whose
  `severities` is shorter than its codes, and a number above 3 show the word of nebi's table, as every fault did before
  ("Warning" for a code that the table does not know). Each alert, and each entry of the log of events (`hms_events`), has
  a new field, `table_severity`, which always holds the table's word. `recovery_kind` and its hint still come from the
  table. nebi-cockpit and nebi-cli show the alert's `severity`, so the robot's word reaches `telemetry.hms_alerts` of
  `/api/status`, `GET /api/system/hms`, `nebi faults`, `nebi state`, `nebi care`, the `fault_raised` event, and the banner
  and the rows of the cockpit. The simulator sends the table's severity as a number, where it sent 2 for every fault, so
  that a simulated fault reads as it did. Which severities an LZ100 sends, and whether they agree with the table, was not
  recorded. `mmaudet/beni-voice` compares `severity` with "Fatal" (`isFatalAlert` and `FATAL_SEVERITY` in
  `src/adapters/nebi-body.ts`, on `telemetry.hms_alerts` of `GET /api/status`, as of its main at c27b1a1 on 2026-12-31).
  Of the alerts, only one that reads "Fatal" makes it hand the LEDs back to the robot. An emergency stop does too,
  through `is_paused`, and this change leaves that as it was. After this change an alert that the table calls Fatal can
  read another word, and one that the table does not call Fatal, an unknown code included, can read "Fatal". nebi asks
  for the active faults after each event, and the snapshot gives each fault the word of its own entry, so a fault's word,
  and with it the hand-back, can change shortly after the event. Which of these happens on an LZ100 is not known, and
  `table_severity` keeps the old reading. beni-voice pins nebi at one commit of this fork (`robot/pyproject.toml`, rev
  5c6d8f4 on 2026-12-31), so none of this reaches it until that pin moves (#115).
- nebi-lib, nebi-cli and nebi-cockpit: Soft and Sport are refused until a robot checks them. `set_speed_gear` raises
  `SPEED_GEAR_UNSUPPORTED` for them, before it changes or sends anything, and Standard and Default, which goes out as
  Standard, work as before. nebi puts its gear on bits 56 and 57 of the joystick word, Soft as 0 and Sport as 2, and
  Mondo's reference names those two bits `nav_flag` and puts the speed gear on bits 54 and 55, which nebi uses for its
  posture hint. So the robot may read Soft's 0 and Sport's 2 as a navigation setting and not as a gear, and what an LZ100
  does with either was not recorded (#10). `nebi gear soft` and `nebi gear sport` give the same code,
  `POST /api/motion/speed_gear` answers 501 for 1 and 3 (2 works, and 0 and 4 stay 422), and the Soft and Sport buttons
  of the cockpit are off, with a title that says they are not verified. The joystick word is as it was, and `nebi state`
  still shows nebi's own setting, not a reading of the robot. The check that lifts the refusal is on #10: the sticks
  centred, a clear floor in case a value makes the robot move by itself, `obstacle_avoidance_flags` read back after each
  value, and the gear set back to Standard at the end (#122).
- nebi-lib, nebi-cli and nebi-cockpit: the dock and the undock are refused until a robot with a base checks them, at the
  one place that every request for a mission goes through. `request_mission` raises `DOCK_UNSUPPORTED` for the Pet
  mission with sub-mode 1 or 2, which is what nebi's dock and undock sent, before it sends anything. So `return_to_dock`
  and `undock` refuse, and so do `set_mission` and `POST /api/motion/mission` (501), which the mission form of the System
  tab of the cockpit calls and whose hint its toast shows. Each refuses before the check of the pause, so a stop that
  holds does not turn the answer into `ROBOT_PAUSED`, where the refusal of the pause came first. The Pet mission with
  sub-mode 0 still goes out. `nebi dock` and `nebi undock`, which are no longer motion commands for the carried and pause
  checks, `POST /api/motion/dock` and `/undock` (501) and the cockpit's two buttons (off, with a title that says they are
  not verified) follow. Mondo's reference lists no sub-mode 1 for the Pet mission, gives 2 to the docking and does not say
  how to leave a base, where nebi sent 1 to dock and 2 to undock, so its undock could send a robot that is off its base
  back to it. Nobody has checked either request on an LZ100 with a base (#10). The one road that still sends them is a
  raw `nebi req` or `nebi pub` of `/cmd/mission/request`, which publishes on the bus and does not go through the library:
  it now needs `--force` for `mission_id` 3 with `sub_mode` 1 or 2, as for `mission_id` 4, and `nebi topics` marks the
  topic as before. That road is how a person who checks a robot with a base sends them. After such a check, the plan is
  that `dock` sends 2 (#122).
- nebi-cockpit: the "Roll tilt" switch of the page is off, with a title that says it is not verified, so the page no
  longer sends bit 61 of the joystick word. Mondo's reference names the bit `third_person_mode` and describes no effect,
  and only the simulator tilts with it. `roll_mode` stays in the library and on the `/ws/control` socket, and the
  simulator tilts as before (#122).
- nebi-cli, nebi-cockpit and nebi-ai: no advice sends the robot to its dock. On a critical battery (15 % or less),
  `nebi care` no longer adds `nebi dock` to the advice to fold (`nebi sit`) and to ask a person to plug in the USB-C
  cable, and on a low one (30 % or less) it says to keep activity calm and to ask for the cable soon, where it said to
  head for the charger. The hint of `ROBOT_CHARGING_LOCKED` says to unplug the cable and stand, and the guide of `nebi`
  (rules 7 and 10 and the charging example), the capabilities of `nebi info`, the README of nebi-cockpit and the prompts
  of nebi-ai do not mention the dock as something to do. The example of the README of nebi-cli waits for `charging=true`
  where it waited for `docked=true`. nebi-ai has no `robot_dock` and `robot_undock` tools, no `robot_dock` declaration for
  Gemini Live and no Dock shortcut on its page, so `robot_command` refuses `dock` and `undock` with `COMMAND_BLOCKED`.
  nebi-ai is frozen in this fork (ADR 0001), and #122 changes it all the same, as a safety change: its `robot_dock` and
  `robot_undock` tools could send the robot to its base, or away from it, which nobody has checked (#10) (#122).
- nebi-lib, nebi-cockpit and nebi-cli: a session says, at each connection, which bits 58 and 59 its first heartbeat sends and
  where they come from. One line gives bit 59 and bit 58 as sent, and the source of bit 59: the entry of this robot in the
  latch file and its age, another robot's entry that was borrowed, or none, so 0. The library logs it as
  `nebi.first_heartbeat`. When the cockpit or the daemon keeps an emergency stop for the robot, which it sends once the
  session is up, the same line says so (not the line of the session that `POST /api/ble/provision_home_wifi` makes, whose
  facts say it). `nebi tools status`, `nebi tools tap` and `nebi setup-wifi` print it on stderr, and
  `nebi-cockpit serve` and the daemon of `nebi up` have it in their logs. The facts are `first_heartbeat` in the reply of
  the `nebi up` that makes a session (a later `nebi up` of the same session leaves it out) and in `nebi status`,
  `connection.first_heartbeat` in the answer of `POST /api/connection` and in `/api/status` (with `kept_stop`: `"waiting"`
  while a stop that the cockpit or the daemon keeps for this robot has not gone out, `"sent"` after it did, and null when
  there is none, and after Resume), `first_heartbeat` in the report of `nebi tools status` and `nebi tools tap`, and
  `provision.first_heartbeats` in that of `nebi setup-wifi`. The client warns, once per session, when its first posture
  report says FOLDED with bit 59 at 0, or BALANCING with it at 1 (`first_report_warning`, also in the tap, and in
  `warnings` of the `nebi up` that makes the session): the warning names both values, changes no bit and sends nothing,
  and says what the difference can mean for where bit 59 came from. With an entry of nebi's own for the robot, it says that
  the robot may have been changed outside nebi since nebi last sent to it. With an entry that was borrowed, with none, or
  with no latch for the address (a loopback address, the simulator), it says that bit 59 was a guess and not a value that
  nebi sent to this robot. It does not tell a change before the session from a change by the first heartbeat itself: on
  the simulator, a robot that an app changed with joystick words obeys the first heartbeat before its first report
  reaches the client, so no warning is made. The warning only helps if a robot reports its posture before it acts on the
  first heartbeat, which nobody has checked on an LZ100 (#10). Rule 9 of the guide of `nebi` and the README of
  nebi-cockpit say that between two nebi sessions nothing else should move or pause the robot, and the rules that were 9
  and 10 are now 10 and 11. Nothing on the wire changes. Tried on the simulator only (#10, #123).
- nebi-lib, nebi-cockpit and nebi-cli: the person who connects is asked whether the robot is seated or standing, and the
  answer is bit 59 of the first heartbeat. `nebi up`, `nebi tools status` and `nebi tools tap` take `--posture
  seated|standing`, and without it they ask on a terminal, pre-selected from the latch entry of the robot with its age and
  source, so that Enter keeps it. The connection dialog of the cockpit asks at every connect, pre-selected the same way, and
  posts the answer as `posture`. The answer is bit 59 of the first heartbeat and where the joystick state of the session
  starts, the facts of the first heartbeat say `answer` as its source, and nebi saves it as the latch entry of the robot
  when the robot has a key, so that a reconnect of the same process starts from it. With no answer and no terminal (a
  script, an agent, a `POST /api/connection` without `posture`), nothing is asked and bit 59 comes from the latch as
  before, and the command, the answer and the log say so, with the value that the first heartbeat carried, where it came
  from, and that a robot that is not where that says may be stood up or folded by it (not checked on an LZ100):
  `posture_warning` of `nebi up`, `nebi tools status` and `nebi tools tap`, and `warnings` of `nebi up` and of the
  answer of the cockpit. The `nebi up` that another command runs when the daemon is not running follows the same rule.
  A wrong answer is not refused: the warning of the first posture report says so when it differs. A `nebi up` of a session
  that is up already asks nothing, since its first heartbeat was sent, and says that `--posture` is ignored (`--reconnect`
  makes a new session). The built-in simulator is no robot: it is asked nothing and warns of nothing. `nebi setup-wifi`
  and the cockpit's wake-up over Bluetooth do not ask. Rule 9 of the guide of `nebi`, the READMEs of nebi-lib, nebi-cockpit
  and nebi-cli, and the notes on the joystick word and on passive recording say so. On the simulator a right answer keeps
  the robot where it is, whatever the latch says, in the four cases of the known hazards; with no answer the hazards
  stay, and what an LZ100 does with the first heartbeat is not checked (#10). Learning the posture before the first
  heartbeat, so that nobody is asked, is not part of this change (#10, #124).

### Removed

- nebi-cockpit: `POST /api/motion/turn_around`. The page asks for its half-turn on `/ws/control` (#34).
- nebi-cockpit: the heading and the position in the System tab. Nothing in nebi sets them, so they always read 0 (#69).
- nebi-lib: `nebi.latch.apply_latch()`. The transport reads the latch with `read_latch()` now, which says where bit 59
  came from, and `read_latch(key).apply(word)` does what `apply_latch(word, key)` did (#123).

### Fixed

- nebi-lib: Spotlight works on an LZ100, and a target is selected by the position of its box, which is what starts the
  tracking on the robot (observed, #10). A sub-mode that the robot does not apply is an error, `SUB_MODE_NOT_APPLIED`
  (#12).
- The robot reports the id 255 when it has no target. The cockpit showed it as `Tracking #255`, and it kept the gestures
  of `nebi idle` off. `locked_target_id` starts at 255 too, and no longer at 0, which is a target (#12, #20).
- nebi-cli: `nebi down` ends the process that `nebi up` started, also while a page of the cockpit is open. It used to
  answer ok while the process went on. One that still runs after 8 s is an error, `DAEMON_STILL_RUNNING` (#65).
- nebi-cockpit: `nebi-cockpit serve` ends about 2 s after Ctrl+C while somebody watches its MJPEG video, then releases
  the target and closes the link to the robot. It used to wait until they left (#81).
- nebi-lib and nebi-cockpit: `nebi-cockpit serve` says where to open its page, and with `--sim` its log keeps its
  lines. The simulator's own server set uvicorn's loggers to WARNING for the whole process, which hid the address. The
  simulator still hides its own lines below WARNING (#86).
- nebi-cockpit: a number that nebi cannot send, an address or a fault code that is not one get a 422 that names the
  field, and no longer a 500. The page says which field is wrong and why, where it said `[object Object]` (#68).
- nebi-cli: `nebi follow` right after a release no longer takes the released target for a current one, and keeps the
  target that `nebi track` has just selected (#73).
- nebi-cli: a `nebi follow` that learns late that it is over, because the robot answers late, no longer ends the follow
  or the target that somebody asked for since. A new follow takes the place of the one that runs, whose end used to end
  it too. `nebi unfollow` and the end of a follow ask for Manual and release the target at once, as `nebi stop` does
  (#83).
- nebi-cockpit: the follow watchdog asks again when the robot did not get a release that somebody asked for (#73).
- nebi-lib and nebi-cockpit: several texts said something wrong. Refresh counted "undefined" faults when the robot did
  not answer, the hint of a fault named a button that does not exist, and the hint after a power-on left out the
  robot's own hotspot. The README said that `nebi setup-wifi` remembers the network, and it does not (#69).
- nebi-lib: a client whose link was lost again in the last steps of a reconnection goes on trying. It used to stay
  disconnected for good, while its stage said "connected" (#66).
- nebi-lib: a program that ends without closing its client exits at once, instead of never (#43).
- nebi-lib: the simulator keeps its HTTP port from the moment it picks it, so that no other program can take it while
  the simulator starts (#41).
- nebi-lib: a simulator that is stopped frees its video encoder, whose threads stayed (#70).
- nebi-lib: the simulator reads every position of the sticks as a joystick word. At 70 % and at a few others, it took
  the word for a message of the Zenoh tunnel and stopped sending its statuses (#60).
- nebi-lib: `speech_beats` in `tts_system.py` calls `np.max()`, so that mypy passes with numpy 2.5 (#2).
- nebi-lib: the simulator's MP4 writer and `read_audio_file` no longer use the attributes that PyAV 19.1 deprecates
  (#9).
- nebi-cli: the tests no longer play on the computer's speakers (#51).
- nebi-lib: the simulator's restart test no longer fails when one more video access unit arrives than it waits for
  (#88).
- nebi-cockpit: the microphone buttons of the Sound tab select the source that they name. "Built-in array" turned the
  sound of the recordings off, and "Wireless lav mic" selected the built-in microphone whatever address was typed. The
  address field starts empty, and the wireless button sends nothing without an address. What the robot does with each
  value is what Mondo's reference says, and was not seen on a robot (`docs/protocol/microphone-source.md`). Tried on the
  simulator only (#67).
- nebi-ai: its tests no longer save pictures of the simulator in `~/.cache/pynebi/snapshots`, where `nebi look` keeps
  the real robot's. They use a folder of their own, removed when the run ends. nebi-ai is frozen (ADR 0001): the change
  is in its tests only, as an exception (#89).
- nebi-lib: the hint of `RECORD_STATE_UNCONFIRMED` says that the outcome is unknown and that the robot may take up to
  80 s to answer, as Mondo's reference says of a request that times out. It said to retry once, where the reference asks
  that neither the request nor its opposite is sent again automatically. The hint now tells the caller to watch
  `recording` and to send nothing again until it is stable, which is nebi's own advice and not the reference's. The
  hints of the rejected requests are as they were (#111).
- nebi-lib: the texts of the faults `0xF0010004` and `0xF0010006` are "Charging through a wired connection." and
  "Battery under 10%.", the meaning that the public list gives. They added that standing up is blocked and that driving
  is restricted, which no document says. `stand()` still refuses a robot that charges and is locked, with
  `ROBOT_CHARGING_LOCKED`, and whether an LZ100 stands up with the cable plugged in was not checked (#111).
- nebi-lib, nebi-cli and nebi-cockpit: the refusal of a still photo, `CAMERA_PHOTO_UNSUPPORTED`, gives one reason,
  `PHOTO_REFUSAL_REASON`: Mondo's reference lists the still-photo command as reserved and not yet active, so the robot
  would neither take the photo nor report an error. It said that the camera has no photo handler, which only an undated
  comment about one LZ110 supports. The error and the route give that reason, the Photo button of the cockpit names the
  reference, and the README of nebi-lib no longer says that there are no still photos on LZ110 firmware (#111).
- nebi-lib and nebi-cockpit: the docstring of `switch_target_type`, the description of the body of
  `POST /api/tracking/target_type` and the description of the route gave the numbers of the tracking status to the
  command, and labels that nobody had checked. They say that Mondo's reference does not list the topic and that what 0,
  1 and 2 select was not checked (#111).
- The protocol notes say that the width and the height of a box are fractions of the image, as the reference gives them,
  where `target-selection.md` said that the reference gives pixels, and put what an LZ100 sends under "Not checked".
  `joystick-word.md` says that the raise before the lowering of bit 59 does nothing on a folded robot, whichever the
  robot follows, and that the answer to "level or change" would only let `stand` drop it (an assumption). The notes on
  recordings and health codes follow the code, and the note on recordings says which part of the hint of
  `RECORD_STATE_UNCONFIRMED` is the reference's and which is nebi's own advice (#111).
- nebi-lib: the query of the active faults, `/status/hms/query_active`, and the joystick calibration request,
  `/cmd/rc/joystick_calib_req`, go without a `header`. Both carried one. Mondo's protocol reference and user guide count
  both among the one-way messages and say that the firmware rejects a `header` on such a message, an empty one
  included. This rests on those documents alone: what an LZ100 does with either, with a header or without one, was not
  checked, and neither was which `header` its answer carries. By the code, an answer that carries a sequence number of
  its own makes `query_active_faults` time out although the decoder applied it, and nothing tried that. A refresh whose
  query fails logs a warning with the error and says that the active faults now rest on events alone, where it logged
  at debug level. A query that ends because the client closes stays at debug level. The calibration request has a
  protocol note of its own, `joystick-calibration.md` (#113).
- nebi-lib: an HMS snapshot replaces the active faults when its `recovery_state` is 2 (ready), or absent, and its
  `ret_code` is 0 (success). Mondo's reference says when such a snapshot can be trusted: the robot is done recovering
  its fault state, and the query worked. Any other one, an empty one included, leaves the faults and logs a warning with
  both values. Every snapshot used to replace them, so that one with no fault in it cleared them all, whatever its
  state or its code. A snapshot that leaves out `recovery_state`, an `optional` field, is read as ready: it still
  replaces them and logs at info level that the field was absent, until the passive recording of `nebi tools tap` shows
  what an LZ100 sends. The simulator's snapshot is ready and a success. `query_active_faults` still returns `ret_code`,
  and the event decoder is as it was: a "cleared" event still clears a fault whatever its `recovery_state` says. The
  protocol note on health codes has each step with its status and what was not checked (#113).
- nebi-lib: `telemetry.is_locked` comes from the scheduler status alone, as Mondo's reference defines it. The function
  status used to write it too, so that whichever of the two topics arrived last decided it; its value now goes to
  `function_status_is_locked`, which nothing reads. A scheduler status that leaves `is_locked` out still reads as
  standing, and the refusals of `stand()` and of driving read `is_locked` as before. What an LZ100 sends on the
  function status was not recorded (#114).
- nebi-lib: a recording start or stop ends on the reply to its request only when the camera declared
  `record_response_version` 2 in its status and the reply has `ret_code` 0 and the state that the reference gives for
  that version: 2 (recording) after a start, 0 (idle) after a stop. Any other reply with `ret_code` 0 is logged once and
  leaves the call waiting for the camera status, and without a status that shows the wanted state in time the call
  raises `RECORD_STATE_UNCONFIRMED`, whose details then also hold `record_response_version` and `reply_state`. Such a
  reply does not change what nebi believes the camera is doing, so a highlight is still refused while the latest camera
  status says that nothing records. Every reply with `ret_code` 0 used to count as done, whatever the version and the
  state, which on a camera of version 1 reported a start that was only admitted. nebi has no path for version 1: it
  never sends the older command that the reference has the caller send after the admission. The other `ret_code`
  values are as they were. Which version an LZ100 declares was not recorded (#114).
- nebi-lib, nebi-cli and nebi-cockpit: an entry that the robot reports as lost, `target_state` 2, is not in view for
  selection. `lock_target` raises `TARGET_NOT_IN_VIEW` for it, with a message that says the robot reported it lost, and
  sends nothing; the description of `POST /api/tracking/lock_target` says so. `nebi follow` picks the person to lock
  among the entries that are not lost, and answers `NO_TARGET` when all are. `nebi targets` leaves it out, since
  `nebi track` refuses it, and its help says so. The cockpit leaves it out of the list of targets, draws no box for it,
  and takes a click on its box for a click on the picture. `nebi state --full` lists every entry with its
  `target_state`; `nebi state` and `nebi look` list every entry without it, and the count in the `state` of every reply
  includes it. What state the entry of a person who left the image carries during its 4 s was not recorded, so nothing
  says that this hides that entry (#114).
- nebi-lib: bit 60 of the joystick word is named after Mondo's reference. `JoystickState` called it `action_button`, with
  the comment "hold timer reset", and `JOY_ACTION_BIT` was the name of the bit. The reference calls it
  `pitch_input_is_stick` and describes no hold timer: the bit is about how the camera's vertical stick is read, and one
  of its two readings needs "version 2" support, which nebi has no way to confirm. The field is now
  `pitch_input_is_stick` and the constant `JOY_PITCH_IS_STICK_BIT`, which was an alias of it. Nothing keeps the old
  names. The word is unchanged, and nebi still sends 0 in that bit, as nobody sets it. The comments on bit 61 say what
  the reference says of it, `third_person_mode` with no effect described. The docstrings of `SpeedGear` and
  `PetSubMode` say where the reference puts the gear and the Pet sub-modes, and what nebi sends. `joystick-word.md` and
  `camera-sub-modes.md` say what is refused and why, and put what no robot has checked under "Not checked": what an
  LZ100 does with each `nav_flag`, whether it reports the gear, bit 61, docking with a base (#122).

### Security

- nebi-lib: the media client tries HTTPS first, so that the media token no longer leaves the computer outside TLS (#27).
- nebi-patch: the same for its tokens, unless `--scheme http` asks otherwise (#45).
- nebi-cockpit: other machines are refused without a token however the cockpit was started, `uvicorn` and the `--host`
  of the agent's daemon included, and the logs mask `?token=` (#23).
- nebi-cockpit: a firmware upload, a format of the storage and the deletion of a recording need `serve
  --allow-maintenance`, and the page then asks to type a word. An upload is 2 GiB at most and is no longer held in
  memory (#21).
- nebi-ai: the web UI has the cockpit's Host, Origin and token checks (#24).
- nebi-ai: `robot_command` runs a command that has a tool of its own through that tool, so that its rules apply, and
  refuses the commands that it does not know (#25).
- Every lower bound of a dependency starts at a version without a published advisory. With the old one of protobuf,
  5.29.3, nebi could not send any message (#5).
- CI: `scripts/audit.sh` lets through pillow's advisory CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9), a crash in ImageMath,
  which nebi does not call, until a fixed pillow is out. Every other advisory still fails the job (#97).
