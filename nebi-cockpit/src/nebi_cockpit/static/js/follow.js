import { $, on, post, setSegment, state, touchedAt } from "./core.js";

// Camera mode (Manual / Spotlight), detection target type and positioning mode.

// ---------------------------------------------------------------- follow

export function setFollowActive(sub) {
  state.followSubMode = sub;
  setSegment($("follow-modes"), (b) => Number(b.dataset.submode) === sub);
}

on("follow-modes", "click", async (e) => {
  const b = e.target.closest("[data-submode]");
  if (!b) return;
  touchedAt.set($("follow-modes"), Date.now());
  const before = state.followSubMode;
  setFollowActive(Number(b.dataset.submode));
  const res = await post("/api/tracking/follow_mode", { sub_mode: state.followSubMode }, `Follow mode: ${b.querySelector("strong").textContent}`);
  // The robot did not switch (a refusal toast was shown, never the success one): the button must not claim it did.
  if (res === undefined) setFollowActive(before);
});

on("select-target-type", "change", (e) =>
  post("/api/tracking/target_type", { value: Number(e.target.value) }, `Detecting: ${e.target.selectedOptions[0].text}`)
);
on("select-pnl-mode", "change", (e) =>
  post("/api/tracking/pnl_mode", { value: Number(e.target.value) }, `Positioning: ${e.target.selectedOptions[0].text}`)
);
