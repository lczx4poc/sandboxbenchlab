#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""baseline_v3.py — 开测登记值的命令行入口。

用法（在项目根目录执行）：

    python tools/baseline_v3.py list                  # 哪些用例要登记、登记了几项
    python tools/baseline_v3.py show SYS-HW-AUDIT-01             # 看某条已登记的内容
    python tools/baseline_v3.py init SYS-HW-AUDIT-01             # 建骨架（值留空，不会覆盖已有值）
    python tools/baseline_v3.py capture SYS-HW-AUDIT-01          # 从本机采集 machine-id / boot-id
    python tools/baseline_v3.py set MEM-BANDWIDTH-01 stream_src_sha256=<sha> [stream_cflags=...]
    python tools/baseline_v3.py set VEC-EMBED-01 mrr_tol=0.01 ndcg_tol=0.01
    python tools/baseline_v3.py set HPC-LINPACK-01 hpl_make_required='["-DFP64"]'
    python tools/baseline_v3.py set CPU-BUILD-01 equivalence_note=... --overwrite --reason "..."

默认证据根目录是 ./evidence；平台部署在别处时用 --root 指定。

注意 set 的行为：已存在且值不同的键默认**拒绝写入**，必须加 --overwrite 并给
--reason。这不是麻烦，是防止事后把「不一致」改成「一致」——那个动作应该留痕。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "platform"))

import baseline_v3 as B  # noqa: E402


def _parse_value(raw):
    """能当 JSON 解析就当 JSON（支持列表、数字、布尔），否则当字符串。"""
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def cmd_list(args):
    rows = []
    for cid in sorted(B.REQUIRED):
        cur = B.load(args.root, cid)
        need = list(B.REQUIRED[cid].keys())
        has = [k for k in need if cur.get(k) not in (None, "", [], {})]
        rows.append((cid, len(has), len(need), B.summary(args.root, cid)))
    print("证据根目录：%s" % os.path.abspath(args.root))
    print("%-6s %-8s %s" % ("用例", "登记", "状态"))
    for cid, n, total, text in rows:
        flag = "OK " if n == total else "缺  "
        print("%-6s %-8s %s%s" % (cid, "%d/%d" % (n, total), flag, text))
    missing = [r[0] for r in rows if r[1] < r[2]]
    print()
    print("需要登记 %d 项，齐全 %d 项%s" % (
        len(rows), len(rows) - len(missing),
        "，未齐：" + "、".join(missing) if missing else ""))
    return 0 if not missing else 1


def cmd_show(args):
    cur = B.load(args.root, args.case)
    if not cur:
        print("%s 尚未登记（%s）" % (args.case, B.path(args.root, args.case)))
        return 1
    print(json.dumps(cur, ensure_ascii=False, indent=1))
    need = B.REQUIRED.get(args.case) or {}
    if need:
        print()
        print("登记项说明：")
        for k, desc in need.items():
            state = "已填" if cur.get(k) not in (None, "", [], {}) else "未填"
            print("  %-20s %-4s %s" % (k, state, desc))
    return 0


def cmd_init(args):
    sk = B.skeleton(args.case)
    if not sk:
        print("%s 不需要开测登记值" % args.case)
        return 0
    B.save(args.root, args.case, sk)
    print("已建骨架：%s" % B.path(args.root, args.case))
    for k, desc in (B.REQUIRED.get(args.case) or {}).items():
        print("  %-20s %s" % (k, desc))
    return 0


def cmd_capture(args):
    """从本机采集：只做 SYS-HW-AUDIT-01 这类「读本机身份」的项，别的采集不了就明说。"""
    if args.case != "SYS-HW-AUDIT-01":
        print("%s 的登记值不能从本机采集（需要源码哈希、参考输出或容差），"
              "请用 set 逐项登记" % args.case)
        return 2
    data = {}
    for key, path in (("machine_id", "/etc/machine-id"),
                      ("boot_id", "/proc/sys/kernel/random/boot_id")):
        try:
            with open(path, encoding="utf-8") as f:
                data[key] = f.read().strip()
        except OSError as exc:
            print("读不到 %s：%s" % (path, exc))
    if not data:
        print("本机没有 machine-id / boot_id（非 Linux？），请在目标机上执行")
        return 2
    merged, refused = B.save(args.root, args.case, data)
    for k, v in data.items():
        print("  %-12s %s" % (k, v))
    if refused:
        print("拒绝覆盖（值已存在且不同）：%s" % "、".join(refused))
        return 1
    print("已登记到 %s" % B.path(args.root, args.case))
    return 0


def cmd_set(args):
    pairs = {}
    for item in args.pairs:
        if "=" not in item:
            print("参数格式应为 key=value：%s" % item)
            return 2
        k, v = item.split("=", 1)
        pairs[k.strip()] = _parse_value(v.strip())
    merged, refused = B.save(args.root, args.case, pairs,
                             overwrite=args.overwrite, reason=args.reason)
    for k, v in pairs.items():
        print("  %-20s %s" % (k, v if not isinstance(v, (list, dict)) else
                              json.dumps(v, ensure_ascii=False)))
    if refused:
        print()
        print("拒绝覆盖：%s" % "、".join(refused))
        print("这些键已有不同的值。中途改基线等于中途改判据，确需修改请加 "
              "--overwrite --reason \"原因\"，改动会记进 _changes。")
        return 1
    print("已写入 %s" % B.path(args.root, args.case))
    return 0


def main():
    ap = argparse.ArgumentParser(description="v3 开测登记值（基线）管理")
    ap.add_argument("--root", default=os.path.join(ROOT, "evidence"),
                    help="证据根目录，默认 ./evidence")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("list", help="列出需要登记的用例与状态")
    p.set_defaults(fn=cmd_list)

    p = sub.add_parser("show", help="查看某条已登记内容")
    p.add_argument("case")
    p.set_defaults(fn=cmd_show)

    p = sub.add_parser("init", help="建骨架")
    p.add_argument("case")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("capture", help="从本机采集（仅 SYS-HW-AUDIT-01）")
    p.add_argument("case")
    p.set_defaults(fn=cmd_capture)

    p = sub.add_parser("set", help="登记键值")
    p.add_argument("case")
    p.add_argument("pairs", nargs="+", help="key=value，可多个")
    p.add_argument("--overwrite", action="store_true", help="允许覆盖已有值")
    p.add_argument("--reason", default="", help="覆盖原因，会记进 _changes")
    p.set_defaults(fn=cmd_set)

    args = ap.parse_args()
    if not getattr(args, "fn", None):
        ap.print_help()
        return 0
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
