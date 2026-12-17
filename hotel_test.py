# בדיקת היתכנות: מחירי מלונות דרך Xotelo (מבוסס TripAdvisor), עם דגש על Booking.com
import json, os, sys, time, urllib.parse, urllib.request

BASE = "https://data.xotelo.com/api"
ADULTS_LIST = [2, 3]
ROOMS = int(os.environ.get("ROOMS", "1"))
CURRENCY = "ILS"
TESTS = [
    {"label": "Tokyo Dome Hotel", "queries": ["Tokyo Dome Hotel"], "chk_in": "2027-08-17", "chk_out": "2027-08-20"},
    {"label": "Shizutetsu Kyoto", "queries": ["Shizutetsu Hotel Prezio Kyoto", "Shizutetsu Kyoto"], "chk_in": "2027-08-21", "chk_out": "2027-08-25"},
]

def get(path, **params):
    url = f"{BASE}/{path}?" + urllib.parse.urlencode(params)
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 hotel-feasibility-test"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode())
        except Exception as e:
            print(f"  ! {path} attempt {attempt+1}: {type(e).__name__}: {e}")
            time.sleep(3)
    return None

def main():
    summary = []
    for t in TESTS:
        print("=" * 60)
        print(t["label"], t["chk_in"], "->", t["chk_out"])
        seen = {}
        for q in t["queries"]:
            res = get("search", query=q)
            if not res or not res.get("result"):
                print(f"  search '{q}': no result ({(res or {}).get('error')})")
                continue
            lst = res["result"].get("list", [])
            print(f"  search '{q}': {len(lst)} matches")
            for h in lst[:8]:
                print("    -", h.get("name"), "|", h.get("hotel_key") or h.get("key"), "|", h.get("short_place_name") or h.get("location_long"), "|", h.get("accommodation_type", ""))
                key = h.get("hotel_key") or h.get("key")
                if key and key not in seen:
                    seen[key] = h.get("name")
        for key, name in list(seen.items())[:3]:
          for adults in ADULTS_LIST:
            r = get("rates", hotel_key=key, chk_in=t["chk_in"], chk_out=t["chk_out"],
                    currency=CURRENCY, adults=adults, rooms=ROOMS)
            print(f"  RATES {name} [{key}] מבוגרים={adults}")
            if not r or r.get("error"):
                print("    error:", (r or {}).get("error"))
                summary.append(f"{name} ({adults} מבוגרים): אין תשובה")
                continue
            rates = r["result"].get("rates", [])
            for x in rates:
                print("    RAW:", json.dumps(x, ensure_ascii=False))
            booking = [x for x in rates if "booking" in (x.get("name") or "").lower()]
            nights = round((time.mktime(time.strptime(t["chk_out"], "%Y-%m-%d")) - time.mktime(time.strptime(t["chk_in"], "%Y-%m-%d"))) / 86400)
            if booking:
                b = booking[0]
                summary.append(f"{name} | {adults} מבוגרים | Booking.com {b['rate']} ללילה (+מס {b.get('tax')}) | {nights} לילות ~{round(b['rate']*nights)}")
            else:
                summary.append(f"{name} | {adults} מבוגרים | אין מחיר Booking.com ({len(rates)} אתרים אחרים)")
            time.sleep(1)
    print("=" * 60)
    print("SUMMARY")
    for s in summary:
        print(" ", s)
    gh = os.environ.get("GITHUB_STEP_SUMMARY")
    if gh:
        with open(gh, "a", encoding="utf-8") as f:
            f.write("### Hotel test\n" + "\n".join("- " + s for s in summary) + "\n")

main()
