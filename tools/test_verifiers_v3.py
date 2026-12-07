#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_verifiers_v3.py — 26 条核验器的三态自测。

每条核验器至少验三件事：
  1. 证据齐全且合格 → True
  2. 证据齐全但不合格 → False，且 detail 里能指出是哪一份、哪一组
  3. 证据缺失 → None（不是 False，更不是 True）

第 3 条是这轮的重点。核验器最容易犯的错不是判错合格与否，而是「读不到就当通过」：
现场看报告一片 PASS，实际是解析器没找到文件。所以每条都必须验 None。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "platform"))

import verifiers_v3 as V  # noqa: E402

PASS = FAIL = 0
BAD = []


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        BAD.append("%s %s" % (name, extra))


def run(cid, check_id, files=None, baseline=None):
    """在临时目录里铺证据，跑一条核验器。"""
    d = tempfile.mkdtemp(prefix="vf-")
    try:
        for name, content in (files or {}).items():
            p = os.path.join(d, name)
            os.makedirs(os.path.dirname(p), exist_ok=True) if os.path.dirname(p) else None
            if isinstance(content, (dict, list)):
                content = json.dumps(content, ensure_ascii=False)
            with open(p, "w", encoding="utf-8") as f:
                f.write(content)
        ctx = V.Ctx(cid, {"id": check_id, "mode": "script"}, d, baseline or {})
        return V.get(cid, check_id)(ctx)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def sha(n, ch="a"):
    return ch * n


# ---------------------------------------------------------------- 逐条
def t_hw01():
    # SYS-HW-AUDIT-01 只采集、不判定：catalog 里没有 script 类判据，注册表里也不该有核验器。
    # 这里验的是「确实没挂核验器」——挂回去就等于又把工具限制当成被测对象的缺陷。
    check("SYS-HW-AUDIT-01 不挂核验器", V.get("SYS-HW-AUDIT-01", "identity") is None,
          str(V.get("SYS-HW-AUDIT-01", "identity")))


def t_cp03():
    same = "%s  zstd-j1-r1.bin\n%s  zstd-j352-r1.bin\n" % (sha(64), sha(64))
    r = run("CPU-BUILD-01", "artifact", {"artifacts.sha256": same})
    check("CPU-BUILD-01 全一致→True", r["ok"] is True, r["detail"])
    diff = "%s  a.bin\n%s  b.bin\n" % (sha(64, "a"), sha(64, "b"))
    r = run("CPU-BUILD-01", "artifact", {"artifacts.sha256": diff})
    check("CPU-BUILD-01 不一致无说明→False", r["ok"] is False, r["detail"])
    r = run("CPU-BUILD-01", "artifact", {"artifacts.sha256": diff}, {"equivalence_note": "仅时间戳字段不同"})
    check("CPU-BUILD-01 不一致有说明→True", r["ok"] is True, r["detail"])
    r = run("CPU-BUILD-01", "artifact", {})
    check("CPU-BUILD-01 缺产物→None", r["ok"] is None, r["detail"])


def t_mm01():
    f = {"stream-src.sha256": "%s  stream.c\n" % sha(64)}
    r = run("MEM-BANDWIDTH-01", "source", f, {"stream_src_sha256": sha(64)})
    check("MEM-BANDWIDTH-01 源码一致→True", r["ok"] is True, r["detail"])
    r = run("MEM-BANDWIDTH-01", "source", f, {"stream_src_sha256": sha(64, "b")})
    check("MEM-BANDWIDTH-01 源码不符→False", r["ok"] is False, r["detail"])
    r = run("MEM-BANDWIDTH-01", "source", f, {})
    check("MEM-BANDWIDTH-01 未登记→None", r["ok"] is None, r["detail"])

    log = "Array size = 1\nTotal memory required = 24576.0 MiB\n"
    r = run("MEM-BANDWIDTH-01", "ws", {"stream-L01-r1.log": log, "stream-L02-r1.log": log})
    check("MEM-BANDWIDTH-01 工作集 24G→True", r["ok"] is True, r["detail"])
    r = run("MEM-BANDWIDTH-01", "ws", {"stream-L01-r1.log": log.replace("24576", "12288")})
    check("MEM-BANDWIDTH-01 工作集非 24G→False", r["ok"] is False, r["detail"])
    r = run("MEM-BANDWIDTH-01", "ws", {"stream-L01-r1.log": log,
                           "stream-L02-r1.log": log.replace("24576", "16384")})
    check("MEM-BANDWIDTH-01 工作集浮动→False", r["ok"] is False and "浮动" in r["detail"], r["detail"])
    r = run("MEM-BANDWIDTH-01", "ws", {})
    check("MEM-BANDWIDTH-01 无日志→None", r["ok"] is None, r["detail"])


def t_mm04():
    body = "4096\n[always] madvise never\nHugePages_Total: 0\nHugepagesize: 2048 kB\n"
    r = run("MEM-ALLOC-01", "page", {"pagesize.txt": body})
    check("MEM-ALLOC-01 三项齐→True", r["ok"] is True, r["detail"])
    r = run("MEM-ALLOC-01", "page", {"pagesize.txt": "4096\nHugePages_Total: 0\n"})
    check("MEM-ALLOC-01 缺 THP→False", r["ok"] is False and "THP" in r["detail"], r["detail"])
    r = run("MEM-ALLOC-01", "page", {"pagesize.txt": body}, {"thp_state": "never"})
    check("MEM-ALLOC-01 THP 中途切换→False", r["ok"] is False and "切换" in r["detail"], r["detail"])
    r = run("MEM-ALLOC-01", "page", {})
    check("MEM-ALLOC-01 缺文件→None", r["ok"] is None, r["detail"])
    # batch 如实报出：判据从 human 改 script 之后，这三态必须都能判出来
    def _alloc(cfg, batch, r):
        return {"alloc-c%s-r%d.json" % (cfg, r): {
            "config": cfg, "batch": batch,
            "records": [{"config": cfg, "metric": "alloc_ns", "value": 1.0, "batch": batch}]}}
    f = {}
    for r in (1, 2, 3):
        f.update(_alloc("01", 200, r))
    rr = run("MEM-ALLOC-01", "n", f)
    check("MEM-ALLOC-01 batch 一致→True", rr["ok"] is True, rr["detail"])
    f2 = dict(f)
    # 顶层写 200、records 里写 100：产物自相矛盾
    f2["alloc-c02-r1.json"] = {"config": "02", "batch": 200, "records": [
        {"config": "02", "metric": "alloc_ns", "value": 1.0, "batch": 100}]}
    rr = run("MEM-ALLOC-01", "n", f2)
    check("MEM-ALLOC-01 顶层与 records 不一致→False",
          rr["ok"] is False and "不一致" in rr["detail"], rr["detail"])
    f3 = {}
    f3.update(_alloc("01", 200, 1)); f3.update(_alloc("01", 100, 2))
    rr = run("MEM-ALLOC-01", "n", f3)
    check("MEM-ALLOC-01 同配置各次 batch 不同→False",
          rr["ok"] is False and "batch 不同" in rr["detail"], rr["detail"])
    f4 = {}
    f4.update(_alloc("01", 200, 1))
    rr = run("MEM-ALLOC-01", "n", f4)
    check("MEM-ALLOC-01 全部配置只 1 次→False（样本不足不可用）",
          rr["ok"] is False and "不可用" in rr["detail"], rr["detail"])
    rr = run("MEM-ALLOC-01", "n", {})
    check("MEM-ALLOC-01 缺产物→None", rr["ok"] is None, rr["detail"])


def _fio(err=0, verr=0, io=1048576):
    return {"jobs": [{"error": err, "verify_errors": verr,
                      "read": {"io_bytes": io}, "write": {"io_bytes": io}}]}


def t_io01():
    files = {"smoke-%02d.json" % i: _fio() for i in range(1, 11)}
    r = run("STOR-BLOCK-01", "crc", files)
    check("STOR-BLOCK-01 10 项全过→True", r["ok"] is True, r["detail"])
    bad = dict(files)
    bad["smoke-03.json"] = _fio(verr=4)
    r = run("STOR-BLOCK-01", "crc", bad)
    check("STOR-BLOCK-01 校验错→False", r["ok"] is False and "smoke-03" in r["detail"], r["detail"])
    r = run("STOR-BLOCK-01", "crc", dict(files, **{"smoke-01.json": _fio(io=0)}))
    check("STOR-BLOCK-01 未真正落盘→False", r["ok"] is False and "无读写" in r["detail"], r["detail"])
    r = run("STOR-BLOCK-01", "crc", {"smoke-01.json": _fio()})
    check("STOR-BLOCK-01 只 1 份→None", r["ok"] is None, r["detail"])


def t_ag01():
    ok2 = {"steps_total": 10, "steps_matched": 10, "mismatches": []}
    r = run("SBX-TRAJ-01", "trace", {"cfg01-r1.json": ok2, "cfg01-r2.json": ok2})
    check("SBX-TRAJ-01 全一致→True", r["ok"] is True, r["detail"])
    r = run("SBX-TRAJ-01", "trace", {"cfg01-r1.json": ok2,
                              "cfg01-r2.json": {"steps_total": 10, "steps_matched": 8}})
    check("SBX-TRAJ-01 步数不符→False", r["ok"] is False, r["detail"])
    r = run("SBX-TRAJ-01", "trace", {"cfg01-r1.json": dict(ok2, mismatches=[{"step": 7}])})
    check("SBX-TRAJ-01 有 mismatch→False", r["ok"] is False and "7" in r["detail"], r["detail"])
    r = run("SBX-TRAJ-01", "trace", {"cfg01-r1.json": {"p99": 1}})
    check("SBX-TRAJ-01 缺字段→None", r["ok"] is None, r["detail"])


def t_ag02():
    six = {k: True for k in ("lifecycle", "isolation", "filesystem", "quota", "network", "snapshot")}
    r = run("SBX-RUNTIME-01", "func", {"cfg01-r1.json": {"booleans": six}})
    check("SBX-RUNTIME-01 六项全真→True", r["ok"] is True, r["detail"])
    r = run("SBX-RUNTIME-01", "func", {"cfg01-r1.json": {"booleans": dict(six, quota=False)}})
    check("SBX-RUNTIME-01 quota 假→False", r["ok"] is False and "配额" in r["detail"], r["detail"])
    five = {k: True for k in ("lifecycle", "isolation", "filesystem", "quota", "network")}
    r = run("SBX-RUNTIME-01", "func", {"cfg01-r1.json": {"booleans": five}})
    check("SBX-RUNTIME-01 缺快照且无 snapshot.txt→False", r["ok"] is False and "快照" in r["detail"], r["detail"])
    r = run("SBX-RUNTIME-01", "func", {"cfg01-r1.json": {"booleans": five},
                             "snapshot.txt": "checkpoint i=1 exit=0 elapsed_ms=900\n"})
    check("SBX-RUNTIME-01 快照取自 snapshot.txt→True", r["ok"] is True, r["detail"])
    r = run("SBX-RUNTIME-01", "func", {})
    check("SBX-RUNTIME-01 无产物→None", r["ok"] is None, r["detail"])


def t_ag03():
    four = {"passed": 70, "mismatch": 10, "identity_unverified": 12, "error": 8}
    r = run("SBX-CODETASK-01", "cls", {"classify.json": {"counts": four}})
    check("SBX-CODETASK-01 四类和 100→True", r["ok"] is True, r["detail"])
    r = run("SBX-CODETASK-01", "cls", {"classify.json": {"counts": dict(four, passed=69)}})
    check("SBX-CODETASK-01 和≠100→False", r["ok"] is False and "99" in r["detail"], r["detail"])
    r = run("SBX-CODETASK-01", "cls", {"classify.json": {"counts": {"passed": 70, "mismatch": 10,
                                                        "identity_unverified": 20}}})
    check("SBX-CODETASK-01 缺执行错误类→False", r["ok"] is False and "error" in r["detail"], r["detail"])
    r = run("SBX-CODETASK-01", "cls", {})
    check("SBX-CODETASK-01 缺文件→None", r["ok"] is None, r["detail"])


def t_rl01():
    r = run("SBX-RL-01", "reward", {"qualify.json": {"groups_total": 160, "groups_matched": 160}})
    check("SBX-RL-01 160 组一致→True", r["ok"] is True, r["detail"])
    r = run("SBX-RL-01", "reward", {"qualify.json": {"groups_total": 160, "groups_matched": 159}})
    check("SBX-RL-01 有组不一致→False", r["ok"] is False, r["detail"])
    r = run("SBX-RL-01", "reward", {"qualify.json": {"groups_total": 160, "groups_matched": 160,
                                                "mismatches": [{"id": "g7"}]}})
    check("SBX-RL-01 mismatch 列表→False", r["ok"] is False and "g7" in r["detail"], r["detail"])
    r = run("SBX-RL-01", "reward", {"qualify.json": {"groups_total": 160, "groups_matched": 160,
                                                "mismatches": []}})
    check("SBX-RL-01 空 mismatch→True", r["ok"] is True, r["detail"])
    r = run("SBX-RL-01", "reward", {"qualify.json": {}})
    check("SBX-RL-01 缺字段→None", r["ok"] is None, r["detail"])
    r = run("SBX-RL-01", "reward", {"qualify.json": {"groups_total": 60, "groups_matched": 60}})
    check("SBX-RL-01 组数不足 160→None", r["ok"] is None, r["detail"])


def t_db02():
    good = {"prep.txt": "prep1 OK\nprep_total=3 prep_fail=0\n",
            "smoke.txt": "smoke_total=20 smoke_fail=0\n",
            "samples.txt": "samples_total=20 samples_mismatch=0\n"}
    r = run("DB-OLTP-01", "gate", good)
    check("DB-OLTP-01 门禁全过→True", r["ok"] is True, r["detail"])
    r = run("DB-OLTP-01", "gate", dict(good, **{"smoke.txt": "smoke3 FAIL\nsmoke_total=20 smoke_fail=1\n"}))
    check("DB-OLTP-01 冒烟失败→False", r["ok"] is False and "冒烟" in r["detail"], r["detail"])
    r = run("DB-OLTP-01", "gate", dict(good, **{"samples.txt": "samples_total=19 samples_mismatch=0\n"}))
    check("DB-OLTP-01 样本不足 20→None", r["ok"] is None, r["detail"])
    r = run("DB-OLTP-01", "gate", {"prep.txt": good["prep.txt"]})
    check("DB-OLTP-01 缺冒烟记录→None", r["ok"] is None and "smoke.txt" in r["detail"], r["detail"])


def t_kv01():
    csv = "config,run,json_ops,hdr_samples,match\n01,1,1000,1000,1\n02,1,900,890,0\n"
    r = run("DB-KV-01", "count", {"count-check.csv": csv})
    check("DB-KV-01 有一致性不符→False", r["ok"] is False and "02" in r["detail"], r["detail"])
    okcsv = "config,run,json_ops,hdr_samples,match\n01,1,1000,1000,1\n02,1,900,900,1\n"
    r = run("DB-KV-01", "count", {"count-check.csv": okcsv})
    check("DB-KV-01 全一致→True", r["ok"] is True, r["detail"])
    nocsv = "config,run,json_ops,hdr_samples,match\n01,1,1000,1000,1\n"
    r = run("DB-KV-01", "count", {})
    check("DB-KV-01 无汇总无 JSON→None", r["ok"] is None, r["detail"])
    r = run("DB-KV-01", "count", {"count-check.csv": "config,ops\n01,100\n"})
    check("DB-KV-01 表头不成对→None", r["ok"] is None, r["detail"])


def t_ai01():
    tol = {"mrr_tol": 0.01, "ndcg_tol": 0.01}
    q = "metric,fp32,quant\nmrr,0.500,0.497\nndcg,0.700,0.697\n"
    r = run("VEC-EMBED-01", "mrr", {"quality.csv": q}, tol)
    check("VEC-EMBED-01 跌幅在容差内→True", r["ok"] is True, r["detail"])
    badq = "metric,fp32,quant\nmrr,0.500,0.450\nndcg,0.700,0.697\n"
    r = run("VEC-EMBED-01", "mrr", {"quality.csv": badq}, tol)
    check("VEC-EMBED-01 MRR 超容差→False", r["ok"] is False and "MRR" in r["detail"], r["detail"])
    r = run("VEC-EMBED-01", "mrr", {"quality.csv": q}, {})
    check("VEC-EMBED-01 未设容差→None", r["ok"] is None and "容差" in r["detail"], r["detail"])
    r = run("VEC-EMBED-01", "mrr", {})
    check("VEC-EMBED-01 缺 quality.csv→None", r["ok"] is None, r["detail"])


def t_st01():
    r = run("STOR-ALGO-01", "correct", {"gate.json": {"passed": 25, "total": 25}})
    check("STOR-ALGO-01 25/25→True", r["ok"] is True, r["detail"])
    r = run("STOR-ALGO-01", "correct", {"gate.json": {"items": [{"id": i, "ok": i != 7} for i in range(25)]}})
    check("STOR-ALGO-01 有一项不一致→False", r["ok"] is False and "7" in r["detail"], r["detail"])
    r = run("STOR-ALGO-01", "correct", {"gate.json": {"passed": 20, "total": 20}})
    check("STOR-ALGO-01 门禁项不足 25→None", r["ok"] is None, r["detail"])
    r = run("STOR-ALGO-01", "correct", {})
    check("STOR-ALGO-01 缺 gate.json→None", r["ok"] is None, r["detail"])


def t_ct01():
    r = run("STOR-CTX-01", "consist", {"consistency.json": {"keys_checked": 5000, "mismatches": []}})
    check("STOR-CTX-01 一致→True", r["ok"] is True, r["detail"])
    r = run("STOR-CTX-01", "consist", {"consistency.json": {"keys_checked": 5000,
                                                     "mismatched_keys": ["k1", "k2"]}})
    check("STOR-CTX-01 有分歧键→False", r["ok"] is False and "k1" in r["detail"], r["detail"])
    r = run("STOR-CTX-01", "consist", {"consistency.json": {"mismatches": []}})
    check("STOR-CTX-01 缺核验键数→None", r["ok"] is None, r["detail"])
    r = run("STOR-CTX-01", "consist", {"consistency.json": {"keys_checked": 0}})
    check("STOR-CTX-01 核验 0 键→None", r["ok"] is None, r["detail"])


def t_hp01():
    f = {"hpl-src.sha256": "%s\nARCH = x86_64\n-DFP64\n" % sha(64)}
    r = run("HPC-LINPACK-01", "src", f, {"hpl_src_sha256": sha(64), "hpl_make_required": ["-DFP64"]})
    check("HPC-LINPACK-01 源码与编译项一致→True", r["ok"] is True, r["detail"])
    r = run("HPC-LINPACK-01", "src", f, {"hpl_src_sha256": sha(64), "hpl_make_required": ["-DFP64", "-DHPL_FAST"]})
    check("HPC-LINPACK-01 缺编译项→False", r["ok"] is False and "HPL_FAST" in r["detail"], r["detail"])
    r = run("HPC-LINPACK-01", "src", f, {"hpl_src_sha256": sha(64, "c")})
    check("HPC-LINPACK-01 源码不符→False", r["ok"] is False, r["detail"])
    r = run("HPC-LINPACK-01", "src", f, {})
    check("HPC-LINPACK-01 未登记→None", r["ok"] is None, r["detail"])

    out = "Max abs residual = 0.00e+00 ...... PASSED\n"
    files = {"hpl-openblas-8192-%d.out" % i: out for i in range(1, 21)}
    r = run("HPC-LINPACK-01", "res", files)
    check("HPC-LINPACK-01 20/20 残差→True", r["ok"] is True, r["detail"])
    bad = dict(files)
    bad["hpl-openblas-8192-5.out"] = "...... FAILED\n"
    r = run("HPC-LINPACK-01", "res", bad)
    check("HPC-LINPACK-01 有 FAILED→False", r["ok"] is False and "openblas" in r["detail"], r["detail"])
    r = run("HPC-LINPACK-01", "res", {"hpl-openblas-8192-%d.out" % i: out for i in range(1, 11)})
    check("HPC-LINPACK-01 仅 10 份→None", r["ok"] is None and "20" in r["detail"], r["detail"])
    r = run("HPC-LINPACK-01", "res", {})
    check("HPC-LINPACK-01 缺输出→None", r["ok"] is None, r["detail"])


def t_gr01():
    refs = {"bfs-g01": sha(64, "a"), "pr-g01": sha(64, "b")}
    st = "bfs g01 rc=0 sha=%s\npr g01 rc=0 sha=%s\n" % (sha(64, "a"), sha(64, "b"))
    r = run("APP-GRAPH-01", "correct", {"qual-status.txt": st}, {"graph_qual_refs": refs})
    check("APP-GRAPH-01 与参考哈希一致→True", r["ok"] is True, r["detail"])
    r = run("APP-GRAPH-01", "correct", {"qual-status.txt": st},
            {"graph_qual_refs": {"bfs-g01": sha(64, "e")}})
    check("APP-GRAPH-01 与参考不符→False", r["ok"] is False and "bfs-g01" in r["detail"], r["detail"])
    r = run("APP-GRAPH-01", "correct", {"qual-status.txt": "bfs g01 rc=2 sha=%s\n" % sha(64, "a")}, {})
    check("APP-GRAPH-01 执行失败→False", r["ok"] is False and "rc=2" in r["detail"], r["detail"])
    r = run("APP-GRAPH-01", "correct", {"qual-status.txt": "bfs g01 rc=0 sha=%s\n" % sha(64, "a")}, {})
    check("APP-GRAPH-01 只有 rc 无证书→None", r["ok"] is None and "正确" in r["detail"], r["detail"])
    r = run("APP-GRAPH-01", "correct", {}, {})
    check("APP-GRAPH-01 无任何证据→None", r["ok"] is None, r["detail"])


def t_fn01():
    files = {"qual-etl-%02d.json" % i: {"verified": True} for i in range(1, 21)}
    files.update({"qual-backtest-%02d.json" % i: {"verified": True} for i in range(1, 21)})
    files.update({"qual-mc-%02d.json" % i: {"verified": True} for i in range(1, 21)})
    r = run("APP-FIN-01", "value", files)
    check("APP-FIN-01 60 组一致→True", r["ok"] is True, r["detail"])
    bad = dict(files)
    bad["qual-etl-07.json"] = {"verified": False}
    r = run("APP-FIN-01", "value", bad)
    check("APP-FIN-01 有一组不一致→False", r["ok"] is False and "07" in r["detail"], r["detail"])
    r = run("APP-FIN-01", "value", dict(list(files.items())[:30]))
    check("APP-FIN-01 仅 30 组→None", r["ok"] is None, r["detail"])
    r = run("APP-FIN-01", "value", {"qual-etl-01.json": {}})
    check("APP-FIN-01 缺 verified 字段→None", r["ok"] is None, r["detail"])


def t_ed01():
    files = {"qual-out-g%02d-%s.txt" % (g, d): "MATCH\n"
             for g in range(1, 21) for d in ("a", "b", "c")}
    r = run("APP-EDA-01", "fir", files)
    check("APP-EDA-01 60 组一致→True", r["ok"] is True, r["detail"])
    bad = dict(files)
    bad["qual-out-g03-b.txt"] = "MISMATCH at sample 12\n"
    r = run("APP-EDA-01", "fir", bad)
    check("APP-EDA-01 有 MISMATCH→False 且指名产物", r["ok"] is False and "g03" in r["detail"], r["detail"])
    r = run("APP-EDA-01", "fir", dict(list(files.items())[:30]))
    check("APP-EDA-01 仅 30 组→None", r["ok"] is None, r["detail"])
    r = run("APP-EDA-01", "fir", {})
    check("APP-EDA-01 缺产物→None", r["ok"] is None, r["detail"])


def t_re01():
    h = "".join("%d temp=68000 ecc=0\n" % i for i in range(1, 101))
    r = run("REL-SOAK-01", "health", {"health.log": h, "dmesg-tail.log": "nothing\n"})
    check("REL-SOAK-01 健康→True", r["ok"] is True, r["detail"])
    hh = h + "999 temp=68000 ecc=2\n"
    r = run("REL-SOAK-01", "health", {"health.log": hh})
    check("REL-SOAK-01 新增 ECC→False", r["ok"] is False and "ECC" in r["detail"], r["detail"])
    r = run("REL-SOAK-01", "health", {"health.log": h, "dmesg-tail.log": "Kernel panic - not syncing\n"})
    check("REL-SOAK-01 内核崩溃→False", r["ok"] is False and "内核" in r["detail"], r["detail"])
    r = run("REL-SOAK-01", "health", {})
    check("REL-SOAK-01 缺 health.log→None", r["ok"] is None, r["detail"])

    r = run("REL-SOAK-01", "verify", {"verify.json": {"ok": True, "indexes_checked": 4096,
                                               "indexes_failed": 0}})
    check("REL-SOAK-01 校验一致→True", r["ok"] is True, r["detail"])
    r = run("REL-SOAK-01", "verify", {"verify.json": {"ok": False, "indexes_checked": 4096,
                                               "mismatches": ["i1"]}})
    check("REL-SOAK-01 校验不一致→False", r["ok"] is False and "不一致" in r["detail"], r["detail"])
    r = run("REL-SOAK-01", "verify", {"verify.json": {"ok": True}})
    check("REL-SOAK-01 缺索引核验数→None", r["ok"] is None, r["detail"])
    r = run("REL-SOAK-01", "verify", {})
    check("REL-SOAK-01 缺 verify.json→None", r["ok"] is None, r["detail"])


def t_re02():
    files = {"cfg%02d-r%d.json" % (c, r): {"lost": 0, "corrupted": 0}
             for c in range(1, 9) for r in range(1, 6)}
    r = run("REL-FAULT-01", "loss", files)
    check("REL-FAULT-01 零丢失→True", r["ok"] is True, r["detail"])
    bad = dict(files)
    bad["cfg03-r2.json"] = {"lost": 2, "corrupted": 0}
    r = run("REL-FAULT-01", "loss", bad)
    check("REL-FAULT-01 有丢失→False", r["ok"] is False and "丢失 2" in r["detail"], r["detail"])
    r = run("REL-FAULT-01", "loss", dict(list(files.items())[:20]))
    check("REL-FAULT-01 仅 20 组→None", r["ok"] is None, r["detail"])
    r = run("REL-FAULT-01", "loss", {"cfg01-r1.json": {"ok": True}})
    check("REL-FAULT-01 缺 lost 字段→None", r["ok"] is None, r["detail"])


def t_registry():
    import json as _j
    cat = _j.load(open(os.path.join(ROOT, "catalog", "cases_v3.json"), encoding="utf-8"))
    want = [(c["id"], chk["id"]) for c in cat["cases"]
            for chk in (c.get("judge") or {}).get("checks") or []
            if chk.get("mode") == "script"]
    # 条数从 catalog 现取，不写字面量：新增/删除一条 script 判据时这里不该再手改数字。
    check("注册表条数与 catalog 一致（%d 条）" % len(want),
          len(V.VERIFIERS) == len(want), str(len(V.VERIFIERS)))
    miss = [k for k in want if k not in V.VERIFIERS]
    check("script 门禁全有核验器", not miss, str(miss))
    extra = [k for k in V.VERIFIERS if k not in want]
    check("注册表无多余条目", not extra, str(extra))


def main():
    for fn in (t_registry, t_hw01, t_cp03, t_mm01, t_mm04, t_io01, t_ag01, t_ag02,
               t_ag03, t_rl01, t_db02, t_kv01, t_ai01, t_st01, t_ct01, t_hp01,
               t_gr01, t_fn01, t_ed01, t_re01, t_re02):
        print("== %s" % fn.__name__)
        fn()
    print()
    print("通过 %d，失败 %d" % (PASS, FAIL))
    if BAD:
        print("失败项：")
        for b in BAD:
            print("  - %s" % b)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
