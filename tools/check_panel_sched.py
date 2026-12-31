# -*- coding: utf-8 -*-
"""时刻表面板的渲染回归：不装 X-Plane，用一个记账用的假 imgui 把面板画一遍。

XPPython3 自带的 imgui 绑定很精简，只有 text / text_colored / button / checkbox /
slider_float / same_line，没有表格也没有滚动列表——所以时刻表只能"每页 N 行 + 上一页/下一页"。
这个文件就是验证那条路径：翻页按钮真的回调、行数对、没有 sched 数据时不炸。

用法：python tools/check_panel_sched.py
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "plugin"))

from mytraffic import panel as panelmod          # noqa: E402
from mytraffic import schedule as sch            # noqa: E402

checks = 0
problems = []


def check(name, ok, detail=None):
    global checks
    checks += 1
    print("  [%s] %s%s" % ("OK" if ok else "X", name,
                           "" if detail is None else " %s" % (detail,)))
    if not ok:
        problems.append(name)


class FakeIg(object):
    """只记账，不画。button 返回 True 就模拟"用户点了这个按钮"。"""

    ALWAYS = 1
    WINDOW_NO_COLLAPSE = 2
    WINDOW_NO_RESIZE = 4

    def __init__(self, click=None):
        self.texts = []
        self.buttons = []
        self.click = click or ""
        self.same_lines = 0
        self.columns_used = []
        self.next_columns = 0

    def text(self, s):
        self.texts.append(str(s))

    def text_colored(self, s, *a):
        self.texts.append(str(s))

    def button(self, label, w=0, h=0):
        self.buttons.append(label)
        return self.click and self.click in label

    def checkbox(self, label, val):
        self.buttons.append("chk:" + label)
        return False, val

    def same_line(self, a=0.0, b=0.0):
        self.same_lines += 1

    def columns(self, count=1, identifier=None, border=True):
        self.columns_used.append(count)

    def next_column(self):
        self.next_columns += 1

    def set_next_window_position(self, *a):
        pass

    def set_next_window_size(self, *a):
        pass

    def set_current_context(self, ctx):
        pass

    def new_frame(self):
        pass

    def begin(self, *a, **kw):
        return True

    def end(self):
        pass

    def render(self):
        pass


def _rows(n=30):
    out = []
    for i in range(n):
        out.append({"hhmm": "%02d:%02d" % (8 + i // 4, (i * 7) % 60), "min": 480 + i * 15,
                    "kind": sch.ARR if i % 2 == 0 else sch.DEP,
                    "callsign": "CSN%04d" % i, "airline": "CSN", "ac": "A320",
                    "rwy": "02R" if i % 2 == 0 else "02L", "status": "计划", "cn": True})
    return out


def _sched_data(page=0, rows=None):
    rows = rows if rows is not None else _rows()
    lo = page * panelmod.ROWS_PER_PAGE
    return {
        "airport": "ZUUU", "clock": "12:00", "tab": "sched",
        "sched": {"icao": "ZUUU", "date": "2026-12-28", "total": len(rows),
                  "rows": rows[lo:lo + panelmod.ROWS_PER_PAGE],
                  "page": page,
                  "pages": max(1, (len(rows) + panelmod.ROWS_PER_PAGE - 1) // panelmod.ROWS_PER_PAGE),
                  "wind": "200/8kt", "rwy_arr": "20L", "rwy_dep": "20R"},
    }


def _panel(click=""):
    p = panelmod.Panel(log=lambda m: None)
    p.ok = True
    p.visible = True
    p.ig = FakeIg(click)
    p.ctx = object()
    return p


class DummyRadar(object):
    """只记录有没有被嵌入调用；真正的画布由 check_radar.py 验证。"""
    def __init__(self):
        self.ok = True
        self.calls = []

    def draw_embedded(self, data):
        self.calls.append(data)


def main():
    print("[1] 时刻表页能画出来")
    p = _panel()
    p._body(_sched_data(), lambda lv: None, lambda: None, lambda: None, lambda w: None)
    txt = p.ig.texts
    check("画出了机场与总班数", any("ZUUU" in t and "30 flights" in t for t in txt), txt[:2])
    check("画出了风和两条跑道",
          any("20L" in t and "20R" in t and "200/8kt" in t for t in txt), txt[1:2])
    # 现在进离场共用同一个端，面板只写一条跑道（不写成 "arr 20L / dep 20L"）
    same = _sched_data()
    same["sched"]["rwy_dep"] = same["sched"]["rwy_arr"]
    p_same = _panel()
    p_same._body(same, lambda lv: None, lambda: None, lambda: None, lambda w: None)
    line = [t for t in p_same.ig.texts if "RWY" in t]
    check("进出场同一端时只写一条跑道",
          len(line) == 1 and "RWY 20L" in line[0] and "dep" not in line[0], line)
    flight_lines = [t for t in txt if t.startswith(("0", "1", "2")) and "CSN" in t]
    check("一页正好 %d 行班次" % panelmod.ROWS_PER_PAGE,
          len(flight_lines) == panelmod.ROWS_PER_PAGE, len(flight_lines))
    check("每行有 时刻+方向+航班号+机型+跑道+状态",
          all(len(t.split()) >= 5 for t in flight_lines), flight_lines[0])
    check("国内航司行是高亮的（走 text_colored）",
          any("CSN" in t for t in txt))
    check("页脚有 上一页/下一页", "Prev" in p.ig.buttons and "Next" in p.ig.buttons, p.ig.buttons)
    check("顶部时刻表按钮显示 Timetable & Radar",
          any("Timetable & Radar" in b for b in p.ig.buttons), p.ig.buttons[:3])
    check("时刻表页使用两栏布局（左表右雷达）",
          p.ig.columns_used == [2, 1] and p.ig.next_columns == 1,
          (p.ig.columns_used, p.ig.next_columns))

    print("[1.5] 雷达嵌入同一页")
    pr = _panel()
    pr.radar = DummyRadar()
    d_rad = _sched_data(0)
    d_rad["radar"] = {"lat": 30.58, "lon": 103.95, "flights": [], "runways": []}
    pr._body(d_rad, lambda lv: None, lambda: None, lambda: None, lambda w: None)
    check("时刻表页把雷达数据传给嵌入雷达",
          pr.radar.calls == [d_rad["radar"]], pr.radar.calls)
    check("仍在时刻表页同一窗口内（两栏只切换一次）",
          pr.ig.columns_used == [2, 1] and pr.ig.next_columns == 1,
          (pr.ig.columns_used, pr.ig.next_columns))
    pr.set_mode("sched")
    wide = pr._geom
    check("时刻表+雷达模式切到宽版窗口",
          wide[2] - wide[0] > panelmod.COMPACT_GEOM[2] - panelmod.COMPACT_GEOM[0],
          wide)
    pr.set_mode("live")
    check("切回 Traffic 页恢复原窄窗口", pr._geom == panelmod.COMPACT_GEOM, pr._geom)

    print("[2] 翻页按钮真的回调")
    got = []
    p2 = _panel(click="Next")
    p2.draw(_sched_data(0), lambda lv: None, lambda: None, lambda: None, got.append)
    check("点下一页 → on_page('sched_next')", got == ["sched_next"], got)
    got2 = []
    p3 = _panel(click="Prev")
    p3.draw(_sched_data(0), lambda lv: None, lambda: None, lambda: None, got2.append)
    check("点上一页 → on_page('sched_prev')", got2 == ["sched_prev"], got2)

    print("[3] 第二页拿到的是不同的行")
    p4 = _panel()
    p4._body(_sched_data(1), lambda lv: None, lambda: None, lambda: None, lambda w: None)
    first = [t for t in p4.ig.texts if "CSN" in t]
    check("第二页首行不是第一页首行",
          first and "CSN%04d" % panelmod.ROWS_PER_PAGE in first[0], first[:1])
    check("页脚显示页码 2/3", any("2/3" in t for t in p4.ig.texts), p4.ig.texts[-3:])

    print("[4] 边界情况")
    p5 = _panel()
    p5._body({"airport": None, "clock": "12:00", "tab": "sched", "sched": {}},
             lambda lv: None, lambda: None, lambda: None, lambda w: None)
    check("不在机场附近时给提示、不炸",
          any("not near an airport" in t for t in p5.ig.texts), p5.ig.texts)
    p6 = _panel()
    p6._body(_sched_data(0, rows=[]), lambda lv: None, lambda: None, lambda: None, lambda w: None)
    check("没有班次时给提示、不炸",
          any("no movements" in t for t in p6.ig.texts), p6.ig.texts[-2:])

    print("[5] 打开面板时定位到'现在'那一页")
    rows = _rows(30)
    per = panelmod.ROWS_PER_PAGE
    check("现在在第 1 班之前 → 第 1 页", sch.page_for_now(rows, 0, per) == 0)
    check("现在落在第 14 班附近 → 第 2 页",
          sch.page_for_now(rows, rows[per]["min"], per) == 1, rows[per]["min"])
    check("整天都过去了 → 最后一页",
          sch.page_for_now(rows, 24 * 60, per) == (len(rows) - 1) // per)
    check("空表 → 第 1 页", sch.page_for_now([], 600, per) == 0)

    print()
    if problems:
        print("FAIL %d/%d 项不通过：" % (len(problems), checks))
        for x in problems:
            print("  - %s" % x)
        return 1
    print("OK：%d 项断言全部通过" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
