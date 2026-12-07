#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""chart.py — 内联 SVG 分组柱状图，给对比报告和对比页共用。

为什么自己画而不引 Chart.js：对比报告是**单文件 HTML**，要能离线打开、能当附件
发给别人。挂 CDN 的图表库一断网就是一片空白，而空白会让读者以为「没有数据」，
比画得难看更糟。这里只吐 SVG 片段，浏览器和 Word/PDF 打印都能直接吃。

图例不画在 SVG 里，由外层 HTML 排——两边（报告与页面）样式不同，图例交给各自
的排版更好看，柱体本身则完全共用一份实现。
"""
from __future__ import annotations

import math
import re

W = 680
PAD_L, PAD_R, PAD_T, PAD_B = 58, 16, 16, 58
PLOT_H = 168

AXIS = "#e6eaef"
INK3 = "#6b7684"
INK2 = "#3d4653"
GRID_TXT = "#8b95a3"


def _x(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _compact(v, unit=""):
    """柱顶数值。

    这里刻意不用 16.8k 这种缩写：同一张图里两根柱常常只差几十个数（16,786 与
    16,791），缩成一样的三位数就等于把对比抹掉了。只有上百万才换成 M，
    其余一律带千分位——柱宽放得下六个字符。
    """
    if unit == "%":
        return "%.1f%%" % v
    if unit == "ms":
        return ("%.1f" % v) if abs(v) < 100 else ("%.0f" % v)
    a = abs(v)
    if a >= 1e6:
        return "%.2fM" % (v / 1e6)
    if a >= 1e4:
        return "{:,.0f}".format(v)
    if a >= 1e3:
        return "{:,.0f}".format(v)
    if a >= 100:
        return "%.0f" % v
    if a >= 10:
        return "%.1f" % v
    if a >= 1:
        return "%.2f" % v
    return "%.3f" % v


def _nice(vmax):
    """把上限凑成 4 格左右的好读数：16791 → 上限 20000、步长 5000。"""
    if vmax <= 0:
        return 1.0, 1.0
    target = vmax * 1.12 / 4.0
    mag = 10.0 ** math.floor(math.log10(target))
    for c in (1, 2, 2.5, 3, 4, 5, 6, 8, 10):
        step = c * mag
        if step >= target:
            break
    ymax = step * math.ceil(vmax * 1.12 / step)
    return step, ymax


def _axis_label(v, step):
    if step >= 1000:
        s = v / 1000.0
        return ("%.0fk" % s) if abs(s - round(s)) < 0.05 else ("%.1fk" % s)
    if step >= 1:
        return "%.0f" % v
    return "%.1f" % v


def grouped(spec):
    """spec: {cats:[{label, values:[num|None]}], series:[{label,color}], unit, dir}

    返回 SVG 字符串；没有可用数值时返回空串，调用方据此跳过整张图。
    """
    cats = spec.get("cats") or []
    series = spec.get("series") or []
    if not cats or not series:
        return ""
    vals = [v for c in cats for v in (c.get("values") or [])
            if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if not vals:
        return ""

    unit = spec.get("unit") or ""
    step, ymax = _nice(max(vals))
    ncat, nser = len(cats), len(series)
    H = PAD_T + PLOT_H + PAD_B
    y1 = PAD_T + PLOT_H
    gw = (W - PAD_L - PAD_R) / float(ncat)
    gap = 4.0
    bw = min(44.0, max(7.0, (gw * 0.66 - gap * (nser - 1)) / nser))

    out = ['<svg viewBox="0 0 %d %d" width="100%%" style="max-width:%dpx;display:block" '
           'role="img" xmlns="http://www.w3.org/2000/svg">' % (W, H, W)]

    # 横向网格 + 纵轴刻度
    t = 0.0
    while t <= ymax + 1e-9:
        y = y1 - (t / ymax) * PLOT_H
        out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
                   'stroke-width="%s"/>' % (PAD_L, y, W - PAD_R, y, AXIS,
                                            "1" if t else "1.4"))
        out.append('<text x="%.1f" y="%.1f" fill="%s" font-size="10" text-anchor="end" '
                   'font-family="-apple-system,Segoe UI,Microsoft YaHei,sans-serif">%s</text>'
                   % (PAD_L - 8, y + 3.5, GRID_TXT, _x(_axis_label(t, step))))
        t += step

    show_val = bw >= 24
    for i, cat in enumerate(cats):
        cx = PAD_L + gw * (i + 0.5)
        total = nser * bw + gap * (nser - 1)
        x0 = cx - total / 2.0
        for si, ser in enumerate(series):
            v = cat.get("values")[si] if si < len(cat.get("values") or []) else None
            x = x0 + si * (bw + gap)
            title = "%s · %s" % (cat.get("label"), ser.get("label"))
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                # 缺测：画一条虚线空位，和「0」区分开。只画 3px 细线的话，
                # 读者会把它当成贴着轴的小值，等于把「没跑」误读成「很差」。
                out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="11" rx="1.5" '
                           'fill="#f4f6f9" stroke="#c9d1da" stroke-width="1" '
                           'stroke-dasharray="3 2"><title>%s：该来源未跑这条用例</title></rect>'
                           % (x, y1 - 11, bw, _x(title)))
                if bw >= 14:
                    out.append('<text x="%.1f" y="%.1f" fill="#b3bbc6" font-size="9" '
                               'text-anchor="middle" font-family="-apple-system,Segoe UI,'
                               'Microsoft YaHei,sans-serif">缺</text>'
                               % (x + bw / 2.0, y1 - 15))
                continue
            h = (v / ymax) * PLOT_H if ymax else 0
            h = max(h, 0.8)
            out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="1.5" '
                       'fill="%s"><title>%s：%s%s</title></rect>'
                       % (x, y1 - h, bw, h, ser.get("color") or "#2f7d5f",
                          _x(title), _compact(v, unit),
                          (" " + unit) if unit else ""))
            if show_val:
                out.append('<text x="%.1f" y="%.1f" fill="%s" font-size="9.5" '
                           'font-weight="600" text-anchor="middle" '
                           'font-family="-apple-system,Segoe UI,Microsoft YaHei,sans-serif">%s</text>'
                           % (x + bw / 2.0, y1 - h - 5, INK2, _x(_compact(v, unit))))

        # 来源名常常是「设备名（运行编号）」，一刀切成 cephnode（1418… 就把
        # 两台机器切成了同一个名字。括号里的编号换行小字，主名和编号都留全。
        # 设备标识现在是「主机名（描述）」，同机两轮再在描述后接「· 1201-0415」，
        # 所以第二行可能是描述、第三行是轮次，三段都保留。
        full = str(cat.get("label") or "")
        mm = re.match(r"^(.*?)（(.+)）$", full)
        main, tail = (mm.group(1), mm.group(2)) if mm else (full, "")
        stamp = ""
        if " · " in tail:
            tail, stamp = tail.rsplit(" · ", 1)
        if len(main) > 13:
            main = main[:12] + "…"
        if len(tail) > 13:
            tail = tail[:12] + "…"
        if tail or stamp:
            if tail:
                out.append('<text x="%.1f" y="%.1f" fill="%s" font-size="10.5" text-anchor="middle" '
                           'font-family="-apple-system,Segoe UI,Microsoft YaHei,sans-serif">%s</text>'
                           % (cx, y1 + 16, INK3, _x(main)))
                out.append('<text x="%.1f" y="%.1f" fill="%s" font-size="9.5" text-anchor="middle" '
                           'font-family="-apple-system,Segoe UI,Microsoft YaHei,sans-serif">%s</text>'
                           % (cx, y1 + 29, GRID_TXT, _x(tail)))
                if stamp:
                    out.append('<text x="%.1f" y="%.1f" fill="%s" font-size="9" text-anchor="middle" '
                               'font-family="-apple-system,Segoe UI,Microsoft YaHei,sans-serif">%s</text>'
                               % (cx, y1 + 40, GRID_TXT, _x(stamp)))
            else:
                # 只有轮次没有描述：主机名一行，轮次一行
                out.append('<text x="%.1f" y="%.1f" fill="%s" font-size="10.5" text-anchor="middle" '
                           'font-family="-apple-system,Segoe UI,Microsoft YaHei,sans-serif">%s</text>'
                           % (cx, y1 + 16, INK3, _x(main)))
                out.append('<text x="%.1f" y="%.1f" fill="%s" font-size="9.5" text-anchor="middle" '
                           'font-family="-apple-system,Segoe UI,Microsoft YaHei,sans-serif">%s</text>'
                           % (cx, y1 + 29, GRID_TXT, _x(stamp)))
        else:
            rotate = gw < len(main) * 7.4
            if rotate:
                out.append('<text x="%.1f" y="%.1f" fill="%s" font-size="10.5" text-anchor="end" '
                           'font-family="-apple-system,Segoe UI,Microsoft YaHei,sans-serif" '
                           'transform="rotate(-22 %.1f %.1f)">%s</text>'
                           % (cx + 4, y1 + 16, INK3, cx + 4, y1 + 16, _x(main)))
            else:
                out.append('<text x="%.1f" y="%.1f" fill="%s" font-size="10.5" text-anchor="middle" '
                           'font-family="-apple-system,Segoe UI,Microsoft YaHei,sans-serif">%s</text>'
                           % (cx, y1 + 16, INK3, _x(main)))

    out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#c9d1da" stroke-width="1"/>'
               % (PAD_L, y1, W - PAD_R, y1))
    out.append("</svg>")
    return "".join(out)
