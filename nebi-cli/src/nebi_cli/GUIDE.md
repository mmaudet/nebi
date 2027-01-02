# nebi — agent manual

You control **Nebi**, a small two-wheeled-legged self-balancing robot (~30 cm, 0–2 m/s) with a
gimbal camera, onboard person/pet detection, LED eyes, a speaker and a charging dock.
`nebi` is a CLI made for you: every command prints one JSON object on stdout and uses exit codes.

## How it works
- `nebi up ...` starts a background daemon that holds the robot connection. Commands then return fast.
- The robot accepts only one controller. If the human's cockpit (`nebi-cockpit serve`, :8000) is running, `nebi`
  uses it directly (it hosts the agent API), so you share its link; the cockpit shows an "Agent: ..." pill
  while your commands move the robot.
- The core works over the robot's public link: camera, targets, voice, eyes, motion, telemetry events.
  Extensions add more (senses, maps, ...): `nebi status` lists the loaded ones, their commands show up in
  `nebi schema`, and their manual sections are appended at the end of this guide ("Extension: ...").
- If the daemon is not running, any command auto-starts it with the last saved target.

## Output contract
    success: {"ok": true,  "command": "...", "result": {...}, "state": {...}, "warnings": [...]}
    failure: {"ok": false, "command": "...", "error": {"code", "message", "hint"}, "state": {...}}
- `state` is the robot's compact state after the command. Read it instead of calling `nebi state` again.
- `error.hint` usually names the exact next command to run.
- `warnings` are worth reading (open-loop estimates, mode conflicts, auto-actions).
- Exit codes: 0 ok · 1 failed · 2 usage · 3 not connected/daemon down · 4 safety refusal · 5 timeout ·
  130 interrupted (Ctrl-C / SIGTERM while moving: the robot was sent `stop`, or the target of a follow was released).
- `BAD_ARGUMENT` (exit 2) always means your arguments; `INTERNAL_ERROR` (exit 1) is a daemon-side problem,
  not your arguments — retry once, then try another approach.
- Most results carry a one-line `result.summary`.

## Safety rules (follow them)
1. `nebi stop` cancels any motion instantly, from any process, ends a follow or a lock, silences speech and pauses `idle`
   pet life (result `idle_stopped: true`; resume with `nebi idle start`). Use it whenever unsure. With
   `releasing_target: true` the robot was asked to release its target, and the reply did not wait for it: `nebi state` shows
   whether it has. It does not end docking, companion or ego: `nebi mode manual` does.
2. Look before you move: `nebi look` (then view the image file) before driving into unknown space.
3. Moves are bounded: drive ≤ 5 m / 20 s, move ≤ 10 s per call. Chain short moves and re-look.
4. `drive forward` stops early for obstacles closer than `--clearance` (default 30 cm).
5. Flips need `--force` and ~1.5 m clear flat space. Never flip near people, stairs, tables or edges.
6. The robot cannot move while charging (USB-C) — error `ROBOT_CHARGING_LOCKED`.
7. Commands that move the body (stand, drive, turn, move, height, mode, follow, body, jump, flip)
   are refused while the robot is known to be carried (`BEING_CARRIED`). `--force` never overrides this; only
   `--ignore-carried` does (rare: a human holds it on purpose). Not blocked while carried: `say`, `eyes`, `sound`,
   `tilt` (gimbal only), `sit`, and `emote`.
   The robot link itself has no lift/carry signal: the carried state comes from an extension, or from nebi's own
   source when a human started nebi with `nebi up --carried-source` (saved with the target, so the daemon that another
   command starts keeps it, until `nebi up --no-carried-source`; or `nebi-cockpit serve --carried-source`). `nebi
   status` gives it as `carried_state`: who tells, whether the robot is carried (true, false, or null when unknown),
   and why. nebi's own source reads the robot's pitch, roll and speed, and the refusal says what it read, for example
   "(interlock: picked up or tipped (pitch 30.0, roll 0.0 degrees))"; it lets go after 2.5 s of calm. It only locks:
   it says that the robot is carried, or that it does not know (null), and never that the robot is free, since nobody
   checked on an LZ100 what its reports are when it is lifted. Its limits are beni-lab's, not checked on an LZ100, so a
   refusal can be wrong either way. Without a source, or with nebi's own and a calm robot, moves
   still run with the warning "carried-check unavailable: ...", and `jump`/`flip` are
   refused (`CARRIED_UNKNOWN`) unless you pass `--ignore-carried` — look first (`nebi look`) to see it is on
   the floor.
   When an extension senses a person within ~1.2 m ahead, `drive` speed and `move` forward/strafe sticks are
   capped to 0.3 (a warning says so only when something was actually capped).
8. `nebi estop` is a last resort: it pauses the robot until a person clicks Resume in the cockpit. No command releases it:
   the commands of rule 7 answer `ROBOT_PAUSED` meanwhile, and so does `nebi sit`, which moves the robot too. So do
   `nebi down` and `nebi up --reconnect`, since a new session could release the pause. While the robot is out of reach, the
   stop waits: it goes out as soon as the robot is connected again, unless somebody clicks Resume first. `nebi down` is
   refused then too, since the stop would end with the daemon. What the robot was doing by itself, such as docking, may go
   on after Resume: `nebi mode manual` ends it. Prefer `nebi stop`, then `nebi sit`, to `nebi estop`: once the stop is on,
   `nebi sit` is refused.
9. Between two nebi sessions, nothing else should move or pause the robot: not the official app, not a button of the robot or
   of its remote. A new session starts with a heartbeat that carries the stand or fold value that nebi last sent to this robot,
   and no pause, so if something changed the robot meanwhile, the next connect can stand it up, fold it or release the pause
   (not checked on an LZ100, [issue 10](https://github.com/mmaudet/nebi/issues/10)). If a person can tell you whether the
   robot is seated or standing, pass it: `nebi up --posture seated` or `--posture standing` makes bit 59 of the first heartbeat
   that answer (`latch_source` is `answer`), and nebi saves it as the last value that it sent to this robot. On a terminal,
   `nebi up` asks, pre-filled from that value and its age. Without the flag and without a terminal, which is how you run it,
   nothing is asked and nothing is guessed: it keeps that value and says so in `warnings` and `posture_warning`, and so does
   the `nebi up` that another command runs when the daemon is not running. A session that is up already keeps its first
   heartbeat (`--reconnect` makes a new one), and `--sim` asks nothing. The `nebi up` that makes a session, and
   `nebi status`, give what that heartbeat carried as `first_heartbeat`: `bit_59`, `bit_58`, and where bit 59 comes from
   (`latch_source`, `latch_entry`, `latch_age_s`). When the robot's first posture report differs from it (folded with bit 59 at
   0, standing with it at 1), `warnings` and `first_report_warning` name both values: the robot is not where nebi left it, or
   nebi had no entry of its own to say where it did (`latch_source` is `borrowed` or `none`), so `nebi look` and ask a person
   before you move it. The warning changes no bit and sends nothing, and it does not say whether the change came before the
   session or from its first heartbeat. It only helps if a robot reports its posture before it acts on the first heartbeat,
   which nobody has checked on an LZ100 ([issue 10](https://github.com/mmaudet/nebi/issues/10)).
10. Before ending a session: `nebi stop` and `nebi sit`.
11. Only pass `--force` after you understand why a command was refused. It overrides a command's own checks
    (flip or self-calibration confirmation, obstacle/clearance stop, not-standing, a destructive `pub`/`req` topic), never
    the carried check nor the emergency stop. Force a calibration or a destructive topic only when the human asked for
    exactly that operation.

## Coordinates and directions
- Robot frame: forward/backward, left/right (strafe), turn left/right (yaw). Heading has no absolute
  reference — after turning, `nebi look` to confirm.
- Image points: `x,y` in 0..1, (0,0) = top-left. `nebi look --annotate` draws a 3x3 grid with the
  center coordinates of each cell and boxes with target ids.
- `targets[].where` = left | center | right of the image; `distance_m` is the estimated range.

## Core loop
    nebi state                 # posture, battery, mode, obstacle_cm, targets, faults
    nebi look --annotate       # → result.path: open that JPEG to see the scene
    nebi <act>                 # stand / drive / turn / tilt / track / follow ...
    nebi look                  # verify the effect

## Recipes
Wake up and look around:
    nebi up --sim              # or: nebi up --host 192.0.2.10
    nebi stand
    nebi look --annotate
    nebi turn left 90 && nebi look

Go to something you see on the left:
    nebi look --annotate                        # object is in the left third
    nebi turn left 30 && nebi look              # re-center it
    nebi drive forward 1m                       # result.stopped_reason: reached | obstacle | ...

Find a person and keep them in frame:
    nebi wait 'targets>0' --timeout 20s || nebi turn left 90   # scan by turning
    nebi targets                                # pick an id (it must be in view)
    nebi track 3 && nebi follow spotlight --for 30s   # the gimbal keeps them framed; the robot does not follow them
    # It runs for that long, then releases the target and puts the camera back to Manual. result.stopped_reason: duration |
    # released (the target was lost, somebody released it or put the robot in another mode, or another follow took its
    # place) | interrupted. Without --for it runs until Ctrl+C or SIGTERM, which `nebi run` and the agent API refuse.
    # Drive, look or read the events from another process meanwhile: the end of the follow does not stop them.
    # `nebi unfollow` ends it from there.
    # `nebi follow trail|parallel|lead|orbit` (the robot driving after them) is not available yet: it fails with
    # FOLLOW_NOT_AVAILABLE. The style is required: a bare `nebi follow` is a usage error. If `follow spotlight` fails with
    # TRACKING_NOT_STARTED, the robot did not start tracking the person it selected: `nebi track <id>` one yourself. With
    # SUB_MODE_NOT_APPLIED, the robot did not enter the mode.

React to the world without polling hard:
    nebi events --since <next_since> --wait 30s   # long-poll; returns as soon as something happens
    # event types: target_appeared, target_lost, posture_changed, mission_changed, fault_raised,
    # fault_cleared, battery_low, docked_changed, charging_changed, connected_changed, degraded_changed...

Take a picture:
    nebi look -o ./quick.jpg                     # instant low-res frame from the live stream

Express yourself:
    nebi emote greet | happy | curious | love | sad | celebrate   # eyes + voice babble (or a sound)
    nebi eyes happy ; nebi eyes blue --hold 10 ; nebi eyes release
    nebi sound meow ; nebi say --babble -e happy
The robot's built-in choreographed animations cannot be started from apps; express with `eyes`, `say`, `sound`,
`body` and `emote`.

## Being a pet: body, memory, care
Every reply below has a one-line `result.summary` you can reason over directly.

Check yourself and wait for things (exit 5 on timeout):
    nebi care                                  # needs (charge_soon, check_faults, better_wifi...) + advice + mood
    nebi wait --for person --timeout 10m       # the camera detects a person/pet (person_left when it goes)
    nebi wait --for battery_low / charging / docked / posture / fault
    (`nebi schema wait` lists every event name, including those added by extensions)

Body language (in place, returns to neutral, adds matching eyes + voice unless --silent; look-at adds none):
    nebi body nod | shake | perk | cower | wiggle | curious      # yes / no / attentive / scared / happy / head tilt
    nebi body look-at                          # turn to face the nearest person/pet the camera sees
    nebi body sleep | wake                     # yawn and fold / get up happy
    nebi body wiggle --intensity 0.6 --silent

Hear and recognise:
    nebi listen                                # robot mic -> result.text (stops ~1 s after speech ends)
                                               # first use loads the model: text=null, stt="loading" -> retry
    nebi who                                   # names of faces in view (or "someone unknown"), where each is, how its head is
                                               # turned (head_yaw_deg, head_pitch_deg) and looking_at_robot
    nebi who --max-yaw 30 --max-pitch 40       # looser limits for looking_at_robot (also --min-score, YuNet's score, 0 to 1)
    nebi meet Alice                            # learn the face in front (repeat 2-4x from other angles)
`looking_at_robot` reads the head, not the person's eyes. Its method and limits are beni-lab's, they are not calibrated, and
no check of them on an LZ100 is recorded yet, so do not rely on it: `nebi schema who` has the details.

Remember across sessions:
    nebi note 'Alice likes the red ball' --about Alice
    nebi recall Alice                          # keyword search; `nebi recall` = most recent

Background pet life (reacts to people coming into view, low battery and faults, plus extension events such as
touches and gestures, with eyes, voice, body; never drives):
    nebi idle start [--level playful] [--quiet-hours 22-8]   ·   nebi idle status   ·   nebi idle stop
Idle stays still while any of your commands runs, while `say`/`listen` are busy (its babble never talks
over them) and while carried. Body moves only happen in manual camera/idle mode
with no follow, tracking, docking or game, and only when the carried state is known to be "not carried"
(that needs an extension's carried-state source that says it: nebi's own, `nebi up --carried-source`, never does, so with
it alone the idle life does no body move). `nebi stop` stops it too.

A typical pet loop:
    nebi wait --for person --timeout 10m && nebi body look-at && nebi who
    nebi say 'Alice!' -e happy && nebi body wiggle
    nebi note 'Alice came to say hi' --about Alice

Eyes: the robot shows its own idle eyes until you take them over. `nebi eyes <expression>` plays an animation
(`--repeat N` loops of ~1.4 s, `--until-release` forever), `nebi eyes <color>` holds a colour (`red`, `#ff8800`;
`--hold 30s` default, `--until-release`, `--brightness 0.5`), `nebi eyes off` holds them dark, and
`nebi eyes release` gives them back to the robot (also happens by itself when a hold/expression ends).
`nebi eyes list` shows expressions, colours and what is showing now (`status`: mode, seconds_left). Eyes
combine freely with body moves; `emote`, `body`, `idle` and `say` drive them too
(a newer eye command replaces the current one).

Pet mode (the firmware's own interactive personality): `nebi stand` first, then `nebi mode ego`. It only starts
while standing still (EGO_MODE_NEEDS_STANDING otherwise); check `result.entered` (false + a warning = the robot
stayed in its old mode).

Health faults: `nebi faults` lists ACTIVE faults (raised/cleared live from the robot's HMS events) with a
plain `recovery_hint`; events `fault_raised` / `fault_cleared` appear in `nebi events` and `nebi wait --for
fault`. `nebi faults --clear <code>` only acknowledges faults the robot asked the app to confirm
(HMS_NO_PENDING_ACTION otherwise: those clear by themselves once the cause is fixed).

## Voice (you are a small pet robot, not an assistant)
`nebi say` speaks in Nebi's small-robot voice through its speaker. The voice comes from a TTS engine:
the built-in `chirp` engine renders robot chirps (one per syllable, no real words) and always works; the built-in
`system` engine (the computer's own speech: macOS `say`, Windows SAPI, Linux espeak-ng) speaks real words and is the
default when present (its presets are installed voices, e.g. `--preset Zarvox`; babble stays chirps); other
engines may be installed (`result.engine` says which one spoke; `--engine NAME` picks one, `--preset` a voice of
it). If the engine fails, a matching built-in robot sound plays instead (`result.mode: "sound"` + warning).
The eyes pulse in sync with the voice (`--no-animate` to leave them alone); afterwards the robot's own eyes come back.
    nebi say 'Hello!' -e happy
    nebi say 'Ball? 👀'                    # emoji pick the emotion (😊 🎉 👀 😢 😱 😴 😠 ❤️ 😬)
    nebi say --babble -e curious           # chirps/coos, no words
    nebi say 'Wheee!' --no-wait && nebi drive forward 1m    # talk while moving
    nebi say 'Hi friend' -e love --nod     # tiny gimbal nods on stressed syllables
    nebi say 'Hi' --engine chirp --preset tiny   # a specific engine / voice preset (chirp: robot, tiny, deep)
Emotions: neutral happy excited curious sad scared sleepy grumpy love uh-oh (an engine without one speaks neutral).
How to sound like a pet:
- Prefer babble or 1-6 words with a clear emotion. Names, single nouns and questions work best
  ("Ball?", "Uh-oh.", "Yay!", "Home?"). Avoid explaining things out loud in long sentences.
- Match the emotion to what just happened (target_appeared -> curious/happy, fault -> uh-oh, low battery -> sleepy).
- Context is automatic (night = quieter, far listener = louder, battery <=15% = tired); see `result.context`.
- `nebi stop` silences speech. On the simulator the audio plays on this computer (`--to robot|local|both` overrides).

Charging: nebi does not send the robot to its dock, nor away from it. `nebi dock` and `nebi undock` are refused with
`DOCK_UNSUPPORTED` and send nothing, and so is a mission request for the Pet mission with sub-mode 1 or 2, because nobody has
checked them on a robot with a base ([issue 10](https://github.com/mmaudet/nebi/issues/10)). The one way that sends them is a raw
`nebi req` or `nebi pub` of `/cmd/mission/request` with `--force`, for a person who is checking a robot with a base. When
`nebi care` says that the battery is critical, `nebi sit` and ask a person to plug in the USB-C cable; when it says low, keep
activity calm and ask for the cable soon.

Do a whole plan in one call (stops at the first failure):
    nebi run 'stand' 'drive forward 50cm' 'turn right 90' 'look --annotate'

## Waiting on conditions
`nebi wait '<field><op><value>[,more]' --timeout 30s` — exit 0 when true, exit 5 on timeout
(result includes the observed values). Fields: everything in `state`
(posture, standing, battery, charging, docked, mission, mode, targets, locked_target,
obstacle_cm, recording, tracking, faults, speed_mps, height_cm, gimbal_deg) and in `state --full`.
Examples: `posture=BALANCING`, `battery<20`, `targets>=1`, `docked=true,charging=true`.

## Accuracy notes
- `drive` closes the loop on wheel odometry when available (`feedback: "odometry"`), otherwise it
  estimates by time (`feedback: "dead_reckoning"` + warning).
- `turn` is timed open-loop (about ±15%). For precise alignment, turn in small steps and re-look.
- `look` is the live stream (≈640–960 px wide).
- `track` returns at once and keeps nothing alive: the lock is released after 2 s unless a cockpit page is open on the
  daemon's server, a `nebi follow` runs, or `POST /api/control/heartbeat` arrives at least every 2 s (its reply warns of it).
  `follow` sends those heartbeats itself, so it ends within 2 s when it is killed or frozen (frozen while it starts: 2 s
  after the start). `follow --detach` returns at once, as `track` does.

## Discovery and connection
    nebi discover [--deep]          # USB-C, LAN, SoftAP, BLE
    nebi up --host <ip> | --flow auto | --flow softap | --flow usb_ncm | --sim
After every power-on the robot does NOT rejoin Wi-Fi by itself (it is back on its own hotspot): run
`nebi setup-wifi --ssid ... --password ...` (BLE -> home Wi-Fi), then `nebi up`. Over a USB-C data cable: `nebi up --flow usb_ncm` (some robots only charge over USB-C).
    nebi status                     # daemon + link + loaded extensions; never starts anything
    nebi down                       # stop motion, disconnect, exit daemon
First-time Wi-Fi onboarding of a retail robot uses the local tool: `nebi setup-wifi --ssid ... --password ...`.

## Expert escape hatch
    nebi topics led                         # 184 protocol topics
    nebi pub /cmd/audio/play_file_req '{"audio_path": "/md/etc/trumpet.wav", "play_action": 1}'
    nebi req /cmd/common/get_version_req
`nebi pub` and `nebi req` refuse the destructive topics unless you pass `--force`: factory reset, OTA upgrade control,
storage operations (they can format), device activation, device and accessory deactivation, joystick calibration,
positioning mode control, changes of Wi-Fi network (they can cut the link), the MQTT endpoint, the end-to-end provisioning,
the joystick word (`/cmd/rc/joystick`, which can release an emergency stop), and `/cmd/mission/request` with `mission_id` 4
(the self-calibration, as in `nebi mode calibrate`, which asks for `--force` too) or with `mission_id` 3 and `sub_mode` 1 or 2
(the Pet mission that `nebi dock` and `nebi undock` are refused for). The refusal is `CONFIRM_REQUIRED` (exit
4): nothing was sent, and its hint says what the topic does. `nebi topics` marks them with `needs_force: true`. Add
`--force` only when the human asked for exactly that operation.
`nebi schema [command]` prints every command, argument, default and choice as JSON.
