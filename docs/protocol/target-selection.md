# Selecting a target

To track somebody, you pick one of the targets the robot detects. This note says what the list of targets holds, the
ways to select one, how to cancel, and what the robot reports back. The [tracking guide](../guides/tracking.md) shows
the buttons and the commands. How the statuses and sources are written is explained in the [index](README.md).

## The list of targets

- The list holds at most 5 targets. Each has an id from 0 to 255, the centre of its box, the width and the height of
  the box, and a state: candidate, tracked or lost. The centre, the width and the height are fractions of the image, from
  0 to 1, the centre counted from the top left. (documented, [target data][data])
- The state is a number: 0 for a person that is only detected, 1 for the one that the user selected, and 2 for that one
  once the robot has lost it. (documented, [target data][data])
- With one person in view, the list arrives at least 17 times a second. With nobody in view: not recorded. (observed,
  LZ100 V26.11.19.01, 2026-12-20, [issue 10][i10])
- When the person walks out of view, the list keeps their last entry for about 4 s, with a box that no longer moves.
  (observed, LZ100 V26.11.19.01, 2026-12-20, [issue 10][i10])

## Three ways to select

All three are one request, `/cmd/tracking/ctrl_cmd`, with a `request_mode`. The answer has a `result`: 0 is success,
1 an invalid id, 2 a target that is not available or was lost. (documented, [select][ctrl] and [answer][ack])

- **By position** (`request_mode` 0): the id and the centre of the target's box. The position is what the robot matches
  on, so it is needed even with a non-zero id. (documented, [select][ctrl]) Tracking started within 0.5 s on
  2026-12-19 and within 0.12 to 0.14 s on 2026-12-20. (observed, LZ100 V26.11.19.01, [issue 10][i10])
- **By id** (`request_mode` 1, called assisted Spotlight): the reference documents it. (documented, [select][ctrl]) With
  target 0 the robot answered with `result` 0 and never tracked. (observed, LZ100 V26.11.19.01, 2026-12-19,
  [issue 10][i10]) A non-zero id was not tried.
- **By point** (`request_mode` 2): a place in the image and id 0, which is how nebi sends it. The reference does not
  define this mode. Tracking started within 0.5 s. (observed, LZ100 V26.11.19.01, 2026-12-19, [issue 10][i10])

A `result` of 0 only says the request was accepted. To know that tracking started, look at the tracking status, and for
Spotlight at the scheduler status. (documented, [answer][ack] and [camera modes][guide])

## Cancel, and no target

- To cancel, send `start_tracking` 0 with the id of the target and both coordinates at 0. (documented, [select][ctrl])
  After Manual and this cancel, the robot was in Manual with no target. (observed, LZ100 V26.11.19.01, 2026-12-19,
  [issue 10][i10])
- The id 255 means "no target". (documented, [tracking status][status])

## What the robot reports back

- The tracking status says whether the robot tracks (`status` 1) and which id (`tracking_id`). (documented,
  [tracking status][status]) With one person in view it arrives once a second, with gaps of 0.97 to 1.07 s. (observed,
  LZ100 V26.11.19.01, 2026-12-20, [issue 10][i10])
- When the target is lost in Spotlight, tracking stops at once and `tracking_id` keeps the id for 4 s, then reads 255.
  The robot goes back to Manual about one second after that, so 5 s after tracking stopped. It did not select the person
  again when they came back later. Seen in one try. A return within the 4 s was not tried. (observed, LZ100
  V26.11.19.01, 2026-12-20, [issue 10][i10])

## What nebi does

- `nebi track <id>`, the Lock button and a click on a person's box select by position. A click elsewhere in the image
  and `nebi track x,y` select by point. (code, `lock_target` and `lock_point` in
  [`tracking.py`](../../nebi-lib/src/nebi/domains/tracking.py))
- nebi never selects by id alone. (code, same functions)
- When it selects a target, a list older than 2 s counts as "nothing in view", and `TARGET_NOT_IN_VIEW` answers. At 17
  lists a second or more, an older list is not what the robot sees now. (code, `TARGET_LIST_MAX_AGE_S`)
- A non-zero `result` raises `SELECTION_REFUSED`. (code, `lock_target`)
- It keeps the state of each entry, which reads 0 when the entry leaves it out. An entry in state 2 is not in view for
  `lock_target`: `TARGET_NOT_IN_VIEW` answers, with a message that says that the robot reported the target lost, and
  nothing is sent. When two entries share an id, the nearest to the point, or the first, is taken among those that are
  not lost. (code, `lock_target` and `_on_data_tracking_target_data`; [issue 114][i114])
- `nebi follow` picks the person to lock among the entries that are not lost, and answers `NO_TARGET` when every entry
  is, with nothing sent. `nebi targets` leaves a lost entry out, since `nebi track` refuses it, and its help says so.
  The cockpit leaves a lost entry out of its list of targets, draws no box for it, and takes a click on its box for a
  click on the picture, which selects the point. `nebi state --full` lists every entry with its `target_state`.
  `nebi state` and `nebi look` list every entry without its state, and the count in the `state` of every reply includes
  it. The commands that look at a person, and the events, read the list as they did. (code, `follow` in
  [`locomotion_ops.py`](../../nebi-cli/src/nebi_cli/locomotion_ops.py), `targets` in
  [`perceive_ops.py`](../../nebi-cli/src/nebi_cli/perceive_ops.py) and `targetsInView` in
  [`core.js`](../../nebi-cockpit/src/nebi_cockpit/static/js/core.js); [issue 114][i114])
- The answer to a cancel is not checked: nobody tried what the robot says when nothing is selected. (code,
  `unlock_target`)
- It reads the width and the height of a box as fractions of the image, as the reference gives them. The cockpit's click
  test uses them so, and `nebi targets` guesses a distance from the height (`distance_estimated` is true). (code,
  `_on_data_tracking_target_data` in [`telemetry.py`](../../nebi-lib/src/nebi/telemetry.py))

## Where nebi differs

- The kind of a target. nebi calls a target a pet when bit 0 of `reserved_state_flags` is set. The reference says to
  ignore those flags. This is an assumption, and nobody checked it on a robot. (code, same function;
  [issue 75][i75])
- A person who left the image stays in the list for 4 s, with a frozen box. nebi's test of the age of the list does not
  reject that entry, and its test of the state rejects it only if the robot marks it lost, with state 2. What state
  that entry carries was not recorded, and nobody tried to select it. A rule for a box that does not move waits for the
  passive recording of the list. (assumption; observed for the list, see above; [issue 75][i75],
  [issue 112][i112] and [issue 114][i114])
- The Detect menu of the Follow tab. It sent 0, 1 or 2 on `/cmd/tracking/model_switch_cmd`, a topic that the reference
  does not list, and called them "People + pets", "People only" and "Pets only". Those labels were nebi's guess. The only
  type that the reference gives is in the tracking status: 0 for a person and 1 for a dog.
  (documented, [tracking status][status]) The menu is now off in the page, with a title that says it is not verified,
  and `switch_target_type`, its route and the body of the route say that nobody checked what 0, 1 and 2 select. The
  simulator reads 0 as all, 1 as people and 2 as pets, and puts that number in the target type of its own tracking
  status, which is nebi's choice too. (code, `switch_target_type` in
  [`tracking.py`](../../nebi-lib/src/nebi/domains/tracking.py), the `select-target-type` menu in
  [`index.html`](../../nebi-cockpit/src/nebi_cockpit/static/index.html) and `target_type_filter` in
  [`robot.py`](../../nebi-lib/src/nebi/sim/robot.py); [issue 75][i75] and [issue 111][i111]) Not checked on a robot.

## Not checked

- What the LZ100 sends for the width and the height of a box. The reference says fractions of the image. A passive
  recording of the list, one of the checks that wait for the robot, reads the units: `nebi tools tap` makes it, by the
  [protocol of the passive recording](passive-recording.md). ([comment 5 of issue 10][c5] and [issue 112][i112])
- What 0, 1 and 2 select on `/cmd/tracking/model_switch_cmd`, and what the robot answers (`ret_code` and
  `current_target_type`). The Detect menu stays off until this is checked. ([comment 5 of issue 10][c5])
- A selection by id with a non-zero id.
- What state the entry of a person who left the image carries during its 4 s, and whether an LZ100 ever sends an entry
  in state 2. The same recording reads it ([issue 112][i112] and [issue 114][i114]).
- What the robot answers to the selection of an entry that it reports lost. The answer has a `result` of 2 for such a
  target (documented, [answer][ack]), and nebi sends nothing for such an entry, so nobody saw what the robot answers.
- A person who comes back into view within 4 s of being lost.
- What the list holds with nobody in view. The same recording reads it ([issue 112][i112]).
- Whether the robot keeps the entry of a person who left the image while nothing is selected. The entry of 4 s was seen
  during a Spotlight, so the same recording reads it only if the robot keeps one ([issue 112][i112]).
- Whether bit 0 of `reserved_state_flags`, which nebi reads as a pet, is set when an animal is in view. The recording
  reads it only with an animal in view ([issue 112][i112]).
- Manual and the cancel of the selection sent together, the cancel before the robot answers Manual: what `nebi stop`,
  `nebi unfollow` and the end of a follow do. ([issue 10][i10] records them one after the other.)

[data]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/data/tracking/target_data
[ctrl]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/tracking/ctrl_cmd
[ack]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/tracking/ctrl_cmd_ack
[status]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/status/tracking/status
[guide]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#camera-mode-guide
[i10]: https://github.com/mmaudet/nebi/issues/10
[c5]: https://github.com/mmaudet/nebi/issues/10#issuecomment-8246433721
[i75]: https://github.com/mmaudet/nebi/issues/75
[i111]: https://github.com/mmaudet/nebi/issues/111
[i112]: https://github.com/mmaudet/nebi/issues/112
[i114]: https://github.com/mmaudet/nebi/issues/114
