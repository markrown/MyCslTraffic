# -*- coding: utf-8 -*-
"""MyCslTraffic —— X-Plane 12 / XPPython3 本地航班池 AI 交通插件。

安装：XPPython3 只加载 PythonPlugins 顶层的 PI_*.py，所以是这种布局：
    <X-Plane 12>/Resources/plugins/PythonPlugins/
        PI_MyCslTraffic.py              ← 本文件（入口）
        MyCslTraffic/                   ← 资源目录（mytraffic 包、config.toml、航班池…）
如果整包放在 MyCslTraffic/ 里（开发态、所有东西同级）也能直接跑。

依赖：XPPython3 插件（Python 3）。只读取本机已安装的 X-CSL 模型，不联网、不下载。
"""
from __future__ import annotations

import os
import sys
import time
import traceback

_HERE = os.path.dirname(os.path.abspath(__file__))
# 资源目录：优先用同级的 MyCslTraffic 子目录（安装态），否则用本文件所在目录（开发态）
_DATA_DIR = _HERE
if not os.path.isdir(os.path.join(_DATA_DIR, "mytraffic")):
    _sub = os.path.join(_HERE, "MyCslTraffic")
    if os.path.isdir(os.path.join(_sub, "mytraffic")):
        _DATA_DIR = _sub

PLUGIN_DIR = _HERE
if _DATA_DIR not in sys.path:
    sys.path.insert(0, _DATA_DIR)
if PLUGIN_DIR not in sys.path:
    sys.path.insert(0, PLUGIN_DIR)

import xp  # noqa: E402  XPPython3

from mytraffic import config as cfgmod           # noqa: E402
from mytraffic import airports as airportsmod   # noqa: E402
from mytraffic import traffic as trafficmod     # noqa: E402
from mytraffic import xp_layer                   # noqa: E402
from mytraffic import panel as panelmod          # noqa: E402
from mytraffic import schedule as schedmod        # noqa: E402
from mytraffic import maplayer as maplayermod    # noqa: E402
from mytraffic import hud as hudmod              # noqa: E402
from mytraffic import tcas as tcasmod           # noqa: E402
from mytraffic import radar as radarmod        # noqa: E402

RELOAD_ITEMS = ("low", "medium", "high", "ultra")
LEVEL_LABEL = {
    "low": "低流量 (5 架)",
    "medium": "中流量 (15 架)",
    "high": "高流量 (25 架)",
    "ultra": "极高流量 (35 架)",
}


class PythonInterface(object):
    # ------------------------------------------------------------ 生命周期
    def XPluginStart(self):
        self.plugin_dir = _DATA_DIR
        # 离线自测时把 MCSL_LOG_DIR 指到临时目录，免得测试日志混进真机日志
        log_dir = os.environ.get("MCSL_LOG_DIR") or os.path.join(self.plugin_dir, "logs")
        try:
            os.makedirs(log_dir, exist_ok=True)
        except Exception:
            pass
        self.log_path = os.path.join(log_dir, "mytraffic.log")
        self._log_fh = None
        self.show_overlay = True      # 默认开状态行：它只依赖 drawString，用来判断绘制回调是否真的生效
        self.debug_shift = False      # 调试摆放：把当前所有飞机挪到玩家正前方，验证实例能不能渲染
        self._shift_logged = False
        self.draw_phase = None
        self.menu = None
        self.menu_items = []
        self.submenus = []
        self.last_update = 0.0
        self.enabled = False
        self.update_count = 0
        self.show_panel = True
        self.master = True            # 总开关：关掉后整插件静默（飞机清空、所有叠加层关）
        self._master_saved = None
        # 每帧地面推进的自计时（诊断用：判断卡顿是不是本插件造成的）
        self._gnd_cost = 0.0
        self._gnd_cost_max = 0.0
        self._gnd_calls = 0
        self._gnd_cost_at = 0.0

        self.cfg, self.cfg_source = cfgmod.load_config(self.plugin_dir)
        self.log("[INI] 配置来源 %s，档位 %s" % (self.cfg_source, self.cfg["traffic"].get("level")))
        # 出场默认关：进游戏先什么都不装，用户点菜单「总开关：恢复全部效果」才动起来。
        # 多人连飞（VATSIM/IVAO 等）时这插件会抢 AI 机位、抢 TCAS 目标，必须让它默认别开。
        _gen = self.cfg.get("general") or {}
        self.start_enabled = bool(_gen.get("start_enabled", False))
        self._startup_done = False

        self.layer = xp_layer.XpLayer(log=self.log)
        self.layer.init()
        # 必须在这里就把 CSL 的 libxplanemp/* 动画 dataref 注册好：
        # X-Plane 是在加载 obj 的那一刻绑定 ANIM 行的，晚于第一次 loadObject
        # 注册就彻底无效，起落架会永远收着（真机日志里两者差了整整一分钟）。
        try:
            self.layer.ensure_csl_datarefs()
        except Exception:
            self.log("[CSL] 预注册动画 dataref 异常:\n%s" % traceback.format_exc())

        self.mgr = trafficmod.TrafficManager(self.plugin_dir, self.cfg, self.layer, log=self.log)
        # 抢"唯一司机"：重载残留的旧实例就算回调还在，也会在下一秒自动让位
        try:
            self.mgr.claim_singleton()
        except Exception:
            self.log("[DUP] 单实例登记异常:\n%s" % traceback.format_exc())
        try:
            self.mgr.reload()
        except Exception:
            self.log("[INI] 初始化 CSL/航班池失败:\n%s" % traceback.format_exc())

        # 游戏内面板（imgui / xp_imgui 缺失时自动降级到屏幕文字 + CSV）
        self.panel = panelmod.Panel(log=self.log)
        try:
            self.panel.init()
        except Exception:
            self.log("[PANEL] 初始化异常:\n%s" % traceback.format_exc())

        # 进离港时刻表（跑道表只读一次；班次每 3 秒或时刻/风向变化才重算）
        self.sched = schedmod.Schedule(
            os.path.join(self.plugin_dir, "data", "runways.json"), log=self.log)
        self.sched_tab = "live"          # live / sched
        self.sched_page = None           # None = 自动定位到"现在"那一页
        self._sched_cache = {"key": None, "rows": [], "meta": {}}
        self.show_sched_text = False     # 面板不可用时，用屏幕文字直接摊开时刻表

        # 面板的数据源在窗口绘制回调里现取（真机每帧由 xp_imgui 驱动）
        try:
            self.panel.bind(self._panel_data, self._set_level,
                            self._toggle_overlay, self._toggle_motion, self._on_page)
        except Exception:
            self.log("[PANEL] 接线异常:\n%s" % traceback.format_exc())

        # 默认地图上的航班号标签（纯图层，不抢 multiplayer 槽位）
        self.maplayer = maplayermod.MapLayer(
            xp, self.mgr, log=self.log,
            enabled=bool(self.cfg.get("labels", {}).get("map", True)))
        try:
            self.maplayer.install()
        except Exception:
            self.log("[MAP] 初始化异常:\n%s" % traceback.format_exc())

        # 雷达窗口：以本机为中心、35 nm 同心圆 + 跑道线段 + 目标点/航向线/航班信息。
        # 和面板同一套 xp_imgui 窗口骨架，但画布是自绘的 draw list（不占文字布局）。
        _radar_cfg = self.cfg.get("radar", {}) or {}
        self.radar = radarmod.Radar(
            log=self.log,
            radius_nm=float(_radar_cfg.get("radius_nm", 35.0) or 35.0),
            ring_nm=float(_radar_cfg.get("ring_nm", 5.0) or 5.0),
            heading_line=bool(_radar_cfg.get("heading_line", True)),
            show_route=bool(_radar_cfg.get("show_route", True)),
            max_labels=int(_radar_cfg.get("max_labels", 20) or 20))
        try:
            self.radar.init()
            self.radar.bind(self._radar_data)
        except Exception:
            self.log("[RADAR] 初始化异常:\n%s" % traceback.format_exc())
        self.show_radar = bool(_radar_cfg.get("enable", False))

        # 座舱视野里的航班号浮字（三维坐标投影到屏幕，纯绘制，不改任何东西）
        labels_cfg = self.cfg.get("labels", {})
        self.hud = hudmod.Hud(
            xp, self.mgr, self.layer, log=self.log,
            enabled=bool(labels_cfg.get("screen", True)),
            max_nm=float(labels_cfg.get("screen_max_nm", 20.0)),
            max_labels=int(labels_cfg.get("screen_max_labels", 25)))

        # TCAS：把这些 AI 飞机喂成 X-Plane 的交通目标（G1000 / 地图 / 交通仪表）
        # 默认关（见 config.toml 里的说明）；打开要先抢 AI 飞机控制权，
        # 抢不到（多半是联机插件占着）就自己放弃，绝不硬抢。
        self.tcas = tcasmod.TcasFeed(xp, self.mgr, self.layer, log=self.log)
        self.tcas_on = bool(self.cfg.get("tcas", {}).get("enable", False))
        if self.tcas_on:
            try:
                self.tcas_on = self.tcas.set_enabled(True)
            except Exception:
                self.tcas_on = False
                self.log("[TCAS] 初始化开启异常:\n%s" % traceback.format_exc())

        return "MyCslTraffic", "MyCslTraffic.v1.0", "本地航班池 AI 交通（X-CSL，离线）"

    def _need_draw(self):
        """面板 / 状态行 / 航班号标签 / TCAS 喂数据，任一项需要就得有绘制回调。

        踩过的坑：以前只判断面板和状态行，用户把面板关掉之后，
        绘制回调就不再注册，3D 视野里的航班号标签一个字都画不出来。
        TCAS 目标必须每帧写（10 帧不写就被 X-Plane 丢掉），所以它也要挂在这上面。
        """
        if not self.master:
            return False
        return bool(self.show_panel or self.show_overlay
                    or getattr(self, "show_radar", False)
                    or (getattr(self, "hud", None) is not None and self.hud.enabled)
                    or (getattr(self, "tcas", None) is not None and self.tcas.enabled))

    # ------------------------------------------------------------ 总开关
    def _set_master(self, on):
        """一键关掉 / 恢复整个插件（幂等：重复点同一项不做事）。

        关：立刻清空所有 AI 飞机实例、停掉刷新、把面板/状态行/地图标签/座舱浮字一起关掉，
            连绘制回调都注销——此时插件对游戏的影响就是菜单本身。
        开：把关之前那几项的开关原样还原，并立刻刷一次，飞机马上回到机坪。

        为什么不直接 XPluginDisable：那样会把已加载的 obj 也卸载掉，再开要重新加载
        十几秒的模型；这里只销毁实例，obj 缓存留着，开关是即时的。

        **菜单绝不在运行期重建**（踩过的坑见下）：以前关了之后重建菜单想让文字跟上状态，
        结果 X-Plane 正在处理这个菜单项的点击时把菜单销毁了，重建出来的菜单收不到点击，
        表现就是"关了以后再也开不回来"。所以改成两个固定菜单项：「关闭全部」和「恢复全部」，
        文字永远不变、菜单永远不动，靠幂等保证点哪个都不会把状态弄坏。
        """
        on = bool(on)
        if on == bool(self.master):
            self.log("[UI] 总开关：已经是%s状态，忽略这次点击"
                     % ("开启" if on else "关闭"))
            return
        if not on:
            self._master_saved = {
                "panel": bool(self.show_panel),
                "overlay": bool(self.show_overlay),
                "hud": bool(getattr(self.hud, "enabled", False)),
                "maplayer": bool(getattr(self.maplayer, "enabled", False)),
                "tcas": bool(getattr(self.tcas, "enabled", False)),
                "radar": bool(getattr(self, "show_radar", False)),
            }
            self.master = False
            n = 0
            try:
                n = len(self.mgr._flights)
                self.mgr._clear_all()
            except Exception:
                self.log("[UI] 总开关清空飞机异常:\n%s" % traceback.format_exc())
            self.show_panel = False
            self.show_overlay = False
            self.show_sched_text = False
            self.show_radar = False
            try:
                self.panel.hide()
            except Exception:
                pass
            try:
                self.radar.hide()
            except Exception:
                pass
            try:
                self.hud.enabled = False
            except Exception:
                pass
            try:
                self.maplayer.set_enabled(False)
            except Exception:
                pass
            # TCAS 一定要在清飞机之前/之后立刻放掉控制权，否则 X-Plane 里
            # 还挂着 N 个不存在的目标，玩家仪表上会出现"幽灵交通"
            try:
                self.tcas.set_enabled(False)
            except Exception:
                self.log("[UI] 总开关关 TCAS 异常:\n%s" % traceback.format_exc())
            self.tcas_on = False
            self._unregister_draw()
            self.log("[UI] 总开关：已关闭（清掉 %d 架，面板/状态行/地图标签/座舱浮字/TCAS 全关）。"
                     "菜单里点「总开关：恢复全部效果」回来" % n)
            return
        s = self._master_saved or {}
        self.master = True
        self.show_panel = bool(s.get("panel", True))
        self.show_overlay = bool(s.get("overlay", True))
        try:
            self.hud.enabled = bool(s.get("hud", True))
        except Exception:
            pass
        try:
            self.maplayer.set_enabled(bool(s.get("maplayer", False)))
        except Exception:
            pass
        if s.get("tcas"):
            # 关之前 TCAS 是开的，恢复时再抢一次控制权（可能这次抢不到，那就保持关）
            try:
                self.tcas_on = self.tcas.set_enabled(True)
            except Exception:
                self.tcas_on = False
                self.log("[UI] 总开关恢复 TCAS 异常:\n%s" % traceback.format_exc())
        self._master_saved = None
        if self.show_panel:
            try:
                self.panel.show()
            except Exception:
                pass
        self.show_radar = bool(s.get("radar", False))
        if self.show_radar:
            try:
                self._ensure_radar()
            except Exception:
                self.log("[RADAR] 总开关恢复显示异常:\n%s" % traceback.format_exc())
        if self.enabled and self.draw_phase is None:
            self._register_draw()
        try:
            self._tick()          # 立刻刷一次，飞机不等下一个周期
        except Exception:
            self.log("[UI] 总开关恢复后刷新异常:\n%s" % traceback.format_exc())
        self.log("[UI] 总开关：已开启（恢复面板/状态行/标签，飞机已重新填充）")

    def XPluginEnable(self):
        self._build_menu()
        self._register_loop()
        self.enabled = True
        # 第一次启用按配置决定要不要真的开始装交通（默认 [general] start_enabled = false）。
        # 关着的时候走的就是总开关那条路径，所以菜单「恢复全部效果」能原样把它开起来。
        if not self._startup_done and not self.start_enabled and self.master:
            self._startup_done = True
            self.log("[INI] 默认启动关闭（[general] start_enabled = false）：这次不装交通、"
                     "不注册绘制回调。要开就点菜单「总开关：恢复全部效果」")
            try:
                self._set_master(False)
            except Exception:
                self.log("[INI] 启动时关掉总开关异常:\n%s" % traceback.format_exc())
        self._startup_done = True
        # 面板/状态行/航班号标签都挂在同一个 draw 回调上
        if self._need_draw():
            self._register_draw()
        self.log("[INI] 插件已启用，刷新间隔 %.2fs，交通面板 %s，雷达 %s"
                 % (self._interval(),
                    "开" if (self.show_panel and getattr(self.panel, "ok", False)) else "关",
                    "开" if (getattr(self, "show_radar", False)
                             and getattr(self.radar, "ok", False)) else "关"))
        self.log("[INI] 提醒：参与多人连飞（VATSIM / IVAO / Swift 等）时务必先关闭本插件，"
                 "它会和联机交通抢机位与 TCAS 目标")
        return 1

    def XPluginDisable(self):
        self.enabled = False
        self._unregister_loop()
        self._unregister_draw()
        self._destroy_menu()
        # TCAS：停用/退出前必须放掉 AI 控制权，否则联机插件或下次启动会拿不到
        try:
            self.tcas.set_enabled(False)
        except Exception:
            self.log("[STOP] 释放 TCAS 异常:\n%s" % traceback.format_exc())
        try:
            self.panel.delete()
        except Exception:
            pass
        try:
            self.radar.delete()
        except Exception:
            pass
        try:
            if getattr(self, "maplayer", None):
                self.maplayer.enabled = False     # 图层本身随地图消失，这里只是停掉绘制
        except Exception:
            pass
        try:
            self.mgr.shutdown()
        except Exception:
            self.log("[STOP] 清理实例异常:\n%s" % traceback.format_exc())
        self.log("[STOP] 插件已停用")

    def XPluginStop(self):
        self._destroy_menu()
        try:
            self.panel.delete()
        except Exception:
            pass
        try:
            self.radar.delete()
        except Exception:
            pass
        if self._log_fh:
            try:
                self._log_fh.close()
            except OSError:
                pass
            self._log_fh = None

    def XPluginReceiveMessage(self, inFrom, inMessage, inParam):
        return

    # ------------------------------------------------------------ 日志
    def log(self, msg):
        line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
        try:
            print(line)
        except Exception:
            pass
        if self._log_fh is None:
            try:
                os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
                self._log_fh = open(self.log_path, "a", encoding="utf-8")
            except OSError:
                self._log_fh = False
        if self._log_fh:
            try:
                self._log_fh.write(line + "\n")
                self._log_fh.flush()
            except OSError:
                pass

    # ------------------------------------------------------------ 菜单
    def _build_menu(self):
        # XPLM 的菜单模型：整个菜单一个 handler，菜单项的 refCon 用来区分点了哪一项。
        # 没有「给每项挂一个回调」的接口（xp.addMenuItem 根本不存在）。
        try:
            self.menu = xp.createMenu("MyCslTraffic", handler=self._menu_handler)
        except Exception:
            self.log("[UI] 创建菜单失败:\n%s" % traceback.format_exc())
            return
        if not self.menu:
            self.log("[UI] 创建菜单返回空，跳过菜单项")
            return
        # 总开关用两个固定菜单项，运行期绝不重建菜单：
        # 菜单项文字做不了动态（appendMenuItem 的文字是创建时定死的），
        # 之前试过"关了之后重建菜单让文字变"，结果 X-Plane 正在处理这个点击时
        # 菜单被销毁，重建出来的菜单收不到点击 —— 用户就说"关了再也开不回来"。
        # 为什么按功能分组：21 项平铺时总开关、流量、窗口、调试挤在一起，
        # 新用户很难一眼找到要点的东西；顶层只留最常用的启动/关闭，其余进子菜单。
        self._add_menu_item("master_on", "启动 / 恢复全部效果")
        self._add_menu_item("master_off", "关闭全部效果（清空飞机）")
        self._add_submenu("交通流量", [
            (lv, LEVEL_LABEL[lv]) for lv in RELOAD_ITEMS
        ])
        self._add_submenu("窗口与显示", [
            ("panel", "交通面板  显示 / 隐藏"),
            ("sched", "进离港时刻表  打开"),
            ("radar", "雷达窗口  显示 / 隐藏"),
            ("overlay", "屏幕状态行  显示 / 隐藏"),
            ("maplayer", "地图航班标签  显示 / 隐藏"),
            ("hud", "座舱航班浮字  显示 / 隐藏"),
        ])
        self._add_submenu("时刻表与工具", [
            ("sched_export", "导出当前机场时刻表 CSV"),
            ("motion", "飞机缓慢漂移  开 / 关"),
            ("tcas", "TCAS 交通目标  开 / 关"),
            ("reload", "重新载入配置 / CSL 索引"),
            ("dump", "把当前状态写进日志"),
        ])
        self._add_submenu("高级调整", [
            ("alt_up", "地面飞机抬高 5 ft"),
            ("alt_down", "地面飞机降低 5 ft"),
            ("alt_reset", "地面高度偏移归零"),
            ("shift", "调试：把飞机挪到眼前"),
        ])

    def _add_menu_item(self, key, label, menu=None):
        try:
            item = xp.appendMenuItem(menu or self.menu, label, key)
            if item is not None and item != -1:
                self.menu_items.append(item)
            else:
                self.log("[UI] 菜单项返回空: %s" % label)
        except Exception:
            self.log("[UI] 菜单项失败 %s:\n%s" % (label, traceback.format_exc()))

    def _add_submenu(self, title, entries):
        """在顶层菜单下建一个分组子菜单；建不出来就退回平铺，保证功能仍可达。"""
        parent = None
        try:
            parent = xp.appendMenuItem(self.menu, title, None)
        except Exception:
            parent = None
        sub = None
        if parent is not None and parent != -1:
            try:
                sub = xp.createMenu(title, self.menu, parent, handler=self._menu_handler)
            except Exception:
                self.log("[UI] 创建子菜单 %s 失败:\n%s" % (title, traceback.format_exc()))
                sub = None
        if sub:
            self.submenus.append(sub)
            for key, label in entries:
                self._add_menu_item(key, label, menu=sub)
            return
        # 子菜单不可用时宁可平铺到顶层，也不能让这些开关在界面上消失
        for key, label in entries:
            self._add_menu_item(key, label)

    def _menu_handler(self, menu_ref, item_ref):
        key = item_ref
        if key is None:
            return
        try:
            if key in RELOAD_ITEMS:
                self._set_level(key)
            elif key in ("master_off", "master_on"):
                # 幂等：点「关闭」而本来就关着、点「恢复」而本来就开着，都不会把状态弄坏
                self._set_master(key == "master_on")
            elif key == "reload":
                self._reload_all()
            elif key == "panel":
                self._toggle_panel()
            elif key == "radar":
                self._toggle_radar()
            elif key == "overlay":
                self._toggle_overlay()
            elif key == "maplayer":
                self._toggle_maplayer()
            elif key == "hud":
                self._toggle_hud()
            elif key == "tcas":
                self._toggle_tcas()
            elif key == "sched":
                self._open_sched()
            elif key == "sched_export":
                self._export_schedule()
            elif key == "motion":
                self._toggle_motion()
            elif key in ("alt_up", "alt_down"):
                self._nudge_alt(5.0 if key == "alt_up" else -5.0)
            elif key == "alt_reset":
                self._nudge_alt(None)
            elif key == "shift":
                self._toggle_shift()
            elif key == "dump":
                self._dump_state()
            else:
                self.log("[UI] 未知菜单项: %r" % (key,))
        except Exception:
            self.log("[UI] 菜单动作异常 %r:\n%s" % (key, traceback.format_exc()))

    def _destroy_menu(self):
        for sub in list(self.submenus):
            try:
                xp.destroyMenu(sub)
            except Exception:
                pass
        self.submenus = []
        try:
            if self.menu:
                xp.destroyMenu(self.menu)
        except Exception:
            pass
        self.menu = None
        self.menu_items = []

    def _set_level(self, level):
        self.cfg["traffic"]["level"] = level
        self.mgr.cfg["traffic"]["level"] = level
        self.log("[UI] 档位切换为 %s（上限 %d 架）"
                 % (level, cfgmod.level_limit(self.cfg, level)))
        self.last_update = 0.0   # 下一轮立刻刷新

    def _reload_all(self):
        try:
            self.cfg, src = cfgmod.load_config(self.plugin_dir)
            self.mgr.cfg = self.cfg
            self.mgr.reload()
            try:
                rc = self.cfg.get("radar", {}) or {}
                self.radar.configure(
                    radius_nm=float(rc.get("radius_nm", 35.0) or 35.0),
                    ring_nm=float(rc.get("ring_nm", 5.0) or 5.0),
                    heading_line=bool(rc.get("heading_line", True)),
                    show_route=bool(rc.get("show_route", True)),
                    max_labels=int(rc.get("max_labels", 20) or 20))
            except Exception:
                self.log("[RADAR] 重载参数异常:\n%s" % traceback.format_exc())
            self.log("[UI] 重载完成（%s）：CSL 条目 %d，保底池 %d 条"
                     % (src, len(self.mgr.csl_index.entries), len(self.mgr.fallback_pool)))
        except Exception:
            self.log("[UI] 重载失败:\n%s" % traceback.format_exc())

    def _toggle_overlay(self):
        self.show_overlay = not self.show_overlay
        if self.enabled and self.draw_phase is None:
            self._register_draw()
        self.log("[UI] 屏幕状态行 %s" % ("开启" if self.show_overlay else "关闭"))

    def _toggle_panel(self):
        self.show_panel = not self.show_panel
        self.show_sched_text = False        # 面板要显示时，屏幕文字版收起来，免得两份叠着
        if self.show_panel:
            self._ensure_panel(force=True)  # 面板以前被判定坏掉过，这里顺手复活它
        else:
            try:
                self.panel.hide()
            except Exception:
                pass
        if self.enabled and self.draw_phase is None:
            self._register_draw()
        self.log("[UI] 交通面板 %s%s"
                 % ("显示" if self.show_panel else "隐藏",
                    "" if getattr(self.panel, "ok", False) else "（本机 imgui 不可用）"))

    def _ensure_panel(self, force=False):
        """确保真窗口存在。force=True 时连"以前失败过"的面板也重建一次。"""
        if not self.show_panel:
            return False
        p = getattr(self, "panel", None)
        if p is None or not getattr(p, "ok", False):
            return False
        if p.win is None and force:
            try:
                p.revive()
            except Exception:
                self.log("[PANEL] 复活异常:\n%s" % traceback.format_exc())
        try:
            return bool(p.show())
        except Exception:
            self.log("[PANEL] 显示异常:\n%s" % traceback.format_exc())
            return False

    # ------------------------------------------------------------ 雷达窗口
    def _radar_geom(self):
        """雷达窗口摆在哪：贴屏幕右侧，宽高来自 ``[radar]`` 配置。

        X-Plane 的窗口几何是 XP 像素坐标、原点在**左下角**：(left, top, right, bottom)。
        读不到屏幕尺寸时按 1920x1080 摆，至少不会跑到屏幕外看不见。
        """
        cfg = self.cfg.get("radar", {}) or {}
        w = max(240, int(cfg.get("width", 440) or 440))
        h = max(240, int(cfg.get("height", 500) or 500))
        try:
            sw = int(self.layer.read_int("sim/graphics/view/window_width", 0) or 0)
            sh = int(self.layer.read_int("sim/graphics/view/window_height", 0) or 0)
        except Exception:
            sw = sh = 0
        if sw < 640 or sh < 480:
            sw, sh = 1920, 1080
        left = max(20, sw - w - 30)
        top = max(h + 20, sh - 40)
        return (left, top, left + w, top - h)

    def _ensure_radar(self, force=False):
        if not getattr(self, "show_radar", False):
            return False
        r = getattr(self, "radar", None)
        if r is None or not getattr(r, "ok", False):
            return False
        try:
            return bool(r.show(self._radar_geom()))
        except Exception:
            self.log("[RADAR] 显示异常:\n%s" % traceback.format_exc())
            return False

    def _toggle_radar(self):
        self.show_radar = not bool(getattr(self, "show_radar", False))
        if self.show_radar:
            if not self._ensure_radar(force=True):
                # 打不开窗口就把开关退回去，否则每次绘制回调都会白试一遍
                self.show_radar = False
                self.log("[RADAR] 窗口打不开（缺 imgui / xp_imgui），雷达不可用")
        else:
            try:
                self.radar.hide()
            except Exception:
                pass
        if self.enabled and self.draw_phase is None:
            self._register_draw()
        self.log("[RADAR] %s（%.0f NM，本机为中心）"
                 % ("显示" if self.show_radar else "隐藏",
                    getattr(self.radar, "radius_nm", 35.0)))

    def _radar_data(self):
        """雷达窗口每帧现取的数据：己机位置、本场跑道线段、在飞目标。"""
        lat, lon, ok = self._player_position()
        r = self.mgr.last_report or {}
        icao = r.get("airport")
        block = (self.sched.data or {}).get(icao) or {}
        hour = r.get("hour")
        if hour is None:
            hour = self._local_hour()
        hour = float(hour) % 24.0
        return {
            "lat": lat if ok else None, "lon": lon if ok else None,
            "airport": icao,
            "level": self.cfg["traffic"].get("level"),
            "clock": "%02d:%02d" % (int(hour), int((hour - int(hour)) * 60)),
            "flights": self.mgr.radar_items(),
            "runways": radarmod.runway_segments(block),
        }

    def _open_sched(self):
        """打开进离港时刻表：优先面板的「时刻表」页，面板不可用就摊在屏幕上。"""
        was_text = bool(self.show_sched_text)
        self.sched_tab = "sched"
        self.sched_page = None
        self.show_panel = True
        ok = self._ensure_panel(force=True)
        self.show_sched_text = not ok
        if self.show_sched_text and was_text:
            # 屏幕文字版没有按钮，再点一次菜单就是翻下一页
            self.sched_page = int(self.sched_page or 0) + 1
        if self.enabled and self.draw_phase is None:
            self._register_draw()
        if ok:
            self.log("[SCH] 打开时刻表（面板「时刻表」页）")
        else:
            self.log("[SCH] 面板不可用，时刻表直接画在屏幕上（菜单「导出时刻表 CSV」也能拿到文件）")

    def _toggle_maplayer(self):
        on = not self.maplayer.enabled
        self.maplayer.set_enabled(on)
        # 只改内存里的配置，不动 config.toml，免得覆盖你手改的其他项
        self.cfg.setdefault("labels", {})["map"] = on

    def _toggle_hud(self):
        on = not self.hud.enabled
        self.hud.set_enabled(on)
        self.cfg.setdefault("labels", {})["screen"] = on
        if on and self.enabled and self.draw_phase is None:
            self._register_draw()

    def _toggle_tcas(self):
        """TCAS 一键开关：把当前 AI 飞机当作交通目标喂给 X-Plane。

        打开时先抢 AI 飞机控制权（XPLMAcquirePlanes），抢不到就明说放弃——
        最常见的失败原因是同时在用 VATSIM/IVAO 这类联机插件，控制权在它们手里。
        """
        want = not bool(getattr(self.tcas, "enabled", False))
        ok = False
        try:
            ok = self.tcas.set_enabled(want)
        except Exception:
            self.log("[TCAS] 切换异常:\n%s" % traceback.format_exc())
        self.tcas_on = bool(ok)
        self.cfg.setdefault("tcas", {})["enable"] = bool(ok)
        if want and not ok:
            self.log("[TCAS] 没能打开（详见上面一行日志）；插件其它功能照常")
        elif ok:
            if self.enabled and self.draw_phase is None:
                self._register_draw()
            self.log("[TCAS] 已开启，当前 AI 飞机 %d 架会作为交通目标出现"
                     % len(getattr(self.mgr, "_flights", {})))
        else:
            self.log("[TCAS] 已关闭，X-Plane 里不再有本插件喂的交通目标")

    def _toggle_shift(self):
        self.debug_shift = not self.debug_shift
        self._shift_logged = False
        self.log("[UI] 调试摆放 %s"
                 % ("开启：所有飞机会排到你的机头正前方 170~900 米、离地 45 米"
                    if self.debug_shift else "关闭"))

    def _apply_shift(self):
        """把当前所有飞机排到玩家正前方，用来验证实例到底能不能渲染。"""
        lat, lon, ok = self._player_position()
        if not ok or not self.mgr._flights:
            return
        hdg = self.layer.read_float("sim/flightmodel/position/psi", 0.0) % 360.0
        base_ft = self.layer.read_float("sim/flightmodel/position/elevation", 0.0) * 3.28084 + 45.0
        first = None
        for i, (cs, rec) in enumerate(list(self.mgr._flights.items())):
            dist_nm = 0.09 + i * 0.04
            plat, plon = airportsmod.offset_position(lat, lon, hdg, dist_nm)
            if first is None:
                first = (cs, dist_nm)
            for inst in rec.get("insts") or []:
                self.layer.set_instance_position(inst, plat, plon, base_ft, hdg, 0.0, 0.0)
        if not self._shift_logged and first:
            self._shift_logged = True
            self.log("[DEBUG] 调试摆放生效：%d 架排在正前方，最近 %s %.0f 米，离地 45 米"
                     % (len(self.mgr._flights), first[0], first[1] * 1852.0))

    def _nudge_alt(self, delta):
        """地面飞机整体高度微调。delta=None 表示归零。

        为什么做成菜单旋钮：地形探针、机场参考标高、obj 几何原点三者任一出偏差，
        飞机就会埋进地里或浮在空中。与其在日志里猜，不如给你一个当场能拧的旋钮——
        点一下重摆一次，肉眼盯着调到刚贴地为止，数值会写回 config.toml 永久生效。
        """
        tcfg = self.cfg.setdefault("traffic", {})
        cur = float(tcfg.get("gate_alt_offset_ft", 0.0) or 0.0)
        new = 0.0 if delta is None else round(cur + float(delta), 2)
        tcfg["gate_alt_offset_ft"] = new
        self.mgr.cfg = self.cfg
        try:
            self._tick()          # 立刻重摆，不用等下一个刷新周期
        except Exception:
            self.log("[UI] 重摆失败:\n%s" % traceback.format_exc())
        self._save_offset_ft(new)
        self.log("[UI] 地面高度偏移 = %+0.1f ft" % new)

    def _save_offset_ft(self, val):
        """把 gate_alt_offset_ft 写回 config.toml，其它内容一字不动，写前先备份。"""
        path = os.path.join(self.plugin_dir, "config.toml")
        try:
            with open(path, "r", encoding="utf-8-sig") as fh:
                text = fh.read()
        except Exception as exc:
            self.log("[UI] 读 config.toml 失败（偏移只在本次运行生效）: %s" % exc)
            return
        try:
            with open(path + ".bak", "w", encoding="utf-8-sig") as fh:
                fh.write(text)
        except Exception:
            pass

        new_line = "gate_alt_offset_ft = %.2f" % val
        lines = text.splitlines()
        hit = False
        for i, ln in enumerate(lines):
            if ln.strip().startswith("gate_alt_offset_ft"):
                lines[i] = new_line
                hit = True
                break
        if not hit:
            # 没有这一行：插到 gate_group_exclusive / gate_nearby 之后，也就是 [traffic] 段里
            for i, ln in enumerate(lines):
                s = ln.strip()
                if s.startswith("gate_group_exclusive") or s.startswith("gate_nearby"):
                    lines.insert(i + 1, new_line)
                    hit = True
                    break
        if not hit:
            self.log("[UI] 没找到可插入的位置，偏移只在本次运行生效")
            return
        try:
            with open(path, "w", encoding="utf-8-sig") as fh:
                fh.write("\n".join(lines) + "\n")
            self.log("[UI] 已写入 config.toml（备份 config.toml.bak）")
        except Exception as exc:
            self.log("[UI] 写 config.toml 失败（偏移只在本次运行生效）: %s" % exc)

    def _toggle_motion(self):
        motion = self.cfg.setdefault("motion", {})
        cur = bool(motion.get("enable"))
        motion["enable"] = not cur
        self.mgr.cfg = self.cfg
        self.log("[UI] 缓慢漂移 %s" % ("关闭" if cur else "开启"))

    # ------------------------------------------------------------ 时刻表
    def _sim_date_str(self):
        """模拟世界的日期（本地时区）。X-Plane 用"距 2000-01-01 的天数"。"""
        days = self.layer.read_int("sim/time/local_date_days", -1)
        if days is not None and 0 < days < 200000:
            import datetime
            return (datetime.date(2000, 1, 1) + datetime.timedelta(days=int(days))).isoformat()
        t = time.localtime()
        return "%04d-%02d-%02d" % (t.tm_year, t.tm_mon, t.tm_mday)

    def _schedule_view(self):
        """面板要的时刻表数据：整天的行 + 当前页那一段。"""
        icao = (self.mgr.last_report or {}).get("airport") or ""
        now_min = int(self._local_hour() * 60) % (24 * 60)
        if not icao:
            return {"icao": "", "rows": [], "total": 0, "page": 0, "pages": 1}
        date_str = self._sim_date_str()
        wind_dir, wind_kts = self.layer.read_wind()
        key = (icao, date_str, now_min // 2, int(round(wind_dir)), int(round(wind_kts)))
        cache = self._sched_cache
        if cache.get("key") != key:
            try:
                rows, rwy = self.sched.build(
                    icao, self.mgr.pool_flights(icao), date_str, now_min, wind_dir, wind_kts,
                    routes=self.cfg.get("routes"))
            except Exception:
                self.log("[SCH] 生成时刻表异常:\n%s" % traceback.format_exc())
                rows, rwy = [], {}
            cache["key"] = key
            cache["rows"] = rows
            cache["meta"] = {"date": date_str, "rwy": rwy}
        rows = cache["rows"]
        pages = max(1, (len(rows) + panelmod.ROWS_PER_PAGE - 1) // panelmod.ROWS_PER_PAGE)
        if self.sched_page is None:
            # 第一次打开：直接定位到"现在"所在的那一页，不用玩家自己翻
            self.sched_page = schedmod.page_for_now(rows, now_min, panelmod.ROWS_PER_PAGE)
        page = max(0, min(int(self.sched_page), pages - 1))
        lo = page * panelmod.ROWS_PER_PAGE
        rwy = cache["meta"].get("rwy") or {}
        return {
            "icao": icao,
            "date": cache["meta"].get("date") or date_str,
            "rows": rows[lo:lo + panelmod.ROWS_PER_PAGE],
            "total": len(rows),
            "page": page,
            "pages": pages,
            "wind": rwy.get("wind") or "",
            "rwy_arr": rwy.get("arr") or "",
            "rwy_dep": rwy.get("dep") or "",
        }

    def _on_page(self, what):
        """面板顶部页签与时刻表翻页。"""
        if what in ("live", "sched"):
            self.sched_tab = what
            return
        view = self._schedule_view()
        pages = max(1, int(view.get("pages") or 1))
        cur = int(view.get("page") or 0)
        if what == "sched_prev":
            self.sched_page = (cur - 1) % pages
        elif what == "sched_next":
            self.sched_page = (cur + 1) % pages
        elif what == "sched_now":
            self.sched_page = None
            self.sched_page = int(self._schedule_view().get("page") or 0)

    def _export_schedule(self):
        """把当前机场当日时刻表导出成 CSV（带 BOM，Excel 双击直接看）。"""
        icao = (self.mgr.last_report or {}).get("airport") or ""
        if not icao:
            self.log("[SCH] 不在机场附近，没有可导出的时刻表")
            return
        date_str = self._sim_date_str()
        now_min = int(self._local_hour() * 60) % (24 * 60)
        wind_dir, wind_kts = self.layer.read_wind()
        rows, rwy = self.sched.build(
            icao, self.mgr.pool_flights(icao), date_str, now_min, wind_dir, wind_kts,
            routes=self.cfg.get("routes"))
        out_dir = os.path.join(self.plugin_dir, "logs")
        try:
            os.makedirs(out_dir, exist_ok=True)
        except Exception:
            pass
        path = os.path.join(out_dir, "时刻表_%s_%s.csv" % (icao, date_str))
        if schedmod.Schedule.to_csv(rows, icao, date_str, path):
            self.log("[SCH] 已导出 %d 班 → %s（跑道 到%s 离%s，风 %s）"
                     % (len(rows), path, rwy.get("arr") or "-", rwy.get("dep") or "-",
                        rwy.get("wind") or "-"))
        else:
            self.log("[SCH] 导出失败：%s" % path)

    _SCHED_STATUS_EN = {
        "已落地": "LANDED", "进近": "APPROACH", "计划": "SCHED",
        "已起飞": "DEPARTED", "离场": "DEPARTING",
    }

    def _draw_sched_text(self, y0=620):
        """把时刻表直接画在屏幕上（纯 ASCII 文字）。

        为什么留这条路：imgui 面板要 PyOpenGL + xp_imgui，任何一环出问题面板就看不见，
        而玩家真正要的是"能查到班次"。面板不可用时用 drawString 摊在屏幕上，一页 13 班，
        再点一次菜单「面板：打开进离港时刻表」就翻下一页。
        """
        try:
            v = self._schedule_view()
        except Exception:
            self.log("[SCH] 屏幕时刻表异常:\n%s" % traceback.format_exc())
            return
        blue = (0.62, 0.86, 1.0)
        white = (1.0, 1.0, 1.0, 0.92)
        dim = (0.74, 0.78, 0.84, 0.85)
        if not v.get("icao"):
            try:
                xp.drawString((1.0, 0.86, 0.4), 40, y0,
                              "SCHEDULE: not near an airport (need within 15 nm)")
            except Exception:
                pass
            return
        try:
            xp.drawString(blue, 40, y0 + 64,
                          "%s %s  %d flights   wind %s   RWY arr %s / dep %s"
                          % (v["icao"], v.get("date") or "", int(v.get("total") or 0),
                             v.get("wind") or "-", v.get("rwy_arr") or "-",
                             v.get("rwy_dep") or "-"))
            xp.drawString(dim, 40, y0 + 42,
                          "TIME   A/D  CALLSIGN   TYPE   ROUTE       RWY   STATUS")
            y = y0
            for r in (v.get("rows") or []):
                line = "%s  %s   %-8s   %-5s  %-10s  %-4s  %s" % (
                    r["hhmm"], "A" if r["kind"] == "ARR" else "D", r["callsign"],
                    r["ac"], r.get("route") or "-", r["rwy"] or "--",
                    self._SCHED_STATUS_EN.get(r["status"], r["status"]))
                xp.drawString(white, 40, y, line)
                y -= 18
            xp.drawString(dim, 40, y - 8,
                          "page %d/%d   menu \"open schedule\" again -> next page"
                          % (int(v.get("page") or 0) + 1, int(v.get("pages") or 1)))
        except Exception:
            self.log("[SCH] 屏幕时刻表绘制异常:\n%s" % traceback.format_exc())

    def _panel_data(self):
        """把当前状态整理成面板要的结构。"""
        r = self.mgr.last_report or {}
        hour = r.get("hour")
        if hour is None:
            hour = self._local_hour()
        hour = float(hour) % 24.0
        return {
            "airport": r.get("airport"),
            "clock": "%02d:%02d" % (int(hour), int((hour - int(hour)) * 60)),
            "shown": len(self.mgr._flights),
            "limit": int(r.get("limit") or cfgmod.level_limit(self.cfg)),
            "missing": len(r.get("csl_missing") or []),
            "csl": len(self.mgr.csl_index.entries),
            "flights": self.mgr.live_summary(20),
            "level": self.cfg["traffic"].get("level"),
            "overlay": self.show_overlay,
            "motion": bool(self.cfg.get("motion", {}).get("enable")),
            "tcas": ("ON %d tgt" % int(getattr(self.tcas, "_last_n", 0) or 0)
                     if getattr(self.tcas, "enabled", False) else "off"),
            "tab": self.sched_tab,
            "sched": self._schedule_view() if self.sched_tab == "sched" else {},
        }

    def _dump_state(self):
        r = self.mgr.last_report or {}
        self.log("[DUMP] 总开关 %s" % ("开" if self.master else "关"))
        self.log("[DUMP] %s" % self.mgr.summary_line())
        self.log("[DUMP] 明细: %s" % r)
        self.log("[DUMP] CSL 统计: %s" % self.mgr.csl_index.stats())

    # ------------------------------------------------------------ 主循环
    def _interval(self):
        try:
            return max(0.2, float(self.cfg["traffic"].get("update_interval_sec", 0.5)))
        except (TypeError, ValueError):
            return 0.5

    def _register_loop(self):
        self._unregister_loop()       # 先清一遍，避免重复注册同一回调（重复注册会每帧跑两遍）
        try:
            xp.registerFlightLoopCallback(self.flight_loop_cb, self._interval(), 0)
        except Exception:
            self.log("[LOOP] 注册主循环失败:\n%s" % traceback.format_exc())
        # 第二条：每帧推进正在滑行的飞机。
        # 主循环 0.5 秒一次是为了"选航班、打分、控数量"，那是重活；
        # 位置如果只跟着它更新，滑行就会半秒一跳，看着一顿一顿。
        # 注意 SDK 的规则：间隔 0 = 不调用（未激活），负数才是"隔几个循环调用一次"，
        # -1 = 下一个循环就调，也就是每帧。这里传 0 过，结果这条循环一次都没跑过。
        try:
            xp.registerFlightLoopCallback(self.ground_loop_cb, -1.0, 0)
        except Exception:
            self.log("[LOOP] 注册滑行循环失败:\n%s" % traceback.format_exc())

    def _unregister_loop(self):
        try:
            xp.unregisterFlightLoopCallback(self.flight_loop_cb, 0)
        except Exception:
            pass
        try:
            xp.unregisterFlightLoopCallback(self.ground_loop_cb, 0)
        except Exception:
            pass

    def ground_loop_cb(self, since_last, total, counter, refcon):
        """每帧推进地面滑行（返回 -1.0 = 下一个循环继续被调用）。

        只做"把已经在滑的几架往前挪"，没人在滑、总开关关着、插件被停用都直接返回，
        不给模拟器添负担。顺手量一下自己这一下花了多久：万一真机上平均耗时超过
        0.3 ms，就在日志里报一行——那说明卡顿是本插件自己造成的，不该再猜别的原因。

        返回值必须是负数：SDK 里返回 0 的意思是"以后别再调我了"（回调只是停在
        未激活状态、并不注销），总开关关一次就再也醒不过来。
        """
        if not self.enabled or not self.master:
            return -1.0
        if getattr(self.mgr, "duplicate", False):
            # 另一个实例正在跑：本实例彻底闭嘴，一架都不写（否则两个司机抢同一架）
            self.enabled = False
            self.master = False
            self.log("[DUP] 本实例已让位（不再写任何飞机），由另一个实例独占")
            return -1.0
        t0 = time.perf_counter()
        try:
            moved = self.mgr.tick_ground()
        except Exception:
            self.log("[GATE] 每帧推进滑行异常:\n%s" % traceback.format_exc())
            moved = 0
        try:
            # 天上那些"路过的"也走同一套：每帧一小步，而不是半秒跳一次
            moved += self.mgr.tick_air()
        except Exception:
            self.log("[GATE] 每帧推进空中航班异常:\n%s" % traceback.format_exc())
        cost = (time.perf_counter() - t0) * 1000.0
        self._gnd_cost += cost
        self._gnd_calls += 1
        if not self._gnd_cost_at:
            self._gnd_cost_at = t0
        elif t0 - self._gnd_cost_at >= 30.0:
            avg = self._gnd_cost / max(1, self._gnd_calls)
            if avg >= 0.3:
                self.log("[GATE] 每帧推进回调平均 %.2f ms / %d 次（30 秒），"
                         "单次最慢 %.2f ms——超过 0.3 ms 说明卡顿出在本插件"
                         % (avg, self._gnd_calls, self._gnd_cost_max))
            self._gnd_cost = 0.0
            self._gnd_calls = 0
            self._gnd_cost_max = 0.0
            self._gnd_cost_at = t0
        if cost > self._gnd_cost_max:
            self._gnd_cost_max = cost
        return -1.0

    def flight_loop_cb(self, since_last, total, counter, refcon):
        if not self.enabled:
            return -1.0      # 必须返回负数：返回 0 等于"以后别再调我"，会再也醒不过来
        try:
            self._tick()
        except Exception:
            self.log("[LOOP] 刷新异常:\n%s" % traceback.format_exc())
        return self._interval()

    def _tick(self):
        if not self.master:      # 总开关关着：不刷新、不生成、不摆放
            return
        hour = self._local_hour()
        lat, lon, ok = self._player_position()
        if not ok:
            return
        report = self.mgr.update(hour, lat, lon)
        self.update_count += 1
        if self.update_count <= 2 or self.update_count % 120 == 0:
            self.log("[RUN] %s" % self.mgr.summary_line())
        if self.update_count in (1, 10, 40):
            self._diag_dump(lat, lon)
        if self.debug_shift:
            self._apply_shift()
        try:
            self.maplayer.poll()
        except Exception:
            pass

    def _diag_dump(self, plat, plon):
        """真机刷新后打一份诊断：实例到底建没建、obj 到底加载完没有、坐标算得对不对。"""
        flights = self.mgr._flights
        insts = sum(len(r.get("insts") or []) for r in flights.values())
        ready = len(getattr(self.layer, "_ready_objs", {}) or {})
        loading = len(getattr(self.layer, "_loading", set()) or set())
        self.log("[DIAG] 玩家 %.5f/%.5f | 航班 %d 架 / 实例 %d 个 | obj 就绪 %d 加载中 %d"
                 % (plat, plon, len(flights), insts, ready, loading))
        for cs, r in list(flights.items())[:3]:
            f = r.get("flight") or {}
            pos = r.get("pos") or (plat, plon)
            # 正在起降循环里的那几架，高度在状态机里（r["alt_ft"]）；flight 里的
            # alt_ft 是池里的原始值，拿它打日志会看出"一直不降"的假象。
            alt_ft = float(r.get("alt_ft", f.get("alt_ft") or 0.0) or 0.0)
            if f.get("state") == "gate" and r.get("alt_ft") is None:
                g = self.mgr._ground_alt(pos[0], pos[1])
                if g is not None:
                    alt_ft = g + float(f.get("alt_agl_ft") or 0.0)
            loc = self.layer.world_to_local(pos[0], pos[1], alt_ft * 0.3048)
            self.log("[DIAG] %s %s/%s 部件 %d 状态 %s 高度 %.0fft 局部坐标 %s"
                     % (cs, f.get("airline_icao"), f.get("ac_type"),
                        len(r.get("insts") or []), f.get("state"), alt_ft,
                        ("%.1f, %.1f, %.1f" % loc) if loc else "算不出来"))

    def _local_hour(self):
        for name in ("sim/time/local_time_hr", "sim/cockpit2/clock_timer/local_time_hr"):
            v = self.layer.read_float(name, -1.0)
            if 0.0 <= v <= 24.0:
                return v
        return (time.localtime().tm_hour + time.localtime().tm_min / 60.0)

    def _player_position(self):
        lat = self.layer.read_float("sim/flightmodel/position/latitude", 999.0)
        lon = self.layer.read_float("sim/flightmodel/position/longitude", 999.0)
        if abs(lat) > 90.0 or abs(lon) > 180.0:
            return 0.0, 0.0, False
        return lat, lon, True

    # ------------------------------------------------------------ 绘制（面板 + 状态行）
    def _register_draw(self):
        # 只用真实存在的 phase 常量。以前试过不存在的 Phase_Modern / 数字 5，
        # 结果注册到了 Terrain 阶段：imgui 在 3D 投影下渲染，界面看不见，还会
        # 打乱 GL 状态连带影响场景里的模型。
        for phase_name in ("Phase_Window", "Phase_Modern3D"):
            phase = getattr(xp, phase_name, None)
            if phase is None:
                continue
            try:
                # after 必须是 0：以前传 1，注册虽然返回成功，但回调在 Phase_Window
                # 里根本没被调用——面板和 3D 标签全都画不出来，日志里却一直显示"注册成功"。
                ok = xp.registerDrawCallback(self.draw_cb, phase, 0, 0)
            except Exception as exc:
                self.log("[UI] 注册绘制回调 %s 异常: %s" % (phase_name, exc))
                continue
            if ok:
                self.draw_phase = phase
                self.log("[UI] 绘制回调注册于 %s" % phase_name)
                return
            self.log("[UI] 注册绘制回调 %s 被拒（返回 %r）" % (phase_name, ok))
        self.log("[UI] 绘制回调不可用（版本差异），面板与状态行都不会出现")

    def _unregister_draw(self):
        if self.draw_phase is None:
            return
        fn = getattr(xp, "unregisterDrawCallback", None)
        if callable(fn):
            try:
                fn(self.draw_cb, self.draw_phase, 0)
            except Exception:
                pass
        self.draw_phase = None

    # 注意：XPLM 的绘制回调是**三个参数**（phase, is_before, refCon），
    # xp.pyi 里写得很清楚 Callable[[XPLMDrawingPhase, int, Any], ...]。
    # 以前这里只写了两个参数，X-Plane 每帧调用都抛 TypeError，回调体一行都没执行，
    # 所以面板、状态行、航班号标签全部消失，日志里却只有"注册成功"。
    def draw_cb(self, *args):
        """XPLM 绘制的回调。

        踩过的大坑：签名必须**照抄 X-Python 3 实际传进来的参数个数**。
        本机是 XPPython3 4.7.1，它给回调传了 4 个位置参数
        （phase, is_before, refCon, 外加一个内部参数），以前按文档写三个参数，
        每帧都抛 `TypeError: draw_cb() takes 3 positional arguments but 4 were given`，
        异常被 XPPython3 吞进 XPPython3Log.txt，插件自己一无所知——
        表现出来就是"面板、状态行、机身上的航班号标签全都看不见，但日志说注册成功"。
        所以这里用 *args 全收，版本差异都吃得下。
        """
        phase = args[0] if args else None
        if not self.enabled:
            return 1
        if not self.master:
            # 总开关关着：一个字都不画（回调通常已经注销，这里再兜一层，
            # 万一注销失败也不会留下半截界面）
            return 1
        # 心跳：只要这行日志出现，就证明绘制回调真的在被 X-Plane 每帧调用。
        # 以前注册"成功"但 phase 写错时，回调一次都不来，界面还静悄悄没线索。
        self._draw_frames = getattr(self, "_draw_frames", 0) + 1
        if self._draw_frames in (1, 600):
            self._draw_diag()
        # 进场景头 5 秒在左下角写一行红字：一眼就能确认"绘制回调真的在跑、
        # drawString 真的能出字"。看不到这行字就说明问题在注册阶段，不在标签逻辑。
        if self._draw_frames < 600:
            try:
                xp.drawString((1.0, 0.25, 0.2), 10, 60,
                              "MCSL DRAW ACTIVE  %d" % self._draw_frames)
            except Exception:
                pass
        # 面板：真机上每帧的 new_frame/begin/render 由 xp_imgui 的窗口回调做，
        # 这里只保证窗口存在；只有"没有真窗口"（离线自检 / 缺 PyOpenGL）时才直绘一帧。
        if self.show_panel:
            if self.panel.win is None:
                self._ensure_panel()
            if self.panel.win is None:
                try:
                    self.panel.draw(self._panel_data(), self._set_level,
                                    self._toggle_overlay, self._toggle_motion, self._on_page)
                except Exception:
                    self.log("[PANEL] 绘制异常:\n%s" % traceback.format_exc())
        # 面板不可用时的兜底：把时刻表直接写在屏幕上（纯 ASCII，绝不依赖 imgui）
        if self.show_sched_text:
            self._draw_sched_text(620)
        # 雷达：窗口内容由 xp_imgui 的窗口绘制回调每帧自己画，这里只保证窗口存在
        if getattr(self, "show_radar", False):
            if getattr(self, "radar", None) is not None and self.radar.win is None:
                self._ensure_radar()
        # TCAS 目标必须每帧喂（X-Plane 对 10 帧没更新的目标直接丢弃），
        # 所以放在这个每帧都会跑的回调里，而不是 0.5 秒一次的 _tick 里
        if getattr(self, "tcas", None) and self.tcas.enabled:
            try:
                self.tcas.update()
            except Exception:
                self.log("[TCAS] 每帧喂目标异常:\n%s" % traceback.format_exc())
        if self.show_overlay:
            try:
                xp.drawString((0.85, 0.93, 1.0, 0.85), 10, 30, self.mgr.summary_line())
            except Exception:
                pass
        # 座舱视野里的航班号浮字（和状态行共用一个 draw 回调，在 Phase_Window）
        if getattr(self, "hud", None) and self.hud.enabled:
            try:
                plat, plon, ok = self._player_position()
                if ok:
                    self.hud.draw(plat, plon)
            except Exception:
                self.log("[HUD] 绘制异常:\n%s" % traceback.format_exc())
        return 1

    def _draw_diag(self):
        """绘制回调的心跳诊断：回调有没有被调用、窗口/相机读不读得到、标签画了几架。"""
        try:
            w = self.layer.read_int("sim/graphics/view/window_width", 0)
            h = self.layer.read_int("sim/graphics/view/window_height", 0)
            fov = self.layer.read_float("sim/graphics/view/field_of_view_deg", 0.0)
            cx = self.layer.read_float("sim/graphics/view/view_x", 0.0)
            cy = self.layer.read_float("sim/graphics/view/view_y", 0.0)
            cz = self.layer.read_float("sim/graphics/view/view_z", 0.0)
            chd = self.layer.read_float("sim/graphics/view/view_heading", 0.0)
            cpt = self.layer.read_float("sim/graphics/view/view_pitch", 0.0)
            lat, lon, ok = self._player_position()
            self.log("[DRAW] 第 %d 帧回调：phase=%s 面板=%s 状态行=%s 标签=%s "
                     "窗口=%sx%s 水平FOV=%.1f 相机=(%.0f,%.0f,%.0f) 朝向=%.0f/俯仰=%.0f "
                     "玩家=%s 上一帧标签数=%d"
                     % (self._draw_frames, self.draw_phase, self.show_panel,
                        self.show_overlay, getattr(self.hud, "enabled", None),
                        w, h, fov, cx, cy, cz, chd, cpt,
                        ("%.4f/%.4f" % (lat, lon)) if ok else "读不到",
                        getattr(self.hud, "drawn", 0)))
        except Exception:
            self.log("[DRAW] 诊断异常:\n%s" % traceback.format_exc())
