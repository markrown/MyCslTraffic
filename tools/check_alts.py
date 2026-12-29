# -*- coding: utf-8 -*-
"""复现用户在 ZUUU 滑行道旁的站位，把选出来的每一架飞机的最终坐标/高度打出来。

用于回答："地图上明明在旁边，3D 里为什么看不见？"
要检查三件事：距离、海拔高度、以及是否埋在地下（alt_ft 比机场标高低很多）。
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

LAT, LON = 30.56604, 103.94661        # 用户截图里的位置
ICAO = "ZUUU"
ELEV_FT = table[ICAO][4]

pool_flights = poolmod.load_pool(os.path.join(PLUGIN, "flight_pools", "ZUUU.json"))[0]["flights"]
fallback = poolmod.load_pool(os.path.join(PLUGIN, "flight_pools", "fallback_pool.json"))[0]["flights"]


class FakeXp(object):
    api = None
    simulate = True


mgr = trafficmod.TrafficManager(PLUGIN, cfg, FakeXp(), log=lambda s: None)

ctx = {
    "hour": 18.0, "lat": LAT, "lon": LON, "limit": 15, "min_keep": 5,
    "range_enable": True, "range_strict": False, "range_nm": 12.0, "hard_cut_nm": 20.0,
    "gate_quota": 6, "gate_cap": 9, "approach_quota": 4,
    "scoring": cfg["scoring"], "csl_match_fn": None,
    "airport_icao": ICAO, "airport_table": table,
}
sel, rep = poolmod.select_flights(pool_flights, fallback, ctx)
mgr._bind_nearby_gates(sel, ICAO, LAT, LON)

print("机场 %s 标高 %d ft | 玩家 %.5f/%.5f | 选出 %d 架"
      % (ICAO, ELEV_FT, LAT, LON, len(sel)))
print()
print("%-9s %-10s %7s %9s %9s  %s" % ("callsign", "状态", "距离nm", "海拔ft", "离地ft", "备注"))
print("-" * 78)

rows = []
for f in sel:
    d = ap.haversine_nm(LAT, LON, f["lat"], f["lon"])
    alt = float(f.get("alt_ft") or 0.0)
    agl = alt - ELEV_FT
    note = ""
    if alt < 100.0:
        note = "!! 高度接近 0，会埋到地下"
    elif agl < -20.0:
        note = "!! 比机场标高低 %d ft，埋在地下" % int(-agl)
    elif d < 0.05:
        note = "贴脸（%.0f m）" % (d * 1852)
    rows.append((d, f, alt, agl, note))
    print("%-9s %-10s %7.3f %9.0f %9.0f  %s"
          % (f["callsign"], f.get("state"), d, alt, agl, note))

rows.sort()
print()
print("最近的 3 架：")
for d, f, alt, agl, note in rows[:3]:
    print("  %-9s %-10s %6.0f m 外，海拔 %.0f ft（离地 %.0f ft）%s"
          % (f["callsign"], f.get("state"), d * 1852, alt, agl, note))

bad = [r for r in rows if r[4].startswith("!!")]
print()
if bad:
    print("发现 %d 架高度异常（这就是看不见的直接原因）:" % len(bad))
    for d, f, alt, agl, note in bad:
        print("  - %s %s 海拔 %.0f ft 离地 %.0f ft" % (f["callsign"], f.get("state"), alt, agl))
    raise SystemExit(1)
print("高度全部正常（都在机场标高 ±20 ft 以内或空中的正常高度）。")
print("如果真机上仍然看不见，问题就在实例渲染，不在坐标。")
