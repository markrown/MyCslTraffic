# MyCslTraffic — User Guide

> ## This plugin was built entirely by Doubao AI
>
> **Everything** in this package — the program code (plugin entry point, core library, in-sim panel,
> flight-pool editor), the 596 flight-pool entries, the configuration template, the self-test scripts,
> and this document — **was written from scratch by Doubao AI**. No code was written by hand and no
> third-party code was assembled into it.
>
> The only thing not made by Doubao AI is the **X-CSL model package** (`IVAO_CSL\CSL`), a third-party
> resource you downloaded and installed yourself. This plugin only reads it; it never modifies it.

| | |
|---|---|
| Name | MyCslTraffic (local flight-pool AI traffic) |
| Version | v1.1.3 |
| Requires | X-Plane 12 + XPPython3 |
| Operation | **Fully offline** — no network access, no ADS-B, no outbound requests of any kind |
| Model source | The X-CSL package already installed on this machine (X-CSL mapping) |
| Project folder | `<project folder>` |

---

## 1. What it does

Once you're in the sim, the plugin looks at **which airport you're at** and **what the simulated time is**,
picks flights out of a local pool, and places them around the airport using X-CSL models you already have —
on approach, departing, sitting at gates, or overflying at altitude.

Four traffic levels. **Every level guarantees at least 5 aircraft:**

| Level | Cap | Active radius |
|---|---|---|
| Low | 5 aircraft | 8 nm |
| Medium | 15 aircraft | 12 nm |
| High | 25 aircraft | 16 nm |
| Ultra | 35 aircraft | 20 nm |

There is also a **hard 30 nm cutoff**: no matter which level you pick — the fallback pool included —
anything farther than 30 nm is simply never selected, so every aircraft stays within 30 nm of you.
Why not 20: with one aircraft every 5 nm on final, the slots at 3 / 8 / 13 / 18 / 23 / 28 nm are
exactly six, and cutting at 20 nm would leave only three — the landing cycle would run dry after
a few arrivals.

Background traffic in the air **actually flies**: it advances along its heading every frame (not one hop
every half second), and once an aircraft gets 40 nm from the airport it is removed and quietly comes back
from the pool three minutes later. Aircraft parked at gates never move — `[motion] enable` only governs
the sky.

Selection priority: **Chinese mainland airlines > closer to you > approach/departure > a matching livery exists locally**.
So at a mainland airport you'll mostly see Air China, China Southern, China Eastern, Sichuan Airlines and friends.

---

## 2. Installation

Three steps — **install XPPython3 -> copy the plugin files -> point it at your CSL package** — then verify.
Everything you touch lives under one folder: `X-Plane 12\Resources\plugins\`.

### 2.1 Step 1: make sure XPPython3 is installed

This is a Python plugin, so it needs a host plugin called **XPPython3** to load it.
XPPython3 is **not part of this package** and must be installed separately:

1. Go to `xppython3.readthedocs.io` and download the **X-Plane 12 build** (a zip)
2. Extract it into `X-Plane 12\Resources\plugins\` and confirm this folder exists:
   ```
   X-Plane 12\Resources\plugins\XPPython3\
   ```
3. Start X-Plane once; if `Plugins -> XPPython3` in the menu shows a version and a Python path, it's working

> XPPython3 relies on a Python runtime already present on the machine. If XPPython3 itself
> doesn't work, `Resources\plugins\XPPython3\XPPython3.log` will say what's missing.
> Fix that first — otherwise no amount of file copying will make a menu appear.

### 2.2 Step 2: copy the plugin files

Treat the project's `plugin\` folder as the source and copy it into X-Plane.
**Open PowerShell and paste this whole block:**

> Below, `<project folder>` stands for the folder where this project lives on your machine
> (for example `D:\XPlane12-AITraffic`). Replace it with your own path before pasting.

```powershell
$src = '<project folder>\plugin'
$dst = 'D:\steam\steamapps\common\X-Plane 12\Resources\plugins\PythonPlugins'

# 1) Entry point must sit at the TOP level of PythonPlugins (XPPython3 won't scan subfolders)
Copy-Item -LiteralPath "$src\PI_MyCslTraffic.py" -Destination $dst -Force

# 2) Resource folders, mirrored across
robocopy "$src\mytraffic"    "$dst\MyCslTraffic\mytraffic"    /MIR /NFL /NDL /NP
robocopy "$src\flight_pools" "$dst\MyCslTraffic\flight_pools" /MIR /NFL /NDL /NP
robocopy "$src\rules"        "$dst\MyCslTraffic\rules"        /MIR /NFL /NDL /NP
robocopy "$src\data"         "$dst\MyCslTraffic\data"         /MIR /NFL /NDL /NP
Copy-Item -LiteralPath "$src\config.toml" -Destination "$dst\MyCslTraffic" -Force
```

When you're done it should look like this:

```
X-Plane 12\Resources\plugins\PythonPlugins\
├── PI_MyCslTraffic.py        <- entry point, must sit at this level
└── MyCslTraffic\
    ├── config.toml           <- configuration
    ├── mytraffic\            <- the program itself
    ├── flight_pools\         <- flight pools, one JSON per airport
    ├── rules\                <- manual livery overrides
    └── data\
```

**Two things you must not get wrong:**

- `PI_MyCslTraffic.py` belongs **only at the top level of `PythonPlugins\`**. Put it inside
  `MyCslTraffic\` and it will never be loaded.
- Always copy folders with **`robocopy ... /MIR`**. Dragging folders in Explorer, or
  `Copy-Item -Recurse` onto an existing folder of the same name, nests an extra
  `mytraffic\mytraffic` level and you end up running old code. We hit that once — the symptom
  is `[CSL] 目录 0 个` in the log.

> robocopy exits with codes like 1, 2 or 3. Those mean "this many items were copied" —
> they are **not errors**.

If X-Plane lives somewhere else, just change the drive and path in the `$dst` line.

### 2.3 Step 3: point it at your CSL models

The plugin ships no models; it uses the X-CSL package you already have. Open
`MyCslTraffic\config.toml` and make sure the first entry of `[csl] search_dirs` points at your package:

```toml
[csl]
search_dirs = [
  "Resources/plugins/IVAO_CSL/CSL",   # <- change to wherever your package actually is
  "Resources/CSL", "Custom Data/CSL", "Aircraft/CSL",
]
```

- Paths are **relative to the X-Plane root folder**, but absolute paths work too (e.g. `D:/CSL/CSL`)
- **Do not move or copy the CSL package** — just point at it
- Not sure the path is right? Check it first:

```powershell
Test-Path 'D:\steam\steamapps\common\X-Plane 12\Resources\plugins\IVAO_CSL\CSL'
```

`True` means the folder exists.

### 2.4 Step 4: verify without launching the sim

This catches about 90% of problems up front. **Run it after every install:**

```powershell
python "<project folder>\tools\precheck_install.py"
```

It drives the *installed* plugin against a fake X-Plane interface end to end — loading the entry
point, scanning CSL, selecting flights, creating aircraft instances, switching levels, exercising
the panel, cleaning up. A healthy run ends with:

```
[CSL] 目录 1 个，条目 5303，机型 91 种，航司 1375 家，手动映射 0 条
...
==== 结论 ====
  全部通过：安装布局、CSL 扫描、多部件实例化、坐标换算、ImGui 面板交互、清理都正常
```

`[CSL] 目录 0 个` means the path in step 2.3 is wrong. A failure at "加载入口" means the entry
file from step 2.2 isn't in the right place.

### 2.5 Step 5: confirm in the sim

1. Launch X-Plane 12 and load any mainland airport (ZUUU Chengdu Shuangliu works out of the box)
2. A `MyCslTraffic` menu should appear in the menu bar
3. The traffic panel should appear in the top-left corner
4. Click "High 25" on the panel — the aircraft count should go up

### 2.6 Uninstalling / rolling back

Deleting these two items is enough. **It does not touch your CSL package, XPPython3, or your saves:**

```powershell
Remove-Item -LiteralPath 'D:\steam\steamapps\common\X-Plane 12\Resources\plugins\PythonPlugins\PI_MyCslTraffic.py'
Remove-Item -LiteralPath 'D:\steam\steamapps\common\X-Plane 12\Resources\plugins\PythonPlugins\MyCslTraffic' -Recurse
```

### 2.7 Current state on this machine (already installed — for reference)

| Item | Actual path |
|---|---|
| X-Plane 12 | `D:\steam\steamapps\common\X-Plane 12` (Steam) |
| Plugin entry | `...\Resources\plugins\PythonPlugins\PI_MyCslTraffic.py` |
| Plugin resources | `...\Resources\plugins\PythonPlugins\MyCslTraffic\` |
| XPPython3 | `...\Resources\plugins\XPPython3\` |
| CSL package | `...\Resources\plugins\IVAO_CSL\CSL` |

Source files and the installed copy have been verified file-by-file with SHA256 and match exactly;
the precheck is green. The one thing not yet done is running it inside a real X-Plane process —
that needs one launch from you.

---

## 3. Using it in the sim

### 3.1 The panel (on by default)

No menus to open — a panel appears in the top-left corner:

```
+-- MyCslTraffic | AI Traffic --------------+
| [* Traffic] [* Timetable & Radar]          |
| Airport: ZUUU    Local: 10:24              |
| Aircraft: 11 active / 15 limit             |
| CSL: 5303    Missing: 0                    |
| Traffic level                              |
| [Low 5] [* Med 15] [High 25] [Ultra 35]    |
| Aircraft near you (nearest first)          |
| CSC8802  CSC A319  GND  0.5 nm             |
| CCA4105  CCA B738  DEP  2.0 nm             |
| ...                                        |
| Display options                            |
| [ ] Status line (bottom left)              |
| [ ] Slow drift                             |
| TCAS: off                                  |
+--------------------------------------------+
```

**The panel text is English on purpose**: ImGui's built-in font only carries ASCII glyphs, so Chinese renders as
solid boxes. Menu items stay Chinese (those use X-Plane's own font), so no functionality is lost — only the panel's
internal language changed.

- The four buttons **switch level instantly**; the active one is prefixed with `*`; Low/Med/High/Ultra = 5/15/25/35
- The flight list is sorted nearest-first, and **Chinese mainland airlines are shown in yellow**;
  the state column reads `GND` at a stand, `APP` on approach, `DEP` departing, `OVF` overflying
- Two checkboxes: the bottom-left status line, and slow aircraft drift
- The font is ImGui's default size and **cannot be enlarged** (this binding exposes no font API)
- The panel is a normal X-Plane floating window: **drag it by X-Plane's own title bar**; to hide it use the menu item
  "show/hide traffic panel"
- The panel uses XPPython3's own `xp_imgui` window (which submits OpenGL through `XPRenderer`).
  If PyOpenGL is missing on this machine the panel degrades to a text-on-screen mode: the timetable can still be
  opened from the menu, it is just painted as plain text on the left instead of a window with buttons and checkboxes

### 3.1.1 Master switch: turn the whole plugin off and back on

> **From this build on, the plugin starts switched off** (`[general] start_enabled = false`).
> After loading it does nothing at all: no AI aircraft, no panel, no status line, no labels, and the draw
> callback is not even registered. When you want it, click **「启动 / 恢复全部效果」** in the menu and the
> apron refills on the next frame (models are not reloaded). Set `start_enabled = true` to get the old
> "start on load" behaviour back.
>
> **If you fly online (VATSIM / IVAO / Swift), always switch this plugin off first.** It occupies AI parking
> stands and may try to take AI-aircraft control (the TCAS part), so it fights the network traffic: other
> people's aircraft and yours compete for the same stands. Starting disabled is the safety net — before
> connecting, check the plugin is off (or disable it in the plugin manager).

The top of the menu holds **two fixed items** (not one item with changing text):

```
启动 / 恢复全部效果                     bring it back / start it
关闭全部效果（清空飞机）                turn everything off
```

While it is off, the plugin's only remaining effect on the sim is those two entries:

- **every AI aircraft disappears immediately** (all instances destroyed, apron emptied)
- panel, status line, map labels and cockpit text labels are all switched off (the panel window is really hidden,
  not merely left stale)
- the draw callback is **unregistered** and the flight loop stops refreshing — the code really is not
  running, it is not merely invisible
- the on/off state of those four toggles is remembered and handed back on restore

Both entries are **idempotent**: clicking "off" while already off, or "on" while already on, only writes a
log line and leaves the state alone.

Restoring is **instant**: models are not reloaded (the loaded-obj cache stays), so the apron refills on
the next frame. It is the quickest way to bisect "something looks wrong in the scene": switch the plugin
off — if the artefact goes away it was this plugin, if it stays it was not.

> Why two fixed items instead of one item whose text follows the state: XPPython3's `appendMenuItem`
> fixes the item text at creation time and offers no way to change it. An earlier attempt destroyed and
> rebuilt the menu after toggling so the text could read "off"; X-Plane was still processing that very
> click while the menu was destroyed, the rebuilt menu never received clicks again — the symptom was
> exactly "once I turn it off I can never turn it back on". Hence: text never changes, the menu is never
> rebuilt, two entries plus idempotence do the job.

> Why not just disable the plugin: X-Plane unloads the loaded CSL objects on plugin disable, so a later
> enable has to load them all again (tens of seconds). The master switch only destroys instances and
> keeps the models, so it is a second-scale toggle.

### 3.2 The menu

Menu bar `MyCslTraffic`:

| Top level / submenu | Items and what they do |
|---|---|
| Top level | **启动 / 恢复全部效果**, **关闭全部效果（清空飞机）**: see 3.1.1; both are idempotent |
| 交通流量 (Traffic level) | Low / Medium / High / Ultra: switch level; identical to the panel buttons |
| 窗口与显示 (Windows & labels) | Traffic panel, timetable + radar (same page), radar (already inside the timetable page), screen status line, map labels, cockpit labels |
| 时刻表与工具 (Timetable & tools) | Export timetable CSV, slow drift on/off, TCAS targets on/off, reload config / CSL index (**no restart needed**), write current status to log |
| 高级调整 (Advanced) | Ground aircraft +5 ft / -5 ft / reset offset, debug: move aircraft in front of you |

The status line looks like this:

```
AI medium @ ZUUU (0.0 nm) | shown 15/15, ground 6, nearest 0.0 nm | farthest 9.6 | off-hours 2 | out-range 9 | no model 0
```

"on ground 6" means six of those aircraft are parked on real apron stands at the airport,
so you can confirm at a glance out of the window that the AI traffic is genuinely running.

### 3.3 Aircraft icons and flight labels on the built-in map

Press **M** to open X-Plane's Local Map. Every AI aircraft now gets a **pure-black aircraft outline** rotated to its
actual heading, plus its **callsign and altitude / taxi status**:

```
CCA4101  3800 ft
CES5812  ground
```

**If you don't see these labels**, click the **Layers** button at the top-right of the map and tick
**`MyCslTraffic 航班`** (it is on by default). That toggle resets when the sim restarts.

To turn it off: menu → `Show/hide map flight labels`, or set `[labels] map = false` in `config.toml`.

Why this is a map layer rather than "real" aircraft:

For other aircraft to show up on the map and in TCAS, X-Plane requires the
`sim/multiplayer/position/planeN` slots. There are only 19 of them (not enough for 35 aircraft),
they are contested with online plugins such as swift and xPilot (first one in wins), X-Plane would
render an extra model on top of our CSL so you'd see two aircraft, and every override must be
restored on exit or you leave ghost targets behind. So this uses the XPLMMap layer API instead:
**drawn on top, occupies no slot, writes no dataref, does not touch TCAS** — all 35 aircraft can be
labelled and the layer simply disappears when disabled or when the sim closes.

The trade-off, stated plainly: this layer lives on the **map only**. Labels in the 3D world are a
separate mechanism — see 3.4.

### 3.4 Callsign labels above the aircraft (like a network-client label)

Sitting in the cockpit (or in an external view), every AI aircraft in view gets three lines of text
pinned above its tail:

```
ZUUU-ZLXY                  <- top line: origin-destination route (omitted if no route data)
CCA4101                    <- middle line: callsign (bright yellow; ground targets switch to pale blue)
A320  3800ft  3.2nm        <- bottom line: type + altitude/status + distance from you
```

- Text carries a black outline, so it stays readable against a white fuselage or a bright apron
- The label sits **2 m above the top of the fuselage**, and taller types get a taller offset
  (A320 about 11.8 m, B77W about 18.5 m), so it never sinks into the airframe
- On the ground: taxiing departures read `A320  DEP RWY 02L  1.2nm`, taxiing arrivals read
  `A320  ARR GATE 105  1.2nm`, and static parked aircraft still read `A320  GND  0.2nm`
- Full brightness inside 6 nm, slightly dimmed from 6 to 12 nm, dimmest beyond 12 nm
- Only aircraft within 20 nm that are actually on screen are drawn (outside the field of view or
  behind you: skipped)
- Up to 25 labels at once, nearest first; tune with `screen_max_labels`
- **Collapsing the top-left panel does not hide the labels.** They used to share one draw callback
  with the panel, so hiding the panel blanked every label; that bug is fixed

To turn it off: menu `窗口与显示 → 座舱航班浮字 显示 / 隐藏`, or set `[labels] screen = false` in `config.toml`.
To change the range: `screen_max_nm` (default 20.0).

The label anchors on **the same local coordinates that were used to place the instance**, rather than
recomputing them. If a ground aircraft went through "feet → altitude in metres → local y" again, the
geoid offset (about 11 m at Chengdu) would creep in and the label would sit half a fuselage away.

How it works, in one line: read the camera datarefs (`sim/graphics/view/view_x/y/z`,
`view_heading/pitch/roll`, `window_width/height`), project the point above each aircraft onto screen
pixels, then draw with `XPLMDrawString`.
**Pure drawing — no datarefs written, TCAS untouched, your own flying unaffected.**

Projection uses X-Plane's own **3D projection matrix**, `sim/graphics/view/projection_matrix_3d`
(16 floats). X-Plane keeps the 3D matrix alive during 2D drawing precisely so plugins can attach
text labels to 3D objects. Deriving the projection from the field of view instead only works while
FOV is fixed and the view frustum is not shifted; as soon as you zoom with the mouse wheel (X-Plane
rewrites the projection matrix and moves the lens forward) the derived position drifts, which looks
like "after zooming in, the label stops following the aircraft". The FOV path is now only a fallback,
announced in the log as `[HUD] 读不到 3D 投影矩阵，退回按视场角推算`.

> Two API limits, stated up front so they are not mistaken for bugs: `XPLMDrawString` uses a
> single-byte font and cannot render non-ASCII text, so every label is pure ASCII (ground reads
> `DEP RWY 02L` / `ARR GATE 105` / `GND`, not Chinese); and the font size cannot scale with distance.

The coordinate conventions are the one thing that is easy to get backwards, and they are pinned down
by geometric assertions in `tools\check_hud.py`: X is east, Y is up, Z is **south**; heading is
degrees clockwise from true north; the screen origin is the **bottom-left** corner; and zooming in
(smaller FOV) must push a given point further from the screen centre.

### 3.4.1 Arrival / departure timetable (with runway in use)

Open it from the panel's **Timetable & Radar** tab, or `窗口与显示 → 进离港时刻表 + 雷达 打开`.

The header carries the airport, the date, the number of movements, the current wind and the two runways:

```
ZUUU  2026-12-28  104 flights
wind 200/8kt   RWY arr 20L / dep 20R
08:12 A CCA4101 A320 ZBAA-ZUUU 20L LANDED
08:35 D CES5841 A320 ZUUU-ZGGG 20R DEPARTING
```

Seven columns per row: **time / A or D / callsign / type / route / runway / status** (A = arrival, D = departure;
status is `LANDED` / `APPROACH` / `SCHED` / `DEPARTED` / `DEPARTING`). 13 rows per page with
`Prev` / `Next`, and the panel opens straight at the page containing "now".

**Where the runway data comes from** — it is real, not invented:

- Runway ends, latitudes and longitudes are read from X-Plane's own `apt.dat`
  (`tools\extract_runways.py` → `data\runways.json`, 14 airports / 41 runways). True heading and length
  are computed from the two end coordinates, so they do not depend on apt.dat's marker columns whose
  meaning has changed between versions. Shuangliu therefore really is 02R/20L and 02L/20R, 3602 m each.
- Which end is in use follows **the live wind**: the end with the largest headwind component
  `cos(wind direction − runway heading)` wins.
- **Arrivals / approaches** follow the live wind only **between the two ends of the primary runway**
  (the longest one); they never hop to another parallel or crossing runway — at Shuangliu that means
  02R ↔ 20L, because the approach tracks in the flight pool are laid along the primary centreline.
- **Departures** use a separate **second parallel runway** when one qualifies: same heading (≤10°),
  length ≥2000 m, lateral spacing 300–2800 m, with its end chosen by the same headwind rule
  (02R arrivals, 02L departures at Shuangliu). If no valid second runway exists (e.g. ZUTF's
  second-longest runway is a crossing runway), departures fall back to the primary runway.
- Each runway has its own lock, so landing rollout on one strip does not block lineup/takeoff on the
  other. The timetable and live traffic call the same `circuit.pick_end` / `circuit.pick_dep_runway`
  functions, so the runway printed is the runway actually used.
- In calm wind (below 3 kt) the longest runway is used, taking its default end, which is also what
  real airports default to.

**The callsigns are the same ones parked outside your window**: the timetable is generated directly from
`flight_pools\<ICAO>.json`, so the `CCA4101` you look up is the aircraft you can walk up to. Each pool
entry yields two movements; a gate entry is treated as a turnaround — an arrival, then a departure
45–90 minutes later.

Times are stable for a given flight and date (`crc32(callsign|date|slot)`) and reshuffle on the next day,
so it reads like a real daily timetable while staying fully offline.

To keep a copy: `时刻表与工具 → 导出当前机场时刻表 CSV`, written to
`PythonPlugins\MyCslTraffic\logs\时刻表_ZUUU_2026-12-28.csv` with a UTF-8 BOM so Excel opens it cleanly.

**If the panel will not open**: choosing `进离港时刻表 打开` first tries to bring the panel window up; if that
fails (for example PyOpenGL is missing) it automatically falls back to **painting the timetable as text on screen** —
ASCII columns, 13 movements per page, and choosing the same menu item again turns to the next page (the footer shows
`page x/y`). One of the two paths always works, so "the timetable cannot be opened in the sim" should no longer happen.

### 3.4.2 Origin / destination: every AI aircraft knows where it comes from and where it goes

Each pool entry may carry two airport codes, `dep_icao` / `arr_icao` — the **Dep** and **Arr** boxes in the editor.
They decide two things:

1. **Which side of the field the aircraft appears on**
   - Arrival: placed on the bearing from the field to its origin airport, nose pointing at the field.
     A Beijing→Chengdu arrival shows up to the north-east, tracking the runway, instead of appearing out west for no reason.
   - Departure: placed on the bearing from the field to its destination airport, nose pointing at the destination.
   - Gate / overfly: bearing untouched (gate positions come from the stand binding).
2. **The route column in the timetable** (see 3.4.1).

Only the two airport codes are stored; the bearing is computed locally. No network, no navigation database read,
no waypoints generated. This makes the aircraft *know where it is going*, it does not fly a route — real airways,
SIDs and STARs are the next step.

For a **gate** entry the two boxes mean *where it came from* / *where it goes next*, but the list shows only the leg
anchored at your field: `ZUUU-ZULZ` = parked at Shuangliu, next leg to Zhaotong. It is never rendered as
`origin-destination`, which would read as if the aircraft were departing from the other airport. The "where it came
from" leg still exists as its own arrival row in the timetable. Overflights (`OVF`) show both ends as-is — they really
are just passing overhead.

The bearing gets a deterministic ±5° jitter per callsign, and aircraft that still land on the same angle are nudged
0.5° apart (up to 2°), so several arrivals from one origin never stack into one visual "double fuselage" —
without changing which side of the field they come from.

Older pools (generated before this version) have no codes and still work: the plugin deterministically pairs an
origin/destination from the callsign (`crc32(callsign)`, same callsign → same pair forever) and uses it **only for the
bearing**, without rewriting your pool files. The pair never uses the field itself and always sits at least 80 nm away,
so you never get a fake 40 nm "Shuangliu→Tianfu" sector.

To ignore the route for one aircraft and use your hand-entered bearing instead, clear both boxes.

Three switches live in `[routes]` in `config.toml` and apply from `重新载入配置` (reload config) without a restart:

| Switch | Default | Effect |
|---|---|---|
| `enable` | `true` | off = ignore origin/destination entirely, back to random bearings |
| `affect_bearing` | `true` | off = record/display the route but keep the pool's `bearing` |
| `auto_for_legacy` | `true` | off = old entries get no derived route (route column shows `-`) |

### 3.4.3 TCAS: feeding these AI aircraft into your traffic instruments

Menu `TCAS：把 AI 飞机喂进交通仪表（开/关）`. It is **off by default** and takes effect immediately — no restart.

Once on, the aircraft you see are no longer just eye candy: they become traffic targets that X-Plane knows about.

- Traffic pages on the G1000 / navigation displays and anything reading `sim/cockpit2/tcas` will show them.
- X-Plane also paints its own traffic icons on the built-in map. If you want only this plugin's label layer,
  leave TCAS off and keep the map layer on.
- The panel grows a line near the bottom: `TCAS ON n tgt`, where `n` is the number of targets currently fed in
  (capped at 63, nearest first).

Two deliberate trade-offs, stated up front so they don't look like bugs:

1. **Only mode C (airborne) and GND (on the ground) are written — never TA/RA.** So it will **not** command
   "descend / climb" on your TCAS. These aircraft are scenery; they should not shout at you on short final.
2. **Turning it on first grabs the AI-aircraft control (`XPLMAcquirePlanes`).** If you are also running a network
   client such as VATSIM or IVAO, that control belongs to it: this plugin gives up immediately and logs
   `[TCAS] 拿不到 AI 飞机控制权…TCAS 保持关闭`. Everything else keeps working. That is exactly why it ships off.

Turning it off sets `override_TCAS` back to 0 and calls `XPLMReleasePlanes()`, handing control back to X-Plane or
the network client. **The master switch also turns TCAS off** (otherwise your instruments would keep targets that
no longer exist) and re-acquires it when you switch everything back on.

Three hard constraints, documented at the top of `mytraffic/tcas.py` — read them before touching this code:
positions must be written **every frame** (a target is dropped after 10 frames without an update, so the feed runs
inside the draw callback, not the 0.5 s refresh); a target must use exactly one coordinate style (`relative_*`
**or** `position/x|y|z`, never both); and each aircraft needs the same `modeS_id` every frame (here the low 24 bits
of `crc32(callsign)`).

### 3.4.4 Radar and timetable on one page (20 NM default, zoom 4–160 NM)

Menu `窗口与显示 → 进离港时刻表 + 雷达 打开` (the old radar entry opens the same page) opens **one wide ImGui window**:
the left column is the timetable with paging, and the right column embeds the radar canvas — no restart, no config
reload. There is no separate radar window any more; switching back to the Traffic tab restores the original narrow panel.

**How to read it:**

- **The centre is always your own ship**, north up. It is a radar screen that travels with you, not an airport diagram.
- The default radius is 20 NM, filling half the canvas, with **one ring every 2.5 NM** (2.5/5/…/20, 8 rings,
  outer one thickened). Each ring carries its radius, and 0/90/180/270 are marked N/E/S/W with a crosshair and 10° ticks.
- **Runways are line segments** built from the apt.dat runway endpoints (`data/runways.json`), each labelled
  with its designator (`02R`). At the default 20 NM the canvas radius is about 240 px, so a 3.6 km runway is about
  two dozen pixels: you can see where it is and roughly which way it runs. Lower `radius_nm` (say `12`) or zoom in
  with the wheel for more detail.
- **Every target** gets a dot, an 18 px **heading line** (pointing where the aircraft is going) and its callsign,
  coloured by state: ground yellow, arrival cyan, departure green, overflight grey.
- **Flight info** next to the dot, up to three lines: `callsign` / `state + altitude` / `route`.
  On the ground taxiing traffic reads `DEP RWY 02L type` or `ARR GATE 105 type` (static parking stays
  `GND type`); airborne reads `APP 3500` or `DEP 12000` (rounded to 100 ft).
  The third line is the route from 3.4.2 (`ZUUU-ZULI`).
- At most 20 targets get text (more turns into mush). If your own position cannot be read, the canvas shows
  a single `no own ship position` line instead of guessing a centre.

**Zooming:**

- **Mouse wheel** while the pointer is over the radar's right column: wheel up zooms in, wheel down zooms out.
  Each notch moves to the adjacent integer preset radius
  `4/5/8/10/15/20/25/35/50/70/100/160 NM`, so you no longer see odd values such as 25.9 or 19.2.
  Scrolling over the timetable on the left does not zoom the radar.
- **Buttons** under the header: `-`, `+` and `reset 20 NM`. `reset` returns to `[radar] radius_nm`
  (the configured base, 20 by default). If your XPPython3 build does not forward wheel events to ImGui,
  the buttons do exactly the same thing.
- Range is clamped to **4–160 NM**: closer and the runways cover the whole screen, farther and it is all rings.
- **Ring spacing adapts and prefers a divisor of the radius**: 2.5 NM rings at the default 20 NM (8 rings),
  5 NM at 35 NM (7 rings), 2 NM at 12 NM (6 rings), 20 NM at 120 NM (6 rings). Every preset keeps 5–9 rings,
  and the outer ring lands exactly on the radius instead of an "14, 15" half-step.
- The footer line always states the current view:
  `ring 2.5 NM  radius 20 NM  wheel / - + zoom  18/15 labelled`.

`[radar]` configuration (reload with the menu item after editing):

| Key | Default | Meaning |
|---|---|---|
| `radius_nm` | `20.0` | Canvas radius in NM — this is also the outer ring and the zoom "reset" value |
| `ring_nm` | `5.0` | Desired ring spacing in NM; recomputed to keep 5–9 rings and prefer a spacing that divides the radius |
| `heading_line` | `true` | Off: dots and text only |
| `show_route` | `true` | Off: drop the route line, keep callsign + altitude |
| `max_labels` | `20` | How many targets get text |

**If the panel or radar is unavailable:** when this XPPython3 install lacks `imgui` or `xp_imgui` (the log says so),
the panel and the embedded radar cannot be drawn; the timetable falls back to screen text and the radar column shows
an unavailable notice. Labels, the status line, CSV export and the traffic itself keep working — the radar is draw-only.

### 3.4.5 Aircraft really take off and land now (they vanish 40 NM out)

This is the most visible change in this build: **you can watch one aircraft actually land and another
one actually rotate and fly away.**

The arriving one (an `approach` flight from the pool, the one closest to the threshold goes first):

| Phase | What you see |
|---|---|
| Handover | **Keeps the aircraft's current position** on the extended centreline (nose and lateral offset corrected, altitude on the 3° path). Nothing teleports. Pool approach points already sit on that line |
| `final_cr` | 3° descent along the centreline, chasing a point 0.7–4 NM ahead |
| `rollout` | Flies down the centreline to touch down at 138 kt about 222 m inside the runway threshold, then decelerates along the centreline with speed brakes out, and **aims at the first reachable exit marking** (the edge from a runway-centreline anchor node out to the exit end - the line painted on the runway in the scenery). Only forward-swept markings qualify (apt.dat often also contains a backward-swept edge for the opposite landing direction), and only exits attached to the runway, so it never cuts across the grass to the second parallel taxiway. Braking is computed so it reaches the marking speed exactly at the start of the marking: 30 kt on a 30° rapid exit, 15 kt on a 90° connector |
| `vacate` | Rolls along the runway to the start of the marking, then **tracks the exit marking itself** (25°/s turn rate, line-following); past the halfway point it stays within 8 m of the marking. The runway lock is released on exit |
| `taxi_in` → `park` | Follows the real taxi centreline to its assigned stand and stops |

> Altitude only ever goes down: once established it closes onto the 3° path at no more than
> 2600 ft/min, and it may **never climb back**. The target follows the current distance to the
> threshold, which jitters as the aircraft corrects its heading; the old build allowed a 400 ft/min
> correction, so it kept sinking and climbing — that is the bobbing. Below the path it now simply
> levels off until the path descends to it.
>
> **Why the handover keeps the current position instead of a fixed FAF:** the pools are laid out
> along the extended centreline at **5 NM spacing** (3 / 8 / 13 / 18 / 23 / 28 … NM), each one exactly on
> the 3° path. Snapping the chosen aircraft to a fixed 8 NM point would put it straight on top of
> the aircraft already sitting there, and would drag an airborne aircraft backwards. The older
> "airport centre + random bearing + random altitude" pools are what needed a fix-up: the
> real-world case (`JYH0264`) was born at 6.0 NM / 6825 ft, 5.75 NM off the centreline, heading
> 307, so it dived at 2500 ft/min, skimmed past the field out to a FAF 11 NM away, overshot the
> turn and got kicked back into "re-approach" — orbiting for six or seven minutes without ever
> landing. `tools/check_circuit.py` pins this down using that aircraft's real geometry.
>
> **Aircraft on the same final are 5 NM apart**, which is 1,591 ft of vertical separation on a 3°
> path — a staggered queue instead of three aircraft glued at the same altitude. Two runtime
> guards keep it that way: inside 5 NM the follower's speed is clamped to the speed the aircraft
> ahead is *actually flying* (not the spawn speed from the pool), and inside 3 NM it stops
> descending and flies level. When the landing aircraft slows down on the runway, the follower no
> longer closes in on it. Measured offline (`tools/check_landing_gap.py`, ZUUU, Ultra, 20 minutes):
> 4.99 NM minimum spacing in the air, landings 2.21 minutes apart, zero go-arounds.
>
> Gear, flaps and lights follow the **height above the field** (`alt_ft − field elevation`):
> clean above 3000 ft AGL on approach, gear down below it; on departure the gear comes up
> 250 ft after liftoff (a positive rate of climb), not at 3000 ft. The old check used
> `alt_agl_ft`, which the pool does not have (default 0), so every cruising aircraft flew with its
> gear down; `tools/check_anim.py` pins that down.
>
> Aircraft under the runway cycle also have exactly **one writer** (the per-frame `tick_ground`);
> the 0.5 s refresh never touches them. That refresh used to keep a "if the per-frame loop hasn't
> run for 1 s, I'll write it" fallback, so one hitch longer than a second snapped the aircraft back
> to its pool/spawn altitude and the next frame pulled it down again — that is what made the same
> aircraft bob. A stuck frame now leaves the aircraft in place instead of jumping;
> `tools/check_singlewriter.py` pins this down with a deliberate 1.5 s frame gap.
>
> If anything still bobs, the log shows `[BOB] <callsign> writer=… alt A → B ft (Δ…)`, naming
> the aircraft and which writer did it.

The departing one (a `gate` flight from the pool):

| Phase | What you see |
|---|---|
| `push` | Straight pushback out of the stand, nose heading unchanged |
| `taxi` | Joins the taxi centreline and taxis to the runway entrance |
| `hold_short` | Waits at the holding point if the runway is still in use |
| `lineup` | Taxis onto the runway and lines up with the runway heading |
| `takeoff` | Accelerates, rotates at 145 kt after at least 700 m |
| `climb` | Climbs on runway heading, then turns away past 6 NM |

**It is destroyed at 40 NM from the airport** (`[circuit] despawn_nm`), so don't expect it to reach
your destination — these are local circuit aircraft, not en-route traffic. That callsign will not
reappear for 15 minutes.

Worth knowing:

1. **Only the runway is locked, not the taxiways.** One aircraft can be landing and vacating while
   another waits at the holding point; but line-up / takeoff roll / landing roll are mutually exclusive.
2. **A landing takes roughly 8–12 minutes** end to end (3–4 minutes on final plus the taxi-in), and a
   departure from pushback to wheels-up is about 20 minutes, because the taxi route really is several
   kilometres. To speed it up raise `[traffic.taxi] depart_taxi_mps` / `arrive_taxi_mps` (m/s; 6.5 ≈ 13 kt).
3. **Arrivals pick a free stand themselves**, avoiding occupied stands and anything within 55 m of you.
   At most 4 landed-and-parked aircraft are kept; older ones are removed first.
4. **No position snapping on final.** It tracks a point ahead on the centreline, so you will see the
   offset bleed off over the last 1–2 NM; if it drifts more than 2 NM wide it goes around and
   re-establishes instead of cutting across the runway.
5. **No navigation database needed.** Runway ends and taxi nodes come from `data/runways.json` /
   `taxiways.json` (extracted from `apt.dat`), and the profile is plain 3° geometry. No SID/STAR,
   no `earth_nav.dat` reading.
6. Turn it off with `[circuit] enable = false`, or `[traffic.taxi] enable = false` (shared state machine).

### 3.5 Why there is always an aircraft right next to you on entry

Ground aircraft are not scattered by "airport reference point + bearing/distance". Every refresh they
are **bound to the closest free stand among that airport's real stands, measured from where you
actually are** (`gate_nearby = true`).

Measured at Chengdu Shuangliu (`tools\check_gate_near.py`, medium = 6 on the ground):

| Where you stand | Closest parked aircraft | Farthest one |
|---|---|---|
| Beside the taxiway | **70 m** | 830 m |
| Airport centre | 339 m | 834 m |
| North of T2 | 364 m | 735 m |
| South cargo apron | 65 m | 960 m |

Beijing Capital gives 159 m / 700 m (T3 north 266 m / 905 m), Pudong 245 m / 779 m. In other words:
**unless you are facing away from the apron, you will see them.**

Three stability rules:

- The binding is remembered per callsign, so **aircraft do not follow you while you taxi** (real
  aircraft don't either)
- Only an airport change, or moving more than 400 m, triggers a re-assignment
- The ones parked far away are remembered per callsign too; only a level change can swap the set

If you would rather keep the stands written into the pool, set `[traffic] gate_nearby = false`.

**Farther stands: the apron needs depth (`[traffic.gate_far]`)**

"Always the closest stand" overdone looks wrong: a ring of aircraft around your cockpit and an empty
far apron makes the airport look like a model display. From the medium level up, a few of the ground
aircraft park several hundred metres away:

| Level | Aircraft parked far |
|---|---|
| Low | 0 (keep only what is in front of you; cheapest) |
| Medium | 3 |
| High | 5 |
| Ultra | 7 |

Distance is clamped to 250–1000 m (`min_m` / `max_m`; beyond 1 km you cannot make them out anyway),
and `keep_near = 2` keeps at least two in front of you. The far stands are split into N equal bands by
distance and one is taken per band, so the aircraft end up in different pier areas instead of one row;
far aircraft are bound **before** the near ones, otherwise the near ones fill forward and grab the far
stands first.

Measured (`tools\check_gate_far.py`, standing beside the Shuangliu taxiway):

| Level | Where the far aircraft ended up |
|---|---|
| Medium | 265 / 554 / 830 m |
| High | 265 / 454 / 613 / 783 / 891 m |
| Ultra | 265 / 399 / 509 / 631 / 775 / 854 / 909 m |

If the far band cannot be filled (small airport, or your position has few stands around it), those
aircraft fall back to the near stands and nothing is lost. To disable it, set `enable = false` or a
level's `count_by_level` to 0.


### 3.6 Two details that decide whether parked aircraft look right

**① Paired stands hold only one aircraft (`gate_group_exclusive`)**

apt.dat defines a lot of stands in pairs: `313L` / `313R`, `507L` / `507R`. These are **two sides of
one physical stand** (a bridge can dock left or right — but only one aircraft at a time). Treating them
as two separate stands parks two aircraft on top of each other and they visibly clip.

By default the plugin groups stands whose names match after stripping a trailing `L`/`R`, and gives
each group to at most one aircraft. To disable:

```toml
[traffic]
gate_group_exclusive = false
```

Side note: apt.dat also contains **identically named stands at different locations** (Shuangliu has
two stands both named `F`). Name-based grouping fixes that duplication as well. Measured with
`tools\check_gate_groups.py`:

```
ZUUU beside taxiway  ground 6  stands 313,314L,311,312,310,315L    OK
ZUUU north of T2     ground 6  stands F,R,134,132,147,135          OK
```

**② Ground height: use the probe's LOCAL coordinate directly — plus a knob in the menu**

This one bit us twice, so it is worth spelling out:

**Trap 1**: the airport reference elevation is a single representative number for the whole field and
can differ from a given apron by a dozen feet. Placing aircraft on it sinks them into the ground,
leaving only a tail fin sticking out.

**Trap 2 (much subtler)**: the terrain probe returns a **local-coordinate y in metres**, while
`worldToLocal` expects an **altitude in metres above sea level**. Between those two references sits
the geoid undulation (about 11 m around Chengdu). Convert the probe value to feet and feed it back,
and every aircraft sinks about 11 m — **exactly what you were seeing** (probe 1661 ft vs reference
1625 ft, a 36 ft ≈ 11 m difference).

The fix: **ground aircraft are positioned purely in local coordinates** — whatever y the probe gives
is used as-is, with no unit conversion at all. Airborne traffic still uses altitude (a few metres of
error at altitude is irrelevant).

**If a few feet of error remain visible** (OBJ pivot, scenery surface accuracy), the menu gives you
three knobs that re-place everything immediately:

| Menu item | Effect |
|---|---|
| 地面飞机抬高 5 ft | raise the whole ground fleet by 5 ft |
| 地面飞机降低 5 ft | lower it by 5 ft |
| 地面高度偏移归零 | back to 0 |

The value is written into `[traffic] gate_alt_offset_ft` in `config.toml` (backed up to
`config.toml.bak` before writing), so it survives a restart. No code changes, no restart needed —
just click while watching the aircraft.

Each new stand leaves one line of evidence in the log:

```
[ALT] 30.56623/103.94669 player - / probe 1661 / ground_elev - / ref 1625 -> using 1661 ft (probe)
```

**③ Gear and lights: the plugin registers the CSL animation datarefs itself**

X-CSL models are not static pictures. Their landing gear, flaps and lights are driven by
ten custom datarefs (`libxplanemp/controls/*`). Those names are registered by multiplayer
clients (xPilot / swift), so on a machine without them X-Plane treats every one as 0, and
the result is:

> **every ground aircraft sits with its gear retracted, fuselage flat on the apron.**

The plugin now registers all ten itself at startup (look first, create only if missing) and
feeds each aircraft its own values:

| State | Gear | Flaps / slats | Lights |
|---|---|---|---|
| Parked at a stand | down | 0 | **red/green/white navigation lights only** |
| Taxiing on the apron | down | 0 | nav + beacon + **taxi light** (no landing, no strobe) |
| Takeoff roll | down | 0.3 / 0.6 | nav + beacon + taxi + landing + strobe |
| Initial climb, below 250 ft AGL | down | 0.3 → 0.15 / 0.6 | nav + beacon + landing + strobe |
| Climbing above 250 ft AGL | up | 0.15 until 1 000 ft, then clean | nav + beacon + strobe |
| Approaching, below 3 000 ft AGL | down | 0.8 / 0.6 | nav + beacon + landing + strobe |
| Cruise / above 3 000 ft AGL on approach | up | 0 | nav + beacon + strobe |

Two separate knobs, because they are two different procedures: `[traffic] gear_down_agl_ft`
(3 000 ft, approach) and `gear_up_agl_ft` (250 ft, after a positive rate of climb). They used to
share one 3 000 ft value, which made departing aircraft climb with the gear hanging out.

Stand lighting follows real operating practice: the **beacon must be off during boarding and
refuelling**, and strobes, taxi and landing lights are never left on while parked. Parked
aircraft also have their engines shut down, so the fans do not spin.

**Ground movement is pushback → turn while rolling → follow the taxiway centreline**: at each
airport the clearest aircraft is **pushed straight back 25 m** at 0.8 m/s — its nose heading never
changes, because a real aircraft is moved by a tug on the nose gear; it never reverses on its own
and never swings its nose around while parked. Once the push is done the tug releases and the
aircraft drives forward: its position stays exactly on the **apt.dat taxiway centreline**
(`1201` nodes / `1202` edges, bundled for 13 airports, interpolated by distance travelled), while
the nose chases a point 8 m ahead at a limited turn rate. **Whenever the nose is not yet aligned the
speed drops to 30%**, so what you see is one continuous arc — slow the turn, then accelerate away —
not a pirouette on the stand and not a sideways slide. It runs 300 m at about 2.5 m/s and stops at
the end of the route holding the taxi light, as if waiting for clearance.

**Positions are advanced every frame** — a separate flight loop registered with interval `-1`
(which in the SDK means "next cycle", i.e. every frame; `0` would mean *do not call me*) only
calls `tick_ground()`, so a step is about 4 cm and the movement is continuous. The 0.5 s main loop
now only picks flights and caps the count; it no longer drags the aircraft along in half-second
jumps of 1.25 m, which is what looked jerky. Speed, path and total distance are unchanged.

Three earlier builds were wrong: ① reversing back and forth (rocking in place), ② pushing toward the
"most open side" (sliding out sideways), ③ turning the nose 90° on the spot before rolling
(the "turning around on the stand" you saw). The current build fixes all three: the pushback is a
straight reverse, the turn happens while moving, and the path follows real taxi nodes.

Safety rules: the whole path is sampled, and if it comes within 15 m of a neighbouring AI the
aircraft does not move at all. A stand whose **connection to the taxiway exceeds 120 m**, or that
leaves **less than 150 m of route** once connected, is not chosen either.

```toml
[traffic.taxi]
enable = true          # false = everything stays parked with nav lights only
count = 1              # how many move per airport
pushback_m = 25.0      # how far it is reversed, in metres (nose heading unchanged)
pushback_mps = 0.8     # pushback speed, a tug is slow
turn_radius_m = 9.0    # nose-wheel turn radius while taxiing, metres
turn_dps = 25.0        # turn-rate cap, deg/s
lookahead_m = 8.0      # look-ahead distance when tracking the centreline, metres
taxi_m = 300.0         # how far it taxis once on the centreline, in metres
taxi_mps = 2.5         # taxi speed, about 5 kt
```

ZUTF (Tianfu) has no taxiway data in apt.dat, so aircraft stay parked there — that is expected.

The log shows one line:

```
[CSL] animation datarefs ready 10/10, gear drivable
```

That line must appear **before any obj-loading log**. The reason matters: X-Plane binds the
`ANIM_hide … gear_ratio` style lines in an obj to a dataref at the very moment the obj is
loaded. If the name does not exist yet, those animation lines are marked invalid and
**skipped permanently** — registering later cannot repair it. So the plugin registers all ten
in `XPluginStart`, before anything is loaded; and if it ever finds an obj that was loaded too
early, it unloads and reloads it so the binding is redone.

If it says "not drivable (models will sit on their bellies)", another plugin on this machine
has claimed those names — send me `logs/mytraffic.log`.

**④ No aircraft will sit on top of you any more**

The old rule only skipped stands within 22 m of you. That is nowhere near enough for an
A320 (38 m long, 36 m span): the nose clears your cockpit while the wing sweeps right
through it.

Both distances are now configurable:

```toml
[traffic]
gate_min_player_m = 55.0    # stands closer than this to you are not given to AI
gate_min_sep_m    = 50.0    # minimum centre-to-centre distance between AI aircraft
```

Measured at 7 stands (beside the ZUUU taxiway, next to ZBAA 18L, beside ZSPD T1, …): the
nearest AI is 65–364 m away and the closest AI pair is 54–83 m apart, so nothing overlaps.
If stands run out, the separation is relaxed to 55 % and retried — but **your own safety
distance is never relaxed**.


---

## 4. The flight-pool editor (no sim needed)

Double-click **`启动编辑器.bat`** in the project folder.

Three areas:

- **Left** — flight list for the current airport (callsign / airline / type / state / hours / placement / altitude / domestic / enabled)
- **Top right** — detail form for the selected flight; click "write form back to this flight" when done
- **Bottom right** — preview: drag "simulated hour", pick a level, and see exactly which aircraft get selected, their scores, and which ones lack a model

Common actions:

| Button / menu | Purpose |
|---|---|
| Airport dropdown | Switch pool (ZUUU / ZUTF / ZUCK / ZPPP / ZSPD / ZSSS / ZBAA / ZBAD / ZGGG / ZGSZ / ZLXY / ZSNJ / ZSHC / ZHHH) |
| Add / Duplicate / Random fill... / Delete / Move up / Move down | Maintain the flight list (skip hand-typing with "Random fill...", see below) |
| Tools -> Scan X-CSL index | Scan the model package; previews and match checks then use the real library |
| Tools -> Recompute domestic flags | Bulk-refresh the "domestic" flag from airline codes |
| Tools -> Check local model matching | Tells you which aircraft would be skipped in-sim for lack of a livery |

### Random fill: build a batch instead of typing rows

Click `Random fill...`, choose how many rows (default 12), tick the states you want (gate / approach /
departure / overfly), optionally give a seed (same seed reproduces the same batch), and tick
"clear the pool first" to rebuild instead of append.

It is not blind randomness — the four rules exist so the aircraft you generate actually show up in-sim
looking right:

- **Ground first**: stands are filled before anything else (half the batch, at least 6 rows), and only the
  remaining slots go to approach / departure / overfly. With the old weight-only draw (32% gate) a batch of
  12 produced 3-4 parked aircraft, and after 23:00 the 06-23 gate windows filtered even those away — users
  ended up with a single aircraft on the apron. Untick "gate" if you only want airborne traffic.
- **Types come only from liveries that airline really has in your CSL package** (from `logs/csl_index.json`,
  written by the plugin after one run; otherwise scan with Tools -> Scan X-CSL index; otherwise it falls back
  to combinations already present in your pools and says so in the dialog).
  No "Sichuan Airlines jet wearing a Macau livery", and no aircraft skipped for a missing model.
- **Callsigns avoid every number already used**, so two rows never overwrite each other.
- **Hours / distance / altitude follow each state's sensible range** (gate rows are all-day, because a parked
  aircraft is parked; approach rows automatically point at the airport), so validation passes as-is.

About three quarters of the rows are drawn from airlines already in this pool plus major Chinese carriers,
the rest from the full set — so a Chinese airport does not end up full of foreign freighters.
Junk codes like `@TA` found in CSL folder names are filtered out.
After filling, the status bar reports how many are on the ground, how many airlines and how many types.

Older pools still carry 06-23 gate windows; the plugin side covers that with `gate_ignore_hours = true`
(see the config section), so parked aircraft no longer vanish at night even without regenerating a pool.

Editor self-check: `python tools/check_fill.py` (34 assertions, pure functions, no dialogs, including
"still 6 aircraft on the ground at 23:30").

**Placement: prefer "relative to airport"** — just give bearing (deg), distance (nm) and height above ground (ft).
Approach traffic is automatically turned toward the airport, and you never have to recompute coordinates when you change airports.
The resolved lat/lon is shown live under the form.

**Use ICAO three-letter airline codes** (CCA / CSN / CES / CSC ...), because that's what the CSL package uses.
IATA two-letter codes (CA / MU / 3U) are converted automatically.

Saving runs validation first (callsign format, aircraft type code, time window, plausible position).
Problems are listed, and you can still force-save.

> After saving in the editor, click "Reload config / CSL index" once in the sim.

---

## 5. Configuration

File: `MyCslTraffic\config.toml`

The settings you'll actually touch:

```toml
[general]
start_enabled = false       # false = do nothing on load (click 「启动 / 恢复全部效果」 to start)
                            # true  = start as soon as the plugin loads (old behaviour)
                            # keep it false when flying online, and make sure the plugin is off

[traffic]
level = "medium"            # default level: low / medium / high / ultra
min_keep = 5                # guaranteed minimum, keep it at 5 or above
update_interval_sec = 0.5   # refresh interval; raise to 1.0 if FPS drops
airport_detect_nm = 15      # how close counts as "being at this airport"
gate_nearby = true          # park ground traffic on the closest free stand; false = use pool stands
gate_ignore_hours = true    # parked aircraft ignore active_hour (a parked jet stays parked)
                            # false = strict schedule (the apron empties after 23:00)

[traffic.levels]            # cap per level, freely adjustable
low = 5
medium = 15
high = 25
ultra = 35

[traffic.gate_quota]        # at least this many aircraft parked on real apron stands
low = 4
medium = 6
high = 9
ultra = 12

[traffic.gate_cap]          # at most this many on the ground; the rest are swapped for airborne flights
low = 5
medium = 9
high = 12
ultra = 15

[traffic.approach_quota]    # at least this many aircraft on approach (the landing queue)
                            # too few and the runway sits idle: the front one lands, the next goes around
                            # 5 NM spacing on final leaves six of them inside the 30 nm cutoff
low = 3
medium = 4
high = 5
ultra = 6

[traffic.gate_far]          # medium and above: park a few several hundred metres away (apron depth)
enable = true
min_m = 250                 # closer than this does not count as "far" (metres)
max_m = 1000                # farther than this is not used (unreadable beyond 1 km)
keep_near = 2               # keep at least this many right in front of you

[traffic.gate_far.count_by_level]   # how many park far, per level
low = 0
medium = 3
high = 5
ultra = 7

[range.range_by_level]      # active radius per level, nautical miles
low = 8
medium = 12
high = 16
ultra = 20

[range]
hard_cut_nm = 30.0          # hard cutoff: anything farther is never selected (0 = no limit)
                            # 30 not 20: a 5 nm final queue needs to reach 28 nm to hold six aircraft

[labels]
map = true                  # callsign labels on the built-in map
screen = true               # floating callsigns in the 3D view
screen_max_nm = 20.0        # only label aircraft closer than this

[scoring]                   # scoring weights
cn_airline_bonus = 40       # bonus for mainland carriers
near_bonus_max = 12         # max bonus for proximity
csl_matched_bonus = 30      # bonus when a matching livery exists
csl_missing_penalty = -20   # penalty when no model is available

[scoring.state_bonus]       # raise "approach" to push arrivals to the top
approach = 25
departure = 20
gate = 10
overfly = 5

[motion]
enable = true               # background traffic actually flies (per-frame steps); false = all frozen
max_drift_nm = 8.0          # legacy "snap back" value; traffic now recycles at despawn_nm instead
```

Then click "Reload config / CSL index" in the sim.

---

## 6. Troubleshooting

| Symptom | What to do |
|---|---|
| No MyCslTraffic menu | Check `PI_MyCslTraffic.py` is at the **top level** of `PythonPlugins\`; read `XPPython3.log` |
| No aircraft at all | Read `logs\mytraffic.log`: `[CSL] 目录 0 个` means the path didn't resolve; `条目 0` means the path is wrong |
| Aircraft wear other airlines' liveries | That airline has no livery for that type in the pool; run `python tools\check_pool_match.py` for details |
| Aircraft sunk into terrain / floating | Check `alt_agl_ft` (height above ground); in absolute-coordinate mode use `alt_ft` (MSL) |
| Wrong airport detected | Raise `airport_detect_nm`; the pool filename must match the airport ICAO exactly |
| Low FPS | Set `update_interval_sec` to 1.0; drop to Low or Medium |
| Pool edits don't apply | Click "Reload config / CSL index" in the sim |
| Airborne traffic never moves (while the one on the ground does) | Usually a **stale top-level entry**: the upgrade only replaced files inside `MyCslTraffic\`. Copy `PI_MyCslTraffic.py` to the top level of `PythonPlugins\` again; `logs\mytraffic.log` must show `[AIR]` lines for aircraft to really be flying |
| Several aircraft stacked on one point | Old pool artifact; re-run `python tools\seed_pools.py`. The closest pair in a pool should be ≥ 0.7 NM apart |
| Panel doesn't appear | Check the log for `[PANEL]` lines. If this XPPython3 build ships no imgui, the panel is skipped automatically and only the menu/status line remain |
| Panel buttons don't respond | X-Plane doesn't hand mouse events to plugins by default. Switch level from the menu instead (fully equivalent), and send us the `[PANEL]` log lines |
| Aircraft fly but no cockpit labels | Look for `[HUD] 首次画出 N 个座舱浮字` in the log. If absent, everything is behind you or outside the view (pan around); if present but invisible, raise `screen_max_nm` |
| Labels appear shifted or mirrored | The camera axis convention doesn't match; send the `[HUD] FOV ...` log lines |
| Nothing on the ground at the airport | You are not at one of the 14 pooled airports, or `gate_quota` was set to 0; check the "shown x/y (on ground n)" log |
| Only one aircraft on the ground at night | Older pools wrote 06-23 gate windows, so the apron emptied after 23:00. Make sure `gate_ignore_hours = true` (the default), or run Random fill again to write all-day ground rows |
| **The map shows aircraft right next to me, but nothing is rendered in 3D** | This is the most subtle trap in the project — see 6.1 below. First look for a batch of `[XP] obj 加载完成 xxx.obj` and `[DIAG] ... obj 就绪 N 加载中 M` lines; N should climb to the number of parts that airport uses within ~15 seconds |

### 6.1 Why "it's right next to me on the map but invisible in 3D" happens

`XPLMInstanceCreate` has a nasty behaviour: **if the OBJ you pass in is still loading
asynchronously, X-Plane creates an "empty instance" — its position is perfectly correct,
it reports no error, `instanceSetPosition` returns success, and it never renders.**

That produces exactly this combination: a grey dot on the built-in map right beside you,
a log line reading `显示 15/15 架（地面 6，最近 0.01 nm）`, `[CSL] 缺模型 0` — and an empty
3D window. **Coordinates and altitudes are fine; the instances themselves are hollow.**

The early build used `loadObject` plus "wait one 0.5 s refresh cycle before creating the
instance", gambling that the OBJ had finished loading. IVAO CSL OBJs carry large textures,
0.5 s is nowhere near enough, so every single instance was hollow.

The current build:

1. Uses `loadObjectAsync` and only trusts a handle delivered by its **completion callback**;
2. Creates instances only after **every part** of that aircraft (fuselage + livery layer) is
   ready — a missing part defers the whole aircraft rather than leaving half of one;
3. Fires the async load for *all* not-ready parts each cycle, so it can't stall on
   "first part not ready → return → second part never even requested";
4. Falls back to synchronous `loadObject` only after 8 s without a callback, so an aircraft
   never disappears indefinitely;
5. Self-heals: if an instance outlives a change in its OBJ's state, it is destroyed and rebuilt.

One more thing was fixed at the same time: **ground aircraft now use a terrain probe
(`XPLMProbeTerrainXYZ`) for the real ground height at their spot.** The airport reference
elevation is a single representative number and can differ from a given apron by a dozen feet;
placing aircraft on the reference elevation sinks them entirely into the ground at some aprons —
which also looks like "nothing is there". If the probe is unavailable it falls back automatically.

Normally the aircraft appear beside you within ~15 seconds of entering the sim, and the log shows:

```
[XP] obj 加载完成 B738Wfan.obj
[XP] obj 加载完成 B738Wfa_CCAWL.obj
[XP] CCA4101 有 2 个部件还在加载，本机暂缓      ← normal transition
[RUN] 显示 15/15 架（地面 6，最近 0.02 nm）
```

---

## 7. Offline self-checks (no sim required)

From the project folder, using the Python that ships Tk:

```bat
python tools\selftest.py          :: config / pool validation / CSL inference / level caps / 24h coverage / relative placement / ranking / degradation
python tools\ui_smoke.py          :: editor UI construction + preview
python tools\check_real_csl.py    :: scan the real CSL package and report
python tools\check_pool_match.py  :: verify all 596 flights' liveries one by one
python tools\check_levels.py      :: 14 airports x 4 levels: totals and how many are on the ground
python tools\check_hud.py         :: cockpit-label projection geometry (20 assertions; a flipped axis fails here)
python tools\check_radar.py       :: embedded radar: projection / rings / runway segments / labels + full frame + right-column wheel gating
python tools\precheck_install.py  :: end-to-end precheck of the installed plugin, panel + map labels + cockpit labels + radar toggle included
```

Measured on this machine:

- CSL scan: **5,303 liveries, 91 aircraft types, 1,375 airlines, 0 missing files, ~1.3 s**
- Flight pools: **all 596 flights match their own airline's livery exactly — 0 fallbacks, 0 misses**
- Four levels (`check_levels.py`, all 14 airports): `5+4 / 15+6 / 25+9 / 35+15` (total + how many parked), farthest ≤16 nm
- Cockpit labels: **all 20 geometric assertions pass** (north centred, left/right symmetric, pitch moves it down, roll rotates it, behind-the-camera skipped)
- Precheck: 15 aircraft = 30 instances (2 parts each, perfectly co-located); level switching and cleanup all correct

---

## 8. Don't write arbitrary aircraft types

Pool aircraft types are chosen against **what actually exists in your CSL package**, not against real-world fleets.
This package differs from common knowledge in a few places:

| Airline | Types available in the package | Don't use |
|---|---|---|
| Sichuan CSC | A20N A21N A319 A332 A333 E145 | ~~A320~~ ~~A321~~ |
| Shenzhen CSZ | B739 | ~~A320~~ ~~B738~~ |
| Spring CQH | A20N | ~~A320~~ |
| Juneyao DKH | A21N A321 B789 | ~~A320~~ |
| Shandong CDG | CRJ2 | ~~B738~~ |
| Loong CDC | B733 | ~~A320~~ |
| Kunming KNA / West Air CHB | no liveries | leave them out for now |

After editing a pool, always run `python tools\check_pool_match.py`. Both "fallback" and "missing" should be 0.

To rebuild all pools in bulk: edit `POOLS` in `tools\seed_pools.py` and run it
(**it overwrites any hand-edited JSON**).

---

## 9. Scope of this version

**Included:** automatic pool switching by airport, four traffic levels, guaranteed 5 aircraft,
mainland-first ranking, automatic X-CSL scanning and matching, in-sim panel, screen status line,
flight-pool editor, offline self-checks, origin/destination per flight, the radar embedded in the timetable page
(own ship centred, 20 NM default, zoomable 4–160 NM, runway segments plus target dots / heading lines / flight info), and
**real take-offs and landings** (3° final, touchdown, landing roll, vacating, taxi to stand;
pushback, taxi, line-up, rotate at 145 kt, climb, despawn 40 NM out).

**Deliberately not included** (to keep it small and stable):

- No networking, no ADS-B, no WorldTraffic data parsing
- Approaches follow the runway centreline on a plain 3° profile — **not real SID/STAR or airways**;
  `earth_nav.dat` is never read and no FMS plan is written
- Pushback / taxi / line-up / take-off / landing states exist, with 5 NM spacing on final and
  go-arounds, but no follow-the-leader spacing on the ground and no radio;
  ATC clearances are not simulated
- No model downloads; you supply the models
- No ATC integration

**Verified vs. not yet verified:**

- Verified: all offline logic, real CSL package scanning, multi-part instancing, coordinate conversion,
  level switching, resource cleanup
- **Needs one confirmation run from you:** whether the panel and the on-aircraft callsign labels
  appear. The root cause is already found and fixed from the real X-Plane log — XPPython3 4.7.1
  passes **four** positional arguments to a draw callback while ours declared three, so every frame
  threw `TypeError: draw_cb() takes 3 positional arguments but 4 were given`. XPPython3 swallowed
  it into `XPPython3Log.txt`; our own log still said "registered", and nothing was ever drawn.
  The callback is now `def draw_cb(self, *args)`, which accepts 2/3/4/5 arguments.
  **X-Plane must be fully restarted** for the new module to be imported.
  After the restart, check `logs\mytraffic.log` for `[DRAW] 第 1 帧回调`: if it is there the callback
  runs and any remaining problem is projection/coordinates; if it is missing the problem is still
  registration.

---

## 10. Files

```
XPlane12-AITraffic\
├── README.md                  <- detailed developer/maintainer documentation
├── DOC\
│   ├── 使用说明_中文.md        <- Chinese user guide
│   └── User-Guide_EN.md       <- this file
├── 启动编辑器.bat             <- double-click to open the flight-pool editor
├── plugin\                    <- plugin source (this is what gets copied into X-Plane)
├── editor\editor.py           <- editor
├── tools\                     <- self-tests / pool generator / precheck scripts
└── docs\开发路线图.md
```

---

*This plugin and all of its documentation were written by Doubao AI.*
