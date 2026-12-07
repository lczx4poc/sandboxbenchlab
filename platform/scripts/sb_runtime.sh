#!/usr/bin/env bash
# sb_runtime.sh <mode>  A03 运行时栈资格 / B09 多语言兼容
source "$(dirname "$0")/_lib.sh"
MODE=${1:-stacks}

case "$MODE" in

stacks)
  step "运行时栈资格：本地可用的容器运行时"
  ok=0; detail=""
  if [ -n "$RT" ]; then
    if $RT run --rm "$IMG" sh -c 'exit 0' >/dev/null 2>&1; then
      ok=$((ok+1)); detail="$detail $RT:ok"
      $RT --version > "$WORK/runtime-version.txt" 2>/dev/null || true
    else
      detail="$detail $RT:fail"
    fi
  fi
  if command -v ctr >/dev/null 2>&1; then
    if ctr version >/dev/null 2>&1; then ok=$((ok+1)); detail="$detail ctr:ok"; else detail="$detail ctr:fail"; fi
  else
    detail="$detail ctr:absent"
  fi
  for k in kata-runtime firecracker; do
    if command -v "$k" >/dev/null 2>&1; then
      detail="$detail $k:present"
    else
      detail="$detail $k:absent"
    fi
  done
  kvm=0; [ -e /dev/kvm ] && kvm=1
  say "可用运行时栈 $ok 个；$detail"
  emit_kv stacks_ok=$ok detail="$detail" kvm=$kvm
  ;;

languages)
  step "多语言兼容：镜像内各语言运行时是否可用"
  need_img
  ok=0
  fails=""
  run_lang(){
    local name=$1; shift
    if $RT run --rm -v "$WORK:/w:z" "$IMG" sh -c "$1" > "$WORK/lang-$name.log" 2>&1; then
      ok=$((ok+1)); say "$name ok"
    else
      fails="$fails $name"
      # 日志里通常是 "python3: not found" 这类，直接带出来，省得再去翻文件
      local why; why=$(grep -iE 'not found|error|denied' "$WORK/lang-$name.log" 2>/dev/null | head -1)
      say "$name 失败：${why:-$(tail -1 "$WORK/lang-$name.log" 2>/dev/null)}"
    fi
  }
  echo 'print("hello")' > "$WORK/a.py"
  run_lang python 'python3 /w/a.py'
  printf 'public class H{public static void main(String[] a){System.out.println(1);}}' > "$WORK/H.java"
  run_lang java 'cd /w && (javac H.java && java H)'
  echo 'console.log(1)' > "$WORK/a.js"
  run_lang node 'node /w/a.js'
  echo 'int main(){return 0;}' > "$WORK/c.c"
  run_lang gcc 'gcc -o /tmp/c /w/c.c && /tmp/c'
  say "可用语言栈 $ok；失败：$fails"
  emit_kv ok_langs=$ok failed="$fails"
  ;;

*)
  fail "未知模式 $MODE（sb_runtime.sh）"
  ;;
esac
