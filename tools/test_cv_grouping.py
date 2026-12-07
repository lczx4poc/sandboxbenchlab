#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_cv_grouping.py — 汇总工具的「分组键」自测（开发用，不进发布路径）。

为什么单开一个文件：
    三次实测里出现过同一类错：把不同配置的样本并成一组算 CV，算出来的是
    「配置之间的差异」，判据问的却是「同一配置重跑稳不稳」。三次分别是
    CPU-BUILD-01（缺 J 键）、STOR-BLOCK-01（不分配置）、APP-GRAPH-01（config 只写算法名）。
    这类错在报告里看不出来——它只表现为「设备不稳」的假 FAIL，
    于是每次都有人去查硬件。用合成数据把口径钉死，比事后看报告可靠。

测的是工具本身（fio_summary / gapbs 的 config 键），不是平台判定层。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BIN = os.path.join(ROOT, "platform", "labassets", "bin")
sys.path.insert(0, BIN)

OK = 0
BAD = 0


def chk(name, cond, detail=""):
    global OK, BAD
    if cond:
        OK += 1
        print("  ok   %s" % name)
    else:
        BAD += 1
        print("  FAIL %s  %s" % (name, detail))


def _fio(path, iops, bw=None, p99_ns=1200000):
    job = {"error": 0, "verify_errors": 0,
           "read": {"io_bytes": 4096, "iops": iops,
                    "bw_bytes": (bw if bw else iops * 4096),
                    "clat_ns": {"percentile": {"99.000000": p99_ns}}},
           "write": {"io_bytes": 0, "iops": 0, "bw_bytes": 0}}
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"jobs": [job]}, f)


def test_fio_groups_by_config():
    """6 条配置 IOPS 差两个数量级：逐配置 CV 要小，跨配置合并要大。

    这是 STOR-BLOCK-01 那个假 FAIL 的复现：每条配置自身只抖 1%，合并后 100%+。
    """
    print("\n[1] STOR-BLOCK-01 逐配置算 CV，不跨配置合并")
    import fio_summary as FS
    d = tempfile.mkdtemp()
    try:
        # 4K 随机读 ~52K、1M 顺序写 ~800：量级差两个数量级，各自抖 1%
        base = {"cfg01": 52000, "cfg02": 21000, "cfg03": 880,
                "cfg04": 760, "cfg05": 18000, "cfg06": 9200}
        for name, b in base.items():
            for r in (1, 2, 3):
                _fio(os.path.join(d, "%s-r%d.json" % (name, r)), b * (1 + 0.01 * (r - 2)))
        out = FS.summarize(sorted(
            os.path.join(d, f) for f in os.listdir(d) if f.endswith(".json")))
        by = {}
        for row in out:
            by.setdefault(FS.config_of(row["file"]), []).append(row["iops"])
        chk("分成 6 组", len(by) == 6, sorted(by))
        worst = max(FS.cv_pct(v) for v in by.values() if FS.cv_pct(v) is not None)
        chk("逐配置最差 CV < 3%", worst < 3, "%.2f" % worst)
        # 反证：把全部样本并成一组算，必然远超阈值
        allv = [v for vs in by.values() for v in vs]
        chk("合并算会爆（>50%）", FS.cv_pct(allv) > 50, "%.2f" % FS.cv_pct(allv))
        chk("配置键去掉了 -rN 尾巴", "cfg01" in by and not any("-r" in k for k in by), sorted(by))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_fio_single_sample_not_counted_as_pass():
    """某配置只有 1 份产物时，cv 算不出，不能当成达标。"""
    print("\n[2] 只有 1 份产物的配置不算达标")
    import fio_summary as FS
    d = tempfile.mkdtemp()
    try:
        for r in (1, 2, 3):
            _fio(os.path.join(d, "cfg01-r%d.json" % r), 1000 * r)
        _fio(os.path.join(d, "cfg02-r1.json"), 5000)
        rows = FS.summarize(sorted(
            os.path.join(d, f) for f in os.listdir(d) if f.endswith(".json")))
        by = {}
        for row in rows:
            by.setdefault(FS.config_of(row["file"]), []).append(row["iops"])
        chk("cfg02 只有 1 份", len(by["cfg02"]) == 1, by)
        chk("cfg02 的 cv 是 None（算不出）", FS.cv_pct(by["cfg02"]) is None)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_gapbs_config_includes_scale():
    """gapbs 的 config 必须是「算法 + 图规模」。

    矩阵是 3 算法 × 4 规模，若 config 只写 algo，同算法的 4 个规模会被并成
    一组，CV 反映的是规模差异（实测 74.5%），不是重复性。
    """
    print("\n[3] gapbs 的 config 带图规模")
    g = os.path.join(BIN, "gapbs.py")
    if not os.path.exists(g):
        chk("gapbs.py 存在", False, g)
        return
    outs = {}
    for scale in (10, 13):
        r = subprocess.run([sys.executable, g, "bfs", "-g", str(scale), "-n", "4"],
                           capture_output=True, text=True, timeout=120)
        line = ""
        for ln in (r.stdout or "").splitlines():
            if ln.strip().startswith("{"):
                line = ln
                break
        if not line:
            chk("scale=%d 有 JSON 行" % scale, False, (r.stdout or "")[:200])
            continue
        outs[scale] = json.loads(line)
    if len(outs) == 2:
        c10, c13 = outs[10]["config"], outs[13]["config"]
        chk("两个规模 config 不同", c10 != c13, (c10, c13))
        chk("config 含算法名", c10.startswith("bfs"), c10)
        chk("config 带规模", "10" in c10 and "13" in c13, (c10, c13))
        chk("config 不含 .sg 后缀", ".sg" not in c10, c10)


def main():
    print("分组键自测（fio_summary / gapbs）")
    test_fio_groups_by_config()
    test_fio_single_sample_not_counted_as_pass()
    test_gapbs_config_includes_scale()
    print("\n通过 %d，失败 %d" % (OK, BAD))
    return 1 if BAD else 0


if __name__ == "__main__":
    sys.exit(main())
