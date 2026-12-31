# -*- coding: utf-8 -*-
"""验证"平行双跑道分开运行"：落地走主跑道，起飞分到第二条平行跑道。

和 check_circuit.py 一样不打开 X-Plane，FakeXp + 每帧 _advance_taxi 推 0.1 秒，
只检查几何和状态机：

1. 13 个有成对平行跑道的机场（有滑行道数据的 13 个）都挑出 dep≠arr，
   且两端同航向、长度 ≥2000 m、横向间距 300~2800 m；
2. ZUTF 的次长跑道 11/29 与主跑道斜交，优雅退回 dep==arr，不抛异常；
3. 一架落地在 02R 滑跑时，另一架离场可以在 02L 对正/起飞，两把锁同时存在，
   落地机不会被推回 hold_short，日志里同时出现两条跑道的占用；
4. ZSPD 第五条跑道 15/33 在间距上限之外，不会被挑成起飞跑道；
5. ZUUU 实测：进近落 02R 的 222 m / 138 kt / 1800 m / 30 kt / 离标线 ≤3 m 不变；
   离场在 02L、航向 22°、满足 700 m 抬轮门槛、145 kt 抬轮。

用法：python tools\\check_multi_runway.py
"""
import json
import math
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "plugin"))

from mytraffic import airports as ap          # noqa: E402
from mytraffic import circuit as ct           # noqa: E402
from mytraffic import config as cfgmod        # noqa: E402
from mytraffic import schedule as smod        # noqa: E402
from mytraffic import taxiways as twmod       # noqa: E402
from mytraffic import traffic as trafficmod   # noqa: E402

PLUGIN = os.path.join(ROOT, "plugin")
ICAO = "ZUUU"
# 玩家站在双流 T2 廊桥边上（和 check_circuit 同一位置，机位/滑行结果才可对照）
PLAYER = (30.5850, 103.9510)
DT = 0.1
MAX_STEPS = 40000

# 数据里除 ZUTF（没有滑行道数据）外的 13 个机场，都有成对的平行跑道
PARALLEL = ["ZBAA", "ZBAD", "ZGGG", "ZGSZ", "ZHHH", "ZLXY", "ZPPP",
            "ZSHC", "ZSNJ", "ZSPD", "ZSSS", "ZUCK", "ZUUU"]

problems = []
lines = []


class FakeXp(object):
    api = None
    simulate = True

    def read_wind(self):
        return 0.0, 0.0


def load_json(name):
    with open(os.path.join(PLUGIN, "data", name), "r", encoding="utf-8") as fh:
        return json.load(fh)


def make_manager(cfg, log=None):
    mgr = trafficmod.TrafficManager(PLUGIN, cfg, FakeXp(), log=log or (lambda s: None))
    table = ap.load_airports(os.path.join(PLUGIN, "data", "airports.json"))
    mgr._ref_elev_ft = float(table[ICAO][4])
    mgr._ref_icao = ICAO
    gates = load_json("gates.json")[ICAO]["gates"]
    mgr._gate_sorted = sorted(gates, key=lambda g: ap.haversine_nm(
        PLAYER[0], PLAYER[1], g["lat"], g["lon"]))
    return mgr, table


def lateral_sep_m(arr_end, dep_end):
    """两个跑道端相对主跑道中线的横向间距（米），和 pick_dep_runway 同一口径。"""
    d = ap.haversine_nm(float(arr_end["lat"]), float(arr_end["lon"]),
                        float(dep_end["lat"]), float(dep_end["lon"])) * ct.NM_TO_M
    brg = ap.bearing_deg(float(arr_end["lat"]), float(arr_end["lon"]),
                         float(dep_end["lat"]), float(dep_end["lon"]))
    return abs(d * math.sin(math.radians(ct.angle_diff(float(arr_end["hdg"]), brg))))


def step(mgr, cs, flight, clock, steps, marks=None):
    """推进 steps 次，每次 DT 秒，记录轨迹 (lat, lon, hdg, mode, alt, speed, dist)。"""
    traj = []
    for _ in range(steps):
        clock[0] += DT
        lat, lon = mgr._advance_taxi(cs, flight)
        st = mgr._taxi.get(cs)
        if st is None:
            traj.append((lat, lon, None, "gone", 0.0, 0.0, 0.0))
            break
        if marks is not None and cs not in marks and st.get("mode") == "vacate" \
                and st.get("exit_anchor") is not None:
            try:
                marks[cs] = (mgr.taxiways.node_pos(st.get("icao"), st.get("exit_anchor")),
                             mgr.taxiways.node_pos(st.get("icao"), st.get("node")))
            except Exception:
                pass
        traj.append((lat, lon, float(st.get("heading") or 0.0), st.get("mode") or "",
                     float(st.get("alt_ft") or 0.0), float(st.get("speed_kt") or 0.0),
                     float(st.get("dist") or 0.0)))
        if st.get("mode") == "park":
            break
    return traj


def _pt_seg_m(p, a, b):
    """点 p 到线段 a→b 的垂直距离（米），等距投影近似，和 check_circuit 同口径。"""
    lat0 = a[0]
    k = math.cos(math.radians(lat0))
    px, py = ((p[1] - a[1]) * 111320.0 * k, (p[0] - a[0]) * 110540.0)
    bx, by = ((b[1] - a[1]) * 111320.0 * k, (b[0] - a[0]) * 110540.0)
    L2 = bx * bx + by * by
    if L2 <= 1e-9:
        return math.hypot(px, py)
    t = max(0.0, min(1.0, (px * bx + py * by) / L2))
    return math.hypot(px - t * bx, py - t * by)


def run_pairs():
    """①13 个平行双跑道机场 × 4 组风：起飞都分到另一条同向平行跑道。"""
    sch = smod.Schedule(os.path.join(PLUGIN, "data", "runways.json"), log=lambda m: None)
    if len(PARALLEL) != 13:
        problems.append("平行机场清单不是 13 个：%d" % len(PARALLEL))
    rows = []
    for icao in PARALLEL:
        block = sch.data.get(icao) or {}
        cands = ct.runway_candidates(block)
        if not cands:
            problems.append("%s：runway_candidates 一个合格候选都没有" % icao)
            continue
        one = None
        for wd, wk in ((0.0, 0.0), (180.0, 0.0), (0.0, 8.0), (180.0, 8.0)):
            rwy, end, _how = ct.pick_end(block, wd, wk)
            dr, de, dh = ct.pick_dep_runway(block, wd, wk, rwy, end)
            if not dr or not de:
                problems.append("%s 风 %03.0f/%d：没挑到第二跑道（%s）"
                                % (icao, wd, wk, dh))
                continue
            if dr is rwy or str(de.get("name") or "") == str(end.get("name") or ""):
                problems.append("%s 风 %03.0f/%d：dep==arr=%s"
                                % (icao, wd, wk, end.get("name")))
                continue
            dhdg = abs(ct.angle_diff(float(end["hdg"]), float(de["hdg"])))
            if dhdg > ct.DEP_PARALLEL_HDG_DEG + 1e-6:
                problems.append("%s 风 %03.0f/%d：起飞端 %s 与落地端 %s 航向差 %.1f°"
                                % (icao, wd, wk, de.get("name"), end.get("name"), dhdg))
            if float(dr.get("length_m") or 0.0) < ct.DEP_RUNWAY_MIN_M:
                problems.append("%s：起飞跑道 %s 长度 %.0f m < %.0f m"
                                % (icao, de.get("name"), float(dr.get("length_m") or 0.0),
                                   ct.DEP_RUNWAY_MIN_M))
            sep = lateral_sep_m(end, de)
            if not (ct.DEP_PARALLEL_MIN_M <= sep <= ct.DEP_PARALLEL_MAX_M):
                problems.append("%s 风 %03.0f/%d：横向间距 %.0f m 不在 %.0f~%.0f m 内"
                                % (icao, wd, wk, sep, ct.DEP_PARALLEL_MIN_M,
                                   ct.DEP_PARALLEL_MAX_M))
            r = sch.pick_runways(icao, wd, wk)
            if r["arr"] != end.get("name") or r["dep"] != de.get("name"):
                problems.append("%s 风 %03.0f/%d：时刻表 %s/%s 与实际交通 %s/%s 不一致"
                                % (icao, wd, wk, r["arr"], r["dep"],
                                   end.get("name"), de.get("name")))
            if one is None:
                one = (icao, end.get("name"), de.get("name"), sep, dhdg)
        if one:
            rows.append(one)
    for icao, a, d, sep, dhdg in rows:
        lines.append("%s：落地 %s → 起飞 %s（同向差 %.1f°、横向间距 %.0f m）"
                     % (icao, a, d, dhdg, sep))
    lines.append("平行选道：%d/13 个机场 × 4 组风全部 dep≠arr，且时刻表同步"
                 % len(rows))


def run_fallback(cfg):
    """②ZUTF 第二条（次长）不是平行跑道：不报错，落地/起飞都退回主跑道。"""
    sch = smod.Schedule(os.path.join(PLUGIN, "data", "runways.json"), log=lambda m: None)
    block = sch.data.get("ZUTF") or {}
    rwy, end, _how = ct.pick_end(block, 0.0, 0.0)
    dr, de, why = ct.pick_dep_runway(block, 0.0, 0.0, rwy, end)
    if dr is not None or de is not None:
        problems.append("ZUTF 没有平行第二跑道却挑到了 %s" % (de or {}).get("name"))
    for wd, wk in ((0.0, 0.0), (180.0, 8.0), (0.0, 8.0)):
        r = sch.pick_runways("ZUTF", wd, wk)
        if not r["arr"] or r["arr"] != r["dep"]:
            problems.append("ZUTF 风 %03.0f/%d：没有优雅退回 dep==arr（%r）"
                            % (wd, wk, r))
    bad = sch.pick_runways("XXXX", 0.0, 0.0)
    if bad["arr"] != "" or bad["dep"] != "":
        problems.append("XXXX 没有跑道数据时返回了非空跑道：%r" % bad)
    mgr, table = make_manager(cfg)
    mgr._ref_elev_ft = float(table["ZUTF"][4])
    mgr._ref_icao = "ZUTF"
    dgeom, dhow = mgr._dep_runway_geom("ZUTF")
    if not dgeom or dgeom.get("name") != end.get("name"):
        problems.append("ZUTF 交通层没有退回主跑道：%r（%s）"
                        % ((dgeom or {}).get("name"), dhow))
    lines.append("回退 ZUTF：次长跑道 11/29 与主跑道 01/19 斜交，dep==arr（%s），"
                 "时刻表与交通层都不报错" % end.get("name"))


def run_departure(cfg):
    """ZUUU 离场从机位推到 02L，实测航向/滑跑距离/抬轮速度。"""
    mgr, table = make_manager(cfg)
    geom, how = mgr._dep_runway_geom(ICAO)
    if not geom:
        problems.append("离场：拿不到跑道几何（%s）" % how)
        return
    if geom.get("name") != "02L":
        problems.append("离场 ZUUU：起飞跑道是 %s（应为 02L）" % geom.get("name"))
    if abs(ct.angle_diff(geom["hdg"], 22.0)) > 0.5:
        problems.append("离场 ZUUU：02L 航向 %.1f°（应约 22°）" % geom["hdg"])
    gate = best_dep_gate(mgr, geom)
    if gate is None:
        problems.append("离场：这个机场找不到能滑到 02L 的机位")
        return
    flight = {
        "callsign": "CCA4102", "state": "gate", "ac_type": "A320",
        "airline_icao": "CCA", "lat": float(gate["lat"]), "lon": float(gate["lon"]),
        "heading": float(gate.get("heading") or 0.0),
        "gate_name": (gate.get("name") or "").split()[-1],
        "alt_ft": float(geom["field_ft"]), "alt_agl_ft": 0.0,
        "dep_icao": ICAO, "arr_icao": "ZULZ",
    }
    clock = [1000.0]
    trafficmod.time = types.SimpleNamespace(time=lambda: clock[0])
    cs = "CCA4102"
    stand = min(mgr._gate_sorted, key=lambda g: ap.haversine_nm(
        PLAYER[0], PLAYER[1], g["lat"], g["lon"]))
    dummy = dict(flight, callsign="CSN9999", lat=float(stand["lat"]),
                 lon=float(stand["lon"]), heading=float(stand.get("heading") or 0.0))
    mgr._assign_taxi([dummy, flight], ICAO, PLAYER[0], PLAYER[1])
    st = mgr._taxi.get(cs)
    if st is None or st.get("kind") != "dep" or not st.get("rwy"):
        problems.append("离场：没选中这架推出（或推出状态缺跑道信息）")
        return
    if (st.get("rwy") or {}).get("name") != "02L":
        problems.append("离场：st['rwy'] 是 %s（应为 02L）"
                        % (st.get("rwy") or {}).get("name"))
    traj = step(mgr, cs, flight, clock, MAX_STEPS)
    modes = [t[3] for t in traj]
    for need in ("push", "taxi", "lineup", "takeoff", "climb"):
        if need not in modes:
            problems.append("离场：没有走到 %s 阶段（走到的：%s）"
                            % (need, "/".join(_order(modes))))
            break
    tk = [t for t in traj if t[3] == "takeoff"]
    cl = [t for t in traj if t[3] == "climb"]
    if tk:
        if abs(ct.angle_diff(geom["hdg"], tk[0][2])) > 1.0:
            problems.append("离场：起飞滑跑航向 %.1f°，与 02L 的 %.1f° 不一致"
                            % (tk[0][2], geom["hdg"]))
    if cl:
        run_m = float(cl[0][6])
        rot_kt = float(cl[0][5])
        rot_hdg = float(cl[0][2])
        # 700 m 是"至少滑跑这么远才允许抬轮"的门槛（TAKEOFF_RUN_M），速度从 0
        # 按 4.5 kt/s 加到 145 kt 本来就要走 1.2 km 左右；这里只钉门槛没被突破。
        if run_m < ct.TAKEOFF_RUN_M - 1.0:
            problems.append("离场：只滑跑 %.0f m 就抬轮（门槛 %.0f m）"
                            % (run_m, ct.TAKEOFF_RUN_M))
        if abs(rot_kt - ct.ROTATE_KT) > 2.0:
            problems.append("离场：抬轮速度 %.1f kt（应 %.0f kt）" % (rot_kt, ct.ROTATE_KT))
        if abs(ct.angle_diff(22.0, rot_hdg)) > 1.0:
            problems.append("离场：抬轮航向 %.1f°（应约 22°）" % rot_hdg)
        lines.append("离场 ZUUU 跑道 %s：航向 %.1f°（约 22°）、抬轮门槛 %.0f m"
                     "（实际滑跑 %.0f m）、%.1f kt 抬轮"
                     % (geom["name"], rot_hdg, ct.TAKEOFF_RUN_M, run_m, rot_kt))
    else:
        problems.append("离场：没有抬轮离地")
    lines.append("离场 ZUUU 阶段顺序 %s" % " → ".join(_order(modes)))


def run_arrival(cfg):
    """ZUUU 进近仍落 02R：钉住 222 m / 138 kt / 1800 m / 30 kt / 离标线 ≤3 m。"""
    mgr, table = make_manager(cfg)
    geom, how = mgr._arr_runway_geom(ICAO)
    if not geom:
        problems.append("进近：拿不到主跑道几何（%s）" % how)
        return
    if geom.get("name") != "02R":
        problems.append("进近 ZUUU：落地跑道是 %s（应为 02R）" % geom.get("name"))
    thr = geom["thr"]
    spawn = ap.offset_position(thr[0], thr[1], (geom["hdg"] + 180.0 - 35.0) % 360.0, 18.0)
    flight = {
        "callsign": "CCA4101", "state": "approach", "ac_type": "A320",
        "airline_icao": "CCA", "lat": spawn[0], "lon": spawn[1],
        "alt_ft": 12000.0, "alt_agl_ft": 12000.0 - geom["field_ft"],
        "heading": 120.0, "dep_icao": "ZBAA", "arr_icao": ICAO,
    }
    clock = [1000.0]
    trafficmod.time = types.SimpleNamespace(time=lambda: clock[0])
    n = mgr._maybe_runway_cycle([flight], ICAO, PLAYER[0], PLAYER[1])
    cs = "CCA4101"
    if not n or mgr._taxi.get(cs) is None:
        problems.append("进近：没放出落地飞机")
        return
    marks = {}
    traj = step(mgr, cs, flight, clock, MAX_STEPS, marks=marks)
    modes = [t[3] for t in traj]
    ro = [t for t in traj if t[3] == "rollout"]
    va = [t for t in traj if t[3] == "vacate"]
    if not ro:
        problems.append("进近：没有走到 rollout")
        return
    first = ro[0]
    # 带符号的沿跑道坐标：正值才是入口内（直线距离分不出入口内外）
    td_m = ct.along_runway_nm(geom, first[0], first[1]) * ct.NM_TO_M
    if abs(td_m - ct.TOUCHDOWN_NM * ct.NM_TO_M) > 2.0:
        problems.append("进近：接地点距入口 %.0f m（应约 222 m）" % td_m)
    if abs(first[5] - 138.0) > 0.5:
        problems.append("进近：接地速度 %.1f kt（应为 138 kt）" % first[5])
    if not va:
        problems.append("进近：没有走到 vacate")
        return
    ex = va[0]
    ex_m = ct.along_runway_nm(geom, ex[0], ex[1]) * ct.NM_TO_M
    if abs(ex_m - 1800.0) > 2.0:
        problems.append("进近：脱离点距入口 %.0f m（应为 1800 m）" % ex_m)
    if abs(ex[5] - 30.0) > 0.5:
        problems.append("进近：脱离速度 %.1f kt（应为 30 kt）" % ex[5])
    off_max = 0.0
    mk = marks.get(cs)
    if mk:
        off_max = max(_pt_seg_m((t[0], t[1]), mk[0], mk[1]) for t in va)
        if off_max > 3.5:
            problems.append("进近：脱离全程离出口标线 %.1f m（应 ≤3 m）" % off_max)
    else:
        problems.append("进近：没有记到出口标线，无法量离标线距离")
    if "park" not in modes:
        problems.append("进近：没有滑到机位停住（最后阶段 %s）" % (modes[-1] if modes else "?"))
    if mgr._cycle_cs or mgr._rwy_lock:
        problems.append("进近：停稳后跑道锁没放（locks=%r）" % mgr._rwy_lock)
    lines.append("进近 ZUUU 跑道 %s：接地点距入口 %.0f m、接地 %.0f kt、"
                 "脱离点 %.0f m、脱离 %.0f kt、全程离出口标线 %.1f m（≤3 m）"
                 % (geom["name"], td_m, first[5], ex_m, ex[5], off_max))


def run_simultaneous(cfg):
    """③02R rollout 与 02L lineup/takeoff 同时占用，两把锁互不等待。"""
    logs = []
    mgr, table = make_manager(cfg, log=logs.append)
    arr_geom, _how = mgr._arr_runway_geom(ICAO)
    dep_geom, _how = mgr._dep_runway_geom(ICAO)
    if not arr_geom or not dep_geom or arr_geom["name"] != "02R" or dep_geom["name"] != "02L":
        problems.append("同时占用：跑道几何不对（arr=%s dep=%s）"
                        % ((arr_geom or {}).get("name"), (dep_geom or {}).get("name")))
        return
    clock = [1000.0]
    trafficmod.time = types.SimpleNamespace(time=lambda: clock[0])
    thr = arr_geom["thr"]
    spawn = ap.offset_position(thr[0], thr[1], (arr_geom["hdg"] + 180.0 - 35.0) % 360.0, 18.0)
    arr_fl = {
        "callsign": "CCA4101", "state": "approach", "ac_type": "A320",
        "airline_icao": "CCA", "lat": spawn[0], "lon": spawn[1],
        "alt_ft": 12000.0, "alt_agl_ft": 12000.0 - arr_geom["field_ft"],
        "heading": 120.0, "dep_icao": "ZBAA", "arr_icao": ICAO,
    }
    if not mgr._maybe_runway_cycle([arr_fl], ICAO, PLAYER[0], PLAYER[1]):
        problems.append("同时占用：没放出 02R 的落地飞机")
        return
    arr_cs = "CCA4101"
    # 先把落地机推到 rollout（接地后开始减速滑跑），这一刻 02R 锁在它身上
    for _ in range(MAX_STEPS):
        if (mgr._taxi.get(arr_cs) or {}).get("mode") == "rollout":
            break
        clock[0] += DT
        mgr._advance_taxi(arr_cs, arr_fl)
    if (mgr._taxi.get(arr_cs) or {}).get("mode") != "rollout":
        problems.append("同时占用：落地机没有进入 rollout")
        return
    if mgr._rwy_lock.get("02R") != (arr_cs, "arr"):
        problems.append("同时占用：02R 的锁不在落地机身上（%r）" % (mgr._rwy_lock,))
        return

    dep_cs = "CCA4102"
    dep_fl = {
        "callsign": dep_cs, "state": "gate", "ac_type": "A320",
        "airline_icao": "CCA", "lat": dep_geom["thr"][0], "lon": dep_geom["thr"][1],
        "heading": dep_geom["hdg"], "alt_ft": float(dep_geom["field_ft"]),
        "alt_agl_ft": 0.0, "dep_icao": ICAO, "arr_icao": "ZULZ",
    }
    dep_st = {
        "kind": "dep", "mode": "hold_short", "cs": dep_cs, "rwy": dep_geom,
        "icao": ICAO, "lat": float(dep_geom["thr"][0]), "lon": float(dep_geom["thr"][1]),
        "heading": float(dep_geom["hdg"]), "last": clock[0], "speed_kt": 0.0,
        "dist": 0.0, "alt_ft": float(dep_geom["field_ft"]), "on_ground": True,
        "travelled": 0.0, "total": 0.0, "path": None, "node": None,
    }
    mgr._taxi_cs.add(dep_cs)
    mgr._taxi[dep_cs] = dep_st
    if mgr._try_lineup(dep_st) is not True or dep_st.get("mode") != "lineup":
        problems.append("同时占用：02R 被落地机占着时，02L 的离场被挡住（mode=%s）"
                        % dep_st.get("mode"))
        return
    if mgr._rwy_lock.get("02L") != (dep_cs, "dep"):
        problems.append("同时占用：02L 的锁没记在离场机身上（%r）" % (mgr._rwy_lock,))
    if mgr._rwy_lock.get("02R") != (arr_cs, "arr"):
        problems.append("同时占用：02L 加锁时把 02R 的锁冲掉了（%r）" % (mgr._rwy_lock,))
    snapshot = None
    saw_both = False
    for _ in range(MAX_STEPS):
        amode = (mgr._taxi.get(arr_cs) or {}).get("mode")
        dmode = (mgr._taxi.get(dep_cs) or {}).get("mode")
        if (amode in ("rollout", "vacate") and dmode in ("lineup", "takeoff")
                and mgr._rwy_lock.get("02R") and mgr._rwy_lock.get("02L")):
            saw_both = True
            if snapshot is None:
                snapshot = (amode, dmode)
        if amode == "hold_short":
            problems.append("同时占用：落地机在 02R 滑跑时被推回了 hold_short")
            break
        if dmode in ("climb", "gone"):
            break
        clock[0] += DT
        mgr._advance_taxi(arr_cs, arr_fl)
        mgr._advance_taxi(dep_cs, dep_fl)
    if not saw_both:
        problems.append("同时占用：没有出现 02R rollout/vacate 与 02L lineup/takeoff "
                        "同时持锁的时刻（locks=%r）" % (mgr._rwy_lock,))
    if not any("在跑道 02R 接地" in s for s in logs):
        problems.append("同时占用：日志里没有 02R 的接地滑跑")
    if not any("滑入 02L 对正" in s for s in logs):
        problems.append("同时占用：日志里没有 02L 的对正")
    if not any("在跑道 02L 入口对正" in s for s in logs):
        problems.append("同时占用：02L 没有进入起飞滑跑")
    if snapshot:
        lines.append("同时占用：02R=%s（%s）与 02L=%s（%s）同时在锁上，互不等待"
                     % (arr_cs, snapshot[0], dep_cs, snapshot[1]))
    lines.append("同时占用日志：%s" % " | ".join(
        [s for s in logs if ("02R" in s and "接地" in s)
         or ("02L" in s and "对正" in s)][:4]))


def run_spd_fifth():
    """④ZSPD 第五条 15/33 不在间距上限内，不会被挑成起飞跑道。"""
    sch = smod.Schedule(os.path.join(PLUGIN, "data", "runways.json"), log=lambda m: None)
    block = sch.data.get("ZSPD") or {}
    rwy, end, _how = ct.pick_end(block, 0.0, 0.0)
    dr, de, how = ct.pick_dep_runway(block, 0.0, 0.0, rwy, end)
    if not dr or not de:
        problems.append("ZSPD：没有挑到平行第二跑道（%s）" % how)
        return
    dep_name = str(de.get("name") or "")
    if dep_name in ("15", "33"):
        problems.append("ZSPD：挑到了第五条跑道 %s（%s）" % (dep_name, how))
    if dep_name == str(end.get("name") or ""):
        problems.append("ZSPD：起飞仍和落地同一条 %s" % dep_name)
    fifths = [r for r in (block.get("runways") or [])
              if set(str(e.get("name") or "") for e in (r.get("ends") or [])) == {"15", "33"}]
    sep5 = None
    if fifths:
        e15 = next(e for e in fifths[0]["ends"] if e.get("name") == "15")
        sep5 = lateral_sep_m(end, e15)
        if sep5 <= ct.DEP_PARALLEL_MAX_M:
            problems.append("ZSPD 第五条 15/33 横距 %.0f m 落在上限内，用例前提不成立" % sep5)
    sep = lateral_sep_m(end, de)
    r = sch.pick_runways("ZSPD", 0.0, 0.0)
    if r["dep"] != dep_name:
        problems.append("ZSPD：时刻表起飞跑道 %s 与实际 %s 不一致" % (r["dep"], dep_name))
    lines.append("浦东 ZSPD：主跑道 %s → 起飞 %s（横距 %.0f m ≤ %.0f m）；"
                 "第五条 15/33 横距 %s m，超出上限不入选"
                 % (end.get("name"), dep_name, sep, ct.DEP_PARALLEL_MAX_M,
                    ("%.0f" % sep5) if sep5 is not None else "?"))


def best_dep_gate(mgr, geom):
    """按选机逻辑同一套规则，找出推出后能滑出最长路线的那个机位。"""
    best = None
    for g in mgr._gate_sorted:
        back = (float(g.get("heading") or 0.0) + 180.0) % 360.0
        end = ap.offset_position(g["lat"], g["lon"], back, 25.0 / 1852.0)
        near = mgr.taxiways.nearest_node(ICAO, end[0], end[1], prefer_dir=back)
        if not near or near[0] > 120.0:
            continue
        try:
            fd = twmod.bearing_deg(mgr.taxiways.node_pos(ICAO, near[1]), geom["thr"])
            pre = mgr.taxiways.path(ICAO, near[1], 4000.0, first_dir=fd)
        except Exception:
            continue
        pts = [end] + list(pre)
        plen = 0.0
        for i in range(1, len(pts)):
            plen += ap.haversine_nm(pts[i - 1][0], pts[i - 1][1],
                                    pts[i][0], pts[i][1]) * ct.NM_TO_M
        if best is None or plen > best[0]:
            best = (plen, g)
    return best[1] if best else None


def _order(modes):
    """把阶段序列压成首次出现的顺序，方便读日志。"""
    out = []
    for m in modes:
        if not out or out[-1] != m:
            out.append(m)
    return out


def main():
    cfg = cfgmod.load_config(PLUGIN)[0]
    cfg.setdefault("circuit", {})
    cfg["circuit"]["enable"] = True
    print("=== 13 个平行双跑道机场：dep≠arr 且同航向 ===")
    run_pairs()
    for ln in lines:
        print("  " + ln)
    print()
    lines.clear()
    print("=== ZUTF 没有平行第二跑道：优雅退回 dep==arr ===")
    run_fallback(cfg)
    for ln in lines:
        print("  " + ln)
    print()
    lines.clear()
    print("=== ZUUU 进近仍落 02R（数字不许变）===")
    run_arrival(cfg)
    for ln in lines:
        print("  " + ln)
    print()
    lines.clear()
    print("=== ZUUU 起飞分到 02L ===")
    run_departure(cfg)
    for ln in lines:
        print("  " + ln)
    print()
    lines.clear()
    print("=== 02R 滑跑与 02L 对正同时占用（两把锁互不等待）===")
    run_simultaneous(cfg)
    for ln in lines:
        print("  " + ln)
    print()
    lines.clear()
    print("=== ZSPD 第五条 15/33 不入选 ===")
    run_spd_fifth()
    for ln in lines:
        print("  " + ln)
    print()
    lines.clear()
    if problems:
        print("FAIL：")
        for p in problems:
            print("  - " + p)
        raise SystemExit(1)
    print("OK：平行第二跑道分流、单跑道回退、双锁同时占用、ZUUU 实测数字全部符合预期")


if __name__ == "__main__":
    main()
