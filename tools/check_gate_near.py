# -*- coding: utf-8 -*-
"""验证"地面飞机就在你眼前"。

背景：用户进游戏站在成都双流滑行道旁（30.566/103.9466），地图上标着飞机"在旁边"，
但 3D 窗口望出去一架也看不见 —— 因为池里的 gate 航班是按"机场参考点 + 方位距离"
撒的，最近的一架也在 0.79 nm（约 1.5 km）外的航站楼另一头。

修法：运行时按玩家实际位置，把地面飞机绑到最近的空机位上（traffic._bind_nearby_gates）。
本脚本用真实 gates.json + 真实池，在几个典型站位上断言"最近的地面飞机 < 400 m"。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "plugin"))

from mytraffic import airports as ap        # noqa: E402
from mytraffic import config as cfgmod      # noqa: E402
from mytraffic import pool as poolmod       # noqa: E402
from mytraffic import traffic as trafficmod  # noqa: E402

PLUGIN = os.path.join(ROOT, "plugin")
cfg = cfgmod.load_config(PLUGIN)[0]
table = ap.load_airports(os.path.join(PLUGIN, "data", "airports.json"))

# 玩家可能的几个站位：机场参考点、滑行道旁、航站楼北侧、南侧货机坪
STANDS = {
    "ZUUU": [
        ("滑行道旁（用户截图位置）", 30.56604, 103.94661),
        ("机场参考点", 30.578, 103.947),
        ("T2 北侧", 30.585, 103.951),
        ("南侧货机坪", 30.549, 103.955),
    ],
    "ZBAA": [("18L 旁", 40.080, 116.585), ("T3 北区", 40.087, 116.610)],
    "ZSPD": [("T1 旁", 31.143, 121.805)],
}


class FakeXp(object):
    """绑定只算经纬度，用不到 loadObject / instance，给个最小壳子就行。"""
    api = None
    simulate = True


def make_mgr():
    m = trafficmod.TrafficManager(PLUGIN, cfg, FakeXp(), log=lambda s: None)
    return m


problems = []
lines = []

for icao, stands in STANDS.items():
    pool_path = os.path.join(PLUGIN, "flight_pools", "%s.json" % icao)
    flights = poolmod.load_pool(pool_path)[0].get("flights", [])
    fallback = poolmod.load_pool(os.path.join(PLUGIN, "flight_pools", "fallback_pool.json"))[0]
    for name, lat, lon in stands:
        mgr = make_mgr()          # 每个站位一个新实例，模拟"刚进游戏"
        level = "medium"
        ctx = {
            "hour": 13.0, "lat": lat, "lon": lon,
            "limit": cfgmod.level_limit(cfg, level),
            "min_keep": int(cfg["traffic"].get("min_keep", 5)),
            "range_enable": True, "range_strict": False,
            "range_nm": cfgmod.range_nm(cfg, level),
            "hard_cut_nm": float(cfg["range"].get("hard_cut_nm", 20.0)),
            "gate_quota": int((cfg["traffic"].get("gate_quota") or {}).get(level, 0)),
            "gate_cap": int((cfg["traffic"].get("gate_cap") or {}).get(level, 0)),
            "scoring": cfg["scoring"], "csl_match_fn": None,
            "airport_icao": icao, "airport_table": table,
        }
        sel, rep = poolmod.select_flights(flights, fallback.get("flights", []), ctx)
        mgr._bind_nearby_gates(sel, icao, lat, lon)

        gates = [f for f in sel if (f.get("state") or "") == "gate"]
        if not gates:
            problems.append("%s %s: 一架地面飞机都没有" % (icao, name))
            continue
        dists = sorted(ap.haversine_nm(lat, lon, f["lat"], f["lon"]) for f in gates)
        nearest_m = dists[0] * 1852.0
        span_m = dists[-1] * 1852.0
        sample = gates[0]
        lines.append("%-6s %-22s 地面 %2d 架 | 最近 %5.0f m | 最远 %5.0f m | 例如 %s@%s"
                     % (icao, name, len(gates), nearest_m, span_m,
                        sample["callsign"], sample.get("gate_name") or "-"))
        if nearest_m > 400:
            problems.append("%s %s: 最近的地面飞机在 %.0f m 外（应 < 400 m）"
                            % (icao, name, nearest_m))

        # 不能压在玩家身上：机位中心到玩家必须留够 55 m（A320 翼展 36 m，
        # 旧的 22 m 阈值会让机翼直接压在座舱上——用户实测"骑我身上"）
        min_player_m = float(cfg["traffic"].get("gate_min_player_m", 55.0))
        if nearest_m < min_player_m:
            problems.append("%s %s: 有地面飞机只有 %.0f m，会压在玩家身上（要求 >= %.0f m）"
                            % (icao, name, nearest_m, min_player_m))

        # AI 两两之间也不能穿模：允许降到 55% 的降级阈值（50 * 0.55 = 27.5 m）
        sep_floor = float(cfg["traffic"].get("gate_min_sep_m", 50.0)) * 0.55
        worst = (1e9, "", "")
        for i in range(len(gates)):
            for j in range(i + 1, len(gates)):
                d = ap.haversine_nm(gates[i]["lat"], gates[i]["lon"],
                                    gates[j]["lat"], gates[j]["lon"]) * 1852.0
                if d < worst[0]:
                    worst = (d, gates[i]["callsign"], gates[j]["callsign"])
        if worst[0] < sep_floor - 0.5:
            problems.append("%s %s: %s 与 %s 只差 %.0f m，会穿模（下限 %.0f m）"
                            % (icao, name, worst[1], worst[2], worst[0], sep_floor))
        else:
            lines[-1] += " | 最近两架 %3.0f m" % worst[0]

print("=== 每个站位上，地面飞机离你多远 ===")
for ln in lines:
    print("  " + ln)

print("\n=== 稳定性：同一站位连续刷新，飞机不应乱跳 ===")
mgr = make_mgr()
pool_path = os.path.join(PLUGIN, "flight_pools", "ZUUU.json")
flights = poolmod.load_pool(pool_path)[0].get("flights", [])
lat0, lon0 = 30.56604, 103.94661
snapshots = []
for _ in range(3):
    ctx = {
        "hour": 13.0, "lat": lat0, "lon": lon0, "limit": 15, "min_keep": 5,
        "range_enable": True, "range_strict": False, "range_nm": 12.0,
        "hard_cut_nm": 20.0, "gate_quota": 6, "gate_cap": 9,
        "scoring": cfg["scoring"], "csl_match_fn": None,
        "airport_icao": "ZUUU", "airport_table": table,
    }
    sel, _ = poolmod.select_flights(flights, [], ctx)
    mgr._bind_nearby_gates(sel, "ZUUU", lat0, lon0)
    snapshots.append({f["callsign"]: (round(f["lat"], 6), round(f["lon"], 6))
                      for f in sel if (f.get("state") or "") == "gate"})
moved = 0
for cs in snapshots[0]:
    for a, b in ((snapshots[0], snapshots[1]), (snapshots[1], snapshots[2])):
        if cs in a and cs in b and a[cs] != b[cs]:
            moved += 1
print("  连续 3 轮刷新，绑定位置发生变化的次数：%d（应为 0）" % moved)
if moved:
    problems.append("同一站位连续刷新时地面飞机跳机位 %d 次" % moved)

print()
if problems:
    print("FAIL：")
    for p in problems:
        print("  - " + p)
    raise SystemExit(1)
print("OK：所有站位最近的地面飞机都在 400 m 以内，且刷新不跳")
