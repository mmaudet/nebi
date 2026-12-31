# Recordings

How a video recording starts and stops, what the robot answers, how nebi confirms it, and the recording that a hand
gesture starts. Photos are in the last section. For what to do when the robot records by itself, see
[troubleshooting](../guides/troubleshooting.md#the-robot-records-by-itself). How the statuses and sources are written is
explained in the [index](README.md).

## Start and stop

- A recording request has an action, 1 to start and 2 to stop, and a request id. The robot may take up to 80 s to
  answer. (documented, [request][req])
- The answer has a result code (0 is success) and the state of the recording at that moment: idle (0), starting (1),
  recording (2) or stopping (3). (documented, [answer][rsp])
- What a result of 0 means depends on a version that the camera declares in its status. Version 1: the request was only
  admitted, and the caller then sends the older command that really starts or stops. Version 2: the action is done, a
  start needs the state 2 and a stop the state 0. Version 0: not declared. A request that times out has an unknown
  outcome: the caller should not send it again, or send the reverse action, automatically. (documented,
  [request][req], [answer][rsp] and [camera status][status])
- The camera status says whether it records: `rec_state` 1 is a formal recording, and `recording_state` tells idle (0),
  formal recording (1) and pre-recording or preparing (2). `rec_state` alone cannot tell a pre-recording. (documented,
  [camera status][status])
- The camera rejects an action other than 1 and 2 with result 1. A comment in the code says this was seen on an LZ110 on
  V26.10.28, with no date. (code, the "Firmware facts" comment in
  [`camera.py`](../../nebi-lib/src/nebi/domains/camera.py))

## What nebi does

- It sends action 1 or 2 with a new request id, and waits for 6 s (start) or 8 s (stop). It stops waiting when a reply
  to this request says that the action is done, or when the camera status shows the wanted state. A late reply to an
  earlier request is ignored. (code, `_record_txn`, `start_recording` and `stop_recording` in
  [`camera.py`](../../nebi-lib/src/nebi/domains/camera.py))
- A reply says that the action is done only when the camera declared version 2 in its status, the result is 0 and the
  state of the reply is the one that ends the action: recording (2) after a start, idle (0) after a stop. The version is
  the one of the latest camera status, and a status that leaves the field out declares nothing, so a new connection
  starts with none. A reply that leaves the state out does not count. (code, `_reply_says_done` and
  `_on_camera_status` in [`camera.py`](../../nebi-lib/src/nebi/domains/camera.py); the version and the states:
  documented, [answer][rsp] and [camera status][status]; a reply without a state: assumption, since the reference
  defines success by the state)
- Any other reply with result 0 is not taken for a confirmation: nebi logs it once at info level with the version and
  the state, does not change what it believes the camera is doing, and goes on waiting for the camera status. A status
  that shows the wanted state ends the call. Without one in time, the call raises `RECORD_STATE_UNCONFIRMED`, whose
  details then also hold `record_response_version` and `reply_state`. Version 1 has no path of its own, see "Where nebi
  differs". (code, `_record_txn`; [issue 114][i114])
- A result other than 0 raises `RECORD_START_REJECTED` or `RECORD_STOP_REJECTED`, unless the status already shows the
  wanted state. No reply and no status in time raises `RECORD_STATE_UNCONFIRMED`. (code, `_record_txn`)
- The hint of `RECORD_STATE_UNCONFIRMED` says that the outcome is unknown and that the robot may take up to 80 s to
  answer, which is what the reference says of a request that times out. (code, `_record_txn`; documented,
  [request][req])
- The hint then tells the caller to watch the `recording` telemetry and to send nothing again until it is stable. That
  advice is nebi's own, decided on [issue 75][i75]. The reference asks only that neither the request nor its opposite is
  sent again automatically. (code, `_record_txn`; documented, [request][req])
- It counts the camera as recording when `rec_state` or `recording_state` is 1. (code, `_on_camera_status` in
  [`camera.py`](../../nebi-lib/src/nebi/domains/camera.py))
- `nebi events` reports each change as `recording_changed`, with the old and the new value. (code, `TelemetryWatcher` in
  [`events.py`](../../nebi-cli/src/nebi_cli/events.py))
- A highlight is refused with `CAMERA_NOT_RECORDING` when the status says that nothing records. The reference says to
  send a highlight only while a recording is active. (code, `mark_highlight`; documented, [camera command][unified])

## The gesture that starts a recording

- A V sign held for about 3 s in front of the camera, from 2 to 3 m, started a recording of about 14 s on a standing
  robot. The cockpit's event log showed `recording_changed`, and no request had reached the cockpit. An open palm held
  for 3 s did not. (observed, LZ100 V26.11.19.01, 2026-12-19, [comment 1 of issue 10][c1])
- The same evening the robot made eight such recordings that nobody asked for: six, 18 s apart, between 21:11 and 21:13,
  and two at 23:20 and 23:22. The gesture detection probably fires on other poses too. (observed, same source; the
  second sentence is a hypothesis there)
- The free space on the SD card fell by 0.6 GB between 23:00 and 23:35. The clips are probably there, and nebi cannot
  list them without the media server's token. (observed, same source; the second sentence is a hypothesis there)
- Mondo's documents do not seem to mention it: a search for "gesture" in the protocol reference, the fault list, the
  user guide and the readme of the SDK repository finds nothing. (inferred from that search, made on 2026-12-20)
- In nebi, a gesture is a movement of the robot's own body (`nebi body`), or an event that an extension gives to the
  robot's idle life. Neither starts or stops a recording. (code, `pet_ops.py` and `idle_ops.py` in
  [nebi-cli](../../nebi-cli/src/nebi_cli/))

## Photos

- The reference lists a command that takes one photo, and marks it reserved and not yet active. The command is
  one-way, so the robot would return no error either way. (documented, [camera command][unified])
- nebi sends no photo request. `take_photo` refuses with `CAMERA_PHOTO_UNSUPPORTED`, and so does `nebi photo`, which
  asks the robot for nothing before it refuses, with or without `--download`. The message is `PHOTO_REFUSAL_REASON`: one
  sentence that gives the reason above and names the reference. The guide of the `nebi` command, its table, `nebi info`,
  the shortcut help and the empty album of the cockpit no longer offer photos. (code, `take_photo` and
  `PHOTO_REFUSAL_REASON` in [`camera.py`](../../nebi-lib/src/nebi/domains/camera.py), and `photo` in
  [`camera_ops.py`](../../nebi-cli/src/nebi_cli/camera_ops.py))
- A comment in the code says that the camera of an LZ110 on V26.10.28 had no handler for a photo and reported a photo
  width of 0, with no date. It comes from upstream, and nebi no longer gives it as the reason, since nobody checked an
  LZ100. (code, the "Firmware facts" comment and `take_photo` in
  [`camera.py`](../../nebi-lib/src/nebi/domains/camera.py))
- A frame of the live video gives a picture without a photo command: the cockpit serves the latest one as a JPEG at
  `GET /api/video/snapshot.jpg`, and `nebi look` saves one. (code, `api_video_snapshot` in
  [`routes_camera.py`](../../nebi-cockpit/src/nebi_cockpit/routes_camera.py), and `look` in
  [`perceive_ops.py`](../../nebi-cli/src/nebi_cli/perceive_ops.py))

## Where nebi differs

- Until [issue 114][i114], nebi counted a result of 0 as done, whatever the `state` of the answer and the declared
  version, so that on a camera of version 1 it would have reported a start that was only admitted. It now counts it only
  as the reference says for version 2, and leaves every other case to the camera status (see "What nebi does"). Which
  version an LZ100 declares was not recorded. (code, `_record_txn`; [issue 75][i75])
- nebi has no path for version 1: it sends `record_req` and never the older command that the reference has the caller
  send after the admission for that version. (code, `_record_txn`, `start_recording` and `stop_recording`; documented,
  [request][req]) On a camera of version 1, a start would end on the camera status if that camera records on the
  request alone, and in `RECORD_STATE_UNCONFIRMED` if it waits for the older command. (assumption: the reference says
  that this version only admits the request, and nobody tried a camera of version 1) No ticket yet.
- nebi sends no photo request, and the reference lists a command for one. The reference marks it reserved and not yet
  active, so the robot would give no error either way. Whether an LZ100 takes a photo with it was not checked.
  (documented, [camera command][unified]; [issue 75][i75])

## Not checked

- Which recording version the LZ100 declares, and whether `nebi record start` and `stop` work on it. The
  [passive recording](passive-recording.md) shows the version. With version 1, whether the camera records on the
  request alone, or waits for the older command that nebi does not send.
- What state the answer of an LZ100 carries after a start and after a stop, and whether it leaves the state out.
- Whether a setting turns the gesture recording off.
- Which poses start it, and whether it belongs to the robot's own interaction layer (`ego_active` in the
  [scheduler status](scheduler-status.md)).
- Whether a photo command works on the LZ100.

[req]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/camera/record_req
[rsp]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/camera/record_rsp
[status]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/status/camera/status
[unified]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/camera/unified_cmd
[i75]: https://github.com/mmaudet/nebi/issues/75
[i114]: https://github.com/mmaudet/nebi/issues/114
[c1]: https://github.com/mmaudet/nebi/issues/10#issuecomment-7875957580
