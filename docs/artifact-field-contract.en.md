# Artifact Field Contract (generated, do not edit by hand)

This file is extracted by `platform/artifact_spec.py` from the source of
`platform/verifiers_v3.py`. It lists the files and fields that each
verifier-type gate **actually reads**. An external tool that produces this
output can be verified; when a file or field is missing the verifier reports
"cannot check", the gate stays inconclusive, and it is never counted as a pass.

25 verifier gates. Fields are listed because they are read — extra is fine, missing is not.

Check descriptions are quoted verbatim from the source code, which is the single
authoritative copy; translating them here would inevitably drift from it.

## APP-EDA-01

### fir · v_ed01_fir

- Check: 覆盖完整：60 份且都带比对标记，出现 MISMATCH 即不合格
- Files read: `qual-out-g*-*.txt`
- Fields read: —
- Artifacts declared in the contract: qual-out-g*-*.txt

## APP-FIN-01

### value · v_fn01_value

- Check: 覆盖完整：60 组 verified 全为真；缺字段即待核
- Files read: `qual-*.json`
- Fields read: `mismatch`、`verified`
- Artifacts declared in the contract: qual-*.json

## APP-GRAPH-01

### correct · v_gr01_correct

- Check: 逐组一致：优先比参考哈希，其次看证书；只有运行状态不足以判正确
- Files read: `cert-*.json`、`qual-*.txt`、`qual-status.txt`、`verify-*.json`
- Fields read: `verified`
- Artifacts declared in the contract: qual-status.txt、cert-*.json、qual-*.txt

## CPU-BUILD-01

### artifact · v_cp03_artifact

- Check: 逐组一致：产物 SHA256 全同即过；不同则须有功能等价说明，否则不合格
- Files read: `artifacts.sha256`、`equivalence-note.txt`
- Fields read: —
- Artifacts declared in the contract: artifacts.sha256

## DB-KV-01

### count · v_kv01_count

- Check: 逐组一致：HDR 样本数与 JSON Count 相等，不一致的配置拒绝成绩
- Files read: `c*-r*.json`、`count-check.csv`
- Fields read: `ALL STATS`、`Count`、`Totals`、`config`
- Artifacts declared in the contract: count-check.csv 或 c*-r*.json + 对应 hdr 文本

## DB-OLTP-01

### gate · v_db02_gate

- Check: 全部通过：3 次准备 + 20 次冒烟 + 20 条 SQL 样本，失败数均为 0
- Files read: `prep.txt`、`samples.txt`、`smoke.txt`
- Fields read: —
- Artifacts declared in the contract: prep.txt、smoke.txt、samples.txt

## HPC-LINPACK-01

### res · v_hp01_res

- Check: 覆盖完整：每组 20 份且全部 PASSED；有 FAILED 即不合格，不足 20 份待核
- Files read: `hpl-*.out`
- Fields read: —
- Artifacts declared in the contract: hpl-*.out

### src · v_hp01_src

- Check: 登记比对：源码哈希一致；登记了 Make 必选项还要逐项出现
- Files read: `hpl-src.sha256`
- Fields read: —
- Artifacts declared in the contract: hpl-src.sha256

## MEM-ALLOC-01

### n · v_mm04_n

- Check: 全部报出：每份产物顶层 batch 与 records[].batch 一致且 >0；同一配置各次 batch 必须相同（批样本量中途改过就等于换了条件）；样本数不足（同一配置 <2 次）的配置标为不可用、不计入结论
- Files read: `alloc-c*-r*.json`
- Fields read: `batch`、`config`、`records`
- Artifacts declared in the contract: alloc-c*-r*.json

### page · v_mm04_page

- Check: 覆盖完整：页大小、THP 状态、HugePages 三项都要有；登记了 THP 还要不比变
- Files read: `pagesize.txt`
- Fields read: —
- Artifacts declared in the contract: pagesize.txt

## MEM-BANDWIDTH-01

### source · v_mm01_source

- Check: 登记比对：源码 SHA256 与 baseline 一致，登记了编译选项还要比选项
- Files read: `stream-cflags.txt`、`stream-src.sha256`
- Fields read: —
- Artifacts declared in the contract: stream-src.sha256、stream-cflags.txt

### ws · v_mm01_ws

- Check: 全部一致：各份日志的 Total memory required 只能有一个值，且等于档位声明的值（完整档 24GiB、验证档 2GiB；判据的 v 随档位改，不许写死）
- Files read: `stream*.log`、`stream-L*-r*.log`
- Fields read: `v`
- Artifacts declared in the contract: stream-L*-r*.log

## MEM-LATENCY-01

### interf · v_mm02_interf

- Check: 全部标注：每份样本带 interference.annotation；no_source 判不合格（无采样源不等于无干扰），annotated 的窗口保留不删除
- Files read: `mlp*-g*-r*.json`
- Fields read: `affected_windows`、`annotation`、`interference`
- Artifacts declared in the contract: mlp*-g*-r*.json、iostat.log、pidstat.log

### window · v_mm02_window

- Check: 覆盖完整：plan 给出 plan_sha256 + 逐窗口 start_off_s（步长一致）；全部样本引用同一个 plan_sha256，缺失即待核
- Files read: `mlp*-g*-r*.json`、`plan.json`
- Fields read: `plan_sha256`、`start_off_s`、`tasks`、`windows`
- Artifacts declared in the contract: plan.json、mlp*-g*-r*.json

## REL-FAULT-01

### loss · v_re02_loss

- Check: 全部通过：40 组，lost 与 corrupted 全为 0
- Files read: `cfg*-r*.json`
- Fields read: `corrupted`、`lost`
- Artifacts declared in the contract: cfg*-r*.json

## REL-SOAK-01

### health · v_re01_health

- Check: 全部通过：ECC 首末差为 0、无内核崩溃关键字、无 SSD 关键告警
- Files read: `dmesg-tail.log`、`health.log`、`smart-after.txt`
- Fields read: —
- Artifacts declared in the contract: health.log、dmesg-tail.log、smart-after.txt

### verify · v_re01_verify

- Check: 全部通过：数据校验一致且索引核验数 > 0、失败数为 0
- Files read: `verify.json`
- Fields read: `indexes_checked`、`indexes_failed`、`indexes_total`、`mismatched`、`mismatches`、`ok`
- Artifacts declared in the contract: verify.json

## SBX-CODETASK-01

### cls · v_ag03_cls

- Check: 覆盖完整：四类计数齐全且之和等于 100
- Files read: `classify.json`
- Fields read: `counts`
- Artifacts declared in the contract: classify.json

## SBX-RL-01

### reward · v_rl01_reward

- Check: 全部一致：160 组轨迹与 reward 逐值一致，mismatches 为空
- Files read: `qualify.json`
- Fields read: `groups`、`groups_matched`、`groups_total`、`id`、`items`、`matched`、`mismatches`、`outputs`、`outputs_total`、`reward_match`、`trace_match`
- Artifacts declared in the contract: qualify.json

## SBX-RUNTIME-01

### func · v_ag02_func

- Check: 覆盖完整：生命周期、隔离矩阵、文件系统、配额、网络五类都要有样本且全为真；快照只在 criu 可用时要求（snapshot.txt 里 exit=127 表示缺 criu 未执行，记缺项，不算不成立）
- Files read: `cfg*-r*.json`、`snapshot.txt`
- Fields read: `booleans`、`checks`
- Artifacts declared in the contract: cfg*-r*.json、snapshot.txt

## SBX-TRAJ-01

### trace · v_ag01_trace

- Check: 全部一致：每份 steps_matched=steps_total，且 mismatches 为空
- Files read: `cfg*-r*.json`
- Fields read: `mismatches`、`step`、`steps_matched`、`steps_total`
- Artifacts declared in the contract: cfg*-r*.json

## STOR-ALGO-01

### correct · v_st01_correct

- Check: 全部通过：25 项算法输出与参考值一致
- Files read: `gate.json`
- Fields read: —
- Artifacts declared in the contract: gate.json

## STOR-BLOCK-01

### crc · v_io01_crc

- Check: 全部通过：10 份齐全，每份 error=0、verify_errors=0、有实际读写字节
- Files read: `smoke-*.json`
- Fields read: `error`、`io_bytes`、`jobs`、`v`、`verify_errors`
- Artifacts declared in the contract: smoke-*.json

## STOR-CTX-01

### consist · v_ct01_consist

- Check: 全部一致：核验键数 > 0 且没有不一致键
- Files read: `consistency.json`
- Fields read: `checked`、`consistent`、`keys`、`keys_checked`、`mismatch`、`mismatched_keys`、`mismatches`、`ok`
- Artifacts declared in the contract: consistency.json

## VEC-EMBED-01

### mrr · v_ai01_mrr

- Check: 登记比对：MRR / nDCG 相对 FP32 的跌幅不超过 baseline 的容差
- Files read: `quality.csv`
- Fields read: —
- Artifacts declared in the contract: quality.csv

