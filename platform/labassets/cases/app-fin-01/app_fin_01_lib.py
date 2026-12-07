#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APP-FIN-01 公共库：合成数据、三个组件与逐值校验。

为什么用标准库而不是 numpy/pandas：
    本项测的是「合成 ETL / 回测 / Monte Carlo 的吞吐与重复性」，判据是同一
    配置重跑的耗时 CV，不是某个库的绝对性能。用 numpy 会把结论绑在
    「这台机器有没有装 numpy、版本是多少」上，而验证机上未必有。
    标准库实现同样的算法，目标不变，条件更可控。

数据是合成的：固定随机种子，逐值结果可复现，`--verify` 比对同一个 checksum。
不涉及真实行情、策略或 VaR 业务验收（与用例 goal 一致）。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random

SEED = 20261202
N_DAYS = 750          # 三年交易日
N_SYM = 60            # 60 只标的
# 真机上固定 /opt/sandboxbenchlab/data/app-fin-01；本机自测可用 FN01_DATA 指到临时目录。
DATA_DIR = os.environ.get("FN01_DATA") or "/opt/sandboxbenchlab/data/app-fin-01"


# ---------------------------------------------------------------- 数据
def make_prices(case=1):
    """按 case 号生成一份价格序列（同一 case 每次结果一致）。"""
    rnd = random.Random(SEED + int(case))
    rows = []
    for s in range(N_SYM):
        px = 10.0 + (s * 3.7) % 90
        for d in range(N_DAYS):
            drift = 0.0002 * math.sin((d + s) / 17.0)
            shock = rnd.gauss(0, 0.012)
            px = max(0.5, px * (1.0 + drift + shock))
            rows.append((d, s, round(px, 6),
                         round(rnd.uniform(1e5, 5e6), 1)))
    return rows


def ensure_data():
    os.makedirs(DATA_DIR, exist_ok=True)
    for case in range(1, 21):
        p = os.path.join(DATA_DIR, "case-%02d.csv" % case)
        if os.path.exists(p):
            continue
        with open(p, "w", encoding="utf-8") as f:
            f.write("day,sym,px,vol\n")
            for d, s, px, v in make_prices(case):
                f.write("%d,%d,%.6f,%.1f\n" % (d, s, px, v))


def load_prices(case=1):
    ensure_data()
    p = os.path.join(DATA_DIR, "case-%02d.csv" % case)
    series = {}
    with open(p, encoding="utf-8") as f:
        next(f)
        for line in f:
            d, s, px, v = line.split(",")
            series.setdefault(int(s), []).append((int(d), float(px), float(v)))
    for k in series:
        series[k].sort()
    return series


# ---------------------------------------------------------------- 三个组件
def comp_etl(series):
    """ETL：按标的算 VWAP、日收益、20 日滚动波动。"""
    out = {}
    for s, rows in series.items():
        pv = sum(px * v for _, px, v in rows)
        vv = sum(v for _, _, v in rows)
        vwap = pv / vv if vv else 0.0
        rets = []
        for i in range(1, len(rows)):
            prev = rows[i - 1][1]
            rets.append((rows[i][1] - prev) / prev if prev else 0.0)
        vol20 = []
        for i in range(19, len(rets)):
            w = rets[i - 19:i + 1]
            m = sum(w) / len(w)
            vol20.append(math.sqrt(sum((x - m) ** 2 for x in w) / len(w)))
        out[s] = (round(vwap, 6), round(sum(rets), 6), round(sum(vol20), 6))
    return out


def comp_backtest(series):
    """回测：20/60 日均线交叉，逐笔记录并累计净值。"""
    nav = {}
    for s, rows in series.items():
        px = [r[1] for r in rows]
        pos, cash, units = 0, 100000.0, 0.0
        trades = 0
        for i in range(60, len(px)):
            fast = sum(px[i - 19:i + 1]) / 20
            slow = sum(px[i - 59:i + 1]) / 60
            if fast > slow and pos == 0:
                units = cash / px[i]
                cash = 0.0
                pos = 1
                trades += 1
            elif fast < slow and pos == 1:
                cash = units * px[i]
                units = 0.0
                pos = 0
                trades += 1
        nav[s] = (round(cash + units * px[-1], 3), trades)
    return nav


def comp_mc(cfg):
    """Monte Carlo：几何布朗运动路径，算终端值的均值与分位。"""
    rnd = random.Random(SEED + int(cfg.get("case", 1)))
    paths = int(cfg.get("paths", 4000))
    steps = int(cfg.get("steps", 120))
    mu, sig = 0.0002, 0.015
    terms = []
    for _ in range(paths):
        x = 1.0
        for _ in range(steps):
            x *= math.exp(mu - 0.5 * sig * sig + sig * rnd.gauss(0, 1))
        terms.append(x)
    terms.sort()
    n = len(terms)
    return {"mean": round(sum(terms) / n, 6),
            "p05": round(terms[int(n * 0.05)], 6),
            "p95": round(terms[int(n * 0.95)], 6)}


# ---------------------------------------------------------------- 校验
def checksum(obj):
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]


def run_component(name, case):
    series = load_prices(case)
    if name == "etl":
        return comp_etl(series)
    if name == "backtest":
        return comp_backtest(series)
    if name == "mc":
        return comp_mc({"case": case})
    raise SystemExit("未知组件 %s" % name)
