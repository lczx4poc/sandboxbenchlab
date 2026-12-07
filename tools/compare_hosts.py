# -*- coding: utf-8 -*-
"""跨机对比：从各被测机拉取若干 run，按机器合并成一个来源，算出量化对比。

为什么不在服务端做：同一台机器的 16 条用例可能分在两批 run 里跑完，
而对比页一个来源只能对应一个 run。
这里按「同一台机器的多个 run 合成一个 pack」处理，规则与 runpack.export 一致：
  - 用例按 ID 并集，同 ID 以后选的那个为准（补跑覆盖前一次）
  - 指标优先读 20-run/<cid>/metrics.json（机器写的，比 00-run.json 里的摘要全）
  - counts / total 重新统计，不沿用任何一个 run 的

用法：
  python tools/compare_hosts.py \
      --a host-a:<host-a-ip>:r-20261202-145257,r-20261202-145934 \
      --b host-b:<host-b-ip>:r-20261202-080559 \
      --out dist/host-a-vs-host-b.html
"""
import argparse
import base64
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "platform"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import compare as compare_mod  # noqa: E402
import runpack  # noqa: E402
from _remote import run as ssh_run  # noqa: E402


def _get_json(host, remote):
    """取远端一个 json 文件；不存在返回 None。用 base64 走 stdin，SFTP 在现场不稳。"""
    cmd = "test -f %s && base64 -w0 %s || echo MISS" % (remote, remote)
    rc, out, err = ssh_run(host, cmd)
    out = (out or "").strip()
    if not out or out == "MISS":
        return None
    try:
        return json.loads(base64.b64decode(out).decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _list_case_dirs(host, run_dir):
    rc, out, err = ssh_run(host, "ls -1 %s/20-run/ 2>/dev/null" % run_dir)
    return [x.strip() for x in (out or "").splitlines() if x.strip()]


def load_pack(host, rid, root="/opt/sandboxbenchlab/evidence"):
    run_dir = "%s/%s" % (root, rid)
    pack = _get_json(host, run_dir + "/90-report/00-run.json")
    if not pack:
        raise SystemExit("%s:%s 上没有 90-report/00-run.json" % (host, rid))

    # 摘要里的 metrics 可能是裁剪过的，逐例补全（口径同 runpack._seed_metrics）
    by_id = {c["id"]: c for c in pack.get("cases") or []}
    for cid in _list_case_dirs(host, run_dir):
        seed = _get_json(host, "%s/20-run/%s/metrics.json" % (run_dir, cid))
        if not isinstance(seed, dict):
            continue
        m = seed.get("metrics") or {}
        c = by_id.get(cid)
        if c is None:
            continue
        merged = dict(c.get("metrics") or {})
        merged.update({k: v for k, v in (m or {}).items()
                       if isinstance(v, (int, float)) and not isinstance(v, bool)})
        c["metrics"] = merged
        if not (c.get("checks") or []) and seed.get("checks"):
            c["checks"] = seed["checks"]
        if c.get("seconds") in (None, 0) and seed.get("seconds"):
            c["seconds"] = seed["seconds"]
    return pack


def merge_packs(packs, label):
    """同机多轮 → 一个 pack。后一轮覆盖前一轮的同名用例。"""
    if len(packs) == 1:
        p = dict(packs[0])
        p["device"] = dict(p.get("device") or {}, name=label)
        p["run_id"] = ",".join([packs[0].get("run_id") or ""])
        return p
    base = dict(packs[0])
    cases = {}
    for p in packs:
        for c in p.get("cases") or []:
            cases[c["id"]] = c
    base["cases"] = [cases[k] for k in sorted(cases)]
    counts = {}
    for c in base["cases"]:
        v = c.get("verdict") or "NOT_RUN"
        counts[v] = counts.get(v, 0) + 1
    base["counts"] = counts
    base["total"] = len(base["cases"])
    base["run_id"] = ",".join([p.get("run_id") or "" for p in packs])
    # 门禁是「开跑前的环境体检」，多轮里取最后一轮有效的：它是离当前最近的一次
    # 现场状态。原来这里清成 {}，对比页的「七、环境门禁对照」整段变成 `-`，
    # 看起来像两边都没做环境检查。
    base["gate"] = {}
    for p in reversed(packs):
        g = p.get("gate") or {}
        if g.get("items"):
            base["gate"] = g
            break
    base["device"] = dict(base.get("device") or {}, name=label)
    return base


def parse_spec(spec):
    """label:host:rid1,rid2"""
    parts = spec.split(":", 2)
    if len(parts) != 3:
        raise SystemExit("来源格式应为 label:host:rid[,rid...]：%r" % spec)
    label, host, rids = parts
    return label, host, [x.strip() for x in rids.split(",") if x.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", required=True, help="label:host:rid[,rid...]")
    ap.add_argument("--b", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--root", default="/opt/sandboxbenchlab/evidence")
    args = ap.parse_args()

    labels, packs = [], []
    for spec in (args.a, args.b):
        label, host, rids = parse_spec(spec)
        got = [load_pack(host, r, args.root) for r in rids]
        packs.append(merge_packs(got, label))
        labels.append(label)
        print("[%s] %d 条用例（%d 个 run）" % (label, len(packs[-1]["cases"]), len(rids)))

    data = compare_mod.compute(packs, labels)
    print("用例 %d · 可对比 %d · 指标明细 %d 例"
          % (data["summary"]["cases"], data["summary"]["comparable"], len(data["detail"])))
    for d in data["detail"]:
        print("  %-6s %d 个维度" % (d["id"], len(d["rows"])))

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(compare_mod.render_html(data))
        jp = os.path.splitext(args.out)[0] + ".json"
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        print("已写 %s" % args.out)


if __name__ == "__main__":
    main()
