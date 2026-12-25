# 6.0.209 逐按钮 after n=10 · emoji移除解决按钮尖峰，但成本转到 bu_logchart

> 2026-12-25 · 只读采样，无代码改动。前后同为n=10完整启动至首报告；6.0.205为去emoji前逐按钮基线，6.0.209为已去8按钮emoji。

## 1. 逐按钮 ttk.Button()构造 after（6.0.209，n=10；ms）
| 按钮 | before均值 | after均值 | before中位 | after中位 | before p95 | after p95 | before max | after max |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| btn_opt |145.0|**2.4**|142.7|2.5|162.2|2.7|162.2|2.7|
| btn_dae |10.7|1.8|11.1|1.8|11.5|2.1|11.5|2.1|
| btn_stop |4.0|3.6|4.0|3.5|4.7|4.0|4.7|4.0|
| btn_excl |5.0|4.5|4.7|4.3|8.6|5.8|8.6|5.8|
| btn_set |6.4|4.0|6.2|4.0|7.8|4.7|7.8|4.7|
| btn_log |222.4|**4.7**|220.1|4.7|247.2|5.3|247.2|5.3|
| btn_game |9.1|0.3|9.0|0.2|10.2|0.9|10.2|0.9|
| btn_rank |13.7|5.9|13.7|5.8|14.6|6.4|14.6|6.4|
- after原始opt:[2.5,2.5,2.5,2.4,2.4,2.3,2.7,2.3,2.3,2.5]；log:[4.6,4.5,4.7,4.5,4.7,4.7,5.3,4.6,4.5,4.8]。上轮单个88.4/142.1不作数。
- **去emoji后 opt145→2.4ms(−98.3%)、log222.4→4.7ms(−97.9%)；8个create均值0.3–5.9ms，max≤6.4ms。结论：emoji字体回退确实是按钮尖峰主因，6.0.209已解决按钮构造本身。**
- 聚合旁证：bu_buttons after中位21.6/max23.4，before6.0.205均值394.1/中位390.7。上一轮单个252ms是冷启动离群。

## 2. 但build_ui总收益没按按钮降幅兑现：bu_logchart成新大项
- 同批after：bu_logchart_ms中位452.9/max534.9，比去emoji前6.0.203 n10的mean179.1/median179.2大升。
- `_build_ui`日志控件段 `_setup_log_widget(self.log)`→`_log_slot_px`→`font.measure(c)`遍历 `_LOG_ICON_PROBE`；该常量（含→⚠⇒🎮↑↓✓⚡…等图标全集）极可能首次触发同一Tk字体回退。该点为强线索，尚未再做harness证。
- 修正emoji-b：实际Label文本无emoji，但`_LOG_ICON_PROBE`被`font.measure`用于测宽度，非显示Label。按钮合计416→27ms(−389)，bu_logchart179→453(+274)大部分抵消，build_ui median467→441仅−26、ui_built−34、present_done−40，与P6一致。
- 进一步只读验证：最小Tk `tkfont.Font(family='Consolas',size=9).measure`逐字测 `_LOG_ICON_PROBE`，看是否出现200ms级首回退；若确实，去掉内部probe里的emoji可估收益，但属排版/视觉变化，本轮无授权不改。

## 3. 状态
- 无代码改/noafter/no bump。仍6.0.209 HEAD4864e8e；dist shaCDE54AB5…C4487B284；回归1268/vstrict；CHANGELOG209。可选bu_logchart二层获得上述线索。
