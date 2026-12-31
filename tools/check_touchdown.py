# -*- coding: utf-8 -*-
"""验证"接地那一帧不会陷进跑道"。

真机现象：飞机落地的一瞬间先往地里沉一下，随即被弹回来。

原因不是动作，是**两套高度基准在接地那一帧换手**：
* 空中（final_in / final_cr）：给经纬度 + 海拔（MSL），由 X-Plane 的 worldToLocal 换算；
* 地面（rollout / vacate / taxi）：给地形探针返回的**局部坐标 y**，不做海拔换算。

只要这两个数在接地点对不上，模型就会在换手那一帧跳一下。对不上的来源有：
1. `airports.py` 里的机场标高是真实世界的值，而 X-Plane 地景画出来的道面可能高几十英尺
   （双流实测：机场表 1625 ft，探针 1670 ft 上下，差 45 ft）；
2. 接地点/道面探针必须落在**入口内**的跑道上；`on_centerline` 的正距离是入口外，
   负距离才是入口内，传错符号会把接地点和探针都摆到入口外草地上；
3. 3° 剖面必须以入口内接地点为基准，不能把入口上空的约 38 ft 整体减掉。

所以本用例模拟"地景比机场表高 45 ft"这种真实情况，钉住三件事：
1. 道面实测标高被采用（geom["field_ft"] = 实测值，不是机场表的值）；
2. 道面探针打在入口内的接地点上；
3. 接地那一帧：状态高度（海拔）和道面（探针 y）落在同一条线上，差 < 0.6 m
   （换手前那一帧还没接地，正常就差一英尺以内的下降量；出问题时的量级是 2 m 以上）；
4. 接地高度不低于道面——低于道面就是"陷进跑道"。

另外钉住：探针拿不到（没这接口 / 打空 / 给出离谱值）时，退回机场表标高，逻辑照常跑通。

用法：python tools\\check_touchdown.py
"""
import json
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "plugin"))

from mytraffic import airports as ap          # noqa: E402
from mytraffic import circuit as ct          # noqa: E402
from mytraffic import config as cfgmod       # noqa: E402
from mytraffic import traffic as trafficmod   # noqa: E402

PLUGIN = os.path.join(ROOT, "plugin")
ICAO = "ZUUU"
PLAYER = (30.5850, 103.9510)
DT = 0.1
MAX_STEPS = 40000
# 地景画出来的道面比机场表高出的量（双流实测 45 ft 上下）
SURF_OFFSET_FT = 45.0

problems = []
lines = []


class FakeXp(object):
    """离线 xp 层：投影和真实 XPLMWorldToLocal 同轴（y = 高度，米），探针返回固定道面。"""

    api = None
    simulate = True

    def __init__(self, surface_ft):
        # surface_ft = None 表示"探针打空"（地景没加载 / 没命中）
        self.surface_ft = surface_ft
        self.probes = []

    def read_wind(self):
        return 0.0, 0.0

    def world_to_local(self, lat, lon, alt_m):
        return (lon * 1000.0, float(alt_m), -lat * 1000.0)

    def set_instance_position(self, *a, **kw):
        return True

    def set_instance_local(self, *a, **kw):
        return True

    def probe_ground_local(self, lat, lon):
        if self.surface_ft is None:
            return None
        return (lon * 1000.0, float(self.surface_ft) * 0.3048, -lat * 1000.0)

    def probe_ground_msl_ft(self, lat, lon):
        # 离线投影里 worldToLocal(…, 0) 的 y 是 0，所以"局部 y / 0.3048"就是海拔
        self.probes.append((lat, lon))
        if self.surface_ft is None:
            return None
        return float(self.surface_ft)


class FakeXpNoProbe(FakeXp):
    """没有探针接口的老 xp 层：必须原样退回机场表。"""

    def __init__(self):
        FakeXp.__init__(self, None)

    def probe_ground_local(self, lat, lon):
        return None

    probe_ground_msl_ft = None


def make_manager(xp):
    cfg = cfgmod.load_config(PLUGIN)[0]
    cfg.setdefault("circuit", {})
    cfg["circuit"]["enable"] = True
    logs = []
    mgr = trafficmod.TrafficManager(PLUGIN, cfg, xp, log=lambda s: logs.append(s))
    table = ap.load_airports(os.path.join(PLUGIN, "data", "airports.json"))
    mgr._ref_elev_ft = float(table[ICAO][4])
    mgr._ref_icao = ICAO
    with open(os.path.join(PLUGIN, "data", "gates.json"), "r", encoding="utf-8") as fh:
        gates = json.load(fh)[ICAO]["gates"]
    mgr._gate_sorted = sorted(gates, key=lambda g: ap.haversine_nm(
        PLAYER[0], PLAYER[1], g["lat"], g["lon"]))
    return mgr, table, logs


def step(mgr, cs, flight, clock, steps):
    traj = []
    for _ in range(steps):
        clock[0] += DT
        lat, lon = mgr._advance_taxi(cs, flight)
        st = mgr._taxi.get(cs)
        if st is None:
            break
        traj.append((lat, lon, st.get("mode") or "", float(st.get("alt_ft") or 0.0),
                     st.get("on_ground")))
    return traj


def run_worst_case():
    """地景比机场表高 45 ft（双流真机就是这个量级）：接地帧必须落在道面上。"""
    xp = FakeXp(1625.0 + SURF_OFFSET_FT)
    mgr, table, logs = make_manager(xp)
    geom, how = mgr._runway_geom(ICAO)
    if not geom:
        problems.append("拿不到跑道几何（%s）" % how)
        return
    table_ft = float(table[ICAO][4])
    surf_ft = table_ft + SURF_OFFSET_FT
    if abs(float(geom["field_ft"]) - surf_ft) > 0.5:
        problems.append("道面实测标高没被采用：geom.field_ft=%.0f，实测 %.0f、机场表 %.0f"
                        % (geom["field_ft"], surf_ft, table_ft))
    if not any("[FIELD]" in s for s in logs):
        problems.append("换了标高却没留一行 [FIELD] 日志，真机上没法核对")
    if not xp.probes:
        problems.append("道面探针没有打到任何点")
    else:
        probe_m = ct.along_runway_nm(geom, xp.probes[0][0], xp.probes[0][1]) * ct.NM_TO_M
        if probe_m <= 0.0 or abs(probe_m - ct.TOUCHDOWN_NM * ct.NM_TO_M) > 5.0:
            problems.append("道面探针打在入口%s %.0f m（应在入口内约 %.0f m 的接地点）"
                            % ("外" if probe_m < 0.0 else "内", abs(probe_m),
                               ct.TOUCHDOWN_NM * ct.NM_TO_M))
        else:
            lines.append("道面探针：打在入口内 %.0f m 的接地点上" % probe_m)

    thr = geom["thr"]
    spawn = ap.offset_position(thr[0], thr[1], (geom["hdg"] + 180.0 - 35.0) % 360.0, 18.0)
    flight = {
        "callsign": "TD0001", "state": "approach", "ac_type": "A320",
        "airline_icao": "CCA", "lat": spawn[0], "lon": spawn[1],
        "alt_ft": 12000.0, "alt_agl_ft": 12000.0 - geom["field_ft"],
        "heading": 120.0, "dep_icao": "ZBAA", "arr_icao": ICAO,
    }
    clock = [1000.0]
    trafficmod.time = types.SimpleNamespace(time=lambda: clock[0])
    if not mgr._maybe_runway_cycle([flight], ICAO, PLAYER[0], PLAYER[1]):
        problems.append("没放出落地飞机（跑道 %s）" % geom["name"])
        return
    cs = "TD0001"
    traj = step(mgr, cs, flight, clock, MAX_STEPS)
    modes = [t[2] for t in traj]
    if "rollout" not in modes:
        problems.append("没落地（走到的阶段 %s）" % "/".join(sorted(set(modes))))
        return

    idx = modes.index("rollout")
    if idx == 0:
        problems.append("第一帧就是 rollout，抓不到换手前那一帧")
        return
    air_alt = traj[idx - 1][3]      # 换手前最后一次"空中"状态高度（海拔 ft）
    td_alt = traj[idx][3]           # 换手后第一帧（地面）状态高度
    surf_m = surf_ft * 0.3048       # 探针给的道面局部 y（米）

    gap_m = air_alt * 0.3048 - surf_m
    lines.append("换手前后：空中 %.0f ft → 地面帧 %.0f ft，道面 %.0f ft；模型落位差 %+.2f m"
                 % (air_alt, td_alt, surf_ft, gap_m))
    # 换手前那一帧本来还没接地：145 kt 走 0.1 秒、3° 下滑约 0.85 ft，所以差个一英尺
    # 是正常的"最后一帧还在下降"。放宽到 0.6 m（约两帧），真出问题时的量级是 2 m 以上。
    if abs(gap_m) > 0.6:
        problems.append("接地那一帧模型高度和道面差 %+.2f m（限 0.6 m）——"
                        "画面上就是'陷进跑道再弹回来'" % gap_m)
    if td_alt < surf_ft - 1.0:
        problems.append("接地帧高度 %.0f ft 低于道面 %.0f ft（这就是陷进地里）"
                        % (td_alt, surf_ft))

    # 对照：按老算法（机场表标高 + 剖面不下移）这一帧会差多少
    old_alt = ct.glide_alt_ft(table_ft, ct.TOUCHDOWN_NM)
    old_gap = old_alt * 0.3048 - surf_m
    lines.append("对照（机场表标高 %.0f ft、剖面不下移）：接地帧会差 %+.2f m"
                 % (table_ft, old_gap))
    if abs(old_gap) < 1.0:
        problems.append("对照组只差 %.2f m，说明这个用例没造出真机那种落差，测不出问题"
                        % abs(old_gap))


def run_fallback():
    """探针拿不到时退回机场表标高，不能崩、不能把飞机摆到别处。"""
    for name, xp in (("没有探针接口", FakeXpNoProbe()), ("探针打空", FakeXp(None))):
        mgr, table, _logs = make_manager(xp)
        geom, how = mgr._runway_geom(ICAO)
        if not geom:
            problems.append("回退用例（%s）：拿不到跑道几何（%s）" % (name, how))
            continue
        table_ft = float(table[ICAO][4])
        if abs(float(geom["field_ft"]) - table_ft) > 0.5:
            problems.append("回退用例（%s）：geom.field_ft=%.0f，应退回机场表 %.0f"
                            % (name, geom["field_ft"], table_ft))
        lines.append("回退用例（%s）：按机场表 %.0f ft 走，未报错" % (name, table_ft))


def run_garbage():
    """探针给出离谱值（打到海面 / 别处地形）时必须拒绝，按机场表走。"""
    mgr, table, logs = make_manager(FakeXp(0.0))
    geom, how = mgr._runway_geom(ICAO)
    if not geom:
        problems.append("离谱值用例：拿不到跑道几何（%s）" % how)
        return
    table_ft = float(table[ICAO][4])
    if abs(float(geom["field_ft"]) - table_ft) > 0.5:
        problems.append("离谱值用例：探针给了 0 ft，geom.field_ft 变成 %.0f（应保留 %.0f）"
                        % (geom["field_ft"], table_ft))
    if not any("差太多" in s for s in logs):
        problems.append("离谱值用例：拒绝了却没留日志")
    lines.append("离谱值用例：探针 0 ft 被拒，按机场表 %.0f ft 走" % table_ft)


def main():
    print("=== 地景道面比机场表高 45 ft：接地帧不许陷进跑道 ===")
    run_worst_case()
    for ln in lines:
        print("  " + ln)
    lines.clear()
    print()
    print("=== 探针拿不到 / 给出离谱值：退回机场表 ===")
    run_fallback()
    run_garbage()
    for ln in lines:
        print("  " + ln)
    print()
    if problems:
        print("FAIL：")
        for p in problems:
            print("  - " + p)
        raise SystemExit(1)
    print("OK：道面实测标高生效，接地帧模型高度与道面一致，探针缺失时安全退回机场表")


if __name__ == "__main__":
    main()
