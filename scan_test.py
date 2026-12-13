"""Probe: does an airline filter on the RETURN leg change the round-trip price?
For each trip we compare: A none | B return=LY | C outbound=LY,return=W6 (Wizz) | D both=LY | E outbound none,return=W6."""
import importlib.metadata, os, time
from datetime import date
from fast_flights import FlightQuery, Passengers, create_query, get_flights

TRIPS = [("ATH", date(2027, 7, 6), date(2027, 7, 20)), ("ATH", date(2027, 7, 1), date(2027, 7, 13)),
         ("PRG", date(2027, 7, 4), date(2027, 7, 14)), ("PRG", date(2027, 7, 13), date(2027, 7, 24)),
         ("VIE", date(2027, 7, 10), date(2027, 7, 20))]
OUT_CODE = {"ATH": "LY", "PRG": "LY", "VIE": "OS"}
PAX = Passengers(adults=1, children=0)

def hhmm(sd):
    try:
        t = tuple(sd.time); return f"{t[0]:02d}:{t[1] if len(t) > 1 else 0:02d}"
    except Exception:
        return "?"

def run(code, dep, ret, out_air, ret_air):
    o = {"airlines": out_air} if out_air else {}
    r = {"airlines": ret_air} if ret_air else {}
    last = "error"
    for _ in range(3):
        try:
            q = create_query(flights=[FlightQuery(date=dep.isoformat(), from_airport="TLV", to_airport=code, **o),
                                      FlightQuery(date=ret.isoformat(), from_airport=code, to_airport="TLV", **r)],
                             trip="round-trip", seat="economy", passengers=PAX, language="en-US", currency="ILS")
            res = list(get_flights(q) or [])
            items = []
            for f in res:
                segs = list(getattr(f, "flights", []) or [])
                if segs and getattr(f, "price", None):
                    items.append(f"{'+'.join(f.airlines)} {hhmm(segs[0].departure)} {len(segs)-1}st {f.price}")
            return "; ".join(items[:6]) or "no results"
        except Exception as exc:
            last = type(exc).__name__; time.sleep(1.5)
    return last

lines = []
try:
    lines.append("fast-flights " + importlib.metadata.version("fast-flights"))
except Exception:
    pass
for code, dep, ret in TRIPS:
    main = OUT_CODE[code]
    lines.append(f"\n== {code} {dep} -> {ret}")
    for name, oa, ra in (("A none", None, None), (f"B return={main}", None, [main]), (f"C out={main} return=W6", [main], ["W6"]),
                         (f"D both={main}", [main], [main]), ("E return=W6", None, ["W6"])):
        lines.append(f"{name}: {run(code, dep, ret, oa, ra)}")
        time.sleep(1)
text = "\n".join(lines)
print(text)
sf = os.environ.get("GITHUB_STEP_SUMMARY")
if sf:
    open(sf, "a", encoding="utf-8").write(f"## Return probe ({os.environ.get('PROBE_LABEL','run')})\n\n```\n{text}\n```\n")
