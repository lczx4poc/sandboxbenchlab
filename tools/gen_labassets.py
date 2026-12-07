# -*- coding: utf-8 -*-
"""gen_labassets.py — 从 catalog 生成「验证档实验资产」。

为什么从 catalog 生成，而不是手抄一份：
    STOR-BLOCK-01 的 24 配置在 catalog 里已经是结构化的（matrix.items），手抄一份
    迟早和用例对不上——命令按行号 `sed -n "${c}p"` 取值，行错一位就是
    用 A 配置的标签跑了 B 配置，产物看不出问题，结论是错的。
    APP-GRAPH-01 的 12 配置与图文件同理。

输出：
    cases/stor-block-01/matrix.txt          24 行（完整档）
    cases/stor-block-01/matrix.verify.txt   6 行（验证档，覆盖读写/顺序随机/混合/大块）
    data/graph/g*.sg               4 张合成图（GAP AdjacencyGraph 文本格式）
    cases/app-graph-01/matrix.txt          12 行（算法 / 规模 / 图文件）
    data/stor-algo-01/*.bin                小向量，供门禁做往返与校验
    cases/db-oltp-01/samples/q01..q20.sql + expected/*.out
    cases/db-oltp-01/rw.sql              pgbench 读写脚本（标准 tpcb-like）
    cases/mem-bandwidth-01/layouts.txt         20 行 CPU 绑定，另附内存节点绑定
"""
from __future__ import annotations

import io
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CAT = os.path.join(ROOT, "catalog", "cases_v3.json")
LAB = os.path.join(ROOT, "platform", "labassets")

# 完整档 24 条之外的那 3 条（22/23/24）带 after/runtime，字段仍按 rw/bs/iodepth 取。
# 验证档挑 6 条：随机读、随机写、顺序读、顺序写、混合读写、大块随机读。
VERIFY_PICK = ["STOR-BLOCK-01-06", "STOR-BLOCK-01-14", "STOR-BLOCK-01-19", "STOR-BLOCK-01-15", "STOR-BLOCK-01-16", "STOR-BLOCK-01-10"]

# 图规模：文本 .sg，规模按节点数取 2^k。完整档的真图在真机上，验证档用这 4 张。
GRAPH_SCALES = (10, 11, 12, 13)
GRAPH_DEG = 8


def _line(it):
    p = it.get("params") or {}
    return "\t".join([str(p.get("rw", "")), str(p.get("bs", "")), str(p.get("iodepth", ""))])


def _w(path, text):
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


# ---------------------------------------------------------------- STOR-BLOCK-01
def gen_io01(cat):
    case = next((c for c in cat["cases"] if c["id"] == "STOR-BLOCK-01"), None)
    if not case:
        raise SystemExit("catalog 里没有 STOR-BLOCK-01")
    items = (case.get("matrix") or {}).get("items") or []
    if len(items) != 24:
        raise SystemExit("STOR-BLOCK-01 配置条数不是 24（实际 %d），先核对用例再生成" % len(items))
    out = os.path.join(LAB, "cases", "stor-block-01")
    _w(os.path.join(out, "matrix.txt"), "".join(_line(it) + "\n" for it in items))
    by_id = {it["id"]: it for it in items}
    missing = [x for x in VERIFY_PICK if x not in by_id]
    if missing:
        raise SystemExit("验证档选取的配置不存在：%s" % "、".join(missing))
    _w(os.path.join(out, "matrix.verify.txt"),
       "".join(_line(by_id[cid]) + "\n" for cid in VERIFY_PICK))
    print("STOR-BLOCK-01  matrix.txt 24 行 / matrix.verify.txt %d 行" % len(VERIFY_PICK))


# ---------------------------------------------------------------- APP-GRAPH-01
def _write_sg(path, n, deg, seed):
    """写 GAP AdjacencyGraph 文本格式：结构可复现，同 seed 同图。"""
    rnd = random.Random(seed)
    out = ["AdjacencyGraph", str(n), str(n * deg)]
    edges = []
    for u in range(n):
        for _ in range(deg):
            edges.append(rnd.randrange(n))
    off = 0
    for u in range(n):
        out.append(str(off))
        off += deg
    out.append(str(off))
    out.extend(str(v) for v in edges)
    _w(path, "\n".join(out) + "\n")
    return n, n * deg


def gen_gr01():
    gdir = os.path.join(LAB, "data", "graph")
    rows = []
    for k in GRAPH_SCALES:
        n = 1 << k
        name = "g%d.sg" % k
        _write_sg(os.path.join(gdir, name), n, GRAPH_DEG, 20261201 + k)
        rows.append((k, name, n))
    # 12 行 = 4 张图 × 3 个算法；按「先覆盖三算法，再换图」排序，
    # 验证档只取前 4 行时三种算法都有，不会变成同一个算法跑四次。
    order = []
    for k, name, _n in rows:
        for algo in ("bfs", "pr", "spmv"):
            order.append("%s\t%d\t/opt/sandboxbenchlab/data/graph/%s" % (algo, k, name))
    _w(os.path.join(LAB, "cases", "app-graph-01", "matrix.txt"), "\n".join(order) + "\n")
    print("APP-GRAPH-01  %d 张图（%s）/ matrix.txt %d 行" % (
        len(rows), "、".join("%s=%d 节点" % (r[1], r[2]) for r in rows), len(order)))


# ---------------------------------------------------------------- STOR-ALGO-01
def gen_st01():
    d = os.path.join(LAB, "data", "stor-algo-01")
    if not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    # 可压缩：重复块。门禁拿它验 zstd/lz4 往返
    block = (b"sandboxbenchlab-stor-algo-01-pattern-" + bytes(range(32))) * 8
    with open(os.path.join(d, "pattern-4m.bin"), "wb") as f:
        f.write((block * ((4 << 20) // len(block) + 1))[:4 << 20])
    with open(os.path.join(d, "zeros-1m.bin"), "wb") as f:
        f.write(b"\x00" * (1 << 20))
    rnd = random.Random(20261201)
    with open(os.path.join(d, "mixed-2m.bin"), "wb") as f:
        half = bytes(rnd.getrandbits(8) for _ in range(1 << 20))
        f.write(half)
        f.write((block * ((1 << 20) // len(block) + 1))[:1 << 20])
    print("STOR-ALGO-01  3 个向量（4MiB 可压缩 / 1MiB 全零 / 2MiB 混合）")


# ---------------------------------------------------------------- DB-OLTP-01
# 20 条样本只查「与规模无关」的事实：表结构、约束、初始化后的不变量。
# 查 count(*) 全表会随 SF 变，验证档 -s 3 与完整档 -s 100 的期望值就不同，
# 一份 expected 不可能同时对上两档。
SQLS = [
    ("select count(*) from pgbench_accounts where aid=1;", "1"),
    ("select count(*) from pgbench_accounts where aid=0;", "0"),
    ("select count(*) from pgbench_accounts where abalance<>0;", "0"),
    ("select count(*) from pgbench_branches where bid=1;", "1"),
    ("select count(*) from pgbench_tellers where tid=1;", "1"),
    ("select count(*) from pgbench_history;", "0"),
    ("select relname from pg_class where relname='pgbench_accounts';", "pgbench_accounts"),
    ("select count(*) from pg_index where indrelid='pgbench_accounts'::regclass;", "1"),
    ("select count(*) from pg_constraint where conrelid='pgbench_branches'::regclass and contype='p';", "1"),
    ("select data_type from information_schema.columns where table_name='pgbench_accounts' and column_name='abalance';", "integer"),
    ("select count(*) from pgbench_accounts where aid=1 and bid>=1;", "1"),
    ("select count(*) from pgbench_accounts where aid=1 and abalance=0;", "1"),
    ("select count(*) from pgbench_tellers where tbalance<>0;", "0"),
    ("select count(*) from pgbench_branches where bbalance<>0;", "0"),
    ("select count(*) from pgbench_accounts a left join pgbench_branches b using(bid) where b.bid is null;", "0"),
    ("select count(*) from pgbench_tellers t left join pgbench_branches b using(bid) where b.bid is null;", "0"),
    ("select count(*) from pgbench_accounts where aid<1;", "0"),
    ("select count(*) from pgbench_tellers where tid<1;", "0"),
    ("select count(*) from pgbench_branches where bid<1;", "0"),
    ("select count(*) from pgbench_accounts where abalance is null;", "0"),
]

RW_SQL = """\\set aid random(1, 100000 * :scale)
\\set bid random(1, 1 * :scale)
\\set tid random(1, 10 * :scale)
\\set delta random(-5000, 5000)
BEGIN;
UPDATE pgbench_accounts SET abalance = abalance + :delta WHERE aid = :aid;
SELECT abalance FROM pgbench_accounts WHERE aid = :aid;
UPDATE pgbench_tellers SET tbalance = tbalance + :delta WHERE tid = :tid;
UPDATE pgbench_branches SET bbalance = bbalance + :delta WHERE bid = :bid;
INSERT INTO pgbench_history (tid, bid, aid, delta, mtime)
  VALUES (:tid, :bid, :aid, :delta, CURRENT_TIMESTAMP);
END;
"""


def gen_db02():
    base = os.path.join(LAB, "cases", "db-oltp-01")
    for i, (sql, exp) in enumerate(SQLS, 1):
        _w(os.path.join(base, "samples", "q%02d.sql" % i), sql + "\n")
        _w(os.path.join(base, "expected", "q%02d.sql.out" % i), exp + "\n")
    _w(os.path.join(base, "rw.sql"), RW_SQL)
    print("DB-OLTP-01  20 条样本 SQL + expected / rw.sql")


# ---------------------------------------------------------------- MEM-BANDWIDTH-01
def gen_mm01():
    # 20 种布局：单核绑定最稳，不依赖具体核数排布；内存节点在单节点机器上恒为 0
    ls = "\n".join(str(i % 16) for i in range(20)) + "\n"
    ms = "\n".join("0" for _ in range(20)) + "\n"
    _w(os.path.join(LAB, "cases", "mem-bandwidth-01", "layouts.txt"), ls)
    _w(os.path.join(LAB, "cases", "mem-bandwidth-01", "layout-mem.txt"), ms)
    print("MEM-BANDWIDTH-01  20 种布局（CPU 绑定 / 内存节点）")


def main():
    with io.open(CAT, encoding="utf-8") as f:
        cat = json.load(f)
    gen_io01(cat)
    gen_gr01()
    gen_st01()
    gen_db02()
    gen_mm01()
    print("输出根目录：%s" % LAB)
    return 0


if __name__ == "__main__":
    sys.exit(main())
