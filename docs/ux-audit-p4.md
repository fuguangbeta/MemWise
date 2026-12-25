# UX P4 · idle CPU 线程归因（6.0.208只读，无行为改）

## 1. 方法
- 进程PID25140，Windows Get-Process.Threads + TotalProcessorTime 差分的20秒窗口，PS `GetThreadDescription`读线程名；单核百分比=ΔCPU/Δwall；线程CPU时间以15.625ms时片为量化步长，小值可能为0。
- 场景A visible/full（主窗已恢复可见，静置20s）。场景B OS最小化隐藏20s（`ShowWindowAsync(SW_MINIMIZE)`，测后已恢复原窗口，MainWindowTitle正常）。**真正的托盘withdraw隐藏、以及extreme场景未采**：当前实例mode=full、不能为用户测量改其模式；实际tray需UI动作，本轮拒绝冒扰。不把B冒充tray。
- 只采线程CPU/内存，不改配置/清理/安全门/线程，不新线程。

## 2. 可见 / full / 静置20s（wall20.33s）
| 线程TID | 线程名/角色 | ΔCPU ms | %单核 | 占总CPU |
|---|---|---:|---:|---:|
|25480|未命名；启动最早，推定Tk主线程|171.88|0.845|44.0%|
|20940|Thread-4 (_dae_supervised)，engine daemon主循环|156.25|0.768|40.0%|
|11828|memwise-memory|31.25|0.154|8.0%|
|8112|memwise-emergency|15.62|0.077|4.0%|
|18348|memwise-reclaim|15.62|0.077|4.0%|
|其余24线程（含memwise-combine/process等）|各0（低于时片量化）|0|0|0|
|**合计**||**390.62**|**1.921%**|100%|
- 与上一轮 ux_probe 1.783%同量级；差值来自不同20s窗/采样方式。
- **归因账：Tk主线程~44%，engine daemon~40%，memory worker~8%，emergency/reclaim各4%。前两条占84%。** 主线程扣除P2b稳态周期任务约0.19个百分点后，其余约0.65个百分点是Tk事件循环空转/未计after/其他回调；engine daemon0.77个百分点含其轮询/调度/锁竞争，不能安全改动。

## 3. OS最小化隐藏 / full（仅辅助，不是真正tray）wall20.31s
| 线程 | ΔCPU ms | %单核 | 占总 |
|---|---:|---:|---:|
|25480 main |203.12|1.0|50%|
|20940 dae|78.12|0.385|19%|
|18348 reclaim|62.5|0.308|15%|
|8112 emergency|31.25|0.154|8%|
|31568(no name)|15.62|0.077|4%|
|14512 process|15.62|0.077|4%|
|**合计**|**406.23**|**2.0%**|100%|
- 最小化后总CPU并未下降（2.0% vs1.921%）；主线程仍1%且engine继续跑。此窗含最小化/恢复相关活动，不能当稳态tray。**未获得真正tray样本；extreme未采**。

## 4. footprint 20s趋势（不是5min，不能判漏）
- visible：WS 15.49MB→15.71MB（+0.22MB，期间min15.52/max15.71），private 37.31MB→37.31MB完全不变，handles389→391（+2），threads29→29。
- 最小化：WS9.61MB→14.84MB（最小化后/恢复工作集变动），private37.31MB不变，handles390→391，threads29→29。
- 仅20s，未做20s–5min长趋势；**无泄漏结论**。P2b可见/full20s avgWS13.39MB/private32.16MB与这里私有大差（37.31 vs32.16）来自时段/采样时间不同；不能直接同比。

## 5. 最大项与结论
- 最大是Tk主线程0.845%（约44%），其次engine daemon0.768%（40%）；两者必须维持现有心跳/引擎轮询与清理节奏，降它们会改时点/清理参数/线程模型→按红线记为**不可动/不改**。memory/emergency/reclaim三个worker合计16%是工作线程，未见可安全删的重复空转。
- 未做代码改动、无after、无版本bump。上一轮1.78%整体与这轮1.921%同量级；**可见/full静置账：Tk主线程≈0.85pp，engine daemon≈0.77pp，memory≈0.15pp，emergency≈0.08pp，reclaim≈0.08pp，其余≈0**。
- 最终仍6.0.208，HEAD720a075，dist sha1B6C788E…AB048E9；回归1268/vstrict；CHANGELOG208。可选未采真正tray/extreme/5min，建议P4按已测归因收尾或另奏用户授权采缺场景。
