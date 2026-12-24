# UX P1-e · 启动前半段细分（6.0.202–204，只读；未动行为）

> 2026-12-24 21:16 · 只读测量。清理参数/安全门/动画/首帧update/功能全部未动，无新增线程。
> 最终本地候选 **6.0.204.beta**（6.0.202 imports/状态分段 → 6.0.203 build_ui五区块 → 6.0.204 tip_add细分，全为观测）。没有找到可安全单点优化且保持UI/功能的子段，本轮不造after。

## 1. 6.0.202 启动前半段 n=10 基线
10次原exe重启采集（含首次）；p95=nearest-rank。
| 段 | 中位 | p95 | max |
|---|---:|---:|---:|
| entry→init_start（模块导入+模块级常量/CFG） |121.0|482.0|482.0|
| init_start→runtime_ready（init_runtime/log_open） |50.0|61.0|61.0|
| runtime_ready→tk_ready（互斥/权限/Tk创建） |75.5|328.0|328.0|
| tk_ready→learner_loaded（Learner.load state） |18.0|28.0|28.0|
| learner→efis_loaded（EfisController/efis_state） |1.0|2.0|2.0|
| efis→sniffer_ready |0.5|1.0|1.0|
| sniffer→engine_ready（MemWiseEngine含ERIS等） |1.0|1.0|1.0|
| engine→build_ui_begin |0.0|0.0|0.0|
| **build_ui** |**518.0**|**705.0**|**705.0**|
| ui_built→tray_ready |6.5|24.0|24.0|
| tray→watchdog_spawned |7.0|10.0|10.0|
| watchdog→init_done（剩余初始化） |67.0|181.0|181.0|
| init_done→run_start |0.0|0.0|0.0|
| run→hosts_ready（12个_HostToplevel） |32.0|36.0|36.0|
| hosts→present_begin（0.0；present_begin与hosts同时） |0.0|0.0|0.0|
| present_begin→present_start |188.5|206.0|206.0|
| present_start→present_done |250.5|268.0|268.0|
- 绝对里程碑中位：init_start121、runtime171、tk249、learner266、efis267.5、engine269、ui_built780、tray787、watchdog794、init_done861.5、hosts894.5、present_start1084.5、present_done1343.5(p951958)。一次异常慢启动(init_start482→present_done1958)抬高p95；其余段仍明显以build_ui为大。
- `init_start`121ms减去imports合计中位81ms≈40ms是模块定义/常量初始化；config读入包含在`core_engine_cfg`导入段（CFG在core.engine模块级_load_cfg）。state/efis加载仅约20ms总，不是热点。

## 2. imports 最重 topN（6.0.202 n=10；每项=显式import块增量ms）
| 名 | 中位 | p95 | max |
|---|---:|---:|---:|
| core.engine(含config/CFG、各core基础依赖) |37.4|45.2|45.2|
| stdlib+tkinter(import math…tkinter as tk) |36.5|51.2|51.2|
| tkinter.ttk/font |1.2|1.8|1.8|
| ctypes/wintypes |1.1|1.2|1.2|
| core.update |1.0|6.5|6.5|
| core.cleaner |0.7|0.8|0.8|
| core.backup |0.6|0.9|0.9|
| core.efis |0.4|0.5|0.5|
| core.motion |0.3|0.4|0.4|
| core.sniffer/icon_flat/icon_baked/uxprobe_i18n等 ≤0.2 | | | |
- imports合计（显式块）：中位81.0ms、max106.4ms。**最重两项 core.engine/config 37.4 与 stdlib+tk 36.5，各约imports的45–46%**。
- 各导入行：memwise_gui.py:8 stdlib_tk、10 tkinter_extra、12 ctypes、15-22 core_engine_cfg、24 winapi、25 motion+uxprobe、57 update、58 backup、59-60 learner、61 judger、62 cleaner、63 efis、64 sniffer、65-67 icon、68 i18n、69 backup包、70 config。

## 3. 最大可动段 = build_ui（518ms中位）再细分（6.0.203 n=10）
| 区块（_build_ui内） | mean | 中位 | p95 | max | 占build_ui mean份额 | 行号 |
|---|---:|---:|---:|---:|---:|---|
| **bu_buttons_ms**（7个主按钮+tooltip绑定） |**405.7**|**423.8**|**492.2**|**492.2**|**61.6%** |2583-2649|
| bu_logchart_ms（图表Canvas/占位+Text日志） |179.1|179.2|188.8|188.8|27.2% |2760-2784|
| bu_mem_ms（内存LabelFrame/Canvas/4标签） |35.3|34.3|51.2|51.2|5.4% |2560-2582|
| bu_mode_ms（模式Combo/Game/Rank/模式tips） |29.4|27.9|36.7|36.7|4.5% |2651-2721|
| bu_stats_ms（4个统计标签） |9.6|9.1|12.5|12.5|1.5% |2723-2758|
| 5区块合计 |659.0| | | | | 与build_ui518–705量级一致（含测量/运行差异） |
- 最大可动候选是 **bu_buttons_ms**。6.0.204只读加`tip_add_ms`（`_add_tip`内ToolTip(w,tr(txt))计时，finally不吞异常）测其归因：**14次_add_tip合计0.0ms（最大0.0，四舍五入<0.5ms）**→ ToolTip构造/3绑定与中文tr不是成本；成本在7个ttk.Button的实际Tk控件创建/pack等原生控件构建。
- 6.0.204只执行了1次首呈用于归因（tip_add_ms n14 sum0/max0）；build_ui仍同前，未改行为。

## 4. 最大可动子段：是否值得改？本轮结论=无改，只量
- 想省bu_buttons 405ms只能减少/延迟实际按钮创建（7个主按钮都是首屏功能：优化/守护/停止/排除/设置/学习日志/游戏模式/排行——实际8个）或改原生ttk布局/pack方式；那会改动首屏UI、可操作性或布局，违反“不动功能/视觉/首帧”。`_add_tip`已被证实不是原因。
- 次大bu_logchart179ms含Text日志控件和图表Canvas/占位初始化，亦为首屏功能必需；未测可行单点。
- 因此不改任何行为：**6.0.204仅观测，没有after性能数字**。不改成“优化成功”，不把更早数字当本轮收益。
- 若用户进一步批准：可只对`ttk.Button`创建/pack做更细lap，探索将可选按钮延后到present_done后（改变首屏可操作时点，需明确批准）或换构建方式（需截图回归）；本轮未做。

## 5. 状态/验证
- 本轮3个只增观测版本：6.0.202（imports/状态段）、6.0.203（build_ui五区块）、6.0.204（tip_add）。CHANGELOG累计204；回归6.0.203时1265，6.0.204加断言1266；version_audit OK；直接行为/动画/清理/安全门未改。
- 最终6.0.204 exe=10,507,448 B/sha256 36367DC5…0BCE467；HEAD 5c8c6a5(build)←5bcd061(feat204)←45e24cb(build203)←12ae139(feat203)←325f3d6(build202)←734d4db(feat202)。prev61=6.0.203、prev60=6.0.202、prev59=6.0.201。
- 当前PID22564 6.0.204.beta启动，首报告正常出UX|ev（tip_add_ms等）；无异常。六处记录同步。
- 可选idle CPU/footprint未补：此前6.0.194的4.116%为visible-extreme-active不是idle；本轮未用外部脚本改变窗口/模式。
