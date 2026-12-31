# -*- coding: utf-8 -*-
"""真机前预检：用「按 XPPython3 真实签名实现」的假 xp 模块跑通整条链路。

和只记录调用的哑替身不同，这里的假 xp：
    - loadObject / createInstance 真的成功（返回句柄），所以能验证实例化逻辑；
    - createInstance 会检查 dataRefs 是否为 tuple（XPPython3 要求），传 list 直接报错；
    - worldToLocal 按等距投影换算；
    - findDataRef + readDataf 能返回玩家坐标和本地时间，让 _tick 真正跑一轮；
    - 记录每个实例的 obj 与最终位置，用来核对「一机多部件」是否正确。

这样能在不打开 X-Plane 的前提下，确认安装布局、CSL 扫描、航班选择、
多部件实例化、坐标换算全都通。

用法：
    python tools/precheck_install.py
"""
import math
import os

os.environ.setdefault("MYCSL_NO_LEASE", "1")  # 离线跑真实入口，但不去抢真机插件的单实例租约
import sys
import time
import types

# X-Plane 根目录：优先环境变量 XP_ROOT，其次第一个命令行参数，最后才是这台机器上的常见路径
# （别人下载仓库跑这个脚本时，改这两处任一种就行，不用动代码）
XP_ROOT = (os.environ.get("XP_ROOT")
           or (sys.argv[1] if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]) else "")
           or r"D:\steam\steamapps\common\X-Plane 12")
if not os.path.isdir(XP_ROOT):
    print("找不到 X-Plane 12 目录：%s" % XP_ROOT)
    print('请这样跑：set XP_ROOT="你的 X-Plane 12 目录" && python tools\\precheck_install.py')
    print('或者：python tools\\precheck_install.py "你的 X-Plane 12 目录"')
    sys.exit(2)
PYPLUGINS = os.path.join(XP_ROOT, "Resources", "plugins", "PythonPlugins")

# 模拟玩家坐在成都双流机场跑道头
PLAYER_LAT, PLAYER_LON = 30.578, 103.947
PLAYER_HOUR = 10.0

# 假相机：值由 [8.5] 段按被测飞机的位置现场填，默认全 0（读不到 → 不画字，不崩）
CAM_VIEW = {}


def make_fake_xp():
    xp = types.ModuleType("xp")
    state = {
        "objects": {},      # obj_ref -> path
        "instances": {},    # inst_ref -> {"obj": ref, "pos": None, "auto_shift": False}
        "next": 1,
        "calls": [],
        "strings": [],      # drawString 画出的 2D 文字
    }

    def _new_ref():
        r = state["next"]
        state["next"] += 1
        return r

    def rec(name):
        def _inner(*a, **k):
            state["calls"].append(name)
            return None
        return _inner

    # ---- 菜单 / 主循环 / 绘制
    # 按 xp.pyi 的真实签名实现：菜单是「一个菜单一个 handler + 每项一个 refCon」，
    # 不是「每项一个回调」。以前假 xp 里放了个 addMenuItem 把真机 bug 遮住了。
    state["menus"] = {}
    state["menu_items"] = []
    state["draw_phase"] = None
    state["draw_cb"] = None
    state["menu_handler"] = None

    def createMenu(name=None, parentMenuID=None, parentItem=0, handler=None, refCon=None):
        state["calls"].append("createMenu")
        state["menu_handler"] = handler
        mid = _new_ref()
        state["menus"][mid] = name
        return mid

    def appendMenuItem(menuID=None, name="Item", refCon=None):
        state["calls"].append("appendMenuItem")
        item = _new_ref()
        state["menu_items"].append((menuID, name, refCon, item))
        return item

    def destroyMenu(menuID=None, *a, **k):
        state["calls"].append("destroyMenu")
        return None

    def registerDrawCallback(draw, phase=None, after=0, refCon=None):
        state["calls"].append("registerDrawCallback")
        state["draw_phase"] = phase
        state["draw_cb"] = draw
        return 1

    def unregisterDrawCallback(*a, **k):
        state["calls"].append("unregisterDrawCallback")
        state["draw_phase"] = None
        return 1

    for name in ("unregisterFlightLoopCallback",
                 "drawString", "setMenuItemName", "checkMenuItem"):
        setattr(xp, name, rec(name))

    # 飞行循环要按真实语义记下来：间隔 >0 = 多少秒后调，<0 = 隔几个循环调（-1 即每帧），
    # 0 = 不调用（未激活）。真机上"每帧推进"曾经因为传了 0 而一次都没跑，这里是防复发。
    state["loops"] = []

    def registerFlightLoopCallback(cb, interval=0.0, refcon=None):
        state["calls"].append("registerFlightLoopCallback")
        state["loops"].append((getattr(cb, "__name__", str(cb)), float(interval)))
        return 1

    xp.registerFlightLoopCallback = registerFlightLoopCallback

    for fn in (createMenu, appendMenuItem, destroyMenu,
               registerDrawCallback, unregisterDrawCallback):
        setattr(xp, fn.__name__, fn)

    # 只暴露真实存在的 phase 常量（xp.pyi 里没有 Phase_Modern / Phase_Last）
    xp.Phase_Window = 50
    xp.Phase_Modern3D = 31

    # ---- 地图图层（XPLMMap）：只暴露真实存在的名字
    state["map_layer"] = None
    state["map_hooks"] = []
    state["map_labels"] = []
    state["map_icons"] = []
    state["map_exists"] = True

    xp.MAP_USER_INTERFACE = "MAP_USER_INTERFACE"
    xp.MAP_IOS = "MAP_IOS"
    xp.MapLayer_Markings = 3
    xp.MapLayer_Fill = 2
    xp.MapOrientation_Map = 0
    xp.MapOrientation_UI = 1
    xp.MapStyle_IFR_HighEnroute = 0

    def registerMapCreationHook(mapCreated, refCon=None):
        state["calls"].append("registerMapCreationHook")
        state["map_hooks"].append(mapCreated)

    def mapExists(mapType):
        return 1 if state["map_exists"] else 0

    def createMapLayer(mapType, layerType, delete=None, prep=None, draw=None,
                       icon=None, label=None, showToggle=1, name="", refCon=None):
        state["calls"].append("createMapLayer")
        state["map_layer"] = {"mapType": mapType, "layerType": layerType,
                              "delete": delete, "draw": draw, "icon": icon,
                              "showToggle": showToggle, "name": name}
        return 7                      # 非 0 就是成功

    def destroyMapLayer(layerID):
        state["calls"].append("destroyMapLayer")
        return 1

    def mapProject(projection, latitude, longitude):
        state["calls"].append("mapProject")
        return ((longitude - 100.0) * 10.0, (latitude - 30.0) * 10.0)

    def drawMapLabel(layerID, text, x, y, orientation, rotationDegrees):
        state["map_labels"].append((layerID, text, round(x, 2), round(y, 2)))

    def mapGetNorthHeading(projection, x, y):
        return 0.0

    def drawMapIconFromSheet(layerID, png, s, t, ds, dt, x, y,
                             orientation, rotationDegrees, mapWidth):
        state["map_icons"].append({
            "layer": layerID, "png": png, "s": s, "t": t, "ds": ds, "dt": dt,
            "x": x, "y": y, "orientation": orientation,
            "rotation": rotationDegrees, "width": mapWidth,
        })

    for fn in (registerMapCreationHook, mapExists, createMapLayer, destroyMapLayer,
               mapProject, drawMapLabel, mapGetNorthHeading, drawMapIconFromSheet):
        setattr(xp, fn.__name__, fn)

    # ---- 数据读取
    datarefs = {}

    def findDataRef(name):
        # 真机上 libxplanemp/* 是联机插件注册的自定义 dataref，本机没装那些插件时
        # 查不到——必须让假 xp 也复现这个"查不到"，否则测不出插件自注册这条路径。
        if name.startswith("libxplanemp/"):
            return None
        datarefs[name] = name
        return name

    state["custom_datarefs"] = {}

    def registerDataAccessor(name, dataType=0, writable=-1, **kw):
        # 复现 XPPython3 的注册：成功后 findDataRef 就应该能查到，且可读可写
        state["custom_datarefs"][name] = {"type": dataType, "writable": writable,
                                          "read": kw.get("readFloat"),
                                          "write": kw.get("writeFloat"), "value": 0.0}
        datarefs[name] = name

        class _Ref(object):
            def __repr__(self):
                return "ref(%s)" % name
        return _Ref()

    xp.Type_Float = 1
    xp.Type_Int = 0
    xp.registerDataAccessor = registerDataAccessor

    def readDataf(ref):
        table = {
            "sim/flightmodel/position/latitude": PLAYER_LAT,
            "sim/flightmodel/position/longitude": PLAYER_LON,
            "sim/time/local_time_hr": PLAYER_HOUR,
        }
        table.update(CAM_VIEW)
        return table.get(ref)

    def readDatad(ref):
        v = readDataf(ref)
        return None if v is None else float(v)

    xp.findDataRef = findDataRef
    xp.readDataf = readDataf
    xp.readDatad = readDatad
    # XPPython3 真实 API 的 int 读取（真机名就是 getDatai）——没有它就读不到 window_width
    xp.getDatai = lambda ref: int(readDataf(ref) or 0)
    xp.getDataf = readDataf
    xp.getDatad = readDatad

    # ---- TCAS 覆盖接口（XPLMAcquirePlanes 那一套）
    # 复现真实语义：控制权只能有一个持有者（联机插件占着时 acquire 返回 0）。
    state["tcas"] = {"owner": None, "vals": {}, "acquire": 0, "release": 0, "active": 0}

    def acquirePlanes(aircraft=None, callback=None, refCon=None):
        state["tcas"]["acquire"] += 1
        if state["tcas"]["owner"]:
            return 0
        state["tcas"]["owner"] = "me"
        return 1

    def releasePlanes():
        state["tcas"]["release"] += 1
        state["tcas"]["owner"] = None

    def countAircraft():
        return (63, state["tcas"]["active"], 4 if state["tcas"]["owner"] else 0)

    def setActiveAircraftCount(n):
        state["tcas"]["active"] = int(n)

    def setDatavf(ref, values, offset=0, count=-1):
        state["tcas"]["vals"][ref] = list(values)[:count] if count and count > 0 else list(values)

    def setDatavi(ref, values, offset=0, count=-1):
        setDatavf(ref, values, offset, count)

    def setDatab(ref, values, offset=0, count=-1):
        setDatavf(ref, values, offset, count)

    def setDatas(ref, value, offset=0, count=-1):
        state["tcas"]["vals"].setdefault(ref, {})[offset] = value

    xp.acquirePlanes = acquirePlanes
    xp.releasePlanes = releasePlanes
    xp.countAircraft = countAircraft
    xp.setActiveAircraftCount = setActiveAircraftCount
    xp.setDatavf = setDatavf
    xp.setDatavi = setDatavi
    xp.setDatab = setDatab
    xp.setDatas = setDatas
    xp.findDataRef = findDataRef
    xp.readDataf = readDataf
    xp.readDatad = readDatad

    # ---- 2D 文字（状态行 + 座舱浮字都走这个）
    xp.Font_Proportional = 6

    def drawString(rgb, x, y, text, wordwrap=None, font=None):
        state["strings"].append((int(x), int(y), text))
        return 1

    xp.drawString = drawString

    # ---- 坐标换算（等距投影，误差在米级，够用）
    ref_lat, ref_lon = PLAYER_LAT, PLAYER_LON

    def worldToLocal(lat, lon, alt=0.0):
        # 必须和真实 XPLMWorldToLocal 一致：x 东、y 高度、z 南
        x = (lon - ref_lon) * 111320.0 * math.cos(math.radians(ref_lat))
        z = -(lat - ref_lat) * 110540.0
        return (x, float(alt), z)

    xp.worldToLocal = worldToLocal

    # ---- obj 与实例
    def _note_load_order():
        # X-Plane 在加载 obj 的瞬间就把 ANIM 行绑定到 dataref 上。
        # 如果在注册 libxplanemp/* 之前就 loadObject，起落架动画会被判无效并永久跳过。
        if not state.get("custom_datarefs"):
            state["load_before_reg"] = True

    def loadObject(path):
        _note_load_order()
        if not path or not os.path.isfile(path):
            return 0
        ref = _new_ref()
        state["objects"][ref] = path
        return ref

    def unloadObject(ref):
        state["objects"].pop(ref, None)

    async_pending = {}

    def loadObjectAsync(path, loaded, refCon=None):
        """按真实行为模拟：发起时不回调，随后 flush_async() 才回调。

        这条路径正是"obj 没加载完就建实例 → 空实例 → 3D 里看不见"的分界线，
        所以预检必须真的走一遍。
        """
        _note_load_order()
        state["calls"].append("loadObjectAsync")
        async_pending[path] = (loaded, refCon)
        return None

    def flush_async():
        items = list(async_pending.items())
        async_pending.clear()
        for path, (loaded, refCon) in items:
            loaded(loadObject(path), refCon)

    def createInstance(obj, dataRefs=None):
        # XPPython3 要求 tuple，传 list 会在这里暴露
        if dataRefs is not None and not isinstance(dataRefs, tuple):
            raise TypeError("dataRefs 必须是 tuple，收到 %s" % type(dataRefs).__name__)
        if obj not in state["objects"]:
            return 0
        inst = _new_ref()
        state["instances"][inst] = {"obj": obj, "pos": None, "auto_shift": False,
                                    "datarefs": dataRefs or ()}
        return inst

    def destroyInstance(inst):
        state["instances"].pop(inst, None)

    def instanceSetAutoShift(inst):
        if inst in state["instances"]:
            state["instances"][inst]["auto_shift"] = True

    def _set_pos(inst, position, data=None):
        if inst not in state["instances"]:
            raise RuntimeError("实例不存在")
        if len(position) != 6:
            raise TypeError("position 必须是 6 元组")
        if data is not None and not isinstance(data, tuple):
            raise TypeError("data 必须是 tuple")
        state["instances"][inst]["pos"] = tuple(position)
        state["instances"][inst]["data"] = tuple(data) if data is not None else None

    xp.loadObject = loadObject
    xp.loadObjectAsync = loadObjectAsync
    xp._flush_async = flush_async
    xp.unloadObject = unloadObject

    # ---- 地形探针：模拟"机坪实际比机场参考标高高一截"的情形，
    #      这样才能验证地面飞机用的是探针值而不是参考标高
    xp.ProbeHitTerrain = 0
    GROUND_M = 499.0        # 探针局部坐标；故意比"参考标高换算值 505.05 m"低 6 m，
                            # 用来区分"走局部坐标"和"误走海拔换算"两条路径

    def createProbe(probeType=0):
        return 1

    def probeTerrainXYZ(probe, x, y, z):
        return types.SimpleNamespace(result=0, locationX=x, locationY=GROUND_M, locationZ=z)

    xp.createProbe = createProbe
    xp.probeTerrainXYZ = probeTerrainXYZ
    xp.createInstance = createInstance
    xp.destroyInstance = destroyInstance
    xp.instanceSetAutoShift = instanceSetAutoShift
    xp.instanceSetPositionDouble = _set_pos
    xp.instanceSetPosition = _set_pos

    xp._state = state
    sys.modules["xp"] = xp
    return xp


def make_fake_imgui():
    """按 XPPython3 的 imgui.pyi 签名做替身，并记录绘制内容。

    button() 只对 st["click"] 里的标签返回 True，用来模拟"用户点了这个按钮"。
    """
    ig = types.ModuleType("imgui")
    st = {"texts": [], "buttons": [], "click": set()}

    ig.create_context = lambda: 1
    ig.destroy_context = lambda ctx: None
    ig.set_current_context = lambda ctx: None
    ig.new_frame = lambda: None
    ig.end = lambda: None
    ig.render = lambda: None
    ig.set_next_window_position = lambda a, b, flags: None
    ig.set_next_window_size = lambda w, h, flags: None

    def begin(title, flags=0):
        st["texts"].append("[窗口] %s" % title)

    def text(fmt, *args):
        st["texts"].append(fmt % args if args else fmt)

    def text_colored(t, r, g, b, a=1.0):
        st["texts"].append(t)

    def button(label, width=0, height=0):
        st["buttons"].append(label)
        return label in st["click"]

    ig.begin = begin
    ig.text = text
    ig.text_colored = text_colored
    ig.button = button
    ig.checkbox = lambda label, state: (False, state)
    ig.same_line = lambda position=0.0, spacing=-1.0: None
    ig.slider_float = lambda label, value, lo, hi, fmt="", flags=0, power=0.0: (False, value)

    ig.ALWAYS = 1
    ig.WINDOW_NO_TITLE_BAR = 8
    ig.WINDOW_NO_RESIZE = 64
    ig.WINDOW_NO_COLLAPSE = 32
    ig._st = st
    sys.modules["imgui"] = ig
    return ig


def make_fake_xp_imgui(xp_module):
    """给面板装一条"真机同款"的通路：XPPython3.xp_imgui.Window。

    为什么必须造这个：面板早期在真机上 5 帧就断言崩掉、然后永久停用，
    而当时的自检脚本只走"直绘"分支，全程绿 —— 那次就是被"测试绿、真机红"骗了。
    这里把 xp_imgui 的窗口也模拟出来，让 show/hide/绘制回调/销毁全部真被走到。
    """
    pkg = types.ModuleType("XPPython3")
    sub = types.ModuleType("XPPython3.xp_imgui")
    st = {"created": [], "visible": [], "front": [], "deleted": [], "titles": []}

    class FakeWindow(object):
        def __init__(self, left=100, top=200, right=200, bottom=100, visible=0,
                     draw=None, refCon=None, decoration=1, layer=1):
            self.windowID = 900 + len(st["created"])
            self.draw = draw
            self.geom = (left, top, right, bottom)
            self.decoration = decoration
            self.layer = layer
            st["created"].append(self)

        def setTitle(self, title):
            self.title = title
            st["titles"].append(title)

        def delete(self):
            self.deleted = True
            st["deleted"].append(self)

    sub.Window = FakeWindow
    sub._st = st
    pkg.xp_imgui = sub
    pkg.xp = xp_module
    sys.modules["XPPython3"] = pkg
    sys.modules["XPPython3.xp_imgui"] = sub
    return sub


def main():
    xp = make_fake_xp()
    state = xp._state
    imgui = make_fake_imgui()
    ist = imgui._st

    # 面板在真机上走 xp_imgui 窗口；这段只补 XP 侧窗口函数，
    # 真正的 xp_imgui 替身留到 [7.5] 再装，好让 [7] 单独验"没有 xp_imgui 时的直绘"分支
    win_st = {"visible": [], "front": [], "deleted": [], "created": [], "titles": []}
    if not hasattr(xp, "setWindowIsVisible"):
        def _set_visible(windowID, visible=1):
            win_st["visible"].append((windowID, visible))
        xp.setWindowIsVisible = _set_visible
        xp.bringWindowToFront = lambda windowID: win_st["front"].append(windowID)
        xp.getWindowGeometry = lambda windowID: (24, 680, 464, 120)
        xp.getScreenSize = lambda: (1680, 1050)
        xp.setWindowTitle = lambda windowID, title: None

    entry = os.path.join(PYPLUGINS, "PI_MyCslTraffic.py")
    if not os.path.isfile(entry):
        print("[失败] 找不到已安装的入口：%s" % entry)
        return 2

    # 测试日志单独放临时目录，别混进真机日志（否则用户排查时会被假数据误导）
    import tempfile
    test_log_dir = tempfile.mkdtemp(prefix="mcsl_test_")
    os.environ["MCSL_LOG_DIR"] = test_log_dir

    print("[1] 加载入口 %s" % entry)
    sys.path.insert(0, PYPLUGINS)
    import importlib.util
    spec = importlib.util.spec_from_file_location("PI_MyCslTraffic", entry)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    print("[2] XPluginStart / XPluginEnable")
    pi = mod.PythonInterface()
    problems = []
    pi.XPluginStart()
    # 出厂配置开着滑行，但预检要保证这条分支真被走到：假机场的机位只隔 40~50 m，
    # 把推出距离压到 12 m，否则机尾方向必然贴上邻机、选不出人来。
    _taxi_cfg = pi.cfg.setdefault("traffic", {}).setdefault("taxi", {})
    _taxi_cfg["enable"] = True
    _taxi_cfg["pushback_m"] = 12.0
    pi.XPluginEnable()

    print("[2a] 出厂默认关闭（[general] start_enabled = false）")
    print("    启动后 master=%s，绘制回调 phase=%r，实例 %d 个"
          % (pi.master, state["draw_phase"], len(state["instances"])))
    if "start_enabled" not in (pi.cfg.get("general") or {}):
        problems.append("配置里没有 [general] start_enabled，默认值没落进 cfg")
    if pi.master:
        problems.append("start_enabled=false 时启动后 master 仍是 True（默认没关掉）")
    if state["draw_phase"] is not None:
        problems.append("默认关闭时不该注册绘制回调，phase=%r" % (state["draw_phase"],))
    if state["instances"]:
        problems.append("默认关闭时不该建任何实例，实际 %d 个" % len(state["instances"]))
    # 用真实菜单项打开：后面所有测试都在"用户手动启动"后的状态下跑
    state["menu_handler"](None, "master_on")
    if not pi.master:
        problems.append("点菜单「总开关：恢复全部效果」没能把插件打开")
    print("    点菜单「恢复全部效果」-> master=%s，面板=%s，状态行=%s"
          % (pi.master, pi.show_panel, pi.show_overlay))

    print("[2b] 飞行循环的调度参数（0 = 不调用，<0 才是每帧）")
    loops = dict(state["loops"])
    print("    注册的循环：%s" % ", ".join("%s=%+.1f" % kv for kv in state["loops"]))
    if "ground_loop_cb" not in loops:
        problems.append("没有注册 ground_loop_cb（每帧推进），滑行会回到半秒一跳")
    elif loops["ground_loop_cb"] >= 0:
        problems.append("ground_loop_cb 的间隔是 %+.1f，必须 <0（-1 = 每帧）；"
                        "传 0 在 SDK 里等于不调用" % loops["ground_loop_cb"])
    if loops.get("flight_loop_cb", 1.0) <= 0:
        problems.append("flight_loop_cb 的间隔是 %+.1f，主循环应该是正数秒"
                        % loops.get("flight_loop_cb", 1.0))
    _ret = pi.ground_loop_cb(0.016, 1.0, 1, None)
    if _ret >= 0:
        problems.append("ground_loop_cb 返回 %+.1f：返回 0 等于让 X-Plane 别再调它，"
                        "总开关关一次就再也醒不过来" % _ret)

    print("[3] 跑主循环（玩家在 ZUUU，本地时间 10:00）")
    print("    第一轮：obj 走异步加载，本轮绝不建实例（否则会建出永不渲染的空实例）")
    pi.flight_loop_cb(0.5, 1.0, 1, None)
    print("    第一轮后实例数 %d 个（应为 0），摘要：%s"
          % (len(state["instances"]), pi.mgr.summary_line()))

    # 一架飞机有多个部件（机身 + 涂装层），每轮只能发起/收获一部分，
    # 所以真实加载也是几轮之后才凑齐。这里按真实节奏推进。
    rounds = 0
    for r in range(2, 9):
        xp._flush_async()
        pi.flight_loop_cb(0.5, float(r), r, None)
        rounds = r
        if state["instances"]:
            break
    print("    第 %d 轮凑齐部件，正式建实例" % rounds)

    n_obj = len(state["objects"])
    n_inst = len(state["instances"])
    print("    加载 obj %d 个，创建实例 %d 个" % (n_obj, n_inst))
    print("    摘要：" + pi.mgr.summary_line())

    # 端到端实测每帧推进：0.25 秒应该只挪出"这一步该走的距离"，
    # 而不是"每 0.5 秒跳一大段"，也不是一次调用把好几秒的位移一次补上。
    #
    # 阈值必须按这架飞机**此刻自己的速度**算：`_taxi_cs` 里排第一的那架可能是
    # 五边上 190 kt 的进近机（0.25 s 就该走 24 m），拿推出速度 0.8 m/s 的 0.6 m
    # 去卡它，只会天天报警。真正要抓的是"一次调用补了好几秒的位移"。
    if pi.mgr._taxi_cs:
        _cs0 = sorted(pi.mgr._taxi_cs)[0]
        _st0 = pi.mgr._taxi[_cs0]
        _mode0 = _st0.get("mode")
        _taxi_cfg = pi.mgr.cfg["traffic"].get("taxi") or {}
        if _mode0 == "push":
            _v0 = float(_taxi_cfg.get("pushback_mps", 0.8))
        elif _st0.get("on_ground"):
            _v0 = max(float(_taxi_cfg.get("taxi_mps", 2.5)) * 3.0, 2.0)
        else:
            _v0 = float(_st0.get("speed_kt") or 190.0) * 0.5144
        _lim = max(0.6, _v0 * 0.25 * 1.6 + 0.2)
        _la0, _lo0 = float(_st0["lat"]), float(_st0["lon"])
        time.sleep(0.25)
        _n = pi.ground_loop_cb(0.25, 1.0, 1, None)
        _la1, _lo1 = float(_st0["lat"]), float(_st0["lon"])
        _d = math.hypot((_la1 - _la0) * 110540.0,
                        (_lo1 - _lo0) * 111320.0 * math.cos(math.radians(_la0)))
        print("    每帧推进实测：%s（%s，%.0f m/s）0.25 秒挪了 %.3f m（上限 %.2f），"
              "回调返回 %+.1f" % (_cs0, _mode0, _v0, _d, _lim, _n))
        if _d <= 0.0:
            problems.append("ground_loop_cb 调了一次但飞机没动（每帧推进没接上）")
        elif _d > _lim:
            problems.append("%s 0.25 秒挪了 %.2f m，超过这一步该走的 %.2f m（dt 被重复累加）"
                            % (_cs0, _d, _lim))
    # 天上那些"路过的"到底动没动：走真实创建 + 真实每帧回调，逐架量位移。
    # 用户实测"天空只有一架在动"，离线必须能复现或否证——只测 cycle 那一架是不够的。
    _air0 = {}
    for _cs, _r in (pi.mgr._flights or {}).items():
        _f = _r.get("flight") or {}
        if (_f.get("state") or "") == "gate" or _cs in pi.mgr._taxi_cs:
            continue
        _p = _r.get("pos")
        if not _p or _p[0] is None:
            _p = (_f.get("lat"), _f.get("lon"))
        if _p and _p[0] is not None:
            _air0[_cs] = (float(_p[0]), float(_p[1]), _f.get("state") or "",
                          bool(_r.get("driven")))
    # 入口文件陷阱：XPPython3 只扫描 PythonPlugins\ 下的 PI_*.py，
    # 而资源目录 MyCslTraffic\ 里可能还躺着一份旧的同名入口。
    # 顶层那份要是没跟着升级，mytraffic 包是新代码、每帧回调还是老的
    # （老版不调 tick_air），真机上就表现成"天上的飞机一动不动"。
    try:
        _entry_src = open(entry, "r", encoding="utf-8", errors="replace").read()
        if "tick_air()" not in _entry_src:
            problems.append("入口 %s 是旧版（没有调用 tick_air ），"
                            "请把 MyCslTraffic 目录下的新版入口复制到 PythonPlugins\\ 根目录"
                            % entry)
        _entry2 = os.path.join(PYPLUGINS, "MyCslTraffic", "PI_MyCslTraffic.py")
        if (os.path.abspath(_entry2) != os.path.abspath(entry) and os.path.isfile(_entry2)):
            _a = open(entry, "rb").read()
            _b = open(_entry2, "rb").read()
            if _a != _b:
                problems.append("两份入口不一致：%s 与 %s（升级时容易漏掉顶层那份）"
                                % (entry, _entry2))
    except Exception as exc:
        problems.append("核对入口文件失败：%s" % exc)

    if _air0:
        for _i in range(50):
            time.sleep(0.02)
            pi.ground_loop_cb(0.02, 1.0, 1, None)
        _moved, _still = [], []
        for _cs, _p0 in _air0.items():
            _r = pi.mgr._flights.get(_cs)
            if not _r:
                continue
            _p1 = _r.get("pos")
            _f1 = _r.get("flight") or {}
            if not _p1 or _p1[0] is None:
                _p1 = (_f1.get("lat"), _f1.get("lon"))
            _dd = math.hypot((float(_p1[0]) - _p0[0]) * 110540.0,
                             (float(_p1[1]) - _p0[1]) * 111320.0 * math.cos(math.radians(_p0[0])))
            (_moved if _dd > 1.0 else _still).append("%s/%s%s %.0fm"
                                                     % (_cs, _p0[2], "+driven" if _p0[3] else "", _dd))
        print("    空中推进实测：%d 架空中航班，%d 架真的在动，%d 架没动 %s"
              % (len(_air0), len(_moved), len(_still),
                 ("（" + ", ".join(_still[:6]) + "）") if _still else ""))
        if not _moved:
            problems.append("每帧回调跑了 1 秒，空中的飞机一架都没动（motion 没生效？）")
        elif _still:
            problems.append("空中有 %d 架没动：%s" % (len(_still), ", ".join(_still[:6])))

    # 每架飞机的部件数 = 该飞机用到的 obj 数，核对多部件是否成对创建
    by_obj = {}
    for inst, info in state["instances"].items():
        by_obj.setdefault(info["obj"], 0)
        by_obj[info["obj"]] += 1

    print("\n[4] 实例明细（一机多部件应该是同位置叠加）")
    pos_groups = {}
    for inst, info in state["instances"].items():
        path = state["objects"].get(info["obj"], "?")
        pos_groups.setdefault(info["pos"], []).append(os.path.basename(path))
    for pos, names in pos_groups.items():
        if pos is None:
            print("    [未定位] %s" % ", ".join(names))
            continue
        x, y, z = pos[0], pos[1], pos[2]
        print("    (%8.1f, %8.1f, %6.1f m MSL, hdg %5.1f)  %s"
              % (x, y, z, pos[4], ", ".join(names)))

    # 关键断言：地面飞机的位置必须直接用探针的局部 y，不能经过"海拔英尺"换算。
    # 假探针故意返回 499.0 m（比按海拔换算出来的 1657ft=505.05m 低 6 m，模拟
    # 大地水准面差异）。如果地面飞机正确定位，它的 y 应该正好是 499.0。
    gate_ys = []
    for inst, info in state["instances"].items():
        pos = info["pos"]
        if pos is None:
            continue
        if abs(pos[1] - 499.0) < 0.05 or abs(pos[1] - 505.05) < 0.05:
            gate_ys.append(pos[1])
    if gate_ys:
        exact = sum(1 for y in gate_ys if abs(y - 499.0) < 0.05)
        print("    地面实例 %d 个：直接用探针局部坐标 %d 个，误用海拔换算 %d 个"
              % (len(gate_ys), exact, len(gate_ys) - exact))
        if exact != len(gate_ys):
            problems.append("地面飞机没有走局部坐标路径（会因大地水准面差异沉进地里）")
    else:
        print("    （本轮没有可校验高度的地面实例）")

    # 起落架断言：X-CSL 的 obj 里，起落架是靠 ANIM_hide + libxplanemp/controls/gear_ratio
    # 切换的。实例建的时候没注册这批 dataref、每帧没给值，飞机就永远是收轮姿态，
    # 机身直接趴在地上（用户实测"地面 CSL 机模没有展开起落架"）。
    refs = tuple(getattr(pi.mgr.xp, "_csl_refs", None) or ())
    gear_name = "libxplanemp/controls/gear_ratio"
    n_anim = len(state.get("custom_datarefs") or {})
    print("    自定义动画 dataref 注册 %d 个（应为 10）" % n_anim)
    if n_anim != 10:
        problems.append("CSL 动画 dataref 没全部注册，起落架/灯光会失效")
    if state.get("load_before_reg"):
        problems.append("有 obj 在 dataref 注册之前就被加载了——起落架动画会被永久跳过")
    if gear_name not in refs:
        problems.append("gear_ratio 没注册上，地面飞机必然收着轮子")
    else:
        gi = refs.index(gear_name)
        # 每个实例属于哪架飞机，按"地面/低空进近/高空巡航"算期望的起落架值
        inst_flight = {}
        inst_rec = {}
        live_field = float(getattr(pi.mgr, "_ref_elev_ft", 0.0) or 0.0)
        for _cs, _rec in (getattr(pi.mgr, "_flights", None) or {}).items():
            for _i in _rec.get("insts") or []:
                inst_flight[_i] = _rec.get("flight") or {}
                inst_rec[_i] = _rec
        n_ok = n_bad = 0
        bad_detail = []
        for inst, info in state["instances"].items():
            data = info.get("data")
            fl = inst_flight.get(inst) or {}
            rec = inst_rec.get(inst) or {}
            # 期望值要按**运行中**的高度算，不能按池里那份原始 alt_agl_ft：
            # 被起降循环接管（cyc）或每帧推进（driven）的飞机，高度/地面状态早就
            # 不是池里那个数了——按池值比对会误报"地面飞机收着轮子"。
            gate = (fl.get("state") or "") == "gate"
            agl = float(fl.get("alt_agl_ft", 0.0) or 0.0)
            if rec and (rec.get("cyc") or rec.get("driven")):
                gate = bool(rec.get("on_ground"))
                agl = 0.0 if gate else max(0.0, float(rec.get("alt_ft") or 0.0) - live_field)
            # 起飞/爬升这一段跟进近不是同一个门限：进近 3 000 ft 放轮，
            # 起飞是"确认正爬升率就收轮"（离地 250 ft）。两边口径分开算，
            # 否则离场飞机在 2 000 ft 爬升时会被误判成"该放轮"。
            mode = ((getattr(pi.mgr, "_taxi", {}) or {}).get(fl.get("callsign")) or {}).get("mode") or ""
            fstate = (fl.get("state") or "").lower()
            if gate:
                want = 1.0
            elif rec.get("going_around"):
                # 复飞按"确认正爬升率就收轮"，跟起飞同一套门限
                want = 1.0 if agl < 250.0 else 0.0
            elif mode == "climb" or fstate in ("climb", "climbing"):
                want = 1.0 if agl < 250.0 else 0.0
            elif mode in ("final_in", "final_cr") or fstate == "approach":
                want = 1.0 if agl < 3000.0 else 0.0
            else:
                # 巡航/掠场（overfly）：轮子一律收起
                want = 0.0
            if not data or len(data) != n_anim:
                n_bad += 1
                continue
            if abs(data[gi] - want) > 0.01:
                n_bad += 1
                if len(bad_detail) < 8:
                    bad_detail.append("%s mode=%s 地面=%s 离地 %.0f ft 期望 %.0f 实给 %.0f"
                                      % (fl.get("callsign") or "?", mode or "-", gate, agl,
                                         want, data[gi]))
            else:
                n_ok += 1
        for _ln in bad_detail:
            print("      " + _ln)
        print("    实例动画值：起落架正确 %d 个，错误 %d 个（地面/进近 1.0，爬出 250 ft/巡航 0.0）"
              % (n_ok, n_bad))
        if n_bad:
            problems.append("实例的 gear_ratio 给错了，地面飞机会收着轮子")
        # 灯光必须符合运行习惯：停机位只留红绿白航行灯；滑行中的那架要开滑行灯和防撞灯，
        # 但滑行时绝不开着陆灯/频闪（那是起飞进近和跑道上的事）。
        def _idx(short):
            name = "libxplanemp/controls/" + short
            return refs.index(name) if name in refs else -1
        i_nav, i_land, i_taxi = _idx("nav_lites_on"), _idx("landing_lites_on"), _idx("taxi_lites_on")
        i_strobe, i_beacon = _idx("strobe_lites_on"), _idx("beacon_lites_on")
        taxi_cs = set(getattr(pi.mgr, "_taxi_cs", set()) or set())
        # 起降循环上线后，`_taxi_cs` 里不只有"机坪上滑行"的飞机：还有进近的（空中）、
        # 落地后刚落稳的（park）、正在跑道滑跑的。灯光断言只针对"机坪这一层"：
        # 停稳的 → 只开航行灯；机坪滑行的 → 航行 + 防撞 + 滑行灯；空中/跑道滑跑不参与。
        st_map = dict(getattr(pi.mgr, "_taxi", {}) or {})
        if min(i_nav, i_land, i_taxi, i_strobe, i_beacon) >= 0:
            parked, moving = [], []          # 元素：(数据, 呼号, 阶段)
            for inst, info in state["instances"].items():
                d = info.get("data")
                if not d or not info.get("pos") or abs(info["pos"][1] - 499.0) >= 0.6:
                    continue
                fl = inst_flight.get(inst) or {}
                cs = fl.get("callsign") or ""
                st = st_map.get(cs) or {}
                if st:
                    mode = st.get("mode") or ""
                    if mode in ("park", "hold"):
                        parked.append((d, cs, mode))
                    elif st.get("on_ground") and mode not in ("takeoff", "rollout"):
                        moving.append((d, cs, mode))
                    continue                 # 空中 / 跑道滑跑：不参与机坪灯光断言
                (moving if cs in taxi_cs else parked).append((d, cs, "pool"))
            good_park = [x for x in parked
                         if x[0][i_land] <= 0.5 and x[0][i_taxi] <= 0.5
                         and x[0][i_strobe] <= 0.5 and x[0][i_beacon] <= 0.5]
            bad_move = [x for x in moving
                        if not (x[0][i_taxi] > 0.5 and x[0][i_beacon] > 0.5)
                        or x[0][i_land] > 0.5 or x[0][i_strobe] > 0.5]
            nav_off = [x for x in parked + moving if x[0][i_nav] <= 0.5]
            print("    机位静止 %d 架：只开航行灯 %d 架，误开其他灯 %d 架"
                  % (len(parked), len(good_park), len(parked) - len(good_park)))
            print("    机坪滑行 %d 架：滑行灯+防撞灯正确 %d 架，灯光给错 %d 架"
                  % (len(moving), len(moving) - len(bad_move), len(bad_move)))
            if len(good_park) != len(parked):
                problems.append("静止在机位上的飞机还开着着陆/滑行/频闪/防撞灯")
            if bad_move:
                for x in bad_move[:4]:
                    d, cs, mode = x
                    print("      灯光错在这架：%s(%s) nav=%.1f beacon=%.1f taxi=%.1f "
                          "strobe=%.1f land=%.1f"
                          % (cs, mode, d[i_nav], d[i_beacon], d[i_taxi], d[i_strobe], d[i_land]))
                problems.append("滑行中的飞机灯光不对（应只有航行+防撞+滑行灯）")
            if nav_off:
                problems.append("有地面飞机没开航行灯")
            if nav_off:
                problems.append("有地面飞机没开航行灯")

    print("\n[5] 自动跟随（instanceSetAutoShift）覆盖情况")
    ok_shift = sum(1 for i in state["instances"].values() if i["auto_shift"])
    print("    %d/%d 个实例已开启" % (ok_shift, n_inst))

    print("\n[6] 档位切换后再跑一轮")
    gate_short = []
    for level in ("low", "high", "ultra", "medium"):
        pi._set_level(level)
        pi.flight_loop_cb(0.5, 2.0, 2, None)
        # 第二轮：第一轮里新出现的 obj 只是"预热加载"，这一轮才会真正建实例
        pi.flight_loop_cb(0.5, 2.5, 2, None)
        rep = pi.mgr.last_report or {}
        n_gate = int(rep.get("gate_count") or 0)
        quota = int((pi.cfg["traffic"].get("gate_quota") or {}).get(level, 0))
        flag = "" if n_gate >= quota else "  << 地面不够"
        if n_gate < quota:
            gate_short.append("%s %d<%d" % (level, n_gate, quota))
        print("    %-6s -> 实例 %2d 个（地面 %d，配额 %d）| %s%s"
              % (level, len(state["instances"]), n_gate, quota, pi.mgr.summary_line(), flag))

    print("\n[6.5] 菜单（XPLM 真实模型：一个菜单一个 handler + 每项一个 refCon）")
    keys = [it[2] for it in state["menu_items"]]
    # 分组子菜单在父菜单里有一个 refCon=None 的占位项，真正可点的动作项不含它
    action_keys = [k for k in keys if k is not None]
    labels = [it[1] for it in state["menu_items"]]
    print("    菜单项 %d 个（动作 %d + 分组 %d）：%s"
          % (len(keys), len(action_keys), len(keys) - len(action_keys), " / ".join(labels)))
    print("    refCon：%s" % ", ".join(str(k) for k in keys))
    if len(pi.submenus) != 4:
        problems.append("菜单应分成 4 个子菜单，实际 %d 个" % len(pi.submenus))
    draw_phase_at_enable = state["draw_phase"]
    print("    绘制回调 phase：%r（Phase_Window=50 才对）" % (draw_phase_at_enable,))
    menu_ok = False
    if state["menu_handler"]:
        pi._set_level("medium")
        state["menu_handler"](None, "high")
        menu_ok = pi.cfg["traffic"]["level"] == "high"
        print("    模拟点菜单「高流量」-> 档位 %s" % pi.cfg["traffic"]["level"])
        state["menu_handler"](None, "overlay")
        print("    模拟点菜单「状态行」-> show_overlay=%s" % pi.show_overlay)
        state["menu_handler"](None, "overlay")
        state["menu_handler"](None, "maplayer")
        print("    模拟点菜单「地图标签」-> 开关=%s" % pi.maplayer.enabled)
        state["menu_handler"](None, "maplayer")
        state["menu_handler"](None, "hud")
        print("    模拟点菜单「座舱浮字」-> 开关=%s" % pi.hud.enabled)
        state["menu_handler"](None, "hud")
        # 雷达已并入时刻表页：点旧「雷达」菜单应打开合并后的时刻表页；
        # 这台机器没有 imgui 模块时退回屏幕文字，但状态不能抛异常。
        if "radar" not in keys:
            problems.append("菜单里没有「雷达」入口")
        state["menu_handler"](None, "radar")
        print("    模拟点菜单「雷达（并入时刻表页）」-> sched_tab=%s，面板=%s"
              % (pi.sched_tab, pi.show_panel))
        if pi.sched_tab != "sched":
            problems.append("雷达菜单没有打开时刻表页")
        dat = pi._radar_data()
        if not isinstance(dat, dict) or "flights" not in dat or "runways" not in dat:
            problems.append("_radar_data() 没有返回 flights / runways")
        else:
            print("    雷达数据：本场 %s，跑道线段 %d 条，在飞目标 %d 架"
                  % (dat.get("airport"), len(dat.get("runways") or []),
                     len(dat.get("flights") or [])))
        # 上面的「雷达」菜单已把页面切到合并后的时刻表页；后面还要单独验
        # Traffic 页的档位按钮，所以先切回 live。
        pi.sched_tab = "live"
        try:
            pi.panel.set_mode("live")
        except Exception:
            pass
        # 绘制回调的注册条件：面板和状态行都关掉时，只要标签开着也必须注册，
        # 否则用户把面板一收，3D 里的航班号标签就全没了。
        keep_panel, keep_overlay, keep_hud = pi.show_panel, pi.show_overlay, pi.hud.enabled
        pi.show_panel = False
        pi.show_overlay = False
        pi.hud.enabled = True
        if pi._need_draw() is not True:
            problems.append("面板/状态行关掉后绘制回调不再注册——3D 里的航班号标签会整片消失")
        pi.hud.enabled = False
        if pi._need_draw() is not False:
            problems.append("面板/状态行/标签全关时仍在注册绘制回调")
        pi.show_panel, pi.show_overlay, pi.hud.enabled = keep_panel, keep_overlay, keep_hud
        print("    绘制回调注册条件：面板关+标签开仍需回调，三项全关才不注册")
        state["menu_handler"](None, "dump")
        # 高度微调旋钮：点两下抬高、一下降低，偏移要按预期累计。
        # 写文件的行为要拦住，否则预检会改掉安装目录里的真配置。
        pi._save_offset_ft = lambda v: None
        for _ in range(2):
            state["menu_handler"](None, "alt_up")
        state["menu_handler"](None, "alt_down")
        off = float(pi.cfg["traffic"].get("gate_alt_offset_ft", 0.0))
        print("    模拟点「抬高5ft ×2 + 降低5ft」-> 偏移 %+0.1f ft（应为 +5.0）" % off)
        if abs(off - 5.0) > 1e-6:
            problems.append("高度微调累计不对，得到 %+0.2f" % off)
        state["menu_handler"](None, "alt_reset")
        off = float(pi.cfg["traffic"].get("gate_alt_offset_ft", 0.0))
        print("    模拟点「归零」-> 偏移 %+0.1f ft" % off)
        if abs(off) > 1e-6:
            problems.append("高度归零没生效，得到 %+0.2f" % off)
        pi._set_level("medium")
    else:
        print("    !! createMenu 没接到 handler，菜单项点了不会有反应")

    print("\n[7] 游戏内 ImGui 面板")
    # 真机的调用参数个数随 XPPython3 版本变：本机 4.7.1 实测传 **4 个**位置参数
    # （phase / is_before / refCon / 内部参数）。少收一个就每帧 TypeError、
    # 回调体一行都不执行，面板和标签整体消失，而日志还写着"注册成功"。
    bad = []
    for n_args in (2, 3, 4, 5):
        try:
            pi.draw_cb(*([xp.Phase_Window, 1, None, None, 0][:n_args]))
        except TypeError as exc:
            bad.append("%d 参 -> %s" % (n_args, exc))
    if bad:
        problems.append("draw_cb 回调参数个数不兼容（真机是 4 参）：" + "；".join(bad))
    else:
        print("    2/3/4/5 参调用：全部兼容")
    print("    面板可用：%s，默认显示：%s" % (pi.panel.ok, pi.show_panel))
    ist["texts"].clear()
    ist["buttons"].clear()
    pi.draw_cb(8, None)
    print("    档位按钮：%s" % " | ".join(ist["buttons"]))
    for line in ist["texts"][:10]:
        print("    | " + line)

    ist["click"] = {"High 25"}
    ist["texts"].clear()
    ist["buttons"].clear()
    pi.draw_cb(8, None)
    lv_after_high = pi.cfg["traffic"]["level"]
    print("    点「高 25」-> 档位 %s，列表首行：%s"
          % (lv_after_high, ist["texts"][4] if len(ist["texts"]) > 4 else "?"))

    ist["click"] = {"Low 5"}
    pi.draw_cb(8, None)
    lv_after_low = pi.cfg["traffic"]["level"]
    print("    点「低 5」-> 档位 %s" % lv_after_low)
    ist["click"] = set()

    # 面板开关
    pi._toggle_panel()
    print("    再点菜单隐藏面板 -> show_panel=%s" % pi.show_panel)
    pi._toggle_panel()

    print("\n[7.5] 面板真窗口路径（xp_imgui + XPRenderer，真机走的就是这条）")
    # 上一段走的是"没有 xp_imgui 时的直绘"分支。真机上一旦有 xp_imgui，
    # 每帧的 new_frame/begin/render 全交给它的窗口回调，走的是另一条路 ——
    # 所以必须单独验一遍，否则又是"测试绿、真机红"。
    xp_imgui_stub = make_fake_xp_imgui(xp)
    for _k, _v in xp_imgui_stub._st.items():
        win_st[_k] = _v
    pi.panel.init()
    print("    imgui=%s  能建窗口=%s" % (pi.panel.ok, pi.panel.can_window))
    if not pi.panel.can_window:
        problems.append("装上 XPPython3.xp_imgui 之后面板仍不能建窗口")
    pi.show_panel = True
    made = pi._ensure_panel(force=True)
    win = pi.panel.win
    vis = win_st["visible"][-1] if win_st["visible"] else None
    print("    建窗口=%s 标题=%r 几何=%r 可见=%r 置前次数=%d"
          % (made, getattr(win, "title", None), getattr(win, "geom", None), vis,
             len(win_st["front"])))
    if not made or win is None:
        problems.append("面板建不出 xp_imgui 窗口")
    elif vis != (win.windowID, 1):
        problems.append("面板建出来了但没被设成可见：%r" % (vis,))

    if win is not None:
        # 真机上"画面板"= xp_imgui 每帧回头调我们的 _draw（此时 imgui 已经 new_frame 过）
        ist["texts"].clear()
        ist["buttons"].clear()
        win.draw(win.windowID, None)
        print("    窗口回调画出的前几行：%s" % " | ".join(ist["texts"][:3]))
        if not any("Traffic level" in t for t in ist["texts"]):
            problems.append("窗口回调里没有画出档位区，面板会是一片空白")
        if not any("Low 5" in b for b in ist["buttons"]):
            problems.append("窗口回调里没有档位按钮，点了没反应")
        ist["click"] = {"High 25"}
        win.draw(win.windowID, None)
        ist["click"] = set()
        print("    窗口回调里点「高 25」-> 档位 %s" % pi.cfg["traffic"]["level"])
        if pi.cfg["traffic"]["level"] != "high":
            problems.append("窗口回调里的按钮点了没生效")

        # 时刻表页：菜单点了之后必须是"面板可见 + 处在时刻表页"，不是只改个变量
        win_st["visible"].clear()
        pi._open_sched()
        pi.show_panel = True
        win.draw(win.windowID, None)
        sched_lines = [t for t in ist["texts"]
                       if "flights" in t or "timetable" in t or "airport" in t]
        print("    时刻表页：tab=%s 屏幕文字兜底=%s 可见=%r"
              % (pi.sched_tab, pi.show_sched_text,
                 win_st["visible"][-1] if win_st["visible"] else None))
        print("    时刻表页首行：%s" % (sched_lines[0] if sched_lines else "?"))
        if pi.sched_tab != "sched":
            problems.append("点「打开时刻表」没有切到时刻表页")
        if pi.show_sched_text:
            problems.append("有面板却还开了屏幕文字兜底，两份会叠在一起")
        if not sched_lines:
            problems.append("时刻表页一个字都没画出来")
        if win_st["visible"] and win_st["visible"][-1][1] != 1:
            problems.append("点「打开时刻表」时面板没被显示出来")

        # 总开关必须真的把窗口藏起来、恢复时真的放回来
        pi._set_master(False)
        off = win_st["visible"][-1][1] if win_st["visible"] else None
        pi._set_master(True)
        on = win_st["visible"][-1][1] if win_st["visible"] else None
        print("    总开关：关闭后窗口可见=%r，恢复后=%r" % (off, on))
        if off != 0:
            problems.append("总开关关闭后面板窗口还留在屏幕上")
        if on != 1:
            problems.append("总开关恢复后面板窗口没有回来")

        # 绘制异常不能把面板打死：失败只记数，窗口还在
        orig = imgui.text
        def boom(fmt, *a):
            raise RuntimeError("故意抛的异常")
        imgui.text = boom
        try:
            win.draw(win.windowID, None)
        finally:
            imgui.text = orig
        print("    故意让窗口回调抛异常：窗口还在=%s，失败计数=%d（攒到 5 才重建）"
              % (pi.panel.win is win, pi.panel._errors))
        if pi.panel.win is not win:
            problems.append("窗口回调抛一次异常就把面板窗口拆了（太脆）")

        pi.panel.delete()
        print("    销毁：win.deleted=%s，panel.win=%r，visible=%s"
              % (win.deleted, pi.panel.win, pi.panel.visible))
        if not win.deleted or pi.panel.win is not None:
            problems.append("panel.delete() 没有真正销毁 xp_imgui 窗口")
        pi.show_panel = True
        pi._ensure_panel(force=True)

    print("\n[8] 默认地图图层（每架飞机一个纯黑图标 + 航班号标签）")
    # 地图可能是在插件之后才打开，poll 负责补建
    pi.maplayer.poll()
    ml = state["map_layer"] or {}
    print("    图层 id=%r 名称=%r showToggle=%r 地图存在=%s"
          % (pi.maplayer.layer_id, ml.get("name"), ml.get("showToggle"), state["map_exists"]))
    n_labels = 0
    label_texts = []
    if ml.get("draw"):
        # X-Plane 的真实 draw 回调是 (layer, 若干 float, projection, refcon)
        state["map_labels"].clear()
        ml["draw"](pi.maplayer.layer_id, 0.0, 0.0, 100.0, 100.0, 42, None)
        n_labels = len(state["map_labels"])
        label_texts = [t[1] for t in state["map_labels"]]
        print("    画出标签 %d 个，前三个：%s" % (n_labels, label_texts[:3]))
    else:
        print("    !! 图层没有 draw 回调，地图上什么都不会画")
    icon_calls = []
    if ml.get("icon"):
        # 现行 XPPython3 的 icon 回调签名：bounds 是 list，后面是 zoom / mapUnits /
        # mapStyle / projection / refCon。
        state["map_icons"].clear()
        ml["icon"](pi.maplayer.layer_id, [0.0, 100.0, 100.0, 0.0],
                   42.0, 1.25, 0, None, None)
        icon_calls = list(state["map_icons"])
        print("    画出图标 %d 个，首个：%s"
              % (len(icon_calls), icon_calls[0] if icon_calls else None))
    else:
        print("    !! 图层没有 icon 回调，地图上只有文字")
    live = pi.mgr.map_items()
    print("    对照：当前在飞 %d 架" % len(live))
    if len(icon_calls) != len(live):
        problems.append("地图图标数量 %d 与在飞航班 %d 不一致"
                        % (len(icon_calls), len(live)))
    if not icon_calls:
        problems.append("地图图层没有画出飞机图标")
    else:
        ic = icon_calls[0]
        if not str(ic.get("png") or "").replace("\\", "/").endswith(
                "/data/map_aircraft_black.png"):
            problems.append("地图图标没有使用纯黑飞机 PNG：%r" % (ic.get("png"),))
        if abs(float(ic.get("width") or 0.0) - 18.0 * 1.25) > 0.01:
            problems.append("地图图标宽度没有按 mapUnits 缩放：%r" % (ic.get("width"),))
        if int(ic.get("orientation") or 0) != 0:
            problems.append("地图图标没有按地图方向旋转：orientation=%r"
                            % (ic.get("orientation"),))
        if not (0.0 <= float(ic.get("rotation") or 0.0) < 360.0):
            problems.append("地图图标航向角不在 0~360：%r" % (ic.get("rotation"),))

    print("\n[8.5] 座舱视野浮字（飞机局部坐标 → 屏幕像素）")
    live = pi.mgr.map_items()
    hud_ok = False
    hud_labels = []
    if not live:
        print("    !! 当前没有在飞飞机，无法验证浮字")
    else:
        target = live[0]
        px, py, pz = xp.worldToLocal(target["lat"], target["lon"],
                                     (target.get("alt_ft") or 0.0) * 0.3048)
        # 把相机放到它正南方 2000 m、同高度、朝北（heading 0），飞机必然落在画面正中
        CAM_VIEW.clear()
        CAM_VIEW.update({
            "sim/graphics/view/view_x": px,
            "sim/graphics/view/view_y": py,
            "sim/graphics/view/view_z": pz + 2000.0,
            "sim/graphics/view/view_heading": 0.0,
            "sim/graphics/view/view_pitch": 0.0,
            "sim/graphics/view/view_roll": 0.0,
            "sim/graphics/view/window_width": 1920,
            "sim/graphics/view/window_height": 1080,
            # 真实 dataref 名：field_of_view_deg 是水平，垂直是 vertical_field_of_view_deg
            "sim/graphics/view/field_of_view_deg": 90.0,
            "sim/graphics/view/vertical_field_of_view_deg": 60.0,
        })
        state["strings"].clear()
        pi.show_overlay = False          # 只留浮字，方便数
        pi.draw_cb(50, None)
        hud_labels = [s[2] for s in state["strings"]]
        hud_ok = pi.hud.enabled and any(target["callsign"] in t for t in hud_labels)
        print("    相机对准 %s（%d ft）后画出 %d 行字，样例：%s"
              % (target["callsign"], int(target.get("alt_ft") or 0),
                 len(hud_labels), hud_labels[:2]))
        print("    屏幕坐标样例：%s" % (state["strings"][:2],))
        pi.show_overlay = True

    print("\n[8.7] 总开关（一键关闭 / 恢复整个插件）")
    pi.show_panel = True
    pi.show_overlay = True
    pi.hud.enabled = True
    # 先把 TCAS 打开，才能验证「总开关关闭时把 AI 控制权放掉、恢复时再抢回来」
    tcas_before = pi.tcas.set_enabled(True)
    if not tcas_before:
        problems.append("TCAS 开关打开失败（假 xp 明明没让别人占着）")
    n_before = len(pi.mgr._flights)
    inst_before = sum(len(r.get("insts") or []) for r in pi.mgr._flights.values())
    frames_before = getattr(pi, "_draw_frames", 0)
    state["strings"].clear()
    state["menu_handler"](None, "master_off")
    after = {
        "master": pi.master,
        "panel": pi.show_panel,
        "overlay": pi.show_overlay,
        "hud": pi.hud.enabled,
        "map": bool(getattr(pi.maplayer, "enabled", True)),
        "tcas": bool(getattr(pi.tcas, "enabled", True)),
        "flights": len(pi.mgr._flights),
        "insts": len(state["instances"]),
        "draw_phase": pi.draw_phase,
    }
    print("    关闭后：master=%s 面板=%s 状态行=%s 浮字=%s 地图=%s TCAS=%s "
          "飞机=%d 实例=%d 绘制回调=%r"
          % (after["master"], after["panel"], after["overlay"], after["hud"], after["map"],
             after["tcas"], after["flights"], after["insts"], after["draw_phase"]))
    if after["master"]:
        problems.append("总开关关了但 master 仍是 True")
    for k in ("panel", "overlay", "hud", "map", "tcas"):
        if after[k]:
            problems.append("总开关关闭后 %s 还开着" % k)
    if state["tcas"]["owner"] is not None:
        problems.append("总开关关闭后 TCAS 还攥着 AI 飞机控制权")
    if state["tcas"]["active"] != 0:
        problems.append("总开关关闭后 TCAS 活动目标数没归零（%d）" % state["tcas"]["active"])
    if after["flights"] != 0:
        problems.append("总开关关闭后还剩 %d 架飞机" % after["flights"])
    if after["insts"] != 0:
        problems.append("总开关关闭后还剩 %d 个实例" % after["insts"])
    if after["draw_phase"] is not None:
        problems.append("总开关关闭后绘制回调还挂着")
    if n_before == 0:
        problems.append("关闭前就没有飞机，总开关的清理没被测到")
    # 关着的时候再画一帧：不许出任何文字
    state["strings"].clear()
    pi.draw_cb(8, None)
    if state["strings"]:
        problems.append("总开关关闭后绘制回调还在出字（%d 行）" % len(state["strings"]))
    # 关着的时候主循环也不许刷新
    cnt = pi.update_count
    pi._tick()
    if pi.update_count != cnt:
        problems.append("总开关关闭后主循环仍在刷新")
    print("    关闭时：画 %d 行字、刷新计数 %d→%d（都应为 0 和不变）"
          % (len(state["strings"]), cnt, pi.update_count))

    # 幂等：再点一次关闭必须毫无副作用，也不能把恢复用的快照冲掉
    before = dict(pi._master_saved or {})
    state["menu_handler"](None, "master_off")
    if pi.master or (pi._master_saved or {}) != before:
        problems.append("重复点「关闭全部」把状态或快照改了")
    print("    重复点「关闭」：master=%s，快照 %s（都不该变）"
          % (pi.master, sorted((pi._master_saved or {}).items())))

    state["menu_handler"](None, "master_on")
    back = {
        "master": pi.master,
        "panel": pi.show_panel,
        "overlay": pi.show_overlay,
        "hud": pi.hud.enabled,
        "tcas": bool(getattr(pi.tcas, "enabled", False)),
        "flights": len(pi.mgr._flights),
        "draw_phase": pi.draw_phase,
        "menu": pi.menu is not None,
        "menu_items": len(pi.menu_items),
    }
    print("    恢复后：master=%s 面板=%s 状态行=%s 浮字=%s TCAS=%s 飞机=%d 绘制回调=%r 菜单=%s(%d 项)"
          % (back["master"], back["panel"], back["overlay"], back["hud"], back["tcas"],
             back["flights"], back["draw_phase"], back["menu"], back["menu_items"]))
    if not back["menu"] or back["menu_items"] != len(action_keys):
        problems.append("恢复后菜单失效或可点项数不对（%r / %d 项，应 %d 项）"
                        % (back["menu"], back["menu_items"], len(action_keys)))
    if not back["master"]:
        problems.append("总开关没恢复到 master=True")
    for k in ("panel", "overlay", "hud"):
        if not back[k]:
            problems.append("总开关恢复后 %s 没还原" % k)
    if not back["tcas"]:
        problems.append("总开关恢复后 TCAS 没跟着恢复")
    if back["flights"] <= 0:
        problems.append("总开关恢复后没有重新生成飞机")
    if back["draw_phase"] is None:
        problems.append("总开关恢复后绘制回调没有重新注册")
    if inst_before <= 0:
        problems.append("关闭前就没有实例，清理断言没意义")

    print("\n[8.8] TCAS：把 AI 飞机喂成交通目标")
    # 上一段（总开关恢复）按快照把 TCAS 也打开了，这里要先归零到「关」再测菜单开关
    pi.tcas.set_enabled(False)
    pi.cfg.setdefault("tcas", {})["enable"] = False
    print("    归零：enabled=%s 控制权=%r" % (pi.tcas.enabled, state["tcas"]["owner"]))
    if pi.tcas.enabled or state["tcas"]["owner"] is not None:
        problems.append("TCAS 归零失败（上一段留下的状态没清掉）")
    # 菜单开关（会走 PI._toggle_tcas，写内存配置）
    state["menu_handler"](None, "tcas")
    t_on = bool(pi.tcas.enabled)
    print("    点菜单「TCAS」：enabled=%s 配置=%s 控制权=%r"
          % (t_on, pi.cfg.get("tcas"), state["tcas"]["owner"]))
    if not t_on:
        problems.append("点菜单打不开 TCAS")
    if not pi.cfg.get("tcas", {}).get("enable"):
        problems.append("TCAS 打开后内存配置没跟上")
    # 每帧喂数据：喂完就该有目标、数组长度一致、方位/距离都合理
    state["strings"].clear()
    pi.draw_cb(51, None)
    tr = state["tcas"]
    n_tgt = tr["active"]
    print("    画一帧后：活动目标 %d，override=%s，方位 %s，距离 %s"
          % (n_tgt, tr["vals"].get("sim/operation/override/override_TCAS"),
             (tr["vals"].get("sim/cockpit2/tcas/indicators/relative_bearing_degs") or [])[:3],
             [round(v) for v in (tr["vals"].get(
                 "sim/cockpit2/tcas/indicators/relative_distance_mtrs") or [])[:3]]))
    if n_tgt <= 0:
        problems.append("TCAS 开着但一帧下来没有任何目标")
    if tr["vals"].get("sim/operation/override/override_TCAS") != [1]:
        problems.append("TCAS 开着但 override_TCAS 不是 1")
    for dr in ("sim/cockpit2/tcas/indicators/relative_bearing_degs",
               "sim/cockpit2/tcas/indicators/relative_distance_mtrs",
               "sim/cockpit2/tcas/indicators/relative_altitude_mtrs",
               "sim/cockpit2/tcas/targets/modeS_id",
               "sim/cockpit2/tcas/targets/ssr_mode"):
        vals = tr["vals"].get(dr)
        if not vals or len(vals) != n_tgt:
            problems.append("TCAS 数组 %s 长度不对（%r）"
                            % (dr.split("/")[-1], None if not vals else len(vals)))
    ssr = tr["vals"].get("sim/cockpit2/tcas/targets/ssr_mode") or []
    if any(v not in (3, 5) for v in ssr):
        problems.append("TCAS 写了 mode C/GND 以外的应答机模式: %r" % (ssr,))
    dis = tr["vals"].get("sim/cockpit2/tcas/indicators/relative_distance_mtrs") or []
    if dis and dis != sorted(dis):
        problems.append("TCAS 目标没有按距离由近到远排")
    # 面板上要能看到 TCAS 状态（英文、纯 ASCII）
    pi.show_panel = False
    d = pi._panel_data()
    print("    面板数据里的 TCAS 行：%r（tab=%s）" % (d.get("tcas"), d.get("tab")))
    if not str(d.get("tcas", "")).startswith("ON"):
        problems.append("面板数据没反映出 TCAS 已开")
    # 再点一次关掉：override 归 0、控制权放掉
    state["menu_handler"](None, "tcas")
    print("    再点一次：enabled=%s 控制权=%r override=%s"
          % (pi.tcas.enabled, tr["owner"],
             tr["vals"].get("sim/operation/override/override_TCAS")))
    if pi.tcas.enabled:
        problems.append("再点一次菜单没关掉 TCAS")
    if tr["owner"] is not None:
        problems.append("关掉 TCAS 后仍握着 AI 飞机控制权")
    if tr["vals"].get("sim/operation/override/override_TCAS") != [0]:
        problems.append("关掉 TCAS 后 override_TCAS 没归 0")
    # 控制权被别人占着时，菜单点开必须失败但不崩、也不写 override
    tr["owner"] = "vatsim"
    state["menu_handler"](None, "tcas")
    print("    被联机插件占着时点开：enabled=%s（应为 False）" % pi.tcas.enabled)
    if pi.tcas.enabled:
        problems.append("控制权被别人占着还显示 TCAS 已开")
    tr["owner"] = None

    print("\n[9] XPluginDisable / XPluginStop")
    pi.XPluginDisable()
    pi.XPluginStop()
    left_inst = len(state["instances"])
    left_obj = len(state["objects"])
    print("    停止后残留实例 %d 个、残留 obj %d 个（都应为 0）" % (left_inst, left_obj))

    problems2 = []
    if len(state["instances"]) != 0 or len(state["objects"]) != 0:
        problems.append("停止后没有清理干净")
    if len(action_keys) != 21:
        problems.append("可点菜单项应为 21 个（含并入时刻表页的雷达入口），实际 %d 个" % len(action_keys))
    for need in ("sched", "sched_export", "master_off", "master_on", "tcas", "radar"):
        if need not in keys:
            problems.append("菜单里缺 %s 项" % need)
    for need in ("alt_up", "alt_down", "alt_reset"):
        if need not in keys:
            problems.append("菜单里缺高度微调项 %s" % need)
    if "maplayer" not in keys:
        problems.append("菜单里没有地图标签开关")
    if "hud" not in keys:
        problems.append("菜单里没有座舱浮字开关")
    if not hud_ok:
        problems.append("座舱浮字没画出来（相机对准飞机时也没有字）")
    if live and len(hud_labels) < 1:
        problems.append("座舱浮字一行都没有")
    if gate_short:
        problems.append("地面飞机少于配额：" + "; ".join(gate_short))
    if not pi.maplayer.layer_id:
        problems.append("地图图层没创建出来（地图上看不到航班）")
    if not n_labels:
        problems.append("地图图层没有画出任何标签")
    if live and n_labels != len(live):
        problems.append("地图标签数 %d 与在飞架数 %d 不一致" % (n_labels, len(live)))
    if live and label_texts and not any(t.startswith(live[0]["callsign"]) for t in label_texts):
        problems.append("地图标签里没有航班号（第一个应类似 %s）" % live[0]["callsign"])
    if not menu_ok:
        problems.append("菜单 handler 没能切档（点了不会有反应）")
    if draw_phase_at_enable != 50:
        problems.append("绘制回调没注册在 Phase_Window（当前 %r）" % (draw_phase_at_enable,))
    if ok_shift != n_inst and n_inst:
        problems.append("有实例没开 instanceSetAutoShift")
    if not pi.panel.ok:
        problems.append("面板没能初始化")
    if lv_after_high != "high":
        problems.append("面板点「高 25」没切成 high，实际 %s" % lv_after_high)
    if lv_after_low != "low":
        problems.append("面板点「低 5」没切成 low，实际 %s" % lv_after_low)
    if not any("CCA" in t or "CES" in t or "CSC" in t for t in ist["texts"]):
        problems.append("面板航班列表没出现航班号")

    print("\n==== 结论 ====")
    if problems:
        for p in problems:
            print("  [问题] " + p)
        return 1
    print("  全部通过：安装布局、CSL 扫描、多部件实例化、坐标换算、ImGui 面板交互、清理都正常")
    return 0


if __name__ == "__main__":
    sys.exit(main())
