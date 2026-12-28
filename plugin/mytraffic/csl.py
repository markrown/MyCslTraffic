# -*- coding: utf-8 -*-
"""X-CSL 扫描与机型/航司匹配。

做的事：
1. 递归扫描配置里的 CSL 目录，读标准 `xsb_aircraft.txt`，也兼容"只有 obj 文件"的野包；
2. 从条目名（如 B738_CCA / CCA_B738 / B738CCA）推断 ICAO 机型码 + 航司码；
3. 建索引 (机型, 航司) → obj 路径，供插件加载实例；
4. 支持 rules/manual_map.json 人工兜底，优先级最高。

注意：插件只读取用户已装好的 CSL 包，不下载、不改动任何模型文件。
"""
from __future__ import annotations

import json
import os
import re

# --------------------------------------------------------------- ICAO 机型码
TYPE_CODES = {
    # 窄体
    "A318", "A319", "A320", "A321", "A20N", "A21N", "A19N",
    "B733", "B734", "B735", "B736", "B737", "B738", "B739", "B37M", "B38M", "B39M",
    "B712", "B717", "B721", "B722", "B752", "B753",
    "MD82", "MD83", "MD87", "MD88", "MD90", "DC93", "DC95",
    "C919", "AJ27", "AJ28",
    # 宽体
    "A332", "A333", "A337", "A338", "A339", "A342", "A343", "A345", "A346",
    "A359", "A35K", "A388", "A306", "A30B", "A310", "A312",
    "B744", "B748", "B762", "B763", "B764", "B772", "B773", "B77L", "B77W", "B778", "B779",
    "B788", "B789", "B78X", "B741", "B742", "B743",
    "IL96", "IL86", "IL76", "A225", "A124",
    # 支线 / 涡桨
    "CRJ1", "CRJ2", "CRJ7", "CRJ9", "CRJX",
    "E135", "E145", "E170", "E175", "E190", "E195", "E290", "E295",
    "AT72", "AT75", "AT76", "DH8A", "DH8B", "DH8C", "DH8D", "SF34", "J328", "D328",
    "MA60", "MA6H", "Y12", "Y7", "AN24", "AN26", "AN30", "AN32",
    # 通航 / 公务 / 通用
    "C172", "C182", "C206", "C208", "C210", "C25A", "C25B", "C25C", "C510", "C525",
    "C550", "C560", "C56X", "C650", "C680", "C68A", "C700", "C750",
    "PC12", "PC24", "B190", "B350", "BE20", "BE9L", "BE58", "BE36",
    "PA28", "PA31", "PA34", "PA46", "SR22", "DA40", "DA42", "TBM8", "TBM9",
    "LJ35", "LJ45", "LJ60", "LJ75", "GLF4", "GLF5", "GLF6", "GLEX", "G550", "G650",
    "E50P", "E55P", "E545", "FA7X", "FA8X", "F900", "F2TH", "H25B", "CL30", "CL35", "CL60",
    "A400", "C130", "C17", "B52",
}

# ------------------------------------------------- ICAO 三字码 → (IATA, 中文名)
AIRLINES = {
    # -------- 中国大陆
    "CCA": ("CA", "中国国航"), "CSN": ("CZ", "南方航空"), "CES": ("MU", "东方航空"),
    "CHH": ("HU", "海南航空"), "CXA": ("MF", "厦门航空"), "CSC": ("3U", "四川航空"),
    "CSZ": ("ZH", "深圳航空"), "CDG": ("SC", "山东航空"), "CSH": ("FM", "上海航空"),
    "GCR": ("GS", "天津航空"), "CHB": ("PN", "西部航空"), "CDC": ("GJ", "长龙航空"),
    "OKA": ("BK", "奥凯航空"), "CQH": ("9C", "春秋航空"), "DKH": ("HO", "吉祥航空"),
    "UEA": ("EU", "成都航空"), "TBA": ("TV", "西藏航空"), "QDA": ("QW", "青岛航空"),
    "CBJ": ("NS", "河北航空"), "CGZ": ("GY", "多彩贵州"), "CGH": ("GT", "桂林航空"),
    "CBG": ("GX", "北部湾航空"), "LKE": ("8L", "祥鹏航空"), "JYH": ("AQ", "九元航空"),
    "KNA": ("KY", "昆明航空"), "CJX": ("RY", "江西航空"), "HXA": ("G5", "华夏航空"),
    "CUH": ("UQ", "乌鲁木齐航空"), "FZA": ("FU", "福州航空"), "CSJ": ("", "中国货运航"),
    "CYZ": ("", "中国邮政航空"), "CFA": ("", "中国货运"),
    # -------- 港澳台
    "CPA": ("CX", "国泰航空"), "HDA": ("UO", "香港快运"), "CRK": ("HX", "香港航空"),
    "CAL": ("CI", "中华航空"), "EVA": ("BR", "长荣航空"), "MDA": ("AE", "华信航空"),
    "AMU": ("NX", "澳门航空"),
    # -------- 亚太
    "ANA": ("NH", "全日空"), "JAL": ("JL", "日本航空"), "APJ": ("MM", "乐桃"),
    "KAL": ("KE", "大韩航空"), "AAR": ("OZ", "韩亚航空"), "JJA": ("7C", "济州航空"),
    "SIA": ("SQ", "新加坡航空"), "SLK": ("TR", "酷航"), "MAS": ("MH", "马来西亚航空"),
    "AXM": ("AK", "亚航"), "CEB": ("5J", "宿务太平洋"), "PAL": ("PR", "菲律宾航空"),
    "GIA": ("GA", "印尼鹰航"), "LNI": ("JT", "狮航"), "THA": ("TG", "泰国航空"),
    "TVJ": ("VZ", "泰越捷"), "HVN": ("VN", "越南航空"), "VJC": ("VJ", "越捷"),
    "AIC": ("AI", "印度航空"), "IGO": ("6E", "靛蓝航空"), "CPA2": ("", ""),
    "QFA": ("QF", "澳洲航空"), "ANZ": ("NZ", "新西兰航空"), "JST": ("JQ", "捷星"),
    # -------- 中东 / 欧洲 / 美洲
    "UAE": ("EK", "阿联酋航空"), "ETD": ("EY", "阿提哈德"), "QTR": ("QR", "卡塔尔航空"),
    "SVA": ("SV", "沙特航空"), "THY": ("TK", "土耳其航空"), "ELY": ("LY", "以色列航空"),
    "DLH": ("LH", "汉莎航空"), "AFR": ("AF", "法国航空"), "KLM": ("KL", "荷兰航空"),
    "BAW": ("BA", "英国航空"), "VIR": ("VS", "维珍大西洋"), "SWR": ("LX", "瑞士航空"),
    "AUA": ("OS", "奥地利航空"), "IBE": ("IB", "西班牙国家航空"), "AZA": ("AZ", "意大利航空"),
    "SAS": ("SK", "北欧航空"), "FIN": ("AY", "芬兰航空"), "AFL": ("SU", "俄罗斯航空"),
    "SBI": ("S7", "西伯利亚航空"), "LOT": ("LO", "波兰航空"), "CSA": ("OK", "捷克航空"),
    "TAP": ("TP", "葡萄牙航空"), "NAX": ("DY", "挪威航空"), "RYR": ("FR", "瑞安航空"),
    "EZY": ("U2", "易捷航空"), "WZZ": ("W6", "维兹航空"),
    "UAL": ("UA", "美联航"), "AAL": ("AA", "美国航空"), "DAL": ("DL", "达美航空"),
    "SWA": ("WN", "西南航空"), "JBU": ("B6", "捷蓝航空"), "ACA": ("AC", "加拿大航空"),
    "AMX": ("AM", "墨西哥航空"), "LAN": ("LA", "智利航空"), "TAM": ("JJ", "巴西天马"),
    "ETH": ("ET", "埃塞俄比亚航空"), "KQA": ("KQ", "肯尼亚航空"), "MSR": ("MS", "埃及航空"),
    "SAA": ("SA", "南非航空"), "RAM": ("AT", "摩洛哥航空"),
}

# 反向表：IATA 二字码 → ICAO 三字码
_IATA_TO_ICAO = {}
for _icao, (_iata, _name) in AIRLINES.items():
    if _iata and len(_iata) <= 3:
        _IATA_TO_ICAO.setdefault(_iata.upper(), _icao)

ALL_AIRLINE_CODES = set(AIRLINES) | set(_IATA_TO_ICAO)

CN_AIRLINE_ICAO = {
    "CCA", "CSN", "CES", "CHH", "CXA", "CSC", "CSZ", "CDG", "CSH", "GCR", "CHB", "CDC",
    "OKA", "CQH", "DKH", "UEA", "TBA", "QDA", "CBJ", "CGZ", "CGH", "CBG", "LKE", "JYH",
    "KNA", "CJX", "HXA", "CUH", "FZA", "CSJ", "CYZ", "CFA", "CPA", "HDA", "CRK", "CAL",
    "EVA", "MDA", "AMU",
}


def normalize_airline(code):
    """把 CA / CCA / ca 统一成 ICAO 三字码；认不出就原样返回大写。"""
    c = (code or "").strip().upper()
    if not c:
        return ""
    if c in AIRLINES:
        return c
    if c in _IATA_TO_ICAO:
        return _IATA_TO_ICAO[c]
    return c


def airline_label(code):
    """航司展示名，如 '国航(CCA/CA)'；认不出返回原码。"""
    icao = normalize_airline(code)
    if icao in AIRLINES:
        iata, name = AIRLINES[icao]
        return "%s(%s%s)" % (name, icao, "/" + iata if iata else "")
    return code or "?"


def is_cn_airline(code):
    return normalize_airline(code) in CN_AIRLINE_ICAO


# --------------------------------------------------------------- 名称推断
_TOK_SPLIT = re.compile(r"[^A-Z0-9]+")


def _tokens(name):
    return [t for t in _TOK_SPLIT.split((name or "").upper()) if t]


def infer_codes(name):
    """从 CSL 条目名推断 (机型码, 航司ICAO三字码)，认不出返回 None。"""
    type_code, airline = None, None
    toks = _tokens(name)

    for tok in toks:
        if not type_code and tok in TYPE_CODES:
            type_code = tok
        if not airline and tok in ALL_AIRLINE_CODES:
            airline = normalize_airline(tok)

    # 长串拆分：B738CCA / A320CCA / B738CFMCCA 这类
    if not type_code or not airline:
        for tok in toks:
            if len(tok) < 3:
                continue
            if not type_code:
                for length in (4, 3):
                    if len(tok) >= length and tok[:length] in TYPE_CODES:
                        type_code = tok[:length]
                        break
                if not type_code:
                    for length in (4, 3):
                        for i in range(0, min(4, len(tok) - length + 1)):
                            cand = tok[i:i + length]
                            if cand in TYPE_CODES:
                                type_code = cand
                                break
                        if type_code:
                            break
            if not airline:
                for length in (3, 2):
                    if len(tok) >= length and tok[-length:] in ALL_AIRLINE_CODES:
                        airline = normalize_airline(tok[-length:])
                        break
            if not airline:
                for length in (3, 2):
                    for i in range(len(tok) - length + 1):
                        cand = tok[i:i + length]
                        if cand in ALL_AIRLINE_CODES:
                            airline = normalize_airline(cand)
                            break
                    if airline:
                        break
    return type_code, airline


# --------------------------------------------------------------- xsb 解析
def _parse_xsb(path):
    """解析 xsb_aircraft.txt。

    返回块列表：[{"name":.., "type":.., "airline":.., "objs":[obj 引用,...]}]

    兼容几种常见写法（IVAO/Bluebell 系包是关键目标）：
        EXPORT_NAME B738                  ← 默认机型码
        OBJ8_AIRCRAFT B738_B738AAL        ← 开始一个条目
        OBJ8 SOLID YES B738:B738fan.obj   ← 部件 1（包名:文件）
        OBJ8 SOLID YES B738\\B738fa_AAL.obj ← 部件 2（包名\\文件）
        AIRLINE B738 AAL                  ← 机型 + 航司码（比文件名可靠）
        LIVERY B738 AAL WL                ← 同样给机型 + 航司码 + 涂装变体
    """
    out = []
    export_name = ""
    cur = None

    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
    except OSError:
        return out

    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        head = parts[0].upper()

        if head == "EXPORT_NAME":
            if len(parts) > 1:
                export_name = parts[1]
            continue

        if head in ("OBJ8_AIRCRAFT", "OBJ7_AIRCRAFT", "AIRCRAFT", "OBJ8_AIRCRAFT_LIGHT"):
            cur = {"name": parts[1] if len(parts) > 1 else "",
                   "type": export_name, "airline": "", "objs": []}
            out.append(cur)
            for tok in parts[2:]:
                if tok.lower().endswith(".obj"):
                    cur["objs"].append(tok)
            continue

        if cur is None:
            continue

        if head in ("OBJ8", "OBJ7", "OBJ"):
            for tok in parts[1:]:
                if tok.lower().endswith(".obj"):
                    cur["objs"].append(tok)
            continue

        if head in ("AIRLINE", "LIVERY"):
            if len(parts) > 1 and parts[1]:
                cur["type"] = parts[1]
            if len(parts) > 2 and parts[2]:
                cur["airline"] = parts[2]
            continue

    return out


def _resolve_obj(base_dir, tok):
    """把 xsb 里的 obj 引用解析成真实路径（找不到返回 ''）。

    处理三种前缀写法：
        B738:B738fan.obj        → base_dir/B738fan.obj
        B738\\B738fa_AAL.obj    → base_dir/B738fa_AAL.obj
        B738/B738fa_AAL.obj     → base_dir/B738fa_AAL.obj
    包名前缀等于当前目录名时丢掉，否则按原样拼。最后做一次大小写不敏感兜底。
    """
    raw = (tok or "").strip()
    if not raw:
        return ""
    segs = [s for s in re.split(r"[:\\/]+", raw) if s]
    if not segs:
        return ""
    base_name = os.path.basename(os.path.normpath(base_dir)).upper()

    cands = []
    if len(segs) > 1 and segs[0].upper() == base_name:
        cands.append(os.path.join(base_dir, *segs[1:]))
    cands.append(os.path.join(base_dir, *segs))
    cands.append(os.path.join(base_dir, segs[-1]))

    for c in cands:
        if os.path.isfile(c):
            return os.path.normpath(c)

    target = segs[-1].lower()
    try:
        for fn in os.listdir(base_dir):
            if fn.lower() == target:
                return os.path.normpath(os.path.join(base_dir, fn))
    except OSError:
        pass
    return ""


class CslEntry(object):
    """一个 CSL 涂装条目。

    注意：IVAO/Bluebell 系的一个条目由多个 obj 部件叠加而成（机身 + 涂装层），
    所以这里存 objs 列表，插件会为每个 obj 建一个实例、位置姿态完全重合。
    """
    __slots__ = ("name", "objs", "type_code", "airline", "source")

    def __init__(self, name, objs, type_code, airline, source):
        self.name = name
        self.objs = list(objs or [])
        self.type_code = type_code
        self.airline = airline
        self.source = source

    @property
    def obj(self):
        """主 obj（第一个部件），给只看单个文件的场合用。"""
        return self.objs[0] if self.objs else ""

    def __repr__(self):
        return "CslEntry(%s|%s, %d parts)" % (self.type_code, self.airline, len(self.objs))


class CslIndex(object):
    """CSL 索引：按 (机型, 航司) 查 obj 路径。"""

    def __init__(self):
        self.entries = []
        self.by_key = {}
        self.by_type = {}
        self.manual = {}
        self.fallback_obj = ""
        self.error = ""
        self.scanned_dirs = []

    # ---- 建索引
    def add(self, entry):
        if not entry.objs:
            return
        self.entries.append(entry)
        t = (entry.type_code or "").upper()
        a = normalize_airline(entry.airline or "") or ""
        if t:
            self.by_type.setdefault(t, []).append(entry)
            self.by_key.setdefault((t, a), []).append(entry)

    def load_manual(self, path):
        if not path or not os.path.isfile(path):
            return 0
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except Exception as exc:
            self.error = "manual_map 解析失败: %s" % exc
            return 0
        cnt = 0
        for key, val in (data or {}).items():
            if key.startswith("_"):          # 说明/示例行不算映射
                continue
            if not isinstance(val, str) or not val.strip():
                continue
            self.manual[key.strip()] = val.strip()
            cnt += 1
        return cnt

    # ---- 匹配
    def match_entry(self, type_code, airline):
        """返回 CslEntry（含全部 obj 部件），找不到返回 None。"""
        t = (type_code or "").strip().upper()
        a = normalize_airline(airline)
        raw_a = (airline or "").strip().upper()

        # 1) 人工映射精确命中，优先级最高
        for key in ("%s|%s" % (t, a), "%s|%s" % (t, raw_a)):
            if key in self.manual:
                p = _resolve(self.manual[key])
                if p:
                    return CslEntry("manual:" + key, [p], t, a, "manual")
        # 2) 机型 + 航司精确
        if t and a and (t, a) in self.by_key:
            return self.by_key[(t, a)][0]
        # 3) 人工通配
        for key in ("%s|*" % t, "*|%s" % a):
            if key in self.manual:
                p = _resolve(self.manual[key])
                if p:
                    return CslEntry("manual:" + key, [p], t, a, "manual")
        # 4) 同机型任意涂装（机型对但涂装没有）
        #    请求的是国内航司时，优先借同机型的其他国内航司涂装——
        #    国航 A359 显示南航涂装，比显示韩亚涂装自然得多。
        if t and t in self.by_type:
            pool = self.by_type[t]
            if a and is_cn_airline(a):
                for e in pool:
                    if is_cn_airline(normalize_airline(e.airline or "")):
                        return e
            return pool[0]
        # 5) 配置里的通用兜底
        if self.fallback_obj:
            p = _resolve(self.fallback_obj)
            if p:
                return CslEntry("fallback", [p], t, a, "fallback")
        return None

    def match(self, type_code, airline):
        """返回主 obj 的绝对路径，找不到返回 ''。"""
        entry = self.match_entry(type_code, airline)
        return entry.obj if entry else ""

    def stats(self):
        types = len(self.by_type)
        return {
            "entries": len(self.entries),
            "types": types,
            "airlines": len({e.airline for e in self.entries if e.airline}),
            "manual": len(self.manual),
            "dirs": list(self.scanned_dirs),
            "error": self.error,
        }

    def dump(self, path):
        data = {
            "stats": self.stats(),
            "fallback_obj": self.fallback_obj,
            "entries": [
                {"name": e.name, "type": e.type_code, "airline": e.airline, "obj": e.obj}
                for e in self.entries
            ],
        }
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except OSError:
            pass


def _resolve(p):
    """manual_map / fallback 里可能是绝对路径，也可能是相对插件目录的路径。"""
    if not p:
        return ""
    if os.path.isabs(p) and os.path.isfile(p):
        return p
    return p


def _pick_obj(dirpath, name, dir_objs):
    """在一个目录里为某条目挑 obj：优先同名，其次条目子目录里的第一个 obj。"""
    for cand in (name + ".obj", name.lower() + ".obj"):
        p = os.path.join(dirpath, cand)
        if os.path.isfile(p):
            return p
    sub = os.path.join(dirpath, name)
    if os.path.isdir(sub):
        for fn in sorted(os.listdir(sub)):
            if fn.lower().endswith(".obj"):
                return os.path.join(sub, fn)
    return ""


def scan_csl(search_dirs, manual_map_path="", fallback_obj="", log=print):
    """扫描所有 CSL 目录，返回 CslIndex。search_dirs 里的相对路径需调用方先转绝对。"""
    idx = CslIndex()
    seen_obj = set()

    for root_dir in search_dirs:
        if not root_dir or not os.path.isdir(root_dir):
            continue
        idx.scanned_dirs.append(root_dir)
        for dirpath, _dirnames, filenames in os.walk(root_dir):
            lowered = {fn.lower(): fn for fn in filenames}
            xsb_name = None
            for cand in ("xsb_aircraft.txt", "xsb_aircraft.csv"):
                if cand in lowered:
                    xsb_name = lowered[cand]
                    break
            if xsb_name is None:
                for fn in filenames:
                    if fn.lower().endswith("xsb_aircraft.txt"):
                        xsb_name = fn
                        break

            obj_files = [fn for fn in filenames if fn.lower().endswith(".obj")]

            if xsb_name:
                blocks = _parse_xsb(os.path.join(dirpath, xsb_name))
                dir_hint = os.path.basename(os.path.normpath(dirpath))
                used = 0
                for blk in blocks:
                    name = blk.get("name") or ""
                    # 一个条目的全部部件；点不到实际文件的部件先丢掉
                    objs = []
                    for ref in blk.get("objs") or []:
                        p = _resolve_obj(dirpath, ref)
                        if p and p not in objs:
                            objs.append(p)
                    if not objs:
                        p = _pick_obj(dirpath, name, obj_files)
                        if p:
                            objs = [os.path.normpath(p)]
                    if not objs:
                        continue
                    # 机型/航司优先取 xsb 里的 AIRLINE/LIVERY 声明，退回归属文件名推断
                    type_code = (blk.get("type") or "").strip().upper() or None
                    airline = (blk.get("airline") or "").strip().upper() or None
                    if not type_code or not airline:
                        it, ia = infer_codes(name)
                        type_code = type_code or it
                        airline = airline or ia
                    if not type_code:
                        it, ia = infer_codes(dir_hint)
                        type_code = it or type_code
                        airline = airline or ia
                    if not type_code:
                        continue
                    key = tuple(objs)
                    if key in seen_obj:
                        continue
                    seen_obj.add(key)
                    idx.add(CslEntry(name or dir_hint, objs, type_code, airline, root_dir))
                    used += 1
                if obj_files and not used:
                    _scan_loose(dirpath, obj_files, root_dir, idx, seen_obj)
            elif obj_files:
                _scan_loose(dirpath, obj_files, root_dir, idx, seen_obj)

    cnt = idx.load_manual(manual_map_path)
    idx.fallback_obj = fallback_obj or ""
    if log:
        s = idx.stats()
        log("[CSL] 目录 %d 个，条目 %d，机型 %d 种，航司 %d 家，手动映射 %d 条"
            % (len(s["dirs"]), s["entries"], s["types"], s["airlines"], cnt))
    return idx


def _scan_loose(dirpath, obj_files, root_dir, idx, seen_obj):
    """没有 xsb 描述文件时，直接从 obj 文件名/父目录名推断。"""
    for fn in obj_files:
        obj_path = os.path.normpath(os.path.join(dirpath, fn))
        key = (obj_path,)
        if key in seen_obj:
            continue
        base = os.path.splitext(fn)[0]
        type_code, airline = infer_codes(base)
        if not type_code:
            type_code, airline = infer_codes(os.path.basename(dirpath))
        if not type_code:
            continue
        seen_obj.add(key)
        idx.add(CslEntry(base, [obj_path], type_code, airline, root_dir))
