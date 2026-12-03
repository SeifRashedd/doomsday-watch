#!/usr/bin/env python3
"""
Avengers: Doomsday showtime watcher
VOX City Centre Almaza + Scene Cinemas Cairo Festival City
Sends WhatsApp alerts (CallMeBot) when a showtime matching your rules opens up.

Usage:
  python doomsday_watch.py              # check once (for cron / Task Scheduler / GitHub Actions)
  python doomsday_watch.py --loop 15    # keep running, check every 15 minutes
  python doomsday_watch.py --dry-run    # print matches, don't send WhatsApp
  python doomsday_watch.py --test-whatsapp   # send a test message to everyone
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests
from bs4 import BeautifulSoup

try:
    from zoneinfo import ZoneInfo
    CAIRO = ZoneInfo("Africa/Cairo")
except Exception:  # pragma: no cover
    CAIRO = None

# ============================ SETTINGS ============================

VOX_BASE = "https://egy.voxcinemas.com"
VOX_MOVIE_SLUG = "avengers-doomsday"
VOX_CINEMA_NAME = "City Centre Almaza"          # exactly as shown on the VOX page

SCENE_BASE = "https://scenecinemas.com"
SCENE_BRANCH = "cfc"                              # Cairo Festival City
SCENE_MOVIE_KEYWORD = "avengers-doomsday"
SCENE_FALLBACK_URL = (
    "https://scenecinemas.com/english/cfc/movie-details/"
    "avengers-doomsday-infinity-vision-sx-4dx.html"
)

# Scene only: alert only if at least this share of the hall is still free.
# When a show is almost full, what's left is usually the front rows.
SCENE_MIN_FREE_RATIO = float(os.getenv("SCENE_MIN_FREE_RATIO", "0.25"))

# Time rules (24h clock). Python weekday(): Mon=0 ... Sun=6
#   Sun–Wed : 18:15 → 21:00
#   Thu     : 18:00 → 21:00
#   Fri, Sat: any time
RULES = {
    6: ("18:15", "21:00"),  # Sunday
    0: ("18:15", "21:00"),  # Monday
    1: ("18:15", "21:00"),  # Tuesday
    2: ("18:15", "21:00"),  # Wednesday
    3: ("18:00", "21:00"),  # Thursday
    4: None,                # Friday  -> any time
    5: None,                # Saturday -> any time
}

STATE_FILE = Path(os.getenv("STATE_FILE", Path(__file__).with_name("state.json")))
RECIPIENTS_FILE = Path(__file__).with_name("recipients.txt")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,ar;q=0.8",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
}

# Which sites this copy checks: "vox,scene" (default), or just one of them.
# Useful when one site blocks GitHub's servers: run that one from your own computer.
SITES = {s.strip().lower() for s in os.getenv("SITES", "vox,scene").split(",") if s.strip()}

AR_DAYS = ["الاتنين", "التلات", "الأربع", "الخميس", "الجمعة", "السبت", "الحد"]

# ============================ HELPERS ============================


def now_cairo():
    return datetime.now(CAIRO) if CAIRO else datetime.now()


def parse_time(t: str):
    """'7:00pm', '7:00 PM', '12:00 AM' -> (hour, minute) with after-midnight shows as 24+."""
    m = re.match(r"\s*(\d{1,2}):(\d{2})\s*([ap]m)\s*$", t.strip(), re.I)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2)), m.group(3).lower()
    if ap == "pm" and h != 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h < 6:  # 12:00 AM, 1:30 AM ... belong to the late night of the same program day
        h += 24
    return h, mi


def hm(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def matches_rules(d: date, t: str) -> bool:
    pt = parse_time(t)
    if not pt:
        return False
    rule = RULES[d.weekday()]
    if rule is None:
        return True
    minutes = pt[0] * 60 + pt[1]
    return hm(rule[0]) <= minutes <= hm(rule[1])


def get(url, session):
    r = session.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.text


# ============================ VOX ============================


def parse_vox_page(html: str, cinema_name: str):
    """Return (list_of_date_strings_YYYYMMDD, list_of_shows) for one VOX movie page."""
    soup = BeautifulSoup(html, "html.parser")
    dates = set()
    for a in soup.select("nav.date-filter a[href]"):
        m = re.search(r"[?&]d=(\d{8})", a["href"])
        if m:
            dates.add(m.group(1))

    shows = []
    for h3 in soup.find_all("h3"):
        if h3.get_text(strip=True).lower() != cinema_name.lower():
            continue
        ol = h3.find_next_sibling("ol")
        if not ol:
            continue
        for fmt_li in ol.find_all("li", recursive=False):
            fmt = fmt_li.find("strong")
            fmt = fmt.get_text(strip=True) if fmt else "?"
            inner = fmt_li.find("ol")
            if not inner:
                continue
            for li in inner.find_all("li", recursive=False):
                a = li.find("a", href=True)
                label = li.get_text(strip=True)
                shows.append({
                    "format": fmt,
                    "time": label,
                    "available": a is not None,
                    "url": a["href"] if a else None,
                })
    return sorted(dates), shows


def check_vox(session):
    base_url = f"{VOX_BASE}/movies/{VOX_MOVIE_SLUG}"
    html = get(base_url, session)
    dates, _ = parse_vox_page(html, VOX_CINEMA_NAME)
    # the first (currently selected) day has no link, so add the day before the first link
    if dates:
        first = datetime.strptime(dates[0], "%Y%m%d").date() - timedelta(days=1)
        dates = [first.strftime("%Y%m%d")] + dates

    results = []
    for d in dates:
        page = get(f"{base_url}?d={d}", session)
        _, shows = parse_vox_page(page, VOX_CINEMA_NAME)
        day = datetime.strptime(d, "%Y%m%d").date()
        for s in shows:
            if s["available"] and matches_rules(day, s["time"]):
                results.append({
                    "cinema": "VOX ألماظة",
                    "date": day.isoformat(),
                    "time": s["time"],
                    "format": s["format"],
                    "url": s["url"] or base_url,
                    "note": "",
                })
        time.sleep(1)
    return results


# ============================ SCENE ============================


def extract_scene_program(html: str):
    marker = "window.SCENE_BRANCH_PROGRAM"
    i = html.find(marker)
    if i < 0:
        raise ValueError("SCENE_BRANCH_PROGRAM not found in page")
    j = html.find("{", i)
    obj, _ = json.JSONDecoder().raw_decode(html[j:])
    return obj


def find_scene_movie_url(session):
    try:
        html = get(f"{SCENE_BASE}/english/{SCENE_BRANCH}", session).replace("\\/", "/")
        m = re.search(
            r'(/english/%s/movie-details/[^"\'\s<>]*%s[^"\'\s<>]*\.html)'
            % (re.escape(SCENE_BRANCH), re.escape(SCENE_MOVIE_KEYWORD)),
            html,
        )
        if m:
            return SCENE_BASE + m.group(1)
    except requests.RequestException:
        pass
    return SCENE_FALLBACK_URL


def parse_scene_program(program: dict, page_url: str):
    results = []
    days = program.get("film", {}).get("days", {}) or {}
    for d, formats in days.items():
        day = date.fromisoformat(d)
        for f in formats:
            fmt = f.get("format", "?") + (f" {f['variant']}" if f.get("variant") else "")
            seats = f.get("seats", {}) or {}
            for t in f.get("times", []):
                info = seats.get(t, {})
                cap, left = info.get("cap") or 0, info.get("left") or 0
                if info.get("sold") or left <= 0:
                    continue
                if not matches_rules(day, t):
                    continue
                if cap and left / cap < SCENE_MIN_FREE_RATIO:
                    continue
                results.append({
                    "cinema": "Scene كايرو فيستيفال",
                    "date": d,
                    "time": t,
                    "format": fmt,
                    "url": page_url,
                    "note": f"فاضي {left} من {cap}",
                })
    return results


def check_scene(session):
    url = find_scene_movie_url(session)
    html = get(url, session)
    return parse_scene_program(extract_scene_program(html), url)


# ============================ WHATSAPP ============================


def load_recipients():
    """Format: one per line  +2010xxxxxxxx:APIKEY   (or env RECIPIENTS separated by commas)."""
    raw = os.getenv("RECIPIENTS", "")
    if not raw and RECIPIENTS_FILE.exists():
        raw = RECIPIENTS_FILE.read_text(encoding="utf-8")
    out = []
    for part in re.split(r"[,\n]", raw):
        part = part.strip()
        if not part or part.startswith("#"):
            continue
        phone, _, key = part.rpartition(":")
        if phone and key:
            out.append((phone.strip(), key.strip()))
    return out


TELEGRAM_FILE = Path(__file__).with_name("telegram.txt")


def load_telegram():
    """TELEGRAM_TOKEN / TELEGRAM_CHAT_ID env vars, or telegram.txt with lines TOKEN=... and CHAT_ID=..."""
    token, chat = os.getenv("TELEGRAM_TOKEN", "").strip(), os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if (not token or not chat) and TELEGRAM_FILE.exists():
        for line in TELEGRAM_FILE.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            if k.strip().upper() == "TOKEN" and not token:
                token = v.strip()
            if k.strip().upper() == "CHAT_ID" and not chat:
                chat = v.strip()
    return (token, chat) if token and chat else None


def send_telegram(text: str):
    tg = load_telegram()
    if not tg:
        return False
    token, chat = tg
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": text.replace("*", ""), "disable_web_page_preview": True},
            timeout=30,
        )
        print(f"Telegram: {'OK' if r.ok else 'FAILED ' + r.text[:200]}")
        return r.ok
    except requests.RequestException as e:
        print(f"Telegram: ERROR {e}")
        return False


def find_telegram_chats():
    token = os.getenv("TELEGRAM_TOKEN", "").strip()
    if not token and TELEGRAM_FILE.exists():
        for line in TELEGRAM_FILE.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            if k.strip().upper() == "TOKEN":
                token = v.strip()
    if not token:
        print("Put TOKEN=... in telegram.txt (or TELEGRAM_TOKEN env) first.")
        return
    r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=30).json()
    chats = {}
    for u in r.get("result", []):
        for key in ("message", "my_chat_member", "channel_post"):
            c = (u.get(key) or {}).get("chat")
            if c:
                chats[c["id"]] = c.get("title") or c.get("username") or c.get("first_name")
    if not chats:
        print("No chats yet: add the bot to your group, send /start in the group, then run this again.")
    for cid, name in chats.items():
        print(f"CHAT_ID={cid}    ({name})")


GREENAPI_FILE = Path(__file__).with_name("greenapi.txt")


def load_greenapi():
    """WhatsApp from YOUR number via GREEN-API (free Developer plan).
    Env: GREENAPI_ID, GREENAPI_TOKEN, GREENAPI_CHAT (group id ...@g.us), optional GREENAPI_URL.
    Or greenapi.txt with lines ID=..., TOKEN=..., CHAT=..., URL=..."""
    cfg = {
        "ID": os.getenv("GREENAPI_ID", "").strip(),
        "TOKEN": os.getenv("GREENAPI_TOKEN", "").strip(),
        "CHAT": os.getenv("GREENAPI_CHAT", "").strip(),
        "URL": os.getenv("GREENAPI_URL", "").strip(),
    }
    if GREENAPI_FILE.exists():
        for line in GREENAPI_FILE.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            k = k.strip().upper()
            if k in cfg and not cfg[k]:
                cfg[k] = v.strip()
    cfg["URL"] = (cfg["URL"] or "https://api.green-api.com").rstrip("/")
    return cfg


def send_greenapi(text: str):
    c = load_greenapi()
    if not (c["ID"] and c["TOKEN"] and c["CHAT"]):
        return False
    try:
        r = requests.post(
            f"{c['URL']}/waInstance{c['ID']}/sendMessage/{c['TOKEN']}",
            json={"chatId": c["CHAT"], "message": text},
            timeout=30,
        )
        print(f"WhatsApp group (GREEN-API): {'OK' if r.ok else 'FAILED ' + r.text[:200]}")
        return r.ok
    except requests.RequestException as e:
        print(f"WhatsApp group (GREEN-API): ERROR {e}")
        return False


def find_wa_groups():
    c = load_greenapi()
    if not (c["ID"] and c["TOKEN"]):
        print("Set GREENAPI_ID and GREENAPI_TOKEN first.")
        return
    r = requests.get(f"{c['URL']}/waInstance{c['ID']}/getContacts/{c['TOKEN']}", timeout=60)
    if not r.ok:
        print("FAILED", r.status_code, r.text[:300])
        return
    groups = [x for x in r.json() if str(x.get("id", "")).endswith("@g.us")]
    if not groups:
        print("No WhatsApp groups found yet (send any message in the group, then try again).")
    for g in groups:
        print(f"CHAT={g['id']}    ({g.get('name') or g.get('contactName') or ''})")


def has_any_channel():
    g = load_greenapi()
    return bool(load_recipients() or load_telegram() or (g["ID"] and g["TOKEN"] and g["CHAT"]))


def send_whatsapp(text: str, dry_run=False):
    """Send an alert on every configured channel (Telegram group + WhatsApp via CallMeBot)."""
    recipients = load_recipients()
    if dry_run or not has_any_channel():
        if not dry_run:
            print("!! No Telegram or WhatsApp configured.")
        print("----- MESSAGE -----\n" + text + "\n-------------------")
        return
    send_telegram(text)
    send_greenapi(text)
    if not recipients:
        return
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) > 900:
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    chunks.append(cur)
    for phone, key in recipients:
        for c in chunks:
            try:
                r = requests.get(
                    "https://api.callmebot.com/whatsapp.php",
                    params={"phone": phone, "text": c, "apikey": key},
                    timeout=30,
                )
                ok = r.status_code == 200 and "error" not in r.text.lower()
                print(f"WhatsApp -> {phone[:6]}***: {'OK' if ok else 'FAILED ' + str(r.status_code)}")
            except requests.RequestException as e:
                print(f"WhatsApp -> {phone[:6]}***: ERROR {e}")
            time.sleep(3)  # be gentle with the free API


# ============================ MAIN ============================


def load_state():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"seen": [], "fail": {}}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def key_of(r):
    return f"{r['cinema']}|{r['date']}|{r['format']}|{r['time']}"


def fmt_line(r):
    d = date.fromisoformat(r["date"])
    note = f" ({r['note']})" if r["note"] else ""
    pt = parse_time(r["time"])
    late = " (بعد نص الليل)" if pt and pt[0] >= 24 else ""
    return f"• {AR_DAYS[d.weekday()]} {d.day}/{d.month} - {r['time']}{late} - {r['format']}{note}\n  {r['url']}"


def parse_vox_report(text: str):
    """VOX results reported from a real browser check, e.g.
    '2026-12-21|7:15pm|Standard|8 good seats, 4 together; 2026-12-22|7:15pm|Standard|...'"""
    out = []
    for part in re.split(r"[;\n]", text or ""):
        bits = [b.strip() for b in part.split("|")]
        if len(bits) < 3 or not re.match(r"\d{4}-\d{2}-\d{2}$", bits[0]):
            continue
        out.append({
            "cinema": "VOX ألماظة",
            "date": bits[0],
            "time": bits[1],
            "format": bits[2],
            "url": f"{VOX_BASE}/movies/{VOX_MOVIE_SLUG}",
            "note": bits[3] if len(bits) > 3 else "",
        })
    return out


def run_once(dry_run=False, vox_report=None):
    state = load_state()
    session = requests.Session()
    today = now_cairo().date()
    found, ok_sites = [], set()

    checks = (("VOX", check_vox), ("Scene", check_scene))
    if vox_report is not None:  # results handed in by the browser check: only VOX this time
        checks = (("VOX", lambda s: parse_vox_report(vox_report)),)

    for name, fn in checks:
        if vox_report is None and name.lower() not in SITES:
            continue
        try:
            res = fn(session)
            found += res
            ok_sites.add(name)
            state["fail"][name] = 0
            print(f"[{name}] {len(res)} matching showtimes")
        except Exception as e:
            n = state["fail"].get(name, 0) + 1
            state["fail"][name] = n
            print(f"[{name}] ERROR ({n} in a row): {e}")
            if n == 3:
                send_whatsapp(f"⚠️ سكريبت دومز داي: موقع {name} بيدي خطأ 3 مرات ورا بعض.\n{e}", dry_run)

    found = [r for r in found if date.fromisoformat(r["date"]) >= today]

    if dry_run:
        print("Dry run - matching showtimes now (nothing sent, nothing saved):")
        for r in found:
            print("   ", r["cinema"], r["date"], r["time"], r["format"], r["note"])
        return

    if not has_any_channel():
        # don't mark anything as "seen" until someone can actually receive alerts
        print("!! No recipients configured yet - test run only. Found:")
        for r in found:
            print("   ", r["cinema"], r["date"], r["time"], r["format"], r["note"])
        return
    current = {key_of(r) for r in found}
    prev = set(state.get("seen", []))
    new = [r for r in found if key_of(r) not in prev]

    # keep "seen" only for sites we could check now, so a show that sells out and
    # comes back later gets announced again
    kept_from_failed = {k for k in prev if not any(k.startswith(c) for c in
                        (["VOX ألماظة"] if "VOX" in ok_sites else []) +
                        (["Scene كايرو فيستيفال"] if "Scene" in ok_sites else []))}
    state["seen"] = sorted(current | kept_from_failed)
    save_state(state)

    if new:
        new.sort(key=lambda r: (r["date"], parse_time(r["time"]) or (0, 0)))
        msg = "🎬 *Avengers: Doomsday* - حفلات جديدة مناسبة:\n\n"
        for cinema in sorted({r["cinema"] for r in new}):
            msg += f"📍 *{cinema}*\n" + "\n".join(fmt_line(r) for r in new if r["cinema"] == cinema) + "\n\n"
        msg += "احجز بسرعة 🏃‍♂️"
        send_whatsapp(msg, dry_run)
    else:
        print("No new matching showtimes.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--loop", type=int, default=0, help="repeat every N minutes")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--test-whatsapp", "--test", dest="test_whatsapp", action="store_true")
    ap.add_argument("--find-chat", action="store_true", help="print Telegram chat IDs the bot can see")
    ap.add_argument("--find-wa-group", action="store_true", help="print WhatsApp group IDs (GREEN-API)")
    ap.add_argument("--vox-report", default=None,
                    help="VOX showtimes found by the browser check: 'YYYY-MM-DD|time|format|note; ...' ('' = none)")
    a = ap.parse_args()

    if a.vox_report is not None:
        print(f"=== VOX report {now_cairo():%Y-%m-%d %H:%M} ===")
        run_once(a.dry_run, vox_report=a.vox_report)
        return

    if a.find_chat:
        find_telegram_chats()
        return
    if a.find_wa_group:
        find_wa_groups()
        return
    if a.test_whatsapp:
        send_whatsapp("✅ تجربة: سكريبت متابعة Avengers: Doomsday شغال وهيبعتلك هنا.", a.dry_run)
        return
    while True:
        print(f"=== {now_cairo():%Y-%m-%d %H:%M} ===")
        run_once(a.dry_run)
        if not a.loop:
            break
        time.sleep(a.loop * 60)


if __name__ == "__main__":
    sys.exit(main())
