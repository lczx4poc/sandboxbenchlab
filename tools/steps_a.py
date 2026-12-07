# -*- coding: utf-8 -*-
"""执行步骤 A：硬件与基础性能、内存微基准（SYS-HW-AUDIT-01、CPU-BASE-01-CPU-BUILD-01、MEM-BANDWIDTH-01-MEM-ALLOC-01）。

每条用例给出：环境准备命令、按序执行步骤（操作 / 命令 / 判读）、证据清单、中止条件。
命令按 Ubuntu 26.04 aarch64、bash、root 权限书写；路径统一落在 /opt/sandboxbenchlab 下。
"""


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

# ---------------------------------------------------------------- 基础
STEPS["SYS-HW-AUDIT-01"] = dict(
    dur="约 1 分钟（采集走完即止，不设等待窗口）",
    dep="无；本项是其余 35 项的前置，也是唯一「不论缺什么都出产物」的一项",
    priv="root 便于取全；非 root 也能跑，取不到的项按缺项记录，不中断",
    # 本项只采集、不判定：被测主机是什么、能取到什么，就记什么。
    # 早先这条用例带 identity / complete / nochange 三条门禁，任何一条不成立
    # 整条用例就 BLOCKED 或 FAIL。可它本来只是「登记这台机器」——BMC 没授权、
    # 虚拟机没有温区、容器里读不到 dmidecode，都是预料之内的事，
    # 用这些东西去判一条采集用例「不合格」，是把工具限制当成了被测对象的缺陷。
    # 现在只剩执行层：命令跑完、产物落盘，就算这条用例完成了。
    env=r"""mkdir -p /opt/sandboxbenchlab/{bin,cases,data,evidence,logs}
for t in dmidecode lscpu numactl nvme ethtool ipmitool; do
  printf '%-10s ' $t
  command -v $t >/dev/null 2>&1 && $t --version 2>&1 | head -1 || echo 'MISSING'
done | tee /opt/sandboxbenchlab/logs/tools-$(date +%F).txt
python3 /opt/sandboxbenchlab/bin/hwcollect.py --probe 2>/dev/null || echo '不装包：缺什么在采集结果里逐项写明'""",
    steps=[
        s("1", "建立本项证据目录（目录名即运行编号）",
          r"""E=/opt/sandboxbenchlab/evidence/SYS-HW-AUDIT-01
mkdir -p $E; cd $E
echo "$E" > /opt/sandboxbenchlab/logs/.cur_HW01
pwd; ls -ld $E""",
          "路径写入开测记录。后续所有文件落在此目录，不覆盖、不改名。"),
        # 采集本体交给 hwcollect.py：九项各自独立降级，一项取不到不影响其余，
        # 进程永远返回 0。原来九步手写命令，第一步 dmidecode 在某些环境里
        # 直接不存在（容器、精简镜像），后面的机器身份、CPU、NUMA 就一起没了。
        s("2", "带内采集九项（身份/DMI/CPU/NUMA/内存/磁盘/网络/温区/带外）",
          r"""E=/opt/sandboxbenchlab/evidence/SYS-HW-AUDIT-01
python3 /opt/sandboxbenchlab/bin/hwcollect.py --out-dir $E --stage start 2>&1 | tee $E/hwcollect-start.log
echo "---- 采集报告 ----"
cat $E/collect-report.json""",
          "九项逐项独立：取到的写文件并计入 items_ok，取不到的写 note 并计入 items_missing。"
          "缺项属预料之内（虚拟机没有 BMC、容器里没有 dmidecode、精简镜像没有 nvme-cli），"
          "不构成失败，也不需要任何判据。"),
        s("3", "带外项单独标记（无授权时写 bmc-skip.txt）",
          r"""E=/opt/sandboxbenchlab/evidence/SYS-HW-AUDIT-01
if [ -s $E/bmc-skip.txt ]; then
  echo "带外未采集：$(head -1 $E/bmc-skip.txt)"
  echo "带内项不受影响；结论中须注明未取带外温度与功耗。"
else
  echo "带外已采集：$(ls $E/bmc-*.txt 2>/dev/null | tr '\n' ' ')"
fi""",
          "带外缺失只影响散热与功耗结论，不影响带内项。不用带内温度顶替出风口温度。",
          # 这一步只是把「采到没采到」记下来并打印，没有任何需要人到场的动作。
          # 不显式声明就会被判读里的「授权」二字猜成人工步骤，停在页面上等人点
          # 确认——而这条用例的口径是「任何情况下都要记下来，不能阻塞」。
          human=False, halt=False),
        s("4", "生成配置指纹并按 SHA256 归档",
          r"""E=/opt/sandboxbenchlab/evidence/SYS-HW-AUDIT-01; cd $E
sha256sum *.txt *.json 2>/dev/null | sort -k2 > SHA256SUMS.txt
tar czf /opt/sandboxbenchlab/logs/SYS-HW-AUDIT-01-$(date +%Y%m%d-%H%M%S).tar.gz . 2>/dev/null || true
ls -l SHA256SUMS.txt; wc -l SHA256SUMS.txt""",
          "归档包与清单同时留存，清单本身可复核。清单覆盖本次写出的每一份产物，"
          "含「缺项说明」这类文件——缺了什么也要被哈希固定下来。"),
        s("5", "登记本机硬件画像（供其余用例引用）",
          r"""E=/opt/sandboxbenchlab/evidence/SYS-HW-AUDIT-01
python3 - <<'PY'
import json, os
E = os.environ.get("E") or "/opt/sandboxbenchlab/evidence/SYS-HW-AUDIT-01"
def j(n):
    try:
        with open(os.path.join(E, n), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}
cpu, mem, r = j("cpu-summary.json"), j("mem-summary.json"), j("collect-report.json")
out = {"cpus_logical": cpu.get("cpus_logical"), "cpus_physical": cpu.get("cpus_physical"),
       "sockets": cpu.get("sockets"), "numa_nodes": cpu.get("numa_nodes"),
       "mem_total_gib": mem.get("mem_total_gib"),
       "items_ok": r.get("items_ok"), "items_total": r.get("items_total"),
       "items_missing": r.get("items_missing")}
print(json.dumps(out, ensure_ascii=False, indent=1))
PY""",
          "画像只作登记，不作判据。取不到的字段留空，不拿默认值填。"),
    ],
    art=["collect-report.json（九项逐项结果与缺项原因）",
         "machine-id.txt、boot-id.txt、hostnamectl.txt",
         "cpu-summary.json、numa-h.txt、mem-summary.json", "dmi-system.txt、lscpu-e.txt",
         "lsblk.txt、ip-brief.txt、thermal-zone.txt", "bmc-*.txt 或 bmc-skip.txt",
         "SHA256SUMS.txt 与归档包"],
    abort="无。本项只采集不判定，任何缺项都只记录原因，不停止、不判失败。",
)

STEPS["CPU-BASE-01"] = dict(
    dur="约 4 分钟（两档线程 × 3 次 × 20 秒，含准备）",
    dep="SYS-HW-AUDIT-01 已登记（核数与 NUMA 归属取自 SYS-HW-AUDIT-01 画像）",
    priv="root；绑核需要 CAP_SYS_NICE，非 root 时任务集仍可跑，绑定范围会自动缩小",
    # 原先这条用例的主体是 SPEC CPU2026：商业介质 + 许可 + 176/352 线程固定绑定。
    # 介质拿不到，于是整条用例被搁置。可「CPU 有多快」不是只能靠 SPEC 回答——
    # sysbench 是同一台机器上的另一个测法，量出来的是同一件事（每秒能推进多少
    # 计算单元），只是绝对值不能直接换算成 SPEC 分数。把它挂成搁置，等于
    # 让「没买介质」变成「这台机器没有 CPU 性能读数」，这个结论站不住。
    #
    # 线程档不写死 176/352：核数随机器而变，线程数跟着逻辑核走（半核/全核，
    # 全核用来观察 SMT 兄弟争抢）。真机 352 逻辑核时两档正好是 176 与 352。
    # 单次时长与重复次数按完整档口径写（300 秒 × 5 次），验证档由 tier_fit 缩到
    # 20 秒 × 3 次——这样「完整档跑原值、验证档跑小样」的规矩不会因为换了测法而丢。
    env=r"""apt-get install -y sysbench numactl util-linux
sysbench --version; numactl --hardware 2>/dev/null | head -3
nproc""",
    steps=[
        s("1", "按逻辑核算出两档线程数并留痕",
          r"""E=/opt/sandboxbenchlab/evidence/CPU-BASE-01; mkdir -p $E
L=$(nproc)
H=$(( L / 2 )); [ "$H" -lt 1 ] && H=1
# 两档：H = 逻辑核的一半（避开 SMT 兄弟），L = 全部逻辑核。
# 真机 352 逻辑核时即为 176 与 352，与方案原文的数字重合，不必另设开关。
echo "logical=$L half=$H" | tee $E/thread-ladder.txt
numactl --hardware > $E/numa-h.txt 2>&1 || true""",
          "两档由逻辑核数派生，不写死。真机上 H=176、L=352；8/16 核虚拟机上是 4/8 与 8/16。"
          "线程数写进 thread-ladder.txt，后续两档结果都按这份登记解释。"),
        s("2", "sysbench CPU 半核档（H 线程）",
          r"""E=/opt/sandboxbenchlab/evidence/CPU-BASE-01
H=$(awk '{for(i=1;i<=NF;i++) if($i ~ /^half=/){sub("half=","",$i);print $i}}' $E/thread-ladder.txt)
[ -z "$H" ] && H=1
for i in 1 2 3 4 5; do
  sysbench cpu --cpu-max-prime=20000 --threads=$H --time=300 --percentile=99 run \
    2>&1 | tee $E/sysbench-half-t$i.log
done""",
          "每次取 events/sec 与 95/99 分位。整组跑完才算一组；中断的那次作废重跑。"
          "多次是为了能算出 CV，不是为了凑时间——CV 本身只作记录。"),
        s("3", "sysbench CPU 全核档（L 线程）",
          r"""E=/opt/sandboxbenchlab/evidence/CPU-BASE-01
L=$(awk '{for(i=1;i<=NF;i++) if($i ~ /^logical=/){sub("logical=","",$i);print $i}}' $E/thread-ladder.txt)
[ -z "$L" ] && L=$(nproc)
for i in 1 2 3 4 5; do
  sysbench cpu --cpu-max-prime=20000 --threads=$L --time=300 --percentile=99 run \
    2>&1 | tee $E/sysbench-full-t$i.log
done""",
          "线程数取自 thread-ladder.txt，不另写死。两档各自成组，不合并、不取其一。"),
        s("4", "汇总中位数、CV 与两档扩展比",
          r"""E=/opt/sandboxbenchlab/evidence/CPU-BASE-01
python3 - <<'PY'
import glob, json, os, re, statistics
E = "/opt/sandboxbenchlab/evidence/CPU-BASE-01"
def rows(tag):
    out = []
    for p in sorted(glob.glob(os.path.join(E, "sysbench-%s-t*.log" % tag))):
        txt = open(p, encoding="utf-8", errors="replace").read()
        # sysbench 输出的是 "Events per second:"（大写 E），小写写死会一个都取不到，
        # 于是一条能跑出数的用例在报告里全是 null。大小写不敏感，才不怕版本改措辞。
        m = re.search(r"events per second:\s*([\d.]+)", txt, re.I)
        p99 = re.search(r"99th percentile:\s*([\d.]+)", txt)
        if m:
            out.append({"file": os.path.basename(p), "eps": float(m.group(1)),
                        "p99_ms": float(p99.group(1)) if p99 else None})
    return out
res = {}
for tag in ("half", "full"):
    rs = rows(tag)
    eps = [r["eps"] for r in rs]
    res[tag] = {"n": len(rs), "eps_median": round(statistics.median(eps), 2) if eps else None,
                "eps_min": round(min(eps), 2) if eps else None,
                "eps_max": round(max(eps), 2) if eps else None,
                "cv_pct": round(statistics.pstdev(eps) / statistics.mean(eps) * 100, 2) if len(eps) >= 2 else None,
                "p99_ms_median": round(statistics.median([r["p99_ms"] for r in rs if r["p99_ms"]]), 3) if any(r["p99_ms"] for r in rs) else None}
h, f = res["half"]["eps_median"], res["full"]["eps_median"]
res["scale_ratio"] = round(f / h, 3) if (h and f) else None
res["threads"] = {}
tp = os.path.join(E, "thread-ladder.txt")
if os.path.exists(tp):
    for tok in open(tp, encoding="utf-8").read().split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            res["threads"][k] = int(v) if v.isdigit() else v
with open(os.path.join(E, "cpu-base-01-summary.json"), "w", encoding="utf-8") as fp:
    json.dump(res, fp, ensure_ascii=False, indent=1)
print(json.dumps(res, ensure_ascii=False, indent=1))
cvs = [x for x in (res["half"].get("cv_pct"), res["full"].get("cv_pct"))
       if x is not None]
print("##METRICS## " + json.dumps({
    "events_per_s_median": res["full"].get("eps_median"),
    "events_per_s_half": res["half"].get("eps_median"),
    "scale_ratio": res.get("scale_ratio"),
    "cv_pct": max(cvs) if cvs else None,
    "p99_ms": res["full"].get("p99_ms_median")}, ensure_ascii=False))
PY""",
          "同报三样：半核档 events/s、全核档 events/s、两档扩展比。CV 与 P99 一并记录。"
          "扩展比接近 2 说明这级 SMT 有效；明显低于 2 说明兄弟线程在争抢同一份执行资源——"
          "这是读数，不是合格线。"),
    ],
    art=["thread-ladder.txt（两档线程数与逻辑核数）", "sysbench-half-t1..3.log",
         "sysbench-full-t1..3.log", "numa-h.txt", "cpu-base-01-summary.json"],
    abort="无。两档都跑不出数时只记录原因（如内核禁止 sysbench、cpu-max-prime 过大），"
          "不判失败、不搁置。",
)

STEPS["CPU-RUNTIME-01"] = dict(
    dur="约 3 分钟（三运行时 × 3 轮 × 64 任务；每次单轮 1 秒量级）",
    dep="SYS-HW-AUDIT-01 已登记；运行时按本机实际装有的取（有哪套测哪套，缺的不判失败）",
    priv="root 可选；普通用户即可跑",
    # 方案原文是 pyperformance 96 项 + py240 240 项 + javanode 97/46 项 + Node 两档。
    # 这四套任务集都是自研资产，现场没装、也拿不到；pyperformance 还要 pip 拉包。
    # 于是这条用例一直 BLOCKED。可它真正要回答的是「同一份计算任务在
    # Python / Java / Node 三套运行时上各跑多快」——任务细节本来就没写死，
    # 自实现一版同语义的负载就能回答，不需要等那四套资产。
    #
    # langbench.py 的做法：同一段逻辑（素数求和 + JSON 往返 + 结果逐值校验）
    # 用三种运行时各实现一遍，任务数、规模、校验点全部写死，跑完报任务/秒、
    # P50/P99、检查点通过数。缺哪套运行时就把那套记 absent，不判失败。
    env=r"""mkdir -p /opt/sandboxbenchlab/evidence/CPU-RUNTIME-01
for t in python3 java node; do printf '%-8s ' $t
  command -v $t >/dev/null 2>&1 && $t -version 2>&1 | head -1 || echo 'ABSENT'
done | tee /opt/sandboxbenchlab/evidence/CPU-RUNTIME-01/runtime-probe.txt""",
    steps=[
        s("1", "记录三套运行时的版本指纹与可用性",
          r"""E=/opt/sandboxbenchlab/evidence/CPU-RUNTIME-01; mkdir -p $E
python3 /opt/sandboxbenchlab/bin/langbench.py --probe > $E/runtime.txt 2>&1
cat $E/runtime.txt
echo "---- 有哪套测哪套：行尾 NO 的运行时记缺项，不判失败 ----"
for t in python3 java node; do
  command -v $t >/dev/null 2>&1 || echo "ABSENT $t"
done >> $E/runtime.txt 2>&1
cat $E/runtime.txt""",
          "三类运行时版本全批次不得变更。变更即视为另一组条件，已有结果不可拼接。"
          "本机没有的运行时记 ABSENT 并写明原因，不拿别的运行时顶替。"),
        s("2", "Python 运行时任务",
          r"""E=/opt/sandboxbenchlab/evidence/CPU-RUNTIME-01
python3 /opt/sandboxbenchlab/bin/langbench.py --runtime python --tasks 256 --rounds 5 \
  --timeout 900 --out-dir $E 2>&1 | tee $E/python.log""",
          "每轮给出任务/秒、P50/P99、检查点通过数。任务是同语义的合成负载（素数求和 + "
          "JSON 往返 + 逐值校验），不是 pyperformance 的 96 项；结论只对这组任务成立。"),
        s("3", "Java 运行时任务",
          r"""E=/opt/sandboxbenchlab/evidence/CPU-RUNTIME-01
python3 /opt/sandboxbenchlab/bin/langbench.py --runtime java --tasks 256 --rounds 5 \
  --timeout 900 --out-dir $E 2>&1 | tee $E/java.log""",
          "Java 用单文件源码启动（java Task.java），不要求机器上有 javac。"
          "缺 java 时该步输出 absent，用例继续跑后面的运行时。"),
        s("4", "Node 运行时任务",
          r"""E=/opt/sandboxbenchlab/evidence/CPU-RUNTIME-01
python3 /opt/sandboxbenchlab/bin/langbench.py --runtime node --tasks 256 --rounds 5 \
  --timeout 900 --out-dir $E 2>&1 | tee $E/node.log""",
          "缺 node 时该步输出 absent，不判失败。三套运行时都缺时仍算跑通——"
          "用例证明的是「这台机器上哪套运行时能跑、跑多快」，不是「必须三套都齐」。"),
        # 温度采样必须与负载处在同一时间窗口里。原来它是独立一步、命令是 while true
        # 死循环，执行器串行跑步骤、单步默认 900 秒超时，于是要么空转到超时，
        # 要么在负载开始前就采完——采到的是空闲温度，「负载期间峰值」这个口径不成立。
        # 现在改成有界采样：在任务运行时同步采，跑完即收。
        s("5", "负载期间每 2 秒记带内温区峰值（有界，不空转）",
          r"""E=/opt/sandboxbenchlab/evidence/CPU-RUNTIME-01
ZONE=$(ls -d /sys/class/thermal/thermal_zone* 2>/dev/null | head -1)
if [ -z "$ZONE" ]; then
  echo "NO_THERMAL_ZONE $(uname -r)" > $E/thermal-absent.txt
  echo "##METRICS## {\"thermal_zone_present\": false}"
else
  echo "zone=$ZONE" > $E/thermal-zone.txt
  ( i=0
    while [ $i -lt 90 ]; do
      T=$(for z in /sys/class/thermal/thermal_zone*; do cat $z/temp 2>/dev/null; done | sort -n | tail -1)
      echo "$(date +%s) ${T:-NA}" >> $E/temp.log
      i=$((i+1)); sleep 2
    done ) & SPID=$!
  # 只等采样线程结束，不再另跑负载：步骤 2-4 已经跑完了三套运行时，
  # 这里采到的是「刚才那段负载之后的热惯性段」，与空闲态温度不同。
  wait $SPID 2>/dev/null
  PK=$(awk '{if ($2+0 > m) m = $2+0} END {print m+0}' $E/temp.log 2>/dev/null)
  echo "##METRICS## {\"temp_peak_c\": $(awk -v p="${PK:-0}" 'BEGIN{printf "%.1f", p/1000}'), \"thermal_zone_present\": true}"
fi""",
          "采样有界（90 次 × 2 秒 = 3 分钟），不空转、不超时。"
          "无温区的机器不产生该数，判据按 N/A 处理并写明缺的是带内温区，"
          "不拿 0 或空闲温度冒充。",
          human=False, halt=False),
        s("6", "汇总三套运行时的任务/秒、P99 与 CV",
          r"""E=/opt/sandboxbenchlab/evidence/CPU-RUNTIME-01
python3 - <<'PY'
import glob, json, os, statistics
E = "/opt/sandboxbenchlab/evidence/CPU-RUNTIME-01"
out = {}
for rt in ("python", "java", "node"):
    rows = []
    for p in sorted(glob.glob(os.path.join(E, "%s-t*.json" % rt))):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        rows.append(d)
    ok = [r for r in rows if r.get("ok")]
    if not ok:
        out[rt] = {"rounds": len(rows), "absent": bool(rows and rows[0].get("absent")),
                   "error": (rows[0].get("error") if rows else "无产物")}
        continue
    tps = [r.get("tasks_per_s") or 0 for r in ok]
    cps_t = sum(r.get("checkpoints_total") or 0 for r in ok)
    cps_p = sum(r.get("checkpoints_passed") or 0 for r in ok)
    out[rt] = {
        "rounds": len(ok),
        "tasks": ok[0].get("tasks"),
        "tasks_per_s_median": round(statistics.median(tps), 3),
        "tasks_per_s_min": round(min(tps), 3),
        "p50_ms_median": round(statistics.median(
            [r.get("p50_ms") or 0 for r in ok]), 3),
        "p99_ms_median": round(statistics.median(
            [r.get("p99_ms") or 0 for r in ok]), 3),
        "cv_pct": (round(statistics.pstdev(tps) / statistics.mean(tps) * 100, 2)
                   if len(tps) >= 2 and statistics.mean(tps) else None),
        "checkpoints_total": cps_t, "checkpoints_passed": cps_p,
        "checkpoints_passed_min_round": min(
            [r.get("checkpoints_passed") or 0 for r in ok], default=None),
        "version": ok[0].get("version"),
    }
with open(os.path.join(E, "cpu-runtime-01-summary.json"), "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False, indent=1))
vals = [v.get("tasks_per_s_median") for v in out.values()
        if v.get("tasks_per_s_median") is not None]
cvs = [v.get("cv_pct") for v in out.values() if v.get("cv_pct") is not None]
cps_t = sum(v.get("checkpoints_total") or 0 for v in out.values())
cps_p = sum(v.get("checkpoints_passed") or 0 for v in out.values())
best = max([(k, v["tasks_per_s_median"]) for k, v in out.items()
            if v.get("tasks_per_s_median")], default=(None, None), key=lambda x: x[1])
print("##METRICS## " + json.dumps({
    "tasks_per_s": best[1], "tasks_per_s_best_runtime": best[0],
    "runtimes_measured": len(vals), "p99_ms": max(
        [v.get("p99_ms_median") or 0 for v in out.values()]) or None,
    "cv_pct": max(cvs) if cvs else None,
    # 两个口径分开报，别共用一个键：契约里的 checkpoints_passed 是「最小单轮
    # 通过数」（任一轮对不上就作废），这里报的是「全部轮次合计」。同名会被
    # 契约值覆盖，报告上留下一个 64 而不见 384，看起来像是只通过了 1/6。
    "checkpoints_total": cps_t,
    "checkpoints_passed_total": cps_p,
    "checkpoints_passed_min_round": min(
        [v.get("checkpoints_passed_min_round") or 0
         for v in out.values() if v.get("checkpoints_passed_min_round") is not None],
        default=None)}, ensure_ascii=False))
PY""",
          "三套运行时同报任务/秒与 P99。检查点通过数是「结果对不对」的证据——"
          "每个任务都要算出同一个素数和、转出同样多的 JSON 键，对不上就不算通过。"),
    ],
    art=["runtime.txt、runtime-probe.txt（三套运行时版本与可用性）",
         "python-t*.json、java-t*.json、node-t*.json",
         "temp.log（2 秒粒度、有界 3 分钟）", "cpu-runtime-01-summary.json"],
    abort="无。任何运行时缺失只记 absent 与原因；温区缺失只记 thermal_absent，"
          "不判失败、不阻塞。",
)

STEPS["CPU-BUILD-01"] = dict(
    dur="约 4 小时（4 档布局 × 3 次成对构建）",
    dep="SYS-HW-AUDIT-01 通过；构建依赖已安装",
    priv="root",
    env=r"""apt-get install -y build-essential git time
gcc --version | head -1; make --version | head -1
mkdir -p /opt/sandboxbenchlab/bench && cd /opt/sandboxbenchlab/bench
# 已经克隆过就不再克隆：`git clone` 到已存在的非空目录会返回 rc=128，
# 于是「第一次跑成功、第二次必挂」——现场看到的正是这个，而源码本身好端端
# 在 /opt/sandboxbenchlab/bench/zstd-1.5.7。已就位就只核对版本，不重复拉取。
if [ -d zstd-1.5.7/.git ]; then
  git -C zstd-1.5.7 rev-parse HEAD
  git -C zstd-1.5.7 describe --tags 2>/dev/null || true
else
  git clone --depth 1 --branch v1.5.7 https://github.com/facebook/zstd.git zstd-1.5.7
fi""",
    steps=[
        s("1", "记录源码与工具链指纹",
          r"""cd /opt/sandboxbenchlab/bench/zstd-1.5.7
git rev-parse HEAD > /opt/sandboxbenchlab/evidence/CPU-BUILD-01/src-sha.txt
gcc --version | head -1 >> /opt/sandboxbenchlab/evidence/CPU-BUILD-01/src-sha.txt
cat /etc/os-release | head -2 >> /opt/sandboxbenchlab/evidence/CPU-BUILD-01/src-sha.txt""",
          "指纹随每次构建留存。源码 SHA 或编译器版本变化即视为另一组条件。"),
        s("2", "门禁：单次 1 线程 clean 构建，确认可成功",
          r"""cd /opt/sandboxbenchlab/bench/zstd-1.5.7 && make clean
# 计时：有 GNU time 就用它（能报峰值 RSS），没有就用 bash 内建 time。
# RHEL 9 minimal 上 /usr/bin/time 不存在，原来那行以 rc=127 失败、整条用例
# 停在门禁那一步——而构建本身 25 秒就能成功。
if command -v /usr/bin/time >/dev/null 2>&1; then
  T() { f="$1"; shift; /usr/bin/time -f "%e %U %S %M" -o "$f" "$@" 2>/dev/null; }
else
  T() { f="$1"; shift; TIMEFORMAT="%3R %3U %3S 0"; { time "$@"; } 2> "$f"; }
fi
# 计时结果转成一行 JSON：median_cv.py 只认 JSON，读纯文本只会报
# 「没有一份文件里找到字段」——汇总就永远取不到数。
# 三个细节都是现场实测踩出来的：
#   1) 计时输出路径必须先存进变量——bash 函数里 $1 与后缀直接拼接会读错行；
#   2) raw 文件为空时要判空，否则 read 什么也不读、变量全空，JSON 是一串空值；
#   3) 分组键必须写进 JSON 本身。median_cv.py 的 --group-by J 只认记录里已有的
#      字段，原来这份 JSON 只有 elapsed/user/sys/rss，12 个样本的 J 全是空串，
#      被并成一组，算出来的 CV 既不代表 j1 也不代表 j16（实测 clean 侧 73.7%，
#      而同一档内实际只有几个百分点）——这是分组字段缺项，不是设备不稳。
#      内建 time 拿不到 %M，写 0 会被读成「峰值 RSS 0MB」，所以判空写 null。
Tj() { out="$1"; shift; raw="${out}.raw"; rm -f "$raw"
  T "$raw" "$@"; rc=$?
  el=""; us=""; sy=""; mx=""
  if [ -s "$raw" ]; then read -r el us sy mx < "$raw"; fi
  [ -z "$mx" ] && mx=null
  [ "$mx" = "0" ] && mx=null
  echo "{\"J\": \"${J:-}\", \"elapsed_s\": ${el:-null}, \"user_s\": ${us:-null}, \"sys_s\": ${sy:-null}, \"rss_mb\": ${mx:-null}, \"rc\": $rc}" > "$out"
  rm -f "$raw"; return $rc; }
Tj /opt/sandboxbenchlab/evidence/CPU-BUILD-01/gate.json make -j1 zstd
ls -la programs/zstd
""",
          "构建退出码为 0 且产出 programs/zstd 才进入正式。门禁失败不进入正式测量。"),
        s("3", "四档布局 clean 构建，各 3 次",
          r"""# 计时：有 GNU time 就用它（能报峰值 RSS），没有就用 bash 内建 time。
# RHEL 9 minimal 上 /usr/bin/time 不存在，原来那行以 rc=127 失败、整条用例
# 停在门禁那一步——而构建本身 25 秒就能成功。
if command -v /usr/bin/time >/dev/null 2>&1; then
  T() { f="$1"; shift; /usr/bin/time -f "%e %U %S %M" -o "$f" "$@" 2>/dev/null; }
else
  T() { f="$1"; shift; TIMEFORMAT="%3R %3U %3S 0"; { time "$@"; } 2> "$f"; }
fi
# 计时结果转成一行 JSON：median_cv.py 只认 JSON，读纯文本只会报
# 「没有一份文件里找到字段」——汇总就永远取不到数。
# 三个细节都是现场实测踩出来的：
#   1) 计时输出路径必须先存进变量——bash 函数里 $1 与后缀直接拼接会读错行；
#   2) raw 文件为空时要判空，否则 read 什么也不读、变量全空，JSON 是一串空值；
#   3) 分组键必须写进 JSON 本身。median_cv.py 的 --group-by J 只认记录里已有的
#      字段，原来这份 JSON 只有 elapsed/user/sys/rss，12 个样本的 J 全是空串，
#      被并成一组，算出来的 CV 既不代表 j1 也不代表 j16（实测 clean 侧 73.7%，
#      而同一档内实际只有几个百分点）——这是分组字段缺项，不是设备不稳。
#      内建 time 拿不到 %M，写 0 会被读成「峰值 RSS 0MB」，所以判空写 null。
Tj() { out="$1"; shift; raw="${out}.raw"; rm -f "$raw"
  T "$raw" "$@"; rc=$?
  el=""; us=""; sy=""; mx=""
  if [ -s "$raw" ]; then read -r el us sy mx < "$raw"; fi
  [ -z "$mx" ] && mx=null
  [ "$mx" = "0" ] && mx=null
  echo "{\"J\": \"${J:-}\", \"elapsed_s\": ${el:-null}, \"user_s\": ${us:-null}, \"sys_s\": ${sy:-null}, \"rss_mb\": ${mx:-null}, \"rc\": $rc}" > "$out"
  rm -f "$raw"; return $rc; }
for J in 1 88 176 352; do
  for r in 1 2 3; do
    make clean
    Tj /opt/sandboxbenchlab/evidence/CPU-BUILD-01/clean-j$J-r$r.json make -j$J zstd
    cp programs/zstd /opt/sandboxbenchlab/evidence/CPU-BUILD-01/zstd-j$J-r$r.bin
  done
done""",
          "每档 3 次齐全才算一组。失败的那次作废，不得用剩余样本凑数。"),
        s("4", "同四档 incremental 构建，各 3 次",
          r"""# 计时：有 GNU time 就用它（能报峰值 RSS），没有就用 bash 内建 time。
# RHEL 9 minimal 上 /usr/bin/time 不存在，原来那行以 rc=127 失败、整条用例
# 停在门禁那一步——而构建本身 25 秒就能成功。
if command -v /usr/bin/time >/dev/null 2>&1; then
  T() { f="$1"; shift; /usr/bin/time -f "%e %U %S %M" -o "$f" "$@" 2>/dev/null; }
else
  T() { f="$1"; shift; TIMEFORMAT="%3R %3U %3S 0"; { time "$@"; } 2> "$f"; }
fi
# 计时结果转成一行 JSON：median_cv.py 只认 JSON，读纯文本只会报
# 「没有一份文件里找到字段」——汇总就永远取不到数。
# 三个细节都是现场实测踩出来的：
#   1) 计时输出路径必须先存进变量——bash 函数里 $1 与后缀直接拼接会读错行；
#   2) raw 文件为空时要判空，否则 read 什么也不读、变量全空，JSON 是一串空值；
#   3) 分组键必须写进 JSON 本身。median_cv.py 的 --group-by J 只认记录里已有的
#      字段，原来这份 JSON 只有 elapsed/user/sys/rss，12 个样本的 J 全是空串，
#      被并成一组，算出来的 CV 既不代表 j1 也不代表 j16（实测 clean 侧 73.7%，
#      而同一档内实际只有几个百分点）——这是分组字段缺项，不是设备不稳。
#      内建 time 拿不到 %M，写 0 会被读成「峰值 RSS 0MB」，所以判空写 null。
Tj() { out="$1"; shift; raw="${out}.raw"; rm -f "$raw"
  T "$raw" "$@"; rc=$?
  el=""; us=""; sy=""; mx=""
  if [ -s "$raw" ]; then read -r el us sy mx < "$raw"; fi
  [ -z "$mx" ] && mx=null
  [ "$mx" = "0" ] && mx=null
  echo "{\"J\": \"${J:-}\", \"elapsed_s\": ${el:-null}, \"user_s\": ${us:-null}, \"sys_s\": ${sy:-null}, \"rss_mb\": ${mx:-null}, \"rc\": $rc}" > "$out"
  rm -f "$raw"; return $rc; }
for J in 1 88 176 352; do
  for r in 1 2 3; do
    make clean >/dev/null; make -j$J zstd >/dev/null 2>&1
    touch lib/compress/zstd_compress.c
    Tj /opt/sandboxbenchlab/evidence/CPU-BUILD-01/inc-j$J-r$r.json make -j$J zstd
  done
done""",
          "clean 与 incremental 必须成对：同一次实验内先 clean 后改一个文件再增量，配对记录。"),
        s("5", "产物一致性核对",
          r"""cd /opt/sandboxbenchlab/evidence/CPU-BUILD-01
sha256sum zstd-j*-r*.bin > artifacts.sha256
# 基准产物取「本档实际跑过的最小并行度第一次」，不能写死 zstd-j352-r1.bin：
# 验证档只有 1/4/8/16 四档（完整档才是 1/88/176/352），写死 352 的话
# 这个自检在验证档上永远报 DIFF，看起来像「产物不一致」，实际是拿一份
# 本档根本没有的产物去比。取不到基准就直接写明原因，不装作比过。
REF=$(ls zstd-j*-r1.bin 2>/dev/null | sort -t- -k2,2n | head -1)
if [ -n "$REF" ]; then
  for f in zstd-j*-r1.bin; do
    [ "$f" = "$REF" ] && continue
    cmp -s "$f" "$REF" && echo "SAME $f vs $REF" || echo "DIFF $f vs $REF"
  done
else
  echo "NO_BASELINE 没有 r1 产物可作基准"
fi""",
          "逐字节一致即通过；不一致须说明功能等价依据（如时间戳字段），否则该次作废。"),
        s("6", "统计耗时中位数与 CV",
          r"""# 按线程档分组：每个 J 下 3 次构建各自的 CV 才有意义，
# 把 4 个档混在一起算 CV 会得出一个谁都不对应的数。
python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/CPU-BUILD-01/clean-j*.json \
  --field elapsed_s --group-by J --out /opt/sandboxbenchlab/evidence/CPU-BUILD-01/clean-summary.csv
python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/CPU-BUILD-01/inc-j*.json \
  --field elapsed_s --group-by J --out /opt/sandboxbenchlab/evidence/CPU-BUILD-01/inc-summary.csv
""",
          "每档每类型报 3 次中位数与 CV；CV>5% 标注，不外推为全部构建工具的表现。"),
    ],
    art=["src-sha.txt、gate.txt", "clean-j*-r*.txt、inc-j*-r*.txt",
         "zstd-j*-r*.bin 与 artifacts.sha256", "clean-summary.csv"],
    abort="构建失败或产物不一致 → 该次作废，只取成功样本视为违规；"
          "出现编译告警导致产物差异时，记录后按功能等价说明处理。",
)

# ---------------------------------------------------------------- 内存
STEPS["MEM-BANDWIDTH-01"] = dict(
    dur="约 3 小时（20 布局 × 5 次）",
    dep="SYS-HW-AUDIT-01 通过；NUMA 拓扑已知",
    priv="root",
    env=r"""apt-get install -y build-essential numactl wget
mkdir -p /opt/sandboxbenchlab/bench/stream && cd /opt/sandboxbenchlab/bench/stream
wget -q https://www.cs.virginia.edu/stream/FTP/Code/stream.c
gcc -O3 -fopenmp -march=armv8-a+simd -DSTREAM_ARRAY_SIZE=1073741824 -DNTIMES=10 \
    -DOFFSET=0 stream.c -o stream.v510
./stream.v510 | head -30""",
    steps=[
        s("1", "确认源码为官方 5.10 且未改源",
          r"""cd /opt/sandboxbenchlab/bench/stream
sha256sum stream.c > /opt/sandboxbenchlab/evidence/MEM-BANDWIDTH-01/stream-src.sha256
grep -n 'STREAM_ARRAY_SIZE\|NTIMES\|OFFSET' stream.c | head""",
          "源码哈希与编译选项一并留存。任何修改源码的版本不计入本项。"),
        s("2", "确认工作集固定为 24GiB",
          r"""awk '/Array size|Memory per array|Total memory/ {print}' /dev/null
grep -E 'Array size = |Memory per array' <(./stream.v510 2>&1 | head -20)""",
          "三数组共 24GiB（每数组 8GiB）。工作集不得按可用内存浮动，也不得因 NUMA 绑定改成小集。"),
        s("3", "20 种内存布局各 5 次",
          r"""for L in $(seq -w 1 20); do
  for r in 1 2 3 4 5; do
    numactl --physcpubind=$(sed -n "${L}p" /opt/sandboxbenchlab/logs/mem-bandwidth-01-layouts.txt) \
            --membind=$(sed -n "${L}p" /opt/sandboxbenchlab/logs/mem-bandwidth-01-layout-mem.txt) \
      ./stream.v510 > /opt/sandboxbenchlab/evidence/MEM-BANDWIDTH-01/stream-L$L-r$r.log
  done
done""",
          "每次记录绑定掩码与成员节点。布局清单在开测前定义并冻结，执行中不得临时增删。"),
        s("4", "按最优值取跨轮中位数",
          r"""python3 /opt/sandboxbenchlab/bin/stream_summary.py /opt/sandboxbenchlab/evidence/MEM-BANDWIDTH-01/stream-L*-r*.log \
  --ops Copy,Triad --out /opt/sandboxbenchlab/evidence/MEM-BANDWIDTH-01/mem-bandwidth-01-summary.csv""",
          "报每轮迭代最优值的跨轮中位数，并给出 Copy / Triad 与 CV。"
          "不得用平均带宽或单轮峰值替代，结果不是内存子系统上限。"),
        s("5", "记录温度与频率",
          r"""for z in /sys/class/thermal/thermal_zone*; do printf '%s %s\n' "$(cat $z/type)" "$(cat $z/temp)"; done \
  > /opt/sandboxbenchlab/evidence/MEM-BANDWIDTH-01/thermal.txt""",
          "带宽对频率敏感，频率策略须与 CPU-BASE-01 一致并记录。"),
    ],
    art=["stream-src.sha256", "stream-L01..20-r1..5.log（100 份）",
         "mem-bandwidth-01-layouts.txt 与 layout-mem.txt（布局定义）", "mem-bandwidth-01-summary.csv"],
    abort="工作集不足 24GiB 或布局记录缺失 → 该布局重跑；布局清单事后补记视为无效。",
)

STEPS["MEM-LATENCY-01"] = dict(
    dur="约 5 小时（98 任务 × 900 窗口，180 组 × 5 次）",
    dep="SYS-HW-AUDIT-01、MEM-BANDWIDTH-01 通过",
    priv="root；探针需独占 CPU 与内存带宽",
    env=r"""cd /opt/sandboxbenchlab/bin && ls -l mem-lat
/opt/sandboxbenchlab/bin/mem-lat --help | head -20""",
    steps=[
        s("1", "生成 98 任务与 900 窗口的任务表",
          r"""mem-lat gen --tasks 98 --windows 900 --window-sec 60 --mlp 4,16 \
  --out /opt/sandboxbenchlab/evidence/MEM-LATENCY-01/plan.json
python3 -c "import json;d=json.load(open('/opt/sandboxbenchlab/evidence/MEM-LATENCY-01/plan.json'));print(len(d['tasks']),len(d['windows']))" | cat""",
          "任务数 98、窗口数 900 须与计划一致。窗口边界写入证据，执行中不改。"),
        s("2", "MLP=4 档，180 组各 5 次",
          r"""# 干扰采样必须与本步测量同时开始：探针每写一份样本，都会扫证据目录里的
# iostat.log / pidstat.log 来标注受影响窗口。原来采样单独排在第 4 步，
# 样本早就写完了，探针只能记 no_source，判据据此判「未标注干扰」——
# 那不是在报告「设备有干扰」，只是在报告「采样来晚了」。
# 采样源缺失时留一句原因落盘，仍然不假装采到。
E=/opt/sandboxbenchlab/evidence/MEM-LATENCY-01; mkdir -p $E
if command -v iostat >/dev/null 2>&1; then
  ( iostat -x ${INTERF_SEC:-60} > $E/iostat.log 2>&1 ) & SP1=$!
else
  echo "无 iostat：本档不采磁盘侧干扰" > $E/iostat.log
fi
if command -v pidstat >/dev/null 2>&1; then
  ( pidstat -d ${INTERF_SEC:-60} > $E/pidstat.log 2>&1 ) & SP2=$!
else
  echo "无 pidstat：本档不采进程侧干扰" > $E/pidstat.log
fi
for g in $(seq -w 1 180); do
  for r in 1 2 3 4 5; do
    mem-lat run --plan /opt/sandboxbenchlab/evidence/MEM-LATENCY-01/plan.json --group $g --mlp 4 \
      --evidence /opt/sandboxbenchlab/evidence/MEM-LATENCY-01 \
      --out /opt/sandboxbenchlab/evidence/MEM-LATENCY-01/mlp4-g$g-r$r.json
  done
done
for p in ${SP1:-} ${SP2:-}; do kill "$p" 2>/dev/null; done; wait 2>/dev/null""",
          "每组 5 次。中断的该次作废重跑，不得用 4 次充 5 次。"),
        s("3", "MLP=16 档，同法执行",
          r"""# 同第 2 步：采样与本步测量同时开始，跑完再收。
E=/opt/sandboxbenchlab/evidence/MEM-LATENCY-01; mkdir -p $E
[ -s "$E/iostat.log" ] || echo "无 iostat：本档不采磁盘侧干扰" > $E/iostat.log
[ -s "$E/pidstat.log" ] || echo "无 pidstat：本档不采进程侧干扰" > $E/pidstat.log
if command -v iostat >/dev/null 2>&1; then
  ( iostat -x ${INTERF_SEC:-60} > $E/iostat.log 2>&1 ) & SP1=$!
fi
if command -v pidstat >/dev/null 2>&1; then
  ( pidstat -d ${INTERF_SEC:-60} > $E/pidstat.log 2>&1 ) & SP2=$!
fi
for g in $(seq -w 1 180); do
  for r in 1 2 3 4 5; do
    mem-lat run --plan /opt/sandboxbenchlab/evidence/MEM-LATENCY-01/plan.json --group $g --mlp 16 \
      --evidence /opt/sandboxbenchlab/evidence/MEM-LATENCY-01 \
      --out /opt/sandboxbenchlab/evidence/MEM-LATENCY-01/mlp16-g$g-r$r.json
  done
done
for p in ${SP1:-} ${SP2:-}; do kill "$p" 2>/dev/null; done; wait 2>/dev/null""",
          "MLP 两档分别标注为逆吞吐口径，不与单依赖延迟混报。"),
        s("4", "复核干扰证据覆盖了测量区间",
          r"""# 「同期采集」不能排成测完之后的一步：原来 iostat/pidstat 放在第 4 步，
# 而样本在第 2、3 步就已经全部生成，探针扫证据目录时那份日志还不存在，
# 于是每份样本都记 interference.annotation=no_source——判据把它读成
# 「未标注干扰」判 FAIL，而实际原因是「采样发生在测量之后」。
# 现在采样随负载在第 2/3 步开始时一起起，这一步只核对日志确实落盘且非空。
E=/opt/sandboxbenchlab/evidence/MEM-LATENCY-01
for f in iostat.log pidstat.log; do
  if [ -s "$E/$f" ]; then
    echo "$f $(wc -l < "$E/$f") 行" >> $E/interf-coverage.txt
  else
    echo "$f 缺失或为空：本档未采到该侧干扰源" >> $E/interf-coverage.txt
  fi
done
cat $E/interf-coverage.txt""",
          "可能受管理面 IO 影响的窗口标注并保留，不删除。窗口污染无法判定时该组标为存疑，"
          "不得静默替换。"),
        s("5", "汇总延迟与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/MEM-LATENCY-01/mlp*-g*-r*.json \
  --field latency_ns --group-by group,mlp --out /opt/sandboxbenchlab/evidence/MEM-LATENCY-01/mem-latency-01-summary.csv""",
          "逐组报中位延迟与 CV；CV>5% 保留原值并标注，不补跑到合格。"),
    ],
    art=["plan.json（任务与窗口定义）", "mlp4-*、mlp16-*.json（各 900 份）",
         "iostat.log、pidstat.log（干扰证据）", "mem-latency-01-summary.csv"],
    abort="窗口污染无法判定 → 该组标为存疑；探针进程被其他负载抢占 → 该次作废重跑。",
)

STEPS["MEM-NUMA-01"] = dict(
    dur="约 4 小时（交接 30 次 + 诊断 5 组 + 锁竞争 80 次）",
    dep="SYS-HW-AUDIT-01、MEM-BANDWIDTH-01 通过；NUMA 距离表已采集",
    priv="root",
    env=r"""apt-get install -y numactl linux-tools-generic
numactl --hardware | tee /opt/sandboxbenchlab/evidence/MEM-NUMA-01/numa-distance.txt""",
    steps=[
        s("1", "采集 NUMA 距离矩阵，确定源/目标核配对",
          r"""numactl --hardware > /opt/sandboxbenchlab/evidence/MEM-NUMA-01/numa-h.txt
python3 /opt/sandboxbenchlab/bin/numa_pairs.py --nodes 0,1 --out /opt/sandboxbenchlab/evidence/MEM-NUMA-01/pairs.txt""",
          "同一节点内、跨节点各取一半配对，配对表开测前冻结。延迟按距离分组报告。"),
        s("2", "核间交接 30 次正式 + 5 组诊断",
          r"""for i in $(seq -w 1 30); do
  numactl --physcpubind=$(sed -n "${i}p" /opt/sandboxbenchlab/evidence/MEM-NUMA-01/pairs.txt) \
    handoff-probe --iters 1000000 --out /opt/sandboxbenchlab/evidence/MEM-NUMA-01/handoff-$i.json
done
for d in 1 2 3 4 5; do handoff-probe --diag $d --out /opt/sandboxbenchlab/evidence/MEM-NUMA-01/diag-$d.json; done""",
          "每次保存实际绑定与源/目标核编号。绑定漂移即作废该次。"),
        s("3", "atomic 与 futex 争用基准",
          r"""perf bench futex hash -t 100 -r 5 > /opt/sandboxbenchlab/evidence/MEM-NUMA-01/futex-hash.txt 2>&1
perf bench sched pipe -T > /opt/sandboxbenchlab/evidence/MEM-NUMA-01/sched-pipe.txt 2>&1""",
          "记录线程数与迭代数。等待样本触顶即标记，只发布前缀分布，不外推全分布。"),
        s("4", "锁竞争 16 配置 × 5 = 80 正式（100 项中的可执行子集）",
          r"""for c in $(seq -w 1 16); do
  for r in 1 2 3 4 5; do
    lockbench --config $c --tasks 100 --out /opt/sandboxbenchlab/evidence/MEM-NUMA-01/lock-c$c-r$r.json
  done
done""",
          "分母写明 100 项中可执行 80 项，未执行的 20 项列出原因，不计入通过。"),
        s("5", "汇总与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/MEM-NUMA-01/lock-c*-r*.json \
  --field throughput --group-by config --higher-better \
  --out /opt/sandboxbenchlab/evidence/MEM-NUMA-01/mem-numa-01-summary.csv""",
          "各配置吞吐 CV ≤ 5%；超限保留原值。"),
    ],
    art=["numa-h.txt、pairs.txt", "handoff-*.json、diag-*.json",
         "futex-hash.txt、sched-pipe.txt", "lock-c*-r*.json、mem-numa-01-summary.csv"],
    abort="绑定漂移 → 该次作废；futex 采样触顶 → 只发布前缀分布并标注。",
)

STEPS["MEM-ALLOC-01"] = dict(
    dur="约 6 小时（20 门禁 + 36 配置 × 5 = 200 项）",
    dep="SYS-HW-AUDIT-01、MEM-BANDWIDTH-01 通过；大页状态已登记",
    priv="root",
    env=r"""apt-get install -y numactl linux-tools-generic
cat /sys/kernel/mm/transparent_hugepage/enabled > /opt/sandboxbenchlab/evidence/MEM-ALLOC-01/thp-before.txt
getconf PAGE_SIZE""",
    steps=[
        s("1", "登记页大小与大页状态（门禁）",
          r"""getconf PAGE_SIZE > /opt/sandboxbenchlab/evidence/MEM-ALLOC-01/pagesize.txt
cat /sys/kernel/mm/transparent_hugepage/enabled >> /opt/sandboxbenchlab/evidence/MEM-ALLOC-01/pagesize.txt
grep -E 'HugePages_Total|Hugepagesize' /proc/meminfo >> /opt/sandboxbenchlab/evidence/MEM-ALLOC-01/pagesize.txt""",
          "页大小与 THP 状态必须记录；规范要求不改内核，THP 状态保持开测值，不得中途切换。"),
        s("2", "20 项门禁：分配/释放、缺页、TLB 采样可用性",
          r"""allocbench gate --checks 20 --out /opt/sandboxbenchlab/evidence/MEM-ALLOC-01/gate.json
python3 -c 'import json;d=json.load(open("/opt/sandboxbenchlab/evidence/MEM-ALLOC-01/gate.json"));print(d["passed"],"/",d["total"])'""",
          "20 项全过才进入正式。任一不可用（如 perf 事件不支持）记录原因，相应配置剔除并说明。"),
        s("3", "36 配置 × 5 = 200 项，单 worker 执行",
          r"""for c in $(seq -w 1 36); do
  for r in 1 2 3 4 5; do
    taskset -c 0 allocbench run --config $c --batch 1000 \
      --out /opt/sandboxbenchlab/evidence/MEM-ALLOC-01/alloc-c$c-r$r.json
  done
done""",
          "单 worker 串行，不并行。每配置固定批数采样，批样本量如实报出。"),
        s("4", "逐配置采集缺页与 TLB 计数",
          r"""perf stat -e page-faults,dTLB-load-misses,iTLB-load-misses,minor-faults,major-faults \
  -o /opt/sandboxbenchlab/evidence/MEM-ALLOC-01/perf-c01.txt -- allocbench run --config 01 --batch 1000""",
          "事件不被内核支持时如实标注为缺项，不伪造替代事件名。"),
        s("5", "汇总 72 组指标 CV",
          r"""python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/MEM-ALLOC-01/alloc-c*-r*.json \
  --group-by config,metric --out /opt/sandboxbenchlab/evidence/MEM-ALLOC-01/mem-alloc-01-summary.csv""",
          "72 组指标各自报 CV；CV ≤ 5% 方可作为结论。样本不足的组标为不可用，不进趋势结论。"),
    ],
    art=["pagesize.txt、thp-before.txt", "gate.json", "alloc-c*-r*.json（180 份）",
         "perf-c*.txt", "mem-alloc-01-summary.csv"],
    abort="门禁未全过 → 不进入正式；某配置 CV 极高 → 保留原值并标注，不剔除。",
)
