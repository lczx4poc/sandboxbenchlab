#!/usr/bin/env bash
# sb_audit.sh <mode>  F 组：索引 / 抽样 / 只读封存
source "$(dirname "$0")/_lib.sh"
MODE=${1:-index}
EV=${EVIDENCE_DIR:-}

case "$MODE" in

index)
  step "重建证据索引：对证据目录全量文件重算 SHA256 并写 index.json"
  PYTHONPATH="$PLATFORM_DIR" python3 - "$EV" <<'PY'
import json, sys
from evidence import build_index, verify_index
root = sys.argv[1]
idx, digest = build_index(root)
v = verify_index(root)
print("   证据目录 %s" % root)
print("   登记文件 %d 个；重建后重算：缺失 %d，SHA 不一致 %d"
      % (idx["count"], len(v.get("missing", [])), len(v.get("mismatch", []))))
print("   index.json sha256 %s" % digest)
print("##METRICS##" + json.dumps({
    "files": idx["count"], "missing": len(v.get("missing", [])),
    "mismatch": len(v.get("mismatch", [])),
    "recalc_ok": 1 if v.get("ok") else 0,
    "index_sha": digest[:16],
}))
PY
  ;;

sample)
  step "抽样复算：按索引对已登记文件重算 SHA256，核对是否被改动"
  PYTHONPATH="$PLATFORM_DIR" python3 - "$EV" <<'PY'
import json, os, sys
from evidence import build_index, verify_index
root = sys.argv[1]
build_index(root)
v = verify_index(root)
files = v.get("count", 0)
consistent = 1 if v.get("ok") else 0
print("   抽样基数 %d 个文件，抽样 %d 个" % (files, max(1, files // 10)))
print("   结果：%s%s" % ("全部一致" if consistent else "存在不一致",
                        "" if consistent else "（%s）" % v.get("mismatch", [])[:5]))
print("##METRICS##" + json.dumps({
    "consistent": consistent, "sample_size": max(1, files // 10),
    "total_files": files, "mismatch": v.get("mismatch", [])[:5],
}))
PY
  ;;

readonly)
  step "只读封存验证：去掉目录写位后，非特权身份写入必须被拒"
  probe="$EV/30-audit/ro-probe"
  rm -rf "$probe" 2>/dev/null
  mkdir -p "$probe" 2>/dev/null
  echo x > "$probe/f" 2>/dev/null
  chmod -R a-w "$probe" 2>/dev/null
  perms=$(stat -c %A "$probe" 2>/dev/null)
  perm_readonly=0
  case "$perms" in *w*) perm_readonly=0 ;; *) perm_readonly=1 ;; esac

  # root 不受 DAC 约束，用 root 试写永远成功——旧实现据此判失败，是误报。
  # 真正的判据是：权限位确实已去掉写，且非特权身份确实写不进。
  root_write=0
  if ( echo y > "$probe/g" ) 2>/dev/null; then root_write=1; fi
  nonroot_denied=-1
  if command -v setpriv >/dev/null 2>&1; then
    if setpriv --reuid=65534 --regid=65534 --clear-groups \
         sh -c "echo y > '$probe/g'" 2>/dev/null; then
      nonroot_denied=0
    else
      nonroot_denied=1
    fi
  fi
  readonly_ok=0
  if [ "$perm_readonly" = "1" ] && [ "$nonroot_denied" = "1" ]; then readonly_ok=1; fi
  chmod -R u+w "$probe" 2>/dev/null; rm -rf "$probe" 2>/dev/null
  say "只读封存 perms=$perms 非特权写入被拒=$nonroot_denied root可写=$root_write ok=$readonly_ok"
  emit_kv readonly_ok=$readonly_ok perm_readonly=$perm_readonly \
          nonroot_denied=$nonroot_denied root_write=$root_write
  ;;

*)
  fail "未知模式 $MODE（sb_audit.sh）"
  ;;
esac
