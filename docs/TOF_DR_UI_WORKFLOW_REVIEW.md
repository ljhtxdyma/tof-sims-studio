# TOF-DR 官方软件界面与工作流程取证（截图分析）

来源：`Examples/tof-dr-process/` 6 张截图（TOF-DR 3.4.0.7 64-Bit，样品 `001_Neg_1_#1~pb1.tdc`，负极性，100µm 扫描，1,457,737 cts）。
整理日期：2026-08-18。性质：界面级取证——功能和参数以截图可读内容为准；标 ⚠ 的为从控件名推断、未验证的行为。

## 1. 官方软件的核心交互模型

**峰列表（Peak List）是唯一的中心数据对象**。所有视图（Spectra / Images / Profiles / 3DImage）都是峰列表的投影：

- 每个峰有：`Formula`（可空）、`Mass`、`LoMass`/`HiMass`（**显式积分窗口**）、`Counts`、`RSF`（相对灵敏度因子，半定量用）、`Species Color`。
- 每个峰有一组**输出参与开关**：`Imaging` / `3D-Imaging` / `Profiling`（勾选决定该峰是否进入对应视图），以及 `Blanking` / `Auto Calibrate` / `Auto Evaluate` / `Auto Normalize`（⚠ 自动化批处理开关）。
- 右侧常驻 peak 树（`(All Peaks)` → 文件节点），New Peak / New Group / Split 管理。

**主工具栏永远固定 15 个全局动作**：Open / Save / Save All / Print / Clear / Playback / Spectra / Images / Profiles / 3DImage / Peaks / Printouts / Review / Slides / SIMetric；第二行是**视图上下文工具**（随视图切换）。

## 2. 逐屏提取

### 屏 1 — 打开 RAW → 总谱

- 黑底黄线谱图；显著峰自动打**整数质量标注**（13, 17, 25, 41, 46, 49, 62, 80, 90, 115, 118, 183）。
- 左上常驻 `Integral: 361955`（当前显示范围总计数）；右上文件横幅含极性/扫描尺寸/总计数。
- Y 轴标题自带 bin 宽：`Counts (0.36 amu bin)/1E4`。
- 上下文工具：Spawn（选区派生新谱窗）、Cursor（测量光标）、New、Image、Profile、Scale、Log/Lin、**Expander ×10**（低强度区放大）、Annotate、Amu、Info、Peak ID、Cmpd ID、Go Mass、Calibrate、AutoCalib、Add/Sub（谱图加减）、Isotopes、Delete。
- 状态栏：`Done (1.5E6 0.0 0 0 226 0 0 0)`（⚠ 采集统计）。

### 屏 2 — 质量校准对话框

- 三段式：顶部全谱（红色游标线）+ 左下**当前锁峰放大图**（`Integral 11227 / Centroid 49.0078 / MassRes 2546.47`）+ 右侧锁峰表。
- 锁峰表列：`Formula | Mass(amu) | Mass dev(mamu) | ppm`（逐峰偏差，CH +1.85 / C2H -2.26 / C4H +0.66 ppm）。
- 底部状态行：`Slope: 20716.61 [2.65173]`、`Intercept: 23153.12 [2.96360us]`、**`Correl.: 1.0000000000`**、`Mass Dev.: 0.04`、`ppm: 0.08`。
- **校准列表可持久化复用**：`Load...` / `Save...`（把一组锁质量峰存盘，套用到同批其他样品）；`Add/Delete/Update Peak in Calib. List` 手动维护。
- `Auto Calib.` 一键自动；`Score ML`（⚠ ML 辅助打分）；Formula/Mass/Channel 手工录入（Channel 直达飞行时间通道 168180.8629）。

### 屏 3 — 峰识别与化学式标记（Peak Window）

- 左：峰表（Formula / Mass / Counts），行首带物种色块；底部 `4 peak(s)`、`New Peak`。
- 上全谱 + 下**选中峰放大**：显示该峰的积分窗边界（红色竖线 117.997/118.133）、`Integral 32010 / Centroid 118.0548 / MassRes 2343.07`，并自动标注同位素卫星峰（118.004 / 118.041 / 118.056 / 118.125 / 118.151）。
- 右侧面板即"峰属性编辑器"：Formula、Mass Low/High、Centroid、**RSF 1.000**、输出开关（Imaging ✓ / 3D-Imaging ✓ / Profiling ✓ / Blanking / Auto Calibrate / Auto Evaluate / Auto Normalize）、RAF（⚠）、Species Color 下拉。

### 屏 4-1 — 表面成像

- 左：图像清单（与峰列表同源，含 Total_Ion），行首色块与图像颜色对应。
- 多图**网格平铺**，每图固定标注：`名称 - 质量 (256x256)` + `Cts: 12590; Max: 3; Scale: 10µm`（总计数 / 最大像素计数 / 比例尺）。
- hot（黑-红-黄-白）色标 + 右侧 colorbar（0–3.0）；选中图黄色高亮标题。
- 上下文工具：`Bin 4`（**像素合并降噪**）、Zoom、Color bar、Squares、Log/lin、Copy、Empty。

### 屏 4-2 — 深度曲线

- 左表带 `LoMass / HiMass / ROI` 列（每条曲线的积分窗与 ROI 来源可见）。
- **Log Y 为默认**；曲线右端直接标物种名（颜色匹配）；X 轴 `Time (Seconds)`。
- 上下文工具：Labels、Log/Lin、Scale、SIMetric。

### 屏 4-3 — 三维成像

- 中央 3D 视图：红色等值面模型 + 线框包围盒 + 轴三向标。
- **Model Creation：Lower/Upper Threshold 双滑块 → Make Model**（等值面由强度阈值显式定义）；Show Model Outline。
- Model Properties：Select Model、Color、Opacity、Visible、Delete（多物种模型叠加管理）。
- 右侧**三正交投影面板**（X-Y / Y-Z / X-Z）与 3D 同屏对照。

## 3. 历史差距矩阵（2026-08-18 起的快照）

下表保留当时发现与随后补充的实施记录，不作为当前功能清单。G1/G2 数据字段已在下一节所记迭代加入；当前入口与适用范围以 WORKFLOW、PROJECT_STATUS 为准。

| # | TOF-DR 能力 | Studio 现状 | 差距级别 |
| --- | --- | --- | --- |
| G1 | 峰含显式积分窗 LoMass/HiMass，下游全部读该窗口 | Peak 无积分窗字段；成像/深度按中心质量+容差即时计算 | **高**（数据模型层） |
| G2 | 每峰 RSF 字段（半定量） | 无 RSF 概念 | **高**（定量能力） |
| G3 | 每峰输出参与开关（Imaging/3D/Profiling）+ Species Color | 无；派生视图按需手动触发 | 中（工作流模型） |
| G4 | 校准列表 Save/Load 跨样品复用 | ✅ 已落地（2026-08-20）：JSON 列表 Save/Load，载入时观测质量自动重锁 ±0.15 amu 局部极大值，系数只作来源记录，应用时审计注明列表文件 | ~~高~~ 已解决 |
| G5 | 校准对话框显示相关系数、Slope/Intercept 双表示、Channel 值 | 部分落地（2026-08-20）：Correl.（Pearson r，10 位小数）入拟合摘要与审计；Channel 无数据源（RAW 解析未暴露飞行时间通道），暂不实现 | 低 |
| G6 | 谱图自动整数质量标注 + Expander 低强度放大 + Spawn 选区派生 | 已落地（2026-08-20）：整数质量标注（Marks，默认开）+ Expander ×10（与 Log Y 互斥）+ Spawn Sub-Spectrum（框选区间派生独立子谱图窗口，无框选时取可见窗口） | 中 |
| G7 | 离子图标注 Cts/Max/Scale + 10µm 标尺条 + Bin 合并 | ✅ 已落地（2026-08-20）：交互视图活动图层信息条（名称 — Cts/Max/尺寸/µm每像素）+ napari 比例尺（既有）+ Bin Pixels 2/4/8 块求和合并（计数守恒、像素尺寸同步缩放、可审计） | ~~中~~ 已解决 |
| G8 | 深度曲线表含 LoMass/HiMass/ROI 列，Log Y 默认 | ✅ 已落地（2026-08-20）：Profiles 左侧曲线表（Curve/m/z/LoMass/HiMass/ROI，颜色标识、可拖动分栏）+ 曲线右端物种标注；Log Y 默认本就有 | ~~低~~ 已解决 |
| G9 | 3D 双阈值 Make Model + 三正交投影同屏 | 已落地（2026-08-20）：Lower/Upper Threshold（百分比）双阈值 + Make Model 等值面建模（上阈值截断饱和体素），3D 视图右侧 XY/XZ/YZ 三正交最大投影面板随渲染联动 | 中 |
| G10 | Playback 采集回放 / Slides / Printouts / SIMetric | 无对应物 | 低（使用频率存疑） |

**Studio 的独立能力与设计方向**：QC 可视化、操作审计（OperationRecord/Journal）、多变量分析、报告与结果包、中英双语、候选评分。所审截图中未见部分功能的对应入口，不能据此证明厂商软件没有这些能力；Studio 的具体入口、验证程度和边界见 PROJECT_STATUS。

## 4. 优化路线（按"AI 集成的本地数据自动分析平台"定位排优先级）

定位差异：TOF-DR 是**手工驱动的单样品交互软件**；Studio 应做到"官方能做的都能做，且由 AI 自动串链、批量执行、给出证据"。

### P0 — 数据模型对齐（G1/G2/G3，后续一切的地基）

**2026-08-18 已落地第一刀**：`Peak` 增加 `lo_mass`/`hi_mass`（显式积分窗）、`rsf`、`use_imaging`/`use_profiling`/`use_volume`、`species_color`；无显式窗口时按 apex±1.5 FWHM（下限 ±5 mDa）派生；持久化 schema v2（v1 兼容加载）；GUI 选中峰派生离子图/深度曲线/3D 体与自动分析离子图工件已按窗口积分（无窗口信息回退旧容差，历史结果不变）。

- ~~`core/peaklist.py` 的 `Peak` 增加字段与窗口派生~~（已完成）
- 待做：峰表面板显示/编辑窗口与 RSF；RSF 进入 ROI/积分统计的半定量输出；输出开关驱动各视图过滤。
- 验收：同一 RAW 用 TOF-DR 峰窗口与 Studio 积分窗分别积分，计数一致（对照 `reference_exports/`）。

### P1 — 校准工作流对齐（G4/G5）

**2026-08-20 已落地**：校准对话框新增 `Load List...` / `Save List...`（JSON schema v1，锁峰公式+观测/精确质量+拟合系数出处）；载入时观测质量经 `snap_observed_mass` 自动重锁当前谱图 ±0.15 amu 局部极大值；拟合摘要与审计记录新增 Correl.（Pearson r）。Channel 因 RAW 解析层无飞行时间通道数据而未实现。

- 验收：保存的校准列表套用到同批次 008/009，RMS 与逐峰残差进入 QC 证据。

### P2 — 谱图与成像交互对齐（G6/G7/G8/G9）

- 谱图：显著峰整数质量自动标注、Expander（Y 局部放大）、Spawn（框选区间派生子谱图视图）。~~（2026-08-20：全部落地，Spawn Sub-Spectrum 无框选时取可见窗口）~~
- 成像：图像标题 Cts/Max/Scale、交互视图比例尺、Bin 2/4/8 合并。
- 深度：曲线表补 LoMass/HiMass 列；3D：双阈值建模 + 三正交投影面板。~~（2026-08-20：全部落地）~~

### P3 — AI 辅助工作流候选（厂商对应能力未核实）

- 自然语言驱动："把 118 附近的峰识别一下并出离子图+深度曲线" → 由 agent 调 pipeline 完成并写审计记录。
- 分析报告 AI 解读段：基于 QC + 候选评分自动生成"样品成分与污染分析"草稿（候选不确定性显式保留）。
- 批量智能：同批样品自动复用校准列表 + 自动汇总对比报告。

## 5. 待用户确认的开放问题

1. 截图样品 001_Neg 的峰窗口（LoMass/HiMass）是手工框的还是 AutoCalib 自动给的？（影响 P0 默认窗口策略）
2. RSF 在你们的实际报告里用不用？（不用则 G2 降级）
3. Playback / SIMetric / Slides 日常是否使用？（不用则 G10 放弃）
4. 后续是否补录校准与 Peak ID 的操作视频，验证 ⚠ 推断项？
