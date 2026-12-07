#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hpl_summary.py — HPC-LINPACK-01 第 6 步：从 xhpl 输出取 GFLOP/s、残差与 CV。

xhpl 的 stdout 关键三行（官方格式，未改源）：
    ||Ax-b||_oo / ( eps * ||A||_oo * x_oo ) =   0.0000  ;
    ||Ax-b||_ox / ( eps * ||A||_ox * x_ox ) =   0.0000  ;
    ||Ax-b||_oo / ( eps * ||A||_oo * x_oo ) =   ...
    ================================================================================
    T/V                N    NB     P     Q               Time                 Gflops
    ...
    HPL  |            8192   128     1     1              12.345         1.2345e+01

不同版本的列序略有差异，所以按「含 HPL 前缀 + 数字列」解析，不写死列号。

产出：CSV 明细 + ##METRICS##
  gflops_median / gflops_min / gflops_max
  residual_max（各次残差最大值，越小越好；判据阈值 16）
  residual_pass_count（残差合格的次数）
  cv_pct（同配置多轮的变异系数）
"""
import argparse
import csv
import glob
import json
import os
import re
import statistics
import sys

# 两种行都要认：
#   官方前缀    HPL  |  2048  128  1  1   0.11   50.29    （HPL_pdtest 的原始表）
#   编码变体    WR11R2R4  2048  128  1  1   0.11   50.29   （WR=wall time，
#               后面的 R2R4 是 RFACT/BCAST/DEPTH 编码；HPL 2.3 默认打这种）
# 末尾 Gflops 可能是 5.0294e+01，也可能是 50.294，所以指数部分可选。
HPL_ROW = re.compile(
    r"^[ \t]*(?:(?:HPL[ \t]*\|)|(?:WR[0-9A-Za-z]*))[ \t]+"
    r"(\d+)[ \t]+(\d+)[ \t]+(\d+)[ \t]+(\d+)[ \t]+"        # N NB P Q
    r"([\d.]+(?:[eE][+\-]?\d+)?)[ \t]+"                     # Time
    r"([\d.]+(?:[eE][+\-]?\d+)?)",                          # Gflops
    re.MULTILINE,
)
VARIANT = re.compile(r"^[ \t]*(WR[0-9A-Za-z]*)", re.MULTILINE)
# 残差行： ||Ax-b||_oo / ( eps * ||A||_oo * x_oo ) =  0.0012
RES_ROW = re.compile(r"\|\|Ax-b\|\|_\w+\s*/\s*\(\s*eps\*[^=]+=\s*([\d.eE+\-]+)")


def parse_one(path):
    txt = open(path, encoding="utf-8", errors="replace").read()
    # 变体名按行序与匹配行一一对应；不是 WR 行时用空串占位，避免错位
    variants = []
    for line in txt.splitlines():
        m = VARIANT.match(line)
        variants.append(m.group(1) if m else None)
    rows = []
    for line_no, line in enumerate(txt.splitlines()):
        m = HPL_ROW.match(line)
        if not m:
            continue
        N, NB, P, Q, t, gf = m.groups()
        var = variants[line_no] or "HPL"
        rows.append({"n": int(N), "nb": int(NB), "p": int(P), "q": int(Q),
                     "time_s": float(t), "gflops": float(gf), "variant": var})
    res = RES_ROW.findall(txt)
    # 残差取最大值（最差的那条），官方判据是「最大残差 ≤ 阈值」
    rmax = max((float(x) for x in res), default=None)
    return rows, rmax


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--residual-threshold", type=float, default=16.0)
    a = ap.parse_args()

    files = []
    for p in a.paths:
        files.extend(sorted(glob.glob(p)))
    if not files:
        raise SystemExit("没有匹配到 HPL 输出：%s" % " ".join(a.paths))

    rows = []
    for p in files:
        base = os.path.basename(p)
        # 文件名约定 hpl-<lib>-<N>-<i>.out，取 lib 与 N 作分组
        m = re.match(r"hpl-(\w+)-(\d+)-(\d+)\.out", base)
        lib, N, it = (m.group(1), int(m.group(2)), int(m.group(3))) if m else ("?", None, None)
        got, rmax = parse_one(p)
        for g in got:
            rows.append({"file": base, "lib": lib, "n_file": N, "iter": it,
                         "variant": g["variant"],
                         "n": g["n"], "nb": g["nb"], "p": g["p"], "q": g["q"],
                         "time_s": g["time_s"], "gflops": g["gflops"],
                         "residual_max": rmax,
                         "residual_pass": (rmax is not None and rmax <= a.residual_threshold)})
        if not got:
            rows.append({"file": base, "lib": lib, "n_file": N, "iter": it,
                         "variant": None,
                         "n": None, "nb": None, "p": None, "q": None,
                         "time_s": None, "gflops": None,
                         "residual_max": rmax,
                         "residual_pass": (rmax is not None and rmax <= a.residual_threshold)})

    good = [r for r in rows if isinstance(r["gflops"], float)]
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    gfs = [r["gflops"] for r in good]
    rmax_all = [r["residual_max"] for r in rows if isinstance(r["residual_max"], float)]
    metrics = {
        "gflops_median": round(statistics.median(gfs), 3) if gfs else None,
        "gflops_min": round(min(gfs), 3) if gfs else None,
        "gflops_max": round(max(gfs), 3) if gfs else None,
        "residual_max": max(rmax_all) if rmax_all else None,
        "residual_threshold": a.residual_threshold,
        "residual_pass_count": sum(1 for r in rows if r["residual_pass"]),
        "rows": len(rows),
        "samples": len(gfs),
    }
    # CV：一个「配置」是 (lib, N, NB, 变体)。同一份 .out 里 R2R4/R2R8 是两个不同
    # 的算法变体，吞吐本来就该有差，混进同组会把变体差算成轮次抖动。
    groups = {}
    for r in good:
        groups.setdefault((r["lib"], r["n"], r["nb"], r["variant"]), []).append(r["gflops"])
    cvs = []
    for k, v in groups.items():
        if len(v) >= 2:
            mu = statistics.mean(v)
            if mu > 0:
                cvs.append(statistics.stdev(v) / mu * 100.0)
    metrics["cv_pct"] = round(max(cvs), 2) if cvs else None
    metrics["cv_groups"] = len(cvs)

    print("##METRICS##" + json.dumps(metrics, ensure_ascii=False))
    print(json.dumps({"files": len(files), "rows": len(rows),
                      "residual_ok": metrics["residual_pass_count"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
