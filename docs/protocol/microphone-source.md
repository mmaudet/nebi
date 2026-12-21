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
- Connecting to a Bluetooth microphone waits 15 s at most, and so does going back to the previous Bluetooth source.
  (documented, [request][req])
- The answer only says that the request was accepted. The result is in the microphone status: the source in use (0
  none, 1 built-in, 2 Bluetooth), whether a switch is under way, the latest event and, when a switch failed, why (an
  unknown device is one reason), whether audio input is available, and whether recordings carry sound. (documented,
  [answer][rsp] and [status][status])

## What nebi does

- The library sends the kind that it is given. It sends the address with kind 2 only, and zeros with kind 0 and 1.
  (code, `select_mic_source` in [`audio.py`](../../nebi-lib/src/nebi/domains/audio.py))
- The cockpit's route takes a kind from 0 to 2, and 0 when the body leaves it out. With kind 2 it refuses an address
  that is not twelve hexadecimal digits, with or without separators, and sends an empty one as zeros. (code,
  `MicSelectBody` in [`schemas.py`](../../nebi-cockpit/src/nebi_cockpit/schemas.py))
- In the Sound tab, "Built-in array" sends kind 1, and "Wireless lav mic" sends kind 2 with the address of the field
  beside it. No button sends kind 0. The field starts with an example address, which the button sends as it is when
  nobody changes it. (code, [`audio.js`](../../nebi-cockpit/src/nebi_cockpit/static/js/audio.js) and
  [`index.html`](../../nebi-cockpit/src/nebi_cockpit/static/index.html))
- The page marks a button, and says "Using ...", when the robot answers, whatever the result code of the answer.
  (code, `_request_ints` in [`_base.py`](../../nebi-lib/src/nebi/domains/_base.py) and `post` in
  [`core.js`](../../nebi-cockpit/src/nebi_cockpit/static/js/core.js))
- Nothing decodes the microphone status, so nothing tells which source the robot uses. The marked button is the last
  one pressed, and the built-in one when the page opens. (code, `apply_topic_message` in
  [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py), which has no decoder for that topic)

## Where nebi differs

- The reference says that the answer only acknowledges the request, and that the status holds the result. The Sound
  tab reports a switch as made when the robot answers, and never reads the status. (no ticket yet)

## Not checked

- What a recording holds with each source on an LZ100: a voice near the robot with kind 1, and a voice at the
  Bluetooth microphone with kind 2. The fix of [issue 67][i67] was read in the code and in the reference.
- What the robot does with a Bluetooth address that it does not know. The reference lists an unknown device among the
  reasons of a failed switch, but nobody sent one.

[req]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/mic/source_select_req
[rsp]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/mic/source_select_rsp
[status]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/status/mic/status
[i67]: https://github.com/mmaudet/nebi/issues/67
