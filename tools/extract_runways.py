# -*- coding: utf-8 -*-
"""从 X-Plane 的 apt.dat 里抽出我们这 14 个机场的真实跑道，给时刻表算"用哪条跑道"。

为什么需要：
时刻表光有航班号没用，玩家真正想知道的是"这班从哪条跑道走"。跑道端的真航向和位置
必须来自 apt.dat，不能按机场名称瞎猜。

apt.dat（X-Plane 12 的 v1200 格式）里，一条跑道是**一行 100**，两端数据内联在同一行：
    100 <宽度m> <道面> <肩> <平整度> <中线灯> <边灯> <自动方向> \\
        02R <lat> <lon> <elev> ... 20L <lat> <lon> <elev> ...
即「跑道端名 + 纬度 + 经度 + 标高」成组出现。这里只抓这四元组，别的标记位不用
（各版本含义变过，抓数字列不靠谱）。真航向由两端经纬度自己算，长度也一样，
所以不依赖那些可能被 X-Plane 改过含义的列。

用法：
    python tools/extract_runways.py                 # 默认 apt.dat 路径
    python tools/extract_runways.py --apt "路径"
输出：plugin/data/runways.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, "plugin")

DEFAULT_APT = r"D:\steam\steamapps\common\X-Plane 12\Global Scenery\Global Airports\Earth nav data\apt.dat"

TARGETS = ("ZUUU", "ZUTF", "ZUCK", "ZPPP", "ZSPD", "ZSSS",
           "ZBAA", "ZBAD", "ZGGG", "ZGSZ", "ZLXY", "ZSNJ", "ZSHC", "ZHHH")

# 跑道端名（02R / 20L / 36 / 09C…）+ 纬度 + 经度
END_RE = re.compile(r"\b(\d{2}[LCR]?)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)")


def bearing_deg(lat1, lon1, lat2, lon2):
    """A 指向 B 的真方位（0=正北，顺时针）。跑道端的航向就是"从本端向另一端"的方向。"""
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def dist_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def scan(apt_path):
    found = {}
    cur = None
    lines = 0
    with open(apt_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            lines += 1
            p = line.split()
            if not p:
                continue
            if p[0] == "1" and len(p) >= 5:
                flush(cur, found)
                hdr = p[4].upper()
                cur = {"hdr": hdr, "name": " ".join(p[5:]).strip(),
                       "icao": None, "keep": hdr in TARGETS, "rwy": []}
                continue
            if cur is None:
                continue
            if p[0] == "1302" and len(p) >= 3 and p[1] == "icao_code":
                code = p[2].upper()
                cur["icao"] = code
                if code in TARGETS:
                    cur["keep"] = True
                continue
            if not cur["keep"] or p[0] != "100":
                continue
            try:
                width = float(p[1])
            except (IndexError, ValueError):
                width = 0.0
            ends = []
            for m in END_RE.finditer(line):
                ends.append({"name": m.group(1),
                             "lat": float(m.group(2)),
                             "lon": float(m.group(3))})
            if len(ends) < 2:
                cur.setdefault("bad", []).append(line.strip()[:80])
                continue
            cur["rwy"].append({"width": width, "ends": ends[:2]})
    flush(cur, found)
    return found, lines


def flush(block, found):
    if not block:
        return
    code = block["icao"] or block["hdr"]
    if code in TARGETS and code not in found and block["rwy"]:
        found[code] = block


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--apt", default=DEFAULT_APT, help="apt.dat 完整路径")
    args = ap.parse_args(argv)

    if not os.path.isfile(args.apt):
        print("找不到 apt.dat：%s" % args.apt)
        return 1

    found, lines = scan(args.apt)
    print("扫了 %d 行，命中 %d 个机场" % (lines, len(found)))

    out = {}
    for icao in TARGETS:
        block = found.get(icao)
        if not block:
            print("  %s 没找到跑道" % icao)
            continue
        rwys = []
        seen = set()
        for r in block["rwy"]:
            a, b = r["ends"][0], r["ends"][1]
            key = tuple(sorted([a["name"], b["name"]]))
            if key in seen:
                continue
            seen.add(key)
            hdg = bearing_deg(a["lat"], a["lon"], b["lat"], b["lon"])
            length = dist_m(a["lat"], a["lon"], b["lat"], b["lon"])
            if length < 300.0:            # 明显是滑行道/误抓
                continue
            rwys.append({
                "ends": [
                    {"name": a["name"], "lat": round(a["lat"], 6), "lon": round(a["lon"], 6),
                     "hdg": round(hdg % 360.0, 1)},
                    {"name": b["name"], "lat": round(b["lat"], 6), "lon": round(b["lon"], 6),
                     "hdg": round((hdg + 180.0) % 360.0, 1)},
                ],
                "length_m": int(round(length)),
                "width_m": r["width"],
            })
        if not rwys:
            print("  %s 有 100 行但没解析出可用跑道（%d 行异常）"
                  % (icao, len(block.get("bad") or [])))
            continue
        rwys.sort(key=lambda x: -x["length_m"])      # 长的在前，无风时优先用最长
        out[icao] = {"name": block["name"], "runways": rwys}
        names = " ".join("%s/%s %dm" % (r["ends"][0]["name"], r["ends"][1]["name"], r["length_m"])
                         for r in rwys)
        print("  %s %-20s %s" % (icao, block["name"][:18], names))

    if not out:
        print("一个跑道都没解析出来，检查 apt.dat 路径")
        return 1

    path = os.path.join(PLUGIN, "data", "runways.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write("\n")
    total = sum(len(v["runways"]) for v in out.values())
    print("\n输出：%s\n合计 %d 个机场、%d 条跑道" % (path, len(out), total))
    return 0


if __name__ == "__main__":
    sys.exit(main())
