#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_contract_v3.py — 校验证据契约是否覆盖了全部判据。

查五件事：
  1. 每条 auto 门禁的指标键，是否都有契约声明了「从哪个文件、什么形态」读；
  2. 契约里用到的 kind，是否都在 parsers_v3 里实现了；
  3. 契约里的用例编号，是否都真实存在于 catalog；
  4. 每条 script 门禁，是否都有契约（读哪份产物、按什么规则判）；
  5. 每条 script 门禁，是否都有 verifiers_v3 里的实现。

第 1、4、5 条是重点：漏一条就意味着那条门禁永远判不出来，而且现场很难发现——
判定会显示「缺数据」，看起来像设备没跑出来，实际上是我们没写提取或核验逻辑。
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "platform"))

import evidence_contract as contract  # noqa: E402
import parsers_v3  # noqa: E402
import verifiers_v3  # noqa: E402


def main():
    cat_path = os.path.join(ROOT, "catalog", "cases_v3.json")
    with open(cat_path, encoding="utf-8") as f:
        cat = json.load(f)

    bad = 0
    auto_total = 0
    covered = 0
    by_case = {}

    for case in cat["cases"]:
        cid = case["id"]
        by_case.setdefault(cid, [])
        for chk in (case.get("judge") or {}).get("checks") or []:
            if chk.get("mode") != "auto":
                continue
            auto_total += 1
            key = chk.get("k")
            spec = contract.spec(cid, key)
            if spec:
                covered += 1
                by_case[cid].append((key, "OK", spec["file"]))
            else:
                bad += 1
                by_case[cid].append((key, "缺契约", "-"))

    print("自动判据 %d 条，已覆盖 %d 条" % (auto_total, covered))
    for cid, rows in by_case.items():
        if not rows:
            continue
        for key, flag, f in rows:
            print("  %-5s %-22s %-6s %s" % (cid, key, flag, f))

    # 2. kind 是否都有实现
    miss = parsers_v3.missing_kinds()
    print()
    if miss:
        bad += len(miss)
        print("未实现的 kind：%s" % "、".join(miss))
    else:
        print("契约用到的 %d 个 kind 全部有实现" % len(contract.kinds()))

    # 4/5. script 门禁：契约与核验器都要有
    script_rows = []
    script_total = 0
    for case in cat["cases"]:
        cid = case["id"]
        for chk in (case.get("judge") or {}).get("checks") or []:
            if chk.get("mode") != "script":
                continue
            script_total += 1
            sp = contract.script_spec(cid, chk["id"])
            fn = verifiers_v3.get(cid, chk["id"])
            flag = "OK" if (sp and fn) else ("缺契约" if not sp else "缺核验器")
            if flag != "OK":
                bad += 1
            script_rows.append((cid, chk["id"], flag, (sp or {}).get("files", "-")))

    print()
    print("script 判据 %d 条，契约与核验器齐全 %d 条" % (
        script_total, sum(1 for r in script_rows if r[2] == "OK")))
    for cid, key, flag, f in script_rows:
        print("  %-5s %-12s %-8s %s" % (cid, key, flag, f))

    # 3. 契约里的编号是否存在
    ids = {c["id"] for c in cat["cases"]}
    ghost = [c for c in contract.CONTRACT if c not in ids]
    ghost += [c for c, _k in contract.SCRIPT_CONTRACT if c not in ids]
    if ghost:
        bad += len(ghost)
        print("契约里有 catalog 不存在的编号：%s" % "、".join(sorted(set(ghost))))
    else:
        print("契约涉及的 %d 个用例编号都存在" % len({c for c in contract.CONTRACT}))

    print()
    print("结论：%s" % ("全部通过" if bad == 0 else "%d 处需要处理" % bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
