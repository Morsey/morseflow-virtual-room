// The firing log: newest first. The panel server keeps and tidies it; this only
// shows it. Loaded before panel.js, and uses valueParts() from outputs.js.
"use strict";

let shownFirings = null; // the version of the log on screen

function firingsStale() {
  shownFirings = null;
}

function clockTime(seconds) {
  const when = new Date(seconds * 1000);
  const ms = String(when.getMilliseconds()).padStart(3, "0");
  return `${when.toTimeString().slice(0, 8)}.${ms}`;
}

// What happened, after the board and output names.
function whatHappened(entry) {
  const parts = entry.command // audio: what was asked for says most
    ? [el("span", { text: entry.command.replace("_", " ") })]
    : valueParts(entry, true);
  const notes = [];
  if (entry.pulse_ms !== undefined) notes.push(`for ${entry.pulse_ms} ms`);
  else if (entry.ms !== undefined) notes.push(`(was on ${entry.ms} ms)`);
  if (entry.frames) notes.push(`animation, ${entry.frames} changes`);
  if (entry.repeats) notes.push(`repeating pattern, ${entry.repeats} more changes`);
  return [...parts, ...notes.map((text) => el("small", { text }))];
}

function firingRow(entry) {
  return el("li", {},
    el("time", { text: clockTime(entry.at) }),
    el("span", { text: entry.board }),
    el("strong", { text: entry.name }),
    el("span", { class: "output-value" }, ...whatHappened(entry)));
}

// The board filter offers every board in the configs.
function listFiringBoards() {
  const select = document.getElementById("firing-board");
  const chosen = select.value;
  const options = layouts.map((b) => el("option", { value: b.id, text: b.id }));
  select.replaceChildren(el("option", { value: "", text: "All" }), ...options);
  select.value = layouts.some((b) => b.id === chosen) ? chosen : "";
  firingsStale();
}

function showFirings() {
  // Without the panel server, leave what is already shown.
  if (!room.firings || room.firings_version === shownFirings) return;
  shownFirings = room.firings_version;
  const board = document.getElementById("firing-board").value;
  const rows = room.firings
    .filter((entry) => !board || entry.board === board)
    .reverse().map(firingRow);
  if (!rows.length) rows.push(el("li", { text: "Nothing fired yet." }));
  document.getElementById("firings").replaceChildren(...rows);
}
