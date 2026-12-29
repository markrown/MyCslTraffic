# -*- coding: utf-8 -*-
"""起降几何：把 apt.dat 里的一条跑道变成"能看见起降"的进近剖面和离场线。

这里只有纯数学和纯几何，不碰 X-Plane，也不碰航班选择，所以
``tools/check_circuit.py`` 可以离线把一整趟"进近 → 接地 → 滑跑 → 脱离 → 滑入机位"
和"推出 → 对正 → 抬轮 → 爬升 → 40 nm 消失"跑完，不需要开游戏。

约定：
- 水平距离一律 **海里 (nm)**，高度一律 **英尺 (ft)**，速度 **节 (kt)**。
- "跑道端"（end）是 apt.dat 里那个带经纬度的入口点，``hdg`` 是从这个入口
  沿跑道往另一头走的方位。落地就在这个点上接地，起飞也从这里开始滑跑。
- 3° 下滑：6076 ft/nm × tan(3°) ≈ 318 ft/nm，这是真实 ILS 的标准梯度，
  不是拍脑袋的常数。
"""
from __future__ import annotations

import math

from . import airports as ap

NM_TO_M = 1852.0
GLIDE_ANGLE_DEG = 3.0
GLIDE_FT_PER_NM = 6076.0 * math.tan(math.radians(GLIDE_ANGLE_DEG))   # ≈ 318.3
FAF_NM = 8.0             # 五边入口：跑道头外 8 nm（正好是 3° 下滑 2500 ft 的位置）
TOUCHDOWN_NM = 0.12      # 接地点：入口内约 220 m（大机场的瞄准点区）
DESPAWN_NM = 40.0        # 离机场 40 nm 就销毁（用户定的边界）
ROTATE_KT = 145.0        # 抬轮速度
ROLLOUT_END_KT = 28.0    # 滑跑到这个速度就转脱离
TAKEOFF_RUN_M = 700.0    # 至少滑跑这么远才允许抬轮
CENTER_TOL_DEG = 25.0    # 机头与跑道方位差小于这个值才算"对正"


def norm360(v):
    """把任意角度归一化到 [0, 360)。"""
    return float(v) % 360.0


def turn_step(cur, want, step):
    """朝 want 转不超过 step 度，返回新角度（不会转过头）。"""
    diff = ((float(want) - float(cur) + 540.0) % 360.0) - 180.0
    step = abs(float(step))
    if diff > step:
        diff = step
    elif diff < -step:
        diff = -step
    return norm360(float(cur) + diff)


def angle_diff(a, b):
    """a 到 b 的最短夹角，带符号，范围 (-180, 180]。"""
    return ((float(b) - float(a) + 540.0) % 360.0) - 180.0


def glide_alt_ft(field_ft, dist_nm):
    """距跑道头 dist_nm 时，3° 下滑应该在的高度（MSL ft）。跑道头上就是场高。"""
    d = max(0.0, float(dist_nm))
    return float(field_ft) + d * GLIDE_FT_PER_NM


def approach_alt_ft(field_ft, dist_nm, cap_ft=None):
    """进近剖面：3° 下滑，但不高于 cap_ft（池里给的进场高度）。"""
    a = glide_alt_ft(field_ft, dist_nm)
    if cap_ft is not None:
        a = min(a, float(cap_ft))
    return a


def advance(lat, lon, hdg, speed_kt, dt):
    """沿机头方向按 speed_kt 飞 dt 秒，返回 (新纬度, 新经度, 走了多少 nm)。"""
    dist_nm = max(0.0, float(speed_kt)) * max(0.0, float(dt)) / 3600.0
    if dist_nm <= 0.0:
        return float(lat), float(lon), 0.0
    nlat, nlon = ap.offset_position(float(lat), float(lon), float(hdg), dist_nm)
    return nlat, nlon, dist_nm


def end_score(end, wind_dir_deg):
    """逆风分量：cos(风来向 − 跑道方位)。1 = 正对着吹，最合适。"""
    return math.cos(math.radians(float(wind_dir_deg) - float(end.get("hdg") or 0.0)))


def pick_end(block, wind_dir_deg=0.0, wind_kts=0.0):
    """按实时风挑一个跑道端，返回 (rwy, end, how)。

    规则和时刻表（``schedule.pick_runways``）保持一致：有风就取逆风分量最大的端，
    静风就取第一条跑道的第一端（``runways.json`` 已按长度降序）。
    进近和离场共用同一个端——单跑道运行时本来就是同一条，也省掉了"两条跑道并行
    起降"这种容易撞车的排班。
    """
    rwys = (block or {}).get("runways") or []
    if not rwys:
        return None, None, "该机场没有跑道数据"
    if float(wind_kts or 0.0) >= 3.0:
        best = None
        for r in rwys:
            for e in (r.get("ends") or []):
                s = end_score(e, wind_dir_deg)
                if best is None or s > best[0]:
                    best = (s, r, e)
        if best:
            return best[1], best[2], "逆风分量 %.2f" % best[0]
    r = rwys[0]
    ends = r.get("ends") or []
    if not ends:
        return None, None, "跑道端数据不可用"
    return r, ends[0], "静风，按最长跑道"


def runway_geom(rwy, end):
    """把 (跑道, 端) 整理成状态机要用的几何字典。

    字段：
    - ``name``   端名（02R）
    - ``thr``    入口点 (lat, lon)，落地就在这里接地、起飞也从这里开始
    - ``hdg``    沿跑道前进的方位
    - ``far``    另一头 (lat, lon)，用来算滑跑长度
    - ``len_m``  跑道长度
    """
    if not rwy or not end:
        return None
    thr = (float(end["lat"]), float(end["lon"]))
    hdg = float(end.get("hdg") or 0.0)
    len_m = float(rwy.get("length_m") or 0.0)
    if len_m <= 0.0:
        # 数据里没有长度就按两头距离补，绝不假设一个 3000 m
        others = [e for e in (rwy.get("ends") or []) if e is not end]
        if others:
            len_m = ap.haversine_nm(thr[0], thr[1],
                                    float(others[0]["lat"]), float(others[0]["lon"])) * NM_TO_M
    far = ap.offset_position(thr[0], thr[1], hdg, max(1.0, len_m) / NM_TO_M)
    return {"name": end.get("name") or "?", "thr": thr, "hdg": hdg,
            "far": (far[0], far[1]), "len_m": len_m}


def faf_point(geom, faf_nm=FAF_NM):
    """五边入口：跑道头往反方向 faf_nm 的那个点。"""
    return ap.offset_position(geom["thr"][0], geom["thr"][1],
                              norm360(geom["hdg"] + 180.0), float(faf_nm))


def on_centerline(geom, dist_nm):
    """五边中心线上、距跑道头 dist_nm 的点（dist_nm 可以是负数 = 已过跑道头）。"""
    return ap.offset_position(geom["thr"][0], geom["thr"][1],
                              norm360(geom["hdg"] + 180.0), float(dist_nm))


def dist_to_thr(geom, lat, lon):
    """当前点到跑道头的直线距离（nm）。"""
    return ap.haversine_nm(float(lat), float(lon), geom["thr"][0], geom["thr"][1])


def lateral_nm(geom, lat, lon):
    """当前点相对五边中心线的横向偏差（nm，右正左负），只用来诊断/降落判定。"""
    d = dist_to_thr(geom, lat, lon)
    brg = ap.bearing_deg(geom["thr"][0], geom["thr"][1], float(lat), float(lon))
    off = angle_diff(norm360(geom["hdg"] + 180.0), brg)
    return d * math.sin(math.radians(off))


def lineup_ok(geom, heading):
    """机头是否已经对正跑道（±CENTER_TOL_DEG）。"""
    return abs(angle_diff(geom["hdg"], heading)) <= CENTER_TOL_DEG


def beyond_edge(lat, lon, ref_lat, ref_lon, edge_nm=DESPAWN_NM):
    """离机场参考点是否已经超过销毁边界。"""
    return ap.haversine_nm(float(lat), float(lon), float(ref_lat), float(ref_lon)) >= float(edge_nm)


def vacate_node(taxiways, icao, lat, lon, hdg, max_m=700.0):
    """滑跑后找脱离口：优先机头前方扇形里最近的滑行节点。

    返回 (节点下标, 距该节点多少米) 或 (None, None)。
    """
    try:
        found = taxiways.nearest_node(icao, lat, lon, prefer_dir=hdg)
    except Exception:
        return None, None
    if not found:
        return None, None
    d, idx = found[0], found[1]
    if d > float(max_m):
        return None, None
    return idx, float(d)
