"""Watch Palais Epstein tours on 19.12.2026 and push to ntfy when >= 2 seats are free.

MODE env: check (default), heartbeat (daily "alive" push), test (push current status now).
"""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

TOPIC = os.environ["NTFY_TOPIC"].strip()
MODE = (os.environ.get("MODE") or "check").strip()
NTFY = "https://ntfy.sh"
BASE = "https://www.parlament.gv.at"
API = BASE + "/Filter/api/filter/data/600?js=eval&page=1&pagesize=20&sortrnr=2&ascDesc=ASC"
TZ = ZoneInfo("Europe/Vienna")
DAY = dt.date(2026, 12, 19)
NEED = 2
END = dt.datetime(2026, 12, 19, 12, 30, tzinfo=TZ)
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
    start = dt.datetime.combine(DAY, dt.time(0, 0), TZ)
    end = start + dt.timedelta(days=1) - dt.timedelta(milliseconds=1)
    body = json.dumps({
        "TERMINART": ["Führung"],
        "FORMAT": ["Führung Palais Epstein"],
        "DATERANGE": [iso_utc(start), iso_utc(end)],
    }).encode("utf-8")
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
            status, text = http(API, body, headers)
            data = json.loads(text)
            return parse(data)
        except Exception as e:  # noqa: BLE001
            last = e
            log(f"fetch attempt {attempt + 1} failed: {e!r}")
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"API недоступен: {last!r}")


def parse(data):
    header = data["header"]
    col = {}
    for h in header:
        name = h.get("feld_name") or h.get("label")
        col.setdefault(name, h["rnr"] - 1)
    i_date = col.get("DATUM", 0)
    i_time = col.get("ZEIT", 2)
    i_link = col.get("Link", 4)
    i_book = col.get("BUCHUNG", 23)
    i_avail = col.get("VERFUEGBAR", 27)
    i_lang = col.get("FUEHRUNGSSPRACHE", 28)
    tours = []
    for row in data.get("rows", []):
        if row[i_date] != DAY.strftime("%d.%m.%Y"):
            continue
        book = (row[i_book] or "").strip()
        m = re.search(r"(\d+)\s*/\s*(\d+)", book)
        if m:
            free, total = int(m.group(1)), int(m.group(2))
        elif re.search(r"booked out|ausgebucht", book, re.I) or row[i_avail] == "A":
            free, total = 0, None
        else:
            free, total = None, None  # unknown format
        lang_raw = row[i_lang] or "[]"
        try:
            langs = json.loads(lang_raw)
        except Exception:  # noqa: BLE001
            langs = [lang_raw]
        lang = {"Englisch": "EN", "Deutsch": "DE"}.get(langs[0] if langs else "", ",".join(langs))
        hh, mm = map(int, row[i_time].split(":"))
        tours.append({
            "time": row[i_time],
            "start": dt.datetime.combine(DAY, dt.time(hh, mm), TZ),
            "lang": lang,
            "status": book or str(row[i_avail]),
            "free": free,
            "total": total,
            "open": row[i_avail] == "J",
            "url": BASE + row[i_link] + "?selectedtab=anmeldung",
        })
    return tours


def ntfy_recent(since):
    """Messages published to the topic within `since` (e.g. '30m')."""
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
    http(NTFY, json.dumps(payload).encode("utf-8"),
         {"Content-Type": "application/json", "User-Agent": UA})
    log(f"pushed: {title} | {message}")


def status_line(t):
    return f"{t['time']} {t['lang']} — {t['status']}"


def main():
    now = dt.datetime.now(TZ)
    log(f"mode={MODE} now={now.isoformat()}")

    if MODE == "check" and now > END:
        publish("Palais Epstein 19.12", "Мониторинг завершён, экскурсии 19.12 уже начались.",
                priority=2, tags=["checkered_flag"], dedupe_since="1d")
        set_output("done", "true")
        return

    try:
        tours = fetch_tours()
    except Exception as e:  # noqa: BLE001
        log(str(e))
        publish("Palais Epstein: проверка не работает",
                f"Сайт Парламента не ответил: {str(e)[:200]}. Проверю снова через 10 минут.",
                priority=3, tags=["warning"], dedupe_since="3h")
        return

    for t in tours:
        log(status_line(t))
    if not tours:
        publish("Palais Epstein: проверка не работает",
                "Экскурсий на 19.12 нет в календаре сайта (отменены или сайт изменился).",
                priority=3, tags=["warning"], dedupe_since="6h")
        return

    upcoming = [t for t in tours if t["start"] > now]
    summary = "\n".join(status_line(t) for t in tours)

    if MODE == "test":
        publish("Palais Epstein: тест мониторинга",
                "Пуши работают. Сейчас на 19.12:\n" + summary, priority=3, tags=["white_check_mark"])
        return
    if MODE == "heartbeat":
        publish("Palais Epstein: мониторинг работает",
                "Проверка каждые ~10 мин. Сейчас на 19.12:\n" + summary, priority=2, tags=["eyes"])
        return

    good = [t for t in upcoming
            if (t["free"] is not None and t["free"] >= NEED) or (t["free"] is None and t["open"])]
    if not good:
        log("no tour with enough free seats")
        return

    lines = []
    for t in good:
        seats = f"{t['free']} из {t['total']} мест свободно" if t["free"] is not None else "запись открыта"
        lines.append(f"{t['time']} ({t['lang']}): {seats}")
    message = "\n".join(lines) + "\n" + MEETING
    actions = [{"action": "view", "label": f"Записаться {t['time']} {t['lang']}", "url": t["url"], "clear": True}
               for t in good[:3]]
    publish("Palais Epstein 19.12: ЕСТЬ МЕСТА!", message, priority=5, tags=["rotating_light"],
            click=good[0]["url"], actions=actions, dedupe_since="30m")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        log(f"unexpected error: {e!r}")
        sys.exit(1)
