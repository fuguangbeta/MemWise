# MemWise 日志编码规范（T1 / C / B / O / S / R / L / P）

> 适用版本：**6.0.248**（6.0 系列累计 248 条；当前本地构建 6.0.248.beta，尚未发布；上一正式版仍为 Releases 最新版本）。

> 高频周期日志采用位置编码：首字段标识类型，字段顺序固定；T1/C/B/O/R/L/P 行不带 `[时间][类别]` 前缀（raw 写出），时间由 T1 的 epoch 提供；`[启动]` 的 S 行带常规前缀。低频 `[启动]`/`[界面]`/`[异常]`/`[配置]` 保留可读文本。
>
> **6.0.248 起**：`interval` 是最早播报时刻；守护循环等 `_manual_lanes_idle()` 确认在途工作收齐后才报告并换窗。图表与摘要按已结算正常轮输出，不展示 pending、待定或未闭合。内部 T1/C 的 pending 字段保留为学习资格与排障用稳定诊断码。

## 报告时点、学习资格与诊断

- 报告到点：`interval`（默认 60 秒，10 到 3600 秒）为最早播报时刻。到点后若 `_manual_lanes_idle()` 为 False（lane 或 main/base/emergency/target 在途），只等待，不报告、不换窗、不追加 gap；收齐后才写本轮 T1/C/B/O 与图表并启动下一轮。
- 窗口账本按完成时间归属：`proc`（进程主轮/gap 轮/快速重清）、`reclaim`（Reclaim 目标与基础）、`mem`（Memory 目标与基础）、`emergency` 计入；守护运行中的手动进程轮释放归 `proc`，其系统事务归 `manual`；这些均计入释放量；`io`（volume/filecache）与 `combine` 是辅助 lane，不计入 `cycle_freed`，只进入 O 行与 `netMB`。手动结束后不重启窗口、不重置 `_prev_stats`。
- T1/C/B/O 每个报告窗口各写一行；文件日志开启时恒写，关闭时由 `_log_write` 自行门控不落盘。
- `_pending_flags()` / `_is_closed()` 现为学习资格与诊断口径：除在途 main/base/target/io/comb/reclaim/mem/proc 外，还包括 game、emergency、deferred、fault、manual 等终态；它不再等同“报告不完整”。生产路径由 `_manual_lanes_idle()` 保证实际在途完成后才报告。模式/操作变更不计 pending：本窗按旧设置完成，下一窗口起生效。
- T1 末列 `pending` 为 `-` 表示无诊断标记；否则为逗号分隔的学习资格/诊断标记（不参与用户播报）：
  `main`（进程主轮）、`base`（基础覆盖）、`game`（窗口内检测到游戏）、`emergency`、`deferred`（主轮因预算截断）、`fault`（lane 异常或结果缺失）、`manual`（手动优化在途）、`target`（目标事务提交或回调在途；覆盖 lane 完成到回调之间的竞态）、`io`、`comb`、`reclaim`、`mem`、`proc`（process lane 仍在途，含主轮/gap 轮提交窗口）。
- ERIS/EFIS 只学习无 pending 异常且非游戏的窗口。报告时，非游戏终态不学习轮仍会计算仅供展示的 ERIS 结果：`update_state=False`，随后恢复全部 ERIS 可变状态，不更新平滑、校准、前值或趋势。游戏窗口效率为 None，固定显示「释放 {释放量}／效率 无／游戏模式不计算」。

## T1（每报告窗口一行，26 列）

T1|epoch|mode|G|mem%|availMB|dur|trim|fail|probe_ok/probe_total|cycle_freed|agg|L3|deepen_cnt|deepen_MB|ws_global_rounds|trim_rounds|avg_pass|CPU桶|S快照|B抑制|M段|K原因|P参数|F前台|pending

- epoch：Unix 秒。
- G：`-` 普通窗口 / `G` 窗口内检测到游戏。
- mem%/availMB：报告时刻的占用百分比与可用内存（MB，1 位小数）。
- dur：窗口时长（秒，1 位小数）。
- trim：成功清理的进程数；fail：失败反馈数。
- probe_ok/probe_total：试探合格数 / 试探总数（含缺页超预算与未完成）。
- cycle_freed：本轮计入通道的释放量（MB，1 位小数；`proc` + `reclaim` + `mem` + `emergency` + `manual` 合计（手动进程轮在 proc，手动系统事务在 manual））；与 C 的 netMB（周期末可用内存减周期初可用）口径不同。
- agg：窗口内压力强度峰值与当前值取大（2 位小数）。
- L3：深度聚合执行次数；deepen_cnt：深清进程数；deepen_MB：深清额外释放（MB，1 位小数）。
- ws_global_rounds：本窗口计入账本的全局工作集回收轮数（来自 Reclaim 目标事务）。
- trim_rounds：进程实际执行轮数累加；avg_pass：`trim_rounds / trim`（无成功清理时为 0）。
- CPU桶：`候选总数/CPU门拒绝数/7 个桶`；7 桶边界为 `<3, 3-6, 6-8, 8-12, 12-16, 16-25, >=25`（%）。
- S快照：`快照数/dt中位/dt最大/进程数`（dt 单位秒）；本窗口无快照时为 `S:0`。
- B抑制：`稳态抑制/回弹后退/WS未填满` 三项，每项为 `回涨样本/拦截样本`（回涨 ≥60% 计为回涨样本），逗号分隔。
- M段：normal/deep 恒为 `-`；full/extreme 为 `G<全局轮数>/<全局释放MB>`，并按例外追加：`_c<combine页数>`（有合并产出）、`_f<硬缺页次数>`（>0）、`_r<回弹候选>h<回弹命中>`（有候选）。例：`G3/554.0_c3462_f1695_r40h12`。
- K原因：本轮拦截原因 `code:count`，最多 5 项；无拦截时为空。
- P参数：`target_usage/紧急阈值/cpu_gate/io_gate`（target 由模式策略给值，其余取自当前 EFIS 参数与配置）。
- F前台：`F:<前台进程名>/<未变秒数>`；进程名截断 12 字符；无前台时进程名为 `-`（如 `F:-/123`），仅在取值异常时写 `F:-/-`。
- pending：`-` 表示闭合；否则为未完成标记列表（见上节）。T1 不设单独的 closed 字段，`pending=-` 即闭合。

## C（清理与效率一行，18 列）

C|cycle_freed|netMB|sys|trim|probe_ok/probe_total|avg_pass|ops(5)|top|reasons|mem%|availGB|eff|scores|raws|valid|K|calib_n

- cycle_freed：与 T1 第 11 列同源（MB；T1 保留 1 位小数，C 取整）。
- netMB：周期末可用内存减周期初（MB，1 位小数，负值记 0）。
- sys：五类系统操作计数之和（standby、modified、filecache、volume、registry）。
- trim：成功清理的进程数；probe_ok/probe_total：试探合格/总数；avg_pass：平均执行轮数。
- ops(5)：`standby,modified,filecache,volume,registry` 五类操作的本轮计数（不含全局与壳层）。
- top：释放最多的进程，最多 3 个，`进程名[:10]:释放MB`。
- reasons：拦截原因 `code:count`，最多 8 项；无记录为 `-`。
- mem%/availGB：报告时刻的占用百分比与可用内存（GB，1 位小数）。
- eff/scores/raws/valid/K/calib_n：ERIS 总分、五维分、平滑后的五维原始值、有效维下标、K、当前模式累计有效轮数。
  - 闭合窗口：`eff` 为百分比（整数），`scores` 为五个整数，`raws` 为五个 `-` 或数值（4 位有效数字），`valid` 为维度下标列表，`K` 为整数，`calib_n` 为该模式累计有效轮数。
  - 无学习资格窗口（pending 异常终态或游戏）：C 行 `eff=0`、`K=0`；`scores`/`raws`/`valid`/`calib_n` 均为 `-`，与图表是否展示无副作用临时效率无关。

## B（每报告窗口一行，10 列）

B|mode|target|avg%|min%|max%|over_ticks/total_ticks|global_rounds/shell_rounds|guard_skips|controller_cpu_s

- 由 1 秒压力控制器采样、报告时取窗并清零；窗口与 T1/C 对齐。
- target：本窗口有效目标（模式固定目标；normal 50 / deep 40 / full 30 / extreme 20）；avg/min/max：窗口内占用均值/最小/最大。
- over_ticks：占用 `> target` 的 tick 数；total_ticks：窗口采样 tick 数。
- global_rounds：本窗口 Reclaim 目标事务的全局清除轮数；shell_rounds：deep 目标壳层与 Reclaim 全局失败回退壳层的轮数。
- guard_skips：因游戏、手动优化或鼠标拖拽而跳过目标触发的 tick 数。
- controller_cpu_s：控制器本窗口占用 CPU 秒数（2 位小数）。

## O（系统操作一行，全模式）

O|source.op:count,totalMB,lastMB,timeS,success[,preMB][,pages,ms]|...

- 每个报告窗口一行；无操作记录时为 `O|-`。
- `source`：`mem`（Memory 目标/基础）、`reclaim`（Reclaim 目标/基础）、`io`（辅助 IO）、`combine`（页合并）、`emergency`（紧急清理）。
- `op`：`self`、`modified`、`standby`、`standby_low`、`registry`、`global`、`shell`、`volume`、`filecache`；combine 记录统一写作 `cb`（即 `combine.cb`）。
- 字段：`count` 调用次数；`totalMB` 合计释放（MB，1 位小数）；`lastMB` 末次释放；`timeS` 合计耗时（秒，2 位小数）；`success` 成功计数（失败记 0；shell 无异常记 1；filecache 因缓存 ≤32MB 未执行钳制（no-op）记 0）。
- 可选字段：除 `shell` 与 `combine.cb` 外，记录在 `success` 之后追加 `preMB`（1 位小数；`filecache` 为执行前系统缓存 MB，其余为执行前可用内存 MB）；`combine.cb` 在 `success` 之后追加 `pages,ms`（合并页数、耗时毫秒），其 totalMB/lastMB 为 0.0。
- 全局清除与壳层清理计入 O 行（`reclaim.global`、`reclaim.shell`、`mem.shell`）；IO 与 Combine 记录同样入 O，但不计入 T1/C 的 `cycle_freed`。
- 按 `(source, op)` 排序。例：`O|mem.modified:1,320.5,320.5,0.08,1,7550.0|mem.self:1,12.3,12.3,0.01,1,8421.0|reclaim.global:1,554.0,554.0,0.42,1,8100.0|reclaim.shell:1,120.0,120.0,0.31,1`。

## S（启动设置一行）

S|mode|interval|gap|em|passes|ops|log|lang|never|game

- 文件日志打开时写入，带 `[时间][启动]` 前缀；字段依次为清理模式、报告周期、gap 秒数、紧急阈值、清理深度、操作列表（逗号分隔，空为 `(空)`）、日志开关、语言、排除名单条数、游戏进程条数。
- 高频 `[界面]` 组不落盘；关键状态由 T1/C/B/O 覆盖，GUI 完整显示。

## R / L / P（辅助诊断行，raw）

- `R|hot|refillMB|last_freeMB`：回涨状态翻转时写出；`hot` 为 1/0，`refillMB` 为回涨量（MB），`last_freeMB` 为上轮进程释放量（MB）。
- `L|profiles|anchors|fallback|supp|mode|warm/calib|params|dwell_skip|freeze|prio_set|prio_restored|prio_fail|gap_rounds|fast_trims|target_tx|target_low`：约每 120 秒写出；**共 17 列（L + 16 值）**：前 9 个状态量 = 画像数、锚点数、回弹条目数、抑制计数、模式、ERIS 预热/标定状态、当前 EFIS 参数（含 target/kalman 只读 facade）、停留跳过次数、冲突冻结次数；后 7 个累计诊断计数 = MemoryPriority 设置成功/恢复成功/设置失败次数、gap 进程轮提交数、fast retrim 成功次数、目标事务提交数、目标事务低产事件数（按模式策略：normal/deep/full 含“完成后仍高于目标+1”的结果低产；extreme 只含释放不足）。`prio_fail` 用于区分“无候选”与“设置被拒”。不改 T1/C/B/O 主格式。
- `P|probe_total|ok|pf_over|incomplete`：约每 120 秒写出；试探总数、合格数、缺页超预算数、未完成数。

## 原因记号

`_reason_code()` 把中文原因归一为短码；基础码共 23 个，另有 `ws`、`pre_*` 前缀族与 `cool<剩余秒>s` 动态冷却后缀：

- `core` 系统核心进程；`dir` 系统目录进程（概率不足）；`small` 工作集太小；`fg` 刚切走；`fgw` 前台窗口/转前台；`cool` 失败冷却（`cool17s` 表示剩余 17 秒）；`io` IO 活跃；`low` 价值不足；`rb` 回涨不足（收益闸）。
- `game` 游戏进程保护/游戏启动；`self` 程序自身；`black` 用户黑名单；`cap` 已设硬上限；`cpu` CPU 活跃；`act` 活动确认中；`anchor` 稳态抑制；`rebound` 回弹后退；`timeout` 超时；`api` API 失败；`gone` 进程已退出·内存随之释放；`err` 复检异常；`anchor_err` / `rebound_err` 锚点/回弹判定异常。
- `ws` 工作集基线未填满（`WS未填满(...)`）；`pre_*` 执行前复检原因（如 `pre_cpu`、`pre_io`、`pre_ws`、`pre_fgw`、`pre_game`、`pre_err`）。

K/C 的 reasons 均使用上述短码（C 最多 8 项，T1 最多 5 项）。


## D 行（2026-12-19 · 6.0.168 起 · 四模式每窗诊断）

- `D|mode=…|closed=…|pending=…|pct=…|avail=…|agg=…|dur=…|b=均/最低/最高|over=超目标tick/总tick|target=…|freed=…|net=…|src=源:MB,…|l2=…|fail=…|probe=成功/总数|rounds=…|l3=…|deepen=…|rb=候选/命中|sweep=候选/选中/尝试/命中/释放MB|block=fg…,cpu…,io…,act…,done…,core…,cap…,sm…|skip=…|ops=standby,modified,filecache,volume,registry|sys=global/shell/combine|low=…|cd=…|theta=均值/高θ占比|pf=…|prio=设/恢复/失败|tx=本窗目标事务数/释放MB|priof=失败进程:次数（前5）|tb=目标事务被挡原因:次数（前6）|ws=前台保护WS/全进程WS的MB|ui=UI心跳最大迟到ms/采样数|ai=自适应强度i/最佳无感pct|ps=已评分进程/负分/冷却中|sw=实际排序权重kw/ws/reg/cost（2位小数，固定 base 四元组，kw=.30）|ft=本窗 fast_retrim 成功/尝试/新增候选|psx=本窗新评估/负分/新冷却|ly=AD-4当前低产线MB`|iv=本窗trim间隔中位秒|cq=挑战剩余窗/累计挑战次数`|mg=噪声触发边距pt`
- 每窗报告后写；四模式统一。非 full 的 `sweep`/`block` 为 0/-；`D` 不替代 T1/C/B/O，只作诊断。
- **6.0.194（只读 UX 探针）**：`ui=最大迟到ms/采样数` 旧义不变；其后新增 `ui25=本窗心跳迟到>25ms的tick数|ui150=本窗>150ms的tick数|uiw=本窗最坏迟到tick的墙钟epoch秒(3位小数；无采样-)`；不改变判定/调度/动画。另一次性 `[诊断] UX|start|阶段=毫秒…`（模块入口→present_done）与 `UX|first_window|at=…ms`；每个报告窗至多一行 `[诊断] UX|ev|name=n次数,last=最后一次ms,max=最大ms,sum=合计ms...`（启动/托盘/点击/设置/语言/图表/刷新耗时；无事件不写）。

- **6.0.198（P1-c 只读细分）**：`UX|ev` 增加 `pp_flags_withdraw_ms / pp_flush_logs_ms / pp_prepare_log_ms / pp_refresh_state_ms / pp_deiconify_idle_ms / pp_post_refresh_ms / pp_chart_prepare_ms / pp_paint_offscreen_ms / pp_center_idle_ms / pp_force_update_ms / pp_schedule_ms`，均为 `_present_window` 内单调lap的n/last/max/sum毫秒，不改字段义/动作。

- **6.0.199（P1-d 只读细分）/6.0.201保持**：`UX|ev` 各项增加 `med=中位ms,p95=最近秩p95ms`；新增 `pp_delay_start_ms`（after16→present_start等待，解释未归lap）、`pp_deiconify_call_ms`/`pp_center_call_ms`（与原pp_deiconify_idle_ms/pp_center_idle_ms重叠的子段，统计总和不重复累加）。6.0.200候选已回退，字段口径保持6.0.199。

- **6.0.202–204（P1-e启动前半段只读细分）**：新增一次性 `UX|imports|stage=ms|…`（std_*逐显式import块增量）；`UX|start`追加 learner_loaded/efis_loaded/sniffer_ready/build_ui_begin/watchdog_spawned；`UX|ev`新增 bu_mem_ms/bu_buttons_ms/bu_mode_ms/bu_stats_ms/bu_logchart_ms 与 tip_add_ms（build_ui区块/_add_tip计时）。均只读；6.0.204最终未改行为。

- **6.0.205（P1-f；6.0.207保持）**：`UX|ev`新增 `btn_{opt,dae,stop,excl,set,log,game,rank}_{create,pack}_ms`（每按钮单次）、`hover_style_init_ms`(n1)、`hover_btn_setup_ms`/`hover_btn_bind_ms`(8个按钮聚合)、`hover_hook_total_ms`；只读。6.0.206 GC候选已回退，当前无GC改动。

- **6.0.208（P2-b只读）**：`rmfirst_{getmem,tray,render,total}_ms`（启动/wake/其他显式_refresh调用）与`rmsteady_{getmem,tray,render,total}_ms`（5s链，lambda`_steady=True`）；新增`tick_mem_bar_ms`/`tick_mem_bar_hidden_ms`、`poll_queue_ms`、`typewriter_tick_ms`。均只读，行为不变。
