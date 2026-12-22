# 脚本使用与维护指南

本目录是开发、验证与维护工具，不是第二套产品后端。正常使用优先选择根目录 `launch_tof_sims_web.vbs`、`launch_tof_sims_studio.vbs`，或 `python -m tof_sims_studio <subcommand>`。科学逻辑仍以 `core/` 与 `pipeline/` 为准。

以下命令从仓库根目录运行；Python 示例使用仓库环境 `.venv\Scripts\python.exe`。先按需要运行环境安装脚本；本机有陈旧 numba 缓存，测试前设置 `$env:NUMBA_DISABLE_JIT='1'`。Web 开发验证需要 Node.js 22+；浏览器套件还需 `npm ci` 和本机 Edge。原生 Qt/OpenGL 验证使用 Windows 窗口平台，离屏结果不能替代实际渲染证据。

输入 RAW、厂商导出和历史参考是只读资产。输出尽量使用新的 `.validation/<批次>/`；不是所有旧辅助工具都会拒绝既有目录，调用前核对各行说明。文件清点、合成测试、实际样品对照、独立精度验证是不同证据。当前验证结果只维护在 [项目状态](../docs/PROJECT_STATUS.md)。

## 环境、质量、清点与发布

| 文件 | 目的与调用 | 真实数据与输出 | 前提、限制与正式入口 |
| --- | --- | --- | --- |
| `setup_runtime.ps1` | `powershell -ExecutionPolicy Bypass -File scripts\setup_runtime.ps1`；可加 `-WithPlugins`、`-SkipPluginProbe` | 不读 RAW；创建或更新 `.venv`，安装当前源码 editable 入口；可探测插件 | 会升级依赖并重新安装本项目，不是环境锁定或无副作用检查。正式启动用根 VBS / `python -m tof_sims_studio`。 |
| `quality.ps1` | `powershell -ExecutionPolicy Bypass -File scripts\quality.ps1`；`-SkipSlow` 仅供部分检查 | 编译、lint 产品/测试/脚本，执行 Node 单元测试与 pytest；pytest 临时目录 `.validation/pytest_quality_tmp` | 有些 Python 测试会只读打开明确的 `Examples/` / `cross-section/` 样品，缺少依赖或样品时可能跳过。`-SkipSlow` 跳过 36 项真实数据 slow 对照并打印警告，不等于完整门禁；发布前另跑 `scientific_gate.py` 或完整 `quality.ps1`。此工具没有替代产品入口。 |
| `scientific_gate.py` | `.venv\Scripts\python.exe scripts\scientific_gate.py`；可加 `--allow-skipped`、`--collect-only`、`--output-dir`、`--repo-root` | 先核对 11 项本地真实资产（008/009/003 RAW+ASC、008 TXT、PET512、20240819 名义质量对、`cross-section/raw/013`），再运行 `pytest -m slow`（36 项）；日志与 `summary.json` 写入新的 `.validation/scientific_gate_<UTC>/` | 需要真实 RAW/TOF-DR 导出。GitHub 托管 CI 无这些资产，以 `-SkipSlow` 运行；真实数据门禁由本脚本在本机或带 `tof-sims-data` 标签的自托管 Windows runner 上执行（CI `scientific` 作业仅 `workflow_dispatch`；runner 需一次性把未入库的 `Examples/` 与 `cross-section/raw/` 复制进其检出目录，checkout 已设 `clean: false` 予以保留，各次运行的 `.validation/scientific_gate_<UTC>/` 证据目录同样留在检出目录，需要时手工删除）。任何 slow 测试跳过或失败默认非零退出（0 通过、1 测试失败/跳过违规/收集失败等任何非零 pytest 退出、2 缺资产、3 工具错误）；`--allow-skipped` 仅用于记录在案的环境跳过；`--collect-only` 只列出 slow 测试，exit 0 且 `summary.json` 记为 `collected`，不是门禁结果。不是正式产品入口。 |
| `workspace_inventory.py` | `.venv\Scripts\python.exe scripts\workspace_inventory.py --hash-owned`；可用 `--root`、`--output-dir` | 枚举全工作区的目录元数据；仅可选读取维护文件计算 hash。默认新建 `.validation/inventory_<UTC>/files.csv` 与 `summary.json` | 不跟随符号链接/junction；不打开样品、环境、Git 对象或历史证据内容。扫描失败非零退出；拒绝已存在的报告目录。清点/hash 不等于内容审阅。 |
| `repository_guard.py` | `.venv\Scripts\python.exe scripts\repository_guard.py`；提交前可加 `--staged` | 只读检查Git索引中实际将提交的路径、模式、大小与明确凭据模式；不读取或修改真实RAW，不更改索引、工作文件或hooks | 默认检查全部已跟踪文件；`--staged`只检查本次变动候选，并核对其与完整索引的路径碰撞。0通过、1规则违规、2Git/输入故障。不能代替完整秘密审计、历史清理或数据备份。 |
| `check_wheel.py` | 先 `.venv\Scripts\python.exe -m pip wheel --no-deps --wheel-dir .validation/<新批次>/wheels .`，再 `.venv\Scripts\python.exe scripts\check_wheel.py <wheel路径>` | 读取 wheel、产品源码/资源及 `pyproject.toml`，JSON 结果打印到标准输出；不解压、不启动产品、不读真实 RAW | 检查文件集合、字节、路径、静态包元数据、依赖、入口及 RECORD 强哈希/大小；失败非零。需开发依赖 `packaging`，Python 3.10 另需 `tomli`。安装后的 CLI、服务/API、原生 UI 仍需另验，源码目录内启动不能替代安装包验证。 |

## ASC 导出与校准审计

三个工具有不同用途：`export_all_asc.py` 使用输入头中的质量轴；`batch_calibrate_export.py` 尝试受限的负离子截面方法；`validate_corpus.py` 检查标准自动锁质量流程。它们的结果不能互相替代，也不能把拟合残差或运行成功当作独立科学准确性证明。

| 文件 | 目的与调用 | 真实数据与输出 | 前提、限制与正式入口 |
| --- | --- | --- | --- |
| `export_all_asc.py` | `.venv\Scripts\python.exe scripts\export_all_asc.py --raw <明确RAW> --output-dir .validation/<新导出批次>`；`--raw` 可重复 | 只读指定 RAW，使用 header 校准写逐通道 ASC 和 `quality_manifest.csv`。省略输出目录时创建新的 `.validation/asc_exports/header_<唯一标识>/` | 省略 `--raw` 会扫描 `Examples/data` 中 5–200 MB 的 RAW，日常验证应显式选文件。已有输出目录一律拒绝，同名输入以序号保留；任一文件失败返回非零。缺少有效锚点证据记 `UNKNOWN`；header 锚点存在不表示独立精度达标。完整逐通道导出可宽于厂商/界面显示范围，总计数不可直接混比。正常分析使用 CLI `analyze`。 |
| `batch_calibrate_export.py` | `.venv\Scripts\python.exe scripts\batch_calibrate_export.py --raw <明确负极RAW> --output-dir .validation/<新校准导出批次>` | 只读 RAW，经公共 `calibrate_cross_section_raw` 后写 ASC 和逐文件 manifest；默认输出在新的 `.validation/asc_exports/cross_section_<唯一标识>/` | 实际 header 极性决定适用性，正极或未知极性拒绝；不是从文件名猜测。此方法的验证限于其已有负离子参考与样品范围，负极性本身不保证可校准。省略 `--raw` 使用脚本内历史样品列表，其中不支持的样品会失败；优先明确选样。`FIT_ACCEPTED` / `FIT_MARGINAL` 仅描述拟合筛选，不是鉴定或绝对精度保证。一般自动分析用 CLI `analyze`。 |
| `validate_corpus.py` | `.venv\Scripts\python.exe scripts\validate_corpus.py --root <明确样品目录> --n 10 --snr 3.0` | 只读所选目录中最多 `n` 个 RAW，打印校准统计与完整失败原因；不写 ASC、不修改 RAW | 默认 `Examples/data`、150 个样品；`n` 必须为正整数。未知 header 极性在建谱前拒绝；使用公共标注入口且关闭公式枚举。任一解析错误或未应用校准返回非零；缺锁质量峰可能是合理科学边界，要读原因，不能一概认作软件回归。若用于审计，应另保存命令、日志、实际样品清单/hash。正式单样品/批量分析用 CLI `analyze` / `analyze-batch`。 |

## Qt 与图形辅助检查

| 文件 | 目的与调用 | 真实数据与输出 | 前提、限制与正式入口 |
| --- | --- | --- | --- |
| `smoke_gui.py` | `.venv\Scripts\python.exe scripts\smoke_gui.py --raw <明确RAW> --out .validation/<新冒烟批次>`；可加 `--headless`、`--n-mass-bins` | 默认只读 009 样品；生成 `smoke_report.json`、可用时的 PNG/相机预设/GIF；默认输出 `.validation/smoke_gui` | 默认原生窗口；离屏仅强制 CPU/Qt 基础步骤，GL 步骤可失败或跳过。截图/录像为尽力生成，图像质量不是该脚本退出码的充分条件；标注被替换以隔离 GUI 检查。不要据此声称完整用户分析流程通过。实际应用用 Qt VBS。 |
| `smoke_gui.ps1` | `powershell -ExecutionPolicy Bypass -File scripts\smoke_gui.ps1 -Raw <RAW> -Out <新目录>`；可加 `-Headless`、`-TimeoutSeconds` | 调用上行工具，输入与输出相同；保留子进程失败退出码 | 优先仓库 `.venv`，路径参数可含空格；默认原生窗口。此包装器增加运行时间上限，超时不是渲染通过。 |
| `audit_qt_workflows.py` | `.venv\Scripts\python.exe scripts\audit_qt_workflows.py --all-ui --output .validation/<新Qt审计批次>`；可用 `--platform offscreen` | 执行 Qt 测试；部分用明确真实样品，其他用合成输入；写 pytest 日志、JUnit、摘要和测试生成的截图/录像 | Windows 默认原生平台，窗口透明且不抢焦点。生成与挂载临时测试插件；输出目录可复用，应主动选新目录保留证据。摘要只在相应实际 GL 测试成功时标为通过；离屏跳过不能冒充 GL 验证。 |
| `render_volume_offscreen.py` | `.venv\Scripts\python.exe scripts\render_volume_offscreen.py <RAW> <结果包目录> [--offscreen]` | 读取同一 RAW 的已有 `tables/peaks.csv` 与 `qc/peak_annotation.json`，写结果包内 `figures/volumes3d/` 和 `tables/ion_volumes_napari.json`；既有同名工件可能覆盖 | 复用正式报告渲染器：显式峰窗口优先，否则质量中心 ±0.25；按保存的校准逆变换后逐事件积分，并记录显示/源窗口、校准与 cycle 证据。绘图和写入前核对 QC / manifest 的 RAW 路径与 QC / provenance 的 SHA256，证据缺失、互相矛盾或与输入不符均失败，旧包需重新生成。校准记录缺失或无效也失败；未校准轴须明确 `not_applied`。需 Qt/napari 与适用图形环境，默认原生平台，`--offscreen` 可因缺 GL 而无输出；任一失败记录或无成功渲染返回非零。正常报告优先 CLI `analyze` 或产品报告入口；成功生成文件仍需独立视觉检查。 |

## Web 验证入口

| 文件 | 目的与调用 | 真实数据与输出 | 前提、限制与正式入口 |
| --- | --- | --- | --- |
| `test_web.ps1` | `powershell -ExecutionPolicy Bypass -File scripts\test_web.ps1 -StartServer -OutputDir .validation/<新Web批次>`；可用 `-Cases`、`-SkipUnit` | 默认合成 RAW；`-RawPath` / `-DepthRawPath` 才用明确真实文件。生成服务日志、JSON、trace、截图与导出工件；默认 `.validation/web_e2e` | 默认先跑 Node 单元测试。`-StartServer` 建立独立本地服务，拒绝占用中的端口；`-E2E -BaseUrl` 则会改变指定服务的当前数据，必须使用专用实例。不要把已有工作会话当测试服务器。正式 Web 启动用根 VBS / CLI `serve`。 |
| `web_e2e/run.mjs` | `npm run test:web:e2e -- --base-url http://127.0.0.1:<专用端口> --output-dir .validation/<新Web批次>`；`--help` 列完整选项 | 默认生成合成夹具；显式 `--raw` / `--depth-raw` 只读真实输入并记 hash。输出 `results.json`、`inputs.json`、trace、截图等 | 调用真实浏览器/API，但特定取消或离线模型案例会注入受控传输，结果中有区别。断言/页面错误非零退出；单纯保存截图不等于视觉审阅。 |
| `web_e2e/researcher_samples.mjs` | `node scripts/web_e2e/researcher_samples.mjs --output-dir .validation/<新批次>/browser_samples`；可加 `--manifest <JSON>`、`--samples <ID列表>`；`--validate-only` 仅验证清单 | 默认明确列出的七份 RAW，或 schema 1 清单中的明确样品。逐一完成单离子/TIC/RGB、ROI、QC、报告及适用的深度/三维；旧布局另检查拒绝原因。保存输入前后 hash、实际画布、事件积分计数/来源及 HTML 报告；实际点击打开每份报告并检查图片解码、资源与页面异常 | 总是启动并停止自己的随机端口服务，不操作 8765 会话。拒绝重复 ID/路径及既有结果目录；可为样品指定 `targetMass`（008 默认 Al）。三维检查实际像素及原始载荷不变。校准未通过保留科学警告；旧布局拒绝不算完整分析通过。截图需另行视觉审阅。 |
| `web_e2e/fixtures.mjs` | `node scripts/web_e2e/fixtures.mjs .validation/<新夹具目录>` | 生成小型表面/深度 PHI 夹具及 count manifest，不读真实 RAW；同目录重跑可能覆盖合成文件 | 是确定性集成输入，不是厂商实测谱或科学精度证据。一般由 Web runner 自动调用。 |
| `web_e2e/open_format_fixtures.py` | `.venv\Scripts\python.exe scripts\web_e2e\open_format_fixtures.py --include-standard --output-dir .validation/<新格式夹具目录>` | 生成 imzML/IBD、H5、NPZ；用真实读取器和进程内 Web API 做数值/能力边界断言，写 manifest | 依赖开发环境与 `tests/test_imzml_standard.py` 的标准夹具辅助函数；不读真实测量数据，不是独立标准符合性认证，也未执行浏览器。Web 拒绝 H5/NPZ/孤立 IBD 与 Qt 体文件支持是不同入口。 |
| `web_e2e/controlled_llm_server.py` | `.venv\Scripts\python.exe scripts\web_e2e\controlled_llm_server.py --output-dir .validation/<新模型故障批次>` | 创建独立本地应用服务和受控模型 HTTP 服务；只用合成请求/回复与浏览器夹具，写调用证据、浏览器结果 | 不联系或改动用户 LM Studio；测试空回复失败/重试与确定性结果不变。受控回复不能写成真实模型质量验证。需要 Python Web 依赖、Node、Playwright 与 Edge。 |

完整参数、测试案例、真实模型前提和证据解释见 [Web 验证说明](web_e2e/README.md)。输出目录通常可复用，因此保存新的独立批次是调用者的责任。

以下文件是 runner 的内部模块，不是单独的命令行入口；它们继承 runner 的服务器、输入与输出配置。

| 内部脚本 | 职责 | 真实输入与产物 / 调用方式 |
| --- | --- | --- |
| `web_e2e/config.mjs` | 参数/环境变量解析，校验服务 origin、超时、案例和模型模式 | 不读真实谱、不启动服务；由 `run.mjs` 加载。 |
| `web_e2e/helpers.mjs` | 视图导航、开文件、等待真实 API、截图与画布信号检查 | 通过 runner 指定的输入操作专用服务，截图写 runner 输出目录；无独立入口。 |
| `web_e2e/cases.mjs` | 默认 shell/边界/表面/深度/报告流程与受控取消检查 | `--cases shell,edge,surface,depth,report`；合成或显式真实输入由 runner 决定。 |
| `web_e2e/calibration.mjs` | 手动参考列表、预览、应用、导出/导入与恢复流程 | `--cases calibration`；记录校准导出与界面证据，不把合成残差当厂商对照。 |
| `web_e2e/volume_render_feedback.mjs` | 三维显卡延迟、失败、真实 15 秒等待超时及同载荷重试 | 随 `depth` 工作流调用；只在独立测试页注入 fence 等待/失败，实际 WebGL 绘制及后端体数据保持真实。注入不是本机显卡实际故障或跨显卡验证。 |
| `web_e2e/extended.mjs` | 响应式、交互、格式、模型可用性/真实模型/受控重试等扩展案例 | `--cases responsive,interactions,formats` 等；真实模型需显式 live 模式和可用本地模型。数值、布局和模型证据分开保存。 |
| `web_e2e/followup.mjs` | 峰编辑、审阅报告、多变量与候选复核流程 | `--cases curation,multivariate` 或显式 live 的 `candidate_review`；会修改专用服务的当前状态并写导出/模型证据。 |
| `web_e2e/spectral_workbench.mjs` | 公式/同位素/参考匹配与独立子谱、导出、失效结果检查 | `--cases spectral_tools,subspectra`；保存 CSV/audit、API 与浏览器证据。当前粗立方体与校准显示谱的质量轴语义分别验证。 |
| `web_e2e/depth_volume_controls.mjs` | 深度与三维视口的真实指针/控件回归 | 随深度/三维工作流调用；只读专用服务，截图写 runner 输出目录；无独立入口。 |
| `web_e2e/image_view_retention.mjs` | 已完成科学结果的控件/指针回归与换样后的保留检查 | 随表面/成像流程调用；保存截图与 API 证据；无独立入口。 |
| `web_e2e/report_progress.mjs` | 报告传输的受控延迟/失败注入 | 只在专用测试页控制报告传输，下一步恢复真实 API 并生成真实 HTML 包；注入不等于真实故障。 |
| `web_e2e/researcher_feedback.mjs` | 任务反馈等受控界面状态检查 | 与真实 RAW 科学检查分开调用；保存截图；无独立入口。 |
| `web_e2e/session_integrity.mjs` | 会话快照、换样冲突与恢复的真实浏览器场景 | `scripts/web_e2e/session_integrity.mjs`；合成 RAW 是真实解析/分析证据，传输与终态故障逐项具名注入。 |
| `web_e2e/volume_sparse_render.mjs` | 稀疏体渲染的真实 WebGL 截图回归（单个计数与 2000 计数体素并存） | 仅在独立 E2E 页、真实深度体加载完成后调用；无独立入口。 |

## 修改脚本时

行为变更应有能区分修复前后的聚焦测试；全量门禁会编译和 lint Python 脚本。PowerShell 进程包装器要核对解释器来源、带空格参数、退出码和自己启动进程的清理；验证工具不能因吞掉异常而报告成功。不要为图形或真实样品前提缺失而把跳过记成通过。

发布 wheel 时再次比较源码/资源字节，并从源码目录之外启动安装包。如果复用现有环境的科学依赖，应明确这不是全新依赖环境的安装验收。更全面的目录归属与证据规则见 [维护指南](../docs/MAINTENANCE.md)。
