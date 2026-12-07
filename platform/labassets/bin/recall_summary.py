#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""recall_summary.py — VEC-SEARCH-01 第 6 步：汇总质量与性能，标注不可比项。

输入是 faiss_query.py 的产物（q*-r*.json 可多个通配），输出 CSV + 一行
##METRICS## 供平台取数。

两个关键口径：
  - recall 取各配置各轮次的**最小值**（与契约一致，不取平均）
  - QPS 只在召回达标（默认 ≥95%）的配置上汇总；不达标的标 uncmp，
    不参与「同召回率下的吞吐比较」——这是方案原文的 gate。
"""
import argparse
import csv
import json
import glob
import os
import sys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+", help="查询产物通配")
    ap.add_argument("--out", required=True)
    ap.add_argument("--recall-floor", type=float, default=95.0,
                    help="低于此召回的配置不参与 QPS 比较（百分数）")
    a = ap.parse_args()

    files = []
    for p in a.paths:
        files.extend(sorted(glob.glob(p)))
    if not files:
        raise SystemExit("没有匹配到任何查询产物：%s" % " ".join(a.paths))

    rows, qps_ok, qps_all = [], [], []
    rec10, rec50 = [], []
    for p in files:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        r10 = d.get("recall_at10")
        r50 = d.get("recall_at50")
        if isinstance(r10, float):
            rec10.append(r10 * 100 if r10 <= 1.0 else r10)
        if isinstance(r50, float):
            rec50.append(r50 * 100 if r50 <= 1.0 else r50)
        qps = d.get("qps")
        floor = a.recall_floor / 100.0
        comparable = (r10 is None or r10 >= floor)
        if isinstance(qps, (int, float)):
            qps_all.append(float(qps))
            if comparable:
                qps_ok.append(float(qps))
        rows.append({
            "query_config": d.get("query_config"),
            "mode": d.get("mode"),
            "n_query": d.get("n_query"),
            "qps": qps,
            "lat_p50_ms": d.get("lat_p50_ms"),
            "lat_p99_ms": d.get("lat_p99_ms"),
            "recall_at10_pct": round(r10 * 100, 2) if isinstance(r10, float) and r10 <= 1.0 else r10,
            "recall_at50_pct": round(r50 * 100, 2) if isinstance(r50, float) and r50 <= 1.0 else r50,
            "comparable": "yes" if comparable else "uncmp",
        })

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    def _med(v):
        v = sorted(v)
        n = len(v)
        if not n:
            return None
        return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2.0

    metrics = {
        "recall_at10_pct": round(min(rec10), 2) if rec10 else None,
        "recall_at50_pct": round(min(rec50), 2) if rec50 else None,
        "qps_median": round(_med(qps_ok) or 0.0, 2),
        "qps_min": round(min(qps_ok), 2) if qps_ok else None,
        "qps_median_all": round(_med(qps_all) or 0.0, 2),
        "samples": len(files),
        "comparable_samples": len(qps_ok),
        "recall_floor_pct": a.recall_floor,
    }
    # 平台按这一行取数
    print("##METRICS##" + json.dumps(metrics, ensure_ascii=False))
    print(json.dumps({"rows": len(rows), "comparable": len(qps_ok),
                      "uncmp": len(rows) - len(qps_ok)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
