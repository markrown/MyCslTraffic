# -*- coding: utf-8 -*-
"""滑行道网络：让地面飞机真的沿 apt.dat 里的滑行中心线走，而不是朝某个方向凭空挪。

数据来自 apt.dat 的 1201（节点）+ 1202（边），由 tools/extract_taxiways.py 提取成
data/taxiways.json。图是无向的，节点数不多（单机场几百到一千多），
所以最近节点直接线性扫；固定目标的路线用 ``route()`` 的 Dijkstra 最短路。

``path()`` 只保留给"不知道目标节点、顺着滑行道往前开一段"的兜底（例如没有
跑道数据的机场），它按转弯角度贪心走、走到长度上限就停；离场滑到跑道口和
落地进机位都必须用 ``route()``，否则贪心会在岔口绕远、到不了真正目标。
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
        # 不含跑道中线边的纯滑行道图：离场寻路用它，避免把跑道当滑行道走
        self._adj_taxi = {}
        for icao, d in self.data.items():
            nodes = d.get("nodes") or []
            adj = {}
            adj_taxi = {}
            for a, b, _name in d.get("edges") or []:
                if not (0 <= a < len(nodes) and 0 <= b < len(nodes)) or a == b:
                    continue
                pa = (nodes[a][0], nodes[a][1])
                pb = (nodes[b][0], nodes[b][1])
                dist = _hav_m(pa, pb)
                adj.setdefault(a, []).append((b, dist))
                adj.setdefault(b, []).append((a, dist))
                # 跑道中心线的边名就是跑道号（如 02L/20R），带 "/" 的都不是滑行道
                if "/" not in str(_name or ""):
                    adj_taxi.setdefault(a, []).append((b, dist))
                    adj_taxi.setdefault(b, []).append((a, dist))
            if adj:
                self._adj[icao] = adj
            if adj_taxi:
                self._adj_taxi[icao] = adj_taxi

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

    def nearest_taxi_entry(self, icao, lat, lon, ref_hdg, max_lateral_m=10.0):
        """离场跑道入口：最近、有纯滑行道边相连、且贴着跑道中线的节点。

        为什么不用 nearest_node：跑道中线节点之间也有边，最近点可能只能沿跑道
        中线到达（等于从跑道中段倒着滑回入口）。入口必须是联络道接上跑道的点，
        所以只认纯滑行道图里的节点，并要求横向落在跑道中线附近。
        """
        icao = (icao or "").upper()
        adj = self._adj_taxi.get(icao)
        nodes = (self.data.get(icao) or {}).get("nodes") or []
        if not adj or not nodes:
            return None
        best = None
        for idx in adj:
            n = nodes[idx]
            p = (n[0], n[1])
            d = _hav_m((float(lat), float(lon)), p)
            if ref_hdg is not None and max_lateral_m is not None:
                brg = bearing_deg((float(lat), float(lon)), p)
                off = math.radians(((brg - float(ref_hdg) + 540.0) % 360.0) - 180.0)
                if abs(d * math.sin(off)) > float(max_lateral_m):
                    continue
            if best is None or d < best[0]:
                best = (d, idx)
        return best

    def nodes_ahead(self, icao, lat, lon, prefer_dir, max_turn=55.0, max_m=1600.0):
        """机头前方扇形里所有**有连接**的节点：[(距离米, 索引, 偏离角)]，按距离升序。

        滑跑挑脱离口用。只给"最近的一个"不够：离我们最近的那个节点常常是跑道旁边
        平行滑行道上跟我们并排的那一个（偏离 90°，真机不会从那儿拐出去），
        要"尽量早脱离"，得把前方一串口都拿出来，按刹车距离比谁够得着。
        """
        icao = (icao or "").upper()
        adj = self._adj.get(icao)
        if not adj:
            return []
        nodes = self.data[icao]["nodes"]
        p = (lat, lon)
        out = []
        for idx in adj:
            n = nodes[idx]
            q = (n[0], n[1])
            off = turn_deg(prefer_dir, bearing_deg(p, q)) if prefer_dir is not None else 0.0
            if prefer_dir is not None and off > float(max_turn):
                continue
            d = _hav_m(p, q)
            if d > float(max_m):
                continue
            out.append((d, idx, off))
        out.sort(key=lambda r: r[0])
        return out

    def node_pos(self, icao, idx):
        nodes = self.data[(icao or "").upper()]["nodes"]
        return (nodes[idx][0], nodes[idx][1])

    def neighbors(self, icao, idx):
        """节点 idx 的邻居：[(邻居下标, 距离米)]，孤立节点给空表。"""
        return list(self._adj.get((icao or "").upper(), {}).get(idx, ()))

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

    def route(self, icao, start_idx, target_node, avoid_runway=False):
        """start_idx 到 target_node 的**最短路**（按边长加权），返回点序列（含两端）。

        为什么要有它：`path()` 是"挑最直的边一直走 max_m 米"，只负责"往前滑一段"。
        落地机进机位用它的时候，走完这段预算剩下的路就交给了 `connect` 直线——
        双流实测那条直线有 3.3 km，直接斜穿机坪（离滑行道最远 85 m）。
        进机位得走"真路线"：最短路一路到机位旁边的那个节点，最后那十几米才是直线。
        """
        icao = (icao or "").upper()
        # 离场必须走纯滑行道图：跑道中线边虽然也是图里的边，但借用它会从跑道
        # 中段切入、再沿跑道倒着滑回入口，画面上就是进跑道后掉头。
        adj = (self._adj_taxi if avoid_runway else self._adj).get(icao)
        nodes = (self.data.get(icao) or {}).get("nodes") or []
        if not adj or not (0 <= start_idx < len(nodes)) or target_node is None:
            return []
        if start_idx == target_node:
            return [self.node_pos(icao, start_idx)]
        if target_node not in adj:
            return []

        import heapq

        best = {start_idx: 0.0}
        prev = {}
        heap = [(0.0, start_idx)]
        done = set()
        while heap:
            cost, cur = heapq.heappop(heap)
            if cur in done:
                continue
            done.add(cur)
            if cur == target_node:
                break
            for nbr, dist in adj.get(cur, ()):
                if nbr in done:
                    continue
                nc = cost + float(dist)
                if nc < best.get(nbr, 1e18):
                    best[nbr] = nc
                    prev[nbr] = cur
                    heapq.heappush(heap, (nc, nbr))
        if target_node not in best:
            return []
        chain = [target_node]
        while chain[-1] != start_idx:
            chain.append(prev[chain[-1]])
        chain.reverse()
        return [self.node_pos(icao, i) for i in chain]
