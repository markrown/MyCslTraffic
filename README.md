# MyCslTraffic — X-Plane 12 本地航班池 AI 交通

**Offline flight-pool AI traffic for X-Plane 12** · 纯离线 · 不联网 · 不碰 ADS-B

---

## ⚠️ 尚未翻译：本项目只有中文 / Not translated: Chinese only

游戏内菜单、面板文字、配置注释、README 与使用说明都是**中文**写成的，**目前没有做英文本地化，软件里也没有英文界面**。
The in-sim menus, panel strings, config comments, README and user guide are written in **Chinese**. **No English localization has been done** — the software has no English UI.

下面这段英文只是给国际用户的仓库介绍，**不代表项目已经支持英文**。
The English text below is only a repository introduction for international users; it does **not** mean the project supports English.

> 使用说明以中文版 `docs/使用说明_中文.md` 为准（另有一份英文对照 `docs/User-Guide_EN.md`，但游戏里看到的仍是中文）。
> The authoritative guide is the Chinese one, `docs/使用说明_中文.md`; an English companion copy exists at `docs/User-Guide_EN.md`, but what you see in the sim is still Chinese.

## 简介（中文）

**MyCslTraffic** 是一个纯离线的 X-Plane 12 AI 交通插件：它自己维护「机场航班池」JSON，
进游戏后按**你所在的机场**和**模拟时间**挑航班，用你本机已装好的 **X-CSL** 模型把飞机摆到机场里 ——
进近、离场、停廊桥、高空飞越都有。不联网、不读 ADS-B、不下载模型，你的机模库就是它的全部素材。

- **14 个大陆枢纽航班池 + 1 个全局保底池**，共 596 条示例航班（588 条带起讫 + 8 条保底），进哪个机场就自动切哪个池
- **四档流量**：低 5 / 中 15 / 高 25 / 极高 35，任何档位至少 5 架，30 nm 之外不选
- **按真实涂装配机型**：本机 IVAO_CSL 实测 5303 条涂装、91 种机型、1375 家航司，池里 596 条航班全部精确命中本航司涂装
- **停在真实机位**：14 个机场 3843 个机位取自 apt.dat，就近选位，并分几架到 250–1000 m 外，保留机坪纵深
- **地面有动作**：倒车推出（机头朝向不变）→ 贴滑行中心线边走边转滑出
- **进离港时刻表**：当日班次、机型、航线（起飞机场-到达机场）、落地/进近按实时风在主用跑道两端之间换端（如双流 02R↔20L），起飞分到同向的平行第二跑道（如 02L）；找不到合格第二跑道时回退单跑道。可翻页、可导 CSV
- **每架知道自己从哪到哪**：池里每条航班都有一对机场码（`dep_icao` / `arr_icao`），进近就从起飞机场那个方向进场、离场朝目的地走；
  列表里地面那架显示的是「本场-下一站」（`ZUUU-ZULZ`），不会被读成在别的机场起飞；
  默认 14 个池已整体重生成、每条自带起讫（588 条）；自己改的池没填也没关系，按呼号确定性派生（同一呼号永远同一对），只算方位
- **标签两套**：默认地图上是纯黑飞机轮廓（随航向旋转）+ 航班号 + 高度/滑行状态（XPLMMap 图层，不占槽位、不影响 TCAS）；
  座舱 3D 标签是三行：起讫航线 / 航班号 / 机型+状态+距离。滑行状态区分 `DEP RWY 02L`（离港+实际跑道）与 `ARR GATE 105`（进港+停机位）
- **可选 TCAS 注入**（默认关）：把 AI 飞机变成交通仪表认得的目标，只写 mode C / GND，不会给你下发避让指令
- **雷达与时刻表同页**：打开「进离港时刻表 + 雷达」后，左栏是班次表、右栏是以本机为中心的默认 20 NM 雷达画布，
  自动每 2.5 NM 一圈共 8 圈，跑道画成线段，每个目标一个点 + 18 px 航向线 + 呼号/高度/航线，最多 20 个标签；
  不再另开独立雷达窗口，**鼠标在右栏内滚轮或点按钮可缩放到 4–160 NM**，缩放落到整数预设档位、圈距自适应
- **独立航班池编辑器**（Tkinter，双击 `启动编辑器.bat`）：不进游戏就能摆飞机、拖时间轴预览、随机填充、扫 CSL 索引
- **可调**：`config.toml` 里档位、半径、打分权重、刷新间隔、地面配额全可改；菜单里一键「重新载入配置」
- **默认不启动**：`[general] start_enabled = false`，进游戏先什么都不装，点菜单「启动 / 恢复全部效果」才动
  （多人连飞时最省心：不会和联机交通抢机位/TCAS）

运行环境：**X-Plane 12 + XPPython3**，X-CSL 模型需自己装（插件只读取，不修改、不下载）。

当前状态：v1.1.3（修正接地点：飞机在跑道入口内约 222 m 的瞄准点接地，不再落到入口外；下滑剖面按入口内接地点重新对齐，道面标高探针也改到跑道内接地点；雷达已并入时刻表页，左栏班次表、右栏雷达同页显示，不再另开独立窗口；内置地图补上纯黑飞机轮廓图标并随航向旋转；雷达缩放改为整数档位、圈距优先整除半径、默认半径 20 nm）。平行双跑道分开运行；滑行标签显示 DEP/ARR、实际跑道/停机位；座舱标签起讫航线、离港最短路、菜单与面板分区等 v1.1.2 能力保持不变。
各版本改了什么见 [CHANGELOG.md](CHANGELOG.md)。

## Introduction (English)

**MyCslTraffic** is an entirely offline AI-traffic plugin for X-Plane 12. It keeps its own per-airport
"flight pools" (plain JSON), picks flights according to **the airport you are at** and **the simulated time**,
and places them using the **X-CSL** models you already have installed — on approach, departing, parked at a
gate, or overflying at altitude. No network access, no ADS-B, no model downloads: your existing CSL library
is the whole asset base.

- **14 hub flight pools + 1 global fallback pool**, 596 sample flights; the pool switches automatically with your airport
- **Four traffic levels**: 5 / 15 / 25 / 35 aircraft, always at least 5, nothing beyond 30 nm is selected
- **Aircraft types matched to real liveries**: 5303 liveries, 91 types and 1375 airlines measured on the
  IVAO_CSL package, and all 596 pool flights resolve to their own airline's livery
- **Real parking stands**: 3843 stands for 14 airports extracted from `apt.dat`, nearest-first, with a few
  aircraft deliberately parked 250–1000 m away so the apron keeps some depth
- **Ground motion**: straight-back pushback (nose heading unchanged), then a turn while following the taxi centerline
- **Departure/arrival timetable**: movements, aircraft type, route (origin–destination), runway chosen from live wind
  (parallel runways split between arrivals and departures), paged, CSV export
- **Every aircraft knows where it comes from and goes**: give a pool entry an origin/destination pair
  (`dep_icao` / `arr_icao`) and arrivals appear on their origin's side of the field heading in, departures point at
  their destination. Existing pools need no rebuild — a pair is derived deterministically from the callsign
  (same callsign, same pair forever) purely for the bearing, without touching the files
- **Two label layers**: a pure-black aircraft icon rotated to its heading plus callsign + altitude/taxi status on the
  default map (XPLMMap layer — no multiplayer slots, no TCAS side effects), and three-line 3D cockpit tags:
  route / callsign / type+status+distance.
  Taxiing departures show `DEP RWY 02L`; arrivals show `ARR GATE 105`
- **Optional TCAS injection** (off by default): feeds the AI aircraft to your traffic instruments as mode C / GND
  targets only — it will never command a resolution advisory
- **Radar and timetable on the same page**: open "进离港时刻表 + 雷达" and the left column is the timetable while
  the right column is a 20 NM radar canvas by default centred on your own ship (2.5 NM rings, 8 rings), with runways as
  segments and each target as a dot + 18 px heading line + callsign/altitude/route (up to 20 labels). There is no
  separate radar window any more; **zoom 4–160 NM via wheel over the right column or buttons**, ring spacing adapts
- **Standalone flight-pool editor** (Tkinter, `启动编辑器.bat`): place aircraft, scrub the clock for a preview,
  random-fill a pool, scan your CSL index — all without starting X-Plane
- **Tunable**: levels, radii, scoring weights, refresh interval and ground quotas all live in `config.toml`,
  reloadable from the in-sim menu
- **Disabled by default**: `[general] start_enabled = false` — nothing loads until you click
  「启动 / 恢复全部效果」 in the menu (the least painful choice when you fly online)

Requirements: **X-Plane 12 + XPPython3**. The X-CSL models are yours to install — this plugin only reads them.

---

## 1. 能力边界（先说清楚，避免期待错位）

做：
- 按玩家所在机场自动切池（14 个大陆枢纽池 + 1 个全局保底池，共 596 条示例航班（588 条带起讫 + 8 条保底））
- 四档流量：低 5 / 中 15 / 高 25 / 极高 35，任何档位保底不少于 5 架
- 排序偏好：国内航司 > 离你更近 > 进近/离场优先 > 本地有 CSL 模型
- X-CSL 自动扫描 + 机型/航司读取 + `manual_map.json` 人工兜底
- 菜单按功能分成交通流量、窗口与显示、时刻表与工具、高级调整四组，切档位、重载配置、写状态日志都在对应组里
- **默认地图（M 键）上给每架飞机画纯黑轮廓图标，并标出航班号 + 高度/滑行状态**（XPLMMap 图层，不占机位、不影响 TCAS）
- **进离港时刻表**（面板「时刻表」页）：当日到场/离场班次、机型、**使用跑道**（按实时风选逆风端，
  落地只在主用跑道两端之间按风换端，起飞分到同向的平行第二跑道；没有合格第二跑道则回退单跑道）、状态；可翻页，可导出 CSV
- **地面滑行**：倒车推出 → 贴滑行中心线边走边转滑出（ZUTF 无滑行道数据时静止）
- **天上的背景航班在飞**：每帧沿机头方向推进（不是半秒一跳），离机场 40 NM 回收、
  过 3 分钟按池重新出现；**停机位上的飞机一律钉死不动**（`[motion] enable` 只认空中的）
- **真的起降**：进近沿五边 3° 下滑接地、减速滑跑、脱离、滑到机位停稳；离场推出 → 沿滑行道最短路滑到跑道口 → 对正 →
  145 kt 抬轮 → 爬升，**离开机场 40 NM 销毁**（详见「真正的起降循环」一节）

已验证的事实（不是估计）：
- 扫你本机的 IVAO_CSL 包：**5303 条涂装、91 个机型、1375 家航司、0 个缺失文件、1.3 秒**
- 池里 596 条航班 **全部精确命中**本航司涂装（0 条降级、0 条缺失）
- 一机多部件（机身 + 涂装层）能正确拆开叠加，11 架飞机 = 22 个实例，位置完全重合
- 14 个机场 **41 条跑道**从 apt.dat 实测抽出（双流 02R/20L、02L/20R 各 3602 m）

不做（第一版刻意砍掉，保持小而稳）：
- 不联网取航班、不读 ADS-B、不解析 WorldTraffic 数据
- 不做复飞 / 等待 / 完整 ATC 状态机（滑行、推出、进近落地、起飞爬升**已经实现**）
- 不下载 CSL 模型，模型要你自己装好
- 不做真实 SID/STAR 与航路寻路（进近只按跑道延长线的 3° 剖面飞，不读导航库）
- 不接管 ATC（时刻表里的跑道只是"当时应该用哪条"，不会真的指挥飞机）

---

## 2. 目录结构

```
XPlane12-AITraffic/
├── 启动编辑器.bat           ← 双击打开航班池编辑器
├── README.md
├── CHANGELOG.md             ← 各版本改了什么（v1.0.1 起）
├── LICENSE
├── 安装说明.txt             ← 和 docs\安装说明.txt 同一内容（有意放两份：怕人不翻子目录）
├── docs/                    ← 使用说明（中英文各一份，给自己/给别人看）
│   ├── 使用说明_中文.md
│   ├── User-Guide_EN.md
│   ├── 航班编辑器使用说明.txt
│   ├── 安装说明.txt
│   ├── 开发路线图.md
│   └── 示例_时刻表_ZUUU.csv
├── plugin/                  ← 交付源；已同步到 X-Plane 的 PythonPlugins
│   ├── PI_MyCslTraffic.py   ← 插件入口（XPPython3 认 PI_ 前缀，只扫顶层）
│   ├── config.toml          ← 全部可调参数
│   ├── mytraffic/           ← 核心库（配置/机场/池/CSL/XPLM 封装/调度/面板/地图图层/雷达/起降几何）
│   │   └── circuit.py       ← 起降几何：3° 下滑剖面、五边、滑跑、脱离、40 NM 边界（纯函数）
│   ├── flight_pools/        ← 机场航班池 + fallback_pool.json
│   ├── rules/manual_map.json← CSL 人工兜底映射
│   └── data/airport_list.json
├── editor/editor.py         ← 编辑器
└── tools/                   ← 31 个脚本：check_*.py 逐项自检，extract_*.py 从 apt.dat 抠数据
    ├── seed_pools.py        ← 批量生成/重建航班池（按真实涂装矩阵配机型）
    ├── selftest.py          ← 离线自检（配置/池/CSL/限流/定位/排序/降级）
    ├── ui_smoke.py          ← 编辑器界面冒烟测试
    ├── check_real_csl.py    ← 扫真实 CSL 包，报告机型/航司/多部件/匹配抽查
    ├── check_pool_match.py  ← 逐条核对池里航班能否拿到本航司涂装
    ├── check_fill.py        ← 随机填充/地面优先/进近配额自检（39 项）
    ├── respace_approach.py  ← 把池里同跑道的进近机就地重排成 5 NM 一间（不重生成池）
    ├── check_circuit.py     ← 起降循环自检（进近 3° 剖面对地、接地、滑跑脱离、滑入机位、40 NM 销毁）
    ├── check_landing_gap.py ← 离线跑 20 分钟落地：五边前后间隔、相邻落地间隔、复飞次数
    ├── precheck_install.py  ← 不开游戏验证已安装插件（虚拟 xp，端到端）
    └── …                    ← check_levels / check_gate_near / check_gate_far / check_schedule /
                               check_panel_sched / check_tcas / check_hud / check_radar / check_taxi_path /
                               check_routes / check_alts / check_gate_groups / check_obj_pivot / extract_gates /
                               extract_runways / extract_taxiways
```

---

## 3. 安装（本机已完成）

> 面向使用者的分步安装说明——含可直接粘贴的复制命令、CSL 路径校验、离线预检、卸载方法——
> 在 `docs\使用说明_中文.md` 第二节（英文版 `docs\User-Guide_EN.md` 第 2 节）。

实际位置：

```
X-Plane 12\Resources\plugins\PythonPlugins\
├── PI_MyCslTraffic.py          ← 入口，必须在顶层
└── MyCslTraffic\               ← 资源：mytraffic 包 / config.toml / flight_pools / rules / data
```

CSL 用的是现有包，**没有移动它**：
`X-Plane 12\Resources\plugins\IVAO_CSL\CSL`（x-csl.ru 下载、经 swift 转换）。
`config.toml` 的 `[csl] search_dirs` 第一项已指向它。

重新安装 / 换机器：

1. 确认 XPPython3 已装（`Resources\plugins\XPPython3`），它自带的示例能跑
2. `PI_MyCslTraffic.py` → `PythonPlugins\`（**顶层**，XPPython3 不递归子目录）
3. `mytraffic\`、`flight_pools\`、`rules\`、`data\`、`config.toml` → `PythonPlugins\MyCslTraffic\`
4. 装完先预检：`python tools\precheck_install.py`（不用开游戏）

> 同步请用 `robocopy 源 目标 /MIR`。`Copy-Item -Recurse` 在目标已存在时会嵌套成
> `mytraffic\mytraffic`，结果是装成旧代码——这个坑已经踩过一次。

> **升级时最容易漏第 2 步。** `PI_MyCslTraffic.py` 在 `PythonPlugins\` 顶层和
> `MyCslTraffic\` 里各有一份；只换了里面那份，XPPython3 加载的还是顶层那份旧入口，
> 于是 `mytraffic` 包是新代码、每帧回调是老代码——天上除了一架走起降循环的，其余全钉住不动。
> `precheck_install` 会核对这两份是否一致，报"入口是旧版"就照它说的覆盖。

---

## 4. 进游戏怎么用

> **默认是关着的。** `[general] start_enabled = false`，加载后不装飞机、不弹面板、不注册绘制回调。
> 要用就点菜单 **「启动 / 恢复全部效果」**，下一秒飞机就到机坪（不重载模型）。想回到加载即启动就把
> 这项改成 `true`。
>
> **多人连飞（VATSIM / IVAO / Swift 等）时务必关掉本插件**：它占 AI 机位、TCAS 那部分还会去抢
> AI 飞机控制权，和联机交通叠加会互相打架。默认关闭就是为了防止你忘了关——连飞前确认它是「关闭」状态。

菜单 `MyCslTraffic`：

| 顶层 / 子菜单 | 菜单项与作用 |
|---|---|
| 顶层 | **启动 / 恢复全部效果**、**关闭全部效果（清空飞机）**：两项都幂等，清空/恢复飞机、面板、标签、雷达、TCAS 和绘制回调；加载后默认关闭，要用先点「启动 / 恢复全部效果」 |
| 交通流量 | **低流量 (5 架) / 中流量 (15 架) / 高流量 (25 架) / 极高流量 (35 架)**：立即切档，下一轮刷新生效 |
| 窗口与显示 | **交通面板显示 / 隐藏**、**进离港时刻表 + 雷达 打开**（左表右图同页）、**雷达（已并入时刻表页） 打开**、**屏幕状态行显示 / 隐藏**、**地图航班标签显示 / 隐藏**、**座舱航班浮字显示 / 隐藏** |
| 时刻表与工具 | **导出当前机场时刻表 CSV**（存到 `logs\时刻表_<ICAO>_<日期>.csv`）、**飞机缓慢漂移 开/关**、**TCAS 交通目标 开/关**、**重新载入配置 / CSL 索引**（改完配置/池/CSL 不用重启）、**把当前状态写进日志** |
| 高级调整 | **地面飞机抬高 5 ft / 降低 5 ft / 地面高度偏移归零**、**调试：把飞机挪到眼前** |

状态行示例：
```
AI medium @ ZUUU (0.0 nm) | shown 15/15, ground 6, nearest 0.0 nm | farthest 9.6 | off-hours 2 | out-range 9 | no model 0
```

状态行同样是英文（`drawString` 默认字体没有中文字形，中文会变成方块）。

「ground 6」= 这一轮有 6 架停在 apt.dat 真实机位上（坐标来自 `plugin/data/gates.json`，
14 个机场共 3843 个机位，不是绕机场参考点随机撒的）。四档地面数由
`[traffic.gate_quota]`（下限 4/6/9/12）与 `[traffic.gate_cap]`（上限 5/9/12/15）双向夹住，
实测四档为 `5+4 / 15+6 / 25+9 / 35+15`（总数+地面），所以一进游戏往窗外看就必然有飞机停在廊桥边。

> 配额能不能真的填满，取决于**池里那时有多少条地面航班**。旧池/旧版随机填充把地面时段写成 6–23，
> 23 点一过全被时段过滤，日志只剩 `ground 1`——这就是用户说的"地面只有一架飞机"。
> 现在两头都补了：`gate_ignore_hours = true`（默认）让停机位航班不按时段消失，
> 编辑器的随机填充也改成**地面优先**（见下节）。

进近那边有个对应的配额 `[traffic.approach_quota]`（下限 3/4/5/6）：五边按 5 NM 一架铺开
（队头 3 NM，3 / 8 / 13 / 18 / 23 / 28 NM），30 NM 硬裁剪之内正好 6 架。进近机容易被近处的
地面/过境机挤出名额；只剩一两架时前机一落地、后机一复飞，跑道就空着等人
（日志里是 `[CYCLE] 可以进场的都在复飞`）。`pool.py` 用没入选的离场/过境航班顶上，不动地面配额。

**这些机位是按你当前位置就近挑的**（`traffic._bind_nearby_gates`，`[traffic] gate_nearby`）：
你站在哪片停机坪，飞机就停在最近的几个空机位上。双流实测最近 70 m；首都 159 m、浦东 245 m
（`tools/check_gate_near.py`）。绑定按航班号记住，滑行时不会跟着跳，
只有换机场或移动超过 400 m 才重排。关掉这个开关就退回池里写死的机位。

> 这条是用户实际反馈逼出来的：早先池里的 gate 航班按"机场参考点 + 方位距离"撒，
> 最近的一架也在 0.79 nm（约 1.5 km）外的航站楼另一头，地图上标着"在旁边"，
> 3D 窗口里却一架也看不见。

**但"全部离你最近"做过头又失真了**（`[traffic.gate_far]`）：一圈飞机围着你的座舱、
远处廊桥一片空，机坪像模型展台，没有纵深感。现在中档及以上会从地面机群里分几架停到
几百米外：`low 0 / medium 3 / high 5 / ultra 7` 架，距离卡在 250–1000 m（1 km 外看不清，
等于白摆），`keep_near = 2` 保证眼前至少还留两架。挑法是把远区机位按距离等分成 N 段、
每段取一个，所以几架会散在不同廊桥区而不是挤在同一个桥位排；近端先挑、远端后挑的顺序
保证远区机位不会被近端抢占。实测双流站在滑行道旁、medium 档：远端三架分别在 265 / 554 / 830 m
（`tools/check_gate_far.py`）。

### 默认地图上的飞机图标与航班号标签

按 **M** 打开默认地图，每架 AI 飞机都会显示一个**纯黑飞机俯视轮廓**（机头按实际 `heading` 旋转），旁边标出航班号和高度或滑行状态（`CCA4101  3800 ft`、`CCA4102  DEP RWY 02L`、`CCA4101  ARR GATE 105`、静态停机 `GND`）。
没看到字就去地图右上角的 **Layers** 里勾上 `MyCslTraffic 航班`（默认开）。

走的是 `XPLMMap` 图层 API（`registerMapCreationHook` + `createMapLayer` + `mapProject` + `drawMapLabel` + `icon`/`drawMapIconFromSheet`），
**不占 multiplayer 槽位、不写 dataref、不影响 TCAS**，所以 35 架全能标出来，关掉即消失。
没走槽位路线的原因写在 `docs\使用说明_中文.md` 的 3.3 节：槽位只有 19 个、会和 swift/xPilot 抢、
X-Plane 会额外渲染一个模型叠成两架、退出必须还原 override。

局限：这层标签只在**地图上**，3D 世界里另有一套（见下一节）。

### 座舱视野里的航班号浮字（`mytraffic/hud.py`）

坐在座舱里往外看，机身标签分三行：最上方是起讫航线（`ZUUU-ZLXY`），中间是亮黄航班号（`CCA4101`），
下方是机型 + 高度/滑行状态 + 距离（`A320  3800ft  3.2nm` 或 `A320  DEP RWY 02L  1.2nm` /
`A320  ARR GATE 105  1.2nm`）。只画 20 nm 内且真在画面里的（背后/视场外自动跳过），最多 25 架。

实现：读 `sim/graphics/view/view_x/y/z`、`view_heading/pitch/roll`、`field_of_view_horizontal/vertical_deg`、
`window_width/height`，把 `worldToLocal` 得到的飞机局部坐标做透视除法 → 屏幕像素 → `XPLMDrawString`。
**纯绘制**：不写任何 dataref、不碰 TCAS、不影响你操纵。

坐标约定（唯一容易搞反的地方，`tools/check_hud.py` 用几何断言钉死）：
X 东 / Y 上 / Z 南；heading 真北顺时针；屏幕原点在**左下角**。

两个踩过的坑（都在 `xp_layer.read_int` / `hud._read_camera` 里留了注释）：

1. XPPython3 读 dataref 的函数叫 **`getDatai` / `getDataf` / `getDatad`**，没有 `readData*`；
   `XPLMGetDatad` 只对 double 有效，拿它读 int 会得到 0。`window_width` 是 int，
   所以最初浮字每帧都被判定"窗口未就绪"，一帧都没画出来（日志里连 `[HUD]` 都没有 = 就是这个症状）。
2. `field_of_view_horizontal_deg` **这个 dataref 不存在**。真名是 `field_of_view_deg`（水平）和
   `vertical_field_of_view_deg`（垂直）；`field_of_view_vertical_deg` 其实是多显示器用的俯仰。

注意 `xp_layer.world_to_local` 的离线模拟分支也必须遵守同一套轴（早先把高度放在 Y、纬度放在 Y，
与真实 `XPLMWorldToLocal` 不一致，投影测试会整体错位），已修正。

关掉：菜单 `窗口与显示 → 座舱航班浮字 显示 / 隐藏`，或 `[labels] screen = false`；改距离用 `screen_max_nm`。

### TCAS 交通目标（`mytraffic/tcas.py`）

菜单 `时刻表与工具 → TCAS 交通目标 开 / 关`，**默认关**，点了即时生效。
打开后这批 AI 飞机会变成 X-Plane 认得的目标：G1000 / 导航显示器的交通页、默认地图上 X-Plane 自己画的
交通图标都能看到它们；面板底部多一行 `TCAS ON n tgt`（上限 63，由近到远取）。

刻意只写 `ssr_mode` 3（mode C）/5（GND），**不写 7（TA/RA）**——不会给玩家下发避让指令；
打开要 `xp.acquirePlanes()` 抢 AI 飞机控制权，抢不到（多半是联机插件占着）就直接放弃并记日志，
所以默认关。总开关关闭时会一并释放控制权，恢复时按快照再抢一次。

三条硬约束（改这块务必看）：位置**每帧**写（10 帧不更即被丢弃，因此喂数据在 `draw_cb` 里而不是 0.5 s 的
`_tick`）；同一目标只用一种坐标（`relative_bearing/distance/altitude` 相对量，配合 `true_psi`）；
`modeS_id` 每帧保持稳定（`crc32(航班号)` 低 24 位）。自检见 `tools/check_tcas.py`（10 组断言）
与 `tools/precheck_install.py` 的 `[8.8]` 段。

### 雷达（嵌入时刻表页，`mytraffic/radar.py`）

菜单 `窗口与显示 → 进离港时刻表 + 雷达 打开`（旧的「雷达」入口也指向同一页）会打开**同一个宽版窗口**：
左栏是时刻表，右栏是雷达；Traffic 页仍是原来的窄面板，切页时窗口尺寸自动切换，不再另开独立雷达窗口。

```
┌─ Traffic Radar ─────────────────────────┐
│ ZUUU | medium | 17:30 | 15 tgt | 20 NM  │
│            ┌─ 20 NM 方框，北在上 ─┐      │
│      N     │  ·  ·  ▬▬ 跑道线段   │      │
│      ┆     │   CCA4105 →          │      │
│   W ─┼─ E  │   DEP 12000           │      │
│      ┆     │   ZUUU-ZBAA           │      │
│      S     │   2.5/5/…/20 八圈       │      │
│            └──────────────────────┘      │
│ own ship centred · wheel / - + = zoom     │
└─────────────────────────────────────────┘
```

- **圆心是本机**（`sim/flightmodel/position/latitude/longitude`），正北朝上，跟着你移动；
  读不到坐标就只写一行 `no own ship position`，不猜圆心。
- **默认基准半径 20 NM** 铺满半个画布（等距圆柱近似、按纬度取 cos 修正精度），自动 **每 2.5 NM 一圈共 8 圈**
  （外圈加粗），每圈标半径，配十字准线 + 每 10° 刻度（0/90/180/270 标 N/E/S/W）。
- **可缩放**：鼠标悬停在雷达右栏内滚轮放大/缩小，每格落到相邻的整数预设档位
  `4/5/8/10/15/20/25/35/50/70/100/160 NM`；表头下方另有 `-` `+` `reset 20 NM` 三个按钮
  （滚轮事件万一没传到 ImGui，按钮照样能缩）。范围夹在 **4–160 NM**；圈距优先整除半径
  （20 NM→2.5、35 NM→5、12 NM→2、120 NM→20），所有档位都保持 5–9 圈且外圈正好落在整数圈上；
  底部说明实时写 `ring / radius`。`reset` 回到 `[radar] radius_nm`。
- **跑道是线段**：端点来自 `data/runways.json`（apt.dat 端点经纬度），中点标跑道号；宽版右栏默认
  画布半径约 240 px，3.6 km 跑道约二十多像素；想看清细节就调小 `radius_nm`。
- **目标**：2.5 px 点 + 18 px 航向线 + 最多三行字（`呼号` / 地面滑行 `DEP RWY 02L 机型` 或 `ARR GATE 105 机型`（静态停机仍为 `GND 机型`）/ 空中 `APP 3500` / `航线`），
  按状态配色（地面黄 / 进近青 / 离场绿 / 飞越灰），最多 20 个标签，用 52×13 px 占位格防重叠。
- 画面全部走 `ig.get_window_draw_list()` 自绘（不占 ImGui 布局），几何函数（`project`/`m_per_px`/`to_screen`/
  `ring_list`/`runway_segments`/`blip_lines`/`in_range`）与 X-Plane 无关，`tools/check_radar.py` 离线断言，
  包含"用假 imgui 记账跑一整帧"（7 圈、2 条跑道段、2 个目标、2 条航向线、42 NM 外那架没画）。
- 缺 `imgui` / `xp_imgui` 时面板和雷达都不可用：时刻表自动退回屏幕文字版，雷达右栏显示提示，
  不影响交通、标签和导出本身。

### 真正的起降循环（`mytraffic/circuit.py` + `traffic.py`）

进近的飞机会真的落下来，离场的飞机会真的抬轮飞走，**离开机场 40 NM 就销毁消失**。
不需要导航数据库：跑道端点、滑行道节点都来自 `apt.dat` 生成的 `data/*.json`，进近剖面是纯几何的
3° 下滑（`GLIDE_FT_PER_NM = 318.3`），跑道按实时风向取逆风端，与时刻表 `schedule.pick_runways` 同一套规则。

| 阶段 | 干什么 | 说明 |
|---|---|---|
| 交接 | **沿用这架当时的位置**：横向与机头对正五边、高度取 3° 剖面 | 池里的进近点本来就长在五边延长线上（5 NM 一架），所以这一步几乎是空操作：不瞬移、也不会压到别人身上 |
| `final_cr` | 沿中心线 3° 下滑，追中心线前方 0.7–4 NM 的点 | 纯追踪，不做位置吸附；横向超 2 NM 退回 `final_in` 重进（正常不会触发）；按 ≤2600 ft/min 追 3° 剖面 |
| `rollout` | 接地后沿中线减速，**盯着前方第一个够得着的"出口标线"**（跑道中线锚点 → 出口外端那条边，就是地景画在跑道上的出口标线） | 沿中心线飞到**跑道入口内约 222 m** 的瞄准点接地（138 kt）；按"正好在标线起点减到标线上那个速度"反算减速率（1.6~4.2 kt/s，上限≈自动刹车 MED；30° 的快速脱离道 30 kt、90° 垂直联络道 15 kt）；只认**前掠**标线（apt.dat 里同一出口常同时有前后两条，后掠那条是给反方向落地用的）；出口只认挂在跑道上的（有一个贴着跑道中线的锚点节点），不会挑到第二条平行滑行道上去横穿草坪 |
| `vacate` | **顺着跑道上的出口标线拐出去**：先沿跑道走到标线起点，再压着标线走 | 转向 25°/s、6 kt/s 减速；第二段对着"标线上的前方一点"走（线跟随，不是对着外端节点追），转过来就压在标线上，过半以后离标线 ≤8 m；过了节点的最近点就从当前位置接 `taxi_in`，绝不在跑道上兜圈；**一脱离跑道就把跑道锁放开**，下一架可以马上用 |
| `taxi_in` → `connect` → `park` | 从脱离点沿滑行道**最短路**一路滑到机位、停稳（Dijkstra，末点离机位只差几十米） | 落地机最多留 4 架（`_trim_parked`），多的按停稳先后移走；以前是"沿滑行道走 4 km 预算、剩下交给一条直线"，ZUUU 那条直线有 3.3 km、40% 的帧离滑行道 >30 m |
| `push` → `taxi` → `lineup` → `takeoff` → `climb` | 推出、沿**纯滑行道最短路**滑到起飞跑道联络道入口、等待线、原地对正、滑跑抬轮、爬升 | 不再借用跑道中线边，不从跑道中段切入或进跑道掉头；145 kt 且跑够 700 m 抬轮；到 40 NM 销毁并拉黑 900 s |

- 一架飞机在跑道上（对正/滑跑/起飞/接地滑跑）时**只有跑道这一段互斥**，地面滑行不占锁，
  所以"一架落地脱离、另一架同时在滑行"是正常的，不会互相堵死。
- 起降循环里的飞机**只有一个写者**（每帧的 `tick_ground`）：0.5 秒那轮刷新对它们一律不碰。
  以前留了"超过 1 秒没被每帧循环碰到就我来写"的兜底，帧一卡超过 1 秒它就把飞机按池里的
  出生高度写回去，下一帧又被状态机拉下来——这才是"同一架飞机反复上下跳"的真正原因。
  帧真的卡住时，飞机停在原处，绝不上跳；`tools/check_singlewriter.py` 用 1.5 秒帧空档钉住这点。
- 进近高度**只降不升**、下降率有上限（五边 ≤2600 ft/min、落地拉平 900 ft/min），
  所以不会出现"一架飞机忽高忽低上下跳"。五边这一段连"往回爬"都不允许（以前允许 400 ft/min 修正，
  而目标高度按"当前距跑道头距离"算，航向一修距离就抖、目标跟着抖，就成了反复上下）。
- **五边上一架接一架，间隔 5 NM**：池里按 3 / 8 / 13 / 18 / 23 / 28 … NM 铺开（5 NM 一架），
  5 NM 在 3° 剖面上正好差 1 591 ft，看着就是高低错落的一队，而不是三四架贴着同一高度。
  运行时两条兜底：间距缩到 5 NM 以内后机压速到**前机此刻在飞的速度**（不是池里的出生速度），
  缩到 3 NM 以内停止下降、平飞跟队；复飞门限 1.0 NM（留出前机滑跑脱离的时间，
  不然落地一架、后面排着队复飞）。实测（`tools/check_landing_gap.py`，ZUUU 极高 20 分钟）：
  空中前后最小间隔 4.99 NM、相邻两架落地隔 132.5 秒（2.21 分钟）、0 架次复飞。
- **为什么要沿用当前位置、而不是摆到固定的五边入口**：池里的进近点按五边延长线铺好了，
  硬塞到 8 NM 会正好压在那架身上（两架重叠），对已经在飞的飞机更等于倒着瞬移。
  以前那种"机场中心 + 随机方位 + 随机高度"的池子才需要补位：真机实测那架 `JYH0264`
  出生 6.0 NM / 6825 ft、横向偏 5.75 NM、航向 307°，只能先 2500 ft/min 俯冲，再横着掠过
  机场飞到 11 NM 外补位，六七分钟也落不下。`check_circuit.py` 用**真机上那架的真实几何**
  （127°/6.8 NM/6825 ft/横向 5.8 NM）钉住：只降不升、**不许沿五边瞬移**（±0.2 NM）、4 分钟内接地。
- 起落架/襟翼/灯光按**离地高度**给：`alt_ft − 本场标高`。以前判"贴地"用的是池里不存在的
  `alt_agl_ft`（缺省 0），结果巡航中的飞机全都放下了起落架、还带襟翼；现在 3000 ft 离地以上收干净，
  机位/滑行/进近照旧放轮开灯（`tools/check_anim.py`）。
- 三个速度都在 `[traffic.taxi]` 里：`depart_taxi_mps = 6.5`（去起飞约 13 节）、
  `arrive_taxi_mps = 7.0`（落地滑进机位约 14 节），原来的 `taxi_mps = 2.5` 只作保底。
  不设这两个值的话，四公里的滑行道要滑二十多分钟，一趟落地半天等不到"停稳"。
- 落地飞机派机位会避开**已经被别的落地飞机占下**的廊桥（30 m 内不算空位），
  不会出现三架一起停同一个门。
- 全部阶段每帧推进一次，进游戏日志里是 `[CYCLE]` 开头；
  `tools/check_circuit.py` 离线跑完整进近与离场，断言阶段齐全、五边最后 1.5 NM 横向 <30 m、
  接地在入口内 80–420 m（带符号坐标，入口外会判失败）、滑跑不冲尽头、离场 40 NM 销毁等。
- 关掉：`[circuit] enable = false`；或把 `[traffic.taxi] enable = false`（两者共用一套状态机，一起停）。

### 游戏内交通面板（ImGui）

进游戏默认就有一个面板在左上角，不用开菜单：

```
┌─ MyCslTraffic ─────────────────────────┐
│ [* Traffic] [* Timetable & Radar]       │
│ Airport: ZUUU    Local: 10:24           │
│ Aircraft: 11 active / 15 limit          │
│ CSL: 5303    Missing: 0                 │
│ Traffic level                           │
│ [Low 5] [* Med 15] [High 25] [Ultra 35] │
│ Aircraft near you (nearest first)       │
│ CSC8802  CSC A319  GND  0.5 nm          │
│ CCA4105  CCA B738  DEP  2.0 nm          │
│ ...                                     │
│ Display options                         │
│ [ ] Status line (bottom left)           │
│ [ ] Slow drift                          │
│ TCAS: off                               │
└─────────────────────────────────────────┘
```

面板内文字是英文（ImGui 自带字体只有 ASCII，中文会变成方块）；菜单仍是中文。

- 两个页签：`Traffic`（在飞清单）、`Timetable & Radar`（进离港时刻表 + 雷达）

- 四个档位按钮**点一下就切**，当前档前面带 `*`
- 航班列表按离你由近到远排，**国内航司那几行是黄字**
- 显示选项区用两个复选框控制左下角状态行和缓慢漂移，不用再绕菜单

用的是 XPPython3 自带的 `xp_imgui` 窗口（内部由 `XPRenderer` 提交 OpenGL，所以是真渲染，
不是只生成 draw data）。它就是一个普通 XP 浮动窗口，能用 XP 标题栏拖动；字体是 ImGui 默认字号（不能调大小）。
菜单里「窗口与显示 → 交通面板 显示 / 隐藏」可以收起来。本机缺 PyOpenGL 时面板自动降级成**屏幕文字模式**：
时刻表照样能用菜单打开，只是以文字画在屏幕上（`drawString`，不依赖 imgui）。

> 面板的鼠标点击没法离线验证（X-Plane 默认不把鼠标事件交给插件）。
> 如果点了按钮没反应，看 `logs/mytraffic.log` 里 `[PANEL]` 开头的行告诉我。

**刷新间隔**默认 0.5 秒（`update_interval_sec`），觉得卡就调到 1.0；
飞机本身是静态的，只有位置/姿态被写一次，开销很低。

---

## 5. 航班池编辑器

双击 `启动编辑器.bat`，或 `python editor\editor.py`。

> bat 是**纯 ASCII + CRLF** 写的，避免 cmd 按 UTF-8 解析中文时字符错位（`set` 被读成 `et` 那种）。
> 启动后会自动载入 ZUUU 池，窗口大小按屏幕自适应，不会被裁。

界面三块：
- **左**：当前机场的航班列表（呼号/航司/机型/状态/时段/定位/高度/国内/启用）
- **右上**：选中航班的表单，改完点「把表单写回这条航班」
- **右下**：预览。拖"模拟小时"、选档位，直接看这个时段会选出哪几架、得分多少、哪架缺模型

定位推荐用 **相对机场**：填「方位° + 距离 nm + 离地高度 ft」，
进近航班会自动把航向设成对着机场，不用自己算经纬度；落点坐标会实时显示在表单下方。

实用按钮：
- `新增航班` / `复制选中` / `随机填充…` / `删除选中` / `上移` / `下移`
- `随机填充…`：一次造一批能直接进游戏的航班，别一个个填（详见下节）
- `工具 → 扫描 X-CSL 索引`：扫 CSL 包（本机填 `...\IVAO_CSL\CSL`），之后预览和「检查本地模型匹配情况」
  会用真实模型库，能直接告诉你哪几架在游戏里会因为缺模型被跳过
- `工具 → 重算国内航司标记`：按航司码批量刷新 `is_cn`
- 保存时会先跑校验（呼号格式、机型码、时段、位置合理性），有问题会列出来，仍可强制保存

### 随机填充（`editor/fill.py`）

点 `随机填充…` 填个数、勾想生成的状态，就有一批新航班进列表（也可勾「清空现有航班后再填充」重建整池）。
它的四条硬约束，都是为了"填进去的飞机在游戏里真的会出现、而且长得对"：

| 约束 | 做法 | 不这么做会怎样 |
|---|---|---|
| 机型必须对得上涂装 | 只从**该航司在本机真有模型**的机型里挑（`logs/csl_index.json`，没有就现扫） | 游戏里降级成别家涂装，或整架被跳过 |
| 呼号不能撞 | 航司码 + 4 位序号，避开池里已有号码和本批已用号码 | 后一条盖掉前一条，看着少了几架 |
| 时段不能空 | 各状态给合理区间；地面航班是全天（停着的飞机一直在） | 校验判"永不出现"，预览里数不到 |
| **地面优先** | 先排满停机位（占一半、不少于 6 架），剩下的名额才给进近/离场/飞越 | 机坪上只剩一架，落地看不到飞机 |

地面优先是硬指标而不是权重：以前按 `gate 32 / approach 30 / departure 22 / overfly 16` 整体抽，
12 条里只抽到 3~4 架地面，再赶上 23 点后（旧池地面时段写的是 6–23）整片机坪被时段过滤光，
用户实测"地面只有一架飞机"。现在插件侧另有一道保险：`gate_ignore_hours = true` 让停机位航班
不按 `active_hour` 消失，老池不用重做也照样全天停着。

航司也不是纯随机撒：约 3/4 从**这个池里已有的航司 + 大陆主力航司**里抽，其余才从全集随机，
所以不会出现"中国机场满场外国货运机"。CSL 目录里那些 `@TA` 之类的脏码会被过滤掉。
素材来源和"命中涂装"在对话框里直接写明，生成完状态栏会汇报"地面几架 / 几家航司 / 几种机型"。

自检：`python tools/check_fill.py`（34 项，纯函数、不弹窗，含"夜间仍有 6 架地面"）；编辑器整体冒烟见 `tools\ui_smoke.py`。

> 编辑器改完保存，游戏里点一次「重新载入配置」就生效；池文件按修改时间缓存，改了就自动重读。

**写航司码用 ICAO 三字码**（CCA/CSN/CES…），因为 CSL 包里就是这个码；填 IATA 两字码（CA/MU/3U）
也能自动转换，但 ICAO 更直观。

---

## 6. 配置速查（`plugin/config.toml`）

```toml
[traffic]
level = "medium"          # low / medium / high / ultra
min_keep = 5              # 保底架数
update_interval_sec = 0.5 # 刷新间隔
max_instances_hard = 35   # 硬上限
airport_detect_nm = 15    # 距机场多近算"在这个机场"
only_when_near_airport = false
gear_down_agl_ft = 3000.0 # 进近：离地低于这个高度放轮 + 襟翼 + 着陆灯（国内口径，英尺）
gear_up_agl_ft = 250.0    # 起飞：抬轮后确认正爬升率就收轮，这里给离地门限（英尺）

[traffic.levels]          # 四档上限，随便改
low=5 / medium=15 / high=25 / ultra=35

[range]
enable = true             # 半径参与打分
strict = false            # true = 超半径直接不显示

[range.range_by_level]
low=8 / medium=12 / high=16 / ultra=20   # 各档半径 nm
hard_cut_nm=30            # 硬上限，超过 30 海里的不选（0=不限；5 NM 一架的进近队要留到 28 NM）

[scoring]                 # 打分权重，想让"进近"更靠前就调大 approach
cn_airline_bonus = 40
near_bonus_max = 12
csl_matched_bonus = 30
csl_missing_penalty = -20
out_of_range_penalty = -80

[scoring.state_bonus]
approach=25 / departure=20 / gate=10 / overfly=5

[csl]
search_dirs = [                       # 相对 X-Plane 根目录，也可写绝对路径
  "Resources/plugins/IVAO_CSL/CSL",   # 本机实际在用的包
  "Resources/CSL", "Custom Data/CSL", "Aircraft/CSL",
]
manual_map = "rules/manual_map.json"
fallback_obj = ""         # 可选：缺模型时统一替换成这个 obj

[motion]
enable = true             # 天上的背景航班真的在飞（每帧一小步）；关掉 = 整片天空静止
max_drift_nm = 8.0        # 旧版"漂这么远就拉回原点"用的，现在改成飞出 despawn_nm 就回收重来

[traffic.taxi]            # 地面滑行 + 起降循环共用
enable = true
count = 1                 # 同时几架"要去起飞"（起降共用一把跑道锁，1 最稳）
taxi_mps = 2.5            # 保底滑行速度
depart_taxi_mps = 6.5     # 去起飞约 13 节
arrive_taxi_mps = 7.0     # 落地滑进机位约 14 节

[circuit]                 # 真正的起降
enable = true
despawn_nm = 40.0         # 离机场多远销毁（离场）——就是"飞远了看不见"
gap_s = 12.0              # 一架用完跑道后，隔几秒放下一个
approach_speed_kt = 190   # 五边进近速度
```

---

## 7. 航班池字段

一条航班长这样（`flight_pools/ZUUU.json`）：

```json
{
  "callsign": "CCA4101",
  "airline_icao": "CCA",
  "ac_type": "A320",
  "state": "approach",
  "active_hour_start": 0,
  "active_hour_end": 24,
  "anchor": "airport",
  "bearing": 240.0,
  "dist_nm": 10.0,
  "alt_agl_ft": 3800.0,
  "heading": 60.0,
  "speed_kts": 180.0,
  "is_cn": true,
  "enabled": true,
  "note": "CCA/CA"
}
```

- `state`：`approach` 进近 / `departure` 离场 / `gate` 停机位 / `overfly` 飞越
- `active_hour_*`：模拟时间小时区间，跨零点写 `22 → 3`
- `anchor: "airport"` + `bearing` + `dist_nm`：相对当前机场摆放（**推荐**，换机场不用改坐标）
- `alt_agl_ft`：离地高度，插件会自动加上机场标高，不会埋进地形
- 想用绝对坐标：去掉 `anchor`，填 `lat` / `lon` / `alt_ft`

保底池 `fallback_pool.json` 用同一套字段配 `anchor: "airport"`，
作用就是**任何机场、任何时刻都保证至少 5 架**（8 条覆盖全天）。

### 机型不能随便写

池里的机型是按你本机 CSL 包**真实存在的涂装**配的，不是按现实机队。
这个包的覆盖和常识有差距，几条容易踩的：

| 航司 | 包里只有这些机型 | 别写 |
|---|---|---|
| 四川航空 CSC | A20N A21N A319 A332 A333 E145 | ~~A320~~ ~~A321~~ |
| 深圳航空 CSZ | B739 | ~~A320~~ ~~B738~~ |
| 春秋航空 CQH | A20N | ~~A320~~ |
| 吉祥航空 DKH | A21N A321 B789 | ~~A320~~ |
| 山东航空 CDG | CRJ2 | ~~B738~~ |
| 长龙航空 CDC | B733 | ~~A320~~ |
| 昆明航空 KNA / 西部航空 CHB | 没有涂装 | 先别用 |

改池后必须跑一遍核对：

```bat
python tools\check_pool_match.py
```
输出里 `降级` 表示机型对但涂装被别家顶替，`缺失` 表示游戏里直接看不到这架。两者都应为 0。

批量重建：改 `tools/seed_pools.py` 里的 `POOLS` 再跑 `python tools\seed_pools.py`
（注意会覆盖手工改过的 JSON）。

---

## 8. CSL 匹配逻辑

这个包（IVAO/Bluebell 系，swift 转换过）的 `xsb_aircraft.txt` 是这种写法：

```
EXPORT_NAME B738
OBJ8_AIRCRAFT B738_B738CCAWL
OBJ8 SOLID YES                      B738:B738Wfan.obj
OBJ8 SOLID YES                      B738\B738Wfa_CCAWL.obj
VERT_OFFSET 0.0
LIVERY B738 CCA WL
```

由此决定了三件事：

1. **一个条目 = 多个 obj 叠加**（风扇/机身件 + 涂装件），不是单个模型。
   插件为一个条目创建 N 个位置姿态完全重合的实例，视觉上拼成完整一架飞机。
2. **航司码从 `AIRLINE` / `LIVERY` 行读**，不是从文件名猜——`LIVERY B738 CCA WL` 直接给出
   机型 B738、航司 CCA、变体 WL，比文件名推断准得多。
3. **obj 引用带包名前缀**：`B738\B738fa_AAL.obj`、`A320:A320fCFMfan.obj`。
   前缀等于当前目录名时丢掉，再拼成真实路径；找不到会做大小写不敏感兜底。

匹配优先级：`manual_map` 精确 → 索引精确（机型+航司，含 IATA↔ICAO 互换）→ `manual_map` 通配 →
**同机型其他国内航司涂装**（国航 A359 缺涂装时借南航，比借韩亚自然）→ 同机型任意涂装 → `fallback_obj`。

`logs/csl_index.json` 会列出扫到的每条模型、机型、航司、部件列表，方便核对；
推断错了就在 `rules/manual_map.json` 里写 `"B738|CCA": "obj 绝对路径"` 硬指。

---

## 9. 排错

| 现象 | 处理 |
|---|---|
| 菜单没出现 | 确认 XPPython3 正常、`PI_MyCslTraffic.py` 在 `PythonPlugins\` **顶层**、看 `XPPython3.log` |
| 天上只有一架飞机在动 | 顶层入口是旧的，按上面"升级最容易漏第 2 步"覆盖 `PI_MyCslTraffic.py`；日志里有 `[AIR]` 才算在飞 |
| 同一架飞机在地面和进近高度之间反复闪（别的都正常） | v1.1.0 已修：0.5 秒刷新以前会把正在跑五边的那架每半秒标成"在地面"，标签/图例跟着翻。升级要把 `PI_MyCslTraffic.py` 覆盖到 `PythonPlugins\` **顶层**（`precheck_install` 会自检）。仍出现就把 `logs\mytraffic.log` 发我，看 `[TRK]`/`[AIR]` |
| 一架飞机都不出现 | 看 `logs/mytraffic.log`：`[CSL] 目录 0 个` 说明 `search_dirs` 没解析出来；`条目 0` 说明路径不对 |
| 出现了但都是别家涂装 | 池里机型该航司没有涂装，看第 7 节的表，或跑 `check_pool_match.py` |
| 飞机埋在地里/飘在空中 | 检查池里 `alt_agl_ft`；绝对坐标模式下要写 `alt_ft`（海拔，不是离地） |
| 机场不对 | `airport_detect_nm` 调大；或池文件名与机场 ICAO 必须完全一致 |
| 帧率掉 | `update_interval_sec` 调 1.0，档位降到 medium/low，CSL 模型换轻量的 |
| 改了池没生效 | 游戏菜单「重新载入配置 / CSL 索引」 |
| 面板不出现 | 看日志 `[PANEL]` 行：这版 XPPython3 没带 imgui 时会自动跳过，只剩状态行 |
| 面板按钮点不动 | 鼠标没被接管，日志会有 `[PANEL] 绘制失败`；改用菜单切档，两者等效 |

自检（都不用开游戏）：

```bat
python tools\selftest.py          :: 配置 / 池校验 / CSL 推断 / 四档限流 / 全天保底 / 相对定位 / 排序 / 缺模型降级
python tools\ui_smoke.py          :: 编辑器界面构建 + 预览
python tools\check_real_csl.py    :: 扫真实 CSL 包（5303 条，1.3 秒）
python tools\check_pool_match.py  :: 596 条航班逐条核对涂装
python tools\check_circuit.py     :: 起降循环：3° 剖面 / 进场高度不许上下跳 / 接地 / 滑跑脱离 / 滑入机位 / 40 NM 销毁
python tools\check_landing_gap.py :: 进近间隔：跑 20 分钟落地，五边前后 ≥4 NM、相邻落地 ≥90 秒、不许排到跑道头复飞
python tools\check_singlewriter.py :: 一架飞机只有一个写者：插 1.5 秒帧空档，全程不许出现高度上跳
python tools\check_anim.py       :: 起落架/襟翼/灯光按离地高度给：巡航收轮、机位放轮、进近放轮开灯
python tools\precheck_install.py  :: 已安装插件的端到端预检
```

`precheck_install.py` / `check_real_csl.py` / `check_pool_match.py` / `extract_*.py` 默认指向
`D:\steam\steamapps\common\X-Plane 12`；装法不同就 `set XP_ROOT="..."`，或把目录当第一个参数传进去。

---

## 10. 关于 XPLM 实例接口

已经对照 XPPython3 自带的 `xp.pyi` / `XPLMInstance.pyi` 确认过签名，不是猜的：

```python
xp.loadObject(path) -> objRef
xp.loadObjectAsync(path, loaded, refCon) -> None         # 加载完成才回调，这才是正确姿势
xp.createInstance(obj, dataRefs: tuple = None) -> instance  # dataRefs 可省，省了最稳
xp.instanceSetPosition(inst, (x, y, z, pitch, heading, roll), data = None)  # 局部坐标，米
xp.instanceSetPositionDouble(...)                        # 优先用这个，远处精度更好
xp.instanceSetAutoShift(inst)                            # 必调用，否则玩家一移动飞机就飘走
xp.worldToLocal(lat, lon, alt) -> (x, y, z)
xp.createProbe() / xp.probeTerrainXYZ(probe, x, y, z)    # 探真实地面高度
xp.unloadObject(objRef) / xp.destroyInstance(inst)
```

`mytraffic/xp_layer.py` 仍然保留运行时探测和多种参数形态兜底（兼容旧版 XPPython3），
但针对你这个版本会优先走上面这些正确形态。

### 10.1 「地图上就在旁边，3D 里一架都没有」的真正原因

这是本项目最隐蔽的一个坑，单独记一下：

**`XPLMInstanceCreate` 拿到的 obj 如果还没加载完，X-Plane 会建出一个"空实例"——
位置完全正确、不报任何错、`instanceSetPosition` 也返回成功，但它永远不会渲染。**

表现出来就是：默认地图上灰点在玩家旁边、插件日志写着「显示 15/15 架（地面 6，最近 0.01 nm）」、
`[CSL] 缺模型 0`、`[DIAG] 实例 15 个`，而 3D 窗口里空空如也。

之前的写法是 `loadObject` + "等一个刷新周期（0.5 秒）再建实例"，赌 obj 已经加载完。
IVAO CSL 的 obj 带大贴图，0.5 秒根本不够，于是**每一架都是空实例**，一架都看不见。

现在的写法：

1. 用 `loadObjectAsync(path, loaded, refCon)` 发起加载，**只有回调里拿到的 handle 才算真的就绪**；
2. 某架飞机的所有部件（机身 + 涂装层）**全部就绪**才建实例，缺一个就先不建——否则会留下"半个飞机"；
3. 每轮把所有未就绪的部件都发起加载（早期版本在这里踩过：第一个部件没就绪就 `return`，
   第二个部件压根没发起，于是永远凑不齐）；
4. 超过 8 秒回调仍不来，才退回同步 `loadObject` 碰运气，不让飞机无限期消失；
5. 另加自愈：如果某实例建成后 obj 状态才发生变化，自动销毁重建一次。

另外 `createInstance` 现在**默认不注册任何 datarefs**。注册了无效 dataref 名也可能建出
不渲染的实例，而"能看见"比"灯会闪"重要得多，所以先保证出图。

### 10.2 地面飞机改成探针贴地

机场参考标高是整个机场的代表值，和具体机坪可能差十几英尺。按参考标高摆飞机，
在部分机坪会整机埋进地里——看起来也像"什么都没有"。

现在地面航班用 `XPLMCreateProbe` + `XPLMProbeTerrainXYZ` 探该点真实地面高度，
再叠加池里的 `alt_agl_ft`：

```toml
[traffic]
gate_nearby = true      # 地面飞机就近选机位
# 地面高度自动走探针，无需配置；探针不可用时自动退回机场参考标高
```

首飞如果飞机不显示，先看 `logs/mytraffic.log`：

- `[XP] obj 加载完成 xxx.obj` —— 逐个确认部件真的加载完了
- `[DIAG] ... | obj 就绪 N 加载中 M` —— N 应该逐渐涨到该机场用到的部件数
- `[XP] 创建实例失败` / `[XP] 设置位置失败` —— 接口形态问题，改 `xp_layer.py` 一处即可
- `[XP] xxx 有 N 个部件还在加载，本机暂缓` —— 正常过渡，说明它在等部件凑齐

---

## 11. 后续可扩展（工作模式）

当前是"背景航班在飞"版，架子已经留好：

1. `[motion] enable`（默认 `true`）→ 天上的背景航班沿机头方向每帧推进，飞出 `despawn_nm` 就回收，
   过一会儿按池重新出现；停在机位上的飞机一律钉死不动
2. 给池增加 `route` 航点数组 → 按时间插值飞完整进离场（下一步）
3. 地面状态机：gate → 推出 → 滑行 → 起飞
4. 星期过滤、延误模拟、简单 ATC 交互

筛选/打分/保底这套框架不用改，动态行为只是叠加在它上面。

---

## 12. 许可 / License

本项目代码（插件、编辑器、工具脚本、航班池 JSON、文档）以 **MIT License** 发布，见 `LICENSE`。
Copyright (c) 2026 markrown.

**不包含**第三方资源：`X-CSL` 模型包（如 `IVAO_CSL\CSL`）由使用者自行获取，遵循其各自的授权；
本插件只读取、不修改、不附带这些模型文件。

This repository's own code (plugin, editor, tool scripts, flight-pool JSON, docs) is released under the
**MIT License** — see `LICENSE`. Third-party X-CSL model packages are **not** included and keep their own
licenses; the plugin only reads them.
