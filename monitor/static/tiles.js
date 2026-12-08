// One tile for each prop a board reports: its status, and the commands for it.
// Ports with nothing configured are plain outputs with no prop name, and are not
// shown. This is worked out from what the board publishes, as for any broker.
"use strict";

// A coloured dot and a word. kind: "on", "off" or "alert".
function indicator(text, kind = "off") {
  return el("span", { class: `indicator ${kind}` }, el("i"),
    el("span", { text: String(text) }));
}
const onOff = (on, yes, no) => indicator(on ? yes : no, on ? "on" : "off");

function swatch(value) {
  const node = el("span", { class: "swatch", title: `colour ${value}` });
  if (Array.isArray(value)) node.style.backgroundColor = `rgb(${value.join(",")})`;
  return node;
}

function clockFace(port) {
  const face = el("div", { class: "clock" });
  const on = new Set(port.numbers_on || []);
  for (let n = 1; n <= 12; n++) {
    const mark = el("span", { text: String(n) });
    const radians = (n * Math.PI) / 6;
    mark.style.left = `${55 + 44 * Math.sin(radians)}px`;
    mark.style.top = `${55 - 44 * Math.cos(radians)}px`;
    const lit = port.mode === "test_flash" ? port.current_pixel === n : on.has(n);
    if (lit && Array.isArray(port.color)) {
      mark.style.backgroundColor = `rgb(${port.color.join(",")})`;
      mark.style.color = "#fff";
    }
    face.append(mark);
  }
  return face;
}

const title = (name, fallback) =>
  typeof name === "string" && name ? name.replace(/_/g, " ") : fallback;

// Each builder returns tiles: { id, name, note, status(state), controls(),
// more() }. status() is called on every refresh; the others only once.
const PORT_TILES = {
  rfid_input: (board, n, port) => [{
    name: title(port.prop, "RFID reader"),
    status: (p) => [indicator(String(p.rfid).replace("_", " "),
      p.rfid === "correct" ? "on" : p.rfid === "no_card" ? "off" : "alert")],
  }],
  switch_input: (board, n, port) => [{
    name: title(port.prop, "Switch"),
    status: (p) => [onOff(p.active, "active", "inactive")],
  }],
  dual_switch_input: (board, n, port) => (port.inputs || []).map((input, i) => ({
    id: `port-${n}-${input.signal}`,
    name: title(input.prop, `Switch ${input.signal}`),
    status: (p) => {
      const now = (p.inputs || [])[i] || {};
      return [onOff(now.active, "active", "inactive")];
    },
  })),
  candle: (board, n, port) => {
    const time = number("for ms", "", 1);
    return [{
      name: title(port.prop, "Candle"),
      status: (p) => [onOff(p.candle_on, "lit", "off"),
        onOff(p.sensor_active, "flame seen", "no flame")],
      controls: () => [
        btn("flame", "Light the candle", () => command(board, "candle",
          { port: n, on: true, duration_ms: time.read() })),
        btn("off", "Put the candle out", () => command(board, "candle",
          { port: n, on: false }))],
      more: () => [time.node],
    }];
  },
  cross_drop: (board, n, port) => [{
    name: title(port.reed && port.reed.prop, "Cross drop"),
    status: (p) => [onOff(p.solenoid_pulse_active, "dropping", "held"),
      onOff(p.reed && p.reed.active, "reed active", "reed inactive")],
  }],
  demon_knocker: (board, n, port) => {
    const knocker = port.knocker;
    const knocks = number("knocks", 1, 1, 20);
    const pixel = colour("LED colour");
    return [{
      name: title(port.prop, `Knocker ${knocker}`),
      status: (p) => [onOff(p.solenoid_on, "knocking", "still"), swatch(p.pixel)],
      controls: () => [
        btn("knock", "Knock", () => command(board, "knock",
          { knocker, knocks: knocks.read() })),
        pixel.node,
        btn("bulb", "Set the LED to this colour", () => command(board, "led",
          { knocker, pixel: pixel.read() })),
        btn("off", "LED off", () => command(board, "led_off", { knocker }))],
      more: () => [knocks.node, btn("stop", "Stop knocker and LED",
        () => command(board, "knocker_off", { knocker }), "All off")],
    }];
  },
  tof: (board, n, port) => [{
    name: title(port.prop, "Distance sensor"),
    note: port.sensor,
    status: (p) => {
      if (p.status === "error") return [indicator("sensor error", "alert")];
      const known = typeof p.distance_mm === "number";
      return [onOff(p.near, "near", "far"),
        el("span", { class: "reading", text: known ? `${p.distance_mm} mm`
          : String(p.status).replace(/_/g, " ") })];
    },
  }],
  output: (board, n, port) => {
    // Nothing configured on this port: nothing worth showing.
    if (!port.prop && !port.signal_a && !port.signal_b) return [];
    return ["a", "b"].map((signal) => {
      const name = port[`signal_${signal}`];
      const time = number("pulse ms", 200, 1, 60000);
      const set = (value, extra = {}) => command(board, "output",
        { port: n, signal, value, ...extra });
      return {
        id: `port-${n}-${signal}`,
        name: title(name, `${title(port.prop, "Output")} ${signal.toUpperCase()}`),
        note: name ? port.prop : undefined,
        status: (p) => [onOff(p[signal], "high", "low"),
          p[`${signal}_pulse_active`] ? indicator("pulsing", "on") : null],
        controls: () => [
          btn("up", "Set high", () => set("high"), "High"),
          btn("down", "Set low", () => set("low"), "Low"),
          btn("pulse", "Pulse", () => set("pulse", { pulse_ms: time.read() }))],
        more: () => [time.node],
      };
    });
  },
};

function clockTile(board, n, port) {
  const numbers = el("input", { type: "text", "aria-label": "Clock numbers",
    placeholder: "1,3,12", size: 8 });
  const pixel = colour("Clock colour", "#0000ff");
  const list = () => numbers.value.split(",").filter((x) => x.trim()).map(Number);
  return {
    name: title(port.prop, "Clock face"),
    status: (p) => [clockFace(p)],
    controls: () => [numbers, pixel.node,
      btn("show", "Light these numbers", () => command(board, "clock",
        { port: n, show: "on", numbers: list(), color: pixel.read() })),
      btn("hide", "Put these numbers out", () => command(board, "clock",
        { port: n, show: "off", numbers: list() })),
      btn("off", "All off", () => command(board, "clock_off", { port: n }))],
  };
}

const SECTIONS = ["Top", "Middle", "Bottom"];

// The strip's sections as blocks, top first. The board does not report pixel
// colours, so an effect is shown by its name.
function ledStatus(port) {
  const blocks = el("div", { class: "sections" });
  const on = new Set(port.numbers_on || []);
  for (let n = 1; n <= port.step_count; n++) {
    const lit = port.mode === "test_flash"
      ? port.current_pixel === n : on.has(n);
    blocks.append(el("span", { class: lit ? "lit" : "",
      text: SECTIONS[n - 1] || String(n) }));
  }
  const words = { off: "off", numbers: "lit", test_flash: "cycling",
    rainbow: "rainbow", pulse: "pulsing", test_rgb: "test image" };
  const single = (port.pixels_on || []).length;
  return [indicator(words[port.mode] || port.mode,
    port.mode === "off" ? "off" : "on"), blocks,
    ...(single ? [el("small", { text: `${single} single pixels set` })] : [])];
}

function ledTile(board, n, port) {
  const picked = colour("LED colour", "#66380f"); // the firmware's warm white
  const send = (values) => command(board, "leds", { port: n, ...values });
  const sections = SECTIONS.slice(0, port.step_count).flatMap((label, i) => [
    btn("show", `Light ${label.toLowerCase()}`, () => send(
      { show: "on", numbers: [i + 1], color: picked.read() }), label),
    btn("hide", `Put ${label.toLowerCase()} out`, () => send(
      { show: "off", numbers: [i + 1] }), label)]);
  return {
    name: title(port.prop, "LED strip"),
    status: ledStatus,
    controls: () => [picked.node, ...sections,
      btn("show", "Cycle the thirds", () => send({ show: "cycle" }), "Cycle"),
      btn("show", "Rainbow", () => send({ show: "rainbow" }), "Rainbow"),
      btn("show", "Pulse in the chosen colour", () => send(
        { show: "pulse", color: picked.read() }), "Pulse"),
      btn("off", "All off", () => send({ show: "all_off" }), "All off")],
  };
}

function portTiles(board, state) {
  return Object.entries(state.ports || {}).flatMap(([key, port]) => {
    const n = Number(key);
    if (port.mode === "latch_locks") return []; // shown lock by lock
    let tiles = [];
    if ("pixel_count" in port && "numbers_on" in port) {
      tiles = [port.segments ? ledTile(board, n, port) : clockTile(board, n, port)];
    } else if (PORT_TILES[port.mode]) {
      tiles = PORT_TILES[port.mode](board, n, port);
    }
    return tiles.map((tile) => ({
      id: `port-${n}`, note: undefined, ...tile,
      port: n,
      // Look the port up afresh each time.
      status: (now) => tile.status((now.ports || {})[key] || {}),
    }));
  });
}

function lockTiles(board, state) {
  return (state.latch_locks || []).map(({ lock, port }) => {
    const time = number("pulse ms", "", 1, 10000);
    return {
      id: `lock-${lock}`, name: `Lock ${lock}`, port,
      status: (now) => {
        const found = (now.latch_locks || []).find((l) => l.lock === lock) || {};
        return [onOff(found.open_pulse_active, "opening", "closed")];
      },
      controls: () => [btn("unlock", `Open lock ${lock}`, () => command(board,
        "latch", { lock, duration_ms: time.read() }), "Open")],
      more: () => [time.node],
    };
  });
}

// Props that are not on a numbered port, and the sound player.
function boardTiles(board, state, hasProps) {
  const tiles = [];
  if (state.bookshelf) {
    tiles.push({
      id: "bookshelf", name: "Bookshelf", wide: true,
      status: (now) => ((now.bookshelf || {}).books || []).map((b) => indicator(
        `${b.book} ${b.state}`,
        b.state === "out" ? "on" : b.state === "in" ? "off" : "alert")),
    });
  }
  if (state.doorknob) {
    const sequence = textBox("Dial combination",
      '[{"target": 0, "direction": "cw", "min_travel": 0}]');
    const save = el("input", { type: "checkbox" });
    tiles.push({
      id: "dial", name: "Doorknob dial",
      status: (now) => {
        const knob = now.doorknob || {};
        if (knob.error) return [indicator("sensor error", "alert")];
        return [el("span", { class: "reading", text: `${knob.angle_degrees ?? "–"}°` }),
          onOff(knob.solved, "solved", `step ${knob.step_index} of ${knob.step_count}`)];
      },
      controls: () => [btn("reset", "Reset progress",
        () => command(board, "dial_reset"), "Reset")],
      more: () => [sequence.node,
        el("label", {}, save, " save on the board"),
        btn("send", "Set this combination", () => command(board, "dial_config",
          { sequence: sequence.read(), save: save.checked }), "Set combination")],
    });
  }
  const ports = Object.values(state.ports || {});
  if (ports.some((p) => p.mode === "demon_knocker")) {
    const steps = textBox("Sequence steps",
      '[{"action": "knocker", "knocker": 1, "knocks": 2, "after_ms": 500},\n' +
      ' {"action": "led", "led": 2, "pixel": [255, 0, 0]}]');
    tiles.push({
      id: "sequence", name: "Knock sequence",
      status: (now) => {
        const s = now.sequence || {};
        return [onOff(s.active, `step ${s.step_index + 1}`, "idle")];
      },
      controls: () => [btn("stop", "Stop the sequence",
        () => command(board, "sequence_stop"), "Stop")],
      more: () => [steps.node, btn("send", "Send this sequence",
        () => command(board, "sequence", { steps: steps.read() }), "Send")],
    });
  }
  if (hasProps) {
    const volume = number("volume", "", 0, 30);
    const track = number("track", "", 1, 65535);
    tiles.push({
      id: "audio", name: "Audio",
      status: (now, data) => {
        const { track: playing, volume: level } = data.audio;
        return [onOff(playing !== null, `playing ${playing}`, "silent"),
          level === null ? null
            : el("span", { class: "reading", text: `vol ${level}` })];
      },
      controls: () => [volume.node, track.node,
        btn("play", "Send volume and track", () => command(board, "audio",
          { volume: volume.read(), track: track.read() })),
        btn("stop", "Stop audio", () => command(board, "audio", { stop: true }))],
    });
  }
  return tiles;
}

function describeBoard(board, state) {
  const props = [...portTiles(board, state), ...lockTiles(board, state)]
    .sort((a, b) => a.port - b.port);
  const hasProps = props.length > 0 || Boolean(state.bookshelf || state.doorknob);
  return [...props, ...boardTiles(board, state, hasProps)];
}
