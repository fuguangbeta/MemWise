# 自适应设计账本 · Adaptive Design Ledger

> 2026-12-21 建立。记录「哪些写死的值该改成自适应、按什么证据设计、怎么落地、怎么验收」。
> 用法：**一次只设计并实施一项（一个杠杆）** → 完成后把状态改为「已实施 + 版本」。未列证据的项保持「待证据」，不靠感觉动。
> 当前进度：**AD-1..5（6.0.167–171；AD-3 v2 于 6.0.175 补装；AD-4 v2=1.0× 于 6.0.175 补装）、AD-6 仪表（6.0.172 → 6.0.180 半衰期）、AD-2b 探索档（6.0.174）；AD-3 改为臂式 bandit（6.0.177 四臂 → 6.0.180 六臂）；AD-7/8/10 部分落地（6.0.179）；AD-9 噪声边距（6.0.180）；6.0.181 修 D 行 `sw=` 观测；**6.0.182 AD-3 经预注册裁决阴性，已彻底停用 bandit/LMS，永久固定 base；6.0.183 AD-2b 入场阈值改为 i_max−0.15（full 0.85）；6.0.186 修正 ft 口径并加 psx、ly 只读诊断；6.0.187 kw 也固定 .30，并移除无消费的 EFIS composite_kalman_w；6.0.188 AD-4 低产线下限改为 base×0.5**；其余见下表。

## 0. 原则

1. **证据先于改动**：依据必须能追到 D 行 / 回放 / 实测（注明版本、窗数）。没有证据的项不进入设计。
2. **一次一个杠杆**：一项设计只改一个物理量的来源，避免多项齐上无法归因。
3. **单一来源**：同一个量全程序只能有一个产出函数——判定层与评分层不许各造一把尺。
4. **安全门永不自适应**：前台/游戏/拖拽/手动/系统核心/自身/用户 never/已设 ws_caps 一律不动。
5. **不翻用户裁决**（如 D4-L1.3：full 保护前台、仅 extreme 不保）；不复活已停用的 WS-FREEZE。
6. **回退是参数、不是删数据**：每项有可关闭的 policy 值/旧因子；学习数据保留，不重置。
7. **验收四门**：B 均不劣化 · ui 不越线（实测好窗 ≤25ms / 坏窗 >150ms）· PF 不爆 · 用户无感；外加回归全绿 + `version_audit --strict`。
8. **留痕**：每项完成后在本文件补「设计 → 实施 → 数据」；workstate / review-findings 留摘要。

## 1. 已就位的自适应（基线，不再重复设计）

| 层 | 实现 | 版本 |
|---|---|---|
| 强度 AIMD | `core/adaptive.py` + `modes.ADAPTIVE_POLICIES`（四模式 step/streak/good_ms/bad_ms/i_min/i_max/cd_gain/cd_clamp）；且 D 行 `ai=i/最佳无感pct` | 6.0.160–161 |
| 进程收益/代价 | `core/procscore.py`：EWMA freed/pf/refill；rank 接入 L2 与 sweep；冷却 600s | 6.0.162–166 |
| 上下文切换 | `note_context`：前台应用名变 → i×0.85、hold 3 窗、score×0.6 | 6.0.165 |
| 分层刹车 | bad_streak 1 / 2 / ≥3 → 依次停 sweep、sweep+target、全部 120–180s | 6.0.165 |
| 延迟仪表 | `core/latency.py`：Tk 心跳 `ui=最大迟到ms/采样数` | 6.0.159 |
| 底数仪表 | D 行 `ws=前台保护WS/全进程WS`（MB） | 6.0.159 |

**引用数据**
- 6.0.159 full 19 窗：B 45.1 / pct 45.3；ws 1165 / 4897 MB（总 16.89 GB）；ui 中位 16ms。
- 6.0.165 full 76 窗：B 41.6 / pct 41.8；ai 0.50→1.00、best 40.6；ui 中位 15ms；ps 末 27/18/15（已评/负/冷却）。

## 2. 待设计清单（按杠杆排序）

| ID | 位置 / 对象 | 现固定值 | 证据 | 方向 | 状态 |
|---|---|---|---|---|---|
| AD-1 | `judger.check_feedback` 的 allowed_pf；`procscore.PF_BASE` | 120、50·dt、40·passes、10/MB；PF_BASE 40 | 6.0.165 `ps` 末 27/18/15；两处各自假设 40 | 统一到 `profile.cost_ewma`，一个 `core/pfcost.py` | **已实施 6.0.167** |
| AD-2 | `modes.effective_target` / `MODE_POLICIES.target` | 50/40/30/20 硬常数 | 30% 不可达（6.0.159：已用 7.65G vs 30%=5.07G；6.0.165 最佳无感 40.6）；over 恒 100% | 动态目标 = 好窗 best + 0.5，夹 [base, 1.5×base]（`TARGET_DYNAMIC`） | **已实施 6.0.168** |
| AD-3 | `cleaner._composite_score_v2` 的手拼权重 | 全部固定 base：kw .30 / ws .20 / regrowth .20 / cost −.15 | 手拼无验证；LMS 连续失败；bandit 60 窗预注册无 arm 达标、77 窗复核更差（wfreed mean .55→.458） | 固定 base；删 bandit/旧 LMS/`arm=`/已无消费的 EFIS `composite_kalman_w`；`sw=` 只读实际权重 | **已终止（阴性）6.0.182；6.0.187 四元组全固定** |
| AD-4 | `pressure.LOW_YIELD_*` 低产线 | 64MB / FULL 16MB（硬） | 6.0.165 tx 5.9→64MB/window ≈10.8MB/事务；low 4.9/窗、cd 12.6 → 多被判低产 | 按该模式近期 target 释放量的 **1.0×EWMA**（不是一半；≥5 样本；夹 1MB..原固定值） | **已实施 6.0.170；v2 1.0× 于 6.0.175 真装上** |
| AD-5 | `cleaner._trim_interval` 上下限 | 0.3s / 2.0s 硬限 | 公式已用 refill_ewma/x_freed，仅边界未自适应 | 上下限 × ADAPT.cooldown_mul(mode)（i=.5→×1 原值；i=1→×0.6） | **已实施 6.0.171** |
| AD-6 | fast-track 门槛 | 500/350/200 KB/s、300MB → 6.0.180 半衰期 | 无直接验证；6.0.171 之前 D 行无 ft 字段 → 6.0.172 加 ft= 本窗快清成功/当窗 fast_track 数 | 先采集；6.0.180 改无因次 t_half=gain_ewma/(2·refill_ewma)<30s | **仪表 6.0.172；门槛改半衰期 6.0.180，真机数据待采** |
| AD-7 | sweep 准入 | CPU 8% / IO 4MB/s / WS 1MB / low_activity 1 轮 | 6.0.165 block：cpu0 io0 act0 → 本地未咬合 | CPU 门改本机快照 P90（下限 4.0）；其余门待证据 | **CPU 门已实施 6.0.179；其余待证据** |
| AD-8 | sweep 容量 | 64 个 / 2GB | cand 27.8、tried 20.8 → 未咬合 | 容量改 avail//8（夹 256MB..2GB），去掉 64 个上限 | **已实施 6.0.179** |
| AD-9 | trigger_margin | 0 / 2 | 无 | 6.0.180 改噪声边距 max(base, min(3.0, 1.5σ(最近20窗 pct))) | **已实施 6.0.180（mg= 仪表）；真机数据待采** |
| AD-10 | shell_interval_s | 5 / 2 / 1 | 无 | shell_interval × ADAPT.cooldown_mul(mode) | **已实施 6.0.179** |
| AD-11 | `winapi.memory_scale` | 16GB 参照机 | 分类 A 阈值说明 | 「实测底」基准取代参考机 | 待设计 |
| AD-12 | 学习参数（EWMA λ、学习率、αβ 先验） | 固定 | 影响学习速度 | 慢适应，防过拟合 | 待设计 |
| AD-13 | 快照 / 报告节奏 | 2s / 3s | 无 | 不在本轮 | 暂缓 |

## 3. AD-1 统一 PF 代价尺（6.0.167，已实施）

### 3.1 问题

同一个「PF 代价」在两个地方各算各的：

- `judger.check_feedback`：`allowed_pf = max(120, 50·dt, freed_MB·10, passes·40) + own`（own = `_pf_rate[pid]` × dt）
- `ProcScoreBoard._score`：`freed − λ·max(0, pf − 40)·4KB/MB − 0.12·refill`

两把尺：前者把 40·passes 当「允许底」，后者把 40 当「EWS 自身代价」。对一次修掉上千 PF 的浏览器、
或只花 30 PF 的小进程，同一个 40 都不对。6.0.165 末窗 `ps=27/18/15`（24 个已评中 18 负、15 冷却）
就是固定 40 的尺子误伤；6.0.166 的 PF_BASE=40 / REFILL_W=.12 / NEG_FLOOR=−1 仍是一次性拍数。

### 3.2 设计（单一来源）

新模块 `core/pfcost.py`，三个纯函数：

| 函数 | 定义 |
|---|---|
| `expected_cost(profile, passes)` | 有 ≥3 次清理且 `cost_ewma > 0` → `profile.cost_ewma`；否则 `40 × passes` |
| `allowed_pf(own, expected, freed_bytes, passes, dt)` | `own + max(120, 50·dt, 40·passes, 1.5·expected, 10·freed_MB)` |
| `excess_pf(pf_delta, expected)` | `max(0, pf_delta − expected)` |

`profile.cost_ewma` 是学习层已有的「该进程每次清理的 PF 增量 EWMA」，随真实结果更新 → 自适应的数据源。
判定层与评分层都调用 `expected_cost`，得到**同一个「每次清理的预期 PF 总代价」**：
判定用「不超过 allowed 才算 ok」，评分用「超出 expected 的部分才罚」。

**无历史时**才退回 40×passes（6.0.166 的固定值，现在只当默认）。

改写点：

- `judger.check_feedback(..., name=None)` → `self.learner.get_profile(name)` → `pfcost.expected_cost` → `pfcost.allowed_pf`。
- `cleaner._trim_record` → 调用处补 `name=name`。
- `ProcScoreBoard.record(..., base_pf=None)` → 存 base EWMA；`_score` 用 `excess_pf(pf, base)`。
- 不传 `base_pf` 的旧测试/调用 → 默认 40（行为兼容）。

### 3.3 全局消费方核对

- `check_feedback` 唯一调用点：`cleaner._trim_record`（cleaner.py 514）。
- `ProcScoreBoard.record` 两处：`_trim_record` 与 `_full_bg_sweep`（两者都已有 profile → expected）。
- `PF_BASE` 仅在 procscore 内部；改完不再有第二把尺。
- 不动：freed 计算、B 行、EFIS、目标、safe gate。

### 3.4 验收

- 单测：默认 = 40×passes；有画像取 `cost_ewma`；`allowed ≥ 1.5×expected`；相等时 `excess=0`。
- 回归全绿（现 1245）+ `version_audit --strict`。
- 下一轮 full ≥30 窗：`ps` 负分/冷却占比下降；`failed_feedback` 不抬升；B / ui 不劣化。
- 回退：`expected_cost` 异常/`cost_ewma` 缺失 → 默认 40×passes；常数集中一处，可整项关。

### 3.5 不做什么

- 不改 safety gate、不改 freed 计算、不动 target、不动学习率/EWMA λ。

## 4. AD-2 动态目标（6.0.168，已实施）

### 4.1 问题

`MODE_POLICIES.target` 是 50/40/30/20 的硬常数。6.0.165 full 76 窗 `over` 恒 100%：每个采样 tick 的占用都高于
这个目标；6.0.159 快照已用 7.65GB 而 30% 目标 = 5.07GB —— 永远达不到；同一批数据里好窗最低 40.6。

这个不可达的常数被多处当真比较：`PidController` 的 error=usage−target（误差常年 12 点 → aggressiveness 饱和）、
EFIS 的 `mem_avg > target` 分支、B 行的 over。结果这些判断全都失去分辨力。

### 4.2 设计

| 量 | 定义 |
|---|---|
| `best` | ADAPT 每模式记录的好窗（ui≤good_ms）B 均最低水位（6.0.165 full = 40.6） |
| `TARGET_DYNAMIC` | `{headroom_pt: 0.5, max_mul: 1.5}` |
| `effective_target(mode)` | `clamp(best + 0.5, base, base×1.5)`；无 best → base |

- 0.5pt 抖动余量：窗口 B 均本身有 ±0.3 的跳动，不给余量会被单窗噪声反复击穿。
- 下界 = 原 target（原目标仍是最低追求；动态目标只会向其合法方向抬）；上界 1.5×（normal 75 / deep 60 / full 45 / extreme 30）
  防目标被抬高到破坏模式语义。
- 新增 `AdaptiveController.target_for(mode, base)`；`modes.effective_target` 调它 → 唯一来源。
- 消费方全部改走 `effective_target`：pressure `_target_for`（原有）、`efis.get_params` 的 target_usage、
  `efis` 诊断 target、`engine._target_priority_now` 的 fallback；judger 的 PID target 经 efis_params 同步得到同值。

### 4.3 全局一致性

- `get_policy(m).target` 数值不变（[50,40,30,20] 仍被测试锁定）→ 语义=**下界**，不是唯一真相。
- EFIS 的 target_usage 仍是只读注入、不在白名单里自动调。
- 无持久化：重启后 best=None → 先回 base（一个窗口内），有好窗后即变为动态值。是重新观测，不是事故回滚。

### 4.4 验收

- 单测：无 best→base；best=32 → 32.5；best=60 → 上界 45；best=20 → 下界 30。回归 1249 全绿。
- 下一轮 full ≥30 窗：D 行 `target=` 随 best 走（预期 41 左右）；`over` 不再是恒 100%；看 aggressiveness 下降
  后 `pct` 是否被反推上升（预期：仍能回到 target 附近）。

### 4.5 不做

- 不改 trigger_margin（AD-9）、不改 mode target 常数、不引入持久化。

## 5. AD-3 候选排序权重的在线学习（6.0.169，已实施）

### 5.1 问题

`_composite_score_v2` 的 5 个权重里，θ 与 预期释放 的权重由 EFIS 的 `composite_kalman_w` 调；
另 3 个是手拼常数：WS 0.2、regrowth 0.2、cost −0.15 —— 从未被验证。
6.0.165：sweep 候选 27.8 → 实际尝试 20.8（时间预算耗尽）→ 排序决定哪些候选先被清。
每次 trim 都有结果（freed / pf）→ 可检验「这些特征是否真预测释放」。

### 5.2 设计

- 只学那 3 个没被 EFIS 管的权重（不碰 kw，不碰大进程 bonus / procscore bonus）。
- 特征（归一，与原公式逐位相同）：
  `φ = (θ, min(x_freed/COMPOSITE_FREED_SCALE,1), min(ws/COMPOSITE_WS_SCALE,1), min(regrowth,2), min(x_cost/500,1))`
- 每次 trim 后：`reward = min(1, freed / COMPOSITE_FREED_SCALE)`，`pred = 当前 composite score`，
  `err = reward − pred` → `w_i += 0.02 · err · φ_i`（在线 LMS），并 clamp：
  ws/regrowth ∈ [0.10, 0.30]、cost ∈ [−0.225, −0.075]（基线 ±50%）。
- 初始值 = 旧公式 → 无数据时行为逐位不变。
- 实现：`core/scoreweights.py`（`ScoreWeights` / `SCOREW`）；`_composite_features` 新 helper；`_composite_score_v2` 读权重；`_trim_record` 记结果后 update；D 行新增 `sw=ws/reg/negcost`。

### 5.3 全局消费方

- `_composite_score_v2` 的排序消费点：cleaner L2 `candidates.sort(...)`。
- kw/tw 路径保持（θ、x_freed 由 EFIS 调）——不重叠。
- 归一尺 COMPOSITE_* 不动。

### 5.4 验收

- 单测：初始 0.20/0.20/−0.15；一次高奖励 +0.02 → 0.22；上限 0.30/0.30/−0.075；持续向下 → 0.10/−0.225。回归 1251。
- 数据（下轮）：D `sw=` 缓慢移动；`sweep` 尝试/命中 不劣；B/ui 不劣。

### 5.5 不做

- 不动 kw（EFIS 已有）、不动 bonus、不动归一尺。

## 6. AD-4 低产线自适应（6.0.170，已实施）

### 6.1 问题

低产线 `LOW_YIELD_BYTES_FULL = 16MB`（其它 64MB）是拍出来的硬数。6.0.165：tx 5.9 次/窗 / 64MB → 平均每事务≈10.8MB；
low 4.9 次/窗、cd 均值 12.6s → 大多数事务落在 16MB 下被判「低产」→ 退避。
「低产」应相对：拿本模式近期真实释放来定，而不是拿一个跨机器跨负载的固定 MB 数。

### 6.2 设计

- TargetController 每模式 `_gain_ewma`（α=.25，字节；含 0 样本一起 EWMA）+ `_gain_n`。
- `low_yield_bytes(mode)` = base（原固定值）当 n<5 或 ewma≤0；否则 `clamp(0.5×ewma, 1MB, base)`。
- `note_target_result` 的低产判据用它替换原固定比较；`LOW_YIELD_OVER_MARGIN` / `target_b_first` 的超目标规则不动。
- 原固定值现在只是**上限**（自适应只会收紧下限，不会比原来更松）。

### 6.3 一致性

- 只有 note_target_result 消费 `low_yield_bytes`；`cooldown_for` / `can_start` 不变。
- <5 样本保持旧值时回归逐位不变（1251→1252 只多新增的断言）。

### 6.4 验收

- 新测试：<5 样本 → 16MB；6 次 20MB → ewma 16.44MB → 低产线 8.22MB。
- 数据：`low` 应下降、`tx` 可能升；看 pct 是否改善、ui 是否稳。

### 6.5 不做

- 不动冷却上限/倍率、over 规则、cwnd 之类。

## 7. AD-5 trim 间隔上下限随强度（6.0.171，已实施）

- 问题：_trim_interval 用 refill_ewma/x_freed 算间隔，但上下限 0.3s / 2.0s 是硬数；强度 i 不参与。
- 设计：边界乘 ADAPT.cooldown_mul(mode)（与冷却同源，i=.5→1.0 旧值不变；i=1→0.6；i=.1→1.32）：
  `lo=0.3×mul`，`hi=2.0×mul`；中间公式不变。无画像早退 0.3 也乘 mul。
- 验收：i=.5→0.3s；i=1→0.18s；回归 1253。

## 8. 每项设计的模板（AD-6 起照此写）

```text
### 问题 → 证据（版本/窗数/字段）→ 设计（公式/数据源）→ 全局消费方 → 验收 → 回退 → 不做
```

## 9. 后续记录

- 2026-12-21 6.0.167：AD-1 实施。`core/pfcost.py` 新增；`judger.check_feedback` 使用 expected/allowed；
  `_trim_record` 传 name；`ProcScoreBoard.record(base_pf=)`，`_score` 用 excess_pf；`check_feedback` 仍带旧公式 except 回落。回归 +2 → 1247。

- 2026-12-21 6.0.168：AD-2 实施。modes.TARGET_DYNAMIC；adaptive.AdaptiveController.target_for；modes.effective_target → target_for；efis.get_params/诊断、engine._target_priority_now 的 policy.target 直读改为 effective_target。回归 1249（+2）。

- 2026-12-21 6.0.169：AD-3 实施。core/scoreweights.py；_composite_features；_composite_score_v2 读 SCOREW；_trim_record update；D 行 sw=。回归 1251（+2）。

- 2026-12-21 6.0.170：AD-4 实施。pressure.TargetController: low_yield_bytes()（_gain_ewma α.25，_gain_n≥5，0.5×ewma 夹 1MB..base）；note_target_result 用它。回归 1252（+1）。

- 2026-12-21 6.0.171：AD-5 实施。 _trim_interval 上下限 × ADAPT.cooldown_mul(mode)。回归 1253（+1）。

- 2026-12-21 6.0.172：AD-6 仅加仪表：D 行 ft=本窗 _fast_trims 增量/当窗 _fast_track 数；不改门槛。回归原 1253。

### 6.0.173 AD-3 v2 / AD-4 v2（数据验收后的修复）
- 6.0.172 31 窗验收：B 44.1（6.0.166 45.9）；target 动态 42/43 生效；low 4.9→1.0、cd 12.6→5.4、tx 5.9→10.4；ps 负分 50%。
  ① sw 首窗即顶格 0.30/0.30/−0.075 → LMS 误差恒正（reward≤1 vs pred~0.3）。② ui>25 占 35%（6.0.166 26%），1 次 155>150（刹车已响应）。
- AD-3 v2：reward/pred 运行均值中心化 `err=(r−rm)−(p−pm)`；WARMUP=8（先只更新均值）；ANCHOR=0.002 向 BASE 拉回；其余 ETA .02 / clamp ±50% 不变。
- AD-4 v2：低产线系数 0.5→1.0（= 该模式近期平均单次 target 释放量，不再一半）→ 减少 txn 翻倍带来的 ui 尖峰。
- 回归 1253；6.0.173。

### 6.0.174 AD-2b 目标探索档（用户提议：target 低于 best 更有动力）
- 直接永久 target=best−1 不行：best 定义=好窗最低 B 均 → 永远达不到 → over 恒 100% / EFIS 比较失去分辨力；PID 误差恒正 → 饱和。
- 设计：只有在 i=i_max 且连续 3 好窗（gstreak≥3）才开始“挑战”：cq_left=5 窗，target=best+0.5−1.0；
  达成（best 被刷新）→ cq_cool=0 继续下一轮；5 窗没达成 → cq_cool=3 窗冷却；坏窗（ui>bad_ms）立即取消并 cool=3。i 不 max 时不挑战。
- target_for 在 cq_left>0 时减 1.0（仍夹 [base, base×1.5]）。日志 ai 不变；探索由 target 的下降（43→42 等）可读。
- 回归 1254（+1）。

### 6.0.175 真·修复：6.0.173 的 AD-3 v2 / AD-4 v2 没装上去（执行漏检）
- 发现：6.0.173 的 code patch 没有命中（scoreweights 仍 6.0.169 v1；pressure 仍 0.5×EWMA）；6.0.173 commit 只改了文档/版本。6.0.174 的 30 窗与 19:23 的 66 窗都是旧行为学出来的。
- 6.0.175 重新打上：scoreweights 中心化 (r−rm)−(p−pm) + WARMUP8 + ANCHOR.002 + DEADBAND .05 + ETA .01 + BUDGET .40（ws+reg 总和固定、不再双双顶格）；pressure 低产线 0.5→1.0×EWMA；两条旧测试换成 v2 断言。
- 教训：patch 脚本必须 打印 count 并检查，脚本失败不能只靠后续 version bump 掩盖。

### 6.0.177 AD-3 改版：bandit（Thompson）
- 新建 core/weightbandit.py：ARMS base/wsize/wcost/wchurn（固定权重）；每窗 Thompson 采一个 arm → _composite_score_v2 用 WB.weights(mode)；窗末 engine WB.observe(mode, freed_MB−PF_MB)（reward=U）；reward>最近20窗中位→α+1，否则 β+1；前8窗只记录；60窗后成功率≥.75且≥10次试→锁定。
- D 行新增 arm=arm:α/β。旧 SCOREW 连续学习不再被 composite 读取（保留给旧测试）。
- 回归 1255（+1）。

### 6.0.178 + 6.0.179（观察/相位/小批量）
- 6.0.178：D 行 iv=（本窗 trim 间隔中位）、cq=（挑战剩余窗/累计挑战次数）；AdaptiveController.update 检测 |Δpct|≥3 → best=当前 pct（重置水位）、gstreak=0、hold=3、cq_left=0（不再用旧负载水位压新负载）。旧 AD-2 测试改为「大跳变→上界45」。回归 1256。
- 6.0.179：sweep 的 cpu_gate 8.0 绝对 → 本机快照 cpu P90（下限 4.0）；sweep 容量上限 2GB → 可用内存//8（夹 256MB..2GB），并去掉 64 个上限；engine shell_interval_s × ADAPT.cooldown_mul(mode)。回归 1256。
- **EFIS 审计标记（待验证/待删）**：154 条 L 行里 deepen_theta / anchor_margin / cpu_gate / io_gate 从未变（1 个值）；pid_kp→0.45(下限)、learning_rate→0.10(下限)。标为「待验证」而非直接删（删需用户裁决）。

### 6.0.180 天花板三项落实
- 6-arm bandit：ARMS 变 4 元 (kw, ws, reg, cost)；wfreed kw=.40 / wtheta .20；_composite_score_v2 的 kw 改从 arm 取（旧 EFIS composite_kalman_w 对 full 永不调 → 由 bandit 补上）。
- fast-track：绝对 500/350/200KB/s + 300MB → 无因次 t_half=gain_ewma/(2·refill_ewma)<30s（mode 无关）；旧两项 fast_track 测试改写为 half-life 断言。
- trigger_margin：固定 0/2 → ADAPT.margin_for(mode,base)=max(base, min(3.0, 1.5σ(最近20窗 pct)))；pressure.tick 与 engine._target_priority_now 同源；D 行 mg=。
- D3 memory_scale：本轮只记设计（按实测底），未改数值（50+ 阈值，无证据）。
- 回归 1258（+2 六臂/kw 断言、margin 断言）。

### 6.0.181 `sw=` 观测修复（不改任何策略/参数）
- 问题（审计窗口裁定 A）：`core/engine.py` 的 D 行 `sw=` 仍打印旧 `SCOREW.stat_str()`，而实际排序 `core/cleaner.py` 的 `_composite_score_v2` 早已从 `WB.weights(mode)` 取当前臂权重 → 观测是陈旧数据，不能用来判 bandit（6.0.177 之后若还看 sw 顶格/摆动，是看错源）。
- 修复：`WeightBandit.stat_weights(mode)` 单一来源格式化为 `kw/ws/reg/cost` 四元组（2 位小数），engine 的 `sw=` 改读它（即 `WB.weights(mode)` 当前臂）；删除 engine 中对旧 `SCOREW` 的引用（`SCOREW.update` 的休眠学习保留，不改策略/参数）。D 行 `sw=` 从 3 个数变为 4 个数：`kw/ws/reg/cost`；在窗末 `WB.observe` 之前打印，与本窗实际排序臂一致。
- 测试（+1→1259）：切到 `wfreed` 臂时 `stat_weights("full") == "0.40/0.20/0.20/-0.15"`；engine 源码不再含 `SCOREW` 且含 `_WB.stat_weights(mode)` 的 sw 输出；回归与 `version_audit --strict` 通过（实跑见 workstate）。
- 不动：bandit 臂定义/抽样/奖惩/锁定阈值（`LOCK_AFTER=60`、`LOCK_RATE=.75` 原样）；不新增常数；不改安全门、AIMD、target/margin/fast-track、清理排序任何公式。

### 审计窗口裁决（2026-12-21，6.0.181 起执行）
- **A 先修观测**：`sw=` 必须读 `WB.weights(mode)`（四元组一起打）或删掉旧输出，并加断言。→ 本轮实施。
- **B 30 窗只验仪表/安全/是否退化，不做 bandit 裁决**。预注册判据：60 窗（LOCK_AFTER）后才裁；每臂 Beta(α,β) mean=α/(α+β)、trials=α+β−2；「显著好于 base」= mean_arm−mean_base ≥ 0.10 且 trials_arm ≥ 15；60 窗仍无 → 停 bandit、永久回 base、记阴性结果；若 |Δpct|≥3 相位变化 → 该段数据对 bandit 不作数（只比同相位）。不得把「数据不够」当结论。
- **C 6.0.180 一版叠三项（六臂 bandit + fast-track 半衰期 + trigger_margin 噪声）**：违反「一次一个杠杆」；本轮接受整批验收，靠 `arm/mg/ft/cq/target` 旁证，若异常需隔离再单变量复验；以后不许再打包。`mg/ft/cq` 判读先看字段是否存在，再按公式核值；`mg` 样本<5 或 σ 小时停在 base 是正常，0 不等于仪表坏。

### 6.0.182 AD-3 阴性裁决落地：删除 bandit/LMS，永久固定 base
- 预注册裁决（60 窗）：base 3/3 mean .500 trials4；wsize4/6 mean.400 tr8；wcost2/4 .333 tr4；wchurn6/6 .500 tr10；wfreed11/9 .550 tr18（唯一 trials≥15，但差 +0.050<0.10）；wtheta4/6 .400 tr8。**无 arm 达标 → 停 bandit、永久 base、记阴性**。
- 77 窗复核：base 5/5 tr8；wsize5/6 tr9；wcost3/5 tr6；wchurn8/8 tr14；wfreed11/13 .458 tr22；wtheta4/8 tr10；仍无达标（wfreed 已低于 base）。`WB` 从未锁定。
- 实施：删除 `core/weightbandit.py`、`WB.observe` 与 D 行 `arm=`；`core/scoreweights.py` 改为无状态 `SortWeights`：ws=.20/reg=.20/cost=−.15 固定，kw 仍唯一取 EFIS `composite_kalman_w`（tw=.6−kw，默认 .30 → 完整 base 四元组）；`cleaner._composite_weights()` 是评分与 D 行 `sw=` 的共同来源；`_trim_record` 不再驱动旧 LMS。旧 `SCOREW`/`ScoreWeights`/bandit 代码及测试断言全部删除，无残留。
- 回归 1255 全绿（删旧断言、留新实现守卫）；`version_audit --strict` OK。改动不改目标/AIMD/margin/fast-track/安全门/PF 尺。

### 6.0.183 AD-2b 入场提前：i≥i_max → i≥i_max−0.15
- 证据（6.0.181，77 窗）：i 首次显示≥0.85 在 w47，首次到1.00 在 w59，首个 cq 到 w60 才出现；w60 后共 3 轮挑战、14 窗 active（w60–64、w68–72、w74–77），best 42.0→41.9。不是“永远不可达”，而是入场被拖到最高强度。
- 改动：AdaptiveController.CQ_I_GAP=0.15；入场条件 i >= i_max − CQ_I_GAP（full 0.85）。只改时机；5窗挑战、target−1、坏窗取消、冷却、gstreak 条件均不动。
- 预期：首个挑战应更早发生（i 首次到0.85而非等到1.0）；需随后真机窗验证是否影响 best/B/pct/ui>150，若无益或增尖峰则回退 1.0。

### 6.0.186 只读诊断补强：ft 流量三数、psx 每窗流量、ly 当前低产线
- 问题证据：6.0.181 的 77 窗 ft 第一值合计820/非零73窗，而第二值只有 w7=2。第二值原为 len(_fast_track) 的报告时残量，不是当窗 fast-track 候选；无法算命中率。ps=17/24/… 是库存快照的累计和，不能回答每窗新评估/负分/冷却流量。low= 只有事件数，看不到 AD-4 当前实际低产线。
- 6.0.186 只读改动（不改判定/阈值/评分/排序）：ft=本窗 fast_retrim 成功数 / 实际调用次数 / fast-track 新增候选数（三数流量，累计计数器做窗差分）；psx=本窗 [PROCSCORE.record 调用次数, 负分次数, 新进入冷却次数]（flow，库存 ps 原样保留）；ly=当前 low_yield_bytes(mode) MB（D 行尾）。
- 回归 1257（新增2条）；不改策略、不加计时器、不改安全门。

### 6.0.187 AD-3 终局补全：kw 也固定 .30，删除无消费的 EFIS composite_kalman_w
- 发现问题：6.0.182 恢复了 EFIS kw/tw 读取，但 6.0.186 首窗实测 sw=0.35/0.20/0.20/-0.15（EFIS 状态残留值），不是完整 base 四元组 .30。且 `composite_kalman_w` 自 6.0.180 bandit 覆盖后已无实际消费，仍留在 EFIS 参数面是死旋钮。
- 改动：`scoreweights.SortWeights` 四元组全部固定 `(0.30,0.20,0.20,-0.15)`；cleaner 不再读 EFIS kw/tw；从 `core/efis.py` PARAMS/白名单/诊断/PARAM_CN 移除 `composite_kalman_w`（PARAMS 10→9；白名单 normal9/deep8/full7/extreme2；状态仍 v6，旧状态未知键加载时被忽略）。D `sw=` 与评分同一静态源。
- 回归1256 全绿（PARAMS循环少1条）；这是彻底“永久回 base”，不再残留无形变参。其他 EFIS 参数面不动。

### 6.0.188 AD-4 下限修复：1MB → 原固定值×0.5（full 8MB）
- 证据（6.0.187 前35窗新 ly= 诊断）：ly 实测 3.0–16.0MB、中位7.5，1.0×EWMA 随小释放/0值塌到3MB；同期 low均2.71、cd均11.37s（6.0.181同35窗 low1.37/cd6.31）。低产线过低下低产判定/退避增多。
- 改动：low_yield_bytes 下限 max(base×0.5, min(base, 1.0×gain_ewma))；full 8–16MB、其它模式32–64MB；样本<5/ewma0仍回原base。这是唯一参数改动，不改冷却倍率/上限/over规则。
- 验收：6.0.188真机 ly 应永不<8（full），low/cd应较6.0.187回落且B/pct不劣；若无效则回退到AD-4 v1/v2并记账。回归1257。
### 2026-12-22 full 终局分析（只读提案，未动代码）
- 产出：docs/full-freeze-plan.md（全链路、A=6.0.181 77窗 / B=6.0.188 34窗证据表、去赘肉候选、冻结参数表、变更门槛、回退）。
- **有用**：主轮 L2、每轮 L3（A77/77、B34/34 窗）、full sweep（A命中20.7/释放250MB，B28.1/431MB）、回弹二轮（A27窗/B14窗）、target（A811次/B236次）、shell、fast-retrim（B ft 607/782/591）、PROCSCORE（B psx1451/998/21）、pfcost、固定SortWeights、ADAPT/iv联动、动态target、mg 2.0–2.5。
- **多余/最优先删**：WS-FREEZE全残留（policy全None；111窗 frz0/fzrel-/fzskip=modeoff；cleaner约150行+judger判据+D三字段+旧测试）；ADAPTIVE_POLICIES.decay 死键无消费。AD-8 sweep容量 avail//8 与时间预算在A/B全窗从未截断（pick==cand、try==pick/hit）→可简化回固定2GB/.75s候选，但需批准+同相位AB。
- **存疑/冻结不扩**：AD-4 6.0.188 ly8–16（中位8.1）但B low2.41/cd10.85仍高于A1.77/6.52；AD-2b B前34/41窗 i最高.84 cq全0（6.0.187 w33起3窗曾触发）；AD-6半衰期活跃但净收益未证；AD-7 sweep CPU/act门111窗0命中、IO门B仅3次；分层刹车111窗无ui>150未触发（安全阀保留）。
- **EFIS full（L A83行/B21行）**：pid_kp .45/.55→当前.45下限；pid_kd .25/.30；cooloff 120/150/180；learning_rate 全.10下限；anchor_margin 全.05下限；cpu_gate全3下限；io_gate全1下限；deepen_theta全.6默认且full无消费；layer3_agg_gate full无消费。建议full冻结值 kp.45/kd.30/cooloff150/lr.10/anchor.05/cpu3/io1并停止full自动调参（需用户批准）；不删消费代码，不改normal/deep/extreme。
- **代码/文档冲突（只报告）**：现行 modes.py 与回归都 full.target_b_first=True（低产只看释放，over不计；旧spec说仅extreme—以代码+测试为准，请裁决改文档/代码）；can_trim full跳过CPU/IO/活动但_trim_precheck→execution_allowed仍检查；旧spec与handoff/workstate有6.0.084/187旧值。
- **门槛**：新证据需同相位（自适应判相B均|Δ|<3）至少30+30窗（或≥60并分相）、B三列/pct/ui>150=0/闭合不降、回归1257全绿、version_audit strict、重建后full≥30窗只确认能力不降。基线旧exe 6.0.188/3eae683，不迁移学习状态；不改安全门/裁决；不push/发布。
### 2026-12-22 6.0.190 full 冻结首批落地（用户批准范围 A–D）
- A：删除 WS-FREEZE 全链残留——modes.WS_FREEZE_POLICIES/get_ws_freeze_policy、cleaner `_auto_freeze_*` 全部状态/调用/方法、judger `_auto_frozen_pids` 判据、engine D 行 frz/fzrel/fzskip 与 sweep block 的 frz；旧行为测试删除，改为负向守卫。grep core scripts 的 `auto_freeze|WS_FREEZE|fzrel|fzskip` 零命中。
- B：删除 ADAPTIVE_POLICIES.decay 死键（四模式）。
- C：full 的 EFIS 冻结——新增 FULL_FROZEN_PARAMS={pid_kp:.45,pid_kd:.30,cooloff_base:150,learning_rate:.10,anchor_margin:.05,cpu_gate:3.0,io_gate:1.0}；MODE_DEFAULTS[full]=该组；MODE_TUNE_WHITELIST[full]=[]（不再调参）；旧状态加载时 full 非白名单参数归一为冻结值；normal/deep/extreme 原样。
- D：full.target_b_first=True 是6.0.142既定行为（full与extreme均B-first，低产只看释放量不看over）；full门分层：can_trim跳过时间门但_trim_precheck→execution_allowed仍查CPU/IO/活动，保留复检；WS-FREEZE永不复活条款保留；handoff/workstate旧值随后更正。
- 回归 1256（删旧WS测试、留负向守卫）；version_audit --strict OK。未做：sweep容量/时间预算、AD-4/AD-2b调参、新自适应、安全门/D4-L1.3。




### 2026-12-22 6.0.190 full 复验 + extreme 体检（只读）
- full 6.0.190 第二段218窗：全闭合/无异常/无旧frz；B40.08/39.67/40.68、pct40.29、freed261.8、ui中位18/mean45.5/p95 175、>25 56/218=25.7%、>150 12；L109行全固定冻结值、sw唯一。**UI门未过，不正式签“冻结生效/能力不降”，保留冻结代码待复验或用户裁决。**
- extreme 6.0.190 189窗（18:48–21:57）：B22.07/20.20/25.10、pct23.75、freed2299.7、tx8.76/2236.9MB；ui中位74/mean126.3/max2014、>25 175/189=92.6%、>150 38；全部closed/pending-无异常；sw唯一无arm/frz；ft活跃、ly恒64、mg到3顶格48窗、i多为.20顶底、cq全0；EFIS2项learning_rate/cooloff变动。
- **extreme 发现**：AD-2动态target把裁决的target20抬到最高29（需用户裁决是否恢复固定20）；AD-2b永不触发(cq0)；psx首窗负值系6.0.186 `_psx_prev_diag` 未按模式隔离的仪表缺陷，建议下一版只修观测；UI严重越线，按裁决不保护前台不得擅改，extreme暂不签能力不降。详见 docs/extreme-freeze-plan.md。


### 2026-12-22 审计重判 + 6.0.191：只修 psx 仪表；extreme 自适应不删不调
- **重判（覆盖上条 extreme 记录）**：撤回“extreme target20被AD-2抬高=冲突/要恢复固定20”；20是ModePolicy base不是用户裁决性固定值，AD-2对extreme同样把best+0.5夹[20,30]（full30→42同理），实测pct23.75>20说明抬到可达水位是本职。**不改target/AD-2。** AD-2b cq全0(i最高.50)属休眠保留；margin(峰值3.0×48窗)保留作极端抖动松油门；AD-4 ly=64是EWMA≈262MB被base上限64夹住→标“待验：可去掉上限”，本轮不改也不删；extreme不保前台是既有裁决，UI高只记录不能签不劣化，非bug。
- **6.0.191 代码（仅观测）**：engine D 的 `_psx_prev_diag` 从单值改为按 mode 的 dict：`_psxmap.get(mode,(0,0,0))`→计算差→`_psxmap[mode]=_psxf`；full→extreme切换首窗不再用上一模式累计，首窗 psx 从负值回归正常。不改判定/阈值/安全门/任何模式设置。回归1257（+1断言）。
- full 6.0.190 UI门未过仍“待复验”，本轮不重签；继续按原门。


### 2026-12-22 深夜：6.0.191 extreme 88窗复核（仅仪表改动后）
- 6.0.191 extreme 88窗（22:12:45–23:40:07，全部 closed=1/pending=-、无异常）：B 21.96/20.16/25.14、pct23.72、freed2329.7MB/窗、tx9.16次/2105.4MB；ui中位21ms/mean68.7/p90 117/p95 217/max1538、>25 27/88=30.7%、>150 7窗（152,1538,217,692,153,756,539）。
- **psx 修复验证通过**：88/88窗三值均非负；首窗 psx=56/36/5，和792/476/67（负60.1%/新冷8.5%）；库存ps负57.7%/冷31.2%。行为量与6.0.190 extreme近似（B/pct/tx）；UI数值较睡前段低，但只改了仪表，差异归因负载/相位，不得说成修复带来提速。extreme仍不保护前台按裁决；未签不劣化。L44行 learning_rate .40–.55、cooloff120/150 仍在动；i .20–.57、cq0、ly64、mg2.0×70/3.0×10、ft活跃。


### 2026-12-23 00:31 6.0.191 切回 full 的 49 窗复验（只读）
- 切片：6.0.191启动后先90 extreme窗，随后切回full 49窗（23:43:09–00:31:23）；49/49 closed=1/pending=-、无异常；无arm/旧frz，sw唯一0.30/0.20/0.20/-0.15；L24行7个EFIS值全部固定为full冻结值；ft/psx/ly（8–16）正常，psx 49/49非负（和1827/1284/24→负70.3%/新冷1.3%）。
- B34.41/33.78/35.06、pct34.80、freed466.0MB/窗；sweep候选/尝试/命中25.3、释放132.4MB；tx10.82/85.8MB；low2.04/cd6.57；ps负52.9%/冷29.5%。ui中位15ms、mean20.8、p90 18、p95 19、max265；>25仅1/49=2.0%；**>150 1窗（w47 00:29:22 ui=265）**。
- **结论：结构与水位方向通过，但预注册硬门 ui>150=0 被 w47 一窗破坏，仍不能正式签“冻结生效/能力不降”**；该窗 l2=8/sweep26命中/释放609MB、前一窗15ms后一窗15ms，无法归因，按规则只记待复验；与6.0.190 full218窗相比UI显著较低但负载相位不同不算修复效果。full参数/行为未改。


### 2026-12-23 00:51 6.0.191 full 终验：新增19窗合规，正式冻结生效
- 累计 full 68窗（23:43:09–00:50:29，同6.0.191启动段；全closed/pending-、无异常、无arm/旧frz、sw唯一、ft/psx/ly全有且psx全非负、L完整参数串唯一为full冻结7值）。
- 前49窗：B34.41/pct34.80，ui中位15，>25 1/49，>150 1窗(w47 265ms)。**新增50–68窗（00:32:23–00:50:29，n=19）**：B36.65/35.89/37.58、pct36.79、freed678.4；ui中位15/mean20.2/p90 46/p95 71/max71；>25 2/19=10.5%，**>150=0（不合规次数0<1）**。
- 用户2026-12-23 00:51新口径：新出数据不合规次数<1即合格（可能负载自身）；据此新增窗过门，**full 正式标记「冻结生效」**。累计68窗B35.04/34.37/35.76 pct35.35 freed525.4，ui中位15/mean20.6/>25 3/68=4.4%/>150 1（旧w47，已按新口径归为负载噪声）。
- 冻结后仅在新证据下、经用户批准、同相位A/B≥30+30且B三列/pct/ui>150=0/>25不升才准改；full立即冻结现状不改代码。


### 2026-12-23 00:53 extreme 优化提案（只读，不动代码）
- 产出 docs/extreme-optimization-plan.md：现状/裁决、候选C1–C8逐项含机制/数据/理论/单改点/预测/风险/预注册/回退、优先级与数据量。
- 重算 6.0.190 extreme 201窗+6.0.191 90窗（291）：AD-2 target>25 22窗(7.6%)、max29；相位重置19次（8次抬高旧best、9次降低、2次从无到高）；mg3.0 64窗(22%)；i=.20 旧段83%；ly64恒。
- 首选 P1 C1：extreme相位重置不把best写成当前高pct（建议best=None，仅extreme）；次选 P1 C2：extreme-only max_mul 1.25（cap25）；两项互斥分版本。P2：AD-4去上限先算显示EWMA远超64、近似重放会约半数tx变低产→高风险暂不试；AD-2b休眠保留；margin方向是更早触发非松油门、无证据不改；EFIS2参有用但收益未证；i地板只影响cooldown_mul1.165、agg强制.8所以继续调i无益。UI/裁决不改。
- 数据门槛：30窗只初筛；C1/C2需≥60+60同相位且事件覆盖（C1基线≥5次向上重置；C2各≥10个cap绑定窗）否则延期；预注册B/pct/UX/tx指标与回退。只写文档未动代码/参数/版本。


### 2026-12-23 6.0.192 extreme target 两边界打包（用户裁决 C1+C2，整包）
- C1：`AdaptiveController.update` 相位跳变（|Δpct|≥3，实际pct用B均）对 extreme `best=None`，不再把当前可能高pct写best；下个好窗重学。normal/deep/full 仍 `best=当前pct`（full冻结不动）。
- C2：`TARGET_DYNAMIC_EXTREME_MAX_MUL=1.25`，`target_for`仅extreme `hi=base×1.25`（cap20→25）；其他模式仍1.5（full30→45）。AD-2结构/AD-2b/margin/AD-4/EFIS/i_min/base20/裁决设置全部未动。
- 回归1260（新增C1 extreme best=None target回20、C1 full仍45、C2 extreme cap25/full45）；version_audit OK。**效果未评：旧数据只作基线；本轮未宣称收益。** 预注册：同相位≥60+60窗、baseline≥5次向上重置、cap绑定各≥10窗；target分布/均值、tx/freed、B/pct、ui、low；若ui或low恶化整包回退。前版备份6.0.191 commit3386edb/exe FE5266…；6.0.192 build 32c52e2 / exe10,495,832 B / 5E6AA49A…4A0D89E1 已构建。


### 2026-12-23 01:49 6.0.192 extreme 睡前参照（45窗，无结论）
- 45窗全部闭合无异常；target均值22.49/max25/>25=0；B23.43/20.98/27.22、pct25.58、tx8.44、freed2863.0、low合计2、ui中位24/mean130/max3059/>150 5/45=11.1%/>25 19/45=42.2%。与6.0.191 90窗基线相比B/pct更高、tx更低（与预测相反）；但候选仅45<60，且baseline严格向上重置2<5、cap绑定2<10，预注册门槛未满足；仅参照，不判失败/成功、不签效果、不擅自回退。待明天补数据/用户决定是否补基线或修订门槛。


### 2026-12-23 23:26 6.0.192 extreme 累计复核（6.0.193更正）
- 三段：PID26388 46窗（01:04–01:49）+PID5896 195窗（12:44–15:58）+PID8312 6窗后再增；累计247→253窗，全closed无异常；日志跨.log.1/current轮转，两次重启无崩溃堆栈。
- 长段195：B22.11/20.28/25.18、pct23.82；ui中位74/>15023.6%/max2663；target均20.34、>25=0%；tx8.70、freed2262.8。baseline 6.0.191 90窗：B22.05/pct23.84/ui中位21。**主门未过：B +0.067、pct −0.023（需≥0.5pt），无压缩收益。**
- **UI判断更正（撤回上版“UI明显恶化/护栏破”）**：6.0.191 90窗的ui中位21是深夜相位异常好值；同相位6.0.190 201窗 ui中位75、>15021.4%，与本段74/23.6%基本一致，不能称UI明显恶化。先前拿深夜相位当阈值判护栏破属相位错配。
- 预注册前提未满足（向上重置2<5、cap绑定2<10、同相位60+60未建立）→**探索性负向，不写正式判失败**。回退理由=**主门没有收益（无收益的改动不留）**，不是UI。

### 2026-12-23 深夜追问：连续2–3轮优化量只有几十MB = 自适应暂停正常结果
- 证据（6.0.192 extreme三段）：freed<250MB 的18窗全部 tx=0/0 且 tb 含 adapt；全部 tx=0/0 的21窗 tb 均为 adapt。低窗连续段主要2–3轮：PID5896如w8–10(83/123/111MB)、w20–21(30/65)、w50–52(31/59/118)、w76–77(29/87)、w119–120(14/85)、w151–152(22/67)，另w5(103)、w195(30)；PID8312 w5–8暂停多轮(145/1188/1615/180)。其余正常窗median约2360MB、tx约9次。
- 机制：ADAPT.update 当 extreme ui>bad_ms300：nbad1→i×.8+sweep_pause120s；nbad2→i×.5+target_pause120s；nbad≥3→i×.5+all_pause180s。TargetController.tick 在pct>trigger且不drag时若 ADAPT.target_paused(mode) 为真，记 tb(adapt) 并跳过 request_target；因此下一/后几窗无target事务(tx=0/0)，只有L2残余proc/reclaim几十MB。典型触发：PID5896 w3 ui2663→w4 476→w5后暂停；w7 433→w8–10暂停；w19 1043→w20–21；w49 644→w50–52；w75 587→w76–77；w118 530→w119–120；w150 306→w151–152；w194 1468→w195。PID8312 w2 619/w4 361/w5 728连续坏窗→w5–8暂停。
- 正常恢复：暂停计时到期后下一窗恢复tx/清理；暂停窗low=0/cd=3、不记为低产，因此不会污染AD-4低产EWMA/冷却；i触底是保护动作，不是失败。低量窗无异常关闭、无漏数据；不是前端/随机故障、不是C1/C2副作用（机制既有，所有模式按各自阈值；extreme bad300更宽）。


### 2026-12-23 6.0.193 正向回退 6.0.192 的 extreme target 边界调整
- 原因：C1+C2长段195窗主门无收益——B22.11 vs baseline22.05（+0.067）、pct23.82 vs23.84（−0.023，未达≥0.5pt），tx8.70↓、freed2262.8↓；target均值20.34↓/ >25=0%说明机制确实生效，但没有压缩收益。无收益的改动不留。**非UI原因**：6.0.19190窗ui中位21是深夜相位；同相位6.0.190201窗ui中位75、>15021.4%与6.0.192长段74/23.6%基本一致，不能说UI明显恶化/护栏破。预注册前提未满足→探索性负向，不写正式判失败。
- 正向回退：core/adaptive.py update相位分支恢复所有模式 `best=float(pct)`；target_for恢复统一 TARGET_DYNAMIC.max_mul=1.5（extreme cap回30）；core/modes.py删除 TARGET_DYNAMIC_EXTREME_MAX_MUL；删除6.0.192新增3条C1/C2断言，回归回1257。其他（D4-L1.3/ignore_operations/global/B-first/base20/AD-2b/margin/AD-4/EFIS/i_min/full冻结）未动。
- 6.0.193本地构建/换dist/重启；CHANGELOG 192条标已回退、193新增「回退了 extreme 目标边界调整」。此后不再对extreme动参数；full冻结不动。

- 6.0.193构建：feat f0a3b66→build e329f69；exe10,496,294B/8A5E5EF9D8E0F866AC9945102E9CD633B177C446A444977644082C07CB2EB1B1；prev50=6.0.192；23:38:13 PID24832 v6.0.193.beta启动，首窗closed=1/pending-/target20/ui1812/949，无异常。


### 2026-12-24 6.0.194 UX P0b 只读探针（不改清理/调度/动画）
- 新增 core/uxprobe.py（单调里程碑/事件n,last,max,sum；无线程）、scripts/ux_probe.ps1（外部只读采样）；GUI加启动/呈现/唤醒/点击/设置/语言/图表/刷新打点，D尾部加ui25/ui150/uiw，旧ui义不变。仅观测；回归1260、vstrict。
- 6.0.194启动首测：entry→ui_built927ms→present_done1562ms→first_window61837ms；首4窗D ui 632,88,158,16（median123/mean223.5），ui25合计9/ui150合计3，全闭合无异常。物理解释只记观测，不宣称提速。
- 事件：首present_prepare180.3/present_total422.2ms；一次tray唤醒wake_to_start188.8/wake_to_done440.8ms；chart_draw首窗max41.9后继1.8–4.8ms；refresh_mem max24.7首窗后继≤12.8ms；settings/language/click_optimize尚无样本。外部20s visible-extreme：CPU4.116%单核均/max16.878、WS均11.0/private32.06MB/threads23/handles362；与P0点测同量级、非idle非A/B。详见docs/ux-audit-p0b.md。


### 2026-12-24 UX P1 · 启动/唤起测量与H1失败回退（清理参数未动）
- P1-a：10次6.0.194启动中位 ui_built727.5→present_done1245ms（p952039/max2039）；startup present_prepare中位156.5/max180、present_total407/429；10次唤醒wake_to_start中位236.7/p95249.8（从出队起，不含轮询）→其实值≈present_prepare，P0b H1“188.8≈250轮询”推断撤回。
- 6.0.195只读加队列入队ts与tray_queue_wait_ms：旧250ms轮询下n10 mean69.9ms/max102.3ms。6.0.196试用 _tray_enqueue 内 root.after(0,_poll_msg_queue)（唯一行为改，保留250ms后备），同条件触发托盘消息后于01:04:27出现WER BEX64 ucrtbase 0xc0000409崩溃，watchdog --restored重拉。安全不可接受→6.0.197只删after0（保留队列时间戳探针和250ms轮询），代码回6.0.195功能面；回归1261/vstrict；启动PID19268正常首窗。未做idle CPU/after数字/H2-P1c。


### 2026-12-24 UX P1-c present_prepare细分（只读，6.0.198）
- `_present_window`内加11个只读lap。6.0.198 n10（启动1+外部恢复9）：present_prepare mean207.5/max262.5；**pp_force_update_ms(root.update强制真实首帧) mean127.8/max159，占61.6%最大**；deiconify_idle27.7、flags_withdraw15.6、center5.4、日志准备5.6、refresh状态1.5、chart_prepare≈0、schedule0，未计after16等23.4。
- 最大子段是18.9首帧真实paint保护（回归5469/design invariants §三）；候选root.update→update_idletasks因触不变量未构建/未改，工作区回6.0.198原始语义。**无after数字，不宣称收益**。报告docs/ux-audit-p1c.md。


### 2026-12-24 UX P1-d 未归lap+次级段细量（6.0.199；6.0.200候选无改善回退6.0.201）
- 6.0.199只读：uxprobe事件加逐样本med/p95；`_present_window`加pp_delay_start_ms(deiconify/center overlap call子段)。n10：present_prepare mean211.1/med211.2/p95242.4；pp_delay_start mean21.0/med18.8/p9529.2，原未归23.4≈16ms等待+抖动，lap总和+delay≈总。
- 次级：pp_force_update不可动 mean134.4/med138.8/p95181.8；pp_deiconify_idle总27.2(med24.9,p9549.5)，拆call16.1/idle余11.1；flags_withdraw15.6/med17.6/p9520.6；center4.3；flush4.4(启动一次)；preparelog2.0；其余≤1.1。最大deiconify总桶涉首帧布局必需；未动。
- 候选6.0.200仅`_present_window`对state in(withdrawn,iconic)跳过重复alpha+withdraw；n10 after flags15.2 vs15.6、present_prepare216.1 vs211.1（无改善），回归1263无崩溃→按规则回退6.0.201，无行为改动；exe3771521C…35A7010。未动root.update/动画/清理；未做idle。详见docs/ux-audit-p1d.md。


### 2026-12-24 UX P1-e 启动前半段细分（6.0.202–204 只读；无行为改动）
- 6.0.202：显式import段计时+UX|imports；init状态里程碑。n10启动：entry→init121 median/p95482(max outlier)；runtime→tk75.5；tk→learner18；learner→efis1；efis→sniffer0.5；sniffer→engine1；**build_ui median518 p95705 max705**；ui_built→tray6.5；tray→watchdog7；watchdog→init_done67；run→hosts32；presentbegin→start188.5；start→done250.5。imports合计中位81：core_engine_cfg37.4、stdlib_tk36.5最重，其他≤1.2。
- 6.0.203 build_ui n10区块：**buttons median423.8 p95492.2 max492.2 mean405.7（61.6%）最大**；logchart mean179.1（27.2%）；mem35.3；mode29.4；stats9.6。6.0.204 `_add_tip`细分n14合计0.0ms→ToolTip/tr非成本，bu_buttons为原生ttk按钮创建/pack。最大可动若改需延后/删首屏按钮或改布局→违功能/首屏不变量，故本轮无行为改动、无after；只增观测。最终6.0.204 exe10,507,448B/36367DC5…0BCE467；回归1266/vstrict；未做idle。


### 2026-12-24 UX P1-f 逐按钮归因（6.0.205观测；6.0.206 GC候选无改善回退6.0.207）
- 6.0.205 n10：btn_opt_create mean145.0 med142.7 p95162.2；btn_log_create222.4 med220.1 p95247.2；其余6个create4.0–13.7ms。二者合计367.4ms≈bu_buttons mean394.1的93%。all pack≈0；tip_add14次/启动sum0；hover总0.3–0.4ms(style init/setup8/bind8≈0)；_build_ui无Style新实例/measure。**未发现重复贵调用**。
- 假设自动GC：6.0.206仅_build_ui期间gc.disable/finally enable（不改UI/顺序）；after首启opt160.2、log226.9、bu_buttons413.9均未下降→无改善回退6.0.207；回归1267/vstrict，exe0D27D644…D7FB9DB3。未拆bu_logchart；未做idle。


### 2026-12-25 UX P1-g btn_opt/btn_log异常构造差分（只测，无产品改）
- 最小Tk每场景10新进程：原序opt97/log146.6；单独opt89.4/log230.7；纯文字两者3.2且全纯文字序列无尖峰。换序：log第一233 then opt第六2.8；opt最后3.6、log最后10.1；第1/约第6个带emoji标签接走慢点→不属按钮身份。configure plain→emoji 仍84.5/212.3ms。归因含emoji文本字形Tk字体fallback，非Style/measure/hover。无非视觉改法；不改源码、不bump、无after。P1收尾。


### 2026-12-25 P2主事件循环只读审计（无代码改/无bump/no after）
- D 773(full410/extreme363)：full ui中位18、>25窗129(31.5%)、max280；extreme中位93、>25 257(70.8%)、max2048。full高窗与full_sweep同秒但sweep每60s全窗都有→只是背景关联不能改清理。
- 现有refresh_mem n3549 mean2.0 max282.2；UX窗236/776 max>25；与ui同周期相关但含startup/wake/render/tray未拆。tick_mem300隐藏已不采样但仅空检查；poll250/watchdog/typewriter未单独测。无证可安全降→零改、无after；下一步只读拆refresh/tick/poll。docs/ux-audit-p2.md。


### 2026-12-25 P2-b主循环细分（6.0.208只读）
- refresh first n3 total<0.3ms；steady n12 sum20 mean1.67 max5.1：getmem≈0、tray sum16 mean1.33 max4.7（已有缓存/同值跳过，不能再改不改视觉）、render sum3 mean0.25。此前refresh max282属非稳态，不是稳态尖峰。
- tick_mem_bar n194/60s sum71 mean0.366 max1.5；poll n234 sum14 mean0.06 max0.8；typewriter n171 sum9 mean0.053 max0.2。合计≈114ms CPU/60s=0.19%单核，改动无收益且会改时点→无代码改。idle visible/full 20s avg CPU1.783% onecore, max6.182, WS13.39MB, private32.16MB。


### 2026-12-25 P3交互控件只读审计（无代码改/无bump）
- 现有自然：settings_open n1 105ms(max105.3)；click_daemon n38 mean1.29 max2.9；hover_hook n15 mean0.07 max0.5（只绑定，不是逐帧）；tip_add253≈0（只构造）。language_switch/click_optimize/右键菜单/排行/滚轮拖动等 n0。chart_draw344 mean8.42 max588含启动/入场不能当交互。
- n1不能定分布；未人为注入交互。无“最大且可安全改”候选→零代码改/no after。下一步需用户同意开发态生成settings/语言重建/hover帧/Tooltip样本。报告docs/ux-audit-p3.md。


### 2026-12-25 P3-b 隔离开发态采样未完成（无代码改）
- 未建立临时Tk harness，未取得settings/lang/hover/Tooltip等n≥10样本；不编造数据。需复制core+gui到临时目录、改SINGLE_MUTEX_NAME/stub init_runtime等后再做。仍6.0.208。


### 2026-12-25 P3-c最小隔离harness成功（n10四项，无产品改动）
- 复制core+gui到%TEMP%\mw_p3c_iso，patch init_runtime/mutex/watchdog/tray-hotkey，root.withdraw；临时config只写iso，结束后清理。
- settings_open n10 median47.87 p9574.48 max74.48；language switch68.15/78.53/78.53最大；hover Style.configure0.00155/0.0151/0.0151（仅核心调用，不含整个tween）；Tooltip _show4.53/5.33/5.33。无安全单点改法→无代码改/after/bump；可选菜单排行未测。


### 2026-12-25 P4 idle CPU线程归因（6.0.208只读，无改）
- visible/full20s线程CPU合计1.921%单核：Tk主线程TID25480 0.845(44%)、Thread-4(_dae_supervised)0.768(40%)、memwise-memory0.154(8%)、emergency0.077(4%)、reclaim0.077(4%)，其余0。前两条84%。OS最小化后2.0%总未降（非tray）；真正tray/extreme未采。20sWS15.49→15.71MB,private37.31不变,handles389→391,threads29。最大两线程降即改节奏/清理/线程→不可动；无改noafter。


### 2026-12-25 P5细节审计/P6总收尾（无代码改）
- P5静态核对DPI/i18n/主题/键盘/几何/动画/单位，无经证实的低风险缺陷→不改。docs/ux-audit-p5.md。
- P6 docs/ux-audit-final.md 汇总P0→P5：无验收后性能收益；不可动成本：首帧root.update128–134ms、deiconify必需idle、emoji字体fallback、engine/worker idle约1.92%单核(84%Tk+daemon)。未采：true tray/extreme/5min、菜单排行等。6.0.208/回归1268/vstrict/CHANGELOG208。


### 2026-12-25 6.0.209 用户授权去按钮emoji（唯一视觉改动）
- 8个主按钮纯文字（优化/守护/停止/排除/设置/学习日志/游戏模式/进程排行），i18n旧emoji键删、纯文字键翻译；2测试同步；非按钮emoji不动。同版本before/after n10：build_ui med467→441(-26/-5.6%)、ui_built723→689(-34/-4.7%)、present_done1246→1206(-40/-3.2%)，p95小幅降；未掉200–370。旁证btn_opt145→88.4、btn_log222→142.1（n1）。保留改动，无追加硬改。docs/ux-audit-p6-emoji.md。


### 2026-12-25 6.0.209残余emoji只读排查
- _build_ui实际渲染Label/控件无emoji；仅19处⚠在tooltip文案（_add_tip不渲染，tip_add≈0），删它们启动收益≈0。残余opt88.4/log142.1（按钮已纯文字）不是emoji；假设被源码/实测否定。无代码改。报告docs/ux-audit-p6-emoji-b.md。


### 2026-12-25 6.0.209逐按钮after n10
- opt145→2.4 mean, log222.4→4.7;其他0.3-5.9max6.4;按钮尖峰解决。bu_buttons med390.7→21.6。bu_logchart median179→452.9成新大项；强线索_LOG_ICON_PROBE被font.measure触发字体回退。无改。docs/ux-audit-p6-emoji-c.md


### 2026-12-25 P6-emoji-d font.measure验证
- 同Consolas9 n10新进程全串measure中位363.2ms max456.2，首个⚠112、🎮203ms级两段回退；maxw16→slot20。ASCII w00+6在100%DIP匹配20，但150/200%少1/3px不能用于高DPI。提案仅文档：按字体签名/DPI磁盘缓存slot值，首次仍付，后续省约360ms；本轮不改。


### 2026-12-25 6.0.210字体度量磁盘缓存（已批准）
- _log_slot_px按key(fontfamily/size/weight/slant/underline/overstrike,dpi,scaling,probe FNVhash+len)读data/memwise_fontmetrics_cache.json；校验maxw/slot完整性后返回，miss/坏→measure原串并原子写。实际200%DPI maxw25→slot29=原公式；未改视觉。
- 空缓存首启build_ui501/ui753/done1296ms仍慢(写缓存)；有缓存n10 median build_ui14(441→−427/−96.8%) ui_built247.5(−441.5) present_done792(−414)。回归1268/vstrict；exe10513718B3B98B01F…D780D81F。


### 2026-12-25 P1-h缓存命中后启动n10（只读）
- 6.210有缓存：build_ui med14 p9587；imports→init102(engine+config30.95,stdlib29)；runtime46;tk62;state21.5;ui→tray6;tray→watchdog5.5;watchdog→initdone60;hosts57.5;presentbegin→start173;start→done235。空缓存首启另501/753/1296。无可证安全单点→无改/noafter。


### 2026-12-25 UX轮最终收尾（6.210）
- watchdog→init_done60只读清点：安全权限/自启清理/可选更新/poll_msg_queue/协议/可选守护排程皆必需，无安全单点→不改。docs/ux-audit-p1h.md。
- 最终 docs/ux-audit-final.md：唯一主要验收收益6.210缓存步 present_done1206→792中位−414ms；6.209去emoji为−40ms（build_ui−26/ui−34），总6.208→210 −454ms不重复加。不可动：首帧/deiconify/动画/线程idle/语言设置重建；未采tray/extreme idle/5min/菜单排行等absent。此后UX须用户批准+n10同条件+不动红线。无代码改。


### 2026-12-25 6.0.211 tooltip重写第01条
- 用户定稿逐字替换内存条tooltip，i18n中英/旧键同步；旧文案code/i18n/tests0；回归1268/vstrict。
