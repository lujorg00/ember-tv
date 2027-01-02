#!/usr/bin/env python3
"""
ember-feed: the small service on lucapi that feeds Ember on the TV.

  GET /screensaver  -> calendar events, Pi service status, Pi health, photo list
  GET /status       -> cards for the projects strip on Ember's Apps page
  GET /photo/<name> -> a photo from your photos folder
  GET /cats         -> just the cats, in or out (polled often, for the pop-ups); "cam" while the Ring camera pop-up is on
  GET /cam/wait?after=<id> -> answers as soon as a new camera pop-up starts (or after ~12 s): the TVs keep one open
  POST /together/start, POST/GET /together/<code>, GET /together/wait -> watch together (see below)
  GET /cam/test     -> pops the cat flap camera up on Ember TV and Apple TV now, as if a cat were at the flap
  GET /cam/view.jpg -> (Tapo, at home only) a still with a grid and the motion box, to place the box by
  GET /cam/motion   -> (Tapo) how much is moving in the box right now, and whether the recorder is running
  GET /night        -> the next shift within 36 hours (the dimmer starts earlier before early shifts)
  GET /weather      -> current weather and today's sunrise/sunset (Open-Meteo)
  GET /progress     -> where you are in each title, newest first (the progress store, merged with Trakt)
  GET /progress/<imdb> -> every saved position for one title (episode lists)
  POST /progress/report -> a player reports where you are (Ember TV, Ember PC); passed on to Trakt
  GET /watchlist, POST /watchlist {imdb, type, add} -> your Trakt watchlist (what your Watchlist rows show)
  GET /cinemas -> films in UK cinemas now (for the "In cinemas" label)
  POST /release {ids} -> which of those are only in cinemas, or not out yet (labels on posters)
  GET/POST /settings/shared -> settings Ember PC shares with Ember TV (the AIOStreams link)
  GET /watched -> {imdb: "done" | "partial"} for the badges on posters
  GET /similar/<movie|series>/<imdb> -> "You may also like" (TMDB recommendations)
  GET /trailer/<movie|series>/<imdb> -> {"yt": YouTube id} of its trailer (TMDB), for "Watch trailer"
  GET /yt/feed/<home|subs|later|history>, /yt/search?q=, /yt/channel/<id>, /yt/play/<id>, /yt/prep/<id>, /yt/status,
      POST /yt/progress -> YouTube inside Ember (see the YouTube section)
  GET /trailer/<movie|series>/<imdb>/play -> {"url": a stream of that trailer Ember's own player can play} (needs yt-dlp)
  POST /progress/watched -> mark a film or episodes (a season, a whole show) watched or unwatched; also on Trakt
  GET /next/<imdb>  -> the next episode of a show (Trakt)
  GET /alerts       -> calendar and reminder pop-ups (12h, 1h, 30 min before; early shifts 9h before)
  GET /pick/<type>/<id>?aio=&quality=4k&runtime=  -> streams best first, the top few tested for speed
  POST /pick/failed -> a player says a stream errored or stalled (it's pushed down next time)
  GET /upcoming     -> new and upcoming episodes of your shows (Trakt calendar)
  GET /wrapped?year= -> your year in watching (what you watched in Ember)
  POST /match/new, GET /m/<code> (phones), GET /match/<code>, /match/<code>/qr.png -> "What shall we watch?"
  GET /picks/<code>/manifest.json -> "Ember picks", the picker as a Stremio addon for Omni and friends
  GET /browse/tiles -> your lists sorted into boxes (tiles), Home rows and the hero list
  GET /browse/cat/<tile>?type=&skip= -> a tile's titles; /browse/<kind>/<id> -> the old TMDB tiles
  GET /oscars[?refresh=1] -> the Oscar Nominations row: what it found (and any trouble)
  GET /foryou[?refresh=1] -> the Because You Loved rows and this week's Picked For You (and any trouble)
  GET /live/list.m3u?group=&ch= -> the group's channels as a playlist for the PC's player (Up/Down change channel)
  GET /provider/<netflix|prime|disney|iplayer|itvx|channel4|hbomax|appletv|now|paramount> -> that service's home page, in its own app's row order
  GET /health       -> "ok"

Config lives in config.json next to this file (see config.example.json).
Needs: python3 -m pip install icalendar recurring-ical-events
"""
import hashlib
import io
import json
import os
import random
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("EMBER_FEED_CONFIG", HERE / "config.json"))
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}


def load_config():
    with open(CONFIG_PATH) as f:
        cfg = json.load(f)
    cfg.setdefault("port", 8090)
    cfg.setdefault("timezone", "Europe/London")
    cfg.setdefault("calendars", [])
    cfg.setdefault("days_ahead", 7)
    cfg.setdefault("max_events", 10)
    cfg.setdefault("services", {})
    cfg["services"].setdefault("auto", True)
    cfg["services"].setdefault("hide", [])
    cfg["services"].setdefault("names", {})
    cfg["services"].setdefault("http", [])
    cfg.setdefault("photos", {})
    cfg["photos"].setdefault("folder", "")
    cfg["photos"].setdefault("bing", True)
    cfg["photos"].setdefault("seconds_per_photo", 30)
    cfg.setdefault("extra_cards_urls", [])
    cfg.setdefault("cats", {})
    cfg["cats"].setdefault("url", "")
    cfg.setdefault("ticker_others", 3)
    cfg.setdefault("addon_upstream", "http://127.0.0.1:7010")
    return cfg


CFG = load_config()
TZ = ZoneInfo(CFG["timezone"])

# ------------------------------------------------------------------ small cache helper

_cache = {}
_cache_lock = threading.Lock()


def cached(key, ttl, fn):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    try:
        value = fn()
    except Exception as e:  # keep serving the last good value if a source blips
        print(f"[ember-feed] {key} failed: {e}", flush=True)
        if hit:
            return hit[1]
        raise
    with _cache_lock:
        _cache[key] = (now, value)
    return value


def http_get(url, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": "ember-feed/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

# ------------------------------------------------------------------ calendar


def _fetch_events():
    import icalendar
    import recurring_ical_events

    now = datetime.now(TZ)
    start = now - timedelta(hours=2)          # keep something that started a moment ago
    end = now + timedelta(days=CFG["days_ahead"])
    out = []
    for cal in CFG["calendars"]:
        url = cal["url"].replace("webcal://", "https://")
        try:
            ics = icalendar.Calendar.from_ical(http_get(url, timeout=15))
        except Exception as e:
            print(f"[ember-feed] calendar {cal.get('name')} failed: {e}", flush=True)
            continue
        for ev in recurring_ical_events.of(ics).between(start, end):
            dtstart = ev.get("DTSTART").dt
            dtend = ev.get("DTEND").dt if ev.get("DTEND") else None
            all_day = not isinstance(dtstart, datetime)
            if all_day:
                s = datetime.combine(dtstart, datetime.min.time(), TZ)
                e = datetime.combine(dtend, datetime.min.time(), TZ) if dtend else s + timedelta(days=1)
            else:
                s = dtstart.astimezone(TZ) if dtstart.tzinfo else dtstart.replace(tzinfo=TZ)
                e = (dtend.astimezone(TZ) if dtend.tzinfo else dtend.replace(tzinfo=TZ)) if isinstance(dtend, datetime) else s + timedelta(hours=1)
            if e <= now:
                continue  # already over
            alarms = []
            for al in ev.walk("VALARM"):
                trig = al.get("TRIGGER")
                d = getattr(trig, "dt", None)
                if isinstance(d, timedelta):
                    alarms.append(int(-d.total_seconds() // 60))  # minutes before the start
            out.append({
                "start": s.isoformat(),
                "end": e.isoformat(),
                "allDay": all_day,
                "title": str(ev.get("SUMMARY", "")).strip() or "(no title)",
                "location": str(ev.get("LOCATION", "")).strip(),
                "calendar": cal.get("name", ""),
                "colour": cal.get("colour", "#F0A04B"),
                "shift": bool(cal.get("shifts", False)),
                "alarms": alarms,
            })
    out.sort(key=lambda x: (x["start"], not x["allDay"]))
    return out


def events():
    evs = cached("events", 300, _fetch_events)
    now = datetime.now(TZ)
    today = now.date()
    shaped = []
    for ev in evs:
        s = datetime.fromisoformat(ev["start"])
        e = datetime.fromisoformat(ev["end"])
        if e <= now:
            continue
        d = s.date() if s > now else today
        if d == today:
            day = "Today"
        elif d == today + timedelta(days=1):
            day = "Tomorrow"
        else:
            day = d.strftime("%a %-d %b")
        if ev["allDay"]:
            when = "All day"
        elif s <= now:
            when = "Now"
        else:
            when = s.strftime("%H:%M")
        shaped.append(dict(ev, day=day, time=when,
                           endTime="" if ev["allDay"] else e.strftime("%H:%M")))
        if len(shaped) >= CFG["max_events"]:
            break
    return shaped

# ------------------------------------------------------------------ services


def _run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return ""


def _systemd_services():
    """Your own services: regular unit files in /etc/systemd/system that are enabled."""
    found = []
    base = Path("/etc/systemd/system")
    if not base.is_dir():
        return found
    for f in sorted(base.glob("*.service")):
        if f.is_symlink() or "@" in f.name:
            continue
        unit = f.stem
        if unit in CFG["services"]["hide"]:
            continue
        try:
            if "type=oneshot" in f.read_text().lower().replace(" ", ""):
                continue  # backup jobs etc. finish and stop; they aren't "down"
        except OSError:
            pass
        if (base / f"{unit}.timer").exists() or Path(f"/lib/systemd/system/{unit}.timer").exists():
            continue  # run by a timer (updaters and the like), so not meant to stay running
        if _run(["systemctl", "is-enabled", unit]) not in ("enabled", "static"):
            continue
        state = _run(["systemctl", "is-active", unit])
        found.append({"name": CFG["services"]["names"].get(unit, unit), "id": unit,
                      "kind": "service", "up": state == "active", "state": state or "unknown"})
    return found


def _docker_containers():
    if not shutil.which("docker"):
        return []
    out = _run(["docker", "ps", "-a", "--format", "{{.Names}}\t{{.State}}"])
    found = []
    for line in out.splitlines():
        if "\t" not in line:
            continue
        name, state = line.split("\t", 1)
        if name in CFG["services"]["hide"]:
            continue
        found.append({"name": CFG["services"]["names"].get(name, name), "id": name,
                      "kind": "docker", "up": state == "running", "state": state})
    return found


def _http_checks():
    found = []
    for chk in CFG["services"]["http"]:
        up = False
        try:
            req = urllib.request.Request(chk["url"], method="GET", headers={"User-Agent": "ember-feed/1.0"})
            with urllib.request.urlopen(req, timeout=5) as r:
                up = 200 <= r.status < 400
        except Exception:
            up = False
        found.append({"name": chk["name"], "id": chk["url"], "kind": "http",
                      "up": up, "state": "up" if up else "down"})
    return found


def _services():
    svcs = []
    if CFG["services"]["auto"]:
        svcs += _systemd_services() + _docker_containers()
    svcs += _http_checks()
    return svcs


def services():
    return cached("services", 30, _services)


def pi_health():
    def _h():
        h = {}
        try:
            h["tempC"] = round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000)
        except Exception:
            pass
        try:
            du = shutil.disk_usage("/")
            h["diskPct"] = round(du.used / du.total * 100)
        except Exception:
            pass
        try:
            secs = float(Path("/proc/uptime").read_text().split()[0])
            d, rem = divmod(int(secs), 86400)
            h["uptime"] = f"{d}d {rem // 3600}h" if d else f"{rem // 3600}h {rem % 3600 // 60}m"
        except Exception:
            pass
        try:
            h["load"] = round(os.getloadavg()[0], 2)
        except Exception:
            pass
        return h
    return cached("health", 30, _h)

# ------------------------------------------------------------------ photos


def _folder_photos():
    folder = CFG["photos"]["folder"]
    if not folder or not os.path.isdir(folder):
        return []
    return sorted(p.name for p in Path(folder).iterdir()
                  if p.is_file() and p.suffix.lower() in PHOTO_EXT and not p.name.startswith("."))


def _bing_photos():
    raw = http_get("https://www.bing.com/HPImageArchive.aspx?format=js&idx=0&n=8&mkt=en-GB")
    data = json.loads(raw)
    return [{"url": "https://www.bing.com" + img["url"], "credit": img.get("copyright", "")}
            for img in data.get("images", []) if img.get("url")]


def photos(base_url):
    out = [{"url": f"{base_url}/photo/{urllib.parse.quote(n)}", "credit": ""}
           for n in cached("folder", 60, _folder_photos)]
    if CFG["photos"]["bing"] and (not out or CFG["photos"].get("mix_bing", False)):
        try:
            out += cached("bing", 6 * 3600, _bing_photos)
        except Exception:
            pass
    random.shuffle(out)
    return out

# ------------------------------------------------------------------ status cards (Apps page strip)


def _ago(value):
    """'40m', '3h', '2d' from an ISO time or epoch seconds; '' if unknown."""
    if value in (None, ""):
        return ""
    try:
        if isinstance(value, (int, float)) or str(value).replace(".", "", 1).isdigit():
            t = datetime.fromtimestamp(float(value), TZ)
        else:
            t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=TZ)
        mins = max(0, int((datetime.now(TZ) - t).total_seconds() // 60))
    except Exception:
        return ""
    if mins < 60:
        return f"{mins}m"
    if mins < 48 * 60:
        return f"{mins // 60}h"
    return f"{mins // 1440}d"


def _cats():
    """Reads the cat tracker and normalises it to [{name, home, detail}].
    Accepts a list, or a dict keyed by cat name, with fields like home/present/state/location/since."""
    url = CFG["cats"].get("url", "")
    path = CFG["cats"].get("file", "")
    if path and os.path.exists(path):
        raw = json.loads(Path(path).read_text())
    elif url:
        raw = json.loads(http_get(url, timeout=5))
    else:
        return []
    if isinstance(raw, dict) and "cats" in raw:
        raw = raw["cats"]
    elif isinstance(raw, dict) and "pets" in raw:  # the wall dashboard's /api/cats (Sure Petcare flap)
        raw = raw["pets"]
    items = [dict(v, name=v.get("name", k)) for k, v in raw.items()] if isinstance(raw, dict) else list(raw)
    out = []
    outdoor = [r.lower() for r in CFG["cats"].get("outdoor_rooms", ["fence"])]
    for c in items:
        if "zone" in c:  # catwatch's own format
            zone = str(c.get("zone") or "")
            room = str(c.get("room") or "").lower()
            home = bool(zone) and "unreachable" not in zone and room not in outdoor
            since = _ago(c.get("since"))
            out.append({"name": str(c.get("name", "?")), "home": home, "room": room,
                        "detail": ("In" if home else "Out") + (f" \u00b7 {since}" if since else "")})
            continue
        state = str(c.get("state", c.get("status", ""))).lower()
        home = c.get("home", c.get("present", c.get("inside")))
        if home is None and "inside" not in c:
            home = state in ("home", "in", "inside", "present")
        since = _ago(c.get("since", c.get("last_seen", c.get("changed"))))
        if home is None and "inside" in c:
            out.append({"name": str(c.get("name", "?")), "home": False, "detail": "Unknown"})
            continue
        detail = ("In" if home else "Out") + (f" · {since}" if since else "")
        out.append({"name": str(c.get("name", "?")), "home": bool(home), "detail": detail})
    return out


def _when(e):
    return f"{e['day']} {e['time']}" if e["time"] not in ("All day",) else f"{e['day']} (all day)"


def status_cards():
    """Everything the Apps page shows: calendar ticker, lucapi status, cats (+ legacy cards)."""
    evs = events()
    ticker = []
    shifts = [e for e in evs if e.get("shift")]
    if shifts:
        ticker.append({"prefix": "Next shift:", "text": f"{shifts[0]['title']} \u00b7 {_when(shifts[0])}"})
    for e in [e for e in evs if not e.get("shift")][:CFG["ticker_others"]]:
        ticker.append({"prefix": "", "text": f"{e['title']} \u00b7 {_when(e)}"})

    svcs = services()
    down = [s["name"] for s in svcs if not s["up"]]
    h = pi_health()
    if not svcs:
        text = "lucapi \u00b7 no services found"
    elif down:
        text = f"lucapi \u00b7 {len(down)} down: " + ", ".join(down[:2]) + ("\u2026" if len(down) > 2 else "")
    else:
        text = f"lucapi \u00b7 all {len(svcs)} up" + (f" \u00b7 {h['tempC']}\u00b0C" if "tempC" in h else "")

    try:
        cats = cached("cats", 30, _cats)
    except Exception:
        cats = []

    cards = [{"label": "lucapi", "value": text, "sub": "", "alert": bool(down)}]
    for url in CFG["extra_cards_urls"]:
        try:
            extra = cached("extra:" + url, 60, lambda u=url: json.loads(http_get(u, timeout=5)))
            cards += extra.get("cards", [])
        except Exception:
            pass
    return {"ticker": ticker, "lucapi": {"ok": not down, "text": text}, "cats": cats, "cards": cards[:5],
            "weather": weather()}


# ------------------------------------------------------------------ the Ring camera by the cat flap
# When a cat reaches the flap (the tracker puts it in the "cat_flap" room, or it goes in or out), Ember TV and Apple TV
# pop up the Ring's live view for a while. lucapi's ring-mqtt (logged into Ring) turns the live view into a local stream
# and go2rtc serves it as HLS, which both players can play. config.json: "ring": {"hls": "http://.../stream.m3u8?src=catflap",
# "flap_rooms": ["cat_flap"], "secs": 45, "cooldown": 90}. Set up by lucapi/ring-setup.sh.
# To cut the wait for Ring's live view (5-10 s to start), lucapi starts watching the camera itself as soon as a cat is
# seen outside ("warm_rooms", the fence), so it's already running when the cat reaches the flap; the TVs then join in.
_cam = {"at": 0.0, "until": 0.0, "names": [], "why": ""}   # until: when it goes (pushed on while there's movement)
_cam_lock = threading.Lock()
_cam_cv = threading.Condition(_cam_lock)
_warm = {"until": 0.0, "since": 0.0, "running": False}


def _ring():
    return CFG.get("ring") or {}


def _tapo():
    return CFG.get("tapo") or {}


def _camcfg():
    """The camera in use: the Tapo when it's set up (lucapi/tapo-setup.sh), else the Ring."""
    return _tapo() if _tapo().get("main") else _ring()


def cam_fire(names, why):
    with _cam_lock:
        now = time.time()
        secs = float(_camcfg().get("secs", 45))
        if now < _cam["until"]:  # already up: add the other cat to it
            for n in names:
                if n not in _cam["names"]:
                    _cam["names"].append(n)
            return
        if now < _cam["until"] + float(_camcfg().get("cooldown", 90)) and why != "test":
            return
        _cam.update(at=now, until=now + secs, names=list(names), why=why)
        _cam_cv.notify_all()
    print(f"[ember-feed] camera pop-up: {', '.join(names)} ({why})", flush=True)


def cam_extend():
    """Something's still moving at the flap: keep the pop-up up until it's been still for "hold" seconds
    (up to "max" seconds in all)."""
    t = _tapo()
    with _cam_lock:
        now = time.time()
        if now < _cam["until"]:
            _cam["until"] = min(max(_cam["until"], now + float(t.get("hold", 6))), _cam["at"] + float(t.get("max", 90)))


def cam_now():
    """What the apps get while the pop-up should be showing (else None)."""
    r = _camcfg()
    if not r.get("hls") and not r.get("main"):
        return None
    with _cam_lock:
        if time.time() > _cam["until"]:
            return None
        names, why, at, until = list(_cam["names"]), _cam["why"], _cam["at"], _cam["until"]
    who = " & ".join(names) if names else "Cat flap"
    if not names and why in ("motion", "flap"):
        why = "plain"
    title = {"plain": "Cat flap", "test": "Cat flap camera (test)", "in": f"{who} coming in", "out": f"{who} going out"}.get(why, f"{who} at the cat flap")
    left = max(1, round(until - time.time()))
    if r.get("main"):  # the Tapo: a replay from a few seconds before, running on into live, else plain live
        url = f"{r['base']}/cam/clip/{int(at)}.m3u8" if _rec_ok() else r.get("live", "")
        small = f"{r['base']}/cam/clip/{int(at)}.m3u8?s=sub" if _rec_ok("sub") else url
        return {"id": str(int(at)), "title": title, "url": url, "small": small, "rtsp": "", "secs": left}
    return {"id": str(int(at)), "title": title, "url": r["hls"], "rtsp": _cam_rtsp(), "secs": left}


def _cam_rtsp():
    """The same stream over RTSP (go2rtc on :8556): the Chromecast plays it with ~2 s less buffering than HLS."""
    r = _ring()
    if r.get("rtsp"):
        return r["rtsp"]
    host = urllib.parse.urlparse(r.get("hls", "")).hostname
    return f"rtsp://{host}:8556/catflap" if host else ""


def cam_wait(after, secs=12.0):
    end = time.time() + secs
    with _cam_cv:
        while time.time() < end:
            if _cam["at"] and str(int(_cam["at"])) != after and time.time() < _cam["until"]:
                break
            _cam_cv.wait(max(0.1, end - time.time()))
    return cam_now()


def _cam_warm(secs):
    """Keep the Ring's live view running (lucapi watching it, picture thrown away) for the next `secs` seconds.
    Capped at 5 minutes in one go, so a cat lounging by the fence doesn't keep the camera streaming all evening."""
    now = time.time()
    if not _warm["running"]:
        _warm["since"] = now
    if now - _warm["since"] > 300:
        return
    _warm["until"] = max(_warm["until"], now + secs)
    if _warm["running"]:
        return
    _warm["running"] = True

    def run():
        url = _ring().get("hls", "").replace("stream.m3u8", "stream.mp4")
        print("[ember-feed] camera: warming up (a cat is outside)", flush=True)
        try:
            while time.time() < _warm["until"]:
                try:
                    with urllib.request.urlopen(url, timeout=15) as resp:
                        while time.time() < _warm["until"] and resp.read(65536):
                            pass
                except Exception as e:
                    print(f"[ember-feed] camera warm-up: {e}", flush=True)
                    time.sleep(3)
        finally:
            _warm["running"] = False
            print("[ember-feed] camera: warm-up over", flush=True)
    threading.Thread(target=run, daemon=True).start()


def _flap_watch():
    """Every few seconds: has a cat reached the flap, or gone in or out?"""
    rooms_before, home_before = {}, {}
    while True:
        time.sleep(3)
        tapo = bool(_tapo().get("main"))
        r = _ring()
        if not r.get("hls") and not tapo:
            continue
        flap = [x.lower() for x in r.get("flap_rooms", ["cat_flap"])]
        warm = [x.lower() for x in r.get("warm_rooms", ["fence"])]
        try:
            cats = _cats()
        except Exception:
            continue
        hit, why = [], ""
        for c in cats:
            n, room, home = c["name"], c.get("room", ""), c["home"]
            if c.get("detail") == "Unknown":
                continue
            if n in rooms_before and room in flap and rooms_before[n] not in flap:
                hit.append(n); why = why or "flap"
            elif n in home_before and home != home_before[n]:
                hit.append(n); why = why or ("in" if home else "out")
            rooms_before[n], home_before[n] = room, home
            if not tapo and (room in warm or (room in flap and not home)):
                _cam_warm(float(r.get("warm_secs", 60)))
        if hit:
            cam_fire(hit, why)


# ------------------------------------------------------------------ the Tapo camera inside the cat flap
# The Tapo streams all the time (go2rtc on lucapi keeps the one connection to it; lucapi/tapo-setup.sh sets it up).
#  - The recorder copies the main stream into 1-second pieces in memory (/dev/shm), keeping the last minute or so.
#  - The motion watcher looks at the small stream 5 times a second, only inside the box round the flap ("zone", fractions
#    of the picture: [left, top, right, bottom]). A change over "sens" of the box in two frames running is a cat. When
#    most of the whole picture changes at once (the night vision switching on or off, a light), it's ignored.
#  - The pop-up plays /cam/clip/<id>.m3u8: from "pre" seconds before the movement, then on through live.
# config.json "tapo": {"main", "sub", "live", "base", "zone": [0,0,1,1], "sens": 0.04, "secs": 30, "cooldown": 60, "pre": 3}
TAPO_DIR = Path("/dev/shm/ember-tapo") if Path("/dev/shm").is_dir() else Path("/tmp/ember-tapo")
_motion = {"level": 0.0, "whole": 0.0, "peak": 0.0, "frames": 0, "last": 0.0, "fired": 0.0}


def _rec_list(kind="main"):
    """A recorder's pieces, oldest first: [(name, seconds long, finished at)]. "main" is the full picture (Apple TV),
    "sub" the camera's small one (Ember TV: the Chromecast plays it without effort, and the pop-up is small anyway)."""
    out, dur = [], None
    d = TAPO_DIR / kind
    try:
        lines = (d / "live.m3u8").read_text().splitlines()
    except OSError:
        return out
    for ln in lines:
        if ln.startswith("#EXTINF:"):
            dur = float(ln[8:].split(",")[0])
        elif ln and not ln.startswith("#") and dur is not None:
            try:
                out.append((ln, dur, (d / ln).stat().st_mtime))
            except OSError:
                pass
            dur = None
    return out


def _rec_ok(kind="main"):
    segs = _rec_list(kind)
    return bool(segs) and time.time() - segs[-1][2] < 10


def _ffmpeg_watched(cmd, check, name):
    """Runs ffmpeg until it stops or `check` says it has stalled; then again, for good."""
    while True:
        try:
            p = subprocess.Popen(cmd(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if name == "motion" else subprocess.DEVNULL,
                                 stderr=subprocess.PIPE)
        except FileNotFoundError:
            print("[ember-feed] tapo: ffmpeg isn't installed (sudo apt install ffmpeg)", flush=True)
            time.sleep(60)
            continue
        threading.Thread(target=lambda pr=p: [print(f"[ember-feed] tapo {name}: {l.decode(errors='ignore').strip()}", flush=True)
                                              for l in pr.stderr], daemon=True).start()
        check(p)
        try:
            p.kill()
        except Exception:
            pass
        p.wait()
        print(f"[ember-feed] tapo {name}: stopped, starting again in 5 s", flush=True)
        time.sleep(5)


def _tapo_recorder(kind="main"):
    d = TAPO_DIR / kind

    def cmd():
        d.mkdir(parents=True, exist_ok=True)
        for f in d.glob("*"):
            f.unlink()
        src = _tapo()["main"] if kind == "main" else (_tapo().get("sub") or _tapo()["main"])
        return ["ffmpeg", "-nostdin", "-loglevel", "error", "-rtsp_transport", "tcp", "-timeout", "10000000",
                "-i", src, "-an", "-c:v", "copy", "-f", "hls", "-hls_time", "1", "-hls_list_size", "90",
                "-hls_flags", "delete_segments+temp_file+omit_endlist", "-hls_segment_filename", str(d / "s%07d.ts"),
                str(d / "live.m3u8")]

    def check(p):
        started = time.time()
        while p.poll() is None:
            time.sleep(5)
            if time.time() - started > 30 and not _rec_ok(kind):
                print(f"[ember-feed] tapo recorder {kind}: no new picture for 10 s", flush=True)
                return
    while not _tapo().get("main"):
        time.sleep(30)
    _ffmpeg_watched(cmd, check, "recorder " + kind)


def _tapo_motion():
    W, H = 96, 54
    t = _tapo()
    x0, y0, x1, y1 = (t.get("zone") or [0, 0, 1, 1])
    zone = [y * W + x for y in range(int(y0 * H), max(int(y0 * H) + 1, int(y1 * H)))
            for x in range(int(x0 * W), max(int(x0 * W) + 1, int(x1 * W)))]
    sens, step = float(t.get("sens", 0.04)), 22

    def cmd():
        return ["ffmpeg", "-nostdin", "-loglevel", "error", "-rtsp_transport", "tcp", "-timeout", "10000000",
                "-i", t.get("sub") or t["main"], "-an", "-vf", f"fps=5,scale={W}:{H},format=gray", "-f", "rawvideo", "-"]

    def check(p):
        prev, run, quiet = None, 0, 0.0
        while True:
            buf = p.stdout.read(W * H)
            if not buf or len(buf) < W * H:
                return
            now = time.time()
            _motion["frames"] += 1; _motion["last"] = now
            if prev is not None:
                whole = sum(1 for a, b in zip(buf[::4], prev[::4]) if abs(a - b) > step) / len(buf[::4])
                level = sum(1 for i in zone if abs(buf[i] - prev[i]) > step) / len(zone)
                _motion["level"], _motion["whole"] = round(level, 3), round(whole, 3)
                if whole > 0.5:            # the picture changed all over: night vision or a light, not a cat
                    quiet, run = now + 3, 0
                elif now > quiet and level > sens:
                    _motion["peak"] = max(_motion["peak"], level)
                    cam_extend()
                    run += 1
                    if run == 2:
                        _motion["fired"] = now
                        cam_fire([], "motion")
                else:
                    run = 0
            prev = buf
    while not _tapo().get("main"):
        time.sleep(30)
    _ffmpeg_watched(cmd, check, "motion")


def tapo_clip(cid, kind="main"):
    """The pop-up's playlist: the recorder's pieces from `pre` seconds before the movement, growing until it's over."""
    t, at = _tapo(), int(cid)
    pre = float(t.get("pre", 3))
    secs = (_cam["until"] - _cam["at"]) if int(_cam["at"]) == at else float(t.get("secs", 12))
    # the players run a few seconds behind, so the picture carries on a little past the pop-up (never ends before it)
    segs = [x for x in _rec_list(kind) if x[2] > at - pre and x[2] - x[1] < at + secs + pre + 3]
    done = time.time() > at + secs + pre + 5
    target = max([2] + [int(-(-d // 1)) for _, d, _ in segs])
    out = ["#EXTM3U", "#EXT-X-VERSION:3", f"#EXT-X-TARGETDURATION:{target}", "#EXT-X-MEDIA-SEQUENCE:0",
           "#EXT-X-PLAYLIST-TYPE:EVENT", "#EXT-X-START:TIME-OFFSET=0,PRECISE=YES"]
    for name, d, _ in segs:
        out += [f"#EXTINF:{d:.3f},", f"/cam/seg/{kind}/{name}"]
    if done:
        out.append("#EXT-X-ENDLIST")
    return ("\n".join(out) + "\n").encode()


def tapo_view():
    """A still from the camera with a 10 x 10 grid and the motion box on it (red), to set the box by."""
    x0, y0, x1, y1 = (_tapo().get("zone") or [0, 0, 1, 1])
    vf = (f"drawgrid=w=iw/10:h=ih/10:t=1:c=white@0.5,"
          f"drawbox=x=iw*{x0}:y=ih*{y0}:w=iw*{x1 - x0}:h=ih*{y1 - y0}:c=red:t=6")
    return subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", "http://127.0.0.1:1985/api/frame.jpeg?src=tapo",
                           "-vf", vf, "-frames:v", "1", "-f", "image2", "-c:v", "mjpeg", "-"],
                          capture_output=True, timeout=20).stdout


# ------------------------------------------------------------------ watch together
# Two (or more) of your Ember devices at home playing the same thing in step. The device you start it on makes a room
# as soon as its stream is playing (so the others get a link that's known to work) and the others get a "join?"
# prompt. In the room: pause / play / seek from anyone goes to everyone; the host (whoever started it, or the next one
# in if they leave) says where it is every few seconds, and anyone more than ~2 s off jumps back in line.

_rooms = {}
_room_lock = threading.Lock()
_room_cv = threading.Condition(_room_lock)
_invites = []          # newest last: {"n", "code", "who", "name", "title", ...}
_invite_n = [0]
_listening = {}        # who -> (name, last seen): devices waiting for invites


def _room_view(r, who=""):
    now = time.time()
    st = r["state"]
    live = {w: m for w, m in r["members"].items() if now - m["seen"] < 15}
    if r["host"] not in live and live:  # the host left: the longest-standing one carries on
        r["host"] = min(live, key=lambda w: live[w]["since"])
    return {"code": r["code"], "host": r["host"], "you_host": bool(who) and r["host"] == who,
            "paused": st["paused"], "expect": round(st["pos"] + (0 if st["paused"] else now - st["at"]), 2),
            "members": [m["name"] for w, m in live.items() if w != who], "n": r["n"],
            "url": r["url"], "meta": r["meta"], "title": r["title"]}


def together_start(body):
    who = str(body.get("who", ""))[:60]
    if not who or not str(body.get("url", "")).startswith("http"):
        raise ValueError("who and url needed")
    code = "".join(random.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(4))
    meta = body.get("meta") or {}
    meta = {k: meta.get(k) for k in ("id", "type", "name", "season", "episode", "epTitle")}
    name = str(body.get("name") or "Ember")[:40]
    now = time.time()
    with _room_cv:
        for k in [k for k, v in _rooms.items() if now - v["touched"] > 6 * 3600]:
            del _rooms[k]
        _rooms[code] = {"code": code, "host": who, "url": body["url"], "meta": meta,
                        "title": str(body.get("title") or meta.get("name") or "")[:200],
                        "state": {"pos": float(body.get("pos") or 0), "paused": bool(body.get("paused")), "at": now},
                        "n": 0, "events": [], "members": {who: {"name": name, "since": now, "seen": now}}, "touched": now}
        _invite_n[0] += 1
        _invites.append({"n": _invite_n[0], "code": code, "who": who, "name": name, "at": now})
        del _invites[:-20]
        _room_cv.notify_all()
    print(f"[ember-feed] watch together: {name} started {code}: {meta.get('name')}", flush=True)
    return {"code": code}


def together_event(code, body):
    action = body.get("action")
    if action not in ("pause", "play", "seek", "tick", "hello", "bye"):
        raise ValueError("unknown action")
    who, name = str(body.get("who", ""))[:60], str(body.get("name") or "Ember")[:40]
    now = time.time()
    with _room_cv:
        r = _rooms.get(code.upper())
        if not r:
            raise ValueError("no such room")
        r["touched"] = now
        m = r["members"].setdefault(who, {"name": name, "since": now, "seen": now})
        m["seen"] = now
        pos = float(body.get("pos") or 0)
        st = r["state"]
        if action == "bye":
            r["members"].pop(who, None)
        elif action == "tick":
            if r["host"] == who:   # only the host's position counts (pause state isn't changed by a tick)
                st.update(pos=pos, at=now)
            return {"n": r["n"]}
        elif action in ("pause", "play", "seek"):
            st.update(pos=pos, at=now, paused={"pause": True, "play": False}.get(action, st["paused"]))
        r["n"] += 1
        r["events"] = (r["events"] + [{"n": r["n"], "who": who, "name": name, "action": action, "pos": pos}])[-50:]
        _room_cv.notify_all()
        return {"n": r["n"]}


def together_get(code, since, who):
    with _room_cv:
        r = _rooms.get(code.upper())
        if not r:
            return {"gone": True}
        if who in r["members"]:
            r["members"][who]["seen"] = time.time()
        out = _room_view(r, who)
        out["events"] = [e for e in r["events"] if e["n"] > since and e["who"] != who]
        return out


def together_wait(who, name, after, secs=12.0):
    """For devices not playing: answers when someone starts watching together (an invite), or after ~12 s."""
    end = time.time() + secs
    with _room_cv:
        _listening[who] = (name, time.time())
        if after < 0:   # first ask: just where the count is, so old invites aren't offered
            return {"n": _invite_n[0]}
        while True:
            new = [i for i in _invites if i["n"] > after and i["who"] != who and time.time() - i["at"] < 300]
            for i in reversed(new):
                r = _rooms.get(i["code"])
                if r and who not in r["members"]:
                    v = _room_view(r)
                    return {"n": _invite_n[0], "invite": dict(v, name=i["name"])}
            if time.time() >= end:
                return {"n": _invite_n[0]}
            _room_cv.wait(max(0.1, end - time.time()))


def glance():
    """A small line for the top of Ember's Home: the cats (in or out) and what's next on the calendar today
    or tomorrow (anything already under way counts as now)."""
    out = {"cats": [], "next": None}
    try:
        out["cats"] = [{"name": c["name"], "home": c["home"]} for c in cached("cats", 15, _cats) if c.get("detail") != "Unknown"]
    except Exception:
        pass
    try:
        for e in events():
            if e.get("allDay") or e.get("day") not in ("Today", "Tomorrow"):
                continue
            out["next"] = {"title": e["title"], "day": e["day"], "time": e["time"], "shift": bool(e.get("shift"))}
            break
    except Exception:
        pass
    return out


def screensaver(base_url):
    return {
        "generated": datetime.now(TZ).isoformat(),
        "events": events(),
        "services": services(),
        "health": pi_health(),
        "photos": photos(base_url),
        "secondsPerPhoto": CFG["photos"]["seconds_per_photo"],
        "weather": weather(),
    }

# ------------------------------------------------------------------ night: the next shift (for the dimmer)


def night():
    """The next shift that starts within 36 hours, so the TV can dim earlier before an early start."""
    now = datetime.now(TZ)
    for e in cached("events", 300, _fetch_events):
        if not e.get("shift") or e.get("allDay"):
            continue
        s = datetime.fromisoformat(e["start"])
        if now < s <= now + timedelta(hours=36):
            return {"shift": {"title": e["title"], "start": s.isoformat()}}
    return {"shift": None}

# ------------------------------------------------------------------ weather (Open-Meteo, no key needed)

_WMO = {0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Cloudy", 45: "Fog", 48: "Fog",
        51: "Drizzle", 53: "Drizzle", 55: "Drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
        61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
        71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
        80: "Showers", 81: "Showers", 82: "Heavy showers", 85: "Snow showers", 86: "Snow showers",
        95: "Thunderstorms", 96: "Thunderstorms", 99: "Thunderstorms"}


def _weather():
    w = CFG.get("weather", {})
    lat, lon = w.get("lat", 53.48), w.get("lon", -2.29)
    url = ("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s"
           "&current=temperature_2m,weather_code,is_day&daily=temperature_2m_max,temperature_2m_min,"
           "sunrise,sunset,precipitation_probability_max&timezone=%s&forecast_days=1"
           % (lat, lon, urllib.parse.quote(CFG["timezone"])))
    d = json.loads(http_get(url, timeout=10))
    cur, day = d["current"], d["daily"]
    code = int(cur.get("weather_code", 0))
    return {"tempC": round(cur["temperature_2m"]), "code": code, "text": _WMO.get(code, ""),
            "isDay": bool(cur.get("is_day", 1)),
            "highC": round(day["temperature_2m_max"][0]), "lowC": round(day["temperature_2m_min"][0]),
            "rainChance": day.get("precipitation_probability_max", [None])[0],
            "sunrise": day["sunrise"][0][-5:], "sunset": day["sunset"][0][-5:]}


def weather():
    try:
        return cached("weather", 900, _weather)
    except Exception:
        return {}

# ------------------------------------------------------------------ Trakt: where you are in things
# Reuses your addon's Trakt login (it refreshes its own token; we re-read it each time) unless
# config.json has "trakt": {"client_id": ..., "access_token": ...}.

_trakt_files = {}


def _scan_addon_for_trakt():
    root = Path(CFG.get("trakt", {}).get("addon_dir", str(Path.home() / "lucaddon")))
    client, token_file = None, None
    for env in [root / ".env"] + list(root.glob("*/.env")):
        if env.exists():
            for line in env.read_text(errors="ignore").splitlines():
                k, _, v = line.partition("=")
                k = k.strip().upper()
                if "TRAKT" in k and "CLIENT_ID" in k and v.strip():
                    client = v.strip().strip("'\"")
                if "TRAKT" in k and "ACCESS_TOKEN" in k and v.strip():
                    _trakt_files["env_token"] = v.strip().strip("'\"")
    skip = {"node_modules", ".git", "venv", ".venv", "__pycache__"}
    for p in sorted(root.rglob("*.json"), key=lambda x: len(x.parts)):
        if any(part in skip for part in p.parts) or p.stat().st_size > 200_000:
            continue
        try:
            j = json.loads(p.read_text(errors="ignore"))
        except Exception:
            continue
        if isinstance(j, dict) and "access_token" in j and ("trakt" in str(p).lower() or "refresh_token" in j):
            token_file = p
            break
    _trakt_files.update(client=client, token_file=token_file)


def trakt_creds():
    t = CFG.get("trakt", {})
    if t.get("client_id") and t.get("access_token"):
        return t["client_id"], t["access_token"]
    if "client" not in _trakt_files:
        _scan_addon_for_trakt()
    token = None
    f = _trakt_files.get("token_file")
    if f and Path(f).exists():
        token = json.loads(Path(f).read_text()).get("access_token")
    token = token or _trakt_files.get("env_token")
    return _trakt_files.get("client") or t.get("client_id"), token


def _trakt(path, body=None, method=None):
    cid, tok = trakt_creds()
    if not cid or not tok:
        raise RuntimeError("no Trakt login found (see trakt in config.json)")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request("https://api.trakt.tv" + path, data=data, method=method or ("POST" if data else "GET"), headers={
        "Content-Type": "application/json", "trakt-api-version": "2", "trakt-api-key": cid,
        "Authorization": "Bearer " + tok, "User-Agent": "ember-feed/1.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def _trakt_playback():
    """Films and episodes Trakt has a part-way point for (Omni writes these), newest first."""
    out = []
    for it in _trakt("/sync/playback?extended=full&limit=100"):
        pct = float(it.get("progress") or 0)
        if it.get("type") == "episode":
            show, ep = it.get("show", {}), it.get("episode", {})
            imdb = (show.get("ids") or {}).get("imdb")
            item = {"type": "series", "season": ep.get("season"), "episode": ep.get("number"),
                    "episodeTitle": ep.get("title") or "", "runtime": ep.get("runtime") or show.get("runtime")}
        else:
            mv = it.get("movie", {})
            imdb = (mv.get("ids") or {}).get("imdb")
            item = {"type": "movie", "runtime": mv.get("runtime")}
        if imdb:
            item.update(imdb=imdb, progress=pct, pausedAt=it.get("paused_at"))
            out.append(item)
    return out

# ------------------------------------------------------------------ the progress store
# Your own record of where you are in everything, to the second, kept on the Pi. Ember TV and Ember PC report to it
# while you watch; it also keeps copies of what Omni tells Trakt. Unlike Trakt it never throws a position away at 80%.

import sqlite3

DB_PATH = Path(os.environ.get("EMBER_PROGRESS_DB", HERE / "progress.db"))
_db_lock = threading.Lock()
_db = None
FINISHED_AT = CFG.get("progress", {}).get("finished_percent", 97)


def db():
    global _db
    if _db is None:
        _db = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        _db.execute("""CREATE TABLE IF NOT EXISTS positions (
            key TEXT PRIMARY KEY,          -- movie:tt123 or series:tt123:2:6
            imdb TEXT NOT NULL, type TEXT NOT NULL, season INTEGER, episode INTEGER,
            position REAL NOT NULL,        -- seconds in
            duration REAL,                 -- seconds long (if known)
            percent REAL NOT NULL,
            updated INTEGER NOT NULL,      -- unix seconds
            device TEXT, source TEXT,      -- source: ember (our players) or trakt (Omni via Trakt)
            finished INTEGER NOT NULL DEFAULT 0,
            trakt_watched INTEGER NOT NULL DEFAULT 0,
            episode_title TEXT)""")
        _db.execute("CREATE INDEX IF NOT EXISTS positions_imdb ON positions(imdb, updated)")
        # Undo "finished" on episodes a player called finished well before the end (a stream that failed at the
        # start): they put shows you never watched into Continue watching
        _db.execute("UPDATE positions SET finished=0 WHERE source='ember' AND finished=1 AND percent < 75")
        _db.commit()
        # What you've watched in Ember (PC, TV, Apple TV), for Your year: time watched per hour, when you started
        # things, and every time you finished one. Only Ember's own players write here - never Trakt or Omni.
        fresh = not _db.execute("SELECT 1 FROM sqlite_master WHERE name='watch_log'").fetchone()
        _db.execute("""CREATE TABLE IF NOT EXISTS watch_log (bucket INTEGER, key TEXT, imdb TEXT, type TEXT, device TEXT,
            seconds REAL, PRIMARY KEY (bucket, key, device))""")
        _db.execute("CREATE TABLE IF NOT EXISTS starts (ts INTEGER, key TEXT, imdb TEXT, type TEXT, device TEXT)")
        _db.execute("""CREATE TABLE IF NOT EXISTS plays (ts INTEGER, key TEXT, imdb TEXT, type TEXT, season INTEGER,
            episode INTEGER, device TEXT, seconds REAL)""")
        if fresh:
            # From before the log: one play for each thing Ember finished, and the time it got to, at its last report
            for r in _db.execute("SELECT key, imdb, type, season, episode, position, duration, updated, device, finished "
                                 "FROM positions WHERE source='ember'").fetchall():
                key, imdb, typ, se, ep, pos, dur, upd, dev, fin = r
                secs = (dur or pos) if fin else pos
                if secs and secs > 0:
                    _db.execute("INSERT OR IGNORE INTO watch_log VALUES (?,?,?,?,?,?)", (upd - upd % 3600, key, imdb, typ, dev or "", secs))
                    _db.execute("INSERT INTO starts VALUES (?,?,?,?,?)", (int(upd - secs), key, imdb, typ, dev or ""))
                if fin:
                    _db.execute("INSERT INTO plays VALUES (?,?,?,?,?,?,?,?)", (upd, key, imdb, typ, se, ep, dev or "", dur or pos))
        _db.commit()
    return _db


def _log_watch(prev, d, state):
    """Called with each report from an Ember player: adds the time watched since the last one, notes a fresh start,
    and records a finish."""
    now = d["updated"]
    with _db_lock:
        c = db()
        if prev and prev.get("source") == "ember":
            gap = now - (prev.get("updated") or 0)
            delta = d["position"] - (prev.get("position") or 0)
            if 0 < delta <= gap + 20 and gap < 900:      # actually playing (not a skip ahead or a long pause)
                c.execute("""INSERT INTO watch_log VALUES (?,?,?,?,?,?) ON CONFLICT(bucket, key, device)
                             DO UPDATE SET seconds = seconds + excluded.seconds""",
                          (now - now % 3600, d["key"], d["imdb"], d["type"], d["device"], delta))
        if state == "playing" and (not prev or now - (prev.get("updated") or 0) > 1800):
            c.execute("INSERT INTO starts VALUES (?,?,?,?,?)", (now, d["key"], d["imdb"], d["type"], d["device"]))
        if d["finished"] and not (prev and prev.get("finished") and now - (prev.get("updated") or 0) < 6 * 3600):
            c.execute("INSERT INTO plays VALUES (?,?,?,?,?,?,?,?)", (now, d["key"], d["imdb"], d["type"], d["season"],
                                                                      d["episode"], d["device"], d["duration"] or d["position"]))
        c.commit()


def _key(imdb, typ, season=None, episode=None):
    return f"series:{imdb}:{int(season)}:{int(episode)}" if typ == "series" and season is not None else f"movie:{imdb}"


def _row(r):
    cols = ["key", "imdb", "type", "season", "episode", "position", "duration", "percent", "updated", "device",
            "source", "finished", "trakt_watched", "episode_title"]
    return dict(zip(cols, r))


def _upsert(d):
    with _db_lock:
        db().execute("""INSERT INTO positions (key, imdb, type, season, episode, position, duration, percent, updated,
                            device, source, finished, trakt_watched, episode_title)
                        VALUES (:key,:imdb,:type,:season,:episode,:position,:duration,:percent,:updated,:device,
                                :source,:finished,:trakt_watched,:episode_title)
                        ON CONFLICT(key) DO UPDATE SET position=excluded.position,
                            duration=COALESCE(excluded.duration, positions.duration), percent=excluded.percent,
                            updated=excluded.updated, device=excluded.device, source=excluded.source,
                            finished=excluded.finished, trakt_watched=excluded.trakt_watched,
                            episode_title=COALESCE(NULLIF(excluded.episode_title,''), positions.episode_title)""", d)
        db().commit()


def _get(key):
    with _db_lock:
        r = db().execute("SELECT * FROM positions WHERE key=?", (key,)).fetchone()
    return _row(r) if r else None


def _iso_to_epoch(s):
    try:
        return int(datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp())
    except Exception:
        return int(time.time())


def report(body):
    """A player says where you are. body: imdb, type (movie/series), season, episode, position (s), duration (s),
    device, state (playing / paused / stopped), finished (optional: the player saw the credits)."""
    imdb = str(body.get("imdb", ""))
    typ = "series" if body.get("type") == "series" else "movie"
    if not (imdb.startswith("tt") and imdb[2:].isdigit()):
        raise ValueError("imdb must look like tt1234567")
    season, episode = body.get("season"), body.get("episode")
    if typ == "series" and (season is None or episode is None):
        raise ValueError("series needs season and episode")
    pos = max(0.0, float(body.get("position", 0)))
    dur = float(body["duration"]) if body.get("duration") else None
    pct = min(100.0, pos / dur * 100) if dur else float(body.get("percent", 0))
    state = body.get("state", "playing")
    # a player saying "finished" only counts near the end (credits): a stream that died at the start and "ended"
    # used to mark the episode watched, and put a show you never watched into Continue watching
    finished = (bool(body.get("finished")) and pct >= 75) or pct >= FINISHED_AT
    d = {"key": _key(imdb, typ, season, episode), "imdb": imdb, "type": typ,
         "season": int(season) if typ == "series" else None, "episode": int(episode) if typ == "series" else None,
         "position": pos, "duration": dur, "percent": round(pct, 2), "updated": int(time.time()),
         "device": str(body.get("device", ""))[:40], "source": "ember", "finished": int(finished),
         "trakt_watched": 0, "episode_title": str(body.get("episodeTitle", ""))[:120]}
    prev = _get(d["key"])
    _upsert(d)
    if state == "playing":   # watching it again brings it back to Continue watching, after a ✕ (on every device)
        with _db_lock:
            db().execute("CREATE TABLE IF NOT EXISTS dismissed (imdb TEXT PRIMARY KEY, at INTEGER)")
            if db().execute("DELETE FROM dismissed WHERE imdb=? AND at<?", (d["imdb"], d["updated"] - 60)).rowcount:
                db().commit()
    with _cache_lock:
        _cache.pop("up-next", None)
    try:
        _log_watch(prev, d, state)
    except Exception as e:
        print(f"[ember-feed] watch log failed: {e}", flush=True)
    print(f"[ember-feed] report {d['key']} {state} {round(pos)}s from {d['device']}", flush=True)
    with _cache_lock:
        _cache.pop("progress", None)
    # Tell Trakt too (so Omni knows), but only when something changes - not on every tick.
    if state in ("playing", "paused", "stopped") and body.get("tell_trakt", True):
        prev_state = _last_state.get(d["key"])
        if state != prev_state or finished:
            _last_state[d["key"]] = "stopped" if finished else state
            verb = {"playing": "start", "paused": "pause", "stopped": "stop"}[state]
            if finished:
                verb = "stop"
                with _cache_lock:
                    _cache.pop("watched", None)  # the poster badges catch up
            threading.Thread(target=_scrobble, args=(verb, d, max(pct, 80.0) if finished else pct), daemon=True).start()
    # The watchlist looks after itself: a series comes off when you start watching it, a film when you finish it.
    if (typ == "series" and state == "playing") or (typ == "movie" and finished):
        threading.Thread(target=_watchlist_drop, args=(imdb, typ), daemon=True).start()
    return {"ok": True, "finished": finished, "percent": d["percent"]}


_dropped = set()


def _watchlist_drop(imdb, typ):
    if imdb in _dropped or not all(trakt_creds()):
        return
    try:
        if imdb not in cached("watchlist", 300, _watchlist_ids):
            _dropped.add(imdb)
            return
        _dropped.add(imdb)
        watchlist_set({"imdb": imdb, "type": typ, "add": False})
        print(f"[ember-feed] {imdb} off the watchlist ({'started' if typ == 'series' else 'finished'})", flush=True)
    except Exception as e:
        _dropped.discard(imdb)
        print(f"[ember-feed] watchlist tidy-up failed for {imdb}: {e}", flush=True)


_last_state = {}


def _scrobble(verb, d, pct):
    target = ({"show": {"ids": {"imdb": d["imdb"]}}, "episode": {"season": d["season"], "number": d["episode"]}}
              if d["type"] == "series" else {"movie": {"ids": {"imdb": d["imdb"]}}})
    try:
        _trakt(f"/scrobble/{verb}", dict(target, progress=round(pct, 2), app_version="ember-1"))
    except urllib.error.HTTPError as e:
        if e.code == 409:
            return  # Trakt already has this one as watched (just now): nothing to do
        print(f"[ember-feed] Trakt scrobble {verb} failed: {e}", flush=True)
    except Exception as e:
        print(f"[ember-feed] Trakt scrobble {verb} failed: {e}", flush=True)


def snapshot_trakt():
    """Copies Trakt's part-way points (from Omni) into the store. If one vanishes because Trakt marked it watched
    while the copy was past 80%, the copy is kept as resumable and flagged, since that's the case Trakt loses."""
    items = _trakt_playback()
    seen = set()
    for it in items:
        k = _key(it["imdb"], it["type"], it.get("season"), it.get("episode"))
        seen.add(k)
        updated = _iso_to_epoch(it.get("pausedAt"))
        cur = _get(k)
        if cur and (cur["updated"] >= updated or (cur["source"] == "ember" and updated - cur["updated"] < 300)):
            continue  # ours is newer, or this is just our own report echoed back by Trakt
        rt = it.get("runtime")
        dur = float(rt) * 60 if rt else (cur or {}).get("duration")
        pct = float(it["progress"])
        _upsert({"key": k, "imdb": it["imdb"], "type": it["type"], "season": it.get("season"),
                 "episode": it.get("episode"), "position": (dur or 0) * pct / 100, "duration": dur,
                 "percent": round(pct, 2), "updated": updated, "device": "Trakt (Omni)", "source": "trakt",
                 "finished": int(pct >= FINISHED_AT), "trakt_watched": 0,
                 "episode_title": it.get("episodeTitle", "")})
    # Copies from Trakt that Trakt no longer has.
    with _db_lock:
        gone = [_row(r) for r in db().execute(
            "SELECT * FROM positions WHERE source='trakt' AND finished=0 AND trakt_watched=0").fetchall()]
    for g in gone:
        if g["key"] in seen:
            continue
        if g["percent"] >= 80:
            g.update(trakt_watched=1)  # Trakt counted it as watched; keep where you were
        else:
            g.update(finished=1)       # finished (or cleared) in Omni
        _upsert(g)
    with _cache_lock:
        _cache.pop("progress", None)


def _snapshot_loop():
    while True:
        try:
            snapshot_trakt()
        except Exception as e:
            print(f"[ember-feed] Trakt snapshot failed: {e}", flush=True)
        time.sleep(CFG.get("progress", {}).get("trakt_poll_seconds", 180))


def _dismissed():
    with _db_lock:
        db().execute("CREATE TABLE IF NOT EXISTS dismissed (imdb TEXT PRIMARY KEY, at INTEGER)")
        return dict(db().execute("SELECT imdb, at FROM dismissed").fetchall())


def dismiss(body):
    """Take a title off Continue watching everywhere: the Pi's resume points, Trakt's (so Omni and Odin too), and the
    addon's 'pick up' row (hidden until you watch it again)."""
    imdb = str(body.get("imdb", ""))
    if not (imdb.startswith("tt") and imdb[2:].isdigit()):
        raise ValueError("imdb must look like tt1234567")
    now = int(time.time())
    with _db_lock:
        db().execute("CREATE TABLE IF NOT EXISTS dismissed (imdb TEXT PRIMARY KEY, at INTEGER)")
        db().execute("DELETE FROM positions WHERE imdb=? AND finished=0", (imdb,))
        db().execute("INSERT OR REPLACE INTO dismissed VALUES (?, ?)", (imdb, now))
        db().commit()
    with _cache_lock:
        _cache.pop("progress", None)

    def clear_trakt():
        try:
            for it in _trakt("/sync/playback?limit=200"):
                ids = ((it.get("show") or it.get("movie") or {}).get("ids") or {})
                if ids.get("imdb") == imdb and it.get("id"):
                    _trakt(f"/sync/playback/{it['id']}", method="DELETE")
        except Exception as e:
            print(f"[ember-feed] couldn't clear Trakt resume point for {imdb}: {e}", flush=True)
    threading.Thread(target=clear_trakt, daemon=True).start()
    print(f"[ember-feed] removed {imdb} from continue watching", flush=True)
    return {"ok": True}


SHARED_PATH = HERE / "shared_settings.json"


def shared_settings(body=None):
    """Settings Ember PC shares with Ember TV, so they needn't be typed with a remote: {"aio": your AIOStreams link}.
    Kept on the Pi only (outside access to the Pi needs the api_key, as everything else)."""
    try:
        cur = json.loads(SHARED_PATH.read_text()) if SHARED_PATH.exists() else {}
    except Exception:
        cur = {}
    if body is not None:
        aio = str(body.get("aio", "")).strip()
        if aio.startswith("http") and len(aio) < 4000:
            cur["aio"] = aio
            SHARED_PATH.write_text(json.dumps(cur))
            try:
                os.chmod(SHARED_PATH, 0o600)
            except Exception:
                pass
    return cur


def reviews(typ, imdb):
    """What people have written about a film or show (TMDB's reviews), short and tidy, with TMDB's score."""
    def get():
        f = _tmdb(f"/find/{imdb}", external_source="imdb_id")
        res = (f.get("movie_results") if typ == "movie" else f.get("tv_results")) or f.get("movie_results") or f.get("tv_results") or []
        if not res:
            return {"items": []}
        hit = res[0]
        kind = "tv" if hit.get("media_type") == "tv" or (typ == "series" and f.get("tv_results")) else "movie"
        r = _tmdb(f"/{kind}/{hit['id']}/reviews", language="en-US", page=1)
        items = []
        for x in sorted(r.get("results", []), key=lambda x: x.get("created_at") or "", reverse=True)[:8]:
            a = x.get("author_details") or {}
            text = x.get("content") or ""
            text = re.sub(r"<[^>]+>", " ", text)
            text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)           # markdown links: keep the words
            text = re.sub(r"(\*\*|__|\*|_{1,2}(?=\w)|(?<=\w)_{1,2}|^#+\s*)", "", text, flags=re.M)
            text = re.sub(r"[ \t]+", " ", re.sub(r"\n{3,}", "\n\n", text)).strip()
            if len(text) < 40:
                continue
            items.append({"author": (x.get("author") or a.get("username") or "Someone").strip(), "rating": a.get("rating"),
                          "date": (x.get("created_at") or "")[:10], "text": text[:3000]})
        return {"items": items[:6], "score": hit.get("vote_average"), "votes": hit.get("vote_count")}
    if not re.fullmatch(r"tt\d+", imdb or ""):
        return {"items": []}
    try:
        return cached(f"reviews:{typ}:{imdb}", 24 * 3600, get)
    except Exception:
        return {"items": []}


def _mdblist_key():
    """MDBList's key (config.json "mdblist_key"): Rotten Tomatoes and Metacritic when OMDb hasn't got them."""
    return CFG.get("mdblist_key") or os.environ.get("MDBLIST_API_KEY", "")


def _omdb_key():
    """OMDb's key (IMDb, Rotten Tomatoes and Metacritic scores): config.json "omdb_key", else the addon's .env."""
    k = CFG.get("omdb_key") or os.environ.get("OMDB_API_KEY", "")
    if k:
        return k
    root = Path(CFG.get("trakt", {}).get("addon_dir", str(Path.home() / "lucaddon")))
    for env in [root / ".env"] + list(root.glob("*/.env")):
        if env.exists():
            for line in env.read_text(errors="ignore").splitlines():
                n, _, v = line.partition("=")
                if "OMDB" in n.upper() and v.strip().strip("'\""):
                    return v.strip().strip("'\"")
    return ""


def ratings(typ, imdb):
    """The scores for a film or show, small: IMDb, Rotten Tomatoes, Metacritic (OMDb, then MDBList), TMDB and Trakt."""
    omdb_ok = [False]

    def get():
        out = []
        key = _omdb_key()
        if not key:
            print("[ember-feed] ratings: no OMDb key (run lucapi/omdb-key.sh) - no IMDb, Rotten Tomatoes or Metacritic", flush=True)
        if key:
            try:
                j = json.loads(http_get(f"https://www.omdbapi.com/?i={imdb}&apikey={urllib.parse.quote(key)}", timeout=10))
                if j.get("Response") == "False":
                    # e.g. "Invalid API key!" (not activated yet: OMDb emails a link to click) or "Request limit reached!"
                    print(f"[ember-feed] OMDb said no for {imdb}: {j.get('Error')}", flush=True)
                else:
                    omdb_ok[0] = True
                if j.get("imdbRating") not in (None, "", "N/A"):
                    out.append({"src": "imdb", "label": "IMDb", "value": j["imdbRating"]})
                for r in j.get("Ratings", []):
                    if r.get("Source") == "Rotten Tomatoes":
                        out.append({"src": "rt", "label": "Rotten Tomatoes", "value": r.get("Value", "")})
                    elif r.get("Source") == "Metacritic":
                        out.append({"src": "mc", "label": "Metacritic", "value": r.get("Value", "").split("/")[0]})
            except Exception as e:
                print(f"[ember-feed] omdb {imdb}: {e}", flush=True)
        # OMDb often has no Rotten Tomatoes (most series, many newer films): MDBList fills the gaps
        have = {x["src"] for x in out}
        mkey = _mdblist_key()
        if mkey and not ({"rt", "mc"} <= have):
            try:
                j = json.loads(http_get(f"https://api.mdblist.com/imdb/{'movie' if typ == 'movie' else 'show'}/{imdb}"
                                        f"?apikey={urllib.parse.quote(mkey)}", timeout=10))
                for r in j.get("ratings") or []:
                    src, v = str(r.get("source", "")).lower(), r.get("value")
                    if v in (None, "", 0):
                        continue
                    n = float(v)
                    if src in ("tomatoes", "rottentomatoes", "rotten_tomatoes") and "rt" not in have:
                        out.append({"src": "rt", "label": "Rotten Tomatoes", "value": f"{round(n)}%"})
                        have.add("rt")
                    elif src == "metacritic" and "mc" not in have:
                        out.append({"src": "mc", "label": "Metacritic", "value": str(round(n))})
                        have.add("mc")
                    elif src == "imdb" and "imdb" not in have:
                        out.insert(0, {"src": "imdb", "label": "IMDb", "value": f"{n:.1f}"})
                        have.add("imdb")
                if j.get("error"):
                    print(f"[ember-feed] MDBList said no for {imdb}: {j.get('error')}", flush=True)
            except Exception as e:
                print(f"[ember-feed] mdblist {imdb}: {e}", flush=True)
        try:
            f = _tmdb(f"/find/{imdb}", external_source="imdb_id")
            hit = ((f.get("movie_results") if typ == "movie" else f.get("tv_results")) or f.get("movie_results") or f.get("tv_results") or [None])[0]
            if hit and hit.get("vote_count", 0) >= 20:
                out.append({"src": "tmdb", "label": "TMDB", "value": f"{hit['vote_average']:.1f}"})
        except Exception:
            pass
        try:
            r = _trakt(f"/{'movies' if typ == 'movie' else 'shows'}/{imdb}/ratings")
            if r.get("votes", 0) >= 20:
                out.append({"src": "trakt", "label": "Trakt", "value": f"{round(r['rating'] * 10)}%"})
        except Exception:
            pass
        return {"items": out}
    if not re.fullmatch(r"tt\d+", imdb or ""):
        return {"items": []}
    try:
        r = cached(f"ratings:{typ}:{imdb}", 24 * 3600, get)
        if _omdb_key() and not any(x["src"] in ("imdb", "rt", "mc") for x in r.get("items", [])) and not omdb_ok[0]:
            with _cache_lock:     # OMDb didn't answer: don't keep that for a day, try again next time
                _cache.pop(f"ratings:{typ}:{imdb}", None)
        return r
    except Exception:
        return {"items": []}


TOPS_PATH = HERE / "toplists.json"
_tops_lock = threading.Lock()
TOP_LEN = 25


def service_popular(typ, provider, region="US"):
    """When there's no Top 10 chart for a service (Hulu, say): its 25 most popular titles right now, from TMDB."""
    k = "movie" if typ == "movie" else "tv"
    def build():
        res = []
        for page in (1, 2):
            res += _tmdb(f"/discover/{k}", with_watch_providers=provider, watch_region=region, sort_by="popularity.desc",
                         **{"vote_count.gte": 30}, page=page).get("results", [])
        return {"metas": _to_metas(res[:25], k)}
    return cached(f"svc-popular:{typ}:{provider}:{region}", 6 * 3600, build)


def toplist(typ, cid, aio):
    """A Top list stretched to 25 (as the Omni addon does for Netflix): today's order first, which is the
    service's own Top 10, then the titles that were in this list on recent days, the most recent days first.
    Every day's list is kept on the Pi (45 days), so a list that only gives 10 fills up over the following days."""
    def fetch():
        if aio:
            base = re.sub(r"/manifest\.json.*$", "", shared_settings().get("aio", ""))
            if not base:
                return []
        else:
            base = CFG["addon_upstream"].rstrip("/")
        return json.loads(http_get(f"{base}/catalog/{typ}/{urllib.parse.quote(cid)}.json", timeout=20)).get("metas", [])
    try:
        metas = [m for m in cached(f"top:{int(bool(aio))}:{typ}:{cid}", 1800, fetch) if m.get("id")]
    except Exception:
        metas = []
    key = f"{'aio' if aio else 'addon'}:{typ}:{cid}"
    today = date.today().isoformat()
    keepkeys = ("id", "type", "name", "poster", "background", "logo", "releaseInfo", "imdbRating", "description")
    with _tops_lock:
        try:
            db = json.loads(TOPS_PATH.read_text()) if TOPS_PATH.exists() else {}
        except Exception:
            db = {}
        days = db.get(key, {})
        if metas:
            days[today] = [{k: m[k] for k in keepkeys if m.get(k) is not None} for m in metas[:TOP_LEN]]
        for d in sorted(days)[:-45]:
            del days[d]
        db[key] = days
        try:
            TOPS_PATH.write_text(json.dumps(db))
        except Exception:
            pass
    out = metas[:TOP_LEN]
    seen = {m["id"] for m in out}
    for d in sorted(days, reverse=True):
        if len(out) >= TOP_LEN:
            break
        if d == today:
            continue
        for m in days[d]:
            if m["id"] not in seen and len(out) < TOP_LEN:
                out.append(m)
                seen.add(m["id"])
    return {"metas": out, "official": min(len(metas), 10)}


def _watchlist_ids():
    """Every title on your watchlist, page by page (Trakt hands it over in pages, so the newest additions were
    being missed), by IMDb id and also as tmdb:<id> (some lists name new releases that way)."""
    ids = set()
    for kind in ("movies", "shows"):
        for page in range(1, 21):
            got = _trakt(f"/sync/watchlist/{kind}?page={page}&limit=250") or []
            for it in got:
                x = (((it.get("movie") or it.get("show")) or {}).get("ids") or {})
                if x.get("imdb"):
                    ids.add(x["imdb"])
                if x.get("tmdb"):
                    ids.add(f"tmdb:{x['tmdb']}")
            if len(got) < 250:
                break
    return sorted(ids)


def watchlist():
    """What's on your Trakt watchlist (which your Watchlist rows come from): {"items": [imdb, ...]}."""
    if not all(trakt_creds()):
        return {"items": [], "error": "no Trakt login"}
    try:
        return {"items": cached("watchlist", 120, _watchlist_ids)}
    except Exception as e:
        return {"items": [], "error": str(e)}


def watchlist_set(body):
    """Add a film or show to your Trakt watchlist, or take it off. body: {"imdb", "type": movie|series, "add": true|false}"""
    imdb = str(body.get("imdb", ""))
    if not (imdb.startswith("tt") and imdb[2:].isdigit()):
        raise ValueError("imdb must look like tt1234567")
    if not all(trakt_creds()):
        raise RuntimeError("no Trakt login on lucapi")
    add = body.get("add", True) is not False
    item = {"ids": {"imdb": imdb}}
    payload = {"shows": [item]} if body.get("type") == "series" else {"movies": [item]}
    _trakt("/sync/watchlist" if add else "/sync/watchlist/remove", payload)
    with _cache_lock:
        _cache.pop("watchlist", None)
    print(f"[ember-feed] Trakt watchlist: {imdb} {'added' if add else 'removed'}", flush=True)
    return {"ok": True, "on": add}


def _watched_status():
    """What you've watched, for the badges on posters: {imdb: "done" | "partial"}.
    Films: done once finished. Shows: done when you've seen every aired episode, partial if you've started.
    From your Trakt history (Omni, Odin, everything) plus the Pi's own record."""
    out = {}
    with _db_lock:
        rows = db().execute("SELECT imdb, type, finished, percent FROM positions").fetchall()
    for imdb, typ, fin, pct in rows:
        if typ == "movie":
            if fin:
                out[imdb] = "done"
            elif pct >= 1:
                out.setdefault(imdb, "partial")
        else:
            out.setdefault(imdb, "partial")
    with _db_lock:
        db().execute("CREATE TABLE IF NOT EXISTS watched_all (imdb TEXT PRIMARY KEY, at INTEGER)")
        marked_all = dict(db().execute("SELECT imdb, at FROM watched_all").fetchall())
    for i in marked_all:
        out[i] = "done"
    if all(trakt_creds()):
        try:
            for it in _trakt("/sync/watched/movies"):
                i = ((it.get("movie") or {}).get("ids") or {}).get("imdb")
                if i:
                    out[i] = "done"
            for it in _trakt("/sync/watched/shows?extended=full"):
                show = it.get("show") or {}
                i = (show.get("ids") or {}).get("imdb")
                if not i:
                    continue
                seen = sum(len(se.get("episodes") or []) for se in (it.get("seasons") or []) if (se.get("number") or 0) > 0)
                aired = show.get("aired_episodes") or 0
                if aired and seen >= aired:
                    out[i] = "done"
                elif i in marked_all and time.time() - marked_all[i] < 6 * 3600:
                    out[i] = "done"  # just marked: Trakt may still be catching up
                else:
                    out[i] = "partial"
        except Exception as e:
            print(f"[ember-feed] watched list from Trakt failed: {e}", flush=True)
    return out


def watched_status():
    try:
        return {"items": cached("watched", 900, _watched_status)}
    except Exception as e:
        return {"items": {}, "error": str(e)}


# ---- loves: watched isn't the same as liked. A love (double-click the tick) is kept here and on Trakt (a 10/10
# rating), and steers the recommendation rows: titles like the ones you love move up, and a few new ones join.
LOVES_PATH = HERE / "loves.json"
_loves_lock = threading.Lock()


def _local_loves():
    try:
        return json.loads(LOVES_PATH.read_text()).get("items", []) if LOVES_PATH.exists() else []
    except Exception:
        return []


def loved_list():
    """Everything you love, most recent first: Ember's own, plus anything you rated 9 or 10 on Trakt."""
    items = {x["imdb"]: x for x in _local_loves()}
    try:
        def get():
            out = []
            for kind, typ in (("movies", "movie"), ("shows", "series")):
                for r in _trakt(f"/sync/ratings/{kind}/9,10"):
                    i = (((r.get("movie") or r.get("show")) or {}).get("ids") or {}).get("imdb")
                    if i:
                        out.append({"imdb": i, "type": typ, "at": r.get("rated_at", "")})
            return out
        for x in cached("trakt-loves", 900, get):
            items.setdefault(x["imdb"], x)
    except Exception:
        pass
    unloved = {x["imdb"] for x in _local_loves() if x.get("off")}
    return sorted([x for x in items.values() if x["imdb"] not in unloved and not x.get("off")],
                  key=lambda x: x.get("at", ""), reverse=True)


def loves():
    return {"items": [x["imdb"] for x in loved_list()]}


def set_love(body):
    imdb = str(body.get("imdb", ""))
    if not re.fullmatch(r"tt\d+", imdb):
        raise ValueError("imdb must look like tt1234567")
    typ = "series" if body.get("type") == "series" else "movie"
    on = body.get("on", True) is not False
    with _loves_lock:
        cur = [x for x in _local_loves() if x["imdb"] != imdb]
        cur.insert(0, {"imdb": imdb, "type": typ, "at": datetime.utcnow().isoformat() + "Z", **({} if on else {"off": True})})
        LOVES_PATH.write_text(json.dumps({"items": cur[:2000]}))
    try:   # on Trakt too: a 10, or the rating taken off
        kind = "shows" if typ == "series" else "movies"
        item = {"ids": {"imdb": imdb}}
        if on:
            item["rating"] = 10
        _trakt("/sync/ratings" if on else "/sync/ratings/remove", {kind: [item]})
    except Exception as e:
        print(f"[ember-feed] love on Trakt failed: {e}", flush=True)
    with _cache_lock:
        _cache.pop("trakt-loves", None)
    return {"on": on, "items": loves()["items"]}


def _love_boost(typ):
    """From what you love: how strongly each title is recommended alongside them (TMDB), and those titles."""
    mine = [x for x in loved_list() if x["type"] == typ][:25]
    if not mine:
        return {}, {}
    def build():
        score, found = {}, {}
        with concurrent.futures.ThreadPoolExecutor(6) as ex:
            lists = list(ex.map(lambda x: similar(typ, x["imdb"]).get("metas", []), mine))
        for n, metas in enumerate(lists):
            recent = 1.0 if n < 8 else 0.6          # the newest loves count most
            for rank, m in enumerate(metas[:20]):
                score[m["id"]] = score.get(m["id"], 0) + recent * (20 - rank) / 20
                found.setdefault(m["id"], m)
        return score, found
    return cached(f"loveboost:{typ}:" + ",".join(x["imdb"] for x in mine), 6 * 3600, build)


def love_rerank(metas, typ, new_only):
    """A recommendation row, steered by your loves: like-them titles move up; up to 8 new ones join (unwatched,
    and for the New ... For You rows, out in the last two years)."""
    try:
        score, found = _love_boost(typ)
    except Exception:
        return metas
    if not score:
        return metas
    try:
        seen = set(watched_status().get("items", {}).keys())
    except Exception:
        seen = set()
    loved = {x["imdb"] for x in loved_list()}
    have = {m.get("id") for m in metas}
    year = date.today().year
    extra = [m for i, m in sorted(found.items(), key=lambda kv: -score[kv[0]])
             if i not in have and i not in seen and i not in loved
             and (not new_only or (m.get("releaseInfo", "")[:4].isdigit() and int(m["releaseInfo"][:4]) >= year - 1))][:8]
    ranked = [(i - 8 * score.get(m.get("id"), 0), m) for i, m in enumerate(metas)]
    ranked += [(2 * k + 1.5, m) for k, m in enumerate(extra)]
    return [m for _, m in sorted(ranked, key=lambda x: x[0])]


def mark_watched(body):
    """Mark a film, or any episodes of a show (one, a season, the lot), as watched or not - for things you saw
    before Ember. Saved on the Pi (so Ember skips them) and in your Trakt history (so Omni, Odin and Up Next agree).
    body: {"imdb": "tt..", "type": "movie"|"series", "episodes": [[season, episode], ...], "watched": true|false,
           "all": true when it's the whole show (Trakt then marks every episode on its own list)}"""
    imdb = str(body.get("imdb", ""))
    if not (imdb.startswith("tt") and imdb[2:].isdigit()):
        raise ValueError("imdb must look like tt1234567")
    typ = "series" if body.get("type") == "series" else "movie"
    watched = body.get("watched", True) is not False
    whole = bool(body.get("all"))
    eps = []
    if typ == "series":
        for pair in (body.get("episodes") or [])[:3000]:
            s, e = int(pair[0]), int(pair[1])
            if s > 0 and e > 0:
                eps.append((s, e))
        if not eps:
            raise ValueError("no episodes given")
    now = int(time.time())
    keys = [_key(imdb, typ, s, e) for s, e in eps] if typ == "series" else [_key(imdb, "movie", None, None)]
    if watched:
        for k, se in zip(keys, eps or [(None, None)]):
            old = _get(k) or {}
            _upsert({"key": k, "imdb": imdb, "type": typ, "season": se[0], "episode": se[1],
                     "position": old.get("duration") or old.get("position") or 0, "duration": old.get("duration"),
                     "percent": 100.0, "updated": now, "device": "Marked as watched", "source": "ember",
                     "finished": 1, "trakt_watched": 1, "episode_title": old.get("episode_title") or ""})
    else:
        with _db_lock:
            db().executemany("DELETE FROM positions WHERE key=?", [(k,) for k in keys])
            db().commit()
    with _db_lock:
        db().execute("CREATE TABLE IF NOT EXISTS watched_all (imdb TEXT PRIMARY KEY, at INTEGER)")
        if typ == "series" and whole and watched:
            db().execute("INSERT OR REPLACE INTO watched_all VALUES (?, ?)", (imdb, now))
        elif typ == "series" and (not watched or not whole):
            db().execute("DELETE FROM watched_all WHERE imdb=?", (imdb,))
        db().commit()
    with _cache_lock:
        _cache.pop("progress", None)
        _cache.pop("next:" + imdb, None)
        _cache.pop("watched", None)

    def to_trakt():
        try:
            if typ == "series" and whole:
                payload = {"shows": [{"ids": {"imdb": imdb}}]}  # the whole show, by Trakt's own episode list
            elif typ == "series":
                seasons = {}
                for s, e in eps:
                    seasons.setdefault(s, []).append({"number": e})
                item = {"ids": {"imdb": imdb}, "seasons": [{"number": s, "episodes": v} for s, v in sorted(seasons.items())]}
                payload = {"shows": [item]}
            else:
                payload = {"movies": [{"ids": {"imdb": imdb}}]}
            _trakt("/sync/history" if watched else "/sync/history/remove", payload)
            with _cache_lock:
                _cache.pop("watched", None)  # look again now Trakt has it
            print(f"[ember-feed] Trakt: {imdb} {'whole show' if whole else str(len(keys)) + ' item(s)'} marked {'watched' if watched else 'unwatched'}", flush=True)
        except Exception as e:
            print(f"[ember-feed] Trakt mark {'watched' if watched else 'unwatched'} failed: {e}", flush=True)
    if all(trakt_creds()):
        threading.Thread(target=to_trakt, daemon=True).start()
    return {"ok": True, "watched": watched, "count": len(keys)}


def _progress():
    """Where you are in each title, newest first, keyed by IMDb id: the most recent unfinished position on any device.
    Ember only: part-way points that came in from Trakt are left out (Ember still logs everything to Trakt)."""
    with _db_lock:
        rows = [_row(r) for r in db().execute(
            "SELECT * FROM positions WHERE source='ember' ORDER BY updated DESC").fetchall()]
    gone = _dismissed()
    # the furthest episode of each show you've finished, on any device: a part-way episode before it is left behind
    # (you've moved on), so Continue watching shows the next episode instead of resuming an old one
    furthest = {}
    for r in rows:
        if r["type"] == "series" and r["finished"] and r["season"] is not None:
            se = (r["season"], r["episode"] or 0)
            if se > furthest.get(r["imdb"], (-1, -1)):
                furthest[r["imdb"]] = se
    out, done = {}, set()
    for r in rows:
        if r["imdb"] in out or r["imdb"] in done:
            continue
        if gone.get(r["imdb"], 0) >= r["updated"]:
            continue  # you removed it; it comes back if you watch it again
        if (r["type"] == "series" and not r["finished"] and r["season"] is not None
                and (r["season"], r["episode"] or 0) < furthest.get(r["imdb"], (-1, -1))):
            continue
        if r["finished"]:
            # the latest thing for this title is finished: nothing to resume (the continue row shows the next episode)
            done.add(r["imdb"])
            continue
        # watched properly: at least 3 minutes, or 5% (a stream opened by mistake, or one that wouldn't play, isn't
        # somewhere you are)
        if r["position"] < 180 and r["percent"] < 5:
            continue
        item = {"type": r["type"], "progress": r["percent"], "position": round(r["position"]),
                "duration": round(r["duration"]) if r["duration"] else None,
                "runtime": round(r["duration"] / 60) if r["duration"] else None,
                "device": r["device"], "source": r["source"], "traktWatched": bool(r["trakt_watched"]),
                "pausedAt": datetime.fromtimestamp(r["updated"], TZ).isoformat(),
                "ago": _ago(r["updated"])}
        if r["type"] == "series":
            item.update(season=r["season"], episode=r["episode"], episodeTitle=r["episode_title"] or "")
        out[r["imdb"]] = item
    return out


def _next_after(imdb, season, episode):
    """The episode after this one, if it's out: from TMDB's season lists (not Trakt). {} when there isn't one yet."""
    def build():
        f = _tmdb(f"/find/{imdb}", external_source="imdb_id").get("tv_results") or []
        if not f:
            return {}
        tv = f[0]["id"]
        today = datetime.now(TZ).date().isoformat()
        for s, e in ((season, episode + 1), (season + 1, 1)):
            try:
                eps = _tmdb(f"/tv/{tv}/season/{s}").get("episodes", [])
            except urllib.error.HTTPError as x:
                if x.code == 404:   # no such season (yet)
                    continue
                raise               # TMDB having a moment: not cached, asked again next time
            ep = next((x for x in eps if x.get("episode_number") == e), None)
            if ep and ep.get("air_date") and ep["air_date"] <= today:
                return {"season": s, "episode": e, "episodeTitle": ep.get("name") or ""}
        return {}
    return cached(f"next-after:{imdb}:{season}:{episode}", 12 * 3600, build)


_next_good = {}


def up_next():
    """Shows whose latest episode in Ember is finished, with the next one that's out: Continue watching's 'Next'
    cards, worked out from what you watched in Ember itself, so they don't depend on Trakt or the addon's list."""
    def build():
        # only what you've been watching in Ember lately (as Netflix or Omni would): not your older Trakt history
        cutoff = time.time() - 30 * 86400
        with _db_lock:
            rows = [_row(r) for r in db().execute(
                "SELECT * FROM positions WHERE type='series' AND source='ember' AND updated>? ORDER BY updated DESC",
                (cutoff,)).fetchall()]
        gone = _dismissed()
        furthest = {}
        for r in rows:
            if r["finished"] and r["season"] is not None:
                furthest[r["imdb"]] = max(furthest.get(r["imdb"], (-1, -1)), (r["season"], r["episode"] or 0))
        latest = {}
        for r in rows:   # a part-way episode before the furthest one you've finished doesn't count (you've moved on)
            if not r["finished"] and r["season"] is not None and (r["season"], r["episode"] or 0) < furthest.get(r["imdb"], (-1, -1)):
                continue
            # a few seconds of the next episode (it started by itself, or you opened it and went) isn't watching it:
            # Continue watching leaves those out, so the show stays as 'Next' rather than vanishing from both lists
            if not r["finished"] and r["position"] < 180 and r["percent"] < 5:
                continue
            latest.setdefault(r["imdb"], r)
        out = []
        for imdb, r in latest.items():
            if not r["finished"] or r["season"] is None or gone.get(imdb, 0) >= r["updated"]:
                continue
            if len(out) >= 20:
                break
            key = (imdb, int(r["season"]), int(r["episode"] or 0))
            try:
                n = _next_after(*key)
                _next_good[key] = n
            except Exception as e:   # couldn't ask TMDB just now: use the last answer rather than dropping the show
                print(f"[ember-feed] next episode lookup failed for {imdb}: {e}", flush=True)
                n = _next_good.get(key, {})
            if n:
                out.append(dict(n, imdb=imdb, updated=r["updated"]))
        return out
    try:
        return cached("up-next", 300, build)
    except Exception as e:
        print(f"[ember-feed] up next failed: {e}", flush=True)
        return []


def progress():
    try:
        return {"items": cached("progress", 30, _progress)}
    except Exception as e:
        return {"items": {}, "error": str(e)}


def title_positions(imdb):
    """Every episode (or the film) of one title: for the episode list on a title page."""
    with _db_lock:
        rows = [_row(r) for r in db().execute(
            "SELECT * FROM positions WHERE imdb=? ORDER BY season, episode", (imdb,)).fetchall()]
    return {"imdb": imdb, "positions": [
        {"season": r["season"], "episode": r["episode"], "position": round(r["position"]),
         "duration": round(r["duration"]) if r["duration"] else None, "percent": r["percent"],
         "finished": bool(r["finished"]), "device": r["device"], "ago": _ago(r["updated"])} for r in rows]}


def next_episode(imdb):
    """The next episode of a show you're watching (when you're not part-way through one): from what you finished in
    Ember (Trakt only for a show Ember has never seen)."""
    own = next((u for u in up_next() if u["imdb"] == imdb), None)
    if own:
        return {"season": own["season"], "episode": own["episode"], "episodeTitle": own["episodeTitle"]}
    with _db_lock:
        last = db().execute("SELECT season, episode FROM positions WHERE imdb=? AND source='ember' AND finished=1 "
                            "AND season IS NOT NULL ORDER BY season DESC, episode DESC LIMIT 1", (imdb,)).fetchone()
    if last:   # the episode after the furthest you've finished in Ember, however long ago
        return _next_after(imdb, int(last[0]), int(last[1] or 0)) or {}
    def _n():
        p = _trakt(f"/shows/{imdb}/progress/watched?hidden=false&specials=false")
        # the episode after the last one you watched (Trakt's own "next" is the earliest gap, which can be a
        # season you skipped years ago)
        le = p.get("last_episode") or {}
        if le.get("season") and le.get("number"):
            after = _next_after(imdb, int(le["season"]), int(le["number"]))
            if after:
                return after
        ne = p.get("next_episode") or {}
        if not ne:
            return {}
        return {"season": ne.get("season"), "episode": ne.get("number"), "episodeTitle": ne.get("title") or ""}
    try:
        return cached("next:" + imdb, 600, _n)
    except Exception as e:
        return {"error": str(e)}

# ------------------------------------------------------------------ alerts: calendar and reminder pop-ups on the TV


def _reminders():
    """Apple Reminders that are due, over iCloud CalDAV. Off unless config.json has
    "reminders": {"username": "you@icloud.com", "app_password": "xxxx-xxxx-xxxx-xxxx"}  (an app-specific password)."""
    r = CFG.get("reminders", {})
    if not r.get("username") or not r.get("app_password"):
        return []
    import caldav
    client = caldav.DAVClient(url=r.get("url", "https://caldav.icloud.com"),
                              username=r["username"], password=r["app_password"])
    wanted = [x.lower() for x in r.get("lists", [])]
    out = []
    for cal in client.principal().calendars():
        try:
            if "VTODO" not in (cal.get_supported_components() or []):
                continue
        except Exception:
            pass
        name = str(cal.name or "")
        if wanted and name.lower() not in wanted:
            continue
        try:
            todos = cal.todos(include_completed=False)
        except Exception:
            continue
        for t in todos:
            comp = t.icalendar_component
            due = comp.get("DUE")
            if not due:
                continue
            d = due.dt
            if not isinstance(d, datetime):
                d = datetime.combine(d, datetime.min.time(), TZ).replace(hour=r.get("all_day_hour", 9))
            elif d.tzinfo is None:
                d = d.replace(tzinfo=TZ)
            out.append({"title": str(comp.get("SUMMARY", "")).strip() or "Reminder",
                        "due": d.astimezone(TZ).isoformat(), "list": name})
    return out


def alerts():
    """Pop-ups for everything with a time: 12 hours before, 1 hour before, then 30 minutes before, each more urgent.
    A shift starting before midday gets its first pop-up 9 hours before instead, saying when you need to be up
    (1 hour before the shift). Each stage carries the window it's valid for, so if the TV was off when it was due
    it still shows when the TV comes on - until the next stage takes over."""
    a = CFG.get("alerts", {})
    stages = a.get("stages_minutes", [720, 60, 30])
    early_first = a.get("early_shift_first_minutes", 540)
    wake_before = a.get("wake_minutes_before_shift", 60)
    early_before_hour = a.get("early_shift_before_hour", 12)
    now = datetime.now(TZ)
    horizon = now + timedelta(minutes=70)

    items = []
    for e in cached("events", 300, _fetch_events):
        if not e.get("allDay"):
            items.append(("cal", e["title"], datetime.fromisoformat(e["start"]), bool(e.get("shift")),
                          (e.get("location") or "").splitlines()[0][:40] if e.get("location") else ""))
    try:
        for r in cached("reminders", 300, _reminders):
            items.append(("rem", r["title"], datetime.fromisoformat(r["due"]), False, ""))
    except Exception:
        pass

    out = []
    for kind, title, start, shift, where in items:
        if start <= now:
            continue
        early = shift and start.hour < early_before_hour
        mins = sorted([early_first] + [m for m in stages if m < early_first] if early else stages, reverse=True)
        times = [start - timedelta(minutes=m) for m in mins]
        for i, (m, at) in enumerate(zip(mins, times)):
            until = times[i + 1] if i + 1 < len(times) else start
            if until <= now or at > horizon:
                continue
            item = {"id": f"{kind}|{title}|{start.isoformat()}|{m}", "at": at.isoformat(), "until": until.isoformat(),
                    "start": start.isoformat(), "title": title, "where": where, "kind": kind,
                    "shift": shift, "level": min(3, i + 1)}  # 1 calm, 2 firmer, 3 urgent
            if early and i == 0:
                item["wake"] = (start - timedelta(minutes=wake_before)).isoformat()
            out.append(item)
    # New episodes of your shows, once, when they come out (or when the TV next comes on that day).
    try:
        for ep in upcoming(days=2, back=1)["episodes"]:
            at = datetime.fromisoformat(ep["airs"])
            until = at + timedelta(hours=14)
            if until <= now or at > horizon:
                continue
            out.append({"id": f"ep|{ep['imdb']}|{ep['season']}|{ep['episode']}", "at": at.isoformat(), "until": until.isoformat(),
                        "start": at.isoformat(), "title": f"New episode out: {ep['show']} S{ep['season']} E{ep['episode']}"
                        + (f" \u00b7 {ep['title']}" if ep.get("title") else ""), "where": "", "kind": "ep", "shift": False, "level": 1})
    except Exception as e:
        print(f"[ember-feed] episode alerts skipped: {e}", flush=True)
    out.sort(key=lambda x: x["at"])
    return {"now": now.isoformat(), "alerts": out}


# ------------------------------------------------------------------ the stream picker
# Scores every stream AIOStreams offers, tests the best few (does the link answer, how fast does it come in,
# is that comfortably faster than the file needs), and returns them best first. Players play the first one and,
# if it errors or stalls, tell us (/pick/failed) and move on to the next.

import re
import concurrent.futures

PICK = CFG.get("picker", {})
_RES = [(re.compile(r"\b(2160p|4k|uhd)\b", re.I), 2160), (re.compile(r"\b1440p\b", re.I), 1440),
        (re.compile(r"\b1080p\b", re.I), 1080), (re.compile(r"\b720p\b", re.I), 720), (re.compile(r"\b(480p|576p|sd)\b", re.I), 480)]
_BAD = re.compile(r"\b(cam|camrip|hdcam|ts|telesync|hdts|tc|telecine|scr|screener|dvdscr|workprint)\b", re.I)
_SIZE = re.compile(r"(\d+(?:\.\d+)?)\s?(GB|GiB|MB|MiB)\b", re.I)


def _fingerprint(text):
    """The release group (the bit after the last dash in a release name), used to remember which ones let you down."""
    for line in str(text).lower().split("\n"):
        line = re.sub(r"\.(mkv|mp4|avi|m2ts)$", "", line.strip())
        if "." in line or " " not in line:
            m = re.search(r"-([a-z0-9]{2,15})$", line)
            if m and not re.fullmatch(r"\d+|dl|web|hd|sd", m.group(1)):
                return m.group(1)
    return ""


def _failures():
    with _db_lock:
        db().execute("CREATE TABLE IF NOT EXISTS stream_failures (fp TEXT PRIMARY KEY, n INTEGER, last INTEGER)")
        rows = db().execute("SELECT fp, n, last FROM stream_failures").fetchall()
    week = time.time() - 14 * 86400
    return {fp: n for fp, n, last in rows if last > week}


def stream_failed(body):
    fp = _fingerprint(str(body.get("text", "")))
    if not fp:
        return {"ok": False}
    with _db_lock:
        db().execute("CREATE TABLE IF NOT EXISTS stream_failures (fp TEXT PRIMARY KEY, n INTEGER, last INTEGER)")
        db().execute("INSERT INTO stream_failures VALUES (?, 1, ?) ON CONFLICT(fp) DO UPDATE SET n = n + 1, last = excluded.last",
                     (fp, int(time.time())))
        db().commit()
    print(f"[ember-feed] stream failed: {fp} ({body.get('why', '')})", flush=True)
    return {"ok": True, "fingerprint": fp}


def _score(s, want_res, runtime_min, passthrough, fails, dv=True):
    text = f"{s.get('name', '')}\n{s.get('title') or s.get('description') or ''}\n{(s.get('behaviorHints') or {}).get('filename', '')}"
    why, score = [], 0.0
    if _BAD.search(text):
        return -1e9, ["cam / screener"], text, None
    res = next((r for rx, r in _RES if rx.search(text)), 0)
    if not res and re.search(r"\bHD\b", text):
        res = 1080
    # Resolution: as close to what you want as possible, never above it.
    if res > want_res:
        score -= 400; why.append(f"{res}p is above your {want_res}p limit")
    elif res:
        score += {2160: 300, 1440: 240, 1080: 220, 720: 120, 480: 30}.get(res, 0) - (0 if res == want_res else 40)
    cached = bool(re.search(r"⚡|\[(AD|RD|PM|TB|DL|ED|OC)\+?\]|\bcached\b", text, re.I))
    if cached:
        score += 500; why.append("cached")
    elif re.search(r"⏳|\[(AD|RD|PM|TB|DL)\s*download\]|uncached|\bp2p\b", text, re.I):
        score -= 600; why.append("not cached")
    if re.search(r"\b(dv|dovi|dolby ?vision)\b", text, re.I):
        # players that can't send Dolby Vision to the TV (Apple TV, PC: mpv) only ever show its HDR10 picture, and
        # Dolby Vision files have been the glitchy ones there, so a plain HDR10 copy is preferred; a DV copy still
        # beats SDR
        score += 40 if dv else 5; why.append("Dolby Vision")
    elif re.search(r"\bhdr", text, re.I):
        score += 35; why.append("HDR")
    if re.search(r"\batmos\b", text, re.I):
        score += 30
    if re.search(r"\b(ddp|dd\+|e-?ac-?3)", text, re.I):
        score += 20
    if re.search(r"true ?hd|dts", text, re.I) and not passthrough:
        score -= 10  # fine on PC, decoded on the Chromecast
    if re.search(r"\b(english|eng)\b|🇬🇧|🇺🇸", text, re.I):
        score += 25
    elif re.search(r"\b(italian|spanish|french|german|portuguese|russian|hindi|latino)\b", text, re.I) and not re.search(r"\b(multi|dual)\b", text, re.I):
        score -= 120; why.append("not English")
    if re.search(r"\bremux\b", text, re.I):
        # the untouched disc (60-80 GB, peaks well over 100 Mbit/s): too much for a 5G line in the evening, and
        # a good 4K encode looks nearly the same; still chosen when nothing else is there
        score -= 150; why.append("remux (huge)")
    m = _SIZE.search(text)
    size_gb = (float(m.group(1)) / (1024 if m.group(2).upper().startswith("M") else 1)) if m else None
    need = None
    if size_gb and runtime_min:
        need = size_gb * 8 * 1024 / (runtime_min * 60)  # average Mbit/s the file needs
        if need > PICK.get("max_mbps", 40):   # average; peaks run about twice this
            score -= 200; why.append(f"very heavy ({need:.0f} Mbit/s)")
    f = fails.get(_fingerprint(text), 0)
    if f:
        score -= 150 * f; why.append(f"failed {f}x recently")
    return score, why, text, need


def _size_of(text):
    """The file size a stream says it is ("4.2 GB"), in bytes, or None."""
    m = re.search(r"(\d+(?:\.\d+)?)\s?(GB|GiB|MB|MiB)\b", text or "", re.I)
    if not m:
        return None
    return float(m.group(1)) * (1024 ** 3 if m.group(2).upper().startswith("G") else 1024 ** 2)


def _service(text):
    """Which debrid service a stream comes through (AIOStreams tags them [AD+], [RD+]... or by name)."""
    m = re.search(r"\[?\b(AD|RD|TB|PM|DL|ED|OC|PK|EN|SR|PP)\s?(?:\+|⚡|☁|\])", text or "")
    if m:
        return m.group(1)
    for code, name in (("AD", "alldebrid"), ("RD", "real-?debrid"), ("TB", "torbox"), ("PM", "premiumize"),
                       ("DL", "debrid-?link"), ("ED", "easydebrid"), ("OC", "offcloud")):
        if re.search(name, text or "", re.I):
            return code
    return ""


def _probe(url, timeout=6.0, want_bytes=6 * 1024 * 1024, max_s=2.5, expect=None):
    """Asks for the start of the file and times it. Returns ok, time to first byte, Mbit/s.
    Also catches the short "this file is unavailable" videos services send instead of the film: a file of a few MB,
    or one far smaller than the stream said it was, or one served from an error page."""
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers={"Range": f"bytes=0-{want_bytes - 1}", "User-Agent": "ember-feed/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status not in (200, 206):
                return {"ok": False, "why": f"HTTP {r.status}"}
            total = None
            cr = r.headers.get("Content-Range", "")
            if "/" in cr and cr.rsplit("/", 1)[1].strip().isdigit():
                total = int(cr.rsplit("/", 1)[1])
            elif r.status == 200 and (r.headers.get("Content-Length") or "").isdigit():
                total = int(r.headers["Content-Length"])
            final = (r.geturl() or "").lower()
            if re.search(r"/(static|errors?|unavailable|placeholder)/|\b(error|unavailable|not[-_]?cached|failed)\.(mp4|mkv|webm)", final):
                return {"ok": False, "why": "unavailable (the service sent its error video)"}
            if total is not None and (total < 40 * 1024 * 1024 or (expect and total < expect * 0.2)):
                return {"ok": False, "why": f"unavailable (only {round(total / 1048576)} MB: the service's error video)"}
            first = r.read(65536)
            ttfb = time.time() - t0
            got, t1 = len(first), time.time()
            while got < want_bytes and time.time() - t1 < max_s:
                chunk = r.read(262144)
                if not chunk:
                    break
                got += len(chunk)
            secs = max(0.05, time.time() - t1)
            ctype = r.headers.get("Content-Type", "")
        if got < 32768 or "text/html" in ctype:
            return {"ok": False, "why": "not a video"}
        return {"ok": True, "ttfb_ms": round(ttfb * 1000), "mbps": round((got - len(first)) * 8 / secs / 1e6, 1)}
    except Exception as e:
        return {"ok": False, "why": type(e).__name__}


def pick(typ, sid, aio, want="4k", runtime_min=None, passthrough=False, dv=True, probe_top=4):
    aio = (aio or CFG.get("aiostreams_url", "")).strip()
    if not aio:
        raise ValueError("no AIOStreams link (pass ?aio= or set aiostreams_url in config.json)")
    base = re.sub(r"/manifest\.json.*$", "", aio)
    streams = [s for s in json.loads(http_get(f"{base}/stream/{typ}/{sid}.json", timeout=40)).get("streams", []) if s.get("url")]
    want_res = 2160 if str(want).lower() in ("4k", "2160", "2160p") else int(re.sub(r"\D", "", str(want)) or 1080)
    fails = _failures()
    scored = []
    for i, s in enumerate(streams):
        sc, why, text, need = _score(s, want_res, runtime_min, passthrough, fails, dv)
        sc -= i * 0.5  # keep AIOStreams' own order as the tie-break
        scored.append({"i": i, "score": round(sc, 1), "why": why, "need_mbps": round(need, 1) if need else None, "url": s["url"],
                       "name": s.get("name", ""), "title": s.get("title") or s.get("description") or "",
                       "filename": (s.get("behaviorHints") or {}).get("filename", ""), "hints": s.get("behaviorHints") or {}})
    scored.sort(key=lambda x: -x["score"])
    for x in scored:
        x["service"] = _service(f"{x['name']}\n{x['title']}")
    usable = [x for x in scored if x["score"] > -1e8]
    top = usable[:probe_top]
    # and the best from each other service too, so one service being down can't sink the whole pick
    for svc in {x["service"] for x in usable} - {x["service"] for x in top}:
        best = next((x for x in usable if x["service"] == svc), None)
        if best and len(top) < probe_top + 3:
            top.append(best)
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(top))) as ex:
        for x, pr in zip(top, ex.map(lambda x: _probe(x["url"], expect=_size_of(f"{x['name']} {x['title']}")), top)):
            x["probe"] = pr
    down = {x["service"] for x in top if x.get("probe") and not x["probe"]["ok"]} - {x["service"] for x in top if x.get("probe", {}).get("ok")}
    # Best = highest score that answered and comes in comfortably faster than it plays.
    def verdict(x):
        pr = x.get("probe")
        if not pr:
            return 2.5 if x["service"] in down else 1  # untested: after the tested ones (last if its service failed every test)
        if not pr["ok"]:
            return 3
        if x["need_mbps"] and pr["mbps"] < x["need_mbps"] * 1.3:
            x["why"].append(f"line too slow for it ({pr['mbps']} vs {x['need_mbps']} Mbit/s)")
            return 2
        return 0
    ranked = sorted(scored, key=lambda x: (verdict(x), -x["score"]))
    ranked = [x for x in ranked if x["score"] > -1e8]
    print(f"[ember-feed] pick {typ} {sid}: {len(streams)} streams, best: {ranked[0]['filename'] or ranked[0]['title'][:60] if ranked else 'none'}", flush=True)
    return {"count": len(streams), "ranked": ranked[:60]}   # all of them (AIOStreams decides how many; was cut at 12)


# ------------------------------------------------------------------ new episodes (Trakt calendar)


def _calendar(start, days):
    return _trakt(f"/calendars/my/shows/{start}/{days}?extended=full")


def upcoming(days=7, back=1):
    """Episodes of shows you watch, from `back` days ago to `days` ahead: for the 'Out this week' row and alerts."""
    start = (datetime.now(TZ) - timedelta(days=back)).strftime("%Y-%m-%d")
    raw = cached(f"cal:{start}:{days + back}", 1800, lambda: _calendar(start, days + back))
    eps = []
    for it in raw or []:
        show, ep = it.get("show", {}), it.get("episode", {})
        imdb = (show.get("ids") or {}).get("imdb")
        if not imdb or not it.get("first_aired"):
            continue
        airs = datetime.fromisoformat(it["first_aired"].replace("Z", "+00:00")).astimezone(TZ)
        eps.append({"imdb": imdb, "show": show.get("title", ""), "season": ep.get("season"), "episode": ep.get("number"),
                    "title": ep.get("title") or "", "airs": airs.isoformat(), "day": airs.strftime("%a %-d %b"),
                    "time": airs.strftime("%H:%M"), "out": airs <= datetime.now(TZ)})
    eps.sort(key=lambda e: e["airs"])
    return {"episodes": eps}

# ------------------------------------------------------------------ your year in watching (Trakt history)


def _history(start_iso, end_iso):
    out, page = [], 1
    while page <= 40:
        batch = _trakt(f"/sync/history?start_at={start_iso}&end_at={end_iso}&extended=full&limit=250&page={page}")
        if not batch:
            break
        out += batch
        if len(batch) < 250:
            break
        page += 1
    return out


def _title_of(imdb, typ):
    """An IMDb id's name (and a film's year), from TMDB. Remembered for a month."""
    def get():
        f = _tmdb(f"/find/{imdb}", external_source="imdb_id")
        res = (f.get("tv_results") if typ == "series" else f.get("movie_results")) or f.get("movie_results") or f.get("tv_results") or []
        if not res:
            return {"title": imdb, "year": None}
        r = res[0]
        d = r.get("release_date") or r.get("first_air_date") or ""
        return {"title": r.get("title") or r.get("name") or imdb, "year": int(d[:4]) if d[:4].isdigit() else None}
    try:
        return cached(f"title-of:{imdb}", 30 * 86400, get)
    except Exception:
        return {"title": imdb, "year": None}


def wrapped(year=None):
    """Your year in watching, from what you watched in Ember itself (PC, TV and Apple TV) - not Trakt or Omni."""
    year = int(year or datetime.now(TZ).year)

    def build():
        lo = int(datetime(year, 1, 1, tzinfo=TZ).timestamp())
        hi = int(datetime(year + 1, 1, 1, tzinfo=TZ).timestamp())
        with _db_lock:
            logs = db().execute("SELECT bucket, imdb, type, device, seconds FROM watch_log WHERE bucket>=? AND bucket<?", (lo, hi)).fetchall()
            starts = db().execute("SELECT ts FROM starts WHERE ts>=? AND ts<?", (lo, hi)).fetchall()
            plays = db().execute("SELECT ts, imdb, type FROM plays WHERE ts>=? AND ts<?", (lo, hi)).fetchall()
        secs, days, devices = 0.0, {}, {}
        shows, films = {}, {}
        for bucket, imdb, typ, dev, sec in logs:
            secs += sec
            d = datetime.fromtimestamp(bucket, TZ).strftime("%Y-%m-%d")
            days[d] = days.get(d, 0) + sec
            devices[dev or "Ember"] = devices.get(dev or "Ember", 0) + sec
            if typ == "series":
                shows.setdefault(imdb, {"imdb": imdb, "episodes": 0, "minutes": 0})["minutes"] += sec / 60
            else:
                films.setdefault(imdb, {"imdb": imdb, "plays": 0, "minutes": 0})["minutes"] += sec / 60
        for ts, imdb, typ in plays:
            if typ == "series":
                shows.setdefault(imdb, {"imdb": imdb, "episodes": 0, "minutes": 0})["episodes"] += 1
            else:
                films.setdefault(imdb, {"imdb": imdb, "plays": 0, "minutes": 0})["plays"] += 1
        hours, weekdays = [0] * 24, [0] * 7
        for (ts,) in starts:
            t = datetime.fromtimestamp(ts, TZ)
            hours[t.hour] += 1
            weekdays[t.weekday()] += 1
        top_shows = sorted(shows.values(), key=lambda x: -x["minutes"])[:10]
        top_films = sorted([f for f in films.values() if f["plays"]], key=lambda x: (-x["plays"], -x["minutes"]))[:10]
        with concurrent.futures.ThreadPoolExecutor(8) as ex:
            names = dict(zip([x["imdb"] for x in top_shows] + [x["imdb"] for x in top_films],
                             ex.map(lambda a: _title_of(*a), [(x["imdb"], "series") for x in top_shows] + [(x["imdb"], "movie") for x in top_films])))
        for x in top_shows:
            x["title"] = names[x["imdb"]]["title"]; x["minutes"] = round(x["minutes"])
        for x in top_films:
            x["title"] = names[x["imdb"]]["title"]; x["year"] = names[x["imdb"]]["year"]; x["minutes"] = round(x["minutes"])
        mins = secs / 60
        dnames = ["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"]
        top_day = max(days.items(), key=lambda x: x[1]) if days else None
        return {
            "year": year, "source": "ember", "plays": len(plays), "hours": round(mins / 60), "days": round(mins / 1440, 1),
            "episodes": sum(1 for p in plays if p[2] == "series"), "films": sum(1 for p in plays if p[2] != "series"),
            "topShows": top_shows, "topFilms": top_films,
            "rewatched": [f for f in top_films if f["plays"] > 1][:5],
            "busiestDay": {"date": top_day[0], "hours": round(top_day[1] / 3600, 1)} if top_day else None,
            "favouriteNight": dnames[max(range(7), key=lambda d: weekdays[d])] if starts else None,
            "favouriteHour": max(range(24), key=lambda h: hours[h]) if starts else None,
            "byHour": hours, "byWeekday": weekdays,
            "byMonth": [round(sum(m for d, m in days.items() if int(d[5:7]) == mo) / 3600) for mo in range(1, 13)],
            "byDevice": {k: round(v / 3600, 1) for k, v in sorted(devices.items(), key=lambda x: -x[1])},
            "devices": [{"name": k, "hours": round(v / 3600, 1)} for k, v in sorted(devices.items(), key=lambda x: -x[1]) if v >= 360],
        }
    return cached(f"wrapped:{year}", 600, build)

# ------------------------------------------------------------------ "What shall we watch?" swipe match
# The TV or PC starts a session and shows a QR code; phones open /m/<code>, swipe the same deck, and anything
# everyone liked is a match. Sessions live in memory for 3 hours.

_matches = {}
_match_lock = threading.Lock()


def _deck():
    cards, seen = [], set()
    try:
        man = json.loads(http_get(CFG["addon_upstream"].rstrip("/") + "/manifest.json", timeout=15))
        cats = [c for c in man.get("catalogs", []) if not any(x.get("isRequired") for x in c.get("extra", []))]
        # recommendations first, then the top lists
        cats.sort(key=lambda c: 0 if re.search(r"for you|recommend", c.get("name", ""), re.I) else 1)
        for c in cats[:12]:
            try:
                metas = json.loads(http_get(f"{CFG['addon_upstream'].rstrip('/')}/catalog/{c['type']}/{c['id']}.json", timeout=15)).get("metas", [])
            except Exception:
                continue
            for m in metas[:20]:
                if m.get("id") in seen or not str(m.get("id", "")).startswith("tt"):
                    continue
                seen.add(m["id"])
                cards.append({"id": m["id"], "type": m.get("type") or c["type"], "name": m.get("name", ""),
                              "poster": m.get("poster") or f"https://images.metahub.space/poster/medium/{m['id']}/img",
                              "year": m.get("releaseInfo") or m.get("year") or "", "rating": m.get("imdbRating") or "",
                              "genres": (m.get("genres") or [])[:3], "description": (m.get("description") or "")[:240]})
    except Exception as e:
        print(f"[ember-feed] match deck failed: {e}", flush=True)
    random.shuffle(cards)
    films = [c for c in cards if c["type"] == "movie"][:50]
    series = [c for c in cards if c["type"] == "series"][:50]
    return films + series


def match_new(body):
    code = "".join(random.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(4))
    with _match_lock:
        for k in [k for k, v in _matches.items() if time.time() - v["created"] > 3 * 3600]:
            del _matches[k]
        _matches[code] = {"code": code, "created": time.time(), "deck": _deck(), "people": {}, "votes": {},
                          "kind": body.get("kind", "any")}
    return match_state(code)


def match_kind(code):
    with _match_lock:
        m = _matches.get(code.upper())
        return {"kind": m["kind"], "chooser": m.get("chooser", "")} if m else {"error": "no such session"}


def match_state(code):
    with _match_lock:
        m = _matches.get(code.upper())
        if not m:
            return {"error": "no such session"}
        people = list(m["people"].values())
        liked = {}
        for (pid, cid), v in m["votes"].items():
            if v:
                liked.setdefault(cid, set()).add(pid)
        need = set(m["people"].keys())
        matches = [c for c in m["deck"] if need and len(need) >= 2 and need <= liked.get(c["id"], set())]
        done = {pid: sum(1 for (p, _c) in m["votes"] if p == pid) for pid in m["people"]}
        deck = [c for c in m["deck"] if m["kind"] == "any" or c["type"] == m["kind"]]
        return {"code": m["code"], "kind": m["kind"], "people": [{"name": p["name"], "swiped": done.get(p["id"], 0)} for p in people],
                "deckSize": len(deck), "matches": [c for c in matches if m["kind"] == "any" or c["type"] == m["kind"]]}


def match_join(code, body):
    with _match_lock:
        m = _matches.get(code.upper())
        if not m:
            return {"error": "no such session"}
        pid = body.get("id") or "".join(random.choice("abcdef0123456789") for _ in range(10))
        m["people"][pid] = {"id": pid, "name": str(body.get("name", "Someone"))[:20] or "Someone"}
        # the first person to choose Films or Series decides for everyone
        if m["kind"] == "any" and body.get("kind") in ("movie", "series"):
            m["kind"] = body["kind"]
            m["chooser"] = m["people"][pid]["name"]
        deck = [c for c in m["deck"] if m["kind"] == "any" or c["type"] == m["kind"]]
        return {"id": pid, "deck": deck, "kind": m["kind"], "chooser": m.get("chooser", "")}


def match_vote(code, body):
    with _match_lock:
        m = _matches.get(code.upper())
        if not m or body.get("id") not in m["people"]:
            return {"error": "join first"}
        m["votes"][(body["id"], str(body.get("card")))] = bool(body.get("like"))
    return match_state(code)


def match_qr(code, base):
    """A QR code (PNG) for the phone page. Needs: pip install qrcode[pil]"""
    import io
    import qrcode
    img = qrcode.make(f"{base}/m/{code.upper()}", box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


MATCH_PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>What shall we watch?</title>
<style>
:root{--bg:#0E0B09;--card:#1C1612;--text:#F3E7DA;--muted:#A8968A;--accent:#F0A04B}
*{box-sizing:border-box}html,body{margin:0;height:100%;background:var(--bg);color:var(--text);font:16px/1.4 -apple-system,system-ui,sans-serif;overflow:hidden;touch-action:none}
header{padding:14px 18px 6px;display:flex;justify-content:space-between;align-items:baseline}header b{color:var(--accent);font-size:18px}
.pane{padding:24px 22px}input{width:100%;padding:14px;border-radius:12px;border:1px solid #3a2a1f;background:var(--card);color:var(--text);font-size:17px}
.big{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:18px}
.big button{height:150px;border-radius:20px;border:1px solid #3a2a1f;background:var(--card);color:var(--text);font:700 26px -apple-system,system-ui;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px}
.big button span{font-size:40px}.big button:active{background:#2a1f18;border-color:var(--accent)}
#stage{position:relative;height:calc(100% - 150px);margin:6px 16px}
.c{position:absolute;inset:0;border-radius:20px;background:var(--card) center/cover;box-shadow:0 10px 30px #0008;overflow:hidden;transition:transform .25s}
.c .i{position:absolute;inset:auto 0 0;padding:60px 16px 16px;background:linear-gradient(transparent,#000d)}
.c h2{margin:0 0 4px;font-size:22px}.c p{margin:4px 0 0;color:#ddd;font-size:13px;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.tag{position:absolute;top:22px;padding:6px 14px;border:3px solid;border-radius:10px;font-weight:800;font-size:22px;opacity:0}
.yes{left:18px;color:#7CE38B;transform:rotate(-12deg)}.no{right:18px;color:#FF7B7B;transform:rotate(12deg)}
#btns{display:flex;justify-content:center;gap:28px;padding:12px}#btns button{width:68px;height:68px;border-radius:50%;font-size:28px;padding:0;border:0}
#btns .n{background:#3a2420;color:#FF9A8E}#btns .y{background:#203a24;color:#9FF0A9}
.muted{color:var(--muted)}#done{display:none;padding:40px 22px;text-align:center}
</style></head><body>
<header><b>What shall we watch?</b><span class="muted" id="who"></span></header>
<div id="join" class="pane"><p class="muted" id="intro">Swipe right on anything you'd watch, left if not. Whatever you all like shows up on the TV.</p>
<input id="name" placeholder="Your name" maxlength="20">
<div class="big" id="choose"><button data-k="movie"><span>🎬</span>Films</button><button data-k="series"><span>📺</span>Series</button></div>
<p id="chosen" class="muted" hidden></p><p id="goWrap" hidden><button id="go" style="width:100%;padding:16px;border-radius:14px;border:0;background:var(--accent);color:#2A1606;font-weight:700;font-size:17px">Start swiping</button></p></div>
<div id="stage" hidden></div><div id="btns" hidden><button class="n" id="no">✕</button><button class="y" id="yes">♥</button></div>
<div id="done"><h2>That's all of them</h2><p class="muted">Your matches are on the TV.</p></div>
<script>
const code=location.pathname.split('/').pop().toUpperCase(),api='/match/'+code;let me=null,deck=[],i=0;
const $=id=>document.getElementById(id);
const ls={get:k=>{try{return localStorage.getItem(k)}catch(e){return null}},set:(k,v)=>{try{localStorage.setItem(k,v)}catch(e){}}};
$('name').value=ls.get('name')||'';
// if someone already chose, skip the choice
fetch(api+'/kind').then(r=>r.json()).then(k=>{if(k.error){$('intro').textContent='That session has ended. Start a new one on the TV.';return}
 if(k.kind&&k.kind!=='any'){$('choose').hidden=true;$('chosen').hidden=false;$('goWrap').hidden=false;
  $('chosen').textContent=(k.chooser||'Someone')+' picked '+(k.kind==='movie'?'films':'series')+'.'}});
async function join(kind){const name=$('name').value.trim()||'Someone';ls.set('name',name);
 const r=await (await fetch(api+'/join',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,kind,id:ls.get('id_'+code)})})).json();
 if(r.error){alert('That session has ended. Start a new one on the TV.');return}
 me=r.id;ls.set('id_'+code,me);deck=r.deck;$('who').textContent=name+' · '+(r.kind==='movie'?'Films':'Series');
 $('join').hidden=true;$('stage').hidden=false;$('btns').hidden=false;show()}
document.querySelectorAll('#choose button').forEach(b=>b.onclick=()=>join(b.dataset.k));
$('go').onclick=()=>join(null);
function esc(s){return String(s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
function show(){const st=$('stage');st.innerHTML='';
 if(i>=deck.length){st.hidden=true;$('btns').hidden=true;$('done').style.display='block';return}
 const d=deck[i],c=document.createElement('div');c.className='c';c.style.backgroundImage="url('"+d.poster+"')";
 c.innerHTML='<span class="tag yes">YES</span><span class="tag no">NOPE</span><div class="i"><h2>'+esc(d.name)+'</h2><div class="muted">'+esc([d.year,d.rating&&'★ '+d.rating,(d.genres||[]).join(', ')].filter(Boolean).join(' · '))+'</div><p>'+esc(d.description)+'</p></div>';
 st.appendChild(c);let x0=null,dx=0;
 c.addEventListener('pointerdown',e=>{x0=e.clientX;c.style.transition='none';c.setPointerCapture(e.pointerId)});
 c.addEventListener('pointermove',e=>{if(x0===null)return;dx=e.clientX-x0;c.style.transform='translateX('+dx+'px) rotate('+dx/20+'deg)';
  c.querySelector('.yes').style.opacity=Math.max(0,dx/100);c.querySelector('.no').style.opacity=Math.max(0,-dx/100)});
 c.addEventListener('pointerup',()=>{c.style.transition='';if(Math.abs(dx)>90)vote(dx>0);else c.style.transform='';x0=null;dx=0})}
async function vote(like){const c=document.querySelector('.c');if(c)c.style.transform='translateX('+(like?600:-600)+'px) rotate('+(like?30:-30)+'deg)';
 const d=deck[i++];fetch(api+'/vote',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:me,card:d.id,like})});setTimeout(show,180)}
$('yes').onclick=()=>vote(true);$('no').onclick=()=>vote(false);
</script></body></html>"""

# ------------------------------------------------------------------ "Ember picks": the picker as a Stremio addon
# For Omni (or any app that takes Stremio addons): the same streams as AIOStreams, but tested and best first,
# each labelled with why. Install from  http://<pi>:8090/picks/<code>/manifest.json  where <code> is your
# AIOStreams link, base64url-encoded (Ember PC's Settings shows the ready-made link).

import base64


def _aio_from_code(code):
    if code in ("", "default"):
        return CFG.get("aiostreams_url", "")
    pad = "=" * (-len(code) % 4)
    return base64.urlsafe_b64decode(code + pad).decode()


def picks_manifest(code):
    return {"id": "org.lucamedia.ember.picks", "version": "1.0.0", "name": "Ember picks",
            "description": "Your AIOStreams results, tested for speed and sorted best first by lucapi.",
            "resources": ["stream"], "types": ["movie", "series"], "idPrefixes": ["tt"], "catalogs": [],
            "behaviorHints": {"configurable": False}}


def _runtime_for(typ, imdb):
    """Running time in minutes, from Cinemeta, so the picker can tell how heavy a file is."""
    def get():
        m = json.loads(http_get(f"https://v3-cinemeta.strem.io/meta/{typ}/{imdb}.json", timeout=10)).get("meta", {})
        rt = re.search(r"\d+", str(m.get("runtime") or ""))
        return int(rt.group()) if rt else None
    try:
        return cached(f"rt:{typ}:{imdb}", 7 * 86400, get)
    except Exception:
        return None


def picks_streams(code, typ, sid):
    aio = _aio_from_code(code)
    q = CFG.get("picker", {}).get("addon_quality", "4k")
    r = cached(f"picks:{typ}:{sid}:{q}", 600, lambda: pick(typ, sid, aio, q, _runtime_for(typ, sid.split(":")[0])))
    out = []
    for n, x in enumerate(r["ranked"]):
        text = f"{x['name']}\n{x['title']}\n{x['filename']}"
        tags = [t for t, rx in [("4K", r"\b(2160p|4k|uhd)\b"), ("1080p", r"\b1080p\b"), ("DV", r"\b(dv|dovi|dolby ?vision)\b"),
                                ("HDR", r"\bhdr"), ("Atmos", r"\batmos\b"), ("DD+", r"\b(ddp|dd\+|e-?ac-?3)")] if re.search(rx, text, re.I)]
        if "4K" in tags and "1080p" in tags:
            tags.remove("1080p")
        if "DV" in tags and "HDR" in tags:
            tags.remove("HDR")
        size = _SIZE.search(text)
        pr = x.get("probe") or {}
        speed = f"tested {pr['mbps']:.0f} Mbit/s" if pr.get("ok") else ("didn't answer the test" if pr else "")
        head = ("★ Ember pick" if n == 0 else f"#{n + 1}") + (f"\n{tags[0]}" if tags else "")
        line1 = " · ".join(tags + ([f"{size.group(1)} {size.group(2).upper()}"] if size else []) + (["⚡ cached"] if "cached" in x["why"] else []))
        line2 = " · ".join([w for w in [speed] + [w for w in x["why"] if w not in ("cached", "HDR", "Dolby Vision")] if w])
        orig = (x["filename"] or x["title"].split("\n")[0])[:90]
        st = {"name": head, "description": "\n".join([l for l in [line1, line2, orig] if l]), "url": x["url"]}
        hints = dict(x.get("hints") or {})
        hints.setdefault("bingeGroup", "ember-picks")
        st["behaviorHints"] = hints
        out.append(st)
    return {"streams": out}


# ------------------------------------------------------------------ Jellyfin pass-through (step 1: watch only)
# Odin logs in to the Pi (port 8096); everything is relayed unchanged to your AIOStreams Jellyfin server, and the
# requests that matter (playback reports, resume points, stream info) are logged so we can see how it works.
# Passwords and tokens are never logged. Config: "jellyfin": {"upstream": "https://your-aiostreams/...", "port": 8096}

JF = CFG.get("jellyfin", {})
JF_LOG = HERE / "jellyfin-log.jsonl"
_jf_lock = threading.Lock()
_SECRET_KEYS = re.compile(r"(token|password|pw|api_?key|accesstoken|authorization|session(id)?|deviceid|secret)", re.I)
_INTERESTING = re.compile(r"/(Sessions/Playing|PlayingItems|PlayedItems|UserPlayedItems|UserData|PlaybackInfo|Resume|NextUp|"
                          r"Items/[^/]+$|Shows/[^/]+/(Episodes|Seasons)|Items\?|Latest|UserViews|Views)", re.I)


def _redact(obj):
    if isinstance(obj, dict):
        return {k: ("<hidden>" if _SECRET_KEYS.search(k) else _redact(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact(v) for v in obj[:6]] + (["…%d more" % (len(obj) - 6)] if len(obj) > 6 else [])
    if isinstance(obj, str) and len(obj) > 300:
        return obj[:300] + "…"
    return obj


def _jf_log(entry):
    with _jf_lock:
        try:
            if JF_LOG.exists() and JF_LOG.stat().st_size > 8 * 1024 * 1024:
                JF_LOG.replace(JF_LOG.with_suffix(".old"))
            with open(JF_LOG, "a") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as e:
            print(f"[ember-feed] jellyfin log failed: {e}", flush=True)


class JellyfinProxy(BaseHTTPRequestHandler):
    server_version = "ember-jellyfin/1.0"
    protocol_version = "HTTP/1.1"

    def _relay(self):
        up = JF.get("upstream", "").rstrip("/")
        t0 = time.time()
        n = int(self.headers.get("Content-Length", 0) or 0)
        body = self.rfile.read(n) if n else None
        parsed = urllib.parse.urlparse(self.path)
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in ("host", "accept-encoding", "connection", "content-length", "keep-alive")}
        req = urllib.request.Request(up + self.path, data=body, method=self.command, headers=headers)
        status, rh, out, streamed = 502, {}, b"", False
        try:
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *a, **k):
                    return None
            opener = urllib.request.build_opener(NoRedirect)
            try:
                r = opener.open(req, timeout=60)
            except urllib.error.HTTPError as e:
                r = e
            status = r.status if hasattr(r, "status") else r.code
            rh = dict(r.headers.items())
            ctype = rh.get("Content-Type", "")
            big = not ("json" in ctype or "text" in ctype or "xml" in ctype)
            self.send_response(status)
            for k, v in rh.items():
                if k.lower() not in ("transfer-encoding", "connection", "keep-alive", "content-length"):
                    self.send_header(k, v)
            if big:  # video, images: stream them straight through
                streamed = True
                ln = rh.get("Content-Length")
                if ln:
                    self.send_header("Content-Length", ln)
                    self.end_headers()
                    shutil.copyfileobj(r, self.wfile, 256 * 1024)
                else:
                    self.send_header("Connection", "close")
                    self.end_headers()
                    shutil.copyfileobj(r, self.wfile, 256 * 1024)
                    self.close_connection = True
            else:
                out = r.read()
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:
            try:
                self.send_response(502)
                msg = json.dumps({"error": f"couldn't reach AIOStreams' Jellyfin: {e}"}).encode()
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(msg)))
                self.end_headers()
                self.wfile.write(msg)
            except Exception:
                pass
            status = 502
        # log it (everything briefly; the interesting ones in detail)
        q = {k: ("<hidden>" if _SECRET_KEYS.search(k) else v[:3]) for k, v in urllib.parse.parse_qs(parsed.query).items()}
        entry = {"t": datetime.now(TZ).strftime("%H:%M:%S"), "m": self.command, "path": parsed.path, "q": q,
                 "status": status, "ms": round((time.time() - t0) * 1000), "client": self.headers.get("User-Agent", "")[:60]}
        if status in (301, 302, 303, 307, 308):
            entry["redirect_to"] = urllib.parse.urlparse(rh.get("Location", "")).netloc
        if _INTERESTING.search(parsed.path + ("?" if parsed.query else "")):
            for name, raw in (("sent", body), ("got", out)):
                if raw:
                    try:
                        entry[name] = _redact(json.loads(raw))
                    except Exception:
                        entry[name] = raw[:300].decode("utf-8", "replace")
        if streamed:
            entry["streamed"] = True
        _jf_log(entry)

    do_GET = do_POST = do_DELETE = do_PUT = do_HEAD = do_OPTIONS = _relay

    def log_message(self, fmt, *args):
        pass


def jellyfin_summary():
    """A short read-out of the log: which calls Odin makes, and samples of the ones about playback and resume."""
    if not JF_LOG.exists():
        return {"note": "nothing logged yet"}
    lines = JF_LOG.read_text(errors="ignore").splitlines()[-3000:]
    counts, samples = {}, {}
    for l in lines:
        try:
            e = json.loads(l)
        except Exception:
            continue
        key = f"{e['m']} " + re.sub(r"/[0-9a-f]{20,}|/tt\d+[^/]*|/\d{3,}", "/{id}", e["path"])
        counts[key] = counts.get(key, 0) + 1
        if ("sent" in e or "got" in e or "redirect_to" in e) and len(samples.get(key, [])) < 2:
            samples.setdefault(key, []).append(e)
    return {"calls": dict(sorted(counts.items(), key=lambda x: -x[1])[:60]), "samples": samples}


def start_jellyfin_proxy():
    if not JF.get("upstream"):
        return
    port = int(JF.get("port", 8096))
    srv = ThreadingHTTPServer(("0.0.0.0", port), JellyfinProxy)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"[ember-feed] Jellyfin pass-through on :{port} -> {urllib.parse.urlparse(JF['upstream']).netloc}", flush=True)


# ------------------------------------------------------------------ browse: TMDB tiles and lists (services, genres,
# directors, studios, collections, decades) for the Omni-style home. Uses your addon's TMDB key unless config.json has
# "tmdb": {"api_key": ...} (a v3 key) or {"token": ...} (a v4 read token).

TMDB = "https://api.themoviedb.org/3"
TMDB_IMG = "https://image.tmdb.org/t/p/"
_tmdb_cred = {}


def _tmdb_creds():
    if _tmdb_cred:
        return _tmdb_cred
    t = CFG.get("tmdb", {})
    if t.get("api_key") or t.get("token"):
        _tmdb_cred.update(t)
        return _tmdb_cred
    root = Path(CFG.get("trakt", {}).get("addon_dir", str(Path.home() / "lucaddon")))
    for env in [root / ".env"] + list(root.glob("*/.env")):
        if not env.exists():
            continue
        for line in env.read_text(errors="ignore").splitlines():
            k, _, v = line.partition("=")
            k, v = k.strip().upper(), v.strip().strip("'\"")
            if "TMDB" in k and v:
                if v.startswith("eyJ"):
                    _tmdb_cred.setdefault("token", v)  # v4 read access token
                elif re.fullmatch(r"[0-9a-f]{32}", v):
                    _tmdb_cred.setdefault("api_key", v)
    return _tmdb_cred


def _tmdb(path, **params):
    c = _tmdb_creds()
    if not c:
        raise RuntimeError("no TMDB key found (add \"tmdb\": {\"api_key\": ...} to config.json)")
    params.setdefault("language", "en-GB")
    if c.get("api_key"):
        params["api_key"] = c["api_key"]
    url = f"{TMDB}{path}?{urllib.parse.urlencode(params)}"
    headers = {"User-Agent": "ember-feed/1.0", "Accept": "application/json"}
    if not c.get("api_key"):
        headers["Authorization"] = "Bearer " + c["token"]
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def _img(path, size="w780"):
    return f"{TMDB_IMG}{size}{path}" if path else ""


def _imdb_for(kind, tmdb_id):
    """TMDB id -> IMDb id (what Ember, Stremio and AIOStreams use). Remembered forever."""
    key = f"{kind}:{tmdb_id}"
    with _db_lock:
        db().execute("CREATE TABLE IF NOT EXISTS tmdb_imdb (k TEXT PRIMARY KEY, imdb TEXT)")
        r = db().execute("SELECT imdb FROM tmdb_imdb WHERE k=?", (key,)).fetchone()
    if r:
        return r[0]
    try:
        imdb = (_tmdb(f"/{kind}/{tmdb_id}/external_ids") or {}).get("imdb_id") or ""
    except Exception:
        return None  # try again another time
    with _db_lock:
        db().execute("INSERT OR REPLACE INTO tmdb_imdb VALUES (?, ?)", (key, imdb))
        db().commit()
    return imdb


def _to_metas(results, kind):
    """TMDB results -> Ember metas with IMDb ids (anything without one is left out)."""
    items = [r for r in results if r.get("id")][:40]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        ids = list(ex.map(lambda r: _imdb_for(kind, r["id"]), items))
    out = []
    for r, imdb in zip(items, ids):
        if not imdb or not imdb.startswith("tt"):
            continue
        date = r.get("release_date") or r.get("first_air_date") or ""
        out.append({"id": imdb, "tmdb": r["id"], "type": "movie" if kind == "movie" else "series", "name": r.get("title") or r.get("name") or "",
                    "poster": _img(r.get("poster_path"), "w342"), "background": _img(r.get("backdrop_path"), "w1280"),
                    "releaseInfo": date[:4], "imdbRating": f"{r['vote_average']:.1f}" if r.get("vote_average") else "",
                    "description": r.get("overview") or ""})
    return out


GENRES = {"movie": [("Action", 28), ("Comedy", 35), ("Drama", 18), ("Sci-Fi", 878), ("Thriller", 53), ("Horror", 27),
                    ("Crime", 80), ("Romance", 10749), ("Animation", 16), ("Documentary", 99), ("Fantasy", 14), ("War", 10752)],
          "tv": [("Action", 10759), ("Comedy", 35), ("Drama", 18), ("Sci-Fi", 10765), ("Crime", 80), ("Mystery", 9648),
                 ("Animation", 16), ("Documentary", 99), ("Reality", 10764)]}
SERVICES = [("Netflix", "#3A0E0B"), ("Disney Plus", "#0F1A3D"), ("Amazon Prime Video", "#0E2A33"), ("Apple TV", "#1E1E1E"),
            ("BBC iPlayer", "#1E1030"), ("ITVX", "#0F2A2A"), ("Channel 4", "#1B1B2E"), ("NOW", "#0D2B22"), ("Paramount Plus", "#0B1E3F")]
DIRECTORS = ["Denis Villeneuve", "Christopher Nolan", "Quentin Tarantino", "Greta Gerwig", "David Fincher", "Martin Scorsese",
             "Steven Spielberg", "Edgar Wright", "Ridley Scott", "Wes Anderson"]
STUDIOS = ["Marvel Studios", "DC Studios", "Pixar", "Walt Disney Animation Studios", "Studio Ghibli", "A24", "Lucasfilm", "Blumhouse Productions"]
DECADES = [2020, 2010, 2000, 1990, 1980, 1970]

# Franchises: only proper film series (FRANCHISE_MIN films or more, counting the ones out so far). Shorter ones in your
# lists (Toy Story, Indiana Jones...) are left out, and these, when TMDB has six or more out and you don't already have
# them, are added. (TMDB search, the tile's name, its Wikipedia article for the logo.)
FRANCHISE_MIN = 6
BIG_SERIES = [("James Bond Collection", "007", "James Bond"), ("Star Wars Collection", "Star Wars", "Star Wars"),
              ("Harry Potter Collection", "Harry Potter", "Harry Potter"),
              ("The Fast and the Furious Collection", "Fast & Furious", "Fast & Furious"),
              ("Mission: Impossible Collection", "Mission: Impossible", "Mission: Impossible"),
              ("Jurassic Park Collection", "Jurassic Park", "Jurassic Park"), ("X-Men Collection", "X-Men", "X-Men (film series)"),
              ("Transformers Collection", "Transformers", "Transformers (film series)"),
              ("Alien Collection", "Alien", "Alien (franchise)"), ("Predator Collection", "Predator", "Predator (franchise)"),
              ("The Terminator Collection", "Terminator", "Terminator (franchise)"), ("Rocky Collection", "Rocky", "Rocky (franchise)"),
              ("Star Trek: The Original Series Collection", "Star Trek", "Star Trek"),
              ("Halloween Collection", "Halloween", "Halloween (franchise)"),
              ("Friday the 13th Collection", "Friday the 13th", "Friday the 13th (franchise)"),
              ("A Nightmare on Elm Street Collection", "A Nightmare on Elm Street", "A Nightmare on Elm Street (franchise)"),
              ("Saw Collection", "Saw", "Saw (franchise)"), ("Scream Collection", "Scream", "Scream (franchise)"),
              ("Final Destination Collection", "Final Destination", "Final Destination"),
              ("Child's Play Collection", "Child's Play", "Child's Play (franchise)"),
              ("Hellraiser Collection", "Hellraiser", "Hellraiser (franchise)"),
              ("The Texas Chainsaw Massacre Collection", "The Texas Chainsaw Massacre", "The Texas Chainsaw Massacre (franchise)"),
              ("Paranormal Activity Collection", "Paranormal Activity", "Paranormal Activity (franchise)"),
              ("Resident Evil Collection", "Resident Evil", "Resident Evil (film series)"),
              ("Underworld Collection", "Underworld", "Underworld (film series)"),
              ("Insidious Collection", "Insidious", "Insidious (franchise)"),
              ("The Purge Collection", "The Purge", "The Purge (franchise)"),
              ("Hannibal Lecter Collection", "Hannibal Lecter", "Hannibal Lecter (franchise)"),
              ("Pirates of the Caribbean Collection", "Pirates of the Caribbean", "Pirates of the Caribbean (franchise)"),
              ("The Karate Kid Collection", "The Karate Kid", "The Karate Kid (franchise)"),
              ("Ice Age Collection", "Ice Age", "Ice Age (franchise)"), ("Despicable Me Collection", "Despicable Me", "Despicable Me"),
              ("The Land Before Time Collection", "The Land Before Time", "The Land Before Time"),
              ("Pokémon Collection", "Pokémon", "Pokémon (film series)"),
              ("American Pie Collection", "American Pie", "American Pie (film series)"),
              ("Police Academy Collection", "Police Academy", "Police Academy (franchise)"),
              ("The Pink Panther (Original) Collection", "The Pink Panther", "The Pink Panther"),
              ("Home Alone Collection", "Home Alone", "Home Alone (franchise)"),
              ("Carry On Collection", "Carry On", "Carry On (franchise)"),
              ("Godzilla (Showa) Collection", "Godzilla", "Godzilla (franchise)"),
              ("Planet of the Apes (Original) Collection", "Planet of the Apes", "Planet of the Apes")]


def _norm_title(t):
    t = re.sub(r"\b(collection|film series|franchise|saga|the)\b", "", str(t).lower().replace("&", "and"))
    return re.sub(r"[^a-z0-9]+", "", t)


def big_series():
    """BIG_SERIES as TMDB has them: [{id, title, wiki, parts (released, oldest first), image}], 6+ films only. A week."""
    def build():
        today = datetime.now(TZ).strftime("%Y-%m-%d")

        def one(row):
            q, title, wiki = row
            try:
                res = _tmdb("/search/collection", query=q).get("results", [])
                c = next((x for x in res if _norm_title(x.get("name")) == _norm_title(q)), res[0] if res else None)
                if not c:
                    return None
                full = _tmdb(f"/collection/{c['id']}")
                parts = sorted([p for p in full.get("parts", []) if (p.get("release_date") or "9999") <= today],
                               key=lambda p: p["release_date"])
                if len(parts) < FRANCHISE_MIN:
                    return None
                return {"id": c["id"], "title": title, "wiki": wiki, "parts": parts,
                        "image": _img(full.get("backdrop_path") or c.get("backdrop_path"))}
            except Exception as e:
                print(f"[ember-feed] franchise {q} failed: {e}", flush=True)
                return None
        with concurrent.futures.ThreadPoolExecutor(6) as ex:
            got = [x for x in ex.map(one, BIG_SERIES) if x]
        seen, out = set(), []
        for g in got:
            if g["id"] not in seen:
                seen.add(g["id"]); out.append(g)
        return out
    return cached("big-series", 7 * 86400, build)


def _top_backdrop(**discover):
    try:
        r = _tmdb("/discover/movie", sort_by="popularity.desc", **discover).get("results", [])
        return _img(next((x["backdrop_path"] for x in r if x.get("backdrop_path")), None))
    except Exception:
        return ""


def _build_tmdb_tiles():
    """The old TMDB-only tiles: used only if your lists addon can't be reached."""
    groups = []
    # streaming services available in the UK
    try:
        provs = _tmdb("/watch/providers/movie", watch_region="GB").get("results", [])
        tiles = []
        for name, colour in SERVICES:
            p = next((x for x in provs if x.get("provider_name", "").lower() == name.lower()), None) \
                or next((x for x in provs if x.get("provider_name", "").lower().startswith(name.lower())), None)
            if p:
                tiles.append({"kind": "service", "id": p["provider_id"], "title": name.replace(" Plus", "+").replace("Amazon ", ""),
                              "logo": _img(p.get("logo_path"), "w154"), "colour": colour})
        groups.append({"title": "Streaming services", "style": "logo", "tiles": tiles})
    except Exception as e:
        print(f"[ember-feed] tiles: services failed: {e}", flush=True)
    groups.append({"title": "Genres", "style": "art", "tiles": [
        {"kind": "genre", "id": gid, "title": name, "image": _top_backdrop(with_genres=gid)} for name, gid in GENRES["movie"][:10]]})
    people = []
    for name in DIRECTORS:
        try:
            p = (_tmdb("/search/person", query=name).get("results") or [None])[0]
            if p:
                people.append({"kind": "person", "id": p["id"], "title": p["name"], "image": _img(p.get("profile_path"), "w342")})
        except Exception:
            pass
    groups.append({"title": "Directors", "style": "person", "tiles": people})
    studios = []
    for name in STUDIOS:
        try:
            c = next((x for x in _tmdb("/search/company", query=name).get("results", []) if x["name"].lower() == name.lower()),
                     None) or (_tmdb("/search/company", query=name).get("results") or [None])[0]
            if c:
                studios.append({"kind": "company", "id": c["id"], "title": name.replace(" Productions", ""),
                                "logo": _img(c.get("logo_path"), "w300"), "image": _top_backdrop(with_companies=c["id"])})
        except Exception:
            pass
    groups.append({"title": "Studios", "style": "studio", "tiles": studios})
    cols = [{"kind": "collection", "id": c["id"], "title": c["title"], "image": c["image"]} for c in big_series()]
    groups.append({"title": "Collections", "style": "art", "tiles": cols})
    groups.append({"title": "By decade", "style": "art", "tiles": [
        {"kind": "decade", "id": d, "title": f"{d}s", "image": _top_backdrop(**{"primary_release_date.gte": f"{d}-01-01",
                                                                                "primary_release_date.lte": f"{d + 9}-12-31",
                                                                                "vote_count.gte": 3000})} for d in DECADES]})
    return {"groups": [g for g in groups if g["tiles"]]}


# ------------------------------------------------------------------ your own lists, sorted into boxes
# Every catalogue in your lists addon is classified by its name. Films and Series catalogues with the same
# name become one tile (with Films / Series chips); several catalogues can share a tile through MERGE.
# Whatever isn't a category (For you, Watchlist, Top 20, ...) stays a row on Home.

TILE_ORDER = [("services", "Streaming services", "logo"), ("genres", "Genres", "art"), ("acclaim", "Awards & acclaim", "art"),
              ("decades", "Decades", "art"), ("people", "Filmmakers", "person"), ("franchises", "Franchises", "art"),
              ("studios", "Studios", "studio"), ("animation", "Animation studios", "studio"), ("kids", "Kids", "art")]
HOME_WORDS = re.compile(r"\b(for you|recommend\w*|watchlist|trending|top|popular|pick up|left off|continue|new|releases|hero)\b", re.I)
SERVICE_NAMES = {"netflix": "Netflix", "prime video": "Amazon Prime Video", "amazon prime": "Amazon Prime Video",
                 "apple tv+": "Apple TV", "apple tv": "Apple TV", "disney+": "Disney Plus", "hbo max": "HBO Max", "max": "Max",
                 "hulu": "Hulu", "paramount +": "Paramount Plus", "paramount+": "Paramount Plus", "peacock": "Peacock",
                 "discovery +": "discovery+", "discovery+": "discovery+", "crunchyroll": "Crunchyroll", "now": "NOW",
                 "bbc iplayer": "BBC iPlayer", "itvx": "ITVX", "channel 4": "Channel 4", "mubi": "MUBI", "shudder": "Shudder"}
SERVICE_COLOURS = {"Netflix": "#3A0E0B", "Amazon Prime Video": "#0E2A33", "Apple TV": "#1E1E1E", "Disney Plus": "#0F1A3D",
                   "HBO Max": "#1A1238", "Max": "#1A1238", "Hulu": "#0E2B1A", "Paramount Plus": "#0B1E3F", "Peacock": "#1B1B1B",
                   "discovery+": "#0B2238", "Crunchyroll": "#3A1E0B"}
GENRE_WORDS = {"action", "adventure", "animation", "comedy", "crime", "documentary", "drama", "family", "fantasy", "history",
               "horror", "music", "musical", "mystery", "romance", "sci-fi", "science fiction", "thriller", "war", "western",
               "reality", "kids", "talk", "news", "biography", "sport", "superhero", "anime"}
KIDS_WORDS = re.compile(r"cbeebies|cbbc|cartoon network|nickelodeon|disney kids|disney junior|nick jr|boomerang", re.I)
ACCLAIM_WORDS = re.compile(r"academy award|oscar|bafta|golden globe|cannes|venice|sundance|berlin|emmy|certified fresh|criterion|imdb top|palme", re.I)
ANIMATION_STUDIOS = re.compile(r"animation|pixar|ghibli|illumination|aardman|laika|cartoon saloon", re.I)
STUDIO_WORDS = re.compile(r"studios?\b|pictures|brothers|\bbros\b|lionsgate|miramax|\bmgm\b|^walt disney$|a24|blumhouse|lucasfilm|"
                          r"paramount pictures|legendary|neon|focus features|amblin|dreamworks|new line|20th century", re.I)
KNOWN_PEOPLE = {"alfred hitchcock", "christopher nolan", "denis villeneuve", "david fincher", "james cameron", "john carpenter",
                "martin scorsese", "paul thomas anderson", "quentin tarantino", "ridley scott", "stanley kubrick", "steven spielberg",
                "coen brothers", "wes anderson", "yorgos lanthimos", "david attenborough", "greta gerwig", "edgar wright"}
SERVICE_WIKI = {"netflix": "Netflix", "prime video": "Amazon Prime Video|Prime Video", "apple tv+": "Apple TV+|Apple TV",
                "disney+": "Disney+", "hbo max": "HBO Max|Max (streaming service)", "hulu": "Hulu",
                "paramount +": "Paramount+", "paramount+": "Paramount+", "peacock": "Peacock (streaming service)",
                "discovery +": "Discovery+", "discovery+": "Discovery+", "crunchyroll": "Crunchyroll", "now": "Now (Sky)",
                "bbc iplayer": "BBC iPlayer", "itvx": "ITVX", "channel 4": "Channel 4", "mubi": "Mubi"}
# The franchise's own Wikipedia article (its logo there is the franchise's, not one film's).
FRANCHISE_WIKI = {"007": "James Bond", "fast and furious": "Fast & Furious", "harry potter": "Harry Potter",
                  "indiana jones": "Indiana Jones", "mission impossible": "Mission: Impossible", "star trek": "Star Trek",
                  "star wars": "Star Wars", "x-men": "X-Men (film series)", "mad max": "Mad Max", "john wick": "John Wick (franchise)",
                  "bourne": "Bourne (franchise)|Jason Bourne", "die hard": "Die Hard (franchise)|Die Hard",
                  "terminator": "Terminator (franchise)", "rocky & creed": "Rocky (franchise)", "alien": "Alien (franchise)",
                  "predator": "Predator (franchise)", "jurassic park": "Jurassic Park", "planet of the apes": "Planet of the Apes",
                  "middle-earth": "The Lord of the Rings (film series)|The Lord of the Rings",
                  "pirates of the caribbean": "Pirates of the Caribbean (franchise)", "halloween": "Halloween (franchise)",
                  "scream": "Scream (franchise)", "the conjuring universe": "The Conjuring Universe", "saw": "Saw (franchise)",
                  "final destination": "Final Destination", "toy story": "Toy Story", "shrek": "Shrek (franchise)",
                  "despicable me & minions": "Despicable Me"}
STUDIO_QUERY = {"walt disney": "Walt Disney Pictures", "illumination studios": "Illumination", "illumination": "Illumination", "warner brothers": "Warner Bros. Pictures",
                "warner brothers animation": "Warner Bros. Pictures", "universal pictures": "Universal Pictures"}
PERSON_PHOTO = {"coen brothers": "Joel Coen"}  # a pair: show one of them
# Wikipedia article for a tile whose logo comes from Wikidata (the "logo image" on its entry).
WIKI_LOGO = {"imdb top 250": "IMDb", "oscar winners": "Academy Awards|Academy of Motion Picture Arts and Sciences",
             "academy award winners": "Academy Awards|Academy of Motion Picture Arts and Sciences",
             "bafta": "British Academy Film Awards|British Academy of Film and Television Arts",
             "golden globes": "Golden Globe Awards|Golden Globes|Hollywood Foreign Press Association", "cannes": "Cannes Film Festival",
             "certified fresh": "Rotten Tomatoes", "cbeebies": "CBeebies", "cartoon network": "Cartoon Network",
             "nickelodeon": "Nickelodeon", "disney kids": "Disney Channel", "cbbc": "CBBC", "disney junior": "Disney Junior"}
# Catalogues that should share one tile: tile title -> the catalogue names that go in it.
MERGE = {"IMDb Top 250": ["IMDb Top Movies", "IMDb Top Shows"], "Certified Fresh": ["100% Certified Fresh Movies"],
         "Oscar winners": ["Academy Award Winners"]}


def _classify(name, tmdb_ok=True):
    n = name.strip().lower()
    if n in KNOWN_PEOPLE:
        return "people"
    if ACCLAIM_WORDS.search(n):
        return "acclaim"
    if HOME_WORDS.search(n):
        return "home"
    if n in SERVICE_NAMES:
        return "services"
    if re.fullmatch(r"(19|20)\d0s", n):
        return "decades"
    if n in GENRE_WORDS:
        return "genres"
    if ACCLAIM_WORDS.search(n):
        return "acclaim"
    if KIDS_WORDS.search(n):
        return "kids"
    if ANIMATION_STUDIOS.search(n):
        return "animation"
    if STUDIO_WORDS.search(n):
        return "studios"
    if n in KNOWN_PEOPLE:
        return "people"
    if tmdb_ok:  # a name we haven't seen: is it a person? (exact match, and well known)
        try:
            p = (_tmdb("/search/person", query=name).get("results") or [None])[0]
            if p and p.get("name", "").lower() == n and p.get("popularity", 0) > 2 and \
                    p.get("known_for_department") in ("Directing", "Writing", "Production", "Acting"):
                return "people"
        except Exception:
            pass
    return "franchises"  # what's left is a series of films: 007, Alien, Toy Story...


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _addon_json(rest, timeout=15):
    return json.loads(http_get(CFG["addon_upstream"].rstrip("/") + rest, timeout=timeout))


def _cat_metas(c, skip=0):
    extra = f"/skip={skip}" if skip else ""
    try:
        return _addon_json(f"/catalog/{c['type']}/{urllib.parse.quote(c['id'])}{extra}.json").get("metas", [])
    except Exception:
        return []


def _bg(m):
    if m.get("background"):
        return m["background"]
    return f"https://images.metahub.space/background/medium/{m['id']}/img" if str(m.get("id", "")).startswith("tt") else ""


def _svc_key(title):
    """A service list's name as the tables know it, also when it's grown a word ("Hulu Shows", "Peacock TV")."""
    k = title.lower().strip()
    if k in SERVICE_NAMES:
        return k
    n = " ".join(re.sub(r"\b(shows?|series|movies?|films?|tv|anime|originals?|uk|us)\b", "", k).split())
    if n in SERVICE_NAMES:
        return n
    return next((x for x in sorted(SERVICE_NAMES, key=len, reverse=True) if n.startswith(x + " ")), k)


def _wikidata_logo(article):
    """The logo on a Wikipedia article's Wikidata entry, as a PNG from Wikimedia Commons ("" if it has none)."""
    def get():
        q = urllib.parse.urlencode({"action": "wbgetentities", "sites": "enwiki", "titles": article, "props": "claims",
                                    "format": "json", "redirects": "yes"})
        req = urllib.request.Request(f"https://www.wikidata.org/w/api.php?{q}",
                                     headers={"User-Agent": WIKI_UA})
        with urllib.request.urlopen(req, timeout=12) as r:
            ents = json.loads(r.read()).get("entities", {})
        for e in ents.values():
            for c in e.get("claims", {}).get("P154", []):
                f = c.get("mainsnak", {}).get("datavalue", {}).get("value")
                if f:
                    return "https://commons.wikimedia.org/wiki/Special:FilePath/" + urllib.parse.quote(f.replace(" ", "_")) + "?width=1600"
        return ""
    try:
        return cached(f"wikilogo:{article}", 30 * 24 * 3600, get)
    except Exception:
        return ""


def _franchise_logo(title, metas):
    """A franchise's title logo: the first film of its TMDB collection, else the top title in your list."""
    try:
        res = _tmdb("/search/collection", query=title).get("results", [])
        want = re.sub(r"[^a-z0-9 ]", "", title.lower()).strip()
        col = next((c for c in res if re.sub(r"[^a-z0-9 ]", "", c.get("name", "").lower()).replace(" collection", "").strip() == want), None) \
            or next((c for c in res if c.get("name", "").lower().startswith(title.lower())), None) \
            or next((c for c in res if title.lower().split()[0] in c.get("name", "").lower()), None)
        if col:
            parts = sorted(_tmdb(f"/collection/{col['id']}").get("parts", []), key=lambda x: x.get("release_date") or "9999")
            # the film called just the franchise's name (Jurassic Park, Toy Story, Star Trek) has the plainest logo
            plain = lambda t: re.sub(r"^the ", "", re.sub(r"[^a-z0-9 ]", "", (t or "").lower())).strip()
            named = [p for p in parts if plain(p.get("title")) == plain(title)]
            parts = named + [p for p in parts if p not in named]
            for part in parts[:2]:
                logos = _tmdb(f"/movie/{part['id']}/images", include_image_language="en,null").get("logos", [])
                logos.sort(key=lambda l: (l.get("iso_639_1") != "en", -l.get("vote_average", 0)))
                if logos:
                    return _img(logos[0]["file_path"], "w500")
    except Exception:
        pass
    m = next((x for x in metas if str(x.get("id", "")).startswith("tt")), None)
    return f"https://images.metahub.space/logo/medium/{m['id']}/img" if m else ""


LOGO_DIR = HERE / "logo-cache"
# Wikimedia asks for a User-Agent that says who's asking and how to get in touch
WIKI_UA = "ember-feed/1.0 (personal home media server; non-commercial) python-urllib"


def _knockout(data):
    """An app icon (a logo on a coloured square) -> just the logo: the square's colours become transparent
    (soft-edged, so it stays smooth), then it's cropped to what's left."""
    import io
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("RGBA")
    im.thumbnail((360, 360))  # plenty for a tile, and quick on the Pi
    w, h = im.size
    px = im.load()
    ring = []
    for k in range(0, w, max(1, w // 24)):
        ring += [px[k, 1], px[k, h - 2]]
    for k in range(0, h, max(1, h // 24)):
        ring += [px[1, k], px[w - 2, k]]
    solid_ring = [c for c in ring if c[3] > 200]
    if len(solid_ring) < len(ring) * 0.8:
        return data  # already on a transparent background: nothing to cut away
    ring = list({(c[0] // 8 * 8, c[1] // 8 * 8, c[2] // 8 * 8, 255) for c in solid_ring})
    near, far = 40.0, 90.0
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            d = min(((r - c[0]) ** 2 + (g - c[1]) ** 2 + (b - c[2]) ** 2) ** 0.5 for c in ring)
            if d < far:
                px[x, y] = (r, g, b, int(a * max(0.0, (d - near) / (far - near))))
    box = im.getbbox()
    if box:
        pad = 4
        im = im.crop((max(0, box[0] - pad), max(0, box[1] - pad), min(w, box[2] + pad), min(h, box[3] + pad)))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def _whiten_right(data):
    """Logo with a badge on the left and a word on the right (MARVEL | STUDIOS, DC | STUDIOS):
    everything after the first clear gap turns white, so the word matches the other tiles."""
    import io
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("RGBA")
    w, h = im.size
    px = im.load()
    filled = [any(px[x, y][3] > 40 for y in range(h)) for x in range(w)]
    start = next((x for x in range(w) if filled[x]), 0)
    gap, x = None, start
    while x < w:
        if not filled[x]:
            run = x
            while run < w and not filled[run]:
                run += 1
            if run - x >= max(2, w // 80) and run < w:
                gap = run
                break
            x = run
        x += 1
    if gap is None:
        return data
    for yy in range(h):
        for xx in range(gap, w):
            r, g, b, a = px[xx, yy]
            if a:
                px[xx, yy] = (255, 255, 255, a)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def _logo_look(data):
    """How a logo should be shown in black and white, and its border colour:
    "mono" - one colour on transparent (Nickelodeon, Harry Potter): shown solid white
    "duo"  - two-tone, e.g. white lettering inside a coloured shape (Marvel, DC): shown in greyscale
    "box"  - its own solid background (IMDb, Cartoon Network): shown in greyscale"""
    import io
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("RGBA")
    alpha_box = im.getchannel("A").point(lambda a: 255 if a > 24 else 0).getbbox()
    if alpha_box and alpha_box != (0, 0, im.width, im.height):
        pad = max(2, min(im.size) // 60)
        im = im.crop((max(0, alpha_box[0] - pad), max(0, alpha_box[1] - pad),
                      min(im.width, alpha_box[2] + pad), min(im.height, alpha_box[3] + pad)))
    sm = im.copy()
    sm.thumbnail((96, 96))
    px = list(sm.getdata())
    solid = [p for p in px if p[3] > 40]
    clear = 1 - len(solid) / max(1, len(px))
    lum = lambda p: (0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2]) / 255
    sat = lambda p: (max(p[:3]) - min(p[:3])) / 255
    n = max(1, len(solid))
    light = sum(1 for p in solid if lum(p) > 0.75 and sat(p) < 0.2) / n
    dark = sum(1 for p in solid if lum(p) < 0.25) / n
    colour = sum(1 for p in solid if sat(p) > 0.3 and 0.12 < lum(p) <= 0.75) / n
    if clear < 0.04:
        mode = "box"
    elif light > 0.04 and (colour > 0.2 or dark > 0.2):
        mode = "duo"
    elif colour > 0.25:
        mode = "colour"   # a coloured logo (Jurassic Park, Toy Story): keep its colours
    elif sum(lum(p) for p in solid) / n > 0.55:
        mode = "light"    # already white or pale
    else:
        mode = "dark"     # dark and one colour: shown white
    w, h = sm.size
    corners = [sm.getpixel((x, y)) for x, y in ((1, 1), (w - 2, 1), (1, h - 2), (w - 2, h - 2))]
    edge = ""
    if all(c[3] > 200 for c in corners):
        edge = "#%02x%02x%02x" % tuple(sum(c[i] for c in corners) // 4 for i in range(3))
    out = io.BytesIO()
    im.save(out, "PNG")
    return mode, edge, out.getvalue()


LOGO_VERSION = 4


_TONE_HOSTS = ("images.metahub.space", "image.tmdb.org", "assets.fanart.tv", "live.metahub.space", "episodes.metahub.space")


def logo_tone(url):
    """Is a title logo mostly dark (black or navy lettering, which vanishes on Ember's dark pages)? The apps show
    those in white. Worked out here because the logo sites don't let a page read their pictures. A month per logo."""
    host = urllib.parse.urlparse(url).hostname or ""
    if not url.startswith("https://") or not any(host == h or host.endswith("." + h) for h in _TONE_HOSTS):
        return {"dark": False, "glow": False}

    def build():
        from PIL import Image
        im = Image.open(io.BytesIO(http_get(url, timeout=12))).convert("RGBA")
        im.thumbnail((64, 64))
        px = [(r, g, b) for r, g, b, a in im.getdata() if a > 140]
        n = len(px)
        if n <= 20:
            return {"dark": False, "glow": False}
        lums = [0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in px]
        mean = sum(lums) / n
        if mean >= 80:
            return {"dark": False, "glow": False}
        sat = sum((max(p) - min(p)) / max(1, max(p)) for p in px) / n   # how colourful
        # black or grey lettering: shown white. Dark colours (The Odyssey's navy, Sonic's blue): kept, but brightened
        # (lift = how much), so navy reads as a clear blue - no outline or halo
        if sat < 0.3:
            return {"dark": True, "glow": False, "lift": 0}
        return {"dark": False, "glow": False, "lift": round(min(3.2, max(1.6, 140 / max(mean, 1))), 2),
                "why": {"mean": round(mean), "colour": round(sat, 2)}}
    try:
        return cached("tone4:" + url, 30 * 86400, build)
    except Exception:
        return {"dark": False, "glow": False}


def _logo(url, knockout=False, whiten_right=False):
    """Downloads a logo once and keeps it on the Pi (served at /logo/<key>), with how to show it (see _logo_look).
    knockout: it's an app icon; cut away its square background first."""
    if not url:
        return None
    key = hashlib.sha1((url + ("#knockout" if knockout else "") + ("#whiten" if whiten_right else "")).encode()).hexdigest()[:20]
    info_path, img_path = LOGO_DIR / f"{key}.json", LOGO_DIR / key
    if info_path.exists():
        try:
            info = json.loads(info_path.read_text())
            if info.get("v") == LOGO_VERSION:
                return info
            if img_path.exists():  # kept from before: look at it again (and trim it)
                raw = img_path.read_bytes()
                if knockout:
                    raw = _knockout(raw)
                if whiten_right:
                    raw = _whiten_right(raw)
                mode, edge, raw = _logo_look(raw)
                img_path.write_bytes(raw)
                info.update(mode=mode, edge=edge, v=LOGO_VERSION)
                info_path.write_text(json.dumps(info))
                return info
        except Exception:
            pass
    LOGO_DIR.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": WIKI_UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = r.read()
    info = {"src": f"/logo/{key}", "mode": "light", "edge": "", "v": LOGO_VERSION}
    try:
        if knockout:
            data = _knockout(data)
        if whiten_right:
            data = _whiten_right(data)
        info["mode"], info["edge"], data = _logo_look(data)
    except Exception as e:
        print(f"[ember-feed] logo {url[:60]}: kept as it is ({e})", flush=True)
    img_path.write_bytes(data)
    info_path.write_text(json.dumps(info))
    return info


def _service_logos():
    out = {}
    for region in ("US", "GB"):
        try:
            for x in _tmdb("/watch/providers/movie", watch_region=region).get("results", []):
                out.setdefault(x.get("provider_name", "").lower(), _img(x.get("logo_path"), "w154"))
        except Exception:
            pass
    return out


def _build_tiles():
    try:
        man = _addon_json("/manifest.json")
    except Exception as e:
        print(f"[ember-feed] tiles: lists addon unreachable ({e}); using TMDB tiles", flush=True)
        return _build_tmdb_tiles()
    cats = [c for c in man.get("catalogs", []) if c.get("type") in ("movie", "series")
            and not any(x.get("isRequired") for x in c.get("extra", []))]
    merged_into = {src.lower(): title for title, srcs in MERGE.items() for src in srcs}
    tmdb_ok = bool(_tmdb_creds())  # from config.json, or found in your addon's .env
    home, hero, tiles = [], [], {}
    for c in cats:
        name = (c.get("name") or c["id"]).strip()
        box = _classify(name, tmdb_ok)
        if name.lower() == "hero":
            hero.append({"type": c["type"], "id": c["id"]})
            continue
        if box == "home":
            home.append({"type": c["type"], "id": c["id"], "name": name,
                         "style": "continue" if re.search(r"pick up|left off|continue", name, re.I)
                         else "top10" if re.search(r"\btop\b", name, re.I) else "row"})
            continue
        title = merged_into.get(name.lower(), name)
        t = tiles.setdefault((box, title), {"kind": "cat", "id": _slug(title), "title": title, "box": box, "cats": {}})
        t["cats"].setdefault(c["type"], []).append({"type": c["type"], "id": c["id"],
                                                     "skip": any(x.get("name") == "skip" for x in c.get("extra", []))})
    # Franchises: film series of six or more only. A list with fewer films goes (Toy Story, Indiana Jones); the big
    # series you don't have a list for come in from TMDB.
    fr = [t for t in tiles.values() if t["box"] == "franchises" and t["cats"].get("movie")]
    def film_ids(t):
        ids = set()
        for c in t["cats"]["movie"]:
            ids |= {m.get("id") for m in _cat_metas(c) if m.get("id")}
        return ids
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        fr_ids = list(ex.map(film_ids, fr))
    have_ids, have_names = set(), set()
    for t, ids in zip(fr, fr_ids):
        if 0 < len(ids) < FRANCHISE_MIN:
            print(f"[ember-feed] tiles: leaving out {t['title']} ({len(ids)} films)", flush=True)
            del tiles[(t["box"], t["title"])]
            continue
        have_ids |= ids
        have_names.add(_norm_title(t["title"]))
    extra = []
    if tmdb_ok:
        try:
            for c in big_series():
                if _norm_title(c["title"]) in have_names or _norm_title(c["wiki"]) in have_names:
                    continue
                with concurrent.futures.ThreadPoolExecutor(6) as ex:
                    imdbs = [x for x in ex.map(lambda p: _imdb_for("movie", p["id"]), c["parts"][:8]) if x]
                if len(set(imdbs) & have_ids) >= 2:     # already one of yours under another name
                    continue
                extra.append({"kind": "collection", "id": c["id"], "title": c["title"], "box": "franchises", "cats": {},
                              "types": ["movie"], "image": c["image"], "wiki": c["wiki"]})
        except Exception as e:
            print(f"[ember-feed] tiles: extra franchises failed: {e}", flush=True)
    # Artwork: the top title of each list (a different one per tile where possible), logos and faces from TMDB.
    tl = list(tiles.values())
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        firsts = list(ex.map(lambda t: _cat_metas((t["cats"].get("movie") or t["cats"].get("series"))[0])[:12], tl))
    used = set()
    tops = {}
    for t, metas in zip(tl, firsts):
        tops[t["id"]] = metas
        m = next((x for x in metas if x.get("id") not in used and _bg(x)), metas[0] if metas else None)
        if m:
            used.add(m.get("id"))
            t["image"] = _bg(m)
    logos = _service_logos() if tmdb_ok else {}
    def art(t):
        if t["box"] == "services":
            sk = _svc_key(t["title"])
            pname = SERVICE_NAMES.get(sk, t["title"])
            t["colour"] = SERVICE_COLOURS.get(pname, "#1E1A17")
            # the wordmark (NETFLIX, prime video...) from Wikidata; TMDB's square app icon if there isn't one
            for article in SERVICE_WIKI.get(sk, t["title"]).split("|"):
                t["logo"] = _wikidata_logo(article)
                if t["logo"]:
                    t["logo_kind"] = "wordmark"
                    break
            if not t.get("logo"):
                t["logo"] = logos.get(pname.lower()) or next((v for k, v in logos.items() if k.startswith(pname.lower())), "")
                t["logo_kind"] = "icon"
        elif t["box"] == "people" and tmdb_ok:
            try:
                q = PERSON_PHOTO.get(t["title"].lower(), t["title"])
                p = (_tmdb("/search/person", query=q).get("results") or [None])[0]
                if p and p.get("profile_path"):
                    t["image"] = _img(p["profile_path"], "w342")
            except Exception:
                pass
        elif t["box"] in ("kids", "acclaim"):
            for article in WIKI_LOGO.get(t["title"].lower(), t["title"]).split("|"):  # first article that has a logo
                t["logo"] = _wikidata_logo(article)
                if t["logo"]:
                    break
        elif t["box"] == "franchises":
            for article in (t.get("wiki") or FRANCHISE_WIKI.get(t["title"].lower(), t["title"])).split("|"):
                t["logo"] = _wikidata_logo(article)
                if t["logo"]:
                    break
            if not t.get("logo") and tmdb_ok:
                t["logo"] = _franchise_logo(t["title"], tops.get(t["id"], []))
        elif t["box"] in ("studios", "animation") and tmdb_ok:
            try:
                q = STUDIO_QUERY.get(t["title"].lower(), t["title"])
                res = _tmdb("/search/company", query=q).get("results", [])
                co = next((x for x in res if x["name"].lower() == q.lower() and x.get("logo_path")), None) \
                    or next((x for x in res if x.get("logo_path")), None)
                if co:
                    t["logo"] = _img(co["logo_path"], "w300")
            except Exception:
                pass
        if t["box"] in ("studios", "animation") and not t.get("logo"):
            t["logo"] = _wikidata_logo(t["title"])
        if t.get("logo"):
            try:
                info = _logo(t["logo"], knockout=t.get("logo_kind") == "icon" or t["box"] == "franchises",
                             whiten_right=t["title"].lower() in ("marvel studios", "dc studios"))
                t["logo"], t["logo_mode"] = info["src"], info["mode"]
                if t["box"] == "services" and info.get("edge") and t.get("logo_kind") == "icon":
                    t["colour"] = info["edge"]
            except Exception as e:
                print(f"[ember-feed] logo for {t['title']} failed: {e}", flush=True)

    tl += extra
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        list(ex.map(art, tl))
    groups = []
    for key, title, style in TILE_ORDER:
        its = [{k: v for k, v in t.items() if k not in ("cats", "wiki")}
               | {"types": t.get("types") or [x for x in ("movie", "series") if x in t["cats"]]}
               for t in tl if t["box"] == key]
        if key == "franchises":
            its.sort(key=lambda t: re.sub(r"^(the|a) ", "", t["title"].lower()))
        if key == "acclaim":   # Rotten Tomatoes first, the rest as they were
            its.sort(key=lambda t: 0 if re.search(r"rotten|tomato", t["title"], re.I) else 1)
        if its:
            groups.append({"title": title, "style": style, "tiles": its})
    _TILE_CATS.clear()
    _TILE_CATS.update({t["id"]: t["cats"] for t in tl})
    return {"groups": groups, "home": home, "hero": hero, "source": "lists"}


_TILE_CATS = {}


def _year(m):
    for k in ("releaseInfo", "year", "released"):
        y = re.search(r"(18|19|20)\d\d", str(m.get(k) or ""))
        if y:
            return int(y.group(0))
    return 0


def _rating(m):
    try:
        return float(m.get("imdbRating") or 0)
    except (TypeError, ValueError):
        return 0.0


SORTS = {"new": (lambda m: (_year(m) == 0, -_year(m))), "old": (lambda m: (_year(m) == 0, _year(m))),
         "rating": (lambda m: -_rating(m)), "az": (lambda m: re.sub(r"^(the|a|an) ", "", (m.get("name") or "").lower()))}


def _tile_meta(tid):
    for g in browse_tiles().get("groups", []):
        for t in g.get("tiles", []):
            if t.get("id") == tid:
                return t
    return {}


def _provider_id(name, k):
    """A service's TMDB watch-provider id (and its region): GB first, then US (for Hulu, Peacock...)."""
    want = SERVICE_NAMES.get(name.lower().strip(), name).lower()
    def build():
        for region in ("GB", "US"):
            for x in _tmdb(f"/watch/providers/{k}", watch_region=region).get("results", []):
                pn = x.get("provider_name", "").lower()
                if pn == want or pn == name.lower() or pn.replace(" plus", "+") == name.lower():
                    return [x["provider_id"], region]
        return [0, ""]
    return cached(f"provider:{k}:{want}", 7 * 86400, build)


def _tile_more_params(tid, typ):
    """TMDB filters to carry a tile on once your lists run out: a service by what's on it, a genre by its genre,
    a decade by its years. None for tiles that are a fixed list (franchises, awards, people...)."""
    t = _tile_meta(tid)
    title, box = t.get("title", ""), t.get("box", "")
    k = "movie" if typ == "movie" else "tv"
    if box == "services":
        pid, region = _provider_id(title, k)
        return {"with_watch_providers": pid, "watch_region": region} if pid else None
    if box in ("genres", "kids"):
        for name, gid in GENRES[k] + ([("Science Fiction", 878), ("Mystery", 9648), ("Family", 10751), ("Western", 37), ("History", 36),
                                        ("Music", 10402), ("Adventure", 12)] if k == "movie" else [("Family", 10751), ("Kids", 10762),
                                        ("Western", 37), ("War", 10768), ("Fantasy", 10765), ("Thriller", 9648)]):
            if re.search(r"\b" + re.escape(name.split()[0]) + r"\b", title, re.I):
                return {"with_genres": gid, "vote_count.gte": 80}
        if box == "kids":
            return {"with_genres": 10751 if k == "movie" else 10762}
        return None
    if box == "decades":
        m = re.search(r"(19|20)(\d)0", title)
        if m:
            y = int(m.group(1) + m.group(2) + "0")
            f = "primary_release_date" if k == "movie" else "first_air_date"
            return {f + ".gte": f"{y}-01-01", f + ".lte": f"{y + 9}-12-31", "vote_count.gte": 150}
    return None


_tile_lists = {}
_tile_lists_lock = threading.Lock()
PAGE = 100


def _tile_list(tid, typ, cats, need):
    """This tile's titles in order, at least `need` long where it can be: all of your lists' titles, then (once they
    run out) TMDB's for the same service, genre or decade. Kept for an hour and grown as you page through."""
    key = f"{tid}:{typ}"
    with _tile_lists_lock:
        st = _tile_lists.get(key)
        if not st or time.time() - st["at"] > 3600:
            st = _tile_lists[key] = {"at": time.time(), "list": [], "seen": set(), "lists_done": False, "tmdb_page": 0,
                                     "done": False, "lock": threading.Lock()}
    with st["lock"]:
        if not st["lists_done"]:
            for c in cats:
                at = 0
                while len(st["list"]) < 3000:
                    page = _cat_metas(c, at)
                    fresh = [m for m in page if m.get("id") not in st["seen"]]
                    for m in fresh:
                        st["seen"].add(m.get("id"))
                        st["list"].append({**m, "type": m.get("type") or c["type"]})
                    if not fresh or len(page) < 10:
                        break
                    at += len(page)
            st["lists_done"] = True
        more = None if st["done"] else _tile_more_params(tid, typ)
        if more is None:
            st["done"] = True
        k = "movie" if typ == "movie" else "tv"
        while not st["done"] and len(st["list"]) < need and st["tmdb_page"] < 40:
            st["tmdb_page"] += 1
            try:
                r = _tmdb(f"/discover/{k}", sort_by="popularity.desc", page=st["tmdb_page"], **more)
            except Exception:
                st["done"] = True
                break
            for m in _to_metas(r.get("results", []), k):
                if m["id"] not in st["seen"]:
                    st["seen"].add(m["id"])
                    st["list"].append(m)
            if st["tmdb_page"] >= r.get("total_pages", 1):
                st["done"] = True
        return st["list"], st["done"]


def browse_cat(tid, typ="movie", skip=0, sort="", unseen=False):
    """The titles behind one of your own tiles: its catalogues for that type, merged, without repeats, and then more
    from TMDB once they run out (services, genres, decades). unseen: leave out what you've watched.
    With a sort, the whole list (up to 600) is fetched and sorted, in one go."""
    if not _TILE_CATS:
        browse_tiles()
    cats = _TILE_CATS.get(tid, {}).get("movie" if typ == "movie" else "series", [])
    if not cats:
        return {"metas": [], "more": False}
    seen_items = {}
    if unseen:
        try:
            seen_items = watched_status().get("items", {})
        except Exception:
            seen_items = {}
    keep = lambda m: not unseen or seen_items.get(m.get("id")) != "done"

    if sort in SORTS:
        def build_all():
            out, _ = _tile_list(tid, typ, cats, 600)
            out = list(out[:600])
            out.sort(key=SORTS[sort])
            return out
        return {"metas": [m for m in cached(f"browse:cat:{tid}:{typ}:all:{sort}", 3600, build_all) if keep(m)], "more": False}

    if not unseen:
        lst, done = _tile_list(tid, typ, cats, skip + PAGE)
        return {"metas": lst[skip:skip + PAGE], "more": skip + PAGE < len(lst) or not done}
    # leaving out what you've watched: grow the list until there's a full page of the rest
    need = skip + PAGE
    while True:
        lst, done = _tile_list(tid, typ, cats, need)
        rest = [m for m in lst if keep(m)]
        if len(rest) >= skip + PAGE or done:
            return {"metas": rest[skip:skip + PAGE], "more": skip + PAGE < len(rest) or not done}
        need = len(lst) + PAGE


def _release_one(imdb):
    """{"s": "cinema" | "soon" | "", "d": "YYYY-MM-DD"} for one title, from TMDB's release dates (UK, else US).
    cinema: out at the cinema but not yet to watch at home (d = its digital date, if known)
    soon:   not out yet (d = when it comes out)"""
    today = datetime.now(TZ).date().isoformat()
    if imdb.startswith("tmdb:"):   # upcoming titles in some lists only have a TMDB id
        tid = imdb.split(":", 1)[1]
        try:
            mv, tv = _tmdb(f"/movie/{tid}"), None
        except Exception:
            mv, tv = None, _tmdb(f"/tv/{tid}")
    else:
        found = _tmdb(f"/find/{imdb}", external_source="imdb_id")
        tv = (found.get("tv_results") or [None])[0]
        mv = (found.get("movie_results") or [None])[0]
    if tv and not mv:
        first = tv.get("first_air_date") or ""
        return {"s": "soon", "d": first} if first and first > today else {"s": "", "d": ""}
    if not mv:
        return {"s": "", "d": ""}
    rd = _tmdb(f"/movie/{mv['id']}/release_dates").get("results", [])
    def dates(country, kinds):
        for c in rd:
            if c.get("iso_3166_1") == country:
                ds = sorted((x.get("release_date") or "")[:10] for x in c.get("release_dates", []) if x.get("type") in kinds)
                return [d for d in ds if d]
        return []
    cinema = dates("GB", (2, 3)) or dates("US", (2, 3))
    home = dates("GB", (4, 5, 6)) or dates("US", (4, 5, 6))
    first_home = home[0] if home else ""
    if first_home and first_home <= today:
        return {"s": "", "d": ""}  # you can watch it at home
    if cinema and cinema[0] > today:
        return {"s": "soon", "d": cinema[0]}
    if not cinema and not home:
        rel = mv.get("release_date") or ""
        return {"s": "soon", "d": rel} if rel and rel > today else {"s": "", "d": ""}
    if cinema and cinema[0] <= today:
        days = (datetime.now(TZ).date() - datetime.fromisoformat(cinema[0]).date()).days
        if days <= 180:
            return {"s": "cinema", "d": first_home}
    if first_home and first_home > today:
        return {"s": "soon", "d": first_home}
    return {"s": "", "d": ""}


def release_status(body):
    """For the labels on posters: {imdb: {"s", "d"}} for the ids asked about (recent titles only, kept for 12 hours)."""
    ids = [i for i in (body.get("ids") or [])[:150] if isinstance(i, str) and
           ((i.startswith("tt") and i[2:].isdigit()) or (i.startswith("tmdb:") and i[5:].isdigit()))]
    now = int(time.time())
    with _db_lock:
        db().execute("CREATE TABLE IF NOT EXISTS release_cache (imdb TEXT PRIMARY KEY, s TEXT, d TEXT, at INTEGER)")
        marks = ",".join("?" * len(ids)) or "''"
        have = {r[0]: {"s": r[1], "d": r[2]} for r in db().execute(
            "SELECT imdb, s, d, at FROM release_cache WHERE imdb IN (" + marks + ")", ids).fetchall()
            if now - r[3] < 12 * 3600}
    todo = [i for i in ids if i not in have]
    if todo and _tmdb_creds():
        def one(i):
            try:
                return i, _release_one(i)
            except Exception:
                return i, None
        with concurrent.futures.ThreadPoolExecutor(8) as ex:
            got = [x for x in ex.map(one, todo) if x[1] is not None]
        with _db_lock:
            db().executemany("INSERT OR REPLACE INTO release_cache VALUES (?, ?, ?, ?)", [(i, r["s"], r["d"], now) for i, r in got])
            db().commit()
        have.update(dict(got))
    return {"items": {i: r for i, r in have.items() if r.get("s")}}


def similar(typ, imdb):
    """'You may also like' for a film or show: TMDB's recommendations (people who liked this also liked),
    topped up with its 'similar' list if that's short. Cached for a day."""
    kind = "movie" if typ == "movie" else "tv"

    def build():
        found = _tmdb(f"/find/{imdb}", external_source="imdb_id")
        hits = found.get("movie_results" if kind == "movie" else "tv_results") or []
        if not hits:
            return {"metas": []}
        tid = hits[0]["id"]
        res = _tmdb(f"/{kind}/{tid}/recommendations").get("results", [])
        if len(res) < 12:
            seen = {r["id"] for r in res}
            res += [r for r in _tmdb(f"/{kind}/{tid}/similar").get("results", []) if r["id"] not in seen]
        res = [r for r in res if r.get("poster_path") and (r.get("vote_count") or 0) >= 20][:20]
        return {"metas": [m for m in _to_metas(res, kind) if m["id"] != imdb]}
    try:
        return cached(f"similar:{kind}:{imdb}", 24 * 3600, build)
    except Exception as e:
        return {"metas": [], "error": str(e)}


def trailer(typ, imdb):
    """The YouTube id of a film's or show's trailer (TMDB): an official English trailer first, then any trailer,
    then a teaser. Cached for a week."""
    kind = "movie" if typ == "movie" else "tv"

    def build():
        found = _tmdb(f"/find/{imdb}", external_source="imdb_id")
        hits = found.get("movie_results" if kind == "movie" else "tv_results") or []
        if not hits:
            return {"yt": ""}
        vids = [v for v in _tmdb(f"/{kind}/{hits[0]['id']}/videos").get("results", [])
                if v.get("site") == "YouTube" and re.fullmatch(r"[A-Za-z0-9_-]{6,20}", v.get("key") or "")]
        order = {"Trailer": 0, "Teaser": 1}
        vids = sorted((v for v in vids if v.get("type") in order),
                      key=lambda v: (order[v["type"]], not v.get("official"), v.get("iso_639_1") != "en"))
        return {"yt": vids[0]["key"] if vids else ""}
    try:
        return cached(f"trailer:{kind}:{imdb}", 7 * 24 * 3600, build)
    except Exception as e:
        return {"yt": "", "error": str(e)}


def _ytdlp():
    # the one youtube-setup.sh keeps up to date first (the system's own is usually too old for YouTube)
    mine = Path.home() / ".local/bin/yt-dlp"
    exe = str(mine) if mine.exists() else (shutil.which("yt-dlp") or "")
    return [exe] if exe and Path(exe).exists() else ["python3", "-m", "yt_dlp"]


def trailer_play(typ, imdb):
    """A playable stream of the trailer (yt-dlp on the Pi): Ember for Apple TV plays it in its own player.
    YouTube's links are tied to the address that asked, which is your home's, so the TV can use them. Kept 3 hours."""
    yt = trailer(typ, imdb).get("yt", "")
    if not yt:
        return {"yt": "", "url": ""}

    def build():
        cmd = _ytdlp() + ["-g", "--no-warnings", "--no-playlist",
                          "-f", "best[height<=1080][vcodec!=none][acodec!=none]/best",
                          f"https://www.youtube.com/watch?v={yt}"]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        urls = [u for u in out.stdout.split() if u.startswith("http")]
        if not urls:
            raise RuntimeError((out.stderr or "yt-dlp found nothing").strip().splitlines()[-1][:200])
        return {"yt": yt, "url": urls[0]}
    try:
        return cached(f"trailerplay:{yt}", 3 * 3600, build)
    except Exception as e:
        return {"yt": yt, "url": "", "error": str(e)}


# ------------------------------------------------------------------ YouTube, inside Ember (Apple TV)
# yt-dlp on the Pi does the YouTube side: your recommendations, subscriptions, Watch later and history (with your
# YouTube sign-in, ~/ember-feed/yt-cookies.txt, set up by lucapi/youtube-setup.sh), search, channels, and the video's
# own streams, which Ember's player plays directly (no YouTube player, so no ads). SponsorBlock skips sponsor bits.
# YouTube's stream links are tied to your home's address, so the Apple TV can use them; kept a couple of hours.
YT_COOKIES = HERE / "yt-cookies.txt"
YT_PROGRESS = HERE / "yt-progress.json"
YT_FEEDS = {"home": ":ytrec", "subs": ":ytsubs", "later": ":ytwatchlater", "history": ":ythis"}
YT_FORMAT = "bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b"
_yt_cookie_lock = threading.Lock()   # yt-dlp writes the sign-in back when it's done: one at a time
_yt_prog_lock = threading.Lock()
_yt_marked = {}


def _yt_cmd(*args, cookies=False):
    cmd = _ytdlp() + ["--no-warnings", "--ignore-config"]
    deno = Path.home() / ".deno/bin/deno"
    if deno.exists():
        cmd += ["--js-runtimes", f"deno:{deno}"]
    if cookies and YT_COOKIES.exists():
        cmd += ["--cookies", str(YT_COOKIES)]
    return cmd + list(args)


def _yt_run(args, cookies=False, timeout=90):
    def go():
        out = subprocess.run(_yt_cmd(*args, cookies=cookies), capture_output=True, text=True, timeout=timeout)
        if out.returncode != 0 and not out.stdout.strip():
            raise RuntimeError(((out.stderr or "yt-dlp failed").strip().splitlines() or ["yt-dlp failed"])[-1][:300])
        return json.loads(out.stdout)
    if cookies and YT_COOKIES.exists():
        with _yt_cookie_lock:
            return go()
    return go()


def _yt_progress():
    try:
        return json.loads(YT_PROGRESS.read_text())
    except Exception:
        return {}


def _yt_ago(e):
    ts = e.get("timestamp") or e.get("release_timestamp")
    if not ts and e.get("upload_date"):
        try:
            ts = datetime.strptime(e["upload_date"], "%Y%m%d").timestamp()
        except Exception:
            ts = None
    if not ts:
        return ""
    d = max(0, time.time() - ts)
    for secs, word in ((31536000, "year"), (2592000, "month"), (604800, "week"), (86400, "day"), (3600, "hour"), (60, "minute")):
        if d >= secs:
            n = int(d // secs)
            return f"{n} {word}{'' if n == 1 else 's'} ago"
    return "just now"


def _yt_views(n):
    if not n:
        return ""
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= div:
            v = n / div
            return f"{v:.1f}".rstrip("0").rstrip(".") + suf + " views" if v < 10 else f"{int(v)}{suf} views"
    return f"{int(n)} view{'' if n == 1 else 's'}"


def _yt_item(e, prog):
    vid = e.get("id") or ""
    url = e.get("url") or ""
    if not re.fullmatch(r"[\w-]{11}", vid) or "/shorts/" in url:
        return None
    dur = e.get("duration")
    live = e.get("live_status") in ("is_live", "is_upcoming") or e.get("is_live")
    p = prog.get(vid) or {}
    frac = 0.0
    if p.get("duration"):
        frac = 1.0 if p.get("finished") else min(1.0, float(p.get("position", 0)) / float(p["duration"]))
    return {"id": vid, "title": e.get("title") or "", "channel": e.get("channel") or e.get("uploader") or "",
            "channel_id": e.get("channel_id") or e.get("uploader_id") or "", "duration": dur,
            "views": _yt_views(e.get("view_count")), "ago": _yt_ago(e), "live": bool(live),
            "upcoming": e.get("live_status") == "is_upcoming",
            "thumb": f"https://i.ytimg.com/vi/{vid}/hq720.jpg", "thumb2": f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg",
            "progress": round(frac, 3)}


def _yt_list(target, n=72, cookies=False):
    j = _yt_run(["--flat-playlist", "-J", "--playlist-end", str(n), target], cookies=cookies)
    prog = _yt_progress()
    items = [x for x in (_yt_item(e, prog) for e in (j.get("entries") or []) if isinstance(e, dict)) if x]
    return {"items": items, "name": j.get("channel") or j.get("title") or ""}


def yt_feed(which):
    if which not in YT_FEEDS:
        return {"items": [], "error": "unknown feed"}
    if not YT_COOKIES.exists():
        return {"items": [], "error": "YouTube isn't signed in on lucapi yet (run lucapi/youtube-setup.sh)"}
    ttl = {"home": 900, "subs": 600, "later": 120, "history": 60}[which]
    try:
        r = cached(f"yt:{which}", ttl, lambda: _yt_list(YT_FEEDS[which], 90 if which == "home" else 72, cookies=True))
    except Exception as e:
        return {"items": [], "error": str(e)}
    prog = _yt_progress()   # the red bars as they are now, not as they were when the list was fetched
    for it in r["items"]:
        p = prog.get(it["id"]) or {}
        if p.get("duration"):
            it["progress"] = 1.0 if p.get("finished") else round(min(1.0, float(p.get("position", 0)) / float(p["duration"])), 3)
    return r


def yt_search(q):
    q = q.strip()[:120]
    if not q:
        return {"items": []}
    try:
        return cached(f"yt:search:{q.lower()}", 1800, lambda: _yt_list(f"ytsearch40:{q}", 40))
    except Exception as e:
        return {"items": [], "error": str(e)}


def yt_channel(cid):
    try:
        return cached(f"yt:channel:{cid}", 1800, lambda: _yt_list(f"https://www.youtube.com/channel/{cid}/videos", 60))
    except Exception as e:
        return {"items": [], "error": str(e)}


def _yt_sponsor(vid):
    """SponsorBlock: the paid-for bits other viewers marked (sponsor reads, self-promotion), to skip."""
    try:
        cats = urllib.parse.quote(json.dumps(["sponsor", "selfpromo"]))
        segs = json.loads(http_get(f"https://sponsor.ajay.app/api/skipSegments?videoID={vid}&categories={cats}", timeout=6))
        return [[float(x["segment"][0]), float(x["segment"][1])] for x in segs if x.get("actionType", "skip") == "skip"]
    except Exception:
        return []   # 404: nothing marked


def _yt_resolve(vid):
    url = f"https://www.youtube.com/watch?v={vid}"
    try:
        j = _yt_run(["-J", "--no-playlist", "-f", YT_FORMAT, url])
    except Exception:
        j = _yt_run(["-J", "--no-playlist", "-f", YT_FORMAT, url], cookies=True)   # age-restricted and the like
    fmts = j.get("requested_formats") or []
    video = fmts[0]["url"] if fmts else j.get("url", "")
    audio = fmts[1]["url"] if len(fmts) > 1 else ""
    if not video:
        raise RuntimeError("no stream found")
    return {"id": vid, "video": video, "audio": audio, "title": j.get("title") or "", "channel": j.get("channel") or "",
            "channel_id": j.get("channel_id") or "", "duration": j.get("duration"), "live": bool(j.get("is_live")),
            "height": (fmts[0] if fmts else j).get("height"), "sponsor": _yt_sponsor(vid),
            "thumb": f"https://i.ytimg.com/vi/{vid}/hq720.jpg", "description": (j.get("description") or "")[:600]}


def yt_play(vid):
    try:
        r = dict(cached(f"yt:play:{vid}", 2 * 3600, lambda: _yt_resolve(vid)))
    except Exception as e:
        return {"error": str(e)}
    p = _yt_progress().get(vid) or {}
    pos = float(p.get("position", 0))
    dur = float(p.get("duration") or r.get("duration") or 0)
    r["position"] = pos if (not p.get("finished") and pos > 15 and (not dur or pos < dur - 20)) else 0
    return r


def yt_prep(vid):
    """Looked at a video for a moment: get its streams ready, so it starts quickly if it's picked."""
    threading.Thread(target=lambda: yt_play(vid), daemon=True).start()
    return {"ok": True}


def yt_progress_report(body):
    vid = str(body.get("id", ""))
    if not re.fullmatch(r"[\w-]{11}", vid):
        return {"error": "bad id"}
    with _yt_prog_lock:
        prog = _yt_progress()
        prog[vid] = {"position": float(body.get("position", 0)), "duration": float(body.get("duration") or 0),
                     "finished": bool(body.get("finished")), "at": time.time()}
        if len(prog) > 3000:   # the oldest go
            for k in sorted(prog, key=lambda k: prog[k].get("at", 0))[:500]:
                prog.pop(k, None)
        YT_PROGRESS.write_text(json.dumps(prog))
    # into your YouTube history (what the recommendations learn from), once you've watched a bit
    if float(body.get("position", 0)) > 20 and YT_COOKIES.exists() and time.time() - _yt_marked.get(vid, 0) > 6 * 3600:
        _yt_marked[vid] = time.time()

        def mark():
            try:
                subprocess.run(_yt_cmd("--mark-watched", "--simulate", "--no-playlist", "-f", "ba/b",
                                       f"https://www.youtube.com/watch?v={vid}", cookies=True),
                               capture_output=True, timeout=120)
                with _cache_lock:
                    _cache.pop("yt:history", None)
            except Exception as e:
                print(f"[ember-feed] youtube: couldn't add {vid} to history: {e}", flush=True)
        threading.Thread(target=mark, daemon=True).start()
    return {"ok": True}


def yt_status():
    try:
        v = subprocess.run(_ytdlp() + ["--version"], capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:
        v = ""
    return {"signed_in": YT_COOKIES.exists(), "ytdlp": v, "deno": (Path.home() / ".deno/bin/deno").exists()}


CLIENT_LOG = HERE / "client.log"


def client_log_add(body):
    """What the apps were doing (Ember for Apple TV sends its steps and any crash here), for working out what went wrong."""
    dev = str(body.get("device", "?"))[:30]
    lines = [str(x)[:2000] for x in (body.get("lines") or [])][:400]
    if not lines:
        return {"ok": True}
    stamp = datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
    with _db_lock:
        old = CLIENT_LOG.read_text(errors="replace").splitlines()[-3000:] if CLIENT_LOG.exists() else []
        CLIENT_LOG.write_text("\n".join(old + [f"{stamp} [{dev}] {l}" for l in lines]) + "\n")
    return {"ok": True}


def client_log():
    lines = CLIENT_LOG.read_text(errors="replace").splitlines()[-400:] if CLIENT_LOG.exists() else []
    return {"lines": lines}


# ------------------------------------------------------------------ "Report a problem" (the player's button)
# What the player was doing at that moment, plus the last few minutes of the apps' log, saved on the Pi
# (~/ember-feed/reports) and, when set up (lucapi/report-setup.sh), sent to your private GitHub repo for Claude to
# read. Stream links are cut down to their site's name first: they carry your debrid account in them.
REPORTS = HERE / "reports"


def _no_links(s):
    return re.sub(r"https?://[^\s\"'<>]+", lambda m: "<" + (urllib.parse.urlparse(m.group(0)).netloc or "link") + ">", s)


def report_problem(body):
    REPORTS.mkdir(exist_ok=True)
    stamp = datetime.now(TZ).strftime("%Y-%m-%d_%H-%M-%S")
    dev = re.sub(r"[^\w-]", "", str(body.get("device", "device")))[:20] or "device"
    try:
        tail = CLIENT_LOG.read_text(errors="replace").splitlines()[-250:]
    except OSError:
        tail = []
    rep = {"at": stamp, "device": dev, "state": json.loads(_no_links(json.dumps(body.get("state") or {}))),
           "log": [_no_links(l) for l in tail]}
    name = f"{stamp}_{dev}.json"
    (REPORTS / name).write_text(json.dumps(rep, indent=1))
    for old in sorted(REPORTS.glob("*.json"))[:-60]:   # the newest 60 are kept
        old.unlink()
    threading.Thread(target=_report_send, args=(name, rep), daemon=True).start()
    print(f"[ember-feed] problem report saved: {name}", flush=True)
    return {"ok": True, "name": name}


def _report_send(name, rep):
    g = CFG.get("github") or {}
    if not g.get("token") or not g.get("repo"):
        return
    try:
        import base64
        req = urllib.request.Request(
            f"https://api.github.com/repos/{g['repo']}/contents/reports/{name}", method="PUT",
            data=json.dumps({"message": f"Report from {rep['device']} at {rep['at']}",
                             "content": base64.b64encode(json.dumps(rep, indent=1).encode()).decode()}).encode(),
            headers={"Authorization": f"Bearer {g['token']}", "Accept": "application/vnd.github+json",
                     "User-Agent": "ember-feed"})
        urllib.request.urlopen(req, timeout=20).read()
        print(f"[ember-feed] problem report sent to GitHub: {name}", flush=True)
    except Exception as e:
        print(f"[ember-feed] problem report not sent to GitHub: {e}", flush=True)


def in_cinemas():
    """Films showing in UK cinemas now (TMDB 'now playing', GB): {"items": [imdb, ...]}. Refreshed every 6 hours."""
    def build():
        res = []
        for page in (1, 2, 3, 4, 5):
            r = _tmdb("/movie/now_playing", region="GB", page=page)
            res += r.get("results", [])
            if page >= (r.get("total_pages") or 1):
                break
        with concurrent.futures.ThreadPoolExecutor(8) as ex:
            ids = list(ex.map(lambda x: _imdb_for("movie", x["id"]), res))
        return sorted({i for i in ids if i and i.startswith("tt")})
    try:
        return {"items": cached("cinemas", 6 * 3600, build)}
    except Exception as e:
        return {"items": [], "error": str(e)}


# ---------------------------------------------------------------- your addon's lists, kept warm

_addon_copies = {}          # path -> (fetched at, body, content type)
_addon_refreshing = set()
_addon_lock = threading.Lock()


def _addon_fetch(rest):
    up = CFG["addon_upstream"].rstrip("/")
    try:
        req = urllib.request.Request(up + rest, headers={"User-Agent": "ember-feed/1.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            body, ctype, code = r.read(), r.headers.get("Content-Type", "application/json"), r.status
    except urllib.error.HTTPError as e:
        return e.read(), e.headers.get("Content-Type", "text/plain"), e.code
    if code == 200:
        with _addon_lock:
            _addon_copies[rest] = (time.time(), body, ctype)
    return body, ctype, code


def addon_get(rest):
    """A list (or the manifest) from your addon: the last copy at once if there is one - fetched again in the
    background when it's over a minute old (half a minute for Continue watching) - else fetched now."""
    if not (rest.startswith("/catalog/") or rest.startswith("/manifest.json")):
        return _addon_fetch(rest)
    with _addon_lock:
        hit = _addon_copies.get(rest)
    fresh = 30 if re.search(r"continue|pick|left", rest, re.I) else 60
    if hit and time.time() - hit[0] < 12 * 3600:
        if time.time() - hit[0] > fresh:
            with _addon_lock:
                go = rest not in _addon_refreshing
                _addon_refreshing.add(rest)
            if go:
                def run():
                    try:
                        _addon_fetch(rest)
                    except Exception:
                        pass
                    finally:
                        with _addon_lock:
                            _addon_refreshing.discard(rest)
                threading.Thread(target=run, daemon=True).start()
        return hit[1], hit[2], 200
    return _addon_fetch(rest)


def _keep_home_warm():
    """Every few minutes: Home's lists, Continue watching's next episodes and the collections, fetched ahead,
    so opening Home on any device doesn't wait for your addon or Trakt."""
    time.sleep(30)
    while True:
        try:
            up_next()
            rotation()
            for h in (browse_tiles().get("home") or []):
                if h.get("id") and not str(h["id"]).startswith("ember-col-"):
                    try:
                        _addon_fetch(f"/catalog/{h['type']}/{urllib.parse.quote(h['id'])}.json")
                    except Exception:
                        pass
        except Exception as e:
            print(f"[ember-feed] keeping Home warm: {e}", flush=True)
        time.sleep(180)


def browse_tiles():
    try:
        t = cached("browse:tiles", 24 * 3600, _build_tiles)
    except Exception as e:
        return {"groups": [], "error": str(e)}
    # Home runs: Trending, the Netflix Tops, your "New ... For You" rows, this time round's collections, then the
    # rest. (The apps lift out continue watching, Trending and the Tops themselves and keep the others in this order.)
    rot = rotation()
    if isinstance(t.get("home"), list):
        lifted = lambda h: h.get("style") in ("top10", "continue") or \
            re.search(r"\btop\b|trending|pick up|left off|continue|all.?time", h.get("name", ""), re.I)
        foryou = lambda h: not lifted(h) and re.search(r"for you", h.get("name", ""), re.I)
        home = [h for h in t["home"] if lifted(h)] + [h for h in t["home"] if foryou(h)] + \
               [h for h in t["home"] if not lifted(h) and not foryou(h)]
        at = len([h for h in home if lifted(h) or foryou(h)])
        mine = foryou_home()
        if mine:   # yours take the place of the addon's "New ... For You" rows
            old = [h for h in home if not lifted(h) and re.search(r"^new\b.*for you", h.get("name", ""), re.I)]
            home = [h for h in home if h not in old]
            at -= len(old)
            byl = {r["id"][len("ember-col-byl-"):] for r in _foryou["byl"]}
            rows = [r for r in (rot or {}).get("rows", []) if r["id"][len("ember-col-loved-"):] not in byl]
        else:
            rows = (rot or {}).get("rows", [])
        if rows:
            home[at:at] = [{"type": r["type"], "id": r["id"], "name": r["name"], "style": "row"} for r in rows]
        home[at:at] = mine
        # the Oscar nominations, just after your "for you" rows, until you've watched them all
        if oscar_unwatched():
            home[at:at] = [{"type": "movie", "id": "ember-col-oscars", "name": _oscar["name"], "style": "row"}]
        t = dict(t, home=home)
    return t


# ------------------------------------------------------------------ collections on Home, changing every few days
# Like Netflix's occasional rows: three at a time from a pool - a seasonal one when it's due (Halloween, Christmas...),
# one made from your own watching (because you loved..., more from a director, finishing a franchise), and themes.
# Each needs COLL_MIN titles you haven't watched. They're served as if they were your addon's own lists, so Ember PC,
# Ember TV and Apple TV show them like any other row. Same rows on every device; they change every ROTATE_DAYS days.

ROTATE_DAYS = 3
ROTATE_COUNT = 3
COLL_MIN = 12
# (id, name, type, (from MMDD, to MMDD) or None for any time, TMDB discover filters; "kw" = keyword names, any of)
# The *starred* words are the ones the apps set in the glowing serif italic.
COLLS = [
    ("halloween", "*Halloween* Horror", "movie", ("1001", "1031"), {"kw": ["halloween"], "with_genres": "27"}),
    ("haunted", "Ghosts and *Haunted Houses*", "movie", ("1001", "1031"), {"kw": ["haunted house", "ghost"], "with_genres": "27"}),
    ("dark-nights", "Dark Nights In: *British Crime*", "series", ("1101", "1130"), {"with_origin_country": "GB", "with_genres": "80"}),
    ("christmas", "*Christmas* Films", "movie", ("1125", "1231"), {"kw": ["christmas"]}),
    ("christmas-family", "Christmas for *All the Family*", "movie", ("1201", "1231"), {"kw": ["christmas"], "with_genres": "10751|16"}),
    ("valentines", "Romcoms for *Valentine's*", "movie", ("0201", "0214"), {"with_genres": "10749,35"}),
    ("summer", "Summer *Blockbusters*", "movie", ("0615", "0831"), {"with_genres": "28|12", "vote_count.gte": 6000}),
    ("heist", "*Heist* Films", "movie", None, {"kw": ["heist"]}),
    ("time-travel", "*Time Travel*", "movie", None, {"kw": ["time travel"]}),
    ("twist", "Twist *Endings*", "movie", None, {"kw": ["twist ending", "plot twist"]}),
    ("one-place", "Set in *One Place*", "movie", None, {"kw": ["single location"]}),
    ("road-trip", "Road *Trips*", "movie", None, {"kw": ["road trip"]}),
    ("survival", "*Survival*", "movie", None, {"kw": ["survival"]}),
    ("killer", "On the Trail of *a Killer*", "movie", None, {"kw": ["serial killer"]}),
    ("space", "Lost in *Space*", "movie", None, {"kw": ["space", "outer space", "spacecraft"], "with_genres": "878"}),
    ("ai", "Artificial *Intelligence*", "movie", None, {"kw": ["artificial intelligence (a.i.)", "artificial intelligence"]}),
    ("dystopia", "Dystopian *Futures*", "movie", None, {"kw": ["dystopia"]}),
    ("courtroom", "Courtroom *Dramas*", "movie", None, {"kw": ["courtroom", "lawyer"], "with_genres": "18"}),
    ("spies", "*Spies*", "movie", None, {"kw": ["spy", "espionage"]}),
    ("con", "Con *Artists*", "movie", None, {"kw": ["con artist", "con man"]}),
    ("revenge", "*Revenge*", "movie", None, {"kw": ["revenge"], "with_genres": "28|53|80"}),
    ("coming-of-age", "Coming of *Age*", "movie", None, {"kw": ["coming of age"]}),
    ("true-story", "Based on *a True Story*", "movie", None, {"kw": ["based on true story"]}),
    ("zombies", "*Zombies*", "movie", None, {"kw": ["zombie"]}),
    ("mind-benders", "*Mind-Benders*", "movie", None, {"with_genres": "878,9648"}),
    ("short", "Under *90 Minutes*", "movie", None, {"with_runtime.gte": 70, "with_runtime.lte": 90, "vote_average.gte": 7}),
    ("long", "*Three Hours* Plus", "movie", None, {"with_runtime.gte": 170}),
    ("gems", "Hidden *Gems*", "movie", None, {"vote_average.gte": 7.3, "vote_count.gte": 250, "vote_count.lte": 2500, "sort_by": "vote_average.desc"}),
    ("world", "Foreign-Language *Favourites*", "movie", None, {"with_original_language": "fr|es|ko|ja|it|de|da|sv|no|pt|zh", "vote_average.gte": 7.2}),
    ("brit-comedy", "British *Comedies*", "movie", None, {"with_origin_country": "GB", "with_genres": "35"}),
    ("brit-crime", "British *Crime Dramas*", "series", None, {"with_origin_country": "GB", "with_genres": "80"}),
    ("nordic", "Nordic *Noir*", "series", None, {"with_origin_country": "DK|SE|NO|IS|FI", "with_genres": "80|9648"}),
    ("miniseries", "Finish It in *a Weekend*", "series", None, {"with_type": "2"}),
    ("sitcoms", "Sitcoms to *Binge*", "series", None, {"with_genres": "35", "with_type": "4", "vote_count.gte": 400}),
    ("korean", "Korean *Dramas*", "series", None, {"with_original_language": "ko", "with_genres": "18"}),
    ("anime", "*Anime* Series", "series", None, {"with_original_language": "ja", "with_genres": "16"}),
    ("docuseries", "*Docuseries*", "series", None, {"with_genres": "99", "vote_count.gte": 60}),
    ("true-crime", "*True Crime*", "series", None, {"with_genres": "99", "kw": ["true crime"], "vote_count.gte": 20}),
]
PERSONAL = ["loved", "director", "franchise"]


def _keyword(name):
    def get():
        res = _tmdb("/search/keyword", query=name).get("results", [])
        hit = next((r for r in res if r.get("name", "").lower() == name.lower()), None)
        return hit["id"] if hit else 0
    return cached(f"kw:{name}", 30 * 86400, get)


def _unwatched(metas):
    """Collections include what you've already watched (it shows with its tick), so this keeps everything."""
    return metas


def _coll_theme(c):
    cid, name, typ, _, spec = c
    k = "movie" if typ == "movie" else "tv"
    p = {"sort_by": "popularity.desc", "vote_count.gte": 300 if k == "movie" else 80, "vote_average.gte": 6.6}
    p.update({a: b for a, b in spec.items() if a != "kw"})
    if spec.get("kw"):
        ids = [i for i in (_keyword(w) for w in spec["kw"]) if i]
        if not ids:
            return None
        p["with_keywords"] = "|".join(str(i) for i in ids)
    res = []
    for page in (1, 2):
        res += _tmdb(f"/discover/{k}", **dict(p, page=page)).get("results", [])
    return {"id": cid, "name": name, "type": typ, "metas": _unwatched(_to_metas(res, k))}


def _tmdb_of(imdb, typ):
    f = _tmdb(f"/find/{imdb}", external_source="imdb_id")
    res = (f.get("tv_results") if typ == "series" else f.get("movie_results")) or []
    return res[0] if res else None


def _coll_personal(which, rnd):
    if which == "loved":
        pool = loved_list()[:25]
        rnd.shuffle(pool)
        for x in pool[:4]:
            hit = _tmdb_of(x["imdb"], x["type"])
            if not hit:
                continue
            k = "tv" if x["type"] == "series" else "movie"
            res = []
            for page in (1, 2):
                res += _tmdb(f"/{k}/{hit['id']}/recommendations", page=page).get("results", [])
            metas = _unwatched(_to_metas(res, k))
            if len(metas) >= COLL_MIN:
                return {"id": f"loved-{x['imdb']}", "name": f"Because You Loved {hit.get('title') or hit.get('name')}",
                        "type": x["type"], "metas": metas}
        return None
    if which == "director":
        with _db_lock:
            recent = [r[0] for r in db().execute("SELECT DISTINCT imdb FROM plays WHERE type='movie' ORDER BY ts DESC LIMIT 15")]
        pool = list(dict.fromkeys([x["imdb"] for x in loved_list() if x["type"] == "movie"][:15] + recent))
        rnd.shuffle(pool)
        for imdb in pool[:5]:
            hit = _tmdb_of(imdb, "movie")
            if not hit:
                continue
            crew = _tmdb(f"/movie/{hit['id']}/credits").get("crew", [])
            d = next((c for c in crew if c.get("job") == "Director"), None)
            if not d:
                continue
            films = [c for c in _tmdb(f"/person/{d['id']}/movie_credits").get("crew", [])
                     if c.get("job") == "Director" and c.get("release_date") and (c.get("vote_count") or 0) >= 100]
            films.sort(key=lambda c: -(c.get("popularity") or 0))
            metas = _unwatched(_to_metas(films, "movie"))
            if len(metas) >= 6:
                return {"id": f"director-{d['id']}", "name": f"More from {d['name']}", "type": "movie", "metas": metas}
        return None
    if which == "franchise":
        seen = watched_status().get("items", {})
        out = []
        for c in big_series():
            parts = _to_metas(c["parts"], "movie")
            done = [m for m in parts if seen.get(m["id"]) == "done"]
            if done and len(done) < len(parts):
                out += [m for m in parts if seen.get(m["id"]) != "done"][:6]
        if len(out) >= 6:
            return {"id": "finish-franchise", "name": "Finish the *Franchise*", "type": "movie", "metas": out[:40]}
        return None


def _rotation_period():
    return date.today().toordinal() // ROTATE_DAYS


def _build_rotation():
    period = _rotation_period()
    rnd = random.Random(period)
    today = datetime.now(TZ).strftime("%m%d")
    due = lambda w: (w[0] <= today <= w[1]) if w[0] <= w[1] else (today >= w[0] or today <= w[1])
    seasonal = [c for c in COLLS if c[3] and due(c[3])]
    themes = [c for c in COLLS if not c[3]]
    personal = PERSONAL[:]
    for x in (seasonal, themes, personal):
        rnd.shuffle(x)
    rows = []

    def add(row):
        if row and len(row["metas"]) >= (6 if row["id"].startswith(("director-", "finish-")) else COLL_MIN) \
                and not any(r["id"] == "ember-col-" + row["id"] for r in rows):
            rows.append(dict(row, id="ember-col-" + row["id"], metas=row["metas"][:24]))
            return True
        return False

    def tried(fn, *a):
        try:
            return fn(*a)
        except Exception as e:
            print(f"[ember-feed] collection failed: {e}", flush=True)
            return None
    for c in seasonal:
        if add(tried(_coll_theme, c)):
            break
    for w in personal:
        if add(tried(_coll_personal, w, rnd)):
            break
    for c in themes:
        if len(rows) >= ROTATE_COUNT:
            break
        add(tried(_coll_theme, c))
    print(f"[ember-feed] collections: {', '.join(r['name'] for r in rows)}", flush=True)
    return {"period": period, "rows": rows}


_rot_lock = threading.Lock()


def rotation():
    """This time round's collections, or None while they're first being put together (it happens in the background,
    so Home never waits; they're there next time). Refreshed every 6 hours, so what you watch drops out."""
    key = f"rotation:{_rotation_period()}"
    with _cache_lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < 6 * 3600:
        return hit[1]
    if _rot_lock.acquire(blocking=False):
        def run():
            try:
                v = _build_rotation()
                with _cache_lock:
                    _cache[key] = (time.time(), v)
            except Exception as e:
                print(f"[ember-feed] collections failed: {e}", flush=True)
            finally:
                _rot_lock.release()
        threading.Thread(target=run, daemon=True).start()
    if hit:
        return hit[1]
    with _cache_lock:     # the last time round's, until this one's ready
        old = [v for k, v in _cache.items() if k.startswith("rotation:")]
    return old[-1][1] if old else None



# ------------------------------------------------------------------ Oscar nominations (Home and Films)
# The films nominated at this year's Academy Awards, from Wikipedia's page for the ceremony (it lists every category's
# nominees), matched on TMDB. Until this year's nominations are out (late January) it's last year's. Shown until
# you've watched every one: films you've finished drop out. Best Picture nominees first, then by number of nominations.
_oscar = {"at": 0, "name": "", "films": [], "error": ""}
_OSCAR_SKIP = re.compile(r"short", re.I)          # short films are rarely anywhere to watch


def _ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _oscar_parse(wikitext):
    """{film title: {n, best, cats, won}} from a ceremony page's "Winners and nominees" tables: every table there
    whose headings are award categories (the honorary awards and the tallies have tables of their own)."""
    m = re.search(r"==\s*Winners and nominees\s*==(.*?)(\n==[^=]|\Z)", wikitext, re.S)
    if not m:
        return {}
    sec = m.group(1)

    def head_name(t):
        c = re.search(r"\{\{Academy Awards\|([^|}]+)", t) or re.search(r"\[\[Academy Award for ([^|\]]+)", t)
        return c.group(1).strip() if c else ""

    films = {}
    for table in re.findall(r"\{\|(.*?)\n\|\}", sec, re.S):
        heads, cells = [], []
        for line in table.split("\n"):
            t = line.strip()
            if t.startswith("!"):
                for part in t[1:].split("!!"):                # one or two headings on a line
                    heads.append(head_name(part))
            elif t.startswith("|") and not t.startswith(("|-", "|}", "|+")):
                # a new cell: "|", "| valign=top |", or "| ... | * first nominee" on the same line
                for part in re.split(r"\|\|", t[1:]):
                    cells.append([])
                    rest = part.split("|")[-1].strip() if "|" in part else part.strip()
                    if rest.startswith("*"):
                        cells[-1].append(rest)
            elif t.startswith("*") and cells:
                cells[-1].append(t)
        if not heads or not all(heads):
            continue                                      # not a table of award categories
        cells = [c for c in cells if c] if len([c for c in cells if c]) == len(heads) else cells
        if len(heads) != len(cells):
            print(f"[ember-feed] Oscars: a table with {len(heads)} categories but {len(cells)} lists; pairing the first {min(len(heads), len(cells))}", flush=True)
        for cat, lines in zip(heads, cells):
            if _OSCAR_SKIP.search(cat):
                continue
            best = bool(re.search(r"best picture", cat, re.I))
            seen = set()
            for ln in lines:
                won = "double-dagger" in ln or "\u2021" in ln     # Wikipedia marks the winners
                # a film is in italics: two quote marks, or five for the winner (names in bold have three)
                for q, target, shown in re.findall(r"(?<!')('{2}|'{5})\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", ln):
                    title = (shown or target).strip().strip("'")
                    title = re.sub(r"\s*\((\d{4} )?film\)$", "", title)
                    if not title or title in seen:
                        continue
                    seen.add(title)
                    f = films.setdefault(title, {"n": 0, "best": False, "cats": [], "won": []})
                    f["n"] += 1
                    f["best"] = f["best"] or best
                    f["cats"].append(cat)
                    if won:
                        f["won"].append(cat)
    return films


# the category a poster leads with: the biggest one the film won, else the biggest it's nominated for
_OSCAR_ORDER = ["Best Picture", "Best Director", "Best Actor", "Best Actress", "Best Supporting Actor", "Best Supporting Actress",
                "Best Original Screenplay", "Best Adapted Screenplay", "Best International Feature Film", "Best Animated Feature",
                "Best Documentary Feature Film", "Best Cinematography", "Best Film Editing"]


def _oscar_top(cats):
    return sorted(cats, key=lambda c: _OSCAR_ORDER.index(c) if c in _OSCAR_ORDER else 99)[0] if cats else ""


def _oscar_section(wt):
    m = re.search(r"==\s*Winners and nominees\s*==(.*?)(\n==[^=]|\Z)", wt, re.S)
    return m.group(1)[:3000] if m else ""


def oscar_by_id():
    """Every nominated film's Oscars, by IMDb id: for the details pages and the spotlit cards."""
    return {m["id"]: dict(m["oscars"], kind=m["oscarKind"], top=m["oscarTop"], sub=m["oscarSub"]) for m in _oscar["films"]}


def _oscar_build():
    today = date.today()
    # this year's ceremony once its nominations are on its page, else last year's
    for year in (today.year, today.year - 1):
        n = year - 1928
        page = f"{_ordinal(n)}_Academy_Awards"
        try:
            req = urllib.request.Request(f"https://en.wikipedia.org/w/api.php?action=parse&page={page}&prop=wikitext&format=json&formatversion=2",
                                         headers={"User-Agent": "ember-feed/1.0 (a home media hub; https://github.com/lujorg00/ember-tv)"})
            with urllib.request.urlopen(req, timeout=25) as r:
                raw = r.read()
            wt = json.loads(raw).get("parse", {}).get("wikitext", "")
        except Exception as e:
            _oscar["error"] = f"Wikipedia: {e}"
            continue
        films = _oscar_parse(wt)
        _oscar["tried"] = _oscar.get("tried", {}) | {page: {"chars": len(wt), "films": len(films)}}
        if len(films) < 8:
            continue            # not announced yet
        out = []
        for title, f in sorted(films.items(), key=lambda kv: (not kv[1]["best"], -len(kv[1]["won"]), -kv[1]["n"], kv[0])):
            noms, best = f["n"], f["best"]
            hit = None
            for yr in (year - 1, year - 2, None):
                try:
                    p = {"query": title}
                    if yr:
                        p["primary_release_year"] = yr
                    res = _tmdb("/search/movie", **p).get("results", [])
                except Exception:
                    res = []
                norm = lambda x: re.sub(r"[^a-z0-9]", "", (x or "").lower())
                hit = next((r for r in res if norm(r.get("title")) == norm(title) or norm(r.get("original_title")) == norm(title)), None)
                if hit:
                    break
            if not hit:
                continue
            ms = _to_metas([hit], "movie")
            if not ms:
                continue
            m = ms[0]
            if any(x["id"] == m["id"] for x in out):
                continue
            # short films (their own categories): left out, whatever the page's layout
            try:
                rt = cached(f"oscar-rt:{hit['id']}", 30 * 86400, lambda: _tmdb(f"/movie/{hit['id']}").get("runtime") or 0)
            except Exception:
                rt = 0
            if 0 < rt < 50:
                continue
            wins = f["won"]
            plural = lambda k, w: f"{k} {w}{'s' if k != 1 else ''}"
            # the banner on its poster: WINNER / NOMINEE, the headline category, then the count
            m["oscarKind"] = "Oscar winner" if wins else "Oscar nominee"
            m["oscarTop"] = _oscar_top(wins or f["cats"])
            m["oscarSub"] = (f"{plural(len(wins), 'win')} · {plural(noms, 'nomination')}" if wins else plural(noms, "nomination"))
            what = (f"Won {', '.join(wins)}" + (f"; nominated for {', '.join(c for c in f['cats'] if c not in wins)}" if len(wins) < noms else "")
                    if wins else f"Nominated for {', '.join(f['cats'])}")
            m["oscars"] = {"year": year, "nominations": noms, "bestPicture": best, "categories": f["cats"], "won": wins, "summary": what}
            out.append(m)
        _oscar.update(at=time.time(), name=f"*Oscar* Nominations {year}", films=out, error="", section=_oscar_section(wt))
        print(f"[ember-feed] Oscar nominations {year}: {len(out)} films", flush=True)
        return
    _oscar.update(at=time.time())


def _oscar_loop():
    time.sleep(60)
    while True:
        try:
            _oscar_build()
        except Exception as e:
            _oscar["error"] = str(e)
            print(f"[ember-feed] Oscar nominations: {e}", flush=True)
        # every 6 hours; every hour in late January, so the new nominations show up the day they're announced
        time.sleep(3600 if date.today().month == 1 and date.today().day >= 18 else 6 * 3600)


def oscar_unwatched():
    """The nominated films you haven't finished yet."""
    if not _oscar["films"]:
        return []
    try:
        seen = cached("watched", 900, _watched_status)
    except Exception:
        seen = {}
    return [m for m in _oscar["films"] if seen.get(m["id"]) != "done"]

# ------------------------------------------------------------------ rows tailored to you
# "Because You Loved X": three rows a day (films and a series), each from one of your recent loves - what people who
# loved it also loved, less anything you've watched or already love. They change every day, working through your
# twelve most recent loves. "Picked For You": once a week Claude reads what you love, what you've watched and what you
# rated low, and picks 20 things with a line on why (needs the Anthropic key; without it, the titles most often
# recommended alongside your loves). Both take the place of the "New ... For You" rows on Home.
PICKS_PATH = HERE / "picks.json"
_foryou = {"day": "", "byl": [], "picks": [], "week": "", "why": {}, "error": ""}
_foryou_lock = threading.Lock()


def _name_year(imdb, typ):
    def get():
        hit = _tmdb_of(imdb, typ) or {}
        return [hit.get("title") or hit.get("name") or "", (hit.get("release_date") or hit.get("first_air_date") or "")[:4]]
    try:
        return cached(f"nameyear:{imdb}", 30 * 86400, get)
    except Exception:
        return ["", ""]


def _byl_rows():
    day = date.today().isoformat()
    seen = set(watched_status().get("items", {}).keys())
    loves = loved_list()
    have = {x["imdb"] for x in loves}
    lb = [x for x in _lb_loves() if x["imdb"] not in have]
    # your loves and your Letterboxd 4.5-5 stars, taking turns, newest first
    films = [x for x in loves if x["type"] == "movie"]
    mixed = [x for pair in zip(films, lb) for x in pair] + films[len(lb):] + lb[len(films):]
    loves = mixed + [x for x in loves if x["type"] == "series"]
    loved = {x["imdb"] for x in loves}
    pool = {t: [x for x in loves if x["type"] == t][:12] for t in ("movie", "series")}
    n = date.today().toordinal()
    rows, used = [], set()
    for typ in ("movie", "series", "movie"):
        lst = pool[typ]
        for k in range(len(lst)):
            x = lst[(n * (2 if typ == "movie" else 1) + k + (1 if used else 0)) % len(lst)]
            if x["imdb"] in used:
                continue
            metas = [m for m in similar(typ, x["imdb"]).get("metas", []) if m["id"] not in seen and m["id"] not in loved]
            name = _name_year(x["imdb"], typ)[0]
            if len(metas) >= 8 and name:
                used.add(x["imdb"])
                rows.append({"id": f"ember-col-byl-{x['imdb']}", "type": typ, "name": f"Because You Loved *{name}*", "metas": metas})
                break
    return day, rows


def _claude_json(system, user, max_tokens=2000):
    body = json.dumps({"model": CFG.get("anthropic_model", "claude-haiku-5-5"), "max_tokens": max_tokens,
                       "system": system, "messages": [{"role": "user", "content": user}]}).encode()
    resp = None
    for ver in (CFG.get("anthropic_version") or "2026-10-21", "2023-06-01"):
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, method="POST", headers={
            "x-api-key": _anthropic_key(), "anthropic-version": ver, "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                resp = json.loads(r.read())
            break
        except urllib.error.HTTPError as e:
            raw = e.read()
            if e.code == 400 and b"version" in raw.lower() and ver != "2023-06-01":
                continue
            raise urllib.error.HTTPError(e.url, e.code, e.msg, e.headers, io.BytesIO(raw))
    text = "".join(c.get("text", "") for c in (resp or {}).get("content", []) if isinstance(c, dict))
    return json.loads(text[text.find("{"): text.rfind("}") + 1])


def _trakt_titles(path, key):
    out = []
    try:
        for it in _trakt(path):
            o = it.get(key) or {}
            if o.get("title"):
                out.append(f"{o['title']} ({o.get('year') or '?'})")
    except Exception:
        pass
    return out


def _letterboxd_user():
    u = CFG.get("letterboxd_user", "")
    if not u:   # the addon's own setting
        try:
            env = (Path(CFG.get("trakt", {}).get("addon_dir", str(Path.home() / "lucaddon"))) / ".env").read_text()
            m = re.search(r"^LETTERBOXD_USER=['\"]?([A-Za-z0-9_]+)", env, re.M)
            u = m.group(1) if m else ""
        except Exception:
            u = ""
    return u


def letterboxd_diary():
    """Your public Letterboxd diary (its RSS: the latest ~50 entries): film, year, your stars and your review."""
    user = _letterboxd_user()
    if not user:
        return []

    def get():
        import xml.etree.ElementTree as ET
        import html as _html
        req = urllib.request.Request(f"https://letterboxd.com/{user}/rss/", headers={"User-Agent": "ember-feed/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            root = ET.fromstring(r.read())
        ns = {"lb": "https://letterboxd.com", "tmdb": "https://themoviedb.org"}
        out = []
        for it in root.iter("item"):
            title = it.findtext("lb:filmTitle", "", ns)
            if not title:
                continue   # lists, not films
            desc = it.findtext("description", "") or ""
            text = _html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<p><img[^>]*></p>", "", desc)))
            text = " ".join(text.split())
            text = "" if re.fullmatch(r"Watched on .*", text) else text
            rating = it.findtext("lb:memberRating", "", ns)
            out.append({"title": title, "year": it.findtext("lb:filmYear", "", ns), "stars": float(rating) if rating else None,
                        "liked": it.findtext("lb:memberLike", "", ns) == "Yes", "review": text[:400],
                        "tmdb": it.findtext("tmdb:movieId", "", ns)})
        return out
    try:
        return cached(f"letterboxd:{user}", 3 * 3600, get)
    except Exception as e:
        print(f"[ember-feed] Letterboxd feed failed: {e}", flush=True)
        return []


def _lb_loves():
    """Films you gave 4.5 or 5 stars (or a heart) on Letterboxd, as loves for the Because You Loved rows."""
    out = []
    for d in letterboxd_diary():
        if d["tmdb"] and ((d["stars"] or 0) >= 4.5 or (d["liked"] and (d["stars"] or 4) >= 4)):
            try:
                i = _imdb_for("movie", int(d["tmdb"]))
            except Exception:
                i = ""
            if i and i.startswith("tt"):
                out.append({"imdb": i, "type": "movie"})
    return out


def _picks_build():
    seen = set(watched_status().get("items", {}).keys())
    loves = loved_list()
    loved = {x["imdb"] for x in loves}
    items = []
    if _anthropic_key():
        love_names = [f"{n} ({y})" for n, y in (_name_year(x["imdb"], x["type"]) for x in loves[:40]) if n]
        watched = _trakt_titles("/sync/history/movies?limit=40", "movie") + _trakt_titles("/sync/history/shows?limit=40", "show")
        low = _trakt_titles("/sync/ratings/movies/1,2,3,4,5", "movie") + _trakt_titles("/sync/ratings/shows/1,2,3,4,5", "show")
        sys_ = ("You pick films and TV series for one person to watch this week, from what they love, what they've watched "
                "and their own Letterboxd reviews. "
                "Reply with JSON only: {\"items\": [{\"title\": \"...\", \"year\": 2011, \"type\": \"movie|series\", "
                "\"why\": \"...\"}]}. Give 24 real titles, about two thirds films. Nothing they've watched or love already. "
                "Mix well-known with less obvious picks, and vary the genres. 'why' is under 12 words, names one or two of "
                "their loves it's like, and says what they share (tone, maker, theme), e.g. 'The slow dread of Prisoners, "
                "set in the Yorkshire moors'.")
        user = ("Loves (newest first): " + "; ".join(love_names) + "\n\nRecently watched: " + "; ".join(dict.fromkeys(watched))
                + ("\n\nRated low (avoid things like these): " + "; ".join(low[:40]) if low else ""))
        diary = letterboxd_diary()
        if diary:   # their own words count most: what they said about what they watched
            lines = []
            for d in diary[:50]:
                st = f"{d['stars']:g}/5" if d["stars"] is not None else "no rating"
                lines.append(f"- {d['title']} ({d['year']}): {st}{', liked' if d['liked'] else ''}" + (f'. Review: "{d["review"]}"' if d["review"] else ""))
            user += ("\n\nTheir recent Letterboxd diary, with their star ratings and reviews. Weigh this most: it's where they "
                     "say what they actually thought. Learn what they praise and what they complain about:\n" + "\n".join(lines))
        j = _claude_json(sys_, user)

        def find(it):
            kind = "tv" if it.get("type") == "series" else "movie"
            params = {"query": it.get("title", "")}
            if it.get("year"):
                params["first_air_date_year" if kind == "tv" else "year"] = it["year"]
            res = _tmdb(f"/search/{kind}", **params).get("results", [])
            return (_to_metas(res[:1], kind) or [None])[0], it.get("why", "")
        with concurrent.futures.ThreadPoolExecutor(8) as ex:
            found = list(ex.map(find, [it for it in j.get("items", [])[:30] if it.get("title")]))
        for m, why in found:
            if m and m["id"] not in seen and m["id"] not in loved and all(m["id"] != x["imdb"] for x in items):
                items.append({"imdb": m["id"], "type": m.get("type", "movie"), "why": why[:90], "meta": m})
    else:   # no key: what's most often recommended alongside your loves
        for typ in ("movie", "series"):
            score, found = _love_boost(typ)
            for i, _ in sorted(score.items(), key=lambda kv: -kv[1]):
                if i not in seen and i not in loved and len([x for x in items if x["type"] == typ]) < (14 if typ == "movie" else 8):
                    items.append({"imdb": i, "type": typ, "why": "", "meta": found[i]})
    return items[:20]


def _foryou_refresh(force=False):
    if not _foryou_lock.acquire(blocking=False):
        return
    try:
        day = date.today().isoformat()
        if force or _foryou["day"] != day:
            _foryou["day"], _foryou["byl"] = _byl_rows()
        week = date.today().strftime("%G-W%V")
        if not _foryou["picks"] and PICKS_PATH.exists():
            try:
                j = json.loads(PICKS_PATH.read_text())
                _foryou["week"], _foryou["picks"] = j.get("week", ""), j.get("items", [])
            except Exception:
                pass
        if force or _foryou["week"] != week or not _foryou["picks"]:
            items = _picks_build()
            if items:
                _foryou["week"], _foryou["picks"] = week, items
                PICKS_PATH.write_text(json.dumps({"week": week, "items": items}))
        _foryou["error"] = ""
    except Exception as e:
        _foryou["error"] = str(e)
        print(f"[ember-feed] for-you rows: {e}", flush=True)
    finally:
        _foryou_lock.release()


def _foryou_loop():
    time.sleep(90)
    while True:
        _foryou_refresh()
        time.sleep(3600)


def picks_metas():
    seen = set(watched_status().get("items", {}).keys())
    out = []
    for x in _foryou["picks"]:
        if x["imdb"] in seen:
            continue
        m = dict(x.get("meta") or {"id": x["imdb"], "type": x["type"]})
        if x.get("why"):
            m["why"] = x["why"]
        out.append(m)
    return out


def foryou_home():
    """The Home rows: Picked For You first, then today's Because You Loved rows."""
    rows = []
    if len(picks_metas()) >= 6:
        rows.append({"type": "movie", "id": "ember-col-picks", "name": "*Picked* For You", "style": "row"})
    rows += [{"type": r["type"], "id": r["id"], "name": r["name"], "style": "row"} for r in _foryou["byl"]]
    return rows


def collection_metas(cid):
    if cid == "ember-col-oscars":
        return oscar_unwatched()
    if cid == "ember-col-picks":
        return picks_metas()
    if cid.startswith("ember-col-byl-"):
        return next((r["metas"] for r in _foryou["byl"] if r["id"] == cid), [])
    rot = rotation() or {}
    return next((r["metas"] for r in rot.get("rows", []) if r["id"] == cid), [])


# A service's own shows and films ("Netflix Originals"): shows by the network that made them (TMDB networks),
# films by the service's production companies. Each network id is checked against TMDB's name before use.
ORIGINALS = {
    "netflix": ([213], ["Netflix"]),
    "prime video": ([1024], ["Amazon MGM Studios", "Amazon Studios"]), "amazon": ([1024], ["Amazon MGM Studios", "Amazon Studios"]),
    "disney+": ([2739], []), "apple tv+": ([2552], ["Apple Studios", "Apple Original Films"]),
    "hbo max": ([49, 3186], ["HBO Films"]), "max": ([3186, 49], ["HBO Films"]), "hulu": ([453], []),
    "paramount+": ([4330], []), "paramount +": ([4330], []), "peacock": ([3353], []),
}
_ORIG_WORD = {"prime video": "amazon", "amazon": "amazon", "hbo max": "hbo|max", "max": "hbo|max", "apple tv+": "apple",
              "paramount+": "paramount", "paramount +": "paramount", "disney+": "disney"}


def _orig_key(title):
    k = title.lower().strip()
    if k in ORIGINALS:
        return k
    n = " ".join(re.sub(r"\b(shows?|series|movies?|films?|tv|originals?|uk|us)\b", "", k).split())
    return n if n in ORIGINALS else next((x for x in sorted(ORIGINALS, key=len, reverse=True) if n.startswith(x)), "")


def browse_originals(title, typ="movie", page=1):
    key = _orig_key(title)
    if not key:
        return {"metas": [], "pages": 1, "unsupported": True}
    nets, companies = ORIGINALS[key]
    word = _ORIG_WORD.get(key, key.split()[0])
    k = "movie" if typ == "movie" else "tv"

    def build():
        if k == "tv":
            ok = [n for n in nets if re.search(word, (_tmdb(f"/network/{n}").get("name") or ""), re.I)]
            if not ok:
                return {"metas": [], "pages": 1, "unsupported": True}
            r = _tmdb("/discover/tv", with_networks="|".join(map(str, ok)), sort_by="popularity.desc", page=page)
        else:
            ids = []
            for c in companies:
                hit = next((x for x in _tmdb("/search/company", query=c).get("results", []) if x.get("name", "").lower() == c.lower()), None)
                if hit:
                    ids.append(str(hit["id"]))
            if not ids:
                return {"metas": [], "pages": 1, "unsupported": True}
            r = _tmdb("/discover/movie", with_companies="|".join(ids), sort_by="popularity.desc", page=page, **{"vote_count.gte": 20})
        return {"metas": _to_metas(r.get("results", []), k), "pages": r.get("total_pages", 1)}
    return cached(f"originals:{key}:{k}:{page}", 6 * 3600, build)


# ---- smart search: "rom coms from the 2000s", "seth rogen comedies", "slow-burn Nordic crime shows"...
# With an Anthropic key (config.json "anthropic_key"), Claude reads the request and suggests titles, which TMDB
# then finds. Without one, Ember reads it itself: genres, decades and years, a person, films or series.
_SMART_GENRES = [  # words -> (movie genre ids, tv genre ids)
    (r"rom.?coms?|romantic comed(y|ies)", [10749, 35], [35]), (r"romance|romantic|love stor(y|ies)", [10749], [18]),
    (r"comed(y|ies)|funny|comic", [35], [35]), (r"horror|scary", [27], [9648]), (r"thrillers?", [53], [80]),
    (r"action", [28], [10759]), (r"adventures?", [12], [10759]), (r"sci.?fi|science fiction", [878], [10765]),
    (r"fantasy", [14], [10765]), (r"animat(ed|ion)|cartoons?|anime", [16], [16]), (r"documentar(y|ies)|docs?", [99], [99]),
    (r"crime|heists?|gangsters?|mob", [80], [80]), (r"mysteries|mystery|whodunn?its?|detective", [9648], [9648]),
    (r"war\b|wartime", [10752], [10768]), (r"westerns?", [37], [37]), (r"family|kids", [10751], [10751]),
    (r"musicals?|music", [10402], [10402]), (r"dramas?", [18], [18]), (r"histor(y|ical)|period", [36], [10768]),
]


def _anthropic_key():
    return CFG.get("anthropic_key") or os.environ.get("ANTHROPIC_API_KEY", "")


def _smart_ai(q):
    """Claude reads the request and names up to 30 titles; TMDB finds each one."""
    body = json.dumps({
        "model": CFG.get("anthropic_model", "claude-haiku-5-5"), "max_tokens": 1200,
        "system": "You help someone find films and TV series to watch. Reply with JSON only, no prose: "
                  '{"label": "<a short heading for the results>", "items": [{"title": "...", "year": 2004, "type": "movie|series"}]} '
                  "with up to 30 real, well-matched titles, best matches first.",
        "messages": [{"role": "user", "content": q}],
    }).encode()
    # The Console's own example now sends the 2026-10-21 version (its new sk-ant-usr- keys may need it); the older one
    # is tried if that's turned down
    resp = None
    for ver in (CFG.get("anthropic_version") or "2026-10-21", "2023-06-01"):
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, method="POST", headers={
            "x-api-key": _anthropic_key(), "anthropic-version": ver, "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                resp = json.loads(r.read())
            break
        except urllib.error.HTTPError as e:
            raw = e.read()
            if e.code == 400 and b"version" in raw.lower() and ver != "2023-06-01":
                print(f"[ember-feed] Claude turned down API version {ver}, trying the older one", flush=True)
                continue
            raise urllib.error.HTTPError(e.url, e.code, e.msg, e.headers, io.BytesIO(raw))
    content = resp.get("content", []) if isinstance(resp, dict) else []
    text = "".join(c.get("text", "") for c in content if isinstance(c, dict))
    j = json.loads(text[text.find("{"): text.rfind("}") + 1])

    def find(it):
        kind = "tv" if it.get("type") == "series" else "movie"
        params = {"query": it.get("title", "")}
        if it.get("year"):
            params["first_air_date_year" if kind == "tv" else "year"] = it["year"]
        res = _tmdb(f"/search/{kind}", **params).get("results", []) or _tmdb(f"/search/{kind}", query=it.get("title", "")).get("results", [])
        return _to_metas(res[:1], kind)
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        found = list(ex.map(lambda it: find(it) if it.get("title") else [], j.get("items", [])[:30]))
    out, seen = [], set()
    for lst in found:
        for m in lst:
            if m["id"] not in seen:
                seen.add(m["id"])
                out.append(m)
    return {"label": j.get("label") or q, "metas": out, "ai": True}


def _smart_rules(q):
    """Without AI: genres, a decade or year, a person, films or series - then TMDB's discover."""
    text = " " + q.lower() + " "
    kinds = ["tv"] if re.search(r"\b(series|shows?|tv|sitcoms?)\b", text) else ["movie"] if re.search(r"\b(films?|movies?)\b", text) else ["movie", "tv"]
    gm, gt, words = [], [], text
    for pat, m_ids, t_ids in _SMART_GENRES:
        if re.search(r"\b(" + pat + r")\b", words):
            gm += [g for g in m_ids if g not in gm]
            gt += [g for g in t_ids if g not in gt]
            words = re.sub(r"\b(" + pat + r")\b", " ", words)
    yfrom = yto = None
    m = re.search(r"\b(?:the )?(19|20)?(\d0)'?s\b", words)
    if m:
        cent = m.group(1) or ("20" if int(m.group(2)) <= 20 else "19")
        yfrom = int(cent + m.group(2)); yto = yfrom + 9
        words = words.replace(m.group(0), " ")
    m = re.search(r"\b(?:from|in|since|after)?\s*((?:19|20)\d\d)\b", words)
    if m and not yfrom:
        y = int(m.group(1)); since = "since" in m.group(0) or "after" in m.group(0)
        yfrom, yto = y, (date.today().year if since else y)
        words = words.replace(m.group(0), " ")
    words = re.sub(r"\b(films?|movies?|series|shows?|tv|sitcoms?|from|the|with|starring|by|directed|in|and|of|best|good|great|old|new|recent|classic|some|any|me|show|find|like)\b", " ", words)
    name = " ".join(words.replace("'s", " ").split())
    person = None
    if len(name) >= 4:
        hit = (_tmdb("/search/person", query=name).get("results") or [None])[0]
        if hit and hit.get("popularity", 0) >= 2:
            person = hit
    if not (gm or gt or yfrom or person):
        return {"metas": [], "label": ""}
    out = []
    for k in kinds:
        p = {"sort_by": "popularity.desc", "vote_count.gte": 50 if k == "movie" else 20}
        g = gm if k == "movie" else gt
        if g:
            p["with_genres"] = ",".join(map(str, g))
        if yfrom:
            p["primary_release_date.gte" if k == "movie" else "first_air_date.gte"] = f"{yfrom}-01-01"
            p["primary_release_date.lte" if k == "movie" else "first_air_date.lte"] = f"{yto}-12-31"
        if person and k == "movie":
            p["with_people"] = person["id"]
            p["vote_count.gte"] = 10
        elif person:   # TV discover can't filter by person: their TV credits instead
            credits = _tmdb(f"/person/{person['id']}/tv_credits").get("cast", [])
            res = [c for c in sorted(credits, key=lambda c: -c.get("popularity", 0)) if not g or set(g) & set(c.get("genre_ids", []))]
            out += _to_metas(res[:20], "tv")
            continue
        out += _to_metas(_tmdb(f"/discover/{k}", **p).get("results", [])[:20], k)
    return {"metas": out, "label": q[:1].upper() + q[1:]}


def smart_search(q):
    q = " ".join(str(q).split())[:200]
    if len(q) < 3:
        return {"metas": [], "label": ""}
    def get():
        note = ""
        if _anthropic_key():
            try:
                return _smart_ai(q)
            except urllib.error.HTTPError as e:
                try:
                    msg = json.loads(e.read()).get("error", {}).get("message", "")
                except Exception:
                    msg = ""
                print(f"[ember-feed] smart search via Claude failed ({e.code} {msg}), reading it myself", flush=True)
                if "credit" in msg.lower() or "billing" in msg.lower():
                    note = "AI search is off: your Anthropic credit has run out. Top it up at platform.claude.com (Billing)."
                elif e.code in (401, 403):
                    note = "AI search is off: the Anthropic key was turned down. Make a new key and run anthropic-key.sh on lucapi."
            except Exception as e:
                print(f"[ember-feed] smart search via Claude failed, reading it myself: {e}", flush=True)
        r = _smart_rules(q)
        return dict(r, aiNote=note) if note else r
    try:
        r = cached(f"smart:{q.lower()}", 6 * 3600, get)
    except Exception as e:
        return {"metas": [], "label": "", "error": str(e)}
    if r.get("aiNote"):                  # don't hold on to it: once it's topped up, the next search uses Claude again
        with _cache_lock:
            _cache.pop(f"smart:{q.lower()}", None)
    return r


# ---- What to watch: the shuffle. A good pile of well-liked titles you haven't seen, matching the filters,
# in a random order; the first is the pick (the others fill the reel as it spins).
_SHUF_GENRES = {  # name -> (movie genre, tv genre)
    "action": (28, 10759), "comedy": (35, 35), "drama": (18, 18), "scifi": (878, 10765), "thriller": (53, 80),
    "horror": (27, 9648), "crime": (80, 80), "romance": (10749, 18), "animation": (16, 16), "documentary": (99, 99),
    "fantasy": (14, 10765), "mystery": (9648, 9648), "family": (10751, 10751), "war": (10752, 10768), "western": (37, 37),
}
_VIBES = {  # name -> (movie: with (any of), without), (tv: with, without)
    "feelgood": (("35|10751|10402|16", "27,53,10752,80"), ("35|10751", "80,10768")),
    "laugh": (("35", "27,10752"), ("35", "")),
    "edge": (("53|28|9648", "35,10751,16"), ("80|9648|10759", "35,10751")),
    "mindbending": (("878|9648", "10751,35"), ("10765|9648", "35,10751")),
    "cosy": (("10751|16|35|10749", "27,53,80,10752"), ("35|10751|16", "80,10768")),
    "dark": (("80|53|27", "10751,16,35"), ("80|9648", "35,10751,16")),
    "epic": (("12|14|36|10752", "35"), ("10765|10768|10759", "35")),
    "tearjerker": (("18,10749", "27,28"), ("18", "35")),
    "scary": (("27", "35,10751,16"), ("9648|10765", "35,10751,16")),
    "romantic": (("10749", "27,53,80"), ("18", "80,10765,10759,99")),
    "adrenaline": (("28", "10751,16,99"), ("10759", "35,10751")),
    "thoughtful": (("18|878|99", "28,35,10751,16"), ("18|99", "35,10751,16")),
    "easy": (("35|10751|10402|10749", "27,53,80,10752"), ("35|10764", "80,18,10768")),
    "family": (("10751|16", "27,53,80"), ("10751|16|10762", "80,10768")),
    "inspiring": (("18|36|99", "27,53,80"), ("99|18", "27,80")),
    "weird": (("14|878", "10751,10749"), ("10765", "10751")),
    "nostalgic": (("35|12|10751|14|878", "27"), ("35|10759|10751", "80")),
    "quick": (("35|53|27|28", ""), ("35", "")),
}
# a few vibes also need more than genres (a decade you pick still wins)
_VIBE_EXTRA = {
    "nostalgic": ({"primary_release_date.gte": "1980-01-01", "primary_release_date.lte": "2004-12-31"},
                  {"first_air_date.gte": "1985-01-01", "first_air_date.lte": "2006-12-31"}),
    "quick": ({"with_runtime.lte": 95, "with_runtime.gte": 70}, {"with_runtime.lte": 32}),
    "weird": ({"vote_count.gte": 150}, {}),
}


def shuffle_pick(typ="both", genres="", decade="", vibe=""):
    kinds = ["movie", "tv"] if typ not in ("movie", "series") else ["movie" if typ == "movie" else "tv"]
    try:
        seen = set(watched_status().get("items", {}).keys())
    except Exception:
        seen = set()
    picks = []

    def one(k):
        p = {"sort_by": random.choice(["popularity.desc", "vote_average.desc", "vote_count.desc"]),
             "vote_count.gte": 300 if k == "movie" else 120, "vote_average.gte": 6.4}
        gs = [g for g in genres.split(",") if g in _SHUF_GENRES]
        v = _VIBES.get(vibe)
        if gs:
            p["with_genres"] = "|".join(str(_SHUF_GENRES[g][0 if k == "movie" else 1]) for g in gs)
        elif v:
            p["with_genres"] = v[0 if k == "movie" else 1][0]
        if v and v[0 if k == "movie" else 1][1]:
            # never exclude a genre you picked (Comedy + Dark = dark comedies, not nothing)
            mine = {str(_SHUF_GENRES[g][0 if k == "movie" else 1]) for g in gs}
            wo = [x for x in v[0 if k == "movie" else 1][1].split(",") if x not in mine]
            if wo:
                p["without_genres"] = ",".join(wo)
        if vibe in _VIBE_EXTRA:
            p.update(_VIBE_EXTRA[vibe][0 if k == "movie" else 1])
        if re.fullmatch(r"(19|20)\d0", decade or ""):
            p = {a: b for a, b in p.items() if "_date" not in a}
            y = int(decade)
            a, b = ("primary_release_date", "primary_release_date") if k == "movie" else ("first_air_date", "first_air_date")
            p[a + ".gte"], p[b + ".lte"] = f"{y}-01-01", f"{y + 9}-12-31"
        elif decade == "older":
            p = {a: b for a, b in p.items() if "_date" not in a}
            p[("primary_release_date" if k == "movie" else "first_air_date") + ".lte"] = "1979-12-31"
        first = _tmdb(f"/discover/{k}", **p)
        if first.get("total_results", 0) < 20:  # a narrow mix (old westerns, say): loosen the quality floor
            p.update({"vote_count.gte": 40, "vote_average.gte": 5.8, "sort_by": "vote_count.desc"})
            first = _tmdb(f"/discover/{k}", **p)
        pages = max(1, min(int(first.get("total_pages", 1)), 15))
        res = list(first.get("results", []))
        for pg in random.sample(range(2, pages + 1), min(2, pages - 1)) if pages > 1 else []:
            res += _tmdb(f"/discover/{k}", **dict(p, page=pg)).get("results", [])
        random.shuffle(res)
        return _to_metas(res[:30 if len(kinds) > 1 else 40], k)
    with concurrent.futures.ThreadPoolExecutor(2) as ex:
        for lst in ex.map(one, kinds):
            picks += lst
    random.shuffle(picks)        # things you've seen can come up too (they show their watched tick)
    return {"metas": picks[:48]}


def browse_list(kind, tid, typ="movie", page=1):
    """The titles behind a tile. typ: movie or series."""
    k = "movie" if typ == "movie" else "tv"

    def build():
        if kind == "service":
            r = _tmdb(f"/discover/{k}", with_watch_providers=tid, watch_region="GB", sort_by="popularity.desc", page=page)
            return {"title": "", "metas": _to_metas(r.get("results", []), k), "pages": r.get("total_pages", 1)}
        if kind == "genre":
            gid = int(tid)
            if k == "tv":  # film genre -> the closest TV genre
                gid = {28: 10759, 878: 10765, 14: 10765, 53: 9648, 27: 9648, 10752: 10768}.get(gid, gid)
            r = _tmdb(f"/discover/{k}", with_genres=gid, sort_by="popularity.desc", page=page, **{"vote_count.gte": 50})
            return {"title": "", "metas": _to_metas(r.get("results", []), k), "pages": r.get("total_pages", 1)}
        if kind == "company":
            r = _tmdb(f"/discover/{k}", with_companies=tid, sort_by="popularity.desc", page=page)
            return {"title": "", "metas": _to_metas(r.get("results", []), k), "pages": r.get("total_pages", 1)}
        if kind == "decade":
            d = int(tid)
            r = _tmdb("/discover/movie", sort_by="vote_count.desc", page=page, **{"primary_release_date.gte": f"{d}-01-01",
                                                                               "primary_release_date.lte": f"{d + 9}-12-31"})
            return {"title": f"{d}s", "metas": _to_metas(r.get("results", []), "movie"), "pages": r.get("total_pages", 1)}
        if kind == "person":
            cr = _tmdb(f"/person/{tid}/movie_credits")
            films = [c for c in cr.get("crew", []) if c.get("job") == "Director"]
            films.sort(key=lambda c: c.get("release_date") or "", reverse=True)
            return {"title": "", "metas": _to_metas(films, "movie"), "pages": 1}
        if kind == "collection":
            c = _tmdb(f"/collection/{tid}")
            parts = sorted(c.get("parts", []), key=lambda x: x.get("release_date") or "9999")
            return {"title": c.get("name", ""), "metas": _to_metas(parts, "movie"), "pages": 1, "overview": c.get("overview", "")}
        raise ValueError("unknown tile kind")
    return cached(f"browse:{kind}:{tid}:{k}:{page}", 6 * 3600, build)


# ------------------------------------------------------------------ HTTP




# ------------------------------------------------------------------ provider pages (Netflix, Prime Video... in their own look)
# Each service's home page, with the rows in the order that service's own TV app shows them (as filmed on your TV,
# New Year 2027), filled from TMDB's UK listings for that service, your own Top lists, and what you watch in Ember.
# The apps' own personal picks can't be seen from here, so "for you" rows come from your Ember history.
# row: (kind, title, type, extra)  kind: recs, top, popular, new, genre, orig, cw, year, company, because, binge
PROVIDER_PAGES = {
    "netflix": {"name": "Netflix", "tmdb": "Netflix", "orig": "netflix", "top": r"netflix", "rows": [
        ("recs", "We think you'll love these", "both", None), ("top", "Top 10 Series in the UK Today", "series", None),
        ("top", "Top 10 Films in the UK Today", "movie", None), ("popular", "Today's Top Picks for You", "both", None),
        ("year", "Most Watched in {lastyear}", "both", None), ("binge", "Can't Stop at Just One Episode", "series", None),
        ("genre", "Discovery-Mode Easy Watches", "series", 35), ("new", "New on Netflix", "both", None),
        ("orig", "Only on Netflix", "series", None)]},
    "prime": {"name": "Prime Video", "tmdb": "Amazon Prime Video", "orig": "prime video", "top": r"prime|amazon", "rows": [
        ("genre", "Comedy films", "movie", 35), ("top", "Top 10 in the UK", "both", None),
        ("orig", "Featured Originals and Exclusives", "both", None), ("cw", "Continue watching", "both", None),
        ("popular", "Popular now", "both", None), ("new", "New since your last visit", "both", None),
        ("genre", "Adventure films", "movie", 12), ("genre", "Comedy TV shows", "series", 35), ("genre", "Drama films", "movie", 18)]},
    "disney": {"name": "Disney+", "tmdb": "Disney Plus", "orig": "disney+", "top": r"disney", "rows": [
        ("recs", "Recommended For You", "both", None), ("cw", "Continue Watching", "both", None),
        ("binge", "Bingeable Series", "series", None), ("new", "Newly Added", "both", None),
        ("because", "Because You Watched {title}", "both", None), ("company", "Featured Marvel", "both", "Marvel Studios"),
        ("popular", "You May Also Like", "both", None), ("popular", "Series For You", "series", None),
        ("orig", "Originals and Exclusives", "both", None)]},
    "iplayer": {"name": "BBC iPlayer", "tmdb": "BBC iPlayer", "rows": [
        ("popular", "Featured", "both", None), ("new", "New & Trending", "both", None),
        ("genre", "UK True Crime Documentaries", "series", 99), ("cw", "Continue watching...", "both", None),
        ("genre", "Films! Films! Films!", "movie", None), ("because", "If you liked '{title}'", "both", None),
        ("binge", "Stream Every Episode", "series", None)]},
    "itvx": {"name": "ITVX", "tmdb": "ITVX", "rows": [
        ("popular", "Our Top Picks", "both", None), ("popular", "Everyone's Watching", "series", None),
        ("binge", "Unmissable Boxsets", "series", None), ("genre", "Crime Thrillers", "both", 80),
        ("genre", "Make it a Movie Night", "movie", None), ("new", "Fresh In", "both", None),
        ("cw", "Continue Watching", "both", None), ("top", "Top 10 Most Watched", "both", None),
        ("genre", "Dive Deeper into ITVX", "series", 99)]},
    "channel4": {"name": "Channel 4", "tmdb": "Channel 4", "rows": [
        ("popular", "Happy New Year!", "both", None), ("new", "New & Trending", "both", None),
        ("genre", "Film4|Great films you know, great films you don't", "movie", None),
        ("year", "Best of {lastyear}|The year's top telly", "series", None), ("genre", "Here for the Drama", "series", 18),
        ("genre", "Comedy Feast", "series", 35)]},
    "hbomax": {"name": "HBO Max", "tmdb": "HBO Max", "orig": "hbo max", "top": r"hbo|\bmax\b", "rows": [
        ("cw", "Continue Watching", "both", None), ("new", "Just Added", "both", None), ("recs", "Recommended For You", "both", None),
        ("orig", "HBO Originals", "series", None), ("popular", "Popular", "both", None)]},
    "appletv": {"name": "Apple TV", "tmdb": "Apple TV Plus", "orig": "apple tv+", "top": r"apple", "rows": [
        ("cw", "Continue Watching", "both", None), ("top", "Top Chart: Apple TV", "both", None), ("new", "New Releases", "both", None),
        ("orig", "Apple Originals", "both", None)]},
    "now": {"name": "NOW", "tmdb": "NOW TV", "rows": [
        ("cw", "Continue watching", "both", None), ("top", "Top 10 on NOW", "both", None), ("new", "New & trending", "both", None),
        ("popular", "HBO Max on NOW", "series", None)]},
    "paramount": {"name": "Paramount+", "tmdb": "Paramount Plus", "orig": "paramount+", "top": r"paramount", "rows": [
        ("cw", "Keep Watching", "both", None), ("popular", "Trending", "both", None), ("orig", "Paramount+ Originals", "both", None),
        ("new", "New to Paramount+", "both", None)]},
}
PROVIDER_FREE = {"iplayer", "itvx", "channel4"}      # free services are listed by TMDB as free / with ads


def _pp_provider(key, k):
    """The service's TMDB provider id in the UK (film and TV lists can differ)."""
    want = PROVIDER_PAGES[key]["tmdb"].lower()
    def build():
        res = _tmdb(f"/watch/providers/{k}", watch_region="GB").get("results", [])
        hit = next((x for x in res if x.get("provider_name", "").lower() == want), None) \
            or next((x for x in res if x.get("provider_name", "").lower().startswith(want)), None) \
            or next((x for x in res if want.split()[0] in x.get("provider_name", "").lower()), None)
        return hit["provider_id"] if hit else None
    return cached(f"pp-prov:{key}:{k}", 7 * 86400, build)


def _pp_discover(key, k, **p):
    pid = _pp_provider(key, k)
    if not pid:
        return []
    p.update(with_watch_providers=pid, watch_region="GB")
    if key in PROVIDER_FREE:
        p["with_watch_monetization_types"] = "flatrate|free|ads"
    return _tmdb(f"/discover/{k}", **p).get("results", [])


def _pp_tmdb_id(imdb, typ):
    def build():
        f = _tmdb(f"/find/{imdb}", external_source="imdb_id")
        r = (f.get("movie_results") if typ == "movie" else f.get("tv_results")) or []
        return r[0] if r else None
    return cached(f"pp-find:{imdb}", 30 * 86400, build)


def _pp_on(key, typ, tmdb_id):
    """Is this title on the service in the UK right now?"""
    k = "movie" if typ == "movie" else "tv"
    def build():
        gb = (_tmdb(f"/{k}/{tmdb_id}/watch/providers").get("results") or {}).get("GB") or {}
        return [x.get("provider_id") for t in ("flatrate", "free", "ads") for x in gb.get(t, [])]
    try:
        return _pp_provider(key, k) in cached(f"pp-on:{k}:{tmdb_id}", 3 * 86400, build)
    except Exception:
        return False


def _pp_meta(r, k):
    ms = _to_metas([r], k)
    return ms[0] if ms else None


def _pp_recent(n=8):
    """What you've watched in Ember lately (newest first): (imdb, type)."""
    with _db_lock:
        rows = db().execute("SELECT imdb, type, MAX(updated) u FROM positions WHERE source='ember' GROUP BY imdb "
                            "ORDER BY u DESC LIMIT ?", (n,)).fetchall()
    return [(r[0], r[1]) for r in rows]


def _pp_mix(a, b):
    out, seen = [], set()
    for pair in zip(a, b):
        for m in pair:
            if m and m["id"] not in seen:
                seen.add(m["id"]); out.append(m)
    for m in a[len(b):] + b[len(a):]:
        if m["id"] not in seen:
            seen.add(m["id"]); out.append(m)
    return out


def _pp_row(key, kind, typ, extra, state):
    kinds = ["movie", "tv"] if typ == "both" else ["movie" if typ == "movie" else "tv"]
    def per(fn):
        lists = [fn(k) for k in kinds]
        return _pp_mix(*lists) if len(lists) == 2 else lists[0]
    today = date.today()
    if kind == "popular":
        return per(lambda k: _to_metas(_pp_discover(key, k, sort_by="popularity.desc", **{"vote_count.gte": 20}), k)[:20])
    if kind == "new":
        def f(k):
            d = "primary_release_date" if k == "movie" else "first_air_date"
            return _to_metas(_pp_discover(key, k, sort_by="popularity.desc", **{f"{d}.gte": (today - timedelta(days=150)).isoformat(),
                                                                               f"{d}.lte": today.isoformat()}), k)[:20]
        return per(f)
    if kind == "year":
        y = today.year - 1
        def f(k):
            d = "primary_release_year" if k == "movie" else "first_air_date_year"
            return _to_metas(_pp_discover(key, k, sort_by="popularity.desc", **{d: y}), k)[:20]
        return per(f)
    if kind == "binge":
        return per(lambda k: _to_metas(_pp_discover(key, k, sort_by="vote_count.desc", **{"vote_average.gte": 7.5}), k)[:20])
    if kind == "genre":
        def f(k):
            p = {"sort_by": "popularity.desc", "vote_count.gte": 20}
            if extra:
                p["with_genres"] = extra
            return _to_metas(_pp_discover(key, k, **p), k)[:20]
        return per(f)
    if kind == "company":
        c = next((x for x in _tmdb("/search/company", query=extra).get("results", []) if x.get("name", "").lower() == extra.lower()), None)
        if not c:
            return []
        return per(lambda k: _to_metas(_pp_discover(key, k, with_companies=c["id"], sort_by="popularity.desc"), k)[:20])
    if kind == "orig":
        o = PROVIDER_PAGES[key].get("orig")
        if not o:
            return []
        types = ["movie", "series"] if typ == "both" else [typ]
        lists = [browse_originals(o, t).get("metas", [])[:20] for t in types]
        return _pp_mix(*lists) if len(lists) == 2 else lists[0]
    if kind == "top":
        return _pp_top(key, typ)
    if kind in ("cw", "recs", "because"):
        return _pp_personal(key, kind, typ, state)
    return []


def _pp_top(key, typ):
    """Your Top list for this service (the lists addon or AIOStreams), else what's most popular on it this week."""
    pat = PROVIDER_PAGES[key].get("top")
    types = ["movie", "series"] if typ == "both" else [typ]
    out = []
    for t in types:
        got = []
        if pat:
            aio_base = re.sub(r"/manifest\.json.*$", "", shared_settings().get("aio", "") or "")
            for aio, man in ((False, lambda: _addon_json("/manifest.json")),
                             (True, lambda: json.loads(http_get(aio_base + "/manifest.json", timeout=15)))):
                if aio and not aio_base:
                    continue
                try:
                    cats = cached(f"pp-man:{int(aio)}", 3600, man).get("catalogs", [])
                except Exception:
                    continue
                c = next((c for c in cats if c.get("type") == t and re.search(pat, c.get("name", ""), re.I)
                          and re.search(r"top|popular|trending", c.get("name", "") + c.get("id", ""), re.I)), None) \
                    or next((c for c in cats if c.get("type") == t and re.search(pat, c.get("name", ""), re.I)
                             and not any(e.get("isRequired") for e in c.get("extra", []))), None)
                if c:
                    got = toplist(t, c["id"], aio).get("metas", [])[:10]
                    if got:
                        break
        if not got:
            k = "movie" if t == "movie" else "tv"
            got = _to_metas(_pp_discover(key, k, sort_by="popularity.desc", **{"vote_count.gte": 50}), k)[:10]
        out.append(got)
    return (_pp_mix(*out) if len(out) == 2 else out[0])[:10]


def _pp_personal(key, kind, typ, state):
    if kind == "cw":
        items = []
        prog = _progress()
        for imdb, it in list(prog.items())[:30]:
            r = _pp_tmdb_id(imdb, it["type"])
            if r and _pp_on(key, it["type"], r["id"]):
                m = _pp_meta(r, "movie" if it["type"] == "movie" else "tv")
                if m:
                    m.update(progress=it.get("progress"), season=it.get("season"), episode=it.get("episode"))
                    items.append(m)
        for u in up_next()[:20]:
            if any(x["id"] == u["imdb"] for x in items):
                continue
            r = _pp_tmdb_id(u["imdb"], "series")
            if r and _pp_on(key, "series", r["id"]):
                m = _pp_meta(r, "tv")
                if m:
                    m.update(progress=0, season=u.get("season"), episode=u.get("episode"), next=True)
                    items.append(m)
        return items[:20]
    recent = _pp_recent(10)
    if kind == "because":
        for imdb, t in recent:
            r = _pp_tmdb_id(imdb, t)
            if r and _pp_on(key, t, r["id"]):
                state["because"] = r.get("title") or r.get("name") or ""
                k = "movie" if t == "movie" else "tv"
                recs = _tmdb(f"/{k}/{r['id']}/recommendations").get("results", [])[:20]
                return _to_metas([x for x in recs if _pp_on(key, t, x["id"])], k)[:20]
        return []
    # recs: recommendations from your last few titles that are on this service, topped up with what's popular there
    pool, checked = [], 0
    for imdb, t in recent[:4]:
        r = _pp_tmdb_id(imdb, t)
        if not r:
            continue
        k = "movie" if t == "movie" else "tv"
        for x in _tmdb(f"/{k}/{r['id']}/recommendations").get("results", [])[:10]:
            if checked > 40:
                break
            checked += 1
            if _pp_on(key, t, x["id"]):
                pool.append((x, k))
    metas = []
    for x, k in pool:
        m = _pp_meta(x, k)
        if m and all(m["id"] != y["id"] for y in metas):
            metas.append(m)
    if len(metas) < 12:
        metas += [m for m in _pp_row(key, "popular", typ, None, state) if all(m["id"] != y["id"] for y in metas)]
    return metas[:20]


def _pp_extras(m):
    """Title art, genres, runtime, age rating and tagline for the hero and the big cards."""
    k = "movie" if m["type"] == "movie" else "tv"
    tid = m.get("tmdb")
    if not tid:
        r = _pp_tmdb_id(m["id"], m["type"])
        tid = r and r["id"]
    if not tid:
        return m
    def build():
        d = _tmdb(f"/{k}/{tid}", append_to_response="images,release_dates,content_ratings", include_image_language="en,null")
        logos = (d.get("images") or {}).get("logos") or []
        logo = next((l for l in logos if l.get("iso_639_1") == "en"), logos[0] if logos else None)
        age = ""
        if k == "movie":
            for c in (d.get("release_dates") or {}).get("results", []):
                if c.get("iso_3166_1") == "GB":
                    age = next((x["certification"] for x in c.get("release_dates", []) if x.get("certification")), "")
        else:
            age = next((c["rating"] for c in (d.get("content_ratings") or {}).get("results", []) if c.get("iso_3166_1") == "GB"), "")
        rt = d.get("runtime") or (d.get("episode_run_time") or [None])[0]
        return {"logo": _img(logo["file_path"], "w500") if logo else "", "genres": [g["name"] for g in d.get("genres", [])][:2],
                "runtime": rt, "age": age, "tagline": d.get("tagline") or "", "seasons": d.get("number_of_seasons"),
                "backdropHD": _img(d.get("backdrop_path"), "original") if d.get("backdrop_path") else ""}
    try:
        x = cached(f"pp-x:{k}:{tid}", 86400, build)
    except Exception:
        return m
    out = dict(m)
    for kk, v in x.items():
        if v:
            out[kk] = v
    if not out.get("background") and out.get("backdropHD"):
        out["background"] = out["backdropHD"].replace("/original/", "/w1280/")
    return out


def provider_page(key):
    if key not in PROVIDER_PAGES:
        raise ValueError("unknown service")
    spec = PROVIDER_PAGES[key]

    def build():
        state = {}
        with concurrent.futures.ThreadPoolExecutor(6) as ex:
            futs = [ex.submit(_pp_row, key, kind, typ, extra, state) for kind, _, typ, extra in spec["rows"]]
            lists = []
            for f in futs:
                try:
                    lists.append(f.result(timeout=120))
                except Exception as e:
                    print(f"[ember-feed] provider {key}: a row failed: {e}", flush=True)
                    lists.append([])
        rows = []
        for (kind, title, typ, extra), metas in zip(spec["rows"], lists):
            if not metas:
                continue
            t = title.replace("{lastyear}", str(date.today().year - 1)).replace("{title}", state.get("because", ""))
            head, _, sub = t.partition("|")
            rows.append({"kind": kind, "title": head, "subtitle": sub, "type": typ, "metas": metas[:24]})
        # the banner: the service's most popular titles right now, with their title art and details
        heroes = []
        for r in rows:
            if r["kind"] in ("popular", "orig", "top", "new"):
                heroes += [m for m in r["metas"][:4] if all(m["id"] != h["id"] for h in heroes)]
            if len(heroes) >= 8:
                break
        with concurrent.futures.ThreadPoolExecutor(6) as ex:
            heroes = [h for h in ex.map(_pp_extras, heroes[:8]) if h.get("backdropHD") or h.get("background")]
        # the first three of every row get their details too (the big focused cards show them)
        with concurrent.futures.ThreadPoolExecutor(6) as ex:
            for r in rows:
                r["metas"][:3] = list(ex.map(_pp_extras, r["metas"][:3]))
        return {"key": key, "name": spec["name"], "logo": _pp_logo(key), "hero": heroes, "rows": rows}
    return cached(f"provider:{key}", 3 * 3600, build)


def _pp_logo(key):
    try:
        for x in _tmdb("/watch/providers/tv", watch_region="GB").get("results", []):
            if x.get("provider_id") == _pp_provider(key, "tv"):
                return _img(x.get("logo_path"), "original")
    except Exception:
        pass
    return ""


def _pp_warm():
    """Build the busiest services' pages in the background every few hours, so they open at once."""
    time.sleep(90)
    while True:
        for k in ("netflix", "prime", "disney", "iplayer", "itvx", "channel4"):
            try:
                with _cache_lock:
                    _cache.pop(f"provider:{k}", None)
                provider_page(k)
            except Exception as e:
                print(f"[ember-feed] provider warm {k}: {e}", flush=True)
        time.sleep(3 * 3600 - 600)


# ------------------------------------------------------------------ Live TV (an Xtream Codes provider)
# The channel list and the TV guide come from your provider (set up with lucapi/iptv-setup.sh: the login is kept only
# in config.json on the Pi). The Pi keeps them in iptv.db, rebuilt every 6 hours, so the TVs get small, ready answers
# however many thousands of channels there are. Now & next for the channels on screen comes fresh from the provider.
IPTV_DB = HERE / "iptv.db"
IPTV_FAV = HERE / "iptv-favourites.json"
_iptv_lock = threading.Lock()
_iptv_state = {"refreshed": 0, "channels": 0, "programmes": 0, "error": "", "busy": False}


def _xt():
    x = CFG.get("xtream") or {}
    return x if x.get("server") and x.get("user") and x.get("pass") else None


def _xt_api(action="", **params):
    x = _xt()
    q = {"username": x["user"], "password": x["pass"]}
    if action:
        q["action"] = action
    q.update({k: v for k, v in params.items() if v is not None})
    return json.loads(http_get(x["server"].rstrip("/") + "/player_api.php?" + urllib.parse.urlencode(q), timeout=60))


def _iptv_conn(path=None):
    c = sqlite3.connect(str(path or IPTV_DB), timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def _xmltv_time(s):
    # "20261230200000 +0000" (the offset may be missing: then it's UTC)
    s = (s or "").strip()
    try:
        dt = datetime.strptime(s[:14], "%Y%m%d%H%M%S")
        off = s[14:].strip()
        secs = 0
        if off and off[0] in "+-" and len(off) >= 5:
            secs = (int(off[1:3]) * 3600 + int(off[3:5]) * 60) * (1 if off[0] == "+" else -1)
        return int(dt.replace(tzinfo=ZoneInfo("UTC")).timestamp()) - secs + int((CFG.get("xtream") or {}).get("epg_shift_min", 0)) * 60
    except Exception:
        return 0


def iptv_refresh():
    """Downloads the provider's channels and guide into a new iptv.db, then swaps it in."""
    if not _xt() or _iptv_state["busy"]:
        return
    _iptv_state["busy"] = True
    tmp = HERE / "iptv.tmp.db"
    try:
        t0 = time.time()
        cats = _xt_api("get_live_categories") or []
        streams = _xt_api("get_live_streams") or []
        if tmp.exists():
            tmp.unlink()
        c = _iptv_conn(tmp)
        c.executescript("""
            CREATE TABLE cats(id TEXT PRIMARY KEY, name TEXT, pos INTEGER);
            CREATE TABLE channels(id INTEGER PRIMARY KEY, num INTEGER, name TEXT, name_l TEXT, cat TEXT, logo TEXT,
                                  epg TEXT, archive INTEGER, archive_days INTEGER);
            CREATE TABLE progs(ch INTEGER, s INTEGER, e INTEGER, t TEXT, t_l TEXT, d TEXT);
        """)
        c.executemany("INSERT OR REPLACE INTO cats VALUES (?,?,?)",
                      [(str(k.get("category_id")), k.get("category_name") or "", i) for i, k in enumerate(cats)])
        rows, by_epg = [], {}
        for s in streams:
            sid = int(s.get("stream_id") or 0)
            if not sid:
                continue
            name = (s.get("name") or "").strip()
            epg = (s.get("epg_channel_id") or "").strip()
            rows.append((sid, int(s.get("num") or 0), name, name.lower(), str(s.get("category_id") or ""),
                         s.get("stream_icon") or "", epg, int(s.get("tv_archive") or 0), int(s.get("tv_archive_duration") or 0)))
            if epg:
                by_epg.setdefault(epg, []).append(sid)
        c.executemany("INSERT OR REPLACE INTO channels VALUES (?,?,?,?,?,?,?,?,?)", rows)
        c.commit()
        # the guide: one big XMLTV file, read as it downloads (it can be hundreds of MB), keeping 4 days
        import xml.etree.ElementTree as ET
        x = _xt()
        url = x["server"].rstrip("/") + "/xmltv.php?" + urllib.parse.urlencode({"username": x["user"], "password": x["pass"]})
        now = time.time()
        lo, hi = now - 6 * 3600, now + 4 * 86400
        batch, n = [], 0
        req = urllib.request.Request(url, headers={"User-Agent": "ember-feed"})
        with urllib.request.urlopen(req, timeout=300) as resp:
            src = resp
            if url.endswith(".gz") or resp.headers.get("Content-Encoding") == "gzip":
                import gzip
                src = gzip.GzipFile(fileobj=resp)
            for ev, el in ET.iterparse(src, events=("end",)):
                if el.tag == "programme":
                    ids = by_epg.get(el.get("channel") or "")
                    if ids:
                        s, e = _xmltv_time(el.get("start")), _xmltv_time(el.get("stop"))
                        if e > lo and s < hi:
                            t = (el.findtext("title") or "").strip()
                            d = (el.findtext("desc") or "").strip()[:600]
                            for sid in ids:
                                batch.append((sid, s, e, t, t.lower(), d))
                            if len(batch) > 5000:
                                c.executemany("INSERT INTO progs VALUES (?,?,?,?,?,?)", batch)
                                n += len(batch)
                                batch = []
                    el.clear()
                elif el.tag == "channel":
                    el.clear()
        if batch:
            c.executemany("INSERT INTO progs VALUES (?,?,?,?,?,?)", batch)
            n += len(batch)
        c.executescript("CREATE INDEX progs_ch ON progs(ch, s); CREATE INDEX progs_s ON progs(s);")
        c.commit()
        c.close()
        with _iptv_lock:
            os.replace(tmp, IPTV_DB)
        _iptv_state.update(refreshed=int(time.time()), channels=len(rows), programmes=n, error="")
        print(f"[ember-feed] live tv: {len(rows)} channels, {n} programmes ({int(time.time() - t0)}s)", flush=True)
    except Exception as e:
        _iptv_state["error"] = str(e)[:200].replace((_xt() or {}).get("pass", "\x00") or "\x00", "***")
        print(f"[ember-feed] live tv refresh failed: {_iptv_state['error']}", flush=True)
    finally:
        _iptv_state["busy"] = False


def _iptv_loop():
    time.sleep(30)
    while True:
        if _xt():
            iptv_refresh()
        time.sleep(6 * 3600)


def _iptv_db():
    if not IPTV_DB.exists():
        raise RuntimeError("Live TV isn't set up yet (lucapi/iptv-setup.sh), or its first download is still running")
    return _iptv_conn()


def _iptv_favs():
    try:
        return [int(i) for i in json.loads(IPTV_FAV.read_text())]
    except Exception:
        return []



def iptv_m3u(group="all", start_ch=None):
    """A channel list for the PC's player: the group's channels, the one you chose first, the rest in order after it
    (wrapping round), so Up and Down in the player step through them. It carries your provider login, so it's only
    handed to Ember, never logged."""
    x = _xt()
    base = x["server"].rstrip("/")
    u, p = urllib.parse.quote(x["user"]), urllib.parse.quote(x["pass"])
    with _iptv_lock:
        c = _iptv_db()
        if group == "fav":
            favs = _iptv_favs()
            chs = [r for r in c.execute(f"SELECT * FROM channels WHERE id IN ({','.join('?' * len(favs)) or 'NULL'})", favs)]
            order = {sid: i for i, sid in enumerate(favs)}
            chs.sort(key=lambda r: order.get(r["id"], 0))
        elif group == "all":
            chs = c.execute("SELECT * FROM channels ORDER BY num, name LIMIT 3000").fetchall()
        else:
            chs = c.execute("SELECT * FROM channels WHERE cat = ? ORDER BY num, name", (group,)).fetchall()
        c.close()
    ids = [r["id"] for r in chs]
    if start_ch in ids:
        i = ids.index(start_ch)
        chs = chs[i:] + chs[:i]
    lines = ["#EXTM3U"]
    for r in chs:
        name = f"{r['num']}  {r['name']}" if r["num"] else r["name"]
        lines.append(f"#EXTINF:-1,{name.replace(',', ' ')}")
        lines.append(f"{base}/live/{u}/{p}/{r['id']}.ts")
    return "\n".join(lines) + "\n"


# The guide's live preview: the channel's stream passed through to Ember's page (the page can't fetch the provider
# itself, and this keeps your login off the page). One at a time: your provider allows so few connections that a new
# preview, or leaving the guide, ends the last one.
_preview = {"gen": 0}


def iptv_preview_stream(handler, sid):
    x = _xt()
    base = x["server"].rstrip("/")
    u, p = urllib.parse.quote(x["user"]), urllib.parse.quote(x["pass"])
    _preview["gen"] += 1
    me = _preview["gen"]
    time.sleep(0.4)                  # lets the last preview's connection close first
    if me != _preview["gen"]:
        handler.send_response(409); handler.end_headers(); return
    req = urllib.request.Request(f"{base}/live/{u}/{p}/{int(sid)}.ts", headers={"User-Agent": "VLC/3.0.20 LibVLC/3.0.20"})
    try:
        up = urllib.request.urlopen(req, timeout=15)
    except Exception as e:
        handler.send_response(502); handler.end_headers()
        print(f"[ember-feed] preview {sid}: the provider said no ({type(e).__name__})", flush=True)
        return
    handler.send_response(200)
    handler.send_header("Content-Type", "video/mp2t")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.end_headers()
    started = time.time()
    try:
        while me == _preview["gen"] and time.time() - started < 1800:
            chunk = up.read(64 * 1024)
            if not chunk:
                break
            handler.wfile.write(chunk)
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass                          # the page moved on
    finally:
        up.close()


def iptv_preview_stop():
    _preview["gen"] += 1
    return {"stopped": True}

def iptv_fav_toggle(sid):
    f = _iptv_favs()
    f = [i for i in f if i != sid] if sid in f else f + [sid]
    IPTV_FAV.write_text(json.dumps(f))
    return {"favourites": f}


def _ch(r):
    return {"id": r["id"], "num": r["num"], "name": r["name"], "logo": r["logo"], "archive": r["archive_days"] if r["archive"] else 0}


def iptv_groups():
    with _iptv_lock:
        c = _iptv_db()
        rows = c.execute("SELECT cats.id, cats.name, COUNT(channels.id) n FROM cats JOIN channels ON channels.cat = cats.id "
                         "GROUP BY cats.id ORDER BY cats.pos").fetchall()
        total = c.execute("SELECT COUNT(*) FROM channels").fetchone()[0]
        c.close()
    hidden = set((CFG.get("xtream") or {}).get("hidden_groups") or [])
    return {"total": total, "favourites": len(_iptv_favs()),
            "groups": [{"id": r["id"], "name": r["name"], "count": r["n"]} for r in rows if r["id"] not in hidden],
            "refreshed": _iptv_state["refreshed"], "error": _iptv_state["error"]}


def iptv_guide(group="all", offset=0, limit=40, frm=None, hours=3):
    """A page of the guide: channels (a group, favourites or all, in the provider's order) and their programmes."""
    frm = int(frm or time.time() - 1800)
    to = frm + int(hours * 3600)
    with _iptv_lock:
        c = _iptv_db()
        if group == "fav":
            favs = _iptv_favs()
            chs = [r for r in c.execute(f"SELECT * FROM channels WHERE id IN ({','.join('?' * len(favs)) or 'NULL'})", favs)]
            order = {sid: i for i, sid in enumerate(favs)}
            chs.sort(key=lambda r: order.get(r["id"], 0))
            total = len(chs)
            chs = chs[offset:offset + limit]
        else:
            where, args = ("WHERE cat = ?", [group]) if group != "all" else ("", [])
            total = c.execute(f"SELECT COUNT(*) FROM channels {where}", args).fetchone()[0]
            chs = c.execute(f"SELECT * FROM channels {where} ORDER BY num, name LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
        ids = [r["id"] for r in chs]
        progs = {}
        if ids:
            for p in c.execute(f"SELECT ch, s, e, t FROM progs WHERE ch IN ({','.join('?' * len(ids))}) AND e > ? AND s < ? ORDER BY s",
                               ids + [frm, to]):
                progs.setdefault(str(p["ch"]), []).append({"s": p["s"], "e": p["e"], "t": p["t"]})
        c.close()
    return {"total": total, "offset": offset, "from": frm, "to": to, "channels": [_ch(r) for r in chs], "progs": progs}


def iptv_prog(ch, at):
    with _iptv_lock:
        c = _iptv_db()
        p = c.execute("SELECT * FROM progs WHERE ch = ? AND s <= ? AND e > ? LIMIT 1", (ch, at, at)).fetchone()
        r = c.execute("SELECT * FROM channels WHERE id = ?", (ch,)).fetchone()
        c.close()
    return {"channel": _ch(r) if r else None,
            "prog": {"s": p["s"], "e": p["e"], "t": p["t"], "d": p["d"]} if p else None}


def iptv_search(q):
    q = (q or "").strip().lower()
    if len(q) < 2:
        return {"channels": [], "progs": []}
    now = int(time.time())
    with _iptv_lock:
        c = _iptv_db()
        chans = []
        if q.isdigit():
            chans = c.execute("SELECT * FROM channels WHERE num = ? LIMIT 5", (int(q),)).fetchall()
        chans += c.execute("SELECT * FROM channels WHERE name_l LIKE ? ORDER BY (name_l LIKE ?) DESC, num LIMIT 30",
                           (f"%{q}%", f"{q}%")).fetchall()
        progs = c.execute("SELECT progs.ch, progs.s, progs.e, progs.t, channels.num, channels.name FROM progs "
                          "JOIN channels ON channels.id = progs.ch WHERE progs.t_l LIKE ? AND progs.e > ? "
                          "ORDER BY (progs.s <= ?) DESC, progs.s LIMIT 60", (f"%{q}%", now, now)).fetchall()
        c.close()
    seen, out = set(), []
    for r in chans:
        if r["id"] not in seen:
            seen.add(r["id"])
            out.append(_ch(r))
    return {"channels": out[:30],
            "progs": [{"ch": p["ch"], "num": p["num"], "name": p["name"], "s": p["s"], "e": p["e"], "t": p["t"], "now": p["s"] <= now} for p in progs]}


def iptv_nownext(ids):
    """Now and next, fresh from the provider (it tracks late changes better than the big guide file)."""
    import base64 as b64
    out = {}

    def one(sid):
        try:
            j = cached(f"xt-short:{sid}", 120, lambda: _xt_api("get_short_epg", stream_id=sid, limit=2))
            items = []
            for it in (j.get("epg_listings") or [])[:2]:
                def dec(v):
                    try:
                        return b64.b64decode(v).decode("utf-8", "replace")
                    except Exception:
                        return v or ""
                items.append({"s": int(it.get("start_timestamp") or 0), "e": int(it.get("stop_timestamp") or 0),
                              "t": dec(it.get("title")), "d": dec(it.get("description"))[:400]})
            out[str(sid)] = items
        except Exception:
            out[str(sid)] = []
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        list(ex.map(one, ids[:40]))
    return out


def iptv_play(sid, start=None, minutes=None):
    """The stream's address (it carries your provider login, so it's only handed to Ember, never logged)."""
    x = _xt()
    base = x["server"].rstrip("/")
    u, p = urllib.parse.quote(x["user"]), urllib.parse.quote(x["pass"])
    if start:   # catch-up: from a programme's start, on channels that keep recordings
        t = datetime.fromtimestamp(int(start), TZ).strftime("%Y-%m-%d:%H-%M")
        return {"url": f"{base}/timeshift/{u}/{p}/{int(minutes or 120)}/{t}/{sid}.ts"}
    return {"url": f"{base}/live/{u}/{p}/{sid}.ts"}


class Handler(BaseHTTPRequestHandler):
    server_version = "ember-feed/1.0"

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")  # Ember PC reads this from its own window
        self.end_headers()
        self.wfile.write(body)

    def _bytes(self, body, ctype):
        self.send_response(200 if body else 503)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Ember-Key")
        self.end_headers()

    def _base(self):
        host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or f"localhost:{CFG['port']}"
        proto = self.headers.get("X-Forwarded-Proto", "http")
        return f"{proto}://{host}"

    def _allowed(self):
        """At home everything is open. Through the Cloudflare tunnel (lucamedia.org) every request needs the key
        from config.json ("api_key"), sent as the X-Ember-Key header - and with no key set, outside access is refused."""
        if not self.headers.get("CF-Connecting-IP"):
            return True
        key = CFG.get("api_key", "")
        return bool(key) and self.headers.get("X-Ember-Key", "") == key

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if not self._allowed():
            self._json({"error": "key needed"}, 401)
            return
        try:
            n = int(self.headers.get("Content-Length", 0) or 0)
            body = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
            if path == "/live/favourite":
                self._json(iptv_fav_toggle(int(body.get("id", 0))))
            elif path == "/live/refresh":
                threading.Thread(target=iptv_refresh, daemon=True).start()
                self._json({"refreshing": True})
            elif path == "/progress/report":
                self._json(report(body))
            elif path == "/yt/progress":
                self._json(yt_progress_report(body))
            elif path == "/progress/dismiss":
                self._json(dismiss(body))
            elif path == "/watchlist":
                self._json(watchlist_set(body))
            elif path == "/release":
                self._json(release_status(body))
            elif path == "/settings/shared":
                self._json(shared_settings(body))
            elif path == "/progress/watched":
                self._json(mark_watched(body))
            elif path == "/love":
                self._json(set_love(body))
            elif path == "/report":
                self._json(report_problem(body))
            elif path == "/client/log":
                self._json(client_log_add(body))
            elif path == "/together/start":
                self._json(together_start(body))
            elif re.fullmatch(r"/together/[A-Za-z0-9]{4}", path):
                self._json(together_event(path.split("/")[2], body))
            elif path == "/pick/failed":
                self._json(stream_failed(body))
            elif path == "/match/new":
                self._json(match_new(body))
            elif re.fullmatch(r"/match/[A-Za-z0-9]{4}/join", path):
                self._json(match_join(path.split("/")[2], body))
            elif re.fullmatch(r"/match/[A-Za-z0-9]{4}/vote", path):
                self._json(match_vote(path.split("/")[2], body))

            else:
                self._json({"error": "not found"}, 404)
        except ValueError as e:
            self._json({"error": str(e)}, 400)
        except Exception as e:
            self._json({"error": str(e)}, 500)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path != "/health" and not self._allowed():
            self._json({"error": "key needed"}, 401)
            return
        try:
            if path == "/health":
                body = b"ok"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif path == "/status":
                self._json(status_cards())
            elif path.startswith("/live/"):
                q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
                if not _xt():
                    self._json({"error": "Live TV isn't set up: run lucapi/iptv-setup.sh on the Pi"}, 404)
                elif path == "/live/groups":
                    self._json(iptv_groups())
                elif path == "/live/guide":
                    self._json(iptv_guide(q.get("group", "all"), int(q.get("offset", 0)), min(100, int(q.get("limit", 40))),
                                          q.get("from"), min(12.0, float(q.get("hours", 3)))))
                elif path == "/live/prog":
                    self._json(iptv_prog(int(q.get("ch", 0)), int(q.get("at", time.time()))))
                elif path == "/live/search":
                    self._json(iptv_search(q.get("q", "")))
                elif path == "/live/nownext":
                    self._json(iptv_nownext([int(i) for i in q.get("ids", "").split(",") if i.isdigit()]))
                elif path == "/live/favourites":
                    self._json({"favourites": _iptv_favs()})
                elif re.fullmatch(r"/live/preview/\d+\.ts", path):
                    iptv_preview_stream(self, int(path.split("/")[3][:-3]))
                elif path == "/live/preview/stop":
                    self._json(iptv_preview_stop())
                elif path == "/live/list.m3u":
                    body = iptv_m3u(q.get("group", "all"), int(q["ch"]) if q.get("ch", "").isdigit() else None).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/x-mpegurl; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                elif re.fullmatch(r"/live/play/\d+", path):
                    self._json(iptv_play(int(path.split("/")[3]), q.get("start"), q.get("minutes")))
                elif path == "/live/status":
                    self._json({k: v for k, v in _iptv_state.items()})
                else:
                    self._json({"error": "not found"}, 404)
            elif path == "/cats":
                try:
                    self._json({"cats": cached("cats", 3, _cats), "cam": cam_now()})
                except Exception:
                    self._json({"cats": [], "cam": cam_now()})
            elif path == "/together/wait":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                self._json(together_wait((q.get("who") or [""])[0][:60], (q.get("name") or ["Ember"])[0][:40],
                                         int((q.get("after") or ["-1"])[0])))
            elif re.fullmatch(r"/together/[A-Za-z0-9]{4}", path):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                self._json(together_get(path.split("/")[2], int((q.get("since") or ["0"])[0]), (q.get("who") or [""])[0]))
            elif path == "/cam/now":
                self._json({"cam": cam_now()})
            elif path == "/cam/wait":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                self._json({"cam": cam_wait((q.get("after") or [""])[0])})
            elif path == "/cam/warm":
                _cam_warm(60)
                self._json({"warming": True})
            elif path.startswith("/cam/") and path.split("/")[2] in ("clip", "seg", "view.jpg", "motion") \
                    and self.headers.get("CF-Connecting-IP"):
                self._json({"error": "only at home"}, 404)   # the camera never goes out through the tunnel
            elif re.fullmatch(r"/cam/clip/\d{9,11}\.m3u8", path) and _tapo().get("main"):
                kind = "sub" if "s=sub" in urllib.parse.urlparse(self.path).query else "main"
                self._bytes(tapo_clip(path.split("/")[3][:-5], kind), "application/vnd.apple.mpegurl")
            elif re.fullmatch(r"/cam/seg/(main|sub)/s\d{7}\.ts", path) and (TAPO_DIR / path[9:]).is_file():
                self._bytes((TAPO_DIR / path[9:]).read_bytes(), "video/mp2t")
            elif path == "/cam/view.jpg" and _tapo().get("main"):
                self._bytes(tapo_view(), "image/jpeg")
            elif path == "/cam/motion":
                self._json({**_motion, "recording": _rec_ok(), "recording_small": _rec_ok("sub"), "zone": _tapo().get("zone"), "sens": _tapo().get("sens", 0.04),
                            "seconds_kept": round(sum(d for _, d, _ in _rec_list()))})
            elif path == "/cam/test":
                cam_fire([], "test")
                self._json({"cam": cam_now() or "no camera set up (run lucapi/tapo-setup.sh)"})
            elif path == "/night":
                self._json(night())
            elif path == "/shuffle":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                g = lambda k: (q.get(k) or [""])[0]
                self._json(shuffle_pick(g("type") or "both", g("genres"), g("decade"), g("vibe")))
            elif path == "/search/smart":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                self._json(smart_search((q.get("q") or [""])[0]))
            elif path == "/glance":
                self._json(glance())
            elif path == "/alerts":
                self._json(alerts())
            elif path == "/weather":
                self._json(weather())
            elif path == "/progress":
                self._json(progress())
            elif re.fullmatch(r"/picks/[A-Za-z0-9_=-]+/manifest\.json", path):
                self._json(picks_manifest(path.split("/")[2]))
            elif re.fullmatch(r"/picks/[A-Za-z0-9_=-]+/stream/(movie|series)/tt[0-9:]+\.json", path):
                parts = path.split("/")
                self._json(picks_streams(parts[2], parts[4], parts[5][:-5]))
            elif path == "/logo-tone":
                self._json(logo_tone((urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("u") or [""])[0]))
            elif re.fullmatch(r"/logo/[0-9a-f]{20}", path):
                f = LOGO_DIR / path.split("/")[2]
                if not f.exists():
                    self._json({"error": "not found"}, 404)
                    return
                body = f.read_bytes()
                ctype = "image/png" if body[:4] == b"\x89PNG" else "image/jpeg" if body[:2] == b"\xff\xd8" \
                    else "image/svg+xml" if body.lstrip()[:1] == b"<" else "application/octet-stream"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "public, max-age=2592000")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)
            elif path == "/jellyfin/summary":
                self._json(jellyfin_summary())
            elif path == "/watchlist":
                self._json(watchlist())
            elif path == "/settings/shared":
                self._json(shared_settings())
            elif path == "/cinemas":
                self._json(in_cinemas())
            elif path == "/watched":
                self._json(watched_status())
            elif path == "/loves":
                self._json(loves())
            elif path == "/client/log":
                self._json(client_log())
            elif path == "/progress/dismissed":
                self._json({"dismissed": _dismissed()})
            elif re.fullmatch(r"/similar/(movie|series)/tt\d+", path):
                _, _, typ, imdb = path.split("/")
                self._json(similar(typ, imdb))
            elif path.startswith("/yt/"):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                parts = path.split("/")
                if path == "/yt/status":
                    self._json(yt_status())
                elif len(parts) == 4 and parts[2] == "feed":
                    self._json(yt_feed(parts[3]))
                elif path == "/yt/search":
                    self._json(yt_search((q.get("q") or [""])[0]))
                elif len(parts) == 4 and parts[2] == "channel" and re.fullmatch(r"UC[\w-]{22}", parts[3]):
                    self._json(yt_channel(parts[3]))
                elif len(parts) == 4 and parts[2] in ("play", "prep") and re.fullmatch(r"[\w-]{11}", parts[3]):
                    self._json(yt_play(parts[3]) if parts[2] == "play" else yt_prep(parts[3]))
                else:
                    self._json({"error": "not found"}, 404)
            elif re.fullmatch(r"/trailer/(movie|series)/tt\d+/play", path):
                _, _, typ, imdb, _ = path.split("/")
                self._json(trailer_play(typ, imdb))
            elif re.fullmatch(r"/trailer/(movie|series)/tt\d+", path):
                _, _, typ, imdb = path.split("/")
                self._json(trailer(typ, imdb))
            elif path == "/browse/tiles":
                self._json(browse_tiles())
            elif re.fullmatch(r"/browse/cat/[a-z0-9-]+", path):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                self._json(browse_cat(path.split("/")[3], (q.get("type") or ["movie"])[0], int((q.get("skip") or [0])[0]),
                                     (q.get("sort") or [""])[0], (q.get("unseen") or ["0"])[0] == "1"))
            elif re.fullmatch(r"/browse/originals/[^/]+", path):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                self._json(browse_originals(urllib.parse.unquote(path.split("/")[3]), (q.get("type") or ["movie"])[0],
                                            int((q.get("page") or [1])[0])))
            elif re.fullmatch(r"/browse/(service|genre|company|decade|person|collection)/\d+", path):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                _, _, kind, tid = path.split("/")
                r = browse_list(kind, tid, (q.get("type") or ["movie"])[0], int((q.get("page") or [1])[0]))
                if (q.get("unseen") or ["0"])[0] == "1":     # leave out what you've watched
                    items = watched_status().get("items", {})
                    r = dict(r, metas=[m for m in r.get("metas", []) if items.get(m.get("id")) != "done"])
                self._json(r)
            elif path == "/upcoming":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                self._json(upcoming(days=int((q.get("days") or [7])[0])))
            elif path == "/wrapped":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                self._json(wrapped((q.get("year") or [None])[0]))
            elif re.fullmatch(r"/m/[A-Za-z0-9]{4}", path):
                body = MATCH_PAGE.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif re.fullmatch(r"/match/[A-Za-z0-9]{4}", path):
                self._json(match_state(path.split("/")[2]))
            elif re.fullmatch(r"/match/[A-Za-z0-9]{4}/kind", path):
                self._json(match_kind(path.split("/")[2]))
            elif re.fullmatch(r"/match/[A-Za-z0-9]{4}/qr.png", path):
                png = match_qr(path.split("/")[2], self._base())
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(png)
            elif path.startswith("/pick/"):
                parts = path.split("/")  # /pick/<type>/<id>
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                g = lambda k, d=None: (q.get(k) or [d])[0]
                rt = g("runtime")
                args = (parts[2], urllib.parse.unquote(parts[3]), g("aio"), g("quality", "4k"),
                        float(rt) if rt else None, g("passthrough") == "1", g("dv", "1") != "0")
                # the same question within 90 seconds gets the same answer (no flip-flopping between tests)
                self._json(cached("pick:" + "|".join(map(str, args)), 90, lambda: pick(*args)))
            elif path.startswith("/progress/tt") and path[len("/progress/tt"):].isdigit():
                self._json(title_positions(path[len("/progress/"):]))
            elif path.startswith("/next/"):
                imdb = path[len("/next/"):]
                self._json(next_episode(imdb) if imdb.startswith("tt") and imdb[2:].isdigit() else {})
            elif re.fullmatch(r"/ratings/(movie|series)/tt\d+", path):
                parts = path.split("/")
                self._json(ratings(parts[2], parts[3]))
            elif re.fullmatch(r"/reviews/(movie|series)/tt\d+", path):
                parts = path.split("/")
                self._json(reviews(parts[2], parts[3]))
            elif re.fullmatch(r"/provider/[a-z0-9]+", path):
                self._json(provider_page(path.split("/")[2]))
            elif re.fullmatch(r"/toplist/(movie|series)/[^/]+\.json", path):
                parts = path.split("/")
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                cid = urllib.parse.unquote(parts[3][:-5])
                if cid == "hulu-popular":     # Films / Series pages, when there's no Hulu chart: what's popular on it
                    self._json(service_popular(parts[2], 15, "US"))
                else:
                    self._json(toplist(parts[2], cid, (q.get("aio") or ["0"])[0] == "1"))
            elif path == "/oscars":
                # the Oscar row: which ceremony, how many films, how many you haven't watched, and any trouble
                if "refresh=1" in (urllib.parse.urlparse(self.path).query or ""):
                    threading.Thread(target=_oscar_build, daemon=True).start()
                self._json({"name": _oscar["name"], "films": len(_oscar["films"]), "unwatched": len(oscar_unwatched()),
                            "checked": _oscar["at"], "error": _oscar["error"], "pages": _oscar.get("tried", {}),
                            "titles": [f'{m["name"]}: {m["oscars"]["summary"]}' for m in oscar_unwatched()][:60],
                            **({"page": _oscar.get("section", "")} if "debug=1" in (urllib.parse.urlparse(self.path).query or "") else {})})
            elif path == "/oscars/ids":
                self._json(oscar_by_id())
            elif path == "/foryou":
                # the tailored rows: today's Because You Loved rows and this week's picks (refresh=1 builds them again)
                if "refresh=1" in (urllib.parse.urlparse(self.path).query or ""):
                    threading.Thread(target=_foryou_refresh, args=(True,), daemon=True).start()
                self._json({"day": _foryou["day"], "week": _foryou["week"], "error": _foryou["error"], "ai": bool(_anthropic_key()), "letterboxd": f"{_letterboxd_user() or 'not set'}: {len(letterboxd_diary())} entries",
                            "because": [f'{r["name"].replace("*", "")}: {len(r["metas"])}' for r in _foryou["byl"]],
                            "picks": [f'{m.get("name", "")}' + (f' - {m["why"]}' if m.get("why") else "") for m in picks_metas()]})
            elif path == "/screensaver":
                self._json(screensaver(self._base()))
            elif re.fullmatch(r"/addon/catalog/(movie|series)/ember-col-[^/]+\.json", path):
                self._json({"metas": collection_metas(path.split("/")[4][:-5])})
            elif path == "/addon-status":
                # for Home's "no rows" message: lucapi answered, so is it your addon that isn't?
                try:
                    n = len(json.loads(http_get(CFG["addon_upstream"].rstrip("/") + "/manifest.json", timeout=12)).get("catalogs", []))
                    self._json({"ok": n > 0, "lists": n})
                except Exception as e:
                    self._json({"ok": False, "error": str(e)[:200]})
            elif path == "/addon" or path.startswith("/addon/"):
                self._addon(self.path[len("/addon"):] or "/")
            elif path.startswith("/photo/"):
                self._photo(urllib.parse.unquote(path[len("/photo/"):]))
            else:
                self._json({"error": "not found"}, 404)
        except Exception as e:
            self._json({"error": str(e)}, 500)

    def _addon(self, rest):
        """Passes requests through to your Stremio addon, which only listens inside the Pi. The recommendation
        rows (New ... For You, All Time Recommendations) are steered by your loves on the way through.
        Lists are answered from the last copy straight away and refreshed behind the scenes (Home loads quicker)."""
        up = CFG["addon_upstream"].rstrip("/")
        m = re.fullmatch(r"/catalog/(movie|series)/([^/]+)\.json", rest.split("?")[0])
        name = ""
        if m:
            try:
                man = cached("addon-manifest", 3600, lambda: json.loads(http_get(up + "/manifest.json", timeout=15)))
                name = next((c.get("name", "") for c in man.get("catalogs", [])
                             if c.get("type") == m.group(1) and c.get("id") == urllib.parse.unquote(m.group(2))), "")
            except Exception:
                pass
        if m and m.group(1) == "series" and re.search(r"pick up|left off|continue", name, re.I):
            body, ctype, code = b'{"metas": []}', "application/json", 200
        else:
            body, ctype, code = addon_get(rest)
        if m and code == 200:
            try:
                all_time = bool(re.search(r"alltime", urllib.parse.unquote(m.group(2)), re.I) or re.search(r"all.?time", name, re.I))
                if all_time or re.search(r"for you|recommend", name, re.I):
                    j = json.loads(body)
                    j["metas"] = love_rerank(j.get("metas", []), m.group(1), new_only=not all_time)
                    body, ctype = json.dumps(j).encode(), "application/json"
                elif m.group(1) == "series" and re.search(r"pick up|left off|continue", name, re.I):
                    # Ember only: the shows you finished an episode of in Ember (the apps add 'Next · S E'). The
                    # addon's own list (from Trakt) is left out; Ember still logs everything you watch to Trakt.
                    j = json.loads(body)
                    j["metas"] = [{"id": u["imdb"], "type": "series", "name": ""} for u in up_next()]
                    # when you last watched each (any episode, any device), so the apps can put Continue watching
                    # in the order you watched things, mixing these with what you're part-way through
                    ids = [x.get("id") for x in j["metas"] if x.get("id")]
                    if ids:
                        with _db_lock:
                            last = dict(db().execute(
                                f"SELECT imdb, MAX(updated) FROM positions WHERE imdb IN ({','.join('?' * len(ids))}) GROUP BY imdb",
                                ids).fetchall())
                        for x in j["metas"]:
                            if last.get(x.get("id")):
                                x["watchedAt"] = datetime.fromtimestamp(last[x["id"]], TZ).isoformat()
                    body, ctype = json.dumps(j).encode(), "application/json"
            except Exception as e:
                print(f"[ember-feed] love steering skipped: {e}", flush=True)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _photo(self, name):
        folder = CFG["photos"]["folder"]
        # Only plain file names from the photos folder: no paths, no escaping it.
        if not folder or "/" in name or "\\" in name or name.startswith(".") or name not in _folder_photos():
            self._json({"error": "not found"}, 404)
            return
        p = Path(folder) / name
        ext = p.suffix.lower()
        ctype = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
                 ".heic": "image/heic", ".heif": "image/heif"}.get(ext, "application/octet-stream")
        size = p.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "public, max-age=86400")
        self.end_headers()
        with open(p, "rb") as f:
            shutil.copyfileobj(f, self.wfile)

    def log_message(self, fmt, *args):
        pass  # quiet; errors still print


def main():
    db()  # create the progress store if it's new
    if all(trakt_creds()):
        threading.Thread(target=_snapshot_loop, daemon=True).start()
    else:
        print("[ember-feed] no Trakt login found: progress store runs without Trakt", flush=True)
    start_jellyfin_proxy()
    threading.Thread(target=lambda: (time.sleep(20), rotation()), daemon=True).start()  # Home's collections, ready early
    threading.Thread(target=_keep_home_warm, daemon=True).start()
    threading.Thread(target=_flap_watch, daemon=True).start()  # the camera pop-up, from the cat tracker
    threading.Thread(target=_tapo_recorder, args=("main",), daemon=True).start()  # the Tapo: the last minute, for replays
    threading.Thread(target=_tapo_recorder, args=("sub",), daemon=True).start()
    threading.Thread(target=_tapo_motion, daemon=True).start()    # the Tapo: movement at the flap
    threading.Thread(target=_iptv_loop, daemon=True).start()      # Live TV: channels and guide, every 6 hours
    threading.Thread(target=_pp_warm, daemon=True).start()
    threading.Thread(target=_foryou_loop, daemon=True).start()    # Because You Loved, Picked For You
    threading.Thread(target=_oscar_loop, daemon=True).start()     # Oscar nominations (Wikipedia + TMDB), every 6 hours        # provider pages (Netflix, Prime Video...), every 3 hours
    srv = ThreadingHTTPServer(("0.0.0.0", CFG["port"]), Handler)
    print(f"[ember-feed] listening on :{CFG['port']}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
