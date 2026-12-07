#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe.py — 环境指纹与能力矩阵。

平台启动即调用 collect()，结果落证据 00-pre/env.json。
用例的可执行性完全由能力矩阵推导，不做平台内置的"支持清单"，
这样同一份 catalog 在 x86 虚拟机上和在 目标真机上会自动得到不同结论。
"""
from __future__ import annotations

import json, os, platform, re, shutil, subprocess

TOOLS = {
    "sysbench": ["sysbench", "--version"],
    "fio": ["fio", "--version"],
    "stress_ng": ["stress-ng", "--version"],
    "iperf3": ["iperf3", "--version"],
    "hyperfine": ["hyperfine", "--version"],
    "jq": ["jq", "--version"],
    # numactl 没有 --version 选项，用 --hardware：既能判存在，也顺带取到节点数
    "numactl": ["numactl", "--hardware"],
    "bpftrace": ["bpftrace", "--version"],
    "criu": ["criu", "--version"],
    "podman": ["podman", "--version"],
    "docker": ["docker", "--version"],
    "runc": ["runc", "--version"],
    "node": ["node", "-v"],
    "java": ["java", "-version"],
    "gcc": ["gcc", "--version"],
    "git": ["git", "--version"],
    "zstd": ["zstd", "--version"],
    "lz4": ["lz4", "--version"],
    "make": ["make", "--version"],
    "python3": ["python3", "-V"],
    "trivy": ["trivy", "--version"],
    "smartctl": ["smartctl", "--version"],
    "nvme": ["nvme", "--version"],
    "sensors": ["sensors", "-v"],
    "turbostat": ["turbostat", "--version"],
}


def _run(cmd, timeout=8, shell=False):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=timeout, shell=shell)
        out = p.stdout.decode("utf-8", "replace").strip()
        return p.returncode, out
    except Exception as exc:  # noqa: BLE001
        return 127, str(exc)


def _first_line(text, limit=80):
    line = (text or "").strip().splitlines()
    return (line[0][:limit] if line else "")


def _read(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except Exception:  # noqa: BLE001
        return ""


def _meminfo():
    info = {}
    for line in _read("/proc/meminfo").splitlines():
        m = re.match(r"(\w+):\s+(\d+)", line)
        if m:
            info[m.group(1)] = int(m.group(2))
    return info


def _disks():
    out = {}
    rc, text = _run(["df", "-Pk"])
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 6:
            continue
        dev, _blocks, _used, avail, _pct, mnt = parts[0], parts[1], parts[2], parts[3], parts[4], " ".join(parts[5:])
        if not dev.startswith("/") or dev.startswith("/dev/loop"):
            continue
        try:
            out[mnt] = {"dev": dev, "avail_gib": round(int(avail) / 1048576.0, 1)}
        except ValueError:
            continue
    return out


def _thermal():
    zones = []
    for i in range(64):
        path = "/sys/class/thermal/thermal_zone%d/temp" % i
        if not os.path.exists(path):
            continue
        try:
            val = int(_read(path)) / 1000.0
        except ValueError:
            continue
        kind = _read("/sys/class/thermal/thermal_zone%d/type" % i)
        zones.append({"zone": "thermal_zone%d" % i, "type": kind, "c": val})
    return zones


def _numa_nodes():
    nodes = 0
    for i in range(64):
        if os.path.isdir("/sys/devices/system/node/node%d" % i):
            nodes += 1
    return nodes


def _cpu_topology():
    """物理核 / 逻辑核 / 超线程 / cgroup 配额，四个数一次采清。

    为什么必须分开记：`os.cpu_count()` 给的是**逻辑核**（含 SMT）。开了超线程的
    机器上它是物理核的 1.5–2 倍。用例里 `--cpus=N --threads=N` 按逻辑核取值时，
    8 核 16 线程的机器会开 16 线程去抢 8 个物理核，跟真 16 物理核的机器在同一
    口径下并不可比 —— 而报告里只写一个"16 核"，两类机器看上去一模一样。

    所以这里把物理核与逻辑核都采出来，展示层同时列出，谁也别猜：
      logical  逻辑核（/proc 可见 CPU，含 SMT），并受 cgroup 配额约束
      physical 物理核（按 (package, core) 去重）
      smt      是否开启超线程（logical > physical）
      quota    cgroup CPU 配额折算核数，无限额时为 None
    """
    logical = os.cpu_count() or 0
    cores = set()
    for i in range(1024):
        base = "/sys/devices/system/cpu/cpu%d/topology" % i
        core = _read(os.path.join(base, "core_id"))
        if not core:
            continue
        cores.add((_read(os.path.join(base, "physical_package_id")), core))
    physical = len(cores) or logical

    quota = None
    # cgroup v2：cpu.max 形如 "200000 100000"，或 "max 100000"
    parts = _read("/sys/fs/cgroup/cpu.max").split()
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit() and int(parts[1]) > 0:
        quota = round(int(parts[0]) / float(parts[1]), 2)
    else:
        # cgroup v1
        q = _read("/sys/fs/cgroup/cpu/cpu.cfs_quota_us")
        p = _read("/sys/fs/cgroup/cpu/cpu.cfs_period_us")
        if q.isdigit() and int(q) > 0 and p.isdigit() and int(p) > 0:
            quota = round(int(q) / float(p), 2)

    eff = logical
    if quota:
        eff = max(1, int(quota))
    return {"logical": eff, "logical_raw": logical,
            "physical": physical, "smt": logical > physical, "quota": quota}


def _cgroup():
    fs = _read("/proc/filesystems")
    is_v2 = "cgroup2" in fs or os.path.exists("/sys/fs/cgroup/cgroup.controllers")
    controllers = [c for c in _read("/sys/fs/cgroup/cgroup.controllers").split() if c]
    return {"v2": bool(is_v2 and controllers), "controllers": controllers}


def _container_runtime():
    for name in ("podman", "docker", "nerdctl"):
        if shutil.which(name):
            rc, out = _run([name, "--version"])
            if rc == 0:
                return {"name": name, "version": _first_line(out)}
    if shutil.which("runc"):
        rc, out = _run(["runc", "--version"])
        if rc == 0:
            return {"name": "runc", "version": _first_line(out)}
    return None


def _image(env):
    """基础镜像：settings 里配的那一个优先，其次 IMAGE 环境变量，最后才猜。

    原来注释写「优先环境变量」，但 env 里并没有 image 键（image 正是这里算出来的），
    于是永远走猜的路径，而 podman images 里第一条带 sandboxbenchlab-sbx 的是数据库镜像 ——
    B09 的语言栈测试就跑进了 db 镜像，宿主/镜像两套口径打架。
    """
    preset = (env.get("image") or "").strip()
    if preset:
        return preset
    cfg = ((env.get("settings") or {}).get("image") or os.environ.get("IMAGE") or "").strip()
    if cfg:
        return cfg
    rt = (env.get("runtime") or {}).get("name")
    if rt in ("podman", "docker", "nerdctl"):
        rc, out = _run([rt, "images", "--format", "{{.Repository}}:{{.Tag}}"], timeout=15)
        if rc == 0:
            cands = [line.strip() for line in out.splitlines() if line.strip()]
            # base 优先于 db：同一个 sandboxbenchlab-sbx 前缀下，db 镜像不保证带通用工具链
            cands.sort(key=lambda s: (0 if "base" in s.lower() else 1, s))
            for line in cands:
                low = line.lower()
                if any(k in low for k in ("sandboxbenchlab-sbx", "alpine", "busybox", "ubi-minimal", "rockylinux")):
                    return line
    return ""


# 语言栈类能力必须按「沙箱镜像里有什么」来判断：
# B09 的 node/java/gcc 是在容器内执行的，宿主装没装与结论无关。
SANDBOX_TOOLS = ("python3", "node", "java", "javac", "gcc")


def _sandbox_tools(env):
    """在基础镜像里实测一遍工具链，返回 {工具: bool}。取不到就返回 {}。"""
    rt = (env.get("runtime") or {}).get("name")
    img = (env.get("image") or "").strip()
    if rt not in ("podman", "docker", "nerdctl") or not img:
        return {}
    script = ("for t in %s; do command -v $t >/dev/null 2>&1 "
              "&& echo \"$t=1\" || echo \"$t=0\"; done" % " ".join(SANDBOX_TOOLS))
    rc, out = _run([rt, "run", "--rm", img, "sh", "-c", script], timeout=60)
    if rc != 0:
        return {}
    res = {}
    for line in (out or "").splitlines():
        k, _, v = line.strip().partition("=")
        if k in SANDBOX_TOOLS and v in ("0", "1"):
            res[k] = (v == "1")
    return res


def collect(settings=None):
    settings = settings or {}
    mi = _meminfo()
    cg = _cgroup()
    disks = _disks()
    tools, versions = {}, {}
    for key, cmd in TOOLS.items():
        rc, out = _run(cmd, timeout=8)
        tools[key] = (rc == 0)
        versions[key] = _first_line(out) if rc == 0 else ""

    topo = _cpu_topology()
    env = {
        "arch": platform.machine(),
        "kernel": platform.release(),
        "os": _pretty_os(),
        "python": platform.python_version(),
        "hostname": platform.node(),
        "vendor": _dmi("sys_vendor"),
        "product": _dmi("product_name"),
        "cpu_model": _cpu_model(),
        # cpus 保持旧名以兼容既有调用方，语义固定为「逻辑核（含 SMT，受 cgroup 限额）」
        "cpus": topo["logical"],
        "cpus_logical": topo["logical"],
        "cpus_physical": topo["physical"],
        "cpus_smt": topo["smt"],
        "cpus_quota": topo["quota"],
        "mem_total_gib": round(mi.get("MemTotal", 0) / 1048576.0, 1),
        "mem_avail_gib": round(mi.get("MemAvailable", 0) / 1048576.0, 1),
        "swap_total_gib": round(mi.get("SwapTotal", 0) / 1048576.0, 1),
        "numa_nodes": _numa_nodes(),
        "cgroup": cg,
        "runtime": _container_runtime(),
        "thermal": _thermal(),
        "kvm": os.path.exists("/dev/kvm"),
        "ecc": _ecc_ok(),
        "cpufreq": os.path.isdir("/sys/devices/system/cpu/cpu0/cpufreq"),
        "netem": _modinfo("sch_netem"),
        "dm_error": _dm_error_ok(),
        "overlay": "overlay" in _read("/proc/filesystems"),
        "disks": disks,
        "tools": tools,
        "versions": versions,
        "uptime": _uptime(),
        "machine_id": _read("/etc/machine-id"),
        "boot_id": _read("/proc/sys/kernel/random/boot_id"),
        "probed_at": _now(),
        "settings": {k: settings.get(k) for k in ("net_peer", "ctx_service", "fio_dir", "image", "db_image")},
    }
    env["image"] = _image(env)
    env["sandbox_tools"] = _sandbox_tools(env)
    # 用例的环境准备脚本要按发行版改写（apt-get/dnf 与包名不同），
    # 所以族与包管理器必须随环境一起报给上层，不能等到执行时再猜。
    env["os_family"] = os_family()
    env["pkg_mgr"] = pkg_mgr(env["os_family"])
    env["is_vm"] = any(k in ((env.get("vendor") or "") + (env.get("product") or "") + (env.get("cpu_model") or "")).lower()
                       for k in ("vmware", "virtualbox", "kvm", "qemu", "hyper-v", "virtual"))
    env["env_class"] = classify(env)
    # 资产探测要排在 capabilities 之前：能力矩阵里有一组 asset_* 直接读这份结果。
    env["assets"] = asset_probe()
    env["capabilities"] = capabilities(env)
    env["sim"] = env["env_class"] != "target"
    return env


# 目标机识别：DMI 产品名命中这个词即判为目标机（target）。
# 换机型时改这一处即可，不要把品牌名散落到判定逻辑里。
TARGET_HINTS = (os.environ.get("SANDBOXBENCHLAB_TARGET_HINTS") or "target-model").lower().split(",")


def classify(env):
    blob = ((env.get("product") or "") + (env.get("cpu_model") or "")).lower()
    if env["arch"] == "aarch64" and any(h.strip() and h.strip() in blob for h in TARGET_HINTS):
        return "target"
    if env["arch"] == "aarch64":
        return "arm64-other"
    return "x86-vm" if "vmware" in ((env.get("vendor") or "") + (env.get("product") or "")).lower() else "x86"


def _criu_ok():
    if not shutil.which("criu"):
        return False
    rc, out = _run(["criu", "check"], timeout=25)
    return rc == 0 and "Looks good" in out


def _nvme_ok():
    if not shutil.which("nvme"):
        return False
    rc, out = _run(["nvme", "list"], timeout=15)
    return "/dev/nvme" in out


# ---------------------------------------------------------------- 门槛类能力
# 这批能力只为「这条用例该不该在这台机器上跑」服务，不进 env["tools"]：
# 记版本对判定没帮助，而每多 exec 一次 --version，探测就多一次 fork。
# 判定要的是「有没有」，不是「哪个版本」。
def _gpu_ok():
    """有计算卡才算：/dev/nvidia0 或 nvidia-smi 能列出设备。驱动在但没卡不算。"""
    import glob
    if glob.glob("/dev/nvidia[0-9]*"):
        return True
    if not shutil.which("nvidia-smi"):
        return False
    rc, out = _run(["nvidia-smi", "-L"], timeout=10)
    return rc == 0 and "GPU" in out


def _rdma_ok():
    """HCA 设备存在才叫有 RDMA；装了 perftest 但没卡，跑出来是自环，不作数。"""
    import glob
    if glob.glob("/sys/class/infiniband/*"):
        return True
    if not shutil.which("ibv_devices"):
        return False
    rc, out = _run(["ibv_devices"], timeout=10)
    return rc == 0 and any(l.strip() and not l.startswith(("device", "---"))
                           for l in out.splitlines()[1:])


def _numa_nodes():
    """可分配 CPU 的 NUMA 节点数。单节点机器上「核间交接」「跨节点带宽」无从谈起。"""
    if not shutil.which("numactl"):
        return 0
    rc, out = _run(["numactl", "-H"], timeout=10)
    m = re.search(r"available:\s*(\d+)", out)
    return int(m.group(1)) if (rc == 0 and m) else 0


def _bmc_ok():
    """BMC 要能真的连上：装了 ipmitool 但 BMC 不通，等于没有带外。"""
    if not shutil.which("ipmitool"):
        return False
    rc, _out = _run(["ipmitool", "mc", "info"], timeout=15)
    return rc == 0


def _pymod(name):
    """Python 模块：onnxruntime / faiss / ray 这类，装没装只能问解释器。"""
    rc, _out = _run(["python3", "-c", "import %s" % name], timeout=20)
    return rc == 0


def _which_any(*names):
    return any(shutil.which(n) for n in names)


def _net_src_ok():
    """源码能不能拿到：本地已有源码即成立，没有才回去探上游仓库。

    为什么要分两步：原来这条只看「能不能 git ls-remote 到 github」。
    实测遇到一种很难查的情况——`git ls-remote` 偶发超时（一次 8 秒
    内没回），判定就把 CPU-BUILD-01 记成 BLOCKED；而源码早在 /opt/sandboxbenchlab/bench/
    zstd-1.5.7 就位，构建完全能跑。更糟的是这个结果被 env 缓存 600 秒，
    一次网络抖动会锁死十条用例十分钟。

    所以口径改成「产物为准」：源码目录在，就是能拿到，不care 上游此刻通不通；
    目录不在，才回去探仓库（首次获取源码确实要联网）。
    """
    # 本机已有的源码副本（install.sh 随包带了 zstd 源码树）
    if os.path.isdir("/opt/sandboxbenchlab/bench/zstd-1.5.7"):
        return True
    if not shutil.which("git"):
        return False
    rc, _out = _run(["git", "ls-remote", "--exit-code",
                     "https://github.com/facebook/zstd.git", "HEAD"], timeout=8)
    return rc == 0


def _ecc_ok():
    import glob
    return bool(glob.glob("/sys/devices/system/edac/mc/mc*/ce_count"))


def _power_ok():
    import glob
    for path in glob.glob("/sys/class/powercap/*/energy_uj"):
        try:
            with open(path) as f:
                if f.read().strip().isdigit():
                    return True
        except Exception:  # noqa: BLE001
            continue
    if shutil.which("ipmitool"):
        rc, out = _run(["ipmitool", "dcmi", "power", "reading"], timeout=10)
        return rc == 0 and "Instantaneous" in out
    return False


def _image_exists(tag):
    """镜像是否存在。

    用 image inspect 而不是 image exists：exists 是 podman 专有子命令，
    docker 上恒返回非 0——在只有 docker 的机器上会把「镜像存在」误判成不存在，
    G 组直接被判成「缺数据库镜像」。
    """
    rt = _container_runtime()
    if not rt:
        return False
    try:
        return subprocess.run([rt["name"], "image", "inspect", tag],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def asset_probe():
    """探 /opt/sandboxbenchlab 下的实验资产与用例自带的配套文件是否存在。

    为什么要在能力矩阵里查资产：能力矩阵原先只查「本机有没有这个工具」，
    没查「用例脚本要读的那个文件在不在」。结果是 5 条用例在页面上显示
    READY，一跑第一步就断在 No such file——那不是设备不行，是这条用例
    在本机根本没条件跑，却没有任何地方把它说出来。

    这里只做「存在与否」，不做版本比对：路径按用例实际会读的位置列举，
    与 manifest.json 的落点一一对应。缺了哪个由 readiness 判 BLOCKED，
    页面直接显示缺的是哪个路径，补什么一目了然。
    """
    want = {
        # AG 组：回放器 / 代码任务 / RL 环境（验证档未随包提供，需现场自备）
        "replay": ["/opt/sandboxbenchlab/bin/replay", "/opt/sandboxbenchlab/cases/sbx-traj-01/trajectories.tar.zst"],
        "codebench": ["/opt/sandboxbenchlab/bin/codebench", "/opt/sandboxbenchlab/cases/sbx-codetask-01"],
        "rlbench": ["/opt/sandboxbenchlab/bin/rlbench", "/opt/sandboxbenchlab/cases/sbx-rl-01/envs"],
        # DO 组：金融组件与故障注入器
        "app-fin-01": ["/opt/sandboxbenchlab/cases/app-fin-01/run.py"],
        "fault": ["/opt/sandboxbenchlab/bin/fault.py", "/opt/sandboxbenchlab/cases/rel-fault-01/inject.txt"],
        # 语言任务集：CPU-RUNTIME-01 的 py240 / java-node / node
        "py240": ["/opt/sandboxbenchlab/cases/py240"],
        "javannode": ["/opt/sandboxbenchlab/cases/java-node/harness.jar"],
        # 存储与图：已有资产的项，缺了同样要拦
        "stor-block-01": ["/opt/sandboxbenchlab/cases/stor-block-01/matrix.txt"],
        "app-graph-01": ["/opt/sandboxbenchlab/cases/app-graph-01/matrix.txt"],
        "gapbs": ["/opt/sandboxbenchlab/bench/gapbs/bfs", "/opt/sandboxbenchlab/bench/gapbs/pr",
                  "/opt/sandboxbenchlab/bench/gapbs/spmv"],
        "stream_src": ["/opt/sandboxbenchlab/bench/stream/stream.c"],
        "stream_bin": ["/opt/sandboxbenchlab/bench/stream/stream.v510"],
        "memlat": ["/opt/sandboxbenchlab/bin/mem-lat"],
        "allocbench": ["/opt/sandboxbenchlab/bin/allocbench"],
        "stor-algo-01": ["/opt/sandboxbenchlab/data/stor-algo-01"],
        "db-oltp-01": ["/opt/sandboxbenchlab/cases/db-oltp-01/samples", "/opt/sandboxbenchlab/cases/db-oltp-01/rw.sql"],
        # APP-MEDIA-01：24 条 ffmpeg 配置清单 + 视频素材。素材由 install 时的
        # app-media-01_media.sh 生成，图像素材由 img_bench.py --gen 生成。
        "app-media-01": ["/opt/sandboxbenchlab/cases/app-media-01/video.txt",
                 "/opt/sandboxbenchlab/data/media/clip-1080p.mp4"],
        # APP-EDA-01：三份 FIR 设计与两个 testbench。只有 verilator 没有设计源码，
        # 第 1 步 sha256sum design/*.v 就是空匹配，整条断在那
        "app-eda-01": ["/opt/sandboxbenchlab/cases/app-eda-01/design/fir_a.v",
                 "/opt/sandboxbenchlab/cases/app-eda-01/tb/tb_fir.cpp"],
    }
    out = {}
    for key, paths in want.items():
        missing = [p for p in paths if not os.path.exists(p)]
        out[key] = {"ok": not missing, "missing": missing, "checked": paths}
    return out


def capabilities(env):
    t = env["tools"]
    cg = env["cgroup"]
    disks = env["disks"]
    big_disk = max([d["avail_gib"] for d in disks.values()] or [0]) >= 2048
    sb = env.get("sandbox_tools") or {}
    assets = env.get("assets") or {}

    def tool(k):
        """语言栈类工具以沙箱镜像内实测为准；探不到镜像时才退回宿主。"""
        return sb[k] if k in sb else t.get(k, False)

    java_ok = tool("java")
    if "javac" in sb:
        java_ok = java_ok and sb["javac"]   # B09 要 javac 编译再跑，只有 JRE 不够
    caps = {
        "container": bool(env["runtime"]),
        "cgroup2": cg["v2"] and all(c in cg["controllers"] for c in ("cpu", "memory", "pids")),
        "kvm": env["kvm"],
        "criu": _criu_ok(),
        "thermal": len(env["thermal"]) > 0,
        "cpufreq": env["cpufreq"],
        "ecc": _ecc_ok(),
        "nvme": _nvme_ok(),
        "power": _power_ok(),
        "net_peer": bool((env.get("settings") or {}).get("net_peer")),
        "ctx_service": bool((env.get("settings") or {}).get("ctx_service")),
        "netem": env["netem"],
        "dm_error": env["dm_error"],
        "overlay": env["overlay"],
        "sysbench": t.get("sysbench", False),
        "fio": t.get("fio", False),
        "stream": shutil.which("stream") is not None,
        "stress_ng": t.get("stress_ng", False),
        "iperf3": t.get("iperf3", False),
        "hyperfine": t.get("hyperfine", False),
        "jq": t.get("jq", False),
        "bpftrace": t.get("bpftrace", False),
        "node": tool("node"),
        "java": java_ok,
        "gcc": tool("gcc"),
        "trivy": t.get("trivy", False),
        "aarch64": env["arch"] == "aarch64",
        "bigmem": env["mem_total_gib"] >= 200,
        "bigdisk": big_disk,
        "capsh": shutil.which("capsh") is not None,
        "nsenter": shutil.which("nsenter") is not None,
        "pg": all(shutil.which(x) for x in ("pgbench", "initdb", "postgres")),
        "redis": all(shutil.which(x) for x in ("redis-server", "redis-benchmark", "redis-cli")),
        "db_image": _image_exists((env.get("settings") or {}).get("db_image")
                                  or "localhost/sandboxbenchlab-sbx/db:1"),
        # ---- 门槛类：决定「这条用例在不在本机跑」，不是「跑多好」----
        "numactl": bool(t.get("numactl", False)),
        # 宿主侧语言栈：CPU-RUNTIME-01/CPU-BUILD-01 这类在宿主编译与运行，
        # 沙箱镜像里有 gcc/node 不等于宿主有。
        "host_gcc": bool(t.get("gcc", False)),
        "host_node": bool(t.get("node", False)),
        "host_java": bool(t.get("java", False)),
        "numa": _numa_nodes() >= 2,
        # 编译类用例不只需要 gcc：CPU-BUILD-01 要 git 拉源码，STOR-ALGO-01 要 zstd/lz4 做压缩基准。
        # 之前只写 host_gcc，结果缺 git/zstd/lz4 的机器也被判成「可跑」，真跑第一步就断——门槛要卡在真正会断的地方。
        "git": bool(t.get("git", False)),
        "zstd": bool(t.get("zstd", False)),
        "lz4": bool(t.get("lz4", False)),
        "net_src": _net_src_ok(),
        "gpu": _gpu_ok(),
        "rdma": _rdma_ok(),
        "bmc": _bmc_ok(),
        "mpi": _which_any("mpirun", "mpiexec"),
        "ffmpeg": _which_any("ffmpeg"),
        # verilator 只查「命令在不在」是不够的：EPEL 的 verilator 5.022
        # 把 include/ 下的运行时文件（verilated.mk、verilated_std.sv）漏掉了，
        # 命令能跑、--version 正常，但一 --build 就报
        # `No rule to make target .../verilated.mk`。这不是设备问题，
        # 是包装残缺，必须在探测阶段就拦下来，别让用例跑到第 2 步才失败。
        "verilator": _which_any("verilator") and _verilator_complete(),
        "duckdb": _which_any("duckdb"),
        "memtier": _which_any("memtier_benchmark"),
        "lammps": _which_any("lmp", "lmp_mpi"),
        "openfoam": _which_any("foamRun", "simpleFoam"),
        "s3": _which_any("mc", "warp", "aws"),
        "kafka": _which_any("rpk", "kafka-topics.sh", "redpanda"),
        "onnx": _pymod("onnxruntime"),
        "faiss": _pymod("faiss"),
        "ray": _which_any("ray") or _pymod("ray"),
        # ---- 资产类：决定「这条用例的配套文件在不在」，不是「设备强不强」----
        # 取值与 asset_probe() 的键一致；readiness 缺它即 BLOCKED，并报出具体路径。
        # 以前这层不查，SBX-TRAJ-01/SBX-CODETASK-01/SBX-RL-01/APP-FIN-01/REL-FAULT-01 在页面上都是 READY，
        # 真跑全部断在第一步的 No such file——「显示可跑、一跑就断」的根源就在这。
        "asset_replay": _asset_ok(assets, "replay"),
        "asset_codebench": _asset_ok(assets, "codebench"),
        "asset_rlbench": _asset_ok(assets, "rlbench"),
        "asset_fn01": _asset_ok(assets, "app-fin-01"),
        "asset_fault": _asset_ok(assets, "fault"),
        "asset_py240": _asset_ok(assets, "py240"),
        "asset_javanode": _asset_ok(assets, "javannode"),
        "asset_io01": _asset_ok(assets, "stor-block-01"),
        "asset_gr01": _asset_ok(assets, "app-graph-01"),
        "asset_gapbs": _asset_ok(assets, "gapbs"),
        "asset_stream_src": _asset_ok(assets, "stream_src"),
        "asset_stream_bin": _asset_ok(assets, "stream_bin"),
        "asset_memlat": _asset_ok(assets, "memlat"),
        "asset_allocbench": _asset_ok(assets, "allocbench"),
        "asset_st01": _asset_ok(assets, "stor-algo-01"),
        "asset_db02": _asset_ok(assets, "db-oltp-01"),
        # APP-MEDIA-01 的配置清单与视频素材：只有 ffmpeg 没有素材，第 1 步
        # `sha256sum /opt/sandboxbenchlab/data/media/*` 是空匹配，整条用例断在这
        "asset_md01": _asset_ok(assets, "app-media-01"),
        "asset_ed01": _asset_ok(assets, "app-eda-01"),
    }
    return caps


def _asset_ok(assets, key):
    return bool((assets or {}).get(key, {}).get("ok"))


def _verilator_complete():
    """verilator 的运行时文件在不在。

    `--version` 能跑不代表能用：EPEL 的 5.022 只装了二进制，include/ 下的
    verilated.mk 与 verilated_std.sv 都没有，一 --build 就断在 make。
    这两个文件是「能不能编出仿真器」的前提，缺了就当没有 verilator。
    """
    roots = []
    for p in ("/usr/share/verilator", "/usr/local/share/verilator"):
        if os.path.isdir(os.path.join(p, "include")):
            roots.append(os.path.join(p, "include"))
    # VERILATOR_ROOT 指到哪里就再补一个，覆盖自编译安装到非标准前缀的情况
    try:
        import subprocess
        out = subprocess.run(["verilator", "--getenv", "VERILATOR_ROOT"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=10)
        root = (out.stdout or b"").decode("utf-8", "replace").strip()
        if root and os.path.isdir(os.path.join(root, "include")):
            roots.append(os.path.join(root, "include"))
    except (OSError, subprocess.SubprocessError):
        pass
    for d in roots:
        if os.path.isfile(os.path.join(d, "verilated.mk")):
            return True
    return False


CAP_LABEL = {
    "container": "容器运行时（podman/docker/runc）",
    "cgroup2": "cgroup v2 且 cpu/memory/pids 控制器齐全",
    "kvm": "/dev/kvm 可用（嵌套虚拟化）",
    "criu": "CRIU 检查点工具可用",
    "thermal": "带内温区 thermal_zone",
    "cpufreq": "cpufreq 频率统计",
    "ecc": "EDAC/ECC 计数",
    "nvme": "nvme-cli 与真实 NVMe 设备",
    "power": "功率计量（RAPL/BMC）",
    "net_peer": "独立网络对端（100G 负载机）",
    "ctx_service": "上下文/KV 服务端",
    "netem": "tc netem 模块（丢包/延迟注入）",
    "dm_error": "dm-error 模块（IO 错误注入）",
    "overlay": "overlayfs 支持",
    "sysbench": "sysbench",
    "fio": "fio",
    "stream": "STREAM 二进制",
    "stress_ng": "stress-ng",
    "iperf3": "iperf3",
    "bpftrace": "bpftrace",
    "node": "Node.js",
    "java": "Java",
    "bigmem": "≥200GiB 内存",
    "bigdisk": "≥2TiB 专用测试卷",
    "trivy": "trivy 镜像扫描",
    "aarch64": "aarch64 架构（目标机口径）",
    "pg": "PostgreSQL 工具链（pgbench/initdb/postgres）",
    "redis": "Redis 工具链（redis-server/benchmark/cli）",
    "db_image": "数据库沙箱镜像 sandboxbenchlab-sbx/db",
    # ---- 门槛类 ----
    "numactl": "numactl（按节点绑定）",
    "host_gcc": "宿主 gcc（编译类用例在宿主编译）",
    "host_node": "宿主 Node.js",
    "host_java": "宿主 Java",
    "numa": "≥2 个可用 NUMA 节点",
    "gpu": "计算 GPU（/dev/nvidia* 或 nvidia-smi 可见）",
    "rdma": "RDMA 网卡（/sys/class/infiniband）",
    "bmc": "BMC 带外管理（ipmitool 能连上）",
    "mpi": "MPI 运行时（mpirun）",
    "ffmpeg": "ffmpeg",
    "verilator": "verilator",
    "duckdb": "DuckDB 命令行",
    "memtier": "memtier_benchmark",
    "lammps": "LAMMPS（lmp）",
    "openfoam": "OpenFOAM（foamRun）",
    "s3": "对象存储客户端（mc/warp/aws）",
    "kafka": "Kafka/Redpanda（rpk 或 kafka-topics.sh）",
    "onnx": "onnxruntime（Python 模块）",
    "faiss": "faiss（Python 模块）",
    "ray": "Ray（ray 命令或 Python 模块）",
    "git": "git（编译类用例要拉源码）",
    "zstd": "zstd 命令（压缩基准）",
    "lz4": "lz4 命令（压缩基准）",
    "net_src": "源码仓库可达（能 git clone 到上游）",
    # ---- 资产类：写清「缺的是哪个路径」，页面上直接能照着补 ----
    "asset_replay": "SBX-TRAJ-01 回放器与固定轨迹集（/opt/sandboxbenchlab/bin/replay、cases/sbx-traj-01）",
    "asset_codebench": "SBX-CODETASK-01 代码任务集与执行器（/opt/sandboxbenchlab/bin/codebench、cases/sbx-codetask-01）",
    "asset_rlbench": "SBX-RL-01 环境与验证器（/opt/sandboxbenchlab/bin/rlbench、cases/sbx-rl-01）",
    "asset_fn01": "APP-FIN-01 金融组件（/opt/sandboxbenchlab/cases/app-fin-01）",
    "asset_fault": "REL-FAULT-01 故障注入器与注入清单（/opt/sandboxbenchlab/bin/fault.py、cases/rel-fault-01）",
    "asset_py240": "CPU-RUNTIME-01 Python 240 项任务集（/opt/sandboxbenchlab/cases/py240）",
    "asset_javanode": "CPU-RUNTIME-01 Java/Node 任务集（/opt/sandboxbenchlab/cases/java-node）",
    "asset_io01": "STOR-BLOCK-01 IO 配置矩阵（/opt/sandboxbenchlab/cases/stor-block-01/matrix.txt）",
    "asset_gr01": "APP-GRAPH-01 图配置矩阵（/opt/sandboxbenchlab/cases/app-graph-01/matrix.txt）",
    "asset_gapbs": "APP-GRAPH-01 图内核（/opt/sandboxbenchlab/bench/gapbs）",
    "asset_stream_src": "MEM-BANDWIDTH-01 STREAM 源码（/opt/sandboxbenchlab/bench/stream/stream.c）",
    "asset_stream_bin": "MEM-BANDWIDTH-01 STREAM 二进制（/opt/sandboxbenchlab/bench/stream/stream.v510）",
    "asset_memlat": "MEM-LATENCY-01 内存延迟探针（/opt/sandboxbenchlab/bin/mem-lat）",
    "asset_allocbench": "MEM-ALLOC-01 分配器采样器（/opt/sandboxbenchlab/bin/allocbench）",
    "asset_st01": "STOR-ALGO-01 测试向量（/opt/sandboxbenchlab/data/stor-algo-01）",
    "asset_db02": "DB-OLTP-01 样本 SQL 与 rw.sql（/opt/sandboxbenchlab/cases/db-oltp-01）",
}


def asset_hint(assets, key):
    """某个资产键缺的具体路径，逗号连接。缺省返回空串。"""
    info = (assets or {}).get(key) or {}
    return "、".join(info.get("missing") or [])

# 纯软件缺失：补个包、换个镜像就能解决，不能拿它给被测对象降级。
# B09 的判据本身就是「能跑通的语言栈有几套」，缺语言已经被 ok_langs 计入了；
# 再叠一层 LIMITED 等于用环境没装好去否定沙箱能力。
# 补装办法：设置页「镜像工具链」或 deploy/install.sh（nodejs / java-17-openjdk-devel）。
SOFT_CAPS = {"node", "java", "gcc", "python3"}


def shelve_why(case):
    """搁置原因。空串表示没搁置。

    搁置与 BLOCKED 在页面上都算「本机跑不了」，但原因不同：
    BLOCKED 是这台机器缺某项能力（补上就能跑），搁置是这条用例本机就不做
    （缺商业介质、要下数 GB 模型、补上也已不是同一件事）。混成一句会让人
    一直去补永远补不齐的东西。
    """
    sh = (case or {}).get("shelve")
    if not sh:
        return ""
    if isinstance(sh, str):
        return sh
    return sh.get("why") or ""


def _asset_key(name):
    """能力键 → 资产键。asset_stream_src → stream_src；非资产键返回 None。

    asset_probe 的 want 键与能力键去掉 asset_ 前缀后一一对应（stor-block-01 / app-graph-01 /
    stor-algo-01 / db-oltp-01 也保持一致），所以这里是直取，不做数字后缀的模糊匹配——
    模糊匹配会把 asset_io01 猜成别的键，反而掩盖真实的缺失。
    """
    return name[len("asset_"):] if name.startswith("asset_") else None


def _lack(n, caps, assets):
    """某个能力键是否缺失。assets 在场时以资产探测结果为准。

    caps 本身就是从 assets 推出来的，两者正常情况下一致；这里再对一遍是
    因为 caps 可能来自缓存（上一轮 env_survey 落盘的清单），而资产是磁盘上的
    实物——目录被清掉之后缓存还留着 True，只有这一层能发现。
    """
    if not caps.get(n):
        return True
    key = _asset_key(n)
    if key and assets:
        info = assets.get(key)
        if info is not None and not info.get("ok"):
            return True
    return False


def readiness(case, caps, assets=None):
    """返回 (state, reasons, missing)。state: READY / DEGRADED / BLOCKED

    assets 是本机资产探测结果（probe.asset_probe()）。missing 仍是「能力键」
    列表（供程序判断），而「缺哪个路径」由 reason_text 用同一份 assets 翻出来。
    """
    if shelve_why(case):
        return "BLOCKED", [], []
    miss_req = [c for c in case.get("requires", []) if _lack(c, caps, assets)]
    miss_deg = [c for c in case.get("degrade", []) if _lack(c, caps, assets)]
    if miss_req:
        return "BLOCKED", miss_req + miss_deg, miss_req
    if miss_deg:
        return "DEGRADED", miss_deg, []
    return "READY", [], []


def missing_paths(caps, names, assets):
    """把缺的能力键翻成「缺的具体路径」，供页面与日志直接列出来。"""
    out = []
    for n in names or []:
        key = _asset_key(n)
        if key:
            info = (assets or {}).get(key) or {}
            out.extend(info.get("missing") or [])
    return out


def gap_note(caps, name, assets=None):
    """单个能力键的「缺什么」。资产类直接列出缺失路径，不做二次猜测。"""
    lab = CAP_LABEL.get(name, name)
    key = _asset_key(name)
    if key and assets:
        miss = asset_hint(assets, key)
        if miss:
            return "%s：缺 %s" % (lab, miss)
    return lab


def reason_text(caps, names, assets=None):
    return "；".join(gap_note(caps, n, assets) for n in names)


def _os_release():
    """把 /etc/os-release 读成字典。没有这个文件的系统返回空。"""
    out = {}
    text = _read("/etc/os-release") or _read("/usr/lib/os-release")
    for line in (text or "").splitlines():
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


# 发行版族决定「用哪个包管理器、包叫什么名」。这三族之间不通用：
# Rocky 上 apt 不存在，Ubuntu 上 dnf 不存在，包名也各叫各的。
RHEL_IDS = {"rhel", "centos", "rocky", "almalinux", "alma", "fedora", "ol",
            "oracle", "anolis", "openeuler", "opencloudos", "tencentos",
            "kylin", "bid", "cve"}
DEB_IDS = {"debian", "ubuntu", "linuxmint", "deepin", "uos", "kali", "raspbian",
           "neokylin", "uniontech"}
SUSE_IDS = {"sles", "suse", "opensuse", "opensuse-leap", "opensuse-tumbleweed"}


def os_family():
    """rhel / debian / suse / unknown —— 只看事实，不猜。

    优先读 os-release 的 ID 与 ID_LIKE（ID_LIKE 比 ID 更能说明血统：
    Rocky 的 ID=rocky、ID_LIKE="rhel centos fedora"）；读不到再按
    已有的包管理器兜底——这比按 platform.system() 判断可靠得多。
    """
    osr = _os_release()
    ids = [osr.get("ID", "")] + (osr.get("ID_LIKE", "") or "").split()
    ids = [x.strip().lower() for x in ids if x and x.strip()]
    if any(x in RHEL_IDS for x in ids):
        return "rhel"
    if any(x in DEB_IDS for x in ids):
        return "debian"
    if any(x in SUSE_IDS for x in ids):
        return "suse"
    if shutil.which("dnf") or shutil.which("yum"):
        return "rhel"
    if shutil.which("apt-get"):
        return "debian"
    if shutil.which("zypper"):
        return "suse"
    return "unknown"


def pkg_mgr(family=None):
    """本机用来装包的可执行文件。族内还有分支（RHEL 老版本只有 yum）。"""
    fam = family or os_family()
    order = {"rhel": ("dnf", "yum"), "debian": ("apt-get", "apt"),
             "suse": ("zypper",)}.get(fam)
    if not order:
        order = ("dnf", "apt-get", "zypper", "yum")
    for name in order:
        if shutil.which(name):
            return name
    return ""


def _pretty_os():
    for path in ("/etc/os-release", "/usr/lib/os-release"):
        text = _read(path)
        if text:
            m = re.search(r'PRETTY_NAME="?([^"\n]+)', text)
            if m:
                return m.group(1)
    return "%s %s" % (platform.system(), platform.release())


def _dmi(field):
    for base in ("/sys/class/dmi/id/",):
        val = _read(base + field)
        if val:
            return val
    return ""


def _cpu_model():
    rc, out = _run(["sh", "-c", "grep -m1 'model name' /proc/cpuinfo | cut -d: -f2"])
    if rc == 0 and out:
        return out.strip()
    return platform.processor()


def _modinfo(name):
    rc, _out = _run(["sh", "-c", "modinfo -F name %s 2>/dev/null" % name], timeout=8)
    if rc == 0:
        return True
    return name.replace("_", "-") in _read("/proc/modules")


def _dm_error_ok():
    """dm-error target 是否可用。

    不能用 modprobe dm_error 判断：RHEL 上是独立模块，Ubuntu 常见情况是
    没有独立 .ko、target 内建在 dm_mod 里——modprobe 找不到不代表不可用。
    以 device-mapper 实际注册的 target 清单为准，这才是设备无关的判据。
    """
    rc, out = _run(["sh", "-c", "dmsetup targets 2>/dev/null"], timeout=8)
    if rc == 0:
        for line in out.splitlines():
            if line.split()[:1] == ["error"]:
                return True
    return _modinfo("dm_error")


def _uptime():
    rc, out = _run(["sh", "-c", "uptime -p 2>/dev/null || cat /proc/uptime"])
    return out.strip() if rc == 0 else ""


def _now():
    import datetime
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


if __name__ == "__main__":
    print(json.dumps(collect(), ensure_ascii=False, indent=1))
