# UX P1-f · bu_buttons 二层明细（6.0.205）与GC候选无改善回退（6.0.207）

> 2026-12-24 21:46 · 最终本地候选6.0.207 = 6.0.205观测面（只读逐按钮/hover探针）；行为、视觉、动画、时点未改。

## 1. 逐按钮与逐操作测量（6.0.205，n=10 startup；mean/med/p95/max ms）
| 按钮（create，包含ttk.Button()构造） | mean | med | p95 | max |
|---|---:|---:|---:|---:|---:|
| btn_opt「⚡优化」 |145.0|142.7|162.2|162.2|
| btn_dae「守护」 |10.7|11.1|11.5|11.5|
| btn_stop「停止」 |4.0|4.0|4.7|4.7|
| btn_excl「排除」 |5.0|4.7|8.6|8.6|
| btn_set「设置」 |6.4|6.2|7.8|7.8|
| **btn_log「📜学习日志」** |**222.4**|**220.1**|**247.2**|**247.2**|
| btn_game「游戏模式」 |9.1|9.0|10.2|10.2|
| btn_rank「进程排行」 |13.7|13.7|14.6|14.6|
- 前6个属于`bu_buttons_ms`：其mean394.1；6按钮create均值之和393.5，pack/tooltip≈0。后2个属于`bu_mode_ms`。
- **btn_log_create(222.4) + btn_opt_create(145.0)=367.4ms，占bu_buttons 394.1mean的93%**。不是8个平均；其余6个每个4–14ms。
- 同批整体：bu_buttons mean394.1 med390.7 p95440.4 max440.4；bu_logchart mean167.3 med165.3 p95176.6 max176.6；bu_mem32.1；bu_mode27.2；bu_stats8.8。

## 2. 按操作证据（同为6.0.205 n10；值为全启动合计或每次按钮）
| 操作 | 实测 | 结论 |
|---|---|---|
| ttk.Button()构造 | 上述8个，合计约439ms；opt+log占最大 | 唯一主要成本；发生在原生按钮控件创建，非我们的Python循环 |
| pack/grid | 8个按钮pack每次n10全部mean0.0/med0.0/p950.0/max0.0ms（四舍五入<0.05ms） | 不是成本；`_build_ui`无grid |
| tooltip | `_add_tip` in6.204/205: 每次启动14 calls, sum0.0,max0.0–0.1ms | 构造ToolTip/tr/3个bind均不是成本 |
| hover样式hook | `hover_hook_total_ms` mean0.3 med0.3 p950.4 max0.4；`hover_style_init_ms`0.0、`hover_btn_setup_ms`n8 sum≈0、`hover_btn_bind_ms`n8≈0 | 全部hook仅0.3–0.4ms；且它在ui_built之后（非bu_buttons） |
| 字体/宽度measure | `_build_ui`内检索及源码通读无`.measure(`、无tkfont字体创建；无ttk.Style()调用 | 执行路径中不存在该项；不是成本 |
| ttk.Style新实例 | `_build_ui`内 **0次**；整个`_hook_button_hover`只`st=ttk.Style()`一次（line764）；全文件15处Style调用多数是其他弹窗静态主题，不在构建热路径 | **不是每按钮新建Style** |
| 每按钮独立Style.configure | hover hook的`st.configure(name, foreground=...)`每按钮1次（n8 aggregated total≈0.0ms；整个hook0.3ms） | 无重复theme重算证据；不是成本 |
| font lookup/_ui_fg | 包含在hover setup n8 total≈0.0 | 不是成本 |
- 结论：**找不到“重复贵调用”**。没有每按钮`ttk.Style()`实例构造，没有重复字体创建/measure，`st.configure`8次合计不足0.5ms。两层拆完只有两个按钮的`ttk.Button()`构造偶发/稳定地慢（opt、log），其余操作<1ms级。

## 3. 候选6.0.206：假设自动GC造成两尖峰，实测无改善→回退
- 假设：8个按钮构造中有两个异常尖峰（正常4–14ms，opt145、log222），形态像Python循环GC暂停（在大量Tk对象分配时触发）。
- 一处最小改法：只在`__init__`的`self._build_ui()`包`gc.isenabled()/gc.disable()/finally gc.enable()`；不改UI/顺序/动画/时点。已先回归1268全绿。
- 同条件复测（6.0.206首启动）：`btn_opt_create=160.2ms`（before mean145.0/med142.7）、`btn_log_create=226.9ms`（before222.4）、`bu_buttons=413.9ms`（before mean394.1/med390.7）。两尖峰原样，**无改善**。因此GC不是这两个尖峰的成因（或至少暂停GC无效）。
- 按规则立即回退到6.0.207：移除gc候选和其断言，保留6.0.205只读per-button/hover探针；回归1267全绿、vstrict OK。没有再改其他候选。

## 4. 最终状态
- 6.0.207 exe 10,508,758 B / sha256 0D27D6447CBF4C2B1EB317AA39B1EED63B8626E0DB87301C68B05643D7FB9DB3；HEAD bc9cfd7(build207)←f0a43c3(fix207)←b7173e9(build206)←d4ba6e0(feat206)←498705d(build205)←e380fb7(feat205)。
- CHANGELOG累计207：205逐按钮只读；206构建期暂停GC（已回退）；207回退。回归1267（含逐按钮/hover接线断言）；version_audit OK；PID30840 6.0.207.beta启动。
- prev64=6.0.206 GC试改(B2484E00…)，prev63=6.0.205探针(353424DC…)，prev62=6.0.204。
- **未做**bu_logchart的二层拆分（可选）；未改界面/动画/清理/安全门/线程；未做idle CPU。下一候选需解释为何同一Tk Button调用仅opt/log慢，否则不宜再盲试。
