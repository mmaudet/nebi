import { $, on, post, setSegment, toast } from "./core.js";

// Sound tab: sound effects, audio file playback, voice wake-up, wireless mics (eye LEDs: eyes.js).

// ---------------------------------------------------------------- audio

on("sfx-list", "click", (e) => {
  const b = e.target.closest("[data-sfx]");
  if (b) post("/api/audio/sound_effect", { value: Number(b.dataset.sfx) }, `Played ${b.dataset.name}`);
});
on("btn-audio-play", "click", () => {
  const p = $("audio-path").value.trim();
  if (!p) return toast("Enter an audio file path on the robot", "info");
  post("/api/audio/play_file", { audio_path: p, play_action: 1 }, `Playing ${p}`);
});
on("btn-audio-stop", "click", () =>
  post("/api/audio/play_file", { audio_path: $("audio-path").value.trim(), play_action: 0 }, "Audio stopped")
);
on("chk-voice-wakeup", "change", (e) => post("/api/audio/voice_wakeup", { enabled: e.target.checked }, `Voice wake-up ${e.target.checked ? "on" : "off"}`));
on("btn-mic-scan", "click", () => post("/api/audio/mic/scan", { enabled: true }, "Scanning for wireless mics…"));
// The robot's microphone sources, as Mondo's protocol reference numbers them in /cmd/mic/source_select_req: 0 turns all audio
// capture off (this tab has no button for it), 1 selects the built-in microphone, 2 a Bluetooth one, which needs its address.
// https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/mic/source_select_req
const MIC_KIND = { builtIn: 1, bluetooth: 2 };
on("btn-mic-builtin", "click", async () => {
  if (await post("/api/audio/mic/select", { kind: MIC_KIND.builtIn, mac: "" }, "Using built-in mic array"))
    setSegment($("mic-source"), (b) => b.id === "btn-mic-builtin");
});
on("btn-mic-ble", "click", async () => {
  const mac = $("mic-mac").value.trim();
  if (!mac) return toast("Type the address of the wireless microphone", "error");
  if (await post("/api/audio/mic/select", { kind: MIC_KIND.bluetooth, mac }, `Using lav mic ${mac}`))
    setSegment($("mic-source"), (b) => b.id === "btn-mic-ble");
});
