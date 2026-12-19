---
status: accepted
date: 2026-12-19
---

# mmaudet/nebi is a maintained fork of lukaville/nebi

Upstream's last commit is from 2026-11-21, and the offer to co-maintain it, made on 2026-12-19 (see
[docs/upstream.md](../upstream.md)), has no answer yet. So mmaudet/nebi is kept as a maintained fork while the offer
waits for an answer, with the decisions below.

## Decisions

- **Maintained**: nebi-lib, nebi-cockpit and nebi-cli.
- **Frozen**: nebi-ai, nebi-voice and nebi-patch get security fixes only. Their READMEs say so.
- **No PyPI**: the fork publishes nothing. The PyPI projects, and the trusted publishing that feeds them, are upstream's
  (CONTRIBUTING.md, "Releasing"), and the offer asks for ownership of them, nebi-ai's apart.
- **Protocol reference**: Mondo Robotics documents the robot's protocol in its public
  [Beni-SDK](https://github.com/Mondo-Robotics/Beni-SDK) repository, for example in its
  [protocol reference](https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md), under the
  notice "All rights reserved". nebi cites that documentation with links and never copies it.
- **Reverse engineering** serves interoperability only. What it finds is kept as facts: what was observed, on which robot
  and firmware, recorded in issue #10, in tests and in code comments, and never as copies of Mondo's text, firmware
  images, vendor app packages or packet captures (CONTRIBUTING.md, "Never commit").

## Consequences

- A tag pushed to the fork starts no publish job: both jobs of `.github/workflows/publish.yml` run only in
  lukaville/nebi.
- The fork's own files (banner, changelog, agent docs, glossary, ADRs, upstream log) are committed apart from code fixes,
  so that every code fix still applies to upstream's main as it is, and can be sent there as a pull request.
- `CHANGELOG.md` lists what the fork changes, as the Apache License 2.0 asks of modified files (section 4(b)).
- A claim about how the robot behaves cites issue #10 or Mondo's reference.
