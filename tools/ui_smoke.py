# -*- coding: utf-8 -*-
"""编辑器冒烟测试：不弹窗、不等待，只验证界面能构建 + 预览能算出来。

用法：python tools/ui_smoke.py
（会短暂创建一个隐藏窗口，正常一两秒内结束）
"""
from __future__ import annotations

import json
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "editor"))

import tkinter as tk   # noqa: E402


def main():
    try:
        root = tk.Tk()
    except Exception as exc:
        print("[SKIP] 无法创建窗口（无图形环境）: %s" % exc)
        return 0
    root.withdraw()
    try:
        import editor as ed
        app = ed.Editor(root)
        root.update_idletasks()

        # 载入成都双流池并跑预览（不触发文件对话框）
        pool, err = ed.poolmod.load_pool(os.path.join(ed.POOL_DIR, "ZUUU.json"))
        assert not err, err
        app.pool = pool
        app.pool_path = os.path.join(ed.POOL_DIR, "ZUUU.json")
        app._refresh_tree()
        app.run_preview()
        text = app.preview_text.get("1.0", "end")
        assert pool["airport_icao"] == "ZUUU", pool["airport_icao"]
        assert "显示" in text and "架" in text, text[:200]
        assert app.tree.get_children(), "列表为空"

        # 选中第一条 → 表单回填 → 写回
        first = app.tree.get_children()[0]
        app.tree.selection_set(first)
        app.on_select()
        assert app.vars["callsign"].get(), "表单没回填"
        app.apply_form()

        # 起讫：池里自带的一对能回填到表单、改了能写回、列表有航线列、灰字说出方位、预览跟着变
        idx = next(i for i, f in enumerate(app.pool["flights"])
                   if (f.get("state") or "") == "approach")
        app._refresh_tree()
        app.tree.selection_set(str(idx))
        app.on_select()
        assert app.vars["dep_icao"].get() == app.pool["flights"][idx]["dep_icao"], "起飞机场没回填"
        assert app.vars["arr_icao"].get() == "ZUUU", app.vars["arr_icao"].get()
        assert app.vars["dep_icao"].get() in ed.AIRPORT_CODES, app.vars["dep_icao"].get()
        app.vars["dep_icao"].set("zbad")          # 故意写小写，保存要自动大写
        app.vars["arr_icao"].set("ZUUU")
        app.apply_form()
        leg = app.pool["flights"][idx]
        assert (leg["dep_icao"], leg["arr_icao"]) == ("ZBAD", "ZUUU"), leg
        vals = app.tree.item(str(idx), "values")
        assert "ZBAD-ZUUU" in vals, vals
        geo = app.geo_var.get()
        assert "航线" in geo and "ZBAD-ZUUU" in geo, geo
        r_leg = ed.poolmod.resolve_position(leg, "ZUUU", ed.TABLE, ed.CFG.get("routes"))
        # 进近机的位置只认跑道，不认起飞机场：改起飞机场只会换名字/时刻，
        # 飞机该在哪条五边上就还在哪条五边上（池里存的就是这条航向）。
        _stored = float(app.pool["flights"][idx]["bearing"])
        assert abs(((r_leg["bearing"] - _stored) + 540.0) % 360.0 - 180.0) < 2.0, \
            (r_leg["bearing"], _stored)
        _rwy = json.load(open(os.path.join(ROOT, "plugin", "data", "runways.json"),
                             encoding="utf-8"))["ZUUU"]["runways"]
        _long = max(_rwy, key=lambda r: r["length_m"])
        _want = (_long["ends"][0]["hdg"] + 180.0) % 360.0      # 主用跑道的五边方向
        assert abs(((r_leg["bearing"] - _want) + 540.0) % 360.0 - 180.0) < 8.0, \
            (r_leg["bearing"], _want)
        app.run_preview()
        ptext = app.preview_text.get("1.0", "end")
        lines = ptext.splitlines()
        assert "航线" in ptext, ptext[:300]
        assert sum(1 for ln in lines if ("-ZUUU" in ln or "ZUUU-" in ln)) >= 5, ptext[:600]

        # 新增一条，再预览
        n0 = len(app.pool["flights"])
        app.add_flight()
        assert len(app.pool["flights"]) == n0 + 1
        app.run_preview()

        # 随机填充：追加 6 条，全走真实素材（不弹窗、不写盘）
        before = len(app.pool["flights"])
        added = app._apply_fill(6, ["gate", "approach"], False, 2025)
        after = len(app.pool["flights"])
        assert added == 6 and after == before + 6, (added, before, after)
        new_rows = app.pool["flights"][-6:]
        assert all(r.get("note") == "随机填充" for r in new_rows), new_rows[:2]
        assert len({r["callsign"] for r in app.pool["flights"]}) == after, "填充后呼号有重复"
        bad = [(f["callsign"], f.get("state"), e)
               for f in new_rows for e in ed.poolmod.validate(f, "ZUUU")]
        assert not bad, bad[:4]
        # 清空重建也要能用
        rebuilt = app._apply_fill(4, ["gate"], True, 9)
        assert rebuilt == 4 and len(app.pool["flights"]) == 4, (rebuilt, len(app.pool["flights"]))

        # 对话框能构建出来（点了不炸，控件齐全），然后关掉
        app.random_fill()
        root.update_idletasks()
        tops = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)]
        assert tops, "随机填充对话框没建出来"
        dlg = tops[-1]
        texts = []

        def walk(w):
            for ch in w.winfo_children():
                try:
                    if ch.winfo_class() in ("TLabel", "TCheckbutton"):
                        texts.append(str(ch.cget("text")))
                except Exception:
                    pass
                walk(ch)
        walk(dlg)
        assert any("素材来源" in t for t in texts), texts[:8]
        assert sum(1 for t in texts if t in ("停机位", "进近", "离场", "飞越")) == 4, texts
        dlg.destroy()
        root.update_idletasks()

        print("[OK] 编辑器界面构建、列表回填、写回、新增、随机填充、对话框、预览全部正常")
        print("     预览首行: %s" % text.splitlines()[0])
        print("     第二条:   %s" % text.splitlines()[1])
        print("     控件请求尺寸: %dx%d（窗口默认 1240x820）"
              % (root.winfo_reqwidth(), root.winfo_reqheight()))
        return 0
    except Exception:
        print("[FAIL] %s" % traceback.format_exc())
        return 1
    finally:
        root.destroy()


if __name__ == "__main__":
    sys.exit(main())
