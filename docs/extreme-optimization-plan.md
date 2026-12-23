# extreme 优化提案（6.0.191 基线；6.0.192 试验已回退，6.0.193 恢复）

> 2026-12-23 · 先提案，不动代码/参数/版本。依据：docs/extreme-freeze-plan.md 的重判、6.0.190 extreme 201窗 + 6.0.191 extreme 90窗（原审计时189+90；日志后续多出12窗，合计约291窗）、6.0.191 full 已正式冻结。
> 原则：只提有机制/有数据线索的单杠杆候选；不删“休眠/没触发”的自适应；不翻D4-L1.3（不保前台）、ignore_operations、global、B-first；不把去代码说成效果提升。

## 1. 现状确认（裁决/当前参数/证据）
**裁决性设置（不可擅改）**：extreme base target=20（Dynamic target可抬高）；foreground_protect=False（不保前台）；ignore_operations=True；global_ws=True（配对 global→shell fallback→modified→standby）；target_b_first=True（只看释放量低产，over不计）；system_shell=True；shell_interval_s=1.0；drag_guard=True；target_cooldown_s=3；kalman_r=2。

**自适应/Learning当前值**：
- ADAPT extreme：init .5；step .05；streak4；good_ms25；bad_ms300；i_min.20；i_max1.0；cd_gain.55；cd_clamp(.70,1.25)。i->cooldown_mul=clamp(1+.55*(.5-i),.70,1.25)：i=.20→1.165；i=.50→1.0。`agg`被full/extreme强制0.80，ADAPT的i不能把它降下来。
- AD-2：TARGET_DYNAMIC(headroom_pt .5, max_mul1.5)；target=clamp(best+.5,20,30)；挑战时−1.0；`best`=好窗B均值最低；相位跳变: |ΔB均|≥3 → best=当前pct、gstreak0、hold3、cq_left0。
- AD-2b：CQ_I_GAP=.15→extreme入场 i≥1.0−.15=.85且gstreak≥3；cq_left5、target−1、坏窗>300取消、冷却3。实测i最高约.50–.57、cq全0→**休眠保留**。
- AD-4：base64MiB；low_yield=clamp(1.0×gainEWMA,32MiB,64MiB)；结果低产=释放<low_yield（B-first不看over）；n≥2按2^(n−1)退避，上限60s×cooldown_mul。实测ly恒64；**是上限夹住，不是没消费**。
- AD-9 margin：base2.0；margin=max(2,min(3,1.5σ(最近20窗B均)))，历史<5→2；trigger=target−margin。实测mg3.0约64/291窗（6.0.190 54/201、6.0.191 10/90）。
- EFIS extreme白名单=[cooloff_base,learning_rate]；6.0.190 L: learning_rate .85→.60、cooloff 90/120/150；6.0.191 L: learning_rate .40–.55、cooloff120/150；其余7参数不在白名单（默认）。
- 排序静态四元组(.30,.20,.20,-.15)；PROCSCORE ALPHA.30/REFILL.12/NEG_FLOOR-1/COOL600/PF_BASE40；fast-track t_half<30s；L3每轮；sweep仅full不走extreme。

**最近数据（日志当前快照）**：
| 段 | n | B均/均最低/均最高 | pct | ui中位 | >25 | >150 | tx均 | freed均 |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| 6.0.190 extreme | 201 | 22.30/20.35/25.42 | 23.98 | 75ms | 186/201 | 43 | 8.56/窗 | 2344.9MB |
| 6.0.191 extreme | 90 | 22.05/20.19/25.28 | 23.84 | 21ms | 29/90 | 8 | 9.10/窗 | 2359.3MB |
| 提示词审计口径 | 189 | 22.07/20.20/25.10 | 23.75 | 74ms | 175/189 | 38 | 8.76 | 2299.7 |
- 两段全closed/pending-无异常、无arm/旧frz、sw唯一；psx 6.0.191修复后全非负；L full不再变，extreme两参仍动。6.0.191比6.0.190的ui数值低但只改仪表，相位/负载不同，不归因。

## 2. 候选优化项（每项单杠杆；待核实，不是结论）
### C1（P1，首选）相位重置对extreme：best=当前pct 会让best追高
- 机制：adaptive.update 在 |ΔB均|≥3 时把 best 直接设为当前pct（即使窗口是bad/高水位）。
- 数据：两段291窗中共19次相位重置（6.0.190 15/201、6.0.191 4/90）；有旧best可比较的17次中 **8次抬高best、9次降低**，另2次由无到有直接高初始化。实例：22.3→28.6、22.0→26.8、20.9→25.0、25.0→28.9、21.7→27.8、21.8→27.2；新段20.6→26.5。D行pct跳≥3更频繁（44+18=62窗）仅说明噪声大；判相输入实际是B均。
- 理论：best应是好窗最低水位；extreme B摆幅大，重置时直接把高水位写进best，使target=best+.5随后抬到25–29（>25共22/291窗=7.6%），与低水位目标背离。
- 只改一处：仅extreme的相位分支不写高best——建议 `s[best]=None`（旧水位作废等下一个好窗重学；等价让target回20）；其他模式/AD-2结构不动（full冻结版不可碰）。
- 可检验预测：目标>25窗占比从7.6%下降、target均值下降；目标事务tx与freed上升；B均/pct下降；若UI/>150变差或low爆则否定。
- 风险：目标更低→更多global目标事务（extreme无前台保护），可能增加卡顿/清理开销；不降安全门。
- 预注册验收：同相位≥60 baseline+≥60 candidate（且baseline出现≥5次向上重置，否则继续收）；必须全部closed、安全门不变；主指标 target>25占比下降、B均与pct不升；护栏 tx/freed不降、ui中位/>150占比不恶化；任一恶化为回退。
- 回退：单行条件回退到原 best=current pct；无新状态迁移。

### C2（P1，次选）AD-2 max_mul：extreme 1.5→1.25（cap30→25）
- 机制：TARGET_DYNAMIC.max_mul=1.5对所有模式；extreme base20→cap30。
- 数据：291窗target分布 20×38、21×65、22×112、23×19、24×17、25×18、26×3、27×3、28×13、29×3；**>25共22/291=7.6%，max29未到30**。6.0.190中target>25窗(n20)：B26.16/pct27.3/tx3.2/窗，vs其余B21.88/pct23.61/tx9.1；高target集中在高水位、目标事务反而少。
- 理论：若极端高目标让水位过高（26+），按模式收紧cap到25可使高水位时更积极；但cap只影响7.6%窗，也可能过度清理、加剧本来就高的UI。
- 只改一处：extreme专用上限=1.25×base=25（ModePolicy/target_for按mode，不改全局full）；不得同时改C1。
- 预测：受影响窗target降1–4pt→这些窗tx、freed升，B/pct下降。风险：全局清理开销/延迟升高；收益可能只限尾部窗。
- 预注册：需≥60 baseline+≥60 candidate同相位，**基线/候选各至少10个“cap本会绑定”（target>25）窗**，否则加到~120窗；主指标受影响窗B均/pct下降且全段B/pct不升；ui中位/>150占比不恶化；tx/freed不降。回退：extreme单独改回1.5；full仍用全局1.5。

### C3（P2，现在不动）AD-4去掉base上限64
- 机制/现状：ly恒64；gainEWMA≈远高于64（提示词审计口径≈262MB）。用D行tx聚合量做等分近似重放：6.0.190 tx1720，EWMA末值≈441MB、minafter5≈137、max≈684；6.0.191 tx819，末≈600MB、min≈159；**所有窗口EWMA>64**，上限全程绑定。
- 若去掉上限（下限32不变）：阈值≈EWMA→释放量低于hundreds MB几乎都判低产。近似重放测低于阈值的tx从当前很少（D low总9/189）升至≈976/1720（约57%）与441/819（约54%）。等分近似与真实每事务分布不同、不能当精确预测，但方向确定：低产/连续退避会大幅上升，extreme cooldown上限60s×mul，target事务频率可能坍缩。
- 结论：**先算的结果是高风险、不宜直接试**。理论收益（低产线不被夹）可能提高目标事务，但后果可能是过度退避；无证据支持现在去上限。
- 现在不动；若未来要验：先加只读实测EWMA诊断（gew=）并在相同相位观测≥30窗，再预注册≥60+60的A/B；止损：tx/窗下降>20%或low/冷却占比显著上升即回退。回退：保留min(64,EWMA)上限。

### C4（P2，保留休眠）AD-2b 挑战档
- cq全0、i最高约.50–.57<.85；机制完好但未触发。**休眠不是赘肉，不删、不调阈值**。i到不了.85时才谈下一步；无新数据前不动。

### C5（P2，暂不改）噪声 margin 顶3.0
- mg分布291窗：2.0×174、2.1–2.9共53、3.0×64（6.0.190 54/201、6.0.191 10/90）。语义：trigger=target−mg，mg变大是把触发线调低、更早清理，不是“松油门放慢”；高波动时顶格是在更早介入。
- 分组（6.0.190，mg3 n54 vs其余 n147）：B22.89 vs22.09、pct24.69 vs23.72、freed2490.6 vs2291.3、tx7.9 vs8.8、ui107 vs133.6；新段mg3 n10：B22.22 vs22.02、ui47 vs73。相关性不能说明因果，也没有“放慢过头”的方向证据。**不改**；如需评价需按同相位分层控制目标/负载。

### C6（P2，证据不足）EFIS extreme 两参数 learning_rate / cooloff_base
- 两参有消费者、实测在变（6.0.190 LR .85→.60、cooloff 90/120/150；6.0.191 LR .40–.55、cooloff120/150），不是无消费残留，不能当赘肉删；但变值≠有收益。
- 现无单变量A/B证据：cooloff_base只影响失败后的冷却（extreme fail总少），learning_rate影响全部learner反馈EWMA；两者同时漂移并与负载混在一起。当前**保留、不冻结不扩白名单**；若要测“冻结成固定值是否不劣”，需要≥60+60同相位A/B（一次只测一个参数），否则不动。

### C7（P2，不能靠再加转盘点解决）i长期地板.20
- 数据：6.0.190 i=.20占167/201=83.1%，i>.20 34窗；i=.20窗 B22.72/pct24.50/tx8.09/ui127.2 vs i>.20 B20.27/pct21.41/tx10.85/ui123。6.0.191 i=.20 14/90，其他在.24–.57；i=.20 B22.95/tx8.29/ui86.1 vs其余B21.93/tx9.23/ui66.9。
- 解释：i=.20时刹车已多数贴底；它只乘cooldown_mul到1.165（上限1.25）、影响trim interval/冷却，**agg仍被强制0.80，sweep_time在extreme无消费**；所以i再降也压不动主强度。低i窗tx确实低于i>.20（8.09vs10.85），但幅度有限且这些窗本来就高B高UI。ui>150窗tx：6.0.190 8.35vs8.61（几乎一样），6.0.191 7.75vs9.22（低16%），说明现有刹车只部分减量，无法靠调i解决无前台保护造成的感知。
- **现在不动**：不把i_min再加/减、不改bad_ms；真正有效的是不把extreme当交互模式用，或用户另行裁决前台保护（不许本轮翻案）。可在未来只读加入“窗口处于target_pause/all_pause时tx”诊断，但不在本轮代码范围。

### C8（禁止）UI/裁决性设置
- extreme不保前台、ignore_operations、global、B-first、target base20均既有裁决/设计；UI中位74/21、>150 38/8窗是现象记录，不是bug，不能通过改这些来“优化”。本提案不改。

## 3. 优先级与现在不动
- **P0（先做，不改代码）**：以6.0.191为extreme baseline；固定负载相位/尽快完成同相位A/B；在方案外先把AD-4实测EWMA作为只读诊断需求留档。
- **P1**：C1相位重置extreme不抬best（首选、证据最强）；C2 max_mul1.25（次选，与C1互斥、分版本）。
- **P2**：C3 AD-4去上限（高风险，先算，暂不试）；C6 EFIS2参数效果；C7 i地板排查；C5 margin仅观察；C4 AD-2b休眠不动。
- **现在不动**：不改target/margin/AD-2/2b/AD-4任何参数（等批准）；不删休眠项；不改安全门/裁决；不把full冻结的全局TARGET_DYNAMIC.max_mul动到full；不增加新自适应；不拿UI高当bug。

## 4. 数据量与预注册门槛
- 通用：同相位定义按实际判相输入B均（单窗|Δ|<3为稳定；记录相位重置段分开）；每臂≥30窗仅初筛、不裁决；C1/C2因事件稀疏必需 **≥60 baseline+≥60 candidate，且底线事件覆盖（C1 baseline≥5次向上重置；C2各≥10次cap可绑定窗）**，不足就延期，不以“数据不够”下结论。
- 预注册：单版本只改一项；主指标：B三列均值、pct；机制指标：C1 target>25占比/tx；C2受影响窗B/pct/tx；护栏：ui中位/>150占比/mean不恶化、tx/freed不降、low/cd不爆、closed/安全门不变；回归全绿、version_audit strict、重建exe同哈希；成功后≥30窗复验。
- 若数据不支持→回退该项并记阴性；不得临时改门槛。

## 5. 红线/回退
- 只读阶段不改代码/参数/版本；经用户点名单项批准后才动工；checked_replace命中≠1 SystemExit、看git diff --stat；不push/tag/Release；不动安全门；禁止分包多项。
- 备份：当前6.0.191 exe dist\MemWise.exe.prev48=6.0.190；本次未修改任何代码；任何候选单版本feature commit+build后失败用旧exe/commit（正向补丁，不git reset/revert）。

## 6. 2026-12-23 状态：C1+C2 已获用户批准并打包进 6.0.192（尚未验收）
- C1：`core/adaptive.py update()` 相位分支对 extreme 改为 `best=None`（中性/坏窗不立刻重学；仅好窗会再设best），normal/deep/full 原 `best=当前pct` 不变。
- C2：`modes.TARGET_DYNAMIC_EXTREME_MAX_MUL=1.25`；`target_for()` 仅 `mode=="extreme"` 用 base×1.25（cap20→25），其他仍 base×1.5（full 30→45不动）。
- 回归1257→1260（新增C1 extreme/full语义、C2 extreme/full cap断言）；version_audit strict；新exe 10,495,832 B / 5E6AA49A…4A0D89E1，build 32c52e2；尚待验收。整包验收，尚不得以“改了代码”宣称效果。
- 预注册门槛保持：同相位≥60+60窗、baseline≥5次向上重置、各≥10个cap绑定窗（不足延期）；看target分布/>25占比/均值、tx/freed、B三列/pct、ui>150/>25、low；ui或low爆→整包回退；改前备份=6.0.191 commit3386edb/exe SHA FE5266…CE30AA66。


## 7. 2026-12-23 01:49 睡前参照快照（6.0.192 候选45窗；无结论/未验收）
- 段：6.0.192 启动01:03:44后 extreme 45窗（01:04:46–01:48:56；截至01:49:38日志45窗、全closed=1/pending=-、无异常；PID26388未停）。**45<60，reference only**。
- 候选45：target分布20×8,21×2,22×2,23×29,24×1,25×3；均值22.49、max25、>25=0（C2 cap25生效的观测）；phase事件4次（向上1次）。B23.43/20.98/27.22、pct25.58；tx8.44、freed2863.0；low合计2（占窗4.4%）；i .21–.55未到.20。
- ui：中位24ms、mean130、max3059ms；>150 5/45=11.1%（护栏上限13.1%内）；>25 19/45=42.2%（baseline32.2）；max3059>baseline1538且略高于3000（严格护栏警示，不能因未满60定性）。
- 对6.0.191 90窗baseline（B22.05/pct23.84、target均值21.54、tx9.10、freed2359.3、ui中位21/mean70.5/>150 8.9%/max1538/>25 32.2%）：候选B/pct数值更高、target均值更高、tx更低、freed更高，方向不支持预测；n45不足、且baseline预注册本身不足（严格向上重置2<5；cap绑定2<10），**不能验收也不能回退裁决，留待明天补样/用户决定门槛调整**。
- 明天恢复：先查日志是否有新增（同启动段包含）；需补候选至≥60；baseline不足需用户决定“回6.0.191补基线或修订预注册”，不得拿6.0.190相位或事后改门槛。进程未杀/未换exe/未调参/未commit代码。


## 8. 2026-12-23 23:26 复核（6.0.193更正）：探索性负向，主门无收益；不是UI护栏破
- 日志轮转需合看 data/memwise.log.1 + data/memwise.log。6.0.192 extreme三段：PID26388 46窗、PID5896 195窗、PID8312 6窗后再增；累计247→253窗，全closed=1/pending-、无异常、无arm/旧frz、sw唯一、psx全非负。重启原因未确认，无崩溃堆栈。
- 长段195（12:44–15:58）：B22.11/20.28/25.18、pct23.82；ui中位74、>15023.6%、max2663；target均20.34、max25、>25=0%；tx8.70、freed2262.8；low12/195。对比6.0.191 90窗 baseline：B22.05/pct23.84/ui中位21。**主门未过：B +0.067、pct −0.023（未达≥0.5pt），没有压缩收益。**
- **撤回上版“UI明显恶化/护栏破了”**：6.0.191 90窗ui中位21是深夜相位异常好值；同相位6.0.190 201窗ui中位75、>15021.4%，与6.0.192长段74/23.6%基本一致→没有UI恶化证据；不得把深夜相位当护栏门槛。
- 结论：预注册前提未满足（向上重置2<5；cap绑定2<10；同相位60+60未建）→**探索性负向，非正式判失败**。6.0.193正向回退的理由是**主门没有收益（无收益的改动不留）**，不是UI。

## 9. 附查：连续低优化量窗是 ADAPT 暂停（正常机制）
- 6.0.192 extreme三段：freed<250MB 18窗全部 tx=0/0 且 tb 含 adapt；tx=0/0 21窗全部 tb含adapt。连续2–3窗低量（个别多窗）前均有 ui>300坏窗，D无low/cd惩罚，暂停到期恢复。非采集缺失/非故障/非C1C2副作用。详见 adaptive-design同题记录。


## 10. 2026-12-23 6.0.193：C1+C2 正向回退（试验结束）
- 按用户裁决，6.0.192两边界整包无收益→不留：长段195 B22.11/pct23.82 vs baseline22.05/23.84（+0.067/−0.023），未达≥0.5；target均20.34↓、>25=0%、tx8.70↓、freed2262.8↓。UI相位更正见§8；主门无收益是回退唯一理由。预注册前提未满足→只是探索性负向，不写正式失败。
- 代码恢复6.0.191语义：相位branch `best=float(pct)`；删除TARGET_DYNAMIC_EXTREME_MAX_MUL；target_for统一max_mul1.5/cap30；删除3条C1/C2断言，回归1257。6.0.192保留为历史试验及负证据，不再使用；full/other及全部裁决设置未动。此后extreme不再调参数。

- 6.0.193 build e329f69(exe10,496,294B/8A5E5EF9…2EB1B1; prev50=6.0.192)已换dist，23:38:13 PID24832 v6.0.193.beta启动，首窗closed=1/pending-/target20无异常。
