# MemWise v5.10.154

[![版本](https://img.shields.io/github/v/release/fuguangbeta/MemWise?label=%E7%89%88%E6%9C%AC&color=blue)](https://github.com/fuguangbeta/MemWise/releases) ![平台](https://img.shields.io/badge/%E5%B9%B3%E5%8F%B0-Windows%2010%20%7C%2011-0078D4) ![依赖](https://img.shields.io/badge/%E4%BE%9D%E8%B5%96-%E9%9B%B6%E7%AC%AC%E4%B8%89%E6%96%B9-4CAF50) [![许可](https://img.shields.io/github/license/fuguangbeta/MemWise?label=%E8%AE%B8%E5%8F%AF)](https://github.com/fuguangbeta/MemWise/blob/main/LICENSE) [![Star](https://img.shields.io/github/stars/fuguangbeta/MemWise?label=Star&color=yellow)](https://github.com/fuguangbeta/MemWise/stargazers) [![总下载](https://img.shields.io/github/downloads/fuguangbeta/MemWise/total?label=%E6%80%BB%E4%B8%8B%E8%BD%BD&color=2ea44f)](https://github.com/fuguangbeta/MemWise/releases)

## 关于本工具 · *About This Tool*

MemWise 是一个运行在 Windows 用户态的内存整理工具。它的工作方式并不复杂：借助系统公开的内存管理接口，在内存吃紧时，把进程暂时不用的页面和系统缓存回收回来，让正在使用的程序有更充裕的空间。

在 Windows 上，内存管理本身是系统一直在做的事情——压缩、缓存、换页，自有其成熟的机制。MemWise 并不试图取代这些机制，也不对系统做任何修改。它只是在用户需要时，让回收发生得更主动一些、更可控一些。因此，你可以把它理解为一个"手动 + 定时"的补充，而不是一套额外的内存体系。

也正因为如此，有几件事需要提前说明。

MemWise 释放的是"暂时用不到的内存"，它不能让物理内存凭空变多。如果一台机器的内存确实不够用，最根本的解决办法是增加内存。本工具的意义在于，在无法立即升级硬件、或运行大型程序前需要快速腾出空间的时候，提供一个立即可用的选择。内存长期充裕的机器，其实并不需要这类工具——保持系统的默认管理，往往就是最好的状态。

回收的页面在被程序再次使用时需要重新加载，这通常表现为一瞬间的轻微延迟；清理系统缓存后，首次访问大文件也可能稍有变慢。这是内存管理本身的性质，并非工具的缺陷，也不会影响数据安全与程序稳定性。normal/deep/full 下所有操作都可以在设置中单独关闭，你可以根据自己对流畅度的要求自行取舍；extreme 会强制全部操作。

MemWise 不随意终止进程、不挂起线程、不注入代码，也默认不访问网络。它仅使用 Windows 公开的 API，代码以 MIT 许可完全开源。

MemWise 只有在你主动开启「检查更新」后，它才会向官方发布渠道（GitHub）读取版本号、更新包信息与各版本更新说明，不发送任何设备信息、不含任何标识符、不做任何统计。开启后它还能自动下载并校验（SHA-256）新版本、替换程序并自动重启，配置与学习数据不受影响；网络不可用时降级为提示，并给出官方发布页地址。需要说明的是，请求由 GitHub 接收，因此对方可见你的 IP——这是任何联网检查都无法回避的事实。

如果你正在为内存紧张而困扰，希望这个工具能帮上一点忙；也欢迎在使用中提出意见，让它变得更好。

**需要额外声明的是：** MemWise 永久免费，没有任何付费版本，也没有任何付费渠道。如果你是在某个下载站或商家处付费获得的，那不是作者的行为——这个工具始终可以在这里免费获取。遇到这类情况，请及时申请退款，并到 Releases 页面重新下载。

MemWise is a user-mode memory tidying tool for Windows. Its approach is simple: through the system's public memory-management interfaces, it reclaims idle process pages and system caches when memory runs tight, leaving more room for the programs you are actually using.

Memory management on Windows is something the system already does — compression, caching, and paging have their own mature mechanisms. MemWise does not try to replace them, nor does it modify the system in any way. It simply makes reclamation more proactive and more controllable, on your schedule. Think of it as a manual and scheduled supplement, not a separate memory system of its own.

A few things are worth saying plainly.

What MemWise frees is memory that is not being used right now. It cannot make physical memory larger than it is. If a machine genuinely does not have enough RAM, the fundamental solution is to add memory. The value of this tool lies in the moments when an upgrade is not immediately possible, or when you want to make room quickly before running something large. Machines with abundant memory rarely need such tools — leaving the system's defaults alone is often the best state.

Reclaimed pages are reloaded the next time a program needs them, usually as a momentary, barely noticeable delay; the first access to a large file after cache clearing may also be slightly slower. This follows from the nature of memory management itself — it is not a flaw of the tool, and it affects neither data safety nor program stability. Under normal/deep/full every operation can be disabled individually in Settings, so you can decide for yourself how it balances with your need for smoothness; extreme forces every operation.

MemWise terminates no processes, suspends no threads, and injects no code, and by default it does not touch the network either. It uses only public Windows APIs, and the source is fully open under the MIT license.

MemWise reads the version number and update package information from the official release channel (GitHub) only after you enable "Check for Updates". It sends no device information, carries no identifier, and performs no analytics. Once enabled, it can also download a new version, verify it with SHA-256, replace the program and restart it automatically, your settings and learning data are unaffected; when the network is unavailable it degrades to a notice with the official release page address. One honest note: the request is received by GitHub, so the other side can see your IP — that is unavoidable for any online update check.

If memory pressure has been troubling you, I hope this tool helps a little; and if you have suggestions along the way, they would be most welcome.

**One more thing worth stating plainly:** MemWise is free, permanently — no paid edition and no paid channel of any kind. If you paid a download site or a reseller for it, that is not the author's doing; the tool is always available here at no cost. In such a case, please request a refund and download it again from the Releases page.

---

## 概述 · *Overview*

程序提供四种清理强度，差异体现为介入深度、对前台的打扰与目标占用。normal 做安全的用户后台与系统缓存回收（不做全局/壳层）；deep 额外清系统壳层后台组件/后台，保护桌面、任务栏、自身与前台；full 在忙时按内存压力持续做系统级后台工作集回收（目标 30%，保护桌面、任务栏、自身与前台）；extreme 保持全面清理，进一步缩短冷却、忽略勾选，目标 20%，接受更多卡顿。默认模式为 normal。

守护模式用 1 秒级压力控制器持续回收，并按统计周期（默认 60 秒，周期长度可调）输出日志与图表。full/extreme 不依赖空闲：内存超过各自触发线即按冷却做系统级回收；normal/deep 不做全局：normal 只做周期系统缓存与用户后台，deep 另清壳层后台组件；full/deep 保护桌面、任务栏、自身与前台。程序为单一可执行文件，无第三方依赖，默认不联网、不安装驱动、不注册系统服务；运行期间不终止进程、不挂起线程、不注入代码。normal/deep 保护系统核心与自身；full 保护系统核心、界面壳层、自身与前台，逐进程回收其余系统/后台工作集；extreme 保留全局全面回收（full 遵守操作勾选，extreme 忽略勾选）。

Four modes of cleaning intensity are provided, differing in intervention depth, foreground disturbance and target usage. normal does safe user-background and selected system-cache reclamation (no global/shell pass); deep additionally trims background system-shell components/background while protecting the desktop, taskbar, itself and the foreground; full continuously runs per-process system-level background working-set reclaim under busy pressure (target 30%, protecting the desktop, taskbar, itself and the foreground); extreme remains comprehensive, shortens the cooldown, ignores checkboxes and targets 20%, accepting more stutter. The default mode is normal.

Guard mode reclaims continuously with a 1-second pressure controller; logs and the chart follow the stats/chart cycle (60 seconds by default; adjustable). full/extreme do not depend on idle: once memory exceeds their trigger line, system-level reclaim runs with a cooldown; normal/deep do no global pass: normal runs periodic system caches and user-background trims, deep additionally trims background system-shell components; full/deep protect the desktop, taskbar, itself and the foreground. The program is a single executable with no third-party dependencies; it is offline by default, installs no driver and registers no system service. During operation it terminates no process, suspends no thread and injects no code. normal/deep protect system-critical processes and MemWise itself; full protects system-critical processes, UI shell, itself and the foreground while trimming other system/background working sets per process; extreme keeps global comprehensive reclaim (full honours operation checkboxes, extreme ignores them).

---

## 快速开始 · *Quick Start*

1. 自 [Releases](https://github.com/fuguangbeta/MemWise/releases) 获取 MemWise.exe，体积约 9.9 MB。
2. 将其置于可写目录（例如 D:/MemWise/）。目录不可写时，程序将提示配置与学习数据无法持久化。
3. 以管理员权限运行。待机缓存、脏页写回、文件缓存、卷缓存与注册表缓存等系统级操作需要管理员权限；标准权限下程序可运行，但上述能力不可用。
4. 托盘图标出现后程序进入常驻状态。需立即释放内存时，点击「优化」或使用全局热键（默认 Ctrl+Shift+M），程序按当前模式执行一次完整优化（清理深度随当前模式）；需持续维护时，点击「守护」。
5. 其余参数于「设置」中调整：清理模式、统计/图表周期、紧急阈值、开机自启、托盘行为、语言、日志与更新。

1. Obtain MemWise.exe from Releases; the binary is about 9.9 MB.
2. Place it in a writable directory, for example D:/MemWise/. If the directory is read-only, the program reports that settings and learning data cannot be persisted.
3. Run it with administrator rights. System-level operations such as standby purging, dirty-page write-back, file-cache clamping, volume flushing and registry cache clearing require administrator privileges; under standard privileges the program runs, with those capabilities unavailable.
4. Once the tray icon appears the program is resident. To release memory immediately, select Optimize or use the global hotkey (Ctrl+Shift+M by default), and the program performs one complete optimization in the current mode, with the cleaning depth following that mode. For continuous maintenance, select Guard.
5. All remaining parameters are adjusted in Settings: cleaning mode, stats/chart cycle, emergency threshold, autostart, tray behaviour, language, logging and updates.

---

## 四种模式怎么选 · *Choosing a Mode*

四种模式在介入深度、对前台的打扰与目标占用之间取舍。被回收的页面在再次访问时需重新读入，这是固有的代价；full/extreme 以高频系统级回收换取更低的已用内存，normal/deep 优先保障前台流畅。

| 模式 | 行为特征 | 适用场景 |
|---|---|---|
| **normal**（默认） | 安全日常：不做全局/壳层；按勾选清系统缓存 + 用户后台；保护前台；目标 50% | 日常使用；首次使用建议自该模式开始 |
| **deep** | 不打扰：可清系统壳层后台组件/后台，不做全局；保护桌面、任务栏、自身与前台；目标 40% | 内存长期偏紧，希望前台流畅 |
| **full** | 忙时强压缩：超过触发线按 6 秒冷却逐进程做系统级后台回收；保护桌面、任务栏、自身与前台；目标 30%；按周期统计（默认 60 秒） | 内存告急，需要持续压到 30% 以下 |
| **extreme** | 最低内存优先：3 秒冷却、忽略勾选、不保护前台；目标 20%；每次进入二次确认 | 只在意内存数字、接受卡顿/磁盘抖动的专家用户 |

模式由「清理模式」下拉框切换，无需重启，后续清理按新模式执行。手动优化按当前模式执行；内存达到紧急阈值时，程序自动执行一次 full。normal/deep/full 的游戏模式启用期间，磁盘类系统操作与系统级回收受到抑制，优先保障游戏流畅度；extreme 不启用游戏模式。

The four modes trade intervention depth, foreground disturbance and target usage. Reclaimed pages must be read back on their next access, which is the inherent cost; full/extreme trade high-frequency system reclaim for a lower used-memory figure, while normal/deep prioritise foreground smoothness.

| Mode | Behaviour | Suitable for |
|---|---|---|
| **normal** (default) | Safe daily: no global/shell pass; selected system caches + user background; protects foreground; target 50% | Everyday use; recommended as the starting mode |
| **deep** | Unobtrusive: trims background system-shell components/background, no global pass; protects the desktop, taskbar, itself and foreground; target 40% | Tight memory while the foreground stays smooth |
| **full** | Busy-time strong compression: per-process system-level background reclaim above the trigger with a 6 s cooldown; protects desktop, taskbar, itself and foreground; target 30%; stats per cycle (60 s default) | Memory is tight and needs to stay below 30% |
| **extreme** | Lowest memory first: 3 s cooldown, ignores checkboxes, no foreground protection; target 20%; confirmation on every entry | Expert users who care only about the number and accept stutter/disk churn |

The mode is switched in the Mode dropdown; no restart is needed, and later cleanups follow the new mode. Manual optimization uses the current mode; when memory reaches the emergency threshold the program runs a full pass automatically. In normal/deep/full, while Game Mode is enabled, disk-oriented system operations and system-level reclaim are suppressed and game smoothness takes priority; extreme never enables Game Mode.

---

## 守护模式 · *Guard Mode*

点击「守护」启动，点击「停止」终止。启动后关闭窗口不终止程序，程序驻留托盘，托盘图标指示当前内存占用。

1 秒级压力控制器持续执行回收；按设定周期（默认 60 秒）输出 T1/C/T1P 与图表（周期长度等于设置值）。full 在超过触发线时按 6 秒冷却逐进程回收系统级后台工作集；extreme 按 3 秒冷却做全面全局回收；normal/deep 不做全局：normal 做周期系统缓存与用户后台，deep 另清壳层后台组件；full/deep 保护桌面、任务栏、自身与前台。统计周期长度不受内存波动影响；回涨快时 full/extreme 模式会在同一周期内追加一轮。

内存达到紧急阈值时立即执行一次 full，不等后续周期。状态可通过三处观察：统计行（系统操作次数、进程清理次数、累计释放）、日志区的最近事件，以及图表中逐轮的释放柱与效率折线；文件日志每周期另有 B 行（默认 60 秒）记录忙时均值/峰值/超目标次数/全局次数/守卫跳过。

日常无需干预。建议将常用游戏进程名加入「设置 → 游戏模式」，游戏运行期间程序自动降低介入；统计/图表周期、紧急阈值与关窗行为均可配置。机制细节见 [附录 A](docs/appendix.md#a)。

Guard is started with Guard and terminated with Stop. After startup, closing the window does not terminate the program; it sits in the tray, where the icon indicates current memory usage.

A 1-second pressure controller reclaims continuously; T1/C/T1P and the chart are emitted on the configured cycle (60 s by default; the cycle length equals the setting). full runs per-process system-level background reclaim above its trigger with a 6 s cooldown; extreme still runs comprehensive global reclaim with a 3 s cooldown; normal/deep do no global pass: normal runs periodic system caches and user-background trims, deep additionally trims background system-shell components; full/deep protect the desktop, taskbar, itself and the foreground. The stats cycle length is unaffected by memory fluctuations; when memory refills quickly, full/extreme add one extra pass inside the same cycle.

When memory reaches the configured threshold a full pass executes immediately rather than waiting for a later cycle. State is observable in three places: the statistics row (system operations, process trims, cumulative release), the recent events in the log area, and the per-cycle release bars and efficiency line in the chart; the file log also gets a per-cycle B line (60 s default) with busy-window average/peak, above-target ticks, global count and guard skips.

No routine intervention is required. Adding frequently used game process names under Settings, Game Mode causes the program to reduce its intervention automatically while those games run; stats/chart cycle, emergency threshold and close behaviour are configurable. Implementation details are given in [Appendix A](docs/appendix.md#a).

---

## 清理范围与保护边界 · *Scope and Protections*

执行范围：normal 只回收用户后台进程闲置页与所选系统缓存；deep 另清系统壳层后台组件/后台；full 在忙时按压力逐进程回收系统级后台工作集，并做待机/脏页/文件缓存清理，保护桌面、任务栏、自身与前台；extreme 做全面全局工作集回收，并按统计周期（默认 60 秒）统计。full 遵守操作勾选；extreme 强制全部操作。

明确不执行：终止进程、挂起线程、注入代码、修改系统设置或注册表策略、安装驱动、注册系统服务。

保护范围：normal/deep 保护硬关键系统进程、系统支持组件、服务宿主、系统压缩池、排除列表、游戏进程树与自身；deep 额外保护界面壳层与前台 PID 树，只逐进程清壳层后台组件；full 保护硬关键系统进程、界面壳层、自身、排除列表、游戏进程树与前台 PID 树，逐进程清其余系统/后台工作集；extreme 保留全面全局回收、忽略勾选、不启用游戏模式，仅建议在明确知情后使用。

Scope: normal only reclaims user-background idle pages and selected system caches; deep additionally trims background system-shell components/background; full runs per-process system-level background working-set reclaim under busy pressure, protects the desktop, taskbar, itself and foreground, and cleans standby/dirty/file caches; extreme runs comprehensive global working-set reclaim; both report per stats cycle (60 s default). full honours operation checkboxes; extreme forces all operations.

Explicitly excluded: terminating processes, suspending threads, injecting code, modifying system settings or registry policy, installing drivers, and registering a system service.

Protected scope: normal/deep protect hard-critical system processes, system support components, service hosts, the memory compression pool, exclusions, the game tree and MemWise itself; deep additionally protects the UI shell and the foreground PID tree and only trims background system-shell components per process; full protects hard-critical processes, the UI shell, itself, exclusions, the game tree and the foreground PID tree while trimming other system/background working sets per process; extreme retains comprehensive global reclaim, ignores checkboxes and disables Game Mode. Use only with explicit consent.

---

## 界面导览 · *Interface Tour*

主窗口由四个区域构成。窗口尺寸固定，不支持最大化与拖拽缩放。

顶部为内存状态条，显示当前占用百分比，颜色随占用水平变化，右侧为对应数值。

其下为按钮行：优化（按当前模式执行一次完整优化）、守护与停止（后台常驻开关）、排除、设置、学习日志、游戏模式、进程排行。

再下为模式与统计：左侧为清理模式选择，右侧为本次运行以来的累计值（系统操作次数、进程清理次数、累计释放），最右为已学习进程数；该行按周期刷新。

底部为日志与图表。日志区显示最近事件，组内完整显示，组间只显示最近一组；图表区每轮一根柱，柱高为该轮释放量，折线为效率评分，悬停可查看该轮数值与主导因素，图表下方为平均释放、峰值释放与平均效率。

进程排行窗口列出当前进程的内存占用、CPU 用量与学习状态，支持排序，打开期间自动刷新；右键可为指定进程设置工作集上限。学习日志窗口提供更细的画像数据：样本量、可信度、收益比、偏差、趋势、泄漏标记、清理次数与试探成败。设置面板分为十二栏：语言、显示、启动、窗口与托盘、清理、游戏模式、守护、日志、更新、重置、配置传输、全局热键。其中日志栏提供「打开日志文件」与「打开数据目录」两个排障入口，反馈问题时可直接定位文件，无需手工查找路径。

The main window comprises four regions.

At the top, the memory status bar displays current usage as a percentage, with colour following the usage level and the corresponding value on the right.

Below it, the button row: Optimize (one complete optimization in the current mode), Guard and Stop (the background switch), Exclusions, Settings, Learning Log, Game Mode, and Process Ranking.

Next, mode and statistics: the cleaning-mode selector on the left, and on the right the cumulative values since launch (system operations, process trims, cumulative release), with the number of learned processes at the far right. The row refreshes per cycle.

At the bottom, logging and charting. The log area displays recent events, each group in full and only the most recent group is shown between groups. The chart draws one bar per cycle, its height being that cycle's release, and a line for the efficiency score; hovering reveals the values and dominant factors for that round, with average release, peak release and average efficiency below.

The Process Ranking window lists current processes with memory usage, CPU usage and learning state, supports sorting and refreshes automatically while open; right-clicking sets a working-set cap for the selected process. The Learning Log window provides more detailed profile data: sample count, confidence, benefit ratio, deviation, trend, leak flag, trim count and probe outcomes. Settings comprises twelve sections: Language, Display, Startup, Window and Tray, Cleaning, Game Mode, Guard, Logging, Update, Reset, Config Transfer, and Global Hotkeys. The Logging section also offers "Open log file" and "Open data folder" so you can reach these files directly when reporting a problem.

---

## 日志 · *Logging*

文件日志默认关闭。于「设置 → 日志」中开启后，记录写入 data/memwise.log；文件达到容量上限后自动轮转，上一份历史另存一份。崩溃信息单独写入 data/memwise_crash.log。

通常无需关注；需确认执行情况或反馈问题时查阅。反馈时建议附最近一两百行日志、当时的清理模式与可复现问题的操作步骤。日志仅存储于本机，程序不上传任何内容。文件中的高密度短行采用压缩记录格式，字段含义见 [日志规范](docs/log-schema.md)（摘要见 [附录 A](docs/appendix.md#a)）。

File logging is disabled by default. When enabled under Settings, Logging, records are written to data/memwise.log; the file rotates automatically once its capacity is reached, archiving the previous file. Crash information is written separately to data/memwise_crash.log.

It normally requires no attention; consult it to confirm what executed or when reporting an issue. A report should include the last one or two hundred lines, the cleaning mode in use, and reproducible steps. Logs are stored locally and nothing is uploaded. The dense short lines in the file are a compact record format; see the [log schema](docs/log-schema.md) (summary in [Appendix A](docs/appendix.md#a)).

---

## 游戏模式 · *Game Mode*

于「设置 → 游戏模式」中添加游戏进程名后自动启用；亦可于主界面手动启用，手动状态持续至手动关闭。

启用期间：游戏进程树不参与清理；磁盘类系统操作与系统级回收跳过，以避免磁盘竞争；游戏之外的进程按当前模式回收闲置页；守护节奏放慢，以降低干扰。

**Extreme 是例外**：Extreme 不避让游戏，也不允许进入游戏模式；主界面游戏模式按钮点击只弹提示，自动检测不会启用游戏模式。

识别以进程名为准，同名进程全部覆盖，配置一次即可；游戏启动与退出实时识别，无需等待周期。

Adding a game's process name under Settings, Game Mode enables the mode automatically; it may also be enabled manually from the main window, and manual activation persists until disabled.

While enabled: the game process tree is not trimmed; disk-oriented system operations and system-level reclaim are skipped to avoid disk contention; processes outside the game have their idle pages reclaimed in the current mode; and the guard rhythm slows to reduce interference.

**Extreme is the exception**: it does not avoid games and cannot enter Game Mode; clicking the Game Mode button only shows a notice, and automatic detection never enables it.

Detection is by process name and covers every process of the same name, so configuration is performed once. Game start and exit are recognised in real time, without waiting for a cycle.

---

## 安全边界 · *Safety Boundaries*

以下边界按模式分级；系统项按模式分层处理，不使用单一名单。

硬关键系统进程/系统支持/服务宿主/压缩池在 normal/deep 保护；full 保护硬关键系统进程、界面壳层、自身、排除列表与前台 PID 树，系统支持/服务宿主/压缩池仍参与逐进程后台回收；extreme 的全局回收会清理系统核心、界面、自身与前台（这是降到 20% 以下的必要代价）。排除列表中的程序及其同名进程在 normal/deep/full 中不参与清理；extreme 的全局清空无法逐个排除。游戏运行期间，full 跳过系统级回收并保护游戏进程树；extreme 不启用游戏模式。

normal、deep 与 full 保护前台并避让活跃/刚切换走的程序；deep 只逐进程清系统壳层后台组件（跳过界面壳层/前台），不看空闲。full 不按空闲判定，只受鼠标拖拽、游戏、冷却与压力触发约束，逐进程清后台；extreme 仍不保护前台，更激进。

工作集上限仅限制物理占用，不影响提交内存；系统目录下的进程不允许设置。连续失败的任务进入递增冷却，成功后逐步恢复。

The boundaries below are tiered; system items follow mode tiers rather than one all-or-nothing list.

Hard-critical system processes, support components, service hosts and the compression pool are protected in normal/deep; full protects hard-critical processes, UI shell, itself, the exclusion list and the foreground PID tree, while support components, service hosts and the compression pool still join per-process background reclaim; extreme's global reclaim trims system core, UI, itself and foreground (the necessary cost of targeting 20%). Programs in the exclusion list and processes of the same name are excluded in normal/deep/full; extreme's global pass cannot exclude them individually. While a game runs, full skips system-level reclaim and protects the game tree; extreme cannot enter Game Mode.

normal, deep and full protect the foreground and avoid active or recently switched-away programs; deep trims only background system-shell components (skipping UI shell/foreground) and does not use idle criteria. full does not use idle criteria; it is constrained by mouse-drag, game, cooldown and pressure triggers and trims background processes; extreme still does not protect the foreground and is more aggressive.

A working-set cap limits physical usage only and leaves commit memory unaffected; processes under the system directory cannot be capped. Consecutively failing tasks enter an escalating cooldown and recover progressively after success.

---

## 命令行与自动化 · *Command Line and Automation*

发布版的 `MemWise.exe` 只提供图形界面；命令行入口由源码包中的 `memwise.py` 提供（需要 Python 环境）。常用子命令：

| 命令 | 作用 |
|---|---|
| status | 打印当前内存状态 |
| learn [分钟] | 观察并记录进程行为，默认 10 分钟 |
| optimize [--mode n|d|f|e] [--extreme] | 执行一次优化，可指定模式 |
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
| optimize [--mode n|d|f|e] [--extreme] | Run one optimization, optionally in a given mode |
| daemon [--mode n|d|f|e] [--minimized] | Run Guard from the command line |
| profile <pid> | Show the detailed profile of one process |
| export [--config-only] / import | Export or import a configuration package; --config-only leaves learning data out |
| service [remove] | Install or remove the boot SYSTEM scheduled task (MemWiseDaemon; no login; administrator needed) |
| reset | Restore factory settings |

The command line and the window share one set of settings and learning data, and only one instance runs at a time, so the two paths never clean over each other.

A config package contains settings, learned data and tuning/efficiency smoothing windows; it excludes run logs, crash logs and the efficiency calibration file (calibration is machine-specific and is rebuilt after import).

---

## 配置项 · *Configuration*

配置文件是 config/config.yaml，程序在启动时读取，改完重启生效；界面上的改动会即时写回该文件。

| 键 | 默认值 | 说明 |
|---|---|---|
| clean_mode | normal | 清理模式：normal / deep / full / extreme |
| interval | 60 | 统计/图表周期，10 到 3600 秒（控制器始终 1 秒级运行，不受此项影响） |
| gap_seconds | 12 | 周期内批量系统操作的间隔，8 到 20 秒（不控制持续压缩） |
| clean_passes | 4 | 单个进程最多深清轮数，2 到 6；full/extreme 固定 6 轮 |
| clean_operations | ws、standby、modified、volume、registry | 六个系统操作开关；full/extreme 下 ws 控制系统级工作集回收（full 保护界面/前台，extreme 全面）；filecache 可另行勾选 |
| combine_enabled | true | 页合并开关，与六项解耦 |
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

The configuration file is config/config.yaml. It is read at startup, so manual edits take effect after a restart; changes made in the interface are written back immediately.

| Key | Default | Meaning |
|---|---|---|
| clean_mode | normal | Cleaning mode: normal, deep, full or extreme |
| interval | 60 | Stats/chart cycle, 10 to 3600 seconds (the controller runs at 1-second granularity) |
| gap_seconds | 12 | Interval between batched system operations inside a cycle, 8 to 20 seconds (not the continuous controller) |
| clean_passes | 4 | Maximum deep rounds per process, 2 to 6; full/extreme use 6 |
| clean_operations | ws, standby, modified, volume, registry | The six system operation switches; under full/extreme, ws controls system-level working-set reclaim (full protects UI/foreground; extreme is comprehensive); filecache can be added |
| combine_enabled | true | Page combining, independent of the six |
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

**效率评分一开始显示"分析中"，或者长期在 50 分上下。** 评分用本机自己的分位做刻度，需要先预热再标定一段周期，之后才稳定；这是设计使然，不是异常。

**清理后内存占用再次上升。** 这是系统的正常工作方式：被回收的页面在对应程序再次访问时将被重新读入，缓存亦会重建。normal/deep 更看重这次回收是否划算；full/extreme 会在忙时持续压向各自目标（30%/20%），但不保证低于物理底面。

**为什么周期长度不会因为内存变紧张而缩短。** 周期是你设定的观察与执行节拍，日志和图表都按它输出；内存紧张时程序在同一周期内加密处理，而不是改写节拍本身。

**日志区仅显示少量条目。** 面板按组显示：一组内完整显示，组与组之间按 7 行判定，新组放不下就先清旧内容。这样最近的一整组信息总是完整的，而不是无限滚动堆积。

**Autostart does not seem to work.** Autostart uses an administrator logon scheduled task, which requires MemWise to have been run as administrator at least once. The resulting entry can be located in Task Scheduler and confirmed to reference the current executable.

**It says the folder is not writable.** MemWise stores settings and learning data in its own folder. The program should be placed in a writable location, such as the user directory or a non-system drive.

**The efficiency score starts as "analysing", or hovers around 50 for a while.** The scale is built from this machine's own percentiles and needs a warm-up plus a calibration period before it settles. That is by design, not a fault.

**Memory climbs back after cleaning.** This follows from normal system behaviour: reclaimed pages are read back when the corresponding program accesses them again, and caches rebuild. normal/deep weigh whether each reclamation is worthwhile; full/extreme press toward their targets (30%/20%) while the memory is busy, but cannot go below the physical floor.

**Why the cycle length does not shrink when memory gets tight.** The cycle is the observation and execution beat you configured, and both the log and the chart follow it; when memory is tight the program works denser inside the same cycle rather than changing the beat itself.

**The log area only shows a few lines.** The panel writes in groups: each group is shown in full, while the space between groups follows a seven-line rule, so a new group clears the old content first instead of scrolling endlessly.

---

## 系统要求 · *System Requirements*

Windows 10 20H1 及以上或 Windows 11，64 位。管理员权限用于系统级操作；标准权限下程序可用，但这些操作不可用。程序所在目录需要可写。单文件 exe 约 9.9 MB，零第三方依赖，不需要安装运行库。

Windows 10 20H1 or later, or Windows 11, 64-bit. Administrator rights are needed for system-level operations; without them MemWise runs and those operations stay unavailable. The program folder must be writable. The single executable is about 9.9 MB with no third-party dependencies and no runtime to install.

---

## 隐私与数据 · *Privacy and Data*

默认不联网，也不做任何统计：程序里没有遥测、没有设备标识、没有账号。仅在启用「检查更新」后，程序才向 GitHub 读取版本号、更新包信息与各版本更新说明；启用后每次启动检查一次。请求由 GitHub 接收，对方能看到你的 IP，这是任何联网检查都无法回避的。

日志与学习数据保存在程序目录下的 data 目录，配置保存在 config 目录，默认都不会自动离开这台机器。你可以主动导出配置包（配置与所选学习数据；不含运行日志、崩溃日志与效率校准文件）。更新包下载后会做 SHA-256 校验，校验不通过就放弃本次更新，继续使用当前版本。

Nothing goes online by default, and nothing is measured: no telemetry, no device identifier, no account. Only after Check for Updates is enabled does MemWise read version and package information from GitHub, once per startup. The request is received by GitHub, which can observe the client IP address; this is inherent to any online check.

Logs and learning data live in the data folder next to the program, and settings live in the config folder; none of them leave the machine automatically. You can explicitly export a configuration package (settings plus the learning data you choose; it excludes run logs, crash logs and the efficiency calibration file). Downloaded update packages are verified with SHA-256; a failed check abandons the update and continues using the current version.

---

## 附录 · *Appendices*

技术细节单独成文，点开即可查看：

- [附录 A：机制细节](docs/appendix.md#a)：执行顺序、守护节奏、日志字段、界面实现口径
- [附录 B：决策与自适应](docs/appendix.md#b)：认知引擎、EFIS 参数表、效率评分
- [附录 C：文件结构](docs/appendix.md#c)
- [附录 D：构建与自检](docs/appendix.md#d)
- [日志规范](docs/log-schema.md)：T1 / C / O / S / T1P 字段与原因码
- [架构说明](docs/ARCHITECTURE.md)：分层、决策角色、工程约束

The technical detail lives in a separate file:

- [Appendix A: How It Works Internally](docs/appendix.md#a): execution order, guard rhythm, log fields, interface internals
- [Appendix B: Decision Making and Adaptation](docs/appendix.md#b): cognitive engine, EFIS parameters, efficiency scoring
- [Appendix C: File Structure](docs/appendix.md#c)
- [Appendix D: Building and Self-Check](docs/appendix.md#d)
- [Log schema](docs/log-schema.md): T1 / C / O / S / T1P fields and reason codes
- [Architecture](docs/ARCHITECTURE.md): layers, decision roles, engineering constraints

---

> [GitHub Releases](https://github.com/fuguangbeta/MemWise/releases) — 下载最新版本 · *Download Latest Release*

---

## 支持与赞赏 · *Support & Appreciation*

如果你觉得 MemWise 帮上了忙，并且有充足的意愿和赞赏渠道支持这个小小的项目，可以扫一扫下方的微信赞赏码——赞赏本身比钞票面值更有意义！当然，你的使用与反馈本身就是对我最大的支持！

If MemWise has been helpful, and you have the willingness and means to appreciate this small project, feel free to scan the WeChat reward QR code below — the appreciation itself means more than the amount. Of course, your usage and feedback are already the greatest support.

<p align="center">
  <img src="assets/donate.png" width="240" alt="微信赞赏码 · WeChat Reward QR Code">
</p>
