# sandboxbenchlab · 沙箱与服务器性能测试平台

一套自包含的测试平台：在浏览器里选用例、跑测、看判定、取证据、出报告。

- **零第三方 Python 依赖**：主程序只用标准库（Python 3.9+），装上就能启动
- **前端单文件**：一个 `index.html`，原生 JS，无 Node、无构建
- **两个档位**：完整档按用例原文的规模跑；验证档只验证「能跑通 + 能出数」
- **结论可追溯**：每个数字都能点回 `evidence/` 下的原始输出

被测对象是「服务器在真实负载下的性能与稳定性」：CPU、内存、存储、网络、
数据库、向量检索、HPC、长时稳定性。

> 不产出 SPEC 跑分、不做 GPU 性能结论、不做生产容量承诺。这三项的前提
> 要么需要商业介质，要么需要专用设备，平台不会用替代读数冒充。

---

## 目录

- [1. 它能做什么](#1-它能做什么)
- [2. 环境要求](#2-环境要求)
- [3. 部署](#3-部署)
- [4. 用起来](#4-用起来)
- [5. 判定怎么读](#5-判定怎么读)
- [6. 档位与三层适配](#6-档位与三层适配)
- [7. 目录结构](#7-目录结构)
- [8. 运维](#8-运维)
- [9. 常见问题](#9-常见问题)
- [10. 扩展：加一条用例](#10-扩展加一条用例)
- [11. 许可证](#11-许可证)

---

## 1. 它能做什么

```
浏览器控制台 ──► Plan（选哪些用例）──► Run（跑一轮）──► 判定 + 证据 + 报告
                     │                    │
                     └─ 缺口预演          └─ 暂停等人工 / 断点续跑 / 保护性停止
```

**36 条用例，11 个分组。分组就是编号的第一段：**

| 组 | 名称 | 条数 | 覆盖 |
|---|---|---|---|
| SYS | 系统与整机画像 | 1 | 硬件、固件与整机画像采集（其余 35 项的前置） |
| CPU | 处理器与运行时 | 3 | CPU 基准线、语言运行时、编译构建 |
| MEM | 内存与互连 | 4 | STREAM 带宽、指针追逐延迟、NUMA 交接、分配器与缺页 |
| STOR | 存储 | 4 | 块设备与文件系统、加密压缩校验纠删、对象存储、上下文服务 |
| NET | 网络 | 2 | TCP/TLS 吞吐与时延、RDMA（无对端即 BLOCKED） |
| SBX | 沙箱与隔离 | 4 | runc/Kata 生命周期、Agent 轨迹回放、代码任务、强化学习环境 |
| DB | 数据库与中间件 | 4 | OLAP、OLTP、键值与缓存、消息队列 |
| VEC | 检索与推理 | 5 | FAISS/pgvector 召回、ORT embedding、llama.cpp、GPU 两项 |
| HPC | 高性能计算 | 2 | HPL（含残差校验）、HPCG |
| APP | 领域应用 | 5 | 图分析、媒体转码、金融、EDA、任务编排 |
| REL | 稳定性与故障恢复 | 2 | 长时混合稳定性、故障恢复与检查点 |

> 编号形态固定为 `组-主题-序号`，三段各管一件事：**组**说明这条用例归哪一类，
> **主题**说明它测什么，**序号**只在同组同主题内区分（几乎都是 `01`，因为一条
> 用例就是一个主题）。所以看到 `VEC-SEARCH-01` 就能读出「检索与推理组，做检索、
> 第 1 条」。分组 ID 与编号第一段是同一个字符串，不存在第二张对照表。

**六种结论，互不相加：**

| 结论 | 含义 | 是失败吗 |
|---|---|---|
| `PASS` | 跑完、产物齐、判据全成立 | 不是 |
| `FAIL` | 跑了、判据不成立 | 是 |
| `LIMITED` | 跑了但没结论（缺产物 / 人工未确认 / 被保护性停止中断） | 不是 |
| `BLOCKED` | 环境不满足前置，命令没跑 | 不是 |
| `N/A` | 该用例的前提在这台机器上不存在 | 不是 |
| `NOT_RUN` | 本轮没勾选或没跑到 | 不是 |

不给总分、不给排名。不同判定的项目不能相加——这是设计选择，不是功能缺失。

---

## 2. 环境要求

| 项 | 要求 | 说明 |
|---|---|---|
| 系统 | RHEL/Rocky/Alma 9+、Ubuntu 22.04+、Debian 12+ | aarch64 / x86_64 都支持 |
| Python | 3.9+ | 主程序只用标准库 |
| 权限 | root | 装包、建镜像、写 systemd 服务都需要 |
| 容器 | podman（推荐）或 docker | 没有也行；沙箱相关用例判 BLOCKED |
| 磁盘 | 验证档 ≥200GiB，完整档 ≥1TiB | 基础镜像约 0.8GiB；大对象用例按档位写 4GiB / 64GiB |
| 内存 | 验证档 ≥16GiB，完整档 ≥128GiB | 实际规模 = 本机能力 ∩ 档位上限 |
| 核数 | 验证档 ≥4 核，完整档 ≥16 核 | 并发档位与单沙箱配额都由此派生 |

---

## 3. 部署

```bash
# 1) 取代码
git clone <repo> sandboxbenchlab && cd sandboxbenchlab

# 2) 装被测量用的外部工具（sysbench/fio/iperf3/jq/numactl…）
sudo ./install-deps.sh            # 常用集
# sudo ./install-deps.sh full     # 再加容器运行时、eBPF、CRIU
# sudo ./install-deps.sh minimal  # 只装最轻的一套

# 3) 装平台
sudo bash install.sh
```

`install.sh` 依次完成：装系统依赖 → 用 `dnf --installroot` 或 `debootstrap` 自建沙箱
基础镜像 `localhost/sandboxbenchlab-sbx/base:1` → 建数据库镜像 `localhost/sandboxbenchlab-sbx/db:1`
→ 注册 systemd 服务 `sandboxbenchlab` → 健康检查 → 打印访问地址。

结尾会打出：

```
[install] 控制台地址： http://<本机IP>:8000
```

### 常用变体

```bash
sudo bash install.sh --dest /opt/sandboxbenchlab   # 装到指定目录（升级也用它，data/ 会保留）
sudo bash install.sh --port 8080            # 换端口
sudo bash install.sh --no-packages          # 离线机器：跳过装包
sudo bash install.sh --skip-db              # 不装 PostgreSQL/Redis，DB 组显示 BLOCKED
sudo bash install.sh --profile verify       # 装轻量实验资产到 /opt/sandboxbenchlab（默认）
sudo bash install.sh --profile full         # 不碰 /opt/sandboxbenchlab，资产由现场自备
sudo bash install.sh --unit sandboxbenchlab-2 --port 8081   # 一台机器跑多套
```

`--profile verify` 会把辅助脚本、配置矩阵、测试卷目录装到 `/opt/sandboxbenchlab`，让验证档
在没做过现场准备的机器上也能跑起来。**已存在的文件一律保留**——现场自备的版本比包里新，
覆盖会让真机跑出虚拟机的口径。

脚本可反复执行：已装的包跳过、已有的镜像跳过、`data/settings.json` 里的用户配置不覆盖。

### 没有 systemd（容器里）

```bash
bash start.sh --port 8000     # 前台运行，Ctrl-C 停止
```

---

## 4. 用起来

浏览器打开 `http://<机器IP>:8000`，五个页签：**用例库 / 运行 / 对比 / 台账 / 设置**。

**① 环境** — 先点「重新探测环境」。采集 CPU/内存/NUMA/cgroup/运行时/温区，
并跑 20 项环境体检。探测结果决定每条用例是 `READY` 还是 `BLOCKED`，缺什么、
怎么补，页面上直接写出来。

体检项**不阻断**：完整档下 FAIL 阻断整轮；验证档与自定义档下 FAIL 降为 WARN 照常开跑。
换台机器就换台机器，不该因为 cgroup 控制器不全就让平台罢工。

**② 设置 → 测试档位** — 先定跑多大，再看用例。详见[第 6 节](#6-档位与三层适配)。

**③ 用例库** — 36 项按分组列出。「档位适配」列写的是**本档把这条用例改成了什么**
（例如「轮次 12→6」「长测 →900 秒」），「按原值」表示本档没动它。

点「详情」展开的是**实际执行口径**：真实命令（占位符已替换为当前环境与档位的值）、
具体步骤、判定规则、判据表、脚本全文、跨 Run 的最新实测值。

右上可「导出 Excel / 导出 Word」：有勾选就导勾选的，没勾选导当前筛选的一屏。

**④ 跑测** — 勾选用例 → 底部「建计划并启动」→ 出「开跑前确认」→「确认并启动」。

开跑前确认给四个数（用例数、命令步数、需人确认处数、保护性停止处数）和一份缺口清单：
本机跑不了的、配置清单没确认的、开测登记值没填的。步数与人工点按用例原文统计，
不是估算；执行顺序与实跑一致（组序 → 组内 order → 编号）。缺口不阻断启动，
但会在结论上体现——清单没确认的项照跑、不给通过；跑不了的项记 BLOCKED。

Run 页面实时显示进度条、20 项环境体检、逐用例判定与实时日志。

**跑到人工点会停下，不跳过、也不默认通过。** 运行时状态为 `paused`，顶部出现待确认卡片：

| 暂停类型 | 什么时候停 | 确认后做什么 |
|---|---|---|
| 步骤级 | 执行到 human 步骤（插盘、插线、看屏幕读数） | 从该步继续，**已跑过的步骤不重跑**，环境准备也不重做 |
| 门禁级 | 命令已跑完，但判据要人看现场（许可、窗口期、对端、设备在位） | **不重跑命令**，只拿这次执行快照重判一次 |

门禁确认可以只填一部分：没勾的项保持「待确认」，整体不出结论——留空不会被当成通过。
两种确认都写进台账，备注一并留痕。暂停期间「停止本轮」仍可用，按下即本轮作废、照常出报告。

断点状态存 `run.resume`（一列 JSON），执行进度落在用例目录的 `.progress.json`。
平台重启后 `paused` 的轮次仍可接着确认，不会像跑到一半的轮次被标成 aborted。

长跑用例每 15 秒写 checkpoint。中断后新建 Run 会继承已跑时长，但报告标注「分段计时」，
不会把三段 8 小时拼成「连续 24 小时」。

**⑤ 报告** — Run 结束点「打开报告」，生成单文件 HTML：门禁汇总、主表（含判定口径与
关键指标）、逐用例判据明细、失败台账、环境指纹。任何数字都能点回原始 stdout。

同一排还有四份记录件，同一轮证据生成，编号与结论口径一致：

| 按钮 | 产物 | 用途 |
|---|---|---|
| 测试记录 | 单文件 HTML，每例一张七行表 | 逐条过程；「测试结果」行贴截图，不是可随手改的文字 |
| Word 版 | `.docx`（A4，每例另起一页） | 签批 / 归档 |
| PDF 版 | `.pdf`（由同一份 docx 转出） | 分发定稿，版式与 Word 版逐页一致 |
| 附件包 | `.zip`，每例一个目录 | 该轮全部原始证据 + 执行脚本副本 |

**⑥ 台账** — 停载、失败、阻断的原始记录。失败项不被后续 Run 覆盖，
也不允许「重跑一次就好了」。

**⑦ 对比** — 两轮或多轮并排看，出对比报告。两个入口：

- **本平台的运行**：运行列表每行点「加入对比」，右下浮窗攒队列（最多 8 份）→「开始对比」
- **别的机器导出的附件包**：把 `.zip` 拖进上传区（可多选）。对方在自己的平台上跑完，
  导出附件包拿过来就能比——不需要两台机器互通，也不需要把原始证据传到第三台机器

对比只读附件包根目录的 `00-run.json` 与各用例的 `metrics.json`，**不上传、不执行任何东西**。
老附件包（没有 `00-run.json`）也能用：回退读每例的 `metrics.json`，
设备与档位从记录封面取。

对比报告给七块：参与对象（系统/核数/内存/运行时/镜像/档位）、结论分布、
指标对比（柱状图）、判定矩阵、差异清单（判定不一致全列，数值相对差异超 5% 也列）、
指标明细（每条用例的全部量化指标）、门禁对照。v3 与 v2 的包不混比——
指标键没有一个是同义的，混着比会互相冒充。

指标不挑「一个代表值」。四张图分别是：带内温度峰值、百分制门槛（到达率与两级召回）、
有效观测时长（HPCG 1800s 与稳定性 86400s 先按门槛归一成倍数再画，否则前者会被压成零）、
沙箱有界诊断耗时。同图必须同单位同语义，量级差太远的先归一，不硬凑一张图。

图上灰色虚线空位表示该来源没跑这条用例，与「测得 0」区分开。

可比性先说在前面：档位不同时**判定仍可横比，数值不能直接横比**；用例集合不一致时
缺跑项留空、不按零参与统计。

---

## 5. 判定怎么读

36 项按三层判：

1. **全局策略**（对全部用例一致生效）
2. **用例门禁**（catalog 里每条的 `judge.checks`，三种方式）
3. **报告契约**（该同报的字段缺了就不许出结论）

判据归到五层：`执行` / `数值` / `质量` / `容量` / `重复性`。结果行只列本用例
**实际涉及**的层，没列出的表示不涉及，不等于通过。

判据怎么得出，决定它能不能算通过：

| 方式 | 是什么 | 没做完时怎么记 |
|---|---|---|
| 自动 | 读产物里的数，与阈值比 | 缺数据 → 待确认，不给结论，不写 0 |
| 核验器 | 由代码核一件事（CRC 全过、残差合格、两份计数一致） | 三态：成立 / 不成立 / 核不了；核不了即待确认 |
| 人工 | 现场看：许可、窗口期、对端、设备在位 | 未确认即无结论，不默认通过 |

四条容易误读的规则：

- **保护性停止记 LIMITED，不记 FAIL。** 触 75°C 停载说明机器在保护自己，
  不能读成性能不达标。
- **未确认的项不给结论，也不给通过。** 留空不是「没问题」，是「还没人看过」。
- **核不了就是核不了。** 缺产物、缺登记值、缺容差声明时核验器返回「核不了」，
  门禁保持待确认，绝不拿「读不到」当「没问题」。
- **N/A 不是失败。** 本机没有 GPU、没有独立网络对端，判 N/A 并披露，
  不进入补测清单——补也补不出来。

同一轮 Run 封存后只读；要重测就新建 Run，两轮在对比页并排看。

---

## 6. 档位与三层适配

### 档位

| 档位 | 给谁用 | 规模（以块设备 IO 为例） | 体检 |
|---|---|---|---|
| 完整档 | 物理机 / 目标机 | 按用例原文：10 项 CRC32C 冒烟、128GiB 预写、24 配置 × 5、单次 300 秒 | 严格，FAIL 阻断 |
| 验证档 | 4 核 / 16GiB 验证机、虚拟机 | 3 项冒烟 × 128MiB、1GiB 预写、6 配置 × 3、单次 20 秒、io_uring→libaio | 通用，FAIL 降 WARN |
| 自定义档 | 逐项改规模 | 在验证档骨架上逐项改 | 通用，FAIL 降 WARN |

**实际规模 = min(档位上限, 本机能力)**，两头都不突破：大机器选验证档就跑小规模；
小机器选完整档就按设备能给的上限跑，并标出「受本机限制取更小值」。

**换档只改规模与覆盖数量，不改性能阈值。** 保持率 90%、p99 上限、CV ≤ 5%
三档一致——否则不同档位的分数没法横向比。随档缩的只有「覆盖几项」，
这一点在用例库「档位适配」列、开跑日志和报告里都写明。

> 验证档的 `PASS` 只代表「跑通」。横向比较必须在两台机器上用**完全相同**的档位参数，
> 否则比的是参数差异，不是机器差异。

规模直接写在每条用例的命令里（`fio --size=128G`、`--duration 86400`），
所以缩放不是改一个参数，而是 catalog 里的 `tier_fit` 声明：哪条命令、哪个字面串、
换成什么，逐条列在 `tools/fit_v3.py`。替换未命中的会记「未命中」——
命令改过而声明没跟着改，不能静默失效。

查看资产缺口：

```bash
python tools/check_lab_assets.py --verify
```

### 三层适配：各改各的，互不越界

| 层 | 改什么 | 数据在 | 换什么会变 |
|---|---|---|---|
| `tier` / `tier_fit` | 跑多大：数据量、轮次、时长、判据数量 | catalog 的 `tier_fit` | 换档位（验证档 ↔ 完整档） |
| `os_fit` | 怎么装：包管理器、包名、发行版专属路径 | catalog 的 `env_fit` | 换发行版（RHEL ↔ Ubuntu） |
| `os_fit.arch` | 指令集口径：`-march`、绑核编号、设备路径 | catalog 的 `env_fit.arch` | 换架构（x86 ↔ aarch64） |

顺序固定：**档位 → 发行版 → 架构**。先有规模，再有装法，最后才是指令集。
反过来，验证档「不装包只查工具」那条会被发行版换算改掉，等于没换档。

判定依据都来自同一次探测：`probe` 报 `os_family`（rhel/debian/suse）、
`pkg_mgr`（dnf/apt-get/zypper）、`arch`。适配层只做声明式字面串替换，
不改阈值、不改判据。页面详情里的「环境准备（本机口径）」显示的就是这台机器
真正要执行的脚本。

### 换到目标物理机要多做什么

1. `sudo bash install.sh --profile full` —— 自动走 apt/dnf 分支；已装好的会跳过。
   `full` 表示不往 `/opt/sandboxbenchlab` 装实验资产，资产按现场准备。
2. 设置页填三项：`fio_dir`（专用测试卷）、`net_peer`（第二台机器 + 高速端口）、
   `ctx_service`（上下文/KV 服务端地址）。
3. 点「重新探测环境」——原本 N/A 的门禁项变成实测，BLOCKED 的用例自动变 READY。
4. 档位切到**完整档**：数据量回到用例原文，判据同时回到全量口径。
5. 若是 aarch64，在 `tools/fit_os.py` 的 `ARCH_SUBS` 里补上架构段的字面串
   （`-march`、绑核编号、设备路径）。结构已经在了：`env_fit.arch["aarch64"]`
   与 `pkg` / `subs` 同级，`os_fit.apply()` 会按 `probe` 报的 `arch` 自动挑。

---

## 7. 目录结构

```
install.sh                一键部署入口
install-deps.sh           外部工具依赖安装（按发行版分支）
start.sh                  前台启动（无 systemd 时用）

platform/server.py        零依赖 HTTP 服务（REST + SSE + 静态 + 证据下载）
platform/engine.py        Plan/Run/CaseRun 状态机、门禁、暂停续跑、封存
platform/planner_v3.py    开跑前的执行轮廓（步数/人工点/缺口，不执行命令）
platform/executor_v3.py   步骤执行器（断点续跑、人工点、保护性停止）
platform/parsers_v3.py    证据解析（哪个文件、什么形态 → 判据要的数字）
platform/verifiers_v3.py  核验器（通过 / 不通过 / 做不了 三态）
platform/judge_v3.py      五层判定 + 六状态
platform/evidence_contract.py  判据与证据的契约
platform/baseline_v3.py   开测登记值（只写一次，改动要留痕）
platform/probe.py         环境指纹与能力矩阵
platform/gate.py          20 项环境体检（strict=阻断 / 通用=只披露）
platform/tier.py          测试档位与用例规模缩放
platform/tier_fit.py      档位适配（命令字面替换 / 判据数量同步）
platform/os_fit.py        发行版与架构适配（包管理器 / 包名 / 架构段）
platform/report_v3.py     单轮报告（分组结论 / 判据明细 / 达成条 / 缺口台账）
platform/metrics_v3.py    指标口径（该报什么、怎么归一、哪几张图）
platform/record.py        测试记录（过程导向）+ 附件包
platform/wordrec.py       同一份记录的 .docx / .pdf 导出
platform/runpack.py       一轮 Run 的结构化摘要（00-run.json，对比用）
platform/artifact_spec.py 从核验器源码抽「要哪些产物字段」，可导出、可核对
platform/compare.py       多份结果横向对比与对比报告
platform/chart.py         内联 SVG 分组柱状图（离线可看，不依赖 CDN）
platform/shot.py          把原始输出渲染成终端截图（结果行的像素证据）
platform/labassets/       验证档实验资产（辅助脚本、基准工具、配置矩阵、小规模数据）
platform/scripts/         可单独执行的用例脚本（每条用例都能手工复现）

catalog/cases_v3.json     用例目录（由 tools/build_catalog_v3.py 生成）
tools/                    用例目录生成脚本与自测（开发用，不经部署路径）
web/index.html            控制台（原生 JS，无构建）
deploy/install.sh         环境准备（被 install.sh 调用，也可单跑）
docs/                     产物字段契约、环境门槛说明
data/                     运行数据（sqlite + settings.json），升级时保留
evidence/                 证据目录，每轮 Run 一个，封存后只读
```

---

## 8. 运维

```bash
systemctl status sandboxbenchlab          # 服务状态
systemctl restart sandboxbenchlab         # 重启
tail -f /var/log/sandboxbenchlab.log      # 日志

# 升级：重跑 install.sh，data/ 与 evidence/ 不动
sudo bash install.sh --dest /opt/sandboxbenchlab

# 卸载（保留数据）
systemctl disable --now sandboxbenchlab
rm -f /etc/systemd/system/sandboxbenchlab.service && systemctl daemon-reload
```

端口改了记得放通防火墙：

```bash
firewall-cmd --add-port=8080/tcp --permanent && firewall-cmd --reload
```

`install.sh` 在 firewalld 运行时会自动帮你放通。

---

## 9. 常见问题

**装完打不开页面。** 先在本机 `curl http://127.0.0.1:8000/api/health`。
通就说明是防火墙或安全组；不通看 `systemctl status sandboxbenchlab` 与 `/var/log/sandboxbenchlab.log`。

**一堆用例是 BLOCKED。** 这是设计行为，不是故障。点用例详情会写「缺什么、补什么」：
缺 `/dev/kvm` → 快照类；缺温区 → 温控类；缺独立高速对端 → 网络吞吐类；
缺服务端 → 上下文/KV 类。补齐后点「重新探测环境」，会自动变 READY。

**镜像没建起来。** 看 `/tmp/sandboxbenchlab-image.log`。脚本按包管理器自动选路径：
dnf/yum 系走 `dnf --installroot`，apt 系走 `debootstrap`（需要 universe 源），
容器运行时 podman / docker 都支持。

debootstrap 是「全部包下载完才解包」，几百个包里任一超时整轮就失败。脚本会自动重试
3 次并复用 `/var/cache/sandboxbenchlab-debootstrap` 缓存，日志写「第 n/3 次失败：...」。
连续 3 次失败才退公共镜像——那时会明确告警「容器内将缺 sysbench/fio/语言栈」，
不静默降级。也可手工指定：设置页填基础镜像名，或
`DB_IMAGE=你的镜像 sudo bash install.sh`。

**DB 组一直 BLOCKED。** 确认三件事：`pgbench --version` 有输出、
`redis-server --version` 有输出、`podman images | grep sandboxbenchlab-sbx/db` 有镜像。
装不上只影响 DB 组 4 项，其余照常跑。

**跑长测机器重启了。** 新建 Run 会继承 checkpoint 里的已跑时长，报告标注「分段计时」，
不会把三段 8 小时拼成「连续 24 小时」。

**工具明明装了却判 MISSING。** 如果平台跑在 systemd 下，检查服务单元里的 `Environment=PATH`。
systemd 不读 `/etc/profile.d`，不显式给 PATH 就只剩 `/usr/bin:/bin`。
`deploy/install.sh` 已经写了这一行。

---

## 10. 扩展：加一条用例

用例都是声明式的，加一条不需要改平台代码。四步：

**① 在 `tools/plan36_data.py` 里登记元数据**（编号、名称、分组、优先级、门槛）。

**② 在 `tools/steps_*.py` 里写步骤**，每步四件事：

```python
s("1", "动作说明",
  r"""shell 命令原文""",
  "这一步的预期：一句话说清什么算正常")
```

- `cmd` 里可用 `/opt/sandboxbenchlab/...` 路径，运行时按环境替换
- 需要人工判断的步加 `human=True`；失败即停的步加 `halt=True`

**③ 需要判据时，在 `tools/catalog_v3_spec.py` 里登记** `checks`：
`mode` 三选一——`auto`（读产物比阈值）/ `script`（核验器）/ `human`（人看现场）。

**④ 重生成目录并自测：**

```bash
python tools/build_catalog_v3.py    # 生成 catalog/cases_v3.json
python tools/test_planner_v3.py     # 步数/人工点/顺序
python tools/test_judge_v3.py       # 六状态与判据
```

`script` 类判据还要在 `platform/verifiers_v3.py` 的 `VERIFIERS` 里注册一个核验器，
返回三态之一（成立 / 不成立 / 核不了）。`tools/test_verifiers_v3.py` 会检查
「catalog 里每条 script 判据都有核验器，且注册表里没有多余条目」。

---

## 11. 许可证

Apache-2.0，见 [LICENSE](LICENSE)。

英文版说明见 [README.en.md](README.en.md)。
