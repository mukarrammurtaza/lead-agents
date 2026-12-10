"""Real-data check of the research agent: real marketplace posts, the consulting profile, labels you confirmed.

    PROFILE=consulting python -m eval.run_real            # all posts
    PROFILE=consulting python -m eval.run_real --show     # also print each disagreement

Reads private/real_posts.json and private/real_labels.json (both git-ignored) and writes
private/real_results.json. Only research runs: a post has no email address to reply to, so the
email and calendar steps get their own real test (your own inbox and calendar).
Refuses to report accuracy until every label is confirmed, so nobody grades against their own guesses.
"""
import argparse
import json
import os
import statistics
import time
from collections import Counter
from pathlib import Path

os.environ.setdefault("PROFILE", "consulting")

from app import profiles  # noqa: E402
from app.agents import research  # noqa: E402
from app.llm import get_llm  # noqa: E402
from app.tools import Tools  # noqa: E402
from app.trace import Tracer  # noqa: E402

PRIVATE = Path("private")


def to_lead(post: dict) -> dict:
    return {"id": post["id"], "name": "Client", "email": "", "company": post.get("company", ""), "title": "",
            "message": post["message"], "source": {"client": post["client"], "budget": post["budget"]}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--only", nargs="*")
    args = ap.parse_args()
    if profiles.current() is not profiles.PROFILES["consulting"]:
        raise SystemExit("Run with PROFILE=consulting")

    posts = json.loads((PRIVATE / "real_posts.json").read_text())
    labels = json.loads((PRIVATE / "real_labels.json").read_text())
    if args.only:
        posts = [p for p in posts if p["id"] in args.only]
    llm, rows = get_llm(), []
    for p in posts:
        t0, tools = time.time(), Tools(Tracer(None))  # run_id None: nothing written to the database
        res = research.run(to_lead(p), llm, tools)
        want = labels[p["id"]]
        got_band = res.get("band") if res["outcome"] == "scored" else None
        rows.append({"id": p["id"], "title": p["title"], "want": [want["outcome"], want["band"]],
                     "got": [res["outcome"], got_band], "score": res.get("score"), "reason": res.get("reason"),
                     "read": res.get("read"), "breakdown": res.get("breakdown"), "seconds": round(time.time() - t0, 1),
                     "tokens": tools.tracer.tokens_in + tools.tracer.tokens_out})
        r = rows[-1]
        print(f"{'ok ' if r['want'] == r['got'] else 'XX '} {p['title'][:60]:60} want {want['outcome']}/{want['band']}"
              f"  got {res['outcome']}/{got_band} {res.get('score') or ''}", flush=True)
    (PRIVATE / "real_results.json").write_text(json.dumps(rows, indent=1))

    unconfirmed = [k for k in (r["id"] for r in rows) if not labels[k].get("confirmed")]
    if unconfirmed:
        print(f"\n{len(unconfirmed)} labels not confirmed yet: no accuracy reported. "
              "Set \"confirmed\": true in private/real_labels.json once you agree with each one.")
        return
    who = sorted({labels[r["id"]].get("labeled_by", "unknown") for r in rows})
    print(f"\nLabels confirmed by: {', '.join(who)}")
    n = len(rows)
    outcome_ok = sum(r["want"][0] == r["got"][0] for r in rows)
    scored = [r for r in rows if r["want"][0] == "scored" and r["got"][0] == "scored"]
    band_ok = sum(r["want"][1] == r["got"][1] for r in scored)
    hot_want = [r for r in rows if r["want"][1] == "hot"]
    print(f"\n| Real posts ({profiles.current().__name__.split('.')[-1]} profile) | Result |\n|---|---|")
    print(f"| Right outcome (score vs disqualify) | {outcome_ok}/{n} |")
    print(f"| Band correct, where both scored | {band_ok}/{len(scored)} |")
    print(f"| Hot leads found | {sum(r['got'][1] == 'hot' for r in hot_want)}/{len(hot_want)} |")
    print(f"| Non-hot marked hot (false alarms) | {sum(r['got'][1] == 'hot' and r['want'][1] != 'hot' for r in rows)} |")
    print(f"| Median seconds / tokens per post | {statistics.median(r['seconds'] for r in rows)} / "
          f"{statistics.median(r['tokens'] for r in rows)} |")
    print("Confusion (want -> got):", dict(Counter(f"{r['want'][1] or r['want'][0]}->{r['got'][1] or r['got'][0]}"
                                                    for r in rows if r["want"] != r["got"])))
    if args.show:
        for r in rows:
            if r["want"] != r["got"]:
                print(f"\n{r['title']}\n  want {r['want']} got {r['got']} {r['score']}\n  read {r['read']}"
                      f"\n  breakdown {r['breakdown']}")


if __name__ == "__main__":
    main()
