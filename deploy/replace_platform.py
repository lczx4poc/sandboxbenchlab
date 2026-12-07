#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""replace_platform.py — 用发布包整机替换旧版平台（旧目录原样存档，不删除）。

与 deploy.py 的区别：deploy.py 是「覆盖式」升级，适合同一版系列的小改；
跨大版本（v2.x → v3.x）目录结构、catalog、数据库口径都变了，覆盖会留下
旧模块和旧表，出问题很难判断是新代码还是旧残留。这里改成整目录替换：

  1. 记录现状（版本、服务、数据量）
  2. 停服务
  3. 旧目录 mv 成 <dir>-archive-<版本>-<日期>
  4. 发布包解到 <dir>
  5. 跑包里的 deploy/install.sh（默认 --profile verify --no-packages）
  6. 验 health / catalog / 服务状态

旧数据跟着旧目录一起进存档，需要回滚时把目录名换回来即可。

用法：
  python deploy/replace_platform.py --host <host-a>
  python deploy/replace_platform.py --host <host-b> --package dist/xxx.tar.gz
  python deploy/replace_platform.py --host <host-a> --keep-old     # 不存档，原地覆盖
  python deploy/replace_platform.py --host <host-a> --dry-run      # 只体检不动手
"""
from __future__ import annotations

import argparse
import glob
import os
import sys
import time

import paramiko

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REMOTE_TAR = "/tmp/sandboxbenchlab-platform-release.tar.gz"


def log(msg):
    print(msg, flush=True)


def run(cli, cmd, timeout=900, quiet=False):
    _i, out, err = cli.exec_command(cmd, timeout=timeout)
    o = out.read().decode("utf-8", "replace")
    e = err.read().decode("utf-8", "replace")
    rc = out.channel.recv_exit_status()
    if not quiet:
        for line in (o.strip().splitlines() if o.strip() else []):
            print("   " + line)
        if e.strip():
            print("   [stderr] " + e.strip()[:800])
    return rc, o, e


def latest_pkg():
    files = sorted(glob.glob(os.path.join(ROOT, "dist", "sandboxbenchlab-platform-v*.tar.gz")))
    return files[-1] if files else ""


def local_version():
    p = os.path.join(ROOT, "VERSION")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return f.read().strip()
    return "?"


def snapshot(cli, appdir):
    log("-- 现状")
    run(cli, "hostname; . /etc/os-release; echo \"$PRETTY_NAME\"; nproc; free -g | sed -n 2p")
    run(cli, "cat %s/VERSION 2>/dev/null | sed 's/^/VERSION /'" % appdir)
    run(cli, "systemctl is-active %s 2>/dev/null | sed 's/^/服务 /'" % "sandboxbenchlab")
    run(cli, "du -sh %s/data %s/evidence 2>/dev/null" % (appdir, appdir))
    run(cli, "ss -ltnp 2>/dev/null | grep -E ':(8000|8080)\\b' || echo '端口 8000/8080 无监听'")


def verify(cli, appdir, port):
    log("-- 验收")
    time.sleep(1)
    rc, out, _ = run(cli, "systemctl is-active sandboxbenchlab", quiet=True)
    log("   服务：%s" % (out.strip() or "未知"))
    rc, out, _ = run(cli, "curl -s -m 5 http://127.0.0.1:%d/api/health" % port, quiet=True)
    log("   health：%s" % (out.strip() or "(无响应)"))
    # 远端那段 python 里有 %d/%s，外层绝不能再套 % 格式化（第一次就是这么崩的），
    # 一律用拼接。
    probe = (
        "curl -s -m 20 http://127.0.0.1:" + str(port) + "/api/catalog | python3 -c '\n"
        "import json,sys\n"
        "d=json.load(sys.stdin)\n"
        "cs=d[\"cases\"]\n"
        "io=[c for c in cs if c[\"id\"]==\"STOR-BLOCK-01\"]\n"
        "print(\"catalog: %d 项 / %d 组 / 计数 %s\" % (len(cs), len(d[\"groups\"]), d[\"counts\"]))\n"
        "if io:\n"
        "    print(\"STOR-BLOCK-01: %s | %s\" % (io[0][\"readiness\"], (io[0].get(\"reason\") or \"\")[:50]))\n"
        "print(\"档位: %s\" % (d.get(\"tier\") or {}).get(\"id\"))\n"
        "'"
    )
    rc, out, _ = run(cli, probe, quiet=True)
    log("   " + (out.strip().replace("\n", "\n   ") or "(catalog 取不到)"))
    # curl 的 -w 里是 %{http_code}，同样不能被外层 % 吃掉，拼接写
    rc, out, _ = run(cli, "curl -s -o /dev/null -w '%{http_code} %{size_download}' -m 10 http://127.0.0.1:"
                     + str(port) + "/", quiet=True)
    log("   首页：%s" % out.strip())
    run(cli, "ls /opt/sandboxbenchlab/bin 2>/dev/null | head -5 | sed 's/^/   资产 /'")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--user", default="root")
    ap.add_argument("--password", default=os.environ.get("SANDBOXBENCHLAB_SSH_PASSWORD", ""),
                    help="SSH 口令；不传则读环境变量 SANDBOXBENCHLAB_SSH_PASSWORD")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--dir", default="/opt/sandboxbenchlab")
    ap.add_argument("--package", default="")
    ap.add_argument("--profile", default="verify", choices=["verify", "full"])
    ap.add_argument("--with-packages", action="store_true",
                    help="让 install.sh 走系统包安装（默认不装，机器上依赖已齐）")
    ap.add_argument("--keep-old", action="store_true", help="不存档，原地覆盖（同系列小升级用）")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    pkg = args.package or latest_pkg()
    if not os.path.exists(pkg):
        sys.exit("找不到发布包：%s" % pkg)
    log("发布包：%s（%.1f KiB）本机 VERSION=%s" % (
        os.path.basename(pkg), os.path.getsize(pkg) / 1024.0, local_version()))

    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    if not args.password:
        raise SystemExit("未提供 SSH 口令。用 --password 传，或先 export SANDBOXBENCHLAB_SSH_PASSWORD=…")
    log("连接 %s@%s" % (args.user, args.host))
    cli.connect(args.host, 22, args.user, args.password, timeout=15, banner_timeout=30)

    snapshot(cli, args.dir)
    if args.dry_run:
        log("-- dry-run，未做任何变更")
        cli.close()
        return

    # 旧版本号用于存档命名
    _rc, out, _ = run(cli, "cat %s/VERSION 2>/dev/null" % args.dir, quiet=True)
    old_ver = out.strip() or "unknown"
    stamp = time.strftime("%Y%m%d-%H%M%S")

    log("-- 停服务")
    run(cli, "systemctl stop sandboxbenchlab 2>/dev/null; true")

    if not args.keep_old:
        arch = "%s-archive-v%s-%s" % (args.dir.rstrip("/"), old_ver, stamp)
        log("-- 存档旧目录 → %s" % arch)
        rc, _o, _e = run(cli, "mv %s %s && echo MOVED" % (args.dir, arch))
        if rc != 0:
            sys.exit("旧目录存档失败，中止（未做任何破坏）")
        made_archive = arch
    else:
        made_archive = ""

    log("-- 解包到 %s" % args.dir)
    run(cli, "mkdir -p %s" % args.dir)
    sftp = cli.open_sftp()
    sftp.put(pkg, REMOTE_TAR)
    sftp.close()
    rc, _o, _e = run(cli, "tar -xzf %s -C %s --strip-components=1 && echo EXTRACT_OK" % (REMOTE_TAR, args.dir))
    if rc != 0:
        sys.exit("解包失败；旧目录仍在 %s" % (made_archive or args.dir))
    run(cli, "cat %s/VERSION | sed 's/^/新 VERSION /'" % args.dir)

    log("-- 安装（--profile %s%s）" % (args.profile, "" if args.with_packages else " --no-packages"))
    extra = "" if args.with_packages else " --no-packages"
    rc, _o, _e = run(cli, "cd %s && bash deploy/install.sh --port %d --profile %s%s"
                     % (args.dir, args.port, args.profile, extra), timeout=1800)
    log("   install.sh 退出码 %d" % rc)

    verify(cli, args.dir, args.port)

    log("-- 完成")
    if made_archive:
        log("   旧版存档：%s（回滚：停服务 → mv 回来）" % made_archive)
    log("   访问：http://%s:%d" % (args.host, args.port))
    cli.close()


if __name__ == "__main__":
    main()
