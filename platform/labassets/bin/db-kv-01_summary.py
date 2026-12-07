#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""db-kv-01_summary.py — 从 memtier 的 JSON 产物汇总吞吐与逐配置 CV。

为什么不能直接用 median_cv.py：
    memtier 的 JSON 是三层嵌套（ALL STATS → Totals → Ops/sec），
    median_cv 只认顶层扁平字段，喂进去只会得到「没有一份文件里找到字段
    throughput」。这里先把嵌套结构拍平成「一行一配置」，再算 CV。

判定要的数：各配置吞吐 CV。多配置时取最大值——判据是「任一组超限就
保留原值并标注」，报平均会把最差那组洗掉。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import statistics
import sys

# memtier 各版本对吞吐的写法不同，按候选顺序找，找到一个就用
TPS_KEYS = ("Ops/sec", "ops/sec", "Ops/sec.", "Throughput", "throughput",
            "requests_per_sec", "req_per_sec")


def _num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _flatten(obj):
    """把嵌套 dict 拍平成 {路径末段: 值}，只保留标量与数字字符串。"""
    out = {}

    def walk(o, prefix=""):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, prefix + "/" + str(k))
        elif isinstance(o, list):
            pass        # 时间序列不参与吞吐，跳过
        else:
            out.setdefault(str(prefix.rsplit("/", 1)[-1]), o)
            out[prefix] = o

    walk(obj)
    return out


def _tps(obj):
    # 先走结构路径：memtier 的权威吞吐在 ALL STATS → Totals → Ops/sec。
    # 不能只靠拍平后的「末段键」找：Sets / Gets / Waits / Totals 四个分支
    # 都叫 "Ops/sec"，拍平后末段键同名，setdefault 只留最先命中的那个
    # （Sets 分支），于是纯 GET 或纯 SET 的配置会被读成 0——
    # c2 / c5 就是这样被算成 0.0 的，而现场 JSON 里实际是 1.83M / 302K。
    stats = obj.get("ALL STATS") if isinstance(obj, dict) else None
    if isinstance(stats, dict):
        for branch in ("Totals", "Total"):
            blk = stats.get(branch)
            if isinstance(blk, dict):
                for k in TPS_KEYS:
                    if k in blk:
                        n = _num(blk[k])
                        if n is not None:
                            return n
    # 再退一步：拍平后按「完整路径含 totals」优先，避免拿到分支子集
    flat = _flatten(obj)
    for k, v in flat.items():
        kl = k.lower()
        if "totals" in kl and ("ops/sec" in kl or "throughput" in kl):
            n = _num(v)
            if n is not None:
                return n
    for k in TPS_KEYS:
        if k in flat:
            n = _num(flat[k])
            if n is not None:
                return n
    # 最后：任何键里含 ops/sec 的
    for k, v in flat.items():
        if "ops/sec" in k.lower() or "throughput" in k.lower():
            n = _num(v)
            if n is not None:
                return n
    return None


def _p99(obj):
    # 同样走结构路径：要的是 Totals 的 Latency 里 99.000 那一档，
    # 而不是 Sets/Gets 分支的百分位表（两者数值不同，混用会把 p99 报低）。
    stats = obj.get("ALL STATS") if isinstance(obj, dict) else None
    if isinstance(stats, dict):
        for branch in ("Totals", "Total"):
            blk = stats.get(branch)
            if not isinstance(blk, dict):
                continue
            lat = blk.get("Latency")
            if isinstance(lat, dict):
                for k in ("99.000", "99.9", "99"):
                    n = _num(lat.get(k))
                    if n is not None:
                        return n
    flat = _flatten(obj)
    for k, v in flat.items():
        if k in ("99.000", "99", "p99") or k.endswith("/99.000") or k.endswith("/99"):
            n = _num(v)
            if n is not None:
                return n
    return None


def main(argv):
    ap = argparse.ArgumentParser(prog="db-kv-01_summary.py")
    ap.add_argument("patterns", nargs="+")
    ap.add_argument("--out")
    a = ap.parse_args(argv)

    files = []
    for p in a.patterns:
        files.extend(glob.glob(p))
    files = sorted(set(files))
    if not files:
        print("没有匹配到 memtier 产物", file=sys.stderr)
        return 2

    groups = {}
    for p in files:
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                obj = json.load(f)
        except (OSError, ValueError):
            continue
        cfg = os.path.basename(p).split("-r")[0]
        tps = _tps(obj)
        if tps is None:
            continue
        groups.setdefault(cfg, []).append((tps, _p99(obj)))

    if not groups:
        print("没有一份产物里找到吞吐字段", file=sys.stderr)
        return 3

    lines = ["config,n,median_ops_s,cv_pct,p99_ms"]
    cvs, meds = [], []
    for cfg in sorted(groups):
        vals = [x[0] for x in groups[cfg]]
        med = statistics.median(vals)
        cv = None
        if len(vals) >= 2 and med:
            cv = round(statistics.pstdev(vals) / statistics.mean(vals) * 100.0, 2)
            cvs.append(cv)
        p99 = [x[1] for x in groups[cfg] if x[1] is not None]
        lines.append("%s,%d,%.1f,%s,%s" % (
            cfg, len(vals), med, "" if cv is None else cv,
            "" if not p99 else "%.3f" % statistics.median(p99)))
        meds.append(med)

    text = "\n".join(lines)
    if a.out:
        d = os.path.dirname(os.path.abspath(a.out))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("已写 %s（%d 组）" % (a.out, len(groups)))
    print(text)

    metrics = {}
    if cvs:
        metrics["cv_pct"] = max(cvs)
        metrics["cv_pct_max_group"] = max(cvs)
    if meds:
        metrics["ops_per_sec"] = round(statistics.median(meds), 1)
    if metrics:
        print("##METRICS##" + json.dumps(metrics, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
