# -*- coding: utf-8 -*-
"""进离港时刻表 + 使用跑道。

玩家真正想知道的三件事：这班几点、是到场还是离场、走哪条跑道。
数据来源全部离线：

- 航班与机型 ← `flight_pools/<ICAO>.json` 里已有的航班池（所以时刻表里的航班号
  和你机坪上看到的飞机是同一批，不是另编一套）
- 跑道与航向 ← `data/runways.json`（由 `tools/extract_runways.py` 从 apt.dat 抽出）
- 用哪条跑道 ← 实时风算逆风分量；落地/进近固定在**主用跑道**（最长那条）的两个端之间
  换（02R ↔ 20L），静风时用编号小的那一端；起飞再问 `circuit.pick_dep_runway`，
  有合格的平行第二条跑道就分到那条（同端同向），没有就沿用主用跑道。
  时刻表必须和实际交通问同一套纯函数，否则面板写的跑道和画面上飞的对不上。

班次时刻用 `crc32(航班号|日期|第几班)` 生成，同一天同一航班永远同一时刻（可重复、可查），
换一天会重排——像真的时刻表每天不同，又不需要联网。

停机位航班（state=gate）这里当作"过站"处理：先给一个到场时刻，45~90 分钟后再给一个离场时刻。
"""
from __future__ import annotations

import json
import os
import zlib

from . import airports as ap
from . import circuit as ctmod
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

        这里**和实际交通问同一组函数**：落地用 `circuit.pick_end`，起飞用
        `circuit.pick_dep_runway`，所以表格写哪条落地、哪条起飞，画面上就真是那两条；
        没有合格平行第二跑道时 dep 和 arr 同名，和单跑道回退行为一致。
        """
        block = self.data.get(icao) or {}
        wind_txt = "%03d/%dkt" % (int(round(wind_dir_deg)) % 360, int(round(wind_kts)))
        if not (block.get("runways") or []):
            return {"arr": "", "dep": "", "wind": wind_txt, "how": "该机场没有跑道数据"}
        rwy, end, how = ctmod.pick_end(block, wind_dir_deg, wind_kts)
        if not rwy or not end:
            return {"arr": "", "dep": "", "wind": wind_txt, "how": how or "跑道端数据不可用"}
        arr_name = str(end.get("name") or "")
        dep_rwy, dep_end, dep_how = ctmod.pick_dep_runway(
            block, wind_dir_deg, wind_kts, rwy, end)
        if dep_rwy and dep_end:
            dep_name = str(dep_end.get("name") or "")
            how = "%s；落地 %s、起飞 %s（%s）" % (how, arr_name, dep_name, dep_how)
        else:
            dep_name = arr_name
            how = "%s；没有合格的平行第二跑道（%s），起飞也走 %s" % (
                how, dep_how, arr_name)
        return {"arr": arr_name, "dep": dep_name, "wind": wind_txt, "how": how}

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
