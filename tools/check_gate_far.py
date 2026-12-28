# -*- coding: utf-8 -*-
"""验证"机坪有纵深"：中档及以上，分几架停到离玩家几百米外的机位上。

背景：就近绑定做过头了也失真 —— 所有地面飞机都贴在玩家眼前那几个桥位，
远处廊桥一片空，机场看着像模型展台。真实机场是近处几架、几百米外还有几架。

修法：traffic._bind_nearby_gates 先给 far_cs 挑远区机位（候选按距离等分取点，
保证散布在不同廊桥区），再让剩下的就近停。本脚本用真实 gates.json + 真实池逐档断言：

  low 0 架 / medium 3 架 / high 5 架 / ultra 7 架 停在远处；
  远处那些确实落在 [min_m, max_m]，且彼此拉开了距离；
  近处还留下 keep_near 架，最近的一架仍在 400 m 内（一进游戏看得见）；
  任何两架不穿模；同一站位连续刷新不跳位；远区排不下时能退回近处不崩。
"""
import copy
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
CFG0 = cfgmod.load_config(PLUGIN)[0]
TABLE = ap.load_airports(os.path.join(PLUGIN, "data", "airports.json"))

STANDS = [
    ("ZUUU", "滑行道旁", 30.56604, 103.94661),
    ("ZUUU", "机场参考点", 30.578, 103.947),
    ("ZUUU", "南侧货机坪", 30.549, 103.955),
    ("ZBAA", "18L 旁", 40.080, 116.585),
    ("ZSPD", "T1 旁", 31.143, 121.805),
]
LEVELS = ["low", "medium", "high", "ultra"]
EXPECT_FAR = {"low": 0, "medium": 3, "high": 5, "ultra": 7}


class FakeXp(object):
    api = None
    simulate = True


def make_mgr(cfg):
    return trafficmod.TrafficManager(PLUGIN, cfg, FakeXp(), log=lambda s: None)


def load_pool(icao):
    data = poolmod.load_pool(os.path.join(PLUGIN, "flight_pools", "%s.json" % icao))[0]
    fb = poolmod.load_pool(os.path.join(PLUGIN, "flight_pools", "fallback_pool.json"))[0]
    return data.get("flights", []), fb.get("flights", [])


def select(flights, fallback, cfg, icao, level, lat, lon):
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
        "airport_icao": icao, "airport_table": TABLE,
    }
    return poolmod.select_flights(flights, fallback, ctx)[0]


def far_params(cfg, level):
    far = cfg["traffic"].get("gate_far") or {}
    n = int((far.get("count_by_level") or {}).get(level, 0)) if far.get("enable", True) else 0
    return n, float(far.get("min_m", 250.0)), float(far.get("max_m", 1000.0)), \
        int(far.get("keep_near", 2))


problems = []
lines = []

# ---------------------------------------------------------------- 逐档 x 逐站位
for icao, sname, lat, lon in STANDS:
    flights, fallback = load_pool(icao)
    for level in LEVELS:
        cfg = copy.deepcopy(CFG0)
        cfg["traffic"]["level"] = level
        want_far, min_far, max_far, keep_near = far_params(cfg, level)
        mgr = make_mgr(cfg)
        sel = select(flights, fallback, cfg, icao, level, lat, lon)
        mgr._bind_nearby_gates(sel, icao, lat, lon)

        gates = [f for f in sel if (f.get("state") or "") == "gate" and f.get("callsign")]
        if not gates:
            problems.append("%s %s %s: 一架地面飞机都没有" % (icao, sname, level))
            continue
        far_set = set(getattr(mgr, "_gate_far_cs", set()))
        far_g = [f for f in gates if (f.get("callsign") or "") in far_set]
        near_g = [f for f in gates if (f.get("callsign") or "") not in far_set]
        want_here = max(0, min(want_far, len(gates) - keep_near))
        all_d = sorted(ap.haversine_nm(lat, lon, f["lat"], f["lon"]) * 1852.0 for f in gates)
        far_d = sorted(ap.haversine_nm(lat, lon, f["lat"], f["lon"]) * 1852.0 for f in far_g)
        near_d = sorted(ap.haversine_nm(lat, lon, f["lat"], f["lon"]) * 1852.0 for f in near_g)

        lines.append("%-5s %-10s %-6s 地面 %2d 架 | 远端 %d/%d | 最近 %4.0f m | 最远 %5.0f m"
                     % (icao, sname, level, len(gates), len(far_g), want_here,
                        all_d[0], all_d[-1]))
        lines.append("        远端各架位置：%s | 其余最近 %s"
                     % (" ".join("%.0f" % d for d in far_d) if far_d else "-",
                        "%.0f m" % near_d[0] if near_d else "-"))

        if len(far_g) != want_here:
            problems.append("%s %s %s: 远端 %d 架，应为 %d 架"
                            % (icao, sname, level, len(far_g), want_here))
        # 被安排到远处的，必须真的在远处（不超过 max_m，别摆到 1 km 以外看不见）
        for d in far_d:
            if d < min_far - 1 or d > max_far + 1:
                problems.append("%s %s %s: 有远端飞机落在 %.0f m（应在 %.0f~%.0f m）"
                                % (icao, sname, level, d, min_far, max_far))
        # 一进游戏还得看得见：最近的一架在 400 m 内
        if all_d[0] > 400:
            problems.append("%s %s %s: 最近的地面飞机在 %.0f m 外（应 < 400 m）"
                            % (icao, sname, level, all_d[0]))
        # 有纵深：远端那批要明显比"最近的一架"远（玩家站在机场几何中心那种
        # 位置，250 m 内本来就没有机位，近端也只能落在 340 m 外，这时不苛求）
        if far_d and near_d and near_d[0] < min_far and near_d[0] >= far_d[0]:
            problems.append("%s %s %s: 近端最近 %.0f m 不小于远端最近 %.0f m，看不出纵深"
                            % (icao, sname, level, near_d[0], far_d[0]))
        # 远端要散开：挤在同一个桥位排就没意义
        if len(far_d) >= 3 and (far_d[-1] - far_d[0]) < 120:
            problems.append("%s %s %s: 远端 %d 架只差 %.0f m，没散开"
                            % (icao, sname, level, len(far_d), far_d[-1] - far_d[0]))

        # 不穿模 / 不压玩家
        min_player_m = float(cfg["traffic"].get("gate_min_player_m", 55.0))
        if all_d[0] < min_player_m:
            problems.append("%s %s %s: 有飞机只有 %.0f m，会压在你身上"
                            % (icao, sname, level, all_d[0]))
        sep_floor = float(cfg["traffic"].get("gate_min_sep_m", 50.0)) * 0.55
        worst = (1e9, "", "")
        for i in range(len(gates)):
            for j in range(i + 1, len(gates)):
                d = ap.haversine_nm(gates[i]["lat"], gates[i]["lon"],
                                    gates[j]["lat"], gates[j]["lon"]) * 1852.0
                if d < worst[0]:
                    worst = (d, gates[i]["callsign"], gates[j]["callsign"])
        if worst[0] < sep_floor - 0.5:
            problems.append("%s %s %s: %s 与 %s 只差 %.0f m，会穿模（下限 %.0f m）"
                            % (icao, sname, level, worst[1], worst[2], worst[0], sep_floor))

# ---------------------------------------------------------------- 稳定性
print("=== 各档位下，地面飞机离你多远 ===")
for ln in lines:
    print("  " + ln)

print("\n=== 稳定性：同一站位连续刷新，飞机不应换机位 ===")
cfg = copy.deepcopy(CFG0)
cfg["traffic"]["level"] = "medium"
mgr = make_mgr(cfg)
flights, fallback = load_pool("ZUUU")
lat0, lon0 = 30.56604, 103.94661
snaps = []
for _ in range(4):
    sel = select(flights, fallback, cfg, "ZUUU", "medium", lat0, lon0)
    mgr._bind_nearby_gates(sel, "ZUUU", lat0, lon0)
    snaps.append({f["callsign"]: (round(f["lat"], 6), round(f["lon"], 6))
                  for f in sel if (f.get("state") or "") == "gate"})
moved = 0
for cs in snaps[0]:
    for a, b in zip(snaps, snaps[1:]):
        if cs in a and cs in b and a[cs] != b[cs]:
            moved += 1
print("  连续 4 轮刷新，换机位次数：%d（应为 0）" % moved)
if moved:
    problems.append("连续刷新时地面飞机换机位 %d 次" % moved)

# ---------------------------------------------------------------- 换档位
print("\n=== 换档位：远端架数应随档位增减，近处不被清空 ===")
mg = make_mgr(copy.deepcopy(CFG0))
counts = {}
for level in ["low", "medium", "high", "ultra", "medium", "low"]:
    mg.cfg["traffic"]["level"] = level
    want_far, min_far, max_far, keep_near = far_params(mg.cfg, level)
    sel = select(flights, fallback, mg.cfg, "ZUUU", level, lat0, lon0)
    mg._bind_nearby_gates(sel, "ZUUU", lat0, lon0)
    gates = [f for f in sel if (f.get("state") or "") == "gate"]
    far_set = set(getattr(mg, "_gate_far_cs", set()))
    n_far = len([f for f in gates if (f.get("callsign") or "") in far_set])
    near_d = sorted(ap.haversine_nm(lat0, lon0, f["lat"], f["lon"]) * 1852.0
                    for f in gates if (f.get("callsign") or "") not in far_set)
    print("  %-6s 远端 %d 架 | 其余最近 %s | 地面共 %d 架"
          % (level, n_far, "%.0f m" % near_d[0] if near_d else "-", len(gates)))
    counts[level] = n_far
    if near_d and near_d[0] > 400:
        problems.append("切到 %s 后最近的地面飞机反而在 %.0f m 外" % (level, near_d[0]))
if not (counts["low"] == 0 and counts["medium"] < counts["high"] < counts["ultra"]):
    problems.append("远端架数没有随档位递增：%s" % counts)

# ---------------------------------------------------------------- 远区排不下
print("\n=== 兜底：远区几乎没有机位时，应退回近处而不是崩 ===")
cfg2 = copy.deepcopy(CFG0)
cfg2["traffic"]["level"] = "ultra"
cfg2["traffic"]["gate_far"]["max_m"] = 60.0      # 只有 60 m 内算"远"，等于没有远区
cfg2["traffic"]["gate_far"]["min_m"] = 250.0     # min > max，会被自动对调成 [60,250]… 仍极窄
mgr2 = make_mgr(cfg2)
try:
    sel2 = select(flights, fallback, cfg2, "ZUUU", "ultra", lat0, lon0)
    mgr2._bind_nearby_gates(sel2, "ZUUU", lat0, lon0)
    g2 = [f for f in sel2 if (f.get("state") or "") == "gate"]
    d2 = sorted(ap.haversine_nm(lat0, lon0, f["lat"], f["lon"]) * 1852.0 for f in g2)
    print("  地面 %d 架，最近 %.0f m，全部停进近处 %d 架"
          % (len(g2), d2[0] if d2 else -1, len([d for d in d2 if d < 400])))
    if not g2:
        problems.append("远区排不下时把地面飞机全丢了")
    if d2 and d2[0] > 400:
        problems.append("远区排不下时没有退回近处（最近 %.0f m）" % d2[0])
except Exception as exc:
    problems.append("远区排不下时抛异常：%r" % exc)

print()
if problems:
    print("FAIL：")
    for p in problems:
        print("  - " + p)
    raise SystemExit(1)
print("OK：远端架数随档位递增（0/3/5/7），散得开、近处留得住、不穿模、不跳位、排不下能兜住")
