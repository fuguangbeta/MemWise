# UX P2-b · refresh_mem子段 + tick/poll/typewriter实测（6.0.208只读，无行为改）

> 2026-12-25 18:49 · 最终本地候选6.0.208：只在6.0.207上加只读计时/等价steady标记，无行为改动。

## 1. refresh_mem first vs steady（6.0.208首个报告窗：first n3/steady n12）
| 子段 | 范围 | n | sum ms | mean ms | max | 说明 |
|---|---|---:|---:|---:|---:|---|
| rmfirst_getmem_ms |启动/wake后首刷|3|0|0.0|0.0|get_memory_status很快 |
| rmfirst_tray_ms |同上|3|0|0.0|0.0|首刷未触发托盘或已缓存 |
| rmfirst_render_ms |同上|3|0|0.3|0.3|内存条渲染首刷仅~0.3ms |
| **rmfirst_total_ms** |同上|3|1|0.33|0.3|此前refresh_mem 200+ms尖峰**不属于稳态首刷**；它来自更早的建树/呈现外调用或其他瞬时 |
| rmsteady_getmem_ms |稳态5s链|12|0|0.0|0.1|— |
| **rmsteady_tray_ms** |稳态|12|16|**1.33**|**4.7**|以mean最大；多数中位0.2，少数切换tray_modify约4-5ms |
| rmsteady_render_ms |稳态|12|3|0.25|0.5|— |
| **rmsteady_total_ms** |稳态合计|12|20|**1.67**|**5.1**|med0.7,p955.1；steady n12/min |
- 首刷与稳态分开后，稳态总刷新60秒仅20ms CPU（0.33ms/s）。此前 P2 全包 `refresh_mem_ms` 的 max282ms 来自非稳态调用，不能作为稳态尖峰依据。
- 稳态最大项是托盘GDI更新 `_update_tray_status`（mean1.33/max4.7）；源码已缓存HICON、同档位/tip相同时跳过、失败不缓存；tip包含百分比所以数值变化会触发MODIFY。要再砍必须改图标/文本/更新频率（视觉/时点），不可动。

## 2. 三个补测周期任务（6.0.208；稳态报告窗）
| 任务 | 实测频率 | n/60s | sum ms | mean | med | p95 | max | 每分钟CPU估算 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `_tick_mem_bar` |起300ms(约194次/60s)|194|71|0.366|0.3|0.8|1.5|约71ms/分 |
| `_poll_msg_queue` |250ms(下载100)|234|14|0.060|0.0|0.1|0.8|约14ms/分 |
| `typewriter_tick_ms` |日志打字8ms/步，仅正在打字时|171|9|0.053|0.0|0.1|0.2|约9ms/分（打字时） |
- 启动后隐藏阶段有 `tick_mem_bar_hidden_ms=n1 max0.0`：不可见时它不取数，仅空检查后300ms重排（本段实测≈0）。visible后正常链恢复。
- 其它：`chart_draw_ms` 稳态n1 sum3 max2.8（事件/图表）；`upd_stats_ms` 该窗n1 0.1ms；watchdog/hover不作为周期大头。
- **稳态主循环可见周期总账≈114ms CPU/60s（约0.19%单核）**：tick_mem71 + poll14 + typewriter9 + steady refresh20。即使把三者全停也只省0.19%单核，不能解释UI延迟；禁止删功能来博微小数字，故不改。

## 3. idle CPU / footprint（scripts\ux_probe.ps1）
- visible / mode=full / 重启用后静置20s（PID25140，20×1s）：`avg_cpu_onecore=1.783%`、`max_cpu_onecore=6.182%`、`avg_ws_mb=13.39`、`avg_private_mb=32.16`、threads_last=30、handles_last=399。
- 标签为 **visible-current-idle-20s（full）**；只说明可见后静置状态，不是托盘/extreme/full四分组全套，不是此前4.116% active-extreme值。tray/extreme/其他full样本本轮未采（未切换模式/窗口以免干扰）。CSV在%TEMP%\mw_p2b_visible.csv。

## 4. 结论：没有可安全改的稳态项
- 最大稳态子段是托盘GDI均值1.33ms/max4.7ms，已有缓存/同值跳过；再减只能改视觉/tip或降频→不允许。
- tick_mem_bar（0.366ms×194）已是最大周期任务，但不可见时不取数；若降频/停链会改变恢复后的300ms更新节奏，要改呈现时点，多于一处的红线。
- poll/typewriter合计0.11ms/次；删/降频无实质收益。可见周期合计仅0.19%单核，idle CPU1.78%大部分不是这些GUI tick；更可能来自后台引擎/系统轮询或Tk自身。
- **无代码行为改动→无候选after数字/无回退；6.0.208只是观测版**。下一步若要动后台，会涉及清理参数/引擎线程，不属于可动P2范围，建议P2收尾。

## 5. 验证/最终现场
- 新增只读事件：`rmfirst_{getmem,tray,render,total}_ms`、`rmsteady_{...}_ms`（steady由5s链lambda显式标记，first=其他显式调用）、`tick_mem_bar_ms`、`tick_mem_bar_hidden_ms`、`poll_queue_ms`、`typewriter_tick_ms`；K8旧字面断言同步为steady lambda（行为不变）。
- 回归1268全绿；version_audit OK；CHANGELOG208；exe10,509,995B sha1B6C788E…AB048E9；HEAD74c7bc1(build208)←7150034(feat208)←5ede0f7(docs P2)…；PID25140启动正常、已连续报告两窗。
- prev65=6.0.207备份。未做：tray/extreme idle分组；未改首帧/动画/清理/安全门/线程；未push。
