# -*- coding: utf-8 -*-
"""离线自检：不需要 X-Plane，直接验证配置解析、航班池、CSL 扫描与限流逻辑。

用法：
    python tools/selftest.py

会临时造一个假的 CSL 目录（含 xsb_aircraft.txt 和空 obj 文件），
所以能真实走一遍"扫描 → 推断机型航司 → 匹配 → 选航班 → 限流"的完整链路。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, "plugin")
sys.path.insert(0, PLUGIN)

from mytraffic import airports as ap        # noqa: E402
from mytraffic import config as cfgmod      # noqa: E402
from mytraffic import csl as cslmod         # noqa: E402
from mytraffic import pool as poolmod       # noqa: E402

FAIL = []


def check(cond, msg):
    if cond:
        print("  [OK]   %s" % msg)
    else:
        print("  [FAIL] %s" % msg)
        FAIL.append(msg)


def make_fake_csl(tmp):
    """造一个 Bluebell 风格的 CSL 包结构。"""
    root = os.path.join(tmp, "Resources", "CSL", "TestPack")
    os.makedirs(root, exist_ok=True)
    names = [
        ("B738_CCA", "B738", "CCA"),
        ("A320_CCA", "A320", "CCA"),
        ("A320_CSN", "A320", "CSN"),
        ("A321_CCA", "A321", "CCA"),
        ("B738_CSN", "B738", "CSN"),
        ("A333_CES", "A333", "CES"),
        ("A320_CA", "A320", "CA"),        # IATA 写法
        ("B77W_CPA", "B77W", "CPA"),
        ("B738CCA", "B738", "CCA"),       # 无下划线写法
    ]
    lines = []
    for full, _t, _a in names:
        livery = os.path.join(root, full, "livery")
        os.makedirs(livery, exist_ok=True)
        obj = os.path.join(livery, full + ".obj")
        png = os.path.join(livery, full + ".png")
        for p in (obj, png):
            with open(p, "w", encoding="utf-8") as f:
                f.write("")   # 内容无所谓，扫描只看文件名
        lines.append("OBJ8_AIRCRAFT\t%s" % full)
        lines.append("OBJ8\tACF\t%s/%s.acf" % (full, full))
        lines.append("OBJ8\tLIVERY\t%s/livery/%s.obj\t%s/livery/%s.png" % (full, full, full, full))
    with open(os.path.join(root, "xsb_aircraft.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return os.path.dirname(root)


def main():
    print("=" * 72)
    print("MyCslTraffic 离线自检")
    print("=" * 72)

    # ---------------------------------------------------------- 1 配置
    print("\n[1] 配置解析")
    cfg, src = cfgmod.load_config(PLUGIN)
    check(src == "config.toml", "读到 config.toml（实际 %s）" % src)
    check(cfg["traffic"]["levels"]["ultra"] == 35, "四档上限 ultra=35")
    check(cfg["traffic"]["min_keep"] == 5, "保底 min_keep=5")
    check(round(cfg["scoring"]["state_bonus"]["approach"], 1) == 25.0, "进近加分 25")
    check(cfgmod.level_limit(cfg, "low") == 5, "低档上限=5")
    check(cfgmod.level_limit(cfg, "high") == 25, "高档上限=25")
    check(abs(cfgmod.range_nm(cfg, "ultra") - 20.0) < 1e-6, "极高档半径=20nm")
    check(abs(float(cfg["range"].get("hard_cut_nm", 0)) - 30.0) < 1e-6, "硬裁剪=30nm（5 NM 一架的进近队要 6 架）")

    # ---------------------------------------------------------- 2 航班池
    print("\n[2] 航班池读取与校验")
    pool_dir = os.path.join(PLUGIN, "flight_pools")
    files = sorted(f for f in os.listdir(pool_dir) if f.endswith(".json"))
    check(len(files) >= 15, "池文件数量 %d（14 个机场 + 保底）" % len(files))

    total_issues = 0
    for fn in files:
        icao = os.path.splitext(fn)[0]
        data, err = poolmod.load_pool(os.path.join(pool_dir, fn))
        if err:
            check(False, "%s 读取: %s" % (fn, err))
            continue
        expect = None if icao == "fallback_pool" else icao.upper()
        for f in data["flights"]:
            for issue in poolmod.validate(f, expect):
                total_issues += 1
                if total_issues <= 6:
                    print("        %s/%s: %s" % (icao, f["callsign"], issue))
        check(len(data["flights"]) >= 8, "%s 有 %d 条航班" % (icao, len(data["flights"])))
    check(total_issues == 0, "全部池校验通过（问题 %d 条）" % total_issues)

    # ---------------------------------------------------------- 3 CSL
    print("\n[3] CSL 扫描与推断")
    with tempfile.TemporaryDirectory() as tmp:
        csl_root = make_fake_csl(tmp)
        idx = cslmod.scan_csl([csl_root], "", "", log=lambda *_: None)
        st = idx.stats()
        check(st["entries"] == 9, "扫到 %d 条模型（应为 9）" % st["entries"])
        check(cslmod.infer_codes("B738_CCA") == ("B738", "CCA"), "推断 B738_CCA")
        check(cslmod.infer_codes("A320_CA") == ("A320", "CCA"), "IATA→ICAO：A320_CA→CCA")
        check(cslmod.infer_codes("B738CCA") == ("B738", "CCA"), "无分隔符：B738CCA")
        check(cslmod.infer_codes("A333_CES") == ("A333", "CES"), "推断 A333_CES")
        check(bool(idx.match("B738", "CA")), "用 IATA 码 CA 也能匹配到 B738")
        check(bool(idx.match("A320", "CSN")), "精确匹配 A320 + CSN")
        check(idx.match("B77W", "CPA").endswith("B77W_CPA.obj"), "B77W_CPA 路径正确")
        check(idx.match("E190", "CCA") == "", "库里没有的机型返回空（走保底/跳过）")

        # 手动映射优先
        manual = os.path.join(tmp, "manual.json")
        target = idx.match("B738", "CCA")
        with open(manual, "w", encoding="utf-8") as f:
            json.dump({"B738|CCA": target, "_说明": "忽略我"}, f)
        idx2 = cslmod.scan_csl([csl_root], manual, "", log=lambda *_: None)
        check(idx2.stats()["manual"] == 1, "manual_map 只统计真实映射（忽略 _说明）")

        matcher = idx.match

        # ------------------------------------------------------ 4 各档位限流
        print("\n[4] 档位限流（成都双流 ZUUU，模拟时间 10:00）")
        data, _ = poolmod.load_pool(os.path.join(pool_dir, "ZUUU.json"))
        fb, _ = poolmod.load_pool(os.path.join(pool_dir, "fallback_pool.json"))
        table = ap.load_airports(os.path.join(PLUGIN, "data", "airport_list.json"))
        lat, lon = table["ZUUU"][2], table["ZUUU"][3]

        hard_cut = float(cfg["range"].get("hard_cut_nm", 20.0))
        for level, expect in (("low", 5), ("medium", 15), ("high", 25), ("ultra", 35)):
            ctx = {
                "hour": 10.0, "lat": lat, "lon": lon,
                "limit": expect, "min_keep": 5,
                "range_enable": True, "range_nm": cfgmod.range_nm(cfg, level),
                "hard_cut_nm": hard_cut,
                "scoring": cfg["scoring"], "csl_match_fn": matcher,
                "airport_icao": "ZUUU", "airport_table": table,
            }
            sel, rep = poolmod.select_flights(data["flights"], fb["flights"], ctx)
            check(len(sel) <= expect, "%s 档不超过 %d 架（实际 %d）" % (level, expect, len(sel)))
            check(len(sel) >= 5, "%s 档至少 5 架（实际 %d）" % (level, len(sel)))
            far = max([ap.haversine_nm(lat, lon, f["lat"], f["lon"]) for f in sel] or [0.0])
            check(far <= hard_cut + 0.01,
                  "%s 档最远 %.1f nm 没突破硬裁剪 %.0f nm" % (level, far, hard_cut))

        # ------------------------------------------------------ 5 全天保底
        print("\n[5] 全天 0~24 时段保底（每个整点都要 >= 5 架）")
        worst = (99, None)
        for h in range(24):
            ctx = {
                "hour": float(h), "lat": lat, "lon": lon,
                "limit": 15, "min_keep": 5,
                "range_enable": True, "range_nm": 20.0, "hard_cut_nm": hard_cut,
                "scoring": cfg["scoring"], "csl_match_fn": matcher,
                "airport_icao": "ZUUU", "airport_table": table,
            }
            sel, rep = poolmod.select_flights(data["flights"], fb["flights"], ctx)
            if len(sel) < worst[0]:
                worst = (len(sel), h)
        check(worst[0] >= 5, "最差时段 %02d:00 也有 %d 架" % (worst[1], worst[0]))

        # ------------------------------------------------------ 6 相对定位
        print("\n[6] 相对机场定位（anchor=airport）")
        ctx = {
            "hour": 10.0, "lat": lat, "lon": lon, "limit": 15, "min_keep": 5,
            "range_enable": True, "range_nm": 20.0, "scoring": cfg["scoring"],
            "csl_match_fn": matcher, "airport_icao": "ZUUU", "airport_table": table,
        }
        sel, _ = poolmod.select_flights(data["flights"], fb["flights"], ctx)
        farthest = max(ap.haversine_nm(lat, lon, f["lat"], f["lon"]) for f in sel)
        check(farthest < 45.0, "所有选中航班都在机场 45nm 内（最远 %.1f）" % farthest)
        gate = [f for f in sel if f["state"] == "gate"]
        if gate:
            g = gate[0]
            expect_alt = table["ZUUU"][4] + g["alt_agl_ft"]
            check(abs(g["alt_ft"] - expect_alt) < 1.0,
                  "停机位高度=机场标高+离地高度（%.0f ft）" % g["alt_ft"])

        # ------------------------------------------------------ 7 排序偏好
        print("\n[7] 排序偏好：国内航司 + 进近优先")
        ctx_hi = dict(ctx)
        ctx_hi["limit"] = 6
        sel, rep = poolmod.select_flights(data["flights"], fb["flights"], ctx_hi)
        cn = sum(1 for f in sel if f["is_cn"])
        check(cn >= max(4, len(sel) - 1), "前 %d 架里国内航司 %d 架" % (len(sel), cn))
        states = [f["state"] for f in sel]
        check("approach" in states, "进近航班优先入选（实际顺序 %s）" % states)

        # ------------------------------------------------------ 8 缺模型降级
        print("\n[8] 缺模型降级（空 CSL 索引）")
        empty = cslmod.CslIndex()
        ctx3 = dict(ctx)
        ctx3["csl_match_fn"] = empty.match
        ctx3["limit"] = 15
        sel3, rep3 = poolmod.select_flights(data["flights"], fb["flights"], ctx3)
        check(len(sel3) >= 5, "没有 CSL 时仍选出 %d 条（插件会因缺模型跳过创建）" % len(sel3))
        check(len(rep3["csl_missing"]) > 0, "报告里记录了缺模型航班 %d 条" % len(rep3["csl_missing"]))

        # ------------------------------------------------------ 9 起讫机场
        print("\n[9] 起讫机场（航线）")
        leg = poolmod.normalize({"callsign": "CSC0123", "state": "approach",
                                 "anchor": "airport", "bearing": 90.0,
                                 "dist_nm": 9.0, "alt_agl_ft": 3000.0,
                                 "heading": 270.0})
        d1, a1, s1 = poolmod.route_for(leg, "ZUUU", table)
        check(s1 == "auto", "老池条目（没填起讫）自动派生")
        check(a1 == "ZUUU" and bool(d1), "进近：到达=本场、起飞=%s" % d1)
        d2, a2, _ = poolmod.route_for(leg, "ZUUU", table)
        check((d1, a1) == (d2, a2), "同一呼号永远派生出同一对机场")
        dep_brg = ap.bearing_deg(lat, lon, table[d1][2], table[d1][3])
        rp = poolmod.resolve_position(leg, "ZUUU", table)
        tol = (poolmod.ROUTE_JITTER_DEG
               + poolmod.ROUTE_SPREAD_MAX * poolmod.ROUTE_SPREAD_STEP + 0.01)
        # 进近**不按起飞机场方位摆**：它必须压在五边延长线上（池里已经按跑道摆好），
        # 否则就是"6 NM 处横着偏出五边五海里、高出剖面 3000 ft"那种只能俯冲绕圈的局面。
        check(abs(((rp["bearing"] - 90.0) + 540.0) % 360.0 - 180.0) <= 0.01,
              "进近方位保持池里的值、不被起飞机场拽走（%.1f°，起飞机场在 %.1f°）"
              % (rp["bearing"], dep_brg))
        check(abs(((rp["heading"] - (90.0 + 180.0)) + 540.0) % 360.0 - 180.0) <= 0.01,
              "进近机头朝本场且保持不变（%.1f°）" % rp["heading"])
        check(all(f.get("dep_icao") and f.get("arr_icao") for f in sel),
              "选中航班全部带起讫（%d 架）" % len(sel))
        bad_dir = 0
        for f in sel:
            st = f.get("state")
            if st == "approach":
                continue          # 进近只认跑道延长线，见上
            if st == "departure":
                other = table.get(f.get("arr_icao") or "")
            else:
                continue
            if not other:
                bad_dir += 1
                continue
            exp = ap.bearing_deg(lat, lon, other[2], other[3])
            if abs(((f.get("bearing", 0.0) - exp) + 540.0) % 360.0 - 180.0) > tol:
                bad_dir += 1
        check(bad_dir == 0, "空中航班的方位都对着自己的起讫机场（不合规 %d 条）" % bad_dir)

    print("\n" + "=" * 72)
    if FAIL:
        print("自检失败 %d 项：" % len(FAIL))
        for m in FAIL:
            print("  - %s" % m)
        return 1
    print("全部自检通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
