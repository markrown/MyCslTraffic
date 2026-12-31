# -*- coding: utf-8 -*-
"""把 AI 航班画到 X-Plane 的默认地图上（M 键打开的本地地图），每架带航班号。

为什么不用 multiplayer 槽位（把飞机塞进 sim/multiplayer/position/planeN）：
1. 槽位只有 19 个（sim/operation/override/override_planepath 是 int[20]），塞不满 35 架；
2. 会和 swift / xPilot 这类联机插件抢槽位，谁先占谁赢，后设的被静默忽略；
3. X-Plane 会按槽位自己渲染一个模型，和我们用 XPLMInstance 画的 CSL 叠成"两架"；
4. 退出时必须无条件还原，漏掉一个 override 就在地图和 TCAS 上留下幽灵目标。

地图图层是纯"往上画"：不占槽位、不写任何 dataref、不影响 TCAS，
退出（或关掉开关）图层就消失，没有残留。代价是它只出现在地图上，不是 3D 世界里的实体。

API 事实（XPLM，已核实）：
- registerMapCreationHook(cb, refCon)：地图被创建时回调 (mapType, refCon)
- mapExists(mapType)：MAP_USER_INTERFACE / MAP_IOS
- createMapLayer(mapType, layerType, delete=, prep=, draw=, icon=, label=,
                 showToggle=, name=, refCon=)：地图不存在时返回 0
- mapProject(projection, lat, lon)：只在图层回调里有效
- drawMapLabel(layerID, text, x, y, orientation, rotationDegrees)
"""
from __future__ import annotations

import os
import time
import traceback

from .traffic import ground_label

MAP_ICON_FILE = "map_aircraft_black.png"
MAP_ICON_UI_WIDTH = 18.0       # 图标目标宽度（X-Plane 地图 UI 单位/像素量级）


class MapLayer(object):
    """XPLMMap 图层：给每架在飞的 AI 飞机画一个纯黑飞机图标 + 航班号标签。"""

    def __init__(self, xp_mod, mgr, log=print, enabled=True):
        self.xp = xp_mod
        self.mgr = mgr
        self.log = log
        self.enabled = bool(enabled)
        self.layer_id = None
        self._last_probe = 0.0
        self._warned = False
        self._drawn = 0
        self._icon_drawn = 0
        self._logged_once = False
        self._icon_logged_once = False
        self._icon_xp_path = None

    # ---------------------------------------------------------------- 安装
    def install(self):
        try:
            self.xp.registerMapCreationHook(self._on_map_created, None)
            self.log("[MAP] 已挂地图创建钩子（打开地图时自动挂上图层）")
        except Exception:
            self.log("[MAP] 挂地图钩子失败:\n%s" % traceback.format_exc())
        self._try_create()

    def poll(self):
        """工具循环里定期补建：插件在地图已打开后才启用时靠这里兜底。"""
        if self.layer_id or not self.enabled:
            return
        now = time.time()
        if now - self._last_probe < 2.0:
            return
        self._last_probe = now
        self._try_create()

    def _on_map_created(self, map_type, refcon):
        self.log("[MAP] 地图被创建：%s" % (map_type,))
        self.layer_id = None          # 旧图层已随上一张地图销毁
        self._try_create()

    def _try_create(self):
        if self.layer_id or not self.enabled:
            return
        try:
            if not self.xp.mapExists(self.xp.MAP_USER_INTERFACE):
                return
            self.layer_id = self.xp.createMapLayer(
                self.xp.MAP_USER_INTERFACE,
                self.xp.MapLayer_Markings,
                delete=self._on_delete,
                draw=self._on_draw,
                icon=self._on_icon,
                showToggle=1,
                name="MyCslTraffic 航班",
                refCon=None,
            )
            if self.layer_id:
                self.log("[MAP] 图层已创建（id=%s）：地图右上角的图层按钮里可勾选/取消"
                         % (self.layer_id,))
        except Exception:
            if not self._warned:
                self._warned = True
                self.log("[MAP] 创建地图图层失败：\n%s" % traceback.format_exc())

    def _on_delete(self, layer_id, refcon):
        self.log("[MAP] 图层已销毁（地图关闭）")
        self.layer_id = None

    def set_enabled(self, flag):
        self.enabled = bool(flag)
        if self.enabled:
            self._try_create()
        self.log("[MAP] 地图航班标签 %s" % ("开启" if self.enabled else "关闭"))

    def stats(self):
        return {"layer_id": self.layer_id, "enabled": self.enabled,
                "drawn": self._drawn, "icons": self._icon_drawn}

    # ---------------------------------------------------------------- 绘制
    def _on_draw(self, *args):
        # 真实回调签名以 XPLM 为准（pyi 里的类型提示不可靠）：
        # (layer, 若干 float, projection, refcon)
        if not self.enabled or len(args) < 3:
            return
        layer_id = args[0]
        projection = args[-2]
        try:
            items = self.mgr.map_items()
        except Exception:
            return
        if not items:
            self._drawn = 0
            return

        n = 0
        for it in items:
            try:
                pos = self.xp.mapProject(projection, it["lat"], it["lon"])
            except Exception:
                continue
            if not pos:
                continue
            try:
                self.xp.drawMapLabel(
                    layer_id, self._text(it), pos[0], pos[1],
                    self.xp.MapOrientation_UI, 0.0,
                )
                n += 1
            except Exception:
                pass
        self._drawn = n
        if n and not self._logged_once:
            self._logged_once = True
            self.log("[MAP] 首次成功画出 %d 个航班标签" % n)

    @staticmethod
    def _map_units_from_args(args):
        """从 icon 回调参数里取 mapUnitsPerUserInterfaceUnit。

        不同 XPPython3 版本可能把 bounds 作为 list 传入（7 个参数），也可能把
        bounds 的四个 float 摊平传入（10 个参数）；两种都兼容。
        """
        if len(args) >= 4 and isinstance(args[1], (list, tuple)):
            try:
                return float(args[3])
            except (TypeError, ValueError):
                return 0.0
        if len(args) >= 7:
            try:
                return float(args[6])
            except (TypeError, ValueError):
                return 0.0
        return 0.0

    def _icon_path(self):
        """X-Plane 的图标路径要相对 X-Plane 根目录（安装态就在插件 data 下）。"""
        if self._icon_xp_path:
            return self._icon_xp_path
        abs_path = os.path.join(self.mgr.plugin_dir, "data", MAP_ICON_FILE)
        path = abs_path
        root = getattr(self.mgr, "xplane_root", "") or ""
        if root:
            try:
                rel = os.path.relpath(abs_path, root)
                if not rel.startswith(".."):
                    path = rel
            except Exception:
                pass
        self._icon_xp_path = path.replace("\\", "/")
        return self._icon_xp_path

    def _on_icon(self, *args):
        """XPLMMap 图标回调：同一架飞机的纯黑轮廓，按真实航向旋转。"""
        if not self.enabled or len(args) < 3:
            return
        layer_id = args[0]
        projection = args[-2]
        try:
            items = self.mgr.map_items()
        except Exception:
            return
        if not items:
            self._icon_drawn = 0
            return
        map_units = self._map_units_from_args(args)
        width = MAP_ICON_UI_WIDTH * map_units if map_units > 0.0 else MAP_ICON_UI_WIDTH
        icon_path = self._icon_path()
        n = 0
        for it in items:
            try:
                pos = self.xp.mapProject(projection, it["lat"], it["lon"])
                if not pos:
                    continue
                heading = float(it.get("heading") or 0.0)
                north = 0.0
                north_fn = getattr(self.xp, "mapGetNorthHeading", None)
                if callable(north_fn):
                    try:
                        north = float(north_fn(projection, pos[0], pos[1]) or 0.0)
                    except Exception:
                        north = 0.0
                self.xp.drawMapIconFromSheet(
                    layer_id, icon_path, 0, 0, 1, 1,
                    pos[0], pos[1], self.xp.MapOrientation_Map,
                    (heading + north) % 360.0, width,
                )
                n += 1
            except Exception:
                continue
        self._icon_drawn = n
        if n and not self._icon_logged_once:
            self._icon_logged_once = True
            self.log("[MAP] 首次成功画出 %d 个飞机图标（纯黑，按航向旋转）" % n)

    @staticmethod
    def _text(it):
        # 地图标签走 X-Plane 自己的字体，但为跟面板/HUD 一致，这里也只用 ASCII
        cs = it.get("callsign") or "?"
        if it.get("on_ground"):
            return "%s  %s" % (cs, ground_label(it))
        alt = float(it.get("alt_ft") or 0.0)
        return "%s  %d ft" % (cs, int(round(alt / 100.0) * 100))
