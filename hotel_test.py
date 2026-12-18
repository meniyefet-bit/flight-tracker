# בדיקת רגישות מחיר: לילה בודד, אורך שהייה ותזוזת תאריכים (Xotelo, Booking.com בלבד)
import json, os, time, datetime as dt, urllib.parse, urllib.request

BASE = "https://data.xotelo.com/api"
CURRENCY = "USD"
HOTELS = [
    ("Tokyo Dome", "g1066442-d307395"),
    ("Kyoto Shijo", "g298564-d17675515"),
    ("Kyoto Karasumaoike", "g298564-d16736952"),
]
ADULTS_LIST = [2, 3]
FIRST = dt.date(2027, 8, 17)
LAST_NIGHT = dt.date(2027, 8, 24)

def get(**params):
    url = f"{BASE}/rates?" + urllib.parse.urlencode(params)
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 hotel-sensitivity-test"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode())
        except Exception as e:
            print(f"  ! attempt {attempt+1}: {type(e).__name__}: {e}")
            time.sleep(3)
    return None

cache = {}
def booking_rate(key, adults, d_in, nights):
    ck = (key, adults, d_in, nights)
    if ck in cache:
        return cache[ck]
    d_out = d_in + dt.timedelta(days=nights)
    r = get(hotel_key=key, chk_in=d_in.isoformat(), chk_out=d_out.isoformat(),
            currency=CURRENCY, adults=adults, rooms=1)
    val = None
    if r and not r.get("error") and r.get("result"):
        for x in r["result"].get("rates", []):
            if "booking" in (x.get("name") or "").lower():
                val = x.get("rate")
    cache[ck] = val
    time.sleep(0.7)
    return val

def fmt(v):
    return f"{v:>5}" if v is not None else "   --"

def main():
    lines = []
    for name, key in HOTELS:
        for adults in ADULTS_LIST:
            print("=" * 60)
            print(name, f"{adults} מבוגרים")
            print("  מחיר לילה בודד (Booking, USD):")
            d = FIRST
            row = []
            while d <= LAST_NIGHT:
                v = booking_rate(key, adults, d, 1)
                row.append((d, v))
                print(f"    {d} ({d.strftime('%a')}): {fmt(v)}")
                d += dt.timedelta(days=1)
            lines.append(f"{name} {adults}p לילות: " + " ".join(f"{x.strftime('%d.%m')}{x.strftime('%a')[:2]}={v}" for x, v in row))
            for start in (dt.date(2027, 8, 17), dt.date(2027, 8, 21)):
                for shift in (-1, 0, 1):
                    s = start + dt.timedelta(days=shift)
                    out = []
                    for n in (2, 3, 4):
                        v = booking_rate(key, adults, s, n)
                        out.append(fmt(v))
                    print(f"  כניסה {s} ({s.strftime('%a')}): 2 לילות={out[0]} 3 לילות={out[1]} 4 לילות={out[2]} (מחיר ללילה)")
                    lines.append(f"{name} {adults}p כניסה {s.strftime('%d.%m')}: 2ל={out[0].strip()} 3ל={out[1].strip()} 4ל={out[2].strip()}")
    print("=" * 60)
    print("SUMMARY")
    for l in lines:
        print(" ", l)
    gh = os.environ.get("GITHUB_STEP_SUMMARY")
    if gh:
        with open(gh, "a", encoding="utf-8") as f:
            f.write("### Hotel sensitivity\n" + "\n".join("- " + l for l in lines) + "\n")

main()
