# -*- coding: utf-8 -*-
"""远程执行一条命令，返回 (rc, out, err)。供本地调试取现场证据用。

口令不写在源码里：从 SANDBOXBENCHLAB_SSH_PASSWORD 读，没设就问一次（不落盘）。
这样这个文件可以跟着发布包走，也不会把现场口令抄进仓库。
"""
import getpass
import os
import sys

import paramiko


def _password():
    p = os.environ.get("SANDBOXBENCHLAB_SSH_PASSWORD")
    if p:
        return p
    # 非交互场景（CI、管道）拿不到输入就别卡住，直接报错让人设环境变量。
    if not sys.stdin.isatty():
        raise SystemExit("未设置 SANDBOXBENCHLAB_SSH_PASSWORD，且当前非交互，无法输入口令")
    return getpass.getpass("SSH 口令：")


def run(host, cmd, password=None, user=None, timeout=120):
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(host, 22, user or os.environ.get("SANDBOXBENCHLAB_SSH_USER", "root"),
              password or _password(), timeout=15, banner_timeout=30)
    try:
        _in, out, err = c.exec_command(cmd, timeout=timeout)
        rc = out.channel.recv_exit_status()
        return rc, out.read().decode("utf-8", "replace"), err.read().decode("utf-8", "replace")
    finally:
        c.close()


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("用法：_remote.py <host> <command>")
    rc, o, e = run(sys.argv[1], sys.argv[2])
    sys.stdout.write(o)
    if e.strip():
        sys.stderr.write(e)
    sys.exit(rc)
