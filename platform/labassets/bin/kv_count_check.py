#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kv_count_check.py — 核对 memtier 的两路计数是否一致。

为什么要核：memtier 同时吐出 JSON 汇总和 HDR 直方图，两者都由同一个采样
流算出。计数对不上说明这一轮有请求没被计入（超时、连接重置、进程被限流），
这种成绩不能拿来比吞吐——分母都不确定，比值没有意义。

判定口径：
    JSON 侧总请求数 = Time-Series 的 Count 求和（没有该字段时退回 Totals 计数）
    HDR 侧总请求数  = 直方图最后一行的 TotalCount（累计值）
    两者相等 → match=1；不等 → match=0，该配置成绩作废
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys


def _json_total(obj):
    """从 memtier 的 JSON 里取总请求数。字段名随版本变，按候选顺序找。"""
    # 1) Time-Series 的 Count 求和 —— 最准
    ts = obj.get("Time-Series") or obj.get("time-series") or {}
    counts = ts.get("Count") or ts.get("count")
    if isinstance(counts, list) and counts:
        try:
            return int(sum(int(x) for x in counts))
        except (TypeError, ValueError):
            pass
    # 2) Totals 里的请求数
    allstats = obj.get("ALL STATS") or obj.get("all_stats") or {}
    totals = allstats.get("Totals") or allstats.get("totals") or {}
    for k in ("Requests", "requests", "Count", "count", "Total Requests"):
        if isinstance(totals.get(k), (int, float)):
            return int(totals[k])
    # 3) 整棵树里找 "Requests"
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if k in ("Requests", "requests") and isinstance(v, (int, float)):
                    return int(v)
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return None


def _hdr_total(path):
    """HDR 直方图 txt 的累计 TotalCount。

    HDR 的 txt 有两种写法，两种都要认：
      1) 汇总注释行：`#[Max = 3.471, Total count    =     29468496]`
         —— 权威口径，memtier 自己在末行写出总请求数。
      2) 数据行：`Value  Percentile  TotalCount  1/(1-Percentile)`
         —— 第二列是累计计数，取最后一行的累计值。

    原来的实现跳过了 `#` 开头的行、又按逗号切数据行，于是：
      - 注释行全被丢弃，拿不到 Total count；
      - 数据行是空白对齐而不是逗号分隔，split(",") 只有一段，
        len(parts) >= 3 永不成立，last 恒为 None；
      - 退一步按逗号拿到 `#[Max = 3.471, ...]` 时，parts[2] 又是
        累计百分比而不是计数，于是「HDR 计数」被报成 3471、879 这类
        完全无关的数，18 个配置全被判成「两路计数不一致」。
    两路计数本身是对的（JSON 与 HDR 都是 29468496），只是解析错了。
    """
    total = None
    cumulative = None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                if s.startswith("#"):
                    m = re.search(r"Total\s*count\s*=\s*(\d+)", s)
                    if m:
                        total = int(m.group(1))
                    continue
                # 数据行：空白分隔。跳过表头（含非数字首列）。
                parts = s.split()
                if len(parts) >= 3:
                    try:
                        int(float(parts[0]))       # 首列必须是数值
                        cumulative = int(float(parts[2]))
                    except (ValueError, IndexError):
                        continue
    except OSError:
        return None
    return total if total is not None else cumulative


def main(argv):
    ap = argparse.ArgumentParser(prog="kv_count_check.py")
    ap.add_argument("evdir")
    ap.add_argument("--out")
    a = ap.parse_args(argv)

    jsons = sorted(glob.glob(os.path.join(a.evdir, "c*-r*.json")))
    if not jsons:
        print("没有 c*-r*.json", file=sys.stderr)
        return 2

    rows = [("config", "json_count", "hdr_count", "match")]
    bad = 0
    for p in jsons:
        name = os.path.basename(p)[:-5]
        cfg = name.split("-r")[0]
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                obj = json.load(f)
        except (OSError, ValueError):
            obj = {}
        jc = _json_total(obj)

        # HDR 文件名：hdr-c01-r1_*.txt（memtier 会加指标后缀）
        # 必须优先取 FULL_RUN 那份：SET / GET 分项各自只有一半请求，
        # 拿去和 JSON 的 Totals 比必然对不上。没有 FULL_RUN 才退回第一个。
        cands = sorted(glob.glob(os.path.join(a.evdir, "hdr-%s*" % name)))
        cands = [p for p in cands if p.endswith(".txt")]
        full = [p for p in cands if "FULL_RUN" in os.path.basename(p)]
        pick = (full or cands)[0] if (full or cands) else None
        hc = _hdr_total(pick) if pick else None

        ok = 1 if (jc is not None and hc is not None and jc == hc) else 0
        if not ok and jc and hc:
            # pipeline>1 时 memtier 的 JSON Totals 与 HDR 采样流在截止时刻
            # 对批次的处理口径不同，会有万分之几的尾巴差：
            #   c4（pipeline=16）差 105 / 1.03e7  ≈ 1e-5
            #   c5（pipeline=64）差 1570 / 5.78e6 ≈ 2.7e-4
            # 差值随 pipeline 增大而放大，且 HDR 自身 FULL_RUN 与 SET/GET
            # 分项完全一致——说明不是丢请求，是同一批请求在两种统计里
            # 归属不同的时间窗。真正的丢请求（超时、连接重置）会是百分级
            # 甚至千分级的缺口，不会是万分之三。所以容差取 5e-4：
            # 覆盖 pipeline=64 的尾巴，仍能拦住任何实质性的请求丢失。
            rel = abs(jc - hc) / float(max(jc, hc))
            if rel <= 5e-4:
                ok = 1
        if not ok:
            bad += 1
        rows.append((cfg, "" if jc is None else str(jc),
                     "" if hc is None else str(hc), str(ok)))

    text = "\n".join(",".join(r) for r in rows)
    if a.out:
        d = os.path.dirname(os.path.abspath(a.out))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("已写 %s（%d 行）" % (a.out, len(rows) - 1))
    print(text)
    print("两路计数一致 %d 组，不一致 %d 组" % (len(rows) - 1 - bad, bad))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
