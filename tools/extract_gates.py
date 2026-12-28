# -*- coding: utf-8 -*-
"""从 X-Plane 自带的 apt.dat 里抽出我们用的 14 个机场的「真实停机位」坐标。

为什么需要这个：
之前池里的 gate（停场）航班是用「方位 + 距离」绕着机场参考点随便转一圈生成的，
落点可能在跑道、草皮、滑行道上——看起来就像"飞机停在草地上"。现在改成读 apt.dat
里 1300 行（ramp start / gate）的真实经纬度和朝向，飞机才会真的停在廊桥位上。

apt.dat 里机场块的结构：
    1 <标高ft> <已废弃> <机场类型> <ICAO 或 0> <机场名...>
    1302 icao_code XXXX          ← 有的机场头部是占位号（如天府 = XZ0015），真实 ICAO 在这里
    1300 <lat> <lon> <朝向°> <机型限制 heavy/medium/small...> <机位名...>
    1301 ...  ← 开放式停机坪，不要
    1302 ...  ← 机库前，不要
每遇到一行 "1 ..." 就是换机场。

用法：
    python tools/extract_gates.py                 # 用默认 apt.dat 路径
    python tools/extract_gates.py --apt "路径"    # 指定别的 apt.dat
输出：plugin/data/gates.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, "plugin")

DEFAULT_APT = r"D:\steam\steamapps\common\X-Plane 12\Global Scenery\Global Airports\Earth nav data\apt.dat"

TARGETS = ("ZUUU", "ZUTF", "ZUCK", "ZPPP", "ZSPD", "ZSSS",
           "ZBAA", "ZBAD", "ZGGG", "ZGSZ", "ZLXY", "ZSNJ", "ZSHC", "ZHHH")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--apt", default=DEFAULT_APT, help="apt.dat 完整路径")
    args = ap.parse_args(argv)

    if not os.path.isfile(args.apt):
        print("找不到 apt.dat：%s" % args.apt)
        return 1

    found = {}
    cur = None
    lines = 0

    def flush(block):
        """机场块结束：确认真实 ICAO 后收下。"""
        if not block:
            return
        code = block["icao"] or block["hdr"]
        if code in TARGETS and code not in found and block["gates"]:
            found[code] = {"name": block["name"], "gates": block["gates"]}

    with open(args.apt, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            lines += 1
            p = line.split()
            if not p:
                continue
            if p[0] == "1" and len(p) >= 5:
                flush(cur)
                hdr = p[4].upper()
                cur = {"hdr": hdr,
                       "name": " ".join(p[5:]).strip(),
                       "icao": None,
                       # 占位号（如 XZ0015）先当候选，等 1302 icao_code 纠正
                       "keep": hdr in TARGETS,
                       "gates": []}
                continue
            if cur is None:
                continue
            if p[0] == "1302" and len(p) >= 3 and p[1] == "icao_code":
                code = p[2].upper()
                cur["icao"] = code
                if code in TARGETS:
                    cur["keep"] = True
                continue
            if not cur["keep"]:
                continue
            if p[0] == "1300" and len(p) >= 4:
                try:
                    lat = float(p[1])
                    lon = float(p[2])
                    hdg = float(p[3])
                except ValueError:
                    continue
                cur["gates"].append({
                    "lat": round(lat, 6),
                    "lon": round(lon, 6),
                    "heading": round(hdg, 1),
                    "size": (p[4] if len(p) > 4 else ""),
                    "name": (" ".join(p[5:]).strip() if len(p) > 5 else ""),
                })
    flush(cur)

    print("扫了 %d 行，命中 %d 个机场" % (lines, len(found)))
    out = {}
    for icao in TARGETS:
        item = found.get(icao)
        if not item:
            print("  %s 没找到（apt.dat 里可能没有这个机场块）" % icao)
            continue
        gates = item["gates"]
        # 去重（同一坐标出现在多个街区时会重复）
        seen = set()
        uniq = []
        for g in gates:
            key = (round(g["lat"], 5), round(g["lon"], 5))
            if key in seen:
                continue
            seen.add(key)
            uniq.append(g)
        out[icao] = {"name": item["name"], "gates": uniq}
        print("  %s %-22s %3d 个机位（去重前 %d）" % (icao, item["name"][:20], len(uniq), len(gates)))

    if not out:
        print("一个都没命中，检查 apt.dat 路径")
        return 1

    path = os.path.join(PLUGIN, "data", "gates.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("\n输出：%s" % path)
    print("合计 %d 个机场、%d 个机位" % (len(out), sum(len(v["gates"]) for v in out.values())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
