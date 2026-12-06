"""Recompute the evaluation summary from the judge records in this folder.

Usage: python eval/summarize.py            # prints tables, writes eval/summary.json

Readability (pairwise): for each sample the judge scores three dimensions, R/O/G, from HumanTalk's
point of view (positive = HumanTalk reads better). A sample's total is R + O + G; it is a win
when the total is > 0, a tie when 0, a loss when < 0. We report the mean total with a bootstrap
95% CI and a two-sided sign test on wins vs losses.

Fidelity (single): 0-4 score of how reliably HumanTalk's rewrite keeps the meaning of the draft.
"""
import json
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
DIMS = ["R", "O", "G"]
SCENES = ["academic_paper", "technical_doc", "textbook", "product_blog", "academic_blog"]
OPPONENTS = ["gemma_T", "opus_T", "opus_N", "sol_T", "sol_N", "deepseek_T", "deepseek_N"]


def load(name):
    return [json.loads(l) for l in open(HERE / name, encoding="utf-8")]


def sign_test(wins, losses):
    n, k = wins + losses, min(wins, losses)
    if n == 0:
        return 1.0
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n * 2
    return min(1.0, p)


def bootstrap_ci(xs, n=10000, seed=0):
    rng = random.Random(seed)
    means = sorted(statistics.mean(rng.choices(xs, k=len(xs))) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n) - 1]


def readability(records):
    rows = []
    for r in records:
        s = r["scores"]
        rows.append({"scene_name": r["scene_name"], **{d: s[d] for d in DIMS}, "total": sum(s[d] for d in DIMS)})

    def block(rs):
        tot = [x["total"] for x in rs]
        w, t, l = sum(x > 0 for x in tot), sum(x == 0 for x in tot), sum(x < 0 for x in tot)
        out = {"n": len(rs), "mean_total": statistics.mean(tot), "wins": w, "ties": t, "losses": l,
               **{f"mean_{d}": statistics.mean(x[d] for x in rs) for d in DIMS}}
        return out

    res = {"all": block(rows)}
    lo, hi = bootstrap_ci([x["total"] for x in rows])
    res["all"].update(ci95=[lo, hi], sign_test_p=sign_test(res["all"]["wins"], res["all"]["losses"]))
    for sc in SCENES:
        sub = [x for x in rows if x["scene_name"] == sc]
        if sub:
            res[sc] = block(sub)
    return res


def fidelity(records):
    def block(rs):
        sc = [r["score"] for r in rs]
        return {"n": len(rs), "mean_score": statistics.mean(sc), "share_ge3": sum(s >= 3 for s in sc) / len(sc)}

    res = {"all": block(records)}
    for sc in SCENES:
        sub = [r for r in records if r["scene_name"] == sc]
        if sub:
            res[sc] = block(sub)
    return res


def main():
    summary = {f"readability_vs_{o}": readability(load(f"judgments/readability_humantalk_vs_{o}.jsonl")) for o in OPPONENTS}
    summary["fidelity_humantalk"] = fidelity(load("judgments/fidelity_humantalk.jsonl"))
    (HERE / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    for key in [f"readability_vs_{o}" for o in OPPONENTS]:
        print(f"\n{key}  (HumanTalk - opponent: R / O / G / total; wins/ties/losses)")
        for g, b in summary[key].items():
            extra = f"  95% CI [{b['ci95'][0]:+.2f}, {b['ci95'][1]:+.2f}]  p={b['sign_test_p']:.3g}" if "ci95" in b else ""
            print(f"  {g:15s} n={b['n']:3d}  " + " ".join(f"{d} {b['mean_' + d]:+.2f}" for d in DIMS)
                  + f"  total {b['mean_total']:+.2f}  {b['wins']}/{b['ties']}/{b['losses']}{extra}")
    print("\nfidelity_humantalk  (meaning fidelity 0-4; share scoring >=3)")
    for g, b in summary["fidelity_humantalk"].items():
        print(f"  {g:15s} n={b['n']:3d}  mean {b['mean_score']:.2f}  >=3 {b['share_ge3']:.0%}")


if __name__ == "__main__":
    main()
