# -*- coding: utf-8 -*-
"""XPPython3 / XPLM 薄封装层。

为什么要这一层：
- XPPython3 不同大版本的实例接口命名有差异（xp.* 与 xplm.* 并存），这里做运行时探测，
  探测不到就降级，插件本身不崩；
- 脱离 X-Plane 也能跑（sim 模式），方便命令行自测航班池与匹配逻辑。

对外只暴露：找 dataref 读值、加载 obj、建/改/删实例。
"""
from __future__ import annotations

import math
import os
import time


def _first_fn(obj, names):
    for n in names:
        fn = getattr(obj, n, None)
        if callable(fn):
            return fn
    return None


# X-CSL / IVAO CSL 的模型不是"静态图"，它们的起落架、襟翼、灯光全是靠这十个
# 自定义 dataref 驱动的（obj 里写死成 libxplanemp/controls/...）。
# 如果这些 dataref 不存在，X-Plane 一律当作 0 —— 结果就是 landing gear 永远收起、
# 机身直接趴在地上（用户实测"地面 CSL 机模没有展开起落架"）。
CSL_DATAREFS = (
    "libxplanemp/controls/gear_ratio",
    "libxplanemp/controls/flap_ratio",
    "libxplanemp/controls/slat_ratio",
    "libxplanemp/controls/speed_brake_ratio",
    "libxplanemp/controls/thrust_ratio",
    "libxplanemp/controls/beacon_lites_on",
    "libxplanemp/controls/nav_lites_on",
    "libxplanemp/controls/strobe_lites_on",
    "libxplanemp/controls/taxi_lites_on",
    "libxplanemp/controls/landing_lites_on",
)


class XpLayer(object):
    """XPLM 封装。simulate=True 时不触碰 X-Plane，用于离线自测。"""

    def __init__(self, log=print):
        self.log = log
        self.api = None
        self.api_name = ""
        self.simulate = False
        self._fn_cache = {}
        self._datarefs = {}
        self._ready_objs = {}    # obj_path -> XPLMObjectRef（异步加载完成后才有）
        self._loading = set()    # 已发起异步加载的 obj_path，防重复
        self._load_t = {}        # obj_path -> 发起加载时刻，用于超时兜底
        self._sim_seq = 0        # sim 模式下发号用的计数器
        self._probe = None       # 地形探针，懒创建
        self._probe_failed = False
        self._csl_refs = None    # 可用的 CSL 动画 dataref 名（None=还没探测过）
        self._csl_store = {}     # dataref 名 -> 当前值（回调读这个）
        self._csl_reloaded = False

    # ------------------------------------------------------------ 初始化
    def init(self):
        for mod_name in ("xplm", "xp"):
            try:
                mod = __import__(mod_name)
            except ImportError:
                continue
            if _first_fn(mod, ("XPLMLoadObject", "loadObject")) or \
               _first_fn(mod, ("XPLMInstanceCreateFromObject", "createInstance")):
                self.api, self.api_name = mod, mod_name
                break
        if self.api is None:
            self.simulate = True
            self.log("[XP] 未检测到 XPLM 接口，进入 sim 模式（仅自测，不会画飞机）")
        else:
            self.log("[XP] 使用 %s 接口" % self.api_name)
        return self.api is not None

    def _f(self, key, names):
        if key in self._fn_cache:
            return self._fn_cache[key]
        fn = _first_fn(self.api, names) if self.api else None
        self._fn_cache[key] = fn
        if fn is None:
            self.log("[XP] 接口缺失: %s（候选 %s）" % (key, "/".join(names)))
        return fn

    # ------------------------------------------------------------ dataref
    def find_dataref(self, name):
        if self.simulate or self.api is None:
            return None
        if name in self._datarefs:
            return self._datarefs[name]
        fn = self._f("find", ("findDataRef", "XPLMFindDataRef"))
        handle = None
        if fn:
            try:
                handle = fn(name)
            except Exception as exc:
                self.log("[XP] findDataRef(%s) 异常: %s" % (name, exc))
        self._datarefs[name] = handle
        return handle

    def read_float(self, name, default=0.0):
        """读一个数值型 dataref，float / double 两种类型都能读。

        踩过的大坑：以前先试 `readDatad`（double）。XPLMGetDatad 只对 **double** 类型有效，
        拿它读 float 类型的数据引用（`sim/graphics/view/view_x`、`view_heading`、
        `field_of_view_deg`、`ground_elev`……）**不报错，直接返回 0**。
        结果相机永远在原点、朝向 0、FOV 0，投影算出来的屏幕坐标每帧都一样——
        座舱里的航班号标签就像被焊死在屏幕上，怎么转头都不跟着飞机跑；
        `ground_elev` 也一直读成"无"。

        反过来也有陷阱：`sim/flightmodel/position/elevation` 是 double，用 getDataf 去读同样
        得到 0。所以这里按"float 优先、读成 0 再按 double 试一次"的顺序取，两种类型都不会读错。
        """
        h = self.find_dataref(name)
        if not h:
            return default
        api = self.api
        val = None
        for attr in ("getDataf", "readDataf"):
            fn = getattr(api, attr, None) if api is not None else None
            if not callable(fn):
                continue
            try:
                got = fn(h)
            except Exception:
                continue
            if got is not None:
                val = float(got)
                break
        if val is not None and val != 0.0:
            return val
        # 读到 0：可能是真的 0，也可能是这个数据引用其实是 double 类型
        for attr in ("getDatad", "readDatad"):
            fn = getattr(api, attr, None) if api is not None else None
            if not callable(fn):
                continue
            try:
                got = fn(h)
            except Exception:
                continue
            if got is not None and float(got) != 0.0:
                return float(got)
        return val if val is not None else default

    def read_float_array(self, name, count=16):
        """读 float 数组型 dataref（如 `sim/graphics/view/projection_matrix_3d`）。

        XPPython3 的取法是 getDatavf(handle, 目标list, offset, count)，返回实际读到的元素个数。
        读不到时返回空 tuple，调用方自己决定是否退回到按视场角推算的老路径。
        """
        h = self.find_dataref(name)
        if not h:
            return ()
        api = self.api
        fn = getattr(api, "getDatavf", None) if api is not None else None
        if not callable(fn):
            return ()
        buf = [0.0] * int(count)
        try:
            got = fn(h, buf, 0, int(count))
        except Exception:
            return ()
        n = int(got or 0)
        if n <= 0:
            return ()
        return tuple(float(buf[i]) for i in range(min(n, len(buf))))

    def read_wind(self):
        """当前风（真方位 deg、节）。时刻表用它决定用哪条跑道。

        `sim/weather/aircraft/wind_direction_degt` / `wind_speed_kts` 是 13 层数组，
        第 0 层就是离飞机最近的那层（也就是地面风）。旧的标量版
        `sim/weather/wind_direction_degt` 在 X-Plane 12 里已经标记废弃，读它不稳。
        """
        wd = self.read_float_array("sim/weather/aircraft/wind_direction_degt", 1)
        wk = self.read_float_array("sim/weather/aircraft/wind_speed_kts", 1)
        try:
            d = float(wd[0]) if wd else 0.0
        except (TypeError, ValueError):
            d = 0.0
        try:
            s = float(wk[0]) if wk else 0.0
        except (TypeError, ValueError):
            s = 0.0
        if not (0.0 <= d <= 360.0):
            d = 0.0
        if s < 0.0 or s > 200.0:
            s = 0.0
        return d % 360.0, s

    def read_int(self, name, default=0):
        """读 int 类型 dataref，必须走 getDatai。

        XPPython3 的真实函数名是 getDatai / getDataf / getDatad（没有 readData*）。
        XPLMGetDatad 只对 double 有效，拿它去读 int 会返回 0 —— 早先 window_width
        就是这么读成 0 的，座舱浮字被判定"窗口未就绪"，一帧都没画。
        这里静默查函数，缺了也不打日志（假 xp 里没有 getDatai，退回读 float）。
        """
        h = self.find_dataref(name)
        if not h:
            return default
        api = self.api
        for attr in ("getDatai", "readDatai"):
            fn = getattr(api, attr, None) if api is not None else None
            if callable(fn):
                try:
                    val = fn(h)
                    if val is not None:
                        return int(val)
                except Exception:
                    continue
        try:
            return int(self.read_float(name, float(default)))
        except Exception:
            return default

    # ------------------------------------------------------------ 坐标
    def world_to_local(self, lat, lon, alt_m):
        """经纬高 → X-Plane 局部坐标（米）。"""
        if self.simulate or self.api is None:
            # 粗略等距投影，仅离线自测用。坐标轴必须和真实 XPLMWorldToLocal 一致：
            # x = 东、y = 高度、z = 南（z 为负表示偏北），否则投影标签会算到错误的轴上。
            ref_lat, ref_lon = 30.0, 104.0
            x = (lon - ref_lon) * 111320.0 * math.cos(math.radians(ref_lat))
            z = -(lat - ref_lat) * 110540.0
            return x, alt_m, z
        fn = self._f("worldToLocal", ("worldToLocal", "XPLMWorldToLocal"))
        if fn is None:
            return None
        try:
            res = fn(lat, lon, alt_m)
        except Exception as exc:
            self.log("[XP] worldToLocal 异常: %s" % exc)
            return None
        if isinstance(res, (tuple, list)) and len(res) >= 3:
            return float(res[0]), float(res[1]), float(res[2])
        self.log("[XP] worldToLocal 返回类型不认识: %r" % (res,))
        return None

    # ------------------------------------------------------------ 实例
    def load_object(self, obj_path):
        if self.simulate or not obj_path or not os.path.isfile(obj_path):
            return 0
        # 关键顺序：必须先让 libxplanemp/* 这批自定义 dataref 存在，再加载 obj。
        # X-Plane 是在"加载 obj 的那一刻"把 obj 里的 ANIM 行绑定到 dataref 上的；
        # 那时名字还不存在，起落架那几行动画就会被判为无效并永久跳过 ——
        # 之后再注册也没用（真机日志里时间戳正好差了一分钟）。
        self.ensure_csl_datarefs()
        fn = self._f("loadObj", ("XPLMLoadObject", "loadObject"))
        if fn is None:
            return 0
        try:
            return fn(obj_path) or 0
        except Exception as exc:
            self.log("[XP] 加载 obj 失败 %s: %s" % (obj_path, exc))
            return 0

    def load_object_async(self, obj_path):
        """发起异步加载。加载完成的 obj 记进 self._ready_objs。

        为什么必须异步 + 回调：XPLMInstanceCreate 拿到的 obj 如果还没加载完，
        X-Plane 会建出一个"空实例"——位置正常、不报错、但永远不渲染。
        这是"地图上有、3D 里看不见"最隐蔽的一种原因，所以只能等回调确认加载完成再建实例。
        返回 True 表示已发起（不代表已完成），False 表示接口不可用。
        """
        # 同 load_object：dataref 必须先注册，否则 obj 的起落架动画绑定失败
        self.ensure_csl_datarefs()
        if self.simulate:
            # 离线自测：立即当作"加载完成"，让上层链路能跑通
            if obj_path and obj_path not in self._ready_objs:
                self._sim_seq += 1
                self._ready_objs[obj_path] = self._sim_seq
            return True
        if not obj_path:
            return False
        if obj_path in self._ready_objs or obj_path in self._loading:
            return True
        fn = self._f("loadObjAsync", ("loadObjectAsync", "XPLMLoadObjectAsync"))
        if fn is None:
            return False
        self._loading.add(obj_path)
        self._load_t[obj_path] = time.time()
        layer = self

        def _done(obj_ref, refCon=None):
            layer._loading.discard(obj_path)
            layer._load_t.pop(obj_path, None)
            if obj_ref:
                layer._ready_objs[obj_path] = obj_ref
                layer.log("[XP] obj 加载完成 %s" % os.path.basename(obj_path))
            else:
                layer.log("[XP] obj 异步加载失败 %s" % obj_path)

        for args in ((obj_path, _done, None), (obj_path, _done)):
            try:
                fn(*args)
                return True
            except TypeError:
                continue
            except Exception as exc:
                self._loading.discard(obj_path)
                self.log("[XP] 发起异步加载异常 %s: %s" % (obj_path, exc))
                return False
        self._loading.discard(obj_path)
        return False

    def obj_handle(self, obj_path):
        """已经加载完成的 obj handle；没完成返回 0。"""
        return self._ready_objs.get(obj_path, 0)

    def obj_wait_sec(self, obj_path):
        """这个 obj 已经等了多久（秒）；没在加载返回 None。"""
        t = self._load_t.get(obj_path)
        if t is None:
            return None
        return max(0.0, time.time() - t)

    def register_object(self, obj_path, handle):
        """同步加载路径用：手动把已加载的 obj 登记进来。"""
        if obj_path and handle:
            self._ready_objs[obj_path] = handle

    def unload_ready_objects(self):
        for handle in list(self._ready_objs.values()):
            self.unload_object(handle)
        self._ready_objs.clear()

    def unload_object(self, handle):
        if self.simulate or not handle:
            return
        fn = self._f("unloadObj", ("XPLMUnloadObject", "unloadObject"))
        if fn is None:
            return
        try:
            fn(handle)
        except Exception as exc:
            self.log("[XP] 卸载 obj 异常: %s" % exc)

    def ensure_csl_datarefs(self):
        """确保 CSL 依赖的 libxplanemp/* dataref 存在，返回可用的名字元组。

        这些名字不是 X-Plane 内建的，而是联机插件（xPilot / swift / X-IvAp）
        自己注册出来的。用户机器上不一定有，所以这里自己注册一份：先 findDataRef
        看有没有，没有就用 registerDataAccessor 建一个可读写的 float，值存在
        _csl_store 里，由每帧写给具体飞机（每个实例的 data 数组各自带自己的值）。

        注册不上的名字直接跳过，调用方据此退化——最坏情况就是回到"没有起落架
        动画的静态模型"，至少飞机还能看见，不会因为这里失败而整体消失。
        """
        if self._csl_refs is not None:
            return self._csl_refs
        if self.simulate:
            self._csl_refs = tuple(CSL_DATAREFS)
            return self._csl_refs

        find = self._f("findDataRef", ("findDataRef",))
        reg = self._f("regDataAcc", ("registerDataAccessor",))
        ftype = getattr(self.api, "Type_Float", None) or 2

        ok = []
        store = self._csl_store
        for name in CSL_DATAREFS:
            ref = None
            if find:
                try:
                    ref = find(name)
                except Exception:
                    ref = None
            if not ref and reg:
                store[name] = 0.0
                try:
                    ref = reg(
                        name, dataType=ftype, writable=1,
                        readFloat=lambda r, n=name: float(store.get(n, 0.0)),
                        writeFloat=lambda r, v, n=name: store.__setitem__(n, float(v)))
                except Exception as exc:
                    self.log("[CSL] 注册 %s 失败: %s" % (name, exc))
                    ref = None
            if ref:
                ok.append(name)
        self._csl_refs = tuple(ok)
        self.log("[CSL] 动画 dataref 就绪 %d/%d，起落架%s"
                 % (len(ok), len(CSL_DATAREFS),
                    "可驱动" if CSL_DATAREFS[0] in ok else "不可驱动（模型会趴在地上）"))

        # 保险：如果某些 obj 在注册之前就已经加载完成，它们内部的 ANIM 绑定已经
        # 被判为"dataref 不存在"并永久跳过。这种情况下必须卸载再重新加载，
        # 让绑定重做一遍才对（实例那边有自愈逻辑，会自动重建）。
        late = list(self._ready_objs.keys())
        if late and not self._csl_reloaded:
            self._csl_reloaded = True
            self.log("[CSL] %d 个 obj 早于注册被加载，卸载重载以重建动画绑定" % len(late))
            for p in late:
                h = self._ready_objs.pop(p, 0)
                self._load_t.pop(p, None)
                if h:
                    self.unload_object(h)
        return self._csl_refs

    def create_instance(self, obj_handle, datarefs=None):
        if self.simulate:
            if not obj_handle:
                return 0
            self._sim_seq += 1
            return self._sim_seq
        if not obj_handle:
            return 0
        # XPPython3 要求 dataRefs 是 tuple（传 list 可能被 C 扩展拒掉）
        datarefs = tuple(datarefs or ())
        fn = self._f("createInst", ("createInstance", "XPLMInstanceCreateFromObject",
                                    "XPLMInstanceCreate"))
        if fn is None:
            return 0
        inst = 0
        # 带 dataref 建实例是主路径：CSL 的起落架/襟翼/灯光全靠它驱动，
        # 不带就一定是"收着起落架趴在地上"。只有接口形态对不上时才退回不带值的形态。
        tries = []
        if datarefs:
            tries.append((obj_handle, datarefs))
        tries.append((obj_handle,))
        tries.append((obj_handle, ()))
        for args in tries:
            try:
                inst = fn(*args)
                if inst:
                    break
            except TypeError:
                continue
            except Exception as exc:
                self.log("[XP] 创建实例异常: %s" % exc)
                return 0
        if not inst:
            self.log("[XP] 创建实例失败（接口形态不匹配）")
            return 0

        # 让 X-Plane 在局部坐标系原点变化时自动跟随，否则玩家一移动飞机就飘走
        shift = self._f("instAutoShift", ("instanceSetAutoShift", "XPLMInstanceSetAutoShift"))
        if shift:
            try:
                shift(inst)
            except Exception as exc:
                self.log("[XP] instanceSetAutoShift 异常: %s" % exc)
        return inst

    def destroy_instance(self, inst):
        if self.simulate or not inst:
            return
        fn = self._f("destroyInst", ("XPLMInstanceDestroy", "destroyInstance",
                                     "XPLMInstanceDelete", "deleteInstance"))
        if fn is None:
            return
        try:
            fn(inst)
        except Exception as exc:
            self.log("[XP] 销毁实例异常: %s" % exc)

    def _set_pos6(self, inst, x, y, z, heading, pitch, roll, vals=()):
        """写入位置：(x,y,z, pitch,heading,roll)。vals 为空时只传前两个参数，最稳。"""
        pos6 = (float(x), float(y), float(z), float(pitch), float(heading), float(roll))
        vals = tuple(float(v) for v in (vals or ()))
        for key, names in (("setInstPosD", ("instanceSetPositionDouble", "XPLMInstanceSetPositionDouble")),
                           ("setInstPos", ("instanceSetPosition", "XPLMInstanceSetPosition"))):
            fn = self._f(key, names)
            if fn is None:
                continue
            attempts = []
            if vals:
                attempts.append((inst, pos6, vals))
            attempts.append((inst, pos6))
            for args in attempts:
                try:
                    fn(*args)
                    return True
                except TypeError:
                    continue
                except Exception as exc:
                    self.log("[XP] 设置位置异常: %s" % exc)
                    return False
        return False

    def set_instance_local(self, inst, x, y, z, heading, pitch=0.0, roll=0.0, data=()):
        """直接给 XPLM 局部坐标（米）。调试摆放用，绕开 worldToLocal。"""
        if self.simulate or not inst:
            return self.simulate
        return self._set_pos6(inst, x, y, z, heading, pitch, roll, data)

    def set_instance_position(self, inst, lat, lon, alt_ft, heading, pitch=0.0, roll=0.0, data=()):
        """设置实例位置姿态；alt_ft 为海拔英尺。返回 True/False。

        XPPython3 签名：instanceSetPosition(instance, (x,y,z,pitch,heading,roll), data)
        其中 x/y/z 是 worldToLocal 得到的局部坐标（米），data 是注册过的 dataref 值 tuple。
        优先用 Double 版本（远处精度更好）。
        """
        if self.simulate or not inst:
            return self.simulate
        pos = self.world_to_local(lat, lon, alt_ft * 0.3048)
        if pos is None:
            return False
        x, y, z = pos
        if self._set_pos6(inst, x, y, z, heading, pitch, roll, data):
            return True

        # 老版本形态：坐标逐个传参
        vals = tuple(float(v) for v in (data or ()))
        fn = self._f("setInstPosOld", ("XPLMInstanceSetPosition",))
        if fn:
            for attempt in (lambda: fn(inst, x, y, z, float(pitch), float(heading), float(roll), vals),
                            lambda: fn(inst, x, y, z, float(pitch), float(heading), float(roll))):
                try:
                    attempt()
                    return True
                except TypeError:
                    continue
                except Exception as exc:
                    self.log("[XP] 设置位置异常: %s" % exc)
                    return False
        self.log("[XP] 设置位置失败（接口形态不匹配）")
        return False

    def read_ground_elev_ft(self):
        """玩家脚下的地面海拔（英尺，MSL）。读不到返回 None。

        这个 dataref 一定存在，是探针的备份手段：玩家停在机场时，他脚下的地面高程
        与该机场各机坪的高程差别通常只有几米，远好过用整场参考标高。
        """
        v = self.read_float("sim/flightmodel/position/ground_elev", -99999.0)
        if v is None or v < -10000.0 or abs(float(v)) > 30000.0:
            return None
        return float(v) / 0.3048

    def read_player_ground_ft(self):
        """玩家的高度（英尺 MSL），仅当他确实贴在地面时返回，否则 None。

        为什么用这个当第一优先：你自己的飞机一定停在正确的铺面高度上（它就正常停着），
        所以"你脚下的高度"是全场最可靠的参照——比你眼睛看到的那几架飞机所在的机坪
        最多差一两米。玩家在空中/起飞后就返回 None，不影响其它来源。
        """
        elev = self.read_float("sim/flightmodel/position/elevation", None)
        agl = self.read_float("sim/flightmodel/position/y_agl", None)
        if elev is None or agl is None:
            return None
        try:
            elev = float(elev)
            agl = float(agl)
        except (TypeError, ValueError):
            return None
        if abs(elev) > 30000.0 or agl < 0.0:
            return None
        if agl > 3.0:          # 离地超过 3 米就不算"贴在地面"
            return None
        return elev / 0.3048

    # ------------------------------------------------------------ 地形探针
    def probe_ground_local(self, lat, lon):
        """该点地面在 XPLM 局部坐标系里的位置 (x, y, z)，单位米。失败返回 None。

        为什么直接返回局部坐标而不是"海拔英尺"：
        probe 给的 locationY 是局部坐标（米），而 XPLMWorldToLocal 的 alt 参数是海拔（MSL）。
        这两个基准之间差着一个大地水准面高度（成都一带约 11 米）。如果把探针的 y
        当成海拔再喂回 worldToLocal，就会整体偏移一个 undulation——飞机直接沉到地面以下，
        只露出一截尾翼。所以地面飞机的位置一律走这条"纯局部坐标"的路径，不换算。
        """
        if self.simulate:
            return None
        if self._probe is None and not self._probe_failed:
            fn = self._f("createProbe", ("createProbe", "XPLMCreateProbe"))
            if fn is None:
                self._probe_failed = True
                return None
            try:
                self._probe = fn()
            except Exception:
                try:
                    self._probe = fn(1)   # ProbeY
                except Exception as exc:
                    self._probe_failed = True
                    self.log("[XP] 创建地形探针失败: %s" % exc)
                    return None
        if self._probe is None:
            return None
        fn = self._f("probeTerrainXYZ", ("probeTerrainXYZ", "XPLMProbeTerrainXYZ"))
        if fn is None:
            self._probe_failed = True
            return None

        base = self.world_to_local(lat, lon, 0.0)      # 只取水平分量 x / z
        top = self.world_to_local(lat, lon, 4000.0)    # 从 4000 m 高处往下打
        if base is None or top is None:
            return None
        try:
            info = fn(self._probe, top[0], top[1], top[2])
        except Exception as exc:
            self._probe_failed = True
            self.log("[XP] 地形探测失败: %s" % exc)
            return None

        # 打空 / 报错时 locationY 是无效值，绝不能当高度用
        res = getattr(info, "result", None)
        hit = getattr(self.api, "ProbeHitTerrain", None)
        if res is not None and hit is not None and res != hit:
            self.log("[XP] 地形探测未命中（result=%s）" % (res,))
            return None

        y = getattr(info, "locationY", None)
        if y is None:
            try:
                y = info[1]
            except Exception:
                return None
        if y is None:
            return None
        return float(base[0]), float(y), float(base[2])

    def probe_ground_alt_ft(self, lat, lon):
        """该点地面海拔（英尺）。仅用于日志/诊断，定位一律用 probe_ground_local。"""
        local = self.probe_ground_local(lat, lon)
        if local is None:
            return None
        return local[1] / 0.3048

    def probe_ground_msl_ft(self, lat, lon):
        """该点地面的**海拔**（MSL 英尺），实测，不查表。

        probe 的 locationY 是局部坐标（米），而 worldToLocal 的 alt 参数是海拔，
        两个基准之间差着一个大地水准面高度（成都一带 10 米上下，双流实测约 34 ft）。
        拿 worldToLocal(lat, lon, 0) 的 y 当"海拔 0"的基准相减，就能把探针结果换到
        和空中那条摆放路径同一个基准上——不用去猜当地的 undulation 是多少，也不会
        把探针的 y 当海拔再喂回去（那样整架飞机会沉到地面以下）。

        用途：把"道面到底在海拔多少"测出来当地标高用（见 _field_surface_ft）。
        打空 / 没命中 / 接口异常都返回 None。
        """
        local = self.probe_ground_local(lat, lon)
        if local is None:
            return None
        base = self.world_to_local(lat, lon, 0.0)
        if base is None:
            return None
        try:
            return (float(local[1]) - float(base[1])) / 0.3048
        except (TypeError, ValueError):
            return None
