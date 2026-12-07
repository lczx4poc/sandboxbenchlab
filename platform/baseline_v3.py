#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""baseline_v3.py — 开测登记值（基线）的读写。

为什么单独立一层：23 条 script 门禁里有 11 条是**比对型**判据——机器身份、
源码哈希、编译选项、参考输出、质量容差。这些值的共同点是：
  - 它们在开测前就确定了，不随某一次 Run 变化；
  - 一旦被覆盖，就能把「不一致」悄悄变成「一致」。

所以不放在用例目录（会被重新生成），也不放在某次运行的证据目录（会随 Run 变），
而是 <evidence_root>/baseline/<case>.json，跟运行目录平级、只写一次。

写入规则：已存在的键默认不覆盖。要改必须显式 overwrite=True，并在 reason 里写明
为什么改——中途改基线等于中途改判据，报告里必须留痕。

加载失败不抛异常：返回 {}，让核验器如实报「未登记」，而不是整条用例崩掉。
"""
from __future__ import annotations

import json
import os
import time

DIRNAME = "baseline"

# 哪些用例需要哪些登记项。用途有两个：CLI 建骨架、文档说明要登记什么。
# 没列在这里的用例不需要基线（它们的判据只看本次产物）。
REQUIRED = {
    "SYS-HW-AUDIT-01": {
        "machine_id": "本机 /etc/machine-id 内容（开测登记，全程不变）",
        "boot_id": "本次启动的 boot_id（重启会变，变了要人工确认是否换机）",
    },
    "CPU-BUILD-01": {
        "equivalence_note": "可选。构建产物不一致时的功能等价依据；没有就留空，判据会判失败",
    },
    "MEM-BANDWIDTH-01": {
        "stream_src_sha256": "STREAM stream.c 的 SHA256",
        "stream_cflags": "可选。编译选项串，登记后与 stream-cflags.txt 比对",
    },
    "MEM-ALLOC-01": {
        "thp_state": "开测时的透明大页状态：always / madvise / never",
    },
    "HPC-LINPACK-01": {
        "hpl_src_sha256": "HPL 2.3 src/*.c 哈希再哈希的值",
        "hpl_make_required": "可选。Make.ARCH 里必须出现的编译项，如 [\"-DFP64\"]",
    },
    "VEC-EMBED-01": {
        "mrr_tol": "MRR 相对 FP32 基线的允许跌幅（如 0.01 表示 1%）",
        "ndcg_tol": "nDCG 相对 FP32 基线的允许跌幅",
    },
    "APP-GRAPH-01": {
        "graph_qual_refs": "可选。资格图逐项参考哈希 {algo-gNN: sha256}；不填则需证书",
    },
}


def dir_for(root):
    return os.path.join(root, DIRNAME)


def path(root, case_id):
    return os.path.join(root, DIRNAME, "%s.json" % case_id)


def load(root, case_id):
    """读基线。文件不存在、损坏、内容不是对象，一律返回 {}。"""
    p = path(root, case_id)
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save(root, case_id, data, overwrite=False, reason=""):
    """写基线。返回 (写入后的内容, 被拒绝的键列表)。

    已存在且值不同的键默认拒绝写入——这是刻意的：允许随手覆盖，就等于允许
    事后把不合格调成合格。确需修改时传 overwrite=True，并把原因写进 reason。
    """
    os.makedirs(dir_for(root), exist_ok=True)
    cur = load(root, case_id)
    refused = []
    if not overwrite:
        for k, v in list(data.items()):
            if k in cur and cur[k] != v and cur[k] not in (None, "", [], {}):
                refused.append(k)
                data = dict(data)
                data.pop(k, None)
    merged = dict(cur)
    merged.update(data)
    merged.setdefault("_registered_at", time.strftime("%Y-%m-%d %H:%M:%S"))
    if reason:
        hist = list(merged.get("_changes") or [])
        hist.append({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "reason": reason,
                     "keys": sorted(data.keys())})
        merged["_changes"] = hist
    with open(path(root, case_id), "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=1)
    return merged, refused


def skeleton(case_id):
    """建骨架用：把 REQUIRED 里的键摊成占位，值留空等登记。"""
    return {k: None for k in (REQUIRED.get(case_id) or {})}


def required_keys(case_id):
    """只算必填项。说明里标「可选」的键不参与「还缺什么」的判断。

    页面上的「开测登记 0/1，缺：equivalence_note」就是这么来的：
    equivalence_note 本身写了可选，规划层的 _baseline_gap 已经排除它，
    而 summary 没排除——同一条用例在预览里说「不缺」、在清单里说「缺 1 项」，
    两处口径打架，现场只能挑一个信。
    """
    return [k for k, desc in (REQUIRED.get(case_id) or {}).items()
            if "可选" not in str(desc)]


def summary(root, case_id):
    """给页面/报告用的一句话：登记了什么、还缺什么。"""
    cur = load(root, case_id)
    need = list((REQUIRED.get(case_id) or {}).keys())
    miss_keys = required_keys(case_id)
    missing = [k for k in miss_keys if cur.get(k) in (None, "", [], {})]
    if not need:
        return "本项不需要开测登记值"
    if not miss_keys:
        return "本项无必填登记项（%d 项可选未填）" % len(need)
    if missing:
        return "开测登记 %d/%d，缺：%s" % (
            len(miss_keys) - len(missing), len(miss_keys), "、".join(missing))
    return "开测登记 %d 项必填齐全%s" % (
        len(miss_keys), "（%d 项可选未填）" % (len(need) - len(miss_keys))
        if len(miss_keys) < len(need) else "")
