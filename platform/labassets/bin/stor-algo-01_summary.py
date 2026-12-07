#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stor-algo-01_summary.py — 把 STOR-ALGO-01 的六类产物压成一张表。

用法：stor-algo-01_summary.py /opt/sandboxbenchlab/evidence/STOR-ALGO-01/ --out stor-algo-01-summary.csv

六类产物与解析方式：
    enc-<alg>-<size>-r<n>.txt   openssl speed 的末行 (alg + 吞吐)
    zstd-l<lv>-r<n>.txt         zstd -b 的 "N#file : ... , X MB/s"
    lz4-r<n>.txt                lz4 -b 的同一格式
    crc32c-r<n>.json            crc32c_bench 的 mb_s
    ec-r<n>.json                ec_bench 的 enc_mb_s 与 rebuild_ok
    gate.json                   25 项门禁结果

取不到的写空并注明，不写 0。判据要的是「结果对」，速率只是附带列。
"""
from __future__ import annotations

import csv
import glob
import json
import os
import re
import statistics
import sys

ZSTD_LINE = re.compile(r"^\s*\d+#\S+\s*:\s*([\d.]+)\s*->\s*([\d.]+).*?,\s*([\d.]+)\s*(MB|GB)/s", re.M)
OSSL_LINE = re.compile(r"^(\S+)\s+([\d.]+)k\s*$", re.M)


def _size_of(name):
    """从产物名里取尺寸段（如 enc-aes-256-gcm-65536-r1.txt → 65536）。
    取不到就用自己的文件名，等于退化为「按文件分组」——CV 会变成 0，
    但那是因为每份只有 1 个样本，判据层会看到 cv 组数不足而不是假通过。"""
    m = re.search(r"-(\d+)-r\d+", name or "")
    return m.group(1) if m else (name or "")


def _ossl(path):
    try:
        t = open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return None, None
    tail = t.strip().splitlines()
    best = None
    for line in tail:
        m = OSSL_LINE.match(line.strip())
        if m and not m.group(1).startswith(("type", "+", "-")):
            best = (m.group(1), float(m.group(2)) * 1000.0 / 1048576.0)
    return best if best else (None, None)


def _zstd_like(path):
    try:
        t = open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return None
    vals = []
    for m in ZSTD_LINE.finditer(t):
        v = float(m.group(3))
        if m.group(4) == "GB":
            v *= 1024.0
        vals.append(v)
    return max(vals) if vals else None


def main(argv):
    if not argv:
        print("用法：stor-algo-01_summary.py <目录> [--out x.csv]", file=sys.stderr)
        return 2
    root, out = argv[0], None
    if "--out" in argv:
        out = argv[argv.index("--out") + 1]

    rows = []
    for p in sorted(glob.glob(os.path.join(root, "enc-*.txt"))):
        alg, mb = _ossl(p)
        rows.append({"kind": "openssl", "file": os.path.basename(p), "algo": alg,
                     "mb_s": None if mb is None else round(mb, 2), "ok": None})
    for p in sorted(glob.glob(os.path.join(root, "zstd-*.txt"))):
        rows.append({"kind": "zstd", "file": os.path.basename(p), "algo": "zstd",
                     "mb_s": (lambda v: None if v is None else round(v, 2))(_zstd_like(p)),
                     "ok": None})
    for p in sorted(glob.glob(os.path.join(root, "lz4-*.txt"))):
        rows.append({"kind": "lz4", "file": os.path.basename(p), "algo": "lz4",
                     "mb_s": (lambda v: None if v is None else round(v, 2))(_zstd_like(p)),
                     "ok": None})
    for p in sorted(glob.glob(os.path.join(root, "crc32c-*.json"))):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        rows.append({"kind": "crc32c", "file": os.path.basename(p),
                     "algo": "crc32c-%s" % (d.get("mode") or "?"),
                     "mb_s": d.get("mb_s"), "ok": True if d.get("mb_s") else None})
    for p in sorted(glob.glob(os.path.join(root, "ec-*.json"))):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        rows.append({"kind": "ec", "file": os.path.basename(p),
                     "algo": d.get("codec") or "ec", "mb_s": d.get("enc_mb_s"),
                     "ok": d.get("rebuild_ok")})

    keys = ["kind", "file", "algo", "mb_s", "ok"]
    if out:
        with open(out, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader()
            w.writerows(rows)
        print("已写 %s（%d 行）" % (out, len(rows)))
    print("%-8s %-34s %-18s %10s %6s" % ("kind", "file", "algo", "mb_s", "ok"))
    for r in rows:
        print("%-8s %-34s %-18s %10s %6s" % (
            r["kind"], r["file"][:34], str(r["algo"])[:18],
            "-" if r["mb_s"] is None else r["mb_s"],
            "-" if r["ok"] is None else r["ok"]))

    # 每类报中位数：单轮峰值不能代表这一类
    metrics = {}
    for kind in ("openssl", "zstd", "lz4", "crc32c", "ec"):
        vals = [r["mb_s"] for r in rows if r["kind"] == kind and r["mb_s"]]
        if vals:
            metrics[kind + "_mb_s"] = round(statistics.median(vals), 1)
    # 重复性层：每类内部按「同算法同尺寸」分组算 CV，取最差那一组。
    # 不分组的 CV 会把 AES 与 SHA512 的口径差距当成波动，报出几十个百分点，
    # 那说明的是「这几个算法本来就快慢不同」，不是「同条件重复性差」。
    groups = {}
    for r in rows:
        if not r["mb_s"]:
            continue
        key = "%s|%s|%s" % (r["kind"], r["algo"], _size_of(r["file"]))
        groups.setdefault(key, []).append(r["mb_s"])
    cvs = []
    for key, vals in groups.items():
        if len(vals) >= 2:
            m = statistics.mean(vals)
            if m:
                cvs.append(round(statistics.pstdev(vals) / m * 100.0, 2))
    if cvs:
        metrics["cv_pct"] = max(cvs)
        metrics["cv_pct_max_group"] = max(cvs)
        metrics["cv_group_n"] = len(cvs)
    bad = [r["file"] for r in rows if r["ok"] is False]
    if bad:
        metrics["ec_rebuild_failed"] = len(bad)
    # CRC32C 的实现模式必须进指标：有的机器走 sse4.2 硬件指令、有的回退到 table 查表，
    # 两者差 20 倍是「实现不同」而不是「设备慢」。原来只有 CSV 的 algo 列带这个
    # 信息，对比页上看不到，读者会把实现差异直接读成两机器的硬件差距。
    modes = sorted({str(r["algo"]).replace("crc32c-", "")
                    for r in rows if r["kind"] == "crc32c" and r["mb_s"]})
    if modes:
        # 模式名进值不可取（指标只收数值），用编码区分：1=硬件指令，0=查表
        hw = any(m in ("sse4.2", "aarch64-crc", "crc32c-hw", "pclmul") for m in modes)
        metrics["crc32c_hw_mode"] = 1 if hw else 0
        if len(modes) > 1:
            # 同一台机上出现两种实现 = 运行环境不一致，吞吐不可直接比
            metrics["crc32c_mode_mixed"] = 1
    if metrics:
        print("##METRICS##" + json.dumps(metrics, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
