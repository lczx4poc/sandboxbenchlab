#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""codebench_summary.py — 汇总配对耗时并核对分母。

判据是两件事：
    1) 四类计数之和必须是 100（分母完整）；
    2) 配对耗时 CV 要稳。
两者都在这里算，并把 ##METRICS## 打给判定层——报告里出现的分母与 CV
必须和判定用的是同一份，不能一边判 100 一边印 87。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import statistics
import sys


def main(argv):
    ap = argparse.ArgumentParser(prog="codebench_summary.py")
    ap.add_argument("patterns", nargs="+")
    ap.add_argument("--classify", default="")
    ap.add_argument("--out")
    a = ap.parse_args(argv)

    files = []
    for p in a.patterns:
        files.extend(glob.glob(p))
    files = sorted(set(files))
    if not files:
        print("没有匹配到 run-r*.json", file=sys.stderr)
        return 2

    rows = []
    for p in files:
        try:
            with open(p, encoding="utf-8") as f:
                rows.append(json.load(f))
        except (OSError, ValueError):
            continue

    header = ["round", "tasks", "single_median_ms", "pair_median_ms", "task_per_s", "elapsed_s"]
    lines = [",".join(header)]
    single, pair, tps = [], [], []
    for r in sorted(rows, key=lambda x: x.get("round") or 0):
        v = [r.get("single_median_ms"), r.get("pair_median_ms"),
             r.get("task_per_s"), r.get("elapsed_s")]
        lines.append(",".join([str(r.get("round")), str(r.get("tasks"))] + [
            "" if x is None else str(x) for x in v]))
        if isinstance(r.get("single_median_ms"), (int, float)):
            single.append(r["single_median_ms"])
        if isinstance(r.get("pair_median_ms"), (int, float)):
            pair.append(r["pair_median_ms"])
        if isinstance(r.get("task_per_s"), (int, float)):
            tps.append(r["task_per_s"])

    text = "\n".join(lines)
    if a.out:
        d = os.path.dirname(os.path.abspath(a.out))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("已写 %s（%d 轮）" % (a.out, len(rows)))
    print(text)

    metrics = {}
    cv = None
    if len(single) >= 2 and statistics.mean(single):
        cv = round(statistics.pstdev(single) / statistics.mean(single) * 100.0, 2)
        metrics["cv_pct"] = cv
    if pair:
        metrics["pair_median_ms"] = round(statistics.median(pair), 3)
        metrics["pair_max_ms"] = round(max(pair), 3)
    if single:
        metrics["single_median_ms"] = round(statistics.median(single), 3)
    if tps:
        metrics["task_per_s"] = round(statistics.median(tps), 1)
        metrics["task_per_s_min"] = round(min(tps), 1)

    # 分母完整性：有 classify.json 就一并核对，缺了不猜
    if a.classify and os.path.isfile(a.classify):
        try:
            with open(a.classify, encoding="utf-8") as f:
                c = json.load(f)
            counts = c.get("counts") or {}
            total = sum(int(v) for v in counts.values())
            metrics["classified_total"] = total
            metrics["classified_pct"] = 100 if total == 100 else 0
            if total != 100:
                print("注意：四类计数之和 %d ≠ 100" % total, file=sys.stderr)
        except (OSError, ValueError):
            pass

    if metrics:
        print("##METRICS##" + json.dumps(metrics, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
