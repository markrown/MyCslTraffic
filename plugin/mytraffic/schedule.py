# -*- coding: utf-8 -*-
"""进离港时刻表 + 使用跑道。

玩家真正想知道的三件事：这班几点、是到场还是离场、走哪条跑道。
数据来源全部离线：

- 航班与机型 ← `flight_pools/<ICAO>.json` 里已有的航班池（所以时刻表里的航班号
  和你机坪上看到的飞机是同一批，不是另编一套）
- 跑道与航向 ← `data/runways.json`（由 `tools/extract_runways.py` 从 apt.dat 抽出）
- 用哪条跑道 ← 实时风（`sim/weather/aircraft/wind_direction_degt/speed_kts`）算逆风分量；
  静风时按"最长跑道、编号小的那一端"作为主用方向。真实机场静风时也是这么定的。

班次时刻用 `crc32(航班号|日期|第几班)` 生成，同一天同一航班永远同一时刻（可重复、可查），
换一天会重排——像真的时刻表每天不同，又不需要联网。

停机位航班（state=gate）这里当作"过站"处理：先给一个到场时刻，45~90 分钟后再给一个离场时刻。
"""
from __future__ import annotations

import json
import math
import os
import zlib

from . import airports as ap
from . import pool as poolmod

ARR = "ARR"
DEP = "DEP"

KIND_LABEL = {ARR: "到场", DEP: "离场"}


def _rand(seed_text, lo, hi):
    """确定性伪随机：同一个 seed_text 永远同一个值（取 crc32 的中段）。"""
    n = zlib.crc32(seed_text.encode("utf-8")) & 0xFFFFFFFF
    return lo + (n % max(1, int(hi - lo + 1)))


def _hhmm(minutes):
    minutes = int(minutes) % (24 * 60)
    return "%02d:%02d" % (minutes // 60, minutes % 60)


def _leg(dep, arr):
    """时刻表里的航线列：起飞机场-到达机场，缺一个就写 "-"。"""
    dep, arr = str(dep or ""), str(arr or "")
    return "%s-%s" % (dep, arr) if (dep and arr) else "-"


def _ang_diff(a, b):
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _num_of(name):
    """跑道端名里的编号：02R → 2、36L → 36。"""
    digits = ""
    for ch in str(name or ""):
        if ch.isdigit():
            digits += ch
        elif digits:
            break
    return int(digits) if digits else -1


def _pair_end(arr, picked):
    """给到场跑道配一条离场跑道。

    优先配"同一个编号、另一侧"的平行跑道（36L ↔ 36R、02R ↔ 02L），真实机场就是这么分流的。
    没有同编号的（如天府 01 / 02），才退到"航向相近且长度相差不到 25%"的另一条。
    这条规则是为了避免出现"36L 落地、01 起飞"这种名字看着不对劲的组合：
    虽然两者航向几乎一样，但在首都机场 01 并不是常态运行的那一侧。
    """
    arr_name = arr["end"].get("name") or ""
    arr_num = _num_of(arr_name)
    arr_len = float(arr["rwy"].get("length_m") or 0.0)
    for cand in picked[1:]:
        other = cand["end"].get("name") or ""
        if arr_num > 0 and _num_of(other) == arr_num and other != arr_name:
            return cand
    for cand in picked[1:]:
        cl = float(cand["rwy"].get("length_m") or 0.0)
        if _ang_diff(cand["hdg"], arr["hdg"]) < 25.0:
            long_, short = max(arr_len, cl), min(arr_len, cl)
            if long_ <= 0 or (long_ - short) / long_ < 0.25:
                return cand
    return arr


def _preferred_end(rwy, wind_dir_deg, wind_kts):
    """一条跑道上选"今天用哪一端"。

    有风：逆风分量最大的一端（cos(风来向 − 端航向) 最大）。
    静风：取航向落在 0~180 的那一端 —— 就是编号小的那一端（02 而不是 20、11 而不是 29），
    这也是真实机场静风时的默认主用方向。
    """
    ends = rwy.get("ends") or []
    if not ends:
        return None
    if wind_kts >= 3.0:
        return max(ends, key=lambda e: math.cos(
            math.radians(wind_dir_deg - float(e.get("hdg") or 0.0))))
    low = [e for e in ends if float(e.get("hdg") or 0.0) < 180.0]
    if low:
        return low[0]
    return sorted(ends, key=lambda e: float(e.get("hdg") or 0.0))[0]


class Schedule(object):
    def __init__(self, path, log=print):
        self.log = log
        self.path = path
        self.data = {}
        self.load()

    # ------------------------------------------------------------ 数据
    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self.data = json.load(f) or {}
        except Exception as exc:
            self.data = {}
            self.log("[SCH] 读不到跑道表 %s：%s（时刻表只能显示航班，不显示跑道）" % (self.path, exc))
            return
        n = sum(len(v.get("runways") or []) for v in self.data.values())
        self.log("[SCH] 跑道表载入 %d 个机场、%d 条跑道" % (len(self.data), n))

    def has(self, icao):
        return bool(self.data.get(icao))

    # ------------------------------------------------------------ 跑道选择
    def pick_runways(self, icao, wind_dir_deg, wind_kts):
        """返回 {'arr':端名, 'dep':端名, 'wind':'240/5', 'how':'说明'}。

        逆风分量 = cos(风来向 − 跑道端航向)：等于 1 表示正对着吹，最适合落地/起飞。
        到场和离场通常分用两条平行跑道（real world 的 segregated ops），
        所以第二条跑道的逆风分量只要不太差就分给离场。
        """
        block = self.data.get(icao) or {}
        rwys = block.get("runways") or []
        wind_txt = "%03d/%dkt" % (int(round(wind_dir_deg)) % 360, int(round(wind_kts)))
        if not rwys:
            return {"arr": "", "dep": "", "wind": wind_txt, "how": "该机场没有跑道数据"}

        picked = []
        for r in rwys:
            end = _preferred_end(r, wind_dir_deg, wind_kts)
            if not end:
                continue
            hdg = float(end.get("hdg") or 0.0)
            picked.append({"head": math.cos(math.radians(wind_dir_deg - hdg)),
                           "rwy": r, "end": end, "hdg": hdg})
        if not picked:
            return {"arr": "", "dep": "", "wind": wind_txt, "how": "跑道端数据不可用"}

        if wind_kts >= 3.0:
            picked.sort(key=lambda x: -x["head"])
            how = "逆风分量 %.2f" % picked[0]["head"]
        else:
            how = "静风，按最长跑道"          # runways.json 已按长度降序

        arr = picked[0]
        dep = _pair_end(arr, picked)
        return {"arr": arr["end"].get("name") or "", "dep": dep["end"].get("name") or "",
                "wind": wind_txt, "how": how}

    # ------------------------------------------------------------ 班次生成
    def build(self, icao, flights, date_str, now_min, wind_dir_deg=0.0, wind_kts=0.0,
              per_flight=2, routes=None):
        """生成一天的时刻表（按时刻排序）。flights 是池里该机场的条目列表。

        routes 是 config 的 [routes] 段；关掉它就不写航线列（其余照旧）。
        """
        rwy = self.pick_runways(icao, wind_dir_deg, wind_kts)
        rc = poolmod.routes_cfg(routes)
        rows = []
        for f in flights or []:
            if not isinstance(f, dict) or f.get("enabled") is False:
                continue
            cs = str(f.get("callsign") or "").strip()
            if not cs:
                continue
            state = str(f.get("state") or "").lower()
            if state == "overfly":
                continue
            dep = arr = ""
            if rc["enable"]:
                # 和画面用同一套规则：池里填了就用填的，没填按呼号派生
                dep, arr, _src = poolmod.route_for(
                    f, icao, ap.AIRPORTS, auto=rc["auto_for_legacy"])
            start = int(f.get("active_hour_start") or 0)
            end = int(f.get("active_hour_end") or 24)
            lo = max(0, start) * 60
            hi = min(24, max(end, start + 1)) * 60
            span = max(30, hi - lo)
            count = max(1, int(per_flight))
            base = {
                "callsign": cs,
                "airline": str(f.get("airline_icao") or cs[:3]),
                "ac": str(f.get("ac_type") or "?"),
                "cn": bool(f.get("is_cn")),
                "gate": str(f.get("note") or ""),
                "dep": dep,
                "arr": arr,
            }
            # 一天切成 count 段，每段里随机落一个班次：同一航班的两班不会挤在一起
            seg = max(30, span // count)
            if state == "approach":
                for k in range(count):
                    t = lo + k * seg + _rand("%s|%s|a%d" % (cs, date_str, k), 0, seg - 1)
                    rows.append(dict(base, min=min(t, hi - 1), kind=ARR,
                                     rwy=rwy.get("arr") or "", route=_leg(dep, icao)))
            elif state == "departure":
                for k in range(count):
                    t = lo + k * seg + _rand("%s|%s|d%d" % (cs, date_str, k), 0, seg - 1)
                    rows.append(dict(base, min=min(t, hi - 1), kind=DEP,
                                     rwy=rwy.get("dep") or "", route=_leg(icao, arr)))
            elif state == "gate":
                # 过站：先到场，停 45~90 分钟再离场（停留时间必须完整，不能被时段末端截断）
                for k in range(count):
                    stay = _rand("%s|%s|st%d" % (cs, date_str, k), 45, 90)
                    slot = max(1, min(seg, span) - stay)
                    t_in = lo + k * seg + _rand("%s|%s|in%d" % (cs, date_str, k), 0, max(0, slot - 1))
                    if t_in + stay > hi:
                        t_in = max(lo, hi - stay)
                    t_out = min(hi, t_in + stay)
                    rows.append(dict(base, min=t_in, kind=ARR,
                                     rwy=rwy.get("arr") or "", route=_leg(dep, icao)))
                    rows.append(dict(base, min=t_out, kind=DEP,
                                     rwy=rwy.get("dep") or "", route=_leg(icao, arr)))

        for r in rows:
            r["hhmm"] = _hhmm(r["min"])
            r["status"] = status_of(r["kind"], r["min"], now_min)
        rows.sort(key=lambda r: (r["min"], r["kind"]))
        return rows, rwy

    # ------------------------------------------------------------ 导出
    @staticmethod
    def to_csv(rows, icao, date_str, path):
        """导出 CSV（带 BOM，Excel 直接双击不乱码）。"""
        head = "时刻,方向,航班号,航司,机型,航线,跑道,状态\n"
        body = []
        for r in rows:
            body.append("%s,%s,%s,%s,%s,%s,%s,%s\n" % (
                r["hhmm"], KIND_LABEL.get(r["kind"], r["kind"]), r["callsign"],
                r["airline"], r["ac"], r.get("route") or "-", r["rwy"] or "-", r["status"]))
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                f.write(head)
                f.writelines(body)
            return True
        except Exception:
            return False


def page_for_now(rows, now_min, per_page):
    """"现在"落在全天时刻表的第几页，打开面板时直接定位到这里，玩家不用自己翻。

    所有班次都已经过去（比如凌晨看傍晚的表）就停在最后一页。
    """
    if not rows or per_page <= 0:
        return 0
    for i, r in enumerate(rows):
        if r.get("min", 0) >= now_min:
            return i // per_page
    return (len(rows) - 1) // per_page


def status_of(kind, t_min, now_min):
    """按当前时刻给班次一个状态。负数是已经过去的。"""
    d = t_min - now_min
    if kind == ARR:
        if d < -25:
            return "已落地"
        if d <= 15:
            return "进近"
        return "计划"
    if d < -20:
        return "已起飞"
    if d <= 20:
        return "离场"
    return "计划"
