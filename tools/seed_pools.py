# -*- coding: utf-8 -*-
r"""生成航班池 JSON（可以重复跑，覆盖 flight_pools/*.json）。

为什么用脚本而不是手写 JSON：
- 一条航班有十几个字段，手写容易漏/写错，脚本一处定义、批量展开；
- 想调整某个机场的航班数量或时刻，改这里几行再跑一次即可；
- 「相对机场」定位统一用 bearing/dist_nm/alt_agl_ft 表达，不用手查经纬度。

用法：
    python tools/seed_pools.py
生成到 plugin/flight_pools/，同时生成 plugin/data/airport_list.json（编辑器用）。

【航司码与机型怎么选】
航司写的是 ICAO 三字码（CCA/CSN/CES…），因为 CSL 包里就是这个码。
机型不是随便写的，而是按本机 IVAO_CSL 包里「该航司真实存在的涂装」来配，
这样每条航班都能拿到自己航司的涂装，不会出现"川航的飞机顶着澳门航空涂装"。
改动前先跑 tools/check_pool_match.py 确认没有降级/缺失。

【素材从哪来】
默认只用仓库里已有的 plugin/flight_pools/*.json 反推「航司 × 机型」——那些组合
是当初核对过的（全是精确匹配），所以重新生成不必去扫 X-Plane 安装目录。
要现扫本机 CSL 就显式给路径：
    python tools/seed_pools.py --xp "D:\steam\steamapps\common\X-Plane 12"

【起讫机场】
生成的每条航班都带 dep_icao / arr_icao：进近、离场按"手写方位"挑最接近的真实机场
（所以飞机还是从原来那一侧出现，只是那一侧现在有了真实来处/去处）；停机位和飞越
按呼号派生一对，规则与运行时 pool.route_for 完全一致。
"""
from __future__ import annotations

import json
import math
import os
import random
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, "plugin")
sys.path.insert(0, PLUGIN)

from mytraffic import airports as ap          # noqa: E402
from mytraffic import csl as cslmod           # noqa: E402
from mytraffic import pool as poolmod         # noqa: E402

# 元组含义：(呼号, 航司ICAO, 机型, 状态, 起时, 止时, 方位°, 距离nm, 离地高度ft)
# 方位 = 以机场参考点为原点的方位；进近航班会自动把航向反着对着机场。
POOLS = {
    # ==================================================== 成都双流 ZUUU
    # 双流 = 国航西南 + 川航 + 成都航空 + 西藏航空 + 东航
    "ZUUU": [
        ("CCA4101", "CCA", "A320", "approach", 0, 24, 240, 10.0, 3800),
        ("CES5841", "CES", "A320", "departure", 0, 24, 160, 4.5, 3000),
        ("CSC8802", "CSC", "A319", "gate", 0, 24, 350, 0.5, 0),
        ("UEA2205", "UEA", "A320", "approach", 0, 24, 60, 7.0, 2600),
        ("TBA9831", "TBA", "A319", "overfly", 0, 24, 300, 20.0, 22000),
        ("CCA4105", "CCA", "B738", "departure", 7, 22, 120, 2.0, 1400),
        ("CSC8810", "CSC", "A20N", "gate", 6, 23, 20, 0.6, 0),
        ("CSN6215", "CSN", "A321", "approach", 9, 24, 200, 12.0, 5200),
        ("CSC8820", "CSC", "A332", "overfly", 10, 23, 270, 30.0, 37000),
        ("LKE5601", "LKE", "B738", "departure", 6, 20, 90, 3.5, 2400),
        ("CCA4120", "CCA", "A333", "overfly", 8, 22, 90, 25.0, 35000),
        ("TBA9835", "TBA", "A319", "gate", 0, 9, 60, 0.4, 0),
        ("UEA2210", "UEA", "A319", "approach", 15, 24, 320, 8.5, 3200),
    ],
    # ==================================================== 成都天府 ZUTF
    # 天府 = 川航主基地 + 国航 + 东航 + 吉祥 + 春秋 + 长龙
    "ZUTF": [
        ("CCA4201", "CCA", "A320", "approach", 0, 24, 250, 9.5, 3600),
        ("CSC9101", "CSC", "A21N", "departure", 0, 24, 70, 3.2, 2100),
        ("DKH1201", "DKH", "A321", "gate", 0, 24, 340, 0.5, 0),
        ("CES5410", "CES", "A321", "approach", 0, 24, 40, 7.5, 2800),
        ("CQH8801", "CQH", "A20N", "overfly", 0, 24, 190, 18.0, 24000),
        ("CCA4205", "CCA", "B738", "departure", 6, 22, 110, 2.4, 1600),
        ("CSC9110", "CSC", "A20N", "gate", 7, 23, 15, 0.6, 0),
        ("DKH1210", "DKH", "B789", "overfly", 8, 22, 300, 28.0, 36000),
        ("CES5420", "CES", "A333", "approach", 16, 24, 220, 14.0, 6000),
        ("CDC8201", "CDC", "B733", "departure", 9, 20, 200, 3.0, 2600),
        ("CCA4210", "CCA", "A332", "approach", 6, 19, 330, 11.0, 4800),
    ],
    # ==================================================== 重庆江北 ZUCK
    "ZUCK": [
        ("CCA4301", "CCA", "A320", "approach", 0, 24, 245, 10.5, 3900),
        ("CSC8301", "CSC", "A319", "departure", 0, 24, 65, 2.8, 1900),
        ("CES6301", "CES", "A320", "gate", 0, 24, 355, 0.5, 0),
        ("CCA4310", "CCA", "B738", "departure", 6, 22, 130, 2.6, 1700),
        ("CSC8310", "CSC", "A20N", "gate", 7, 23, 25, 0.6, 0),
        ("CQH8901", "CQH", "A20N", "approach", 8, 22, 20, 8.0, 3000),
        ("CSN6310", "CSN", "A320", "overfly", 0, 24, 200, 16.0, 22000),
        ("LKE6201", "LKE", "A320", "approach", 5, 21, 300, 12.0, 4600),
        ("CCA4320", "CCA", "A21N", "overfly", 9, 24, 100, 24.0, 34000),
        ("CSC8320", "CSC", "A21N", "departure", 10, 23, 40, 4.0, 2800),
        ("CES6320", "CES", "B738", "gate", 0, 10, 10, 0.4, 0),
    ],
    # ==================================================== 昆明长水 ZPPP
    # 长水 = 东航云南 + 祥鹏 + 国航 + 南航
    "ZPPP": [
        ("CES5801", "CES", "A320", "approach", 0, 24, 230, 11.0, 4100),
        ("LKE6101", "LKE", "A320", "departure", 0, 24, 75, 3.0, 2000),
        ("CES5810", "CES", "B738", "gate", 0, 24, 345, 0.5, 0),
        ("CCA4401", "CCA", "A319", "approach", 6, 22, 15, 9.0, 3400),
        ("LKE6110", "LKE", "B738", "gate", 7, 23, 30, 0.6, 0),
        ("CES5820", "CES", "A333", "overfly", 0, 24, 180, 20.0, 28000),
        ("CSN5401", "CSN", "A320", "approach", 8, 24, 280, 13.0, 5400),
        ("CCA4410", "CCA", "B738", "departure", 5, 20, 120, 2.5, 1800),
        ("LKE6120", "LKE", "A333", "overfly", 9, 22, 260, 26.0, 36000),
        ("CES5830", "CES", "B789", "overfly", 10, 24, 90, 29.0, 38000),
        ("CCA4420", "CCA", "A332", "approach", 15, 24, 60, 10.0, 3800),
    ],
    # ==================================================== 上海浦东 ZSPD
    "ZSPD": [
        ("CES2401", "CES", "A320", "approach", 0, 24, 340, 12.0, 4200),
        ("CCA1501", "CCA", "A321", "departure", 0, 24, 160, 3.5, 2200),
        ("CSN3501", "CSN", "A320", "gate", 0, 24, 20, 0.5, 0),
        ("DKH1101", "DKH", "A321", "approach", 0, 24, 60, 8.5, 3000),
        ("CQH1001", "CQH", "A20N", "departure", 0, 24, 200, 2.0, 1500),
        ("CES2410", "CES", "B77W", "overfly", 0, 24, 270, 28.0, 37000),
        ("CCA1510", "CCA", "A333", "approach", 7, 23, 300, 15.0, 6400),
        ("CPA0501", "CPA", "B77W", "overfly", 6, 22, 90, 32.0, 39000),
        ("CES2420", "CES", "A332", "gate", 0, 9, 340, 0.6, 0),
        ("CSN3510", "CSN", "A333", "overfly", 8, 24, 30, 25.0, 35000),
        ("CCA1520", "CCA", "B789", "approach", 10, 24, 120, 10.0, 4000),
        ("EVA0701", "EVA", "B77W", "overfly", 9, 22, 150, 30.0, 38000),
    ],
    # ==================================================== 上海虹桥 ZSSS
    "ZSSS": [
        ("CES2301", "CES", "A320", "approach", 0, 24, 350, 10.0, 3900),
        ("CCA1401", "CCA", "A320", "departure", 0, 24, 140, 2.5, 1800),
        ("DKH1110", "DKH", "A21N", "gate", 0, 24, 10, 0.5, 0),
        ("CQH1010", "CQH", "A20N", "departure", 6, 22, 210, 2.2, 1600),
        ("CES2310", "CES", "B738", "gate", 0, 24, 20, 0.6, 0),
        ("CXA8101", "CXA", "B738", "approach", 8, 24, 60, 9.0, 3300),
        ("CCA1410", "CCA", "A321", "overfly", 7, 23, 280, 22.0, 33000),
        ("CES2320", "CES", "A321", "approach", 12, 24, 240, 13.0, 5200),
        ("CCA1420", "CCA", "A333", "overfly", 9, 22, 100, 26.0, 35000),
        ("CSN2301", "CSN", "A320", "gate", 0, 8, 350, 0.4, 0),
    ],
    # ==================================================== 北京首都 ZBAA
    "ZBAA": [
        ("CCA1301", "CCA", "A320", "approach", 0, 24, 350, 12.0, 4200),
        ("CSN3101", "CSN", "A321", "departure", 0, 24, 170, 3.2, 2100),
        ("CES5101", "CES", "A320", "gate", 0, 24, 10, 0.5, 0),
        ("CHH7101", "CHH", "B738", "approach", 0, 24, 90, 9.5, 3400),
        ("CCA1310", "CCA", "B77W", "overfly", 0, 24, 280, 30.0, 38000),
        ("CXA8201", "CXA", "B738", "departure", 6, 22, 200, 2.4, 1700),
        ("CCA1320", "CCA", "B744", "overfly", 8, 24, 40, 34.0, 40000),
        ("CES5110", "CES", "A333", "approach", 9, 24, 320, 16.0, 6600),
        ("CCA1330", "CCA", "B789", "gate", 0, 9, 350, 0.6, 0),
        ("CHH7110", "CHH", "A333", "overfly", 10, 23, 130, 26.0, 36000),
        ("CCA1340", "CCA", "A21N", "approach", 5, 20, 240, 11.0, 4300),
    ],
    # ==================================================== 北京大兴 ZBAD
    "ZBAD": [
        ("CSN3201", "CSN", "A320", "approach", 0, 24, 340, 11.0, 4000),
        ("CES5201", "CES", "A321", "departure", 0, 24, 160, 3.0, 2000),
        ("CCA1601", "CCA", "A320", "gate", 0, 24, 15, 0.5, 0),
        ("CSN3210", "CSN", "A333", "overfly", 0, 24, 270, 27.0, 36000),
        ("CHH7201", "CHH", "B789", "approach", 0, 24, 80, 10.0, 3600),
        ("DKH1301", "DKH", "A321", "departure", 7, 23, 210, 2.6, 1800),
        ("CXA8301", "CXA", "A21N", "gate", 0, 24, 350, 0.6, 0),
        ("CES5210", "CES", "B789", "approach", 9, 24, 300, 15.0, 6200),
        ("CSN3220", "CSN", "A388", "overfly", 10, 23, 60, 33.0, 39000),
        ("CCA1610", "CCA", "B738", "approach", 5, 21, 230, 12.0, 4600),
    ],
    # ==================================================== 广州白云 ZGGG
    "ZGGG": [
        ("CSN3301", "CSN", "A320", "approach", 0, 24, 20, 11.0, 4100),
        ("CCA1801", "CCA", "A321", "departure", 0, 24, 100, 3.2, 2100),
        ("CES5301", "CES", "A320", "gate", 0, 24, 350, 0.5, 0),
        ("CSN3310", "CSN", "B738", "approach", 0, 24, 300, 9.0, 3400),
        ("CSZ9601", "CSZ", "B739", "departure", 0, 24, 200, 2.0, 1600),
        ("CHH7301", "CHH", "A333", "overfly", 0, 24, 250, 26.0, 35000),
        ("CSN3320", "CSN", "B77W", "overfly", 7, 23, 120, 31.0, 38000),
        ("CCA1810", "CCA", "A332", "gate", 0, 9, 10, 0.6, 0),
        ("CSZ9610", "CSZ", "B739", "gate", 0, 24, 30, 0.4, 0),
        ("CSN3330", "CSN", "A321", "approach", 10, 24, 60, 14.0, 5600),
        ("CES5310", "CES", "A333", "overfly", 9, 22, 180, 24.0, 34000),
    ],
    # ==================================================== 深圳宝安 ZGSZ
    # 宝安 = 深航（本机包只有 B739 涂装）+ 南航 + 国航 + 海航
    "ZGSZ": [
        ("CSZ9701", "CSZ", "B739", "approach", 0, 24, 10, 10.0, 3900),
        ("CSN3401", "CSN", "A320", "departure", 0, 24, 90, 3.0, 2000),
        ("CSZ9710", "CSZ", "B739", "gate", 0, 24, 350, 0.5, 0),
        ("CCA1901", "CCA", "A320", "approach", 0, 24, 280, 8.5, 3200),
        ("CSZ9720", "CSZ", "B739", "departure", 6, 22, 180, 2.2, 1700),
        ("CSN3410", "CSN", "A321", "overfly", 0, 24, 240, 24.0, 33000),
        ("CHH7401", "CHH", "B738", "approach", 8, 24, 320, 12.0, 4800),
        ("CSZ9730", "CSZ", "B739", "gate", 0, 9, 20, 0.6, 0),
        ("CSN3420", "CSN", "A333", "overfly", 9, 23, 120, 28.0, 36000),
        ("CSZ9740", "CSZ", "B739", "approach", 5, 20, 60, 13.0, 5300),
    ],
    # ==================================================== 西安咸阳 ZLXY
    "ZLXY": [
        ("CES5501", "CES", "A320", "approach", 0, 24, 290, 11.0, 4000),
        ("CCA2001", "CCA", "A321", "departure", 0, 24, 80, 3.0, 2000),
        ("CSN3601", "CSN", "A320", "gate", 0, 24, 10, 0.5, 0),
        ("CHH7501", "CHH", "B738", "approach", 0, 24, 30, 9.5, 3500),
        ("CES5510", "CES", "A320", "gate", 0, 24, 350, 0.6, 0),
        ("CCA2010", "CCA", "A319", "departure", 7, 23, 150, 2.5, 1700),
        ("CES5520", "CES", "A333", "overfly", 0, 24, 220, 26.0, 35000),
        ("CCA2020", "CCA", "B738", "approach", 8, 24, 330, 13.0, 5200),
        ("CHH7510", "CHH", "A332", "overfly", 9, 22, 100, 29.0, 37000),
        ("CES5530", "CES", "B738", "approach", 5, 20, 200, 10.0, 3800),
    ],
    # ==================================================== 南京禄口 ZSNJ
    "ZSNJ": [
        ("CES2501", "CES", "A320", "approach", 0, 24, 300, 10.5, 3900),
        ("CCA2101", "CCA", "A320", "departure", 0, 24, 70, 2.8, 1900),
        ("CSZ9801", "CSZ", "B739", "gate", 0, 24, 355, 0.5, 0),
        ("DKH1401", "DKH", "A321", "approach", 0, 24, 40, 9.0, 3300),
        ("CSN3701", "CSN", "A320", "overfly", 0, 24, 200, 22.0, 32000),
        ("CCA2110", "CCA", "B738", "departure", 6, 22, 160, 2.3, 1700),
        ("CSZ9810", "CSZ", "B739", "gate", 0, 24, 15, 0.6, 0),
        ("CES2510", "CES", "A321", "approach", 9, 24, 260, 14.0, 5700),
        ("CCA2120", "CCA", "A333", "overfly", 8, 23, 90, 27.0, 35000),
        ("CES2520", "CES", "B738", "approach", 5, 21, 340, 11.0, 4200),
    ],
    # ==================================================== 杭州萧山 ZSHC
    "ZSHC": [
        ("CES2601", "CES", "A320", "approach", 0, 24, 310, 10.0, 3800),
        ("CCA2201", "CCA", "A321", "departure", 0, 24, 60, 2.6, 1800),
        ("CDC8201", "CDC", "B733", "gate", 0, 24, 350, 0.5, 0),
        ("CQH1101", "CQH", "A20N", "approach", 0, 24, 30, 8.5, 3100),
        ("CSN3801", "CSN", "A320", "overfly", 0, 24, 190, 21.0, 30000),
        ("CCA2210", "CCA", "B738", "departure", 6, 22, 140, 2.2, 1600),
        ("CDC8210", "CDC", "B733", "gate", 0, 24, 25, 0.6, 0),
        ("CES2610", "CES", "A321", "approach", 8, 24, 250, 13.0, 5400),
        ("CCA2220", "CCA", "A320", "approach", 10, 23, 330, 11.5, 4400),
        ("CES2620", "CES", "B738", "overfly", 9, 22, 80, 25.0, 34000),
    ],
    # ==================================================== 武汉天河 ZHHH
    "ZHHH": [
        ("CES2701", "CES", "A320", "approach", 0, 24, 280, 10.0, 3800),
        ("CSN3901", "CSN", "A320", "departure", 0, 24, 100, 3.0, 2000),
        ("CCA2301", "CCA", "A320", "gate", 0, 24, 350, 0.5, 0),
        ("LKE6301", "LKE", "A320", "approach", 0, 24, 40, 9.0, 3400),
        ("CES2710", "CES", "A321", "gate", 0, 24, 10, 0.6, 0),
        ("CSN3910", "CSN", "B738", "departure", 6, 22, 170, 2.4, 1700),
        ("CCA2310", "CCA", "B738", "approach", 8, 24, 300, 13.0, 5300),
        ("CES2720", "CES", "B77W", "overfly", 0, 24, 220, 27.0, 36000),
        ("CSN3920", "CSN", "A321", "overfly", 9, 23, 120, 24.0, 33000),
        ("LKE6310", "LKE", "A20N", "approach", 5, 21, 60, 11.0, 4200),
    ],
}

# 保底池：相对"当前所在机场"摆放，任何机场、任何时刻都能凑够 5 架。
# 呼号用 0xxx 特殊号段，避免和上面各机场的航班撞号。
FALLBACK = [
    ("CCA0001", "CCA", "A320", "approach", 0, 24, 0, 10.0, 4000),
    ("CSN0002", "CSN", "B738", "approach", 0, 24, 90, 11.0, 4200),
    ("CES0003", "CES", "A320", "departure", 0, 24, 180, 3.0, 2000),
    ("CCA0004", "CCA", "B738", "gate", 0, 24, 270, 0.5, 0),
    ("CHH0005", "CHH", "B738", "approach", 0, 24, 45, 12.0, 4600),
    ("CSZ0006", "CSZ", "B739", "departure", 0, 24, 135, 2.5, 1800),
    ("CSN0007", "CSN", "A321", "overfly", 0, 24, 225, 25.0, 34000),
    ("CCA0008", "CCA", "A333", "overfly", 0, 24, 315, 30.0, 37000),
]

SPEED_BY_STATE = {"approach": 180, "departure": 160, "gate": 0, "overfly": 430}


def build_flight(row, airport_icao):
    callsign, airline, ac_type, state, h0, h1, bearing, dist, agl = row[:9]
    hdg_override = float(row[9]) if len(row) > 9 else None
    # 全局收紧：所有航班都压在 20 海里内，飞越机再压一层，避免"天边一个小点"的观感。
    # 配合 config.toml 里 [range] hard_cut_nm = 20，超出的一律不会被选中。
    dist = float(dist)
    agl = float(agl)
    if state == "overfly":
        dist = min(dist, 15.0)
        agl = min(agl, 24000.0)
    elif state == "approach":
        dist = min(dist, 16.0)
    else:
        dist = min(dist, 16.0)
    heading = hdg_override if hdg_override is not None else (
        (bearing + 180.0) % 360.0 if state == "approach" else float(bearing))
    icao = cslmod.normalize_airline(airline)
    iata = cslmod.AIRLINES.get(icao, ("", ""))[0]
    return {
        "callsign": callsign,
        "airline_icao": icao,
        "ac_type": ac_type,
        "state": state,
        "active_hour_start": h0,
        "active_hour_end": h1,
        "anchor": "airport",
        "bearing": float(bearing),
        "dist_nm": float(dist),
        "alt_agl_ft": agl,
        "lat": 0.0,
        "lon": 0.0,
        "alt_ft": float(agl),
        "heading": heading,
        "speed_kts": float(SPEED_BY_STATE.get(state, 200)),
        "is_cn": cslmod.is_cn_airline(icao),
        "enabled": True,
        "note": "%s%s" % (icao, "/" + iata if iata else ""),
        # 起讫机场先留空，整池生成完由 stamp_routes() 统一补（它要看整张机场表）
        "dep_icao": "",
        "arr_icao": "",
    }


def _angdiff(a, b):
    """两个方位角之间差多少度（0~180）。"""
    return abs((float(a) - float(b) + 180.0) % 360.0 - 180.0)


def stamp_routes(flights, field_icao, table=None):
    """给整池航班补上起讫机场（dep_icao / arr_icao）。

    为什么不在 build_flight 里做：那里只看得到一行元组，看不到"本场能飞哪"。
    挑选规则（底层和运行时 pool.route_for 是同一套，多了一条"尊重手写方位"）：
    - 进近 / 离场：在 80 nm 以外的候选机场里挑方位最接近手写方位的那个，
      所以重生成后飞机依旧从原来那一侧出现，只是那一侧现在有了真实来处/去处；
    - 停机位 / 飞越：按呼号派生一对，且两端不能是相距 80 nm 内的"同城两场"。
    挑不出来（本场不在机场表里）就留空，运行时再按呼号派生。
    """
    table = table or ap.AIRPORTS
    field_icao = (field_icao or "").upper()
    ref = table.get(field_icao)
    cands = poolmod.route_candidates(table, field_icao) if ref else []
    for f in flights:
        state = str(f.get("state") or "").lower()
        cs = str(f.get("callsign") or "?")
        if ref and cands and state in ("approach", "departure"):
            brg = float(f.get("bearing") or 0.0)
            scored = []
            for icao, _d in cands:
                item = table[icao]
                scored.append((round(_angdiff(ap.bearing_deg(ref[2], ref[3],
                                                             item[2], item[3]), brg), 1),
                               zlib.crc32(("%s|%s" % (cs, icao)).encode("utf-8")), icao))
            scored.sort()
            # 方位一样近的几个机场之间按呼号轮换，免得一个池子里全是同一对。
            # 进近的窗口给大一点（25°）：池里进近一律压在五边延长线上、方位全一样，
            # 窗口若只有 2°，整池 42 条进近的"来处"就会塌成同一个机场（ZPJH），
            # 标签上清一色"攀枝花→成都"。放宽到 25° 后能在几个方向相近的机场间轮换，
            # 既保住"从那一侧来"的直觉，又不会全池同源。
            best = scored[0][0]
            win = 25.0 if state == "approach" else 2.0
            near = [s for s in scored if s[0] <= best + win][:4]
            pick = near[(zlib.crc32(cs.encode("utf-8")) >> 3) % len(near)][2]
            if state == "approach":
                f["dep_icao"], f["arr_icao"] = pick, field_icao
            else:
                f["dep_icao"], f["arr_icao"] = field_icao, pick
            continue
        dep, arr, src = poolmod.route_for(f, field_icao, table, auto=True)
        if src:
            f["dep_icao"], f["arr_icao"] = dep, arr
    return flights


# --------------------------------------------------------------- 自动补池
# 手写的那些行是"骨架"：航司对不对得上机场、机型对不对得上涂装，都是查过真实矩阵的。
# 但骨架每个池只有 10~13 条，高档位（15/25/35 架）根本凑不满，所以按本机 CSL 里
# 真实存在的「航司 × 机型」组合程序化补齐到 TARGET_PER_POOL 条。
# 机型只从该航司实际有涂装的那些里挑，所以补齐的每一条也是精确匹配，不会降级。
TARGET_PER_POOL = 42
GATE_MIN_PER_POOL = 18            # 每个池至少这么多条「地面」，坐标用 apt.dat 的真实机位
GATES_JSON = os.path.join(PLUGIN, "data", "gates.json")
# 默认不扫 X-Plane（素材优先从旧池反推）；要现扫本机 CSL 就显式指定：
#     python tools/seed_pools.py --xp "D:\steam\steamapps\common\X-Plane 12"
DEFAULT_XP_ROOT = r"D:\steam\steamapps\common\X-Plane 12"
CSL_RELDIRS = ("Resources/plugins/IVAO_CSL/CSL", "Resources/CSL",
               "Custom Data/CSL", "Aircraft/CSL")
TYPE_PREF = ("A320", "A321", "A319", "A20N", "A21N", "B738", "B739", "B38M",
             "B77W", "A333", "A332", "B789", "B788", "A359", "B744", "A388")

# 大陆常见主力航司，用来给"该机场池里没写过"的航司补位（最终还要过"有涂装"这一关）
CN_MAJOR = ("CCA", "CSN", "CES", "CHH", "CSC", "CSZ", "CDG", "CQH", "DKH", "CDC",
            "CGH", "CBJ", "OKA", "GCR", "LKE", "UEA", "TBA", "CHB", "KNA",
            "JYH", "CYN", "HXA", "FZA", "CXA")


def airline_type_map(index):
    """航司 -> 该航司在本机 CSL 里真实有涂装（且 obj 齐全）的机型集合。"""
    m = {}
    for e in index.entries:
        if e.airline and e.type_code and e.objs:
            m.setdefault(e.airline, set()).add(e.type_code)
    return {k: sorted(v) for k, v in m.items()}


def airline_type_map_from_pools(out_dir):
    """从已有的 flight_pools/*.json 反推「航司 -> 机型」素材。

    为什么要这一步：补池的前提是"这家航司真有这个机型的涂装"，而现成池子里的
    组合当初已经用 tools/check_pool_match.py 核对过（全是精确匹配，0 降级 0 缺失）。
    所以拿它当素材重新生成，就不必去扫 X-Plane 安装目录，换机器也能跑。
    """
    m = {}
    try:
        names = sorted(fn for fn in os.listdir(out_dir) if fn.endswith(".json"))
    except OSError:
        return {}
    for fn in names:
        try:
            with open(os.path.join(out_dir, fn), "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        for fl in data.get("flights") or []:
            a = cslmod.normalize_airline(fl.get("airline_icao") or "")
            t = str(fl.get("ac_type") or "").upper()
            if a and t:
                m.setdefault(a, set()).add(t)
    return {k: sorted(v) for k, v in m.items()}


def _pick_type(types, rnd):
    """优先挑常见窄体，挑不到就用该航司任一款；保证一定命中真实涂装。"""
    cand = [t for t in TYPE_PREF if t in types]
    return rnd.choice(cand if cand else list(types))


def topup_rows(icao, rows, amap, target=TARGET_PER_POOL):
    """把某个机场池补到 target 条，返回新的行列表（原有的行原样保留）。

    分两阶段：先把「地面」补够 GATE_MIN_PER_POOL 架（不然进游戏看不出机场有飞机），
    再按状态配比补到 target。地面航班的坐标随后会被 assign_gates 换成真实机位。
    """
    rnd = random.Random(sum(ord(c) for c in icao) * 7919)
    out = list(rows)
    used = {r[0] for r in out}
    counter = {}

    # 候选航司 = 该池里已经写过的（说明这家真飞这里）+ 大陆主力航司，再按"有涂装"过滤
    wanted = []
    for r in rows:
        if r[1] not in wanted:
            wanted.append(r[1])
    for a in CN_MAJOR:
        if a not in wanted:
            wanted.append(a)
    airlines = [a for a in wanted if amap.get(a)]
    if not airlines:
        return out

    guard = [0]

    def make(state):
        """造一条航班；呼号重复就放弃这一条，交给外层循环再试。"""
        guard[0] += 1
        if guard[0] > 6000:
            return
        airline = rnd.choice(airlines)
        ac = _pick_type(amap[airline], rnd)
        n = counter.get(airline, rnd.randint(100, 400)) + rnd.randint(9, 41)
        counter[airline] = n
        callsign = "%s%04d" % (airline, n % 10000)
        if callsign in used:
            return
        used.add(callsign)

        bearing = round(rnd.uniform(0, 360), 0)
        if state == "approach":
            dist, agl, h0, h1 = rnd.uniform(6.0, 13.0), rnd.uniform(2200, 5200), 0, 24
        elif state == "departure":
            dist, agl, h0, h1 = rnd.uniform(2.0, 5.5), rnd.uniform(1500, 4200), 0, 24
        elif state == "gate":
            # 停机位上的飞机是停着的：时段给全天，否则 23 点后机坪整片空掉
            dist, agl, h0, h1 = rnd.uniform(0.25, 0.8), 0.0, 0, 24
        else:
            dist, agl, h0, h1 = rnd.uniform(9.0, 15.0), rnd.uniform(18000, 24000), 0, 24
        out.append((callsign, airline, ac, state, h0, h1,
                    bearing, round(dist, 1), float(round(agl, -2))))

    # 阶段 1：地面先补够（机位由 assign_gates 决定，这里的 dist/方位只是占位）
    while sum(1 for r in out if r[3] == "gate") < GATE_MIN_PER_POOL and guard[0] < 6000:
        make("gate")

    # 阶段 2：按配比补到目标条数
    states = []
    for name, weight in (("approach", 38), ("departure", 26), ("gate", 12), ("overfly", 24)):
        states.extend([name] * weight)
    while len(out) < target and guard[0] < 6000:
        make(rnd.choice(states))
    return out


def load_gates():
    """读 apt.dat 抽出来的真实机位（tools/extract_gates.py 生成）。"""
    try:
        with open(GATES_JSON, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def assign_gates(icao, rows, gates_by_icao):
    """把该池所有地面航班的坐标换成 apt.dat 里的真实机位（均匀抽样，避免挤在一个指廊）。"""
    gates = (gates_by_icao.get(icao) or {}).get("gates") or []
    ref = ap.AIRPORTS.get(icao)
    if not gates or not ref:
        return rows
    ref_lat, ref_lon = ref[2], ref[3]
    n = len(gates)
    step = max(1, n // max(1, GATE_MIN_PER_POOL))
    out = []
    idx = 0
    for r in rows:
        if r[3] != "gate":
            out.append(r)
            continue
        g = gates[(idx * step) % n]
        idx += 1
        bearing = ap.bearing_deg(ref_lat, ref_lon, g["lat"], g["lon"])
        dist = ap.haversine_nm(ref_lat, ref_lon, g["lat"], g["lon"])
        # 第 10 个字段 = 机位朝向（build_flight 用它做机头方向）
        out.append((r[0], r[1], r[2], "gate", r[4], r[5],
                    round(bearing, 2), round(dist, 3), 0.0, float(g.get("heading") or 0.0)))
    return out


STAMP = "%s 重生成（含起讫），可自由修改" % time.strftime("%Y-%m-%d")


# --------------------------------------------------------------- 按跑道摆位
RUNWAYS_JSON = os.path.join(PLUGIN, "data", "runways.json")
GLIDE_FT_PER_NM = 6076.0 * math.tan(math.radians(3.0))    # ≈318.3，和 circuit.py 同一个数
# 队头 3 NM、之后每架 5 NM：3 NM 上已经有飞机在接地前很正常，而从 5 NM 起摆会让
# "距机场参考点 ≤20 NM"的那一架少掉一条（[range] hard_cut_nm = 20 按参考点算）。
APPROACH_MIN_NM, APPROACH_MAX_NM = 3.0, 58.0
APPROACH_SEP_NM = 5.0        # 同一条五边上前后两架的间隔（真机进近 3~5 NM，用户改成 5）


def load_runways():
    try:
        with open(RUNWAYS_JSON, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def primary_end(block):
    """主用端：最长那条跑道的"编号小的那头"（静风时真机也用它）。"""
    best = None
    for rwy in (block.get("runways") or []):
        ends = [e for e in (rwy.get("ends") or []) if e.get("lat") is not None]
        if not ends:
            continue
        length = float(rwy.get("length_m") or 0.0)
        if best is None or length > best[0]:
            best = (length, rwy, ends)
    if not best:
        return None
    ends = sorted(best[2], key=lambda e: float(e.get("hdg") or 0.0) % 360.0)
    return best[1], ends[0]


def align_approach_runway(flights, icao, runways_all):
    """把进近航班摆到跑道延长线上，高度正好落在 3° 剖面上。

    池里以前是"机场中心 + 随机方位 + 随机高度"：进近机常常横着偏出五边四五海里，
    高度又高出剖面一大截（6 NM 上 6800 ft，等于 13° 下滑角）。真机就是这么坏掉的：
    飞机只能先以 2500 ft/min 俯冲，再横着掠过机场、飞到 11 NM 外的五边入口补位，
    掉头时横向收不回来又被踢回"重进近"，绕着机场一圈一圈转，六七分钟也落不下来。

    现在改成：沿五边延长线、从 5 NM 起每 5 NM 一架，alt_agl = 距离 × 318 ft——飞机本身
    就长在 3° 剖面上，进近段只剩一条直线下滑。运行时真落地那架由起降循环按当时的
    风向重新摆到当端五边上（见 traffic._maybe_runway_cycle）。
    """
    block = runways_all.get(icao) or {}
    pr = primary_end(block)
    ref = ap.AIRPORTS.get(icao)
    if not pr or not ref:
        return flights
    _rwy, end = pr
    try:
        thr = (float(end["lat"]), float(end["lon"]))
        hdg = float(end.get("hdg") or 0.0)
        ref_pt = (float(ref[2]), float(ref[3]))
    except (KeyError, TypeError, ValueError):
        return flights
    app = [f for f in flights
           if str(f.get("state") or "").lower() == "approach"]
    if not app:
        return flights
    # 沿五边**按 5 NM 间隔**排开。以前是 6~14 NM 等分，10 架时间距只有 0.9 NM——
    # 同一跑道、同一条 3° 剖面上三四架挤成一串，高度只差两三百英尺，看着就是
    # "几架飞机贴在一起同时进近"，实在离谱。现在从 5 NM 起每 5 NM 一架，
    # 5 NM 在 3° 剖面上正好差 1 591 ft，前后有真间隔。
    # （5 NM 是用户实测"3 海里不够"之后定的；最远那架可能铺到 30 NM 开外，超出
    #   `[range] hard_cut_nm`（20 NM）的几条只是池里的备选，不会被选中。）
    app.sort(key=lambda x: str(x.get("callsign") or ""))
    n = len(app)
    for i, f in enumerate(app):
        if n == 1:
            d = APPROACH_MIN_NM + APPROACH_SEP_NM
        else:
            d = APPROACH_MIN_NM + APPROACH_SEP_NM * i
        lat, lon = ap.offset_position(thr[0], thr[1], (hdg + 180.0) % 360.0, d)
        f["bearing"] = ap.bearing_deg(ref_pt[0], ref_pt[1], lat, lon)
        f["dist_nm"] = ap.haversine_nm(ref_pt[0], ref_pt[1], lat, lon)
        # 坐标本身也要写进池：以前只写方位/距离，lat/lon 留着 0.0/0.0
        # （编辑器、地图标签、任何直接读池坐标的地方都会跑到几内亚湾去）。
        f["lat"], f["lon"] = lat, lon
        f["alt_agl_ft"] = round(d * GLIDE_FT_PER_NM / 100.0) * 100.0
        f["alt_ft"] = f["alt_agl_ft"]
        f["heading"] = hdg
    return flights


def main():
    out_dir = os.path.join(PLUGIN, "flight_pools")
    data_dir = os.path.join(PLUGIN, "data")
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(data_dir, exist_ok=True)

    # 素材（「航司 -> 真有涂装的机型」）：默认从旧池反推，不碰 X-Plane 安装目录；
    # 显式给 --xp 才去现扫本机 CSL。两条路至少有一条能拿到素材，池子才补得满高档位。
    args = sys.argv[1:]
    xp_root = ""
    if "--xp" in args and args.index("--xp") + 1 < len(args):
        xp_root = args[args.index("--xp") + 1]
    index, amap, src = None, {}, ""
    if xp_root:
        csl_dirs = [os.path.join(xp_root, d) for d in CSL_RELDIRS]
        try:
            index = cslmod.scan_csl(csl_dirs, log=lambda *a, **k: None)
            amap = airline_type_map(index)
            src = "本机 CSL（%s）" % xp_root
        except Exception as exc:
            print("警告：扫描 CSL 失败（%s），改用旧池素材" % exc)
    if not amap:
        amap = airline_type_map_from_pools(out_dir)
        src = "旧池 flight_pools/*.json"
    if amap:
        extra = "，%d 机型有涂装" % len(index.by_type) if index else ""
        print("素材：%s —— %d 家航司可补位%s，按此把每个池补到 %d 条"
              % (src, len(amap), extra, TARGET_PER_POOL))
    else:
        print("警告：既没有旧池也没有 CSL 素材，只输出骨架航班")
        print("      可能的话给个路径：python tools/seed_pools.py --xp \"D:\\...\\X-Plane 12\"")
    print()

    total = 0
    runways_all = load_runways()
    if not runways_all:
        print("警告：没读到 data/runways.json，进近航班只能留在原来的随机方位")
        print("      先跑 python tools/extract_runways.py 生成它")
    gates_data = load_gates()
    if gates_data:
        print("真实机位：%d 个机场、%d 个机位（来自 apt.dat）"
              % (len(gates_data), sum(len(v.get("gates") or []) for v in gates_data.values())))
    else:
        print("警告：没读到 data/gates.json，地面航班会退化成绕机场随机摆位")
        print("      先跑 python tools/extract_gates.py 生成它")
    print()

    for icao, rows in POOLS.items():
        name = ap.AIRPORTS.get(icao, (icao, "", 0, 0, 0))[0]
        skeleton = len(rows)
        rows = topup_rows(icao, rows, amap) if amap else list(rows)
        rows = assign_gates(icao, rows, gates_data)
        built = align_approach_runway([build_flight(r, icao) for r in rows], icao, runways_all)
        flights = stamp_routes(built, icao)
        pool = {
            "airport_icao": icao,
            "airport_name": name,
            "updated": STAMP,
            "flights": flights,
        }
        path = os.path.join(out_dir, "%s.json" % icao)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(pool, f, ensure_ascii=False, indent=2)
            f.write("\n")
        total += len(pool["flights"])
        n_gate = sum(1 for f in pool["flights"] if f.get("state") == "gate")
        n_route = sum(1 for f in pool["flights"] if f.get("dep_icao") and f.get("arr_icao"))
        n_arr = len({f["arr_icao"] for f in pool["flights"] if f.get("arr_icao")})
        print("  %s %-8s %2d 条（手写 %2d + 补齐 %2d，其中地面 %2d 架，"
              "带起讫 %2d 条/去往 %2d 个机场）"
              % (icao, name, len(pool["flights"]), skeleton,
                 len(pool["flights"]) - skeleton, n_gate, n_route, n_arr))

    # 保底池跟着"当前所在机场"走，生成时并不知道是哪座机场，所以起讫留空，
    # 由运行时的 route_for()（auto_for_legacy）按呼号现派生。
    fb = {
        "airport_icao": "*",
        "airport_name": "全局保底池（跟随当前机场）",
        "updated": STAMP,
        "flights": [build_flight(r, "*") for r in FALLBACK],
    }
    with open(os.path.join(out_dir, "fallback_pool.json"), "w", encoding="utf-8") as f:
        json.dump(fb, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("  *  保底池  %2d 条" % len(fb["flights"]))

    airports_json = {
        icao: {
            "name": item[0],
            "city": item[1],
            "lat": item[2],
            "lon": item[3],
            "elev_ft": item[4],
        }
        for icao, item in ap.AIRPORTS.items()
    }
    with open(os.path.join(data_dir, "airport_list.json"), "w", encoding="utf-8") as f:
        json.dump(airports_json, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print("\n合计 %d 个机场池 + 保底池，共 %d 条航班" % (len(POOLS), total + len(FALLBACK)))
    print("输出目录: %s" % out_dir)


if __name__ == "__main__":
    main()
