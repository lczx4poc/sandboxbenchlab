#!/usr/bin/env bash
# APP-MEDIA-01 视频素材生成 —— 用 ffmpeg 内置的固定测试源，不用随机内容。
#
# 为什么不用真实素材随包带：10 秒 1080p 就是几 MB，24 段更不用提；
# 而且「换素材等于换条件」，随包带的那份一旦被现场替换，两次 CV 就不可比。
# 这里每次都用同一组 lavfi 参数生成，产物逐字节一致，素材指纹稳定。
#
# 判据不看画面内容，只看「处理这段素材要多久」，所以合成源不影响测试目标。
set -u
MEDIA=/opt/sandboxbenchlab/data/media
mkdir -p "$MEDIA"

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "缺 ffmpeg：APP-MEDIA-01 素材无法生成（装了 ffmpeg 再跑本脚本）" >&2
  exit 1
fi

gen() {
  local name="$1" size="$2" rate="$3" secs="$4" extra="${5:-}"
  local out="$MEDIA/$name"
  [ -s "$out" ] && { echo "已存在 $out"; return 0; }
  # shellcheck disable=SC2086
  ffmpeg -y -loglevel error \
    -f lavfi -i "testsrc2=size=$size:rate=$rate:duration=$secs" \
    -f lavfi -i "sine=frequency=440:sample_rate=48000:duration=$secs" \
    -c:v libx264 -preset ultrafast -crf 28 -pix_fmt yuv420p \
    -c:a aac -b:a 128k -shortest $extra "$out" || {
      echo "生成失败：$name" >&2; return 1; }
  echo "生成 $out"
}

gen clip-1080p.mp4 1920x1080 30 10
gen clip-720p.mp4  1280x720  30 10
gen clip-4k.mp4    3840x2160 30  6
# 运动型素材：画面变化更剧烈，压缩器工作负担与静态测试图不同
gen clip-motion.mp4 1920x1080 60 8 "-vf eq=contrast=1.4"

ls -l "$MEDIA"/clip-*.mp4
