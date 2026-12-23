# UX P1-d · 首帧前未归lap与次级段（6.0.199 基线 / 6.0.200候选无改善回退6.0.201）

> 2026-12-24 · 最终本地候选6.0.201；本轮只动UX呈现准备测量/一处候选。清理参数、安全门、动画、首帧`root.update`未动。

## 1. 未归lap补打点：已解释
- 6.0.198中未归lap mean23.4ms是 `present_prepare = _present_start入口 - _present_window入口` 与各lap之和的差。6.0.199新增只读 `_ux_present_sched_t`（在`root.after(16,...)`/schedule lap之后记）到`_present_start`的 `pp_delay_start_ms`；并在`_present_start`记录，不改变after16。
- 6.0.199 n10：`pp_delay_start_ms` mean **21.0ms / med18.8 / p95 29.2 / max29.2**；其余lap总和mean190.0 + delay21.0 = 211.0 vs `present_prepare` sum/n=211.1 → 残差约0.1ms（四舍五入/调用边界）。**原23.4ms未归项≈16ms有意等待+约5ms事件循环抖动/计时缝，不是漏算的重活**。

## 2. 6.0.199 before 细分（n=10：启动首呈1+外部ShowWindow最小化恢复9；同条件、无崩溃；med/p95为逐样本口径）
| 子段 | mean | med | p95 | max | 说明 |
|---|---:|---:|---:|---:|---|
| **pp_force_update_ms（root.update真实首帧）** |134.4|138.8|181.8|181.8|**不可动成本；未改** |
| pp_deiconify_idle_ms（原桶=几何/alpha/deiconify+idle） |27.2|24.9|49.5|49.5|其中`pp_deiconify_call_ms`均16.1/中位16.8/p9521.1/max21.1（deiconify调用），剩余update_idletasks≈11.1ms为Canvas取真实宽度所必需 |
| pp_flags_withdraw_ms |15.6|17.6|20.6|20.6|置flags/取消after/alpha0/withdraw；本轮唯一候选所在 |
| pp_center_idle_ms |4.3|4.3|7.3|7.3|`pp_center_call_ms`≈0；几乎全为居中后update_idletasks |
| pp_flush_logs_ms |4.4|0.0|44.0|44.0|启动首呈一次flush约44ms，其余唤醒多为0 |
| pp_prepare_log_ms |2.0|0.9|9.4|9.4|日志准备 |
| pp_refresh_state_ms |1.1|0.7|2.4|2.4|refresh_mem+upd_stats |
| pp_paint_offscreen_ms |0.5|0.3|2.2|2.2|prepare后update_idletasks |
| pp_post_refresh_ms |0.4|0.4|0.6|0.6|二次refresh_mem |
| pp_chart_prepare_ms |0.1|0.0|0.6|0.6|_draw_chart force prepare_only；不是热点 |
| pp_center_call_ms |0.0|0.0|0.1|0.1|_center_geometry本身 |
| pp_deiconify_call_ms |16.1|16.8|21.1|21.1|overlap子段，不重复计入原桶和 |
| pp_schedule_ms |0.0|0.0|0.0|0.0|after(16)提交本身 |
| **present_prepare_ms** |**211.1**|**211.2**|**242.4**|**242.4**|含pp_delay_start等；与6.0.198 mean207.5同范围 |
| pp_delay_start_ms |21.0|18.8|29.2|29.2|补上的after16等待 |
- 次级段中最大是 **pp_deiconify_idle_ms总27.2ms**（但拆开后16.1ms为deiconify调用本身、11.1ms为让Canvas拿到真实宽度的idle；都在既有“先隐藏构建→deiconify→绘制→居中→真实update再淡入”管线内，动之会碰首帧/布局不变量）。
- 在不动首帧/动画的前提下，挑**未试的最大独立可动桶 `pp_flags_withdraw_ms` (mean15.6/med17.6)** 做唯一候选：怀疑唤醒本已hidden/iconic，却再次attributes+withdraw。
- 启动基线（6.0.194 n10不变）：ui_built中位727.5/p951432、present_done1245/p952039、present_prepare156.5/180；6.0.199本次启动present_done1577/present_start1334/begin1145=prepare189同范围。

## 3. P1-d候选（6.0.200）before/after：无改善 → 回退
**最小一处改法（已回退，不在最终源码）**：在 `_present_window` 原`root.attributes('-alpha',0); root.withdraw()`外包 `if self.root.state() not in ('withdrawn','iconic')`，假定已隐藏/最小化时跳过一次重复隐藏。其余顺序、alpha0、offscr geometry、deiconify、中心、所有update_idletasks、root.update、16ms、fade220ms全部不动。
| 指标（同条件n10） | before 6.0.199 | after 6.0.200 | 判定 |
|---|---:|---:|---|
| `pp_flags_withdraw_ms` mean/med/p95/max |15.6/17.6/20.6/20.6 |15.2/16.7/19.1/19.1 |差0.4ms级，无实质改善 |
| `present_prepare_ms` mean/med/p95 |211.1/211.2/242.4 |216.1/224.4/240.2 |无改善（受force波动影响） |
| `pp_force_update_ms` mean/med/p95 |134.4/138.8/181.8 |138.0/147.0/170.9 |未动该代码；波动说明噪声 |
| `pp_delay_start_ms` mean |21.0 |24.5 |after16/调度波动，未改 |
| `present_total_ms` mean/med/p95 |453.7/453.6/491.0 |459.4/465.8/486.8 |无改善 |
| 回归/崩溃 |1263全绿/无 |1263全绿/无 |安全但收益不达 |
- 为什么没降：外部ShowWindow最小化后Tk root.state()可能并非iconic/withdrawn（或attributes/withdraw并非本桶主要成本），条件未命中/本身无收益。未进一步改策略，按“无改善即回退”。
- **after未发现可保留改进；已正向回退到原无条件alpha0+withdraw，6.0.201不留6.0.200行为改动；CHANGELOG 6.0.200条目标注“已回退”。**

## 4. 最终状态与未做
- 最终6.0.201 = 6.0.199功能面 = 6.0.198功能面 + 只读细分（med/p95、call重叠lap、pp_delay_start）。exe 10,503,974 B / sha256 3771521C…35A7010；HEAD 901cda4(build201)←17fd399(fix201)←b127503(feat200试改)←4b7242a(build200)←ee6dbf1(build199)←f48c4bf(feat199)←c671e1f(build198)。
- 回归1263全绿（候选断言已删回）；version_audit OK；CHANGELOG累计201；已重启PID28136 `v6.0.201.beta` 启动正常。旧exe备份 prev58=6.0.200试改(289C1F03…)，prev57=6.0.199(26FB3A88…)，prev56=6.0.198。
- **未改**pp_force_update/root.update、动画时长/顺序、清理参数、安全门、线程。
- 未补idle CPU（可选）：6.0.194 active可见-extreme值4.116%不能当idle；本轮没为采样改变隐藏/模式。
- 未做：deiconify/idle或首帧update的任何改动（保护）；P2主循环尚未进入。下一步若要继续只能从deiconify/idle内部设备级验证或接受现有首帧成本。

