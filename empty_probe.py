import inspect, os, traceback
import fast_flights as ff
out = []
def P(*a):
    s = " ".join(str(x) for x in a); print(s); out.append(s)

q = ff.create_query(
    flights=[ff.FlightQuery(date="2027-07-06", from_airport="TLV", to_airport="PRG"),
             ff.FlightQuery(date="2027-07-14", from_airport="PRG", to_airport="TLV")],
    trip="round-trip", seat="economy", passengers=ff.Passengers(adults=1, children=0),
    language="en-US", currency="ILS")

def show(res):
    P("type:", type(res).__name__, "len:", len(res))
    for a in dir(res):
        if a.startswith("__"): continue
        try: v = getattr(res, a)
        except Exception: continue
        if callable(v): continue
        P("  ", a, "=", repr(v)[:300])

P("## A: shopping path (same as the daily agent)")
try:
    show(ff.get_flights(q, shopping=ff.ShoppingOptions(ranking_mode="cheapest", result_sort="price")))
except Exception:
    P(traceback.format_exc()[-800:])

P("\n## B: integrations module")
try:
    P([n for n in dir(ff.integrations) if not n.startswith("_")])
except Exception:
    P(traceback.format_exc()[-400:])

P("\n## C: Playwright integration")
try:
    cands = [n for n in dir(ff.integrations) if "laywright" in n]
    P("candidates:", cands)
    for n in cands:
        cls = getattr(ff.integrations, n)
        try: P(n, inspect.signature(cls))
        except Exception: pass
        try:
            integ = cls()
            show(ff.get_flights(q, integration=integ))
        except Exception:
            P(n, "failed:", traceback.format_exc()[-800:])
except Exception:
    P(traceback.format_exc()[-600:])

sf = os.environ.get("GITHUB_STEP_SUMMARY")
if sf:
    open(sf, "a", encoding="utf-8").write("```\n" + "\n".join(out) + "\n```\n")
