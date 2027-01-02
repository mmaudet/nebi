"""The question that a command asks at a terminal, and what it says when nobody answers: is Nebi seated or standing right now?

`nebi up`, `nebi tools status` and `nebi tools tap` open a session, and the first heartbeat of a session carries bit 59 (stand or
fold) before the robot has reported anything. Until a person said where the robot is, that bit came from the latch, the last value
that nebi sent to this robot, and a robot that the official app or a button had changed since was changed again by the connect
(the simulator does, and nobody checked an LZ100: https://github.com/mmaudet/nebi/issues/10).

So each of these commands takes `--posture seated|standing`. Without it, on a terminal, the command asks the same question on
stderr and reads the answer from stdin, pre-filled from the latch: the entry that the first heartbeat would carry, with its age
and where it comes from (`nebi.first_heartbeat.posture_default`). Enter keeps it. With no entry there is nothing to pre-fill,
and the person has to say it. Without the flag and without a terminal, which is how a script or an agent runs, nothing is asked
and nothing is guessed: the latch is kept as before, and the command warns on stderr and in its reply
(`nebi.first_heartbeat.warn_unanswered`). The built-in simulator is no robot: `nebi up --sim` asks nothing and warns of nothing.

The answer is bit 59 of the first heartbeat and of the joystick state, and it is saved as the entry of the robot when the robot
has a key (`nebi.latch.answered`). A wrong answer is not refused: the warning of the first posture report says it when the
report differs.

`nebi` imports this module on every call, so the library is imported by the functions that need it, when a question is asked.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nebi.first_heartbeat import FirstHeartbeat, PostureDefault
    from nebi.latch import PostureAnswer

QUESTION = "Is Nebi seated or standing right now?"
# How a command takes the answer, in the words of the warning of a session that had none.
SAY_IT = (
    "Give `--posture seated` or `--posture standing` to `nebi up`, `nebi tools status` or `nebi tools tap` to say it: each asks "
    "when it has a terminal."
)
TRIES = 3  # an answer that is not one, this many times, is no answer


def at_a_terminal() -> bool:
    """Whether a person can be asked: the question goes to stderr and the answer comes from stdin, and stdout stays the JSON."""
    return sys.stdin.isatty() and sys.stderr.isatty()


def read_line(prompt: str) -> str:
    """The answer of the person, typed after `prompt`: EOFError when stdin ends."""
    sys.stderr.write(prompt)
    sys.stderr.flush()
    line = sys.stdin.readline()
    if not line:
        raise EOFError
    return line


def say(line: str) -> None:
    print(f"[nebi] {line}", file=sys.stderr, flush=True)


def parse(text: str) -> PostureAnswer | None:
    """`seated` or `standing`, or the start of either that is not the start of the other (`s` is both), in any case. None for
    anything else, and for an empty text (which is the start of both)."""
    from nebi.latch import PostureAnswer

    word = text.strip().lower()
    found = [answer for answer in PostureAnswer if answer.value.startswith(word)]
    return found[0] if len(found) == 1 else None


def ask(
    default: PostureDefault,
    *,
    read: Callable[[str], str] | None = None,
    tell: Callable[[str], None] | None = None,
) -> PostureAnswer | None:
    """Ask the question and return the answer, or None when there is none: stdin ended, or `TRIES` answers were not answers.

    With an entry in `default`, it is said first, with where it comes from and how old it is, and Enter keeps it. With none,
    the person has to say it, and Enter asks again. `read` takes the prompt and gives what the person typed, and `tell` says a
    line: both are the terminal's, unless a test gives its own."""
    read = read or read_line
    tell = tell or say
    tell(QUESTION)
    if default.answer is None:
        tell("Nebi has no record of this robot to pre-select from, so say it: the first heartbeat carries your answer.")
        prompt = "[nebi] seated or standing: "
    else:
        tell(f"Pre-selected: {default.answer} ({default.words}).")
        prompt = f"[nebi] seated or standing, or Enter for {default.answer}: "
    for _ in range(TRIES):
        try:
            text = read(prompt)
        except EOFError:
            return None
        if not text.strip() and default.answer is not None:
            return default.answer
        if (answer := parse(text)) is not None:
            return answer
        tell(f"{text.strip()!r} is not an answer: say seated or standing." if text.strip() else "Say seated or standing.")
    return None


def warn(facts: FirstHeartbeat | None) -> str | None:
    """The warning of a session that opened with no answer, or None: there was one, or no heartbeat was sent. It is put in the log
    of the first heartbeat, where `shown_on_stderr` prints it, and returned for the reply of the command."""
    from nebi.first_heartbeat import warn_unanswered
    from nebi.latch import LatchSource

    if facts is None or facts.latch_source is LatchSource.ANSWER:
        return None
    return warn_unanswered(facts, say_it=SAY_IT)


def choose(flag: str | None, *, host: str, flow: str = "") -> PostureAnswer | None:
    """The answer for a command that is about to open a session to `host` (blank: not known yet, and `flow` says which way it
    looks for the robot): the flag when it was given, else what the person says at a terminal, else None. With None the command
    keeps the latch, and warns."""
    from nebi.first_heartbeat import posture_default
    from nebi.latch import PostureAnswer
    from nebi.types import usual_host

    if flag:
        return PostureAnswer(flag)
    if not at_a_terminal():
        return None
    return ask(posture_default(host.strip() or usual_host(flow)))
