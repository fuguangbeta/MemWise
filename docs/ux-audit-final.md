# MemWise UX 审计最终收尾（P0 → P1-h，本地候选6.0.210）

> 2026-12-25 · 未发布未push。本轮只读watchdog→init_done清点，无安全单点→不改；最终仍6.0.210。回归1268/vstrict/CHANGELOG210。

## 最终可验收收益：6.0.210字体度量缓存
| 指标 | 6.0.209无缓存n10 med/p95/max | 6.0.210命中缓存n10 med/p95/max | 变化 |
|---|---:|---:|---:|
| build_ui |441/548/548 |**14/87/87** |−427ms(−96.8%) |
| ui_built |689/932/932 |**247.5/610/610** |−441.5ms(−64.1%) |
| present_done |1206/1472/1472 |**792/1189/1189** |**−414ms(−34.3%)** |
- 空缓存首启n1：build_ui501/ui_built753/present_done1296（照旧慢，写缓存）；不能当失败或常态。
- 命中后build_ui原始10次[87,13,13,14,14,14,22,13,16,14]，一离群87拉高p95。
- 6.0.209去按钮emoji（用户授权）同6.0.208 n10：build_ui467→441(−26)、ui_built723→689(−34)、present_done1246→1206(−40)；逐按钮opt145→2.4/log222.4→4.7。6.0.210缓存把_LOG_ICON_PROBE首次font.measure回退回退约363ms从再次启动移除。
- 6.208→6.210总−454ms，其中缓存步−414ms；**唯一主要验收收益按缓存步记**，不重复相加。

## 6.0.210命中缓存启动段n10（ms，中位/p95/max）
imports→init102/366/366；init→runtime46/48/48；runtime→tk62/77/77；tk→state21.5/29/29；learner→efis1/2/2；efis→sniffer0.5/1/1；sniffer→engine1/2/2；build_ui14/87/87；ui_built→tray6/12/12；tray→watchdog5.5/6/6；watchdog→init_done60/68/68；run→hosts57.5/72/72；present_begin→start173/217/217；start→done235/249/249。imports块中位66.9。

## watchdog→init_done60ms本轮归因
- 仅读清点源码约1791–1837：after排程(5000/2500/600000)、winapi.is_elevated→enable_reduct_privileges（安全权限）、CFG.auto_start_admin旧自启清理、CFG.update_check可选检查、_poll_msg_queue一次（启动日志/引擎事件）、WM_DELETE_WINDOW绑定、CFG.auto_start_daemon可选排程，随后_ux_mark(init_done)。
- 全是安全/功能/协议必需或条件不触发项，无重复空转/可缓存/可删的一处。**本段未另加毫秒拆分探针**，不声称精确分摊；只读源码无安全候选→不改。
- imports102（engine/config30.95+stdlib29）不能lazy；run→hosts57.5建12窗口既定布局；present173/235是已裁定首帧/必需idle/动画。

## UX轮总账（P1–P6）
- P1：基线/口径更正；H1 after(0) BEX64崩溃回退；present子段表明root.update首帧/deiconify必需idle不可动；build_ui归因到按钮与emoji；GC候选无改善回退。
- P2：稳态GUI周期0.19%单核；tick/poll/typewriter/refresh实测，无可安全降收益；目视full idle约1.92%=Tk0.845+daemon0.768+workers0.31，降即改节奏/线程/清理→不可动。
- P3：隔离n10 settings47.87、语言重建68.15、hover Style.configure微秒、Tooltip show4.53ms；最大受保护，不改。P4只读线程归因；P5静态无确认缺陷。
- **净交付只有6.0.209按钮纯文字和6.0.210字体度量缓存；后者使再次启动present_done中位−414ms。其他全为归因/不可动/失败回退，无别的验收后收益。**

## 不可动成本清单
- root.update首帧128–134ms、deiconify必需idle、动画时值流程。
- 槽宽/字体布局不改（缓存实测20@100%DPI，本机约200%DPI为29）；emoji回退已由缓存规避。
- engine daemon+workers idle约1.92%单核，其中Tk0.845、daemon0.768、三worker0.31；改需动心跳/清理/线程模型，禁止。
- 用户触发语言整树重建68ms、settings同步构建约48ms；必须完整。
- 未归因idle约1.6%属未采/未证，不当可改收益。

## 未采项（absent，不补）
- 真tray withdraw idle、extreme idle、20s–5min footprint趋势、完整四组idle基线；右键菜单/排行10s/模式切换/滚轮拖动/完整hover tween/bu_logchart完整二层。
P4只visible/full与OS最小化近似（非tray）。不伪装已测。

## 此后若再动UX必须
1. **用户明确批准**；2. **同条件n≥10 before/after**（同exe/环境/缓存状态；空缓存首启与命中分开、报p95/max、不藏离群、先预注册）；3. **不动红线**：首帧root.update、deiconify必需idle、动画/流程/布局/功能、清理参数/安全门/裁决、不新增线程；4. 无改善/有风险立即正向回退并记录；不push/tag/Release；同步六处记录并过回归+strict审计。

## 状态
- 6.0.210；HEAD e344f13 docs P1-h +本轮final docs；exe10,513,718B sha3B98B01F…D492780D81F；回归1268/vstrict；CHANGELOG210。本轮无代码改/no bump/no after。
