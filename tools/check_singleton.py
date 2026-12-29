# -*- coding: utf-8 -*-
"""单实例锁自检：两个实例抢同一批飞机时，后来的把先来的挤掉、残留的旧实例让位。

这个锁是"同一架飞机在地面和进近高度之间反复跳"的保险：
真机上抓到过两个实例同时跑（同一秒两次 [AIR] 心跳，一个报航程 0.0、一个报 21.7），
两个司机各写各的坐标，画面上就是闪。这里不建实例、不加载 obj，只测租约逻辑本身：
把 TrafficManager._check_singleton 拆出来，用两个假 self 互相抢。

跑法： python tools\\check_singleton.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "plugin"))

from mytraffic.traffic import TrafficManager   # noqa: E402


class Fake(object):
    """只带 _check_singleton 需要的几个属性的假管理器。"""

    def __init__(self, plugin_dir, inst_id):
        self.plugin_dir = plugin_dir
        self._inst_id = inst_id
        self._owner_path = os.path.join(plugin_dir, "logs", "owner.json")
        self._owner_at = 0.0
        self.duplicate = False
        self.lines = []

    def log(self, msg):
        self.lines.append(str(msg))

    def claim(self):
        TrafficManager.claim_singleton(self)

    def check(self):
        return TrafficManager._check_singleton(self)


def main():
    tmp = tempfile.mkdtemp(prefix="mycsl_singleton_")
    fails = []

    def ok(cond, msg):
        print(("  OK   " if cond else "  FAIL ") + msg)
        if not cond:
            fails.append(msg)

    try:
        # 1) 先启动的 A 拿到租约，紧接着检查仍然是"我"
        a = Fake(tmp, "aaaa")
        a.claim()
        ok(a.check() is False, "A 启动后自己是唯一司机")
        ok(os.path.isfile(a._owner_path), "租约文件已写出")

        # 2) 后启动的 B 抢走租约：A 让位，B 是唯一司机
        b = Fake(tmp, "bbbb")
        b.claim()
        ok(b.check() is False, "B 启动后自己是唯一司机")
        a._owner_at = 0.0        # 模拟"上一秒读过盘"，越过 1 秒限流
        ok(a.check() is True, "A 看到别人刚写过 → 让位")
        ok(a.duplicate is True, "A 的 duplicate 标记已置位")
        ok(any("[DUP]" in s for s in a.lines), "A 打出了 [DUP] 让位日志：%s"
           % (a.lines[-1] if a.lines else ""))

        # 3) 让位之后 A 再检查也不用反复纠结（直接 True，不再读盘）
        at = a._owner_at
        ok(a.check() is True and a._owner_at == at, "已让位的实例不再读盘")

        # 4) 旧实例 3 秒没动静（重载残留）：B 判定为残留并接管
        b._owner_at = 0.0
        with open(b._owner_path, "w", encoding="utf-8") as fh:
            json.dump({"id": "cccc", "at": time.time() - 10.0}, fh)
        ok(b.check() is False, "残留实例停写 10 秒 → B 接管")
        ok(any("接管" in s for s in b.lines), "B 打出了接管日志")
        with open(b._owner_path, "r", encoding="utf-8") as fh:
            ok(json.load(fh)["id"] == "bbbb", "租约文件已改回 B")

        # 5) 租约文件被删：不能因此罢工，自己续上
        os.remove(b._owner_path)
        b._owner_at = 0.0
        ok(b.check() is False, "租约文件被删后仍能自己续上")
        ok(os.path.isfile(b._owner_path), "续上的租约文件存在")

        # 6) 文件坏掉（半截 JSON）也不能崩
        with open(b._owner_path, "w", encoding="utf-8") as fh:
            fh.write("{坏掉")
        b._owner_at = 0.0
        ok(b.check() is False, "租约文件是坏 JSON 也不抛异常")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if fails:
        print("\n单实例锁自检失败 %d 项" % len(fails))
        return 1
    print("\n单实例锁自检全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
