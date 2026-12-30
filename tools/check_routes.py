# -*- coding: utf-8 -*-
"""起讫机场（航线）回归测试：不装 X-Plane，只验算方位和时刻表列。

要钉住的东西：
1. 老池（没有 dep_icao / arr_icao）照常能读、能跑，字段缺省不报错；
2. 没填起讫的航班按呼号派生一对机场，且确定性、不自环、不飞同城两场；
3. 进近航班出现在"本场 → 起飞机场"的方向上、机头朝本场；
   离场航班出现在"本场 → 到达机场"的方向上、机头朝目的地；
4. 停机位、绝对坐标、关掉开关这三种情况一律不改方位；
5. 时刻表每班带航线列，到场是 dep-本场、离场是本场-arr，CSV 里有这一列；
6. 随机填充新造的航班全部带起讫，且和运行时派生的是同一套规则。

用法：python tools/check_routes.py
"""
from __future__ import annotations

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, "plugin")
sys.path.insert(0, PLUGIN)
sys.path.insert(0, os.path.join(ROOT, "editor"))

import fill as fillmod                      # noqa: E402
from mytraffic import airports as ap        # noqa: E402
from mytraffic import pool as poolmod       # noqa: E402
from mytraffic import schedule as sch       # noqa: E402

POOL_DIR = os.path.join(PLUGIN, "flight_pools")
checks = 0
problems = []


def check(name, ok, detail=None):
    global checks
    checks += 1
    print("  [%s] %s%s" % ("OK" if ok else "X", name,
                           "" if detail is None else " %s" % (detail,)))
    if not ok:
        problems.append(name)


def _brg(icao1, icao2, table=None):
    t = table or ap.AIRPORTS
    return ap.bearing_deg(t[icao1][2], t[icao1][3], t[icao2][2], t[icao2][3])


def _dist(icao1, icao2, table=None):
    t = table or ap.AIRPORTS
    return ap.haversine_nm(t[icao1][2], t[icao1][3], t[icao2][2], t[icao2][3])


def _angdiff(a, b):
    """两个角度差的最小值（0~180）。"""
    return abs(((a - b) + 540.0) % 360.0 - 180.0)


JIT = poolmod.ROUTE_JITTER_DEG + 0.01


def main():
    print("[1] 字段读写：老池没有起讫也能用")
    f = poolmod.normalize({"callsign": " cca1234 ", "state": "approach",
                           "dep_icao": " zuuu ", "arr_icao": "zbaa"})
    check("起讫自动大写去空格", f["dep_icao"] == "ZUUU" and f["arr_icao"] == "ZBAA",
          (f["dep_icao"], f["arr_icao"]))
    old = poolmod.normalize({"callsign": "CSN0001", "state": "gate"})
    check("没填起讫时是空串，不是 None", old["dep_icao"] == "" and old["arr_icao"] == "")
    data, err = poolmod.load_pool(os.path.join(POOL_DIR, "ZUUU.json"))
    check("现有池文件照常读取", err is None and len(data["flights"]) > 0, err)
    check("现有池里的航班都带起讫（默认池统一回写进文件）",
          all(f2.get("dep_icao") and f2.get("arr_icao") for f2 in data["flights"]),
          sum(1 for f2 in data["flights"]
              if not (f2.get("dep_icao") and f2.get("arr_icao"))))

    print("[2] 没填起讫就按呼号派生：确定性、不自环、不飞同城两场")
    f_ap = {"callsign": "CSC0123", "state": "approach"}
    d1, a1, s1 = poolmod.route_for(f_ap, "ZUUU")
    d2, a2, s2 = poolmod.route_for(f_ap, "ZUUU")
    check("来源标记为 auto", s1 == "auto", s1)
    check("进近的到达机场就是本场", a1 == "ZUUU", a1)
    check("起飞机场不是本场", bool(d1) and d1 != "ZUUU", d1)
    check("同一呼号每次派生同一对机场", (d1, a1) == (d2, a2), (d1, a1, d2, a2))
    check("起飞机场离本场至少 80 nm（不出现同城两场互飞）",
          _dist("ZUUU", d1) >= 80.0, "%.0f nm" % _dist("ZUUU", d1))
    f_dep = {"callsign": "CSN3355", "state": "departure"}
    d3, a3, s3 = poolmod.route_for(f_dep, "ZUUU")
    check("离场的起飞机场就是本场", d3 == "ZUUU", (d3, a3))
    check("离场的到达机场离本场至少 80 nm", _dist("ZUUU", a3) >= 80.0,
          "%.0f nm" % _dist("ZUUU", a3))
    f_gate = {"callsign": "CCA1401", "state": "gate"}
    d4, a4, s4 = poolmod.route_for(f_gate, "ZUUU")
    check("停机位两端都有、且不是同一个机场", d4 and a4 and d4 != a4, (d4, a4))
    check("停机位两端之间也相距 80 nm 以上（不是同城两场）",
          _dist(d4, a4) >= 80.0, "%.0f nm" % _dist(d4, a4))

    print("[3] 进近航班**不**按起飞机场扭方位（必须压在五边延长线上），机头仍朝本场")
    zbaa_brg = _brg("ZUUU", "ZBAA")
    f = {"callsign": "TEST0001", "state": "approach", "anchor": "airport",
         "bearing": 123.0, "dist_nm": 10.0, "alt_agl_ft": 3000.0, "heading": 303.0,
         "dep_icao": "ZBAA", "arr_icao": "ZUUU"}
    res = poolmod.resolve_position(f, "ZUUU")
    # 以前这里按"从起飞机场那个方向来"改方位：结果进近机在 6 NM 处横着偏出五边
    # 五海里、还高出剖面 3000 ft，只能俯冲 + 横着掠过机场 + 绕圈落不下来。
    # 现在池里已经按跑道延长线摆好，方位/机头一律不动，起讫只留在标签上。
    check("进近方位保持池里的值（不被起飞机场拽走）",
          abs(res["bearing"] - 123.0) < 1e-9, "%.1f（起飞机场方向 %.1f）" % (res["bearing"], zbaa_brg))
    check("进近机头保持池里的值（对着本场）",
          abs(res["heading"] - 303.0) < 1e-9, "%.1f" % res["heading"])
    check("落点仍在原方位那一侧（方位 123°，不是北京方向 %.0f°）" % zbaa_brg,
          _angdiff(ap.bearing_deg(ap.AIRPORTS["ZUUU"][2], ap.AIRPORTS["ZUUU"][3],
                                  res["lat"], res["lon"]), 123.0) < 0.5)
    check("落点离本场约 10 nm",
          abs(ap.haversine_nm(res["lat"], res["lon"], ap.AIRPORTS["ZUUU"][2],
                              ap.AIRPORTS["ZUUU"][3]) - 10.0) < 0.05)
    check("来源标记写回为 pool", res.get("route_src") == "pool", res.get("route_src"))
    same = poolmod.resolve_position(f, "ZUUU")
    check("同一架两次算出来完全一样（抖动是确定性的，不吃帧）",
          abs(same["bearing"] - res["bearing"]) < 1e-9
          and abs(same["lat"] - res["lat"]) < 1e-9)

    print("[4] 离场航班朝到达机场方向走")
    zggg_brg = _brg("ZUUU", "ZGGG")
    f2 = {"callsign": "TEST0002", "state": "departure", "anchor": "airport",
          "bearing": 10.0, "dist_nm": 3.0, "alt_agl_ft": 2000.0,
          "dep_icao": "ZUUU", "arr_icao": "ZGGG"}
    res2 = poolmod.resolve_position(f2, "ZUUU")
    check("方位改成 本场→到达机场（±抖动以内）",
          _angdiff(res2["bearing"], zggg_brg) <= JIT,
          "%.1f / 期望 %.1f" % (res2["bearing"], zggg_brg))
    check("机头朝目的地（方位本身）", abs(_angdiff(res2["heading"], res2["bearing"])) < 1e-9,
          "%.1f" % res2["heading"])
    check("落点在广州那一侧（纬度比本场低）", res2["lat"] < ap.AIRPORTS["ZUUU"][2],
          "%.2f" % res2["lat"])

    print("[5] 不该动的三种情况不动方位")
    g = {"callsign": "TEST0003", "state": "gate", "anchor": "airport",
         "bearing": 123.0, "dist_nm": 0.4, "alt_agl_ft": 0.0,
         "dep_icao": "ZBAA", "arr_icao": "ZGGG"}
    resg = poolmod.resolve_position(g, "ZUUU")
    check("停机位方位不变（位置由机位绑定决定）", abs(resg["bearing"] - 123.0) < 1e-9,
          resg["bearing"])
    check("停机位仍然记录了起讫", resg["dep_icao"] == "ZBAA" and resg["arr_icao"] == "ZGGG")
    ab = dict(f, anchor="")
    resab = poolmod.resolve_position(ab, "ZUUU")
    check("绝对坐标的航班不改方位", abs(resab["bearing"] - 123.0) < 1e-9)
    off = poolmod.resolve_position(f, "ZUUU", None, {"enable": False})
    check("enable=false 时完全不管起讫，方位保持手填",
          abs(off["bearing"] - 123.0) < 1e-9 and "route_src" not in off)
    keep = poolmod.resolve_position(f, "ZUUU", None, {"affect_bearing": False})
    check("affect_bearing=false 时只记录不改方位",
          abs(keep["bearing"] - 123.0) < 1e-9 and keep["dep_icao"] == "ZBAA")
    noauto = poolmod.resolve_position({"callsign": "X1", "state": "approach",
                                       "anchor": "airport", "bearing": 45.0,
                                       "dist_nm": 8.0, "alt_agl_ft": 2500.0},
                                      "ZUUU", None, {"auto_for_legacy": False})
    check("auto_for_legacy=false 时老条目保持手填方位",
          abs(noauto["bearing"] - 45.0) < 1e-9)

    print("[5b] 列表里显示的航段锚定本场（停机位不能拼成“来处-去处”）")
    g1 = {"callsign": "T1", "state": "gate", "dep_icao": "ZUNC", "arr_icao": "ZWWW"}
    check("停机位显示 本场-下一站", poolmod.route_label(g1, "ZUUU") == "ZUUU-ZWWW",
          poolmod.route_label(g1, "ZUUU"))
    check("停机位的航段一定以本场开头（不会被读成在别的机场起飞）",
          poolmod.route_label(g1, "ZUUU").startswith("ZUUU-"),
          poolmod.route_label(g1, "ZUUU"))
    g2 = {"callsign": "T2", "state": "gate", "dep_icao": "ZUNC", "arr_icao": ""}
    check("停机位只填了来处时显示 来处-本场（刚到）",
          poolmod.route_label(g2, "ZUUU") == "ZUNC-ZUUU", poolmod.route_label(g2, "ZUUU"))
    check("进近显示 来处-本场",
          poolmod.route_label({"state": "approach", "dep_icao": "ZPLJ",
                               "arr_icao": "ZUUU"}, "ZUUU") == "ZPLJ-ZUUU")
    check("离场显示 本场-去处",
          poolmod.route_label({"state": "departure", "dep_icao": "ZUUU",
                               "arr_icao": "ZJSY"}, "ZUUU") == "ZUUU-ZJSY")
    check("飞越照实写两端（只是路过本场上空）",
          poolmod.route_label({"state": "overfly", "dep_icao": "ZLXY",
                               "arr_icao": "ZSNB"}, "ZUUU") == "ZLXY-ZSNB")
    check("没填起讫时是空串，界面显示 -", poolmod.route_label({}, "ZUUU") == "")
    bad_gate = [f5.get("callsign") for f5 in data["flights"]
                if f5.get("state") == "gate" and f5.get("arr_icao")
                and not poolmod.route_label(f5, "ZUUU").startswith("ZUUU-")]
    check("现有池里地面航班的航段全部以本场开头", not bad_gate, bad_gate[:3])

    print("[6] 时刻表与 CSV 带航线")
    sched = sch.Schedule(os.path.join(PLUGIN, "data", "runways.json"), log=lambda m: None)
    flights = _fake_pool()
    rows, rwy = sched.build("ZUUU", flights, "2026-12-28", 12 * 60, 200.0, 8.0, per_flight=1)
    check("班次生成出来了（2 进近 + 1 离场 + 1 过站两腿 = 5 班）", len(rows) == 5, len(rows))
    check("每班都有航线列", all(r.get("route") and r["route"] != "-" for r in rows),
          [r.get("route") for r in rows])
    arr_rows = [r for r in rows if r["kind"] == sch.ARR]
    dep_rows = [r for r in rows if r["kind"] == sch.DEP]
    check("到场航线是 起飞机场-本场",
          all(r["route"].endswith("-ZUUU") for r in arr_rows),
          [r["route"] for r in arr_rows])
    check("离场航线是 本场-到达机场",
          all(r["route"].startswith("ZUUU-") for r in dep_rows),
          [r["route"] for r in dep_rows])
    rows_off, _ = sched.build("ZUUU", flights, "2026-12-28", 12 * 60, 200.0, 8.0,
                              per_flight=1, routes={"enable": False})
    check("routes.enable=false 时航线列写 -",
          all(r["route"] == "-" for r in rows_off), rows_off[0]["route"])

    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "t.csv")
        check("CSV 导出成功", sch.Schedule.to_csv(rows, "ZUUU", "2026-12-28", path))
        with open(path, "r", encoding="utf-8-sig") as fp:
            lines = [l for l in fp.read().splitlines() if l.strip()]
        check("表头有航线列", lines[0].split(",")[5] == "航线", lines[0])
        check("行数对得上", len(lines) == len(rows) + 1, (len(lines), len(rows)))
        check("CSV 里能查到具体航段",
              any("ZBAA-ZUUU" in l for l in lines[1:]), lines[1])

    print("[7] 随机填充：新造的航班全部带起讫，和运行时同一套规则")
    pairs = {"CCA": ["B738", "A320"], "CES": ["A320", "A333"], "CSN": ["B738", "A321"]}
    made = fillmod.random_flights("ZUUU", set(), 24, pairs=pairs, seed=3,
                                  airport_row=ap.AIRPORTS["ZUUU"])
    check("生成条数符合要求", len(made) == 24, len(made))
    check("每条都有起讫", all(f["dep_icao"] and f["arr_icao"] for f in made))
    check("起讫都在机场表里",
          all(f["dep_icao"] in ap.AIRPORTS and f["arr_icao"] in ap.AIRPORTS for f in made))
    check("进近的到达机场都是本场",
          all(f["arr_icao"] == "ZUUU" for f in made if f["state"] == "approach"))
    check("离场的起飞机场都是本场",
          all(f["dep_icao"] == "ZUUU" for f in made if f["state"] == "departure"))
    gate = [f for f in made if f["state"] == "gate"]
    check("停机位两端都有且不同",
          bool(gate) and all(f["dep_icao"] != f["arr_icao"] for f in gate), len(gate))
    check("停机位两端相距都在 80 nm 以上",
          all(_dist(f["dep_icao"], f["arr_icao"]) >= 80.0 for f in gate),
          min([_dist(f["dep_icao"], f["arr_icao"]) for f in gate] or [0]))
    saved = poolmod.normalize(made[0])
    d5, a5, s5 = poolmod.route_for(saved, "ZUUU")
    check("存下来的起讫被认成 pool 来源，不再另派生", s5 == "pool" and
          (d5, a5) == (saved["dep_icao"], saved["arr_icao"]), (s5, d5, a5))
    check("填充出来的方位也按起讫算（离场朝目的地）",
          all(_angdiff(poolmod.resolve_position(f, "ZUUU")["bearing"],
                       _brg("ZUUU", f["arr_icao"])) <= JIT
              for f in made if f["state"] == "departure"))
    jits = [_angdiff(poolmod.resolve_position(f, "ZUUU")["bearing"],
                     _brg("ZUUU", f["arr_icao"]))
            for f in made if f["state"] == "departure"]
    check("抖动幅度不超过 ROUTE_JITTER_DEG", all(j <= JIT for j in jits), jits[:4])
    # 同一航线上的多架：方位靠 ±5° 确定性抖动 + 列表级推开，否则同航线的两架会叠成一个点。
    # 进近不参与这套：它们沿同一条五边延长线、按距离前后排开，方位本来就该一模一样，
    # 推开反而会把飞机挤出五边（见 pool.resolve_positions）。
    data_z, _ = poolmod.load_pool(os.path.join(POOL_DIR, "ZUUU.json"))
    resolved = poolmod.resolve_positions(data_z["flights"], "ZUUU")
    groups = {}
    app_brg = {}
    for r in resolved:
        if r.get("state") not in ("approach", "departure"):
            continue
        key = (r["state"], r.get("dep_icao"), r.get("arr_icao"))
        if r.get("state") == "approach":
            app_brg.setdefault(key[1], set()).add(round(float(r["bearing"]), 3))
            continue
        groups.setdefault(key, []).append(round(r["bearing"], 3))
    dup = [k for k, v in groups.items() if len(v) > 1 and len(set(v)) != len(v)]
    check("同一航线的离场机方位各不相同（不会叠成一个点）", not dup,
          "重复组 %s" % (dup[:2],))
    # 容差 8°：这里比的是"从机场参考点看过去"的方位角。队头摆到 3 NM 之后，最近的
    # 那架与参考点的连线角度和 30 NM 外那架能差 5~6°（参考点离跑道头 1~3 NM），
    # 但它们仍然长在同一条五边延长线上——横向偏出 0 由 check_air 的池几何断言钉住。
    check("同一起飞机场的进近机方位基本一致（都压在五边延长线上，靠距离前后排开）",
          all((max(v) - min(v)) <= 8.0 for v in app_brg.values()),
          "偏移最大 %.1f°" % max([max(v) - min(v) for v in app_brg.values()] or [0.0]))
    check("整张池能一起换算", len(resolved) == len(data_z["flights"]))
    again = poolmod.resolve_positions(data_z["flights"], "ZUUU")
    check("列表级换算也是确定性的（两次结果一致）",
          [round(r["bearing"], 6) for r in resolved] == [round(r["bearing"], 6) for r in again])

    print("[8] 默认池文件整体核对：每条都有站得住的起讫")
    files = sorted(fn for fn in os.listdir(POOL_DIR) if fn.endswith(".json"))
    pools, total, fb, bad = 0, 0, [], []
    for fn in files:
        d, e = poolmod.load_pool(os.path.join(POOL_DIR, fn))
        if e:
            bad.append("%s 读取失败：%s" % (fn, e))
            continue
        field = (d.get("airport_icao") or "").upper()
        if field not in ap.AIRPORTS:
            # 保底池跟着"当前所在机场"走，生成时没有具体机场，起讫留给运行时派生
            fb.append((fn, d.get("flights") or []))
            continue
        pools += 1
        for f3 in d.get("flights") or []:
            total += 1
            cs = f3.get("callsign")
            dpt = str(f3.get("dep_icao") or "").upper()
            arr = str(f3.get("arr_icao") or "").upper()
            st = str(f3.get("state") or "").lower()
            if not dpt or not arr:
                bad.append("%s %s 缺起讫" % (fn, cs))
            elif dpt == arr:
                bad.append("%s %s 起降同一个机场" % (fn, cs))
            elif dpt not in ap.AIRPORTS or arr not in ap.AIRPORTS:
                bad.append("%s %s 起讫不在机场表里" % (fn, cs))
            elif st == "approach" and arr != field:
                bad.append("%s %s 进近的到达机场不是本场" % (fn, cs))
            elif st == "departure" and dpt != field:
                bad.append("%s %s 离场的起飞机场不是本场" % (fn, cs))
            elif _dist(dpt, arr) < poolmod.SAME_CITY_SKIP_NM:
                bad.append("%s %s 两端只隔 %.0f nm" % (fn, cs, _dist(dpt, arr)))
    check("14 个机场池全部读得出来", pools == 14, pools)
    check("每条航班都有合法起讫（共 %d 条）" % total, not bad, bad[:4])
    check("保底池照旧不带起讫（运行时按呼号派生）",
          bool(fb) and all(not f4.get("dep_icao") and not f4.get("arr_icao")
                           for _fn, fl in fb for f4 in fl), [fn for fn, _ in fb])

    print()
    if problems:
        print("FAIL %d/%d 项不通过：" % (len(problems), checks))
        for p in problems:
            print("  - %s" % p)
        return 1
    print("OK：%d 项断言全部通过" % checks)
    return 0


def _fake_pool():
    """两条进近、一条离场、一条停场过站（都写了起讫）。"""
    def f(cs, state, dep, arr):
        return {"callsign": cs, "airline_icao": cs[:3], "ac_type": "A320",
                "state": state, "active_hour_start": 0, "active_hour_end": 24,
                "enabled": True, "is_cn": True, "dep_icao": dep, "arr_icao": arr}
    return [f("ARR0001", "approach", "ZBAA", "ZUUU"),
            f("ARR0002", "approach", "ZGGG", "ZUUU"),
            f("DEP0001", "departure", "ZUUU", "ZSNJ"),
            f("GATE001", "gate", "ZLXY", "ZPPP")]


if __name__ == "__main__":
    sys.exit(main())
