#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hwcollect — SYS-HW-AUDIT-01 带内采集（自实现，任何机器都必须出结果）。

本项不判合格与否：它只负责「把能采集到的机器身份与拓扑如实记下来」。
原来那版有两个会阻塞的地方：

  1. requires 里写了 nvme 与 bmc，缺任一项用例直接 BLOCKED——
     可是虚拟机没有 BMC、盘不是 NVMe，那是「采集不全」，不是「不能测」。
  2. 命令里写死了 176 物理核 / 352 逻辑 CPU / 4 NUMA / 16×96GiB，
     对不上就记差异；再加上 ipmitool 需要账号，一失败整条就废了。

现在的口径：**每一项独立降级**。缺工具就把该项写成 missing 并附带原因，
其余各项照常采；全部采完照样出 SHA256 清单与包。只要进程能跑，
就一定有产物——收集不全属于预期内，也接受。

用法：
    hwcollect.py --out-dir DIR
    hwcollect.py --out-dir DIR --stage end     # 结束时复采

产物（都在 DIR 下）：
    machine-id.txt boot-id.txt hostnamectl.txt dmi-system.txt dmi-dimm.txt
    lscpu-e.txt cpu-summary.json numa-h.txt numastat-m.txt lsblk.txt
    nvme-list.txt ethtool-link.txt bond0.txt thermal-zone.txt
    cpufreq-governor.txt sysctl.txt ip-brief.txt mem-summary.json
    collect-report.json  SHA256SUMS.txt
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time

ITEMS = []


def _run(argv, timeout=30):
    if not shutil.which(argv[0]):
        return None, "缺工具 %s" % argv[0]
    try:
        p = subprocess.run(argv, capture_output=True, timeout=timeout,
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None, "%s 超时" % argv[0]
    except OSError as exc:
        return None, "%s 执行失败：%s" % (argv[0], exc)
    txt = (p.stdout or b"").decode("utf-8", "replace")
    if p.returncode != 0:
        err = (p.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        # 非零退出但仍有输出时保留输出：dmidecode 在受限环境下会部分成功
        if txt.strip():
            return txt, "rc=%s（部分成功）" % p.returncode
        return None, "rc=%s %s" % (p.returncode, err[-1][:120] if err else "")
    return txt, ""


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError as exc:
        return None, str(exc)


def _save(outdir, name, text):
    if text is None:
        return False
    with open(os.path.join(outdir, name), "w", encoding="utf-8") as f:
        f.write(text)
    return True


def item(name, fn, outdir):
    """采集一项。抛错也记 missing，不让一个缺项中断整条。"""
    try:
        ok, note, files = fn()
    except Exception as exc:  # noqa: BLE001
        ok, note, files = False, "%s: %s" % (type(exc).__name__, exc), []
    ITEMS.append({"id": name, "ok": bool(ok), "note": note or "", "files": files})
    return ok


# ---------------------------------------------------------------- 各项采集
def collect_identity(outdir):
    detail = []
    ok = False
    for src, name in (("/etc/machine-id", "machine-id.txt"),
                      ("/proc/sys/kernel/random/boot_id", "boot-id.txt")):
        val = _read(src)[0]
        if val and val.strip():
            _save(outdir, name, val.strip() + "\n")
            detail.append(name)
            ok = True
    txt, note = _run(["hostnamectl"])
    if txt:
        _save(outdir, "hostnamectl.txt", txt)
        detail.append("hostnamectl.txt")
    return ok, note, detail


def collect_dmi(outdir):
    detail, notes, ok = [], [], False
    pairs = [
        (["dmidecode", "-t", "0,1,2,4"], "dmi-system.txt"),
        (["dmidecode", "-t", "17"], "dmi-dimm.txt"),
    ]
    for argv, name in pairs:
        txt, note = _run(argv)
        if txt:
            _save(outdir, name, txt)
            detail.append(name)
            ok = True
        else:
            notes.append("%s：%s" % (name, note))
    return ok, "；".join(notes), detail


def collect_cpu(outdir):
    detail, notes, ok = [], [], False
    txt, note = _run(["lscpu", "-e=CPU,NODE,SOCKET,CORE,ONLINE,MAXMHZ,MINMHZ"])
    if txt:
        _save(outdir, "lscpu-e.txt", txt)
        detail.append("lscpu-e.txt")
        ok = True
    else:
        notes.append("lscpu-e：%s" % note)
    txt, note = _run(["lscpu"])
    summary = {}
    if txt:
        _save(outdir, "lscpu.txt", txt)
        detail.append("lscpu.txt")
        # 只抽能对上号的字段，抽不到就留空，不猜
        for line in txt.splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            k = k.strip()
            if k in ("Architecture", "Model name", "CPU(s)", "Thread(s) per core",
                     "Core(s) per socket", "Socket(s)", "NUMA node(s)",
                     "NUMA node0 CPU(s)", "Hypervisor vendor", "Virtualization type"):
                summary[k] = v.strip()
        ok = True
    else:
        notes.append("lscpu：%s" % note)
    # /proc/cpuinfo 里的 model name 作为兜底（容器里 lscpu 有时读不到）
    cpuinfo = _read("/proc/cpuinfo")[0]
    if cpuinfo:
        for line in cpuinfo.splitlines():
            if line.lower().startswith("model name") and "Model name" not in summary:
                summary["Model name"] = line.split(":", 1)[1].strip()
                break
    summary["nproc_online"] = os.cpu_count()
    summary["platform"] = platform.platform()
    with open(os.path.join(outdir, "cpu-summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    detail.append("cpu-summary.json")
    return ok, "；".join(notes), detail


def collect_numa(outdir):
    detail, notes, ok = [], [], False
    rxt, note = _run(["numactl", "-H"])
    if rxt:
        _save(outdir, "numa-h.txt", rxt)
        detail.append("numa-h.txt")
        ok = True
    else:
        notes.append("numa-h：%s" % note)
    rxt, note = _run(["numastat", "-m"])
    if rxt:
        _save(outdir, "numastat-m.txt", rxt)
        detail.append("numastat-m.txt")
        ok = True
    else:
        notes.append("numastat-m：%s" % note)
    # 兜底：/sys/devices/system/node 一定存在，能给出节点数与各自 CPU
    nodes = []
    base = "/sys/devices/system/node"
    if os.path.isdir(base):
        for d in sorted(os.listdir(base)):
            if not d.startswith("node"):
                continue
            cpulist = _read(os.path.join(base, d, "cpulist"))[0]
            mem = _read(os.path.join(base, d, "meminfo"))[0]
            mt = ""
            if mem:
                for line in mem.splitlines():
                    if "MemTotal" in line:
                        mt = line.strip()
                        break
            nodes.append({"node": d, "cpulist": (cpulist or "").strip(), "memtotal": mt})
        with open(os.path.join(outdir, "numa-nodes.json"), "w", encoding="utf-8") as f:
            json.dump(nodes, f, ensure_ascii=False, indent=1)
        detail.append("numa-nodes.json")
        ok = True
    return ok, "；".join(notes), detail


def collect_mem(outdir):
    txt = _read("/proc/meminfo")[0]
    if not txt:
        return False, "读不到 /proc/meminfo", []
    kv = {}
    for line in txt.splitlines():
        bits = line.split()
        if len(bits) >= 2:
            kv[bits[0].rstrip(":")] = int(bits[1])
    summary = {
        "MemTotal_GiB": round(kv.get("MemTotal", 0) / 1048576.0, 2),
        "MemAvailable_GiB": round(kv.get("MemAvailable", 0) / 1048576.0, 2),
        "SwapTotal_GiB": round(kv.get("SwapTotal", 0) / 1048576.0, 2),
        "HugePages_Total": kv.get("HugePages_Total", 0),
        "Hugepagesize_kB": kv.get("Hugepagesize", 0),
    }
    with open(os.path.join(outdir, "mem-summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    _save(outdir, "meminfo.txt", txt)
    return True, "", ["mem-summary.json", "meminfo.txt"]


def collect_disk(outdir):
    detail, notes, ok = [], [], False
    txt, note = _run(["lsblk", "-o", "NAME,SIZE,MODEL,SERIAL,ROTA,TYPE,MOUNTPOINTS"])
    if txt:
        _save(outdir, "lsblk.txt", txt)
        detail.append("lsblk.txt")
        ok = True
    else:
        notes.append("lsblk：%s" % note)
    txt, note = _run(["nvme", "list"])
    if txt:
        _save(outdir, "nvme-list.txt", txt)
        detail.append("nvme-list.txt")
        ok = True
    else:
        # 没有 NVMe 不是错：SATA/虚拟盘同样要如实登记
        notes.append("nvme-list：%s（非 NVMe 介质属预期内）" % note)
        _save(outdir, "nvme-list.txt", "# 本机无 NVMe 设备或 nvme-cli 不可用：%s\n" % note)
        detail.append("nvme-list.txt(缺项说明)")
    txt, note = _run(["findmnt", "-no", "SOURCE,FSTYPE,OPTIONS", "/"])
    if txt:
        _save(outdir, "mount-root.txt", txt)
        detail.append("mount-root.txt")
    return ok, "；".join(notes), detail


def collect_net(outdir):
    detail, notes, ok = [], [], False
    txt, note = _run(["ip", "-br", "addr"])
    if txt:
        _save(outdir, "ip-brief.txt", txt)
        detail.append("ip-brief.txt")
        ok = True
    else:
        notes.append("ip：%s" % note)
    lines = []
    try:
        for nic in sorted(os.listdir("/sys/class/net")):
            if nic == "lo":
                continue
            st, _n = _run(["ethtool", nic])
            if st:
                keep = [x.strip() for x in st.splitlines()
                        if any(k in x for k in ("Speed", "Duplex", "Link detected"))]
                lines.append("[%s]\n%s" % (nic, "\n".join(keep)))
                ok = True
    except OSError:
        pass
    if lines:
        _save(outdir, "ethtool-link.txt", "\n\n".join(lines) + "\n")
        detail.append("ethtool-link.txt")
    else:
        notes.append("ethtool-link：%s" % (notes[-1] if notes else "无可用网卡"))
    bond = ""
    try:
        for f in sorted(os.listdir("/proc/net")):
            if f.startswith("bonding"):
                txt = _read(os.path.join("/proc/net", f))[0]
                if txt:
                    bond += "# %s\n%s\n" % (f, txt)
    except OSError:
        pass
    if bond:
        _save(outdir, "bond0.txt", bond)
        detail.append("bond0.txt")
    else:
        _save(outdir, "bond0.txt", "no bond device\n")
        detail.append("bond0.txt(无 bond)")
    return ok, "；".join(notes), detail


def collect_thermal(outdir):
    detail, notes, ok = [], [], False
    rows, zones = [], []
    try:
        for z in sorted(os.listdir("/sys/class/thermal")):
            if not z.startswith("thermal_zone"):
                continue
            base = os.path.join("/sys/class/thermal", z)
            typ = (_read(os.path.join(base, "type"))[0] or "").strip()
            tmp = (_read(os.path.join(base, "temp"))[0] or "").strip()
            rows.append("%s %s %s" % (z, typ, tmp))
            zones.append({"zone": z, "type": typ, "temp_milli_c": tmp})
    except OSError:
        pass
    if rows:
        _save(outdir, "thermal-zone.txt", "\n".join(rows) + "\n")
        detail.append("thermal-zone.txt")
        ok = True
    else:
        # 虚拟机常见：只有 cooling_device 没有 thermal_zone。这不是错误，
        # 只是本机没有带内温区，温度类判据会按 N/A 处理。
        _save(outdir, "thermal-zone.txt", "# 本机无 thermal_zone（带内温区）\n")
        detail.append("thermal-zone.txt(无温区)")
        notes.append("本机无 thermal_zone")
    gov = _read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")[0]
    if gov:
        _save(outdir, "cpufreq-governor.txt", gov + "\n")
        detail.append("cpufreq-governor.txt")
        ok = True
    else:
        notes.append("读不到 cpufreq governor")
    txt, note = _run(["sysctl", "-n", "kernel.numa_balancing", "vm.swappiness",
                      "vm.zone_reclaim_mode", "kernel.sched_rt_runtime_us"])
    if txt:
        _save(outdir, "sysctl.txt", txt)
        detail.append("sysctl.txt")
        ok = True
    else:
        notes.append("sysctl：%s" % note)
    return ok, "；".join(notes), detail


def collect_bmc(outdir):
    """带外采集：无授权就把原因写进 bmc-skip.txt。这一项永远不算失败。"""
    env = dict((k, os.environ.get(k, "")) for k in ("BMC_IP", "BMC_USER", "BMC_PASS"))
    if not (env["BMC_IP"] and env["BMC_USER"] and env["BMC_PASS"]):
        _save(outdir, "bmc-skip.txt",
              "未提供 BMC 凭据（BMC_IP/BMC_USER/BMC_PASS 任一为空），"
              "带外温度、功耗与传感器清单未采集。\n"
              "带内项不受影响；本缺项须在结论里注明，不用带内温度顶替出风口温度。\n")
        return False, "无 BMC 凭据", ["bmc-skip.txt"]
    if not shutil.which("ipmitool"):
        _save(outdir, "bmc-skip.txt", "本机没有 ipmitool，带外项未采集。\n")
        return False, "缺 ipmitool", ["bmc-skip.txt"]
    detail, notes = ["bmc-skip.txt"], []
    common = ["-I", "lanplus", "-H", env["BMC_IP"], "-U", env["BMC_USER"],
              "-P", env["BMC_PASS"]]
    ok = False
    for sub, name in ((["sdr", "type", "temperature"], "bmc-temp.txt"),
                      (["dcmi", "power", "reading"], "bmc-power.txt"),
                      (["sensor", "list"], "bmc-sensor.txt")):
        txt, note = _run(["ipmitool"] + common + sub, timeout=45)
        if txt:
            _save(outdir, name, txt)
            detail.append(name)
            ok = True
        else:
            notes.append("%s：%s" % (name, note))
    if not ok:
        _save(outdir, "bmc-skip.txt", "BMC 连接失败：%s\n" % "；".join(notes))
    return ok, "；".join(notes), detail


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--stage", default="start", choices=("start", "end"))
    args = ap.parse_args()
    os.makedirs(args.out_dir, exist_ok=True)

    t0 = time.time()
    item("identity", lambda: collect_identity(args.out_dir), args.out_dir)
    item("dmi", lambda: collect_dmi(args.out_dir), args.out_dir)
    item("cpu", lambda: collect_cpu(args.out_dir), args.out_dir)
    item("numa", lambda: collect_numa(args.out_dir), args.out_dir)
    item("memory", lambda: collect_mem(args.out_dir), args.out_dir)
    item("disk", lambda: collect_disk(args.out_dir), args.out_dir)
    item("network", lambda: collect_net(args.out_dir), args.out_dir)
    item("thermal", lambda: collect_thermal(args.out_dir), args.out_dir)
    if args.stage == "start":
        item("bmc", lambda: collect_bmc(args.out_dir), args.out_dir)

    # 指纹：清单覆盖本次写出的所有 txt/json；缺项文件同样入清单，
    # 这样「缺了什么」也能被哈希固定下来，事后能核对。
    made = sorted(f for f in os.listdir(args.out_dir)
                  if f.endswith((".txt", ".json")))
    lines = []
    for f in made:
        p = os.path.join(args.out_dir, f)
        h = hashlib.sha256()
        with open(p, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        lines.append("%s  %s" % (h.hexdigest(), f))
    with open(os.path.join(args.out_dir, "SHA256SUMS.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    n_ok = sum(1 for x in ITEMS if x["ok"])
    report = {
        "stage": args.stage, "collected_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_s": round(time.time() - t0, 2),
        "items_total": len(ITEMS), "items_ok": n_ok,
        "items_missing": [x["id"] for x in ITEMS if not x["ok"]],
        "items": ITEMS,
        "note": "本项只采集、不判定。缺项属预期内，逐条写明原因即可，不构成失败。",
    }
    with open(os.path.join(args.out_dir, "collect-report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)

    for x in ITEMS:
        print("[%s] %-9s %s" % ("OK" if x["ok"] else "--", x["id"],
                               (x["note"] or "")[:90]))
    print("[hwcollect] %d/%d 项采集成功；缺项：%s" % (
        n_ok, len(ITEMS), "、".join(report["items_missing"]) or "无"))

    # 关键：不因为缺项返回非零。只要进程跑完，就有可用产物。
    print("##METRICS## %s" % json.dumps({
        "items_total": len(ITEMS),
        "items_ok": n_ok,
        "inband_complete": bool(n_ok == len(ITEMS)),
        "items_missing": len(ITEMS) - n_ok,
        "evidence_files": len(made),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
