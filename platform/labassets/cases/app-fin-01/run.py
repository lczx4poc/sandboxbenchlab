#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APP-FIN-01 正式测量入口：跑一份配置里的组件组合，输出耗时（ms）。

--config 用绝对路径（执行器的工作目录是证据目录，相对路径会找不到）。
"""
import argparse, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app_fin_01_lib as L

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--out")
    a = ap.parse_args()
    cfg = json.load(open(a.config, encoding="utf-8"))
    name = cfg.get("name") or os.path.basename(a.config)
    comps = cfg.get("components") or ["etl", "backtest", "mc"]
    case = int(cfg.get("case") or 1)
    t0 = time.perf_counter()
    digest = []
    for c in comps:
        if c == "mc":
            got = L.comp_mc({"case": case, "paths": int(cfg.get("paths") or 4000)})
        else:
            got = L.run_component(c, case)
        digest.append(L.checksum(got))
    ms = (time.perf_counter() - t0) * 1000.0
    rec = {"config": name, "case": case, "components": comps,
           "elapsed_ms": round(ms, 3), "checksum": L.checksum(digest)}
    text = json.dumps(rec, ensure_ascii=False)
    if a.out:
        open(a.out, "w", encoding="utf-8").write(text + "\n")
    print(text)
    return 0

if __name__ == "__main__":
    sys.exit(main())
