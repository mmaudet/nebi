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
names depend on the mission: `CameraSubMode` for CAMERA (MANUAL, four FOLLOW modes, SPOTLIGHT, EGO_INTERACTION),
`PetSubMode` for PET (COMPANION, DOCK, UNDOCK) and `GameType` for GAME (`types.py`, `domains/games.py`, `telemetry.py`).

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
instance number. nebi's fault table gives each code a severity (Info, Warning, Error, Fatal) and a way of clearing
(`info`, `auto`, `confirm`, `user`) (`catalog/faults.py`, `telemetry.py`).

### Manual control

**Joystick word**:
The 64-bit word that carries the whole manual control state: the sticks, roll, body height, jump, flip, posture command
and speed gear, the emergency-stop bit and the stand/fold latch. `JoystickState` packs it, and nebi sends it as the
8-byte payload of UCP channel 0, which the robot publishes to `/cmd/rc/joystick`, or publishes it on that topic itself
when no UCP session is open (`types.py`, `transport/ucp.py`, `domains/motion.py`).

**Stand/fold latch**:
Bit 59 of the joystick word, a latched switch and not a button: a 0 to 1 edge folds the robot, a 1 to 0 edge stands it
up, and the robot keeps the last value it received across client sessions. nebi saves the last value it sent to each
robot host and starts every session from it, because a reconnect that began at 0 can stand a folded robot up (`latch.py`,
`types.py`).

**Dead-man**:
The five independent layers of the joystick path that stop the robot when its controller falls silent. The cockpit
re-sends a held stick at least every 80 ms and `/ws/control` applies neutral while the link is down; in nebi-lib,
`MotionController` expires stick axes after 0.5 s (`AXIS_TTL_S`), the UCP heartbeat falls back to a hold word (sticks
neutral, one-shot triggers cleared, latched bits kept) after 0.25 s (`JOYSTICK_HOLD_AFTER_S`), and every session starts
from that hold word and the saved latch (`nebi-lib/README.md` "Safety invariants", `domains/motion.py`,
`transport/ucp.py`).

### Robot state

**Posture**:
The robot's body state, reported as `robot_state` in `/status/robot/status`: nebi names 0 FOLDED, 1 MOTOR_RESET (also
called STANDING_UP), 2 JOINT_POS_CTRL and 3 BALANCING (standing). Other values of a real robot are not mapped yet, and
100 and above exist only in the simulator (`types.py` `RobotPostureState`, `telemetry.py`).

**Target**:
A person or pet that the robot's vision reports on `/data/tracking/target_data`, with an id and a box in image
coordinates from 0 to 1. `lock_target` asks the robot to track one by its id and `lock_point` by a point in the video
(`types.py` `DetectedTarget`, `domains/tracking.py`).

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
(`onboarding.py`, `domains/wifi.py`). nebi's own hint says to repeat it after every power-on, because the robot does not
rejoin the Wi-Fi by itself and only listens on Bluetooth (`flows.py` `AFTER_BOOT_HINT`).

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

### Software

**Simulator**:
`MockNebiRobot`, an in-process robot that speaks the robot's side of the same stack (UCP, Zenoh, MD-TS, BLE and the local
HTTP services), so that clients and tests run without hardware (`sim/robot.py`, re-exported by `simulator.py`).

**Extension**:
An object with a `name`, and optionally `setup_agent`, `setup_server` and `guide_markdown`, that adds `nebi` commands,
cockpit routes or a section of `nebi guide`. It is found through the `nebi.extensions` entry-point group or
`PYNEBI_EXTENSIONS`, and nebi-cli and nebi-voice each declare one (`extensions.py`, `extension_loader.py`).

**Cockpit**:
`nebi-cockpit`, the FastAPI server and web page that own the one robot link (the robot's UCP endpoint takes a single
client), decode its video and host the extensions (`nebi-cockpit/src/nebi_cockpit/connection_manager.py`,
`nebi-cockpit/README.md`).

**Agent runtime**:
`AgentRuntime` of nebi-cli, the composition root of the `nebi` daemon: it dispatches the `nebi` commands and owns the
services they share. It runs inside the user's cockpit or inside the standalone daemon that `nebi up` starts, so that the
command line shares the cockpit's one robot link, and every motion it runs is bounded and ends with the sticks at neutral
(`nebi-cli/src/nebi_cli/runtime.py`, `nebi-cli/src/nebi_cli/daemon.py`).
