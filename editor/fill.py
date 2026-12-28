# -*- coding: utf-8 -*-
"""航班池随机填充：给某个机场池"造"出若干条能直接进游戏的航班。

为什么单独成一个模块：生成规则要能脱离 Tkinter 单独跑自检（tools/check_fill.py），
所以这里只有纯函数，不碰界面、不写文件。

三条硬约束（每条都是踩过的坑）：
1. **机型必须是该航司在本机 CSL 里真实有涂装的那一款**。否则游戏里要么降级成别家
   涂装（"川航的飞机顶着澳门航空涂装"），要么直接不出现。素材只从三处取：
   插件写好的 logs/csl_index.json、编辑器现扫的索引、已有池里出现过的 (航司,机型)
   组合——绝不凭空猜航司配什么机型。
2. **呼号全局唯一**：同池已有的号 + 本次生成的号都不能撞，撞了后一条会盖掉前一条。
3. **时段起止不能相同**（validate 判"永不出现"）；地面航班时段收在 6-23 更像真的。
"""
from __future__ import annotations

import json
import os
import random

# 各状态的合理区间（和 tools/seed_pools.py 保持一致，改一处记得改另一处）
#   dist_nm: 到机场参考点的距离；agl: 离地高度；hours: 出现时段；speed: 地速
STATE_SPREAD = {
    "approach": {"dist": (6.0, 13.0), "agl": (2200, 5200), "hours": (0, 24), "speed": 180},
    "departure": {"dist": (2.0, 5.5), "agl": (1500, 4200), "hours": (0, 24), "speed": 160},
    "gate": {"dist": (0.25, 0.8), "agl": (0, 0), "hours": (6, 23), "speed": 0},
    "overfly": {"dist": (9.0, 15.0), "agl": (18000, 24000), "hours": (0, 24), "speed": 430},
}

# 配比：地面要够（进游戏第一眼就能看见），进近略多，飞越少量
STATE_WEIGHTS = (("gate", 32), ("approach", 30), ("departure", 22), ("overfly", 16))

# 挑机型时的偏好顺序：常见窄体在前，宽体在后（挑不到就用该航司任一款）
TYPE_PREF = ("A320", "A321", "A319", "A20N", "A21N", "B738", "B739", "B38M",
             "B77W", "A333", "A332", "B789", "B788", "A359", "B744", "A388")

# 国内机场该出现的主力航司：生成时优先抽这些，别让池里全是外国货运/军机。
# （CSL 包里 1375 家航司，纯均匀随机抽出来会满场 FRF/AT72、@TA/C130）
CN_MAJOR = ("CCA", "CSN", "CES", "CHH", "CSC", "CSZ", "CDG", "CQH", "DKH", "CDC",
            "CGH", "CBJ", "OKA", "GCR", "LKE", "UEA", "TBA", "CHB", "KNA",
            "JYH", "CYN", "HXA", "FZA", "CXA", "CSH", "CSS", "CSX", "CYZ",
            "GJY", "SFJ", "YEH", "RLH", "CKK", "CTJ", "CSG")


# --------------------------------------------------------------- 素材：航司 × 机型
def pairs_from_index(index):
    """从 CSL 索引对象（csl.CslIndex）里取「航司 -> 该航司真有涂装的机型」。"""
    out = {}
    for e in getattr(index, "entries", []) or []:
        airline = getattr(e, "airline", "") or ""
        type_code = getattr(e, "type_code", "") or ""
        if airline and type_code and getattr(e, "objs", None):
            out.setdefault(airline.upper(), set()).add(type_code.upper())
    return {k: sorted(v) for k, v in out.items()}


def load_index_pairs(plugin_dir):
    """读插件运行时写下的 logs/csl_index.json（游戏跑过一次就有，不用手扫）。

    返回 (pairs, 来源说明)；读不到就给空表，由调用方退回别的素材。
    """
    path = os.path.join(plugin_dir, "logs", "csl_index.json")
    if not os.path.isfile(path):
        return {}, ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}, ""
    items = data.get("entries") if isinstance(data, dict) else data
    out = {}
    for e in items or []:
        if not isinstance(e, dict):
            continue
        # 磁盘上的键和内存对象不一样：dump 出来是 type / obj（单数），
        # 内存里是 type_code / objs（列表）。两种都认，别只认一种。
        airline = str(e.get("airline") or "").upper()
        type_code = str(e.get("type_code") or e.get("type") or "").upper()
        objs = e.get("objs") or ([e.get("obj")] if e.get("obj") else [])
        if airline and type_code and objs:
            out.setdefault(airline, set()).add(type_code)
    return {k: sorted(v) for k, v in out.items()}, ("CSL 索引 csl_index.json（%d 家航司）" % len(out))


# 编辑器多半是从项目目录起的，索引却在真机插件目录里，所以这里给几个常见位置兜底。
# 装了别的路径就在「工具 → 扫描 X-CSL 索引」里扫一次，或者设环境变量 XPLANE_ROOT。
XP_ROOT_GUESSES = (
    r"D:\steam\steamapps\common\X-Plane 12",
    r"C:\Program Files (x86)\Steam\steamapps\common\X-Plane 12",
    r"C:\Program Files\Steam\steamapps\common\X-Plane 12",
    r"E:\steam\steamapps\common\X-Plane 12",
    r"D:\X-Plane 12",
    r"C:\X-Plane 12",
)


def guess_xplane_roots(cfg=None):
    """候选 X-Plane 根目录：环境变量 + 常见安装位置 + 配置里写死的绝对 CSL 路径反推。"""
    out = []
    env = os.environ.get("XPLANE_ROOT") or os.environ.get("XPLANE12_ROOT")
    if env:
        out.append(env)
    for root in XP_ROOT_GUESSES:
        out.append(root)
    for d in ((cfg or {}).get("csl", {}) or {}).get("search_dirs") or []:
        d = str(d)
        if os.path.isabs(d) and "Resources" in d:
            root = d.split("Resources")[0].rstrip("\\/")
            if root:
                out.append(root)
    seen, keep = set(), []
    for r in out:
        key = os.path.normcase(os.path.normpath(r))
        if key not in seen:
            seen.add(key)
            keep.append(r)
    return keep


def find_index_pairs(plugin_dir, cfg=None):
    """按优先级找一份可用的 CSL 索引：(pairs, 来源说明, 文件路径)。

    顺序：项目 plugin/logs → 各候选 X-Plane 根下的 MyCslTraffic/logs。
    真机那份是游戏跑过一次后插件自己写的，所以编辑器开箱就有素材，不必先扫。
    """
    pairs, src = load_index_pairs(plugin_dir)
    if pairs:
        return pairs, src, os.path.join(plugin_dir, "logs", "csl_index.json")
    for root in guess_xplane_roots(cfg):
        path = os.path.join(root, "Resources", "plugins", "PythonPlugins",
                            "MyCslTraffic", "logs", "csl_index.json")
        if not os.path.isfile(path):
            continue
        pairs, src = load_index_pairs(os.path.dirname(os.path.dirname(path)))
        if pairs:
            return pairs, src + "（来自 X-Plane 安装目录）", path
    return {}, "", ""


def pairs_from_pools(pool_dir):
    """从已有航班池里收集「航司 -> 机型」组合（没有 CSL 索引时的兜底素材）。"""
    out = {}
    try:
        names = [n for n in os.listdir(pool_dir) if n.endswith(".json")]
    except OSError:
        return {}
    for name in names:
        try:
            with open(os.path.join(pool_dir, name), "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        for f in (data.get("flights") or []):
            airline = str(f.get("airline_icao") or "").upper()
            type_code = str(f.get("ac_type") or "").upper()
            if airline and type_code:
                out.setdefault(airline, set()).add(type_code)
    return {k: sorted(v) for k, v in out.items()}


def merge_pairs(*maps):
    """把几处素材合起来（后面的补前面的，不覆盖）。"""
    out = {}
    for m in maps:
        for airline, types in (m or {}).items():
            if not airline or not types:
                continue
            out.setdefault(airline.upper(), set()).update(
                t.upper() for t in types if t)
    return {k: sorted(v) for k, v in out.items()}


def pick_type(types, rnd):
    """优先常见窄体；该航司一款都没有就返回空串（调用方跳过这家）。"""
    if not types:
        return ""
    cand = [t for t in TYPE_PREF if t in types]
    return rnd.choice(cand if cand else sorted(types))


# --------------------------------------------------------------- 生成
def _spread_states(states):
    """把 (状态, 权重) 展开成可随机抽的列表；空集合给默认配比。"""
    pairs = [(s, int(w)) for s, w in STATE_WEIGHTS if int(w) > 0]
    if states:
        wanted = set(states)
        pairs = [(s, w) for s, w in pairs if s in wanted]
        if not pairs:                       # 只选了默认配比里没有的状态
            pairs = [(s, 1) for s in sorted(wanted)]
    out = []
    for s, w in pairs:
        out.extend([s] * w)
    return out or ["overfly"]


def _clean_pairs(pairs):
    """只留合法航司码（2~3 位字母数字、至少含字母）——CSL 目录名里混着 @TA 这类脏码。"""
    out = {}
    for airline, types in (pairs or {}).items():
        a = str(airline or "").upper()
        if not (2 <= len(a) <= 3) or not a.isalnum() or not any(c.isalpha() for c in a):
            continue
        keep = [str(t).upper() for t in (types or []) if t]
        if keep:
            out[a] = sorted(set(keep))
    return out


def random_flights(icao, existing_callsigns, n, states=None, pairs=None,
                   seed=None, airport_row=None, prefer_airlines=None):
    """造 n 条航班（已 normalize 的 dict，可直接 append 进池）。

    icao / existing_callsigns：当前池的机场码与已占用的呼号（保证不撞号）。
    states：只想生成哪几种状态（None = 用默认配比）。
    pairs：{航司: [机型]}，必须来自真实涂装（见模块头注释）；为空则返回空列表。
    airport_row：(名称, 城市, lat, lon, 标高ft)，用来填默认经纬度/海拔。
    prefer_airlines：优先抽的航司（一般是"这个池里已有的 + 大陆主力"）。
        约 3/4 的航班从这里出，其余从全集随机——既像本地机场，又不至于只剩两三家。
    """
    rnd = random.Random(seed if seed is not None else id(object()))
    pairs = _clean_pairs(pairs)
    if not pairs:
        return []
    airlines = sorted(pairs)
    prefer = [a for a in (str(x).upper() for x in (prefer_airlines or ()))
              if a in pairs]
    if not prefer:
        prefer = [a for a in CN_MAJOR if a in pairs]
    # 优先集合太小时别死磕它，不然整池只有一两家航司
    prefer_p = 0.75 if len(prefer) >= 3 else 0.5
    pool_states = _spread_states(states)
    used = set(existing_callsigns or ())
    counter = {}
    out = []

    for _ in range(max(0, int(n))):
        state = rnd.choice(pool_states)
        spec = STATE_SPREAD.get(state, STATE_SPREAD["overfly"])
        airline = rnd.choice(prefer) if (prefer and rnd.random() < prefer_p) \
            else rnd.choice(airlines)
        ac_type = pick_type(pairs.get(airline) or [], rnd)
        if not ac_type:
            continue

        # 呼号：航司码 + 4 位序号，撞号就往后挪，最多试 200 次
        base = counter.get(airline) or rnd.randint(100, 400)
        callsign = ""
        for _try in range(200):
            base = (base + rnd.randint(1, 40)) % 10000
            cand = "%s%04d" % (airline, base)
            if cand not in used:
                callsign = cand
                break
        if not callsign:
            continue
        counter[airline] = base
        used.add(callsign)

        d0, d1 = spec["dist"]
        a0, a1 = spec["agl"]
        h0, h1 = spec["hours"]
        bearing = round(rnd.uniform(0.0, 360.0), 1)
        dist = round(rnd.uniform(d0, d1), 2)
        agl = float(round(rnd.uniform(a0, a1), -2)) if a1 > a0 else float(a0)

        # 航向：进近对着机场飞（bearing 是"你在机场的哪个方位"，飞机在那边朝机场来）
        if state == "approach":
            heading = round((bearing + 180.0) % 360.0, 1)
            alt = float(round(agl + (airport_row[4] if airport_row else 0.0), 0))
        elif state == "departure":
            heading = bearing
            alt = float(round(agl + (airport_row[4] if airport_row else 0.0), 0))
        elif state == "gate":
            heading = round(rnd.uniform(0.0, 360.0), 1)
            alt = float(airport_row[4]) if airport_row else 0.0
        else:
            heading = round(rnd.uniform(0.0, 360.0), 1)
            alt = float(round(agl + (airport_row[4] if airport_row else 0.0), 0))

        out.append({
            "callsign": callsign,
            "airline_icao": airline,
            "ac_type": ac_type,
            "state": state,
            "active_hour_start": int(h0),
            "active_hour_end": int(h1),
            "anchor": "airport",
            "bearing": bearing,
            "dist_nm": dist,
            "alt_agl_ft": agl if state != "gate" else 0.0,
            "lat": float(airport_row[2]) if airport_row else 0.0,
            "lon": float(airport_row[3]) if airport_row else 0.0,
            "alt_ft": alt,
            "heading": heading,
            "speed_kts": float(spec["speed"]),
            "enabled": True,
            "note": "随机填充",
        })
    return out
