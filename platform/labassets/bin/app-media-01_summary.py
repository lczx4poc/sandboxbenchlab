#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""app-media-01_summary.py — 汇总 APP-MEDIA-01 的视频转码与图像处理耗时，按配置算 CV。

为什么要单独一个：APP-MEDIA-01 的产物不是 JSON。
    ffmpeg -benchmark 把耗时打在 stderr 的一行人类可读文本里：
        bench: utime=12.345s stime=0.678s rtime=12.900s
    median_cv.py 只认 JSON（整份或逐行），拿 .log 喂它必然「找不到字段」。
    之前第 5 步就是 `median_cv.py video-*.log --field rtime`，一次都取不到数。

口径（与判据一致，不放宽）：
    - 视频用 rtime（墙钟），不是 utime——判据问的是「处理这段素材要多久」。
    - 图像用 img_bench.py 写出的 ms。
    - 按配置分组算 CV，报**最差一组**：判据是「任一组超限即标注」，
      报平均会把最差那组洗掉。只有 1 份样本的配置报 cv_insufficient，
      不算达标——「这组算不出」和「这组很稳」不是一回事。
"""
from __future__ import annotations

import glob
import json
import os
import re
import statistics
import sys

RE_VIDEO = re.compile(r"video-c(\d+)-r(\d+)\.log$")
RE_IMG = re.compile(r"img-c(\d+)-r(\d+)\.json$")
RE_RTIME = re.compile(r"bench:.*?\brtime=\s*([0-9]+(?:\.[0-9]+)?)")


def _video_samples(d):
    out = {}
    for p in sorted(glob.glob(os.path.join(d, "video-c*-r*.log"))):
        m = RE_VIDEO.search(os.path.basename(p))
        if not m:
            continue
        try:
            text = open(p, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        hit = RE_RTIME.search(text)
        if not hit:
            # 没跑出 bench 行：不猜时长。记成缺样，由 insufficient 报出来。
            continue
        out.setdefault("c%s" % m.group(1), []).append(float(hit.group(1)))
    return out


def _img_samples(d):
    out = {}
    for p in sorted(glob.glob(os.path.join(d, "img-c*-r*.json"))):
        m = RE_IMG.search(os.path.basename(p))
        if not m:
            continue
        try:
            obj = json.load(open(p, encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        ms = obj.get("ms")
        if isinstance(ms, (int, float)):
            out.setdefault("c%s" % m.group(1), []).append(float(ms))
    return out


def _cv(vals):
    if len(vals) < 2:
        return None
    mean = statistics.mean(vals)
    if not mean:
        return None
    return round(statistics.pstdev(vals) / mean * 100.0, 2)


def main(argv):
    d = "."
    out = None
    i = 0
    while i < len(argv):
        if argv[i] == "--dir" and i + 1 < len(argv):
            d = argv[i + 1]; i += 2; continue
        if argv[i] == "--out" and i + 1 < len(argv):
            out = argv[i + 1]; i += 2; continue
        i += 1

    groups = []
    video, img = _video_samples(d), _img_samples(d)
    for kind, bucket, unit in (("video", video, "s"), ("image", img, "ms")):
        for cfg in sorted(bucket):
            vals = bucket[cfg]
            groups.append({"kind": kind, "config": cfg, "n": len(vals),
                           "median": round(statistics.median(vals), 3),
                           "cv_pct": _cv(vals), "unit": unit})

    if not groups:
        print("APP-MEDIA-01 汇总：%s 下没有可用的 video-*.log 或 img-*.json，"
              "无法汇总（不写 0，也不给空结论）" % d, file=sys.stderr)
        return 3

    lines = ["kind,config,n,median,cv_pct"]
    for g in groups:
        lines.append("%s,%s,%d,%.3f,%s" % (g["kind"], g["config"], g["n"], g["median"],
                                           "" if g["cv_pct"] is None else g["cv_pct"]))
    text = "\n".join(lines)
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("已写 %s（%d 组）" % (out, len(groups)), file=sys.stderr)
    print(text)

    cvs = [g["cv_pct"] for g in groups if g["cv_pct"] is not None]
    short = [g for g in groups if g["cv_pct"] is None]
    metrics = {}
    if cvs:
        metrics["cv_pct"] = max(cvs)
        metrics["cv_pct_max_group"] = max(cvs)
    metrics["groups_total"] = len(groups)
    metrics["groups_measured"] = len(cvs)

    # ---- 量化读数：视频与图片是两种单位（秒 / 毫秒），不能合成一个
    # 「处理耗时」。按 kind 分开给中位数，各取「最慢那个配置」——
    # 平均会把 4K 缩放这类重活摊平，而它恰恰是这项用例要看的边界。
    for kind in ("video", "image"):
        vals = [g["median"] for g in groups if g["kind"] == kind]
        if not vals:
            continue
        unit = "s" if kind == "video" else "ms"
        metrics["median_%s_%s" % (kind, unit)] = round(statistics.median(vals), 3)
        metrics["worst_%s_%s" % (kind, unit)] = round(max(vals), 3)
        metrics["fastest_%s_%s" % (kind, unit)] = round(min(vals), 3)
    if short:
        # 样本不足的组如实报数，不当成「很稳」计入结论。
        metrics["cv_insufficient"] = len(short)
        print("注意：%d 个配置样本不足 2 次（%s），其 CV 不可用、不计入结论"
              % (len(short), "、".join("%s:%s" % (g["kind"], g["config"]) for g in short[:6])),
              file=sys.stderr)
    if metrics:
        print("##METRICS##" + json.dumps(metrics, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
