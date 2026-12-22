import { $, on, state, toast } from "./core.js";

// The 180° button. The server turns the robot with the yaw stick, and this page holds the turn as it would hold the stick:
// the driving loop (drive.js) repeats "hold" at every tick, so the turn ends when the page is closed, hidden or frozen, as it
// does on a stick, on E-STOP or with the link. The server answers on the same socket when the turn is over.

const ENDED_BY = {
  emergency_stop: "emergency stop",
  stopped: "stopped",
  taken_over: "a stick or another turn took over",
  link_lost: "the link to the robot is lost",
};

let turning = false;

function send(action) {
  if (state.wsControl?.readyState !== WebSocket.OPEN) return false;
  state.wsControl.send(JSON.stringify({ type: "turn", action }));
  return true;
}

function setTurning(value) {
  turning = value;
  $("btn-turn180").disabled = value;
}

on("btn-turn180", "click", () => {
  if (send("start")) setTurning(true);
  else toast("Not connected to the cockpit", "error");
});

export const holdTurn = () => turning && send("hold");
export const stopTurn = () => turning && send("stop");

/** The turn is over: `answer` is what the server says of it, or nothing when the socket closed. */
export function turnEnded(answer) {
  setTurning(false);
  if (!answer) return;
  if (!answer.ok) toast(answer.error?.hint ? `${answer.detail} — ${answer.error.hint}` : answer.detail, "error");
  else if (answer.stopped_reason === "done") toast("Turned by about 180°");
  else toast(`Turn ended after about ${Math.round(answer.estimated_deg)}°: ${ENDED_BY[answer.stopped_reason]}`, "info");
}
