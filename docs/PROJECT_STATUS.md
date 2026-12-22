# Project Status

最后更新：2026-12-22

本文件是唯一动态项目状态记录。架构和规则以 `ARCHITECTURE.md`、根目录 `AGENTS.md` 与 `CONTRIBUTING.md` 为准。

## 复核与跟进：12-10 ~ 12-16 接手工作的独立复核（2026-12-21）

对 2026-12-10 至 12-16 的接手提交（PR #5–#14）先做只读复核，再按结论做跟进修改。跟进分支 `codex/review-followup-20261221`（基于 `main` `d339e28`；已推送并开 PR #15，合并待用户确认）。

- **复核结论（独立复跑，不沿用原记录）**：第三批拆分提交 `ef4338c` 上完整 pytest **3207 passed / 7 skipped**（924.21 s）；原生窗口 slow **36 passed / 0 skipped**（125.98 s；这次 slow 复跑的输出只在控制台，未单独落日志）。ruff、repository_guard、Web 单测 645/645 未在复核时单独重跑，引自 12-16 的完整门禁日志 `.validation/quality_20261216.log`。MainWindow 三批拆分经 AST 比对：第一批 10 个方法（9 个完全相同，1 个仅 import 上提）、第二批 43 个、第三批 41 个，方法体与原实现一致，无遮蔽或遗留方法变更。`cross-section/phi_cross_section_reference.py` 修改前后在 `cross-section/raw/` 全部 7 个真实 RAW 上逐离子带计数完全一致（I⁻：M1 848,304、CD1 1,048,791、T1 821,867、T2 756,282、T3 848,914、M2 839,445、CD2 895,927；周期数 145/137/148/186/141/145/160）。产品 `build_depth_ion_profiles` 与仅用参考脚本原语的独立计数在 10 个离子 × 7 个文件上逐周期完全相等（校准 RMS 73–107 ppm）；帧标记区域：7 个文件中 6 个恰为 `n_cycles` 个有数据区域；T3 为 142 个，最后一个帧标记之后的区域只有 1 条离子记录，参考脚本与产品的代码都按 `clip(0, n_cycles - 1)` 把它计入末周期（末周期自身 306,596 条，另加这 1 条），不是被吞并的完整周期；各文件内部周期均非空（`.validation/review_20261221/frame_regions.log`）。更正（12-22）：此处曾写“恰为 `n_cycles` 个有数据区域，无周期被合并”，前半句对 T3 不成立。未复核：Web E2E 浏览器用例未在复核时重跑；7 项跳过的逐项原因未单独核对。
- **cross-section 定位（用户确认）**：`cross-section/CROSS_SECTION_METHOD.md` 与 `cross-section/phi_cross_section_reference.py` 是受维护的方法文件（参考脚本是产品深度逻辑的对照基准），不是只读数据；改动须同步方法文档与参考测试，并在本文件记录修改前后的真实样品逐离子计数对照。`AGENTS.md`、`docs/HANDOVER.md`、`docs/MAINTENANCE.md`、`PROJECT_INDEX.md` 同步。
- **PR #14 合并**：第三批 MainWindow 拆分复核无行为差异后合并，合并提交 `d339e28`，本地 `main` 已同步。
- **对比视图切页后不丢作业（Web）**：`web/js/views/compare.js` 卸载时只中止前端等待并保留 `jobId`/`resultId`，再次挂载时接管同一服务端作业（不重复提交、可取消、完成后替换旧结果）；提交请求不再随卸载中止（请求可能已在服务端建好作业，丢弃 ID 会留下无人跟踪的作业）；服务端已不认识的作业释放表单并显示错误。线色由 8 种扩到 16 种（新增 8 色按 CIEDE2000 取与已有颜色距离最大者），16 个样品不再共用颜色。新增 `tests/web_unit/compare-lifecycle.test.mjs` 7 项与颜色测试 1 项（Web 单测 653/653）；测试 DOM（`async-test-dom.mjs`）补 `#id`、`[attr]` 复合选择器与无绘图上下文的 canvas。已知限制：整页刷新后仍找不回运行中的对比作业（需服务端提供运行中作业查询）。
- **阻塞作业取消（服务端）**：`server/jobs.py` 的 `_run_blocking` 在启动调用线程前检查取消标志。此前作业被共享池认领后、等待阻塞 worker 期间收到取消，仍会发起模型调用，且调用很快返回时作业被记为 `succeeded`。新增 `tests/test_server/test_jobs_blocking.py::test_blocking_job_cancelled_while_waiting_for_a_worker_never_starts_the_call`。
- **科学门禁如实记录**：`scripts/scientific_gate.py --collect-only` 的 `summary.json` 状态由 `passed` 改为 `collected`（exit 0，明确不是门禁结果）；收集失败仍记 `failed`。新增 2 项测试；本机实跑 `--collect-only`：36/3217 collected，状态 `collected`。
- **CI `scientific` 作业可用性**：`actions/checkout@v4` 设 `clean: false`——默认清理步骤执行 `git clean -ffdx`，会删除放在自托管 runner 检出目录里的未入库真实资产，作业必然以缺资产（exit 2）失败。runner 准备步骤写入 `CONTRIBUTING.md` 与 `scripts/README.md`。未在带 `tof-sims-data` 标签的 runner 上实际触发验证；仓库未注册任何自托管 runner（12-22 以 `gh api .../actions/runners` 查询，返回 `total_count: 0`，存 `.validation/review_20261221/full_review/runners_20261222.json`），该作业目前无法触发。`clean: false` 后各次运行留下的 `.validation/scientific_gate_<UTC>/` 证据目录不再被清理，已写入上述两份文档。审阅另指出 `clean: false` 同时跳过硬重置。12-22 对照 `actions/checkout@v4` 源码确认：`clean` 为 false 时整个清理块（`git clean -ffdx` 与 `git reset --hard HEAD`）都不执行，而检出步骤仍是 `git checkout --force`——已跟踪文件会被更新到目标提交，未跟踪与被忽略的文件留在检出目录，所以各次运行的证据目录（含其中的 `pytest_tmp/`）会在 runner 上累积（本机每个 `scientific_gate_*` 目录 48–49 MB）。候选跟进是在作业里显式执行 `git clean -fdxe Examples -e cross-section/raw`：12-22 在一次性临时仓库里验证，它删除 `.validation/` 与其他未跟踪文件、保留两项未入库资产、不碰已跟踪文件。未在真实 runner 上核实其影响，未实施。runner 检出目录只用于存放未入库资产，不要在其中改动已跟踪文件。
- **文档更正**：2026-12-15 记录的 M1 I⁻ XZ `848,028` counts 有误，新旧参考脚本在该文件上均为 **848,304**（见上），已在原处更正。
- **本轮验证（2026-12-21，原生窗口平台）**：完整 `scripts/quality.ps1` exit 0 —— repository_guard 通过（运行时索引 565 个文件，新增测试文件入库后为 566）、compileall、ruff、Web 单测 **653/653**、Python **3210 passed / 7 skipped / 52 warnings**（965.76 s；跳过数量与既记录的 7 项一致，逐项原因本轮未重新推导；日志 `.validation/review_20261221/quality_followup.log`）。提交后在干净工作区的 `a505787` 上复跑同样 exit 0：**3210 passed / 7 skipped / 52 warnings**（887.91 s；repository_guard 566 文件、ruff、Web 单测 653/653；日志 `.validation/review_20261221/quality_final.log`）。聚焦复跑：`tests/test_server` 696 passed、`tests/test_metadata` 220 passed。浏览器 E2E `scripts\test_web.ps1 -StartServer -SkipUnit -Cases 'shell,responsive'`：**47 passed / 0 failed**，无未捕获页面异常（证据 `.validation/web_e2e_followup_20261221/`）。另以独立端口服务和无头 Edge 实测对比视图的作业接管（只读 `cross-section/raw/` 的 M1/T1/T2 三个负离子 RAW，输入前后 SHA-256 一致）：运行中切到其他标签再切回，接管同一服务端作业（隐藏期间进度 0.04 → 0.24，全程仅 1 次 `POST /api/comparison`），三样品正常完成；隐藏期间完成后回到标签页显示新结果；接管后取消，同一服务端作业状态为 `cancelled`；无页面异常（证据 `.validation/review_20261221/compare_reattach_0df8214/`；本条原写 `compare_reattach/`，该目录在下一条修复后复跑时被新证据替换，旧证据已改名保存；前两次尝试因验证脚本自身的参数错误失败，已另存为 `compare_reattach_attempt*_scriptbug/`，与产品无关）。周期数 145/148/186 与上文复核一致；对比视图发布的总计数是全图逐周期计数，与参考脚本默认中间 Y 带的逐离子计数口径不同，不能直接比较。当时未运行：远端 CI、`scientific` 作业（需 `tof-sims-data` runner）、其余 E2E 用例，后续见下一条；整页刷新找回运行中的对比作业仍是已知限制。
- **推送、PR #15 与合并前审阅（2026-12-21）**：分支已推送并开 PR #15（目标 `main`，按仓库模板）。`0df8214` 的远端 CI（运行 50801319302）：`repository` 通过；`test` 通过（14 分 01 秒：pytest 3071 passed / 110 skipped / 36 deselected / 134 warnings，Web 单测 653/653，wheel 构建与隔离安装检查通过，Web 集成 131 passed / 0 failed，首次尝试即通过）；`scientific` 按设计跳过（无 runner）。审阅修复推送后的 `1868569` 远端 CI（运行 50813244616）：`repository` 通过；`test` 通过（15 分 28 秒：pytest 3071 passed / 110 skipped / 36 deselected / 134 warnings，Web 单测 659/659，wheel 检查通过，Web 集成 131 passed / 0 failed，首次尝试即通过）；`scientific` 跳过。文档更正提交 `15a29c2` 的远端 CI（运行 50817913077）：`repository` 通过；`test` 通过（13 分 27 秒：pytest 3071 passed / 110 skipped / 36 deselected / 134 warnings，Web 单测 659/659，wheel 检查通过，Web 集成 131 passed / 0 failed，首次尝试即通过；日志核对：一条 `Web E2E: http` 头、无 `::error::`）；`scientific` 跳过。更正：本条曾写“其中一次 E2E 尝试失败后由脚手架重试通过”，所依据的是 CI 日志里步骤脚本的回显行，不是实际告警；两次运行的 Web 集成均一次通过。`0df8214` 上完整默认浏览器 E2E：**61 passed / 0 failed**（`.validation/web_e2e_full_20261221/`）。合并前做了一轮独立只读审阅：无 Critical / Important，Minor 三条。(1) 结果读取在卸载后才返回时，旧运行会先清掉 `jobId`/`resultId` 再判断控制器归属，接管方随后以空 ID（即“latest”）读结果；(2) 卸载期间的状态文字与错误不保存——提交在隐藏期间失败，回到页面看不到错误，提交进行中回到页面状态行为空；(3) 提交请求经请求层受 30 秒超时约束（既有行为；正常情况下提交立即返回作业 ID，未改）。经核对：产品的 `watchJob` 在中止时必然先拒绝，“等待返回后再判断中止”是死代码，未加；结果读取晚于卸载才返回，在当前壳层下同样未发现可达路径，但视图不应依赖传输层的中止时序，按纵深防御处理。已修 (1)(2)：被中止的运行在结果读取返回后不再改动共享状态；释放作业 ID 移到控制器归属判断之后；运行状态、状态文字与错误跨卸载保留，挂载时恢复；未拿到作业 ID 前不显示取消键，拿到后立即可取消；失败时清空状态行。先写失败测试再改：`tests/web_unit/compare-lifecycle.test.mjs` 新增 6 项（文件共 13 项；Web 单测 **659/659**）。更正（12-22）：其中 4 项在修改前确认失败（`lifecycle_red.log`）；另 2 项（拿到作业 ID 前不显示取消键、卸载后晚到的结果读取不残留）是修改过程中补充的，未在旧代码上单独确认失败，只由下面的变异检查证明各自能杀死至少 1 个变异。逐项变异检查（`.validation/review_20261221/trace/mutation_results.log`）：8 个变异均被测试杀死；“仅把 ID 清理挪回判断之前”单独存活（前一项修复已使该路径不可达，保留为纵深防御）。修复后复验（原生窗口平台）：真实浏览器对比视图检查 **5/5**（隐藏期间进度 0.04 → 0.24，全程仅 1 次 `POST /api/comparison`，周期数 145/148/186，接管后取消的服务端作业状态为 `cancelled`，无页面异常，输入 SHA-256 前后一致；证据 `.validation/review_20261221/compare_reattach/`，上一版的证据改存 `compare_reattach_0df8214/`）；完整默认浏览器 E2E **61 passed / 0 failed**（`.validation/web_e2e_reviewfix_20261221/`）；完整 `scripts/quality.ps1` exit 0 —— repository_guard 通过（运行时索引 566 个文件）、ruff、Web 单测 **659/659**、Python **3210 passed / 7 skipped / 52 warnings**（870.70 s；跳过与告警数量与上一轮一致；日志 `.validation/review_20261221/quality_reviewfix.log`）。更正（12-22）：该日志末尾没有 `QUALITY_EXIT` 行（前两份门禁日志都有），exit 0 取自当次运行的控制台，日志内各步骤均为通过；门禁运行于提交 `ead7d58` 之前的产品与测试代码树，`1868569` 只改三份文档。文档数字补入后重跑 `tests/test_metadata` 220 passed（同样只有控制台输出，未留日志）。仍未验证：`scientific` 作业（仓库未注册自托管 runner）；整页刷新找回运行中的对比作业仍是已知限制。
- **PR #15 全量审阅与修复（2026-12-22）**：合并前对整条分支（`15a29c2`，10 个提交）做了三路独立只读审阅（服务端、Web、文档与证据），逐条对照源码与日志核实后处理。已修：(1) 阻塞作业的调用恰在取消后瞬间返回时被记为 `succeeded`（看顾线程只在两次 join 之间读取消标志）；终态改在 `cancel()` 所需的同一把锁下判定，取消先到则记 `cancelled`、丢弃结果。(2) 作业抛出 `SystemExit` 等 `BaseException` 时永远停在 `running`（`wait()` 挂到超时、事件流不结束），改记 `failed`，错误文本带异常类名。(3) 对比视图 16 个线色中 3 个对图表底色（`--bg2` `#f3f7fc`）对比度不足 3:1（金 2.25、浅蓝 2.44、粉 2.54）；重选调色板后最低 3.10（对 `#f3f7fc` 与白色取小），新增 8 色到其余颜色的 OKLab 距离最小 0.0997（原 0.0843）。(4) 切换语言时壳层重新挂载视图，状态行与错误框回显的是旧语言文字；改为按键（或服务端原文）保存、渲染时翻译。(5) 取消请求失败后作业正常结束，错误框不再残留。(6) 结果表的周期数与拟合峰数写入 HTML 前未转义，已转义。(7) 拒绝值不是 `Error` 对象时，处理函数自身抛错使视图停在“运行中”，现在以通用失败信息结束。(8) `scientific_gate.py` 的 docstring 与 `scripts/README.md` 补上“exit 1 也包含收集失败”（无行为变化）。核实后不改：`_run_blocking` 的“检查取消→启动调用线程”之间仍有极小窗口，调用可能照常发起，但作业一定记 `cancelled`、结果丢弃；共享池路径进入作业函数时不查取消标志（协作式取消，`comparison_api.py` 的 `work` 一进来就检查，其余作业在进度回调与发布前检查）；`clean: false` 的残留见上条。先写失败测试再改：`tests/test_server/test_jobs_blocking.py` 新增 2 项（其一同时覆盖阻塞与共享两路，文件共 8 个用例），`tests/web_unit/compare-lifecycle.test.mjs` 新增 4 项（文件共 17 项），`compare-view.test.mjs` 新增 1 项；每项都先在旧代码上按各自原因确认失败（`.validation/review_20261221/full_review/` 下的 `jobs_red.log`、`web_red.log`、`web_red2.log`）。本轮验证（原生窗口平台，最终代码）：Web 单测 **664/664**；`tests/test_server` 699 passed；`tests/test_metadata` 220 passed；真实浏览器对比视图检查 **5/5**（隐藏期间进度 0.06 → 0.24，周期数 145/148/186，接管后取消的服务端作业状态为 `cancelled`，状态行显示“对比已取消。”，无页面异常，输入 SHA-256 前后一致；证据 `full_review/compare_reattach_final/`）；完整默认浏览器 E2E **61 passed / 0 failed**（`.validation/web_e2e_fullreview_final_20261222/`）；完整 `scripts/quality.ps1` **QUALITY_EXIT=0** —— repository_guard 566 文件、compileall、ruff、Web 单测 664/664、Python **3213 passed / 7 skipped / 52 warnings**（919.04 s；跳过与告警数量与上一轮一致；日志 `full_review/quality_fullreview.log`，退出码行写在日志内）。门禁运行于本条数字补入之前的代码树（产品、测试与前述各处文档更正均已就位），文档补入后重跑 `tests/test_metadata` 与 repository_guard。未验证：`scientific` 作业（无 runner）；`clean: false` 在真实 runner 上的影响。

## 接手第四轮：MainWindow 第三批拆分（2026-12-16 晚）

第三轮 PR #13 已合入 `main`（合并提交 `ade3090`），并同步本地 `main`。本轮从 `main` 新建分支 `codex/mainwindow-split-batch3-20261216`，继续按业务边界拆分主窗口，行为与调用点不变，未改科学算法、RAW 解析、校准或深度计算路径。

- **Qt MainWindow 第三批拆分**：新增三个 Mixin：`ui/volume_handlers.py`（`VolumeHandlersMixin`，26 个方法，约 985 行：3D 体源加载、通道显示与预处理、iso 模型/网格导出、A/B 叠加、相机预设、转盘导出、napari 画布与活动图层信息条、正交投影）、`ui/dataset_handlers.py`（`DatasetDisplayMixin`，12 个方法，约 416 行：数据集显示、流式总谱就绪、分析状态失效、周期滑块与回调；`_is_depth_profile_memory_limit_message` 辅助函数随迁）、`ui/export_handlers.py`（`ExportHandlersMixin`，3 个方法，约 365 行：图像/谱图 CSV+溯源侧车/谱图图片导出与原子发布）。`MainWindow` 由 5,270 行降至 **3,492 行**，现继承 11 个 Mixin。新增模块已同步到 `PROJECT_INDEX.md`，`ARCHITECTURE.md` 的 Mixin 数量同步；`test_professional_workbench_contract.py` 两处 `QFileDialog.getSaveFileName` 补丁改指 `ui.export_handlers`。
- **验证**：移动方法覆盖的 19 个 UI 测试模块 **342 passed**（416.04 s，`.validation/focused_b3.log`）；`ruff check tof_sims_studio tests scripts`、`compileall`、`git diff --check` 通过；`tests/test_metadata` **218 passed**（27.85 s）；完整原生窗口 `scripts/quality.ps1` exit **0** —— repository_guard、compileall、Ruff、前端单测 **645/645**、Python **3207 passed / 7 skipped / 46 warnings**（914.15 s，日志 `.validation/quality_20261216_b3.log`）。

## 接手第三轮：全面审阅与第二批拆分（2026-12-16）

本轮审阅文档、CI、测试与主窗口热点，改动在工作分支 `codex/review-improvements-20261216`（基于 `main` `8c6f636`，尚未提交/推送）。

- **Qt MainWindow 第二批拆分**：按业务边界再提取三个 Mixin，行为与调用点不变：`ui/peak_handlers.py`（`PeakHandlersMixin`，27 个方法，约 680 行：峰表填充、权威 PeakList 编辑与撤销/重做、候选排序、峰选择与证据导航）、`ui/auto_analysis_handlers.py`（`AutoAnalysisHandlersMixin`，9 个方法，约 190 行：自动/批量分析对话框、worker 生命周期、QC 面板加载与结果发布）、`ui/analysis_handlers.py`（`AnalysisHandlersMixin`，7 个方法，约 430 行：TIC 归一化、质量过滤、ROI 裁剪与峰搜索的 UI 编排）。`MainWindow` 由 6,577 行降至 5,270 行，现继承 8 个 Mixin（ImageTools / SpectralTools / Multivariate / PlatformHandlers / SessionState / Peak / AutoAnalysis / Analysis）。新增模块已同步到 `PROJECT_INDEX.md`，`ARCHITECTURE.md` 的 Mixin 数量同步。测试补丁路径随模块归属更新：`test_professional_workbench_contract.py` 的 `QFileDialog` 与 `test_preprocessed_raw_boundary.py` 的 `AutoAnalysisWorker` 改指 `ui.auto_analysis_handlers`；其余测试经 `window` 实例调用，无需改动。
- **两个 Qt 偶发测试的时序加固**：`tests/test_ui/test_project_explorer.py` 的新模型目录异步加载等待由 3 s 放宽到 15 s 并在断言中输出实际列表；`tests/test_ui/test_dataset_switch_lifecycle.py` 的 `_wait_until` 统一由 5 s 放宽到 15 s 并输出存活状态说明，且失败流用例改为等待终止的 `stream_total_spectrum` 记录发布后再断言（元数据回调会先清 `_loading_in_progress`，仅等标志存在与错误槽竞态）。根因仍未最终定位；本轮降低共享 runner 时序敏感性并补充诊断信息，不以复跑通过宣称根因已修复。
- **Web E2E 峰编辑竞态加固**：`scripts/web_e2e/calibration.mjs` 与 `scripts/web_e2e/followup.mjs` 在峰编辑/新增保存后，不再以表单隐藏作为服务端已更新的依据（表单也会被无关 dataset/annotation store 事件关闭），改为 `waitForApi` 等待审计与峰表实际反映变更后再读取；`followup.mjs` 中新增峰的 `apiGet` 一并改为等待条件。语法检查通过；隔离服务浏览器回归 `calibration,curation` **15 passed / 0 failed**（`.validation/web_e2e_review20261216/`）。
- **CI/文档漂移修正**：`.github/workflows/ci.yml` 中 `scientific` 作业注释的 slow 测试数由 35 改为 36（与 `scientific_gate.py` 及 `quality.ps1` 警告一致）；`PROJECT_INDEX.md` / `ARCHITECTURE.md` 更新 Mixin 数量与新模块说明。
- **验证**：聚焦 Python 测试（移动方法覆盖的 UI 模块）**223 passed**（189.65 s），加固后的两个偶发测试模块再跑 **20 passed**（20.18 s）；`ruff check tof_sims_studio tests scripts` 通过；完整原生窗口 `scripts/quality.ps1` exit **0** —— repository_guard 559 个已跟踪索引文件、compileall、Ruff、前端单测 **645/645**、Python **3207 passed / 7 skipped / 46 warnings**（959.72 s，日志 `.validation/quality_20261216.log`；7 项跳过为 5 项可选 Torch 与 2 项 Windows 符号链接权限，与既有记录一致）。文档更新后另跑 `tests/test_metadata` **218 passed**（24.93 s），`ruff` 与 `git diff --check` 通过。未重跑远端 CI；本轮不改科学算法、RAW 解析、校准或深度计算路径。

## 接手第二轮：持续改进（2026-12-15）

- **分支收口**：`codex/takeover-fixes-20261210` 经 PR #5 合入 `main`（合并提交 `47b64bf`）；追加 `.gitignore` 忽略本地 `.workbuddy-ai/`。
- **cross-section 参考方法对齐**：`cross-section/phi_cross_section_reference.py` 增加负极性强制校验（`Polarity` 优先、`SecIonPolarity` 回退，正极/未知极性在读取事件前抛错），坐标改为 11 位字段（`0x7FF`，Y 偏移 11），宽度与默认 Y 带改由 header `ImagePixels` 推导并对越界坐标做边界过滤，header 解析对齐产品读取器（`=` 优先于 `:`、跳过 `[` 段落行）。`CROSS_SECTION_METHOD.md` 同步 §1.3/§3/§6/§7/§8。新增 `tests/test_analysis/test_cross_section_reference.py`（6 项）覆盖 11 位坐标、极性拒绝、header 解析与 512 宽图计数；真实 `cross-section/raw/013_Neg_2_M1.raw`（256×256，145 周期）复跑 I⁻ XZ 848,304 counts（6.4 s；2026-12-21 复核更正：此处原记 848,028 有误，新旧参考脚本逐离子计数一致），真实正极 `Examples/009_...raw` 被明确拒绝。聚焦测试 27 passed（含既有 cross-section 套件），ruff 通过。
- **报告导出快照减负**：`server/app.py` 新增 `_export_annotation_snapshot`，在全局锁内只深拷贝可变状态（`peaks`、`calibration`、`peak_list`），共享只读的校准谱轴/强度数组（`InteractiveAnnotation` 的 numpy 数组从不原地修改，新标注整体替换旧对象）；`edits.audit` 不再对 `to_dict()` 的新鲜结果重复 deepcopy。新增 `tests/test_server/test_report_snapshot.py::test_report_snapshot_shares_read_only_spectrum_arrays`；600k bin + 300 peak 合成基准中位 6.26 ms → 2.71 ms；报告快照/进度/峰编辑/校准恢复 41 项通过，ruff 通过。
- **科学门禁与 CI 分层**：新增 `scripts/scientific_gate.py`——先核对 11 项本地真实资产（缺失 exit 2），再运行 `pytest -m slow`（当前 36 项 RAW/ASC/DAT/事件窗口对照），任何 slow 测试跳过或失败默认非零退出（`--allow-skipped` 仅用于记录在案的环境跳过，另有 `--collect-only`、`--output-dir`、`--repo-root`），日志与 `summary.json` 写入新的 `.validation/scientific_gate_<UTC>/`。`quality.ps1 -SkipSlow` 现在打印明确警告（真实数据 slow 对照被排除，CI 绿不等于科学口径验证）；`.github/workflows/ci.yml` 增加 `workflow_dispatch` 触发、仅在带 `tof-sims-data` 标签的自托管 Windows runner 上运行的 `scientific` 作业，托管 CI 仍保持 `-SkipSlow`。README、CONTRIBUTING、scripts/README 同步说明；新增 `tests/test_metadata/test_scientific_gate.py` 7 项（缺资产、跳过违规、允许跳过、计数解析）。**本机原生窗口（`QT_QPA_PLATFORM=windows`）实跑 36 passed / 0 skipped，126.38 s**（新增 008 逐质量对照后复跑；此前 35 项时为 35 passed / 128.24 s）；离屏平台 34 passed / 1 skipped（GL 测试按既有约定跳过，门禁如实判失败）。另：`.logs/tof_sims_studio_startup.log` 旧记录（含 `TOF-DR-v5-final` 旧解释器路径）归档到 `.logs/archive/tof_sims_studio_startup_before_20261215.log`；只读盘点确认 `Examples/analysis_003_Pos_1_#20260609/`（19 MB 既有结果包）与 `Examples/20261010/`（8 个 2026-10-08/09 RAW + 2 个 pk，452 MB）为既有资产，按用户数据规则保留原位、未移动或删除。
- **008 逐质量深度对照**：新增 slow 测试 `tests/test_pipeline/test_depth_profile.py::TestSummarizeDepthWindows::test_real_008_mass_window_depth_columns_match_tofdr_exactly`。TOF-DR `~pb1.txt` 的 `69`/`27` 列分别是 ASC 通道 `190846..191015` / `126470..126681` 的精确求和；ASC 通道显示质量等于 header 校准在 `channel × Time Per Channel (pSec)` 处的质量，RAW 事件 tick 为皮秒，因此精确闭区间质量窗为 `[mass(lo*tpc), mass((hi+1)*tpc - 1)]`（直接使用 ASC 打印的 7 位小数质量会略窄并丢失边界事件）。`summarize_depth_windows` 对全部 410 周期的 `69`（22,026,612 counts）与 `27`（1,210,845 counts）逐周期零差异；`docs/phi_raw_format_forensics.md` 记录该窗口规则与测试。单测 5.71 s 通过。
- **多样品深度对比视图（Web）**：`pipeline/cross_section.py` 新增 `TrackedIon`/`CROSS_SECTION_TRACKED_IONS`/`build_depth_ion_profiles`（全图逐周期、status-33 wrap、含端点 tick 窗口、负极性自校准），新增 `pipeline/sample_comparison.py`（`compare_depth_samples`/`comparison_csv`，发布原始计数、按样品-离子总量归一化分数、逐样品校准证据与警告；仅按原始周期序号对齐）。`server/comparison_api.py` 提供 context / 可取消 job / latest（`result_id` 防过期）/ export.csv（模块级 pydantic 模型）。Web 新增第 8 个「对比」视图（`web/js/views/compare.js`，无数据集也可进入；目录扫描、多选路径、10 个目标离子、曲线+汇总表+警告+方法证据+CSV 导出、中英双注册；`api.js`/`main.js`/`i18n.js`/`job-feedback.js`/`app.css` 同步）。更新 README/PROJECT_INDEX/WORKFLOW 与 shell/响应式 E2E 断言（8 标签；320px 英文导航在 ≤520px 收窄 padding/图标/字号以容纳 8 标签）。测试：`tests/test_pipeline/test_sample_comparison.py` 5 项（含与 `cross-section/phi_cross_section_reference.py` 的 IONS 表一致性）、`tests/test_server/test_comparison_api.py` 3 项、`tests/web_unit/compare-view.test.mjs` 2 项。Web 单测 645/645；本机隔离服务 `shell,responsive` E2E 47 passed / 0 failed。真实 `cross-section/raw/` 目录扫描 7 个 RAW，M1/T2 两样品浏览器端到端：表格 2 行、PO₂ 分数双曲线、CSV 994 行（含表头）、无页面异常；PO₂ 与厂商 `P+O2` 逐周期相关 r=0.9987（M1，145 周期）/ 0.9981（T2，186 周期），绝对计数因窗口/区域定义不同而不同（不作绝对一致声明）。
- **Qt MainWindow 第一批拆分**：把插件健康探测/Platform 视图处理提取为 `ui/platform_handlers.py`（`PlatformHandlersMixin`，4 个方法，约 86 行），把会话状态与最近文件持久化提取为 `ui/session_state_handlers.py`（`SessionStateMixin`，6 个方法，约 101 行）；`MainWindow` 由 6,756 行降至 6,568 行，行为与调用点不变。`tests/test_ui/conftest.py` 与 `test_main_window.py` 的 QSettings 隔离补丁改指 `session_state_handlers.QSettings`。验证：`test_session_persistence.py` + `test_main_window.py` + `tests/test_plugins` 102 passed；`test_full_audit_workflows.py` + 架构/文档治理 20 passed / 22 skipped（离屏 GL 跳过）；ruff 通过。
- **本轮完整门禁（2026-12-15，原生窗口平台）**：`scripts/quality.ps1` exit 0 —— repository_guard 559 文件、compileall、ruff、前端单测 645/645、Python **3207 passed / 7 skipped / 52 warnings**（1384.42 s；7 项跳过为 5 项可选 Torch 与 2 项 Windows 符号链接权限，无离屏 GL 跳过；日志 `.validation/quality_20261215.log`）。另有原生窗口 `scripts/scientific_gate.py` 36 passed / 0 skipped（126.38 s）；隔离服务 `shell,responsive` Web E2E 47 passed / 0 failed；真实 M1/T2 对比浏览器检查通过（CSV 994 行、无页面异常）。远端 CI：PR #8/#9/#10/#11 分支运行与合并后最新 `main` 运行（`88209f5`，run 49505165809）均 success；此前连续推送触发的中间 main 运行按并发策略取消。

## 接管审阅与门禁诚实性修复（2026-12-10）

新接手者对全工作区做了一次完整审阅（产品源码、测试、脚本与 CI、打包、文档、独立工具与只读资产）。确认属实的缺陷已修复并附聚焦测试，改动在分支 `codex/takeover-fixes-20261210`，尚未合入 `main`。

- **产品缺陷**：组合标题不跟随语言切换（标题改为分段模型，`Literal` 标记字面段，渲染时再翻译）；i18n 反向表不再把 48 个歧义中文值解析成任意英文源，且全部标题调用点改为直接传英文源；补注册两处缺失的中文键；LLM 作业改为"主池排队 + 认领后交接独立线程池"，取消即时生效且不再占用共享池（保留"排队中被取消则绝不调用模型"的既有保证）；报告路径在非主线程时不再 import Qt；Qt 三处重复的 √m 校准实现改为调用 `core.annotation.calibration.apply_sqrt_mass_model`；删除无引用的 `SpectrumPanel.clear_window_bounds`。
- **门禁与脚本**：`quality.ps1` 在用户未设置时默认 `NUMBA_DISABLE_JIT=1`（本机不设会在收集阶段直接失败）；ruff 与 compileall 范围扩到两个此前被排除的受跟踪 Python 文件（`cross-section/phi_cross_section_reference.py` 的 5 处 E702 已修，`RAWHeaderViewer/raw_header_cli.py` 通过）；`smoke_gui.py` 不再把从未执行的步骤改写为 ok，`skipped (not reached)` 分支恢复有效。
- **测试**：新增 i18n 注册强制测试（全产品 `_tr`/`translate` 的字面量必须双注册，已据此补上文件对话框过滤器）；4 个测试的 `Examples/` 路径改为与当前工作目录无关（原先从其他目录运行会静默跳过真实数据测试）；`test_full_audit_imzml.py` 改为按路径加载夹具助手，不再依赖 `tests` 可导入。
- **文档与打包**：ARCHITECTURE 的视图顺序（Peaks 为 Ctrl+2）与顶栏命令名（Open/Analyze）按代码改正；HANDOVER 三处已失效的证据指针改为如实描述；scripts/README 补 6 个 `web_e2e` 内部模块；PROJECT_INDEX 补 `tof_sims_studio/resources/`；`pyproject.toml` 声明此前只靠 napari 传递依赖的 `scikit-image`。
- **独立工具**：`RAWHeaderViewer` 的 header 解析与产品读取器对齐（`=` 优先于 `:`、跳过 `[` 段落行），在 `009` 与 `001` 两份真实 RAW 上字段字典与产品完全一致（367 项），并修掉拖拽带空格路径失效的问题。
- **CI 的 Web E2E 覆盖**：`ci.yml` 现在显式传入 12 组案例（shell、edge、surface、depth、report、calibration、responsive、interactions、spectral_tools、subspectra、multivariate、session_integrity），不再依赖默认 6 组；重试步骤保留两次证据，且目标目录已存在时改用带时间戳的名字，`Move-Item` 失败不再静默覆盖。仍排除：formats（需要预生成的 `--format-dir`）、curation（含在共享 runner 上偶发失败的峰编辑用例）、llm\* 与 candidate_review（需要受控或真实模型服务）。
- **陈旧构建产物**：本地 `build/`（199 个文件、0 个受跟踪、`.gitignore` 覆盖）缺少 ion_report、cube_render、figure_captions 与两个 API 模块，从中构建会打出缺功能的 wheel；已删除，重新构建即可再生。
- **本轮验证**：离屏全量（`NUMBA_DISABLE_JIT=1`、`QT_QPA_PLATFORM=offscreen`、`-m "not slow"`）**3102 passed / 54 skipped / 35 deselected**，exit 0，797.66 秒；ruff（含新增的两个文件）、compileall、前端 **643/643**、归属守卫 544 文件、元数据与文档治理 211 项均通过；Web E2E 用上述 12 组案例在本机跑出 **127 passed / 0 failed**（原默认 6 组为 61 项）。原生窗口 GL 证据本轮未重跑，CI 上的实际结果以 GitHub 运行记录为准。
- **确认属实但本轮未改**：CI 以 `-SkipSlow` 运行且 `Examples/` 不在 Git，真实数据与厂商对照在 CI 上全部跳过，"CI 绿"不等于科学口径被验证；`cross-section/phi_cross_section_reference.py` 不检查极性且使用 8 位坐标掩码（方法参考文件，改动会改变参考本身）；`Examples/` 内出现生成的结果包与 2026-10 的新文件；`.logs/tof_sims_studio_startup.log` 仍记录旧解释器路径；报告提交时在全局锁内 deepcopy 标注（实测典型约 5 ms，最坏约 120 ms，仅在有手动峰编辑或手动校准时触发）。这些需要改变门禁范围、参考方法或用户数据处置，未在本轮处理。

## 全项目审阅与仓库整理（2026-11-28）

本轮审阅和整理版本管理、本机文件归属与现行文档，并在最后调整了 CI 的证据上传步骤；不修改产品源码、测试或科学口径。起点是 `origin/main` 的 `b9eb74a`（本地 `main` 与之一致；已跟踪 544 个文件，最大对象为主窗口模块约 302 KB，均在归属守卫边界内；工作区仅两项未跟踪）。

- **补记 10 月 10–14 日合入内容**：一键目标离子报告（`287e1b5`）、3D 渲染调参（`aeb295c`）、防抖竞态修复（`8d565f3`）与量子阱/基体/掺杂三个预设（`e41d825`、`508d413`、`1ae4865`）由本地主题分支快进合并直接进入 `main`，未经 PR；期间只更新了 HANDOVER。README、PROJECT_INDEX、ARCHITECTURE、WORKFLOW 本轮补齐，操作口径见 WORKFLOW「Web 目标离子一键报告与 3D 渲染调整」。
- **这些提交的远端 CI（按运行记录，非本轮重跑）**：`287e1b5` 运行 38143354942 的 Web E2E 两次尝试各败 1 项（首次 60 过 1 败，重试 36 过 1 败，含一次点击超时）；`872c9d6` 运行 38147831244 全绿；`75d8b66` 运行 38425054470 与 `508d413` 运行 38487613955 的质量门各败 1 项 pytest（其余 3025 通过、110 跳过、35 取消选择），分别是 `tests/test_ui/test_project_explorer.py::TestProjectExplorer::test_refresh_button_reloads_files_and_preserves_selection`（刷新后未见新增文件）和 `tests/test_ui/test_dataset_switch_lifecycle.py::test_failed_stream_finishes_waiting_and_keeps_explicit_partial_source[io_error-zh_CN]`（合成 worker 五秒内未完成）；`8d565f3` 运行 38428712155 与主干末提交 `b9eb74a` 运行 38494655591 全绿；另外三次运行在后继提交推送后被并发策略取消。主干末提交为绿，但上述两项 Qt 界面测试在共享 runner 上有时序敏感性，质量门步骤没有重试，已列入「科学与技术风险」。
- **未跟踪文件归位**：仓库根目录的 `validation_reports_20261111/` 是旧 `.validation/` 的导出快照（文件时间均为 2026-11-11；22 个批次目录和 53 个根目录文件，共 477 个文件、18,701,589 字节），仓库内没有脚本生成或引用它。整体移入 `.validation/archive/validation_reports_20261111/`，移动前后逐文件 SHA-256 清单一致（清单在 `.validation/audit_20261128/`）。`.zcodeignore` 是 ZCode 从 `.gitignore` 自动同步的派生文件，也不在归属守卫的根文件白名单内，已加入 `.gitignore`。
- **历史证据现状**：下文各节引用的 9–10 月 `.validation/<批次>/` 证据路径在本机已不在原位，整理前 `.validation/` 只余一个分析批次目录。上条快照保存了 22 个批次目录（名称最晚为 10 月 10 日）及录屏、审计截图等根目录文件，查阅时先按原相对路径到快照内查找，未必每条都有；10 月 11 日之后的四个验收/扫参批次在本机 `.validation/` 及其归档中均未找到，对应记录目前无法在本机复核。快照不是 `.validation/` 的完整副本。
- **旧历史引用与实际不符**：README、CONTRIBUTING、HANDOVER、MAINTENANCE、PROJECT_INDEX 写明旧历史以本地分支 `codex/local-main-before-github` 和 `codex/repository-maintenance` 保留，本机已无这两个引用，reflog 也没有删除记录。两者指向的提交 `d0543e3`、`156ca38` 仍在对象库，并由本地标签 `baseline/2026-10-02` 可达，不会被回收。五份文档改为以该标签为准；本轮没有重建分支，也没有改写、推送或删除任何历史对象。下文 10 月 2 日两节中的分支名是当时的记录，保持原文。
- **其他文档漂移**：PROJECT_INDEX 源码树补入 43 个已跟踪代码文件（其中 24 个此前在全文任何位置都未出现），现与 201 个产品代码文件逐一对应、无多余条目；「已知未修」中关于 `cross-section/` 二进制仍被跟踪的一条自 2026-10-02 起已不成立，已改写，MainWindow 行数按当前文件更新；HANDOVER §8.6 中“原型脚本仍在”等表述按证据现状修正。
- **本机验证**：`scripts/quality.ps1` 完整门禁（原生窗口平台，`NUMBA_DISABLE_JIT=1`）exit **0**：归属守卫 544 文件、compileall、Ruff、前端 **643/643**，Python **3164 passed / 7 skipped / 52 warnings**（827.00 秒；日志在 `.validation/audit_20261128/`）。跳过数量与此前记录相同，本轮未逐项核对原因。警告摘要中 12 项是 Windows 上创建符号链接/目录链接的测试里子进程读取线程的 `UnicodeDecodeError`（子进程输出为系统代码页编码），另有 umap 的 `n_jobs` 提示 1 项和立方体渲染器在全 NaN 深度图上调用 `np.nanmedian` 的 1 项（下一行已有回退）；这些均未造成失败，本轮未处理，其余警告未逐项归类。门禁期间没有改动文件；门禁后只补写了本条、两处文档数字和下一条，这些补写另经文档治理测试与归属守卫复核（结果记在提交说明）。文档与忽略规则定稿后另在本机运行 `scripts/test_web.ps1 -StartServer`：前端 643/643，Web E2E **61 passed / 0 failed**，exit 0。未在本机运行 wheel 检查和 CLI 样品冒烟：没有产品行为改变，wheel 构建与隔离安装校验由下一条的远端运行覆盖。
- **远端 CI 与证据上传（PR #3）**：主题分支 `codex/repo-audit-20261128`。提交 `3de6482` 的运行 46126161358 先后执行两次，repository 作业、质量门（离屏 pytest **3026 passed / 110 skipped / 35 deselected**）、wheel 构建与隔离安装校验均通过。Web E2E 在两次执行中共尝试四次，只有最后一次通过：首次执行的第一次尝试 35 过 2 败（深度半宽用例，以及峰编辑保留用例的一次点击超时），其重试 36 过 1 败，仍是深度半宽用例，倾倒信息为提交的 `70.00` [69.95, 70.05] 曲线未进入 store，与 2026-10-09 一节记录的 runner 竞态表现相同，机制仍未定位；重跑后的首次尝试再次失败，其后的重试 **61 passed / 0 failed**。两次执行的作业结论都是 failure，重跑那次唯一的失败步骤是「Upload Web evidence」：`Artifact storage quota has been hit`。账户内留有 10 月 9–14 日的 20 个证据包（共 1,133 MiB，默认保留 90 天，均未过期），最早要到 2027 年 1 月才自动过期。据此把该上传步骤改为 `continue-on-error: true` 并设 `retention-days: 14`；E2E 步骤不变，仍是硬门禁。旧证据包没有删除，是否清理由仓库所有者决定；配额恢复之前新证据包仍会上传失败，只是不再让作业判红——作业和该步骤显示为成功，失败注解留在日志和运行页上——GitHub 上目前没有 10 月 14 日之后的 E2E 证据包。含该改动的提交 `d9ccad9` 的运行 46129586233 结论为 success：质量门、wheel 校验通过，Web E2E 首次尝试失败后重试 **61 passed / 0 failed**，证据上传仍因配额失败。PR #3 已合入 `main`（合并提交 `876d88a`）。主干 `876d88a` 的运行 46131361746 首次执行结论为 failure：质量门（离屏 pytest 3026 passed / 110 skipped / 35 deselected）与 wheel 校验通过，Web E2E 两次尝试各败 1 项——峰编辑保留用例一次等待 300 秒超时（60 过 1 败），重试败在深度半宽用例（36 过 1 败，倾倒时 store 曲线为空）。失败的是上述两个 runner 偶发用例，与本次合入的文档、忽略规则和上传步骤无关（同一棵树在本机 61/61 通过）。已对该作业重跑一次；本条提交时重跑尚未结束，结论以 GitHub 运行记录为准。

## CI 离屏质量门修复（2026-10-09）

首次上传后的两次 CI 运行均以取消告终：第一次运行被第二次推送的并发策略取消；第二次运行（37018923730）的质量门步骤在 pytest 进度约 79% 后静默无输出，从 14:22 挂到 20:20 触及 GitHub 六小时作业上限。本轮在本机以与 CI 相同的离屏条件完整复现并修复；修复后的实际远端 CI 结果见本节末尾，不以本地通过冒称远端通过。

- **根因定位**：本机离屏复现（`QT_QPA_PLATFORM=offscreen`、`-m "not slow"`、同提交代码）得到 43 failed / 194 errors，失败块位置与 CI 日志一致。离屏平台无法创建 OpenGL 上下文，`NapariCanvas` 的 `QtViewer` 构造在 vispy 查询 `GL_MAX_TEXTURE_SIZE` 时抛 GLError。两个产品缺陷放大了该失败：构造失败的半初始化 QtViewer 遗留为顶层控件，napari `closeEvent` 访问未赋值的 `self.canvas` 抛 `AttributeError`（194 个 teardown 错误中的 136 个为该签名，其余 34 个来自下一条）；`NapariCanvas.close()` 假定 `_qt_viewer` 属性必然存在。
- **产品修复**：`ui/napari_canvas.py` 在构造起始即置 `_qt_viewer=None`；`QtViewer` 构造失败时，先把仍缺 `canvas` 属性的孤儿 viewer 重新挂到当前（永不显示的）canvas 名下并 `deleteLater`，再原样重抛异常；`close()` 在 viewer 未建成时跳过 viewer 资源清理仍可安全关闭。新增 `tests/test_ui/test_napari_failure_cleanup.py` 两项聚焦测试以模拟失败锁定上述两条清理行为，离屏与原生窗口两种模式均通过。
- **GL 证据边界**：断言 napari 渲染结果的 43 项测试（`test_napari_canvas.py` 整模块，及 full-audit 工作流、integration、image-bin-info、volume-context 四文件中的 26 项）在 `QT_QPA_PLATFORM=offscreen` 时自动跳过，与既有“离屏不能作为 GPU 证据”的约定一致（同文件此前已有体内跳过先例）；原生窗口会话全部照常运行，跳过未发生。仅触发降级路径、不断言渲染结果的测试不加跳过，继续在离屏下验证无 viewer 降级行为。
- **CI 防护与挂死定位**：CI 的 test 作业增加 `timeout-minutes: 90`（repository 作业 10），质量门步骤另有 25 分钟上限（runner 实测健康跑到 81% 仅需 6 分钟，全量约 10 分钟）。`tests/conftest.py` 新增可选挂起看门狗（`TOF_SIMS_TEST_HANG_DUMP_SECONDS`）：逐测试把 node id 写入 `.validation/test_hang_dump.log`（pytest 捕获之外的普通文件）并布防一次性全线程 faulthandler 倾倒；本机以 3 秒挂起合成测试验证，CI 结束时输出尾部并随证据工件上传。注意 pytest 9 在 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` 下不注册 `--faulthandler-timeout`（连 `-p` 也不行），且命令行 `-q` 会抵消注入的 `-v`，因此采用 conftest 文件方案。
- **挂死根因（第二次运行精确定位）**：看门狗倾倒显示 `test_main_window.py::test_compound_id_handler_forwards_matches` 在产品代码 `ui/spectral_tools_handlers.py:269` 的 `QMessageBox.information`（参考库不可用分支的模态对话框）中永久等待。该测试此前隐式依赖本机存在厂商参考库（有库时走匹配分支不弹框）；runner 无厂商库即落入模态等待。已改为封闭化测试：同时固定 `reference_library_summary` 为可用、伪造 `compound_id_matches` 返回哨兵匹配，断言匹配确实被转发——此前断言 `()== ()` 实为空转，新版本更强。产品代码不变：交互 GUI 在该分支弹模态提示属正常行为，同文件的既有不可用分支测试本就补丁了 QMessageBox。
- **两个隐藏失败（离屏全量本地绿、仅 runner 环境差异）**：① `test_tofdr_learning_assets_are_parsed_as_metadata_not_inference` 断言厂商 Learning 资产解析 ≥700 条，runner 无厂商库解析为 0——已按项目惯例加 `learning_asset_summary()["status"] == "missing"` 跳过守卫（本机模拟无厂商环境复现并验证跳过、有库时全断言通过）。② `test_figure_scope.py::test_scope_and_completed_multivariate_results_reach_actual_reports[pdf]` 依赖 `import fitz`（PyMuPDF），该包从未在任何依赖声明中，本机 venv 恰好装有故本地通过——已在 `pyproject.toml` dev extra 声明 `pymupdf>=1.24`（starlette/threadpoolctl 等测试导入均为 fastapi/scikit-learn 传递依赖，核实无需声明）。
- **本地验证**：修复前离屏全量为 43 failed / 3050 passed / 194 errors；首批修复后同参数离屏全量 **3052 passed / 54 skipped / 0 failed / 0 errors**（867.46 秒，跳过数=43 项 GL 门禁+11 项原有，新增 2 项聚焦测试计入通过）。第二批（挂死+隐藏失败）修复后焦点回归：figure_scope+peak_annotation 41 通过、test_main_window 离屏 79 通过（原挂死测试正常完成）；无厂商库模拟（一次性 pytest 插件将 repo 与 C:\TOF-DR 候选路径改指不存在位置）下 learning 测试按守卫跳过、compound_id 测试通过，有厂商库时两者全断言通过。完整原生窗口 `scripts/quality.ps1` 首批后 exit **0**（归属守卫 530 文件、compileall、Ruff、前端 **639/639**、Python **3134 passed / 7 skipped / 51 warnings**，1279.02 秒）；第二批后完整门禁结果见下。跳过项仍为 5 项可选 Torch、2 项 Windows 符号链接权限。本轮产品代码仅改 `ui/napari_canvas.py`（无 GL 环境降级路径），其余为测试、CI 配置与 dev 依赖声明；未改动 RAW 解析、校准或科学管线。
- **Web E2E 在 runner 上的首轮结果**：质量门通过后 E2E 首次真正在 runner 执行，26 项中 23 过 3 败；整 job 重跑后 37 项中 36 过 1 败——surface 打开按钮点击与 calibration 恢复按钮两处为偶发（重跑通过，符合交接文档已知的 Playwright 点击偶发超时类别）。`depth: accepted quick depth half-width...` 两次运行均失败，为确定性竞态：`submitQuickWindow` 先按窗口边界等待、再按标签立即读取 store，而 `quickLabel()` 的标签取自当时 annotation 状态（未完成时用数字回退），慢机器上两读之间状态仍在变化。已把"立即读取"改为"按所提交标签等待出现"（超时则倾倒 store 现状作为诊断），本机 depth 案例重跑 **26/26** 通过；`run.mjs` 另保留 `TOF_WEB_CPU_THROTTLE` 环境变量门控的 CDP CPU 节流钩子供本地复现慢机时序（默认关闭，本机 6 倍节流下 depth 全过）。
- **calibration 恢复按钮偶发（3 次运行 2 败）**：失败日志显示 `[data-cal-reset]` 解析成功→不稳定→从 DOM 脱离。根因是对话框的过期保护：`calibration-dialog.js` 订阅 `store.on('dataset')`，datasetRevision 变化即自动 `close()`；Apply 后的重新标注发布在慢机上晚于测试重开对话框，合法的迟到发布把对话框关掉，按钮在点击中途被移除。产品行为是刻意的（过期对话框不应继续操作），测试侧改为有界重开重试（5 次上限，每次都点真实启用的按钮），断言不变；本机正常速度与 8 倍 CPU 节流下 calibration 案例 **9/9** 通过。
- **远端结果（按提交记录）**：`bdeab03`（离屏修复）→ 运行 37876101291：repository 通过，质量门在 81% 挂死，90 分钟超时防护生效取消（未再烧 6 小时）。`8ee1f58`/`a163378`（诊断）→ 37884112724 快速失败：`--faulthandler-timeout` 在禁插件自动加载下不被 pytest 9 注册（`-p` 亦无效），命令行 `-q` 同时会抵消注入的 `-v`，遂改为 conftest 文件方案。`6bb1962`（挂起看门狗）→ 37885669481：倾倒精确定位 `test_compound_id_handler_forwards_matches` 卡在 `spectral_tools_handlers.py:269` 的模态 `QMessageBox.information`，并证实进度输出无 F/E——离屏修复在远端同样生效。`74fe4d4`（挂死+两个隐藏失败修复）→ 37891173548：质量门与 wheel 构建/隔离安装校验首次在远端通过，E2E 23/26（2 偶发 + depth 确定性失败）；整 job 重跑 36/37（depth 复现，偶发两项通过）。`08f7f10`（depth 标签等待加固）→ 37899744016：calibration 重试修复生效、E2E 36/37，depth 仍败但错误从 `reading 'payload'` 变为 `reading 'intensity'`（标签已等到、对象形状异常）。`d46e503`（形状倾倒守卫）→ **运行 37902201798 全绿**：repository 作业 9 秒、test 作业 20 分 41 秒，归属守卫、compileall、Ruff、前端单测、离屏全量 pytest、wheel 构建/RECORD/隔离安装三入口校验与合成夹具 Web E2E 全部通过——仓库首次远端 CI 全绿。depth 案例在 runner 上 4 次运行 3 败后于该次通过；形状异常未再复现，倾倒守卫保留，再次出现时将直接报告对象内容。
- **遗留边界**：depth 半宽案例的形状异常机制未最终定位（本机 6/8/12 倍 CPU 节流与 2 核亲和模拟均不复现），已有倾倒守卫待其再现时取证；E2E 偶发类别（surface 点击、其他 Playwright 点击超时）符合交接文档已知问题，靠重跑验证；离屏跳过的 43 项 GL 测试仅由本机原生窗口会话提供证据。
- **PR #2（合入 911c630）：E2E 竞态收敛与有界重试**。main 合入后首跑（37905498084）在 calibration 新位置失败：峰编辑表单隐藏早于保存请求到达服务器，立即读取 `/api/peaks/edit-state` 见 `audit_count 0`——改为 `waitForApi` 等待审计条件。其后形状倾倒两次捕获同一实锤：POST 携带默认半宽 `[68.75, 69.25]`（非填充的 ±0.05）且 store 曲线为空——填充因视图重挂载丢失、缓存被失效；"迟到标注重发布"理论被静默等待（`waitForQuiescentDataset`：generation 连续两次相同）加入后依旧复现而证伪，确切机制仍未知，倾倒守卫保留取证。鉴于逐签名硬修复已到边际递减且套件在 runner 上可完整全过，CI 的 E2E 步骤增加一次有界重试：首次证据移至 `.validation/web_e2e_attempt1`，两次证据都上传，连续两败仍失败；本地 `test_web.ps1` 行为不变。最终运行 37913290098：E2E 首次 36/37（偶发败、证据保留），重试 **61/61 全过**，作业全绿；PR #2 合入 main（911c630）。至此 CI 各步骤（归属守卫、compileall、Ruff、前端单测、离屏全量 pytest、wheel 构建/RECORD/隔离安装校验、Web E2E）均已各自有至少一次真实通过记录。

## GitHub 私有仓库接入（2026-10-02）

用户已明确指定 [ljhtxdyma/tof-sims-studio](https://github.com/ljhtxdyma/tof-sims-studio) 作为远端，保留其私有可见性。`origin` 指向该仓库，后续协作主线为 `origin/main`。本节取代下节整理时“仅本地、未配置远端”的状态；下节保留当时的验证与恢复记录。

首次源码上传已成功：提交 `d2369b245f5c5e02bc2961d21b2e7a347f6f64ce`，唯一父提交为仓库已有的 README 初始提交 `d875d1ce3e82fcf89717bad9ea635ea5c58105c2`；树 `0b8e7f240000880600c1b3c8357896827d2b5016` 与已验收本地快照 `156ca389fdee33dfff912385c131538e02a76b4f` 完全相同。GitHub API 已逐路径/对象核对全部 **530文件**，上传采用明确单分支、非强制快进，没有覆盖或删除远端历史。首次上传可达对象约5.72MB，最大对象295,293字节，不包含旧RAW、厂商程序或本地验证产物。

本地旧 `main` 以 `codex/local-main-before-github` 留存；旧整理分支 `codex/repository-maintenance` 与标签 `baseline/2026-10-02` 同样只在本地保留。正式本地 `main` 对齐并跟踪 `origin/main`，后续主题分支从新主线建立。这次保留旧历史、建立新的远端后续开发路径，不是删除或改写旧提交；不能把旧分支合并进新主线，也不能批量推送全部分支或标签。

首次上传后仅同步六份协作文档，产品201文件、测试、执行脚本和CI配置保持原验收字节。完整质量证据仍为下节的 **3132 Python通过／7跳过、639前端通过**，不冒称此轮重新运行完整质量。文档更新另执行工程文档检查和索引守卫；最终推送、远端树、跟踪关系和干净状态的收据在本机`.validation/github_publication_20261002/`，这些证据不上传GitHub。

首次上传已触发 [GitHub Actions CI](https://github.com/ljhtxdyma/tof-sims-studio/actions)，首次读取的运行 `37018424519` 状态为 `in_progress`，尚未证明远程CI通过。后续文档提交会触发对应的新运行；应按提交SHA查看实际结果，不能把源码上传成功、工作流存在或本地测试通过当作远端CI通过。真实数据、运行环境和本地证据仍需单独恢复，私有托管不新增开源许可证。

## 文件归属与 Git 管理（2026-10-02，本地开发基线）

本轮只整理版本管理、维护工具与文档，不修改正式产品或运行中的8765会话。先完整枚举工作区，再按已有归属保留路径，避免搬动样品、厂商资产或历史验收目录。证据目录为`.validation/repository_management_20261002/`。

- 全量元数据清点记录144,579个条目：116,930文件、27,638目录、11个不跟随的链接，扫描错误0、未分类0；这不是所有二进制/第三方文件的内容审阅。仅519份维护文件读取内容计算哈希。
- 当前Git原先跟踪403文件，其中`cross-section/`67文件约3.27GB；已仅从索引移除64份RAW、工具与报告资产，保留三份方法/参考文本。64个磁盘文件路径、大小、修改时间和SHA256前后相同，记录在`local_assets_manifest.json`。`Examples/`和厂商资料未移动或改写。
- 旧提交和所有引用保存为`history_before.bundle`并通过`git bundle verify`；519份维护文件另存ZIP和哈希清单、原暂存索引及二进制兼容patch。15份因工作区换行等原因与Git存储字节不同的本地资产另存`asset_original_bytes.zip`，逐项哈希核对通过。副本都在本机同盘，不是异地灾备；历史大对象未改写，完整历史仍约1.56GiB。
- 新增`.gitattributes`、`.editorconfig`，收紧本地资产忽略边界；`repository_guard.py`检查实际暂存内容的归属、大小、可移植路径及明确凭据特征，接入质量脚本和CI前置步骤。有限凭据规则不等于完整秘密审计。
- 完善Git主题分支、精准暂存、审阅、回滚、独立数据备份与交接文档，以及PR/Issue模板。维护树共530文件（其中201产品文件）；当前基线分支为`codex/repository-maintenance`，本地标记为`baseline/2026-10-02`，原`main`保留在`d0543e37d46834f8e417b0a910a364a31c3ae097`。这份基线包含此前积累的已验收产品改进以及本轮管理配置；后续从此基线开主题分支。无远端配置或推送，没有擅自选择开源许可证。

完整 `scripts/quality.ps1` exit **0**：归属守卫、compileall、Ruff、前端 **639/639**，Python **3132 passed / 7 skipped / 53 warnings**，1247.19秒。原生Windows Qt **616/616**为Python子集，不另行累加；跳过项为5项可选Torch缺失及2项Windows符号链接权限，不包含图形渲染跳过。本轮未修改产品、测试科学口径或原有断言；此前目录刷新超时项本次通过不等于历史根因已修复。

隔离暂存树检出`checkout_validation/`通过 **211项工程检查**、三个命令行帮助入口与两次完整归属检查；重新入库的树与导出树完全一致，201产品文件来源正确，未借用原目录产品模块。该证据对应提交前暂存树；最终提交的实际共享克隆另记在`final_clone_validation/`及`acceptance_summary.json`，以收据中的commit/tree及退出码为准。本地共享克隆复用原库对象，不是独立历史备份。

质量开始后仅更新交接/验收文档、分支保护说明，并移除两份编辑配置及一份既有文档的文件末尾多余空行；产品、测试与执行脚本字节未变。最终内容差异记录在`source_quality_review.json`，文档另做聚焦检查。交接文档开头重复的多轮动态记录改为指向本状态文件；旧证据保留。合成临时仓库实测`git switch --no-overwrite-ignore`会拒绝覆盖改动后的忽略RAW，原分支和数据字节保持不变；没有在真实样品目录试切旧分支。

Python依赖的本机版本仅记录在`environment.json`，不是已经验证的全新环境锁；隔离检出复用现有依赖。新克隆不会包含被忽略的RAW、厂商资料和本地证据，真实样品检查需要单独恢复这些资产。本轮质量中的现有真实样品回归已执行，但未重跑前轮八RAW浏览器矩阵、发布包或在线LLM，也不宣称远程CI已经执行。

## 会话一致性与恢复复核（2026-10-02，验收与正式运行恢复完成）

本轮针对上一轮恢复时的状态疑点开展独立复现，并从研究人员的实际操作检查跨页面换样、失败重试、键盘焦点及任务提示。修复、最终完整质量、浏览器、八份RAW及安装包核对均已通过；用户已手动重启正式8765后台，新PID140820及新会话接口响应正常，008 Al成像已通过实际界面恢复，重启前后科学快照对照通过。下列为本轮新验证结果，不累计前轮或中间运行。证据根目录为 `.validation/session_integrity_20261002/`。

- **一致的会话快照**：`GET /api/session`同时提供服务实例身份、数据版本、元数据、谱和峰表。计算谱图时不新增长时间持有的写锁，返回前再确认来源和对象未变化；遇到并发替换明确拒绝混合快照。API响应和前端请求禁用缓存，包含错误和SSE响应。
- **启动与提交**：启动、重连、重新聚焦和历史页面恢复只读同步；只有本页明确打开成功、且其身份仍与快照一致，才允许自动分析未标注RAW。标注与报告提交携带服务、版本、源路径和峰编辑revision，后端在同一锁内检查后才预留任务。旧客户端省略这些字段的兼容路径保留，不声称所有旧API都已强制绑定身份。
- **保留与失效**：同一有效会话保留选峰、ROI、缩放及完成的派生结果；另一页面换样、校准或峰编辑后再聚焦，会同步当前状态并清除过期结果。忙碌时延后同步。晚到快照或网络错误不能把刚保存的峰编辑显示回旧版本，而会补发只读同步。服务空会话恢复导入入口，不再残留旧结果可查看的成功横幅；打开结果已过期时保留冲突警告，撤下矛盾的成功提示。
- **恢复交互**：二维图取消／重试移交其自身键盘焦点，旧按钮回调不能抢焦点；深度初始摘要失败／取消有页内原因和防重复提交的重试；三维取消后可重试当前窗口，显卡错误仍复用有效体数据和参数。中英切换保留错误状态，成功或换样清除过期错误。操作细节见 `WORKFLOW.md` 首节。

终版完整浏览器 `browser_feedback_accepted` **141/141**、15类流程，未捕获页面异常0；新增专项包括受信双页焦点、会话清空／冲突、延迟／失败响应及三视图恢复。焦点是在关闭Playwright焦点仿真后产生的真实浏览器事件，不等同于操作系统窗口验收；persisted pageshow和故障场景明确注入，不声称复现浏览器实际BFCache或显卡硬件故障。83条失败请求为74条SSE取消、8条其他取消和1条明确断线注入。trace中的26条HTTP错误均对应注入、拒绝或结果缺失预期；不能称零网络／HTTP错误。浏览器和RAW服务的连接reset诊断分别20/21条，具体socket原因未证实，原日志保留。

终版 `samples_feedback_final` **60/60**：八份指定正负极、表面／深度RAW，包含512²和53/109/132/84周期；复测打开与标注、离子/TIC/RGB、独立ROI计数、QC及实际HTML报告，深度样品另验全周期曲线滚轮缩放和三维参数引起的实际像素变化。八个输入SHA256不变，独立服务shutdown200、exit0并已停止。Al2O3仍使用未指认实测27.0506388峰，不强认Al。本轮未重新逐页目视静态PDF/PPTX、重做动画验收或运行在线LLM，不代表约2000份RAW全覆盖。

八份实际HTML报告的 **167个图片元素／163个唯一图片URL**均完成解码，尺寸非零，保存HTML的哈希核对通过；报告页异常和图片HTTP／请求失败均为0。pet512报告为`completed_with_warnings`：PCA与K-Means因64,000,000谱值上限明确跳过，另外七份报告为`completed`，不声称八份样品全部运行了每个算法。RAW工作流的66条失败请求均为SSE取消，HTTP错误0，不能把取消记录隐藏。

root实际逐张查看终版 **14张**指定截图（专项10张及完整矩阵4张），覆盖空会话、冲突、三视图失败／取消／重试完成、ROI保留、320英文导航、390英文阶段和显卡错误。此前7张截图发现旧成功横幅残留并推动修复，保留为历史，不计入终版14张。详见 `visual_review.md`。

最终完整 `quality_feedback_accepted` exit **0**：compileall、Ruff、前端 **639/639**，Python **3090 passed / 7 skipped / 53 warnings**，1264.64秒。原生Windows Qt **616/616**是Python子集，不另行累加；7项跳过为5项可选Torch缺失和2项Windows符号链接权限，不含图形渲染跳过。Shell58、后端聚焦156及视图聚焦203均与总数重叠。质量开始、结束及安装包的497维护文件一致。

第一次完整 `quality_delivery` 为Python1失败／3089通过：Qt刷新后在原有3秒期限内未列出新增文件，但选择恢复和Open状态断言已通过；原生独立单项及模块分别1/1、4/4通过。最终完整运行中，该项约0.312秒通过，新模型约0.203秒列出两文件并发布目录完成信号。没有修改产品、断言或期限；只为该节点加入有界只读事件记录。首次失败原因仍未确定，观察器也可能影响时序，不能由复跑通过推断原根因已修复。详见 `project_explorer_failure/READ_ONLY_DIAGNOSIS.md`，失败日志原样保留。

`source_feedback_frozen.json`冻结 **497维护文件**，相较本轮基线新增2、修改18、删除0；维护文档单独更新。`wheel_feedback_delivery` **201产品文件**与源码、归档及独立安装目标逐字节相同，metadata/RECORD、现有环境依赖检查及三个隔离帮助入口通过。wheel SHA256 `e20ed067ff983e04ff7aba8589cac553e3e3e4b02d4671ba0a13865808e40ee3`。沿用现有依赖，不称全新机器验证。失败历史、早期wheel和修复前结果保留在 `verification_history.md`。

重启前正式后台为 **PID179120**、008样品410cycle、198峰、总计数55,243,988、audit0，见 `runtime_before_activation.json`及`runtime_before_restart.json`。用户确认重启后，新 **PID140820** 的应用身份和源码目录正确；首次`/api/session`为generation0空会话，`Cache-Control: no-store`生效。旧浏览器绑定因错误页协议被安全策略拒绝，由用户重新打开正常HTTP页面解决，没有绕行。随后通过可见最近文件入口打开008、完成自动分析、勾选Al 26.9814 m/z并进入成像页，实际显示 **256² / 410cycle / 1,073,241counts / max33**，当前停留中文inferno成像页，完成提示已收起。

`runtime_activation_diff.json`逐字段对照通过：变化仅为PID、新增服务session_id及两处随机编辑revision；两处新revision彼此一致。generation、元数据、198峰、校准、总计数55,243,988、audit0及RAW哈希严格相同，新原子会话与已恢复数据/峰表一致。`runtime_source_review.json`独立核对497维护文件及201产品文件仍与验收冻结一致。此快照不包含全部谱图bin或图像体素，不扩张为全部科学数组比较。root实际查看两张388×534视口JPEG，覆盖当前可见区域，完整计数标签另存AX；不冒称全页截图。恢复收据为`runtime_activation_verified.json`及`runtime_visual/`，最新机器汇总为`acceptance_summary.json`。上一轮IAB初次状态疑点的具体历史触发条件仍未证实，本轮可重复的一致性缺陷修复不等于已证明那个历史事件的唯一根因。

## 研究工作流复核（2026-10-02，验收与正式运行恢复完成）

本轮继续使用正式入口中的 008 样品，复核报告生成、显示设置保留及导出可解释性。修改、正式报告目视、完整质量、14类浏览器及八RAW验收已完成，用户已手动重启正式后台，新PID179120；008及Al二维成像已通过实际界面恢复和科学快照对照。前轮数字不作为本轮通过结果。本轮范围不代表约2000份RAW全覆盖、混合工作区全部文件逐字审阅或零缺陷保证。

- 同一有效版本保留二维单图/TIC、RGB、配色、ROI 与多变量结果，打开分析窗口后直接关闭也保留原图；换样/校准/选峰及未完成任务正确失效。ROI起点绑定源像素，按住鼠标改变窗口尺寸不偏移。保留有效提交的深度积分半宽；窄屏空态说明完整换行，批次完成与总体失败明确区分。
- 三维错误/上下文丢失后切页保留有效 CPU 体数据、参数和诊断，显式重试才创建新显卡资源；旧画布延迟事件不能改写新视图。
- 报告发布实际阶段键及可用的块/周期进度，前端双语翻译、持续已用时间和取消状态保持；阶段比例不表示剩余时间预测。
- 静态导出拒绝缺失的安全已声明图像，错误进入报告警告及完成状态，不覆盖已有导出；Methods 的 JSON 引用检查实际解析路径，拒绝指向包外的链接/目录联接。
- 深度分箱、精确事件成像和采样体图分别披露单位、质量窗与周期口径，JSON/CSV 科学数值保留；完成的 PCA/K-Means 图和表纳入报告，Methods 不声称执行 MCR。
- 报告三维静态图以 Z 向上的斜视角呈现；动画采用短轴标和固定单位说明，导出后恢复原显示设置。超长图注完整分页保留，图像页重复身份标题。目录响应不覆盖正在聚焦编辑的地址；跳转按钮禁用前保留弹窗键盘焦点。

008 正式管线生成 completed、无警告，13个实际阶段和429次进度回调；10个CSV的545704个数值单元格、12个JSON的22119个数值叶与旧006严格一致。PDF32页/PPTX41页重新渲染，本次实际查看14张变化页，59张完整PNG与前轮已目视页字节相同；31张图像页都有身份文字。三维4个GIF的144帧已通过接触表实际查看，最终报告GIF与已阅动画逐字节相同。此对照证明共同存储证据相同，不独立证明全部体素或科学准确度；静态导出采用LibreOffice和Poppler，没有Microsoft PowerPoint原生验收。

新证据根目录为 `.validation/research_workflow_20261002/`。修改前 008 报告 `_006` 的 PDF 28 页及 PPTX 29 页全部实际目视；这个基线尚不代表新源码导出的报告。重启前PID164948期间已验证008 Al灰度图切页和中英切换保留。用户确认重启后，新PID179120于北京时间16:30:29启动，应用身份与源码目录正确，201产品文件与终版冻结和wheel逐字节一致，启动后无产品修改。用户重新打开正常本地http页面后，已通过可见“打开数据”流程恢复008、完成自动分析并选择Al成像。新快照对照仅PID和两处随机revision变化，198峰、校准、总计数55,243,988、元数据及RAW哈希均相同，audit0。Al二维为410cycle、1,073,241counts、max33、256²，当前为中文/inferno成像页。默认388×534视口截图已实际查看，截图只覆盖当前可见部分，完整计数标签另存AX；全页截图工具不可用，没有冒称全页视觉证据。详见`runtime_activation_verified.json`、`runtime_activation_diff.json`及`runtime_visual/`。此前启动器审批拒绝和旧data错误页的协议阻断均由用户操作解决，未绕行。恢复初次观察出现008元数据与空后台不一致、标注失败，正常重新打开后恢复；具体旧状态来源尚未证实，记录在`runtime_restore_observation.md`，不以恢复成功冒称已复现或排除其根因。

完整 `quality_acceptance` exit **0**：compileall、Ruff、前端 **596/596**；Python **3033 passed / 7 skipped / 53 warnings**（1368.54秒）。原生Windows Qt **616/616** 是Python子集，不另行累加；7项跳过为5项可选Torch缺失、2项Windows符号链接权限，不含图形渲染跳过。质量开始后只有E2E指针观察器的注册顺序/等待期限修改，产品与Python/Node测试源码保持一致；该脚本由随后完整原生浏览器验收覆盖。

最终串行浏览器 `browser_accepted` **131/131**、14类流程、未捕获页面异常0，覆盖中英及320/390/1440宽度，保留真实15秒显卡等待期限。8张指定终版截图实际逐张查看，包含目录编辑、ROI、三维方向标签、错误诊断及窄屏阶段/空态；未将其他生成截图算作目视。故障/延迟注入均有标识。79条网络记录中70条为SSE取消、8条其他取消、1条断线故障注入，不称所有请求零错误。

八份明确真实RAW的 `samples_delivery` **60/60**，正负极、表面/深度各四份，包含512²及53/109/132/84周期。逐份完成载入/标注、实际离子图/TIC/RGB/独立ROI统计、QC和HTML报告；深度样品另测全周期曲线/普通滚轮及三维参数实际像素变化而原计数不变。8个输入前后SHA256相同，独立服务shutdown200、exit0并已停止。Al2O3采用未指认实测27.0506388峰，不强认Al。8次标注前峰表404及66次SSE取消保留，页面异常0；未重新逐页目视八份静态报告或运行在线LLM。

八份HTML报告中的 **167个图像元素**全部实际解码，按每份报告去重后合计 **163个唯一图片URL**；四份深度报告各重复一张TIC。报告页自身的图片HTTP/请求失败和页面异常均为0，不把服务级预期404或SSE取消隐藏。逐样品明细见 `final_evidence_sample_images.json`。

终版wheel **201产品文件**（161Python、40资源），源码、归档及独立安装目标逐字节一致，metadata/RECORD、现有环境pip check及三个隔离CLI帮助入口通过。SHA256 `a6071719972a9b767af0d99dc2a4d6c5e870ae40fa6ee0d9a8996b150ddd9343`。安装复用现有依赖，不称全新机器验证。495个维护文件终版冻结一致；相比本轮基线新增10、修改30、删除0。全目录清点仅登记元数据、按归属计算维护文件哈希，不读取真实语料/厂商/环境内容，也不跟随链接，不能冒称全部文件人工审阅。

各次失败、未完成运行和修复因果保存在 `verification_history.md`：旧模块引用/图形替身、画布尺寸比较、弹窗控件索引、目录聚焦竞态及无期限指针监听分别记录。旧失败不累计到最终通过数，聚焦检查与全套重叠不重复计数。独立合并审计 `final_evidence_accepted.json` 为pass，核对源码、完整质量、浏览器、八RAW及wheel；报告/动画指纹另见 `final_evidence_assets.json`。运行前快照 `runtime_before_activation.json` 为PID164948、410cycle、198峰、audit0、RAW哈希不变；新PID179120身份、恢复后的完整科学快照和Al成像均已核对通过，最新机器汇总为`acceptance_summary.json`。

## 边界与交互细节复核（2026-10-01，前轮）

本轮在前轮验收基础上继续核查正式产品的数值边界、后台终态、Qt 换样和 Web 可用性。已修复发现的问题并运行新一轮质量与真实样品验收；不表示整个混合工作区逐字审阅、约 2000 个 RAW 全覆盖或零缺陷保证。

- **子谱与失败终态**：校验和计算统一使用 float64 质量轴，避免 float32 比较舍入使同一窗口校验有两点、计算却无点；零/一点窗口在排队前明确拒绝，原轴、计数及来源不变。后台空异常原因回退类型，先发布失败终态并通知，再写安全诊断；日志设施失败不再挂住等待。
- **桌面换样**：新样品使用旧周期索引前先复位滑块；元数据导入与流式总谱分别记录状态，流式失败/零信号有明确原因和等待收尾。实际当前 AnnotationWorker 运行期间仍保留不定进度与取消，成功/失败/取消清理，旧回调不能覆盖新样品。成功审计不收起用户正在看的侧栏；项目根目录变更后清除旧选择，打开入口校验当前根目录归属。
- **宽表与窄屏**：峰表、QC、校准、系统及相关宽表在实际溢出时显示双语提示和左右按钮，Enter 可到达两侧边界，焦点在按钮禁用前移到表格区域。尺寸变化在下一帧合并更新，卸载释放观察器；隐藏提示不进入屏幕阅读描述。320/390 px 英文导航完整容纳七项，表格内容不改写科学结果。
- **三维等待与显示**：体数据准备完成和显卡画面完成分别标明，“缩放 100%”不再像任务百分比。显卡等待超过 15 秒停止检测并显示同载荷重试；删除 fence 不等于取消显卡已提交工作。错误/丢失状态的尺寸或参数变化不再排入无资源空帧而误报忙碌。错误解释采用深色遮罩压暗旧画面，普通等待保持醒目的黄条。参数保留，显式重试仍等待真实 fence，不重新读取 RAW。

### 本轮验收与运行状态

完整 `scripts/quality.ps1` exit **0**：compileall、Ruff、前端 **547/547**；Python **2931 passed / 7 skipped / 53 warnings**（1442.16 秒）。按 `tests.test_ui.` 严格分类的原生 Windows Qt **616/616**，属于 Python 总数子集；使用 `QT_QPA_PLATFORM=windows` 和本机所需 `NUMBA_DISABLE_JIT=1`。7 项跳过仍为 5 项可选 Torch 和 2 项 Windows 符号链接权限，警告原样保留。后端聚焦 **127/127**、Qt 与 worker 聚焦 **167/167**（其中 Qt154、worker13）、三维前端 **76/76**、宽表 **12/12**均为重叠证据，不累加到总数。Qt 聚焦中的 napari 替身不单独作为 OpenGL 证明。

八份明确真实 RAW 的终版 **60/60**，输入前后 SHA256 一致，独立服务正常退出；155 个报告图片元素实际解码，对应151个唯一图片URL。正负极、表面/深度各四份，包含512²与53/109/132/84周期；逐份完成载入/标注、单离子/TIC/RGB/ROI、QC、实际HTML报告，深度样品另验全部cycle曲线/普通滚轮和三维参数实际像素变化。Al2O3仍使用未指认实测27.0506388峰，不强认Al。网络日志保留，SSE释放/预期404不称零网络错误；本轮没有重新逐页目视八份静态PDF/PPTX或运行在线LLM。

最终完整浏览器串行重跑 **124/124**，覆盖14类工作流，中英及320/390/1440宽度，未捕获页面异常为零；真正保留15秒显卡等待期限，并验证重试后同载荷、原参数及无新RAW计算。显卡故障/延迟是独立测试页的明确注入，实际绘制与体数据真实，不是本机硬件故障或跨显卡验证。JS终版此前124/124；CSS终版首次 **121通过/1失败**，`GET /api/peaks`短暂socket hang up使该工作流后两项未运行，保留原记录不累加。请求距前一API约5017ms，与Uvicorn默认5s空闲连接期限吻合，但缺socket身份/服务时间戳，连接复用竞态只是有证据支持的推断；资源压力亦未确证。最终重跑保留原断言、顺序和超时，不吞错或加重试；一次成功不确定偶发连接根因。

独立视觉复核实际查看 **19个PNG**（16张JS终版、3张最后CSS），确认宽窄屏中英导航/表格/校准、三维延迟和错误可读性；没有将未看截图计入目视。完整质量期间仅 `web/css/app.css` 增加错误遮罩，Python/JS/测试与门禁开始版本相同；最后样式另由最终浏览器与截图验证，不能说质量开始/交付的485文件完全相同。最终样式开始、八RAW结束的 **485维护文件**快照相同，未删除维护文件。

最终 wheel **200产品文件**（160Python、40资源）与源码逐字节一致，metadata/RECORD和`pip check`通过，SHA256 `4822899261fdc097287fabcc2b47c56cb3e89216d109779f7d8bca5dca98f7c9`。源码外独立目标目录安装后，模块身份、全部200文件和CLI帮助均通过；复用既有环境依赖，不称全新运行环境安装验证。前两份构建保留为prefinal。

2026-10-02 用户确认退出旧 **PID154304** 后，手动打开正式Web启动器；新 **PID164948** 的应用身份和源码目录正确，已通过真实界面重新打开原008、自动分析并恢复Al二维图。完整只读快照逐字段对照仅 **PID及两处随机revision** 改变，全部元数据、198峰记录、校准、总计数55,243,988、零人工审计及RAW哈希不变。恢复后Al二维实际为 **410cycle / 1,073,241counts / max33**，1280×720实际页面截图已目视，当前停留在成像页。退出前三维为 **120抽样层 / 313,302counts / 来源cycle0–409**，实际操作伽马3后等待完成，再恢复0.45，显示参数不改变这些计数；该三维操作发生在重启前，不能与恢复后二维截图混称。自动启动命令此前被审批在执行前拒绝（`blocked by policy`，未给具体理由），未绕行或执行；阻断已由用户启动解决，保留`runtime_launcher_blocked.md`。恢复证据为`runtime_after_activation.json`、`runtime_activation_diff.json`、`runtime_activation_verified.json`及`runtime_delivery.json`。

证据根目录 `.validation/precision_refinement_20261001/`：`quality_delivery.log/xml`、`browser_final_verified/`、`samples_delivery/`、`wheel/delivery/delivery_check.json`、`visual_delivery_review.md`、`refinement_scope_review.md`及`manual_visual/`；最终汇总`acceptance_summary.json`，恢复画面`manual_visual/activated_al_008_settled.jpg`。首轮15秒探针发现错误态假忙为 **123/1**，修复后重跑；此前完整质量在约75%主动中止，日志原样保留不计通过。操作说明与组件索引已同步，前轮记录保留。

## 细节与交付可靠性复核（2026-10-01，前轮）

本轮继续复核正式产品的 Web、Qt、文件导入、显示参数、导出和长期维护边界。改进均有聚焦回归，最终完成完整质量脚本、通用浏览器及八份真实 RAW 重跑；不是零缺陷保证、商业认证或全部约 2000 份语料的准确性证明。

- **导入流程**：文件夹地址可编辑并用 Enter 跳转；当前目录名称筛选、可见/总数量、清除及两阶段 Escape 可用。目录响应不会覆盖用户正在编辑的新地址；关闭和替换窗口不会重复打开文件或抢走焦点。某个条目不可读取时，仅跳过该条目并显示可展开的名称/原因，不让整个目录失败。
- **参数和图像细节**：深度质量、半宽及溅射率严格校验，错误就地显示并保留输入、原曲线和有效参数，不静默改值或提交计算。默认 0.25 amu 与任意有效小数符合原生输入有效性。小视野标尺采用合适物理长度，色条/RGB 长数字完整显示；不改变源计数或 ROI 语义。有曲线时侧栏显示真实操作指导，空态恢复生成指导。
- **双语和布局**：系统表头、阶段、内置能力及验证状态支持中英切换，保留原标签和诊断原文。最终 390/1440 宽度、中英七工作区和弹窗的 **39 张指定截图**逐张查看，另查看一张原生滚动截图；其中成像截图等待实际结果完成。没有把来源中其余 74 张 PNG 说成已经目视。窄屏宽表/长页面仍需要滚动；实际 System 列与导航横滚可访问，其他表的滚动可发现性仍列为改进方向。
- **报告目录与桌面导出**：自动、当前校准及人工审阅报告使用受 Windows/UTF-8 长度约束的目录名，保留来源名与来源证据。Qt 积分/对比 CSV、校准 JSON 写入失败显式报错；半填校准行和旧预览不再静默接受。谱 CSV 与 provenance 暂存、备份、配对发布，正常 I/O 失败恢复旧成果；恢复失败保留备份并给出路径。禁止覆盖捕获的原始输入或 imzML/IBD 伴随文件及其硬链接，源文件在保存窗口期间移动/替换也有身份保护。无后缀补 `.csv`，显式其他后缀拒绝。非 RAW 未校准谱标为原始输入质量轴，并单独记录 imzML 网格起点；两文件发布不承诺断电原子性。
- **桌面操作反馈**：批量、比较和网格等忙碌操作保持明显提示，阻止重复启动、换数据及关闭；异常或完成后恢复原有控件状态，并核对仍运行的其他工作者。网格操作的来源上下文在开始时捕获。

### 最终验证与当前运行状态

完整 `scripts/quality.ps1` exit **0**，包含 compileall、Ruff、前端 **518/518** 和 Python **2876 passed / 7 skipped / 53 warnings**（760.72 秒）。按 `tests.test_ui.` 严格分类的原生 Windows Qt **594/594**，使用 `QT_QPA_PLATFORM=windows`；本机质量检查使用 `NUMBA_DISABLE_JIT=1`。7 项跳过仍为 5 项可选 Torch 缺失和 2 项 Windows 符号链接权限，均不计通过。53 条现有依赖/JUnit 兼容警告原样保留。

最终通用浏览器 **120/120**（14 类工作流、无未捕获页面异常）；最终八 RAW **60/60**（正负极、表面/深度各四份，512² 与 53/109/132/84 周期），源 SHA256 一致，独立服务正常关闭。各样品完成载入/标注、单离子/TIC/RGB/ROI、QC、实际 HTML 报告及共 **155 个图片元素成功解码（151 个唯一图片 URL）**；四份深度报告各在两个位置复用 Cycle 0 TIC 图片，不将复用元素算成不同图片。深度样品包含全周期曲线、普通滚轮和三维显示调参的像素/源计数验证。Al2O3 仍使用未指认的实际观测峰 27.0506388，不强认 Al 或放宽科学容差。最终浏览器的断线、取消和 AI 状态注入均明确标注，网络失败日志保留，不称全部网络日志零异常。

Qt 新行为的集中原生回归 **131/131**、后端/目录/报告命名聚焦 **99/99**；Qt 集中结果以工具控制台摘录保存，未配置独立 JUnit XML，完整门禁另有 `quality.xml`。谱导出终版有独立只读审阅，原始文件覆盖和非 RAW 来源误标风险已修复。此前代表性 PMMA 静态报告的 **PDF 13 页、PPTX 14 张**全部渲染查看，图像字节/图注/源哈希一致；PPTX 内置渲染器在本机原生崩溃后使用独立 LibreOffice profile，未运行 Microsoft PowerPoint，也未逐页目视本轮八样品的全部静态报告。

最终冻结与 RAW 重跑后 **479 个**产品/测试/工具/配置文件哈希一致。最终 wheel **199 个产品文件**（160 Python、39 资源）与源码逐字节相同，元数据、完整集合及 RECORD 检查通过；SHA256 `9bd9aeec0895acae862eb79c144bf341ec74af7608d525948dd61e4f6bff6a6f`，`pip check` 通过。本轮未建立全新的依赖安装环境。此前一轮质量在 74% 左右因新增两项 UI 收尾主动中断，保留 `quality_prefinal_ui*`；最终冻结后重新全跑，不把中断结果累计为通过。

用户完成软件退出确认后，已用正式 `launch_tof_sims_web.vbs` 重新启动，当前后台为 **PID 154304 / E:\TOF-DR-v5**，并在原浏览器恢复 008、自动分析和 Al 二维图。重载后的四端点严格差异仅为进程号及两处随机编辑 revision；008 全部元数据、198 个完整峰、全部校准、55,243,988 总计数、零人工审计和四处 generation 均不变。原始 008 SHA256 重新计算一致。实际 Al 图已完成，256²、全部 **410 cycle / 1,073,241 counts / max 33**，不是三维抽样结果。恢复记录、逐字段差异及默认浏览器截图见 `runtime_after_activation.json`、`runtime_activation_diff.json`、`runtime_activation_verified.json`、`manual_visual/activated_al_008*`。临时尺寸设置已清除，默认窄面板需要滚动查看完整图像和元数据。此前受控重启被自动审批拒绝及原生确认工具无法处理的记录保留为历史；本轮后台更新阻断已解除。Al 曲线普通滚轮及 System 原生横滚的此前实测证据继续保留。

本机 napari 的一份旧路径字节码已在备份后重新生成，包源文件哈希不变，正常 Qt 导入在未设 `NUMBA_DISABLE_JIT` 时通过；这不是整个 JIT/新机器运行环境的验证。在线 LLM、本轮全新依赖安装、跨显卡/操作系统、断电恢复和全部真实语料仍未实测。

本轮证据目录为 `.validation/commercial_detail_20261001/`：`quality.log/xml`、`browser_delivery/`、`samples_delivery/`、`wheel_delivery_check.json`、`visual_ui_delivery/REVIEW.md`、`static_visual_qa/REVIEW.md`、独立导出审阅、源码快照及运行状态。前轮记录保留；新操作见 [WORKFLOW.md](WORKFLOW.md) 首节。

## 工作台专业化复核（2026-10-01，前轮）

本轮继续从研究人员的实际分析流程审阅主推 Web 工作台、报告、启动与服务边界。维持现有浅色界面，改进文字对比度、控件间距、键盘焦点、错误提示及宽窄屏布局。它是本机工程验收，不代表商业认证、全设备兼容或全部语料的科学准确性保证。

- **峰工作台**：增加离子/分子式/质量文字搜索、指认状态与仅已选筛选，分别显示可见、总数和全部已选数量；隐藏的选择保留。状态和来源双语显示，原始枚举可查看。筛选不改写科学数据、候选或审计。空数据时切换科学页面仍保留导入流程。
- **键盘与弹窗**：导航标签使用稳定节点、单个 Tab 入口与左右方向键/Home/End，面板有对应名称。AI 对话框补齐名称、说明、焦点循环和 Escape；五类弹窗被替换时不再抢走新窗口的焦点。成功/失败提示采用相应的可访问角色，并支持减少动画的系统偏好。
- **断线与批次失败**：网络故障发生在请求或正文/文件读取阶段均分类显示；重连栏持续保留，显式重试只读取当前数据/谱图/峰表，不重新标注。深度窗口按 128 个一批提交；部分失败不会被下一批成功覆盖，保留失败数量、原因和仅失败窗口重试入口。新参数、清空、切页与过期响应均有独立保护。
- **报告可读性与一致性**：HTML 桌面两列、窄屏一列，长路径/图注换行，图片可打开原图。报告任务在提交时复制标注及嵌套校准/编辑证据，其他窗口的后续修改不会污染正在导出的版本；过期报告不发布为当前结果。
- **大样品资源保护**：自动表面报告的可选 PCA/KMeans 共用交互分析的每周期 **64,000,000 谱数据值**门禁，超过时明确跳过并写入警告、状态及 `qc/optional_analysis.json`。不是 64 MiB，也没有隐式抽样；总谱、TIC、标注与精确 RAW 离子图保持原路径。512²、500 分箱的一个 float64 矩阵约 1.05 GB，多个矩阵的合计只是分配估算，不是实测峰值内存。
- **启动与请求边界**：CLI 先验证端口，再等待本进程/源码对应的健康响应后打开浏览器；端口占用不会打开无效页。显式峰数量、深度窗口及标签均有严格限额。浏览器修改请求增加同源与 Fetch Metadata 检查；此防护不等于身份认证或 Host 白名单，未关闭 DNS 重绑定风险，不能据此宣称支持安全的远程服务。

### 当前验收进度与交付实例

最终完整 `scripts/quality.ps1` exit **0**：compileall、Ruff、JavaScript **487/487**；Python **2762 passed / 7 skipped / 53 warnings**（1105.51 秒），其中严格按 `tests.test_ui.` 分类的原生 Windows Qt **527/527**，没有离屏跳过替代渲染验收。7 项跳过是 5 项可选 Torch 缺失、2 项 Windows 符号链接权限；53 条警告中包括 JUnit xunit2 记录属性兼容提示，不是失败。**470 个产品、测试、脚本及配置文件**的最终质量开始/交付快照相同。另有完整浏览器 **116/116**（14 类工作流，中英文及 390/1440 宽度）、后端 **585/585**、资源/自动报告聚焦 **24/24**。浏览器的 AI 焦点验收注入可用状态且未请求模型；离线说明验收也明确标为注入，不能作为在线 LLM 验证。

八份明确指定的真实 RAW 最终重跑 **60/60**，未捕获页面异常为零，源文件前后 SHA256 一致，独立验证服务正常关闭。逐样品完成原始载入、标注、单离子图、TIC、RGB/ROI、QC、HTML 报告打开及图像解码；深度样品还完成全周期曲线/普通滚轮及三维显示参数的实际像素检查。八份报告共 **155 张图片**实际解码，HTML 宽窄屏另有代表性目视；并未逐页目视全部 PDF/PPTX。Al2O3 样品继续使用未指认的实测 27.0506388 峰，不将其强行认作 Al，也不放宽积分容差。新资源门禁下 PET512 报告已成功打开（本机一次约 47 秒），警告明确显示 PCA/KMeans 的跳过原因。独立小型报告实际完成约 41.41 秒，105 对任务/健康查询无错误，最大响应约 0.64 秒；这些是本机观察，不是跨设备性能承诺。

首次通用浏览器 **38 通过 / 3 失败**、RAW **59 通过 / 1 失败**保持原样：前者包括空数据导航后导入流程消失（已修复）、AI 焦点测试忘记提供可用状态（修正为显式注入且不请求模型）、报告任务连接超时；后者为 PET 报告超时。资源压力是合理推断，没有证据确立超时的唯一根因或死锁。诊断工具期间的原生异常及探针自身身份/状态判断错误单独保留，不算产品根因证据。两次前置质量运行分别因新增行为修复、资源测试的 PPTX 换行断言修正主动中断，保留 `quality_prefinal*`；最终冻结后完整重跑，不把中断结果或初次失败累计为通过。

本轮到达时 8765 服务未运行，已通过正式启动器恢复；最终源码冻结后再次受控更新，健康端点确认 **PID 37268 / E:\TOF-DR-v5**，已重新打开原 **008** 样品，无人工峰编辑。实际复核 Al 二维图为 **410 cycle / 1,073,241 counts**，三维为明确的 120 抽样层，默认 cycle 朝上。交付保持中文 Al 成像页，临时宽窄屏验收尺寸已恢复。此前 9 月 27 日的旧 PID 更新阻断是历史记录，不能再作为当前实例状态。

wheel **198 个产品文件**（159 Python、39 资源）与最终源码逐字节一致，完整集合、元数据及 RECORD 验证通过，`pip check` 通过。SHA256 为 `bd11be798c5cd549775f7e970baeb5d896da33a996cf3e28f3aad54b1499516f`。本机缺少非隔离构建后端，改用标准隔离构建；未重建整个全新依赖安装环境。操作说明见 [WORKFLOW.md](WORKFLOW.md) 首节，汇总入口为 `.validation/commercial_polish_20261001/acceptance_summary.json`，详细日志、失败记录、源码快照及目视截图在同一证据目录，前轮记录保持原样。

## 八份新 RAW 换样追查（2026-09-26，前一轮）

本轮换用八份此前套件未覆盖的 RAW：PET 512²、负极 PMMA、La/Sapphire、有机负极，以及 53/109/132/84 周期深度样品。正负极和表面/深度各四份；清单、完整计数与科学边界见 [INTERACTION_ACCEPTANCE_20260926.md](INTERACTION_ACCEPTANCE_20260926.md) 首节，证据根目录为 `.validation/new_raw_audit_20260926/`。

- 修复 **512×512 空间坐标折叠**：解析器和 ROI RAW 导出共用完整像素字段，坐标数组改为 uint16。PET 旧图有 **232,131 个像素**与独立解析不同，修复后整个 512² 数组零差异，既有 256² 样本的坐标和时间通道保持一致。大于 512 的尺寸仅有合成位宽测试，未宣称真实样品支持证明。
- 修复 **大尺寸表面 RAW 无二维图**，并统一 Web 原始 RAW 的精确事件成像。流式表面数据按有界块累计单层 XY；完整加载的 RAW 也不再用粗分箱冒充窄窗。PMMA 同一显示/源窗口原图 **84,656**，实际 **75,756**，原先混入 **8,900 个窗外计数**。裁剪、归一化等处理后数据及 imzML 保留当前网格，资格和缓存绑定来源及处理状态。
- **自动完整报告复用同一精确窗口和校准**，批量累计全部周期，记录计数与来源。补齐已生成二维 PNG 却未出现在 HTML/PDF/PPTX 的入口；HTML 警告与分析图前置，原始 QC JSON 可展开。最终静态导出增加显示质量窗口。人工审阅/手动校准报告仍只包含实际执行的当前谱分析。Qt 当前周期/网格图像入口没有改为 Web 全周期语义。
- 首次第八份 `Al2O3` 文件的 Al 参考质量目标假设失败，原 **53 通过 / 1 失败** 记录保留。独立重算确认附近实测峰为 **27.0506388**，未指认；新清单使用该实际观测峰补跑，不放宽容差、不移动峰位、不强行标 Al。该峰全 84 周期 **149,569 counts**；Al 名义窗有信号但无独立分辨峰，元素身份与低质量外推准确度未确证。有效拟合锚点为 39.9626–114.9039 amu，8.39 ppm RMS 不等于 Al 区准确度。

### 本轮验收与证据边界

- 最终通用浏览器 **111/111**，八份真实 RAW 的有效完整流程合计 **60/60**（前七份 52 项 + 第八份观测峰补测 8 项），均无未捕获页面异常。每份均实际打开 HTML 报告并核对各离子图/JSON/解码；三维检查实际像素和原始载荷不变。132 周期样品的二维/曲线使用全部周期，三维明确为 120 层抽样。未把初次第八份的失败或重复载入累计为通过。
- 新增科学证据包括独立字节坐标解码、PET/PMMA 五幅完整投影逐像素对照，以及实际 PMMA 报告图独立重算。最终报告相关 **96 项**原生 Windows 回归通过（43 条依赖弃用警告），包括实际 PDF/PPTX 文本、图像、窗口与布局检查。八份 RAW 均只读，前后 SHA256 一致。
- 八份 HTML 首屏已逐份目视；合计 **80 幅二维图卡 / 155 张报告图片**实际解码。PET、PMMA、53 周期与第八份 84 周期的完整静态报告做了结构检查及代表性二维页实际渲染目视（PPTX 使用 LibreOffice），没有宣称逐页目视全部 PDF/PPTX。前七份静态报告生成于最后窗口说明改动之前；窗口版 PMMA 和第八份完整新报告验证最终说明，历史导出保持原样。
- 完整 `scripts/quality.ps1` exit **0**：compileall、Ruff、Node **443/443**；Python **2663 passed / 7 skipped / 45 warnings**（2146.25 秒），严格按 `tests.test_ui.` 分类的原生 Windows Qt **527/527**。7 项跳过为 5 项可选 Torch 缺失和 2 项 Windows 符号链接权限，不计入通过。
- 完整质量启动后的源码差异仅为静态导出窗口说明及其测试、报告浏览器脚本异常清理，共三处。最终 96 项报告组、实际窗口版 PDF/PPTX 渲染及第八份新报告验证前一项；最终 111 项完整浏览器验证后一项。**462 文件**的最终浏览器开始/交付快照一致，没有把早期源码验证冒充完全相同版本。
- 最终 wheel **198 个产品文件**（159 Python、39 资源）与源码逐字节一致，元数据、完整集合和 RECORD 验证通过；SHA256 `0b3ff22d37345224eaab05392e47dea891ea3a62613a5afffd2604a0d85a2f1f`。`pip check` 通过；本轮未重新建立全新依赖安装环境。汇总入口为 `acceptance_summary.json`、`complete_browser_acceptance.json`、`sample_matrix_final.csv/json`、`evidence_review.md` 与 `visual_qa/REVIEW.md`。
- 早期完整质量因随后发现报告漏图而主动中断，日志保留为 `quality_prefinal*`。主浏览器首轮 **102 通过 / 5 超时失败**；trace 证实报告已打开并加载全部图片，但异常路径未关闭新页。修复测试脚本的 `finally` 清理，保留原 15 秒动作限制及全部断言，再完整重跑 111 项通过。最初点击确认超时的根因未完全确定，不能把清理缺口或资源争用直接当作全部超时的已证原因。
- PET 完整报告的本机一次观察约 **271 秒**，主要输出间隔出现在 PCA/聚类阶段；文件修改时间只能定位阶段，不能代替精确性能剖析，也不是跨设备延迟保证。自动校准的外推区尚无额外醒目标记，需结合 QC 锚表判断；本轮没有在线 LLM 验证。

运行实例交付状态（2026-09-27）：用户回复继续后，再次尝试执行已获授权的受控重启，仍在命令执行前被自动审批拒绝（仅给出 `blocked by policy`，未说明更具体原因）。未关闭或重启服务；当前 PID 128124 仍保留原 008 会话。前后六个端点完全一致，无人工编辑；462 个源码、测试及脚本文件与上一轮交付快照一致。修复已在独立服务验证，但当前窗口尚未加载本轮修复，仍需用户手动重启。新证据见 `.validation/runtime_update_20260927/`；上一轮审批拒绝和验收记录保持原样，本日没有重跑完整质量套件。

## 008 Al 全周期二维成像与真实三维调参（2026-09-26，前一轮）

本轮复现并修复用户实际遇到的问题：旧流式深度数据没有二维成像入口；真实 Al 三维体仅有 0/1 counts，原 `[0,1]` 显示范围使伽马调节不可见。此前验收未覆盖这两个具体场景，现已补齐。方法、计数窗口和历史边界见 [INTERACTION_ACCEPTANCE_20260926.md](INTERACTION_ACCEPTANCE_20260926.md) 首节。

- 新增全周期二维科学管线与异步图像 API，支持单离子、TIC、RGB、ROI、来源证据、显式异常事件提示、进度/取消/重试，以及数据、校准与修订失效保护。008 的二维图直接累计全部 **410 cycle**，不使用三维 120 层抽样。界面 Al 默认窄窗为 **1,073,241 counts**；另一个明确源窗 `[26.5,27.5]` 为 **1,226,712 counts**，两者不混比。
- 二值三维体默认显示范围改为 `[0,2]`，给伽马留下可见调节范围，保留 `[0,1]` 完整范围及饱和解释/恢复按钮。原始体素、质量窗与计数不变。008/006/007 的伽马、对比度、不透明度、色图均经实际 WebGL 画布像素验证，分别改变 **56,130 / 53,356 / 56,835** 个体内像素；显示调整没有重新请求 RAW 计算。三个样品恢复 `[0,1]` 后的伽马端点画面相同，符合二值计数语义。
- 复审同时补齐取消等待不误报后台成功、迟到取消错误隔离、异常图像载荷拒绝和 RGB 已缓存/新返回通道的网格一致性检查。

### 本轮最终验证

- 完整 `scripts/quality.ps1` exit **0**：compileall、Ruff 通过，Python **2515 passed / 7 skipped / 45 warnings**（1028.54 秒）；原生 Windows Qt **527/527**。完整门禁内 Node **437/437**；最后缓存网格修复后完整前端另跑 **438/438**。7 项跳过仍为 5 项可选 Torch 缺失、2 项 Windows 符号链接权限，未计入通过。
- 主浏览器流程 **111/111**；七份真实 RAW 套件 **47/47**，均 **0 未捕获页面异常**。六份可分析样品（008、009、003 SiO2、005 Cu、006、007）分别完成载入/标注、单离子/TIC/RGB、逐通道 ROI 数值对照、QC、生成并通过 HTTP 读取正确样品的 HTML 报告；三份深度样品另验全部 cycle 曲线、普通滚轮缩放和三维像素变化。六份报告核对标题、样品名、字节及资源存在性，没有逐份浏览器打开并视觉审阅报告。`Examp.raw` 的两项是旧布局能力拒绝验证，不算完整分析通过。003 锁质量 RMS 约 133.9 ppm 超限，保留未应用校准警告。
- 新增后端 41 项均在全量门禁中通过；独立复审另复跑并用非恒等校准链逐事件 oracle 验证窗口端点、重复事件及非法像素。真实 008 的四幅完整投影与同窗逐周期积分一致，TIC **55,243,988 counts**；实际 Al 三维另用空间坐标分组独立核对全部 **120/120** 抽样层，**313,302 counts**，最大体素 1。复核仍复用产品 RAW 解析器，不宣称是独立厂商格式或全部语料准确性证明。
- 源码快照为 **459 文件**。门禁开始后的五处变更已逐项记录：`images.js` 及其测试、两个浏览器脚本、脚本 README；产品 Python 在完整门禁期间未变。最终前端 438、主浏览器 111 和真实样品 47 均使用最终产品源码；浏览器脚本最后修正后，七样品套件完整重跑。未将早期 Node 或旧脚本结果冒充最终状态。
- 新 wheel **198 个**产品文件（159 Python、39 资源）与源码逐字节一致，元数据、完整文件集合及 RECORD 校验通过；SHA256 `e0dc9103a5a7b0575597dce307f3c44264a58eccf65169722cb6a83b5f8137b4`。`pip check` 通过；本轮没有重新验证全新依赖环境安装。
- 用户 8765 服务已更新并重新打开原 008，当前选中 **Al 二维图**。重启前确认无人工编辑/手动校准；重载后 **198 个峰、校准数值及源数据元数据一致**。变化仅为进程号、随机编辑修订、自动校准时间和新版深度提示；完整差异保存在 `session_reload_diff.json`。七份 RAW 的前后 SHA256 均一致。

证据根目录 `.validation/al_imaging_recheck_20260926/`：`acceptance_summary.json`、`quality.log/xml`、`unit-frozen.log`、`browser_final/`、`browser_samples_clean/`（六份报告、实际画布与数值证据）、`source_changes_during_quality.json`、`wheel_check.json`、科学/前端复核说明及最终 `evidence_review.md`。最终汇总确认七个独立测试端口已关闭，用户 8765 服务仍可用，459 文件冻结/交付快照一致。入口与维护规则同步至 [WORKFLOW.md](WORKFLOW.md)、[MAINTENANCE.md](MAINTENANCE.md) 和 [脚本索引](../scripts/README.md)。

失败尝试原样保留：主浏览器首次缺少格式夹具目录，为 **104 通过/1 配置失败**；提供正确夹具后完整重跑 111 项。真实样品初次脚本对表面响应的 mass 字段、未应用校准状态及短暂浮层覆盖画布有错误假设，保留初次结果并修正观察方式；第二轮 47 项通过后，增加等待浮层自然消失，再完整跑最终 47 项，不裁遮像素、不放宽科学断言。取消/SSE 释放及载入前峰表 404 按原样记录，不称网络日志零异常。本机本地模型服务未运行，在线 LLM 本轮未实测。

## 深度普通滚轮、Z-up 三维与交互复核（2026-09-26，前一轮）

本轮修正此前只验 Shift+滚轮而遗漏普通滚轮与坐标轴区域的验收缺口。具体操作、证据方法与边界见 [INTERACTION_ACCEPTANCE_20260926.md](INTERACTION_ACCEPTANCE_20260926.md)；[WORKFLOW.md](WORKFLOW.md) 已同步。产品 Python、RAW 解析、校准和科学计算路径与上一轮相同。

- 深度图内普通滚轮缩放双轴，四侧坐标轴区域缩放对应单轴，支持设备增量/单位；保留原有计数、缩放中心、平移、单位、缓存和复位。
- 三维默认 Z=cycle 向上，支持跨极点的完整旋转和滚转；桌面左参数/右画布各半，窄屏上下排列。增加抽样 cycle 裁剪、旋转滑块、缩放输入、边框/坐标开关和清晰度；对比度输入立即更新。GPU fence 完成检测、输入合并、延迟提示及显卡失败后的实际重试均有回归。
- RGB ROI 改为各已选通道分别显示离子及原始数据统计；文件窗口增加父目录、加载/失败重试、键盘与焦点恢复；峰表键盘选择/排序和系统页独立加载/失败恢复通过。

### 验证记录

- 最终前端 **412/412**；主流程 Edge **111/111**；以真实 008 为主的深度/三维套件 **21/21**（其中含受控弱体素、GPU 延迟/失败注入及运行时检查），均没有未捕获页面异常。主流程包括全部 7 页、中英宽/窄屏、谱图工具、派生子谱、峰编辑、手动校准、PCA/kmeans/MCR、报告及离线模型提示。浏览器鼠标测试不表述为物理硬件鼠标实验。
- 009/008 连续真实 RAW 旅程完成，RGB ROI 三通道的六项统计与 API 原始计数独立归约按界面显示精度逐项一致；两份 RAW 前后 SHA256 不变。008 包含 **410** 周期，三维为 **120** 抽样层，非物理 nm；显示调整和裁剪不改服务器载荷。父目录键盘/根目录/等待状态另外在新服务复验。
- 实际 008 TIC 的普通/双倍像素密度 × 标准/快速清晰度共 **40 次**真实输入，输入到 GPU 完成状态可见的中位延迟 **31.50–32.05 ms**、最大 **33.00 ms**；不是 GPU 单独耗时，也不是跨设备性能保证。期间零新增计算任务、载荷及计数不变；双倍像素密度另通过 **5 项**深度轴检查。
- 完整 `scripts/quality.ps1` 最终 exit **0**：compileall、Ruff、Node **412/412**；Python **2474 passed / 7 skipped / 45 warnings**（906.19 秒），其中原生 Windows Qt **527/527**。5 项因可选 Torch 缺失、2 项因 Windows 符号链接权限跳过，均未计入通过；门禁开始、交付核对和完成后三份源码快照 **454 文件**完全一致。首轮 **2473 passed / 1 failed / 7 skipped** 的唯一失败为上一轮验收文档遗漏清单，已登记两份现行验收文档并保留严格清单与链接检查；失败日志保留为 `quality_doc_index_failure.*`。
- 新 wheel **196 个**产品文件（157 Python、39 资源）与源码逐字节一致；仓库原生包检查核对元数据、完整文件集合、RECORD 哈希和大小通过。SHA256 `a55e519c09b1fd82024a3aabe9a1699fdbbcfaa96f29ec1f22292963ccc46a97`。本轮未重新建立干净依赖安装环境；`pip check` 通过。
- 已刷新用户 8765 软件，保留原 008 数据/410 周期/校准修订，当前停留三维 TIC 默认视角；桌面断点实测左右宽度均为 **702 px**，测试后恢复浏览器默认窗口尺寸。未向用户服务载入夹具。
- `acceptance_summary.json` 汇总最终结果，所有 11 个本轮独立测试端口均已关闭，用户 8765 服务仍可用；用户数据集元数据在界面更新前后及最终交付检查中一致。

本机本地模型服务未运行，在线 LLM 建议/候选复核本轮没有实测；不以离线故障提示替代在线证据。首轮浏览器误把在线候选复核放进离线组合的配置失败、实际二值体不适用的旧对比度截图断言、渲染启动错误与修复过程均保留。网络取消/故障注入和 Windows 连接重置日志保留，不能表述为网络日志零异常。完整证据在 `.validation/interaction_overhaul_20260926/`。

## 研究人员真实 RAW 工作流与任务反馈（2026-09-26，上一轮）

围绕实际研究操作复核 7 份不同 RAW：新增正/负表面、正/负深度及旧布局五份 API/科学检查，并以 009 表面、008 大型深度跑完整浏览器旅程。完整范围、样本表和剩余改进方向见 [RESEARCHER_ACCEPTANCE_20260926.md](RESEARCHER_ACCEPTANCE_20260926.md)。本轮只修改 Web 呈现/生命周期和验收，全部产品 Python、RAW 解析、校准与科学管线字节与上一轮交付相同。

- 顶部显眼任务栏覆盖提交、等待、分析、结果下载/准备，显示已用时和真实进度；100% 非终态仍等待，多任务并列，旧请求/退出视图清理活动。页底状态同步，解决实测中底部旧“完成”误导的问题。增加取消、错误、并发、过期响应、观察者异常和定时器释放回归。
- 报告完成后保留普通「打开报告」入口，已实际点击打开 HTML；更换数据/分析后失效。校准警告、未应用及缺失 RMS 显式提示，可直接进入 QC；不将 null 残差强转为 0。
- 成像有立即等待反馈；深度文件的网络/500/修订冲突错误不再被掩盖成 dense cube 能力限制。普通浏览器拖入文件缺少完整路径时提示并打开文件选择窗口。中英字符串双注册。

### 最终证据

- 完整 `scripts/quality.ps1` exit **0**：compileall、Ruff、Node **376**、Python **2474 passed / 7 skipped / 45 warnings**（927.98 秒）；原生 Windows Qt **527/527**。该全量检查运行期间末段，前端 `main.js` / `async-state.js` 及其聚焦测试补充页底并发状态、BFCache 保留及取消请求失败反馈修复；随后完整 Node 重跑 **378/378**。没有把早期 376 项当作最新前端结果，未重复未变的 Python 测试。5 项跳过为可选 Torch 缺失、2 项为 Windows 符号链接权限；均未计为通过。
- Edge 主流程 **101/101**；真实 Cu 表面/006 深度 **19/19**；真实 008/009 连续旅程完成，含 ROI、报告、410 周期多曲线、三维与宽/窄屏截图，页面未捕获异常。页底修复后重新跑完整浏览器流程和大样本旅程；最后 BFCache 保留及取消失败分支由新增聚焦测试覆盖（包括提交尚未返回 ID 的取消失败）。取消及故障注入产生的网络记录原样保留，不称网络日志零异常。
- 五份 API/科学样本 **39/39**；两份配套 ASC 分别 **181,413 / 181,888** 导出通道的计数差异为零；只证明对应通道计数，不将其当作质量轴准确度证明。11 个所读资产前后哈希一致；008/009 旅程另外核对前后哈希一致。
- 最终源码快照 **450 文件**逐项匹配；wheel **195 产品文件**与源码逐字节相等，包含新任务反馈组件，RECORD 哈希/长度通过。wheel SHA256 `27a2baa949555b25aecf8724b0d7490fc5e3b746058e939c2714b28dba4e91aa`。初次无隔离构建因运行环境无 setuptools 后端失败，改用正常隔离构建成功；不改现有运行环境。`pip check`、`git diff --check` 通过。
- 已刷新用户 8765 页面，原有 008 数据、410 周期和校准修订元数据前后一致；当前为新版谱图界面。测试服务独立，未向用户服务载入夹具。

证据根目录 `.validation/researcher_workflow_20260926/`：`acceptance_summary.json`、`quality.log/xml`、`unit-final-cancel.log`、`browser_verified/`、`browser_real_positive/`、`browser_journey_verified/`、`samples/`、`wheel_check.json`、`live_before.json` / `live_after.json`。初始审阅、失败尝试及中间回归保留；本轮是代表性样本验收，不是所有 Examples 文件逐一实测，也不承诺不存在任何问题。

## Web 深度坐标与三维工作区修复（2026-09-26）

本节保留上一轮交付结果。这次针对用户反馈的深度轴无法调整、三维画面比例与布局问题，修改 6 个 Web 产品文件、7 个测试/验收文件，并更新操作指南和模块索引。与上一轮交付快照比对，后端、RAW 解析、校准和科学管线字节未变。

- **深度坐标**：此前每次绘制固定恢复全范围，拖拽没有真正接入。现在支持 X/Y 上下限、滚轮缩放、拖动平移、双击和按钮复位；Shift/Alt + 滚轮分别调整横/纵轴。cycle、时间、深度之间按同一周期区间换算；无效范围明确拒绝。输入草稿跨焦点、重绘、窗口缩放和语言切换保留，避免尚未点击应用就被覆盖。
- **真实计数**：API 保留历史 `display_offset: 1`，前端只在独立显示数组中扣除声明偏置一次；零计数在线性图保留，在对数图留空并说明。冻结源数组、重挂载、手动坐标及真实 API 数据都有回归，不改变积分结果或 API 响应。
- **三维相机与布局**：修复固定宽高比、旋转中心不一致、非正方形 X/Y 比例和纵深采样步长问题。参考 [napari 查看器布局](https://napari.org/stable/getting_started/viewer.html)分开数据层控件与画布，提供原始计数对比度、色图、伽马、不透明度、可见性、标准视角、缩放、平移和取景复位。MIP 不再使用固定相对阈值删除微弱非零信号；ISO 阈值语义明确，MIP 下禁用该控件。
- **状态与资源**：一次完成的体数据及显示设置按数据修订和精确积分窗口保留，语言/视图切换不重算 RAW；仅缓存一个体。数据、校准或窗口变化使其失效；执行中的同窗重复通知合并。退出视图释放 GPU 资源，重返重建；更换数据不会覆盖显卡不可用、编译错误或上下文中断的真实提示。独立复核提出的 3 项问题及后续重复请求问题均已修复并复验。

### 最终验证

- 完整 `scripts/quality.ps1` exit **0**：compileall、Ruff 通过；Python **2474 passed / 7 skipped / 45 warnings**（911.47 秒），其中原生 Windows Qt **527/527**；Node **363/363**。门禁前后 **447 个**产品、测试、脚本和构建元数据文件 SHA256 相同。5 项因可选 Torch 缺失、2 项因 Windows 符号链接权限跳过，未计入通过；本次未重验 XPU 设备。
- 独立 Edge 主流程 **100/100**，包括全部页面、中英 1440/390 px、坐标输入/缩放/平移/单位、草稿缩放后保留和实际语言按钮触发的三维缓存；真实 **008** RAW 聚焦 **11/11**，覆盖 **410** 周期曲线及 **120** 抽样层的 MIP/ISO。两组页面异常均为零；分别保留 69/8 条取消或故障注入网络记录，不表述为网络日志零异常。
- 受控 WebGL 截图明确注入空间分离的 **1 / 2000 counts** 体素，并用 **0 / 2000** 对照；弱点 RGB 为 `[81,81,81]`，零背景为 `[18,22,28]`，亮点与背景稳定，服务器真实体数据不变。此为渲染回归，不替代厂商科学对照。已目检宽屏深度、MIP/ISO、控件及中文窄屏代表截图。
- 新 wheel 已构建，**194 个**产品文件（157 Python、37 资源）与当前源码逐字节相等，元数据与 RECORD 检查通过。SHA256 `f47ecb33ae0f7f33bdf19816d0d97d402409906ef1e9adaaf5a73179e89c8daa`；本轮未另建隔离安装环境。`pip check` 无依赖冲突，`git diff --check` 无空白错误。
- 当前正式服务位于 **127.0.0.1:8765**，已刷新用户应用浏览器；以原有 **008** 数据实际应用 cycle **50–350** 范围后复位，当前停留新版三维 TIC 视图。数据集元数据及源文件 SHA256 前后相同；源文件哈希为 `4f11450235688bdcb9bf53d52b33505fdb3dfb8ea4aea3b01eecbcee9693b770`。测试夹具始终使用独立服务。

**边界**：Web 三维纵深是抽样层序，侧栏标明来源 cycle 范围；显示倍率不是物理 nm 标定，GPU 颜色计算使用 float32，原体素仍为 uint32。只对指定真实样本和受控夹具作上述结论。新工作区是 WebGL 实现，未嵌入 napari 或增加新依赖；Qt 专有体文件、网格和录像功能仍按其原有入口使用。

证据根目录为 `.validation/depth_volume_ui_20260926/`：`acceptance_summary.json`、`quality.log/xml`、`independent_review.md`、`browser_release/`、`browser_real_final/`、`wheel_check.json`、`live_before.json` / `live_after.json`。早期失败记录原样保留：一次旧断言错误地把抽样层数等同完整周期数，一次新测试读取了错误 DOM 属性名；均已修正并完整复跑。首次质量运行在最后的请求去重修复前主动中止，保留 `quality_pre_freeze_interrupted.log`，不作为最终完成证据。操作说明见 [WORKFLOW.md](WORKFLOW.md)。

## 第二轮全面复核与科学路径修正（2026-09-26）

本节为该轮交付结果，下方“全工作区审阅”及其他章节保留历史状态。本轮在上一轮逐文件账本上复核科学积分、桌面状态、Web 审阅、后台任务、报告和交付工具；未变内容沿用其原有审阅范围，新增和修改内容另附审阅与验证记录，不把内容哈希相同表述成重新逐行审阅，也不保证所有未知输入均无缺陷。

### 已落实的修正

- **连续校准与精确积分**：保留自动、手动及重复手动校准的逐次浮点变换，深度曲线与体数据共用显示窗到 RAW 事件轴的精确端点规则。修复把连续变换代数合并后遗漏端点事件的问题：反例的两周期计数由 `[2,4]` 修正为 `[5,10]`；相邻浮点内缩、极小正值平台、溢出、无效校准和取消均有回归。只有合并系数、没有历史来源的外部旧校准，无法恢复其未知运算顺序。
- **桌面数据与请求状态**：深度窗口冻结所选峰与完整来源/校准身份，拒绝旧请求和取消后的结果；修复叠加曲线重复、清除后重现、缓存命中遗留进度。裁切、归一化和质量过滤后的图像使用当前数据，不再重新读取 RAW 使已处理内容失效。处理后的数据不进入原始事件深度/三维/截面路径，并提供双语重新打开提示；独立完整 RAW 自动分析明确声明数据来源。成功切换到 NPZ 等数据后退出旧深度/体积任务，打开失败则保留原工作状态。
- **审阅与任务生命周期**：恢复手动校准同时恢复完整人工峰编辑、审计及撤销/重做状态，拒绝过期写入，报告继续使用已审阅结果。排队任务取消后立即成为终态并释放捕获的数据；独立探针中 16 个载荷全部释放、工作函数均未进入。执行器仍可能保留轻量排队标识，本轮未加入全局排队容量上限。
- **候选界面与单位**：修复单个下降阶跃产生一串相邻候选的问题，加入稳健噪声、峰显著性、平台与边缘处理；界面明确标为候选。旧粗粒度深度接口不再把 cycle 标成 nm，发布明确坐标与单位。科学候选仍是启发式结果，不代表物理层数或鉴定置信度；Web 精确窗口接口本轮没有新增候选界面输出。
- **报告与发布**：体积图按实际相机及 36 个旋转角度统一取景，修复边缘裁切并恢复原相机。缺少相机适配接口时采用保守包围球。补齐 Python 3.10 的枚举兼容；wheel 检查覆盖当前源码字节、静态项目元数据、依赖标记、入口、平台标签及 RECORD 完整文件/强哈希/大小。维护文档新增这些跨模块约束和复验入口，没有升级科学依赖。

### 本轮实际验收

- **完整质量**：最终 `scripts/quality.ps1` exit **0**，compileall、Ruff 通过；Python **2474 passed / 7 skipped / 45 warnings**（823.43 秒），其中原生 Windows Qt **527/527** 无跳过；Node **315/315**。最终门禁前后 **441 个**产品、测试、脚本及构建元数据文件字节相同，产品与浏览器、安装包使用的源码相同。`pip check` 无依赖冲突；`git diff --check` 无空白错误。
- **先失败再修正的记录**：首轮全量结果为 **2473 passed / 1 failed / 7 skipped**，唯一失败是旧测试仍调用已移除的私有回调。该测试改用实际 worker 信号连接，保留估算警告可见性断言并增加旧请求隔离断言；主窗口文件 **79/79** 通过后重新运行上述完整质量门禁。失败记录 `quality_obsolete_callback_failure.*` 原样保留，没有通过删除断言或跳过测试处理失败。
- **真实数据与数值**：真实 008 全 **410** cycle 在自动加两次受控手动校准后，Al 窗 **1,226,712** counts、TIC **55,243,988** 与独立事件证据逐周期一致，抽样体数据相同。候选界面改动另有厂商 TIC 对照且深度单位换算实现未变。真实报告单窗 **80** 个抽样周期共 **4,642,736** counts，本轮重新渲染后与上轮已独立验证的事件曲线逐项对照相同；PNG 和全部 **36** 帧 GIF 无边缘裁切，RAW 哈希不变。这是指定样本/窗口证据，不外推为整个语料的绝对正确性。
- **实际浏览器**：独立 Edge 主流程 **92/92**，受控模型重试 **3/3**，深度报告 **2/2**，合计 **97 项检查**；未捕获页面异常为零。另一个校准聚焦 **9/9** 属于重复验证，不累加。已检查 9 张代表图像；其余保存截图不等于逐张目检。三组分别记录 **72 / 6 / 3** 次取消请求，受控场景保留 Windows 连接重置日志，不宣称网络日志零异常。
- **安装包**：当前 wheel 的 **192 个**产品文件（157 Python、35 资源）与源码相同；仓库外新目标目录安装运行 **47/47** 通过，元数据/RECORD 复验通过。SHA256 `165771495329698d331a0ef0d8bdf045a3a9a08a5f4bc4c5973984986d5186c6`。安装复用现有科学依赖，不代表全新依赖环境。构建器成功产出后，旧 PowerShell 包装器曾因 pip 的版本提示 stderr 停止；保留产物和原日志，由续验脚本完成安装与运行，没有以该包装器失败冒充产品构建失败或忽略验证。
- **资产和维护记录**：此前登记的 **7019 个**受保护路径均存在，类型、大小和修改时间未变；未重新枚举新增资产，也未计算全部语料内容哈希。实际读取的 RAW/厂商文件另有 SHA256。逐文件变更审阅、原审阅继承关系和证据见 `review_coverage_update.json`；[维护规则](MAINTENANCE.md)与[脚本索引](../scripts/README.md)已更新。此前 [21 项目开源生态调研](OPEN_SOURCE_ECOSYSTEM.md)继续有效，本轮没有把未验证上游算法设为默认科学路径。

### 尚未通过及明确边界

- 主环境缺少可选 Torch，**5** 项跳过；Windows 符号链接权限导致 **2** 项跳过，均不算通过。独立全局 Torch 环境中的原有数学测试用 CPU **5/5** 通过；真实 XPU 可用性探测子进程却以 **`0xC0000005`** 崩溃。设备可用性及原因未知，没有执行 XPU 数学计算，后续探测已停止，没有修改驱动或依赖。
- 本地模型端口 **1234** 拒绝连接，本轮真实模型建议/复核未验收；受控 HTTP 测试不替代真实模型。Python 3.10 兼容分支模拟缺失标准库 API 通过，没有原生 3.10 完整运行；旧 napari 回退分支通过模拟缺失能力验证，没有安装旧版 napari。Python 3.14 的隔离依赖解析确认当前 PySide6 约束不兼容，不视为原生 3.14 验收。
- 本轮查看体积 PNG 和代表浏览器图像、逐帧检查裁切，没有逐页验收所有 PDF/PPTX。已预处理数据的事件级 ROI/归一化深度算法、全新科学依赖环境重建、物理层真值验证和大型控制器拆分仍遵循维护文档的后续验收条件。
- 用户预览 **8876** 在最终检查时未监听；上轮正式隐藏启动器恢复被自动审批拒绝，工具仅返回 `blocked by policy`，没有具体原因。本轮没有绕过该拒绝；测试使用独立服务并在完成后停止，没有恢复用户预览或改变模型服务。

本节证据统一位于 `.validation/recheck_20260926/`。`acceptance_summary.json`、`root_review.md`、`review_coverage_update.json` 和独立复核报告分别保存结果、审阅判断、文件覆盖与边界；`quality.log/xml` 是修正后的最终全量结果。下方旧轮次的测试数量、包哈希和运行状态不能替代本节。

## 全工作区审阅、维护整理与精确体积积分（2026-09-26）

本轮按维护源码、依赖环境、真实资产、厂商参考和生成物区分范围。完整清点包含隐藏与忽略条目；源码内容审阅、自动结构检查、真实运行和只读资产登记分别记账，不以文件哈希冒充逐行审阅，也不作“任意输入无缺陷”的保证。

- **目录整理**：初始登记 **86,977 文件、14,286 目录、8 个不跟随链接，共 186.61 GB**，枚举错误为零。新增 `scripts/workspace_inventory.py`，输出逐文件 CSV、归属、大小/时间与可选维护文件哈希；不跟随 junction/符号链接，不打开二进制语料和依赖内容。真实数据保持原位；最终快照、逐文件审阅深度和资产前后比较见本批次 `inventory_final/` 与 `review_coverage_merged.json`。
- **长期维护**：新增 [MAINTENANCE.md](MAINTENANCE.md)、[脚本目录](../scripts/README.md)，统一交接、目录地图和文档导航；科学层架构门禁纳入测试。保留 `core/analysis/peak_integration.py` 一个已有反向依赖的窄例外，并写明迁移所需真实数据证据；未为了目录美观移动受保护资产或大规模搬动科学模块。
- **科学一致性**：报告、Qt RAW 离子体与辅助体积渲染脚本共用显示窗到原始事件轴的逆变换，按明确端点精确积分，发布校准、两个质量窗口、周期及计数。修复窄窗误带邻近粗 bin 事件、已校准窗口直接用于原始轴、连续手动校准丢失前次变换的问题。无效已应用校准明确失败；辅助脚本在绘图/写入前检查 RAW 与结果包的路径和 SHA256，拒绝错配或不可核验的旧包。不改 PHI 解码或事件分周期算法。HTML 不再重复添加同一 napari 图。
- **稳定性与数据保护**：Qt 体积缓存包含完整请求身份，取消与换数据拒绝迟到结果；精确事件路径只用于 RAW，非 RAW 内存深度数据保留当前周期成像，相关深度/RAW 三维入口按能力禁用；流式导入可取消；项目树刷新、RGB/RGBA 点选边界和无控制台启动失败提示修复。Web 已完成任务按 TTL、宽限期和软数量上限保留，SSE 回放固定长度，响应头前固定任务读者，修复过期竞争；合成全零线性曲线渲染边界有有限坐标，普通 RAW 深度 API 当前仍使用 +1 显示偏置。参考比较要求真实坐标/形状一致，取消插值及图像平铺“对齐”；ASC 写回在读取前拒绝同路径、解析别名或硬链接覆盖 RAW。
- **维护工具**：批量导出使用新证据目录、实际极性、公共校准约束和正确失败退出码；缺头锚点明确未知。质量脚本覆盖维护脚本；新增 wheel 集合/字节/来源检查及 CI 配置，避免发布包遗漏或夹带文件。本轮未运行托管 CI。
- **真实科学验证**：9 对 RAW/ASC 与真实深度 TIC 回归 **8/8**，008 全 410 cycle 对厂商 DAT TIC 一致。最终 `report_release_real/` 的真实 008 四个报告窗口在两种渲染中均与独立事件曲线逐 cycle 相等；80 个抽样周期的四窗总计数为 **4,642,736 / 3,942,593 / 687,716 / 537,687**，8 张体积图在 HTML 各出现一次。另一个完整 410-cycle 窗为 **1,226,712**；Qt worker 在未校准及自动→手动复合校准两种状态下抽取 5 个周期，各 **12,390** counts，与独立曲线逐值相等。009 辅助导出与厂商全部 **14,685** 对照通道的计数与已写质量值相同；整导出 **17,998** 行、**1,445,305** counts，不与 UI 显示范围 **1,439,463** counts 混用。验证读取的 RAW/厂商文件哈希未变。
- **最终质量**：`scripts/quality.ps1` exit **0**，compileall 与 Ruff 通过；Python **2244 passed / 7 skipped / 45 warnings**（866.59 秒），其中原生 Windows Qt **492/492** 无跳过；Node **315/315**。5 项因可选 Torch 未安装、2 项因 Windows 符号链接权限跳过，不算作通过。验证前、后及交付时 **432 个**产品、测试、脚本及构建元数据文件 SHA256 一致。`pip check` 无依赖冲突；`git diff --check` 无空白错误（保留 Windows 换行提示）。
- **浏览器**：独立 Edge 主套件 **91/91**、受控合成模型重试 **3/3**、深度报告 **2/2**，零未捕获页面异常，12 张代表截图已查看。报告路径冻结后受影响的深度报告及表面/人工审阅报告另复验 **10/10**，4 张截图已查看，6 个相关源码前后哈希一致；属于重复流程复验，不与前 96 项相加当成独立功能数。 主套件保留 71 次已取消请求记录（64 SSE、7 被替换谱图请求），服务日志有 Windows 连接重置，不能宣称网络/日志零错误。早期 `web_final/` 的 **84/4** 由缺格式夹具、未配置真实/受控模型场景造成，证据原样保留。
- **发布包**：最终 `package_delivery/` wheel 从仓库外独立工作目录安装后 **47/47** 通过；**191 个**产品文件（156 Python、35 资源）与当前源码逐字节一致，运行前后再次核对一致。SHA256 `04a0aa4bdb5770e388151cef6deb890c99c2c5cd72dd69de123549fd3511e265`。复用现有科学依赖，不代表全新依赖环境重建；独立测试服务已清理。`package_final/` 与 `package_release/` 是被后续修复取代的中间包，不作为最终包。
- **开源生态**：完成 [21 个项目、78 项官方来源的证据与采用矩阵](OPEN_SOURCE_ECOSYSTEM.md)，覆盖 SIMS/MSI、标准格式、数组存储、可视化及工程工具。已落实可检查的坐标契约、有界任务、完整缓存身份和打包门禁。优先后续试点限定 imzML 互通、独立 reader 对照、插件验证等级、科学不变量与性能历史；Zarr/Dask 等需先解决轴/单位/块访问契约和版本兼容，再做基准比较。本轮没有盲目升级或增加重型依赖，也未声称上游算法已经本项目验证。

**未验证与剩余边界**：本轮本地模型端口 1234 拒绝连接，真实 `candidate_review` / `llm_actions` 未跑；受控 HTTP 回复不替代真实模型。可选 Torch、Windows 链接权限的跳过以最终质量明细为准；未验证真实 XPU，未重建全新科学依赖环境。报告已实际生成 HTML/PDF/PPTX，本轮目检体积 PNG 和浏览器，不冒充整份 PDF/PPTX 逐页验收。深度界面检测对单阶跃可返回三个相邻候选（`depth_interface_deferred.json`），尚需科学方法验收；候选数不可当真实层数。Python 完整环境锁、磁盘数组后端和大型控制器拆分按维护文档列出的验收条件后续推进。

**运行状态**：8876 在本轮检查时没有监听。尝试以正式隐藏启动器恢复该预览被自动审批拒绝，工具只返回 `blocked by policy`，未给出具体原因；未恢复用户预览，也未改变本地模型服务。

本节证据统一位于 `.validation/maintenance_20260926/`；`acceptance_summary.json` 汇总最终结果，`science_audit.md`、`desktop_audit.md`、`web_browser_audit.md`、`harness_audit.md` 与各覆盖账本给出审阅范围、风险和来源。中间轮次、失败与最终结果分别保留；`quality_qt_route_failure.*` 记录完整门禁发现的非 RAW 路由回归，修复后保留原断言并补齐格式入口测试（61/61 聚焦通过），最终全量结果单列；下方旧章节仅代表各自日期，不能代替本轮验证。

## Web 谱图工具与独立子谱（2026-09-08，后续）

完成前一阶段留下的谱图工具与子谱 Web 入口；本节证据与下方各次历史验收分开。

- **质量与同位素工具**：欢迎页无数据也可计算平直分子式，使用现有核心的中性单同位素约定；限制 160 字符、512 原子，拒绝电荷、括号、零原子及非法元素。明确 ±2.2 Da、8 个卫星标记的截断范围及缺同位素表元素。理论叠加需显式点击，可独立清除；按当前窗口观测强度缩放，无信号时以最强标记为 1 示意。不会生成实测计数或改写峰表。修复抽稀遗漏端点导致误禁用及弱标记越出图框。
- **参考库候选匹配**：异步任务使用完整来源总谱、已知极性和实际容差，发布候选、匹配质量、参考文件、输入数组 SHA256 和操作记录。缺库、全部不可检索、部分解码失败与正常无匹配分别说明；候选相似度分数不代表鉴定概率。逐文件检查取消，底层正在进行的单次匹配结束后拒绝取消结果。旧来源使用弱引用，换文件或清空后不继续占用旧立方体内存。
- **独立子谱**：当前显示总谱只裁切质量区间，保留其校准轴；原始立方体模式提供像素/半开 ROI、单个/全部周期及 sum/mean。原始粗网格与校准高分辨轴明确区分，均值分母为像素数乘周期数，分块 Float64 累加。独立预览最多约 4,000 点；完整 CSV 以 17 位有效数字保存每一 bin，审计 JSON 保存参数、计数、来源和校准信息。导出绑定精确结果 ID，取消、切换数据/标注/视图及关闭后拒绝迟到结果。
- **图表与交互**：均值保留小数和真实单位；其对数轴支持小于 1 的强度，零值绘在显示下界。两种工具均有重试、取消、焦点循环、滚动和中英双语。Node 行为回归覆盖提交期间取消、读取/下载超时、对象身份变化、错误结果编号、源数据不变等边界。
- **真实 009 科学证据**：隔离加载并真实自动标注得到 **265,359 bins / 1,439,463 counts / RMS 11.566004228 ppm**。本地 CAS 库共 926 谱，493 个正极参考全部解码与检索检查通过，返回 10 个相似候选；原 RAW、立方体、质量轴、标注及峰编辑状态均未改变。质量/同位素与真实匹配 **5/5**；另一隔离子谱流程 **3/3**，ROI `[70,123) × [34,109)`、m/z 25–30 保留 **345 counts**，sum/mean 的 CSV 每行与独立 NumPy 切片运算相等。证据 `real_spectral_tools_final/` 与 `.validation/subspectra_20260908/real_009.json`。
- **实际浏览器**：原有与新增流程合计 **83/83**；最终提示文字更新后新功能复跑 **13/13**。公式无数据计算、理论叠加/清除、真实 CAS、显示谱精确裁切、ROI/均值、CSV/audit、失效结果、中英 1440/390 px 与焦点通过，截图已目检。默认深度 RAW 夹具实际走流式，仅验证总谱裁切及 dense 禁用反馈；浏览器 ROI 数值证据用可实际载入的表面立方体，真正多周期 dense 数值由 Python 夹具验证。另在用户现有应用浏览器的真实 009 页面计算并叠加 Ga，目检后清除叠加并复位。
- **最终完整门禁**：`scripts/quality.ps1` exit **0**；compileall、ruff 通过，Python **1975 passed / 7 skipped / 45 warnings**（733.19 秒），其中原生 Windows Qt **461/461**；Node **314/314**。最终门禁前后 **414 个**产品、测试、脚本及构建元数据文件 SHA256 一致。5 项因可选 Torch 未安装、2 项因 Windows 符号链接权限跳过，未算作通过；真实 XPU 未在本轮验证。最终证据 `quality_final.log` / `quality_final.xml` / `acceptance_summary.json`；较早的 `quality.log` 为提示补充前的另一次通过记录，不能替代最终证据。
- **最终安装包与依赖**：新 wheel 从源码目录外安装并实际运行 **45/45**，HTTP 静态资源、CLI 入口、新 API 路由与无数据公式计算可用；全部 **190 个**产品源码/资源逐字节相等，见 `package_final/`。`pip check`、`git diff --check` 及文档/入口检查 **13/13** 通过；构建使用隔离环境，没有给产品虚拟环境安装额外构建依赖。
- **运行恢复**：开始运行复核时 8876 已拒绝连接；用正式隐藏启动器恢复、重新打开原 009 并自动标注，计数与校准保持一致。现有应用浏览器已刷新，新入口可用，原始文件未改动，未向用户服务灌入合成测试数据。证据 `runtime_before.json` / `restored_runtime.json`。

本节未改变 RAW 解析、校准拟合、事件深度算法或 CAS 解码核心；未实现通用一维谱算术及跨样品比较，也不把参考候选当作经验证的化合物身份。以上短路径以 `.validation/spectrum_workbench_20260908/` 为根。首轮浏览器发现欢迎页入口缺失并已修复；深度夹具的 dense 断言改为遵循真实流式能力，早期失败记录 `web_01/` 保留；通过结果见 `web_02/`、`web_final/` 与 `web_release/`。

## 稳定性、Web 功能与交互补全（2026-09-08）

按用户选择同时推进启动可靠性、缺失功能和操作体验。下方历史审计保留原日期与证据；以下是本轮新增内容。

- **启动器**：新增应用身份健康检查，校验协议和实际源码目录，拒绝无关 HTTP 服务、错误响应和其他项目目录。启动子进程带 `--no-browser`，健康后只打开一次页面；失败提供日志和明确反馈。使用独立随机端口验证实际隐藏启动、复用、关闭、重启，未操作用户已有服务。证据 `.validation/startup_followup/`。
- **Web 多变量分析**：成像页可选择 PCA / K-Means / MCR、分量或聚类数、周期；显示结果图、定量摘要、参数及来源。复用核心算法，不改变输入立方体。原始读入质量轴与显示校准轴明确区分；流式数据和超过资源限额的输入明确拒绝。任务取消、代次变化和晚到结果受门禁保护。
- **人工峰编辑**：修改标签、分子式和积分窗，添加/删除、待复核/已复核、撤销/重做、审计 JSON 导出；使用 PeakList / PeakEditHistory，保留原检测强度、面积和候选证据。版本冲突不自动重放编辑；校准代次冲突重载全部科学视图。编辑使旧窗口、三维和报告失效，任务编号不因清空缓存而复用。
- **当前峰表报告**：已有人工编辑时导出当前快照及完整编辑审计，原自动检测证据单独保留；不重新检测或标注。支持已应用自动/手动校准与未应用校准的明确说明，零峰表可导出。实际 PDF/PPTX 共 5 页已渲染目检，无页面越界；另实际生成 not_applied/skipped 两种报告，HTML/PDF/PPTX 均成功。
- **AI 候选复核**：所选峰的确定性候选与模型意见分别展示，空偏好、重复质量和不支持候选明确处理；仅允许显式进入人工编辑器。新增 generation 和峰编辑版本保护，切换数据/选峰、关闭、取消后拒绝旧建议。实际本地 `qwen3.8-27b-uncensored-hauhaucs-aggressive-mtp` 浏览器复核通过，原峰表与谱图逐值不变；与受控 HTTP 回复证据分开。
- **实际浏览器**：PCA/K-Means/MCR 与中英窄屏验证通过；人工编辑、撤销重做、拒绝非法公式、审计、添加删除、当前峰表报告和窄屏通过；真实模型复核和显式编辑导航通过。证据 `.validation/followup_20260908/web_features_01/`（保留一个测试输入超范围失败）、`web_features_02/`（7/7）、`web_review_live_01/`（3/3）及 `candidate_review_browser/`（明确受控回复）。
- **最终质量门禁**：完整 `scripts/quality.ps1` exit **0**；compileall、ruff 通过，Python **1818 passed / 7 skipped / 45 warnings**（486.29 秒），其中原生 Windows Qt **461/461**，Node **204/204**。前后 **401 个**产品、测试、脚本及构建元数据文件 SHA256 一致。5 项因产品环境缺少可选 Torch、2 项因 Windows 符号链接权限跳过，未记为通过；原独立 CPU Torch 回归见下方历史段落，真实 XPU 未验证。`pip check` 与 `git diff --check` 通过。完整证据 `.validation/followup_20260908/quality.log` / `quality.xml` / `acceptance_summary.json`。
- **最终独立服务与包验证**：新进程下执行 Web 原有流程、手动校准、峰编辑、多变量、双语响应式和真实交互，共 **72/72**，见 `web_final/`；真实本地模型浏览器 **3/3**，受控模型 UI 证据单列。新 wheel 从源码目录外安装运行 **38/38**，全部 **184 个**产品源码与资源文件逐字节匹配，见 `package_delivery/`。
- **运行恢复**：原 8876 服务后续检查已停止响应，使用修复后的启动器恢复；重新打开原 009 文件并自动标注，**1,439,463 counts** 与 RMS **11.566004228 ppm** 保持，人工编辑数为零，新端点可用。已在应用浏览器显示 `http://localhost:8876/`。自建测试服务均关闭；未修改真实 RAW 文件。恢复证据 `restored_runtime.json`。

本轮未改变 RAW 解析、校准拟合或事件深度算法；原真实仪器与厂商对照证据继续适用其原限定范围。此前阶段结束时，Web 谱图工具、子谱图、多样品对比仍为后续候选；谱图工具与子谱已在本文件顶部的后续阶段实现。

## 全功能审阅与实测（2026-09-07，第二轮）

本轮按 **63 项功能**建立 Web / Qt / CLI / Python 核心 API 验收映射，发现并修复了上一轮主流程测试未覆盖的科学计算、界面状态与导出问题。测试存在、mock 通过、真实模型调用和真实仪器数据对照分开记录；不以有限测试宣称任意输入均无缺陷。

- **最终完整门禁**：`scripts/quality.ps1` exit **0**；compileall、ruff 全通过，Python **1672 passed / 7 skipped / 45 warnings**（457.46 秒），Node 行为回归 **149/149**。其中 Qt 原生 Windows 测试 **461/461**，无回调异常或跳过。前后 **383 个**产品/测试/脚本及构建元数据文件 SHA256 一致。最终日志为 `.validation/full_audit/quality.log` / `quality.xml`，中断及早期记录另存，未冒充本次通过结果。
- **跳过明细**：5 项可选 Torch 测试在产品虚拟环境未安装 Torch，已在独立 CPU Torch 环境另跑 **5/5**；真实 XPU 硬件未验证。2 项 Windows 符号链接测试因系统权限跳过，未计为通过。`pip check` 和 `git diff --check` 通过。

- **科学结果正确性**：修复完全越界 ROI 的负索引绕回、共识峰窗漏掉输入峰、跨组标签重名覆盖计数列、单 bin 图像崩溃、常量 PCA 的 NaN、t-SNE 退化输入导致解释器异常，以及归一化舍入误差生成假组分。共用校准核心拒绝重复/非有限/非正及欠定锚点；可选 XPU 的 PCA 总方差、K-Means inertia/初始化与随机状态修正。
- **Qt 交叉流程**：RGB、图像运算、条带、线扫描及 ROI 使用当前周期。归一化、质量过滤、裁剪和校准会退休旧分析/标注任务；真实 PCA/K-Means/MCR 晚到结果不能回写新数据。修正 napari 轴标签大小，测试配置逐项隔离。
- **Qt 最后实测修复**：H5/NPZ 操作单独记录体文件来源，不再继承同时打开的 RAW 修订；深度曲线末端与体视图轴标签完整显示。头信息对话框适配屏幕并提供滚动。历史记录重建时阻断中间选择信号，修复真实操作中的回调异常；测试门禁捕获 Qt 回调异常，避免只打印错误却判为通过。
- **Web 状态与证据**：修复选峰/取消选峰、双击导航和语言重挂载的同步；LLM 匹配按最近的已验证质量，表面数据的深度动作明确禁用。ROI 框在完成后保留，比例尺增加对比度；文档语言与 UI 切换同步。无效谱图范围和周期返回明确错误。
- **标准 imzML**：支持 continuous、未压缩、二维配对文件，解析标准 external CV、referenceableParamGroup、UUID、坐标和极性；拒绝截断、冲突、重复坐标、不同质量轴及不支持格式。修复全新进程中仅注册 RAW 读取器的启动缺陷。谱图与成像可用，PHI 校准/标注/深度/自动报告在提交前做格式门禁。物理像素尺寸没有证据时保持未知。
- **CLI 与包**：修复 JSON 被 CSV 提示和第三方插件 stdout 污染、显式缺失批量输入被丢弃、self-time 排名错误。重装当前目录的 editable 入口，解决迁移后仍指向旧路径的控制台启动失败；依赖版本未改变。
- **报告**：PDF/PPTX 保留完整摘要和全部 warnings，长中文路径换行、PPTX 摘要自动分页，图像按可用宽高等比放置。三套真实/合成结果和长文本压力报告修复后共 **46 页**逐页渲染目检，无裁切或形状越界；6 张 HTML 桌面/窄屏截图无缺图或横向溢出。原报告与科学图片未改写。
- **后台报告线程**：真实 Qt 批量任务曾在工作线程创建 napari/Qt 画布而阻塞；现后台报告使用独立 Agg 画布，不改变主窗口的绘图后端或样式，napari 增强只在 GUI 线程执行。体投影补齐 XZ/YZ 坐标，深度维标明采样位置索引；PDF 长图注完整折行/分页。两份实际报告批量完成，耗时约 21 秒、1018 次界面心跳、0 警告；峰积分 CSV 和跨样品归一化结果独立对值通过。证据 `qt/remaining-batch/`。
- **真实本地 LLM**：修复单项 JSON 丢失、转义及嵌套解析、错误极性/同位素/自然语言被误认作可验证公式。实际本地 27B 模型的正/负极建议、单峰复核成功，逐项质量重算，原始数据及确定性标注不变。排队取消、换样本、运行中取消均拒绝失效结果；不会声称已取消底层模型正在执行的推理。
- **独立复审补漏**：Web 未标注的多周期内存数据总谱现在累计全部周期，独立双周期夹具从错误的 3 counts 修正为 73 counts，单周期成像不变。LLM 对未知或缺失极性保持质量未验证，不再默认正极；空模型输出明确失败，保留描述并允许重试。上述边界由确定性夹具与受控模型回复回归，和真实模型证据分开记录。
- **001 / 009 校准证据**：001 的前 5 个质量 bin 位于 sqrt 变换无效分支且计数为 0；仅在强度证据确认全空时排除，保留原始范围、单列有效范围并警告，**1,457,737 counts** 不变。有任何真实信号则拒绝。001 浏览器默认 9 锚点预览/导入导出/应用/刷新/恢复全部通过。009 不排除 bin，**1,439,463 counts** 与原自动质量轴保持逐值一致，RMS **11.566004228 ppm**。
- **XZ 方法边界**：旧正极列表将错误质量当 exact 校准目标，现已移除；未获验证的正极/未知极性自校准明确拒绝，核心调用可接收独立验证的显式校准。修复空搜索窗制造假锁峰。真实负极 013 的系数、9 锁峰和 RMS **84.29081285 ppm** 保持不变；I 截面曲线对厂商全图曲线 **r=0.9990692643**，这是形状对照，不是绝对计数相等。

| 功能范围 | 入口与本轮证据 |
| --- | --- |
| 启动、环境、CLI、wheel | 七个 CLI 子命令，42/42 子进程场景；最终 wheel 从源码目录外启动，36/36 运行检查，176 个源码/资源文件逐字节一致；`cli/`、`package_delivery/` |
| 谱图、校准、峰表、QC | Web/Qt/CLI；真实正/负极 RAW、手动恢复、编辑与来源追踪；`web/`、`qt/`、`science/` |
| 成像、RGB、ROI、图像工具 | Web/Qt；当前周期实值、原生双击和画布、Qt 控制器工具与导出；`web/`、`qt/` |
| 深度与 RAW 三维 | Web/Qt；事件精确积分、真实正/负极、MIP/ISO、窗口替换、相机；`web/`、`science/` |
| H5/NPZ、XZ、网格与视频 | Qt；双通道实际打开与投影、负极 ADAD 截面、实际 PLY、6 帧 MP4 编码并解码；`qt/` |
| PCA/K-Means/MCR、预处理、批量 | Qt 与共享核心，含真实算法和结果生命周期；t-SNE/UMAP 为 Python 核心 API，无界面入口；`science/`、`qt/` |
| PDF/PPTX/HTML 与图片导出 | 实际结果生成、LibreOffice 私有配置渲染、逐页检查；`reports/qa_final.json` |
| 本地模型建议与复核 | Web 建议与 API-only 复核；真实推理见 `llm/live_api.json`，真实浏览器应用深度窗见 `web/llm_live_01/` |
| 插件 | pyimzML、matchms、pyOpenMS 实际小样例；R 版本/健康探针。pySPM 缺少真实厂商正向样本，候选插件保持默认禁用 |

以上短证据路径均以 `.validation/full_audit/` 为根。完整逐项矩阵为 `acceptance_matrix.md` / `.json`；最终完整质量结果和跳过原因见 `quality.log` / `quality.xml`。最终后台报告另有 **22 页 PDF + 24 页 PPTX** 实际渲染检查与 **5 页**长图注压力检查，区别于前述早期 46 页。最后 9 个命令入口（溅射率、侧栏/结果、体文件、视角存取）实际检查 **9/9 通过**，见 `qt/final-command-gaps/`。

XPU 五项数学回归另用独立 CPU Torch **5/5 通过**，不等于真实 Intel XPU 设备验证。死时间参数只记录，尚未对数据自动应用校正；H5/NPZ 不属于 Web 完整质谱导入。

本轮在线 LLM 证据的实际模型标识为 `qwen3.8-27b-uncensored-hauhaucs-aggressive-mtp`（本机已有模型），不是下面 2026-08-26 历史段落所述的官方模型版本；旧模型结果不能与本轮混用。

## 接手待办完整实施与验收（2026-09-07）

首批审计列出的异步状态、同数据集请求顺序、降级原因、Web 手动校准、可复现 E2E 和响应式 QC 已落实。以下为本次实际实现及验证范围，历史段落保留当时结果。

- **任务与连接**：提交期间取消、快速连续打开、SSE 退回轮询、有限重试/超时、视图卸载、RGB/深度/体数据/LLM 旧响应、浏览器存储异常均有行为回归。每类派生操作以提交顺序保留最新意图；特殊加载提示持续保留，未验证 RAW 的科学入口明确拒绝。
- **Web 手动校准**：原始高分辨 √m 总谱上的参考编辑、残差预览、应用、恢复、JSON v1 列表导入导出均接入确定性管线。重复应用不叠加，导入保留观测值并要求重新预览；自动/手动校准成功后使旧缓存、后台任务和报告失效。刷新已有会话保留当前校准，只有明确尚无标注时才自动分析。
- **积分一致性**：当前自动/手动拟合将显示窗口逆变换到原始质量轴，并处理浮点边界。Web 深度曲线与三维显式窗口按 RAW 事件积分；三维不再将相邻粗网格信号带入窄窗。API 同时发布显示窗、来源窗、积分方法和深度显示偏置。二维图像仍为直方图积分，其网格精度边界明确保留。
- **QC 与显示**：校准前偏差和拟合残差分列并标明符号/单位，缺失证据不由 JS 猜算；告警双语。窄屏面板堆叠、长表格内部滚动，谱图刻度随像素宽度调整。状态栏总计数使用完整源谱计数，独立于裁剪与抽点；静态资源要求重新验证，避免升级后新旧前端混用。
- **报告**：手动校准报告导出当前谱、PeakList、候选、参考峰、系数、操作历史和 SHA256，以及 HTML/PDF/PPTX。明确限定为当前手动谱证据，不静默重新自动校准；合成与真实 009 的 PDF/PPTX 均已渲染目检，修正新报告摘要在 PPTX 上的溢出。
- **真实 RAW 证据**：009 的 6 个自动参考峰经 Web API 手动重放，质量轴逐值相等，RMS **11.566004228 ppm**，完整谱计数 **1,439,463**，缩放/抽点前后总计数不变；报告保存的校准与当前状态完全一致，恢复返回原标注。008 的 7 个抽样周期中，26.5–27.5 原始质量窗三维体素总计数与事件级深度曲线逐值一致，即使指定仅 2 个粗谱 bin 仍保持准确。此处不是逐离子厂商窗口一致性声明。
- **浏览器证据**：锁定 Playwright + 本机 Edge 的六组完整流程 **25 passed / 0 failed**，包括手动应用后刷新保留整份峰表与 generation、恢复、总计数不随缩放变化、三窗合批、ROI/RGB、真实 API 报告和 MIP/ISO 非空渲染。取消/断线场景使用明确标注的可控传输注入；后端取消另由 Python 测试覆盖。独立 CUA 验证真实 009 的手动预览、应用和 QC；390/438/1440 px 布局检查无页面横向溢出，谱图刻度和报告页面已目检。
- **最终质量门禁**：完整 `scripts/quality.ps1` exit 0，compileall + ruff 通过，**1412 passed / 2 skipped / 45 warnings**（371.31 秒）；最后一批前端修复后独立重跑全部 Node 行为测试 **115/115 通过**。文档/入口检查 **13/13 通过**，`pip check` 无依赖冲突，`git diff --check` 通过。日志为 `.validation/takeover_delivery_quality_20260907.log`、`.validation/takeover_delivery_web_unit_20260907.log`。
- **复现入口**：`npm ci`；`scripts/test_web.ps1 -StartServer`。脚本、合成夹具和依赖锁已纳入版本管理，CI 配置包含 Web E2E 与证据上传；本次未向远端提交或运行托管 CI。
- **证据文件**：`.validation/takeover_manual_real_20260907.json`（附 `.py` / `.log`）；`.validation/manual_real_render/`；`.validation/web_e2e_takeover_release_v2/results.json`、`trace.zip` 与截图。首批真实 RAW/厂商 TIC 证据仍保留于下节。
- **剩余边界**：不声明所有厂商格式已验证；二维网格积分、手动报告的谱分析范围、模型候选不确定性仍适用。若 mutation POST 的响应本身因网络故障丢失，未知任务需重新读取当前修订确认，尚无请求幂等协议，不承诺恰好一次提交。Qt 独有的多变量交互、谱图运算和峰编辑历史迁移不属于本次审计待办。

## 接手审计与首批修复（2026-09-07）

- **基线证据**：修改前完整 `scripts/quality.ps1` 通过（1209 passed / 2 skipped）；`pip check` 无依赖冲突。这仅说明原有检查通过，不等于所有用户流程已覆盖。
- **加载事务**：原流式载入会提前替换数据集、吞掉取消信号，且旧任务可将 A 的谱图写到 B 数据集或已清空状态。现先在局部构建结果，发布时加锁检查取消与请求顺序；API 在入队前预留请求序号，失败/取消保留原数据，`clear()` 使在途加载失效。
- **派生结果发布**：标注、深度、窗口曲线、三维与报告在最终写入处统一检查取消及数据集代次；三维编码和曲线转换完成后才检查并原子发布，防止转换期间切换数据集后回写旧结果。
- **深度缓存**：缓存复用同时匹配标签与精确上下界，响应附带窗口证据；同名离子改变积分范围会重算。非法、非有限或同一请求中重名的窗口在启动任务前拒绝。
- **真实数据发现并修复**：008 的精确窗口积分遇到跨周期 guard 事件和通道过滤组合时，原实现只扩展时间数组、未扩展坐标数组，导致布尔索引长度不匹配。现同步拼接三组数组；新增合成回归与真实 RAW/TOF-DR 对照测试。
- **真实证据**：008 经 Web API 完成流式加载与窗口积分，410 个周期的 TIC 与 `008_TOF_Pos_Sample_led-Sapphire~pb1.dat` 逐值一致；68.5–69.5 窗计数 23,906,763，26.5–27.5 窗计数 1,226,712，API 去除既有显示基线 `+1` 后与确定性管线逐周期一致。相同请求命中缓存，同标签改变范围启动新任务。后两个窗口未在本轮与厂商各离子曲线逐点对照，不能据此宣称逐离子厂商一致性。
- **不支持 RAW 的降级路径**：修复把 `SpectrumDataset` 嵌套当作元数据导致的异常；仅提供元数据，不声明格式已被科学验证。
- **浏览器冒烟**：独立本地实例载入 009，自动标注后显示 CAL 11.6 ppm；TIC 图像 256×256，计数 1,439,463、最大值 38，QC 锚点与排除原因可见。当前窄侧栏视窗布局仍拥挤，本轮未做全尺寸响应式或完整 Web E2E 验收。
- **最终门禁**：完整 `scripts/quality.ps1` exit 0，compileall + ruff 通过，1237 passed / 2 skipped / 45 warnings（324.81 秒），本轮新增 28 项回归测试；`pip check` 无依赖冲突。未重跑完整 Web E2E。
- **本轮验证产物**：`.validation/takeover_real_depth_20260907.json`、同名 `.py` / `.log`，以及 `.validation/takeover_quality_20260907.log`。
- **当时的后续优先项**：前端异步状态与断线恢复、可复现 Web E2E、Web 手动校准、同数据集请求顺序及特殊降级警告。以上已在本页顶部的完整实施批次处理；首批本身不是全产品审计完成声明。

## 交接快照（2026-08-26）

**一句话**：功能完整的 PHI nanoTOF RAW 本地 AI 分析平台（Web UI 主推 + Qt GUI + CLI + 本地 LLM 顾问），全量测试绿；深度曲线已实现事件级精确积分并经官方导出对照验证。

- **运行**：Web UI 双击 `launch_tof_sims_web.vbs`（或 `python -m tof_sims_studio serve`）；Qt GUI `python -m tof_sims_studio`；CLI `analyze <raw> --out <dir>`；质量门禁 `powershell -ExecutionPolicy Bypass -File scripts\quality.ps1`。
- **测试**：`NUMBA_DISABLE_JIT=1 ./.venv/Scripts/python.exe -m pytest`（Qt UI 回归需窗口模式，约 5 分钟）；Web E2E `node .validation/web_e2e/audit.mjs [raw]` + `edge.mjs`（先启动 serve；无头 Edge）。
- **测试基线**：1211 项收集，最近一次全量 1209 passed / 2 skipped（2026-08-26，窗口模式）。
- **git**：main 分支，工作树干净；`.validation/` 为 gitignored 验证产物目录。
- **LLM**：LM Studio（端口 1234）+ 官方 Qwen3.8-27B-Q4；启动 `lms server start` + `lms load <model> --gpu max`。Web 峰表「✦ 启用AI辅助分析」。
- **别踩的坑**（完整表见 `docs/HANDOVER.md` §3）：FastAPI pydantic 模型必须模块级；store.set 跨视图事件先 view 后 payload；WebGL R32F+LINEAR 需检测扩展；LM Studio chat 接口不透传思考参数（用空 think 预填的裸补全）；LLM 报的 m/z 必须重算。

## Web UI（2026-08-23 迁移完成）

- **架构**：`server/`（FastAPI，Qt-free：任务 API + SSE 进度/取消 + /reports 静态服务）+ `web/`（无构建原生 ES Modules 前端）。科学核心 `core/`+`pipeline/` 零复制直接复用；Qt GUI 保持不动，双前端共存。
- **7 视图全实现**：谱图（canvas 缩放/平移/logY/整数标注/积分窗）、峰表（排序/饱和琥珀格/候选面板/选中联动）、成像（TIC/窗口离子图/色图/色标/比例尺/ROI 拖选统计）、深度（流式 summary + 多曲线 + nm 轴 + 界面检测）、三维（WebGL2 raycaster：MIP + 等值面 + 轨道相机）、QC（校准摘要/锚点/排除锚点）、系统（能力矩阵/插件健康）。顶部「生成报告」跑 `run_auto_analysis`，HTML 报告经 `/reports/` 直达浏览器。
- **数值对照（真实数据，与 Qt 版逐位一致）**：009 校准 RMS 11.6 ppm（Qt 同值）、TIC 离子图 Cts 1,439,463 / Max 38 / 2.34 µm/px（Qt 同值）、Ga 窗口积分 577,487；003 深度 53 周期流式 + 界面检测（cycle 2/9）。
- **E2E 自审**：`node .validation/web_e2e/audit.mjs [raw]`（Edge headless + playwright-core，免下载）。009 全流程 13/13、003（深度+3D+报告）14/14 全绿；截图 `.validation/web_audit/e2e_*.png`。
- **迁移中修的真 bug**：① 标注 job 运行时用户打开新文件被静默丢弃（改为打开先协作取消再执行）；② 报告目录名含 `#` 时 URL 未编码 404；③ 峰表 cycles 显示取错维度。
- **尚未迁移到 Web 的 Qt 功能**：交互式手动校准、多变量（PCA/KMeans/MCR）、谱图运算/化合物 ID、RGB 叠加、峰编辑 undo/redo、校准列表 Save/Load、子谱图派生。
- **深色主题打磨（2026-08-24）**：设计系统 v2（深色科学仪器主题、共享 canvas 主题令牌、toast 通知、顶部任务 shimmer、状态栏 spinner）；全图表深色化（谱线辉光、色标、比例尺）；3D MIP 加感知 gamma 提升稀疏体积可见性。自审修复：CSS display 覆盖 hidden 属性导致进度条常显（`[hidden]{display:none!important}`）。英文模式全视图目检通过；边界 E2E（`.validation/web_e2e/edge.mjs`）：坏路径 toast/数据集不变/空闲进度隐藏/任务取消/最近文件/语言持久化 10/10。

## Web UI 操作逻辑优化（2026-08-25）

四数据集（009/003/001 负极性/015）全流程自审后落地：

- **峰表派生动作按钮**：选中峰的候选面板顶部新增 离子图/深度曲线/三维 三键直达（切换视图即自动以该峰积分窗生成），对齐 Qt 版 Ctrl+M/D/Shift+3 的峰优先工作流。
- **峰表行点选不跳转**：单击仅选中（刷新候选面板与动作按钮），双击才跳谱图——翻阅长表不再被强制切页。
- **谱图 go-to m/z**：工具栏输入质量数回车即居中缩放（窗口=全谱 6%），并按窗口重取谱图数据。
- **RGB 三通道叠加**：成像视图新增 RGB 模式，R/G/B 通道从最近选峰历史分配（各自独立归一化），画布侧带通道图例与计数，对齐 Qt RGB overlay。
- **成像视图选中峰优先**：进入视图时若已选峰则直接加载其窗口离子图（原来总是 TIC）；深度数据集无立方时给出友好指引 + "前往三维视图" 链接（原来裸报错）。
- **深度曲线清除按钮**： Profiles 工具栏一键清空叠加曲线。
- E2E 审计扩展到 17-18 项检查，四数据集全绿（001 负极性 17/17、015 17/17、009 17/17、003 深度 18/18）。

## 钙钛矿深度数据实测与精确窗口积分（2026-08-25）

用 `cross-section/raw/016_Neg_5_T2.raw`（487MB，负极性，186 周期）全流程实测并与官方 `~pb1.txt` 导出逐列对照：

- **发现并修复科学正确性问题**：交互式深度曲线此前基于 summary 的 500-bin 粗网格（0-1850 amu 全谱下每 bin ~3.7 Da），窄积分窗在低质量端整 bin 吞并邻物种——PO2⁻ 曲线与官方相关性为 **-0.09**。新增 `pipeline.summarize_depth_windows`（一次流式扫描、事件级、任意多窗口、排序无关的逐事件质量掩码），`POST /api/depth/curves` 批量端点（缓存命中同步返回）。
- **修复后对照（T2，派生窗）**：Ag⁻/InO⁻/I⁻/Br⁻/PO2⁻ 比值 1.11-1.28、r 0.966-0.999；PbI₂⁻/PbI₃⁻ 形态 r>0.999（比值 ~0.44 属同位素包络只含单同位素峰，官方窗口覆盖全包络）；C2NH⁻/C2N⁻ 差异源于 36 mDa 内 CNO⁻ 干涉不可完全分辨 + 官方窗口宽度未公开，已记录为已知边界。
- **负极性标注首次实测**：5057 峰，CAL 21.6 ppm；I⁻ 强峰死时间偏移 ~600 ppm（与 Ga⁺ 同类），深度曲线需用观测峰心（UI 的峰表派生窗正是如此）。
- **UI 对齐官方深度视图**：Profiles 新增 **Log Y（默认开，对齐 TOF-DR）**、**快速添加 m/z ± 窗口**（任意质量直接出精确曲线，不依赖峰表）、曲线合并泵（排队窗口合并为一次 RAW 扫描）。
- 已知边界：TIC 逐值 parity 在 016 上不成立（厂商 TIC 口径疑似含显示通道外事件；008 上的既有 parity 测试仍为金标准）。

## 浅色主题 + 峰表多选 + 介绍页（2026-08-26，用户反馈）

- **浅蓝白主题**：应用户要求从深色主题切换为浅蓝+白配色（CSS 令牌、canvas 图表主题、3D 背景、PWA theme-color 全部同步；无深色残留）。
- **峰表多选**：峰表行单击即切换选中（可任意多选，头部显示"已选 N"）；深度视图对全部已选峰批量生成精确窗口曲线（一次 RAW 扫描）；三维/离子图使用主选峰（最后点击）。
- **派生视图加载语义修正**：表面谱（单周期）数据集进入深度/三维视图时给出明确指引文案（"需要多周期 Depth Profile 数据"），不再显示通用空态；此前用户在 009 上选峰后进深度/3D 看到"没加载"实为数据集本身无深度维度。
- **介绍页**：打开软件无数据时显示品牌 + 五步工作流卡片（打开→校准标注→多选峰→派生分析→报告）+ 最近文件一键打开（对齐 Qt 版启动页）；语言切换时保持。
- E2E：审计扩展至 19-20 项（介绍页、多选计数、多选批量深度曲线断言），四数据集 + 边界全绿。

## 本地 LLM 顾问集成（2026-08-26，Qwen3.8-27B）

- **架构**：LLM 是上下文顾问，绝不替换确定性识别引擎。本机 LM Studio（127.0.0.1:1234，OpenAI 兼容）跑 Qwen3.8-27B-Q4（A5000 24G 全量 offload）。
- **关键工程发现（已核实 GGUF 元数据与官方模板）**：模型为官方 Qwen3.8-27B（`general.name = "Qwen_Qwen3.8 27B"`，arch=qwen35）；官方模板默认 `reasoning_effort=xhigh`（极深思考，数千 token 属设计行为），且 LM Studio chat 接口不透传 `chat_template_kwargs`/`reasoning_effort`（矩阵实测全被忽略）。解决：`/v1/completions` 裸补全 + 预填空 `<think>` 块——与官方模板 `enable_thinking=false` 分支**逐字节一致**（模板第 164-165 行），单次调用 ~15 秒纯 JSON。
- **确定性质量校验层**（`server/llm.py`）：LLM 报告的每个 m/z 按化学式用 pyteomics 重算（负离子加电子质量）；实测 8 物种建议中 6 个被修正（如 PO2⁻ 65.97→62.9641 修正正确、Ag3O2⁻ 278.87→352.71），2 个原值正确——验证了"LLM 提思路、引擎保质量"的必要性。JSON 提取器跳过字符串内括号。
- **Web UI**：峰表候选面板"✦ AI 物种建议"对话框——样品描述（自动预填仪器/极性/周期/量程）→ 物种表（校验质量主显 + 模型原值对照 + 修正徽章 + 理由）→ 一键"全部添加到深度曲线"（批量精确窗口，T2 实测 8 物种一次扫描出 8 曲线）/ 单条"谱图定位"/"匹配峰表"（±0.35 内找最近检测峰并选中）。LLM 不可达时明确提示启动方式。全部输出标 provenance "llm-advised"。
- **API**：GET /api/llm/status、POST /api/llm/suggest、POST /api/llm/review（候选复核，advisory）。模型自动解析（偏好最大参数量，TOF_SIMS_LLM_MODEL 环境变量可覆盖）。
- 单测 10 项（质量校验/提取器/后处理/review 防注入/离线）；真实模型浏览器端到端验证通过（建议→校验→深度曲线闭环，零页面错误）。

## 官方对齐 UI 升级 + 3D 渲染修复（2026-08-26 下午）

对照官方 TOF-DR 截图逐项升级，自审揪出两个隐藏渲染 bug：

- **3D 视图三重修复**（本轮最重要）：① 顶点属性串扰——线框 pass 重绑 location 0 为 vec3 后，体渲染全屏三角形从第 2 帧起读线框缓冲静默消失（每帧恢复 quad 绑定修复）；② R32F+LINEAR 在无 OES_texture_float_linear 的环境纹理不完整、采样恒 0（检测扩展、降级 NEAREST）；③ 手工 inferno 多项式在中值区饱和成青色（换成与 2D 离子图共享的 256 级 inferno LUT 纹理，两视图颜色统一）。另修相机绕盒子中心轨道（原盯原点导致盒子出画）+ 盒内 [0,1]³ 线框对齐。
- **3D 默认体**：无选中峰时自动渲染 TIC 体（原来重载后进 3D 视图静默空白）。
- **官方对齐项**：顶栏当前文件名徽章（官方标题栏风格）、状态栏总计数 Σ cts（官方 Done (1.5E6) 风格）、峰表置信度色芯片（A/B 绿、C 琥珀、D 灰，官方 Peak List 风格）、图像视图官方式题注条（label (WxH) · Cts · Max）、谱图 Y 轴 Counts 标题。
- **首绘时序修复**：隐藏容器挂载后 ResizeObserver 只收 0×0 一次、转可见后无人重绘 → 离子图/深度图画布空白（rAF 等到真实尺寸再绘）。
- E2E：003 20/20、009 19/19。

## 已实现能力

### 数据导入
- PHI nanoTOF RAW（`.raw`）：完整 header（~367 字段）+ 流式事件解析；>512MB 自动降级为 metadata + 流式总谱。
- imzML（`.imzML`+`.ibd`）：Web/Qt 连续、未压缩二维 MSI 谱图/成像；标准 CV/配对校验，processed/压缩/三维 imzML 明确拒绝。
- H5/NPZ 3D 体积：Qt 三维工作区入口。
- **拖拽打开**：任意受支持格式拖到窗口即可；统一 `_open_data_path` 路由。

### 谱图与标注
- 自动锁质量校准（sqrt 模型 + RANSAC），正极 RMS ~12ppm / 负极 ~23ppm；交互式校准对话框（残差表 + RMS 品质指示）。
- **校准状态芯片**（状态栏永久）：`CAL <RMS> ppm`（绿/黄）/ `NOT CALIBRATED` / `NO CAL`。
- 噪声感知峰检测（sqrt 网格 + 抛物线峰心 + 未分辨峰合并）。
- 分子式标注：HCNO 枚举 + Seven Golden Rules + TOF-DR 碎片库 + CAS 参考谱库；同位素包络评分（searchsorted 窗口积分，215× 提速）+ 空间共定位 + 系列佐证；未匹配峰显式标记 `(unmatched)`。
- 多谱图叠加 / 多离子深度曲线叠加（可清除）。
- 框选 Peak ID（Ctrl+拖动，谱图条常显提示）。

### 成像与深度
- TIC/单离子成像、RGB 叠加、图像运算、地形条带、线扫描、**XZ 截面**（自校准 + frame-marker 分割，钙钛矿器件验证）。
- **ROI 统计**（mean/median/std/min/max/sum/像素数/面积占比；矩形 + 掩码）。
- **深度轴转换**（溅射速率→nm，用户输入）+ **自动界面检测**（阈值可达性已修复：n≥100 循环真实触发）。
- napari 2D/3D（等值面、相机预设、转盘录像）。
- **峰积分窗（TOF-DR 式 LoMass/HiMass）**：Peak 携带显式窗口或按 apex±1.5 FWHM（下限 ±5 mDa）派生；选中峰派生离子图/深度曲线/3D 体与管线离子图工件按窗口积分，无窗口信息时回退旧容差行为（不改变历史结果）。峰同时携带 RSF、成像/深度/3D 输出开关与物种颜色字段（schema v2，v1 文件兼容加载）。

### 多变量
- Qt PCA（Poisson 缩放）、K-Means（TIC 归一化）、MCR-ALS；t-SNE/UMAP 是 Python 核心 API，尚无界面入口。

### 定量与工具
- **死时间参数记录**（Qt 用户输入 ns，会话持久化，未对数据应用校正）；非扩展型 TDC 数学函数仅 Python 核心 API。
- 质量计算器、同位素叠加、Compound ID（`_run_busy` 后台线程，UI 不冻结）。
- **RAW 头文件查看器**（Tools 菜单 + 独立 `RAWHeaderViewer/` 零依赖工具）。

### QC 与报告
- QC JSON（校准 RMS/置信分布/排除锁质量原因）；**QC 可视化面板**。
- HTML（数据驱动 Methods）+ PDF + PPTX；谱图 publication 图片导出（PNG/SVG/PDF 300DPI）。
- **Build Full Report**（原 Analyze 更名）：完成后切 QC 视图 + 询问打开报告文件夹。
- 可审计结果包（manifest/provenance/warnings/路径安全）；OperationRecord + OperationJournal（崩溃恢复）+ undo/redo 峰编辑历史。

### 用户体验（2026-07-27 大改）
- 拖拽打开；加载失败弹**点名坏文件**的对话框（坏文件不进最近列表）。
- 结果面板不再每次强弹（仅错误和手动校准 Apply 弹出）。
- `Ctrl+M/D/Shift+3` 选中峰派生视图菜单化；帮助文本快捷键全部对齐，零冲突（59 动作程序化验证）。
- 流式操作真实 0-100% 进度条；`_run_busy` 后台线程 + 事件泵（compound_id 6.1s 期间 UI 泵送 193 次）。
- 空视图可操作指引；流式加载禁用项带替代路径 tooltip。
- 会话持久化（窗口几何/最近文件 8 个/溅射速率/死时间）。

### 用户体验（2026-08-18 紧凑图标工具栏）
- 新增 `ui/icons.py` 语义矢量图标库（~26 个 QPainter 绘制、1x/2x DPI、语义配色），替代此前的纯文本导航。
- 顶部命令栏改为 TOF-DR 式**图标在上、单词标签在下**的密集布局（Open/Analyze + 6 视图，每视图唯一图标）。
- 上下文工具栏加密（边距/间距/按钮高度收紧），直显命令带 14px 语义图标；溢出逻辑与 More 菜单不变。
- 依据：`docs/TOF_DR_UI_WORKFLOW_REVIEW.md`（官方 6 张截图取证）。

## 最近验证（真实运行，非离屏模拟）

2026-08-21（深夜，全屏录屏驱动 + 离子图窄窗口全零真 bug 修复）：

- 新增 `.validation/ui_full_flow_recording.py`：窗口模式全屏打开软件、加载真实 RAW 009、状态机自动走 Spectrum → Peaks → Images → Profiles → 3D → QC 全流程并录屏。抓帧用 `QWidget.grab()` 离屏渲染（屏幕抓帧会被前台其他窗口遮挡，两次录到聊天窗口后改用此方案；napari 的 QOpenGLWidget 内容在控件 backing store 内可一并捕获），imageio-ffmpeg 编码 MP4，事后按真实时长重编码播放速度。产物 `.validation/full_flow_demo.mp4`。
- **录屏目检发现真 bug**：Images 视图 Ga⁺ 离子图 `Cts: 0` 全零。根因：`SpectrumDataset.get_ion_image` 按 bin 中心落在 `[lo, hi]` 内选 bin，而显示 cube 只有 500 bin（m/z 69 处 bin 间距 ~0.30 Da），峰积分窗（FWHM 推导，0.071 Da）可能整个落在 bin 中心之间 → 空图。修复：窗口内无 bin 中心时按"bin 边（中心中点）与窗口重叠"规则补选重叠 bin；窗口本就含 bin 中心时行为不变（宽窗口路径不动）。
- 真实数据验证（同一进程内走应用真实路径）：修复后 Ga⁺ sum=580,512 / Al⁺ 35,688 / In⁺ 16,216，修复前 Ga⁺ 为 0。
- 新增聚焦测试 `tests/test_data_model.py` 2 项（跨 bin 边窄窗口补选、宽窗口行为不变）。
- **录屏目检发现真 bug 2**：首图层相机未自适应，新离子图缩在角落。诊断录屏实测 `reset_view()` 在画布隐藏（非当前标签页）时依赖 vispy GL 尺寸算出退化 zoom=0.0412。修复（`ui/napari_canvas.py`）：2D 相机改为手动几何计算（从 widget 尺寸 × devicePixelRatio 与图层 world extent 直接算 center/zoom，不依赖 GL 上下文），隐藏页添加图层时置 `_pending_fit`，`showEvent`/`resizeEvent` 拿到真实几何后补做；3D 透视相机仍走 `reset_view`。新增聚焦测试 `tests/test_ui/test_napari_canvas.py` 3 项（即时自适应、无尺寸时延迟+show 后矫正退化 zoom、show 时重适配）。
- 最终录屏 `.validation/full_flow_demo.mp4`（真实速度版 `full_flow_demo_realtime.mp4`，99.7s/467 帧）抽帧目检通过：Ga⁺ 离子图 `Cts: 580,512` 满画布、scale bar 50 µm 正确、Peaks 视图峰表+红色积分窗+候选表面板完整、QC 页实时校准（RMS 11.57 ppm，5 条校准参考峰）。Profiles/3D 段为空态属预期——009 是单周期表面数据集，深度曲线/3D 生成按钮本就禁用。
- 全量回归（窗口模式）：1141 passed / 2 skipped。

2026-08-21（晚，全模块 UI 审计 + 7 项修复 + 复检截图）：

- 用 `.validation/ui_full_audit.py` 离屏驱动真实 RAW 009 跑全流程并逐模块截图（19 张），确诊 7 项布局/信息问题，全部修复并复检截图确认（`.validation/audit_*.png`）。
- 全谱标注去拥挤过激：`plot_annotated` 的 `span*0.025`（0–150 全谱即 3.75 Da）吞掉了 2 Da 外的 ⁷¹Ga⁺ 同位素标签；改为 `min(max(span*0.008, 0.05), 1.5)`，复检截图 Ga⁺/⁷¹Ga⁺ 双标签均恢复。
- 峰表 ⚠ 豆腐块：表格字体无 U+26A0 字形，改浅琥珀底纹（#fff3cd）+ 原 tooltip（新旧两条填表路径同步）；WORKFLOW.md 说明同步更新。
- 校准对话框 Formula 列塌缩：原 Stretch 列在真实数据下被压到 21px（表头不可见）；改全列 ResizeToContents + Formula 最小 90px，复检截图 12 个参考峰化学式全部清晰。
- Peaks 候选表固定列宽 (88,66,88,66) 截断 "C2H3O+"/"-108.5"，改 ResizeToContents（Conf. 列吸收余量）。
- Profiles 空态长单行提示溢出被左表裁剪，`_show_empty_state` 统一按 58 字符折行；Profiles 曲线表无 resize mode 导致 "HiMass"→"HiMa"、ROI 列不可见，改 ResizeToContents + Curve 列 Stretch。
- QC 视图交互式分析后全 "Not available"：标注完成时若 QC 面板无报告则喂入实时校准（`{"annotation": {"mass_calibration": ...}}`，结果包报告优先不被覆盖，数据集重置后清空），状态栏芯片同步为 `QC LIVE`（中英双语）；复检截图校准摘要表 + 锚点参考表完整显示。
- 排除的假问题（审计脚本 artifact，产品行为正常）：Log Y/Expander 截图无变化（脚本直调 handler 未切换 action 态）、zh 截图未切换（语言走菜单 action）；napari 图像/3D 查看器离屏不可用属既有环境限制。
- 新增聚焦测试：`test_spectrum_log_behavior` +2（同位素标签存活/近重复仍合并）、`test_saturation_flag` 断言改琥珀底纹、`test_mass_calibration_dialog` +1（Formula 列宽）、`test_views` +1（候选列适配内容）、`test_professional_workbench_contract` +1（空态折行）、`test_depth_curve_table` +1（列宽含表头）、`test_interaction_state_consistency` +2（QC 实时喂入/不覆盖结果包报告）。

2026-08-21（早二，饱和峰 ppm 观感矛盾确诊 + 峰表 ⚠ 标记）：

- 真实数据诊断（`build_total_spectrum_summary` + `detect_peaks` + `_apply_lock_mass_calibration` 全路径）：009 的 ⁶⁹Ga/⁷¹Ga 单体重峰被检测器死时间效应拉偏，校准流程本就将其作为锚点排除（`reason=dominant_peak_intensity_excluded`，fit residual +65.3/+45.4 ppm），锚点 RMS 11.6 ppm（状态栏 CAL 12 ppm）与之不矛盾——偏差是刻意保留的真实信号，但峰表此前没有任何解释。
- 峰表 ppm 列新增 `⚠` 标记：MainWindow 从校准 `excluded_locks` 提取饱和嫌疑参考质量（`_saturation_suspects_from`），PeaksView 对 ±0.02 Da 内的已指认行追加 ⚠ + 中英双语 tooltip 解释；旧 `_fill_peak_table` 路径同步；数据集重置清空。工作流文档补充说明该偏差为预期行为。
- 新增聚焦测试 `tests/test_ui/test_saturation_flag.py`（7 项：reason 过滤/空校准/⚠ 出现与 tooltip/NaN 行不标记/清空重置/窗口重置/中文 tooltip）。

2026-08-20（深夜，P2-G9 三维建模对齐 + G6-Spawn 派生子谱图）：

- `pytest -m "not slow"`（窗口模式全量）：1121 passed / 2 skipped；ruff + compileall 通过。
- **双阈值 Make Model**：`core/volume.dual_threshold_iso_model` 将 Lower/Upper Threshold（显示强度范围百分比）映射为等值面阈值 + 上阈值截断（饱和体素不再吞掉等值面）；Source 页新增两个阈值输入与 `Make Model` 按钮（无渲染体数据时禁用），iso 渲染模式的默认阈值统一改由 Lower 阈值驱动；成功/警告/失败均写 OperationRecord（阈值、体素计数）。
- **三正交投影面板**：新 `ui/volume_projections.py`，3D 视图右侧常驻 XY/XZ/YZ 最大投影（随通道渲染、A/B 叠加、Make Model、cycle 体渲染联动更新，数据源清空即清空；中文标题用 UI 字体防豆腐块）；面板限宽 180–220px，布局韧性契约（画布占视图一半以上宽度）保持。
- **Spawn Sub-Spectrum**：`Ctrl+左键拖动` 框选区间后点 context bar `Sub` 或 Plot 菜单 `Spawn Sub-Spectrum`，把选区（无框选时取可见窗口）打开为独立非模态子谱图窗口（区间标题、自由调整大小、峰识别关闭——识别留在主窗口），写 `spectrum_spawn` 审计记录；数据集重置清空框选记忆。
- 新增聚焦测试：`tests/test_volume/test_dual_threshold.py`（6 项）、`tests/test_ui/test_volume_make_model.py`（8 项）、`tests/test_ui/test_spawn_subspectrum.py`（6 项）；两处行为契约测试按新设计更新（plot 菜单新增 Spawn、volume 按钮集合新增 make_model）。

2026-08-21（早，G9/Spawn 离屏真实 RAW 目检）：

- `.validation/ui_g9_spawn_review.py`：真实 RAW（009 led-Sapphire）载入标注后框选 m/z 27（Al⁺）派生子谱图窗口（标题 `Sub-Spectrum — m/z 26.6000 – 27.3997`，谱形完整）；合成双团簇 NPZ 走真实体数据源路径 + 双阈值 Make Model（25%/85% → iso_threshold 1.7042、上限截断 5.7942、Voxels above threshold 21417，审计记录 Success）。
- 截图目检：`.validation/g6_spawn_dialog.png`（子谱图窗口独立渲染）、`.validation/g9_make_model.png`（阈值输入 + Make Model 按钮 + 三正交投影双团簇结构清晰）。napari GL 层离屏不可用属既有环境限制（画布区显示降级提示），3D 渲染本身需窗口模式目检。

2026-08-20（晚，P2-G8 深度曲线表对齐）：

- `pytest -m "not slow"`：1080 passed / 2 skipped；ruff + compileall 通过。
- Profiles 视图左侧新增曲线表（`Curve / m/z / LoMass / HiMass / ROI`）：峰驱动曲线直接带积分窗，叠加曲线按线色着色，3D 体曲线记 ROI=3D volume；可拖分栏（手柄 7px、不可折叠）；表头随语言切换。
- 曲线右端物种标注（颜色匹配），替代叠加时的图例；普通重绘替换表项、数据集重置清空表。
- 新增聚焦测试 `tests/test_ui/test_depth_curve_table.py`（4 项：窗口列写入/叠加追加+颜色/重绘替换/表头中文）。

2026-08-20（午后二，P2-G7 成像对齐：Cts/Max/Scale 信息条 + Bin 合并）：

- `pytest -m "not slow"`：1076 passed / 2 skipped；ruff + compileall 通过。
- 活动图层信息条：Images 宿主视图标题旁实时显示 `名称 — Cts · Max · 尺寸 px · Scale µm/px`（napari 图层 selection/insert/remove 事件驱动；µm 单位复用 NapariCanvas._display_unit 归一化）；交互比例尺 napari 既有，无需新增。
- `core/imaging/operations.bin_image`：2/4/8 块求和像素合并，计数守恒、边缘不完整块裁剪；`Bin Pixels...` 进 Image tools 直显组与 Image 菜单，新图层像素尺寸随合并块放大（画布比例尺保持真实），操作写 OperationRecord 审计。
- 新增聚焦测试：`tests/test_core/test_bin_image.py`（3 项：计数守恒/边缘裁剪/非法输入）、`tests/test_ui/test_image_bin_info.py`（4 项：动作注册+图标/信息条/活动图层统计/无图层清空）。
- 离屏真实 RAW 目检：`.validation/r2_images.png`（信息条 `TIC (cycle 0) — Cts: 1,439,463 · Max: 38 · 256×256 px · Scale: 2.34 µm/px` + Bin Pixels 按钮）。

2026-08-20（午后，P2-G6 谱图显示对齐：整数质量标注 + Expander）：

- `pytest -m "not slow"`：1069 passed / 2 skipped；ruff + compileall 通过。
- `SpectrumPanel.set_peak_marks_enabled`：显著峰整数质量自动标注（局部极大值 ≥ 全谱最大 1%，按强度贪心选取、最小间距 span×2%、整数标签去重、上限 15 个）；仅挂 `plot_spectrum` 原始谱，`plot_annotated` 保持分子式标注；主谱图默认开启（对标 TOF-DR），其他面板默认关闭。
- `SpectrumPanel.set_y_expander`：TOF-DR Expander ×10——线性 Y 上限压到 max/10，低强度区拉高、强峰饱和；与 Log Y 互斥（对数下自动关闭并禁用按钮）；Reset 视图尊重当前 Expander 状态。
- Spectrum 视图条新增 `Marks` / `×10` 两个开关，状态栏消息同步；i18n 中英文词条已加。
- 新增聚焦测试 `tests/test_ui/test_spectrum_marks_expander.py`（8 项：标注出现/去重/重绘保持/默认关闭/×10 上限与 home/非法系数/log 忽略/视图互斥接线）。
- 离屏真实 RAW 目检：`.validation/g6_marks.png`（27/69/115/140 整数标注）、`.validation/g6_expander.png`（Y 660k→66k，Al/In 低峰清晰可见）。

2026-08-20（下午，P1 校准工作流对齐 G4/G5）：

- `pytest -m "not slow"`：1061 passed / 2 skipped；`-m slow` 真实对照 21 passed（合并 main 前复验）；ruff + compileall 通过。
- 校准列表 Save/Load（`core/annotation/calibration_list.py`，JSON schema v1）：锁峰公式 + 观测/精确质量 + 拟合系数出处；载入时 `snap_observed_mass` 自动重锁 ±0.15 amu 局部极大值，系数只作来源记录不直接套用；应用时 OperationRecord 注明列表文件名（G4）。
- `MassCalibrationFit` 新增 `correlation`（Pearson r，sqrt 域），拟合摘要按 TOF-DR 格式显示 `Correl. 1.0000000000`，审计 results 同步记录（G5；Channel 无数据源未实现，已在取证文档注明）。
- 新增聚焦测试：`tests/test_core/test_calibration_list.py`（8 项：round-trip/schema 校验/质量校验/重锁/无峰回退/相关系数）、`tests/test_ui/test_mass_calibration_dialog.py` 追加 3 项（Correl. 显示/跨样品重锁/坏文件不破坏表格）。
- 三批 Peak Window 改动（2f0dd36 等 3 个提交）已快进合并回 main。

2026-08-20（Peak Window 边界线可拖动 + 分栏自由调整）：

- `pytest -m "not slow"`：1051 passed / 2 skipped；ruff + compileall 通过。
- SpectrumPanel 新增可拖拽积分边界线：峰窗口两条红色边界线可直接用鼠标拖动框选目标峰（悬停显示 ↔ 光标、7px 抓取容差、Esc 取消并还原），松手发出 `window_bounds_changed` 写入 PeakList（可撤销 + 审计）；程序化 `set_window_bounds` 不发信号，无反馈环。
- Peaks 视图分栏手柄 5px → 8px 且不可折叠，峰窗口最小高度 180 → 140，谱图显示框高度可自由调整；水平分栏手柄加宽至 7px。
- `tests/test_ui/test_peaks_peak_window.py` 追加 5 项拖线聚焦测试（边界线跟踪窗口/拖线写入可撤销/线外点击仍平移/程序化设置不发信号/Esc 取消还原），共 13 项。
- 离屏渲染截图目检：`.validation/r2_peaks_selected.png`（红线与缩放窗口渲染不破）。

2026-08-19（Peak Window 峰表改造 + 选中反馈修复）：

- `pytest -m "not slow"`：1046 passed / 2 skipped；ruff + compileall 通过。
- 视图顺序改为 Spectrum → Peaks → Images → Profiles → 3D → QC（先定峰再分析；菜单 Ctrl+1..6 同步），`test_action_registry` 契约断言同步更新。
- Peaks 视图新增 TOF-DR 式 Peak Window：顶部选中峰放大窗口（红色积分边界线 + Integral/Centroid/MassRes/Window 信息栏、拖拽设窗口），右侧峰属性面板（Mass Low/High、RSF、Imaging/3D-Imaging/Profiling、Species color 下拉），编辑经 PeakEditHistory 可撤销并写审计；峰表 Formula 列按 species_color 着色。
- 选中峰行自动重排候选分子式（150ms 防抖，stale 结果丢弃）；选中峰谱图高亮从全高竖线改为峰顶短标记。
- 修复 SpectrumPanel 潜在 bug：隐形拖拽 Rectangle 污染 autoscale datalim，导致子区间绘图左边缘钉在 m/z 0（plot_spectrum/plot_annotated/autoscale 三处钉住数据范围，log 全零谱无告警）。
- 新增聚焦测试：`tests/test_ui/test_peaks_peak_window.py`（8 项）、`tests/test_ui/test_peak_selection_feedback.py`（3 项）。
- 离屏渲染截图目检：`.validation/r2_peaks_selected.png`（Peak Window 布局/边界线/属性面板/自动候选）。

2026-08-18（下午，P0 峰窗口 + 紧凑图标工具栏）：

- `pytest -m "not slow"`：1035 passed / 2 skipped；`-m slow` 真实对照：21 passed；ruff + compileall 通过；`smoke_gui.py --headless` PASS。
- 新增聚焦测试：`tests/test_core/test_peak_window.py`（10 项：显式窗口优先/派生策略/±5mDa 下限/v1 JSON 兼容/schema 版本/CSV 导出/映射载荷三策略）、`tests/test_ui/test_icons.py`（图标唯一性与覆盖率）、`tests/test_ui/test_peak_integration_window.py`（GUI 选中峰窗口接线）。
- 3 处旧 UI 契约测试按新设计更新（图标在上布局断言 + 每视图唯一图标断言）。
- 离屏渲染截图目检：`.validation/toolbar_new_top.png` / `toolbar_new_context.png`（图标渲染、配色、密度确认）。

2026-08-18 在 Windows + 真实 RAW：

- `pytest -m "not slow"`：1019 passed / 2 skipped；`-m slow` 真实对照：21 passed；ruff + compileall 通过。
- CLI 自动分析 009（11MB，Ar+，256×256）：HTML/PDF/PPTX + 10 离子图 + PCA/K-Means + QC/manifest 完整；QC valid_event_fraction 99.9%。
- **loky 物理核数 traceback 修复**：根因是 joblib/loky 在 Windows 用 `powershell.exe`（失败后回退已淘汰的 `wmic.exe`）探测物理核数；两者都不可达时打印整段 traceback 再回退逻辑核数。`tof_sims_studio/__init__.py` 新增 `_guard_loky_physical_core_probe()`：仅当两个探测二进制都缺失且用户未设 `LOKY_MAX_CPU_COUNT` 时，预设为逻辑核数（loky 官方建议的消除方式），正常机器零行为变化。修复后 CLI 分析零 traceback。
- **标注/分析/自动分析 worker 取消检查点补齐**（原"已知未修"项）：`should_cancel` 钩子穿透 `annotate_peaks`（逐峰）、`build_total_spectrum_summary`（逐 chunk）、`annotate_spectrum_summary`/`annotate_total_spectrum`、`run_auto_analysis`（阶段间 + 子管线，深度 pass 复用 per-cycle progress 钩子）与 `run_batch_auto_analysis`（逐文件）；`AnalysisCancelled` 在批处理和高分辨标注回退的宽 except 中显式重抛，取消不再被记为"失败"。三个 worker 捕获后静默收尾不发错误横幅。限制：PCA/KMeans/MCR 单次 sklearn fit 无 mid-fit 钩子，仅入口检查点生效。
- 新增聚焦测试：`tests/test_analysis/test_annotation_cancellation.py`（6 项，含真实 RAW 009 的 QC 后取消零残留包）、`tests/test_workers/test_worker_cancellation.py`（6 项）；2 个旧 kwargs 精确断言与 2 个 UI fake 管线签名同步更新并加钩子等价断言。

2026-07-27 在 Windows + 真窗口 GUI + 真实 RAW：

- 加载 009：数据集 + 谱图 + 30 峰表格 + 校准芯片 `CAL 12 ppm`（与管线 RMS 11.57 一致）。
- Compound ID：真实 CAS 谱库 10 匹配 / 6.1s，UI 泵送 193 次。
- 深度流式 424MB 008：410 次进度更新到 100%，410 循环完整。
- 框选 m/z 69：Ga+ 排第一；置信度 D 正确反映未校准不确定性。
- ROI 统计真实 Ga 离子图：64,496 计数。
- Build Full Report（GUI 路径）：HTML+PDF+PPTX+QC 全部生成，“打开报告文件夹？”正确询问。
- 损坏文件：弹出点名对话框；拖拽：真实 QDragEnterEvent 接受 `.raw`。
- `scripts/quality.ps1` exit 0（全量测试含慢速对照通过）。

## 科学与技术风险

- 分子式/碎片标签是候选；TOF-DR 最终标签逻辑未公开。
- RAW 规则由现有样品反推，需更多极性/配方/仪器覆盖。
- 低质量端（m<20）sqrt 校准相对误差放大（C- ~145ppm），模型固有。
- imzML reader 已过合成测试，未在大量真实 imzML 上验证。
- napari 鼠标交互（旋转/平移/点击探针）未自动化覆盖（渲染/录像已像素级验证）。
- numba 陈旧缓存：本机需 `NUMBA_DISABLE_JIT=1`，新机器一般不需要。
- CI 质量门步骤没有重试：共享 runner 上，目录树刷新后未见新增文件的 Qt 测试与等待合成 worker 五秒的数据集切换测试，各在主干的一次运行中失败过（见 2026-11-28 审阅节）；本机复现与加固尚未进行。遇到时先按测试名核对日志再重跑，不把重跑通过当作已修复。
- Web E2E 的深度半宽用例与峰编辑保留用例在 runner 上仍偶发失败：2026-11-28 各运行的八次 E2E 尝试中，四次首轮尝试全部失败，只有两次整轮全过；深度半宽用例至少败 4 次，峰编辑保留用例败 2 次（一次点击超时、一次等待 300 秒超时）。同一提交在本机 61/61 通过；机制未定位，目前靠步骤内的一次重试和手工重跑。
- CI 证据包存储配额已满（2026-11-28）：账户内 10 月的 20 个证据包（约 1.13 GiB）占满配额，新证据包上传失败。该步骤不再使作业判红（失败注解保留），但在仓库所有者清理旧包或其到期之前，远端不再留存 E2E 证据。

## 已知未修（记录在案，投入产出比低）

- 深度管线每次多做 2 遍全文件读（uncached marker + system-event 计数）。
- PCA/KMeans/MCR 单次 sklearn fit 无 mid-fit 取消钩子（入口/收尾检查点已接入；长 fit 期间关窗仍需等待当前 fit 完成）。
- 批处理无逐文件进度显示。
- MainWindow 约 3,492 行（2026-12-16 计；已提取 11 个 Mixin：ImageTools / SpectralTools / Multivariate / PlatformHandlers / SessionState / Peak / AutoAnalysis / Analysis / Volume / DatasetDisplay / Export，可继续按业务边界分批拆分，见 MAINTENANCE）。
- **仓库体积**：`cross-section/` 的约 3.3 GB 二进制已于 2026-10-02 仅从索引移除并加入忽略规则，磁盘文件保留；其后的新历史和 GitHub 远端不含这些对象。旧提交仍含这些大对象，本机 `.git` 约 1.5 GiB，旧历史仅通过本地标签 `baseline/2026-10-02` 可达。进一步瘦身需要改写旧历史并另做可恢复备份，未获授权不执行。

## 历史代码规模（2026-08-26）

- 源码：142 个 Python 文件（约 40,500 行）+ Web 前端约 4,500 行（HTML/CSS/JS，无构建）
- 测试：137 个测试文件（窗口模式全量 1209 passed / 2 skipped；其中 web 后端/API/LLM 相关约 80 项）

上述测试数量只是验证快照，不应被测试固化为永久接口；后续增删测试时只更新本动态状态页。
