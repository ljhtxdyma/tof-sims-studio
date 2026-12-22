# Repository Agent Instructions

本仓库是混合工作区。正式产品为 `tof_sims_studio/`，不要把厂商软件、真实语料、旧参考项目或生成物当作产品源码。

## 先读内容

- `README.md`
- `PROJECT_INDEX.md`
- `docs/HANDOVER.md`（交接快照：上手路径、坑点、下一步）
- `docs/PROJECT_STATUS.md`
- 与任务直接相关的架构、工作流或技术证据文档

## 默认范围

优先读取和修改：

- `tof_sims_studio/`
- `tests/`
- `docs/`
- `scripts/`
- `pyproject.toml`

默认不要索引：

- `.venv/`、`.validation/`、`.logs/`
- `build/`、`dist/`、egg-info、缓存
- `Examples/`（~2000 个 RAW，验证时按明确文件读取）
- `cross-section/`（`CROSS_SECTION_METHOD.md`、`phi_cross_section_reference.py` 是受维护的方法文件，可读；raw/ 大文件按需只读）
- `reference/`、`reference_exports/`

这些目录包含运行环境、生成物、大型真实语料或只读参考资产。需要验证时应只读取明确的文件，禁止使用 blanket `git clean`。`RAWHeaderViewer/` 是独立零依赖工具，不属于主程序。

## 已知环境注意事项

- 本机 numba 存在指向旧项目路径的陈旧缓存，跑 pytest / quality.ps1 前需 `NUMBA_DISABLE_JIT=1`；新机器一般不需要。
- `tests/test_ui/conftest.py` 提供 session qapp、逐测试配置隔离及 Qt 回调异常门禁。CPU/UI 检查可用 Offscreen；napari/OpenGL、截图与录像验收需原生窗口平台（本机 `QT_QPA_PLATFORM=windows`），不能用离屏跳过代替渲染证据。

## 工程边界

- RAW 解析放在 `core/io/`。
- 事件、cycle、校准与分析逻辑放在 `core/` 或 `pipeline/`，不要写进 Qt slot 或网页视图；`server/` 与 `web/` 同样不得承载科学逻辑。
- 插件必须懒加载，未完成代表性数据验证前不得作为默认科学路径。
- 候选分子式必须保留不确定性和证据。
- GUI 文本通过 `ui/i18n.py`（Qt）与 `web/js/i18n.js`（Web）提供中英双语，新增字符串双注册。
- LLM 输出永远是 advisory（标 provenance），不得静默改写确定性引擎结论；LLM 报告的质量必须经确定性校验层重算。
- 重要操作必须发布可审计的参数、结果、证据和来源。
- 不修改或删除用户、厂商、`Examples/`、`cross-section/`、`reference/` 数据，除非用户明确指定具体资产并确认恢复路径。
- 唯一例外是 `cross-section/CROSS_SECTION_METHOD.md` 与 `cross-section/phi_cross_section_reference.py`：它们是受维护的方法文件，参考脚本是 `pipeline/cross_section.py` 的对照基准，不是只读数据。修改必须同步方法文档与 `tests/test_analysis/test_cross_section_reference.py`，并在 PROJECT_STATUS 记录修改前后在真实 `cross-section/raw/` 样品上的逐离子计数对照（预期一致时写明一致，不一致时解释原因）。

## 正式入口

- Web UI（主推）：`launch_tof_sims_web.vbs` / `python -m tof_sims_studio serve`
- Qt GUI：`launch_tof_sims_studio.vbs` / `python -m tof_sims_studio`
- CLI：`python -m tof_sims_studio <subcommand>`
- 环境：`powershell -ExecutionPolicy Bypass -File scripts\setup_runtime.ps1`
- 质量：`powershell -ExecutionPolicy Bypass -File scripts\quality.ps1`
- Web E2E：`npm ci` 后运行 `powershell -ExecutionPolicy Bypass -File scripts\test_web.ps1 -StartServer`（独立服务、合成夹具、Edge 无头）

## Git 与文件归属

- 维护文件使用主题分支和可回溯提交；AI 分支使用 `codex/` 前缀。
- 提交前审阅明确路径的 `git diff` 与 `git diff --cached`，执行 `python scripts/repository_guard.py --staged`；禁止用整仓强制添加绕过数据边界。
- 索引检查读取实际暂存版本；新增可维护文件须有目录归属，数据/厂商/产物目录仅允许已声明的方法说明文件。
- `.gitignore` 不改变已有历史；仅取消资产跟踪时必须保留磁盘文件及恢复证据，不改写历史或清理大对象。
- 本地 Git 提交不代表远端已发布。未指定远端和发布范围时，不自动推送或为项目选择开源许可。

## 完成标准

每个行为变更增加聚焦测试。交付前运行完整质量脚本；PHI RAW 解析、校准或深度逻辑还需提供 `Examples/` 或 TOF-DR 导出的对照证据。无法运行的验证必须明确说明，不能用推测代替。
