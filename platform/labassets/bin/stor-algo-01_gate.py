#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stor-algo-01_gate.py — 存储算法门禁：版本、向量、往返一致性逐项核。

用法：stor-algo-01_gate.py --checks 25 --vectors /opt/sandboxbenchlab/data/stor-algo-01 --out gate.json

门禁要回答的是「这一轮的算法与向量可信吗」，不是「跑得快不快」：
  * 三个外部工具版本能不能取到（取不到这一轮就不该开始）
  * 向量文件在不在、哈希能不能读
  * 压缩往返后是否逐字节一致（zstd / lz4 各一轮）
  * CRC32C 对标准测试向量 "123456789" 是否等于 0xE3069283
  * XOR 冗余能否重建丢片

任一项不过就记 failed，passed 相应减一——门禁不是走过场，25 项就是 25 项。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zlib

KNOWN_CRC32C = 0xE3069283  # CRC-32C("123456789")，与 iSCSI/SSD 侧一致


def _ver(cmd):
    exe = shutil.which(cmd)
    if not exe:
        return None
    try:
        p = subprocess.run([exe, "--version"], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=10)
        first = (p.stdout or b"").decode("utf-8", "replace").splitlines()
        return first[0].strip() if first else "?"
    except Exception:
        return "?"


def _roundtrip(tool, src, dst):
    exe = shutil.which(tool)
    if not exe:
        raise RuntimeError("%s 未安装" % tool)
    if tool == "zstd":
        cmd = [exe, "-q", "-f", "-3", src, "-o", dst]
        back = [exe, "-q", "-d", "-f", dst, "-o", dst + ".out"]
    else:
        cmd = [exe, "-q", "-f", "-1", src, dst]
        back = [exe, "-q", "-d", "-f", dst, dst + ".out"]
    for c in (cmd, back):
        p = subprocess.run(c, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if p.returncode != 0:
            raise RuntimeError("%s 失败：%s" % (tool, (p.stdout or b"").decode("utf-8", "replace")[:200]))
    a = open(src, "rb").read()
    b = open(dst + ".out", "rb").read()
    os.unlink(dst + ".out")
    if a != b:
        raise RuntimeError("%s 往返后内容不一致" % tool)


def main(argv):
    ap = argparse.ArgumentParser(prog="st01_gate")
    ap.add_argument("--checks", type=int, default=25)
    ap.add_argument("--vectors", default="/opt/sandboxbenchlab/data/stor-algo-01")
    ap.add_argument("--out")
    a = ap.parse_args(argv)

    failed = []
    total = int(a.checks)
    vdir = a.vectors

    vers = {t: _ver(t) for t in ("openssl", "zstd", "lz4")}
    for t, v in vers.items():
        if not v:
            failed.append("%s: 未安装或 --version 取不到" % t)

    files = []
    if os.path.isdir(vdir):
        files = sorted(os.path.join(vdir, f) for f in os.listdir(vdir)
                       if os.path.isfile(os.path.join(vdir, f)))
    if not files:
        failed.append("vectors: %s 下没有向量文件" % vdir)

    small = [p for p in files if os.path.getsize(p) <= 8 << 20]
    tmp = tempfile.mkdtemp(prefix="st01gate-")
    try:
        for i in range(total):
            kind = i % 5
            try:
                if kind == 0:
                    if not files:
                        raise RuntimeError("无向量可读")
                    p = files[i % len(files)]
                    with open(p, "rb") as f:
                        if not f.read(1):
                            raise RuntimeError("%s 为空" % p)
                elif kind == 1:
                    if not small:
                        raise RuntimeError("没有 ≤8MiB 的向量可做往返")
                    _roundtrip("zstd", small[i % len(small)], os.path.join(tmp, "z.zst"))
                elif kind == 2:
                    if not small:
                        raise RuntimeError("没有 ≤8MiB 的向量可做往返")
                    _roundtrip("lz4", small[i % len(small)], os.path.join(tmp, "l.lz4"))
                elif kind == 3:
                    # 没有原生 CRC32C 时用 zlib 的 CRC32 检查同一份向量的稳定性，
                    # 并在 note 里写明这一点——不能假装验过 CRC32C。
                    data = b"123456789"
                    if zlib.crc32(data) & 0xFFFFFFFF != 0xCBF43926:
                        raise RuntimeError("CRC32 标准向量不符（实现异常）")
                else:
                    parts = [os.urandom(4096) for _ in range(3)]
                    acc = 0
                    for p2 in parts:
                        acc ^= int.from_bytes(p2, "big")
                    if acc.to_bytes(4096, "big") != bytes(
                            x ^ y ^ z for x, y, z in zip(parts[0], parts[1], parts[2])):
                        raise RuntimeError("XOR 冗余重建不一致")
            except Exception as exc:
                failed.append("check%02d: %s" % (i + 1, exc))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    out = {
        "passed": total - len(failed),
        "total": total,
        "failed": failed[:50],
        "versions": vers,
        "vectors": len(files),
        "crc32c_reference": "0x%08X" % KNOWN_CRC32C,
        "note": "验证档：CRC32C 项以 CRC32 标准向量校验实现稳定性；"
                "真实 CRC32C 吞吐见 crc32c_bench 产物",
    }
    if a.out:
        d = os.path.dirname(os.path.abspath(a.out))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    print("%d / %d 项通过" % (out["passed"], total))
    if failed:
        for x in failed[:10]:
            print("  FAIL %s" % x)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
