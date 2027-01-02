<!-- Written by scripts/cockpit_api_doc.py: do not edit. Change the docstrings of nebi-cockpit, then run
`.venv/bin/python scripts/cockpit_api_doc.py`. -->

# Cockpit API

The cockpit page and the `nebi` command use this API, and so can any program. Bodies and answers are JSON, unless a
route says otherwise.

## Who may call it

A program on the same machine needs nothing, unless its requests come through a reverse proxy. Any other caller needs
the access token, which `nebi-cockpit serve --host <address>` prints and `PYNEBI_TOKEN` sets: in the header
`X-Pynebi-Token`, in `?token=`, or in the cookie `pynebi_token`. Without it the answer is a 403, as it is for a web page
of another origin. The WebSockets follow the same rules.

## Errors

An error has a `detail`, which says in words what went wrong. An error of the robot or of its link adds `error`, with a
`code` for programs, a `message`, a `hint` and `details`, and `connection`, the state of the link. Each route lists the
codes of its own. Any of them can also answer:

- 422 when the body or a parameter has the wrong form, or a number is outside what nebi can send. `detail` is then a
  list, with one entry for each field that was refused: its `loc` names the field and its `msg` says what is wrong.
  Nothing was sent to the robot.
- 503 `NOT_CONNECTED` when the route needs a robot and none is connected, or another code when the link is lost on the
  way.
- 504 `RPC_TIMEOUT` when the robot does not answer in time.
- 502 when the robot refuses, or when the link to it fails: the code says which.
- 500, with the text `Internal Server Error` and no `detail`, when the cockpit itself fails.

## Status

### `GET /api/health`

Is the cockpit there (`ok`), and is a robot connected (`connected`)? `stage` and `flow` say where the link is.

### `GET /api/status`

Everything the cockpit page shows. `/ws/control` pushes the same object about 15 times a second.

- `connected`, and `connection`: the link, with its stage, its last error and the robot's address.
  `connection.first_heartbeat` says what the first heartbeat of the session in force carried: bit 59 (stand or fold) and
  bit 58 (the pause) as sent, where each came from (for bit 59 `latch_source`: the `answer` of the person who connected,
  or else the latch entry of this robot, another robot's, or none, and how old it is), and `kept_stop`, about the
  emergency stop that the cockpit keeps for a robot out of reach and sends once its session is up: "waiting" while it is
  kept for this session, "sent" once it went out, and null when there is none and after Resume. The whole object is null
  before a heartbeat was sent. `connection.first_report_warning` is a text when the first posture report of the session
  disagreed with it (FOLDED with bit 59 at 0, or BALANCING with it at 1), and null otherwise. It says whether bit 59 was
  the answer of the person who connected, a value that nebi sent to this robot or a guess, and it only helps if a robot
  reports its posture before it acts on the first heartbeat, which nobody has checked on an LZ100
  (https://github.com/mmaudet/nebi/issues/10).
- `telemetry`: what the robot reports. Null when no robot was connected. Two of its fields come from the robot's
  scheduler status. `ego_active` is true or false: whether the robot's own interaction is on, apart from the mission.
  `obstacle_avoidance_flags` is a number, as the robot sends it: nebi does not read its bits. Each is null, and not
  false or 0, when the latest status does not carry it, and while no status of the session has come.
- `video`: the frames decoded so far, and their size.
- `control`: what keeps a lock or Spotlight alive, see `POST /api/control/heartbeat`.
- `maintenance`: whether the server was started with `--allow-maintenance`.
- `estop_unconfirmed`: an emergency stop was asked for, and the robot does not report the pause.
- `estop_waiting`: an emergency stop waits for a robot that is out of reach, also when another one is connected.

### `GET /api/extensions`

Loaded nebi extensions (name, version, ok, errors, commands) and the cockpit UI modules they add.

## Discovery

### `GET /api/network/interfaces`

This computer's network interfaces, without the loopback. `bind_interface` takes their names.

### `POST /api/discovery/scan`

Look for robots on the network and over Bluetooth. `robots` holds those that were found, the running simulator included.
The answer also gives this computer's interfaces and the Wi-Fi network it is on.

Body:

- `include_ble`: boolean, default `true`.
- `include_lan`: boolean, default `true`.
- `deep_lan_scan`: boolean, default `false`. Try every address of the network, not only those that this computer knows.
- `timeout`: number, default `1.8`. The most that a search waits for an answer, in seconds.

## Connection

### `POST /api/ble/bootstrap`

Pair with the robot over Bluetooth and return the name and password of its hotspot, in `credentials`. The cockpit stays
connected the way it was. If the robot waits for its button, hold it for 3 to 5 seconds. `/api/status` then shows the
stage `ble_awaiting_button_auth`, unless a robot is connected: the stage is the one of that link.

Body:

- `ble_address`: string, default `""`. The robot's Bluetooth address. Empty: the first robot found.
- `country_code`: string, default `"US"`. Two letters, sent to the robot over Bluetooth for its Wi-Fi.
- `wait_for_button_sec`: number, default `25.0`. How many seconds to wait for somebody to hold the robot's button.
- `use_simulator_ble`: boolean, default `false`. Pair with the simulator.

Errors:

- 409: `BLE_AUTH_REQUIRED`, `LINK_OP_CANCELLED`

### `POST /api/ble/provision_home_wifi`

Pair with the robot over Bluetooth, put it on your Wi-Fi and connect to it there: what it needs after a power-on. The
current link is closed first, and the button is the one of `/api/ble/bootstrap`. The answer also holds the password of
the robot's hotspot.

Body:

- `ssid`: string, required. The name of your Wi-Fi network.
- `password`: string, default `""`.
- `security`: integer or null, default `null`. The network's security, as `/api/system/wifi/scan` gives it. 0 is an open
  network. When it is not given, the password decides.
- `ble_address`: string, default `""`. The robot's Bluetooth address. Empty: the first robot found.
- `country_code`: string, default `"US"`. Two letters, sent to the robot over Bluetooth for its Wi-Fi.
- `interface`: string, default `""`. This computer's Wi-Fi interface. Empty: nebi chooses.
- `switch_os_wifi`: boolean, default `true`. Let this computer join the robot's hotspot for the time it takes, then come
  back to your Wi-Fi.
- `wait_for_button_sec`: number, default `35.0`. How many seconds to wait for somebody to hold the robot's button.
- `timeout_sec`: integer, default `30`. How many seconds the robot may take to join.
- `use_simulator_ble`: boolean, default `false`. Use the simulator.

Errors:

- 409: `BLE_AUTH_REQUIRED`, `ZENOH_AUTH_REQUIRED`, `LINK_OP_CANCELLED`
- 502: `LAN_ROBOT_NOT_FOUND`, `NO_ROBOT_FOUND`, `USB_NETWORK_NOT_FOUND`, `BLE_DEVICE_NOT_FOUND`, `UCP_HANDSHAKE_TIMEOUT`

### `GET /api/connection/latch`

What nebi last sent to the robot at `host` for its stand or fold bit, for the question that a connection asks: is the
robot seated or standing? The Connect dialog of the page offers `answer` as the default, with `words` beside it. Empty
`host`: the usual address of the `flow` stands for it (the hotspot's for `softap` and `ble_bootstrap`, the USB-C cable's
for `usb_ncm`), and for any other flow the robot's address is not known yet, so the entry saved last is offered, and the
words say that the robot may be another one.

- `answer`: `seated` or `standing`, the value of that entry. Null when nebi has no entry to say it, and then nothing is
  offered: the person has to say. Nothing is read from the robot, and nothing is guessed.
- `source`: `own` (the entry of this robot), `borrowed` (another robot's, the latest) or `none`. `entry` is the key of
  the entry that `answer` comes from, `key` the robot's own key (null for an address that keeps no latch, such as the
  simulator's, and while the address is not known), and `age_s` how many seconds ago the entry was saved.
- `words`: these in a sentence, the way the line of a first heartbeat says them.

Query:

- `host`: string, default `""`.
- `flow`: string, default `""`.

### `POST /api/connection`

Close the current link and connect another way. The answer is the one of `/api/status`, whose
`connection.first_heartbeat` says what the first heartbeat of the new session carried. After a connection over
Bluetooth, it also holds the name and password of the robot's hotspot (`ble_credentials`). A newer request takes over:
the older one then answers `LINK_OP_CANCELLED`.

`posture` is the answer to "is the robot seated or standing?": the first heartbeat then carries it as bit 59 (seated is
1, standing is 0), `connection.first_heartbeat.latch_source` is `answer`, and nebi saves it as the last value that it
sent to this robot. Without it, nothing is guessed: the first heartbeat carries what the latch gave, as before, and the
answer has `warnings`, a list with a text that says which value that was and where it came from. The same text is in the
log. A robot that is not where bit 59 says may be stood up or folded by that heartbeat, which nobody has checked on an
LZ100 (https://github.com/mmaudet/nebi/issues/10). The built-in simulator is no robot: it gets no warning. The route
`/api/connection/retry` repeats the request with its `posture`.

Body:

- `mode`: string, default `"simulator"`. The older name of `flow`, used when that one is not given. `robot` chooses the
  flow from `host` and the ports.
- `flow`: string or null, default `null`. `lan_sta` (your Wi-Fi), `softap` (the robot's hotspot), `usb_ncm` (a USB-C
  cable), `ble_bootstrap` (Bluetooth, then the hotspot), `auto` (what a search finds) or `simulator`.
- `host`: string, default `""`. The robot's address. Empty: the usual one of the flow or, with `lan_sta`, a search on
  the network.
- `ucp_port`: integer, default `9007`. The ports only count with the mode `robot` and a `host`: one that is not the
  robot's connects straight there, for a simulator or a port that is forwarded.
- `config_port`: integer, default `8010`.
- `media_port`: integer, default `8084`.
- `ota_port`: integer, default `8088`.
- `bind_interface`: string, default `""`. The network interface to go through. Empty: nebi chooses.
- `ble_address`: string, default `""`. The robot's Bluetooth address. Empty: the first robot found.
- `country_code`: string, default `"US"`. Two letters, sent to the robot over Bluetooth for its Wi-Fi.
- `join_wifi`: boolean, default `false`. With `ble_bootstrap`: have this computer join the robot's hotspot.
- `wait_for_button_sec`: number, default `25.0`. How many seconds to wait for somebody to hold the robot's button.
- `auto_reconnect`: boolean, default `true`. Connect again when the link drops.
- `posture`: string or null, default `null`. Whether the robot is `seated` or `standing` now, as the person who connects
  says. The first heartbeat of the new session then carries it as bit 59 (seated is 1, standing is 0), and nebi saves it
  as the last value that it sent to this robot. Not given: the first heartbeat carries what the latch gave, and the
  answer has a warning. Nothing infers it. `GET /api/connection/latch` says what the latch holds.

Errors:

- 409: `BLE_AUTH_REQUIRED`, `ZENOH_AUTH_REQUIRED`, `LINK_OP_CANCELLED`
- 502: `LAN_ROBOT_NOT_FOUND`, `NO_ROBOT_FOUND`, `USB_NETWORK_NOT_FOUND`, `BLE_DEVICE_NOT_FOUND`, `UCP_HANDSHAKE_TIMEOUT`

### `POST /api/connection/disconnect`

Close the link, or give up the connection that is being made. The answer is the one of `/api/status`.

Errors:

- 409: `LINK_OP_CANCELLED`

### `POST /api/connection/retry`

Connect again the way that was last asked, with the `posture` that it carried. When nothing was asked yet, that is the
simulator.

Errors:

- 409: `BLE_AUTH_REQUIRED`, `ZENOH_AUTH_REQUIRED`, `LINK_OP_CANCELLED`
- 502: `LAN_ROBOT_NOT_FOUND`, `NO_ROBOT_FOUND`, `USB_NETWORK_NOT_FOUND`, `BLE_DEVICE_NOT_FOUND`, `UCP_HANDSHAKE_TIMEOUT`

## Simulator

### `POST /api/sim/pairing_button`

Simulator: hold the button that allows a Bluetooth pairing or, with `reset`, forget what was allowed. The simulator is
started if needed, but the cockpit does not connect to it.

Body:

- `reset`: boolean, default `false`. Forget what was allowed, instead of holding the button.
- `require_button`: boolean, default `true`. With `reset`: the next pairing needs the button.

### `POST /api/sim/link_drop`

Simulator: cut the link for `duration_sec` seconds, to see how the cockpit recovers. 400 when no simulator runs.

Body:

- `duration_sec`: number, default `4.2`.

## Motion

### `POST /api/motion/stand`

Stand up. It is refused while the charging cable locks the robot, until the robot has reported its posture, and while
the emergency stop holds.

Errors:

- 409: `ROBOT_CHARGING_LOCKED`, `ROBOT_PAUSED`
- 502: `POSTURE_UNKNOWN`

### `POST /api/motion/sit`

Sit down: the robot folds its legs, and stays folded until `/api/motion/stand`. It is refused while the emergency stop
holds.

Errors:

- 409: `ROBOT_PAUSED`

### `POST /api/motion/estop`

Pause the robot. Sent again, it changes nothing: only `/resume` releases the pause. `is_paused` is what the robot
reports (None: nothing), `ok` says whether it reports the pause, and if it does not, `hint` says what that means.

While the robot is out of reach, the stop waits: it goes out as soon as the same robot is connected again, unless
`/resume` takes it back first or the cockpit ends. One that is asked before the first connection, or while a connection
is being made, goes to the robot that is then connected.

While the stop holds, or waits, a request that moves the robot is refused, and nothing is sent to the robot, so that
`/resume` starts nothing by itself. Over HTTP the answer is a 409 with the code `ROBOT_PAUSED`, for stand, sit, jump,
flip, a switch to any mission or sub-mode other than Camera Manual (`/mission`, `/ego`, and `/api/tracking/follow_mode`
for Spotlight), the start, the resume and the restart of a game, a game's input, and the replay of a camera trajectory.
On `/ws/control`, a stick that is not centred, another height and a `game_input` get no answer: they are dropped, and
the socket goes on, so that its dead-man switch still works. A half-turn is answered with `ok: false` and the same
error. What ends a movement goes through: `/estop`, `/resume`, centred sticks and Camera Manual.

### `POST /api/motion/resume`

Release the pause, or take back a stop that the robot never confirmed or that waits for it. Same answer as `/estop`, the
other way round. No release waits for a robot that is out of reach: if it is paused once it is connected again, resume
it then.

### `POST /api/motion/jump`

Jump on the spot. Nothing is sent without `"confirm": true`.

Body:

- `height`: number, default `0.8`. Ignored: the jump command carries no height.
- `confirm`: boolean, default `false`. Has to be true: the robot moves at once.

Errors:

- 400: `CONFIRM_REQUIRED`
- 409: `ROBOT_PAUSED`

### `POST /api/motion/flip`

Flip. Nothing is sent without `"confirm": true`.

Body:

- `direction`: integer, 1 to 4, default `2`. 1 to the front, 2 to the back, 3 to the left, 4 to the right.
- `confirm`: boolean, default `false`. Has to be true: the robot moves at once.

Errors:

- 400: `CONFIRM_REQUIRED`
- 409: `ROBOT_PAUSED`

### `POST /api/motion/speed_gear`

Set the speed gear. Only 2, the standard gear, is sent: 1 (soft) and 3 (sport) are refused with the code
`SPEED_GEAR_UNSUPPORTED`, and nothing is sent. nebi puts its speed gear on bits 56 and 57 of the joystick word: Soft
would send 0 there and Sport 2. Mondo's reference names those two bits nav_flag and puts the speed gear on bits 54 and
55, so the robot may read a 0 or a 2 as a navigation setting and not as a gear, and nobody has checked on an LZ100 what
it does with either. nebi keeps to Standard, which it sends as 1. See https://github.com/mmaudet/nebi/issues/122, and
https://github.com/mmaudet/nebi/issues/10 for the checks on a robot. The cockpit's page disables the two buttons.

Body:

- `gear`: integer, 1 to 3, default `2`. 1 is soft and 3 is sport, and both are refused. 2 is standard.

Errors:

- 501: `SPEED_GEAR_UNSUPPORTED`

### `POST /api/motion/mission`

Ask the robot for another mission. `result_code` is the robot's answer: 0 when it accepted.

Of the camera's sub-modes, nebi only sends Manual (0), Spotlight (1) and ego (6). For the first two, the answer also has
to show that the robot is in the one that was asked for. While the emergency stop holds, only Camera Manual (mission 1,
sub-mode 0) is sent: it ends what the robot does by itself.

The Pet mission with sub-mode 1 or 2, which is what the dock and the undock would send, is refused with the code
`DOCK_UNSUPPORTED` and nothing is sent, also while the emergency stop holds, as `POST /api/motion/dock` and `/undock`
refuse it. Pet with sub-mode 0 goes out.

Body:

- `mission_id`: integer, 0 to 4294967295, required. 1 camera, 2 game, 3 pet, 4 self-calibration, 10 QA, 11 RL.
- `sub_mode`: integer, 0 to 4294967295, default `0`. Depends on the mission. For the camera: 0 Manual, 1 Spotlight, 6
  ego.

Errors:

- 400: `UNKNOWN_SUB_MODE`
- 409: `ROBOT_PAUSED`
- 501: `FOLLOW_NOT_AVAILABLE`, `DOCK_UNSUPPORTED`
- 502: `MISSION_REJECTED`, `SUB_MODE_NOT_APPLIED`

### `POST /api/motion/dock`

Always refused, and nothing is sent. A dock would send the Pet mission with sub-mode 1 and an undock with sub-mode 2.
Mondo's reference lists no sub-mode 1 for that mission and gives 2 to the docking, so an undock could send a robot that
is off its base back to it, and the reference does not say how to leave a base. Nobody has checked either request on an
LZ100 with a base. See https://github.com/mmaudet/nebi/issues/122, and https://github.com/mmaudet/nebi/issues/10 for the
checks on a robot. The cockpit's page disables the button.

Errors:

- 501: `DOCK_UNSUPPORTED`

### `POST /api/motion/undock`

Always refused, and nothing is sent. A dock would send the Pet mission with sub-mode 1 and an undock with sub-mode 2.
Mondo's reference lists no sub-mode 1 for that mission and gives 2 to the docking, so an undock could send a robot that
is off its base back to it, and the reference does not say how to leave a base. Nobody has checked either request on an
LZ100 with a base. See https://github.com/mmaudet/nebi/issues/122, and https://github.com/mmaudet/nebi/issues/10 for the
checks on a robot. The cockpit's page disables the button.

Errors:

- 501: `DOCK_UNSUPPORTED`

### `POST /api/motion/ego`

Start the robot's pet mode: `EGO_INTERACTION`, a sub-mode of the camera mission. nebi refuses it to a robot that does
not stand, and the robot only switches while it keeps still (assumption). `entered` says whether it switched: null when
it did not report its mode. `hint` says what to do when it did not. It is refused while the emergency stop holds.

Errors:

- 409: `EGO_MODE_NEEDS_STANDING`, `ROBOT_PAUSED`

## Tracking

### `POST /api/tracking/lock_target`

Select a target of `telemetry.targets` by the place of its box. Two targets can share an id: with `x` and `y`, the point
that was clicked, the nearest one is taken. A target that the robot reports as lost (`target_state` 2) is refused with
`TARGET_NOT_IN_VIEW`, and nothing is sent. Something has to keep the lock alive, see `POST /api/control/heartbeat`.

Body:

- `target_id`: integer, required. The `target_id` of one of the `telemetry.targets` that the robot does not report as
  lost (`target_state` 2): a lost one is refused with `TARGET_NOT_IN_VIEW`.
- `x`: number or null, default `null`.
- `y`: number or null, default `null`.

Errors:

- 409: `TARGET_NOT_IN_VIEW`, `SELECTION_REFUSED`

### `POST /api/tracking/lock_point`

Select what is at a point of the picture, as `/api/tracking/lock_target` does with a target.

Body:

- `x`: number, required. From 0, the left edge of the picture, to 1.
- `y`: number, required. From 0, the top of the picture, to 1.

Errors:

- 409: `SELECTION_REFUSED`

### `POST /api/tracking/unlock`

Drop the selected target. The robot's acknowledgement comes back as it is.

### `POST /api/tracking/follow_mode`

Switch to Spotlight, where the camera keeps the selected target in the picture while the sticks still drive the robot,
or back to Manual. Follow, which drives the robot, is refused for now. While the emergency stop holds, only Manual is
sent.

Body:

- `sub_mode`: integer, default `1`. 1 is Spotlight, 0 Manual.
- `distance_m`: number or null, default `null`. Ignored: it is for Follow.
- `orbit_speed`: number or null, default `null`. Ignored: it is for Follow.

Errors:

- 400: `UNKNOWN_SUB_MODE`
- 409: `ROBOT_PAUSED`
- 501: `FOLLOW_NOT_AVAILABLE`
- 502: `MISSION_REJECTED`, `SUB_MODE_NOT_APPLIED`

### `POST /api/tracking/target_type`

Choose what the robot looks for. The command that this route sends, `/cmd/tracking/model_switch_cmd`, is not in Mondo's
reference, so what its numbers select was not checked (https://github.com/mmaudet/nebi/issues/75). Mondo's reference
gives 0 for a person and 1 for a dog only in the robot's status. The cockpit's page keeps its Detect menu off.

Body:

- `value`: integer, 0 to 4294967295, required. The type of target to look for. The command that takes it,
  `/cmd/tracking/model_switch_cmd`, is not in Mondo's reference, so what 0, 1 and 2 select was not checked.

### `GET /api/tracking/pnl_mode`

The mode of the robot's positioning service: 0 for localization, 2 for mapping, 1, 3 and 4 for calibrations.

### `POST /api/tracking/pnl_mode`

Switch the robot's positioning service: 0 for localization, 2 for mapping. Keep the robot still, because every switch
seems to reset its odometry (assumption). The calibration modes (1, 3 and 4) are refused with a 400.

Body:

- `value`: integer, required.

## Games

### `POST /api/games/start`

Start one of the robot's games: `games` in `/api/catalog` lists them. It is refused while the emergency stop holds.

Body:

- `game_type`: integer, 0 to 4294967295, required. The `id` of one of the `games` in `/api/catalog`.

Errors:

- 409: `ROBOT_PAUSED`
- 502: `MISSION_REJECTED`

### `POST /api/games/action`

Act on the running game. While the emergency stop holds, `resume` and `restart` are refused, and `pause` and `stop` are
not.

Body:

- `action`: string, required. `pause`, `resume`, `restart` or `stop`. Any other word stops the game too.

Errors:

- 409: `ROBOT_PAUSED`

### `POST /api/games/input`

Send one sample of a player's tilt and buttons to the running game. A controller that sends many uses the `game_input`
message of `/ws/control`. It is refused while the emergency stop holds.

Body:

- `pitch_deg`: number, default `0.0`.
- `roll_deg`: number, default `0.0`.
- `yaw_deg`: number, default `0.0`.
- `jump`: boolean, default `false`.
- `action_pressed`: boolean, default `false`.

Errors:

- 409: `ROBOT_PAUSED`

## Control

### `POST /api/control/heartbeat`

A script's proof of life for the follow watchdog: a lock, Spotlight or follow started through this cockpit is released
unless a `/ws/control` page answers, or this is called, at least every 2 s.

## Video

### `GET /api/video/snapshot.jpg`

The latest frame of the live video, as a JPEG. 503 when there is none.

### `GET /api/video/mjpeg`

The live video as MJPEG (`multipart/x-mixed-replace`), for a viewer that cannot use `/ws/video`.

## Camera

### `POST /api/camera/photo`

Always refused. Mondo's reference lists the still-photo command as reserved and not yet active: the robot would neither
take the photo nor report an error, so nebi does not send it. Whether an LZ100 acts on that command was not checked
(https://github.com/mmaudet/nebi/issues/75). Use `/api/video/snapshot.jpg`, or record a clip.

Errors:

- 501: `CAMERA_PHOTO_UNSUPPORTED`

### `POST /api/camera/record/start`

Start recording a video on the robot. The answer comes once the robot confirmed: `confirmed_by` is `rsp` for a reply
that says the recording is on, which only a camera that declared `record_response_version` 2 gives, and `status` for
what the camera reports. Any other reply keeps the wait for the camera status, and without it in time the error is
`RECORD_STATE_UNCONFIRMED`.

Errors:

- 502: `RECORD_START_REJECTED`, `RECORD_STATE_UNCONFIRMED`

### `POST /api/camera/record/stop`

Stop the recording. The answer is the one of `/api/camera/record/start`.

Errors:

- 502: `RECORD_STOP_REJECTED`, `RECORD_STATE_UNCONFIRMED`

### `POST /api/camera/highlight`

Mark this moment in the running recording.

Errors:

- 409: `CAMERA_NOT_RECORDING`

### `POST /api/camera/zoom`

Set the digital zoom, from 1.0 to 2.0 in steps of 0.1. A value outside that range is brought back into it.

Body:

- `zoom_x`: number, default `1.0`.

### `POST /api/camera/eis`

Set how strong the image stabilization is. `"enabled": false` sends level 0, and some robots keep stabilizing all the
same (https://github.com/Mondo-Robotics/Beni-SDK).

Body:

- `enabled`: boolean, default `true`.
- `level`: integer, 0 to 4294967295, default `1`. 1 is standard, 2 enhanced.

### `POST /api/camera/horizon_lock`

Always refused: the robot has no horizon lock (https://github.com/Mondo-Robotics/Beni-SDK).

Body:

- `enabled`: boolean, default `true`.

Errors:

- 501: `CAMERA_HORIZON_LOCK_UNSUPPORTED`

### `POST /api/camera/profile`

Choose the resolution and frame rate of the recordings: `camera_profiles` in `/api/catalog` lists them. The camera seems
to refuse while it records, or while the pre-recording is on (assumption), and the answer does not say so.

Body:

- `profile_id`: integer, 0 to 4294967295, required. The `id` of one of the `camera_profiles` in `/api/catalog`.

### `POST /api/camera/pro_exposure`

Set the exposure by hand, or give it back to the camera with `"pro_mode": false`.

Body:

- `pro_mode`: boolean, default `true`. False gives everything back to the camera.
- `shutter_ns`: integer, 0 to 18446744073709551615, default `0`. The exposure time in nanoseconds. 0 leaves it to the
  camera.
- `iso`: integer, 0 to 4294967295, default `0`. 0 leaves it to the camera.
- `wb_kelvin`: integer, 0 to 4294967295, default `5500`. The white balance. 0 leaves it to the camera.
- `ev_compensation`: number, default `0.0`.

### `POST /api/camera/pre_record`

Turn the camera's pre-recording on or off. nebi asks for 15 seconds of it.

Body:

- `enabled`: boolean, default `true`.

### `POST /api/camera/stream`

Change the live video. Only the fields that are given count.

Body:

- `streaming`: boolean or null, default `null`. True starts the live video, false stops it.
- `bitrate_kbps`: integer, 0 to 4294967295 or null, default `null`.
- `fps`: integer, 0 to 4294967295 or null, default `null`.
- `request_idr`: boolean, default `false`. Ask for a whole picture now, as a viewer that has just come needs.

### `GET /api/camera/trajectories`

The trajectories that the robot can replay, each with its `id`, its `name` and its number of samples.

### `POST /api/camera/trajectories/play`

Replay one of the trajectories of `/api/camera/trajectories`. It is refused while the emergency stop holds.

Body:

- `trajectory_id`: string, required.

Errors:

- 409: `ROBOT_PAUSED`

### `POST /api/camera/trajectories/stop`

Stop the replay.

## System

### `GET /api/catalog`

What the robot and the cockpit offer, for a menu: connection flows, camera profiles, robot parameters, games, sound
effects and eye expressions (`led_presets`).

### `POST /api/audio/sound_effect`

Play one of the robot's sounds.

Body:

- `value`: integer, 0 to 4294967295, required. The `id` of one of the `sound_effects` in `/api/catalog`.

### `POST /api/audio/play_file`

Play an audio file that is on the robot, or stop it.

Body:

- `audio_path`: string, required. Where the file is on the robot.
- `play_action`: integer, 0 to 4294967295, default `1`. 1 plays, 0 stops.

### `POST /api/audio/voice_wakeup`

Turn the robot's own wake word on, or pause it.

Body:

- `enabled`: boolean, default `true`.

### `GET /api/audio/intercom`

Is the intercom on (`active`)? Also the number of audio frames received and sent.

### `POST /api/audio/intercom`

Turn the robot's microphone on or off. The sound itself goes through `/ws/intercom`, which turns the microphone on by
itself.

Body:

- `enabled`: boolean, default `true`.

### `GET /api/audio/parameter`

Diagnostic: raw audio-service parameter read (`/cmd/common/get_parameter_req`).

Query:

- `category`: integer, 0 to 4294967295, required.
- `parameter_id`: integer, 0 to 4294967295, required.

### `POST /api/audio/mic/scan`

Start or stop the robot's search for Bluetooth microphones. The cockpit does not read what the search finds.

Body:

- `enabled`: boolean, default `true`.

### `POST /api/audio/mic/select`

Choose the microphone that the robot records with.

Body:

- `kind`: integer, 0 to 2, default `0`. 0 is no microphone, 1 the robot's own, 2 a Bluetooth one.
- `mac`: string, default `""`. The address of the Bluetooth microphone. Only `kind` 2 reads it.

### `POST /api/system/ping`

Send a message that the robot sends back: `rtt_ms` is the time it took.

### `GET /api/system/params`

The robot's parameters, in `values`. When the answer has `defaults`, it lists the parameters that could not be read:
their value is the one of the catalog, not the robot's.

### `POST /api/system/params`

Change robot parameters. `committed` lists those that the robot took and `failed`, when it is there, the others: `ok` is
then false, with a 200.

Body:

- `values`: object, required. The new value of each parameter, by its `key` in the `params` of `/api/catalog`.

### `POST /api/system/led_expression`

The older way to play an eye expression: prefer `/api/eyes/expression`.

Body:

- `effect`: string, default `"happy.csv"`. One of the `led_presets` in `/api/catalog`.
- `play_count`: integer, default `1`. How many times to play it.

Errors:

- 400: `LED_UNKNOWN_EXPRESSION`, `LED_BAD_LOOPS`

### `POST /api/system/led_rgb`

The older way to show a colour, for 30 seconds: prefer `/api/eyes/color`.

Body:

- `r`: integer, default `0`.
- `g`: integer, default `210`.
- `b`: integer, default `255`.

Errors:

- 400: `LED_BAD_COLOR`

### `POST /api/system/uwb/vibrate`

Make a remote control vibrate.

Body:

- `slot`: integer, 0 to 4294967295, default `0`. Which remote control.
- `level`: integer, 0 to 4294967295, default `2`.

### `GET /api/system/hms`

Active faults (from /status/hms/event_broadcast raise/clear events) and the recent event log.

### `POST /api/system/hms/refresh`

Ask the robot for its active fault set; firmware that does not answer falls back to the event-built set.

### `POST /api/system/hms/clear`

Acknowledge a fault that the robot asked the app to confirm. The others clear by themselves once their cause is gone.

Body:

- `code`: string, default `"0x01010001"`. The code of the fault, in hexadecimal.
- `instance`: integer, default `0`.

Errors:

- 409: `HMS_NO_PENDING_ACTION`

### `POST /api/system/hms/inject_sim_fault`

Simulator: raise this fault. 400 when no simulator runs.

Body:

- `code`: string, default `"0x01010001"`. The code of the fault, in hexadecimal.
- `instance`: integer, 0 to 4294967295, default `0`.

### `GET /api/system/wifi/scan`

The Wi-Fi networks that the robot sees.

### `POST /api/system/wifi/connect`

Tell the robot to join a Wi-Fi network: `result` is its answer. The cockpit does not follow it there, which is what
`/api/system/wifi/provision` is for.

Body:

- `ssid`: string, required.
- `password`: string, default `""`.
- `security`: integer, 0 to 4294967295, default `2`. The network's security, as `/api/system/wifi/scan` gives it. 0 is
  an open network.

### `POST /api/system/wifi/provision`

Put the connected robot on your Wi-Fi and, unless `switch_connection` is false, connect to it there. When it fails, the
robot goes back to its hotspot.

Body:

- `ssid`: string, required.
- `password`: string, default `""`.
- `security`: integer, 0 to 4294967295, default `2`. The network's security, as `/api/system/wifi/scan` gives it. 0 is
  an open network.
- `switch_connection`: boolean, default `true`. Connect to the robot on your Wi-Fi once it is there.
- `timeout_sec`: integer, default `25`. How many seconds the robot may take to join.

Errors:

- 409: `LINK_OP_CANCELLED`
- 502: `WIFI_PROVISION_WRONG_KEY`, `WIFI_PROVISION_FAILED`

### `POST /api/system/wifi/station`

Switch the robot from its hotspot to the Wi-Fi network it knows. The cockpit does not follow it there.

### `POST /api/system/wifi/switch_ap`

Send the robot back to its own hotspot, where its address is `target_ap_ip`.

### `POST /api/system/ota/upload`

Send a firmware archive to the robot, 2 GiB at most, and start the upgrade. Only with a server that was started with
`--allow-maintenance`.

Body (`multipart/form-data`):

- `file`: string, required.

Errors:

- 403: `MAINTENANCE_DISABLED`
- 413: `OTA_TOO_LARGE`

## Eyes

### `GET /api/eyes`

What the eyes show (`status`), and the expressions and colours to choose from. It answers without a robot too.

### `POST /api/eyes/color`

Show one colour on both eyes, for a time or until `/api/eyes/release`. Black keeps them dark. The answer is the `status`
of `/api/eyes`.

Body:

- `r`: integer, default `0`. Each channel goes from 0 to 255.
- `g`: integer, default `210`.
- `b`: integer, default `255`.
- `w`: integer, default `0`.
- `hex`: string or null, default `null`. `#rrggbb` or `#rrggbbww`, instead of the four channels.
- `hold_sec`: number or null, default `30.0`. How many seconds to keep the colour, 24 hours at most. Null keeps it until
  `/api/eyes/release`.
- `brightness`: number, default `1.0`. From 0 to 1.
- `refresh_hz`: number, default `5.0`. How often the colour is sent while it is held, from 5 to 50 times a second. A
  higher rate lets less of a standing robot's own eye animation through (https://github.com/mmaudet/nebi/issues/10).

Errors:

- 400: `LED_BAD_COLOR`, `LED_BAD_HOLD`, `LED_BAD_BRIGHTNESS`, `LED_BAD_REFRESH`

### `POST /api/eyes/expression`

Play one of the `expressions` of `/api/eyes`. The answer is the `status` of `/api/eyes`.

Body:

- `name`: string, default `"happy"`.
- `loops`: integer, 0 or more, default `2`. How many times to play it. 0 repeats until `/api/eyes/release`.
- `brightness`: number, default `1.0`. From 0 to 1.

Errors:

- 400: `LED_UNKNOWN_EXPRESSION`, `LED_BAD_LOOPS`, `LED_BAD_BRIGHTNESS`

### `POST /api/eyes/release`

Give the eyes back to the robot, which takes them a moment later.

## Media

### `GET /api/media/status`

Can the album be read? `state` is `ok`, `empty`, `auth_error`, `unreachable` or `error`: even a refusal is a 200.

### `GET /api/media/stats`

How many photos and videos the robot holds, and the space they take.

Errors:

- 502: `MEDIA_TOKEN_MISSING`, `MEDIA_AUTH_REQUIRED`, `MEDIA_UNREACHABLE`, `MEDIA_STORAGE_BUSY`, `MEDIA_HTTP_ERROR`

### `GET /api/media/files`

One page of the robot's recordings, newest first. While `has_more` is true, pass `next_cursor` as `cursor` for the next
page. A video carries the ids of its thumbnail and of its light version (`thumbnail_file_id`, `proxy_file_id`):
`include_aux` lists those files too.

Query:

- `limit`: integer, default `50`.
- `file_type`: string or null, default `null`.
- `cursor`: string or null, default `null`.
- `include_aux`: boolean, default `false`.

Errors:

- 502: `MEDIA_TOKEN_MISSING`, `MEDIA_AUTH_REQUIRED`, `MEDIA_UNREACHABLE`, `MEDIA_STORAGE_BUSY`, `MEDIA_HTTP_ERROR`

### `GET /api/media/files/{file_id}`

What the robot knows about one recording.

Errors:

- 502: `MEDIA_TOKEN_MISSING`, `MEDIA_AUTH_REQUIRED`, `MEDIA_UNREACHABLE`, `MEDIA_STORAGE_BUSY`, `MEDIA_HTTP_ERROR`,
  `MEDIA_NOT_FOUND`

### `DELETE /api/media/files/{file_id}`

Delete a recording for good. Only with a server that was started with `--allow-maintenance`.

Errors:

- 403: `MAINTENANCE_DISABLED`
- 502: `MEDIA_TOKEN_MISSING`, `MEDIA_AUTH_REQUIRED`, `MEDIA_UNREACHABLE`, `MEDIA_STORAGE_BUSY`, `MEDIA_HTTP_ERROR`,
  `MEDIA_NOT_FOUND`

### `GET /api/media/sessions`

The recording sessions, as the robot lists them.

Errors:

- 502: `MEDIA_TOKEN_MISSING`, `MEDIA_AUTH_REQUIRED`, `MEDIA_UNREACHABLE`, `MEDIA_STORAGE_BUSY`, `MEDIA_HTTP_ERROR`

### `GET /api/media/files/{file_id}/content`

The file itself, as it arrives from the robot. `Range` requests work, so that a player can seek.

Errors:

- 502: `MEDIA_TOKEN_MISSING`, `MEDIA_AUTH_REQUIRED`, `MEDIA_UNREACHABLE`, `MEDIA_STORAGE_BUSY`, `MEDIA_HTTP_ERROR`,
  `MEDIA_NOT_FOUND`

### `POST /api/media/format`

Erase the robot's storage. Only with a server that was started with `--allow-maintenance`.

Errors:

- 403: `MAINTENANCE_DISABLED`

## Voice

### `GET /api/voice/engines`

TTS engines (best first) with their emotions and voice presets; `default` is what `say` uses without `engine`.

### `GET /api/voice/status`

Is Nebi speaking (who/what/remaining), and is the intercom mic held.

### `POST /api/voice/say`

Render `text` with a TTS engine and play it on the robot speaker (interrupts any current speech).

Body:

- `text`: string, at most 500 characters, default `""`. What to say. Without any, Nebi babbles.
- `engine`: string or null, default `null`. The speech engine. Null: the one that `PYNEBI_TTS_ENGINE` names, or the best
  one.
- `emotion`: string or null, default `null`. Null: the one of an emoji in the text, or `neutral`.
- `preset`: string or null, default `null`. The engine's voice. Null: its first.
- `volume`: number, 0 to 2, default `1.0`. What the sound is multiplied by.
- `babble`: boolean, default `false`. Babble instead of speaking.
- `wait`: boolean, default `false`. Answer once the sound was played, with `frames_sent` and `interrupted`.

Errors:

- 400: `UNKNOWN_ENGINE`, `UNKNOWN_PRESET`, `BAD_TEXT`
- 409: `SPEAKER_BUSY`
- 502: `TTS_FAILED`

### `POST /api/voice/stop`

Silence whatever Nebi is saying (cockpit speech or `nebi say`). No-op when quiet.

## WebSockets

### `/ws/video`

The live video: every message is one frame, as a JPEG. The server reads nothing here. A viewer that is slow misses
frames rather than falling behind.

### `/ws/control`

Drive the robot and follow its state. Every message is a JSON object with a `type`.

The client sends:

- `joystick`: the sticks, from -1 to 1. `ly` drives forward, `lx` sideways, `rx` turns the robot, `ry` tilts the camera
  and `roll` the body. `height` is the body's, from 0 to 1. A stick that is left out is centred. `roll_mode` and
  `gamepad_source` only set their bit of the joystick word. With `roll_mode`, the simulator tilts the body with `lx`.
  Mondo's reference gives `lx`, `rx` and that bit other meanings (https://github.com/mmaudet/nebi/issues/72). The
  cockpit's page keeps its Roll tilt switch off and sends `roll_mode` false, because nobody has checked bit 61 on an
  LZ100 (https://github.com/mmaudet/nebi/issues/10, refused in https://github.com/mmaudet/nebi/issues/122).
- `turn`, with an `action`: `start` makes half a turn to the left, which the client holds like a stick. It sends `hold`
  again within the delay of the dead-man switch, and within 0.5 s at most, and `stop` ends the turn.
- `game_input`: the fields of `POST /api/games/input`.
- `heartbeat`: answers the status messages, about twice a second, to keep a lock or Spotlight alive. No other message
  counts as an answer (`nebi_cockpit.follow_watchdog`).

The server sends:

- `status`, about 15 times a second: the object of `GET /api/status`.
- `turn`, once, when a half-turn ends: `ok` and the result of `MotionController.turn_around()`, whose `stopped_reason`
  says why it ended, or `ok: false` with `detail` and `error`.
- `error`: its `message` says what was wrong with a message of the client.

While the emergency stop holds, a stick that is not centred, another height and a `game_input` are dropped: nothing is
sent to the robot, no answer comes back, and the socket goes on, so that the dead-man switch still works. A half-turn is
refused with `ok: false` and the `ROBOT_PAUSED` error.

Dead-man switch: the sticks go neutral when no joystick message came for 0.5 s (`?deadman_ms=` changes that, from 200 to
5000), or when the socket closes, so a controller that crashed or lost its connection (a browser tab, a script) can
never leave the robot driving. A client that holds a stick must keep sending it, at 10 Hz or more: the motion layer also
expires the sticks about 0.5 s after their last update. Neutral is applied even while the link to the robot is down, so
nothing resumes after a reconnection.

### `/ws/intercom`

Talk with whoever is near the robot. The sound is PCM (s16le, 48 kHz, mono) both ways, in binary messages. The others
are JSON objects with a `type`.

The client sends:

- `start`: turns the robot's microphone on and sends its sound here.
- `stop`: leaves the intercom. The robot's microphone is turned off when no client is left.
- `talk`, with `on`: true takes the robot's speaker and interrupts a speech, and `/api/voice/say` then answers
  `SPEAKER_BUSY` until `on` is false. One client can talk at a time.
- A binary message: the sound of the client's microphone, of any length. It only plays while the client talks.

The server sends:

- `hello`, first: the format of the sound (`sample_rate`, `frame_samples`, `format`).
- `state`, twice a second and after each message of the client: `connected`, `joined`, `talking`, and the state of the
  intercom (`active`, `rx_frames`, `tx_frames`, `rx_age_s`, `last_ret_code`).
- `error`: its `message` says what was refused.
- A binary message: 20 ms of the robot's microphone (1920 bytes).

## Extensions

An installed extension can add routes of its own, which are not in this page: `GET /api/extensions` lists the extensions
that are loaded. nebi-cli adds `/agent/call`, `/agent/ping` and `/agent/activity`, through which the `nebi` command
works.
