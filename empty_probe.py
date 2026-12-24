import inspect, os, re, traceback
import fast_flights as ff
out = []
def P(*a):
    s = " ".join(str(x) for x in a); print(s); out.append(s)

q = ff.create_query(
    flights=[ff.FlightQuery(date="2027-07-06", from_airport="TLV", to_airport="PRG"),
             ff.FlightQuery(date="2027-07-14", from_airport="PRG", to_airport="TLV")],
    trip="round-trip", seat="economy", passengers=ff.Passengers(adults=1, children=0),
    language="en-US", currency="ILS")

html = ff.fetch_flights_html(q)
P("len", len(html))
for m in ["AF_initDataCallback", "ds:1", "ds:0", "₪", "PRG", "Prague", "data-price", "TLV"]:
    P(" count", m, html.count(m))

for name in ("get_flights", "fetch_flights_html", "PlaywrightBrowserProvider", "BrowserProvider",
             "capture_browser_artifacts", "SearchSession", "ResponseDiagnostics"):
    obj = getattr(ff, name, None)
    P("\n##", name)
    try: P(inspect.signature(obj))
    except Exception as e: P("sig?", type(e).__name__)
    P((inspect.getdoc(obj) or "")[:500])

try:
    P("\n## source PlaywrightBrowserProvider\n" + inspect.getsource(ff.PlaywrightBrowserProvider)[:2500])
except Exception:
    P(traceback.format_exc()[-600:])
try:
    P("\n## source get_flights\n" + inspect.getsource(ff.get_flights)[:1800])
except Exception:
    P(traceback.format_exc()[-600:])

sf = os.environ.get("GITHUB_STEP_SUMMARY")
if sf:
    open(sf, "a", encoding="utf-8").write("```\n" + "\n".join(out) + "\n```\n")
