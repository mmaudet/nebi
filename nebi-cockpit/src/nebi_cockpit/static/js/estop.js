import { $, on, post, toast } from "./core.js";

// The emergency stop. E-STOP, or Esc twice, pauses the robot; sent again, it changes nothing. Only Resume releases the pause.
// The banner that holds Resume follows the status stream, so that every page shows the same state.

const PAUSED = ["Robot paused", "The emergency stop is on. Pressing E-STOP again does not release it: click Resume."];
const UNCONFIRMED = [
  "Emergency stop sent",
  "The robot does not report the pause: it may still move, so keep clear of it. Resume takes the stop back.",
];

export async function triggerEstop() {
  const r = await post("/api/motion/estop");
  if (!r) return;
  if (r.is_paused === true) toast("EMERGENCY STOP: the robot is paused. Resume releases it.");
  else toast(r.hint, "error");
}
on("btn-estop", "click", triggerEstop);

on("btn-resume", "click", async () => {
  const r = await post("/api/motion/resume");
  if (r && r.is_paused !== false) toast(r.hint, r.is_paused ? "error" : "info"); // once it is released, showPause says so
});

/** Show what a status message says of the pause (`isPaused` is null when the robot does not report it). */
export function showPause(isPaused, unconfirmed) {
  const banner = $("estop-banner");
  const shown = isPaused ? PAUSED : unconfirmed ? UNCONFIRMED : null;
  // Whatever ended it: this page, another one, the robot's remote, or the robot itself when its link came back.
  if (!shown && isPaused === false && !banner.classList.contains("hidden")) toast("The robot is no longer paused: it can move again");
  banner.classList.toggle("hidden", !shown);
  if (!shown || $("estop-banner-title").textContent === shown[0]) return; // a screen reader says each change of text
  [$("estop-banner-title").textContent, $("estop-banner-msg").textContent] = shown;
}
