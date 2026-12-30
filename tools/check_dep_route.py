# -*- coding: utf-8 -*-
"""验证离港滑行走的是到起飞跑道口的最短路，而不是贪心绕远。

复现 CQH0222（双流 140 机位，去 02L）：旧 ``path()`` 按朝向贪心走了 2720 m、
停在离跑道头 3860 m 的地方；现在 ``route()`` 最短路 2264 m，终点离跑道头 9 m。
同时确认 13 个有滑行道数据的机场，起飞跑道头附近都有可作目标的滑行节点。

用法：python tools\\check_dep_route.py
"""
import json
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, "plugin")
sys.path.insert(0, PLUGIN)

from mytraffic import airports as ap          # noqa: E402
from mytraffic import circuit as ct           # noqa: E402
from mytraffic import config as cfgmod        # noqa: E402
from mytraffic import taxiways as twmod       # noqa: E402
from mytraffic import traffic as trafficmod   # noqa: E402

ICAO = "ZUUU"
FAIL = []


def check(name, ok, detail=None):
    print("  [%s] %s%s" % ("OK" if ok else "X", name,
                           "" if detail is None else " %s" % (detail,)))
    if not ok:
        FAIL.append(name)


def plen(pts):
    total = 0.0
    for i in range(1, len(pts)):
        total += ap.haversine_nm(pts[i - 1][0], pts[i - 1][1],
                                 pts[i][0], pts[i][1]) * ct.NM_TO_M
    return total


class FakeXp(object):
    api = None
    simulate = True

    def read_wind(self):
        return 0.0, 0.0


def main():
    cfg = cfgmod.load_config(PLUGIN)[0]
    mgr = trafficmod.TrafficManager(PLUGIN, cfg, FakeXp(), log=lambda s: None)
    table = ap.load_airports(os.path.join(PLUGIN, "data", "airports.json"))
    mgr._ref_elev_ft = float(table[ICAO][4])
    mgr._ref_icao = ICAO

    print("[1] 13 个机场的起飞跑道头都有目标节点")
    tw = mgr.taxiways
    with open(os.path.join(PLUGIN, "data", "runways.json"), "r", encoding="utf-8") as fh:
        rwys = json.load(fh)
    worst = (0.0, "")
    for icao in sorted(tw.airports()):
        block = rwys[icao]
        rwy, end, _how = ct.pick_end(block, 0.0, 0.0)
        dr, de, _how = ct.pick_dep_runway(block, 0.0, 0.0, rwy, end)
        geom = ct.runway_geom(dr, de)
        hit = tw.nearest_taxi_entry(icao, geom["thr"][0], geom["thr"][1], geom["hdg"])
        if not hit:
            FAIL.append("%s 起飞跑道头没有滑行节点" % icao)
            continue
        if hit[0] > worst[0]:
            worst = (hit[0], "%s/%s" % (icao, geom["name"]))
        if hit[0] > 70.0:
            FAIL.append("%s 起飞跑道口目标节点离跑道头 %.0f m" % (icao, hit[0]))
    check("13 个机场全部有联络道入口目标节点且离跑道头 ≤70 m",
          not FAIL, "最远 %.1f m（%s）" % worst)

    print("[2] CQH0222：140 机位 → 02L 实际走最短路")
    dep_geom, how = mgr._dep_runway_geom(ICAO)
    check("起飞跑道仍是 02L", dep_geom and dep_geom["name"] == "02L",
          (dep_geom or {}).get("name"))
    thr = dep_geom["thr"]
    target_hit = tw.nearest_taxi_entry(ICAO, thr[0], thr[1], dep_geom["hdg"])
    target = int(target_hit[1])
    with open(os.path.join(PLUGIN, "data", "gates.json"), "r", encoding="utf-8") as fh:
        gates = json.load(fh)[ICAO]["gates"]
    gate140 = next(g for g in gates
                   if str(g.get("name") or "").strip().split()[-1] == "140")
    stand = next(g for g in gates if g is not gate140)
    flight = {
        "callsign": "CQH0222", "state": "gate", "ac_type": "A320",
        "airline_icao": "CQH", "lat": float(gate140["lat"]),
        "lon": float(gate140["lon"]), "heading": float(gate140.get("heading") or 0.0),
        "gate_name": "140", "alt_ft": float(dep_geom["field_ft"]),
        "alt_agl_ft": 0.0, "dep_icao": ICAO, "arr_icao": "ZSNJ",
    }
    dummy = dict(flight, callsign="DUMMY01", lat=float(stand["lat"]),
                 lon=float(stand["lon"]), heading=float(stand.get("heading") or 0.0))
    clock = [1000.0]
    trafficmod.time = types.SimpleNamespace(time=lambda: clock[0])
    mgr._assign_taxi([dummy, flight], ICAO,
                     float(stand["lat"]), float(stand["lon"]))
    st = mgr._taxi.get("CQH0222")
    check("选中 CQH0222 推出并带目标节点",
          st is not None and st.get("dest_node") == target,
          (st or {}).get("dest_node"))
    if st is None:
        return
    for _ in range(1000):
        if st.get("mode") == "taxi":
            break
        clock[0] += 0.1
        mgr._advance_taxi("CQH0222", flight)
    check("推出到位后进入 taxi", st.get("mode") == "taxi", st.get("mode"))
    path = st.get("path") or []
    route = tw.route(ICAO, st.get("node"), target, avoid_runway=True)
    check("路线由纯滑行道最短路节点组成（不借跑道中线）",
          len(route) >= 2 and len(path) == len(route) + 1
          and abs(plen(path[1:]) - plen(route)) < 1.0,
          "path=%d route=%d" % (len(path), len(route)))
    end_d = ap.haversine_nm(path[-1][0], path[-1][1], thr[0], thr[1]) * ct.NM_TO_M
    check("最短路终点贴住 02L 跑道头（≤20 m）", end_d <= 20.0, "%.1f m" % end_d)
    shortest_len = plen(path[1:])
    check("状态机 total 等于连接段 + 最短路（差 ≤1 m）",
          abs(float(st.get("total") or 0.0) - plen(path)) <= 1.0,
          "total=%.0f path=%.0f" % (float(st.get("total") or 0.0), plen(path)))
    old_dir = twmod.bearing_deg(tw.node_pos(ICAO, st["node"]), thr)
    old_path = tw.path(ICAO, st["node"], st.get("taxi_len") or 300.0,
                       first_dir=old_dir)
    old_len = plen(old_path)
    old_end = ap.haversine_nm(old_path[-1][0], old_path[-1][1], thr[0], thr[1]) * ct.NM_TO_M
    check("比旧贪心短，且旧贪心到不了跑道口",
          shortest_len < old_len - 100.0 and old_end > end_d + 100.0,
          "新 %.0f m / 旧 %.0f m，旧终点距跑道头 %.0f m"
          % (shortest_len, old_len, old_end))

    # 继续推到抬轮：入口附近只许朝跑道方向前进，机头不许转到反方向掉头
    back_hdg = (float(dep_geom["hdg"]) + 180.0) % 360.0
    backward_steps = 0
    min_opposite = 999.0
    start_takeoff = None
    prev = None
    clock[0] += 0.1
    mgr._advance_taxi("CQH0222", flight)
    for _ in range(30000):
        cur = (float(st["lat"]), float(st["lon"]))
        mode = st.get("mode")
        if mode == "climb":
            break
        if mode == "takeoff" and start_takeoff is None:
            start_takeoff = (cur[0], cur[1], float(st.get("heading") or 0.0))
        if mode == "lineup":
            min_opposite = min(min_opposite,
                               abs(ct.angle_diff(back_hdg, float(st.get("heading") or 0.0))))
        if prev is not None:
            step_m = ap.haversine_nm(prev[0], prev[1], cur[0], cur[1]) * ct.NM_TO_M
            d_thr = ap.haversine_nm(thr[0], thr[1], cur[0], cur[1]) * ct.NM_TO_M
            if step_m > 0.2 and (mode in ("lineup", "takeoff")
                                 or (mode == "taxi" and d_thr < 150.0)):
                brg = ap.bearing_deg(prev[0], prev[1], cur[0], cur[1])
                if abs(ct.angle_diff(float(dep_geom["hdg"]), brg)) > 110.0:
                    backward_steps += 1
        prev = cur
        clock[0] += 0.1
        mgr._advance_taxi("CQH0222", flight)
    check("入口附近没有反向滑行/倒车掉头", backward_steps == 0,
          "反向步数 %d" % backward_steps)
    check("对正时机头没有转向跑道反方向", min_opposite > 60.0,
          "离反方向最近 %.1f°" % min_opposite)
    if start_takeoff:
        start_d = ap.haversine_nm(thr[0], thr[1], start_takeoff[0], start_takeoff[1]) * ct.NM_TO_M
        check("从 02L 入口内侧当前点直接起飞（≤20 m，不掉头回退）",
              start_d <= 20.0
              and abs(ct.angle_diff(float(dep_geom["hdg"]), start_takeoff[2])) < 1.0,
              "起飞起点距入口 %.1f m，航向 %.1f°" % (start_d, start_takeoff[2]))
    else:
        FAIL.append("CQH0222 没有进入 takeoff")
    print("  实测 CQH0222 140 机位→02L：最短路 %.0f m（%d 个节点），终点距跑道头 %.0f m；"
          "旧贪心 %.0f m、终点距跑道头 %.0f m；入口反向步数 %d"
          % (shortest_len, len(route), end_d, old_len, old_end, backward_steps))

    print()
    if FAIL:
        print("FAIL %d 项：%s" % (len(FAIL), ", ".join(FAIL)))
        return 1
    print("OK：离港滑行按滑行道图最短路走到起飞跑道口")
    return 0


if __name__ == "__main__":
    sys.exit(main())
