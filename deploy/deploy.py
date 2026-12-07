#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""deploy.py — 把工作区的平台代码打包上传到被测机并重启服务。

用法：
  python deploy/deploy.py                      # 上传 + 重启
  python deploy/deploy.py --install            # 额外装包 + 建基础镜像（首次）
  python deploy/deploy.py --host <host-a> --user root --password xxx
"""
from __future__ import annotations

import argparse, io, os, sys, tarfile, time

try:
    import paramiko
except ImportError:
    sys.exit("需要 paramiko：pip install paramiko")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INCLUDE = ["platform", "web", "catalog", "tools", "deploy", "docs"]
# 根目录的单文件也要带过去：版本号与说明书在测试机上看不到，排障时很麻烦
INCLUDE_FILES = ["VERSION", "README.md", "install.sh", "start.sh"]
EXCLUDE_DIRS = {"__pycache__", ".git", "data", "evidence"}
EXCLUDE_EXT = {".pyc", ".pyo"}


def _add(tf, full, rel):
    info = tf.gettarinfo(full, arcname=rel)
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    with open(full, "rb") as f:
        data = f.read()
    # 统一行尾：Windows 上编辑过的脚本带 CRLF，到 Linux 会直接报错
    if os.path.splitext(full)[1] in {".sh", ".py", ".html", ".json", ".md", ".service"} \
            or os.path.basename(full) == "VERSION":
        data = data.replace(b"\r\n", b"\n")
        info.size = len(data)
    tf.addfile(info, io.BytesIO(data))


def make_tar():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for top in INCLUDE:
            base = os.path.join(ROOT, top)
            if not os.path.exists(base):
                continue
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
                for name in filenames:
                    if os.path.splitext(name)[1] in EXCLUDE_EXT:
                        continue
                    full = os.path.join(dirpath, name)
                    _add(tf, full, os.path.relpath(full, ROOT).replace("\\", "/"))
        for name in INCLUDE_FILES:
            full = os.path.join(ROOT, name)
            if os.path.exists(full):
                _add(tf, full, name)
    buf.seek(0)
    return buf


def run(client, cmd, timeout=600, quiet=False):
    stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    rc = stdout.channel.recv_exit_status()
    if not quiet:
        if out.strip():
            print(out.strip())
        if err.strip():
            print("[stderr] " + err.strip()[:1500])
    return rc, out, err


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("SANDBOXBENCHLAB_HOST", ""),
                    help="被测机地址；不传则读环境变量 SANDBOXBENCHLAB_HOST")
    ap.add_argument("--user", default="root")
    ap.add_argument("--password", default=os.environ.get("SANDBOXBENCHLAB_SSH_PASSWORD", ""),
                    help="SSH 口令；不传则读环境变量 SANDBOXBENCHLAB_SSH_PASSWORD")
    ap.add_argument("--dir", default="/opt/sandboxbenchlab")
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--refresh-assets", action="store_true",
                    help="透传给 install.sh：覆盖现场改过的 /opt/sandboxbenchlab 资产（先备份 .bak）")
    ap.add_argument("--restart", action="store_true", default=True)
    args = ap.parse_args()
    if not args.host:
        ap.error("需要 --host <被测机地址>，或先设环境变量 SANDBOXBENCHLAB_HOST")

    print("打包 %s" % ROOT)
    tar = make_tar()
    size = len(tar.getbuffer())
    print("包大小 %.1f KiB" % (size / 1024.0))

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    if not args.password:
        raise SystemExit("未提供 SSH 口令。用 --password 传，或先 export SANDBOXBENCHLAB_SSH_PASSWORD=…")
    print("连接 %s@%s" % (args.user, args.host))
    client.connect(args.host, 22, args.user, args.password, timeout=15, banner_timeout=30)

    run(client, "mkdir -p %s" % args.dir)
    sftp = client.open_sftp()
    remote_tar = "/tmp/sandboxbenchlab.tar.gz"
    with sftp.file(remote_tar, "wb") as f:
        f.write(tar.read())
    sftp.close()
    print("已上传 %s" % remote_tar)

    rc, _, _ = run(client, "tar -xzf %s -C %s && echo EXTRACT_OK" % (remote_tar, args.dir))
    if rc != 0:
        sys.exit("解包失败")

    # 保留运行数据：清理解包时可能覆盖的 __pycache__
    run(client, "find %s -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null; true" % args.dir,
        quiet=True)

    if args.install:
        inst = "bash %s/deploy/install.sh" % args.dir
        if args.refresh_assets:
            inst += " --refresh-assets"
        run(client, inst, timeout=1800)

    if args.restart:
        rc, out, _ = run(client, "systemctl restart sandboxbenchlab && sleep 2 && systemctl is-active sandboxbenchlab")
        if "active" not in out:
            print("服务未激活，尝试前台检查日志：")
            run(client, "tail -40 /var/log/sandboxbenchlab.log 2>/dev/null || true")

    time.sleep(1)
    rc, out, _ = run(client, "curl -s -m 5 http://127.0.0.1:8000/api/health")
    print("health: %s" % (out.strip() or "(空)"))
    client.close()
    print("完成：http://%s:8000" % args.host)


if __name__ == "__main__":
    main()
