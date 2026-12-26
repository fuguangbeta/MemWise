# full 终局冻结方案（分析稿 · 6.0.188 基线）

> **状态更新 2026-12-22：用户已批准并执行 6.0.190。** A 已删 WS-FREEZE 全链残留（modes/cleaner/judger/engine D 三字段/旧测试）；B 已删 ADAPTIVE_POLICIES.decay；C 已实施 full EFIS 7值冻结且白名单空、停止自动调参；D 文档纠错随后同步。下文原分析/提案保留作审计依据，现状以代码与本状态为准；未批准的 D4/D5 未做。

> 2026-12-22 · 第一阶段只读分析，不改代码、不改参数。基线 6.0.188.beta：HEAD 3eae683 ← 7d99068；exe 10,500,999 B / 6FAEB3C5…CC64791B；回归 1257；version_audit OK；线上 v5.10.154。
> 结论先行：**full 的主轮/L3/sweep/target/shell/fast-retrim/安全门有用，冻结；最确实的赘肉是已停用的 WS-FREEZE 全链。EFIS 多数参数有消费但贴边界，判存疑并冻结，不能把“有消费”写成“有效提升”。**

## 0. 证据口径
- A=6.0.181 前77窗（77/77 closed）：B 42.99/42.27/43.82，pct43.30，ui中位16，>25 9/77，>150 0。
- B=6.0.188 前34窗（34/34 closed）：B 44.03/42.94/45.15，pct44.62，ui中位16.5，>25 4/34，>150 0；续跑41窗也全闭合。
- A/B 负载相位不同，B/pct/freed 差异**不能作因果结论**。判“有用”只表示有消费者且数据可见其发生；“存疑”=有消费但收益未证。
- **口径纠正**：D 行 block 只来自 full sweep 的拒因，不是主轮 can_trim 的拒因；主轮想查门命中要看 skip。D 行 skip 混合主轮/gap/L3，不能拆阶段。

## 1. full 全链路（入口→判定→执行→反馈→仪表）
1. 入口：GUI守护→engine.start_daemon/_dae_worker；1秒 TargetController 只采样决策，不直接调内核；窗口起点 `_start_window` 固化 full 与 ops；报告到点后等实际在途清理收齐再结算（6.0.244起；本文其余旧报告语义描述仅作历史分析）。
2. 判定：cleaner._layer2_process → _l2_classify → judger.can_trim → _l2_probe 或 _l2_rank/_l2_trim → _trim_process。full guard 在 can_trim 跳过 CPU/IO/活动/锚点/回弹等时间门，但 **_trim_precheck→execution_allowed 仍检查 CPU/IO/活动确认**（full 的保护前台为真）；L3 `_l3_collect` 也走同一门。
3. 执行：`_run_process_locked` 对 full 强制 agg≥0.80 → L2 → L3（每轮；growth_floor full=2MB 当 B均<45% 否则0）→ `_full_bg_sweep` → 回弹二轮（对L2清过且WS≥10MB，最多40个）。
4. 目标：TargetController 1s 条件 pct>target−margin、非game/manual/drag、过静默/在途/冷却 → engine.request_target → **full走 memory lane**：shell（保护前台、跳过dwm；`shell_interval=2s×cooldown_mul`）→modified→standby；**不做global**。完成→账本、`_last_shell_end`、note_target_result（低产/退避/AD-4 EWMA）。
5. 基础/辅助：memory_base(self→registry)+reclaim_base(modified→standby)；IO(volume→filecache)、Combine并行（不计cycle_freed；Combine full遵守开关）。
6. gap/fast-retrim：`_gap_tick`每gap≥6s余量→`_fast_trim_tick`对_fast_track最多5个PID尝试→`_submit_gap`；full gap 仍 normal 轻量守卫、不做L3。
7. 反馈/学习：_trim_record→judger.check_feedback（pfcost 期望PF）→learner（θ/Kalman/EWMA/成败）→PROCSCORE.record（freed/PF/refill EWMA+冷却）；窗末 ADAPT.update；EFIS每5轮评估，full白名单7项；ERIS只展示不回灌。
8. 记账/报告：WindowLedger 按完成时间；_report_cycle 写 T1/C/B/O、图表、ERIS、D/L/P/R。

## 2. 有用/多余/存疑总表
| 项 | 位置 | 消费者/证据 | 判 |
|---|---|---|---|
| 固定tick+窗口闭合+账本 | engine._report_cycle; lanes | A77/77、B34/34 closed、pending全- | **有用** |
| full主轮 L2/L3 | cleaner._layer2_process/_layer3_deep | A l2=587/77窗、rounds8095；B l2=503、rounds1345；A l3=77/77窗、deepen587，B l3=34/34、deepen503 | **有用** |
| 试探 probe | cleaner._l2_probe/can_probe | A probe1506/12043，B623/1179 | 有用(活跃)，收益存疑 |
| full后台 sweep | cleaner._full_bg_sweep | A cand/pick/try/hit=27.7/27.7/20.7/20.7、250.1MB/窗；B=28.1全等、430.9MB/窗 | **有用（核心）** |
| 回弹二轮 | cleaner._run_process_phases | A rb34/34、27/77窗有；B21/21、14/34窗有 | 有用（低频） |
| 目标事务1s触发 | pressure.tick; engine.request_target | A tx10.53/窗共811次/8791MB；B6.94/窗共236次/2860MB | **有用** |
| full目标无global(仅shell→mod→standby) | engine.request_target; ops.memory_target | sys中间字段shell非零；D4-L1.3已裁决 | **有用+裁决，冻死** |
| full基础覆盖 self/registry/modified/standby | ops.memory_base/reclaim_base | 每窗执行、O行有ops；无独立AB收益 | 有用(结构) |
| IO辅助 volume→filecache | ops.io_round | O行存在；filecache本机0成功是既定边界；不计cycle_freed | 存疑/辅助，保留 |
| Combine | ops.combine_round; cleaner._combine_* | D sys末项活跃；full遵守combine_enabled | 有用(辅助) |
| gap轮 | engine._gap_tick/_submit_gap | gap_rounds增长；iv变化；full gap normal轻量是裁决 | 有用 |
| fast-track/fast_retrim | cleaner._l2_rank; engine._fast_trim_tick | B ft 成功/尝试/新增=607/782/591，34窗全非零；成功<尝试 | **有用（活跃）** |
| MemoryPriority/EcoQoS | cleaner._l2_priority/_restore_priority | D prio计数、L prio_set/restored增长 | 有用，冻结 |
| 硬保护/前台树/游戏/拖拽/手动/never/ws_caps | judger.can_trim/execution_allowed; cleaner预检 | 安全门，B block.fg571/A1085；D4-L1.3不可翻 | **护栏，永不自适应** |
| 失败冷却/重复失败 | judger.mark_failed/cooldown | A fail30、B39；skip有cool* | 有用 |
| θ/Kalman/learner/profile | learner.py; _composite_features; can_trim | θ进入价值线/排序/基线；psx B=1451评估/998负；预测力IC未验 | 有用但收益存疑，不动公式 |
| PF代价尺 pfcost | pfcost.py; check_feedback; procscore | A/B pf随窗变化；B psx新冷却21/1451 | 有用（AD-1单一尺） |
| PROCSCORE 评分/冷却 | procscore.py; composite; sweep排序 | B psx1451/998/21；活跃 | 有用（活跃），不调参 |
| 固定排序权重SortWeights(.30/.20/.20/-.15) | core/scoreweights.py | B sw34/34唯一；无arm；AD-3阴性后唯一源 | **有用（静态）** |
| AD-1 pfcost统一 | pfcost；judger；procscore | 有消费；无单变量收益证明 | 有用，冻结 |
| AD-2 动态目标 best+.5 clamp[30,45] | modes.TARGET_DYNAMIC; ADAPT.target_for | A target30×3→45×6→44×3→43×1→42×46→41×1；B 30×3→43×31；随best | **有用** |
| AD-2b 挑战档 (i≥imax−.15,−1,5窗,cool3) | adaptive.CQ_I_GAP=.15 | A 60窗后3轮14窗 best42→41.9；6.0.187 w33起3窗；B34/41窗 i最高.84 **cq全0**（未到.85） | **存疑（低频，未充分验证）** |
| AD-4 低产线 clamp(1×EWMA,base×.5,base) | pressure.low_yield_bytes | B ly 8–16中位8.1，修复6.0.187塌3MB；但B low2.41/cd10.85仍高于A1.77/6.52（相位不同不归因） | **存疑；冻结8–16** |
| AD-5 trim interval 上下限×cooldown_mul | cleaner._trim_interval | A iv1.20–1.75末1.2；B iv变动；i与iv联动可见 | 有用（活跃） |
| AD-6 fast-track 半衰期<30s | cleaner._l2_rank | ft三数活跃（B607/782/591）；与旧绝对门槛无AB | 有用（活跃） |
| AD-7 sweep CPU门P90(≥4) | cleaner._full_bg_sweep | A block.cpu=0/77、B=0/34，从未拒绝 | **存疑（0命中）** 护栏，暂留 |
| AD-7 sweep IO门4MB/s | 同上 | A block.io=0/77；B=3/34，极低频非零 | 存疑/低频，保留 |
| AD-7 sweep 低活动1轮 | 同上 | A block.act=0/77；B=0/34，从未拒绝 | **存疑（0命中）** |
| AD-8 sweep容量 avail//8(256M..2G) | cleaner._full_bg_sweep 1390-1398 | A/B pick==cand全窗（27.7/27.7、28.1/28.1），容量0次截断 | **多余（当前无作用）；可回固定2GB候选** |
| sweep时间预算 .75+.75(i−.5) | adaptive.sweep_time_s | A tried==pick；B tried==pick/hit，预算0次截断 | 存疑（未咬合），基础超时留 |
| AD-9 margin 噪声 | ADAPT.margin_for; pressure.tick; engine | A mg2.0×49,2.1×2,2.2×1,2.3×2,2.4×3,2.5×3（11窗>2）；B多2.0偶2.2 | **有用（已观测）** |
| AD-10 shell_interval×cooldown_mul | engine.request_target2127-2133 | full目标走mem shell；sys有shell轮；频率未单列 | 有用（有消费） |
| **WS-FREEZE 全链** | modes.WS_FREEZE_POLICIES(all None)；cleaner._auto_freeze_*1457-1603/调用565,796,1435；judger._auto_frozen_pids335,492,551；engine frz/fzrel/fzskip | 6.0.158全停；A/B frz=0、fzrel=-、fzskip=modeoff；_auto_freeze_try遇None即return | **多余（停用残留），建议整块删（需批准）** |
| 旧bandit/Thompson/WB.observe/arm | 6.0.182已删；git grep core无引用 | 60窗阴性，77窗更差(mean.458<.5) | **已删干净** |
| 旧LMS ScoreWeights/SCOREW | core/scoreweights.py重写为SortWeights | core无旧类引用；test仅负向守卫 | **已删干净** |
| composite_kalman_w | 6.0.187从PARAMS/白名单/诊断删除 | runtime grep仅scoreweights历史docstring；PARAMS=9 | **已删干净** |
| ADAPTIVE_POLICIES.decay | modes.py 各模式0.5 | grep无 pol[decay] 消费；bad用硬编码0.8/.5 | **多余死键，建议删** |

## 3. EFIS 九参数（full）
| 参数 | 位置/消费者 | L行证据(A77/B34) | 判 |
|---|---|---|---|
| deepen_theta | PARAMS；_trim_process只在非full分支读 | full L恒.6默认；full白名单不含、branch绕过 | **full无消费；全局保留给normal/deep** |
| layer3_agg_gate | PARAMS；仅normal L3 gate | full白名单不含，L无此键 | **full无消费；全局保留** |
| pid_kp | PidController via sync_pid_from_cfg | A .45×63,.55×20；B全.45（下限）；历史最高.65 | 有用(有消费)；边界停靠，冻结.45 |
| pid_kd | PidController | A .25×77,.30×6；B .25×15,.30×6；当前.30 | 有用，冻结.30 |
| cooloff_base | judger.mark_failed 611 | A 180×40,150×25,120×18；B 150×16,120×5；当前150 | 有用，冻结150 |
| learning_rate | cleaner._efis_lr→learner.record_* | A83/83行全.10；B21行全.10（下限） | **存疑（贴下界打卡）冻结.10** |
| anchor_margin | can_trim正常路径/gap及execution_allowed | A/B L恒.05下限；A skip.anchor4197、B1123（full主轮不读，来自gap的normal守卫） | 有用(仅gap)，冻结.05不删 |
| cpu_gate | execution_allowed523; can_trim非full; L3; sweep另有P90不用此值 | L恒3.0下限；block.cpu0只是sweep gate；主门命中未单列/极低 | **存疑（有消费/近窗命中低）冻结3.0** |
| io_gate | execution_allowed527; can_trim非full; L3; sweep固定4不用 | L恒1.0下限；A skip.io6、B14；block.io3是sweep | 有用(低频)，冻结1.0 |
| target_usage/kalman_r | 只读ModePolicy注入，不属EFIS存储 | full target动态、kalman_r=3；L常3.0 | 只读接口保留 |

## 4. 删除候选（须你批准后另起版本，不在本阶段动手）
| # | 对象 | 理由/风险 | 回退 |
|---|---|---|---|
| D1 | WS-FREEZE全链+_auto_frozen校验+D frz/fzrel/fzskip+旧行为测试 | 政策全None；111窗frz0/fzrel-/fzskip=modeoff；删后行为不变、约减150行状态机；改D字段属可观察变化需批准 | 旧exe/commit；不复活 |
| D2 | ADAPTIVE_POLICIES.decay死键 | 无消费者，纯清理 | 恢复键 |
| D3 | full的deepen_theta/layer3_agg_gate展示 | full无消费；不删全局PARAMS（normal/deep需要） | 保留代码仅冻结 |
| D4 | sweep容量avail//8自适应，可选回固定2GB | A/B pick==cand100%，0次截断；代码更简；需同相位AB | 常量回退 |
| D5 | sweep时间预算的自适应部分可选固定.75s | A/B tried==pick/hit，0截断；保留基础超时 | 恢复函数 |
| D6 | sweep CPU/act门（0命中） | **不建议立刻删**；防抖保护，删除风险未证 | 留 |
| D7 | full EFIS在线调参（冻结值见下） | 5/7参数贴界无收益证据；停止full自动调参是行为变化，需批准；normal/deep/extreme不动 | 回旧EFIS状态文件/旧版 |
| — | ScoreWeights/SCOREW/bandit/composite_kalman_w | 已清；旧测试负向守卫可留 | 无需动 |
**绝不可静默删**：安全门/保护、D4-L1.3 full保前台、_trim_precheck重复门（不同通道曾绕过，纵深必要）、有消费的anchor/cpu/io gate、T1/C/B/O/L固定列。

## 5. full 最终冻结表（拟议）
| 组 | 冻结值/公式 | 出处/证据 |
|---|---|---|
| 模式 | target base30；foreground_protect=true；global_ws=false；system_shell=true；shell_interval=2.0；drag_guard=true；target_cooldown=3.0；kalman_r=3.0；target_b_first=true | MODE_POLICIES；D4-L1.3。**注：current modes full target_b_first真(代码)** |
| 动态目标 | TARGET_DYNAMIC headroom.5 max_mul1.5；effective=clamp(best+.5,30,45)；挑战时−1.0；best=好窗B均最低；相位跳变|ΔB均|≥3→best=当前、gstreak0 hold3 cq0 | AD-2/178；A target变化/B target43 |
| 挑战 | CQ_I_GAP=.15→full .85；gstreak≥3；cq_left=5；target−1；坏窗>150取消；5窗未改善cool3；改善继续 | 6.0.183；A3轮14窗；B34窗i最高.84未触发（存疑） |
| AIMD full | init.5；step.07；streak3；good_ms25；bad_ms150；i_min.10；i_max1.0；cd_gain.80；cd_clamp(.60,1.35)；bad_streak1 ×.8+停sweep120s；2 ×.5+停sweep+target120s；≥3 ×.5+停全部180s；上下文×.85 hold3 | modes/adaptive；A i.41–1.0、B.42–.84；B iv随i变化 |
| cooldown_mul | clamp(1+.80*(.5−i),.60,1.35)；乘target冷却/trim上下界/shell_interval/sweep_time | adaptive.cooldown_mul |
| sweep_time | max(.25,.75+.75*(i−.5))s；i.5→.75，i1→1.125 | sweep_time_s；A/B未截断 |
| margin | base2.0；max(2,min(3,1.5σ(最近20窗B均)));历史<5→2；D mg | AD-9；A观测2.0–2.5 |
| 低产/退避 | full base16MiB；AD-4=clamp(1.0×gainEWMA,8MiB,16MiB)，n<5或ewma0→16；**代码/回归当前 full.target_b_first=true → 只看释放<线，over>target+1不判低产（与新 spec 文字“仅extreme”冲突，见§8）**；n≥2 cd=min(24,3×2^(n−1))×cooldown_mul；释放≥线清零 | 6.0.188；B ly8–16中位8.1；low/cd仍偏高=存疑 |
| 报告前静默 | min(10,max(2,interval×.15))；默认60s→9s | pressure/engine |
| fast-track | t_half=gain_ewma/(2×refill_ewma)<30s；每tick最多5PID；gap8–20s，per_proc>prev×1.3→−2s，<0.7→+3s；fast_retrim deadline；ft三数 | ft活跃 |
| sweep准入 | only full非gap/非手动/保护前台；排除self/game/front/core/never/cap/small<1MB/已清（L2或L3本轮）/frozen(待删)；CPU门=max(4,P90全快照)；IO门4MB/s；低活动≥1轮；按PROCSCORE.rank(full)排序；容量=max(256M,min(2G,avail//8))；时长max(.25,.75+.75(i−.5)) | A/B block；pick==cand；命中全部尝试 |
| L2 | agg≥.80；clean_passes=max(cfg,6)→6趟；total_wait=1.0×(passes/4)=1.5s；t_wait=.5×interval；interval=_trim_interval（见下）；轮间回填<max(1MB,首轮3%)截断；末等待≥.5s；MIN_WS=1MB；TIER deep/mid=200/50MB×S；full theta地板.06；sys_dir floor.20 | cleaner constants；A rounds8095/B1345 |
| trim_interval | p存在且kalman.x_freed>0：target=.1×x_freed，rate=max(refill_ewma,10KB/s)，base=min(target/rate,2.0)，pressure=1−.3×(mem%/100)，返回clamp(base×pressure,.3×mul,2×mul)；无画像.3×mul；mul=cooldown_mul(full) | _trim_interval；A iv1.2–1.75，B iv变化 |
| L3 | full每轮；growth_floor=2MB if mem_pct<45 else0；按WS降序；per_task_timeout8s；与L2同max_inflight；deadline | cleaner; l3每窗非零 |
| 排序 | 固定四元组 kw.30/ws.20/reg.20/cost−.15；tw=.30；f0θ，f1=x_freed/200MB，f2=ws/500MB，f3=regrowth，f4=x_cost/500；ws>500MB +.15；PROCSCORE bonus上限±.15；rank≤−1e8→−1e9；S=本机1.0 | scoreweights/cleaner；B sw唯一 |
| PF/评分 | expected=cost_ewma(clean_n≥3) else40×passes；allowed=own+max(120,50dt,40passes,1.5expected,10freedMB)；excess=max(0,pf−expected)；PROCSCORE ALPHA.30 REFILL_W.12 NEG_FLOOR−1MB COOL600s PF_BASE40 λ=clamp(.25,4,1+2(.5−i)) | pfcost/procscore；psx活跃 |
| MemoryPriority | full θ≥.3且WS≥50MB×S：priority1+EcoQoS；skip前台全模式；恢复原值 | cleaner._l2_priority；D prio/L counts |
| **EFIS full冻结** | pid_kp=.45,pid_kd=.30,cooloff_base=150,learning_rate=.10,anchor_margin=.05,cpu_gate=3.0,io_gate=1.0；full停止自动调参（白名单空逻辑） **需批准** | §3；现行最新L行；normal/deep/extreme不动 |
| ERIS | v9/calib6，只展示不下发 | 设计不变量 |
| WS-FREEZE | 已停用；残留删，不复活 | D1 |
| 其它 | 用户ws_caps、never、前台保护、游戏、拖拽、手动、系统核心、自身——不动 | 安全边界红线 |

## 6. 冻结后变更门槛（预注册）
1) 先提案：单杠杆、目标量、原值/新值、消费者、回退点、时间窗。2) **同相位**：baseline30窗+candidate30窗（或≥60窗并分相位），各以启动行切段，自适应相位用B均单窗|Δ|<3为准（不是D pct）；不同负载相位不比较。3) 效果门：B三列不劣化、pct不劣化、ui>150=0且>25占比不升、PF不爆、安全门/闭合不变；单批峰值不算，至少两批同向。4) 仪表/发布门：回归全绿、version_audit --strict、同哈希exe、新版本full≥30窗只确认**能力不降**（不是更快）。5) 否则回退。去赘肉不得写成效果提升。

## 7. 验收与回退
- 本阶段只读：只新增本方案与账本摘要；不动代码。批准后每条删除/冻结单独版本（下一版6.0.189，第三位=CHANGELOG累计），`scripts/patch_guard.py` checked_replace、git diff --stat、回归全绿、version_audit --strict、重建exe、full≥30窗能力不降。
- 冻结前备份：6.0.188 exe=10,500,999 B/6FAE…（dist_new46）；prev46=6.0.187、prev45=6.0.186…；旧commit=3eae683。不迁移学习状态（ADAPT/EFIS运行态，不改真实config/state；测试临时目录）。回退用旧exe/正向补丁，不用git checkout/reset/revert。
- 文档勘误（读到未改）：handoff首段仍写HEAD07e85f9/6.0.187 exe；workstate line18 release_identity hash写f23ff28，实际release_identity.json main_head=7d99068、HEAD=3eae683；以release_identity/git为准，下一编码轮六处记录一并纠正。旧历史章节中“10参数/composite_kalman_w”是历史，不作为当前适用面。

## 8. 追加发现：现行代码/测试/文档的三处不一致（只报告，不改）
- **full target_b_first=True**：core/modes.py 当前把 full 的 target_b_first 设为 True，回归也断言 get_policy("full").target_b_first 为真；但 optimization-specs/design-invariants 旧文说只有 extreme。后果：pressure.note_target_result 的 over and not _b_first 对 full 不生效——full 低产只看释放量，不看完成后占用超目标+1。冻结方案以现行代码+测试行为为准，不改；请用户裁决是否纠正文档或代码。
- **full 主轮/执行前复检的门**：can_trim 对 full 跳过 CPU/IO/活动/锚点/回弹（D block.cpu/act=0 是 sweep 门，不等于主轮无门）；但 _trim_precheck→execution_allowed 会检查 CPU/IO/活动（D无分阶段明细），L3也走该门。因此文档“恢复门”与can_trim注释“跳过”分层并存，不是简单死门；建议冻结现状。
- **旧文档数字/交接过期**：optimization-specs/learning-engine-specs仍以6.0.084为主；handoff/workstate含旧exe/commit值；以release_identity/git/代码为准。


## 5. 6.0.190 冻结后能力复验（2026-12-22，只读）
- 6.0.190 第二段 full 218 窗（15:09:34–18:47:33，全部 closed/pending-、无异常、字段无旧 frz）：B 40.08/39.67/40.68、pct40.29、freed261.8MB/窗、ui中位18ms/均值45.5/p90 76/p95 175；>25ms 56/218=25.7%、>150ms 12窗（175..950ms）。
- L行109条 full 参数全部固定为冻结值；sw唯一0.30/0.20/0.20/-0.15；ft/psx/ly正常；无旧frz。
- **结论：内存水位/pct数值不高于旧相位，结构/字段/闭合通过；但 UI 门未过（>150ms需0却12窗，>25占比25.7%高于历史约12–13%）。按“能力不降”门槛，不能正式标冻结生效/签能力不降；冻结代码保留观察，需用户在更稳定负载复验或裁决。去赘肉不写成效果提升。**

- 2026-12-22 6.0.191：仅修 psx 按模式隔离（extreme 切换首窗仪表）；full 仍待复验，未签冻结生效。


## 6. 2026-12-23 6.0.191 full 49 窗（切换后）
- 49/49闭合无异常；无arm/旧frz；sw唯一；L24行冻结值；ft/psx/ly正常；psx全非负。B34.41/33.78/35.06 pct34.80 freed466.0；ui中位15/mean20.8/p95 19/max265；>25 1/49=2.0%；**>150 1窗（w47 00:29:22=265）**。
- **仍未签冻结生效**：pre-registered硬门ui>150=0未达；w47 cleaned/scroll正常但ui=265，前后窗均15ms，不能归因；需继续复验或用户裁定。其他结构/仪表通过，水位数值差异不作因果。


## 7. 2026-12-23 00:51 终验通过：full 正式冻结生效（用户新口径）
- 用户新口径：新累积窗口不合规次数<1即合格（可能为负载噪声）。
- 新增 full 窗口50–68（00:32:23–00:50:29，n=19）：全闭/无异常；B36.65/35.89/37.58、pct36.79、freed678.4；ui中位15、p90 46、p95 71、max71；>25 2/19=10.5%（低于历史）、>150 **0**；sw唯一、无arm/旧frz、ft/psx/ly正常、psx全非负、L full参数串唯一=冻结7值。
- 据此6.0.191 full通过“能力不降”门（累计68窗：B35.04/34.37/35.76、pct35.35、ui中位15/>25 3/68=4.4%/旧w47一次265ms按新口径归负载噪声）。**full 正式冻结生效，不再调参；改必须新证据+用户批准+同相位30+30 A/B。**
