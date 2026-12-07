#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fill_tier_fit_3cases.py — 给 STOR-CTX-01 / VEC-SEARCH-01 / HPC-LINPACK-01 写验证档适配。

这三例此前 tier_fit 是空的，等于验证档下按设计档的轮次与时长原样跑：
STOR-CTX-01 24×5×300s ≈ 10 小时、VEC-SEARCH-01 24 构建 + 160 查询、HPC-LINPACK-01 HPL 80 次。

验证档只回答「能不能跑通、能不能出数」，所以：

  轮次 5 → 2        （CV 至少要 2 个样本；1 轮算不出 CV，这一项就白报）
  每轮 300s → 8s    （够出一次完整采样即可）
  数据规模下调      （向量 10M→20k、HPL N 8192/16384→2048/4096）
  硬时长不动        （HPCG 的 1800s 是测量方式本身，砍了就不是同一个测试）

不变的东西：召回口径、残差阈值 16、分片归属规则、GFLOP/s 的算法。缩的只有
「覆盖多少组、每组多久」这类数量，性能阈值一个都没动。

subs 是**字面串替换**（platform/tier_fit.py 不做正则），old 必须与 catalog
原文逐字一致，否则 apply() 会记进 _fit_missed 而不生效。本脚本在写入后
自动演练一次 apply()，任何未命中都会打出来并 rc=1。
"""
import json
import sys

# --- 关键约束：这里不许出现 old == new 的空替换，也不许出现原文中不存在的串


def sub(old, new):
    return [old, new]


STOR_CTX_01 = {
    "note": "24 配置 × 5 次 → 24 配置 × 2 次（CV 要 ≥2 个样本）；每轮 300→8 秒；"
            "一致性核验键数 200→100。门禁仍 21 项逐条核对。"
            "被测端 ctkv_server 与负载发生器 ctkv-load 都是本项自带，不依赖外部服务。"
            "另把启动分片的探活从「读 /shard」改为「探 /health」：前者要求服务已起，"
            "后者才能在未起时自动拉起。",
    "subs": [
        # 第 3 步：轮次与每轮时长
        sub("for r in 1 2 3 4 5; do", "for r in 1 2; do"),
        sub("--duration 300 \\", "--duration 8 \\"),
        # 第 4 步：一致性核验键数（200 → 100，2 轮压测写出的键量下足够发现问题）
        sub("--keys /opt/sandboxbenchlab/data/storCtx01/keys.txt --out",
            "--n 100 --out"),
        # 第 1 步：起双分片。原文是「直接读 /shard」，服务没起就整步失败；
        # 验证档要能自己把服务拉起来，所以加端口探活 + 拉起 + 等待。
        sub("for p in 9101 9102; do curl -s http://127.0.0.1:$p/shard",
            "for p in 9101 9102; do\n"
            "  # 只认端口探活：pgrep -f 会匹配到执行器自己的 argv，导致「已在跑」恒为真\n"
            "  if ! curl -sf -m 2 -o /dev/null http://127.0.0.1:$p/health; then\n"
            "    nohup python3 /opt/sandboxbenchlab/bin/ctkv_server.py --port $p "
            "--shard $((p-9101)) --nshards 2 --max-mib 4096 "
            "> /var/log/ctkv-$p.log 2>&1 &\n"
            "    for i in $(seq 1 20); do curl -sf -m 1 -o /dev/null "
            "http://127.0.0.1:$p/health && break; sleep 1; done\n"
            "  fi\n"
            "  curl -s http://127.0.0.1:$p/shard"),
    ],
}

VEC_SEARCH_01 = {
    "note": "向量数据集 1m-768/1m-1536/10m-768/10m-1536 → 单套 small-384（20000×384，"
            "两台同 seed 生成同一份字节流，横向可比）；构建 3→2 次、查询配置 32→8 × 5→2 次；"
            "冒烟 20→6 项。召回口径、ground truth 算法、QPS 只在召回达标配置上比较，"
            "这三条不变。10M 规模不上：验证档不测容量，按 fallback 标注未启动。",
    "subs": [
        # 第 1 步：四个规模 → 一套小规模；数据生成参数显式给出
        sub("for d in 1m-768 1m-1536 10m-768 10m-1536; do",
            "for d in small-384; do"),
        sub("python3 /opt/sandboxbenchlab/bin/vec_stat.py --root /opt/sandboxbenchlab/data/vec/$d \\\n    --out",
            "python3 /opt/sandboxbenchlab/bin/vec_stat.py --root /opt/sandboxbenchlab/data/vec/$d \\\n"
            "    --n 20000 --dim 384 --n-query 200 \\\n    --out"),
        # 第 2 步：冒烟项数
        sub("--checks 20 \\", "--checks 6 \\"),
        # 第 3 步：构建轮次
        sub("for r in 1 2 3; do\n    python3 /opt/sandboxbenchlab/bin/faiss_build.py",
            "for r in 1 2; do\n    python3 /opt/sandboxbenchlab/bin/faiss_build.py"),
        sub("--data /opt/sandboxbenchlab/data/vec \\", "--data /opt/sandboxbenchlab/data/vec/small-384 \\"),
        # 第 4 步：查询配置数与轮次；索引指向第 3 步实际落盘的文件
        sub("for q in $(seq -w 1 32); do\n  for r in 1 2 3 4 5; do",
            "for q in $(seq -w 1 8); do\n  for r in 1 2; do"),
        sub("--index /opt/sandboxbenchlab/evidence/VEC-SEARCH-01/index.idx \\",
            "--index /opt/sandboxbenchlab/evidence/VEC-SEARCH-01/build-$(basename $(ls "
            "/opt/sandboxbenchlab/evidence/VEC-SEARCH-01/*.idx | head -1) .idx)-r1.idx \\\n"
            "      --data /opt/sandboxbenchlab/data/vec/small-384 \\"),
        # 第 5 步：pgvector 对照。本机没装 pgvector 扩展，验证档不建 PG 实例，
        # 改为留一份书面说明——保留步骤编号，报告里能看出「这步为什么没产物」。
        sub('psql -h /tmp -p 5433 -d vec -c "CREATE INDEX ON items USING hnsw',
            'printf "%s\\n" "验证档不启 pgvector 对照：本机未装 pgvector 扩展，'
            '按 fallback 只对 FAISS 作结论" > /opt/sandboxbenchlab/evidence/VEC-SEARCH-01/pgvector-skipped.txt\n'
            'psql -h /tmp -p 5433 -d vec -c "CREATE INDEX ON items USING hnsw'),
    ],
}

HPC_LINPACK_01 = {
    "note": "HPL 两档 N 8192/16384 → 2048/4096（HPL 的时长由矩阵规模决定，"
            "降规模就降时长，不改算法、不改残差阈值 16）；样本 20→3 次；"
            "BLAS 24 组 × 5 → 4 组 × 2；HPCG 的 128³ 与 1800 秒**不动**——"
            "限时迭代求解就是它的测量方式，砍时长或加超时都不是同一个测试。"
            "nvpl 库现场没有，按「缺库留证」处理。",
    "subs": [
        # 顺序有讲究：apply() 是逐条 replace，长串必须排在短串前面。
        # 第 3 步：两库 → openblas 一库；样本 20→3（这条同时吃掉两个 N 档）
        sub("for lib in openblas nvpl; do\n  for N in 8192 16384; do\n"
            "    for i in $(seq 1 20); do",
            "for lib in openblas; do\n  for N in 2048 4096; do\n"
            "    for i in $(seq 1 3); do"),
        # 第 2 步：两档规模（HPL-2048.dat / HPL-4096.dat 需一并准备，见 cases/hpcLinpack01）
        sub("for N in 8192 16384; do", "for N in 2048 4096; do"),
        sub("grep -nE '^ *(8192|16384|128|1) '", "grep -nE '^ *(2048|4096|128|1) '"),
        # 第 5 步：BLAS 组数与轮次。sz 保留 512/2048（小矩阵看启动开销，
        # 大矩阵看稳态），各 2 轮
        sub("for lib in openblas nvpl; do\n  for sz in 512 1024 2048 4096; do\n"
            "    for r in 1 2 3 4 5; do",
            "for lib in openblas; do\n  for sz in 512 2048; do\n    for r in 1 2; do"),
        # 第 4 步：HPCG 只减次数，时长与网格一个字都不碰
        sub("for r in 1 2 3; do\n  T /opt/sandboxbenchlab/evidence/HPC-LINPACK-01/hpcg-time-$r.txt",
            "for r in 1 2; do\n  T /opt/sandboxbenchlab/evidence/HPC-LINPACK-01/hpcg-time-$r.txt"),
    ],
}

FITS = {"STOR-CTX-01": STOR_CTX_01, "VEC-SEARCH-01": VEC_SEARCH_01, "HPC-LINPACK-01": HPC_LINPACK_01}


def main():
    p = sys.argv[1] if len(sys.argv) > 1 else "catalog/cases_v3.json"
    cat = json.load(open(p, encoding="utf-8"))
    n = 0
    for c in cat["cases"]:
        f = FITS.get(c["id"])
        if not f:
            continue
        c.setdefault("tier_fit", {})["verify"] = f
        n += 1
    json.dump(cat, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("写入 %d 例 tier_fit.verify" % n)

    # 立刻演练：未命中的 old 串在这里就要暴露，不能留到真机跑批时才发现
    sys.path.insert(0, "platform")
    import tier_fit  # noqa: E402

    bad = 0
    for c in cat["cases"]:
        if c["id"] not in FITS:
            continue
        out, tuning = tier_fit.apply(c, {"tier": "verify", "tier_name": "验证档"})
        missed = out.get("_fit_missed") or []
        hit = len([t for t in tuning if t["key"] == "run.items.cmd"])
        print("  %-5s 生效 %d 条，未命中 %d 条" % (c["id"], hit, len(missed)))
        for m in missed:
            print("    未命中：%r" % m[:70])
            bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
