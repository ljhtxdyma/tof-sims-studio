# TOF-SIMS Studio

面向 PHI nanoTOF RAW 数据的本地科学分析工作台，提供 Web UI、Qt GUI 与 CLI，对标商用 TOF-SIMS 软件（PHI TOF-DR、IONTOF SurfaceLab）。

项目作者：苏州国家实验室 / 刘嘉辉

## 文档导航

| 文档 | 内容 |
| --- | --- |
| [PROJECT_INDEX.md](PROJECT_INDEX.md) | 混合工作区目录地图，先看这里定位模块 |
| [docs/HANDOVER.md](docs/HANDOVER.md) | 交接文档：上手路径、坑点、能力与下一步 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 分层架构与模块职责边界 |
| [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) | 当前能力、最新验证结果与已知风险 |
| [docs/MAINTENANCE.md](docs/MAINTENANCE.md) | 目录归属、Git 边界、文件清点、备份与发布维护 |
| [docs/OPEN_SOURCE_ECOSYSTEM.md](docs/OPEN_SOURCE_ECOSYSTEM.md) | 开源生态、适用边界与采用决策 |
| [docs/WORKFLOW.md](docs/WORKFLOW.md) | 从 RAW 到报告的完整分析流程 |
| [docs/phi_raw_format_forensics.md](docs/phi_raw_format_forensics.md) | PHI RAW 二进制格式逆向记录 |
| [docs/TOF_DR_BACKEND_AUDIT.md](docs/TOF_DR_BACKEND_AUDIT.md) | 与 PHI TOF-DR 后端行为的逐项比对 |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 开发分支、审阅提交、回滚与验证要求 |

## 持续开发

正式产品在 `tof_sims_studio/`，回归测试在 `tests/`，环境与验收工具在 `scripts/`。持续开发使用 GitHub 私有仓库 [ljhtxdyma/tof-sims-studio](https://github.com/ljhtxdyma/tof-sims-studio)，以 `origin/main` 为协作基线；上传、备份与实际 CI 结果见 [项目状态](docs/PROJECT_STATUS.md)。有仓库访问权限的开发者可在新目录克隆：

```powershell
git clone --branch main --single-branch https://github.com/ljhtxdyma/tof-sims-studio.git tof-sims-studio
cd tof-sims-studio
```

开始开发先检查 `git status --short --branch`，更新 `origin/main` 后建立主题分支；提交前运行 `python scripts/repository_guard.py`，只暂存明确路径，再运行 `python scripts/repository_guard.py --staged` 并审阅 `git diff --cached`。主题分支推送到同名远端分支，通过 PR 审阅后合入 `main`；科学和交互行为仍需完成对应质量门禁，步骤见 [贡献指南](CONTRIBUTING.md)。首次上传不等于 CI 已通过。

真实数据、厂商参考和本地产物保持原位，需独立备份和恢复。GitHub 的新增历史只纳入维护源码；首次发布快照与本地整理快照的文件树相同，父提交历史不同。旧历史及其大型对象仍在本机，以本地标签 `baseline/2026-10-02` 保留（指向整理快照，其父提交即接入 GitHub 前的旧 `main` 末端），不能合入新 `main` 或用 `--all` / `--tags` 推送。详见 [维护指南](docs/MAINTENANCE.md)。

## 能力概览

### 数据导入
- PHI nanoTOF RAW（`.raw`）— 完整 header + event-stream 流式解析
- imzML（`.imzML` + `.ibd`）— 连续、未压缩二维 MSI；Web/Qt 谱图与离子成像。PHI 专属校准、事件深度与自动报告需 RAW。
- H5/NPZ 3D 体积数据 — Qt 三维工作区；Web 不支持直接打开预积分体数据。

以下是整个软件的能力集合。Web 提供谱图、峰表、成像、深度、三维、QC、对比、系统八视图，支持人工峰编辑、撤销重做、AI 候选复核、谱图工具、独立子谱、稠密数据多变量分析及多样品深度对比。体文件工具通过 Qt 使用。各入口与实际测试证据见 `docs/PROJECT_STATUS.md`。

### 谱图分析
- 自动锁质量校准（sqrt-mass 模型，RMS 与适用性以每次 QC 为准）+ Web/Qt 交互式校准对话框
- 噪声感知峰检测（sqrt 质量网格，亚 bin 抛物线峰心精化）
- 分子式标注（HCNO 枚举 + Seven Golden Rules + TOF-DR 碎片库 + CAS 参考谱库）
- 同位素模式评分（SIRIUS 式自适应权重）+ 空间共定位佐证
- Web/Qt 谱图工具：中性单同位素质量计算、有限范围同位素叠加、参考库候选匹配。理论强度仅作相对显示，匹配分数不是身份概率。
- Web 独立子谱：当前总谱裁切，或原始立方体质量轴上的像素/ROI、周期求和/均值，完整 CSV 与审计 JSON 导出；Qt 另支持多个子谱窗口。

### 离子成像
- TIC/单离子成像 + RGB 三通道叠加 + 图像运算（加减乘除）
- ROI 统计（mean/sum/std/median/min/max）
- 地形条带 + 线扫描 + XZ 截面（经验证的负极 PHI 钙钛矿方法；正极自校准不支持）
- napari 2D/3D 渲染（等值面、相机预设、转盘录像）

### 深度剖面
- 流式深度重建（frame-marker 循环分割，支持 470MB+ 大文件）
- 深度轴转换（溅射速率 → nm）+ 自动界面检测
- 多离子深度曲线叠加

### 目标离子报告（Web 峰表页）
- 「目标离子报告」一键生成：每行输入一个化学式或质量数（半窗宽可调，0.3 Da 内有实测峰时自动吸附峰位），产出 PPTX（深度曲线页 + 3D 分布页，每页至多 2 张）、逐周期计数 TXT、3D 原图 PNG、审计 JSON 与原始数据包 zip。深度曲线与离子体均用事件级精确窗口积分，默认保留全部溅射周期；3D 立方体由不依赖 Qt/OpenGL 的确定性软件渲染器绘制，Z 轴按立方体比例拉伸仅为显示效果。
- 「3D 渲染调整」：对单个离子的 3D 分布实时调参（伽马、不透明度强度、低密度淡化/截断/剔除、平面平滑、相机方位/仰角、稀疏点样式、颜色），内置量子阱叠层、基体元素、掺杂元素三个预设视角；可导出高清 PNG（附参数 JSON），也可把当前参数带入一键报告。渲染参数只改变显示，不改变计数。

### 多变量分析
- Web/Qt：PCA（Poisson 缩放）、K-Means（TIC 归一化）、MCR-ALS。Web 在成像页选择算法、分量数和周期，显示结果图、定量摘要及来源；需要支持尺寸内的稠密立方体，不支持流式数据。
- Python 核心 API：t-SNE / UMAP（UMAP 需安装 `umap-learn`）；尚无 Web/Qt 操作入口。

### 多样品深度对比（Web）
- 「对比」视图可选择 2–16 个负极深度剖面 RAW（扫描目录勾选或每行输入一个路径），按已验证的负极截面方法逐样品自校准，并用同一组目标离子窗口（I、Br、Ag、InO、PO₂、C₂N、C₂NH、BO₂、PbI₂、PbI₃）累计全图逐周期原始计数。
- 结果给出逐周期归一化分数/原始计数曲线（按样品着色）、样品汇总表（周期数、校准 RMS、拟合峰数、各离子总量）、警告、方法与逐样品校准证据，并可导出 tidy CSV。曲线只按原始周期序号对齐，不做拉伸、平移或溅射速率换算；正极/未知极性样本被明确拒绝。

### 质量控制与报告
- QC JSON（校准 RMS、置信分布、排除锁质量原因）
- QC 可视化面板（校准/置信/intake/参考对比）
- 死时间校正数学函数（非扩展型 TDC，Python 核心 API）。Qt 死时间设置仅记录参数，未应用到谱图、图像或报告。
- HTML 报告（数据驱动 Methods section）+ PDF + PPTX
- 谱图 publication 图片导出（PNG/SVG/PDF，300 DPI）
- 可审计结果包（manifest、provenance、warnings、路径安全）
- Web 人工峰编辑后的报告保存当前峰表、原始检测证据和编辑审计，不重新自动标注；此类导出只包含当前谱图证据。

### 用户体验
- 中英双语 Qt 工作台（7 个视图，Ctrl+1..7）
- Qt 拖拽打开文件（.raw/.imzML/.h5/.npz）；Web 使用目录浏览或完整本地路径。
- 校准状态芯片（状态栏永久显示 CAL <RMS> ppm / NOT CALIBRATED）
- 加载失败弹点名坏文件的错误对话框（坏文件不进最近列表）
- 选中峰派生视图快捷键：Ctrl+M 离子图 / Ctrl+D 深度曲线 / Ctrl+Shift+3 三维
- 流式操作真实进度条；长操作后台执行不冻结 UI
- 会话持久化（窗口几何、最近文件、溅射速率、死时间）
- RAW 头文件查看器（Tools 菜单，7 个分类表格；另有独立 `RAWHeaderViewer/` 零依赖工具）
- 能力/插件仪表盘
- undo/redo 峰编辑历史 + 跨会话操作日志

## 快速开始

首次使用或修复运行环境：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_runtime.ps1
```

开发验证需要 Node.js 22+。运行质量检查（ruff + compileall + pytest + Web 单元测试）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\quality.ps1
```

真实数据/厂商对照（36 项 `slow` 测试，需要本机 `Examples/` 与 `cross-section/raw/`）：

```powershell
.\.venv\Scripts\python.exe scripts\scientific_gate.py
```

Web 浏览器回归使用锁定依赖及本机 Edge，自动创建合成 RAW、启动独立本地服务并清理测试进程：

```powershell
npm ci
powershell -ExecutionPolicy Bypass -File scripts\test_web.ps1 -StartServer
```

Web 谱图工具栏的「手动校准」支持参考峰预览、应用、恢复及 JSON 列表导入导出。应用后重新检测峰并更新候选，所有积分窗口使用当前校准。手动校准报告保留当前结果与审计记录。操作和精度边界见 [工作流](docs/WORKFLOW.md)。

启动 Web UI（本地服务器 + 浏览器，推荐）：

- 双击 `launch_tof_sims_web.vbs`（可创建桌面快捷方式；服务器已在运行时直接复用），或
- 命令行 `.\.venv\Scripts\python.exe -m tof_sims_studio serve`（浏览器自动打开 http://127.0.0.1:8765）

启动 Qt 桌面 GUI：

```powershell
.\.venv\Scripts\python.exe -m tof_sims_studio
```

分析单个 RAW 文件：

```powershell
.\.venv\Scripts\python.exe -m tof_sims_studio.cli analyze Examples\009_TOF_Pos_Sample_led-Sapphire.raw --out output
```

批量导出 ASC 训练数据：

```powershell
.\.venv\Scripts\python.exe scripts\export_all_asc.py
```

独立 RAW 头文件查看器（拖拽即可）：

```
双击 RAWHeaderViewer\start.bat，把 .raw 文件拖上去
```

## 技术栈

- Python 3.10+, PySide6/QtPy, napari, matplotlib, numpy, scipy, scikit-learn
- h5py, imageio, python-pptx, reportlab, pyimzML (optional)
- Web UI：FastAPI + uvicorn 后端，无构建原生 ES Modules 前端（canvas 2D 谱图/离子图 + WebGL2 体渲染）

## 双前端说明

科学核心（`core/` + `pipeline/`）只有一份，两套前端共享：

- **Web UI**（`server/` + `web/`，`serve` 子命令）：本地 FastAPI 任务 API（加载/标注/深度/3D/报告/多样品对比全部后台 Job + SSE 进度/取消），浏览器端 8 视图工作台。自动/手动校准、深度曲线、WebGL2 三维体渲染、HTML/PDF/PPTX 报告全流程可用；可复现验证见 `scripts/web_e2e/README.md`。
- **Qt GUI**（`ui/`，默认入口）：napari 渲染、交互校准对话框、多变量分析对话框等完整功能保持不变。
