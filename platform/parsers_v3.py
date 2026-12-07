#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""parsers_v3.py — 从证据目录提取判据需要的数字。

分工：evidence_contract 定义「要什么、在哪个文件、什么形态」，
这里只负责“照着读”。所以加一项不需要改这个文件，改契约即可；
反过来说，如果某个 kind 在这里没实现，会明确报错而不是悄悄返回空。

一条原则：取不到就返回 None 并写清原因，绝不拿默认值、0 或上一轮的数顶上。
缺数据在判定层显示为「缺 ——」，这是可接受的；用假数据判出 PASS 不可接受。
"""
from __future__ import annotations

import glob
import json
import os
import re

import evidence_contract as contract


# ---------------------------------------------------------------- 基础读取
def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _glob(evdir, pattern):
    """在证据目录下递归找文件；pattern 支持「a、b」这种多写法。"""
    out = []
    for pat in re.split(r"[、,]", pattern or ""):
        pat = pat.strip()
        if not pat:
            continue
        out += glob.glob(os.path.join(evdir, "**", pat), recursive=True)
        out += glob.glob(os.path.join(evdir, pat))
    return sorted(set(out))


def _load_json(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return None


def _to_celsius(raw):
    """内核 thermal_zone 给的是毫摄氏度（75000），有些采集脚本已换成 75.0。
    用 1000 做分界：真实机温不会到 1000℃。"""
    v = float(raw)
    return round(v / 1000.0, 2) if v > 1000 else round(v, 2)


def _nums(text):
    return [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", text or "")]


# ---------------------------------------------------------------- 各 kind
def _thermal(evdir, sp, steps, key):
    """温度日志：兼容「epoch 毫摄氏度」与「epoch temp=毫摄氏度 ecc=n」两种写法。"""
    files = _glob(evdir, sp["file"])
    if not files:
        return None, "未找到 %s" % sp["file"]
    peaks = []
    for p in files:
        for line in _read(p).splitlines():
            if not line.strip() or "STOP" in line:
                continue
            m = re.search(r"temp=(\d+(?:\.\d+)?)", line)
            if m:
                peaks.append(_to_celsius(m.group(1)))
                continue
            parts = line.split()
            if len(parts) >= 2 and re.fullmatch(r"\d+(?:\.\d+)?", parts[-1]):
                peaks.append(_to_celsius(parts[-1]))
    if not peaks:
        return None, "温度日志里没有可解析的读数"
    return max(peaks), "峰值取自 %d 个采样点" % len(peaks)


def _checkpoints(evdir, sp, steps, key):
    """检查点数：多个产物时取「通过数最少」的那一份——判据要求每一份都够。"""
    files = _glob(evdir, sp["file"])
    if not files:
        return None, "未找到 %s" % sp["file"]
    got = []
    for p in files:
        d = _load_json(p)
        if isinstance(d, list) and d:
            d = d[0]
        if not isinstance(d, dict):
            continue
        passed = d.get("checkpoints_passed")
        if passed is None and isinstance(d.get("checkpoints"), list):
            passed = sum(1 for x in d["checkpoints"] if (x or {}).get("ok"))
        if passed is None:
            continue
        got.append((int(passed), d.get("checkpoints_total")))
    if not got:
        return None, "产物里没有 checkpoints_passed 字段"
    return min(x[0] for x in got), "%d 份产物，取最少通过数" % len(got)


def _snapshot_elapsed(evdir, sp, steps, key):
    """快照诊断时长：取最差一次。exit=124 是 timeout 杀的，按 30 秒计。"""
    files = _glob(evdir, sp["file"])
    if not files:
        return None, "未找到 %s" % sp["file"]
    worst = None
    for p in files:
        for line in _read(p).splitlines():
            m = re.search(r"elapsed_ms=(\d+)", line)
            if m:
                sec = float(m.group(1)) / 1000.0
            elif re.search(r"exit=124\b", line):
                sec = 30.0
            else:
                continue
            worst = sec if worst is None else max(worst, sec)
    if worst is None:
        return None, "快照记录里没有 elapsed_ms（步骤需同时记退出码与耗时）"
    return round(worst, 2), "取最差一次"


def _paired_p99(evdir, sp, steps, key):
    """池化 vs 新进程：逐组比较 P99 中位，任一组不成立即整项不成立。"""
    pools = _glob(evdir, "pair-pool-*.json")
    freshs = _glob(evdir, "pair-fresh-*.json")
    if not pools or not freshs:
        return None, "缺少配对产物（pair-pool / pair-fresh）"

    def _p99(path):
        d = _load_json(path) or {}
        if isinstance(d, dict):
            for k in ("p99", "p99_ms", "p99_latency_ms"):
                if isinstance(d.get(k), (int, float)):
                    return float(d[k])
            rounds = d.get("rounds") or []
            vals = [r.get("p99") or r.get("p99_ms") for r in rounds
                    if isinstance(r, dict)]
            vals = [v for v in vals if isinstance(v, (int, float))]
            if vals:
                return sorted(vals)[len(vals) // 2]
        return None

    idx_p = {re.search(r"pair-pool-(\w+)", os.path.basename(p)).group(1): p
             for p in pools if re.search(r"pair-pool-(\w+)", os.path.basename(p))}
    idx_f = {re.search(r"pair-fresh-(\w+)", os.path.basename(p)).group(1): p
             for p in freshs if re.search(r"pair-fresh-(\w+)", os.path.basename(p))}
    common = sorted(set(idx_p) & set(idx_f))
    if not common:
        return None, "配对产物编号对不上"
    for k in common:
        pv, fv = _p99(idx_p[k]), _p99(idx_f[k])
        if pv is None or fv is None:
            return None, "第 %s 组 P99 读不到" % k
        if pv >= fv:
            return False, "第 %s 组池化 P99 %.2f ≥ 新进程 %.2f" % (k, pv, fv)
    return True, "%d 组逐组比较，池化均低于新进程" % len(common)


def _pgbench_arrival(evdir, sp, steps, key):
    """开放到达率 = 实际 tps ÷ 目标速率。目标从 rate-targets.txt 读，
    读不到就用「日志文件名里的 pct × rate-basis」，再不行算缺数据。"""
    logs = _glob(evdir, sp["file"])
    if not logs:
        return None, "未找到开放到达日志 %s" % sp["file"]

    targets = {}
    tgt_txt = _read(os.path.join(evdir, "rate-targets.txt"))
    for line in tgt_txt.splitlines():
        m = re.search(r"pct=(\d+)\s+target_rate=(\d+)", line)
        if m:
            targets[int(m.group(1))] = int(m.group(2))

    base = None
    m = re.search(r"RATE_MAX=(\d+)", _read(os.path.join(evdir, "rate-basis.txt")))
    if m:
        base = float(m.group(1))

    worst = None
    for p in logs:
        txt = _read(p)
        mt = re.search(r"^tps\s*=\s*([\d.]+)", txt, re.M)
        if not mt:
            continue
        tps = float(mt.group(1))
        mname = re.search(r"open(\d+)", os.path.basename(p))
        if not mname:
            continue
        pct = int(mname.group(1))
        rate = targets.get(pct)
        if rate is None and base:
            rate = base * pct / 100.0
        if not rate:
            continue
        ratio = tps / rate * 100.0
        worst = ratio if worst is None else min(worst, ratio)
    if worst is None:
        return None, "日志里缺 tps 行或目标速率（需记录 target_rate）"
    return round(worst, 1), "取最差一档"


def _recall(evdir, sp, steps, key):
    """召回率：取全部配置与轮次里的最小值，不取平均。"""
    files = _glob(evdir, sp["file"])
    if not files:
        return None, "未找到 %s" % sp["file"]
    field = "recall_at10" if "at10" in key else "recall_at50"
    vals = []
    for p in files:
        d = _load_json(p)
        if isinstance(d, list) and d:
            d = d[0]
        if not isinstance(d, dict):
            continue
        v = d.get(field)
        if v is None:
            v = d.get(field + "_pct")
        if isinstance(v, (int, float)):
            vals.append(float(v) * 100 if v <= 1.0 else float(v))
    if not vals:
        return None, "查询产物里没有 %s 字段" % field
    return round(min(vals), 2), "%d 份查询结果取最小" % len(vals)


def _hpcg_time(evdir, sp, steps, key):
    """HPCG 实际时长：取最短的那次——判据要求每次观测都够 1800 秒。"""
    files = _glob(evdir, sp["file"])
    if not files:
        return None, "未找到 %s" % sp["file"]
    times = []
    for p in files:
        txt = _read(p)
        for m in re.finditer(r"Total\s+Time\s*[=:]\s*([\d.]+)", txt, re.I):
            times.append(float(m.group(1)))
    if not times:
        return None, "HPCG 输出里没有 Total Time 行"
    return round(min(times), 1), "%d 次观测取最短" % len(times)


def _cgroup_high(evdir, sp, steps, key):
    """memory.events 的 high 计数：>0 即触顶。"""
    files = _glob(evdir, sp["file"])
    if not files:
        return None, "未找到 %s" % sp["file"]
    for p in files:
        m = re.search(r"^high\s+(\d+)", _read(p), re.M)
        if m:
            return int(m.group(1)) > 0, "high=%s" % m.group(1)
    return None, "memory.events 里没有 high 行"


def _epoch_delta(evdir, sp, steps, key):
    """共同连续时长：以 start/end 两个时间戳为准。"""
    files = _glob(evdir, sp["file"])
    if len(files) < 2:
        return None, "缺 start.epoch 或 end.epoch"
    vals = {}
    for p in files:
        name = os.path.basename(p)
        nums = _nums(_read(p))
        if nums:
            vals[name] = nums[0]
    start = vals.get("start.epoch")
    end = vals.get("end.epoch")
    if start is None or end is None:
        return None, "时间戳文件内容不可解析"
    delta = end - start
    if delta < 0:
        return None, "end 小于 start，时间戳异常（检查系统时间同步）"
    return round(delta, 1), "end - start"


def _summary_metrics(evdir, sp, steps, key):
    """从汇总脚本的 ##METRICS## 行取一个键。

    VEC-SEARCH-01 / HPC-LINPACK-01 / STOR-CTX-01 的汇总脚本（recall_summary、hpl_summary、median_cv）
    都把结果打在一行 `##METRICS##{json}` 上。三种脚本格式统一，所以只需要
    一个读取器；sp["field"] 指定取哪个键，取不到就报未取到，不填 0。

    「不填 0」这条很重要：0 是一个有意义的读数（吞吐为零），而「没测出来」
    不是。混在一起会让报告把失败写成性能极差。
    """
    files = _glob(evdir, sp.get("file") or "*.log")
    if not files:
        return None, "未找到 %s" % (sp.get("file") or "*.log")
    field = sp.get("field") or key
    best = None
    seen = 0
    for p in files:
        txt = _read(p)
        for line in txt.splitlines():
            if not line.startswith("##METRICS##"):
                continue
            try:
                d = json.loads(line[len("##METRICS##"):])
            except ValueError:
                continue
            seen += 1
            v = d.get(field)
            if isinstance(v, (int, float, bool)):
                # 多份汇总时取最差：数值型取 min（方向由 ROWS 决定，
                # 这里只保证「同一键多份时不被平均掉」），布尔取 False 优先
                if isinstance(v, bool):
                    best = (best is True) and v if best is not None else v
                else:
                    best = v if best is None else min(best, v)
    if best is None:
        return None, "%d 份汇总里没有 %s 字段" % (seen, field)
    return best, "取自 ##METRICS##（%d 份汇总）" % seen


def _summary_bool(evdir, sp, steps, key):
    """同上，但按布尔读（多份时任一 False 即 False）。"""
    files = _glob(evdir, sp.get("file") or "*.json")
    field = sp.get("field") or key
    vals = []
    for p in files:
        try:
            d = _load_json(p)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(d, dict) and isinstance(d.get(field), bool):
            vals.append(d[field])
    if not vals:
        return None, "没有 %s 字段" % field
    return all(vals), "%d 份取与" % len(vals)


READERS = {
    "summary_metrics": _summary_metrics,
    "summary_bool": _summary_bool,
    "thermal_pairs": _thermal,
    "thermal_kv": _thermal,
    "checkpoints": _checkpoints,
    "snapshot_elapsed": _snapshot_elapsed,
    "paired_p99": _paired_p99,
    "pgbench_arrival": _pgbench_arrival,
    "recall_json": _recall,
    "hpcg_time": _hpcg_time,
    "cgroup_high": _cgroup_high,
    "epoch_delta": _epoch_delta,
}


# ---------------------------------------------------------------- 对外接口
def extract(case, evdir, steps=None):
    """返回 {metrics, parse_note}。只填取到的键，取不到的写进 parse_note。"""
    cid = (case or {}).get("id")
    spec = contract.CONTRACT.get(cid) or {}
    if not spec:
        return {}

    metrics, notes = {}, []
    for key, sp in spec.items():
        fn = READERS.get(sp.get("kind"))
        if not fn:
            notes.append("%s：契约里的 kind「%s」没有对应读取函数" % (key, sp.get("kind")))
            continue
        try:
            val, note = fn(evdir, sp, steps or [], key)
        except Exception as exc:  # noqa: BLE001
            notes.append("%s：读取异常 %s" % (key, exc))
            continue
        if val is None:
            notes.append("%s：%s" % (key, note or "未取到"))
        else:
            metrics[key] = val
            if note:
                notes.append("%s：%s" % (key, note))

    out = {"metrics": metrics, "contract": True}
    if notes:
        out["parse_note"] = "；".join(notes)
    return out


def missing_kinds():
    """契约用到但没实现的 kind——自检用。"""
    return [k for k in contract.kinds() if k not in READERS]
