# -*- coding: utf-8 -*-
"""22 项配置矩阵补齐的汇总入口，带条数强校验。"""
from __future__ import annotations

import io

import matrix_v3_a as A
import matrix_v3_b as B

BUILDERS = {
    "MEM-BANDWIDTH-01": A.memBandwidth01, "MEM-LATENCY-01": A.memLatency01, "MEM-NUMA-01": A.memNuma01, "MEM-ALLOC-01": A.memAlloc01,
    "STOR-BLOCK-01": A.storBlock01,
    "SBX-TRAJ-01": A.sbxTraj01, "SBX-RUNTIME-01": A.sbxRuntime01, "SBX-CODETASK-01": A.sbxCodetask01, "SBX-RL-01": A.sbxRl01,
    "DB-OLTP-01": A.dbOltp01, "DB-KV-01": A.dbKv01, "DB-MQ-01": A.dbMq01, "VEC-EMBED-01": A.vecEmbed01,
    "STOR-ALGO-01": B.storAlgo01, "STOR-OBJ-01": B.storObj01, "STOR-CTX-01": B.storCtx01, "APP-GRAPH-01": B.appGraph01,
    "APP-MEDIA-01": B.appMedia01, "APP-FIN-01": B.appFin01, "APP-EDA-01": B.appEda01, "APP-ORCH-01": B.appOrch01,
    "REL-FAULT-01": B.relFault01,
}

EXPECT = A.EXPECT


def build():
    out = {}
    for cid, fn in BUILDERS.items():
        items = fn()
        want = EXPECT[cid]
        if len(items) != want:
            raise SystemExit("%s 条数不符：生成 %d，方案写的是 %d" % (cid, len(items), want))
        out[cid] = items
    return out


# 方案原文写的执行项数（含门禁），用于核验展开后的总数
PLAN_TOTAL = {
    "MEM-BANDWIDTH-01": 100, "MEM-LATENCY-01": 900, "MEM-NUMA-01": 80, "MEM-ALLOC-01": 200, "STOR-BLOCK-01": 131,
    "SBX-TRAJ-01": 80, "SBX-RUNTIME-01": 290, "SBX-CODETASK-01": 235, "SBX-RL-01": 40,
    "DB-OLTP-01": 57, "DB-KV-01": 171, "DB-MQ-01": 45, "VEC-EMBED-01": 120,
    "STOR-ALGO-01": 480, "STOR-OBJ-01": 20, "STOR-CTX-01": 120, "APP-GRAPH-01": 60,
    "APP-MEDIA-01": 172, "APP-FIN-01": 30, "APP-ORCH-01": 33, "REL-FAULT-01": 40,
}
GATE_EXTRA = {"MEM-ALLOC-01": 20, "STOR-BLOCK-01": 11, "SBX-TRAJ-01": 20, "SBX-RUNTIME-01": 20}


def check():
    """展开后的执行项数 = 各配置次数之和 + 门禁项。次数优先取条目上的 repeats，
    其次取用例目录里的 repeat.n。"""
    import json as _json
    import os as _os
    cat_path = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
                             "catalog", "cases_v3.json")
    rep = {}
    if _os.path.exists(cat_path):
        cat = _json.load(io.open(cat_path, encoding="utf-8"))
        rep = {c["id"]: (c["repeat"].get("n") or 1) for c in cat["cases"]}
    items = build()
    rows, bad = [], 0
    for cid, lst in items.items():
        n = rep.get(cid, 1)
        runs = sum(i.get("repeats", n) for i in lst)
        if cid not in PLAN_TOTAL:
            rows.append((cid, len(lst), runs, None, "口径不同，不核"))
            continue
        got = runs + GATE_EXTRA.get(cid, 0)
        want = PLAN_TOTAL[cid]
        ok = got == want
        bad += 0 if ok else 1
        rows.append((cid, len(lst), got, want, "OK" if ok else "不符"))
    return rows, bad


if __name__ == "__main__":
    from collections import Counter
    all_items = build()
    total = sum(len(v) for v in all_items.values())
    basis = Counter(i["basis"] for v in all_items.values() for i in v)
    print("补齐 %d 项，共 %d 条配置" % (len(all_items), total))
    print("来源：tool %d / method %d / scheme %d" % (
        basis["tool"], basis["method"], basis["scheme"]))
    rows, bad = check()
    print("\n展开后执行项数与方案核对：")
    print("  %-6s %5s %7s %7s  %s" % ("项", "配置", "展开", "方案", "结果"))
    for cid, n, got, want, flag in rows:
        print("  %-6s %5d %7d %7s  %s" % (cid, n, got, want if want else "-", flag))
    print("\n不一致 %d 项" % bad)
