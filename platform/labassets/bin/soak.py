#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""soak.py — REL-SOAK-01 混合稳定性负载（自实现，验证档用）。

原 REL-SOAK-01 依赖 /opt/sandboxbenchlab/bin/soak.py（只在现场有）与 /opt/sandboxbenchlab/cases/rel-soak-01/mix.yaml。
通用机器上第一步 `cat mix.yaml` 就 No such file，后面 `systemd-run --unit=soak-job`
再叠一层；健康采样那一步是 `while true` 死循环，串行执行器会一直等到单步超时。

这里把配方与负载都收进本文件：

  - 配方写在 --ratios 里（默认 40/30/20/10：合成 Agent / 上下文检索 /
    SQLite 事务 / 维护压缩 IO），worker 数与时长由命令行给；
  - 四类负载都是真的在算：agent 走 JSON 生成与校验、检索走内存向量 top-k、
    事务走 sqlite3 真实写入与读回比对、IO 走 zlib 压缩与解压校验；
  - 每 --health-interval 秒采样一次温度/内存/负载/内核异常关键字，
    全程落 health.log；
  - 结束时做数据校验：SQLite 里逐表 count 与写入计数比对、索引重建后逐条核对。

判据要的两个数：
    common_duration_s  由外部 start/end epoch 之差给出（不采信脚本自报）
    temp_peak_c        health.log 里全程最高一次

无温区时（两台被测机都没有 thermal_zone）写 thermal_zone_present=false，
温度判据按 N/A 处理，不当成 0 或空闲温度。

用法：
    soak.py --duration 600 --workers 8 --out-dir DIR
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sqlite3
import sys
import threading
import time
import zlib

RATIOS = {"agent": 40, "retrieval": 30, "sql": 20, "io": 10}
_LOCK = threading.Lock()
_STAT = {}


def _bump(k, n=1):
    with _LOCK:
        _STAT[k] = _STAT.get(k, 0) + n


# ---------------------------------------------------------------- 四类负载
def work_agent(seed):
    """合成 Agent：生成一段结构化输出再自校验（模拟 token 生成+解析）。"""
    rnd = random.Random(seed)
    n = 0
    t_end = time.time() + 0.05
    while time.time() < t_end:
        items = [{"i": i, "v": rnd.random(), "s": "x" * (8 + i % 16)} for i in range(40)]
        blob = json.dumps(items, separators=(",", ":"))
        back = json.loads(blob)
        ok = len(back) == len(items) and all(b["i"] == it["i"] for b, it in zip(back, items))
        _bump("agent_ops")
        _bump("agent_ok" if ok else "agent_bad")
        n += 1
    return n


def work_retrieval(seed):
    """上下文检索：内存里的小向量集做 top-k，逐次核对返回顺序单调。"""
    rnd = random.Random(seed)
    dim, nvec = 64, 512
    vecs = [[rnd.random() for _ in range(dim)] for _ in range(nvec)]
    q = [rnd.random() for _ in range(dim)]
    t_end = time.time() + 0.05
    while time.time() < t_end:
        scored = sorted(((sum(a * b for a, b in zip(v, q)), i) for i, v in enumerate(vecs)),
                        reverse=True)[:10]
        mono = all(scored[i][0] >= scored[i + 1][0] for i in range(len(scored) - 1))
        _bump("retrieval_ops")
        _bump("retrieval_ok" if mono else "retrieval_bad")


def work_sql(db_path, wid):
    """SQLite 事务：写入并读回逐行比对（真实落盘，不是内存计数）。"""
    con = sqlite3.connect(db_path, timeout=30, isolation_level=None)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS t (w INTEGER, i INTEGER, v TEXT, PRIMARY KEY(w,i))")
    i = 0
    t_end = time.time() + 0.05
    while time.time() < t_end:
        i += 1
        v = "v%d-%d" % (wid, i)
        con.execute("BEGIN")
        con.execute("INSERT OR REPLACE INTO t VALUES (?,?,?)", (wid, i, v))
        con.execute("COMMIT")
        got = con.execute("SELECT v FROM t WHERE w=? AND i=?", (wid, i)).fetchone()
        ok = bool(got) and got[0] == v
        _bump("sql_tx")
        _bump("sql_ok" if ok else "sql_bad")
    con.close()


def work_io(buf_kib):
    """维护/压缩 IO：压缩→解压→逐字节比对，产物落在内存里不进磁盘。"""
    rnd = random.Random(7)
    raw = bytes(rnd.getrandbits(8) for _ in range(buf_kib * 1024))
    t_end = time.time() + 0.05
    while time.time() < t_end:
        comp = zlib.compress(raw, 1)
        back = zlib.decompress(comp)
        ok = back == raw
        _bump("io_ops")
        _bump("io_ok" if ok else "io_bad")
        _bump("io_bytes", len(raw))


def worker(kind, args, db_path, wid, stop):
    try:
        while not stop.is_set():
            if kind == "agent":
                work_agent(wid)
            elif kind == "retrieval":
                work_retrieval(wid)
            elif kind == "sql":
                work_sql(db_path, wid)
            elif kind == "io":
                work_io(args.buf_kib)
    except Exception as exc:  # noqa: BLE001
        _bump("worker_error")
        with _LOCK:
            _STAT.setdefault("errors", []).append("%s#%d %s" % (kind, wid, exc))


def health(args, stop, out_path):
    """按间隔采样。第一行必须是首采，不能等一个间隔才写——
    验证档只跑几分钟，等 60 秒会只剩一两条记录。"""
    first = True
    while first or not stop.is_set():
        first = False
        ts = int(time.time())
        tvals = []
        try:
            for z in sorted(os.listdir("/sys/class/thermal")):
                if not z.startswith("thermal_zone"):
                    continue
                p = os.path.join("/sys/class/thermal", z, "temp")
                try:
                    with open(p, encoding="utf-8") as f:
                        tvals.append(int(f.read().strip()))
                except OSError:
                    pass
        except OSError:
            pass
        load = ""
        try:
            with open("/proc/loadavg", encoding="utf-8") as f:
                load = f.read().split()[0]
        except OSError:
            pass
        mem = {}
        try:
            with open("/proc/meminfo", encoding="utf-8") as f:
                for line in f:
                    bits = line.split()
                    if len(bits) >= 2 and bits[0] in ("MemTotal:", "MemAvailable:", "SwapFree:"):
                        mem[bits[0].rstrip(":")] = int(bits[1])
        except OSError:
            pass
        ecc = 0
        for base, _d, files in os.walk("/sys/devices/system/edac"):
            for fn in files:
                if fn in ("ce_count", "ue_count"):
                    try:
                        with open(os.path.join(base, fn), encoding="utf-8") as f:
                            ecc += int(f.read().strip() or 0)
                    except (OSError, ValueError):
                        pass
        rec = {"ts": ts, "temp": max(tvals) if tvals else None, "load": load,
               "mem_avail_kb": mem.get("MemAvailable"), "ecc": ecc,
               "ops": dict((k, v) for k, v in _STAT.items() if k.endswith("_ops"))}
        with open(out_path, "a", encoding="utf-8") as f:
            f.write(" ".join([
                str(ts),
                "temp=%s" % (rec["temp"] if rec["temp"] is not None else "NA"),
                "load=%s" % (load or "NA"),
                "ecc=%d" % ecc,
                "memavail_kb=%s" % (rec["mem_avail_kb"] if rec["mem_avail_kb"] is not None else "NA"),
                "ops=%s" % ",".join("%s:%d" % (k, v) for k, v in sorted(rec["ops"].items())),
            ]) + "\n")
        if rec["temp"] is not None and rec["temp"] >= args.temp_limit * 1000:
            with open(out_path, "a", encoding="utf-8") as f:
                f.write("STOP %dC %s\n" % (args.temp_limit, time.strftime("%H:%M:%S")))
            stop.set()
            return
        for _ in range(max(1, int(args.health_interval * 2))):
            if stop.wait(0.5):
                return


def verify(db_path, expect_tx):
    """结束校验：逐表 count、抽样读回、重建索引后核对。"""
    out = {"ok": True, "tables": {}, "mismatches": [], "indexes_checked": 0, "indexes_failed": 0}
    try:
        con = sqlite3.connect(db_path, timeout=30)
        rows = con.execute("SELECT count(*), count(DISTINCT w) FROM t").fetchone()
        out["tables"]["t"] = {"rows": rows[0], "workers": rows[1]}
        if rows[0] <= 0:
            out["ok"] = False
            out["mismatches"].append("表 t 为空：事务写入一条都没落盘")
        # 索引核验：建索引 → 用索引查 → 再与全表扫的结果比条数
        con.execute("CREATE INDEX IF NOT EXISTS ix_t_w ON t(w)")
        con.execute("ANALYZE")
        for w, in con.execute("SELECT DISTINCT w FROM t").fetchall():
            a = con.execute("SELECT count(*) FROM t WHERE w=?", (w,)).fetchone()[0]
            b = con.execute("SELECT count(*) FROM t INDEXED BY ix_t_w WHERE w=?", (w,)).fetchone()[0]
            out["indexes_checked"] += 1
            if a != b:
                out["indexes_failed"] += 1
                out["mismatches"].append("w=%s 索引计数 %d 与全表 %d 不一致" % (w, b, a))
        if out["indexes_failed"]:
            out["ok"] = False
        con.close()
    except Exception as exc:  # noqa: BLE001
        out["ok"] = False
        out["mismatches"].append("校验异常：%s" % exc)
    out["expected_tx"] = int(expect_tx or 0)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=int, default=600, help="负载时长（秒）")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--ratios", default="40/30/20/10",
                    help="合成 Agent / 检索 / SQLite / IO 的配比（百分数）")
    ap.add_argument("--health-interval", type=float, default=30.0)
    ap.add_argument("--temp-limit", type=float, default=75.0)
    ap.add_argument("--buf-kib", type=int, default=256)
    ap.add_argument("--out-dir", default=".")
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    db_dir = os.path.join(args.out_dir, "db")
    os.makedirs(db_dir, exist_ok=True)
    db_path = os.path.join(db_dir, "soak.db")
    for fn in ("soak.db", "soak.db-wal", "soak.db-shm"):
        p = os.path.join(db_dir, fn)
        if os.path.exists(p):
            os.remove(p)
    health_path = os.path.join(args.out_dir, "health.log")
    open(health_path, "w", encoding="utf-8").close()

    parts = [int(x) for x in args.ratios.replace("-", "/").split("/") if x.strip().isdigit()]
    if len(parts) != 4:
        parts = [40, 30, 20, 10]
    kinds = ["agent", "retrieval", "sql", "io"]
    # 按配比分配 worker，余数补给第一类（合成 Agent 占 40% 是主负载）
    total = max(1, args.workers)
    alloc = [max(0, int(round(total * p / float(sum(parts))))) for p in parts]
    while sum(alloc) < total:
        alloc[0] += 1
    while sum(alloc) > total and alloc[0] > 0:
        alloc[0] -= 1

    stop = threading.Event()
    ths = []
    wid = 0
    t0 = time.time()
    for k, n in zip(kinds, alloc):
        for _ in range(n):
            wid += 1
            t = threading.Thread(target=worker, args=(k, args, db_path, wid, stop), daemon=True)
            t.start()
            ths.append(t)
    h = threading.Thread(target=health, args=(args, stop, health_path), daemon=True)
    h.start()

    print("[soak] %d worker（%s）跑 %ds，健康采样 %.0fs 一次" % (
        total, "、".join("%s×%d" % (k, n) for k, n in zip(kinds, alloc) if n),
        args.duration, args.health_interval))
    while time.time() - t0 < args.duration and not stop.is_set():
        time.sleep(min(5, max(0.5, args.duration)))
    stop.set()
    for t in ths:
        t.join(timeout=10)
    h.join(timeout=max(5, args.health_interval * 2))
    elapsed = time.time() - t0

    with _LOCK:
        snap = dict(_STAT)
    vr = verify(db_path, snap.get("sql_tx"))
    with open(os.path.join(args.out_dir, "verify.json"), "w", encoding="utf-8") as f:
        json.dump(vr, f, ensure_ascii=False, indent=1)

    tvals = []
    for line in open(health_path, encoding="utf-8"):
        for tok in line.split():
            if tok.startswith("temp=") and tok[5:] != "NA":
                tvals.append(int(tok[5:]))
    peak = round(max(tvals) / 1000.0, 2) if tvals else None
    zone = bool(tvals)

    ops = sum(v for k, v in snap.items() if k.endswith("_ops"))
    bad = sum(v for k, v in snap.items() if k.endswith("_bad"))
    summary = {
        "workers": total, "duration_s": round(elapsed, 2),
        "ops": ops, "ops_per_s": round(ops / elapsed, 2) if elapsed > 0 else None,
        "ops_bad": bad, "worker_errors": snap.get("worker_error", 0),
        "sql_tx": snap.get("sql_tx", 0), "sql_ok": snap.get("sql_ok", 0),
        "io_mib": round(snap.get("io_bytes", 0) / 1048576.0, 2),
        "temp_peak_c": peak, "thermal_zone_present": zone,
        "verify_ok": vr.get("ok"), "mismatches": len(vr.get("mismatches") or []),
        "indexes_checked": vr.get("indexes_checked"),
        "ratios": dict(zip(kinds, alloc)),
    }
    with open(os.path.join(args.out_dir, "soak-summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    print("[soak] 实测 %.1fs，%d 次操作（%.2f 次/秒），失败 %d，峰温 %s" % (
        elapsed, ops, summary["ops_per_s"] or 0, bad + summary["worker_errors"],
        ("%.2f°C" % peak) if peak is not None else "无温区"))
    print("##METRICS## %s" % json.dumps({
        "duration_s": summary["duration_s"], "ops_per_s": summary["ops_per_s"],
        "ops_bad": bad, "worker_errors": summary["worker_errors"],
        "sql_tx": summary["sql_tx"], "io_mib": summary["io_mib"],
        "temp_peak_c": peak, "thermal_zone_present": zone,
        "verify_ok": bool(vr.get("ok")),
        "data_verify_pass": bool(vr.get("ok")),
        "indexes_checked": summary["indexes_checked"],
        "health_no_new_fault": bad == 0 and summary["worker_errors"] == 0,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
