#!/usr/bin/env bash
# sb_fs.sh <mode>  B03 rootfs / B12 大对象 / E03 写满
source "$(dirname "$0")/_lib.sh"
MODE=${1:-rootfs}
ARG=${2:-8}

case "$MODE" in

rootfs)
  need_img
  step "只读根文件系统：mount --read-only 下写根目录应被拒；卷写入应持久"
  $RT run --rm --read-only "$IMG" bash -c 'touch /blocked 2>/dev/null' >/dev/null 2>&1
  rc_ro=$?
  # 注意：必须紧接着取退出码。写成「ro_denied=0; [ $? -ne 0 ]」时，
  # $? 已经是赋值语句自己的 0，判据会永远判失败。
  ro_denied=0; [ "$rc_ro" -ne 0 ] && ro_denied=1
  $RT volume create vvol >/dev/null 2>&1 || true
  $RT run --rm -v vvol:/data "$IMG" bash -c 'echo persist > /data/x' >/dev/null 2>&1
  got=$($RT run --rm -v vvol:/data "$IMG" cat /data/x 2>/dev/null || echo "")
  volume_persist=0; [ "$got" = "persist" ] && volume_persist=1
  $RT volume rm -f vvol >/dev/null 2>&1 || true
  [ -n "$got" ] || say "卷读写未取到内容（可能卷或容器不可用）"
  say "   只读根写入 rc=$rc_ro → 拒绝 $ro_denied    卷回读内容 '$got' → 持久 $volume_persist"
  say "ro_denied=$ro_denied volume_persist=$volume_persist"
  emit_kv ro_denied=$ro_denied volume_persist=$volume_persist read_only_rc=$rc_ro
  ;;

bigobj)
  need_img
  size=${ARG:-8}
  step "大对象写入：容器内 dd 写 ${size} GiB 到卷，核对实际字节数与耗时"
  $RT volume create vbig >/dev/null 2>&1 || true
  t0=$(date +%s)
  $RT run --rm -v vbig:/data "$IMG" bash -c "dd if=/dev/zero of=/data/big bs=1M count=$((size*1024)) 2>/dev/null && ls -l /data/big | awk '{print \$5}'" > "$WORK/bigfile.txt" 2>&1
  rc=$?
  bytes=$(tail -1 "$WORK/bigfile.txt" | tr -d ' ')
  # dd 失败时末行会是错误文本，直接拿去比大小会让 [ -gt ] 报语法错
  case "$bytes" in ''|*[!0-9]*) bytes=0 ;; esac
  secs=$(( $(date +%s) - t0 ))
  if [ "$rc" -ne 0 ] || [ "${bytes:-0}" -le 0 ]; then
    $RT volume rm -f vbig >/dev/null 2>&1 || true
    fail "大对象写入失败（rc=$rc，末行：$(tail -1 "$WORK/bigfile.txt")）" bytes=0
  fi
  bigfile_ok=1
  # 长任务取消
  $RT run -d --name vcancel -v vbig:/data "$IMG" bash -c 'sleep 7200' >/dev/null 2>&1
  sleep 2
  $RT rm -f vcancel >/dev/null 2>&1
  left=$($RT ps -aq --filter 'name=vcancel' 2>/dev/null | wc -l)
  cancel_released=0; [ "$left" -eq 0 ] && cancel_released=1
  avail0=$(df -Pk /var/tmp 2>/dev/null | awk 'NR==2{print int($4/1048576)}' || echo 0)
  $RT volume rm -f vbig >/dev/null 2>&1 || true
  sleep 1
  avail1=$(df -Pk /var/tmp 2>/dev/null | awk 'NR==2{print int($4/1048576)}' || echo 0)
  say "   写入 $((bytes/1048576)) MiB 用时 ${secs}s，rc=$rc"
  say "   长任务取消：sleep 7200 容器删除后残留 $left 个；卷删除后 /var/tmp 可用 $avail0 → $avail1 GiB"
  say "bigfile ${bytes:-0} bytes in ${secs}s rc=$rc；取消后残留 $left；卷释放 $avail0→$avail1 GiB"
  emit_kv bigfile_ok=$bigfile_ok bytes="${bytes:-0}" seconds=$secs cancel_released=$cancel_released \
          avail_before_gib=$avail0 avail_after_gib=$avail1
  ;;

full)
  need_img
  step "写满：容器内 64 MiB tmpfs 写入 200 MiB，应返回 ENOSPC 且不影响宿主"
  # 只留 tail -2 会把 dd 的 "No space left on device" 那行裁掉，
  # 判据就永远读不到 ENOSPC。这里保留完整输出，只用末两行做日志摘要。
  out=$($RT run --rm --tmpfs /data:size=64m "$IMG" bash -c 'dd if=/dev/zero of=/data/f bs=1M count=200' 2>&1)
  printf '%s\n' "$out" > "$WORK/fill.log"
  [ -n "$out" ] || fail "写满测试未产出任何输出（容器未启动或 tmpfs 挂载失败）"
  echo_key 'No space|records out|copied' "$out" 3
  enospc=0
  printf '%s' "$out" | grep -qi "No space left" && enospc=1
  host_ok=1
  dd if=/dev/zero of=/var/tmp/hostprobe bs=1M count=8 2>/dev/null && rm -f /var/tmp/hostprobe || host_ok=0
  say "enospc=$enospc host_ok=$host_ok"
  emit_kv enospc=$enospc host_ok=$host_ok fill_tail="$(printf '%s' "$out" | tail -1)"
  ;;

*)
  fail "未知模式 $MODE（sb_fs.sh）"
  ;;
esac
