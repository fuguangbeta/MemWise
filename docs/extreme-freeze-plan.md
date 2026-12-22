# extreme 体检与冻结候选（只读分析 · 6.0.190 基线）

> 2026-12-22 22:00 · 只读分析，不改代码/参数。基线 6.0.190.beta（HEAD 8dc40f6，exe 10,494,516 B/1ECE…）。
> 数据：6.0.190 extreme 连续段 189 窗（18:48:33–21:57:27，之后日志仍在增长；全部 closed=1/pending=-、无异常日志）；full 6.0.190 第二段 218 窗另案。
> 结论先行：**extreme 实测感知代价极高；且 AD-2 动态目标把裁决的 target20 抬到最高29、AD-2b 从未触发、psx 首窗出现负流量（仪表缺陷）。现不应把 extreme 冻结为“能力已确认”；需用户裁决是否先纠正 target20/仪表，再决定继续/改用更稳模式。**

## 1. extreme 全链路（现行代码）
1. 入口/编排同 full：固定报告 tick、main→base→target；extreme 强制忽略 clean_operations、无游戏模式/不保护前台、强制 Combine、可 global；gap 也走 full 守卫；每轮 L2+L3；**不跑 full 后台 sweep**（D sweep=0/block=- 属模式设计，不是死）。
2. 判定：_guard_for_mode(extreme)=full；can_trim 对 full guard 跳过 CPU/IO/活动/锚点/回弹；foreground_protect=False 且 ignore_operations=True；硬保护/自身/系统核心/never/ws_cap 仍留。
3. 执行：full/extreme 强制 agg=FULL_AGG(0.80)；L2+L3；TargetController 1s；目标：global→(shell fallback)→modified→standby（配对 reclaim；global/shell 需 ws+modified）；target_b_first=True→只看释放量低产，over 不计。
4. 反馈：judger.check_feedback/pfcost/PROCSCORE.record/learner同源；ADAPT extreme init.5 step.05 streak4 good25 bad300 i_min.20 i_max1.0 cd_gain.55 clamp(.70,1.25) decay已删；AD-2动态 target=clamp(best+.5,20,30)；AD-2b 入场 i≥i_max−.15=.85；margin base2→max(3,1.5σrecent20)；AD-4低产线base64/floor32（但实测ly恒64）；EFIS whitelist extreme=[cooloff_base,learning_rate]；ERIS只展示。

## 2. 证据表（6.0.190 extreme 189 窗）
| 项 | 数据/消费者 | 判 |
|---|---|---|
| 闭合/账本/安全硬门 | 189/189 closed、pending全-、无异常；skip.core 125.3/窗、small 68.6、dir17.8 | 有用（结构），保留 |
| L2/轮次 | l2总578、mean3.04/窗、rounds6210 mean32.7；≥174/189窗有 | 有用（活跃） |
| L3/deepen | l3=189/189窗每窗1次、deepen总578 | 有用（活跃） |
| 回弹二轮 | rb候选6/189窗（0.03/窗） | 极低频，存疑但保留 |
| full sweep / AD-7/8/AD-10 sweep | sweep全部0、block=-，extreme 不走 full_bg_sweep | 非本模式机制，不评死；不启用新sweep |
| 目标1s+global/shell配对 | tx mean8.76/窗、合计1656次、释放422,776MB（mean2236.9MB/窗、freed mean2299.7） | 有用（活跃；不评价净收益） |
| fast-track/fast_retrim | ft 成功/尝试/新增=6604/9717/5416，189窗全非零、成功<尝试；ft字段活跃 | 有用（活跃），阈值存疑 |
| MemoryPriority/EcoQoS | prio D每窗有值；L prio累计增长；extreme无前台保护 | 有用/按裁决保留 |
| EFIS whitelist（2项） | L 95行：learning_rate 0.85→0.60（多档）、cooloff_base 90/120/150；其余 pid_kp.6,pid_kd.1,anchor.15,cpu8,io4,deepen.6 恒默认不调 | 两项有用(有变化/有消费)但收益未证→存疑；其余极简白名单保留 |
| ADAPT i | i=0.20×155窗(82%)、0.40×26、0.50×8；最高仅.50，从未达.85/1.0；bad_ms300；cd乘子影响冷却/间隔 | 有用（在动但多贴底）；AD-2b入场条件永不达→对extreme多余 |
| AD-2动态目标 | target分布20×35,21×12,22×83,23×18,24×14,25×16,26×3,27×2,28×3,29×3；随best/相位重置上升（目标base20） | **与“extreme目标20”裁决冲突：疑似越权放宽；必须用户裁决（建议extreme恢复固定20）** |
| AD-2b挑战档 | cq全0/0、active0；i max.50<.85 | **多余（永不触发）**可考虑extreme禁用/不计 |
| AD-9噪声margin | mg 2.0×102，2.1–2.9少量，**3.0×48**（触顶） | 活跃但高频顶格；存疑，不改 |
| AD-4低产线 | ly=64.0全189窗（不降）；low mean0.05 total9、cd mean3.02 max6；B-first只看释放量 | 对extreme基本不起作用→疑似多余；不改（已裁决B-first） |
| 排序静态权重 | sw唯一0.30/0.20/0.20/-0.15；无arm；ft/psx/ly存在，无旧frz | 有用（清晰） |
| PROCSCORE/ps | stock ps累计2825/1684/1030→neg59.6%/cool36.5%，末21/11/8；psx除首窗流量595/369/73→neg62.0%/newcool12.3%，冷却存量高 | 存疑：高负分/高冷却，需诊断，不盲调 |
| psx首窗 | 第1窗 psx=-3651/-2481/-43：`_psx_prev_diag` 未按模式隔离，切到extreme把上一模式累计flow当基线 | **仪表缺陷（6.0.186引入），建议下一版修：prev按mode存或切模式清** |
| 仪表结果 | ui中位74ms、mean126.3、p90 240、p95 416、max2014；>25ms 175/189=92.6%，>150ms 38/189（值见日志；末窗等） | **严重感知退化信号（extreme按裁决不保护前台；不擅改，需用户裁决）** |

## 3. extreme 冻结建议（暂不签“冻结生效”，需批准）
1. **最高优先裁决：target20**。现行 AD-2 对 extreme 生效且目标最高到29，违反 extreme 目标20的既有裁决语义；建议将 dynamic target/challenge 仅限 full 或给 extreme 固定20，需用户明确批准后才改代码；批准前只记录不翻。
2. **仪表修复**：psx 的 prev 改按 mode（或模式切换清零）；只改观测，不改判定；回归补切换用例。
3. **候选删减/冻结**：extreme 的 AD-2b cq 永不触发→可禁用（需批准）；AD-4 ly恒64→低产线可固定64（需批准）；EFIS 2项是否冻结为 learning_rate .60、cooloff_base150（当前L末值）需看稳定阶段数据，先不加新调参；其余安全门/global/B-first/ignore_operations/无前台保护按裁决不动。
4. **不使用 WS-FREEZE**；不新做 sweep 给 extreme；不把全链复杂度继续增加。
5. **验收门槛**：后续如需任何 extreme 改动，必须同相位（B均|Δ|<3）基线≥30窗+候选≥30窗；B均值/pct不劣、ui>150=0且>25占比不升、闭合/硬安全门不变、回归/vstrict全绿。现状 ui 远超门，**extreme 尚不能签“能力不降”**；是否继续在 extreme 运行应听用户（可回 full/等修复）。

## 4. 回退/备份
- 旧 full/current exe：dist\MemWise.exe.prev47=6.0.188；当前 dist 6.0.190 未改；本轮只读分析。任何 extreme 改动单独版本（下一版从6.0.191按CHANGELOG累计），先报批，checked_replace，回归/审计/重建后再验收。
