# UX P3-c · 最小隔离 harness 成功，四项 n=10 实测（6.0.208，无产品改动）

## 1. Harness 怎么做成
- 把 `core/` 与 `memwise_gui.py` 复制到 `%TEMP%\mw_p3c_iso`，Python从该目录import源码（`core.config.resolve_base`为隔离core路径）；临时config写入的是 `%TEMP%\mw_p3c_iso\config\config.yaml`。
- 运行PYTHONPATH指向iso；`memwise_gui.init_runtime=lambda:True`（不碰系统文件缓存/目录迁移），`SINGLE_MUTEX_NAME='Local\MemWise_P3C_ISO_PROBE'`，`_activate_existing_instance=lambda:False`，`_spawn_watchdog/_check_watchdog/_watchdog_early_check=lambda…:None`，`MemWiseGUI._setup_hotkey_and_tray`stub为不注册托盘/热键只设`_tray_ready=False`；`root.withdraw()`隐藏。
- 真实6.0.208进程未被停止/操作，真实config/state未写（harness的_save_cfg只落临时iso config）。跑完exit0后确认临时绝对路径并删除整个`%TEMP%\mw_p3c_iso`，`git status --short`为空。
- 单实例严格只用于测试进程，唯一互斥名与真实实例隔离。

## 2. 四项 n=10 结果（同harness副本，ms；p95 nearest-rank）
| 项 | 方法 | n | 中位 | p95 | max | 原始摘要 |
|---|---|---:|---:|---:|---:|---|
| `_open_settings` 打开 |调用真实`app._open_settings()`；每轮destroy全部`_dlgs`并`update_idletasks`后重开 |10|**47.87**|**74.48**|74.48 |首轮74.48，余9轮45.2–50.5 |
| 语言切换整树重建 |`app._switch_language(lang)`在en/zh_CN交替10次；隔离CFG保存、真实`_hard_rebuild_ui` |10|**68.15**|**78.53**|78.53 |69.6–78.5附近波动，首轮78.5 |
| hover每帧Style.configure |取实际`btn_opt._mw_style`，直接计时一次`ttk.Style().configure(name,foreground=...)` |10|**0.00155**|**0.0151**|0.0151 |中位远小于1ms，仅首次慢0.015ms |
| Tooltip `_show` |真实`ToolTip(btn_opt,text)`后`_show()`（Toplevel创建/绘制/定位）再`_hide()` |10|**4.53**|**5.33**|5.33 |3.68–5.33 |
- 说明：hover项只量了每8ms动画里核心的`ttk.Style.configure`调用，不含Python颜色插值/after重排整个`_to/step`回调；该调用微秒级，不能支持“每帧configure是大头”的旧猜测。
- settings首开冷、后续稳定在45–50ms，整树重建语言约68ms是四项最大。两者都由用户单击触发，非固定周期；语言切换含`_save_cfg`、i18n set、重建所有控件和log恢复，功能/视觉要求必须完整执行。

## 3. 最大项/改法结论
- 最大实测是**语言切换整树重建（median68.15ms，n10）**；但它低频用户动作，整树重建是既定不变量，若缓存/延迟控件会改视觉/功能/时点或需长寿命缓存。没有找到不改这些的单点安全改法，**无代码改、无after、无版本bump**。
- settings47.87ms是第二，cold first74；同样无安全复用（对话框销毁是单例语义）。Tooltip4.53ms、hover Style.configure0.00155ms不是热点。
- 附加请求/排行/模式/滚轮/拖动仍无样本；本轮时间盒只做了四项必须项。

## 4. 最终现场
- 仍6.0.208，HEAD720a075；本轮仅docs提交。回归1268/vstrict OK，CHANGELOG208。没有产品代码改动，临时目录已清理。
