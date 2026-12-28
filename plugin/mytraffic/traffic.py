# -*- coding: utf-8 -*-
"""交通调度核心：选机场 → 选航班 → 管实例。

不直接碰 XPPython3 的 UI，只依赖 XpLayer 和 pool/csl 两个模块，
因此可以脱离 X-Plane 做离线自测（tools/selftest.py 就是这么用的）。
"""
from __future__ import annotations

import math
import os
import time

from . import airports as ap
from . import config as cfgmod
from . import csl as cslmod
from . import pool as poolmod
from . import taxiways as twmod


class TrafficManager(object):
    def __init__(self, plugin_dir, cfg, xplayer, log=print):
        self.plugin_dir = os.path.abspath(plugin_dir)
        self.cfg = cfg
        self.xp = xplayer
        self.log = log

        self.xplane_root = self._detect_root()
        self.pool_dir = self._abs(self.cfg["pool"].get("dir", "flight_pools"))
        self.fallback_pool = []
        self.csl_index = cslmod.CslIndex()

        self._pool_cache = {}        # icao -> (mtime, pool_dict)
        self._flights = {}           # callsign -> {"flight":..,"insts":..,"objs":..}
        self._ground_cache = {}       # (lat,lon) -> 地面海拔 ft
        self._ref_elev_ft = None      # 当前机场的参考标高 ft
        self._alt_logged = set()      # 已经打过高度诊断的点，防刷屏
        self._pending_logged = set()  # 已经打过"部件还在加载"日志的 callsign
        self._motion = {}            # callsign -> (lat, lon) 当前漂移位置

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
        self.taxiways = twmod.Taxiways.load(
            os.path.join(self.plugin_dir, "data", "taxiways.json"))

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

        self._assign_taxi(selected, icao, lat, lon)
        return bound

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
            self._taxi_cs.clear()
            self._taxi.clear()
            return 0
        want = max(0, int(cfg_t.get("count", 1)))
        if want == 0:
            self._taxi_cs.clear()
            self._taxi.clear()
            return 0

        alive = {f["callsign"] for f in gates}
        self._taxi_cs &= alive           # 航班走了就不再算滑行

        if len(self._taxi_cs) >= want:
            return len(self._taxi_cs)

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

        best = None
        for f in gates_sorted[1:]:       # [1:] = 跳过离玩家最近的那架
            cs = f["callsign"]
            if cs in self._taxi_cs:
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
            try:
                pre = self.taxiways.path(icao, near[1],
                                         float(cfg_t.get("taxi_m", 300.0)),
                                         first_dir=twmod.bearing_deg(end, self.taxiways.node_pos(icao, near[1])))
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
        }
        self.log("[GATE] %s 从机位 %s 推出：机尾方向余量 %.0f m，滑行线节点 %.0f m，"
                 "路线长 %.0f m" % (cs, f.get("gate_name") or "?", clearance, node_d, plen))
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
            # 停机位上的飞机不按时段消失：夜里机坪也该停着飞机
            "gate_ignore_hours": bool(self.cfg["traffic"].get("gate_ignore_hours", True)),
            "scoring": self.cfg["scoring"],
            "csl_match_fn": self.csl_index.match,
            "airport_icao": icao,
            "airport_table": table,
        }

        selected, report = poolmod.select_flights(pool_flights, self.fallback_pool, ctx)
        # 地面飞机挪到离你最近的空机位（池里那套方位距离可能落在航站楼另一头）
        self._ref_elev_ft = None
        if icao:
            try:
                self._ref_elev_ft = float(table[icao][4])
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
    def _anim_values(self, flight):
        """按 CSL 模型依赖的 dataref 顺序，给这架飞机算一组动画值。

        为什么必须有：X-CSL 的 obj 里，起落架是用 `ANIM_hide ... libxplanemp/controls/gear_ratio`
        做开关的——gear_ratio 在 0~0 区间显示"收起"的那套网格，在 0.1~1 显示"放下"的腿。
        dataref 不存在或值是 0，飞机就永远是收轮姿态、机身直接贴在地上。

        灯光按真实运行习惯给：
        - 停在机位：只留红绿白航行灯。机务上下客/加油时防撞灯必须关，
          频闪、滑行、着陆灯更不会开（用户明确提过"机位上别开着陆灯"）。
        - 3 000 ft 以下进近/离场：轮放下、襟翼 0.8、开着陆灯和频闪。
        - 巡航：收干净，只留航行灯 + 防撞灯 + 频闪。
        """
        refs = self.xp.ensure_csl_datarefs()
        if not refs:
            return ()
        gate = (flight.get("state") or "") == "gate"
        taxi = (flight.get("callsign") or "") in self._taxi_cs
        agl = float(flight.get("alt_agl_ft", 0.0) or 0.0)
        low = (not gate) and agl < 3000.0

        val = {
            "gear_ratio": 1.0 if (gate or low) else 0.0,
            "flap_ratio": 0.8 if low else 0.0,
            "slat_ratio": 0.6 if low else 0.0,
            "speed_brake_ratio": 0.0,
            # 停住的飞机发动机是关的；滑行中的给一点点，风扇会缓慢转
            "thrust_ratio": (0.12 if taxi else 0.0) if gate else (0.35 if low else 0.6),
            # 灯光
            "nav_lites_on": 1.0,                                    # 红绿白航行灯：一直亮
            "beacon_lites_on": 1.0 if (taxi or not gate) else 0.0,  # 防撞灯：滑行开、停位关
            "strobe_lites_on": 1.0 if (not gate) else 0.0,          # 频闪：只有起飞/进近开
            "taxi_lites_on": 1.0 if taxi else 0.0,                  # 滑行灯：只有滑行开
            "landing_lites_on": 1.0 if low else 0.0,                # 着陆灯：地面上一律不开
        }
        prefix = "libxplanemp/controls/"
        return tuple(val.get(n[len(prefix):], 0.0) if n.startswith(prefix) else 0.0
                     for n in refs)

    def _sync_instances(self, selected, hour):
        wanted = {f["callsign"]: f for f in selected}

        # 1) 删掉不再需要的
        for callsign in list(self._flights.keys()):
            if callsign not in wanted:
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

            if cur:
                lat, lon = self._advance(callsign, f)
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
                    local = self.xp.probe_ground_local(lat, lon)
                    if local is not None:
                        above = float(f.get("alt_agl_ft", 0.0) or 0.0) + offset
                        local = (local[0], local[1] + above * 0.3048, local[2])
                        self._ground_alt(lat, lon)      # 顺便打一行 [ALT] 诊断

                ok = False
                data = self._anim_values(f)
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

    def _clear_all(self):
        for callsign in list(self._flights.keys()):
            self._destroy(callsign)

    # ------------------------------------------------------------ 简易位移
    def _advance(self, callsign, flight):
        """motion.enable 打开时按航向缓慢移动（基础版默认关闭，保持静态稳定）。"""
        if callsign in self._taxi_cs:
            return self._advance_taxi(callsign, flight)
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

        max_drift = float(self.cfg.get("motion", {}).get("max_drift_nm", 8.0))
        if ap.haversine_nm(lat, lon, base_lat, base_lon) > max_drift:
            lat, lon = base_lat, base_lon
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
        if ad < 20.0:
            spd = taxi_v
        elif ad < 90.0:
            spd = taxi_v * 0.55
        else:
            spd = taxi_v * 0.30
        st["travelled"] = min(total, st["travelled"] + spd * dt)
        pos = self._walk(path, st["travelled"])
        if pos:
            st["lat"], st["lon"] = pos[0], pos[1]
        if st["travelled"] >= total - 1e-9:
            st["mode"] = "hold"
            self.log("[GATE] %s 滑到路线尽头，停在滑行道上等许可" % (st.get("cs") or "?"))
        return st["lat"], st["lon"]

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
        taxi_m = max(20.0, float((self.cfg["traffic"].get("taxi") or {}).get("taxi_m", 300.0)))
        if not icao or node is None:
            st["mode"] = "hold"
            return
        here = (st["lat"], st["lon"])
        try:
            npos = self.taxiways.node_pos(icao, node)
        except Exception:
            st["mode"] = "hold"
            return
        pts = self.taxiways.path(icao, node, taxi_m, first_dir=twmod.bearing_deg(here, npos))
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

    # ------------------------------------------------------------ 摘要
    def live_summary(self, limit=40):
        """给游戏内面板用的在飞航班列表（按距离由近到远）。"""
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
            local = rec.get("local")
            if ground and local is None:
                # 实例本帧还没摆过（刚建好/刚换机场）时现算一次探针高度，
                # 否则标签会退回"按海拔换算"那条路，地面飞机能飘到天上去
                try:
                    local = self.xp.probe_ground_local(lat, lon)
                except Exception:
                    local = None
            alt_ft = float(f.get("alt_ft") or 0.0)
            if ground and alt_ft <= 0.0:
                alt_ft = float(self._ground_alt(lat, lon) or 0.0)
            out.append({
                "callsign": cs,
                "lat": float(lat),
                "lon": float(lon),
                "alt_ft": alt_ft,
                "heading": float(rec.get("heading") or f.get("heading") or 0.0),
                "ac_type": (f.get("ac_type") or "").upper(),
                "on_ground": ground,
                # 摆放实例时用的局部坐标（地面飞机是探针坐标），标签复用它才贴得准
                "local": local,
            })
        out.sort(key=lambda x: x["callsign"])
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
