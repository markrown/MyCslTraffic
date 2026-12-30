# -*- coding: utf-8 -*-
"""航班池：读写、校验、按时段筛选、打分排序、按档位限流。

池文件 = 一个机场一个 JSON（ZXXX.json）+ 一个全局 fallback_pool.json。
插件和航班池编辑器共用本模块，保证"编辑器里预览的结果"和"游戏里出现的飞机"是同一套逻辑。

另有一条与飞行方向有关的事：每条航班可以带起讫机场（dep_icao / arr_icao），
进近航班就从"起飞机场"那个方向进场，离场航班朝"到达机场"方向走。
起讫只有两个机场码，方位用 airports.bearing_deg 现算——不存航路点、不查导航库、不联网。
池里没填的老条目由 route_for() 按呼号确定性派生一对，只用于方位，不回写文件。
"""
from __future__ import annotations

import json
import os
import zlib

from . import airports as ap

STATES = ("approach", "departure", "gate", "overfly")
STATE_LABEL = {
    "approach": "进近",
    "departure": "离场",
    "gate": "停机位",
    "overfly": "飞越",
}


# ------------------------------------------------------------------ 池读写
def new_pool(airport_icao, airport_name=""):
    return {
        "airport_icao": airport_icao.upper(),
        "airport_name": airport_name,
        "flights": [],
    }


def load_pool(path):
    """读池文件；返回 (池字典, 错误信息 or None)。文件不存在时返回空池 + 错误。"""
    if not os.path.isfile(path):
        return None, "文件不存在: %s" % path
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except Exception as exc:
        return None, "解析失败: %s" % exc
    if not isinstance(data, dict):
        return None, "文件结构不是对象"
    data.setdefault("airport_icao", os.path.splitext(os.path.basename(path))[0].upper())
    data.setdefault("flights", [])
    if not isinstance(data["flights"], list):
        data["flights"] = []
    data["flights"] = [normalize(f) for f in data["flights"] if isinstance(f, dict)]
    return data, None


def save_pool(path, pool):
    """写池文件（原子写：先写临时文件再替换，避免写一半损坏）。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(pool, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


# ------------------------------------------------------------------ 规范化
def normalize(flight):
    """补齐缺省字段、纠正类型。不做合法性判断（交给 validate）。"""
    f = dict(flight)
    f["callsign"] = str(f.get("callsign", "")).strip().upper()
    f["airline_icao"] = str(f.get("airline_icao", "")).strip().upper()
    f["ac_type"] = str(f.get("ac_type", "")).strip().upper()
    state = str(f.get("state", "overfly")).strip().lower()
    f["state"] = state if state in STATES else "overfly"

    # 时段：兼容 active_hour_range 写法
    if "active_hour_range" in f and "active_hour_start" not in f:
        rng = f.get("active_hour_range") or [0, 24]
        if isinstance(rng, (list, tuple)) and len(rng) >= 2:
            f["active_hour_start"], f["active_hour_end"] = rng[0], rng[1]
    f["active_hour_start"] = _as_int(f.get("active_hour_start"), 0)
    f["active_hour_end"] = _as_int(f.get("active_hour_end"), 24)

    for key in ("lat", "lon", "alt_ft", "heading", "speed_kts"):
        f[key] = _as_float(f.get(key), 0.0)
    f["heading"] = f["heading"] % 360.0
    f["is_cn"] = bool(f.get("is_cn", False))
    f["enabled"] = bool(f.get("enabled", True))
    f["note"] = str(f.get("note", ""))

    # 起讫机场（可选）：空串 = 这条航班不认航线，方位仍按 bearing 来
    f["dep_icao"] = str(f.get("dep_icao") or "").strip().upper()
    f["arr_icao"] = str(f.get("arr_icao") or "").strip().upper()

    # 相对机场定位（推荐写法）：anchor=airport + bearing + dist_nm + alt_agl_ft
    f["anchor"] = str(f.get("anchor", "") or "").strip().lower()
    f["bearing"] = _as_float(f.get("bearing"), 0.0) % 360.0
    f["dist_nm"] = _as_float(f.get("dist_nm"), 0.0)
    f["alt_agl_ft"] = _as_float(f["alt_agl_ft"], None) if "alt_agl_ft" in f else None
    return f


# ------------------------------------------------------------------ 起讫机场（航线）
# 目标只有一句：这架 AI 知道自己从哪来、到哪去，并且从对的方位出现。
# 所以这里只做两件事——存两个机场码、按它们算方位；不做航路点、不做 SID/STAR、不查导航库。
ROUTE_DEFAULTS = {
    "enable": True,           # False = 完全不看起讫（回到纯随机方位，方便对比）
    "affect_bearing": True,   # False = 只记录起讫、不改方位
    "auto_for_legacy": True,  # 池里没填起讫时按呼号派生一对（只用于方位，不回写文件）
}

# 另一端机场的距离分档（下限 nm, 上限 nm, 权重%）。
# 80 nm 以内直接排除：一来"8 nm 处的进近"会落到起飞机场背后，二来同城两场
# （ZUUU↔ZUTF 约 40 nm）现实里没人这么飞。
ROUTE_TIERS = ((80.0, 300.0, 35), (300.0, 800.0, 40), (800.0, 3000.0, 25))
SAME_CITY_SKIP_NM = 80.0

# 方位微抖（±度）：同一个机场来的两架如果方位和距离都相同，模型会叠在一起——
# 14 个池实测最近一对只隔 74 m，机身直接穿模。按呼号抖几度就散开了，而且不影响"从哪边来"。
ROUTE_JITTER_DEG = 5.0

# 同一条航线上两架真的撞到同一个方位时，按 0.5° 依次推开，最多推 4 步（2°）。
# 这需要"看得到整张池"，所以放在 resolve_positions()（列表级）而不是单条换算里。
ROUTE_SPREAD_STEP = 0.5
ROUTE_SPREAD_MAX = 4

_CANDS_CACHE = {}


def routes_cfg(cfg=None):
    """合并 [routes] 配置（只认三个布尔开关，写错不致命）。"""
    out = dict(ROUTE_DEFAULTS)
    for k, v in (cfg or {}).items():
        if k in out:
            out[k] = bool(v)
    return out


def route_candidates(table, field_icao):
    """能当航段另一端的机场：排除本场和 80 nm 内的邻场，按距离升序。

    结果按"机场 + 参考点坐标"缓存——每 0.5 秒刷新一次，几十条航班都要用，
    没必要反复扫 55 个机场算距离。
    """
    field_icao = (field_icao or "").upper()
    ref = (table or {}).get(field_icao)
    if not ref:
        return []
    key = (field_icao, len(table or {}), round(float(ref[2]), 4), round(float(ref[3]), 4))
    hit = _CANDS_CACHE.get(key)
    if hit is not None:
        return hit
    out = []
    for icao, item in (table or {}).items():
        if icao == field_icao:
            continue
        d = ap.haversine_nm(ref[2], ref[3], item[2], item[3])
        if d < SAME_CITY_SKIP_NM:
            continue
        out.append((icao, d))
    out.sort(key=lambda t: t[1])
    if len(_CANDS_CACHE) > 64:
        _CANDS_CACHE.clear()
    _CANDS_CACHE[key] = out
    return out


def _pick_one(cands, seed_text):
    """按 seed 确定性挑一个候选（同一呼号永远同一个结果）。

    先在近/中/远三档里按权重抽一档，再在档内挑——不这样分档的话，
    55 个机场的距离分布会让绝大多数航段都扎堆在最近的那几个。
    """
    if not cands:
        return ""
    n = zlib.crc32(seed_text.encode("utf-8")) & 0xFFFFFFFF
    pct, acc, tier = n % 100, 0, []
    for lo, hi, weight in ROUTE_TIERS:
        acc += weight
        if pct < acc:
            tier = [(i, d) for (i, d) in cands if lo <= d < hi]
            break
    if not tier:
        tier = cands
    return tier[(n >> 7) % len(tier)][0]


def _too_close(table, icao_a, icao_b):
    """两个机场是不是近到"同城两场"的程度（相距 SAME_CITY_SKIP_NM 以内）。"""
    a, b = table.get(icao_a or ""), table.get(icao_b or "")
    if not a or not b:
        return False
    return ap.haversine_nm(a[2], a[3], b[2], b[3]) < SAME_CITY_SKIP_NM


def route_for(flight, field_icao, table=None, auto=True):
    """这条航班的起讫：返回 (dep, arr, 来源)。

    来源：'pool' = 池里填了起讫；'auto' = 池里没填、按呼号派生（只算方位，不改文件）；
    '' = 认不出来（没有机场表或该机场不在表里）。
    """
    table = table or ap.AIRPORTS
    field_icao = (field_icao or "").upper()
    dep = str(flight.get("dep_icao") or "").strip().upper()
    arr = str(flight.get("arr_icao") or "").strip().upper()
    if dep and arr:
        return dep, arr, "pool"
    if not auto or field_icao not in table:
        return dep, arr, ("pool" if (dep or arr) else "")

    state = str(flight.get("state") or "").lower()
    cs = str(flight.get("callsign") or "?")
    cands = route_candidates(table, field_icao)
    if not cands:
        return dep, arr, ""
    if state == "approach":
        dep = dep or _pick_one(cands, "%s|%s|dep" % (cs, field_icao))
        arr = arr or field_icao
    elif state == "departure":
        dep = dep or field_icao
        arr = arr or _pick_one(cands, "%s|%s|arr" % (cs, field_icao))
    else:
        # 停机位 / 飞越：上一段从哪来、下一段去哪，两个端点都要，而且两端不能靠太近
        # （ZGSZ/ZGSD 这种相距 40 nm 的两场，对一个远场机场来说都"够远"，
        #   但拿来当两端就变成"珠海飞深圳"的假航段）
        dep = dep or _pick_one(cands, "%s|%s|gdep" % (cs, field_icao))
        arr = arr or _pick_one(cands, "%s|%s|garr" % (cs, field_icao))
        if arr and dep and (arr == dep or _too_close(table, dep, arr)):
            ok = [c for c in cands
                  if c[0] != dep and not _too_close(table, dep, c[0])]
            arr = _pick_one(ok, "%s|%s|garr2" % (cs, field_icao)) or \
                _pick_one([c for c in cands if c[0] != dep],
                          "%s|%s|garr3" % (cs, field_icao)) or arr
    return dep, arr, "auto"


def route_bearing(state, field_icao, dep, arr, table=None):
    """这条航段应该出现在本场的哪个方位（0=北，顺时针）。None = 不改方位。


    - 进近：飞机在"本场 → 起飞机场"的方向上（例如北京飞成都，从东北方进场）；
    - 离场：飞机在"本场 → 到达机场"的方向上；
    - 停机位 / 飞越：方位不动（停机位由机位绑定决定，飞越不参与）。
    """
    table = table or ap.AIRPORTS
    state = str(state or "").lower()
    ref = table.get((field_icao or "").upper())
    if not ref:
        return None
    if state == "approach":
        other = table.get(dep or "")
    elif state == "departure":
        other = table.get(arr or "")
    else:
        return None
    if not other or (other[0] == field_icao):
        return None
    return ap.bearing_deg(ref[2], ref[3], other[2], other[3])


def route_label(flight, field_icao):
    """界面上这一架该显示的航段（一行装得下、且一定锚定本场）。

    - 进近：来处-本场；离场：本场-去处（就是它自己那一段）；
    - 停机位：本场-下一站。**不能拼成"来处-去处"**——那会把"停在双流、从昆明来、
      下一段飞贵阳"读成"昆明飞贵阳"，看起来像这架飞机在昆明起飞；
      它"从哪来"那一段在时刻表里另有一班（到场班），不在这行挤；
    - 飞越：从哪飞往哪（本来只是路过本场上空），照实写两端。
    没填齐就退化成现有的那一端。
    """
    f = flight or {}
    field_icao = (field_icao or "").upper()
    dep = str(f.get("dep_icao") or "").strip().upper()
    arr = str(f.get("arr_icao") or "").strip().upper()
    state = str(f.get("state") or "").lower()
    if state == "gate" and field_icao:
        if arr and arr != field_icao:
            return "%s-%s" % (field_icao, arr)
        if dep and dep != field_icao:
            return "%s-%s" % (dep, field_icao)
        return ""
    if dep and arr:
        return "%s-%s" % (dep, arr)
    return dep or arr or ""


def resolve_position(flight, airport_icao, table=None, routes=None):
    """把"相对机场"定位换算成绝对经纬度与海拔。

    anchor=airport 时：坐标 = 机场参考点按 bearing/dist_nm 偏移；
    alt_agl_ft 存在时：高度 = 机场标高 + 离地高度（真正压在地面上，不会埋进地形）。
    起讫生效时：先按起讫改写 bearing（进近/离场），再按改写后的方位落点——
    这样"飞机从哪来、往哪走"是同一件事，不用两套坐标。
    """
    f = dict(flight)
    table = table or ap.AIRPORTS
    field_icao = (airport_icao or "").upper()
    ref = table.get(field_icao)
    if not ref:
        return f
    elev = float(ref[4]) if len(ref) > 4 else 0.0

    rc = routes_cfg(routes)
    if rc["enable"]:
        dep, arr, src = route_for(f, field_icao, table, auto=rc["auto_for_legacy"])
        if src:
            f["dep_icao"], f["arr_icao"], f["route_src"] = dep, arr, src
            # **进近不改方位**：进近机必须压在跑道延长线上（池里已经按跑道摆好，
            # 高度就是 3° 剖面）。以前按"从起飞机场那个方向来"改方位，于是它在
            # 6 NM 处横着偏出五边五海里、还高出剖面 3000 ft——只能俯冲、横着掠过
            # 机场、再飞 11 NM 去五边入口补位，一圈一圈绕不下来。起讫照旧起作用：
            # 只是标签/去向上写"从哪来"，不再拿它去扭飞机的实际位置。
            if (rc["affect_bearing"] and f.get("anchor") == "airport"
                    and str(f.get("state") or "").lower() != "approach"):
                brg = route_bearing(f.get("state"), field_icao, dep, arr, table)
                if brg is not None:
                    # 按呼号抖 ±5°：同一条航线来的几架不会摆成一个点（确定性，不抖）
                    jit = (zlib.crc32(("%s|j" % (f.get("callsign") or "?")).encode("utf-8"))
                           % 101) / 100.0 * (2 * ROUTE_JITTER_DEG) - ROUTE_JITTER_DEG
                    brg = (brg + jit) % 360.0
                    f["bearing"] = brg
                    f["heading"] = ((brg + 180.0) % 360.0
                                    if str(f.get("state")).lower() == "approach" else brg)

    if f.get("anchor") == "airport":
        lat, lon = ap.offset_position(ref[2], ref[3],
                                      f.get("bearing", 0.0), f.get("dist_nm", 0.0))
        f["lat"], f["lon"] = lat, lon
    if f.get("alt_agl_ft") is not None:
        f["alt_ft"] = elev + float(f["alt_agl_ft"])
    return f


def resolve_positions(flights, airport_icao, table=None, routes=None):
    """整张池一起换算，并把"同航线撞在同一方位"的几架推开一点。

    单条换算（resolve_position）看不到别的飞机，所以同一条航线的两架有可能被抖到
    同一个角度上——模型会叠在一起。这里按池的顺序把重复的方位依次推开 0.5°，
    仍然是确定性的：同一张池每次算出来的结果完全一样，编辑器的预览和游戏里也一致。
    """
    out = [resolve_position(f, airport_icao, table, routes) for f in flights or []]
    groups = {}
    for r in out:
        # 进近不参与"推开"：它们是沿同一条跑道延长线、靠距离前后排开的，
        # 方位本来就应该完全一样，推开反而把飞机挤出五边。
        if str(r.get("state") or "") != "departure":
            continue
        if r.get("anchor") != "airport" or not r.get("dep_icao") or not r.get("arr_icao"):
            continue
        groups.setdefault((r["state"], r["dep_icao"], r["arr_icao"]), []).append(r)
    for items in groups.values():
        if len(items) < 2:
            continue
        used = set()
        for r in items:
            brg = round(float(r.get("bearing") or 0.0), 3)
            step = 0
            while brg in used and step < ROUTE_SPREAD_MAX:
                step += 1
                brg = (float(r.get("bearing") or 0.0) + step * ROUTE_SPREAD_STEP) % 360.0
            used.add(brg)
            if step:
                r["bearing"] = brg
                r["heading"] = ((brg + 180.0) % 360.0
                                if str(r.get("state") or "").lower() == "approach" else brg)
    return out


def new_flight(airport_icao="", template=None):
    """造一条空航班；有 template 就复制它的位置姿态。"""
    f = {
        "callsign": "CCA0000",
        "airline_icao": "CA",
        "ac_type": "B738",
        "state": "overfly",
        "active_hour_start": 7,
        "active_hour_end": 22,
        "lat": 0.0,
        "lon": 0.0,
        "alt_ft": 10000,
        "heading": 0.0,
        "speed_kts": 250.0,
        "is_cn": True,
        "enabled": True,
        "note": "",
        "dep_icao": "",
        "arr_icao": "",
    }
    if airport_icao in ap.AIRPORTS:
        item = ap.AIRPORTS[airport_icao]
        f["lat"], f["lon"] = item[2], item[3]
        f["alt_ft"] = item[4] if len(item) > 4 else 0.0
    if template:
        for key in ("lat", "lon", "alt_ft", "heading", "state", "ac_type", "airline_icao"):
            if key in template:
                f[key] = template[key]
    return f


def _as_int(v, default):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _as_float(v, default):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


# -------------------------------------------------------------------- 校验
CALLSIGN_HINT = "呼号建议 3 字航司码 + 航班号，如 CCA1401"


def validate(flight, expect_airport=None):
    """返回问题列表（空列表=通过）。编辑器保存前跑一遍。"""
    issues = []
    cs = flight.get("callsign", "")
    if not cs:
        issues.append("呼号为空")
    elif len(cs) < 4 or len(cs) > 8 or not cs.isalnum():
        issues.append("呼号格式可疑（%s）：%s" % (cs, CALLSIGN_HINT))

    al = flight.get("airline_icao", "")
    if not al:
        issues.append("航司码为空")
    elif not (2 <= len(al) <= 3) or not al.isalnum() or not any(c.isalpha() for c in al):
        issues.append("航司码应为 2~3 位字母/数字，如 CA / CCA / 3U")

    ty = flight.get("ac_type", "")
    if not ty:
        issues.append("机型为空")
    elif not (3 <= len(ty) <= 4):
        issues.append("机型应为 3~4 位 ICAO 代码，如 B738 / A320 / A20N")

    # 起讫机场（可选）：填了就得是机场表里真实存在的，否则方位算不出来
    dep = str(flight.get("dep_icao") or "").strip().upper()
    arr = str(flight.get("arr_icao") or "").strip().upper()
    for label, code in (("起飞机场", dep), ("到达机场", arr)):
        if code and code not in ap.AIRPORTS:
            issues.append("%s %s 不在机场表里（用编辑器下拉里的国内主流机场）" % (label, code))
    if dep and arr:
        if dep == arr:
            issues.append("起飞机场与到达机场相同（%s）" % dep)
        elif dep in ap.AIRPORTS and arr in ap.AIRPORTS:
            d = ap.haversine_nm(ap.AIRPORTS[dep][2], ap.AIRPORTS[dep][3],
                                ap.AIRPORTS[arr][2], ap.AIRPORTS[arr][3])
            if d < SAME_CITY_SKIP_NM:
                issues.append("起讫相距只有 %.0f nm（同城两场互飞），现实里没有这种航段" % d)

    s, e = flight.get("active_hour_start", 0), flight.get("active_hour_end", 24)
    if not (0 <= s <= 24 and 0 <= e <= 24):
        issues.append("时段应在 0~24 小时之间")
    elif s == e:
        issues.append("时段起止相同，等于该航班永不出现")

    lat, lon = flight.get("lat", 0.0), flight.get("lon", 0.0)
    if flight.get("anchor") == "airport":
        d = flight.get("dist_nm", 0.0)
        # 进近排队的上限放宽到 65 nm：五边按 5 NM 一架铺开，12 架就要铺到 60 NM
        # （最外圈那几架超出 [range] hard_cut_nm 20 nm，只是池里的备选，不会被选中）。
        far = 65.0 if str(flight.get("state") or "").lower() == "approach" else 45.0
        if d < 0 or d > far:
            issues.append("相对机场距离建议 0~%.0f nm，当前 %.1f" % (far, d))
        if flight.get("alt_agl_ft") is None:
            issues.append("相对机场定位建议填 alt_agl_ft（离地高度），否则飞机高度可能压进地形")
    else:
        if not (-90 <= lat <= 90):
            issues.append("纬度越界（%.3f）" % lat)
        if not (-180 <= lon <= 180):
            issues.append("经度越界（%.3f）" % lon)
        # 大陆粗略范围提醒（只提示，不拦保存）
        if not (15.0 <= lat <= 55.0 and 70.0 <= lon <= 140.0):
            issues.append("坐标不在中国及周边范围内，请确认")

    alt = flight.get("alt_ft", 0)
    if alt < -100 or alt > 45000:
        issues.append("高度异常（%.0f ft）" % alt)
    if flight.get("speed_kts", 0) < 0 or flight.get("speed_kts", 0) > 600:
        issues.append("速度异常（%.0f kt）" % flight.get("speed_kts", 0))

    if expect_airport and flight.get("anchor") != "airport":
        ref = ap.AIRPORTS.get(expect_airport)
        if ref:
            d = ap.haversine_nm(lat, lon, ref[2], ref[3])
            if d > 60:
                issues.append("距 %s 约 %.0f nm，可能放错机场" % (expect_airport, d))
    return issues


# ------------------------------------------------------------------ 时段筛选
def active_now(flight, hour):
    """hour 为本地小时（0~24 浮点）。支持跨零点时段，如 22~3。"""
    if not flight.get("enabled", True):
        return False
    s, e = flight.get("active_hour_start", 0), flight.get("active_hour_end", 24)
    if s == e:
        return True if s in (0, 24) else False
    if s < e:
        return s <= hour < e
    return hour >= s or hour < e


# ------------------------------------------------------------------ 打分排序
def score_flight(flight, ctx):
    """越高越先显示。ctx: hour/lat/lon/range_nm/scoring/csl_match_fn。"""
    cfg = ctx["scoring"]
    score = 0.0
    if flight.get("is_cn"):
        score += cfg.get("cn_airline_bonus", 40)
    score += cfg.get("state_bonus", {}).get(flight.get("state"), 0)

    dist = ap.haversine_nm(ctx["lat"], ctx["lon"], flight["lat"], flight["lon"])
    rng = max(1.0, ctx.get("range_nm", 20.0))
    if dist <= rng:
        score += cfg.get("near_bonus_max", 20) * (1.0 - dist / rng)
    else:
        score += cfg.get("out_of_range_penalty", -80)

    matcher = ctx.get("csl_match_fn")
    matched = True
    if matcher is not None:
        matched = bool(matcher(flight.get("ac_type", ""), flight.get("airline_icao", "")))
        score += cfg.get("csl_matched_bonus", 30) if matched else cfg.get("csl_missing_penalty", -20)
    return score, dist, matched


def _enforce_gate_quota(selected, scored, quota, limit):
    """保证地面飞机不少于 quota 架。

    为什么需要：打分偏向"离你近 + 国内航司"，进近/离场航班天然更靠前，
    结果就是机场地面空空如也，光看画面很难相信真的有 AI 飞机。
    这里不够就从未入选的地面航班里补，挤掉排名最靠后的非地面航班。
    """
    if quota <= 0:
        return selected, 0
    have = sum(1 for f in selected if f.get("state") == "gate")
    if have >= quota:
        return selected, 0
    chosen = {f["callsign"] for f in selected}
    spare = [t[2] for t in scored
             if t[2].get("state") == "gate" and t[2].get("callsign") not in chosen]
    need = min(quota - have, len(spare))
    if need <= 0:
        return selected, 0

    take = spare[:need]
    kept = []
    dropped = 0
    for f in reversed(selected):
        if dropped < need and f.get("state") != "gate":
            dropped += 1
            continue
        kept.append(f)
    kept.reverse()
    kept.extend(take)
    return kept[:limit], dropped


def _enforce_approach_quota(selected, scored, quota, limit):
    """保证进近航班不少于 quota 架——它们是起降循环的候选池。

    为什么需要：打分偏向"离你近"，五边改成 5 NM 一架之后进近机铺到 5~20 NM（20 NM
    硬裁剪内最多 4 架），很容易被近处的地面/过境机挤出名额。只剩一两架时，前面那架
    落地、后面那架刚好复飞，跑道就没人可放（真机日志里是"[CYCLE] 可以进场的都在复飞"，
    然后整条跑道空着等）。这里用没入选的离场/过境航班换回来，不动地面飞机
    （停机位配额另有保障）。
    """
    if quota <= 0:
        return selected, 0
    have = sum(1 for f in selected if f.get("state") == "approach")
    if have >= quota:
        return selected, 0
    chosen = {f["callsign"] for f in selected}
    spare = [t[2] for t in scored
             if t[2].get("state") == "approach" and t[2].get("callsign") not in chosen]
    need = min(quota - have, len(spare))
    if need <= 0:
        return selected, 0

    take = spare[:need]
    kept = []
    dropped = 0
    for f in reversed(selected):
        if dropped < need and f.get("state") not in ("gate", "approach"):
            dropped += 1
            continue
        kept.append(f)
    kept.reverse()
    kept.extend(take)
    return kept[:limit], dropped


def _cap_gate(selected, scored, cap):
    """地面飞机也别太多：超过 cap 架就换成空中的。

    地面配额只保证下限（看得见飞机），但打分一旦偏向近距航班，
    极高流量档的机场地面会越攒越多（实测 35 架里 19 架停在地上），
    反而不像真实机场。超出的部分按打分从最靠后的地面航班开始换掉，
    用没入选的进近/离场/过顶航班补位，总数不变。
    """
    if cap <= 0:
        return selected, 0
    gates = [f for f in selected if f.get("state") == "gate"]
    if len(gates) <= cap:
        return selected, 0

    drop = gates[cap:]                       # selected 已按打分从高到低
    drop_ids = {id(f) for f in drop}
    chosen = {f["callsign"] for f in selected}
    spare = [t[2] for t in scored
             if t[2].get("state") != "gate" and t[2].get("callsign") not in chosen]

    kept = [f for f in selected if id(f) not in drop_ids]
    refill = spare[:len(drop)]
    kept.extend(refill)
    return kept, len(drop) - len(refill)


def select_flights(pool_flights, fallback_flights, ctx):
    """主筛选：时段过滤 → 打分 → 排序 → 截断 → 不足补保底。

    ctx = {
        "hour": 14.5, "lat": .., "lon": .., "limit": 15, "min_keep": 5,
        "range_enable": True, "range_nm": 20.0, "scoring": {...},
        "gate_ignore_hours": True,   # 地面航班不按时段消失（停着的飞机一直在）
        "csl_match_fn": callable or None
    }
    返回 (选中航班列表, 报告字典)。
    """
    limit = max(1, int(ctx["limit"]))
    min_keep = max(0, int(ctx.get("min_keep", 5)))
    hour = float(ctx["hour"])

    # "相对机场"定位先换算成绝对坐标（每轮都算，机场换了位置也跟着走）
    icao = ctx.get("airport_icao")
    table = ctx.get("airport_table")
    rcfg = ctx.get("routes")
    pool_flights = resolve_positions(pool_flights, icao, table, rcfg)
    fallback_flights = resolve_positions(fallback_flights, icao, table, rcfg)

    report = {
        "pool_total": len(pool_flights),
        "fallback_total": len(fallback_flights),
        "skipped_by_hour": 0,
        "skipped_by_range": 0,
        "csl_missing": [],
        "filled_by_fallback": 0,
        "gate_kept_offhours": 0,
    }

    scored = []
    seen = set()
    hard_cut = float(ctx.get("hard_cut_nm") or 0.0)
    # 停机位上的飞机是"停着"的：它不该按航班时段消失。
    # 以前 gate 航班时段写 6-23，23 点一过整片机坪全空，实测只剩一架
    # （日志 "[RUN] ... ground 1"，"没选到能推出的飞机（地面 1 架）"）。
    gate_always = bool(ctx.get("gate_ignore_hours", True))
    for f in pool_flights:
        if not f.get("callsign") or f["callsign"] in seen:
            continue
        seen.add(f["callsign"])
        if not active_now(f, hour):
            if gate_always and f.get("state") == "gate":
                report["gate_kept_offhours"] += 1     # 过了时段，但它是停着的，照留
            else:
                report["skipped_by_hour"] += 1
                continue
        sc, dist, matched = score_flight(f, ctx)
        # 硬上限：超过 hard_cut_nm 的一律不要，不管档位、不管保底
        if hard_cut > 0.0 and dist > hard_cut:
            report["skipped_by_range"] += 1
            continue
        if ctx.get("range_enable") and dist > ctx.get("range_nm", 20.0):
            report["skipped_by_range"] += 1
            if ctx.get("range_strict"):
                continue
        if not matched:
            report["csl_missing"].append(f["callsign"])
        scored.append((sc, dist, f))

    scored.sort(key=lambda t: (-t[0], t[1]))
    selected = [t[2] for t in scored[:limit]]

    # 地面配额：机场上看不见飞机就说不上"证实有 AI 交通"，不够时用地面航班顶掉落后的
    forced = 0
    quota = int(ctx.get("gate_quota") or 0)
    if quota > 0:
        selected, forced = _enforce_gate_quota(selected, scored, quota, limit)
    report["gate_quota"] = quota
    report["gate_forced"] = forced

    # 地面软上限：机场地面飞机控制在 cap 架以内（下限由 quota 保证）
    cap = int(ctx.get("gate_cap") or 0)
    if cap > 0 and cap >= quota:
        selected, trimmed = _cap_gate(selected, scored, cap)
        report["gate_cap"] = cap
        report["gate_trimmed"] = trimmed

    # 进近配额：落地循环要有候选（见 _enforce_approach_quota 的说明）
    app_quota = int(ctx.get("approach_quota") or 0)
    if app_quota > 0:
        selected, app_forced = _enforce_approach_quota(selected, scored, app_quota, limit)
        report["approach_quota"] = app_quota
        report["approach_forced"] = app_forced

    # 保底：不够就从未选中的池内剩余 + fallback 池补
    if len(selected) < min_keep:
        used = {f["callsign"] for f in selected}
        extras = []
        for f in fallback_flights:
            if f["callsign"] in used:
                continue
            if not active_now(f, hour) and not (gate_always and f.get("state") == "gate"):
                continue
            sc, dist, _ = score_flight(f, ctx)
            if hard_cut > 0.0 and dist > hard_cut:
                continue
            extras.append((sc, dist, f))
        extras.sort(key=lambda t: (-t[0], t[1]))
        for sc, dist, f in extras:
            if len(selected) >= min_keep or len(selected) >= limit:
                break
            selected.append(f)
            report["filled_by_fallback"] += 1

    selected = selected[:limit]
    report["selected"] = len(selected)
    report["range_nm"] = ctx.get("range_nm")
    report["limit"] = limit
    return selected, report
