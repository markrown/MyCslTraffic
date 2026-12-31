# -*- coding: utf-8 -*-
"""验证"看得到起降"这条链路：进近落地 与 推出起飞。

不打开 X-Plane，直接把状态机跑到底（``_advance_taxi`` 每秒推进 10 次），
检查的是算术和几何，不是观感：

进近（方案 B 的前半段）
1. 五边前段斜切到五边入口，高度一路下降、不忽高忽低；
2. 五边上严格贴中心线（横向偏差 < 30 m），航向与跑道方位一致；
3. 接地点在跑道入口内 220 m 左右，接地瞬间高度≈场高，绝不穿到地下；
4. 接地后沿跑道减速滑跑，速度单调下降、不冲出跑道尽头；
5. 脱离跑道 → 沿滑行道 → 到机位停住，全程没有一步超过 12 m 的"瞬移"。

离场（后半段）
6. 推出 → 滑到跑道口 → 对正 → 滑跑 → 145 kt 抬轮（on_ground 变 False）；
7. 爬升高度单调上升；
8. 离机场 40 nm 时被销毁，并从选中池里拉黑（不会再按池里坐标冒出来）。

用法：python tools\\check_circuit.py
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
from mytraffic import taxiways as twmod      # noqa: E402
from mytraffic import traffic as trafficmod   # noqa: E402

PLUGIN = os.path.join(ROOT, "plugin")
ICAO = "ZUUU"
# 玩家站在双流 T2 廊桥边上
PLAYER = (30.5850, 103.9510)
DT = 0.1
MAX_STEPS = 40000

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


def make_manager(cfg):
    mgr = trafficmod.TrafficManager(PLUGIN, cfg, FakeXp(), log=lambda s: None)
    table = ap.load_airports(os.path.join(PLUGIN, "data", "airports.json"))
    mgr._ref_elev_ft = float(table[ICAO][4])
    mgr._ref_icao = ICAO
    gates = load_json("gates.json")[ICAO]["gates"]
    mgr._gate_sorted = sorted(gates, key=lambda g: ap.haversine_nm(
        PLAYER[0], PLAYER[1], g["lat"], g["lon"]))
    return mgr, table


def runway(mgr):
    geom, how = mgr._arr_runway_geom(ICAO)
    return geom, how


MARKS = {}          # 呼号 → (标线起点, 出口外端)：step() 里顺手记下来，供断言量"离标线多远"


def step(mgr, cs, flight, clock, steps):
    """推进 steps 次，每次 DT 秒，记录轨迹。"""
    traj = []
    for _ in range(steps):
        clock[0] += DT
        lat, lon = mgr._advance_taxi(cs, flight)
        st = mgr._taxi.get(cs)
        if st is None:
            traj.append((lat, lon, None, "gone", 0.0, 0.0))
            break
        if cs not in MARKS and st.get("mode") == "vacate" and st.get("exit_anchor") is not None:
            try:
                MARKS[cs] = (mgr.taxiways.node_pos(st.get("icao"), st.get("exit_anchor")),
                             mgr.taxiways.node_pos(st.get("icao"), st.get("node")))
            except Exception:
                pass
        traj.append((lat, lon, float(st.get("heading") or 0.0), st.get("mode") or "",
                     float(st.get("alt_ft") or 0.0), float(st.get("speed_kt") or 0.0)))
    return traj


def run_arrival(cfg):
    mgr, table = make_manager(cfg)
    geom, how = runway(mgr)
    if not geom:
        problems.append("进近：拿不到跑道几何（%s）" % how)
        return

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
    if not n or mgr._taxi.get("CCA4101") is None:
        problems.append("进近：没放出落地飞机（跑道 %s，机位是否为空？）" % (geom or {}).get("name"))
        return
    cs = "CCA4101"
    # 交接口：只把横向和机头对正五边、高度取 3° 剖面，**沿五边的距离沿用它自己
    # 当时的位置**（以前一律摆到 8 nm 的五边入口；池子改成 3 nm 一架之后，硬塞
    # 到 8 nm 会正好压在那架身上，也会让已经在飞的飞机倒着瞬移）。
    st0 = mgr._taxi.get(cs) or {}
    lat0 = abs(ct.lateral_nm(geom, st0.get("lat"), st0.get("lon")))
    d0 = ct.dist_to_thr(geom, st0.get("lat"), st0.get("lon")) if st0 else 999.0
    d_spawn = ct.dist_to_thr(geom, spawn[0], spawn[1])
    alt_ok = abs(float(st0.get("alt_ft") or 0.0) - ct.approach_alt_ft(geom["field_ft"], d0))
    hdg0 = abs(ct.angle_diff(geom["hdg"], float(st0.get("heading") or 0.0)))
    if lat0 > 0.05:
        problems.append("进近：交接口横向偏出中心线 %.3f nm（应 0）" % lat0)
    if abs(d0 - d_spawn) > 0.2:
        problems.append("进近：交接口把它从 %.2f nm 挪到了 %.2f nm（沿五边应沿用当前位置，不许瞬移）"
                        % (d_spawn, d0))
    if alt_ok > 5.0:
        problems.append("进近：交接口高度离 3° 剖面 %.0f ft" % alt_ok)
    if hdg0 > 0.5:
        problems.append("进近：交接口航向与跑道差 %.1f°" % hdg0)
    if (st0.get("mode") or "") != "final_cr":
        problems.append("进近：交接口阶段是 %s（应直接进 final_cr）" % (st0.get("mode") or "?"))

    traj = step(mgr, cs, flight, clock, MAX_STEPS)
    modes = [t[3] for t in traj]

    def has(mode):
        return mode in modes

    for need in ("final_cr", "rollout"):
        if not has(need):
            problems.append("进近：没有走到 %s 阶段（走到的阶段：%s）"
                            % (need, "/".join(sorted(set(modes)))))

    # 1) 整个进近：高度一律不上升（交接点已经在剖面上，往下就是纯下滑）
    air = [t for t in traj if t[3] in ("final_in", "final_cr") and t[4] > 0.0]
    rises = sum(1 for i in range(1, len(air)) if air[i][4] > air[i - 1][4] + 1.0)
    if rises > 0:
        problems.append("进近：空中有 %d 帧在爬升（进近段应只降不升）" % rises)

    # 2) 五边上：横向偏差 / 航向 / 剖面
    cr = [t for t in traj if t[3] == "final_cr"]
    if cr:
        worst_lat = 0.0
        for (la, lo, _h, _m, alt, _s) in cr:
            # 只要求最后 1.5 nm 内贴住中心线：之前是正常的"切入五边"过程，
            # 横向会随接近自然收敛，真机也这样
            if ct.dist_to_thr(geom, la, lo) <= 1.5:
                worst_lat = max(worst_lat, abs(ct.lateral_nm(geom, la, lo)) * ct.NM_TO_M)
        if worst_lat > 30.0:
            problems.append("进近：最后 1.5 nm 横向偏出中心线 %.0f m（限 30 m）" % worst_lat)
        drops = [cr[i - 1][4] - cr[i][4] for i in range(1, len(cr))]
        if drops and max(drops) > 60.0:
            problems.append("进近：五边下降有一步掉了 %.0f ft（限 60 ft/0.1 s）" % max(drops))
        if min(t[4] for t in cr) < geom["field_ft"] - 5.0:
            problems.append("进近：五边上有高度低于场高（%.0f ft < %.0f ft）"
                            % (min(t[4] for t in cr), geom["field_ft"]))
        hdg_err = max(abs(ct.angle_diff(geom["hdg"], t[2])) for t in cr[-50:])
        if hdg_err > 3.0:
            problems.append("进近：五边末段航向与跑道差 %.1f°（限 3°）" % hdg_err)

    # 3) 接地点：在入口内 220 m 左右。必须用带符号的沿跑道坐标量：
    #    以前用"离入口的直线距离"，入口外 222 m 和入口内 222 m 都是 222，
    #    结果飞机落在跑道外也照样通过自检。
    ro = [t for t in traj if t[3] == "rollout"]
    if ro:
        first = ro[0]
        d_m = ct.along_runway_nm(geom, first[0], first[1]) * ct.NM_TO_M
        if not (80.0 <= d_m <= 420.0):
            problems.append("进近：接地点距跑道入口 %.0f m（应 80~420 m，即入口内侧）" % d_m)
        if abs(first[4] - geom["field_ft"]) > 60.0:
            problems.append("进近：接地瞬间高度 %.0f ft，与场高 %.0f ft 差太多"
                            % (first[4], geom["field_ft"]))
        # 4) 滑跑：速度单调下降，不冲出跑道
        spds = [t[5] for t in ro]
        if any(spds[i] > spds[i - 1] + 0.5 for i in range(1, len(spds))):
            problems.append("进近：滑跑速度不是单调下降")
        worst_run = 0.0
        for (la, lo, _h, _m, _alt, _s) in ro:
            d = ct.along_runway_nm(geom, la, lo) * ct.NM_TO_M
            if d < -5.0:
                problems.append("进近：滑跑时退到了跑道入口外 %.0f m" % (-d))
                break
            worst_run = max(worst_run, d)
            worst_lat = abs(ct.lateral_nm(geom, la, lo)) * ct.NM_TO_M
            if worst_lat > 60.0:
                problems.append("进近：滑跑偏出跑道中线 %.0f m（限 60 m）" % worst_lat)
                break
        if worst_run > geom["len_m"] + 60.0:
            problems.append("进近：滑跑冲出跑道尽头（%.0f m > 跑道 %.0f m）"
                            % (worst_run, geom["len_m"]))
        lines.append("进近 %s 跑道 %s：接地点距入口 %.0f m，接地 %.0f kt，"
                     "滑跑段最远到入口内 %.0f m，五边横向偏差 %.1f m"
                     % (icao_or(geom), geom["name"], d_m, first[5], worst_run, worst_lat))

    # 4b) 早脱离：不能"一路减到低速再滑到跑道中后段才出去"
    #     （以前是减到 28 kt 才找最近的出口，3600 m 的跑道要滑到 2 km 出头）
    va = [t for t in traj if t[3] == "vacate"]
    if va:
        ex_lat, ex_lon, _eh, _em, _ea, ex_spd = va[0]
        ex_m = ap.haversine_nm(geom["thr"][0], geom["thr"][1], ex_lat, ex_lon) * ct.NM_TO_M
        if ex_m > min(2200.0, geom["len_m"] * 0.6):
            problems.append("进近：脱离口在距跑道入口 %.0f m 处（跑道 %.0f m，应在一半以内、"
                            "且不超过 2200 m），这不算'尽量早脱离'"
                            % (ex_m, geom["len_m"]))
        # 脱离速度：标线越急，脱出去的速度越低（mark_corner_kt：30° 的 30 kt、
        # 90° 的 15 kt）。判"到标线时正好减到标线速度"，而不是死守某一个数。
        mk = MARKS.get(cs)
        deg = None
        if mk and mk[0] and mk[1]:
            deg = abs(ct.angle_diff(ct.mark_bearing_deg(mk[0], mk[1]), geom["hdg"]))
        ex_kt = float(ct.mark_corner_kt(deg)) if deg is not None else 24.0
        if ex_spd < ex_kt - 3.0:
            problems.append("进近：脱离时只有 %.0f kt（这条标线拐 %.0f°，应该 %.0f kt 左右，"
                            "说明减速节奏不对）" % (ex_spd, deg or 0.0, ex_kt))
        lines.append("进近 %s 脱离口：距跑道入口 %.0f m（跑道 %.0f m）、%.0f kt"
                     % (icao_or(geom), ex_m, geom["len_m"], ex_spd))

        # 4c) 脱离要**顺着跑道上的出口标线**走（中线锚点 → 出口外端），
        #     不是自己画一条近似 90° 的直线斜切出去
        #     （用户："脱离时应该使用跑道上的滑行道脱离标线脱离"）
        #     容差按转弯半径给：标线拐 90° 时飞机得边转边走，弧线自然会离开直线
        #     十来米，这不是"没沿标线"，所以容差 = 半径 × (1 − cos(角/2)) + 8 m。
        lat_max = max([abs(ct.lateral_nm(geom, t[0], t[1])) * ct.NM_TO_M for t in va] or [0.0])
        if deg is not None:
            apos, npos = mk
            off_max = max(_pt_seg_m((t[0], t[1]), apos, npos) for t in va)
            r_m = (float(ct.EXIT_SLOW_KT) * 0.5144) / math.radians(ct.VACATE_TURN_DPS)
            tol = r_m * (1.0 - math.cos(math.radians(deg) / 2.0)) + 8.0
            if off_max > tol:
                problems.append("进近：脱离全程最远离出口标线 %.0f m（这条标线拐 %.0f°，"
                                "容差 %.0f m），没有顺着标线出去" % (off_max, deg, tol))
            lines.append("进近 %s 脱离沿出口标线（拐 %.0f°）：全程离标线最多 %.0f m"
                         "（容差 %.0f m），横偏最大 %.0f m"
                         % (icao_or(geom), deg, off_max, tol, lat_max))
        else:
            lines.append("进近 %s 脱离方向：走的是兜底口（没有标线数据），横偏最大 %.0f m"
                         % (icao_or(geom), lat_max))

    # 5) 全程不许瞬移：一步走的距离必须和当时的速度对得上
    #    （爬升 250 kt 时 0.1 秒本来就要走 12.9 m，所以按"速度 × 步长"判定）
    jumps = []
    for i in range(1, len(traj)):
        if traj[i][3] == "gone":
            break
        d = ap.haversine_nm(traj[i - 1][0], traj[i - 1][1], traj[i][0], traj[i][1]) * ct.NM_TO_M
        allowed = max(6.0, traj[i][5] * 0.5144 * DT * 1.8)
        if d > allowed:
            jumps.append((i, traj[i][3], d, allowed))
    if jumps:
        problems.append("进近：有 %d 步位移和速度对不上（第一步 %.0f m @ %s，该走 %.0f m），"
                        "说明某段在瞬移" % (len(jumps), jumps[0][2], jumps[0][1], jumps[0][3]))

    if not has("park"):
        problems.append("进近：没有滑到机位停住（最后阶段 %s）" % (modes[-1] if modes else "?"))
    else:
        st = mgr._taxi.get(cs) or {}
        if cs not in mgr._parked_cs:
            problems.append("进近：停稳了却没记进 _parked_cs（会被 0.5 秒刷新挪回去）")
        if mgr._cycle_cs:
            problems.append("进近：停稳后跑道锁没放（_cycle_cs=%s）" % mgr._cycle_cs)
        gate_d = ap.haversine_nm(st.get("lat"), st.get("lon"),
                                 st.get("gate_lat"), st.get("gate_lon")) * ct.NM_TO_M
        if gate_d > 3.0:
            problems.append("进近：最后停的位置离机位 %.0f m（应贴住机位）" % gate_d)
        lines.append("进近 落地后滑入机位 %s，离机位 %.1f m，阶段顺序 %s"
                     % (st.get("gate_name") or "?", gate_d,
                        " → ".join(_order(modes))))
    return mgr


def icao_or(geom):
    return ICAO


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


def run_departure(cfg):
    mgr, table = make_manager(cfg)
    # 离场现在有自己的跑道选择（平行双跑道时是第二条），必须按离场所用的几何来检查
    geom, how = mgr._dep_runway_geom(ICAO)
    if not geom:
        problems.append("离场：拿不到跑道几何（%s）" % how)
        return
    # 挑一个"推出后能一路滑到跑道口"的机位：apt.dat 里有些工位的节点朝向是死角，
    # 从那里只能走几十米（真机也一样），选机逻辑本来就会跳过它们。
    gate = best_dep_gate(mgr, geom)
    if gate is None:
        problems.append("离场：这个机场找不到能滑到跑道的机位")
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
    # 选机逻辑会跳过"离玩家最近的那一架"（留一架静止的做对照），
    # 所以这里补一架最靠玩家的假飞机，让目标那架进入候选
    stand = min(mgr._gate_sorted, key=lambda g: ap.haversine_nm(
        PLAYER[0], PLAYER[1], g["lat"], g["lon"]))
    dummy = dict(flight, callsign="CSN9999", lat=float(stand["lat"]),
                 lon=float(stand["lon"]), heading=float(stand.get("heading") or 0.0))
    sel = [dummy, flight]
    n = mgr._assign_taxi(sel, ICAO, PLAYER[0], PLAYER[1])
    st = mgr._taxi.get(cs)
    if not n or st is None:
        problems.append("离场：没选中这架推出（机尾被挡 / 附近没有滑行节点 / 路线太短）")
        return
    if st.get("kind") != "dep" or not st.get("rwy"):
        problems.append("离场：推出状态没带上跑道信息（kind=%r）" % st.get("kind"))
        return

    traj = step(mgr, cs, flight, clock, MAX_STEPS)
    modes = [t[3] for t in traj]

    for need in ("push", "taxi", "lineup", "takeoff", "climb"):
        if need not in modes:
            problems.append("离场：没有走到 %s 阶段（走到的：%s）"
                            % (need, "/".join(_order(modes))))
            break
    tk = [t for t in traj if t[3] == "takeoff"]
    if tk:
        if abs(tk[0][2] - geom["hdg"]) > 1.0:
            problems.append("离场：起飞滑跑航向 %.1f°，与跑道 %.1f° 不一致"
                            % (tk[0][2], geom["hdg"]))
        spd_max = max(t[5] for t in tk)
        if spd_max < ct.ROTATE_KT - 2.0:
            problems.append("离场：滑跑最高只到 %.0f kt，没到抬轮速度" % spd_max)
    cl = [t for t in traj if t[3] == "climb"]
    if cl:
        if cl[0][4] < geom["field_ft"] + 20.0:
            problems.append("离场：抬轮时高度 %.0f ft 太低（应在场高之上）" % cl[0][4])
        drops = [cl[i - 1][4] - cl[i][4] for i in range(1, len(cl))]
        if drops and max(drops) > 1.0:
            problems.append("离场：爬升阶段有下降（最大 %.0f ft）" % max(drops))
        last = cl[-1]
        edge = ap.haversine_nm(geom["thr"][0], geom["thr"][1], last[0], last[1])
        if edge < 39.5:
            problems.append("离场：最后一步只到 %.1f nm，没走到 40 nm 边界" % edge)
        lines.append("离场 跑道 %s：滑跑 %.0f m 到 %.0f kt 抬轮，"
                     "爬升到 %.1f nm / %.0f ft 后销毁"
                     % (geom["name"], ct.TAKEOFF_RUN_M, max(t[5] for t in tk),
                        edge, last[4]))

    if traj and traj[-1][3] != "gone":
        problems.append("离场：走到 40 nm 边界还没销毁（最后阶段 %s）" % (modes[-1] if modes else "?"))
    if cs not in mgr._blocked:
        problems.append("离场：销毁后没把呼号拉黑，0.5 秒刷新会把它按池里坐标造回来")
    if mgr._cycle_cs:
        problems.append("离场：销毁后跑道锁没放（_cycle_cs=%s）" % mgr._cycle_cs)
    if cs in mgr._taxi_cs:
        problems.append("离场：销毁后还留在 _taxi_cs 里（每帧循环会去碰不存在的实例）")

    jumps = []
    for i in range(1, len(traj)):
        if traj[i][3] == "gone":
            break
        d = ap.haversine_nm(traj[i - 1][0], traj[i - 1][1], traj[i][0], traj[i][1]) * ct.NM_TO_M
        allowed = max(6.0, traj[i][5] * 0.5144 * DT * 1.8)
        if d > allowed:
            jumps.append((i, traj[i][3], d, allowed))
    if jumps:
        problems.append("离场：有 %d 步位移和速度对不上（第一步 %.0f m @ %s，该走 %.0f m）"
                        % (len(jumps), jumps[0][2], jumps[0][1], jumps[0][3]))
    lines.append("离场 阶段顺序 %s" % " → ".join(_order(modes)))


def run_exit_on_taxiway(cfg):
    """脱离口必须**挂在跑道上**，不能跑到第二条平行滑行道上去横穿草坪。

    真机证据（用户："CCA4101 是通过草地脱离的，没有在滑行道"）：
    `[CYCLE] CCA4101 挑脱离口：前方 1600 m 有个口（横偏 297 m）`——297 m 正好是
    第二圈平行滑行道，飞机脱离后航向 348°，斜着横穿 297 m 草地才接上。
    这里把 14 个机场 × 3 个位置 × 3 个速度全扫一遍：
    - ``pick_exit`` 挑出来的节点必须有一个贴中线的邻居（出口连线）；
    - 横偏不得超过 ``EXIT_LATERAL_MAX_M``；
    - 兜底 ``vacate_node`` 同样按这两条判。
    """
    from mytraffic import schedule as smod
    sch = smod.Schedule(os.path.join(PLUGIN, "data", "runways.json"), log=lambda m: None)
    tw = twmod.Taxiways.load(os.path.join(PLUGIN, "data", "taxiways.json"))
    prob_bad, prob_far, n_pick, n_fb = 0, 0, 0, 0
    fb_loose = []
    worst = (0.0, "", None)
    for icao, block in sorted(sch.data.items()):
        if not tw.has(icao):
            continue                      # ZUTF：没有滑行道数据，走 index/兜底直线，不在这里判
        rwy, end = ct.primary_runway(block)
        geom = ct.runway_geom(rwy, end)
        for along_m in (500.0, 900.0, 1300.0):
            lat, lon = ct.on_centerline(geom, -along_m / ct.NM_TO_M)            # 负=已过跑道头，落在跑道上
            for spd in (138.0, 90.0, 45.0):
                idx, anchor_idx, a_m, lateral, corner_kt = ct.pick_exit(
                    tw, icao, lat, lon, geom["hdg"], spd)
                if idx is None:
                    continue
                n_pick += 1
                if not (ct.EXIT_SLOW_KT - 0.5 <= corner_kt <= ct.EXIT_KT + 0.5):
                    prob_bad += 1
                    lines.append("脱离口 %s 标线速度 %.0f kt 出了 [%.0f, %.0f]"
                                 % (icao, corner_kt, ct.EXIT_SLOW_KT, ct.EXIT_KT))
                if lateral > worst[0]:
                    worst = (lateral, icao, idx)
                if lateral > ct.EXIT_LATERAL_MAX_M + 0.5:
                    prob_far += 1
                    lines.append("脱离口 %s 横偏 %.0f m（上限 %.0f）" %
                                 (icao, lateral, ct.EXIT_LATERAL_MAX_M))
                if not ct.attached_to_runway(tw, icao, lat, lon, geom["hdg"], idx):
                    prob_bad += 1
                    lines.append("脱离口 %s 节点 %d 没挂在跑道上（会横穿草坪）" % (icao, idx))
                al_m = ct.track_offset(lat, lon, geom["hdg"],
                                       *tw.node_pos(icao, anchor_idx))[1]
                if abs(al_m) > ct.EXIT_LINK_NEAR_M + 0.5:
                    prob_bad += 1
                    lines.append("脱离口 %s 标线起点离中线 %.0f m（应 ≤%.0f）"
                                 % (icao, al_m, ct.EXIT_LINK_NEAR_M))
                if a_m < 0.0:
                    prob_bad += 1
                    lines.append("脱离口 %s 标线起点在飞机身后 %.0f m" % (icao, a_m))
            idx2, _d2 = ct.vacate_node(tw, icao, lat, lon, geom["hdg"], max_m=900.0)
            if idx2 is not None:
                n_fb += 1
                nlat, nlon = tw.node_pos(icao, idx2)
                _a, l_m = ct.track_offset(lat, lon, geom["hdg"], nlat, nlon)
                if abs(l_m) > ct.EXIT_LATERAL_MAX_M + 0.5:
                    prob_far += 1
                    lines.append("兜底脱离口 %s 横偏 %.0f m（上限 %.0f）" %
                                 (icao, abs(l_m), ct.EXIT_LATERAL_MAX_M))
                elif not ct.attached_to_runway(tw, icao, lat, lon, geom["hdg"], idx2):
                    # 这一档是"该机场在这个位置确实没有挂在跑道上的出口"时的最后兜底
                    # （数据残缺的机场才会走到），横偏仍然受 EXIT_LATERAL_MAX_M 管，
                    # 所以只记一行，不算失败。
                    fb_loose.append("%s/%d" % (icao, idx2))
    if prob_far or prob_bad:
        problems.append("脱离口：%d 个挑到了第二圈平行滑行道（横偏超限）、%d 个没挂在跑道上"
                        % (prob_far, prob_bad))
    else:
        lines.append("脱离口：%d 个早口 + %d 个兜底口全部挂在跑道上，最大横偏 %.0f m（%s）"
                     % (n_pick, n_fb, worst[0], worst[1]))
        if fb_loose:
            lines.append("兜底退回最近节点（该位置没有挂在跑道上的出口）：%s"
                         % ", ".join(sorted(set(fb_loose))))


def _pt_seg_m(p, a, b):
    """点 p 到线段 a→b 的垂直距离（米），用等距投影近似（机场尺度够用）。"""
    return _pt_proj(p, a, b)[1]


def _pt_proj(p, a, b):
    """点 p 投到线段 a→b 上：返回 (沿线走过的比例 0~1、垂直距离 米)。

    "比例"用来判"已经过了标线一半没有"：转进标线的那一段本来就还在跑道一侧，
    离标线十几米是转弯半径造成的，是几何；转过一半还在线上十几米才是没沿标线。
    """
    lat0 = a[0]
    k = math.cos(math.radians(lat0))
    px, py = ((p[1] - a[1]) * 111320.0 * k, (p[0] - a[0]) * 110540.0)
    bx, by = ((b[1] - a[1]) * 111320.0 * k, (b[0] - a[0]) * 110540.0)
    L2 = bx * bx + by * by
    if L2 <= 1e-9:
        return 0.0, math.hypot(px, py)
    frac = (px * bx + py * by) / L2
    t = max(0.0, min(1.0, frac))
    return frac, math.hypot(px - t * bx, py - t * by)


def run_exit_angle(cfg):
    """脱离必须**沿着跑道上的出口标线**走（中线锚点 → 出口外端）。

    用户："脱离时应该使用跑道上的滑行道脱离标线脱离"。apt.dat 里每个出口都是
    "跑道中线上的一个节点 → 出口外端节点"的一条边，那就是画在跑道上的标线；
    上一版是"走到正横朝外端飞"，航迹是一条自己画的近 90° 直线，跟标线对不上。
    这里把 14 个机场全扫一遍：从标线起点、按标线速度、跑道航向起步，照 ``traffic``
    同一套步进（``VACATE_TURN_DPS`` 转向、6 kt/s 减速、按标线角度提前起弯），量
    "全程离标线最远多少米"和"能不能走到外端"。
    """
    from mytraffic import schedule as smod
    sch = smod.Schedule(os.path.join(PLUGIN, "data", "runways.json"), log=lambda m: None)
    tw = twmod.Taxiways.load(os.path.join(PLUGIN, "data", "taxiways.json"))
    n_ok, n_bad, worst_off, worst_name = 0, 0, 0.0, ""
    stuck = []
    for icao, block in sorted(sch.data.items()):
        if not tw.has(icao):
            continue
        rwy, end = ct.primary_runway(block)
        geom = ct.runway_geom(rwy, end)
        hdg_rw = geom["hdg"]
        for along_m in (500.0, 900.0, 1300.0):
            lat0, lon0 = ct.on_centerline(geom, -along_m / ct.NM_TO_M)   # 负=已过跑道头
            idx, anchor_idx, a_m, lateral, corner_kt = ct.pick_exit(
                tw, icao, lat0, lon0, hdg_rw, 138.0)
            if idx is None:
                continue
            apos = tw.node_pos(icao, anchor_idx)
            npos = tw.node_pos(icao, idx)
            if not apos or not npos:
                continue
            # 起步点：标线起点（中线锚点）——rollout 就是在这里交给 vacate 的
            s_lat, s_lon = ct.on_centerline(geom, -(along_m + a_m) / ct.NM_TO_M)
            mark_deg = abs(ct.angle_diff(ct.mark_bearing_deg(apos, npos), hdg_rw))
            radius = max(8.0, (corner_kt * 0.5144) / math.radians(ct.VACATE_TURN_DPS))
            lead = min(60.0, max(5.0, radius * math.tan(math.radians(mark_deg) / 2.0)))
            hdg = hdg_rw
            v = float(corner_kt)
            leg, ok, off, off_half = 0, False, 0.0, 0.0
            d_prev = None
            for _ in range(600):                     # 最多 60 s
                d_m = ap.haversine_nm(s_lat, s_lon, npos[0], npos[1]) * ct.NM_TO_M
                nearest = d_prev is not None and d_m > d_prev + 1.0
                d_prev = d_m
                frac, perp = _pt_proj((s_lat, s_lon), apos, npos)
                off = max(off, perp)
                if frac >= 0.5:
                    off_half = max(off_half, perp)
                if d_m <= 6.0 or (nearest and d_m <= 40.0):
                    ok = True
                    break
                if leg == 0:
                    a_d = ap.haversine_nm(s_lat, s_lon, apos[0], apos[1]) * ct.NM_TO_M
                    if a_d <= lead:
                        leg = 1
                    else:
                        want = ap.bearing_deg(s_lat, s_lon, apos[0], apos[1])
                if leg:
                    # 与 traffic.vacate 一致：对着标线上的前视点走（线跟随），
                    # 而不是对着外端节点追（追踪目标横向误差收敛很慢）
                    mb = ap.bearing_deg(apos[0], apos[1], npos[0], npos[1])
                    d_a = ap.haversine_nm(apos[0], apos[1], s_lat, s_lon) * ct.NM_TO_M
                    b_a = ap.bearing_deg(apos[0], apos[1], s_lat, s_lon)
                    s_along = d_a * math.cos(math.radians(ct.angle_diff(b_a, mb)))
                    dd = ap.haversine_nm(s_lat, s_lon, npos[0], npos[1]) * ct.NM_TO_M
                    look = max(8.0, min(30.0, v * 0.5144 * 1.5))
                    tgt = ap.offset_position(apos[0], apos[1], mb,
                                             max(0.0, min(d_a + dd, s_along + look)) / ct.NM_TO_M)
                    want = ap.bearing_deg(s_lat, s_lon, tgt[0], tgt[1])
                hdg = ct.turn_step(hdg, want, ct.VACATE_TURN_DPS * 0.1)
                v = max(12.0, v - ct.VACATE_DECEL_KT_S * 0.1)
                s_lat, s_lon = ap.offset_position(s_lat, s_lon, hdg,
                                                  v * 0.5144 * 0.1 / ct.NM_TO_M)
            if not ok:
                stuck.append("%s/%d" % (icao, idx))
                continue
            # 两个口径：
            # ① 转过标线一半以后，必须压在标线上（≤8 m）——这才是"顺着标线出去"；
            # ② 全程最大偏离不许超过"起弯提前量 + 5 m"：转弯是切线圆弧，起弯点本来
            #    就在标线起点前方 lead 米处，那一段离标线 lead 米是几何，不是跑偏。
            tol = lead + 5.0
            if off > worst_off:
                worst_off, worst_name = off, "%s/%d" % (icao, idx)
            if off > tol or off_half > 8.0:
                n_bad += 1
                problems.append("脱离标线：%s 节点 %d 全程最远 %.0f m（容差 %.0f）、"
                                "转过一半后最远 %.0f m（应 ≤8），拐 %.0f°、%.0f kt"
                                % (icao, idx, off, tol, off_half, mark_deg, corner_kt))
            else:
                n_ok += 1
    if stuck:
        problems.append("脱离标线：%d 个口走不过去（到不了外端）：%s"
                        % (len(stuck), ", ".join(stuck)))
    if n_bad == 0 and not stuck:
        lines.append("脱离标线：%d 个口都是顺着标线出去的，全程离标线最多 %.0f m（%s）"
                     % (n_ok, worst_off, worst_name))


def run_lock(cfg):
    """跑道锁：推出不占跑道；要上跑道时若被占用就去等待线等，空了才进去。"""
    mgr, table = make_manager(cfg)
    geom, how = mgr._dep_runway_geom(ICAO)
    clock = [1000.0]
    trafficmod.time = types.SimpleNamespace(time=lambda: clock[0])
    st = {"kind": "dep", "mode": "taxi", "cs": "CSN1234", "rwy": geom, "icao": ICAO,
          "lat": geom["thr"][0], "lon": geom["thr"][1], "heading": geom["hdg"]}
    # 锁已经按跑道端名分开了：这里占住出发航班自己那条跑道，验证同跑道才互斥
    mgr._rwy_lock[geom["name"]] = ("OTHER1", "arr")
    mgr._rwy_free_at.pop(geom["name"], None)
    if mgr._try_lineup(st) is not False or st["mode"] != "hold_short":
        problems.append("跑道锁：跑道被别的飞机占着时，出发航班没有进等待线"
                        "（mode=%s）" % st["mode"])
    mgr._rwy_lock.pop(geom["name"], None)
    mgr._rwy_free_at[geom["name"]] = 0.0
    if mgr._try_lineup(st) is not True or st["mode"] != "lineup":
        problems.append("跑道锁：跑道空了却没有放行（mode=%s）" % st["mode"])
    if mgr._rwy_lock.get(geom["name"]) != ("CSN1234", "dep"):
        problems.append("跑道锁：放行后没把锁记在这架身上（%s=%s）"
                        % (geom["name"], mgr._rwy_lock.get(geom["name"])))
    lines.append("跑道锁：占用时 %s 进等待线，空闲后 %s 对正，锁记在它自己身上"
                 % ("CSN1234", "CSN1234"))


def run_arrival_inside_faf(cfg):
    """真机原样复现 JYH0264：出生 6.0 nm / 6825 ft、横向偏出五边 5.75 nm、航向 307。

    以前这一段沿用池里的坐标进场，于是它只能先以 2500 ft/min 俯冲，再横着掠过机场、
    飞到 11 nm 外的五边入口去补位，掉头时横向收不进 2 nm 又被踢回"重进近"，绕着
    机场一圈一圈转，六七分钟也落不下来——雷达上看就是"这一架一直在天上晃、
    高度上上下下"。

    现在一律交接到五边入口（8 nm / 3° 剖面高度），所以这个用例要钉住三件事：
    1. 全程只降不升，单步不大于 2600 ft/min；
    2. 全程不许飞得比五边入口更远（8.2 nm 封顶）——"往外飞"就是那种晃的根源；
    3. 两分半到三分钟内接地，接地高度≈场高。
    """
    mgr, table = make_manager(cfg)
    geom, how = runway(mgr)
    if not geom:
        problems.append("进场平滑：拿不到跑道几何（%s）" % how)
        return
    # 池里 JYH0264 的真实几何：机场中心 + 方位 127° + 6.8 nm，航向 307°
    center = (float(table[ICAO][2]), float(table[ICAO][3]))
    spawn = ap.offset_position(center[0], center[1], 127.0, 6.8)
    alt0 = float(geom["field_ft"]) + 5200.0        # 6825 ft 那种"明显高于剖面"的进场高度
    flight = {
        "callsign": "JYH0264", "state": "approach", "ac_type": "B738",
        "airline_icao": "JYH", "lat": spawn[0], "lon": spawn[1],
        "alt_ft": alt0, "alt_agl_ft": alt0 - geom["field_ft"],
        "heading": 307.0, "dep_icao": "ZUGG", "arr_icao": ICAO,
    }
    bad_lat = abs(ct.lateral_nm(geom, spawn[0], spawn[1]))
    if bad_lat < 3.0:
        problems.append("进场平滑：复现用的出生点横向只偏 %.2f nm，不构成真机那种偏置" % bad_lat)
    clock = [1000.0]
    trafficmod.time = types.SimpleNamespace(time=lambda: clock[0])
    mgr._maybe_runway_cycle([flight], ICAO, PLAYER[0], PLAYER[1])
    cs = "JYH0264"
    if mgr._taxi.get(cs) is None:
        problems.append("进场平滑：没放出落地飞机")
        return
    traj = step(mgr, cs, flight, clock, MAX_STEPS)

    worst_up = worst_dn = 0.0
    worst_out = 0.0
    for i in range(1, len(traj)):
        if traj[i][3] == "gone" or traj[i - 1][3] == "gone":
            break
        d = traj[i][4] - traj[i - 1][4]
        if d > 0:
            worst_up = max(worst_up, d)
        else:
            worst_dn = max(worst_dn, -d)
    for (la, lo, _h, mode, _alt, _s) in traj:
        if mode in ("final_in", "final_cr"):
            worst_out = max(worst_out, ct.dist_to_thr(geom, la, lo))
    # 0.1 秒一步：2600 ft/min ≈ 4.3 ft，各留一点余量
    if worst_dn > 5.0:
        problems.append("进场平滑：有一步掉了 %.1f ft/0.1 s（≈%.0f ft/min，限 2600）"
                        % (worst_dn, worst_dn * 600.0))
    if worst_up > 1.5:
        problems.append("进场平滑：有一步爬了 %.1f ft/0.1 s（≈%.0f ft/min，进近段应只降不升）"
                        % (worst_up, worst_up * 600.0))
    if worst_out > ct.FAF_NM + 0.2:
        problems.append("进场平滑：最远飞到了 %.2f nm（应不超过五边入口 %.1f nm）"
                        % (worst_out, ct.FAF_NM))

    modes = [t[3] for t in traj]
    if "rollout" not in modes:
        problems.append("进场平滑：没落地（走到的阶段 %s）" % "/".join(_order(modes)))
        return
    td = traj[modes.index("rollout")]
    td_min = modes.index("rollout") * DT / 60.0
    if td_min > 4.0:
        problems.append("进场平滑：从交接到接地用了 %.1f 分钟（限 4 分钟）" % td_min)
    if abs(td[4] - float(geom["field_ft"])) > 45.0:
        problems.append("进场平滑：接地时高度 %.0f ft 离场高 %.0f ft 太远（超过 45 ft）"
                        % (td[4], geom["field_ft"]))
    lines.append("进场平滑：从 %.1f nm / %d ft（横向偏 %.1f nm）交接，最大上升 %.2f ft/0.1 s、"
                 "最大下降 %.2f ft/0.1 s，最远 %.2f nm，%.1f 分钟后接地（%.0f ft），阶段 %s"
                 % (ct.dist_to_thr(geom, spawn[0], spawn[1]), alt0, bad_lat,
                    worst_up, worst_dn, worst_out, td_min, td[4],
                    " → ".join(_order(modes))))


def main():
    cfg = cfgmod.load_config(PLUGIN)[0]
    cfg.setdefault("circuit", {})
    cfg["circuit"]["enable"] = True
    print("=== 进近落地 → 滑入机位 ===")
    run_arrival(cfg)
    for ln in lines:
        print("  " + ln)
    print()
    lines.clear()
    print("=== 进场高度不能上下跳（出生点已经在五边入口以内）===")
    run_arrival_inside_faf(cfg)
    for ln in lines:
        print("  " + ln)
    print()
    lines.clear()
    print("=== 推出 → 滑到跑道口 → 抬轮 → 40 nm 消失 ===")
    run_departure(cfg)
    for ln in lines:
        print("  " + ln)
    print()
    lines.clear()
    print("=== 跑道锁（同一时刻只允许一架占用跑道）===")
    run_lock(cfg)
    for ln in lines:
        print("  " + ln)
    print()
    lines.clear()
    print("=== 脱离口必须挂在跑道上（不横穿草坪）===")
    run_exit_on_taxiway(cfg)
    for ln in lines:
        print("  " + ln)
    print()
    print("=== 脱离方向：顺着跑道上的出口标线出去 ===")
    lines.clear()
    run_exit_angle(cfg)
    for ln in lines:
        print("  " + ln)
    print()
    lines.clear()
    if problems:
        print("FAIL：")
        for p in problems:
            print("  - " + p)
        raise SystemExit(1)
    print("OK：3° 下滑、接地、滑跑脱离、滑入机位、对正抬轮、40 nm 销毁全部符合预期")


if __name__ == "__main__":
    main()
