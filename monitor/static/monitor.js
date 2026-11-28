// The room monitor (spec 9.4): shows what the boards publish. Boards are built
// once and then updated in place, so nothing moves while commands are sent. Text
// from the room is only ever set with textContent.
"use strict";

// A pulse or command is highlighted for this long.
const RECENT_S = 3;
let showAllEvents = false;
let cards = {}; // board ID: its elements
let shownRoom = null; // the profile this page is showing

function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name === "text") node.textContent = value;
    else node.setAttribute(name, value);
  }
  node.append(...children.filter(Boolean));
  return node;
}

// ---- one card per board

const HEALTH_CLASS = { online: "good", stale: "warn", "waiting for heartbeat": "warn" };

function controlSet(...children) {
  return el("fieldset", { class: "controls", disabled: "" }, ...children);
}

function buildTile(tile) {
  const label = el("div", { class: "name" }, el("strong", { text: tile.name }));
  const small = [tile.port ? `port ${tile.port}` : "", tile.note || ""]
    .filter(Boolean).join(" · ");
  if (small) label.append(el("small", { text: small }));
  const status = el("div", { class: "status" });
  const node = el("div", { class: "tile" + (tile.wide ? " wide" : "") }, label, status);
  const controls = tile.controls ? tile.controls() : [];
  const more = tile.more ? tile.more() : [];
  if (controls.length || more.length) {
    const box = controlSet(el("div", { class: "buttons" }, ...controls));
    if (more.length) {
      box.append(el("details", {}, el("summary", { text: "more" }),
        el("div", { class: "buttons" }, ...more)));
    }
    node.append(box);
  }
  return { node, status, render: tile.status };
}

// The relay, switched 5V and status refresh belong to the board, not to a prop.
function boardControls(board, state) {
  const pair = (name, label, action) => {
    const state_ = el("span", { class: "indicator off" }, el("i"),
      el("span", { text: label }));
    return { state: state_, node: el("span", { class: "group" }, state_,
      controlSet(
        btn("up", `${label} on`, () => command(board, action, { enabled: true }), "On"),
        btn("down", `${label} off`, () => command(board, action, { enabled: false }),
          "Off"))) };
  };
  const power = state.prop_5v_enabled === null ? null : pair("power", "5V", "power");
  const relay = pair("relay", "Relay", "relay");
  const refresh = controlSet(btn("refresh", "Ask the board for its status",
    () => command(board, "status")));
  return {
    node: el("div", { class: "board-controls" }, power && power.node, relay.node, refresh),
    update: (now) => {
      if (power) power.state.className =
        `indicator ${now.prop_5v_enabled ? "on" : "off"}`;
      relay.state.className = `indicator ${now.relay_enabled ? "on" : "off"}`;
    },
  };
}

function createCard(id) {
  const health = el("span", { class: "health" });
  const facts = el("span", { class: "facts" });
  const body = el("div");
  const activity = el("ul", { class: "activity" });
  const node = el("article", { class: "board", id },
    el("div", { class: "head" }, el("h2", { text: id }), health, facts), body, activity);
  return { node, health, facts, body, activity, layout: null, tiles: [], board: null };
}

// What decides which tiles a board has: they are rebuilt only if this changes.
function layoutOf(state, tiles) {
  return JSON.stringify([state.prop_5v_enabled === null,
    tiles.map((t) => [t.id, t.name, t.note, t.port])]);
}

function updateBody(card, id, board) {
  const state = board.state;
  if (!state) return;
  const tiles = describeBoard(id, state);
  const layout = layoutOf(state, tiles);
  if (layout !== card.layout) {
    card.layout = layout;
    card.board = boardControls(id, state);
    card.tiles = tiles.map(buildTile);
    card.body.replaceChildren(card.board.node, ...card.tiles.map((t) => t.node));
  }
  card.board.update(state);
  for (const tile of card.tiles) {
    tile.status.replaceChildren(...tile.render(state, board).filter(Boolean));
  }
}

function updateCard(card, id, board, data) {
  card.health.textContent = board.health;
  card.health.className = `health ${HEALTH_CLASS[board.health] || "bad"}`;
  const facts = [];
  if (board.heartbeat_age !== null) facts.push(`heartbeat ${board.heartbeat_age} s ago`);
  if (board.status && board.status.ip) facts.push(board.status.ip);
  if (!board.expected) facts.push("not in the firmware list");
  card.facts.textContent = facts.join(" · ");
  card.facts.title = card.facts.textContent;
  // Dimmed when what is shown may no longer be true.
  card.node.classList.toggle("stale-data",
    !data.connected || board.health === "offline");
  updateBody(card, id, board);
  const lines = board.activity.map((a) => el("li", {
    class: a.age < RECENT_S ? "recent" : "", title: a.text,
    text: `${Math.round(a.age)} s · ${a.text}` }));
  if (!lines.length) lines.push(el("li", { text: "No recent pulses or commands" }));
  card.activity.replaceChildren(...lines);
  const allowed = data.connected && data.armed_seconds !== null &&
    board.health === "online";
  card.node.querySelectorAll("fieldset.controls").forEach(
    (set) => { set.disabled = !allowed; });
}

// ---- the page

function banner(data) {
  const node = document.getElementById("banner");
  node.className = `banner ${data.profile}`;
  const name = data.profile === "real" ? "REAL ROOM" : "Virtual room";
  const detail = data.connected ? `connected to ${data.host}`
    : `NOT CONNECTED: what is shown may be out of date. ${data.error || ""}`;
  document.getElementById("banner-text").replaceChildren(
    name, el("small", { text: detail }));
  document.querySelectorAll("#rooms button").forEach((button) => button.setAttribute(
    "aria-pressed", String(button.dataset.profile === data.profile)));
  document.title = `${name} – room monitor`;
}

function showBoards(data) {
  const main = document.getElementById("boards");
  Object.entries(data.boards).forEach(([id, board], position) => {
    if (!cards[id]) {
      cards[id] = createCard(id);
      main.insertBefore(cards[id].node, main.children[position] || null);
    }
    // A board that sends something unexpected must not stop the whole page.
    try {
      updateCard(cards[id], id, board, data);
    } catch (error) {
      cards[id].layout = null;
      cards[id].body.replaceChildren(
        el("p", { text: `Cannot show this board: ${error.message}` }));
    }
  });
}

function eventRows(events) {
  const rows = events.map((e) => el("tr", {},
    el("td", { text: new Date(e.time * 1000).toLocaleTimeString() }),
    el("td", { text: e.board }), el("td", { text: e.event }),
    el("td", { text: JSON.stringify(e.data) })));
  document.getElementById("events").replaceChildren(...rows);
}

// Nothing shown or typed for one room may carry over to the other.
function changeRoom(profile) {
  if (shownRoom && shownRoom !== profile) {
    cards = {};
    document.getElementById("boards").replaceChildren();
    showAllEvents = false;
    document.getElementById("all-events").textContent = "Show all kept events";
    report("");
  }
  shownRoom = profile;
}

function show(data) {
  changeRoom(data.profile);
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

document.querySelectorAll("#rooms button").forEach((button) => button.addEventListener(
  "click", () => request("/api/profile", { profile: button.dataset.profile })));

const stream = new EventSource("/api/events");
stream.onmessage = (event) => show(JSON.parse(event.data));
stream.onerror = () => { // the browser reconnects by itself
  disableCommands();
  const node = document.getElementById("banner");
  node.className = "banner";
  document.getElementById("banner-text").textContent =
    "Monitor not responding: what is shown is out of date";
  document.querySelectorAll(".board").forEach((b) => b.classList.add("stale-data"));
};
