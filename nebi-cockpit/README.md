# `nebi-cockpit` — Web Control & Live FPV Cockpit compatible with the Beni Robot

> [!WARNING]
> **Independent, unofficial project.** nebi is not affiliated with, endorsed by or supported by the manufacturer of
> the Beni robot. "Beni" and the model names LZ110 / LZ100 are used only to identify the compatible hardware.
>
> - Use it only with a robot **you own**. Using it may **void your warranty** or violate the manufacturer's terms.
> - It **physically moves the robot.** Supervise the robot and keep a clear space around it: the software can make it
>   fall over, jump, or drive into people, pets and things.
> - **Firmware update and factory reset** commands can brick the device or wipe its data.
> - Provided **AS IS, without warranty** of any kind (Apache-2.0, see the LICENSE and NOTICE files).

FastAPI control server + HTML5 cockpit compatible with the Beni robot (LZ110/LZ100), built on the `nebi` SDK (part
of the nebi monorepo). It owns the single robot link (the robot accepts one UCP client), decodes the H.265
FPV stream, bridges the two-way intercom and hosts extensions — including the `nebi` agent API when
`nebi-cli` is installed.

Depends on: `nebi-lib[sim]`. Never imports `nebi_cli` (enforced by `../tests/test_architecture.py`).

## Run

```bash
cd nebi
.venv/bin/nebi-cockpit serve --host 127.0.0.1 --port 8000          # no robot yet: connect from the menu
.venv/bin/nebi-cockpit serve --sim                                 # built-in simulator instead of a robot
.venv/bin/nebi-cockpit serve --sim --no-intercom-echo              # ... whose intercom does not give back what is said through it
.venv/bin/nebi-cockpit serve --disable-extension nebi-cli          # without the `nebi` agent API
.venv/bin/nebi-cockpit serve --no-extensions                       # without any extension
.venv/bin/nebi-cockpit serve --allow-maintenance                   # with firmware upload, format and media delete
.venv/bin/nebi-cockpit serve --carried-source                      # `nebi` refuses moves while it reads the robot as carried
```

`nebi-cockpit` with no command is `nebi-cockpit serve`; `python -m nebi_cockpit` works too, as does
`uvicorn nebi_cockpit.app:create_app --factory --timeout-graceful-shutdown 2` (without that limit, Ctrl+C waits for
whoever watches the MJPEG video). Defaults come from `PYNEBI_HOST` / `PYNEBI_PORT`.

Open **`http://127.0.0.1:8000`**:
- Drive with **dual virtual joysticks**, **WASD + Arrow keys**, or an **Xbox / PlayStation Gamepad**.
- Watch the live **Annex-B H.265 -> WebSocket Canvas / MJPEG** FPV stream with real-time attitude HUD and **AI person/pet bounding boxes** (click any box or point on the video to lock & track).
- Trigger **Stand, Fold, E-Stop, Jump, 4-way Flips, 180° Turn, Pet mode** (only starts while standing still; the cockpit reports whether the robot entered it), **Video Recording**, **46 Camera Profiles**, **5 Interactive Games**, **Media Gallery**, **UWB remote vibration**, **HMS health faults** (live raise/clear from `/status/hms/event_broadcast`, recovery hints, event log), **Wi-Fi scan/connect**, and **OTA uploads** (with `--allow-maintenance`).
- **Off until a robot checks them** (hover a control for its reason): **Auto dock**, **Undock**, the **Soft** and **Sport** speed gears and the **Roll tilt** switch. Mondo's reference reads what they send differently from nebi, and nobody has checked them on an LZ100 ([issue 10](https://github.com/mmaudet/nebi/issues/10) records the checks on a robot, [issue 122](https://github.com/mmaudet/nebi/issues/122) is the refusal). **Standard** is the one gear that the page sends. The HTTP API sends nothing for them either: `POST /api/motion/dock` and `/undock` answer `501` with the code `DOCK_UNSUPPORTED`, and so does `POST /api/motion/mission` for the Pet mission (`mission_id` 3) with `sub_mode` 1 or 2, which is what the dock and the undock would send (`sub_mode` 0 still goes out), and `POST /api/motion/speed_gear` answers `501` with `SPEED_GEAR_UNSUPPORTED` for 1 (soft) and 3 (sport). The System tab's mission form goes through the same route, so it shows that refusal too. The `roll_mode` field of `/ws/control` stays, and the page sends it as false.
- **E-STOP pauses the robot until you click Resume**: the button, or **Esc** twice, pauses it, and pressing again changes nothing. While the robot is paused, or has not confirmed the stop, every page shows a red banner with the **Resume** button. **While the stop holds, nothing that moves the robot goes through**: Stand up, Fold, the jumps and flips, the 180° turn, a switch to any mission or sub-mode other than Camera Manual (the pet mode, Spotlight) and a game are refused, with a message on the page that names Resume and, on the HTTP API, a `409` with the code `ROBOT_PAUSED`. The sticks, the height and the game input that a page sends on `/ws/control` are dropped without an answer, and the socket goes on; its half-turn is answered with `ok: false` and the same error. Resume starts nothing by itself, because nothing was sent. Over HTTP, `POST /api/motion/estop` and `POST /api/motion/resume` answer with what the robot reports (`is_paused`), and `GET /api/status` has it in `telemetry.is_paused`, with `estop_unconfirmed` for a stop that the robot has not confirmed, and `estop_waiting` for one that waits for a robot. **A stop pressed while the robot is out of reach waits for it**: the banner says so, also while another robot is connected, the cockpit goes on trying to reconnect, however long that takes, and the stop goes out as soon as the same robot is connected again, unless Resume takes it back first. It is lost when the cockpit itself ends. The `nebi` command can stop the robot (`nebi estop`) but not release it.
- **Jump and the four flips ask twice**: the first click (or the first press of the gamepad's **A**, which jumps) arms the control for 2 seconds, and the second one sends it. The HTTP API asks as well: `POST /api/motion/jump` and `POST /api/motion/flip` answer `400` with the code `CONFIRM_REQUIRED` unless the JSON body has `"confirm": true`, whether or not a robot is connected. The `nebi` command is not affected and keeps its own rules (`nebi flip` needs `--force`).
- Click the **connection chip** (e.g. `DISCONNECTED`) in the top bar to open **Connect to Nebi**, a plain-language menu
  (default: the flow used last from this browser, else Home Wi-Fi). Every way that reaches a robot also asks **whether Nebi
  is seated or standing right now**, because the first heartbeat carries the answer (see *Safety invariants* below). It is
  pre-selected from what nebi last sent to that address, with its age, and you change it when Nebi is not there:
  - **Home Wi-Fi** (default): Nebi is already on your Wi-Fi. Enter its IP address, or leave it blank to search your network.
  - **Wake up over Bluetooth and connect to Home Wi-Fi**: use this after every power-on, because Nebi does not rejoin your Wi-Fi by itself. Keep
    Nebi near the computer and enter your Wi-Fi name and password (the first time, hold Nebi's button for 3–5 seconds
    to approve pairing). The computer briefly joins Nebi's hotspot, hands over your Wi-Fi details, returns to your
    Wi-Fi and connects.
  - **Nebi's hotspot**: this computer is already joined to Nebi's own Wi-Fi hotspot (no internet while on it).
  - **Hotspot via Bluetooth**: pairs over Bluetooth to read the hotspot name and password, and can move this computer
    onto the hotspot for you.
  - **Simulator**: a built-in virtual robot for trying the cockpit without hardware.
  - Under *Advanced*: network interface, ports, auto-reconnect and *Try everything automatically* (home Wi-Fi, then
    the hotspot, then Bluetooth).
  - **USB-C cable**: Nebi plugged into this computer with a USB-C data cable shows up as a network adapter
    (192.168.123.1). Some robots or firmware versions only charge over USB-C; then use Wi-Fi.

**Intercom in the browser:** Sound tab → *Intercom* → *Start intercom*, then hold *Hold to talk* (or the `T` key), or
switch to *Open mic* for hands-free full duplex. The microphone requires `http://127.0.0.1`/`localhost` or HTTPS;
elsewhere the card is listen-only.

**Intercom test from the terminal:** with the cockpit running and connected, `nebi tools say "Hello from the intercom"`
(nebi-cli) speaks the text through Nebi's speaker (the default `nebi.tts` engine — the OS's own speech via the built-in `system` engine — → the same `/ws/intercom`
path the browser uses). `--voice NAME` picks an OS voice, `--engine` another engine, `--wav file.wav` plays an audio
file (decoded with PyAV, no ffmpeg needed), `--gain 2` boosts it.

**Other machines** need a token, however the app was started: a request that does not come from this machine gets a 403
unless it presents one (header `X-Pynebi-Token`, `?token=` or cookie). `--host 0.0.0.0` (any non-loopback address)
generates it and prints it at start. `PYNEBI_TOKEN` chooses it, and gives one to `uvicorn nebi_cockpit.app:create_app
--factory` or any other way of serving the app (with no token, only this machine is served). Loopback peers never need
it, except behind a reverse proxy on this machine: a request carrying `X-Forwarded-For`, `X-Real-IP` or `Forwarded`
counts as coming from another machine. The server's log masks the value of `?token=`. Host/Origin checks always apply.

**Firmware upload, storage format and media delete** are off by default: a wrong firmware can brick the robot, and what is
erased cannot be brought back. `nebi-cockpit serve --allow-maintenance` enables them, and the page then asks to type
`UPGRADE`, `FORMAT` or `DELETE` before each. Without the option the page does not offer them, and `POST
/api/system/ota/upload`, `POST /api/media/format` and `DELETE /api/media/files/{file_id}` answer 403
(`MAINTENANCE_DISABLED`). An upload over 2 GiB gets 413 (`OTA_TOO_LARGE`). The `nebi` command does not look at this
option: `nebi media rm` names the one file to delete, and `nebi req` asks for `--force` before a raw storage or upgrade
request.

## API

Scripts can call the same routes and WebSockets as the page: [docs/cockpit-api.md](../docs/cockpit-api.md) describes them
all, with their bodies, defaults and errors. `scripts/cockpit_api_doc.py` writes that page from the docstrings and the
schemas.

## Layout

```
src/nebi_cockpit/app.py                create_app(): manager, routers, security middleware, static, extensions
                 connection_manager.py NebiServerManager: the single robot link, simulator, video hub, link stages
                 follow_watchdog.py    FollowWatchdog: releases a lock, Spotlight or follow that nobody controls any more
                 routes_*.py           REST (connection, motion, camera, media, system); deps.py, schemas.py, errors.py
                 ws_routes.py          /ws/control (dead-man joystick), /ws/video, /ws/intercom
                 intercom_ws.py        browser PCM <-> robot Opus bridge;  video.py  H.265 -> JPEG worker
                 security.py           Host (DNS rebinding) / Origin (CSWSH, CSRF) / token checks
                 extensions.py         ServerExtensionContext (the cockpit's extension host)
                 cli.py                `nebi-cockpit serve`
                 static/               the cockpit page (ES modules under static/js, intercom worklets, agent.js pill)
docs/web-architecture.md               end-to-end architecture
```

**Safety invariants (keep them).** Dead-man layers 1–2 of the joystick path live here: the page keeps re-sending a
held stick at least every 80 ms, and `/ws/control` applies neutral even while the link is down (layers 3–5 are in
nebi: `MotionController` axis expiry, UCP heartbeat hold word, hold word + bit-59 latch per session). The page holds its 180°
turn over the same socket, as it holds a stick, so a page that is closed, hidden or frozen ends it. The server releases an
emergency stop for the Resume button only, never for a second press, when the link comes back, or in the follow watchdog below.
Disconnecting from the robot, or connecting anew, may release the pause too, because a new client starts with the stop's bit at
0. So `NebiServerManager` keeps the stop, by the robot's serial number, and sends it again in the first session with the same
robot.

Between two nebi sessions, nothing else should move or pause the robot: not the official app, not a button of the robot or of
its remote. The first heartbeat of a session carries bit 59 (stand or fold) and bit 58 (the pause, at 0) before the robot has
reported anything, so if something else changed the robot meanwhile, the next connect can stand it up, fold it or release the
pause. The simulator does all three, and it is not checked on an LZ100
([#10](https://github.com/mmaudet/nebi/issues/10), `docs/protocol/joystick-word.md`).

So **a connection asks whether the robot is seated or standing**, and the answer is bit 59 of that heartbeat (seated is 1,
standing is 0). The Connect dialog of the page asks at every connect, for each way that reaches a robot: Home Wi-Fi, the
hotspot, the hotspot via Bluetooth, the USB-C cable and *Try everything automatically*. The answer starts from what nebi last
sent to the target (the latch entry of that address), with the entry's age and where it comes from beside it, and the person
changes it. When there is no entry to start from, nothing is pre-selected and the person has to say. The built-in simulator is
no robot and is not asked, and neither is *Wake up over Bluetooth and connect to Home Wi-Fi*, which goes through another route
(`POST /api/ble/provision_home_wifi`) that takes no answer yet. The page posts the answer as `posture` (`seated` or `standing`)
in `POST /api/connection`, which `POST /api/connection/retry` repeats, answer included, and `GET /api/connection/latch` gives
what the dialog pre-selects for an address. The answer is saved as the latch entry of the robot, so that a reconnect in the
same process starts from it. A request that carries no `posture`, such as a script, keeps the old rule, and says so: bit 59 is
the value that nebi last sent to this robot (from the latch file; or another robot's entry that it borrows, or 0 when there is
none), and the answer has `warnings` with a text that names the value and where it came from, which the log has as well.

The answer of `POST /api/connection`, `/api/status` (`connection.first_heartbeat`) and the log of the server say what that
heartbeat carried: bit 59 and bit 58 as sent, where bit 59 comes from (the answer of the person who connected, the entry of this
robot in the latch file and its age, another robot's entry that nebi borrowed, or none, so 0), and `kept_stop` when the server
keeps a stop for a robot out of reach and sends it once the session is up (`waiting`, then `sent`, and null after Resume; the
line in the log says it too). A wrong answer is not refused. When the first posture report of the session differs from it
(FOLDED with bit 59 at 0, or BALANCING with it at 1), `connection.first_report_warning` and the log say so, once, and name both
values, and whether bit 59 was the answer of the person who connected, a value that nebi sent to this robot or a guess. The
warning changes no bit and sends nothing, and it only helps if a robot reports its posture before it acts on the first
heartbeat, which nobody has checked on an LZ100 ([#10](https://github.com/mmaudet/nebi/issues/10)): the simulator obeys the
heartbeat first. That the robot follows its first heartbeat as the simulator does, and what it does with a wrong answer, are not
checked either.

**Follow watchdog.** A lock, Spotlight or follow requested through this server (a page, the REST API, the embedded
`nebi` agent API, a raw `pub`) lasts only while a control client is alive: a `/ws/control` page that answered within 2 s,
or a script that called `POST /api/control/heartbeat` within 2 s. A page answers the status messages the server pushes
with `{"type": "heartbeat"}`, about twice a second, from its message handler (not from a timer: browsers slow the
timers of a hidden tab). After 2 s without a live client the server centres the sticks, asks for Manual and releases the
target, again every second until the telemetry shows no target, no Spotlight and no Follow (a robot that sends no tracking
status for 5 s is judged on its mode alone). A robot that is in another mode by then (companion, ego, on its way to the
dock) stays there: only its target is released. `nebi stop`, `nebi unfollow` and the end of a `nebi follow` ask the robot
themselves, and no client keeps the follow alive after them: without the robot's confirmation, the server asks again 2 s
later. The server does nothing else (no sit,
no emergency stop), keeps its intent while the robot link is down and acts when the link is back, and logs why. Stopping
the cockpit or disconnecting does the same first, in 2 s at most; a failure to release never prevents either, and after a
disconnect the next connection to the same robot gets the release that the robot did not acknowledge. A follow that this
server did not request (the robot's remote, the phone app) is left alone. `/api/status` and the pushed status carry
`control`: `armed` (something is watched or being released), `clients` (the pages that answered within 2 s) and `last_stop`
(`reason` and `at` of the last release that went through, which a returning page shows once). It lives in
`NebiServerManager`, so the `nebi up` daemon has it too: `nebi track` returns at once, and its reply says that the lock lasts
only while a page is open or heartbeats arrive. `nebi follow` sends them until it ends.

## Extensions (server side)

Extensions are discovered by nebi's loader (entry-point group `nebi.extensions`, see the
nebi README, section *Extensions*). `create_app` calls each one's `setup_server(ctx)` with a
`nebi_cockpit.extensions.ServerExtensionContext`:

- `include_router(router, **kw)`, `mount_static(path, directory)`, `add_ui_module(url, styles=...)`,
  `add_allowed_origins(*origins)`;
- `add_lifespan(factory)`: `factory(app)` → async context manager, entered after the robot link starts and exited
  before it stops (a failing one is reported, not fatal);
- `ctx.app`, `ctx.manager` (the `NebiServerManager`), `ctx.port` (the served port when known).

UI modules use `window.NebiUI.registerTab(...)` / `registerView(...)` (see `docs/web-architecture.md` and
`static/js/extensions.js`). `GET /api/extensions` lists the loaded extensions, their errors, commands and UI modules.

**The `nebi` agent API is such an extension:** nebi-cli declares the entry point `nebi-cli`, whose `setup_server`
mounts `/agent/call`, `/agent/ping` and `/agent/activity` and runs the agent runtime for the app's lifetime, so the
`nebi` CLI drives through this cockpit's robot link. The cockpit's "agent driving" pill (`static/agent.js`) stays
hidden when those routes are absent.

## Development

```bash
cd nebi/nebi-cockpit && "$PWD/../.venv/bin/python" -m pytest -q
```

The page itself is tested apart, in Chromium against the simulator (`tests_ui/`, Playwright, optional extra `ui-test`):
`nebi/scripts/check-ui.sh`, see *Testing the cockpit page* in the monorepo's CONTRIBUTING.

Lint/types: see the monorepo's root README.
