// What each board's outputs are doing, as reported by its virtual hardware
// (not the commands it was sent). Loaded before panel.js, whose helpers and
// `room` it uses once the page runs.
"use strict";

// How long a row stays lit after its output changes. A latch pulse is over in
// about 25 ms, far too quickly to see otherwise.
const LIT_MS = 2000;
// The words for on and off, where plain "on" and "off" would not do.
const ON_OFF = {
  knocker: ["knocking", "off"],
  lock: ["pulsing", "off"],
  cross_drop: ["dropping", "off"],
  candle: ["lit", "off"],
  output: ["high", "low"],
};

// "board/output": the number of the last change the page has seen.
const seenChanges = {};
// False until the first state arrives: nothing in it has just happened.
let watching = false;

function swatch(colour) {
  const node = el("span", { class: "swatch" });
  node.style.backgroundColor = `rgb(${colour.join(",")})`;
  return node;
}

// An LED strip drawn as it hangs: pixels 1 to 16 down the left side, then 17 to
// 32 back up the right. Each row of the grid is one height on the prop.
function stripPicture(value, count) {
  const half = Math.ceil(count / 2);
  const grid = el("span", { class: "strip" });
  for (let row = 0; row < half; row++) {
    for (const number of [row + 1, count - row]) {
      const colour = value[number];
      const dot = el("i", { title: `pixel ${number}` });
      if (colour) dot.style.backgroundColor = `rgb(${colour.join(",")})`;
      grid.append(dot);
    }
  }
  return grid;
}

// Pixel numbers as short ranges, such as "2-4, 29-31".
function ranges(numbers) {
  const runs = [];
  for (const n of numbers.sort((a, b) => a - b)) {
    const run = runs[runs.length - 1];
    if (run && run[1] === n - 1) run[1] = n;
    else runs.push([n, n]);
  }
  return runs.map(([a, b]) => (a === b ? `${a}` : `${a}-${b}`)).join(", ");
}

// The elements that show one output's value. `small` is for the firing log,
// where a full strip picture would be too tall.
function valueParts({ kind, value, count }, small = false) {
  if (kind === "led") {
    if (!value.some(Boolean)) return [el("span", { text: "off" })];
    return [swatch(value), el("span", { text: value.join(", ") })];
  }
  if (kind === "clock") {
    const lit = Object.entries(value);
    if (!lit.length) return [el("span", { text: "all off" })];
    return lit.map(([number, colour]) =>
      el("span", { class: "number" }, swatch(colour), number));
  }
  if (kind === "strip") {
    const numbers = Object.keys(value).map(Number);
    if (small && numbers.length) {
      return [swatch(value[numbers[0]]),
              el("span", { text: `pixels ${ranges(numbers)}` })];
    }
    const text = numbers.length ? `${numbers.length} lit` : "all off";
    return small ? [el("span", { text })]
      : [el("span", { text }), stripPicture(value, count)];
  }
  if (kind === "audio") {
    const { track, volume } = value;
    const playing = track === null ? "stopped" : `playing track ${track}`;
    const loud = volume === null ? "" : `, volume ${volume}`;
    return [el("span", { text: playing + loud })];
  }
  const [on, off] = ON_OFF[kind] || ["on", "off"];
  return [el("span", { text: value ? on : off })];
}

// A lamp that is solid while the output is on.
const isOn = ({ kind, value }) => {
  if (kind === "led") return value.some(Boolean);
  if (kind === "clock" || kind === "strip") return Object.keys(value).length > 0;
  if (kind === "audio") return value.track !== null;
  return value === true;
};

function outputRow(name, port) {
  const value = el("span", { class: "output-value" });
  const detail = el("small", {});
  const title = el("span", { class: "name", text: name });
  if (port) title.append(el("small", { text: `port ${port}` }));
  const node = el("div", { class: "row output" },
    el("span", { class: "lamp" }), title, value, detail);
  return { node, value, detail, timer: null };
}

function light(row) {
  row.node.classList.add("fired");
  clearTimeout(row.timer);
  row.timer = setTimeout(() => row.node.classList.remove("fired"), LIT_MS);
}

function updateRow(row, id, output, change) {
  row.value.replaceChildren(...valueParts(output));
  row.node.classList.toggle("on", isOn(output));
  const length = change && change.ms;
  row.detail.textContent = length === undefined ? "" : `was on ${length} ms`;
  if (change && watching && seenChanges[id] !== change.n) light(row);
  if (change) seenChanges[id] = change.n;
}

// Board-wide outputs go after the ports.
const byPort = ([, a], [, b]) =>
  (a.port || 99) - (b.port || 99) || a.name.localeCompare(b.name);

function outputSection(board) {
  const list = el("div", {});
  let rows = {};
  let shown = null; // the outputs the rows were built for
  updaters.push(() => {
    const outputs = Object.entries(room.outputs[board.id] || {}).sort(byPort);
    const keys = JSON.stringify(outputs.map(([key, o]) => [key, o.name]));
    if (keys !== shown) {
      shown = keys;
      // Keep rows that are still there, so their lamps stay lit.
      rows = Object.fromEntries(outputs.map(([key, output]) =>
        [key, rows[key] || outputRow(output.name, output.port)]));
      list.replaceChildren(...outputs.map(([key]) => rows[key].node));
      if (!outputs.length) list.append(el("p", { text: "No outputs reported." }));
    }
    for (const [key, output] of outputs) {
      updateRow(rows[key], `${board.id}/${key}`, output,
                (room.changes[board.id] || {})[key]);
    }
  });
  return el("div", {}, el("h3", { text: "Outputs" }), list);
}

// Called after each redraw: from the first real state on, changes are news.
function outputsShown() {
  if (room.connected) watching = true;
}
