#!/bin/sh
# kafka_setup.sh — 装 Kafka 单机（KRaft 之前的 ZK 模式，3.9.x 是最后一个带
# zookeeper.properties 的版本）到 /opt/sandboxbenchlab/bench/kafka。
#
# 两个细节：
#   1) 分发只从 archive.apache.org 取。downloads.apache.org 只留当前版本，
#      3.9.1 在那里已经是 404，脚本写死后者会在半年后全部失败。
#   2) probe 的 kafka 能力判据是「PATH 上有 kafka-topics.sh」，而它躺在
#      /opt/sandboxbenchlab/bench/kafka/bin 里。这里给一个 /usr/local/bin 的软链，
#      让「装没装」这件事在 PATH 上可见，不用改 probe 去猜目录。
#
# 装不上不中断：没网时 DB-MQ-01 本来就该判 BLOCKED。
set -u

VER="${KAFKA_VER:-3.9.1}"
SCALA="${KAFKA_SCALA:-2.13}"
HOME_DIR=/opt/sandboxbenchlab/bench/kafka
NAME="kafka_${SCALA}-${VER}"

if [ -x "$HOME_DIR/bin/kafka-server-start.sh" ]; then
    echo "Kafka 已在 $HOME_DIR"
else
    mkdir -p /opt/sandboxbenchlab/bench /opt/sandboxbenchlab/build
    tgz="/opt/sandboxbenchlab/build/${NAME}.tgz"
    ok=0
    for base in https://archive.apache.org/dist/kafka https://downloads.apache.org/kafka; do
        if curl -fsSL -m 180 -o "$tgz" "$base/$VER/${NAME}.tgz"; then ok=1; break; fi
    done
    if [ "$ok" = "1" ]; then
        rm -rf "$HOME_DIR" /opt/sandboxbenchlab/build/"$NAME"
        if tar -xzf "$tgz" -C /opt/sandboxbenchlab/build; then
            mv /opt/sandboxbenchlab/build/"$NAME" "$HOME_DIR"
            echo "已解包到 $HOME_DIR"
        fi
        rm -f "$tgz"
    else
        echo "下载失败：kafka $VER"
    fi
fi

# 数据目录放在 bench 下，不用 /tmp：/tmp 重启即清，长测中途丢日志会看不出
# 是注入的故障还是 tmp 被清。
for f in server zookeeper; do
    p="$HOME_DIR/config/$f.properties"
    [ -f "$p" ] || continue
    sed -i -e "s#^log.dirs=.*#log.dirs=$HOME_DIR/data#" \
           -e "s#^dataDir=.*#dataDir=$HOME_DIR/zk#" "$p"
done
mkdir -p "$HOME_DIR/data" "$HOME_DIR/zk"

for b in kafka-topics.sh kafka-server-start.sh zookeeper-server-start.sh \
         kafka-producer-perf-test.sh kafka-consumer-perf-test.sh; do
    [ -x "$HOME_DIR/bin/$b" ] && ln -sf "$HOME_DIR/bin/$b" /usr/local/bin/"$b"
done

# Java：Kafka 3.9 在 Java 17 上跑得最好，Java 25 会踩反射限制。
# Ubuntu 装了多个 JDK 时把默认切到 17；RHEL 只有 11 就不动。
if [ -d /usr/lib/jvm/java-17-openjdk-amd64 ]; then
    update-alternatives --set java /usr/lib/jvm/java-17-openjdk-amd64/bin/java >/dev/null 2>&1 \
        && echo "java 默认切到 17"
fi

echo "现状：$(command -v kafka-topics.sh || echo 缺kafka) java=$(java -version 2>&1 | head -1)"
