# -*- coding: utf-8 -*-
"""3D 视野里的航班号标签（类似 swift / xPilot 的 aircraft label）。

飞机本身仍然是 XPLMInstance 画的 CSL，这里只负责"在飞机上面贴两行字"：
把锚点投到屏幕像素，再用 XPLMDrawString 写出来。

坐标与朝向约定（X-Plane OGL 局部坐标，务必按这个来，反了就会整体镜像）：
- X 向东，Y 向上，Z 向南（所以朝北是 -Z）
- heading：真北顺时针，0=北，90=东
- pitch：抬头为正
- roll：右滚为正
- XPLMDrawString 的屏幕坐标原点在**左下角**，y 向上

锚点优先用 traffic 摆放实例时那一份**局部坐标**（地面飞机是探针坐标）。
标签自己再走一次 world_to_local 的话，地面飞机会差一个大地水准面高度
（成都约 11 米），标签就跟飞机错开半个机身。

投影只用相机位置 + 朝向 + 视场角，不需要取矩阵：
    前向 f = ( sin(h)cos(p),  sin(p), -cos(h)cos(p) )
    右向 r = ( cos(h),        0,       sin(h)       )
    上向 u = (-sin(h)sin(p),  cos(p),  cos(h)sin(p) )
再把屏幕空间的外接矩形按 FOV 做透视除法即可。
"""
from __future__ import annotations

import math

# 机型高度（米）：标签贴在机顶之上，高机身必须给更高，否则标签压在机身上
AC_HEIGHTS_M = (
    ("A388", 24.1), ("B748", 19.4),
    ("B77W", 18.5), ("B772", 18.5), ("B773", 18.5), ("B77L", 18.5),
    ("B789", 17.0), ("B788", 17.0), ("A359", 17.0), ("A35K", 17.0),
    ("A332", 17.5), ("A333", 17.5), ("A339", 17.5), ("A342", 17.5), ("A343", 17.5),
    ("B763", 15.8), ("B764", 15.8), ("B752", 13.6),
    ("B738", 12.5), ("B739", 12.5), ("B737", 12.5), ("B38M", 12.5), ("B39M", 12.5),
    ("A320", 11.8), ("A321", 11.8), ("A319", 11.8),
    ("A20N", 11.8), ("A21N", 11.8), ("A19N", 11.8),
    ("B733", 11.3), ("B734", 11.3), ("B735", 11.3), ("B736", 12.5),
    ("E190", 10.6), ("E195", 10.6), ("E175", 9.9), ("E170", 9.9), ("E145", 8.0),
    ("CRJ2", 6.2), ("CRJ7", 7.5), ("CRJ9", 7.5),
    ("AT72", 7.7), ("AT75", 7.7), ("DH8D", 8.3), ("MA60", 8.2),
    ("B190", 8.0), ("C25", 4.6), ("C56", 3.4), ("C68", 3.5), ("C17", 3.4),
)


def ac_height_m(ac_type):
    """按机型猜一个机身高度；认不出来按窄体机 12 米算。"""
    t = (ac_type or "").upper()
    for key, h in AC_HEIGHTS_M:
        if t.startswith(key):
            return h
    return 12.0


def project_point_matrix(cam, target, heading, pitch, roll, proj, width, height):
    """用 X-Plane 自己的 3D 投影矩阵做投影（左下原点）。

    为什么不用"按视场角推算"：那样只能处理 FOV 固定、且只有 yaw/pitch 的情况。
    用户一旦用鼠标滚轮放大（X-Plane 是直接改投影矩阵、还会前移镜头），
    推算出来的位置就完全对不上，表现就是"放大以后标签不跟着飞机跑"。
    `sim/graphics/view/projection_matrix_3d` 是 3D 渲染用的那份矩阵，在 2D 绘制阶段
    仍然保留着，官方说明就是给"往 3D 物体上贴文字标签"用的。

    相机 -> 视图空间：X 右、Y 上、-Z 前（OpenGL 右手系），坐标轴由 heading/pitch/roll 构造。
    """
    if not proj or len(proj) < 16:
        return None
    dx = target[0] - cam[0]
    dy = target[1] - cam[1]
    dz = target[2] - cam[2]

    hr = math.radians(heading)
    pr = math.radians(pitch)
    sh, ch = math.sin(hr), math.cos(hr)
    sp, cp = math.sin(pr), math.cos(pr)

    fx, fy, fz = sh * cp, sp, -ch * cp
    rx, ry, rz = ch, 0.0, sh
    ux, uy, uz = -sh * sp, cp, ch * sp

    if roll:
        rr = math.radians(roll)
        cr, sr = math.cos(rr), math.sin(rr)
        rx, ry, rz, ux, uy, uz = (
            rx * cr + ux * sr, ry * cr + uy * sr, rz * cr + uz * sr,
            ux * cr - rx * sr, uy * cr - ry * sr, uz * cr - rz * sr,
        )

    zf = dx * fx + dy * fy + dz * fz
    if zf <= 0.5:
        return None
    xc = dx * rx + dy * ry + dz * rz
    yc = dx * ux + dy * uy + dz * uz
    zc = -zf                       # 视图空间里前方是 -Z

    # 列主序：M[row][col] = m[col*4+row]
    def mul(row):
        return (proj[0 * 4 + row] * xc + proj[1 * 4 + row] * yc +
                proj[2 * 4 + row] * zc + proj[3 * 4 + row])

    cx = mul(0)
    cy = mul(1)
    cw = mul(3)
    if cw <= 1e-6:
        return None
    nx = cx / cw
    ny = cy / cw
    if nx < -1.05 or nx > 1.05 or ny < -1.05 or ny > 1.05:
        return None
    return (nx + 1.0) * 0.5 * width, (ny + 1.0) * 0.5 * height, zf


def project_point(cam, target, heading, pitch, roll, fov_h, fov_v, width, height):
    """世界坐标 → 屏幕像素（左下原点）。在相机背后或屏幕外返回 None。

    cam / target 都是 (x, y, z) 米的局部坐标。
    """
    dx = target[0] - cam[0]
    dy = target[1] - cam[1]
    dz = target[2] - cam[2]

    hr = math.radians(heading)
    pr = math.radians(pitch)
    sh, ch = math.sin(hr), math.cos(hr)
    sp, cp = math.sin(pr), math.cos(pr)

    fx, fy, fz = sh * cp, sp, -ch * cp
    rx, ry, rz = ch, 0.0, sh
    ux, uy, uz = -sh * sp, cp, ch * sp

    if roll:
        rr = math.radians(roll)
        cr, sr = math.cos(rr), math.sin(rr)
        rx, ry, rz, ux, uy, uz = (
            rx * cr + ux * sr, ry * cr + uy * sr, rz * cr + uz * sr,
            ux * cr - rx * sr, uy * cr - ry * sr, uz * cr - rz * sr,
        )

    zc = dx * fx + dy * fy + dz * fz
    if zc <= 0.5:                 # 在相机后面或贴脸，不画
        return None

    xc = dx * rx + dy * ry + dz * rz
    yc = dx * ux + dy * uy + dz * uz

    th = math.tan(math.radians(fov_h) * 0.5)
    tv = math.tan(math.radians(fov_v) * 0.5)
    if th <= 1e-4 or tv <= 1e-4:
        return None

    nx = xc / (zc * th)
    ny = yc / (zc * tv)
    if nx < -1.1 or nx > 1.1 or ny < -1.1 or ny > 1.1:
        return None

    sx = (nx + 1.0) * 0.5 * width
    sy = (ny + 1.0) * 0.5 * height      # 左下原点，y 朝上
    return sx, sy, zc


class Hud(object):
    """在 3D 视野里给每架飞机写标签：航线 + 航班号 + 机型/高度/距离。"""

    COL_MAIN = (1.00, 0.94, 0.42)      # 航班号：亮黄
    COL_MAIN_GND = (0.62, 0.92, 1.00)  # 地面用浅蓝，一眼分清地面/空中
    COL_SUB = (0.90, 0.93, 0.96)       # 第二行：近白
    COL_OUTLINE = (0.02, 0.02, 0.03)

    def __init__(self, xp_mod, mgr, layer, log=print, enabled=True,
                 max_nm=20.0, max_labels=25):
        self.xp = xp_mod
        self.mgr = mgr
        self.layer = layer
        self.log = log
        self.enabled = bool(enabled)
        self.max_nm = float(max_nm)
        self.max_labels = int(max_labels)
        self.drawn = 0
        self._warned = False
        self._logged_once = False
        self._fov_fallback = None      # 记录用的是哪套 FOV 数据，只打一次日志
        self._cam_fail = 0
        self._off_screen = 0
        self._empty_runs = 0
        self._proj_missing = 0

    def _read_proj(self):
        """读 3D 投影矩阵（16 个 float）。读不到返回 None，调用方退回按 FOV 推算。"""
        fn = getattr(self.layer, "read_float_array", None)
        if not callable(fn):
            return None
        try:
            m = fn("sim/graphics/view/projection_matrix_3d", 16)
        except Exception:
            m = None
        if not m or len(m) < 16:
            self._proj_missing += 1
            if self._proj_missing == 300:      # 约 5 秒都没读到才抱怨一次
                self.log("[HUD] 读不到 3D 投影矩阵，退回按视场角推算"
                         "（放大/改 FOV 后标签位置会有偏差）")
            return None
        self._proj_missing = 0
        return m

    def set_enabled(self, flag):
        self.enabled = bool(flag)
        self.log("[HUD] 航班号标签 %s" % ("开启" if self.enabled else "关闭"))

    # ---------------------------------------------------------------- 相机
    def _read_camera(self):
        L = self.layer
        # 窗口尺寸是 int 类型，必须用 read_int（read_float 读 int 会失败并返回 0，
        # 那样这里会一直 return None，标签一帧都画不出来）
        read_int = getattr(L, "read_int", None)
        if read_int:
            w = int(read_int("sim/graphics/view/window_width", 0) or 0)
            h = int(read_int("sim/graphics/view/window_height", 0) or 0)
        else:
            w = int(L.read_float("sim/graphics/view/window_width", 0) or 0)
            h = int(L.read_float("sim/graphics/view/window_height", 0) or 0)
        if w < 64 or h < 64:
            # 窗口还没就绪（加载画面/面板未画）。连续 5 秒都这样就要报出来：
            # window_width 读成 0 会让标签一帧都画不出来，而且完全没有错误提示。
            self._notready = getattr(self, "_notready", 0) + 1
            if self._notready == 300:
                self.log("[HUD] 窗口尺寸读到 %sx%s（太小）：window_width/height 没读上，"
                         "标签无法定位" % (w, h))
            return None
        self._notready = 0
        cam = (L.read_float("sim/graphics/view/view_x", 0.0),
               L.read_float("sim/graphics/view/view_y", 0.0),
               L.read_float("sim/graphics/view/view_z", 0.0))
        hdg = L.read_float("sim/graphics/view/view_heading", 0.0)
        pitch = L.read_float("sim/graphics/view/view_pitch", 0.0)
        roll = L.read_float("sim/graphics/view/view_roll", 0.0)

        # DataRefs.txt 里的真实名字：field_of_view_deg 就是**水平** FOV，
        # 垂直那个叫 vertical_field_of_view_deg（field_of_view_vertical_deg 是多显示器俯仰，别用）
        fov_h = L.read_float("sim/graphics/view/field_of_view_deg", 0.0)
        fov_v = L.read_float("sim/graphics/view/vertical_field_of_view_deg", 0.0)
        if fov_h < 1.0:
            fov_h = 60.0
        if fov_v < 1.0:
            # 没有分向值时按宽高比从水平值推算
            fov_v = math.degrees(2.0 * math.atan(
                math.tan(math.radians(fov_h) * 0.5) * (float(h) / float(w or 1))))
            if self._fov_fallback is None:
                self._fov_fallback = True
                self.log("[HUD] 按水平 %.1f° 推算垂直 %.1f°（窗口 %dx%d）" % (fov_h, fov_v, w, h))
        elif self._fov_fallback is None:
            self._fov_fallback = False
            self.log("[HUD] FOV 水平 %.1f° / 垂直 %.1f°，窗口 %dx%d" % (fov_h, fov_v, w, h))

        return cam, hdg, pitch, roll, fov_h, fov_v, w, h

    # ---------------------------------------------------------------- 绘制
    def draw(self, plat, plon):
        if not self.enabled:
            return 0
        try:
            got = self._read_camera()
        except Exception:
            # 以前这里是静默 return，结果"标签开着但一个字都没有"时日志里毫无线索
            self._cam_err = getattr(self, "_cam_err", 0) + 1
            if self._cam_err == 1:
                import traceback
                self.log("[HUD] 读相机数据异常：\n%s" % traceback.format_exc())
            return 0
        if not got:
            self._cam_fail += 1
            if self._cam_fail == 300:      # 约 5 秒还没相机数据，值得说一句
                self.log("[HUD] 标签开着，但读不到窗口/相机数据（窗口未就绪？）")
            return 0
        self._cam_fail = 0
        cam, hdg, pitch, roll, fov_h, fov_v, w, h = got
        try:
            items = self.mgr.map_items()
        except Exception:
            return 0

        # 优先用 X-Plane 真实的 3D 投影矩阵：滚轮放大/改 FOV/多显示器 frustum 偏移都会自动跟随，
        # 读不到才退回"按视场角推算"。
        proj = self._read_proj()

        from .airports import haversine_nm

        near = []
        for it in items:
            d = haversine_nm(plat, plon, it["lat"], it["lon"])
            if d <= self.max_nm:
                near.append((d, it))
        near.sort(key=lambda t: t[0])

        n = 0
        off = 0
        for d, it in near[:self.max_labels]:
            base = self._anchor(it)
            if base is None:
                continue
            top = (base[0], base[1] + ac_height_m(it.get("ac_type")) + 2.0, base[2])
            p = None
            if proj:
                p = project_point_matrix(cam, top, hdg, pitch, roll, proj, w, h)
            if p is None and not proj:
                p = project_point(cam, top, hdg, pitch, roll, fov_h, fov_v, w, h)
            if not p:
                off += 1
                continue
            sx, sy, _zc = p
            # 从下往上依次是：航班号紧贴机顶、机型/状态/距离、航线（起点-终点）。
            # 航线放最上方一行，按用户要求单独成行，不挤占原来的呼号和状态行。
            self._label(sx, sy + 2, it.get("callsign") or "?",
                        self.COL_MAIN_GND if it.get("on_ground") else self.COL_MAIN,
                        d, outline=True)
            self._label(sx, sy + 15, self._sub(it, d), self.COL_SUB, d, outline=False)
            route = str(it.get("route") or "")
            if route:
                self._label(sx, sy + 28, route, self.COL_SUB, d, outline=False)
            n += 1

        self.drawn = n
        self._off_screen = off
        if n and not self._logged_once:
            self._logged_once = True
            self.log("[HUD] 首次画出 %d 个航班号标签" % n)
        if not n and near:
            self._empty_runs += 1
            if self._empty_runs == 600:      # 约 10 秒连续一架都投不出来
                self.log("[HUD] %d 架飞机在 %.0f nm 内，但全部不在视野/投影失败"
                         % (len(near), self.max_nm))
        else:
            self._empty_runs = 0
        return n

    # ---------------------------------------------------------------- 位置
    def _anchor(self, it):
        """标签锚点：优先用实例摆放时那份局部坐标。"""
        local = it.get("local")
        if local:
            try:
                return (float(local[0]), float(local[1]), float(local[2]))
            except Exception:
                return None
        try:
            return self.layer.world_to_local(
                it["lat"], it["lon"], float(it.get("alt_ft") or 0.0) * 0.3048)
        except Exception:
            return None

    # ---------------------------------------------------------------- 文字
    def _label(self, sx, sy, text, rgb, dist_nm, outline=True):
        """画一行字；先描一圈黑边再写正字，亮机坪上也看得清。"""
        if not text:
            return False
        # 比例字体大致 7 像素一个字宽，用来把文字在飞机正中左右居中
        half = int(round(len(text) * 7.2 * 0.5))
        x = int(sx) - half
        y = int(sy)
        if dist_nm <= 6.0:
            dim = 1.00
        elif dist_nm <= 12.0:
            dim = 0.80
        else:
            dim = 0.62
        col = (rgb[0] * dim, rgb[1] * dim, rgb[2] * dim)
        try:
            if outline:
                # 只描上下左右 4 个方向：XPLMDrawString 每次调用都有开销，
                # 对角 8 方向在大机场（20+ 架）会明显拖帧
                for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    self.xp.drawString(self.COL_OUTLINE, x + dx, y + dy, text, None, self._font())
            self.xp.drawString(col, x, y, text, None, self._font())
            return True
        except Exception:
            if not self._warned:
                self._warned = True
                self.log("[HUD] drawString 失败（详见 XPPython3.log）")
            return False

    def _font(self):
        try:
            return self.xp.Font_Proportional
        except Exception:
            return 6

    @staticmethod
    def _sub(it, dist_nm):
        """第二行：机型 + 高度（或滑行状态/跑道/机位）+ 距离。

        只能用纯 ASCII：XPLMDrawString 走的是单字节字体，写中文会变成乱码方块。
        """
        from .traffic import ground_label
        ac = (it.get("ac_type") or "").strip() or "---"
        if it.get("on_ground"):
            return "%s  %s  %.1fnm" % (ac, ground_label(it), dist_nm)
        alt = int(it.get("alt_ft") or 0)
        return "%s  %dft  %.1fnm" % (ac, alt, dist_nm)
