"""Watch Parliament tours in Vienna and push to ntfy when >= 2 seats are free.

Watched:
  - Palais Epstein tours on 19.12.2026 (11:30 EN, 12:30 DE)
  - Parliament Photo Tours on 18.12.2026 and 19.12.2026 (15:15 EN)

MODE env: loop (check every INTERVAL_SEC for LOOP_MINUTES; daily "alive" push at 9:xx),
          check (one check), heartbeat ("alive" push), test (push current status now).
"""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.request
from zoneinfo import ZoneInfo

TOPIC = os.environ["NTFY_TOPIC"].strip()
MODE = (os.environ.get("MODE") or "loop").strip()
NTFY = "https://ntfy.sh"
BASE = "https://www.parlament.gv.at"
API = BASE + "/Filter/api/filter/data/600?js=eval&page=1&pagesize=200&sortrnr=2&ascDesc=ASC"
TZ = ZoneInfo("Europe/Vienna")
NEED = 2

# name shown in pushes, regex on FORMAT/title, dates to watch
WATCH = [
    {"name": "Palais Epstein", "short": "Epstein", "pattern": r"Palais Epstein", "days": [dt.date(2026, 12, 19)]},
    {"name": "Фототур Парламента", "short": "Фототур", "pattern": r"Photo ?Tour|Fototour",
     "days": [dt.date(2026, 12, 18), dt.date(2026, 12, 19)]},
]
ALL_DAYS = sorted({d for w in WATCH for d in w["days"]})
END = dt.datetime(2026, 12, 19, 15, 15, tzinfo=TZ)  # last watched tour start
MEETING = "Сбор: главный вход Парламента за фонтаном Афины, за 30 мин до начала, с паспортом."
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def log(*a):
    print(*a, flush=True)


def set_output(key, value):
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            f.write(f"{key}={value}\n")


def http(url, data=None, headers=None, timeout=30):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8")


def iso_utc(d):
    return d.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def fetch_tours():
    start = dt.datetime.combine(ALL_DAYS[0], dt.time(0, 0), TZ)
    end = dt.datetime.combine(ALL_DAYS[-1], dt.time(0, 0), TZ) + dt.timedelta(days=1) - dt.timedelta(milliseconds=1)
    body = json.dumps({"TERMINART": ["Führung"], "DATERANGE": [iso_utc(start), iso_utc(end)]}).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": UA,
        "Origin": BASE,
        "Referer": BASE + "/erleben/fuehrungen/einzelpersonen/index.html",
    }
    last = None
    for attempt in range(3):
        try:
            _, text = http(API, body, headers)
            return parse(json.loads(text))
        except Exception as e:  # noqa: BLE001
            last = e
            log(f"fetch attempt {attempt + 1} failed: {e!r}")
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"API недоступен: {last!r}")


def parse(data):
    col = {}
    for h in data["header"]:
        col.setdefault(h.get("feld_name") or h.get("label"), h["rnr"] - 1)
    i_date, i_time = col.get("DATUM", 0), col.get("ZEIT", 2)
    i_title, i_link = col.get("TEXT", 3), col.get("Link", 4)
    i_fmt, i_book = col.get("FORMAT", 19), col.get("BUCHUNG", 23)
    i_avail, i_lang = col.get("VERFUEGBAR", 27), col.get("FUEHRUNGSSPRACHE", 28)
    tours, seen = [], set()
    for row in data.get("rows", []):
        text = f"{row[i_fmt] or ''} {row[i_title] or ''}"
        try:
            day = dt.datetime.strptime(row[i_date], "%d.%m.%Y").date()
        except Exception:  # noqa: BLE001
            continue
        watch = next((w for w in WATCH if day in w["days"] and re.search(w["pattern"], text, re.I)), None)
        if not watch or row[i_link] in seen:
            continue
        seen.add(row[i_link])
        book = (row[i_book] or "").strip()
        m = re.search(r"(\d+)\s*/\s*(\d+)", book)
        if m:
            free, total = int(m.group(1)), int(m.group(2))
        elif re.search(r"booked out|ausgebucht|cancelled|abgesagt", book, re.I) or row[i_avail] == "A":
            free, total = 0, None
        else:
            free, total = None, None
        try:
            langs = json.loads(row[i_lang] or "[]")
        except Exception:  # noqa: BLE001
            langs = [row[i_lang]]
        lang = {"Englisch": "EN", "Deutsch": "DE"}.get(langs[0] if langs else "", ",".join(map(str, langs)))
        hh, mm = map(int, row[i_time].split(":"))
        tours.append({
            "watch": watch["name"],
            "short": watch["short"],
            "day": day,
            "time": row[i_time],
            "start": dt.datetime.combine(day, dt.time(hh, mm), TZ),
            "lang": lang,
            "status": book or str(row[i_avail]),
            "free": free,
            "total": total,
            "open": row[i_avail] == "J",
            "url": BASE + row[i_link] + "?selectedtab=anmeldung",
        })
    tours.sort(key=lambda t: (t["start"], t["watch"], t["url"]))
    return tours


def ntfy_recent(since):
    try:
        _, text = http(f"{NTFY}/{TOPIC}/json?poll=1&since={since}", headers={"User-Agent": UA})
    except Exception as e:  # noqa: BLE001
        log(f"ntfy poll failed: {e!r}")
        return []
    out = []
    for line in text.splitlines():
        try:
            ev = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        if ev.get("event") == "message":
            out.append(ev)
    return out


def publish(title, message, priority=3, tags=None, click=None, actions=None, dedupe_since=None):
    if dedupe_since:
        for ev in ntfy_recent(dedupe_since):
            if ev.get("title") == title and ev.get("message") == message:
                log(f"skip duplicate push (same one sent within {dedupe_since})")
                return
    payload = {"topic": TOPIC, "title": title, "message": message, "priority": priority}
    if tags:
        payload["tags"] = tags
    if click:
        payload["click"] = click
    if actions:
        payload["actions"] = actions
    http(NTFY, json.dumps(payload).encode("utf-8"), {"Content-Type": "application/json", "User-Agent": UA})
    log(f"pushed: {title} | {message}")


def label(t):
    return f"{t['day']:%d.%m} {t['time']} {t['watch']} ({t['lang']})"


def status_line(t):
    return f"{label(t)} — {t['status']}"


HEARTBEAT_TITLE = "Мониторинг Парламента работает"
MISS_STREAK = 0
LAST_STATUS = {}  # url -> status, to push on any change of seats
MISS_ALERT_AFTER = int(os.environ.get("MISS_ALERT_AFTER", "3"))  # consecutive checks before a "site changed" push


def finish():
    publish("Мониторинг Парламента", "Мониторинг завершён: все отслеживаемые экскурсии уже начались.",
            priority=4, tags=["checkered_flag"], dedupe_since="1d")
    set_output("done", "true")


def run_once(mode, now):
    """One check of the calendar. mode: check | test | heartbeat."""
    try:
        tours = fetch_tours()
    except Exception as e:  # noqa: BLE001
        log(str(e))
        publish("Мониторинг Парламента не работает",
                f"Сайт Парламента не ответил: {str(e)[:200]}. Продолжаю пробовать.",
                priority=4, tags=["warning"], dedupe_since="3h")
        return

    for t in tours:
        log(status_line(t))

    def find_missing(ts):
        return [w["name"] for w in WATCH
                if any(dt.datetime.combine(d, dt.time(23, 59), TZ) > now for d in w["days"])
                and not any(t["watch"] == w["name"] for t in ts)]

    global MISS_STREAK
    missing = find_missing(tours)
    if missing:
        # The site sometimes returns an incomplete list for a moment: re-check before worrying.
        time.sleep(15)
        try:
            retry = fetch_tours()
            if len(retry) >= len(tours):
                tours = retry
                for t in tours:
                    log("retry: " + status_line(t))
        except Exception as e:  # noqa: BLE001
            log(f"retry failed: {e!r}")
        missing = find_missing(tours)
    MISS_STREAK = MISS_STREAK + 1 if missing else 0
    if missing:
        log(f"missing in calendar ({MISS_STREAK} check(s) in a row): {missing}")
    if missing and MISS_STREAK >= MISS_ALERT_AFTER:
        publish("Мониторинг Парламента: что-то не так",
                "В календаре сайта не нашлось уже ~" + str(MISS_STREAK * 2) + " мин: " + ", ".join(missing)
                + " (отменены или сайт изменился).",
                priority=4, tags=["warning"], dedupe_since="6h")

    changed = []
    for t in tours:
        prev = LAST_STATUS.get(t["url"])
        if prev is not None and prev != t["status"]:
            changed.append(f"{label(t)}: {prev} → {t['status']}")
        LAST_STATUS[t["url"]] = t["status"]
    if changed and mode == "check":
        publish("Парламент: места изменились", f"{now:%H:%M:%S}\n" + "\n".join(changed),
                priority=4, tags=["arrows_counterclockwise"], click=tours[0]["url"])

    summary = "\n".join(status_line(t) for t in tours) or "экскурсий не найдено"
    if mode == "test":
        publish("Мониторинг Парламента: тест", "Пуши работают. Сейчас:\n" + summary,
                priority=4, tags=["white_check_mark"])
        return
    if mode == "heartbeat":
        publish(HEARTBEAT_TITLE, "Проверка каждые ~2 мин. Сейчас:\n" + summary, priority=4, tags=["eyes"])
        return

    good = [t for t in tours if t["start"] > now and
            ((t["free"] is not None and t["free"] >= NEED) or (t["free"] is None and t["open"]))]
    if not good:
        log("no tour with enough free seats")
        return

    lines = []
    for t in good:
        seats = f"{t['free']} из {t['total']} мест свободно" if t["free"] is not None else "запись открыта"
        lines.append(f"{label(t)}: {seats}")
    message = "\n".join(lines) + "\n" + MEETING
    actions = [{"action": "view", "label": f"Записаться: {t['short']} {t['day']:%d.%m} {t['time']}", "url": t["url"],
                "clear": True} for t in good[:3]]
    publish("Парламент: ЕСТЬ МЕСТА!", message, priority=5, tags=["rotating_light"],
            click=good[0]["url"], actions=actions, dedupe_since="8m")


def heartbeat_due(now):
    if now.hour != 9:
        return False
    return not any(ev.get("title") == HEARTBEAT_TITLE for ev in ntfy_recent("2h"))


def loop():
    minutes = int(os.environ.get("LOOP_MINUTES", "340"))
    interval = int(os.environ.get("INTERVAL_SEC", "120"))
    deadline = time.monotonic() + minutes * 60
    n = 0
    while True:
        now = dt.datetime.now(TZ)
        if now > END:
            finish()
            return
        n += 1
        log(f"--- check {n} at {now:%d.%m %H:%M:%S}")
        try:
            if heartbeat_due(now):
                run_once("heartbeat", now)  # heartbeat push also reports current statuses
            run_once("check", now)
        except Exception as e:  # noqa: BLE001
            log(f"check failed: {e!r}")
        if time.monotonic() + interval > deadline:
            log(f"loop window over after {n} checks; next run continues")
            return
        time.sleep(interval)


def main():
    now = dt.datetime.now(TZ)
    log(f"mode={MODE} now={now.isoformat()}")
    if MODE == "loop":
        loop()
        return
    if MODE == "check" and now > END:
        finish()
        return
    run_once(MODE, now)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        log(f"unexpected error: {e!r}")
        sys.exit(1)
