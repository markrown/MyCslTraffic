# -*- coding: utf-8 -*-
"""座舱浮字的离线自测：先把投影数学钉死，再跑一遍 Hud.draw。

投影只要方向错一点（比如把 Z 南当成 Z 北、或 y 用成南北），
在真机上看到的就是"字全跑到画面反方向"，而飞机本体却是对的 —— 很难查。
所以这里用纯几何断言把方向钉住：

  相机在原点、朝北（heading 0）、水平（pitch 0）、无滚转、FOV 90/60、窗口 1920x1080
    · 正北 2nm 同高度   → 屏幕正中 (960, 540)
    · 正北 2nm 高 4000ft → 水平居中、竖直偏上
    · 方位 +30° 2nm     → 偏右（sx > 960）
    · 方位 -30° 2nm     → 偏左（sx < 960）
    · 正南 2nm          → 相机背后，返回 None
"""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "plugin"))

from mytraffic.hud import project_point, Hud  # noqa: E402

W, H = 1920, 1080
FOV_H, FOV_V = 90.0, 60.0
NM = 1852.0

problems = []
checks = 0


def check(name, cond, detail=""):
    global checks
    checks += 1
    if not cond:
        problems.append("%s %s" % (name, detail))
        print("  [X] %s %s" % (name, detail))
    else:
        print("  [OK] %s %s" % (name, detail))


def proj(x, y, z, hdg=0.0, pitch=0.0, roll=0.0):
    return project_point((0.0, 0.0, 0.0), (x, y, z), hdg, pitch, roll,
                         FOV_H, FOV_V, W, H)


print("[1] 正北同高度 → 屏幕正中")
p = proj(0.0, 0.0, -2 * NM)
check("正北居中", p is not None and abs(p[0] - W / 2) < 1 and abs(p[1] - H / 2) < 1,
      "得到 %r" % (p,))

print("[2] 正北 + 4000ft → 竖直偏上（y 从左下往上，所以 sy 变大）")
p = proj(0.0, 4000 * 0.3048, -2 * NM)
check("高处在上面", p is not None and abs(p[0] - W / 2) < 1 and p[1] > H / 2 + 50,
      "得到 %r" % (p,))

print("[3] 方位 ±30° → 左右分开")
east = math.sin(math.radians(30)) * 2 * NM
north = -(math.cos(math.radians(30)) * 2 * NM)
p_r = proj(east, 0.0, north)
p_l = proj(-east, 0.0, north)
check("右偏", p_r is not None and p_r[0] > W / 2 + 100, "得到 %r" % (p_r,))
check("左偏", p_l is not None and p_l[0] < W / 2 - 100, "得到 %r" % (p_l,))
check("左右对称", p_r and p_l and abs((p_r[0] - W / 2) + (p_l[0] - W / 2)) < 2,
      "%r vs %r" % (p_r, p_l))

print("[4] 相机背后 / 超出视场 要返回 None")
check("正南不画", proj(0.0, 0.0, 2 * NM) is None)
check("侧后方不画", proj(2 * NM, 0.0, 2 * NM) is None)
check("超广角外不画", proj(2 * NM, 0.0, -0.2 * NM) is None)

print("[5] 左转 90° 后，西边的东西出现在正中")
p = proj(-2 * NM, 0.0, 0.0, hdg=270.0)
check("航向 270 时正西居中", p is not None and abs(p[0] - W / 2) < 1, "得到 %r" % (p,))

print("[6] 抬头 pitch=10° 会让正北同高度的目标往画面下方走")
p0 = proj(0.0, 0.0, -2 * NM, pitch=0.0)
p1 = proj(0.0, 0.0, -2 * NM, pitch=10.0)
check("抬头后目标下移", p0 and p1 and p1[1] < p0[1], "%r -> %r" % (p0, p1))

print("[7] roll=90° 右滚：方位 30° 的目标从右偏变成画面正下")
# 注意不能用正东 90° 的目标，那样本来就超出 90° 水平视场，测不出滚转
east = math.sin(math.radians(30)) * 2 * NM
north = -(math.cos(math.radians(30)) * 2 * NM)
p_no = proj(east, 0.0, north, roll=0.0)
p_ro = proj(east, 0.0, north, roll=90.0)
check("滚前在右侧", p_no is not None and p_no[0] > W / 2 + 100, "得到 %r" % (p_no,))
check("滚后回到水平中央", p_ro is not None and abs(p_ro[0] - W / 2) < 1, "得到 %r" % (p_ro,))
check("滚后落到画面下方", p_ro is not None and p_ro[1] < H / 2, "得到 %r" % (p_ro,))


# --------------------------------------------------------------- 整条链路
class FakeLayer(object):
    def __init__(self, cam=(0.0, 0.0, 0.0), hdg=0.0, pitch=0.0, roll=0.0):
        self.cam = cam
        self.vals = {
            "sim/graphics/view/view_x": cam[0],
            "sim/graphics/view/view_y": cam[1],
            "sim/graphics/view/view_z": cam[2],
            "sim/graphics/view/view_heading": hdg,
            "sim/graphics/view/view_pitch": pitch,
            "sim/graphics/view/view_roll": roll,
            "sim/graphics/view/window_width": W,
            "sim/graphics/view/window_height": H,
            "sim/graphics/view/field_of_view_deg": FOV_H,
            "sim/graphics/view/vertical_field_of_view_deg": FOV_V,
        }
        self.ref_lat, self.ref_lon = 30.578, 103.947

    def read_float(self, name, default=0.0):
        return self.vals.get(name, default)

    def world_to_local(self, lat, lon, alt_m):
        x = (lon - self.ref_lon) * 111320.0 * math.cos(math.radians(self.ref_lat))
        z = -(lat - self.ref_lat) * 110540.0
        return x, alt_m, z


class FakeXp(object):
    Font_Proportional = 6

    def __init__(self):
        self.texts = []

    def drawString(self, rgb, x, y, text, wordwrap=None, font=None):
        self.texts.append((x, y, text))


class FakeMgr(object):
    def __init__(self, items):
        self.items = items

    def map_items(self):
        return self.items


print("[8] Hud.draw 全链路：3 架在视野内 + 1 架在背后")
# 相机放在 ZUUU 标高（1625ft ≈ 495m），这样"地面那架"就落在画面正中附近
layer = FakeLayer(cam=(0.0, 495.0, 0.0))
xp = FakeXp()
items = [
    {"callsign": "CCA4101", "lat": 30.578 + 0.02, "lon": 103.947, "alt_ft": 4000,
     "heading": 0, "ac_type": "A320", "on_ground": False, "route": "ZBAA-ZUUU"},
    {"callsign": "CES5812", "lat": 30.578 + 0.01, "lon": 103.947 + 0.005, "alt_ft": 2000,
     "heading": 0, "ac_type": "B738", "on_ground": False},
    {"callsign": "CSC8802", "lat": 30.578 + 0.006, "lon": 103.947 + 0.0015, "alt_ft": 1625,
     "heading": 90, "ac_type": "A21N", "on_ground": True},
    {"callsign": "CSN9999", "lat": 30.578 - 0.05, "lon": 103.947, "alt_ft": 4000,
     "heading": 180, "ac_type": "B738", "on_ground": False},
]
hud = Hud(xp, FakeMgr(items), layer, log=lambda s: None, enabled=True, max_nm=20.0)
n = hud.draw(30.578, 103.947)
check("画出 3 架（背后那架不画）", n == 3, "实际 %d" % n)
names = " ".join(t[2] for t in xp.texts)
check("标签带航班号", "CCA4101" in names and "CES5812" in names and "CSC8802" in names, names)
check("地面航班标 GND", "GND" in names, names)
route_texts = [t for t in xp.texts if t[2] == "ZBAA-ZUUU"]
call_texts = [t for t in xp.texts if t[2] == "CCA4101"]
check("航线单独一行显示", bool(route_texts), names)
check("航线在航班号上方",
      bool(route_texts and call_texts and route_texts[0][1] > call_texts[0][1] + 10.0),
      "航线 y=%s 呼号 y=%s"
      % (route_texts[0][1] if route_texts else None,
         call_texts[0][1] if call_texts else None))
check("背后航班没出现", "CSN9999" not in names, names)
check("文字落在画面内", all(0 <= t[0] <= W and 0 <= t[1] <= H for t in xp.texts),
      "%r" % (xp.texts[:1],))

print("[9] 关掉开关就不画")
xp2 = FakeXp()
hud2 = Hud(xp2, FakeMgr(items), layer, log=lambda s: None, enabled=False)
check("enabled=False 不画", hud2.draw(30.578, 103.947) == 0 and not xp2.texts)

print("[10] 距离上限生效：max_nm=0.5 时只剩最近那架地面飞机")
xp3 = FakeXp()
hud3 = Hud(xp3, FakeMgr(items), layer, log=lambda s: None, enabled=True, max_nm=0.5)
n3 = hud3.draw(30.578, 103.947)
check("0.5nm 内只剩 1 架", n3 == 1, "实际 %d" % n3)

print("[11] 标签锚点优先用实例摆好的局部坐标（地面飞机不会被 11 米水准面差拉偏）")
# local 给的是实例真实的地面坐标（495 = ZUUU 机坪局部高程）；
# 若走 world_to_local 那条路，alt_ft=1625 会换算成另一个高度，标签就跟飞机错开。
x = 0.0
z = -200.0
local_pt = (x, 495.0, z)
liar = {"callsign": "GND0001", "lat": 30.578, "lon": 103.947, "alt_ft": 1625,
        "heading": 0, "ac_type": "B738", "on_ground": True, "local": local_pt}
xp4 = FakeXp()
hud4 = Hud(xp4, FakeMgr([liar]), layer, log=lambda s: None, enabled=True,
           max_nm=20.0, max_labels=5)
hud4.draw(30.578, 103.947)
from mytraffic.hud import ac_height_m
top_pt = (x, 495.0 + ac_height_m("B738") + 2.0, z)
exp = project_point(layer.cam, top_pt, 0.0, 0.0, 0.0, FOV_H, FOV_V, W, H)
want_y = int(exp[1]) + 15
got_y = [t[1] for t in xp4.texts]
check("用 local 高度算标签位置", want_y in got_y,
      "期望 %d 实际 %r（local=%r）" % (want_y, got_y[:8], local_pt))

print("[12] 机型越高，标签越长越高")
from mytraffic.hud import ac_height_m
check("A320 约 12 米", 11.0 <= ac_height_m("A320") <= 12.5, ac_height_m("A320"))
check("B77W 约 18.5 米", 17.0 <= ac_height_m("B77W") <= 19.5, ac_height_m("B77W"))
check("不认识的机型有兜底", ac_height_m("ZZZZ") == 12.0, ac_height_m("ZZZZ"))

print("[13] 真实投影矩阵路径（放大后标签要跟着走）")
from mytraffic.hud import project_point_matrix


def persp(fov_v_deg, w, h, near=1.0, far=100000.0):
    """按 OpenGL 列主序造一个对称透视矩阵，口径和 X-Plane 的 projection_matrix_3d 一致。"""
    f = 1.0 / math.tan(math.radians(fov_v_deg) * 0.5)
    aspect = float(w) / float(h)
    m = [0.0] * 16
    m[0] = f / aspect
    m[5] = f
    m[10] = (far + near) / (near - far)
    m[11] = -1.0
    m[14] = 2.0 * far * near / (near - far)
    return tuple(m)


tgt = (0.0, 0.0, -1200.0)          # 正北 1.2 km
P = persp(FOV_V, W, H)
pm = project_point_matrix(layer.cam, tgt, 0.0, 0.0, 0.0, P, W, H)
pf = project_point(layer.cam, tgt, 0.0, 0.0, 0.0, FOV_H, FOV_V, W, H)
check("矩阵投影与视场角推算结果一致",
      pm is not None and abs(pm[0] - pf[0]) < 1.0 and abs(pm[1] - pf[1]) < 1.0,
      "矩阵 %r 推算 %r" % (pm, pf))

# 放大 = FOV 变小：同一个目标点应该向画面外扩（离中心更远），但不该直接跑出视野
# 取一个和相机几乎同高的点，否则放大后它会正常地掉出画面下方，测不出"跟随"这回事
Pz = persp(FOV_V * 0.5, W, H)
pmz = project_point_matrix(layer.cam, (60.0, 470.0, -1200.0), 0.0, 0.0, 0.0, Pz, W, H)
pmn = project_point_matrix(layer.cam, (60.0, 470.0, -1200.0), 0.0, 0.0, 0.0, P, W, H)
check("放大后目标点离画面中心更远",
      pmz is not None and pmn is not None and (pmz[0] - W * 0.5) > (pmn[0] - W * 0.5) * 1.5,
      "放大 %r 原始 %r" % (pmz, pmn))
check("放大后仍落在画面内", pmz is not None and 0 <= pmz[0] <= W, pmz)
check("目标在相机正后方时不可见",
      project_point_matrix(layer.cam, (0.0, 0.0, 1200.0), 0.0, 0.0, 0.0, P, W, H) is None, None)
check("矩阵缺值时安全返回 None",
      project_point_matrix(layer.cam, tgt, 0.0, 0.0, 0.0, (), W, H) is None, None)

print()
if problems:
    print("FAIL %d/%d 项不通过：" % (len(problems), checks))
    for p in problems:
        print("  - %s" % p)
    raise SystemExit(1)
print("OK：%d 项断言全部通过" % checks)
