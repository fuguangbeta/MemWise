# MemWise 日志编码规范（T1 / C）

> 2026-11-21 高频周期日志：位置编码，字段顺序固定，只允许追加；旧 D1/D4/D5/D6/M9 与 [效率]/清理明细已合并。
> 低频 [启动]/[界面]/[异常]/[配置] 保留可读。

## T1（每周期一行）

T1|epoch|mode|G|mem%|availMB|dur|trim|fail|probe_ok/probe_total|netMB|agg|L3|L3x|deepen_cnt|deepen_MB|ws_sweep_rounds|trim_rounds|avg_pass|CPU|S|B|M|K|idle|P

- epoch：Unix 秒
- G：- 普通 / G 游戏
- CPU：候选/拒/7桶（<3,3-6,6-8,8-12,12-16,16-25,>=25）
- S：快照数/dt中位/dt最大/进程数
- 2026-12-10：删除 V 字段（样本/通过/阈值/树各档）——原三树投票层经证明恒真后整层移除，其后各字段左移一位
- B：稳态 r/n、回弹 r/n、WS未满 r/n（逗号）
- M：模式尾段
  - normal：轻收尾次数/L3补位次数
  - deep：收尾次数/收尾释放MB
  - full：`sweep次数/ok/no_effect/denied` 恒常驻；extreme：`G<全局WS次数>/<全局WS释放MB>`；其余按例外追加短标签——`_c<页数>` combine 有产出、`_f<硬缺页次数>` 本轮硬缺页 >0（2026-12-07 新增，用于判断清理代价）、`_r<候选>h<命中>` 回弹二轮有候选、`_e<次数>` 周期内追加收割、`_s0` 收尾未执行。例：`1/42/3/0_c12451_f200000_r1h1`、`G5/2048.0_f18300`
- K：拦截原因 code:count，最多 5
- idle：用户空闲秒
- P：target/紧急阈值/cpu_gate/io_gate
- F：`前台进程名/前台未变秒数`（C 方案量化用，2026-11-22 新增；名字截断 12 字符）
- L3x：layer3_extra MB；deepen_MB：deepen_extra MB

## C（清理+效率一行）

C|opt_bytes|netMB|sys|trim|fail|probe_ok/probe_total|avg_pass|ops(5)|top|reasons|mem%|availGB|eff|scores|raws|valid|K|calib_n

- top：name[:10]:MB
- reasons：code:count，最多 8
- scores/raws/valid：ERIS 五维、原始值、有效维
- calib_n：当前模式 ERIS 校准样本数

## 原因记号

core=系统核心进程；dir=系统目录进程(概率不足)；small=工作集太小；
fg=刚切走；cool=失败冷却中；cool17s=失败冷却中(17s)；
io=IO活跃；low=价值不足；rb=回涨不足(收益闸)；lite=轻量轮候选上限；liteL3=轻量轮跳过深度整理。

## O（full 系统操作一行）

`O|code:count,合计MB,末次MB,耗时s[,成功,前值MB]|...`

- fv=_flush_volume_cache；fv2=flush_volume_cache；cmp=clean_modified_pages；crc=clear_registry_cache；
- ws=empty_all_working_sets；sb=empty_standby；fc=filecache；fmp=flush_modified_pages；pls=purge_low_priority_standby；cb=combine。

## S（启动设置一行）

`S|mode|interval|gap|em|passes|ops|log|lang|never|game`

高频 [界面] 组不再落盘，关键状态由 T1/C 覆盖；GUI 仍完整显示。

## 无前缀行（raw）

T1/C/O/S/R/L/P 行不写 [时间][类别] 前缀，以首字段开头；时间由 T1 epoch 提供。

- R|hot|refillMB|last_freeMB
- L|profiles|anchors|fallback|supp|mode|warm/calib|params|dwell_skip|freeze
- P|probe_total|ok|pf_over|incomplete

## T1P（harvest 未完成轮）

`T1P|epoch|mode|mem%|partial=1|reason`

- reason=1：上轮 harvest 未完成，本轮跳过；2：harvest 超时 30s。
- T1P 轮不生成 C/O，也不向图表/ERIS 推送假零柱。
