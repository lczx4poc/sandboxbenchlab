#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""evidence.py — 证据落盘、SHA 索引、封存。

规则：库只存指针，原始字节一律落文件并算 SHA；封存后只读，
补测只能新建 Run。这条用文件权限实现，不只靠界面约束。
"""
from __future__ import annotations

import hashlib, json, os, shutil, stat, time, zipfile


def sha256_file(path, chunk=1048576):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def sha256_text(text):
    if isinstance(text, str):
        text = text.encode("utf-8")
    return hashlib.sha256(text).hexdigest()


class Store(object):
    def __init__(self, root):
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def ensure(self, *parts):
        p = self.path(*parts)
        os.makedirs(p, exist_ok=True)
        return p

    def put(self, rel, content):
        full = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        if isinstance(content, (dict, list)):
            content = json.dumps(content, ensure_ascii=False, indent=1)
        mode = "wb" if isinstance(content, bytes) else "w"
        if mode == "wb":
            with open(full, mode) as f:
                f.write(content)
        else:
            with open(full, mode, encoding="utf-8") as f:
                f.write(content)
        size = os.path.getsize(full)
        return {"path": rel.replace("\\", "/"), "bytes": size, "sha256": sha256_file(full)}

    def tree(self):
        items = []
        for dirpath, _dirnames, filenames in os.walk(self.root):
            for name in filenames:
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, self.root).replace("\\", "/")
                if rel in ("index.json", "index.sha256"):
                    continue
                items.append({"path": rel, "bytes": os.path.getsize(full),
                              "sha256": sha256_file(full)})
        items.sort(key=lambda x: x["path"])
        return items


def build_index(root):
    store = Store(root)
    items = store.tree()
    index = {"root": os.path.basename(os.path.abspath(root)),
             "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
             "count": len(items), "files": items}
    with open(os.path.join(root, "index.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=1)
    digest = sha256_file(os.path.join(root, "index.json"))
    with open(os.path.join(root, "index.sha256"), "w", encoding="utf-8") as f:
        f.write("%s  index.json\n" % digest)
    return index, digest


def freeze(root):
    """封存为只读。失败不抛错（Windows/跨设备），返回是否完全成功。"""
    ok = True
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        try:
            os.chmod(dirpath, 0o555)
        except Exception:  # noqa: BLE001
            ok = False
        for name in filenames:
            try:
                os.chmod(os.path.join(dirpath, name), 0o444)
            except Exception:  # noqa: BLE001
                ok = False
    return ok


def readable(root):
    """反向：打包或补写前恢复可写。"""
    for dirpath, _dirnames, filenames in os.walk(root):
        try:
            os.chmod(dirpath, 0o755)
        except Exception:  # noqa: BLE001
            pass
        for name in filenames:
            try:
                os.chmod(os.path.join(dirpath, name), 0o644)
            except Exception:  # noqa: BLE001
                pass


def zip_dir(root, out_path, include_root=True):
    base = os.path.dirname(os.path.abspath(root))
    name = os.path.basename(os.path.abspath(root))
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for dirpath, _dirnames, filenames in os.walk(root):
            for f in filenames:
                full = os.path.join(dirpath, f)
                rel = os.path.relpath(full, base if include_root else root)
                zf.write(full, rel)
    return out_path


def verify_index(root):
    """抽样或全量重算，返回不一致清单。"""
    idx_path = os.path.join(root, "index.json")
    if not os.path.exists(idx_path):
        return {"ok": False, "error": "no index.json", "mismatch": []}
    with open(idx_path, encoding="utf-8") as f:
        idx = json.load(f)
    bad, missing = [], []
    for item in idx.get("files", []):
        full = os.path.join(root, item["path"])
        if not os.path.exists(full):
            missing.append(item["path"])
            continue
        if sha256_file(full) != item["sha256"]:
            bad.append(item["path"])
    return {"ok": not bad and not missing, "mismatch": bad, "missing": missing,
            "count": len(idx.get("files", []))}
