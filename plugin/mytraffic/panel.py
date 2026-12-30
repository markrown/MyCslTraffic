# -*- coding: utf-8 -*-
"""游戏内 ImGui 面板（走 XPPython3 官方 xp_imgui 窗口）。

这里有两个曾经把面板彻底弄死的坑，写下来免得再退回去：

1) imgui 每帧必须有人把 ``io.display_size`` 设成实际绘制区大小。
   裸调 ``new_frame()`` 而不设，ImGui 会在 NewFrame 里直接断言
   ``Invalid DisplaySize value!`` —— 插件早期就是这样，真机画了 5 帧后
   自己把面板停用，用户看到的是"面板和时刻表都开不了"。
2) ``imgui.render()`` 只生成 draw data，**不会往屏幕上画一个像素**，
   必须再由 XPRenderer（OpenGL 固定管线）提交 GL 才是真正的渲染。
   所以"面板看得见"只能靠 ``xp_imgui.Window``：它建一个 X-Plane 窗口，
   每帧读窗口几何设 display_size，并用 XPRenderer 渲染，还负责鼠标点击。

于是在真机上：
  每帧的活由 ``xp_imgui`` 的窗口绘制回调 ``_draw`` 干（begin/end/render 都由它管），
  PI 的 draw_cb 里调 ``draw()`` 只是"喂数据"，不再自己 new_frame。

在没有 ``XPPython3.xp_imgui`` 的环境里（离线自检脚本），``draw()`` 退化成
直接调 ``_body`` 画一遍 —— 只是让假 imgui 记账，用来验证控件和回调接线。
"""
from __future__ import annotations

LEVELS = (
    ("low", "Low 5"),
    ("medium", "Med 15"),
    ("high", "High 25"),
    ("ultra", "Ultra 35"),
)
# 面板字面量一律用英文：ImGui 默认字体只有 ASCII 字形，
# 中文会整片显示成方块（菜单是 X-Plane 自己的字体，所以菜单仍可中文）。
STATE_LABEL = {
    "approach": "APP",
    "departure": "DEP",
    "gate": "GND",
    "overfly": "OVF",
}
KIND_TAG = {"ARR": "A", "DEP": "D"}
# schedule.status_of 给的是中文状态，面板上换成英文
STATUS_EN = {
    "已落地": "LANDED",
    "进近": "APPROACH",
    "计划": "SCHED",
    "已起飞": "DEPARTED",
    "离场": "DEPARTING",
}
ROWS_PER_PAGE = 13


class Panel(object):
    def __init__(self, log=print):
        self.log = log
        self.ig = None          # imgui 模块
        self.xp = None          # XPPython3.xp
        self.xp_imgui = None    # XPPython3.xp_imgui
        self.ok = False         # imgui 本身可用（可直绘 / 可画控件）
        self.can_window = False  # 能建真正的 XP 窗口（真机才 True）
        self.win = None
        self.visible = False
        self._geom = (24, 706, 464, 120)   # left, top, right, bottom（XP 像素坐标，原点左下）
        self._get_data = None
        self._cbs = (None, None, None, None)   # on_level / on_overlay / on_motion / on_page
        self._errors = 0
        self._warned = 0
        self._said_no_window = False

    # ------------------------------------------------------------ 初始化
    def init(self):
        try:
            import imgui
        except Exception as exc:
            self.log("[PANEL] 这版 XPPython3 没带 imgui 绑定，面板不可用（状态行仍可用）: %s" % exc)
            return False
        self.ig = imgui
        self.ok = True
        try:
            from XPPython3 import xp as xpmod
            from XPPython3 import xp_imgui as xpimgui
        except Exception as exc:
            self.log("[PANEL] 拿不到 xp_imgui（多半缺 PyOpenGL），面板只能用屏幕文字兜底: %s" % exc)
            return True
        self.xp = xpmod
        self.xp_imgui = xpimgui
        self.can_window = True
        self.log("[PANEL] ImGui 面板就绪（xp_imgui 窗口 + XPRenderer）")
        return True

    # ------------------------------------------------------------ 接线
    def bind(self, get_data, on_level, on_overlay, on_motion, on_page):
        """真机上数据每帧现取，所以只存一个取数函数和四个回调。"""
        self._get_data = get_data
        self._cbs = (on_level, on_overlay, on_motion, on_page)

    # ------------------------------------------------------------ 显示 / 隐藏
    def show(self):
        if not self.ok:
            return False
        if not self.can_window:
            if not self._said_no_window:
                self._said_no_window = True
                self.log("[PANEL] 没有 xp_imgui 窗口，改用屏幕文字显示（仍可用 CSV 导出）")
            return False
        if self.win is None and not self._create():
            return False
        try:
            self.xp.setWindowIsVisible(self.win.windowID, 1)
            self.xp.bringWindowToFront(self.win.windowID)
        except Exception as exc:
            self.log("[PANEL] 显示窗口失败: %s" % exc)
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
            self.log("[PANEL] 隐藏窗口失败: %s" % exc)

    def _create(self):
        try:
            left, top, right, bottom = self._geom
            self.win = self.xp_imgui.Window(
                left, top, right, bottom, 0, self._draw,
                refCon=None, decoration=1, layer=1)
            try:
                self.win.setTitle("MyCslTraffic")
            except Exception:
                pass
            return True
        except Exception:
            import traceback
            self.win = None
            self.log("[PANEL] 建 ImGui 窗口失败（屏幕文字兜底仍可用）:\n%s" % traceback.format_exc())
            return False

    def revive(self):
        """面板被判定坏掉之后的复活入口：把窗口整个拆了重建。"""
        self._errors = 0
        self._warned = 0
        self._delete_window()
        if self.can_window:
            self.visible = bool(self.show())
        return self.win is not None

    def delete(self):
        self._delete_window()

    def _delete_window(self):
        win, self.win = self.win, None
        self.visible = False
        if win is None:
            return
        try:
            win.delete()
        except Exception as exc:
            self.log("[PANEL] 销毁窗口失败: %s" % exc)

    # ------------------------------------------------------------ 每帧绘制
    def draw(self, data, on_level, on_overlay, on_motion, on_page=None):
        """真机上什么都不做：xp_imgui 的窗口回调会画。

        没有真窗口时（离线自检）退化成一帧直绘，让假 imgui 记账。
        """
        if not self.ok:
            return
        if self.win is not None:
            return
        ig = self.ig
        try:
            self._cbs = (on_level, on_overlay, on_motion, on_page)
            ig.begin("MyCslTraffic", 0)
            self._body(data, on_level, on_overlay, on_motion, on_page)
            ig.end()
        except Exception as exc:
            self._fail(exc)

    def _draw(self, _windowID=None, _refCon=None):
        """xp_imgui 的窗口绘制回调：imgui 已经 new_frame 且 begin 过了。"""
        if not self.ok:
            return
        try:
            data = self._get_data() if self._get_data else {}
            on_level, on_overlay, on_motion, on_page = self._cbs
            self._body(data, on_level, on_overlay, on_motion, on_page)
            self._errors = 0
        except Exception as exc:
            self._fail(exc)

    def _fail(self, exc):
        self._errors += 1
        if self._warned < 3:
            self._warned += 1
            self.log("[PANEL] 绘制失败（第 %d 次）: %s" % (self._errors, exc))
        if self._errors >= 5:
            self._errors = 0
            self._warned = 0
            self.log("[PANEL] 连续失败，重建一次窗口（不用重启游戏）")
            self._delete_window()

    # ------------------------------------------------------------ 内容
    def _body(self, d, on_level, on_overlay, on_motion, on_page=None):
        ig = self.ig

        ig.text_colored("MyCslTraffic  |  AI Traffic", 0.62, 0.86, 1.0, 1.0)
        tab = d.get("tab") or "live"
        if ig.button(("* Traffic" if tab == "live" else "Traffic"), 100, 0) and on_page:
            on_page("live")
        ig.same_line(0.0, 4.0)
        if ig.button(("* Timetable" if tab == "sched" else "Timetable"), 100, 0) and on_page:
            on_page("sched")
        ig.text("Airport: %s    Local: %s"
                % (d.get("airport") or "no airport nearby", d.get("clock") or "--:--"))

        if tab == "sched":
            self._sched_body(d, on_page)
            return

        ig.text("Aircraft: %d active / %d limit    CSL: %d    Missing: %d"
                % (d.get("shown", 0), d.get("limit", 0),
                   d.get("csl", 0), d.get("missing", 0)))
        ig.text("----------------------------------------")

        ig.text("Traffic level")
        for i, (lv, label) in enumerate(LEVELS):
            if i:
                ig.same_line(0.0, 4.0)
            text = ("* " if lv == d.get("level") else "") + label
            if ig.button(text, 92, 0) and on_level:
                on_level(lv)

        ig.text("Aircraft near you (nearest first)")
        flights = d.get("flights") or []
        if not flights:
            ig.text("(no aircraft right now)")
        for f in flights[:12]:
            line = "%s  %s %s  %s" % (
                f["callsign"], f["airline"], f["type"],
                STATE_LABEL.get(f["state"], f["state"]))
            if f.get("route"):
                line += "  " + f["route"]      # 起飞机场-到达机场（ASCII，面板字体没有箭头）
            line += "  %.1f nm" % f["dist_nm"]
            if f["cn"]:
                ig.text_colored(line, 1.0, 0.84, 0.36, 1.0)   # 国内航司高亮
            else:
                ig.text(line)
        if len(flights) > 12:
            ig.text("... %d more (nearest 12 shown)" % (len(flights) - 12))

        ig.text("----------------------------------------")
        ig.text("Display options")
        changed, _ = ig.checkbox("Status line (bottom left)", bool(d.get("overlay")))
        if changed and on_overlay:
            on_overlay()
        changed, _ = ig.checkbox("Slow drift", bool(d.get("motion")))
        if changed and on_motion:
            on_motion()
        # TCAS 只读显示（开关在菜单里）：显示成一行，避免面板再多接一个回调
        tcas = d.get("tcas") or "off"
        if tcas.startswith("ON"):
            ig.text_colored("TCAS " + tcas, 0.45, 0.95, 0.55, 1.0)
        else:
            ig.text("TCAS: off")
        ig.text("More toggles: Plugins > MyCslTraffic")

    def _sched_body(self, d, on_page=None):
        """进离港时刻表页：每页 ROWS_PER_PAGE 班，按时刻排序。"""
        ig = self.ig
        s = d.get("sched") or {}
        if not s.get("icao"):
            ig.text("(no timetable: not near an airport)")
            ig.text("")
            ig.text("Fly within 15 nm of an airport")
            return
        ig.text_colored("%s  %s  %d flights" % (s["icao"], s.get("date") or "", s.get("total") or 0),
                        0.62, 0.86, 1.0, 1.0)
        # 进离场共用同一条跑道时只写一条，免得看成"arr 20L / dep 20L"这种废话
        a, dp = s.get("rwy_arr") or "-", s.get("rwy_dep") or "-"
        if a == dp:
            ig.text("wind %s   RWY %s" % (s.get("wind") or "-", a))
        else:
            ig.text("wind %s   RWY arr %s / dep %s" % (s.get("wind") or "-", a, dp))
        ig.text("----------------------------------------")
        ig.text("TIME  A/D  CALLSIGN  TYPE  ROUTE       RUNWAY  STATUS")
        rows = s.get("rows") or []
        if not rows:
            ig.text("(no movements in this window)")
            return
        for r in rows:
            line = "%s %s %-8s %-4s %-10s %-3s %s" % (
                r["hhmm"], KIND_TAG.get(r["kind"], "?"), r["callsign"], r["ac"],
                r.get("route") or "-", r["rwy"] or "--",
                STATUS_EN.get(r["status"], r["status"]))
            if r.get("cn"):
                ig.text_colored(line, 1.0, 0.84, 0.36, 1.0)
            else:
                ig.text(line)
        ig.text("----------------------------------------")
        page = int(s.get("page") or 0)
        pages = int(s.get("pages") or 1)
        if ig.button("Prev", 70, 0) and on_page:
            on_page("sched_prev")
        ig.same_line(0.0, 4.0)
        ig.text("%d/%d" % (page + 1, pages))
        ig.same_line(0.0, 4.0)
        if ig.button("Next", 70, 0) and on_page:
            on_page("sched_next")
        ig.text("runways follow live wind")
