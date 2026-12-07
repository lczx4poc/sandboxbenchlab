#!/usr/bin/env bash
# sb_net.sh <mode>  B05 网络能力 / E08 网络故障
source "$(dirname "$0")/_lib.sh"
MODE=${1:-conn}

# 取 HTTP 状态码。curl 连接失败时 -w 仍会打印 000，
# 若外面再跟 `|| echo 000` 就会变成 "000000"，判据比较时永远不相等。
http_code(){
  local c
  c=$(timeout "${2:-4}" curl -s -o /dev/null -w '%{http_code}' "$1" 2>/dev/null)
  case "$c" in ''|*[!0-9]*) c=000 ;; esac
  printf '%s' "$c"
}

case "$MODE" in

conn)
  need_img
  step "沙箱内访问公网（mirrors.aliyun.com）"
  code=$($RT run --rm "$IMG" bash -c '
    c=$(timeout 6 curl -s -o /dev/null -w "%{http_code}" http://mirrors.aliyun.com/ 2>/dev/null)
    case "$c" in ""|*[!0-9]*) c=000 ;; esac
    echo "$c"')
  egress=0; [ "$code" != "000" ] && egress=1
  say "   HTTP $code → 出网 $egress"
  step "沙箱内 DNS 解析"
  dns=$($RT run --rm "$IMG" bash -c 'getent hosts mirrors.aliyun.com >/dev/null 2>&1 && echo 1 || echo 0')
  say "   getent hosts mirrors.aliyun.com → $dns"
  step "端口映射：宿主 18080 → 容器 8080"
  $RT run -d --rm --name vweb -p 18080:8080 "$IMG" bash -c 'python3 -m http.server 8080' >/dev/null 2>&1
  sleep 3
  if [ -z "$($RT ps -q --filter 'name=vweb' 2>/dev/null)" ]; then
    $RT rm -f vweb >/dev/null 2>&1
    fail "端口映射测试的服务容器未启动（-p 18080:8080），无法判定 host→容器 通路"
  fi
  pcode=$(http_code http://127.0.0.1:18080/ 4)
  port_map=0; [ "$pcode" = "200" ] && port_map=1
  say "   宿主侧 curl 127.0.0.1:18080 → HTTP $pcode → 映射 $port_map"
  $RT rm -f vweb >/dev/null 2>&1
  # 东西向隔离：同网络可达是「测量本身有效」的前提，跨网络才要求不可达。
  # 旧版把两个容器放进同一个网络再要求互不可达 —— podman 共享网络下必然可达，
  # 那条判据只在「容器里没 curl、探测恒 000」时才会通过，是假 PASS。
  # 按 IP 而不是按名字测：跨网络本来就不解析对方名字，拿名字测只能证明 DNS 不通。
  step "东西向：vnet-a 内互访，vnet-b 跨网络访问"
  $RT network create vnet-a >/dev/null 2>&1 || true
  $RT network create vnet-b >/dev/null 2>&1 || true
  $RT run -d --rm --name vna --network vnet-a "$IMG" bash -c 'python3 -m http.server 8080' >/dev/null 2>&1
  sleep 3
  if [ -z "$($RT ps -q --filter 'name=vna' 2>/dev/null)" ]; then
    $RT rm -f vna >/dev/null 2>&1; $RT network rm vnet-a vnet-b >/dev/null 2>&1
    fail "东西向测试的服务容器 vna 未启动，无法判定跨沙箱连通性"
  fi
  vaip=$($RT inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' vna 2>/dev/null)
  if [ -z "$vaip" ]; then
    $RT rm -f vna >/dev/null 2>&1; $RT network rm vnet-a vnet-b >/dev/null 2>&1
    fail "取不到 vna 的容器 IP，无法按 IP 判定跨网络可达性"
  fi
  say "   目标容器 vna 在 vnet-a，IP $vaip"
  c_same=$($RT run --rm --network vnet-a -e TARGET="$vaip" "$IMG" bash -c '
    c=$(timeout 3 curl -s -o /dev/null -w "%{http_code}" "http://$TARGET:8080/" 2>/dev/null)
    case "$c" in ""|*[!0-9]*) c=000 ;; esac
    echo "$c"')
  c_cross=$($RT run --rm --network vnet-b -e TARGET="$vaip" "$IMG" bash -c '
    c=$(timeout 3 curl -s -o /dev/null -w "%{http_code}" "http://$TARGET:8080/" 2>/dev/null)
    case "$c" in ""|*[!0-9]*) c=000 ;; esac
    echo "$c"')
  cross_same=0; [ "$c_same" = "200" ] && cross_same=1
  cross_deny=1; [ "$c_cross" = "200" ] && cross_deny=0
  say "   同网络 vnet-a → $c_same    跨网络 vnet-b → $c_cross"
  net_reason=""
  [ "$cross_same" = "0" ] && net_reason="同网络也不可达（$c_same），测量本身不成立，跨网络结论不可信"
  $RT rm -f vna >/dev/null 2>&1
  $RT network rm vnet-a vnet-b >/dev/null 2>&1 || true
  say "egress=$egress($code) dns=$dns port_map=$port_map($pcode) same_net=$cross_same($c_same) cross_net=$c_cross"
  emit_kv egress=$egress egress_code="$code" dns=$dns port_map=$port_map port_code="$pcode" \
          cross_same=$cross_same cross_deny=$cross_deny cross_code="$c_cross" net_reason="$net_reason"
  ;;

fault)
  need_img
  # 先分清三种情况：镜像没工具 / 内核没模块 / 注入真的失败。
  # 前两种是环境缺口，写成"分区注入失败"会误导成被测平台的缺陷。
  step "容器内注入 tc netem loss 20%"
  netem_out=$($RT run --rm --cap-add=NET_ADMIN "$IMG" bash -c '
    command -v tc >/dev/null 2>&1 || { echo MISSING_TC; exit 0; }
    tc qdisc add dev eth0 root netem loss 20% 2>/tmp/tc.err && echo 1 || { echo "FAILED $(tail -1 /tmp/tc.err)"; exit 0; }' 2>&1)
  netem=0; netem_reason=""
  case "$netem_out" in
    1) netem=1 ;;
    MISSING_TC) netem_reason="容器内缺 tc（iproute-tc 未装），丢包注入不可用" ;;
    *) netem_reason="tc netem 不可用：${netem_out#FAILED }（多为内核缺 sch_netem，需 kernel-modules-extra）" ;;
  esac
  say "   netem 可用=$netem"
  # 分区：容器内加黑洞路由（只需 NET_ADMIN + iproute，比 iptables 依赖少），
  # 验证不可达，再撤销验证恢复。
  #
  # 目标地址不写死任何 IP。默认用 example.com —— 这是 RFC 2606 保留给文档与示例的
  # 域名，长期稳定、有 HTTP 服务，比写一个具体 IP 更适合作为对照组。需要换目标
  # 时用 SB_NET_TARGET 传入任意域名即可。
  # 黑洞要加 /32，得先知道域名解析到哪个地址，curl 的 %{remote_ip} 顺手就给了；
  # 全程强制 IPv4，否则 AAAA 记录会让 v4 黑洞形同虚设。
  step "容器内加黑洞路由（对测试域名解析出的地址），验证不可达后撤销并复测"
  part_out=$($RT run --rm --cap-add=NET_ADMIN -e SB_NET_TARGET="${SB_NET_TARGET:-}" "$IMG" bash -c '
    T="${SB_NET_TARGET:-example.com}"
    read_a=$(curl -4 -s -o /dev/null -m 6 -w "%{http_code} %{remote_ip}" "http://$T/" 2>/dev/null)
    A=${read_a%% *}
    IP=${read_a##* }
    case "$A" in ""|*[!0-9]*) A=000 ;; esac
    IP=$(echo "$IP" | tr -d " ")
    [ -z "$IP" ] && { echo "NO_EGRESS 解析不到 $T"; exit 0; }
    if command -v ip >/dev/null 2>&1; then
      if ! ip route add blackhole "$IP/32" 2>/tmp/ip.err; then
        echo "INJECT_FAILED $(tail -1 /tmp/ip.err)"; exit 0
      fi
    elif command -v iptables >/dev/null 2>&1; then
      iptables -A OUTPUT -d "$IP" -j DROP 2>/dev/null || { echo "INJECT_FAILED iptables 规则添加失败"; exit 0; }
    else
      echo NO_TOOL; exit 0
    fi
    B=$(curl -4 -s -o /dev/null -m 4 -w "%{http_code}" "http://$T/" 2>/dev/null)
    case "$B" in ""|*[!0-9]*) B=000 ;; esac
    if command -v ip >/dev/null 2>&1; then
      ip route del blackhole "$IP/32" 2>/dev/null || true
    elif command -v iptables >/dev/null 2>&1; then
      iptables -D OUTPUT -d "$IP" -j DROP 2>/dev/null || true
    fi
    A2=$(curl -4 -s -o /dev/null -m 6 -w "%{http_code}" "http://$T/" 2>/dev/null)
    case "$A2" in ""|*[!0-9]*) A2=000 ;; esac
    # 注入前本就不通，证明不了任何事
    if [ "$A" = "000" ]; then echo "NO_EGRESS 注入前 ${T} 即不可达（A=$A）"; exit 0; fi
    if [ "$B" != "000" ]; then echo "NOT_BLOCKED $B"; exit 0; fi
    # 黑洞生效了，撤销后还得能回来，否则只是断网不是隔离
    if [ "$A2" = "000" ]; then echo "NOT_RECOVERED $A2"; exit 0; fi
    echo 1' 2>&1)
  part=0; part_reason=""
  case "$part_out" in
    1) part=1 ;;
    NO_TOOL) part_reason="镜像内既无 ip 也无 iptables，无法注入分区故障" ;;
    NO_EGRESS*) part_reason="对照组不可达：${part_out#NO_EGRESS }" ;;
    INJECT_FAILED*) part_reason="注入失败：${part_out#INJECT_FAILED }" ;;
    NOT_BLOCKED*) part_reason="注入后仍可访问（HTTP ${part_out#NOT_BLOCKED }），黑洞路由未生效" ;;
    NOT_RECOVERED*) part_reason="撤销后仍不可达（HTTP ${part_out#NOT_RECOVERED }），只能证明阻断、无法证明恢复" ;;
    *) part_reason="未预期输出：${part_out}" ;;
  esac
  say "netem=$netem${netem_reason:+（$netem_reason）} partition=$part${part_reason:+（$part_reason）}"
  emit_kv netem_available=$netem partition_ok=$part recover_ok=$part \
          netem_reason="${netem_reason}" partition_reason="${part_reason}"
  ;;

*)
  fail "未知模式 $MODE（sb_net.sh）"
  ;;
esac
