# Recording what the robot sends by itself

`nebi tools tap` writes one JSON line for each message that the robot sends by itself, so that the questions that only a
recording can answer are read from a file. This note is its protocol: what must be true before you run it, what a
session sends even when it drives nothing, how to record, what the file can settle and what it cannot, and what to do
with it. How the statuses and sources are written is explained in the [index](README.md).

## Before you run it

Run the tool only if both of these are true. If one is not, or if you cannot tell, do not run it.

1. Since nebi last sent to this robot, nothing else has changed its posture. No official app, and no button on the robot
   or on its remote, has stood it up or folded it.
2. The robot is not paused by another controller (the app, the remote).

The tool sends no command of its own, but its session is a nebi session like any other, and a nebi session can stand up,
fold or unpause a robot that something else changed. [The next section](#what-a-session-sends-when-it-drives-nothing)
sets out why.

To compare, read the latch file. Only read it: do not edit it and do not delete it. It is
`~/.config/pynebi/stand_fold_latch.json`, or the file that `PYNEBI_LATCH_FILE` names. Under `robots`, find the entry for
the address that you give to `--robot-ip` and read its `stand_up_fold`. It is the last value that nebi sent to that
robot: `false` for a stand, `true` for a fold. It has to agree with the robot as it is now, `true` for a folded
robot and `false` for a standing one. When it does not, something else changed the robot since, so do not run the tool.
When the file has no entry for that address, nebi starts from the entry that it saved last for another address, and from
`false` when there is none, so the file says nothing about this robot. (code, `latch_key_for_host` and `read_latch` in
[`latch.py`](../../nebi-lib/src/nebi/latch.py)) The latch says nothing of the pause. The robot's status reports it, but
reading the status takes a session, and the session is what the precondition is about: ask whoever used the robot last.

Since [issue 124][i124] the tool asks as well. `--posture seated` or `--posture standing` says where the robot is now, and
bit 59 of the first heartbeat is then your answer and not the value of the latch file. Without the option, on a terminal,
the tool asks "Is Nebi seated or standing right now?" on stderr, pre-selected from the latch entry with its age and where
it comes from, and Enter keeps it. Look at the robot before you answer: a wrong answer is not refused, and it is sent. With
no option and no terminal, as in a script, nothing is asked and bit 59 comes from the latch as before, and the tool warns,
on stderr and as `posture_warning` in its report, that nobody said where the robot is. On the simulator a right answer
keeps a robot where it is whatever the latch says. Nobody checked what an LZ100 does with the first heartbeat, so the
answer is a better source for bit 59 and does not replace the precondition: condition 1 stays what makes a run safe, and
condition 2, the pause, is not part of the question. (code, `choose` in
[`posture.py`](../../nebi-cli/src/nebi_cli/posture.py), `record` in [`tap.py`](../../nebi-cli/src/nebi_cli/tap.py); ran on
the simulator, 2027-01-02, `test_tools_tap.py` in [nebi-cli](../../nebi-cli/tests/test_tools_tap.py); [issue 124][i124],
[issue 10][i10])

Once it is connected, the tool says the same on stderr, in one line that begins `[nebi] First heartbeat to`: bit 59 and bit 58
as its first heartbeat sent them, and where bit 59 comes from, the entry of this robot in the latch file and its age, another
robot's entry that nebi borrowed, or none. The line comes after the heartbeat, so it does not take the place of the
precondition: it tells you, afterwards, which value went out. (code, `first_heartbeat` in
[`first_heartbeat.py`](../../nebi-lib/src/nebi/first_heartbeat.py); ran on the simulator, 2027-01-01; [issue 123][i123])

## What a session sends when it drives nothing

- The connection publishes `/cmd/common/get_version_req` and `/cmd/robot/sn_req` when it opens, and
  `/status/hms/query_active` 0.3 s after it, and again after each HMS event, at most once in 2 s. Their answers are in
  the file. (code, `_schedule_hms_refresh` in [`client.py`](../../nebi-lib/src/nebi/client.py); ran on the simulator,
  2026-12-31; [issue 112][i112])
- The tool sends no `/cmd/rc/joystick` frame of the motion layer, the end of the session included, and nothing under
  `/cmd/vt/`, so it starts no video. (code, `neutral_at_session_end` in
  [`motion.py`](../../nebi-lib/src/nebi/domains/motion.py); ran on the simulator, 2026-12-31; [issue 112][i112]) A frame
  of the motion layer is a joystick word that `MotionController` hands to the transport: see the
  [joystick word](joystick-word.md#a-session-that-does-not-drive).
- The transport sends joystick words all the same, in this session as in every nebi session. It puts one in each
  heartbeat, every 200 ms, and in each acknowledgement, and the first heartbeat goes out as soon as the handshake ends,
  before the robot has reported any posture. The word is the hold word: the sticks centred, the pause bit (58) at 0 in a
  new process, and the stand or fold bit (59) at the last value that nebi sent to this robot, from the latch. (code,
  `connect`, `send_heartbeat_probe` and `prepare_new_session` in
  [`ucp.py`](../../nebi-lib/src/nebi/transport/ucp.py), `read_latch` in [`latch.py`](../../nebi-lib/src/nebi/latch.py);
  ran on the simulator, 2026-12-31; [issue 112][i112]) When a person said where the robot is, bit 59 is that answer in
  place of the latch, from the first heartbeat ([issue 124][i124], above).
- So connecting changes a robot whose posture or pause something else changed since nebi last sent to it. The
  simulator does all three, and the tests named `known_hazard` in
  [`test_tools_tap.py`](../../nebi-cli/tests/test_tools_tap.py) pin them: a robot that the app folded stands up when the
  latch says 0, a robot that the app stood up folds when the latch says 1, and a pause that another controller set is
  released, since the simulator toggles the pause at each change of bit 58. (code, `apply_joystick_state` in
  [`robot.py`](../../nebi-lib/src/nebi/sim/robot.py); ran on the simulator, 2026-12-31; [issue 112][i112]) The same test
  file shows that a robot that nothing else changed keeps its posture, which is what the latch is for. With no answer,
  these hazards stay. With the answer of a person, the same file shows the robot kept where it is on the simulator
  whatever the latch says: the app folded it and the latch says standing, so seated keeps it folded; the app stood it up
  and the latch says folded, so standing keeps it standing; and when the latch is right, the matching answer changes
  nothing. (ran on the simulator, 2027-01-02; [issue 124][i124])
- Nobody checked it on an LZ100 with a session that sends no frame. The code records two stand-ups of a real robot at a
  reconnect: the docstring of [`latch.py`](../../nebi-lib/src/nebi/latch.py) says that a new session stood a folded
  robot up (seen 2026-11-16), and a comment in [`ucp.py`](../../nebi-lib/src/nebi/transport/ucp.py) says that a
  reconnect stood the robot up with bit 59 at 0 on 2026-11-17. (observed by upstream; the model and the firmware are not
  recorded) A pause did not survive a reconnection either, and whether the end of the session or the new bit released it
  is not known. (observed, LZ100 V26.11.19.01, 2026-12-20, [issue 10][i10]; see
  [the pause](joystick-word.md#the-emergency-stop-bit-58))
- The tool warns, once, when the first posture report of the session that reads FOLDED or BALANCING differs from what the
  heartbeats carried: FOLDED with bit 59 at 0, or BALANCING with it at 1. It prints the warning on stderr, after
  `[nebi] warning:`, and the report of the command has it as `first_report_warning`, next to the facts of the first
  heartbeat (`first_heartbeat`). The warning names both values, and says that the robot may have been changed outside
  nebi since nebi last sent to it when bit 59 came from the entry of this robot, and that bit 59 was a guess, not a value
  that nebi sent to this robot, when it was borrowed or when there was no entry. It changes no bit and sends nothing, and
  it cannot tell a change before the session from a change by the first heartbeat itself. The simulator obeys a joystick
  word at once, so when the app changed the robot with words, the simulator obeys the first heartbeat before the first
  report reaches the client, and the report agrees with it: no warning. It warns on the simulator for a robot whose
  posture was set without a word, which is how the tests model a button of the robot. (code, `first_report_warning` in
  [`first_heartbeat.py`](../../nebi-lib/src/nebi/first_heartbeat.py), `record` in
  [`tap.py`](../../nebi-cli/src/nebi_cli/tap.py); ran on the simulator, 2027-01-01, `test_first_heartbeat.py`
  in [nebi-cli](../../nebi-cli/tests/test_first_heartbeat.py); [issue 123][i123]) Whether an LZ100 acts on the first
  heartbeat before its first status arrives is not checked ([issue 10][i10]), and the warning only helps if a robot
  reports its posture before it acts on the first heartbeat.
- The robot is said to publish each of these words as `/cmd/rc/joystick`, which the docstring of `send_heartbeat_probe`
  says. (assumption) Nobody checked it on an LZ100.
- `nebi tools status` has the same session, and with a flow other than `direct` it also connects with the video and the
  joystick stream on, since `connect_flow` takes no flags: it is not read-only either. (code, `connect_or_close` in
  [`flows.py`](../../nebi-lib/src/nebi/flows.py))

A change of the transport is a ticket of its own. Until then, the precondition is the protection.

## How to record

1. Check the precondition above. Write down the posture of the robot, standing or folded: the tool does not know it.
2. Leave the robot to the tool alone: the robot's UCP endpoint takes a single client (see the
   [glossary](../../GLOSSARY.md), Cockpit), so close the cockpit, end the daemon with `nebi down`, and keep the official
   app and the remote away.
3. Start the tool before anyone is in view, with the address of the robot when it is not the hotspot's:
   `nebi tools tap --robot-ip 192.0.2.7`. It prints a line that begins `[nebi] recording to`: from that line on, Ctrl-C
   ends the recording with a whole file. Before it, Ctrl-C stops the connection and leaves no file.
4. One person stands still in view for 10 s, then leaves and stays out of view for 10 s.
5. With an animal available, the same alone afterwards: it stays in view for 10 s, then out of view for 10 s.
6. Stop with Ctrl-C 10 s after the last one left.
7. A fault is recorded only if one is active while the tool runs. The tool cannot make one, and nobody should make one
   for it. Note any fault that appears, `0xF0030402` ("Control lost", documented, [fault list][hms]) above all, since
   the robot may report it for a session that sends no frame of the motion layer: that is not verified.

`--robot-ip` is the address of a robot that this computer can already reach: the hotspot's (`192.168.7.1`, the default),
the USB cable's (`192.168.123.1`) or its address on the home network. The tool connects over UDP to that address, joins
no network and uses no Bluetooth, so a robot on the home network needs nothing more than the address. It takes the
direct flow only, which is why it has no `--flow`: the other flows connect with the video and the joystick stream on.
(code, `connect` in [`client.py`](../../nebi-lib/src/nebi/client.py), `infer_flow` and `connect_or_close` in
[`flows.py`](../../nebi-lib/src/nebi/flows.py))

## What the file can settle

It settles six of the points of [issue 75][i75] that depend on what an LZ100 sends, if the protocol is followed:

- The unit of a box. Read `width` and `height` of the entries of `/data/tracking/target_data`, and the centre, while a
  person is in view: values from 0 to 1 are fractions of the image, as the reference gives them, and nebi reads them so.
  (documented, [target data][data]; code, `_on_data_tracking_target_data` in
  [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py))
- The kind flag. nebi calls an entry a pet when bit 0 of its `reserved_state_flags` is set, and the reference says to
  ignore those flags. (code, same function; documented, [target data][data]) The recording shows the flags of each
  entry, but only an animal in view shows whether a pet sets the bit: a person alone says nothing of it.
- The function status. Whether `/status/function/status` arrives, and what its fields hold, next to
  `/status/scheduler/status`. The reference does not list that topic. nebi keeps its `is_locked` apart from the one of
  the scheduler status, and reads it nowhere. (code, `_on_status_function_status` in
  [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py); see [scheduler status](scheduler-status.md))
- The recording version. Whether `/status/camera/status` carries field 27, `record_response_version`, and which value:
  0 is not declared, 1 admits a request without doing it and 2 does it. (documented; see [recordings](recordings.md))
- The severity of a fault. What the robot sends in `severity` of an event and in `severities` of a snapshot, against the
  table that nebi falls back on. It needs a fault that is active while the tool runs. Whether an event whose severity is 0
  sets the field at all needs an event that the robot sends with that number, a fault that it reports as info, and the
  recording cannot bring one about. (code; [health codes](health-codes.md); [issue 115][i115])
- The lost entry. Whether the list keeps the entry of a person who left the image, for how long, and whether its box is
  frozen. It was seen for about 4 s during a Spotlight. (observed, LZ100 V26.11.19.01, 2026-12-20, [issue 10][i10]) Only
  if the robot keeps one while nothing is selected: that is not verified.

After [issue 113][i113] changes the query of the connection (it goes without a header), the file also shows whether the
robot answers it with `/status/hms/active_snapshot`, and what the `recovery_state` of that snapshot holds.

Read the file, then post numbers only: the units of the boxes, the flags of each entry, whether the function status and
field 27 arrive and what they hold, what the list keeps after the person left, any `severity`, and any fault.

## What it cannot do

- It records only the topics that nebi lists. A message on a topic that nebi does not know is dropped before it reaches
  any listener, the tool's included. (code, `_dispatch_decoded` in
  [`zenoh_bus.py`](../../nebi-lib/src/nebi/transport/zenoh_bus.py))
- It cannot tell how bit 59 works, whether the robot reads it as a level or as a change, since that takes a joystick
  word of nebi's own.
- It cannot tell what 0, 1 and 2 select on `/cmd/tracking/model_switch_cmd`, the Detect numbers, since that takes a
  request.
- It cannot tell whether the robot stands up with the charging cable plugged in, since that takes a stand-up.

Those checks stay on [issue 10][i10].

## The file

- One JSON line for each message: `t` is the arrival time in Unix seconds, then `topic`, `seq` (the sequence number of
  the header, 0 when it has none) and `data`, the fields that the message sets. A field that a message leaves out is not
  written, so an optional field that is absent is not read as 0, and one that is set to 0 is written as 0. (code,
  [`tap.py`](../../nebi-cli/src/nebi_cli/tap.py))
- A `bytes` field is written in hex and cut at 256 bytes, with its length after it (`...(300 bytes)`). A recording would
  otherwise fill a disk with audio and images. So a long `bytes` field is not whole in the file. (code, `MAX_BYTES`)
- The file is new, readable by its owner only and never replaces another. Without `-o FILE` it goes in `taps/` of
  `~/.cache/pynebi`, named after the time. The `.gitignore` of this repository lists `taps/` and `tap-*.jsonl`, so that
  a recording made inside a clone is not committed by accident. (code, `create_file` and `default_output` in
  [`tap.py`](../../nebi-cli/src/nebi_cli/tap.py))
- It ends after `--duration` seconds (600; 0 for no limit) or on Ctrl-C, and the command prints the file, how it ended
  and the count of messages per topic, received and sent. It also ends, and exits with 1, when the link is lost, since a
  new session has a new bus and a recording with a gap in it cannot be trusted, or when a write fails. (code, `record`)
- The file stays on your computer. Read it before you post any part of it: the command says why when it ends. (code,
  `FILE_WARNING` in [`tap.py`](../../nebi-cli/src/nebi_cli/tap.py)) Post numbers only.

## Where nebi differs

- A session that drives nothing sends 5 joystick words a second, one in each heartbeat, where the reference asks for 50.
  (documented, [joystick][joy]; code, `_maintenance_loop` in
  [`ucp.py`](../../nebi-lib/src/nebi/transport/ucp.py)) Whether the robot counts that as control input is not checked.
  No ticket yet.
- A session that sent no joystick word at all, so that it could not change a robot that something else changed, would
  take a change of the transport. No ticket yet.

## Not checked

- What the robot does with a session that sends no frame of the motion layer, and whether it reports a fault for it,
  `0xF0030402` above all. The robot counts the joystick as lost after 500 ms with no new word. (documented,
  [joystick][joy] and [quick start][quick]; after [issue 112][i112] and [issue 10][i10])
- Whether the hold words of such a session stand up, fold or unpause an LZ100 whose posture or pause something else
  changed, as the simulator does.
- Whether the robot publishes the joystick words of the transport as `/cmd/rc/joystick`.
- Whether the first status report of an LZ100 reaches nebi before or after the robot acts on the first heartbeat, so
  whether the warning above can tell a robot that something else changed from one that the heartbeat changed: it only
  helps if a robot reports its posture before it acts on the first heartbeat (after [issue 123][i123] and
  [issue 10][i10]).
- Whether an LZ100 keeps its posture when bit 59 of the first heartbeat is the answer of a person and the latch says
  the opposite, as the simulator does, and what it does with a wrong answer (after [issue 124][i124] and
  [issue 10][i10]).
- What the LZ100 sends for any of the six points above. That is what the recording is for.
- Whether the file holds what the command warns about when it ends.

[data]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/data/tracking/target_data
[joy]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/rc/joystick
[quick]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#quick-start
[hms]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/hms-fault-codes.en.md
[i10]: https://github.com/mmaudet/nebi/issues/10
[i75]: https://github.com/mmaudet/nebi/issues/75
[i112]: https://github.com/mmaudet/nebi/issues/112
[i113]: https://github.com/mmaudet/nebi/issues/113
[i115]: https://github.com/mmaudet/nebi/issues/115
[i123]: https://github.com/mmaudet/nebi/issues/123
[i124]: https://github.com/mmaudet/nebi/issues/124
