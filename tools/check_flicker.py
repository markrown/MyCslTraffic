# -*- coding: utf-8 -*-
r"""频闪检测：同一架飞机的高度被两个写者来回抢，就会"在两地之间频闪"。

用户实测：「处于进近程序的飞机依旧在地面和进近高度之间反复频闪式跳动」。

这条用例不猜原因，只做一件事：把真机的两条回调（每帧 ground_loop_cb、
每 0.5 秒 flight_loop_cb）按真实节奏跑起来（用假时钟加速），每帧记下
**每个实例真正被写下去的坐标**；只要同一架飞机的高度在若干帧内反复
上下大跳（幅度 > 300，来回 ≥ 3 次），就把它连同一串原始数据打出来。

用法：python tools\check_flicker.py [秒数]
      （默认模拟 180 秒虚拟时间，读的是 D 盘安装版，改完记得先同步）
"""
from __future__ import annotations

import importlib.util
import os

os.environ.setdefault("MYCSL_NO_LEASE", "1")  # 离线跑真实入口，但不去抢真机插件的单实例租约
import sys
import time as real_time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "plugin"))

import precheck_install as pc                       # noqa: E402  复用它的假 X-Plane


def load_pi():
    entry = os.path.join(pc.PYPLUGINS, "PI_MyCslTraffic.py")
    if not os.path.isfile(entry):
        raise SystemExit("[失败] 找不到已安装的入口：%s" % entry)
    sys.path.insert(0, pc.PYPLUGINS)
    spec = importlib.util.spec_from_file_location("PI_MyCslTraffic", entry)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, entry


class Clock(object):
    """只替换 time.time()：日志时间戳、perf_counter 等一律交回真模块。"""

    def __init__(self, t=1000.0):
        self.t = float(t)

    def time(self):
        return self.t

    def __getattr__(self, name):
        return getattr(real_time, name)


def main(seconds=180.0):
    xp = pc.make_fake_xp()
    state = xp._state
    pc.make_fake_imgui()
    xp.setWindowIsVisible = lambda windowID, visible=1: None
    xp.bringWindowToFront = lambda windowID: None
    xp.getWindowGeometry = lambda windowID: (24, 680, 464, 120)
    xp.getScreenSize = lambda: (1680, 1050)
    xp.setWindowTitle = lambda windowID, title: None

    mod, entry = load_pi()
    print("[1] 入口 %s" % entry)
    pi = mod.PythonInterface()
    pi.XPluginStart()
    _t = pi.cfg.setdefault("traffic", {}).setdefault("taxi", {})
    _t["enable"] = True
    _t["pushback_m"] = 12.0
    pi.XPluginEnable()
    state["menu_handler"](None, "master_on")
    print("    总开关=%s 机场=%s" % (pi.master, pi.mgr._ref_icao))

    # obj 是异步加载的，按真实节奏凑几轮才建得出实例
    for r in range(2, 9):
        xp._flush_async()
        pi.flight_loop_cb(0.5, float(r), r, None)
        if state["instances"]:
            break
    print("[2] 实例 %d 个，摘要：%s" % (len(state["instances"]), pi.mgr.summary_line()))

    # 从这一刻起用假时钟：18 分钟虚拟时间在几秒内跑完
    clock = Clock(1000.0)
    trafficmod = sys.modules.get("mytraffic.traffic")
    trafficmod.time = clock
    mod.time = clock

    frames = int(seconds * 60)
    hist = {}                       # cs -> [(frame, written, on_ground, writer)]
    writers = {}                    # cs -> 最近一次的写者标记
    bad = {}

    def sample(frame):
        for cs, rec in list(pi.mgr._flights.items()):
            insts = rec.get("insts") or []
            if not insts:
                continue
            info = state["instances"].get(insts[0])
            if not info or info.get("pos") is None:
                continue
            pos = info["pos"]
            val = float(pos[2]) if len(pos) > 2 else 0.0
            on_ground = bool(rec.get("on_ground"))
            # 一个实例每帧只会留下最后一次写入；用"每帧一个点"就能看出
            # 它是不是在两套坐标之间来回跳
            hist.setdefault(cs, []).append((frame, val, on_ground))

    for f in range(frames):
        clock.t += 1.0 / 60.0
        pi.ground_loop_cb(1.0 / 60.0, 1.0, 1, None)
        if f % 30 == 0:
            pi.flight_loop_cb(0.5, 1.0, 1, None)
        sample(f)

    # ---- 判据：同一架在 60 帧（1 秒）窗口里，高度来回变 ≥ 3 次、幅度 > 300
    for cs, series in hist.items():
        vals = [v for _f, v, _g in series]
        turns = 0
        last = 0
        amp = 0.0
        for a, b in zip(vals, vals[1:]):
            d = b - a
            if abs(d) < 300.0:
                continue
            amp = max(amp, abs(d))
            s = 1 if d > 0 else -1
            if last and s != last:
                turns += 1
            last = s
        if turns >= 3:
            bad[cs] = (turns, amp, series)

    # ---- 判据二：地面/空中标记翻来翻去 ----
    # 这架飞机的位置/高度可能一直很平滑，但"地面与否"被第二个写者每 0.5 秒
    # 改成 True 又改回 False：标签、地图图例、雷达点就跟着在"地面"和
    # "进近高度"之间翻——用户描述的正是这个。以前只盯高度，全漏掉了。
    def flips(seq):
        return sum(1 for a, b in zip(seq, seq[1:]) if a != b)

    if flips([0, 1, 0, 1, 0]) != 4:
        print("[4] 探测器自检：**失败**，地面/空中翻转计数不对")
        return 2

    flip_bad = {}
    for cs, series in hist.items():
        g = [1 if gg else 0 for _f, _v, gg in series]
        worst = 0
        for i0 in range(0, max(1, len(g) - 60), 30):
            worst = max(worst, flips(g[i0:i0 + 60]))
        if worst >= 2:
            flip_bad[cs] = (worst, series)

    print("[3] 模拟 %.0f 秒（%d 帧），跟踪 %d 架" % (seconds, frames, len(hist)))

    # 探测器自检：故意让两个写者抢同一架，[FLK] 必须真的打印出来——
    # 一个永远不报警的探测器等于没有，用户白跑一趟更糟。
    LOG = []
    pi.mgr.log = lambda s: LOG.append(s)
    for _i, (alt, writer) in enumerate([(3500.0, "每帧推进/空中"),
                                        (1700.0, "0.5秒刷新"),
                                        (3500.0, "每帧推进/空中")]):
        clock.t += 0.02
        pi.mgr._note_alt("SYN0001", alt, writer)
    got_flk = [s for s in LOG if "[FLK]" in s]
    if got_flk:
        print("[4] 探测器自检：[FLK] 正常报出 -> %s" % got_flk[0].split("] ", 1)[-1])
    else:
        print("[4] 探测器自检：**失败**，两个写者来回抢却没有报 [FLK]")
        print("    结论：报警器本身坏了，先修它再说别的")
        return 2

    if not bad and not flip_bad:
        print("    结论：没有任何一架在两个高度之间来回跳，也没有地面/空中标记翻转（正常）")
        return 0
    if flip_bad:
        print("    结论：%d 架的地面/空中标记在反复翻（标签会跟着闪）" % len(flip_bad))
        for cs, (worst, series) in sorted(flip_bad.items(), key=lambda kv: -kv[1][0])[:5]:
            print("  - %s 一秒内翻了 %d 次" % (cs, worst))
            for f, v, g in series[:16]:
                print("      %5d: %9.1f %s" % (f, v, "地面" if g else "空中"))
    if not bad:
        return 1
    print("    结论：%d 架在频闪" % len(bad))
    for cs, (turns, amp, series) in sorted(bad.items(), key=lambda kv: -kv[1][0])[:5]:
        print("  - %s 来回 %d 次，单跳最大 %.0f；原始序列（帧号:写入值/地面）"
              % (cs, turns, amp))
        shown = 0
        for f, v, g in series:
            print("      %5d: %9.1f %s" % (f, v, "地面" if g else "空中"))
            shown += 1
            if shown >= 24:
                break
    return 1


if __name__ == "__main__":
    secs = 180.0
    if len(sys.argv) > 1:
        try:
            secs = float(sys.argv[1])
        except ValueError:
            pass
    sys.exit(main(secs))
