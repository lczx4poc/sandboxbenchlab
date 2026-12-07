#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gen_stor-ctx-01_cfgs.py — 按 catalog 的 24 个配置生成 cases/stor-ctx-01/cfgNN.json。

配置来源是 catalog 里 STOR-CTX-01 的 matrix.items（block × concurrency × shards
的 4×4×2 全组合），不在这里另抄一份，避免两边不一致。

用法（在目标机器上）：
    python3 gen_stor-ctx-01_cfgs.py --out /opt/sandboxbenchlab/cases/stor-ctx-01
"""
import argparse
import json
import os
import sys

BLOCKS = ["4KiB", "64KiB", "1MiB"]
CONC = [1, 8, 32, 128]
SHARDS = ["single", "dual"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--catalog", default="", help="可选：从 cases_v3.json 读真实 items")
    a = ap.parse_args()

    items = []
    if a.catalog and os.path.exists(a.catalog):
        cat = json.load(open(a.catalog, encoding="utf-8"))
        cases = cat.get("cases") or cat
        c = [x for x in cases if x.get("id") == "STOR-CTX-01"]
        if c:
            items = c[0]["matrix"]["items"]
    if not items:
        # 兜底：按 4×4×2 的组合顺序展开，与 catalog 的 24 项一一对应
        i = 0
        for b in BLOCKS:
            for n in CONC:
                for s in SHARDS:
                    i += 1
                    items.append({"id": "STOR-CTX-01-%02d" % i,
                                  "label": "%s 块 / %d 并发 / %s" % (b, n, s),
                                  "params": {"block": b, "concurrency": n,
                                             "shards": s}})

    os.makedirs(a.out, exist_ok=True)
    made = []
    for i, it in enumerate(items, 1):
        p = it["params"]
        cfg = {
            "id": "c%02d" % i,
            "label": it.get("label") or "",
            "block": p["block"],
            "concurrency": int(p["concurrency"]),
            "shards": p["shards"],
        }
        path = os.path.join(a.out, "cfg%02d.json" % i)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=1)
        made.append(path)
    print(json.dumps({"written": len(made), "dir": a.out,
                      "first": made[0] if made else ""}, ensure_ascii=False))


if __name__ == "__main__":
    main()
