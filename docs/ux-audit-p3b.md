# UX P3-b · 隔离开发态采样（本轮未完成，未取得数据）

## 状态
- 本轮没有建立并运行临时目录的一次性 Tk harness，因此**没有 settings/lang/hover/Tooltip/菜单/排行/模式/滚轮/拖动的 n≥10 样本，也没有改法/after**。不编造数字。
- 现场保持6.0.208：HEAD720a075、exe sha1B6C788E…AB048E9、回归1268、version_audit OK、CHANGELOG208；本轮无代码改、无bump。

## 已知阻碍（供下一轮继续）
- 源码`core.config.resolve_base()`按`__file__`指向仓库，直接import会读真实config；必须把`memwise_gui.py`+`core`复制到临时目录后在该目录启动，才可把BASE_DIR指向临时区。
- `MemWiseGUI.__init__`在memwise_gui.py:1537用`SINGLE_MUTEX_NAME`创建全局单例互斥，实际6.0.208进程正在运行；临时实例需改名mutex/绕过窗口存在检测，并stub `init_runtime`避免复原系统文件缓存上限；否则可能被单例拦下或触碰真实运行环境。
- `_open_settings`会写入`self._dlgs`单例、`_hard_rebuild_ui`会重绑hotkey/tray；须逐次销毁对话框、不要save_cfg，操作只走测试CFG副本。未完成该harness前不能安全按真实交互跑。

## 下一步（需继续本任务时）
1) 复制`core/`+`memwise_gui.py`到%TEMP%独立目录，确认所有日志/config/state路径指向该目录。
2) 仅继承/改造最少所需UI：可为`MemWiseGUI.__new__`设置必要属性，或patch SINGLE_MUTEX_NAME/init_runtime/_spawn_watchdog。3) 在root.after链里执行n=10：open_settings→关闭→再开；hover event_generate Enter→after8帧；ToolTip `_show`→destroy；rank open→after10s update→close；滚轮/拖动用event_generate；语言切换在隔离CFG副本中允许。4) 测后用perf_counter汇总med/p95/max。

## 记录
- 本轮无新增CHANGELOG。报告只记“未完成/未取得数据”，避免把计划伪造成结果。
