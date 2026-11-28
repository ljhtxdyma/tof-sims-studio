# TOF-SIMS Studio Architecture

TOF-SIMS Studio 是分层的离线科学分析工作台。核心原则是：专有格式与数值算法独立于 Qt；科学结果不静默产生，参数与证据通过操作记录、结果包或明确状态呈现；重型可视化和插件按需加载并可降级。

## 分层

```text
tof_sims_studio/
  core/          RAW 读取、事件、数据模型、预处理、分析与标注
    io/            格式读取器（PHI RAW + imzML）
    analysis/      峰检测、PCA/K-Means/MCR、截面、深度轴、死时间、ROI 统计
    annotation/    分子式枚举、同位素评分、参考谱库匹配
    preprocessing/ 裁剪、质量过滤、TIC 归一化
    imaging/       RGB 叠加、图像运算
  pipeline/      单文件/批处理、深度分析、XZ 截面、图表和峰标注编排
  qc/            输入与结果质量控制
  validation/    TOF-DR 导出读取、ASC 写回和数值对照
  plugins/       懒加载第三方格式/分析适配器
  platform/      能力状态注册表
  results/       manifest、路径安全和可审计结果包
  reporting/     HTML（数据驱动 Methods）/PDF/PPTX 导出、napari 体渲染图、
                 软件立方体渲染器（cube_render，无 Qt/GL）
  server/        Web 后端（FastAPI，Qt-free）：任务 API 与 SSE
  web/           无构建浏览器前端（ES Modules + canvas 2D + WebGL2）
  ui/            Qt 工作台、7 个视图、双语、3 个 Mixin
  workers/       可取消、带代际隔离的后台任务（7 个 worker）
  profiling.py   RAW 流式性能剖析（cProfile + wall-clock）
```

## 数据流

```mermaid
flowchart LR
    A["PHI RAW"] --> B["core.io + event parser"]
    B --> C["DatasetMetadata / spectrum / cycle stream"]
    C --> D["QC"]
    C --> E["calibration + peak candidates"]
    C --> F["images / profiles / volume"]
    D --> G["OperationRecord / result package"]
    E --> G
    F --> L["visible result views / result package"]
    G --> H["Results & Activity"]
    G --> I["HTML / PDF / PPTX / CSV / images"]
    L --> I
    J["TOF-DR ASC/TXT/DAT"] --> K["validation comparators"]
    B --> K
```

## UI 状态流

```mermaid
stateDiagram-v2
    [*] --> NoData
    NoData: 五步分析引导
    NoData --> Loading: Open / Ctrl+O / 拖拽文件 / 最近文件
    Loading --> Spectrum: dense 或 streamed spectrum ready
    Loading --> NoData: error（弹对话框）且原来无数据
    Loading --> PreviousView: error / cancel 且已有数据
    PreviousView --> Spectrum
    Spectrum --> ResultViews: Ctrl+1..7
    ResultViews --> Spectrum
    ResultViews --> Loading: Open another RAW
    Spectrum --> NoData: Clear spectrum
```

日常工作区只有一个主视图栈：Spectrum、Images、Profiles、3D、Peaks、QC（Ctrl+1..6）+ System（Ctrl+7，工具性质）。顶部 Open/Build Report 是全局命令；第二层 context bar 只展示当前视图命令。选中峰的派生视图（离子图/深度曲线/3D）通过 Analyze 菜单 + `Ctrl+M/D/Shift+3` 全局可达。

Matplotlib 谱图是 CPU 路径，默认线性 Y、X≥0，并提供鼠标导航；`Log Y` 是显式可切换显示模式。主科学视图占据左侧全高区域，Workspace 与 Results & Activity 作为互斥的右侧信息面板，避免纵向压缩谱图。napari/OpenGL 仅在 Images/3D 首次需要时创建；初始化失败时保留谱图、元数据和报告能力，并显示明确降级信息。

## 可审计操作

`core.operation_record.OperationRecord` 是已接入操作的展示合同。当前覆盖数据导入、自动/手动校准、峰搜索、TIC 归一化、质量过滤、PCA/K-Means/MCR，以及谱图/图像导出。自动分析和批处理以结果包、manifest 与 Activity 呈现；其他尚未接入的动作只写 Activity/状态栏，不能被描述成已有结构化记录。

操作记录的通用字段包括：

- 操作标识、状态、数据集和时间；
- 输入参数和数值结果；
- 可用时的表格证据与说明；
- 解析器、算法或输出路径来源。

Results & Activity 负责 Result、Evidence、History 和 Activity 四种视图。带质量值的 Evidence 行可反向定位、居中并高亮左侧谱图，因此操作记录既是审计入口，也是结果到原始信号的导航入口。校准对话框与 QC 面板共享同一参考峰、系数和残差信息，避免“计算完成但无法知道用了什么”的黑匣子。

自动 lock-mass 拟合被接受后，同一个带标识的变换必须且只能应用一次到展示轴与 `ApplicationController` 的有效质量轴；预处理替换强度数据时保留该校准来源，载入新数据时才清除。质量过滤、峰搜索和离子成像都读取这条有效轴，禁止出现“图上已校准、计算仍用厂商原轴”的分叉状态。校准状态由状态栏永久芯片（`CAL <RMS> ppm` / `NOT CALIBRATED`）反映，值取自校准记录的 `results["RMS residual (ppm)"]`。

## 后台任务与取消

- Web `ServerState` 的加载先在局部构建数据集和流式总谱，再加锁发布。`/api/open` 在任务入队前预留独立请求序号，后来的请求和 `clear()` 使旧加载失效；数据集代次在成功加载、清空、校准应用或恢复时递增，失败/取消保留既有数据及派生结果。
- Web 标注、深度、窗口曲线、三维和报告在最终写入处以同一把锁检查取消、数据集代次和操作请求序号；同类操作以后提交的请求为准。昂贵的计算与编码在锁外完成。深度窗口缓存身份包含标签及精确上下界，并发布显示窗和原始质量轴窗。加载模式、降级原因和科学分析许可持续保存在状态中。
- `pipeline/manual_calibration.py` 提供参考列表校验、√m 线性拟合、残差证据、重新标注和积分窗逆变换；`server/calibration_api.py` 只编排生命周期。原始高分辨总谱单独缓存，避免重复应用叠加校准。手动和自动标注共享请求序号，成功后 `invalidate_derived()` 清除旧缓存及任务权限。
- `pipeline/calibrated_report.py` 导出当前手动结果及完整证据，不复用会自动重新校准的分析入口。前端以 `RequestScope`/`datasetRevision` 校验响应身份，`JobController` 管理提交、取消和收尾；科学计算仍只在 Python 确定性管线。
- `pipeline/report_volume.py` 统一报告与 Qt RAW 离子体的显示窗逆映射和精确事件积分，发布显示窗、来源窗、校准与逐周期计数；报告不得以粗质量 bin 代替已指定的积分端点。Qt 连续手动校准的原始轴到显示轴变换同样由该管线组合，UI 只保存状态与发布证据。
- `pipeline/ion_report.py` 的一键目标离子报告是面向用户的编排：目标窗口定义在显示（校准）质量轴上，深度计数取自事件级 `summarize_calibrated_depth_windows`，离子体取自 `build_calibrated_ion_volume`，两者都按同一套精确、包含端点的事件窗口规则和当前校准积分；默认保留全部采集周期，结果包（PPTX、逐周期 TXT、3D PNG、审计 JSON、zip）记录校准、窗口、总计数和渲染参数。
- `reporting/cube_render.py` 是纯 numpy/scipy/matplotlib(Agg) 的确定性立方体渲染器：所有视觉参数集中在有界校验的 `CubeRenderParams`，默认值即验收观感。`server/cube_render_api.py` 只做生命周期编排——按（来源、数据代次、窗口）缓存校准离子体积，调参时仅重渲染；预览与导出共用同一条确定性渲染路径，导出附参数 JSON。渲染参数不进入科学载荷，立方体的 Z 轴拉伸仅为显示比例，不是物理标定。
- 7 个 QThread worker 全部在窗口关闭时停止（closeEvent 等待 1.5s 后拒绝关闭）；结果槽以 `sender()` 身份 + dataset 代际双重守卫，过期结果不进入 UI。
- 深度/离子体/截面流式 pass 通过 `core.cancellation.cancellable_progress` 检查中断并上报逐循环百分比；标注（逐峰 + 逐 chunk 流式建谱）、自动分析（阶段间 + 子管线穿透）与批处理（逐文件）通过 `should_cancel` 钩子协作取消，`AnalysisCancelled` 静默收尾、不记为失败。PCA/KMeans/MCR 单次 sklearn fit 仅入口/收尾检查点生效（无 mid-fit 钩子）。
- `_run_busy`（Compound ID、跨样品对比等）在后台线程执行、UI 线程泵送事件循环，长操作期间窗口可拖动。
- 标注/分析/自动分析 worker 已接入取消检查点；残留限制仅为 sklearn 单次 fit 不可中途打断（见 PROJECT_STATUS 已知未修）。

## 结果面板弹出策略

`_publish_operation(reveal=False)` 为默认：常规操作只更新 Results & Activity 内容，不强制弹出（避免布局跳动）。仅两类操作强制弹出：错误路径（`_publish_failure`）与用户显式对话框动作（手动校准 Apply——查看残差正是该操作的目的）。

## 入口与运行环境

- `tof_sims_studio/__main__.py` 是唯一 GUI/CLI 分派和启动诊断实现。
- `tof_sims_studio.__init__.main` 只是兼容委托。
- VBS 固定项目根、解释器与 `PYTHONPATH`，并校验导入身份。
- `setup_runtime.ps1` 以 editable 模式安装，防止源码和 site-packages 双版本漂移。

## TOF-DR 资产边界

厂商资产按以下优先级逐项解析：`TOF_DR_HOME` → `TOFDR_HOME` → 仓库 `reference/Database` → `C:\TOF-DR\Database` → 打包回退资源/内置小表。不完整的高优先级目录不会遮蔽后续资产。库缺失与使用回退必须在调用界面或结果包中可区分，不能假装完整库已接入。COM 接口调查记录在 `TOF_DR_BACKEND_AUDIT.md`，当前不代表 Studio 已依赖或控制 TOF-DR 后端。

## 扩展规则

维护分区和发布门禁见 [MAINTENANCE.md](MAINTENANCE.md)。科学层的静态依赖边界由 `tests/test_metadata/test_architecture_boundaries.py` 检查，现有反向依赖例外按文件列明，不能扩散。Web 任务管理器只保留有界的近期进度和已完成任务：默认每任务最近 256 个事件、128 个完成任务软上限、60 秒取结果宽限和 1 小时过期；活跃任务与正在消费的 wait/SSE 受保护，管理器活动时惰性清理。此历史用于会话进度，不替代持久审计结果包。

参考结果比较先要求质量/周期轴或图像尺寸匹配；不匹配发布 `incompatible`，不以行号插值或像素平铺制造可比性。通过的相关性仍仅表示所选信号形状相似，不能单独证明绝对计数、图像配准或分子身份一致。

- 新格式实现 `core.io.base_reader.BaseReader` 并注册到 reader registry。
- 新算法接受标准数据结构，不接受 Qt widget。
- 新插件先进入能力注册表和测试，代表性数据验证后才可进入默认 pipeline。
- 新 UI 命令复用 canonical QAction，不创建第二套业务路径。
- 新的用户可见科学操作必须明确选择 OperationRecord、结果包/manifest 或可见状态作为证据入口，不能只在后台计算。
