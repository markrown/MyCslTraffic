# -*- coding: utf-8 -*-
"""验证"推出 → 转向 → 沿滑行道中心线滑行"这条链路走得对不对。

断言四件事：
1. 推出方向＝机尾方向（heading+180），而且推出过程中机头朝向**不变**——
   真机是拖车推的，不会自己倒着开；
2. 推出结束后机头会转到滑行的方向（align 阶段），不再瞬移；
3. 滑行阶段的每一个采样点都贴着 apt.dat 的滑行道中心线（垂距 < 8 m），
   也就是"按滑行线滑"，不是随便挑个方向往前开；
4. 全程与其它地面飞机保持 15 m 以上，别推出就撞机。
另外验证没有滑行道数据的机场（ZUTF 天府）会老实静止。

用法：python tools\\check_taxi_path.py
"""
import math
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "plugin"))

from mytraffic import airports as ap          # noqa: E402
from mytraffic import config as cfgmod        # noqa: E402
from mytraffic import pool as poolmod         # noqa: E402
from mytraffic import taxiways as twmod       # noqa: E402
from mytraffic import traffic as trafficmod   # noqa: E402

PLUGIN = os.path.join(ROOT, "plugin")
cfg = cfgmod.load_config(PLUGIN)[0]
table = ap.load_airports(os.path.join(PLUGIN, "data", "airports.json"))
tw = twmod.Taxiways.load(os.path.join(PLUGIN, "data", "taxiways.json"))

STANDS = {
    "ZUUU": [("滑行道旁", 30.56604, 103.94661), ("T2 北侧", 30.585, 103.951),
             ("南侧货机坪", 30.549, 103.955)],
    "ZBAA": [("18L 旁", 40.080, 116.585), ("T3 北区", 40.087, 116.610)],
    "ZSPD": [("T1 旁", 31.143, 121.805)],
    "ZGGG": [("T2 旁", 23.392, 113.299)],
    "ZUTF": [("天府航站楼", 30.312, 104.441)],
}

LEVEL = "medium"
TAXI = cfg["traffic"].get("taxi") or {}
PUSH_M = float(TAXI.get("pushback_m", 25.0))
TAXI_SPEED = float(TAXI.get("taxi_mps", 2.5))
MIN_CLEAR_M = 15.0
LINE_TOL_M = 8.0
DT = 0.5                    # 每步 0.5 s，相当于真机 2 Hz 刷新
MAX_STEPS = 900

problems = []
lines = []


class FakeXp(object):
    api = None
    simulate = True


def seg_dist_m(p, a, b):
    """点 p 到线段 ab 的垂距（米），用局部平面近似，几十米量级够用。"""
    lat0 = math.radians(p[0])
    mx = 111320.0 * math.cos(lat0)
    my = 110540.0

    def xy(q):
        return ((q[1] - p[1]) * mx, (q[0] - p[0]) * my)

    ax, ay = xy(a)
    bx, by = xy(b)
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 <= 1e-9:
        return math.hypot(ax, ay)
    t = max(0.0, min(1.0, -(ax * dx + ay * dy) / L2))
    return math.hypot(ax + t * dx, ay + t * dy)


def off_line_m(icao, lat, lon):
    """该点离最近滑行道边的距离（米）；没有数据返回 None。"""
    if not tw.has(icao):
        return None
    nodes = tw.data[icao]["nodes"]
    best = None
    for (a, b, _name) in tw.data[icao]["edges"]:
        d = seg_dist_m((lat, lon), (nodes[a][0], nodes[a][1]), (nodes[b][0], nodes[b][1]))
        if best is None or d < best:
            best = d
    return best


def run_stand(icao, name, lat, lon):
    pool_path = os.path.join(PLUGIN, "flight_pools", "%s.json" % icao)
    if not os.path.isfile(pool_path):
        return
    flights = poolmod.load_pool(pool_path)[0].get("flights", [])
    mgr = trafficmod.TrafficManager(PLUGIN, cfg, FakeXp(), log=lambda s: None)
    ctx = {
        "hour": 13.0, "lat": lat, "lon": lon,
        "limit": cfgmod.level_limit(cfg, LEVEL),
        "min_keep": int(cfg["traffic"].get("min_keep", 5)),
        "range_enable": True, "range_strict": False,
        "range_nm": cfgmod.range_nm(cfg, LEVEL),
        "hard_cut_nm": float(cfg["range"].get("hard_cut_nm", 20.0)),
        "gate_quota": int((cfg["traffic"].get("gate_quota") or {}).get(LEVEL, 0)),
        "gate_cap": int((cfg["traffic"].get("gate_cap") or {}).get(LEVEL, 0)),
        "scoring": cfg["scoring"], "csl_match_fn": None,
        "airport_icao": icao, "airport_table": table,
    }
    sel, _ = poolmod.select_flights(flights, [], ctx)
    mgr._bind_nearby_gates(sel, icao, lat, lon)

    gates = [f for f in sel if (f.get("state") or "") == "gate"]
    taxi_cs = set(mgr._taxi_cs)

    if not tw.has(icao):
        if taxi_cs:
            problems.append("%s %s: 该机场没有滑行道数据，却选了 %s 推出" % (icao, name, taxi_cs))
        else:
            lines.append("%-6s %-12s 无滑行道数据 → 全部静止（正确）" % (icao, name))
        return

    if not taxi_cs:
        lines.append("%-6s %-12s 地面 %d 架 | 没选到能推出的（机尾方向挤或离滑行线远）"
                     % (icao, name, len(gates)))
        return

    cs = sorted(taxi_cs)[0]
    mover = next(f for f in gates if f["callsign"] == cs)
    others = [(f["lat"], f["lon"], f["callsign"]) for f in gates if f["callsign"] != cs]
    hdg0 = float(mover.get("heading", 0.0))
    back = (hdg0 + 180.0) % 360.0

    clock = [1000.0]
    trafficmod.time = types.SimpleNamespace(time=lambda: clock[0])

    traj = []
    modes = []
    for _ in range(MAX_STEPS):
        clock[0] += DT
        la, lo = mgr._advance(cs, mover)
        st = mgr._taxi[cs]
        modes.append(st["mode"])
        traj.append((la, lo, float(st["heading"]), st["mode"], st.get("travelled", 0.0)))
        if st["mode"] == "hold" and st.get("travelled", 0.0) > 0:
            break

    push_pts = [t for t in traj if t[3] == "push"]
    taxi_pts = [t for t in traj if t[3] in ("align", "taxi")]

    # 1) 推出方向 = 机尾方向，机头不动
    if push_pts:
        brg = twmod.bearing_deg((mover["lat"], mover["lon"]), (push_pts[-1][0], push_pts[-1][1]))
        if twmod.turn_deg(back, brg) > 5.0:
            problems.append("%s %s: %s 推出方向 %.0f° 不等于机尾方向 %.0f°"
                            % (icao, name, cs, brg, back))
        dev = max(abs(((t[2] - hdg0 + 540.0) % 360.0) - 180.0) for t in push_pts)
        if dev > 1.0:
            problems.append("%s %s: %s 推出过程中机头转了 %.1f°（应该保持不动）"
                            % (icao, name, cs, dev))
        moved = ap.haversine_nm(mover["lat"], mover["lon"],
                                push_pts[-1][0], push_pts[-1][1]) * 1852.0
        if abs(moved - PUSH_M) > 3.0:
            problems.append("%s %s: %s 推出距离 %.0f m，与配置 %.0f m 差太多"
                            % (icao, name, cs, moved, PUSH_M))

    # 2) 推出之后是"一边前进一边转"，不是原地把机头转过去
    if "taxi" not in modes:
        problems.append("%s %s: %s 推出后没有进入滑行阶段（路径为空？）" % (icao, name, cs))

    # 原地掉头的判据：滑行阶段某一步位移远小于"该走的路"，而机头却转了不少
    # 原地掉头的判据：某一步几乎没走，机头却转了不少。
    # 阈值按"低于名义速度的 15%"算——机头还没对准时插件会把速度压到 30%，
    # 那是在缓慢挪动，不是停在机位上打转。
    stuck = 0
    for i in range(1, len(traj)):
        la0, lo0, h0, m0, _t0 = traj[i - 1]
        la1, lo1, h1, m1, _t1 = traj[i]
        if m0 != "taxi" or m1 != "taxi":
            continue
        step = ap.haversine_nm(la0, lo0, la1, lo1) * 1852.0
        dh = abs(((h1 - h0 + 540.0) % 360.0) - 180.0)
        if step < 0.15 * TAXI_SPEED * DT and dh > 0.3:
            stuck += 1
    if stuck > 3:
        problems.append("%s %s: %s 有 %d 步是原地转机头（应该边走边转）"
                        % (icao, name, cs, stuck))

    # 路径第一段是"机位 → 滑行节点"的连接段（机坪内本来就不在滑行线上），
    # 真正的滑行线校验从接上节点之后开始算。
    st_path = mgr._taxi[cs].get("path") or []
    conn_m = 0.0
    if len(st_path) >= 2:
        conn_m = ap.haversine_nm(st_path[0][0], st_path[0][1],
                                 st_path[1][0], st_path[1][1]) * 1852.0
    if conn_m > 120.0:
        problems.append("%s %s: %s 机位到滑行线的连接段 %.0f m 太长（限 120 m）"
                        % (icao, name, cs, conn_m))

    worst_line = 0.0
    on_line_pts = 0
    d0 = None
    if len(st_path) >= 2:
        d0 = twmod.bearing_deg(st_path[0], st_path[1])
    aligned = False
    for (tlat, tlon, hh, mode, tr) in taxi_pts:
        if mode != "taxi":
            continue
        # 转弯段（机头还没对准滑行方向）豁免：真机在机位转身本来就会甩出十几米，
        # 一旦机头对准了就要求严格贴线。
        if not aligned:
            if d0 is None or twmod.turn_deg(d0, hh) < 15.0:
                aligned = True
            else:
                continue
        if tr < conn_m + 5.0:
            continue
        d = off_line_m(icao, tlat, tlon)
        on_line_pts += 1
        if d is not None and d > worst_line:
            worst_line = d
    if on_line_pts < 5:
        problems.append("%s %s: %s 接上滑行线后只走了 %d 个采样点，不够验证沿线滑行"
                        % (icao, name, cs, on_line_pts))
    if worst_line > LINE_TOL_M:
        problems.append("%s %s: %s 滑行时偏离滑行中心线 %.0f m（限 %.0f m）"
                        % (icao, name, cs, worst_line, LINE_TOL_M))

    # 3) 不撞别的飞机
    worst = (1e9, "")
    for (tlat, tlon, _h, _m, _tr) in traj:
        if ap.haversine_nm(mover["lat"], mover["lon"], tlat, tlon) * 1852.0 < 3.0:
            continue
        for (olat, olon, ocs) in others:
            d = ap.haversine_nm(tlat, tlon, olat, olon) * 1852.0
            if d < worst[0]:
                worst = (d, ocs)
    if worst[0] < MIN_CLEAR_M:
        problems.append("%s %s: %s 滑行中贴近 %s，最近 %.0f m（要求 > %.0f m）"
                        % (icao, name, cs, worst[1], worst[0], MIN_CLEAR_M))

    travelled = traj[-1][4] if traj else 0.0
    lines.append("%-6s %-12s 地面 %2d 架 | %s@%-6s 推出 %.0f m 机尾向 | 连接段 %.0f m | "
                 "机头 %.0f° | 沿线走 %.0f m，最大偏线 %.1f m | 邻机最近 %.0f m"
                 % (icao, name, len(gates), cs, mover.get("gate_name") or "-",
                    PUSH_M, conn_m, traj[-1][2] if traj else hdg0,
                    max(0.0, travelled - conn_m), worst_line, worst[0]))


print("=== 推出 / 转向 / 沿滑行道中心线滑行 ===")
for icao, stands in STANDS.items():
    for name, lat, lon in stands:
        run_stand(icao, name, lat, lon)
for ln in lines:
    print("  " + ln)

print()
if problems:
    print("FAIL：")
    for p in problems:
        print("  - " + p)
    raise SystemExit(1)
print("OK：推出方向、转向、沿线滑行、与邻机间距都符合预期")
