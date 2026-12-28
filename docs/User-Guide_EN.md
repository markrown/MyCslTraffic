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
| Version | v1.0.1 |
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

There is also a **hard 20 nm cutoff**: no matter which level you pick — the fallback pool included —
anything farther than 20 nm is simply never selected, so every aircraft stays within 20 nm of you.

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
+-- MyCslTraffic ----------------------------+
| [* Live] [Timetable]                       |
| ZUUU   local 10:24                         |
| Flying 11 / limit 15   missing 0  CSL 5303  |
| Traffic level                              |
| [Low 5] [* Med 15] [High 25] [Ultra 35]    |
| CSC8802  CSC A319  GND  0.5 nm             |
| CCA4105  CCA B738  DEP  2.0 nm             |
| ...                                        |
| [ ] Status line (bottom left)              |
| [ ] Slow drift                             |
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

The top of the menu holds **two fixed items** (not one item with changing text):

```
总开关：关闭全部效果（清空飞机）      turn everything off
总开关：恢复全部效果                  bring it back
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

| Item | What it does |
|---|---|
| **总开关：关闭全部效果 / 恢复全部效果** | Two topmost items, see 3.1.1; both are idempotent |
| Low / Medium / High / Ultra traffic | Switch level; identical to the panel buttons |
| Reload config / CSL index | Use after editing `config.toml`, a pool, or installing new models — **no restart needed** |
| Show/hide traffic panel | Collapse the panel |
| Show/hide screen status line | One line of text in the bottom-left corner |
| Show/hide map flight labels | Callsign labels on the built-in map, see 3.3 |
| Show/hide cockpit labels | Floating callsigns next to each aircraft in the 3D view, see 3.4 |
| TCAS: feed AI aircraft into traffic instruments (on/off) | Makes these aircraft X-Plane TCAS targets (G1000 / map / traffic instruments), see 3.4.2 |
| Write current status to log | For troubleshooting |

The status line looks like this:

```
AI medium @ ZUUU (0.0 nm) | shown 15/15, ground 6, nearest 0.0 nm | farthest 9.6 | off-hours 2 | out-range 9 | no model 0
```

"on ground 6" means six of those aircraft are parked on real apron stands at the airport,
so you can confirm at a glance out of the window that the AI traffic is genuinely running.

### 3.3 Flight labels on the built-in map

Press **M** to open X-Plane's Local Map. Every AI aircraft is labelled with its **callsign and altitude**:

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

Sitting in the cockpit (or in an external view), every AI aircraft in view gets two lines of text
pinned above its tail:

```
CCA4101                    <- top line: callsign (bright yellow; ground targets switch to pale blue)
A320  3800ft  3.2nm        <- bottom line: type + altitude + distance from you
```

- Both lines carry a black outline, so they stay readable against a white fuselage or a bright apron
- The label sits **2 m above the top of the fuselage**, and taller types get a taller offset
  (A320 about 11.8 m, B77W about 18.5 m), so it never sinks into the airframe
- Parked aircraft read `A320  GND  0.2nm`, which separates them from airborne traffic at a glance
- Full brightness inside 6 nm, slightly dimmed from 6 to 12 nm, dimmest beyond 12 nm
- Only aircraft within 20 nm that are actually on screen are drawn (outside the field of view or
  behind you: skipped)
- Up to 25 labels at once, nearest first; tune with `screen_max_labels`
- **Collapsing the top-left panel does not hide the labels.** They used to share one draw callback
  with the panel, so hiding the panel blanked every label; that bug is fixed

To turn it off: menu → `Show/hide cockpit labels`, or set `[labels] screen = false` in `config.toml`.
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
> `GND`, not "地面"); and the font size cannot scale with distance.

The coordinate conventions are the one thing that is easy to get backwards, and they are pinned down
by 29 geometric assertions in `tools\check_hud.py`: X is east, Y is up, Z is **south**; heading is
degrees clockwise from true north; the screen origin is the **bottom-left** corner; and zooming in
(smaller FOV) must push a given point further from the screen centre.

### 3.4.1 Arrival / departure timetable (with runway in use)

Open it from the panel's **Timetable** tab, or `MyCslTraffic → 面板：打开进离港时刻表`.

The header carries the airport, the date, the number of movements, the current wind and the two runways:

```
ZUUU  2026-12-28  104 flights
wind 200/8kt   RWY arr 20L / dep 20R
08:12 A CCA4101 A320 20L LANDED
08:35 D CES5841 A320 20R DEPARTING
```

Six columns per row: **time / A or D / callsign / type / runway / status** (A = arrival, D = departure;
status is `LANDED` / `APPROACH` / `SCHED` / `DEPARTED` / `DEPARTING`). 13 rows per page with
`Prev` / `Next`, and the panel opens straight at the page containing "now".

**Where the runway data comes from** — it is real, not invented:

- Runway ends, latitudes and longitudes are read from X-Plane's own `apt.dat`
  (`tools\extract_runways.py` → `data\runways.json`, 14 airports / 41 runways). True heading and length
  are computed from the two end coordinates, so they do not depend on apt.dat's marker columns whose
  meaning has changed between versions. Shuangliu therefore really is 02R/20L and 02L/20R, 3602 m each.
- Which end is in use follows **the live wind**: the end with the largest headwind component
  `cos(wind direction − runway heading)` wins.
- Arrivals and departures are split across parallel runways the way real airports do (segregated ops):
  Capital 36L for landing / 36R for departure, Shuangliu 02R / 02L, Pudong 17L / 17R.
- In calm wind (below 3 kt) the longest runway is used, taking the lower-numbered end (02 rather than 20),
  which is also what real airports default to.

**The callsigns are the same ones parked outside your window**: the timetable is generated directly from
`flight_pools\<ICAO>.json`, so the `CCA4101` you look up is the aircraft you can walk up to. Each pool
entry yields two movements; a gate entry is treated as a turnaround — an arrival, then a departure
45–90 minutes later.

Times are stable for a given flight and date (`crc32(callsign|date|slot)`) and reshuffle on the next day,
so it reads like a real daily timetable while staying fully offline.

To keep a copy: `MyCslTraffic → 导出当前机场时刻表 CSV`, written to
`PythonPlugins\MyCslTraffic\logs\时刻表_ZUUU_2026-12-28.csv` with a UTF-8 BOM so Excel opens it cleanly.

**If the panel will not open**: choosing `面板：打开进离港时刻表` first tries to bring the panel window up; if that
fails (for example PyOpenGL is missing) it automatically falls back to **painting the timetable as text on screen** —
ASCII columns, 13 movements per page, and choosing the same menu item again turns to the next page (the footer shows
`page x/y`). One of the two paths always works, so "the timetable cannot be opened in the sim" should no longer happen.

### 3.4.2 TCAS: feeding these AI aircraft into your traffic instruments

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
| Below 3 000 ft (approach / departure) | down | 0.8 / 0.6 | nav + beacon + landing + strobe |
| Above 3 000 ft (cruise) | up | 0 | nav + beacon + strobe |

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
hard_cut_nm = 20.0          # hard cutoff: anything farther is never selected (0 = no limit)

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
enable = false              # true = aircraft drift slowly along their heading
max_drift_nm = 8.0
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
python tools\precheck_install.py  :: end-to-end precheck of the installed plugin, panel + map labels + cockpit labels included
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
flight-pool editor, offline self-checks.

**Deliberately not included** (to keep it small and stable):

- No networking, no ADS-B, no WorldTraffic data parsing
- No taxi/pushback/go-around state machine — **aircraft are static by default** (slow drift can be enabled)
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
