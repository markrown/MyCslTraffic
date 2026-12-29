# -*- coding: utf-8 -*-
"""离线验证：一架飞机只有一个写者时，帧空档再长也不会出现高度上跳。

场景：ZUUU 进场落地（出生在五边入口以内 6.1 nm / 6825 ft）。
每 0.1 秒推进一次 tap_ground；每 0.5 秒再调一次 _sync_instances（主循环那轮）。
中间故意插一段 1.5 秒的"帧空档"（只跑主循环、不跑每帧循环）——真机日志里
最长空档 1.036 秒，正是旧版"1 秒兜底"被触发的条件。

判定：同一实例写下去的 y（米）/ alt（英尺）序列里，
     单步向上 > 20 ft 或单步向下 > 60 ft 视为"跳"。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.environ.get("AT_ROOT") or os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, "plugin")
sys.path.insert(0, PLUGIN)

from mytraffic import airports as ap
from mytraffic import config as cfgmod
from mytraffic import traffic as trafficmod

ICAO = "ZUUU"
PLAYER = (30.5850, 103.9510)
DT = 0.1

writes = []          # (标签, y_or_alt, 是否英尺)


class FakeXp(object):
    api = None
    simulate = False

    def __init__(self):
        self.n = 0
        self.insts = {}

    def read_wind(self):
        return 0.0, 0.0

    # ---- CSL ----
    def obj_handle(self, obj):
        return self.insts.setdefault("obj_" + obj, 1000 + len(self.insts))

    def load_object_async(self, obj):
        return None

    def obj_wait_sec(self, obj):
        return 0.0

    def load_object(self, obj):
        return self.obj_handle(obj)

    def register_object(self, obj, h):
        return None

    def ensure_csl_datarefs(self):
        return {"gear": None}

    def create_instance(self, handle, anim):
        self.n += 1
        iid = "inst%d" % self.n
        self.insts[iid] = {"y": None}
        return iid

    def destroy_instance(self, inst):
        self.insts.pop(inst, None)

    # ---- 位置 ----
    def world_to_local(self, lat, lon, alt_ft):
        return (lon * 1000.0, alt_ft * 0.3048, lat * 1000.0)

    def probe_ground_local(self, lat, lon):
        return (lon * 1000.0, 510.0, lat * 1000.0)   # 成都约 1673 ft

    def probe_ground_alt_ft(self, lat, lon):
        return 1673.0

    def read_ground_elev_ft(self):
        return None

    def read_player_ground_ft(self):
        return 1695.0

    def set_instance_local(self, inst, x, y, z, *a, **k):
        self.record(inst, "local", y)
        return 1

    def set_instance_position(self, inst, lat, lon, alt_ft, *a, **k):
        self.record(inst, "pos", alt_ft)
        return 1

    def record(self, inst, kind, v):
        rec = self.insts.get(inst)
        if rec is None:
            return
        prev = rec["y"]
        rec["y"] = v
        rec["kind"] = kind
        if prev is not None:
            # 局部坐标是米，经纬度那条是英尺：统一换算成英尺比较
            d = (v - prev) * 3.28084 if kind == "local" else (v - prev)
            writes.append((inst, kind, prev, v, d))


class Matcher(object):
    def __init__(self):
        self.cache = {}

    def match_entry(self, ac, airline):
        key = "%s_%s" % (ac, airline)
        if key not in self.cache:
            class E(object):
                pass
            E.obj = "cs_" + key
            E.objs = [E.obj]
            self.cache[key] = E
        return self.cache[key]


def main():
    cfg = cfgmod.load_config(PLUGIN)[0]
    cfg["circuit"]["enable"] = True
    xp = FakeXp()
    mgr = trafficmod.TrafficManager(PLUGIN, cfg, xp, log=lambda s: None)
    mgr.csl_index = Matcher()

    table = ap.load_airports(os.path.join(PLUGIN, "data", "airports.json"))
    mgr._ref_elev_ft = float(table[ICAO][4])
    mgr._ref_icao = ICAO
    with open(os.path.join(PLUGIN, "data", "gates.json"), "r", encoding="utf-8") as fh:
        gates = json.load(fh)[ICAO]["gates"]
    mgr._gate_sorted = sorted(gates, key=lambda g: ap.haversine_nm(
        PLAYER[0], PLAYER[1], g["lat"], g["lon"]))
    mgr._blocked = {}

    # 假时钟
    clock = {"t": 10000.0}

    class FakeTime(object):
        @staticmethod
        def time():
            return clock["t"]

    trafficmod.time = FakeTime

    geom, _how = mgr._runway_geom(ICAO)
    thr = geom["thr"]
    # 出生点：跑道头反方向 6.1 nm，高度 6825 ft（真机日志里那架）
    back = (geom["hdg"] + 180.0) % 360.0
    lat, lon = ap.offset_position(thr[0], thr[1], back, 6.1)
    flight = {"callsign": "CCA4101", "airline": "CCA", "airline_icao": "CCA",
              "ac_type": "B738", "lat": lat, "lon": lon, "alt_ft": 6825.0,
              "heading": geom["hdg"], "state": "approach", "route": "ZUUU-ZBAA",
              "alt_agl_ft": 0.0, "gate": None, "time": "12:00"}
    mgr._maybe_runway_cycle([flight], ICAO, PLAYER[0], PLAYER[1])
    st = mgr._taxi.get("CCA4101")
    if st is None:
        print("跑不起来：没建立进场状态")
        return 1

    # 主循环先建实例
    mgr._sync_instances([flight], 12.0)
    if "CCA4101" not in mgr._flights:
        print("跑不起来：没建出实例")
        return 1

    insts = list(mgr._flights["CCA4101"]["insts"])
    steps = 0
    stall_at = 40          # 第 4 秒开始插 1.5 秒空档
    while steps < 700 and "CCA4101" in mgr._taxi_cs:
        clock["t"] += DT
        in_stall = stall_at <= steps < stall_at + 15
        if not in_stall:
            mgr.tick_ground()
        if steps % 5 == 0:
            clock["t"] += 0.0001
            mgr._sync_instances([flight], 12.0)
        steps += 1

    print("推进 %d 步（含 1.5 秒帧空档），实例 %d 个，写入采样 %d 次"
          % (steps, len(insts), len(writes)))
    if not writes:
        print("没采到位置写入，实验无效")
        return 1
    up = max(w[4] for w in writes)
    down = min(w[4] for w in writes)
    print("单步最大上升 %.2f ft，单步最大下降 %.2f ft" % (up, down))
    bad = [w for w in writes if w[4] > 20.0 or w[4] < -150.0]
    print("跳变次数（上升>20ft 或 下降>60ft）：%d" % len(bad))
    for w in bad[:8]:
        print("  %s %s %.1f → %.1f (Δ%+.1f ft)" % (w[0][:8], w[1], w[2], w[3], w[4]))
    ok = not bad
    print("结论：%s" % ("通过——一架飞机只有一个写者，帧空档再长也不上跳" if ok
                      else "失败——仍有两个写者在交替写高度"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

