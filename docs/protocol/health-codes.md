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
  neither. The robot does send a severity with an event and with a list, and nebi ignores it. (code, `FAULTS` and
  `fault_summary` in [`faults.py`](../../nebi-lib/src/nebi/catalog/faults.py), `hms_alert` in
  [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py))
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
  full list. (documented, [event][event] and [snapshot][snap])
- The cockpit shows an Acknowledge button on a fault that the robot asked the app to confirm, and the words
  "auto-clears" on the others. (code, `renderHms` in
  [`telemetry.js`](../../nebi-cockpit/src/nebi_cockpit/static/js/telemetry.js))
- Acknowledging, with the button or with `nebi faults --clear <code>`, answers the robot's request. The robot's request
  and the answer are two topics that the public reference does not list. This has not been checked on a robot. (code,
  `clear_hms_fault` in [`system.py`](../../nebi-lib/src/nebi/domains/system.py))
- For a fault that the robot did not ask about, `nebi faults --clear` answers `HMS_NO_PENDING_ACTION` and sends
  nothing. (code, `clear_hms_fault`)

## Where nebi differs

- The severity and the way out come from nebi's table, and not from the robot. A robot that reports another severity
  shows the table's. ([issue 75][i75])

## Not checked

- Whether an LZ100 sends each fault as one number or as two.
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
[guide]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#camera-mode-guide
[i10]: https://github.com/mmaudet/nebi/issues/10
[c5]: https://github.com/mmaudet/nebi/issues/10#issuecomment-8246433721
[i75]: https://github.com/mmaudet/nebi/issues/75
