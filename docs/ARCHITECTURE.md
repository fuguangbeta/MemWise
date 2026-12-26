# MemWise 架构说明

> 适用版本：**6.0.246**（6.0 系列累计 211 条；当前本地构建 6.0.246.beta，尚未发布；上一正式版仍为 Releases 最新版本）。

> 6.0.190：full 已退出 EFIS 自动调参并冻结为 pid_kp .45 / pid_kd .30 / cooloff_base 150 / learning_rate .10 / anchor_margin .05 / cpu_gate 3.0 / io_gate 1.0（full 白名单=[]）；下文旧版本描述中 full 参与自动调参的内容为历史。
>
> **2026-12-27 · 6.0.246 报告语义覆盖**：周期只决定最早播报时刻；守护循环等到在途清理收齐后才报告/换窗。正常图表与摘要不再出现未闭合、待定、待完成；ERIS/EFIS 仍只对学习资格闭合的非游戏窗口学习，非学习终态轮只做无副作用展示计算。内部 T1/C 的 pending 仅作诊断与学习资格门，不属于用户播报。

本文按仓库当前代码梳理。`core/engine.py` 是编排者，负责守护循环、固定报告 tick、窗口账本、事件队列、状态迁移与看门狗；`core/pressure.py` 的 `TargetController` 负责 1 秒触发决策；`core/lanes.py` 提供单飞异步 lane 与窗口账本；`core/ops.py` 是系统操作原语的唯一入口。

## 一、分层架构

```text
[采集层] core/sniffer.py, core/winapi.py
  输入: Windows 进程/内存/IO/前台窗口 API
  输出: ProcessSnapshot(pid, name, ws, pf, cpu, fg, path, parent, create)
        │ 快照
        ▼
[学习层] core/learner.py, core/kalman.py, core/stable.py, core/rebound.py
  输入: 快照 + 清理结果(ok, freed, pf_delta)
  输出: θ/画像、稳态锚点、回弹率、Kalman 预期释放/代价
        │ θ + 抑制信号
        ▼
[判定层] core/judger.py（清理判定）, core/policy.py（试探策略）
  输入: 快照、θ、aggressiveness、冷却、锚点/回弹、EFIS 门限
  输出: (can_trim, reason)、(can_probe, reason)
        │ 清理名单
        ▼
[执行层] core/cleaner.py（进程清理与 Memory Gate）, core/ops.py（系统原语）, core/lanes.py（异步 lane/账本）
  输入: 判定通过的进程 + 模式(normal/deep/full/extreme) + 操作授权
  输出: 清理结果 + 系统操作记录 + 轮次统计
        │ 轮次统计 + 窗口账本
        ▼
[自调参层] core/eris.py, core/efis.py
  输入: 释放/缺页/成败/agg/B 行占用/θ 统计
  输出: 效率分(仅展示)、10 个 EFIS 操作参数、`target`/`kalman_r`（ModePolicy）、PID 增益
        └── 参数/门限回灌判定层与学习层
```

策略与编排横跨各层：`core/modes.py` 给出模式目标、触发提前量、目标冷却、`kalman_r`、前台/拖拽/操作豁免的唯一策略表；`core/pressure.py` 只做采样与触发请求；`core/engine.py` 负责窗口提交、固定报告 tick、账本、事件与状态持久化。层间以快照、θ、判定结果、系统操作记录与窗口账本传递数据；展示层只消费事件与只读快照。

## 二、执行流程、lane 与窗口闭合

每个报告窗口先抓取快照并同步游戏/紧急状态，再提交进程主轮；主轮完成后提交基础覆盖；目标事务由 1 秒控制器在主轮与基础均无挂起后单飞提交（提交时置 target 在途标记，回调结束后清除）。IO 与 Combine 是辅助 lane，与上述内存操作并行，不持 Memory Gate、不计入 `cycle_freed`。

| 通道 | 位置 | 内容 | Memory Gate | 账本/输出 |
|---|---|---|---|---|
| process | `lanes['process']` / `cleaner.run_process` | L2 判定/试探/清理 → L3 深度聚合 → full/extreme 回弹二轮；gap 轮只做 `allow_layer3=False` 的进程清理；extreme 的 gap 轮按 extreme/full 守卫与忽略勾选执行，其余模式 gap 用 normal 轻量守卫 | 是 | `proc`；T1/C/O（O 无 process 记录） |
| memory | `lanes['memory']` / `ops.memory_base`、`ops.memory_target` | 基础覆盖：normal/deep 为 self→modified→standby→registry，full/extreme 为 self→registry；目标事务：normal/deep 为 modified→standby（deep 可先 shell） | 是 | `mem` |
| reclaim | `lanes['reclaim']` / `ops.reclaim_base`、`ops.reclaim_transaction` | 基础覆盖：modified→standby；目标事务：global→（失败回退 shell）→modified→standby | 是 | `reclaim` |
| io | `lanes['io']` / `ops.io_round` | volume→filecache | 否 | 辅助；O 与 netMB |
| combine | `lanes['combine']` / `ops.combine_round` | 仅 full/extreme 页合并（full 遵守 `combine_enabled`，extreme 强制） | 否 | 辅助；O 与 netMB |
| emergency | `lanes['emergency']` / `engine._emergency_job` | full 进程参数 + 有限系统操作（self、modified→standby、registry；游戏时改为低优先待机页） | 是 | `proc`、`emergency` |

- 所有计入 `cycle_freed` 的内存操作都经 `cleaner._exec_lock`（Memory Gate）串行；TargetController 不直接调用任何清理内核 API，只通过 `engine.request_target` 提交；lane 为单 worker、单飞，忙时调用方不排队。
- 目标事务条件：非游戏、非手动、鼠标未拖拽、不在报告前静默期（`_target_quiet_s = min(10, max(2, interval * 0.15))`）、无主轮/基础/紧急/目标在途、目标合法（至少授权 modified 或 standby）、对应 lane 空闲、冷却结束。冷却从完成时开始（由 `MODE_POLICIES[mode].target_cooldown_s` 单一给值：full 3 秒、extreme 3 秒、deep 3 秒、normal 30 秒）；normal/deep/full 低产 = 释放 <64MB 或完成后仍高于目标 +1；**extreme 的 `target_b_first=True` 只在释放 <64MB 时低产**；连续 2 次后按 ×2 退避，上限 60 秒。
- 游戏模式：目标事务不提交；IO、Combine、Reclaim 与壳层事务跳过；Memory 基础只做 self→低优先待机页→registry；主轮与 gap 轮继续处理游戏之外进程；extreme 强制关闭游戏模式且不检测游戏。
- 手动优化：暂停守护调度/报告/目标提交，等待 lane 空闲后独占 Memory Gate；未运行守护时三轮进程清理、运行中一轮，CLI 一轮，之后执行一次系统事务（`ops.manual_round`）；结果通过 `opt_done` 独立返回；守护运行中其进程轮/系统事务释放量与 records 并入当前窗口账本和周期统计，手动结束不再重启窗口。守护运行中检测到游戏时，GUI 跳过手动优化。
- 紧急清理：使用率 ≥ `emergency_threshold` 或可用率 ≤ `emergency_abs_pct` 时在窗口起点或快照帧触发，同窗口只触发一次；进程按 full 参数执行，系统只做 self、modified/standby、registry，不做 global、IO、Combine；窗口标记 emergency，不参与学习。
- 报告 tick 固定为 `interval`（默认 60 秒），报告线程不等待任何清理 job。闭合条件：主轮与基础覆盖完成且无挂起；IO/Combine 完成；目标事务无在途；手动优化不在途；窗口内无游戏、紧急清理、主轮截断（deferred）或故障；六个 lane 均空闲。T1 末列 `pending` 为 `-` 即闭合，否则列出未完成标记：`main`、`base`、`game`、`emergency`、`deferred`、`fault`、`manual`、`target`、`io`、`comb`、`reclaim`、`mem`、`proc`（`proc` 含 process lane 的主轮/gap 轮提交窗口；`target` 覆盖目标事务提交/回调在途）。模式/操作切换不计 pending：本窗按旧模式/旧操作完成并正常计算，下一窗口起生效，摘要显示「下回合清理模式：旧→新」/「下回合清理操作已变更」。
- 学习只在闭合且非游戏窗口发生：未闭合与游戏窗口不计算效率、不进入 ERIS/EFIS 学习，完成量按完成时间计入后续窗口；守护运行中的手动结果并入当前窗口账本；关闭守护时的手动结果仍独立返回。
- 内存优先级：L2 每轮为符合条件的非前台/非保护进程设置 `MemoryPriority=1`（VERY_LOW），normal/deep/full 另加 EcoQoS，extreme 只设优先级并撤销此前 EcoQoS；设置前读取原值，条件解除、进入游戏/前台或纳入保护名单时恢复原值（通常 5=NORMAL），进程退出时只清簿记；`set_memory_priority` 只接受 1..5，拒绝 0 与 6，设置后回读校验。

## 三、三个决策角色如何互相反馈

### PareJudger（core/judger.py）：决定"清谁"

`can_trim(snap, manual, guard)` 输入：进程快照、θ（`thompson_score`）、`aggressiveness`、失败冷却、锚点抑制（`should_suppress`）、回弹后退（`in_backoff`）与 EFIS 的 `cpu_gate`/`io_gate`/`anchor_margin`。`can_trim` 有 17 个短路分支（15 道硬门 + 2 道收尾）：1 游戏进程保护 → 2 程序自身/看门狗 → 3 系统核心 → 4 用户黑名单 → 5 工作集硬上限 → 6 前台窗口（非 full 且 agg<0.35）→ 7 工作集<1MB → 8 刚切走冷却（600/300s，deep 减半）→ 9 CPU 活跃（8%）→ 10 IO 活跃（4MB/s）→ 11 低活动确认（normal 2/deep 1/full 跳过）→ 12 WS 基线未填满（1200s，动态 120~3600s）→ 13 稳态锚点抑制、14 回弹后退（均 5% 探索放行）→ 15 失败冷却；两道收尾为 16 系统目录低 θ（常规/deep 0.3，full/extreme 0.2）与 17 模式价值底线（deep 0.12/full 0.06）。硬门失败即短路返回 `(False, reason)`；manual、高压（agg≥0.8 或使用率≥紧急阈值）、deep/full 按各自梯度跳过对应保守门。

`execution_allowed` 为各执行通道提供统一复检：游戏/自身/系统核心/黑名单/硬上限五类硬保护与失败冷却在所有模式生效；full 跳过时间等待类守卫；normal 保留活动确认、锚点与回弹（探索放行），deep 保留 1 轮活动确认；CPU/IO 实时门在 full 之外全部生效；锚点/回弹判定异常按 fail-closed 拦截。L3 阶段 D、fast retrim、回弹二轮与执行前复检共用该入口。`core/policy.py` 只保留 `ProbePolicy.should_probe`（信息价值、记忆空缺、资源约束、因果好奇）。

### EfisController（core/efis.py）：每 5 轮诊断调参

`WINDOW=5`、`EVAL_INTERVAL=5`：`tick(stats)` 每轮累积，第 5 轮且窗口满 5 才进入 `_diagnose()`。诊断压力改用 **B 行 1 秒均值/极值**（缺失时回退 T1 `mem_pct`），目标取 `ModePolicy.target`；用 B 均值/振幅、释放/缺页、成败、深清与 L3 收益、冷却/重复失败、θ/agg 稳定性生成 ±1 方向；`layer3_agg_gate` 的收益证据取 `deepen_extra`（`deepen_extra / layer3_ran` 低于阈值且 L3 触发率 ≥90% 时收紧）。`MODE_TUNE_WHITELIST` 按 normal/deep/full/extreme 过滤，9 个操作参数为 `deepen_theta`、`layer3_agg_gate`、`pid_kp`、`pid_kd`、`cooloff_base`、`learning_rate`、`anchor_margin`、`cpu_gate`、`io_gate`；白名单：normal 9、**deep 8（除 `layer3_agg_gate`）**、**full 7（再除 `deepen_theta`）**——deep/full 主轮跳过锚点/回弹，但 gap 轮用 normal 轻量守卫仍读 `anchor_margin`（gap 阻尼）与 PID/CPU/IO 门；**extreme 的 main/gap 均走 full 守卫，L3 门/锚点/深清/PID/CPU/IO 门无消费方，白名单只留 `cooloff_base`、`learning_rate` 2 项**；**target 与 kalman_r 不在 EFIS 参数/状态/诊断中**，由 `ModePolicy` 单一给值，`get_params` 只读注入供 PID/cleaner/T1/CLI/GUI/learner 消费。`_apply()` 同向症状需连续 2 次、每次一个 step，并有 30 轮最小停留与反向冲突冻结（`anchor_margin`、`cpu_gate`、`io_gate` 例外）。模式参数组彼此隔离；游戏窗口清空评估窗口且不调参。落盘后 `engine` 写回 `CFG` 与 `judger.cfg`，调用 `sync_pid_from_cfg()` 更新 kp/kd/target，并把 `kalman_r` 同步给 `PareLearner` 与全部画像。状态 schema 为 **v6**：旧 v3/v4/v5 先备份为 `.vN.bak` 后整套重置（旧参数/症状/日志/cycle 丢弃，仅保留合法 current_mode）并留事件日志；状态只写 9 个操作参数；加载时把非白名单参数归一为 `PARAMS` 默认。

### ERIS（core/eris.py）：五维评估 + 自标定

`calibrate_and_score(raws, calib, ...)` 产出五维分：净优化量（净留存/总释放）、优化代价低（进程释放 MB/缺页代价）、优化通畅（成功/(成功+失败)）、试探命中（合格/总数）、优化量（本轮释放/基线释放）。每维用 p05/p25/p50/p75/p90 映射到 20/35/50/65/80，两端外推并钳到 [0,140]；原始值先经 3 轮中位平滑；无数据维记中性 50，只剩一维有效时用模式声明维稀释。自标定跳过 200 轮预热，累积 300 轮后 `_freeze()` 冻结五点与 `K=总分 p92`；标定期由出厂种子与窗口实测分位渐进混合；冻结后以近 200 轮滚动中位与期望值比较（容差 15 个百分点）做自检，超差重标一次并留痕。校准文件 schema v6、平滑窗文件 schema v9，均按模式分桶；旧 schema 文件先备份为 `.bak`/`.vN.bak` 后忽略重建。效率分只用于展示，不参与清理与调参；游戏窗口与未闭合窗口不计算也不学习。

### 闭环

`can_trim` 给名单 → `PareCleaner.run_process` 执行（持 Memory Gate）→ `PareLearner.record_clean_result` 用 (ok, freed, pf_delta) 更新 θ/EWMA/Kalman → `engine` 汇总窗口账本 → `EfisController.tick` 按诊断调整参数 → `sync_pid_from_cfg` 回灌 PID 增益与门限 → 下一轮判定。ERIS 用同一窗口的 raws 旁路算分，不反向影响行为，无"分数→行为→分数"的自激回路。

## 四、工程约束

- 零第三方运行时依赖：业务代码只用标准库 + ctypes；PyYAML 是构建期硬依赖（`MemWise.spec` 的 `hiddenimports=['yaml']`），源码态缺失时 `config.py` 回退默认配置。
- 单 exe：`MemWise.spec` 以 `memwise_gui.py` 为入口，`datas=[]`、`console=False`，PyInstaller 单文件分发。
- **高 DPI**：`init_runtime` 声明 per-monitor 感知；GUI 启动按 `winapi.get_window_dpi` 校正 `tk scaling`，`WM_DPICHANGED`（0x02E0）在窗口过程里异步取新 DPI + 建议矩形，再由 `_hard_rebuild_ui` 整树重建（与语言切换同路径）。
- 学习状态 v5：`core/learner.py` 的 `STATE_VERSION = 5`，`PareLearner.save()` 写入 `"version": 5`，含 `profiles`、`stable_anchors`、`rebound`；`load()` 对高于 v5 的文件忽略、对低于 v5 的兼容加载（下次保存升级为 v5），坏画像逐条跳过。文件为 `data/memwise_state.json`。
- EFIS v6：`core/efis.py` 的 `EfisController.save()` 写入 `"version": 6`，`mode_params` 只含 9 个操作参数；`load()` 对 v3/v4/v5 先备份 `.vN.bak` 并整套重置回四模式默认基线，对 v6 把非白名单参数归一为 `PARAMS` 默认；`target_usage`/`kalman_r` 不进状态、由 `ModePolicy` 注入。文件为 `data/memwise_efis_state.json`。
- ERIS 平滑窗 v9：`core/eris.py` 的 `ERIS_STATE_V = 9`，文件为 `data/memwise_eris_ewma.json`，内容为按模式分桶的 `hist_by_mode`；旧 schema 文件先备份为 `.vN.bak` 再忽略重建。
- 校准 v6：`core/eris.py` 的 `CALIB_STATE_V = 6`，文件为 `data/memwise_eris_calib.json`，由 `new_calib()`/`_bucket()` 使用；schema 不符或校验失败时先备份为 `.vN.bak`（无版本号时 `.old.bak`）并回到冷启动标定；导入配置包后通过 `memwise_eris_recalib.flag` 触发重标（原校准备份为 `.recalib.bak`）。
- 配置包只含 `config.yaml`、`memwise_state.json`、`memwise_efis_state.json`、`memwise_eris_ewma.json`；不包含运行日志、崩溃日志与 `memwise_eris_calib.json`；恢复默认会清除校准文件。
- 内存优先级只接受官方枚举 1..5（1=VERY_LOW … 5=NORMAL），0 与 6 拒绝；设置前读回原值、恢复时写回原值，设置后回读校验。
