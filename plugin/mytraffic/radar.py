# -*- coding: utf-8 -*-
"""雷达式地图：以**本机**为中心（默认 20 nm，可缩放 4~160 nm），同心圆 + 跑道线段 + 目标点/航向线/航班信息。

早期它是独立窗口；现在主界面把它嵌进「进离港时刻表」页的右栏
（``draw_embedded``），左边查班次、右边看雷达，同一个窗口完成。
本文件仍保留独立窗口的骨架以兼容旧调用，但 ``PI_MyCslTraffic`` 不再调用。

三个必须记住的约束（和面板一样）：
1. 每帧的 new_frame / begin / render / 鼠标事件都由 ``xp_imgui`` 的窗口回调负责，
   这里只在回调里用 ``get_window_draw_list()`` 画东西，**绝不能自己 new_frame**；
2. ImGui 默认字体只有 ASCII 字形，所以窗口里的字一律英文（跑道号、呼号、航线都是 ASCII）；
3. draw list 的坐标是**屏幕绝对坐标**（和 ``get_cursor_screen_pos()`` 同一套），
   所以要先把"内容区左上角 + 可用宽高"算出来，再自己摆圆心。

画布内容是纯投影计算，和 X-Plane 无关：``project`` / ``to_screen`` / ``ring_list`` /
``runway_segments`` 都能离线断言（见 ``tools/check_radar.py``）。
"""
from __future__ import annotations

import math

from .traffic import ground_label

NM_M = 1852.0
LAT_M = 110540.0            # 1 度纬度多少米（够用：半径 65 km 内误差 < 0.5%）
LON_M = 111320.0            # 1 度经度在赤道上的米数，要乘 cos(lat)

# 目标配色：地面黄、进近青、离场绿、飞越灰
COL_GATE = (1.00, 0.82, 0.30, 1.0)
COL_APP = (0.45, 0.88, 1.00, 1.0)
COL_DEP = (0.50, 1.00, 0.55, 1.0)
COL_OVF = (0.78, 0.78, 0.78, 1.0)
COL_RING = (0.30, 0.55, 0.45, 1.0)
COL_RING_OUT = (0.45, 0.80, 0.65, 1.0)
COL_TICK = (0.35, 0.60, 0.50, 1.0)
COL_CROSS = (0.22, 0.40, 0.34, 1.0)
COL_RWY = (0.95, 0.95, 0.95, 1.0)
COL_LABEL = (0.85, 0.92, 0.95, 1.0)
COL_DIM = (0.55, 0.68, 0.72, 1.0)
COL_BG = (0.03, 0.07, 0.06, 1.0)
COL_SELF = (1.00, 1.00, 1.00, 1.0)

STATE_TXT = {"approach": "APP", "departure": "DEP", "gate": "GND", "overfly": "OVF"}


# ---------------------------------------------------------------- 纯计算
def project(lat, lon, clat, clon):
    """经纬度差 → 以圆心为原点的局部平面坐标（米，x 向东、y 向北）。

    35 nm（65 km）量级用等距圆柱近似完全够：把经度乘上 cos(纬度) 即可，
    误差在这个半径内小于半公里级的百分位，雷达上肉眼看不见。
    """
    dy = (float(lat) - float(clat)) * LAT_M
    dx = (float(lon) - float(clon)) * LON_M * math.cos(math.radians(float(clat)))
    return dx, dy


def m_per_px(radius_nm, side_px):
    """半径（nm）铺满 side_px/2 个像素时，一个像素多少米。"""
    half = max(1.0, float(side_px) / 2.0)
    return float(radius_nm) * NM_M / half


def to_screen(x_m, y_m, cx, cy, scale):
    """局部平面坐标（米）→ 屏幕像素（y 轴翻转：屏幕上北在上）。"""
    return cx + x_m / scale, cy - y_m / scale


def ring_list(radius_nm, every_nm):
    """同心圆半径列表（nm）：每 every_nm 一圈，最后一圈正好是 radius_nm。"""
    radius_nm = float(radius_nm)
    every_nm = max(0.5, float(every_nm))
    out = []
    r = every_nm
    while r < radius_nm - 1e-9:
        out.append(r)
        r += every_nm
    out.append(radius_nm)
    return out


# 缩放能到哪些档、圈距怎么跟着变：都是纯数值，离线可断言
ZOOM_STEP = 1.35                       # 滚轮/按钮按这个倍率就近落到下面的整数档
RADIUS_LEVELS = (4.0, 5.0, 8.0, 10.0, 15.0, 20.0, 25.0, 35.0, 50.0, 70.0, 100.0, 160.0)
ZOOM_MIN_NM = RADIUS_LEVELS[0]         # 再小就贴脸了，跑道会挡住整块屏
ZOOM_MAX_NM = RADIUS_LEVELS[-1]        # 再大画布上全是圈，没意义


def snap_radius(radius_nm):
    """缩放后落到最接近的预设半径，避免出现 25.9、19.2 这种怪数字。"""
    r = max(ZOOM_MIN_NM, min(ZOOM_MAX_NM, float(radius_nm)))
    return min(RADIUS_LEVELS, key=lambda v: abs(v - r))


def ring_step(radius_nm, want_nm=5.0):
    """按当前半径挑圈距，让圈数稳定在 5~9 圈。

    半径 35 nm 时用配置里的 5 nm（正好 7 圈）；缩到 12 nm 还画 5 nm 一圈就只剩两圈，
    看着不像雷达，所以自动降到 2 nm；放到 120 nm 则升到 20 nm。
    优先选能整除半径的圈距（15 nm → 2.5 nm，外圈正好落在 15），
    实在找不到整除的再退回旧规则，避免外圈出现 14/15 这种半截刻度。
    """
    radius_nm = float(radius_nm)
    # 第一轮：同时满足 5~9 圈且能整除半径
    for cand in (0.5, 1.0, 2.0, 2.5, 5.0, 10.0, 20.0, 25.0, 50.0):
        n = radius_nm / cand
        if 4.5 <= n <= 9.5 and abs(n - round(n)) < 1e-6:
            return cand
    # 第二轮：任意半径的保底规则
    for cand in (0.5, 1.0, 2.0, 2.5, 5.0, 10.0, 20.0, 25.0, 50.0):
        n = radius_nm / cand
        if 4.5 <= n <= 9.5:
            return cand
    return max(0.5, float(want_nm))


def runway_segments(block):
    """跑道表里某个机场 → [(名字, (lat1,lon1), (lat2,lon2)), ...]。

    数据来自 ``data/runways.json``（apt.dat 抽出），每条跑道带两个端点的经纬度，
    所以雷达上直接连两点就是跑道线段，不需要按航向和长度再推。
    """
    out = []
    for rwy in (block or {}).get("runways") or []:
        ends = rwy.get("ends") or []
        if len(ends) < 2:
            continue
        a, b = ends[0], ends[1]
        try:
            out.append((str(a.get("name") or ""),
                        (float(a["lat"]), float(a["lon"])),
                        (float(b["lat"]), float(b["lon"]))))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def blip_lines(item, show_route=True):
    """一个目标的标注文字（最多三行，ASCII）。

    1) 呼号；2) 地面写 ``GND 机型``，空中写 ``APP/DEP/OVF + 高度``（取整到 100 ft）；
    3) 航线（可选）。
    """
    cs = str(item.get("callsign") or "?")
    state = str(item.get("state") or "")
    tag = STATE_TXT.get(state, "---")
    ac_type = str(item.get("type") or "")
    if item.get("on_ground"):
        tag = ground_label(item)
        l2 = ("%s  %s" % (tag, ac_type)).rstrip() if ac_type else tag
    else:
        alt = int(round(float(item.get("alt_ft") or 0.0) / 100.0)) * 100
        l2 = "%s  %d" % (tag, alt)
    lines = [cs, l2]
    route = str(item.get("route") or "")
    if show_route and route:
        lines.append(route)
    return lines


def in_range(x_m, y_m, radius_m):
    return (x_m * x_m + y_m * y_m) <= (radius_m * radius_m)


class Radar(object):
    """一个可缩放的方形雷达画布（本机为中心，正北朝上）。"""

    def __init__(self, log=print, radius_nm=20.0, ring_nm=5.0,
                 heading_line=True, show_route=True, max_labels=20):
        self.log = log
        self.ig = None
        self.xp = None
        self.xp_imgui = None
        self.ok = False
        self.can_window = False
        self.win = None
        self.visible = False
        self.radius_nm = float(radius_nm)
        self.base_nm = float(radius_nm)       # 配置里的基准半径，「复位」回到这里
        self.ring_nm = float(ring_nm)
        self.heading_line = bool(heading_line)
        self.show_route = bool(show_route)
        self.max_labels = int(max_labels)
        self._geom = (480, 760, 900, 300)     # left, top, right, bottom（XP 像素，原点左下）
        self._get_data = None
        self._errors = 0
        self._warned = 0
        self.drawn = 0                        # 上一帧画了几个目标（诊断/自检用）

    # ------------------------------------------------------------ 初始化
    def init(self):
        try:
            import imgui
        except Exception as exc:
            self.log("[RADAR] 这版 XPPython3 没带 imgui 绑定，雷达不可用: %s" % exc)
            return False
        self.ig = imgui
        self.ok = True
        try:
            from XPPython3 import xp as xpmod
            from XPPython3 import xp_imgui as xpimgui
        except Exception as exc:
            self.log("[RADAR] 拿不到 xp_imgui（多半缺 PyOpenGL），雷达不可用: %s" % exc)
            return True
        self.xp = xpmod
        self.xp_imgui = xpimgui
        self.can_window = True
        self.log("[RADAR] 雷达就绪（基准半径 %.0f nm，缩放 %g~%g nm）"
                 % (self.base_nm, ZOOM_MIN_NM, ZOOM_MAX_NM))
        return True

    def bind(self, get_data):
        self._get_data = get_data

    def configure(self, radius_nm=None, ring_nm=None, heading_line=None,
                  show_route=None, max_labels=None):
        """改了配置就调这里；半径变了下一帧立刻生效。"""
        if radius_nm is not None:
            self.base_nm = max(ZOOM_MIN_NM, min(ZOOM_MAX_NM, float(radius_nm)))
            self.radius_nm = self.base_nm
        if ring_nm is not None:
            self.ring_nm = max(0.5, float(ring_nm))
        if heading_line is not None:
            self.heading_line = bool(heading_line)
        if show_route is not None:
            self.show_route = bool(show_route)
        if max_labels is not None:
            self.max_labels = int(max_labels)

    # ------------------------------------------------------------ 缩放
    def zoom(self, factor):
        """按倍数缩放，夹在 4~160 nm，并落到预设的整数档位。"""
        try:
            factor = float(factor)
        except (TypeError, ValueError):
            return self.radius_nm
        if factor <= 0.0:
            return self.radius_nm
        r = self.radius_nm * factor
        self.radius_nm = snap_radius(r)
        return self.radius_nm

    def zoom_in(self):
        return self.zoom(1.0 / ZOOM_STEP)

    def zoom_out(self):
        return self.zoom(ZOOM_STEP)

    def zoom_reset(self):
        self.radius_nm = max(ZOOM_MIN_NM, min(ZOOM_MAX_NM, self.base_nm))
        return self.radius_nm

    def _apply_wheel(self, ig, rect=None):
        """鼠标在雷达区域时读滚轮：往上滚放大、往下滚缩小。读不到就当没滚。

        rect=(x, y, w, h) 是嵌入式雷达的栏位；不传时沿用独立窗口的整窗判定。
        """
        try:
            hovered = bool(ig.is_window_hovered())
            if rect is not None:
                try:
                    mx, my = ig.get_io().mouse_pos
                    x0, y0, aw, ah = rect
                    hovered = (hovered and x0 <= float(mx) <= x0 + aw
                               and y0 <= float(my) <= y0 + ah)
                except Exception:
                    pass
            if not hovered:
                return
            wheel = float(ig.get_io().mouse_wheel)
        except Exception:
            return
        if abs(wheel) < 1e-3:
            return
        wheel = max(-3.0, min(3.0, wheel))       # 一帧最多跳三档，别唰一下飞掉
        self.zoom(ZOOM_STEP ** (-wheel))

    # ------------------------------------------------------------ 显示 / 隐藏
    def show(self, geom=None):
        if not self.ok or not self.can_window:
            return False
        if geom is not None:
            self._geom = geom
        if self.win is None and not self._create():
            return False
        try:
            self.xp.setWindowIsVisible(self.win.windowID, 1)
            self.xp.bringWindowToFront(self.win.windowID)
        except Exception as exc:
            self.log("[RADAR] 显示窗口失败: %s" % exc)
            return False
        self.visible = True
        return True

    def hide(self):
        self.visible = False
        if self.win is None:
            return
        try:
            self.xp.setWindowIsVisible(self.win.windowID, 0)
        except Exception as exc:
            self.log("[RADAR] 隐藏窗口失败: %s" % exc)

    def _create(self):
        try:
            left, top, right, bottom = self._geom
            self.win = self.xp_imgui.Window(
                left, top, right, bottom, 0, self._draw,
                refCon=None, decoration=1, layer=1)
            try:
                self.win.setTitle("Traffic Radar")
            except Exception:
                pass
            return True
        except Exception:
            import traceback
            self.win = None
            self.log("[RADAR] 建窗口失败:\n%s" % traceback.format_exc())
            return False

    def delete(self):
        win, self.win = self.win, None
        self.visible = False
        if win is None:
            return
        try:
            win.delete()
        except Exception as exc:
            self.log("[RADAR] 销毁窗口失败: %s" % exc)

    # ------------------------------------------------------------ 每帧绘制回调
    def _draw(self, _windowID=None, _refCon=None):
        if not self.ok:
            return
        try:
            data = self._get_data() if self._get_data else {}
            self._body(data or {})
            self._errors = 0
        except Exception as exc:
            self._fail(exc)

    def _fail(self, exc):
        self._errors += 1
        if self._warned < 3:
            self._warned += 1
            self.log("[RADAR] 绘制失败（第 %d 次）: %s" % (self._errors, exc))
        if self._errors >= 5:
            self._errors = 0
            self._warned = 0
            self.log("[RADAR] 连续失败，重建一次窗口")
            self.delete()

    # ------------------------------------------------------------ 画面
    def _zoom_row(self, ig):
        """表头下面一行按钮：放大 / 缩小 / 复位。滚轮也能缩，按钮是给"没有滚轮手感"的场合。"""
        pressed = []
        if ig.button("-", 26, 0):
            pressed.append("out")
        try:
            ig.same_line(0.0, 4.0)
        except Exception:
            pass
        if ig.button("+", 26, 0):
            pressed.append("in")
        try:
            ig.same_line(0.0, 4.0)
        except Exception:
            pass
        if ig.button("reset %g NM" % self.base_nm, 0, 0):
            pressed.append("reset")
        for what in pressed:
            if what == "in":
                self.zoom_in()
            elif what == "out":
                self.zoom_out()
            else:
                self.zoom_reset()

    def draw_embedded(self, data):
        """在调用方已经摆好的栏位里画雷达（不建窗口、不自己换行布局）。"""
        self._body(data or {}, embedded=True)

    def _body(self, d, embedded=False):
        ig = self.ig
        wheel_rect = None
        if embedded:
            try:
                wx, wy = ig.get_cursor_screen_pos()
                wav = ig.get_content_region_available()
                wheel_rect = (float(wx), float(wy), float(wav[0]), float(wav[1]))
            except Exception:
                wheel_rect = None
        self._apply_wheel(ig, wheel_rect)
        lat = d.get("lat")
        lon = d.get("lon")
        if lat is None or lon is None:
            ig.text("no own ship position (waiting for sim)")
            return
        lat, lon = float(lat), float(lon)
        flights = d.get("flights") or []
        rwys = d.get("runways") or []
        step = ring_step(self.radius_nm, self.ring_nm)

        # 表头（用 ig.text 走正常布局，顺便把光标推下来，下面才是画布）
        ig.text_colored("TRAFFIC RADAR  radius %.0f NM   N UP" % self.radius_nm,
                        0.62, 0.86, 1.0, 1.0)
        gate = sum(1 for f in flights if f.get("on_ground"))
        ig.text("%s  %s  AI %d (air %d / gnd %d)  rwy %d  %s"
                % (d.get("airport") or "----", (d.get("level") or "").upper(),
                   len(flights), len(flights) - gate, gate, len(rwys),
                   d.get("clock") or "--:--"))
        try:
            self._zoom_row(ig)
        except Exception:
            pass                                  # 按钮画不出来不影响画布

        x0, y0 = ig.get_cursor_screen_pos()
        avail = ig.get_content_region_available()
        try:
            aw, ah = float(avail[0]), float(avail[1])
        except (TypeError, IndexError):
            aw, ah = float(avail), 300.0
        side = max(80.0, min(aw, ah - 16.0))       # 留 16 px 给底部一行说明
        cx = x0 + aw / 2.0
        cy = y0 + side / 2.0
        r_px = side / 2.0 - 4.0
        scale = m_per_px(self.radius_nm, r_px * 2.0)   # 米/像素
        radius_m = self.radius_nm * NM_M

        dl = ig.get_window_draw_list()
        col = self._colors(ig)

        # 底：一个暗色圆盘，让刻度在明亮地景上也看得清
        dl.add_circle_filled(cx, cy, r_px, col["bg"])
        # 十字准线（很淡）
        dl.add_line(cx - r_px, cy, cx + r_px, cy, col["cross"], 1.0)
        dl.add_line(cx, cy - r_px, cx, cy + r_px, col["cross"], 1.0)

        # 同心圆 + 圈半径标注（沿正北轴偏右一点，避开正北的 N 字）
        rings = ring_list(self.radius_nm, step)
        for r_nm in rings:
            r = r_nm * NM_M / scale
            outer = abs(r_nm - self.radius_nm) < 1e-6
            dl.add_circle(cx, cy, r, col["ring_out"] if outer else col["ring"],
                          64, 2.0 if outer else 1.0)
            # 外圈标注会落到画布上沿外面，夹回内容区里，别被窗口裁掉
            self._text(ig, dl, cx + 3, max(y0 + 2.0, cy - r - 10), col["dim"], "%g" % r_nm)

        # 方位刻度：每 10 度一小撇，0/90/180/270 加 N/E/S/W
        for deg in range(0, 360, 10):
            a = math.radians(deg)
            sx, sy = math.sin(a), -math.cos(a)      # 屏幕坐标：北在上
            long_tick = deg % 90 == 0
            r1 = r_px - (10.0 if long_tick else 5.0)
            dl.add_line(cx + sx * r1, cy + sy * r1, cx + sx * r_px, cy + sy * r_px,
                        col["tick"], 1.0)
            if long_tick:
                txt = {0: "N", 90: "E", 180: "S", 270: "W"}[deg]
                tx = cx + sx * (r_px + 1.0) - 4.0
                ty = cy + sy * (r_px + 1.0) - 6.0
                self._text(ig, dl, tx, ty, col["label"], txt)

        # 跑道：两端点直接连线段。大半径下一条 3.6 km 跑道只有十几像素——
        # 看得出位置和大致朝向，看不清细节；这本来就是这个半径下的物理事实
        # （跑道长度只占视场直径的很小一部分）。想看清就把 [radar] radius_nm 改小。
        for name, a, b in rwys:
            ax, ay = project(a[0], a[1], lat, lon)
            bx, by = project(b[0], b[1], lat, lon)
            if not (in_range(ax, ay, radius_m * 1.15) or in_range(bx, by, radius_m * 1.15)):
                continue
            p1 = to_screen(ax, ay, cx, cy, scale)
            p2 = to_screen(bx, by, cx, cy, scale)
            dl.add_line(p1[0], p1[1], p2[0], p2[1], col["rwy"], 3.0)
            if name:
                mx = (p1[0] + p2[0]) / 2.0
                my = (p1[1] + p2[1]) / 2.0
                self._text(ig, dl, mx + 4.0, my + 2.0, col["dim"], name)

        # 目标：点 + 航向线 + 航班信息
        slots = set()
        drawn = 0
        labelled = 0
        for f in flights:
            fl, fo = f.get("lat"), f.get("lon")
            if fl is None or fo is None:
                continue
            ex, ny = project(fl, fo, lat, lon)
            if not in_range(ex, ny, radius_m):
                continue
            px, py = to_screen(ex, ny, cx, cy, scale)
            c = col["gate"] if f.get("on_ground") else (
                col["app"] if f.get("state") == "approach" else (
                    col["dep"] if f.get("state") == "departure" else col["ovf"]))
            # 航向线：沿机头方向 18 px（像真雷达的"速度矢量"，一眼看出往哪飞）
            if self.heading_line:
                hd = math.radians(float(f.get("heading") or 0.0))
                hx, hy = math.sin(hd), -math.cos(hd)
                dl.add_line(px, py, px + hx * 18.0, py + hy * 18.0, c, 1.5)
            dl.add_circle_filled(px, py, 2.5, c)
            drawn += 1

            if labelled >= self.max_labels:
                continue
            lines = blip_lines(f, show_route=self.show_route)
            # 简单的占用格：同一 (列,行) 已经写过字就跳过，宁可少一行也别糊成一团
            slot = (int((px + 8.0) / 52.0), int((py - 10.0) / 13.0))
            if slot in slots:
                continue
            slots.add(slot)
            ty = py - 10.0
            for i, line in enumerate(lines):
                self._text(ig, dl, px + 8.0 + i * 0.0, ty + i * 12.0,
                           col["label"] if i == 0 else col["dim"], line)
            labelled += 1

        # 己机：中心一个白十字 + YOU
        dl.add_line(cx - 6, cy, cx + 6, cy, col["self"], 1.5)
        dl.add_line(cx, cy - 6, cx, cy + 6, col["self"], 1.5)
        self._text(ig, dl, cx + 8, cy + 2, col["self"], "YOU")

        self.drawn = drawn
        # 底部说明（用 draw list 写在画布下方，避免再动布局）
        self._text(ig, dl, x0, y0 + side + 2, col["dim"],
                   "ring %g NM   radius %g NM   wheel / - + zoom   %d/%d labelled"
                   % (step, self.radius_nm, labelled, drawn))

    # ------------------------------------------------------------ 小工具
    @staticmethod
    def _colors(ig):
        def c(rgba):
            try:
                return ig.get_color_u32_rgba(*rgba)
            except Exception:
                try:
                    return ig.get_color_u32((rgba[0], rgba[1], rgba[2], rgba[3]))
                except Exception:
                    return 0xFFFFFFFF
        return {
            "gate": c(COL_GATE), "app": c(COL_APP), "dep": c(COL_DEP), "ovf": c(COL_OVF),
            "ring": c(COL_RING), "ring_out": c(COL_RING_OUT), "tick": c(COL_TICK),
            "cross": c(COL_CROSS), "rwy": c(COL_RWY), "label": c(COL_LABEL),
            "dim": c(COL_DIM), "bg": c(COL_BG), "self": c(COL_SELF),
        }

    @staticmethod
    def _text(ig, dl, x, y, col, txt):
        """draw list 写字。不同 pyimgui 版本的参数形态不一样，两种都试一遍。"""
        try:
            dl.add_text(float(x), float(y), col, str(txt))
        except TypeError:
            dl.add_text((float(x), float(y)), col, str(txt))
