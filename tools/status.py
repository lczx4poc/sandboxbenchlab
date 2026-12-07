#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""status.py — 打印最近一次 run 的逐条进度与已出结论。"""
import json
import urllib.request

base = "http://127.0.0.1:8000"
d = json.load(urllib.request.urlopen(base + "/api/runs", timeout=60))
runs = d if isinstance(d, list) else (d.get("runs") or [])
if not runs:
    print("no runs")
    raise SystemExit
rid = runs[0]["id"]
r = json.load(urllib.request.urlopen(base + "/api/runs/" + rid, timeout=60))
print("run", rid, "state", r.get("state"), (r.get("progress") or {}))
for c in r.get("cases") or []:
    print("  %-6s %-9s %-9s %5ss %s" % (
        c["case_id"], c.get("readiness"), c.get("verdict"), c.get("seconds"),
        (c.get("reason") or "")[:100]))
