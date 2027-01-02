# `nebi-cli` — Agent-Friendly `nebi` CLI compatible with the Beni Robot

> [!WARNING]
> **Independent, unofficial project.** nebi is not affiliated with, endorsed by or supported by the manufacturer of
> the Beni robot. "Beni" and the model names LZ110 / LZ100 are used only to identify the compatible hardware.
>
> - Use it only with a robot **you own**. Using it may **void your warranty** or violate the manufacturer's terms.
> - It **physically moves the robot.** Supervise the robot and keep a clear space around it: the software can make it
>   fall over, jump, or drive into people, pets and things.
> - **Firmware update and factory reset** commands can brick the device or wipe its data.
> - Provided **AS IS, without warranty** of any kind (Apache-2.0, see the LICENSE and NOTICE files).

`nebi` is a JSON-speaking command line built for AI agents and scripts (part of the nebi monorepo), compatible
with the Beni robot (LZ110/LZ100). The robot accepts one controller, so commands are executed by an **agent runtime
that lives inside a nebi-cockpit app** — the user's running cockpit, or a standalone daemon — and the CLI itself is
a thin, fast HTTP client. Every command is a bounded, structured call, except `nebi follow spotlight` without `--for`,
which runs until Ctrl+C. The manual an agent reads is `src/nebi_cli/GUIDE.md` (`nebi guide`).

Depends on: `nebi`, `nebi-cockpit`.

```bash
nebi up --sim                      # or: nebi up --host 192.0.2.10 | --flow auto
nebi guide                         # the manual an agent should read first
nebi stand && nebi look --annotate # look -> JPEG path + detected targets
nebi drive forward 1m              # odometry-closed, obstacle-aware, always ends stopped
nebi turn left 90 ; nebi follow spotlight --for 30s
nebi wait 'charging=true' --timeout 3m ; nebi events --since 0 --wait 30s
nebi run 'stand' 'drive forward 50cm' 'emote greet' 'look'
nebi schema                        # machine-readable command/arg/exit-code spec
```

Every reply is `{"ok", "command", "result"|"error"{code,message,hint}, "state", "warnings"}`; exit codes:
`0` ok, `1` failed, `2` usage, `3` not connected, `4` safety refusal (`--force`), `5` timeout.

## Where the agent runs

- **Embedded in the cockpit (preferred).** nebi-cli declares an entry point in the `nebi.extensions` group
  (`nebi-cli = "nebi_cli.cockpit_ext:extension"`). Its `setup_server` mounts `/agent/call|ping|activity` on every
  `nebi-cockpit serve` and runs the `AgentRuntime` for the app's lifetime (`ctx.add_lifespan`), so the human's
  cockpit and the agent share one robot link. `nebi down` then only stops motion (`"embedded": true`).
  `nebi-cockpit serve --disable-extension nebi-cli` opts out.
- **Standalone daemon.** When no cockpit answers (port from `--port`, `NEBI_PORT`, `~/.config/pynebi/agent.json`, else
  :8765, falling back to a running cockpit on `PYNEBI_PORT`/:8000), `nebi up` spawns `python -m nebi_cli.daemon`:
  a cockpit app (`nebi_cockpit.app.create_app`) plus the same agent API, with its FPV page at the daemon URL.
  It listens on loopback; `python -m nebi_cli.daemon --host <address>` serves other machines too, which then need a
  token (`PYNEBI_TOKEN`, else generated and printed at start), as with `nebi-cockpit serve --host`.
  `nebi down` ends that process, and answers `DAEMON_STILL_RUNNING` when it has not ended within 8 s.

Config and caches stay where they were: `~/.config/pynebi/` (`agent.json`, identity) and `~/.cache/pynebi/`.
`nebi setup-wifi` also reads `~/.config/pynebi/wifi.json`, which you make yourself: nothing in nebi writes it.

## Local tools (the former `nebi` CLI)

Utilities that talk to the robot (or the cockpit's intercom) directly, without the daemon:

| old | new | notes |
|---|---|---|
| `nebi serve` | `nebi-cockpit serve` | in nebi-cockpit; `--no-agent` → `--disable-extension nebi-cli` |
| `nebi setup-wifi` | `nebi setup-wifi` (= `nebi tools setup-wifi`) | BLE (MD-TS) → home Wi-Fi provisioning |
| `nebi pair-ble` | `nebi pair-ble` (= `nebi tools pair-ble`) | |
| `nebi sim` | `nebi sim` (= `nebi tools sim`) | standalone MockNebiRobot |
| `nebi status` | `nebi tools status` | `nebi status` is the agent's daemon/link status |
| `nebi discover` | `nebi tools discover` | `nebi discover` (agent, same scan, robots only) also exists |
| `nebi say` | `nebi tools say` | cockpit intercom TTS test; `nebi say` is agent speech |
| (new) | `nebi tools tap` | records what the robot sends by itself, as JSON lines. It sends no command of its own, but its session is a session like any other: read [the protocol](../docs/protocol/passive-recording.md) first (below) |

Tools keep their old flags and output (JSON on stdout, progress on stderr), with one change: `nebi pair-ble` and
`nebi setup-wifi` print `password_set` instead of the robot's hotspot (SoftAP) password, wherever the result carries it
(as in the cockpit's status). Add `--show-secrets` to print it. The home Wi-Fi password is never printed.
Tools are not allowed inside `nebi run`.

`nebi tools tap` is new. It writes one JSON line for each message that the robot sends by itself (arrival time, topic,
sequence number, and the fields that the message sets: a field that it leaves out is not written, one set to 0 is) to a
file that only you can read, `~/.cache/pynebi/taps/tap-<time>.jsonl` unless you give `-o FILE`, and prints the count per
topic. It ends after `--duration` seconds (600; 0 for no limit), on Ctrl-C, or when the link is lost.

It sends no command of its own: no joystick stream, no video, no frame of nebi's motion layer (none at the end of the
session either), nothing under `/cmd/vt/`. But the heartbeats of the transport carry, as in every nebi session, the stand or
fold value that nebi last sent to this robot, and no pause. So on a robot that something else folded, stood up or paused since
nebi last sent to it (the official app, a button), connecting can stand it up, fold it or release the pause. That was seen on
the simulator, and it is not checked on an LZ100: `nebi-lib/src/nebi/latch.py` records two stand-ups on real hardware. The
[protocol](../docs/protocol/passive-recording.md) starts with this precondition, and says how to record and what to do with
the file.

Once the first heartbeat is sent, `nebi tools status`, `nebi tools tap` and `nebi setup-wifi` print on stderr one line that says
what it carried: bit 59 (stand or fold) and bit 58 (the pause) as sent, and where each comes from. For bit 59 that is the entry
of this robot in the latch file and its age, another robot's entry that nebi borrowed, or none, so 0. A new session starts with
no pause. The same facts are in the report, as `first_heartbeat` (`provision.first_heartbeats` for `nebi setup-wifi`). The
tap also warns, once, when the first posture report of the session differs from them (FOLDED with bit 59 at 0, or BALANCING
with it at 1): on stderr, and as `first_report_warning` in its report. The warning names both values, says what the difference
can mean for where bit 59 came from (the robot may have been changed outside nebi, or bit 59 was a guess that nebi had no entry
of its own for), changes no bit and sends nothing. It only helps if a robot reports its posture before it acts on the first
heartbeat, which nobody has checked on an LZ100 ([issue 10](https://github.com/mmaudet/nebi/issues/10)). The line comes after
the heartbeat, so it does not replace the precondition. The `nebi up` that makes a session, and `nebi status`, give the same
facts and the warning (`first_heartbeat`, `first_report_warning`).

To put the guess out of the first heartbeat, say where the robot is. `nebi up`, `nebi tools status` and `nebi tools tap` take
`--posture seated` or `--posture standing`: bit 59 of the first heartbeat and of the joystick state is then your answer
(seated 1, standing 0), the line on stderr says `the answer of the person who connected`, and nebi saves the answer as the last
value that it sent to this robot, so that a reconnect of the same process starts from it. Without the flag, on a terminal, each
asks the same question on stderr, pre-filled from the latch with its age and where it comes from, and Enter keeps it; where the
latch has no entry to pre-fill, you have to say it. Without the flag and without a terminal, which is how a script or an agent
runs them, nothing is asked and nothing is guessed: they keep the latch as before and warn, on stderr and in the reply
(`warnings` and `posture_warning` for `nebi up`, `posture_warning` in the report of the two tools). The `nebi up` that another
command makes when the daemon is not running asks and warns the same way. A session that is up already keeps its first
heartbeat, so `--posture` without `--reconnect` says that it is ignored. `nebi up --sim` asks nothing, since the simulator is no
robot, and `nebi setup-wifi` is not covered. A wrong answer is not refused: the warning of the first posture report appears when
it differs. What an LZ100 does with the first heartbeat is not checked ([issue 10](https://github.com/mmaudet/nebi/issues/10)).

The recording settles the six points of https://github.com/mmaudet/nebi/issues/75 that depend on what an LZ100 sends: the
unit of a box, the kind flag (only with an animal in view), the function status, the recording version, the severity of a
fault (only if a fault is active) and the lost entry (only if the robot keeps one while nothing is selected). After
https://github.com/mmaudet/nebi/issues/113 it also says whether a snapshot answers the query of the connection. It cannot check
topics that nebi does not list, bit 59, the Detect numbers, or standing up with the cable plugged in. The file may hold private
details: read it before you post any part of it, as the tool says when it ends.

## Text-to-speech

`nebi say` (and the babble of `emote` / `body` / `idle`) uses nebi's pluggable engines (`nebi.tts`, see the
nebi README, section *Text-to-speech*). Selection: `nebi say --engine NAME`, else `PYNEBI_TTS_ENGINE`,
else the registered engine with the highest `priority`. If an engine raises, a robot sound effect plays instead.

## Extensions (agent side)

Extensions are discovered by nebi's loader (see the nebi README, section *Extensions*). nebi-cli
calls `setup_agent(ctx)` with an `AgentExtensionContext` — once per process in spec-only mode (`ctx.runtime is None`:
the CLI building its parser, `nebi schema`, `nebi guide`) and once per `AgentRuntime`. Import everything from
`nebi_cli.extensions`:

- `add_commands(cmds, HandlerGroup, group_titles=...)`, `add_error_codes`, `add_service`,
  `set_carried_state_provider` (SafetyGate; without one the carried state is unknown: body moves warn, stunts need
  `--ignore-carried`. `nebi up --carried-source` turns on nebi's own source, `carried_source.py`, which only says that the
  robot is carried and otherwise leaves the state unknown; an extension that sets the provider keeps its place, and the
  option is then ignored with a warning), `set_people_provider` (speed cap near people, look-at bearings), `add_event_source`
  (`nebi events --source <name>`, idle reactions), `add_look_view`, `add_wait_events`, `add_care_provider`,
  `add_target_locator`, `register_tts_engine`, `on_shutdown`.
- `nebi schema`, `nebi guide` (an "Extension: <name>" section per extension) and `nebi status` include extensions.

A minimal extension:

```python
# hello_ext.py  —  run with PYNEBI_EXTENSIONS=hello_ext:extension nebi hello Bob
from typing import Any

from nebi_cli.extensions import AgentExtensionContext, Arg, Args, Cmd, CommandGroup, command


class HelloCommands(CommandGroup):
    @command("hello")
    async def hello(self, a: Args) -> dict[str, Any]:
        posture = self.client().telemetry.posture_name
        return {"summary": f"hello {a.get('who') or 'world'}, I am {posture.lower()}"}


class HelloExtension:
    name = "hello"
    version = "0.1.0"

    def setup_agent(self, ctx: AgentExtensionContext) -> None:
        ctx.add_commands(
            [Cmd("hello", "hello", "Greet someone.", (Arg("who", "str", "Name.", positional=True),), ("nebi hello Bob",))],
            HelloCommands,
            group_titles={"hello": "Hello"},
        )

    def guide_markdown(self) -> str:
        return "    nebi hello Bob             # says hello"


extension = HelloExtension()
```

Packaged, it declares `[project.entry-points."nebi.extensions"] hello = "hello_ext:extension"`. A cockpit half
(`setup_server`) uses `nebi_cockpit.extensions.ServerExtensionContext`; import it lazily / under `TYPE_CHECKING` so the
extension still loads where nebi-cockpit is absent.

## Layout

See the module map in `src/nebi_cli/__init__.py`: spec layer (`spec.py` is the single
source of truth for commands, `command_table.py`), thin client (`cli.py`), agent API + daemon (`daemon.py`,
`cockpit_ext.py`), runtime and command groups (`runtime.py`, `*_ops.py`), local tools (`tools.py`, `tap.py`, `intercom_say.py`).
New `nebi` command: one entry in `command_table.py` plus a method decorated with `@command("name")`.

## Development

```bash
cd nebi/nebi-cli && "$PWD/../.venv/bin/python" -m pytest -q
```

Lint/types: see the monorepo's root README.
