# Troubleshooting

By symptom. Each entry gives the cause, the fix and the source. A source is a check on a robot with its date (an LZ100
on firmware V26.11.19.01, [issue 10][i10]), Mondo's public reference, or the code of nebi. *Assumption* marks what
nobody checked. The commands below run on the simulator as well as on a robot. What is particular to the LZ100 is in
[The LZ100 on firmware V26.11](lz100-v26-11.md).

## The robot is not found

- **You see:** `NO_ROBOT_FOUND`, `LAN_ROBOT_NOT_FOUND` or `UCP_HANDSHAKE_TIMEOUT`. Or, after **Find robots** in the
  connection dialog of the cockpit: "No robot found. If Nebi was just switched on, use “Wake up over Bluetooth and
  connect to Home Wi-Fi”."
- **Cause:** one of these.
  1. The robot was switched off and on since you last sent it your Wi-Fi: it is back on its own hotspot.
  2. Bluetooth, the button or your Wi-Fi details are at fault.
  3. Another client holds the robot. Assumption, from the [glossary](../../GLOSSARY.md) (entry "Cockpit"): its control
     link takes a single client. Whether Mondo's app counts as one was not checked.
- **Fix:** for 1, send your Wi-Fi again, as in
  [What survives a power-off](pairing-and-wifi.md#what-survives-a-power-off). For 2, follow
  [When a step fails](pairing-and-wifi.md#when-a-step-fails). For 3, close the other cockpit and any other `nebi up`
  first.
- **Source:** cause 1 is observed (LZ100 V26.11.19.01, 2026-12-20, [issue 10][i10]). The messages come from
  `nebi.flows`, `nebi.client` and `connection.js` in `nebi-cockpit`.

## The album is refused

- **You see:** an error in the Media tab or from `nebi media ls`, or no files.
- **Cause and fix, by code:**
  - `MEDIA_TOKEN_MISSING`: nebi does not ship the token of the robot's media server. Put it in
    `~/.config/pynebi/media_token` (mode 600), or set `PYNEBI_MEDIA_TOKEN`.
  - `MEDIA_AUTH_REQUIRED`: the robot rejected the token, which is wrong or was changed by the firmware.
    `details.token.matches_retail_firmware` in the error says whether it matches the digest nebi knows.
  - `MEDIA_UNREACHABLE`: nothing answers on the media server (HTTPS, port 8084). The robot must be powered, on your
    network and connected in the cockpit: a link over Bluetooth only has no media access.
  - `MEDIA_NOT_FOUND`: list the files again, because their ids change after a format. `MEDIA_STORAGE_BUSY`: the storage
    is being mounted, scanned or formatted, so retry in a few seconds.
  - Format and delete answer 403 `MAINTENANCE_DISABLED` unless the cockpit starts with
    `nebi-cockpit serve --allow-maintenance`. The page then asks you to type `FORMAT` or `DELETE`. `nebi media rm <id>`
    deletes one file and does not look at the option.
- **Source:** the hints in `nebi.http.media_support`, and the section "Media gallery access" of the
  [nebi-lib README](../../nebi-lib/README.md#media-gallery-access). The option is that of ticket [#21][i21]. Whether
  the media server answers on V26.11 as it did on V26.10.28 was not checked ([issue 10][i10]).

## Jumps do nothing

- **You see:** you click Jump or a flip, or run `nebi jump`, and the robot does not jump. A jump has no answer of its
  own, so nothing says why. (documented, [camera modes][guide])
- **Cause:** one of these. `nebi state` shows most of them.
  1. The cockpit asks twice: the first click on Jump or on a flip only arms it for 2 seconds, and the second click sends
     it. The A button of a gamepad asks twice too. The HTTP API wants `"confirm": true` and answers `CONFIRM_REQUIRED`
     without it. The keyboard has no jump shortcut. (code, `drive.js` and `routes_motion.py` in `nebi-cockpit`;
     tickets [#17][i17] and [#18][i18])
  2. The robot is not standing (`standing` is false), is paused by the emergency stop (`is_paused` is true), or is not
     in the camera mission, Manual or Spotlight. The reference asks for these checks before a motion command. The cockpit
     makes none of them but the one for the pause: nebi-lib refuses a jump while its emergency stop holds, with
     `ROBOT_PAUSED`, and the page says that Resume is needed. (documented, [camera modes][guide]; code, `jump` in
     `nebi.domains.motion`)
  3. The battery is below 25 %. While that warning is on, new jumps and flips are disabled. `nebi state` shows
     `battery`, and `nebi faults` shows `0xF0010005`. (documented, [camera modes][guide]) Not checked on an LZ100.
  4. The robot took a jump or a flip a moment ago. For about 0.42 s after a jump, and 2.5 s after a flip, it takes no
     new action, and does not queue it. (documented, [joystick][joy])
  5. The robot's own interaction holds control, so a manual action is blocked. (documented, [camera modes][guide])
- **Fix:** act on the cause. Click Resume after an emergency stop. Charge the robot. Stand it up. Then click twice on
  Jump, with clear space around the robot. On the command line, `nebi jump` answers `CARRIED_UNKNOWN` when nebi cannot
  tell whether somebody holds the robot: add `--ignore-carried` if you see it on the floor. With `nebi up
  --carried-source`, nebi's own source tells when the robot is carried, and `nebi jump` answers `BEING_CARRIED` and what
  the source read while it says that the robot is lifted, tipped, shaken or shoved. Otherwise the source does not know,
  and `nebi jump` still answers `CARRIED_UNKNOWN`: it never says that the robot is free. Its limits are beni-lab's and
  were not checked on an LZ100, so see the [protocol note](../protocol/carried-state.md) before you rely on it. It
  answers `NOT_STANDING` or `ROBOT_PAUSED` for cause 2. `nebi flip` also needs `--force` (`CONFIRM_REQUIRED`).
- **Source:** `SafetyGate` in `nebi_cli.safety_ops` and `require_mobile` in `nebi_cli.motion` for the refusals of the
  command line, which were run on the simulator.

## The eyes do not change

- **You see:** `nebi eyes red` or **Show colour** in the Sound tab, and the eyes keep the robot's own look, go back to
  it after a while, or flicker.
- **Cause:** one of these. `nebi eyes status` tells which one is on: `mode` is `firmware`, `color` or `expression`.
  1. The hold ended. `nebi eyes` holds a colour for 30 seconds unless you ask for more, and then the robot takes its
     eyes back.
  2. Something else took the eyes. One loop runs at a time and a newer eye command replaces the current one. `nebi say`,
     `nebi emote`, `nebi body` and `nebi idle` drive the eyes too.
  3. The robot stands. Its own idle animation, a moving pupil and blinks, darkens part of the eyes between two frames,
     so a held colour flickers. Seated, the same colour is steady.
- **Fix:** `nebi eyes red --until-release` holds the colour until `nebi eyes release` (or **Release to robot**). Add
  `--no-animate` to `nebi say`. For cause 3, fold the robot if a steady colour matters. No way to switch the animation
  off is known: stopping the robot's LED effect (`/cmd/led/effect_ctrl`, action 0) did not stop it. See
  [the LZ100 page](lz100-v26-11.md#eyes).
- **Source:** the module note of `nebi.domains.led` and the notes of the `eyes` command in `nebi_cli.command_table`.
  Cause 3 is observed (LZ100 V26.11.19.01, 2026-12-19 and 2026-12-20, [comment 2 of issue 10][c2]).

## A warning does not clear

- **You see:** a fault stays in the System tab, under "Health (HMS)", in the red "Health alert" banner, or in
  `nebi faults`.
- **Cause:** one of these.
  1. The cause is still there. A fault goes away when its cause goes away: the robot sends a "cleared" event, or leaves
     the fault out of its next full list. (documented, [event][event] and [snapshot][snap]) For the battery warnings,
     the reference says to charge the robot and to check that they have cleared. (documented, [camera modes][guide])
  2. The robot wants an answer. `nebi faults` prints a `recovery_kind` and a `recovery_hint` for each fault: `confirm`
     means to acknowledge it, `user` to fix the cause described and then clear it, `auto` that it clears by itself.
     (code, `RECOVERY_HINTS` in `nebi.catalog.faults`)
  3. The list is out of date. A cleared event can be missed. (documented, [event][event]) When the robot does not
     answer the query for its list, the cockpit has only the events received since it connected: the answer of
     `POST /api/system/hms/refresh` then says `"source": "events"`, with a note, and the page shows that note after you
     click **Refresh**, where it would otherwise give the count of faults. (code, `api_hms_refresh` in
     `nebi_cockpit.routes_system`, and the Refresh button in `system.js`; [issue 69][i69])
- **Fix:** fix the cause first. Click **Acknowledge** when the page offers it, or run `nebi faults --clear <code>`.
  For a fault that the robot did not ask about, nebi answers `HMS_NO_PENDING_ACTION` and sends nothing. Click
  **Refresh** to ask the robot for its list again, or reconnect: nebi asks again 0.3 s after it connects. For a fault
  that clears by itself and does not, nebi's own advice is to restart the robot.
- **Source:** the [health codes note](../protocol/health-codes.md). Acknowledging a fault was not checked on a robot
  (`clear_hms_fault` in `nebi.domains.system` says so).

## The video stays black

- **You see:** "Waiting for video…" on the picture, which appears after 3 seconds without a frame, a black picture, or
  `0 fps` in the "Video" figure at the top of the page.
- **Cause and fix:** try these in order.
  1. The stream is paused. In the Camera tab, under "Live stream encoder", click **Streaming**.
  2. The player waits for a keyframe: it skips the frames that come before one, and nebi asks the robot for one when
     it needs it. In the same group, click **Keyframe (IDR)** to ask by hand.
  3. The player fails. In the same group, the button that reads **WS Canvas** switches to MJPEG, and its label then
     reads **MJPEG**. Click it again to come back.
  4. The cockpit is not connected to the robot. Check the chip at the top of the page. `/api/video/snapshot.jpg`
     answers 503, "No video frame available", while no frame has arrived.
- **Source:** `telemetry.js`, `camera.js`, `routes_camera.py` and `video.py` in `nebi-cockpit`. Nothing records which
  of these causes an LZ100 meets.

## The robot records by itself

- **You see:** `recording_changed` in `nebi events`, or `recording` turning true in `nebi state`, with no request from
  you, and clips on the robot's storage that you did not ask for.
- **Cause:** a hand gesture. A V sign in front of the camera starts a recording, and other poses probably do too
  (hypothesis). What was seen, and when, is in the
  [recordings note](../protocol/recordings.md#the-gesture-that-starts-a-recording).
- **Fix:** stop a running recording with `nebi record stop` or the **Record** button. List the clips with
  `nebi media ls`, which needs the media token, and delete the ones you do not want with `nebi media rm <id>`, or in the
  Media tab when the cockpit runs with `--allow-maintenance`. Whether a setting turns the gesture off was not checked.
  Look at **Storage** in the System tab: these clips probably fill the robot's card (hypothesis, same note).
- **Source:** the same note, for the robot. `record` and `media` in `nebi_cli.camera_ops`, for the commands.

[i10]: https://github.com/mmaudet/nebi/issues/10
[i17]: https://github.com/mmaudet/nebi/issues/17
[i18]: https://github.com/mmaudet/nebi/issues/18
[i21]: https://github.com/mmaudet/nebi/issues/21
[i69]: https://github.com/mmaudet/nebi/issues/69
[c2]: https://github.com/mmaudet/nebi/issues/10#issuecomment-7883837037
[guide]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#camera-mode-guide
[joy]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/rc/joystick
[event]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/status/hms/event_broadcast
[snap]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/status/hms/active_snapshot
