# -*- coding: utf-8 -*-
"""起降几何：把 apt.dat 里的一条跑道变成"能看见起降"的进近剖面和离场线。

这里只有纯数学和纯几何，不碰 X-Plane，也不碰航班选择，所以
``tools/check_circuit.py`` 可以离线把一整趟"进近 → 接地 → 滑跑 → 脱离 → 滑入机位"
和"推出 → 对正 → 抬轮 → 爬升 → 40 nm 消失"跑完，不需要开游戏。

约定：
- 水平距离一律 **海里 (nm)**，高度一律 **英尺 (ft)**，速度 **节 (kt)**。
- "跑道端"（end）是 apt.dat 里那个带经纬度的入口点，``hdg`` 是从这个入口
  沿跑道往另一头走的方位。落地在入口内 ``TOUCHDOWN_NM`` 的瞄准点接地，
  起飞从入口开始滑跑。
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
TOUCHDOWN_NM = 0.12      # 接地点：入口内约 222 m（大机场的瞄准点区）
# 3° 线穿过入口内接地点时，在跑道入口上空的高度：0.12 nm × 318 ft/nm ≈ 38 ft。
# 这是标准的下滑剖面高度，不能再从整条剖面上减掉——减掉就等于让飞机在入口外
# 提前压到道面，看着就是"还没到跑道就落地"。
THR_CROSS_FT = TOUCHDOWN_NM * GLIDE_FT_PER_NM
DESPAWN_NM = 40.0        # 离机场 40 nm 就销毁（用户定的边界）
ROTATE_KT = 145.0        # 抬轮速度
ROLLOUT_END_KT = 28.0    # 兜底：速度掉到这个值还没挑到脱离口，就按老办法找最近的口
# "尽量早脱离跑道"这套参数：以前是"138 kt 一路按 2.4 kt/s 减到 28 kt 再找最近的出口"，
# 138→28 要滑将近 2 km，等于每架都滑到跑道中后段才出去，跑道白占一分多钟，
# 后面进近的飞机只能干等（5 NM 间隔落地间隔能到两分半也是被这个拖的）。
# 现在改成"按刹车距离反推、取前方第一个够得着的口"，和真机选脱离道口一个逻辑。
EXIT_KT = 30.0           # 浅角标线（快速脱离道）上的速度（真机从跑道拐出来的量级）
EXIT_SLOW_KT = 15.0      # 直角标线上只能慢慢转：真机 90° 联络道是 10~15 kt 出去的
VACATE_TURN_DPS = 25.0   # 脱离段转向角速度（滑行段是 25°/s，这里用同一档，转弯半径才小）
ROLLOUT_DECEL_KT_S = 2.4  # 还没挑到口时的常规减速率
EXIT_COAST_KT_S = 1.6    # 口还远、只需轻刹车时的最小减速率（别让飞机一直 138 kt 飘着）
EXIT_BRAKE_KT_S = 4.2    # 为了赶上更早的口允许的最大减速率（≈2.16 m/s²，自动刹车 MED）
EXIT_TURN_DEG = 55.0     # 只把机头前方这个扇形里的滑行节点当"脱离口"
EXIT_LATERAL_MIN_M = 40.0   # 脱离口必须偏出跑道中线这么远（机场滑行道数据里有跑道上的节点）
EXIT_LATERAL_MAX_M = 220.0  # 也不能偏到第二条平行滑行道上去：真机上出现"横穿草坪 297 m"就是这条太松
EXIT_LINK_NEAR_M = 12.0     # 出口连线必须在跑道中线上有落脚点（离中线 ≤ 12 m 的节点，见 attached_to_runway）
EXIT_SEARCH_M = 2800.0   # 脱离口最远看这么远（沿标线脱离时，可用的口可能在中后段）
EXIT_REACH_M = 6.0       # 离节点这么近就算到口
EXIT_SWEEP_BACK_M = 5.0  # 标线"外端比中线锚点更靠后"超过这个值就算反方向标线（不能用来脱离）
VACATE_DECEL_KT_S = 6.0  # 脱离段减速：30 kt → 12 kt 用 4.5 秒，贴着标线走又不会甩太开
TAKEOFF_RUN_M = 700.0    # 至少滑跑这么远才允许抬轮
CENTER_TOL_DEG = 25.0    # 机头与跑道方位差小于这个值才算"对正"
# 平行双跑道分开运行：起飞单独用第二条跑道，落地仍走主用跑道。
# 为什么长度设 2000 m：短于这个数连窄体机满载起飞都不够，不能拿它分流。
# 为什么间距上限取 2800 m：成对平行跑道最远实测约 2.7 km（ZLXY 05R/05L），
# 再远就是另一组独立跑道，混用会和池里沿主跑道铺的五边几何打架。
DEP_RUNWAY_MIN_M = 2000.0
DEP_PARALLEL_MIN_M = 300.0
DEP_PARALLEL_MAX_M = 2800.0
DEP_PARALLEL_HDG_DEG = 10.0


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
    """进近剖面：3° 线在入口内 ``TOUCHDOWN_NM`` 处与道面相交，但不高于 cap_ft。

    ``dist_nm`` 是五边一侧距跑道头的距离：正值=还没到入口，负值=已过入口
    （在跑道上）。所以入口上空还留 ``THR_CROSS_FT``（约 38 ft），到接地点
    正好是场高，既不会提前触地，也不会在入口前被压到道面以下。
    """
    d = max(0.0, float(dist_nm) + TOUCHDOWN_NM)
    a = glide_alt_ft(field_ft, d)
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


def primary_runway(block):
    """主用跑道：最长的那条跑道，返回 (rwy, 默认使用的那一端)。

    规则和 `tools/seed_pools.py` 的 `primary_end()` **逐字一致**（最长跑道 + 航向落在
    000~180 的那一端，一般就是编号小的那端；ZBAA 01/19 因航向数据是 353/173，取到 19，
    但池里的五边也是按 19 铺的，两边一致才是对的）。必须是同一条，因为池里那些进近
    航迹就是沿这条跑道的延长线铺的（`align_approach_runway`）。
    一条都认不出来时返回 (None, None)。
    """
    best = None
    for r in ((block or {}).get("runways") or []):
        ends = [e for e in (r.get("ends") or []) if e.get("lat") is not None]
        if not ends:
            continue
        length = float(r.get("length_m") or 0.0)
        if best is None or length > best[0]:
            best = (length, r, ends)
    if not best:
        return None, None
    ends = sorted(best[2], key=lambda e: float(e.get("hdg") or 0.0) % 360.0)
    return best[1], ends[0]


def runway_label(rwy):
    """跑道名，写日志用：'02R/20L'。"""
    names = [str(e.get("name") or "?") for e in ((rwy or {}).get("ends") or [])]
    return "/".join(names) if names else "?"


def pick_end(block, wind_dir_deg=0.0, wind_kts=0.0):
    """按实时风挑跑道端，返回 (rwy, end, how)。

    **只在这条主用跑道的两个端之间翻**（02R ↔ 20L），不跨到别的跑道上去：

    - 池里的进近航迹沿主用跑道延长线铺的，运行期一旦挑到另一条平行/斜交跑道上，
      除起降循环接管的那一架，其余背景进近机还挂在原来那条跑道的五边上——
      画面上就是"几架对着另一条跑道下滑"；
    - 起降循环、跑道锁、脱离口、机位冲突都是按一条跑道组织的，换跑道等于换个世界。

    所以风只决定"用这头的哪一端"：逆风分量最大的那端；静风用默认那一端
    （同 `primary_runway`）。进近和离场共用同一个端。
    """
    rwy, low = primary_runway(block)
    if not rwy:
        return None, None, "该机场没有跑道数据"
    ends = [e for e in (rwy.get("ends") or []) if e.get("lat") is not None]
    if not ends:
        return None, None, "跑道端数据不可用"
    if float(wind_kts or 0.0) >= 3.0:
        best = max(ends, key=lambda e: end_score(e, wind_dir_deg))
        return rwy, best, "逆风分量 %.2f（主跑道 %s，换端不换跑道）" % (
            end_score(best, wind_dir_deg), runway_label(rwy))
    return rwy, low, "静风，按最长跑道 %s" % runway_label(rwy)


def runway_candidates(block):
    """列出能拿来起降的跑道：两端数据齐全、长度至少 2000 m。

    为什么把过滤和"端对"放在纯函数里：时刻表和实际交通都要在同一份候选上做判断，
    否则面板写一条、画面上飞另一条，历史上已经因此出过表格和画面不一致的 bug。
    返回 ``[{"rwy": 跑道字典, "length_m": 长度, "ends": [两端原始字典]}]``；
    端字典本身带 name/hdg（也带经纬度，调用方不必再回查原表）。
    """
    out = []
    for r in ((block or {}).get("runways") or []):
        ends = list(r.get("ends") or [])
        if len(ends) < 2:
            continue
        try:
            length = float(r.get("length_m") or 0.0)
        except (TypeError, ValueError):
            continue
        if length < DEP_RUNWAY_MIN_M:
            continue
        complete = True
        for e in ends[:2]:
            if (not e.get("name") or e.get("lat") is None
                    or e.get("lon") is None or e.get("hdg") is None):
                complete = False
                break
        if not complete:
            continue
        out.append({"rwy": r, "length_m": length, "ends": ends[:2]})
    return out


def pick_dep_runway(block, wind_dir_deg, wind_kts, arr_rwy, arr_end):
    """给离场挑"第二条平行跑道"，返回 (rwy, end, how)；没有合格的就返回 (None, None, 原因)。

    为什么落地/进近不能被挪走：池里的进近五边是沿主用跑道（最长那条）铺的，
    所以这里只挑起飞跑道，主跑道和落地端原样保留。
    为什么只认主跑道之后紧邻的次长跑道：runways.json 按长度降序排，主跑道与次长跑道
    就是本任务说的"第二条跑道"；ZUTF 的次长跑道 11/29 与主跑道斜交，虽然表里还有
    更短的 02/20，但它不是本场的第二条跑道，按规定要优雅退回单跑道，而不是硬拉过来。
    端的选择和 pick_end 同口径：逆风优先（风小时沿用默认的低航向端），但必须在
    与落地端相同的航向上，否则起飞方向和五边对不上。
    """
    if not arr_rwy or not arr_end:
        return None, None, "主跑道还没定，不能挑起飞跑道"
    try:
        arr_hdg = float(arr_end.get("hdg"))
    except (TypeError, ValueError):
        return None, None, "主跑道端没有航向数据"
    cands = runway_candidates(block)
    if not cands:
        return None, None, "没有长度够用且两端数据齐全的跑道"
    pos = None
    for i, c in enumerate(cands):
        if c["rwy"] is arr_rwy:
            pos = i
            break
    if pos is None:
        # 调用方可能传进来的是主跑道的拷贝：按两端名字认回同一条
        arr_names = set(str(e.get("name") or "") for e in (arr_rwy.get("ends") or []))
        for i, c in enumerate(cands):
            names = set(str(e.get("name") or "") for e in c["ends"])
            if names == arr_names:
                pos = i
                break
    if pos is None:
        return None, None, "候选里找不到主跑道 %s" % runway_label(arr_rwy)
    if pos + 1 >= len(cands):
        return None, None, "只有主跑道 %s 满足长度要求" % runway_label(arr_rwy)
    cand = cands[pos + 1]
    rwy2 = cand["rwy"]
    matches = []
    for e in cand["ends"]:
        try:
            diff = abs(angle_diff(arr_hdg, float(e.get("hdg") or 0.0)))
        except (TypeError, ValueError):
            continue
        if diff <= DEP_PARALLEL_HDG_DEG:
            matches.append(e)
    if not matches:
        return None, None, "第二条跑道 %s 与主跑道 %s 不同向" % (
            runway_label(rwy2), runway_label(arr_rwy))
    if float(wind_kts or 0.0) >= 3.0:
        end2 = max(matches, key=lambda e: end_score(e, wind_dir_deg))
    else:
        end2 = min(matches, key=lambda e: float(e.get("hdg") or 0.0) % 360.0)
    try:
        dist_m = ap.haversine_nm(float(arr_end["lat"]), float(arr_end["lon"]),
                                 float(end2["lat"]), float(end2["lon"])) * NM_TO_M
        brg = ap.bearing_deg(float(arr_end["lat"]), float(arr_end["lon"]),
                             float(end2["lat"]), float(end2["lon"]))
        sep_m = abs(dist_m * math.sin(math.radians(angle_diff(arr_hdg, brg))))
    except (TypeError, ValueError, KeyError):
        return None, None, "第二条跑道 %s 的端坐标不可用" % runway_label(rwy2)
    if not (DEP_PARALLEL_MIN_M <= sep_m <= DEP_PARALLEL_MAX_M):
        return None, None, "第二条跑道 %s 与主跑道 %s 横向间距 %.0f m 不在 %.0f~%.0f m 内" % (
            runway_label(rwy2), runway_label(arr_rwy), sep_m,
            DEP_PARALLEL_MIN_M, DEP_PARALLEL_MAX_M)
    how = ("平行跑道 %s 与主跑道 %s 同向（航向差 %.1f°、横向间距 %.0f m），"
           "按逆风分量 %.2f 选 %s 端起飞" % (
               runway_label(rwy2), runway_label(arr_rwy),
               abs(angle_diff(arr_hdg, float(end2.get("hdg") or 0.0))),
               sep_m, end_score(end2, wind_dir_deg), str(end2.get("name") or "?")))
    return rwy2, end2, how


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
    """中心线上、距跑道头 dist_nm 的点（正=入口外五边侧，负=已过入口、在跑道上）。"""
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


def along_runway_nm(geom, lat, lon):
    """某点在跑道方向上的带符号坐标（nm）：入口外为负，入口内沿前进方向为正。

    和 ``dist_to_thr`` 的区别：后者只有距离大小，入口内外都是正数，不能用它
    判断"什么时候已经飞进跑道"。接地判定、接地点自检必须用这个带符号坐标，
    否则入口外 222 m 也会被当成入口内 222 m。
    """
    d = dist_to_thr(geom, lat, lon)
    brg = ap.bearing_deg(geom["thr"][0], geom["thr"][1], float(lat), float(lon))
    return d * math.cos(math.radians(angle_diff(geom["hdg"], brg)))


def remaining_to_touchdown_nm(geom, lat, lon):
    """沿跑道方向到入口内接地点的剩余距离（nm）：空中为正、接地为 0、滑跑为负。"""
    return TOUCHDOWN_NM - along_runway_nm(geom, lat, lon)


def lineup_ok(geom, heading):
    """机头是否已经对正跑道（±CENTER_TOL_DEG）。"""
    return abs(angle_diff(geom["hdg"], heading)) <= CENTER_TOL_DEG


def beyond_edge(lat, lon, ref_lat, ref_lon, edge_nm=DESPAWN_NM):
    """离机场参考点是否已经超过销毁边界。"""
    return ap.haversine_nm(float(lat), float(lon), float(ref_lat), float(ref_lon)) >= float(edge_nm)


def track_offset(lat, lon, hdg, plat, plon):
    """某点相对"过当前点、方向 hdg 的那条直线"的纵向距离与带符号横偏（米）。

    和 ``lateral_nm`` 的区别：那个是相对跑道入口算的，这个是相对**飞机自己当时
    在跑道上的位置**算的——飞机在跑道上滑跑时两者等价，但在节点前后判断"这个点
    是不是还贴着中线"时，用飞机位置更直接。
    """
    d_m = ap.haversine_nm(float(lat), float(lon), float(plat), float(plon)) * NM_TO_M
    brg = ap.bearing_deg(float(lat), float(lon), float(plat), float(plon))
    off = math.radians(angle_diff(brg, float(hdg)))
    return d_m * math.cos(off), d_m * math.sin(off)


def attached_to_runway(taxiways, icao, lat, lon, hdg, idx):
    """这个滑行节点是不是"挂在跑道上的出口"，而不是远处那条平行滑行道上的点。

    判据：它有一个**贴着跑道中线**（横偏 ≤ ``EXIT_LINK_NEAR_M``）的邻居——那条边
    就是出口连线。apt.dat 的滑行道网络里，跑道中线上一串节点，每个出口都是
    "中线节点 → 出口外端"的一条边；而第二条平行滑行道上的节点只有同圈层的邻居。

    为什么必须加这条：真机日志 `[CYCLE] CCA4101 挑脱离口：前方 1600 m 有个口
    （横偏 297 m）`，飞机脱离后航向 348° 斜着横穿 297 m 草地去接第二条平行滑行道，
    因为"前方扇形 + 横偏 ≤350 m"这两条同时满足了一个第二圈节点。
    """
    try:
        nbrs = taxiways.neighbors(icao, idx)
    except Exception:
        return False
    for nb, _d in nbrs:
        try:
            nlat, nlon = taxiways.node_pos(icao, nb)
        except Exception:
            continue
        _along, l_m = track_offset(lat, lon, hdg, nlat, nlon)
        if abs(l_m) <= EXIT_LINK_NEAR_M:
            return True
    return False


def vacate_node(taxiways, icao, lat, lon, hdg, max_m=700.0):
    """滑跑后找脱离口：优先机头前方扇形里最近的滑行节点。

    返回 (节点下标, 距该节点多少米) 或 (None, None)。

    这是**兜底**路径（一直没挑到"够得着的早口"、速度已经掉到 28 kt 或快到跑道尽头时
    才用）。正常落地走 ``pick_exit``——它按刹车距离挑最早的可行口，不等到减速完。

    兜底也只用**挂在跑道上的出口**（``attached_to_runway``）：以前这里取"机头前方
    最近的节点"，同样会挑到第二圈平行滑行道，一样是横穿草坪。
    """
    try:
        cands = taxiways.nodes_ahead(icao, lat, lon, hdg,
                                     max_turn=EXIT_TURN_DEG, max_m=float(max_m))
    except Exception:
        return None, None
    for d_m, idx, off_deg in cands:
        lateral = abs(float(d_m) * math.sin(math.radians(float(off_deg))))
        if not (EXIT_LATERAL_MIN_M <= lateral <= EXIT_LATERAL_MAX_M):
            continue
        if not attached_to_runway(taxiways, icao, lat, lon, hdg, idx):
            continue
        return idx, float(d_m)
    # 前方窄扇形里没有（有些机场的出口正好在我们正侧方）：放宽到 ±110° 再找一遍，
    # 仍然只要挂在跑道上的出口，宁可横着拐出去也不要跑到第二圈去。
    try:
        cands = taxiways.nodes_ahead(icao, lat, lon, hdg, max_turn=110.0, max_m=float(max_m))
    except Exception:
        cands = []
    for d_m, idx, off_deg in cands:
        lateral = abs(float(d_m) * math.sin(math.radians(float(off_deg))))
        if not (EXIT_LATERAL_MIN_M <= lateral <= EXIT_LATERAL_MAX_M):
            continue
        if attached_to_runway(taxiways, icao, lat, lon, hdg, idx):
            return idx, float(d_m)
    # 再宽一档：不管在哪个方向，只要**挂在跑道上、在我前方**的出口就取最近的
    # （有些机场的出口是"机头正侧偏后"，扇形永远罩不到）
    best = None
    try:
        nodes = (taxiways.data.get((icao or "").upper()) or {}).get("nodes") or []
    except Exception:
        nodes = []
    for idx in range(len(nodes)):
        along, l_m = track_offset(lat, lon, hdg, nodes[idx][0], nodes[idx][1])
        if along <= 20.0 or not (EXIT_LATERAL_MIN_M <= abs(l_m) <= EXIT_LATERAL_MAX_M):
            continue
        if not attached_to_runway(taxiways, icao, lat, lon, hdg, idx):
            continue
        d = math.hypot(along, l_m)
        if d > float(max_m):
            continue
        if best is None or d < best[0]:
            best = (d, idx)
    if best is not None:
        return best[1], float(best[0])
    # 真的一个挂在跑道上的出口都没有（数据残缺的机场）：才退回"最近的节点"，
    # 但同样不许偏到第二圈去——宁可横偏小一点、就近拐出去。
    try:
        found = taxiways.nearest_node(icao, lat, lon, prefer_dir=hdg)
    except Exception:
        return None, None
    if not found:
        return None, None
    d, idx = found[0], found[1]
    if d > float(max_m):
        return None, None
    try:
        nlat, nlon = taxiways.node_pos(icao, idx)
    except Exception:
        nlat, nlon = None, None
    if nlat is not None:
        _along, l_m = track_offset(lat, lon, hdg, nlat, nlon)
        if abs(l_m) > EXIT_LATERAL_MAX_M:
            return None, None
    return idx, float(d)


def brake_dist_m(spd_kt, end_kt, decel_kt_s):
    """从 spd_kt 按 decel_kt_s（kt/s）减到 end_kt，需要滑多少米。"""
    v = max(0.0, float(spd_kt)) * 0.5144
    e = max(0.0, float(end_kt)) * 0.5144
    a = max(0.05, float(decel_kt_s)) * 0.5144
    if v <= e:
        return 0.0
    return (v * v - e * e) / (2.0 * a)


def brake_rate_for(spd_kt, end_kt, dist_m):
    """要在 dist_m 米内从 spd_kt 正好减到 end_kt，需要多大的减速率（kt/s）。

    距离不够（或已经比目标速度还慢）就返回一个大值，调用方自己夹上限。
    """
    v = max(0.0, float(spd_kt))
    e = max(0.0, float(end_kt))
    if float(dist_m) <= 1.0 or v <= e:
        return 99.0
    t = 2.0 * float(dist_m) / ((v + e) * 0.5144)     # 匀减速走完这段要几秒
    return (v - e) / max(1.0e-3, t)


def mark_bearing_deg(a, b):
    """从节点 a 到节点 b 的方位（度，正北为 0，顺时针）。经纬度点顺序是 (lat, lon)。"""
    dlat = float(b[0]) - float(a[0])
    dlon = (float(b[1]) - float(a[1])) * math.cos(math.radians(float(a[0])))
    return math.degrees(math.atan2(dlon, dlat)) % 360.0


def mark_corner_kt(turn_deg):
    """出口标线拐得越急，能过去的速度越慢。

    真机也是这样：30° 左右的快速脱离道可以 30 kt 顺着标线滑出去，
    90° 的垂直联络道只能 10~15 kt 慢慢转（否则转弯半径三四十米，
    机轮会从标线上切过去，画面就是"抄近路穿过跑道边上的草地"）。
    """
    d = abs(float(turn_deg))
    if d <= 35.0:
        return EXIT_KT
    if d >= 85.0:
        return EXIT_SLOW_KT
    return EXIT_KT - (EXIT_KT - EXIT_SLOW_KT) * (d - 35.0) / 50.0


def pick_exit(taxiways, icao, lat, lon, hdg, spd_kt,
              decel_kt_s=EXIT_BRAKE_KT_S, max_m=EXIT_SEARCH_M):
    """挑"能拐进去的第一个脱离口"，并且是**沿着跑道上的出口标线**出去。

    返回 ``(外端节点下标, 标线起点(中线锚点)下标, 到锚点还有多少米, 外端横偏多少米,
    标线上的速度)``，挑不到返回五个 None。

    apt.dat 的滑行道网络里，每个出口都是"跑道中线上的一个节点 → 出口外端节点"的
    一条边，那就是画在跑道上的**出口标线**：飞机应该滑到标线的起点、然后顺着标线
    拐出去，而不是自己在旁边抄一条直线（以前就是"到正横朝外端飞"，看起来在斜穿）。
    用户："脱离时应该使用跑道上的滑行道脱离标线脱离"。

    标线有方向：apt.dat 里同一个物理出口常常同时有"前掠"和"后掠"两条
    （后掠那条是给反方向落地用的，外端比锚点更靠后）。挑的时候只要前掠的，
    否则飞机会在跑道上一路往前滑、却要往回拐出去。

    选哪一个：按最大减速率反推"现在这个速度减到标线上那个速度至少还要多少米"，
    取前方第一个够得着的锚点；速度降下来以后更近的口会自然变成可行口。
    """
    try:
        cands = taxiways.nodes_ahead(icao, lat, lon, hdg,
                                     max_turn=EXIT_TURN_DEG, max_m=max_m)
    except Exception:
        return None, None, None, None, None
    for d_m, idx, _off in cands:
        # 锚点必须在跑道中线上（横偏 ≈ 0）：那才是标线的起点
        a_m, l_m = track_offset(lat, lon, hdg, *taxiways.node_pos(icao, idx))
        if abs(l_m) > EXIT_LINK_NEAR_M:
            continue
        for j, _edge_m in taxiways.neighbors(icao, idx):
            npos = taxiways.node_pos(icao, j)
            j_m, jl_m = track_offset(lat, lon, hdg, npos[0], npos[1])
            lateral = abs(jl_m)
            # 外端要真的偏在跑道一侧（不能是中线上的节点），也不能偏到第二圈
            if not (EXIT_LATERAL_MIN_M <= lateral <= EXIT_LATERAL_MAX_M):
                continue
            # 后掠 = 反方向标线，落地方向用不了
            if j_m < a_m - EXIT_SWEEP_BACK_M:
                continue
            ap_ = taxiways.node_pos(icao, idx)
            corner_kt = mark_corner_kt(angle_diff(mark_bearing_deg(ap_, npos), hdg))
            # 这个口太近：现在这个速度减到标线上的速度之前就到锚点了
            if a_m < brake_dist_m(spd_kt, corner_kt, decel_kt_s):
                continue
            return j, idx, float(a_m), float(lateral), float(corner_kt)
    return None, None, None, None, None
