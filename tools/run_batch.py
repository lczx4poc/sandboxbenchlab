#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""run_batch.py — 在远端起一轮跑批并打印判定。

用法（在被测机上）：
    python3 run_batch.py --cases STOR-BLOCK-01,APP-GRAPH-01,MEM-ALLOC-01 --tier verify [--probe]

流程：强制探测（刷新环境与资产）→ 建 Plan → 起 Run → 轮询到结束 → 打印逐条结论。
轮询只打印状态变化，避免日志被刷屏。
"""
import argparse
import json
import time
import urllib.request

BASE = "http://127.0.0.1:8000"


def _req(path, data=None, timeout=120):
    if data is None:
        return json.load(urllib.request.urlopen(BASE + path, timeout=timeout))
    req = urllib.request.Request(BASE + path, data=json.dumps(data).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", default="")
    ap.add_argument("--tier", default="verify")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--probe-only", action="store_true",
                    help="只探测并打印 READY / BLOCKED，不建计划不起跑")
    ap.add_argument("--name", default="")
    args = ap.parse_args()

    ids = [x.strip() for x in args.cases.split(",") if x.strip()]

    if args.probe:
        print("[probe] 重新探测环境与资产 ...", flush=True)
        st = _req("/api/probe", {}, timeout=300)
        ready = [c["id"] for c in st.get("cases", []) if c.get("readiness") == "READY"]
        blocked = [c["id"] for c in st.get("cases", []) if c.get("readiness") == "BLOCKED"]
        print("[probe] READY %d 条；BLOCKED %d 条" % (len(ready), len(blocked)), flush=True)
        print("[probe] READY: %s" % " ".join(ready), flush=True)
        dev = (st.get("device") or {}).get("tier")
        print("[probe] 档位: %s" % dev, flush=True)
        if args.probe_only:
            return

    name = args.name or ("batch-" + time.strftime("%Y%m%d-%H%M%S"))
    # 档位不在这里指定：它来自设置页（settings.tier_id），
    # 由探测出的硬件与档位门槛共同决定。这里只透传用例清单。
    plan = _req("/api/plans", {"name": name, "case_ids": ids, "overrides": {}})
    print("[plan] %s cases=%d warn=%s" % (plan["id"], len(plan.get("case_ids") or []),
                                          plan.get("warnings")), flush=True)

    run = _req("/api/runs", {"plan_id": plan["id"], "opt_in": False})
    rid = run["id"]
    print("[run] %s" % rid, flush=True)

    last = None
    while True:
        r = _req("/api/runs/" + rid)
        st = r.get("state")
        pr = r.get("progress") or {}
        line = "%s %s%% %s" % (st, pr.get("pct", 0), r.get("note") or "")
        if line != last:
            print("  " + line, flush=True)
            last = line
        if st in ("done", "aborted", "failed"):
            break
        time.sleep(5)

    r = _req("/api/runs/" + rid)
    print("\n=== 结论 ===", flush=True)
    print("dir:", r.get("dir_name"), "state:", r.get("state"), flush=True)
    for c in r.get("cases") or []:
        print("  %-6s %-9s %-9s %6ss  %s" % (
            c["case_id"], c.get("readiness"), c.get("verdict"),
            c.get("seconds"), (c.get("reason") or "")[:120]), flush=True)
    print("counts:", (r.get("summary") or {}).get("counts"), flush=True)


if __name__ == "__main__":
    main()
