#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""artifact_spec.py — 核验器需要什么产物，从核验器源码里抽出来。

为什么需要这一层：23 条 script 门禁不是「比一个数」，是「核一件事」——回放的
逐步结果是否一致、快照是否在 30 秒内、确认写入有没有丢。这些核对要读外部工具
（replay / rlbench / fault.py / 用例自带脚本）写出来的 JSON 或文本。工具作者
于是必须知道「到底要写哪些文件、里面要有哪些字段」，而这件事原先只写在
verifiers_v3.py 的代码里——没人读代码就不知道，改了代码也没人跟着改。

做法：不抄一份字段表（抄了就会漂移），每次运行都从 verifiers_v3 的源码里
用 AST 抽出「每个核验器读了哪些文件、哪些字段」。抽出来的东西有三个用途：
  1. `python tools/artifact_contract.py` 导出一份清单，交给写工具的人；
  2. `--check <证据目录> --case CPU-RUNTIME-01` 当场核对缺哪个文件、哪个字段；
  3. 自测里断言每个 script 门禁都能抽出至少一项，防止新写核验器时漏登记。

清单只说「读了什么」，不判断「该是什么值」——判据在 evidence_contract 的
rule 里，两份合起来才是完整的契约。
"""
from __future__ import annotations

import ast
import glob
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
VERIFIERS_SRC = os.path.join(HERE, "verifiers_v3.py")

# 会让核验器去读产物的方法名；Ctx.get 是 baseline 取值，不算产物字段
_FILE_METHODS = ("files", "first", "text", "jload", "glob")


def _func_reads(fn):
    """一个核验器函数读了什么：{"files": [...], "keys": [...]}"""
    files, keys = [], []
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr in _FILE_METHODS and node.args:
            a = node.args[0]
            if isinstance(a, ast.Constant) and isinstance(a.value, str):
                files.append(a.value)
        # .get("k") —— 产物字段与 baseline 字段都长这样，统一收进 keys，
        # 由调用方按 files 的名字自行判断是产物还是登记值
        elif isinstance(f, ast.Attribute) and f.attr == "get" and node.args:
            a = node.args[0]
            if isinstance(a, ast.Constant) and isinstance(a.value, str):
                keys.append(a.value)
    return {"files": sorted(set(files)), "keys": sorted(set(keys))}


def scan():
    """{核验器函数名: {"files", "keys"}}。源码读不到就返回空，不猜。"""
    try:
        with open(VERIFIERS_SRC, encoding="utf-8") as f:
            tree = ast.parse(f.read())
    except (OSError, SyntaxError):
        return {}
    out = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("v_"):
            out[node.name] = _func_reads(node)
    return out


def _registry():
    """VERIFIERS 的 (cid, check_id) → 函数名 反查表。

    不 import verifiers_v3：那会把整个核验链（含 baseline、glob 扫描）带进来，
    而导出清单的场景常常是「手上只有一份源码」。
    """
    try:
        with open(VERIFIERS_SRC, encoding="utf-8") as f:
            tree = ast.parse(f.read())
    except (OSError, SyntaxError):
        return {}
    out = {}
    for node in tree.body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1):
            continue
        tgt = node.targets[0]
        if not (isinstance(tgt, ast.Name) and tgt.id == "VERIFIERS"):
            continue
        if not isinstance(node.value, ast.Dict):
            continue
        for k, v in zip(node.value.keys, node.value.values):
            if not isinstance(k, ast.Tuple) or len(k.elts) != 2:
                continue
            cid = k.elts[0]
            chk = k.elts[1]
            if not (isinstance(cid, ast.Constant) and isinstance(chk, ast.Constant)):
                continue
            out[(cid.value, chk.value)] = getattr(v, "id", "")
    return out


def table():
    """[{case, check, fn, files, keys, rule}] —— 按用例编号排序，便于对照交付。"""
    reads = scan()
    reg = _registry()
    try:
        import evidence_contract as EC
    except ImportError:  # 单独拷走源码时也能导出，只是没有 rule 文案
        EC = None
    out = []
    for (cid, chk), fn in sorted(reg.items()):
        r = reads.get(fn) or {"files": [], "keys": []}
        spec = (EC.script_spec(cid, chk) if EC else None) or {}
        out.append({"case": cid, "check": chk, "fn": fn,
                    "files": r["files"], "keys": r["keys"],
                    "rule": spec.get("rule") or "",
                    "declared_files": spec.get("files") or ""})
    return out


# ---------------------------------------------------------------- 自检
def _load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _all_json_keys(evdir, pattern, limit=400):
    """把匹配到的 JSON 里的键汇成集合（含一层嵌套）。

    只做「有没有这个键」的判断，不做取值——取值属于核验器，重复实现会有两套口径。
    """
    keys, n = set(), 0
    for p in sorted(glob.glob(os.path.join(evdir, "**", pattern), recursive=True)):
        d = _load_json(p)
        if d is None:
            continue
        n += 1
        if isinstance(d, dict):
            keys.update(str(k) for k in d.keys())
            for v in d.values():
                if isinstance(v, dict):
                    keys.update("%s.%s" % (k, kk) for kk in v.keys())
        if n >= limit:
            break
    return keys, n


def check_dir(evdir, cid, all_cases=None):
    """核对某个证据目录是否满足该用例全部 script 门禁的产物要求。

    返回 {"files": {门禁: [缺的文件]}, "keys": {门禁: [没见到的字段]}, "ok": bool}。

    ok 只看文件：文件在不在是确定的，字段该不该有取决于当时的分支——mismatches
    为空时根本不会读 step，硬性要求它反而会把合格产物判成不合格。所以字段缺失
    只作为提示列出来，最终能不能核由核验器自己说（它的 detail 会写清缺什么）。
    """
    rows = [r for r in table() if r["case"] == cid] if cid else table()
    out = {"files": {}, "keys": {}, "ok": True}
    for r in rows:
        miss_files = []
        for pat in r["files"]:
            hits = glob.glob(os.path.join(evdir, "**", pat), recursive=True)
            if not hits:
                miss_files.append(pat)
        # 文本类产物（.txt 源文件）没有 JSON 键可查，只核对文件是否在
        json_pats = [p for p in r["files"] if p.endswith((".json", "*.json"))]
        miss_keys = []
        if not miss_files and json_pats:
            have = set()
            for pat in json_pats:
                k, n = _all_json_keys(evdir, pat)
                if n:
                    have |= k
            # 反斜线开头的 pattern 是文件名，这里只比对「带点」的嵌套键与普通键
            miss_keys = [x for x in r["keys"]
                         if "." not in x and x not in have]
        if miss_files:
            out["files"]["%s/%s" % (r["case"], r["check"])] = miss_files
        if miss_keys:
            out["keys"]["%s/%s" % (r["case"], r["check"])] = miss_keys
        if miss_files:
            out["ok"] = False
    return out


# ---------------------------------------------------------------- 导出
def markdown():
    """给「写工具的人」看的清单：一条门禁一节，写清读哪些文件、要哪些字段。"""
    rows = table()
    if not rows:
        return "# 产物字段契约\n\n（未取到核验器源码，无法导出）\n"
    lines = ["# 产物字段契约（自动生成，勿手改）", "",
             "本文件由 `platform/artifact_spec.py` 从 `platform/verifiers_v3.py` 的源码抽取，",
             "列出每条核验型门禁**实际读取**的文件与字段。外部工具按此输出即可被核验；",
             "缺文件或字段时核验记为「核不了」，该项门禁保持未结论，不会算通过。", "",
             "共 %d 条核验门禁。字段为「读了才列」，可多不可少。" % len(rows), ""]
    by_case = {}
    for r in rows:
        by_case.setdefault(r["case"], []).append(r)
    for cid in sorted(by_case):
        lines.append("## %s" % cid)
        lines.append("")
        for r in by_case[cid]:
            lines.append("### %s · %s" % (r["check"], r["fn"]))
            lines.append("")
            if r["rule"]:
                lines.append("- 判据：%s" % r["rule"])
            lines.append("- 读的文件：%s" % ("、".join("`%s`" % x for x in r["files"]) or "—"))
            lines.append("- 读的字段：%s" % ("、".join("`%s`" % x for x in r["keys"]) or "—"))
            if r["declared_files"]:
                lines.append("- 契约里写的产物：%s" % r["declared_files"])
            lines.append("")
    return "\n".join(lines)


def markdown_en():
    """English rendition of the same list.

    结构标签翻成英文；「判据」那一行保留源码里的原文——判据文字的唯一来源是
    verifiers_v3 与目录文件，在这里另抄一份译文必然和源码漂移，所以宁可引用原文。
    """
    rows = table()
    if not rows:
        return "# Artifact Field Contract\n\n(Verifier source unavailable; nothing to export.)\n"
    lines = ["# Artifact Field Contract (generated, do not edit by hand)", "",
             "This file is extracted by `platform/artifact_spec.py` from the source of",
             "`platform/verifiers_v3.py`. It lists the files and fields that each",
             "verifier-type gate **actually reads**. An external tool that produces this",
             "output can be verified; when a file or field is missing the verifier reports",
             "\"cannot check\", the gate stays inconclusive, and it is never counted as a pass.", "",
             "%d verifier gates. Fields are listed because they are read — extra is fine, missing is not."
             % len(rows), "",
             "Check descriptions are quoted verbatim from the source code, which is the single",
             "authoritative copy; translating them here would inevitably drift from it.", ""]
    by_case = {}
    for r in rows:
        by_case.setdefault(r["case"], []).append(r)
    for cid in sorted(by_case):
        lines.append("## %s" % cid)
        lines.append("")
        for r in by_case[cid]:
            lines.append("### %s · %s" % (r["check"], r["fn"]))
            lines.append("")
            if r["rule"]:
                lines.append("- Check: %s" % r["rule"])
            lines.append("- Files read: %s" % ("、".join("`%s`" % x for x in r["files"]) or "—"))
            lines.append("- Fields read: %s" % ("、".join("`%s`" % x for x in r["keys"]) or "—"))
            if r["declared_files"]:
                lines.append("- Artifacts declared in the contract: %s" % r["declared_files"])
            lines.append("")
    return "\n".join(lines)


def main(argv):
    import sys
    args = list(argv[1:])
    lang = "en" if "--lang" in args and "en" in args else "zh"
    if args and args[0] in ("-h", "--help"):
        print("用法：\n  artifact_spec.py                  导出 Markdown 清单到标准输出\n"
              "  artifact_spec.py --lang en        导出英文清单\n"
              "  artifact_spec.py --json           导出 JSON\n"
              "  artifact_spec.py --check <目录> [--case CPU-RUNTIME-01]  核对缺什么")
        return 0
    if args and args[0] == "--check":
        if len(args) < 2:
            print("缺证据目录")
            return 2
        cid = ""
        if "--case" in args:
            cid = args[args.index("--case") + 1]
        res = check_dir(args[1], cid)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0 if res["ok"] else 1
    if args and args[0] == "--json":
        print(json.dumps(table(), ensure_ascii=False, indent=1))
        return 0
    print(markdown_en() if lang == "en" else markdown())
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv))
