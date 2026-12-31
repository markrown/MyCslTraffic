# -*- coding: utf-8 -*-
"""交通调度核心：选机场 → 选航班 → 管实例。

不直接碰 XPPython3 的 UI，只依赖 XpLayer 和 pool/csl 两个模块，
因此可以脱离 X-Plane 做离线自测（tools/selftest.py 就是这么用的）。
"""
from __future__ import annotations

import json
import math
import os
import time

from . import airports as ap
from . import circuit as ctmod
from . import config as cfgmod
from . import csl as cslmod
from . import pool as poolmod
from . import taxiways as twmod

# 进近段的高度变化率上限（真机的量级：客机进近下降 700~1200 ft/min，
# 追剖面时最多也就 2500 ft/min；以前用 1500 ft/s = 90000 ft/min，那是"砸下来"）。
# 这两个数直接决定观感：太大就是"高度上下跳"，太小会追不上剖面、最后high着落地。
DESCENT_FPM_IN = 2500.0     # 五边前段（飞向五边入口）允许的最大下降率
DESCENT_FPM_CR = 2600.0     # 上了五边后允许的最大下降率（要能收敛回 3° 剖面）
CLIMB_FPM_CR = 400.0        # 已废弃：五边不再允许往回爬（见 final_cr 的说明），留着只为读旧日志
FLARE_FPM = 900.0           # 接地后拉平到跑道面的下降率（40 ft 大约 3 秒收完，不是"啪"一下）

# 背景空中航班（天上那些"路过的"）每帧往前挪时用到的两个数：
GO_AROUND_FPM = 1800.0      # 背景进近机到了跑道头还没被起降循环接走，就按这个爬升率拉起来飞走
GO_AROUND_CAP_AGL = 5000.0  # 复飞爬到这个离地高度就平飞飞走（不再无限爬）
# 同一条五边上前后的最小间隔（NM）：真机进近 3~5 NM 一架，用户实测"3 海里不够"，
# 按他的要求改成 5 海里（5 NM 在 3° 剖面上正好差 1 591 ft，高度也拉得开）。
# 池子已经按 5 NM 铺开，这里管住运行中"后机追上前机"——后机把速度压到前机、
# 并且贴近到 3 NM 时停止下降，免得两三架在同一高度上排成一条线。
APPROACH_SEP_NM = 5.0
APPROACH_SEP_HOLD_NM = 3.0  # 缩到这个间隔以内就不再下降，只平飞跟队
GO_AROUND_NM = 1.0          # 到跑道头这么近还没被接走才复飞（留出前机脱离跑道的时间）
AIR_RESPAWN_S = 180.0       # 飞出 despawn_nm 回收之后，多少秒后允许它从池里的原位置重新出现
# 离场滑到入口附近这么远时直接原地对正，不再朝入口点倒车（否则会在跑道内掉头）
LINEUP_ENTRY_M = 80.0


def ground_label(item):
    """滑行状态标签的 ASCII 状态串：DEP RWY 02L / ARR GATE 105 / 静态停机 GND。

    为什么统一从这里出：地图标签、座舱浮字、雷达三处必须显示同一口径，
    否则同一架飞机可能一处写 02R、一处写 02L；跑道和机位都取状态机里的真实值，
    不能拿池里计划用的那条跑道或默认机位来凑。
    """
    kind = str((item or {}).get("kind") or "").lower()
    if kind == "dep":
        rwy = str((item or {}).get("rwy") or "").strip()
        return ("DEP RWY %s" % rwy) if rwy else "DEP"
    if kind == "arr":
        gate = str((item or {}).get("gate") or "").strip()
        return ("ARR GATE %s" % gate) if gate else "ARR"
    return "GND"


class TrafficManager(object):
    def __init__(self, plugin_dir, cfg, xplayer, log=print):
        self.plugin_dir = os.path.abspath(plugin_dir)
        self.cfg = cfg
        self.xp = xplayer
        self.log = log

        self.xplane_root = self._detect_root()
        self.pool_dir = self._abs(self.cfg["pool"].get("dir", "flight_pools"))

        # —— 单实例锁（"同一架飞机被两个司机轮流开"的保险）——
        # 真机上确实抓到过两个实例同时在跑：日志里 1 秒之内出现两次 [AIR] 心跳，
        # 一个报"累计航程 0.0"，一个报"21.7"，位置还各不相同。X-Plane 重载飞机/地景
        # 或插件被重新导入时，旧实例的回调不一定被收拾干净，两个司机各自把同一批
        # CSL 实例摆到自己算出的位置，画面上就是"同一架飞机在地面和进近高度之间
        # 反复跳"。这里用一个文件级租约：谁最新启动谁是唯一司机，旧的一律让位。
        self.duplicate = False
        self._inst_id = "%08x%04x" % (int(time.time() * 1000) & 0xFFFFFFFF,
                                      int(os.getpid()) & 0xFFFF)
        self._owner_path = os.path.join(self.plugin_dir, "logs", "owner.json")
        self._owner_at = 0.0
        self.fallback_pool = []
        self.csl_index = cslmod.CslIndex()

        self._pool_cache = {}        # icao -> (mtime, pool_dict)
        self._flights = {}           # callsign -> {"flight":..,"insts":..,"objs":..}
        self._ground_cache = {}       # (lat,lon) -> 地面海拔 ft
        self._ref_elev_ft = None      # 当前机场的参考标高 ft
        self._alt_logged = set()      # 已经打过高度诊断的点，防刷屏
        self._pending_logged = set()  # 已经打过"部件还在加载"日志的 callsign
        self._motion = {}            # callsign -> (lat, lon) 当前漂移位置
        self._air_at = 0.0           # 上一次推进空中航班的时间戳
        self._air_moved = 0          # 最近一帧推进了几架（给日志用）
        self._air_hit = 0            # 累计因为飞太远而回收的架数
        self._air_fail = 0           # 上一轮"实例写不进去"的架数（心跳用）
        self._air_nm = 0.0           # 累计航程（判断"到底动没动"的账）
        self._air_log_at = 0.0       # 上一次打 [AIR] 的时间
        self._field_lat = None       # 当前机场参考点（回收半径用）
        self._field_lon = None

        # 就近机位绑定：gate 航班改停到"离你最近的空机位"，避免飞机停在航站楼另一头
        self._gates_all = None       # gates.json 全量
        self._gate_sorted = []       # 当前机场按离玩家距离排好的机位
        self._gate_sorted_icao = None
        self._gate_sorted_at = (0.0, 0.0)   # 上次排序时玩家的位置
        self._gate_bind_index = {}   # callsign -> 机位在 _gate_sorted 里的下标（稳定绑定）
        self._gate_bind_name = {}    # callsign -> 机位名（重排后按名字找回同一机位）
        self._gate_name_idx = {}     # 机位名 -> 下标
        self._gate_group_of = {}     # 下标 -> 机位组（313L/313R 同组）
        self._gate_icao = None
        # 远端机位：中档及以上分几架停到几百米外的廊桥上（机场要有纵深，不能全挤在眼前）
        self._gate_far_cs = set()    # 被安排到远处的 callsign
        self._gate_far_cands = []    # 远区机位候选 [(下标, 米)]，按距离升序，带缓存
        self._gate_far_key = None    # 候选缓存键（机场 + 远近阈值 + 排序时的玩家位置）
        self._gate_far_note = None   # 上次写进日志的那句，避免每帧刷

        # 机坪滑出：一架地面飞机推出后接上滑行道，沿真实滑行中心线走一段。
        # 用 callsign 集合记（selected 里的 dict 每轮都是新建的，字段挂不住）。
        self._taxi_cs = set()
        self._taxi = {}              # callsign -> 滑行状态机（见 _advance_taxi）
        # 地面飞机的局部坐标缓存：callsign -> (lat, lon, 地面 y, 探针时刻)。
        # 地形探针一次要从 4000 m 高往下打，没必要每帧每架都打（机坪几米内高度只差
        # 几厘米）；缓存后每帧只做一次"世界→局部"的水平换算，高度不再有一跳一跳。
        self._gnd_probe = {}
        # 道面实测标高缓存：(icao, 跑道名) -> (海拔 ft 或 None, 探针时刻)。见 _field_surface_ft。
        # 机场表里填的是真实世界的机场标高，X-Plane 地景画出来的道面可能高几十英尺，
        # 空中（海拔）和地面（探针局部 y）两条摆放路径就会在接地那一帧差出这么多。
        self._field_cal = {}
        # 观感守卫：callsign -> 上次写下去的高度 / 上次报警时刻（见 _note_alt）
        self._alt_seen = {}
        self._bob_log = {}
        self._alt_hist = {}
        # 「两个写者来回抢」的报警水位（见 _note_alt）：callsign -> 上次报警时刻
        self._flk_log = {}
        # 起降循环那架的逐项诊断（见 _trk）：callsign -> 上次打日志的时刻
        self._trk_at = {}
        # 地面摆放的兜底：整场参考局部 y（米），以及算它用的跑道几何（缓存在 _ref_icao 时补）
        self._gnd_ref_y_m = None
        self._gnd_ref_geom = None
        self._gnd_tick_at = 0.0       # 上次每帧推进的时刻（用来判断谁在管位置）
        self._gnd_steps = 0           # 诊断：统计每帧循环实际跑到多少次/秒
        self._gnd_moved = 0
        self._gnd_max_gap = 0.0
        self._gnd_log_at = 0.0
        self.taxiways = twmod.Taxiways.load(
            os.path.join(self.plugin_dir, "data", "taxiways.json"))

        # 起降循环：把"进近 → 接地 → 滑跑 → 脱离 → 滑到机位"和"推出 → 对正 → 抬轮 → 爬升"
        # 接到同一套滑行状态机里（见 _advance_taxi、_start_arrival）。
        # 每条跑道一把锁：落地占主用跑道、起飞占第二条平行跑道，两条互不阻塞；
        # 单跑道机场两者同名，自然还是同一把锁。同一架从跑道脱离/飞出 40 nm 之后
        # 才放下一架，中间隔 gap_s 秒（按跑道各算各的，不能一条跑道拖住另一条）。
        self._runways_data = self._load_runways()
        self._rwy_lock = {}          # 跑道端名 -> (呼号, "arr"/"dep")
        self._rwy_free_at = {}       # 跑道端名 -> 下一次可以放行的时间
        self._cycle_note = None      # 上次写日志的那句，避免每 0.5 秒刷一行
        self._parked_cs = set()      # 已经落地滑到机位停好的：留在画面上，不再当"进近"重放
        self._blocked = {}           # callsign -> 到什么时候别再生成（离场飞走的那架）
        self._orphan = {}            # 起降状态里没有实例的呼号 -> 第一次发现的时间

        self.last_report = {}
        self.last_error = ""

    # ------------------------------------------------------------ 路径/根目录
    def _detect_root(self):
        for name in ("getSystemPath", "XPLMGetSystemPath"):
            fn = getattr(self.xp.api, name, None) if self.xp.api else None
            if callable(fn):
                try:
                    p = fn()
                    if p:
                        return os.path.abspath(p)
                except Exception:
                    pass
        p = self.plugin_dir
        for _ in range(8):
            if os.path.isdir(os.path.join(p, "Resources")):
                return p
            parent = os.path.dirname(p)
            if parent == p:
                break
            p = parent
        return ""

    def _abs(self, path):
        if not path:
            return ""
        if os.path.isabs(path):
            return path
        if self.xplane_root:
            cand = os.path.join(self.xplane_root, path)
            if os.path.exists(cand):
                return cand
        return os.path.join(self.plugin_dir, path)

    # ------------------------------------------------------------ 初始化
    def reload(self):
        """重扫 CSL、清空池缓存。改完 CSL 或配置后调用。"""
        self.cfg = cfgmod.load_config(self.plugin_dir)[0]
        dirs = []
        for d in self.cfg["csl"].get("search_dirs", []):
            p = self._abs(d)
            if p and os.path.isdir(p) and p not in dirs:
                dirs.append(p)
        local_csl = os.path.join(self.plugin_dir, "csl")
        if os.path.isdir(local_csl) and local_csl not in dirs:
            dirs.append(local_csl)

        manual_map = self._abs(self.cfg["csl"].get("manual_map", ""))
        fallback_obj = self._abs(self.cfg["csl"].get("fallback_obj", "") or "")
        self.csl_index = cslmod.scan_csl(dirs, manual_map, fallback_obj, log=self.log)
        self.csl_index.dump(os.path.join(self.plugin_dir, "logs", "csl_index.json"))

        self._pool_cache.clear()
        self.fallback_pool = self._load_fallback_pool()
        self.log("[POOL] 保底池 %d 条，池目录 %s" % (len(self.fallback_pool), self.pool_dir))
        return self.csl_index

    def _load_fallback_pool(self):
        name = self.cfg["pool"].get("fallback_file", "fallback_pool.json")
        path = os.path.join(self.pool_dir, name)
        data, err = poolmod.load_pool(path)
        if err:
            self.log("[POOL] 保底池读取失败: %s" % err)
            return []
        return data.get("flights", [])

    def _get_airport_pool(self, icao):
        """按 mtime 缓存机场池，编辑器改完文件后能自动生效。"""
        if not icao:
            return []
        path = os.path.join(self.pool_dir, "%s.json" % icao)
        if not os.path.isfile(path):
            return []
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return []
        cached = self._pool_cache.get(icao)
        if cached and cached[0] == mtime:
            return cached[1].get("flights", [])
        data, err = poolmod.load_pool(path)
        if err:
            self.log("[POOL] %s 读取失败: %s" % (icao, err))
            return []
        self._pool_cache[icao] = (mtime, data)
        self.log("[POOL] %s 载入 %d 条" % (icao, len(data.get("flights", []))))
        return data.get("flights", [])

    def pool_flights(self, icao):
        """给时刻表用：该机场池里的原始条目（时刻表里的航班号要和机坪上看到的一致）。"""
        try:
            return self._get_airport_pool(icao) or []
        except Exception:
            return []

    # ------------------------------------------------------------ 就近机位
    def _load_gates(self):
        if self._gates_all is not None:
            return self._gates_all
        self._gates_all = {}
        path = os.path.join(self.plugin_dir, "data", "gates.json")
        try:
            import json
            with open(path, "r", encoding="utf-8") as f:
                self._gates_all = json.load(f)
            self.log("[GATE] 机位表 %d 个机场，共 %d 个机位"
                     % (len(self._gates_all),
                        sum(len((v or {}).get("gates") or []) for v in self._gates_all.values())))
        except Exception as exc:
            self.log("[GATE] 机位表读取失败（地面飞机退回池里的位置）: %s" % exc)
        return self._gates_all

    def _bind_nearby_gates(self, selected, icao, lat, lon):
        """把地面飞机安排到离玩家最近的空机位上。

        为什么需要：池里的 gate 航班是"机场参考点 + 方位/距离"，可能停在航站楼
        另一头 1.5~3 km 外，一进游戏从窗口望出去什么也看不见，用户会以为插件没跑。
        这里改成运行时按玩家实际位置就近分配机位：你站在哪片停机坪，飞机就停在
        你面前最近的几个廊桥位上。

        稳定性：绑定结果按 callsign 记住，玩家滑行时飞机不会跟着跳（真实飞机也不跟人走）；
        只有换机场、或者玩家位置移动超过 400 m 才重排一次。
        """
        if not self.cfg["traffic"].get("gate_nearby", True):
            return 0
        group_excl = bool(self.cfg["traffic"].get("gate_group_exclusive", True))
        if icao != self._gate_icao:
            self._gate_bind_index.clear()
            self._gate_bind_name.clear()
            self._gate_far_cs.clear()
            self._gate_far_key = None
            self._gate_icao = icao
            self._gate_sorted_icao = None
            self._taxi_cs.clear()
            self._taxi.clear()

        gates = (self._load_gates().get(icao) or {}).get("gates") or [] if icao else []
        if not gates:
            return 0

        # ---- 远端机位参数 ----
        # "全部飞机都离你最近"这件事做过头了：机坪上一圈飞机围着你的座舱，
        # 远处廊桥一片空，看着像模型展台。真实机场有纵深——近处几架，几百米外
        # 也停着几架。中档及以上从地面机群里分几架到远处（低档保持全在眼前）。
        cfg_far = self.cfg["traffic"].get("gate_far") or {}
        level_now = str(self.cfg["traffic"].get("level") or "medium")
        want_far = 0
        if cfg_far.get("enable", True):
            want_far = int((cfg_far.get("count_by_level") or {}).get(level_now, 0))
        keep_near = max(0, int(cfg_far.get("keep_near", 2)))
        min_far_m = float(cfg_far.get("min_m", 250.0))
        max_far_m = float(cfg_far.get("max_m", 1000.0))
        if max_far_m < min_far_m:
            min_far_m, max_far_m = max_far_m, min_far_m

        def _dist_m(g):
            return ap.haversine_nm(lat, lon, g["lat"], g["lon"]) * 1852.0

        # 远端航班按 callsign 排序取前 N 个：同一批飞机在一次会话里保持稳定，
        # 不会每刷新一轮就换几架去远处。远端不能把眼前清空（keep_near 兜住）。
        gate_cs_all = sorted({f.get("callsign") or "" for f in selected
                              if (f.get("state") or "") == "gate" and f.get("callsign")})
        want_far = max(0, min(want_far, len(gate_cs_all) - keep_near))
        far_cs = set(gate_cs_all[:want_far])
        self._gate_far_cs = far_cs

        moved = ap.haversine_nm(lat, lon, self._gate_sorted_at[0], self._gate_sorted_at[1])
        if self._gate_sorted_icao != icao or moved > 0.22:   # 0.22 nm ≈ 400 m
            self._gate_sorted = sorted(
                gates, key=lambda g: ap.haversine_nm(lat, lon, g["lat"], g["lon"]))
            self._gate_sorted_icao = icao
            self._gate_sorted_at = (lat, lon)
            self._taxi.clear()      # 机位重排了，滑行基点跟着换
            # 机位名 -> 下标（重排后仍能按名字找回同一机位，玩家滑行时飞机不会跳）
            self._gate_name_idx = {}
            self._gate_group_of = {}
            for i, g in enumerate(self._gate_sorted):
                nm = g.get("name") or ""
                if nm:
                    self._gate_name_idx.setdefault(nm, i)
                self._gate_group_of[i] = self._gate_group(nm)

        # 远区机位候选：只在"机位表重排过 / 阈值改过"时算一次，别每 0.5 秒扫三千个机位
        far_key = (icao, round(min_far_m, 1), round(max_far_m, 1),
                   round(self._gate_sorted_at[0], 4), round(self._gate_sorted_at[1], 4))
        if self._gate_far_key != far_key:
            cands = []
            for i, g in enumerate(self._gate_sorted):
                d = _dist_m(g)
                if min_far_m <= d <= max_far_m:
                    cands.append((i, d))
            cands.sort(key=lambda t: t[1])
            self._gate_far_cands = cands
            self._gate_far_key = far_key

        name_to_idx = getattr(self, "_gate_name_idx", {})
        group_of = getattr(self, "_gate_group_of", {})

        used = set()
        used_groups = set()
        # 已经停出去的机位坐标，用来保证 AI 之间不穿模
        occupied = []
        # 玩家自己那架占的空间：A320 级别的机身/翼展都在 35 m 以上，
        # 22 m 的旧阈值会让机翼直接压在玩家座舱上（用户实测"骑我身上"）。
        min_player_m = float(self.cfg["traffic"].get("gate_min_player_m", 55.0))
        # AI 两两之间的最小中心距，宽体翼展 60 m 也够
        min_sep_m = float(self.cfg["traffic"].get("gate_min_sep_m", 50.0))

        def _claim(i):
            used.add(i)
            grp = group_of.get(i)
            if grp:
                used_groups.add(grp)
            g = self._gate_sorted[i]
            occupied.append((g["lat"], g["lon"]))

        def _clear_of_others(g, sep_m):
            for (olat, olon) in occupied:
                if ap.haversine_nm(g["lat"], g["lon"], olat, olon) * 1852.0 < sep_m:
                    return False
            return True

        def _clear_of_player(g):
            return ap.haversine_nm(lat, lon, g["lat"], g["lon"]) * 1852.0 >= min_player_m

        # 第一轮：沿用上一轮的绑定（按机位名找回来，因此重排也不跳位）
        for f in selected:
            if (f.get("state") or "") != "gate":
                continue
            cs = f.get("callsign") or ""
            prev = self._gate_bind_name.get(cs)
            if not cs or not prev:
                continue
            i = name_to_idx.get(prev)
            if i is None or i in used:
                continue
            # 这架的"远/近"属性变了（换了档位，或原来绑在近处的被改成远端），
            # 旧机位就不合适了，交给后面的段重排；属性没变才沿用，保证不跳位。
            if (cs in far_cs) != (min_far_m <= _dist_m(self._gate_sorted[i]) <= max_far_m):
                continue
            if group_excl and group_of.get(i) in used_groups:
                continue
            self._gate_bind_index[cs] = i
            _claim(i)

        # 第二轮 A：先给"要停远处"的航班挑机位。
        # 顺序很重要：先挑远的、再挑近的。反过来的话，近端一路往后填可能先把
        # 远区机位占掉，却没几架真正停在远处。
        # 挑法：候选按距离排好后等分成 N 段，每段取第一个可用的 —— 3 架就会落在
        # 250/500/750 米这几带的不同廊桥区，而不是挤在同一个桥位排里。
        far_left = [cs for cs in sorted(far_cs) if self._gate_bind_index.get(cs) not in used]
        far_bound = 0
        if far_left and self._gate_far_cands:
            seg = max(1.0, len(self._gate_far_cands) / float(len(far_left)))
            for k, cs in enumerate(far_left):
                lo = int(round(k * seg))
                hi = max(lo + 1, int(round((k + 1) * seg)))
                pick = None
                for sep in (min_sep_m, min_sep_m * 0.55):
                    for span in ((lo, hi), (0, len(self._gate_far_cands))):
                        for (i, _d) in self._gate_far_cands[span[0]:span[1]]:
                            if i in used:
                                continue
                            if group_excl and group_of.get(i) in used_groups:
                                continue
                            g = self._gate_sorted[i]
                            if not _clear_of_player(g):
                                continue
                            if not _clear_of_others(g, sep):
                                continue
                            pick = i
                            break
                        if pick is not None:
                            break
                    if pick is not None:
                        break
                if pick is None:
                    continue        # 远区实在排不下，这架退回第二轮停近处
                self._gate_bind_index[cs] = pick
                self._gate_bind_name[cs] = self._gate_sorted[pick].get("name") or ""
                _claim(pick)
                far_bound += 1

        # 第二轮：给还没绑定的航班就近挑一个空机位。
        # 优先保证"离玩家够远 + 不跟已有飞机重叠"，实在排不下再逐步放宽 AI 间距        # （玩家安全距离无论如何不放宽——那是用户明确投诉的点）。
        for f in selected:
            if (f.get("state") or "") != "gate":
                continue
            cs = f.get("callsign") or ""
            if self._gate_bind_index.get(cs) in used:
                continue
            idx = None
            for sep in (min_sep_m, min_sep_m * 0.55):
                for i, g in enumerate(self._gate_sorted):
                    if i in used:
                        continue
                    # L/R 是同一个物理机位的两侧，同时停两架会穿模
                    if group_excl and group_of.get(i) in used_groups:
                        continue
                    if not _clear_of_player(g):
                        continue
                    if not _clear_of_others(g, sep):
                        continue
                    idx = i
                    break
                if idx is not None:
                    break
            if idx is None:
                continue
            self._gate_bind_index[cs] = idx
            self._gate_bind_name[cs] = self._gate_sorted[idx].get("name") or ""
            _claim(idx)

        # 第三轮：把坐标写回航班
        bound = 0
        for f in selected:
            if (f.get("state") or "") != "gate":
                continue
            cs = f.get("callsign") or ""
            idx = self._gate_bind_index.get(cs)
            if idx is None or idx >= len(self._gate_sorted):
                continue
            g = self._gate_sorted[idx]
            f["lat"] = float(g["lat"])
            f["lon"] = float(g["lon"])
            if g.get("heading") is not None:
                f["heading"] = float(g["heading"])
            gname = g.get("name") or ""
            f["gate_name"] = gname.split()[-1] if gname else ""
            bound += 1

        far_note = "远端机位 %d/%d 架（%s 档，%.0f~%.0f m）" % (
            sum(1 for cs in far_cs if self._gate_bind_index.get(cs) in used),
            want_far, level_now, min_far_m, max_far_m)
        if self._gate_far_note != far_note:
            self._gate_far_note = far_note
            self.log("[GATE] " + far_note)

        self._drop_orphans()
        self._assign_taxi(selected, icao, lat, lon)
        self._maybe_runway_cycle(selected, icao, lat, lon)
        return bound

    def _drop_orphans(self):
        """起降状态里挂着、但连实例都没建起来的飞机（缺 CSL 模型）要放掉。

        否则它既不前进（每帧循环跳过没有实例的机），又一直占着跑道锁，
        结果就是"再也不放下一架起降"。20 秒还建不出实例就放弃这一架，拉黑一分钟。
        （20 秒是故意的：obj 异步加载慢的时候，同步兜底要等到 8 秒才触发，
        短于这个数就会把"正在加载"误判成"没有模型"。）
        """
        now = time.time()
        if not self._taxi_cs:
            return
        for cs in list(self._taxi_cs):
            rec = self._flights.get(cs)
            if rec and rec.get("insts"):
                self._orphan.pop(cs, None)
                continue
            t0 = self._orphan.get(cs)
            if t0 is None:
                self._orphan[cs] = now
                continue
            if now - t0 < 20.0:
                continue
            self._orphan.pop(cs, None)
            self._taxi_cs.discard(cs)
            self._taxi.pop(cs, None)
            self._parked_cs.discard(cs)
            if self._holds_runway(cs):
                self._release_runway_lock(cs, "没有可用的 CSL 模型，先放开跑道", gap=5.0)
            self._blocked[cs] = now + 60.0
            self.log("[CYCLE] %s 没有可用的 CSL 模型，起降循环先放弃这架（稍后换一架）" % cs)

    # ------------------------------------------------------------ 起降循环
    def _load_runways(self):
        """读 data/runways.json（跑道两端经纬度/方位/长度）。

        这份数据是从真实 apt.dat 抽出来的，落地接地点的经纬度就是跑道入口，
        所以"沿跑道延长线进场"不需要导航库，也不需要 CIFP。
        """
        path = os.path.join(self.plugin_dir, "data", "runways.json")
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception as exc:
            self.log("[CYCLE] 读不了跑道数据 %s：%s，起降循环关闭" % (path, exc))
            return {}
        return data if isinstance(data, dict) else {}

    def _field_surface_ft(self, icao, geom):
        """跑道接地区那道面的真实海拔（MSL 英尺）：地形探针实测一次并缓存。

        为什么不能直接用机场表里的标高：`airports.py` 填的是真实世界的机场标高，
        而 X-Plane 里这片地景画出来的道面可能比它高几十英尺（双流实测差 45 ft 上下）。
        空中飞机的 y 走 worldToLocal(海拔)，落地后走探针的局部 y——两个基准差这么多，
        接地那一帧必然跳一下：先陷进道面，再被探针抬回来。

        这里把"道面到底在海拔多少"测出来，让下滑剖面和探针落在同一条线上。
        探不到（地景没加载、探针打空）返回 None，调用方继续用机场表的标高。
        """
        key = (icao, geom.get("name") or "")
        now = time.time()
        hit = self._field_cal.get(key)
        if hit is not None:
            val, at = hit
            # 探到过就认；没探到的话 60 秒后再试一次（进机场那一刻地景可能还没加载完）
            if val is not None or (now - at) < 60.0:
                return val
        fn = getattr(self.xp, "probe_ground_msl_ft", None)
        val = None
        if fn is not None:
            try:
                # 探针必须打在跑道内的接地点上：正的距离是入口外五边侧，
                # 那里是草地/进近灯保护区，不是跑道道面。
                td = ctmod.on_centerline(geom, -ctmod.TOUCHDOWN_NM)
                val = fn(td[0], td[1])
            except Exception:
                val = None
        table = float(self._ref_elev_ft or 0.0)
        if val is not None:
            if abs(float(val) - table) > 300.0:
                # 差到这个量级不是"地景标高不准"，是探针打到别处去了（海面、别的机场、
                # 别的 DSF 片）。这种值当真比不修还糟——宁可退回机场表。
                self.log("[FIELD] %s/%s 道面实测 %.0f ft 与机场表 %.0f ft 差太多，按表走"
                         % (icao, key[1], float(val), table))
                val = None
            else:
                self.log("[FIELD] %s/%s 道面实测 %.0f ft（机场表 %.0f ft，差 %+.0f ft）"
                         "→ 下滑剖面按实测走"
                         % (icao, key[1], float(val), table, float(val) - table))
        self._field_cal[key] = (val, now)
        return val

    def _arr_runway_geom(self, icao):
        """落地/进近要用的主用跑道（按实时风选端）。返回 (geom, 说明)，失败时 geom=None。

        为什么单独拆出来：进近五边、接地、脱离、滑跑锁都是按主用跑道组织的，
        行为必须和以前完全一样；起飞单独走 _dep_runway_geom，不能把落地那条也挪走。
        """
        block = self._runways_data.get(icao)
        if not block:
            return None, "该机场没有跑道数据"
        try:
            wd, wk = self.xp.read_wind()
        except Exception:
            wd, wk = 0.0, 0.0
        rwy, end, how = ctmod.pick_end(block, wd, wk)
        geom = ctmod.runway_geom(rwy, end)
        if not geom:
            return None, how
        geom["field_ft"] = float(self._ref_elev_ft or 0.0)
        # 道面实测标高优先于机场表：两者差几十英尺时，按实测走才不会在接地/抬轮
        # 那一帧出现"空中一套基准、地面一套基准"的跳变
        cal = self._field_surface_ft(icao, geom)
        if cal is not None:
            geom["field_ft"] = float(cal)
        geom["wind"] = how
        return geom, how

    def _dep_runway_geom(self, icao):
        """起飞要用的跑道：主用跑道之外再问一次平行第二跑道，找不到就沿用主跑道。

        为什么返回的 field_ft 直接抄主跑道：道面标高探针按主跑道入口校准，
        两条平行跑道间距只有一两公里、场高同一量级；起飞只用这个高度做贴地基准，
        再单独探一次反而可能在测试/地景未加载时拿到空值，让离场滑行卡住。
        """
        arr_geom, arr_how = self._arr_runway_geom(icao)
        if not arr_geom:
            return None, arr_how
        block = self._runways_data.get(icao) or {}
        rwy, _low = ctmod.primary_runway(block)
        arr_end = None
        for e in (rwy.get("ends") or []):
            if str(e.get("name") or "") == arr_geom.get("name"):
                arr_end = e
                break
        try:
            wd, wk = self.xp.read_wind()
        except Exception:
            wd, wk = 0.0, 0.0
        dep_rwy, dep_end, why = ctmod.pick_dep_runway(block, wd, wk, rwy, arr_end)
        if not dep_rwy or not dep_end:
            return arr_geom, "%s；起飞沿用主跑道 %s 单跑道运行" % (why, arr_geom["name"])
        dep_geom = ctmod.runway_geom(dep_rwy, dep_end)
        if not dep_geom:
            return arr_geom, "%s；第二条跑道几何不可用，起飞沿用主跑道 %s" % (
                why, arr_geom["name"])
        dep_geom["field_ft"] = arr_geom["field_ft"]
        dep_geom["wind"] = why
        return dep_geom, why

    def _runway_geom(self, icao):
        """旧入口只返回落地/进近的主用跑道，留给原有诊断和回归测试兼容。

        为什么不让它跟离场一起变：check_air / check_touchdown 这些离线检查拿它量的是
        五边和接地点，必须仍然指向池里铺五边的那条跑道，不能悄悄换成起飞跑道。
        """
        return self._arr_runway_geom(icao)

    def _note_cycle(self, msg):
        if getattr(self, "_cycle_note", None) != msg:
            self._cycle_note = msg
            self.log("[CYCLE] " + msg)

    def _free_gate_for(self, lat, lon, max_m=1400.0, sep_m=26.0):
        """给落地飞机挑一个空机位：离玩家近、又不压到已经停着的飞机。

        不能直接用机位绑定那套（那是给"本来就停在机坪上"的航班排位的），
        落地飞机的机位是这一趟现挑的：挑完就写进它自己的状态里。
        """
        if not self._gate_sorted:
            return None
        taken = []
        for cs, rec in self._flights.items():
            if cs in self._taxi_cs and cs not in self._parked_cs:
                continue                     # 正在滑的，位置本来就在动，不参与占位
            pos = rec.get("pos")
            if pos:
                taken.append((pos[0], pos[1]))
        best = None
        min_player_m = float(self.cfg["traffic"].get("gate_min_player_m", 55.0))
        # 已经被"别的落地飞机"占下的机位要排掉：不然三架同时进近会全被派到同一个
        # 廊桥（实测三架都"滑到机位 105"），画面上一架叠一架。
        claimed = []
        for cs, st in self._taxi.items():
            if st.get("kind") == "arr" and st.get("gate_lat") is not None:
                claimed.append((float(st["gate_lat"]), float(st["gate_lon"])))
        for g in self._gate_sorted[:60]:
            d_m = ap.haversine_nm(lat, lon, g["lat"], g["lon"]) * ctmod.NM_TO_M
            if d_m > max_m:
                continue
            if d_m < min_player_m:
                continue        # 别把落地的飞机直接停在玩家自己身上
            busy = False
            for (clat, clon) in claimed:
                if ap.haversine_nm(g["lat"], g["lon"], clat, clon) * ctmod.NM_TO_M < 30.0:
                    busy = True
                    break
            if busy:
                continue
            gap = 1e9
            for (olat, olon) in taken:
                d = ap.haversine_nm(g["lat"], g["lon"], olat, olon) * ctmod.NM_TO_M
                if d < gap:
                    gap = d
            if gap < sep_m:
                continue
            score = min(gap, 300.0) - d_m * 0.25
            if best is None or score > best[0]:
                best = (score, g)
        return best[1] if best else None

    def _maybe_runway_cycle(self, selected, icao, lat, lon):
        """在跑道空闲时放一架进场飞机落地（起飞由 _assign_taxi 那一路接上）。

        落地只看主用跑道这一把锁：`_rwy_lock[主跑道端名]`。这比"排队 + ATC"
        简单得多，但也足够让用户看到"有飞机真的落下来"；平行起飞在另一条跑道上，
        不能被这里的落地锁挡住。
        """
        cfg_c = self.cfg.get("circuit") or {}
        if not cfg_c.get("enable", True) or not icao:
            return 0
        if self._ref_elev_ft is None:
            # 不知道场高就没法算 3° 下滑（会把飞机摆进地里），等这一轮刷新把
            # 机场标高读出来之后再放行
            return 0
        now = time.time()
        if self._blocked:
            for cs in [c for c, t in self._blocked.items() if t <= now]:
                self._blocked.pop(cs, None)
        geom, how = self._arr_runway_geom(icao)
        if not geom:
            self._note_cycle("%s 起降循环跳过：%s" % (icao, how))
            return 0
        arr_name = geom["name"]
        held = self._rwy_lock.get(arr_name)
        if held and self._taxi.get(held[0]) is not None:
            return 0                      # 这条落地跑道上已经有一架在起降流程里
        # 已经有一架在同一跑道口等起飞：先把跑道让给它。否则每次落地脱离后那 12 秒
        # 的空档都会被下一架进近立刻占掉，离场的飞机在等待线上永远等不到
        # （实测 75 分钟只起飞 1 架，另一架在等待线上干等半小时）。
        # 平行双跑道时起飞在另一条跑道上，不能拿它来卡主跑道的落地，否则两条跑道
        # 又退化成互相等待的单跑道。
        for st in self._taxi.values():
            if st.get("kind") == "dep" and st.get("mode") in (
                    "hold_short", "lineup", "takeoff"):
                if ((st.get("rwy") or {}).get("name") or "") != arr_name:
                    continue
                self._note_cycle("%s 有一架在跑道口等起飞，暂不放新的进近" % icao)
                return 0
        if now < float(self._rwy_free_at.get(arr_name, 0.0)):
            return 0

        def _d_now(fl):
            """这一架"此刻"离跑道头多远：有实例就用实例的位置，没有再退回池里坐标。

            只看池坐标是不够的：背景进近机在动，它的池坐标永远停在出生点。按池坐标
            排序就会把一架已经飞到 5 nm 的当成"15 nm 那架后面的"，交接时又把它弹回
            出生点——那正是"倒着瞬移"。
            """
            rec_f = self._flights.get(fl.get("callsign")) or {}
            p_live = rec_f.get("pos") or (fl.get("lat"), fl.get("lon"))
            try:
                return ctmod.dist_to_thr(geom, float(p_live[0]), float(p_live[1]))
            except (TypeError, ValueError, KeyError):
                return 1e9

        # 复飞中的不参与落地：它正在往上拉，摆回五边就是一次大瞬移。让它飞走、
        # 由池里别的进场机顶上。
        cands = [f for f in selected
                 if (f.get("state") or "") == "approach"
                 and f.get("callsign")
                 and f["callsign"] not in self._taxi_cs
                 and f["callsign"] not in self._parked_cs
                 and f["callsign"] not in self._blocked]
        if not cands:
            self._note_cycle("%s 没有可以进场的航班（选中的里没有 approach）" % icao)
            return 0
        # 复飞中的那架，只要已经拉起来、飞得够远，就允许重新排进五边（塔台让它再进一次）。
        # 刚拉起来那几架不行：它们就在跑道头 5 nm 以内、正在爬，摆回五边等于原地消失。
        # "够远"按 5 NM 间隔加 1 NM 余量：只按 5 NM 判的话，它会正好落在跟在五边上的
        # 那架（也是 5 NM）身上。
        def _reusable(fl):
            rec_f = self._flights.get(fl["callsign"]) or {}
            if not rec_f.get("going_around"):
                return True
            try:
                agl = float(rec_f.get("alt_ft") or 0.0) - float(geom.get("field_ft") or 0.0)
            except (TypeError, ValueError):
                return False
            return agl >= 2500.0 and _d_now(fl) >= APPROACH_SEP_NM + 1.0

        cands = [f for f in cands if _reusable(f)]
        if not cands:
            self._note_cycle("%s 可以进场的都在复飞，这一轮不放大" % icao)
            return 0
        # 挑离跑道头最近的那架：太远的进场看不到，最近的最像"正在落下来"
        cands.sort(key=_d_now)
        f = cands[0]
        cs = f["callsign"]
        gate = self._free_gate_for(lat, lon)
        if gate is None:
            self._note_cycle("%s 机坪没有空位，这架先不落地" % icao)
            return 0

        # ---- 交接口：不再硬塞到 8 nm 五边入口。
        #
        # 以前是"一律摆到 8 nm / 4172 ft"。池子改成 5 nm 间隔之后，五边上本来就
        # 每 5 nm 排着一架，硬塞到 8 nm 会正好夹在别人中间（两架重叠），对已经在
        # 飞的飞机更等于倒着瞬移。现在拿它自己此刻离跑道头的距离当入口，只把横向
        # 和机头对正五边、高度取 3° 剖面——池里的进近点本来就长在这条剖面线上，
        # 于是这一步基本是空操作：不瞬移，也不会和谁重叠。
        d0 = _d_now(f)
        if d0 < float(ctmod.TOUCHDOWN_NM) + 1.5 or d0 > float(ctmod.DESPAWN_NM) - 5.0:
            d0 = float(ctmod.FAF_NM)          # 池坐标不可用时退回老的五边入口
        alt0 = ctmod.approach_alt_ft(geom["field_ft"], d0)
        # 高度不能往下瞬移：复飞后重新排进来的那架正处在几千英尺上，直接按剖面高度
        # 摆会"啪"地掉一千英尺。比剖面高就沿用它自己的高度，让 final_cr 用 2 600
        # ft/min 收敛回剖面（本来就是这么设计的）。
        rec_live = self._flights.get(cs) or {}
        alt_live = rec_live.get("alt_ft")
        if alt_live is not None:
            try:
                alt0 = max(alt0, float(alt_live))
            except (TypeError, ValueError):
                pass
        p0lat, p0lon = ctmod.on_centerline(geom, d0)
        st = {
            "kind": "arr", "mode": "final_cr", "rwy": geom,
            "last": now, "cs": cs, "icao": icao,
            "lat": float(p0lat), "lon": float(p0lon),
            "heading": float(geom["hdg"]),
            "alt_ft": alt0, "cap_alt": alt0,
            "speed_kt": float(cfg_c.get("approach_speed_kt", 190.0)),
            "on_ground": False, "travelled": 0.0, "dist": 0.0, "total": 0.0,
            "faf": ctmod.faf_point(geom),
            "gate_lat": float(gate["lat"]), "gate_lon": float(gate["lon"]),
            "gate_hdg": float(gate.get("heading") or 0.0),
            "gate_name": (gate.get("name") or "").split()[-1] if gate.get("name") else "",
        }
        self._taxi_cs.add(cs)
        self._taxi[cs] = st
        self._lock_runway(arr_name, cs, "arr")
        self._cycle_note = None
        self.log("[CYCLE] %s 进场落地：跑道 %s（%s），进近入口沿用当前位置 %.1f nm / %.0f ft"
                 "（池里 %.1f nm，偏出五边 %.1f nm），落地后滑到机位 %s"
                 % (cs, geom["name"], how, d0, alt0,
                    ctmod.dist_to_thr(geom, float(f["lat"]), float(f["lon"])),
                    ctmod.lateral_nm(geom, float(f["lat"]), float(f["lon"])),
                    st["gate_name"] or "?"))
        return 1

    def _assign_taxi(self, selected, icao, lat, lon):
        """挑一架地面飞机推出，然后接上滑行道沿真实中心线走一段。

        两个硬前提：
        1. **机尾方向**（推出方向）25 m 内没有被别的 AI 挡住——推出是往后走，
           机头方向跟推出无关，以前按机头方向算余量是错的；
        2. 该机场有滑行道网络，且推出终点附近有滑行节点，否则这架就不推。
        也不挑离玩家最近的那一架（留一架静止的便于对照），并且优先挑停在近处的
        那几架（`gate_far` 安排到几百米外的飞机滑走了你根本看不见）。
        """
        cfg_t = self.cfg["traffic"].get("taxi") or {}
        gates = [f for f in selected if (f.get("state") or "") == "gate" and f.get("callsign")]
        if not cfg_t.get("enable", True):
            # 起降循环和滑行共用同一套状态机：滑行关了，起降也一起停，
            # 不能留下一个占了跑道锁却永远不动的飞机
            self._taxi_cs.clear()
            self._taxi.clear()
            self._parked_cs.clear()
            self._reset_runway_locks()
            return 0
        want = max(0, int(cfg_t.get("count", 1)))
        if want == 0:
            self._taxi_cs.clear()
            self._taxi.clear()
            self._parked_cs.clear()
            self._reset_runway_locks()
            return 0

        alive = {f["callsign"] for f in gates}
        # 还在这轮选中里的所有呼号（不只是地面那几架）：进近/起飞的飞机一旦被踢出
        # _taxi_cs，位置就不再由每帧循环独占，0.5 秒的刷新会按池里的原始坐标把它
        # 摆回出生点——表现就是"飞机刚切进五边就不动了/瞬移回天上"。
        selected_cs = {f["callsign"] for f in selected if f.get("callsign")}
        # 已经落地停稳的那几架也要留着：它们虽然不再是"选中航班"，
        # 但用户正看着它停在机位上，不能因为时刻表翻页就消失。
        self._taxi_cs &= (alive | selected_cs | self._parked_cs)
        for cs in list(self._taxi):
            if cs not in self._taxi_cs:
                self._taxi.pop(cs, None)

        active = self._taxi_cs - self._parked_cs
        # 只数"要去起飞"的那几架：进近落地后滑进机位也在这个集合里，
        # 要是把它们算进名额，机场只要一直有落地飞机在滑，起飞就永远排不上
        # （实测一小时只起飞 1 架，4 架落地全在滑行）。
        dep_active = {c for c in active if (self._taxi.get(c) or {}).get("kind") == "dep"}
        if len(dep_active) >= want:
            return len(active)

        # 已经有一架离场飞机在跑道/离场流程里：这会儿别再推第二架出来。
        # 这里按状态机全表找，不能只看 _cycle_cs——两条跑道同时占用时那个只读视图
        # 可能正好返回另一条跑道上的落地机，漏掉正在起飞的离场机。
        busy_dep = False
        for st_dep in self._taxi.values():
            if st_dep.get("kind") == "dep" and st_dep.get("mode") in (
                    "lineup", "takeoff", "climb"):
                busy_dep = True
                break
        if busy_dep:
            return len(active)

        def note(msg):
            if getattr(self, "_taxi_note", None) != msg:
                self._taxi_note = msg
                self.log("[GATE] " + msg)

        if not self.taxiways.has(icao):
            note("%s 没有滑行道数据，机坪全部静止" % icao)
            return len(self._taxi_cs)

        push_m = max(5.0, float(cfg_t.get("pushback_m", 25.0)))
        push_nm = push_m / 1852.0
        gates_sorted = sorted(gates, key=lambda f: ap.haversine_nm(lat, lon, f["lat"], f["lon"]))
        others_all = [(f["lat"], f["lon"], f["callsign"]) for f in gates]

        # 推出之后要往跑道口滑：按"机位到跑道头的直线距离"给路线长度，
        # 这样不是随便走 300 m 就停，而是真的走到跑道头，接着对正起飞。
        dep_geom, dep_how = self._dep_runway_geom(icao)
        if not dep_geom:
            self._note_cycle("%s 没有跑道数据，地面飞机只滑一小段就停" % icao)
        base_len = float(cfg_t.get("taxi_m", 300.0))
        # 为什么先去图上找跑道头最近的节点：离场不是"顺路滑一段"，而是要从机位
        # 精确走到这条起飞跑道的入口；有了目标节点才能用 route() 求真正的最短路，
        # 旧 path() 只按朝向贪心走，会绕远甚至停在离跑道头几公里的地方。
        dep_target = None
        if dep_geom:
            try:
                hit = self.taxiways.nearest_taxi_entry(
                    icao, dep_geom["thr"][0], dep_geom["thr"][1], dep_geom["hdg"])
            except Exception:
                hit = None
            if hit:
                dep_target = int(hit[1])

        best = None
        for f in gates_sorted[1:]:       # [1:] = 跳过离玩家最近的那架
            cs = f["callsign"]
            if cs in self._taxi_cs:
                continue
            # 刚飞走的那架被拉黑了：不能又把它从机位上推一遍，否则每 90 秒左右
            # 就会重复"从同一机位推出"，而它没有实例、起飞不了，等于空转
            if cs in self._blocked or cs in self._parked_cs:
                continue
            # 必须排掉自己：否则采样点会一直在跟自己的机位原点比，永远算出 10 m
            others = [(la, lo) for (la, lo, c) in others_all if c != cs]
            back = (float(f.get("heading", 0.0)) + 180.0) % 360.0
            worst = 1e9
            for i in range(1, 6):
                plat, plon = ap.offset_position(f["lat"], f["lon"], back, push_nm * i / 5.0)
                for (olat, olon) in others:
                    d = ap.haversine_nm(plat, plon, olat, olon) * 1852.0
                    if d < worst:
                        worst = d
            if worst < 15.0:             # 推出的这条道上有人，换一架
                continue
            end = ap.offset_position(f["lat"], f["lon"], back, push_nm)
            # 只在推出方向的扇形里找滑行节点：横着穿过整个机坪去接滑行道很假
            near = self.taxiways.nearest_node(icao, end[0], end[1], prefer_dir=back)
            if not near or near[0] > 120.0:
                continue
            # 顺手把路线预览出来：只有一两个节点、几十米就走到头的死角不能挑，
            # 否则飞机推出去转个身、走几步又停下，看着像原地抖。
            if dep_geom:
                d_thr = ap.haversine_nm(f["lat"], f["lon"],
                                        dep_geom["thr"][0], dep_geom["thr"][1]) * 1852.0
                # 路线一直铺到跑道头：只铺 4 km 的话剩下的几百米到几公里得靠
                # 后面"对正"那一段慢慢挪（实测多花了 6 分钟），铺满就一路滑到头
                taxi_len = min(7000.0, max(base_len, d_thr * 1.35 + 200.0))
            else:
                taxi_len = base_len
            if dep_geom and dep_target is not None:
                # 离场按图上最短路走到跑道口节点，不再让"朝跑道头方向"的贪心
                # 在岔口挑错边；找不到路说明这个机位接不上目标节点，换一架。
                try:
                    pre = self.taxiways.route(
                        icao, near[1], dep_target, avoid_runway=True)
                except Exception:
                    continue
                if not pre:
                    continue
            else:
                if dep_geom:
                    # 数据残缺（没有目标节点）时才退回旧的按方向贪心
                    try:
                        first_dir = twmod.bearing_deg(
                            self.taxiways.node_pos(icao, near[1]), dep_geom["thr"])
                    except Exception:
                        first_dir = back
                else:
                    first_dir = twmod.bearing_deg(
                        end, self.taxiways.node_pos(icao, near[1]))
                try:
                    pre = self.taxiways.path(
                        icao, near[1], taxi_len, first_dir=first_dir)
                except Exception:
                    continue
            plen = 0.0
            pts_all = [end] + list(pre)
            for i in range(1, len(pts_all)):
                plen += ap.haversine_nm(pts_all[i - 1][0], pts_all[i - 1][1],
                                        pts_all[i][0], pts_all[i][1]) * 1852.0
            if plen < 150.0:
                continue
            score = worst - near[0] * 0.4 + min(plen, 400.0) * 0.05
            # 推出滑行优先留给停在近处的飞机：远处那几架滑走了你根本看不见，
            # 而远区机位间距大、推力余量天生容易满足，不给偏置会老是挑到它们。
            if cs not in getattr(self, "_gate_far_cs", set()):
                score += 40.0
            if best is None or score > best[0]:
                best = (score, worst, back, f, end, near[1], near[0], plen)

        if best is None:
            note("没选到能推出的飞机（地面 %d 架：机尾方向太挤或离滑行线太远）" % len(gates))
            return len(self._taxi_cs)

        _score, clearance, back, f, end, node, node_d, plen = best
        cs = f["callsign"]
        self._taxi_cs.add(cs)
        self._taxi_icao = icao
        self._taxi[cs] = {
            "mode": "push", "last": time.time(), "dist": 0.0,
            "base_lat": float(f["lat"]), "base_lon": float(f["lon"]),
            "lat": float(f["lat"]), "lon": float(f["lon"]),
            "heading": float(f.get("heading", 0.0)),
            "icao": icao, "cs": cs,
            "back": back, "node": node, "path": None,
            "travelled": 0.0, "target_hdg": None,
            # 离场：推出 → 滑到跑道口 → 对正 → 滑跑 → 抬轮 → 爬出去 40 nm 消失
            "kind": "dep" if dep_geom else None,
            "rwy": dep_geom, "taxi_len": taxi_len, "dest_node": dep_target,
            "alt_ft": float(dep_geom["field_ft"]) if dep_geom else 0.0,
            "on_ground": True, "speed_kt": 0.0, "total": 0.0,
            "gate_lat": float(f["lat"]), "gate_lon": float(f["lon"]),
            "gate_hdg": float(f.get("heading", 0.0)),
            "gate_name": f.get("gate_name") or "",
        }
        if dep_geom:
            # 推出不占跑道：只在真正要上跑道（对正）时才申请（见 _try_lineup）
            self._cycle_note = None
        self.log("[GATE] %s 从机位 %s 推出：机尾方向余量 %.0f m，滑行线节点 %.0f m，"
                 "路线长 %.0f m%s"
                 % (cs, f.get("gate_name") or "?", clearance, node_d, plen,
                    ("，滑到跑道 %s 起飞" % dep_geom["name"]) if dep_geom else ""))
        return len(self._taxi_cs)
    @staticmethod
    def _gate_group(name):
        """机位分组键：把 313L / 313R 归成同一组（同一物理机位只能停一架）。"""
        n = (name or "").strip().upper().split()[-1] if (name or "").strip() else ""
        if len(n) > 1 and n[-1] in ("L", "R") and n[-2].isdigit():
            return n[:-1]
        return n

    # ------------------------------------------------------------ 每轮刷新
    def update(self, hour, lat, lon):
        """一次刷新：算选中航班并与现存实例对齐。返回报告字典。"""
        level = self.cfg["traffic"].get("level", "medium")
        limit = cfgmod.level_limit(self.cfg, level)
        rng = cfgmod.range_nm(self.cfg, level)

        table = ap.load_airports(os.path.join(self.plugin_dir, "data", "airports.json"))
        detect_nm = float(self.cfg["traffic"].get("airport_detect_nm", 15.0))
        icao, dist = ap.nearest_airport(lat, lon, table, max_nm=detect_nm)

        if icao is None and self.cfg["traffic"].get("only_when_near_airport"):
            self._clear_all()
            self.last_report = {"airport": None, "hour": hour, "selected": 0, "level": level,
                                "reason": "不在任何机场附近"}
            return self.last_report

        pool_flights = self._get_airport_pool(icao) if icao else []

        ctx = {
            "hour": hour,
            "lat": lat,
            "lon": lon,
            "limit": limit,
            "min_keep": int(self.cfg["traffic"].get("min_keep", 5)),
            "range_enable": bool(self.cfg["range"].get("enable", True)),
            "range_strict": bool(self.cfg["range"].get("strict", False)),
            "range_nm": rng,
            "hard_cut_nm": float(self.cfg["range"].get("hard_cut_nm", 20.0)),
            "gate_quota": int((self.cfg["traffic"].get("gate_quota") or {}).get(level, 0)),
            "gate_cap": int((self.cfg["traffic"].get("gate_cap") or {}).get(level, 0)),
            # 进近配额：落地循环要有候选（只剩一两架时前机一落、后机一复飞，跑道就空着）
            "approach_quota": int((self.cfg["traffic"].get("approach_quota") or {}).get(level, 0)),
            # 停机位上的飞机不按时段消失：夜里机坪也该停着飞机
            "gate_ignore_hours": bool(self.cfg["traffic"].get("gate_ignore_hours", True)),
            "scoring": self.cfg["scoring"],
            "csl_match_fn": self.csl_index.match,
            "airport_icao": icao,
            "airport_table": table,
            # 起讫机场：进近从起飞机场方向进场、离场朝到达机场方向走（见 pool.route_for）
            "routes": self.cfg.get("routes"),
        }

        selected, report = poolmod.select_flights(pool_flights, self.fallback_pool, ctx)
        # 地面飞机挪到离你最近的空机位（池里那套方位距离可能落在航站楼另一头）
        self._ref_elev_ft = None
        self._field_lat = self._field_lon = None
        if icao:
            try:
                self._ref_elev_ft = float(table[icao][4])
                self._field_lat = float(table[icao][2])
                self._field_lon = float(table[icao][3])
            except Exception:
                self._ref_elev_ft = None
        if icao != getattr(self, "_ref_icao", None):
            # 换机场了：高程缓存和诊断记录都得重来，否则会沿用上一个机场的地面高度
            self._ground_cache.clear()
            self._alt_logged.clear()
            self._ref_icao = icao
        self._bind_nearby_gates(selected, icao, lat, lon)
        self._sync_instances(selected, hour)

        report.update({
            "airport": icao,
            "airport_dist_nm": round(dist, 1) if dist < 900 else None,
            "hour": round(hour, 2),
            "level": level,
            "range_nm": rng,
            "live": len(self._flights),
            "gate_count": sum(1 for f in selected if (f.get("state") or "") == "gate"),
            "max_dist_nm": round(max([ap.haversine_nm(lat, lon, f.get("lat", lat), f.get("lon", lon))
                                      for f in selected], default=0.0), 1),
            "min_dist_nm": round(min([ap.haversine_nm(lat, lon, f.get("lat", lat), f.get("lon", lon))
                                      for f in selected], default=0.0), 2),
        })
        self.last_report = report
        return report

    # ------------------------------------------------------------ 实例同步
    def _anim_values(self, flight, st=None, agl_ft=None, phase=None):
        """按 CSL 模型依赖的 dataref 顺序，给这架飞机算一组动画值。

        为什么必须有：X-CSL 的 obj 里，起落架是用 `ANIM_hide ... libxplanemp/controls/gear_ratio`
        做开关的——gear_ratio 在 0~0 区间显示"收起"的那套网格，在 0.1~1 显示"放下"的腿。
        dataref 不存在或值是 0，飞机就永远是收轮姿态、机身直接贴在地上。

        灯光按真实运行习惯给：
        - 停在机位：只留红绿白航行灯。机务上下客/加油时防撞灯必须关，
          频闪、滑行、着陆灯更不会开（用户明确提过"机位上别开着陆灯"）。
        - 巡航：收干净，只留航行灯 + 防撞灯 + 频闪。
        - 进近：离地低于 `[traffic] gear_down_agl_ft`（出厂 3 000 ft，国内口径
          "不早于 8 NM / 截获下滑道 <3 000 ft AFE 时先到者为准"）放轮、襟翼 0.8、开着陆灯。
        - 起飞：抬轮后确认正爬升率就收轮，判据是离地 `[traffic] gear_up_agl_ft`
          （出厂 250 ft，真机常见 100~500 ft）；起飞襟翼 0.3，爬过 1 000 ft 收干净。
          这两个门限以前共用一个数，所以离场飞机带着轮子爬到 3 000 ft 才收——又丑又不对。
        - 复飞（`phase="go_around"`，或状态机 mode=`go_around`）：真机是推满推力 →
          确认正爬升率 → 收轮，所以按**收轮门限**判（250 ft 离地），襟翼先收到 0.15、
          过了 1 000 ft 收干净，着陆灯到 1 000 ft 关掉。以前复飞被当成"进近"，
          一路挂着轮子和落地襟翼爬到 3 000 ft，看着像没复飞。

        `agl_ft` 是"离地高度"的外部覆盖值：每帧推进那条路径会把**实时**高度算成 AGL
        传进来。不传就退回池里 / 状态机里的那份（静态）。不这么做的话，一架从 4 000 ft
        一路下到 2 000 ft 的进近机，起落架只会按出生那一刻的高度定格，永远不收也不放。

        起降循环里的飞机（``st`` 不为空）位置和高度由状态机给，所以灯光/起落架
        也按状态机的阶段来：接地滑跑关灯收起襟翼、抬轮后收轮、爬出门限后收干净。
        """
        # 放轮门限（进近）和收轮门限（起飞）是两件事，不能共用一个数：
        # 国内运行口径是"进近不早于距跑道入口 8 NM；截获下滑道高度 <3 000 ft AFE 时
        # 以下滑道动 / 8 NM 先到者为准"，而起飞是"确认正爬升率就收轮"，常见离地
        # 100~500 ft。以前两者都吃 3 000 ft，结果离场飞机带着轮子爬到 3 000 ft 才收。
        tcfg = self.cfg.get("traffic") or {}
        down_agl, up_agl = 3000.0, 250.0
        try:
            down_agl = float(tcfg.get("gear_down_agl_ft",
                                      tcfg.get("gear_agl_ft", 3000.0)) or 3000.0)
        except (TypeError, ValueError):
            pass
        try:
            up_agl = float(tcfg.get("gear_up_agl_ft", 250.0) or 250.0)
        except (TypeError, ValueError):
            pass

        refs = self.xp.ensure_csl_datarefs()
        if not refs:
            return ()
        if st:
            mode = st.get("mode") or ""
            on_ground = bool(st.get("on_ground", True))
            parked = mode in ("park", "hold")
            field = float((st.get("rwy") or {}).get("field_ft") or 0.0)
            agl = 0.0 if on_ground else max(0.0, float(st.get("alt_ft") or 0.0) - field)
            gate = parked
            rolling = mode in ("takeoff", "rollout")
            taxi = on_ground and not parked and not rolling
            approach = mode in ("final_in", "final_cr")
            climbing = mode == "climb"
            going_around = mode == "go_around"
            airborne = not on_ground and (approach or climbing or going_around)
            gear_down = bool(gate or on_ground
                             or (approach and agl < down_agl)
                             or ((climbing or going_around) and agl < up_agl))
            if rolling:
                flap, slat = 0.3, 0.6          # 起飞襟翼（5~15 的样子），抬轮后收
            elif climbing or going_around:
                flap, slat = (0.15, 0.6) if agl < 1000.0 else (0.0, 0.0)
            elif approach and agl < down_agl:
                flap, slat = 0.8, 0.6
            else:
                flap, slat = 0.0, 0.0
            landing_lites = bool(rolling or (approach and agl < down_agl)
                                 or ((climbing or going_around) and agl < 1000.0))
        else:
            gate = (flight.get("state") or "") == "gate"
            taxi = (flight.get("callsign") or "") in self._taxi_cs and not gate
            # 池里一般只有海拔 alt_ft，没有"离地高度"。以前这里 `alt_agl_ft` 缺省成 0，
            # 于是每架非机位的飞机都被判成"贴地"（low=True）——**所有巡航中的飞机
            # 都放下了起落架、还带着襟翼**。真正的 AGL 得用海拔减本场标高。
            try:
                agl = float(flight.get("alt_agl_ft") or 0.0)
            except (TypeError, ValueError):
                agl = 0.0
            if agl_ft is not None:
                # 每帧推进那条路径给的实时离地高度，比池里那份出生值可信
                try:
                    agl = max(0.0, float(agl_ft))
                except (TypeError, ValueError):
                    pass
            if agl <= 0.0:
                field = getattr(self, "_ref_elev_ft", None)
                field = float(field) if field is not None else 0.0
                try:
                    agl = max(0.0, float(flight.get("alt_ft") or 0.0) - field)
                except (TypeError, ValueError):
                    agl = 0.0
            approach = (flight.get("state") or "").lower() == "approach"
            climbing = (flight.get("state") or "").lower() in ("climb", "climbing")
            going_around = (phase == "go_around")
            rolling = False
            airborne = not gate and not taxi
            gear_down = bool(gate or taxi
                             or (approach and not going_around and agl < down_agl)
                             or (going_around and agl < up_agl))
            if going_around:
                # 复飞：轮子按收轮门限走，襟翼先收到 0.15、过 1 000 ft 收干净
                flap, slat = (0.15, 0.6) if agl < 1000.0 else (0.0, 0.0)
            elif approach and not taxi and agl < down_agl:
                flap, slat = 0.8, 0.6
            elif climbing and agl < 1000.0:
                flap, slat = 0.15, 0.6
            else:
                flap, slat = 0.0, 0.0
            landing_lites = bool(((approach and not going_around and not taxi
                                   and agl < down_agl))
                                 or (going_around and agl < 1000.0))

        val = {
            "gear_ratio": 1.0 if gear_down else 0.0,
            "flap_ratio": flap,
            "slat_ratio": slat,
            "speed_brake_ratio": 0.6 if (st and (st.get("mode") or "") == "rollout") else 0.0,
            # 停住的飞机发动机是关的；滑行中的给一点点，风扇会缓慢转
            "thrust_ratio": 0.0 if gate else (0.12 if taxi else (0.35 if approach else 0.6)),
            # 灯光
            "nav_lites_on": 1.0,                                    # 红绿白航行灯：一直亮
            "beacon_lites_on": 1.0 if (taxi or not gate) else 0.0,  # 防撞灯：滑行开、停位关
            "strobe_lites_on": 1.0 if airborne else 0.0,            # 频闪：离地/跑道滑跑才开
            "taxi_lites_on": 1.0 if taxi else 0.0,                  # 滑行灯：只有滑行开
            # 着陆灯：跑道上的滑跑/起飞/接地滑跑要开，机坪滑行不开
            # （以前滑行阶段也算在 low 里，结果机坪上一路开着着陆灯，用户提过这个）
            "landing_lites_on": 1.0 if landing_lites else 0.0,
        }
        prefix = "libxplanemp/controls/"
        return tuple(val.get(n[len(prefix):], 0.0) if n.startswith(prefix) else 0.0
                     for n in refs)

    def _sync_instances(self, selected, hour):
        wanted = {f["callsign"]: f for f in selected}
        now = time.time()
        # 离场飞到 40 nm 被销毁的那几架，一段时间内别再按池里坐标重新造出来
        if self._blocked:
            for cs in [c for c, t in self._blocked.items() if t <= now]:
                self._blocked.pop(cs, None)
            for cs in list(self._blocked):
                wanted.pop(cs, None)

        # 1) 删掉不再需要的（已经落地停稳的那几架除外：它们虽然不再是"选中航班"，
        #    但用户正看着它停在机位上，不能因为时刻表翻页就消失）
        for callsign in list(self._flights.keys()):
            if callsign not in wanted and callsign not in self._parked_cs:
                self._destroy(callsign)

        # 2) 新建 / 更新
        for callsign, f in wanted.items():
            entry = self.csl_index.match_entry(f.get("ac_type", ""), f.get("airline_icao", ""))
            if not entry or not entry.objs:
                if self.cfg["log"].get("log_csl_miss", True):
                    self.log("[CSL] 缺模型，跳过 %s(%s|%s)"
                             % (callsign, f.get("airline_icao"), f.get("ac_type")))
                self._destroy(callsign)
                continue

            cur = self._flights.get(callsign)
            if cur and cur["objs"] != entry.objs:
                self._destroy(callsign)
                cur = None

            if cur:
                # 自愈：obj 的状态如果在建成之后才变（比如当时是同步硬建的），
                # 说明那个实例可能是永不出图的空实例，重建一次。
                now_ready = tuple(bool(self.xp.obj_handle(o)) for o in cur["objs"])
                if now_ready != cur.get("ready", now_ready):
                    self._destroy(callsign)
                    cur = None

            if not cur:
                cur = self._create(callsign, f, entry)

            # 起降循环管着的那几架，位置**只**归每帧循环（tick_ground）写，这里一律不碰。
            #
            # 以前这里留了个"超过 1 秒没被每帧循环碰到就退回这里写"的兜底，看着很保险，
            # 实际是"一架飞机两个写者"：主循环 0.5 秒写一次池里的原始高度（进场机是
            # 出生高度 6825 ft），每帧循环写一次状态机正在下降的高度。只要有一次帧空档
            # 超过 1 秒（真机日志里就有 1.036 秒的空档），兜底就触发，飞机被"抬"回
            # 6825 ft，下一帧又被状态机拉下来——表现就是同一架飞机高度反复上下跳。
            # 现在只留一个写者：每帧循环万一没跑，飞机停在原处（静止），绝不跳。
            if cur and (callsign in self._taxi_cs or callsign in self._taxi
                        or self._holds_runway(callsign) or callsign in self._parked_cs):
                cur["flight"] = f        # 只换引用，让每帧循环读到的字段是新的
                cur["ac_type"] = (f.get("ac_type") or "").upper()
                # "地面/空中"只能由每帧那条路径写。这里以前无条件写 on_ground=True，
                # 把一架还在五边上的进近机标成"地面"：标签/雷达/灯光就跟着在
                # "地面"和"进近高度"之间每 0.5 秒翻一次——正是"频闪式跳动"。
                # 起降循环管着的这架也一样，一律不碰它的位置和状态。
                if self._holds_runway(callsign):
                    cur["cyc"] = True
                continue

            # 空中背景航班：每帧的 `tick_air` 是主写者。只要它最近跑过（`t_air` 很新），
            # 这里只换引用、不插一脚；但万一 `tick_air` 根本没跑（用户实测"天空只有
            # 一架在动"就是这条路径整体没生效），这里就顶上去按 0.5 秒一步推进——
            # 宁可稍顿一下，也不能让整片天空定在出生点。
            if cur and cur.get("driven") and (f.get("state") or "") != "gate":
                if now - float(cur.get("t_air") or 0.0) < 1.2:
                    cur["flight"] = f
                    cur["ac_type"] = (f.get("ac_type") or "").upper()
                    cur["on_ground"] = False
                    continue

            if cur:
                lat, lon = self._advance(callsign, f)
                if callsign not in self._flights:
                    continue      # 刚刚飞到边界被回收了，别再往回收掉的实例上写
                heading = f.get("heading", 0.0)
                # 滑行/推出的机头朝向由状态机给（推出去再转弯），不能每轮都取池里的机位朝向
                _st = self._taxi.get(callsign)
                if _st is not None and _st.get("heading") is not None:
                    heading = float(_st["heading"])
                offset = float(self.cfg["traffic"].get("gate_alt_offset_ft", 0.0) or 0.0)

                # 地面飞机：位置直接取"探针给出的局部坐标"，完全不做海拔换算。
                # 换成"英尺 → MSL 米 → local y"会夹进大地水准面差异（成都约 11 米），
                # 飞机就会整架沉到地面以下，只露尾翼。
                local = None
                if f.get("state") == "gate":
                    # 走同一个带缓存的口子：停着的飞机只探一次地形。
                    # 以前每 0.5 秒给十几架各打一次 4000 m 的射线，全挤在同一帧里，
                    # 就是"隔半秒卡一下"的那一下。
                    local = self._ground_local(callsign, lat, lon)
                    if local is None and cur.get("local") is not None:
                        # 探针打空：用上一帧的 y（机坪是平的），不要退回池里的海拔
                        base = self.xp.world_to_local(lat, lon, 0.0)
                        if base is not None:
                            local = (float(base[0]), float(cur["local"][1]), float(base[2]))
                    if local is not None:
                        above = float(f.get("alt_agl_ft", 0.0) or 0.0) + offset
                        local = (local[0], local[1] + above * 0.3048, local[2])
                        self._ground_alt(lat, lon)      # 顺便打一行 [ALT] 诊断
                        self._note_alt(callsign, float(local[1]) / 0.3048, "0.5秒刷新/地面")

                ok = False
                data = self._anim_values(f, self._taxi.get(callsign))
                for inst in cur["insts"]:
                    # 多部件同位置叠加：机身 + 涂装层各自一个实例
                    if local is not None:
                        placed = self.xp.set_instance_local(
                            inst, local[0], local[1], local[2], heading, 0.0, 0.0, data)
                    else:
                        placed = self.xp.set_instance_position(
                            inst, lat, lon,
                            float(f.get("alt_ft", 0.0) or 0.0) + offset,
                            heading, 0.0, 0.0, data)
                        self._note_alt(callsign, float(f.get("alt_ft", 0.0) or 0.0),
                                       "0.5秒刷新")
                    if placed:
                        ok = True
                if ok:
                    cur["pos"] = (lat, lon)
                    # 顺手把"实际摆放用的局部坐标"存下来，座舱浮字直接复用。
                    # 标签若自己再走 world_to_local，地面飞机就会差一个大地水准面
                    # 高度（成都约 11 米），标签跟飞机对不上位置。
                    cur["local"] = local
                    cur["heading"] = heading
                    cur["ac_type"] = (f.get("ac_type") or "").upper()
                    cur["on_ground"] = (f.get("state") == "gate")
                    # 高度也得存下来：`tick_air` 每帧从 rec 里取当前高度往前推，
                    # 这里不写它就只能去读池里的原始值（甚至直接 KeyError），
                    # 结果是"刚建好的那几架永远停在出生点不动"。
                    cur["alt_ft"] = float(f.get("alt_ft", 0.0) or 0.0)
                    # 空中航班：从下一帧起位置归 `tick_air`（每帧一小步）。motion 关着
                    # 就还是老样子，一直由这里每半秒摆一次。
                    cur["driven"] = bool((self.cfg.get("motion") or {}).get(
                        "enable", False)) and (f.get("state") or "") != "gate"

    def _create(self, callsign, flight, entry):
        """为一个 CSL 条目建实例组：条目有 N 个 obj 部件，就建 N 个重合的实例。

        关键（踩过的坑）：必须等 obj 真正加载完成才能建实例。obj 还在异步加载时
        建出来的实例是"空实例"——位置对、不报错、永远不渲染，表现出来就是
        "地图上有、3D 里什么都没有"。所以这里用 loadObjectAsync 的回调登记 handle，
        没登记上就本轮跳过，下一轮再来；绝不在"对象还没就绪"时建实例。
        """
        handles = []
        pending = 0
        for obj_path in entry.objs:
            handle = self.xp.obj_handle(obj_path)
            if not handle:
                self.xp.load_object_async(obj_path)      # 发起加载；已在加载中则是空操作
                handle = self.xp.obj_handle(obj_path)
                if not handle:
                    # 回调迟迟不来时不能无限等：超过 8 秒才退回同步加载碰运气
                    wait = self.xp.obj_wait_sec(obj_path)
                    if wait is None or wait >= 8.0:
                        h = self.xp.load_object(obj_path)
                        if h:
                            self.xp.register_object(obj_path, h)
                            handle = h
                    if not handle:
                        pending += 1
                        continue
            handles.append(handle)

        # 整组部件必须全部就绪才建实例：缺一个就先不建，否则会留下"半个飞机"的
        # 空实例；而且必须在本轮把所有未就绪的部件都发起加载，否则永远凑不齐。
        if pending:
            if callsign not in self._pending_logged:
                self._pending_logged.add(callsign)
                self.log("[XP] %s 有 %d 个部件还在加载，本机暂缓"
                         % (callsign, pending))
            return None

        if not handles:
            return None

        insts = []
        anim = self.xp.ensure_csl_datarefs()
        for handle in handles:
            inst = self.xp.create_instance(handle, anim)
            if inst:
                insts.append(inst)
        if not insts:
            return None

        rec = {"flight": flight, "insts": insts, "objs": list(entry.objs),
               "pos": None, "t": time.time(),
               "ready": tuple(bool(self.xp.obj_handle(o)) for o in entry.objs)}
        self._pending_logged.discard(callsign)
        self._flights[callsign] = rec
        return rec

    def _destroy(self, callsign):
        rec = self._flights.pop(callsign, None)
        self._motion.pop(callsign, None)
        self._gnd_probe.pop(callsign, None)      # 别忘了地面坐标缓存
        if not rec:
            return
        for inst in rec["insts"]:
            self.xp.destroy_instance(inst)

    # ------------------------------------------------------------ 地面高程
    def _ground_alt(self, lat, lon):
        """该点的真实地面海拔（英尺）。

        数据源优先级：地形探针 → 玩家脚下的 ground_elev → 机场参考标高。
        探针/ground_elev 都会先用机场参考标高做合理性校验：偏离超过 300 ft 说明拿到的
        是无效值（探针打空、读到 0 等），宁可退回参考标高，也不要让整机埋进地里。

        机场参考标高只是整场的代表值，和具体机坪可能差十几英尺——按参考标高摆飞机，
        在某些机坪会整机埋进地面，表现就是"只有尾翼露出来"。
        """
        key = (round(lat, 5), round(lon, 5))
        if key in self._ground_cache:
            return self._ground_cache[key]

        ref = self._ref_elev_ft
        probe = self.xp.probe_ground_alt_ft(lat, lon)
        ge = self.xp.read_ground_elev_ft()
        player = self.xp.read_player_ground_ft()

        chosen, src = None, "参考标高"
        # 玩家自己贴地时，他的高度就是最可靠的参照（他的飞机一定是正常停着的）
        for name, val in (("玩家高度", player), ("探针", probe), ("ground_elev", ge)):
            if val is None:
                continue
            if ref is not None and abs(val - ref) > 300.0:
                continue          # 不合理，跳过
            chosen, src = val, name
            break
        if chosen is None:
            chosen = ref

        if chosen is not None:
            self._ground_cache[key] = chosen
            if len(self._ground_cache) > 400:
                self._ground_cache.clear()
            if key not in self._alt_logged:
                self._alt_logged.add(key)
                self.log("[ALT] %.5f/%.5f 玩家 %s / 探针 %s / ground_elev %s / 参考 %s → 采用 %.0f ft（%s）"
                         % (lat, lon,
                            ("%.0f" % player) if player is not None else "无",
                            ("%.0f" % probe) if probe is not None else "无",
                            ("%.0f" % ge) if ge is not None else "无",
                            ("%.0f" % ref) if ref is not None else "无",
                            chosen, src))
        return chosen

    def _ground_ref_y(self):
        """整场参考的局部 y（米）：只探一次，探不到就算了。

        用途只有一个——某架飞机的探针第一次就打空时，给它一个"地面在哪"的兜底，
        免得退回池里的海拔、和邻居差几十英尺。挑跑道头附近探，探针命中率高。
        """
        if self._gnd_ref_y_m is not None:
            return self._gnd_ref_y_m
        geom = getattr(self, "_gnd_ref_geom", None)
        if not geom:
            icao = getattr(self, "_ref_icao", None)
            if icao:
                geom, _how = self._arr_runway_geom(icao)
                self._gnd_ref_geom = geom
        if not geom:
            return None
        for d in (0.0, 0.2, 0.5):
            pt = ap.offset_position(geom["thr"][0], geom["thr"][1],
                                    (geom["hdg"] + 180.0) % 360.0, d)
            loc = self.xp.probe_ground_local(pt[0], pt[1])
            if loc is not None:
                self._gnd_ref_y_m = float(loc[1])
                self.log("[ALT] 整场参考地面 y=%.1f m（跑道头附近探到）" % self._gnd_ref_y_m)
                return self._gnd_ref_y_m
        return None

    def _clear_all(self):
        for callsign in list(self._flights.keys()):
            self._destroy(callsign)
        # 起降循环和滑行状态一并清掉：否则跑道锁会一直挂在"那架已经不存在的飞机"上，
        # 关掉总开关再打开，就再也放不出下一架起降了
        self._taxi_cs.clear()
        self._taxi.clear()
        self._parked_cs.clear()
        self._alt_seen.clear()
        self._bob_log.clear()
        self._alt_hist.clear()
        self._flk_log.clear()
        self._reset_runway_locks()

    # ------------------------------------------------------------ 简易位移
    def _advance(self, callsign, flight):
        """motion.enable 打开时按航向缓慢移动（基础版默认关闭，保持静态稳定）。"""
        if callsign in self._taxi_cs:
            return self._advance_taxi(callsign, flight)
        # 停在机位上的飞机永远不动：`motion` 只管空中的。曾经这里没有这条判断，
        # 一旦 motion 打开，机位上的飞机也会按池里 speed 沿机头方向"滑"出去，
        # 漂到 8 nm 再被回弹——机坪上一片航班全在打滑。
        if (flight.get("state") or "") == "gate":
            return flight["lat"], flight["lon"]
        if not self.cfg.get("motion", {}).get("enable", False):
            return flight["lat"], flight["lon"]

        now = time.time()
        rec = self._flights.get(callsign)
        base_lat, base_lon = flight["lat"], flight["lon"]
        cur = self._motion.get(callsign, (base_lat, base_lon))
        if rec and rec.get("pos"):
            cur = rec["pos"]

        dt = max(0.0, min(2.0, now - (rec["t"] if rec else now)))
        if rec:
            rec["t"] = now
        speed = float(flight.get("speed_kts", 0.0))
        if speed <= 0 or dt <= 0:
            return cur
        step_nm = speed * dt / 3600.0
        lat, lon = ap.offset_position(cur[0], cur[1], flight.get("heading", 0.0), step_nm)

        # 这里以前"漂出 max_drift_nm 就拉回池里的原点"：飞机飞出去几海里嗖地弹回来，
        # 就是用户说的"一顿一顿/来回抽"。现在不回拉，改成和 tick_air 一样：
        # 离机场太远就回收，过一会儿由池里别的航班顶上。
        edge = float((self.cfg.get("circuit") or {}).get("despawn_nm", ctmod.DESPAWN_NM))
        if self._field_lat is not None and ap.haversine_nm(
                self._field_lat, self._field_lon, lat, lon) >= edge:
            self._blocked[callsign] = time.time() + AIR_RESPAWN_S
            self._air_hit += 1
            self._destroy(callsign)
            return base_lat, base_lon
        self._motion[callsign] = (lat, lon)
        return lat, lon

    def _advance_taxi(self, callsign, flight):
        """地面移动：直线倒车推出 → 一边转机头一边沿滑行中心线滑走。

        两段，不能合成一段：
        1. **推出**：机头朝向完全不变，整体沿机尾方向平移。真机是拖车推的，
           飞机自己不会倒车，更不会在机位上原地把机头转过去。
        2. **滑行**：拖车脱钩后飞机自己往前开。位置严格贴着 apt.dat 的滑行中心线
           （按走过的长度在折线上插值），机头用有限角速度去追"前方 8 米处那个点"。
           机头还没对准时**速度会自动压下来**，所以看上去是"慢慢转身挪出去"，
           而不是原地打转、也不是横着平移。
        """
        cfg_t = self.cfg["traffic"].get("taxi") or {}
        push_m = max(5.0, float(cfg_t.get("pushback_m", 25.0)))
        push_v = max(0.1, float(cfg_t.get("pushback_mps", 0.8)))
        taxi_v = max(0.3, float(cfg_t.get("taxi_mps", 2.5)))
        radius = max(6.0, float(cfg_t.get("turn_radius_m", 9.0)))
        turn_dps = max(3.0, float(cfg_t.get("turn_dps", 25.0)))
        look = max(4.0, float(cfg_t.get("lookahead_m", 8.0)))
        omega = min(turn_dps, math.degrees(taxi_v / radius))
        now = time.time()

        st = self._taxi.get(callsign)
        if st is None:
            hdg0 = float(flight.get("heading", 0.0))
            st = {"mode": "push", "last": now, "dist": 0.0,
                  "base_lat": float(flight["lat"]), "base_lon": float(flight["lon"]),
                  "lat": float(flight["lat"]), "lon": float(flight["lon"]),
                  "heading": hdg0, "back": (hdg0 + 180.0) % 360.0,
                  "icao": getattr(self, "_taxi_icao", None), "cs": callsign,
                  "node": None, "path": None, "travelled": 0.0, "total": 0.0}
            self._taxi[callsign] = st
        dt = max(0.0, min(2.0, now - st["last"]))
        st["last"] = now

        if st.get("mode") == "push":
            st["dist"] = min(push_m, st["dist"] + push_v * dt)
            lat, lon = ap.offset_position(st["base_lat"], st["base_lon"], st["back"],
                                          st["dist"] / 1852.0)
            st["lat"], st["lon"] = lat, lon
            if st["dist"] >= push_m - 1e-9:
                self._start_taxi_path(st)
            return st["lat"], st["lon"]

        mode = st.get("mode") or "taxi"
        if mode not in ("taxi", "taxi_in"):
            return self._advance_cycle(callsign, st, dt)

        path = st.get("path") or []
        total = float(st.get("total") or 0.0)
        if len(path) < 2 or total <= 0.0:
            return st["lat"], st["lon"]

        # 机头先追"前方 look 米"的路径点
        ahead = self._walk(path, min(total, st["travelled"] + look))
        if ahead:
            desired = twmod.bearing_deg((st["lat"], st["lon"]), (ahead[0], ahead[1]))
            diff = ((desired - st["heading"] + 540.0) % 360.0) - 180.0
            step = omega * dt
            st["heading"] = (st["heading"] + max(-step, min(step, diff))) % 360.0
        else:
            diff = 0.0

        # 机头还没对准就把速度压下来：整体看上去是"减速转身、转身后加速滑出"
        ad = abs(diff)
        base_v = taxi_v
        if st.get("kind") == "dep":
            # 去起飞要滑几公里（机型离跑道口本来就远），按 10 kt 级别的滑行速度走，
            # 否则从廊桥滑到跑道口要二十多分钟
            base_v = max(taxi_v, float((self.cfg["traffic"].get("taxi") or {})
                                       .get("depart_taxi_mps", 5.0)))
        elif st.get("kind") == "arr":
            # 落地后进机位也走快点：真实落地后脱离跑道、滑到廊桥就是 10~15 kt，
            # 用 5 kt 慢慢挪的话一趟落地要拖二十多分钟，用户根本等不到"停稳"
            base_v = max(taxi_v, float((self.cfg["traffic"].get("taxi") or {})
                                       .get("arrive_taxi_mps", 5.5)))
        if ad < 20.0:
            spd = base_v
        elif ad < 90.0:
            spd = base_v * 0.55
        else:
            spd = base_v * 0.30
        st["travelled"] = min(total, st["travelled"] + spd * dt)
        pos = self._walk(path, st["travelled"])
        if pos:
            st["lat"], st["lon"] = pos[0], pos[1]
        if st["travelled"] >= total - 1e-9:
            if st.get("kind") == "dep" and st.get("rwy"):
                # 滑到跑道口了：先申请跑道，拿到才滑进去对正，否则在等待线上等
                self._try_lineup(st)
            elif st.get("kind") == "arr":
                # 到达航班：路线尽头还不一定是机位，最后一段直线开进去
                st["mode"] = "connect"
                st["dist"] = 0.0
            else:
                st["mode"] = "hold"
                self.log("[GATE] %s 滑到路线尽头，停在滑行道上等许可" % (st.get("cs") or "?"))
        return st["lat"], st["lon"]

    # ------------------------------------------------------------ 起降阶段
    def _advance_cycle(self, callsign, st, dt):
        """起降状态机的非滑行阶段：进场、接地、滑跑、脱离、起飞、爬升。

        所有阶段都只做两件事：改 ``st`` 里的 lat/lon/alt_ft/speed_kt/heading，
        再切 ``mode``。摆飞机由 ``tick_ground`` 统一回写，所以这里不碰实例。

        为什么按阶段拆这么细：飞机"瞬移"或"贴地滑行"只要有一个阶段算错，
        画面上立刻就是穿模/跳变。拆开之后每一段都可以在 check_circuit.py 里断言。
        """
        g = st.get("rwy")
        cs = st.get("cs") or callsign
        if not g:
            st["mode"] = "hold"
            return st["lat"], st["lon"]

        cfg_c = self.cfg.get("circuit") or {}
        edge_nm = float(cfg_c.get("despawn_nm", ctmod.DESPAWN_NM))

        # ---- 五边前段：从池里那个出生点斜着切向五边入口（真机叫"雷达引导"）
        if st["mode"] == "final_in":
            faf = st.get("faf") or ctmod.faf_point(g)
            d_faf = ap.haversine_nm(st["lat"], st["lon"], faf[0], faf[1])
            want = ap.bearing_deg(st["lat"], st["lon"], faf[0], faf[1])
            st["heading"] = ctmod.turn_step(st["heading"], want, 3.0 * dt)   # 标准 3°/s
            spd = min(float(st.get("speed_kt") or 190.0),
                      float(cfg_c.get("approach_speed_kt", 190.0)))
            st["speed_kt"] = spd
            nlat, nlon, _dn = ctmod.advance(st["lat"], st["lon"], st["heading"], spd, dt)
            st["lat"], st["lon"] = nlat, nlon
            d_thr = ctmod.dist_to_thr(g, st["lat"], st["lon"])
            # 目标高度取"五边入口该有的高度"（3° 在 8 nm 处 ≈ 场高 + 2546 ft），
            # **不按当前距跑道头的距离算**。原因是这段是往外飞向五边入口的，
            # 距跑道头会先变大：按距离算剖面，目标高度会跟着往上涨，飞机就
            # "先掉下去、再爬回来"，看起来就是高度上下跳。固定成入口高度后，
            # 这一段是纯下降（只降不升），到入口时正好落在 3° 剖面上。
            tgt = ctmod.approach_alt_ft(g["field_ft"], ctmod.FAF_NM,
                                        cap_ft=float(st.get("cap_alt") or 0.0) or None)
            self._sink_alt(st, tgt, DESCENT_FPM_IN / 60.0 * dt, max_up_ft=0.0)
            side_now = abs(ctmod.lateral_nm(g, st["lat"], st["lon"]))
            if d_faf <= 0.35 and side_now <= 1.5:
                # 必须"到了五边入口、而且横向已经收进来"才切五边。
                # 只看"距跑道头不足 8 nm"是不行的：飞机可能正横着 6 nm 从旁边掠过，
                # 那时候切五边就会绕着跑道转圈（实测接地航向 275°，正对跑道是 022°）。
                st["mode"] = "final_cr"
                st["dist_nm"] = d_thr
                self.log("[CYCLE] %s 切上跑道 %s 五边：%.1f nm / %.0f ft"
                         % (cs, g["name"], d_thr, st["alt_ft"]))
            return st["lat"], st["lon"]

        # ---- 五边后段：追着中心线前方 0.7 nm 的那个点飞（真机叫"切入五边"），
        #      横向偏差会随着接近跑道头自然收敛到 0，不做任何位置吸附/瞬移
        if st["mode"] == "final_cr":
            # 带符号的沿跑道坐标：入口外（五边侧）为负，入口内为正。
            # dist_to_thr 只有距离大小，入口内外都是正数；以前用它判断接地，
            # 结果一过入口前 0.12 nm 就切 rollout，飞机被放到入口外接地。
            along_nm = ctmod.along_runway_nm(g, st["lat"], st["lon"])
            before_nm = -along_nm          # 五边一侧距入口还有多少 nm（入口内为负）
            # 横向还差得远时把瞄准点放远一点（切角约 30°），偏得少就贴着 0.7 nm 追，
            # 这样既不会"横着切过去"，也不会在最后 1 nm 里猛打方向
            side = abs(ctmod.lateral_nm(g, st["lat"], st["lon"]))
            if side > 2.0:
                # 追丢了（横向反而拉大）就退回去重新进近，绝不让它横着跑道穿过去
                st["mode"] = "final_in"
                st["cap_alt"] = st["alt_ft"]
                self.log("[CYCLE] %s 五边偏出 %.1f nm，退回去重新进近" % (cs, side))
                return st["lat"], st["lon"]
            lead_nm = min(4.0, max(0.7, side * 5.0))
            # 瞄准点取"当前位置前方 lead_nm"的中心线延长线点。到入口附近时
            # before_nm - lead_nm 会是负数，正好落进跑道里：继续沿中线飞向
            # 入口内的接地点，而不是在入口外就收油门压下去。
            aim = ctmod.on_centerline(g, before_nm - lead_nm)
            want = ap.bearing_deg(st["lat"], st["lon"], aim[0], aim[1])
            st["heading"] = ctmod.turn_step(st["heading"], want, 3.0 * dt)
            spd = 160.0 if before_nm > 2.0 else 145.0
            st["speed_kt"] = spd
            nlat, nlon, _dn = ctmod.advance(st["lat"], st["lon"], st["heading"], spd, dt)
            st["lat"], st["lon"] = nlat, nlon
            along_nm = ctmod.along_runway_nm(g, st["lat"], st["lon"])
            before_nm = -along_nm
            st["dist_nm"] = max(0.0, before_nm)
            # 贴着 3° 剖面飞，但**不是直接赋值**：进场高度通常比剖面高一大截
            # （例如入口处 6800 ft vs 剖面 4170 ft），直接赋值会让飞机"往下一瞬移"，
            # 画面上就是一次很明显的掉高。这里按下降率追上去，几秒钟内收敛。
            #
            # 只降不升（max_up_ft=0）：以前允许按 400 ft/min 往回爬，而目标高度是按
            # "当前位置到跑道头的距离"算的——飞机一边修正航向，这个距离就会来回抖，
            # 目标跟着抖，飞机就一会儿爬一会儿降，看上去就是"高度上下不断跳"。
            # 比剖面低的时候保持平飞，等剖面自己降下来，绝不往回爬。
            #
            # 3° 线以入口内 TOUCHDOWN_NM 处的接地点为基准：入口上空还有约 38 ft，
            # 飞到接地点正好落到场高，既不会提前触地，也不会在接地那一帧往下跳。
            self._sink_alt(st, ctmod.approach_alt_ft(g["field_ft"], before_nm),
                           DESCENT_FPM_CR / 60.0 * dt,
                           max_up_ft=0.0)
            # 只有沿跑道方向真正飞到入口内 TOUCHDOWN_NM 处才接地。
            # on_centerline 的负值才是"已过入口、在跑道上"。
            if along_nm >= ctmod.TOUCHDOWN_NM:
                st["lat"], st["lon"] = ctmod.on_centerline(g, -ctmod.TOUCHDOWN_NM)
                st["mode"] = "rollout"
                st["on_ground"] = True
                # 接地点的高度就是道面标高：剖面在入口内接地点正好是场高，
                # 这里把越过接地点那一帧的零头钉到道面上，避免再"收"一次。
                st["alt_ft"] = float(g["field_ft"])
                st["speed_kt"] = 138.0
                # dist 记沿跑道、从入口起算的距离（入口内为正）：接地点在入口内
                # 约 222 m，这样后面算"还剩多少跑道"、日志里报脱离位置都是同一口径。
                st["dist"] = ctmod.TOUCHDOWN_NM * ctmod.NM_TO_M
                self.log("[CYCLE] %s 在跑道 %s 接地（航向 %03.0f），开始减速滑跑"
                         % (cs, g["name"], st["heading"]))
            return st["lat"], st["lon"]

        # ---- 接地滑跑：沿跑道中线减速，前方第一个"够得着的口"就拐出去（尽量早脱离）
        #      以前是"一路减到 28 kt 再找最近的出口"：138→28 要滑将近 2 km，
        #      等于每架都滑到跑道中后段才脱离，跑道白占一分多钟。
        if st["mode"] == "rollout":
            st["heading"] = g["hdg"]
            spd = float(st.get("speed_kt") or 138.0)
            dist_m = float(st.get("dist") or 0.0)
            left_to_exit = None
            if st.get("exit_at_m") is not None:
                left_to_exit = float(st["exit_at_m"]) - dist_m
            # 只在"还没有口"或"原来盯着的口按最大刹车也拐不进来了"时重挑一次。
            # 每帧都重挑的话，飞机可能在前方几个口之间来回改主意（真机也不会这么干）。
            reshuffle = left_to_exit is None
            if not reshuffle and left_to_exit > 1.0:
                want = ctmod.brake_rate_for(spd, ctmod.EXIT_KT, left_to_exit)
                reshuffle = want > ctmod.EXIT_BRAKE_KT_S * 1.05
            if reshuffle:
                idx, anchor_idx, turn_m, lateral_m, corner_kt = ctmod.pick_exit(
                    self.taxiways, st.get("icao"), st["lat"], st["lon"], g["hdg"], spd)
                if idx is not None:
                    st["exit_node"] = idx
                    st["exit_anchor"] = anchor_idx
                    st["exit_kt"] = float(corner_kt)
                    st["exit_at_m"] = dist_m + turn_m
                    left_to_exit = turn_m
                    self.log("[CYCLE] %s 挑脱离口：距跑道头 %.0f m 有出口标线"
                             "（中线锚点在前方 %.0f m、外端横偏 %.0f m、标线 %.0f kt），"
                             "%.1f kt/s 减速正好到标线起点"
                             % (cs, dist_m + turn_m, turn_m, lateral_m, corner_kt,
                                ctmod.brake_rate_for(spd, corner_kt, turn_m)))
            # 刹车：按"到标线起点正好减到标线上那个速度"反算减速率；口越近刹得越狠
            # （上限 ≈2.16 m/s²，自动刹车 MED 的量级），口远就轻刹、匀速溜到标线上
            exit_kt = float(st.get("exit_kt") or ctmod.EXIT_KT)
            if left_to_exit is None:
                decel = ctmod.ROLLOUT_DECEL_KT_S
            else:
                decel = min(ctmod.EXIT_BRAKE_KT_S,
                            max(ctmod.EXIT_COAST_KT_S,
                                ctmod.brake_rate_for(spd, exit_kt, max(0.0, left_to_exit))))
            floor_kt = exit_kt if st.get("exit_at_m") is not None else ctmod.ROLLOUT_END_KT
            spd = max(floor_kt, spd - decel * dt)
            st["speed_kt"] = spd
            nlat, nlon, dn = ctmod.advance(st["lat"], st["lon"], g["hdg"], spd, dt)
            st["lat"], st["lon"] = nlat, nlon
            st["dist"] = dist_m + dn * ctmod.NM_TO_M
            # 接地后的"拉平"：从剖面上那几十英尺平滑落到场高，不再一步钉下去
            self._sink_alt(st, g["field_ft"], FLARE_FPM / 60.0 * dt, max_up_ft=0.0)
            left_m = g["len_m"] - float(st["dist"]) - 60.0
            if st.get("exit_at_m") is not None and float(st["dist"]) >= float(st["exit_at_m"]) - 1.0:
                # 走到标线起点了：转脱离（速度这时正好在 EXIT_KT 上下）
                st["node"] = int(st["exit_node"])
                st["exit_anchor"] = st.get("exit_anchor")
                st["exit_at_m"] = None
                st["exit_node"] = None
                st["mode"] = "vacate"
                self.log("[CYCLE] %s 在 %.0f kt 沿出口标线脱离跑道（距跑道头 %.0f m），"
                         "身后还剩 %.0f m 跑道"
                         % (cs, spd, float(st["dist"]), max(0.0, left_m)))
            elif spd <= ctmod.ROLLOUT_END_KT + 1e-6 or left_m <= 0.0:
                # 兜底：一直没挑到"够得着的早口"（没有滑行道数据、或口都在刹车距离内），
                # 那就按老办法找前方最近的口，绝不停在跑道上
                idx2, node_m2 = ctmod.vacate_node(self.taxiways, st.get("icao"),
                                                  st["lat"], st["lon"], g["hdg"], max_m=900.0)
                if idx2 is not None:
                    st["node"] = idx2
                    st["exit_anchor"] = None      # 兜底口不知道标线起点，直接朝外端走
                    st["exit_at_m"] = None
                    st["exit_node"] = None
                    st["mode"] = "vacate"
                    self.log("[CYCLE] %s 减速到 %.0f kt，从前方 %.0f m 的滑行道口脱离（兜底）"
                             % (cs, spd, node_m2))
                else:
                    # 没有可用脱离口：直接走"直线进机位"的兜底路径，绝不停在跑道上
                    st["mode"] = "connect"
                    st["dist"] = 0.0
                    st["exit_at_m"] = None
                    st["exit_node"] = None
                    self.log("[CYCLE] %s 跑道附近没有滑行道节点，直接滑向机位（兜底）" % cs)
            return st["lat"], st["lon"]

        # ---- 脱离：**沿跑道上的出口标线**拐出去（中线锚点 → 出口外端）
        if st["mode"] == "vacate":
            try:
                npos = self.taxiways.node_pos(st.get("icao"), st.get("node"))
            except Exception:
                npos = None
            if not npos:
                st["mode"] = "connect"
                return st["lat"], st["lon"]
            apos = None
            if st.get("exit_anchor") is not None:
                try:
                    apos = self.taxiways.node_pos(st.get("icao"), st.get("exit_anchor"))
                except Exception:
                    apos = None
            if apos is None:
                apos = (st["lat"], st["lon"])     # 兜底口没有锚点：直接朝外端走
                st["vacate_leg"] = 1
            # 标线拐多少度、转弯半径多大：用"到拐点还差多少米"来提前起弯，
            # 这样弧线正好切进标线，出来以后是贴着标线走的，不会甩到标线外面
            if st.get("vacate_lead") is None:
                mark_deg = abs(ctmod.angle_diff(
                    ap.bearing_deg(apos[0], apos[1], npos[0], npos[1]), g["hdg"]))
                radius = max(8.0, (float(st.get("speed_kt") or ctmod.EXIT_KT) * 0.5144)
                             / math.radians(ctmod.VACATE_TURN_DPS))
                st["vacate_lead"] = min(60.0, max(5.0, radius * math.tan(math.radians(mark_deg) / 2.0)))
            d_m = ap.haversine_nm(st["lat"], st["lon"], npos[0], npos[1]) * ctmod.NM_TO_M
            st.setdefault("vacate_d0", d_m)
            # 最近距离：转弯半径十几米，很难正好压在节点上，一旦开始变远就说明
            # 已经过了最近点，就地交给滑行（否则会绕着节点转圈）
            d_prev = st.get("vacate_prev_d")
            st["vacate_prev_d"] = d_m
            nearest = d_prev is not None and d_m > float(d_prev) + 1.0
            # 第一段：沿跑道走到标线起点；第二段：顺着标线朝外端走
            if not st.get("vacate_leg"):
                a_d = ap.haversine_nm(st["lat"], st["lon"], apos[0], apos[1]) * ctmod.NM_TO_M
                if a_d <= float(st.get("vacate_lead") or 20.0):
                    st["vacate_leg"] = 1
                else:
                    want = ap.bearing_deg(st["lat"], st["lon"], apos[0], apos[1])
                    st["heading"] = ctmod.turn_step(st["heading"], want, ctmod.VACATE_TURN_DPS * dt)
            if st.get("vacate_leg"):
                # 第二段：顺着标线走。目标是"标线上的前方一点"（而不是外端节点）：
                # 直接对着节点飞是"追踪目标"，横向偏差只会很慢地收敛，出标线时
                # 还剩十几米；对着线上的前视点走，两三秒就压到标线上。
                mb = ap.bearing_deg(apos[0], apos[1], npos[0], npos[1])
                d_a = ap.haversine_nm(apos[0], apos[1], st["lat"], st["lon"]) * ctmod.NM_TO_M
                b_a = ap.bearing_deg(apos[0], apos[1], st["lat"], st["lon"])
                s_along = d_a * math.cos(math.radians(ctmod.angle_diff(b_a, mb)))
                d_end = ap.haversine_nm(st["lat"], st["lon"], npos[0], npos[1]) * ctmod.NM_TO_M
                look = max(8.0, min(30.0, float(st.get("speed_kt") or 15.0) * 0.5144 * 1.5))
                tgt = ap.offset_position(apos[0], apos[1], mb,
                                         max(0.0, min(d_a + d_end, s_along + look)) / ctmod.NM_TO_M)
                want = ap.bearing_deg(st["lat"], st["lon"], tgt[0], tgt[1])
                st["heading"] = ctmod.turn_step(st["heading"], want, ctmod.VACATE_TURN_DPS * dt)
            # 标线上的速度（急弯的出口标线进来时就慢，见 ctmod.mark_corner_kt），
            # 一路减到滑行速度：6 kt/s 收得快，转弯半径十几米，顺着标线拐过去
            v_kt = max(12.0, float(st.get("speed_kt") or ctmod.EXIT_KT)
                       - ctmod.VACATE_DECEL_KT_S * dt)
            if d_m <= 6.0 or (nearest and d_m <= 40.0):
                # 直接把当前点（不是节点）当路线起点：只差几米，不做位置吸附，
                # 否则切阶段那一帧会跳一下
                st["speed_kt"] = min(v_kt, ctmod.EXIT_KT)
                self._start_arrival_taxi(st, (st["lat"], st["lon"]))
            elif float(st.get("vacate_m") or 0.0) > 2.0 * float(st["vacate_d0"]) + 80.0:
                # 兜底：本来一条直线几十米就能到的口，却走了两倍多的路，
                # 说明一直没对上（直角脱离时最容易这样）。宁可就地交给滑行，
                # 也绝不能在跑道上兜圈——那会把跑道锁死。
                self.log("[CYCLE] %s 脱离没对上口（走了 %.0f m，本应 %.0f m），就地接滑行"
                         % (cs, float(st.get("vacate_m") or 0.0), float(st["vacate_d0"])))
                st["speed_kt"] = min(v_kt, ctmod.EXIT_KT)
                self._start_arrival_taxi(st, (st["lat"], st["lon"]))
            else:
                step_m = min(d_m, v_kt * 0.5144 * dt)
                step_nm = step_m / ctmod.NM_TO_M
                st["speed_kt"] = v_kt
                st["vacate_m"] = float(st.get("vacate_m") or 0.0) + step_m
                st["lat"], st["lon"] = ap.offset_position(st["lat"], st["lon"],
                                                          st["heading"], step_nm)
                # 一离开跑道道面就把跑道锁放开，不等它滑到平行滑行道那个节点：
                # 出口节点常常在两三百米外的平行滑行道上，等它走到那儿，
                # 跑道要多锁半分钟（真机是"机尾过了跑道边线就交给下一架"）。
                try:
                    off_m = abs(ctmod.lateral_nm(g, st["lat"], st["lon"])) * ctmod.NM_TO_M
                except Exception:
                    off_m = 0.0
                if off_m >= 45.0:
                    self._release_runway_lock(cs)
            return st["lat"], st["lon"]

        # ---- 等待线：滑到跑道口但跑道正被占用，就地等着，空了再进
        if st["mode"] == "hold_short":
            self._try_lineup(st)
            return st["lat"], st["lon"]

        # ---- 对正：贴着跑道口把机头掰到跑道方位，然后原地起步
        if st["mode"] == "lineup":
            d_m = ap.haversine_nm(st["lat"], st["lon"], g["thr"][0], g["thr"][1]) * ctmod.NM_TO_M
            if d_m <= LINEUP_ENTRY_M:
                # 已经走到联络道接上跑道的位置：原地把机头转到跑道方位就从当前
                # 跑道位置起飞，绝不再朝身后的入口点倒滑（那就是"进跑道掉头"）。
                st["heading"] = ctmod.turn_step(st["heading"], g["hdg"], 20.0 * dt)
                st["speed_kt"] = 0.0
                if ctmod.lineup_ok(g, st["heading"]):
                    brg = ap.bearing_deg(g["thr"][0], g["thr"][1], st["lat"], st["lon"])
                    along_m = d_m * math.cos(math.radians(ctmod.angle_diff(g["hdg"], brg)))
                    along_m = max(0.0, along_m)
                    st["lat"], st["lon"] = ctmod.on_centerline(
                        g, -along_m / ctmod.NM_TO_M)
                    st["heading"] = g["hdg"]
                    st["mode"] = "takeoff"
                    st["speed_kt"] = 0.0
                    st["dist"] = 0.0
                    st["alt_ft"] = g["field_ft"]
                    st["on_ground"] = True
                    self.log("[CYCLE] %s 在跑道 %s 入口对正，开始起飞滑跑" % (cs, g["name"]))
                return st["lat"], st["lon"]
            want = ap.bearing_deg(st["lat"], st["lon"], g["thr"][0], g["thr"][1])
            st["heading"] = ctmod.turn_step(st["heading"], want, 20.0 * dt)
            if abs(ctmod.angle_diff(st["heading"], want)) < 70.0:
                # 真机滑到跑道口是 10~15 kt，按 4.5 m/s 蹭过去等于 15 分钟才到，
                # 这里按距离给速：几百米外 12 m/s，临近跑道口降到 6 m/s 免得冲过头
                v = 12.0 if d_m > 250.0 else 6.0
                step_nm = min(d_m, v * dt) / ctmod.NM_TO_M
                st["lat"], st["lon"] = ap.offset_position(st["lat"], st["lon"],
                                                          st["heading"], step_nm)
            return st["lat"], st["lon"]

        # ---- 起飞滑跑：跑道中线加速，到 145 kt 且跑够 700 m 就抬轮
        if st["mode"] == "takeoff":
            st["heading"] = g["hdg"]
            spd = min(ctmod.ROTATE_KT, float(st.get("speed_kt") or 0.0) + 4.5 * dt)
            st["speed_kt"] = spd
            nlat, nlon, dn = ctmod.advance(st["lat"], st["lon"], g["hdg"], spd, dt)
            st["lat"], st["lon"] = nlat, nlon
            st["dist"] = float(st.get("dist") or 0.0) + dn * ctmod.NM_TO_M
            st["alt_ft"] = g["field_ft"]
            if spd >= ctmod.ROTATE_KT - 1e-6 and float(st["dist"]) >= ctmod.TAKEOFF_RUN_M:
                st["mode"] = "climb"
                st["on_ground"] = False
                st["alt_ft"] = g["field_ft"] + 50.0
                st["dist_nm"] = 0.0
                self.log("[CYCLE] %s 抬轮离地：%.0f kt，离机场 %.1f nm 后销毁"
                         % (cs, spd, edge_nm))
            return st["lat"], st["lon"]

        # ---- 爬升：沿跑道方位爬出去，出 6 nm 慢慢右转，到边界就销毁
        if st["mode"] == "climb":
            spd = min(250.0, float(st.get("speed_kt") or ctmod.ROTATE_KT) + 1.8 * dt)
            st["speed_kt"] = spd
            st["dist_nm"] = float(st.get("dist_nm") or 0.0) + spd * dt / 3600.0
            if st["dist_nm"] > 6.0:
                out_hdg = (g["hdg"] + 25.0) % 360.0
                st["heading"] = ctmod.turn_step(st["heading"], out_hdg, 3.0 * dt)
            nlat, nlon, _dn = ctmod.advance(st["lat"], st["lon"], st["heading"], spd, dt)
            st["lat"], st["lon"] = nlat, nlon
            st["alt_ft"] = float(st.get("alt_ft") or g["field_ft"]) + 2400.0 / 60.0 * dt
            if ctmod.beyond_edge(st["lat"], st["lon"], g["thr"][0], g["thr"][1], edge_nm):
                self._finish_cycle(st, "%s 爬升离场到 %.1f nm / %.0f ft，按设定移出画面"
                                   % (cs, ctmod.dist_to_thr(g, st["lat"], st["lon"]),
                                      st["alt_ft"]))
            return st["lat"], st["lon"]

        # ---- 进机位：路线尽头到机位之间的最后一段直线
        if st["mode"] == "connect":
            gate = (st.get("gate_lat"), st.get("gate_lon"))
            if gate[0] is None or gate[1] is None:
                st["mode"] = "park"
                return st["lat"], st["lon"]
            d_m = ap.haversine_nm(st["lat"], st["lon"], gate[0], gate[1]) * ctmod.NM_TO_M
            if d_m <= 3.0:
                st["lat"], st["lon"] = gate[0], gate[1]
                st["heading"] = float(st.get("gate_hdg") or st["heading"])
                st["mode"] = "park"
                st["speed_kt"] = 0.0
                st["alt_ft"] = g["field_ft"]
                st["on_ground"] = True
                self._parked_cs.add(cs)
                st["parked_at"] = time.time()
                self._trim_parked()
                self._finish_cycle(st, "%s 落地后滑入机位 %s 停稳"
                                   % (cs, st.get("gate_name") or "?"))
                return st["lat"], st["lon"]
            want = ap.bearing_deg(st["lat"], st["lon"], gate[0], gate[1])
            st["heading"] = ctmod.turn_step(st["heading"], want, 15.0 * dt)
            step_nm = min(d_m, 6.0 * dt) / ctmod.NM_TO_M
            st["lat"], st["lon"] = ap.offset_position(st["lat"], st["lon"],
                                                      st["heading"], step_nm)
            return st["lat"], st["lon"]

        # park / hold：位置不动，等下一次刷新
        return st["lat"], st["lon"]

    def _note_alt(self, callsign, alt_ft, writer):
        """观感守卫：写入的高度一有"跳"或"来回"就记一行 [BOB]。

        判据两条，都只在异常时触发：
        1. 单步上跳 > 20 ft 或下跳 > 100 ft（正常进近一步最多 4.3 ft，1.5 秒帧空档
           也才 65 ft；上跳几乎不可能）；
        2. 最近 8 次写入里方向来回变 ≥ 2 次、幅度 ≥ 15 ft（这就是"上下不断跳动"）。
        记下来龙去脉但不改任何位置——正常运行时一行都不会出现。
        """
        try:
            alt = float(alt_ft)
        except (TypeError, ValueError):
            return
        now = time.time()
        prev = self._alt_seen.get(callsign)
        self._alt_seen[callsign] = alt
        hist = self._alt_hist.setdefault(callsign, [])
        hist.append((now, alt, writer))
        del hist[:-8]

        # 两个写者来回抢：这一帧 A 把它摆到高处、下一帧 B 把它摆到低处，
        # 画面上就是"在两个高度之间频闪式跳动"。只在**写者换了**、而且
        # 方向真的来回时才报，正常下降/平飞一行都不会出现。
        #
        # 另外补一条**纯归属**判定：同一架在 0.7 秒内被另一个写者再写一次，
        # 不管幅度大小都算违规——0.5 秒刷新和每帧循环抢同一架时，幅度可能
        # 只差几十英尺（低于原来的 120 ft 门槛），但标签/灯光/起落架已经
        # 开始一帧一个样了。真机日志里"频闪"就是从这个缝里漏过去的。
        if hist:
            t_last, v_last, w_last = hist[-1]
            if w_last != writer and (now - t_last) < 0.7:
                last = self._flk_log.get(callsign, -1.0e9)
                if now - last >= 10.0:
                    self._flk_log[callsign] = now
                    self.log("[FLK] %s 0.7 秒内换了写者：%s %.0f ft → %s %.0f ft"
                             "（间隔 %.2fs，这是两个写者抢同一架）"
                             % (callsign, w_last, v_last, writer, alt,
                                max(0.0, now - t_last)))
        if len(hist) >= 3:
            (t1, v1, w1), (t2, v2, w2), (t3, v3, w3) = hist[-3:]
            d1, d2 = v2 - v1, v3 - v2
            if (d1 * d2 < 0.0 and min(abs(d1), abs(d2)) > 120.0
                    and (w1 != w2 or w2 != w3)):
                last = self._flk_log.get(callsign, -1.0e9)
                if now - last >= 20.0:
                    self._flk_log[callsign] = now
                    self.log("[FLK] %s 两个写者来回抢：%s %.0f ft → %s %.0f ft → "
                             "%s %.0f ft（间隔 %.2fs/%.2fs）"
                             % (callsign, w1, v1, w2, v2, w3, v3,
                                max(0.0, t2 - t1), max(0.0, t3 - t2)))

        if prev is not None:
            d = alt - prev
            if d > 20.0 or d < -100.0:
                self._bob(callsign, writer, "单步 Δ%+.0f ft（%.0f → %.0f）" % (d, prev, alt))
                return

        if len(hist) < 6:
            return
        vals = [v for _t, v, _w in hist]
        amp = max(vals) - min(vals)
        turns, last = 0, 0
        for a, b in zip(vals, vals[1:]):
            dd = b - a
            if abs(dd) < 2.0:
                continue
            s = 1 if dd > 0 else -1
            if last and s != last:
                turns += 1
            last = s
        if turns >= 2 and amp >= 15.0:
            self._bob(callsign, writer, "来回 %d 次、幅度 %.0f ft（%.0f~%.0f）"
                      % (turns, amp, min(vals), max(vals)))

    def _bob(self, callsign, writer, what):
        now = time.time()
        if now - self._bob_log.get(callsign, -1.0e9) < 10.0:
            return
        self._bob_log[callsign] = now
        ph = ""
        st = self._taxi.get(callsign)
        if st:
            ph = " 阶段=%s" % (st.get("mode") or "?")
        elif self._flights.get(callsign):
            ph = " 阶段=%s" % ((self._flights[callsign].get("flight") or {}).get("state") or "?")
        self.log("[BOB] %s 写者=%s%s %s" % (callsign, writer, ph, what))

    @staticmethod
    def _sink_alt(st, tgt_ft, max_step_ft, max_up_ft=None):
        """高度朝目标值走，但每帧最多变 max_step_ft：下降率有上限，不会"掉下去"。

        ``max_up_ft`` 给了就单独限制"往上走"的量（默认 None = 不限）。
        进近段传 0，表示只降不升：目标高度一时偏高时飞机平飞等剖面，
        而不是先爬上去再下来——"高度上下跳"就是这么来的。
        """
        cur = float(st.get("alt_ft") or 0.0)
        tgt = float(tgt_ft or 0.0)
        if tgt > cur:
            step = max_step_ft if max_up_ft is None else min(max_step_ft, max_up_ft)
            st["alt_ft"] = min(tgt, cur + step)
        elif tgt < cur:
            st["alt_ft"] = max(tgt, cur - max_step_ft)

    def _trk(self, callsign, st, written, on_ground):
        """起降循环那架每 2 秒摊一行真相：阶段 / 状态机高度 / 真正写下去的高度 /
        距跑道头 / 距五边入口 / 航向 / 本场标高。只在排查时看，正常运行一天也就几百行。"""
        now = time.time()
        if now - self._trk_at.get(callsign, -1.0e9) < 2.0:
            return
        self._trk_at[callsign] = now
        g = st.get("rwy") or {}
        try:
            d_thr = ctmod.dist_to_thr(g, st["lat"], st["lon"]) if g else 0.0
        except Exception:
            d_thr = 0.0
        faf = st.get("faf") or (st["lat"], st["lon"])
        self.log("[TRK] %s 阶段=%s alt=%.0f 写入=%.0f 距跑道头=%.2f 距FAF=%.2f "
                 "航向=%.1f 地面=%s cap=%.0f 场高=%.0f"
                 % (callsign, st.get("mode"), float(st.get("alt_ft") or 0), float(written),
                    d_thr, ap.haversine_nm(st["lat"], st["lon"], faf[0], faf[1]),
                    float(st.get("heading") or 0), "是" if on_ground else "否",
                    float(st.get("cap_alt") or 0), float(g.get("field_ft") or 0)))

    @property
    def _cycle_cs(self):
        """只读视图：任意一条跑道占着就返回一个占用呼号，空场返回 None。

        为什么保留成只读：旧日志和诊断只是问"现在有没有起降循环"，可以看任意一架；
        真正决定某一架能不能上跑道必须查 ``_rwy_lock[跑道端名]``，不能拿这个视图
        当全局锁用，否则两条平行跑道又会互相等待。
        """
        for owner, _kind in self._rwy_lock.values():
            if owner:
                return owner
        return None

    def _holds_runway(self, cs):
        """这架现在是否占着任意一条跑道（只读视图漏掉第二条锁时靠它认全）。"""
        return any(owner == cs for owner, _kind in self._rwy_lock.values())

    def _cycle_owners(self):
        """当前所有占着跑道的呼号：每帧推进要把两条跑道上的飞机都带上。"""
        return {owner for owner, _kind in self._rwy_lock.values() if owner}

    def _lock_runway(self, name, cs, kind):
        """把某条跑道的锁记在这架身上；锁按跑道端名分，落地和起飞各占各的。"""
        if not name:
            return
        self._rwy_lock[name] = (cs, kind)
        # 拿到锁说明这道冷却已经等完了，清掉旧时间，避免后面误判还在冷却
        self._rwy_free_at.pop(name, None)

    def _reset_runway_locks(self):
        """整场清空（换机场/关滑行）：两条跑道的锁和冷却一起清，免得留下幽灵占用。"""
        self._rwy_lock.clear()
        self._rwy_free_at.clear()

    def _release_runway_lock(self, cs, why="已脱离跑道", gap=None, note=True):
        """只放开这架自己占的那条跑道，并按该跑道留出 gap_s 秒的尾流间隙。"""
        held = [name for name, (owner, _kind) in list(self._rwy_lock.items())
                if owner == cs]
        if not held:
            return False
        if gap is None:
            gap = max(0.0, float((self.cfg.get("circuit") or {}).get("gap_s", 12.0)))
        free_at = time.time() + max(0.0, float(gap))
        for name in held:
            self._rwy_lock.pop(name, None)
            self._rwy_free_at[name] = free_at
        if note:
            self.log("[CYCLE] %s %s，跑道 %s 放开，可交给下一架使用"
                     % (cs, why, "、".join(held)))
        return True

    def _start_arrival_taxi(self, st, here):
        """脱离跑道后从那个节点接上滑行道，朝机位方向走一段。"""
        cs = st.get("cs")
        # 一脱离跑道，跑道就空了：立刻放锁，让在等待线上等的那架可以进跑道，
        # 这一架自己慢慢滑进机位（真机也是脱离跑道后跑道马上交给下一位）。
        # 之前是等它"停稳"才放锁，结果一架落地把跑道占了十几分钟。
        self._release_runway_lock(cs)
        icao = st.get("icao")
        gate = (st.get("gate_lat"), st.get("gate_lon"))
        if not icao or gate[0] is None:
            st["mode"] = "connect"
            return
        d_m = ap.haversine_nm(here[0], here[1], gate[0], gate[1]) * ctmod.NM_TO_M
        need = min(4000.0, max(250.0, d_m * 1.3 + 100.0))
        # 走真路线：一路最短路到"离机位最近的那个滑行节点"，最后只剩十几米直线。
        # 以前是 `path()` 走 max_m 米的预算，走完剩下的全交给 connect 直线——
        # 双流实测那条直线有 3.3 km，直接斜穿机坪（离滑行道最远 85 m）。
        pts = []
        try:
            tgt = self.taxiways.nearest_node(icao, gate[0], gate[1])
            if tgt:
                pts = self.taxiways.route(icao, st.get("node"), int(tgt[1]))
        except Exception:
            pts = []
        if len(pts) < 2:
            # 路不通（滑行道数据断开/起点不在图里）：退回老办法，往前走一段再直线进机位
            try:
                pts = self.taxiways.path(icao, st.get("node"), need,
                                         first_dir=twmod.bearing_deg(here, gate))
            except Exception:
                pts = []
        path = [here]
        for p in pts:
            if ap.haversine_nm(path[-1][0], path[-1][1], p[0], p[1]) * ctmod.NM_TO_M < 3.0:
                continue
            path.append(p)
        total = 0.0
        for i in range(1, len(path)):
            total += ap.haversine_nm(path[i - 1][0], path[i - 1][1],
                                     path[i][0], path[i][1]) * ctmod.NM_TO_M
        st["path"] = path
        st["total"] = total
        st["travelled"] = 0.0
        if len(path) < 2 or total < 30.0:
            st["mode"] = "connect"
            return
        st["mode"] = "taxi_in"
        self.log("[CYCLE] %s 接上滑行道进机位：%d 个节点，共 %.0f m"
                 % (st.get("cs") or "?", len(path), total))

    def _try_lineup(self, st):
        """申请跑道上跑道：拿到锁就滑进去对正，拿不到就在等待线上等。

        锁按跑道端名分：起飞只申请自己那条离场跑道（02L）的锁，落地占着主跑道
        （02R）时互不阻塞；单跑道机场两条名字相同，仍然自然互斥。地面滑行不占锁，
        这样一架从廊桥滑出来的飞机可以慢慢滑 10 分钟，同时另一架正常落地。
        """
        cs = st.get("cs")
        rwy_name = (st.get("rwy") or {}).get("name") or "?"
        now = time.time()
        held = self._rwy_lock.get(rwy_name)
        if held and held[0] != cs:
            if st.get("mode") != "hold_short":
                st["mode"] = "hold_short"
                self.log("[CYCLE] %s 到跑道 %s 等待线，跑道正被 %s 占用，先等着"
                         % (cs, rwy_name, held[0]))
            return False
        if now < float(self._rwy_free_at.get(rwy_name, 0.0)):
            if st.get("mode") != "hold_short":
                st["mode"] = "hold_short"
                self.log("[CYCLE] %s 到跑道 %s 等待线，等前面的起降收尾"
                         % (cs, rwy_name))
            return False
        self._lock_runway(rwy_name, cs, "dep")
        st["mode"] = "lineup"
        self.log("[CYCLE] %s 跑道空闲，滑入 %s 对正" % (cs, rwy_name))
        return True

    def _trim_parked(self, keep=4):
        """机坪上"落地后停住"的飞机最多留 keep 架，多了按停稳时间先后移走。

        不设上限的话，跑一晚插件，机位上会堆一排"落下来就不动了"的飞机，
        而且每一架都占着每帧循环。移走的同时拉黑一会儿，免得下一轮刷新
        立刻又把它按池里的空中坐标造出来（看起来像凭空冒出来）。
        """
        if len(self._parked_cs) <= keep:
            return
        order = sorted(self._parked_cs,
                       key=lambda c: float((self._taxi.get(c) or {}).get("parked_at") or 0.0))
        for cs in order[:len(self._parked_cs) - keep]:
            self._parked_cs.discard(cs)
            self._taxi_cs.discard(cs)
            self._taxi.pop(cs, None)
            self._blocked[cs] = time.time() + 120.0
            self._destroy(cs)
            self.log("[CYCLE] %s 在机位停够一段时间，移出画面（机坪最多留 %d 架落地机）"
                     % (cs, keep))

    def _finish_cycle(self, st, msg):
        """一次起降结束：放掉跑道锁，隔几秒允许下一架；离场那架同时移出画面。"""
        cfg_c = self.cfg.get("circuit") or {}
        gap = max(0.0, float(cfg_c.get("gap_s", 12.0)))
        cs = st.get("cs")
        # 只有"当前确实占着跑道"的这架才需要放锁；落地后早就脱离跑道、
        # 锁已经先放掉的那一架，最后停稳时不该再插一段冷却（会挡住别人）。
        # 按它自己占的那条跑道放，不能把另一条平行跑道上的占用一起清掉。
        self._release_runway_lock(cs, "已完成本次起降", gap=gap, note=False)
        self.log("[CYCLE] " + msg)
        if st.get("mode") == "climb" or st.get("gone"):
            # 离场到边界：直接销毁，并把这架拉黑一段时间，
            # 否则下一次 0.5 秒刷新又会把它按池里的原始位置重新造出来（空中凭空冒出来）
            self._taxi_cs.discard(cs)
            self._taxi.pop(cs, None)
            self._parked_cs.discard(cs)
            self._blocked[cs] = time.time() + 900.0
            self._destroy(cs)

    def _ground_local(self, callsign, lat, lon):
        """地面飞机摆放用的局部坐标 (x, y, z)，带地形高度缓存。

        探针 `probe_ground_local` 每次都要从 4000 m 高往下打一次射线。每帧给每架打一次
        既没必要（机坪是平的，几米内地面只差几厘米），也可能让帧时间出现尖峰——那本身
        就是"卡一下"。所以：高度 y 缓存，只有挪动 ≥ 3 m 或超过 3 秒才重探；
        水平 x / z 每帧现算（一次世界→局部换算，很便宜），位置照样是连续的。
        """
        if getattr(self.xp, "simulate", False):
            return None
        cache = self._gnd_probe.get(callsign)
        now = time.time()
        if cache is not None:
            moved = ap.haversine_nm(cache[0], cache[1], lat, lon) * 1852.0
            if moved < 3.0 and (now - cache[3]) < 3.0:
                base = self.xp.world_to_local(lat, lon, 0.0)
                if base is None:
                    return None
                return float(base[0]), float(cache[2]), float(base[2])
        local = self.xp.probe_ground_local(lat, lon)
        if local is None:
            # 探针偶发打空（日志里出现过"地形探测未命中"）。以前这里直接返回 None，
            # 上层就退回"经纬度 + 池里的海拔"，和探针给的局部 y 差着几十英尺——
            # 探针一好一坏，停着的飞机就跟着一上一下。现在：挪动不大就继续用上一次
            # 探到的 y（机坪是平的），完全没探过就用整场的参考 y。
            if cache is not None:
                base = self.xp.world_to_local(lat, lon, 0.0)
                if base is None:
                    return None
                self._gnd_probe[callsign] = (lat, lon, float(cache[2]), now)
                return float(base[0]), float(cache[2]), float(base[2])
            ref_y = self._ground_ref_y()
            if ref_y is None:
                return None
            base = self.xp.world_to_local(lat, lon, 0.0)
            if base is None:
                return None
            self._gnd_probe[callsign] = (lat, lon, ref_y, now)
            return float(base[0]), ref_y, float(base[2])
        y = float(local[1])
        if cache is not None:
            # 探针本身带噪音：同一块机坪重探一次，y 能差几十厘米到一两米。
            # 直接换上新的 y，视觉上就是"停着/滑着的飞机隔几秒轻轻抖一下"。
            # 旧值还在就限速靠拢，一次最多 0.25 m（相当于 0.08 m/s，肉眼看不出）。
            y = float(cache[2]) + max(-0.25, min(0.25, y - float(cache[2])))
        self._gnd_probe[callsign] = (lat, lon, y, now)
        return float(local[0]), y, float(local[2])

    def _trail_snapshot(self, geom):
        """拍一张"此刻谁在五边上、离接地点还有多远"的快照：[(dist_nm, 呼号, 速度)]，按距离升序。

        只收正在进近的（背景进近机 + 起降循环里还在五边/跑道上的进场机），复飞中的不算——
        它们已经在往上拉、要飞走了。这是"后机不许追上前机"的判据来源。

        距离用 ``remaining_to_touchdown_nm``（带方向、一直朝接地点递减）：空中为正、
        接地为 0、滑跑为负。不能用 ``dist_to_thr``——它过了入口会由小变大，飞机在
        入口内飞向接地点那段会被误当成"越飞越远"，后机间隔少算约 0.24 NM。

        **落地后滑进机位的、停在机位上的不算**：它们的"距跑道头"是航站楼到跑道头的
        1~2 NM，混进这张表以后，五边上任何一架都会被判成"跟前机只剩 1~2 NM"，
        于是整条五边被压到 120 kt 慢慢爬（间隔从 3 NM 改成 5 NM 之后这段距离更长，
        症状更明显）。真正该当"前机"的只有还没离开跑道的那几个阶段。
        """
        if not geom:
            return []
        rows = []
        on_runway = ("final_in", "final_cr", "rollout", "vacate")
        for cs, rec in list(self._flights.items()):
            f2 = rec.get("flight") or {}
            if (f2.get("state") or "").lower() != "approach" or rec.get("going_around"):
                continue
            if cs in self._taxi or cs in self._parked_cs:
                continue          # 起降状态机管着的、已经停稳的：由下面那段按阶段判
            p2 = rec.get("pos") or (f2.get("lat"), f2.get("lon"))
            if not p2 or p2[0] is None or p2[1] is None:
                continue
            try:
                rows.append((ctmod.remaining_to_touchdown_nm(geom, float(p2[0]), float(p2[1])),
                             cs, float(rec.get("live_spd") or f2.get("speed_kts") or 180.0)))
            except (TypeError, ValueError, KeyError):
                continue
        for cs2, s2 in list(self._taxi.items()):
            # 落地那架**在跑道上滑跑时也算"前机"**：不算的话，它一接地，后面的
            # 跟队机就失去参照、按巡航速度直冲上来，然后在 2.5 nm 处排着队复飞
            # （实测一架落地、后面两架接连复飞）。算进来它就会被压速、留在后面。
            if s2.get("kind") != "arr" or s2.get("mode") not in on_runway:
                continue
            if s2.get("lat") is None or s2.get("lon") is None:
                continue
            try:
                rows.append((ctmod.remaining_to_touchdown_nm(
                                 geom, float(s2["lat"]), float(s2["lon"])),
                             cs2, float(s2.get("speed_kt") or 180.0)))
            except (TypeError, ValueError, KeyError):
                continue
        rows.sort()
        return rows

    def tick_air(self):
        """每帧把"背景空中航班"（天上那些不是在起降循环里的）往前挪一点。

        为什么要有这个：
        `[motion] enable` 以前只在 0.5 秒那一轮刷新里走一步——半秒攒一次位移，
        于是要么天上整片飞机一动不动（出厂 `enable=false`，用户看到的正是这个），
        要么每半秒跳 40 多米、漂出 `max_drift_nm` 又被"拉回原点"，一跳一跳地弹。
        现在改成和滑行同一套：每帧走一小步，飞出去 `despawn_nm` 就回收、拉黑一会儿，
        由池里别的航班顶上——天上永远是动的，也不会回弹。

        只碰已经建好实例的空中航班；地面（机位）和起降循环管着的那几架不归这里，
        它们各有各的写者（见 `_sync_instances` 的说明）。
        """
        if not (self.cfg.get("motion") or {}).get("enable", False):
            return 0
        if self._check_singleton():
            return 0
        if not self._flights:
            return 0
        now = time.time()
        edge = float((self.cfg.get("circuit") or {}).get("despawn_nm", ctmod.DESPAWN_NM))
        geom = None
        if self._ref_icao:
            geom, _how = self._arr_runway_geom(self._ref_icao)
        fl_lat, fl_lon = self._field_lat, self._field_lon
        offset = float(self.cfg["traffic"].get("gate_alt_offset_ft", 0.0) or 0.0)
        # 同一五边上"谁在前、谁在后"：每帧拍一张快照，给下面"后机不许追上前机"用
        trail = self._trail_snapshot(geom)
        moved = 0
        failed = 0
        touched = 0                         # 这一轮真正试过写的架数（心跳用）
        for cs, rec in list(self._flights.items()):
            # 谁管这架，已经写死的规则：滑行/起降循环里的（`_taxi`/`_taxi_cs`）
            # 以及当前占着任意一条跑道的几架，一律不碰。只认 `_taxi_cs` 不够：
            # 那份集合在换机场、关滑行、停稳清场时会被 clear，而 `_taxi`/`_rwy_lock`
            # 里可能还留着这一架的进场状态——那时两个写者就会你一下我一下地抢同一架
            # 进近机，画面上正是"在地面和进近高度之间频闪式跳动"。
            if cs in self._taxi_cs or cs in self._taxi or self._holds_runway(cs):
                continue                       # 起降循环自己写，别抢
            f = rec.get("flight") or {}
            st = (f.get("state") or "").lower()
            if st == "gate" or not rec.get("insts"):
                continue
            pos = rec.get("pos") or (f.get("lat"), f.get("lon"))
            if not pos or pos[0] is None or pos[1] is None:
                continue
            # 每架飞机自带时钟：以前全场共用 `_air_at`，第一次调用 dt=0、
            # 之后只要有一次被别处重置或时间没走，整片天空就永远算不出位移。
            dt = now - float(rec.get("t_air") or now)
            dt = max(0.0, min(0.5, dt))
            rec["t_air"] = now
            lat, lon = float(pos[0]), float(pos[1])
            driven = bool(rec.get("driven"))
            # rec 里没有就用池里的出生值兜底：绝不 KeyError。真机上一旦这里抛异常，
            # 每帧都抛一遍，整片天空就停在出生点——表现就是"天上的飞机根本没动"。
            alt = rec.get("alt_ft")
            alt = float(alt) if alt is not None else float(f.get("alt_ft") or 0.0)
            hdg = rec.get("heading")
            hdg = float(hdg) if (driven and hdg is not None) else float(f.get("heading") or 0.0)
            spd = float(f.get("speed_kts") or 0.0) or 180.0
            field_elev = float(self._ref_elev_ft or 0.0)
            # ---- 前后间隔：同一五边上不许后机追上前机。
            #
            # 池子按 5 NM 一架铺开，但"真正落地那架"会从 190 kt 一路减速到 145 kt，
            # 后面按池里 240~320 kt 平飞的背景机就会慢慢贴上来，最后几架在同一高度
            # 上排成一串（用户看到的"三四架同时同高度进近"）。这里两件事：
            #   1) 间距 < 5 NM：把速度压到前机的速度，间距不再缩小；
            #   2) 间距 < 3 NM：停止下降、平飞跟队，避免同高度叠在一起。
            sep_warn = rec.get("sep_warn")
            seg_close = False
            if geom and st == "approach" and not rec.get("going_around"):
                gap = None
                try:
                    d_me = ctmod.remaining_to_touchdown_nm(geom, lat, lon)
                    ahead = [t for t in trail if t[1] != cs and t[0] < d_me - 0.05]
                    if ahead:
                        gap = d_me - ahead[-1][0]
                        if not sep_warn and gap < APPROACH_SEP_NM:
                            rec["sep_warn"] = sep_warn = True
                            self.log("[AIR] %s 与前机 %s 只剩 %.1f nm（<%.1f），压速跟飞"
                                     % (cs, ahead[-1][1], gap, APPROACH_SEP_NM))
                        if gap < APPROACH_SEP_NM:
                            spd = min(spd, max(120.0, ahead[-1][2]))
                        if gap >= APPROACH_SEP_NM:
                            rec["sep_warn"] = sep_warn = False
                except (TypeError, ValueError, KeyError):
                    gap = None
                seg_close = gap is not None and gap < APPROACH_SEP_HOLD_NM
            # 把这一帧真正用上的速度记下来，给下一帧的 `_trail_snapshot` 当"前机速度"。
            # 以前快照里填的是**池里的出生速度**（180/240/320 kt），于是后机比前机快时
            # 压速压的是 180 对 180 这种恒等式——等于没压，二十分钟里被追近到 0.4 NM
            # 都不奇怪。真正该比的是此刻各自在飞的速度。
            rec["live_spd"] = spd
            # 复飞：背景进近机到了跑道头附近还没被起降循环接走，就拉起来飞走。
            # 不然它会以两千英尺的高度从跑道上空平飞过去，看着就是穿模。
            # 一旦拉起就**记住**（`rec["going_around"]`），直到飞出边界被回收：
            # 不然它越过门限之后又变回"进近"，高度冻住、轮子还挂着。
            #
            # 门限从 2.5 nm 收到 1.5 nm，再收到 1.0 nm：前面那架落地后要滑跑、脱离才
            # 放开跑道，跟队机按 5 nm 间隔跟上来时还在 5 nm 开外等着，不会挤到跑道头；
            # 1.0 nm 是"真到了跑道口还没被接走"的兜底（老门限会让它在跑道刚放开的
            # 那一刻排着队复飞，实测一架落地、后面两架接连复飞）。
            going_around = bool(rec.get("going_around"))
            if geom and st == "approach" and not going_around:
                try:
                    if ctmod.dist_to_thr(geom, lat, lon) < GO_AROUND_NM:
                        going_around = True
                        rec["going_around"] = True
                        self.log("[AIR] %s 到跑道头还没被接走，按复飞拉起（离地 %.0f ft）"
                                 % (cs, max(0.0, alt - field_elev)))
                except (TypeError, ValueError, KeyError):
                    pass
            if going_around:
                # 复飞是连续爬升：拉到 `GO_AROUND_CAP_AGL` 离地再平飞飞走
                if max(0.0, alt - field_elev) < GO_AROUND_CAP_AGL:
                    alt += GO_AROUND_FPM / 60.0 * dt
            lat, lon = ap.offset_position(lat, lon, hdg, spd * dt / 3600.0)
            # 进近机沿 3° 剖面往下走。以前每帧只挪水平位置、把高度冻在出生值，
            # 于是 4 000 ft 上下那几架一路平飞掠过机场，起落架也就永远不收不放
            # （用户看到的"起落架该放的时候没放"就是这个）。
            # 复飞中不许往下压，否则 1 800 fpm 的拉起会被剖面的下降覆盖掉。
            if geom and st == "approach" and not going_around:
                try:
                    # 背景进近机也按"入口内接地点"这条 3° 剖面下降，和起降循环
                    # 接手时的剖面保持同一条线；dist_to_thr 隔着入口会失去内外
                    # 方向，这里用带符号的沿跑道坐标。
                    tgt = ctmod.approach_alt_ft(
                        float(geom.get("field_ft") or field_elev),
                        -ctmod.along_runway_nm(geom, lat, lon))
                    if alt > tgt + 5.0 and not seg_close:
                        alt = max(tgt, alt - DESCENT_FPM_IN / 60.0 * dt)
                except (TypeError, ValueError, KeyError):
                    pass
            agl_live = max(0.0, alt - field_elev)
            self._air_nm += spd * dt / 3600.0
            if fl_lat is not None and ap.haversine_nm(
                    fl_lat, fl_lon, lat, lon) >= edge:
                # 飞出边界：销毁 + 拉黑一会儿。不拉黑的话下一轮刷新马上又按池里
                # 那个原位置把它建出来，就成了"飞到天边突然弹回来"。
                self._blocked[cs] = now + AIR_RESPAWN_S
                self._destroy(cs)
                self._air_hit += 1
                continue
            data = self._anim_values(f, None, agl_live,
                                     "go_around" if going_around else None)
            ok = False
            touched += 1
            for inst in rec["insts"]:
                if self.xp.set_instance_position(inst, lat, lon, alt + offset,
                                                 hdg, 0.0, 0.0, data):
                    ok = True
            if not ok:
                failed += 1
                continue
            rec["pos"] = (lat, lon)
            rec["alt_ft"] = alt
            rec["heading"] = hdg
            rec["driven"] = True
            rec["on_ground"] = False
            rec["cyc"] = False
            moved += 1
            # 这里以前不打点：一旦这架被别处（刷新、起降循环）用另一个高度抢写过，
            # "频闪"就查不出来。现在每帧都记一次，写者标记写明是"每帧推进"。
            self._note_alt(cs, alt + offset, "每帧推进/空中")
        self._air_moved = moved
        self._air_fail = failed
        # 一分钟一行，给"天上的飞机到底动没动"留个可查的账：累计航程在涨 = 在飞。
        # 第一次跑完也会立刻打一行（`_air_log_at` 初始 0），这样日志里一定能看到
        # 这条路径是活的；写失败几架也一起报出来——那是"实例没建好/写不进去"的信号。
        if now - self._air_log_at >= 60.0:
            self._air_log_at = now
            # 逐机明细：出问题时能直接看出"哪一架、多高、多远"，
            # 不用再靠用户描述画面。八架也就一行。
            detail = []
            for cs in sorted(self._flights):
                rec = self._flights[cs]
                if not rec.get("driven"):
                    continue
                pos = rec.get("pos")
                f = rec.get("flight") or {}
                d = 0.0
                if pos and self._field_lat is not None:
                    d = ap.haversine_nm(self._field_lat, self._field_lon, pos[0], pos[1])
                detail.append("%s %.0fft/%.1fnm%s" % (
                    cs, float(rec.get("alt_ft") or 0.0), d,
                    "/地面" if rec.get("on_ground") else ""))
            self.log("[AIR] 空中 %d 架在飞（试写 %d 架，写失败 %d 架），累计航程 %.1f NM，"
                     "已飞出边界回收 %d 架 | %s"
                     % (moved, touched, failed, self._air_nm, self._air_hit,
                        ", ".join(detail[:10]) or "-"))
        return moved

    def claim_singleton(self):
        """启动时把自己登记成"当前唯一在跑的司机"。

        写在 `MyCslTraffic\\logs\\owner.json` 里。老实例的回调就算还活着，
        下一次 `_check_singleton()` 也会看到"文件里换人了而且刚写过"→自动让位。
        """
        if os.environ.get("MYCSL_NO_LEASE"):
            # 离线自检/预检跑的是真实入口，但它不该去抢真机插件的租约
            self._owner_at = time.time() + 3600.0
            return
        now = time.time()
        try:
            d = os.path.dirname(self._owner_path)
            if d and not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            with open(self._owner_path, "w", encoding="utf-8") as fh:
                json.dump({"id": self._inst_id, "at": now}, fh)
        except Exception as exc:
            self.log("[DUP] 单实例锁写不进去（%s），本实例照常工作" % exc)
            return
        self._owner_at = now
        self.log("[DUP] 本实例 id=%s 已登记；若日志里出现两个不同 id 都在跑，就是重载残留"
                 % self._inst_id)

    def _check_singleton(self):
        """每帧调一次、每秒最多读一次盘：发现别的实例在写这个文件，就自己让位。

        返回 True = 本实例不该再写任何飞机（调用方直接 return）。
        """
        if self.duplicate:
            return True
        if os.environ.get("MYCSL_NO_LEASE"):
            return False
        now = time.time()
        if now - self._owner_at < 1.0:
            return False
        self._owner_at = now
        try:
            with open(self._owner_path, "r", encoding="utf-8") as fh:
                info = json.load(fh)
            other = str(info.get("id") or "")
            other_at = float(info.get("at") or 0.0)
        except Exception:
            # 文件被删了/坏了：我自己续上
            try:
                with open(self._owner_path, "w", encoding="utf-8") as fh:
                    json.dump({"id": self._inst_id, "at": now}, fh)
            except Exception:
                pass
            return False
        if not other or other == self._inst_id:
            try:
                with open(self._owner_path, "w", encoding="utf-8") as fh:
                    json.dump({"id": self._inst_id, "at": now}, fh)
            except Exception:
                pass
            return False
        age = now - other_at
        if age < 3.0:
            self.duplicate = True
            self.log("[DUP] 发现另一个实例 id=%s 正在运行（%.1f 秒前还在写），"
                     "本实例 id=%s 立刻让位——同一架飞机两个写者，正是"
                     "「在地面和进近高度之间跳」的来源" % (other, age, self._inst_id))
            return True
        # 对方超过 3 秒没动静：认定是重载残留，我接管
        try:
            with open(self._owner_path, "w", encoding="utf-8") as fh:
                json.dump({"id": self._inst_id, "at": now}, fh)
        except Exception:
            pass
        self.log("[DUP] 上一个实例 id=%s 已经 %.1f 秒没写，判定为残留，本实例 id=%s 接管"
                 % (other, age, self._inst_id))
        return False

    def tick_ground(self):
        """每帧把"正在滑行的那几架"往前挪一点（由每帧循环调用，不走 0.5 秒刷新）。

        为什么要有这个：
        位置以前只在 0.5 秒一次的刷新里算，dt 攒了半秒，于是飞机"跳"半秒的位移，
        看上去就是一顿一顿。这里用同一套状态机，只是把调用频率提到每帧（60 Hz），
        每步位移就只剩几厘米，视觉上才连得起来；速度和路线不受影响（dt 累进，总量一样）。

        只碰已经在滑的那几架（`_taxi_cs`），不选航班、不打分、不动机位，
        没人在滑时立刻返回——开销近似 0。

        这些飞机的位置**由这里独占**：主循环 0.5 秒那轮会跳过它们（见 `_sync_instances`）。
        两个写者各按自己的时间点算一次位置、各探一次地形，就会在 0.5 秒的边界上出现
        周期性的"一小跳"——这正是"还差一点不顺"的来源。若这里超过 1 秒没被调用
        （比如循环没注册上），主循环会自动接手，飞机不会僵在原地。
        """
        if self._check_singleton():
            return 0
        if not (self._taxi_cs or self._rwy_lock) or not self._flights:
            return 0
        offset = float(self.cfg["traffic"].get("gate_alt_offset_ft", 0.0) or 0.0)
        moved = 0
        # 起降循环那架也要算进来：万一它被挤出 `_taxi_cs`（换机场、清场、
        # 时刻表翻页都会改这份集合），至少还有每帧这条路接着推，不会僵在半空。
        roster = set(self._taxi_cs)
        # 两条跑道可能同时各占着一架，只读视图 _cycle_cs 只给一个，必须把全部持有者带上
        roster.update(self._cycle_owners())
        for cs in list(roster):
            rec = self._flights.get(cs)
            if not rec or not rec.get("insts"):
                continue
            f = rec.get("flight") or {}
            lat, lon = self._advance_taxi(cs, f)
            st = self._taxi.get(cs) or {}
            heading = st.get("heading")
            heading = float(f.get("heading", 0.0)) if heading is None else float(heading)
            on_ground = bool(st.get("on_ground", True)) if st else True
            # 这一帧之前的"空/地"归属：换手那一帧要放过观感守卫（见下面的 _note_alt）
            was_ground = bool(rec.get("on_ground")) if "on_ground" in rec else on_ground
            alt_ft = float(st.get("alt_ft") or 0.0) if st else float(f.get("alt_ft", 0.0) or 0.0)
            data = self._anim_values(f, st or None)

            if on_ground:
                # 和主循环同一条路径：地面位置用局部坐标，不做海拔换算；高度走缓存
                local = self._ground_local(cs, lat, lon)
                if local is None:
                    # 探针彻底没戏时，宁可继续用上一帧的局部坐标，也不退回池里的海拔：
                    # 那个值比探针高几十英尺，一换就是一跳。
                    local = rec.get("local")
                    if local is not None:
                        base = self.xp.world_to_local(lat, lon, 0.0)
                        if base is not None:
                            local = (float(base[0]), float(local[1]), float(base[2]))
                if local is not None:
                    above = offset
                    if not st:
                        above += float(f.get("alt_agl_ft", 0.0) or 0.0)
                    if above:
                        local = (local[0], local[1] + above * 0.3048, local[2])
                if local is None:
                    # 真的没有任何局部坐标可用：这一帧干脆不写，飞机留在原处。
                    # 退回"经纬度 + 池里的海拔"会让它瞬间沉十几米——那就是"一上一下"。
                    break_out = True
                else:
                    break_out = False
                for inst in rec["insts"]:
                    if break_out:
                        continue
                    self.xp.set_instance_local(inst, local[0], local[1], local[2],
                                               heading, 0.0, 0.0, data)
                if break_out:
                    continue
                written = float(local[1]) / 0.3048
            else:
                # 空中（进近/起飞/爬升）：直接给经纬度 + MSL 英尺，让 X-Plane 自己算海拔
                local = None
                for inst in rec["insts"]:
                    self.xp.set_instance_position(
                        inst, lat, lon, alt_ft + offset, heading, 0.0, 0.0, data)
                written = alt_ft
            rec["pos"] = (lat, lon)
            rec["local"] = local
            rec["heading"] = heading
            rec["on_ground"] = on_ground
            rec["alt_ft"] = alt_ft
            rec["cyc"] = True
            # 只记"这一次真正写下去的高度"，一架一帧一条。
            # 以前地面这架会先记池里的海拔（1625 ft）再记探针局部 y（1663 ft），
            # 中间那 38 ft 是成都的大地水准面差，不是飞机在动——自己给自己报了一堆假警。
            #
            # 空/地换手那一帧不做"跳变"比较：空中报的是海拔、地面报的是探针的局部 y，
            # 两个基准本来就差一个大地水准面（双流约 34 ft），拿来相减必然是假警。
            if was_ground != on_ground:
                self._alt_seen.pop(cs, None)
                self._alt_hist.pop(cs, None)
            self._note_alt(cs, written, "每帧循环/地面" if on_ground else "每帧循环/空中")
            if self._holds_runway(cs):
                self._trk(cs, st, written, on_ground)
            moved += 1
        now = time.time()
        gap = (now - self._gnd_tick_at) if self._gnd_tick_at else 0.0
        self._gnd_tick_at = now
        self._gnd_steps += 1
        self._gnd_moved += moved
        if gap > self._gnd_max_gap:
            self._gnd_max_gap = gap
        if not self._gnd_log_at:
            self._gnd_log_at = now
        elif now - self._gnd_log_at >= 30.0:
            # 一行诊断：真机上一眼能看出每帧循环到底跑到了多少 Hz（60 才叫每帧），
            # 以及有没有"漏帧"（最大间隔远大于 1/Hz 说明这几帧被别的东西拖住了）。
            if self._gnd_moved:
                self.log("[GATE] 每帧推进 %.1f 次/秒，最长空档 %.3f 秒（共挪 %d 次/30 秒），"
                         "在循环=%s（共 %d 架）；次数明显低于帧率说明循环没跑到每帧"
                         % (self._gnd_steps / (now - self._gnd_log_at),
                            self._gnd_max_gap, self._gnd_moved,
                            ",".join(sorted(self._taxi_cs)) or "无", len(self._taxi_cs)))
            self._gnd_steps = 0
            self._gnd_moved = 0
            self._gnd_max_gap = 0.0
            self._gnd_log_at = now
        return moved

    @staticmethod
    def _walk(path, travelled):
        """沿折线走 travelled 米 → (lat, lon)；超过终点就返回终点。"""
        if not path:
            return None
        if len(path) == 1:
            return path[0][0], path[0][1]
        acc = 0.0
        for i in range(1, len(path)):
            a, b = path[i - 1], path[i]
            seg = ap.haversine_nm(a[0], a[1], b[0], b[1]) * 1852.0
            if seg <= 1e-6:
                continue
            if acc + seg >= travelled:
                t = (travelled - acc) / seg
                return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            acc += seg
        return path[-1][0], path[-1][1]

    def _start_taxi_path(self, st):
        """推出到位后取一条路线：从最近的滑行节点沿中心线往前，机头交给转向去追。"""
        icao = st.get("icao") or getattr(self, "_taxi_icao", None)
        node = st.get("node")
        taxi_m = max(20.0, float(st.get("taxi_len")
                                 or (self.cfg["traffic"].get("taxi") or {}).get("taxi_m", 300.0)))
        if not icao or node is None:
            st["mode"] = "hold"
            return
        here = (st["lat"], st["lon"])
        try:
            npos = self.taxiways.node_pos(icao, node)
        except Exception:
            st["mode"] = "hold"
            return
        if st.get("kind") == "dep" and st.get("rwy"):
            dest = st.get("dest_node")
            if dest is not None:
                # 去起飞：从推出接上的节点沿图走到跑道头节点，走的是最短路
                try:
                    pts = self.taxiways.route(
                        icao, node, int(dest), avoid_runway=True)
                except Exception:
                    pts = []
                if not pts:
                    first_dir = twmod.bearing_deg(npos, st["rwy"]["thr"])
                    pts = self.taxiways.path(icao, node, taxi_m, first_dir=first_dir)
            else:
                # 旧数据/没有目标节点时才退回按方向贪心
                first_dir = twmod.bearing_deg(npos, st["rwy"]["thr"])
                pts = self.taxiways.path(icao, node, taxi_m, first_dir=first_dir)
        else:
            first_dir = twmod.bearing_deg(here, npos)
            pts = self.taxiways.path(icao, node, taxi_m, first_dir=first_dir)
        path = [here]
        for p in pts:
            if ap.haversine_nm(path[-1][0], path[-1][1], p[0], p[1]) * 1852.0 < 3.0:
                continue
            path.append(p)
        total = 0.0
        for i in range(1, len(path)):
            total += ap.haversine_nm(path[i - 1][0], path[i - 1][1],
                                     path[i][0], path[i][1]) * 1852.0
        st["path"] = path
        st["total"] = total
        st["travelled"] = 0.0
        if len(path) < 2 or total < 20.0:
            st["mode"] = "hold"
            return
        st["mode"] = "taxi"
        self.log("[GATE] %s 推出到位，接上滑行中心线（%d 个节点，共 %.0f m）开始滑行"
                 % (st.get("cs") or "?", len(path), total))

    # ------------------------------------------------------------ 关闭
    def shutdown(self):
        self._clear_all()
        self.xp.unload_ready_objects()
        self._ground_cache.clear()
        self._gnd_probe.clear()

    # ------------------------------------------------------------ 摘要
    def live_summary(self, limit=40):
        """给游戏内面板用的在飞航班列表（按距离由近到远）。"""
        field_icao = (self.last_report or {}).get("airport") or ""
        out = []
        for callsign, rec in self._flights.items():
            f = rec.get("flight") or {}
            out.append({
                "callsign": callsign,
                "airline": (f.get("airline_icao") or "").upper(),
                "type": (f.get("ac_type") or "").upper(),
                "state": f.get("state") or "",
                "dist_nm": float(f.get("dist_nm") or 0.0),
                "alt_ft": float(f.get("alt_ft") or 0.0),
                "cn": bool(f.get("is_cn")),
                # 面板是 ASCII 字体（不能用箭头），航段统一走 pool.route_label：
                # 地面那架锚定本场（本场-下一站），不会被读成"在别的机场起飞"
                "route": poolmod.route_label(f, field_icao),
            })
        out.sort(key=lambda x: x["dist_nm"])
        return out[:limit]

    def map_items(self):
        """给地图图层和 3D 标签用：当前在飞航班的**实时**位置、航班号、高度。

        关键：位置必须取 `rec["pos"]`——那是上一帧真正摆放实例用的经纬度。
        以前这里取 `flight["lat"]/["lon"]`，那是池里解析出来的**原始**位置，
        地面飞机推出、滑行时实例一直在动，标签却钉在原机位上不动，
        屏幕上就是"飞机走了、标签还在原地"。
        """
        out = []
        # 航线标签和雷达/面板用同一个 route_label：起讫缺失时它返回空串，
        # 3D 标签据此决定要不要画航线那一行，不用在各处自己拼字符串。
        field_icao = (self.last_report or {}).get("airport") or ""
        for cs, rec in list(self._flights.items()):
            f = rec.get("flight") or {}
            pos = rec.get("pos")
            lat = pos[0] if pos else f.get("lat")
            lon = pos[1] if pos else f.get("lon")
            if lat is None or lon is None:
                continue
            agl = float(f.get("alt_agl_ft") or 0.0)
            state = f.get("state") or ""
            ground = state == "gate" or agl <= 1.0
            cyc = bool(rec.get("cyc")) or bool(rec.get("driven"))
            if cyc:
                # 起降循环/每帧推进里的飞机：地面/空中和高度都取上一帧真正写出去的值
                ground = bool(rec.get("on_ground"))
                agl = 0.0 if ground else max(0.0, float(rec.get("alt_ft") or 0.0))
            local = rec.get("local")
            if ground and local is None:
                # 实例本帧还没摆过（刚建好/刚换机场）时现算一次探针高度，
                # 否则标签会退回"按海拔换算"那条路，地面飞机能飘到天上去
                try:
                    local = self.xp.probe_ground_local(lat, lon)
                except Exception:
                    local = None
            alt_ft = float(rec.get("alt_ft") or 0.0) if cyc else float(f.get("alt_ft") or 0.0)
            if ground and alt_ft <= 0.0:
                alt_ft = float(self._ground_alt(lat, lon) or 0.0)
            st = self._taxi.get(cs) or {}
            kind = str(st.get("kind") or "")
            # 为什么只从 st 取：滑行中的跑道/机位是状态机真正在用的那一份，
            # 池里的计划跑道和机位绑定都可能在推出/落地后被改派，标签必须跟画面一致。
            rwy_name = ""
            gate_name = ""
            if kind == "dep":
                rwy_name = str((st.get("rwy") or {}).get("name") or "")
            elif kind == "arr":
                gate_name = str(st.get("gate_name") or "")
            out.append({
                "callsign": cs,
                "lat": float(lat),
                "lon": float(lon),
                "alt_ft": alt_ft,
                "heading": float(rec.get("heading") or f.get("heading") or 0.0),
                "ac_type": (f.get("ac_type") or "").upper(),
                "on_ground": ground,
                "kind": kind,
                "rwy": rwy_name,
                "gate": gate_name,
                "route": poolmod.route_label(f, field_icao),
                # 摆放实例时用的局部坐标（地面飞机是探针坐标），标签复用它才贴得准
                "local": local,
            })
        out.sort(key=lambda x: x["callsign"])
        return out

    def radar_items(self):
        """嵌入雷达用：在飞目标的实时位置 + 机头 + 高度/地面 + 状态 + 航线标签。

        位置取 ``map_items()`` 的 ``rec["pos"]``（真正摆放实例的经纬度），
        滑行中的飞机才会在雷达上跟着动，而不是钉在机位上。
        航线走 ``pool.route_label``，地面那架锚定本场（本场-下一站）。
        """
        field_icao = (self.last_report or {}).get("airport") or ""
        out = []
        for it in self.map_items():
            f = (self._flights.get(it["callsign"]) or {}).get("flight") or {}
            state = f.get("state") or ""
            out.append({
                "callsign": it["callsign"],
                "lat": it["lat"],
                "lon": it["lon"],
                "heading": it["heading"],
                "alt_ft": it["alt_ft"],
                "on_ground": bool(it["on_ground"]),
                "state": "gate" if it["on_ground"] else state,
                "kind": it.get("kind") or "",
                "rwy": it.get("rwy") or "",
                "gate": it.get("gate") or "",
                "type": it["ac_type"],
                "route": poolmod.route_label(f, field_icao),
            })
        return out

    def summary_line(self):
        # 全部 ASCII：这行是用 X-Plane 的 drawString 画的，默认字体没有中文字形，
        # 中文会显示成一串方块。面板同理（ImGui 默认字体只有 ASCII）。
        r = self.last_report or {}
        if not r:
            return "AI traffic: waiting for first refresh"
        return ("AI %s @ %s (%.1f nm) | shown %d/%d, ground %d, nearest %.1f nm | "
                "farthest %.1f | off-hours %d | out-range %d | no model %d"
                % (r.get("level"), r.get("airport") or "fallback pool",
                   r.get("airport_dist_nm") or 0.0, r.get("live", 0), r.get("limit", 0),
                   r.get("gate_count", 0), r.get("min_dist_nm", 0.0),
                   r.get("max_dist_nm", 0.0),
                   r.get("skipped_by_hour", 0), r.get("skipped_by_range", 0),
                   len(r.get("csl_missing", []))))
