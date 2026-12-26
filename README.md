# MemWise v6.0.246

> 当前开发版本 **v6.0.246**（6.0 系列累计 211 条；本地构建 **6.0.246.beta**，尚未发布）。在 6.0.246 发布前，GitHub Releases 上的上一正式版仍是最新可下载版本，旧发布资产保持不变；本版为 6.0 系列重构基线，旧配置与学习数据可沿用；EFIS 旧调参状态会先备份再整套重置，ERIS/校准旧文件会先备份再重建（详见 [更新日志](CHANGELOG.md)）。

[![版本](https://img.shields.io/github/v/release/fuguangbeta/MemWise?label=%E7%89%88%E6%9C%AC&color=blue)](https://github.com/fuguangbeta/MemWise/releases) ![平台](https://img.shields.io/badge/%E5%B9%B3%E5%8F%B0-Windows%2010%20%7C%2011-0078D4) ![依赖](https://img.shields.io/badge/%E4%BE%9D%E8%B5%96-%E9%9B%B6%E7%AC%AC%E4%B8%89%E6%96%B9-4CAF50) [![许可](https://img.shields.io/github/license/fuguangbeta/MemWise?label=%E8%AE%B8%E5%8F%AF)](https://github.com/fuguangbeta/MemWise/blob/main/LICENSE) [![Star](https://img.shields.io/github/stars/fuguangbeta/MemWise?label=Star&color=yellow)](https://github.com/fuguangbeta/MemWise/stargazers) [![总下载](https://img.shields.io/github/downloads/fuguangbeta/MemWise/total?label=%E6%80%BB%E4%B8%8B%E8%BD%BD&color=2ea44f)](https://github.com/fuguangbeta/MemWise/releases)

## 关于本工具 · *About This Tool*

MemWise 是一个运行在 Windows 用户态的内存整理工具。它的工作方式并不复杂：借助系统公开的内存管理接口，在内存吃紧时，把进程暂时不用的页面和系统缓存回收回来，让正在使用的程序有更充裕的空间。

在 Windows 上，内存管理本身是系统一直在做的事情——压缩、缓存、换页，自有其成熟的机制。MemWise 并不试图取代这些机制，也不对系统做任何修改。它只是在用户需要时，让回收发生得更主动一些、更可控一些。因此，你可以把它理解为一个"手动 + 定时"的补充，而不是一套额外的内存体系。

也正因为如此，有几件事需要提前说明。

MemWise 释放的是"暂时用不到的内存"，它不能让物理内存凭空变多。如果一台机器的内存确实不够用，最根本的解决办法是增加内存。本工具的意义在于，在无法立即升级硬件、或运行大型程序前需要快速腾出空间的时候，提供一个立即可用的选择。内存长期充裕的机器，其实并不需要这类工具——保持系统的默认管理，往往就是最好的状态。

回收的页面在被程序再次使用时需要重新加载，这通常表现为一瞬间的轻微延迟；清理系统缓存后，首次访问大文件也可能稍有变慢。这是内存管理本身的性质，并非工具的缺陷，也不会影响数据安全与程序稳定性。normal/deep/full 下各项系统操作均可单独关闭，页合并仅在 full/extreme 执行（full 下可单独关闭）；extreme 会强制全部操作。你可以根据自己对流畅度的要求自行取舍。

MemWise 的自动清理不终止进程、不挂起线程、不注入代码；进程排行提供手动终止单个进程的入口，需二次确认且受保护进程不可选。也默认不访问网络。它仅使用 Windows 公开的 API，代码以 MIT 许可完全开源。

MemWise 只有在你主动开启「检查更新」后，它才会向官方发布渠道（GitHub）读取版本号、更新包信息与各版本更新说明，不发送任何设备信息、不含任何标识符、不做任何统计。开启后它还能自动下载并校验（SHA-256）新版本、替换程序并自动重启，配置与学习数据不受影响；网络不可用时降级为提示，并给出官方发布页地址。需要说明的是，请求由 GitHub 接收，因此对方可见你的 IP——这是任何联网检查都无法回避的事实。

如果你正在为内存紧张而困扰，希望这个工具能帮上一点忙；也欢迎在使用中提出意见，让它变得更好。

**需要额外声明的是：** MemWise 永久免费，没有任何付费版本，也没有任何付费渠道。如果你是在某个下载站或商家处付费获得的，那不是作者的行为——这个工具始终可以在这里免费获取。遇到这类情况，请及时申请退款，并到 Releases 页面重新下载。

MemWise is a user-mode memory tidying tool for Windows. Its approach is simple: through the system's public memory-management interfaces, it reclaims idle process pages and system caches when memory runs tight, leaving more room for the programs you are actually using.

Memory management on Windows is something the system already does — compression, caching, and paging have their own mature mechanisms. MemWise does not try to replace them, nor does it modify the system in any way. It simply makes reclamation more proactive and more controllable, on your schedule. Think of it as a manual and scheduled supplement, not a separate memory system of its own.

A few things are worth saying plainly.

What MemWise frees is memory that is not being used right now. It cannot make physical memory larger than it is. If a machine genuinely does not have enough RAM, the fundamental solution is to add memory. The value of this tool lies in the moments when an upgrade is not immediately possible, or when you want to make room quickly before running something large. Machines with abundant memory rarely need such tools — leaving the system's defaults alone is often the best state.

Reclaimed pages are reloaded the next time a program needs them, usually as a momentary, barely noticeable delay; the first access to a large file after cache clearing may also be slightly slower. This follows from the nature of memory management itself — it is not a flaw of the tool, and it affects neither data safety nor program stability. Under normal/deep/full, each system operation can be disabled in Settings; page combining runs only in full/extreme and can be disabled in full. You can decide for yourself how this balances with your need for smoothness; extreme forces every operation.

MemWise's automatic cleanup never terminates processes, suspends no threads, and injects no code; the process list offers a manual, confirmation-protected way to end a single process (protected processes cannot be ended). By default it does not touch the network either. It uses only public Windows APIs, and the source is fully open under the MIT license.

MemWise reads the version number and update package information from the official release channel (GitHub) only after you enable "Check for Updates". It sends no device information, carries no identifier, and performs no analytics. Once enabled, it can also download a new version, verify it with SHA-256, replace the program and restart it automatically, your settings and learning data are unaffected; when the network is unavailable it degrades to a notice with the official release page address. One honest note: the request is received by GitHub, so the other side can see your IP — that is unavoidable for any online update check.

If memory pressure has been troubling you, I hope this tool helps a little; and if you have suggestions along the way, they would be most welcome.

**One more thing worth stating plainly:** MemWise is free, permanently — no paid edition and no paid channel of any kind. If you paid a download site or a reseller for it, that is not the author's doing; the tool is always available here at no cost. In such a case, please request a refund and download it again from the Releases page.

---

## 概述 · *Overview*

程序提供四种清理强度，差异体现为介入深度、对前台的打扰与目标占用。normal 做安全的用户后台与系统缓存回收（不做全局/壳层）；deep 额外清系统壳层/后台但保护前台；full 在保护前台进程树的前提下做更深的清理（不做全局，目标 30%，追加后台冷页定向 sweep 与合格后台进程的 EcoQoS 节能冻结）；extreme 进一步缩短冷却、忽略勾选，目标 20%，接受更多卡顿。默认模式为 normal。

守护模式用 1 秒级压力控制器持续判断回收时机，并按固定报告周期（默认 60 秒，周期长度可调）输出日志与图表；报告以设定周期为最早播报时刻，在途清理完成后才播报并换窗，不再显示待定或未闭合状态。每个窗口先执行进程主轮，主轮完成后执行基础覆盖：normal/deep 依次做自身、修改页、待机页与注册表缓存，full/extreme 依次做自身、注册表缓存、修改页与待机页。full/extreme 不依赖空闲：内存超过各自触发线且冷却结束时执行目标事务。full 保护前台、不做全局，目标事务走保护前台的壳层→修改页写回→待机页回收；extreme 执行配对 Reclaim 事务（全局回收→失败回退壳层→修改页写回→待机页回收），不保护前台。normal/deep 不做全局，目标事务只做修改页写回与待机页回收（deep 可含壳层）；normal/deep 均保护前台。程序为单一可执行文件，无第三方依赖，默认不联网、不安装驱动、不注册系统服务；自动清理不终止进程、不挂起线程、不注入代码（手动终止入口需二次确认）。normal/deep 在进程清理中保护系统核心与自身（系统层的 self 操作另行回收本程序工作集）；extreme 的系统级全局回收会清理系统/自身工作集（忽略勾选）；full 不做全局回收、遵守勾选。

Four modes of cleaning intensity are provided, differing in intervention depth, foreground disturbance and target usage. normal does safe user-background and selected system-cache reclamation (no global/shell pass); deep additionally trims system shell/background while protecting the foreground; full deepens cleanup while protecting the foreground process tree (no global pass, target 30%, plus a per-window bounded background cold-page sweep and EcoQoS hints for eligible background processes); extreme shortens the cooldown, ignores checkboxes and targets 20%, accepting more stutter. The default mode is normal.

Guard mode uses a 1-second pressure controller to decide when reclaim runs, and emits logs and the chart on a fixed report cycle (60 seconds by default; adjustable). Reports do not wait for any cleanup job; a window that is in flight is marked pending and its completed work is counted in a later window. Each window first runs the process main round and, once it completes, base coverage: normal/deep run self, modified pages, standby and registry cache; full/extreme run self, registry cache, modified pages and standby. full/extreme do not depend on idle: once memory exceeds their trigger line and the cooldown has elapsed, they run a paired transaction—global reclaim, a shell fallback if global fails, modified-page write-back and standby purge; normal/deep do no global pass, and their target transaction does modified-page write-back and standby purge (deep may include the shell); normal and deep both protect the foreground. The program is a single executable with no third-party dependencies; it is offline by default, installs no driver and registers no system service. During operation it terminates no process, suspends no thread and injects no code. normal/deep protect system-critical processes and MemWise itself during process trimming (the system-level self operation reclaims MemWise's own working set separately); extreme global system reclaim trims system/self working sets (it ignores operation checkboxes); full does no global pass and honours checkboxes.

---

## 快速开始 · *Quick Start*

1. 自 [Releases](https://github.com/fuguangbeta/MemWise/releases) 获取最新正式版 MemWise.exe，体积约 10 MB。
2. 将其置于可写目录（例如 D:/MemWise/）。目录不可写时，程序将提示配置与学习数据无法持久化。
3. 以管理员权限运行。待机缓存、脏页写回、文件缓存、卷缓存与注册表缓存等系统级操作需要管理员权限；标准权限下程序可运行，但上述能力不可用。
4. 托盘图标出现后程序进入常驻状态。需立即释放内存时，点击「优化」或使用全局热键（默认 Ctrl+Shift+M），程序按当前模式执行一次优化（守护未运行时进程执行三轮，守护运行中执行一轮，系统事务只执行一次）；需持续维护时，点击「守护」。
5. 其余参数于「设置」中调整：清理模式、统计/图表周期、紧急阈值、开机自启、托盘行为、语言、日志与更新。

1. Obtain the latest official MemWise.exe from Releases; the binary is about 10 MB.
2. Place it in a writable directory, for example D:/MemWise/. If the directory is read-only, the program reports that settings and learning data cannot be persisted.
3. Run it with administrator rights. System-level operations such as standby purging, dirty-page write-back, file-cache clamping, volume flushing and registry cache clearing require administrator privileges; under standard privileges the program runs, with those capabilities unavailable.
4. Once the tray icon appears the program is resident. To release memory immediately, select Optimize or use the global hotkey (Ctrl+Shift+M by default), and the program performs one optimization in the current mode (three process rounds while Guard is off, one while Guard is running, and a single system transaction). For continuous maintenance, select Guard.
5. All remaining parameters are adjusted in Settings: cleaning mode, stats/chart cycle, emergency threshold, autostart, tray behaviour, language, logging and updates.

---

## 四种模式怎么选 · *Choosing a Mode*

四种模式在介入深度、对前台的打扰与目标占用之间取舍。被回收的页面在再次访问时需重新读入，这是固有的代价；extreme 以高频系统级回收换取更低的已用内存；full 在保护前台的前提下加强清理，normal/deep 优先保障前台流畅。

| 模式 | 行为特征 | 适用场景 |
|---|---|---|
| **normal**（默认） | 安全日常：不做全局/壳层；Memory 基础与目标事务做 modified/standby，另按勾选清系统缓存；保护前台；目标 50% | 日常使用；首次使用建议自该模式开始 |
| **deep** | 不打扰：目标事务可含系统壳层（保护前台、跳过 dwm）与 modified/standby，不做全局；保护前台；目标 40% | 内存长期偏紧，希望前台流畅 |
| **full** | 保护前台进程树（含同程序实例与子进程）的深度清理：不做全局；目标事务走壳层→modified→standby；主轮后追加后台冷页定向 sweep（单窗≤2GB/750ms）并对合格后台进程设 MemoryPriority=1 + EcoQoS；3 秒冷却；目标 30%；按勾选；完成后仍超目标不因结果退避（B 优先） | 内存告急但要保持前台流畅 |
| **extreme** | 最低内存优先：3 秒冷却、忽略勾选、无游戏模式；目标 20%；进入时二次确认（可勾选不再弹出）；可清前台；Combine 强制；**B 优先：目标未达时不因“完成后仍高于目标”退避，仅释放 <64MB 才低产；gap 轮也按 extreme 守卫/忽略勾选** | 只在意内存数字、接受卡顿/磁盘抖动的专家用户 |

模式由「清理模式」下拉框切换，无需重启；当前窗口仍按旧模式完成并正常计算效率，下一报告窗口起按新模式执行，摘要会显示「下回合清理模式：旧→新」。手动优化按当前模式执行；内存达到紧急阈值时，程序自动执行一次紧急清理（进程按 full 参数，系统只做 self、modified、standby、registry，不做全局、IO 与 Combine）。normal/deep/full 的游戏模式启用期间，磁盘类系统操作、全局/壳层事务与 Combine 跳过，游戏进程树受保护；extreme 不启用游戏模式。表中的目标是**模式固定目标**（normal 50 / deep 40 / full 30 / extreme 20），由模式策略单一给值，EFIS 不再调整目标；full/extreme 提前 2 个百分点触发。目标是压力目标，不是物理硬保证；extreme 20 为 best-effort，实测可能高于目标。

The four modes trade intervention depth, foreground disturbance and target usage. Reclaimed pages must be read back on their next access, which is the inherent cost; extreme trades high-frequency system reclaim for a lower used-memory figure; full protects the foreground process tree and adds a targeted background cold-page sweep plus EcoQoS hints for eligible background processes, while normal/deep prioritise foreground smoothness.

| Mode | Behaviour | Suitable for |
|---|---|---|
| **normal** (default) | Safe daily: no global/shell pass; Memory base and target transaction use modified/standby, plus selected system caches; protects foreground; target 50% | Everyday use; recommended as the starting mode |
| **deep** | Unobtrusive: target transaction may include system shell (protects foreground, skips dwm) plus modified/standby, no global pass; protects foreground; target 40% | Tight memory while the foreground stays smooth |
| **full** | Deeper cleanup protecting the foreground process tree (same-name instances and children): no global pass; target transaction is shell→modified→standby; after the main round a bounded background cold-page sweep (≤2GB / 750ms per window) and MemoryPriority=1 + EcoQoS for eligible background processes; 3 s cooldown; target 30%; honours checkboxes; B-first (staying above target does not cause result backoff) | Tight memory with a smooth foreground |
| **extreme** | Lowest memory first: 3 s cooldown, ignores checkboxes, no Game Mode; target 20%; confirmation on entry (can be suppressed with "don't show again"); may trim foreground; Combine forced; **B-first: being above target after a target transaction never triggers backoff, only release <64MB does; gap rounds also use the extreme guard and ignore operation checkboxes** | Expert users who care only about the number and accept stutter/disk churn |

The mode is switched in the Mode dropdown; no restart is needed. The current window still finishes under the old mode and calculates efficiency normally; the new mode starts with the next report window, and the summary shows "Next cycle cleanup mode: old→new". Manual optimization uses the current mode; when memory reaches the emergency threshold the program runs an emergency cleanup (processes use full parameters; system work is limited to self, modified, standby and registry, with no global, IO or Combine). In normal/deep/full, while Game Mode is enabled, disk-class system operations, global/shell transactions and Combine are skipped and the game process tree is protected; extreme never enables Game Mode. The targets in the table are **fixed per mode** (normal 50 / deep 40 / full 30 / extreme 20) and are the single source in ModePolicy; EFIS no longer changes the target (full/extreme trigger 2 points early). A target is a pressure goal, not a physical guarantee; extreme 20 is best-effort and usage may stay above it.

---

## 守护模式 · *Guard Mode*

点击「守护」启动，点击「停止」终止。关闭窗口时默认弹窗选择最小化到托盘或退出（也可在「设置 → 窗口与托盘」固定为直接最小化或退出）；最小化后程序继续驻留托盘，托盘图标指示当前内存占用。

1 秒级压力控制器持续判断回收时机；报告按设定周期（默认 60 秒，10 到 3600 秒；周期长度不受内存波动影响，等于设置值）到点后等待在途清理完成，再输出 T1/C/B/O 与图表。每个窗口先执行进程主轮，主轮完成后执行基础覆盖（normal/deep 为 self→modified→standby→registry，full/extreme 为 self→registry 后 modified→standby）；此后由 1 秒控制器在满足触发、冷却与静默条件时提交目标事务（单飞，不与主轮/基础并行）：full/extreme 执行配对 Reclaim（global→modified→standby，global 失败回退壳层）；normal/deep 只做 modified/standby（deep 可含壳层），不做全局。目标事务完成后才开始计冷却（full 6 秒、extreme 3 秒、deep 3 秒、normal 30 秒），连续低产会退避（上限 60 秒）；报告前有一段静默期，期间不启动目标事务。

内存达到紧急阈值时立即执行紧急清理，不等后续周期；紧急窗口标记后不参与效率与调参学习。状态可通过三处观察：统计行（系统操作次数、进程清理次数、累计释放）、日志区的最近事件，以及图表中逐轮的释放柱与效率折线；文件日志每周期另有 T1/C/B/O 行（B 行记录忙时均值/峰值/超目标 tick/目标事务的全局与壳层轮数/守卫跳过/控制器 CPU）。未闭合窗口的汇总显示「本轮优化统计待定（清理仍在进行，完成量计入后续窗口）」；图表对应柱按待定显示（悬停「释放 待定」、标题「本次优化 待定」），不计算效率，完成量计入后续窗口；闭合窗口真实完成量为 0 时显示 0.0MB，不计算百分比。未闭合窗口包括主轮/基础/IO/Combine/目标事务在途（目标事务含提交或回调未完成）及游戏、紧急清理、故障等情形；游戏窗口与未闭合窗口不参与 ERIS 效率与 EFIS 调参学习。

**手动优化。** 不在守护中时，点击「优化」或按热键执行三轮进程清理后接一次系统事务；守护运行中则执行一轮进程清理后接一次系统事务。手动期间暂停守护调度与报告、等待在途任务收敛，并独占清理串行锁；手动结果单独展示，不计入守护周期统计。full/extreme 的系统事务包含配对 Reclaim、IO 与 Combine；normal/deep 走 Memory 基础与 IO，不做 Combine。守护运行中检测到游戏时，主界面的手动优化跳过。

日常无需干预。建议将常用游戏进程名加入「设置 → 游戏模式」，游戏运行期间程序自动降低介入；统计/图表周期、紧急阈值与关窗行为均可配置。机制细节见 [附录 A](docs/appendix.md#a)。

Guard is started with Guard and terminated with Stop. By default, closing the window prompts you to minimize to the tray or exit (this can be fixed to minimize or exit under Settings, Window and Tray); once minimized the program stays in the tray, where the icon indicates current memory usage.

A 1-second pressure controller decides when reclaim runs; T1/C/B/O and the chart are emitted on the configured fixed report cycle (60 s by default, 10 to 3600 s; the cycle length is unaffected by memory fluctuations and equals the setting), without waiting for any cleanup job. Each window first runs the process main round and, once it completes, base coverage (normal/deep: self→modified→standby→registry; full/extreme: self→registry, then modified→standby); afterwards the 1-second controller submits a target transaction single-flight, never overlapping main or base, when trigger, cooldown and quiet conditions are met: full/extreme run the paired Reclaim (global→modified→standby, shell fallback if global fails); normal/deep run modified/standby only (deep may include the shell) and no global. The target cooldown starts at completion (full 6 s, extreme 3 s, deep 3 s, normal 30 s), with a low-yield backoff up to 60 s; a quiet period before each report suppresses target starts.

When memory reaches the configured threshold an emergency cleanup executes immediately rather than waiting for a later cycle; the emergency window is marked and excluded from efficiency scoring and tuning. State is observable in three places: the statistics row (system operations, process trims, cumulative release), the recent events in the log area, and the per-cycle release bars and efficiency line in the chart; the file log writes T1/C/B/O lines per cycle (B records busy-window average/peak, above-target ticks, global and shell rounds from target transactions, guard skips and controller CPU). An unclosed window's summary shows "本轮优化统计待定" (statistics pending; work in progress, counted in a later window); its chart bar is marked pending (hover "释放 待定", title "本次优化 待定"), carries no efficiency score and its completed work counts in a later window; a closed window with a true zero shows 0.0MB and no percentage. Unclosed windows include in-flight main/base/IO/Combine or target work (a target transaction covers submission and callback), as well as games, mode/operation changes, emergency cleanup and faults; game windows and unclosed windows do not participate in ERIS efficiency or EFIS tuning.

**Manual optimization.** With Guard off, Optimize or the global hotkey runs three process rounds followed by one system transaction; while Guard is running it runs one process round followed by one system transaction. During manual work, guard scheduling and reporting pause, in-flight jobs are allowed to finish, and the cleanup serialization lock is held exclusively; manual results are still returned via opt_done; while Guard is running, their released amounts and operation records count into the current window ledger and the next periodic report, and manual completion no longer restarts the window. In full/extreme the system transaction includes the paired Reclaim, IO and Combine; in normal/deep it runs the Memory base and IO, with no Combine. While Guard is running and a game is detected, the main-window manual button is skipped.

No routine intervention is required. Adding frequently used game process names under Settings, Game Mode causes the program to reduce its intervention automatically while those games run; stats/chart cycle, emergency threshold and close behaviour are configurable. Implementation details are given in [Appendix A](docs/appendix.md#a).

---

## 清理范围与保护边界 · *Scope and Protections*

执行范围：normal/deep 的进程主轮回收用户后台闲置页（L3 深度聚合按模式触发）；主轮完成后执行基础覆盖，normal/deep 依次做自身工作集、修改页写回、待机页回收与注册表缓存，full/extreme 依次做自身、注册表缓存、修改页写回与待机页回收；之后由 1 秒压力控制器按触发、冷却与静默条件提交目标事务：full 保护前台、不做全局（目标为保护前台的壳层→修改页写回→待机页回收）；extreme 执行“全局工作集回收→（失败回退壳层）→修改页写回→待机页回收”，normal/deep 只做修改页写回与待机页回收，deep 可在修改页之前逐进程清系统壳层（保护前台、跳过 dwm），normal/deep 不做全局。extreme 的全局与 full/extreme 的壳层仅在 `ws` 与 `modified` 同时授权时执行；extreme 强制全部操作。基础覆盖中的自身工作集属于系统操作：至少勾选 modified、standby、volume、filecache、registry 之一才执行（extreme 恒执行），仅勾选 ws 时不执行。IO（volume→filecache）与 Combine 是辅助 lane：Combine 只在 full/extreme 执行（full 遵守 `combine_enabled`，extreme 强制），二者不计入 `cycle_freed`，只进入 O 行与净下降。

自动清理明确不执行：终止进程、挂起线程、注入代码、修改系统设置或注册表策略、安装驱动、注册系统服务；进程排行中的手动终止入口除外（需二次确认，受保护进程不可终止）。

保护范围：normal/deep 在进程清理中保护硬关键系统进程、系统支持组件、服务宿主、系统压缩池、排除列表、游戏进程树与自身；deep 的目标壳层额外保护前台 PID 树，只逐进程清壳层（跳过 dwm 与前台）。extreme 的全局回收会清系统核心、自身与前台（忽略勾选、不启用游戏模式），仅建议在明确知情后使用；full 保护前台、不做全局回收（遵守勾选、跳过游戏并遵守 `combine_enabled`）。normal/deep 的系统层 self 操作会单独回收本程序工作集。

Scope: normal/deep reclaim user-background idle pages in the process main round (L3 deep aggregation triggers by mode). After the main round, base coverage runs: normal/deep run self working set, modified-page write-back, standby purge and registry cache clearing; full/extreme run self, registry cache, modified-page write-back and standby purge. Afterwards the 1-second pressure controller submits a target transaction when trigger, cooldown and quiet conditions are met: full/extreme run global working-set reclaim → (shell fallback on failure) → modified-page write-back → standby purge; normal/deep run modified-page write-back and standby purge only, with deep allowed to trim the system shell per process before modified pages (protecting the foreground and skipping dwm), and no global. Global and shell operations run only when both `ws` and `modified` are authorised; extreme forces all operations. Base-coverage self is a system operation: it runs only when at least one of modified, standby, volume, filecache or registry is authorised (extreme always runs it); selecting only `ws` skips self. IO (volume→filecache) and Combine are auxiliary lanes: Combine runs only in full/extreme (full honours `combine_enabled`, extreme forces it); neither counts toward `cycle_freed`, and both appear only in O and the net drop.

Automatic cleanup explicitly excludes terminating processes, suspending threads, injecting code, modifying system settings or registry policy, installing drivers, and registering a system service; the manual terminate action in the process list is separate and requires confirmation (protected processes cannot be ended).

Protected scope: normal/deep protect hard-critical system processes, system support components, service hosts, the memory compression pool, exclusions, the game tree and MemWise itself during process trimming; the deep target shell additionally protects the foreground PID tree and skips dwm. full/extreme global reclaim trims system-critical processes, MemWise itself and the foreground (full skips games and honours checkboxes and `combine_enabled`; extreme ignores checkboxes and disables Game Mode). Use only with explicit consent. The system-level self operation in normal/deep also reclaims MemWise's own working set.

---

## 界面导览 · *Interface Tour*

主窗口由四个区域构成。窗口尺寸固定，不支持最大化与拖拽缩放。

顶部为内存状态条，显示当前占用百分比，颜色随占用水平变化，右侧为对应数值。

其下为按钮行：优化（按当前模式执行一次优化）、守护与停止（后台常驻开关）、排除、设置、学习日志、游戏模式、进程排行。

再下为模式与统计：左侧为清理模式选择，右侧为本次运行以来的累计值（系统操作次数、进程清理次数、累计释放），最右为已学习进程数；该行按周期刷新。

底部为日志与图表。日志区显示最近事件，组内完整显示，组间按 7 行规则决定是否清旧内容；图表区每轮一根柱，柱高为该轮释放量，折线为效率评分，悬停可查看该轮数值与主导因素（未闭合窗口显示待定、不计算效率，游戏窗口不计算效率），图表下方为平均释放、峰值释放与平均效率。

进程排行窗口列出当前进程的内存占用、CPU 用量与学习状态，支持排序，打开期间每 10 秒自动刷新；右键可为指定进程设置工作集上限；选中非保护进程后也可手动终止（有确认提示，自动清理不会终止进程）。学习日志窗口提供更细的画像数据：样本量、可信度、收益比、偏差、趋势、泄漏标记、清理次数与试探成败。设置面板分为十二栏：语言、显示、启动、窗口与托盘、清理、游戏模式、守护、日志、更新、全局热键、重置、配置传输。其中日志栏提供「打开日志文件」与「打开数据目录」两个排障入口，反馈问题时可直接定位文件，无需手工查找路径。

The main window comprises four regions.

At the top, the memory status bar displays current usage as a percentage, with colour following the usage level and the corresponding value on the right.

Below it, the button row: Optimize (one optimization in the current mode), Guard and Stop (the background switch), Exclusions, Settings, Learning Log, Game Mode, and Process Ranking.

Next, mode and statistics: the cleaning-mode selector on the left, and on the right the cumulative values since launch (system operations, process trims, cumulative release), with the number of learned processes at the far right. The row refreshes per cycle.

At the bottom, logging and charting. The log area displays recent events, each group in full, with a seven-line rule deciding whether older content is cleared between groups. The chart draws one bar per cycle, its height being that cycle's release, and a line for the efficiency score; hovering reveals the values and dominant factors for that round (an unclosed window shows pending and carries no efficiency score; a game window carries no efficiency score), with average release, peak release and average efficiency below.

The Process Ranking window lists current processes with memory usage, CPU usage and learning state, supports sorting and refreshes every 10 seconds while open; right-clicking sets a working-set cap for the selected process. The Learning Log window provides more detailed profile data: sample count, confidence, benefit ratio, deviation, trend, leak flag, trim count and probe outcomes. Settings comprises twelve sections: Language, Display, Startup, Window and Tray, Cleaning, Game Mode, Guard, Logging, Update, Global Hotkeys, Reset, and Config Transfer. The Logging section also offers "Open log file" and "Open data folder" so you can reach these files directly when reporting a problem.

---

## 日志 · *Logging*

文件日志默认关闭。于「设置 → 日志」中开启后，记录写入 data/memwise.log；文件达到容量上限后自动轮转，上一份历史另存一份。崩溃信息单独写入 data/memwise_crash.log。

通常无需关注；需确认执行情况或反馈问题时查阅。反馈时建议附最近一两百行日志、当时的清理模式与可复现问题的操作步骤。日志仅存储于本机，程序不上传任何内容。文件中的高密度短行采用压缩记录格式：每个报告周期写入 T1（26 列）、C（18 列）、B（10 列）、O（系统操作）各一行，另有启动设置 S 与辅助诊断 R/L/P；T1 末列 pending 列出未完成标记（目标事务提交/回调在途记为 target，process lane 在途记为 proc，另有 main、base、io、comb 等），pending 为 `-` 表示窗口闭合；字段含义见 [日志规范](docs/log-schema.md)（摘要见 [附录 A](docs/appendix.md#a)）。

File logging is disabled by default. When enabled under Settings, Logging, records are written to data/memwise.log; the file rotates automatically once its capacity is reached, archiving the previous file. Crash information is written separately to data/memwise_crash.log.

It normally requires no attention; consult it to confirm what executed or when reporting an issue. A report should include the last one or two hundred lines, the cleaning mode in use, and reproducible steps. Logs are stored locally and nothing is uploaded. The dense short lines in the file are a compact record format: each report cycle writes one T1 (26 columns), C (18 columns), B (10 columns) and O (system operations) line, plus the startup S line and auxiliary R/L/P diagnostics; the final T1 column pending lists incomplete markers (target for a target transaction in submission/callback, proc for the process lane in flight, plus main, base, io, comb and others), and pending `-` means the window is closed; see the [log schema](docs/log-schema.md) (summary in [Appendix A](docs/appendix.md#a)).

---

## 游戏模式 · *Game Mode*

于「设置 → 游戏模式」中添加游戏进程名后自动启用；亦可于主界面手动启用，手动状态持续至手动关闭。

启用期间：游戏进程树不参与清理；磁盘类系统操作（volume、filecache）、全局/壳层事务与 Combine 跳过，以避免磁盘竞争；Memory 基础只做自身工作集、低优先待机页与注册表缓存；游戏之外的进程按当前模式继续回收，目标事务不提交；守护节奏与 gap 间隔不因游戏改变；守护运行中检测到游戏时，主界面的手动优化跳过。

**Extreme 是例外**：Extreme 不避让游戏，也不允许进入游戏模式；主界面游戏模式按钮点击只弹提示，自动检测不会启用游戏模式。

识别以进程名为准，同名进程全部覆盖，配置一次即可；游戏启动与退出实时识别，无需等待周期。

Adding a game's process name under Settings, Game Mode enables the mode automatically; it may also be enabled manually from the main window, and manual activation persists until disabled.

While enabled: the game process tree is not trimmed; disk-class system operations (volume, filecache), global/shell transactions and Combine are skipped to avoid disk contention; the Memory base only runs self, low-priority standby purge and registry cache clearing; processes outside the game continue to be reclaimed in the current mode and target transactions are not submitted; the guard rhythm and gap interval are unchanged by a game; while Guard is running and a game is detected, the main-window manual optimize is skipped.

**Extreme is the exception**: it does not avoid games and cannot enter Game Mode; clicking the Game Mode button only shows a notice, and automatic detection never enables it.

Detection is by process name and covers every process of the same name, so configuration is performed once. Game start and exit are recognised in real time, without waiting for a cycle.

---

## 安全边界 · *Safety Boundaries*

以下边界按模式分级；系统项按模式分层处理，不使用单一名单。

硬关键系统进程/系统支持/服务宿主/压缩池在 normal/deep 的进程清理中受保护；extreme 的全局回收会清理它们（这是压向目标的必要代价）；full 保护前台进程树并做后台冷页定向 sweep（不做全局回收）。排除列表中的程序在进程清理与壳层回退中受保护（全局清空除外，无法逐个排除）。游戏运行期间，full 跳过全局/壳层事务、IO 与 Combine 并保护游戏进程树；extreme 不启用游戏模式。extreme 的全局回收会清自身工作集；normal/deep 的系统层 self 操作也会回收自身工作集。

normal 与 deep 保护前台并避让活跃/刚切走的程序；deep 的壳层清理逐进程进行（跳过 dwm 与前台），只在目标事务中按 5 秒间隔触发。full/extreme 不按空闲判定，只受鼠标拖拽、游戏、冷却、报告前静默与压力触发约束；full 保护前台进程树（含同程序实例与子进程），extreme 可清前台、更激进。

工作集上限仅限制物理占用，不影响提交内存；系统目录下的进程不允许设置。连续失败的任务进入递增冷却，成功后逐步恢复。

The boundaries below are tiered; system items follow mode tiers rather than one all-or-nothing list.

Hard-critical system processes, support components, service hosts and the compression pool are protected during process trimming in normal/deep; extreme global reclaim trims them (the necessary cost of pressing toward the target). Programs in the exclusion list are protected in process trimming and shell fallback (global reclaim cannot exclude them individually). While a game runs, full skips global/shell transactions, IO and Combine and protects the game tree; extreme cannot enter Game Mode. full/extreme global reclaim trims MemWise's own working set; the system-level self operation in normal/deep also reclaims it.

normal and deep protect the foreground and avoid active or recently switched-away programs; deep trims the shell per process (skipping dwm and the foreground) only in target transactions, at 5-second intervals. full/extreme do not use idle criteria; they are constrained by mouse-drag, game, cooldown, pre-report quiet period and pressure triggers. full protects the foreground process tree (same-name instances and children); extreme may trim foreground pages and is more aggressive.

A working-set cap limits physical usage only and leaves commit memory unaffected; processes under the system directory cannot be capped. Consecutively failing tasks enter an escalating cooldown and recover progressively after success.

---

## 命令行与自动化 · *Command Line and Automation*

发布版的 `MemWise.exe` 只提供图形界面；命令行入口由源码包中的 `memwise.py` 提供（需要 Python 环境）。常用子命令：

| 命令 | 作用 |
|---|---|
| status | 打印当前内存状态 |
| learn [分钟] | 观察并记录进程行为，默认 10 分钟 |
| optimize [--mode n|d|f|e] [--extreme] | 执行一次优化（一轮进程 + 一次系统事务），可指定模式 |
| daemon [--mode n|d|f|e] [--minimized] | 以命令行方式运行守护 |
| profile <pid> | 查看某个进程的详细画像 |
| export [--config-only] / import | 导出、导入配置包；加 --config-only 时不带学习数据 |
| service [remove] | 安装或移除开机 SYSTEM 计划任务（MemWiseDaemon，无需登录；需管理员） |
| reset | 恢复出厂设置 |

命令行与界面共用同一份配置与学习数据，同一时刻只有一个实例在跑，避免两边同时清理互相干扰。

配置包包含配置、学习数据与调参/效率平滑窗；不包含运行日志、崩溃日志与效率校准文件（校准随机器，导入后重新标定）。

The release `MemWise.exe` provides the graphical interface only; the command-line entry point is `memwise.py` in the source tree (requires Python).

| Command | Purpose |
|---|---|
| status | Print the current memory state |
| learn [minutes] | Observe and record process behaviour, 10 minutes by default |
| optimize [--mode n|d|f|e] [--extreme] | Run one optimization (one process round followed by one system transaction), optionally in a given mode |
| daemon [--mode n|d|f|e] [--minimized] | Run Guard from the command line |
| profile <pid> | Show the detailed profile of one process |
| export [--config-only] / import | Export or import a configuration package; --config-only leaves learning data out |
| service [remove] | Install or remove the boot SYSTEM scheduled task (MemWiseDaemon; no login; administrator needed) |
| reset | Restore factory settings |

The command line and the window share one set of settings and learning data, and only one instance runs at a time, so the two paths never clean over each other.

A config package contains settings, learned data and tuning/efficiency smoothing windows; it excludes run logs, crash logs and the efficiency calibration file (calibration is machine-specific and is rebuilt after import).

---

## 配置项 · *Configuration*

配置文件是 config/config.yaml；多数配置（清理模式、黑名单、清理深度、紧急阈值、日志开关等）保存后约 5 秒内自动生效，其余重启后生效；界面上的改动会即时写回该文件。

| 键 | 默认值 | 说明 |
|---|---|---|
| clean_mode | normal | 清理模式：normal / deep / full / extreme |
| interval | 60 | 固定报告周期，10 到 3600 秒；报告不等清理任务（控制器始终 1 秒级运行） |
| gap_seconds | 12 | 进程 gap 轮基准间隔，8 到 20 秒；运行期按每进程释放与回涨在 8 到 20 秒内自适应，只做进程清理，不触发系统操作 |
| clean_passes | 4 | 单个进程最多深清轮数，2 到 6；full/extreme 固定 6 轮 |
| clean_operations | ws、standby、modified、volume、registry | 六个系统操作开关：ws、standby、modified、volume、registry、filecache；默认前五项。全局与壳层（含 deep 的壳层清理）需要 ws 与 modified 同时授权；extreme 强制全部操作 |
| combine_enabled | true | 页合并开关，与六项操作解耦；仅 full/extreme 执行页合并，full 遵守此开关，extreme 强制开启 |
| emergency_threshold | 80 | 紧急清理的使用率阈值，50 到 99 |
| emergency_abs_pct | 0 | 可用内存兜底阈值，0 表示关闭 |
| hotkey / game_hotkey | ctrl+shift+m / ctrl+shift+g | 全局热键 |
| game_processes | 空 | 游戏进程名列表，同名进程全部保护 |
| close_action | ask | 关窗行为：ask / minimize / exit |
| tray_left_action | show | 托盘左键：show / clean |
| auto_start_admin | false | 管理员权限开机自启 |
| auto_start_minimize | false | 开机自启后直接最小化到托盘 |
| auto_start_daemon | false | 用命令行守护（SYSTEM 开机任务）随系统启动 |
| never | 空 | 排除名单（进程名列表，自动补 .exe） |
| extreme_warning_ack | false | 已确认极限模式风险提示 |
| log_to_file | false | 是否写文件日志 |
| language | zh_CN | 界面语言：zh_CN / en |
| ui_animation | true | 界面动效 |
| update_check | false | 是否检查更新 |
| update_auto_apply | true | 检查到新版本后是否自动下载替换 |
| update_proxy | 空 | 更新代理，留空使用系统代理 |
| ws_caps | 空 | 工作集硬上限规则，最多 32 条 |

The configuration file is config/config.yaml. Most settings (cleaning mode, exclusions, cleaning depth, emergency threshold, file logging and more) take effect within about 5 seconds of saving; the rest apply after a restart. Changes made in the interface are written back immediately.

| Key | Default | Meaning |
|---|---|---|
| clean_mode | normal | Cleaning mode: normal, deep, full or extreme |
| interval | 60 | Fixed report cycle, 10 to 3600 seconds; reports do not wait for cleanup jobs (the controller runs at 1-second granularity) |
| gap_seconds | 12 | Base interval between gap process rounds, 8 to 20 seconds; adapts within 8 to 20 seconds from per-process release and refill, process cleanup only with no system operations |
| clean_passes | 4 | Maximum deep rounds per process, 2 to 6; full/extreme use 6 |
| clean_operations | ws, standby, modified, volume, registry | Six system-operation switches: ws, standby, modified, volume, registry, filecache; the first five are on by default. Global and shell operations (including the deep shell) require both ws and modified; extreme forces all operations |
| combine_enabled | true | Page combining, independent of the six operations; only full/extreme combine, with full honouring this switch and extreme forcing it |
| emergency_threshold | 80 | Usage threshold for emergency cleaning, 50 to 99 |
| emergency_abs_pct | 0 | Available-memory floor, 0 disables it |
| hotkey / game_hotkey | ctrl+shift+m / ctrl+shift+g | Global hotkeys |
| game_processes | empty | Game process names; every process with the same name is protected |
| close_action | ask | Close behaviour: ask, minimize or exit |
| tray_left_action | show | Tray left click: show or clean |
| auto_start_admin | false | Administrator autostart at logon |
| auto_start_minimize | false | Start minimized to tray on autostart |
| auto_start_daemon | false | Start the command-line guard as a boot SYSTEM task |
| never | empty | Exclusion list (process names; .exe is added automatically) |
| extreme_warning_ack | false | User has acknowledged the Extreme-mode warning |
| log_to_file | false | Write the file log |
| language | zh_CN | Interface language: zh_CN or en |
| ui_animation | true | Interface animations |
| update_check | false | Check for updates |
| update_auto_apply | true | Download and replace automatically when a new version exists |
| update_proxy | empty | Update proxy; empty uses the system proxy |
| ws_caps | empty | Working-set hard cap rules, up to 32 |

---

## 常见问题 · *Frequently Asked Questions*

**开机自启未生效。** 自启使用管理员权限的登录计划任务，需要至少以管理员身份运行过一次程序才能建立；建立后可在任务计划程序里看到对应条目，确认它指向当前的 exe。

**提示目录不可写。** 程序需要在自己的目录里保存配置与学习数据。把它移到有写入权限的位置即可，例如用户目录或非系统盘。

**效率评分一开始显示"分析中"，或者长期在 50 分上下。** 评分用本机自己的分位做刻度，需要先预热再标定一段周期，之后才稳定；这是设计使然，不是异常。未闭合窗口与游戏窗口不计算效率，也不参与学习。

**清理后内存占用再次上升。** 这是系统的正常工作方式：被回收的页面在对应程序再次访问时将被重新读入，缓存亦会重建。normal/deep 更看重这次回收是否划算；full/extreme 会在忙时持续压向各自目标（30%/20%，目标由模式固定，EFIS 不再下调），但目标是压力目标而非硬保证：物理底面、系统回涨、冷却/静默/游戏跳过都可能让占用高于目标；extreme 20 为 best-effort。目标事务连续低产会按 2 倍退避、上限 60 秒：normal/deep/full 的低产 = 释放 <64MB **或**完成后占用仍高于目标 +1 个百分点；**extreme 为 B 优先，只按释放 <64MB 低产，完成后仍高于 20 不触发退避**（仅释放不足仍退避），且 extreme 的 gap 轮按 extreme 守卫、忽略勾选、不因低产向上拉长间隔。

**为什么周期长度不会因为内存变紧张而缩短。** 周期是你设定的观察与执行节拍，日志和图表都按它输出；报告不等任何清理任务，未完成的窗口标为待定并把完成量计入后续窗口；内存紧张时程序在同一周期内加密处理（目标事务与 gap 进程轮），不改写节拍本身。

**日志区仅显示少量条目。** 面板按组显示：一组内完整显示，组与组之间按 7 行判定，新组放不下就先清旧内容。这样最近的一整组信息总是完整的，而不是无限滚动堆积。

**汇总或图表里的「待定」是什么意思。** 报告按固定周期输出，不等清理完成。若到点时进程主轮、基础覆盖、IO/Combine 或目标事务仍有未完成项（目标事务含提交或回调在途），或者窗口内出现过游戏、紧急清理或故障，该窗口为未闭合：汇总显示「本轮优化统计待定（清理仍在进行，完成量计入后续窗口）」，图表柱悬停为「释放 待定」、标题为「本次优化 待定」，不计算效率，完成量计入后续窗口；窗口闭合且真实完成量为 0 时显示 0.0MB，不计算百分比。未闭合与游戏窗口不参与 ERIS 效率与 EFIS 调参学习。**模式或操作变更不会让当前窗口未闭合**：本窗按旧模式/旧操作完成并正常计算效率，摘要提示「下回合清理模式：旧→新」，下一报告窗口起生效。

**游戏模式会改变守护节奏吗。** 不会。游戏期间目标事务、磁盘类系统操作与 Combine 跳过，主轮与 gap 进程轮继续处理游戏之外的进程，Memory 基础只做自身、低优先待机页与注册表缓存；节奏与间隔不因游戏改变。

**Autostart does not seem to work.** Autostart uses an administrator logon scheduled task, which requires MemWise to have been run as administrator at least once. The resulting entry can be located in Task Scheduler and confirmed to reference the current executable.

**It says the folder is not writable.** MemWise stores settings and learning data in its own folder. The program should be placed in a writable location, such as the user directory or a non-system drive.

**The efficiency score starts as "analysing", or hovers around 50 for a while.** The scale is built from this machine's own percentiles and needs a warm-up plus a calibration period before it settles. That is by design, not a fault. Unclosed windows and game windows do not compute efficiency and do not participate in learning.

**Memory climbs back after cleaning.** This follows from normal system behaviour: reclaimed pages are read back when the corresponding program accesses them again, and caches rebuild. normal/deep weigh whether each reclamation is worthwhile; full/extreme press toward their fixed mode targets (30%/20%; EFIS no longer lowers the target) while memory is busy, but a target is a pressure goal rather than a hard guarantee: the physical floor, system refill, cooldown/quiet periods and game skips can all leave usage above it; extreme 20 is best-effort. Low-yield target transactions back off by ×2 up to 60 s: for normal/deep/full low yield means release <64MB **or** usage still above target +1 point after completion; **extreme is B-first and counts only release <64MB as low yield, so being above 20 after a target does not trigger backoff** (release-starved targets still do), and extreme gap rounds use the extreme guard, ignore operation checkboxes and never lengthen their interval on low yield.

**Why the cycle length does not shrink when memory gets tight.** The cycle is the observation and execution beat you configured, and both the log and the chart follow it; reports do not wait for cleanup jobs, unclosed windows are marked pending and their completed work counts in a later window; when memory is tight the program works denser inside the same cycle (target transactions and gap process rounds) and does not rewrite the beat itself.

**The log area only shows a few lines.** The panel writes in groups: each group is shown in full, while the space between groups follows a seven-line rule, so a new group clears the old content first instead of scrolling endlessly.

**What does "pending" on the summary or chart mean?** Reports follow a fixed cycle and do not wait for cleanup to finish. If, at the tick, the process main round, base coverage, IO/Combine or a target transaction is incomplete (a target transaction covers submission and callback), or the window saw a game, emergency cleanup or a fault, the window is unclosed: the summary shows "本轮优化统计待定" (statistics pending; work in progress, counted in a later window), the chart bar hovers as "释放 待定" with the title "本次优化 待定", carries no efficiency score, and its completed work counts in a later window; a closed window with a true zero shows 0.0MB and no percentage. Unclosed and game windows do not participate in ERIS efficiency or EFIS tuning. **A mode or operation change never makes the current window unclosed**: it finishes under the old mode/operations and calculates efficiency normally; the summary shows "Next cycle cleanup mode: old→new", and the new setting starts with the next report window.

**Does Game Mode change the guard rhythm?** No. During a game, target transactions, disk-class system operations and Combine are skipped; the main round and gap process rounds continue for processes outside the game, and the Memory base only runs self, low-priority standby purge and registry cache clearing; the rhythm and intervals are unchanged by a game.

---

## 系统要求 · *System Requirements*

Windows 10 20H1 及以上或 Windows 11，64 位。管理员权限用于系统级操作；标准权限下程序可用，但这些操作不可用。程序所在目录需要可写。单文件 exe 约 10 MB，零第三方依赖，不需要安装运行库。

Windows 10 20H1 or later, or Windows 11, 64-bit. Administrator rights are needed for system-level operations; without them MemWise runs and those operations stay unavailable. The program folder must be writable. The single executable is about 10 MB with no third-party dependencies and no runtime to install.

---

## 隐私与数据 · *Privacy and Data*

默认不联网，也不做任何统计：程序里没有遥测、没有设备标识、没有账号。启用「检查更新」后，每次启动会向 GitHub 读取版本号、更新包信息与各版本更新说明；点击设置里的「检查更新」按钮也会立即联网检查一次，无论该开关是否开启。请求由 GitHub 接收，对方能看到你的 IP，这是任何联网检查都无法回避的。

日志与学习数据保存在程序目录下的 data 目录，配置保存在 config 目录，默认都不会自动离开这台机器。你可以主动导出配置包（配置与所选学习数据；不含运行日志、崩溃日志与效率校准文件）。更新包下载后会做 SHA-256 校验，校验不通过就放弃本次更新，继续使用当前版本。

在导入配置包或恢复出厂设置前，程序会在 data/import_export 下自动生成一份本机备份（保留最近 10 份）。备份包含清理配置、软件名单、游戏名单与学习画像；路径替换为 %USERPROFILE% 占位、更新代理清空，其余保留原名。备份只保存在本机，可在该目录手动删除。手动优化、恢复出厂设置和服务安装还会向 Windows 事件查看器的应用程序日志写入一条 MemWise 记录（含释放量与进程数）；恢复出厂设置不会清除这些系统日志。

Nothing goes online by default, and nothing is measured: no telemetry, no device identifier, no account. With Check for Updates enabled, MemWise reads version, package and release-note information from GitHub once per startup; clicking the Check for Updates button in settings also goes online once immediately, whether or not the switch is on. The request is received by GitHub, which can observe the client IP address; this is inherent to any online check.

Logs and learning data live in the data folder next to the program, and settings live in the config folder; none of them leave the machine automatically. You can explicitly export a configuration package (settings plus the learning data you choose; it excludes run logs, crash logs and the efficiency calibration file). Downloaded update packages are verified with SHA-256; a failed check abandons the update and continues using the current version.

Before importing a configuration package or restoring defaults, MemWise creates a local backup under data/import_export (the latest 10 are kept). Backups include settings, software and game lists and learning profiles; paths are replaced with %USERPROFILE% placeholders and the update proxy is cleared, while the remaining names are kept. Backups stay on this machine and can be deleted from that folder. Manual cleanup, restoring defaults and service installation also write a MemWise entry to the Windows Application event log (including freed memory and process count); restoring defaults does not clear these Windows logs.

---

## 附录 · *Appendices*

技术细节单独成文，点开即可查看：

- [附录 A：机制细节](docs/appendix.md#a)：执行顺序、守护节奏、窗口闭合、日志字段、界面实现口径
- [附录 B：决策与自适应](docs/appendix.md#b)：判定与学习、EFIS 参数表、效率评分
- [附录 C：文件结构](docs/appendix.md#c)
- [附录 D：构建与自检](docs/appendix.md#d)
- [日志规范](docs/log-schema.md)：T1 / C / B / O / S / R / L / P 字段与原因码
- [架构说明](docs/ARCHITECTURE.md)：分层、决策角色、工程约束
- [自适应设计账本](docs/adaptive-design.md)：待设计清单与逐项设计记录

The technical detail lives in a separate file:

- [Appendix A: How It Works Internally](docs/appendix.md#a): execution order, guard rhythm, window closure, log fields, interface internals
- [Appendix B: Decision Making and Adaptation](docs/appendix.md#b): decision making and learning, EFIS parameters, efficiency scoring
- [Appendix C: File Structure](docs/appendix.md#c)
- [Appendix D: Building and Self-Check](docs/appendix.md#d)
- [Log schema](docs/log-schema.md): T1 / C / B / O / S / R / L / P fields and reason codes
- [Architecture](docs/ARCHITECTURE.md): layers, decision roles, engineering constraints
- [Adaptive Design Ledger](docs/adaptive-design.md): design backlog and per-item design records

---

> [GitHub Releases](https://github.com/fuguangbeta/MemWise/releases) — 下载最新版本 · *Download Latest Release*

---

## 支持与赞赏 · *Support & Appreciation*

如果你觉得 MemWise 帮上了忙，并且有充足的意愿和赞赏渠道支持这个小小的项目，可以扫一扫下方的微信赞赏码——赞赏本身比钞票面值更有意义！当然，你的使用与反馈本身就是对我最大的支持！

If MemWise has been helpful, and you have the willingness and means to appreciate this small project, feel free to scan the WeChat reward QR code below — the appreciation itself means more than the amount. Of course, your usage and feedback are already the greatest support.

<p align="center">
  <img src="assets/donate.png" width="240" alt="微信赞赏码 · WeChat Reward QR Code">
</p>
