# nebi

mmaudet/nebi is a maintained fork of lukaville/nebi, a Python monorepo that controls the Beni robot over the LAN. Before touching nebi-ai, nebi-voice or nebi-patch, which are frozen (security fixes only), read `docs/adr/0001-maintained-fork.md`.

## Conventions

- Write code, comments, docs, issues, PRs and commit messages in English.
- The check is `scripts/dev-setup.sh` once, then `scripts/check.sh`. Run it before calling a change done.
- Commit the fork's own files (banner, changelog, agent docs, glossary, ADRs, upstream log) apart from code fixes, so that every code fix still applies to upstream's main.
- A claim about how the robot behaves cites issue #10 (real-robot checks) or Mondo Robotics' public reference, [Beni-SDK](https://github.com/Mondo-Robotics/Beni-SDK). Link to that reference and never copy its text: it is all rights reserved.
- Open PRs on `mmaudet/nebi` only: `gh pr create --repo mmaudet/nebi --base main`. Agents never open, comment on or label anything on `lukaville/nebi`; `docs/upstream.md` logs the contacts with it.
- The fork publishes nothing to PyPI.

## Agent skills

### Issue tracker

Issues and specs live in GitHub Issues on `mmaudet/nebi`, managed with the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The five canonical roles use the default label names: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and one `docs/adr/` at the repo root. See `docs/agents/domain.md`.
