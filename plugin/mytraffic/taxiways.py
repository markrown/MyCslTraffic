# -*- coding: utf-8 -*-
"""滑行道网络：让地面飞机真的沿 apt.dat 里的滑行中心线走，而不是朝某个方向凭空挪。

数据来自 apt.dat 的 1201（节点）+ 1202（边），由 tools/extract_taxiways.py 提取成
data/taxiways.json。图是无向的，节点数不多（单机场几百到一千多），
所以最近节点直接线性扫、寻路用"贪心走最直的边"就够了，不需要 A*。

为什么不用最短路：我们要的不是"从 A 到 B 的最短路线"，而是"从机位推出来以后
顺着滑行道往前开一段"，所以每一步挑转弯角度最小、且没走过的边，走成一条
自然的单向前进路线，走到长度上限就停。
"""
from __future__ import annotations

import io
import json
import math
import os


def _hav_m(a, b):
    """两点经纬度距离（米）。"""
    lat1, lon1 = a
    lat2, lon2 = b
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(max(0.0, min(1.0, h))))


def bearing_deg(a, b):
    """从 a 指向 b 的真北方位角（度）。"""
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    dl = lon2 - lon1
    y = math.sin(dl) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def turn_deg(a, b):
    """两个方位角之间的最小转角（度，0~180）。"""
    return abs(((b - a + 180.0) % 360.0) - 180.0)


class Taxiways(object):
    def __init__(self, data=None):
        self.data = data or {}
        self._adj = {}
        for icao, d in self.data.items():
            nodes = d.get("nodes") or []
            adj = {}
            for a, b, _name in d.get("edges") or []:
                if not (0 <= a < len(nodes) and 0 <= b < len(nodes)) or a == b:
                    continue
                pa = (nodes[a][0], nodes[a][1])
                pb = (nodes[b][0], nodes[b][1])
                dist = _hav_m(pa, pb)
                adj.setdefault(a, []).append((b, dist))
                adj.setdefault(b, []).append((a, dist))
            if adj:
                self._adj[icao] = adj

    # ------------------------------------------------------------------ 加载
    @classmethod
    def load(cls, path):
        try:
            if not os.path.isfile(path):
                return cls({})
            with io.open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return cls({})
            return cls(data)
        except Exception:
            return cls({})

    def has(self, icao):
        return bool(icao) and icao.upper() in self._adj

    def airports(self):
        return sorted(self._adj.keys())

    def node_count(self, icao):
        return len(self._adj.get((icao or "").upper(), {}))

    # ------------------------------------------------------------------ 查询
    def nearest_node(self, icao, lat, lon, prefer_dir=None, max_turn=75.0):
        """最近的**有连接**的滑行节点：(距离米, 索引) 或 None。

        prefer_dir 给了就先只在这个方位的扇形里找（推出方向），找不到再退回全向最近，
        这样飞机推出后是"顺着推出方向接上滑行道"，而不是横着穿过整个机坪。
        """
        icao = (icao or "").upper()
        adj = self._adj.get(icao)
        if not adj:
            return None
        nodes = self.data[icao]["nodes"]
        p = (lat, lon)

        def best_in(max_turn_deg):
            best = None
            for idx in adj:
                n = nodes[idx]
                q = (n[0], n[1])
                if prefer_dir is not None and max_turn_deg is not None:
                    if turn_deg(prefer_dir, bearing_deg(p, q)) > max_turn_deg:
                        continue
                d = _hav_m(p, q)
                if best is None or d < best[0]:
                    best = (d, idx)
            return best

        if prefer_dir is not None:
            got = best_in(max_turn)
            if got:
                return got
        return best_in(None)

    def node_pos(self, icao, idx):
        nodes = self.data[(icao or "").upper()]["nodes"]
        return (nodes[idx][0], nodes[idx][1])

    def path(self, icao, start_idx, max_m, first_dir=None):
        """从 start_idx 沿滑行道往前走 max_m 米，返回点序列（含起点）。

        first_dir 给了就优先朝这个方位出发（推出方向），否则挑最直的边。
        走成简单路径（不重复节点），避免在两条边之间来回横跳。
        """
        icao = (icao or "").upper()
        adj = self._adj.get(icao)
        nodes = (self.data.get(icao) or {}).get("nodes") or []
        if not adj or not (0 <= start_idx < len(nodes)):
            return []

        pts = [self.node_pos(icao, start_idx)]
        cur = start_idx
        visited = {cur}
        travelled = 0.0
        prev_dir = first_dir

        while travelled < max_m:
            best = None
            for nbr, dist in adj.get(cur, ()):
                if nbr in visited:
                    continue
                brg = bearing_deg(self.node_pos(icao, cur), self.node_pos(icao, nbr))
                turn = 0.0 if prev_dir is None else turn_deg(prev_dir, brg)
                if turn > 105.0:          # 超过 105° 基本是掉头/岔口，不走
                    continue
                score = (round(turn, 1), -round(dist, 1))
                if best is None or score < best[0]:
                    best = (score, nbr, brg, dist)
            if best is None:
                break
            _score, nbr, brg, dist = best
            travelled += dist
            prev_dir = brg
            cur = nbr
            visited.add(nbr)
            pts.append(self.node_pos(icao, cur))
        return pts
