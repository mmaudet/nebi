# Security policy

nebi (nebi, nebi-cockpit, nebi-cli) is an independent, unofficial project compatible with the Beni robot
(LZ110/LZ100). It is not affiliated with the robot's manufacturer.

## Reporting a vulnerability in nebi

Please **do not open a public issue** for security problems. Report them privately through GitHub's
**"Report a vulnerability"** button (private security advisory) on the project's repository:

<https://github.com/mmaudet/nebi/security/advisories/new>

Include the affected package and version, how to reproduce, and the impact you expect. Do not include real robot
serial numbers, identity keys, media tokens, Wi-Fi credentials or packet captures from someone else's device. We aim
to acknowledge reports within a week. This fork publishes no release: fixes land on its `main` branch.

## Vulnerabilities in the robot itself

Issues in the robot's own firmware, its mobile app or its cloud services are **not** nebi's to fix. Report them to
the robot's manufacturer through its official support / security contact. Please don't file them here, and don't
use nebi to exploit them on devices you don't own.

## Cockpit threat model

`nebi-cockpit serve` is a web server that drives a physical robot. Its defaults assume a single trusted user on
their own computer:

- **Binds `127.0.0.1` by default.** Only processes on the same machine can reach it.
- **Other machines need a token, however the cockpit was started.** The server cannot tell which address it was
  bound to, so the rule rests on who is calling: a request whose peer is not a loopback address, or is unknown (a server
  behind a Unix socket reports none), is refused with HTTP 403 unless a token is configured and presented. `nebi-cockpit
  serve --host <non-loopback address>` (e.g. `0.0.0.0`) and the agent daemon's `--host` generate one and print it at
  start. `PYNEBI_TOKEN` chooses it, and it is how to give one to an app started any other way (`uvicorn
  nebi_cockpit.app:create_app --factory --host 0.0.0.0`, a container). With no token, nothing but this machine is served,
  whatever the server binds. Present the token via the `X-Pynebi-Token` header, `?token=` or the `pynebi_token` cookie;
  once one is set, the page itself (`/`, `/static/*`) loads without it so it can pick the token up from its URL. The
  server's log masks the value of `?token=`.
- **Loopback peers are trusted.** Anything running on the same machine (the `nebi` CLI, local helpers, other local
  users and processes) can control the robot without a token. Don't run the cockpit on a shared multi-user host.
  A reverse proxy on the same machine connects from loopback whoever its callers are, so a request that carries
  `X-Forwarded-For`, `X-Real-IP` or `Forwarded` is never treated as local and needs the token like any other
  machine's. A proxy or tunnel that adds none of these (an SSH tunnel, for one) looks like a local process: only
  forward what you have authenticated yourself.
- **Browser protections always apply.** Host-header checks block DNS rebinding; Origin/Referer checks block
  cross-site WebSocket hijacking and CSRF from other web pages you visit.
- **Plain HTTP.** The cockpit doesn't terminate TLS: anyone who can observe the network can read the token and the
  video. **Never expose the cockpit to untrusted networks or the internet.** For remote access, use an SSH tunnel or
  a VPN to a loopback-bound cockpit.
- **Robot link.** The robot's local protocols are whatever its firmware provides. nebi stores its pairing identity in
  your home directory (`~/.config/pynebi/identity.json`). From the same directory it reads two files that only you can
  make: `wifi.json`, with your Wi-Fi password, and `media_token`. Protect all three like passwords.

Physical safety isn't a security boundary: anyone who can reach the cockpit or the agent API can make the robot
move. Supervise it.
