#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tier_fit / 证据路径改写的自测（开发用，不进发布路径）。

验证三件事：
  1. STOR-BLOCK-01 在验证档下 11 条替换全部命中，没有「未命中」记录；
  2. 完整档不替换（真机上就该跑 10 项冒烟、128GiB 预写）；
  3. 执行器 dry-run 时，命令里的 /opt/sandboxbenchlab/evidence 被换成本次 Run 的目录，
     否则产物永远进不了平台，核验器读不到东西。
"""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "platform"))

import tier  # noqa: E402
import tier_fit  # noqa: E402
import executor_v3  # noqa: E402

OK = 0
BAD = 0


def chk(name, cond, detail=""):
    global OK, BAD
    if cond:
        OK += 1
        print("  ok   %s" % name)
    else:
        BAD += 1
        print("  FAIL %s %s" % (name, detail))


def load_case(cid):
    with io.open(os.path.join(ROOT, "catalog", "cases_v3.json"), encoding="utf-8") as f:
        cat = json.load(f)
    return next(c for c in cat["cases"] if c["id"] == cid)


EFF_VERIFY = {"tier": "verify", "tier_name": "验证档", "scale": {}}
EFF_FULL = {"tier": "full", "tier_name": "物理机完整档", "scale": {}}


def test_verify_subs():
    print("\n[1] 验证档替换")
    case = load_case("STOR-BLOCK-01")
    out, tuning = tier_fit.apply(case, EFF_VERIFY)
    cmds = "\n".join(it["cmd"] for it in out["run"]["items"])

    chk("无未命中", not out.get("_fit_missed"),
        "未命中：%s" % out.get("_fit_missed"))
    chk("冒烟降到 3 项", "seq -w 1 3" in cmds, cmds[:200])
    chk("冒烟文件 128MiB", "--size=128M" in cmds)
    chk("预写 1GiB", "--size=1G" in cmds)
    chk("预写不再是 128GiB", "--size=128G" not in cmds)
    # CV 是判据本体：验证档缩「覆盖几条配置」，但不缩「每条配置跑几次」。
    # 3 个样本估出的 CV 本身就在抖，缩了它等于把「样本不够」判成「设备不稳」。
    chk("重复仍为 5 次", "for r in 1 2 3 4 5" in cmds)
    chk("测量窗口 20 秒", "--runtime=20" in cmds)
    chk("窗口不再是 300 秒", "--runtime=300" not in cmds)
    chk("配置矩阵 6 条", "seq -w 1 6" in cmds)
    chk("用验证档清单", "matrix.verify.txt" in cmds)
    chk("不再读完整档清单", "/opt/sandboxbenchlab/cases/stor-block-01/matrix.txt" not in cmds)
    chk("io_uring 换 libaio", "--ioengine=libaio" in cmds)
    chk("NVMe 不再被调用", "nvme smart-log" not in cmds)

    crc = [c for c in out["judge"]["checks"] if c["k"] == "crc_smoke_pass"][0]
    chk("判据同步为 3", crc["v"] == 3, str(crc))
    chk("有改动记录", len(tuning) >= 9, "%d 条" % len(tuning))
    chk("记录带原因", all(t.get("why") for t in tuning))


def test_full_untouched():
    print("\n[2] 完整档不缩")
    case = load_case("STOR-BLOCK-01")
    out, tuning = tier_fit.apply(case, EFF_FULL)
    cmds = "\n".join(it["cmd"] for it in out["run"]["items"])
    chk("无改动记录", tuning == [], str(tuning[:2]))
    chk("仍是 10 项冒烟", "seq -w 1 10" in cmds)
    chk("仍是 128GiB 预写", "--size=128G" in cmds)
    chk("判据仍为 10", [c for c in out["judge"]["checks"] if c["k"] == "crc_smoke_pass"][0]["v"] == 10)


def test_scale_case_branch():
    print("\n[3] tier.scale_case 走 v3 分支")
    case = load_case("STOR-BLOCK-01")
    log = []
    out = tier.scale_case(case, EFF_VERIFY, log)
    cmds = "\n".join(it["cmd"] for it in out["run"]["items"])
    chk("生效", "--size=1G" in cmds)
    chk("改动写进 log", len(log) >= 9, "%d 条" % len(log))
    chk("原 case 未被改", "--size=128G" in "\n".join(
        it["cmd"] for it in case["run"]["items"]))


def test_requires():
    print("\n[3b] 能力门槛")
    import probe
    case = load_case("STOR-BLOCK-01")
    st, _r, missing = probe.readiness(case, {})
    chk("缺 fio 判 BLOCKED", st == "BLOCKED", st)
    # STOR-BLOCK-01 的 requires 现在同时含 fio 与 asset_io01（配置矩阵是它的输入）：
    # 只有 fio 而没有矩阵，跑到第 2 步照样读不到 24 个配置。
    chk("缺的正是 fio 与配置矩阵", missing == ["fio", "asset_io01"], str(missing))
    st2, _r2, m2 = probe.readiness(case, {"fio": True})
    chk("只有 fio 仍判 BLOCKED（缺矩阵）", st2 == "BLOCKED" and m2 == ["asset_io01"],
        "%s %s" % (st2, m2))
    st3, _r3, m3 = probe.readiness(case, {"fio": True, "asset_io01": True})
    chk("fio 与矩阵齐备判 READY", st3 == "READY" and not m3, "%s %s" % (st3, m3))


def test_executor_rewrite():
    print("\n[4] 执行器改写证据路径")
    case = load_case("STOR-BLOCK-01")
    tuned, _ = tier_fit.apply(case, EFF_VERIFY)
    tmp = tempfile.mkdtemp(prefix="evdir-")
    try:
        evdir = os.path.join(tmp, "20-run", "STOR-BLOCK-01")
        os.makedirs(evdir)
        logs = []
        rec = executor_v3.run_case(tuned, {
            "evdir": evdir, "dry_run": True, "force_root": True,
            # 步 2 是人工点（CRC 冒烟要人看盘是否独立），dry-run 也一样会停；
            # 这里直接给结论，测的是路径改写，不是人工门禁。
            "confirm": {"2": True},
            "log": lambda *a: logs.append(a),
        })
        chk("dry-run 跑完", rec.get("exec_ok") is True, str(rec.get("error")))
        cmds = []
        for root, _d, files in os.walk(evdir):
            for fn in files:
                if fn == "cmd.txt":
                    with io.open(os.path.join(root, fn), encoding="utf-8") as f:
                        cmds.append(f.read())
        blob = "\n".join(cmds) + "\n".join(
            str(a) for a in logs)
        chk("留下了命令", len(cmds) >= 8, "%d 份" % len(cmds))
        chk("evidence 根已改写",
            "/opt/sandboxbenchlab/evidence" not in "\n".join(cmds),
            [c[:120] for c in cmds[:2]])
        chk("指向本次 Run 目录", os.path.join(tmp, "20-run").replace("\\", "/") in "\n".join(cmds))
        chk("资产路径未被改", "/opt/sandboxbenchlab/bin" in "\n".join(cmds) or "/opt/sandboxbenchlab/fio" in "\n".join(cmds))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_env_subs():
    """环境准备脚本也要随档替换。

    MEM-BANDWIDTH-01 的 STREAM 编译、STOR-ALGO-01 的随机向量生成都写在 run.env 里。只改 items
    不改 env，表现是「步骤按 2GiB 跑、编译还是 armv8 选项」——在 x86 上
    连编译都过不去，这一档等于没做。
    """
    print("\n[6] 环境准备脚本随档替换")
    case = load_case("MEM-BANDWIDTH-01")
    out, tuning = tier_fit.apply(case, EFF_VERIFY)
    env = out["run"]["env"]
    chk("无未命中", not out.get("_fit_missed"), str(out.get("_fit_missed")))
    chk("编译选项换 native", "-march=native" in env and "armv8" not in env)
    chk("工作集降到 2GiB", "-DSTREAM_ARRAY_SIZE=89478485" in env)
    chk("改用离线源码", "cp -f /opt/sandboxbenchlab/bench/stream/stream.c" in env and "wget" not in env)
    chk("env 改动有记录", any(t["key"] == "run.env" for t in tuning),
        [t["key"] for t in tuning])

    # 批量替换后仍要能被执行器原样接受（没有拼坏的引号/续行）
    chk("env 里没有残缺转义", "\\\n    -DOFFSET=0" in env, env[-200:])


def test_mm01_ws_check():
    """工作集判据随档：24GiB → 2GiB，键要按 k 命中，不是按 id。"""
    print("\n[7] 工作集判据同步")
    case = load_case("MEM-BANDWIDTH-01")
    out, _ = tier_fit.apply(case, EFF_VERIFY)
    ws = next(c for c in out["judge"]["checks"] if c["k"] == "working_set_gib")
    chk("验证档期望 2GiB", ws["v"] == 2, ws)
    full, _ = tier_fit.apply(case, EFF_FULL)
    ws2 = next(c for c in full["judge"]["checks"] if c["k"] == "working_set_gib")
    chk("完整档仍为 24GiB", ws2["v"] == 24, ws2)


def test_mm04_batch_not_reduced():
    """MEM-ALLOC-01 验证档只缩配置与轮次，**不缩 batch**。

    batch 是内层重复量：alloc_ns = alloc_s*1e9/batch，一次调度抢占 T 摊到
    每次分配上是 T/batch。batch 从 1000 降到 200 等于把计时噪声放大 5 倍，
    CV 7.80% 主要来自这里，不是设备抖动。APP-GRAPH-01 的 -n 1 是同一个错。
    """
    print("\n[8] MEM-ALLOC-01 验证档不缩 batch")
    case = load_case("MEM-ALLOC-01")
    out, _ = tier_fit.apply(case, EFF_VERIFY)
    cmds = "\n".join(s["cmd"] for s in out["run"]["items"])
    chk("无未命中", not out.get("_fit_missed"), str(out.get("_fit_missed")))
    chk("batch 仍为 1000", "--batch 1000" in cmds, cmds[:200])
    chk("没有把 batch 降成 200", "--batch 200" not in cmds, cmds[:200])
    chk("配置仍是 6 条", "seq -w 1 6" in cmds)
    # 完整档不该有 tier_fit 声明，原样返回
    full, ch = tier_fit.apply(case, EFF_FULL)
    chk("完整档无改动", not ch, ch)


def test_io01_summary_covers_4k():
    """STOR-BLOCK-01 汇总必须覆盖 4K 随机读写那两组产物。

    第 4/5 步写的是 r4k-qd32-r*.json / w4k-qd32-r*.json，第 6 步写 cfg*.json。
    只 glob cfg* 会漏掉判据主口径（IOPS 与 clat P99 同报的那两组）。
    """
    print("\n[9] STOR-BLOCK-01 汇总覆盖 4K 两组")
    case = load_case("STOR-BLOCK-01")
    out, _ = tier_fit.apply(case, EFF_VERIFY)
    summ = [s["cmd"] for s in out["run"]["items"] if "fio_summary" in s.get("cmd", "")]
    chk("找到汇总步", bool(summ), summ)
    c = summ[0] if summ else ""
    chk("含 cfg*", "cfg*.json" in c, c)
    chk("含 r4k-qd32", "r4k-qd32-r*.json" in c, c)
    chk("含 w4k-qd32", "w4k-qd32-r*.json" in c, c)


def main():
    print("tier_fit 自测（STOR-BLOCK-01）")
    test_verify_subs()
    test_full_untouched()
    test_scale_case_branch()
    test_requires()
    test_executor_rewrite()
    test_env_subs()
    test_mm01_ws_check()
    test_mm04_batch_not_reduced()
    test_io01_summary_covers_4k()
    print("\n通过 %d，失败 %d" % (OK, BAD))
    return 1 if BAD else 0


if __name__ == "__main__":
    sys.exit(main())
