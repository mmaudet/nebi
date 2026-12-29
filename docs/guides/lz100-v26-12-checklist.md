# Checking nebi on firmware V26.12

This fork has checked nebi on firmware V26.11.19.01 only, and according to open_ineb a robot that is updated to V26.12
cannot go back to V26.11. (assumption; nobody checked it, see the [protocol note](../protocol/firmware-v26-12.md)) This
page is for an owner whose robot already runs V26.12, and it is no reason to update one. It gives a check for each part
of nebi that V26.12 could break, with the command that runs it, what to look for and what it does to the robot. Reports
go to [issue 99][i99]. If your robot is still on V26.11 and you want it to stay there, read
[Staying on V26.11](#staying-on-v2611), at the end of this page.

Every step needs the robot, and every command prints JSON. What a command prints is read from nebi's code: nobody has
run these steps on V26.12, so a result below is what nebi expects, and a result that differs is what to report. Start
as in [Before you start](pairing-and-wifi.md#before-you-start). Steps 3 to 5 and the report need the connection of
step 2. Go on after a failure when you can, and report each step on its own. Watch the robot and keep a clear space
around it, as the [README](../../README.md) asks.

## 1. Pairing

```bash
nebi pair-ble --require-md-ts
```

- nebi finds the robot over Bluetooth and runs the encrypted MD-TS handshake with it. When it asks, hold the robot's
  button for 3 to 5 seconds ([With the command line](pairing-and-wifi.md#with-the-command-line)). `--require-md-ts`
  makes the command fail if the robot ignores the handshake, where it would otherwise go on without encryption.
- **Expect:** `"ok": true`, and `"md_ts_established": true` under `credentials`. An error has a `code`, and
  [When a step fails](pairing-and-wifi.md#when-a-step-fails) lists the usual ones.
- **Robot:** nothing moves or speaks. Only Bluetooth is used, and nebi sends the robot a Wi-Fi country code, `US`
  unless you add `--country-code`.
- **Source:** `_run_pair_ble` in `nebi_cli.tools`; `perform_md_ts_handshake`, `bootstrap_wifi_credentials` and
  `sync_country_code` in `nebi.ble`.

## 2. Connection

```bash
nebi setup-wifi --ssid "MyHomeWiFi"
nebi up --host 192.0.2.10               # use the lan_ip printed above
```

- `nebi setup-wifi` pairs again, sends your Wi-Fi to the robot, which needs it after every power-on, and connects to
  the robot over your network. Your computer's Wi-Fi drops meanwhile, which is expected
  ([The four steps](pairing-and-wifi.md#the-four-steps)). **Expect:** `"ok": true`, then under `provision` a `lan_ip`
  and `md_ts_active` true, and a `lan_ping` with an `rtt_ms`.
- `nebi up` opens the connection that steps 3 to 5 use. **Expect:** `"ok": true`, and under `result`: `connected` true,
  `stage` `connected` and `md_ts_active` true. A false `md_ts_active` means that the connection is not encrypted.
- **Robot:** nothing is asked to move or to speak. But a robot can stand up when nebi connects. The robot keeps the last
  value of the stand/fold latch that it received, from the Mondo app too, and nebi starts from the last value it sent to
  that robot, or from 0 when it has none saved. So on a first run, a robot that the Mondo app left folded can stand up.
- **Source:** `_run_setup_wifi` in `nebi_cli.tools`; `pair_ble_and_provision_home_wifi` in `nebi.onboarding`;
  `connect` in `nebi_cli.session_ops`; `_negotiate_security` in `nebi.client`; the module note of `nebi.latch`.

## 3. Telemetry

```bash
nebi state --full
nebi faults
```

- `nebi state --full` prints everything that nebi knows. **Expect** these topics in `topic_ts`, under `result`:
  `/status/robot/status` (the posture), `/status/pmu/osd_status` (the battery) and `/status/scheduler/status` (the
  mission and the mode). A value whose topic is missing is nebi's own default, and some look like readings: a battery
  of 88, the mission CAMERA, the mode MANUAL. Run it again after a few seconds if one is missing. `posture_name` reads
  `UNKNOWN` until the robot has reported one.
- `nebi faults` lists the active faults. A message that reads `Unknown fault` or `<area> fault`, followed by the code
  in hexadecimal, is a code that nebi's table lacks: report it.
- **Robot:** nothing moves or speaks.
- **Source:** `state` and `faults` in `nebi_cli.perceive_ops`; `apply_topic_message` in `nebi.telemetry`;
  `RobotTelemetrySnapshot` in `nebi.types`; `fault_summary` in `nebi.catalog.faults`.

## 4. Eyes

```bash
nebi eyes red --until-release
nebi eyes status
nebi eyes release
```

- Look at the robot's eyes after the first command: they should turn red and stay red until the last command gives
  them back, and the robot's own eyes then return. `nebi eyes status` reads `"mode": "color"` while nebi sends the
  colour, and `"mode": "firmware"` after the release. That says what nebi sends and not what the robot shows: only
  your eyes can.
- On V26.11.19.01 a held colour was steady on a seated robot and flickered on a standing one
  ([Eyes](lz100-v26-11.md#eyes)). Say which of the two yours was.
- **Robot:** only its eyes change, and nebi sends no motion command for them. But on V26.11.19.01 the robot once
  jumped on the spot as a run of colours ended, and once between two colours, for a cause that is not known
  ([Jumps and flips](lz100-v26-11.md#jumps-and-flips)). Give it room.
- **Source:** `eyes` in `nebi_cli.express_ops`; `eyes_status` and `set_color` in `nebi.domains.led`.

## 5. Voice

```bash
nebi say "Hello" --to robot --no-animate
```

- Listen for a voice from the robot's own speaker, and not from your computer. `--to robot` makes the command fail
  when the robot is not connected, where the default would play the voice on your computer. `--no-animate` leaves the
  eyes out.
- **Expect:** the voice from the robot, and `"to": "robot"` with a `frames_sent` above 0 under `result`.
  `"mode": "sound"` means that the voice engine failed and that nebi played one of the robot's own sounds instead.
- **Robot:** it speaks. For as long as it does and 3 seconds more, nebi holds an intercom session open, which turns
  the robot's microphone on.
- **Source:** `say` in `nebi_cli.voice_ops`; `Speaker` in `nebi.speaker`; the [glossary](../../GLOSSARY.md) (entry
  "Intercom").

## Report

```bash
nebi info
nebi down
```

`nebi info` prints what you report, and `nebi down` ends the connection. Neither moves the robot or makes it speak.
Comment on [issue 99][i99] with:

- the robot's model, LZ100 or LZ110, since the `model` field of `nebi info` is fixed text, and its exact firmware
  version: `version_rpc.firmware_version` in the reply, a version such as `V26.11.19.01`. Without a `version_rpc` the
  robot did not answer, and `firmware_version` can be nebi's own placeholder, `v1.4.2-x5`: say where you read the
  version instead;
- which nebi you ran: the commit of your clone of this fork, or the version that pip installed, which is upstream's
  code;
- for each step, whether it matched, the `code` and `message` of any error, and what you saw or heard for the eyes and
  the voice, with the robot seated or standing.

Leave out what names your robot and your home: the serial number (`nebi info` and `nebi state --full` print it), the
hotspot's name and the Bluetooth address (`nebi pair-ble` and `nebi setup-wifi` print them), your Wi-Fi's name, your
addresses, and the `identity_path` that `nebi pair-ble` prints, which is a path in your home folder. Quote the fields
named above and not whole replies, and never paste `identity.json`
([What nebi keeps](pairing-and-wifi.md#what-nebi-keeps)).

Source: `info` in `nebi_cli.perceive_ops`; `get_version` in `nebi.domains.system`; `RobotTelemetrySnapshot` in
`nebi.types`.

## Staying on V26.11

This section is for an owner whose robot runs V26.11 and who wants it to stay there, since according to open_ineb a
robot that is updated to V26.12 cannot go back ([protocol note](../protocol/firmware-v26-12.md)). It says how an update
reaches a robot, and what an owner can do now.

Each fact ends with its status and its source, as in the [protocol notes](../protocol/README.md#how-a-fact-is-written):
*code* is what nebi does, and *assumption* is what nobody checked. Everything from open_ineb is an assumption.
Its notes, read at commit 130d294, rest on the Mondo app's own code ([ota_api.md][ineb-ota]) and on update packages that
it read offline ([firmware_changelog.md][ineb-changelog]), and nobody here checked any of it on a robot. Its repository
has no licence, so nothing is copied from it.

- **The package comes from Mondo's cloud, through the app.** The Mondo app, signed in to a Mondo account, asks Mondo's
  cloud API for the latest package, `POST /app/v1/files/package/latest` on `global-api.mondorobotics.com`, and for a
  link to download it. The API refuses these calls without a signed-in account. (assumption;
  [ota_api.md, base URLs][ineb-ota-base], [section 2][ineb-ota-latest] and [section 3][ineb-ota-download])
- **The app pushes it to the robot.** The robot's `md_upgrade` service takes a package on port 8080, at
  `/v2/upgrades/{id}/upload`, and the notes describe the app sending it there over the robot's own hotspot,
  `192.168.7.1`. (assumption; [ota_api.md, section 4][ineb-ota-local], and for the port
  [x5_os_and_services.md, section 3][ineb-services]) So the app is how an official update is known to reach a robot.
  (assumption, from the facts above)
- **The port is not settled.** open_ineb says 8080 (assumption, as above), and nebi's own client for uploading a
  firmware defaults to 8088 (code, `OtaHttpClient` in `nebi.http.clients`). [Issue 10][i10], where the checks on the
  reference robot are collected, has no check of either.
- **What V26.12 needs.** V26.12 requires version 1.0.200 of the Mondo app. Its modules are encrypted, and opening them
  needs a key envelope that is specific to each robot and comes from Mondo's cloud. (assumption;
  [firmware_changelog.md, V26.12][ineb-v2612] and [ota_api.md, section 4][ineb-ota-local])
- **The boot script is described only as confirming the A/B slot.** `S99ota_update_check.sh` runs at every boot.
  open_ineb says that it runs `ota_tool -b`, which confirms the slot that the robot booted from, and that on V26.11 it
  first waits until the robot's Mondo services are up. None of the notes read here describes it as looking for an
  update. (assumption; [safe_custom_firmware_guide.md, section 1.2][ineb-slot],
  [x5_os_and_services.md, section 2][ineb-boot] and [firmware_changelog.md, V26.11.19.01][ineb-v2611])
- **The robot's own link to Mondo's cloud is the part that nobody checked.** The robot starts `md_gateway` with its
  other services, and open_ineb describes it as the link to Mondo's cloud over MQTT, next to the routing of local
  services. (assumption; [x5_os_and_services.md, section 3][ineb-services]) Nothing in the notes says whether an update
  can be started through it. So the app is the only path that they show, and nobody checked whether it is the only one.
- **nebi starts a firmware upload or an upgrade only when you ask it to.** The cockpit refuses a firmware upload unless
  you started it with `--allow-maintenance`, and `nebi pub` and `nebi req` refuse an upgrade request without `--force`.
  [`nebi-patch`](../../nebi-patch/README.md), a separate tool that is frozen in this fork, uploads a package when you
  run it. (code, `require_maintenance` in `nebi_cockpit.deps` and `DESTRUCTIVE_TOPICS` in `nebi_cli.system_ops`; the
  [cockpit README](../../nebi-cockpit/README.md#run) has the rest)
- **What an owner can do now: do not open the Mondo app where it can reach the robot.** open_ineb's guide tells its
  readers not to let the app upgrade a new robot before they know which firmware it shipped with, and not to install an
  official update before auditing it. (assumption; [safe_custom_firmware_guide.md, phase 0][ineb-phase0] and
  [the warning in section 1.4][ineb-14]) Where the app can reach the robot is not known either: the notes describe the
  push over the robot's hotspot and say nothing of a home network, so keep the app closed on a phone that is on the
  robot's hotspot, or on the network that the robot has joined. Whether the app asks before it installs an update is not
  in the notes.
- **Blocking the robot's internet access is not recommended yet.** Doing it on the router is meant to close the robot's
  own link to the cloud, but whether the robot, and nebi, still work with no internet access was not checked. The check
  is pending: steps 1 to 5 above (pairing, connection, telemetry, eyes and voice), on a real robot whose internet access
  is blocked on the router. Its result will be recorded on [issue 105][i105], and this advice will follow it.

[i99]: https://github.com/mmaudet/nebi/issues/99
[i105]: https://github.com/mmaudet/nebi/issues/105
[i10]: https://github.com/mmaudet/nebi/issues/10
[ineb-ota]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/ota_api.md
[ineb-ota-base]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/ota_api.md#base-urls
[ineb-ota-latest]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/ota_api.md#2-query-latest-firmware-package
[ineb-ota-download]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/ota_api.md#3-resolve-presigned-download-url
[ineb-ota-local]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/ota_api.md#4-device-bound-security-envelope--local-installation
[ineb-services]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/x5_os_and_services.md#3-on-robot-services--ipc-architecture
[ineb-boot]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/x5_os_and_services.md#2-boot--init-sequence-etcinitd
[ineb-slot]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/safe_custom_firmware_guide.md#12-what-ota_process-usrhobotbinota_tool-checks
[ineb-phase0]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/safe_custom_firmware_guide.md#phase-0-pre-flight-after-unboxing-zero-flash-risk
[ineb-14]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/safe_custom_firmware_guide.md#14-v26122261-u3-transition-package--sk3--full7--anti-rollback-efuse-lockdown
[ineb-changelog]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/firmware_changelog.md
[ineb-v2611]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/firmware_changelog.md#v26111901-u26-build-20261118-0158
[ineb-v2612]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/firmware_changelog.md#v26122261-u3%E8%BF%87%E6%B8%A1%E5%8C%85-released-2026-12-22-requires-mondo-app-v10200
