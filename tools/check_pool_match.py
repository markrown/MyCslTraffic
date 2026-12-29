# -*- coding: utf-8 -*-
"""检查航班池里的每条航班能否在本机 CSL 包里拿到正确涂装。

输出三种结果：
    精确    机型 + 航司都对上
    降级    机型对，但涂装不是这家航司（会在游戏里显示别家的涂装）
    缺失    连这个机型都没有，插件会跳过这架飞机
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "plugin"))

from mytraffic import csl, pool  # noqa: E402

XP_ROOT = (os.environ.get("XP_ROOT")
           or (sys.argv[1] if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]) else "")
           or r"D:\steam\steamapps\common\X-Plane 12")
CSL_DIR = os.path.join(XP_ROOT, "Resources", "plugins", "IVAO_CSL", "CSL")
POOL_DIR = os.path.join(ROOT, "plugin", "flight_pools")


def main():
    idx = csl.scan_csl([CSL_DIR], log=lambda *a: None)
    print("CSL 条目 %d 条\n" % len(idx.entries))

    files = sorted(fn for fn in os.listdir(POOL_DIR) if fn.endswith(".json"))
    total = exact = degraded = missing = 0
    degrade_list, miss_list = [], []

    for fn in files:
        data, err = pool.load_pool(os.path.join(POOL_DIR, fn))
        if err:
            print("%-22s 读取失败：%s" % (fn, err))
            continue
        flights = data.get("flights") or []
        e = d = m = 0
        for f in flights:
            total += 1
            t = (f.get("ac_type") or "").upper()
            a = (f.get("airline_icao") or "").upper()
            entry = idx.match_entry(t, a)
            if not entry:
                m += 1
                missing += 1
                miss_list.append("%s %s|%s" % (f.get("callsign"), a, t))
            elif (entry.type_code or "").upper() == t and \
                    csl.normalize_airline(entry.airline or "") == csl.normalize_airline(a):
                e += 1
                exact += 1
            else:
                d += 1
                degraded += 1
                degrade_list.append("%s %s|%s -> 实际用 %s|%s"
                                    % (f.get("callsign"), a, t,
                                       entry.airline, entry.type_code))
        flag = "" if m == 0 and d == 0 else "   <-- 需注意"
        print("%-22s %3d 条   精确 %2d  降级 %2d  缺失 %2d%s"
              % (fn, len(flights), e, d, m, flag))

    print("\n合计 %d 条：精确 %d，降级 %d，缺失 %d" % (total, exact, degraded, missing))
    if degrade_list:
        print("\n---- 降级（涂装会被别的航司顶替）----")
        for line in degrade_list:
            print("  " + line)
    if miss_list:
        print("\n---- 缺失（游戏里看不到这架）----")
        for line in miss_list:
            print("  " + line)
    return 0 if missing == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
