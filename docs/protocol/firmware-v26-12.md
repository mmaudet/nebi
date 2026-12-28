# Firmware V26.12

This note holds what open_ineb says of firmware V26.12, on which nebi has not been checked: its release, the Mondo app
it needs, and what it does to the robot's anti-rollback fuses. Nobody checked any of it here, so every fact is an
assumption. How the statuses and sources are written is explained in the [index](README.md).

## What open_ineb says

[open_ineb][ineb] is a community project on the Beni. Its repository has no licence, so nothing is copied from it, and
each fact is written here in our own words. The links go to the sections of its notes at commit 130d294, the one that
was read.

- It says that V26.12 was released on 2026-12-22. (assumption; [release notes][ineb-notes])
- It says that V26.12 requires version 1.0.200 of the Mondo app. (assumption; [release notes][ineb-notes])
- It says that an update to V26.12 burns the robot's anti-rollback fuses, and that a robot on which that has happened
  cannot install V26.11.19.01 again. The claim covers the version V26.12.22.61. It does not come from a robot that was
  updated: open_ineb read the update package offline and never flashed it. The package's own settings switch on the
  update of the rollback counters, the rollback index of its `vbmeta.img` goes from 0 to 1, and the bootloader refuses
  an image whose index is lower than the stored one. The fuses burn once the robot has installed the version and
  confirmed that it works. (assumption; [release notes][ineb-notes] and [security matrix][ineb-matrix])
- Its guide to safe firmware says it more softly: the confirmation after the first boot of that version can raise the
  counter, and installing it without care risks blocking a return to V26.11, V26.10 or V26.09 for good. (assumption;
  [section 1.4 of the guide][ineb-guide])

## Where nebi differs

- Nothing is known. nebi has not been checked on V26.12, so nobody has found where its code and a robot on V26.12
  differ. [Issue 99][i99] collects the reports of the [checklist](../guides/lz100-v26-12-checklist.md).

## Not checked

- Whether an update to V26.12 burns the fuses, at which step, and whether a robot can go back to V26.11.19.01 after it.
- Whether the package that the Mondo app gives to an LZ100 is the one that open_ineb read: its changelog calls the
  packages that it read `lz110` ones.
- Whether nebi works on V26.12. The checklist has the checks, and [issue 99][i99] the reports.

[i99]: https://github.com/mmaudet/nebi/issues/99
[ineb]: https://github.com/k5njm/open_ineb
[ineb-notes]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/firmware_changelog.md#v26122261-u3%E8%BF%87%E6%B8%A1%E5%8C%85-released-2026-12-22-requires-mondo-app-v10200
[ineb-matrix]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/firmware_changelog.md#1-release-security--partition-matrix
[ineb-guide]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/safe_custom_firmware_guide.md#14-v26122261-u3-transition-package--sk3--full7--anti-rollback-efuse-lockdown
