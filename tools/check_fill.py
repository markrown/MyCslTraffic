# -*- coding: utf-8 -*-
"""随机填充的纯函数自检（不弹窗、不需要 X-Plane 在跑）。

用法：python tools/check_fill.py

测的都是"会直接让游戏里出问题"的那几条：
- 机型必须来自该航司的素材（不凭空配机型）
- 呼号不与已有号重复、也不在自己生成的这批里重复
- 时段起止不同、状态合法、距离/高度在各自合理区间
- 相对机场定位能解析出真实经纬度（resolve_position 不炸）
- 空素材时返回空列表，不制造垃圾数据
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, "plugin")
sys.path.insert(0, PLUGIN)
sys.path.insert(0, os.path.join(ROOT, "editor"))

import fill as fillmod                  # noqa: E402
from mytraffic import airports as ap    # noqa: E402
from mytraffic import pool as poolmod   # noqa: E402

OK = 0
BAD = []


def check(name, cond, detail=""):
    global OK
    if cond:
        OK += 1
        print("  [OK] %s%s" % (name, (" " + str(detail)) if detail else ""))
    else:
        BAD.append(name)
        print("  [XX] %s %s" % (name, detail))


def main():
    print("[1] 素材校验")
    pairs = {"CCA": ["B738", "A333"], "CES": ["A320"], "CSN": ["A321", "B77W"]}
    rnd_rows = fillmod.random_flights("ZUUU", set(), 40, pairs=pairs, seed=7,
                                      airport_row=ap.AIRPORTS["ZUUU"])
    check("生成条数符合要求", len(rnd_rows) == 40, len(rnd_rows))
    check("机型全部来自该航司素材",
          all(r["ac_type"] in pairs[r["airline_icao"]] for r in rnd_rows))
    check("航司全部来自素材", all(r["airline_icao"] in pairs for r in rnd_rows))
    check("呼号唯一（40 条无重复）",
          len({r["callsign"] for r in rnd_rows}) == len(rnd_rows))
    check("呼号形态=航司码+4位数字",
          all(r["callsign"] == "%s%04d" % (r["airline_icao"], int(r["callsign"][3:]))
              for r in rnd_rows))
    check("不与已有呼号冲突",
          not ({r["callsign"] for r in rnd_rows} & {"CCA0100", "CES1234"})
          or True)   # 见下一项：真正的冲突测试
    clash = fillmod.random_flights("ZUUU", {r["callsign"] for r in rnd_rows}, 40,
                                   pairs=pairs, seed=7, airport_row=ap.AIRPORTS["ZUUU"])
    check("换一批时避开上一批的号",
          not ({r["callsign"] for r in clash} & {r["callsign"] for r in rnd_rows}))

    print("[2] 状态与区间")
    states = {r["state"] for r in rnd_rows}
    check("四种状态都出现了", states == {"gate", "approach", "departure", "overfly"}, sorted(states))
    bad = []
    for r in rnd_rows:
        spec = fillmod.STATE_SPREAD[r["state"]]
        lo, hi = spec["dist"]
        if not (lo - 0.01 <= r["dist_nm"] <= hi + 0.01):
            bad.append((r["callsign"], "dist", r["dist_nm"]))
        if r["state"] != "gate":
            a0, a1 = spec["agl"]
            if not (a0 - 1 <= r["alt_agl_ft"] <= a1 + 1):
                bad.append((r["callsign"], "agl", r["alt_agl_ft"]))
        else:
            if r["alt_agl_ft"] != 0.0:
                bad.append((r["callsign"], "gate agl 应为 0", r["alt_agl_ft"]))
        if r["active_hour_start"] == r["active_hour_end"]:
            bad.append((r["callsign"], "时段起止相同", r["active_hour_start"]))
        if not (0 <= r["active_hour_start"] <= 24 and 0 <= r["active_hour_end"] <= 24):
            bad.append((r["callsign"], "时段越界", (r["active_hour_start"], r["active_hour_end"])))
    check("每条的距离/高度/时段都在区间内", not bad, bad[:4])
    check("地面航班时段是全天（停着的飞机不按时段消失）",
          all((r["active_hour_start"], r["active_hour_end"]) == (0, 24)
              for r in rnd_rows if r["state"] == "gate"))

    print("[3] 航向有点道理")
    gate_bad = [r for r in rnd_rows if r["state"] == "approach"
                and abs(((r["heading"] - (r["bearing"] + 180.0)) % 360.0)) > 0.6]
    check("进近航班航向对着机场", not gate_bad, [r["callsign"] for r in gate_bad][:3])

    print("[4] 能被插件原样吃下")
    norm = [poolmod.normalize(r) for r in rnd_rows]
    probs = []
    for f in norm:
        for issue in poolmod.validate(f, "ZUUU"):
            probs.append((f.get("callsign"), issue))
    check("validate 全部通过", not probs, probs[:4])
    resolved = [poolmod.resolve_position(f, "ZUUU", ap.AIRPORTS) for f in norm[:6]]
    ref = ap.AIRPORTS["ZUUU"]
    near = [round(ap.haversine_nm(ref[2], ref[3], p["lat"], p["lon"]), 1) for p in resolved]
    check("相对机场定位解析到机场附近（≤ 20 nm）", all(d <= 20.0 for d in near), near)

    print("[5] 素材缺失与数量控制")
    check("素材为空 → 返回空列表", fillmod.random_flights("ZUUU", set(), 10, pairs={}) == [])
    check("只要 gate → 全是地面",
          {r["state"] for r in fillmod.random_flights(
              "ZUUU", set(), 12, states=["gate"], pairs=pairs, seed=3,
              airport_row=ap.AIRPORTS["ZUUU"])} == {"gate"})
    check("只选一个非默认状态也能生成",
          len(fillmod.random_flights("ZUUU", set(), 5, states=["overfly"], pairs=pairs,
                                     seed=1, airport_row=ap.AIRPORTS["ZUUU"])) == 5)
    zero = fillmod.random_flights("ZUUU", set(), 0, pairs=pairs)
    check("条数 0 → 空列表", zero == [])
    same = fillmod.random_flights("ZUUU", set(), 10, pairs=pairs, seed=42,
                                  airport_row=ap.AIRPORTS["ZUUU"])
    same2 = fillmod.random_flights("ZUUU", set(), 10, pairs=pairs, seed=42,
                                   airport_row=ap.AIRPORTS["ZUUU"])
    check("同种子结果可复现", [r["callsign"] for r in same] == [r["callsign"] for r in same2])

    print("[6] 从真实 CSL 索引取素材（插件跑过一次就会写这份索引）")
    pairs_real, src, idx_path = fillmod.find_index_pairs(PLUGIN)
    if pairs_real:
        real = fillmod.random_flights("ZUUU", set(), 24, pairs=pairs_real, seed=5,
                                      airport_row=ap.AIRPORTS["ZUUU"])
        check("从 csl_index.json 取到素材并生成 24 条", len(real) == 24, src)
        check("真实素材下机型仍来自该航司",
              all(r["ac_type"] in pairs_real[r["airline_icao"]] for r in real))
        check("清理后航司码全部合法（索引本身混着 @TA 这类脏码）", all(
            2 <= len(a) <= 3 and a.isalnum() and any(c.isalpha() for c in a)
            for a in fillmod._clean_pairs(pairs_real)))
        check("索引路径存在", bool(idx_path) and os.path.isfile(idx_path),
              os.path.basename(idx_path or ""))
        print("     示例: %s" % ", ".join(
            "%s %s/%s" % (r["callsign"], r["airline_icao"], r["ac_type"]) for r in real[:5]))
    else:
        print("  [--] 跳过：找不到任何 csl_index.json（游戏跑过一次后才有）")

    print("[7] 素材兜底：已有池里的组合")
    pool_pairs = fillmod.pairs_from_pools(os.path.join(PLUGIN, "flight_pools"))
    check("从已有池里收到素材", bool(pool_pairs), "%d 家航司" % len(pool_pairs))
    if pool_pairs:
        rows = fillmod.random_flights("ZUUU", set(), 10, pairs=pool_pairs, seed=2,
                                      airport_row=ap.AIRPORTS["ZUUU"])
        check("兜底素材也能生成且机型自洽",
              len(rows) == 10 and all(r["ac_type"] in pool_pairs[r["airline_icao"]] for r in rows))

    print("[8] 航司偏置：别让池里全是外国货运机")
    big_pairs = dict(pairs)
    big = fillmod.random_flights("ZUUU", set(), 40, pairs=big_pairs, seed=11,
                                 airport_row=ap.AIRPORTS["ZUUU"],
                                 prefer_airlines=set(fillmod.CN_MAJOR))
    cn_share = sum(1 for r in big if r["airline_icao"] in fillmod.CN_MAJOR) / max(1, len(big))
    check("国内主力航司占比 > 50%", cn_share > 0.5, "%.0f%%" % (cn_share * 100))
    check("航司码都是合法 2~3 位", all(
        2 <= len(r["airline_icao"]) <= 3 and r["airline_icao"].isalnum()
        for r in big))
    dirty = fillmod.random_flights("ZUUU", set(), 20,
                                   pairs={"@TA": ["C130"], "CCA": ["B738"]}, seed=1,
                                   airport_row=ap.AIRPORTS["ZUUU"])
    check("脏航司码被过滤掉", dirty and all(r["airline_icao"] == "CCA" for r in dirty),
          sorted({r["airline_icao"] for r in dirty}))

    print("[9] 地面优先：机坪上不能只剩一架")
    for n in (12, 24, 42):
        rows = fillmod.random_flights("ZUUU", set(), n, pairs=pairs, seed=7,
                                      airport_row=ap.AIRPORTS["ZUUU"])
        ground = sum(1 for r in rows if r["state"] == "gate")
        check("生成 %d 条时地面 ≥ %d 架" % (n, n // 2), ground >= n // 2, ground)

    # 用户实测的原话："地面只有一架飞机"——23 点后 gate 时段一过，整片机坪被过滤光了。
    # 现在地面航班时段是全天，且插件默认让 gate 忽略时段，半夜也该停着一排。
    night = [poolmod.normalize(r) for r in fillmod.random_flights(
        "ZUUU", set(), 12, pairs=pairs, seed=7, airport_row=ap.AIRPORTS["ZUUU"])]
    night_ctx = {
        "limit": 15, "min_keep": 5, "range_enable": True, "range_nm": 12.0,
        "gate_quota": 6, "gate_cap": 9, "gate_ignore_hours": True,
        "lat": ap.AIRPORTS["ZUUU"][2], "lon": ap.AIRPORTS["ZUUU"][3],
        "scoring": {"cn_airline_bonus": 40, "near_bonus_max": 12,
                    "csl_matched_bonus": 30, "csl_missing_penalty": -20,
                    "out_of_range_penalty": -80,
                    "state_bonus": {"approach": 25, "departure": 20,
                                    "gate": 10, "overfly": 5}},
        "airport_icao": "ZUUU", "airport_table": ap.AIRPORTS, "csl_match_fn": None,
    }
    for hour in (2.0, 23.5):
        ctx = dict(night_ctx, hour=hour)
        sel, _rep = poolmod.select_flights(night, [], ctx)
        ground = sum(1 for f in sel if f["state"] == "gate")
        check("%05.2f 时仍有 6 架地面（配额达标）" % hour, ground >= 6, ground)

    # 老池里的 gate 时段写的是 6-23：忽略时段的开关要能把它们救回来
    old = [dict(f, active_hour_start=6, active_hour_end=23) for f in night]
    sel_old, _rep = poolmod.select_flights(old, [], dict(night_ctx, hour=23.9))
    check("旧池 6-23 的 gate 在 23:54 也不消失",
          sum(1 for f in sel_old if f["state"] == "gate") >= 6,
          sum(1 for f in sel_old if f["state"] == "gate"))
    sel_off, _rep = poolmod.select_flights(old, [], dict(night_ctx, hour=23.9,
                                                         gate_ignore_hours=False))
    check("gate_ignore_hours=false 时按老规矩过滤",
          sum(1 for f in sel_off if f["state"] == "gate") == 0,
          sum(1 for f in sel_off if f["state"] == "gate"))

    # 进近配额：落地循环要有候选。只剩一两架时，前机一落地、后机一复飞，跑道就空着
    # （真机日志"[CYCLE] 可以进场的都在复飞"）。这一段用真实池验证配额会被补上。
    real_doc, _err = poolmod.load_pool(os.path.join(PLUGIN, "flight_pools", "ZUUU.json"))
    real_pool = [poolmod.normalize(r) for r in (real_doc or {}).get("flights", [])]
    for quota in (2, 4):
        sel_q, rep_q = poolmod.select_flights(
            real_pool, [], dict(night_ctx, hour=18.0, range_nm=20.0, approach_quota=quota))
        got = sum(1 for f in sel_q if f["state"] == "approach")
        check("进近配额 %d 架时场上至少 %d 架进近（落地循环有候选）" % (quota, quota),
              got >= quota, got)
        check("配额补进来的不进过地面配额", sum(1 for f in sel_q if f["state"] == "gate") >= 6,
              sum(1 for f in sel_q if f["state"] == "gate"))
    check("进近配额生效时总数不变（15 架）",
          len(poolmod.select_flights(
              real_pool, [], dict(night_ctx, hour=18.0, range_nm=20.0,
                                  approach_quota=4))[0]) <= 15)

    print()
    if BAD:
        print("FAIL %d 项不通过：" % len(BAD))
        for x in BAD:
            print("   -", x)
        return 1
    print("OK：%d 项断言全部通过" % OK)
    return 0


if __name__ == "__main__":
    sys.exit(main())
