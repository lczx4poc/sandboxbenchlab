# sandboxbenchlab · Sandbox & Server Performance Test Platform

A self-contained test platform: pick cases in a browser, run them, read the verdicts,
collect evidence, and produce reports.

- **No third-party Python dependencies** — the main program uses the standard library
  only (Python 3.9+), so it starts as soon as it is installed
- **Single-file frontend** — one `index.html`, plain JavaScript, no Node, no build step
- **Two tiers** — the full tier runs each case at its original scale; the verify tier
  only proves "it runs and produces numbers"
- **Traceable conclusions** — every figure links back to raw output under `evidence/`

The subject under test is server performance and stability under real workloads:
CPU, memory, storage, network, databases, vector search, HPC, and long-run stability.

> This platform does not produce SPEC scores, does not conclude on GPU performance,
> and makes no production capacity claims. Each of those three requires either
> commercial media or dedicated hardware; the platform will not substitute a proxy
> reading for the real one.

中文版见 [README.md](README.md)。

---

## Contents

- [1. What it does](#1-what-it-does)
- [2. Requirements](#2-requirements)
- [3. Deployment](#3-deployment)
- [4. Using it](#4-using-it)
- [5. How to read a verdict](#5-how-to-read-a-verdict)
- [6. Tiers and the three adaptation layers](#6-tiers-and-the-three-adaptation-layers)
- [7. Repository layout](#7-repository-layout)
- [8. Operations](#8-operations)
- [9. Troubleshooting](#9-troubleshooting)
- [10. Extending: adding a case](#10-extending-adding-a-case)
- [11. License](#11-license)

---

## 1. What it does

```
Browser console ──► Plan (which cases) ──► Run (one round) ──► Verdict + evidence + report
                        │                       │
                        └─ gap preview          └─ pause for manual steps / resume / protective stop
```

**36 cases across 11 groups. The group is simply the first segment of the case ID:**

| Group | Name | Cases | Coverage |
|---|---|---|---|
| SYS | System & hardware profile | 1 | Hardware, firmware and whole-machine profile (prerequisite for the other 35) |
| CPU | Processor & runtime | 3 | CPU baseline, language runtimes, build from source |
| MEM | Memory & interconnect | 4 | STREAM bandwidth, pointer-chase latency, NUMA handoff, allocator and page faults |
| STOR | Storage | 4 | Block device and filesystem, crypto/compression/checksum/erasure, object storage, context service |
| NET | Network | 2 | TCP/TLS throughput and latency, RDMA (BLOCKED without a peer) |
| SBX | Sandbox & isolation | 4 | runc/Kata lifecycle, agent trajectory replay, code tasks, RL environments |
| DB | Databases & middleware | 4 | OLAP, OLTP, key-value and cache, message queue |
| VEC | Retrieval & inference | 5 | FAISS/pgvector recall, ORT embedding, llama.cpp, two GPU cases |
| HPC | High-performance computing | 2 | HPL (with residual check), HPCG |
| APP | Domain applications | 5 | Graph analytics, media transcode, finance, EDA, task orchestration |
| REL | Stability & fault recovery | 2 | Long-run mixed stability, fault recovery and checkpointing |

> The ID format is always `GROUP-TOPIC-NN`. Each segment does one job: **GROUP** says
> which category the case belongs to, **TOPIC** says what it measures, and **NN**
> distinguishes cases within the same group and topic (almost always `01`, because one
> case is one topic). So `VEC-SEARCH-01` reads as "retrieval group, search workload,
> case 1". The group ID and the first ID segment are the same string — there is no
> second lookup table.

**Six verdicts, and they never add up:**

| Verdict | Meaning | Is it a failure? |
|---|---|---|
| `PASS` | Ran to completion, artifacts complete, every check holds | No |
| `FAIL` | Ran, but a check does not hold | Yes |
| `LIMITED` | Ran but inconclusive (missing artifact / manual step unconfirmed / interrupted by a protective stop) | No |
| `BLOCKED` | Environment does not meet the precondition, commands never ran | No |
| `N/A` | The precondition for this case does not exist on this machine | No |
| `NOT_RUN` | Not selected this round, or never reached | No |

No total score, no ranking. Cases with different verdicts cannot be summed — that is a
design choice, not a missing feature.

---

## 2. Requirements

| Item | Requirement | Notes |
|---|---|---|
| OS | RHEL/Rocky/Alma 9+, Ubuntu 22.04+, Debian 12+ | aarch64 and x86_64 both supported |
| Python | 3.9+ | Main program uses the standard library only |
| Privileges | root | Needed to install packages, build images, and write the systemd unit |
| Container | podman (preferred) or docker | Optional; sandbox cases report BLOCKED without it |
| Disk | ≥200 GiB for the verify tier, ≥1 TiB for the full tier | Base image is ~0.8 GiB; large-object cases write 4 GiB / 64 GiB depending on tier |
| Memory | ≥16 GiB for the verify tier, ≥128 GiB for the full tier | Actual scale = machine capability ∩ tier ceiling |
| Cores | ≥4 for the verify tier, ≥16 for the full tier | Concurrency and per-sandbox quota both derive from this |

---

## 3. Deployment

```bash
# 1) Get the code
git clone <repo> sandboxbenchlab && cd sandboxbenchlab

# 2) Install the external tools the cases drive (sysbench/fio/iperf3/jq/numactl…)
sudo ./install-deps.sh            # common set
# sudo ./install-deps.sh full     # add container runtime, eBPF, CRIU
# sudo ./install-deps.sh minimal  # lightest set only

# 3) Install the platform
sudo bash install.sh
```

`install.sh` runs these steps in order: install system dependencies → build the sandbox
base image `localhost/sandboxbenchlab-sbx/base:1` with `dnf --installroot` or `debootstrap` →
build the database image `localhost/sandboxbenchlab-sbx/db:1` → register the systemd unit
`sandboxbenchlab` → health check → print the access URL.

It finishes with:

```
[install] console URL: http://<this-host-ip>:8000
```

### Common variants

```bash
sudo bash install.sh --dest /opt/sandboxbenchlab   # install to a specific directory (also used for upgrades; data/ is preserved)
sudo bash install.sh --port 8080            # change the port
sudo bash install.sh --no-packages          # offline machine: skip package installation
sudo bash install.sh --skip-db              # skip PostgreSQL/Redis; the DB group shows BLOCKED
sudo bash install.sh --profile verify       # install lightweight lab assets into /opt/sandboxbenchlab (default)
sudo bash install.sh --profile full         # do not touch /opt/sandboxbenchlab; assets are prepared on site
sudo bash install.sh --unit sandboxbenchlab-2 --port 8081   # several instances on one machine
```

`--profile verify` installs helper scripts, config matrices and test-volume directories
into `/opt/sandboxbenchlab`, so the verify tier can run on a machine that has had no on-site
preparation. **Existing files are always preserved** — an on-site version is newer than
the one in the package, and overwriting it would make a real machine report
virtual-machine numbers.

The script is idempotent: installed packages are skipped, existing images are skipped,
and user configuration in `data/settings.json` is not overwritten.

### Without systemd (inside a container)

```bash
bash start.sh --port 8000     # foreground, Ctrl-C to stop
```

---

## 4. Using it

Open `http://<host-ip>:8000` in a browser. Five tabs: **Cases / Run / Compare / Ledger / Settings**.

**① Environment** — click "Re-probe environment" first. It collects CPU/memory/NUMA/cgroup/
runtime/thermal zones and runs 20 environment checks. The probe result decides whether each
case is `READY` or `BLOCKED`; what is missing and how to fix it is written directly on the page.

The health checks **never block by themselves**: on the full tier a FAIL blocks the round;
on the verify tier and custom tier a FAIL is downgraded to WARN and the round proceeds.
A different machine is just a different machine — incomplete cgroup controllers should not
shut the platform down.

**② Settings → Test tier** — decide the scale first, then look at cases. See
[section 6](#6-tiers-and-the-three-adaptation-layers).

**③ Cases** — 36 items listed by group. The "tier adaptation" column says **what this tier
changed for that case** (for example "rounds 12→6", "long run →900 s"); "as written" means
this tier did not modify it.

"Details" expands the **actual execution contract**: the real commands (placeholders already
substituted with the current environment and tier values), the concrete steps, the judgement
rules, the check table, the full script text, and the latest measured values across runs.

Top right: "Export Excel / Export Word" — exports the checked items if any are checked,
otherwise the currently filtered screen.

**④ Run** — check the cases → "Build plan and start" at the bottom → a "pre-start checklist"
appears → "Confirm and start".

The pre-start checklist reports four numbers (case count, command step count, places needing
human confirmation, protective stop points) plus a gap list: cases that cannot run here,
config entries not yet confirmed, and baseline registration values not filled in. Step counts
and manual points are tallied from the case text, not estimated; the execution order matches
the real run (group order → order within group → ID). Gaps do not block startup, but they do
show up in the verdicts: unconfirmed items still run but are not marked pass; cases that
cannot run are recorded as BLOCKED.

The Run page shows a live progress bar, the 20 environment checks, per-case verdicts, and a
live log.

**When execution reaches a manual point it stops. It does not skip, and it does not assume pass.**
The runtime state becomes `paused` and a confirmation card appears at the top:

| Pause type | When it stops | What confirmation does |
|---|---|---|
| Step level | Execution reaches a human step (insert a disk, plug a cable, read a value off a screen) | Continues from that step; **steps already run are not re-run**, and environment preparation is not redone |
| Gate level | The command finished, but the check needs a human to look at the physical state (license, maintenance window, peer, device present) | **Does not re-run the command**; re-evaluates the check against this execution's snapshot |

Gate confirmation may be partial: unchecked items stay "pending" and the case produces no
verdict — leaving a field blank is never treated as a pass. Both kinds of confirmation are
written to the ledger, including any note. "Stop this round" remains available while paused;
pressing it voids the round but still produces a report.

Resume state lives in `run.resume` (a single JSON column); execution progress is written to
`.progress.json` in the case directory. After a platform restart, a `paused` round can still
be confirmed — it is not marked aborted like a half-finished round.

Long-running cases write a checkpoint every 15 seconds. A new run created after an interruption
inherits the elapsed time, but the report marks it "segmented timing" and will not splice three
8-hour segments into "a continuous 24 hours".

**⑤ Reports** — after a run, click "Open report" to generate a single-file HTML report: gate
summary, main table (with judgement basis and key metrics), per-case check detail, failure
ledger, environment fingerprint. Every number links back to raw stdout.

The same row offers four record artifacts, all generated from the same round's evidence, with
consistent numbering and verdicts:

| Button | Output | Purpose |
|---|---|---|
| Test record | Single-file HTML, one seven-row table per case | Per-case process; the "result" row pastes a screenshot, not editable text |
| Word version | `.docx` (A4, one page per case) | Sign-off / archiving |
| PDF version | `.pdf` (converted from the same docx) | Distribution copy, page-for-page identical to the Word version |
| Attachment bundle | `.zip`, one directory per case | All raw evidence for the round plus copies of the execution scripts |

**⑥ Ledger** — the raw record of stopped, failed and blocked items. Failures are not
overwritten by later runs, and "just re-run it" is not accepted as a resolution.

**⑦ Compare** — view two or more rounds side by side and produce a comparison report. Two entry points:

- **Runs on this platform**: click "Add to comparison" on each row of the run list; a floating
  panel collects the queue (up to 8) → "Start comparison"
- **Attachment bundles exported from another machine**: drag `.zip` files into the upload area
  (multiple selection supported). The other party runs on their own platform, exports a bundle,
  and it can be compared here — no need for the two machines to talk to each other, and no need
  to ship raw evidence to a third machine

Comparison reads only `00-run.json` in the bundle root and each case's `metrics.json`. **Nothing
is uploaded and nothing is executed.** Older bundles (without `00-run.json`) still work: it falls
back to each case's `metrics.json`, and takes the device and tier from the record cover.

The comparison report has seven sections: participants (system/cores/memory/runtime/image/tier),
verdict distribution, metric comparison (bar charts), verdict matrix, difference list (all verdict
mismatches, plus any numeric relative difference above 5%), metric detail (every quantitative
metric of every case), and gate cross-reference. v3 and v2 bundles are never mixed — none of the
metric keys are synonymous, so mixing them would let one stand in for the other.

Metrics do not pick "one representative value". The four charts are: peak in-band temperature;
percent-scale thresholds (arrival rate and two-level recall); effective observation duration
(HPCG 1800 s and stability 86400 s are first normalised to multiples of their threshold, otherwise
the former would be flattened to zero); and sandbox bounded-diagnostic duration. Charts in the same
figure must share units and semantics; values whose magnitudes differ wildly are normalised first
rather than forced into one chart.

A grey dashed placeholder in a chart means that source did not run that case — this is kept
distinct from "measured 0".

Comparability, stated up front: when tiers differ, **verdicts remain comparable but the numbers
do not**. When the case sets differ, missing cases are left blank and do not participate in
statistics as zeros.

---

## 5. How to read a verdict

The 36 cases are judged at three levels:

1. **Global policy** (applies identically to every case)
2. **Case gates** (each case's `judge.checks` in the catalog; three mechanisms)
3. **Report contract** (if a field that must be reported together is missing, no verdict may be issued)

Checks fall into five layers: `exec` / `numeric` / `quality` / `capacity` / `repeatability`. A result
row lists only the layers the case **actually touches**; a layer that is not listed is not involved —
which does not mean it passed.

How a check is derived decides whether it can count as a pass:

| Mechanism | What it is | How it is recorded when incomplete |
|---|---|---|
| Auto | Read a number from an artifact, compare with a threshold | Missing data → pending, no verdict, never written as 0 |
| Verifier | Code checks one thing (all CRCs pass, residual acceptable, two counts agree) | Three states: holds / does not hold / cannot be checked; "cannot be checked" means pending |
| Human | A person looks at the site: license, window, peer, device present | Unconfirmed means no verdict; never assumed to pass |

Four rules that are easy to misread:

- **A protective stop is LIMITED, not FAIL.** Tripping the 75 °C stop means the machine is
  protecting itself; that must not be read as a performance shortfall.
- **An unconfirmed item gets no verdict and no pass.** Blank means "nobody has looked yet",
  not "no problem".
- **"Cannot be checked" stays "cannot be checked".** When artifacts, registration values or
  tolerance declarations are missing, the verifier returns "cannot be checked" and the gate stays
  pending — "could not read it" is never treated as "no problem".
- **N/A is not a failure.** With no GPU and no independent network peer on this machine, the case
  is judged N/A and disclosed; it does not enter the follow-up list, because it cannot be fixed by
  re-testing.

A completed run is sealed read-only; to re-test, create a new run and view both side by side on
the comparison page.

---

## 6. Tiers and the three adaptation layers

### Tiers

| Tier | Who it is for | Scale (block-device IO as the example) | Health checks |
|---|---|---|---|
| Full | Physical / target machines | Per the case text: 10 CRC32C smoke runs, 128 GiB pre-write, 24 configs × 5, 300 s per run | Strict; FAIL blocks |
| Verify | 4-core / 16 GiB verification machines, VMs | 3 smoke runs × 128 MiB, 1 GiB pre-write, 6 configs × 3, 20 s per run, io_uring→libaio | Generic; FAIL downgraded to WARN |
| Custom | Per-case scale override | Edits individual items on top of the verify-tier skeleton | Generic; FAIL downgraded to WARN |

**Actual scale = min(tier ceiling, machine capability)** — neither end is exceeded: a large machine
on the verify tier simply runs at the smaller scale; a small machine on the full tier runs at the
upper bound the device can provide and is marked "reduced to a smaller value due to local limits".

**Switching tiers changes scale and coverage count only, never performance thresholds.** The 90%
retention rate, the p99 ceiling and CV ≤ 5% are identical across all three tiers — otherwise scores
from different tiers could not be compared. Only "how many items are covered" shrinks with the tier,
and that is stated in the case library's tier-adaptation column, the startup log, and the report.

> A `PASS` on the verify tier means only "it ran". A cross-machine comparison must use **exactly the
> same** tier parameters on both machines, otherwise you are comparing parameter differences, not
> machine differences.

Scale is written directly into each case's commands (`fio --size=128G`, `--duration 86400`), so
scaling is not a single parameter but a `tier_fit` declaration in the catalog: which command, which
literal string, replaced with what — listed case by case in `tools/fit_v3.py`. A replacement that
does not match is recorded as "not matched" — if a command is edited but the declaration is not
updated, it must not fail silently.

To view asset gaps:

```bash
python tools/check_lab_assets.py --verify
```

### Three adaptation layers: each changes its own thing, none crosses into another

| Layer | What it changes | Data lives in | What switching changes it |
|---|---|---|---|
| `tier` / `tier_fit` | How big: data volume, rounds, duration, number of checks | catalog's `tier_fit` | Switching tier (verify ↔ full) |
| `os_fit` | How it installs: package manager, package names, distro-specific paths | catalog's `env_fit` | Switching distro (RHEL ↔ Ubuntu) |
| `os_fit.arch` | Instruction-set basis: `-march`, core-binding numbers, device paths | catalog's `env_fit.arch` | Switching architecture (x86 ↔ aarch64) |

The order is fixed: **tier → distro → architecture**. First the scale, then the install method,
and the instruction set last. Reversed, the verify tier's "don't install, just check for the tool"
rule would be rewritten by the distro conversion, which means the tier switch never happened.

All three are driven by the same probe result: `probe` reports `os_family` (rhel/debian/suse),
`pkg_mgr` (dnf/apt-get/zypper) and `arch`. The adaptation layers perform declarative literal-string
substitution only; they never change thresholds or checks. The "environment preparation (local
basis)" block in the case details shows exactly the script this machine will run.

### What changes on a target physical machine

1. `sudo bash install.sh --profile full` — this takes the apt/dnf branch automatically; anything
   already installed is skipped. `full` means lab assets are not installed into `/opt/sandboxbenchlab`;
   they are prepared on site.
2. Fill three fields on the settings page: `fio_dir` (dedicated test volume), `net_peer` (a second
   machine plus a high-speed port), and `ctx_service` (context/KV service address).
3. Click "Re-probe environment" — gates that were N/A become measured, and BLOCKED cases become READY.
4. Switch the tier to **full**: data volumes return to the case text and checks return to full basis.
5. On aarch64, add the architecture's literal strings (`-march`, core-binding numbers, device paths)
   to `ARCH_SUBS` in `tools/fit_os.py`. The structure is already there: `env_fit.arch["aarch64"]` sits
   alongside `pkg` and `subs`, and `os_fit.apply()` selects it automatically from the `arch` the probe reports.

---

## 7. Repository layout

```
install.sh                One-step deployment entry point
install-deps.sh           External tool dependency installation (branches by distro)
start.sh                  Foreground start (for hosts without systemd)

platform/server.py        Zero-dependency HTTP server (REST + SSE + static + evidence download)
platform/engine.py        Plan/Run/CaseRun state machine, gates, pause/resume, sealing
platform/planner_v3.py    Pre-run execution outline (steps/manual points/gaps; runs no commands)
platform/executor_v3.py   Step executor (resume, manual points, protective stops)
platform/parsers_v3.py    Evidence parsing (which file, what shape → the numbers a check needs)
platform/verifiers_v3.py  Verifiers (holds / does not hold / cannot check)
platform/judge_v3.py      Five-layer judgement + six states
platform/evidence_contract.py  Contract between checks and evidence
platform/baseline_v3.py   Baseline registration values (write-once; changes are logged)
platform/probe.py         Environment fingerprint and capability matrix
platform/gate.py          20 environment health checks (strict=blocking / generic=disclose only)
platform/tier.py          Test tiers and per-case scale reduction
platform/tier_fit.py      Tier adaptation (command literal substitution / check-count sync)
platform/os_fit.py        Distro and architecture adaptation (package manager / names / arch block)
platform/report_v3.py     Single-round report (group verdicts / check detail / achievement bars / gap ledger)
platform/metrics_v3.py    Metric basis (what to report, how to normalise, which charts)
platform/record.py        Test record (process-oriented) + attachment bundle
platform/wordrec.py       .docx / .pdf export of the same record
platform/runpack.py       Structured summary of one run (00-run.json, used for comparison)
platform/artifact_spec.py Extracts "which artifact fields are needed" from verifier sources; exportable and checkable
platform/compare.py       Multi-result cross-comparison and comparison report
platform/chart.py         Inline SVG grouped bar charts (viewable offline, no CDN)
platform/shot.py          Renders raw output as a terminal screenshot (pixel evidence for result rows)
platform/labassets/       Verify-tier lab assets (helper scripts, benchmark tools, config matrices, small data)
platform/scripts/         Standalone case scripts (every case can be reproduced by hand)

catalog/cases_v3.json     Case catalog (generated by tools/build_catalog_v3.py)
tools/                    Catalog generators and self-tests (development only, not on the deploy path)
web/index.html            Console (plain JavaScript, no build)
deploy/install.sh         Environment preparation (called by install.sh, also runnable standalone)
docs/                     Artifact field contracts, environment threshold notes
data/                     Runtime data (sqlite + settings.json), preserved across upgrades
evidence/                 Evidence directory, one per run, read-only after sealing
```

---

## 8. Operations

```bash
systemctl status sandboxbenchlab          # service status
systemctl restart sandboxbenchlab         # restart
tail -f /var/log/sandboxbenchlab.log      # logs

# Upgrade: re-run install.sh; data/ and evidence/ are untouched
sudo bash install.sh --dest /opt/sandboxbenchlab

# Uninstall (keeping data)
systemctl disable --now sandboxbenchlab
rm -f /etc/systemd/system/sandboxbenchlab.service && systemctl daemon-reload
```

If you change the port, remember to open the firewall:

```bash
firewall-cmd --add-port=8080/tcp --permanent && firewall-cmd --reload
```

`install.sh` opens the port automatically when firewalld is running.

---

## 9. Troubleshooting

**The page will not open after installation.** First try `curl http://127.0.0.1:8000/api/health`
on the host. If that works, it is the firewall or a security group; if not, check
`systemctl status sandboxbenchlab` and `/var/log/sandboxbenchlab.log`.

**A pile of cases is BLOCKED.** This is designed behaviour, not a fault. Clicking a case's details
shows "what is missing, what to add": missing `/dev/kvm` → snapshot cases; missing thermal zones →
thermal cases; missing an independent high-speed peer → network throughput cases; missing a server →
context/KV cases. After fixing, click "Re-probe environment" and they become READY automatically.

**The image did not build.** Check `/tmp/sandboxbenchlab-image.log`. The script picks the path from the
package manager: dnf/yum systems use `dnf --installroot`, apt systems use `debootstrap` (needs
universe sources), and both podman and docker are supported.

debootstrap downloads every package before unpacking any, so a single timeout among several hundred
packages fails the whole round. The script retries three times automatically and reuses the
`/var/cache/sandboxbenchlab-debootstrap` cache, logging "attempt n/3 failed: ...". Only after three
consecutive failures does it fall back to a public image — and it warns explicitly that
"sysbench/fio/language stacks will be missing inside the container" rather than degrading silently.
You can also specify manually: set the base image name on the settings page, or
`DB_IMAGE=your-image sudo bash install.sh`.

**The DB group stays BLOCKED.** Confirm three things: `pgbench --version` prints something,
`redis-server --version` prints something, and `podman images | grep sandboxbenchlab-sbx/db` finds an image.
If they cannot be installed, only the four DB cases are affected; the rest run normally.

**The machine rebooted during a long test.** A new run inherits elapsed time from the checkpoint,
and the report marks "segmented timing" — three 8-hour segments are not spliced into "a continuous
24 hours".

**A tool is installed but reported MISSING.** If the platform runs under systemd, check
`Environment=PATH` in the unit. systemd does not read `/etc/profile.d`, so without an explicit PATH
it sees only `/usr/bin:/bin`. `deploy/install.sh` already writes this line.

---

## 10. Extending: adding a case

Cases are declarative, so adding one does not require touching platform code. Four steps:

**① Register the metadata in `tools/plan36_data.py`** (ID, name, group, priority, thresholds).

**② Write the steps in `tools/steps_*.py`**, four things per step:

```python
s("1", "what this step does",
  r"""the shell command verbatim""",
  "expected outcome: one sentence on what counts as normal")
```

- `cmd` may use `/opt/sandboxbenchlab/...` paths; they are substituted at runtime from the environment
- Add `human=True` to steps needing human judgement; add `halt=True` to steps that must stop on failure

**③ Register `checks` in `tools/catalog_v3_spec.py`** when the case needs gates: `mode` is one of
`auto` (read artifact, compare threshold) / `script` (verifier) / `human` (a person looks on site).

**④ Regenerate the catalog and self-test:**

```bash
python tools/build_catalog_v3.py    # generate catalog/cases_v3.json
python tools/test_planner_v3.py     # steps / manual points / order
python tools/test_judge_v3.py       # six states and checks
```

A `script` check also needs a verifier registered in `VERIFIERS` in `platform/verifiers_v3.py`,
returning one of three states (holds / does not hold / cannot check). `tools/test_verifiers_v3.py`
verifies that "every script check in the catalog has a verifier, and the registry has no extra
entries".

---

## 11. License

Apache-2.0, see [LICENSE](LICENSE).

中文版见 [README.md](README.md).
