# Joystick calibration

One request starts or stops the calibration of the joystick of a remote controller, and this note says what it holds, how
nebi sends it and what nobody checked. It is a separate message from the joystick word that nebi drives the robot with,
which has [its own note](joystick-word.md). How the statuses and sources are written is explained in the
[index](README.md).

## The request

- The request is `/cmd/rc/joystick_calib_req`. It holds an `action` (1 starts the calibration, 2 stops it), the type of
  the remote controller (7 for the UWB remote) and the address index of that remote. The four UWB remote positions use
  the indexes 0x01, 0x11, 0x21 and 0x31, and the reference says to use the actual address. (documented,
  [request][req])
- The robot reports the calibration on a topic of its own, `/status/rc/joystick_calib_progress`, with a status and a
  progress from 0 to 100. The status is 1 after a failure and 0 otherwise, so a status of 0 shows a finished calibration
  only once the progress has reached 100. (documented, [progress][progress])
- The reference counts the request among its one-way messages, the ones that have no paired response. (documented,
  [framing][framing]) Its quick start and its user guide add that the firmware rejects a `header` on such a message, an
  empty one included, and name this request in their lists. (documented, [quick start][quick3] and
  [user guide][ug-envelope])

## What nebi does

- The library sends the request with the action, the type and the index that it is given, and does not wait for an
  answer. Without arguments it sends action 1, type 0 and index 0. (code, `calibrate_joystick` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py))
- The request goes without a `header`: its topic is in `HEADERLESS_TOPICS`, and the bus clears the `header` of such a
  topic where it numbers the others. (code, `HEADERLESS_TOPICS` and `publish_proto` in
  [`zenoh_bus.py`](../../nebi-lib/src/nebi/transport/zenoh_bus.py), and its tests; [issue 113][i113])
- `nebi pub` and `nebi req` refuse the request without `--force`, and say that it requests a joystick calibration.
  (code, `DESTRUCTIVE_TOPICS` in [`system_ops.py`](../../nebi-cli/src/nebi_cli/system_ops.py))
- Nothing decodes the progress, so nothing tells whether a calibration runs, is complete or failed. (code,
  `apply_topic_message` in [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py), which has no decoder for that topic)

## Where nebi differs

- None at the moment: since [issue 113][i113] the request goes without a `header`, as the reference asks.

## Not checked

- What an LZ100 does with the request, with a header or without one, and with an empty `header`, which the reference
  says that the firmware rejects. ([issue 113][i113])
- What the robot does with the type 0 and the index 0 that `calibrate_joystick` sends when it is given none.
- Whether an LZ100 reports progress on `/status/rc/joystick_calib_progress` during a calibration, and what the messages
  hold.

[req]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/rc/joystick_calib_req
[progress]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/status/rc/joystick_calib_progress
[framing]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#protobuf-framing
[quick3]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#3-application-messages-datachannel
[ug-envelope]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/MONDO%20SDK%20User%20Guide.en.md#331-outer-envelope
[i113]: https://github.com/mmaudet/nebi/issues/113
