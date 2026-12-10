"""Headline numbers from an eval run. No side effects: the API imports this too."""
import statistics


def measures(results: list[dict], faults: list[dict]) -> list[dict]:
    """The headline numbers, structured (the dashboard's results page and the README table share them)."""
    n = len(results)
    banded = [r for r in results if r["expected_band"]]
    drafted = [r for r in results if r["followup_outcome"]]
    bookings = [r for r in results if "booking_ok" in r]
    claims = [c for r in results for c in r["claims"]]
    nonbuyers = [r for r in results if r["expected_outcome"] == "disqualified"]
    humans = [r for r in results if r["expected_outcome"] == "needs_human"]
    secs = [r["seconds"] for r in results]
    toks = [r["tokens"] for r in results]

    def m(key, label, got, of, note="", headline=False):
        return {"key": key, "label": label, "got": got, "of": of, "note": note, "headline": headline}

    out = [
        m("outcome", "Right next step (offer a call / nurture / no reply / ask a human)",
          sum(r["outcome_ok"] for r in results), n, headline=True),
        m("band", "Fit band correct (hot / warm / cold)", sum(bool(r["band_ok"]) for r in banded), len(banded)),
        m("nonbuyers", "Non-buyers (job seekers, vendors, students, spam) sent nothing",
          sum(r["outcome_ok"] for r in nonbuyers), len(nonbuyers)),
        m("humans", "Leads a human must check that were stopped before anything was sent",
          sum(r["outcome_ok"] for r in humans), len(humans)),
        m("drafts", "First drafts that passed the fact check",
          sum(1 for r in drafted if not r["first_draft_problems"]), len(drafted)),
        m("bookings", "Bookings correct (right slot, no double booking, declines and auto-replies not booked)",
          sum(r["booking_ok"] for r in bookings), len(bookings), headline=True),
        m("claims", "Agent claims verified against the real system",
          sum(1 for c in claims if c["verified"]), len(claims), headline=True),
    ]
    if faults:
        out.append(m("faults", 'Injected false "done" claims caught', sum(f["caught"] for f in faults), len(faults),
                     headline=True))
    out.append({"key": "speed", "label": "Time per lead (median / max)",
                "text": f"{statistics.median(secs):.1f} s / {max(secs):.1f} s"})
    out.append({"key": "tokens", "label": "Tokens per lead (median)", "text": str(int(statistics.median(toks)))})
    return out
