# Pairing the robot and joining your Wi-Fi

This page takes a robot from the box to a cockpit connected over your home Wi-Fi. It also says what survives a
power-off, which files nebi keeps on your computer and what to do when a step fails.

A fact about the robot names its source: a check on an LZ100 (firmware V26.11.19.01, [issue 10][]), or the word
*assumption* when nobody checked. The code of nebi is the source for what nebi does. What a message or a hint of nebi
says about the robot is what nebi expects of it, so an assumption too.

A command marked **needs a robot** talks to a real robot over Bluetooth or the network. The other commands run on the
simulator.

## Before you start

- The robot is charged, switched on and close to your computer.
- The official phone app is closed. Assumption, from the [nebi-lib README](../../nebi-lib/README.md) (section "Pair a
  Retail Nebi over Bluetooth LE"): the robot shows up on Bluetooth again only once the app has let go of it.
- You know the name and the password of your Wi-Fi.

## The four steps

1. **Pair over Bluetooth.** nebi finds the robot (its Bluetooth name starts with `Beni-` or `BeniLite-`) and opens an
   encrypted link. If the robot does not know your computer yet, it waits for its button: hold it for 3 to 5 seconds,
   until it chimes.
2. **Reach the hotspot.** The robot has a Wi-Fi hotspot of its own, which the code and the
   [glossary](../../GLOSSARY.md) call SoftAP. Its name and password come back over Bluetooth. nebi puts your computer
   on it (`192.168.7.1`) for as long as it takes to send your Wi-Fi. Your computer's Wi-Fi drops meanwhile. This is
   expected.
3. **Send your Wi-Fi.** nebi hands your Wi-Fi name and password to the robot over the hotspot, then puts your computer
   back on your Wi-Fi. The robot leaves its hotspot and joins your network.
4. **Connect over the LAN.** nebi looks for the robot's new address on your network, retrying for up to 30 seconds,
   and opens the control link there.

Source: `pair_ble_and_provision_home_wifi` in `nebi.onboarding`, and the `Beni-` name in `nebi.ble`. What the robot does
at each step, the chime included, is an assumption from there: [issue 10][] does not record it. So is the note of the
`nebi.md_ts` module, which says that one button hold authorizes your computer for good, over Bluetooth, the hotspot and
the home Wi-Fi. Nobody checked whether that holds across a power-off.

## With the command line

```bash
nebi setup-wifi --ssid "MyHomeWiFi"     # needs a robot
```

nebi asks for the Wi-Fi password without showing it, unless it is saved in `wifi.json` (see below). A password typed
after `--password` would stay in your shell history. When nebi prints `>>> ACTION REQUIRED: Hold Nebi's physical button
for 3-5 seconds until it chimes to authorize nebi... <<<`, hold the button. It waits 35 seconds by default
(`--wait-button-sec`). The command ends with a JSON result: `"ok": true` and, under `provision`, the robot's address as
`lan_ip`. The robot's hotspot password is not printed unless you add `--show-secrets`. Connect to the address:

```bash
nebi up --host 192.0.2.10               # needs a robot; use the lan_ip printed above
```

`nebi setup-wifi --help` lists the other options. Two matter often: `--open-network` for a Wi-Fi with no password, and
`--no-os-wifi-switch` if you join the robot's hotspot yourself (or a second Wi-Fi adapter already holds it).

nebi can move your computer between networks by itself on macOS (`networksetup`) and Linux (`nmcli`). Elsewhere it says
`OS_WIFI_UNSUPPORTED` and you join the hotspot yourself. On macOS the password is on the command line of `networksetup`
for a few seconds, where other users of the same computer can see it. Source: `join_os_wifi` in `nebi.network.wifi`.

## With the cockpit

```bash
nebi-cockpit serve                      # then open http://127.0.0.1:8000; connecting needs a robot
```

Click the chip at the top of the page ("Connection: how this computer reaches Nebi"). In the dialog:

1. Choose **Wake up over Bluetooth and connect to Home Wi-Fi**.
2. Type **Your Wi-Fi name** and **Wi-Fi password**, then click **Wake up & connect**.
3. When the dialog says "Hold Nebi's button for 3–5 seconds to approve pairing", hold the button.
4. **Connection progress & log** shows the steps: Find, Button, Config, Control link, Data bus, Live.

The page pre-fills your Wi-Fi name from the network your computer is on. It does not store the password in the
browser. Source: the connection dialog (`static/index.html`, `static/js/connection.js`) and `FLOWS` in
`nebi_cockpit.routes_system`.

## The other ways in

Each way has a menu entry in the cockpit and a command.

- **Home Wi-Fi**: the robot is already on your network. `nebi up --flow lan_sta` searches for it, `nebi up --host
  192.0.2.10` goes straight to an address. In the cockpit, leave "Robot IP address (optional)" empty or click
  "Find robots". Needs a robot.
- **Nebi's hotspot**: your computer is on the robot's hotspot (its name starts with `Beni-`), which has no internet.
  `nebi up --host 192.168.7.1`. Needs a robot.
- **Hotspot via Bluetooth**: pair, read the hotspot name and password, and optionally move your computer onto the
  hotspot (the switch "Switch this computer's Wi-Fi to Nebi's hotspot automatically"). "Get hotspot password only"
  just shows them. On the command line, `nebi pair-ble --show-secrets` prints them (needs a robot).
- **USB-C cable**: a data cable, not a charge-only one. `nebi up --host 192.168.123.1`. The code warns that some robots
  and firmware versions only charge over USB-C. Needs a robot.
- **Simulator**: no robot at all. `nebi up --sim`, or `nebi-cockpit serve --sim`, or the **Simulator** entry.

```bash
nebi up --sim                           # starts the simulator and connects to it
nebi state                              # prints what the simulated robot reports
nebi down                               # stops motion; see below for the background process
```

`nebi down` stops the motion and answers `"stopped": false`: the background process that `nebi up` started keeps
running. This is a known defect ([issue 65][]). To end the process, use its id, which is in `daemon.pid` in the cache
folder: `kill "$(cat ~/.cache/pynebi/daemon.pid)"`, unless `NEBI_CACHE_DIR` moved it.

Source: `nebi up --help`, `nebi discover --help`, `nebi down --help` and the flows in `nebi.flows`.

## What survives a power-off

- **Lost: the robot's link to your Wi-Fi.** After a restart the robot is back on its own hotspot, not on the network it
  used before (checked on an LZ100, V26.11.19.01, 2026-12-20, [issue 10][]). nebi's own hint adds that it then only
  listens on Bluetooth (`AFTER_BOOT_HINT` in `nebi.flows`). So after every power-on, send your Wi-Fi again: run
  `nebi setup-wifi`, or choose **Wake up over Bluetooth and connect to Home Wi-Fi** in the cockpit.
- **Sent again by one command, if you save it.** With a `wifi.json` (below), `nebi setup-wifi` needs no option: it reads
  the network from the file. Without the file it uses the Wi-Fi your computer is on and asks for the password.
- **Kept on your computer:** `identity.json`, `wifi.json`, `agent.json` and the others in the next section.

nebi only reads `wifi.json`. No command writes it, and nothing in nebi writes your Wi-Fi password anywhere else.
Create the file yourself (a double quote or a backslash in the password must be escaped as JSON does):

```bash
mkdir -p ~/.config/pynebi
cat > ~/.config/pynebi/wifi.json <<'EOF'
{"ssid": "MyHomeWiFi", "password": "your-wifi-password"}
EOF
chmod 600 ~/.config/pynebi/wifi.json
```

Source: `_saved_wifi` and `_run_setup_wifi` in `nebi_cli.tools`.

## What nebi keeps

All in `~/.config/pynebi/`, except the last two entries. Protect the first three like passwords
([SECURITY.md](../../SECURITY.md)); [CONTRIBUTING](../../CONTRIBUTING.md) lists what never goes into a commit.

- `identity.json`: your computer's private key and the robots it has paired with (their public keys, Bluetooth addresses
  and hotspot names). nebi creates it the first time it needs it, with mode 600 in a folder with mode 700. It is the key
  the robot authorized, so whoever copies it can control the robot over Bluetooth, the hotspot and the LAN without the
  button (deduced from the note of `nebi.md_ts`). Never paste it into an issue. `PYNEBI_IDENTITY_PATH` moves it.
- `wifi.json`: your Wi-Fi name and password in clear text, if you created it. It opens your home network.
- `media_token`: the token of the robot's media server (port 8084), if you created it. It opens the photos and videos
  stored on the robot. nebi does not ship it. Assumption, from the
  [nebi-lib README](../../nebi-lib/README.md#media-gallery-access): the same token works on every retail robot.
  `PYNEBI_MEDIA_TOKEN` replaces the file.
- `stand_fold_latch.json`: the last stand or fold command sent to each robot address, so that a reconnection does not
  stand a folded robot up. Nothing secret. Not written for the simulator. `PYNEBI_LATCH_FILE` moves it.
- `agent.json`: the last target of `nebi up`, which `nebi up` without an option reuses. The simulator counts as one:
  after `nebi up --sim`, give the robot's address again. Nothing secret. `NEBI_CONFIG` moves it.
- `faces.json` and `memory.json`: what `nebi meet <name>` and `nebi note` learned, often about people. A face is kept as
  a name and lists of numbers, without a picture. `nebi meet <name> --forget` and `nebi note --forget <id>` delete them.
- `~/.cache/pynebi/`: the log of the background process, its process id (`daemon.pid`), the pictures of `nebi look`
  (`snapshots/`), the recordings of `nebi listen` (`audio/`), the files fetched with `nebi media get` (`media/`) and the
  models that recognise a face (`models/`). The pictures and the sound come from your home, and nebi never deletes them.
  `NEBI_CACHE_DIR` moves all of it but the models.
- The packages that are frozen in this fork have their own places: `~/.cache/nebi-voice/` for the voice model of
  nebi-voice, and `~/.nebi-ai/` for the settings, the conversations and the memories of nebi-ai.

Source, for the code that writes files: `nebi.md_ts.identity`, `nebi.latch`, and in `nebi_cli`: `settings`, `cli`,
`pet_ops`, `perceive_ops`, `voice_ops` and `camera_ops`.

## When a step fails

### The robot is not found over Bluetooth

- **You see:** `BLE_DEVICE_NOT_FOUND` ("No Nebi robot BLE advertisement (`0000FFF0`) found nearby") or
  `BLE_CONNECT_FAILED`.
- **Cause:** the robot is off or too far, a phone app still holds it, or Bluetooth is off or not allowed for the program
  that runs nebi.
- **Fix:** switch the robot on, close the official app on every phone nearby, check Bluetooth and its permission for
  your terminal, move closer, run the command again. `nebi pair-ble` is the shortest test (needs a robot).
- **Source:** the hints of these two codes in `nebi.ble`.

### The button does nothing, or pairing times out

- **You see:** `BLE_AUTH_REQUIRED` ("Timed out waiting for the 3-5 second physical button press on Nebi"),
  `BLE_AUTH_BUSY`, `BLE_HANDSHAKE_REJECTED`, or `ZENOH_AUTH_REQUIRED` when connecting over the network.
- **Cause:** nobody held the button while nebi waited (35 seconds for `nebi setup-wifi` and `nebi pair-ble`), another
  phone is pairing at the same time, or the robot does not know the identity in `identity.json` (for example after you
  replaced the file).
- **Fix:** run the command again and hold the button for 3 to 5 seconds, until the chime, as soon as the prompt shows.
  For `BLE_AUTH_BUSY`, close the official app on nearby phones and wait a few seconds. For `ZENOH_AUTH_REQUIRED`, run
  `nebi pair-ble` once (needs a robot).
- **Source:** the hints of these codes in `nebi.ble` and `nebi.transport.zenoh_security`.

### The robot refuses your Wi-Fi

- **You see:** `WIFI_PROVISION_WRONG_KEY`, `WIFI_PROVISION_FAILED` or `WIFI_PROVISION_STAGE_REJECTED`.
- **Cause:** a wrong password (the robot goes back to its hotspot by itself); a network the robot's radio does not see
  (`NETWORK_NOT_FOUND`); a router that gave no address (`DHCP_TIMEOUT`); or details the robot rejected (nebi's hint: the
  name must be 1 to 32 bytes, the password 8 to 63 characters).
- **Fix:** type the password again. For `NETWORK_NOT_FOUND`, move the robot closer to the router and check the router's
  2.4 GHz and 5 GHz settings (which bands an LZ100 supports is not recorded). If your computer is left on the robot's
  hotspot, join your own Wi-Fi by hand: nebi puts it back on a best-effort basis.
- **Source:** `provision_home_wifi` in `nebi.domains.wifi` and `_restore_host_wifi` in `nebi.onboarding`. Assumption for
  what the robot does: nobody tried these failures on an LZ100.

### The robot does not show up on your network

- **You see:** `LAN_ROBOT_NOT_FOUND`, `NO_ROBOT_FOUND`, or `UCP_HANDSHAKE_TIMEOUT` on the Home Wi-Fi entry.
- **Cause:** most often the robot was switched off and on since you sent your Wi-Fi: it is back on its hotspot
  ([issue 10][]). Otherwise your computer and the robot are not on the same network: nebi's hint asks for the same
  subnet and for the ports 9007 (UDP) and 8010 (TCP).
- **Fix:** send your Wi-Fi again (`nebi setup-wifi`, or **Wake up over Bluetooth and connect to Home Wi-Fi**), then
  connect. `nebi discover --deep` lists what answers on USB-C, the LAN, the hotspot and Bluetooth, and **Find robots**
  does the same in the cockpit (needs a robot). The router may give the robot a new address: search instead of
  typing one.
- **Source:** the hints in `nebi.flows` (`troubleshooting_hint`) and `nebi.client`.

### nebi complains about a key or about identity.json

- **You see:** `IDENTITY_CORRUPT`, or `BLE_ROBOT_KEY_CHANGED`.
- **Cause:** for `IDENTITY_CORRUPT`, the file cannot be read. For `BLE_ROBOT_KEY_CHANGED`, the robot shows another key
  than the one recorded at the first pairing: the robot was reset or replaced, or something pretends to be it.
- **Fix:** for `IDENTITY_CORRUPT`, nebi leaves the file as it is and saves a copy next to it
  (`identity.json.corrupt-<date and time>`): restore a backup, or delete the file to get a new identity, then pair again
  with the button. For `BLE_ROBOT_KEY_CHANGED`, nothing in the command line or the cockpit accepts the new key. If you
  trust the robot, move `identity.json` away and pair again: with no record, nebi trusts the first key it sees.
- **Source:** `MdTsIdentityStore` in `nebi.md_ts.identity` and `_check_robot_key` in `nebi.ble`. The remedy for
  `BLE_ROBOT_KEY_CHANGED` is read from that code and was not tried on a robot.

[issue 10]: https://github.com/mmaudet/nebi/issues/10
[issue 65]: https://github.com/mmaudet/nebi/issues/65
