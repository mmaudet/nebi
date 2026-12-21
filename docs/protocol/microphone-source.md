# Microphone source

Which microphone the robot records the sound of its videos with: none, its own, or a Bluetooth one. This note says what
the request holds, what the robot does with it, what the cockpit's two buttons send and what nobody checked. How the
statuses and sources are written is explained in the [index](README.md).

## The request

- The request has a `kind` and an address. Kind 0 turns all audio capture off, kind 1 selects the built-in microphone
  and kind 2 the Bluetooth microphone whose address is given. The address is the six bytes of that microphone with
  kind 2, and zeros with kind 0 and 1. (documented, [request][req])
- Kind 0 also cancels a switch that has not finished, and keeps the Bluetooth connections that exist. A switch to
  kind 1 or 2 that succeeds turns the sound of recordings on, and one that fails puts the previous setting back. The
  change applies from the next recording. (documented, [request][req])
- The sound of recordings is off by default. (documented, [status][status])
- Connecting to a Bluetooth microphone waits 15 s at most, and so does going back to the previous Bluetooth source.
  (documented, [request][req])
- The answer carries a result code: 0 means that the request was accepted, any other value that it was rejected or
  failed. Even 0 does not say that the switch is done. That is in the microphone status: the source in use (0 none, 1
  built-in, 2 Bluetooth), whether a switch is under way, the latest event and, when a switch failed, why (an unknown
  device is one reason), whether audio input is available, and whether recordings carry sound. (documented,
  [answer][rsp] and [status][status])

## What nebi does

- The library sends the kind that it is given. It sends the address with kind 2 only, and zeros with kind 0 and 1.
  (code, `select_mic_source` in [`audio.py`](../../nebi-lib/src/nebi/domains/audio.py))
- The cockpit's route takes a kind from 0 to 2, and 0 when the body leaves it out. With kind 2 it refuses an address
  that is not twelve hexadecimal digits, with or without separators, and sends an empty one as zeros. Only the HTTP API
  can send that: the Sound tab never does. (code, `MicSelectBody` in
  [`schemas.py`](../../nebi-cockpit/src/nebi_cockpit/schemas.py))
- The click handler of `btn-mic-builtin` sends kind 1. The one of `btn-mic-ble` sends kind 2 with the address typed in
  the field `mic-mac`, which starts empty and shows an example address as its placeholder. When the field is empty or
  blank, that handler sends nothing and shows an error toast that asks for the address. No button sends kind 0. (code,
  the two handlers in [`audio.js`](../../nebi-cockpit/src/nebi_cockpit/static/js/audio.js) and the field in
  [`index.html`](../../nebi-cockpit/src/nebi_cockpit/static/index.html))
- The page marks a button, and says "Using ...", when the robot answers, whatever the result code of the answer. (code,
  `_request_ints` in [`_base.py`](../../nebi-lib/src/nebi/domains/_base.py) and `post` in
  [`core.js`](../../nebi-cockpit/src/nebi_cockpit/static/js/core.js))
- Nothing decodes the microphone status, so nothing tells which source the robot uses. The marked button is the one
  pressed last, and `btn-mic-builtin`, the button of `index.html` that carries `class="active"`, when the page opens.
  (code, `apply_topic_message` in [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py), which has no decoder for that
  topic, and the same handlers and button)

## Where nebi differs

- The reference says that a result code other than 0 means that the request was rejected or failed, and that the
  status holds the result of a switch. The Sound tab ignores the code and never reads the status: it marks the button
  and says "Using ..." on any answer. (no ticket yet)
- The reference gives the sound of recordings as off by default, and a switch that succeeds turns it on. The page
  opens with "Built-in array" marked, whatever the robot reports. After a start of the robot it can show a source that
  was never selected, with the sound of recordings still off. The default and the effect of a switch are documented
  ([status][status] and [request][req]). That a start of the robot brings the default back is an assumption. (no ticket
  yet)

## Not checked

- What a recording holds with each source on an LZ100: a voice near the robot with kind 1, and a voice at the Bluetooth
  microphone with kind 2. The fix of [issue 67][i67] was read in the code and in the reference.
- What the robot does with a Bluetooth address that it does not know. The reference lists an unknown device among the
  reasons of a failed switch, but nobody sent one.
- The byte order of the address. The reference does not give it. `encode_mac6` in
  [`audio.py`](../../nebi-lib/src/nebi/domains/audio.py) writes the bytes in the order of the written address, and the
  Sound tab had not sent an address before the fix of [issue 67][i67], so no robot has received one from it. The robot
  may read the six bytes the other way round.

[req]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/mic/source_select_req
[rsp]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/mic/source_select_rsp
[status]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/status/mic/status
[i67]: https://github.com/mmaudet/nebi/issues/67
