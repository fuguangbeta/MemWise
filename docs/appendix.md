# 附录 · *Appendices*

> 适用版本：**6.0.247**（6.0 系列累计 211 条；当前本地构建 6.0.247.beta，尚未发布；上一正式版仍为 Releases 最新版本）。

> 6.0.190：full 已退出 EFIS 自动调参并冻结为 pid_kp .45 / pid_kd .30 / cooloff_base 150 / learning_rate .10 / anchor_margin .05 / cpu_gate 3.0 / io_gate 1.0（full 白名单=[]）；下文旧版本描述中 full 参与自动调参的内容为历史。
>
> **2026-12-27 · 6.0.247 报告语义覆盖（用户定稿）**：周期 tick 只决定最早播报时刻，实际清理收齐后才播报/换窗；用户播报只有正常数值效率型与游戏窗固定「释放 {释放量}／效率 无／游戏模式不计算」，待定/待完成/未闭合提示全部移除。下方旧 pending 图表说明为 6.0.243 前历史；内部 T1/C 稳定诊断码仍保留。

本文件是 README 的技术附录，四个部分各自独立；从 README 里的链接可以直接跳到对应小节。

This file holds the technical appendices for the README. Each part stands alone, and the links in the README jump straight to the matching section.

完整日志字段与架构约束另见：[日志规范](log-schema.md) · [架构说明](ARCHITECTURE.md)。*Full log fields and architecture constraints:* [log schema](log-schema.md) · [architecture](ARCHITECTURE.md).

---

<a id="a"></a>
## 附录 A：机制细节 · *How It Works Internally*

### 执行顺序

一次优化由进程主轮、基础覆盖与辅助 lane 组成；目标事务由独立的 1 秒压力控制器按条件提交。所有计入 `cycle_freed` 的内存操作由 Memory Gate（`cleaner._exec_lock`）串行；报告线程只读取窗口账本，不等待任何任务。

- **窗口起点**：读取当前模式与操作、抓取快照、同步游戏状态并检查紧急条件；提交进程主轮；提交 IO lane（volume→filecache，已授权且非游戏）；提交 Combine lane（仅 full/extreme、非游戏且通过节流）。主轮完成后立即提交基础覆盖。
- **进程主轮（process lane）**：L2 判定/试探/清理 → L3 深度聚合（normal 按 `layer3_agg_gate` 与压力触发；deep、full、extreme 每轮执行；`ws` 未授权时进程域零动作，extreme 恒授权）→ full/extreme 回弹二轮（最多 40 个候选）。只做进程，不做系统操作。
- **基础覆盖（main 后）**：normal/deep 在 Memory lane 依次执行 self→modified→standby（全量失败回退低优先）→registry；full/extreme 先在 Memory lane 执行 self→registry，再在 reclaim lane 执行 modified→standby（失败回退低优先）。游戏模式下只做 self→低优先待机页→registry。self 属系统操作：至少授权 modified/standby/volume/filecache/registry 之一才执行（extreme 恒执行）；仅授权 ws 时跳过 self。
- **目标事务（主轮与基础均无挂起后，由 1 秒控制器单飞提交）**：extreme 在 reclaim lane 执行 global（`ws` 与 `modified` 同时授权）→失败回退壳层→modified→standby；full 在 memory lane 可先逐进程清壳层（保护前台、跳过 dwm、间隔 2 秒）→modified→standby；normal/deep 在 memory lane 执行 modified→standby，deep 可逐进程清壳层（间隔 5 秒、保护前台、跳过 dwm）。normal/deep/full 不执行 global。提交时置 target 在途标记、回调结束后清除；完成后记录完成时点并计算冷却与低产退避；报告前静默期、游戏、手动优化与鼠标拖拽期间不提交。
- **辅助 lane**：IO（volume→filecache）与 Combine 不持 Memory Gate、不计入 `cycle_freed`；Combine 仅 full/extreme（full 遵守 `combine_enabled`，extreme 强制），按模式最小间隔与无收益/慢调用退避；二者记录进入 O 行，并通过可用内存变化反映在 `netMB`。
- **紧急清理**：见「游戏与紧急」。
- **手动优化**：见「手动优化」。

### Execution order

One complete pass consists of the process main round, base coverage and auxiliary lanes; target transactions are submitted by a separate 1-second pressure controller when its conditions are met. Every memory operation counted in `cycle_freed` is serialized by the Memory Gate (`cleaner._exec_lock`); the reporting thread only reads the window ledger and waits for no task.

- **Window start**: read the current mode and operations, take a snapshot, synchronize game state and check the emergency condition; submit the process main round, the IO lane (volume→filecache, when authorised and not in a game) and the Combine lane (full/extreme only, not in a game and when its throttle allows). Base coverage is submitted immediately after the main round completes.
- **Process main round (process lane)**: L2 classification/probe/trim → L3 deep aggregation (normal triggers by `layer3_agg_gate` and pressure; deep, full and extreme run it every round; when `ws` is not authorised the process domain does nothing, and extreme always authorises it) → the full/extreme rebound second pass (up to 40 candidates). Process work only, with no system operations.
- **Base coverage (after main)**: normal/deep run self→modified→standby (falling back to low-priority standby if full standby fails)→registry on the memory lane; full/extreme run self→registry on the memory lane and then modified→standby on the reclaim lane (falling back to low-priority standby). In Game Mode only self→low-priority standby→registry runs.
- **Target transaction (submitted single-flight by the 1-second controller once main and base have nothing pending)**: full/extreme run global (`ws` and `modified` both authorised)→shell fallback on failure→modified→standby on the reclaim lane; normal/deep run modified→standby on the memory lane, and deep may trim the shell per process before modified (both `ws` and `modified` authorised, at least 5 s since the last shell round, protecting the foreground and skipping dwm). normal/deep never run global. A target-in-flight marker is set on submission and cleared after the completion callback; on completion the controller records the completion time and derives cooldown and low-yield backoff. It does not submit during the pre-report quiet period, in a game, during manual optimization or while the mouse is dragging.
- **Auxiliary lanes**: IO (volume→filecache) and Combine hold no Memory Gate and do not count toward `cycle_freed`; Combine runs only in full/extreme (full honours `combine_enabled`, extreme forces it), with a per-mode minimum interval and no-gain/slow-call backoff. Both appear in the O line and affect `netMB` through the available-memory change.
- **Emergency cleanup**: see Game Mode and emergency.
- **Manual optimization**: see Manual optimization.

### 守护节奏

| 节拍 | 内容 |
|---|---|
| 压力控制（1 秒） | 采样占用、更新 B 窗口与触发线；full/extreme 超过目标减 2 个百分点、normal/deep 超过目标，且非游戏/手动/拖拽/报告前静默、冷却结束、目标合法、lane 空闲时提交目标事务。只做决策与提交，不直接调用内核清理。 |
| 快照帧（full/extreme 2 秒；normal/deep 3 秒） | 抓取快照、检测游戏、处理紧急触发、执行快速重清（最多 5 个高回填进程，非阻塞获取 Memory Gate），并按 `gap_seconds` 的 8 到 20 秒自适应间隔提交 gap 进程轮（只做进程，不触发系统操作）。 |
| 进程主轮 + 基础覆盖 | 窗口起点提交主轮；主轮完成后提交基础覆盖（normal/deep：self→modified→standby→registry；full/extreme：self→registry 后 modified→standby）。 |
| 报告时点（`interval`，默认 60 秒） | 该周期是最早播报时刻。到点先查实际在途 lane/事务；未收齐就等待，不报告、不换窗、不追加 gap。收齐后输出本轮 T1/C/B/O 与图表并开启下一轮；用户摘要与图表不出现待定/待完成/未闭合。 |
| 手动优化 | 暂停守护调度与报告，等待 lane 收敛，独占 Memory Gate；进程 1/3 轮后执行一次系统事务。守护运行中把进程轮与系统事务释放量、records 并入当前窗口账本与周期统计；结束不重启窗口、不重置基线。 |
| 紧急清理 | 窗口起点或快照帧满足阈值且本窗口未触发、非手动时立即提交；full 进程参数加有限的系统操作；窗口标记后不学习。 |

**报告周期以 `interval`（默认 60 秒）为最早播报间隔**；到点后等待在途清理收齐，再输出完整结算轮。回涨快时不改写配置周期，只收紧 gap 间隔并让目标事务在满足条件时更早提交。

- 目标触发：有效目标 = 模式固定目标（normal 50 / deep 40 / full 30 / extreme 20；EFIS 不再调整）；full/extreme 在占用超过目标减 2 个百分点时触发，normal/deep 在超过目标时触发；鼠标拖拽、游戏、手动优化与报告前静默期间跳过。
- 目标冷却从**完成时**开始：full 3 秒、extreme 3 秒、deep 3 秒、normal 30 秒。normal/deep 的低产 = 释放 <64MB **或**完成后占用仍高于目标 +1 个百分点；**full/extreme 为 B 优先，只按释放 <64MB 低产，完成后仍高于 20 不触发结果退避**；连续 2 次后按 ×2 退避，上限 60 秒；释放 ≥64MB 且不再低产才清零；切换模式时只重置目标模式的冷却与低产状态。目标是压力目标，不提供物理硬保证；extreme 20 为 best-effort，实际占用可能因物理底面、系统回涨、冷却/静默/游戏跳过而高于目标。
- gap 间隔：初始取 `gap_seconds`（8 到 20 秒）；回涨超过上轮进程释放的 35%（压力偏紧）或 60%（充裕）时减 4 秒；gap 轮每进程释放 >1.3× 上次时减 2 秒、<0.7× 时加 3 秒；始终钳在 8 到 20 秒。游戏不改变间隔。gap 轮只做进程清理（`internal_gap=True`，不改变 `_last_mode`，不做系统操作）。**normal/deep/full 的 gap 轮是轻量补位（normal 守卫：锚点/回弹阻尼、CPU/IO 门、活动确认、PID 均生效，主轮按各自模式守卫）；extreme 的 gap 轮按 extreme 守卫执行（full 守卫、忽略勾选、满强度），且不因低产向上拉长间隔。**
- 主进程意外退出后，看门狗会在数秒内重启并恢复崩溃前的守护状态；单实例互斥保证不会同时存在两个实例。

### Guard rhythm

| Phase | Content |
|---|---|
| Pressure control (1 s) | Samples usage, updates the B window and trigger line; submits a target transaction when full/extreme is above the target minus 2 points or normal/deep is above the target, and when not in a game, not manual, not dragging, outside the pre-report quiet period, after the cooldown, with target operations authorised and the lane idle. Decision and submission only; it calls no kernel cleanup directly. |
| Snapshot frame (full/extreme 2 s; normal/deep 3 s) | Takes a snapshot, detects games, handles the emergency trigger and runs fast retrims (up to 5 high-refill processes, acquiring the Memory Gate non-blockingly); submits a gap process round at the adaptive `gap_seconds` interval of 8 to 20 seconds (process work only, no system operations). |
| Main round + base coverage | Submits the main round at window start and base coverage after the main round (normal/deep: self→modified→standby→registry; full/extreme: self→registry, then modified→standby). |
| Report point (`interval`, 60 s default) | The interval is the earliest report time. When due, the engine checks actual in-flight lanes/transactions; if work is still running it waits without reporting, rotating the window or submitting more gap work. Once idle it emits this round's T1/C/B/O and chart, then starts the next round. User summaries and charts show no pending/TBD/unclosed states. |
| Manual optimization | Pauses guard scheduling and reporting, waits for lanes to drain and holds the Memory Gate exclusively; runs 1 or 3 process rounds followed by one system transaction. While Guard is running, its process-round/system-transaction releases and records join the current window ledger and cycle statistics; completion neither restarts the window nor resets the baseline. |
| Emergency cleanup | Submitted immediately at window start or a snapshot frame when the threshold is met, the window has not triggered it and manual work is not running; full process parameters plus limited system work; the window is marked and excluded from learning. |

The configured `interval` (60 s default) is the earliest report interval; after it is reached the engine waits for in-flight cleanup to settle, then outputs one complete settled round. Fast refill does not rewrite the configured interval: it only tightens the gap interval and lets target transactions submit earlier when eligible.

- Target trigger: effective target = fixed mode target (normal 50 / deep 40 / full 30 / extreme 20; EFIS no longer changes it); full/extreme trigger above the target minus 2 points, normal/deep above the target; skipped during mouse drag, games, manual optimization and the pre-report quiet period.
- The target cooldown starts at **completion**: full 3 s, extreme 3 s, deep 3 s, normal 30 s. For normal/deep/full low yield means release <64MB **or** usage still above target +1 point after completion; **extreme is B-first and counts only release <64MB as low yield, so being above 20 after a target does not trigger result backoff**; two consecutive low results double the cooldown up to 60 s; only release ≥64MB without a low result clears it; switching modes resets only the new mode's cooldown and low-yield state. A target is a pressure goal, not a physical guarantee: the physical floor, system refill, cooldown/quiet periods and game skips can leave usage above it.
- Gap interval: starts from `gap_seconds` (8 to 20 s); refill above 35% (tighter pressure) or 60% (ample) of the last process release subtracts 4 s; a gap round whose per-process release is >1.3× the previous one subtracts 2 s, and <0.7× adds 3 s; it always stays within 8 to 20 s. A game does not change the interval. A gap round does process work only (`internal_gap=True`, leaving `_last_mode` unchanged and running no system operations). **normal/deep/full gap rounds are light top-ups (normal guard: anchor/rebound damping, CPU/IO gates, activity confirmation and PID all apply; main rounds use their mode guard); extreme gap rounds use the extreme guard (full guard, ignore checkboxes, full strength) and never lengthen the interval on low yield.**
- If the main process exits unexpectedly the watchdog restarts it within seconds and restores the previous Guard state; a single-instance mutex prevents duplicates.

### 窗口、lane 与闭合

- 六个单飞 lane：process（主轮/gap 轮/快速重清）、memory（Memory 基础/目标）、reclaim（Reclaim 目标/基础）、io（volume→filecache）、combine（页合并）、emergency（紧急）。提交不阻塞调用方；忙时调用方不排队；目标事务由控制器单飞请求，不排队堆积。
- 窗口账本按完成时间归属：`proc`（进程主轮/gap 轮/快速重清）、`reclaim`（Reclaim 目标与基础）、`mem`（Memory 目标与基础）、`emergency` 计入；守护运行中的手动进程轮释放也计入 `proc`，其系统事务入 `manual`，均计入 `cycle_freed`；`io` 与 `combine` 为辅助源，只进 O 与 `netMB`。守护运行中的手动优化：进程轮与系统事务释放量、records 并入当前窗口账本和周期统计，手动结束不重启窗口；关闭守护时的手动结果仍由 opt_done 独立返回。
- Memory Gate：`cleaner._exec_lock` 串行所有计入释放的内存操作（主轮/gap/快速重清、目标、基础、手动、紧急）；IO 与 Combine 不持锁；`TargetController` 只做采样、触发判断并请求引擎提交，不直接调用任何清理内核 API。
- 实际报告门：`_manual_lanes_idle()` 检查六个 lane 与 main/base/emergency/target 在途状态；未收齐时 `interval` 到点也只等待，收齐才报告并换窗。内部 `_pending_flags` 仅用于学习资格与排障：除实际在途外还含 game、emergency、deferred、fault、manual 等不参与学习的终态；T1 末列仍写这些稳定编码。模式/操作切换不算 pending：本窗按旧设置完成，下一窗口起生效，摘要显示「下回合清理模式：旧→新」或「下回合清理操作已变更」。
- ERIS/EFIS 只学习无 pending 异常且非游戏的窗口。非游戏的终态不学习轮在报告时仍做 `update_state=False` 的无副作用展示计算并恢复全部 ERIS 可变状态，不更新学习；游戏窗口不计算效率，图表固定显示「释放 {释放量}／效率 无／游戏模式不计算」。
- 摘要行：每个上报窗口都按真实释放量正常显示「本轮优化 … · 净下降 … · 硬缺页 … · 试探 …」；真实完成量为 0 显示 0.0MB。待定/待完成字样已从用户播报移除；模式/操作变更另追加「下回合清理模式：旧→新」或「下回合清理操作已变更」。内部 pending 只写 T1/C 稳定诊断。
- 图表：标题显示实际释放量（0 也显示 0.0MB）；正常数值轮悬停显示释放量、数值效率与主导因素；游戏窗口悬停固定三行「释放 {释放量}／效率 无／游戏模式不计算」。真实计算异常保留「效率 未计算（计算异常）」；不再有 pending、待定或未闭合悬停态。

### Windows, lanes and closure

- Six single-flight lanes: process (main/gap/fast retrim), memory (Memory base/target), reclaim (Reclaim target/base), io (volume→filecache), combine (page combining) and emergency. Submission never blocks the caller; callers do not queue when a lane is busy; the controller requests target transactions single-flight with no queue build-up.
- The window ledger attributes work by completion time: `proc` (main/gap/fast retrim), `reclaim` (Reclaim target and base), `mem` (Memory target and base), `emergency`, plus manual process-round releases in `proc` and manual system-transaction releases in `manual`, count toward `cycle_freed`; `io` and `combine` are auxiliary and appear only in O and `netMB`. While Guard is running, manual process-round and system-transaction releases/records enter the current window ledger and cycle statistics; manual completion no longer starts a new window. With Guard off, results still return separately via opt_done.
- Memory Gate: `cleaner._exec_lock` serializes every memory operation counted toward release (main/gap/fast retrim, target, base, manual, emergency); IO and Combine hold no lock. `TargetController` only samples, decides and requests submission from the engine; it calls no cleanup kernel API directly.
- Actual reporting gate: `_manual_lanes_idle()` checks the six lanes and main/base/emergency/target in-flight state; if work is not settled, a due `interval` only waits. The engine reports and starts the next window after it settles. Internal `_pending_flags` is only a learning-eligibility/diagnostic state: besides true in-flight work it includes terminal non-learning markers game, emergency, deferred, fault and manual; T1 keeps those stable codes. Mode/operation changes are not pending: the window finishes with the old settings and the next window uses the new ones; the summary shows "Next cycle cleanup mode: old→new" or "Cleanup operations change next cycle".
- ERIS/EFIS learn only from non-game windows with no anomalous pending state. Non-game terminal non-learning rounds still get a display-only `update_state=False` calculation at report time, with every mutable ERIS state restored and no learning. Game windows calculate no efficiency and their chart tooltip is exactly release / efficiency n/a / Game Mode does not calculate.
- Summary line: every reported window uses the normal line 「本轮优化 … · 净下降 … · 硬缺页 … · 试探 …」 with the real released amount; a true zero shows 0.0MB. TBD/pending markers are gone from user-facing text. A mode/operation change additionally appends "Next cycle cleanup mode: old→new" or "Cleanup operations change next cycle". Internal pending is diagnostic only in T1/C.
- Chart: the title shows the actual released amount (0 shows 0.0MB). A normal numeric round hovers with its release, numeric efficiency and leading factors. A game window always hovers exactly three lines: release / efficiency n/a / Game Mode does not calculate. Genuine calculation failure keeps the calculation-error wording. No pending, TBD or unclosed hover state exists.

### 游戏与紧急

- 游戏模式：配置游戏进程名并检测到运行，或在主界面手动开启后启用；识别按进程名覆盖同名进程及进程树，启停实时生效；extreme 强制关闭且不检测游戏。启用期间：主轮与 gap 轮继续处理游戏之外的进程；目标事务不提交；IO、Combine 与 Reclaim/壳层事务跳过；Memory 基础只做 self（授权时）、低优先待机页（standby 授权时）与 registry（授权时）；gap 间隔不因游戏改变；守护运行中检测到游戏时，主界面手动优化跳过；游戏窗口不参与 ERIS/EFIS 学习。
- 紧急清理：使用率 ≥ `emergency_threshold`（默认 80，50 到 99）或可用率 ≤ `emergency_abs_pct`（默认 0 关闭，上限 50）时触发；在窗口起点与快照帧检查，同一窗口只触发一次，手动优化期间不触发。进程按 full 参数与 full 参数组执行（`aggressiveness` 取当前压力，`deadline` 25 秒，允许 L3）；系统按 full 授权执行 self、modified→standby（全量失败回退低优先）、registry；游戏期间跳过 modified 与全量 standby，改做低优先待机页；不执行 global、IO、Combine。紧急窗口标记 `emergency`，不参与效率与调参学习；结果计入窗口账本（proc + emergency）。

### Game Mode and emergency

- Game Mode is enabled when a configured game process name is running, or when switched on manually in the main window; detection covers every process of the same name and the process tree, and takes effect in real time when a game starts or exits; extreme forces it off and never detects games. While enabled: the main round and gap rounds continue for processes outside the game; target transactions are not submitted; IO, Combine and Reclaim/shell transactions are skipped; the Memory base only runs self (when authorised), low-priority standby purge (when standby is authorised) and registry cache (when authorised); the gap interval is unchanged by a game; main-window manual optimization is skipped while Guard is running and a game is detected; game windows do not participate in ERIS/EFIS learning.
- Emergency cleanup triggers when usage is ≥ `emergency_threshold` (80 by default, 50 to 99) or available memory is ≤ `emergency_abs_pct` (0 disables it, capped at 50); it is checked at window start and on snapshot frames, triggers at most once per window, and does not trigger during manual optimization. Processes run with full parameters and the full parameter group (`aggressiveness` from current pressure, a 25-second deadline, L3 allowed); system work follows full authorisation and runs self, modified→standby (falling back to low-priority standby) and registry; in a game, modified and full standby are skipped in favour of low-priority standby; global, IO and Combine are never run. An emergency window is marked `emergency`, is excluded from efficiency scoring and tuning, and its results count in the window ledger (proc + emergency).

### 手动优化

- 通道：未运行守护时，主界面「优化」与热键执行三轮进程清理（轮间 2 秒，每轮重新抓快照）后接一次系统事务；守护运行中执行一轮进程清理后接一次系统事务；CLI `optimize` 执行一轮进程清理后接一次系统事务。
- 互斥与调度：手动开始即暂停守护调度、报告与目标提交，等待全部 lane 空闲后独占 Memory Gate；`_manual_run` 跳过保守门（前台冷却、连续确认、锚点、回弹）；游戏与硬保护始终保留，CPU/IO 实时门在 normal/deep 保留、full/extreme 按模式不设；结束后守护开启新窗口。守护运行中检测到游戏时，GUI 跳过手动优化。
- 系统事务（`ops.manual_round`，只执行一次）：normal/deep 为 Memory 基础（self→modified→standby→registry）加 IO（volume→filecache）；full/extreme 为 Memory 基础（self→registry）、Reclaim 事务（global→失败回退壳层→modified→standby）、IO 与 Combine（仅 full/extreme，遵守 `combine_enabled`/extreme 强制）。游戏期间跳过 Reclaim、IO、Combine 与 modified/全量 standby，Memory 基础只做 self、低优先待机页与 registry。
- 结果独立：手动结果以 `opt_done` 事件返回（模式、释放、净下降、前后占用百分比、进程/试探列表），不写入周期账本，不计入 T1/C/B/O 的 `cycle_freed`；结束后重置 `_prev_stats`，若守护在运行则开启新窗口，避免把手动释放算进下一周期。

### Manual optimization

- Paths: with Guard off, Optimize and the global hotkey run three process rounds (2 seconds apart, re-snapshotting each round) followed by one system transaction; with Guard running they run one process round followed by one system transaction; the CLI `optimize` runs one process round followed by one system transaction.
- Exclusion and scheduling: manual work immediately pauses guard scheduling, reporting and target submission, waits for all lanes to drain and then holds the Memory Gate exclusively; `_manual_run` bypasses conservative gates (foreground cooldown, consecutive confirmation, anchors, rebound) while keeping game and hard protections; the CPU/IO real-time gates still apply in normal/deep but are not applied in full/extreme, matching their guard behaviour; Guard, if running, starts a new window afterwards. The GUI skips manual optimization while Guard is running and a game is detected.
- System transaction (`ops.manual_round`, executed once): normal/deep run the Memory base (self→modified→standby→registry) plus IO (volume→filecache); full/extreme run the Memory base (self→registry), a Reclaim transaction (global→shell fallback on failure→modified→standby), IO and Combine (full/extreme only, honouring `combine_enabled` and forced in extreme). During a game, Reclaim, IO, Combine, modified and full standby are skipped and the Memory base runs only self, low-priority standby purge and registry cache.
- Independent results: manual results are returned through the `opt_done` event (mode, release, net drop, before/after usage, process/probe lists); while Guard is running they enter the current cycle ledger, `cycle_freed` of the next T1/C/B/O report and ERIS/EFIS inputs, and manual completion no longer resets `_prev_stats` or starts a new window. With Guard off, results still return separately via opt_done.

### 内存优先级

- 每轮进程清理（L2）为符合条件且不在前台或保护名单中的进程设置内存提示：normal/deep/full 设置 `MemoryPriority=1`（VERY_LOW）并附加 EcoQoS；extreme 只设 `MemoryPriority=1`，同时撤销此前施加的 EcoQoS。条件：θ ≥ 0.3（full/extreme）或 0.5（normal/deep），且工作集 ≥ 50MB（full/extreme）或 100MB（normal/deep；均按内存规模缩放）。
- 设置前读取当前 MemoryPriority 原值；条件不再满足、进入游戏/前台或纳入保护名单时恢复读取到的原值（通常 5=NORMAL）；进程退出时只清簿记。`set_memory_priority` 只接受 1..5（1=VERY_LOW … 5=NORMAL），0 与 6 会被拒绝；设置后回读校验，失败不写缓存。K32 官方通道优先，失败回退 Nt 类 42（保留一次性语义）。

### Memory priority

- Each L2 process round sets memory hints for qualifying processes that are neither foreground nor protected: normal/deep/full set `MemoryPriority=1` (VERY_LOW) and add EcoQoS; extreme sets `MemoryPriority=1` only and clears any EcoQoS previously applied. Qualification: θ ≥ 0.3 (full/extreme) or 0.5 (normal/deep), and working set ≥ 50MB (full/extreme) or 100MB (normal/deep; both scaled by machine memory).
- The current MemoryPriority is read before lowering; the original value (normally 5=NORMAL) is restored when the condition no longer holds, on entering a game or the foreground, or on entering a protection list; exited PIDs are dropped from bookkeeping. `set_memory_priority` accepts only 1..5 (1=VERY_LOW … 5=NORMAL) and rejects 0 and 6; it verifies the value by reading it back and does not cache a failure. The K32 channel is preferred, falling back to Nt class 42 (keeping its one-shot semantics).

### 日志字段

高频行是编码行，首字段标识类型（完整字段见 [日志规范](log-schema.md)）：

| 首字段 | 含义 |
|---|---|
| T1 | 每报告窗口一行，26 列：时间、模式、游戏标记、内存/可用、耗时、清理/失败、试探、计入释放、压力、L3/深清、全局轮数、轮次/平均轮数、CPU 桶、快照、抑制、M 段、拦截原因、参数、前台、pending |
| C | 每报告窗口一行，18 列：释放/净下降、系统操作计数、清理、试探、平均轮数、五类操作计数、top、原因、内存/可用、ERIS 总分/五维/原始值/有效维/K/校准样本 |
| B | 每报告窗口一行，10 列：目标、均值/最小/最大、超目标/总 tick、目标事务的全局/壳层轮数、守卫跳过、控制器 CPU |
| O | 系统操作一行：`source.op:次数,合计MB,末次MB,耗时S,成功[,前值MB][,页数,毫秒]`；无记录为 `O|-` |
| S | 启动设置快照（带 `[启动]` 前缀） |
| R / L / P | 回涨状态、学习状态、试探统计 |

拦截原因用短码：core 系统核心进程、dir 系统目录概率不足、small 工作集太小、fg 刚切走、fgw 前台窗口、cool 失败冷却、io 磁盘活跃、low 价值不足、rb 回涨不足、game 游戏保护、self 程序自身、black 用户黑名单、cap 已设硬上限、cpu CPU 活跃、act 活动确认中、anchor/rebound 锚点/回弹抑制、timeout/api/gone/err 异常类、ws 工作集基线未填满、pre_* 执行前复检。完整清单见 log-schema.md。

### Log fields

High-frequency lines are encoded, and the first field identifies the type (see the [log schema](log-schema.md) for full fields):

| Field | Meaning |
|---|---|
| T1 | One line per report window, 26 columns: time, mode, game tag, memory/availability, duration, trims/failures, probes, counted release, pressure, L3/deep work, global rounds, trim rounds/average, CPU buckets, snapshots, suppression, M segment, block reasons, parameters, foreground, pending |
| C | One line per report window, 18 columns: release/net drop, system operation counts, trims, probes, average rounds, five operation counts, top processes, reasons, memory/availability, ERIS total/five dimensions/raw values/valid dimensions/K/calibration samples |
| B | One line per report window, 10 columns: target, average/min/max, above-target/total ticks, global/shell rounds from target transactions, guard skips, controller CPU |
| O | System operations: `source.op:count,total MB,last MB,seconds,success[,pre MB][,pages,ms]`; `O|-` when empty |
| S | Startup settings snapshot (with the `[启动]` prefix) |
| R / L / P | Refill state, learning state, probe statistics |

Block reasons use short codes: core for system-critical processes, dir for insufficient system-directory probability, small for a working set below the floor, fg for recently switched away, fgw for the foreground window, cool for failure cooldown, io for active disk I/O, low for insufficient value, rb for insufficient refill, game for game protection, self for MemWise itself, black for the user exclusion list, cap for an active working-set cap, cpu for active CPU, act for activity confirmation, anchor/rebound for anchor/rebound suppression, timeout/api/gone/err for failures, ws for an unfilled working-set baseline, and pre_* for pre-execution rechecks. See the log schema for the full list.

### 界面实现口径

日志区每条消息固定占一个图标位，图标统一使用程序自绘的默认图标，正文原样保留。面板按组写入：组内完整显示，组与组之间按 7 行判定，新组放不下就先清旧内容，因此最近一组总是完整显示。

进程排行打开时即时采集一次，之后每 10 秒刷新；守护运行中直接复用守护线程的快照，不产生额外采样开销。图表、汇总与统计栏读取同一份窗口账本与 ERIS 结果：每个上报点都是已结算轮；ERIS/EFIS 只对符合学习资格的窗口更新状态，其他终态次轮只做无副作用展示计算，游戏窗口不计算效率。

工作集上限作用于物理占用而非提交内存，规则最多 32 条；系统目录下的进程不允许设置；连续失败的规则降低重试频率。

### Interface internals

Every log line reserves one icon slot; icons always use the program-drawn default icon and the text is kept as written. The panel writes in groups: a group appears in full, while the space between groups follows a seven-line rule; if the new group does not fit, older content is cleared first, so the most recent group is always shown in full.

Process Ranking samples once on open and refreshes every 10 seconds; while Guard runs it reuses the daemon snapshots and adds no sampling cost. The chart, summary and statistics row read the same window ledger and ERIS results: unclosed windows are marked pending and compute no efficiency, game windows compute no efficiency, and efficiency exists only for closed, non-game windows.

A working-set cap limits physical usage rather than commit memory, with up to 32 rules; processes under the system directory cannot be capped; rules that keep failing retry less often.

---

---

<a id="b"></a>
## 附录 B：决策与自适应 · *Decision Making and Adaptation*

每个进程都有一份画像，记录它的释放历史、代价与稳定性。清理一个进程之前，程序会依次判断：先过硬保护，再看它最近是否活跃、是否刚被清理过、上次清理是否划算、这次大概能拿回多少。

学习部分由三块组成。Thompson 采样给出「值得一试」的概率，随成功与失败更新；Kalman 滤波维护释放量的预测基线，用来判断结果是否符合预期；分层先验让新进程不必从零起步。是否清理由硬保护、活动/IO/CPU、价值底线与压力共同决定；试探策略只在 `core/policy.py` 的 `ProbePolicy.should_probe` 中按信息价值、记忆空缺、资源约束与因果好奇计分。

还有两个防抖机制。稳态锚点记录进程「清完又长回来」的自然基线，避免反复无效清理；回弹学习记录清理后的回填速度，回填快的进程被推迟。这两个机制在 deep、full 与 extreme 下不参与，因为这几个模式并不打算「省着清」；手动优化与高压让路时也跳过它们。

EFIS 是参数自适应层，只调 **10 个有消费方、有白名单、有诊断规则的操作参数**（状态文件 schema **v6**）。目标与 `kalman_r` 由 `ModePolicy` 单一给值，**不在 EFIS 状态里、不参与自动调参**：

| 参数 | 默认 | 范围 | 作用 |
|---|---|---|---|
| deepen_theta | 0.60 | 0.30 到 0.80 | 进程深清档位的价值门槛 |
| layer3_agg_gate | 0.60 | 0.30 到 0.70 | normal 触发深度聚合的压力门槛 |
| pid_kp / pid_kd | 0.60 / 0.10 | 0.45 到 2.00 / 0.05 到 0.35 | 压力调节器的比例与微分系数（gap 轻量阶段仍消费 PID） |
| cooloff_base | 360 | 60 到 360 | 进程失败冷却基准秒数（**不是**目标事务冷却；目标冷却由 ModePolicy 给值） |
| learning_rate | 0.50 | 0.10 到 0.90 | 反馈学习率 |
| anchor_margin | 0.15 | 0.05 到 0.30 | 稳态锚点抑制余量（normal 主轮与 gap；deep/full 仅 gap 轮） |
| cpu_gate / io_gate | 8.0 / 4.0 | 3 到 25 / 1 到 16 | 活跃门：CPU 占比与磁盘 MB/s |

目标（`target_usage`）与 `kalman_r` 的**唯一来源**：`ModePolicy`

| 模式 | target | kalman_r |
|---|---:|---:|
| normal | 50 | 5.0 |
| deep | 40 | 4.0 |
| full | 30 | 3.0 |
| extreme | **20（保持）** | 2.0 |

`EfisController.get_params()` 仍输出这两个键（只读 facade），供 PID、cleaner、T1 P、CLI/GUI/learner 使用；目标不再被 EFIS 诊断/修改。extreme 20 为 best-effort：实测 B 均值可高于 20，不抬高目标；由结果低产退避控制目标事务频率（见下）。

模式初始值（其余取默认）：normal 无额外覆盖；deep cooloff 240、learning_rate 0.60、pid_kp 0.80、deepen_theta 0.50；full cooloff 180、learning_rate 0.70；extreme cooloff 60、learning_rate 0.85。每模式只调整有消费方的参数：normal 全部 9 项；deep 排除 `layer3_agg_gate`（8 项）；full 排除 `layer3_agg_gate`、`deepen_theta`（7 项，PID/CPU/IO 在 gap 轮仍生效）；**extreme 的 main/gap 都走 full 守卫，L3 门/锚点/深清/PID/CPU/IO 门均无消费方，故只调 `cooloff_base`、`learning_rate` 2 项**。6.0.187 移除无消费的 `composite_kalman_w`（原 10 项→9 项）。deep/full 主轮跳过锚点/回弹，但 gap 轮走 normal 轻量守卫仍读 `anchor_margin`（gap 阻尼），因此该参数对 deep/full 有消费、可调。v6 加载时把非白名单参数归一为 `PARAMS` 默认，防旧状态残留伪调参值。游戏窗口清空评估窗口且不调参；评估每 5 轮一次、窗口满 5 轮才诊断；同一参数同向症状连续 2 次才走一步，最近 30 轮内不重复调整同一参数，反向症状按步长冻结较小者（`anchor_margin`、`cpu_gate`、`io_gate` 不参与冻结）。落盘后写回运行配置，并同步 PID 增益与 `kalman_r`。

**v6 迁移**：旧 v3/v4/v5 状态先备份为 `.vN.bak`（重名加序号），随后**整套重置**——旧参数、旧症状、旧调参日志、旧 cycle 全部丢弃，回到四模式默认基线，只保留合法的 `current_mode`；事件日志留痕；状态文件不写 `target_usage`/`kalman_r`。理由：旧参数来自旧引擎且多处贴边，与 6.0 的新目标/新事务语义不可混用。

**诊断压力改用 B 行**：`mem_avg` 取该评估窗口的 B 行 1 秒均值（缺失时回退 T1 `mem_pct`）；`mem_hi/lo` 取 B 行 max/min；`mem_amp=(max-min)/avg`；目标取 ModePolicy。`b_avg/b_min/b_max/b_over/b_ticks/b_target` 进入 EFIS 的 stats。

诊断依据（仅 9 个操作参数）：

- `deepen_theta`：深清额外释放均值 <10MB×规模系数时上调；θ>0.6 的画像占比 <15% 且 B 均值高于目标时下调。
- `layer3_agg_gate`（仅 normal）：L3 触发率 <10% 且 B 均值高于目标时下调；触发率 ≥90% 且 `deepen_extra / layer3_ran < 50MB×规模系数` 时上调。
- `pid_kp`：B 振幅 >10%，或 agg 波动 >0.2 且缺页/秒 >80 时下调；B 均值高于目标 5 个百分点以上且有成功清理时上调。`pid_kd`：B 振幅 >8% 时上调；<3% 且 B 均值低于目标时下调。
- `cooloff_base`：冷却计数 > 清理数×20% 时下调；重复失败 > max(清理数×5%, 2) 时上调。
- `learning_rate`：B 振幅 >10%，或 agg 波动 >0.2 且缺页/秒 >80 时下调；B 振幅 <4%、低于目标、有清理且每进程释放 <60MB 时上调。
- `anchor_margin`：有抑制且 B 均值高于目标时下调；无抑制且低于目标 5 个百分点以上时上调。
- `cpu_gate` / `io_gate`：B 均值高于目标且清理进程数不足轮数时上调；重复失败偏多时下调。

**目标事务低产（TargetController）**：normal/deep 除释放 <64MB 外，目标完成后占用仍高于目标 +1 个百分点也记低产；**full/extreme 为 B 优先，只按释放 <64MB 低产，完成后仍高于 20 不触发结果退避**；连续 2 次后按 2 倍退避、上限 60 秒；extreme 20 保持，目标事务频率不再被结果低产压制，不抬高目标。

**L 诊断行**（约每 120 秒，不改 T1/C/B/O 主格式）：在原有 10 字段后追加 `prio_set|prio_restored|prio_fail|gap_rounds|fast_trims|target_tx|target_low`（共 17 字段），用于验收优先级（设置成功/恢复成功/设置失败）、间隙轮、快速重清、目标事务与低产事件；`prio_fail` 用于区分“无候选”与“设置被拒”。

Each process carries a profile recording its release history, cost and stability. Before trimming a process, MemWise asks a series of questions. The hard protections come first, then whether the process has been active recently, whether it was trimmed moments ago, whether the last trim was worthwhile, and roughly how much this one would return.

Learning has three parts. Thompson sampling yields the probability that a process is worth trying, updated by success and failure; a Kalman filter keeps a predicted baseline for release volume so results can be judged against expectation; and a hierarchical prior keeps new processes from starting at zero. Whether to clean is decided by hard protections, activity/IO/CPU, the value floor and pressure; the probe policy lives only in `ProbePolicy.should_probe` in `core/policy.py`, scoring information value, memory gaps, resource constraints and causal curiosity.

Two damping mechanisms sit on top. A stable-state anchor records the natural baseline a process returns to after trimming, avoiding futile repetition; rebound learning records how quickly memory refills, deferring fast refillers. Neither participates in deep, full or extreme, since those modes are not trying to clean sparingly; manual optimization and high-pressure yielding skip them too.

EFIS is the parameter adaptation layer. It tunes only **10 operational parameters that each have a consumer, a mode whitelist and a diagnostic rule** (state schema **v6**). The target and `kalman_r` come solely from `ModePolicy`; they are not in EFIS state and are not auto-tuned:

| Parameter | Default | Range | Purpose |
|---|---|---|---|
| deepen_theta | 0.60 | 0.30 to 0.80 | Value floor for deep per-process passes |
| layer3_agg_gate | 0.60 | 0.30 to 0.70 | Pressure gate for deep aggregation in normal |
| pid_kp / pid_kd | 0.60 / 0.10 | 0.45 to 2.00 / 0.05 to 0.35 | PID gains (still consumed by the gap PID stage) |
| cooloff_base | 360 | 60 to 360 | Base failure cooldown for process trims (**not** target cooldown; target cooldown comes from ModePolicy) |
| learning_rate | 0.50 | 0.10 to 0.90 | Feedback learning rate |
| anchor_margin | 0.15 | 0.05 to 0.30 | Stable-state suppression margin (normal main/gap; deep/full gap only) |
| cpu_gate / io_gate | 8.0 / 4.0 | 3 to 25 / 1 to 16 | Activity gates: CPU share and disk MB/s |

Single source for target (`target_usage`) and `kalman_r`: `ModePolicy`

| Mode | target | kalman_r |
|---|---:|---:|
| normal | 50 | 5.0 |
| deep | 40 | 4.0 |
| full | 30 | 3.0 |
| extreme | **20 (kept)** | 2.0 |

`EfisController.get_params()` still emits these two keys as read-only facades for PID, cleaner, T1 P, CLI/GUI and learner; EFIS diagnosis never modifies the target. extreme 20 is best-effort: observed B average may stay above 20; the target is not raised. Target frequency is constrained by result-based low-yield backoff (below).

Mode initial values (the rest use defaults): normal none; deep cooloff 240, learning_rate 0.60, pid_kp 0.80, deepen_theta 0.50; full cooloff 180, learning_rate 0.70; extreme cooloff 60, learning_rate 0.85. Each mode tunes only parameters with a consumer: normal tunes all 9; deep excludes `layer3_agg_gate` (8); full excludes `layer3_agg_gate` and `deepen_theta` (7; PID/CPU/IO still apply in gap); **extreme's main and gap rounds both use the full guard, so the L3 gate, anchor margin, deepen, PID, CPU and IO gates have no consumer and extreme tunes only `cooloff_base` and `learning_rate`**. 6.0.187 removed the no-consumer `composite_kalman_w` (10→9 parameters). deep/full main rounds skip the anchor/rebound damping, but their gap rounds use the normal light guard and still read `anchor_margin` (gap damping), so that parameter has a consumer and is tunable for them. On v6 load, non-whitelisted parameters are normalised to `PARAMS` defaults so stale pseudo-tuned values cannot persist. Game windows clear the evaluation window and tune nothing; evaluation runs every 5 rounds and diagnoses once the window has 5 rounds; a parameter changes one step only after the same symptom appears twice in the same direction, does not change again within 30 rounds, and reverse conflicts freeze the smaller step (`anchor_margin`, `cpu_gate`, `io_gate` exempt). After saving, the running configuration is updated and PID gains plus `kalman_r` are synchronised.

**v6 migration**: old v3/v4/v5 state is backed up as `.vN.bak` (numbered if needed) and then **fully reset** — old params, symptoms, adjustment log and cycle are discarded; four-mode defaults apply; only a valid `current_mode` is kept; an event is logged; state never stores `target_usage`/`kalman_r`. Rationale: old parameters came from the old engine and sat at bounds; they are not compatible with 6.0 target/transaction semantics.

**B-line pressure input**: `mem_avg` uses the 1-second B average of the evaluation window (falling back to T1 `mem_pct`); `mem_hi/lo` use B max/min; `mem_amp=(max-min)/avg`; target comes from ModePolicy. `b_avg/b_min/b_max/b_over/b_ticks/b_target` are passed into EFIS stats.

Diagnosis evidence (10 operational parameters only):

- `deepen_theta`: raise when average deep extra release is <10MB × scale; lower when the share of profiles with θ>0.6 is <15% and B average is above target.
- `layer3_agg_gate` (normal only): lower when L3 trigger rate is <10% and B average is above target; raise when the trigger rate is ≥90% and `deepen_extra / layer3_ran < 50MB × scale`.
- `pid_kp`: lower when B amplitude is >10%, or agg variation is >0.2 with page faults/second >80; raise when B average is more than 5 points above target with successful trims. `pid_kd`: raise when B amplitude is >8%; lower when <3% and B average is below target.
- `cooloff_base`: shorten when cooldown count exceeds 20% of trims; lengthen when repeat failures exceed max(5% of trims, 2).
- `learning_rate`: lower when B amplitude >10% or agg variation >0.2 with page faults/second >80; raise when B amplitude <4%, below target, with trims and <60MB released per process.
- `anchor_margin`: lower (tighter suppression) when suppression occurs and B average is above target; raise when suppression is zero and B average is more than 5 points below target.
- `cpu_gate` / `io_gate`: raise (relax admission) when B average is above target with fewer trims than rounds; lower (tighten) when repeat failures are high.

**Target transaction low yield (TargetController)**: for normal/deep, in addition to release <64MB, a target transaction whose post-completion usage is still above target +1 point counts as low yield; **full/extreme is B-first and counts only release <64MB as low yield, so being above 20 after a target does not trigger result backoff**; two consecutive low results double the cooldown up to 60 s; extreme 20 is kept; the backoff no longer suppresses target frequency for a target that is merely above 20.

**L diagnostic line** (about every 120 s; T1/C/B/O main format unchanged): the line has 17 columns (L + 16 values): 9 state fields (profiles, anchors, fallback, supp, mode, warm/calib, params, dwell_skip, freeze) followed by 7 cumulative counters `prio_set|prio_restored|prio_fail|gap_rounds|fast_trims|target_tx|target_low` (priority set / restored / set-failed, gap rounds, fast retrims, target transactions, low-yield events); `prio_fail` distinguishes “no candidate” from “set refused”.

---

### 效率评分 · *Efficiency Scoring*

效率评分取五个维度、各维 0–140 分：**净优化量**（本轮内存净下降 ÷ 本轮总释放，衡量释放量里净留存下来的比例）、**优化代价**（进程清理释放量 ÷ 缺页代价，衡量划不划算）、**优化通畅**（整理成功 ÷ 尝试总数）、**试探命中**（试探合格 ÷ 试探总数）、**优化量**（本轮释放 ÷ 本机基线释放量）。各维原始值先取最近三轮的中位数平滑，再按**本机自标定后冻结的基线**换算：本机该维的 5%/25%/50%/75%/90% 分位分别对应 **20/35/50/65/80 分**，两端按斜率线性外推、上下限 0–140。因此 **50 分 = 本机该维常态中位**、**80 分 = 本机该维九成位**；效率值 = 有效维均分折算值 ÷ K × 100%，K 取标定窗口总分的高分位（p92）——**100% 恒等于「本机典型高位」**，与机器型号、使用时段无关；某一维偏低时只要其他维更高，合计仍可过 100%。无数据维记中性 50；只剩一维有效时改用该模式的声明维作为池（缺数据维按 50），单维不会独自决定总分。

每种清理模式各有一套标尺与自校准数据（同一维度在各模式间的口径与量级差异很大，例如「优化代价」与「优化量」在四种模式里并不在同一水平），校准数据按模式分别积累、互不污染。

**自标定基线（冻结后不再漂移）**：每台机器、每种清理模式在跳过前 200 轮预热后，再积累 300 轮标定窗口，用**自己的分位**建立基线并**冻结**——因此同一个表现**永远得到同一个分数**，读数不随使用时段或当天做什么而变。标定期间基线先以出厂种子起步，随窗口实测逐步混合收敛（标定窗口前 30 轮仍用种子，30 到 150 轮线性掺入实测分位，150 轮后完全使用窗口实测），冻结瞬间不跳变。基线存放在 `memwise_eris_calib.json`（schema v6）：不随配置包导出（机器相关）、恢复默认时清除；删除该文件即重新自标定；旧版校准文件会先备份为 `.vN.bak`（无版本号时为 `.old.bak`）后忽略并重建。**长期偏离自检**：冻结时记录窗口总分中位对应的期望读数，之后近 200 轮总分中位与期望值相差超过 15 个百分点（说明基线不再描述这台机器）时，自动重标一次并在日志诊断行留痕。**四种清理模式彼此独立**：各自持有冻结基线、参与合成的维度、平滑窗口与上一轮判定基线——切换模式不会把上一模式的数值带进新模式，也不会破坏另一个模式已积累的窗口（切换后的第一轮只提示「分析中」，从下一轮起用新模式自己的数据比较）。平滑窗口文件为 `memwise_eris_ewma.json`（schema v9）；旧版文件先备份为 `.vN.bak` 后忽略重建。

游戏窗口和其他无学习资格终态轮不更新 ERIS 标定或平滑；它们在报告时只产生无副作用的展示结果，不污染学习状态。有学习资格的窗口，其 ERIS 结果同时写入 C 行与图表；C 行对非学习窗口仍把效率总分与 K 记为 0、五维分/原始值/有效维/校准样本记为 `-`。

影响因素（词条）判定：效率上升时，在本轮分数也上升的维度中取分数最高者报正面词条；效率下降时，在本轮分数也下降的维度中取分数最低者报负面词条；两轮变化不足 1 个百分点显示「相对平稳」；同一维度的正反两面不会在相邻两轮接连出现，避免同一信息正着说反着说来回复读。连续三轮同向时追加「🔥持续改善」/「⚠持续下滑」标签（仅在 50–100% 区间内）。前 3 轮为收敛期，显示「影响因素分析中…」；效率 ≥100% 折点显示金色并标注「🚀效率超常」，≤50% 显示珊瑚红并标注「⚠效率较低」。鼠标悬浮可查看真实数值及当轮主导因素；图表区域下方标注平均效率与关键统计指标。

A single window ledger records counted and auxiliary sources by completion time: per-window release comes from counted sources (proc/reclaim/mem/emergency), while the net drop is measured from available memory at window start and end. The chart, summary and statistics row read the same ledger and ERIS results, keeping release numbers aligned; IO and Combine appear in O and the net drop but not in the release bars. The X axis shows recent report cycles (one bar per window; the covered time span follows the adjustable cycle length).

同一窗口账本按完成时间记录计入来源与辅助来源：每窗释放来自计入来源（进程/回收/内存/紧急），净下降按窗口起止的可用内存计算；图表、摘要与统计行读取同一账本与 ERIS 结果，使释放量口径一致；IO 与 Combine 出现在 O 行与净下降中，但不计入释放柱。X 轴显示最近若干报告周期（每窗一根柱；覆盖时长随可调周期变化）。

The efficiency score spans five dimensions, each scored 0–140: **net optimization** (net memory drop ÷ total released this cycle — how much of what was freed stayed freed), **optimization cost** (process release ÷ page-fault cost — whether the round was worth it), **unobstructedness** (successful trims ÷ attempts), **probe hit rate** (qualified probes ÷ probes), and **optimization volume** (this cycle's release relative to this machine's baseline). Each raw value is first smoothed by a three-cycle median, then mapped against **this machine's own frozen baseline**, measured during self-calibration: the machine's 5th/25th/50th/75th/90th percentiles map to **20/35/50/65/80 points**, with linear tails clamped to 0–140. So **50 = this machine's normal median** and **80 = its 90th percentile**; the final score = the effective-dimension average ÷ K × 100%, where K is a high percentile of the calibration window itself (p92) — **100% always means this machine's typical high level**, independent of machine model or time of day. A weak dimension can be compensated by stronger ones; when only one dimension has data, the missing ones count as neutral 50 (a single dimension never decides the whole score alone).

Each cleaning mode has its own baseline and calibration data (the same dimension's scale differs markedly between modes — optimization cost and optimization volume are not on the same level across the four modes), so calibration accumulates per mode without cross-contamination.

Self-calibrated baseline (frozen, no drift) — after skipping the first 200 warm-up rounds, each mode accumulates a 300-round calibration window and builds its baseline from **this machine's own measured quantiles**, then freezes it: the same behaviour **always** scores the same, unaffected by time of day or by what else you were doing. During calibration the baseline starts from factory seeds and blends in the window's measured quantiles (seeds only for the calibration window's first 30 rounds, linear blending from 30 to 150 rounds, and pure window measurements after 150), so there is no jump at freeze time. The baseline lives in `memwise_eris_calib.json` (schema v6): excluded from config packages (machine-specific) and cleared by factory reset — deleting that file triggers a fresh self-calibration; an old calibration file is backed up as `.vN.bak` (or `.old.bak` when unversioned) and ignored for a rebuild. **Drift check**: at freeze time the program records the expected reading for the window's median total score; if the median of the last 200 rounds deviates from that value by more than 15 points (the baseline no longer describes this machine), it re-calibrates once and records it in the diagnostic log line. **The four cleaning modes are independent**: each keeps its own frozen baseline, participating dimensions, smoothing window and previous-round baseline; switching modes never pulls one mode's values into another, and never discards what another mode has accumulated (the first cycle after a switch only reports 'analysing', and comparisons resume from the next cycle). The smoothing window file is `memwise_eris_ewma.json` (schema v9); an old file is backed up as `.vN.bak` and ignored for a rebuild.

Unclosed windows and game windows compute no efficiency and feed neither calibration nor smoothing; their completed work counts in a later window. Closed windows write their ERIS result to the C line and the chart; on an unclosed window the C line records efficiency total and K as 0 and the five scores/raws/valid dimensions/calibration samples as `-`.

Factor wording: when efficiency rises, the highest-scoring dimension among those that also rose this round reports its positive word; when it falls, the lowest-scoring dimension among those that also fell reports its negative word; a change under 1 point shows 'relatively steady'; the two sides of the same dimension never appear on adjacent rounds, so the same fact is not restated in reverse right after being reported. Three consecutive same-direction rounds append a 🔥 sustained-improvement / ⚠ sustained-decline tag (within the 50–100% band only). The first 3 rounds show 'analysing factors…'; ≥100% marks gold dots with 🚀 exceptional efficiency, ≤50% coral-red dots with ⚠ lower efficiency. Hover tooltips reveal true values and the dominant factors; below the chart: average efficiency and key statistics.

---

---

<a id="c"></a>
## 附录 C：文件结构 · *File Structure*

```
MemWise/
├─ MemWise.exe            程序本体（单文件）
├─ memwise.py             命令行入口
├─ memwise_gui.py         界面入口
├─ MemWise.spec           打包配置
├─ config/                配置（config.yaml）
├─ data/                  日志、学习数据与配置包
│  ├─ memwise.log         运行日志（可轮转）
│  ├─ memwise_crash.log   崩溃现场
│  ├─ memwise_state.json  学习数据
│  ├─ memwise_efis_state.json  调参参数组
│  ├─ memwise_eris_ewma.json   效率平滑窗
│  ├─ memwise_eris_calib.json  效率冻结基线（不随配置包）
│  └─ import_export/      配置包导出、自动备份与待导入
├─ core/                  引擎实现（全部 27 个模块）
│  ├─ engine.py           守护循环、结算报告时点、窗口账本、ERIS 状态
│  ├─ lanes.py            异步单飞 lane 与窗口账本
│  ├─ ops.py              系统操作执行器（唯一系统原语入口）
│  ├─ pressure.py         1 秒目标控制器（只决策与提交）
│  ├─ modes.py            模式策略与目标（target）/kalman_r 单一来源
│  ├─ cleaner.py          进程清理、Memory Gate 与组合判定
│  ├─ judger.py           候选判定与安全门
│  ├─ learner.py          画像、先验与学习
│  ├─ policy.py           试探策略（ProbePolicy）
│  ├─ efis.py             参数自适应
│  ├─ eris.py             效率评分
│  ├─ winapi.py           Windows 接口封装
│  ├─ backup.py           配置包导出/导入/自动备份/恢复出厂
│  ├─ update.py           更新检查与下载校验
│  ├─ config.py           配置加载/归一/状态路径与迁移清单
│  ├─ i18n.py             界面与消息翻译
│  ├─ sniffer.py          进程/内存快照采集
│  ├─ kalman.py           学习器卡尔曼滤波
│  ├─ rebound.py          回弹学习
│  ├─ stable.py           稳态锚点
│  ├─ prior.py            先验
│  ├─ meta.py             元数据
│  ├─ motion.py           界面动效曲线
│  ├─ icon_baked.py       预烘焙图标数据
│  ├─ icon_flat.py        图标扁平解码
│  ├─ icon_spec.py        图标规格组合
│  └─ __init__.py         包初始化
├─ scripts/               开发与发布脚本
└─ assets/                图标
```

配置包只包含 `config.yaml`、`memwise_state.json`、`memwise_efis_state.json`、`memwise_eris_ewma.json`；**不包含运行日志、崩溃日志与效率校准文件 `memwise_eris_calib.json`**（校准随机器，导入后重新标定）。

A config package contains only `config.yaml`, `memwise_state.json`, `memwise_efis_state.json` and `memwise_eris_ewma.json`; it does **not** include run logs, crash logs or the efficiency calibration file `memwise_eris_calib.json` (calibration is machine-specific and is rebuilt after import).

---

<a id="d"></a>
## 附录 D：构建与自检 · *Building and Self-Check*

运行期没有外部依赖，构建时才需要 Python 3.14、PyYAML 与 PyInstaller 6.21.0。打包命令是 python -m PyInstaller MemWise.spec --distpath dist --workpath build --noconfirm，产物为 dist 目录下的单文件 exe。代码自检用 scripts/test_regression.py，它覆盖清理梯度、判定门、界面文案与文档同步等静态与行为断言，改动前后都应当跑一遍。版本号以 core/backup.py 里的 APP_VERSION 为唯一来源，本地测试构建通过 BUILD_VERSION 追加 .beta 后缀，两者互不覆盖。

There are no runtime dependencies; Python 3.14, PyYAML and PyInstaller 6.21.0 are only needed to build. The packaging command is python -m PyInstaller MemWise.spec --distpath dist --workpath build --noconfirm, producing a single executable in dist. Self-checks run through scripts/test_regression.py, which covers cleaning gradients, decision gates, interface wording and documentation sync as both static and behavioural assertions, and is worth running before and after any change. The version number has a single source of truth, APP_VERSION in core/backup.py; local test builds append a .beta suffix through BUILD_VERSION, and the two never overwrite each other.

---


> 2026-12-19 6.0.180：full 的目标事务低产释放门槛降为 16MB（仍要求 >0），normal/deep 64MB、extreme 64MB 不变；D 行追加 `tx=`（本窗目标事务数/释放MB）与 `priof=`（MemoryPriority 失败进程）。


> 2026-12-20 6.0.180：full 的 target 冷却 6→3 秒，低产退避上限 60→24 秒；sweep 时间预算 500→750ms（仍 2GB 每窗）。


> 2026-12-20 6.0.180 · WS-FREEZE（自动冷进程工作集硬上限，四模式单一来源 modes.WS_FREEZE_POLICIES）：normal 关；deep ws_after×1.50/floor64MB/4窗；full ×1.25/16MB/12窗；extreme ×1.10/32MB/24窗。仅本轮 EWS 成功且 cap<ws_before 时设；前台树/游戏/CPU·IO 活跃/用户 ws_cap/模式变更/PF>300·(dt/60s) 即解冻；每 PID 失败冷却 300s；退出时全部解除。
