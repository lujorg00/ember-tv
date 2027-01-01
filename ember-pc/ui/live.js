// Ember PC / Ember TV: Live TV from your Xtream provider, through lucapi (/live/*).
// The guide: what's on the channel you're on at the top, your groups, then the grid (channels down the side, the
// programmes along a time ruler, the past dimmed, a glowing line at now). Choosing a programme that's on plays the
// channel; one that's finished plays it from the start on channels that keep recordings. On the PC the player gets
// the whole group, so Up and Down change channel while you watch.
"use strict";

const LV = { group: store.get("liveGroup", "all"), groups: null, from: 0, hours: 8, chans: [], progs: {}, total: 0,
  loading: false, sel: null, desc: new Map(), favs: new Set(), timer: null };
const LV_PXM = 6.4;            // pixels a minute: half an hour is 192 px
const lvTime = (t) => new Date(t * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
const lvNow = () => Math.floor(Date.now() / 1000);

async function showLive() {
  const v = $("#view");
  clearInterval(LV.timer);
  v.innerHTML = "";
  const page = h(`<div class="live fade-in">
    <section class="lv-head"><div class="lv-info"><div class="lv-wait">Loading your channels…</div></div><div class="lv-card"></div></section>
    <div class="lv-bar"><div class="strip lv-groups"></div><div class="lv-clock"></div></div>
    <div class="lv-grid"><div class="lv-scroll"><div class="lv-ruler"></div><div class="lv-rows"></div><div class="lv-nowline"><b></b></div></div></div>
  </div>`);
  v.appendChild(page);
  let g;
  try { g = await getJson(`${feed()}/live/groups`, 15000); }
  catch (e) {
    const setup = /isn't set up|404/i.test(e.message);
    $(".lv-head", page).innerHTML = `<div class="lv-setup"><h1>Live TV</h1>${setup
      ? `<p>Live TV isn't set up yet. On the Pi, run this and type your provider's server, username and password when it asks:</p>
         <pre>cd ~/ember-feed-src && git pull -q && bash lucapi/iptv-setup.sh</pre><p>Then come back here.</p>`
      : `<p>Couldn't reach lucapi for the channels (${esc(e.message)}).</p>`}</div>`;
    page.querySelectorAll(".lv-bar, .lv-grid").forEach(x => x.remove());
    return;
  }
  LV.groups = g;
  try { LV.favs = new Set((await getJson(`${feed()}/live/favourites`, 8000)).favourites || []); } catch (e) {}
  if (LV.group !== "all" && LV.group !== "fav" && !g.groups.some(x => String(x.id) === String(LV.group))) LV.group = "all";
  lvGroups(page);
  await lvLoad(page, true);
  LV.timer = setInterval(() => {
    if (!page.isConnected) return clearInterval(LV.timer);
    if (document.body.classList.contains("playing")) return;
    lvTick(page);
  }, 30000);
  const scroll = $(".lv-grid", page);
  scroll.addEventListener("scroll", () => {
    if (scroll.scrollTop + scroll.clientHeight > scroll.scrollHeight - 600) lvLoad(page, false);
  }, { passive: true });
}

function lvGroups(page) {
  const g = LV.groups, bar = $(".lv-groups", page);
  const chip = (id, label, n) => `<button class="btn-chip chip lv-chip${String(LV.group) === String(id) ? " on" : ""}${id === "fav" ? " fav" : ""}" data-g="${esc(id)}">${esc(label)}${n != null ? ` <small>${n}</small>` : ""}</button>`;
  bar.innerHTML = chip("fav", "★ Favourites", g.favourites) + chip("all", "All channels", g.total) + g.groups.map(x => chip(x.id, x.name, x.count)).join("");
  bar.querySelectorAll(".lv-chip").forEach(c => c.onclick = () => {
    LV.group = c.dataset.g; store.set("liveGroup", LV.group);
    bar.querySelectorAll(".lv-chip").forEach(x => x.classList.toggle("on", x === c));
    lvLoad(page, true);
  });
  if (typeof arrowize === "function") arrowize(bar);
}

async function lvLoad(page, fresh) {
  if (LV.loading) return;
  if (!fresh && LV.chans.length >= LV.total) return;
  LV.loading = true;
  if (fresh) {
    LV.from = Math.floor(lvNow() / 1800) * 1800 - 1800;      // from the half hour before the last one
    LV.chans = []; LV.progs = {};
    $(".lv-rows", page).innerHTML = `<div class="lv-wait">Loading the guide…</div>`;
    $(".lv-grid", page).scrollTop = 0;
  }
  let r;
  try {
    r = await getJson(`${feed()}/live/guide?group=${encodeURIComponent(LV.group)}&offset=${LV.chans.length}&limit=60&from=${LV.from}&hours=${LV.hours}`, 20000);
  } catch (e) { LV.loading = false; toast("Couldn't load the guide: " + e.message); return; }
  LV.loading = false;
  if (!page.isConnected) return;
  LV.total = r.total;
  LV.chans.push(...r.channels);
  Object.assign(LV.progs, r.progs);
  const rows = $(".lv-rows", page);
  if (fresh) rows.innerHTML = "";
  if (fresh) lvRuler(page);
  if (!LV.chans.length) rows.innerHTML = `<div class="lv-wait">${LV.group === "fav" ? "No favourites yet. Choose a channel, then ★ Add to favourites." : "No channels in this group."}</div>`;
  r.channels.forEach(ch => rows.appendChild(lvRow(page, ch)));
  lvTick(page);
  if (fresh && LV.chans.length) {
    const first = rows.querySelector(".lv-prog.now") || rows.querySelector(".lv-prog");
    if (first) lvSelect(page, first);
    // the grid starts at now
    const sc = $(".lv-scroll", page).parentElement;
    sc.scrollLeft = Math.max(0, (lvNow() - LV.from) / 60 * LV_PXM - 220);
  }
}

function lvRuler(page) {
  const ruler = $(".lv-ruler", page);
  const slots = LV.hours * 2;
  ruler.innerHTML = `<div class="lv-corner"></div>` + Array.from({ length: slots }, (_, i) =>
    `<div style="width:${30 * LV_PXM}px">${lvTime(LV.from + i * 1800)}</div>`).join("");
}

function lvRow(page, ch) {
  const now = lvNow();
  const row = h(`<div class="lv-row" data-ch="${ch.id}">
    <button class="lv-ch${ch.logo ? " has-logo" : ""}" title="Watch ${esc(ch.name)} live">${ch.num ? `<b>${ch.num}</b>` : ""}${ch.logo ? `<img src="${esc(ch.logo)}" alt="${esc(ch.name)}" loading="lazy" onerror="this.parentElement.classList.remove('has-logo'); this.remove()">` : ""}<span>${esc(ch.name)}</span>${LV.favs.has(ch.id) ? `<i class="lv-star">★</i>` : ""}</button>
    <div class="lv-lane" style="width:${LV.hours * 60 * LV_PXM}px"></div></div>`);
  $(".lv-ch", row).onclick = () => lvPlay(ch);
  $(".lv-ch", row).addEventListener("focus", () => lvSelect(page, row.querySelector(".lv-prog.now") || null, ch));
  const lane = $(".lv-lane", row);
  const progs = LV.progs[String(ch.id)] || [];
  if (!progs.length) lane.appendChild(h(`<div class="lv-empty">No guide for this channel</div>`));
  progs.forEach(p => {
    const s = Math.max(p.s, LV.from), e = Math.min(p.e, LV.from + LV.hours * 3600);
    if (e <= s) return;
    const w = (e - s) / 60 * LV_PXM;
    const b = h(`<button class="lv-prog${p.e <= now ? " past" : p.s <= now ? " now" : ""}${w < 90 ? " tiny" : ""}" style="left:${(s - LV.from) / 60 * LV_PXM}px;width:${Math.max(8, w - 4)}px" title="${esc(p.t)} · ${lvTime(p.s)}–${lvTime(p.e)}">
      <span>${esc(p.t)}</span><small>${lvTime(p.s)}</small></button>`);
    b._p = p; b._ch = ch;
    b.addEventListener("focus", () => lvSelect(page, b));
    b.addEventListener("mouseenter", () => { clearTimeout(lvRow.t); lvRow.t = setTimeout(() => lvSelect(page, b), 140); });
    b.onclick = () => lvChoose(b);
    lane.appendChild(b);
  });
  return row;
}

/** The top of the page: the channel and programme you're on, with what you can do with it. */
async function lvSelect(page, b, chOnly) {
  const ch = b ? b._ch : chOnly, p = b ? b._p : null;
  if (!ch) return;
  LV.sel = { ch, p };
  page.querySelectorAll(".lv-prog.sel").forEach(x => x.classList.remove("sel"));
  if (b) b.classList.add("sel");
  const now = lvNow();
  const state = !p ? "" : p.e <= now ? "earlier" : p.s <= now ? "on now" : `at ${lvTime(p.s)}`;
  const canStart = p && p.s <= now && ch.archive > 0 && now - p.s < ch.archive * 86400;
  const pct = p && p.s <= now && p.e > now ? Math.round((now - p.s) / (p.e - p.s) * 100) : 0;
  const info = $(".lv-info", page);
  info.innerHTML = `<div class="lv-line">${ch.num ? `<span class="lv-num">${ch.num}</span>` : ""}<span class="lv-chn">${esc(ch.name)}</span>${state ? `<span class="muted">·</span><em class="lv-state">${state}</em>` : ""}</div>
    <h1>${esc(p ? p.t : ch.name)}</h1>
    ${p ? `<div class="lv-times"><span>${lvTime(p.s)} – ${lvTime(p.e)}</span>${pct ? `<div class="lv-prog-bar"><i style="width:${pct}%"></i></div><span>${Math.max(1, Math.round((p.e - now) / 60))} min left</span>` : ""}</div>` : ""}
    <p class="lv-desc"></p>
    <div class="btns lv-btns">
      ${!p || (p.s <= now && p.e > now) ? `<button class="btn primary lv-watch">▶ Watch live</button>` : p.e <= now && canStart ? `<button class="btn primary lv-start">▶ Watch from the start</button>` : p.s > now ? `<button class="btn" disabled>Starts at ${lvTime(p.s)}</button>` : ""}
      ${p && p.s <= now && p.e > now && canStart ? `<button class="btn lv-start">From the start</button>` : ""}
      ${p && p.e <= now && !canStart ? `<button class="btn primary lv-watch">▶ Watch ${esc(ch.name)} live</button>` : ""}
      <button class="btn lv-fav">${LV.favs.has(ch.id) ? "★ In favourites" : "☆ Add to favourites"}</button>
    </div>`;
  info.querySelectorAll(".lv-watch").forEach(x => x.onclick = () => lvPlay(ch));
  info.querySelectorAll(".lv-start").forEach(x => x.onclick = () => lvCatchup(ch, p));
  $(".lv-fav", info).onclick = () => lvFav(page, ch);
  lvCard(page, ch, p);
  // the programme's description, from lucapi (the guide grid leaves it out to stay small)
  if (p) {
    const k = `${ch.id}:${p.s}`;
    let d = LV.desc.get(k);
    if (d == null) {
      try { const r = await getJson(`${feed()}/live/prog?ch=${ch.id}&at=${p.s + 1}`, 8000); d = (r.prog && r.prog.d) || ""; } catch (e) { d = ""; }
      LV.desc.set(k, d);
    }
    if (LV.sel && LV.sel.p === p) $(".lv-desc", info).textContent = d;
  }
}

/** OK on a programme: on now plays the channel; finished plays it from the start where the channel keeps recordings. */
function lvChoose(b) {
  const p = b._p, ch = b._ch, now = lvNow();
  if (p.s <= now && p.e > now) return lvPlay(ch);
  if (p.e <= now) {
    if (ch.archive > 0 && now - p.s < ch.archive * 86400) return lvCatchup(ch, p);
    return toast(`${ch.name} doesn't keep recordings, so ${p.t} can't be watched now it's finished.`);
  }
  toast(`${p.t} starts at ${lvTime(p.s)} on ${ch.name}.`);
}

async function lvFav(page, ch) {
  try {
    const r = await fetch(`${feed()}/live/favourite`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: ch.id }) });
    LV.favs = new Set((await r.json()).favourites || []);
  } catch (e) { return toast("Couldn't change your favourites: " + e.message); }
  const on = LV.favs.has(ch.id);
  toast(on ? `${ch.name} is in your favourites` : `${ch.name} is out of your favourites`);
  const row = page.querySelector(`.lv-row[data-ch="${ch.id}"] .lv-ch`);
  if (row) { row.querySelectorAll(".lv-star").forEach(x => x.remove()); if (on) row.appendChild(h(`<i class="lv-star">★</i>`)); }
  if (LV.groups) { LV.groups.favourites = LV.favs.size; const c = page.querySelector('.lv-chip[data-g="fav"] small'); if (c) c.textContent = LV.favs.size; }
  if (LV.sel && LV.sel.ch.id === ch.id) { const b = page.querySelector(".lv-prog.sel"); lvSelect(page, b, ch); }
}

/** The now line, the past dimming and the progress bar move on. */
function lvTick(page) {
  const now = lvNow();
  const x = (now - LV.from) / 60 * LV_PXM;
  const line = $(".lv-nowline", page);
  if (line) { line.style.left = `${220 + x}px`; $("b", line).textContent = lvTime(now); }
  page.querySelectorAll(".lv-prog").forEach(b => {
    b.classList.toggle("past", b._p.e <= now);
    b.classList.toggle("now", b._p.s <= now && b._p.e > now);
  });
  const d = new Date();
  $(".lv-clock", page).innerHTML = `<em>${d.getHours() >= 17 ? "Tonight" : d.getHours() >= 12 ? "This afternoon" : "This morning"}</em>
    <span>${d.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" })}</span><b>${lvTime(now)}</b>`;
  if (now - LV.from > (LV.hours - 2) * 3600) lvLoad(page, true);      // keep the window ahead of now
}

// ---------------------------------------------------------------- the preview
// The channel you're on plays in the box at the top right (muted), a moment after you stop on it, as on Sky.
// Your provider allows very few connections, so there's only ever one preview, and it stops before you watch.
LV.preview = null; LV.previewCh = null;
function lvCard(page, ch, p) {
  const card = $(".lv-card", page);
  const now = lvNow();
  if (!card.querySelector("video")) {
    card.innerHTML = `<video muted playsinline></video><div class="lv-card-logo"></div>
      <span class="lv-live"><i></i><em>CHANNEL</em></span><span class="lv-mute">Muted preview · click to watch</span><b></b>`;
    card.onclick = () => LV.sel && lvPlay(LV.sel.ch);
  }
  $(".lv-card-logo", card).innerHTML = ch.logo ? `<img src="${esc(ch.logo)}" alt="" onerror="this.remove()">` : `<span>${esc(ch.name)}</span>`;
  $(".lv-live em", card).textContent = p && p.s <= now && p.e > now ? "LIVE" : "CHANNEL";
  $("b", card).textContent = ch.name + (p ? " · " + p.t : "");
  clearTimeout(LV.previewT);
  if (LV.previewCh === ch.id) return;
  card.classList.remove("playing");
  LV.previewT = setTimeout(() => lvPreview(page, ch), 800);
}
function lvPreviewStop() {
  clearTimeout(LV.previewT);
  if (LV.preview) { try { LV.preview.pause(); LV.preview.unload(); LV.preview.detachMediaElement(); LV.preview.destroy(); } catch (e) {} }
  LV.preview = null; LV.previewCh = null;
}
function lvPreview(page, ch) {
  if (!page.isConnected || document.body.classList.contains("playing") || !window.mpegts || !mpegts.isSupported()) return;
  lvPreviewStop();
  const card = $(".lv-card", page), video = $("video", card);
  LV.previewCh = ch.id;
  const pl = mpegts.createPlayer({ type: "mpegts", isLive: true, url: `${feed()}/live/preview/${ch.id}.ts` },
    { enableWorker: false, liveBufferLatencyChasing: true, lazyLoad: false, autoCleanupSourceBuffer: true });
  LV.preview = pl;
  pl.attachMediaElement(video);
  pl.on(mpegts.Events.ERROR, () => { card.classList.remove("playing"); });
  video.onplaying = () => { if (LV.previewCh === ch.id) card.classList.add("playing"); };
  pl.load();
  Promise.resolve(pl.play()).catch(() => {});
  // leaving the guide (or starting to watch) ends it
  clearInterval(LV.previewWatch);
  LV.previewWatch = setInterval(() => {
    if (!page.isConnected || document.body.classList.contains("playing")) { lvPreviewStop(); clearInterval(LV.previewWatch); }
  }, 1000);
}

// ---------------------------------------------------------------- playing

async function lvPlay(ch) {
  if (!invoke) return toast("Playing only works inside the Ember app.");
  let url;
  if (TV) {
    // Ember TV's player takes one stream at a time
    try { url = (await getJson(`${feed()}/live/play/${ch.id}`, 10000)).url; } catch (e) { return toast("Couldn't get the channel: " + e.message); }
  } else {
    // the PC's player gets the group, from this channel on: Up and Down change channel
    url = `${feed()}/live/list.m3u?group=${encodeURIComponent(LV.group)}&ch=${ch.id}`;
  }
  lvStart(url, `${ch.num ? ch.num + "  " : ""}${ch.name}`, true);
}

async function lvCatchup(ch, p) {
  if (!invoke) return toast("Playing only works inside the Ember app.");
  let url;
  try { url = (await getJson(`${feed()}/live/play/${ch.id}?start=${p.s}&minutes=${Math.ceil((p.e - p.s) / 60) + 5}`, 10000)).url; }
  catch (e) { return toast("Couldn't get the recording: " + e.message); }
  lvStart(url, `${ch.name} · ${p.t}`, false);
}

async function lvStart(url, title, live) {
  // the preview's connection goes first (the provider may only allow one)
  if (LV.preview) { lvPreviewStop(); fetch(`${feed()}/live/preview/stop`).catch(() => {}); await new Promise(r => setTimeout(r, 900)); }
  const embed = store.get("playMode", "window") === "window";
  const opts = [`ember-feed=${feed()}`, `ember-device=${deviceName().replace(/,/g, " ")}`, `ember_osc-next=no`,
    `ember_osc-light=${store.get("light", "0") === "1" ? "yes" : "no"}`, `ember_osc-live=${live && !TV ? "yes" : "no"}`, `ember_osc-feed=${feed()}`].join(",");
  try {
    await invoke("play", { url, start: 0, embed, passthrough: store.get("passthrough", "0") === "1", opts, title: live && !TV ? "" : title });
    toast(live ? `${title}${TV ? "" : "  ·  Up / Down change channel, Esc comes back"}` : `${title}  ·  Esc comes back`, 5000);
    sky.pause(true);
    document.body.classList.add("playing");
    clearInterval(watching);
    watching = setInterval(async () => {
      if (await invoke("playing")) return;
      clearInterval(watching);
      document.body.classList.remove("playing");
      sky.pause(false);
      // back in the guide: the preview picks up again
      const page = document.querySelector(".live");
      if (page && LV.sel) lvCard(page, LV.sel.ch, LV.sel.p);
    }, 2000);
  } catch (e) { toast("Couldn't start the player: " + e); }
}

// ---------------------------------------------------------------- in Search

/** Channels and what's on, for the search page: "Channels" and "On TV". */
async function liveSearch(term) {
  let r;
  try { r = await getJson(`${feed()}/live/search?q=${encodeURIComponent(term)}`, 8000); } catch (e) { return null; }
  if (!(r.channels || []).length && !(r.progs || []).length) return null;
  const now = lvNow();
  const box = h(`<div class="lv-search"></div>`);
  if (r.channels.length) {
    const sec = h(`<section class="row"><h2>Live TV <em class="acc">channels</em> <small>${r.channels.length}</small></h2><div class="strip lv-schans"></div></section>`);
    r.channels.forEach(ch => {
      const c = h(`<button class="btn-chip chip lv-schan">${ch.num ? `<b>${ch.num}</b> ` : ""}${esc(ch.name)}</button>`);
      c.onclick = () => lvPlay(ch);
      $(".strip", sec).appendChild(c);
    });
    box.appendChild(sec);
  }
  if (r.progs.length) {
    const sec = h(`<section class="row"><h2>On <em class="acc">TV</em> <small>${r.progs.length}</small></h2><div class="lv-sprogs"></div></section>`);
    r.progs.slice(0, 24).forEach(p => {
      const when = p.now ? "on now" : new Date(p.s * 1000).toDateString() === new Date().toDateString() ? lvTime(p.s) : new Date(p.s * 1000).toLocaleDateString("en-GB", { weekday: "short" }) + " " + lvTime(p.s);
      const it = h(`<button class="lv-sprog${p.now ? " now" : ""}"><span class="lv-when">${when}</span><b>${esc(p.t)}</b><span class="muted">${p.num ? p.num + " " : ""}${esc(p.name)}</span></button>`);
      it.onclick = () => p.now ? lvPlay({ id: p.ch, num: p.num, name: p.name }) : toast(`${p.t} starts at ${lvTime(p.s)} on ${p.name}.`);
      $(".lv-sprogs", sec).appendChild(it);
    });
    box.appendChild(sec);
  }
  return box;
}

pages.live = showLive;
