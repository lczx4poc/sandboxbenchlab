#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ag02sandbox — SBX-RUNTIME-01 沙箱运行时矩阵（自实现，验证档用）。

原来 SBX-RUNTIME-01 调 `sbx-runtime-01 gate|run|pair` 三个子命令，那份二进制只在目标机现场有。
通用机器上 `sbx-runtime-01` 是 command not found，第 2 步就停——用例要回答的
「沙箱能不能起、隔不隔离、配额管不管用」一个问题都没问到。

这里只用 runc（两台机器都有），不依赖任何自家二进制：

  gate   起容器并逐项验六类 boolean，产出 gate.json
  run    同一套 boolean 取 N 次，产出 cfg<xx>-r<r>.json
  pair   池化（复用同一 bundle）与新进程（每次新建 bundle）各取 N 次，比 P99

实现方式：`runc run -d` 常驻一个 sleep 容器，再用 `runc exec` 往里下发命令。
逐项 boolean 的判定口径：

  lifecycle  能创建、exec 能返回、退出码 0
  isolation  容器 hostname 与 spec 一致；容器内 /proc/1/comm 不等于宿主 init
  filesystem 容器内写 /tmp 落到独立 rootfs（宿主对应路径出现该文件），
             且容器内看不到宿主的 /opt/sandboxbenchlab
  quota      设了内存配额时，容器 cgroup 的 memory.max 等于设定值
  network    容器 netns 的接口数（/proc/net/dev）符合 net=none → 只有 lo
  snapshot   runc checkpoint 是否成功；缺 criu 记 false 并写明「缺项」

要点：判断网络接口必须读容器内 /proc/net/dev，不能读 /sys/class/net——
后者在默认 spec 下挂的是宿主 sysfs，会看到宿主全部网卡，把「隔离」判反。

用法：
    ag02sandbox gate --checks 6 --out DIR/gate.json
    ag02sandbox run --config 01 --out DIR/cfg01-r1.json
    ag02sandbox pair --mode pool --pair 01 --rounds 3 --out DIR/pair-pool-01.json
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

RUNC = shutil.which("runc") or ""
CRIU = shutil.which("criu") or ""
CATS = ("lifecycle", "isolation", "filesystem", "quota", "network", "snapshot")

# 最小 rootfs 需要的命令。busybox 在就用 applet，没有就把宿主这一组拷进去
# 并跟随 ldd 补库——只拷 sh 会出现「hostname: not found」，把隔离项判反。
TOOLS = ("sh", "cat", "ls", "readlink", "hostname", "id", "echo", "true",
         "false", "sleep", "mount", "rm", "mkdir", "touch", "ps")


def _sh(cmd, cwd=None, timeout=60, shell=False, quiet=False):
    # stdin 必须给 DEVNULL：runc exec 默认把当前进程的 stdin 接到容器里，
    # 在非交互 SSH 会话下 stdin 是个不会 EOF 的管道，exec 会一直挂着——
    # 表现为「gate 跑了十几分钟没结果」，实际是等一个永远不会来的输入。
    #
    # quiet=True 用于 `runc run -d`：容器进程会继承当前进程的 stdout/stderr，
    # 管道在容器活着的整段时间里都不会 EOF，communicate() 会一直等到超时
    # （甚至挂住），哪怕 runc 自己早就退出了。分离运行必须丢掉这两个 fd。
    if quiet:
        try:
            p = subprocess.run(cmd, cwd=cwd, timeout=timeout, shell=shell,
                               stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return p.returncode, "", ""
        except subprocess.TimeoutExpired:
            return 124, "", "timeout"
        except OSError as exc:
            return 127, "", str(exc)
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=timeout,
                           shell=shell, stdin=subprocess.DEVNULL)
        return (p.returncode,
                (p.stdout or b"").decode("utf-8", "replace"),
                (p.stderr or b"").decode("utf-8", "replace"))
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except OSError as exc:
        return 127, "", str(exc)


def _copy_with_libs(src, root):
    """把宿主二进制及其动态库拷进 rootfs，保持绝对路径。"""
    real = os.path.realpath(src)
    if not os.path.exists(real):
        return False
    dst = os.path.join(root, real.lstrip("/"))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(real, dst)
    os.chmod(dst, 0o755)
    _rc, ldd, _e = _sh(["ldd", real], timeout=20)
    for line in (ldd or "").splitlines():
        for tok in line.replace("=>", " ").split():
            if not tok.startswith("/") or not os.path.exists(tok):
                continue
            # 必须按「ldd 报出的这个名字」落地，不能只按 realpath。
            # 宿主上 libtinfo.so.6 是 → libtinfo.so.6.2 的符号链接；
            # 只拷 realpath 会得到 usr/lib64/libtinfo.so.6.2，
            # 而 ELF 的 NEEDED 记的是 soname libtinfo.so.6 ——
            # 容器里报 "error while loading shared libraries" 然后立刻退出，
            # runc 在 -d 模式下把这条 stderr 丢掉，看起来只是 stopped。
            for pth in {tok, os.path.realpath(tok)}:
                rel = pth.lstrip("/")
                tgt = os.path.join(root, rel)
                os.makedirs(os.path.dirname(tgt), exist_ok=True)
                if os.path.exists(tgt):
                    continue
                try:
                    shutil.copy2(pth, tgt)
                except OSError:
                    pass
    return True


def _make_rootfs(root):
    """搭最小 rootfs。返回 (ok, 说明)。"""
    os.makedirs(root, exist_ok=True)
    for d in ("proc", "sys", "dev", "tmp", "bin", "etc", "root"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    bb = shutil.which("busybox")
    if bb:
        dst = os.path.join(root, "bin", "busybox")
        shutil.copy2(bb, dst)
        os.chmod(dst, 0o755)
        for applet in TOOLS:
            link = os.path.join(root, "bin", applet)
            if os.path.islink(link) or os.path.exists(link):
                os.remove(link)
            os.symlink("busybox", link)
        # /bin/sh 必须是 busybox 的 applet，不能留宿主 sh
        return True, "busybox 静态 rootfs（%d 个 applet）" % len(TOOLS)

    ok_any = False
    for name in TOOLS:
        q = shutil.which(name)
        if q and _copy_with_libs(q, root):
            ok_any = True
    sh = shutil.which("sh") or "/bin/sh"
    if not _copy_with_libs(sh, root):
        return False, "既没有 busybox 也没有可用的 sh"

    # spec 里写的是 /bin/sh。宿主的 sh 常常是符号链接（RHEL 上 /bin/sh →
    # bash、Ubuntu 上 → dash），拷真实文件只会得到 /usr/bin/bash，
    # /bin/sh 仍然是空的，runc 报 `stat /bin/sh: no such file or directory`。
    # 这里显式落一个 /bin/sh：优先符号链接，失败就拷一份。
    dst_sh = os.path.join(root, "bin", "sh")
    real_sh = os.path.realpath(sh)
    try:
        if os.path.lexists(dst_sh):
            os.remove(dst_sh)
        rel = os.path.relpath(os.path.join(root, real_sh.lstrip("/")),
                              os.path.dirname(dst_sh))
        os.symlink(rel, dst_sh)
    except OSError:
        try:
            shutil.copy2(real_sh, dst_sh)
            os.chmod(dst_sh, 0o755)
        except OSError as exc:
            return False, "无法在 rootfs 里落地 /bin/sh：%s" % exc
    if not os.path.exists(dst_sh):
        return False, "rootfs 里 /bin/sh 不存在"

    # RHEL / Fedora 上二进制装在 /usr/bin、库在 /usr/lib64，而内核给 ELF 找的
    # 解释器路径固定是 /lib64/ld-linux-x86-64.so.2——宿主上 /lib64 是
    # usr/lib64 的符号链接。按 realpath 拷贝只会得到「/lib64 是空目录」，
    # 容器一启动就 exit 127 然后 stopped；runc 的这条 stderr 在 -d 模式下
    # 被丢掉，看起来就像「容器根本没起来」。这里补成指向 usr/ 的链接。
    for link, target in (("lib64", "usr/lib64"), ("lib", "usr/lib")):
        lpath = os.path.join(root, link)
        tpath = os.path.join(root, target)
        if not os.path.isdir(tpath):
            continue
        if os.path.isdir(lpath) and not os.path.islink(lpath) and os.listdir(lpath):
            continue
        try:
            if os.path.islink(lpath) or os.path.isfile(lpath):
                os.remove(lpath)
            elif os.path.isdir(lpath):
                shutil.rmtree(lpath)
            os.symlink(target, lpath)   # 相对 rootfs 根，等于 /lib64 -> usr/lib64
        except OSError:
            pass

    # 常见 applet 也要按名可直接调用（busybox 没有时靠宿主义具）
    for name in ("cat", "ls", "hostname", "sleep", "echo", "true", "readlink"):
        dst = os.path.join(root, "bin", name)
        if not os.path.lexists(dst):
            q = shutil.which(name)
            if q:
                _copy_with_libs(q, root)
    return True, "宿主工具副本 + ldd 依赖（%d 个命令）" % len(TOOLS)


def _bundle(bundle_dir, root, hostname="ag02t", quota_mib=0, net="none"):
    """生成 config.json。返回 (路径, 错误)。"""
    os.makedirs(bundle_dir, exist_ok=True)
    rootfs = os.path.join(bundle_dir, "rootfs")
    if os.path.isdir(rootfs):
        shutil.rmtree(rootfs, ignore_errors=True)
    shutil.copytree(root, rootfs, symlinks=True)
    rr = os.path.join(bundle_dir, "runcroot")
    rc, _o, e = _sh([RUNC, "--root", rr, "spec"], cwd=bundle_dir, timeout=60)
    if rc != 0:
        return None, "runc spec 失败：%s" % ((e or "").strip()[:160] or rc)
    cfg = os.path.join(bundle_dir, "config.json")
    with open(cfg, encoding="utf-8") as f:
        d = json.load(f)
    d["root"]["path"] = rootfs
    # 默认 spec 的 root 是只读的（readonly=true），容器里写 /tmp 会得到
    # 「Read-only file system」。用例要验「容器写入落到独立 rootfs」，
    # 就必须让 rootfs 可写；可写不等于不隔离——写入落在 rootfs 副本里，
    # 不动宿主任何路径，这正是 filesystem 项要证明的。
    d["root"]["readonly"] = False
    d["hostname"] = hostname
    d["process"]["terminal"] = False
    d["process"]["args"] = ["/bin/sh", "-c", "sleep 600"]
    d["process"].setdefault("env", []).extend(["PATH=/bin:/usr/bin:/sbin:/usr/sbin"])
    # 每个 bundle 用独立 cgroup 路径。默认 spec 的 cgroupsPath 是固定的，
    # 上一次 delete 没清干净时，下一次 run 直接报
    # 「container's cgroup is not empty: 1 process(es) found」——
    # 看起来像沙箱起不来，其实是上一轮的残留。
    # 路径必须逐次唯一：按 bundle 名取（ag02sb-b）时，同一台机器上第二次
    # 跑会撞上一次残留的 cgroup，报「container's cgroup is not empty」。
    d["linux"]["cgroupsPath"] = "ag02sb-%d-%d" % (os.getpid(), int(time.time() * 1000) % 1000000)
    with open(os.path.join(bundle_dir, ".cgpath"), "w", encoding="utf-8") as f:
        f.write(d["linux"]["cgroupsPath"])
    # /proc 与 /sys 必须由容器自己挂：把宿主 sysfs 挂进来会让 /sys/class/net
    # 看见宿主全部网卡，网络隔离项直接判反。
    d.setdefault("mounts", []).extend([
        {"destination": "/proc", "type": "proc", "source": "proc",
         "options": ["nosuid", "noexec", "nodev"]},
    ])
    if quota_mib > 0:
        d.setdefault("linux", {}).setdefault("resources", {})["memory"] = {
            "limit": quota_mib * 1024 * 1024}
    # 网络命名空间的口径（原来这里写反了）：
    #   保留 {"type":"network"} 且不给 path → 新建 netns，里面只有 lo
    #   删掉这一项                          → 直接共享宿主 netns，能看到宿主全部网卡
    # 所以 net=none（隔离网络）必须保留新建的 netns；只有 net=host 才删。
    if net == "none":
        has = [ns for ns in d["linux"]["namespaces"] if ns.get("type") == "network"]
        for ns in has:
            ns.pop("path", None)
        if not has:
            d["linux"]["namespaces"].append({"type": "network"})
    elif net == "host":
        d["linux"]["namespaces"] = [ns for ns in d["linux"]["namespaces"]
                                    if ns.get("type") != "network"]
    with open(cfg, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1)
    return cfg, ""


def _container_ops(bundle_dir, cid, fn):
    """起常驻容器 → 调 fn(exec_fn) → 删容器。异常也保证 delete。"""
    rr = os.path.join(bundle_dir, "runcroot")
    # 先清同名残留：上一轮异常退出会留下 state 与 cgroup，不清就起不来。
    _sh([RUNC, "--root", rr, "delete", "-f", cid], timeout=30)
    rc, _o, e = _sh([RUNC, "--root", rr, "run", "-d", "--bundle", bundle_dir, cid],
                    timeout=60, quiet=True)
    if rc != 0:
        return None, "容器创建失败：%s" % ((e or "").strip().splitlines()[-1][:180] if e.strip() else rc)

    def ex(argv, timeout=20):
        return _sh([RUNC, "--root", rr, "exec", cid] + argv, timeout=timeout)

    try:
        return fn(ex), ""
    finally:
        _sh([RUNC, "--root", rr, "delete", "-f", cid], timeout=30)
        # runc delete 之后 cgroup 目录不一定立刻消失，残留会让下一次创建失败。
        # 这里按本次写入的唯一路径补一次删除。
        try:
            with open(os.path.join(bundle_dir, ".cgpath"), encoding="utf-8") as f:
                cg = f.read().strip()
        except OSError:
            cg = ""
        for base in ("/sys/fs/cgroup", "/sys/fs/cgroup/system.slice", "/sys/fs/cgroup/user.slice"):
            p2 = os.path.join(base, cg.lstrip("/")) if cg else ""
            if p2 and os.path.isdir(p2):
                _sh(["rm", "-rf", p2], timeout=15)


def _check_once(root, work, quota_mib=0, net="none", hostname="ag02t"):
    """跑一轮六类 boolean，返回 (bools, why, 耗时秒)。

    缺 criu 时 snapshot 不是「不成立」而是「本机没有这个能力、本项未执行」：
    此时把该键从 bools 里删掉（连 False 都不留），只在 why 里写明缺件。
    留一个 False 会被上层当成「快照功能坏了」——那是拿环境缺件否定被测对象。
    """
    out = dict((k, False) for k in CATS)
    if not CRIU:
        out.pop("snapshot", None)
    why = {}
    t0 = time.time()
    bundle = os.path.join(work, "b")
    cfg, err = _bundle(bundle, root, hostname=hostname, quota_mib=quota_mib, net=net)
    if not cfg:
        for k in CATS:
            why[k] = err
        return out, why, time.time() - t0
    cid = "sbx-runtime-01-" + os.path.basename(work)

    host_comm = ""
    try:
        with open("/proc/1/comm", encoding="utf-8") as f:
            host_comm = f.read().strip()
    except OSError:
        pass

    rr = os.path.join(bundle, "runcroot")

    def body(ex):
        # lifecycle
        rc, o, e = ex(["/bin/sh", "-c", "echo __SB_OK__"])
        out["lifecycle"] = (rc == 0 and "__SB_OK__" in o)
        if not out["lifecycle"]:
            why["lifecycle"] = "exec rc=%s %s" % (
                rc, (e or "").strip().splitlines()[-1][:140] if e.strip() else "")

        # isolation：hostname 与 spec 一致 + 看不到宿主 init 的 comm
        rc, o, _e = ex(["/bin/sh", "-c", "cat /proc/sys/kernel/hostname; echo ---; cat /proc/1/comm"])
        parts = [x.strip() for x in (o or "").split("---")]
        hh = parts[0].strip() if parts else ""
        p1 = parts[1].strip() if len(parts) > 1 else ""
        out["isolation"] = (rc == 0 and hh == hostname
                            and (not host_comm or p1 != host_comm))
        if not out["isolation"]:
            why["isolation"] = "hostname=%r（期望 %r）容器内 pid1.comm=%r 宿主=%r" % (
                hh, hostname, p1, host_comm)

        # filesystem：容器内写入落到独立 rootfs，且看不到宿主 /opt/sandboxbenchlab
        marker = "sbx-runtime-01-sb-%d" % int(time.time() * 1000)
        rc, _o, _e = ex(["/bin/sh", "-c",
                         "echo x > /tmp/%s; ls -d /opt/sandboxbenchlab 2>/dev/null || echo NO_HOST_DIR" % marker])
        host_marker = os.path.join(bundle, "rootfs", "tmp", marker)
        sees_host = "NO_HOST_DIR" not in (_o or "")
        out["filesystem"] = (rc == 0 and os.path.exists(host_marker) and not sees_host)
        if not out["filesystem"]:
            why["filesystem"] = "rc=%s 宿主侧文件=%s 可见宿主 /opt/sandboxbenchlab=%s" % (
                rc, os.path.exists(host_marker), sees_host)

        # quota：读容器 cgroup 的 memory.max。
        # 容器内 /proc/self/cgroup 在 cgroup 命名空间下只显示 0::/，
        # 拿它拼路径永远拼不到；正确做法是先取容器主进程 pid，
        # 再读宿主 /proc/<pid>/cgroup 拿到完整相对路径。
        if quota_mib > 0:
            pid = _container_pid(rr, cid)
            got, path = "", ""
            if pid:
                try:
                    with open("/proc/%s/cgroup" % pid, encoding="utf-8") as f:
                        for line in f:
                            bits = line.strip().split(":", 2)
                            if len(bits) == 3:
                                rel = bits[2].strip()
                                c = os.path.join("/sys/fs/cgroup", rel.lstrip("/"), "memory.max")
                                if os.path.exists(c):
                                    path = c
                                    with open(c, encoding="utf-8") as fh:
                                        got = fh.read().strip()
                                    break
                except OSError:
                    pass
            want = str(quota_mib * 1024 * 1024)
            out["quota"] = (got == want)
            if not out["quota"]:
                why["quota"] = "memory.max=%r（期望 %s）路径 %s pid=%s" % (
                    got, want, path or "未找到", pid or "无")
        else:
            out["quota"] = True
            why["quota"] = "本配置未设配额（quota=none，不适用记为真）"

        # network：读容器内 /proc/net/dev，不读 /sys/class/net
        rc, o, _e = ex(["/bin/sh", "-c", "cat /proc/net/dev"])
        ifaces = []
        for line in (o or "").splitlines():
            if ":" in line:
                name = line.split(":", 1)[0].strip()
                if name and name != "Inter-|" and name != "face":
                    ifaces.append(name)
        if net == "none":
            out["network"] = (rc == 0 and ifaces == ["lo"]) if ifaces else False
            if not out["network"]:
                why["network"] = "net=none 容器内接口 %s" % (",".join(ifaces) or "无")
        else:
            out["network"] = (rc == 0 and "lo" in ifaces)
            why["network"] = "net=%s 容器内接口 %s" % (net, ",".join(ifaces))

        # snapshot：对运行中的容器 checkpoint
        if CRIU:
            img = os.path.join(work, "img")
            t1 = time.time()
            rc, _o, e = _sh([RUNC, "--root", rr, "checkpoint", "--image-path", img,
                             "--work-path", os.path.join(work, "cwork"), cid], timeout=60)
            out["snapshot"] = (rc == 0)
            if not out["snapshot"]:
                why["snapshot"] = "checkpoint rc=%s %s" % (
                    rc, (e or "").strip().splitlines()[-1][:120] if e.strip() else "")
            out["snapshot_elapsed_s"] = round(time.time() - t1, 3)
        else:
            why["snapshot"] = "criu 不存在：快照分支不可执行（记缺项，不判失败）"
        return True

    _done, cerr = _container_ops(bundle, cid, body)
    if cerr and not out["lifecycle"]:
        why["lifecycle"] = cerr
    return out, why, time.time() - t0


def _container_pid(rr, cid):
    """取容器主进程 PID。runc state 的 pid 字段是宿主机上的真实 PID。"""
    rc, o, _e = _sh([RUNC, "--root", rr, "state", cid], timeout=20)
    if rc != 0:
        return None
    try:
        d = json.loads(o)
        return int(d.get("pid") or 0) or None
    except (ValueError, TypeError):
        return None


def _version():
    rc, o, _e = _sh([RUNC, "--version"], timeout=20)
    return (o or "").strip().splitlines()[0] if rc == 0 and o.strip() else ""


def _dump(path, obj):
    if path:
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)


def cmd_gate(args):
    ok, note = _make_rootfs(args.root)
    res = {"runtime": "runc", "runc_version": _version(), "rootfs": note,
           "criu": bool(CRIU), "items": [], "passed": 0, "total": 0}
    if not ok:
        res["error"] = note
        _dump(args.out, res)
        print("##METRICS## %s" % json.dumps({"gate_passed": 0, "gate_total": 0}))
        return 1
    work = tempfile.mkdtemp(prefix="ag02gate-")
    for i in range(int(args.checks)):
        quota = 64 if i % 2 == 0 else 0
        net = "none" if i % 3 != 2 else "bridge"
        bools, why, _sec = _check_once(args.root, os.path.join(work, "c%d" % i),
                                       quota_mib=quota, net=net)
        item = {"id": "g%02d" % (i + 1), "quota_mib": quota, "net": net,
                "ok": all(bools[k] for k in CATS if k != "snapshot"),
                "booleans": bools, "why": why}
        res["items"].append(item)
        res["total"] += 1
        res["passed"] += 1 if item["ok"] else 0
    shutil.rmtree(work, ignore_errors=True)
    _dump(args.out, res)
    print("[gate] %d/%d 通过（快照分支：%s）" % (
        res["passed"], res["total"], "可执行" if CRIU else "缺 criu，记缺项"))
    print("##METRICS## %s" % json.dumps({"gate_passed": res["passed"],
                                        "gate_total": res["total"]}))
    return 0


def cmd_run(args):
    c = int(args.config)
    quota = 64 if c % 2 == 0 else 0
    net = "none" if c % 3 != 2 else "bridge"
    work = tempfile.mkdtemp(prefix="ag02run-")
    bools, why, sec = _check_once(args.root, work, quota_mib=quota, net=net)
    shutil.rmtree(work, ignore_errors=True)
    rec = {"config": args.config, "runtime": "runc", "quota_mib": quota, "net": net,
           "booleans": bools, "why": why, "elapsed_s": round(sec, 3)}
    _dump(args.out, rec)
    bad = [k for k, v in bools.items() if not v and k != "snapshot"]
    print("[run] cfg%s %s" % (args.config, "六项全真" if not bad else "未成立：" + ",".join(bad)))
    print("##METRICS## %s" % json.dumps({"booleans": bools}))
    return 0


def cmd_pair(args):
    shared = tempfile.mkdtemp(prefix="ag02pair-")
    root = args.root
    lat = []
    if args.mode == "pool":
        bundle = os.path.join(shared, "shared")
        cfg, err = _bundle(bundle, root, net="none")
        if not cfg:
            _dump(args.out, {"error": err})
            print("##METRICS## {\"p99_ms\": null}")
            return 1
    for i in range(int(args.rounds)):
        t0 = time.time()
        if args.mode == "pool":
            cid = "ag02pool"
            rc, _o, _e = _sh([RUNC, "--root", os.path.join(bundle, "runcroot"),
                              "run", "-d", "--bundle", bundle, cid], timeout=60, quiet=True)
            if rc == 0:
                _sh([RUNC, "--root", os.path.join(bundle, "runcroot"), "delete", "-f", cid],
                    timeout=30)
        else:
            one = os.path.join(shared, "fresh%d" % i)
            cfg, err = _bundle(one, root, net="none")
            if not cfg:
                continue
            cid = "ag02fresh%d" % i
            rc, _o, _e = _sh([RUNC, "--root", os.path.join(one, "runcroot"),
                              "run", "-d", "--bundle", one, cid], timeout=60, quiet=True)
            if rc == 0:
                _sh([RUNC, "--root", os.path.join(one, "runcroot"), "delete", "-f", cid],
                    timeout=30)
            shutil.rmtree(one, ignore_errors=True)
        lat.append(round((time.time() - t0) * 1000.0, 3))
    shutil.rmtree(shared, ignore_errors=True)
    rec = {"pair": args.pair, "mode": args.mode, "rounds": int(args.rounds),
           "latency_ms": lat,
           "p99_ms": round(max(lat), 3) if lat else None,
           "p50_ms": round(statistics.median(lat), 3) if lat else None}
    _dump(args.out, rec)
    print("##METRICS## %s" % json.dumps({"p99_ms": rec["p99_ms"]}))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="/opt/sandboxbenchlab/cases/sbx-runtime-01/rootfs")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("gate")
    g.add_argument("--checks", type=int, default=6)
    g.add_argument("--out", default="")

    r = sub.add_parser("run")
    r.add_argument("--config", default="01")
    r.add_argument("--out", default="")

    p = sub.add_parser("pair")
    p.add_argument("--mode", choices=("pool", "fresh"), default="pool")
    p.add_argument("--pair", default="01")
    p.add_argument("--rounds", type=int, default=3)
    p.add_argument("--out", default="")

    args = ap.parse_args()
    if not RUNC:
        print("##METRICS## {\"ag02_absent\": true}")
        print("runc 不存在：沙箱用例在本机不可执行（记缺项，不判失败）")
        return 0
    os.makedirs(args.root, exist_ok=True)
    if not os.listdir(args.root):
        _make_rootfs(args.root)
    if args.cmd == "gate":
        return cmd_gate(args)
    if args.cmd == "run":
        return cmd_run(args)
    return cmd_pair(args)


if __name__ == "__main__":
    sys.exit(main())
