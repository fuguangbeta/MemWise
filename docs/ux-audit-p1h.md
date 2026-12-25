# UX P1-h · 6.0.210 命中缓存下的启动复测（只读，无改动）

> 2026-12-25 20:13 · 以6.0.210缓存命中后的n=10次实际启动为准；空缓存首启另列。本轮未改产品。

## 1. 命中缓存后续启动 n=10（ms，各相邻里程碑差）
| 阶段 | 中位 | p95 | max |
|---|---:|---:|---:|
| imports→init_start（imports块中位66.9：core.engine/config30.95、stdlib_tk29.0、其余≤3） |102.0|366.0|366.0|
| init_start→runtime_ready |46.0|48.0|48.0|
| runtime_ready→tk_ready |62.0|77.0|77.0|
| tk_ready→learner_loaded（state） |21.5|29.0|29.0|
| learner→efis |1.0|2.0|2.0|
| efis→sniffer |0.5|1.0|1.0|
| sniffer→engine |1.0|2.0|2.0|
| engine→build_ui_begin |0.0|1.0|1.0|
| **build_ui（命中缓存）** |**14.0**|87.0|87.0|
| ui_built→tray_ready |6.0|12.0|12.0|
| tray→watchdog_spawned |5.5|6.0|6.0|
| watchdog→init_done |60.0|68.0|68.0|
| init_done→run_start |0.0|0.0|0.0|
| run→hosts_ready（12个_HostToplevel） |57.5|72.0|72.0|
| hosts→present_begin |0.0|0.0|0.0|
| present_begin→present_start（含root.update首帧等） |173.0|217.0|217.0|
| present_start→present_done（淡入/图表入场） |235.0|249.0|249.0|
- 主要绝对里程碑中位：init102、runtime148.5、tk209.5、learner231、engine233.5、ui_built247.5、tray253.5、watchdog259、init_done318.5、hosts377.5、present_start562.5、present_done792。
- 有缓存 n10：build_ui中位14/p9587/max87（其中一次离群87；其余13–22）；ui_built247.5/p95610、present_done792/p951189。
- first空缓存启动另计：build_ui501/ui_built753/present_done1296；不能算常态。
- 与P1-e（无缓存）相比，build_ui由518→14，imports由81→66.9（不同时段噪声），其他段量级相近；无新增常规回归。

## 2. 最大的可动候选审查
- 目前最大非保护阶段是 `imports→init_start` 102ms（其中core.engine+captive config30.95、stdlib_tk29）；但 core.engine导入已聚合整个配置/Engine依赖，拆lazy会改变初始化顺序、全树/单例就绪时点，风险大且无独立可删项。
- `watchdog→init_done`60ms：该段含`winapi.is_elevated()/enable_reduct_privileges()`（安全权限）、`_poll_msg_queue()`（消化启动日志/引擎事件）、协议绑定和自启检查；都是安全/功能必需，未找到可删重复。
- `run→hosts_ready`57.5ms：建12个_HostToplevel是既定布局/窗口集，不能删。
- `present_begin→start173`与`start→done235`：前者已归因root.update首帧/ deiconify必需idle等受保护，后者是用户定稿动画，不动。
- **没有不经新细分就能证明安全的一处改法，本轮无代码改/noafter/no bump**；下一步若继续P1应先在隔离/观测版细分watchdog→init_done（权限调用 vs poll_msg_queue）再判断，否则归因为初始化固有。

## 3. 状态
- 仍6.0.210 HEAD89d4479；dist3B98B01F…D492780D81F；回归1268、vstrict、CHANGELOG210。本轮只加报告。
