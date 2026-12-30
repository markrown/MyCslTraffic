# -*- coding: utf-8 -*-
"""验证"天上的飞机真的在飞"和"进近航班压在五边延长线上"。

两部分，都不开 X-Plane：

A. 池里的进近几何
   每张机场池里，`approach` 航班必须落在跑道延长线上（横向偏差 ≤ 0.05 NM），
   高度正好在 3° 剖面上（离地 ≈ 距离 × 318 ft，误差 ≤ 400 ft）。以前这里是
   "机场中心 + 随机方位 + 随机高度"，6 NM 上给 6800 ft（13° 下滑角），飞机只能
   俯冲、横着掠过机场、绕圈不下来。

B. 背景空中航班每帧推进（`tick_air`）
   1. 0.1 秒推进一次，走出的距离 = 速度 × 时间（误差 < 2%）；
   2. 高度不变（复飞除外），heading 不变；
   3. 飞出 `despawn_nm` 之后被销毁并拉黑，不会按池里的原位置马上重新出现；
   4. `[motion] enable = false` 时一动不动（老行为）。

用法：python tools\\check_air.py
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
from mytraffic import pool as poolmod         # noqa: E402
from mytraffic import traffic as trafficmod   # noqa: E402

PLUGIN = os.path.join(ROOT, "plugin")
POOLS = os.path.join(PLUGIN, "flight_pools")
DT = 0.1

REFS = ["libxplanemp/controls/gear_ratio",
        "libxplanemp/controls/flap_ratio",
        "libxplanemp/controls/slat_ratio",
        "libxplanemp/controls/speed_brake_ratio",
        "libxplanemp/controls/thrust_ratio",
        "libxplanemp/controls/nav_lites_on",
        "libxplanemp/controls/beacon_lites_on",
        "libxplanemp/controls/strobe_lites_on",
        "libxplanemp/controls/taxi_lites_on",
        "libxplanemp/controls/landing_lites_on"]

problems = []
lines = []


class FakeXp(object):
    api = None
    simulate = True

    def __init__(self):
        self.last = None
        self.datas = []          # [(height, anim data)] —— 给"起落架该什么时候放"取证

    def read_wind(self):
        return 0.0, 0.0

    def ensure_csl_datarefs(self):
        return REFS

    def set_instance_position(self, inst, lat, lon, alt_ft, hdg, pitch=0.0, roll=0.0, data=()):
        self.last = (lat, lon, alt_ft, hdg)
        self.datas.append((float(alt_ft), data))
        return True

    def destroy_instance(self, inst):
        return True

    def obj_handle(self, path):
        return "h:%s" % path


def load_runways():
    with open(os.path.join(PLUGIN, "data", "runways.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)


def load_pool(icao):
    path = os.path.join(POOLS, "%s.json" % icao)
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)["flights"]


# ---------------------------------------------------------------- A 池几何
def check_pool_geometry():
    runways = load_runways()
    table = ap.load_airports(os.path.join(PLUGIN, "data", "airports.json"))
    worst_lat = worst_alt = 0.0
    worst_gap = 99.0
    worst_where = ""
    n_app = 0
    for icao in sorted(runways.keys()):
        if not os.path.exists(os.path.join(POOLS, "%s.json" % icao)):
            continue
        block = runways[icao]
        rwy = None
        for r in block.get("runways") or []:
            if rwy is None or float(r.get("length_m") or 0) > float(rwy.get("length_m") or 0):
                rwy = r
        if not rwy:
            continue
        ends = sorted(rwy["ends"], key=lambda e: float(e.get("hdg") or 0.0) % 360.0)
        geom = ct.runway_geom(rwy, ends[0])
        geom["field_ft"] = float(table[icao][4])
        flights = poolmod.resolve_positions(load_pool(icao), icao, table)
        dists = []
        for f in flights:
            if str(f.get("state") or "").lower() != "approach":
                continue
            n_app += 1
            lat, lon = float(f["lat"]), float(f["lon"])
            side = abs(ct.lateral_nm(geom, lat, lon))
            d = ct.dist_to_thr(geom, lat, lon)
            dists.append((d, f.get("callsign")))
            want = ct.glide_alt_ft(float(table[icao][4]), d)
            err = abs(float(f.get("alt_ft") or 0.0) - want)
            if side > worst_lat:
                worst_lat = side
                worst_where = "%s %s" % (icao, f.get("callsign"))
            worst_alt = max(worst_alt, err)
            if side > 0.05:
                problems.append("池几何：%s %s 横向偏出五边 %.2f NM"
                                % (icao, f.get("callsign"), side))
            if err > 400.0:
                problems.append("池几何：%s %s 高度离 3° 剖面 %.0f ft（%.1f NM 处 %.0f ft）"
                                % (icao, f.get("callsign"), err, d, float(f.get("alt_ft") or 0)))
        # 同一条五边前后两架的间隔必须 ≥ 5 NM：以前 6~14 NM 等分，10 架只有 0.9 NM，
        # 看起来就是三四架贴着同时进近（用户抱怨的那一幕）；3 NM 也被用户判"不够"，
        # 现在按 5 NM 铺开，5 NM 在 3° 剖面上差 1 591 ft。
        dists.sort()
        for i in range(1, len(dists)):
            gap = dists[i][0] - dists[i - 1][0]
            worst_gap = min(worst_gap, gap)
            if gap < 5.0 - 0.05:
                problems.append("进近间隔：%s %s 与 %s 只差 %.2f NM（要求 ≥5.0）"
                                % (icao, dists[i - 1][1], dists[i][1], gap))
    lines.append("池几何：%d 架进近全部压在五边延长线上，最大横向偏出 %.3f NM（%s），"
                 "高度离 3° 剖面最大 %.0f ft，同五边最小前后间隔 %.2f NM"
                 % (n_app, worst_lat, worst_where or "-", worst_alt, worst_gap))


# ---------------------------------------------------------------- B 空中推进
def make_manager(enable=True):
    cfg = cfgmod.load_config(PLUGIN)[0]
    cfg.setdefault("motion", {})
    cfg["motion"]["enable"] = enable
    cfg["motion"]["max_drift_nm"] = 8.0
    cfg.setdefault("circuit", {})
    cfg["circuit"]["despawn_nm"] = 40.0
    mgr = trafficmod.TrafficManager(PLUGIN, cfg, FakeXp(), log=lambda s: None)
    table = ap.load_airports(os.path.join(PLUGIN, "data", "airports.json"))
    mgr._ref_elev_ft = float(table["ZUUU"][4])
    mgr._ref_icao = "ZUUU"
    mgr._field_lat = float(table["ZUUU"][2])
    mgr._field_lon = float(table["ZUUU"][3])
    mgr._runways_data = load_runways()
    clock = [1000.0]
    trafficmod.time = types.SimpleNamespace(time=lambda: clock[0])
    return mgr, clock


def add_air_flight(mgr, cs, lat, lon, alt, hdg, spd, state="overfly"):
    flight = {
        "callsign": cs, "state": state, "ac_type": "A320", "airline_icao": "CCA",
        "lat": lat, "lon": lon, "alt_ft": alt, "alt_agl_ft": 0.0,
        "heading": hdg, "speed_kts": spd, "enabled": True,
    }
    mgr._flights[cs] = {
        "insts": ["inst-%s" % cs], "objs": ["o1"], "flight": flight,
        "pos": (lat, lon), "heading": hdg, "alt_ft": alt, "on_ground": False,
        "driven": True,
    }
    return flight


def check_motion():
    mgr, clock = make_manager(False)
    add_air_flight(mgr, "OFF0001", 30.65, 103.95, 20000.0, 90.0, 400.0)
    for _ in range(20):
        clock[0] += DT
        mgr.tick_air()
    pos = mgr._flights["OFF0001"]["pos"]
    moved = ap.haversine_nm(30.65, 103.95, pos[0], pos[1])
    if moved > 1e-6:
        problems.append("空中推进：motion 关着，飞机却挪了 %.4f NM" % moved)
    lines.append("空中推进：motion 关着时一动不动（挪动 %.4f NM）" % moved)

    # 停机位上的飞机：motion 打开也必须钉死。曾经 _advance 不判 gate，机坪上的飞机
    # 会按池里 speed 沿机头方向"打滑"，漂到 max_drift_nm 再被弹回原位。
    mgr_g, clock_g = make_manager(True)
    g = add_air_flight(mgr_g, "GATE001", 30.66, 103.96, 1690.0, 21.8, 300.0, state="gate")
    for _ in range(10):
        clock_g[0] += DT
        mgr_g.tick_air()
        mgr_g._advance("GATE001", g)
    gp = mgr_g._flights["GATE001"]["pos"]
    g_moved = ap.haversine_nm(30.66, 103.96, gp[0], gp[1])
    if g_moved > 1e-6:
        problems.append("停机位：motion 打开后机位上的飞机挪了 %.4f NM（会在机坪上打滑）" % g_moved)
    lines.append("停机位：motion 打开也一动不动（挪动 %.4f NM）" % g_moved)

    mgr, clock = make_manager(True)
    f = add_air_flight(mgr, "ON00001", 30.80, 103.95, 20000.0, 90.0, 400.0)
    mgr.tick_air()                       # 第一次只立时间戳，dt=0，不算位移
    start = mgr._flights["ON00001"]["pos"]
    n = 20
    for _ in range(n):
        clock[0] += DT
        mgr.tick_air()
    end = mgr._flights["ON00001"]["pos"]
    got = ap.haversine_nm(start[0], start[1], end[0], end[1])
    want = 400.0 * (DT * n) / 3600.0
    if abs(got - want) > want * 0.02:
        problems.append("空中推进：%.1f 秒走了 %.3f NM，应为 %.3f NM" % (DT * n, got, want))
    st = mgr._flights["ON00001"]
    if abs(float(st["alt_ft"]) - 20000.0) > 1.0:
        problems.append("空中推进：高度从 20000 变成了 %.0f" % float(st["alt_ft"]))
    if abs(float(st["heading"]) - 90.0) > 0.01:
        problems.append("空中推进：heading 从 90 变成了 %.1f" % float(st["heading"]))
    lines.append("空中推进：%.1f 秒按 400 kt 走了 %.3f NM（应 %.3f），高度/航向不变"
                 % (DT * n, got, want))

    # 刚建出来的那架：rec 里还没有 alt_ft / heading（这两个以前只由 `_sync_instances`
    # 写位置时顺手写，而 driven 的飞机又被跳过了 → tick_air 每帧 KeyError，
    # 整片天空就停在出生点，用户看到的就是"天上的飞机根本没动"）。
    mgr_f, clock_f = make_manager(True)
    add_air_flight(mgr_f, "NEW0001", 30.90, 103.90, 18000.0, 45.0, 300.0)
    for _k in ("alt_ft", "heading"):
        mgr_f._flights["NEW0001"].pop(_k, None)
    _err = None
    try:
        for _ in range(6):
            clock_f[0] += DT
            mgr_f.tick_air()
    except Exception as exc:                       # noqa: BLE001  (测试里就是要抓住它)
        _err = exc
    if _err is not None:
        problems.append("空中推进：rec 缺 alt_ft/heading 时 tick_air 抛异常（%s）"
                        "——真机上每帧都抛，飞机永远停在出生点" % _err)
    else:
        _r = mgr_f._flights["NEW0001"]
        if abs(float(_r["alt_ft"]) - 18000.0) > 1.0:
            problems.append("空中推进：rec 缺 alt_ft 时应退回池里 18000，实得 %.0f"
                            % float(_r["alt_ft"]))
        if abs(float(_r["heading"]) - 45.0) > 0.01:
            problems.append("空中推进：rec 缺 heading 时应退回池里 45，实得 %.1f"
                            % float(_r["heading"]))
    lines.append("空中推进：rec 里缺 alt_ft/heading 也不抛异常，退回池里的出生值")

    # 一路飞出 40 NM：必须被回收 + 拉黑
    mgr, clock = make_manager(True)
    add_air_flight(mgr, "FAR0001", 30.80, 103.95, 20000.0, 90.0, 480.0)
    gone_at = None
    for i in range(4000):
        clock[0] += DT
        mgr.tick_air()
        if "FAR0001" not in mgr._flights:
            gone_at = DT * i
            break
    if gone_at is None:
        d = ap.haversine_nm(mgr._field_lat, mgr._field_lon,
                           mgr._flights["FAR0001"]["pos"][0], mgr._flights["FAR0001"]["pos"][1])
        problems.append("空中推进：飞了 %.0f 秒仍在（离机场 %.1f NM），没被回收" % (DT * 4000, d))
    else:
        if "FAR0001" not in mgr._blocked:
            problems.append("空中推进：飞远了被销毁，但没拉黑（下一轮会立刻按原位置弹回来）")
        lines.append("空中推进：%s 秒后飞出 40 NM 被回收并拉黑" % ("%.0f" % gone_at))
    if getattr(mgr, "_air_hit", 0) < 1:
        problems.append("空中推进：回收计数 _air_hit 没有增加")

    # 复飞：进近机到了跑道头还没被接走，必须拉起来
    mgr, clock = make_manager(True)
    geom, _how = mgr._runway_geom("ZUUU")
    thr = geom["thr"]
    # 门限是 1.0 nm（留出前机脱离跑道的时间），所以复飞用例从 0.9 nm 起跑；
    # 1.5 nm 起的用例在下面，专门验"还没到门限就继续沿剖面下降"。
    lat, lon = ap.offset_position(thr[0], thr[1], (geom["hdg"] + 180.0) % 360.0, 0.9)
    add_air_flight(mgr, "GA00001", lat, lon, 2500.0, geom["hdg"], 160.0, state="approach")
    a0 = float(mgr._flights["GA00001"]["alt_ft"])
    for _ in range(30):
        clock[0] += DT
        mgr.tick_air()
    a1 = float(mgr._flights["GA00001"]["alt_ft"]) if "GA00001" in mgr._flights else None
    if a1 is None:
        problems.append("空中推进：复飞的进近机被误销毁")
    elif a1 <= a0:
        problems.append("空中推进：进近机到了跑道头没有拉起来（%.0f → %.0f ft）" % (a0, a1))
    else:
        lines.append("空中推进：到跑道头没被接走的那架按复飞拉起（%.0f → %.0f ft）" % (a0, a1))


def check_descent_gear():
    """进近机必须真的沿 3° 剖面下降，并且起落架在 3 000 ft 离地那一刻翻成放下。"""
    mgr, clock = make_manager(True)
    geom, _how = mgr._runway_geom("ZUUU")
    if not geom:
        problems.append("下降剖面：取不到 ZUUU 跑道几何")
        return
    field = float(geom.get("field_ft") or mgr._ref_elev_ft)
    d0 = 13.0
    lat, lon = ct.on_centerline(geom, d0)
    alt0 = ct.glide_alt_ft(field, d0)
    add_air_flight(mgr, "APR0001", lat, lon, alt0, float(geom["hdg"]), 250.0,
                   state="approach")
    mgr.xp.datas = []
    samples = []                      # [(agl, gear)]
    for _ in range(2400):             # 最多 240 秒
        clock[0] += DT
        mgr.tick_air()
        rec = mgr._flights.get("APR0001")
        if not rec or not mgr.xp.datas:
            break
        h, data = mgr.xp.datas[-1]
        samples.append((h - field, float(data[0]) if data else -1.0))
        if ct.dist_to_thr(geom, rec["pos"][0], rec["pos"][1]) < 3.0:
            break
    if len(samples) < 30:
        problems.append("下降剖面：进近机样本太少（%d 个），推进没跑起来" % len(samples))
        return
    ups = [b - a for a, b in zip([s[0] for s in samples], [s[0] for s in samples][1:]) if b - a > 1.0]
    if ups:
        problems.append("下降剖面：进近机高度反而上升了 %d 次（最大 %.0f ft）"
                        % (len(ups), max(ups)))
    drop = samples[0][0] - samples[-1][0]
    if drop < 500.0:
        problems.append("下降剖面：%d 秒只下降了 %.0f ft（高度冻在出生值）"
                        % (len(samples), drop))
    # 起落架：全程只允许 0→1 翻一次，而且翻转点必须落在 3 000 ft AGL 附近
    gears = [g for _a, g in samples]
    flips = [i for i in range(1, len(gears)) if gears[i] != gears[i - 1]]
    if not gears or gears[0] != 0.0:
        problems.append("起落架：13 NM 外（离地 %.0f ft）就已经放下起落架了" % samples[0][0])
    if len(flips) != 1:
        problems.append("起落架：全程翻转 %d 次（应只在 3 000 ft 离地翻一次）" % len(flips))
    else:
        at = samples[flips[0]][0]
        if not (2700.0 <= at <= 3000.0):
            problems.append("起落架：在离地 %.0f ft 才放下（门限 3 000 ft）" % at)
        else:
            lines.append("下降剖面：进近机从离地 %.0f ft 一路降到 %.0f ft，"
                         "起落架在离地 %.0f ft 放下" % (samples[0][0], samples[-1][0], at))


def check_go_around():
    """复飞要像复飞：连着往上爬，轮子按收轮门限（250 ft）收，襟翼收干净，不往回掉。"""
    mgr, clock = make_manager(True)
    geom, _how = mgr._runway_geom("ZUUU")
    if not geom:
        problems.append("复飞：取不到 ZUUU 跑道几何")
        return
    field = float(geom.get("field_ft") or mgr._ref_elev_ft)
    thr = geom["thr"]
    lat, lon = ap.offset_position(thr[0], thr[1], (geom["hdg"] + 180.0) % 360.0, 1.5)
    alt0 = ct.glide_alt_ft(field, 1.5)
    add_air_flight(mgr, "GA00002", lat, lon, alt0, float(geom["hdg"]), 160.0,
                   state="approach")
    mgr.xp.datas = []
    samples = []                 # [(agl, gear, flap, landing)]
    flags = []                   # 同步记"这一帧是否已进复飞"：进复飞之前沿剖面下降是正常的
    for _ in range(3000):
        clock[0] += DT
        mgr.tick_air()
        rec = mgr._flights.get("GA00002")
        if not rec or not mgr.xp.datas:
            break
        h, data = mgr.xp.datas[-1]
        samples.append((h - field, data[0], data[1], data[9]))
        flags.append(bool(rec.get("going_around")))
        if (h - field) >= 4950.0:
            break
    if len(samples) < 100:
        problems.append("复飞：样本太少（%d 个）" % len(samples))
        return
    rec = mgr._flights.get("GA00002") or {}
    if not rec.get("going_around"):
        problems.append("复飞：到跑道头没标记成复飞（会一路挂着轮子爬）")
    drops = [(samples[i - 1][0], samples[i][0]) for i in range(1, len(samples))
             if flags[i] and flags[i - 1] and samples[i][0] - samples[i - 1][0] < -1.0]
    if drops:
        problems.append("复飞：高度反而掉了 %d 次（最大 %.0f ft）"
                        % (len(drops), -min(b - a for a, b in drops)))
    climbed = samples[-1][0] - samples[0][0]
    if climbed < 1000.0:
        problems.append("复飞：只爬了 %.0f ft（应一路爬到 5 000 ft 离地）" % climbed)
    # 轮子：复飞前放着（起飞重量下 475 ft 离地），爬过 250 ft 后必须收起
    below = [s for s in samples if s[0] < 200.0]
    above = [s for s in samples if s[0] > 400.0]
    if below and below[0][1] != 1.0:
        problems.append("复飞：离地 %.0f ft 就收轮了（应在正爬升率后才收）" % below[0][0])
    if above and above[-1][1] != 0.0:
        problems.append("复飞：离地 %.0f ft 还挂着起落架" % above[-1][0])
    high = [s for s in samples if s[0] > 1200.0]
    if high and (high[-1][2] > 0.2 or high[-1][3] != 0.0):
        problems.append("复飞：离地 %.0f ft 还带着襟翼 %.2f / 着陆灯 %.0f"
                        % (high[-1][0], high[-1][2], high[-1][3]))
    if not problems:
        lines.append("复飞：从离地 %.0f ft 拉起、爬到 %.0f ft，离地 400 ft 以上轮子已收、"
                     "1 200 ft 以上襟翼与着陆灯已收"
                     % (samples[0][0], samples[-1][0]))


def check_in_trail():
    """同一五边上：后机不许追上前机、贴得太近不许再下降。

    用户抱怨的就是这个：三四架飞机在同一条五边、同一高度上排成一串。池子改成
    5 NM 一架之后还剩下"落地那架减速、后面背景机不减"的追尾可能，所以运行时要
    把后机速度压到前机速度，并在间距缩到 3 NM 以内时停止下降（平飞跟队）。
    """
    mgr, clock = make_manager(True)
    geom, _how = mgr._runway_geom("ZUUU")
    if not geom:
        problems.append("进近间隔：取不到 ZUUU 跑道几何")
        return
    field = float(geom.get("field_ft") or mgr._ref_elev_ft)
    d_front, d_rear = 7.0, 8.2          # 只差 1.2 NM，远小于 5 NM 的要求
    fl, fo = ct.on_centerline(geom, d_front)
    rl, ro = ct.on_centerline(geom, d_rear)
    add_air_flight(mgr, "FRT0001", fl, fo, ct.glide_alt_ft(field, d_front),
                   float(geom["hdg"]), 200.0, state="approach")
    add_air_flight(mgr, "RER0001", rl, ro, ct.glide_alt_ft(field, d_rear),
                   float(geom["hdg"]), 320.0, state="approach")   # 后机明显更快
    gap0 = d_rear - d_front
    alt0_rear = float(mgr._flights["RER0001"]["alt_ft"])
    for _ in range(300):                # 30 秒
        clock[0] += DT
        mgr.tick_air()
    rf = mgr._flights.get("FRT0001") or {}
    rr = mgr._flights.get("RER0001") or {}
    if not rf or not rr:
        problems.append("进近间隔：30 秒内有一架被误销毁")
        return
    df = ct.dist_to_thr(geom, rf["pos"][0], rf["pos"][1])
    dr = ct.dist_to_thr(geom, rr["pos"][0], rr["pos"][1])
    gap1 = dr - df
    if gap0 - gap1 > 0.15:
        problems.append("进近间隔：30 秒里后机把间距从 %.2f 压到 %.2f nm（追尾了）"
                        % (gap0, gap1))
    if gap1 < 0.9:
        problems.append("进近间隔：后机贴到只剩 %.2f nm（应 ≥1 nm，且不许继续缩）" % gap1)
    alt1_rear = float(rr["alt_ft"])
    alt_front = float(rf["alt_ft"])
    if alt0_rear - alt1_rear > 30.0:
        problems.append("进近间隔：间距 %.1f nm 以内后机还在下降（掉了 %.0f ft，会叠到同一高度）"
                        % (gap1, alt0_rear - alt1_rear))
    if alt1_rear - alt_front < 150.0:
        problems.append("进近间隔：前后两架高度只差 %.0f ft（要求 ≥150 ft 的垂直间隔）"
                        % (alt1_rear - alt_front))
    if not rr.get("sep_warn"):
        problems.append("进近间隔：后机追到 5 nm 以内却没被标记（压速跟飞没生效）")
    if not problems:
        lines.append("进近间隔：后机 320 kt 追 200 kt 前机，30 秒后间距仍 %.2f nm"
                     "（起 1.20），后机停在 %.0f ft、前机降到 %.0f ft，高度差 %.0f ft"
                     % (gap1, alt1_rear, alt_front, alt1_rear - alt_front))

    # 第二组：间距 4 NM（> 停止下降的 3 NM 门限，< 5 NM 的压速门限）。
    # 这时只该"压速追飞"、**不该**冻结高度——5 NM 改成门限之后，下面这个数最容易
    # 被顺手抄错成"4 NM 也不许下降"，那样五边上会多出一排平飞不下来的飞机。
    mgr2, clock2 = make_manager(True)
    f2l, f2o = ct.on_centerline(geom, 7.0)
    r2l, r2o = ct.on_centerline(geom, 11.0)
    add_air_flight(mgr2, "FRT0002", f2l, f2o, ct.glide_alt_ft(field, 7.0),
                   float(geom["hdg"]), 200.0, state="approach")
    add_air_flight(mgr2, "RER0002", r2l, r2o, ct.glide_alt_ft(field, 11.0),
                   float(geom["hdg"]), 320.0, state="approach")
    alt2_rear0 = float(mgr2._flights["RER0002"]["alt_ft"])
    for _ in range(300):
        clock2[0] += DT
        mgr2.tick_air()
    rr2 = mgr2._flights.get("RER0002") or {}
    gap2 = (ct.dist_to_thr(geom, rr2["pos"][0], rr2["pos"][1])
            - ct.dist_to_thr(geom, mgr2._flights["FRT0002"]["pos"][0],
                             mgr2._flights["FRT0002"]["pos"][1]))
    if gap2 < 3.6:
        problems.append("进近间隔：间距 4 NM 那一组 30 秒后只剩 %.2f nm（压速没生效）" % gap2)
    if not rr2.get("sep_warn"):
        problems.append("进近间隔：间距 4 NM（<5）却没被标记成压速跟飞")
    if alt2_rear0 - float(rr2["alt_ft"]) < 50.0:
        problems.append("进近间隔：间距 4 NM 时后机就不下降了（3 NM 以内才该停降）")
    if not problems:
        lines.append("进近间隔：间距 4 NM 那一组照样下降（掉了 %.0f ft），只把速度压到前机的 200 kt"
                     % (alt2_rear0 - float(rr2["alt_ft"])))


def main():
    check_pool_geometry()
    check_motion()
    check_descent_gear()
    check_go_around()
    check_in_trail()
    print("=== 天上的飞机与进近几何 ===")
    for ln in lines:
        print("  " + ln)
    print()
    if problems:
        print("发现问题 %d 个：" % len(problems))
        for p in problems:
            print("  - " + p)
        return 1
    print("OK：进近压在五边延长线上、3° 高度自洽且真的在下降；起落架在 3 000 ft 离地放下；"
          "背景航班每帧在飞、飞远回收、复飞拉起")
    return 0


if __name__ == "__main__":
    sys.exit(main())
