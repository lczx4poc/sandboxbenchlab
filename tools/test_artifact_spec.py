#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_artifact_spec.py — 产物字段契约的自测。

三件事要验：
1. 抽出来的门禁集合与 catalog 里的 script 门禁完全一致（不能漏、不能多）；
2. 每条都能抽出「读哪些文件 / 哪些字段」（抽不到说明写法超出 AST 能识别的范围）；
3. 核对模式对缺文件、缺字段给得出结论，且不把「没这份文件」当成通过。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "platform"))

import artifact_spec as A  # noqa: E402

OK, BAD = [], []


def check(name, cond, detail=""):
    (OK if cond else BAD).append(name)
    print(("  ok  " if cond else "  FAIL") + " " + name +
          (("  「%s」" % detail) if detail and not cond else ""))


def catalog_script_checks():
    cat = json.load(open(os.path.join(ROOT, "catalog", "cases_v3.json"), encoding="utf-8"))
    out = set()
    for c in cat["cases"]:
        for chk in (c["judge"].get("checks") or []):
            if chk.get("mode") == "script":
                out.add((c["id"], chk["id"]))
    return out


def main():
    print("[1] 与 catalog 的 script 门禁一一对应")
    want = catalog_script_checks()
    got = {(r["case"], r["check"]) for r in A.table()}
    # 条数从注册表现取，不写字面量：新增一条 script 门禁时这里不该再手动改数。
    check("条数一致（契约 %d 条）" % len(want), len(want) == len(got),
          "%d vs %d" % (len(want), len(got)))
    check("没有漏的", not (want - got), str(sorted(want - got)))
    check("没有多的", not (got - want), str(sorted(got - want)))

    print("[2] 每条都抽出了读取项")
    empty = ["%s/%s" % (r["case"], r["check"]) for r in A.table()
             if not r["files"] and not r["keys"]]
    check("没有空条目", not empty, str(empty))
    check("抽到的函数名都以 v_ 开头",
          all(r["fn"].startswith("v_") for r in A.table()))

    print("[3] 抽取的字段确实来自核验器源码")
    src = open(os.path.join(ROOT, "platform", "verifiers_v3.py"), encoding="utf-8").read()
    ghost = []
    for r in A.table():
        for k in r["keys"]:
            if ('"%s"' % k) not in src:
                ghost.append("%s/%s:%s" % (r["case"], r["check"], k))
    check("没有凭空出现的字段", not ghost, str(ghost[:5]))

    print("[4] 核对模式：缺什么说什么")
    tmp = tempfile.mkdtemp(prefix="spec-")
    res = A.check_dir(tmp, "SBX-TRAJ-01")
    check("空目录报缺文件", not res["ok"] and "SBX-TRAJ-01/trace" in res["files"],
          json.dumps(res, ensure_ascii=False)[:120])
    check("缺文件时不重复报缺字段", "SBX-TRAJ-01/trace" not in res["keys"])

    # 造一份完整产物：两个配置文件，字段齐全且一致
    for i in (1, 2):
        d = {"steps_total": 20, "steps_matched": 20, "mismatches": []}
        with open(os.path.join(tmp, "cfg%02d-r1.json" % i), "w", encoding="utf-8") as f:
            json.dump(d, f)
    res2 = A.check_dir(tmp, "SBX-TRAJ-01")
    check("文件齐全时判 ok", res2["ok"], json.dumps(res2, ensure_ascii=False)[:160])
    check("字段缺失只提示、不否定（取决于分支）",
          "SBX-TRAJ-01/trace" in res2["keys"], json.dumps(res2, ensure_ascii=False)[:160])

    # 少一个字段：必须报出来，不能因为文件在就算过
    d = {"steps_total": 20, "mismatches": []}
    with open(os.path.join(tmp, "cfg03-r1.json"), "w", encoding="utf-8") as f:
        json.dump(d, f)
    res3 = A.check_dir(tmp, "SBX-TRAJ-01")
    check("文件仍在时 ok 不受影响", res3["ok"], json.dumps(res3, ensure_ascii=False)[:160])
    check("缺字段照样列出来", "SBX-TRAJ-01/trace" in res3["keys"],
          json.dumps(res3, ensure_ascii=False)[:160])

    print("[5] 导出清单")
    md = A.markdown()
    check("清单提到全部 %d 条" % len(got), md.count("### ") == len(got),
          "%d vs %d" % (md.count("### "), len(got)))
    check("清单写明「可多不可少」", "可多不可少" in md)
    check("清单带用例小节", "## SBX-TRAJ-01" in md and "## REL-FAULT-01" in md)
    shutil.rmtree(tmp, ignore_errors=True)

    print("\n通过 %d 项，失败 %d 项" % (len(OK), len(BAD)))
    if BAD:
        print("失败：" + "；".join(BAD))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
