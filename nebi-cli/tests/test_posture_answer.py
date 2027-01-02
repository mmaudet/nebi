"""`nebi up`, `nebi tools status` and `nebi tools tap` ask whether Nebi is seated or standing, and the answer is bit 59 of the
first heartbeat (https://github.com/mmaudet/nebi/issues/124).

The question is tested with an injected terminal (`person`: what `nebi` is asked at, and what the person types), and once with a
real pseudo-terminal, where the command runs as a process. The commands run against the simulator. Its address keeps no latch, so
the tests that need one give it a key with PYNEBI_LATCH_FORCE_KEY, as the address of a robot has, and a latch file in the folder
of the test: neither the file nor the folder of the user is read or written (the last test of the section on the tools runs with
a temporary HOME and shows that nothing under it is written). A robot that "something else" changed is one whose posture the test
sets and that has seen no joystick word since (`simulate_restart`).

The four cases of the review of issue 112 (a robot that the app folded or stood up, a latch that is wrong or right) are in
`test_tools_tap.py`, built on its own helpers."""

from __future__ import annotations

import asyncio
import json
import os
import pty
import sys
import time
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nebi.client import AsyncNebiClient
from nebi.first_heartbeat import PostureDefault, posture_default
from nebi.latch import PostureAnswer
from nebi.md_ts import MdTsIdentityStore
from nebi.simulator import MockNebiRobot
from nebi.types import ConnectionFlow, RobotPostureState
from nebi_cli import cli as nebi_cli
from nebi_cli import posture, spec, tools
from nebi_cli.cli import CliError, build_parser
from nebi_cli.daemon import create_agent_app

KEY = "robot-under-test"
ROBOT = "192.0.2.10"  # a documentation address (RFC 5737): the robot of the tests that connect to no robot
NEW_SESSION = "bit 58 at 0 (not paused), a new session starts with no pause"
SAY_IT = (
    "Give `--posture seated` or `--posture standing` to `nebi up`, `nebi tools status` or `nebi tools tap` to say it: each asks "
    "when it has a terminal."
)
UNANSWERED = (
    "Nobody said whether the robot is seated or standing, so the first heartbeat to {target} carried bit 59 at {bit} "
    "({meaning}): the last value nebi sent to {key}, saved 2 h 5 min ago. If the robot is not {seated} now, that heartbeat may "
    "stand it up or fold it (not checked on an LZ100, https://github.com/mmaudet/nebi/issues/10). " + SAY_IT
)
FOLDED = {"bit": 1, "meaning": "fold", "seated": "seated"}
SAVED_2H5 = 7501.0  # seconds: "2 h 5 min ago" for the next 59 s, which a slow run of a test does not use up


@pytest.fixture(autouse=True)
def nothing_of_the_user_is_used(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Neither the identity file nor the stand or fold latch of the user is used, whatever a test connects to."""
    monkeypatch.setattr("nebi_cockpit.connection_manager.DEFAULT_IDENTITY_STORE", MdTsIdentityStore(in_memory=True))  # the daemon
    monkeypatch.setattr("nebi.client.DEFAULT_IDENTITY_STORE", MdTsIdentityStore(in_memory=True))
    monkeypatch.setattr(tools, "DEFAULT_IDENTITY_STORE", MdTsIdentityStore(in_memory=True))
    monkeypatch.setenv("PYNEBI_LATCH_FILE", str(tmp_path / "latch.json"))
    monkeypatch.delenv("PYNEBI_LATCH_FORCE_KEY", raising=False)
    return tmp_path / "latch.json"


@pytest.fixture()
async def sim() -> AsyncIterator[MockNebiRobot]:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=12)
    await sim.start()
    try:
        yield sim
    finally:
        await sim.stop()


@pytest.fixture()
def on_the_simulator(monkeypatch: pytest.MonkeyPatch, sim: MockNebiRobot) -> MockNebiRobot:
    """`nebi tools status` and `tap` connect to the simulator, whatever address and ports they are given."""

    class OnTheSimulator(AsyncNebiClient):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**{**kwargs, **sim.client_kwargs()})

    monkeypatch.setattr(tools, "AsyncNebiClient", OnTheSimulator)
    return sim


@dataclass
class Person:
    """Somebody at a terminal: what `nebi` asked them, line by line, and what they will type in answer (an empty list: Ctrl-D)."""

    types: list[str] = field(default_factory=list)
    asked: list[str] = field(default_factory=list)


@pytest.fixture()
def person(monkeypatch: pytest.MonkeyPatch) -> Person:
    """A person at a terminal: `nebi` sees a terminal, and what it asks is `asked`. The real terminal is tested on its own."""
    who = Person()

    def read(prompt: str) -> str:
        who.asked.append(prompt)
        if not who.types:
            raise EOFError
        return who.types.pop(0)

    monkeypatch.setattr(posture, "at_a_terminal", lambda: True)
    monkeypatch.setattr(posture, "read_line", read)
    return who


def keep_latch(path: Path, *, fold: bool, saved_ago: float = SAVED_2H5, key: str = KEY) -> None:
    """The latch file of a robot that nebi sent `fold` to `saved_ago` seconds ago."""
    path.write_text(json.dumps({"robots": {key: {"stand_up_fold": fold, "saved_at": time.time() - saved_ago}}}))


def entry_of(path: Path, key: str = KEY) -> dict[str, Any]:
    entry: dict[str, Any] = json.loads(path.read_text())["robots"][key]
    return entry


def changed_from_outside(sim: MockNebiRobot, *, folded: bool) -> None:
    """A robot that a button of its own folded or stood up: the simulator is told its posture and has seen no word since."""
    sim.posture_state = RobotPostureState.FOLDED if folded else RobotPostureState.BALANCING
    sim.simulate_restart()


async def tool(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[dict[str, Any], list[str]]:
    """`nebi tools <argv>` the way `tools.main` runs it: the report on stdout, and the lines that it said on stderr."""
    try:
        await asyncio.to_thread(tools.main, list(argv), prog="nebi tools")
    except SystemExit as exit_:
        assert exit_.code in (0, None), exit_.code
    captured = capsys.readouterr()
    return json.loads(captured.out), captured.err.splitlines()


def tap_argv(tmp_path: Path, *extra: str) -> list[str]:
    return ["tap", "--duration", "1.2", "--output", str(tmp_path / "rec.jsonl"), *extra]


def unanswered(facts: dict[str, Any], **case: Any) -> str:
    """The warning of a session that nobody answered for, in the words of the latch of the test (seated: the latch says fold)."""
    return UNANSWERED.format(target=facts["target"], key=KEY, **(case or FOLDED))


# --- the question: what it says, its default from the latch, and Enter --------------------------------------------------------


def parsed(text: str) -> str | None:
    answer = posture.parse(text)
    return None if answer is None else answer.value


@pytest.mark.parametrize(
    ("text", "answer"),
    [
        ("seated", "seated"),
        ("standing", "standing"),
        ("  SEATED  ", "seated"),
        ("Standing\n", "standing"),
        ("se", "seated"),
        ("sea", "seated"),
        ("st", "standing"),
        ("stand", "standing"),
        ("s", None),  # it could be both
        ("", None),
        ("   ", None),
        ("sit", None),
        ("seatedd", None),
        ("yes", None),
    ],
)
def test_an_answer_is_seated_or_standing_or_the_start_of_either(text: str, answer: str | None) -> None:
    assert parsed(text) == answer


def default_of(nothing_of_the_user_is_used: Path, *, fold: bool | None, key: str = ROBOT) -> PostureDefault:
    """What the latch says of `key`: its entry, saved 2 h 5 min ago, or nothing at all."""
    if fold is not None:
        keep_latch(nothing_of_the_user_is_used, fold=fold, key=key)
    return posture_default(key)


def ask(default: PostureDefault, types: list[str]) -> tuple[PostureAnswer | None, list[str], list[str]]:
    """The answer, what was said, and what was asked, for a person who types `types` (an empty list: Ctrl-D)."""
    said: list[str] = []
    asked: list[str] = []
    lines = list(types)

    def read(prompt: str) -> str:
        asked.append(prompt)
        if not lines:
            raise EOFError
        return lines.pop(0)

    return posture.ask(default, read=read, tell=said.append), said, asked


@pytest.mark.parametrize(("fold", "answer"), [(True, PostureAnswer.SEATED), (False, PostureAnswer.STANDING)])
def test_the_question_offers_the_entry_of_the_latch_with_its_age_and_enter_keeps_it(
    nothing_of_the_user_is_used: Path, fold: bool, answer: PostureAnswer
) -> None:
    kept, said, asked = ask(default_of(nothing_of_the_user_is_used, fold=fold), [""])

    assert kept is answer
    assert said == [
        "Is Nebi seated or standing right now?",
        f"Pre-selected: {answer} (the last value nebi sent to 192.0.2.10, saved 2 h 5 min ago).",
    ]
    assert asked == [f"[nebi] seated or standing, or Enter for {answer}: "]


def test_what_the_person_types_replaces_the_entry_and_the_question_is_asked_once(nothing_of_the_user_is_used: Path) -> None:
    kept, _said, asked = ask(default_of(nothing_of_the_user_is_used, fold=True), ["standing"])

    assert kept is PostureAnswer.STANDING
    assert len(asked) == 1


def test_the_question_says_where_an_entry_that_is_another_robots_comes_from(nothing_of_the_user_is_used: Path) -> None:
    keep_latch(nothing_of_the_user_is_used, fold=False, key="192.0.2.20")  # nebi never sent anything to 192.0.2.10

    kept, said, _asked = ask(posture_default(ROBOT), [""])

    assert kept is PostureAnswer.STANDING
    assert said[1] == (
        "Pre-selected: standing (borrowed from the entry of 192.0.2.20, the latest one, saved 2 h 5 min ago, "
        "as there is none for 192.0.2.10)."
    )


def test_with_no_entry_to_pre_select_the_person_has_to_say_it_and_enter_asks_again(nothing_of_the_user_is_used: Path) -> None:
    kept, said, asked = ask(default_of(nothing_of_the_user_is_used, fold=None), ["", "seated"])

    assert kept is PostureAnswer.SEATED
    assert said == [
        "Is Nebi seated or standing right now?",
        "Nebi has no record of this robot to pre-select from, so say it: the first heartbeat carries your answer.",
        "Say seated or standing.",
    ]
    assert asked == ["[nebi] seated or standing: ", "[nebi] seated or standing: "]


def test_a_text_that_is_not_an_answer_is_said_so_and_asked_again_up_to_three_times(nothing_of_the_user_is_used: Path) -> None:
    default = default_of(nothing_of_the_user_is_used, fold=True)

    kept, said, asked = ask(default, ["maybe", "s", "standing"])
    assert kept is PostureAnswer.STANDING and len(asked) == 3
    assert said[2:] == ["'maybe' is not an answer: say seated or standing.", "'s' is not an answer: say seated or standing."]

    kept, _said, asked = ask(default, ["maybe", "perhaps", "no idea", "standing"])
    assert kept is None  # three that are not answers are no answer: the fourth is never asked for
    assert len(asked) == 3


def test_ctrl_d_is_no_answer(nothing_of_the_user_is_used: Path) -> None:
    kept, _said, asked = ask(default_of(nothing_of_the_user_is_used, fold=True), [])

    assert kept is None and len(asked) == 1


def test_the_flag_is_the_answer_and_nothing_is_asked_without_a_terminal(nothing_of_the_user_is_used: Path) -> None:
    keep_latch(nothing_of_the_user_is_used, fold=True, key=ROBOT)

    assert posture.choose("standing", host=ROBOT) is PostureAnswer.STANDING
    assert posture.choose(None, host=ROBOT) is None  # a test run has no terminal: it keeps the latch, and the command warns


def test_the_usual_address_of_a_flow_stands_for_a_host_that_is_not_given(
    person: Person, nothing_of_the_user_is_used: Path
) -> None:
    keep_latch(nothing_of_the_user_is_used, fold=True, key="192.168.7.1")  # the hotspot
    person.types = [""]

    assert posture.choose(None, host="", flow="softap") is PostureAnswer.SEATED
    person.types = [""]
    assert posture.choose(None, host="", flow="auto") is PostureAnswer.SEATED  # nothing is known of the address: the latest entry
    assert len(person.asked) == 2


# --- nebi tools status and nebi tools tap, on the simulator -----------------------------------------------------------------


def answered_line(facts: dict[str, Any], *, bit: int, answer: str) -> str:
    return (
        f"First heartbeat to {facts['target']}: bit 59 at {bit} ({'fold' if bit else 'stand'}), the answer of the person who "
        f"connected ({answer}), saved as the entry of {KEY}; {NEW_SESSION}"
    )


@pytest.mark.parametrize("which", ["status", "tap"])
@pytest.mark.parametrize(("fold", "bit", "answer"), [(True, 1, "seated"), (False, 0, "standing")])
async def test_on_a_terminal_the_tool_asks_pre_filled_from_the_latch_and_enter_keeps_it(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
    person: Person,
    tmp_path: Path,
    which: str,
    fold: bool,
    bit: int,
    answer: str,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=fold)
    changed_from_outside(on_the_simulator, folded=fold)
    person.types = [""]  # Enter

    report, stderr = await tool(capsys, *(["status"] if which == "status" else tap_argv(tmp_path)))

    assert stderr[:2] == [
        "[nebi] Is Nebi seated or standing right now?",
        f"[nebi] Pre-selected: {answer} (the last value nebi sent to {KEY}, saved 2 h 5 min ago).",
    ]
    assert person.asked == [f"[nebi] seated or standing, or Enter for {answer}: "]
    facts = report["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"], facts["latch_entry"]) == (bit, "answer", KEY)
    assert facts["line"] == answered_line(facts, bit=bit, answer=answer)
    assert f"[nebi] {facts['line']}" in stderr
    assert report["posture_warning"] is None and report["first_report_warning"] is None  # asked, and the robot is where it said
    assert entry_of(nothing_of_the_user_is_used)["stand_up_fold"] is fold


async def test_what_the_person_types_is_the_answer_and_not_the_entry(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
    person: Person,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=True)  # nebi last sent a fold
    changed_from_outside(on_the_simulator, folded=False)  # and the robot stands: a button stood it up
    person.types = ["standing"]

    report, _stderr = await tool(capsys, *tap_argv(tmp_path))

    facts = report["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"]) == (0, "answer")
    assert report["first_report_warning"] is None  # the person was right
    assert on_the_simulator.posture_state == RobotPostureState.BALANCING
    assert entry_of(nothing_of_the_user_is_used)["stand_up_fold"] is False  # and the latch is what nebi sent now


async def test_with_no_entry_to_pre_select_the_tool_says_so_and_waits_for_an_answer(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
    person: Person,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)  # a key, and no entry in the file that the test made
    person.types = ["", "seated"]

    report, stderr = await tool(capsys, "status")

    assert stderr[:3] == [
        "[nebi] Is Nebi seated or standing right now?",
        "[nebi] Nebi has no record of this robot to pre-select from, so say it: the first heartbeat carries your answer.",
        "[nebi] Say seated or standing.",
    ]
    assert person.asked == ["[nebi] seated or standing: "] * 2
    assert (report["first_heartbeat"]["bit_59"], report["first_heartbeat"]["latch_source"]) == (1, "answer")


async def test_ctrl_d_at_the_question_is_no_answer_and_the_tool_keeps_the_latch_and_warns(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
    person: Person,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=True)
    changed_from_outside(on_the_simulator, folded=True)
    person.types = []  # Ctrl-D

    report, stderr = await tool(capsys, "status")

    facts = report["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"]) == (1, "own")
    assert report["posture_warning"] == unanswered(facts)
    assert f"[nebi] warning: {unanswered(facts)}" in stderr


@pytest.mark.parametrize("which", ["status", "tap"])
async def test_the_flag_answers_and_nothing_is_asked_even_at_a_terminal(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
    person: Person,
    tmp_path: Path,
    which: str,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=False)  # the latch says standing
    changed_from_outside(on_the_simulator, folded=True)  # and the robot is folded: the person knows better

    argv = ["status"] if which == "status" else tap_argv(tmp_path)
    report, stderr = await tool(capsys, *argv, "--posture", "seated")

    assert person.asked == [] and not [line for line in stderr if "Is Nebi seated" in line]
    facts = report["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"]) == (1, "answer")
    assert facts["line"] == answered_line(facts, bit=1, answer="seated")
    assert report["posture_warning"] is None and report["first_report_warning"] is None
    assert [line for line in stderr if line.startswith("[nebi] warning: ")] == []
    assert on_the_simulator.posture_state == RobotPostureState.FOLDED  # not stood up by the latch
    assert entry_of(nothing_of_the_user_is_used)["stand_up_fold"] is True


@pytest.mark.parametrize("which", ["status", "tap"])
async def test_without_an_answer_and_without_a_terminal_the_tool_keeps_the_latch_and_warns_on_stderr_and_in_its_report(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    which: str,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=True)
    changed_from_outside(on_the_simulator, folded=True)  # folded, and nebi sent the fold: all agrees, and the tool still says it

    report, stderr = await tool(capsys, *(["status"] if which == "status" else tap_argv(tmp_path)))

    facts = report["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"]) == (1, "own")  # as before: the latch gave it
    expected = unanswered(facts)
    assert report["posture_warning"] == expected
    assert [line for line in stderr if "Nobody said" in line] == [f"[nebi] warning: {expected}"]  # once
    assert not [line for line in stderr if "Is Nebi seated" in line]  # and nothing was asked
    assert entry_of(nothing_of_the_user_is_used)["stand_up_fold"] is True  # nothing was saved: nobody answered


async def test_on_an_address_that_keeps_no_latch_the_warning_says_that_the_heartbeat_started_at_0(
    on_the_simulator: MockNebiRobot, capsys: pytest.CaptureFixture[str]
) -> None:
    report, stderr = await tool(capsys, "status")

    facts = report["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"]) == (0, "none")
    assert report["posture_warning"] == (
        f"Nobody said whether the robot is seated or standing, so the first heartbeat to {facts['target']} carried bit 59 at 0 "
        "(stand): no latch is kept for a loopback address or the simulator, so it starts at 0. If the robot is not standing now, "
        "that heartbeat may stand it up or fold it (not checked on an LZ100, https://github.com/mmaudet/nebi/issues/10). "
        + SAY_IT
    )
    assert f"[nebi] warning: {report['posture_warning']}" in stderr


@pytest.mark.parametrize(
    ("folded", "answer", "report_says", "bit", "meaning"),
    [
        pytest.param(True, "standing", "FOLDED", 0, "stand", id="the robot is folded, the answer is standing"),
        pytest.param(False, "seated", "BALANCING", 1, "fold", id="the robot stands, the answer is seated"),
    ],
)
async def test_a_wrong_answer_is_sent_and_the_warning_of_the_first_posture_report_says_so(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    folded: bool,
    answer: str,
    report_says: str,
    bit: int,
    meaning: str,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=folded)  # the latch was right, and the answer is not
    changed_from_outside(on_the_simulator, folded=folded)
    posture_before = on_the_simulator.posture_state

    report, stderr = await tool(capsys, *tap_argv(tmp_path), "--posture", answer)

    facts = report["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"]) == (bit, "answer")  # the wrong answer was sent, as it was given
    expected = (
        f"The first posture report of this session from {facts['target']} says {report_says}, but the heartbeats carried bit "
        f"59 at {bit} ({meaning}). Bit 59 was the answer of the person who connected ({answer}): the answer may have been "
        "wrong, or the robot may have changed since it was given. This warning changes no bit and sends nothing."
    )
    assert report["first_report_warning"] == expected
    assert [line for line in stderr if "The first posture report" in line] == [f"[nebi] warning: {expected}"]  # once
    assert report["posture_warning"] is None  # it was answered, wrongly
    assert on_the_simulator.posture_state == posture_before  # and it moved nothing: the first word of a robot is a baseline


async def test_nothing_under_a_temporary_home_is_written_whichever_way_the_tools_are_given_their_answer(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
    person: Person,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))  # where `~/.config/pynebi` would be, if a path of the user's were used
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=True)
    person.types = [""]

    await tool(capsys, *tap_argv(tmp_path))  # the question, answered by Enter
    await tool(capsys, "status", "--posture", "standing")  # the flag
    person.types = []
    await tool(capsys, "status")  # no answer: the warning

    assert sorted(home.rglob("*")) == []
    assert entry_of(nothing_of_the_user_is_used)["stand_up_fold"] is False  # the file of the test holds the last answer


def test_the_flag_takes_seated_or_standing_and_nothing_else(capsys: pytest.CaptureFixture[str]) -> None:
    parser = tools.build_parser()
    assert parser.parse_args(["tap", "--posture", "seated"]).posture == "seated"
    assert parser.parse_args(["status", "--posture", "standing"]).posture == "standing"
    assert parser.parse_args(["tap"]).posture is None and parser.parse_args(["status"]).posture is None
    with pytest.raises(SystemExit) as refused:
        parser.parse_args(["status", "--posture", "sitting"])
    assert refused.value.code == 2
    assert "invalid choice: 'sitting'" in capsys.readouterr().err


# --- a real terminal --------------------------------------------------------------------------------------------------------

DRIVER = """\
import json, sys
from nebi.client import AsyncNebiClient
from nebi_cli import tools

simulator = json.loads(sys.argv[1])


class OnTheSimulator(AsyncNebiClient):
    def __init__(self, **kwargs):
        super().__init__(**{**kwargs, **simulator})


tools.AsyncNebiClient = OnTheSimulator
tools.main(sys.argv[2:])
"""


async def test_on_a_pseudo_terminal_the_command_asks_on_stderr_reads_stdin_and_keeps_stdout_for_the_report(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, nothing_of_the_user_is_used: Path, tmp_path: Path
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=True)
    changed_from_outside(sim, folded=True)
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER)
    master, slave = pty.openpty()  # the terminal: the process has it as stdin and stderr, and a pipe for stdout
    try:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            str(driver),
            json.dumps(sim.client_kwargs()),
            *tap_argv(tmp_path),
            stdin=slave,
            stdout=asyncio.subprocess.PIPE,
            stderr=slave,
            env=os.environ | {"HOME": str(tmp_path), "PYNEBI_DISABLE_EXTENSIONS": "1"},
        )
    finally:
        os.close(slave)
    seen = b""
    try:
        async with asyncio.timeout(90):
            while b"Enter for seated: " not in seen:  # the prompt: everything that it says comes before it
                chunk = await asyncio.to_thread(os.read, master, 4096)
                assert chunk, "the process ended before it asked"
                seen += chunk
            os.write(master, b"\n")  # Enter
            stdout, _ = await process.communicate()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
        os.close(master)

    said = seen.decode().replace("\r\n", "\n")
    assert said.endswith(  # the terminal may have had other lines before (a warning of Python's own): the question is the last
        "[nebi] Is Nebi seated or standing right now?\n"
        f"[nebi] Pre-selected: seated (the last value nebi sent to {KEY}, saved 2 h 5 min ago).\n"
        "[nebi] seated or standing, or Enter for seated: "
    )
    assert process.returncode == 0
    report = json.loads(stdout)  # nothing of the question is on stdout
    facts = report["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"]) == (1, "answer")
    assert report["posture_warning"] is None
    assert sim.posture_state == RobotPostureState.FOLDED


# --- nebi up ----------------------------------------------------------------------------------------------------------------


@dataclass
class Daemon:
    """The daemon that `nebi up` talks to, as far as `nebi up` asks it: whether it has a session and to what, and the `connect`
    that it is sent. Nothing else of the CLI is faked: its own code chooses what to ask and what to send."""

    alive: bool = True
    up_to: str | None = None  # the target that the session is to (`SessionCommands.target`), if there is one
    config: dict[str, Any] = field(default_factory=dict)
    statuses: int = 0
    connects: list[dict[str, Any]] = field(default_factory=list)
    reply: dict[str, Any] = field(default_factory=lambda: {"ok": True, "result": {}})

    def call(self, _port: int, command: str, args: dict[str, Any], **_kw: Any) -> dict[str, Any]:
        if command == "status":
            self.statuses += 1
            return {"ok": True, "result": {"connected": self.up_to is not None, "target": self.up_to}}
        assert command == "connect", command
        self.connects.append(args)
        return self.reply

    def up(self, *argv: str) -> dict[str, Any]:
        return nebi_cli.cmd_up(build_parser().parse_args(["up", *argv]), 18999, [])


@pytest.fixture()
def daemon(monkeypatch: pytest.MonkeyPatch) -> Daemon:
    fake = Daemon()
    monkeypatch.setattr(nebi_cli, "load_config", lambda: dict(fake.config))
    monkeypatch.setattr(nebi_cli, "save_config", lambda saved: setattr(fake, "config", dict(saved)))
    monkeypatch.setattr(nebi_cli, "daemon_alive", lambda _port: fake.alive)
    monkeypatch.setattr(nebi_cli, "spawn_daemon", lambda _port: setattr(fake, "alive", True))
    monkeypatch.setattr(nebi_cli, "call", fake.call)
    return fake


def test_nebi_up_sends_the_flag_and_asks_nothing(daemon: Daemon, person: Person) -> None:
    assert daemon.up("--host", ROBOT, "--posture", "seated")["ok"]

    assert daemon.connects == [{"host": ROBOT, "posture": "seated"}]
    assert person.asked == [] and daemon.statuses == 0  # not even whether a session is up: the flag is what it is asked to send


def test_on_a_terminal_nebi_up_asks_pre_filled_from_the_latch_of_the_robot_and_sends_the_answer(
    daemon: Daemon, person: Person, nothing_of_the_user_is_used: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    keep_latch(nothing_of_the_user_is_used, fold=True, key=ROBOT)
    person.types = [""]

    assert daemon.up("--host", ROBOT)["ok"]

    assert daemon.connects == [{"host": ROBOT, "posture": "seated"}]
    assert capsys.readouterr().err.splitlines() == [
        "[nebi] Is Nebi seated or standing right now?",
        f"[nebi] Pre-selected: seated (the last value nebi sent to {ROBOT}, saved 2 h 5 min ago).",
    ]
    assert person.asked == ["[nebi] seated or standing, or Enter for seated: "]
    assert "posture" not in daemon.config.get("target", {})  # the answer is not saved: each connect asks


def test_what_the_person_types_is_what_nebi_up_sends(daemon: Daemon, person: Person, nothing_of_the_user_is_used: Path) -> None:
    keep_latch(nothing_of_the_user_is_used, fold=True, key=ROBOT)
    person.types = ["standing"]

    assert daemon.up("--host", ROBOT)["ok"]

    assert daemon.connects == [{"host": ROBOT, "posture": "standing"}]


def test_a_flow_is_looked_up_by_its_usual_address(daemon: Daemon, person: Person, nothing_of_the_user_is_used: Path) -> None:
    keep_latch(nothing_of_the_user_is_used, fold=True, key="192.168.123.1")  # the USB-C cable
    person.types = [""]

    assert daemon.up("--flow", "usb_ncm")["ok"]

    assert daemon.connects == [{"flow": "usb_ncm", "posture": "seated"}]


def test_a_person_who_gives_no_answer_gets_the_latch_and_the_warning_of_the_daemon(
    daemon: Daemon, person: Person, nothing_of_the_user_is_used: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    keep_latch(nothing_of_the_user_is_used, fold=True, key=ROBOT)
    person.types = []  # Ctrl-D
    daemon.reply = {
        "ok": True,
        "result": {"posture_warning": "the warning of the daemon"},
        "warnings": ["the warning of the daemon"],
    }

    env = daemon.up("--host", ROBOT)

    assert daemon.connects == [{"host": ROBOT}]
    assert env["warnings"] == ["the warning of the daemon"]
    assert capsys.readouterr().err.splitlines()[-1] == "[nebi] warning: the warning of the daemon"


def test_nebi_up_of_a_session_that_is_up_already_asks_nothing(daemon: Daemon, person: Person) -> None:
    daemon.up_to = f"host:{ROBOT}"
    person.types = ["seated"]

    assert daemon.up("--host", ROBOT)["ok"]

    assert daemon.connects == [{"host": ROBOT}] and person.asked == [] and daemon.statuses == 1


@pytest.mark.parametrize("argv", [["--host", ROBOT, "--reconnect"], ["--flow", "auto"], ["--host", "192.0.2.11"], ["--sim"]])
def test_nebi_up_asks_when_it_will_make_a_session_and_not_for_the_simulator(
    daemon: Daemon, person: Person, nothing_of_the_user_is_used: Path, argv: list[str]
) -> None:
    keep_latch(nothing_of_the_user_is_used, fold=True, key=ROBOT)
    daemon.up_to = f"host:{ROBOT}"  # a session to the first robot: `--reconnect` makes a new one, the other targets are others
    person.types = ["standing"]

    assert daemon.up(*argv)["ok"]

    asks = argv != ["--sim"]
    assert len(person.asked) == int(asks)
    assert daemon.connects[-1].get("posture") == ("standing" if asks else None)


def test_nebi_up_sim_sends_the_flag_when_it_is_given_and_asks_nothing_otherwise(daemon: Daemon, person: Person) -> None:
    assert daemon.up("--sim")["ok"]
    assert daemon.up("--sim", "--posture", "seated")["ok"]

    assert daemon.connects == [{"sim": True}, {"sim": True, "posture": "seated"}]
    assert person.asked == [] and daemon.statuses == 0


def test_a_bare_nebi_up_asks_for_the_saved_target(daemon: Daemon, person: Person, nothing_of_the_user_is_used: Path) -> None:
    keep_latch(nothing_of_the_user_is_used, fold=False, key=ROBOT)
    daemon.config = {"target": {"host": ROBOT}}
    person.types = [""]

    assert daemon.up()["ok"]

    assert daemon.connects == [{"host": ROBOT, "posture": "standing"}]


def test_without_a_terminal_nebi_up_sends_no_answer_and_says_the_warning_of_the_daemon_on_stderr(
    daemon: Daemon, capsys: pytest.CaptureFixture[str]
) -> None:
    daemon.reply = {"ok": True, "result": {"posture_warning": "Nobody said"}, "warnings": ["Nobody said"]}

    env = daemon.up("--host", ROBOT)  # a test run has no terminal

    assert daemon.connects == [{"host": ROBOT}] and daemon.statuses == 0
    assert env["warnings"] == ["Nobody said"] and env["result"]["posture_warning"] == "Nobody said"
    assert capsys.readouterr().err == "[nebi] warning: Nobody said\n"


def test_a_reply_without_a_warning_says_nothing_on_stderr(daemon: Daemon, capsys: pytest.CaptureFixture[str]) -> None:
    assert daemon.up("--host", ROBOT, "--posture", "seated")["ok"]

    assert capsys.readouterr().err == ""


def test_a_posture_that_is_neither_seated_nor_standing_is_a_usage_error() -> None:
    with pytest.raises(CliError) as refused:
        build_parser().parse_args(["up", "--host", ROBOT, "--posture", "sitting"])
    assert refused.value.code == "USAGE" and "invalid choice: 'sitting'" in refused.value.message


def ensure(daemon: Daemon, warnings: list[str]) -> None:
    daemon.alive = False  # the daemon is not running: the command that needs it starts it, and connects to the saved target
    nebi_cli.ensure_daemon(18999, warnings)


def test_the_nebi_up_that_another_command_makes_asks_at_a_terminal_and_sends_the_answer(
    daemon: Daemon, person: Person, nothing_of_the_user_is_used: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    keep_latch(nothing_of_the_user_is_used, fold=True, key=ROBOT)
    daemon.config = {"target": {"host": ROBOT}}
    person.types = [""]
    warnings: list[str] = []

    ensure(daemon, warnings)

    assert daemon.connects == [{"host": ROBOT, "posture": "seated"}]
    assert warnings == [f"Daemon was not running; auto-started it and connected to saved target {{'host': '{ROBOT}'}}."]
    assert "Pre-selected: seated" in capsys.readouterr().err


def test_without_a_terminal_the_nebi_up_that_another_command_makes_warns_in_its_reply_and_on_stderr(
    daemon: Daemon, capsys: pytest.CaptureFixture[str]
) -> None:
    daemon.config = {"target": {"host": ROBOT}}
    daemon.reply = {"ok": True, "result": {"posture_warning": "Nobody said"}}
    warnings: list[str] = []

    ensure(daemon, warnings)

    assert daemon.connects == [{"host": ROBOT}]
    assert warnings[1:] == ["Nobody said"]  # after the line that says that the daemon was started
    assert capsys.readouterr().err == "[nebi] warning: Nobody said\n"


def test_the_nebi_up_that_another_command_makes_for_the_simulator_asks_nothing(daemon: Daemon, person: Person) -> None:
    daemon.config = {"target": {"sim": True}}
    person.types = ["seated"]

    ensure(daemon, [])

    assert daemon.connects == [{"sim": True}] and person.asked == []


# --- the daemon's connect, on the simulator ---------------------------------------------------------------------------------


def reaches_the_simulator(monkeypatch: pytest.MonkeyPatch, runtime: Any) -> None:
    """A robot flow of the daemon that reaches the simulator of the test: only where the network would lead is replaced. The
    manager, its request, its client and the first heartbeat are the daemon's own."""
    manager = runtime.manager

    async def connect_named_flow(flow: str, body: Any) -> AsyncNebiClient:
        simulator = await manager.ensure_simulator_started()
        manager.active_flow = flow
        return await AsyncNebiClient.connect_flow(
            ConnectionFlow.SIMULATOR,
            simulator=simulator,
            auto_reconnect=body.auto_reconnect,
            on_stage=manager.record_stage,
            kept_stop=manager._kept_stop_note(),
            posture=body.posture_answer,
        )

    monkeypatch.setattr(manager, "_connect_named_flow", connect_named_flow)


@pytest.fixture()
def agent(monkeypatch: pytest.MonkeyPatch, nothing_of_the_user_is_used: Path) -> Iterator[Callable[..., dict[str, Any]]]:
    """`call(command, **args)`: a command sent to the daemon's own app, as the CLI sends it, and the envelope that comes back. The
    robot of the host that `connect` is given is the simulator of the test, and it has a latch key, as a robot's address has."""
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    app, runtime = create_agent_app(port=0)
    reaches_the_simulator(monkeypatch, runtime)
    with TestClient(app) as http:

        def call(command: str, **args: Any) -> dict[str, Any]:
            envelope: dict[str, Any] = http.post("/agent/call", json={"command": command, "args": args}).json()
            return envelope

        yield call


def test_the_daemon_connects_with_the_answer_and_saves_it_as_the_entry_of_the_robot(
    agent: Callable[..., dict[str, Any]], nothing_of_the_user_is_used: Path
) -> None:
    keep_latch(nothing_of_the_user_is_used, fold=True)  # nebi last sent a fold, and the person says that the robot stands

    reply = agent("connect", host=ROBOT, posture="standing")

    facts = reply["result"]["first_heartbeat"]
    assert reply["ok"] and (facts["bit_59"], facts["latch_source"]) == (0, "answer")
    assert reply["result"]["posture_warning"] is None and "warnings" not in reply
    assert entry_of(nothing_of_the_user_is_used)["stand_up_fold"] is False


def test_the_daemon_keeps_the_latch_and_warns_when_nobody_answered(
    agent: Callable[..., dict[str, Any]], nothing_of_the_user_is_used: Path
) -> None:
    keep_latch(nothing_of_the_user_is_used, fold=False)

    reply = agent("connect", host=ROBOT)

    facts = reply["result"]["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"]) == (0, "own")  # what the latch gave: standing
    expected = unanswered(facts, bit=0, meaning="stand", seated="standing")
    assert reply["result"]["posture_warning"] == expected and reply["warnings"] == [expected]
    assert entry_of(nothing_of_the_user_is_used)["stand_up_fold"] is False  # nothing was saved: nobody answered


def test_a_session_that_is_up_keeps_its_first_heartbeat_and_a_new_one_carries_the_answer(
    agent: Callable[..., dict[str, Any]], nothing_of_the_user_is_used: Path
) -> None:
    keep_latch(nothing_of_the_user_is_used, fold=False)
    agent("connect", host=ROBOT, posture="standing")

    ignored = agent("connect", host=ROBOT, posture="seated")  # the session is up: its first heartbeat was sent long ago
    renewed = agent("connect", host=ROBOT, posture="seated", reconnect=True)

    assert ignored["result"]["already_connected"] is True
    assert ignored["warnings"] == [
        f"--posture seated ignored: the session to host:{ROBOT} is up already, and its first heartbeat was sent. "
        "`nebi up --reconnect --posture ...` makes a new session that carries it."
    ]
    assert entry_of(nothing_of_the_user_is_used)["stand_up_fold"] is True  # the new session's answer, and not the ignored one's
    facts = renewed["result"]["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"]) == (1, "answer")
    assert renewed["result"]["already_connected"] is False and "warnings" not in renewed


def test_the_daemon_refuses_an_answer_that_is_neither_seated_nor_standing(agent: Callable[..., dict[str, Any]]) -> None:
    refused = agent("connect", host=ROBOT, posture="sitting")

    assert not refused["ok"] and refused["error"]["code"] == "BAD_ARGUMENT"
    assert refused["error"]["message"] == "`posture` is seated or standing, not 'sitting'."
    assert refused["error"]["hint"] == "nebi up --posture seated | standing"
    assert agent("status")["result"]["connected"] is False  # and it connected to nothing


def test_the_daemon_asks_nothing_of_the_simulator_and_warns_of_nothing() -> None:
    app, _runtime = create_agent_app(port=0)

    with TestClient(app) as http:
        reply = http.post("/agent/call", json={"command": "connect", "args": {"sim": True}}).json()

    assert reply["ok"] and reply["result"]["posture_warning"] is None and "warnings" not in reply


# --- what the spec, the guide and the README say ----------------------------------------------------------------------------


def test_the_spec_of_up_has_the_flag_and_says_what_it_does_without_it() -> None:
    up = spec.COMMANDS_BY_NAME["up"]
    flag = next(arg for arg in up.args if arg.name == "posture")

    assert flag.choices == ("seated", "standing")
    assert (
        "bit 59 (seated 1, standing 0)" in flag.help and "asks at a terminal" in flag.help and "Not asked for --sim" in flag.help
    )
    assert "nebi up --host 192.0.2.10 --posture seated" in " ".join(up.examples)
    for phrase in (
        "That first heartbeat carries the answer to `--posture` as bit 59 when there is one (`latch_source` is `answer`)",
        "`nebi up` asks at a terminal, pre-filled from the last value that nebi sent to this robot with its age",
        "without a terminal it keeps that value and says so in `warnings` and `posture_warning`, and on stderr",
        "The `nebi up` that other commands run on their own asks and warns the same way",
        "so `--posture` with no `--reconnect` is ignored, and says so",
        "`--sim` asks nothing and warns of nothing",
        "https://github.com/mmaudet/nebi/issues/10",
    ):
        assert phrase in up.notes, phrase


def test_the_overview_of_the_commands_says_that_three_of_them_take_the_flag() -> None:
    overview = " ".join(nebi_cli.overview_text().split())

    assert (
        "nebi up, nebi tools status and nebi tools tap take --posture seated|standing, and ask at a terminal without it"
        in overview
    )


def test_rule_9_of_the_guide_says_how_to_give_the_posture_and_what_happens_without_it() -> None:
    guide = " ".join(resources.files("nebi_cli").joinpath("GUIDE.md").read_text(encoding="utf-8").split())
    rule = guide[guide.index("9. Between two nebi sessions") : guide.index("10. Before ending")]

    for phrase in (
        "If a person can tell you whether the robot is seated or standing, pass it: `nebi up --posture seated` or "
        "`--posture standing` makes bit 59 of the first heartbeat that answer (`latch_source` is `answer`), and nebi saves it "
        "as the last value that it sent to this robot",
        "On a terminal, `nebi up` asks, pre-filled from that value and its age",
        "Without the flag and without a terminal, which is how you run it, nothing is asked and nothing is guessed: it keeps "
        "that value and says so in `warnings` and `posture_warning`, and so does the `nebi up` that another command runs when "
        "the daemon is not running",
        "A session that is up already keeps its first heartbeat (`--reconnect` makes a new one), and `--sim` asks nothing",
    ):
        assert phrase in rule, phrase


def test_the_readme_says_how_to_give_the_posture_and_what_happens_without_it() -> None:
    readme = " ".join((Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8").split())

    for phrase in (
        "`nebi up`, `nebi tools status` and `nebi tools tap` take `--posture seated` or `--posture standing`: bit 59 of the "
        "first heartbeat and of the joystick state is then your answer (seated 1, standing 0)",
        "the line on stderr says `the answer of the person who connected`",
        "nebi saves the answer as the last value that it sent to this robot, so that a reconnect of the same process starts "
        "from it",
        "Without the flag, on a terminal, each asks the same question on stderr, pre-filled from the latch with its age and "
        "where it comes from, and Enter keeps it",
        "Without the flag and without a terminal, which is how a script or an agent runs them, nothing is asked and nothing is "
        "guessed: they keep the latch as before and warn, on stderr and in the reply",
        "(`warnings` and `posture_warning` for `nebi up`, `posture_warning` in the report of the two tools)",
        "so `--posture` without `--reconnect` says that it is ignored",
        "`nebi up --sim` asks nothing, since the simulator is no robot, and `nebi setup-wifi` is not covered",
        "A wrong answer is not refused: the warning of the first posture report appears when it differs",
        "What an LZ100 does with the first heartbeat is not checked ([issue 10](https://github.com/mmaudet/nebi/issues/10))",
    ):
        assert phrase in readme, phrase
