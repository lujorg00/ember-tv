// Ember PC / Ember TV: Netflix, Prime Video, Disney+, iPlayer, ITVX, Channel 4 (and HBO Max, Apple TV, NOW, Paramount+)
// open as that service's own home page: its opening once a session, its menu, banner, tiles and how they move, with
// the rows in the order its own TV app shows them. The titles come from lucapi's /provider/<key>. The services' logos
// are loaded from TMDB / Wikidata when the page opens; none are kept in Ember. The menus are drawn to look like the
// real ones; Back (or ‹ Ember) returns to Ember.
"use strict";

const PROV_KEYS = [[/^netflix/i, "netflix"], [/^(amazon|prime video)/i, "prime"], [/^disney\s*(\+|plus)/i, "disney"],
  [/^(bbc )?iplayer/i, "iplayer"], [/^itvx?\b/i, "itvx"], [/^(channel 4|all 4|c4)\b/i, "channel4"], [/^(hbo max|max)\b/i, "hbomax"],
  [/^apple tv/i, "appletv"], [/^now( tv)?\b/i, "now"], [/^paramount/i, "paramount"]];
const providerKey = (title) => (PROV_KEYS.find(([re]) => re.test(String(title || "").trim())) || [])[1] || null;

const PROV_NAMES = { netflix: "Netflix", prime: "Prime Video", disney: "Disney+", iplayer: "BBC iPlayer", itvx: "ITVX",
  channel4: "Channel 4", hbomax: "HBO Max", appletv: "Apple TV", now: "NOW", paramount: "Paramount+" };

// how each one looks: menu (topRight, topLeft, topCentre, rail), banner (card, follow, full, text, inset),
// tiles (grow: the one you rest on opens into a big card; ring: a white outline; glow: a coloured glow)
const PROV_LOOK = {
  netflix: { nav: "topRight", items: ["Home", "Series", "Films", "My Netflix"], hero: "card", focus: "grow", tile: "port", play: "Play", info: "More Info" },
  prime: { nav: "topLeft", items: ["Home", "Movies", "TV shows", "Sports", "|prime", "Subscriptions"], hero: "follow", focus: "ring", tile: "land", play: "Watch now", info: "More details", rail: true },
  disney: { nav: "topCentre", items: ["For You", "@logo", "hulu"], hero: "full", focus: "grow", tile: "port", play: "DETAILS", info: "+", rail: true },
  iplayer: { nav: "rail", hero: "text", focus: "grow", tile: "land", play: "Play", info: "+ Watchlist", under: true },
  itvx: { nav: "rail", hero: "inset", focus: "glow", tile: "port", play: "Watch now", info: "+" },
  channel4: { nav: "topCentre", items: ["Home", "Search", "My4"], hero: "text", focus: "ring", tile: "land", play: "Watch", info: "+ My List", under: true },
  hbomax: { nav: "rail", hero: "full", focus: "ring", tile: "land", play: "Play", info: "+ My List" },
  appletv: { nav: "rail", hero: "full", focus: "ring", tile: "land", play: "Play", info: "+" },
  now: { nav: "rail", hero: "full", focus: "ring", tile: "land", play: "Watch now", info: "+" },
  paramount: { nav: "topLeft", items: ["Home", "Shows", "Movies", "Brands", "Watchlist"], hero: "full", focus: "ring", tile: "land", play: "Watch Now", info: "+" },
};
const RAIL_ICONS = {
  search: '<circle cx="10.5" cy="10.5" r="7"/><path d="M16 16l5 5"/>',
  home: '<path d="M4 11l8-6.5 8 6.5v8.5a1 1 0 0 1-1 1h-4.5v-5.5h-5v5.5H5a1 1 0 0 1-1-1z"/>',
  tv: '<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M8 20h8"/>',
  film: '<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M4 9h16M9 4v5M15 4v5"/>',
  grid: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
  mark: '<path d="M6 3h12v18l-6-4-6 4z"/>',
  folder: '<path d="M3 7h6l2 2h10v10H3z"/>',
  gear: '<circle cx="12" cy="12" r="3.2"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M5.6 18.4l2.1-2.1M16.3 7.7l2.1-2.1"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  star: '<path d="M12 3l2.6 5.6 6 .6-4.5 4 1.3 6-5.4-3.2-5.4 3.2 1.3-6-4.5-4 6-.6z"/>',
  tree: '<path d="M12 3l5 7h-3l4 6H6l4-6H7z"/><path d="M12 16v4"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  sport: '<circle cx="12" cy="12" r="9"/><path d="M12 7l4 3-1.5 4.5h-5L8 10z"/>',
};
const RAILS = {
  prime: ["search", "grid", "mark", "gear"],
  disney: ["search", "home", "grid", "film", "tv", "star", "gear"],
  iplayer: ["home", "tree", "tv", "folder", "search", "plus", "gear"],
  itvx: ["search", "home", "grid", "film", "x", "plus", "gear"],
  hbomax: ["search", "home", "tv", "film", "star", "sport", "mark"],
  appletv: ["search", "home", "star", "grid", "mark"],
  now: ["search", "home", "tv", "film", "sport", "mark"],
};
const provPlayed = new Set();       // each opening plays once a session
const provMemo = {};                // a page's titles, for half an hour
let provTimer = null;

function provIcon(name) { return `<svg viewBox="0 0 24 24" aria-hidden="true">${RAIL_ICONS[name] || ""}</svg>`; }

const provLine = (m) => {
  const bits = [m.type === "series" ? "Series" : "Film"];
  if ((m.genres || [])[0]) bits.push(m.genres[0]);
  const yr = (String(m.releaseInfo || m.year || "").match(/\d{4}/) || [""])[0];
  if (yr) bits.push(yr);
  if (m.type === "series" && m.seasons) bits.push(m.seasons === 1 ? "1 Season" : `${m.seasons} Seasons`);
  else if (m.runtime > 0) bits.push(m.runtime >= 60 ? `${Math.floor(m.runtime / 60)}h ${m.runtime % 60}m` : `${m.runtime}m`);
  return bits.join(" · ");
};
const provYear = (m) => +((String(m.releaseInfo || m.year || "").match(/\d{4}/) || [0])[0]);

async function showProvider(key, title, image) {
  const look = PROV_LOOK[key];
  const v = $("#view");
  clearInterval(provTimer);
  document.body.classList.add("in-prov");
  v.innerHTML = "";
  const page = h(`<div class="prov prov-${key} f-${look.focus} t-${look.tile}${look.under ? " under" : ""}" data-hero="${look.hero}"></div>`);
  v.appendChild(page);
  const wordmark = image || "";
  // the opening, full screen, once a session
  if (!provPlayed.has(key)) { provPlayed.add(key); provIntro(key, key === "netflix" ? null : wordmark); }

  const nav = provNav(key, look, wordmark);
  const hero = h(`<section class="pv-hero"></section>`);
  const rows = h(`<div class="pv-rows"><div class="pv-wait"><i></i></div></div>`);
  page.append(hero, rows, nav);

  let data = provMemo[key] && Date.now() - provMemo[key].at < 1800e3 ? provMemo[key].data : null;
  if (!data) {
    try { data = await getJson(`${feed()}/provider/${key}`, 150000); provMemo[key] = { at: Date.now(), data }; }
    catch (e) { rows.innerHTML = `<div class="empty">Couldn't load ${esc(PROV_NAMES[key])} just now (${esc(e.message)}). Back, then try again.</div>`; return; }
  }
  if (!page.isConnected) return;
  if (data.logo) page.querySelectorAll(".pv-svclogo").forEach(im => { if (!im.getAttribute("src")) im.src = data.logo; });
  if (key === "netflix") document.querySelectorAll(".pv-n, .pi-n").forEach(im => im.src = data.logo || "");
  const heroes = (data.hero || []).filter(m => m.backdropHD || m.background || backdrop(m));
  let idx = 0;
  const showHero = (m) => provHero(hero, key, look, m, heroes.length, idx);
  if (heroes.length) showHero(heroes[0]);
  // the banner moves on by itself (not Netflix's billboard, or Prime's, which follows the tile you're on)
  if (["full", "text", "inset"].includes(look.hero) && heroes.length > 1) {
    provTimer = setInterval(() => {
      if (!page.isConnected) return clearInterval(provTimer);
      if (document.body.classList.contains("playing") || page.classList.contains("in-rows")) return;   // nothing moves behind the player
      idx = (idx + 1) % heroes.length;
      const im = new Image(); im.onload = im.onerror = () => showHero(heroes[idx]); im.src = heroes[idx].backdropHD || heroes[idx].background || backdrop(heroes[idx]);
    }, 9000);
  }
  rows.innerHTML = "";
  (data.rows || []).forEach((r, i) => { if ((r.metas || []).length) rows.appendChild(provRow(key, look, r, i, hero)); });
  if (!rows.children.length) rows.innerHTML = `<div class="empty">Nothing from ${esc(PROV_NAMES[key])} yet.</div>`;
  const full = h(`<button class="btn pv-full">All ${esc(title || PROV_NAMES[key])} titles</button>`);
  full.onclick = () => go("tile", ...navStack[navStack.length - 1][1].slice(0, 5), "", true);
  rows.appendChild(full);
  // Prime: the rows you've scrolled past go behind the banner; every look: the banner fades when you're in the rows
  v.addEventListener("scroll", () => page.classList.toggle("in-rows", v.scrollTop > 160), { passive: true });
}

function provNav(key, look, wordmark) {
  const emb = `<button class="back pv-ember"><span class="flame"></span>Back to Ember</button>`;
  const logo = (cls = "") => `<img class="pv-svclogo ${cls}" ${wordmark ? `src="${esc(wordmark)}"` : ""} alt="">`;
  let inner = "";
  if (look.nav === "topRight") {
    inner = `<div class="pv-top right"><span class="pv-prof"></span><span class="pv-caret">⌄</span>${emb}<i class="grow"></i>
      <span class="pv-ico">${provIcon("search")}</span>${look.items.map((s, i) => `<span class="pv-pill${i === 0 ? " on" : ""}">${esc(s)}</span>`).join("")}</div>`;
  } else if (look.nav === "topLeft") {
    inner = `<div class="pv-top left">${look.items.map((s, i) => s === "|prime" ? `<span class="pv-sep"></span>${logo("sm")}`
      : s === "Subscriptions" ? `<span class="pv-sub">${provIcon("grid")}Subscriptions</span>` : `<span class="pv-pill${i === 0 ? " on" : ""}">${esc(s)}</span>`).join("")}<i class="grow"></i>${emb}</div>`;
  } else if (look.nav === "topCentre") {
    inner = key === "disney"
      ? `<div class="pv-top centre"><span class="pv-pill on soft">For You</span>${logo("sm")}<span class="pv-hulu">hulu</span></div><div class="pv-corner">${emb}</div>`
      : `<div class="pv-top centre"><div class="pv-capsule">${look.items.map((s, i) => `<span class="pv-pill${i === 0 ? " on" : ""}">${esc(s)}</span>`).join("")}</div></div><div class="pv-corner">${emb}</div>`;
  } else {
    inner = `<div class="pv-corner">${emb}</div>`;
  }
  const railKeys = RAILS[key];
  const rail = railKeys ? `<div class="pv-rail">${key === "iplayer" ? `<span class="pv-av blue">E</span>` : key === "disney" ? `<span class="pv-av">●</span>` : key === "prime" ? "" : logo("rl")}
    ${railKeys.map(n => `<span class="pv-ri${(n === "home" || (key === "appletv" && n === "star")) ? " on" : ""}">${provIcon(n)}</span>`).join("")}</div>` : "";
  const nav = h(`<div class="pv-nav">${rail}${inner}</div>`);
  nav.querySelectorAll(".pv-ember").forEach(b => b.onclick = back);
  return nav;
}

function provHero(hero, key, look, m, count, idx) {
  const bg = m.backdropHD || m.background || backdrop(m);
  const logo = m.logo ? `<img class="pv-tart" src="${esc(m.logo)}" alt="${esc(m.name)}">` : `<div class="pv-tname">${esc(m.name)}</div>`;
  const yr = provYear(m), now = new Date().getFullYear();
  const dots = count > 1 && look.hero !== "card" && look.hero !== "follow"
    ? `<div class="pv-dots">${Array.from({ length: Math.min(count, 8) }, (_, i) => `<i class="${i === idx ? "on" : ""}"></i>`).join("")}</div>` : "";
  let words = "";
  if (look.hero === "text") {
    words = `<h1 class="pv-big">${esc(m.name)}</h1>${key === "channel4" ? `<div class="pv-new">${yr >= now - 1 ? `New for ${yr}` : esc((m.genres || [])[0] || "")}</div>`
      : `<div class="pv-cat">${esc((m.genres || [])[0] || (m.type === "series" ? "Series" : "Film"))}</div>`}`;
  } else {
    words = `${key === "disney" && yr >= now - 1 ? `<span class="pv-flag">${m.type === "series" ? "New Series" : "New Movie"}</span>` : ""}
      ${key === "itvx" ? "" : ""}${logo}
      ${key === "netflix" ? `<div class="pv-meta">${esc(provLine(m))}${m.age ? ` · <b class="age">${esc(m.age)}</b>` : ""}</div>` : ""}
      ${key === "prime" && m.imdbRating && +m.imdbRating >= 7 ? `<div class="pv-green">Rated ${esc(m.imdbRating)}/10</div>` : ""}
      ${m.tagline && key !== "netflix" && key !== "prime" ? `<div class="pv-tag">${esc(m.tagline)}</div>` : ""}
      ${key !== "netflix" ? `<div class="pv-meta">${esc(key === "itvx" ? provLine(m).toUpperCase() : provLine(m))}${key === "prime" ? `${m.age ? " · " + esc(m.age) : ""} · UHD` : ""}</div>` : ""}`;
  }
  const btns = key === "disney"
    ? `<button class="btn pv-b light">DETAILS</button><button class="btn pv-b round">+</button>`
    : `<button class="btn pv-b primary">▶&nbsp; ${esc(look.play)}</button>${look.info === "+" ? `<button class="btn pv-b round">+</button>` : `<button class="btn pv-b second">${esc(look.info)}</button>`}`;
  const el = h(`<div class="pv-h ${look.hero}">
    <div class="pv-bg" style="background-image:url('${esc(bg)}')"></div><div class="pv-shade"></div>
    ${key === "netflix" ? `<img class="pv-n" alt=""><span class="pv-chip">▣ Recently added</span>` : ""}
    <div class="pv-words">${words}
      <p class="pv-syn">${esc(m.description || "")}</p>
      ${key === "prime" ? `<div class="pv-incl"><i></i>Included with Prime</div>` : ""}
      <div class="pv-btns">${btns}</div></div>${dots}</div>`);
  const [b1, b2] = el.querySelectorAll(".pv-b");
  if (key === "disney") b1.onclick = () => go("title", m.type, m.id, m);
  else b1.onclick = () => provPlay(m);
  if (b2) b2.onclick = (look.info === "+" || /watchlist|my list/i.test(look.info)) ? () => provWatchlist(m, b2) : () => go("title", m.type, m.id, m);
  const old = hero.firstElementChild;
  hero.appendChild(el);
  requestAnimationFrame(() => requestAnimationFrame(() => el.classList.add("on")));
  if (old) setTimeout(() => old.remove(), 700);
}

async function provWatchlist(m, btn) {
  const on = !watchlistIds.has(m.id);
  try {
    const r = await fetch(`${feed()}/watchlist`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ imdb: m.id, type: m.type === "series" ? "series" : "movie", add: on }) });
    if (!r.ok) throw new Error("lucapi said " + r.status);
    on ? watchlistIds.add(m.id) : watchlistIds.delete(m.id);
    btn.textContent = on ? "✓" : "+";
    toast(on ? `${m.name} is on your watchlist` : `${m.name} is off your watchlist`);
  } catch (e) { toast("Couldn't change your watchlist: " + e.message); }
}

function provPlay(m) {
  const p = progress[m.id];
  if (m.type === "series") playBest(m, m.season || (p && p.season) || 1, m.episode || (p && p.episode) || 1, (p && p.episodeTitle) || "", (p && p.position) || 0);
  else playBest(m, 0, 0, "", (p && p.position) || 0);
}

function provRow(key, look, r, i, hero) {
  const top = r.kind === "top", cw = r.kind === "cw";
  const thumbs = r.title.startsWith("We think") ? `<span class="pv-thumb">👍</span>` : "";
  const sec = h(`<section class="pv-row${top ? " top" : ""}${cw ? " pv-cw" : ""}" data-i="${i}">
    <h2>${thumbs}${esc(r.title)}${r.subtitle ? ` <span>${esc(r.subtitle)}</span>` : ""}</h2><div class="strip pv-strip"></div></section>`);
  const strip = $(".strip", sec);
  const yrNow = new Date().getFullYear();
  r.metas.forEach((m, n) => {
    const rank = top ? n + 1 : 0;
    const recent = provYear(m) >= yrNow - 1;
    let tag = "";
    if (look.focus === "ring" && key !== "channel4") tag = top ? ["MOST LIKED", "TRENDING", "NEW EPISODE", "TOP 10"][n % 4] : r.kind === "new" ? (m.type === "series" ? "NEW EPISODE" : "NEW MOVIE") : r.kind === "orig" ? "ORIGINAL" : "";
    if (look.focus === "glow" && r.kind === "new" && recent) tag = "RECENTLY ADDED";
    const growTag = look.focus === "grow" ? (r.kind === "new" || recent ? "Recently added" : rank ? `No. ${rank} in ${m.type === "series" ? "Series" : "Films"}` : "") : "";
    const pr = m.progress || (progress[m.id] && progress[m.id].progress) || 0;
    const t = h(`<div class="ptile${rank ? " ranked" : ""}" tabindex="-1" data-wid="${esc(m.id)}">
      ${rank ? `<b class="pt-num">${rank}</b>` : ""}
      <div class="pt-card">
        <div class="pt-pic">
          <div class="pt-land" style="background-image:url('${esc(m.background || backdrop(m))}')"></div>
          <div class="pt-port" style="background-image:url('${esc(poster(m))}')"></div>
          ${m.logo ? `<img class="pt-logo" src="${esc(m.logo)}" alt="">` : ""}
          ${tag ? `<span class="pt-tag">${esc(tag)}</span>` : ""}${growTag ? `<span class="pt-gtag">${esc(growTag)}</span>` : ""}
          ${pr > 0 ? `<div class="pt-bar"><i style="width:${Math.min(100, pr)}%"></i></div>` : ""}
        </div>
        ${look.under ? `<div class="pt-under">${key === "iplayer" && (m.genres || [])[0] ? `<small>${esc(m.genres[0])}</small>` : ""}<span>${esc(m.name)}</span></div>` : ""}
        <div class="pt-info"><b>${esc(provLine(m))}${m.age ? " · " + esc(m.age) : ""}</b><p>${esc(m.description || "")}</p></div>
        ${look.focus === "glow" ? `<div class="pt-glowline">${esc([m.type === "series" ? "SERIES" : "FILM", ...(m.genres || []).slice(0, 2).map(g => g.toUpperCase())].join(" · "))}</div>` : ""}
      </div></div>`);
    t.onclick = () => go("title", m.type, m.id, m);
    const onFocus = () => {
      if (look.hero === "follow") { clearTimeout(provRow.t); provRow.t = setTimeout(() => provHero(hero, key, look, m, 0, 0), 160); }
    };
    t.addEventListener("mouseenter", onFocus);
    t.addEventListener("focus", onFocus);
    strip.appendChild(t);
  });
  strip.addEventListener("wheel", e => { if (Math.abs(e.deltaY) > Math.abs(e.deltaX) && e.shiftKey) { strip.scrollLeft += e.deltaY; e.preventDefault(); } }, { passive: false });
  if (typeof arrowize === "function") arrowize(strip);
  return sec;
}

/** On the TV: the row you move to settles where that app puts it, and the tile stays clear of the menu. */
window.emberProvScroll = (el, quick) => {
  const page = el.closest(".prov");
  if (!page) return false;
  const view = $("#view");
  const behavior = quick ? "instant" : "smooth";
  const row = el.closest(".pv-row");
  if (!row) { view.scrollTo({ top: 0, behavior }); page.classList.remove("in-rows"); return true; }
  const hero = page.dataset.hero;
  const want = hero === "follow" ? window.innerHeight * 0.58 : page.classList.contains("f-grow") ? 96 : window.innerHeight * 0.3;
  view.scrollBy({ top: row.getBoundingClientRect().top - want, behavior });
  page.querySelectorAll(".pv-row").forEach(r => r.classList.toggle("past", hero === "follow" && +r.dataset.i < +row.dataset.i));
  const strip = el.closest(".strip");
  if (strip) {
    const lead = page.querySelector(".pv-rail") ? 150 : 60;
    strip.scrollBy({ left: el.getBoundingClientRect().left - strip.getBoundingClientRect().left - lead + (el.classList.contains("ranked") ? 0 : 0), behavior });
  }
  return true;
};

// ---------------------------------------------------------------- the openings

/** Each service's opening, full screen. Their logos come from TMDB / Wikidata; the light, chevrons, arcs and glows are
 *  drawn by Ember. No sound is copied. */
function provIntro(key, logo) {
  const L = (cls) => `<img class="pi-logo ${cls || ""}" ${logo ? `src="${esc(logo)}"` : ""} alt="">`;
  const scenes = {
    netflix: `<div class="pi-streaks">${Array.from({ length: 40 }, (_, i) => `<i style="--c:${["#E50914", "#B20710", "#FF6B6B", "#6FD3FF", "#FFD23F", "#E50914"][i % 6]};--w:${[6, 3, 8, 2, 4][i % 5]}px"></i>`).join("")}</div><img class="pi-logo pi-n" alt="">`,
    prime: `${L()}<svg class="pi-smile" viewBox="0 0 300 60"><path d="M4 8 Q150 80 296 14"/></svg>`,
    disney: `<div class="pi-glow"></div><svg class="pi-arc" viewBox="0 0 620 620"><path d="M40 330 A280 280 0 0 1 580 330"/></svg>${L()}`,
    iplayer: `${L()}<div class="pi-spin"></div>`,
    itvx: `${[0, 1, 2].map(i => `<i class="pi-chev l" style="--i:${i}"></i><i class="pi-chev r" style="--i:${i}"></i>`).join("")}${L()}`,
    channel4: `<div class="pi-halo"></div>${L()}<div class="pi-page"><div class="pi-spin"></div></div>`,
  };
  const el = h(`<div class="pintro pi-${key}">${scenes[key] || L()}</div>`);
  if (key === "netflix" && provMemo.netflix) $(".pi-n", el).src = provMemo.netflix.data.logo || "";   // Netflix opens on its N (TMDB's app icon)
  document.body.appendChild(el);
  const len = { netflix: 2600, prime: 1800, disney: 2000, iplayer: 1900, itvx: 1700, channel4: 1700 }[key] || 1400;
  const done = () => { el.classList.add("out"); setTimeout(() => el.remove(), 400); };
  const t = setTimeout(done, len);
  el.onclick = () => { clearTimeout(t); done(); };
}
