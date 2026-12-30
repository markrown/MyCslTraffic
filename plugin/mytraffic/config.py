# -*- coding: utf-8 -*-
"""配置读取。

支持 config.toml（自带轻量解析器，不依赖 tomllib，兼容 XPPython3 自带 Python 版本）
以及 config.json（结构完全一致，任选其一）。

设计原则：缺字段自动落默认值，配置写错不致命，只记日志。
"""
from __future__ import annotations

import json
import os

# ---------------------------------------------------------------- 默认配置
DEFAULTS = {
    "general": {
        # 出厂默认不启动：进游戏先什么都不装，用户点菜单「总开关：恢复全部效果」才动。
        # 多人连飞（VATSIM/IVAO 等）时这插件会和联机交通抢机位/TCAS，必须让它默认关着。
        "start_enabled": False,
    },
    "traffic": {
        "level": "medium",              # low / medium / high / ultra
        "min_keep": 5,                  # 保底数量：不足则用 fallback 池补
        "update_interval_sec": 0.5,     # 刷新间隔
        "max_instances_hard": 35,       # 硬上限，任何情况下不超过
        "levels": {                     # 四档流量上限
            "low": 5,
            "medium": 15,
            "high": 25,
            "ultra": 35,
        },
        "airport_detect_nm": 15.0,      # 距机场多近算"在该机场"
        "only_when_near_airport": False, # True 则远离所有机场时不显示交通
        "gate_nearby": True,            # 地面飞机停到离你最近的空机位（关掉则用池里写死的机位）
        "gate_group_exclusive": True,   # 313L / 313R 这类同一物理机位的两侧，只停一架
        "gate_alt_offset_ft": 0.0,      # 地面飞机高度微调：正值抬高（比如机坪看着埋了就填 3~5）
        "gate_min_player_m": 55.0,      # 离玩家小于这个距离的机位不分配（防止 AI 压在玩家身上）
        "gate_min_sep_m": 50.0,         # AI 两两之间的最小中心距（宽体翼展 60 m 也够）
        "gate_ignore_hours": True,      # 停机位上的飞机不按 active_hour 消失（夜里机坪也该有飞机）
        "taxi": {                       # 机坪滑出：往后推出 → 转向 → 沿滑行道中心线走一段
            "enable": True,
            "count": 1,                 # 每个机场让几架动起来（0 = 全部静止）
            "pushback_m": 25.0,         # 往后倒车推出多远（米），机头朝向不动
            "pushback_mps": 0.8,        # 倒车速度（拖车很慢）
            "turn_radius_m": 9.0,       # 向前滑行时前轮转向半径（米）
            "turn_dps": 25.0,           # 角速度上限（度/秒）
            "lookahead_m": 8.0,         # 追点前视距离（米）
            "taxi_m": 300.0,            # 接上滑行线后走多远（米）
            "taxi_mps": 2.5,            # 滑行速度（约 5 节）
        "depart_taxi_mps": 6.5,     # 去起飞时滑几公里，按约 13 节走（不然要滑二十分钟）
        "arrive_taxi_mps": 7.0,     # 落地脱离后滑进机位，按约 14 节走
        },
        "gate_quota": {                 # 每档至少保证几架停在机场地面（用 apt.dat 真实机位）
            "low": 4,
            "medium": 6,
            "high": 9,
            "ultra": 12,
        },
        "gate_cap": {                   # 地面也别堆太多，超出的换成空中的（总数不变）
            "low": 5,
            "medium": 9,
            "high": 12,
            "ultra": 15,
        },
        "gate_far": {                   # 中档及以上：分几架停到离你几百米外的机位上
            "enable": True,             # 全部飞机都挤在眼前 = 机坪像展台，没有纵深
            "min_m": 250.0,             # 离你至少这么远才算"远处的机位"（米）
            "max_m": 1000.0,            # 再远就不安排（1 km 外已经看不清，等于白摆）
            "count_by_level": {         # 每档安排几架在远处
                "low": 0,               # 低档只留眼前几架，最省性能
                "medium": 3,
                "high": 5,
                "ultra": 7,
            },
            "keep_near": 2,             # 近处至少留几架（否则窗外又空了）
        },
    },
    "range": {
        "enable": True,
        "strict": False,                # True = 超出档位半径的航班直接不显示
        # 30 nm：五边按 5 NM 一架铺开之后，队头 3 nm 起的 3/8/13/18/23/28 nm 正好排 6 架；
        # 卡在 20 nm 只剩 3 架进近，落地循环会接不上（详见 config.toml 同名项）
        "hard_cut_nm": 30.0,            # 硬上限：离你超过这个距离的航班一律不选，任何档位都一样
        "range_by_level": {             # 各档位的显示半径（海里）
            "low": 8,
            "medium": 12,
            "high": 16,
            "ultra": 20,
        },
    },
    "labels": {
        "map": True,                    # 在默认地图（M 键）上给每架 AI 飞机画航班号标签
        "screen": True,                 # 座舱/外部视野里的航班号浮字（3D 投影到屏幕）
        "screen_max_nm": 20.0,          # 浮字只画这个距离以内的
        "screen_max_labels": 25,        # 一屏最多写几架（按离玩家最近优先）
    },
    "tcas": {
        # 把 AI 飞机喂成 X-Plane 的 TCAS 交通目标（G1000 / 地图 / 交通仪表上能看到）。
        # 默认关：打开要先抢 AI 飞机控制权，会和 VATSIM/IVAO 这类联机插件冲突，
        # 由用户自己决定要不要开（菜单里一键切）。
        "enable": False,
    },
    "radar": {
        # 雷达窗口：以本机为中心、正北朝上的方形画布。
        # 半径 35 nm 铺满半个画布，同心圆每 ring_nm 一圈（5 nm → 5/10/…/35 共 7 圈）。
        "enable": False,                # 默认不弹窗，菜单里一键打开
        "radius_nm": 35.0,              # 画布半径（海里）
        "ring_nm": 5.0,                 # 同心圆间隔（海里）
        "width": 440,                   # 窗口宽（XP 像素）
        "height": 500,                  # 窗口高（含两行表头 + 一行说明）
        "heading_line": True,           # 每个目标画一条 18 px 的航向线
        "show_route": True,             # 第三行标注显示航线（ZUUU-ZULI）
        "max_labels": 20,               # 最多给几个目标写字（多了会糊）
    },
    "circuit": {
        # 起降循环：让用户真的看到"落地"和"起飞"。
        # 进近沿跑道延长线 3° 下来 → 接地 → 减速滑跑 → 脱离 → 滑到机位停住；
        # 离场从机位推出 → 滑到跑道口 → 对正 → 滑跑 → 抬轮 → 爬出去 despawn_nm 消失。
        # 同一时刻只允许一架占跑道（没有排队/ATC，简化实现）。
        "enable": True,
        "despawn_nm": 40.0,             # 离机场这么远就销毁（用户定 40 海里）
        "gap_s": 12.0,                  # 一次起降结束后隔几秒再放下一架
        "approach_speed_kt": 190.0,     # 五边前段巡航进近速度
    },
    "scoring": {
        "cn_airline_bonus": 40,
        "state_bonus": {
            "approach": 25,
            "departure": 20,
            "gate": 10,
            "overfly": 5,
        },
        "near_bonus_max": 12,
        "csl_matched_bonus": 30,
        "csl_missing_penalty": -20,
        "out_of_range_penalty": -80,
    },
    "csl": {
        # 相对 X-Plane 根目录，也可以是绝对路径
        "search_dirs": [
            "Resources/CSL",
            "Custom Data/CSL",
            "Aircraft/CSL",
        ],
        "manual_map": "rules/manual_map.json",
        "fallback_obj": "",             # 可选：通用客机 obj 绝对/相对路径
        "reload_on_start": True,
    },
    "pool": {
        "dir": "flight_pools",
        "fallback_file": "fallback_pool.json",
    },
    "routes": {
        # 起讫机场：每条航班知道自己从哪来、到哪去
        "enable": True,             # False = 完全不看起讫（方位回到纯随机）
        "affect_bearing": True,     # True = 进近/离场的方位由起讫决定
        "auto_for_legacy": True,    # 池里没填起讫时按呼号派生（只算方位，不改池文件）
    },
    "log": {
        "verbose": True,
        "log_csl_miss": True,
        "log_file": "logs/mytraffic.log",
    },
}


# ------------------------------------------------------------ 轻量 TOML 解析
def _split_top(s, sep=","):
    """按分隔符切分，忽略引号与括号内部的逗号。"""
    out, buf, depth, quote = [], [], 0, None
    for ch in s:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
            buf.append(ch)
            continue
        if ch in "[{(":
            depth += 1
        elif ch in "]})":
            depth -= 1
        if ch == sep and depth == 0:
            out.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        out.append(tail)
    return out


def _parse_value(s):
    s = s.strip()
    if not s:
        return ""
    c = s[0]
    if c in "\"'":
        end = s.find(c, 1)
        return s[1:end] if end > 0 else s[1:]
    if c == "[":
        inner = s[1:-1] if s.rstrip().endswith("]") else s[1:]
        return [_parse_value(x) for x in _split_top(inner) if x.strip()]
    if c == "{":
        inner = s[1:-1] if s.rstrip().endswith("}") else s[1:]
        d = {}
        for part in _split_top(inner):
            if "=" not in part and ":" not in part:
                continue
            k, v = part.split("=", 1) if "=" in part else part.split(":", 1)
            d[k.strip().strip("\"'")] = _parse_value(v)
        return d
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    try:
        if any(x in s for x in (".", "e", "E")):
            return float(s)
        return int(s)
    except ValueError:
        return s


def _strip_comment(line):
    """去掉行内注释（引号内的 # 不算注释）。"""
    buf, quote = [], None
    for ch in line:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
            buf.append(ch)
            continue
        if ch == "#":
            break
        buf.append(ch)
    return "".join(buf).strip()


def _bracket_balance(s):
    """引号外的括号净深度，用于判断多行数组是否还没写完。"""
    depth, quote = 0, None
    for ch in s:
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
            continue
        if ch in "[{(":
            depth += 1
        elif ch in "]})":
            depth -= 1
    return depth


def parse_toml(text):
    """解析本项目用到的 TOML 子集：section / key=value / 数组 / 内联表 / 注释。

    支持多行数组和跨行内联表（先按括号深度把续行拼成一行再解析），
    这样 config.toml 里数组可以写一行一个元素、还能带行尾注释。
    """
    root = {}
    cur = root

    # 第一步：把跨行数组拼接成单行
    lines = []
    buf = None
    for raw in text.splitlines():
        s = _strip_comment(raw)
        if buf is None:
            if s and "=" in s and _bracket_balance(s) > 0:
                buf = s
                continue
            lines.append(s)
        else:
            buf = (buf + " " + s).strip()
            if _bracket_balance(buf) <= 0:
                lines.append(buf)
                buf = None
    if buf:
        lines.append(buf)

    # 第二步：逐行解析
    for line in lines:
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            path = line[1:-1].strip().strip('"')
            cur = root
            for seg in path.split("."):
                seg = seg.strip()
                if not seg:
                    continue
                nxt = cur.setdefault(seg, {})
                if not isinstance(nxt, dict):
                    nxt = {}
                    cur[seg] = nxt
                cur = nxt
            continue
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        cur[k.strip().strip('"')] = _parse_value(v)
    return root


# --------------------------------------------------------------- 合并与读取
def _deep_merge(base, extra):
    """把 extra 覆盖到 base 上（返回新字典，不改原对象）。"""
    out = dict(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(plugin_dir):
    """读取插件目录下的 config.toml / config.json，返回 (配置字典, 来源文件名)。"""
    for name in ("config.toml", "config.json"):
        path = os.path.join(plugin_dir, name)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except OSError:
            continue
        try:
            data = parse_toml(text) if name.endswith(".toml") else json.loads(text)
        except Exception:
            data = {}
        return _deep_merge(DEFAULTS, data if isinstance(data, dict) else {}), name
    return dict(DEFAULTS), "(内置默认)"


def level_limit(cfg, level=None):
    """取当前档位的飞机数量上限。"""
    levels = cfg["traffic"].get("levels", {})
    lv = (level or cfg["traffic"].get("level") or "medium").strip().lower()
    if lv not in levels:
        lv = "medium"
    limit = int(levels.get(lv, 15))
    hard = int(cfg["traffic"].get("max_instances_hard", 35))
    return max(1, min(limit, hard))


def range_nm(cfg, level=None):
    """取当前档位的显示半径（海里）。"""
    rb = cfg["range"].get("range_by_level", {})
    lv = (level or cfg["traffic"].get("level") or "medium").strip().lower()
    return float(rb.get(lv, rb.get("medium", 20)))
