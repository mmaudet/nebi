"""`nebi-cockpit` console script: `nebi-cockpit serve [--host --port --sim]` (no command == `serve`).

By default the cockpit starts with no robot connected (pick one in the connection menu); `--sim` starts the
built-in simulator instead.
"""

from __future__ import annotations

import argparse
import os
import sys

from nebi_cockpit.security import announce_token, page_url, token_for_host


def _cmd_serve(args: argparse.Namespace) -> None:
    import uvicorn

    from nebi.extension_loader import ENV_DISABLE
    from nebi.first_heartbeat import shown_on_stderr

    if args.no_extensions:
        os.environ[ENV_DISABLE] = "1"
    elif args.disable_extension:
        current = os.environ.get(ENV_DISABLE, "").strip()
        names = [n for n in current.split(",") if n.strip()] if current not in ("1", "true", "yes", "on", "all") else []
        os.environ[ENV_DISABLE] = ",".join([*names, *args.disable_extension])

    from nebi_cockpit.app import SHUTDOWN_GRACE_S, configure_security, create_app

    # Installed extensions plug in here; with nebi-cli installed that includes the `nebi` agent API (/agent/*),
    # so the `nebi` CLI shares this process and its single robot link.
    app = create_app(
        start_simulator=args.sim,
        port=args.port,
        allow_maintenance=args.allow_maintenance,
        sim_intercom_echo=not args.no_intercom_echo,
        carried_source=args.carried_source,
    )

    # Exposed beyond loopback: remote peers must present a token (local CLI and helpers on 127.0.0.1 don't).
    token = token_for_host(args.host)
    configure_security(app, bind_host=args.host, token=token)
    if token:
        announce_token(args.host, args.port, token)
    else:  # uvicorn's own line names the address that it binds, and a log level may hide it
        print(f"[nebi-cockpit] Open  {page_url(args.host, args.port)}", file=sys.stderr, flush=True)
    # The first heartbeat of each connection and the warning of the first posture report are lines of the log: uvicorn's logging
    # shows only its own, so these go to stderr as well.
    with shown_on_stderr("[nebi-cockpit] "):
        uvicorn.run(app, host=args.host, port=args.port, log_level="info", timeout_graceful_shutdown=SHUTDOWN_GRACE_S)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nebi-cockpit",
        description=(
            "nebi web cockpit (control + live FPV video), compatible with the Beni robot (LZ110/LZ100). "
            "Unofficial, not affiliated with the robot's manufacturer. It physically moves the robot: supervise it "
            "and keep clear space. Use only with a robot you own; provided AS IS (Apache-2.0, see LICENSE)."
        ),
    )
    sub = parser.add_subparsers(dest="cmd")
    p_serve = sub.add_parser("serve", help="Start the FastAPI control + live FPV video web server")
    p_serve.add_argument(
        "--host", default=os.environ.get("PYNEBI_HOST", "127.0.0.1"),
        help="Bind address. Beyond loopback, other machines need a token: PYNEBI_TOKEN, else a generated one printed at start",
    )
    p_serve.add_argument("--port", type=int, default=int(os.environ.get("PYNEBI_PORT", "8000")))
    p_serve.add_argument("--sim", action="store_true", help="Start the built-in robot simulator (default: no robot; connect from the UI)")
    p_serve.add_argument("--no-sim", action="store_true", help=argparse.SUPPRESS)  # old flag: now the default
    p_serve.add_argument(
        "--no-intercom-echo", action="store_true",
        help="Simulator: its microphone does not hear what is said through the intercom (default: it does, 360 ms later)",
    )
    p_serve.add_argument(
        "--allow-maintenance", action="store_true",
        help="Enable the firmware upload, the format of the robot's storage and the deletion of its recordings (default: off)",
    )
    p_serve.add_argument(
        "--carried-source", action="store_true",
        help="Let the `nebi` agent API tell when the robot is lifted, carried or shoved, from the robot's pitch, roll and speed, "
        "and refuse body moves and stunts then. It only locks: otherwise the carried state stays unknown, so a stunt still needs "
        "--ignore-carried. It stays on until the cockpit ends (default: off). Its limits are not checked on an LZ100",
    )
    p_serve.add_argument(
        "--disable-extension", action="append", default=[], metavar="NAME",
        help="Skip this installed extension (repeatable), e.g. `nebi-cli` to not host the `nebi` agent API",
    )
    p_serve.add_argument("--no-extensions", action="store_true", help="Load no extensions at all (PYNEBI_DISABLE_EXTENSIONS=1)")
    p_serve.set_defaults(func=_cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.cmd is None:  # `nebi-cockpit` with no command == `nebi-cockpit serve` with its defaults
        args = parser.parse_args(["serve"])
    args.func(args)


if __name__ == "__main__":
    main()
