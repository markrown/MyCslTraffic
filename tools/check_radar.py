# -*- coding: utf-8 -*-
"""嵌入时刻表页的雷达离线自检：投影/圈/跑道段/标注文字 + 一整帧绘制记账。

为什么能离线测：``radar.py`` 的画面内容只依赖数学和 imgui 的 draw list 接口，
这里用一个假 imgui + 假 draw list 把每一帧的圆/线/字都记下来，就能断言：
同心圆正好 7 圈、跑道正好 N 段、35 nm 外的目标不画、17.5 nm 正北的目标画在画布正上方半途。

用法：python tools\\check_radar.py
"""
import json
import math
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "plugin"))

from mytraffic import radar as rd            # noqa: E402

NM = rd.NM_M
problems = []


def chk(cond, msg):
    if not cond:
        problems.append(msg)


# ---------------------------------------------------------------- 假 imgui
class FakeDrawList(object):
    def __init__(self):
        self.circles = []      # (cx, cy, r, thickness)
        self.fills = []        # (cx, cy, r)
        self.lines = []        # (x1, y1, x2, y2)
        self.lines_c = []      # (x1, y1, x2, y2, color)
        self.texts = []        # (x, y, txt)

    def add_circle(self, cx, cy, r, col, segments=0, thickness=1.0):
        self.circles.append((cx, cy, r, thickness))

    def add_circle_filled(self, cx, cy, r, col, segments=0):
        self.fills.append((cx, cy, r))

    def add_line(self, x1, y1, x2, y2, col, thickness=1.0):
        self.lines.append((x1, y1, x2, y2))
        self.lines_c.append((x1, y1, x2, y2, col))

    def add_text(self, x, y, col, txt):
        self.texts.append((x, y, str(txt)))


class FakeIg(object):
    def __init__(self, avail=(440.0, 468.0), origin=(100.0, 100.0),
                 hovered=False, wheel=0.0, clicks=(), mouse_pos=(0.0, 0.0)):
        self.dl = FakeDrawList()
        self.avail = avail
        self.origin = origin
        self.texts = []
        self.hovered = bool(hovered)
        self.wheel = float(wheel)
        self.mouse_pos = mouse_pos
        self.clicks = list(clicks)          # 这一帧里"被按下"的按钮标签
        self.buttons = []

    def text(self, s):
        self.texts.append(str(s))

    def text_colored(self, s, r, g, b, a=1.0):
        self.texts.append(str(s))

    def get_cursor_screen_pos(self):
        return self.origin

    def get_content_region_available(self):
        return self.avail

    def get_window_draw_list(self):
        return self.dl

    def get_color_u32_rgba(self, r, g, b, a):
        return int(r * 255) << 24 | int(g * 255) << 16 | int(b * 255) << 8 | int(a * 255)

    # --- 缩放相关：按钮 + 滚轮 ---
    def button(self, label, w=0, h=0):
        self.buttons.append(str(label))
        if str(label) in self.clicks:
            self.clicks.remove(str(label))
            return True
        return False

    def same_line(self, *a, **k):
        return None

    def is_window_hovered(self, *a, **k):
        return self.hovered

    def get_io(self):
        return types.SimpleNamespace(mouse_wheel=self.wheel, mouse_pos=self.mouse_pos)


def make_radar(**kw):
    r = rd.Radar(log=lambda m: None, **kw)
    r.ok = True
    r.ig = None
    return r


def body(radar, data, ig):
    radar.ig = ig
    radar._body(data)


# ---------------------------------------------------------------- 1) 投影
dx, dy = rd.project(31.0, 104.0, 30.0, 104.0)
chk(abs(dx) < 1e-9 and abs(dy - rd.LAT_M) < 1e-6,
    "正北 1 度应该得到 dx=0、dy=110540 m，实际 (%.3f, %.3f)" % (dx, dy))
dx, dy = rd.project(30.0, 105.0, 30.0, 104.0)
chk(abs(dy) < 1e-9 and dx > 0, "正东 1 度应该是 dx>0、dy=0，实际 (%.3f, %.3f)" % (dx, dy))
dx, dy = rd.project(30.0, 104.0, 30.0, 105.0)
chk(dx < 0, "西边应该 dx<0")
dx, dy = rd.project(29.0, 104.0, 30.0, 104.0)
chk(dy < 0, "南边应该 dy<0")
print("[1] 投影：北/东/西/南 都对")

# ---------------------------------------------------------------- 2) 尺度
scale = rd.m_per_px(35.0, 432.0)          # 画布 432 px 宽 → 半径 216 px
chk(abs(216 * scale - 35 * NM) < 1e-6,
    "半径 35 nm 应该正好铺满 216 px：216*%.3f=%.1f m" % (scale, 216 * scale))
px, py = rd.to_screen(0.0, 17.5 * NM, 320.0, 320.0, scale)
chk(abs(px - 320.0) < 1e-6 and abs(py - (320.0 - 108.0)) < 1e-6,
    "17.5 nm 正北应该落在圆心正上方 108 px：实际 (%.2f, %.2f)" % (px, py))
print("[2] 尺度：35 nm = 半画布，17.5 nm = 半途（北在上）")

# ---------------------------------------------------------------- 3) 同心圆
rings = rd.ring_list(35.0, 5.0)
chk(rings == [5, 10, 15, 20, 25, 30, 35], "5 nm 一圈到 35 nm 应该是 7 圈，实际 %r" % (rings,))
chk(rd.ring_list(30.0, 5.0) == [5, 10, 15, 20, 25, 30], "30 nm / 5 nm 应该是 6 圈")
chk(rd.ring_list(35.0, 7.0)[-1] == 35.0, "最后一圈必须正好是半径")
print("[3] 同心圆：%s" % "/".join("%g" % r for r in rings))

# ---------------------------------------------------------------- 4) 跑道
RUNWAYS = os.path.join(ROOT, "plugin", "data", "runways.json")
with open(RUNWAYS, "r", encoding="utf-8") as f:
    blocks = json.load(f)
segs = rd.runway_segments(blocks.get("ZUUU"))
chk(len(segs) == 2, "双流应该有 2 条跑道，实际 %d" % len(segs))
names = [s[0] for s in segs]
chk(names == ["02R", "02L"], "跑道名应从 apt.dat 原样带出，实际 %r" % (names,))
for name, a, b in segs:
    d = cells = math.hypot((a[0] - b[0]) * rd.LAT_M,
                           (a[1] - b[1]) * rd.LON_M * math.cos(math.radians(a[0])))
    chk(3400 < d < 3800, "%s 线段长度 %.0f m 不像 3602 m 的跑道" % (name, d))
print("[4] 跑道：%s" % "、".join("%s(%.0f m)" % (s[0], math.hypot(
    (s[1][0] - s[2][0]) * rd.LAT_M,
    (s[1][1] - s[2][1]) * rd.LON_M * math.cos(math.radians(s[1][0])))) for s in segs))

# ---------------------------------------------------------------- 5) 标注文字
g = rd.blip_lines({"callsign": "CCA1234", "state": "gate", "on_ground": True,
                   "alt_ft": 1660.0, "route": "ZUUU-ZULI"})
chk(g[0] == "CCA1234" and "GND" in g[1] and g[2] == "ZUUU-ZULI",
    "地面目标应该写 呼号 / GND / 航线，实际 %r" % (g,))
d = rd.blip_lines({"callsign": "CXA0205", "state": "departure", "on_ground": False,
                   "alt_ft": 3480.0, "route": "ZUUU-ZWWW"})
chk("DEP" in d[1] and "3500" in d[1], "空中目标应该写 DEP + 取整到 100 ft，实际 %r" % (d,))
chk(len(rd.blip_lines({"callsign": "X", "state": "approach", "alt_ft": 2100.0},
                      show_route=False)) == 2,
    "关掉航线时只应有两行")
print("[5] 标注：%r / %r" % (g, d))

# ---------------------------------------------------------------- 6) 一整帧绘制
CLAT, CLON = 30.5785, 103.9470          # 双流场内
flights = [
    # 正北 17.5 nm：应该画在圆心正上方半途
    {"callsign": "TESTN", "lat": CLAT + 17.5 * NM / rd.LAT_M, "lon": CLON,
     "heading": 0.0, "alt_ft": 12000.0, "on_ground": False, "state": "approach",
     "route": "ZUUU-ZBAA"},
    # 正东 30 nm 在地面（要画）
    {"callsign": "TESTG", "lat": CLAT, "lon": CLON + 30 * NM / (rd.LON_M * math.cos(math.radians(CLAT))),
     "heading": 90.0, "alt_ft": 1660.0, "on_ground": True, "state": "gate",
     "route": "ZUUU-ZULI"},
    # 42 nm（超出 35 nm，不该画）
    {"callsign": "TESTOUT", "lat": CLAT + 42 * NM / rd.LAT_M, "lon": CLON,
     "heading": 0.0, "alt_ft": 20000.0, "on_ground": False, "state": "departure",
     "route": "ZUUU-ZGGG"},
]
data = {"lat": CLAT, "lon": CLON, "airport": "ZUUU", "level": "medium",
        "clock": "17:30", "flights": flights, "runways": segs}
ig = FakeIg(avail=(440.0, 468.0), origin=(100.0, 100.0))
radar = make_radar(radius_nm=35.0, ring_nm=5.0, heading_line=True, show_route=True)
body(radar, data, ig)
dl = ig.dl

chk(len(dl.fills) == 1 + radar.drawn,
    "底色圆盘 1 个 + 每个目标一个实心点（共 %d），实际 %d" % (1 + radar.drawn, len(dl.fills)))
chk(abs(dl.fills[0][2] - (min(440.0, 468.0 - 16.0) / 2.0 - 4.0)) < 0.1,
    "底色圆盘的半径应该等于画布半径，实际 %.1f" % dl.fills[0][2])
chk(len(dl.circles) == 7, "应该画 7 圈同心圆，实际 %d" % len(dl.circles))
chk(radar.drawn == 2, "35 nm 内只有 2 架应该被画出来，实际 %d" % radar.drawn)
texts = [t[2] for t in dl.texts]
chk("TESTOUT" not in texts, "42 nm 外的目标不该出现在画布上")
chk("TESTN" in texts and "TESTG" in texts, "两个在范围内的目标都应该带呼号")
chk("ZUUU-ZBAA" in texts, "航线第三行应该画出来（show_route=True）")
chk("N" in texts and "E" in texts and "S" in texts and "W" in texts, "方位字 N/E/S/W 应该齐全")
chk(all(str(r) in texts for r in (5, 10, 15, 20, 25, 30, 35)), "每圈应该标半径数字")

# 画布：origin(100,100) + avail(440,468) → side=440-? 取 min(440, 468-16)=440，r_px=216
side = min(440.0, 468.0 - 16.0)
cx, cy, r_px = 100.0 + 220.0, 100.0 + side / 2.0, side / 2.0 - 4.0
# 正北 17.5 nm 的点：应该落在 (cx, cy - r_px/2)
north = [(x, y) for (x, y, t) in dl.texts if t == "TESTN"]
chk(bool(north) and abs(north[0][0] - (cx + 8.0)) < 1.0, "TESTN 的标签应贴在目标右侧：%r" % (north,))
chk(bool(north) and abs(north[0][1] - (cy - r_px / 2.0 - 10.0)) < 1.5,
    "TESTN 标签应落在圆心正上方半途（%.1f），实际 %r" % (cy - r_px / 2.0 - 10.0, north))
# 航向线：每个目标一条，长度 18 px
hd_lines = [(x1, y1, x2, y2) for (x1, y1, x2, y2) in dl.lines
            if abs(math.hypot(x2 - x1, y2 - y1) - 18.0) < 0.5]
chk(len(hd_lines) == 2, "两个目标应各有一条 18 px 航向线，实际 %d" % len(hd_lines))
# 正北目标航向 0° → 航向线朝上
chk(bool(hd_lines) and any(abs(x2 - x1) < 0.5 and y2 < y1 for (x1, y1, x2, y2) in hd_lines),
    "航向 0° 的航向线应该朝屏幕上方")
# 跑道线段：按颜色认（跑道是接近纯白、3 px 粗；刻度与十字是别的颜色），双流 2 条。
# 35 nm / 216 px 下一条 3585 m 跑道约 12 px，这正是"看得见、看不清"的量级。
rwY_col = ig.get_color_u32_rgba(*rd.COL_RWY)
rwy_lines = [(x1, y1, x2, y2) for (x1, y1, x2, y2, col) in dl.lines_c if col == rwY_col]
chk(len(rwy_lines) == 2, "双流两条跑道都应该画成线段，实际 %d" % len(rwy_lines))
chk(all(8.0 < math.hypot(x2 - x1, y2 - y1) < 16.0 for (x1, y1, x2, y2) in rwy_lines),
    "35 nm 下跑道线段应该在 8~16 px：%r"
    % ["%.1f" % math.hypot(x2 - x1, y2 - y1) for (x1, y1, x2, y2) in rwy_lines])
print("[6] 一整帧：%d 圈 / %d 个目标 / %d 条跑道线（%s px）/ %d 条航向线 / %d 段文字"
      % (len(dl.circles), radar.drawn, len(rwy_lines),
         "/".join("%.1f" % math.hypot(x2 - x1, y2 - y1) for (x1, y1, x2, y2) in rwy_lines),
         len(hd_lines), len(dl.texts)))

# ---------------------------------------------------------------- 7) 关掉航向线与航线
ig2 = FakeIg()
radar2 = make_radar(radius_nm=35.0, ring_nm=5.0, heading_line=False, show_route=False)
body(radar2, data, ig2)
chk(not [1 for (x1, y1, x2, y2) in ig2.dl.lines
         if abs(math.hypot(x2 - x1, y2 - y1) - 18.0) < 0.5],
    "关掉 heading_line 后不该再有 18 px 航向线")
chk("ZUUU-ZBAA" not in [t[2] for t in ig2.dl.texts], "关掉 show_route 后不该有航线行")
print("[7] 开关：heading_line / show_route 都能真的关掉")

# ---------------------------------------------------------------- 8) 没己机位置
ig3 = FakeIg()
radar3 = make_radar()
body(radar3, {"lat": None, "lon": None, "flights": []}, ig3)
chk(any("own ship" in t for t in ig3.texts), "读不到己机坐标时应给一行英文提示，而不是崩")
print("[8] 兜底：没有己机位置时只写一行提示")

# ---------------------------------------------------------------- 9) 圈距自适应
chk(rd.ring_step(35.0, 5.0) == 5.0, "35 nm 应该 5 nm 一圈（7 圈）")
chk(rd.ring_step(12.0, 5.0) == 2.0, "12 nm 应该自动降到 2 nm 一圈（6 圈），实际 %r" % rd.ring_step(12.0, 5.0))
chk(rd.ring_step(8.0, 5.0) == 1.0, "8 nm 应该 1 nm 一圈（8 圈）")
chk(rd.ring_step(120.0, 5.0) == 20.0, "120 nm 应该升到 20 nm 一圈（6 圈）")
chk(rd.ring_step(15.0, 5.0) == 2.5, "15 nm 应该选能整除的 2.5 nm 一圈（6 圈），实际 %r"
    % rd.ring_step(15.0, 5.0))
for r_nm in rd.RADIUS_LEVELS:
    step_nm = rd.ring_step(r_nm, 5.0)
    rings_nm = rd.ring_list(r_nm, step_nm)
    n = len(rings_nm)
    chk(5 <= n <= 9, "半径 %g nm 的圈数是 %d，不在 5~9 之间（圈距没跟上）" % (r_nm, n))
    chk(abs(rings_nm[-1] - r_nm) < 1e-9, "半径 %g 的外圈必须正好是 %g" % (r_nm, r_nm))
    chk(all(abs(r / step_nm - round(r / step_nm)) < 1e-6 for r in rings_nm),
        "半径 %g 用 %g nm 圈距时每圈都应整除，实际 %r" % (r_nm, step_nm, rings_nm))
print("[9] 圈距自适应：预设档位都整除，35→5、15→2.5、12→2、8→1、120→20 nm")

# ------------------------------------------------------ 10) 滚轮 / 按钮缩放
igz = FakeIg(hovered=True, wheel=1.0)             # 往上滚一格 = 放大一档
radarz = make_radar(radius_nm=35.0, ring_nm=5.0)
body(radarz, data, igz)
chk(abs(radarz.radius_nm - rd.snap_radius(35.0 / rd.ZOOM_STEP)) < 1e-6,
    "滚轮上一格应该 35 → %.2f nm，实际 %.2f"
    % (rd.snap_radius(35.0 / rd.ZOOM_STEP), radarz.radius_nm))
chk(len(igz.dl.circles) == 5, "25 nm 下应该 5 圈（5/10/15/20/25），实际 %d"
    % len(igz.dl.circles))
chk(any("ring 5 NM" in t[2] and "radius 25 NM" in t[2] for t in igz.dl.texts),
    "底部说明应该写当前 radius：%r" % [t[2] for t in igz.dl.texts if "radius" in t[2]])

igz2 = FakeIg(hovered=True, wheel=-1.0)           # 往下滚 = 缩小
radarz2 = make_radar(radius_nm=35.0, ring_nm=5.0)
body(radarz2, data, igz2)
chk(abs(radarz2.radius_nm - 50.0) < 1e-6,
    "滚轮下一格应该 35 → 50 nm，实际 %.2f" % radarz2.radius_nm)

igz3 = FakeIg(hovered=False, wheel=1.0)           # 鼠标不在窗口上不该缩放
radarz3 = make_radar(radius_nm=35.0)
body(radarz3, data, igz3)
chk(radarz3.radius_nm == 35.0, "鼠标不在窗口上时滚轮不该改半径")

# 嵌入时刻表页时，鼠标必须落在雷达右栏里才缩放；在左侧表格上滚轮不能动雷达
ig_emb = FakeIg(hovered=True, wheel=1.0, mouse_pos=(120.0, 120.0))
radar_emb = make_radar(radius_nm=35.0)
radar_emb.ig = ig_emb
radar_emb.draw_embedded(data)
chk(abs(radar_emb.radius_nm - 25.0) < 1e-6,
    "嵌入雷达：鼠标在右栏内滚轮应放大，实际 %.2f" % radar_emb.radius_nm)
ig_emb_out = FakeIg(hovered=True, wheel=1.0, mouse_pos=(20.0, 20.0))
radar_emb_out = make_radar(radius_nm=35.0)
radar_emb_out.ig = ig_emb_out
radar_emb_out.draw_embedded(data)
chk(radar_emb_out.radius_nm == 35.0,
    "嵌入雷达：鼠标在表格栏上滚轮不该缩放，实际 %.2f" % radar_emb_out.radius_nm)

radar4 = make_radar(radius_nm=35.0)
chk(rd.Radar().radius_nm == 20.0, "默认基准半径应为 20 nm")
chk(rd.snap_radius(25.93) == 25.0 and rd.snap_radius(19.2) == 20.0,
    "缩放结果应落到整数预设档位")
chk(radar4.zoom(1000.0) == rd.ZOOM_MAX_NM, "放大到极限应该夹在 %g nm" % rd.ZOOM_MAX_NM)
chk(radar4.zoom(0.0001) == rd.ZOOM_MIN_NM, "缩小到极限应该夹在 %g nm" % rd.ZOOM_MIN_NM)
chk(radar4.zoom_reset() == 35.0, "复位应该回到配置里的 35 nm，实际 %r" % radar4.radius_nm)
chk(radar4.zoom(0) == radar4.radius_nm, "倍数 <=0 应该原样返回，不炸")

# 按钮：按「+」一档放大，按「-」一档缩小，按「reset」回基准
igb = FakeIg(clicks=["+"])
radarb = make_radar(radius_nm=35.0)
body(radarb, data, igb)
chk(abs(radarb.radius_nm - 25.0) < 1e-6,
    "按「+」应该放大一档，实际 %.2f" % radarb.radius_nm)
chk(any(b.startswith("reset") for b in igb.buttons), "表头应该有一个复位按钮：%r" % igb.buttons)
igb2 = FakeIg(clicks=["reset 35 NM"])
body(radarb, data, igb2)
chk(radarb.radius_nm == 35.0, "按复位应该回到 35 nm，实际 %.2f" % radarb.radius_nm)
print("[10] 缩放：滚轮上/下各一档、不在窗口上不缩、夹在 %g~%g nm、复位回基准、按钮齐全"
      % (rd.ZOOM_MIN_NM, rd.ZOOM_MAX_NM))

# ---------------------------------------------------------------- 结论
print()
if problems:
    for p in problems:
        print("  ! " + p)
    sys.exit(1)
print("OK：投影、尺度、同心圆、跑道线段、标注文字、整帧绘制记账、开关、兜底、圈距自适应、缩放全部通过")
