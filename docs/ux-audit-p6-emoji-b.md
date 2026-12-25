# 6.0.209 残余 emoji 线索 · 只读排查（无代码改动）

> 2026-12-25 · 6.0.209已按用户授权去掉8个主按钮emoji，build_ui中位仅降26ms。本轮只读剩余成本，不删任何非按钮emoji。

## 1. build_ui 创建树中带emoji文本的AST/源码扫描
- 对 `memwise_gui.py` `_build_ui` 全部范围（当前2580–2835）逐行按Unicode符号范围/⚠/FE0F扫描；对构建前段（启动）直接创建的控件/call tree，实际**Label文本没有emoji**：内存条标签、统计标签、图表 placeholder、`_upd_learned`、日志控件均无emoji。
- 所有仍在emoji集合里的字面量只有 **19处`⚠`**，全部位于传给 `_add_tip(w, 文案)` 的 tooltip 文案（2588,2608,2609,2623,2624,2645,2646,2647,2751–2754,2782,2783,2788,2789,2796,2804,2805；2828是注释不计）。
- 这些不是创建时显示的 Label/按钮文本：`_add_tip` 只`ToolTip(w,tr(txt))`存属性+绑定（P1-f/P2b实测 tip_add n14 sum≈0.0ms/启动），`_show`时才创建 Toplevel/Label。启动阶段无hover无ToolTip显示，因此**删除这些⚠不会影响build_ui启动耗时**。
- 非按钮其他emoji：`_LOG_ICON_PROBE`相关是自绘位图/Canvas（不走字体），不在本轮可见控件文本；`_draw_chart_placeholder`文本是普通中文。

## 2. 对照已实测的残余
- 6.0.209实际启动（10次UX|start）build_ui med441ms、ui_built689、present_done1206；仍比纯文字最小Tk按钮3.4ms/个慢很多。
- 6.0.209首报告：btn_opt_create88.4ms、btn_log_create142.1ms（按钮文本已是`优化`/`学习日志`，无emoji）；bu_buttons251.1ms。说明**残余慢并不跟随按钮文本里的emoji**。
- 因此“很可能有⚠label先吃回退”的假设被源码/实测否定：build_ui里没有会被创建并渲染的⚠label。无需再构造‘到带emoji label为止’的harness——没有这样的对象。残余的成本更可能是Tk/Ttk首次按钮创建相关的字体/样式/控件类型初始化，或整树构建上下文；不是剩余emoji文本。

## 3. 残余emoji文本清单/预期收益
- 实际渲染控件emoji清单：**空**（build_ui内）。仅19处tooltip文案⚠，它们只在hover显示；按单次Tooltip_show约4.5ms（P3-c）是hover时一次性，不影响启动。
- 若再删它们：启动预期节省 **≈0ms**（构建从不在启动渲染Tooltip；tip_add构造已≈0）。且属于tooltip视觉改变，需另行用户批准，本轮不改。
- 结论：没有“去掉剩余emoji文本可省xxx ms”的收益；残余88/142ms不是emoji理论可以继续解释的。建议下一步只读拆 `bu_logchart` 或Ttk.Button首次创建内部，不改视觉/动画。

## 4. 本轮状态
- 只读核查，无代码改动、无bump、无after。仍6.0.209；回归1268/vstrict OK；CHANGELOG209。
- bu_logchart二层本轮仍未做（挂起，另立只读）。
