# Changelog

This file lists what the fork [mmaudet/nebi](https://github.com/mmaudet/nebi) changes from
[lukaville/nebi](https://github.com/lukaville/nebi). Upstream has no changelog at b0b73b3, the commit the fork starts
from. Section 4(b) of the Apache License 2.0 asks that modified files carry a notice that they were changed; this file
records the fork's changes, next to the git history. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the fork publishes nothing to PyPI, so nothing below is a
release.

## Fork changes since upstream b0b73b3

### Added

- A banner under the README title: this is a maintained fork of lukaville/nebi, it publishes nothing to PyPI, and its
  reference robot is an LZ100 on firmware V26.11.19.01.
- `CHANGELOG.md`, this file.
- `CLAUDE.md` and `docs/agents/` (issue tracker, triage labels, domain docs): the instructions for coding agents.
- `GLOSSARY.md`, the words of the protocol and of the code, and `docs/adr/0001-maintained-fork.md`, the decisions that
  make this a maintained fork.
- `docs/upstream.md`: the log of the contacts with upstream and of the follow-ups planned.
- A line in the READMEs of nebi-ai, nebi-voice and nebi-patch saying that the package is frozen in this fork.

### Changed

- `SECURITY.md`: vulnerabilities are reported through this repository's private vulnerability reporting, in place of the
  placeholder URL.
- `.github/workflows/publish.yml`: both jobs run only in lukaville/nebi, since the fork publishes nothing.

### Fixed

- nebi-lib: `speech_beats` in `tts_system.py` calls `np.max()`, so that mypy passes with numpy 2.5 (#2).
