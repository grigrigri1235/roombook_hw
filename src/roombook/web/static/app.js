// Vanilla JS UI over the JSON API. owner: ui-legacy
// Dates travel as DD/MM/YYYY and times as HH:MM, exactly as the API wants them.
"use strict";

const $ = (id) => document.getElementById(id);
const state = { token: localStorage.getItem("roombook_token"), user: null, room: null };

function show(text, kind) {
  const box = $("msg");
  box.textContent = text || "";
  box.className = kind || "";
}

const api = rb.api;  // static/roombook.js: sends the saved token (state.token mirrors it)

// Run an action, show its error instead of throwing into the console.
async function guard(fn, okText) {
  try {
    await fn();
    if (okText) show(okText, "ok");
  } catch (e) {
    show(e.message, "error");
  }
}

function el(tag, text, attrs) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text; // text only, never markup: names come from users and plugins
  for (const k in attrs || {}) node.setAttribute(k, attrs[k]);
  return node;
}

function todayApi() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, "0");
  return p(d.getDate()) + "/" + p(d.getMonth() + 1) + "/" + d.getFullYear();
}

function fields(form) {
  return Object.fromEntries(new FormData(form).entries());
}

// ---- session
async function loadSession() {
  state.user = null;
  if (state.token) {
    try {
      state.user = await api("GET", "/me");
    } catch (e) {
      // only a rejected token ends the session; a network error or a 500 keeps it
      if (/\(auth_required\)/.test(e.message)) { state.token = null; localStorage.removeItem("roombook_token"); }
      show(e.message, "error");
    }
  }
  $("who").textContent = state.user ? state.user.name + " (" + state.user.role + ")" : "not signed in";
  $("login").hidden = !!state.user;
  $("bookings").hidden = !state.user;
  if (state.user) await loadBookings();
}

function setToken(token) {
  state.token = token;
  localStorage.setItem("roombook_token", token);
  return loadSession().then(loadNav);  // nav links depend on the role
}

// ---- plugin nav (app.nav): core link first, plugin links after
async function loadNav() {
  const nav = $("nav");
  nav.replaceChildren(el("a", "Rooms", { href: "#rooms" }));
  const items = await api("GET", "/nav").catch(() => []);
  for (const item of items) nav.appendChild(el("a", item.label, { href: item.href }));
}

// ---- rooms
async function loadRooms() {
  const query = new URLSearchParams();
  const f = fields($("filters"));
  for (const k of ["seats", "building"]) if (f[k]) query.set(k, f[k]);
  const list = $("room-list");
  list.replaceChildren();
  for (const room of await api("GET", "/rooms?" + query)) {
    const li = el("li", room.name + " (" + room.id + "), " + room.building + ", " + room.seats + " seats" + (room.whiteboard ? ", whiteboard " : " "), { class: "room" });
    const btn = el("button", "Free times");
    btn.addEventListener("click", () => guard(() => openRoom(room)));
    li.appendChild(btn);
    list.appendChild(li);
  }
}

async function openRoom(room) {
  state.room = room;
  const day = fields($("filters")).date || todayApi();
  $("filters").elements.date.value = day;
  const data = await api("GET", "/rooms/" + encodeURIComponent(room.id) + "/availability?date=" + encodeURIComponent(day));
  $("detail").hidden = false;
  $("detail-title").textContent = room.name + " on " + day;
  $("free").textContent = data.free.length ? data.free.map((r) => r.start + "-" + r.end).join(", ") : "nothing free";
  $("quote").textContent = "";
}

function bookingBody() {
  const f = fields($("book-form"));
  return { room_id: state.room.id, date: fields($("filters")).date || todayApi(), start: f.start, end: f.end };
}

async function quote() {
  const q = await api("POST", "/quotes", bookingBody());
  const lines = q.lines.map((l) => l.label + " " + l.amount).join("; ");
  $("quote").textContent = "Total " + q.total_text + (lines ? " (" + lines + ")" : "");
}

async function book() {
  const b = await api("POST", "/bookings", bookingBody());
  await loadBookings();
  await openRoom(state.room);
  show("Booked " + b.id + ": " + b.status, "ok");
}

// ---- my bookings: pay / cancel / check in
const ACTIONS = {
  pay: ["held"],
  cancel: ["pending", "held", "confirmed"],
  checkin: ["confirmed"],
};

async function act(id, action) {
  await api("POST", "/bookings/" + encodeURIComponent(id) + "/" + action, action === "cancel" ? { reason: "cancelled in web page" } : undefined);
  await loadBookings();
}

async function loadBookings() {
  const body = $("booking-table").tBodies[0];
  body.replaceChildren();
  // staff get everyone's bookings without a filter: this table is "my bookings"
  for (const b of await api("GET", "/bookings?user_id=" + encodeURIComponent(state.user.id))) {
    const row = el("tr");
    row.appendChild(el("td", b.room_id + " " + b.date + " " + b.start + "-" + b.end));
    row.appendChild(el("td", b.status, { class: "status status-" + b.status }));
    row.appendChild(el("td", b.price_text + (b.expires_at && b.status === "held" ? ", pay by " + b.expires_at : "")));
    const cell = el("td");
    for (const action in ACTIONS) {
      if (!ACTIONS[action].includes(b.status)) continue;
      const btn = el("button", action);
      btn.addEventListener("click", () => guard(() => act(b.id, action), action + " done"));
      cell.appendChild(btn);
    }
    row.appendChild(cell);
    body.appendChild(row);
  }
}

// ---- wiring
function init() {
  $("signup").addEventListener("submit", (ev) => {
    ev.preventDefault();
    guard(async () => { const r = await api("POST", "/users", fields(ev.target)); await setToken(r.token); }, "Account created");
  });
  $("token-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    guard(() => setToken(fields(ev.target).token));
  });
  $("filters").addEventListener("submit", (ev) => { ev.preventDefault(); guard(loadRooms); });
  $("quote-btn").addEventListener("click", () => guard(quote));
  $("book-form").addEventListener("submit", (ev) => { ev.preventDefault(); guard(book); });
  $("filters").elements.date.value = todayApi();
  guard(async () => { await loadNav(); await loadRooms(); await loadSession(); });
}

document.addEventListener("DOMContentLoaded", init);
