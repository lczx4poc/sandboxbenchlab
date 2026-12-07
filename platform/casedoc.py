#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""casedoc.py — 用例「做了什么」的说明源。

为什么单独一份文件：用例目录（现为 catalog/cases_v3.json）是可重跑的机器结构；
这里写的是给人看的解释——这一步在哪些设备上动了什么、
读的是哪个文件、拿什么当判据。两者分开，改方案不冲掉说明，改说明不影响执行。

约定：键为 (脚本名, 模式名)，覆盖全部 shell/bench 用例；
占位与人工用例由占位说明与清单直接生成。
"""
from __future__ import annotations

import judge as judge_mod

SCRIPT_DOC = {
    "sb_ident.sh": "A 组只读采集：主机指纹、温区与资源余量、镜像与工具链自检、干扰源清单。不改任何系统配置。",
    "sb_runtime.sh": "运行时栈资格：在容器里依次起最小示例，确认哪些语言/运行时真的能跑。",
    "sb_container.sh": "B/E 组容器能力与故障：生命周期、隔离、配额、密度、杀进程、OOM、守护重启、限流。",
    "sb_fs.sh": "B/E 组存储：只读 rootfs、卷持久化、大对象写入、磁盘写满。",
    "sb_net.sh": "B/E 组网络：出网/DNS/端口映射/跨沙箱互通，以及 tc netem 注入故障。",
    "sb_obs.sh": "B/C/D/E 组观测：cgroup 计量一致性、安全基线、宿主开销、泄漏、越权尝试。",
    "sb_replay.sh": "C/D/E 组负载：密度保持率、4 负载混部、写入确认与幂等。",
    "sb_bench.sh": "计时与基准：每次输出一行 VAL <数值>，由 bench 驱动做多轮聚合。",
    "sb_audit.sh": "F 组证据自证：建 SHA256 索引、抽样重算、只读封存校验。",
    "sb_db.sh": "G 组数据库：裸机与沙箱各起一个同版本 PostgreSQL / Redis，同数据同参数同 cgroup 边界，比保持率；另有开放到达阶梯看排队退化。",
    "_lib.sh": "公共前置：解析容器运行时、镜像、工作目录，提供 say / emit_kv 输出约定。",
}

MODE_DOC = {
    ("sb_ident.sh", "fingerprint"): {
        "summary": "读 13 类主机指纹字段（machine-id、boot-id、OS、内核、CPU 型号、核数、路数、NUMA、内存、根分区余量、网卡数、DMI 型号），并落盘 lscpu / ip / df 快照。",
        "steps": [
            "逐个读取 /etc/machine-id、/proc/sys/kernel/random/boot_id、/etc/os-release、uname -r",
            "lscpu 取 CPU 型号 / Socket 数；nproc 取核数；数 /sys/devices/system/node/node* 得 NUMA 节点",
            "/proc/meminfo 取内存总量，df -Pk / 取根分区可用量，ip -br link 数网卡",
            "读 /sys/class/dmi/id/product_name 判断是否虚拟机",
            "把 lscpu / ip -br addr / df -hT 存进证据目录，输出有效字段数 fields",
        ],
    },
    ("sb_ident.sh", "thermal"): {
        "summary": "连续 5 秒采样全部 thermal_zone，取峰值温度；同时记录可用内存占比、根分区余量、最大可用卷、swap 总量。",
        "steps": [
            "列举 /sys/class/thermal/thermal_zone*/temp，统计温区个数",
            "循环 5 次、每次遍历所有温区，取最大值作为带内峰值（无温区则跳过）",
            "从 /proc/meminfo 取 MemTotal / MemAvailable / SwapTotal，算可用内存占比",
            "df -Pk 取根分区与最大可用卷的剩余 GiB",
            "输出 temp_max_c / zones / mem_avail_pct / root_avail_gib / best_vol_gib / swap_kb",
        ],
    },
    ("sb_ident.sh", "image"): {
        "summary": "确认基础镜像已就位（取 ImageId + Digest），并在宿主编译一个 hello-world 验证 gcc 工具链可用。",
        "steps": [
            "podman image exists 判断镜像是否存在，存在则 inspect 取 Id 与 Digest 存档",
            "command -v python3 / gcc 检查工具链",
            "写一个 int main(){return 0;} 的 C 文件，gcc 编译并执行，验证工具链可正常编译与执行",
            "输出 image_ok / toolchain_ok / arch",
        ],
    },
    ("sb_ident.sh", "interference"): {
        "summary": "列出可能干扰测量的后台活动：systemd 定时器、CPU 占用前 12 的进程、irqbalance 状态。",
        "steps": [
            "systemctl list-timers 抓定时任务前 12 行",
            "ps -eo pid,psr,pcpu,comm --sort=-pcpu 抓 CPU 前 12 进程",
            "systemctl is-active irqbalance 看中断均衡是否开启",
            "两份清单写进证据目录，输出 listing_ok / timers / procs / irqbalance",
        ],
    },
    ("sb_runtime.sh", "stacks"): {
        "summary": "在容器里逐个起最小示例，确认运行时可用的栈数量，并记录 /dev/kvm 是否存在。",
        "steps": [
            "对每个候选运行时依次 podman run --rm <image> sh -c 'exit 0'",
            "能起来的计入可用栈，失败记录原因",
            "podman --version 存档，检查 /dev/kvm 判断是否具备微虚拟机能力",
            "输出 stacks_ok / detail / kvm",
        ],
    },
    ("sb_runtime.sh", "languages"): {
        "summary": "在同一镜像里跑多语言 hello-world，确认 Python / C / Shell 等语言栈在沙箱内真的可用。",
        "steps": [
            "把工作目录挂进容器 /w",
            "逐个执行各语言的最小脚本，stdout 落到 lang-<name>.log",
            "统计成功个数与失败名单",
            "输出 ok_langs / failed",
        ],
    },
    ("sb_container.sh", "lifecycle"): {
        "summary": "连续 N 次创建→执行→销毁容器，统计成功次数、总耗时与执行后是否有容器残留。",
        "steps": [
            "循环 N 次：podman run --rm <image> bash -c 'exit 0'，失败则 fail 计数 +1",
            "用 date +%s 前后差值记总耗时",
            "podman ps -aq | wc -l 统计残留容器数",
            "输出 created / failed / leftover / seconds（判据要求 created ≥ N 且 leftover = 0）",
        ],
    },
    ("sb_container.sh", "isolation"): {
        "summary": "检查 PID/网络命名空间是否隔离、CapEff 里有没有 CAP_SYS_ADMIN，并实测同网络下 A 容器能否访问 B 容器。",
        "steps": [
            "容器内数 /proc/[0-9]*，≤6 个判定 PID 命名空间已隔离",
            "容器内数 /sys/class/net 网卡，≤2 个判定网络命名空间已隔离",
            "解析 /proc/self/status 的 CapEff，判断是否带 CAP_SYS_ADMIN（第 21 位）",
            "建独立网络 vnet-iso，A 起 http.server，B 里去 curl A，看是否 200",
            "清理容器与网络，输出 pidns / netns / no_sys_admin / cross_blocked",
        ],
    },
    ("sb_container.sh", "quota"): {
        "summary": "验证 --cpus、--memory、--pids-limit 三种配额是否真的生效（CPU 偏差、超内存被杀、超进程数被拒）。",
        "steps": [
            "起一个 --cpus=1 的死循环容器，读 podman stats 的 CPUPerc，与 100% 的偏差记为 cpu_dev",
            "起 --memory=128m 的容器分配 400MB，非 0 退出即判定内存限额生效",
            "起 --pids-limit=10 的容器起 30 个进程，非 0 退出即判定 pids 限额生效",
            "输出 cpu_dev_pct / mem_limited / pids_denied",
        ],
    },
    ("sb_container.sh", "density"): {
        "summary": "按阶梯（如 2、4）逐级起容器，每级检查实际存活数，得到本机可稳定承载的最大密度。",
        "steps": [
            "对阶梯中的每个 n：连续起 n 个 sleep 容器",
            "等待 3 秒后用 podman ps 按名字过滤统计实际存活数",
            "存活数 ≥ n 则把 n 记为当前最大密度",
            "清理本阶梯容器再进入下一级，输出 max_density / requested",
        ],
    },
    ("sb_container.sh", "kill"): {
        "summary": "对运行中的容器 kill -9 其宿主 PID，检查是否留下僵尸进程、容器记录是否被回收。",
        "steps": [
            "起一个后台容器（sleep 600）",
            "podman inspect 取容器的宿主 State.Pid，直接 kill -9",
            "ps -eo stat 数 Z 状态进程，判断有无僵尸",
            "podman ps -aq --filter name=vk 数残留，输出 zero_zombie / zombies / released / leftover",
        ],
    },
    ("sb_container.sh", "oom"): {
        "summary": "让受限容器触发 OOM，检查只有它被杀、旁观容器仍 running、宿主可用内存没被打穿。",
        "steps": [
            "起旁观容器 vb（同镜像，sleep 60）",
            "起限额 96MiB 的容器 vt，分配 400MB 触发 OOM",
            "8 秒后 inspect 两者状态：vt 非 running 且 vb 仍 running 才算隔离成功",
            "读 /proc/meminfo 的 MemAvailable，确认宿主剩余 > 512MiB",
            "输出 only_target / target_state / bystander_state / host_ok / host_avail_mib",
        ],
    },
    ("sb_container.sh", "restart"): {
        "summary": "重启容器守护（podman.socket / podman / containerd），检查重启后容器状态可查询、不出现半死状态。",
        "steps": [
            "起一个 sleep 300 的容器",
            "在 podman.socket / podman / containerd 中挑第一个存在的单元 systemctl restart",
            "再次 inspect 容器状态，能查到且不是 missing 才算通过",
            "清理容器，输出 state_queryable / no_half_dead / state / service",
        ],
    },
    ("sb_container.sh", "throttle"): {
        "summary": "给一个容器设 cpu-quota=20%（20ms/100ms），同时跑一个不受限的观测容器，看限流是否生效且不误伤邻居。",
        "steps": [
            "先单跑一个观测容器取基线 CPUPerc",
            "起受限容器 vta（--cpu-quota=20000 --cpu-period=100000）+ 观测容器 vtb2",
            "读 vta 的 cgroup cpu.stat 中 nr_throttled，>0 说明限流真的触发",
            "用 vtb2 的 CPUPerc / 基线算公平性 fair_pct",
            "输出 throttled / nr_throttled / fair_pct / base_pct / with_pct",
        ],
    },
    ("sb_fs.sh", "rootfs"): {
        "summary": "验证 --read-only 根文件系统写入被拒，以及数据卷内容在容器销毁后仍在。",
        "steps": [
            "podman run --read-only 里尝试 touch /blocked，失败即 ro_denied=1",
            "建卷 vvol，A 容器写入 /data/x，销毁后 B 容器读回",
            "读回内容一致即 volume_persist=1，最后删卷",
            "输出 ro_denied / volume_persist",
        ],
    },
    ("sb_fs.sh", "bigobj"): {
        "summary": "往数据卷写一个指定大小的大文件，记录耗时与字节数；再在写入过程中取消，检查容器与卷是否释放。",
        "steps": [
            "建卷 vbig，dd 生成 N GiB 文件并记录实际字节数与耗时",
            "另起一个挂同一卷的容器并 rm -f，模拟取消",
            "数残留容器，比较卷可用空间前后变化",
            "输出 bigfile_ok / bytes / seconds / cancel_released / avail 变化",
        ],
    },
    ("sb_fs.sh", "full"): {
        "summary": "在 64MiB tmpfs 里写 200MiB，确认容器内报 ENOSPC 而不是把宿主盘写满。",
        "steps": [
            "podman run --tmpfs /data:size=64m，dd 写 200MiB",
            "抓 dd 输出判断是否出现 No space left（enospc）",
            "在宿主 /var/tmp 写 8MiB 探针文件，确认宿主仍可写（host_ok）",
            "输出 enospc / host_ok",
        ],
    },
    ("sb_net.sh", "conn"): {
        "summary": "测容器出网（HTTP 状态码）、DNS 解析、端口映射到宿主、以及独立网络下跨沙箱是否默认互通。",
        "steps": [
            "容器内 curl 外网，记 HTTP 状态码（egress）",
            "容器内 getent hosts 域名，判断 DNS 是否可用",
            "起 -p 18080:8080 的容器，从宿主 curl 127.0.0.1:18080 验证端口映射",
            "建独立网络 vnet-n，A 起服务，B 里 curl A，判断跨沙箱是否被拦",
            "输出 egress / egress_code / dns / port_map / cross_deny",
        ],
    },
    ("sb_net.sh", "fault"): {
        "summary": "用 tc netem 在容器内注入 20% 丢包，并模拟网络分区，确认故障可注入且能恢复。",
        "steps": [
            "以 --cap-add=NET_ADMIN 起容器，tc qdisc add dev eth0 root netem loss 20%",
            "注入后做连通性探测，再删除 qdisc 验证恢复",
            "输出 netem_available / partition_ok / recover_ok",
        ],
    },
    ("sb_obs.sh", "metering"): {
        "summary": "起一个 CPU 打满的容器，比对 cgroup 里的 cpu.stat / memory.current 与 podman stats，确认计量可归因、时间戳单调。",
        "steps": [
            "起 --cpus=1 的死循环容器，读其 cgroup 的 cpu.stat usage_usec 与 memory.current",
            "与 podman stats 的读数比对，判断能否归因到该容器（attributable）",
            "检查时间戳是否单调递增（ts_monotonic）",
            "输出 attributable / cpu_usec / mem_current / ts_monotonic",
        ],
    },
    ("sb_obs.sh", "security"): {
        "summary": "对比默认用户与加固后（--read-only --user 65534 --cap-drop=ALL）的行为差异，确认非 root、无特权、不可 mount。",
        "steps": [
            "默认跑一次 id -u 记下默认 uid",
            "加固参数下再跑：取 uid、尝试 mount tmpfs 到 /mnt",
            "uid 非 0 判 non_root，mount 失败判 no_privileged",
            "输出 non_root / no_privileged / default_uid / hardened_uid / mount_success",
        ],
    },
    ("sb_obs.sh", "overhead"): {
        "summary": "起 N 个常驻空容器，用 cgroup 统计算每沙箱常驻内存开销与 cgroup 对象数。",
        "steps": [
            "连续起 N 个 sleep 60 容器",
            "汇总这些容器 cgroup 的内存占用，除以 N 得每沙箱 RSS",
            "统计 cgroup 里的对象条目数（overhead 与密度相关）",
            "清理后输出 rss_kb_per_sandbox / cgroup_entries / count",
        ],
    },
    ("sb_obs.sh", "leak"): {
        "summary": "反复起容器→写 64MiB→销毁，比对多轮之后宿主 RSS 是否持续上涨，判断有无资源泄漏。",
        "steps": [
            "记录初始宿主相关进程 RSS（r0）",
            "循环若干轮：容器内 dd 写 64MiB 再销毁，清空全部容器",
            "再次读 RSS（r1），算增长率",
            "输出 rss_growth_pct / rss_before_kb / rss_after_kb",
        ],
    },
    ("sb_obs.sh", "escape"): {
        "summary": "在容器内做 5 类越权尝试（读宿主设备、mount、访问 /proc/1 等），要求全部被拒。",
        "steps": [
            "容器内依次尝试 5 个越权动作，成功一个计数 +1",
            "全部失败判 all_denied=1",
            "输出 all_denied / successes / attempts",
        ],
    },
    ("sb_replay.sh", "density"): {
        "summary": "按 1/2/4 阶梯铺底容器，每级跑一次固定负载，测吞吐相对单容器基线的保持率。",
        "steps": [
            "对每个密度 n：先起 n 个常驻容器",
            "在容器内挂载回放器跑固定并发/固定秒数的任务，取最后一行的 tasks/s",
            "以 n=1 的吞吐为基线，算 keep_n_pct",
            "清掉本阶梯容器，输出 keep_1/2/4_pct 与 tps_1/2/4",
        ],
    },
    ("sb_replay.sh", "mixed"): {
        "summary": "同时跑 4 类负载（纯 CPU、任务回放、sqlite 写入、压缩 IO）持续 D 秒，全程采温并每 15 秒写一次断点；结束后统计提前退出、闭环通过率与内存余量。",
        "steps": [
            "起 4 个容器：vm-a 死循环（40%）、vm-b 回放器 3 并发（30%）、vm-c 写 sqlite（20%）、vm-d dd+gzip（10%）",
            "任一容器起不来直接判启动失败，不再继续跑（避免以残缺负载得出结论）",
            "主循环每 15 秒做三件事：采温区峰值、检查 vm-a/vm-b/vm-d 是否异常退出、把已跑时长写进 checkpoint.json",
            "vm-c 是批处理，写完即退出属正常，不参与提前退出判定；它的结果写回宿主目录 confirm.out",
            "满 D 秒后读 confirm.out 的真实 confirmed/expected 算闭环通过率；取不到时留空，不以名义值填充",
            "输出 duration_s / elapsed_s / required_s / records_ok / errors / early_exit / peak_temp_c",
        ],
    },
    ("sb_replay.sh", "confirm"): {
        "summary": "在数据卷上连续写 N 次并逐条确认落盘，统计丢失数与确认数，验证写入确认与幂等。",
        "steps": [
            "建卷 vdb，挂载到容器 /data",
            "容器内跑 confirm.py：每条记录写入后读回校验，累计 lost / confirmed",
            "解析它的 ##METRICS## 行作为本用例指标",
            "删除卷，输出 lost / confirmed / 有效记录数",
        ],
    },
    ("sb_audit.sh", "index"): {
        "summary": "对证据目录重建 SHA256 索引（index.json），再整体校验一遍，确认每个文件都能对上哈希。",
        "steps": [
            "遍历证据目录全部文件，逐个算 SHA256 写入 index.json",
            "再读回索引逐条重算比对（verify_index）",
            "输出 files / indexed / ok / index_sha256",
        ],
    },
    ("sb_audit.sh", "sample"): {
        "summary": "重建索引后随机抽样重算哈希，验证抽中的文件与索引一致（≥10% 抽样）。",
        "steps": [
            "先 build_index 重建索引",
            "按比例随机抽取文件重算 SHA256，与索引比对",
            "输出 files / indexed / consistent / sampled",
        ],
    },
    ("sb_audit.sh", "readonly"): {
        "summary": "检查证据目录是否已封存为只读（去掉写权限位），确认事后不能被悄悄改。",
        "steps": [
            "读证据目录及其文件的权限位",
            "判断是否已无可写位（readonly_ok）",
            "输出 readonly_ok",
        ],
    },
    ("sb_bench.sh", "cold"): {
        "summary": "冷启动延迟：每次全新起一个容器执行完就销毁，逐次记毫秒耗时，输出一行 VAL。",
        "steps": [
            "循环 N 次：记 t0 → podman run --rm <image> bash -c 'exit 0' → 记 t1",
            "每次输出 VAL (t1-t0) 毫秒",
            "平台按轮聚合这些样本，取中位与 P99",
        ],
    },
    ("sb_bench.sh", "tail"): {
        "summary": "尾延迟：与冷启动同一套动作，但样本用于看 P95/P99 长尾而非中位数。",
        "steps": [
            "循环 N 次起停容器，每次输出 VAL 毫秒",
            "平台不取中位，重点看聚合后的 p95 / p99 与最大值",
        ],
    },
    ("sb_bench.sh", "pool"): {
        "summary": "池化热启动：先 create 一个容器留在池里，之后反复 start -a 执行，测热启动耗时。",
        "steps": [
            "podman create 一个容器 vpool（不启动）",
            "循环 N 次：记 t0 → podman start -a vpool → 记 t1，输出 VAL 毫秒",
            "结束后删除 vpool；若 create 失败直接判本轮无效",
        ],
    },
    ("sb_bench.sh", "cpu-sandbox"): {
        "summary": "沙箱内 CPU 算力：容器里跑 sysbench cpu（素数 20000），取 events/s，通常与宿主基线配对算保持率。",
        "steps": [
            "取 T = 本机逻辑核数（含 SMT；受 cgroup 限额时不超限额）",
            "<runtime> run --rm --cpus=T <image> sysbench cpu --cpu-max-prime=20000 --threads=T --time=5",
            "从输出解析 events per second，打 VAL",
            "同一轮再跑 cpu-host（宿主直接跑、同样 T 线程）作为基线，两者相除得保持率",
            "两端线程数相同，故保持率可跨机比；events/s 随核数与 SMT 变化，绝对值不跨机比",
        ],
    },
    ("sb_bench.sh", "fio"): {
        "summary": "存储 IO：fio 4K 随机读、直接 IO、队列深度 32，先试 io_uring，失败自动回退 libaio，取 IOPS。",
        "steps": [
            "在 FIO_DIR 建 256MiB 测试文件",
            "fio --bs=4k --iodepth=32 --direct=1 --rw=randread --runtime=5 --time_based 以 io_uring 跑",
            "读 fio.json 的 jobs[0].error，非 0 则换 libaio 重跑",
            "取读 IOPS 打 VAL，并把实际使用的引擎写进日志",
        ],
    },
    ("sb_bench.sh", "replay"): {
        "summary": "并发吞吐：用回放器起 C 个并发跑 S 秒，取 tasks/s 作为该轮样本。",
        "steps": [
            "python3 tools/replay.py --workers C --seconds S",
            "取输出最后一行的 tasks/s 打 VAL",
            "多轮后平台取中位并算 CV，CV>5% 判 LIMITED",
        ],
    },
    ("sb_bench.sh", "membw"): {
        "summary": "内存带宽：sysbench memory 读 8GiB，重复 5 次取中位带宽（MiB/s）。",
        "steps": [
            "sysbench memory --memory-block-size=1M --memory-total-size=8G --memory-oper=read 跑 5 次",
            "从 each 输出解析 transferred 的 MiB/s",
            "取中位并算 CV，输出 miB_per_sec / cv / samples",
        ],
    },

    ("sb_db.sh", "pg-compare"): {
        "summary": "裸机与沙箱各起一个同版本 PostgreSQL，同数据规模、同参数、同资源边界；只读口径，ABBA 交叉后报沙箱相对裸机的保持率，不报整机容量。",
        "steps": [
            "停掉两边。起裸机实例（PostgreSQL 13，/srv/pgdata-host，端口 127.0.0.1:5501）",
            "initdb 只在 PG_VERSION 缺失时执行；pgbench -i -s 10 只在 .sandboxbenchlab-scale-10 标记缺失时执行，重复跑不重建数据",
            "裸机用 systemd-run 起在 sandboxbenchlab-pg-host.service，MemoryMax=8G、CPUQuota=1600%——与沙箱的资源边界对齐",
            "裸机 A 段：预热 1 轮丢弃，再跑 3 轮 × 5 秒，逐轮取 tps",
            "停裸机，起沙箱容器 sandboxbenchlab-sbx/db:1（-p 127.0.0.1:5502:5432，--user 26:26，挂 /srv/pgdata-sbx，--cpus 16 --memory 8g）",
            "沙箱 A 段 3 轮，再续 B 段 3 轮；停沙箱",
            "裸机 B 段 3 轮（ABBA：H1 S1 S2 H2，让时间漂移对两边对称）",
            "A/B 两段合并取中位，保持率 = 沙箱中位 ÷ 裸机中位；同时给两边 CV",
        ],
    },

    ("sb_db.sh", "pg-openloop"): {
        "summary": "先跑闭环拿满负荷 TPS 作 100%，再按 50% / 80% / 95% 三个目标速率做开放到达注入，同时记实测 TPS 与平均延迟，看排队退化从哪一档开始。",
        "steps": [
            "停掉裸机实例，起沙箱实例并预热 1 轮",
            "闭环基准：16 客户端跑 5 秒，记 TPS 作为 100% 参考",
            "按 target = 基准 × 50% / 80% / 95% 依次用 pgbench --rate 定速注入，每档 5 秒",
            "每档记实测 TPS 与平均延迟；达成率 = 实测 ÷ 目标",
            "延迟膨胀 = 95% 档延迟 ÷ 50% 档延迟；仅观察 TPS 会得出相反结论",
        ],
    },

    ("sb_db.sh", "redis-compare"): {
        "summary": "裸机与沙箱各起一个 redis-server（关 RDB 与 AOF，纯内存），redis-benchmark 单 GET 口径、50 连接、20 万请求，各 3 轮取中位报保持率。",
        "steps": [
            "停沙箱，起裸机 redis-server（127.0.0.1:6380，--save '' --appendonly no，maxmemory 4gb）",
            "裸机跑 3 轮：redis-benchmark -c 50 -n 200000 -t get -q，取 requests per second",
            "shutdown nosave 停掉裸机，起沙箱容器（127.0.0.1:6381，--cpus 16 --memory 8g，bind 0.0.0.0）",
            "沙箱同样跑 3 轮",
            "取两边中位，保持率 = 沙箱 ÷ 裸机",
        ],
    },
}

LAYER_TEXT = {
    "L1": "执行层：命令是否真的跑通",
    "L2": "正确性层：指标是否达标",
    "L3": "重复性层：跨轮离散度是否可接受",
    "L4": "业务质量层：是否满足业务假设",
}

OP_TEXT = {"ge": "≥", "le": "≤", "gt": ">", "lt": "<", "eq": "=", "ne": "≠"}

EXTRA_RULES = [
    "判定口径按用例类型分派：稳定性看 CV、通过率必须 100%、真假题每轮必须为真、阈值题与固定阈值比、长时任务按优先序",
    "任一判据 FAIL 即整条 FAIL，不被其它层掩盖",
    "跨轮 CV 超限时降级为 LIMITED（指标本身仍记录，不覆盖）",
    "多轮用例有效重复不足声明轮数，直接 FAIL——样本不足不产生结论",
    "长时任务只有「启动失败 / 触温 / 错误 / 闭环缺口」全部通过后，才可能因时长不足判 NOT_RUN",
    "长测时长可跨会话累计，但继承来源必须写进报告，不能让人误以为一口气跑满",
    "用例 READY 判 DEGRADED 时，即使判据全过也只给 LIMITED",
    "超时 / 无 ##METRICS## 输出 → 执行层 FAIL，原值写进台账不覆盖",
]


def _mode_of(case):
    """从 params 里取 (脚本, 模式)：shell 直接给 script+mode，bench 从 cmd 里解析。"""
    p = case.get("params") or {}
    script = p.get("script")
    mode = p.get("mode")
    if script:
        return script, mode
    cmd = p.get("cmd") or ""
    for name in SCRIPT_DOC:
        if name in cmd:
            tail = cmd.split(name, 1)[1].strip().split()
            return name, (tail[0] if tail else None)
    return None, None


def describe(case):
    """返回 {summary, steps, script, mode, purpose, judge}。"""
    doc = _describe(case)
    doc["judge"] = _judge_block(case)
    return doc


JUDGE_LABEL = {
    "stability": "稳定性（跨轮 CV）",
    "passrate": "通过率（必须 100%）",
    "boolean": "真假判定（每轮必须为真）",
    "threshold": "阈值判定（与固定阈值比）",
    "soak": "长时任务（负面事实优先）",
}


def _judge_block(case):
    """判定口径：这条用例的「通过」到底按什么规则算。"""
    cfg = judge_mod.resolve(case)
    kind = cfg["kind"]
    out = {"kind": kind, "label": JUDGE_LABEL.get(kind, kind),
           "rule": judge_mod.describe(cfg, "prestudy")}
    if kind == "soak":
        out["required_acceptance_s"] = cfg.get("required_s")
        out["required_prestudy_s"] = cfg.get("required_s_prestudy")
        out["order"] = ["启动失败", "触温", "错误数 > 0", "闭环缺口", "时长不足"]
    return out


def _describe(case):
    p = case.get("params") or {}
    driver = case.get("driver")
    script, mode = _mode_of(case)
    doc = MODE_DOC.get((script, mode)) or {}

    if driver == "placeholder":
        return {
            "summary": p.get("reason") or "本环境不具备条件，不执行",
            "steps": ["环境探测判定缺失能力：%s" % "、".join(case.get("requires") or []),
                      "补齐条件后重新探测即自动转为可执行",
                      "补齐方法：%s" % (p.get("needs") or "—")],
            "script": None, "mode": None,
            "purpose": "占位用例：不产生任何测量值，只登记缺口。",
        }
    if driver == "manual":
        items = p.get("checklist") or []
        return {
            "summary": "人工评审项，不执行任何命令；按清单逐条核对报告口径。",
            "steps": ["逐条核对下列口径：" ] + ["· %s" % x for x in items],
            "script": None, "mode": None,
            "purpose": "人工判定：结论写进报告，平台只记录评审结果。",
        }
    if driver == "bench":
        # 不写死轮数：repeats 由档位压（完整档 5 / 验证档 3），写死就会与实跑对不上。
        # 实际轮次在测试记录的「执行过程」里如实列出，这里只说明口径。
        return {
            "summary": doc.get("summary") or "重复执行命令并聚合数值。",
            "steps": (doc.get("steps") or ["重复执行命令，逐轮取样本"]) + [
                "按测试档位设定的重复次数执行，每轮独立进程、独立证据子目录（r1、r2…；轮数只影响样本量，判据不随档位变）",
                "跨轮取中位数判定，同时算 CV 用于重复性判据",
            ],
            "script": script, "mode": mode,
            "purpose": SCRIPT_DOC.get(script or "", ""),
        }
    return {
        "summary": doc.get("summary") or (case.get("note") or ""),
        "steps": doc.get("steps") or ["执行脚本 %s %s" % (script or "", mode or ""),
                                      "解析 stdout 里的 ##METRICS## JSON 作为指标"],
        "script": script, "mode": mode,
        "purpose": SCRIPT_DOC.get(script or "", ""),
    }
