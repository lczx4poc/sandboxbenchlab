#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fio_summary.py — 把 fio 的 JSON 产物汇成一张表，并自报指标行。

用法：
    fio_summary.py <fio-*.json ...> [--fields iops,clat_p99,bw] [--out summary.csv]

为什么单独一个脚本、不塞进平台：
    这条命令写在用例里（STOR-BLOCK-01 步 7），真机上手工复跑时也得能直接用。
    平台侧解析器只认结构化产物，这里负责把 24 份 JSON 压成一行数，
    经 `##METRICS##{json}` 交给平台——数从产物算出来，不靠事后猜正则。

只依赖标准库。fio 的 JSON 字段各家版本略有差异，读取时按“有就用”处理，
缺字段写空而不是写 0：0 IOPS 和“没测出来”在报告里是两件事。
"""
from __future__ import annotations

import glob
import json
import os
import re
import statistics
import sys

P99_KEYS = ("99.000000", "99.0000", "99.00", "99.0", "99")


def _p99(clat_ns):
    """取 99 分位，单位毫秒。fio 用 ns 存，键名带小数点，逐个试。"""
    if not isinstance(clat_ns, dict):
        return None
    pct = clat_ns.get("percentile") or {}
    for k in P99_KEYS:
        if k in pct:
            try:
                return float(pct[k]) / 1e6
            except (TypeError, ValueError):
                return None
    # 没给 99 就取最接近 99 的那个键，并在表里保留原键名便于核对
    best, best_k = None, None
    for k, v in pct.items():
        try:
            f = float(k)
        except (TypeError, ValueError):
            continue
        if best is None or abs(f - 99.0) < abs(best_k - 99.0):
            best, best_k = float(v), f
    return None if best is None else best / 1e6


def _job_side(job):
    """一份 job 该按读还是写报。io_bytes 大的那侧是主方向。

    randrw 两侧都有数，报主方向并在 rw 列标 mixed，避免把读写混成一个 IOPS。
    """
    r = job.get("read") or {}
    w = job.get("write") or {}
    rb = int(r.get("io_bytes") or 0)
    wb = int(w.get("io_bytes") or 0)
    if rb and wb:
        return ("mixed", r, w) if rb >= wb else ("mixed", w, r)
    if wb:
        return ("write", w, None)
    return ("read", r, None)


def summarize(paths):
    rows = []
    for p in paths:
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                d = json.load(f)
        except (OSError, ValueError) as exc:
            rows.append({"file": os.path.basename(p), "rw": "?",
                         "iops": None, "clat_p99_ms": None, "bw_mib": None,
                         "error": "读不了：%s" % exc, "verify_errors": None})
            continue
        jobs = d.get("jobs") or [{}]
        job = jobs[0] if isinstance(jobs, list) and jobs else {}
        rw, main, other = _job_side(job if isinstance(job, dict) else {})
        iops = main.get("iops")
        if rw == "mixed" and other is not None:
            try:
                iops = float(main.get("iops") or 0) + float(other.get("iops") or 0)
            except (TypeError, ValueError):
                iops = None
        bw = main.get("bw_bytes")
        rows.append({
            "file": os.path.basename(p),
            "rw": rw,
            "iops": None if iops is None else round(float(iops), 1),
            "clat_p99_ms": _p99(main.get("clat_ns")),
            "bw_mib": None if bw is None else round(float(bw) / 1048576.0, 1),
            "error": job.get("error", d.get("error", 0)),
            "verify_errors": job.get("verify_errors", d.get("verify_errors", 0)),
        })
    return rows


def cv_pct(vals):
    vals = [float(v) for v in vals if v is not None]
    if len(vals) < 2:
        return None
    m = statistics.mean(vals)
    if m == 0:
        return None
    return round(statistics.pstdev(vals) / m * 100.0, 2)


def write_csv(rows, path):
    keys = ["file", "rw", "iops", "clat_p99_ms", "bw_mib", "error", "verify_errors"]
    with open(path, "w", encoding="utf-8") as f:
        f.write(",".join(keys) + "\n")
        for r in rows:
            f.write(",".join("" if r.get(k) is None else str(r.get(k)) for k in keys) + "\n")


def config_of(name):
    """从产物文件名取配置键：cfg03-r2.json → cfg03；r4k-qd32-r1.json → r4k-qd32。

    为什么必须分组：STOR-BLOCK-01 的 6 条配置（4K 随机读写到 1M 顺序写）IOPS 量级相差两个数量级。
    把它们并成一列算 CV，算出的是「配置之间的差异」，不是「同一配置重跑稳不稳」。
    实测（每条配置自身 3% 抖动）：逐配置 CV 0.77%~1.60%，合并后 103%——判 FAIL 的
    是分组方式，不是设备。这与 CPU-BUILD-01 的 J 键、MEM-ALLOC-01 的 config,metric 是同一类错。
    """
    base = os.path.basename(name)
    m = re.match(r"^(cfg\d+|r4k-qd32|w4k-qd32)", base)
    if m:
        return m.group(1)
    # 兜底：去掉 -r<数字> 尾巴。取不到就当一组，并在 stderr 说破。
    return re.sub(r"-r\d+\.json$", "", base) or base


def main(argv):
    files, out, fields = [], None, ["iops", "clat_p99", "bw"]
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--out" and i + 1 < len(argv):
            out = argv[i + 1]; i += 2; continue
        if a == "--fields" and i + 1 < len(argv):
            fields = [x.strip() for x in argv[i + 1].split(",") if x.strip()]; i += 2; continue
        files.extend(glob.glob(a))
        i += 1
    if not files:
        print("没有匹配到 fio JSON：检查通配符或产物目录", file=sys.stderr)
        return 2

    rows = summarize(sorted(set(files)))
    # 逐配置收集：CV 是「同一配置重跑稳不稳」，跨配置比的是不同负载，
    # 那种差异不是重复性。分组后取最差一组，与判据「任一组超限即标注」一致。
    by_cfg = {}
    for r in rows:
        if r["iops"] is not None:
            by_cfg.setdefault(config_of(r["file"]), []).append(r["iops"])
    iops = [r["iops"] for r in rows if r["iops"] is not None]
    p99 = [r["clat_p99_ms"] for r in rows if r["clat_p99_ms"] is not None]
    bw = [r["bw_mib"] for r in rows if r["bw_mib"] is not None]

    if out:
        write_csv(rows, out)
        print("已写 %s（%d 行）" % (out, len(rows)))

    # 表格也给一份到 stdout：真机上有人不看 CSV，直接看屏幕
    print("%-24s %-6s %10s %12s %10s" % ("job", "rw", "iops", "clat_p99_ms", "bw_mib"))
    for r in rows:
        print("%-24s %-6s %10s %12s %10s" % (
            r["file"][:24], r["rw"],
            "-" if r["iops"] is None else r["iops"],
            "-" if r["clat_p99_ms"] is None else round(r["clat_p99_ms"], 3),
            "-" if r["bw_mib"] is None else r["bw_mib"]))

    metrics = {}
    if "iops" in fields and iops:
        metrics["iops"] = round(statistics.median(iops), 1)
    if "clat_p99" in fields and p99:
        metrics["clat_p99_ms"] = round(statistics.median(p99), 3)
    if "bw" in fields and bw:
        metrics["bw_mib"] = round(statistics.median(bw), 1)
    # CV 取各配置里的最差一组。只有 1 组的配置也照报（样本 <2 时 cv 为 None）：
    # 「这组算不出」和「这组很稳」不是一回事，不能都写成达标。
    per = {cfg: cv_pct(v) for cfg, v in by_cfg.items()}
    got = {c: v for c, v in per.items() if v is not None}
    if got:
        worst = max(got, key=lambda k: got[k])
        metrics["cv_pct"] = got[worst]
        metrics["cv_pct_max_group"] = got[worst]
        metrics["cv_pct_group"] = worst
        print("逐配置 CV：" + "、".join("%s %.2f%%" % (c, v) for c, v in sorted(got.items())),
              file=sys.stderr)
    single = [c for c, v in by_cfg.items() if len(v) < 2]
    if single:
        print("注意：%s 只有 1 份产物，算不出 CV（不算达标）" % "、".join(sorted(single)),
              file=sys.stderr)
        metrics["cv_group_insufficient"] = len(single)
    if metrics:
        print("##METRICS##" + json.dumps(metrics, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
