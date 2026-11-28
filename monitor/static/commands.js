// The monitor's command controls (spec 9.4). The page only names an action and
// its values: the server builds the topic and message, and refuses everything
// unless armed. Controls are built from what each board reports it has.
"use strict";

async function post(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const reply = await response.json();
  // Some commands need a yes first.
  if (response.status === 409) {
    if (!window.confirm(reply.confirm)) return null;
    return post(path, { ...body, confirmed: true });
  }
  if (!response.ok) throw new Error(reply.error);
  return reply;
}

function report(text, failed = false) {
  const node = document.getElementById("result");
  node.textContent = text;
  node.className = failed ? "failed" : "";
}

async function request(path, body) {
  try {
    const reply = await post(path, body);
    if (reply && reply.sent) {
      report(`Sent ${reply.sent} ${JSON.stringify(reply.message)}`);
    } else if (!reply) report("Not sent");
  } catch (error) {
    report(`Not sent: ${error.message}`, true);
  }
}

const command = (board, action, values = {}) =>
  request("/api/command", { board, action, values });

// ---- small building blocks

function btn(label, onclick) {
  const node = el("button", { type: "button", text: label });
  node.addEventListener("click", onclick);
  return node;
}

function number(label, value = "", min = 0, max = 100000) {
  const input = el("input", { type: "number", min, max, "aria-label": label });
  input.value = value;
  return { input, node: el("label", { text: `${label} ` }, input),
    // An empty box means "leave it to the board".
    read: () => (input.value === "" ? undefined : Number(input.value)) };
}

function pick(label, options) {
  const input = el("select", { "aria-label": label });
  for (const [value, text] of options) input.append(el("option", { value, text }));
  return { node: input, read: () => input.value };
}

function colour(label, value = "#ffffff") {
  const input = el("input", { type: "color", "aria-label": label });
  input.value = value;
  return { node: input, read: () => [1, 3, 5].map(
    (i) => parseInt(input.value.slice(i, i + 2), 16)) };
}

function textBox(label, placeholder) {
  const input = el("textarea", { "aria-label": label, placeholder });
  return { node: input, read: () => input.value };
}

// ---- controls for each kind of port

const PORT_CONTROLS = {
  candle: (board, port) => {
    const time = number("for ms", "", 1);
    return [
      btn("On", () => command(board, "candle",
        { port, on: true, duration_ms: time.read() })),
      time.node,
      btn("Off", () => command(board, "candle", { port, on: false })),
    ];
  },
  output: (board, port, state) => ["a", "b"].flatMap((signal) => {
    const name = state[`signal_${signal}`] || signal.toUpperCase();
    const time = number(`${name} pulse ms`, 200, 1, 60000);
    const set = (value, extra = {}) =>
      command(board, "output", { port, signal, value, ...extra });
    return [el("span", {},
      btn(`${name} high`, () => set("high")), btn(`${name} low`, () => set("low")),
      time.node, btn("Pulse", () => set("pulse", { pulse_ms: time.read() })))];
  }),
  demon_knocker: (board, port, state) => {
    const knocker = state.knocker;
    const knocks = number("knocks", 1, 1, 20);
    const pixel = colour("LED colour");
    return [
      knocks.node,
      btn("Knock", () => command(board, "knock", { knocker, knocks: knocks.read() })),
      pixel.node,
      btn("Set LED", () => command(board, "led", { knocker, pixel: pixel.read() })),
      btn("LED off", () => command(board, "led_off", { knocker })),
      btn("All off", () => command(board, "knocker_off", { knocker })),
    ];
  },
};

function clockControls(board, port) {
  const numbers = el("input", { type: "text", "aria-label": "Clock numbers",
    placeholder: "1,3,12", size: 10 });
  const pixel = colour("Clock colour", "#0000ff");
  const list = () => numbers.value.split(",").filter((x) => x.trim()).map(Number);
  return [
    numbers, pixel.node,
    btn("Show", () => command(board, "clock",
      { port, show: "on", numbers: list(), color: pixel.read() })),
    btn("Hide", () => command(board, "clock", { port, show: "off", numbers: list() })),
    btn("All off", () => command(board, "clock_off", { port })),
  ];
}

function buildControls(board, state) {
  const parts = [];
  const onOff = (label, action) => row(label, "",
    btn("On", () => command(board, action, { enabled: true })),
    btn("Off", () => command(board, action, { enabled: false })));
  if (state.prop_5v_enabled !== null) parts.push(onOff("Switched 5V", "power"));
  parts.push(onOff("Relay", "relay"));
  parts.push(row("Status", "", btn("Refresh", () => command(board, "status"))));
  for (const [key, value] of Object.entries(state.ports || {})) {
    const port = Number(key);
    let controls = null;
    if ("pixel_count" in value && "numbers_on" in value) {
      controls = clockControls(board, port);
    } else if (PORT_CONTROLS[value.mode]) {
      controls = PORT_CONTROLS[value.mode](board, port, value);
    }
    if (controls) parts.push(row(`Port ${port}`, value.prop || "", ...controls));
  }
  for (const { lock, port } of state.latch_locks || []) {
    const time = number("ms", "", 1, 10000);
    parts.push(row(`Lock ${lock}`, `port ${port}`, time.node, btn("Open", () =>
      command(board, "latch", { lock, duration_ms: time.read() }))));
  }
  if (Object.values(state.ports || {}).some((p) => p.mode === "demon_knocker")) {
    const steps = textBox("Sequence steps",
      '[{"action": "knocker", "knocker": 1, "knocks": 2, "after_ms": 500},\n' +
      ' {"action": "led", "led": 2, "pixel": [255, 0, 0]}]');
    parts.push(row("Sequence", "JSON steps", steps.node,
      btn("Send", () => command(board, "sequence", { steps: steps.read() })),
      btn("Stop", () => command(board, "sequence_stop"))));
  }
  const volume = number("volume", "", 0, 30);
  const track = number("track", "", 1, 65535);
  parts.push(row("Audio", "", volume.node, track.node,
    btn("Send", () => command(board, "audio",
      { volume: volume.read(), track: track.read() })),
    btn("Stop", () => command(board, "audio", { stop: true }))));
  if (state.doorknob) {
    const sequence = textBox("Dial combination",
      '[{"target": 0, "direction": "cw", "min_travel": 0}]');
    const save = el("input", { type: "checkbox" });
    parts.push(row("Dial", "", btn("Reset progress",
      () => command(board, "dial_reset"))));
    parts.push(row("Combination", "JSON steps", sequence.node,
      el("label", {}, save, " save on the board"),
      btn("Set", () => command(board, "dial_config",
        { sequence: sequence.read(), save: save.checked }))));
  }
  return parts;
}

// What decides which controls a board has: rebuild them only if this changes.
function layoutOf(state) {
  return JSON.stringify([
    state.prop_5v_enabled === null, Boolean(state.doorknob),
    (state.latch_locks || []).map((l) => [l.lock, l.port]),
    Object.entries(state.ports || {}).map(([n, p]) =>
      [n, "pixel_count" in p ? "clock" : p.mode, p.knocker, p.signal_a, p.signal_b]),
  ]);
}

function showControls(column, id, board, data) {
  let box = column.querySelector("details.commands");
  if (!board.state) return;
  const layout = layoutOf(board.state);
  if (!box || box.dataset.layout !== layout) {
    const fresh = el("details", { class: "commands" },
      el("summary", { text: `Commands for ${id}` }), el("fieldset"));
    fresh.dataset.layout = layout;
    fresh.lastChild.append(...buildControls(id, board.state));
    if (box) {
      fresh.open = box.open;
      box.replaceWith(fresh);
    } else column.append(fresh);
    box = fresh;
  }
  box.querySelector("fieldset").disabled = !(
    data.connected && data.armed_seconds !== null && board.health === "online");
}

// ---- arming

let armed = false;

function showArming(data) {
  armed = data.armed_seconds !== null;
  const bar = document.getElementById("armbar");
  const button = document.getElementById("arm");
  bar.classList.toggle("armed", armed);
  button.textContent = armed ? "Disarm" : "Arm commands";
  button.setAttribute("aria-pressed", String(armed));
  button.disabled = !data.connected;
  const left = data.armed_seconds;
  document.getElementById("armed-text").textContent = armed
    ? `ARMED: disarms in ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`
    : "Disarmed: nothing can be sent";
}

function disableCommands() {
  document.querySelectorAll("details.commands fieldset, #arm").forEach(
    (node) => { node.disabled = true; });
}

document.getElementById("arm").addEventListener("click",
  () => request("/api/arm", { armed: !armed }));
