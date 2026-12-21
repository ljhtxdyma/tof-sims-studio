# Contributing to TOF-SIMS Studio

本项目按科学仪器软件管理：改动需要可追踪、可回滚，并由与风险相匹配的新鲜验证支撑。

## Development Setup

```powershell
# 核心运行时 + 开发工具
powershell -ExecutionPolicy Bypass -File scripts\setup_runtime.ps1

# 同时安装可选 Python 插件
powershell -ExecutionPolicy Bypass -File scripts\setup_runtime.ps1 -WithPlugins
```

安装采用 editable 模式，确保从仓库外执行命令时也不会误载旧 wheel。不要手工删除 `.venv/Lib/site-packages` 中的单个文件；需要修复时重新运行环境脚本。

## Change Classes

开始前将改动归入 parser/scientific、pipeline/reporting、UI、plugin/runtime、documentation/governance 或 generated/reference data。分类决定测试深度和证据要求。

## Source Boundaries

- `core/io/`：厂商格式、header 与事件读取。
- `core/analysis/`、`core/annotation/`：无 UI 依赖的分析内核。
- `pipeline/`：面向用户的自动分析编排。
- `plugins/`：可选集成；保持懒加载。
- `ui/`：展示与交互，不承载科学算法。
- `validation/`：TOF-DR 对照读取和数值比较。
- `results/`、`reporting/`：结果包、溯源和报告。

不要恢复已经删除的重复入口、静态假仪表盘或历史计划文件；需要背景时查 Git 历史。

## Verification Matrix

| 改动 | 聚焦验证 | 交付门禁 |
| --- | --- | --- |
| RAW/事件/质量轴 | `tests/test_phi_raw_*`、`tests/test_event_parser.py`、`tests/test_spectrum_builder.py`、`tests/test_validation/` | `scripts/quality.ps1` + 真实对照 |
| 校准/峰识别 | `tests/test_analysis/`、`tests/test_pipeline/test_peak_annotation.py` | `scripts/quality.ps1` + 校准证据 |
| 深度/成像/3D | `tests/test_pipeline/test_depth_profile.py`、`tests/test_volume/` | `scripts/quality.ps1` + 适用的 GPU 冒烟 |
| Pipeline/报告 | `tests/test_pipeline/`、`tests/test_results/`、`tests/test_reporting/` | `scripts/quality.ps1` + CLI 样品冒烟 |
| UI/i18n | `tests/test_ui/`、`tests/web_unit/` | `scripts/quality.ps1` + 中英文截图/交互冒烟；Web 另跑 `scripts/test_web.ps1 -StartServer` |
| Plugin/runtime | `tests/test_plugins/`、插件探测 | `scripts/quality.ps1` + 依赖检查 |
| 文档/入口 | `tests/test_metadata/`、`tests/test_startup_identity.py` | `scripts/quality.ps1` + VBS 启动 |

标准门禁：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\quality.ps1
```

质量脚本包含不依赖浏览器的 Node 单元测试，需要 Node.js 22+。Web E2E 另执行 `npm ci` 后运行 `powershell -ExecutionPolicy Bypass -File scripts\test_web.ps1 -StartServer`。脚本使用本机 Edge、独立端口和合成 RAW；可通过 `-RawPath` / `-DepthRawPath` 指定明确的只读真实样本。脚本与固定依赖已纳入版本管理，日志、截图和 trace 留在 `.validation/web_e2e/`。详见 `scripts/web_e2e/README.md`。本机 pytest 前设置 `$env:NUMBA_DISABLE_JIT='1'`。

GitHub 托管 CI 以 `scripts/quality.ps1 -SkipSlow` 运行，且仓库不含 `Examples/` 与 `cross-section/raw/`，因此 36 项 `slow` 真实数据/厂商对照在 CI 上全部跳过——CI 绿不是科学口径验证。发布前必须在带真实资产的机器执行 `.venv\Scripts\python.exe scripts\scientific_gate.py`（缺失资产 exit 2，任何 slow 测试跳过或失败 exit 1；证据在 `.validation/scientific_gate_<UTC>/`），或运行不带 `-SkipSlow` 的完整 `quality.ps1`。CI 另有 `scientific` 作业，仅在 `workflow_dispatch` 时于带 `tof-sims-data` 标签的自托管 Windows runner 上执行同一脚本。该 runner 需一次性准备：把未入库的 `Examples/` 与 `cross-section/raw/` 复制进 runner 的检出目录（`_work\<仓库>\<仓库>`），作业的 checkout 已设 `clean: false`，不会清除这些文件；缺资产时作业以 exit 2 失败。checkout 不再清理，每次运行留下的证据目录 `.validation/scientific_gate_<UTC>/`（含 `pytest_tmp`）同样留在检出目录，需要时手工删除。检出目录只用于存放这些未入库资产，不要在其中改动已跟踪文件。`--collect-only` 只列出 slow 测试，`summary.json` 记为 `collected`，不是门禁结果。

## Documentation Policy

- `README.md`：用户与项目入口。
- `PROJECT_INDEX.md`：目录地图。
- `docs/PROJECT_STATUS.md`：唯一动态状态与验证记录。
- `docs/ARCHITECTURE.md`：稳定架构。
- `docs/WORKFLOW.md`：当前用户操作。
- `docs/MAINTENANCE.md`：目录归属、清点、依赖与发布维护方法。
- `docs/OPEN_SOURCE_ECOSYSTEM.md`：开源采用决策与上游来源。
- `docs/phi_raw_format_forensics.md`、`docs/TOF_DR_BACKEND_AUDIT.md`：技术证据。

行为、命令、目录、验证状态或科学风险变化时，同一改动内更新对应文档。不要在多个文档复制测试总数；动态数字只记录在 PROJECT_STATUS。

工作区全量清点使用 `python scripts/workspace_inventory.py --hash-owned`；该命令只读扫描，输出新的本地证据目录，不清理文件或遍历目录链接。源码审阅覆盖与文件清点分开记录。发布前构建 wheel，运行 `python scripts/check_wheel.py <wheel路径>` 检查全部源码和资源的字节一致性，再从源码目录外验证安装后的入口。详细规则见 [维护指南](docs/MAINTENANCE.md)。

## Data and Reference Policy

`Examples/`、`reference/` 和 `reference_exports/` 是真实语料或只读参考，不是普通源码。禁止批量清理、格式化或提交大型二进制文件。`.validation/`、`.logs/` 和缓存可再生，但删除前先确认没有仍被交付文档引用的证据。

TOF-DR 官方安装位于项目外部时可通过 `TOF_DR_HOME`/`TOFDR_HOME` 指定；代码必须保留无厂商安装时的打包回退和清晰降级。

## Review and Branching

协作仓库为 GitHub 私有仓库 [ljhtxdyma/tof-sims-studio](https://github.com/ljhtxdyma/tof-sims-studio)，远程名为 `origin`，后续开发基于 `origin/main`。首次发布使用与本地整理快照相同的文件树，保留远端 README 初始提交为父提交，不把旧资产历史带入远端。上传与实际 CI 状态见 [PROJECT_STATUS.md](docs/PROJECT_STATUS.md)；有提交或工作流配置不等于 CI 已通过。

日常开发先确认已有工作已经妥善提交或独立保存，再更新远端引用，从已审阅的 `origin/main` 建立主题分支。AI 辅助分支使用 `codex/` 前缀。一个分支处理一个有界问题，一个提交表达一个可审阅的逻辑变更；多人或代理并行时约定文件归属，不回滚其他人的工作。

```powershell
git status --short --branch
git fetch origin
git log -5 --oneline origin/main
git switch --no-overwrite-ignore --no-track -c codex/short-topic origin/main
```

提交前先按上面的验证矩阵完成适用检查，再审阅工作区与暂存区。以下文件名仅是一次成像修改的例子，应替换为实际属于本次任务的文件；不要盲目使用 `git add .` 或 `git add -A`。

```powershell
python scripts/repository_guard.py
git diff --check
git diff -- tof_sims_studio/web/js/views/images.js
git add -- tof_sims_studio/web/js/views/images.js tests/web_unit/async-images.test.mjs
git diff --cached --stat
git diff --cached
python scripts/repository_guard.py --staged
git diff --cached --check
git commit -m "fix(images): explain image retry state"
git status --short --branch
```

提交说明应回答问题、行为改变和验证结果；科学逻辑变更还需说明结果口径、适用输入和剩余不确定性。`repository_guard.py` 默认检查索引中全部已跟踪文件，`--staged` 检查本次暂存的新增、修改与重命名目标，并检测与完整索引的大小写冲突。两者均读取索引内容，不能代替暂存前的工作区审阅；它们也不替代质量测试、完整秘密扫描或许可审查。复用现有 [PR 模板](.github/pull_request_template.md) 保存这些信息。

验证与本地差异审阅完成后，只推送本次主题分支到同名远端分支，在 GitHub 创建以 `main` 为目标的 PR。下面名称须替换为本次实际分支：

```powershell
git push --set-upstream origin codex/short-topic
```

PR 中记录适用检查、实际结果、科学口径影响、证据位置和未运行项；审阅通过并核对 CI 后再合并。合并后可在干净工作区切回本地 `main`，使用 `git pull --ff-only origin main` 更新；若无法快进，先检查分叉原因，不强制覆盖。

旧 `main` 及其资产历史仅以本地标签 `baseline/2026-10-02` 保留（指向整理快照 `156ca38`，其父提交即接入 GitHub 前的 `main` 末端 `d0543e3`），仅供本地历史追溯。该标签包含旧资产历史，禁止合入新 `main`，不要使用 `git push --all` 或 `git push --tags`。检出该标签会写回现在已忽略的数据：切换时使用 `--no-overwrite-ignore`，遇到冲突不要强制覆盖。查看旧版本优先另建检出目录，例如 `git worktree add <仓库外新目录> baseline/2026-10-02`，避免把旧数据写回当前样品目录。

对已提交的错误，优先用 `git show <commit>` 检查影响，再用 `git revert <commit>` 生成反向提交并重新验证；冲突未解决时可用 `git revert --abort` 返回操作前状态。不要用 `git reset --hard`、blanket `git clean`、强制推送或改写历史来代替可审阅的修复。涉及数据文件的回滚不能依赖代码提交，恢复边界见 [维护指南](docs/MAINTENANCE.md)。

合并前确认差异只包含预期文件，适用门禁通过并记录证据。已有 `.github/workflows/ci.yml` 是可执行配置，实际执行状态以对应 GitHub run 和 PROJECT_STATUS 为准。私有托管不改变代码或参考资产的许可，不擅自添加开源许可证、公开仓库或扩大上传范围。

## Release Checklist

- 环境脚本在目标 Windows 环境可用。
- `scripts/quality.ps1` 完整通过。
- `pip check` 通过；插件相关变更完成插件健康检查。
- GUI 变更完成 VBS、中英文和小/大窗口冒烟。
- Pipeline 变更对代表性 RAW 完成 CLI 分析并检查结果包。
- 当前验证结果记录在 `docs/PROJECT_STATUS.md`。
- 文档没有旧路径、旧界面或已删除文件引用。
- 候选公式、插件能力和厂商兼容性没有被过度声明。

## Issue Triage

问题报告至少包含输入文件/步骤、预期、实际现象、日志或截图、受影响模块、是否影响科学解释，以及最小复现/验证方法。
