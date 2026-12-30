# -*- coding: utf-8 -*-
"""时刻表与跑道选择的回归测试。

player 关心三件事，这里就钉这三件：
1. 跑道数据是不是真从 apt.dat 来的（长度、两端名字对得上真实的双流 02R/20L、02L/20R）；
2. 给什么风，落地端就在**主用跑道的两个端之间换**（逆风分量最大，静风用默认端），
   不跨到别的平行/斜交跑道上去；起飞再按 `circuit.pick_dep_runway` 分到同向的
   第二条平行跑道，没有就退回主跑道。表格里的跑道必须等于实际交通用的那两条
   （`circuit.pick_end` 与 `seed_pools.primary_end` 的落地规则仍然一致）；
3. 时刻表本身稳定、按时刻排序、过站航班先到后走、状态能对上"现在"。

用法：python tools/check_schedule.py
"""
from __future__ import annotations

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "plugin"))
sys.path.insert(0, HERE)

from mytraffic import circuit as cir           # noqa: E402
from mytraffic import schedule as sch          # noqa: E402
import seed_pools                              # noqa: E402  只为了对"主用跑道"规则

RUNWAYS = os.path.join(ROOT, "plugin", "data", "runways.json")

checks = 0
problems = []


def check(name, ok, detail=None):
    global checks
    checks += 1
    print("  [%s] %s%s" % ("OK" if ok else "X", name,
                           "" if detail is None else " %s" % (detail,)))
    if not ok:
        problems.append(name)


def main():
    print("[1] 跑道表")
    s = sch.Schedule(RUNWAYS, log=lambda m: None)
    check("14 个机场都有跑道", len(s.data) == 14, len(s.data))
    zuuu = s.data.get("ZUUU", {}).get("runways") or []
    names = sorted([zuuu[0]["ends"][0]["name"], zuuu[0]["ends"][1]["name"]]) if zuuu else []
    check("双流有两条平行跑道", len(zuuu) == 2, len(zuuu))
    check("双流 02R/20L 与 02L/20R",
          all(sorted([r["ends"][0]["name"], r["ends"][1]["name"]]) in
              (["02L", "20R"], ["02R", "20L"]) for r in zuuu),
          [[e["name"] for e in r["ends"]] for r in zuuu])
    check("双流跑道约 3600 m", all(3500 <= r["length_m"] <= 3700 for r in zuuu),
          [r["length_m"] for r in zuuu])
    hd = float(zuuu[0]["ends"][0]["hdg"]) if zuuu else 0.0
    check("02R 航向在 0~45°", 0.0 <= hd <= 45.0, hd)

    print("[2] 按风换端：落地走主跑道，起飞分到第二条平行跑道")
    r = s.pick_runways("ZUUU", 200.0, 8.0)
    check("风 200° → 用南向那一端（20L）", r["arr"] == "20L", r)
    check("风 200° 起飞走平行第二条（20R）", r["dep"] == "20R",
          "%s / %s" % (r["arr"], r["dep"]))
    r2 = s.pick_runways("ZUUU", 20.0, 8.0)
    check("风 020° → 换回北向那一端（02R）", r2["arr"] == "02R", r2)
    check("风 020° 起飞走平行第二条（02L）", r2["dep"] == "02L",
          "%s / %s" % (r2["arr"], r2["dep"]))
    r3 = s.pick_runways("ZUUU", 0.0, 0.0)
    check("静风 → 默认端（02R）", r3["arr"] == "02R", r3)
    check("静风起飞也分到第二条（02L）", r3["dep"] == "02L", r3)
    r4 = s.pick_runways("ZBAA", 350.0, 6.0)
    check("首都风 350° → 主跑道 01/19 的逆风端（01）", r4["arr"] == "01", r4)
    check("首都风 350° 起飞走同向平行跑道（36R）", r4["dep"] == "36R",
          "%s / %s" % (r4["arr"], r4["dep"]))
    bad = s.pick_runways("XXXX", 0.0, 0.0)
    check("没有跑道数据时安全返回空", bad["arr"] == "" and bad["dep"] == "", bad)

    # 真正的约束：不管什么风，选中的端都必须属于"主用跑道"，而且和池里铺五边用的端同规则。
    print("[2b] 换端不换跑道（14 个机场 × 12 个风向）")
    off_runway, off_seed, off_dep = [], [], []
    for icao, block in sorted(s.data.items()):
        rwy, low = cir.primary_runway(block)
        srwy, slow = seed_pools.primary_end(block)
        if not rwy or not srwy or low.get("name") != slow.get("name") \
                or float(rwy.get("length_m") or 0) != float(srwy.get("length_m") or 0):
            off_seed.append(icao)
        owned = set(str(e.get("name") or "") for e in (rwy.get("ends") or []))
        for wd in range(0, 360, 30):
            for wk in (0.0, 6.0):
                g, e, how = cir.pick_end(block, wd, wk)
                got = str((e or {}).get("name") or "")
                if not e or got not in owned:
                    off_runway.append((icao, wd, wk, got, sorted(owned)))
                elif s.pick_runways(icao, wd, wk)["arr"] != got:
                    off_runway.append((icao, wd, wk, "表格不一致 " + got, sorted(owned)))
                dr, de, _dh = cir.pick_dep_runway(block, wd, wk, rwy, e)
                want_dep = str((de or {}).get("name") or got)
                if s.pick_runways(icao, wd, wk)["dep"] != want_dep:
                    off_dep.append((icao, wd, wk, want_dep,
                                    s.pick_runways(icao, wd, wk)["dep"]))
    check("主用跑道与池的 primary_end 完全一致", not off_seed, off_seed)
    check("任何风向下都不跑到别的跑道上", not off_runway, off_runway[:3])
    check("任何风向下起飞跑道都与实际交通同一个判断", not off_dep, off_dep[:3])

    print("[3] 班次生成")
    flights = _fake_pool()
    rows, rwy = s.build("ZUUU", flights, "2026-12-28", 12 * 60, 200.0, 8.0)
    check("生成了够多的班次（5 个有效航班 × 2 班）", len(rows) >= 10, len(rows))
    check("按时刻排序", all(rows[i]["min"] <= rows[i + 1]["min"] for i in range(len(rows) - 1)))
    check("时刻都是合法 HH:MM", all(len(r["hhmm"]) == 5 and r["hhmm"][2] == ":" for r in rows),
          [r["hhmm"] for r in rows[:3]])
    check("每条都有跑道", all(r["rwy"] for r in rows), set(r["rwy"] for r in rows))
    check("到场用到场跑道、离场用离场跑道",
          all(r["rwy"] == (rwy["arr"] if r["kind"] == sch.ARR else rwy["dep"]) for r in rows))
    check("飞越航班不进时刻表", not any(r["callsign"] == "OVF9999" for r in rows))
    check("关掉的航班不进时刻表", not any(r["callsign"] == "OFF1234" for r in rows))

    rows2, _ = s.build("ZUUU", flights, "2026-12-28", 12 * 60, 200.0, 8.0)
    check("同一天两次生成完全一致",
          [r["hhmm"] for r in rows] == [r["hhmm"] for r in rows2])
    rows3, _ = s.build("ZUUU", flights, "2026-12-29", 12 * 60, 200.0, 8.0)
    check("换一天会重排",
          [r["hhmm"] for r in rows] != [r["hhmm"] for r in rows3])

    print("[4] 过站航班：先到、停一会儿、再走")
    gate_rows = [r for r in rows if r["callsign"] == "GATE001"]
    ins = [r for r in gate_rows if r["kind"] == sch.ARR]
    outs = [r for r in gate_rows if r["kind"] == sch.DEP]
    check("停场航班同时有到场和离场", len(ins) >= 1 and len(outs) >= 1,
          "%d 到 / %d 离" % (len(ins), len(outs)))
    if ins and outs:
        stay = outs[0]["min"] - ins[0]["min"]
        check("过站停留 45~90 分钟", 45 <= stay <= 90, stay)

    print("[5] 状态按当前时刻推算")
    now = 12 * 60
    check("20 分钟后的到港是计划", sch.status_of(sch.ARR, now + 20, now) == "计划")
    check("5 分钟后的到港是进近", sch.status_of(sch.ARR, now + 5, now) == "进近")
    check("10 分钟前的到港是落地", sch.status_of(sch.ARR, now - 10, now) == "进近")
    check("40 分钟前的到港是已落地", sch.status_of(sch.ARR, now - 40, now) == "已落地")
    check("10 分钟前的离场是离场", sch.status_of(sch.DEP, now - 10, now) == "离场")
    check("40 分钟前的离场是已起飞", sch.status_of(sch.DEP, now - 40, now) == "已起飞")
    check("状态已经写进行里", all(r["status"] for r in rows))

    print("[6] CSV 导出")
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "t.csv")
        ok = sch.Schedule.to_csv(rows, "ZUUU", "2026-12-28", path)
        check("导出成功", ok, path)
        with open(path, "rb") as f:
            raw = f.read()
        check("带 UTF-8 BOM（Excel 不乱码）", raw[:3] == b"\xef\xbb\xbf", raw[:3])
        text = raw.decode("utf-8-sig")
        lines = [l for l in text.splitlines() if l.strip()]
        check("行数对得上", len(lines) == len(rows) + 1, (len(lines), len(rows)))
        check("表头含跑道列", "跑道" in lines[0], lines[0])

    print()
    if problems:
        print("FAIL %d/%d 项不通过：" % (len(problems), checks))
        for p in problems:
            print("  - %s" % p)
        return 1
    print("OK：%d 项断言全部通过" % checks)
    return 0


def _fake_pool():
    """造一个小池子：进近 2、离场 2、停场 1、飞越 1、关掉的 1。"""
    def f(cs, state, start=0, end=24, enabled=True):
        return {"callsign": cs, "airline_icao": cs[:3], "ac_type": "A320",
                "state": state, "active_hour_start": start, "active_hour_end": end,
                "enabled": enabled, "is_cn": True}
    return [f("ARR0001", "approach", 6, 22), f("ARR0002", "approach", 6, 22),
            f("DEP0001", "departure", 6, 22), f("DEP0002", "departure", 6, 22),
            f("GATE001", "gate", 6, 22),
            f("OVF9999", "overfly"), f("OFF1234", "approach", enabled=False)]


if __name__ == "__main__":
    sys.exit(main())
