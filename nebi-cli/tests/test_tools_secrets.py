"""`nebi pair-ble` and `nebi setup-wifi` keep the robot's hotspot (SoftAP) password out of what they print.

The commands run the way `tools.main` runs them, against the simulator's BLE peripheral and its in-process robot. The Mac's
Bluetooth and Wi-Fi are never reached: `bleak` cannot be imported and switching the host Wi-Fi fails the test.
"""

from __future__ import annotations

import asyncio
import functools
import json
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from nebi.ble import NebiBleClient
from nebi.client import AsyncNebiClient
from nebi.md_ts import MdTsIdentityStore
from nebi.sim.ble import MockBlePeripheral
from nebi.simulator import MockNebiRobot
from nebi_cli import tools

HOTSPOT_PASSWORD = "hotspot-pass-4711"  # the robot's own Wi-Fi: it comes over BLE
HOME_PASSWORD = "home-wifi-pass-5150"  # the user's Wi-Fi: it is given on the command line
REFUSED_BY_THE_ROBOT = "badpassword"  # the simulated robot answers this Wi-Fi password with a wrong-key failure


def setup_wifi(home_password: str = HOME_PASSWORD, *flags: str) -> list[str]:
    """`nebi setup-wifi` for the home Wi-Fi "Studio-5G", without switching the Mac's own Wi-Fi."""
    return [
        "setup-wifi",
        "--ssid",
        "Studio-5G",
        "--password",
        home_password,
        "--wait-button-sec",
        "2",
        "--no-os-wifi-switch",
        *flags,
    ]


@pytest.fixture(autouse=True)
def nothing_real(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No Bluetooth, no host Wi-Fi switch, and neither the user's saved Wi-Fi nor their identity file is read or written."""
    monkeypatch.setitem(sys.modules, "bleak", None)  # `import bleak` raises: only the simulator's peripheral can answer

    def switch_host_wifi(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the host Wi-Fi must not be switched")

    monkeypatch.setattr("nebi.onboarding.join_os_wifi", switch_host_wifi)
    monkeypatch.setattr(tools, "WIFI_CREDENTIALS", tmp_path / "wifi.json")
    monkeypatch.setattr(tools, "DEFAULT_IDENTITY_STORE", MdTsIdentityStore(in_memory=True))


def robot_hotspot(monkeypatch: pytest.MonkeyPatch, password: str) -> None:
    """The BLE peripheral `nebi pair-ble` finds: the simulator's, with this hotspot password."""
    peripheral = MockBlePeripheral(ssid="Nebi-SIM001", password=password)
    monkeypatch.setattr(tools, "NebiBleClient", functools.partial(NebiBleClient, mock_peripheral=peripheral))


@pytest.fixture()
async def simulated_robot(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MockNebiRobot]:
    """The robot `nebi setup-wifi` provisions: the simulator, whose BLE peripheral gives out HOTSPOT_PASSWORD."""
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=12)
    await sim.start()
    sim.ble_peripheral.password = HOTSPOT_PASSWORD

    class OnTheSimulator(AsyncNebiClient):
        @classmethod
        async def pair_ble_and_provision_home_wifi(cls, *args: Any, **kwargs: Any) -> Any:
            return await super().pair_ble_and_provision_home_wifi(*args, simulator=sim, **kwargs)

    monkeypatch.setattr(tools, "AsyncNebiClient", OnTheSimulator)
    try:
        yield sim
    finally:
        await sim.stop()


async def run_tool(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[dict[str, Any], str]:
    """Run `nebi <argv>`: the JSON it printed on stdout, and everything it printed (stdout and stderr)."""
    await asyncio.to_thread(tools.main, list(argv), prog="nebi")
    out, err = capsys.readouterr()
    return json.loads(out), out + err


@pytest.mark.parametrize(("password", "is_set"), [(HOTSPOT_PASSWORD, True), ("", False)])
async def test_pair_ble_prints_password_set_instead_of_the_hotspot_password(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], password: str, is_set: bool
) -> None:
    robot_hotspot(monkeypatch, password)
    result, printed = await run_tool(capsys, "pair-ble", "--wait-button-sec", "2")
    creds = result["credentials"]
    assert result["ok"] is True and creds["ssid"] == "Nebi-SIM001"
    assert creds["password_set"] is is_set
    assert "password" not in creds
    if password:
        assert password not in printed


async def test_pair_ble_prints_the_hotspot_password_with_show_secrets(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    robot_hotspot(monkeypatch, HOTSPOT_PASSWORD)
    result, _printed = await run_tool(capsys, "pair-ble", "--wait-button-sec", "2", "--show-secrets")
    assert result["credentials"]["password"] == HOTSPOT_PASSWORD


async def test_setup_wifi_prints_password_set_in_the_whole_provisioning_summary(
    simulated_robot: MockNebiRobot, capsys: pytest.CaptureFixture[str]
) -> None:
    result, printed = await run_tool(capsys, *setup_wifi())
    provision = result["provision"]
    assert result["ok"] is True and provision["status"] == "succeeded" and result["lan_ping"] is not None
    for place in ("ble_credentials", "softap_credentials"):  # the summary carries the credentials twice
        assert provision[place]["ssid"] == "Nebi-SIM001"
        assert provision[place]["password_set"] is True
        assert "password" not in provision[place]
    assert HOTSPOT_PASSWORD not in printed
    assert HOME_PASSWORD not in printed


async def test_setup_wifi_prints_the_hotspot_password_with_show_secrets_and_never_the_home_one(
    simulated_robot: MockNebiRobot, capsys: pytest.CaptureFixture[str]
) -> None:
    result, printed = await run_tool(capsys, *setup_wifi(HOME_PASSWORD, "--show-secrets"))
    assert result["provision"]["ble_credentials"]["password"] == HOTSPOT_PASSWORD
    assert result["provision"]["softap_credentials"]["password"] == HOTSPOT_PASSWORD
    assert HOME_PASSWORD not in printed


async def test_a_failed_setup_wifi_prints_neither_password(
    simulated_robot: MockNebiRobot, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        await asyncio.to_thread(tools.main, setup_wifi(REFUSED_BY_THE_ROBOT, "--show-secrets"), prog="nebi")
    out, err = capsys.readouterr()
    assert "WIFI_PROVISION_WRONG_KEY" in err  # it failed the way this test means it to
    assert HOTSPOT_PASSWORD not in out + err
    assert REFUSED_BY_THE_ROBOT not in out + err


@pytest.mark.parametrize("tool", ["pair-ble", "setup-wifi"])
def test_show_secrets_is_an_option_of_both_commands_and_their_help_names_it(
    tool: str, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = tools.build_parser()
    assert parser.parse_args([tool]).show_secrets is False
    assert parser.parse_args([tool, "--show-secrets"]).show_secrets is True
    with pytest.raises(SystemExit):
        parser.parse_args([tool, "--help"])
    assert "--show-secrets" in capsys.readouterr().out
