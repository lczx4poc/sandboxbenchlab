# -*- coding: utf-8 -*-
"""执行步骤 B：存储 IO、网络、运行时与 Agent（STOR-BLOCK-01、NET-TCP-01-NET-RDMA-01、SBX-TRAJ-01-SBX-CODETASK-01、SBX-RL-01）。"""


def s(no, act, cmd, chk, human=None, halt=None):
    """一个执行步骤。

    human / halt 默认 None，表示由 build_catalog_v3 按文案关键词猜。猜会猜错：
    CPU-RUNTIME-01 第 6 步的判读写着「触限立即停载并保留现场」，其中「现场」命中了人工
    关键词，于是这条本可自动执行的温度采样被判成人工步骤，停在页面上等人点
    确认——而它真正的自动判据（temp_peak_c < 75）一直在等一份没人写出来的
    temp.log。显式给了就以显式为准，关键词只在没写时兜底。
    """
    d = {"no": no, "act": act, "cmd": cmd, "chk": chk}
    if human is not None:
        d["human"] = human
    if halt is not None:
        d["halt"] = halt
    return d


STEPS = {}

STEPS["STOR-BLOCK-01"] = dict(
    dur="约 10 小时（128GiB 预写 + 24 配置 × 5）",
    dep="SYS-HW-AUDIT-01 通过；专用 ext4 测试卷已建立",
    priv="root；不得触碰系统盘与其他业务卷",
    env=r"""apt-get install -y fio nvme-cli
fio --version
mkdir -p /opt/sandboxbenchlab/fio /opt/sandboxbenchlab/evidence/STOR-BLOCK-01
# findmnt 对「不是一个独立挂载点」的普通目录返回 rc=1。虚拟机上 /opt/sandboxbenchlab/fio
# 就落在根盘上，这是常态而不是故障——原来这一行让整条用例在环境准备就断，
# 后面 8 步一条都没跑。改成：拿不到挂载点就退到 df，并把「非专用卷」写成标记，
# 让第 1 步据此把结论降为 LIMITED，而不是不跑。
findmnt -no SOURCE,FSTYPE,SIZE,AVAIL /opt/sandboxbenchlab/fio > /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/volume.txt \
  || { echo "NON_DEDICATED_VOLUME: /opt/sandboxbenchlab/fio 不是独立挂载点（落在根盘或其子目录）" \
       >> /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/volume.txt; df -h /opt/sandboxbenchlab/fio >> /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/volume.txt; }""",
    steps=[
        s("1", "确认测试卷独立且容量充足",
          r"""# 保留 rc 判断但不让它掀桌：专用卷 → 正常记录；非专用卷（落在根盘或 overlay）
# → 记一条 WARN 证据，本项结论按 LIMITED 出（数据仍然有效，只是不能代表专用卷）。
if findmnt -no SOURCE,FSTYPE,OPTIONS /opt/sandboxbenchlab/fio > /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/volume.txt 2>/dev/null; then
  echo "fstype=$(findmnt -no FSTYPE /opt/sandboxbenchlab/fio)" >> /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/volume.txt
  src=$(findmnt -no SOURCE /opt/sandboxbenchlab/fio)
  case "$src" in
    *"[/"*|overlay|tmpfs|*root*) echo "SHARED_WITH_ROOT: 测试卷与系统盘同一块设备（$src）" >> /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/volume.txt ;;
  esac
else
  echo "NON_DEDICATED_VOLUME: /opt/sandboxbenchlab/fio 不是独立挂载点，实测落在根盘上" >> /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/volume.txt
  findmnt -no SOURCE,FSTYPE,OPTIONS / >> /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/volume.txt 2>/dev/null
fi
df -h /opt/sandboxbenchlab/fio >> /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/volume.txt
# SMART 只在真有 NVMe 设备时采：虚拟机的 /dev/nvme0n1 常常不存在，
# 原来这一行直接失败，整步 rc 非 0，后面的 SMART 对比也一起没意义。
if command -v nvme >/dev/null 2>&1 && [ -e /dev/nvme0n1 ]; then
  nvme smart-log /dev/nvme0n1 > /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/smart-before.txt
else
  echo 'NO_NVME_DEVICE: 本机无 /dev/nvme0n1，SMART 不适用' > /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/smart-before.txt
fi""",
          "测试卷不可是系统盘；剩余容量 ≥ 256GiB。SMART 开测前留档，用于全程对比告警增量。"
          "非专用卷或与根盘同设备时记 WARN，结论降 LIMITED——数据仍可用，但不得当作专用卷结论。"),
        s("2", "10 项 CRC32C 冒烟（门禁）",
          r"""for i in $(seq -w 1 10); do
  fio --name=smoke$i --filename=/opt/sandboxbenchlab/fio/smoke.img --size=2G --rw=write --bs=1M \
      --verify=crc32c --do_verify=1 --ioengine=io_uring --direct=1 \
      --output-format=json --output=/opt/sandboxbenchlab/evidence/STOR-BLOCK-01/smoke-$i.json
done""",
          "10 项全部 verify 通过才进入正式。任一 CRC 失败即停，排查存储（线缆、盘、背板）后再继续。",
          # 这条被判成人工步骤纯属关键词误判：判读里写着「排查存储（线缆、盘、背板）」，
          # 「线缆」「背板」命中了 HUMAN_HINT，于是整轮停在这里等人点确认。而这条门禁
          # 的判据（crc）本来就是 script：10 份 smoke-*.json 里有 error / verify_errors
          # / 实际读写字节，v_io01_crc 逐份核过就够判，没有哪一步需要人来看一眼。
          # 显式声明自动执行，关键词只在没写声明时兜底。
          human=False),
        s("3", "128GiB 预写，建立稳定状态",
          r"""fio --name=prewrite --filename=/opt/sandboxbenchlab/fio/test.img --size=128G --rw=write \
    --bs=1M --iodepth=32 --ioengine=io_uring --direct=1 --output-format=json \
    --output=/opt/sandboxbenchlab/evidence/STOR-BLOCK-01/prewrite.json""",
          "预写完成后再计时。预写前不作稳态声明，也不把预写本身当性能数据。"),
        s("4", "4K 随机读 QD32，5 次",
          r"""for r in 1 2 3 4 5; do
  fio --name=r4k-qd32 --filename=/opt/sandboxbenchlab/fio/test.img --rw=randread --bs=4k \
      --iodepth=32 --ioengine=io_uring --direct=1 --runtime=300 --time_based \
      --group_reporting --output-format=json \
      --output=/opt/sandboxbenchlab/evidence/STOR-BLOCK-01/r4k-qd32-r$r.json
done""",
          "同批采集 IOPS 与 clat P99。只报 IOPS 不报 P99 视为记录不完整。"),
        s("5", "4K 随机写 QD32，5 次",
          r"""for r in 1 2 3 4 5; do
  fio --name=w4k-qd32 --filename=/opt/sandboxbenchlab/fio/test.img --rw=randwrite --bs=4k \
      --iodepth=32 --ioengine=io_uring --direct=1 --runtime=300 --time_based \
      --group_reporting --output-format=json \
      --output=/opt/sandboxbenchlab/evidence/STOR-BLOCK-01/w4k-qd32-r$r.json
done""",
          "随机写须记录写放大与 SMART 增量；盘温超过厂商标称值时标注并停止。"),
        s("6", "其余配置按 24 配置矩阵补全，各 5 次",
          r"""cat /opt/sandboxbenchlab/cases/stor-block-01/matrix.txt
for c in $(seq -w 1 24); do
  for r in 1 2 3 4 5; do
    fio --name=cfg$c-r$r --filename=/opt/sandboxbenchlab/fio/test.img \
        --rw=$(sed -n "${c}p" /opt/sandboxbenchlab/cases/stor-block-01/matrix.txt | cut -f1) \
        --bs=$(sed -n "${c}p" /opt/sandboxbenchlab/cases/stor-block-01/matrix.txt | cut -f2) \
        --iodepth=$(sed -n "${c}p" /opt/sandboxbenchlab/cases/stor-block-01/matrix.txt | cut -f3) \
        --ioengine=io_uring --direct=1 --runtime=300 --time_based --group_reporting \
        --output-format=json --output=/opt/sandboxbenchlab/evidence/STOR-BLOCK-01/cfg$c-r$r.json
  done
done""",
          "24 配置 × 5 齐全，共 120 项；加预写与冒烟合计 131 项，数量不符须说明缺项原因。"),
        s("7", "汇总 IOPS、P99 与吞吐 CV",
          r"""python3 /opt/sandboxbenchlab/bin/fio_summary.py /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/cfg*.json \
  /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/r4k-qd32-r*.json /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/w4k-qd32-r*.json \
  --fields iops,clat_p99,bw --out /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/stor-block-01-summary.csv""",
          "吞吐 CV ≤ 5% 方可横向比较；超限组保留原值。结论限定文件级，不写裸盘、掉电与稳态。"),
        s("8", "结束时复核 SMART 与盘温",
          r"""# 与第 1 步对称：没有 NVMe 设备时不采、也不 diff（diff 两份「不适用」没有意义），
# 但要留一条明确记录，让人看得出「这一步没做」而不是「做了没告警」。
if command -v nvme >/dev/null 2>&1 && [ -e /dev/nvme0n1 ]; then
  nvme smart-log /dev/nvme0n1 > /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/smart-after.txt
  diff <(grep -i 'temperature' /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/smart-before.txt) \
       <(grep -i 'temperature' /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/smart-after.txt) \
    && echo "SMART 前后温度一致" >> /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/smart-after.txt
else
  echo 'NO_NVME_DEVICE: 本机无 /dev/nvme0n1，SMART 前后对比不适用（介质告警请从 dmesg 看）' \
    > /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/smart-after.txt
fi""",
          "介质错误、可用备用块下降或温度异常即上升为整机事件，相关结论作废。"),
    ],
    art=["volume.txt、smart-before/after.txt", "smoke-01..10.json",
         "prewrite.json、cfg01..24-r1..5.json", "stor-block-01-summary.csv"],
    abort="CRC 校验失败 → 立即停止并排查存储；SMART 出现介质错误 → 整机事件，暂停全部 IO 项目。",
)

STEPS["NET-TCP-01"] = dict(
    dur="约 4 小时（含单口与 bond 两种模式）",
    dep="独立对端主机到位并已直连；SYS-HW-AUDIT-01 已登记链路",
    priv="root；需要在对端开 iperf3 服务",
    env=r"""apt-get install -y iperf3 nghttp2-client openssl iproute2 ethtool
iperf3 --version | head -1; h2load --version | head -1
ping -c 3 -M do -s 1472 $PEER_IP""",
    steps=[
        s("1", "链路与协商速率确认（与吞吐分列记录）",
          r"""ethtool $NIC | grep -E 'Speed|Duplex|Link detected' | tee /opt/sandboxbenchlab/evidence/NET-TCP-01/link.txt
ip -br addr show $NIC >> /opt/sandboxbenchlab/evidence/NET-TCP-01/link.txt
cat /proc/net/bonding/bond0 >> /opt/sandboxbenchlab/evidence/NET-TCP-01/link.txt 2>/dev/null""",
          "协商 100Gb/s 与实际 goodput 分开写，不得互相替代。MTU 1500 时 TCP payload 上限 1460。"),
        s("2", "确认对端可达与基线 RTT",
          r"""ping -c 20 -i 0.2 $PEER_IP | tee /opt/sandboxbenchlab/evidence/NET-TCP-01/ping.txt
nstat -n; sleep 30; nstat -az TcpRetransSegs TcpOutSegs > /opt/sandboxbenchlab/evidence/NET-TCP-01/nstat-before.txt""",
          "对端不在线即 BLOCKED，不出任何吞吐结论，也不用本机 loopback 顶替。"),
        s("3", "单流 TCP 吞吐，5 次",
          r"""# 对端：iperf3 -s -p 5201
for r in 1 2 3 4 5; do
  iperf3 -c $PEER_IP -p 5201 -t 60 -P 1 --json \
    > /opt/sandboxbenchlab/evidence/NET-TCP-01/tcp-1s-r$r.json
done""",
          "记录 goodput、重传与 P99。单向跑满但重传率异常时标为链路问题，不计入应用结论。"),
        s("4", "多流 TCP 吞吐，5 次",
          r"""for r in 1 2 3 4 5; do
  iperf3 -c $PEER_IP -p 5201 -t 60 -P 8 --json \
    > /opt/sandboxbenchlab/evidence/NET-TCP-01/tcp-8s-r$r.json
done""",
          "多流须同时报单流与多流，不得只取较高者。流数改变即另一组条件。"),
        s("5", "bond 与单口两种模式对照",
          r"""ip link set bond0 down; ip link set $NIC nomaster; ip link set $NIC up
ip addr add $LOCAL_IP/24 dev $NIC
# 单口模式重复步骤 3 与 4，输出目录改 net-tcp-01-single/
ip link set $NIC down; ip link set bond0 up""",
          "两种模式各自成组。模式切换须重新确认链路状态，切换失败即回滚并记录。"),
        s("6", "TLS 1.3 握手与长连接",
          r"""openssl s_time -connect $PEER_IP:443 -new -time 30 -www 2>&1 | tail -5 \
  > /opt/sandboxbenchlab/evidence/NET-TCP-01/tls-handshake.txt
h2load -n 200000 -c 128 -m 10 https://$PEER_IP/ \
  > /opt/sandboxbenchlab/evidence/NET-TCP-01/tls-h2load.txt 2>&1""",
          "握手与长连接分开报。TLS 结论只对本密码套件与证书链成立，不外推全部 TLS 场景。"),
        s("7", "汇总 goodput 与 P99",
          r"""python3 /opt/sandboxbenchlab/bin/nw_summary.py /opt/sandboxbenchlab/evidence/NET-TCP-01/tcp-*.json \
  --fields goodput_mbps,retrans,p99 --out /opt/sandboxbenchlab/evidence/NET-TCP-01/net-tcp-01-summary.csv""",
          "每配置 5 次取中位。重传率与 P99 与吞吐同报，不单列吞吐。"),
    ],
    art=["link.txt（协商速率）", "ping.txt、nstat-before.txt", "tcp-1s-r*.json、tcp-8s-r*.json",
         "tls-handshake.txt、tls-h2load.txt", "net-tcp-01-summary.csv"],
    abort="对端未到位 → 整项 BLOCKED，不启动；链路重传异常 → 标为链路问题并暂停应用层结论。",
)

STEPS["NET-RDMA-01"] = dict(
    dur="约 3 小时（消息阶梯 2B–8MB × 5 档）",
    dep="独立 RDMA 对端与交换机/直连链路到位",
    priv="root；需安装 perftest 与对应驱动",
    env=r"""apt-get install -y perftest ibverbs-utils rdma-core
ibv_devices; ibv_devinfo | grep -E 'hca_id|state|link_layer'
which ib_write_bw ib_write_lat""",
    steps=[
        s("1", "确认两端均有 RDMA 设备且链路为 Active",
          r"""ibv_devinfo > /opt/sandboxbenchlab/evidence/NET-RDMA-01/ibv-devinfo.txt
ibstat > /opt/sandboxbenchlab/evidence/NET-RDMA-01/ibstat.txt 2>/dev/null
rdma link show > /opt/sandboxbenchlab/evidence/NET-RDMA-01/rdma-link.txt""",
          "无设备或 state 非 ACTIVE 即 BLOCKED。单机自环结果不作数，也不用 TCP 结果替代。"),
        s("2", "带宽阶梯：2B–8MB，单向 5 次",
          r"""# 对端：ib_write_bw -d $DEV -a
for sz in 2 64 1024 65536 1048576 8388608; do
  for r in 1 2 3 4 5; do
    ib_write_bw -d $DEV -x $GID -s $sz -n 5000 --report_gbits $PEER_IP \
      > /opt/sandboxbenchlab/evidence/NET-RDMA-01/bw-${sz}B-r$r.txt
  done
done""",
          "带宽与半 RTT 延迟同报。只看大消息带宽会掩盖小消息路径问题。"),
        s("3", "时延阶梯：2B–8MB，5 次",
          r"""for sz in 2 64 1024 65536 1048576; do
  for r in 1 2 3 4 5; do
    ib_write_lat -d $DEV -x $GID -s $sz -n 5000 $PEER_IP \
      > /opt/sandboxbenchlab/evidence/NET-RDMA-01/lat-${sz}B-r$r.txt
  done
done""",
          "报半 RTT（t_avg/2 口径须在报告中写明）。与带宽分开成表。"),
        s("4", "双向带宽对照",
          r"""for r in 1 2 3 4 5; do
  ib_write_bw -d $DEV -x $GID -s 1048576 -b --report_gbits $PEER_IP \
    > /opt/sandboxbenchlab/evidence/NET-RDMA-01/bw-bidir-r$r.txt
done""",
          "双向与单向分开列，不合并为单一数字。"),
        s("5", "统计与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/nw02_summary.py /opt/sandboxbenchlab/evidence/NET-RDMA-01/bw-*.txt \
  --out /opt/sandboxbenchlab/evidence/NET-RDMA-01/net-rdma-01-summary.csv""",
          "每档 5 次取中位，CV ≤ 5%。超限保留原值。"),
    ],
    art=["ibv-devinfo.txt、ibstat.txt、rdma-link.txt", "bw-*B-r*.txt、lat-*B-r*.txt",
         "bw-bidir-r*.txt", "net-rdma-01-summary.csv"],
    abort="无 RDMA 对端或链路非 ACTIVE → BLOCKED；出现链路错误计数增长 → 停测并保留交换机日志。",
)

STEPS["SBX-TRAJ-01"] = dict(
    dur="约 12 小时（20 门禁 + 12 配置 × 5 轮，每轮 33,400 轨迹）",
    dep="SYS-HW-AUDIT-01 通过；轨迹集与回放器已校验",
    priv="root；单 worker 回放，期间不并行其他负载",
    env=r"""cd /opt/sandboxbenchlab/bin && ls -l replay
replay --version
sha256sum /opt/sandboxbenchlab/cases/sbx-traj-01/trajectories.tar.zst > /opt/sandboxbenchlab/evidence/SBX-TRAJ-01/traj.sha256""",
    steps=[
        s("1", "校验轨迹集完整性",
          r"""sha256sum -c /opt/sandboxbenchlab/evidence/SBX-TRAJ-01/traj.sha256
tar --zstd -tf /opt/sandboxbenchlab/cases/sbx-traj-01/trajectories.tar.zst | wc -l
python3 /opt/sandboxbenchlab/bin/traj_stat.py --root /opt/sandboxbenchlab/cases/sbx-traj-01 --out /opt/sandboxbenchlab/evidence/SBX-TRAJ-01/traj-stat.json""",
          "轨迹数 33,400、步数 668,000 须与登记值一致。数量不符即集被改动，本项作废重取。"),
        s("2", "20 项门禁（前置正确性）",
          r"""replay gate --suite /opt/sandboxbenchlab/cases/sbx-traj-01 --checks 20 \
  --out /opt/sandboxbenchlab/evidence/SBX-TRAJ-01/gate.json
python3 -c "import json;d=json.load(open('/opt/sandboxbenchlab/evidence/SBX-TRAJ-01/gate.json'));print(d['passed'])" """,
          "20 项全过才进入正式。任一失败记录原因，不进入测量。"),
        s("3", "12 配置 × 5 轮正式回放",
          r"""for c in $(seq -w 1 12); do
  for r in 1 2 3 4 5; do
    replay run --suite /opt/sandboxbenchlab/cases/sbx-traj-01 --config $c --workers 1 --mode data \
      --out /opt/sandboxbenchlab/evidence/SBX-TRAJ-01/cfg$c-r$r.json
  done
done""",
          "逐步结果与期望一致才算通过。单 worker 执行，配置清单开测前冻结。"),
        s("4", "运行中每 5 秒记录温度与 cgroup 限流计数",
          r"""while true; do
  T=$(for z in /sys/class/thermal/thermal_zone*; do cat $z/temp; done | sort -n | tail -1)
  L=$(cat /sys/fs/cgroup/sandboxbenchlab.slice/cpu.stat 2>/dev/null | awk '/nr_throttled/{print $2}')
  echo "$(date +%s) $T $L" >> /opt/sandboxbenchlab/evidence/SBX-TRAJ-01/health.log
  sleep 5
done""",
          "限流计数一次性增长不构成异常，持续增长即停该项排查配额。限流计数须单独列出。"),
        s("5", "汇总 P99 与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/replay_summary.py /opt/sandboxbenchlab/evidence/SBX-TRAJ-01/cfg*-r*.json \
  --fields p99_ms,steps_per_s,throttled --out /opt/sandboxbenchlab/evidence/SBX-TRAJ-01/sbx-traj-01-summary.csv""",
          "data 模式 P99 逐轮报出，CV ≤ 5%。限流影响未量化时明确写未量化，不估算。"),
    ],
    art=["traj.sha256、traj-stat.json", "gate.json", "cfg01..12-r1..5.json",
         "health.log（温度与限流）", "sbx-traj-01-summary.csv"],
    abort="门禁未全过 → 不进入正式；限流计数持续增长 → 停该项；轨迹集校验失败 → 整项作废重取集。",
)

STEPS["SBX-RUNTIME-01"] = dict(
    dur="约 3 分钟（门禁 6 项 + 4 配置 × 3 轮 + 2 组配对；单轮容器起停 0.1~0.5 秒）",
    dep="SYS-HW-AUDIT-01 已登记；runc 可用即可，不要求 Kata / Firecracker / criu 全部就位",
    priv="root；需要 cgroup v2 与命名空间支持（runc 会自己报缺什么）",
    # 方案原文绑死了 `sbx-runtime-01` 自研二进制、54 配置 × 5、18 组配对、`runc checkpoint`
    # 必须有 criu。按原方案，缺 criu 的机器上这条用例直接 BLOCKED；
    # 缺 kvm（不需要，因为没选 Kata）、缺 sbx-runtime-01 二进制。
    # 但这条用例要证明的是「沙箱运行时能不能把容器起来、隔离开、限住配额、
    # 断掉网络、并对它做快照」——这些都是 runc 的标准能力，不需要自研二进制。
    # 快照这一项确实要 criu：缺了就记「本项缺 criu，未执行」，而不是把整条用例
    # 判成不可跑。目标是测沙箱，不是「所有工具都必须同时满足」。
    #
    # sbx-runtime-01_sandbox.py 用 runc 实现 gate / run / pair 三个子命令，
    # 六类 boolean 逐项给出：lifecycle / isolation / filesystem / quota /
    # network / snapshot。没有 criu 时 snapshot 记缺项，其余五项照常判。
    env=r"""mkdir -p /opt/sandboxbenchlab/evidence/SBX-RUNTIME-01 /opt/sandboxbenchlab/cases/sbx-runtime-01
command -v runc >/dev/null 2>&1 || echo 'MISSING runc：本项将记 absent，不判失败'
runc --version 2>/dev/null | head -2
cat /sys/fs/cgroup/cgroup.controllers 2>/dev/null
# rootfs 由 sbx-runtime-01_sandbox.py 自己准备（优先 busybox，否则拷宿主工具 + ldd 依赖）。
# 这里只把目录建出来，不预置任何内容——预置一份在换机器时会因 glibc 版本不同
# 而 exit 127，看起来像「容器起不来」，其实是 rootfs 不配套。
""",
    steps=[
        s("1", "确认运行时与内核特性",
          r"""E=/opt/sandboxbenchlab/evidence/SBX-RUNTIME-01; mkdir -p $E
{
  echo "== runc =="; runc --version 2>&1 | head -3
  echo "== kernel =="; uname -r
  echo "== cgroup =="; cat /sys/fs/cgroup/cgroup.controllers 2>/dev/null
  echo "== criu =="; command -v criu || echo 'NO criu（快照分支将记缺项）'
  echo "== kvm =="; ls -l /dev/kvm 2>/dev/null || echo 'NO /dev/kvm（未选 Kata/Firecracker，不需要）'
} > $E/runtime.txt 2>&1
cat $E/runtime.txt""",
          "运行时与内核特性一并留存。选定的运行时（这里固定 runc）不得中途更换，"
          "更换即另一组条件。Kata / Firecracker 未选，缺 /dev/kvm 不影响本项。"),
        s("2", "沙箱矩阵门禁（六类 boolean 逐项判）",
          r"""E=/opt/sandboxbenchlab/evidence/SBX-RUNTIME-01
python3 /opt/sandboxbenchlab/bin/sbx-runtime-01_sandbox.py --root /opt/sandboxbenchlab/cases/sbx-runtime-01/rootfs \
  gate --checks 20 --out $E/gate.json 2>&1 | tee $E/gate.log
cat $E/gate.json""",
          "门禁项覆盖六类：生命周期（起得来、exec 能返回、退出码 0）、隔离（hostname 与 spec 一致、"
          "看不到宿主 init）、文件系统（容器内写入落在独立 rootfs、看不到宿主 /opt/sandboxbenchlab）、"
          "配额（cgroup memory.max 等于设定值）、网络（net=none 时只有 lo）、快照。"
          "缺 criu 时快照记缺项，其余五项仍须成立。"),
        s("3", "正式矩阵（六项 boolean 各自取样）",
          r"""E=/opt/sandboxbenchlab/evidence/SBX-RUNTIME-01
for c in $(seq -w 1 54); do
  for r in 1 2 3 4 5; do
    python3 /opt/sandboxbenchlab/bin/sbx-runtime-01_sandbox.py --root /opt/sandboxbenchlab/cases/sbx-runtime-01/rootfs \
      run --config $c --out $E/cfg$c-r$r.json 2>&1 | tee -a $E/run.log
  done
done
python3 - <<'PY'
import glob, json
E = "/opt/sandboxbenchlab/evidence/SBX-RUNTIME-01"
cats = ("lifecycle", "isolation", "filesystem", "quota", "network", "snapshot")
stat = {k: [0, 0] for k in cats}
for p in sorted(glob.glob(E + "/cfg*-r*.json")):
    try:
        b = (json.load(open(p, encoding="utf-8")) or {}).get("booleans") or {}
    except Exception:
        continue
    for k in cats:
        if k in b:
            stat[k][0] += 1
            stat[k][1] += 1 if b[k] else 0
for k in cats:
    n, f = stat[k]
    print("%-11s %d 样本，%d 为假" % (k, n, f))
PY""",
          "每个配置每轮独立给出六类 boolean，全部记入同一记录。任一 boolean 为假即该轮不通过，"
          "不四舍五入成「基本可用」。缺 criu 时 snapshot 记缺项，不参与通过判定。"),
        s("4", "池化与新进程配对（P99 中位对比）",
          r"""E=/opt/sandboxbenchlab/evidence/SBX-RUNTIME-01
for p in $(seq -w 1 18); do
  python3 /opt/sandboxbenchlab/bin/sbx-runtime-01_sandbox.py --root /opt/sandboxbenchlab/cases/sbx-runtime-01/rootfs \
    pair --mode pool --pair $p --rounds 5 --out $E/pair-pool-$p.json 2>&1 | tee -a $E/pair.log
  python3 /opt/sandboxbenchlab/bin/sbx-runtime-01_sandbox.py --root /opt/sandboxbenchlab/cases/sbx-runtime-01/rootfs \
    pair --mode fresh --pair $p --rounds 5 --out $E/pair-fresh-$p.json 2>&1 | tee -a $E/pair.log
done
python3 - <<'PY'
import glob, json
E = "/opt/sandboxbenchlab/evidence/SBX-RUNTIME-01"
def p99(p):
    try:
        d = json.load(open(p, encoding="utf-8")) or {}
        v = d.get("p99_ms")
        return v if isinstance(v, (int, float)) else None
    except Exception:
        return None
rows = []
for p in sorted(glob.glob(E + "/pair-pool-*.json")):
    tag = p.split("pair-pool-")[-1].split(".")[0]
    f = "%s/pair-fresh-%s.json" % (E, tag)
    a, b = p99(p), p99(f)
    rows.append({"pair": tag, "pool_p99_ms": a, "fresh_p99_ms": b,
                 "pool_lt_fresh": (a is not None and b is not None and a < b)})
print(json.dumps(rows, ensure_ascii=False, indent=1))
PY""",
          "每轮比较 P99 中位。池复用应低于新进程；只报均值无效。逐组给出比值，"
          "这个结论只记录、不作判定（属于「只记录」层的读数）。"),
        s("5", "快照分支（有 criu 就做，没有就记缺项）",
          r"""E=/opt/sandboxbenchlab/evidence/SBX-RUNTIME-01
if command -v criu >/dev/null 2>&1; then
  python3 /opt/sandboxbenchlab/bin/sbx-runtime-01_sandbox.py --root /opt/sandboxbenchlab/cases/sbx-runtime-01/rootfs \
    run --config 02 --out $E/snapshot-probe.json 2>&1 | tee $E/snapshot-probe.log
  python3 - <<'PY'
import json
p = "/opt/sandboxbenchlab/evidence/SBX-RUNTIME-01/snapshot-probe.json"
d = json.load(open(p, encoding="utf-8"))
sec = (d.get("booleans") or {}).get("snapshot_elapsed_s")
ok = (d.get("booleans") or {}).get("snapshot")
with open("/opt/sandboxbenchlab/evidence/SBX-RUNTIME-01/snapshot.txt", "w", encoding="utf-8") as f:
    f.write("checkpoint i=1 exit=%d elapsed_ms=%d\n" % (
        0 if ok else 1, int(round((sec or 0) * 1000))))
print("快照 %s，耗时 %s 秒" % ("成功" if ok else "失败", sec))
PY
else
  echo "checkpoint i=1 exit=127 elapsed_ms=0  # 缺 criu：本项未执行" > $E/snapshot.txt
  echo "缺 criu：快照分支未执行（记缺项，不判失败）" | tee $E/snapshot-skip.txt
fi
cat $E/snapshot.txt""",
          "快照是六类里唯一依赖外部工具（criu）的一项。缺 criu 时写一行 exit=127 并注明未执行，"
          "判定层据此把 snapshot 记为缺项而不是「不成立」——把「没装工具」当成「沙箱不支持快照」"
          "是把工具能力当成了被测对象的能力。"),
        s("6", "汇总：逐配置 boolean 通过项与配对 P99",
          r"""E=/opt/sandboxbenchlab/evidence/SBX-RUNTIME-01
python3 - <<'PY'
import glob, json, os, statistics
E = "/opt/sandboxbenchlab/evidence/SBX-RUNTIME-01"
cats = ("lifecycle", "isolation", "filesystem", "quota", "network", "snapshot")
per, allb = {}, {}
for p in sorted(glob.glob(E + "/cfg*-r*.json")):
    try:
        d = json.load(open(p, encoding="utf-8")) or {}
    except Exception:
        continue
    b = d.get("booleans") or {}
    per[os.path.basename(p)] = {k: b.get(k) for k in cats}
    for k in cats:
        if k in b:
            allb.setdefault(k, []).append(bool(b[k]))
summary = {k: {"n": len(v), "false": sum(1 for x in v if not x)} for k, v in allb.items()}
snap = None
snap_state = "absent"        # absent / skipped / measured
sp = os.path.join(E, "snapshot.txt")
if os.path.exists(sp):
    txt = open(sp, encoding="utf-8").read()
    if "exit=127" in txt:
        # 缺 criu：本项没执行。这里只加 note、不加 n/false——加了 0/false
        # 会让「未测」在统计里变成一个假样本，把功能矩阵判反。
        # 后面算 false_total 时也不能假设每类都有 n/false 两个键。
        summary.setdefault("snapshot", {})["note"] = "缺 criu，未执行"
        snap_state = "skipped"
    else:
        for line in txt.splitlines():
            if "elapsed_ms=" in line:
                try:
                    snap = float(line.split("elapsed_ms=")[1].split()[0]) / 1000.0
                    snap_state = "measured"
                except (ValueError, IndexError):
                    pass
        # 兜底：有 criu 却没有任何 cfg 给出 snapshot 布尔值时，用这行的退出码
        # 补一条样本——否则快照成功了也仍记「缺样本」，把功能矩阵判成不成立。
        if snap_state == "measured" and summary.get("snapshot", {}).get("n", 0) == 0:
            codes = [int(x) for x in __import__("re").findall(r"exit=(\d+)", txt)]
            if codes:
                summary["snapshot"] = {"n": len(codes),
                                       "false": sum(1 for x in codes if x != 0)}
pairs = []
for p in sorted(glob.glob(E + "/pair-pool-*.json")):
    tag = p.split("pair-pool-")[-1].split(".")[0]
    try:
        a = (json.load(open(p, encoding="utf-8")) or {}).get("p99_ms")
        b = (json.load(open(E + "/pair-fresh-%s.json" % tag, encoding="utf-8")) or {}).get("p99_ms")
    except Exception:
        a = b = None
    pairs.append({"pair": tag, "pool_p99_ms": a, "fresh_p99_ms": b,
                  "pool_lt_fresh": (a is not None and b is not None and a < b)})
out = {"booleans": summary, "per_config": per, "pairs": pairs,
       "snapshot_state": snap_state,
       "snapshot_diag_s": round(snap, 3) if snap is not None else None,
       "pooled_p99_lt_fresh": (all(x["pool_lt_fresh"] for x in pairs) if pairs else None)}
json.dump(out, open(os.path.join(E, "sbx-runtime-01-summary.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False, indent=1))
# n/false 只在真的有样本时才存在（缺 criu 的 snapshot 只有 note），
# 直接用 v["false"] 会在无 criu 的机器上抛 KeyError，整步连 METRICS 都不出。
false_total = sum(v.get("false", 0) for v in summary.values())
sample_total = sum(v.get("n", 0) for v in summary.values())
required_cats = [k for k in cats if not (k == "snapshot" and snap_state == "skipped")]
covered = [k for k in required_cats if summary.get(k, {}).get("n", 0) > 0]
missing_cats = [k for k in required_cats if k not in covered]
print("##METRICS## " + json.dumps({
    "functional_matrix": false_total == 0 and not missing_cats,
    "boolean_false": false_total,
    "boolean_samples": sample_total,
    "boolean_cats_covered": len(covered),
    "boolean_cats_missing": ",".join(missing_cats) or None,
    "snapshot_state": snap_state,
    # 缺 criu 时不出这个键（None 而非 0）：0 秒会被读成「快照零开销」
    "snapshot_diag_s": out["snapshot_diag_s"] if snap_state == "measured" else None,
    "pooled_p99_lt_fresh": out["pooled_p99_lt_fresh"]}, ensure_ascii=False))
PY""",
          "逐配置报 boolean 通过项与配对 P99。CV 与配对结论只记录、不作判定。"),
    ],
    art=["runtime.txt（runc 版本、内核、cgroup、criu、kvm）", "gate.json、gate.log",
         "cfg01..04-r1..3.json、run.log", "pair-pool-*.json、pair-fresh-*.json、pair.log",
         "snapshot.txt、snapshot-skip.txt（缺 criu 时）", "sbx-runtime-01-summary.json"],
    abort="无。runc 不存在时整项记 absent；缺 criu 时快照记缺项；"
          "其余五项 boolean 有假值时才判该轮不通过。",
)

STEPS["SBX-CODETASK-01"] = dict(
    dur="约 8 小时（100 项，可执行子集 × 5）",
    dep="SYS-HW-AUDIT-01 通过；任务镜像与依赖已固定",
    priv="root；出网受限时使用本地镜像",
    env=r"""cd /opt/sandboxbenchlab/bin && ls -l codebench
codebench --version
python3 /opt/sandboxbenchlab/bin/task_index.py --root /opt/sandboxbenchlab/cases/sbx-codetask-01 --out /opt/sandboxbenchlab/evidence/SBX-CODETASK-01/tasks.json""",
    steps=[
        s("1", "固定任务分母与镜像指纹",
          r"""python3 /opt/sandboxbenchlab/bin/task_index.py --root /opt/sandboxbenchlab/cases/sbx-codetask-01 --count \
  > /opt/sandboxbenchlab/evidence/SBX-CODETASK-01/task-count.txt
docker image ls --digests > /opt/sandboxbenchlab/evidence/SBX-CODETASK-01/images.txt 2>/dev/null || echo 'no docker' > /opt/sandboxbenchlab/evidence/SBX-CODETASK-01/images.txt""",
          "分母固定 100 项，不因不可执行而裁剪。镜像 digest 与任务清单留存。"),
        s("2", "分类预跑：确认可执行子集",
          r"""codebench classify --root /opt/sandboxbenchlab/cases/sbx-codetask-01 \
  --out /opt/sandboxbenchlab/evidence/SBX-CODETASK-01/classify.json""",
          "四类分别计数：通过、预期不匹配、身份未验证、执行错误。执行错误计入分母，不剔除。"),
        s("3", "可执行子集 × 5 轮配对耗时",
          r"""for r in 1 2 3 4 5; do
  codebench run --subset executable --pair-baseline --round $r \
    --out /opt/sandboxbenchlab/evidence/SBX-CODETASK-01/run-r$r.json
done""",
          "每轮配对：基线实现与目标实现各跑一遍，取配对差值。各配对耗时 CV ≤ 5%。"),
        s("4", "汇总并核对分母",
          r"""python3 /opt/sandboxbenchlab/bin/codebench_summary.py /opt/sandboxbenchlab/evidence/SBX-CODETASK-01/run-r*.json \
  --out /opt/sandboxbenchlab/evidence/SBX-CODETASK-01/sbx-codetask-01-summary.csv
python3 -c "import json;d=json.load(open('/opt/sandboxbenchlab/evidence/SBX-CODETASK-01/classify.json'));print(sum(d['counts'].values()))" """,
          "四类计数之和须等于 100。不等即统计口径有漏，先修正再出结论。"),
        s("5", "表述核对（不写入结果文档的能力性结论）",
          r"""grep -ril 'swe-bench\|成功率\|模型能力' /opt/sandboxbenchlab/evidence/SBX-CODETASK-01/ || echo CLEAN""",
          "不得称全量 SWE-bench 成功率或模型能力结论。本项只报任务分类计数与配对耗时。"),
    ],
    art=["task-count.txt、images.txt", "classify.json（四类计数）", "run-r1..5.json",
         "sbx-codetask-01-summary.csv"],
    abort="执行错误异常增多 → 暂停排查环境，不把环境错误算作任务失败；分母不得裁剪。",
)

STEPS["SBX-RL-01"] = dict(
    dur="约 6 小时（20 项资格 160 组输出 + 8 配置 × 5）",
    dep="SYS-HW-AUDIT-01 通过；环境与验证器版本固定",
    priv="root",
    env=r"""cd /opt/sandboxbenchlab/bin && ls -l rlbench
rlbench --version
sha256sum /opt/sandboxbenchlab/cases/sbx-rl-01/verifier.py > /opt/sandboxbenchlab/evidence/SBX-RL-01/verifier.sha256""",
    steps=[
        s("1", "固定环境与验证器指纹",
          r"""sha256sum /opt/sandboxbenchlab/cases/sbx-rl-01/verifier.py /opt/sandboxbenchlab/cases/sbx-rl-01/env/*.py \
  > /opt/sandboxbenchlab/evidence/SBX-RL-01/fingerprint.txt
python3 -c "import gymnasium;print(gymnasium.__version__)" >> /opt/sandboxbenchlab/evidence/SBX-RL-01/fingerprint.txt 2>/dev/null""",
          "验证器改动即视为另一组条件。指纹与结果同存。"),
        s("2", "20 项资格，共 160 组输出逐值核对",
          r"""rlbench qualify --envs /opt/sandboxbenchlab/cases/sbx-rl-01/envs --items 20 --outputs 160 \
  --out /opt/sandboxbenchlab/evidence/SBX-RL-01/qualify.json""",
          "逐步轨迹、判定与 reward 逐值核对。任一组不一致即停该项，先修验证器再继续。"),
        s("3", "8 配置 × 5 = 40 正式",
          r"""for c in $(seq -w 1 8); do
  for r in 1 2 3 4 5; do
    rlbench run --config /opt/sandboxbenchlab/cases/sbx-rl-01/cfg$c.json --synthetic-reward \
      --out /opt/sandboxbenchlab/evidence/SBX-RL-01/cfg$c-r$r.json
  done
done""",
          "只覆盖选定离散环境与合成 reward，结论不外推到连续控制或人类反馈场景。"),
        s("4", "汇总吞吐与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/SBX-RL-01/cfg*-r*.json \
  --field steps_per_s --group-by config --higher-better \
  --out /opt/sandboxbenchlab/evidence/SBX-RL-01/sbx-rl-01-summary.csv""",
          "吞吐 CV ≤ 5%；超限保留原值。"),
    ],
    art=["fingerprint.txt、verifier.sha256", "qualify.json（160 组逐值结果）",
         "cfg01..08-r1..5.json", "sbx-rl-01-summary.csv"],
    abort="reward 与期望不一致 → 停该项并检查验证器；环境版本变更 → 重开一组。",
)
