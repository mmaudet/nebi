# Protocol notes

What nebi has learned about how the robot behaves: where Mondo Robotics' public reference says nothing, or says
something different. One short note per topic. They are for people who change nebi, and for anyone who wants to know why
it acts as it does. To use nebi, read the [guides](../guides/) instead.

Mondo Robotics publishes the robot's protocol in its [Beni-SDK repository](https://github.com/Mondo-Robotics/Beni-SDK):
a [protocol reference][ref], a [user guide][ug] and a [list of health fault codes][hms]. Those documents are all rights
reserved. The notes link to them and never copy from them: each fact is written here in our own words.

## Notes

- [Camera sub-modes and mission acknowledgement](camera-sub-modes.md): Manual, Spotlight, Follow, and what the robot's
  answer to a request proves.
- [Selecting a target](target-selection.md): the three ways to select, how to cancel, what the robot reports back.
- [The joystick word](joystick-word.md): the 64-bit number that drives the robot, its pause bit and its stand/fold bit,
  and the words that a session sends when it does not drive.
- [Joystick calibration](joystick-calibration.md): the request that starts or stops the calibration of a remote
  controller's joystick, how nebi sends it, and what nobody checked.
- [Scheduler status](scheduler-status.md): the topic that says which mode the robot is in, and whether it stands.
- [Health codes](health-codes.md): how a fault code is built, what nebi's table adds, how a fault clears.
- [Recordings](recordings.md): starting and stopping one, and the one that a hand gesture starts.
- [Microphone source](microphone-source.md): which microphone the robot records the sound of its videos with, and what
  the cockpit's buttons send.
- [Firmware V26.12](firmware-v26-12.md): what open_ineb says of its release, the Mondo app it needs and the
  anti-rollback fuses it burns, how an update reaches a robot, and what nobody checked.
- [Carried state](carried-state.md): how nebi can tell that the robot is lifted, carried or shoved, from its pitch, roll
  and speed, where the limits come from, and what nobody checked.
- [Recording what the robot sends by itself](passive-recording.md): the protocol of `nebi tools tap`, which starts with a
  precondition, what a session sends when it drives nothing, and what the file can settle.

## How a fact is written

Each fact ends with its status and its source, in brackets. For example: (observed, LZ100 V26.11.19.01, 2026-12-20,
[issue 10][i10]).

- **documented**: the public reference says it. The source is a link to its entry.
- **observed**: somebody checked it on a robot. The source gives the model, the firmware and the date, and links the
  issue or the comment that records the check. When only a comment in the code records it, the source says so and names
  the module.
- **inferred**: nobody checked it. It is deduced from the code or from other facts, and the fact says "assumption".
- **code**: for what nebi itself does. The source is the module and the function, never a line number.

Where nebi's code disagrees with a documented or an observed fact, the note says so under "Where nebi differs", with the
link of the ticket. When there is no ticket yet, it says "no ticket yet".

This fork's reference robot is an LZ100 on firmware V26.11.19.01. What was checked on it is collected in
[issue 10][i10].

## Add a note

1. One topic per file in this folder, named after the topic, in lower case with hyphens.
2. Start with one sentence on what the note covers. Then the facts. Then "Where nebi differs" and "Not checked".
3. Give every fact its status and its source. A fact that you cannot source stays out.
4. Link to Mondo's documents and never copy from them. Write the fact in your own words.
5. Name no serial number, no network and no address of a real person. Use documentation addresses (`192.0.2.x`).
6. Add the note to the list above. A guide says in a line what its reader needs, and links to the note for the rest:
   what was tried, how often and when stays in the note.

[ref]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md
[ug]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/MONDO%20SDK%20User%20Guide.en.md
[hms]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/hms-fault-codes.en.md
[i10]: https://github.com/mmaudet/nebi/issues/10
