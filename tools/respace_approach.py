# -*- coding: utf-8 -*-
"""把现有池里"同跑道进近机"重新按 5 NM 间隔铺开（不重新生成池、不动呼号/航线）。

为什么要有这个一次性工具：`tools/seed_pools.py` 的 `align_approach_runway()`
已经把间距改成 5 NM 了，但已经发布的 `flight_pools/*.json` 还是旧的 3 NM 间距
（用户实测 3 海里不够，落地时前后两架还是贴得近）。重跑整个 seed_pools 会连呼号、
航线、涂装匹配一起变，风险太大；这里只改进近那几架的几何字段：

    dist（距跑道头）→ 5, 10, 15, 20, ... NM（每架 5 NM）
    lat/lon        → 五边延长线上对应点（横向偏出 0）
    alt_agl_ft     → 距离 × 318.3 ft（正好落在 3° 剖面上）
    alt_ft / heading / bearing / dist_nm 同步

其它航班（gate / overfly / departure 等）一个字段都不碰。

用法：python tools\\respace_approach.py [--dry]
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, "plugin")
POOLS = os.path.join(PLUGIN, "flight_pools")
sys.path.insert(0, PLUGIN)

from mytraffic import airports as ap          # noqa: E402

GLIDE_FT_PER_NM = 6076.0 * math.tan(math.radians(3.0))   # ≈318.3
SEP_NM = 5.0
# 队头摆 3 NM：一架在 3 NM 上接地前很正常，而"第一架就摆 5 NM"会让 20 NM 硬裁剪内
# 少掉一架（5/10/15/20 里最后那个的"距机场参考点"已经 20.x NM，会被裁掉）。
START_NM = 3.0


def primary_end(block):
    best = None
    for rwy in (block.get("runways") or []):
        ends = [e for e in (rwy.get("ends") or []) if e.get("lat") is not None]
        if not ends:
            continue
        length = float(rwy.get("length_m") or 0.0)
        if best is None or length > best[0]:
            best = (length, rwy, ends)
    if not best:
        return None
    ends = sorted(best[2], key=lambda e: float(e.get("hdg") or 0.0) % 360.0)
    return best[1], ends[0]


def main():
    dry = "--dry" in sys.argv
    with open(os.path.join(PLUGIN, "data", "runways.json"), "r", encoding="utf-8") as fh:
        runways = json.load(fh)
    changed = 0
    for name in sorted(os.listdir(POOLS)):
        if not name.endswith(".json") or name == "fallback_pool.json":
            continue
        icao = name[:-5]
        path = os.path.join(POOLS, name)
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
        flights = doc.get("flights") or []
        app = [f for f in flights if str(f.get("state") or "").lower() == "approach"]
        block = runways.get(icao) or {}
        pr = primary_end(block)
        ref = ap.AIRPORTS.get(icao)
        if not app or not pr or not ref:
            print("%-6s 跳过（进近 %d 架 / 跑道 %s / 机场表 %s）"
                  % (icao, len(app), bool(pr), bool(ref)))
            continue
        _rwy, end = pr
        thr = (float(end["lat"]), float(end["lon"]))
        hdg = float(end.get("hdg") or 0.0)
        ref_pt = (float(ref[2]), float(ref[3]))
        app.sort(key=lambda x: str(x.get("callsign") or ""))
        worst = 0.0
        prev = None
        for i, f in enumerate(app):
            d = START_NM + SEP_NM * i
            lat, lon = ap.offset_position(thr[0], thr[1], (hdg + 180.0) % 360.0, d)
            f["lat"], f["lon"] = lat, lon
            f["heading"] = hdg
            f["bearing"] = ap.bearing_deg(ref_pt[0], ref_pt[1], lat, lon)
            f["dist_nm"] = ap.haversine_nm(ref_pt[0], ref_pt[1], lat, lon)
            f["alt_agl_ft"] = round(d * GLIDE_FT_PER_NM / 100.0) * 100.0
            f["alt_ft"] = f["alt_agl_ft"]
            d_thr = ap.haversine_nm(thr[0], thr[1], lat, lon)
            if prev is not None:
                worst = max(worst, abs((d_thr - prev) - SEP_NM))
            prev = d_thr
            changed += 1
        if not dry:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
        print("%-6s %2d 架进近：%.1f → %.1f NM，间隔误差 %.3f NM%s"
              % (icao, len(app), START_NM, START_NM + SEP_NM * (len(app) - 1),
                 worst, "（dry）" if dry else ""))
    print("共重排 %d 条进近记录%s" % (changed, "（dry，未写盘）" if dry else ""))


if __name__ == "__main__":
    main()
