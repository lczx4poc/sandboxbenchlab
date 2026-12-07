#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""replay_summary.py — 汇总回放产物的 P99 与吞吐 CV。

用法：
    replay_summary.py cfg*-r*.json --fields p99_ms,steps_per_s,throttled --out x.csv

为什么单独写一个而不是直接用 median_cv.py：
    SBX-TRAJ-01 的判据是「P99 逐轮报出 + 吞吐 CV ≤ 5%」，两个数都要在同一份产物里
    自报给判定层。median_cv 只按一个字段算 CV，凑不出这组指标。
    这里按 config 分组算吞吐 CV，同时在 stdout 打 ##METRICS## 供判定层取数。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import statistics
import sys


def _load(p):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def main(argv):
    ap = argparse.ArgumentParser(prog="replay_summary.py")
    ap.add_argument("patterns", nargs="+")
    ap.add_argument("--fields", default="p99_ms,steps_per_s,throttled")
    ap.add_argument("--out")
    a = ap.parse_args(argv)

    files = []
    for pat in a.patterns:
        files.extend(glob.glob(pat))
    files = sorted(set(files))
    if not files:
        print("没有匹配到回放产物", file=sys.stderr)
        return 2

    groups = {}
    throttled = []
    for p in files:
        d = _load(p)
        if not isinstance(d, dict):
            continue
        cfg = str(d.get("config") or os.path.basename(p).split("-")[0])
        th = d.get("throttled")
        if isinstance(th, (int, float)):
            throttled.append(th)
        groups.setdefault(cfg, []).append(d)

    header = ["config", "n", "p50_ms", "p99_ms", "steps_per_s", "cv_pct", "throttled"]
    lines = [",".join(header)]
    cvs, p99s, p50s, sps = [], [], [], []
    for cfg in sorted(groups):
        rows = groups[cfg]
        p99 = [r.get("p99_ms") for r in rows if isinstance(r.get("p99_ms"), (int, float))]
        sp = [r.get("steps_per_s") for r in rows if isinstance(r.get("steps_per_s"), (int, float))]
        p50 = [r.get("p50_ms") for r in rows if isinstance(r.get("p50_ms"), (int, float))]
        th = [r.get("throttled") for r in rows if isinstance(r.get("throttled"), (int, float))]
        cv = None
        if len(sp) >= 2 and statistics.mean(sp):
            cv = round(statistics.pstdev(sp) / statistics.mean(sp) * 100.0, 2)
            cvs.append(cv)
        if p99:
            p99s.append(statistics.median(p99))
        if p50:
            p50s.append(statistics.median(p50))
        if sp:
            sps.append(statistics.median(sp))
        lines.append(",".join([
            cfg, str(len(rows)),
            "%.4f" % statistics.median(p50) if p50 else "",
            "%.4f" % statistics.median(p99) if p99 else "",
            "%.1f" % statistics.median(sp) if sp else "",
            "" if cv is None else str(cv),
            (str(int(statistics.median(th))) if th else "未采"),
        ]))

    text = "\n".join(lines)
    if a.out:
        d = os.path.dirname(os.path.abspath(a.out))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("已写 %s（%d 组）" % (a.out, len(groups)))
    print(text)

    metrics = {}
    if cvs:
        metrics["cv_pct"] = max(cvs)
        metrics["cv_pct_max_group"] = max(cvs)
    if p99s:
        metrics["p99_ms"] = round(statistics.median(p99s), 4)
        # 逐配置 p99 里最差的那一档：中位会把「有一档到 3ms」这种情况抹平，
        # 而 P99 本来就是看尾部的量，最差档才是要报的那个。
        metrics["p99_ms_worst"] = round(max(p99s), 4)
    if sps:
        metrics["steps_per_s"] = round(statistics.median(sps), 1)
        metrics["steps_per_s_min"] = round(min(sps), 1)
    if p50s:
        metrics["p50_ms"] = round(statistics.median(p50s), 4)
    # 限流计数单独列出：未采到时写 null 并留一句话，不补 0（补 0 等于宣称「没被限流」）
    metrics["throttled_recorded"] = bool(throttled)
    if metrics:
        print("##METRICS##" + json.dumps(metrics, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
