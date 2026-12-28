# -*- coding: utf-8 -*-
"""解析 CSL obj 的顶点包围盒，看模型的几何原点到底在哪儿。

用途：如果 obj 的原点在机身中心而不是轮胎底部，把原点摆到地面高度就等于
把飞机往地里按了几米——表现就是"只露出尾翼"。

obj8 是文本格式，顶点行形如：
    VT x y z nx ny nz s t
y 是垂直方向（米，X-Plane 的 obj 坐标 +Y 向上）。
"""
import os
import sys

CSL = r"D:\steam\steamapps\common\X-Plane 12\Resources\plugins\IVAO_CSL\CSL"

TARGETS = [
    ("A320", "A320fCFM_CES.obj"),
    ("A320", "A320fCFMfan.obj"),
    ("B738", "B738Wfa_CCAWL.obj"),
    ("B738", "B738Wfan.obj"),
    ("A319", "A319fCFM_UEA.obj"),
]


def bbox(path):
    ymin = ymax = None
    xmin = xmax = zmin = zmax = None
    n = 0
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            if not line.startswith("VT "):
                continue
            parts = line.split()
            if len(parts) < 4:
                continue
            try:
                x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
            except ValueError:
                continue
            n += 1
            ymin = y if ymin is None else min(ymin, y)
            ymax = y if ymax is None else max(ymax, y)
            xmin = x if xmin is None else min(xmin, x)
            xmax = x if xmax is None else max(xmax, x)
            zmin = z if zmin is None else min(zmin, z)
            zmax = z if zmax is None else max(zmax, z)
    return n, (xmin, xmax), (ymin, ymax), (zmin, zmax)


print("obj 顶点包围盒（单位：米，+Y 向上）")
print("%-26s %8s %10s %10s %10s" % ("文件", "顶点数", "Y 最低", "Y 最高", "Z 跨度"))
print("-" * 70)

found = False
for folder, name in TARGETS:
    path = os.path.join(CSL, folder, name)
    if not os.path.isfile(path):
        print("%-26s 缺失" % name)
        continue
    found = True
    n, (x0, x1), (y0, y1), (z0, z1) = bbox(path)
    size_mb = os.path.getsize(path) / 1048576.0
    print("%-26s %8d %10.2f %10.2f %10.2f   (%.1f MB)"
          % (name, n, y0 if y0 is not None else 0, y1 if y1 is not None else 0,
             (z1 - z0) if z0 is not None else 0, size_mb))

print()
print("判读方法：")
print("  Y 最低 ≈ 0      → 原点在轮胎底部，把原点摆到地面高度是对的")
print("  Y 最低 < 0      → 原点在地面之上，飞机需要【抬高】|Y最低| 米")
print("  Y 最低 > 0      → 原点在地面之下，飞机需要【降低】")
