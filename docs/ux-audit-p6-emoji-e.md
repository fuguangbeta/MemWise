# P6-emoji-e · 字体度量磁盘缓存 6.0.210（已按批准实现）

> 2026-12-25 · 用户已同意磁盘缓存方案。仅缓存 `_log_slot_px` 的字体度量；不改视觉/动画/首帧/清理/线程。

## 1. 实现
- `memwise_gui.py:_log_slot_px`：优先读 `state_file()` 同目录 `data/memwise_fontmetrics_cache.json`；key JSON 含 schema1、font.actual的family+size+weight+slant+underline+overstrike、dpi=winfo_fpixels('1i')、tk scaling、`probe_hash`（稳定FNV1a32；hashlib被PyInstaller排除不能用）、probe_len=29。当前环境key值含dpi143.858、scaling1.99803、familyConsolas、size9、fnv1a32:519f4f2d。
- value：`maxw`（原逐字最大宽）、`slot`；slot由 `int(max(_LOG_SLOT_PX=19, maxw+_LOG_ICON_GAP=4))`。当前实际系统约200%DPI：maxw25→slot29（同原实测值，非20；20是Consolas9@100%DPI值，公式未变）。
- 校验：payload key完全相等、version1、maxw/slot为int且范围合法、**slot必须等于max(19,maxw+4)**；缺失/坏JSON/不匹配/不合法→照旧measure全串并原子回写。写 `cache_path.pid.tmp`→`os.replace`；失败静默、不阻断测量返回值。缓存路径仅由`_build_ui`在真实log widget上设置（`_fontmetrics_cache_path`），测试stub不带路径仍走原直接measure，不写真实data。
- 无新线程、无sleep/异步prewarm；首次仍同步measure。

## 2. 槽宽验证
- 6.0.210首个空缓存启动写：maxw25 slot29 (`key`见文件)。等同原公式；100%DPI时原/min Tk实测maxw16→slot20（P6-d），缓存通过同公式与key(DPI)失效保证不会拿100%值给不同DPI。
- 实测原环境DPI143.858/scaling1.998，故缓存值29是预期正确，不改排版。

## 3. before/after同条件n=10
| 指标 | 6.0.209无缓存 before(med/p95/max) | 6.0.210有缓存 after(med/p95/max) | 中位变化 |
|---|---:|---:|---:|
| build_ui |441.0/548/548 |**14.0**/87/87 |**−427ms（−96.8%）** |
| ui_built |689.0/932/932 |**247.5**/610/610 |**−441.5ms（−64.1%）** |
| present_done |1206.0/1472/1472 |**792.0**/1189/1189 |**−414ms（−34.3%）** |
- after缓存n10 build_ui值:[87,13,13,14,14,14,22,13,16,14]；有一个87ms离群拉高p95，其余13–22ms。
- **首次空缓存启动（n1）**：build_ui501ms、ui_built753ms、present_done1296ms，仍如预期慢（与之前~450–500同一量级），不能当失败；它在启动中写好了缓存。

## 4. 状态/结论
- 收益：第二次起省约414–442ms（build_ui；ui_built/present_done同档），实现预期目标。槽宽不变，无视觉改动。回退点：6.0.209 prev67；若缓存读取失败原路径照常measure并写回，不会破坏显示。
- 回归1268全绿；version_audit严格通过（首次用hashlib被审计发现并改为内置FNV）；CHANGELOG210加“缓存了字体度量，让再次启动更快”；exe10513718B sha3B98B01F…D780D81F。
- key新文件为data/memwise_fontmetrics_cache.json由运行中的6.0.210首启产生（用户授权的功能数据）；测试/回退可删此缓存，下次重测。未push。
