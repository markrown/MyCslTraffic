# -*- coding: utf-8 -*-
"""检查每个机场池在四个档位下「实际能出几架」。

为什么需要这个脚本：
池里有几条航班、和「硬裁剪 20 海里之后真能选中几条」是两件事。
前者看 JSON 行数就行，后者要跑一遍真实筛选逻辑才准。
调完 [range] hard_cut_nm 或池里的距离后，跑这个确认四个档位都够数。

用法：
    python tools/check_levels.py            # 全部机场，时刻 13:00
    python tools/check_levels.py ZUUU 21.5  # 只查一个机场、指定时刻
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, "plugin")
sys.path.insert(0, PLUGIN)

from mytraffic import airports as ap          # noqa: E402
from mytraffic import config as cfgmod        # noqa: E402
from mytraffic import pool as poolmod         # noqa: E402

LEVELS = ("low", "medium", "high", "ultra")


def main():
    args = [a for a in sys.argv[1:] if a.strip()]
    only = args[0].upper() if args else None
    hour = float(args[1]) if len(args) > 1 else 13.0

    cfg, source = cfgmod.load_config(PLUGIN)
    table = ap.load_airports(os.path.join(PLUGIN, "data", "airports.json"))
    pool_dir = os.path.join(PLUGIN, cfg["pool"].get("dir", "flight_pools"))
    fallback, _err = poolmod.load_pool(os.path.join(pool_dir, cfg["pool"].get("fallback_file", "fallback_pool.json")))
    fallback_flights = (fallback or {}).get("flights", [])

    hard_cut = float(cfg["range"].get("hard_cut_nm", 20.0))
    print("时刻 %.1f h | 硬裁剪 %.1f nm | 档位上限 %s"
          % (hour, hard_cut, {lv: cfgmod.level_limit(cfg, lv) for lv in LEVELS}))
    print()

    head = "%-6s %-10s %4s" % ("ICAO", "机场", "池")
    for lv in LEVELS:
        head += " %8s" % lv
    head += "   最远"
    print("每格是「入选总数 + 其中停在机场地面的架数」，例如 15+8")
    print(head)
    print("-" * 78)

    worst = {}
    total = 0
    for path in sorted(os.listdir(pool_dir)):
        if not path.endswith(".json") or path == cfg["pool"].get("fallback_file"):
            continue
        icao = os.path.splitext(path)[0].upper()
        if only and icao != only:
            continue
        data, _err = poolmod.load_pool(os.path.join(pool_dir, path))
        flights = (data or {}).get("flights", [])
        row = "%-6s %-9s %5d" % (icao, (data.get("airport_name") or "")[:8], len(flights))
        far = 0.0
        for lv in LEVELS:
            ctx = {
                "hour": hour,
                "lat": table[icao][2], "lon": table[icao][3],
                "limit": cfgmod.level_limit(cfg, lv),
                "min_keep": int(cfg["traffic"].get("min_keep", 5)),
                "range_enable": bool(cfg["range"].get("enable", True)),
                "range_strict": bool(cfg["range"].get("strict", False)),
                "range_nm": cfgmod.range_nm(cfg, lv),
                "hard_cut_nm": hard_cut,
                "gate_quota": int((cfg["traffic"].get("gate_quota") or {}).get(lv, 0)),
                "gate_cap": int((cfg["traffic"].get("gate_cap") or {}).get(lv, 0)),
                "scoring": cfg["scoring"],
                "csl_match_fn": None,          # 这里只查数量，不查涂装
                "airport_icao": icao,
                "airport_table": table,
            }
            sel, rep = poolmod.select_flights(flights, fallback_flights, ctx)
            n = len(sel)
            total += 1
            need = min(5, cfgmod.level_limit(cfg, lv))
            mark = "" if n >= need else "!"
            n_gate = sum(1 for f in sel if (f.get("state") or "") == "gate")
            # 显示成「总数+地面数」，例如 15+8
            row += " %3d+%-2d%s" % (n, n_gate, mark)
            worst.setdefault(lv, [])
            if n < need:
                worst[lv].append("%s=%d" % (icao, n))
            worst.setdefault(lv + "_gate", [])
            if n_gate < int((cfg["traffic"].get("gate_quota") or {}).get(lv, 0)):
                worst[lv + "_gate"].append("%s=%d" % (icao, n_gate))
            for f in sel:
                far = max(far, ap.haversine_nm(table[icao][2], table[icao][3],
                                               f.get("lat", 0.0), f.get("lon", 0.0)))
        row += "  %5.1f" % far
        print(row)

    print()
    bad = False
    for lv in LEVELS:
        if worst.get(lv):
            bad = True
            print("不足保底 5 架的档位 %-6s: %s" % (lv, ", ".join(worst[lv])))
        if worst.get(lv + "_gate"):
            bad = True
            print("地面架数不到配额的档位 %-6s: %s" % (lv, ", ".join(worst[lv + "_gate"])))
    if not bad:
        print("OK：所有机场的四个档位都不少于 5 架（! 标记一出现就是不达标）")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
