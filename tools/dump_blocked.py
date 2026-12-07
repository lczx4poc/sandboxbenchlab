#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dump_blocked.py — 打印当前 BLOCKED 用例及其缺项。

只读 /api/catalog（不带 force 探测），跑批进行中也能安全调用。
"""
import json
import urllib.request

d = json.load(urllib.request.urlopen("http://127.0.0.1:8000/api/catalog", timeout=60))
cs = d.get("cases") or []
for c in cs:
    if c.get("readiness") == "BLOCKED":
        print("%-6s %s" % (c["id"], (c.get("reason") or c.get("readiness_reason") or "")[:150]))
print("---- READY ----")
print(" ".join(c["id"] for c in cs if c.get("readiness") == "READY"))
