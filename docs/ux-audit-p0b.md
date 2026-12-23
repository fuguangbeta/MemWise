# UX P0b · 只读探针落地与新基线（6.0.194）

> 2026-12-24 00:20 · 已实施 P0 只读探针；不改清理/调度/after周期/动画/行为，不新增线程。
> 版本6.0.194.beta：exe 10,501,653 B / sha256 6FCE8E720A4F499330E27725BB821D1929BCDB1ACE8F3E0DE6D3BC171D238877；回归1260；version_audit --strict OK。

## 1. 探针代码（只读）
- 新 `core/uxprobe.py`：内存中 global `_START/_MARKS/_EVENTS`；`mark_once(name)` 首次记相对入口ms、重复false；`record_since(name,t0)` 计 n/last/max/sum；`drain_events_text()` 取并清。无定时器、无线程、无IO。
- `memwise_gui.py` 模块入口（stdlib导入后、core导入前）`_UX_MODULE_T0 = time.perf_counter()`；`_ux_mark`/`_ux_rec`/`_ux_flush_events` 全部try吞异常静默退化；不改变控制流时长阈值。
- 启动里程碑：`__init__` init_start→runtime_ready→tk_ready→engine_ready→ui_built→tray_ready→init_done；`run` run_start→hosts_ready→present_begin→present_start→present_done；首窗由 engine D 写出后 `first_window`。
- 交互：`_present_window`记开始，`_present_start`记present_prepare_ms与wake_to_start_ms，`_present_done`记present_total_ms/wake_to_done_ms并一次性写UX|start；tray队列`left/hotkey`出队或taskbar `_taskbar_present`设wake起点；`_poll_msg_queue`每chart报告窗调用`_ux_flush_events`，至多一行UX|ev。
- `_on_optimize`/`_on_daemon`到首log调用记click_optimize_ms/click_daemon_ms；`_open_settings`到deiconify记settings_open_ms；`_switch_language`到`_hard_rebuild_ui`返回记language_switch_ms；`_draw_chart`实际执行记chart_draw_ms；`_refresh_mem`、`_upd_stats`记refresh_mem_ms/upd_stats_ms。
- 原`_poll_msg_queue`250ms、mem bar300ms、refresh_mem5s、heartbeat50ms、Animator8ms等周期全未改；淡入/入场/逐字打印动画未删未改；无新线程。
- 新增外部只读脚本 `scripts/ux_probe.ps1`：给 `-MainPid -Label -Seconds -IntervalMs -OutFile`；每秒Get-Process取TotalProcessorTime增量/WS/private/threads/handles，自动读当前D的mode但**分组由Label人工指定**（visible-extreme-active/tray-extreme/full等）；不改主进程。

## 2. 日志字段
### 2.1 D 行尾部新字段（旧字段/旧义不变）
- `ui=max_ms/samples` 原义保留。其后追加 `ui25=<本窗心跳 overdue>25ms 的 tick 数>|ui150=<overdue>150ms 的 tick 数>|uiw=<本窗最坏 overdue tick 的墙钟 epoch 秒，3位小数；无采样->-`。
- `core/latency.py` heartbeat 在原有 max/samples 逻辑旁多计 over25/over150；新 `take_fields()` 一次取走并清零，`take_str()`仍可用。实测D首4窗示例：`ui=632/960|ui25=3|ui150=2|uiw=1798042573.144`。
- 注意：ui是单窗max；ui25/150是本窗tick数，不能与前轮“窗口数>25/>150”混作同单位。
### 2.2 一次性启动/首窗诊断
- `[诊断] UX|start|entry=0ms|init_start=…`：首次present_done时一行（含上列阶段到present_done）。
- `[诊断] UX|first_window|at=…ms`：首个D写出后一行。
### 2.3 每报告窗至多一行事件汇总
- `[诊断] UX|ev|<name>=n次数,last=最后一次ms,max=最大ms,sum=合计ms;…`；只列自上次flush出现过的name；每chart消息`_draw_chart`后flush一次，无事件不写。
- name定义：`present_prepare_ms`=_present_window入口→_present_start；`present_total_ms`=_present_window入口→_present_done；`wake_to_start_ms`/`wake_to_done_ms`=tray队列出队（或taskbar恢复）→present_start/present_done；`click_optimize_ms`/`click_daemon_ms`=对应处理入口→首次log反馈提交（daemon含启动自动触发的同入口）；`settings_open_ms`=设置入口→deiconify；`language_switch_ms`=语言切换入口→_hard_rebuild_ui返回；`chart_draw_ms`=实际_draw_chart到_do_draw_chart返回；`refresh_mem_ms`=每次_refresh_mem全程；`upd_stats_ms`=每次_upd_stats。
- 这些都是**提交/返回时刻**，不等于像素已上屏；像素首帧待后续外测。

## 3. 6.0.194 新基线（启动后首4窗，00:15:37启动，PID17840）
### 3.1 启动里程碑（已实测，单调ms）
`entry=0 → init_start=114 → runtime_ready=164 → tk_ready=255 → engine_ready=276 → ui_built=927 → tray_ready=946 → init_done=1117 → run_start=1117 → hosts_ready=1140 → present_begin=1140 → present_start=1320 → present_done=1562`；`first_window at=61837ms`。
- 解读：到ui_built927ms、到present_done1562ms、首窗61.837s（约60s固定报告间隔）。入口是stdlib导入后/core导入前，不是OS进程创建；不包含PyInstaller bootloader。
- 对比P0粗数：P0只有日志墙钟（启动→管理员日志1022ms、→首周期61.689s），没有present_done；现已补上实际1.562s到淡入完成。两次是不同运行/负载，不能当提速。
### 3.2 D ui + 新计数（4窗，截至00:19:57）
| 窗 | ui=max/samples | ui25 tick数 | ui150 tick数 | uiw最坏时刻(墙钟) |
|---|---:|---:|---:|---|
| 1 | 632/960 | 3 | 2 | 00:16:13.144 |
| 2 | 88/970 | 1 | 0 | 00:16:39.337 |
| 3 | 158/969 | 5 | 1 | 00:18:06.856 |
| 4 | 16/974 | 0 | 0 | 00:19:18.684 |
- 4/4 closed=1/pending=-，无异常。**旧口径窗级粗数**（由ui max整数判）：median123ms、mean223.5、max632；窗口>25=3/4、>150=2/4；**新逐tick计数**合计 ui25=9、ui150=3。
- 对比P0（6.0.193 17窗）：median23/mean160.5/max1812、窗口>25=7/17、>150=3/17（去首窗16窗median22.5/mean57.2/max176）。新仅4窗且首窗启动暂态，差异不能归因探针；探针不改周期/动画，旧D字段和数值正常保留。
### 3.3 交互/刷新事件首4报告窗汇总
- 启动首窗：`present_prepare_ms=180.3`、`present_total_ms=422.2`、`refresh_mem_ms n15 last1.2 max24.7 sum53`、`upd_stats_ms n1 last0.2`、`chart_draw_ms n3 max41.9 sum42`、`click_daemon_ms n1 last1.3`（自动守护启动同入口；不是点击样本）。
- 第2报告窗：`refresh_mem_ms n12 last1.4 max12.8 sum42`、`chart_draw_ms n1 last3.0`。
- 第3报告窗含一次tray唤醒：`wake_to_start_ms=188.8`、`wake_to_done_ms=440.8`、`present_prepare_ms=188.8`、`present_total_ms=440.8`；同窗`refresh_mem n13 max8.3`、`chart_draw n2 max1.8`、`upd_stats1.1`。这是实测一次“队列出队→淡入完成”约441ms（含220ms淡入与present前处理）。
- 第4窗：`refresh_mem n12 max8.7`、`chart_draw n1=4.8`。
- **尚无样本**：`settings_open_ms`、`language_switch_ms`、`click_optimize_ms`。这些探针已接线（回归有静态断言），需用户实际打开设置/切语言/点优化后才出现；不得编造基线。无资料其它事件name不显示。
### 3.4 外部只读采样（scripts/ux_probe.ps1，6.0.194，标签 visible-extreme-active）
- PID17840，20 samples/1s（00:17前后，extreme活跃/窗口可见）：avg CPU **4.116%单核等价**（max16.878%单核；32核整机平均约0.129%）、avg WS **11.0MB**、avg private **32.06MB**、last threads23、handles362。
- 首样本 WS7.55MB→均值11.0MB，波动；这是20s平均不是泄漏结论。
- 对比P0粗数（6.0.193五分钟点测）：CPU3.1–4.4%单核、WS9.0–10.9MB、private33.8MB、threads20–21、handles371–372；数量级接近。仅一次活跃extreme样本；**不是idle，不是同相位A/B，不能证明探针零开销或能耗改善**。
- **tray-extreme / full / idle-visible / idle-hidden 尚无采样**；脚本按Label分组等用户/后续窗口采集。当前主要采集在可见-extreme。未为采样改变窗口状态或模式。

## 4. 验证与边界
- 回归：**1260 全绿**（1257+3：latency行为、uxprobe聚合、接线静态）；version_audit --strict OK。
- 实际启动日志已出现`UX|start`、`UX|first_window`、多行`UX|ev`；实际D末字段可以是`ui25/ui150/uiw`，旧`ui=`仍能按旧脚本解析（split by | ignores appended）。
- 本轮只加观测，不改清理参数/安全门/full冻结/extreme已回退现场；不动动画；不新增线程；失败静默。不是体验提升的证明。
- 下一步：P1启动/唤起优化前先收集自然样本（设置/语言/点击事件）；结合本基线挑H1/H2等热点，每项先量再改、无改善回退。



## 7. 6.0.195 后续更正：wake_to_start 的口径
- 6.0.194的 wake_to_start_ms 对托盘队列从出队起算（任务栏从入口起算），不含轮询等待；它约等于 present_prepare_ms。P0b中“188.8≈250ms轮询”的H1推断不成立。
- 6.0.195（只读队列时间戳）起：托盘唤醒 tray_queue_wait_ms=入队→出队，且 wake_to_start/done起点改为enqueue；任务栏仍从入口。真队列等待旧250ms版本 n10 mean69.9ms/max102.3ms。H1 after(0)试验在6.0.196触发BEX64崩溃，已6.0.197回退；详见 docs/ux-audit-p1.md。
