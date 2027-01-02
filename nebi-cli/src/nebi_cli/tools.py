"""`nebi tools ...`: local robot utilities that talk to the robot (or a cockpit) directly, not via the agent daemon.

The former `nebi` CLI (minus `serve`, which is now `nebi-cockpit serve`), and `tap`, which is new:

    nebi tools sim | status | discover | pair-ble | say | setup-wifi | tap

`setup-wifi`, `pair-ble` and `sim` are also top-level (`nebi setup-wifi ...`); `status`, `discover` and `say` exist
as agent commands with a different meaning (daemon status, quick discovery, agent speech), so their tool versions
are reachable only as `nebi tools status|discover|say`. `tap` has no agent command: it records what the robot sends by
itself and sends no command of its own, though its session is a session like any other (`tap.py` says what that means, what
the recording settles and what it cannot do, and `docs/protocol/passive-recording.md` how to run it). Output: JSON on stdout,
progress on stderr.

`pair-ble` and `setup-wifi` print `password_set` where the robot's hotspot (SoftAP) password would be; `--show-secrets` prints it.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import getpass
import json
import math
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from nebi.ble import NebiBleClient
from nebi.client import AsyncNebiClient
from nebi.exceptions import NebiError
from nebi.first_heartbeat import shown_on_stderr
from nebi.latch import PostureAnswer
from nebi.md_ts import DEFAULT_IDENTITY_STORE
from nebi.network import discover_robots, get_current_wifi_ssid, list_network_interfaces
from nebi.types import SOFTAP_HOST, ConnectionStage
from nebi_cli import posture, tap

FLOW_CHOICES = ["direct", "auto", "lan_sta", "usb_ncm", "softap", "ble_bootstrap"]
BUTTON_PROMPT = ">>> ACTION REQUIRED: {} <<<"
# Only read: nothing in nebi writes this file, so the user makes it (a password in clear text: chmod 600).
WIFI_CREDENTIALS = Path.home() / ".config" / "pynebi" / "wifi.json"  # {"ssid": ..., "password": ...}


def _err(msg: str) -> None:
    """Progress line on stderr (stdout stays machine-readable JSON)."""
    print(msg, file=sys.stderr, flush=True)


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, indent=2))


def _hide_passwords(value: Any) -> Any:
    """`value` with the `password` of every credentials dict, at any depth, replaced by `password_set`."""
    # The form of the cockpit's status. Imported here: it is heavy, and `nebi` imports this module on every call.
    from nebi_cockpit.connection_manager import masked_credentials

    if isinstance(value, dict):
        if "password" in value:
            value = masked_credentials(value)
        return {k: _hide_passwords(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_hide_passwords(v) for v in value]
    return value


def _print_result(obj: dict[str, Any], args: argparse.Namespace) -> None:
    """Print a result that may carry the robot's hotspot password: whole with `--show-secrets`, else `password_set` stands for it."""
    _print_json(obj if args.show_secrets else _hide_passwords(obj))


def _add_show_secrets(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--show-secrets", action="store_true", help="Print the robot's hotspot (SoftAP) password instead of just `password_set`"
    )


async def _run_sim(args: argparse.Namespace) -> None:
    from nebi.simulator import MockNebiRobot  # dev/test infrastructure: only for this command

    sim = MockNebiRobot(host=args.host, ucp_port=args.ucp_port, http_port=args.http_port)
    await sim.start()
    print(
        f"MockNebiRobot running on UCP udp://{sim.host}:{sim.ucp_port} "
        f"and HTTP http://{sim.host}:{sim.http_port} (Ctrl+C to stop)"
    )
    try:
        await asyncio.Event().wait()  # until Ctrl+C cancels the run
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await sim.stop()


def _add_link_options(parser: argparse.ArgumentParser) -> None:
    """The options that say which robot to connect to and how: those of `status` and `tap`."""
    parser.add_argument("--robot-ip", default=SOFTAP_HOST)
    parser.add_argument("--interface", default="", help="Bind sockets to OS interface (e.g. en7, wlan1)")
    parser.add_argument("--ucp-port", type=int, default=9007)
    parser.add_argument("--config-port", type=int, default=8010)
    parser.add_argument("--media-port", type=int, default=8084)


def _add_posture_option(parser: argparse.ArgumentParser) -> None:
    """`--posture`: the answer to "is Nebi seated or standing right now?". `nebi_cli.posture` says what happens without it."""
    parser.add_argument(
        "--posture",
        choices=[answer.value for answer in PostureAnswer],
        default=None,
        help="Whether Nebi is seated or standing right now: the first heartbeat carries it as bit 59 (seated 1, standing 0) and "
        "nebi saves it as the last value that it sent to this robot. Without it, the command asks at a terminal, pre-filled from "
        "that last value, and without a terminal it keeps that value and warns",
    )


def _direct_client(args: argparse.Namespace, **kwargs: Any) -> AsyncNebiClient:
    """The client for the link options: it connects over UDP to the address of `--robot-ip` and joins no network. It carries the
    answer of `--posture`, or of the question, for the first heartbeat of its session (`args.posture_answer`)."""
    client = AsyncNebiClient(
        host=args.robot_ip or SOFTAP_HOST,
        ucp_port=args.ucp_port,
        config_port=args.config_port,
        media_port=args.media_port,
        bind_interface=args.interface or None,
        **kwargs,
    )
    client.note_posture_answer(getattr(args, "posture_answer", None))
    return client


async def _run_status(args: argparse.Namespace) -> None:
    if args.flow != "direct":
        robot = await AsyncNebiClient.connect_flow(
            args.flow,
            host=args.robot_ip or None,
            bind_interface=args.interface or None,
            posture=getattr(args, "posture_answer", None),
        )
    else:
        robot = _direct_client(args)
        await robot.connect(start_joystick_stream=False, auto_start_video=False)

    try:
        facts = robot.first_heartbeat  # what the first heartbeat of the session carried: the same line is on stderr
        unanswered = posture.warn(facts)  # no answer: the latch was kept, and this says so, here and on stderr
        ping = await robot.system.ping()
        await asyncio.sleep(0.35)
        _print_json(
            {
                "ping": ping,
                "telemetry": robot.telemetry.to_dict(),
                "first_heartbeat": facts.to_dict() if facts is not None else None,
                "first_report_warning": robot.first_report_warning,
                "posture_warning": unanswered,
            }
        )
    finally:
        await robot.close()


async def _run_tap(args: argparse.Namespace) -> None:
    path = Path(args.output) if args.output else tap.default_output()
    if not args.output:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        out = tap.create_file(path)
    except FileExistsError:
        raise SystemExit(f"Error: {path} exists already: give another --output, or remove it.") from None
    except OSError as exc:
        raise SystemExit(f"Error: cannot write {path}: {exc.strerror or exc}") from exc

    # No reconnection: a new session has a new bus, and a recording with a gap in it cannot be trusted.
    robot = _direct_client(args, auto_reconnect=False)
    stop = asyncio.Event()
    handlers = contextlib.ExitStack()  # puts the signals back as they were
    limit = f"for {args.duration:g} s" if args.duration else "until Ctrl-C"

    def ready() -> None:
        # From here Ctrl-C ends the recording whole. Before, it stops the connection, as in `nebi tools status`.
        handlers.callback(tap.stop_on_signals(stop))
        _err(f"[nebi] recording to {path} {limit}: start now. Ctrl-C ends it.")

    try:
        with out, handlers:
            result = await tap.record(robot, out, duration=args.duration or None, stop=stop, on_ready=ready)
    except BaseException:
        if path.is_file():
            if path.stat().st_size == 0:  # nothing was recorded: no file to look for
                path.unlink()
            else:
                _err(f"[nebi] what was recorded before the error is in {path}")
        raise
    _print_json(result.report(path))
    _err(f"[nebi] {tap.FILE_WARNING}")
    if not result.ok:
        raise SystemExit(1)


async def _run_discover(args: argparse.Namespace) -> None:
    ifaces = [i.to_dict() for i in list_network_interfaces()]
    robots = [
        r.to_dict()
        for r in await discover_robots(
            include_ble=not args.no_ble,
            deep_lan_scan=args.deep_lan,
            timeout=args.timeout,
        )
    ]
    _print_json(
        {
            "current_wifi_ssid": get_current_wifi_ssid(),
            "md_ts_identity": DEFAULT_IDENTITY_STORE.summary_dict(),
            "interfaces": ifaces,
            "robots": robots,
        }
    )


async def _run_pair_ble(args: argparse.Namespace) -> None:
    _err(
        f"[nebi] Client identity: {DEFAULT_IDENTITY_STORE.identity.client_id.hex()} "
        f"(saved at {DEFAULT_IDENTITY_STORE.path})"
    )
    ble = NebiBleClient(security_mode="md-ts" if args.require_md_ts else "auto")
    try:
        _err("[nebi] Scanning / connecting to Nebi BLE GATT (0000FFF0)...")
        await ble.connect(args.ble_address or None, timeout=8.0)
        _err(f"[nebi] Connected to {ble.connected_name or 'Nebi'} ({ble.connected_address})")
        creds = await ble.bootstrap_wifi_credentials(
            country_code=args.country_code,
            wait_for_button_sec=args.wait_button_sec,
            on_awaiting_button=lambda: _err(
                "\n" + BUTTON_PROMPT.format("Hold Nebi's physical button for 3-5 seconds until it chimes!") + "\n"
            ),
        )
        _print_result({"ok": True, "credentials": creds.to_dict(), "identity": DEFAULT_IDENTITY_STORE.summary_dict()}, args)
    finally:
        await ble.close()


def _saved_wifi() -> dict[str, Any]:
    """The home Wi-Fi that the user put in wifi.json (nebi never writes it): after a power-on, no options are needed."""
    try:
        saved = json.loads(WIFI_CREDENTIALS.read_text())
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


async def _run_setup_wifi(args: argparse.Namespace) -> None:
    saved = _saved_wifi()
    ssid = args.ssid or saved.get("ssid") or get_current_wifi_ssid(args.interface or None) or ""
    if not ssid:
        raise SystemExit("Error: --ssid is required (could not auto-detect current OS Wi-Fi SSID).")
    password = args.password
    if password is None and saved.get("ssid") == ssid and "password" in saved:
        password = saved["password"]
    if password is None and not args.open_network:
        password = getpass.getpass(f"Wi-Fi password for '{ssid}': ")
    password = password or ""

    def _on_stage(st: ConnectionStage, detail: str, _error: NebiError | None) -> None:
        if st == ConnectionStage.BLE_AWAITING_BUTTON_AUTH:
            _err("\n" + BUTTON_PROMPT.format(detail) + "\n")
        else:
            _err(f"[{st.value}] {detail}")

    res, client = await AsyncNebiClient.pair_ble_and_provision_home_wifi(
        ssid=ssid,
        password=password,
        security=0 if not password else 2,
        ble_address=args.ble_address or None,
        country_code=args.country_code,
        wifi_interface=args.interface or None,
        switch_os_wifi=not args.no_os_wifi_switch,
        connect_lan_after=not args.no_lan_verify,
        wait_for_button_sec=args.wait_button_sec,
        timeout_sec=args.timeout_sec,
        on_stage=_on_stage,
    )
    ping = None
    if client is not None:
        try:
            ping = await client.system.ping()
        finally:
            await client.close()
    _print_result({"ok": True, "provision": res, "lan_ping": ping}, args)


def _cmd_say(args: argparse.Namespace) -> None:
    from nebi_cli.intercom_say import main_say  # pulls in TTS / audio helpers only for this command

    main_say(args)


def _seconds(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds") from None
    if not 0 <= value < math.inf:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds, 0 or more")
    return value


def _async(
    fn: Callable[[argparse.Namespace], Any], *, show_first_heartbeat: bool = False, asks_posture: bool = False
) -> Callable[[argparse.Namespace], None]:
    """The command as the parser runs it. With `show_first_heartbeat`, it also prints on stderr the line of each session that it
    opens (the bits of the first heartbeat and where they come from), and the warning of a first posture report that disagrees.
    With `asks_posture`, the command has `--posture`: before anything connects, the answer to "is Nebi seated or standing right
    now?" is the flag, or what the person says at a terminal, or none, and `args.posture_answer` holds it for the client
    (`nebi_cli.posture.choose`)."""

    def run(args: argparse.Namespace) -> None:
        with shown_on_stderr("[nebi] ") if show_first_heartbeat else contextlib.nullcontext():
            if asks_posture:
                args.posture_answer = posture.choose(args.posture, host=args.robot_ip, flow=getattr(args, "flow", ""))
            asyncio.run(fn(args))

    return run


def build_parser(prog: str = "nebi tools") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog, description="Local Nebi robot utilities (direct robot link / cockpit intercom; no agent daemon)"
    )
    sub = parser.add_subparsers(dest="cmd", metavar="<tool>")

    p_sim = sub.add_parser("sim", help="Run standalone MockNebiRobot protocol & H.265 video simulator")
    p_sim.add_argument("--host", default="127.0.0.1")
    p_sim.add_argument("--ucp-port", type=int, default=19007)
    p_sim.add_argument("--http-port", type=int, default=18080)
    p_sim.set_defaults(func=_async(_run_sim))

    p_stat = sub.add_parser("status", help="Connect to a Nebi robot via any local flow and print JSON telemetry")
    p_stat.add_argument("--flow", default="direct", choices=FLOW_CHOICES)
    _add_link_options(p_stat)
    _add_posture_option(p_stat)
    p_stat.set_defaults(func=_async(_run_status, show_first_heartbeat=True, asks_posture=True))

    p_tap = sub.add_parser(
        "tap",
        help="Record what the robot sends by itself, in a JSON-lines file, and send no command of its own",
        description=tap.HELP,
        epilog=tap.EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_tap.add_argument(
        "--duration",
        type=_seconds,
        default=tap.DEFAULT_DURATION_S,
        metavar="SECONDS",
        help="Stop this long after the connection is up (default: %(default)g; 0: until Ctrl-C)",
    )
    p_tap.add_argument(
        "-o",
        "--output",
        default="",
        metavar="FILE",
        help="The file to write: new, readable by you only, never replacing another (default: taps/ in ~/.cache/pynebi)",
    )
    _add_link_options(p_tap)
    _add_posture_option(p_tap)
    p_tap.set_defaults(func=_async(_run_tap, show_first_heartbeat=True, asks_posture=True))

    p_disc = sub.add_parser("discover", help="Scan USB-NCM, Home Wi-Fi LAN, SoftAP, and BLE for Nebi robots")
    p_disc.add_argument("--timeout", type=float, default=2.0)
    p_disc.add_argument("--no-ble", action="store_true")
    p_disc.add_argument("--deep-lan", action="store_true", help="Run active /24 Home LAN TCP :8010 sweep")
    p_disc.set_defaults(func=_async(_run_discover))

    p_pair = sub.add_parser("pair-ble", help="Pair nebi's X25519 identity over BLE (MD-TS) and fetch SoftAP credentials")
    p_pair.add_argument("--ble-address", default="", help="Optional BLE address/UUID (blank = scan nearby Nebi-*)")
    p_pair.add_argument("--country-code", default="US")
    p_pair.add_argument("--wait-button-sec", type=float, default=35.0)
    p_pair.add_argument("--require-md-ts", action="store_true", help="Require encrypted MD-TS handshake")
    _add_show_secrets(p_pair)
    p_pair.set_defaults(func=_async(_run_pair_ble))

    p_say = sub.add_parser("say", help="Speak text (TTS) or play a WAV through Nebi's speaker via the cockpit intercom")
    p_say.add_argument("text", nargs="*", default=["Hello, I am Nebi. Intercom test."])
    p_say.add_argument("--wav", help="Audio file to play instead of text")
    p_say.add_argument("--voice", help="TTS voice preset (system engine: an installed OS voice, e.g. 'Samantha')")
    p_say.add_argument("--engine", help="TTS engine (default: $PYNEBI_TTS_ENGINE, else system, else chirp)")
    p_say.add_argument("--gain", type=float, default=1.0, help="Linear gain applied before sending")
    p_say.add_argument("--server", default="http://127.0.0.1:8000", help="Running `nebi-cockpit serve` cockpit URL")
    p_say.add_argument("--keep", action="store_true", help="Leave the intercom running afterwards")
    p_say.set_defaults(func=_cmd_say)

    p_wifi = sub.add_parser(
        "setup-wifi",
        help="Pair via BLE (MD-TS), provision Nebi onto Home Wi-Fi (STA), restore host Wi-Fi, and connect over LAN",
    )
    p_wifi.add_argument("--ssid", default="", help="Home Wi-Fi SSID (default: ~/.config/pynebi/wifi.json, else the current host Wi-Fi SSID)")
    p_wifi.add_argument("--password", default=None, help="Home Wi-Fi password (default: ~/.config/pynebi/wifi.json; prompts securely if neither)")
    p_wifi.add_argument("--open-network", action="store_true", help="Connect to an open Wi-Fi network without WPA2 PSK")
    p_wifi.add_argument("--ble-address", default="", help="Optional BLE address/UUID")
    p_wifi.add_argument("--country-code", default="US")
    p_wifi.add_argument("--interface", default="", help="Host Wi-Fi interface (e.g. en0 on macOS)")
    p_wifi.add_argument("--wait-button-sec", type=float, default=35.0)
    p_wifi.add_argument("--timeout-sec", type=int, default=30)
    p_wifi.add_argument("--no-os-wifi-switch", action="store_true", help="Do not switch host OS Wi-Fi to SoftAP")
    p_wifi.add_argument("--no-lan-verify", action="store_true", help="Do not open LAN session after cutover")
    _add_show_secrets(p_wifi)
    p_wifi.set_defaults(func=_async(_run_setup_wifi, show_first_heartbeat=True))
    return parser


TOOL_NAMES = ("sim", "status", "discover", "pair-ble", "say", "setup-wifi", "tap")
TOP_LEVEL_TOOLS = ("setup-wifi", "pair-ble", "sim")  # no clash with an agent command: also `nebi <tool>`


def main(argv: list[str] | None = None, *, prog: str = "nebi tools") -> None:
    parser = build_parser(prog)
    args = parser.parse_args(argv)
    if args.cmd is None:
        parser.print_help()
        raise SystemExit(0)
    try:
        args.func(args)
    except NebiError as err:
        print(json.dumps({"ok": False, "error": err.to_dict()}, indent=2), file=sys.stderr)
        raise SystemExit(1) from err


if __name__ == "__main__":
    main()
