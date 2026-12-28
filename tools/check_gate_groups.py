# -*- coding: utf-8 -*-
"""验证 313L / 313R 这类同一物理机位只被分配给一架飞机。

apt.dat 里大量成对机位（313L、313R）其实是同一个停机位的两侧，
当成两个位子用会停两架、直接穿模。这里在多机场多站位上检查：
同一批地面飞机拿到的机位组键必须互不相同。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "plugin"))

from mytraffic import airports as ap          # noqa: E402
from mytraffic import config as cfgmod        # noqa: E402
from mytraffic import pool as poolmod         # noqa: E402
from mytraffic import traffic as trafficmod   # noqa: E402

PLUGIN = os.path.join(ROOT, "plugin")
cfg = cfgmod.load_config(PLUGIN)[0]
table = ap.load_airports(os.path.join(PLUGIN, "data", "airports.json"))


class FakeXp(object):
    api = None
    simulate = True


mgr = trafficmod.TrafficManager(PLUGIN, cfg, FakeXp(), log=lambda s: None)

SITES = [
    ("ZUUU", 30.56604, 103.94661, "滑行道旁"),
    ("ZUUU", 30.5782, 103.9435, "T2 北侧"),
    ("ZUUU", 30.5726, 103.9530, "南侧货机坪"),
    ("ZBAA", 40.0800, 116.5850, "首都机场"),
    ("ZSPD", 31.1430, 121.8050, "浦东机场"),
    ("ZGGG", 23.3920, 113.2990, "白云机场"),
]

fails = 0
for icao, lat, lon, label in SITES:
    pool_flights = poolmod.load_pool(os.path.join(PLUGIN, "flight_pools", "%s.json" % icao))[0]["flights"]
    fallback = poolmod.load_pool(os.path.join(PLUGIN, "flight_pools", "fallback_pool.json"))[0]["flights"]
    mgr._ref_elev_ft = float(table[icao][4])
    mgr._ground_cache.clear()
    mgr._gate_icao = None
    mgr._gate_bind_index.clear()
    mgr._gate_bind_name.clear()

    ctx = {
        "hour": 14.0, "lat": lat, "lon": lon, "limit": 15, "min_keep": 5,
        "range_enable": True, "range_strict": False, "range_nm": 12.0, "hard_cut_nm": 20.0,
        "gate_quota": 6, "gate_cap": 9, "scoring": cfg["scoring"], "csl_match_fn": None,
        "airport_icao": icao, "airport_table": table,
    }
    sel, _ = poolmod.select_flights(pool_flights, fallback, ctx)
    mgr._bind_nearby_gates(sel, icao, lat, lon)

    gates = [f for f in sel if (f.get("state") or "") == "gate"]
    names = [f.get("gate_name") or "" for f in gates]
    groups = [trafficmod.TrafficManager._gate_group(n) for n in names]
    dup = len(groups) != len(set(groups))
    status = "冲突 !!" if dup else "OK"
    if dup:
        fails += 1
    print("%-6s %-12s 地面 %d 架  机位 %-34s %s"
          % (icao, label, len(gates), ",".join(names), status))

print()
print("--- 反向验证：关掉去重后，成对机位是否真会被同时占用 ---")
mgr2 = trafficmod.TrafficManager(PLUGIN, cfg, FakeXp(), log=lambda s: None)
mgr2.cfg = cfgmod.load_config(PLUGIN)[0]
mgr2.cfg["traffic"]["gate_group_exclusive"] = False
icao, lat, lon = "ZUUU", 30.5782, 103.9435
pool_flights = poolmod.load_pool(os.path.join(PLUGIN, "flight_pools", "%s.json" % icao))[0]["flights"]
fallback = poolmod.load_pool(os.path.join(PLUGIN, "flight_pools", "fallback_pool.json"))[0]["flights"]
mgr2._ref_elev_ft = float(table[icao][4])
ctx = {
    "hour": 14.0, "lat": lat, "lon": lon, "limit": 25, "min_keep": 5,
    "range_enable": True, "range_strict": False, "range_nm": 16.0, "hard_cut_nm": 20.0,
    "gate_quota": 12, "gate_cap": 15, "scoring": cfg["scoring"], "csl_match_fn": None,
    "airport_icao": icao, "airport_table": table,
}
sel2, _ = poolmod.select_flights(pool_flights, fallback, ctx)
mgr2._bind_nearby_gates(sel2, icao, lat, lon)
gates2 = [f for f in sel2 if (f.get("state") or "") == "gate"]
names2 = [f.get("gate_name") or "" for f in gates2]
groups2 = [trafficmod.TrafficManager._gate_group(n) for n in names2]
from collections import Counter
dup2 = {g: c for g, c in Counter(groups2).items() if c > 1}
print("  关掉去重后机位: %s" % ",".join(names2))
print("  重复组: %s" % (dup2 if dup2 else "无（这片机位本来就没有成对名）"))

print()
if fails:
    print("失败：有 %d 个站位出现成对机位冲突" % fails)
    raise SystemExit(1)
print("OK：开启去重后，所有站位的地面飞机都占用互不相同的机位组")
