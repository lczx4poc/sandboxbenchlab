#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pg_summary.py — 汇总 pgbench 日志，并给开放到达档提供 100% 基准。

用法：
    pg_summary.py <log ...> [--out x.csv]
    pg_summary.py --rate-max-from sf100-ro-r1.log --write /opt/sandboxbenchlab/logs/rate-max.txt

为什么要单独一个脚本：
    DB-OLTP-01 第 5 步的 RATE_MAX 必须来自「无限速实测 tps」，不能凭经验填。留空会
    展开成 --rate=0，那是「不限速」，跑出来的不是到达率。这里把「从日志取
    tps 并落盘」做成一条命令，谁跑都得到同一个基准。

只依赖标准库；取不到的字段写空，不写 0。
"""
from __future__ import annotations

import glob
import json
import os
import re
import statistics
import sys

FIELDS = {
    "scaling": re.compile(r"scaling factor:\s*(\d+)"),
    "clients": re.compile(r"number of clients:\s*(\d+)"),
    "threads": re.compile(r"number of threads:\s*(\d+)"),
    "duration_s": re.compile(r"duration:\s*(\d+)\s*s"),
    "transactions": re.compile(r"number of transactions actually processed:\s*(\d+)"),
    "tps": re.compile(r"^tps\s*=\s*([\d.]+)", re.M),
    "lat_avg_ms": re.compile(r"latency average\s*=\s*([\d.]+)\s*ms"),
    "lat_stddev_ms": re.compile(r"latency stddev\s*=\s*([\d.]+)\s*ms"),
    "conn_ms": re.compile(r"initial connection time\s*=\s*([\d.]+)\s*ms"),
    "rate_limit": re.compile(r"^rate limit:\s*([\d.]+)", re.M),
}


def parse(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            t = f.read()
    except OSError:
        return None
    r = {"file": os.path.basename(path)}
    for k, pat in FIELDS.items():
        m = pat.search(t)
        r[k] = None
        if m:
            try:
                r[k] = float(m.group(1))
            except ValueError:
                r[k] = None
    for k in ("scaling", "clients", "threads", "duration_s", "transactions"):
        if r.get(k) is not None:
            r[k] = int(r[k])
    # 开环到达率：实际 tps / 目标 rate。目标取 rate limit 行，没有就是闭环
    if r.get("rate_limit") and r.get("tps"):
        r["arrival_pct"] = round(r["tps"] / r["rate_limit"] * 100.0, 2)
    else:
        r["arrival_pct"] = None
    return r


def main(argv):
    files, out, rate_from, write = [], None, None, None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--out" and i + 1 < len(argv):
            out = argv[i + 1]; i += 2; continue
        if a == "--rate-max-from" and i + 1 < len(argv):
            rate_from = argv[i + 1]; i += 2; continue
        if a == "--write" and i + 1 < len(argv):
            write = argv[i + 1]; i += 2; continue
        files.extend(glob.glob(a))
        i += 1

    if rate_from:
        r = parse(rate_from)
        if not r or not r.get("tps"):
            print("从 %s 取不到 tps，不能生成 RATE_MAX" % rate_from, file=sys.stderr)
            return 2
        val = int(round(r["tps"]))
        if write:
            d = os.path.dirname(os.path.abspath(write))
            if d and not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            with open(write, "w", encoding="utf-8") as f:
                f.write("%d\n" % val)
            # 说明文字走 stderr，stdout 只留可机读的值。
            # 原来 --write 时把「RATE_MAX=3834 已写入 …」整句打在 stdout，
            # 而调用侧写的是 RATE_MAX=$(pg_summary.py --rate-max-from … --write …)，
            # 变量于是拿到一句中文，后面 $((RATE_MAX*pct/100)) 直接
            # arithmetic syntax error——看起来像「基准算不出来」，实际是输出约定错了。
            print("RATE_MAX=%d 已写入 %s（来源 %s）" % (val, write, r["file"]),
                  file=sys.stderr)
        print("%d" % val)
        return 0

    rows = [x for x in (parse(p) for p in sorted(set(files))) if x]
    if not rows:
        print("没有可解析的 pgbench 日志", file=sys.stderr)
        return 2

    keys = ["file", "scaling", "clients", "threads", "duration_s", "transactions",
            "tps", "lat_avg_ms", "lat_stddev_ms", "conn_ms", "rate_limit", "arrival_pct"]
    lines = [",".join(keys)]
    for r in rows:
        lines.append(",".join("" if r.get(k) is None else str(r.get(k)) for k in keys))
    text = "\n".join(lines)
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("已写 %s（%d 行）" % (out, len(rows)))
    print(text)

    metrics = {}
    tps = [r["tps"] for r in rows if r.get("tps")]
    arr = [r["arrival_pct"] for r in rows if r.get("arrival_pct") is not None]
    if tps:
        metrics["tps"] = round(statistics.median(tps), 1)
    if arr:
        metrics["arrival_rate_pct"] = min(arr)  # 判据是「任一组 < 95% 即接不住」

    # 逐配置 CV：重复性层判的是「同一配置重跑稳不稳」，不是「所有配置合起来
    # 稳不稳」。按文件名去掉 -rN 后缀得到配置身份（sf100-ro / sf100-rw …），
    # 同配置的多轮才算 CV，多组时取最大值——判据是「任一组超限即保留标注」，
    # 报平均会把最差那组洗掉。
    by_cfg = {}
    for r in rows:
        if not r.get("tps"):
            continue
        cfg = re.sub(r"-r\d+$", "", os.path.splitext(os.path.basename(r.get("file") or ""))[0])
        by_cfg.setdefault(cfg or "all", []).append(r["tps"])
    cvs = []
    for cfg, vals in by_cfg.items():
        if len(vals) < 2:
            continue
        m = statistics.mean(vals)
        if m:
            cvs.append(round(statistics.pstdev(vals) / m * 100.0, 2))
    if cvs:
        metrics["cv_pct"] = max(cvs)
        metrics["cv_pct_max_group"] = max(cvs)
        metrics["cv_groups"] = len(cvs)

    if metrics:
        print("##METRICS##" + json.dumps(metrics, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
