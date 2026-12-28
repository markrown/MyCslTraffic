# -*- coding: utf-8 -*-
"""航班池：读写、校验、按时段筛选、打分排序、按档位限流。

池文件 = 一个机场一个 JSON（ZXXX.json）+ 一个全局 fallback_pool.json。
插件和航班池编辑器共用本模块，保证"编辑器里预览的结果"和"游戏里出现的飞机"是同一套逻辑。
"""
from __future__ import annotations

import json
import os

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

    # 相对机场定位（推荐写法）：anchor=airport + bearing + dist_nm + alt_agl_ft
    f["anchor"] = str(f.get("anchor", "") or "").strip().lower()
    f["bearing"] = _as_float(f.get("bearing"), 0.0) % 360.0
    f["dist_nm"] = _as_float(f.get("dist_nm"), 0.0)
    f["alt_agl_ft"] = _as_float(f["alt_agl_ft"], None) if "alt_agl_ft" in f else None
    return f


def resolve_position(flight, airport_icao, table=None):
    """把"相对机场"定位换算成绝对经纬度与海拔。

    anchor=airport 时：坐标 = 机场参考点按 bearing/dist_nm 偏移；
    alt_agl_ft 存在时：高度 = 机场标高 + 离地高度（真正压在地面上，不会埋进地形）。
    """
    f = dict(flight)
    table = table or ap.AIRPORTS
    ref = table.get((airport_icao or "").upper())
    if not ref:
        return f
    elev = float(ref[4]) if len(ref) > 4 else 0.0
    if f.get("anchor") == "airport":
        lat, lon = ap.offset_position(ref[2], ref[3],
                                      f.get("bearing", 0.0), f.get("dist_nm", 0.0))
        f["lat"], f["lon"] = lat, lon
    if f.get("alt_agl_ft") is not None:
        f["alt_ft"] = elev + float(f["alt_agl_ft"])
    return f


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

    s, e = flight.get("active_hour_start", 0), flight.get("active_hour_end", 24)
    if not (0 <= s <= 24 and 0 <= e <= 24):
        issues.append("时段应在 0~24 小时之间")
    elif s == e:
        issues.append("时段起止相同，等于该航班永不出现")

    lat, lon = flight.get("lat", 0.0), flight.get("lon", 0.0)
    if flight.get("anchor") == "airport":
        d = flight.get("dist_nm", 0.0)
        if d < 0 or d > 45:
            issues.append("相对机场距离建议 0~45 nm，当前 %.1f" % d)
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
    pool_flights = [resolve_position(f, icao, table) for f in pool_flights]
    fallback_flights = [resolve_position(f, icao, table) for f in fallback_flights]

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
