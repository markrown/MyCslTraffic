# -*- coding: utf-8 -*-
"""MyCslTraffic 航班池编辑器（Tkinter，独立小工具，不需要进 X-Plane）。

定位：
- 只维护 plugin/flight_pools 下的机场 JSON 池 + 全局保底池；
- 字段、校验、筛选、打分全部复用插件里的 mytraffic 模块，所以"预览结果 = 游戏里出现的飞机"；
- 位置优先用"相对机场：方位 + 距离 + 离地高度"，不用手查经纬度。

启动：python editor/editor.py
"""
from __future__ import annotations

import json
import os
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, "plugin")
sys.path.insert(0, PLUGIN)

from mytraffic import airports as ap        # noqa: E402
from mytraffic import config as cfgmod      # noqa: E402
from mytraffic import csl as cslmod         # noqa: E402
from mytraffic import pool as poolmod       # noqa: E402
import fill as fillmod                      # noqa: E402

POOL_DIR = os.path.join(PLUGIN, "flight_pools")
CFG, _CFG_SRC = cfgmod.load_config(PLUGIN)
TABLE = ap.load_airports(os.path.join(PLUGIN, "data", "airport_list.json"))
# 起讫机场的下拉：就是机场表里这批国内主流机场（和运行时校验用同一份表）
AIRPORT_CODES = sorted(TABLE)

STATE_ITEMS = ["approach", "departure", "gate", "overfly"]
STATE_TEXT = {"approach": "进近", "departure": "离场", "gate": "停机位", "overfly": "飞越"}
LEVELS = ["low", "medium", "high", "ultra"]
LEVEL_TEXT = {"low": "低流量 (5)", "medium": "中流量 (15)", "high": "高流量 (25)", "ultra": "极高 (35)"}


def airport_choices():
    out = ["fallback_pool  全局保底池（跟随当前机场）"]
    for icao, item in sorted(TABLE.items()):
        out.append("%s  %s%s" % (icao, item[0], "（%s）" % item[1] if item[1] else ""))
    return out


def choice_icao(text):
    return (text or "").split()[0] if text else ""


class Editor(object):
    def __init__(self, root):
        self.root = root
        self.root.title("MyCslTraffic 航班池编辑器")
        self.root.minsize(1000, 660)

        self.pool = poolmod.new_pool("ZUUU", TABLE["ZUUU"][0])
        self.pool_path = ""
        self.dirty = False
        self.csl_index = cslmod.CslIndex()
        self.csl_loaded = False
        self.current_index = -1
        self.last_fill_msg = ""

        self._build_menu()
        self._build_layout()
        self._autoload()
        self._refresh_tree()
        self.run_preview()
        self._update_title()
        self._fit_window()

    def _fit_window(self):
        """按控件实际需要和屏幕大小定窗口，保证内容不被裁。"""
        self.root.update_idletasks()
        req_w = self.root.winfo_reqwidth()
        req_h = self.root.winfo_reqheight()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w = min(max(req_w + 8, 1100), int(sw * 0.94))
        h = min(max(req_h + 8, 700), int(sh * 0.90))
        self.root.geometry("%dx%d+%d+%d" % (w, h, max(0, (sw - w) // 2), max(0, (sh - h) // 3)))
        self.root.minsize(min(1000, w), min(660, h))

    def _autoload(self):
        """启动时自动载入一个有数据的机场池，免得用户对着空列表发呆。"""
        order = ["ZUUU", "ZUTF", "ZUCK", "ZSPD", "ZBAA"]
        for icao in order:
            path = os.path.join(POOL_DIR, "%s.json" % icao)
            if not os.path.isfile(path):
                continue
            data, err = poolmod.load_pool(path)
            if err or not data.get("flights"):
                continue
            self.pool = data
            self.pool_path = path
            self.airport_var.set(self._airport_label(icao))
            self.path_var.set(os.path.relpath(path, ROOT))
            self.set_status("已载入 %s，共 %d 条（改完记得保存）"
                            % (icao, len(data["flights"])))
            return

    # ------------------------------------------------------------ 菜单
    def _build_menu(self):
        bar = tk.Menu(self.root)

        m_file = tk.Menu(bar, tearoff=0)
        m_file.add_command(label="新建 / 打开机场池…", command=self.open_pool)
        m_file.add_command(label="保存 (Ctrl+S)", command=self.save_pool)
        m_file.add_command(label="另存为…", command=self.save_pool_as)
        m_file.add_separator()
        m_file.add_command(label="退出", command=self.on_close)
        bar.add_cascade(label="文件", menu=m_file)

        m_tool = tk.Menu(bar, tearoff=0)
        m_tool.add_command(label="随机填充航班…", command=self.random_fill)
        m_tool.add_separator()
        m_tool.add_command(label="扫描 X-CSL 索引…", command=self.scan_csl)
        m_tool.add_command(label="重算国内航司标记", command=self.batch_cn_flag)
        m_tool.add_command(label="检查本地模型匹配情况", command=self.check_matching)
        bar.add_cascade(label="工具", menu=m_tool)

        m_help = tk.Menu(bar, tearoff=0)
        m_help.add_command(label="字段说明", command=self.show_help)
        bar.add_cascade(label="帮助", menu=m_help)

        self.root.config(menu=bar)
        self.root.bind("<Control-s>", lambda e: self.save_pool())

    # ------------------------------------------------------------ 布局
    def _build_layout(self):
        top = ttk.Frame(self.root, padding=(8, 6))
        top.pack(fill="x")

        ttk.Label(top, text="机场池：").pack(side="left")
        self.airport_var = tk.StringVar(value=self._airport_label("ZUUU"))
        self.airport_box = ttk.Combobox(top, textvariable=self.airport_var, values=airport_choices(),
                                        width=30, state="readonly")
        self.airport_box.pack(side="left", padx=(0, 6))
        self.airport_box.bind("<<ComboboxSelected>>", lambda e: self.open_pool())

        ttk.Button(top, text="打开", command=self.open_pool).pack(side="left", padx=2)
        ttk.Button(top, text="保存", command=self.save_pool).pack(side="left", padx=2)
        ttk.Button(top, text="另存为", command=self.save_pool_as).pack(side="left", padx=2)

        self.path_var = tk.StringVar(value="(未保存)")
        ttk.Label(top, textvariable=self.path_var, foreground="#666").pack(side="left", padx=12)

        body = ttk.Panedwindow(self.root, orient="horizontal")
        body.pack(fill="both", expand=True, padx=8, pady=(0, 4))

        # -------- 左：列表
        left = ttk.Frame(body)
        body.add(left, weight=3)

        cols = ("callsign", "airline", "type", "route", "state", "hours", "pos", "alt", "cn", "on")
        heads = ("呼号", "航司", "机型", "航线", "状态", "时段", "定位", "高度ft", "国内", "启用")
        widths = (86, 52, 50, 92, 52, 54, 100, 50, 36, 36)
        self.tree = ttk.Treeview(left, columns=cols, show="headings", selectmode="browse")
        for c, h, w in zip(cols, heads, widths):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=w, anchor="center")
        vsb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

        bar2 = ttk.Frame(left)
        bar2.pack(fill="x")
        ttk.Button(bar2, text="新增航班", command=self.add_flight).pack(side="left", padx=2)
        ttk.Button(bar2, text="复制选中", command=self.dup_flight).pack(side="left", padx=2)
        ttk.Button(bar2, text="随机填充…", command=self.random_fill).pack(side="left", padx=2)
        ttk.Button(bar2, text="删除选中", command=self.del_flight).pack(side="left", padx=2)
        ttk.Button(bar2, text="上移", command=lambda: self.move(-1)).pack(side="left", padx=2)
        ttk.Button(bar2, text="下移", command=lambda: self.move(1)).pack(side="left", padx=2)

        # -------- 右：表单 + 预览
        right = ttk.Frame(body)
        body.add(right, weight=2)

        form = ttk.LabelFrame(right, text="航班字段", padding=8)
        form.pack(fill="x")

        self.vars = {}
        self.widgets = {}

        def add_row(parent, label, key, width=13, kind="entry", values=None, editable=False):
            row = ttk.Frame(parent)
            row.pack(fill="x", pady=2)
            ttk.Label(row, text=label, width=9).pack(side="left")
            if kind == "combo":
                var = tk.StringVar()
                w = ttk.Combobox(row, textvariable=var, values=values, width=width,
                                 state="normal" if editable else "readonly")
            else:
                var = tk.StringVar()
                w = ttk.Entry(row, textvariable=var, width=width)
            w.pack(side="left", fill="x", expand=True)
            self.vars[key] = var
            self.widgets[key] = w
            return w

        add_row(form, "呼号", "callsign")
        add_row(form, "航司码", "airline_icao")
        add_row(form, "机型", "ac_type")
        # 起讫机场：填了之后进近/离场的方位由它们决定（下拉可点，也能直接敲 ICAO）
        add_row(form, "起飞", "dep_icao", width=10, kind="combo",
                values=AIRPORT_CODES, editable=True)
        add_row(form, "到达", "arr_icao", width=10, kind="combo",
                values=AIRPORT_CODES, editable=True)
        add_row(form, "状态", "state", kind="combo", values=[STATE_TEXT[s] for s in STATE_ITEMS])
        add_row(form, "时段", "hours")   # 输入 "7-22" 或 "0-24"

        row = ttk.Frame(form)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text="定位方式", width=9).pack(side="left")
        self.anchor_var = tk.StringVar(value="相对机场")
        w = ttk.Combobox(row, textvariable=self.anchor_var, values=["相对机场", "绝对坐标"],
                         width=12, state="readonly")
        w.pack(side="left", fill="x", expand=True)
        w.bind("<<ComboboxSelected>>", lambda e: self._sync_anchor_widgets())
        self.vars["anchor"] = self.anchor_var

        add_row(form, "方位°", "bearing")
        add_row(form, "距离nm", "dist_nm")
        add_row(form, "离地ft", "alt_agl_ft")
        add_row(form, "纬度", "lat")
        add_row(form, "经度", "lon")
        add_row(form, "航向°", "heading")
        add_row(form, "速度kt", "speed_kts")

        row = ttk.Frame(form)
        row.pack(fill="x", pady=2)
        self.cn_var = tk.BooleanVar(value=True)
        self.en_var = tk.BooleanVar(value=True)
        ttk.Label(row, text="标记", width=9).pack(side="left")
        ttk.Checkbutton(row, text="国内航司", variable=self.cn_var).pack(side="left")
        ttk.Checkbutton(row, text="启用", variable=self.en_var).pack(side="left", padx=10)

        row = ttk.Frame(form)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text="备注", width=9).pack(side="left")
        self.note_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.note_var).pack(side="left", fill="x", expand=True)

        ttk.Button(form, text="把表单写回这条航班", command=self.apply_form).pack(fill="x", pady=(8, 2))

        self.geo_var = tk.StringVar(value="")
        ttk.Label(form, textvariable=self.geo_var, foreground="#555", wraplength=380,
                  justify="left").pack(fill="x", pady=(4, 0))

        prev = ttk.LabelFrame(right, text="预览：这个时段会出现哪些飞机", padding=8)
        prev.pack(fill="both", expand=True, pady=(6, 0))

        prow = ttk.Frame(prev)
        prow.pack(fill="x")
        ttk.Label(prow, text="模拟小时").pack(side="left")
        self.hour_var = tk.DoubleVar(value=10.0)
        ttk.Spinbox(prow, from_=0, to=23.5, increment=0.5, textvariable=self.hour_var,
                    width=6, command=self.run_preview).pack(side="left", padx=4)
        ttk.Label(prow, text="档位").pack(side="left", padx=(8, 0))
        self.level_var = tk.StringVar(value=LEVEL_TEXT["medium"])
        lb = ttk.Combobox(prow, textvariable=self.level_var,
                          values=[LEVEL_TEXT[l] for l in LEVELS], width=12, state="readonly")
        lb.pack(side="left", padx=4)
        lb.bind("<<ComboboxSelected>>", lambda e: self.run_preview())
        ttk.Button(prow, text="重新预览", command=self.run_preview).pack(side="left", padx=6)

        self.preview_text = tk.Text(prev, height=13, width=72, wrap="none", font=("Consolas", 9))
        xsb_prev = ttk.Scrollbar(prev, orient="horizontal", command=self.preview_text.xview)
        self.preview_text.configure(xscrollcommand=xsb_prev.set)
        self.preview_text.pack(fill="both", expand=True, pady=(6, 0))
        xsb_prev.pack(fill="x")

        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(self.root, textvariable=self.status_var, relief="sunken", anchor="w").pack(
            fill="x", side="bottom")

        self._sync_anchor_widgets()

    # ------------------------------------------------------------ 工具
    def _airport_label(self, icao):
        item = TABLE.get(icao)
        if not item:
            return icao
        return "%s  %s%s" % (icao, item[0], "（%s）" % item[1] if item[1] else "")

    def _update_title(self):
        name = self.pool.get("airport_icao", "")
        star = " *未保存" if self.dirty else ""
        self.root.title("MyCslTraffic 航班池编辑器 — %s（%d 条）%s"
                        % (name, len(self.pool.get("flights", [])), star))

    def _sync_anchor_widgets(self):
        rel = self.anchor_var.get() == "相对机场"
        for key in ("bearing", "dist_nm", "alt_agl_ft"):
            self.widgets[key].configure(state="normal" if rel else "disabled")
        for key in ("lat", "lon"):
            self.widgets[key].configure(state="disabled" if rel else "normal")

    def set_status(self, msg):
        self.status_var.set(msg)

    # ------------------------------------------------------------ 池操作
    def open_pool(self):
        icao = choice_icao(self.airport_var.get())
        if not icao:
            return
        path = os.path.join(POOL_DIR, "%s.json" % icao)
        if os.path.isfile(path):
            data, err = poolmod.load_pool(path)
            if err:
                messagebox.showerror("打开失败", err)
                return
            self.pool = data
            self.pool_path = path
            self.path_var.set(os.path.relpath(path, ROOT))
        else:
            if not messagebox.askyesno("新建池", "%s 还没有航班池，新建一个？" % icao):
                return
            self.pool = poolmod.new_pool(icao, TABLE.get(icao, (icao,))[0])
            self.pool_path = path
            self.path_var.set(os.path.relpath(path, ROOT) + "（新建，未保存）")
        self.dirty = False
        self.current_index = -1
        self._refresh_tree()
        self._update_title()
        self.run_preview()
        self.set_status("已载入 %s，共 %d 条" % (icao, len(self.pool["flights"])))

    def save_pool(self):
        if not self.pool_path:
            return self.save_pool_as()
        problems = []
        for f in self.pool["flights"]:
            for issue in poolmod.validate(f, self.pool.get("airport_icao")):
                problems.append("%s: %s" % (f.get("callsign", "?"), issue))
        if problems:
            head = "\n".join(problems[:12])
            more = "" if len(problems) <= 12 else "\n… 还有 %d 条" % (len(problems) - 12)
            if not messagebox.askyesno("校验有问题", "%s%s\n\n仍然保存？" % (head, more)):
                self.set_status("已取消保存")
                return
        try:
            poolmod.save_pool(self.pool_path, self.pool)
        except OSError as exc:
            messagebox.showerror("保存失败", str(exc))
            return
        self.dirty = False
        self._update_title()
        self.set_status("已保存 %s（%d 条）" % (os.path.basename(self.pool_path), len(self.pool["flights"])))

    def save_pool_as(self):
        icao = self.pool.get("airport_icao", "")
        path = filedialog.asksaveasfilename(
            title="另存为", initialdir=POOL_DIR, initialfile="%s.json" % icao,
            defaultextension=".json", filetypes=[("航班池", "*.json")])
        if not path:
            return
        self.pool_path = path
        self.save_pool()

    # ------------------------------------------------------------ 列表
    def _refresh_tree(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        for i, f in enumerate(self.pool.get("flights", [])):
            if f.get("anchor") == "airport":
                pos = "方位%d° / %.1fnm" % (f.get("bearing", 0), f.get("dist_nm", 0))
                alt = "%.0f" % f.get("alt_agl_ft", 0) if f.get("alt_agl_ft") is not None else "-"
            else:
                pos = "%.3f,%.3f" % (f.get("lat", 0), f.get("lon", 0))
                alt = "%.0f" % f.get("alt_ft", 0)
            dep = str(f.get("dep_icao") or "")
            arr = str(f.get("arr_icao") or "")
            # 地面那架锚定本场（本场-下一站），不然会显示成"来处-去处"像是别人在起飞
            route = poolmod.route_label(f, self.pool.get("airport_icao") or "") or "-"
            self.tree.insert("", "end", iid=str(i), values=(
                f.get("callsign", ""), f.get("airline_icao", ""), f.get("ac_type", ""),
                route,
                STATE_TEXT.get(f.get("state"), f.get("state")),
                "%d-%d" % (f.get("active_hour_start", 0), f.get("active_hour_end", 24)),
                pos, alt,
                "是" if f.get("is_cn") else "否",
                "是" if f.get("enabled", True) else "否"))
        self._update_title()

    def on_select(self, _e=None):
        sel = self.tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if not (0 <= idx < len(self.pool["flights"])):
            return
        self.current_index = idx
        self._load_form(self.pool["flights"][idx])

    def _load_form(self, f):
        self.vars["callsign"].set(f.get("callsign", ""))
        self.vars["airline_icao"].set(f.get("airline_icao", ""))
        self.vars["ac_type"].set(f.get("ac_type", ""))
        self.vars["dep_icao"].set(f.get("dep_icao", ""))
        self.vars["arr_icao"].set(f.get("arr_icao", ""))
        self.vars["state"].set(STATE_TEXT.get(f.get("state"), "飞越"))
        self.vars["hours"].set("%d-%d" % (f.get("active_hour_start", 0), f.get("active_hour_end", 24)))
        self.anchor_var.set("相对机场" if f.get("anchor") == "airport" else "绝对坐标")
        self.vars["bearing"].set(_fmt(f.get("bearing", 0), 0))
        self.vars["dist_nm"].set(_fmt(f.get("dist_nm", 0), 2))
        agl = f.get("alt_agl_ft")
        self.vars["alt_agl_ft"].set("" if agl is None else _fmt(agl, 0))
        self.vars["lat"].set(_fmt(f.get("lat", 0), 4))
        self.vars["lon"].set(_fmt(f.get("lon", 0), 4))
        self.vars["heading"].set(_fmt(f.get("heading", 0), 0))
        self.vars["speed_kts"].set(_fmt(f.get("speed_kts", 0), 0))
        self.cn_var.set(bool(f.get("is_cn")))
        self.en_var.set(bool(f.get("enabled", True)))
        self.note_var.set(f.get("note", ""))
        self._sync_anchor_widgets()
        self._show_geo(f)

    def _show_geo(self, f):
        icao = self.pool.get("airport_icao", "")
        item = TABLE.get(icao)
        if not item:
            self.geo_var.set("")
            return
        rc = poolmod.routes_cfg(CFG.get("routes"))
        # 和游戏里同一套换算：起讫会先改写方位，落点再按改写后的方位算
        resolved = poolmod.resolve_position(f, icao, TABLE, rc)
        rel = ap.haversine_nm(item[2], item[3], resolved["lat"], resolved["lon"])
        text = ("机场参考 %s %.3f, %.3f 标高 %d ft  →  实际落点 %.4f, %.4f，"
                "距机场参考点 %.1f nm，海拔 %.0f ft"
                % (icao, item[2], item[3], item[4], resolved["lat"], resolved["lon"],
                   rel, resolved["alt_ft"]))
        dep = resolved.get("dep_icao") or ""
        arr = resolved.get("arr_icao") or ""
        src = resolved.get("route_src") or ""
        if dep and arr:
            how = {"pool": "池里填的", "auto": "按呼号自动配的"}.get(src, "")
            label = poolmod.route_label(resolved, icao) or ("%s-%s" % (dep, arr))
            if str(resolved.get("state") or "") == "gate":
                text += ("\n停场过站：从 %s 来，下一段 %s-%s（列表显示的是下一段）；"
                         "时刻表里到场、离场各一班。方位不受航线影响（由机位决定）"
                         % (dep, icao, arr))
            else:
                text += ("\n航线 %s（%s）→ 方位 %.0f°、航向 %.0f°"
                         % (label, how, resolved.get("bearing", 0.0),
                            resolved.get("heading", 0.0)))
            if src == "auto":
                text += "；把「起飞/到达」填上就固定下来，并写进池文件"
            elif str(resolved.get("state") or "") in ("approach", "departure") \
                    and rc["affect_bearing"] and f.get("anchor") == "airport":
                text += "；方位由航线接管，下面「方位/航向」两个框这时不生效"
        else:
            text += "\n还没填起讫：方位按下面「方位/航向」手填的值"
        self.geo_var.set(text)

    def apply_form(self):
        if not (0 <= self.current_index < len(self.pool["flights"])):
            messagebox.showinfo("提示", "先在左边列表选中一条航班")
            return
        f = self.pool["flights"][self.current_index]
        state_label = self.vars["state"].get()
        state = next((k for k, v in STATE_TEXT.items() if v == state_label), "overfly")
        f.update({
            "callsign": self.vars["callsign"].get().strip().upper(),
            "airline_icao": self.vars["airline_icao"].get().strip().upper(),
            "ac_type": self.vars["ac_type"].get().strip().upper(),
            "dep_icao": self.vars["dep_icao"].get().strip().upper(),
            "arr_icao": self.vars["arr_icao"].get().strip().upper(),
            "state": state,
            "heading": _num(self.vars["heading"].get(), 0),
            "speed_kts": _num(self.vars["speed_kts"].get(), 0),
            "is_cn": bool(self.cn_var.get()),
            "enabled": bool(self.en_var.get()),
            "note": self.note_var.get().strip(),
        })
        h0, h1 = _parse_hours(self.vars["hours"].get(), f.get("active_hour_start", 0),
                              f.get("active_hour_end", 24))
        f["active_hour_start"], f["active_hour_end"] = h0, h1

        if self.anchor_var.get() == "相对机场":
            f["anchor"] = "airport"
            f["bearing"] = _num(self.vars["bearing"].get(), 0) % 360
            f["dist_nm"] = max(0.0, _num(self.vars["dist_nm"].get(), 0))
            raw = self.vars["alt_agl_ft"].get().strip()
            f["alt_agl_ft"] = _num(raw, 0) if raw else None
        else:
            f["anchor"] = ""
            f["lat"] = _num(self.vars["lat"].get(), 0)
            f["lon"] = _num(self.vars["lon"].get(), 0)
            raw = self.vars["alt_agl_ft"].get().strip()
            f["alt_agl_ft"] = _num(raw, 0) if raw else None

        self.pool["flights"][self.current_index] = poolmod.normalize(f)
        self.dirty = True
        self._refresh_tree()
        self.tree.selection_set(str(self.current_index))
        self._show_geo(self.pool["flights"][self.current_index])
        self.run_preview()
        self.set_status("已更新 %s" % f["callsign"])

    # ------------------------------------------------------------ 增删移
    def add_flight(self):
        icao = self.pool.get("airport_icao", "")
        tpl = None
        if 0 <= self.current_index < len(self.pool["flights"]):
            tpl = self.pool["flights"][self.current_index]
        f = poolmod.new_flight(icao, tpl)
        f["callsign"] = "CCA%04d" % (1000 + len(self.pool["flights"]))
        if f.get("anchor") != "airport":
            f["anchor"] = "airport"
            f["bearing"] = 90.0
            f["dist_nm"] = 8.0
            f["alt_agl_ft"] = 3000.0
        self.pool["flights"].append(poolmod.normalize(f))
        self.dirty = True
        self._refresh_tree()
        idx = len(self.pool["flights"]) - 1
        self.tree.selection_set(str(idx))
        self.tree.see(str(idx))
        self.current_index = idx
        self._load_form(self.pool["flights"][idx])
        self.set_status("新增一条，记得改呼号和机型")

    def dup_flight(self):
        if not (0 <= self.current_index < len(self.pool["flights"])):
            messagebox.showinfo("提示", "先选中一条要复制的航班")
            return
        src = dict(self.pool["flights"][self.current_index])
        src["callsign"] = (src.get("callsign", "") + "2")[:8]
        self.pool["flights"].insert(self.current_index + 1, poolmod.normalize(src))
        self.dirty = True
        self._refresh_tree()
        self.current_index += 1
        self.tree.selection_set(str(self.current_index))
        self._load_form(self.pool["flights"][self.current_index])
        self.set_status("已复制，呼号临时加了后缀，请改掉")

    def del_flight(self):
        if not (0 <= self.current_index < len(self.pool["flights"])):
            messagebox.showinfo("提示", "先选中一条要删除的航班")
            return
        cs = self.pool["flights"][self.current_index].get("callsign", "")
        if not messagebox.askyesno("删除", "删除航班 %s？" % cs):
            return
        del self.pool["flights"][self.current_index]
        self.dirty = True
        self.current_index = min(self.current_index, len(self.pool["flights"]) - 1)
        self._refresh_tree()
        self.run_preview()
        self.set_status("已删除 %s" % cs)

    def move(self, delta):
        i = self.current_index
        fs = self.pool["flights"]
        j = i + delta
        if not (0 <= i < len(fs) and 0 <= j < len(fs)):
            return
        fs[i], fs[j] = fs[j], fs[i]
        self.dirty = True
        self.current_index = j
        self._refresh_tree()
        self.tree.selection_set(str(j))

    # ------------------------------------------------------------ 随机填充
    def _fill_pairs(self):
        """随机填充的素材：航司×机型，必须来自本机真实涂装。返回 (pairs, 来源说明)。"""
        if self.csl_loaded:
            pairs = fillmod.pairs_from_index(self.csl_index)
            if pairs:
                return pairs, "刚扫描的 CSL 索引（%d 家航司）" % len(pairs)
        pairs, src, _path = fillmod.find_index_pairs(PLUGIN, CFG)
        if pairs:
            return pairs, src
        pairs = fillmod.pairs_from_pools(POOL_DIR)
        if pairs:
            return pairs, ("已有航班池里的组合（%d 家航司，可能与涂装不一致，"
                           "建议先扫一次 CSL）" % len(pairs))
        return {}, "没有任何素材（先跑一次游戏或在「工具」里扫描 X-CSL）"

    def random_fill(self):
        """随机填充对话框：条数 + 想要哪些状态 + 追加还是清空重建。"""
        pairs, src = self._fill_pairs()
        icao = self.pool.get("airport_icao", "")
        if not icao:
            messagebox.showinfo("提示", "先打开一个机场池")
            return
        if not pairs:
            messagebox.showinfo("没有可用的航司机型素材", src)
            return

        dlg = tk.Toplevel(self.root)
        dlg.title("随机填充航班")
        dlg.transient(self.root)
        dlg.resizable(False, False)
        dlg.grab_set()

        frame = ttk.Frame(dlg, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="机场池：%s（现有 %d 条）"
                  % (self._airport_label(icao), len(self.pool["flights"]))).grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 6))
        ttk.Label(frame, text="素材来源：%s" % src, foreground="#666", wraplength=380,
                  justify="left").grid(row=1, column=0, columnspan=4, sticky="w", pady=(0, 8))

        ttk.Label(frame, text="生成条数").grid(row=2, column=0, sticky="w")
        n_var = tk.IntVar(value=12)
        ttk.Spinbox(frame, from_=1, to=80, textvariable=n_var, width=6).grid(
            row=2, column=1, sticky="w", padx=(4, 14))

        ttk.Label(frame, text="随机种子（留空=每次不同）").grid(row=2, column=2, sticky="w")
        seed_var = tk.StringVar(value="")
        ttk.Entry(frame, textvariable=seed_var, width=8).grid(row=2, column=3, sticky="w")

        ttk.Label(frame, text="要生成哪些状态").grid(
            row=3, column=0, columnspan=4, sticky="w", pady=(10, 2))
        st_frame = ttk.Frame(frame)
        st_frame.grid(row=4, column=0, columnspan=4, sticky="w")
        st_vars = {}
        for key in ("gate", "approach", "departure", "overfly"):
            v = tk.BooleanVar(value=True)
            st_vars[key] = v
            ttk.Checkbutton(st_frame, text=STATE_TEXT[key], variable=v).pack(side="left", padx=(0, 10))

        replace_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(frame, text="清空现有航班后再填充（不勾＝追加）",
                        variable=replace_var).grid(
            row=5, column=0, columnspan=4, sticky="w", pady=(8, 0))
        ttk.Label(frame,
                  text="地面优先：先排满停机位（默认占一半、不少于 %d 架），剩下的名额才给"
                       "进近/离场/飞越——不然进游戏机坪上只有一架。\n"
                       "机型只从该航司真实有涂装的那些里挑，呼号自动避开已有号码。"
                       % fillmod.GROUND_MIN,
                  foreground="#666", wraplength=380, justify="left").grid(
            row=6, column=0, columnspan=4, sticky="w", pady=(8, 10))

        def do_fill():
            states = [k for k, v in st_vars.items() if v.get()]
            if not states:
                messagebox.showinfo("提示", "至少选一种状态", parent=dlg)
                return
            raw = seed_var.get().strip()
            try:
                seed = int(raw) if raw else None
            except ValueError:
                messagebox.showinfo("提示", "随机种子要填整数（或留空）", parent=dlg)
                return
            dlg.destroy()
            self._apply_fill(int(n_var.get()), states, bool(replace_var.get()), seed)

        row = ttk.Frame(frame)
        row.grid(row=7, column=0, columnspan=4, sticky="e")
        ttk.Button(row, text="填充", command=do_fill).pack(side="left", padx=4)
        ttk.Button(row, text="取消", command=dlg.destroy).pack(side="left", padx=4)

    def _apply_fill(self, n, states, replace, seed):
        """真正生成并写进池（与 random_fill 分开，方便自检直接调）。"""
        icao = self.pool.get("airport_icao", "")
        pairs, src = self._fill_pairs()
        if not pairs:
            messagebox.showinfo("没有可用的航司机型素材", src)
            return 0
        existing = [f.get("callsign", "") for f in self.pool["flights"]]
        existing_airlines = {f.get("airline_icao", "") for f in self.pool["flights"]}
        if replace:
            existing = []
            existing_airlines = set()
        made = fillmod.random_flights(
            icao, set(existing), n, states=states, pairs=pairs, seed=seed,
            airport_row=TABLE.get(icao),
            prefer_airlines=existing_airlines | set(fillmod.CN_MAJOR),
            table=TABLE)
        if not made:
            self.set_status("没生成出航班：素材里没有可用的航司机型组合")
            return 0
        flights = [poolmod.normalize(f) for f in made]
        if replace:
            self.pool["flights"] = flights
        else:
            self.pool["flights"].extend(flights)
        self.dirty = True
        self.batch_cn_flag()                    # 顺带按航司重算国内标记
        self._refresh_tree()
        idx = len(self.pool["flights"]) - 1 if not replace else 0
        if self.pool["flights"]:
            self.current_index = idx
            self.tree.selection_set(str(idx))
            self.tree.see(str(idx))
            self._load_form(self.pool["flights"][idx])
        self.run_preview()
        airlines = sorted({f.get("airline_icao") for f in flights})
        types = sorted({f.get("ac_type") for f in flights})
        ground = sum(1 for f in flights if (f.get("state") or "") == "gate")
        msg = "已%s %d 条（地面 %d 架 / %d 家航司 / %d 种机型，全部命中本机涂装）" % (
            "清空重建" if replace else "追加", len(flights), ground, len(airlines), len(types))
        if len(made) < n:
            msg += "；另有 %d 条因呼号排满没生成" % (n - len(made))
        msg += "。记得保存（Ctrl+S）"
        self.last_fill_msg = msg
        self.set_status(msg)
        return len(flights)

    # ------------------------------------------------------------ 工具
    def batch_cn_flag(self):
        n = 0
        for f in self.pool["flights"]:
            flag = cslmod.is_cn_airline(f.get("airline_icao", ""))
            if flag and not f.get("is_cn"):
                n += 1
            f["is_cn"] = flag
        self.dirty = True
        self._refresh_tree()
        self.set_status("已按航司码重算国内标记，%d 条变为国内" % n)

    def scan_csl(self):
        path = filedialog.askdirectory(title="选择 X-CSL 所在根目录（例如 X-Plane 12/Resources/CSL）")
        if not path:
            return
        self.set_status("正在扫描 CSL…")
        self.root.update_idletasks()
        idx = cslmod.scan_csl([path], os.path.join(PLUGIN, "rules", "manual_map.json"), "",
                              log=lambda m: self.set_status(m))
        self.csl_index = idx
        self.csl_loaded = True
        st = idx.stats()
        examples = ", ".join("%s|%s" % (e.type_code, e.airline)
                             for e in idx.entries[:8] if e.type_code)
        messagebox.showinfo("扫描完成",
                            "条目 %d，机型 %d 种，航司 %d 家\n示例：%s\n\n预览和「检查匹配」现在会用它。"
                            % (st["entries"], st["types"], st["airlines"], examples or "—"))
        self.run_preview()

    def check_matching(self):
        matcher = self.csl_index.match if self.csl_loaded else None
        if matcher is None:
            messagebox.showinfo("提示", "先在「工具 → 扫描 X-CSL 索引」里扫一次")
            return
        miss, ok = [], 0
        for f in self.pool["flights"]:
            if matcher(f.get("ac_type", ""), f.get("airline_icao", "")):
                ok += 1
            else:
                miss.append("%s (%s|%s)" % (f.get("callsign"), f.get("airline_icao"), f.get("ac_type")))
        msg = "匹配成功 %d 条，缺模型 %d 条" % (ok, len(miss))
        if miss:
            msg += "\n\n缺模型的（游戏里会被跳过）：\n" + "\n".join(miss[:20])
            if len(miss) > 20:
                msg += "\n… 共 %d 条" % len(miss)
        messagebox.showinfo("匹配检查", msg)

    def show_help(self):
        messagebox.showinfo(
            "字段说明",
            "呼号：3 字航司码 + 航班号，如 CCA4101\n"
            "航司码：2~3 位，可写 CA / CCA / 3U\n"
            "机型：ICAO 机型码，如 B738 / A320 / A21N / A333\n"
            "起飞 / 到达：起讫机场 ICAO（下拉里那批国内主流机场）\n"
            "  填了之后：进近航班从起飞机场那一侧进场，离场航班朝到达机场方向走；\n"
            "  留空则方位仍按下面手填的「方位/航向」（老池就是这样，游戏里会按呼号补一对）\n"
            "状态：进近 approach / 离场 departure / 停机位 gate / 飞越 overfly\n"
            "时段：模拟时间的小时区间，如 7-22，跨零点写 22-3\n"
            "相对机场：方位 0=正北顺时针，距离海里，离地高度英尺\n"
            "  → 航向：进近填 方位+180（正朝机场飞来），离场填 方位\n"
            "绝对坐标：填纬度/经度 + 海拔英尺\n\n"
            "国内航司标记影响排序，可用「工具 → 重算国内航司标记」批量刷新。")

    # ------------------------------------------------------------ 预览
    def _preview_level(self):
        label = self.level_var.get()
        for lv in LEVELS:
            if LEVEL_TEXT[lv] == label:
                return lv
        return "medium"

    def run_preview(self):
        if not self.pool.get("flights"):
            self.preview_text.delete("1.0", "end")
            self.preview_text.insert("end", "当前池还没有航班。\n")
            return
        lv = self._preview_level()
        limit = cfgmod.level_limit(CFG, lv)
        rng = cfgmod.range_nm(CFG, lv)
        icao = self.pool.get("airport_icao", "")
        # 编辑保底池时，预览假设玩家在成都双流
        preview_icao = icao if icao in TABLE else "ZUUU"
        item = TABLE[preview_icao]
        lat, lon = item[2], item[3]

        fb, _ = poolmod.load_pool(os.path.join(POOL_DIR, "fallback_pool.json"))
        fb_flights = fb.get("flights", []) if fb else []

        if self.csl_loaded:
            matcher = self.csl_index.match
            note = "已加载 CSL 索引"
        else:
            matcher = lambda t, a: True  # noqa: E731
            note = "未加载 CSL（按全匹配预览）"

        ctx = {
            "hour": float(self.hour_var.get()), "lat": lat, "lon": lon,
            "limit": limit, "min_keep": int(CFG["traffic"].get("min_keep", 5)),
            "range_enable": bool(CFG["range"].get("enable", True)),
            "range_strict": bool(CFG["range"].get("strict", False)),
            "range_nm": rng,
            # 地面配额/上限也照游戏里的配置算，否则预览和进游戏看到的地面架数对不上
            "gate_quota": int((CFG["traffic"].get("gate_quota") or {}).get(lv, 0)),
            "gate_cap": int((CFG["traffic"].get("gate_cap") or {}).get(lv, 0)),
            "gate_ignore_hours": bool(CFG["traffic"].get("gate_ignore_hours", True)),
            "hard_cut_nm": float(CFG["range"].get("hard_cut_nm", 20.0)),
            "scoring": CFG["scoring"], "csl_match_fn": matcher,
            "airport_icao": preview_icao, "airport_table": TABLE,
            "routes": CFG.get("routes"),
        }
        selected, rep = poolmod.select_flights(self.pool["flights"], fb_flights, ctx)
        ground = sum(1 for f in selected if (f.get("state") or "") == "gate")

        lines = []
        lines.append("模拟 %05.2f 时 | %s 档（上限 %d）| 半径 %.0f nm | %s | 预览机场 %s"
                     % (ctx["hour"], lv, limit, rng, note, preview_icao))
        lines.append("池内 %d 条，时段外 %d（地面过点照留 %d），超半径 %d，保底补 %d，"
                     "最终显示 %d 架（地面 %d / 配额 %d）"
                     % (rep["pool_total"], rep["skipped_by_hour"],
                        rep.get("gate_kept_offhours", 0), rep["skipped_by_range"],
                        rep["filled_by_fallback"], len(selected), ground,
                        ctx["gate_quota"]))
        lines.append("-" * 78)
        lines.append("%-9s %-5s %-5s %-9s %-10s %7s %8s %7s %s"
                     % ("呼号", "航司", "机型", "状态", "航线", "距离nm", "高度ft", "得分", "模型"))
        for f in selected:
            # selected 里的已经是换算过位置的那一份（和游戏里给实例的是同一份），
            # 所以这里不再重算一遍：预览显示的方位 / 距离 / 得分就是进游戏看到的值
            dist = ap.haversine_nm(lat, lon, f["lat"], f["lon"])
            sc, _d, matched = poolmod.score_flight(f, ctx)
            dep = f.get("dep_icao") or ""
            arr = f.get("arr_icao") or ""
            route = poolmod.route_label(f, preview_icao) or "-"
            lines.append("%-9s %-5s %-5s %-9s %-10s %7.1f %8.0f %7.1f %s"
                         % (f["callsign"], f["airline_icao"], f["ac_type"],
                            STATE_TEXT.get(f["state"], f["state"]), route, dist,
                            f["alt_ft"], sc,
                            "有" if matched else "缺（跳过）"))
        if len(selected) < 5:
            lines.append("")
            lines.append("⚠ 不足 5 架：检查保底池 fallback_pool.json 是否被删/改坏。")

        self.preview_text.delete("1.0", "end")
        self.preview_text.insert("end", "\n".join(lines))

    # ------------------------------------------------------------ 关闭
    def on_close(self):
        if self.dirty and not messagebox.askyesno("退出", "有未保存的修改，确定退出？"):
            return
        self.root.destroy()


def _fmt(v, nd):
    try:
        return ("%.*f" % (nd, float(v))).rstrip("0").rstrip(".") or "0"
    except (TypeError, ValueError):
        return "0"


def _num(text, default):
    try:
        return float(str(text).strip())
    except (TypeError, ValueError):
        return float(default)


def _parse_hours(text, d0, d1):
    t = (text or "").replace("~", "-").replace("–", "-").strip()
    if "-" not in t:
        return int(d0), int(d1)
    a, b = t.split("-", 1)
    try:
        return int(float(a)), int(float(b))
    except ValueError:
        return int(d0), int(d1)


def main():
    root = tk.Tk()
    Editor(root)
    root.mainloop()


if __name__ == "__main__":
    main()
