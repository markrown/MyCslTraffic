# -*- coding: utf-8 -*-
"""TCAS 喂目标逻辑自检（不需要 X-Plane）。

跑法：python tools/check_tcas.py
全部断言通过时最后打印 OK。
"""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "plugin"))

from mytraffic import tcas as tcasmod   # noqa: E402

FT = 0.3048
FAILS = []


def check(name, cond, extra=""):
    if cond:
        print("  ok   %s" % name)
    else:
        FAILS.append(name)
        print("  FAIL %s %s" % (name, extra))


class FakeXP(object):
    def __init__(self):
        self.vals = {}
        self.owner = None
        self.acquire_calls = 0
        self.release_calls = 0
        self.count = 0
        self.acquire_fail = False

    def findDataRef(self, name):
        return "dr:" + name

    def acquirePlanes(self, aircraft=None, callback=None, refCon=None):
        self.acquire_calls += 1
        if self.acquire_fail or self.owner:
            return 0
        self.owner = "me"
        return 1

    def releasePlanes(self):
        self.release_calls += 1
        self.owner = None

    def countAircraft(self):
        return (63, self.count, 4 if self.owner else 0)

    def setActiveAircraftCount(self, n):
        self.count = int(n)

    def setDatavi(self, dr, values, offset=0, count=-1):
        self.vals[dr] = list(values)

    def setDatavf(self, dr, values, offset=0, count=-1):
        self.vals[dr] = list(values)

    def setDatas(self, dr, value, offset=0, count=-1):
        self.vals.setdefault(dr, {})[offset] = value


class FakeLayer(object):
    def __init__(self, d=None):
        self.d = dict(d or {})

    def read_float(self, name, default=0.0):
        return float(self.d.get(name, default))


class FakeMgr(object):
    def __init__(self, items=None):
        self.items = list(items or [])

    def map_items(self):
        return [dict(i) for i in self.items]


PLAYER = {
    "sim/flightmodel/position/latitude": 30.578,
    "sim/flightmodel/position/longitude": 103.947,
    "sim/flightmodel/position/elevation": 500.0,
    "sim/flightmodel/position/true_psi": 0.0,
}

D = "dr:"
OVR = D + tcasmod._DR["override"]
BRG = D + tcasmod._DR["brg"]
DIS = D + tcasmod._DR["dis"]
ALT = D + tcasmod._DR["alt"]
MODES = D + tcasmod._DR["modeS"]
SSR = D + tcasmod._DR["ssr"]


def ac(cs, lat, lon, alt_ft, ground=False):
    return {"callsign": cs, "lat": lat, "lon": lon, "alt_ft": alt_ft,
            "heading": 0.0, "ac_type": "A320", "on_ground": ground, "local": None}


def main():
    print("[1] 默认关闭 + 抢控制权")
    xp = FakeXP()
    mgr = FakeMgr([ac("CCA101", 30.578, 103.947, 1625.0, True)])
    feed = tcasmod.TcasFeed(xp, mgr, FakeLayer(PLAYER), log=lambda m: None)
    check("出厂是关的", feed.enabled is False)
    check("关着时 update 返回 0", feed.update() == 0)
    check("关着时没抢控制权", xp.acquire_calls == 0)
    ok = feed.set_enabled(True)
    check("打开成功", ok is True and feed.enabled is True)
    check("抢了一次控制权", xp.acquire_calls == 1)
    check("写了 override_TCAS=1", xp.vals.get(OVR) == [1], xp.vals.get(OVR))
    check("开启时先清活动目标数", xp.count == 0)

    print("[2] 每帧写相对量：方位 / 距离 / 相对高度")
    lat10 = 30.578 + 10.0 / 60.0        # 正北 10 海里
    lat5 = 30.578 + 5.0 / 60.0          # 正北 5 海里（比上面近）
    mgr.items = [ac("CCA101", lat10, 103.947, 30000.0),
                 ac("UAE2205", lat5, 103.947, 1625.0, True)]
    n = feed.update()
    check("两个目标", n == 2, n)
    check("活动目标数=2", xp.count == 2, xp.count)
    brgs = xp.vals.get(BRG) or []
    diss = xp.vals.get(DIS) or []
    alts = xp.vals.get(ALT) or []
    check("方位数组长度 2", len(brgs) == 2, brgs)
    check("按距离由近到远（UAE 在前）", diss[0] < diss[1], diss)
    check("5nm 约 9260 m", abs(diss[0] - 9260) < 200, diss[0])
    check("10nm 约 18520 m", abs(diss[1] - 18520) < 300, diss[1])
    check("正北目标方位≈0", abs(brgs[0]) < 0.5 and abs(brgs[1]) < 0.5, brgs)
    check("地面目标相对高度≈0（1625ft 与标高一致）", abs(alts[0]) < 10, alts[0])
    check("30000ft 目标相对高度≈9140-500", abs(alts[1] - (30000 * FT - 500)) < 20, alts[1])

    print("[3] mode S 号稳定、唯一、非零")
    ids = xp.vals.get(MODES) or []
    check("两个目标各有 modeS", len(ids) == 2 and all(ids), ids)
    check("modeS 互不相同", len(set(ids)) == 2, ids)
    check("modeS 24bit 内", all(0 < i <= 0xFFFFFF for i in ids), ids)
    feed.update()
    check("第二帧 modeS 不变（否则 X-Plane 当新目标）",
          (xp.vals.get(MODES) or []) == ids, xp.vals.get(MODES))

    print("[4] 应答机模式：地面 GND / 空中 mode C，且绝不写 TA-RA")
    ssr = xp.vals.get(SSR) or []
    check("地面目标 ssr=5", ssr[0] == tcasmod.SSR_GND, ssr)
    check("空中目标 ssr=3", ssr[1] == tcasmod.SSR_MODE_C, ssr)
    check("没有 7（TA/RA）", 7 not in ssr, ssr)

    print("[5] 航向变化会改变相对方位")
    lay = FakeLayer(dict(PLAYER))
    lay.d["sim/flightmodel/position/true_psi"] = 90.0
    feed2 = tcasmod.TcasFeed(FakeXP(), mgr, lay, log=lambda m: None)
    feed2.set_enabled(True)
    feed2.update()
    b = feed2.xp.vals.get(BRG) or []
    check("机头朝东时正北目标方位≈-90", abs(b[1] + 90.0) < 1.0, b)

    print("[6] 63 个上限")
    many = [ac("T%03d" % i, 30.578 + i * 0.01, 103.947, 5000.0) for i in range(80)]
    mgr.items = many
    n = feed.update()
    check("截到 63", n == 63, n)
    check("活动目标数=63", xp.count == 63)
    check("数组长度 63", len(xp.vals.get(BRG) or []) == 63)
    check("留下的是最近的 63 架（最远那架不在）",
          max(xp.vals.get(DIS)) < tcasmod._haversine_m(30.578, 103.947,
                                                       30.578 + 0.79, 103.947),
          max(xp.vals.get(DIS)))

    print("[7] 关闭：放掉控制权")
    ok = feed.set_enabled(False)
    check("关闭返回 False", ok is False and feed.enabled is False)
    check("override_TCAS 归 0", xp.vals.get(OVR) == [0], xp.vals.get(OVR))
    check("活动目标数归 0", xp.count == 0)
    check("releasePlanes 调了一次", xp.release_calls == 1, xp.release_calls)
    check("关着时 update 不再写", feed.update() == 0)

    print("[8] 幂等")
    xp2 = FakeXP()
    f3 = tcasmod.TcasFeed(xp2, mgr, FakeLayer(PLAYER), log=lambda m: None)
    f3.set_enabled(True)
    f3.set_enabled(True)
    check("连开两次只抢一次", xp2.acquire_calls == 1, xp2.acquire_calls)
    f3.set_enabled(False)
    f3.set_enabled(False)
    check("连关两次只放一次", xp2.release_calls == 1, xp2.release_calls)

    print("[9] 控制权被联机插件占着 -> 拒绝开启且不写 override")
    xp3 = FakeXP()
    xp3.owner = "vatsim"
    logs = []
    f4 = tcasmod.TcasFeed(xp3, mgr, FakeLayer(PLAYER), log=logs.append)
    ok = f4.set_enabled(True)
    check("返回 False", ok is False and f4.enabled is False)
    check("没写 override", OVR not in xp3.vals, xp3.vals.get(OVR))
    check("日志里说清了原因", any("联机" in s or "控制权" in s for s in logs), logs)

    print("[10] 缺 dataref -> 干净失败")
    class BrokenXP(FakeXP):
        def findDataRef(self, name):
            return None
    f5 = tcasmod.TcasFeed(BrokenXP(), mgr, FakeLayer(PLAYER), log=lambda m: None)
    check("缺 dataref 时打不开", f5.set_enabled(True) is False and f5.enabled is False)
    check("也没去抢控制权", f5.xp.acquire_calls == 0)

    print("")
    if FAILS:
        print("FAILED %d: %s" % (len(FAILS), ", ".join(FAILS)))
        return 1
    print("OK 全部通过（%d 项断言组）" % 10)
    return 0


if __name__ == "__main__":
    sys.exit(main())
