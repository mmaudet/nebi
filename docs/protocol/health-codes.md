# Health codes

The robot reports its faults as health codes (HMS, "health management"). This note says how a code is built, how nebi
learns which faults are active, what nebi's own table adds, and how a fault goes away. The guides use it for the
warnings you see: [LZ100 on V26.11](../guides/lz100-v26-11.md#health-codes) and
[troubleshooting](../guides/troubleshooting.md#a-warning-does-not-clear). How the statuses and sources are written is
explained in the [index](README.md).

## How a code is built

- A fault is one 32-bit number, written like `0xF0010005`. The public [list of codes][hms] gives the meaning of 49 of
  them. (documented, [fault list][hms])
- The number is a module id shifted up by 16 bits, plus a 16-bit fault code. By this formula, `0xF0010005` is module id
  `0xF001` with fault code `0x0005`. (documented, [fault list][hms] and [event][event])
- nebi calls the second pair of digits (`01` here) the subsystem, and names seven: 01 System, 02 Video link,
  03 Locomotion, 04 Battery, 08 Obstacle avoidance, 09 Camera and 0A Firmware. The public list gives no names, so these
  names are an assumption. (code, `SUBSYSTEMS` in [`faults.py`](../../nebi-lib/src/nebi/catalog/faults.py))

## How nebi learns about faults

- A fault event carries the module id and the fault code as two separate 16-bit numbers, and says whether the fault was
  asserted (kind 1), cleared (2) or updated (3). An event can be lost on the way, so it cannot stand in for the full
  list. (documented, [event][event])
- The full list of active faults, with the complete 32-bit codes, is the answer to a query. (documented,
  [snapshot][snap] and [query][query]) The reference says to ask again after a reconnection and after a gap in the
  events, and says that a missing message does not mean a fault has cleared. (documented, [snapshot][snap])
- nebi joins the two parts of an event into the 32-bit code. Without this, a code such as `0x0005` shows as an unknown
  fault. (code, `hms_alert` in [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py), and its test)
- nebi asks for the full list 0.3 s after it connects, and again after each event, at most once every 2 s. (code,
  `_schedule_hms_refresh` in [`client.py`](../../nebi-lib/src/nebi/client.py))
- nebi sends the query without a `header`. (code, `HEADERLESS_TOPICS` in
  [`zenoh_bus.py`](../../nebi-lib/src/nebi/transport/zenoh_bus.py), and its tests; [issue 113][i113]) The reference
  counts the query among the one-way messages, the ones that have no paired response. (documented, [framing][framing])
  Its quick start and its user guide add that the firmware rejects a `header` on such a message, an empty one included,
  and name the query in their lists. (documented, [quick start][quick3] and [user guide][ug-envelope]) The snapshot
  echoes the `request_id` of the query. (documented, [query][query]) What an LZ100 does with the query, with a header or
  without one, is listed under "Not checked".
- When the query fails, nebi logs a warning with the error, which says that the active faults now rest on events alone,
  and leaves them as they were. A query that ends only because the client closes is logged at debug level. (code,
  `_schedule_hms_refresh`; [issue 113][i113])
- nebi replaces the active faults with an HMS snapshot when its `recovery_state` is 2 (ready), or absent, and its
  `ret_code` is 0 (success). Any other one, an empty one included, leaves the faults as they were and logs a warning
  with both values. A value that the reference does not define, such as a `recovery_state` of 3, counts as neither ready
  nor a success. (code, `_on_status_hms_active_snapshot` in [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py), and
  its tests; [issue 113][i113]) The reference gives `recovery_state` the values 0 (invalid), 1 (recovering) and 2
  (ready), and `ret_code` the values 0 (success), 1 (invalid filter) and 2 (capacity exceeded). It ties the clearing of
  faults to the state of the snapshot: one that is not ready cannot clear what was known before, and a query that failed
  says nothing about the faults, which is not the same as an empty list. (documented, [snapshot][snap])
- `recovery_state` and `ret_code` are `optional` fields in the definition that nebi ships, so the message shows when a
  snapshot leaves one out. A snapshot without `recovery_state` still replaces the active faults, as it did before, and
  nebi logs at info level that the field was absent. That way a robot that never sets the field still shows a fault that
  was already active when nebi connected. The choice holds until the recording of `nebi tools tap` shows what an LZ100
  sends. A snapshot without `ret_code` counts as a success, as protobuf reads a missing number. (code,
  `_on_status_hms_active_snapshot`, and `HmsActiveSnapshotData` in
  [`hms_active_snapshot.proto`](../../nebi-lib/proto/md/protocol/status/hms_active_snapshot.proto); [issue 113][i113])
- An event carries one severity number, and a snapshot carries a `severities` list that runs in step with its codes, so
  the third number goes with the third code. The numbers are 0 for info, 1 for warning, 2 for error and 3 for fatal.
  (documented, [event][event] and [snapshot][snap]) The user guide has an app vet a snapshot before it relies on it, and
  the severities are part of what it looks at: a number for each fault, and none above 3. (documented,
  [user guide][ug-hms])
- nebi shows the robot's word in `severity` when the fault comes with a number from 0 to 3: the `severity` of an event,
  or the entry of `severities` at the index of the fault. It shows the word of its own table when the event leaves
  `severity` out (the field is `optional` in `HmsEventBroadcastData`), when the snapshot's list has no entry at that
  index, or when the number is above 3. The table's word, `Warning` for a code that the table does not know, is always in
  `table_severity`, next to it, and the way out (`recovery_kind` and its hint) always comes from the table. A snapshot
  gives each fault the word of its own entry. It does not keep the number of an earlier event, so a fault that an event
  raised with a number shows the table's word in a snapshot that has none for it. Since nebi asks for the full list after
  each event, the word that an event gave a fault can change a moment later, to the snapshot's. The entries of the log of
  events carry both words. (code, `Severity` in [`faults.py`](../../nebi-lib/src/nebi/catalog/faults.py), `hms_alert`,
  `_on_status_hms_event_broadcast` and `_on_status_hms_active_snapshot` in
  [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py), `HmsEventBroadcastData` in
  [`hms_event_broadcast.proto`](../../nebi-lib/proto/md/protocol/status/hms_event_broadcast.proto), and their tests in
  [`test_hms_severity.py`](../../nebi-lib/tests/test_hms_severity.py); [issue 115][i115])
- The robot does not send the full list unless asked. This is what a comment in the code says, with no robot,
  firmware or date. (code, `_schedule_hms_refresh`) When the robot does not answer, the cockpit shows the faults built
  from the events it received since it connected, and says so. (code, `api_hms_refresh` in
  [`routes_system.py`](../../nebi-cockpit/src/nebi_cockpit/routes_system.py))
- `nebi events` reports each change of the set as `fault_raised` (with the code, the severity and the message) or
  `fault_cleared`. (code, `TelemetryWatcher` in [`events.py`](../../nebi-cli/src/nebi_cli/events.py))

Neither this repository nor [issue 10][i10] records what an LZ100 sends in each form. So the split form is documented
and handled by nebi, and it is not checked on the robot.

## What nebi adds to the list

- A severity (info, warning, error, fatal) and a way out for each code. The way out is one of four: nothing to do (18
  codes), clears by itself (32), needs an acknowledgement (3) or needs you to fix the cause (5). The public list gives
  neither. The reference gives an event and a list a severity of their own, and nebi shows that one when it comes. The
  table's severity is the fallback, and it also stays in `table_severity`. (code, `FAULTS` and `fault_summary` in
  [`faults.py`](../../nebi-lib/src/nebi/catalog/faults.py), `hms_alert` in
  [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py); [issue 115][i115])
- 58 codes in all. Nine are not in the public list: `0xF0010010` (cooling fan), `0xF0010011` (too hot), `0xF0010012`
  (log export in progress), `0xF0040009` and `0xF004000A` (battery wear and failure), `0xF008000C` (obstacle avoidance
  limiting the drive), and `0xF0090002` to `0xF0090004` (lens and camera calibration). They have been in the table since
  the first commit of the upstream project, and nothing records where they come from. (code, `FAULTS`)
- A short consequence in the text of one code. `0xF0010005` says jumps are restricted, which the reference says too.
  (documented, [camera modes][guide]) The texts of `0xF0010004` and `0xF0010006` say what the public list says and no
  more: charging through a wired connection, and a battery under 10 %. No document says that charging blocks standing
  up, and for the battery the reference says that jumps and flips are off, and nothing of driving. (documented,
  [fault list][hms] and [camera modes][guide]; code, `FAULTS` and its test)

## How a fault clears

- A fault goes away when its cause goes away: the robot sends a "cleared" event, or leaves the fault out of the next
  full list. (documented, [event][event] and [snapshot][snap]) nebi takes a full list into account only when it is
  ready and succeeded, as set out above. (code, `_on_status_hms_active_snapshot`)
- The cockpit shows an Acknowledge button on a fault that the robot asked the app to confirm, and the words
  "auto-clears" on the others. (code, `renderHms` in
  [`telemetry.js`](../../nebi-cockpit/src/nebi_cockpit/static/js/telemetry.js))
- Acknowledging, with the button or with `nebi faults --clear <code>`, answers the robot's request. The robot's request
  and the answer are two topics that the public reference does not list. This has not been checked on a robot. (code,
  `clear_hms_fault` in [`system.py`](../../nebi-lib/src/nebi/domains/system.py))
- For a fault that the robot did not ask about, `nebi faults --clear` answers `HMS_NO_PENDING_ACTION` and sends
  nothing. (code, `clear_hms_fault`)

## Where nebi differs

- The way out comes from nebi's table, and not from the robot. The severity is the robot's word when the fault comes
  with a number from 0 to 3, and the table's word otherwise, which also stays in `table_severity`. A robot that reports
  another severity than the table's therefore shows its own, and nebi does not correct it. (code, `hms_alert`;
  [issue 75][i75], [issue 115][i115])
- nebi runs none of the user guide's checks on the lists of a snapshot. It does not compare the number of severities with
  the number of faults, and it does not refuse a number above 3: a snapshot with too few severities, or with such a
  number, still replaces the active faults, and the faults concerned show the table's word, in `severity` as in
  `table_severity`. A short `instance_ids` or `module_ids` list reads as 0, as it did before. (documented,
  [user guide][ug-hms]; code, `_on_status_hms_active_snapshot`; [issue 115][i115])
- nebi takes an HMS snapshot that leaves out `recovery_state` for a ready one, although the reference wants a snapshot to
  be ready before it clears anything. It logs that the field was absent. (documented, [snapshot][snap]; code,
  `_on_status_hms_active_snapshot`; [issue 113][i113])
- nebi clears a fault on a "cleared" event whatever the `recovery_state` of that event says. For the time when the robot
  recovers its fault state, the reference does not want an event to be enough to end a restriction. (documented,
  [event][event]; code, `_on_status_hms_event_broadcast` in
  [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py)) [Issue 113][i113] leaves the event decoder as it is.

## Not checked

- Whether an LZ100 sends each fault as one number or as two.
- What an LZ100 does with the query: whether it answers one that goes without a header, as nebi now sends it, what it
  does with one that has a header, as nebi sent it before, and what it does with an empty header, which the reference
  says that the firmware rejects. ([issue 113][i113])
- Which `header` the answer carries, if any. The user guide gives the query, the snapshot and the event without a
  `header`. (documented, [user guide][ug-hms]) What an LZ100 sends was not checked. The bus hands a reply with no
  sequence number to the oldest query that accepts any reply, and drops a reply whose non-zero sequence number is not
  that of a query that waits. So if the robot numbered its snapshot itself, `query_active_faults` would time out after
  2 s although the decoder applied the snapshot. Matching on the `request_id` that the snapshot echoes would not depend
  on the header, and nebi does not do it. (assumption; code, `_resolve_rpc` in
  [`zenoh_bus.py`](../../nebi-lib/src/nebi/transport/zenoh_bus.py))
- What `recovery_state` and `ret_code` hold in the snapshot of an LZ100, and whether the robot sets `recovery_state` at
  all. The recording of `nebi tools tap` shows it: see [recording what the robot sends by itself](passive-recording.md).
- Which severities an LZ100 sends with its events and in its snapshots, and whether they agree with nebi's table. A fault
  that the table calls fatal can read another word, and one that the table does not call fatal, an unknown code
  included, can read fatal. The recording shows the numbers, if a fault is active while the tool runs. ([issue 115][i115])
- Whether an LZ100 sets `severity` in an event of severity 0 (info), or leaves the field out. nebi reads an event that
  leaves it out as one without a number of the robot's, and shows the table's word. If the robot's encoder skips a field
  whose value is 0, an info event would read so, and would show the table's word, whatever it is. (assumption; code,
  `_on_status_hms_event_broadcast`) The recording keeps a field that a message sets to 0, and leaves out one that it
  does not set, so it shows which, once the robot sends an event with that number. (code, `message_fields` in
  [`tap.py`](../../nebi-cli/src/nebi_cli/tap.py))
- What an LZ100 does when nebi acknowledges a fault.
- Where the nine extra codes come from.
- Whether an LZ100 stands up with the charging cable plugged in, and whether `0xF0010004` shows then. nebi refuses to
  stand up a robot that charges and is locked, with `ROBOT_CHARGING_LOCKED`, which is its own rule: the reference does
  not say that charging blocks standing up. (code, `stand` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py)) The check waits for the robot. ([comment 5 of issue 10][c5])

[hms]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/hms-fault-codes.en.md
[event]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/status/hms/event_broadcast
[snap]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/status/hms/active_snapshot
[query]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/status/hms/query_active
[framing]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#protobuf-framing
[quick3]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#3-application-messages-datachannel
[ug-envelope]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/MONDO%20SDK%20User%20Guide.en.md#331-outer-envelope
[ug-hms]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/MONDO%20SDK%20User%20Guide.en.md#hms-faults
[guide]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#camera-mode-guide
[i10]: https://github.com/mmaudet/nebi/issues/10
[c5]: https://github.com/mmaudet/nebi/issues/10#issuecomment-8246433721
[i75]: https://github.com/mmaudet/nebi/issues/75
[i113]: https://github.com/mmaudet/nebi/issues/113
[i115]: https://github.com/mmaudet/nebi/issues/115
