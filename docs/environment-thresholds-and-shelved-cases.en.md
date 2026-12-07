# Environment Thresholds and Shelved Cases

This document explains why a case may be unable to run, and how the platform records that
situation honestly instead of vaguely judging it as a failure.

## There are only six verdicts, and each means something different

| Verdict | Meaning | Is it a failure |
|---|---|---|
| `PASS` | Commands completed, artifacts written, every check holds | No |
| `FAIL` | Commands ran, but a check does not hold | Yes |
| `LIMITED` | Ran, but the evidence is insufficient for a verdict (missing artifact, manual confirmation not given, interrupted by a protective stop) | Not a failure — it is "no verdict" |
| `BLOCKED` | The environment lacks a precondition, so the commands never ran | Not a failure — it is "cannot run" |
| `N/A` | The precondition does not exist on this machine (e.g. a GPU case with no GPU) | No |
| `NOT_RUN` | Not selected this round, or never reached | No |

The key point: **`BLOCKED` and `N/A` must never be counted as failures.** Recording "this machine
has no NVMe drive" as "the NVMe case failed" is treating a tool limitation as a defect of the
subject under test. Likewise, hardware profile cases (such as system information collection) do
not produce a pass/fail judgement at all — they pass as soon as they have run.

## Capability probing

At the start of each round the platform probes the host once (`platform/probe.py`), covering 25
external tools and more than 30 environment features (NUMA nodes, thermal zones, KVM, eBPF,
container runtime, NVMe, ECC, and so on). Each case declares in `requires` which capabilities it
depends on; missing any one of them makes the case `BLOCKED`, and the report states exactly what
is missing.

A full probe takes roughly 15–25 seconds (it trial-runs external commands one by one), so
**probing happens once per round** and a resumed round reuses the environment snapshot from that
round — otherwise "the environment before case 3" and "the environment after it" would become two
different records.

## Common "cannot run" situations and how they are handled

| Situation | How the platform handles it |
|---|---|
| Missing external tool (sysbench, fio, iperf3…) | The case is `BLOCKED`; `install-deps.sh` can install them in bulk |
| No GPU | GPU cases are judged `N/A`; CPU results are never substituted |
| No independent peer (network/RDMA) | Judged `BLOCKED`; a single-machine loopback does not count |
| No in-band thermal zone (common on VMs) | The temperature check is judged `N/A`, other checks proceed; the verdict notes that temperature is not part of the basis |
| Missing commercial media (e.g. SPEC CPU) | The case is shelved; no substitute score is produced |
| Missing open model weights | The case is shelved; nothing is downloaded and no smaller model is substituted |
| `dmidecode` unreadable inside a container | Collection cases record that item as missing with the reason stated; no failure is judged |

## Shelving

Some cases have preconditions that do not hold in the current environment over the long term
(they need commercial media, multi-GB models, or specific hardware). Such cases are marked
`shelve` in the catalog and are not even counted as `BLOCKED` — the marker explicitly means
"out of scope for this round", which keeps "we did not intend to run it" from being mixed into
"it could not run".

## Lab asset gaps

"Environment is capable" is not the same as "assets are complete". Helper scripts, config
matrices and test data referenced by case commands live under `/opt/sandboxbenchlab/` (see the
verify-tier asset installation section of `deploy/install.sh`). When assets are missing the case
is likewise `BLOCKED`, and the report's gap ledger lists item by item what is missing.

## Verify tier vs full tier

The same set of cases has two tiers with different thresholds:

- **Full tier**: runs at the scale and duration written in the case text (for example a
  stability case at 86,400 seconds).
- **Verify tier**: only proves "it runs and produces numbers". Scale, duration and rounds are
  reduced declaratively via `tier_fit`, and **the checks themselves are not reduced** — what
  shrinks is the workload and the waiting window, not the acceptance standard.

The point of the verify tier: on a machine that cannot support full scale, first confirm that
"the pipeline for this case works and the readings are parseable", rather than obtaining a
performance conclusion suitable for cross-machine comparison. Therefore a `PASS` on the verify
tier only means "it ran"; a cross-machine comparison must use **exactly the same** tier
parameters on both machines.
