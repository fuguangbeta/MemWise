# UX P1 · 启动与唤起：P1-a 基线 + H1 试验（失败回退）

> 2026-12-24 · 起点 6.0.194（HEAD c9553aa），结果本地候选 **6.0.197**（未发布）。
> 清理参数/安全门/动画/功能全部未动；无新线程。本轮 H1 改法因实测崩溃被拒绝并正向回退，不能作为性能收益。

## 1. P1-a 先补样本（6.0.194，自然/自动外部触发）
### 1.1 冷启动 n=10
10次用同一6.0.194 exe重启（原一次+9次外部重启，不改代码）得到 `UX|start` 各阶段 ms（相对模块入口）。p95=nearest-rank。
| 阶段 | 中位 | p95 | max |
|---|---:|---:|---:|
| init_start | 113 |356|356 |
| tk_ready |226.5|761|761|
| engine_ready |251|802|802|
| ui_built |727.5|1432|1432|
| init_done |818.5|1578|1578|
| hosts_ready |850.5|1618|1618|
| present_start |999|1793|1793|
| present_done |1245|2039|2039|
| **present_prepare(startup=present_start−present_begin)** |**156.5**|**180**|**180**|
| **present_total(startup=present_done−present_begin)** |**407**|**429**|**429**|
- 有1次慢启动（init_start356ms→present_done2039ms）明显拉高p95/max；中位路径ui_built727.5→present_done1245ms。n10小，单次抖动不能定因。

### 1.2 wake n=10（6.0.194，出队后的呈现段，不含轮询等待）
样本：首次自然观察1次 + 外部任务栏最小化/恢复（ShowWindow）9次。6.0.194的 `wake_to_start` 从出队/任务栏入口起算，值是：
- wake_to_start ms: 188.8,187.0,249.7,247.4,222.6,234.2,249.8,240.5,239.2,227.9 → **median236.7 / p95 249.8 / max249.8**。
- wake_to_done ms:440.8,419.1,486.6,494.3,457.6,466.9,483.5,473.8,477.4,460.7 → **median470.35 / p95494.3 / max494.3**。
- wake present_prepare中位约236.7ms，几乎等于 wake_to_start；**所以“188.8≈250ms轮询”的P0推断不成立**：对托盘队列，该计时起点在出队之后；对任务栏恢复，起点在_taskbar_present。它测到的几乎全是_present_window到_present_start的准备段（含16ms after）。
- 设置/语言/click_optimize：仍无自然样本（探针已接）；没有编数字。

## 2. H1 真正排队基线（6.0.195只读补计；不改轮询）
6.0.194没把排队等待计入wake；按用户指令先补测：6.0.195仅在 `_tray_enqueue` 同步记 monotonic入队时刻，在 `_poll_msg_queue` popleft时算 `tray_queue_wait_ms`，并把wake_to_start/done起点改为enqueue。未动250ms周期。
- `memwise_gui.py:1148` `_tray_queue_ts`；`:1152-1155` `_tray_enqueue`（queue.append+ts.append）；`:5430,5435` 出队取ts并 `_ux_rec("tray_queue_wait_ms", _ux_enq_t)`/wake起点。
- 旧250ms轮询下10个托盘样本：第1个n=1=102.3ms；随后9个 aggregate `n9,sum597,max92.1` → 合计 **n10 mean69.9ms / max102.3ms**（aggregate未保留逐样本中位/p95，故这两项不伪算）。这证明真实排队约几十ms，原先用250ms理论上限猜“188.8≈轮询”不成立。
- 同10样本 enqueue起算 wake_to_start：首257.1ms + n9 mean191.7/max215.4；wake_to_done首487.7ms+n9 mean427.0/max450.3。中位/分布仅对1.2那10个from-dequeue samples有完整列表。
- 此时最大已量段依次：wake present_prepare/准备~236.7ms > queue wait~69.9ms；**“H1是最大热点”没有被数据支持，后续不应盲改轮询**。

## 3. P1-b：只改一处 H1事件驱动 → 实测崩溃 → 立即回退
### 试改（6.0.196，commit73aaed4；exe AA4DCEB0…555DA277）
- 在 `_tray_enqueue` 尾部加：`_g.root.after(0, _g._poll_msg_queue)`，让wndproc入队后立即排一次Tk空闲泵；保留250ms周期后备。原意图只去掉最多250ms等待，不动动画/清理/after周期/无新线程。改点：6.0.196的 `memwise_gui.py:1152 _tray_enqueue` / `:1161 root.after(0…)`。
- 回归1261、version_audit OK；安全门槛无静态失败。
### 实测结果：不可接受
- 用与6.0.195同条件的托盘消息触发后，6.0.196进程PID31852于 **01:04:27** 发生 Windows WER **AppCrash MemWise.exe 6.0.196.0**：事件名 **BEX64**，ucrtbase.dll，异常码 **0xc0000409**（P9=7）。旧进程退出，01:04:31 watchdog 以 `--restored` 拉起PID31044；程序日志记录“检测到上次崩溃，已自动恢复”。
- 6.0.195同法多次触发未崩；6.0.196唯一行为差是wndproc里 after(0)；但不可能在用户进程上反复复现，所以结论是“该改法触发/伴随实际崩溃，安全不可接受”，不是统计性能结果。
- **没有可用的 after 性能数字，也没有做 idle CPU：崩溃后立即回退，安全优先，不复现第二次。**
### 回退（6.0.197，commit97bd78e；build37669ce；exe 9623EDF1…6D8C737）
- 只删 `_tray_enqueue` 中 after(0) 的6.0.196新增块和对应断言；保留6.0.195只读queue_wait探针和原250ms轮询。回归1261、vstrict OK；01:08:03 PID19268 v6.0.197.beta启动；01:09:03正常首窗（D `ui=15/970|ui25=0|ui150=0|uiw=...`）无异常。
- 恢复点：d239259(6.0.195源码，仅探针新增)+回退commit97bd78e；旧exe dist\MemWise.exe.prev53=6.0.195，prev54=6.0.196崩溃exe仅留档。最终dist6.0.197=`9623EDF1…6D8C737`。
- CHANGELOG：195条=补记托盘唤醒排队耗时；196条“缩短了托盘唤醒的队列等待（已回退）”；197条“回退了会崩溃的托盘即时唤醒改动”。累计197。

## 4. 能力/安全结论与未做项
- 最终版本6.0.197=6.0.195功能面（6.0.194 UX探针+只读排队时刻），清理参数/安全门/full冻结/extreme已回退/动画全未动。能力不缩减。
- **未进入P1-c**：present_prepare（startup中位156.5ms/唤醒236.7ms）、present_total（407/470ms）、启动阶段后续优化都未改。
- **未完成idle CPU核对**：H1无有效after，立即回退；本轮没有做安全的“减少轮询周期”实验，因为实测queue wait仅mean69.9/max102.3ms，H1成为最大热点的前提不成立，应先量present_prepare各段（需要再批细分探针）。
- 此轮唯一实际耗时结论是基线及“188.8不是轮询”口径纠正；没有交付经证明的性能提升。

