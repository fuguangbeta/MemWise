# UX P2 · 主事件循环只读审计（截至6.0.207，无产品改动）

> 2026-12-25 18:35 快照 · 最终仍6.0.207.beta；本轮只读日志/源码审计，未改任何代码、未bump、无after。

## 1. D行 ui/ui25/ui150 数据
当前 data/memwise.log 有D行773（full410、extreme363；含跨日运行）。
| 模式 | n | ui最大迟到中位ms | 含ui>25窗 | 含ui>150窗 | 最差ui |
|---|---:|---:|---:|---:|---:|
| full |410|18.0|129 (31.5%)|5|280 |
| extreme |363|93|257 (70.8%)|140|2048 |
| 合计 |773|25|386|145|2048 |
- 用户给出的6.0.191 full基线（68窗中位15、>25 3/68即4.4%）仍是最干净基线；当前full是混合运行/负载更重数据，不能直接同比。**extreme下ui严重滞后**，说明负担主要随重清理/系统压力变化，不是单纯Tk回调自身。
- full最差窗（ui最大，uiw本地时间）：12-24 23:22:00 ui80/965、12-25 15:21:30 ui78/967、12-24 23:57:13 ui78/962、12-25 00:19:09 ui76/969、12-25 16:17:38 ui68/964。抽看三个最差窗同秒均有 `full_sweep` 日志完成（23:21:03 &23:22:01、15:21:25、16:17:38）；但这些窗都处在60s循环，404个full_sweep/412窗中有126/130高ui窗、275/282非高ui窗之前61s都有full_sweep→**同窗只能提示背景清理/GIL竞争，不能证明因果，不能降清理参数**。
- 高ui窗同窗UX：抽看有 refresh_mem_ms 小值(0.3–0.9)、chart_draw无日志；没有语言切换/设置打开记录。没有图表刷新与ui延迟的一一因果证据。

## 2. 主线程工作清单（代码事实 + 现有探针）
| 工作 | 频率/触发 | 可见性行为 | 单次实测 |
| `_lat_hb` heartbeat after50 |每50ms；全程 |始终 |只读perf_counter/lock，未计；ms级以下；它是测量器不是工作源 |
| `_poll_msg_queue` after250（下载中100） |每250ms |全程（托盘动作） |只queue读/检查，未单独探；低频轻量 |
| `_tick_mem_bar` after300 |每300ms；每tick取内存状态/渲染 | `not winfo_viewable or presenting`→**已不采样**但继续after300等待；托盘仍5s链 |未单独探；不能无证说大 |
| `_refresh_mem` after5000（另启动/wake/语言/动作显式调用） |每5s+事件 |全程（需更新托盘）；有tray GDI>=5s |当前日志n3549 sum7092 mean2.00 max282.2ms；**异常尖峰需继续拆** |
| `_upd_stats` 事件/初始化 |非固定周期，刷新统计 |仅调用时 |n7 mean0.14 max1.0ms |
| `_draw_chart` after50 debounce/事件+chart入场/after8动画 |事件/动画期 |图表绘制 |n14 mean8.50 max34.7ms；初次/入场包含，非稳态周期 |
| typewriter after8(?) 逐字/日志插入 |日志到达时 |受_suppress/可见控制 |未单独测；需按日志量看，不是固定周期 |
| hover tween after8/hook |鼠标进入后140ms等 |用户事件 |hook总mean0.3；动画只悬停时 |
| tooltip Toplevel |mouse enter后400ms |用户事件 |构建/绑定≈0；显示仅悬停 |
| watchdog `_check_watchdog` |启动5s后?之后600000ms |全程 |spawn_watchdog_ms仅启动n1 mean~8–34；存活检查未测但每10min |
| engine全量清理 full_sweep/采样/状态保存 |后台线程每~60s或持续 |不是Tk主线程 |不在主线程耗时表；会争GIL/CPU，是极端模式高ui的最强背景关联，但改它越红线 |
- `refresh_mem_ms`全日志UX窗776条：236窗max>25、54>50、19>100；同周期下一D若ui25>0有174/236（且高窗多在同秒出现）。**这只是相关性**：refresh_mem包含启动/wake的10–280ms首刷、渲染、tray更新，未拆成分；无法判定哪个可安全降。

## 3. 本轮改法结论
- 未改：当前能看到的复用/重复只有`_tick_mem_bar`与5s refresh都取内存状态；后者可能含tray GDI，前者无实测。未先量就改违反要求。
- 也不能改 `_tick_mem_bar`不可见时让链睡更久：只它一处会让恢复后的首个300ms节奏漂移（恢复点未必重排timer）；要同时改_present_window启动链=多于一处且改时点。当前它已做到“隐藏不采样”，仅每300ms空检查。
- 最大嫌疑是 `refresh_mem`的偶发282ms尖峰；现有探针包住了startup/wake/动画/tray，无法定位其中哪一项，也没有证据说明能降。故本轮遵守“找到可安全改法才改”→**零代码改动、无after、无bump**。下一步应只在read-only版把refresh拆 get_mem / tray_update / render_mem，测_poll、tick_mem、typewriter/图表事件后再动；或在P2收尾认其受后台清理GIL背景影响。
- 未做：idle CPU/footprint基线、bu_logchart二层拆（均为可选，时间未用）；无新探针，因此无新增CHANGELOG。

## 4. 最终现场
- 仍6.0.207，dist sha0D27D644…D7FB9DB3，回归1267/vstrict OK，CHANGELOG207。文档 commit见下；未push。
