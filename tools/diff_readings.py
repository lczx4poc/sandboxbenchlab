# -*- coding: utf-8 -*-
"""把对比结果里的量化维度逐条打印成两列（供人工核对/汇报）。

用法：diff_readings.py <compare.json> [--only CHANGED]
"""
import argparse
import json


def fmt(v):
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, (int, float)):
        if abs(v) >= 10000:
            return "%.0f" % v
        if abs(v) >= 100:
            return "%.1f" % v
        return "%.4f" % v if abs(v) < 1 else "%.3f" % v
    return "—"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    args = ap.parse_args()
    d = json.load(open(args.path, encoding="utf-8"))
    labels = [it["label"] for it in d["items"]]
    print("%-6s %-22s %-10s %10s %10s %9s" % ("用例", "维度", "单位", labels[0], labels[1], "差异"))
    print("-" * 82)
    for det in d["detail"]:
        for r in det["rows"]:
            vs = r.get("values") or []
            a = vs[0] if len(vs) > 0 else None
            b = vs[1] if len(vs) > 1 else None
            pct = ""
            if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a and not isinstance(a, bool):
                pct = "%+.1f%%" % ((b - a) * 100.0 / a)
            print("%-6s %-22s %-10s %10s %10s %9s"
                  % (det["id"], r["label"], r.get("unit") or "", fmt(a), fmt(b), pct))
        print()


if __name__ == "__main__":
    main()
