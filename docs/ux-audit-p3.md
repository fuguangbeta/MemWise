# UX P3 · 交互控件只读审计（6.0.208，无行为改动）

> 2026-12-25 18:59 · 自然样本来自现有 data/memwise.log 的UX探针，未人为注入点击/语言切换。最终仍6.0.208，本轮无代码改、无bump、无after。

## 1. 交互路径与现有样本
| 交互 | 代码位置 | 现有探针/样本 | 结论 |
|---|---|---|---|
| 设置打开 | `_open_settings` memwise_gui.py:2924；结束记录:3463 | **n=1，105.0ms（max105.3）** | 仅有1自然样本；远不足中位/p95，不能定热点/优化 |
| 语言切换 | `_hard_rebuild_ui`:3485；记录:3602 | **n=0** | 没有切语言；不制造（会整树重建且影响用户窗口） |
| 点击优化 | `_on_optimize`:6627；记录:6635/6640/6647 | **n=0** | 未点优化；不启动清理 |
| 点击守护 | `_on_daemon` click_daemon_ms | n=38，sum49.0，mean1.29，max2.9ms | 只含启动守护动作，非完整清理；轻 |
| 悬停初始绑定 | `_hook_button_hover`:755；15次启动hook | hook总 n15 sum1.0 mean0.07 max0.5ms | 只量安装hook，不含悬停中每8ms tween；每帧st.configure(806)未单独采样 |
| 悬停动画帧 | `_to/step`:785-820（st.configure name, after(8） | 无 | **不能给n/中位/p95**；不凭早先“每帧configure”嫌疑直接改 |
| ToolTip显示 | class ToolTip:1322，_show:1375；构造记录_add_tip:2540 | tip_add n253 sum0.0 max0.1ms（只construction/绑定） | Toplevel创建/测量/显示本身无探针，无样本 |
| 右键托盘菜单 | `_show_tray_menu`:1993 | 无探针、无自然样本 | 没有数据 |
| 进程排行/10s刷新 | `_show_process_rank`:4207 | 无探针、无打开样本 | 没有数据 |
| 模式/语言/全局热键下拉/滚轮 | mode_combo bind `_on_mode_change` etc:2695,2699；settings combos2971/3105 | 无模式切换样本；滚轮只绑定禁用/滚动lambda | 无数据 |
| 图表窗口交互（<Configure>） | `_on_chart_configure`:6197，chart_draw | n344，sum2896，mean8.42，max588.5ms（跨运行含启动/入场） | 非纯交互；P2-b稳态n1=2.8ms；不拿588作交互改依据 |
| 拖动/滚动/列表 | 主窗、设置canvas bind:2955-59；无专测 | 无探针、无样本 | 没有数据 |
- 探针是逐窗聚合(n/last/max/sum/med/p95)，**不含跨窗合并raw值**；除n1的settings外，不能严谨给n≥10的跨次中位/p95。

## 2. 现有相关成本背景（非P3样本替代）
- P2-b已证实启动期 tip_add≈0、hover_hook总≤0.4ms；但`hover`每8ms步进configure和ToolTip `_show` Toplevel创建没有实测。
- chart_draw的稳态费用约2.8ms，max588.5来自跨运行/启动/入场混合——不能当点击延迟。
- 其余P2稳态任务tick_mem0.37ms/次、poll0.06ms/次、typewriter0.05ms/次已量；均不是交互路径数据。

## 3. 最大项/改法结论
- 唯一有多次天然样本的交互动作是点击守护(n38，1.29ms均值，max2.9ms)；它本身不是热点，且属于真实点击/异步清理流程。
- 设置打开105ms是唯一较大自然样本，但**n=1**不能定中位/p95，更不能预注册预期；language_switch/click_optimize没有样本，因此本轮没有“最大且可安全改”的候选。
- 未改任何代码、未生成交互（以免改变用户窗口/模式或清理），**无after数字**。建议下一步在获用户同意时用自身窗口事件生成：一次设置开/关、同语言重建不可人工切语言因改变设置需用户授权；hover/ tooltip/右菜单/排行需真实鼠标操作或开发态注入。当前最值得补样的是settings_open、语言重建、hover逐帧、Tooltip show。

## 4. 最终现场
- 仍6.0.208，dist sha1B6C788E…AB048E9，回归1268/vstrict OK，CHANGELOG208；本轮无CHANGELOG。未改动画/首帧/布局/功能/清理/安全门，未新增线程。
- 未做：ux_probe idle本轮无需（上轮visible-full1.783%已记录）；bu_logchart二层仍未拆。
