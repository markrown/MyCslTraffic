# -*- coding: utf-8 -*-
"""验证"落地时的进近间隔"：5 NM 一架到底管不管用。

不打开 X-Plane，按主循环的节奏（0.5 秒刷新一次选中池、每 0.1 秒推进状态机与空中航班）
在 ZUUU 极高档跑 20 分钟，量四件事：

1. 同时都在五边上的两架（都还没接地），前后最小间隔是多少 NM；
2. 相邻两架**接地**的时间差（跑道多久放一架）；
3. 20 分钟里到底落了几架；
4. 有没有"到跑道头还没被接走"的复飞。

为什么需要：间隔从 3 NM 改成 5 NM 之后，"池子铺开"只是静态的一半，另一半是运行期
后机不许追上前机。以前 `_trail_snapshot` 里填的是**池里的出生速度**（180 对 180），
压速等于没压，二十分钟能让后机追到 0.4 NM；这一条必须每帧真按"此刻在飞的速度"比。

只驱动进近这一侧（不叫 `_assign_taxi`），所以跑道是"只落不起"的：量的是落地间隔本身，
起飞占用跑道带来的额外间隔不在这个数里。

用法：python tools\\check_landing_gap.py
"""
import json
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("AT_ROOT") or os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, "plugin")
sys.path.insert(0, PLUGIN)

from mytraffic import airports as ap          # noqa: E402
from mytraffic import circuit as ct           # noqa: E402
from mytraffic import config as cfgmod        # noqa: E402
from mytraffic import pool as poolmod         # noqa: E402
from mytraffic import traffic as trafficmod   # noqa: E402

ICAO = "ZUUU"
PLAYER = (30.5850, 103.9510)      # 双流 T2 廊桥边上
DT = 0.1
DUR_S = 1200.0
LEVEL = "ultra"

problems = []
lines = []


class FakeXp(object):
    api = None
    simulate = False

    def __init__(self):
        self.n = 0
        self.insts = {}

    def read_wind(self):
        return 0.0, 0.0

    def obj_handle(self, obj):
        return self.insts.setdefault("obj_" + obj, 1000 + len(self.insts))

    def load_object_async(self, obj):
        return None

    def obj_wait_sec(self, obj):
        return 0.0

    def load_object(self, obj):
        return self.obj_handle(obj)

    def register_object(self, obj, h):
        return None

    def ensure_csl_datarefs(self):
        return {"gear": None}

    def create_instance(self, handle, anim):
        self.n += 1
        iid = "inst%d" % self.n
        self.insts[iid] = {}
        return iid

    def destroy_instance(self, inst):
        self.insts.pop(inst, None)

    def world_to_local(self, lat, lon, alt_ft):
        return (lon * 1000.0, alt_ft * 0.3048, lat * 1000.0)

    def probe_ground_local(self, lat, lon):
        return (lon * 1000.0, 510.0, lat * 1000.0)

    def probe_ground_alt_ft(self, lat, lon):
        return 1673.0

    def read_ground_elev_ft(self):
        return None

    def read_player_ground_ft(self):
        return 1695.0

    def set_instance_local(self, inst, x, y, z, *a, **k):
        return 1

    def set_instance_position(self, inst, lat, lon, alt_ft, *a, **k):
        return 1


class Matcher(object):
    """只回答"有没有模型"，不真的建 CSL。"""

    def __init__(self):
        self.cache = {}

    def match_entry(self, ac, airline):
        key = "%s_%s" % (ac, airline)
        if key not in self.cache:
            class E(object):
                pass
            E.obj = "cs_" + key
            E.objs = [E.obj]
            self.cache[key] = E
        return self.cache[key]

    def match(self, ac, airline):
        return self.match_entry(ac, airline).obj


def run():
    cfg = cfgmod.load_config(PLUGIN)[0]
    logs = []
    mgr = trafficmod.TrafficManager(PLUGIN, cfg, FakeXp(), log=logs.append)
    mgr.csl_index = Matcher()
    table = ap.load_airports(os.path.join(PLUGIN, "data", "airports.json"))
    mgr._ref_elev_ft = float(table[ICAO][4])
    mgr._ref_icao = ICAO
    mgr._field_lat, mgr._field_lon = PLAYER
    with open(os.path.join(PLUGIN, "data", "gates.json"), "r", encoding="utf-8") as fh:
        gates = json.load(fh)[ICAO]["gates"]
    mgr._gate_sorted = sorted(gates, key=lambda g: ap.haversine_nm(
        PLAYER[0], PLAYER[1], g["lat"], g["lon"]))
    mgr._blocked = {}

    clock = [10000.0]
    trafficmod.time = types.SimpleNamespace(time=lambda: clock[0])

    data, _e = poolmod.load_pool(os.path.join(PLUGIN, "flight_pools", "%s.json" % ICAO))
    fb, _e = poolmod.load_pool(os.path.join(PLUGIN, "flight_pools", "fallback_pool.json"))
    rng = cfg["range"] or {}
    ctx = {
        "hour": 12.0, "lat": PLAYER[0], "lon": PLAYER[1],
        "limit": cfgmod.level_limit(cfg, LEVEL),
        "min_keep": int(cfg["traffic"].get("min_keep", 5)),
        "range_enable": bool(rng.get("enable", True)),
        "range_strict": bool(rng.get("strict", False)),
        "range_nm": cfgmod.range_nm(cfg, LEVEL),
        "hard_cut_nm": float(rng.get("hard_cut_nm", 30.0)),
        "gate_quota": int((cfg["traffic"].get("gate_quota") or {}).get(LEVEL, 0)),
        "gate_cap": int((cfg["traffic"].get("gate_cap") or {}).get(LEVEL, 0)),
        "approach_quota": int((cfg["traffic"].get("approach_quota") or {}).get(LEVEL, 0)),
        "scoring": cfg["scoring"], "csl_match_fn": mgr.csl_index.match,
        "airport_icao": ICAO, "airport_table": table,
    }
    geom, how = mgr._runway_geom(ICAO)
    if not geom:
        problems.append("取不到 %s 的跑道几何（%s）" % (ICAO, how))
        return

    landings = []                     # (t, cs)
    air_min = [99.0, None, None]      # 空中两架的最小间隔
    flown = 0
    saw_rollout = set()

    for i in range(int(DUR_S / DT)):
        clock[0] += DT
        if i % 5 == 0:
            sel, _rep = poolmod.select_flights(data["flights"], fb["flights"], ctx)
            mgr._sync_instances(sel, ctx["hour"])
            mgr._maybe_runway_cycle(sel, ICAO, PLAYER[0], PLAYER[1])
        mgr.tick_ground()
        mgr.tick_air()
        flown += len(mgr._flights)
        # 空中"谁在前面"只看还没接地的：落地滑跑的那架不算（它在跑道上，不占五边间隔）
        air = []
        for row in mgr._trail_snapshot(geom):
            d, cs, spd = row
            st = mgr._taxi.get(cs)
            if st is not None and st.get("mode") in ("rollout", "vacate"):
                continue
            air.append((d, cs))
        for k in range(1, len(air)):
            gap = air[k][0] - air[k - 1][0]
            if gap < air_min[0]:
                air_min = [gap, air[k - 1][1], air[k][1]]
        for cs, st in list(mgr._taxi.items()):
            if st.get("kind") == "arr" and st.get("mode") == "rollout" and cs not in saw_rollout:
                saw_rollout.add(cs)
                landings.append((clock[0] - 10000.0, cs))

    ga = [s for s in logs if "复飞" in s and "还没被接走" in s]
    if air_min[0] < 4.0:
        problems.append("空中间隔：%s 与 %s 在五边只剩 %.2f NM（要 ≥4.0）"
                        % (air_min[1], air_min[2], air_min[0]))
    if len(landings) < 5:
        problems.append("落地太少：%.0f 分钟只落了 %d 架（要 ≥5）" % (DUR_S / 60.0, len(landings)))
    for k in range(1, len(landings)):
        dt = landings[k][0] - landings[k - 1][0]
        if dt < 90.0:
            problems.append("落地太密：%s 与 %s 只隔 %.0f 秒（5 NM 一架约 2 分钟）"
                            % (landings[k - 1][1], landings[k][1], dt))
    if ga:
        problems.append("有 %d 架到跑道头还没被接走、复飞了（间隔够了就不该出现）" % len(ga))

    if not problems:
        gaps = [landings[k][0] - landings[k - 1][0] for k in range(1, len(landings))]
        lines.append("进近间隔：20 分钟落了 %d 架，相邻落地 %.1f~%.1f 秒（约 %.2f~%.2f 分钟）"
                     % (len(landings), min(gaps), max(gaps), min(gaps) / 60.0, max(gaps) / 60.0))
        lines.append("进近间隔：空中前后最小 %.2f NM（%s 与 %s），全程 %d 架次复飞 0 次"
                     % (air_min[0], air_min[1], air_min[2], len(ga)))


def main():
    run()
    for s in lines:
        print("  " + s)
    if problems:
        print("\nFAIL %d 项：" % len(problems))
        for p in problems:
            print("  - " + p)
        return 1
    print("\nOK：五边上一架隔一架、落地每两分钟一架，没有挤到跑道头复飞的")
    return 0


if __name__ == "__main__":
    sys.exit(main())
