# 交接文档（Handover）

面向下一位接手者（人类或 AI agent）。先读根目录 `AGENTS.md`、[目录地图](../PROJECT_INDEX.md) 和本文；按模块继续阅读，避免重新索引整个混合工作区。

- **当前结果与未解决问题**：[PROJECT_STATUS.md](PROJECT_STATUS.md) 是唯一动态记录。最新 Git 整理见“文件归属与 Git 管理”；最新产品验收和正式会话见“会话一致性与恢复复核”。历史批次的 PID、测试数和已解决阻断不要作为当前状态。
- **开发和提交**：协作入口为 GitHub 私有仓库 [ljhtxdyma/tof-sims-studio](https://github.com/ljhtxdyma/tof-sims-studio)。新开发者从远端 `main` 克隆，后续从 `origin/main` 建立主题分支，推送同名远端分支并创建 PR。[CONTRIBUTING.md](../CONTRIBUTING.md) 规定精准暂存、审阅与回滚；[MAINTENANCE.md](MAINTENANCE.md) 规定文件归属、备份和发布。首次上传不等于 CI 已通过，实际结果查看 PROJECT_STATUS。
- **历史边界**：首次 GitHub 发布快照与本地整理快照的文件树相同，父提交历史不同；远端只接续 README 初始提交和维护源码，不包含本机旧 RAW/厂商资产历史。旧历史仅以本地标签 `baseline/2026-10-02` 保留（指向整理快照 `156ca38`，其父提交即接入 GitHub 前的 `main` 末端 `d0543e3`），不得合入新 `main` 或用 `--all` / `--tags` 批量推送。文档早期提到的归档分支 `codex/local-main-before-github`、`codex/repository-maintenance` 已不在本机（2026-11-28 审阅核实；其提交仍可由该标签到达）。切换使用 `--no-overwrite-ignore`，查看旧资产版本优先另建检出目录。
- **本机证据现状**：本文与 PROJECT_STATUS 引用的 9–10 月 `.validation/<批次>/` 路径是证据产生时的位置，现已不在原位；现存的是一份导出快照，位置与范围见 §9。接手时先确认证据是否在磁盘上，不要把文档中的路径当作仍然存在的文件。
- **产品和科学边界**：[ARCHITECTURE.md](ARCHITECTURE.md) 规定模块依赖；[WORKFLOW.md](WORKFLOW.md) 说明当前操作；[OPEN_SOURCE_ECOSYSTEM.md](OPEN_SOURCE_ECOSYSTEM.md) 记录开源采用证据。008 Al 全周期二维积分、深度滚轮及三维参数反馈的现行口径以这些文档和 PROJECT_STATUS 为准，不沿用早期限制。
- **验收证据**：逐轮结果、失败历史、范围和证据路径集中在 PROJECT_STATUS；不要根据目录名中的 `final` 或 `delivery` 推定成功。本地 `.validation/` 不随 Git 克隆转移，需要单独交接。研究人员与交互验收方法分别见 [RESEARCHER_ACCEPTANCE_20260926.md](RESEARCHER_ACCEPTANCE_20260926.md) 和 [INTERACTION_ACCEPTANCE_20260926.md](INTERACTION_ACCEPTANCE_20260926.md)。

本轮 Git 整理不改变正式运行会话或产品源码。继续产品工作前，先核对当前服务身份、实际源码和最新验收记录。此前 Qt 目录刷新偶发超时的根因仍未确认；通过重跑不能视为已修复，诊断与适用限制见 PROJECT_STATUS。

## 1. 这个项目是什么

**TOF-SIMS Studio**：面向 PHI nanoTOF RAW 数据的本地科学分析平台，对标商用软件 PHI TOF-DR，产品定位是"AI 集成的本地数据自动分析平台"。

- **双前端 + CLI**：**Web UI（当前主推）**= `server/`（FastAPI 任务 API）+ `web/`（无构建 ES Modules 前端）；Qt 桌面 GUI（`ui/`，napari/matplotlib）保持完整可用；CLI（analyze/profile/serve 等）。
- **本地 LLM 顾问**：通过 LM Studio 做物种建议，质量由确定性引擎校验。历史真实模型验证使用 `qwen3.8-27b-uncensored-hauhaucs-aggressive-mtp`，不能与 §6 中的官方模型混称；该次具体回复文件未随快照保留，§9 快照内 `full_audit/llm/` 只剩 `audit_summary.md`。本次服务是否可用以 PROJECT_STATUS 最新记录为准。
- 正式产品源码为 `tof_sims_studio/`，回归测试为 `tests/`。动态规模与测试证据以 `docs/PROJECT_STATUS.md` 为准；全目录清点使用 `scripts/workspace_inventory.py`。
- `Examples/`（~2000 个真实 RAW + TOF-DR 参考导出）、`cross-section/`（钙钛矿深度数据 + 用户手工报告）、`reference/` 是只读验证资产，**不是**产品源码，不要索引、不要改动。
- 例外：`cross-section/CROSS_SECTION_METHOD.md` 与 `cross-section/phi_cross_section_reference.py` 是受维护的方法文件（参考脚本是 `pipeline/cross_section.py` 的对照基准，`quality.ps1` 会 lint 它），按 `AGENTS.md`「工程边界」的流程修改并留下真实数据前后对照，不要当作只读数据绕开（2026-12-21 确认）。
- `RAWHeaderViewer/` 是独立零依赖小工具，不属于主程序。

## 2. 30 秒跑起来

```powershell
# 环境（首次）
powershell -ExecutionPolicy Bypass -File scripts\setup_runtime.ps1

# Web UI（主推）：双击或命令行，浏览器自动打开 http://127.0.0.1:8765
launch_tof_sims_web.vbs                                # 双击（无窗口 pythonw；复用已运行服务器；网页内 ⏻ 停止）
.\.venv\Scripts\python.exe -m tof_sims_studio serve   # 等效命令行

# Qt 桌面 GUI
launch_tof_sims_studio.vbs          # 或 python -m tof_sims_studio

# CLI 自动分析（HTML/PDF/PPTX 报告 + 离子图 + PCA + QC）
.venv\Scripts\python.exe -m tof_sims_studio analyze "Examples\009_TOF_Pos_Sample_led-Sapphire.raw" --out .validation\demo

# 质量门禁（交付前必跑）
powershell -ExecutionPolicy Bypass -File scripts\quality.ps1

# Web E2E（Node.js 22+，锁定 Playwright + 本机 Edge；自动合成夹具/隔离服务器）
npm ci
powershell -ExecutionPolicy Bypass -File scripts\test_web.ps1 -StartServer
```

每次交付需重新验证当前文件；最近完成的门禁与跳过原因见 `docs/PROJECT_STATUS.md`。历史窗口模式结果不能代替本次检查。

## 3. 环境坑点（都踩过，别再踩）

**Python / 测试**

| 坑 | 处理 |
| --- | --- |
| 本机 numba 有指向旧项目路径的陈旧缓存 | 跑 pytest / quality.ps1 前必须 `NUMBA_DISABLE_JIT=1`（新机器一般不需要） |
| Qt UI 全量回归 | 需要**窗口模式**（不设 `QT_QPA_PLATFORM`），约 5 分钟；离屏下 napari 的 QOpenGLWidget 无 GL 上下文 |
| napari `ViewerModel` 是 pydantic | 不能 monkeypatch 它的方法 |
| 隐藏标签页 napari 画布 | vispy GL 尺寸 ~0，`reset_view()` 退化；2D 相机已改手动几何（`ui/napari_canvas.py::_fit_camera_2d`） |
| 后台报告与 Qt 画布 | 生成报告用独立 `FigureCanvasAgg`，不要全局切换 Matplotlib backend，也不要在 QThread 内创建 QWidget/napari；可选三维截图只允许 GUI 线程。 |
| Qt slot 异常只写 stderr | `tests/test_ui/conftest.py` 捕获 `sys.excepthook` 并使测试失败；实际工作流同样要检查回调异常，不仅检查进程退出码。 |
| pip 装包超时 | `uv pip install --python ./.venv/Scripts/python.exe <pkg>` |

**Web 前端 / 服务端（本轮积累，全部真实踩过）**

| 坑 | 处理 |
| --- | --- |
| FastAPI 闭包内定义 pydantic 请求模型 | **必须放模块级**——函数内定义的模型被当成 query 参数（422），原因不明但 100% 复现 |
| 跨视图事件顺序 | `store.set({payload, view})` 按键序先发 payload——目标视图可能尚未挂载、监听器不存在。**先 `set({view})` 再 `set({payload})`**，并让视图挂载时消费 pending 指令（见 `gotoMass`/`llmWindows` 的处理） |
| CSS `display:flex` 覆盖 `hidden` 属性 | 显式 display 规则会打败 UA 的 `[hidden]`；根级 `[hidden]{display:none!important}` 兜底 |
| 隐藏容器首绘 | ResizeObserver 在隐藏容器上只报一次 0×0，转可见后无人重绘——rAF 轮询到真实尺寸再画（`ion-image.js`/`profiles.js` 的 firstPaint） |
| WebGL2 R32F + LINEAR | 无 `OES_texture_float_linear` 扩展时纹理不完整、采样恒 0——检测扩展降级 NEAREST |
| 同一 GL 上下文多 program | 一个 pass 重绑 attribute 0 后，另一 program 的顶点数据被串扰（3D 线框曾让体渲染从第 2 帧起静默消失）——每帧恢复各自绑定 |
| 报告目录名含 `#` | URL 必须逐段 `quote()`，否则 404 |
| LM Studio chat 接口 | 不透传 `chat_template_kwargs`/`reasoning_effort`（矩阵实测全被忽略）→ 用 `/v1/completions` + 预填空 `<think>\n\n</think>\n`（与官方模板 `enable_thinking=false` 分支逐字节一致，~15s 出纯 JSON；默认 xhigh 思考模式会跑数千 token） |
| LLM 算 m/z | 不可信——官方 27B 8 个建议错了 6 个；一律 pyteomics 按化学式重算（`server/llm.py` 已内置） |
| E2E 里 Playwright 普通点击偶发超时 | 用 CUA 坐标点击或 `getByRole` + 显式 count 校验；截图偶发 "capture failed" 重试即可 |

## 4. 架构红线（AGENTS.md 摘要 + web 扩展）

- RAW 解析只放 `core/io/`；`core/` 与 `pipeline/` 不允许 import Qt；`server/` 同样 Qt-free。
- 事件/cycle/校准/分析逻辑放 `core/` 或 `pipeline/`，不要写进 UI 层（Qt slot 或 JS 视图皆然）。
- 前端文本一律走双语字典（Qt: `ui/i18n.py`；Web: `web/js/i18n.js`），新增字符串必须中英双注册。
- 行为变更必须配聚焦测试；重要操作必须留下可审计的参数/结果/证据。
- LLM 输出永远是 advisory（provenance = "llm-advised"），**绝不静默改写确定性引擎结论**；其质量必须经确定性校验层。
- XZ 自校准目前仅支持经方法证据验证的负极数据；旧正极假定参考表已移除。空参考窗不得制造锁峰。Web 手动校准若变换在零质量附近不可逆，仅凭强度证据可排除全空 bin，必须公布有效域且守恒计数。
- 不修改或删除 `Examples/`、`cross-section/`、`reference/`、厂商与用户数据。

## 5. 当前能力地图（已实现并验证，双前端注明）

- **数据导入**：PHI nanoTOF RAW（完整 header + 流式事件，>512MB 自动降级流式总谱）；Web/Qt imzML 连续未压缩二维谱图/成像（配对 ibd、标准 external CV 与 referenceableParamGroup）；Qt H5/NPZ 体文件与拖拽。Web 不把 ibd 或 H5/NPZ 当完整谱文件打开；PHI 自动校准/深度/报告有格式门禁。
- **谱图**：自动锁质量校准（sqrt + RANSAC；正极 ~12 ppm/负极 ~18-22 ppm 实测）、峰检测、分子式标注（HCNO 枚举 + Seven Golden Rules + TOF-DR 碎片库 + CAS 谱库 + 同位素评分 + 空间共定位）。Web 另有 go-to m/z、整数标注、LogY、积分窗显示。
- **峰表（Web 主工作流）**：多选（单击 toggle）、候选面板 + 置信度色芯片、饱和琥珀格、**每峰派生动作按钮（离子图/深度/3D 一键直达）**。
- **成像**：TIC/窗口离子图、RGB 三通道叠加（Web）、ROI 拖选统计、色图/色标/比例尺；Qt 另有图像运算/线扫描/Bin/XZ 截面。
- **深度**：**事件级多窗口精确曲线**（`pipeline/depth_profile.py::summarize_depth_windows`——一次 RAW 扫描任意多窗口；粗 summary 网格在宽量程下每 bin ~3.7 Da，窄窗会吞并邻物种，**不要走回头路**）、多曲线叠加 + Log Y + 界面检测 + 溅射速率→nm + 快速添加 m/z。
- **3D（Web）**：WebGL2 体渲染（MIP 用与 2D 共享的 inferno LUT / 等值面 / 轨道相机 / 官方式品红边框线框 / 无选中峰时默认 TIC 体）。Qt 侧 napari 完整保留。
- **QC 与报告**：QC 视图（校准摘要/锚点/双语排除原因）、Build Report（HTML/PDF/PPTX，`/reports/` 直达浏览器）。
- **一键目标离子报告（Web 峰表页）**：输入化学式/质量列表（半窗宽可调，0.3 Da 内吸附实测峰）→ `pipeline/ion_report.py::build_ion_report` 一次产出 PPTX（深度曲线 X 轴从 0 起 + 3D 每页 ≤2 张）+ 逐 cycle 深度 TXT + 3D 原图 + 审计/manifest + zip，走作业生命周期可取消。3D 为 `reporting/cube_render.py` 计数比例确定性渲染（颜色深浅/透明度 ∝ 局部离子密度，逐 cycle 平面内平滑、深度方向不平滑，无色标）。
- **3D 渲染调参（Web 峰表页，napari 式）**：「3D 渲染调整」对话框对单离子实时调参——γ、不透明度强度、低密度淡化/截断百分位/剔除阈值、平面平滑 σ、相机方位/仰角、稀疏点样式、颜色；`CubeRenderParams` 全参数有界校验，默认值即验收观感。服务端 `POST /api/cube-render` 预览/导出两种质量，**校准离子体积按窗口 LRU 缓存**（调参只重渲染，实测 008 In 重渲染 ~1.3 s）；导出高清 PNG 附参数 JSON 侧车。勾选「作为一键报告的渲染参数」后经 `cube-render-settings.js` 流入 ion-report 请求并记入审计。**三个一键预设（`web/js/cube-tuner-presets.js`，值经 008 扫参验证、钳制到服务端范围、泛型单测覆盖）**：①量子阱叠层（γ1.3/剔除 0.05/方位 30°/仰角 12°）——阱层水平堆叠且峰谷调制仅 ~2:1，默认 28°+ 仰角下视线斜穿全部阱层把调制平均掉，低仰角让视线沿层面长路径传播，层纹自然浮现；②基体元素（tau 2.0/γ1.0，相机不动）——默认消光 tau 8 下视线在前表面即饱和，均匀实心块反显"空心壳"，半透明后亮度随穿透路径平滑增长才能证明纵深均匀；③掺杂元素（溅点 1.6pt/仰角 15°）——占据率 ~1e-3 时自动走点云模式，γ/floor/tau 全部不生效，默认 0.8pt 溅点在报告尺寸下扩散尾部不可见。
- **AI 顾问（Web）**：峰表「✦ 启用AI辅助分析」→ 样品描述 → 物种建议表（校验质量+修正徽章）→ 一键应用深度曲线/谱图定位/匹配峰表。

## 6. 本地 LLM 集成历史（2026-08-26）

本节保留当时部署背景。当前模型标识和候选复核前端状态见本文 §1、§8 及 PROJECT_STATUS；历史部署不代表当前可用服务。

- 部署：LM Studio（`C:\Users\ljhtx\.lmstudio\models\ljhtxdy\Qwen3.8-27B-Q4_K_M.gguf`，官方量化版）。启动：`lms server start` + `lms load <model> --gpu max`（A5000 24G 全量 offload，~20 tok/s）。
- 服务端点 1234（OpenAI 兼容）；`server/llm.py` 是唯一 LLM 入口：`suggest_species`（建议+质量重算）、`review_candidates`（复核，后端就绪前端未接）。API：`GET /api/llm/status`、`POST /api/llm/suggest`、`POST /api/llm/review`。模型自动选最大参数量，`TOF_SIMS_LLM_MODEL` 可覆盖。
- 关键技巧见 §3（空 think 预填）；单测 `tests/test_server/test_llm.py`（mock，不依赖服务在线）。

## 7. 历史迭代摘要（2026-08-23 → 08-26，详见 PROJECT_STATUS 分节）

1. **Web UI 迁移**：FastAPI 后端 + 无构建前端，7 视图全实现，科学核心零复制。桌面快捷方式/启动器/图标链路修好（曾有旧目录名 `TOF-DR-v5-final` 残留路径两类故障）。
2. **深色主题 → 按用户要求改浅蓝白主题**（canvas 令牌 `web/js/theme.js` 与 CSS 同步）。
3. **钙钛矿深度数据实测**：T2（487MB 负极性）全流程 + 与官方 `~pb1.txt` 逐列对照 → **发现粗网格科学错误并发明事件级多窗口积分**（PO2⁻ 相关性 -0.09 → 0.97）。
4. **LLM 顾问集成**（§6）。
5. **多轮 UI 打磨**：峰表多选工作流、go-to/RGB/快速添加、官方式对齐细节（文件徽章/Σ 计数/色芯片/题注/线框）、3D 三重渲染 bug 修复（顶点串扰/浮点纹理/色带）。
6. E2E 审计套件扩展至 19-20 项 × 4 数据集 + 边界 10 项，全部常绿。

## 8. 当前边界与下一步候选

Web 手动校准和 JSON 列表导入导出已实现；当前工作流见 `WORKFLOW.md`。异步状态、降级原因、请求顺序和响应式 QC 已完成回归补强。可复现 Web 验证入口为 `scripts/test_web.ps1 -StartServer`，测试源 `scripts/web_e2e/` / `tests/web_unit/`，旧 `.validation/web_e2e/*.mjs` 仅作历史证据。最新验证结果统一见 `PROJECT_STATUS.md`。

1. **Web 谱图工具与子谱已迁移**：谱图页提供质量计算、有限同位素叠加、参考库候选匹配；独立子谱支持当前总谱裁切，以及原始立方体质量轴上的像素/ROI、周期求和/均值，带完整 CSV 和审计导出。当前校准总谱与原始粗网格质量轴不能混用；理论叠加和候选结果不会改写观测谱或峰表。Web 多变量分析（PCA/K-Means/MCR）、峰编辑 undo/redo 的入口分别在成像页和峰表页。
2. **LLM 候选复核面板已实现**：峰表中选择峰后打开复核，建议独立展示且不改写候选排序，修改需显式进入人工编辑器。候选质量继续遵循 PHI 核心的 neutral monoisotopic 约定。人工编辑后的报告保存当前峰表与原检测证据，不重跑自动标注。
3. **多样品对比视图**：M1/CD1/T1/T2/T3/M2/CD2 老化序列的磷酸信号扩散对比（cross-section 数据已就绪，用户测试预期见 `cross-section/测试预期.txt`）。
4. **008 逐质量深度对照**：TIC 已有逐值对照；质量窗对照必须先确认实际导出列、窗口和计数定义，不能以高相关性替代绝对计数一致。
5. **Qt MainWindow 拆分**：可按体显示、任务生命周期等职责逐批提取，先建立现有行为证据。
6. **一键目标离子报告（用户约束 2026-10-10；已固化为产品功能 2026-10-11）**：输入目标离子化学式列表即一键产出 PPTX 报告 + 原始数据打包——深度曲线逐 cycle TXT（表头含校准参数与质量窗口）、3D 分布 PNG 原图、审计摘要，与报告同目录并附 zip。实现在 `pipeline/ion_report.py` + `reporting/cube_render.py` + `server/ion_report_api.py` + Web 峰表页对话框（入口与双语见 §5）；聚焦测试 `tests/test_pipeline/test_ion_report.py`、`tests/test_reporting/test_cube_render.py`、`tests/test_server/test_ion_report_api.py`。端到端验收（2026-10-11，`.validation/acceptance_20261011/`，脚本可重跑）：008 led-Sapphire（410 cycles 正极性，加载 6 s）输入 Al/Mg/In/Ga，30 s 出报告；计数 Mg 33,089 / In 941,636 / Ga 23,830,921；PPTX 3 页 = 深度页 + 3D 两页；zip 含 4 张 3D 原图、410 行 TXT（列 cycle/TIC/Al/Mg/In/Ga）与审计包；渲染明/暗层分辨符合量子阱预期。调参面板验收（2026-10-13，`.validation/acceptance_20261013_cube_tuner/`）：体积缓存命中后重渲染 ~1.3 s，γ/剔除阈值/相机参数改变输出 PNG，高清导出 1.5× 超采样 + 参数侧车。预设扫参与三次界面冒烟（2026-10-14，`.validation/sweep_20261013/`）：量子阱/基体/掺杂三预设各经四轮/一组对照渲染定值，再经真实 UI 点击验证（滑块落位、预览渲染、Σ 计数与报告一致）；调优参数版 008 报告在 `.validation/batch_20261013/`。**证据留存提示（2026-11-28 核实）**：上述四个批次目录在本机已不存在，也不在现存导出快照内；原型脚本目录 `.validation/batch_20261010/` 同样不在原位，快照中该目录仅余一份当时的交接说明（快照内名称最晚的批次为 10 月 10 日）。本段的计数、页数和耗时是当时的记录，目前无法在本机复核；需要重验时用 `Examples/008` 重新执行报告与调参流程。
7. 长期改进及验收条件见 `MAINTENANCE.md`，尚未完成的科学风险见 `docs/PROJECT_STATUS.md`。

## 9. 验证与证据资产

- **历史证据导出快照（2026-11-28 核实）**：本机 `.validation/archive/validation_reports_20261111/` 是旧 `.validation/` 的一份导出快照（文件时间均为 2026-11-11；22 个批次目录 + 53 个根目录文件，共 477 个文件、18,701,589 字节）。下文及 PROJECT_STATUS 所引的 `.validation/<批次>/`、`.validation/audit_*.png`、`.validation/full_flow_demo.mp4` 等路径已不在原位，先到这个目录下按原相对路径查找（快照只是部分导出，未必每条都能找到）；例如录屏在 `.validation/archive/validation_reports_20261111/full_flow_demo.mp4`。快照不含 10 月 11 日之后的批次（见 §8.6），也不是 `.validation/` 的完整副本。它属于本机证据，永不提交。
- Web E2E：`scripts/test_web.ps1 -StartServer`，源码 `scripts/web_e2e/`；执行前 `npm ci`，使用本机 Edge。当前证据位置见 PROJECT_STATUS；`.validation/web_reports/` 为报告包；旧 `.validation/web_audit/` 历史截图已不在本机，也不在 §9 的导出快照内。
- 新增交互回归：`--cases curation,multivariate`；实际本地模型复核使用 `--cases candidate_review --llm-mode live`。均需独立服务。窗口启动器通过 `/api/health` 校验应用、版本协议和来源目录，拒绝复用其他服务，默认端口的日志在 `.logs/tof_sims_web_8765.log`。
- 谱图工具与子谱回归：`scripts/test_web.ps1 -StartServer -Cases spectral_tools,subspectra`，先跑公式工具可验证未加载数据的计算。真实 RAW 对值、浏览器截图和本轮完整门禁位置见 `PROJECT_STATUS.md`。
- Qt 侧：全流程录屏 `full_flow_demo.mp4`、`audit_*.png`、`ui_full_audit.py`/`ui_full_flow_recording.py`，均只在 §9 的导出快照内（原 `.validation/` 路径已不保留）。
- 深度对照证据：`cross-section/Depth-Profile/`（官方导出）vs `summarize_depth_windows`（PROJECT_STATUS 有逐离子比值/相关性表）。
- 与 TOF-DR 的逐项比对：`docs/TOF_DR_BACKEND_AUDIT.md`；RAW 二进制逆向：`docs/phi_raw_format_forensics.md`；官方 UI 取证：`docs/TOF_DR_UI_WORKFLOW_REVIEW.md` + `Examples/tof-dr-process/` 截图。

## 10. 提交纪律

- 每个行为变更 = 聚焦测试 + 完整质量脚本通过后才能交付。
- PHI RAW 解析、校准、深度逻辑的改动，必须提供 `Examples/`/`cross-section/` 或 TOF-DR 导出的对照证据，不能用推测代替。
- 文档受治理测试约束（`tests/test_metadata/test_project_handoff.py`）：docs/ 只允许现行文档集合、动态测试计数只准出现在 PROJECT_STATUS、双启动器契约等——改文档前先读该测试。
- `.validation/` 是 gitignored 产物目录，永不提交。
