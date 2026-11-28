// The room monitor (spec 9.4): shows what the boards publish. The command
// controls are in commands.js. Text from the room is only set with textContent.
"use strict";

// A pulse or command is highlighted for this long.
const RECENT_S = 3;
let showAllEvents = false;

function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name === "text") node.textContent = value;
    else node.setAttribute(name, value);
  }
  node.append(...children.filter(Boolean));
  return node;
}

function chip(text, lit = false, alert = false) {
  const kind = "chip" + (lit ? " lit" : "") + (alert ? " alert" : "");
  return el("span", { class: kind, text: String(text) });
}

function row(name, detail, ...parts) {
  const title = el("span", { class: "name", text: name });
  if (detail) title.append(el("small", { text: String(detail) }));
  return el("div", { class: "row" }, title, ...parts);
}

function swatch(colour) {
  const node = el("span", { class: "swatch", title: `colour ${colour}` });
  if (Array.isArray(colour)) node.style.backgroundColor = `rgb(${colour.join(",")})`;
  return node;
}

// ---- ports, by the mode each one reports

function clockFace(port) {
  const face = el("div", { class: "clock" });
  const on = new Set(port.numbers_on || []);
  for (let n = 1; n <= 12; n++) {
    const mark = el("span", { text: String(n) });
    const radians = (n * Math.PI) / 6;
    mark.style.left = `${60 + 48 * Math.sin(radians)}px`;
    mark.style.top = `${60 - 48 * Math.cos(radians)}px`;
    const lit = port.mode === "test_flash" ? port.current_pixel === n : on.has(n);
    if (lit && Array.isArray(port.color)) {
      mark.style.backgroundColor = `rgb(${port.color.join(",")})`;
      mark.style.color = "#fff";
    }
    face.append(mark);
  }
  return face;
}

const distance = (sensor) =>
  sensor.distance_mm === null || sensor.distance_mm === undefined
    ? "–" : `${sensor.distance_mm} mm`;

const PORT_VIEWS = {
  output: (p) => ["a", "b"].map((s) => chip(
    `${p["signal_" + s] || s.toUpperCase()} ${p[s] ? "high" : "low"}` +
    (p[s + "_pulse_active"] ? " (pulse)" : ""), p[s])),
  rfid_input: (p) => [chip(p.rfid, p.rfid === "correct",
    p.rfid === "wrong" || p.rfid === "invalid")],
  switch_input: (p) => [chip(p.active ? "active" : "inactive", p.active)],
  dual_switch_input: (p) => (p.inputs || []).map((i) => chip(
    `${i.prop || i.signal}: ${i.active ? "active" : "inactive"}`, i.active)),
  candle: (p) => [chip(p.candle_on ? "candle on" : "candle off", p.candle_on),
    chip(p.sensor_active ? "sensor active" : "sensor idle", p.sensor_active)],
  cross_drop: (p) => [
    chip(p.solenoid_pulse_active ? "dropping" : "solenoid off", p.solenoid_pulse_active),
    chip(`reed ${p.reed && p.reed.active ? "active" : "inactive"}`, p.reed && p.reed.active)],
  demon_knocker: (p) => [
    chip(p.solenoid_on ? "knocking" : "still", p.solenoid_on), swatch(p.pixel)],
  latch_locks: (p) => (p.locks || []).map((l) => chip(
    `lock ${l.lock}${l.open_pulse_active ? " opening" : ""}`, l.open_pulse_active)),
  tof: (p) => [chip(p.status, false, p.status === "error"), chip(distance(p)),
    chip(p.near ? "near" : "not near", p.near)],
  reserved: (p) => [el("span", { class: "muted", text: `used by ${p.owner}` })],
};

function portRow(number, port) {
  if (!port || typeof port !== "object") return row(`Port ${number}`, "", chip("?"));
  let parts;
  if ("pixel_count" in port && "numbers_on" in port) {
    parts = [clockFace(port), el("span", { class: "muted", text: port.mode })];
  } else if (PORT_VIEWS[port.mode]) {
    parts = PORT_VIEWS[port.mode](port);
  } else {
    parts = [el("span", { class: "muted", text: JSON.stringify(port) })];
  }
  const names = [port.prop, port.sensor].filter((x) => typeof x === "string");
  return row(`Port ${number}`, [...new Set(names)].join(", "), ...parts);
}

// ---- one card per board

function extras(state, board) {
  const parts = [];
  if (state.demon_seals && (state.demon_seals.readers || []).length) {
    const all = state.demon_seals.all_correct;
    parts.push(row("RFID readers", "", chip(all ? "all correct" : "not all correct", all)));
  }
  if (state.bookshelf) {
    const books = (state.bookshelf.books || []).map((b) => chip(
      `${b.book}: ${b.state}`, b.state === "out", b.state === "both"));
    parts.push(row("Bookshelf", state.bookshelf.ready ? "" : "not ready", ...books));
  }
  const knob = state.doorknob;
  if (knob) {
    parts.push(row("Dial", knob.error || "",
      chip(knob.angle_degrees === null ? "–" : `${knob.angle_degrees}°`),
      chip(`step ${knob.step_index} of ${knob.step_count}`),
      chip(knob.solved ? "solved" : "not solved", knob.solved)));
  }
  if (state.sequence && state.sequence.active) {
    parts.push(row("Sequence", "", chip(`step ${state.sequence.step_index + 1}`, true)));
  }
  const { track, volume } = board.audio;
  if (track !== null || volume !== null) {
    parts.push(row("Audio", volume === null ? "" : `volume ${volume}`,
      chip(track === null ? "stopped" : `playing track ${track}`, track !== null)));
  }
  return parts;
}

const HEALTH_CLASS = { online: "good", stale: "warn", "waiting for heartbeat": "warn" };

function boardCard(id, board, connected) {
  const head = el("div", { class: "head" }, el("h2", { text: id }),
    el("span", { class: `health ${HEALTH_CLASS[board.health] || "bad"}`, text: board.health }));
  const facts = [];
  if (board.heartbeat_age !== null) facts.push(`heartbeat ${board.heartbeat_age} s ago`);
  if (board.status && board.status.ip) facts.push(board.status.ip);
  if (!board.expected) facts.push("not in the firmware list");
  head.append(el("span", { class: "muted", text: facts.join(" · ") }));

  // Dimmed when what is shown may no longer be true.
  const old = !connected || board.health === "offline";
  const card = el("article", { class: "board" + (old ? " stale-data" : ""), id }, head);
  const state = board.state;
  if (state) {
    const power = state.prop_5v_enabled;
    card.append(row("Board", "",
      chip(power === null ? "5V not switched" : power ? "5V on" : "5V off", power),
      chip(state.relay_enabled ? "relay on" : "relay off", state.relay_enabled)));
    for (let n = 1; n <= 8; n++) card.append(portRow(n, (state.ports || {})[n]));
    card.append(...extras(state, board));
  }
  if (board.activity.length) {
    card.append(el("h3", { text: "Recent pulses and commands" }), el("ul", {},
      ...board.activity.map((a) => el("li", {
        class: a.age < RECENT_S ? "recent" : "",
        text: `${a.text} (${Math.round(a.age)} s ago)` }))));
  }
  return card;
}

// ---- the page

function banner(data) {
  const node = document.getElementById("banner");
  node.className = `banner ${data.profile}`;
  const title = data.profile === "real" ? "REAL ROOM" : "Virtual room";
  const detail = data.connected ? `connected to ${data.host}`
    : `NOT CONNECTED: what is shown may be out of date. ${data.error || ""}`;
  node.replaceChildren(title, el("small", { text: detail }));
  document.title = `${title} – room monitor`;
}

function eventRows(events) {
  const rows = events.map((e) => el("tr", {},
    el("td", { text: new Date(e.time * 1000).toLocaleTimeString() }),
    el("td", { text: e.board }), el("td", { text: e.event }),
    el("td", { text: JSON.stringify(e.data) })));
  document.getElementById("events").replaceChildren(...rows);
}

// A board that sends something unexpected must not blank the whole page.
function safeCard(id, board, connected) {
  try {
    return boardCard(id, board, connected);
  } catch (error) {
    return el("article", { class: "board", id }, el("h2", { text: id }),
      el("p", { text: `Cannot show this board: ${error.message}` }));
  }
}

// Each board is a column: readings, redrawn every time, above its command
// controls, which stay put so that typing is not interrupted.
function showBoards(data) {
  const main = document.getElementById("boards");
  Object.entries(data.boards).forEach(([id, board], position) => {
    let column = document.getElementById(`column-${id}`);
    if (!column) {
      column = el("div", { class: "board-column", id: `column-${id}` }, el("div"));
      main.insertBefore(column, main.children[position] || null);
    }
    column.firstChild.replaceChildren(safeCard(id, board, data.connected));
    showControls(column, id, board, data);
  });
}

function show(data) {
  banner(data);
  const notice = document.getElementById("notice");
  notice.textContent = data.notice || "";
  notice.hidden = !data.notice;
  showBoards(data);
  showArming(data);
  if (!showAllEvents) eventRows(data.events);
}

document.getElementById("all-events").addEventListener("click", async (event) => {
  showAllEvents = !showAllEvents;
  event.target.textContent = showAllEvents ? "Back to live events" : "Show all kept events";
  if (showAllEvents) {
    const data = await (await fetch("/api/log")).json();
    eventRows(data.events.reverse());
  }
});

const stream = new EventSource("/api/events");
stream.onmessage = (event) => show(JSON.parse(event.data));
stream.onerror = () => { // the browser reconnects by itself
  disableCommands();
  const node = document.getElementById("banner");
  node.className = "banner";
  node.textContent = "Monitor not responding: what is shown is out of date";
  document.querySelectorAll(".board").forEach((b) => b.classList.add("stale-data"));
};
