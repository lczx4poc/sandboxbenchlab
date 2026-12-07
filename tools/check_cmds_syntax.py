"""用 bash -n 静态检查每条用例的每一步命令。

真机上跑到第 5 步才发现「引号没闭合」，前面 4 步的时间白花，而且执行器
会把这类错误记成 rc=2，看起来像设备问题。这里在开测前一次性扫掉。

用法：
  python tools/check_cmds_syntax.py            # 默认档
  python tools/check_cmds_syntax.py --verify   # 按验证档替换后再查
  python tools/check_cmds_syntax.py MEM-ALLOC-01       # 只查指定用例
"""
import json
import io
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "platform"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
CAT = os.path.join(ROOT, "catalog", "cases_v3.json")


def load():
    with io.open(CAT, encoding="utf-8") as f:
        return json.load(f)


def bash_n(text):
    """返回 None 表示语法 ok，否则返回 bash 的报错行。"""
    if not (text or "").strip():
        return None
    try:
        p = subprocess.run(["bash", "-n"], input=text.encode("utf-8"),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return "无法调用 bash：%s" % exc
    err = (p.stderr or b"").decode("utf-8", "replace").strip()
    return err.splitlines()[0] if err else None


def scan(case):
    """返回 [(位置, 报错)]。位置形如 env / 第 3 步。"""
    bad = []
    run = case.get("run") or {}
    e = bash_n(run.get("env") or "")
    if e:
        bad.append(("env", e))
    for i, it in enumerate(run.get("items") or [], 1):
        e = bash_n(it.get("cmd") or "")
        if e:
            bad.append(("第 %d 步" % i, e))
    return bad


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    verify = "--verify" in sys.argv
    d = load()
    cases = d["cases"]
    if args:
        cases = [c for c in cases if c["id"] in args]

    spec = None
    if verify:
        import tier_fit
        from tier import TIER_DEFS
        spec = {"tier": "verify", "tier_name": TIER_DEFS["verify"]["name"]}

    n_step = 0
    bad_total = 0
    for c in cases:
        case = c
        if spec:
            import tier_fit
            case, _ = tier_fit.apply(c, spec)
        bad = scan(case)
        n_step += 1 + len(((case.get("run") or {}).get("items") or []))
        if bad:
            print("[语法错] %-5s %s" % (c["id"], c.get("name") or ""))
            for where, err in bad:
                print("        %s：%s" % (where, err))
            bad_total += len(bad)

    print("\n检查 %d 条用例 / %d 段命令，语法错 %d 处" % (len(cases), n_step, bad_total))
    return 1 if bad_total else 0


if __name__ == "__main__":
    sys.exit(main())
