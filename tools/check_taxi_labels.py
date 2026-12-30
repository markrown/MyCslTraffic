# -*- coding: utf-8 -*-
"""验证滑行航班标签：DEP/ARR 状态、实际起飞跑道、到达机位。

不打开 X-Plane：直接构造状态机状态和 rec，检查 ``map_items`` 取的是滑行中的
真实跑道/机位，再分别核对地图标签、座舱浮字、雷达标注三处文字。

用法：python tools\\check_taxi_labels.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, "plugin")
sys.path.insert(0, PLUGIN)

from mytraffic import config as cfgmod        # noqa: E402
from mytraffic import hud as hudmod           # noqa: E402
from mytraffic import maplayer as mapmod      # noqa: E402
from mytraffic import radar as radarmod       # noqa: E402
from mytraffic import traffic as trafficmod   # noqa: E402

FAIL = []


def check(name, ok, detail=None):
    print("  [%s] %s%s" % ("OK" if ok else "X", name,
                           "" if detail is None else " %s" % (detail,)))
    if not ok:
        FAIL.append(name)


class FakeXp(object):
    api = None
    simulate = True

    def read_wind(self):
        return 0.0, 0.0


def rec(state, on_ground, alt_ft, ac="A320"):
    return {
        "flight": {"state": state, "ac_type": ac, "lat": 30.58, "lon": 103.95,
                   "alt_ft": alt_ft, "alt_agl_ft": 0.0, "heading": 11.0},
        "pos": (30.58, 103.95), "local": (0.0, 495.0, -200.0),
        "cyc": True, "on_ground": on_ground, "alt_ft": alt_ft, "heading": 11.0,
    }


def main():
    cfg = cfgmod.load_config(PLUGIN)[0]
    mgr = trafficmod.TrafficManager(PLUGIN, cfg, FakeXp(), log=lambda s: None)
    dep_geom, _how = mgr._dep_runway_geom("ZUUU")
    arr_geom, _how = mgr._arr_runway_geom("ZUUU")
    print("[1] 状态机里的真实跑道 / 机位进入标签数据")
    check("ZUUU 离场真实跑道是 02L", dep_geom and dep_geom["name"] == "02L",
          (dep_geom or {}).get("name"))
    check("ZUUU 进近主跑道是 02R", arr_geom and arr_geom["name"] == "02R",
          (arr_geom or {}).get("name"))

    mgr._flights["CCA4102"] = rec("gate", True, 1625.0)
    mgr._taxi["CCA4102"] = {"kind": "dep", "mode": "taxi", "rwy": dep_geom,
                            "gate_name": "140"}
    mgr._flights["CCA4101"] = rec("approach", True, 1625.0)
    mgr._taxi["CCA4101"] = {"kind": "arr", "mode": "taxi_in", "rwy": arr_geom,
                            "gate_name": "105"}
    mgr._flights["CES0001"] = rec("gate", True, 1625.0)
    mgr._flights["CCA4103"] = rec("departure", False, 3000.0)
    mgr._taxi["CCA4103"] = {"kind": "dep", "mode": "climb", "rwy": dep_geom}
    mgr.last_report = {"airport": "ZUUU"}
    mgr._flights["CCA4102"]["flight"].update({"dep_icao": "ZUUU", "arr_icao": "ZLXY"})
    mgr._flights["CCA4101"]["flight"].update({"dep_icao": "ZBAA", "arr_icao": "ZUUU"})
    items = {it["callsign"]: it for it in mgr.map_items()}
    dep = items.get("CCA4102") or {}
    arr = items.get("CCA4101") or {}
    static = items.get("CES0001") or {}
    air = items.get("CCA4103") or {}
    check("离港滑行带 kind=dep、实际跑道 02L",
          dep.get("kind") == "dep" and dep.get("rwy") == "02L", dep)
    check("进港滑行带 kind=arr、已分配机位 105",
          arr.get("kind") == "arr" and arr.get("gate") == "105", arr)
    check("静态停机航班不带滑行 kind", static.get("kind") == "", static)
    check("离港 map_items 带航线 ZUUU-ZLXY",
          dep.get("route") == "ZUUU-ZLXY", dep.get("route"))
    check("进港 map_items 带航线 ZBAA-ZUUU",
          arr.get("route") == "ZBAA-ZUUU", arr.get("route"))

    print("[2] 地图标签")
    check("离港滑行：呼号 + DEP + 实际跑道",
          mapmod.MapLayer._text(dep) == "CCA4102  DEP RWY 02L",
          mapmod.MapLayer._text(dep))
    check("进港滑行：呼号 + ARR + 停机位",
          mapmod.MapLayer._text(arr) == "CCA4101  ARR GATE 105",
          mapmod.MapLayer._text(arr))
    check("静态停机仍写 GND",
          mapmod.MapLayer._text(static) == "CES0001  GND",
          mapmod.MapLayer._text(static))
    check("空中离场仍写高度、不写 DEP",
          mapmod.MapLayer._text(air) == "CCA4103  3000 ft",
          mapmod.MapLayer._text(air))

    print("[3] 座舱 3D 浮字第二行")
    sub = hudmod.Hud._sub
    check("离港滑行：机型 + DEP + 跑道 + 距离",
          sub(dep, 1.2) == "A320  DEP RWY 02L  1.2nm", sub(dep, 1.2))
    check("进港滑行：机型 + ARR + 机位 + 距离",
          sub(arr, 1.2) == "A320  ARR GATE 105  1.2nm", sub(arr, 1.2))
    check("静态停机：机型 + GND + 距离",
          sub(static, 1.2) == "A320  GND  1.2nm", sub(static, 1.2))
    check("空中：机型 + 高度 + 距离",
          sub(air, 1.2) == "A320  3000ft  1.2nm", sub(air, 1.2))

    print("[4] 雷达标注第二行")
    r_dep = radarmod.blip_lines({"callsign": "CCA4102", "state": "gate",
                                 "on_ground": True, "kind": "dep", "rwy": "02L",
                                 "type": "A320", "route": "ZUUU-ZSNJ"})
    r_arr = radarmod.blip_lines({"callsign": "CCA4101", "state": "gate",
                                 "on_ground": True, "kind": "arr", "gate": "105",
                                 "type": "A320", "route": "ZBAA-ZUUU"})
    r_gnd = radarmod.blip_lines({"callsign": "CES0001", "state": "gate",
                                 "on_ground": True, "type": "A320"})
    check("雷达离港：DEP RWY 02L", r_dep[1] == "DEP RWY 02L  A320", r_dep[1])
    check("雷达进港：ARR GATE 105", r_arr[1] == "ARR GATE 105  A320", r_arr[1])
    check("雷达静态停机仍写 GND", r_gnd[1] == "GND  A320", r_gnd[1])

    print("[5] 字段缺失时的兜底")
    check("没有机位只写 ARR",
          trafficmod.ground_label({"kind": "arr"}) == "ARR")
    check("没有跑道只写 DEP",
          trafficmod.ground_label({"kind": "dep"}) == "DEP")
    check("没有 kind 写 GND",
          trafficmod.ground_label({}) == "GND")

    print()
    if FAIL:
        print("FAIL %d 项：%s" % (len(FAIL), ", ".join(FAIL)))
        return 1
    print("OK：滑行标签的 DEP/ARR、实际跑道、到达机位在地图/浮字/雷达三处一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
