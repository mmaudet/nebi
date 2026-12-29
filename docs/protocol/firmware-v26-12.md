# Firmware V26.12

This note holds what open_ineb says of firmware V26.12, on which nebi has not been checked: its release, the Mondo app
it needs, and what it does to the robot's anti-rollback fuses. It also says how an update reaches a robot, from
open_ineb, from Mondo's reference and from nebi's code. Nobody checked what open_ineb says, so each of its facts is an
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

## How an update reaches a robot

Four of open_ineb's files were read: ota_api.md, x5_os_and_services.md, safe_custom_firmware_guide.md and
firmware_changelog.md. open_ineb says that the first was recovered from the Mondo app's compiled code, and that the
second comes from inspecting the images of the robot's firmware. (assumption; [ota_api.md][ineb-ota] and
[x5_os_and_services.md][ineb-x5]) Mondo's [protocol reference][ref], read on 2026-12-29, has 85 topics, and none is
about a firmware update or about `md_gateway`.

- **The package comes from Mondo's cloud, through the app.** The Mondo app, signed in to a Mondo account, asks Mondo's
  cloud API for the latest package, with `POST /app/v1/files/package/latest` on `global-api.mondorobotics.com`, and
  then for a download link, with `POST /app/v1/files/getDownloadUrl`. The API answers 401 to these calls without a
  signed-in session. (assumption; [base URLs][ineb-ota-base], [section 2][ineb-ota-latest] and
  [section 3][ineb-ota-download] of ota_api.md)
- **The app pushes it to the robot.** For V26.12, the app first fetches a key envelope for the robot (below). It sends
  the package over the robot's own hotspot, `192.168.7.1`, with `POST` to `/v2/upgrades/{id}/upload` on the robot's
  `md_upgrade` service. Two topics then carry the command and the progress of the update:
  `/cmd/ota/upgrade_control_req` and `/status/ota/upgrade_progress`. (assumption;
  [section 4 of ota_api.md][ineb-ota-local])
- **The port of the upload service is not settled.** open_ineb says 8080, in [x5_os_and_services.md,
  section 3][ineb-services] (its findings are from V26.10.28.04, checked against V26.11.19.01) and in
  [section 4 of ota_api.md][ineb-ota-local]. It says 8085 too, in [the V26.09.23.03 entry of
  firmware_changelog.md][ineb-v2609] and in [phase 1 of safe_custom_firmware_guide.md][ineb-phase1], which is for
  V26.11.19.01. (assumption) nebi-lib's `OtaHttpClient` defaults to 8088, and so do `AsyncNebiClient` and the cockpit.
  nebi-patch's `DEFAULT_OTA_PORT` is 8085, and the comment above it says "Verified against md_upgrade" and lists
  `:8085`, `/upload`, `/list` and `/files/*`. It names no robot, no firmware and no date, so this note counts it as what
  the code says and not as observed. (code, `OtaHttpClient` in `nebi.http.clients`, `AsyncNebiClient` in `nebi.client`,
  `DEFAULT_PORTS` in `nebi_cockpit.connection_manager` and `DEFAULT_OTA_PORT` in `nebi_patch.uploader`)
- **V26.12 needs a key envelope for each robot, besides the app version above.** The modules of its package are
  encrypted, and opening them takes a key envelope: a key that is specific to the robot, and that the app fetches from
  Mondo's cloud, at `/app/v1/user-device/{sn}/security/ota-key-envelope`, after a challenge that the robot's own secure
  hardware signs. Mondo signs the envelope and wraps it for that robot's own key. The query for the latest package must
  also declare that the app supports two-stage bundles: without that, the cloud answers with error 20008, which says
  that the bundle requires a supported client. (assumption; [section 2][ineb-ota-latest] and
  [section 4][ineb-ota-local] of ota_api.md, and [the V26.12 entry of firmware_changelog.md][ineb-notes])
- **The boot script only confirms the A/B slot.** The robot keeps two copies of its system, the A slot and the B slot,
  boots from one and writes an update into the other. `S99ota_update_check.sh` runs `ota_tool -b` at boot, which
  confirms the slot that the robot booted from, and so ends the bootloader's automatic fallback to the other slot. On
  V26.11.19.01, the script first waits, for up to 180 seconds, until the Mondo applications are ready. None of the four
  files describes it as looking for an update. (assumption; [safe_custom_firmware_guide.md, section 1.2][ineb-slot],
  [x5_os_and_services.md, section 2][ineb-boot] and [the V26.11.19.01 entry of firmware_changelog.md][ineb-v2611])
- **open_ineb describes a link from the robot to Mondo's cloud.** The robot starts `md_gateway` with its other
  services, and open_ineb describes it as the cloud link over MQTT, next to the routing of local services. (assumption;
  [x5_os_and_services.md, section 3][ineb-services]) Mondo's reference says that the start request of the Wi-Fi
  provisioning carries the hostname of an MQTT endpoint, 1 to 127 bytes long, which the robot stores for that attempt,
  and that the provisioning ends with a confirmation from the cloud: the app has to allow a window for it, and a failed
  attempt can report that the cloud did not confirm connectivity. (documented, [start request][ref-start-req],
  [start response][ref-start-rsp] and [result][ref-result-rsp]) nebi sends that start request with no endpoint, and its
  topic catalog lists `/cmd/md_gateway/mqtt_endpoint_update_req`, which Mondo's reference does not list. `nebi pub` and
  `nebi req` refuse that topic without `--force`, since it changes the robot's MQTT endpoint. (code,
  `provision_home_wifi` in `nebi.domains.wifi`, the catalog in `nebi.catalog.topics` and `DESTRUCTIVE_TOPICS` in
  `nebi_cli.system_ops`)
- **open_ineb advises staying offline at first.** The first step of its guide after unboxing is to stay offline, so that
  the official app does not upgrade the firmware automatically before the version that the robot shipped with is known.
  Its warning tells owners not to install an official update before they have archived and audited it. It does not say
  whether offline means the robot, the phone or both. (assumption; [phase 0][ineb-phase0] and [the warning in
  section 1.4][ineb-guide])
- **nebi sends a firmware package, or starts an upgrade, only when it is asked to.** The cockpit's
  `POST /api/system/ota/upload` answers 403 (`MAINTENANCE_DISABLED`) unless the cockpit was started with
  `--allow-maintenance`, which is off by default. `nebi pub` and `nebi req` refuse `/cmd/ota/upgrade_control_req`
  without `--force`. In nebi-patch, which is frozen in this fork, only `upload` and `apply` upload a package, and only
  with `--trigger` do they ask the robot to install it. Its `inspect`, `verify`, `patch` and `status` upload nothing,
  and `status` only reads `/health` and `/list`. (code, `require_maintenance` in `nebi_cockpit.deps`,
  `DESTRUCTIVE_TOPICS` in `nebi_cli.system_ops`, `_cmd_upload`, `_cmd_patch_and_upload` and `_cmd_status` in
  `nebi_patch.cli`)

## Where nebi differs

- Nothing is known of V26.12 itself. nebi has not been checked on V26.12, so nobody has found where its code and a robot
  on V26.12 differ. [Issue 99][i99] collects the reports of the [checklist](../guides/lz100-v26-12-checklist.md).
- The port of the upload service: nebi-lib's 8088 matches neither of open_ineb's ports, 8080 and 8085, and nebi-patch's
  8085 is not nebi-lib's 8088. No ticket yet.
- The method of the upload to `/v2/upgrades/{id}/upload`: [ota_api.md][ineb-ota-local] says `POST` (assumption),
  nebi-lib sends `PUT` with `upload_v2_payload`, and nebi-patch sends `PATCH` with `_upload_v2_tus_once`, with the
  headers of the resumable-upload protocol TUS 1.0.0. nebi-lib's `cancel_v2` posts to `/v2/upgrades/{id}/cancel`, where
  ota_api.md has `/cancel-upload`. A search of the Python files on 2026-12-29 found no call of nebi-lib's three v2
  methods, `create_v2_session`, `upload_v2_payload` and `cancel_v2`, only their definitions. No ticket yet. (code,
  `OtaHttpClient` in `nebi.http.clients` and `_upload_v2_tus_once` in `nebi_patch.uploader`)
- The start request of nebi's provisioning has an empty MQTT endpoint, where the field of the reference takes 1 to 127
  bytes. nebi's list of failure reasons ends at 5 and does not number them as the reference does, so the reference's
  reason 13, that the cloud did not confirm connectivity, would print as `REASON_13`. No ticket yet. (documented,
  [start request][ref-start-req] and [result][ref-result-rsp]; code, `provision_home_wifi` in `nebi.domains.wifi` and
  `WifiProvisionFailReason` in `nebi.types`)

## Not checked

- Whether an update to V26.12 burns the fuses, at which step, and whether a robot can go back to V26.11.19.01 after it.
- Whether the package that the Mondo app gives to an LZ100 is the one that open_ineb read: its changelog calls the
  packages that it read `lz110` ones.
- Whether nebi works on V26.12. The checklist has the checks, and [issue 99][i99] the reports.
- Which port `md_upgrade`'s upload service listens on, on V26.11.19.01, and which method its upload takes. Mondo's
  reference does not say, and [issue 10][i10], where the checks on the reference robot are collected, has no check of
  either.
- Whether the Mondo app can reach the robot over a home network, and not only over its hotspot. The notes describe the
  push over the hotspot and say nothing else.
- Whether the Mondo app asks before it installs a firmware update, and when it looks for one. The notes speak of an
  automatic upgrade and say no more.
- Whether the robot's own link to Mondo's cloud can start an update, and what the robot sends and receives over it. None
  of the sources read here says, and the app is the only path that they show.
- What the robot does with the empty MQTT endpoint that nebi's provisioning sends.
- Whether a robot whose internet access is blocked on the router still works: pairing, connection, telemetry, eyes and
  voice. The reference gives the provisioning of a Wi-Fi network a confirmation from the cloud, so step 2 of the
  [checklist](../guides/lz100-v26-12-checklist.md#2-connection), where `nebi setup-wifi` provisions the robot, may fail
  with the access blocked. (assumption) This check is pending, and the advice of the checklist's section on staying on
  V26.11 follows its result ([issue 105][i105]).

[i99]: https://github.com/mmaudet/nebi/issues/99
[i105]: https://github.com/mmaudet/nebi/issues/105
[i10]: https://github.com/mmaudet/nebi/issues/10
[ref]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md
[ref-start-req]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/nm/wifi_provision_start_req
[ref-start-rsp]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/nm/wifi_provision_start_rsp
[ref-result-rsp]: https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/nm/wifi_provision_result_rsp
[ineb]: https://github.com/k5njm/open_ineb
[ineb-notes]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/firmware_changelog.md#v26122261-u3%E8%BF%87%E6%B8%A1%E5%8C%85-released-2026-12-22-requires-mondo-app-v10200
[ineb-matrix]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/firmware_changelog.md#1-release-security--partition-matrix
[ineb-guide]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/safe_custom_firmware_guide.md#14-v26122261-u3-transition-package--sk3--full7--anti-rollback-efuse-lockdown
[ineb-ota]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/ota_api.md
[ineb-ota-base]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/ota_api.md#base-urls
[ineb-ota-latest]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/ota_api.md#2-query-latest-firmware-package
[ineb-ota-download]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/ota_api.md#3-resolve-presigned-download-url
[ineb-ota-local]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/ota_api.md#4-device-bound-security-envelope--local-installation
[ineb-x5]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/x5_os_and_services.md
[ineb-services]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/x5_os_and_services.md#3-on-robot-services--ipc-architecture
[ineb-boot]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/x5_os_and_services.md#2-boot--init-sequence-etcinitd
[ineb-slot]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/safe_custom_firmware_guide.md#12-what-ota_process-usrhobotbinota_tool-checks
[ineb-phase0]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/safe_custom_firmware_guide.md#phase-0-pre-flight-after-unboxing-zero-flash-risk
[ineb-phase1]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/safe_custom_firmware_guide.md#phase-1-hardware-verified-owner-root-via-latchkey
[ineb-v2609]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/firmware_changelog.md#v26092303-u1-build-20260923-2109
[ineb-v2611]: https://github.com/k5njm/open_ineb/blob/130d29426655444ac4c2ff62bc1082a67c46be28/docs/firmware_changelog.md#v26111901-u26-build-20261118-0158
