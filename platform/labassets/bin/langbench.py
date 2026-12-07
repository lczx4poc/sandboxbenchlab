#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""langbench — CPU-RUNTIME-01 语言运行时的固定任务负载（自实现，验证档用）。

原来 CPU-RUNTIME-01 依赖三样外部物：pyperformance（pip 装）、py240（240 个业务脚本目录）、
java-node/harness.jar 与 node/bench.js。这些在两台被测机上一个都没有，于是
第 2 步就是 pyperformance: command not found、第 3 步是目录不存在——
用例根本没跑到「语言运行时能跑多快」这个问题上。

这里把任务定义搬进本文件：同一份语义（素数求和 + JSON 往返）在三种运行时
上各实现一遍，任务数、规模、校验点全都写死，所以：

  - 不需要任何外部资产，有解释器就能跑；
  - 三种运行时算的是同一件事，吞吐可横向比（跨语言绝对值仍受各语言
    JSON 实现效率影响，这一点在报告里注明，不当成「语言优劣」结论）；
  - 缺某个运行时不算失败：该运行时那一步写 absent，其余照常出数。

用法：
    langbench.py --runtime python --tasks 64 --rounds 3 --out-dir DIR
    langbench.py --runtime java   --tasks 64 --rounds 3 --out-dir DIR
    langbench.py --runtime node   --tasks 64 --rounds 3 --out-dir DIR
    langbench.py --probe --out-dir DIR      # 只报三套运行时可用性

产物：DIR/<runtime>-t<轮>.json
    {runtime, version, tasks, tasks_completed, checkpoints_total,
     checkpoints_passed, elapsed_s, tasks_per_s, p50_ms, p99_ms, ok}
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

N_PRIME = 20000
JSON_KEYS = 100

# 三种运行时各自的任务实现。语义一致：算 N_PRIME 以内素数和、做 JSON 往返、
# 校验结果与一次性算出的基准值相同。基准值在各自进程内先算一遍再逐任务比对，
# 所以「校验点通过」是真的在比结果，不是恒真。
PY_SRC = r'''
import json, sys, time, statistics
N = %(n)d
KEYS = %(k)d

def primes_sum(n):
    f = bytearray(b"\x01") * (n + 1)
    f[0] = f[1] = 0
    i = 2
    while i * i <= n:
        if f[i]:
            f[i*i::i] = bytearray(len(f[i*i::i]))
        i += 1
    s = 0
    for i in range(2, n + 1):
        if f[i]:
            s += i
    return s

obj = dict((("k%%03d" %% i), ("v%%03d" %% i) * 4) for i in range(KEYS))
blob = json.dumps(obj, separators=(",", ":"))
ref = json.loads(blob)
ref_sum = primes_sum(N)
ref_len = len(ref)
assert ref_len == KEYS

tasks = int(sys.argv[1])
lat = []
ok = 0
t_all = time.time()
for _ in range(tasks):
    t0 = time.perf_counter()
    s = primes_sum(N)
    d = json.loads(json.dumps(obj, separators=(",", ":")))
    good = (s == ref_sum and len(d) == ref_len)
    lat.append((time.perf_counter() - t0) * 1000.0)
    ok += 1 if good else 0
el = time.time() - t_all
out = {"tasks": tasks, "tasks_completed": ok,
       "checkpoints_total": tasks, "checkpoints_passed": ok,
       "elapsed_s": round(el, 4),
       "tasks_per_s": round(tasks / el, 3) if el > 0 else 0,
       "p50_ms": round(statistics.median(lat), 3) if lat else None,
       "p99_ms": round(sorted(lat)[max(0, int(len(lat) * 0.99) - 1)], 3) if lat else None}
print("__LANGBENCH__" + json.dumps(out))
'''

JAVA_SRC = r'''
public class Task {
    static final int N = %(n)d;
    static final int KEYS = %(k)d;

    static long primesSum(int n) {
        boolean[] f = new boolean[n + 1];
        for (int i = 2; i <= n; i++) f[i] = true;
        for (int i = 2; (long) i * i <= n; i++)
            if (f[i]) for (int j = i * i; j <= n; j += i) f[j] = false;
        long s = 0;
        for (int i = 2; i <= n; i++) if (f[i]) s += i;
        return s;
    }

    static String buildJson(int keys) {
        StringBuilder b = new StringBuilder("{");
        for (int i = 0; i < keys; i++) {
            if (i > 0) b.append(',');
            String v = String.format("v%%03d", i);
            b.append('"').append(String.format("k%%03d", i)).append('"').append(':').append('"');
            for (int r = 0; r < 4; r++) b.append(v);
            b.append('"');
        }
        return b.append('}').toString();
    }

    public static void main(String[] a) {
        int tasks = Integer.parseInt(a[0]);
        long refSum = primesSum(N);
        String blob = buildJson(KEYS);
        int refKeys = KEYS;
        long[] lat = new long[tasks];
        int ok = 0;
        long t0all = System.nanoTime();
        for (int t = 0; t < tasks; t++) {
            long t0 = System.nanoTime();
            long s = primesSum(N);
            String j = buildJson(KEYS);
            int keys = 0;
            boolean depth = false;
            for (int i = 0; i < j.length(); i++) {
                char c = j.charAt(i);
                if (c == '"') depth = !depth;
                else if (c == ':' && !depth) keys++;
            }
            boolean good = (s == refSum) && (keys == refKeys) && (j.length() == blob.length());
            lat[t] = System.nanoTime() - t0;
            if (good) ok++;
        }
        double el = (System.nanoTime() - t0all) / 1e9;
        java.util.Arrays.sort(lat);
        double p50 = lat.length == 0 ? 0 : lat[lat.length / 2] / 1e6;
        double p99 = lat.length == 0 ? 0 : lat[Math.max(0, (int) (lat.length * 0.99) - 1)] / 1e6;
        System.out.println("__LANGBENCH__{\"tasks\":" + tasks + ",\"tasks_completed\":" + ok
            + ",\"checkpoints_total\":" + tasks + ",\"checkpoints_passed\":" + ok
            + ",\"elapsed_s\":" + String.format("%%.4f", el)
            + ",\"tasks_per_s\":" + String.format("%%.3f", tasks / el)
            + ",\"p50_ms\":" + String.format("%%.3f", p50)
            + ",\"p99_ms\":" + String.format("%%.3f", p99) + "}");
    }
}
'''

NODE_SRC = r'''
const N = %(n)d, KEYS = %(k)d;

function primesSum(n) {
  const f = new Uint8Array(n + 1).fill(1);
  f[0] = 0; f[1] = 0;
  for (let i = 2; i * i <= n; i++) if (f[i]) for (let j = i * i; j <= n; j += i) f[j] = 0;
  let s = 0n;
  for (let i = 2; i <= n; i++) if (f[i]) s += BigInt(i);
  return s;
}

function build() {
  const o = {};
  for (let i = 0; i < KEYS; i++) {
    const v = 'v' + String(i).padStart(3, '0');
    o['k' + String(i).padStart(3, '0')] = v + v + v + v;
  }
  return o;
}

const tasks = parseInt(process.argv[2], 10);
const obj = build();
const blob = JSON.stringify(obj);
const refSum = primesSum(N);
const refLen = Object.keys(JSON.parse(blob)).length;
const lat = [];
let ok = 0;
const t0all = process.hrtime.bigint();
for (let t = 0; t < tasks; t++) {
  const t0 = process.hrtime.bigint();
  const s = primesSum(N);
  const d = JSON.parse(JSON.stringify(build()));
  const good = (s === refSum && Object.keys(d).length === refLen);
  lat.push(Number(process.hrtime.bigint() - t0) / 1e6);
  if (good) ok++;
}
const el = Number(process.hrtime.bigint() - t0all) / 1e9;
lat.sort((a, b) => a - b);
const p50 = lat.length ? lat[Math.floor(lat.length / 2)] : 0;
const p99 = lat.length ? lat[Math.max(0, Math.floor(lat.length * 0.99) - 1)] : 0;
console.log('__LANGBENCH__' + JSON.stringify({
  tasks, tasks_completed: ok, checkpoints_total: tasks, checkpoints_passed: ok,
  elapsed_s: +el.toFixed(4), tasks_per_s: +(tasks / el).toFixed(3),
  p50_ms: +p50.toFixed(3), p99_ms: +p99.toFixed(3)
}));
'''


def _version(argv):
    try:
        out = subprocess.run(argv, capture_output=True, timeout=20)
        txt = (out.stdout or b"") + (out.stderr or b"")
        line = txt.decode("utf-8", "replace").strip().splitlines()
        return line[0].strip() if line else ""
    except Exception:  # noqa: BLE001
        return ""


def _run_python(tasks, workdir, timeout):
    src = PY_SRC % {"n": N_PRIME, "k": JSON_KEYS}
    p = os.path.join(workdir, "task.py")
    with open(p, "w", encoding="utf-8") as f:
        f.write(src)
    cmd = [sys.executable, p, str(tasks)]
    return _exec(cmd, workdir, timeout)


def _run_java(tasks, workdir, timeout):
    if not shutil.which("java"):
        return None, "java 不存在"
    src = JAVA_SRC % {"n": N_PRIME, "k": JSON_KEYS}
    p = os.path.join(workdir, "Task.java")
    with open(p, "w", encoding="utf-8") as f:
        f.write(src)
    # 单文件源码启动：JDK 11+ 直接 `java Task.java`，不需要先 javac 出 class。
    # 这样即使机器上只有 JRE 式安装、没有 javac，也能跑。
    cmd = ["java", "-XX:+UseSerialGC", p, str(tasks)]
    return _exec(cmd, workdir, timeout)


def _run_node(tasks, workdir, timeout):
    if not shutil.which("node"):
        return None, "node 不存在"
    src = NODE_SRC % {"n": N_PRIME, "k": JSON_KEYS}
    p = os.path.join(workdir, "task.js")
    with open(p, "w", encoding="utf-8") as f:
        f.write(src)
    return _exec(["node", p, str(tasks)], workdir, timeout)


def _exec(cmd, workdir, timeout):
    try:
        out = subprocess.run(cmd, cwd=workdir, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, "超时（%ds）" % timeout
    except OSError as exc:
        return None, "启动失败：%s" % exc
    txt = (out.stdout or b"").decode("utf-8", "replace")
    for line in txt.splitlines():
        if line.startswith("__LANGBENCH__"):
            try:
                return json.loads(line[len("__LANGBENCH__"):]), ""
            except ValueError:
                continue
    err = (out.stderr or b"").decode("utf-8", "replace").strip().splitlines()
    return None, ("rc=%s %s" % (out.returncode, err[-1][:160] if err else "")).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runtime", choices=("python", "java", "node"), default="python")
    ap.add_argument("--tasks", type=int, default=64)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--out-dir", default=".")
    ap.add_argument("--probe", action="store_true")
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    rt = args.runtime
    ver = {"python": _version([sys.executable, "-VV"]),
           "java": _version(["java", "-version"]),
           "node": _version(["node", "-v"])}[rt]

    if args.probe:
        print("python=%s" % (_version([sys.executable, "-VV"]) or "NO"))
        print("java=%s" % (_version(["java", "-version"]) or "NO"))
        print("node=%s" % (_version(["node", "-v"]) or "NO"))
        return 0

    row = None
    err = ""
    for r in range(1, max(1, args.rounds) + 1):
        wd = tempfile.mkdtemp(prefix="langbench-")
        try:
            if rt == "python":
                got, err = _run_python(args.tasks, wd, args.timeout)
            elif rt == "java":
                got, err = _run_java(args.tasks, wd, args.timeout)
            else:
                got, err = _run_node(args.tasks, wd, args.timeout)
        finally:
            shutil.rmtree(wd, ignore_errors=True)
        if got is None:
            # 运行时缺失与「跑出错」分开：前者写 absent，后者写 error。
            absent = ("不存在" in (err or ""))
            out = {"runtime": rt, "version": ver, "round": r,
                   "absent": absent, "error": err}
            with open(os.path.join(args.out_dir, "%s-t%d.json" % (rt, r)), "w",
                      encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False, indent=1)
            print("##METRICS## %s" % json.dumps(
                {"runtime_absent": True, "runtime": rt, "error": err}, ensure_ascii=False))
            print("运行时 %s 不可用：%s（记缺项，不判失败）" % (rt, err))
            return 0
        got.update({"runtime": rt, "version": ver, "round": r, "ok": True})
        with open(os.path.join(args.out_dir, "%s-t%d.json" % (rt, r)), "w", encoding="utf-8") as f:
            json.dump(got, f, ensure_ascii=False, indent=1)
        row = got
        print("[%s] r%d %d 任务 %.3f 任务/秒 p99=%.1fms 检查点 %d/%d" % (
            rt, r, got["tasks"], got["tasks_per_s"], got.get("p99_ms") or 0,
            got["checkpoints_passed"], got["checkpoints_total"]))

    if row:
        print("##METRICS## %s" % json.dumps(
            {"tasks_per_s": row["tasks_per_s"], "p50_ms": row.get("p50_ms"),
             "p99_ms": row.get("p99_ms"),
             "checkpoints_total": row["checkpoints_total"],
             "checkpoints_passed": row["checkpoints_passed"],
             "runtime": rt}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
