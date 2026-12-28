# -*- coding: utf-8 -*-
"""从 apt.dat 抽出滑行道网络（节点 + 边），给"按滑行线滑行"用。

apt.dat 1100 版的真实结构（ZUUU 实测）：
    1200                            <- 滑行道段开始（空行，只是个标记）
    1201 <lat> <lon> <usage> <?>     <- 一个滑行节点，按出现顺序编号（每个机场从 0 起）
    1202 <a> <b> <type> <name>       <- 一条滑行道边，引用两个节点索引
    1300 <lat> <lon> <hdg> ... <name> <- 机位

所以只要按机场收集 1201 的顺序和 1202 的索引，就能拼出一张无向图，
飞机从机位推出、接上最近节点，就能沿真实滑行中心线走。

输出：plugin/data/taxiways.json
    {"ZUUU": {"nodes": [[lat, lon], ...], "edges": [[a, b, name], ...]}, ...}
"""
from __future__ import annotations

import io
import json
import os
import sys

APT = r"D:\steam\steamapps\common\X-Plane 12\Global Scenery\Global Airports\Earth nav data\apt.dat"
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "plugin", "data", "taxiways.json")

WANT = {
    "ZUUU", "ZUTF", "ZUCK", "ZPPP", "ZSPD", "ZSSS", "ZBAA",
    "ZBAD", "ZGGG", "ZGSZ", "ZLXY", "ZSNJ", "ZSHC", "ZHHH",
}


def parse_header(parts):
    """机场头：1 <elev> <rev> <dep> <icao> <name>。icao 是第 5 个字段。"""
    if len(parts) < 5:
        return None
    icao = parts[4].strip().upper()
    if len(icao) == 4 and icao.isalnum():
        return icao
    return None


def main():
    table = {}
    cur = None
    with io.open(APT, "r", encoding="latin-1", errors="replace") as f:
        for line in f:
            s = line.rstrip("\n")
            if not s:
                continue
            parts = s.split()
            code = parts[0]

            if code == "1":
                icao = parse_header(parts)
                if icao in WANT:
                    cur = icao
                    table.setdefault(icao, {"nodes": [], "edges": [], "_idx": {}})
                else:
                    cur = None
                continue

            if cur is None:
                continue

            if code == "1201" and len(parts) >= 3:
                # 1201 lat lon usage ...
                try:
                    lat = float(parts[1])
                    lon = float(parts[2])
                except ValueError:
                    continue
                idx = len(table[cur]["nodes"])
                table[cur]["nodes"].append([round(lat, 7), round(lon, 7)])
                continue

            if code == "1202" and len(parts) >= 3:
                # 1202 a b [type] [name]
                try:
                    a = int(parts[1])
                    b = int(parts[2])
                except ValueError:
                    continue
                name = parts[-1] if len(parts) >= 4 else ""
                if name in ("twoway", "oneside", "onesided", "both"):
                    name = ""
                table[cur]["edges"].append([a, b, name])
                continue

    # 清洗：去掉越界索引的边（数据里偶有错行），连着同一节点的边也丢掉
    out = {}
    for icao, d in table.items():
        n = len(d["nodes"])
        edges = []
        seen = set()
        for a, b, name in d["edges"]:
            if not (0 <= a < n and 0 <= b < n) or a == b:
                continue
            key = (min(a, b), max(a, b))
            if key in seen:
                continue
            seen.add(key)
            edges.append([key[0], key[1], name])
        if not edges:
            continue
        used = set()
        for a, b, _ in edges:
            used.add(a)
            used.add(b)
        out[icao] = {"nodes": d["nodes"], "edges": edges, "used": len(used)}

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))

    total_n = sum(len(v["nodes"]) for v in out.values())
    total_e = sum(len(v["edges"]) for v in out.values())
    print("写出 %s（%.1f KB）" % (OUT, os.path.getsize(OUT) / 1024.0))
    print("机场 %d 个，节点 %d，边 %d" % (len(out), total_n, total_e))
    for icao in sorted(WANT):
        if icao in out:
            d = out[icao]
            print("  %s 节点 %4d  边 %4d  连通节点 %4d"
                  % (icao, len(d["nodes"]), len(d["edges"]), d["used"]))
        else:
            print("  %s 没有滑行道数据" % icao)
    return 0


if __name__ == "__main__":
    sys.exit(main())
