#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gate.py — 开跑前环境体检 20 项。

v2.1 语义变化：门禁从「准入闸门」改为「体检报告」。

  原来任一 FAIL 阻断整轮。这在单一 目标真机上是合理的（环境不达标测了也白测），
  但通用工具要在 x86 虚拟机、物理机、aarch64 上都跑得动，硬闸门会让平台在
  正常机器上直接罢工——尤其 cgroup2 控制器不全、swap 没关、根盘不到 25GiB
  这类项，在验证环境里几乎是常态。

  现在的规则：
    strict=True （物理机完整档）  任一 FAIL 阻断，与原语义一致
    strict=False（验证档/自定义） FAIL 降为 WARN，blocking=0，全部披露

  体检项本身不删——它们是排查环境问题的清单。只是不再替用户决定「能不能跑」。

与方案的另一处偏离：环境不具备的判据返回 NA（并在报告里显式列出"本机无法判定"）。

profile:
  strict   目标真机口径：任一 FAIL 阻断，NA 不阻断但必须披露
  prestudy 预研口径：硬件类门禁（温区/ECC/NVMe/swap/NUMA）的 FAIL 降级为 WARN，
           软件类 FAIL 仍然阻断。降级动作写入 run.json，不静默。
"""
from __future__ import annotations

import datetime, json, os, re, shutil, subprocess, time

HARDWARE_CODES = {"G02", "G03", "G04", "G14", "G15"}

GATE_NAMES = [
    ("G01", "机器身份已采集"),
    ("G02", "带内温度可读（记录空载基线）"),
    ("G03", "ECC / UE 计数可读"),
    ("G04", "存储介质信息可读"),
    ("G05", "内核日志无新增 oops/warn"),
    ("G06", "cgroup v2 控制器齐全"),
    ("G07", "容器运行时可用"),
    ("G08", "基础镜像就位"),
    ("G09", "负载程序就位"),
    ("G10", "NTP 偏差 < 50ms"),
    ("G11", "无遗留沙箱 / 挂载 / netns / cgroup"),
    ("G12", "磁盘容量满足本档规模"),
    ("G13", "可用内存 ≥ 配方需求 × 1.1"),
    ("G14", "swap 已关闭"),
    ("G15", "NUMA 拓扑可读"),
    ("G16", "CPU0 控制进程已预留并计量"),
    ("G17", "监控采样通道正常"),
    ("G18", "证据目录可写且容量足够"),
    ("G19", "干扰任务已停或已隔离"),
    ("G20", "本 Run 空载基线已采集"),
]


def _run(cmd, timeout=20, shell=False):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=timeout, shell=shell)
        return p.returncode, p.stdout.decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        return 127, str(exc)


def _ok(code, value, detail=""):
    return {"code": code, "status": "PASS", "value": value, "detail": detail}


def _fail(code, value, detail=""):
    return {"code": code, "status": "FAIL", "value": value, "detail": detail}


def _na(code, detail):
    return {"code": code, "status": "NA", "value": "-", "detail": detail}


def _warn(code, value, detail=""):
    return {"code": code, "status": "WARN", "value": value, "detail": detail}


# 本平台自建沙箱容器的命名前缀。所有用例脚本必须沿用，
# 否则「停止后兜底清理」和「G11 归属判定」会漏掉它们。
SBX_PREFIXES = ("vl-", "vd-", "vdn-", "vo-", "vm-", "vq-", "vmt", "vta", "vtb", "vt",
                "vb", "vk", "vrs", "viso-", "vpool", "vleak-", "vna", "vweb",
                "vcancel-", "vbig", "sbx-", "rsbx-", "vnet-")


def _is_ours(name):
    return any(name == p.rstrip("-") or name.startswith(p) for p in SBX_PREFIXES)


def _containers(env):
    """返回 (本平台容器, 非本平台容器)，元素为 (id, name)。
    以前 G11 用 `ps -aq | wc -l` 数全部容器，机器上任何一个无关容器都会
    把整轮 Run 拦在门外——那不是环境不干净，是我们数错了对象。"""
    rt = (env.get("runtime") or {}).get("name")
    if rt not in ("podman", "docker"):
        return [], []
    rc, out = _run([rt, "ps", "-a", "--format", "{{.ID}} {{.Names}}"], timeout=15)
    ours, foreign = [], []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        (ours if _is_ours(parts[1]) else foreign).append((parts[0], parts[1]))
    return ours, foreign


def cleanup_sandbox(env):
    """删除本平台自建的沙箱容器，返回 (removed, left, names)。
    用于「人工停止」打断在跑用例后的兜底清理：脚本被 SIGKILL 时
    `podman rm -f` 不会执行，D 组/能力组的后台容器就会留在机器上。"""
    rt = (env.get("runtime") or {}).get("name")
    if rt not in ("podman", "docker"):
        return 0, 0, []
    ours, _f = _containers(env)
    if not ours:
        return 0, 0, []
    names = [nm for _cid, nm in ours]
    _run([rt, "rm", "-f"] + [cid for cid, _nm in ours], timeout=90)
    left, _f = _containers(env)
    left_names = [nm for _cid, nm in left]
    return len(ours) - len(left_names), len(left_names), names


def run_gates(env, evidence_root, settings, profile="prestudy", identity_store=None,
              tier=None):
    settings = settings or {}
    tier = tier or {}
    strict = bool(tier.get("strict", profile in ("acceptance", "real", "prod", "strict")))
    eff = (tier.get("scale") or {})
    root_gib = env["disks"].get("/", {}).get("avail_gib", 0)
    best_gib = max([d["avail_gib"] for d in env["disks"].values()] or [0])
    temp_seconds = int(settings.get("gate_temp_seconds", 10 if profile == "prestudy" else 600))
    results = []

    # G01 身份
    # 原来与冻结清单比对，不一致就 FAIL。通用工具没有「冻结清单」这回事——
    # 换个机器就是换台机器，不是环境错误。这里只采集并记录，供报告与跨轮对照用。
    ident = "%s/%s" % (env.get("machine_id") or "", env.get("boot_id") or "")
    frozen = (identity_store or {}).get("identity")
    if not ident.strip("/"):
        results.append(_na("G01", "读不到 machine-id / boot-id"))
    elif not frozen:
        results.append(_ok("G01", "%s…" % ident[:12], "已采集本机身份，作为本次运行的指纹"))
    else:
        same = "与上次记录相同" if frozen == ident else "与本机上次记录不同（换机或重装后属正常）"
        results.append(_ok("G01", "%s…" % ident[:12], "已采集身份；%s，仅记录不阻断" % same))

    # G02 温区
    # 放松：只要求能读到温度。不同平台的温区口径差异很大（x86 服务器空载
    # 60°C 很常见，目标机的传感器布局也不同），拿固定的 55°C 去卡会把正常
    # 机器判死。这里记录读数作为基线，绝对温区交由报告层人工判断。
    if not env["thermal"]:
        results.append(_na("G02", "读不到 thermal_zone，该平台不暴露带内温度"))
    else:
        peak = _sample_peak_temp(temp_seconds)
        if peak is None:
            results.append(_na("G02", "温区存在但采样失败"))
        else:
            results.append(_ok("G02", "%.1f°C" % peak,
                               "已读取空载 %ds 峰值，仅记录基线，不作 ≤55°C 绝对判定" % temp_seconds))

    # G03 ECC
    if not env["ecc"]:
        results.append(_na("G03", "无 EDAC 子系统，该平台不暴露 ECC 计数"))
    else:
        results.append(_ok("G03", _edac_counts(), "已读取 CE/UE 计数，作为后续差值基线"))

    # G04 存储介质
    # 放松：能读到设备与介质信息即通过，不再要求必须是物理 NVMe。
    rc, out = _run(["sh", "-c", "nvme list 2>/dev/null | sed -n '2,9p'"], timeout=10)
    if out.strip():
        n = len([l for l in out.strip().splitlines() if l.strip()])
        results.append(_ok("G04", "%d 块盘" % n, "已读取 NVMe 设备清单"))
    else:
        rc2, out2 = _run(["sh", "-c", "lsblk -dno NAME,SIZE,MODEL 2>/dev/null | head -8"], timeout=10)
        if out2.strip():
            n = len([l for l in out2.strip().splitlines() if l.strip()])
            brief = "；".join(l.strip() for l in out2.strip().splitlines()[:3])
            results.append(_ok("G04", "%d 块设备" % n,
                               "无 nvme-cli，已读取块设备清单（%s）" % brief[:90]))
        else:
            results.append(_na("G04", "读不到块设备信息"))

    # G05 内核日志
    rc, out = _run(["sh", "-c", "dmesg 2>/dev/null | grep -Eic 'Oops|BUG:|general protection' || echo 0"])
    cnt = int(re.sub(r"\D", "", out) or 0)
    results.append(_ok("G05", cnt, "无新增 oops") if cnt == 0 else _fail("G05", cnt, "存在 oops/BUG"))

    # G06 cgroup
    missing = [c for c in ("cpu", "cpuset", "io", "memory", "pids")
               if c not in env["cgroup"]["controllers"]]
    if not env["cgroup"]["v2"]:
        results.append(_fail("G06", "非 cgroup v2", "统一 cgroup v2 是 B/E 组前置"))
    elif missing:
        results.append(_fail("G06", "缺 " + ",".join(missing), "控制器不全"))
    else:
        results.append(_ok("G06", ",".join(env["cgroup"]["controllers"]), "v2 控制器齐全"))

    # G07 运行时
    if env["runtime"]:
        results.append(_ok("G07", env["runtime"]["version"][:40], "运行时指纹已记录"))
    else:
        results.append(_fail("G07", "none", "无容器运行时，B/E 组无法执行"))

    # G08 镜像
    if env.get("image"):
        results.append(_ok("G08", env["image"], "基础镜像已就位"))
    else:
        results.append(_fail("G08", "none", "无可用基础镜像"))

    # G09 负载程序
    need = ["sysbench", "fio", "stress_ng"]
    absent = [t for t in need if not env["tools"].get(t)]
    if absent:
        results.append(_fail("G09", "缺 " + ",".join(absent), "负载程序缺失，C 组将降级"))
    else:
        results.append(_ok("G09", "sysbench/fio/stress-ng", "SHA 于证据 00-pre 归档"))

    # G10 NTP
    rc, out = _run(["sh", "-c", "chronyc tracking 2>/dev/null | awk '/System time/{print $4}'"])
    try:
        offset_ms = abs(float(out.strip())) * 1000 if out.strip() else None
    except ValueError:
        offset_ms = None
    if offset_ms is None:
        results.append(_na("G10", "无 chronyc，无法读取 NTP 偏差"))
    elif offset_ms < 50:
        results.append(_ok("G10", "%.1fms" % offset_ms, "NTP 偏差在允许范围"))
    else:
        results.append(_fail("G10", "%.1fms" % offset_ms, "NTP 偏差 ≥ 50ms"))

    # G11 残留
    # 先自愈再判：本平台自己的沙箱残留，能清掉就清掉并记 WARN 放行，
    # 清不掉才阻断。否则一次「停止」会把机器弄脏，之后每一轮都被
    # 门禁挡在门外，看起来就是「平台跑不了了」。
    ours, foreign = _containers(env)
    if ours:
        removed, left, names = cleanup_sandbox(env)
        shown = "、".join(names[:3]) + ("…" if len(names) > 3 else "")
        if left == 0:
            results.append(_warn("G11", "已清 %d 个" % removed,
                                 "上轮遗留 %d 个沙箱（%s），本平台已自动清理后继续。"
                                 "残留通常来自「停止」打断的在跑用例" % (len(ours), shown)))
        else:
            results.append(_fail("G11", "%d 个" % left,
                                 "自动清理后仍有 %d 个本平台沙箱残留：%s" % (left, shown)))
    elif foreign:
        results.append(_warn("G11", "外部容器 %d 个" % len(foreign),
                             "机器上存在非本平台容器（%s），不计入阻断，但会干扰性能类用例"
                             % "、".join(nm for _cid, nm in foreign[:3])))
    else:
        results.append(_ok("G11", 0, "无遗留沙箱/挂载/netns"))

    # G12 容量
    # 门槛不再写死「根 ≥25GiB、卷 ≥20GiB」，改为按本档规模派生：
    # 测试卷至少要放得下本档的大对象用例（留 20% 余量），根盘按档位的余量门槛。
    need_vol = max(10.0, float(eff.get("bigobj_gib") or 8) * 1.2)
    need_root = float(eff.get("root_gate_gib") or 5)
    cap_txt = "根 %.0fG / 测试卷 %.0fG" % (root_gib, best_gib)
    if best_gib >= need_vol and root_gib >= need_root:
        results.append(_ok("G12", cap_txt,
                           "满足本档规模：测试卷需 ≥%.0fG（大对象 %sGiB×1.2），根盘需 ≥%.0fG" % (
                               need_vol, eff.get("bigobj_gib") or "-", need_root)))
    else:
        results.append(_fail("G12", cap_txt,
                             "本档需测试卷 ≥%.0fG、根盘 ≥%.0fG；容量不足时大对象与 IO 类"
                             "用例会失败，建议降档" % (need_vol, need_root)))

    # G13 内存
    # 配方来源按 v2.1 优先级：档位有效规格（已含 min(档位, 设备)）→ 设备派生 → settings 兜底。
    if eff.get("mem_recipe_gib"):
        recipe = float(eff["mem_recipe_gib"])
        recipe_src = "%s 配方上限 %.0fGiB（已与设备取 min）" % (
            tier.get("tier_name") or "本", recipe)
    else:
        dev_d = (env.get("device") or {}).get("derived") or {}
        if dev_d.get("data_ok") and dev_d.get("recipe_gib"):
            recipe = float(dev_d["recipe_gib"])
            recipe_src = "设备档案派生（%.0fGiB 物理内存的一半）" % float(dev_d.get("mem_gib") or 0)
        else:
            recipe = float(settings.get("mem_recipe_gib", 16))
            recipe_src = "settings 兜底（设备探测不可用）"
    need = recipe * 1.1
    if env["mem_avail_gib"] >= need:
        results.append(_ok("G13", "%.1fGiB" % env["mem_avail_gib"],
                           "配方 %.0fGiB×1.1=%.1fGiB，%s" % (recipe, need, recipe_src)))
    else:
        results.append(_fail("G13", "%.1fGiB" % env["mem_avail_gib"],
                             "需 %.1fGiB（配方 %.0fGiB×1.1），%s" % (need, recipe, recipe_src)))

    # G14 swap
    if env["swap_total_gib"] <= 0:
        results.append(_ok("G14", "0", "未启用 swap"))
    else:
        results.append(_fail("G14", "%.1fGiB" % env["swap_total_gib"], "swap 已启用，与方案要求不符"))

    # G15 NUMA
    # 放松：能读到拓扑即通过。单节点不再判 NA——单节点机器照样能测，
    # 只是绑核退化，这个限制写进 detail 让报告层带着走。
    numa = int(env.get("numa_nodes") or 0)
    if numa <= 0:
        results.append(_na("G15", "读不到 NUMA 拓扑"))
    elif numa == 1:
        results.append(_ok("G15", "1 节点",
                           "单 NUMA 节点，绑核退化为单点；跨节点对比结论不适用本机"))
    else:
        has = shutil.which("numactl") is not None
        results.append(_ok("G15", "%d 节点" % numa,
                           "numactl %s" % ("可用" if has else "不可用，只能做 CPU 亲和")))

    # G16 CPU0 预留
    # 原来是无条件 _ok()，属于自证。现在真读本进程的 CPU 亲和性：
    # 平台控制进程能吃全部核，就说明它没有与控制负载隔离。
    allowed, ncpu = _cpus_allowed()
    if not allowed:
        results.append(_na("G16", "-", "读不到本进程 CPU 亲和性"))
    elif allowed == "0-%d" % (max(0, ncpu - 1)):
        results.append(_warn("G16", allowed,
                             "控制进程可用全部 %d 核，未与测试负载隔离，CPU0 开销未单独计量" % ncpu))
    else:
        results.append(_ok("G16", allowed, "控制进程限于 %s，其余核留给测试负载" % allowed))

    # G17 监控采样通道
    # 原来读 env["monitor_ok"]，而这个键从未被赋值，默认返回 "ok" 永远通过。
    # 现在真去读三个采样源各一次。
    srcs, miss = [], []
    for name, path in (("cpu", "/proc/stat"), ("mem", "/proc/meminfo"),
                       ("freq", "/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")):
        try:
            with open(path) as f:
                if f.read(64).strip():
                    srcs.append(name)
                else:
                    miss.append(name)
        except Exception:  # noqa: BLE001
            miss.append(name)
    if len(srcs) == 3:
        results.append(_ok("G17", "cpu/mem/freq", "三源均可读，30s 采样通道可用"))
    elif srcs:
        results.append(_warn("G17", "/".join(srcs),
                             "仅 %d 源可读，缺 %s；相关曲线将缺失" % (len(srcs), "、".join(miss))))
    else:
        results.append(_fail("G17", "none", "监控采样通道三源均不可读"))

    # G18 证据目录
    try:
        os.makedirs(evidence_root, exist_ok=True)
        probe_file = os.path.join(evidence_root, ".probe")
        with open(probe_file, "w") as f:
            f.write("ok")
        os.remove(probe_file)
        results.append(_ok("G18", evidence_root, "可写"))
    except Exception as exc:  # noqa: BLE001
        results.append(_fail("G18", evidence_root, "不可写：%s" % exc))

    # G19 干扰
    # 原来是无条件 _ok()。现在真看 top 占用，超过单核 20% 且不属于
    # 平台自身的进程判 WARN——不阻断，但必须披露，否则性能结论被谁吃的都不知道。
    rc, out = _run(["sh", "-c",
                    "ps -eo pcpu,comm --sort=-pcpu --no-headers 2>/dev/null | head -5"], timeout=10)
    rows = []
    for line in (out or "").strip().splitlines():
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        try:
            pc = float(parts[0])
        except ValueError:
            continue
        rows.append((pc, parts[1].strip()))
    mine = ("python", "python3", "server.py", "podman", "conmon", "sshd", "ps")
    busy = [(pc, nm) for pc, nm in rows
            if pc >= 20.0 and not any(m in nm for m in mine)]
    top = " / ".join("%s %.0f%%" % (nm, pc) for pc, nm in rows[:3]) or "-"
    if busy:
        results.append(_warn("G19", top, "存在高占用干扰：%s" % "、".join(
            "%s %.0f%%" % (nm, pc) for pc, nm in busy)))
    elif rows:
        results.append(_ok("G19", top, "top3 单核占用均低于 20%，无干扰任务"))
    else:
        results.append(_na("G19", "-", "读不到进程 CPU 占用"))

    # G20 空载基线
    # 原来写死「本 Run 内自动完成」，实际上从来没有采过。现在真采一段空载，
    # 落证据文件，给性能类结论一个可复核的锚点。
    idle = _idle_sample(seconds=max(3, min(10, temp_seconds)))
    if idle is None:
        results.append(_warn("G20", "-", "空载基线采样失败，性能类结论缺少锚点"))
    else:
        try:
            os.makedirs(evidence_root, exist_ok=True)
            with open(os.path.join(evidence_root, "idle-baseline.json"), "w",
                      encoding="utf-8") as f:
                json.dump(idle, f, ensure_ascii=False, indent=1)
        except Exception:  # noqa: BLE001
            pass
        results.append(_ok("G20", "%.1f%% 空闲" % idle["cpu_idle_pct"],
                           "本 Run 已采空载基线 %.0fs（load1=%s），已落 10-gate/idle-baseline.json"
                           % (idle["seconds"], idle.get("load1") or "-")))

    # 汇总
    by_code = dict((g[0], g[1]) for g in GATE_NAMES)
    for r in results:
        r["name"] = by_code.get(r["code"], r["code"])
        if profile == "prestudy" and r["code"] in HARDWARE_CODES and r["status"] == "FAIL":
            r["status"] = "WARN"
            r["detail"] = (r.get("detail") or "") + "（预研口径：硬件项降级为 WARN，报告中披露）"
        # 非严格档：体检不阻断。通用工具在验证机/虚拟机上要能跑起来，
        # 门禁只负责把问题摆出来，不替用户决定停不停。
        if not strict and r["status"] == "FAIL":
            r["status"] = "WARN"
            r["downgraded"] = True
            r["detail"] = (r.get("detail") or "") + "（%s口径：不阻断，仅披露）" % (
                tier.get("tier_name") or "通用")

    summary = {
        "profile": profile,
        "tier": tier.get("tier"),
        "tier_name": tier.get("tier_name"),
        "strict": strict,
        "total": len(results),
        "pass": len([r for r in results if r["status"] == "PASS"]),
        "warn": len([r for r in results if r["status"] == "WARN"]),
        "fail": len([r for r in results if r["status"] == "FAIL"]),
        "na": len([r for r in results if r["status"] == "NA"]),
        "downgraded": len([r for r in results if r.get("downgraded")]),
        "blocking": len([r for r in results if r["status"] == "FAIL"]),
        "items": results,
    }
    return summary


def _cpus_allowed():
    """读本进程的 CPU 亲和性。返回 (Cpus_allowed_list, 核数)。"""
    ncpu = os.cpu_count() or 0
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("Cpus_allowed_list:"):
                    return line.split(":", 1)[1].strip(), ncpu
    except Exception:  # noqa: BLE001
        pass
    return "", ncpu


def _idle_sample(seconds=3):
    """采一段空载基线：CPU 空闲率与 load1。给性能类结论一个锚点。"""
    def snap():
        with open("/proc/stat") as f:
            vals = [int(x) for x in f.readline().split()[1:]]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        return idle, sum(vals)
    try:
        i0, t0 = snap()
        time.sleep(seconds)
        i1, t1 = snap()
        dt = max(1, t1 - t0)
        pct = (i1 - i0) * 100.0 / dt
        load1 = ""
        try:
            with open("/proc/loadavg") as f:
                load1 = f.readline().split()[0]
        except Exception:  # noqa: BLE001
            pass
        return {"seconds": seconds, "cpu_idle_pct": round(pct, 2), "load1": load1,
                "at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    except Exception:  # noqa: BLE001
        return None


def _sample_peak_temp(seconds, interval=2):
    peak = None
    end = time.time() + seconds
    while time.time() < end:
        vals = []
        for i in range(64):
            path = "/sys/class/thermal/thermal_zone%d/temp" % i
            try:
                with open(path) as f:
                    vals.append(int(f.read().strip()) / 1000.0)
            except Exception:  # noqa: BLE001
                continue
        if vals and (peak is None or max(vals) > peak):
            peak = max(vals)
        time.sleep(min(interval, max(0.2, end - time.time())))
    return peak


def _edac_counts():
    total = 0
    base = "/sys/devices/system/edac/mc"
    if not os.path.isdir(base):
        return "-"
    for mc in os.listdir(base):
        for key in ("ce_count", "ue_count"):
            try:
                with open(os.path.join(base, mc, key)) as f:
                    total += int(f.read().strip())
            except Exception:  # noqa: BLE001
                continue
    return "CE+UE=%d" % total


def _leftovers(env):
    """已废弃：保留仅为兼容外部调用。
    G11 已改用 _containers()，只统计本平台自建对象——
    旧实现用 `ps -aq | wc -l` 数全部容器，机器上任何一个无关容器
    都会把整轮 Run 拦在门外。"""
    count = 0
    rt = (env.get("runtime") or {}).get("name")
    if rt in ("podman", "docker"):
        rc, out = _run([rt, "ps", "-aq"], timeout=15)
        count += len([l for l in out.splitlines() if l.strip()])
    if shutil.which("runc"):
        rc, out = _run(["runc", "list", "-q"], timeout=10)
        count += len([l for l in out.splitlines() if l.strip()])
    return count
