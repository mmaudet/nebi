# nebi

nebi is a Python SDK (`nebi-lib`), a web cockpit (`nebi-cockpit`) and a JSON command line (`nebi-cli`) that control the
Beni robot over the local network. This glossary names the words of the robot's protocol and of nebi's code, each as the
module it cites says it (under `nebi-lib/src/nebi/` unless a path says otherwise); what was checked on a real robot is
recorded in issue #10.

## Language

### Protocol

**Mission**:
The robot scheduler's top-level mode: IDLE, CAMERA, GAME, PET, SELF_CALIBRATION, QA or REAL_RL. A client asks for a
switch with `/cmd/mission/request`, the robot accepts it with `result_code` 0, and `/status/scheduler/status` reports
the current one (`types.py` `MissionId`, `domains/_mission.py`, `telemetry.py`).

**Sub-mode**:
A number that picks a variant inside a mission, sent in the same request and optionally with `mode_params` bytes. Its
names depend on the mission: `CameraSubMode` for CAMERA (MANUAL 0, SPOTLIGHT 1, FOLLOW 2, EGO_INTERACTION 6),
`PetSubMode` for PET (COMPANION, DOCK, UNDOCK, of which nebi sends COMPANION only: a request for DOCK or UNDOCK is
refused with `DOCK_UNSUPPORTED`, whoever makes it, until a robot with a base has been checked, except a raw `nebi req`
or `nebi pub` with `--force`; Mondo's reference gives the Pet mission no sub-mode 1) and `GameType` for GAME (`types.py`,
`domains/games.py`, `domains/_mission.py`, `telemetry.py`).

**Spotlight**:
The camera sub-mode that keeps the selected target in the picture while the sticks still drive the robot (`types.py`,
`domains/tracking.py`).

**Follow**:
The camera sub-mode in which the robot drives after the target. Nobody checked it on a robot, so nebi refuses it with
`FOLLOW_NOT_AVAILABLE`, and `nebi follow` offers Spotlight only (`domains/_mission.py`,
`nebi-cli/src/nebi_cli/locomotion_ops.py`).

**Topic**:
A named channel of the robot's Zenoh message bus that carries one Protobuf message type, such as `/cmd/rc/joystick`. Its
path starts with its group (`cmd`, `status` or `data`), and the topic table says which side sends it (the app, the robot
or both) and whether it is delivered reliably (`catalog/topics.py`).

**Zenoh**:
The publish/subscribe protocol (the `eclipse-zenoh` library) that carries the topics, under the key prefix `app/` for
what the app publishes and `device/` for what the robot publishes. nebi runs it through a tunnel inside UCP or over a
direct TCP endpoint, and its `ZenohTopicBus` adds Protobuf encoding, request/response calls that match each reply to its
request, and optional MD-TS encryption (`transport/zenoh_bus.py`, `transport/zenoh_tunnel.py`).

**UCP**:
The robot's UDP transport on port 9007, version 1 (the code does not spell out the name): a `ucp:sync` and `ucp:ack`
handshake, acknowledgements with retransmission, and four channels, 0 for the heartbeat, the joystick word and
unreliable Zenoh pushes, 1 for H.265 video, 2 for Opus audio and 3 for the reliable stream that tunnels Zenoh
(`transport/ucp_codec.py`, `transport/ucp.py`).

**MD-TS**:
The encrypted transport that nebi uses for BLE frames and Zenoh messages (the code does not spell out the name): a
handshake between nebi's persistent X25519 identity and the robot's static key derives one session key per direction,
and the frames are sealed with AES-256-GCM. The robot authorizes nebi's identity once, over BLE, with a physical button
hold of 3 to 5 seconds, and that serves both BLE and Zenoh (`md_ts/__init__.py`, `md_ts/identity.py`).

**HMS**:
The robot's health management system, which raises and clears faults, each a code `0xF0MMNNNN` (`MM` is the subsystem;
the robot may send it split as a module id and a 16-bit code, which nebi joins as `(module_id << 16) | code`) with an
instance number. nebi's fault table gives each code a way of clearing (`info`, `auto`, `confirm`, `user`) and a severity,
the one that nebi shows when the robot sends none of its own (`catalog/faults.py`, `telemetry.py`).

**Severity**:
How serious a fault is: Info, Warning, Error or Fatal. Mondo's reference numbers them 0 to 3, in an HMS event and in each
entry of a snapshot's `severities`. `HmsAlert.severity` is the word of that number when the robot sent one from 0 to 3, and
the word of nebi's table when it sent none, or one above 3. `HmsAlert.table_severity` is always the table's word, "Warning"
for a code that the table does not know (`catalog/faults.py` `Severity`, `telemetry.py` `hms_alert`, `types.py` `HmsAlert`,
`docs/protocol/health-codes.md`).

### Manual control

**Joystick word**:
The 64-bit word that carries the whole manual control state: the sticks, roll, body height, jump, flip, posture command
and speed gear (Standard alone: Mondo's reference names the two bits of the gear `nav_flag`, and Soft and Sport, which
would write 0 and 2 there, are refused), the pause bit and the stand/fold latch. `JoystickState` packs it, and nebi
sends it as the 8-byte payload of UCP channel 0, or publishes it on `/cmd/rc/joystick` itself when no UCP session is
open. A docstring of upstream's code says that the robot publishes the words of channel 0 to `/cmd/rc/joystick`, which
nobody checked on an LZ100 (`types.py`, `transport/ucp.py` `send_heartbeat_probe`, `domains/motion.py`).

**Frame of the motion layer**:
A joystick word that `MotionController` hands to the transport, by `UcpEndpointSession.send_joystick_word` or, with no UCP
session, on `/cmd/rc/joystick`: a stick, a stand or a fold, a stunt, a pause, or the neutral frame that ends a session that
sent a frame before. The transport's own heartbeats and acknowledgements are not frames of this layer. They carry the hold
word in every session, with the stand/fold bit at the last value that nebi sent to this robot and the pause bit at 0, so a
session that sends no frame still sends words, and those can stand up, fold or unpause a robot that something else changed
since. The simulator does all three, and nobody checked it on an LZ100 (`domains/motion.py` `send_joystick_once` and
`neutral_at_session_end`, `transport/ucp.py`, `docs/protocol/joystick-word.md`).

**Stand/fold latch**:
Bit 59 of the joystick word, a latched switch and not a button: a 0 to 1 edge folds the robot, a 1 to 0 edge stands it
up, and the robot keeps the last value it received across client sessions. nebi saves the last value it sent to each
robot host and starts every session from it, because a reconnect that began at 0 can stand a folded robot up. `read_latch`
gives the value with its source: the entry of this robot's own key, the entry that was saved last when there is none for the
key (borrowed), or no entry, so 0 (`latch.py`, `types.py`). The answer of a person takes its place for the first heartbeat
of a session (**Posture answer**), and is saved as the entry of the robot.

**First heartbeat**:
The heartbeat that a UCP session sends as soon as its handshake ends, before the robot has reported any posture. It carries
the hold word: the sticks centred, bit 59 (the stand/fold latch) at the last value that nebi sent to this robot, and bit 58
(the pause) at 0, or at 1 when the same client reconnects with its pause on. nebi says what it carried, in one line of the log
and in the reply of each entry point (`FirstHeartbeat`), with where bit 59 came from: the entry of this robot in the latch
file (own), another robot's entry (borrowed), none, or the answer of the person who connected (answer). A program that keeps
an emergency stop for the robot, which it sends
once the session is up, tells its client, and the line says so. The client also warns, once per session, when the first
posture report says FOLDED with bit 59 at 0 or BALANCING with it at 1: with an entry of nebi's own the robot may have been
changed outside nebi, and with any other source bit 59 was a guess. The warning only helps if a robot reports its posture
before it acts on the first heartbeat, which nobody has checked on an LZ100
([issue 10](https://github.com/mmaudet/nebi/issues/10)). The line and the warning change no bit and send nothing
(`first_heartbeat.py`, `client.py`, `transport/ucp.py`, `docs/protocol/joystick-word.md`).

**Posture answer**:
What the person who connects says of the robot in front of them: seated (bit 59 at 1, fold) or standing (0, stand). `nebi up`,
`nebi tools status` and `nebi tools tap` take it as `--posture` and ask for it at a terminal, and the connection dialog of the
cockpit asks at every connect, pre-selected from the latch entry of the robot with its age and source. The first heartbeat
carries the answer as bit 59 (`latch_source` is `answer`), and nebi saves it as the entry of the robot when the robot has a
key. With no answer and no terminal, nothing is asked: bit 59 comes from the latch, as before, and the command and the
cockpit warn that nobody said where the robot is. A wrong answer is not refused, and the warning of the first posture report
says so when it differs. What an LZ100 does with the first heartbeat is not checked
([issue 10](https://github.com/mmaudet/nebi/issues/10)) (`latch.py`, `first_heartbeat.py`, `nebi_cli/posture.py`,
`routes_connection.py`, `docs/protocol/joystick-word.md`).

**Dead-man**:
The five independent layers of the joystick path that stop the robot when its controller falls silent. The cockpit
re-sends a held stick at least every 80 ms and `/ws/control` applies neutral while the link is down; in nebi-lib,
`MotionController` expires stick axes after 0.5 s (`AXIS_TTL_S`), the UCP heartbeat falls back to a hold word (sticks
neutral, one-shot triggers cleared, latched bits kept) after 0.25 s (`JOYSTICK_HOLD_AFTER_S`), and every session starts
from that hold word and the saved latch (`nebi-lib/README.md` "Safety invariants", `domains/motion.py`,
`transport/ucp.py`).

**Timed turn**:
A turn on the spot by a given angle: the yaw stick is held for as long as the angle should take, since nebi reads no
heading from the robot. The 180° button, `nebi turn` and `nebi turn around` are timed turns. Whether that stick turns
the body of an LZ100 was not checked (`domains/motion.py` `MotionController.turn`, `docs/protocol/joystick-word.md`).

### Robot state

**Posture**:
The robot's body state, reported as `robot_state` in `/status/robot/status`: nebi names 0 FOLDED, 1 MOTOR_RESET (also
called STANDING_UP), 2 JOINT_POS_CTRL and 3 BALANCING (standing). Other values of a real robot are not mapped yet, and
100 and above exist only in the simulator (`types.py` `RobotPostureState`, `telemetry.py`). Mondo's reference gives 2 as
folding, and `docs/protocol/carried-state.md` says where the two differ. nebi's carry interlock takes every change of it
for a stand or a sit and gives its grace of 3 s then, which is an assumption: nobody checked what an LZ100 reports when
it is lifted (`nebi-cli/src/nebi_cli/carried_source.py`).

**Carried state**:
Whether the robot is lifted, carried or shoved: true, false, or None when nobody tells it or the source cannot. nebi reads
no lift or carry signal from the robot's link, so it comes from a carried-state source. While it is true, the commands
that move the body and the stunts are refused with `BEING_CARRIED`, which only `--ignore-carried` overrides, and the
refusal says what the source read. While it is None, a stunt is refused with `CARRIED_UNKNOWN`, and a body move runs with
a warning. The idle life does body moves only when it is false, which nebi's own source never says. `nebi status` gives it
as `carried_state`, with the source and its words (`nebi-cli/src/nebi_cli/safety_ops.py` `SafetyGate.carried_state`,
`nebi-cli/src/nebi_cli/session_ops.py`).

**Carried-state source**:
What tells the carried state: the `CarriedStateProvider` of an extension, or nebi's own `CarriedSource`, which `nebi up
--carried-source` (saved with the target in `agent.json`, until `nebi up --no-carried-source`) or `nebi-cockpit serve
--carried-source` turns on. It is off by default, it stays on until the daemon or the cockpit ends, and an extension that
provides the carried state keeps its place. It only locks: it answers true, with what the interlock read, or None, and
never false, since nobody checked on an LZ100 what its reports are when it is lifted, so turning it on can only add
refusals. It is the interlock's feed: it gives it the pitch, the roll and the speed of each status report, and whether a
stick is held, the posture changed, a jump or a flip was sent (`MotionController.last_stunt`) or the robot has a task of
its own. It does not see a stick or a stunt that something else sends, or a robot that is lifted and held level and still
(`nebi-cli/src/nebi_cli/carried_source.py`, `nebi-cli/src/nebi_cli/runtime.py` `enable_carried_source`).

**Carry interlock**:
`CarryInterlock`, the state machine of nebi's own carried-state source. From the pitch, the roll and the speed of each
status report it locks when the robot is tipped or lifted (22 degrees, or 44 for 3 s after the posture changes), jolted
(11.5 degrees in one report, to a tilt of 10), shaken (3 swings in 1.6 s) or shoved (0.34 m/s that nobody commanded), and
lets go after 2.5 s of calm made of reports that follow each other: a gap of more than 0.5 s starts them again. A command,
the 1.8 s after it and the 3 s after a change of posture keep a jolt, a shake and a speed from locking it, and a jump or a
flip that was sent pauses its checks for 1.5 s or 5.0 s from the send. The method and the values come from beni-lab's
`SafetyInterlock` (MIT, listed in `NOTICE`). They are not calibrated, and no check of them on an LZ100 is recorded yet: it
goes to https://github.com/mmaudet/nebi/issues/10 (`nebi-cli/src/nebi_cli/carry_interlock.py`).

**Pause**:
What the emergency stop does: the sticks are centred, and the robot stays paused until somebody resumes it. Bit 58 of
the joystick word asks for it, and `is_paused` in `/status/scheduler/status` reports it. `resume()`, which is the
cockpit's Resume button, releases it, and a second press does not. Meanwhile, the controllers of nebi-lib refuse every
request that moves the robot with `NebiRobotPausedError` (code `ROBOT_PAUSED`), whoever asks: the page, the HTTP API,
`nebi` or nebi-ai. A request made during the stop sends nothing. What ends a movement goes through. `nebi pub` and
`nebi req` go around the controllers, and only some of their topics need `--force`, `/cmd/rc/joystick` among them.
Standing up is the only request known to move a paused robot: on an LZ100, it stood a folded robot up and ended its
pause (observed, #10). A new client starts with the bit at 0, which may release the pause too. So a stop outlives the
link: asked while the robot is out of reach, or gone when the robot is back, it goes out in the next session. The client
keeps it, and `NebiServerManager` does between two clients (`domains/_pause.py`, `domains/_base.py`
`_refuse_while_paused`, `domains/motion.py`, `domains/games.py`, `domains/camera.py`, `domains/tracking.py`,
`exceptions.py`, `nebi-cockpit/src/nebi_cockpit/connection_manager.py`, `nebi-cli/src/nebi_cli/safety_ops.py`,
`nebi-cli/src/nebi_cli/system_ops.py`, `docs/protocol/joystick-word.md`).

**Ego flag**:
`ego_active` in `/status/scheduler/status`: whether the robot's own interaction is on, apart from the mission (0 no, 1
yes, in Mondo's reference). nebi keeps it as `ego_active` of the telemetry snapshot, true or false, and empty (None,
null in the API, `--` on the page) while the latest status leaves it out or no status of the session has come. An LZ100
read it at 1 in Camera Manual (observed, #10); what it reads otherwise, and whether the firmware sends a 0 or leaves the
field out, was not checked. It is not the camera sub-mode 6, `EGO_INTERACTION`, that `nebi mode ego` and the cockpit's
Pet mode button request: nebi confirms that request from the mission and the sub-mode of the status, and never reads the
flag for it. Only the simulator ties the two, by reporting the flag at 1 in sub-mode 6 (`types.py`
`RobotTelemetrySnapshot`, `telemetry.py`, `domains/motion.py` `start_ego_mode`, `sim/telemetry.py`,
`docs/protocol/scheduler-status.md`).

**Target**:
A person or pet that the robot's vision reports on `/data/tracking/target_data`, with an id, a box in image
coordinates from 0 to 1 and a state (`TargetState`): 0 only detected, 1 the one that the user selected, 2 that one after
the robot lost it. `lock_target` takes the id of one of them and selects it by the position of its box, and `lock_point`
selects a point in the video; `unlock_target` cancels the selection. An entry that the robot reports as lost
(`DetectedTarget.is_lost`, state 2) counts as not in view: `lock_target` refuses it, `nebi follow` and `nebi targets`
skip it and the cockpit neither lists, draws nor lets a click select it (`types.py` `DetectedTarget` and `TargetState`,
`domains/tracking.py`, `docs/protocol/target-selection.md`).

**Telemetry snapshot**:
The client's live copy of the robot's state, `RobotTelemetrySnapshot`, which a decoder registered for each topic updates
as messages arrive. Its fields start with default values, and `topic_ts` records when each topic was last received, so
that a caller can tell a live value from a default (`types.py`, `telemetry.py`).

### Connecting

**Connection flow**:
One of the ways nebi reaches a robot, a `ConnectionFlow`: `lan_sta` (the home Wi-Fi), `usb_ncm` (a USB-C cable,
`192.168.123.1`), `softap`, `ble_bootstrap` (BLE pairing, then the SoftAP), `simulator`, or `auto`, which tries
`usb_ncm`, `lan_sta`, `softap` and `ble_bootstrap` in that order (`types.py`, `flows.py`).

**SoftAP**:
The Wi-Fi access point that the robot runs itself, at `192.168.7.1`. Its name and password come over BLE, and nebi joins
it to hand the robot the home Wi-Fi credentials (`types.py` `SOFTAP_HOST`, `ble.py`, `onboarding.py`).

**Provisioning**:
Giving the robot the credentials of the home Wi-Fi so that it joins the local network: nebi pairs over BLE, joins the
SoftAP, commits the home Wi-Fi over an encrypted Zenoh session, rejoins the host's own Wi-Fi and connects on the LAN
(`onboarding.py`, `domains/wifi.py`). It has to be repeated after every power-on: the robot does not rejoin the Wi-Fi by
itself, it is back on its SoftAP (observed after a restart, #10; `flows.py` `AFTER_BOOT_HINT`).

### Voice and eyes

**Intercom**:
The two-way Opus audio link, 48 kHz mono in 20 ms frames: the robot's microphone arrives on UCP channel 2, and what the
app plays reaches the robot's speaker on `/data/audio/playback_data`. The robot encodes its microphone, and plays
downlink audio, only while an intercom session is open (`START_RECORD`), so opening one turns its microphone on
(`intercom.py`, `speaker.py`).

**Speaker**:
The arbiter of the robot's single downlink audio stream, one per intercom: one speech turn plays at a time, a new turn
interrupts the current one, and while a person talks on the intercom new turns are refused with `SPEAKER_BUSY`
(`speaker.py`).

**Eyes**:
The robot's two eyes of seven LEDs each, set as `0xRRGGBBWW` pixels on `/cmd/led/ctrl_oneway`. The firmware shows its own
eyes until frames arrive and takes them back shortly after they stop, so holding a colour means re-sending it
(`domains/led.py`).

### Faces

**Face points**:
The five points that YuNet finds in each face of the robot's video, each as (x, y) in pixels of the picture: its right
eye, its left eye, the tip of the nose and the right and left corners of the mouth, named as YuNet names them.
`FacePoints` holds them, and `FaceDetection` holds them with the score of the face, which `FaceDetection.from_yunet_row`
reads from a row of what OpenCV's `FaceDetectorYN.detect` returns. Finding them needs OpenCV, from the `nebi-cli[pet]`
extra (`nebi-cli/src/nebi_cli/head_gaze.py` `FacePoints`, `FaceDetection`, `nebi-cli/src/nebi_cli/pet_ops.py`).

**Head gaze**:
The yaw and the pitch of a head, in degrees, and whether it looks at the robot, worked out from its face points by
`estimate_head_gaze`, which gives a `HeadGaze`. `nebi who` gives them for each face as `head_yaw_deg`, `head_pitch_deg`
and `looking_at_robot`. The yaw is 0 when the nose is in line with the middle of the eyes and positive when it is right of
it in the picture; the pitch is 0 for what the method takes as a level head, the tip of the nose 0.55 of the way from the
eyes to the mouth, and positive when the head tilts up. A face looks at the robot when its yaw is within 22 degrees, its
pitch at most 26 (so a head tilted down always passes) and YuNet's score at least 0.56. These are the defaults of
`LookingLimits`, which `nebi who` lets its caller set with `--max-yaw`, `--max-pitch` and `--min-score`. It reads the
head, not the person's eyes. The method and the values come from beni-lab's `HeadGazeEstimator` (MIT, listed in `NOTICE`).
They are not calibrated, and no check of them on an LZ100 is recorded yet: it goes to
https://github.com/mmaudet/nebi/issues/10 (`nebi-cli/src/nebi_cli/head_gaze.py` `estimate_head_gaze`, `LookingLimits`,
`nebi-cli/src/nebi_cli/pet_ops.py`).

### Software

**Simulator**:
`MockNebiRobot`, an in-process robot that speaks the robot's side of the same stack (UCP, Zenoh, MD-TS, BLE and the local
HTTP services), so that clients and tests run without hardware. `tilt`, `shake`, `push` and `put_down` handle it as a person
would, by adding to the pitch, the roll and the speed that its status reports say, and its numbers were not compared with an
LZ100 (`sim/robot.py`, re-exported by `simulator.py`, `sim/handling.py`).

**Extension**:
An object with a `name`, and optionally `setup_agent`, `setup_server` and `guide_markdown`, that adds `nebi` commands,
cockpit routes or a section of `nebi guide`. It is found through the `nebi.extensions` entry-point group or
`PYNEBI_EXTENSIONS`, and nebi-cli and nebi-voice each declare one (`extensions.py`, `extension_loader.py`).

**Cockpit**:
`nebi-cockpit`, the FastAPI server and web page that own the one robot link (the robot's UCP endpoint takes a single
client), decode its video and host the extensions (`nebi-cockpit/src/nebi_cockpit/connection_manager.py`,
`nebi-cockpit/README.md`).

**Control client**:
Whoever keeps the robot under control through the cockpit: an open page that answers on `/ws/control`, a `nebi follow`
that runs, or a script that calls `POST /api/control/heartbeat`, each of them within the last 2 s
(`nebi-cockpit/README.md` "Follow watchdog", `nebi-cockpit/src/nebi_cockpit/follow_watchdog.py`).

**Follow watchdog**:
What releases a target and Spotlight 2 s after the last control client is gone, if they were asked for through this
cockpit: it centres the sticks, asks for Manual and cancels the selection until the robot reports both. It also asks
again when the robot did not get a release that somebody asked for. A robot that was put in another mode in the
meantime, such as companion or ego, stays in it and only loses the target
(`nebi-cockpit/src/nebi_cockpit/follow_watchdog.py`).

**Maintenance**:
The operations of the cockpit that can make the robot unusable or erase its recordings: a firmware upload, a format of
the robot's storage and the deletion of a recording. The server refuses them with `MAINTENANCE_DISABLED`, unless it was
started with `--allow-maintenance` (`nebi-cockpit/src/nebi_cockpit/deps.py`).

**Agent runtime**:
`AgentRuntime` of nebi-cli, the composition root of the `nebi` daemon: it dispatches the `nebi` commands and owns the
services they share. It runs inside the user's cockpit or inside the standalone daemon that `nebi up` starts, so that the
command line shares the cockpit's one robot link, and every motion it runs is bounded and ends with the sticks at neutral
(`nebi-cli/src/nebi_cli/runtime.py`, `nebi-cli/src/nebi_cli/daemon.py`).

**Tap**:
`nebi tools tap`, the command that records what the robot sends by itself: one JSON line for each message, with its
arrival time, its topic, its sequence number and the fields that it sets, in a file that only its owner can read. It sends
no command of its own: no joystick stream, no video, no frame of the motion layer and nothing under `/cmd/vt/`, and its
only messages are the three queries of the connection. It is not read-only all the same, since the heartbeats of the
transport still carry the hold word, so it must run only on a robot that nothing else has changed since nebi last sent to
it. It prints the line of its first heartbeat and, once, the warning for a first posture report that differs from it, which
only helps if a robot reports its posture before it acts on the first heartbeat (not checked on an LZ100), and its report has
both (`nebi-cli/src/nebi_cli/tap.py`, `docs/protocol/passive-recording.md`).
