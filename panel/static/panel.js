// The virtual room control panel (spec 9.1).
//
// The page never assumes a command worked: every control shows what the launcher
// last published, so changes made elsewhere appear too. Text from the room is
// only ever set with textContent, never parsed as HTML.
"use strict";

const SIM = "morseflow-sim";
let room = emptyRoom();
let layouts = [];
let updaters = []; // functions that redraw each control from `room`
let reloadsSeen = null;

// What is known before, or without, the panel server.
function emptyRoom() {
  return { connected: false, boards: {}, views: {}, outputs: {}, changes: {}, log: [] };
}

// ---- building elements

function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (name === "text") node.textContent = value;
    else node.setAttribute(name, value);
  }
  node.append(...children);
  return node;
}

function button(label, onclick, attributes = {}) {
  return el("button", { type: "button", text: label, onclick, ...attributes });
}

// An on/off button. `read` says whether it is on, from what was published.
function toggle(label, read, change) {
  const node = button(label, () => change(node.getAttribute("aria-pressed") !== "true"));
  updaters.push(() => node.setAttribute("aria-pressed", String(Boolean(read()))));
  return node;
}

// A row of buttons of which one is selected.
function segments(options, read, change) {
  const buttons = options.map(([value, label]) => button(label, () => change(value)));
  updaters.push(() => options.forEach(([value], i) =>
    buttons[i].setAttribute("aria-pressed", String(read() === value))));
  return el("span", { class: "segments" }, ...buttons);
}

function row(name, detail, ...controls) {
  const title = el("span", { class: "name", text: name });
  if (detail) title.append(el("small", { text: detail }));
  return el("div", { class: "row" }, title, ...controls);
}

// ---- talking to the panel server

function showError(message) {
  const box = document.getElementById("error");
  box.textContent = message;
  box.hidden = false;
  clearTimeout(showError.timer);
  showError.timer = setTimeout(() => { box.hidden = true; }, 5000);
}

async function post(path, body) {
  try {
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!response.ok) showError((await response.json()).error);
  } catch (error) {
    showError("Cannot reach the panel server");
  }
}

function send(board, suffix, payload) {
  const topic = [SIM, board.site, board.room, board.id, suffix].join("/");
  return post("/api/send", { topic, payload });
}

// ---- what the room says

const status = (board) => room.boards[board.id] || {};
const view = (board) => room.views[board.id] || {};
const launcherRunning = () => Object.keys(room.boards).length > 0;
// Able to receive inputs and board faults.
const awake = (board) =>
  Boolean(status(board).running) && status(board).fault !== "power";

// ---- input controls

function inputControl(board, input) {
  const { port, type, signal } = input;
  const key = String(port) + (signal || "");
  const group = (name) => (view(board)[name] || {})[key];
  if (type === "rfid_input") {
    const options = [["no_card", "No card"], ["correct", "Correct"],
                     ["wrong", "Wrong"], ["invalid", "Invalid"]];
    return segments(options, () => group("rfid"),
      (state) => send(board, `in/rfid/${port}`, { state }));
  }
  if (type === "candle") {
    return toggle("Sensor active", () => group("candle"),
      (active) => send(board, `in/candle/${port}`, { sensor_active: active }));
  }
  if (type === "tof") return tofControl(board, port);
  return toggle("Active", () => group("switch"), (active) => send(
    board, `in/switch/${port}`, signal ? { active, signal } : { active }));
}

function tofControl(board, port) {
  const send_ = (payload) => send(board, `in/tof/${port}`, payload);
  const slider = el("input", { type: "range", min: 0, max: 2000, step: 5,
    "aria-label": `Distance for port ${port}` });
  const shown = el("span", { class: "value" });
  let dragging = false;
  slider.addEventListener("input", () => {
    dragging = true;
    shown.textContent = `${slider.value} mm`;
  });
  slider.addEventListener("change", () => {
    dragging = false;
    send_({ distance_mm: Number(slider.value) });
  });
  const out = toggle("Out of range",
    () => (view(board).tof || {})[port] === "out_of_range",
    (on) => send_(on ? { out_of_range: true } : { distance_mm: Number(slider.value) }));
  updaters.push(() => {
    const value = (view(board).tof || {})[port];
    if (dragging) return; // do not pull the slider from under the pointer
    if (typeof value === "number") slider.value = value;
    shown.textContent = typeof value === "number" ? `${value} mm` : "";
  });
  return el("span", { class: "inline" }, slider, shown, out);
}

function bookshelfControl(board) {
  const books = el("div", { class: "books" });
  for (let n = 1; n <= 10; n++) {
    const select = el("select", { onchange: (event) =>
      send(board, `in/book/${n}`, { state: event.target.value }) });
    for (const state of ["in", "out", "between", "both"]) {
      select.append(el("option", { value: state, text: state }));
    }
    updaters.push(() => { select.value = (view(board).books || {})[n] || "in"; });
    books.append(el("label", { text: `Book ${n}` }, select));
  }
  return el("div", {}, el("h3", { text: "Bookshelf" }), books);
}

// ---- the dial: drag or click to turn it; the pointer shows where it really is

function svg(tag, attributes, text) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

function dialControl(board) {
  // With a sign of -1, the firmware's "clockwise" lowers the angle, so the
  // face is mirrored to keep clockwise on screen meaning clockwise.
  const sign = board.dial.clockwise_sign;
  const onScreen = (angle) => (((angle * sign) % 360) + 360) % 360;
  const face = svg("svg", { viewBox: "-60 -60 120 120", role: "img",
    "aria-label": "Doorknob dial" });
  face.append(svg("circle", { r: 40, class: "face" }));
  for (let angle = 0; angle < 360; angle += 30) {
    const turn = `rotate(${onScreen(angle)})`;
    face.append(svg("line", { y1: -40, y2: -35, class: "tick", transform: turn }));
    const radians = (onScreen(angle) * Math.PI) / 180;
    if (angle % 90 === 0) {
      face.append(svg("text", { x: 51 * Math.sin(radians),
        y: -51 * Math.cos(radians) + 3 }, String(angle)));
    }
  }
  const target = svg("circle", { r: 4, cy: -40, class: "target", visibility: "hidden" });
  const pointer = svg("line", { y1: 0, y2: -32, class: "pointer" });
  face.append(target, pointer, svg("circle", { r: 4 }));

  const direction = el("select", { "aria-label": "Direction" });
  for (const [value, label] of [["", "Shortest way"], ["cw", "Clockwise"],
                                ["ccw", "Anticlockwise"]]) {
    direction.append(el("option", { value, text: label }));
  }
  const angle = el("input", { type: "number", min: 0, max: 359, step: 1, value: 0,
    "aria-label": "Target angle" });
  const rate = el("input", { type: "number", min: 1, max: 1000, value: 120,
    "aria-label": "Degrees per second" });
  const shown = el("strong", {});
  const markTarget = (degrees) => {
    target.setAttribute("transform", `rotate(${onScreen(degrees)})`);
    target.setAttribute("visibility", "visible");
  };
  const turnTo = (degrees) => {
    markTarget(degrees);
    angle.value = degrees;
    const payload = { angle_degrees: degrees, rate_dps: Number(rate.value) };
    if (direction.value) payload.direction = direction.value;
    send(board, "in/dial", payload);
  };

  const pointed = (event) => {
    const box = face.getBoundingClientRect();
    const x = event.clientX - box.left - box.width / 2;
    const y = event.clientY - box.top - box.height / 2;
    const screen = (Math.atan2(x, -y) * 180) / Math.PI;
    return Math.round(onScreen(screen)) % 360;
  };
  let dragging = false;
  face.addEventListener("pointerdown", (event) => {
    if (!awake(board)) return;
    dragging = true;
    face.setPointerCapture(event.pointerId);
    markTarget(pointed(event));
  });
  face.addEventListener("pointermove", (event) => {
    if (dragging) markTarget(pointed(event));
  });
  face.addEventListener("pointerup", (event) => {
    if (!dragging) return;
    dragging = false;
    turnTo(pointed(event)); // sent once, on release
  });

  const box = el("div", { class: "dial" }, face, el("div", { class: "dial-controls" },
    el("div", {}, "Now ", shown), direction,
    el("label", {}, "To ", angle, "° ",
      button("Turn", () => turnTo(Number(angle.value)))),
    el("label", {}, "At ", rate, "°/s")));
  updaters.push(() => {
    const now = view(board).dial;
    pointer.setAttribute("transform", `rotate(${onScreen(now || 0)})`);
    shown.textContent = now === undefined ? "–" : `${now}°`;
    box.classList.toggle("disabled", !awake(board));
  });
  return el("div", {}, el("h3", { text: "Doorknob dial" }), box);
}

// ---- faults (spec 9.2)

const faults = (board) => view(board).faults || {};

// crash and power act on the whole board; the launcher carries them out.
function offlineFault(board, mode, label) {
  const node = toggle(label, () => status(board).fault === mode,
    (enabled) => send(board, "fault/offline", { mode, enabled }));
  updaters.push(() => {
    const { running, fault } = status(board);
    // On offer to a running board, or to end the fault it already has.
    node.disabled = !(fault === mode || (running && !(mode === "power" && fault)));
  });
  return node;
}

function networkFault(board) {
  const seconds = el("input", { type: "number", min: 1, max: 3600, value: 10,
    "aria-label": "Seconds" });
  const cut = toggle("Cut network", () => faults(board).network, (enabled) =>
    send(board, "fault/network", enabled
      ? { enabled, duration_ms: Math.round(Number(seconds.value) * 1000) }
      : { enabled }));
  return row("Network", "", cut, el("label", {}, "for ", seconds, " s"));
}

function stuckFault(board) {
  const rows = board.stuck_ports.map((port) => {
    const selects = ["a", "b"].map((signal) => {
      const select = el("select", { "aria-label": `Port ${port} signal ${signal}`,
        onchange: (event) => {
          const value = event.target.value;
          send(board, `fault/stuck/${port}`,
               { [signal]: value === "" ? null : Number(value) });
        } });
      for (const [value, label] of [["", "free"], ["0", "stuck low"],
                                    ["1", "stuck high"]]) {
        select.append(el("option", { value, text: label }));
      }
      updaters.push(() => {
        const held = (faults(board)[`stuck/${port}`] || {})[signal];
        select.value = held === undefined ? "" : String(held);
      });
      return el("label", {}, `${signal.toUpperCase()} `, select);
    });
    return row(`Port ${port}`, "", ...selects);
  });
  return el("div", {}, el("h3", { text: "Stuck pins" }), ...rows);
}

function faultSection(board) {
  const sensors = board.inputs.filter((input) => input.type === "tof").map(
    ({ port, label }) => row(`ToF port ${port}`, label, toggle("Sensor missing",
      () => faults(board)[`tof/${port}`],
      (enabled) => send(board, `fault/tof/${port}`, { enabled }))));
  if (board.dial) {
    sensors.push(row("Dial sensor", "", toggle("Read error", () => faults(board).dial,
      (enabled) => send(board, "fault/dial", { enabled }))));
  }
  const bad = button("Send a bad command",
    () => post("/api/malformed", { board: board.id }));
  const summary = el("summary", { text: "Faults" });
  updaters.push(() => summary.classList.toggle("active",
    Boolean(status(board).fault) || Object.keys(faults(board)).length > 0));
  return el("details", {}, summary,
    row("Board", "", offlineFault(board, "crash", "Crashed"),
        offlineFault(board, "power", "Power pulled")),
    enabledWhen(() => awake(board), networkFault(board), ...sensors,
                row("Command", "bad JSON on cmd/relay", bad), stuckFault(board)));
}

// ---- launcher controls (spec 9.3)

function launcherCommand(board, command) {
  const topic = [SIM, board.site, board.room, "_launcher", "cmd"].join("/");
  return post("/api/send", { topic, payload: command });
}

function processControls(board) {
  const action = (name, label, allowed) => {
    const node = button(label, () => launcherCommand(board, { [name]: board.id }));
    updaters.push(() => { node.disabled = !(launcherRunning() && allowed()); });
    return node;
  };
  const running = () => Boolean(status(board).running);
  const controls = [
    action("start", "Start", () => !running()),
    action("stop", "Stop", running),
    action("restart", "Restart", () => true),
  ];
  if (board.dial) {
    controls.push(action("clear_state", "Clear saved dial code", () => true));
  }
  return el("div", { class: "row" }, ...controls);
}

// The launcher announces a reload in its log; the page then reads the new layout.
function reloadIfAnnounced() {
  const count = room.log.filter(
    (entry) => String(entry.message).startsWith("reloaded")).length;
  if (reloadsSeen !== null && count > reloadsSeen) build();
  reloadsSeen = count;
}

function showLog() {
  const entries = room.log.slice(-30).reverse().map((entry) => el("li", {
    text: entry.message || `Rejected ${entry.rejected}: ${entry.reason}` }));
  if (!entries.length) entries.push(el("li", { text: "Nothing yet." }));
  document.getElementById("log").replaceChildren(...entries);
}

// ---- one card per board

function badge(board) {
  const node = el("span", { class: "badge" });
  updaters.push(() => {
    const { running, fault, exit_code: code } = status(board);
    let text = running ? "running" : "stopped";
    if (!launcherRunning()) text = "unknown";
    if (fault) text = fault === "power" ? "power off" : "crashed";
    if (code !== undefined) text = `failed (exit ${code})`;
    node.textContent = text;
    node.className = "badge " +
      (fault ? "fault" : running ? "running" : "stopped");
  });
  return node;
}

// Disables everything inside `parts` unless `allowed()`.
function enabledWhen(allowed, ...parts) {
  const node = el("fieldset", {}, ...parts);
  updaters.push(() => { node.disabled = !allowed(); });
  return node;
}

function boardCard(board) {
  const inputs = board.inputs.map((input) => row(
    input.signal ? `Port ${input.port}${input.signal}` : `Port ${input.port}`,
    input.label, inputControl(board, input)));
  const extras = [];
  if (board.books) extras.push(bookshelfControl(board));
  if (board.dial) extras.push(dialControl(board));
  if (!inputs.length && !extras.length) {
    extras.push(el("p", { text: "No simulated inputs." }));
  }
  const head = el("div", { class: "board-head" },
    el("h2", { text: board.id }), badge(board));
  return el("article", { class: "board", id: board.id }, head,
    processControls(board),
    outputSection(board),
    enabledWhen(() => awake(board), ...inputs, ...extras),
    faultSection(board));
}

// ---- the page

function redraw() {
  const connection = document.getElementById("connection");
  if (!room.connected) connection.textContent = "Not connected to the broker";
  else if (!launcherRunning()) connection.textContent = "No launcher is running";
  else connection.textContent = "Connected";
  updaters.forEach((update) => update());
  outputsShown();
  showFirings();
  const reload = document.getElementById("reload");
  reload.disabled = !launcherRunning();
  showLog();
}

async function build() {
  const response = await fetch("/api/layout");
  const data = await response.json();
  if (!response.ok) return showError(data.error);
  layouts = data.boards;
  listFiringBoards();
  updaters = [];
  document.getElementById("boards").replaceChildren(...layouts.map(boardCard));
  redraw();
}

function listen() {
  const events = new EventSource("/api/events");
  events.onmessage = (event) => {
    room = JSON.parse(event.data);
    reloadIfAnnounced();
    redraw();
  };
  events.onerror = () => { // the browser reconnects by itself
    room = emptyRoom();
    firingsStale(); // a restarted server counts its changes from the start
    redraw();
    document.getElementById("connection").textContent = "Panel server not responding";
  };
}

document.getElementById("reload").addEventListener("click", () => {
  // One command per room; boards normally all share one.
  const rooms = new Map(layouts.map((b) => [`${b.site}/${b.room}`, b]));
  rooms.forEach((board) => launcherCommand(board, { reload_configs: true }));
});

document.getElementById("firing-board").addEventListener("change", () => {
  firingsStale();
  showFirings();
});
document.getElementById("firing-clear").addEventListener("click",
  () => post("/api/clear_firings", {}));

build().then(listen);
