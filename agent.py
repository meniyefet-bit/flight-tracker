"""Flight price tracker: scans Google Flights (via fast-flights) once a day for
the configured destinations / airlines / date window and reports the best fare
per destination to Telegram, compared with the previous day.

Files: config.json (settings), history.json (daily best prices), state.json.
Secrets (environment): TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID.
"""
import json
import os
import time
import urllib.parse
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

CONFIG_PATH = "config.json"
HISTORY_PATH = "history.json"
STATE_PATH = "state.json"

IL = ZoneInfo("Asia/Jerusalem")
SEND_HOUR = 20                  # scheduled runs wait until 20:00 Israel time
PENDING_PATH = "pending.json"      # report waiting for the 20:00 send workflow
SCAN_BUDGET_SECONDS = 240 * 60
PAUSE_SECONDS = 0.5
WORKERS = 4
RETRIES = 2
MAX_CONSECUTIVE_FAILS = 60

HELP_TEXT = (
    "פקודות זמינות (השינוי ייכנס לתוקף בסריקה הבאה):\n"
    "/list - הצגת ההגדרות הנוכחיות\n"
    "/add_dest קוד[,קוד] שם europe|far - הוספת יעד (europe = ישיר בלבד, far = עד קונקשן אחד)\n"
    "   דוגמה: /add_dest HAN,SGN וייטנאם far\n"
    "/remove_dest שם-או-קוד - הסרת יעד\n"
    "/add_airline שם [קישור] - הוספת חברת תעופה\n"
    "/remove_airline שם - הסרת חברה\n"
    "/threshold מספר - סף ירידת מחיר להדגשה באחוזים\n"
    "/anomaly מספר - סף ירידה (באחוזים, מיום לפני) שנחשבת מחיר חריג ומאומתת מיידית\n"
    "לחיפוש מיידי: GitHub ← Actions ← Daily flight scan ← Run workflow"
)


# ----------------------------------------------------------------- files
def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)


# -------------------------------------------------------------- telegram
def tg_call(method, params):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        print("Telegram: TELEGRAM_BOT_TOKEN secret is missing/empty")
        return None
    token = token.strip()
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=data)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode()[:200]
        except Exception:  # noqa: BLE001
            pass
        print(f"Telegram error: HTTP {exc.code} {body}")
        return None
    except Exception as exc:  # noqa: BLE001
        print("Telegram error:", type(exc).__name__)
        return None


def split_message(text, limit=3800):
    chunks, current = [], ""
    for line in text.split("\n"):
        if len(current) + len(line) + 1 > limit and current:
            chunks.append(current)
            current = ""
        current += line + "\n"
    if current.strip():
        chunks.append(current)
    return chunks


def tg_send(text):
    print(text, flush=True)
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not chat:
        return
    for chunk in split_message(text):
        tg_call("sendMessage", {"chat_id": chat, "text": chunk, "disable_web_page_preview": "true"})


# -------------------------------------------------------------- commands
def find_dest(cfg, key):
    key = key.strip().lower()
    for d in cfg["destinations"]:
        if d["name"].lower() == key or key.upper() in d["airports"]:
            return d
    return None


def handle_command(cfg, text):
    parts = text.strip().split()
    if not parts:
        return None
    cmd = parts[0].split("@")[0].lower()
    args = parts[1:]

    if cmd in ("/start", "/help"):
        return HELP_TEXT

    if cmd == "/list":
        lines = ["יעדים:"]
        for d in cfg["destinations"]:
            kind = "ישיר בלבד" if d["max_stops"] == 0 else "עד קונקשן אחד"
            lines.append(f"• {d['name']} ({', '.join(d['airports'])}) - {kind}")
        lines.append("")
        lines.append("חברות: " + ", ".join(a["name"] for a in cfg["airlines"]))
        w = cfg["window"]
        lines.append(f"תאריכים: יציאה מ-{w['depart_from']}, חזרה עד {w['return_by']}, {w['min_days']}-{w['max_days']} ימים")
        lines.append(f"סף הדגשת ירידה: {cfg['drop_threshold_pct']}%")
        lines.append(f"סף מחיר חריג: {cfg.get('anomaly_drop_pct', 30)}%")
        return "\n".join(lines)

    if cmd == "/add_dest":
        if len(args) < 3 or args[-1].lower() not in ("europe", "far"):
            return "שימוש: /add_dest קוד[,קוד] שם europe|far\nדוגמה: /add_dest VIE וינה europe"
        codes = [c.upper() for c in args[0].split(",") if c]
        if not all(len(c) == 3 and c.isalpha() for c in codes):
            return "קוד שדה תעופה חייב להיות 3 אותיות באנגלית (למשל PRG)."
        name = " ".join(args[1:-1])
        max_stops = 0 if args[-1].lower() == "europe" else 1
        existing = find_dest(cfg, name)
        if existing:
            existing.update(airports=codes, max_stops=max_stops, active=True)
            return f"היעד {name} עודכן."
        cfg["destinations"].append({"name": name, "airports": codes, "max_stops": max_stops, "active": True})
        return f"היעד {name} ({', '.join(codes)}) נוסף. ייסרק בריצה הבאה."

    if cmd == "/remove_dest":
        if not args:
            return "שימוש: /remove_dest שם-או-קוד"
        dest = find_dest(cfg, " ".join(args))
        if not dest:
            return "היעד לא נמצא. /list מציג את היעדים."
        cfg["destinations"].remove(dest)
        return f"היעד {dest['name']} הוסר."

    if cmd == "/add_airline":
        if not args:
            return "שימוש: /add_airline שם [קישור]"
        url = ""
        if args[-1].startswith("http"):
            url = args[-1]
            args = args[:-1]
        name = " ".join(args)
        for a in cfg["airlines"]:
            if a["name"].lower() == name.lower():
                return f"{a['name']} כבר ברשימה."
        cfg["airlines"].append({"name": name, "match": [name.lower()], "url": url})
        return f"החברה {name} נוספה."

    if cmd == "/remove_airline":
        name = " ".join(args).lower()
        for a in cfg["airlines"]:
            if a["name"].lower() == name:
                cfg["airlines"].remove(a)
                return f"החברה {a['name']} הוסרה."
        return "החברה לא נמצאה. /list מציג את החברות."

    if cmd == "/threshold":
        try:
            value = float(args[0])
            if not 0 < value < 100:
                raise ValueError
        except (IndexError, ValueError):
            return "שימוש: /threshold מספר בין 1 ל-99"
        cfg["drop_threshold_pct"] = value
        return f"סף ההדגשה עודכן ל-{value:g}%."

    if cmd == "/anomaly":
        try:
            value = float(args[0])
            if not 0 < value < 100:
                raise ValueError
        except (IndexError, ValueError):
            return "שימוש: /anomaly מספר בין 1 ל-99"
        cfg["anomaly_drop_pct"] = value
        return f"סף המחיר החריג עודכן ל-{value:g}%."

    return "פקודה לא מוכרת.\n\n" + HELP_TEXT


def process_commands(cfg, state):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        return
    resp = tg_call("getUpdates", {"offset": state.get("last_update_id", 0) + 1, "timeout": 0})
    if not resp or not resp.get("ok"):
        return
    chat = str(os.environ.get("TELEGRAM_CHAT_ID", ""))
    for upd in resp.get("result", []):
        state["last_update_id"] = upd["update_id"]
        msg = upd.get("message") or {}
        sender = str((msg.get("chat") or {}).get("id", ""))
        text = msg.get("text", "")
        if not chat:
            print("Chat id seen (put it in the TELEGRAM_CHAT_ID secret):", sender)
            continue
        if sender != chat or not text.startswith("/"):
            continue
        reply = handle_command(cfg, text)
        if reply:
            tg_send(reply)


# ------------------------------------------------------------------ scan
def _dt(sd):
    y, m, d = sd.date
    t = tuple(sd.time) if sd.time else ()
    return datetime(y, m, d, t[0] if len(t) > 0 else 0, t[1] if len(t) > 1 else 0)


def airlines_for(dest, cfg):
    """Global airlines plus any per-destination extras (e.g. Wizz Air for Bratislava only)."""
    return list(cfg["airlines"]) + list(dest.get("extra_airlines", []))


def _dest_for(code, cfg):
    for d in cfg["destinations"]:
        if code in d["airports"]:
            return d
    return None


def _max_stops_for(code, cfg):
    for d in cfg["destinations"]:
        if code in d["airports"]:
            return d["max_stops"]
    return 1


def _fetch(cfg, origin, dest, dep, ret, airlines=None, max_stops=None, shopping=False):
    import fast_flights
    from fast_flights import FlightQuery, Passengers, create_query, get_flights

    extra = {}
    if airlines:
        extra["airlines"] = airlines
    if max_stops is not None:
        extra["max_stops"] = max_stops
    kwargs = dict(
        flights=[
            FlightQuery(date=dep.isoformat(), from_airport=origin, to_airport=dest, **extra),
            FlightQuery(date=ret.isoformat(), from_airport=dest, to_airport=origin),
        ],
        trip="round-trip",
        seat="economy",
        passengers=Passengers(adults=cfg.get("adults", 1), children=0),
        language="en-US",
        currency=cfg.get("currency", "ILS"),
    )
    so = None
    if shopping and hasattr(fast_flights, "ShoppingOptions"):
        so = fast_flights.ShoppingOptions(ranking_mode="cheapest", result_sort="price")
    if so is None:
        return list(get_flights(create_query(**kwargs)) or [])
    try:
        return list(get_flights(create_query(shopping=so, **kwargs)) or [])
    except TypeError:
        return list(get_flights(create_query(**kwargs), shopping=so) or [])


def search_google(origin, dest, dep, ret, cfg):
    """Discovery query, restricted to the configured airlines (Google applies the filter to the whole
    round trip). The unfiltered 'cheapest' list is NOT used for prices: its outbound airline can be paired
    with a different airline on the return. Every candidate is confirmed later by confirm_same_airline."""
    d = _dest_for(dest, cfg)
    iata = [a["iata"] for a in (airlines_for(d, cfg) if d else cfg["airlines"]) if a.get("iata")]
    return _fetch(cfg, origin, dest, dep, ret, airlines=iata or None, max_stops=_max_stops_for(dest, cfg), shopping=True)


def search_google_unfiltered(origin, dest, dep, ret, cfg):
    return _fetch(cfg, origin, dest, dep, ret, shopping=True)


def search_google_plain(origin, dest, dep, ret, cfg):
    return _fetch(cfg, origin, dest, dep, ret, shopping=False)


def _hhmm(sd):
    try:
        t = tuple(sd.time) if sd.time else ()
        return f"{t[0]:02d}:{(t[1] if len(t) > 1 else 0):02d}" if t else ""
    except Exception:  # noqa: BLE001
        return ""


def parse_offer(flight):
    segs = list(getattr(flight, "flights", []) or [])
    airlines = list(getattr(flight, "airlines", []) or [])
    price = getattr(flight, "price", None)
    if not segs or not isinstance(price, (int, float)) or price <= 0:
        return None
    layovers = []
    for a, b in zip(segs, segs[1:]):
        try:
            layovers.append((_dt(b.departure) - _dt(a.arrival)).total_seconds() / 3600)
        except Exception:  # noqa: BLE001
            layovers.append(None)
    route = []
    for s in segs:
        try:
            route.append(f"{s.from_airport.code}-{s.to_airport.code}")
        except Exception:  # noqa: BLE001
            route.append("?")
    return {"price": price, "airlines": airlines, "stops": len(segs) - 1, "layovers": layovers, "route": route,
            "dep_time": _hhmm(segs[0].departure)}


def airline_url(offer_airlines, cfg, dest=None):
    for a in (airlines_for(dest, cfg) if dest else cfg["airlines"]):
        for name in offer_airlines:
            if any(m in name.lower() for m in a["match"]):
                return a.get("url", "")
    return ""


def classify(offer, dest, cfg):
    """Return 'short', 'long' or None (rejected)."""
    if offer["stops"] > dest["max_stops"]:
        return None
    names = [n.lower() for n in offer["airlines"]]
    if cfg.get("strict_same_airline", True) and len(set(offer["airlines"])) > 1:
        return None  # itinerary mixes carriers: cannot be the same airline both ways
    if not any(m in n for a in airlines_for(dest, cfg) for m in a["match"] for n in names):
        return None
    known = [x for x in offer["layovers"] if x is not None]
    longest = max(known) if known else 0
    if longest > cfg["layover_max_hours"]:
        return None
    return "long" if longest > cfg["layover_ok_hours"] else "short"


def query_with_retry(search_fn, origin, code, dep, ret, cfg):
    """Return (flights, status) where status is 'ok', 'empty' or 'error'.
    'No flights found' is retried only once (it is usually real); other errors up to RETRIES."""
    last_status = "error"
    for attempt in range(RETRIES + 1):
        try:
            flights = search_fn(origin, code, dep, ret, cfg)
            return flights, ("ok" if flights else "empty")
        except Exception as exc:  # noqa: BLE001
            not_found = type(exc).__name__ == "FlightsNotFound"
            last_status = "empty" if not_found else "error"
            if not_found and attempt >= 1:
                break
            time.sleep(1.0 if attempt < RETRIES else 0)
    return [], last_status


def combos(cfg):
    w = cfg["window"]
    start = date.fromisoformat(w["depart_from"])
    end = date.fromisoformat(w["return_by"])
    step = max(1, int(cfg.get("departure_step_days", 1)))
    out = []
    d = start
    while d <= end:
        for stay in range(w["min_days"], w["max_days"] + 1):
            r = d + timedelta(days=stay)
            if r <= end:
                out.append((d, r, stay))
        d += timedelta(days=step)
    return out


def _why_rejected(offer, dest, cfg):
    if offer["stops"] > dest["max_stops"]:
        return "too_many_stops"
    if cfg.get("strict_same_airline", True) and len(set(offer["airlines"])) > 1:
        return "mixed_carrier"
    names = [n.lower() for n in offer["airlines"]]
    if not any(m in n for a in airlines_for(dest, cfg) for m in a["match"] for n in names):
        return "other_airline"
    return "long_layover"


_AUTO = object()


def run_scan(cfg, search_fn=search_google, pause=PAUSE_SECONDS, budget=SCAN_BUDGET_SECONDS, workers=WORKERS, confirm_fn=_AUTO):
    from concurrent.futures import ThreadPoolExecutor

    started = time.time()
    active = [d for d in cfg["destinations"] if d.get("active", True)]
    best = {d["name"]: {"short": None, "long": None} for d in active}
    stats = {"queries": 0, "errors": 0, "empty": 0, "stopped": "", "diag": {}}
    pool_recs = {d["name"]: [] for d in active}
    for d in active:
        stats["diag"][d["name"]] = {"offers": 0, "accepted": 0, "other_airline": 0,
                                    "too_many_stops": 0, "long_layover": 0, "mixed_carrier": 0, "samples": []}
    tasks = [(dep, ret, stay, dest, code)
             for dep, ret, stay in combos(cfg)
             for dest in active for code in dest["airports"]]
    state = {"consecutive": 0, "stop": ""}

    def work(task):
        dep, ret, stay, dest, code = task
        if state["stop"] or time.time() - started > budget:
            return task, None, "skipped"
        flights, status = query_with_retry(search_fn, cfg["origin"], code, dep, ret, cfg)
        time.sleep(pause)
        return task, flights, status

    def handle(task, flights, status, count=True):
        dep, ret, stay, dest, code = task
        if count:
            stats["queries"] += 1
            if status == "error":
                stats["errors"] += 1
                state["consecutive"] += 1
            elif status == "empty":
                stats["empty"] += 1
                state["consecutive"] = 0
            else:
                state["consecutive"] = 0
            if state["consecutive"] >= MAX_CONSECUTIVE_FAILS and not state["stop"]:
                state["stop"] = "blocked"
                stats["stopped"] = "blocked"
        diag = stats["diag"][dest["name"]]
        for f in flights or []:
            offer = parse_offer(f)
            if not offer:
                continue
            diag["offers"] += 1
            kind = classify(offer, dest, cfg)
            if not kind:
                diag[_why_rejected(offer, dest, cfg)] += 1
                if len(diag["samples"]) < 8:
                    diag["samples"].append(
                        f"{'+'.join(offer['airlines'])} {offer['stops']}stops {'/'.join(offer['route'])} {offer['price']}")
                continue
            diag["accepted"] += 1
            known = [x for x in offer["layovers"] if x is not None]
            rec = {
                "price": offer["price"],
                "airlines": offer["airlines"],
                "airport": code,
                "depart": dep.isoformat(),
                "return": ret.isoformat(),
                "days": stay,
                "stops": offer["stops"],
                "layover_h": round(max(known), 1) if known else 0,
                "url": airline_url(offer["airlines"], cfg, dest),
                "dep_time": offer.get("dep_time", ""),
                "route": "/".join(offer["route"]),
                "long": kind == "long",
            }
            pool_recs[dest["name"]].append(rec)
            cur = best[dest["name"]][kind]
            if cur is None or rec["price"] < cur["price"]:
                best[dest["name"]][kind] = rec

    failed = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for task, flights, status in pool.map(work, tasks):
            if status == "skipped":
                if not state["stop"]:
                    stats["stopped"] = "time"
                continue
            handle(task, flights, status)
            if status in ("empty", "error"):
                failed.append(task)

    # second pass: destinations that ended with no accepted offer at all are retried once
    # (Google sometimes answers 'no flights' for a whole route for a while)
    retry = [t for t in failed if stats["diag"][t[3]["name"]]["accepted"] == 0]
    if retry and not stats["stopped"]:
        stats["retried"] = len(retry)
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for task, flights, status in pool.map(work, retry):
                if status == "skipped":
                    stats["stopped"] = stats["stopped"] or "time"
                    continue
                handle(task, flights, status, count=False)
    stats["market"] = {name: market_summary(recs) for name, recs in pool_recs.items()}
    if confirm_fn is _AUTO:
        confirm_fn = confirm_same_airline if search_fn is search_google else None
    if confirm_fn is not None:
        verified = verify_candidates(pool_recs, active, cfg, confirm_fn, best, stats, started, budget, pause)
        for name, recs in verified.items():
            stats["market"][name]["top"] = market_summary(recs)["top"]
    return best, stats


def airline_code(name, dest, cfg):
    for a in airlines_for(dest, cfg):
        if any(m in name.lower() for m in a["match"]):
            return a.get("iata")
    return None


def confirm_same_airline(rec, dest, cfg, fetch=None, shopping=True):
    """Ask Google for exactly this trip restricted to ONE airline (whole round trip). Returns the real
    same-airline price of the same outbound flight, or None when it cannot be confirmed."""
    names = set(rec["airlines"])
    if len(names) != 1:
        return None
    code = airline_code(next(iter(names)), dest, cfg)
    if not code:
        return None
    dep, ret = date.fromisoformat(rec["depart"]), date.fromisoformat(rec["return"])
    if fetch is None:
        def fetch(origin, airport, d, r, c):
            return _fetch(c, origin, airport, d, r, airlines=[code], max_stops=dest["max_stops"], shopping=shopping)
    flights, _status = query_with_retry(fetch, cfg["origin"], rec["airport"], dep, ret, cfg)
    best = None
    for f in flights or []:
        offer = parse_offer(f)
        if not offer or set(offer["airlines"]) != names or not classify(offer, dest, cfg):
            continue
        if offer["stops"] != rec["stops"]:
            continue
        if rec.get("dep_time") and offer.get("dep_time") and offer["dep_time"] != rec["dep_time"]:
            continue
        if best is None or offer["price"] < best:
            best = offer["price"]
    return best


MAX_VERIFY = 25  # per destination and kind


def verify_candidates(pool_recs, active, cfg, confirm, best, stats, started, budget, pause):
    """Replace discovery prices by confirmed same-airline prices (cheapest first, stop once the next
    candidate cannot beat the best confirmed one: a confirmed price is never lower than discovery)."""
    stats["verify"] = {"queries": 0, "confirmed": 0, "rejected": 0}
    verified = {}
    for dest in active:
        name = dest["name"]
        verified[name] = []
        for kind in ("short", "long"):
            cands = sorted((r for r in pool_recs[name] if bool(r.get("long")) == (kind == "long")), key=lambda r: r["price"])
            best_p, seen, n = None, set(), 0
            best[name][kind] = None
            for r in cands:
                if best_p is not None and r["price"] >= best_p:
                    break
                key = (r["depart"], r["return"], tuple(r["airlines"]), r.get("dep_time"))
                if key in seen:
                    continue
                seen.add(key)
                if n >= MAX_VERIFY or time.time() - started > budget:
                    if time.time() - started > budget:
                        stats["stopped"] = stats["stopped"] or "time"
                    break
                n += 1
                stats["verify"]["queries"] += 1
                price = confirm(r, dest, cfg)
                time.sleep(pause)
                if price is None:
                    stats["verify"]["rejected"] += 1
                    continue
                stats["verify"]["confirmed"] += 1
                v = dict(r, price=price, orig_price=r["price"], same_airline=True)
                verified[name].append(v)
                if best_p is None or price < best_p:
                    best_p = price
                    best[name][kind] = v
    return verified


def market_summary(recs):
    """Median price of all accepted offers + the cheapest few distinct date pairs."""
    if not recs:
        return {"n": 0, "median": None, "top": []}
    prices = sorted(r["price"] for r in recs)
    median = prices[len(prices) // 2]
    seen, top = set(), []
    for r in sorted(recs, key=lambda x: x["price"]):
        key = (r["depart"], r["return"])
        if key in seen:
            continue
        seen.add(key)
        top.append(r)
        if len(top) == 5:
            break
    return {"n": len(recs), "median": median, "top": top}


# ------------------------------------------------------------ anomalies
def _compact(r):
    return {k: r.get(k) for k in ("price", "airlines", "depart", "return", "dep_time", "airport", "route", "days")}


def detect_anomaly(name, rec, history, market, cfg, today):
    """Return a list of Hebrew reason strings (empty = nothing unusual)."""
    reasons = []
    drop_pct = cfg.get("anomaly_drop_pct", 30)
    ratio = cfg.get("anomaly_median_ratio", 0.6)
    # The headline price is the cheapest of many date combinations, so it is naturally far below the
    # day's median and can jump around between days. The relative rules (drop vs yesterday, share of the
    # day's median) therefore only count when the price is also a new low versus the recent history.
    recent = [h[name]["price"] for day, h in sorted(history.items())[-int(cfg.get("anomaly_lookback_days", 14)) - 1:]
              if day < today and name in h and h[name].get("price")]
    new_low = True
    if len(recent) >= 3:
        new_low = rec["price"] < min(recent) * cfg.get("anomaly_new_low_ratio", 0.97)
    prev_day, prev = previous_entry(history, name, today)
    if new_low and prev and prev.get("price"):
        drop = (prev["price"] - rec["price"]) / prev["price"] * 100
        if drop >= drop_pct:
            reasons.append(f"ירידה של {drop:.0f}% לעומת {fmt_day(prev_day)} ({fmt_price(prev['price'])})")
    m = market.get(name) or {}
    if new_low and m.get("median") and m.get("n", 0) >= 20 and rec["price"] <= ratio * m["median"]:
        reasons.append(f"{rec['price'] / m['median'] * 100:.0f}% מהמחיר החציוני של הצעות היום ליעד ({fmt_price(m['median'])})")
    past = [h[name]["price"] for day, h in history.items() if day < today and name in h and h[name].get("price")]
    if len(past) >= 3:
        past.sort()
        hist_med = past[len(past) // 2]
        if rec["price"] <= 0.5 * hist_med:
            reasons.append(f"פחות ממחצית החציון ההיסטורי ({fmt_price(hist_med)})")
    return reasons


def seen_before(history, name, rec, today):
    """Was (about) the same offer already among yesterday's cheapest? Returns day string or None."""
    day, prev = previous_entry(history, name, today)
    if not prev:
        return None
    for t in [prev] + list(prev.get("top", [])):
        if (t.get("depart"), t.get("return")) == (rec["depart"], rec["return"]) and t.get("price") \
                and abs(t["price"] - rec["price"]) / t["price"] <= 0.05:
            return day
    return None


def verify_offer(rec, dest, cfg, fns, sleep=8):
    """Re-ask Google for exactly this trip with several query variants.
    Returns (hits, tries). A hit = an accepted offer of the same airline within 3% of the price."""
    hits = tries = 0
    dep, ret = date.fromisoformat(rec["depart"]), date.fromisoformat(rec["return"])
    for i, fn in enumerate(fns):
        if i:
            time.sleep(sleep)
        tries += 1
        try:
            flights = fn(cfg["origin"], rec["airport"], dep, ret, cfg)
        except Exception:  # noqa: BLE001
            continue
        for f in flights or []:
            offer = parse_offer(f)
            if not offer or not classify(offer, dest, cfg):
                continue
            if set(offer["airlines"]) == set(rec["airlines"]) and abs(offer["price"] - rec["price"]) / rec["price"] <= 0.03:
                hits += 1
                break
    return hits, tries


def _single_airline_fns(rec, dest, cfg):
    names = set(rec["airlines"])
    code = airline_code(next(iter(names)), dest, cfg) if dest and len(names) == 1 else None
    if not code:
        return []

    def make(shopping):
        return lambda o, ap, d, r, c: _fetch(c, o, ap, d, r, airlines=[code], max_stops=dest["max_stops"], shopping=shopping)

    return [make(True), make(False), make(True)]


def annotate_anomalies(entries, history, stats, cfg, today, fns=None, sleep=8):
    """Flag unusual headline prices, verify them immediately, and keep the baseline honest:
    an unreproducible price is shown as an observation, the stable next-best becomes the headline."""
    market = stats.get("market", {})
    dests = {d["name"]: d for d in cfg["destinations"]}
    out = {}
    for name, (rec, alt) in entries.items():
        reasons = detect_anomaly(name, rec, history, market, cfg, today)
        if not reasons:
            out[name] = (rec, alt)
            continue
        rec_fns = fns if fns is not None else _single_airline_fns(rec, dests.get(name), cfg)
        hits, tries = verify_offer(rec, dests[name], cfg, rec_fns, sleep) if name in dests else (0, 0)
        info = {"reasons": reasons, "hits": hits, "tries": tries, "seen": seen_before(history, name, rec, today),
                "observed": _compact(rec)}
        if hits > 0:
            out[name] = (dict(rec, anomaly=dict(info, verified=True)), alt)
            continue
        ratio = cfg.get("anomaly_median_ratio", 0.6)
        med = (market.get(name) or {}).get("median")
        stable = None
        for cand in (market.get(name) or {}).get("top", []):
            if (cand["depart"], cand["return"]) == (rec["depart"], rec["return"]):
                continue
            if med and cand["price"] < ratio * med:
                continue
            stable = cand
            break
        info["verified"] = False
        if stable:
            out[name] = (dict(stable, long=stable.get("long", False), anomaly=dict(info, observed_rec=_compact(rec))), alt)
        else:
            out[name] = (dict(rec, anomaly=info), alt)
    return out


# ---------------------------------------------------------------- report
def pick_entries(best, cfg):
    """Choose the headline offer per destination. Returns {name: (headline, long_alt or None)}."""
    entries = {}
    for name, kinds in best.items():
        short, long_ = kinds["short"], kinds["long"]
        if short is None and long_ is None:
            continue
        if short is None:
            entries[name] = (dict(long_, long=True), None)
            continue
        alt = None
        if long_ and long_["price"] <= short["price"] * (1 - cfg["cheap_exception_pct"] / 100):
            alt = long_
        entries[name] = (dict(short, long=False), alt)
    return entries


def fmt_price(p):
    return f"{int(round(p)):,} ₪"


def fmt_day(iso):
    d = date.fromisoformat(iso)
    return f"{d.day:02d}.{d.month:02d}"


def previous_entry(history, name, today):
    for day in sorted(history, reverse=True):
        if day < today and name in history[day]:
            return day, history[day][name]
    return None, None


def stops_text(rec):
    return "ישיר" if rec["stops"] == 0 else f"קונקשן אחד (המתנה {rec['layover_h']:g} ש')"


def google_link(rec, cfg):
    q = (f"Flights from {cfg['origin']} to {rec['airport']} on {rec['depart']} "
         f"through {rec['return']}")
    return "https://www.google.com/travel/flights?hl=he&curr=" + cfg.get("currency", "ILS") + "&q=" + urllib.parse.quote(q)


def offer_lines(rec, cfg):
    airlines = " + ".join(rec["airlines"])
    lines = [f"{airlines} · {stops_text(rec)}" + (" · ✅ הלוך וחזור באותה חברה" if rec.get("same_airline") else ""), f"{fmt_day(rec['depart'])} ← {fmt_day(rec['return'])} ({rec['days']} ימים) · {rec['airport']}"]
    return lines


def _trip_text(o):
    return (f"{' + '.join(o['airlines'])}, {fmt_day(o['depart'])}←{fmt_day(o['return'])}"
            + (f", המראה {fmt_day(o['depart'])} {o['dep_time']}" if o.get("dep_time") else "")
            + (f", {o['route']}" if o.get("route") else ""))


def anomaly_lines(rec, cfg):
    an = rec.get("anomaly")
    if not an:
        return []
    obs = an["observed"]
    out = []
    if an.get("verified"):
        out.append("🚨 מחיר חריג: " + "; ".join(an["reasons"]))
        out.append(f"אימות מיידי: ✅ נשחזר {an['hits']} מתוך {an['tries']}")
        if an.get("seen"):
            out.append(f"נראה גם ב-{fmt_day(an['seen'])}")
        out.append("פרטים לבדיקה: " + _trip_text(obs))
    else:
        out.append(f"🚨 נצפה מחיר חריג: {fmt_price(obs['price'])} ({_trip_text(obs)})")
        out.append("; ".join(an["reasons"]))
        out.append(f"❓ לא נשחזר באימות ({an['hits']} מתוך {an['tries']}), ייתכן שגיאה או מבצע שנעלם. המחיר למעלה הוא היציב הבא.")
        if an.get("seen"):
            out.append(f"נראה גם ב-{fmt_day(an['seen'])}")
        out.append("🔎 בדיקה: " + google_link(obs, cfg))
    return ["   " + x for x in out]


def build_report(cfg, today, entries, history, stats):
    d = date.fromisoformat(today)
    lines = [f"✈️ מעקב טיסות · {d.day:02d}.{d.month:02d}.{d.year}", "מחיר לנוסע אחד, הלוך חזור, ללא מזוודה", ""]
    if not entries:
        lines.append("לא נמצאו היום תוצאות מתאימות.")
    for name, (rec, alt) in entries.items():
        lines.append(f"📍 {name} · {fmt_price(rec['price'])}" + (" ⚠️ המתנה ארוכה" if rec.get("long") else ""))
        lines.extend("   " + x for x in offer_lines(rec, cfg))
        prev_day, prev = previous_entry(history, name, today)
        if stats.get("stopped"):
            lines.append("   (אין השוואה: הסריקה חלקית)")
        elif prev:
            diff = rec["price"] - prev["price"]
            when = "אתמול" if prev_day == (d - timedelta(days=1)).isoformat() else fmt_day(prev_day)
            if abs(diff) < 0.5:
                lines.append(f"   ללא שינוי מ{when}")
            else:
                pct = abs(diff) / prev["price"] * 100
                arrow = "▼" if diff < 0 else "▲"
                lines.append(f"   {arrow} {fmt_price(abs(diff))} ({pct:.1f}%) לעומת {when} ({fmt_price(prev['price'])})")
                if diff < 0 and pct >= cfg["drop_threshold_pct"]:
                    lines.append(f"   🔥 ירידה של {pct:.1f}%")
            earlier = [h[name]["price"] for day, h in history.items() if day < today and name in h]
            if earlier and rec["price"] < min(earlier):
                lines.append("   🏆 המחיר הנמוך ביותר מאז תחילת המעקב")
        else:
            lines.append("   יום ראשון במעקב")
        lines.extend(anomaly_lines(rec, cfg))
        if rec.get("url"):
            lines.append(f"   🔗 אתר החברה: {rec['url']}")
        lines.append(f"   🔎 המוכרים בגוגל טיסות: {google_link(rec, cfg)}")
        if alt:
            lines.append(f"   💡 זול יותר עם המתנה ארוכה: {fmt_price(alt['price'])} ({' + '.join(alt['airlines'])}, "
                         f"{fmt_day(alt['depart'])}←{fmt_day(alt['return'])}, המתנה {alt['layover_h']:g} ש')")
        lines.append("")
    lines.append("מקור: Google Flights. המחיר הוא הזול ביותר בגוגל, לעתים מאתר סחר ולא מהחברה עצמה. בדוק מחיר סופי באתר החברה.")
    q = stats.get("queries", 0)
    if q and (stats["errors"] / q) > 0.4:
        lines.append(f"⚠️ {stats['errors']} מתוך {q} חיפושים נכשלו, ייתכן שהתוצאות חלקיות.")
    if stats.get("stopped") == "time":
        lines.append("⚠️ הסריקה נעצרה בגלל מגבלת זמן, התוצאות חלקיות.")
    if stats.get("stopped") == "blocked":
        lines.append("⚠️ הסריקה נעצרה: רצף שגיאות ארוך, ייתכן שגוגל חסם זמנית.")
    return "\n".join(lines).strip()


# ------------------------------------------------------------------ main
def deliver_report(message, today):
    """Scheduled scans finish mid-afternoon: park the report; the separate 'send' workflow
    delivers it at 20:00 Israel time. Manual runs, or scans that end after 20:00, send at once."""
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule" and datetime.now(IL).hour < SEND_HOUR:
        save_json(PENDING_PATH, {"date": today, "message": message, "sent": False})
        print("Report saved; the send workflow delivers it at 20:00 Israel time.", flush=True)
        return
    tg_send(message)


def send_pending():
    today = datetime.now(IL).date().isoformat()
    pending = load_json(PENDING_PATH, None)
    if not pending or pending.get("sent") or pending.get("date") != today:
        print("Nothing to send now.", flush=True)
        return
    if datetime.now(IL).hour < SEND_HOUR:
        print("Too early, waiting for the next trigger.", flush=True)
        return
    tg_send(pending["message"])
    pending["sent"] = True
    save_json(PENDING_PATH, pending)


def main():
    cfg = load_json(CONFIG_PATH, None)
    if cfg is None:
        raise SystemExit("config.json is missing")
    history = load_json(HISTORY_PATH, {})
    state = load_json(STATE_PATH, {"last_update_id": 0})

    process_commands(cfg, state)
    save_json(CONFIG_PATH, cfg)
    save_json(STATE_PATH, state)

    best, stats = run_scan(cfg)
    market = stats.get("market", {})
    printable = {k: v for k, v in stats.items() if k != "market"}
    print("SCAN STATS:", json.dumps(printable, ensure_ascii=False))
    today = datetime.now(IL).date().isoformat()
    entries = pick_entries(best, cfg)
    entries = annotate_anomalies(entries, history, stats, cfg, today)
    anomalies = {n: r["anomaly"] for n, (r, _a) in entries.items() if r.get("anomaly")}
    print("ANOMALIES:", json.dumps(anomalies, ensure_ascii=False))
    message = build_report(cfg, today, entries, history, stats)

    if not stats.get("stopped"):  # a partial scan must not become tomorrow's baseline
        day = {}
        for name, (rec, _alt) in entries.items():
            keep = {k: v for k, v in rec.items() if k != "anomaly"}
            keep["top"] = [_compact(t) for t in (market.get(name) or {}).get("top", [])[:3]]
            if rec.get("anomaly") and not rec["anomaly"].get("verified"):
                keep["anomaly_seen"] = rec["anomaly"]["observed"]
            day[name] = keep
        history[today] = day
        save_json(HISTORY_PATH, history)

    # a verified anomaly is time-sensitive: tell right away (scheduled runs only; manual runs send at once anyway)
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule":
        for name, (rec, _alt) in entries.items():
            an = rec.get("anomaly")
            if an and an.get("verified"):
                tg_send(f"🚨 מחיר חריג מאומת · {name} · {fmt_price(rec['price'])}\n" + "\n".join(anomaly_lines(rec, cfg)) +
                        f"\n🔎 {google_link(rec, cfg)}")

    deliver_report(message, today)


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "send":
        send_pending()
    else:
        main()
