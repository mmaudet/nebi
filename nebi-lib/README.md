# `nebi` — Async Python SDK & Simulator compatible with the Beni Robot

> [!WARNING]
> **Independent, unofficial project.** nebi is not affiliated with, endorsed by or supported by the manufacturer of
> the Beni robot. "Beni" and the model names LZ110 / LZ100 are used only to identify the compatible hardware.
>
> - Use it only with a robot **you own**. Using it may **void your warranty** or violate the manufacturer's terms.
> - It **physically moves the robot.** Supervise the robot and keep a clear space around it: the software can make it
>   fall over, jump, or drive into people, pets and things.
> - **Firmware update and factory reset** commands can brick the device or wipe its data.
> - Provided **AS IS, without warranty** of any kind (Apache-2.0, see the LICENSE and NOTICE files).

`nebi` is a complete, protocol-verified `asyncio` Python SDK and real-time H.265 robot simulator compatible with the **Beni** (`lz110` / `lz100`) two-legged wheeled self-balancing robot. It is a pure library: the web cockpit lives in the `nebi-cockpit` package, the `nebi` command line in `nebi-cli` (all three are part of the nebi monorepo; relative paths below refer to it).

It speaks the robot's local protocols (UDP control/video/audio link, encrypted pub/sub bus, local HTTP services),
ships a simulator so everything runs without hardware, and is tested against a physical `LZ110`.

---

## Documentation

- `nebi-cockpit/docs/web-architecture.md` (in the monorepo) — `AsyncNebiClient`, `MockNebiRobot`, `VideoStreamHub`, and web cockpit architecture
- API reference: the docstrings (`help(nebi.AsyncNebiClient)`); agent manual: `nebi guide`

---

## Quick Start

### 0. Pair a Retail Nebi over Bluetooth LE & Switch It to Your Home Wi-Fi

Retail `LZ110` / `LZ100` robots use an encrypted **`MD-TS`** X25519 + AES-256-GCM transport across both BLE (`0x55`/`0x56`) and Zenoh-over-UCP (`app/security/session` ↔ `device/security/session`), and the official mobile app does not expose a UI button to switch Nebi onto your Home Wi-Fi router.

> **Every power-on:** Nebi does not rejoin the home Wi-Fi by itself — it is back on its own hotspot. Run the BLE → Wi-Fi
> provisioning below after each boot (`nebi setup-wifi` with no arguments uses `~/.config/pynebi/wifi.json`
> `{"ssid": …, "password": …}` when present), then reconnect the cockpit (Connection dialog or `POST /api/connection/retry`).

Close/disconnect the official app on your phone (so the robot resumes BLE `0000FFF0` advertising), then run (the command
line tools are in `nebi-cli`; in Python: `AsyncNebiClient.pair_ble_and_provision_home_wifi(...)`):

```bash
cd nebi
# Pairs nebi's persistent X25519 identity (~/.config/pynebi/identity.json) over BLE
# (hold Nebi's physical button for 3-5 seconds when prompted on first pairing),
# provisions Nebi onto your Home Wi-Fi, restores your Mac/PC Wi-Fi, and discovers Nebi's new LAN IP:
.venv/bin/nebi setup-wifi --ssid "YourHomeWiFi" --password "YourWiFiPassword"
```

Or just pair BLE and see the name of Nebi's SoftAP and the X25519 public key, without changing Wi-Fi (`--show-secrets`
prints the SoftAP password too):

```bash
.venv/bin/nebi pair-ble
.venv/bin/nebi tools discover --deep-lan
```

### 1. Use `AsyncNebiClient` in Python

```python
import asyncio
from nebi import AsyncNebiClient, CameraSubMode, StuntDirection

async def main() -> None:
    # Connect to physical Nebi on SoftAP (or pass **sim.client_kwargs() for simulator)
    async with AsyncNebiClient("192.168.7.1") as robot:
        # Subscribe to live Annex-B H.265 video frames
        robot.add_video_listener(
            lambda au, is_kf, ts_us: print(f"H.265 AU: {len(au)}B keyframe={is_kf}")
        )

        # See every message this client publishes on the Zenoh bus, right after it is sent (it survives reconnects)
        robot.add_publish_listener(lambda topic, msg: print(f"sent {topic}"))

        # Ping & inspect telemetry
        print(await robot.system.ping())
        await robot.motion.stand()

        # Drive forward at 50% speed while panning gimbal up
        robot.motion.set_axes(ly=0.5, ry=0.2)
        await asyncio.sleep(1.5)
        robot.motion.set_axes(ly=0.0, ry=0.0)

        # Stunts (joystick-word triggers)
        await robot.motion.jump(height=0.8)
        await robot.motion.flip(StuntDirection.BACK_FLIP)

        # Camera & AI Vision Follow
        await robot.camera.set_zoom(1.5)  # firmware range 1.0-2.0x
        await robot.camera.start_recording()  # nebi sends no still-photo request (Mondo's reference lists it as reserved): record clips
        await robot.camera.stop_recording()  # action=2, confirmed via camera status
        await robot.tracking.lock_point(0.5, 0.5)
        # The robot starts tracking within 0.5 s of a selection by position (https://github.com/mmaudet/nebi/issues/10):
        # wait for robot.telemetry.tracking_active before asking for Spotlight.
        # Spotlight: the gimbal keeps the target framed, the joystick still drives. Raises if the robot does not enter it.
        # Follow, which drives the robot, is not offered yet; so are the old CameraSubMode.FOLLOW_* names.
        # Any camera sub-mode other than Manual (0), Spotlight (1) and ego (6) raises UNKNOWN_SUB_MODE before it is sent.
        await robot.tracking.set_follow_mode(CameraSubMode.SPOTLIGHT)
        await robot.motion.start_manual_camera_mode()  # leave Spotlight

        # Browse captured media via HTTP :8084
        album = await robot.media.list_files(limit=10)
        print("Media files:", [f["filename"] for f in album["files"]])

        # Two-way intercom: s16le 48 kHz mono PCM in both directions (Opus handled for you)
        robot.intercom.add_pcm_listener(lambda pcm: print(f"Nebi mic: {len(pcm)} bytes"))
        await robot.intercom.start()          # robot mic on (/cmd/audio/op_req 0 = START_RECORD)
        robot.intercom.send_pcm(my_pcm_chunk)  # → Nebi's speaker via /data/audio/playback_data
        await robot.intercom.stop()

asyncio.run(main())
```

`async with` closes the link at the end. A program that calls `connect()` itself should call `await robot.close()` in a
`finally`. If it does not, it still exits once its own threads have ended.

---

## Architecture

Dependencies only point downwards; simulator code is never imported by production modules.

```
types, exceptions, catalog         enums, JoystickState wire layout (single source), telemetry dataclasses, errors
transport/  md_ts/  ble  network/  UCP codec + ARQ (ucp_codec, ucp), Zenoh tunnel/bus/RPC/security (zenoh_*),
                                   MD-TS crypto + identity, BLE pairing, discovery / interfaces / OS Wi-Fi, bit-59 latch
domains/                           one controller per robot area (motion, camera, audio, led, wifi, system, tracking,
                                   games, media), all `DomainController`s that survive reconnects via rebind()
client  flows  onboarding          AsyncNebiClient facade (session lifecycle, reconnect, listeners), connection
telemetry                          strategies (@register_flow), BLE onboarding, topic decoders (@topic_decoder)
tts  intercom                      pluggable TTS engines (`nebi say`), full-duplex Opus intercom
first_heartbeat                    the facts of a session's first heartbeat (bits 59 and 58, where they come from), the
                                   warning for a first posture report that differs, and `shown_on_stderr` for commands
extension_loader  extensions       generic extension discovery (entry points / PYNEBI_EXTENSIONS) and loading; the
                                   hosts of the hooks are nebi-cli (agent) and nebi-cockpit (server/UI)
sim/                               MockNebiRobot and robot-side peers (UcpServer, MD-TS authority, mock BLE, topics,
                                   physics, rendering, HTTP media); `nebi.simulator` re-exports it. Extra `nebi-lib[sim]`
                                   (its mock HTTP daemons use FastAPI/uvicorn; nothing else in nebi does)
```

nebi never imports `nebi_cockpit` or `nebi_cli` (enforced by `../tests/test_architecture.py`).

**Extension points.**
- New connection flow: `@register_flow(ConnectionFlow.X)` in `flows.py`.
- New telemetry topic: `@topic_decoder("/status/...")` in `telemetry.py`.
- New robot area: a `DomainController` subclass wired in `AsyncNebiClient`.
- New `nebi` command: see the nebi-cli README.
- Anything outside the core (other sensors, maps, cockpit tabs): a separate package using the extension API below.

**Safety invariants (keep them).** The joystick path has five independent dead-man layers (1–2 live in
nebi-cockpit, 3–5 here):
1. The cockpit keeps re-sending a held stick at least every 80 ms.
2. `/ws/control` applies neutral even while the link is down.
3. `MotionController` expires stick axes after 0.5 s.
4. The UCP heartbeat falls back to a hold word after 0.25 s: sticks neutral, triggers cleared, latch kept.
5. Every session starts from the hold word plus the persisted bit-59 latch.

A session says what its first heartbeat carries, and changes nothing by it: `client.first_heartbeat` has bit 59 and bit 58 as
sent and where bit 59 comes from (the entry of this robot in the latch file and its age, another robot's entry that was
borrowed, or none), and the logger `nebi.first_heartbeat` logs it at INFO as one line. A program that keeps an emergency stop for
a robot out of reach and sends it once the session is up tells its client (`note_kept_stop()`, or `kept_stop=` of
`connect_flow()` before the connection), so that the same line says that a stop is kept, and `first_heartbeat` then says that it
went out. `client.first_report_warning` holds the warning that the client makes, once per session, when the first posture report
says FOLDED with bit 59 at 0, or BALANCING with it at 1: it names both values, says what the difference can mean for where bit 59
came from (a value that nebi sent to this robot can be out of date, and an entry of another robot, or none, was a guess) and sets
no bit. It only helps if a robot reports its posture before it acts on the first heartbeat, which nobody has checked on an LZ100
([#10](https://github.com/mmaudet/nebi/issues/10)): the simulator obeys the first heartbeat before its first report. The library
sets up no logging, so a program that wants the lines sets the level of that logger, or runs inside
`nebi.first_heartbeat.shown_on_stderr`.

A program that can ask a person whether the robot is seated or standing tells its client the answer before the connection
(`note_posture_answer()`, or `posture=` of `connect_flow()`): bit 59 of the first heartbeat, and the start of the joystick
state, are then the answer (`PostureAnswer.SEATED` is 1, fold, and `STANDING` is 0, stand) and not the latch, `first_heartbeat`
says `LatchSource.ANSWER`, and the answer is saved as the entry of the robot when the robot has a key, so that a reconnect of the
same client starts from it. Nothing infers an answer, and a wrong one is not refused: the warning of the first posture report
says so when it differs. A program that asked nobody leaves bit 59 to the latch, as before, and can say so with
`nebi.first_heartbeat.warn_unanswered()`. `posture_default(host)` gives what a question can pre-select, the latch entry of the
address with its age and where it comes from, and `nebi.types.usual_host(flow)` the address that a flow usually connects to.
What an LZ100 does with the first heartbeat is not checked ([#10](https://github.com/mmaudet/nebi/issues/10)).

A timed turn (`turn()`, and `turn_around()` for 180°) sets the yaw stick again every 40 ms, for its own duration only. It ends
at once, with the sticks centred, on an emergency stop, on `neutral()`, when somebody else pushes a stick, when the link is
lost and when its task is cancelled, and it never resumes. The result's `stopped_reason` says which. A turn asked while an
emergency stop holds is refused (see bit 58 below).

Bit 59 (stand/fold) is a latched switch. Every frame must carry its current value, and `stand()` needs a fresh posture
report.

Bit 58 is the emergency stop, which pauses the robot: an LZ100 reported the pause within 0.2 s and, standing, went on
balancing ([what was checked](https://github.com/mmaudet/nebi/issues/10)). `emergency_stop()` changes the bit once and never
releases the pause, however often it is called: only `resume()` does. Both say in `is_paused` what the robot reports, and so
does `telemetry.is_paused` (`None`: nothing yet). A client keeps the bit across its reconnections, so that the first frames of
a session do not release a pause. A stop outlives the link: asked while the robot is out of reach, it goes out in the next
session of the same client, and a robot that comes back without the pause is stopped again. As long as a stop waits, the client
goes on trying to reconnect after its `max_reconnect_attempts`, unless `auto_reconnect` is off. A release never goes out later
by itself. A new client starts with the bit at 0, and knows nothing of an earlier stop.

While a stop holds (`motion.may_be_paused`: a stop asked here that has not ended, even one that waits for a robot out of
reach, or a pause that the robot reports, whoever set it), every request that moves the robot is refused with
`NebiRobotPausedError` (a `NebiError`, code `ROBOT_PAUSED`, exported by `nebi`), whose hint names Resume, and nothing is
sent, so `resume()` starts nothing by itself: `stand()`, `sit()`, `jump()`, `flip()`, `turn()` and `turn_around()`,
`set_axes()` with a stick that is not centred or another height (a value that is not a number is neither),
`set_mission()` for any mission or sub-mode other than Camera Manual, `start_ego_mode()` and `set_real_rl_control()`,
`tracking.set_follow_mode()`, `games.start_game()`, `resume_game()`, `restart_game()` and `send_player_input()`, and
`camera.play_trajectory_replay()`. What ends a movement goes through: `emergency_stop()`, `resume()`, `neutral()`,
`set_axes()` with the sticks centred, `set_mission(CAMERA, MANUAL)` and `set_follow_mode(MANUAL)`. So do the requests that
move nothing by themselves: the speed gear and the flags of `set_axes()` (they change how a centred stick is read),
selecting and releasing a target, pausing and ending a game or a replay, and the settings of the LEDs, the sound and the
camera. A client that sends sticks many times a second (a page, a gamepad) gets one refusal per call, and should catch
that error, or stop until Resume. Standing up is the only request known to move a paused robot ([what
happened](https://github.com/mmaudet/nebi/issues/93), and [its
record](https://github.com/mmaudet/nebi/issues/10#issuecomment-7937426329)); the refusal of the others is a precaution, and
what stays allowed is an assumption too. The simulator stands a paused robot up and ends its pause, as that robot did.

A new request that moves the robot must call `_refuse_while_paused` (in `nebi/domains/_base.py`) itself, right before it
sends anything, and again after every wait that comes before the send: a stop can be asked meanwhile. `stand()` and
`sit()` look again once they hold the lock of the stand bit, and `games.start_game()` once the robot has answered its
mission request.

## Development

Part of the nebi monorepo: one venv at `nebi/.venv`, see the monorepo's root README.

```bash
cd nebi/nebi && "$PWD/../.venv/bin/python" -m pytest -q   # unit + simulator integration tests
```

`tests/robot` holds probes that run against a real robot (marked `robot`). They are skipped unless `NEBI_ROBOT_HOST` is set
to the robot's LAN address, so CI and `scripts/check.sh` never reach a robot. Run them by hand, with the robot's owner in the
room: `NEBI_ROBOT_HOST=<address> python -m pytest tests/robot -m robot -rs`.

`import nebi` is lazy: names are resolved on first use, so the `nebi` CLI starts without loading BLE, Zenoh or PyAV.

## Media gallery access

The robot's media server (HTTPS `:8084`, photos/videos on the internal storage) only answers requests carrying a
static bearer token that is the same on every retail robot. **nebi does not ship that token.** Provide it yourself:

```bash
mkdir -p ~/.config/pynebi
printf '%s\n' '<token>' > ~/.config/pynebi/media_token
chmod 600 ~/.config/pynebi/media_token
# or, per process: export PYNEBI_MEDIA_TOKEN='<token>'
```

Lookup order: `MediaHttpClient(token=...)` > `$PYNEBI_MEDIA_TOKEN` > `~/.config/pynebi/media_token`. Without one, media
calls fail with `MEDIA_TOKEN_MISSING`; a wrong one gives `MEDIA_AUTH_REQUIRED`, whose `details.token.matches_retail_firmware`
says whether your token matches the SHA-256 digest the firmware checks (`nebi.http.media_support.token_matches_firmware`).
The bundled simulator accepts the public `SIM_MEDIA_TOKEN`, so tests and `--sim` need no setup.

The token never leaves this machine outside TLS. Every session opens with an HTTPS request and stays on HTTPS once the
port has answered. The robot's certificate is self-signed (noted on firmware V26.10.28.x), so it is not verified. The
simulator serves plain HTTP, so only on this machine (`127.0.0.1`, `::1`, `localhost`) does a port that fails the TLS
handshake get plain HTTP instead, and the client then stays on it. Any other host is never sent plain HTTP: a port there
that does not speak TLS, like a simulator on another machine, gives `MEDIA_UNREACHABLE`. A port that does not answer
(refused, reset, closed, timeout) never switches to plain HTTP.

## Text-to-speech

`nebi say` (nebi-cli; and the babble of `emote` / `body` / `idle`) renders speech with a pluggable engine (`nebi.tts`).
Two engines are built in:

- `chirp` (numpy only) makes emotion-shaped robot chirps — babble, or one chirp per syllable of the text — so speech
  always works (priority 0).
- `system` (`nebi.tts_system`, no extra dependencies) speaks real words with the OS's own speech: macOS `say`,
  Windows System.Speech (SAPI, via PowerShell), Linux `espeak-ng` / `espeak` / `pico2wave`. It is registered only when
  such a backend exists (priority 5: above `chirp`, below extension engines; `PYNEBI_TTS_SYSTEM=0` disables it).
  Presets: `default` (the OS default voice), then the installed voices of the current locale's language; any other
  installed voice is accepted by name (`--preset Zarvox`, `--preset en-us+m3`). Emotions (same names as `chirp`)
  change speaking rate and pitch; babble is delegated to `chirp`. Text goes to the backend on stdin / in an env var,
  output is a 16-bit WAV read with the stdlib (no ffmpeg); subprocesses have timeouts.

Selection: `nebi say --engine NAME`, else `PYNEBI_TTS_ENGINE`, else the registered engine with the highest `priority`
(default 10). `nebi.tts.read_audio_file(path)` decodes any audio file (PyAV) to `SpeechAudio`. Emoji in the text pick the emotion;
night/far-listener/low-battery context, speech priority over idle babble and `nebi stop` work for every engine.
If an engine raises, a built-in robot sound effect plays instead.

An engine implements `TtsEngine`: `name`, `emotions`, `presets` (first = default), optional `priority`, and
`synthesize(text, *, emotion, babble, preset) -> SpeechAudio` (mono float32/int16 PCM + sample rate, `text`,
`emotion`, `mode`, and `beats` = (time_s, strength) per syllable/word, used for gimbal nods; the eye-pulse
envelope is computed from the audio). `synthesize` runs in a worker thread. Adapter around any TTS library:

```python
import numpy as np

from nebi.tts import EMOTIONS, SpeechAudio, TtsError, register_engine


class MyTts:
    name = "mytts"
    emotions = EMOTIONS          # or the subset your library can express
    presets = ("default",)
    priority = 20                # preferred over the built-in chirp engine

    def __init__(self) -> None:
        import some_tts_library  # hypothetical: load the model once
        self.model = some_tts_library.load()

    def synthesize(self, text, *, emotion, babble, preset):
        if babble or not text:
            raise TtsError("no babble in this engine")      # -> the caller falls back to a robot sound
        wav, rate, word_times = self.model.speak(text, style=emotion)   # float32 mono, Hz, [seconds]
        return SpeechAudio(np.asarray(wav, np.float32), rate, text=text, emotion=emotion, mode="words",
                           beats=[(t, 1.0) for t in word_times])


register_engine(MyTts())   # plain library code, in the process that hosts the agent (your own app / daemon)
# or, from an extension:  def setup_agent(self, ctx): ctx.register_tts_engine(MyTts())   (nebi_cli.extensions)
```

## Extensions

The core only uses the robot's public link (camera, targets, voice, eyes, motion, telemetry). Features that need more,
such as the senses, maps and an Explore / 3D-map cockpit UI, plug in as extensions. nebi owns only the
generic part, `nebi.extensions` / `nebi.extension_loader`:

- **Discovery:** entry points in the group `nebi.extensions`, plus `PYNEBI_EXTENSIONS="module:attr,..."` for
  development. `PYNEBI_DISABLE_EXTENSIONS=1` turns all of them off (the test suites set it);
  `PYNEBI_DISABLE_EXTENSIONS=name1,name2` skips just those. Load or setup failures are logged and listed in
  `nebi status` / `GET /api/extensions`; they never break the core.
- **Extension object** (`NebiExtension`): `name`, and optionally `version`, `setup_agent(ctx)`, `setup_server(ctx)`,
  `guide_markdown()`.
- **Hosts:** `setup_agent` is called by nebi-cli with an `AgentExtensionContext` (`nebi_cli.extensions`, which also
  re-exports `Cmd`, `Arg`, `command`, `CommandGroup`, `AgentError`, ...; see the nebi-cli README),
  `setup_server` by nebi-cockpit with a `ServerExtensionContext` (`nebi_cockpit.extensions`; see the
  nebi-cockpit README). Hosts plug their bookkeeping into the loader with
  `register_reset_hook` / `register_report_hook`, so nebi never imports them.
