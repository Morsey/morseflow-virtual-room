// Sending commands (spec 9.4). The page only names an action and its values: the
// server builds the topic and message, and refuses everything unless armed.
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

// One line that never changes height, so the page does not move.
function report(text, failed = false) {
  const node = document.getElementById("result");
  node.textContent = text;
  node.title = text;
  node.className = failed ? "failed" : "";
}

async function request(path, body) {
  try {
    const reply = await post(path, body);
    if (reply && reply.sent) {
      const topic = reply.sent.split("/").slice(3).join("/");
      report(`Sent ${topic} ${JSON.stringify(reply.message)}`);
    } else if (!reply) report("Not sent");
  } catch (error) {
    report(`Not sent: ${error.message}`, true);
  }
}

const command = (board, action, values = {}) =>
  // The room this page shows: refused if the monitor has since switched.
  request("/api/command", { board, action, values, profile: shownRoom });

// ---- building blocks for the controls

// An icon button. The label is its tooltip; `text` is shown beside the icon.
function btn(name, label, onclick, text = "") {
  const node = el("button", { type: "button", title: label, "aria-label": label },
    icon(name));
  if (text) node.append(el("span", { text }));
  node.addEventListener("click", onclick);
  return node;
}

function number(label, value = "", min = 0, max = 100000) {
  const input = el("input", { type: "number", min, max, "aria-label": label });
  input.value = value;
  return { node: el("label", { text: `${label} ` }, input),
    // An empty box means "leave it to the board".
    read: () => (input.value === "" ? undefined : Number(input.value)) };
}

function colour(label, value = "#ffffff") {
  const input = el("input", { type: "color", "aria-label": label, title: label });
  input.value = value;
  return { node: input, read: () => [1, 3, 5].map(
    (i) => parseInt(input.value.slice(i, i + 2), 16)) };
}

function textBox(label, placeholder) {
  const input = el("textarea", { "aria-label": label, placeholder });
  return { node: input, read: () => input.value };
}

// ---- arming

let armed = false;

function showArming(data) {
  armed = data.armed_seconds !== null;
  const bar = document.getElementById("armbar");
  const button = document.getElementById("arm");
  bar.classList.toggle("armed", armed);
  button.replaceChildren(icon("shield"), el("span", { text: armed ? "Disarm" : "Arm" }));
  button.setAttribute("aria-pressed", String(armed));
  button.disabled = !data.connected;
  const left = data.armed_seconds;
  document.getElementById("armed-text").textContent = armed
    ? `ARMED ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`
    : "Disarmed";
}

function disableCommands() {
  document.querySelectorAll("fieldset.controls, #arm").forEach(
    (node) => { node.disabled = true; });
}

document.getElementById("arm").addEventListener("click",
  () => request("/api/arm", { armed: !armed, profile: shownRoom }));
