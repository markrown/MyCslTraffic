# -*- coding: utf-8 -*-
"""把 AI 飞机喂成 X-Plane 的 TCAS 交通目标（可开关）。

X-Plane 11.50 起的「TCAS 覆盖」接口（官方文档 Overriding TCAS and providing traffic information）：

1. 先用 ``XPLMAcquirePlanes``（传空模型列表，很快）拿到 AI 飞机控制权，**只有拿到才允许写**；
2. 把 ``sim/operation/override/override_TCAS`` 置 1；
3. 每个目标给一个唯一 24bit ``modeS_id``（ADS-B 的 hexcode），X-Plane 靠它跟踪同一架飞机；
4. 位置写「相对量」最省事：
   ``relative_bearing_degs``（相对本机真航向 ``true_psi``）、
   ``relative_distance_mtrs``、``relative_altitude_mtrs``（米，正数表示在本机之上）；
5. ``XPLMSetActiveAircraftCount(n)`` 告诉 X-Plane 现在有几个目标；
6. 目标必须**每帧**写，连续 10 帧不更新就被 X-Plane 丢弃；
7. 关掉时 ``override=0`` + ``XPLMReleasePlanes``，把 AI 控制权还回去。

注意：同一个目标只能选一种坐标写法，写了 ``relative_*`` 就不要再写 ``position/x|y|z``。

几个安全取舍：
- **默认关闭**。``acquirePlanes`` 拿不到控制权（例如用户正连着 VATSIM/IVAO）就直接放弃，
  绝不跟别人抢，也不影响插件其它功能。
- ``ssr_mode`` 只写 3（mode C）/5（GND），**不写 7（TA/RA）**：X-Plane 12.4.1 起
  mode C 目标只参与基础威胁判断，不会给玩家下发 RA 指令。这群飞机是"画面装饰"，
  不该让玩家的 TCAS 真的喊 descend。
- 目标数量按距离由近到远截到 63 个（接口上限），远处目标没必要占槽位。
"""
from __future__ import annotations

import math
import zlib

MAX_TARGETS = 63          # sim/cockpit2/tcas/targets/* 的上限
SSR_MODE_C = 3            # 空中：mode Charlie（有高度）
SSR_GND = 5               # 地面：mode S ground

_DR = {
    "override": "sim/operation/override/override_TCAS",
    "brg": "sim/cockpit2/tcas/indicators/relative_bearing_degs",
    "dis": "sim/cockpit2/tcas/indicators/relative_distance_mtrs",
    "alt": "sim/cockpit2/tcas/indicators/relative_altitude_mtrs",
    "modeS": "sim/cockpit2/tcas/targets/modeS_id",
    "ssr": "sim/cockpit2/tcas/targets/ssr_mode",
    "flight_id": "sim/cockpit2/tcas/targets/flight_id",
}


def mode_s_id(callsign):
    """从航班号推出稳定的 24bit mode S 号（同一架飞机每帧都一样，X-Plane 才认得出）。"""
    h = zlib.crc32((callsign or "?").encode("utf-8")) & 0xFFFFFF
    return h or 1          # 0 是无效值


def _haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp * 0.5) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl * 0.5) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


def _bearing_deg(lat1, lon1, lat2, lon2):
    """从点 1 看点 2 的真方位（0~360）。"""
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def _wrap180(deg):
    d = (deg + 180.0) % 360.0 - 180.0
    return d


class TcasFeed(object):
    def __init__(self, xp, mgr, layer, log=print):
        self.xp = xp
        self.mgr = mgr
        self.layer = layer
        self.log = log
        self.enabled = False
        self.owns_planes = False
        self._dr = {}
        self._last_n = -1
        self._said_flight_id = False

    # ---------------------------------------------------------------- dataref
    def _ref(self, key):
        if key in self._dr:
            return self._dr[key]
        dr = None
        try:
            dr = self.xp.findDataRef(_DR[key])
        except Exception:
            dr = None
        self._dr[key] = dr
        return dr

    # ---------------------------------------------------------------- 开关
    def set_enabled(self, on):
        """幂等开关。返回最终的开关状态（拿不到控制权时会是 False）。"""
        on = bool(on)
        if on == self.enabled:
            return self.enabled
        if not on:
            self._stop()
            return False
        return self._start()

    def _start(self):
        missing = [k for k in ("override", "brg", "dis", "alt", "modeS", "ssr")
                   if not self._ref(k)]
        if missing:
            self.log("[TCAS] 缺 dataref %s，TCAS 保持关闭" % ",".join(missing))
            return False
        try:
            got = self.xp.acquirePlanes([], None, None)
        except TypeError:
            try:
                got = self.xp.acquirePlanes([])
            except Exception:
                got = 0
        except Exception:
            got = 0
        if not got:
            who = "?"
            try:
                cfg, act, owner = self.xp.countAircraft()
                who = "当前有 %s 架 AI 被插件 %s 占着" % (act, owner)
            except Exception:
                pass
            self.log("[TCAS] 拿不到 AI 飞机控制权（%s）——多半是联机插件在用，TCAS 保持关闭，"
                     "其它功能不受影响" % who)
            return False
        self.owns_planes = True
        try:
            self.xp.setDatavi(self._ref("override"), [1], 0, 1)
            self.xp.setActiveAircraftCount(0)
        except Exception:
            self.log("[TCAS] 置 override_TCAS 失败，回滚")
            self._stop()
            return False
        self.enabled = True
        self._last_n = -1
        self.log("[TCAS] 已接管交通目标：AI 飞机会出现在 G1000 / 地图 / 交通仪表上"
                 "（mode C，不会给你发 RA 指令）")
        return True

    def _stop(self):
        if self.owns_planes:
            try:
                self.xp.setDatavi(self._ref("override"), [0], 0, 1)
            except Exception:
                pass
            try:
                self.xp.setActiveAircraftCount(0)
            except Exception:
                pass
            try:
                self.xp.releasePlanes()
            except Exception:
                pass
        if self.enabled or self.owns_planes:
            self.log("[TCAS] 已关闭：AI 控制权已还给 X-Plane / 联机插件")
        self.owns_planes = False
        self.enabled = False
        self._last_n = -1

    # ---------------------------------------------------------------- 每帧喂数据
    def update(self):
        """每帧都要调：X-Plane 对 10 帧没更新的目标直接丢弃。"""
        if not self.enabled:
            return 0
        try:
            items = self.mgr.map_items()
        except Exception:
            items = []
        plat = self.layer.read_float("sim/flightmodel/position/latitude", 0.0)
        plon = self.layer.read_float("sim/flightmodel/position/longitude", 0.0)
        pelev = self.layer.read_float("sim/flightmodel/position/elevation", 0.0)
        psi = self.layer.read_float("sim/flightmodel/position/true_psi", 0.0)
        if not plat and not plon:
            return 0

        rows = []
        for it in items:
            try:
                lat, lon = float(it["lat"]), float(it["lon"])
            except Exception:
                continue
            dist = _haversine_m(plat, plon, lat, lon)
            brg = _wrap180(_bearing_deg(plat, plon, lat, lon) - psi)
            dalt = float(it.get("alt_ft") or 0.0) * 0.3048 - float(pelev or 0.0)
            rows.append((dist, brg, dalt, it))
        rows.sort(key=lambda r: r[0])
        rows = rows[:MAX_TARGETS]
        n = len(rows)
        try:
            self.xp.setActiveAircraftCount(n)
            if n:
                self.xp.setDatavf(self._ref("brg"), [r[1] for r in rows], 0, n)
                self.xp.setDatavf(self._ref("dis"), [r[0] for r in rows], 0, n)
                self.xp.setDatavf(self._ref("alt"), [r[2] for r in rows], 0, n)
                self.xp.setDatavi(self._ref("modeS"),
                                  [mode_s_id(r[3].get("callsign")) for r in rows], 0, n)
                self.xp.setDatavi(self._ref("ssr"),
                                  [SSR_GND if r[3].get("on_ground") else SSR_MODE_C
                                   for r in rows], 0, n)
                self._write_flight_ids(rows, n)
        except Exception:
            import traceback
            self.log("[TCAS] 写目标失败:\n%s" % traceback.format_exc())
            return 0
        if n != self._last_n:
            self._last_n = n
            self.log("[TCAS] 目标数 %d（上限 %d）" % (n, MAX_TARGETS))
        return n

    def _write_flight_ids(self, rows, n):
        """flight_id 是 byte[512]，每目标 8 字节（7 字符 + 0）。可选字段，写不进去就算了。"""
        if self._said_flight_id:
            return
        dr = self._ref("flight_id")
        if not dr:
            self._said_flight_id = True
            return
        try:
            for i, r in enumerate(rows):
                cs = (r[3].get("callsign") or "")[:7]
                self.xp.setDatas(dr, cs, i * 8, 8)
            self._said_flight_id = True
        except Exception as exc:
            self._said_flight_id = True
            self.log("[TCAS] 写 flight_id 失败（不影响方位/距离/高度）：%s" % exc)
