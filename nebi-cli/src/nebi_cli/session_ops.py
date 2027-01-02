"""Session commands: connect (`nebi up`), disconnect, shutdown (`nebi down`), status."""

from __future__ import annotations

import asyncio
import os
import time
from typing import TYPE_CHECKING, Any

from nebi_cli import spec as S
from nebi_cli.errors import AgentError, bad_arg
from nebi_cli.extensions import extension_report
from nebi_cli.motion import neutral
from nebi_cli.posture import SAY_IT
from nebi_cli.registry import Args, CommandGroup, command
from nebi_cli.safety_ops import robot_paused
from nebi_cli.util import warn_once
from nebi_cockpit.app import ConnectionSwitchBody

if TYPE_CHECKING:
    from nebi_cli.runtime import AgentRuntime

CONNECT_SETTLE_S = 0.6  # let telemetry arrive so the first `state` after `up` is real, not defaults


class SessionCommands(CommandGroup):
    def __init__(self, rt: AgentRuntime) -> None:
        super().__init__(rt)
        self.target: str | None = None  # "sim" | "host:<ip>" | "flow:<name>" of the current connection

    def _status_core(self, *, with_first_heartbeat: bool = True) -> dict[str, Any]:
        """The state of the link. The first heartbeat of the session and its warning are news for the call that made the session,
        and data for `nebi status`: a later `nebi up` of the same session leaves them out (`with_first_heartbeat`)."""
        conn = self.manager.connection_summary()
        core = {
            "connected": bool(conn.get("connected")),
            "flow": conn.get("flow"),
            "stage": conn.get("stage"),
            "host": conn.get("host"),
            "md_ts_active": conn.get("md_ts_active"),
        }
        if with_first_heartbeat:
            core["first_heartbeat"] = conn.get("first_heartbeat")  # what the first heartbeat carried, and from where
            core["first_report_warning"] = conn.get("first_report_warning")  # set when the first posture report disagreed with it
        core["last_error"] = conn.get("last_error")
        core["cockpit_url"] = f"http://127.0.0.1:{self.rt.port}/"
        return core

    def _carried_source_reply(self, a: Args) -> dict[str, Any]:
        """`nebi up --carried-source`, or `--no-carried-source` (which sends False): turn nebi's own carried-state source on, and
        say so in the reply, or warn that an extension which provides the carried state keeps its place, or that a source which is
        on stays on until the process ends. Nothing when the option was not given."""
        wanted = a.get("carried_source")
        if wanted is None:
            return {}
        if wanted:
            on = self.rt.enable_carried_source()
            if not on:
                owner = self.rt.hooks.owner_of("carried")
                warn_once(a["_warnings"], f"--carried-source ignored: the extension {owner!r} provides the carried state.")
            return {"carried_source": on}
        on = self.rt.carried_source is not None
        if on:
            where = "cockpit" if self.rt.embedded else "daemon"
            warn_once(a["_warnings"], f"--no-carried-source: the carried-state source stays on in this {where} until it ends.")
        return {"carried_source": on}

    async def _carried_report(self) -> dict[str, Any]:
        """What `nebi status` says of the carried state: who tells (None when nobody does), whether the robot is carried (None
        when that is not known) and the words of the source, or why it is not known."""
        carried, detail = await self.rt.safety.carried_state()
        return {"source": self.rt.hooks.owner_of("carried"), "carried": carried, "detail": detail}

    def _warn_of_first_report(self, a: Args) -> None:
        """The reply of `nebi up` carries the warning that the client made of the session's first posture report, if it made
        one (`AsyncNebiClient.first_report_warning`, see `nebi.first_heartbeat`). The settling time of `connect` waits for the
        report."""
        c = self.manager.client
        if c is not None and c.first_report_warning:
            warn_once(a["_warnings"], c.first_report_warning)

    def _refuse_while_paused(self) -> None:
        """A new session starts with the stop's bit at 0, so ending this one may release the pause. A robot out of reach has
        lost its session already, and the server sends the stop again in the next one."""
        c = self.manager.client
        if c is not None and c.connected and c.motion.may_be_paused:
            raise robot_paused("end the link")

    @command("connect")
    async def connect(self, a: Args) -> dict[str, Any]:
        sim, host, flow = bool(a.get("sim")), a.get("host") or "", a.get("flow") or ""
        iface = a.get("interface") or ""
        posture = a.get("posture")  # the answer to "is Nebi seated or standing?", or None: the CLI asked, or was told
        if posture not in (None, "seated", "standing"):
            raise bad_arg(f"`posture` is seated or standing, not {posture!r}.", hint="nebi up --posture seated | standing")
        if sim:
            body = ConnectionSwitchBody(mode="simulator", posture=posture)
            target = "sim"
        elif host:
            body = ConnectionSwitchBody(mode="robot", host=host, bind_interface=iface, posture=posture)
            target = f"host:{host}"
        elif flow:
            body = ConnectionSwitchBody(mode=flow, flow=flow, bind_interface=iface, posture=posture)
            target = f"flow:{flow}"
        else:
            raise AgentError("NO_TARGET", "Say what to connect to.", hint="nebi up --sim | --host <ip> | --flow auto", exit_code=S.EXIT_USAGE)

        carried_source = self._carried_source_reply(a)
        c = self.manager.client
        if c is not None and c.connected and self.target == target and not a.get("reconnect"):
            if posture:  # the answer is bit 59 of a first heartbeat, and this session sent its own long ago
                warn_once(
                    a["_warnings"],
                    f"--posture {posture} ignored: the session to {target} is up already, and its first heartbeat was sent. "
                    "`nebi up --reconnect --posture ...` makes a new session that carries it.",
                )
            # The session is not a new one: its first heartbeat and its warning were in the reply of the call that made it
            return {
                "target": target,
                "already_connected": True,
                **carried_source,
                **self._status_core(with_first_heartbeat=False),
            }
        self._refuse_while_paused()
        self.motion.new_epoch()
        self.target = target
        await self.manager.switch_connection(body)
        await asyncio.sleep(CONNECT_SETTLE_S)
        self._warn_of_first_report(a)
        unanswered = self.manager.unanswered_posture_warning(body, say_it=SAY_IT)  # None for an answer and for the simulator
        if unanswered:
            warn_once(a["_warnings"], unanswered)
        self.events.emit("connected", target=target)
        return {
            "target": target,
            "already_connected": False,
            **carried_source,
            **self._status_core(),
            "posture_warning": unanswered,
        }

    @command("disconnect")
    async def disconnect(self, a: Args) -> dict[str, Any]:
        self._refuse_while_paused()
        c = self.manager.client
        if c is not None and c.connected:
            self.motion.new_epoch()
            neutral(c)
        await self.manager.disconnect()
        self.target = None
        return {"disconnected": True}

    @command("shutdown")
    async def shutdown(self, a: Args) -> dict[str, Any]:
        if self.rt.embedded:
            self.motion.new_epoch()
            if self.manager.client is not None:
                neutral(self.manager.client)
            return {"shutting_down": False, "embedded": True,
                    "note": "The agent runs inside the `nebi-cockpit serve` cockpit; motion stopped, robot stays connected."}
        if self.manager.stop_asked:  # also for a robot out of reach: the stop that waits for it would end with this process
            raise robot_paused("end the daemon")
        await self.disconnect(a)
        self.rt.request_shutdown()
        return {"shutting_down": True}

    @command("status")
    async def status(self, a: Args) -> dict[str, Any]:
        return {
            "daemon": {"pid": os.getpid(), "uptime_s": round(time.time() - self.rt.started_at, 1), "port": self.rt.port},
            "target": self.target,
            **self._status_core(),
            "carried_source": self.rt.carried_source is not None,  # nebi's own source is on, until this process ends
            "carried_state": await self._carried_report(),
            "extensions": extension_report(),
        }
