# UX 收尾审计 · P0 度量与路径基线（6.0.193）

> 2026-12-23 深夜 · 只读审计，未改代码/参数/功能。基线 exe 6.0.193.beta（sha256 8A5E5EF9…2EB1B1，HEAD 281ce4f docs UX计划），进程 PID24832，S|extreme。
> 规范已读：docs/ux-audit-plan.md、workstate、docs/adaptive-design.md、animation-spec、design-invariants、tooltip-and-i18n、project-overview。
> 结论先行：已有唯一 UI 反馈仪表是每窗 Tk 心跳最大迟到 `D|ui=max_ms/samples`。冷启动、wake→visible、click→feedback、单次重绘、idle CPU、footprint 都没有统一可复算基线。下面先固定可复算的数字，其余只作待量热点，不据此改代码。

## 1. 6.0.193 baseline（写文档时快照）
### 1.1 从 data/memwise.log 直接算
数据段：`[2026-12-23 23:38:13.276][启动] MemWise v6.0.193.beta 启动 · PID 24832` 之后。当前日志仍增长，下面的 ui 统计固定为写文档时前 **17 个 D 窗**。

| 启动里程碑（同一次启动） | 日志墙钟 | 距启动 | 说明 |
|---|---:|---:|---|
| 进程 StartTime（OS，PS 点测） | 23:38:12.992 | −284ms | 仅此一次外部点测，日志无此字段 |
| [启动] v6.0.193 PID24832 | 23:38:13.276 | 0 | 已有首条时间锚 |
| [诊断] 主图标自检 | 23:38:14.227 | 951ms | 仅日志出现时刻 |
| [界面] …管理员权限✓ | 23:38:14.298 | 1022ms | 是 init 内日志，不等于可交互 |
| [界面] 守护模式启动 | 23:38:14.508 | 1232ms | 同上 |
| [诊断] filecache 无效 | 23:38:15.600 | 2324ms | 首次后台/系统检测日志 |
| 首 T1 / 首个 [周期] | 23:39:14 / 23:39:14.965 | ~60.72s / 61.689s | 含配置的 60s 报告间隔，不是冷启动耗时 |

- 第一窗 `dur=60.4`（后续多窗 dur=60）；首窗 ui **1812ms/949 samples**，是启动暂态混入的异常首窗；不能把首窗当稳态。
- **D ui 基线（17窗）**：`[1812,98,16,22,22,18,23,31,17,19,25,169,139,20,99,176,22]`；中位 **23ms**、mean **160.5**、max **1812**；`>25ms` **7/17**、`>150ms` **3/17**；samples 949–976。
- **去掉首窗的稳态16窗**：中位 **22.5ms**、mean **57.2**、max **176**；`>25` 6/16、`>150` 2/16。
- 17/17 `closed=1/pending=-`（窗口正常闭合）；写文档时无新的崩溃日志/异常堆栈。
- 17窗 ui 是窗口级最大值（每窗只保留一个max），不是逐tick直方图；>25/>150是窗口计数，不能还原单窗内分布。

### 1.2 现有但只有一次性 PS 点测（非日志、非 idle 基线）
- 主进程 PID24832，5秒 TotalProcessorTime 采样两次：156.25ms / 5s = **3.1% 单核等价 ≈0.098% 32核整机**；另一较早点测218.75ms / 5s ≈0.137%整机（≈4.4%单核）。两次都处于 extreme 活跃运行，**不是 idle CPU 基线**。
- WorkingSet64 点测：9.0–10.9MB；PrivateMemorySize64 33.8MB；Threads20–21；Handles371–372。只量主进程，未算watchdog/辅助进程；相同负载才可比，不能当常驻基线承诺。
- 进程创建→首条启动日志：约284ms（仅一次OS点测，包含解释器/PyInstaller bootloader/导入的前段，不能拆出各阶段）。

## 2. 现有仪表 vs 缺口
| 能力 | 现有实现 | 口径/局限 |
|---|---|---|
| UI 心跳 | `core/latency.py:15-45` heartbeat，`memwise_gui.py:6715-6725`每50ms排 `after(50)`，`core/engine.py:2515-2516`每窗 `take_str()` | overdue=max(实际间隔−50ms,0)；只留本窗max/samples后清零，不归因、不分事件 |
| 窗口周期/结束 | D行 `dur`、T1 epoch、`[周期]`时间 | 能看到60s窗口边界，不能证明界面在何时可交互 |
| 冷启动到可交互 | **缺** | 只有日志出现时刻；`[界面]…✓`是init内写日志，不是首帧/可交互 |
| 托盘/任务栏→可见 | **缺** | `_show_window`/`_present_window`无起止探针 |
| 操作→反馈 | **缺** | hover/tooltip/按钮/语言切换/设置打开无耗时 |
| 图表/列表/设置重绘 | **缺** | 只有同步代码；无单次 elapsed |
| idle CPU | **缺** | 现有D只有 ui，CPU不是内存守护成本；PS点测在extreme活跃态 |
| footprint | **缺** | 日志无WS/private/threads/handles；仅一次性点测 |
| 逐tick分布 | **缺** | D ui只有单窗max/samples；无法算分位/事件对应 |

## 3. UX 路径表（代码入口/触发/耗时来源/当前可测）
| ID | 路径 | 代码入口（当前memwise_gui.py） | 触发/时点 | 耗时来源 | 现在有无可测数 |
|---|---|---|---|---|---|
| U1 | 冷启动初始化 | 入口6730-6742；MemWiseGUI.__init__ 1423-1698；run 6693-6728 | 双击→解释器/导入→init→mainloop | import/ctor：Tk、Learner.load(1546)、EfisController(1555)、_build_ui(1614)、钩子1615-16、_refresh_mem1618、托盘1620、watchdog spawn1657、12×_HostToplevel(6700) | 只有日志里程碑1.232s到守护、进程StartTime点测；无导入/init分段、无首帧 |
| U2 | 首窗/首图表 | 引擎报告tick→chart消息→_poll_msg_queue 5389-5400；_draw_chart 6020→_do_draw_chart6053-6295 | 启动后首个60s窗口闭合；启动后约61.7s见首个[周期] | D窗口60s固有等待；首窗ui1812包含启动暂态；后有图表绘制 | 可算首个周期墙钟；不可拆首帧/首图表；首窗ui仅整体max |
| U3 | 主界面构建 | _build_ui 2434-2658；_add_tip 2414；_hook_button_hover 685-773；_hook_combobox_ux776-803 | init里root withdraw期间同步构控件/ToolTip对象/hover样式 | 225行构建代码、递归walk子控件、逐按钮ttk.Style名、几十个ToolTip绑定 | 无单独耗时；只能由启动总时点反推 |
| U4 | 启动呈现/淡入 | _present_window2120-2195→after16 _present_start2197→_anim_chart_intro5769→_fade_root_in6672-6688→_present_done2335；run6705 | 非minimized启动/托盘显示 | 同步_prepare_log(2151)/_draw_chart(prepare_only)(2175)/update_idletasks×3/root.update；220ms淡入+500ms图表入场（不可删） | 无可视时刻探针；总时长不可从日志算 |
| U5 | 托盘左键/热键→显示 | tray队列 _poll_msg_queue5365-5374；_on_tray_left_click1882；_on_hotkey2346；_show_window1945；_taskbar_present1992 | tray单击/热键（wndproc只入队）→250ms(下载100ms)轮询→_show_window | 最多近250ms队列等待；_last_present_ts 300ms去抖(1957)；重入present时会同步refresh/log/chart | 无；队列周期可从代码推，不能算真实可见延迟 |
| U6 | 任务栏最小化→恢复 | _on_root_unmap2029→_arm_taskbar_hidden2040；_on_root_map1964→_taskbar_present1992；_on_root_focusin2053；guard2062-2089；_repaint_after_restore2003 | 用户从任务栏恢复/焦点回窗 | 原生Map/FocusIn事件、alpha隐藏、_present_window重绘、fallback200ms guard、repaint| 无；只有保护机制阈值（2s自愈/guard200ms） |
| U7 | 清理模式/操作切换 | mode_var trace _on_mode_change2548-2573；_sync_ops_widgets2570/5423；_sync_passes_widget2574/5541；_force_extreme_game_off2568 | 下拉选择/勾选操作/游戏开关 | 写CFG+_save_cfg同步落盘2566；UI sync；真正清理下窗口生效 | 无；可用操作前后 timestamp 测；未发现主窗Notebook标签页 |
| U8 | 语言/标签重建 | _switch_language3400-3451→_hard_rebuild_ui3308-3365；_build_ui/_rerender_log/_draw_chart/_refresh_mem | 设置里语言选择 | 销毁/重建整棵UI、重渲染日志、重绘、220ms fade；仅用户切换时 | 无；仅代码推断可能ms级 |
| U9 | 按钮hover | _hook_button_hover685-773 | Enter/Leave每按钮 | 每按钮独立ttk.Style，140ms视觉，内部8ms after；每帧style.configure | 无逐事件；仅知道动画时长 |
| U10 | ToolTip | ToolTip class1238-1375；_add_tip2414/_add_tip_row2417；_chart_show_tip6297/_on_motion6388 | Enter后delay400ms→_show；Leave→_hide；图表Motion换列 | each show new Toplevel+Label、update_idletasks量bbox；120ms淡入/90ms淡出8ms步；每列缓存文本/底框复用 | 无hover→可见时延；有延迟参数与动画时长 |
| U11 | 图表刷新/hover | chart消息5389→_draw_chart6020/_do_draw_chart6053；intro5769/update5888；motion6388-6407 | 每报告窗chart事件；恢复时强制intro | 243行绘图：chart_snapshot、find_all、数据可见最多约58柱(1060窗宽/pw约1000÷17)、大量create_item/coords/itemconfig；motion同位跳过，换列复用两item | 无单次绘图耗时；D ui可在窗口粒度看到最坏阻塞，不能定位 |
| U12 | 滚动 | 设置canvas `<Enter>/<Leave>` bind_all wheel2771-2783→yview_scroll；图表motion6388；主日志Native Text+Scrollbar | 鼠标滚轮/移动 | 设置每事件Tk滚动；chart每motion仅列变时更新；无自定义主日志每行轮询 | 无；推测设置滚轮轻量 |
| U13 | 设置框打开 | _open_settings2749-3286（538行）；_host_win2721；_focus_dialog2704 | 点设置/单例复用 | 同步构建12个栏目/大量控件+ToolTip，scroll canvas包一整页；隐藏构建→呈现 | 无打开→可见时延；代码推断最大单次UI构建热点 |
| U14 | 进程排行/学习日志/排除窗口 | _show_process_rank4028-4251；_show_learn_log3851-3930；_edit_exclusion_list3790-3849 | 点按钮 | 排行每次构建Treeview；10s刷新_rank的_refresh4153；守护时读共享快照，非守护需sniffer.snapshot | 无；排行开窗+刷新是次级候选 |

注：动画保护见design-invariants §三：显式 `ui_animation` 关闭/系统减少动画才0ms；无A/B不得删动画。上表“可优化”仅指同等可见/保护语义下的实现开销，不是删动画。

## 4. P1–P5 候选热点（读代码推测，全部待量）
| 阶段 | ID | 候选热点 | 代码依据与假设 | 先量什么/成功标准（未预注册） |
|---|---|---|---|---|
| P1 | H1 | 托盘/热键响应被250ms轮询节拍封顶 | `_poll_msg_queue`5361-62轮询250ms，tray事件只入队(5367)，_show_window后才present；若实测唤醒主要延迟在队列等待，可考虑wndproc→独立即时唤醒但不得新线程 | 测 tray消息入队时刻→dispatch→_present_start→_present_done；对比50/250ms轮询；目标wake→首帧下降且不休眠/不丢事件 |
| P1 | H2 | 呈现前同步重活 | _present_window内_prepare_log/_draw_chart(force,prepare_only)/多次update_idletasks/root.update；启动和每次托盘恢复都走；H1/H2分开 | 埋present各段perf：prepare_log、draw_prepare、update三个、_present_start→done；若draw_prepare占大头再谈缓存/分帧；不得删淡入 |
| P1 | H3 | 冷启动import/init/12host构建 | 6730入口→__init__至`[界面]`1.022s，进程→首条日志0.284s；`_build_ui`225行；run6700创建12host；无阶段数字 | 模块入口/导入后/构造函数/Tk生成/首帧标记；目标冷启动→可交互下降；仅量不改；现状日志不足以排优 |
| P1 | H4 | `run`先创建12个host Toplevel + watchdog spawn 同步 | 6693-6705全创建host后再present；1657/1666 watchdog；步态不可见 | 用H3时间戳拆host创建 vs present vs watchdog spawn；若显著再评估延后（不可降功能） |
| P2 | H5 | 图表重绘全量重建 | _do_draw_chart243行，每chart事件全量create；最多约58柱；intro/update链 | 每次draw耗时直方图 + 与D ui峰值窗对照；若是主因做差量/缓存（保持外观与动画） |
| P2 | H6 | 高频定时器/日志打字链 | `_tick_mem_bar`每300ms+Animator8ms；heartbeat50ms；_poll_msg_queue250ms；typewriter8ms最多6chars；_refresh_mem5s；`_refresh_mem`内部get_memory_status | 正常空闲但可见/隐藏两态CPU profile+回调耗时；目标idle CPU下降；计时器不可破坏动画/心跳 |
| P2 | H7 | 语言切换重建全部UI | _switch_language→_hard_rebuild_ui重建根控件/日志/图表/220ms fade | 点击→可操作耗时；若>100ms再考虑局部化，但语言要即时/翻译正确 |
| P3 | H8 | hover每帧Style.configure/大量after链 | _hook_button_hover:每个button独立style、140ms、每帧ttk.Style.configure；悬停扫过多个按钮可能叠加 | 记录hover事件数→每帧耗时；可改缓存样式/合并帧但颜色时值观感须相同；先量 |
| P3 | H9 | ToolTip每次Toplevel+update_idletasks | ToolTip._show每次new top/label量宽高；400ms delay、120ms淡入；图表tooltip复用item | hover→可见时延/主循环阻塞；目标不加延迟、不闪、保持单例；不得改稿 |
| P3 | H10 | 设置框同步构建538行 | _open_settings每次open全量创建12栏所有控件/提示后deiconify | 点击→可交互总时/首次idle；若明显→惰性构建/合并布局；必须保持控件语义、提示逐条 |
| P3 | H11 | 排行旁路 | _show_process_rank打开构建+首刷新、_refresh每10s对Treeview逐行item/diff排序 | 打开→首行时间、刷新CPU；只能守护用共享快照不可慢；非核心先低优先级 |
| P3 | H12 | 滚动/motion | 设置canvas每次wheel yview_scroll；chart motion samecol skip/reuses items | 用event trace测1s滚动时间；若无掉帧暂不动 |
| P4 | H13 | idle CPU/能耗/内存 | 目前仅PS一次点测；无日志历史；后台守护仍跑1s TargetController/300ms mem bar/5s refresh/250ms poll等 | 先建外部只读采样（1s×60s）→分idle可见/隐藏/extreme/full；目标有稳定基线再改；不得影响清理准确性/心跳 |
| P4 | H14 | footprint | 当前主进程WS9–10.9MB/private33.8MB点测；无历史 | 定时GetProcessMemoryInfo（含私有/WS/线程/句柄）对比；先确认无泄漏再谈减重 |
| P5 | H15 | 低风险一致性/焦点/DPI/动效 | 该领域现有动画规范为不变量；UI文本/字号/DPI无bug证据 | 仅在P1-P4量完且用户同意后逐项截图；现在不改 |

## 5. 只读探针提案（本轮不加；经批准后再做）
1. **启动阶段探针**：模块入口记录 `perf_counter`，在 `__init__`（init_runtime后/load state后/`_build_ui`后/首`update`后）、`run`（host创建后/mainloop前）、`_present_done`、首T1各打一条 `UX|start|stage|ms`（或等价值内存累计，仅在诊断日志开关开时写）。不改时序，不改显示。验收：冷启动→`_present_done`/可交互与分段占比；需要从日志能复算出三段。
2. **交互探针**：在 `_show_window`入口/tray队列出队、`_present_start`、`_present_done`、`_open_settings`入口/deiconify后、`_switch_language`入口/after重建、`_do_draw_chart`首尾、`_refresh_mem`首尾记录 perf耗时；只写计数器/日志不改调度和返回值。`click→first feedback`用事件handler入口到`after_idle`(或首次可见文本插入)测；不要用同步`update`人为缩短。
3. **UI心跳细化**：保留现D ui不改变列；探针可在内存里另记每窗被扣>25/>150的tick数/最坏起止时刻（不替换max），以便归因；先读不改，待批准才新增日志字段。
4. **idle CPU/footprint探针**：优先外部只读（PowerShell/C#采样GetProcessTimes、WorkingSet64、PrivateMemorySize64、Threads/Handles），1s×60s，分 `窗口可见空闲 / 托盘隐藏 / extreme 活跃 / full`。主进程与watchdog/辅助分开汇总；不写状态、不改行为。当前点测只能作边界参考。
5. **first-frame/wake颜色**：获准时可在present入口设置 `perf_counter`+`after_idle`时间戳并截图（外部），区分“已排程”和“已绘制”；不要新线程。

## 6. 本轮边界与下一步
- 本轮只读，不改代码/参数、不改动画、不删除功能；没有把“代码干净”说成体验提升。
- 已知基线锚：17窗 ui median23ms/mean160.5/max1812（含启动首窗）；稳态16窗median22.5/mean57.2/max176；首窗启动暂态须单列。首次周期61.689s主要是60s报告间隔，不代表启动慢。
- 待批准后才加探针。批准后按P1先量H1/H2（唤醒→可见拆段），P2量H5/H6；每改一处须复测、回归1257、外观保护、无改善回退。
- 无关清理参数的full冻结/extreme回退现场不碰。
