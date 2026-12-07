# -*- coding: utf-8 -*-
"""fit_os.py — v3 用例的「发行版适配」声明，开发侧数据源。

由 build_catalog_v3.py 合并进 catalog：
    env_fit.pkg[fam]   -> 该族要装的包（debian 取 env 原文，rhel 由 PKG_MAP 换算）
    env_fit.subs[fam]  -> 该族要替换的字面串（发行版专属路径、参数）
    env_fit.arch[arch] -> 架构相关字面串（目标真机/aarch64 用，x86 上为空）
    env_fit.note       -> 换算里需要人知道的事（版本不同、包来自 EPEL、无对应包）

为什么 debian 一侧自动取原文：
    catalog 里的 env 本来就是照 Ubuntu 写的。把它当基准、只换算另一侧，
    才谈得上「换台机器跑同一条用例」——两边都靠手写，早晚对不上。

写 PKG_MAP 的规矩：
    1. 只在「确实等价」时才映射。版本不同（openjdk-25 → 17）、来源不同（EPEL）、
       没有对应包（warp）的，一律写进 NOTES，让人看见差异，不假装一样。
    2. 不为了消灭 unknown 而凑数：映射表里没有的包名原样带过去，并按同名尝试装。
       装不上会在 env 里打出 `[装包未成功]`，比悄悄跳过强。
    3. 只映射「装什么」，不映射「怎么测」。参数、阈值、轮次归 tier_fit 管。
"""
from __future__ import annotations

import re

# ---------------------------------------------------------------- 包名映射
# 键 = Debian/Ubuntu 包名（catalog 原文口径）；值 = RHEL 系等价包（可多个）。
PKG_MAP = {
    # 编译与构建
    "build-essential": ["gcc", "gcc-c++", "make"],
    "git": ["git"],
    "time": ["time"],
    "python3": ["python3"],
    "python3-pip": ["python3-pip"],
    # 运行时
    "openjdk-25-jdk": ["java-17-openjdk-devel"],
    "nodejs": ["nodejs"],
    "npm": ["npm"],
    # 基础工具
    "numactl": ["numactl"],
    "linux-tools-generic": ["kernel-tools"],
    "sysbench": ["sysbench"],
    "wget": ["wget"],
    "openssl": ["openssl"],
    "iproute2": ["iproute"],
    "ethtool": ["ethtool"],
    "dmidecode": ["dmidecode"],
    "pciutils": ["pciutils"],
    "util-linux": ["util-linux"],
    "ipmitool": ["ipmitool"],
    "jq": ["jq"],
    "systemd": ["systemd"],
    # IO 与存储
    "fio": ["fio"],
    "nvme-cli": ["nvme-cli"],
    "zstd": ["zstd"],
    "lz4": ["lz4"],
    "xxhash": ["xxhash"],
    "libisal-dev": ["isa-l-devel"],
    # 网络
    "iperf3": ["iperf3"],
    "nghttp2-client": ["nghttp2"],
    "perftest": ["perftest"],
    "ibverbs-utils": ["libibverbs-utils"],
    "rdma-core": ["rdma-core"],
    # 运行时与中间件
    "runc": ["runc"],
    "criu": ["criu"],
    "postgresql-client": ["postgresql", "postgresql-server"],
    "redis-server": ["redis"],
    "valkey-server": ["valkey"],
    "memtier_benchmark": ["memtier_benchmark"],
    # 媒体
    "ffmpeg": ["ffmpeg-free"],
    "python3-pil": ["python3-pillow"],
}

# 换算里必须让人知道的事：版本、来源、有没有对应包。会进 env_fit.note，
# 详情页「环境准备」下面直接显示——不让「同名不同物」混过去。
NOTES = {
    "openjdk-25-jdk": "Rocky 9.2 仓库没有 JDK 25，RHEL 侧用 java-17-openjdk-devel（LTS）；"
                      "跨版本比 Java 运行时数据时，两边要分别记录版本",
    "linux-tools-generic": "perf 在 RHEL 由 kernel-tools 提供（Ubuntu 是 linux-tools-generic）",
    "libisal-dev": "RHEL 侧叫 isa-l-devel，在 EPEL；本机没配 EPEL 时装不上，不影响其余步骤",
    "ffmpeg": "RHEL 基础仓库只有 ffmpeg-free（不含部分编码器）；需要完整版要走第三方源，"
              "编解码覆盖范围与 Ubuntu 的 ffmpeg 不完全一致",
    "valkey-server": "RHEL 9 仓库没有 valkey，用 redis 顶替时要在结论里写明不是同一实现",
    "postgresql-client": "RHEL 的 PostgreSQL 客户端与服务端包名分别是 postgresql / postgresql-server，"
                         "可执行文件在 /usr/bin 而不是 /usr/lib/postgresql/<ver>/bin",
    "memtier_benchmark": "memtier_benchmark 在 RHEL 上来自 EPEL，版本可能与 Ubuntu 不同",
    "warp": "warp 是 MinIO 的二进制，RHEL 仓库没有；按同名尝试装，装不上就留证",
}

# ---------------------------------------------------------------- 逐例补充
# PKG_MAP 表达不了的两类：
#   1. 发行版专属的参数（Debian 的 pip --break-system-packages，RHEL 的 pip 没这个开关）
#   2. 发行版专属的安装路径（PostgreSQL 的 bin 目录）
# 只写「在这里确实不同」的字面串，找不到会记未命中。
SUBS = {
    "CPU-RUNTIME-01": {
        "rhel": [
            # Debian 的 pip 被 PEP668 锁住才需要这个开关；RHEL 的 pip 不认这个参数，
            # 原样带过去就是 "no such option" 直接失败。连后面那个空格一起吃掉，
            # 否则替换完会留下双空格（不影响执行，但证据里难看）。
            ("--break-system-packages ", ""),
        ],
    },
    "DB-OLTP-01": {
        "rhel": [
            ("/usr/lib/postgresql/18/bin/postgres", "/usr/bin/postgres"),
            ("/usr/lib/postgresql/18/bin/initdb", "/usr/bin/initdb"),
        ],
    },
    "STOR-OBJ-01": {
        # 条件写法整行替掉：`which warp || apt-get install -y warp` 在 RHEL 上
        # 后半段必然失败，而且它是这一行的退出码。
        "rhel": [
            ("which warp || apt-get install -y warp",
             "which warp || echo '[无 warp] RHEL 仓库没有 warp，本步留证跳过'"),
        ],
    },
}

# ---------------------------------------------------------------- 架构段
# 真机 目标是 aarch64。到那时要改的是「指令集参数」与「绑核/设备路径」，
# 不是包名（arm 与 x86 的包名在同一个发行版里相同）。
# 形如 {"aarch64": [["-march=x86-64-v3", "-march=armv8.2-a"]]}。
# 现在两台都是 x86 虚拟机，这一段留空——留结构不留假数据。
ARCH_SUBS = {
    # "MEM-BANDWIDTH-01": {"aarch64": [("-march=native", "-march=armv8.2-a+simd")]},
}

# 不属于「装包」但会因发行版失效的环境写法，逐例在这里登记一句话，
# 让详情页能解释「为什么这条在本机不装包」。
ENV_NOTE = {
    "MEM-ALLOC-01": "验证档把装包换成工具检查（不装包、不改现场）",
    "STOR-ALGO-01": "验证档把装包换成工具检查（不装包、不改现场）",
}


def apt_pkgs(env_text):
    """从 env 里取出 apt 装的包名（按出现顺序，去重）。

    catalog 的写法就一种：`apt-get install -y a b c`。不解析复杂 shell——
    解析器越聪明，越会在没人看的地方改变行为。
    """
    out = []
    for line in (env_text or "").splitlines():
        s = line.strip()
        if not re.match(r"^(?:sudo\s+)?(?:apt-get|apt)\s+(-y\s+)?install\b", s):
            continue
        toks = s.split()
        try:
            i = toks.index("install")
        except ValueError:
            continue
        for t in toks[i + 1:]:
            if t.startswith("-") or t.startswith("#"):
                continue
            if t not in out:
                out.append(t)
    return out


def rhel_pkgs(deb):
    """apt 包名 → RHEL 包名。没有映射的原样保留（按同名尝试），并记进 note。"""
    out, unknown = [], []
    for p in deb:
        mapped = PKG_MAP.get(p)
        if mapped is None:
            unknown.append(p)
            mapped = [p]
        for x in mapped:
            if x not in out:
                out.append(x)
    return out, unknown


def apply_catalog(cases):
    """构建 catalog 时调用：给每条有装包动作的用例补上 env_fit。"""
    n = 0
    for c in cases:
        env = (c.get("run") or {}).get("env") or ""
        deb = apt_pkgs(env)
        subs = SUBS.get(c.get("id")) or {}
        arch = ARCH_SUBS.get(c.get("id")) or {}
        if not deb and not subs and not arch:
            continue

        fit = {}
        notes = []
        if deb:
            rhel, unknown = rhel_pkgs(deb)
            fit["pkg"] = {"debian": deb, "rhel": rhel}
            for p in deb:
                if p in NOTES:
                    notes.append("%s：%s" % (p, NOTES[p]))
            for p in unknown:
                notes.append("%s：映射表里没有等价包，按同名尝试装（装不上会留 [装包未成功]）" % p)
        if subs:
            fit["subs"] = subs
        if arch:
            fit["arch"] = arch
        if notes:
            fit["note"] = "；".join(notes)
        if c.get("id") in ENV_NOTE:
            fit["env_note"] = ENV_NOTE[c["id"]]
        if fit:
            c["env_fit"] = fit
            n += 1
    return n
