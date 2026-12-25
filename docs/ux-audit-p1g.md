# UX P1-g · btn_opt/btn_log 异常 create 的隔离差分（只测，无产品改动）

> 2026-12-24/25 · 起点与终点均为本地候选 **6.0.207.beta**（未发布）；本轮未改源码、未bump版本、未动任何UI/动画/清理。
> 所有实验在 `%TEMP%\mw_p1g_tk.py` 的最小 tkinter 环境跑（`Tk().withdraw()`→ttk.Frame→ttk.Button同选项），每场景10个全新Python进程。不是对产品exe打点。

## 1. 隔离对照（n=10，单位ms；median/max）
| 场景 | 结果 |
|---|---|
| 原来的8按钮顺序 `opt,dae,stop,excl,set,log,game,rank` | opt **97.0/136.9**、log **146.6/259.8**；其余 median4.1–13.5 |
| 单独（最小Tk只建1个）btn_opt `⚡ 优化` | **89.4/95.0** |
| 单独 btn_log `📜 学习日志` | **230.7/295.8** |
| 单独 btn_opt 纯文字 `优化` |3.2/6.3 |
| 单独 btn_log 纯文字 `学习日志` |3.2/3.7 |
| 全部8个改成纯文字（无符号）顺序同原 | 首个3.4/5.5，之后median0.2–0.3/max≤4.5；**两处尖峰消失** |
- 隔离复现：不依赖MemoWise对象、命令绑定或既有widget上下文，最小Tk里 opt/log 仍慢；去掉符号文字就降到3ms。

## 2. 换序试验（n=10，同 options，仅换创建次序）
| 顺序 | 第1个 create | opt | log | 第6个 | 备注 |
|---|---:|---:|---:|---:|---|
| 原序（opt第1，log第6） | opt97.0 |97.0|146.6 |log146.6 | |
| swap opt/log（log第1，opt第6） | log233.3 |opt2.8 |233.3|opt2.8 |慢点不再跟log自身位置 |
| log第1，opt第2 | log239.5 |opt14.6 |239.5 |（无） |后续无第二个尖峰 |
| opt最后（dae第1，log第6） | dae88.8 |opt3.6|143.9|log143.9|opt放最后不慢；第1个dae接走~89ms |
| log最后（opt第1，game第6） | opt96.5 |96.5|10.1|game149.2|log最后不慢；第6个game接走~149ms |
- **慢不固定属于btn_opt/log**：把log放最后它3-10ms，把opt放最后3.6ms；第一个含emoji/CJK符号的按钮接走80–100ms，后续在约第6个渲染时又有一顿，可由任意带符号标签接走。原先P1-f把“两个慢按钮”归因于按钮身份不完整，应改为“位置/文本字形触发”。

## 3. 逐option：由文本字形引发，不是命令/布局等
| 对照 | 关键结果 ms |
|---|---|
| btn_opt仅emoji `⚡`（n10） | 11.4 median / max127.9（多为轻，偶发首次fall back尖峰） |
| btn_log仅emoji `📜`（n10） | **218.6 / max264.7** |
| 先 `ttk.Button(text='优化')` 再 `.configure(text='⚡ 优化')` | create3.3；**configure84.5/max102.0** |
| 先 `ttk.Button(text='学习日志')` 再 `.configure(text='📜 学习日志')` | create9.2；**configure212.3/max247.3** |
| `plain_opt_seq`：opt改纯文字，其余原样 | opt5.5；后一个含符号的dae **83.8**；log第6个 **143.4** |
| `plain_log_seq`：log改纯文字，其余原样 | opt95.0；log第6个4.9；后一个含符号的game **144.1** |
- 这些对照里除了 **text（emoji+中文）** 外其它options（ttk.Button/frame/command lambda/pack同原次序）均一致；纯文字3ms、改成带emoji文字在create时慢，同一控件.configure改emoji也慢→**成本发生在Tk对含emoji文本字形的首次解析/字体fallback（不是ttk.Style/字体measure/hover/命令/pack）**。
- 结论边界：不能进一步精确到Tk内部哪张字形表（未做源码级Tk剖析）；但可独立归因到 text 内容，且与某个按钮身份无关。

## 4. 是否有不改视觉/功能/时点的改法：没有
- 改字体族/字号/删除emoji/改图片/改布局都会改视觉。
- 预加载或先建纯文字后configure：已测configure同样花84–212ms，只是推迟，不会减少总成本；在后台线程预加载违反红线且Tk非线程安全。
- 缓存/合并Style不能帮到：P1-f已测style/hover总0.3ms，本轮又证明纯文字全序列无尖峰。
- 因此本轮**无产品代码改动、无版本bump、无after性能数字**。这是Tk/Win字体fallback的固有成本；建议记为不可动，P1收尾转P2/P4，不再对这两按钮做无根据优化。

## 5. 验证与记录
- 全部20+场景×10次仅用 `%TEMP%` 脚本，不进入产品；git工作区除本报告/记录外无代码差异。最终仍6.0.207/回归1267/version_audit OK/CHANGELOG207；dist sha0D27D644…D7FB9DB3。
- 六处记录只追加“P1-g只测无改/结论”；未改CHANGELOG（无用户可见代码变更）。
