"use strict";

const $ = (sel) => document.querySelector(sel);
const state = { user: null, query: "" };
let searchTimer = null;
let toastTimer = null;

/* ------------------------------------------------------------ helpers */
async function api(path, { method = "GET", body } = {}) {
  const res = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
    credentials: "same-origin",
  });
  let data = {};
  try { data = await res.json(); } catch (_) { /* non-JSON response */ }
  if (!res.ok) {
    const err = new Error(data.error || "Something went wrong. Try again.");
    err.status = res.status;
    throw err;
  }
  return data;
}

// Build DOM with textContent only, so user-entered text can never run as HTML.
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "onclick") node.addEventListener("click", v);
    else node.setAttribute(k, v);
  }
  for (const c of children) {
    if (c == null) continue;
    node.append(c.nodeType ? c : document.createTextNode(c));
  }
  return node;
}

const dateFmt = new Intl.DateTimeFormat("en-IN", {
  day: "numeric", month: "short", hour: "numeric", minute: "2-digit", hour12: true,
});
function fmtDate(iso) {
  return dateFmt.format(new Date(iso)).replace(/\b(am|pm)\b/i, (m) => m.toLowerCase());
}

function timeLeft(iso) {
  const mins = Math.round((new Date(iso) - Date.now()) / 60000);
  if (mins <= 0) return null;
  if (mins < 60) return { text: `${mins} min left`, urgent: true };
  const h = Math.floor(mins / 60);
  if (h < 24) return { text: `${h} h ${mins % 60} min left`, urgent: h < 2 };
  return { text: `${Math.floor(h / 24)} d left`, urgent: false };
}

function toast(message, isError = false) {
  const t = $("#toast");
  t.textContent = message;
  t.classList.toggle("is-error", isError);
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 4000);
}

function showError(id, message) {
  const p = $(id);
  p.textContent = message || "";
  p.hidden = !message;
}

function setBusy(buttons, busy) {
  buttons.forEach((b) => { b.disabled = busy; });
}

function localInputValue(date) {
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/* ------------------------------------------------------------ rendering */
function renderStats(s) {
  $("#stat-listings").textContent = s.listings;
  $("#stat-servings").textContent = s.servings_claimed;
  $("#stat-members").textContent = s.members;
}

function foodCard(item) {
  const left = timeLeft(item.pickup_by);
  const meta = el("p", {},
    `${item.servings} servings from ${item.donor_name}, ${item.location}. Pick up by ${fmtDate(item.pickup_by)}`,
    left ? el("span", { class: left.urgent ? "soon" : "" }, ` (${left.text})`) : null,
  );
  const actions = el("div", { class: "actions" });
  if (state.user && state.user.role === "receiver") {
    const btn = el("button", { class: "btn btn-small", type: "button" }, "Claim");
    btn.addEventListener("click", () => claim(item.id, btn));
    actions.append(btn);
  }
  return el("li", { class: "card" },
    el("div", { class: "body" }, el("h3", {}, item.name), meta),
    actions.childNodes.length ? actions : null,
  );
}

function renderFood(list) {
  const ul = $("#food-list");
  ul.replaceChildren(...list.map(foodCard));
  const empty = $("#food-empty");
  if (list.length) { empty.hidden = true; return; }
  empty.hidden = false;
  if (state.query) {
    empty.textContent = `No available food matches "${state.query}". Try a different food or area.`;
  } else if (state.user && state.user.role === "donor") {
    empty.textContent = "No food is listed right now. Post surplus food to get started.";
  } else {
    empty.textContent = "No food listed right now. Check back soon.";
  }
}

function renderDonations(list) {
  const ul = $("#donations-list");
  ul.replaceChildren(...list.map((d) => {
    let status;
    let cls = "card";
    if (d.status === "claimed") {
      status = el("span", { class: "tag" }, `claimed by ${d.claimed_by}`);
      cls += " is-claimed";
    } else if (d.status === "expired") {
      status = el("span", { class: "tag expired" }, "expired, not claimed");
      cls += " is-expired";
    } else {
      status = el("span", { class: "tag" }, "available");
    }
    const lines = [el("p", {}, `${d.servings} servings, ${d.location}. `, status)];
    if (d.status === "claimed") {
      lines.push(el("p", {}, `Contact: ${d.claimer_email}`));
    }
    const actions = el("div", { class: "actions" });
    if (d.status === "available") {
      const btn = el("button", { class: "btn btn-small btn-quiet", type: "button" }, "Withdraw");
      btn.addEventListener("click", () => withdraw(d.id, btn));
      actions.append(btn);
    }
    return el("li", { class: cls },
      el("div", { class: "body" }, el("h3", {}, d.name), ...lines),
      actions.childNodes.length ? actions : null,
    );
  }));
  $("#donations-empty").hidden = list.length > 0;
}

function renderClaims(list) {
  const ul = $("#claims-list");
  ul.replaceChildren(...list.map((c) => el("li", { class: "card is-claimed" },
    el("div", { class: "body" },
      el("h3", {}, c.name),
      el("p", {}, `${c.servings} servings, ${c.location}. `, el("span", { class: "tag" }, "claimed")),
      el("p", {}, `Collect from ${c.donor_name} by ${fmtDate(c.pickup_by)}. Contact: ${c.donor_email}`),
    ),
  )));
  $("#claims-empty").hidden = list.length > 0;
}

function renderSession() {
  const u = state.user;
  const layout = $("#layout");
  $("#session").hidden = !u;
  if (u) $("#whoami").textContent = `${u.name} (${u.role})`;

  $("#auth-panel").hidden = !!u;
  $("#share-panel").hidden = !(u && u.role === "donor");
  $("#donations-panel").hidden = !(u && u.role === "donor");
  $("#claims-panel").hidden = !(u && u.role === "receiver");

  const hasSide = !u || u.role === "donor";
  layout.classList.toggle("has-side", hasSide);
  layout.classList.toggle("no-side", !hasSide);
}

/* ------------------------------------------------------------ data loading */
async function loadStats() {
  try { renderStats(await api("/api/stats")); } catch (_) { /* keep old numbers */ }
}

async function loadFood() {
  try {
    const q = state.query ? `?q=${encodeURIComponent(state.query)}` : "";
    const { food } = await api(`/api/food${q}`);
    renderFood(food);
  } catch (e) {
    toast(e.message, true);
  }
}

async function loadDashboard() {
  const u = state.user;
  if (!u) return;
  try {
    if (u.role === "donor") renderDonations((await api("/api/my/donations")).donations);
    else renderClaims((await api("/api/my/claims")).claims);
  } catch (e) {
    if (e.status === 401) { state.user = null; renderSession(); }
  }
}

function refreshAll() {
  return Promise.all([loadStats(), loadFood(), loadDashboard()]);
}

/* ------------------------------------------------------------ actions */
async function submitAuth(mode, button) {
  const form = $("#auth-form");
  const body = {
    email: $("#a-email").value.trim(),
    password: $("#a-password").value,
  };
  if (mode === "register") {
    body.name = $("#a-name").value.trim();
    body.role = $("#a-role").value;
  }
  showError("#auth-error", "");
  const buttons = [$("#btn-register"), $("#btn-login")];
  setBusy(buttons, true);
  try {
    const { user } = await api(`/api/${mode}`, { method: "POST", body });
    state.user = user;
    form.reset();
    renderSession();
    toast(mode === "register" ? `Welcome to FoodBridge, ${user.name}.` : `Welcome back, ${user.name}.`);
    await refreshAll();
  } catch (e) {
    showError("#auth-error", e.message);
  } finally {
    setBusy(buttons, false);
  }
}

async function claim(id, btn) {
  btn.disabled = true;
  try {
    const res = await api(`/api/food/${id}/claim`, { method: "POST" });
    toast(res.message);
  } catch (e) {
    toast(e.message, true);
  }
  await refreshAll();
}

async function withdraw(id, btn) {
  btn.disabled = true;
  try {
    await api(`/api/food/${id}`, { method: "DELETE" });
    toast("Listing withdrawn.");
  } catch (e) {
    toast(e.message, true);
  }
  await refreshAll();
}

async function logout() {
  try { await api("/api/logout", { method: "POST" }); } catch (_) { /* ignore */ }
  state.user = null;
  renderSession();
  await refreshAll();
}

async function postFood(ev) {
  ev.preventDefault();
  const form = ev.target;
  showError("#share-error", "");
  const pickupValue = $("#f-pickup").value;
  if (!pickupValue) {
    showError("#share-error", "Choose a pickup deadline.");
    return;
  }
  const pickup = new Date(pickupValue);
  if (Number.isNaN(pickup.getTime())) {
    showError("#share-error", "That pickup deadline is not valid.");
    return;
  }
  const btn = form.querySelector("button[type=submit]");
  setBusy([btn], true);
  try {
    await api("/api/food", {
      method: "POST",
      body: {
        name: $("#f-name").value,
        servings: $("#f-servings").value === "" ? null : Number($("#f-servings").value),
        location: $("#f-location").value,
        pickup_by: pickup.toISOString(),
      },
    });
    form.reset();
    updatePickupMin();
    toast("Food posted. Receivers can claim it now.");
    await refreshAll();
  } catch (e) {
    showError("#share-error", e.message);
  } finally {
    setBusy([btn], false);
  }
}

function updatePickupMin() {
  $("#f-pickup").min = localInputValue(new Date());
}

/* ------------------------------------------------------------ boot */
function bind() {
  $("#auth-form").addEventListener("submit", (e) => { e.preventDefault(); submitAuth("login"); });
  $("#btn-register").addEventListener("click", () => submitAuth("register"));
  $("#logout").addEventListener("click", logout);
  $("#share-form").addEventListener("submit", postFood);
  $("#f-pickup").addEventListener("focus", updatePickupMin);
  $("#search").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.query = e.target.value.trim();
      loadFood();
    }, 250);
  });
  // Keep listings fresh: expired items drop off and claims by others appear.
  setInterval(() => { if (!document.hidden) refreshAll(); }, 30000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshAll(); });
}

async function init() {
  bind();
  updatePickupMin();
  try {
    state.user = (await api("/api/me")).user;
  } catch (_) {
    state.user = null;
  }
  renderSession();
  await refreshAll();
}

init();
