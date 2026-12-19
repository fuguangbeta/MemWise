# MemWise 项目指令（AGENTS.md）

本文件是 MemWise 仓库工作区行为准则，每次会话注入。**只写稳定规则**：数字与状态一律现跑脚本或读 `workstate`。

> **适用范围**：本文件服务于作者本地的 AI 协作流程，其中引用的记忆库文件未随仓库分发。外部贡献者与外部 AI 助手请以 `README.md` 与 `LICENSE` 为准，代码改动请走 Pull Request；文中"维护者红线"不约束外部贡献者。
> **优先级**：系统/开发者指令 > 用户当前指令 > 本文件 > 记忆库与 skill；**用户当前指令优先于 skill**；冲突时先说明依据。

## 0. 接手

接手项目或压缩恢复时：读 `workstate.md` + `.dsh-mounts/handoff.md`，其余篇目按下表按需取。新窗口首次接手默认走 L2 全量审查 + 修复一轮；后续零星更新按 L0/L1。定点小改动（改一句文案、查一个数、跑一次回归）不必先读记忆库。预热与子代理首轮预热按 `session-protocols` / 团队约定执行。默认不使用子代理/智能体团队（用户 2026-12-19 定稿）；仅用户主动明确要求「开子代理/用团队」时才按 `team-collaboration` 启用。

## 📚 知识库索引（17 篇 + MEMORY.md）

需要时再读：写记忆前读 memory-writing-rules；改机制/删功能/改 UI 前读 design-invariants；动清理/学习/发布前读对应规格；red-lines 只读与本改动相关条目；发布、写记忆、测试数据、旧资产前读完整红线。

| 文件 | 何时读 |
|---|---|
| workstate.md | 压缩后第一件事：版本/任务/基线/发布状态 |
| pending-release-notes.md | 每次用户可见维护后追加 |
| memory-writing-rules.md | 写记忆前、归档/历史 raw 授权 |
| red-lines-and-work-ethics.md | 相关改动前读相关条目；发布/写记忆/测试数据/旧资产前读完整（含证明记录六问） |
| session-protocols.md | 会话开头、压缩后、预热、交接 |
| team-collaboration.md | 团队协作：角色/写权/派单/验收/阶段纪律/成本 |
| seven-stage-protocol.md | 七段任务协议、第 1–5 段操作、75 格协议、任务分级 |
| doc-style-guide.md | 写文档/CHANGELOG/README、发布前核查 |
| tooltip-and-i18n.md | 改 UI 文案、翻译 |
| animation-spec.md | 改 UI 动效、启动/托盘/子窗口/图表动画 |
| design-invariants.md | 设计不变量与不可动清单（设计使然/已裁决/禁止复活/翻烧饼）：改机制、参数、日志、UI、状态前必读 |
| release-and-pr-workflow.md | 发布流程、PR、停止权/文案确认/资产例外、发布脚本与档案 |
| release-stage-6-7.md | 阶段 6–7 发布准备、发布、旧资产核验、记忆库收尾 |
| project-overview.md | 架构/目录/构建/日志排查 |
| optimization-specs.md | 改清理机制、模式参数 |
| learning-engine-specs.md | 改 EFIS 调参、ERIS |
| environment-and-tools.md | MCP/Skills/环境与诊断 |

用户级规则见 `~/.dsh/AGENTS.md`；当前用户指令优先于本文件、记忆与 skill。

## 硬约束（不可越过）

1. **不用 git 回退还原文件**：`git checkout --`、`git reset --hard`、`git revert` 都不用于恢复内容；要改就正向改
2. **不删用户文件**：`memwise.log`、旧版本发布资产、用户数据一律保留
3. **不为省事牺牲功能**：不砍功能换实现、不草率弃用方法；改动最小化
4. **测试禁写真实状态文件**：`config/config.yaml`、`memwise_state.json`、`memwise_efis_state.json`、`memwise_eris_ewma.json`、`memwise_eris_calib.json`；验证用临时路径
5. **构建 exe 前确认 config 状态**（`MemWise.spec` 的 `datas=[]` 冷启动，不打包本机配置）
6. **发布新版本不动旧版本**：旧 tag / release / exe 资产原样保留，只建新 tag + release + 新 exe
7. **不留死残留**：功能下线就整块删干净（控件、字段、渲染方法、调用点、i18n 键、测试断言、文档描述一并清）；不留隐藏控件、注释掉的旧实现、`if False` 分支、"留着也许有用"的字段。**不许用"隐藏/不打包/改名兼容"逃避删除责任**；防御性代码必须写明收益且有测试守护，否则删。
8. **改代码前先报批**：先给范围、方案、验证与回退点；批准后的本地 commit 默认可；push/tag/Release 需明确授权。
9. **不改设计不变量**：改机制/参数/日志/UI 或删功能前先读 `design-invariants`；触碰硬不变量、已裁决项或已删功能须先请用户裁决，不得静默翻案。

完整红线、工作伦理与删码/删配置「证明记录六问」见 `red-lines-and-work-ethics.md`。

## 🔧 日常命令与指针

- **回归**：`python -B scripts\test_regression.py`；阶段跑相关断言，收尾全量复跑；全绿仍是交付门槛；非必要不构建 exe。
- **构建**：回归全绿后 `python -B -m PyInstaller MemWise.spec --distpath dist --workpath build --noconfirm`（版本/图标加 `--clean`）；构建永不放进含管道的条件链。完整纪律（taskkill、cmd /c 引号坑、`datas=[]`、残留清理、禁删日志）见 `project-overview.md`。
- **发布**：流程 / RELEASE_ID / 版本同步面（`APP_VERSION` 为唯一源，运行时由 `display_version()` 跟随，字面量仅 4 处）/ 旧资产核验见 `release-and-pr-workflow.md`。
- **文案**：CHANGELOG（四式、25 字、升级注意事项）、README 逐字核查、8 面适配见 `doc-style-guide.md`；tooltip 与 i18n 见 `tooltip-and-i18n.md`。
- **GitHub**：无明确授权不 push；批准改动后的本地 commit 默认可；操作前确认 GitHub / Gitee；`release_*.py` 一律用文件编辑；commit message 隐私红线见 `release-and-pr-workflow.md`。
- **项目**：Windows 内存看护（Python 3.14 + 纯 ctypes，零第三方依赖，单 exe）；架构与模块见 `project-overview.md`。

## 环境注意（详见 environment-and-tools.md）

- shell 实为 PowerShell：复杂中文与引号不内联，写脚本文件再执行。
- 卡巴斯基 + Defender：瞬时 Access denied 稍后重试。
- 项目根禁留临时文件；排查问题先看 `data/memwise.log`。
