# -*- coding: utf-8 -*-
"""起落架/灯光该按"离地多高"给，不是按"有没有 alt_agl_ft 这个字段"给。

真机上的毛病：所有不在起降循环里的飞机都放下了起落架——因为池里只有海拔 alt_ft，
没有 alt_agl_ft，缺省成 0 就被判成"贴地"（low=True）。这里钉住：

1. 巡航高度（30000 ft 海拔 / 本场 1625 ft）→ 起落架收起、襟翼 0；
2. 机位上的（state=gate）→ 起落架放下、发动机 0、只有航行灯；
3. 进近中（2500 ft 离地）→ 起落架放下、襟翼 0.8、着陆灯与频闪开；
4. 滑行中的（在 _taxi_cs）→ 起落架放下、滑行灯开、着陆灯关。

用法：python tools\\check_anim.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, "plugin")
sys.path.insert(0, PLUGIN)

from mytraffic import config as cfgmod          # noqa: E402
from mytraffic import traffic as trafficmod    # noqa: E402

REFS = ["libxplanemp/controls/gear_ratio",
        "libxplanemp/controls/flap_ratio",
        "libxplanemp/controls/slat_ratio",
        "libxplanemp/controls/speed_brake_ratio",
        "libxplanemp/controls/thrust_ratio",
        "libxplanemp/controls/nav_lites_on",
        "libxplanemp/controls/beacon_lites_on",
        "libxplanemp/controls/strobe_lites_on",
        "libxplanemp/controls/taxi_lites_on",
        "libxplanemp/controls/landing_lites_on"]

problems = []


class FakeXp(object):
    api = None
    simulate = True

    def read_wind(self):
        return 0.0, 0.0

    def ensure_csl_datarefs(self):
        return REFS


def values(mgr, flight, st=None, agl_ft=None, phase=None):
    tup = mgr._anim_values(flight, st, agl_ft, phase)
    return dict(zip([n.split("/")[-1] for n in REFS], tup))


def main():
    cfg = cfgmod.load_config(PLUGIN)[0]
    mgr = trafficmod.TrafficManager(PLUGIN, cfg, FakeXp(), log=lambda s: None)
    mgr._ref_elev_ft = 1625.0     # ZUUU

    cruise = {"callsign": "CCA1234", "airline_icao": "CCA", "ac_type": "B738",
              "state": "cruise", "alt_ft": 30000.0, "lat": 30.6, "lon": 103.9}
    v = values(mgr, cruise)
    if v["gear_ratio"] != 0.0:
        problems.append("巡航 30000 ft 还放着起落架（gear_ratio=%s）" % v["gear_ratio"])
    if v["flap_ratio"] != 0.0 or v["slat_ratio"] != 0.0:
        problems.append("巡航还带着襟翼/缝翼（flap=%s slat=%s）"
                        % (v["flap_ratio"], v["slat_ratio"]))
    if v["strobe_lites_on"] != 1.0:
        problems.append("巡航没开频闪")

    gate = dict(cruise, state="gate", alt_ft=1625.0)
    v = values(mgr, gate)
    if v["gear_ratio"] != 1.0:
        problems.append("机位上起落架没收（应该是放下的）")
    if v["thrust_ratio"] != 0.0:
        problems.append("机位上发动机还在转")
    if v["landing_lites_on"] != 0.0 or v["beacon_lites_on"] != 0.0:
        problems.append("机位上开着着陆灯/防撞灯")

    approach = dict(cruise, state="approach", alt_ft=4125.0)      # 离地 2500 ft
    v = values(mgr, approach)
    if v["gear_ratio"] != 1.0:
        problems.append("进近 2500 ft 离地却没放起落架")
    if v["flap_ratio"] < 0.5:
        problems.append("进近没放襟翼")
    if v["landing_lites_on"] != 1.0 or v["strobe_lites_on"] != 1.0:
        problems.append("进近没开着陆灯/频闪")

    taxi = dict(gate, state="approach")
    mgr._taxi_cs.add("CCA1234")
    v = values(mgr, taxi)
    if v["taxi_lites_on"] != 1.0:
        problems.append("滑行没开滑行灯")
    if v["landing_lites_on"] != 0.0:
        problems.append("机坪滑行还开着着陆灯")
    mgr._taxi_cs.discard("CCA1234")

    # 起降循环里的：抬轮爬过门限要收轮
    st = {"mode": "climb", "on_ground": False, "alt_ft": 6000.0,
          "rwy": {"field_ft": 1625.0}}
    v = values(mgr, {"callsign": "X", "state": "gate", "alt_ft": 1625.0}, st)
    if v["gear_ratio"] != 0.0:
        problems.append("爬出 3000 ft 离地还没收轮")

    # ---- 门限钉在 3000 ft AGL，且两边都留余量（不是"差不多 3000"）----
    band = dict(cruise, state="approach")
    v = values(mgr, dict(band, alt_ft=1625.0 + 3100.0))
    if v["gear_ratio"] != 0.0:
        problems.append("离地 3100 ft 就放下起落架了（门限应是 3000）")
    if v["landing_lites_on"] != 0.0:
        problems.append("离地 3100 ft 就开着陆灯了（门限应是 3000）")
    v = values(mgr, dict(band, alt_ft=1625.0 + 2900.0))
    if v["gear_ratio"] != 1.0:
        problems.append("离地 2900 ft 还没放起落架（门限应是 3000）")
    if v["flap_ratio"] < 0.5:
        problems.append("离地 2900 ft 进近没放襟翼")

    # ---- 每帧推进传进来的实时 AGL 要能压过池里那份出生高度 ----
    # （池里写 4500 ft 离地、实际已经下到 2500 ft，起落架必须已经放下）
    v = values(mgr, dict(band, alt_ft=1625.0 + 4500.0, alt_agl_ft=4500.0), None, 2500.0)
    if v["gear_ratio"] != 1.0:
        problems.append("实时离地 2500 ft 却没放起落架（还在用池里的出生高度）")

    # ---- 门限是可配的：进近门限调到 2000，2500 ft 就不该放轮 ----
    saved_down = mgr.cfg["traffic"].get("gear_down_agl_ft", None)
    mgr.cfg["traffic"]["gear_down_agl_ft"] = 2000.0
    v = values(mgr, dict(band, alt_ft=1625.0 + 2500.0, alt_agl_ft=2500.0))
    if v["gear_ratio"] != 0.0:
        problems.append("gear_down_agl_ft 调成 2000 后，离地 2500 ft 仍放下起落架（配置没生效）")
    if saved_down is None:
        mgr.cfg["traffic"].pop("gear_down_agl_ft", None)
    else:
        mgr.cfg["traffic"]["gear_down_agl_ft"] = saved_down

    # ---- 起飞侧：抬轮滑跑放轮 → 离地 250 ft 以上收轮（不能等到 3000）----
    rwy = {"field_ft": 1625.0}
    v = values(mgr, {"callsign": "X", "state": "gate", "alt_ft": 1625.0},
               {"mode": "takeoff", "on_ground": True, "alt_ft": 1625.0, "rwy": rwy})
    if v["gear_ratio"] != 1.0:
        problems.append("起飞滑跑时起落架是收着的")
    if v["flap_ratio"] < 0.2:
        problems.append("起飞滑跑没给襟翼")
    v = values(mgr, {"callsign": "X", "state": "gate", "alt_ft": 1625.0},
               {"mode": "climb", "on_ground": False, "alt_ft": 1625.0 + 200.0, "rwy": rwy})
    if v["gear_ratio"] != 1.0:
        problems.append("刚离地 200 ft 就收轮了（真机是确认正爬升率后再收，常见 100~500 ft）")
    v = values(mgr, {"callsign": "X", "state": "gate", "alt_ft": 1625.0},
               {"mode": "climb", "on_ground": False, "alt_ft": 1625.0 + 300.0, "rwy": rwy})
    if v["gear_ratio"] != 0.0:
        problems.append("离地 300 ft 还没收轮（起飞收轮门限 250 ft，别拖到 3000）")
    v = values(mgr, {"callsign": "X", "state": "gate", "alt_ft": 1625.0},
               {"mode": "climb", "on_ground": False, "alt_ft": 1625.0 + 1500.0, "rwy": rwy})
    if v["flap_ratio"] != 0.0:
        problems.append("爬过 1000 ft 离地还带着起飞襟翼")

    # ---- 复飞：按"确认正爬升率就收轮"走，不是按进近的 3000 ft ----
    v = values(mgr, dict(band, alt_ft=1625.0 + 150.0), None, 150.0, "go_around")
    if v["gear_ratio"] != 1.0:
        problems.append("复飞刚拉起（离地 150 ft）就收轮了")
    v = values(mgr, dict(band, alt_ft=1625.0 + 600.0), None, 600.0, "go_around")
    if v["gear_ratio"] != 0.0:
        problems.append("复飞爬过 250 ft 还挂着起落架")
    if v["flap_ratio"] > 0.2:
        problems.append("复飞 600 ft 离地还挂着进近襟翼 %.2f（应先收到 0.15）" % v["flap_ratio"])
    v = values(mgr, dict(band, alt_ft=1625.0 + 2800.0), None, 2800.0, "go_around")
    if v["gear_ratio"] != 0.0 or v["flap_ratio"] != 0.0 or v["landing_lites_on"] != 0.0:
        problems.append("复飞离地 2800 ft 仍当成进近（轮/襟翼/着陆灯没收）")
    # 状态机里走 go_around 模式时也要同一套口径
    v = values(mgr, {"callsign": "X", "state": "approach", "alt_ft": 1625.0},
               {"mode": "go_around", "on_ground": False, "alt_ft": 1625.0 + 800.0, "rwy": rwy})
    if v["gear_ratio"] != 0.0:
        problems.append("状态机复飞（mode=go_around）离地 800 ft 还挂着起落架")

    if problems:
        print("发现问题：")
        for p in problems:
            print("  - " + p)
        return 1
    print("OK：起落架/襟翼/灯光按离地高度给——进近 3000 ft 放轮、起飞离地 250 ft 收轮、"
          "机位放轮、滑行只开滑行灯；门限可配、实时高度优先")
    return 0


if __name__ == "__main__":
    sys.exit(main())
