# -*- coding: utf-8 -*-
"""22 项矩阵补齐 · 第二组（ST / CT / GR / MD / FN / ED / CL / RE）。
结构与 matrix_v3_a.py 一致；条数在 EXPECT 里由矩阵构建器强校验。
"""
from __future__ import annotations

from matrix_v3_a import SIZES_8, _i


def storAlgo01():
    """存储算法 96 组 = 加密 24 + 压缩 32 + 校验 24 + 纠删 16，各自跨 8 档数据规模。
    规模从 64KiB（落在 L2）扫到 1GiB（跨 NUMA），算法开销随规模变化的拐点在这里显现。"""
    out, n = [], 0
    for al, av in (("AES-256-GCM", "aes256gcm"),
                   ("ChaCha20-Poly1305", "chacha20poly1305"),
                   ("AES-256-CBC", "aes256cbc")):
        for sz in SIZES_8:
            n += 1
            out.append(_i("STOR-ALGO-01", n, "加密 %s / %s" % (al, sz),
                          {"algo": "encrypt", "cipher": av, "size": sz}, "tool"))
    for al, av in (("zstd -1", "zstd-1"), ("zstd -9", "zstd-9"),
                   ("zstd -19", "zstd-19"), ("lz4 -1", "lz4-1")):
        for sz in SIZES_8:
            n += 1
            out.append(_i("STOR-ALGO-01", n, "压缩 %s / %s" % (al, sz),
                          {"algo": "compress", "codec": av, "size": sz}, "tool"))
    for al, av in (("CRC32C", "crc32c"), ("SHA-256", "sha256"), ("BLAKE3", "blake3")):
        for sz in SIZES_8:
            n += 1
            out.append(_i("STOR-ALGO-01", n, "校验 %s / %s" % (al, sz),
                          {"algo": "checksum", "hash": av, "size": sz}, "tool"))
    for al, av in (("EC 6+3", "6+3"), ("EC 10+4", "10+4")):
        for sz in SIZES_8:
            n += 1
            out.append(_i("STOR-ALGO-01", n, "纠删 %s / %s" % (al, sz),
                          {"algo": "ec", "scheme": av, "size": sz}, "scheme"))
    return out


def storObj01():
    """对象存储 4 组 = 2 档对象大小 × 2 档并发。本机单卷、热缓存同键。"""
    out, n = [], 0
    for ol, ov in (("1MiB 对象", 1048576), ("64MiB 对象", 67108864)):
        for c in (16, 64):
            n += 1
            out.append(_i("STOR-OBJ-01", n, "%s / %d 并发" % (ol, c),
                          {"obj_size": ov, "concurrency": c, "volume": "local-nvme"}, "scheme"))
    return out


def storCtx01():
    """上下文/KV 块服务 24 组 = 3 档块大小 × 4 档并发 × 2 种分片形态。"""
    out, n = [], 0
    for bl, bv in (("4KiB 块", "4KiB"), ("64KiB 块", "64KiB"), ("1MiB 块", "1MiB")):
        for c in (1, 8, 32, 128):
            for sl, sv in (("单分片", "single"), ("双分片", "dual")):
                n += 1
                out.append(_i("STOR-CTX-01", n, "%s / %d 并发 / %s" % (bl, c, sl),
                              {"block": bv, "concurrency": c, "shards": sv}, "scheme"))
    return out


def appGraph01():
    """图分析 12 组 = 2 档图规模 × 3 种算法 × 2 档线程。出度固定 32。"""
    out, n = [], 0
    for gl, gv in (("1M 节点", "1M"), ("10M 节点", "10M")):
        for al, av in (("BFS", "bfs"), ("PageRank", "pagerank"), ("SpMV", "spmv")):
            for t in (1, 176):
                n += 1
                out.append(_i("APP-GRAPH-01", n, "%s / %s / %d 线程" % (gl, al, t),
                              {"graph": gv, "algo": av, "threads": t, "degree": 32}, "tool"))
    return out


def appMedia01():
    """媒体 44 组 = 视频 24（3 分辨率 × 4 编码 × 2 时长，各 3 次）+ 图像 20（5 操作 × 4 尺寸，各 5 次）。"""
    out, n = [], 0
    for rl, rv in (("1080p", "1080p"), ("2160p", "2160p"), ("4320p", "4320p")):
        for cl, cv in (("H.264", "h264"), ("H.265", "h265"), ("AV1", "av1"), ("VP9", "vp9")):
            for dl, dv in (("10s", 10), ("60s", 60)):
                n += 1
                out.append(_i("APP-MEDIA-01", n, "视频 %s / %s / %s" % (rl, cl, dl),
                              {"kind": "video", "res": rv, "codec": cv, "duration_s": dv},
                              "scheme", repeats=3))
    for ol, ov in (("解码", "decode"), ("缩放", "resize"), ("编码 JPEG", "encode-jpeg"),
                   ("转码 WebP", "transcode-webp"), ("缩略图", "thumbnail")):
        for sl, sv in (("0.5MP", 0.5), ("2MP", 2), ("12MP", 12), ("48MP", 48)):
            n += 1
            out.append(_i("APP-MEDIA-01", n, "图像 %s / %s" % (ol, sl),
                          {"kind": "image", "op": ov, "megapixel": sv},
                          "scheme", repeats=5))
    return out


def appFin01():
    """金融组件 6 组 = 3 种组件 × 2 档数据规模。"""
    out, n = [], 0
    for cl, cv in (("ETL 清洗", "etl"), ("回测", "backtest"), ("Monte Carlo", "montecarlo")):
        for sl, sv in (("小规模（10 万行 / 1e5 路径）", "small"), ("全量（1000 万行 / 1e7 路径）", "full")):
            n += 1
            out.append(_i("APP-FIN-01", n, "%s / %s" % (cl, sl),
                          {"component": cv, "scale": sv}, "scheme"))
    return out


def appEda01():
    """EDA 20 资格组 = 5 类设计 × 4 档规模，各 3 个设计共 60 个。"""
    out, n = [], 0
    for tl, tv in (("ALU", "alu"), ("FSM", "fsm"), ("FIFO", "fifo"),
                   ("AXI 总线", "axi"), ("DSP 核", "dsp")):
        for sl, sv in (("小（<5k 门）", "s"), ("中（5k–50k 门）", "m"),
                       ("大（50k–500k 门）", "l"), ("超大（>500k 门）", "xl")):
            n += 1
            out.append(_i("APP-EDA-01", n, "%s / %s" % (tl, sl),
                          {"design_type": tv, "gate_size": sv, "designs_per_cell": 3},
                          "scheme", repeats=3))
    return out


def appOrch01():
    """Ray 编排 7 组，共 33 次正式。各组的依赖形态不同，次数按组的用途分配：
    饱和形态 6 次、简单形态 4 次、限流与失败恢复 5 次。"""
    plan = [
        ("线性 DAG 10 任务", {"shape": "linear", "tasks": 10}, 4),
        ("扇出 1→32", {"shape": "fanout", "tasks": 32}, 4),
        ("扇入 32→1", {"shape": "fanin", "tasks": 32}, 4),
        ("混合 DAG 64 任务", {"shape": "mixed", "tasks": 64}, 6),
        ("长依赖链 128 任务", {"shape": "chain", "tasks": 128}, 6),
        ("32 pending 上限", {"shape": "pending", "tasks": 96, "max_pending": 32}, 5),
        ("失败重试与超时", {"shape": "retry", "tasks": 32, "fail_ratio": 0.1}, 4),
    ]
    out = []
    for n, (label, params, rep) in enumerate(plan, 1):
        out.append(_i("APP-ORCH-01", n, "%s（%d 次）" % (label, rep), params, "scheme", repeats=rep))
    return out


def relFault01():
    """故障恢复 8 组 = 8 类故障注入，各 5 次。覆盖进程、内存、磁盘、网络、限流、时钟、只读、挂起。"""
    faults = [
        ("SIGKILL 服务进程", {"fault": "sigkill"}),
        ("cgroup 内存触顶 OOM", {"fault": "oom"}),
        ("磁盘写满", {"fault": "disk-full"}),
        ("网络链路中断", {"fault": "net-down"}),
        ("io.max 写限流", {"fault": "io-throttle"}),
        ("时钟跳变", {"fault": "clock-jump"}),
        ("文件系统转只读", {"fault": "remount-ro"}),
        ("进程挂起 SIGSTOP", {"fault": "sigstop"}),
    ]
    return [_i("REL-FAULT-01", n, label, params, "scheme") for n, (label, params) in enumerate(faults, 1)]
