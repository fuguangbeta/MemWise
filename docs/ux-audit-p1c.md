# UX P1-c · present_prepare 子段细分与首帧热点结论（6.0.198）

> 2026-12-24 01:52 · 本地候选 6.0.198.beta（只读细分探针）；起点6.0.197=6.0.195探针面，清理参数/安全门/动画不变。

## 1. 本轮改动：只读 lap 探针（6.0.198）
- `memwise_gui.py` `_present_window` 内新增 `_ut` 和局部 `_uxlap(name)`（只在已有 `_ux_rec` 上记录，无IO、无线程、无调度改动）；在现有边界加11个只读lap；未改任何动作顺序/动画时长/after周期。
- 回归1262（新增1条静态接线断言）；version_audit --strict OK；CHANGELOG累计198；exe EAE99252…35A6A6E2；HEAD c671e1f(build)←d5efd1f(feat)。
- 实测采样：6.0.198启动首呈1次 + 外部ShowWindow最小化/恢复9次（同present管道），共10个present样本；其UX|ev首报告窗全部pp子段n=10。另`present_prepare_ms` n10 sum2075 mean207.5 max262.5；`present_total_ms` sum4464 mean446.4 max492.6；无异常。

## 2. present_prepare before 子段明细（n=10；mean=sum/n）
| lap/name | mean ms | max ms | 占present_prepare mean207.5 |
|---|---:|---:|---:|
| **pp_force_update_ms**（root.update强制真实首帧） | **127.8** | **159.0** | **61.6%** |
| pp_deiconify_idle_ms（deiconify+update_idletasks） |27.7|43.4|13.3% |
| pp_flags_withdraw_ms（置flags/cancel/alpha0/withdraw） |15.6|33.6|7.5% |
| pp_center_idle_ms（居中+update_idletasks） |5.4|16.8|2.6% |
| pp_flush_logs_ms（_flush_startup_logs） |4.0|39.8|1.9% |
| pp_prepare_log_ms（_prepare_log_for_present） |1.6|8.7|0.8% |
| pp_refresh_state_ms（refresh_mem+upd_stats） |1.1|2.8|0.5% |
| pp_paint_offscreen_ms（图表后update_idletasks） |0.5|1.0|0.2% |
| pp_post_refresh_ms（二次refresh_mem） |0.4|0.6|0.2% |
| pp_chart_prepare_ms（_draw_chart force prepare_only） |0.0|0.1|0.0% |
| pp_schedule_ms（root.after(16,present_start)提交） |0.0|0.0|0.0% |
| 未归入lap（after16等待+函数收尾/测量缝） |23.4|60.0|11.3% |
- 原始sum：156,277,40,54,16,11,5,4,0,1278,0；10个lap合计184.1ms（88.7%），present_prepare总计207.5。
- **最大单一子段是 pp_force_update_ms：mean127.8 / max159ms，占61.6%**。其次是deiconify/idle27.7ms与flags/withdraw15.6ms。原以为疑点：日志准备合计5.6ms、图表prepare≈0、状态refresh≈1.5ms、schedule≈0，均非大头。

## 3. startup 分段（引用P1同批6.0.194十次；及6.0.198首呈）
- 启动n=10（6.0.194）：init_start中位113 / p95 356 / max356ms（模块入口→__init__，含stdlib/core imports、模块级CFG读入等）；→runtime_ready再约51ms（init_runtime/日志）；→tk_ready约67ms；→engine_ready约24ms（Learner/Efis/Engine/Sniffer）；→ui_built中位727.5 / p951432 / max1432ms（含_build_ui+动画/hooks/refresh mem）；→present_start中位999 / p951793；→present_done中位1245 / p952039。
- 6.0.198本次启动首呈：init_start126→runtime_ready182→tk_ready273→engine_ready308→ui_built977→tray_ready998→init_done1125→hosts_ready1163→present_start1339→present_done1592；present_prepare=1339−1163=176ms。与6.0.194/6.0.197基线同范围（基线中位156.5/p95180）。
- ui_built→present_start包含init剩余/run/hosts（约186ms：新6.0.198从977到1163 host ready153ms再present176；基线999−727.5≈271.5中位，含约30ms hosts+startup+prepare）。没有发现新的大于root.update的子段；imports/config/state内部未能再拆（本轮只读未动import结构）。

## 4. 最大子段的最小改法：方案与风险审查 → 未提交试验
- 子段指向：`memwise_gui.py:_present_window` 的 `self.root.update()`（18.9注释：强制真实绘制一帧再启动16ms后淡入；否则合成器可能显示旧surface）。
- 拟议最小一行改法：因前面已有多次`update_idletasks`且已居中，试验把该 `self.root.update()` 换成 `self.root.update_idletasks()`，保持所有顺序/16ms/220ms淡入、图表prepare、首帧数据不变；预计pp_force_update从127.8→<1ms、present_prepare约207.5→约80ms，wake_to_done约460→约340ms。风险：可能丢失18.9真实首帧绘制保证，导致淡入首帧空白/旧surface。
- **未构建/未发布该候选**：现有回归 `scripts/test_regression.py:5469` 明确守护18.9「首帧 update+延迟淡入」(`self.root.update()`必须存在)，design-invariants §三也列首帧呈现为最高保护；按不变量“改UI/动效先读规范、不得以优化名义移除”，候选先停下，不绕过断言。工作区已恢复为6.0.198原始语义；因此**本轮没有after数字，不能把潜在127.8ms算成成果**。
- 回退点：当前dist6.0.198=`EAE99252A9E9138CEE27A0B735919A70069C67A310D1562B20390FCD35A6A6E2`；上一版prev55=6.0.197/9623EDF1…6D8C737；diff干净，未生成6.0.199。

## 5. 结论/下一步（需用户裁决）
1. 目前真正最大是**受保护的强制首帧update**，不是日志或图表prepare；不可以在当前红线下删/替换。要么接受该项为不可优化成本并转去测deiconify/idle或flags等次级段（仅约28/16ms上限），要么用户明确批准做“首帧黑屏/旧surface”可视验收下的A/B试验（需先有灰度/截图手段和回退）。
2. idle CPU（可选）本轮未补：6.0.194 active可见-extreme的4.116%不是idle，6.0.198也无 idle分组；scripts/ux_probe.ps1可后续按Label采 visible/tray/extreme/full，本次未为采样改变窗口/模式。
3. 未做：任何after数字、去update改动、P2主循环、清理参数/安全门/动画/功能改动。下一步若要动次级段需先针对其细分量并证明收益。

