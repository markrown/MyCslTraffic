# -*- coding: utf-8 -*-
"""用本机真实的 CSL 包验证解析器（不做任何伪装，直接读用户的 X-Plane 目录）。

用法：
    python tools/check_real_csl.py [CSL 目录]
不传参数时用 config.toml 里的 search_dirs 去 X-Plane 根目录解析。
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.join(os.path.dirname(HERE), "plugin")
sys.path.insert(0, PLUGIN)

from mytraffic import csl  # noqa: E402

XP_ROOT = r"D:\steam\steamapps\common\X-Plane 12"


def main():
    if len(sys.argv) > 1:
        dirs = [sys.argv[1]]
    else:
        dirs = [os.path.join(XP_ROOT, "Resources", "plugins", "IVAO_CSL", "CSL")]

    print("扫描目录：")
    for d in dirs:
        print("  " + d + ("  [OK]" if os.path.isdir(d) else "  [不存在]"))

    t0 = time.time()
    idx = csl.scan_csl(dirs, log=print)
    print("耗时 %.2fs" % (time.time() - t0))

    s = idx.stats()
    print("\n---- 统计 ----")
    print("条目 %d，机型 %d 种，航司 %d 家" % (s["entries"], s["types"], s["airlines"]))
    print("多部件条目（2 个 obj 以上）：%d" % sum(1 for e in idx.entries if len(e.objs) > 1))

    print("\n---- 机型分布（前 15）----")
    for t, n in sorted(((t, len(v)) for t, v in idx.by_type.items()), key=lambda x: -x[1])[:15]:
        print("  %-6s %3d" % (t, n))

    print("\n---- 国内航司涂装 ----")
    cn = {}
    for e in idx.entries:
        a = csl.normalize_airline(e.airline or "")
        if a and csl.is_cn_airline(a):
            cn[a] = cn.get(a, 0) + 1
    if cn:
        for a, n in sorted(cn.items(), key=lambda x: -x[1]):
            print("  %-5s %s  %3d 条" % (a, csl.airline_label(a), n))
    else:
        print("  （没有识别到国内航司）")

    print("\n---- 关键匹配抽查 ----")
    probes = [("B738", "CCA"), ("B738", "CSN"), ("A320", "CES"), ("A321", "CCA"),
              ("B77W", "CCA"), ("A333", "CSN"), ("B789", "CHH"), ("A359", "CCA"),
              ("B738", "UAL"), ("A320", ""), ("E190", "CCA"), ("B737", "CCA")]
    for t, a in probes:
        e = idx.match_entry(t, a)
        if e:
            print("  %-5s|%-4s -> %-28s %d 部件  %s"
                  % (t, a or "-", e.name, len(e.objs),
                     ", ".join(os.path.basename(p) for p in e.objs)))
        else:
            print("  %-5s|%-4s -> 没有匹配" % (t, a or "-"))

    print("\n---- 部件文件是否真实存在 ----")
    bad = []
    for e in idx.entries:
        for p in e.objs:
            if not os.path.isfile(p):
                bad.append(p)
    print("引用但缺失的 obj：%d 个" % len(bad))
    for p in bad[:5]:
        print("  " + p)

    return 0 if s["entries"] > 0 and not bad else 1


if __name__ == "__main__":
    sys.exit(main())
