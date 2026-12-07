# -*- coding: utf-8 -*-
"""把某一轮 16 条用例的量化读数按注册维度逐条打印（供人工核对/汇报）。

用法：dump_readings.py <host> <rid1>[,<rid2>...] [--root /opt/sandboxbenchlab/evidence]
"""
import argparse
import base64
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "platform"))
sys.path.insert(0, HERE)

import metrics_v3  # noqa: E402
from _remote import run as ssh_run  # noqa: E402


def _json(host, remote):
    rc, out, _ = ssh_run(host, "test -f %s && base64 -w0 %s || echo MISS" % (remote, remote))
    out = (out or "").strip()
    if not out or out == "MISS":
        return None
    return json.loads(base64.b64decode(out).decode("utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("host")
    ap.add_argument("rids")
    ap.add_argument("--root", default="/opt/sandboxbenchlab/evidence")
    args = ap.parse_args()

    merged = {}
    for rid in [x.strip() for x in args.rids.split(",") if x.strip()]:
        d = _json(args.host, "%s/%s/90-report/00-run.json" % (args.root, rid))
        if not d:
            print("!! %s 无 00-run.json" % rid)
            continue
        for c in d.get("cases") or []:
            merged[c["id"]] = c

    nrows = 0
    for cid in sorted(merged):
        c = merged[cid]
        m = c.get("metrics") or {}
        rows = metrics_v3.rows_for(cid, m)
        if not rows:
            print("%-6s %-9s %6.1fs  （无注册维度）" % (cid, c.get("verdict"), c.get("seconds") or 0))
            continue
        print("%-6s %-9s %6.1fs" % (cid, c.get("verdict"), c.get("seconds") or 0))
        for r in rows:
            nrows += 1
            v = r.get("value")
            if isinstance(v, bool):
                s = "是" if v else "否"
            elif isinstance(v, (int, float)):
                s = ("%.3f" % v) if abs(v) < 10000 else ("%.1f" % v)
            else:
                s = "缺"
            print("         %-26s %10s %-8s %s"
                  % (r["label"], s, r.get("unit") or "", r.get("limit") or ""))
    print("\n用例 %d · 维度 %d" % (len(merged), nrows))


if __name__ == "__main__":
    main()
