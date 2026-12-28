# Checking nebi on firmware V26.12

This fork has checked nebi on firmware V26.11.19.01 only, and according to open_ineb a robot that is updated to V26.12
cannot go back to V26.11. (assumption; nobody checked it, see the [protocol note](../protocol/firmware-v26-12.md)) This
page is for an owner whose robot already runs V26.12, and it is no reason to update one. It gives a check for each part
of nebi that V26.12 could break, with the command that runs it, what to look for and what it does to the robot. Reports
go to [issue 99][i99].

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

[i99]: https://github.com/mmaudet/nebi/issues/99
