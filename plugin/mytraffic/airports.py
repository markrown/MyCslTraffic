# -*- coding: utf-8 -*-
"""机场参考数据（大陆主流机场）。

用途：
1. 插件侧：把玩家经纬度换算成"当前在哪个机场"，用来挑航班池、算相对位置；
2. 编辑器侧：新建航班池时自动带出机场基准坐标与标高，用"方位+距离+离地高度"快速摆飞机。

坐标是机场参考点（跑道中心附近），标高取机场标高近似值，保留 3 位小数/整数英尺。
需要更高精度就在 plugin/data/airports.json 覆盖，例如：
{"ZUUU": {"lat": 30.5785, "lon": 103.9471, "elev_ft": 1625}}
"""
from __future__ import annotations

import json
import math
import os

# ICAO: (中文名, 城市, lat, lon, 标高英尺)
AIRPORTS = {
    # ---------------- 华北
    "ZBAA": ("北京首都", "北京", 40.080, 116.585, 116),
    "ZBAD": ("北京大兴", "北京", 39.510, 116.411, 82),
    "ZBTJ": ("天津滨海", "天津", 39.124, 117.346, 10),
    "ZBSJ": ("石家庄正定", "石家庄", 38.281, 114.696, 233),
    "ZBYN": ("太原武宿", "太原", 37.747, 112.628, 2571),
    "ZBHH": ("呼和浩特白塔", "呼和浩特", 40.851, 111.824, 3556),
    "ZLIC": ("银川河东", "银川", 38.322, 106.393, 3740),
    # ---------------- 华东
    "ZSPD": ("上海浦东", "上海", 31.143, 121.805, 13),
    "ZSSS": ("上海虹桥", "上海", 31.198, 121.336, 10),
    "ZSHC": ("杭州萧山", "杭州", 30.230, 120.434, 23),
    "ZSNJ": ("南京禄口", "南京", 31.742, 118.862, 49),
    "ZSOF": ("合肥新桥", "合肥", 31.780, 116.977, 217),
    "ZSNB": ("宁波栎社", "宁波", 29.827, 121.462, 13),
    "ZSWZ": ("温州龙湾", "温州", 27.912, 120.852, 56),
    "ZSWX": ("无锡硕放", "无锡", 31.494, 120.429, 16),
    "ZSQD": ("青岛胶东", "青岛", 36.361, 120.089, 33),
    "ZSJN": ("济南遥墙", "济南", 36.857, 117.216, 76),
    "ZSYT": ("烟台蓬莱", "烟台", 37.657, 120.978, 154),
    "ZSCN": ("南昌昌北", "南昌", 28.865, 115.900, 155),
    "ZSAM": ("厦门高崎", "厦门", 24.544, 118.128, 59),
    "ZSFZ": ("福州长乐", "福州", 25.935, 119.663, 46),
    # ---------------- 华南
    "ZGGG": ("广州白云", "广州", 23.392, 113.299, 50),
    "ZGSZ": ("深圳宝安", "深圳", 22.639, 113.811, 13),
    "ZGSD": ("珠海金湾", "珠海", 22.006, 113.376, 30),
    "ZGNN": ("南宁吴圩", "南宁", 22.608, 108.172, 421),
    "ZGKL": ("桂林两江", "桂林", 25.218, 110.039, 570),
    "ZGOW": ("揭阳潮汕", "揭阳", 23.552, 116.503, 85),
    "ZGHA": ("长沙黄花", "长沙", 28.189, 113.220, 217),
    "ZJSY": ("三亚凤凰", "三亚", 18.303, 109.412, 92),
    "ZJHK": ("海口美兰", "海口", 19.935, 110.459, 75),
    # ---------------- 华中
    "ZHHH": ("武汉天河", "武汉", 30.784, 114.208, 113),
    "ZHCC": ("郑州新郑", "郑州", 34.520, 113.841, 495),
    "ZHYC": ("宜昌三峡", "宜昌", 30.556, 111.480, 700),
    # ---------------- 西南
    "ZUUU": ("成都双流", "成都", 30.578, 103.947, 1625),
    "ZUTF": ("成都天府", "成都", 30.312, 104.441, 1476),
    "ZUCK": ("重庆江北", "重庆", 29.719, 106.642, 1365),
    "ZPPP": ("昆明长水", "昆明", 25.102, 102.929, 6903),
    "ZPLJ": ("丽江三义", "丽江", 26.680, 100.245, 7310),
    "ZPDL": ("大理荒草坝", "大理", 25.649, 100.319, 7050),
    "ZPJH": ("西双版纳嘎洒", "西双版纳", 21.974, 100.760, 1815),
    "ZUGY": ("贵阳龙洞堡", "贵阳", 26.538, 106.801, 3739),
    "ZUMY": ("绵阳南郊", "绵阳", 31.428, 104.741, 1710),
    "ZUNC": ("南充高坪", "南充", 30.795, 106.163, 1080),
    "ZULZ": ("泸州云龙", "泸州", 28.850, 105.393, 800),
    "ZUJZ": ("九寨黄龙", "九寨沟", 32.733, 103.683, 11000),
    "ZULS": ("拉萨贡嘎", "拉萨", 29.298, 90.912, 11713),
    # ---------------- 西北
    "ZLXY": ("西安咸阳", "西安", 34.447, 108.752, 1572),
    "ZLLL": ("兰州中川", "兰州", 36.515, 103.620, 6388),
    "ZLXN": ("西宁曹家堡", "西宁", 36.528, 102.043, 7119),
    "ZWWW": ("乌鲁木齐地窝堡", "乌鲁木齐", 43.907, 87.474, 2125),
    # ---------------- 东北
    "ZYTX": ("沈阳桃仙", "沈阳", 41.640, 123.484, 214),
    "ZYTL": ("大连周水子", "大连", 38.966, 121.539, 107),
    "ZYCC": ("长春龙嘉", "长春", 43.996, 125.685, 706),
    "ZYHB": ("哈尔滨太平", "哈尔滨", 45.623, 126.250, 457),
}

_EARTH_R_NM = 3440.065


def haversine_nm(lat1, lon1, lat2, lon2):
    """两点大圆距离（海里）。"""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * _EARTH_R_NM * math.asin(min(1.0, math.sqrt(a)))


def bearing_deg(lat1, lon1, lat2, lon2):
    """从点 1 看点 2 的方位角（0=北，顺时针）。"""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def offset_position(lat, lon, bearing, dist_nm):
    """从给定点按方位角、距离推算新坐标。"""
    d = dist_nm / _EARTH_R_NM
    brg = math.radians(bearing)
    p1, l1 = math.radians(lat), math.radians(lon)
    p2 = math.asin(math.sin(p1) * math.cos(d) + math.cos(p1) * math.sin(d) * math.cos(brg))
    l2 = l1 + math.atan2(math.sin(brg) * math.sin(d) * math.cos(p1),
                         math.cos(d) - math.sin(p1) * math.sin(p2))
    lon_out = (math.degrees(l2) + 540.0) % 360.0 - 180.0
    return math.degrees(p2), lon_out


def load_airports(override_json=None):
    """返回 {ICAO: (名称, 城市, lat, lon, 标高ft)}；override_json 存在则覆盖。"""
    table = dict(AIRPORTS)
    if override_json and os.path.isfile(override_json):
        try:
            with open(override_json, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            for icao, patch in (data or {}).items():
                key = icao.upper()
                base = list(table.get(key, (key, "", 0.0, 0.0, 0)))
                if isinstance(patch, dict):
                    for idx, field in ((2, "lat"), (3, "lon"), (4, "elev_ft")):
                        if field in patch:
                            base[idx] = float(patch[field])
                table[key] = tuple(base)
        except Exception:
            pass
    return table


def airport_elev(icao, table=None):
    """机场标高（英尺）；查不到返回 0。"""
    item = (table or AIRPORTS).get((icao or "").upper())
    if not item:
        return 0.0
    return float(item[4]) if len(item) > 4 else 0.0


def nearest_airport(lat, lon, table=None, max_nm=60.0):
    """离给定坐标最近的机场，返回 (icao or None, 距离 nm)。"""
    table = table or AIRPORTS
    best, best_d = None, 1e9
    for icao, item in table.items():
        d = haversine_nm(lat, lon, item[2], item[3])
        if d < best_d:
            best, best_d = icao, d
    if best_d > max_nm:
        return None, best_d
    return best, best_d


def find_by_prefix(prefix):
    """编辑器用：按 ICAO / 中文名 / 城市模糊查机场。"""
    p = (prefix or "").strip()
    if not p:
        return []
    hits = []
    for icao, item in AIRPORTS.items():
        if p.upper() in icao or p in item[0] or p in item[1]:
            hits.append((icao, item[0], item[1]))
    return hits
