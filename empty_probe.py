"""Why does Google Flights return nothing? Prints library versions, the exception traceback,
and (if the library exposes it) what the raw Google page looks like."""
import importlib.metadata as md, os, re, traceback
from datetime import date
import fast_flights as ff

out = []
def P(*a):
    s = " ".join(str(x) for x in a); print(s); out.append(s)

for pkg in ("fast-flights", "faster-flights", "primp", "selectolax"):
    try: P(pkg, md.version(pkg))
    except Exception: pass
P("exports:", [n for n in dir(ff) if not n.startswith("_")])

q = ff.create_query(
    flights=[ff.FlightQuery(date="2027-07-06", from_airport="TLV", to_airport="PRG"),
             ff.FlightQuery(date="2027-07-14", from_airport="PRG", to_airport="TLV")],
    trip="round-trip", seat="economy", passengers=ff.Passengers(adults=1, children=0),
    language="en-US", currency="ILS")

P("\n--- get_flights ---")
try:
    res = list(ff.get_flights(q) or [])
    P("results:", len(res))
except Exception:
    P(traceback.format_exc()[-1500:])

P("\n--- raw page ---")
fetch = getattr(ff, "fetch_flights_html", None)
if fetch is None:
    try:
        import fast_flights.core as core
        fetch = getattr(core, "fetch_flights_html", None)
    except Exception:
        pass
P("fetch fn:", fetch)
if fetch:
    try:
        html = fetch(q)
        P("type/len:", type(html).__name__, len(html))
        t = re.search(r"<title>(.*?)</title>", html, re.S)
        P("title:", t.group(1).strip() if t else None)
        low = html.lower()
        for m in ("consent", "unusual traffic", "captcha", "before you continue", "/sorry/", "enablejs", "noscript", "flights"):
            P(f"  contains '{m}':", m in low)
        P("first 400 chars:", re.sub(r"\s+", " ", html[:400]))
    except Exception:
        P(traceback.format_exc()[-1500:])
try:
    P("url:", q.url())
except Exception as e:
    P("no url():", type(e).__name__)

sf = os.environ.get("GITHUB_STEP_SUMMARY")
if sf:
    open(sf, "a", encoding="utf-8").write("```\n" + "\n".join(out) + "\n```\n")
