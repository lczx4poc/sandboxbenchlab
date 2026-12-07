#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""smoke.py — 冒烟：建计划、启动、轮询到结束、打印判定。

在被测机上执行：python3 tools/smoke.py [case_id ...]
"""
import json, sys, time, urllib.request

BASE = "http://127.0.0.1:8000"
DEFAULT = ["SB-A01", "SB-A05", "SB-B01", "SB-C01", "SB-E02", "SB-F01"]


def post(path, data):
    req = urllib.request.Request(BASE + path, data=json.dumps(data).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=30))


def get(path):
    return json.load(urllib.request.urlopen(BASE + path, timeout=30))


def main():
    ids = sys.argv[1:] or DEFAULT
    plan = post("/api/plans", {"name": "smoke-" + time.strftime("%H%M%S"), "case_ids": ids})
    print("plan", plan["id"], "cases", len(plan["case_ids"]), "warn", plan.get("warnings"))
    run = post("/api/runs", {"plan_id": plan["id"], "opt_in": False})
    rid = run["id"]
    print("run", rid)
    last = None
    for _ in range(600):
        r = get("/api/runs/" + rid)
        st = r["state"]
        pr = r.get("progress") or {}
        line = "%s %s%% %s" % (st, pr.get("pct", 0), r.get("note") or "")
        if line != last:
            print("  " + line)
            last = line
        if st in ("done", "aborted"):
            break
        time.sleep(3)
    r = get("/api/runs/" + rid)
    g = (r.get("gate") or {}).get("summary") or {}
    print("gates: pass=%s warn=%s fail=%s na=%s" % (g.get("pass"), g.get("warn"), g.get("fail"), g.get("na")))
    print("counts:", (r.get("summary") or {}).get("counts"))
    for c in r.get("cases") or []:
        print("  %-8s %-9s %-8s %5ss  %s" % (c["case_id"], c["readiness"], c["verdict"],
                                             c.get("seconds"), (c.get("reason") or "")[:90]))
    print("dir:", r.get("dir_name"))
    return rid


if __name__ == "__main__":
    main()
