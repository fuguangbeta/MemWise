# MemWise 架构说明

本文基于仓库现有代码只读梳理。`core/engine.py` 是编排者，负责守护循环、轮次统计、事件队列、状态迁移与看门狗，不归入下面五层。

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
[执行层] core/cleaner.py
  输入: 判定通过的进程 + 模式(normal/deep/full/extreme)
  输出: 清理结果(freed, pf_delta, 成败) + 轮次统计
        │ 轮次统计
        ▼
[自调参层] core/eris.py, core/efis.py
  输入: 释放/缺页/成败/agg/占用/θ 统计
  输出: 效率分(仅展示)、12 个参数、PID 增益
        └── 参数/门限回灌判定层与学习层
```

层间以快照、θ、判定结果和轮次统计传递数据；judger、cleaner 会直接读学习层对象，但每轮由 engine 统一串联，展示层只消费事件。

## 二、三个决策角色如何互相反馈

### PareJudger（core/judger.py）：决定"清谁"

`can_trim(snap, manual, guard)` 输入：进程快照、θ（`thompson_score`）、`aggressiveness`、失败冷却、锚点抑制（`should_suppress`）、回弹后退（`in_backoff`）与 EFIS 的 `cpu_gate`/`io_gate`/`anchor_margin`。15 道硬门按源码顺序为：1 游戏进程保护 → 2 程序自身/看门狗 → 3 系统核心 → 4 用户黑名单 → 5 工作集硬上限 → 6 前台窗口（agg<0.35）→ 7 工作集<1MB → 8 刚切走冷却（600/300s，deep 减半）→ 9 CPU 活跃（8%）→ 10 IO 活跃（4MB/s）→ 11 低活动确认（normal 2/deep 1/full 跳过）→ 12 WS 基线未填满（1200s，动态 120~3600s）→ 13 稳态锚点抑制、14 回弹后退（均 5% 探索放行）→ 15 失败冷却。之后还有 2 道收尾：系统目录低 θ（0.3）、模式价值底线（deep 0.12/full 0.06）。2026-12-10 删除了原第 3 道策略投票：三棵树得分域非负、阈值 ≤0 ⇒ 恒真（穷举 231 次调用 0 否决、真实日志 188,683 样本通过 99.93%），整层删除后判定输出逐位不变。源码仅第 5 道称"第八道门"；硬门失败即短路返回 `(False, reason)`。

### EfisController（core/efis.py）：每 5 轮诊断调参

`WINDOW=5`、`EVAL_INTERVAL=5`：`tick(stats)` 每轮累积，第 5 轮且窗口满 5 才进入 `_diagnose()`。诊断用内存均值/振幅、释放/缺页、成败、深清/L3 收益、冷却/重复失败、θ/agg 稳定性生成 ±1 方向；`MODE_TUNE_WHITELIST` 按 normal/deep/full/extreme 过滤，12 个参数为 `deepen_theta`、`layer3_agg_gate`、`pid_kp`、`pid_kd`、`target_usage`、`cooloff_base`、`learning_rate`、`composite_kalman_w`、`kalman_r`、`anchor_margin`、`cpu_gate`、`io_gate`。`_apply()` 同向症状需连续 2 次、每次一个 step，并有 30 轮最小停留与反向冲突冻结。落盘后 `engine` 写回 `CFG` 与 `judger.cfg`，调用 `sync_pid_from_cfg()` 更新 kp/kd/target，并把 `kalman_r` 同步给 `PareLearner` 与全部画像。

### ERIS（core/eris.py）：五维评估 + 自标定

`calibrate_and_score(raws, calib, ...)` 产出五维分：净优化量（净留存/总释放）、优化代价低（释放 MB/缺页代价）、优化通畅（成功/(成功+失败)）、试探命中（合格/总数）、优化量（本轮释放/基线释放）。每维用 p05/p25/p50/p75/p90 映射到 20/35/50/65/80，两端外推并钳到 [0,140]。自标定跳过 200 轮预热，累积 300 轮后 `_freeze()` 冻结五点与 `K=总分 p92`；之后每 200 轮以 15 分容差自检，超差重标。效率分只用于展示，不参与清理与调参。

### 闭环

`can_trim` 给名单 → `PareCleaner.optimize` 执行 → `PareLearner.record_clean_result` 用 (ok, freed, pf_delta) 更新 θ/EWMA/Kalman → `engine` 汇总 stats → `EfisController.tick` 改 12 参数 → `sync_pid_from_cfg` 回灌 PID 增益与门限 → 下一轮判定。ERIS 用同一轮 raws 旁路算分，不反向影响行为，故无"分数→行为→分数"的自激回路。

## 三、三个最值得优化的点

1. `core/judger.py` — `can_trim()` / `execution_allowed()`
   现状：同一套门控写了两遍。`can_trim` 有 17 个短路分支（15 道硬门 + 2 道收尾，与上文一致）；`execution_allowed` 只复刻 5 类硬保护、冷却、活动/锚点/回弹与 CPU/IO，缺前台、WS 太小、WS 基线、系统目录 θ 与价值底线。源码注释已承认"各执行通道靠各自补门，新增通道极易漏"。建议抽一张有序 `_GATES` 表（名称、谓词、模式豁免），两处共用 `evaluate(snap, phase)`，新增通道只接一处；收益是消除同源分叉，门顺序可单测。验证：同一快照分别跑两入口，断言拒绝原因序列一致。

2. `core/efis.py` — `_apply()`
   现状：协方差冲突用 `PARAMS[p1]["step"] < PARAMS[p2]["step"]` 直接比较，但 step 量纲不同：pid_kp 为 0.1/1.55≈6.5%，target_usage 为 2/35≈5.7%，cooloff_base 为 30/300=10%，cpu_gate 为 1/22≈4.5%。按原始 step 比较会把 pid_kp 与 target_usage 的冻结对象判反，与"冻结变动幅度较小的一方"本意不符。建议改为归一化步长 `step/(hi-lo)`（target_usage 取模式下限），并把归一化幅度写入 `adjust_log`；收益是 PID 响应不被系统性锁死。验证：构造 pid_kp 与 cooloff_base 反向症状，检查冻结对象随归一化幅度变化。

3. `core/eris.py` — `k_seed()` / `seeds_for()`
   现状：`SEED_BASE_BY_MODE` 只定义 full/extreme，normal/deep 的 `seeds_for()` 回退 full 种子；`k_seed(mode)` 也无视模式，恒返回 `SEED_K=370`。四种模式目标占用 50/40/30/20 差异很大，未标定模式用 full 的尺子，早期效率分会系统性偏移，不常用模式可能长期停在种子期。建议为 normal/deep 补独立种子或至少独立 K，或在 `baseline_of()` 用已标定模式的 K 按释放量中位比例迁移，并在诊断行标注"种子/已标定"。验证：切到未标定模式，比较其效率分布与已标定模式的跳变幅度。

## 四、工程约束

- 零第三方运行时依赖：业务代码只用标准库 + ctypes；PyYAML 是构建期硬依赖（`MemWise.spec` 的 `hiddenimports=['yaml']`），源码态缺失时 `config.py` 回退默认配置。
- 单 exe：`MemWise.spec` 以 `memwise_gui.py` 为入口，`datas=[]`、`console=False`，PyInstaller 单文件分发
- **高 DPI**：`init_runtime` 声明 per-monitor 感知；GUI 启动按 `winapi.get_window_dpi` 校正 `tk scaling`，`WM_DPICHANGED`（0x02E0）在窗口过程里异步取新 DPI + 建议矩形，再由 `_hard_rebuild_ui` 整树重建（与语言切换同路径）。
- state v4：`core/learner.py:571`，`PareLearner.save()` 写入 `"version": 4`；`load()` 按字段容错、不校验版本。文件为 `data/memwise_state.json`。
- efis v5：`core/efis.py:257`，`EfisController.save()` 写入 `"version": 5`；`load()` 在 189–244 行做 v3/v4→v5 迁移。文件为 `data/memwise_efis_state.json`。
- eris 平滑窗 v8：`core/eris.py:35` 的 `ERIS_STATE_V = 8`；文件为 `memwise_eris_ewma.json`。注意模块算法版本是 v9，文件 schema 仍是 v8。
- calib v5：`core/eris.py:36` 的 `CALIB_STATE_V = 5`，由 `new_calib()`/`_bucket()` 使用；文件为 `memwise_eris_calib.json`。
