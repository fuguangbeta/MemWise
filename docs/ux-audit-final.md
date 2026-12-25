# MemWise UX 审计总收尾（P0 → P5，本地候选6.0.208）

> 2026-12-25 · 不发布、未push。结论：**P1–P4无可验收后性能收益，所有实测主要成本均是固有/受保护或收益不足；无产品行为改动**。最终仍6.0.208，回归1268，version_audit OK，CHANGELOG208。

## 1. 逐阶段结果
|阶段|关键实测|结局|
|---|---|---|
| P1-a 基线 | 启动n10：ui_built med727.5ms、present_done1245ms(p952039)、startup present_prepare156.5/180；wake_to_done470.35；queue_wait mean69.9/max102.3 | 只测基线；更正wake口径 |
| P1-b H1 | after(0)托盘唤醒6.0.196触发WER BEX64崩溃；无有效after；回退6.0.197 | 失败回退，不宣称收益 |
| P1-c | present_prepare207.5：root.update首帧127.8=61.6%最大；deiconify idle27.7等 | 首帧不可动，未改 |
| P1-d | 未归lap=pp_delay_start mean21；deiconify必需idle；flags withdraw候选无改善回退 | 无收益 |
| P1-e | ui_built前build_ui518中位；buttons405.7/61.6%、logchart179.1/27.2%；tip_add≈0 | 最大来自ttk按钮 |
| P1-f/g | btn_log222/btn_opt145只跟文本emoji字形/位置；GC候选无改善回退；纯文字无尖峰 | Tk字体回退固有不可动 |
| P2 | 稳态GUI周期0.19%单核；tick71+poll14+typewriter9+refresh20 ms/分 | 改不了也不值得，没改 |
| P3 | 隔离n10：settings47.87、语言重建68.15、hover Style.configure0.00155、Tooltip _show4.53ms | 最大语言重建受保护，无安全改 |
| P4 | 可见/full idle线程：Tk0.845+engine0.768+memory0.154+emergency0.077+reclaim0.077≈1.921%单核（84%前两线程） | 降即改节奏/线程/清理→不动 |
| P5 | 源码/测试静态一致性：未确认低风险缺陷 | 零改 |

## 2. 不可动成本清单
1. 启动首帧`root.update()`强制真实paint：128–134ms，均值约62%present_prepare；18.9不变量+回归保护，不许替换update_idlets。
2. deiconify必需`update_idletasks`及布局：约28ms级；Canvas真实宽度/首帧所需。
3. emoji/中文混排文本首次Tk字体fallback：单按钮150–370ms级，随文本/位置走；去emoji/换字体即改视觉，预载只搬成本。
4. engine daemon+3 worker：idle1.92%单核中约44%主线程、40%dae、16%workers；降低需改心跳/清理节奏/线程模型，红线禁止。
5. 用户触发语言整树重建、settings同步构建：68/48ms，按功能必须完整执行，缓存/延迟会改行为或时点。

## 3. 未采项（absent，不补）
- 真正托盘withdraw隐藏、extreme模式idle、20s–5min footprint趋势/泄漏；各分组完整idle基线仅visible/full一个。
- P3附加右键菜单/排行10s/模式切换/滚轮拖动、hover整个tween、bu_logchart二层。均为absent，不伪装为已量。

## 4. 最终现场
- 6.0.208；exe10,509,995B sha1B6C788E72C50805D30935522733B63ACA0908E409E5FEC8EEECB1847AB048E9；HEAD d52a237(docs P4) +本轮收尾docs。
- 回归1268全绿，version_audit OK，CHANGELOG208，线上v5.10.154。无push/tag/Release，无清理参数/安全门/裁决/动画/首帧/线程改动。


## 追加（6.0.209，用户授权唯一视觉改动）
- 已按用户裁决去掉主界面8个按钮文字emoji并同步i18n/2条测试。同条件n10：build_ui中位467→441ms(-26/-5.6%)，ui_built723→689(-34/-4.7%)，present_done1246→1206(-40/-3.2%)；**未掉200–370ms**。emoji回退只解释部分成本；其余固有成本不变。详见docs/ux-audit-p6-emoji.md。
