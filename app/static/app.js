"use strict";
// SC MineLink dashboard. The server is the source of truth: it pushes
//   bootstrap -> full state + recent feed
//   state     -> full snapshot (throttled to ~2/s, only on changes)
//   event     -> one feed item (live)

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtN = (n) => (n == null ? "-" : Number(n).toLocaleString(undefined, { maximumFractionDigits: 0 }));
const tLocal = (ts) => { if (!ts) return ""; const d = new Date(ts); return isNaN(d) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }); };
const dLocal = (ts) => { if (!ts) return ""; const d = new Date(ts); return isNaN(d) ? "" : d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }); };
const ago = (ts) => { const s = (Date.now() - new Date(ts)) / 1000; if (!isFinite(s)) return ""; if (s < 60) return "just now"; if (s < 3600) return `${Math.floor(s / 60)}m ago`; if (s < 86400) return `${Math.floor(s / 3600)}h ago`; return dLocal(ts); };
const aUEC = (n) => (n == null ? "-" : `${fmtN(n)} aUEC`);
const signed = (n) => (n == null ? "" : `${n > 0 ? "+" : n < 0 ? "−" : ""}${fmtN(Math.abs(n))}`);

let S = null;            // latest snapshot
let feed = [];           // feed items

// Replace an element's HTML only when it actually changed: rewriting identical HTML still makes the
// browser re-layout and repaint, which costs GPU time on the monitor the dashboard is on.
function html(el, s) {
  const node = typeof el === "string" ? $(el) : el;
  if (node && node._html !== s) { node._html = s; node.innerHTML = s; }
}
const visible = () => !document.hidden;
const TABS = ["mining", "wallet", "group", "settings"];
let activeTab = location.hash.slice(1) || localStorage.getItem("ml-tab") || "mining";
if (!TABS.includes(activeTab)) activeTab = "mining";

// ------------------------------------------------------------------ tabs
function showTab(name) {
  if (!TABS.includes(name)) name = "mining";
  activeTab = name;
  localStorage.setItem("ml-tab", name);
  $$("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab").forEach((t) => t.classList.toggle("active", t.id === "tab-" + name));
  render();
}
$("#tabs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) showTab(b.dataset.tab); });
window.addEventListener("hashchange", () => showTab(location.hash.slice(1)));

// ----------------------------------------------------------------- theme
function setTheme(t) { document.documentElement.dataset.theme = t; localStorage.setItem("ml-theme", t); }
setTheme(localStorage.getItem("ml-theme") || "dark");
$("#theme-btn").onclick = () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");

// ------------------------------------------------------------------- sse
let loadedVersion = null;
let loadedBuild = null;
const verLess = (a, b) => { const x = String(a).split(".").map(Number), y = String(b).split(".").map(Number);
  for (let i = 0; i < Math.max(x.length, y.length); i++) { if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) < (y[i] || 0); } return false; };
// One stream at a time: a generation counter plus an explicit close of the previous EventSource,
// so a stale reconnect timer can never end up running two streams side by side.
let es = null;             // current EventSource, if any
let connGen = 0;           // bumped per connect(); callbacks check it and drop out when stale
let retryTimer = null;     // pending reconnect timer
let buildReloaded = false; // auto-reload at most once per page load - never a reload loop
function connect() {
  if (new URLSearchParams(location.search).has("static")) {  // one-shot snapshot (screenshots / debugging)
    fetch("/api/bootstrap").then((r) => r.json()).then(applyBootstrap);
    return;
  }
  const myGen = ++connGen;
  clearTimeout(retryTimer);
  if (es) { es.close(); es = null; }  // kill the stale stream before opening a new one
  const stream = new EventSource("/events");
  es = stream;
  stream.addEventListener("bootstrap", (e) => {
    if (myGen !== connGen) return;
    const b = JSON.parse(e.data);
    // Reconnected to a different SC MineLink (an update, or a rebuild with the same version)? Reload to get its page.
    const build = `${b.app.version}/${b.app.build || ""}`;
    if (loadedBuild && build !== loadedBuild) {
      if (!buildReloaded) { buildReloaded = true; location.reload(); }
      return;
    }
    loadedBuild = build;
    loadedVersion = b.app.version;
    applyBootstrap(b);
  });
  stream.addEventListener("state", (e) => {
    if (myGen !== connGen) return;
    S = JSON.parse(e.data); if (visible()) { render(); renderStatus(); }
  });
  stream.addEventListener("event", (e) => {
    if (myGen !== connGen) return;
    const it = JSON.parse(e.data);
    feed.push(it); if (feed.length > 200) feed.shift();
    if (it.alert) onAlert(it);
    else if (it.sev === "bad" || it.sev === "good") toast(it.title, it.sev);
    if (visible()) renderFeed(true);
  });
  stream.onerror = () => {
    if (myGen !== connGen) return;
    setConn(false);
    // Browsers retry on their own, but give up for good on some errors - then retry ourselves,
    // so a tab left open always comes back when SC MineLink starts again.
    if (stream.readyState === EventSource.CLOSED) {
      stream.close();
      if (es === stream) es = null;
      retryTimer = setTimeout(() => pollHealth(myGen), 3000);  // check the server is back before reconnecting
    }
  };
  stream.onopen = () => { if (myGen === connGen) setConn(true); };
}
// Server back? Reconnect. Still down? Ask again in 3s. Either way only this generation may act.
function pollHealth(myGen) {
  if (myGen !== connGen) return;
  fetch("/api/health", { cache: "no-store" })
    .then((r) => r.ok)
    .catch(() => false)
    .then((ok) => {
      if (myGen !== connGen) return;
      if (ok) connect();
      else retryTimer = setTimeout(() => pollHealth(myGen), 3000);
    });
}
function applyBootstrap(b) {
  S = b.state; feed = b.feed || [];
  $("#ver").textContent = "v" + b.app.version;
  renderInstalls(b.installs);
  setConn(true);
  renderAll();
}
function setConn(ok) { const p = $("#st-conn"); p.textContent = ok ? "live" : "reconnecting..."; p.className = "pill " + (ok ? "good" : "bad"); }

// ---------------------------------------------------------------- alerts
let audioCtx = null;
function beep() {
  if (!S || !S.settings.alert_sound) return;
  try {
    audioCtx = audioCtx || new AudioContext();
    const o = audioCtx.createOscillator(), g = audioCtx.createGain();
    o.type = "sine"; o.frequency.value = 740;
    g.gain.setValueAtTime(0.06, audioCtx.currentTime);
    g.gain.exponentialRampToValueAtTime(0.0001, audioCtx.currentTime + 0.35);
    o.connect(g).connect(audioCtx.destination); o.start(); o.stop(audioCtx.currentTime + 0.36);
  } catch (_) { /* audio blocked until user interacts */ }
}
function onAlert(it) {
  toast(it.title + (it.detail ? ` - ${it.detail}` : ""), it.sev === "bad" ? "bad" : it.sev === "good" ? "good" : "warn");
  beep();
}
function toast(text, sev = "info") {
  const el = document.createElement("div");
  el.className = "toast " + sev; el.textContent = text;
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), 6000);
  while ($("#toasts").children.length > 5) $("#toasts").firstChild.remove();
}

// ---------------------------------------------------------------- render
function renderAll() { renderStatus(); render(); renderFeed(); }
// Hidden tab (minimised / another tab in front): nothing is drawn; catch up once when it shows again.
document.addEventListener("visibilitychange", () => { if (visible() && S) renderAll(); });
function render() {
  if (!S) return;
  renderGroupBadge();
  ({ mining: renderMining, wallet: renderWallet, group: renderGroup, settings: renderSettings }[activeTab] || (() => {}))();
}

function renderStatus() {
  if (!S) return;
  const g = $("#st-game");
  g.textContent = S.game.running ? `game: running${S.game.ram_mb ? ` · ${(S.game.ram_mb / 1024).toFixed(1)} GB` : ""}` : "game: not running";
  g.className = "pill " + (S.game.running ? "good" : "");
  const M = S.mining || {};
  const lp = $("#st-loc");
  lp.textContent = `mining at: ${M.place_name || S.location.place || "-"}${M.picked && M.picked !== "auto" ? " (picked)" : ""}`;
  lp.className = "pill " + (M.place_name ? "good" : "");
  const sh = S.ship;
  $("#st-ship").textContent = sh ? `${sh.confirmed ? "flying" : "ship"}: ${sh.ship}` : "ship: -";
  const W = S.wallet || {};
  const bp = $("#st-bal");
  bp.textContent = W.balance != null ? `balance: ${aUEC(W.balance)}${W.session_change ? ` (${signed(W.session_change)})` : ""}` : "balance: -";
  bp.className = "pill " + (W.session_change > 0 ? "good" : W.session_change < 0 ? "warn" : "");
}

function renderFeed(fresh = false) {
  const list = feed.slice(-40).reverse();
  html("#feed", list.length ? list.map((f, i) => `<li class="${f.alert ? "alert" : ""} ${fresh && i === 0 ? "fresh" : ""}">
      <span class="t">${tLocal(f.ts)}</span><span class="sev ${esc(f.sev)}"></span>
      <span>${esc(f.title)}${f.detail ? ` <span class="muted small">${esc(f.detail)}</span>` : ""}</span></li>`).join("")
    : `<li class="empty">Group members' quality rocks, arrivals and logins show up here.</li>`);
}

function table(el, head, rows, empty = "No data yet.") {
  html(el, rows.length
    ? `<thead><tr>${head.map((h) => `<th class="${h.endsWith("#") ? "num" : ""}">${esc(h.replace(/#$/, ""))}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody>`
    : `<tbody><tr><td class="empty">${esc(empty)}</td></tr></tbody>`);
}
function tile(label, value, sub = "") {
  return `<div class="tile"><div class="label">${esc(label)}</div><div class="value">${value}</div><div class="sub">${esc(sub)}</div></div>`;
}

// ---------------------------------------------------------------- mining
const RARITY_TAG = { Legendary: "bad", Epic: "warn", Rare: "good", Uncommon: "", Common: "" };
const rarityTag = (r) => r ? `<span class="tag ${RARITY_TAG[r] ?? ""}">${esc(r)}</span>` : "";
const pctTxt = (p) => (p == null ? "" : `${p}%`);
let minePlaces = null, mineDecodeTyped = null;
async function loadMinePlaces() {
  try { minePlaces = (await (await fetch("/api/mining_places")).json()).places; } catch { minePlaces = []; }
  renderMining();
}
function decodedRows(rows, withP) {
  return rows.map((c) => `<tr class="${c.fits ? "" : "muted"}"><td><b>${c.count} &times;</b> ${esc(c.label)} ${rarityTag(c.rarity)}</td>
    <td class="small muted">${esc(c.group)}</td><td class="num">${fmtN(c.sig)} each</td>${withP ? `<td class="num">${pctTxt(c.p)}</td>` : ""}</tr>`);
}
function renderRocksSeen() {
  const KIND = { hand: "hand", ROC: "ROC", ship: "ship" };
  table("#rocks-seen", ["Rock", "Mined by", "Times#", "Last seen", "Where you were"], (S.rocks_seen || []).map((r) =>
    `<tr><td><b>${esc(r.rock)}</b></td><td>${esc(KIND[r.kind] || r.kind)}</td><td class="num">${r.n}</td>
     <td class="small">${tLocal(r.last)}</td><td class="small">${esc(r.places.map(([p, c]) => p + (c > 1 ? " ×" + c : "")).join(", ")) || '<span class="muted">-</span>'}</td></tr>`),
    "No rocks named in the log yet this session.");
}
function renderMining() {
  renderRocksSeen();
  const M = S.mining;
  if (!M) return;
  if (minePlaces === null) { minePlaces = []; loadMinePlaces(); }
  if (oreFind === null) renderOreFind();
  const sel = $("#mine-place");
  if (document.activeElement !== sel) {
    const autoName = M.auto_place ? (minePlaces.find((p) => p.slug === M.auto_place) || {}).name || M.auto_place : "unknown";
    let opts = S.settings.read_game_log === false
      ? `<option value="auto">Pick where you mine (Game.log is off)</option>`
      : `<option value="auto">Auto: last quantum jump (${esc(autoName)})</option>`;
    let sys = null;
    for (const p of minePlaces) {
      if (p.system !== sys) { if (sys !== null) opts += "</optgroup>"; sys = p.system; opts += `<optgroup label="${esc(sys || "?")}">`; }
      opts += `<option value="${esc(p.slug)}">${esc(p.name)}${p.type && p.type !== "Asteroid" ? ` (${esc(p.type.toLowerCase())})` : ""}</option>`;
    }
    if (sys !== null) opts += "</optgroup>";
    if (sel.dataset.sig !== opts) { sel.innerHTML = opts; sel.dataset.sig = opts; }
    sel.value = M.picked || "auto";
  }
  // a failed spawn-data refresh is the only sign a new patch's signatures may be missing: say so
  const stale = M.data && M.data.stale ? " · refresh failed - a new patch's signatures may not match" : "";
  $("#mine-status").textContent = `screen reading: ${M.status} · game data ${M.data_version}${stale}`;
  // last ping (or a number typed in)
  const T = mineDecodeTyped, sg = M.signature;
  if (T) {
    html($("#mine-sig"), `<div class="big">${fmtN(T.value)}</div><div class="muted small">typed in · decoded for ${esc(M.place_name || "anywhere (no location)")}</div>`);
    table("#mine-decoded", ["What", "Kind", "Base#", ...(T.place ? ["Odds#"] : [])], decodedRows(T.decoded, !!T.place), "Nothing spawns with that signature here.");
  } else if (sg) {
    html($("#mine-sig"), `<div class="big">${fmtN(sg.value)}</div><div class="muted small">${tLocal(sg.ts)} · ${esc(sg.place_name || "location unknown: pick it above")}</div>`);
    table("#mine-decoded", ["What", "Kind", "Base#", ...(sg.place ? ["Odds#"] : [])], decodedRows(sg.decoded, !!sg.place), "Nothing known spawns with that signature here.");
  } else {
    html($("#mine-sig"), `<div class="muted">No ping read yet. Ping your radar near a mining area; the number over a cluster is read off the screen.</div>`);
    table("#mine-decoded", [], []);
  }
  // last rock
  const R = M.results;
  html($("#mine-rock"), R ? `<div><b>${esc(R.rock || "?")}</b> ${R.difficulty ? `<span class="tag">${esc(R.difficulty)}</span>` : ""}</div>
    <div class="small">mass ${fmtN(R.mass)} · resistance ${R.res ?? "-"}% · instability ${R.inst ?? "-"} · ${R.scu ?? "-"} SCU</div>`
    : `<div class="muted">No rock scanned yet. Scan one in mining mode and its RESULTS panel is read.</div>`);
  table("#mine-comp", ["Share#", "Material", "Quality#"], (R ? R.comp : []).map((c) =>
    `<tr><td class="num">${c.pct}%</td><td>${esc(c.ore)}</td><td class="num">${c.q ?? ""}</td></tr>`), "");
  // chart for this place
  $("#mine-chart-note").textContent = M.place_name ? `${M.place_name}${M.place_system ? " · " + M.place_system : ""}` : "pick a location above";
  const hi = (d, n) => n >= d.cluster[0] && n <= d.cluster[1];
  table("#mine-chart", ["Deposit", "Kind", "Odds#", "Cluster#", "1#", "2#", "3#", "4#", "5#", "6#", "7#", "8#"],
    M.chart.map((d) => `<tr><td>${esc(d.label)} ${rarityTag(d.rarity)}</td><td class="small muted">${esc(d.group)}</td>
      <td class="num">${d.p}%</td><td class="num">${d.cluster[0]}-${d.cluster[1]}</td>
      ${d.sums.map((v, i) => `<td class="num ${hi(d, i + 1) ? "" : "muted"}">${hi(d, i + 1) ? `<b>${fmtN(v)}</b>` : fmtN(v)}</td>`).join("")}</tr>`),
    "No mining data for this location.");
  // cargo
  const C = M.cargo;
  html($("#mine-cargo-head"), C ? `<div><b>${C.used ?? "-"} / ${C.capacity ?? "-"} SCU</b> <span class="muted small">${tLocal(C.ts)}</span></div>`
    : `<div class="muted">Not read yet (the CARGO panel of a mining ship's HUD).</div>`);
  table("#mine-cargo", ["Material", "Quality#", "SCU#"], (C ? C.items : []).map((i) =>
    `<tr><td>${esc(i.ore)}</td><td class="num">${i.q ?? ""}</td><td class="num">${i.scu}</td></tr>`), "");
  table("#mine-tally", ["Rock", "Rocks#", "Avg quality#"], M.tally.map((t) =>
    `<tr><td>${esc(t.ore)}</td><td class="num">${t.rocks}</td><td class="num">${t.avg_q ?? ""}</td></tr>`), "None here yet.");
  renderMiningGroup(M);
  table("#mine-scans", ["Time", "Rock", "Mass#", "SCU#", "Ping#"], M.scans.map((s) =>
    `<tr><td class="small">${dLocal(s.ts)}</td><td>${esc(s.rock)}</td><td class="num">${fmtN(s.mass)}</td><td class="num">${s.scu ?? ""}</td><td class="num">${s.sig ? fmtN(s.sig) : ""}</td></tr>`), "");
}
$("#mine-place").onchange = (e) => saveSettings({ mining_place: e.target.value });
const oreList = (o) => Object.entries(o || {}).map(([k, v]) => `${esc(k)} ${v}`).join(", ");
function renderMiningGroup(M) {
  const G = M.group;
  if (!G) return;
  for (const id of ["#mine-q", "#mine-q-slider"]) if (document.activeElement !== $(id)) $(id).value = G.min_q;
  $("#mine-grp-since").textContent = `since ${dLocal(G.since)} · ${G.rocks} quality ${G.min_q}+ rocks (${G.hq_scu} SCU) · ${G.scu} SCU mined in all`;
  html($("#mine-grp-note"), M.sharing
    ? `Everyone in your group with SC MineLink or SC DataLink shares how much they mine (worked out from their cargo hold). A rock with an ore of quality ${G.min_q}+ goes in the rock log once it's mined, with the SCU they actually got from it. Shared encrypted; members who were offline catch up within 30 min.`
    : "Only your own mining shows here: join or create a group (Group tab) to share it with your crew.");
  table("#mine-grp", ["Player", `Quality ${G.min_q}+ rocks#`, "SCU from them#", "SCU mined in all#", "Mined", "Quality rocks"], G.players.map((p) =>
    `<tr><td><b>${esc(p.player)}</b></td><td class="num">${p.rocks}</td><td class="num">${p.hq_scu}</td><td class="num">${p.scu}</td>
      <td class="small">${oreList(p.ores)}</td><td class="small muted">${oreList(p.found)}</td></tr>`),
    "Nothing yet. Scan a rock and mine it; your group's records show up here too.");
  html($("#mine-grp-ores"), Object.keys(G.ores).length ? `<b>Group total:</b> ${oreList(G.ores)} SCU` : "");
  table("#mine-grp-log", ["Time", "Player", "Rock", "Quality#", "SCU of it#", "SCU in all#", "Where"], G.log.map((r) =>
    `<tr><td class="small">${tLocal(r.ts)}</td><td>${esc(r.player)}</td><td>${esc(r.hq_ore || r.rock || "")}
      <span class="small muted">${oreList(r.ores)}</span></td><td class="num"><b>${r.q}</b></td>
      <td class="num"><b>${r.hq_scu}</b></td><td class="num">${r.scu}</td>
      <td class="small muted">${esc(r.place_name || r.place || "")}</td></tr>`), `No quality ${G.min_q}+ rocks mined yet.`);
}
const setMineQ = (v) => { v = Math.max(0, Math.min(1000, Math.round(Number(v) || 0))); $("#mine-q").value = v; $("#mine-q-slider").value = v; return v; };
$("#mine-q-slider").oninput = (e) => setMineQ(e.target.value);                 // follows the slider while dragging
$("#mine-q-slider").onchange = (e) => saveSettings({ mining_hq_quality: setMineQ(e.target.value) });
$("#mine-q").onchange = (e) => saveSettings({ mining_hq_quality: setMineQ(e.target.value) });
$("#mine-grp-reset").onclick = () => { if (confirm("Start a new mining tally from now? (Older records are kept, just not counted.)")) post("/api/mining_tally", { action: "reset" }); };
$("#mine-grp-12h").onclick = () => post("/api/mining_tally", { action: "12h" });
$("#mine-grp-copy").onclick = () => {
  const G = S.mining && S.mining.group;
  if (!G) return;
  const lines = [`Mining tally since ${dLocal(G.since)}: ${G.scu} SCU mined, ${G.rocks} quality ${G.min_q}+ rocks (${G.hq_scu} SCU)`]
    .concat(G.players.map((p) => `- ${p.player}: ${p.scu} SCU mined (${Object.entries(p.ores).map(([k, v]) => `${k} ${v}`).join(", ") || "-"}), ${p.rocks} quality rocks (${p.hq_scu} SCU)`))
    .concat(G.log.slice().reverse().map((r) => `  ${tLocal(r.ts)} ${r.player}: ${r.hq_ore} q${r.q}, ${r.hq_scu} SCU of it (${r.scu} in all)${r.place_name ? " at " + r.place_name : ""}`));
  if (Object.keys(G.ores).length) lines.push(`Total: ${Object.entries(G.ores).map(([k, v]) => `${k} ${v}`).join(", ")} SCU`);
  copyText(lines.join("\n"), "mining tally");
};
// ore finder (Mining tab)
let oreFind = null;      // last /api/mining_find answer
async function loadOreFind() {
  const ore = $("#ore-pick").value, kind = $("#ore-kind").value;
  try { oreFind = await (await fetch(`/api/mining_find?ore=${encodeURIComponent(ore)}&group=${encodeURIComponent(kind)}`)).json(); }
  catch { oreFind = { ores: [], rows: [] }; }
  renderOreFind();
}
function renderOreFind() {
  if (oreFind === null) { oreFind = { ores: [], rows: [] }; loadOreFind(); return; }
  // the picker lists what the chosen kind of mining can find (all kinds: one group each)
  const sel = $("#ore-pick"), want = $("#ore-kind").value, cur = sel.value;
  const KIND = { "Ship Mining": "Ship mining", "Vehicle Mining": "ROC (vehicle) mining", "FPS Mining": "Hand (FPS) mining" };
  const by = oreFind.by_group || {};
  const opts = `<option value="">Pick an ore...</option>` + Object.entries(by).filter(([g]) => !want || g === want)
    .map(([g, ores]) => `<optgroup label="${esc(KIND[g] || g)}">${ores.map((o) => `<option>${esc(o)}</option>`).join("")}</optgroup>`).join("");
  if (sel.dataset.sig !== opts) {
    sel.innerHTML = opts; sel.dataset.sig = opts;
    sel.value = [...sel.options].some((o) => o.value === cur) ? cur : "";
  }
  const kind = { "Ship Mining": "ship", "Vehicle Mining": "ROC", "FPS Mining": "hand" };
  table("#ore-find", ["Place", "Kind", "Mostly#", "Some#", "Best quality#", "Rocks it's in"], oreFind.rows.map((r) => r.note
    ? `<tr><td colspan="6"><b>${esc(r.name)}</b>${r.system ? ` <span class="muted small">${esc(r.system)}</span>` : ""}
       <span class="muted small"> · ${esc(kind[r.group] || r.group)} · not in the game's spawn data, so no odds or quality</span></td></tr>`
    : `<tr class="clickable" data-slug="${esc(r.slug)}" title="Make this your mining location">
    <td><b>${esc(r.name)}</b> <span class="muted small">${esc([r.type, r.parent && r.parent !== r.system ? r.parent : "", r.system].filter(Boolean).join(" · "))}</span></td>
    <td>${esc(kind[r.group] || r.group)}</td><td class="num">${r.main ? r.main + "%" : "-"}</td><td class="num">${r.any}%</td>
    <td class="num">${r.q || "-"}</td><td class="small">${esc(r.rocks.join(", "))}</td></tr>`),
    $("#ore-pick").value ? "That ore doesn't spawn for this kind of mining." : "Pick an ore to see where it spawns.");
  $("#ore-find-note").textContent = `${(oreFind.ores || []).length} ores in the game data (${S.mining ? S.mining.data_version : "?"})`;
}
$("#ore-pick").onchange = loadOreFind;
$("#ore-kind").onchange = loadOreFind;
$("#ore-find").onclick = (e) => {
  const tr = e.target.closest("tr[data-slug]");
  if (tr) { saveSettings({ mining_place: tr.dataset.slug }); $("#mine-place").value = tr.dataset.slug; }
};
$("#mine-decode").oninput = async (e) => {
  const v = e.target.value.replace(/[^0-9]/g, "");
  if (!v) { mineDecodeTyped = null; renderMining(); return; }
  try {
    const r = await (await fetch(`/api/mining_decode?sig=${v}`)).json();
    mineDecodeTyped = r.ok ? r : null;
  } catch { mineDecodeTyped = null; }
  renderMining();
};



// ----------------------------------------------------------------- group
function memberChips(P) {
  const members = P.members || [];
  return P.state !== "on" ? `<div class="muted small">${esc(P.state || "")}</div>`
    : members.length ? `<div>${members.map((m) => m.refused
        ? `<span class="pchip hostile">${esc(m.handle)} - KEY CHANGED <button data-forget="${esc(m.handle)}">Trust new key</button></span>`
        : `<span class="pchip ${m.online ? "friendly" : ""}" title="${m.online ? "heard from in the last 15 min" : "heard from earlier this session"}">${esc(m.handle)}${m.app
            ? ` <span class="muted small">${esc(m.an || "SC DataLink")} v${esc(m.app)}${m.an === "SC MineLink" && loadedVersion && m.app !== loadedVersion && verLess(m.app, loadedVersion) ? " · outdated" : ""}</span>` : ""}</span>`).join("")}</div>`
      : `<div class="muted small">Connected. Members show up here when they start SC MineLink or SC DataLink.</div>`;
}
function partyLine(P) {
  const online = (P.members || []).filter((m) => m.online).length;
  return P.state === "on"
    ? `${P.connection === "connected" ? "connected" : P.connection} · ${online} online · ${fmtN(P.sent || 0)} messages sent this session`
    : (P.state || "");
}
$("#grp-members").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-forget]"); if (!b) return;
  if (confirm(`Trust ${b.dataset.forget}'s new key? Only do this if they reinstalled or changed PC.`))
    post("/api/party_forget", { handle: b.dataset.forget });
});

let grpShow = false;
function renderGroupBadge() {
  const P = S.party || {};
  const on = P.state === "on" && P.connection === "connected";
  const b = $("#group-badge");
  const n = (P.members || []).filter((m) => m.online).length + 1;     // you included
  // only worth showing when someone else is online: "1" would just be you
  b.textContent = on ? (n > 1 ? String(n) : "") : S.settings.group_code ? "" : "!";
  b.className = "badge " + (on ? "count" : "attn");      // the count is information; "!" = no group set up yet
  b.title = on ? "Group members online (you included)" : S.settings.group_code ? "" : "No group yet: create or join one";
}
function renderGroup() {
  const st = S.settings, P = S.party || {}, code = st.group_code || "", relay = st.relay_url || "";
  $("#grp-have").style.display = code ? "" : "none";
  $("#grp-none").style.display = code ? "none" : "";
  $("#grp-code").textContent = grpShow ? code : code.replace(/-[0-9A-Z]{4}/g, "-••••");
  $("#grp-show").textContent = grpShow ? "Hide" : "Show";
  $("#grp-relay").textContent = relay || "none - public relays (built in)";
  $("#grp-relay").classList.toggle("muted", !relay);
  $("#grp-copy-relay").style.display = relay ? "" : "none";
  $("#grp-and-relay").style.display = relay ? "" : "none";
  const stopped = String(P.connection || "").startsWith("stopped");
  $("#grp-stopped").style.display = code && stopped ? "" : "none";
  $("#grp-stopped-why").textContent = stopped ? String(P.connection).replace(/^stopped: /, "") : "";
  $("#grp-share").checked = !!st.party_share;
  $("#grp-state").textContent = partyLine(P);
  html("#grp-members", memberChips(P));
  $("#grp-mode").textContent = P.mode === "relay" ? "your own relay" : P.mode === "nostr" ? "public Nostr relays" : "";
  table("#grp-relays", ["Relay", "Status", ""], (P.relays || []).map((r) =>
    `<tr><td class="small">${esc(r.url)}</td><td><span class="tag ${r.state === "connected" ? "good" : r.state === "connecting" ? "" : "warn"}">${esc(r.state)}</span></td>
      <td class="small muted">${esc(r.error || "")}</td></tr>`),
    code ? "Not connected yet." : "Create or join a group first.");
  const ta = $("#grp-nostr");
  if (document.activeElement !== ta && !ta.dataset.dirty) ta.value = (st.nostr_relays || []).join("\n");
  ta.placeholder = "built-in list:\n" + (S.default_nostr_relays || []).join("\n");
  if (document.activeElement !== $("#grp-own-relay")) $("#grp-own-relay").value = st.relay_url || "";
}
async function groupAction(action, code = "", relay = "") {
  const r = await post("/api/group", { action, code, relay });
  if (!r) return;
  $("#grp-msg").textContent = r.ok ? "" : r.error;
  if (r.ok && action === "create") { grpShow = true; toast("Group created - copy the code and send it to your crew", "good"); }
  if (r.ok && action === "join") {
    $("#grp-join-code").value = ""; $("#grp-join-relay").value = "";
    toast(r.relay ? `Joined the group on ${r.relay}` : "Joined the group", "good");
  }
  if (r.ok && action === "leave") toast("Left the group", "info");
}
// A whole invite message (or code@address) pasted into Group code: split it into the two fields right away.
function splitPastedInvite() {
  const box = $("#grp-join-code"), text = box.value;
  const m = text.match(/(DL|VL)[-\s]?[0-9A-Z]{4}(?:[-\s]?[0-9A-Z]{4}){3,5}/i);
  const url = text.match(/\b(?:wss?|https?):\/\/[^\s'"<>]+/i) || (text.includes("@") ? [text.split("@")[1].trim().split(/\s/)[0]] : null)
    || text.match(/address:\s*(\S+)/i)?.slice(1);
  if (m && m[0] !== text.trim()) box.value = m[0].toUpperCase();
  if (url && url[0] && !$("#grp-join-relay").value) $("#grp-join-relay").value = url[0];
}
$("#grp-join-code").addEventListener("paste", () => setTimeout(splitPastedInvite, 0));
const joinNow = () => groupAction("join", $("#grp-join-code").value, $("#grp-join-relay").value);
$("#grp-create").onclick = () => groupAction("create");
$("#grp-new").onclick = () => {
  if (confirm("Start a new group on the public relays? You get a new code; your crew needs it to stay connected with you."
    + (S.settings.relay_url ? "\n\n(Your current group is on its own relay server - for a new group there, ask its host for an invite.)" : "")))
    groupAction("create");
};
$("#grp-leave").onclick = () => { if (confirm("Leave the group? You stop sharing and receiving mining records until you join again.")) groupAction("leave"); };
$("#grp-join").onclick = joinNow;
for (const id of ["#grp-join-code", "#grp-join-relay"]) $(id).onkeydown = (e) => { if (e.key === "Enter") joinNow(); };
$("#grp-show").onclick = () => { grpShow = !grpShow; renderGroup(); };
$("#grp-retry").onclick = () => { groupAction("retry"); toast("Reconnecting…", "info"); };
async function copyText(text, what) {
  try { await navigator.clipboard.writeText(text); toast(`${what} copied`, "good"); }
  catch (_) { grpShow = true; renderGroup(); toast("Couldn't copy - select it and copy it by hand", "warn"); }
}
$("#grp-copy").onclick = () => copyText((S.party && S.party.invite) || S.settings.group_code || "", "Invite");
$("#grp-copy-code").onclick = () => copyText(S.settings.group_code || "", "Group code");
$("#grp-copy-relay").onclick = () => copyText(S.settings.relay_url || "", "Relay address");
$("#grp-share").onchange = (e) => saveSettings({ party_share: e.target.checked });
$("#grp-nostr").oninput = (e) => { e.target.dataset.dirty = "1"; };
$("#grp-relays-save").onclick = async () => {
  const ta = $("#grp-nostr");
  await saveSettings({ nostr_relays: ta.value, relay_url: $("#grp-own-relay").value });
  delete ta.dataset.dirty;
  $("#grp-relays-msg").textContent = "saved - reconnecting";
  setTimeout(() => { $("#grp-relays-msg").textContent = ""; }, 4000);
};

// ---------------------------------------------------------------- wallet
const SCREEN_LABEL = { claim_screen: "Insurance claim", claim_done: "Claim confirmed", expedite: "Expedite offered", landing: "Landing services" };
const PRICE_LABEL = { repair: "repair", restock: "restock", refuel_quantum: "quantum fuel", refuel_hydrogen: "hydrogen" };
function renderWallet() {
  const W = S.wallet;
  if (!W) return;
  html("#wallet-tiles", [
    tile("Balance", W.balance != null ? aUEC(W.balance) : "-", W.at ? `read ${ago(W.at)}` : "open your mobiGlas once"),
    tile("Since SC MineLink started", W.session_change != null ? `${signed(W.session_change)} aUEC` : "-",
      W.session_start != null ? `from ${aUEC(W.session_start)}` : ""),
  ].join(""));
  $("#wallet-status").textContent = `screen reading: ${W.status}`;
  table("#wallet-recent", ["When", "Balance#", "Change#"], W.recent.map((r) =>
    `<tr><td class="small">${dLocal(r.ts)}</td><td class="num">${fmtN(r.value)}</td>
      <td class="num ${r.change > 0 ? "good-text" : r.change < 0 ? "bad-text" : "muted"}">${r.change == null ? "" : signed(r.change)}</td></tr>`),
    "No balance read yet. Open your mobiGlas in game.");
  table("#wallet-screens", ["When", "What", "Details"], W.screens.map((s) => {
    const det = s.kind === "landing"
      ? [s.location, ...Object.entries(s.prices || {}).map(([k, v]) => `${PRICE_LABEL[k] || k} ${fmtN(v)}`)].filter(Boolean).join(" · ")
      : [s.vehicle, s.fee != null ? `fee ${fmtN(s.fee)} aUEC` : ""].filter(Boolean).join(" · ");
    return `<tr><td class="small">${dLocal(s.ts)}</td><td>${esc(SCREEN_LABEL[s.kind] || s.kind)}</td><td class="small">${esc(det)}</td></tr>`;
  }), "Nothing seen yet.");
}

// -------------------------------------------------------------- settings
function renderSettings() {
  const st = S.settings;
  if (document.activeElement !== $("#set-port")) $("#set-port").value = st.port;
  if (document.activeElement !== $("#set-autoclose")) $("#set-autoclose").value = st.auto_close_minutes ?? 60;
  $("#set-sound").checked = !!st.alert_sound;
  $("#set-wallet").checked = st.wallet_ocr !== false;
  $("#set-mining").checked = st.mining_ocr !== false;
  const logOn = st.read_game_log !== false;
  $("#set-gamelog").checked = logOn;
  $("#set-handle-row").style.display = logOn ? "none" : "";
  if (document.activeElement !== $("#set-handle")) $("#set-handle").value = st.handle || "";
  const U = S.update || {};
  $("#update-status").textContent = `${U.status || ""}${U.available && !U.can_install ? " (running from source)" : ""}`
    + (U.available && U.can_install ? " - use 'Update now' in the control window" : "");
  loadBrowsers(st.browser || "");
}
const saveSettings = (o) => post("/api/settings", o);
$("#set-sound").onchange = (e) => saveSettings({ alert_sound: e.target.checked });
$("#set-wallet").onchange = (e) => saveSettings({ wallet_ocr: e.target.checked });
$("#set-mining").onchange = (e) => saveSettings({ mining_ocr: e.target.checked });
$("#set-gamelog").onchange = (e) => saveSettings({ read_game_log: e.target.checked });
$("#set-handle").onchange = (e) => saveSettings({ handle: e.target.value.trim() });
$("#set-autoclose").onchange = (e) => saveSettings({ auto_close_minutes: Number(e.target.value) || 0 });
$("#set-port").onchange = (e) => saveSettings({ port: Number(e.target.value) || 3980 });
$("#update-check").onclick = async () => { $("#update-status").textContent = "checking…"; const r = await post("/api/update_check", {}); if (r) $("#update-status").textContent = r.status || ""; };
$("#open-data").onclick = () => post("/api/open_folder", { which: "data" });
// The browsers Windows lists as installed, fetched once; the dashboard opens in the chosen one (browsers.py).
var browserList = null;   // var, not let: renderSettings may run before this line while the page loads
async function loadBrowsers(chosen) {
  if (browserList == null) {
    browserList = [];
    try { browserList = (await (await fetch("/api/browsers")).json()).browsers || []; } catch (_) { browserList = null; return; }
  }
  const sel = $("#set-browser");
  if (sel.options.length !== browserList.length + 1) {
    html("#set-browser", `<option value="">Windows' default browser</option>` + browserList.map((b) =>
      `<option value="${esc(b.path)}" title="${esc(b.path)}">${esc(b.name)}</option>`).join(""));
  }
  if (document.activeElement !== sel) sel.value = chosen;
}
$("#set-browser").onchange = (e) => saveSettings({ browser: e.target.value });
$("#set-browser-try").onclick = () => { post("/api/open_dashboard", {}); toast("Opening a dashboard tab…", "info"); };

function renderInstalls(info) {
  if (!info) return;
  const sel = $("#version-select");
  sel.innerHTML = info.installs.map((i) => `<option value="${esc(i.version)}" ${i.version === info.active ? "selected" : ""}>${esc(i.version)}${i.log_exists ? "" : " (no log)"}</option>`).join("")
    || `<option>no install found</option>`;
  table("#installs", ["Version", "Folder", "Game.log", "Build"],
    info.installs.map((i) => `<tr><td>${esc(i.version)}${i.version === info.active ? ' <span class="tag good">active</span>' : ""}</td><td class="small">${esc(i.path)}</td>
      <td>${i.log_exists ? "present" : '<span class="muted">not yet</span>'}</td><td class="small muted">${esc([(i.build || {}).branch, (i.build || {}).build].filter(Boolean).join(" / "))}</td></tr>`),
    "No Star Citizen install found on any drive.");
}
$("#version-select").onchange = (e) => post("/api/version", { version: e.target.value });

async function post(url, body) {
  try {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return await r.json();
  } catch (e) { toast("Request failed: " + e.message, "bad"); }
}

// ---------------------------------------------- Mining sub-tabs (data-subtabs / data-sub-of)
// The panels keep their element ids, so the render functions fill them whether or not they're showing.
function initSubtabs(name, def) {
  const bar = document.querySelector(`[data-subtabs="${name}"]`);
  if (!bar) return;
  const show = (sub) => {
    localStorage.setItem("ml-sub-" + name, sub);
    bar.querySelectorAll(".chip").forEach((c) => c.classList.toggle("on", c.dataset.sub === sub));
    document.querySelectorAll(`[data-sub-of="${name}"]`).forEach((el) => { el.hidden = el.dataset.subName !== sub; });
  };
  bar.onclick = (e) => { const b = e.target.closest("[data-sub]"); if (b) show(b.dataset.sub); };
  const saved = localStorage.getItem("ml-sub-" + name);
  show(saved && bar.querySelector(`[data-sub="${saved}"]`) ? saved : def);
}
initSubtabs("mining", "live");

showTab(activeTab);
connect();
