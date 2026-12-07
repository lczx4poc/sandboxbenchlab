# -*- coding: utf-8 -*-
"""22 项「只给数量、没给清单」的配置矩阵补齐。

原则：
1. 每条配置都带 basis，说明它是怎么来的：
       tool    —— 工具自身的标准参数轴（如 fio 的 rw/bs/iodepth、memtier 的 ratio/pipeline）
       method  —— 通用基准方法（如队列深度曲线、块大小扫描、饱和点定位）
       scheme  —— 本方案设定（自研负载没有公开工具，按业务形态设计）
2. 所有条目 derived=True，表示不是客户依据里的原文，开测前须逐项确认。
3. 每项的条数必须与方案里写的数字一致，构建时强校验，不一致直接报错。
"""
from __future__ import annotations

SIZES_8 = ["64KiB", "256KiB", "1MiB", "4MiB", "16MiB", "64MiB", "256MiB", "1GiB"]

EXPECT = {
    "MEM-BANDWIDTH-01": 20, "MEM-LATENCY-01": 180, "MEM-NUMA-01": 16, "MEM-ALLOC-01": 36, "STOR-BLOCK-01": 24,
    "SBX-TRAJ-01": 12, "SBX-RUNTIME-01": 54, "SBX-CODETASK-01": 47, "SBX-RL-01": 8,
    "DB-OLTP-01": 19, "DB-KV-01": 57, "DB-MQ-01": 9, "VEC-EMBED-01": 24,
    "STOR-ALGO-01": 96, "STOR-OBJ-01": 4, "STOR-CTX-01": 24, "APP-GRAPH-01": 12,
    "APP-MEDIA-01": 44, "APP-FIN-01": 6, "APP-EDA-01": 20, "APP-ORCH-01": 7, "REL-FAULT-01": 8,
}


def _i(cid, n, label, params, basis, repeats=None):
    d = {"id": "%s-%02d" % (cid, n), "label": label, "params": params,
         "basis": basis, "derived": True}
    if repeats is not None:
        d["repeats"] = repeats
    return d


# ---------------------------------------------------------------- MM 内存
def memBandwidth01():
    """STREAM 20 种布局 = 5 种线程/节点绑定 × 4 种页与透明大页状态。
    布局差异主要落在「数据落在哪个 NUMA、页表多大」两件事上，四算子全跑。"""
    binds = [
        ("全核均匀绑核", {"bind": "0-175", "node": "interleave"}),
        ("每 NUMA 内均衡", {"bind": "per-numa", "node": "local"}),
        ("仅 NUMA0", {"bind": "numa0", "node": "0"}),
        ("跨节点交错", {"bind": "0-175", "node": "interleave=all"}),
        ("单核单线程", {"bind": "0", "node": "0"}),
    ]
    pages = [
        ("4KiB + THP never", {"page": "4KiB", "thp": "never"}),
        ("4KiB + THP always", {"page": "4KiB", "thp": "always"}),
        ("2MiB 显式大页", {"page": "2MiB", "thp": "hugepage"}),
        ("1GiB 显式大页", {"page": "1GiB", "thp": "hugepage"}),
    ]
    out, n = [], 0
    for bl, bp in binds:
        for pl, pp in pages:
            n += 1
            p = dict(bp); p.update(pp); p["working_set"] = "24GiB"; p["ops"] = "copy,scale,add,triad"
            out.append(_i("MEM-BANDWIDTH-01", n, "%s / %s" % (bl, pl), p, "method"))
    return out


def memLatency01():
    """指针追踪 180 组 = 15 档链长 × 6 档工作集 × 2 档 MLP。
    链长跨 L1/L2/L3/内存四级；MLP 4 与 16 对应有依赖与多路并行两种访问形态。"""
    chains = [1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 4096, 16384, 65536, 262144]
    wss = [("32KiB", "L1"), ("1MiB", "L2"), ("32MiB", "L3"),
           ("512MiB", "DRAM-local"), ("8GiB", "DRAM-local"), ("64GiB", "DRAM-cross")]
    out, n = [], 0
    for c in chains:
        for ws, tier in wss:
            for mlp in (4, 16):
                n += 1
                out.append(_i("MEM-LATENCY-01", n, "链长 %d / %s / MLP %d" % (c, ws, mlp),
                              {"chain": c, "working_set": ws, "tier": tier, "mlp": mlp},
                              "method"))
    return out


def memNuma01():
    """锁竞争 16 组 = 4 种同步原语 × 4 档竞争线程数。"""
    prims = [
        ("pthread_mutex", {"prim": "mutex", "backoff": "none"}),
        ("pthread_spinlock", {"prim": "spinlock", "backoff": "none"}),
        ("atomic CAS 自旋", {"prim": "cas", "backoff": "pause"}),
        ("futex 等待队列", {"prim": "futex", "backoff": "kernel"}),
    ]
    threads = [(1, "无竞争基线"), (8, "轻竞争"), (32, "中竞争"), (176, "全核竞争")]
    out, n = [], 0
    for pl, pp in prims:
        for t, tl in threads:
            n += 1
            p = dict(pp); p["threads"] = t
            out.append(_i("MEM-NUMA-01", n, "%s / %d 线程（%s）" % (pl, t, tl), p, "scheme"))
    return out


def memAlloc01():
    """分配器 36 组 = 3 种分配器 × 3 种页规格 × 4 档对象尺寸。
    对象尺寸跨小对象（64B，落到 tcache/tlab）到大对象（4MiB，直接 mmap）。"""
    allocs = [("glibc malloc", "glibc"), ("jemalloc", "jemalloc"), ("tcmalloc", "tcmalloc")]
    pages = [("4KiB", "4KiB"), ("2MiB", "2MiB"), ("1GiB", "1GiB")]
    objs = [("64B", 64), ("4KiB", 4096), ("256KiB", 262144), ("4MiB", 4194304)]
    out, n = [], 0
    for al, av in allocs:
        for pl, pv in pages:
            for ol, ov in objs:
                n += 1
                out.append(_i("MEM-ALLOC-01", n, "%s / %s 页 / %s" % (al, pl, ol),
                              {"allocator": av, "page": pv, "obj_size": ov}, "method"))
    return out


# ---------------------------------------------------------------- IO 块设备
def storBlock01():
    """fio 24 组，分六条线：队列深度曲线、块大小扫描、写路径、混合读写、顺序、稳态衰减。
    队列深度曲线用来定位饱和点，是判定「加到 128 还不涨」的唯一依据。"""
    out, n = [], 0
    for qd in (1, 2, 4, 8, 16, 32):
        n += 1
        out.append(_i("STOR-BLOCK-01", n, "4K 随机读 QD%d（队列深度曲线）" % qd,
                      {"rw": "randread", "bs": "4k", "iodepth": qd, "numjobs": 1}, "method"))
    for bs in ("4k", "8k", "16k", "64k", "128k", "1m"):
        n += 1
        out.append(_i("STOR-BLOCK-01", n, "随机读 %s QD32（块大小扫描）" % bs,
                      {"rw": "randread", "bs": bs, "iodepth": 32, "numjobs": 1}, "method"))
    for lb, p in (("4K 随机写 QD1（延迟敏感）", {"rw": "randwrite", "bs": "4k", "iodepth": 1}),
                  ("4K 随机写 QD32", {"rw": "randwrite", "bs": "4k", "iodepth": 32}),
                  ("1M 顺序写 QD16", {"rw": "write", "bs": "1m", "iodepth": 16})):
        n += 1
        out.append(_i("STOR-BLOCK-01", n, lb, p, "tool"))
    for bs in ("4k", "8k", "16k"):
        n += 1
        out.append(_i("STOR-BLOCK-01", n, "混合读写 70/30 %s QD32" % bs,
                      {"rw": "randrw", "bs": bs, "rwmixread": 70, "iodepth": 32}, "tool"))
    for lb, p in (("1M 顺序读 QD16", {"rw": "read", "bs": "1m", "iodepth": 16}),
                  ("64K 顺序读 QD32", {"rw": "read", "bs": "64k", "iodepth": 32}),
                  ("64K 顺序写 QD32", {"rw": "write", "bs": "64k", "iodepth": 32})):
        n += 1
        out.append(_i("STOR-BLOCK-01", n, lb, p, "tool"))
    for lb, p in (("128GiB 预写后 4K 随机读", {"rw": "randread", "bs": "4k", "iodepth": 32, "after": "prewrite-128GiB"}),
                  ("600s 顺序写后复测 4K 随机读", {"rw": "randread", "bs": "4k", "iodepth": 32, "after": "seqwrite-600s"}),
                  ("30 分钟 randrw 稳态漂移", {"rw": "randrw", "bs": "4k", "iodepth": 32, "runtime": 1800})):
        n += 1
        out.append(_i("STOR-BLOCK-01", n, lb, p, "method"))
    return out


# ---------------------------------------------------------------- AG 运行时与 Agent
def sbxTraj01():
    """轨迹回放 12 组 = 2 种轨迹类型 × 3 档轨迹长度 × 2 档并发。"""
    out, n = [], 0
    for ml, mv in (("data 轨迹", "data"), ("code 轨迹", "code")):
        for tl, tv in (("短（≤200 步）", "short"), ("中（200–2000 步）", "medium"), ("长（>2000 步）", "long")):
            for cv in (1, 4):
                n += 1
                out.append(_i("SBX-TRAJ-01", n, "%s / %s / %d worker" % (ml, tl, cv),
                              {"trace_type": mv, "trace_len": tv, "workers": cv}, "scheme"))
    return out


def sbxRuntime01():
    """沙箱运行时 54 组 = 2 种运行时 × 3 种文件系统 × 3 档配额 × 3 种网络模式。"""
    out, n = [], 0
    for rl, rv in (("runc", "runc"), ("Kata / Firecracker", "kata")):
        for fl, fv in (("overlayfs", "overlayfs"), ("tmpfs", "tmpfs"), ("virtiofs / 直通", "virtiofs")):
            for ql, qv in (("无配额", "none"), ("1C/512MiB", "1c512m"), ("4C/4GiB", "4c4g")):
                for nl, nv in (("none", "none"), ("bridge", "bridge"), ("host", "host")):
                    n += 1
                    out.append(_i("SBX-RUNTIME-01", n, "%s / %s / %s / net=%s" % (rl, fl, ql, nl),
                                  {"runtime": rv, "fs": fv, "quota": qv, "net": nv}, "scheme"))
    return out


AG03_FAMILIES = [
    ("缺陷修复", 12, ["Python", "Java", "JavaScript", "Go", "C++"]),
    ("测试生成", 9, ["Python", "Java", "JavaScript"]),
    ("代码重构", 8, ["Python", "Java", "JavaScript", "Go"]),
    ("构建修复", 6, ["Python", "Java", "C++"]),
    ("文档补全", 5, ["Python", "JavaScript"]),
    ("性能优化", 7, ["Python", "Java", "C++", "Go"]),
]


def sbxCodetask01():
    """可执行子集 47 项 = 六个任务族，按语言分布。
    分母固定 100 项，47 是可执行子集，其余 53 项须在报告里按「预期不匹配 / 身份未验证 / 执行错误」披露。"""
    out, n = [], 0
    for fam, count, langs in AG03_FAMILIES:
        for k in range(count):
            lang = langs[k % len(langs)]
            n += 1
            out.append(_i("SBX-CODETASK-01", n, "%s / %s / 第 %d 例" % (fam, lang, k + 1),
                          {"family": fam, "lang": lang}, "scheme"))
    return out


def sbxRl01():
    """RL 8 组 = 4 种离散环境 × 2 种 reward 形态。"""
    out, n = [], 0
    for el, ev in (("GridWorld", "gridworld"), ("CartPole", "cartpole"),
                   ("多臂老虎机", "bandit"), ("合成任务集", "synthetic")):
        for rl_, rv in (("稠密 reward", "dense"), ("稀疏 reward", "sparse")):
            n += 1
            out.append(_i("SBX-RL-01", n, "%s / %s" % (el, rl_),
                          {"env": ev, "reward": rv}, "scheme"))
    return out


# ---------------------------------------------------------------- DB 数据库
def dbOltp01():
    """PostgreSQL 19 组 = 16 组闭环（2 规模 × 2 模式 × 4 客户端档）+ 3 组开放到达（256 客户端 50/80/95%）。"""
    out, n = [], 0
    for sl, sv in (("SF100", 100), ("SF1000", 1000)):
        for ml, mv in (("只读", "readonly"), ("读写", "readwrite")):
            for c in (1, 8, 32, 64):
                n += 1
                out.append(_i("DB-OLTP-01", n, "%s %s %d 客户端闭环" % (sl, ml, c),
                              {"scale": sv, "mode": mv, "clients": c, "arrival": "closed"}, "method"))
    for pct in (50, 80, 95):
        n += 1
        out.append(_i("DB-OLTP-01", n, "SF1000 读写 256 客户端 开放到达 %d%%" % pct,
                      {"scale": 1000, "mode": "readwrite", "clients": 256,
                       "arrival": "open", "target_pct": pct}, "tool"))
    return out


def dbKv01():
    """memtier 57 组，四条线：
       25 = 命令配比 5 × pipeline 5（定位 pipeline 饱和点）
       12 = 数据大小 4 × 配比 3
        8 = 键分布 4 × 客户端 2（热键与全随机）
       12 = 客户端 6 档 × 配比 2（并发扩展曲线）
    """
    out, n = [], 0
    ratios = [("纯写 1:0", "1:0"), ("纯读 0:1", "0:1"), ("读写 1:1", "1:1"),
              ("读多 1:9", "1:9"), ("写多 1:4", "1:4")]
    for rl, rv in ratios:
        for pl in (1, 8, 16, 32, 64):
            n += 1
            out.append(_i("DB-KV-01", n, "%s / pipeline %d" % (rl, pl),
                          {"ratio": rv, "pipeline": pl, "data_size": 32,
                           "clients": 8, "threads": 4, "key_pattern": "R:R"}, "tool"))
    for ds in (32, 512, 1024, 10240):
        for rl, rv in (("纯读", "0:1"), ("读写 1:1", "1:1"), ("读多 1:9", "1:9")):
            n += 1
            unit = "B" if ds < 1024 else ("KB" if ds < 1048576 else "MB")
            val = ds if ds < 1024 else (ds // 1024 if ds < 1048576 else ds // 1048576)
            out.append(_i("DB-KV-01", n, "%d%s 值 / %s / pipeline 16" % (val, unit, rl),
                          {"ratio": rv, "pipeline": 16, "data_size": ds,
                           "clients": 8, "threads": 4, "key_pattern": "R:R"}, "tool"))
    for kl, kv in (("全随机 R:R", "R:R"), ("顺序 S:S", "S:S"), ("高斯热键 G:G", "G:G"), ("Zipf Z:Z", "Z:Z")):
        for c in (8, 64):
            n += 1
            out.append(_i("DB-KV-01", n, "%s / %d 客户端" % (kl, c),
                          {"ratio": "1:9", "pipeline": 16, "data_size": 32,
                           "clients": c, "threads": 4, "key_pattern": kv}, "method"))
    for c in (1, 4, 8, 16, 32, 64):
        for rl, rv in (("纯读", "0:1"), ("读多 1:9", "1:9")):
            n += 1
            out.append(_i("DB-KV-01", n, "并发扩展 %d 客户端 / %s" % (c, rl),
                          {"ratio": rv, "pipeline": 1, "data_size": 32,
                           "clients": c, "threads": 4, "key_pattern": "R:R"}, "method"))
    return out


def dbMq01():
    """Kafka 9 组 = 3 档消息大小 × 3 档 acks。单核、RF1、loopback。"""
    out, n = [], 0
    for ml, mv in (("1KiB", 1024), ("10KiB", 10240), ("100KiB", 102400)):
        for al, av in (("acks=0", "0"), ("acks=1", "1"), ("acks=all", "all")):
            n += 1
            out.append(_i("DB-MQ-01", n, "%s / %s" % (ml, al),
                          {"msg_size": mv, "acks": av, "rf": 1, "mode": "loopback"}, "tool"))
    return out


def vecEmbed01():
    """ORT 24 组 = 2 种模型 × 2 档固定形状 × 2 档精度 × 3 档批大小。"""
    out, n = [], 0
    for ml, mv in (("embedding", "embedding"), ("reranker", "reranker")):
        for sl in (128, 512):
            for pl, pv in (("FP32", "fp32"), ("INT8", "int8")):
                for b in (1, 8, 32):
                    n += 1
                    out.append(_i("VEC-EMBED-01", n, "%s / 形状 %d / %s / batch %d" % (ml, sl, pl, b),
                                  {"model": mv, "seq_len": sl, "precision": pv, "batch": b}, "tool"))
    return out
