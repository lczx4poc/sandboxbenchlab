#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""task_index.py — 清点任务分母与指纹状态。

用例第 1 步用它把「这轮到底有多少项」写进证据：
只报通过数不报分母，读者无法判断 80 分是 100 项里的 80 还是 200 项里的 80。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys


def _sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv):
    ap = argparse.ArgumentParser(prog="task_index.py")
    ap.add_argument("--root", required=True)
    ap.add_argument("--out")
    ap.add_argument("--count", action="store_true",
                    help="只打印任务数，供重定向到 task-count.txt")
    a = ap.parse_args(argv)

    tdir = os.path.join(a.root, "tasks")
    if not os.path.isdir(tdir):
        print("任务目录不存在：%s" % tdir, file=sys.stderr)
        return 2

    items = []
    for name in sorted(os.listdir(tdir)):
        d = os.path.join(tdir, name)
        spec_p = os.path.join(d, "task.json")
        if not os.path.isfile(spec_p):
            continue
        with open(spec_p, encoding="utf-8") as f:
            spec = json.load(f)
        impl = os.path.join(d, "impl.py")
        ok = os.path.isfile(impl) and spec.get("sha256") == _sha_file(impl)
        items.append({"id": spec.get("id") or name, "kind": spec.get("kind"),
                      "fingerprint_ok": ok})

    if a.count:
        # 只打数字：这一步的产物是 task-count.txt，混进说明文字就没法当分母用
        print(len(items))
        return 0

    out = {"root": a.root, "count": len(items),
           "fingerprint_ok": sum(1 for x in items if x["fingerprint_ok"]),
           "kinds": {}}
    for x in items:
        k = x.get("kind") or "?"
        out["kinds"][k] = out["kinds"].get(k, 0) + 1
    if a.out:
        d = os.path.dirname(os.path.abspath(a.out))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    print("任务 %d 项，指纹一致 %d 项，分布 %s" % (
        out["count"], out["fingerprint_ok"], out["kinds"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
