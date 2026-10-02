# 开源生态与采用决策

核验日期：2026-09-26。范围覆盖质谱/MSI、科学数组存储、可视化及测试维护生态。以下记录官方来源、具体版本与许可声明，并结合当前代码判断采用方式；它不是所有开源软件的穷尽清单，也不代表上游库已在本项目通过科学或性能验收。

## 本轮落地与后续采用

本轮先吸纳可验证的工程原则：参考比较必须显式匹配坐标，后台任务历史和事件采用有界保留，缓存身份包含完整参数，开发脚本与发布包进入质量门禁。相应实现与新鲜测试结果见 [PROJECT_STATUS.md](PROJECT_STATUS.md)。没有新增重型运行依赖，也没有用第三方算法替换经过仪器对照的 PHI 解析、校准或事件深度路径。

下一步最值得试点的是限定范围的 imzML 互通及独立 reader 对照、插件能力与验证等级的明确呈现、科学不变量测试和性能历史。大数组后端应先定义块读取、命名轴、单位与校准来源，再在现有 HDF5 基础上比较 Zarr/Dask；依赖兼容范围与安装成本也必须纳入验收。

后文分别是 MSI 与基础设施的证据矩阵。事实、采用判断和未验证内容分开呈现；在线来源可能变化，实施时需固定选定版本并重新核验。长期维护及具体验收条件见 [MAINTENANCE.md](MAINTENANCE.md)。结构化调研快照保存在 `.validation/maintenance_20260926/`，本文件是版本管理中的长期入口。

## MSI 开源生态与本仓库采用建议

核验基准日：2026-09-26。此文为官方来源研究与本仓库代码对照，不是第三方库的安装、性能或科学准确性验收。调研部分未安装依赖、未修改产品源码。版本为检索当时所见发布渠道；release 标签不代表在线服务部署版本。

### 决策结论

优先完成可审计的 imzML 互通、明确插件真实能力、建立独立算法对照，再决定是否增加科学后端。材料 SIMS 的低质量离子、碎片及计数语义不能直接套用 MALDI、LC-MS/MS 的默认处理和鉴定模型。四个已锁定 Python 插件版本与本次 PyPI 所见版本相同，没有为追新而升级的证据。

### 项目比较

| 项目 | 已核实发布 / 许可 | 本仓库关系 | 推荐采用方式 |
| --- | --- | --- | --- |
| pySPM | [0.6.3，2025-05-23](https://pypi.org/project/pyspm/)；[Apache-2.0](https://raw.githubusercontent.com/scholi/pySPM/master/LICENSE) | 本仓库已经固定0.6.3，只有只读元数据探查适配器；没有 IONTOF 完整数据集读入路径。 | 已有 IONTOF 样本和对照导出后再推进；不得取代 PHI parser。 |
| pyimzML / imzML | [1.5.5，2024-11-04](https://pypi.org/project/pyimzML/)；[Apache-2.0（pyimzML 软件；不代表格式标准与所有词表资产均用同一许可证）](https://raw.githubusercontent.com/alexandrovteam/pyimzML/master/LICENSE) | 本仓库固定1.5.5；现有native reader已支持连续、未压缩二维；插件仅读元数据和单谱，尚无产品导出。 | 优先基于已固定版本增加严格限定的imzML导出与双实现往返核对，先保持现有reader边界。 |
| OpenMS / pyOpenMS | [3.5.0，2025-12-11](https://pypi.org/project/pyopenms/)；[BSD-3-Clause（OpenMS核心；第三方工具分别检查）](https://raw.githubusercontent.com/OpenMS/OpenMS/release/3.5.0/LICENSE) | 本仓库固定3.5.0；适配器只提供版本/对象存在和mzML元数据读取，没有采用OpenMS科学算法。 | 用于质量/同位素独立数值对照或明确单个算法benchmark，暂不扩大默认runtime。 |
| matchms | [0.33.1，2026-06-08](https://pypi.org/project/matchms/)；[Apache-2.0](https://raw.githubusercontent.com/matchms/matchms/master/LICENSE) | 本仓库已固定0.33.1并提供CosineGreedy pair；当前CAS候选匹配仍在确定性自有核心。 | 先做同极性SIMS谱的可审计对照评估，显式峰选择、单位、容差、缩放与matched count，不静默改CAS排序。 |
| Cardinal | [3.14.0，单包发布日期未核实](https://bioconductor.org/packages/release/bioc/html/Cardinal.html)；[Artistic-2.0  /  file LICENSE（所开LICENSE为Artistic2全文）](https://bioconductor.org/packages/release/bioc/licenses/Cardinal/LICENSE) | 本仓库r.cardinal仅R package/version probe；无数据交换或算法执行产品路径。 | 借鉴run/sample/feature模型和明确预处理审计；后续用独立R进程、固定版本和imzML/特征矩阵做研究对照。 |
| CardinalIO | [1.10.0，单包发布日期未核实](https://bioconductor.org/packages/release/bioc/html/CardinalIO.html)；[Artistic-2.0  /  file LICENSE（包页声明）](https://bioconductor.org/packages/release/bioc/html/CardinalIO.html) | 未在当前候选catalog单列；是Cardinal导入依赖。 | 在独立验收环境作为第二/第三reader交叉验证导出，无需成为产品必需依赖。 |
| MALDIquant | [1.22.3，2024-08-19](https://cran.r-project.org/web/packages/MALDIquant/index.html)；[GPL-3.0-or-later（CRAN: GPL >=3）](https://cran.r-project.org/web/packages/MALDIquant/index.html) | 本仓库r.maldiquant仅版本探查；没有引入其预处理。 | 有明确谱基线问题再作可选实验对照；不把MALDI默认预处理施加到SIMS计数路径。 |
| MZmine | [4.10.90，2026-09-24](https://github.com/mzmine/mzmine/releases/tag/v4.10.90)；[MIT（已核实v4.10.90的LICENSE.txt）](https://raw.githubusercontent.com/mzmine/mzmine/v4.10.90/LICENSE.txt) | 当前没有集成；可作为imzML独立应用对照及多样品/任务向导设计参考。 | 借鉴feature table、参数化批次与样品元数据结构；先标准格式互通，不搬整套GUI/流程。 |
| METASPACE | [2.1.6，2024-08-12](https://github.com/metaspace2020/metaspace/releases/tag/2.1.6)；[Apache-2.0（仓库默认；子目录/文件例外另看）](https://raw.githubusercontent.com/metaspace2020/metaspace/master/LICENSE) | 本仓库无在线接口；已有isotope+spatial corroboration能借鉴证据展示和版本记录。 | 先做本地证据面板、数据库/算法版本及质量轴语义；暂不自动上传私有PHI样本，也不移植未经SIMS验证的FDR标记。 |
| MSnbase | [2.38.1，单包发布日期未核实](https://bioconductor.org/packages/release/bioc/html/MSnbase.html)；[Artistic-2.0（BioC包页）](https://bioconductor.org/packages/release/bioc/html/MSnbase.html) | 本仓库r.msnbase为候选版本探查。 | 保留明确已验证桥接；新R数据接口评估Spectra，勿因依赖已列就扩大MSnbase。 |
| Spectra | [1.22.2，单包发布日期未核实](https://bioconductor.org/packages/release/bioc/html/Spectra.html)；[Artistic-2.0（BioC包页）](https://bioconductor.org/packages/release/bioc/html/Spectra.html) | 未集成；可供后续R bridge设计参照。 | 借鉴backend接口与可排队处理记录；只有新增R统计需求时才引入运行时。 |

### 具体能力、边界与证据

#### pySPM

**证据**：IONTOF ITA/ITM/ITS、SPM 图像读取/显示、谱图与质量校准辅助。 PyPI 当前版本0.6.3；Python >=3.10,<3.13；README 明示逆向格式与数据适用性限制。

**本仓库**：本仓库已经固定0.6.3，只有只读元数据探查适配器；没有 IONTOF 完整数据集读入路径。

**边界 / 不确定性**：不支持本项目 PHI RAW 的证据；IONTOF 每一种文件必须用真实样本验证；.itax 路由和对象类型尚未证明；不能把环境可用视为科学能力通过。

**采用建议（推断）**：已有 IONTOF 样本和对照导出后再推进；不得取代 PHI parser。

来源：[pyspm_repo](https://github.com/scholi/pySPM)；[pyspm_license](https://raw.githubusercontent.com/scholi/pySPM/master/LICENSE)；[pyspm_release](https://pypi.org/project/pyspm/)；[pyspm_metadata](https://pypi.org/pypi/pySPM/json)。

#### pyimzML / imzML

**证据**：imzML+ibd 谱图按需读取、坐标/元数据访问、continuous/processed 写出；writer 有 profile/centroid、数据精度与压缩参数。 PyPI及CHANGELOG均为1.5.5；文档站仍标1.5.3；parser文档指向imzML1.1.0。

**本仓库**：本仓库固定1.5.5；现有native reader已支持连续、未压缩二维；插件仅读元数据和单谱，尚无产品导出。

**边界 / 不确定性**：把processed的不等质量轴拼成稠密cube会改变科学语义；profile不可误标centroid；现有PHI粗cube与校准高分辨总谱不可混用；官方标准PDF本次抓取失败。

**采用建议（推断）**：优先基于已固定版本增加严格限定的imzML导出与双实现往返核对，先保持现有reader边界。

来源：[pyimzml_repo](https://github.com/alexandrovteam/pyimzML)；[pyimzml_license](https://raw.githubusercontent.com/alexandrovteam/pyimzML/master/LICENSE)；[pyimzml_release](https://pypi.org/project/pyimzML/)；[pyimzml_changelog](https://raw.githubusercontent.com/alexandrovteam/pyimzML/master/CHANGELOG.md)；[pyimzml_parser](https://pyimzml.readthedocs.io/en/latest/pyimzml/ImzMLParser.html)；[pyimzml_writer](https://pyimzml.readthedocs.io/en/latest/pyimzml/ImzMLWriter.html)。

#### OpenMS / pyOpenMS

**证据**：C++/Python 质谱算法、mzML IO、化学式/元素/同位素算法及TOPP工具链。 官方release/PyPI均提供3.5.0；PyPI有CPython3.10-3.14 Windows x64 wheels。

**本仓库**：本仓库固定3.5.0；适配器只提供版本/对象存在和mzML元数据读取，没有采用OpenMS科学算法。

**边界 / 不确定性**：大量算法面向LC-MS/蛋白组；没有本次核实到的PHI RAW reader；质量约定、电荷、质子/电子与同位素强度截断须明确，不可替换sqrt校准或深度周期。

**采用建议（推断）**：用于质量/同位素独立数值对照或明确单个算法benchmark，暂不扩大默认runtime。

来源：[openms_home](https://openms.org/)；[openms_release](https://github.com/OpenMS/OpenMS/releases)；[openms_pypi](https://pypi.org/project/pyopenms/)；[openms_license](https://raw.githubusercontent.com/OpenMS/OpenMS/release/3.5.0/LICENSE)；[openms_chemistry](https://pyopenms.readthedocs.io/en/latest/user_guide/chemistry.html)。

#### matchms

**证据**：谱图容器、清洗、峰位/强度相似度（CosineGreedy/Hungarian等）、谱库比对。 PyPI当前0.33.1，Python>=3.10,<3.15；仓库定位为(tandem) mass spectra。

**本仓库**：本仓库已固定0.33.1并提供CosineGreedy pair；当前CAS候选匹配仍在确定性自有核心。

**边界 / 不确定性**：ModifiedCosine/neutral-loss与一些清洗默认依赖precursor；SIMS总谱通常不能赋予虚构precursor。0.1 Da adapter默认不等于统一ppm阈值；相似分数不是身份概率。

**采用建议（推断）**：先做同极性SIMS谱的可审计对照评估，显式峰选择、单位、容差、缩放与matched count，不静默改CAS排序。

来源：[matchms_repo](https://github.com/matchms/matchms)；[matchms_release](https://pypi.org/project/matchms/)；[matchms_license](https://raw.githubusercontent.com/matchms/matchms/master/LICENSE)；[matchms_similarity](https://matchms.readthedocs.io/en/latest/api/matchms.similarity.html)。

#### Cardinal

**证据**：MSI预处理、空间分割、分类、统计；Matter后端、PCA/NMF/spatialKMeans等。 BioC release页为3.14.0，NEWS含2026-04改动；确切3.14.0发布日期未从所开页核实。

**本仓库**：本仓库r.cardinal仅R package/version probe；无数据交换或算法执行产品路径。

**边界 / 不确定性**：R/Bioconductor、序列化、大数据IO与跨语言取消成本；空间像素非独立重复；分割结果不等于成分鉴定。

**采用建议（推断）**：借鉴run/sample/feature模型和明确预处理审计；后续用独立R进程、固定版本和imzML/特征矩阵做研究对照。

来源：[cardinal_package](https://bioconductor.org/packages/release/bioc/html/Cardinal.html)；[cardinal_license](https://bioconductor.org/packages/release/bioc/licenses/Cardinal/LICENSE)；[cardinal_news](https://bioconductor.org/packages/release/bioc/news/Cardinal/NEWS)；[cardinal_guide](https://bioconductor.org/packages/release/bioc/vignettes/Cardinal/inst/doc/Cardinal3-guide.html)。

#### CardinalIO

**证据**：高效MSI IO，支持imzML、Analyze7.5及MSI本体。 BioC release1.10.0；页面有Windows binary与build report链接。

**本仓库**：未在当前候选catalog单列；是Cardinal导入依赖。

**边界 / 不确定性**：R runtime；与pyimzML形成独立实现但不证明PHI转换本身正确；具体发布日期未核实。

**采用建议（推断）**：在独立验收环境作为第二/第三reader交叉验证导出，无需成为产品必需依赖。

来源：[cardinalio_package](https://bioconductor.org/packages/release/bioc/html/CardinalIO.html)。

#### MALDIquant

**证据**：定量谱预处理、TopHat/SNIP基线、warping对齐、重复测量与不同分辨率处理。 CRAN当前1.22.3并提供Windows binaries；包需编译；R>=4.0。

**本仓库**：本仓库r.maldiquant仅版本探查；没有引入其预处理。

**边界 / 不确定性**：不是PHI/MSI数据核心；基线扣除、warping可能改变计数与校准证据。源码移植和分发必须按具体版本/组合核对GPL，subprocess不是自动免责依据。

**采用建议（推断）**：有明确谱基线问题再作可选实验对照；不把MALDI默认预处理施加到SIMS计数路径。

来源：[maldiquant_package](https://cran.r-project.org/web/packages/MALDIquant/index.html)；[maldiquant_repo](https://github.com/sgibb/MALDIquant)；[maldiquant_license](https://cran.r-project.org/web/licenses/GPL-3)。

#### MZmine

**证据**：跨平台MS工作流、imzML成像导入、image builder、feature list、统计/注释与可重放批处理。 官方latest release指向4.10.90；网页relative-time属性核对年份。

**本仓库**：当前没有集成；可作为imzML独立应用对照及多样品/任务向导设计参考。

**边界 / 不确定性**：官方成像workflow说明测试MALDI-MS；不能据此宣称PHI SIMS验证。Java应用不宜嵌入Python默认核心；其他版本/依赖与预编译发行另核对。

**采用建议（推断）**：借鉴feature table、参数化批次与样品元数据结构；先标准格式互通，不搬整套GUI/流程。

来源：[mzmine_repo](https://github.com/mzmine/mzmine)；[mzmine_release](https://github.com/mzmine/mzmine/releases/tag/v4.10.90)；[mzmine_license](https://raw.githubusercontent.com/mzmine/mzmine/v4.10.90/LICENSE.txt)；[mzmine_imaging](https://mzmine.github.io/mzmine_documentation/latest/workflows/imagingworkflow/imaging-workflow.html)。

#### METASPACE

**证据**：MSI分子式+adduct注释、同位素/空间证据、target-decoy FDR、数据库/模型版本、多数据集与ROI浏览。 GitHub最新标记release为2.1.6；不能把仓库tag当在线服务当前build。现行文档包括SIMS作为ionization字段。

**本仓库**：本仓库无在线接口；已有isotope+spatial corroboration能借鉴证据展示和版本记录。

**边界 / 不确定性**：要求centroided imzML+ibd；数据库/adduct/动物植物ML训练域并不保证材料SIMS适用；公式级而非结构身份；FDR只适用于模型/数据库/decoy条件，不是单峰概率。

**采用建议（推断）**：先做本地证据面板、数据库/算法版本及质量轴语义；暂不自动上传私有PHI样本，也不移植未经SIMS验证的FDR标记。

来源：[metaspace_repo](https://github.com/metaspace2020/metaspace)；[metaspace_release](https://github.com/metaspace2020/metaspace/releases/tag/2.1.6)；[metaspace_license](https://raw.githubusercontent.com/metaspace2020/metaspace/master/LICENSE)；[metaspace_export](https://metaspace2020.org/docs/guides/before-submission/exporting-to-imzml.html)；[metaspace_upload](https://metaspace2020.org/docs/guides/before-submission/the-upload-page.html)；[metaspace_annotation](https://metaspace2020.org/docs/guides/interpreting-results/understanding-annotation-page.html)。

#### MSnbase

**证据**：R质谱/蛋白组原始、定量和注释数据基础设施。 release页2.38.1；作者官网明确建议转向Spectra/PSMatch/QFeatures；官网2.39.5是开发页不能混作stable。

**本仓库**：本仓库r.msnbase为候选版本探查。

**边界 / 不确定性**：新接入继续围绕旧抽象投入有迁移成本；不主攻PHI/SIMS。

**采用建议（推断）**：保留明确已验证桥接；新R数据接口评估Spectra，勿因依赖已列就扩大MSnbase。

来源：[msnbase_package](https://bioconductor.org/packages/release/bioc/html/MSnbase.html)；[msnbase_migration](https://lgatto.github.io/MSnbase/)。

#### Spectra

**证据**：R谱图存储/筛选/处理/可视化/比较，提供大数据和快速访问的多backend。 BioC release1.22.2；MSnbase作者建议其用于原始数据基础设施。

**本仓库**：未集成；可供后续R bridge设计参照。

**边界 / 不确定性**：需要显式MSI坐标/样品metadata映射；不能替代现有event/cycle模型；具体发布日期未核实。

**采用建议（推断）**：借鉴backend接口与可排队处理记录；只有新增R统计需求时才引入运行时。

来源：[spectra_package](https://bioconductor.org/packages/release/bioc/html/Spectra.html)；[msnbase_migration](https://lgatto.github.io/MSnbase/)。

### 可执行改进顺序

下列风险分为发生可能性 / 影响 / 检测难度，均为 1（低）至 5（高）的定性估计，不是统计概率。

#### P1 — 可审计的imzML互通及独立reader对照

先限连续、未压缩、二维；明确profile/centroid、坐标基准、极性、pixel size、原始轴/校准轴与强度单位。按像素块导出副本，记录双文件hash和版本；不要直接把粗cube挂高分辨校准总谱轴。

验收：synthetic+指定真实PHI数据：sum/TIC/单像素/离子窗口计数守恒；pyimzML与native reader往返一致；可选CardinalIO或MZmine独立读；损坏配对、重复坐标、非法offset明确拒绝。

收益：一次格式出口即可连接多套MSI工具；科学收益大于继续堆候选插件。 工作量：中。风险：2 / 4 / 2。

#### P1 — 插件能力与验证证据对齐

把已安装、适配器有接口、代表性数据验证、可启用科学路径分开；登记已测版本、Python约束、许可证来源、能力粒度与证据ID。pyimzML的purpose不暗示已实现write；pySPM按真实可调用功能呈现；R只显示probe。

验收：catalog与实现声明聚焦契约测试；模拟缺依赖/版本超范围，确认不提前import重依赖；已有默认科学路径与插件缺失仍可用。

收益：用户不会把7个可探测候选理解为7个已集成分析引擎；在不引入新runtime下立即提高可信度。 工作量：小。风险：1 / 2 / 1。

#### P2 — matchms作为显式第二算法的谱相似性benchmark

复用已有CosineGreedy。输入完整数据快照，显式Da/ppm语义、极性、峰筛选、m/z与强度权重；保留matched peaks、版本、所有参数与hash，不改默认CAS排序，不造precursor。

验收：同谱、零谱、错极性、不同质量网格、近邻竞争匹配、容差边界；与独立小样例或Hungarian参考对比；用已授权CAS/参考谱而非把MS/MS库等价于SIMS库。

收益：低成本获得独立算法对照与谱库搜索性能数据，为后续采用提供证据。 工作量：小至中。风险：3 / 4 / 3。

#### P2 — 多样品对比先复用数据模型与证据展示模式

参照Cardinal/MZmine的sample-run-feature与METASPACE版本化证据：对齐可比质量窗、单位、极性、校准版本、ROI与depth定义，发布原值/归一化值/效应量；先描述性对比。无需增加R或云服务依赖。

验收：跨样本不同校准/单位/网格的拒绝或显式转换；归一化分母可追踪；技术重复和独立样品分开；保证不以相关像素伪造样本量。

收益：直接服务仓库HANDOVER中的M1/CD1/T1/T2等比较需求，缩短用户手工汇总。 工作量：中。风险：3 / 4 / 3。

### 尚未证明与后续核验

- 未做这些上游包的本机安装/性能/科学准确性验收；本报告是采用决策研究。
- imzML标准PDF/部分旧官网抓取失败，未声称独立完整规范符合性。
- Bioconductor页版本已核实，未把未提供的单包发布日期补为推测日期。
- GitHub release tag不代表METASPACE在线服务部署版本；服务条款、数据库数据许可和运行build本轮未完整核实。
- GPL/Artistic/Apache等分发兼容性需结合实际版本、文件、依赖与分发方式复核；本报告不提供法律保证。

依赖分发许可需要按选定版本、文件和依赖树复核；外部进程或在线服务调用并不自动解除所有许可或数据条款。此处仅记录已读许可证，不构成法律意见。未向任何第三方服务上传用户 RAW、参考库或工作区私有内容。

本地依据：README.md、PROJECT_INDEX.md、docs/HANDOVER.md、docs/PROJECT_STATUS.md、pyproject.toml，以及 plugins/format_adapters.py、plugins/analysis_adapters.py、plugins/registry.py、core/io/imzml_reader.py。结构化项目事实和来源索引见本批次 .validation/maintenance_20260926/msi_ecosystem.json。

## 科学数据基础设施与质量工具生态建议

核验基准日：2026-09-26。官方文档、许可证与发布仓库信息见各项目链接。版本来自本轮 PyPI / npm 官方元数据；PyPI 日期表示该版本首个分发文件上传日期，不混称 GitHub 发布时刻。本次仅研究和代码对照，未安装依赖、未运行升级兼容测试、未修改产品源码。

### 决策结论

先完成可重建环境、科学不变量测试与性能基线，再评估磁盘分块数据源。h5py、napari、Ruff、Playwright 已在项目中发挥作用，应补能力与证据；ASV / Hypothesis 适合作为可选开发工具，Zarr / Dask 需要性能原型，xarray 首先值得借鉴命名轴和坐标契约。

当前兼容性重点：项目声明 Python >=3.10，但本轮所见 Zarr 3.4.0 要求 >=3.12，xarray 2026.7.0 与 napari 0.9.1 要求 >=3.11；可选 pySPM 0.6.3 又要求 <3.13。升级应先求解并实测兼容矩阵，不能只提升单一包版本。

### 项目比较

| 项目 | 本轮所见版本 / 日期 | 许可 | 采用判断 |
| --- | --- | --- | --- |
| Zarr-Python | [3.4.0 / 2026-09-15](https://pypi.org/pypi/zarr/json) | [MIT](https://raw.githubusercontent.com/zarr-developers/zarr-python/main/LICENSE.txt) | P2：基准通过后作为可选存储 |
| xarray | [2026.7.0 / 2026-07-09](https://pypi.org/pypi/xarray/json) | [Apache-2.0](https://raw.githubusercontent.com/pydata/xarray/main/LICENSE) | P2：先借鉴数据模型，再做可选导出 |
| Dask Array | [2026.8.0 / 2026-08-24](https://pypi.org/pypi/dask/json) | [BSD-3-Clause](https://raw.githubusercontent.com/dask/dask/main/LICENSE.txt) | P2：先建立接口，再评估可选计算后端 |
| h5py / HDF5 | [3.16.0 / 2026-03-06](https://pypi.org/pypi/h5py/json) | [BSD-3-Clause（h5py；随包HDF5等许可另核对）](https://raw.githubusercontent.com/h5py/h5py/master/LICENSE) | P2：扩展已有读取后端 |
| napari | [0.9.1 / 2026-09-04](https://pypi.org/pypi/napari/json) | [BSD-3-Clause](https://raw.githubusercontent.com/napari/napari/main/LICENSE) | P1：固定并验证已有渲染依赖 |
| Airspeed Velocity (ASV) | [0.6.6 / 2026-06-27](https://pypi.org/pypi/asv/json) | [BSD-3-Clause](https://raw.githubusercontent.com/airspeed-velocity/asv/main/LICENSE.rst) | P1：仅开发环境增加性能基准 |
| Hypothesis | [6.168.1 / 2026-09-23](https://pypi.org/pypi/hypothesis/json) | [MPL-2.0（仓库默认，个别文件有例外）](https://raw.githubusercontent.com/HypothesisWorks/hypothesis/master/LICENSE.txt) | P1：仅开发环境增加不变量测试 |
| Playwright (Node playwright-core) | [1.63.0 / 2026-09-04](https://registry.npmjs.org/playwright-core) | [Apache-2.0](https://raw.githubusercontent.com/microsoft/playwright/main/LICENSE) | P1：扩展已有浏览器验收 |
| Ruff | [0.16.9 / 2026-09-24](https://pypi.org/pypi/ruff/json) | [MIT（附带第三方许可须保留）](https://raw.githubusercontent.com/astral-sh/ruff/main/LICENSE) | P1：逐步加强已有代码检查 |
| uv | [0.12.19 / 2026-09-25](https://pypi.org/pypi/uv/json) | [MIT OR Apache-2.0](https://raw.githubusercontent.com/astral-sh/uv/main/LICENSE-MIT) | P1：在干净环境验证可重建安装 |

### 能力、当前落点与边界

#### Zarr-Python

**证据**：分块N维数组、压缩与存储后端；当前主线为Zarr-Python 3，官方提供从2迁移的指南。

**本仓库**：尚未声明直接依赖；可作为派生质量窗/cycle/y/x缓存的候选存储，不是PHI RAW替代文件。

**采用建议（推断）**：先用同一块读取契约比较现有HDF5与本地Zarr副本；明确Zarr格式版本、chunk布局、校准hash、坐标与强度单位；仅性能/内存证据支持后增加可选依赖。

**边界 / 不确定性**：Python最低版本提高；v2/v3 API与存储差异需专项测试；目录大量小块、磁盘配额、取消残留和缓存失效要设计。不能把视图降采样当分析原值。

来源：[zarr_docs](https://zarr.readthedocs.io/en/stable/)；[zarr_migration](https://zarr.readthedocs.io/en/stable/user-guide/v3_migration/)；[zarr_license](https://raw.githubusercontent.com/zarr-developers/zarr-python/main/LICENSE.txt)；[zarr_pypi](https://pypi.org/pypi/zarr/json)。

#### xarray

**证据**：DataArray/Dataset给数组添加dims、coords、attrs，并支持按标签对齐和索引；可承载Dask等数组。

**本仓库**：SpectrumDataset已有明确(cycle,y,x,mass)形状，但坐标/单位/校准来源仍由自有模型管理。

**采用建议（推断）**：先借鉴命名轴与坐标契约，在边界提供可选DataArray导出；无需立即替换全部dataclass或增加默认依赖。比较样品时显式选择exact对齐或经审计的重采样。

**边界 / 不确定性**：自动坐标对齐可能丢掉交集外质量点或产生NaN；attrs不会自动解释/校验科学单位，不能当完整provenance机制；本项目sqrt mass和原始质量轴仍需独立标记。

来源：[xarray_structure](https://docs.xarray.dev/en/stable/user-guide/data-structures.html)；[xarray_alignment](https://docs.xarray.dev/en/stable/generated/xarray.align.html)；[xarray_license](https://raw.githubusercontent.com/pydata/xarray/main/LICENSE)；[xarray_pypi](https://pypi.org/pypi/xarray/json)。

#### Dask Array

**证据**：分块NumPy风格数组和惰性计算图，可进行超内存归约；并非完整NumPy接口。官方建议计算块与存储块对齐，控制任务开销和同时驻留块。

**本仓库**：当前流式RAW路径已存在；PCA/K-Means/MCR对稠密cube有范围限制，直接包装Dask并不让这些算法自动支持流式。

**采用建议（推断）**：仅在ion-window、TIC或ROI block reduction原型中引入，先本地单机。测冷/热缓存、内存峰值、取消延迟及输出一致性；无需先引入distributed集群。

**边界 / 不确定性**：隐式np.asarray/compute可能一次物化全cube；任务粒度过小、BLAS线程叠加、浮点求和顺序及文件句柄生命周期都会改变性能或数值边界。

来源：[dask_array](https://docs.dask.org/en/stable/array.html)；[dask_best_practices](https://docs.dask.org/en/stable/array-best-practices.html)；[dask_license](https://raw.githubusercontent.com/dask/dask/main/LICENSE.txt)；[dask_pypi](https://pypi.org/pypi/dask/json)。

#### h5py / HDF5

**证据**：HDF5数组、切片和chunk IO；h5py用全局phil锁保护HDF5调用，多线程HDF5调用不能据此并行提速。

**本仓库**：已是runtime依赖；H5VolumeDataSource当前支持按峰读取并在IO时做xy裁剪，之后物化所选3D体。

**采用建议（推断）**：作为大数据原型最低新增依赖基线：补充按z/slab读取契约、磁盘chunk信息及有界缓存；文件句柄按worker管理，保留用户原文件只读。

**边界 / 不确定性**：现有每峰惰性不是逐切片/超内存惰性；线程增加不保证HDF5吞吐提升；不是简单开启SWMR就能解决并发写入及事务发布。

来源：[h5py_threads](https://docs.h5py.org/en/stable/threads.html)；[h5py_datasets](https://docs.h5py.org/en/stable/high/dataset.html)；[h5py_license](https://raw.githubusercontent.com/h5py/h5py/master/LICENSE)；[h5py_pypi](https://pypi.org/pypi/h5py/json)。

#### napari

**证据**：多维图像/标签/形状/表面与2D/3D查看；官方Image文档支持NumPy-like、Dask、Zarr和xarray输入及按显示需求读取。

**本仓库**：本仓库已有Qt 2D/3D路径、原生窗口验收、相机/可见性修复；不是新引入的图形框架。

**采用建议（推断）**：先锁定可验证的napari/PySide6/vispy/NumPy组合；数组后端改动后验证视图切换、异向性尺度、透明度、相机、截图/录像和取消。只借鉴lazy与scale能力，不重建已有GUI。

**边界 / 不确定性**：GPU纹理/3D渲染仍有内存上限；lazy输入不证明整个算法和渲染链都超内存；native windows截图与视频不能用offscreen CPU测试替代。

来源：[napari_image](https://napari.org/stable/howtos/layers/image.html)；[napari_license](https://raw.githubusercontent.com/napari/napari/main/LICENSE)；[napari_pypi](https://pypi.org/pypi/napari/json)。

#### Airspeed Velocity (ASV)

**证据**：跨提交/环境跟踪运行时间、内存及自定义数值，并生成静态性能页面。

**本仓库**：已有profiling.py记录RAW流式分析；尚未在pyproject声明ASV。可把既有profiler结果形成持续历史。

**采用建议（推断）**：开发依赖可选；先少量parser、binning、ion-window和ROI基准；固定种子、输入hash、线程、CPU、JIT开关、冷/热缓存，并独立验证数值结果。初期报告趋势，测出方差后再设回归阈值。

**边界 / 不确定性**：基准不是科学准确性证据；私有RAW不能纳入公共性能站；本机NUMBA_DISABLE_JIT=1与JIT运行不是同一性能基线。

来源：[asv_docs](https://asv.readthedocs.io/en/stable/)；[asv_license](https://raw.githubusercontent.com/airspeed-velocity/asv/main/LICENSE.rst)；[asv_pypi](https://pypi.org/pypi/asv/json)。

#### Hypothesis

**证据**：根据输入策略生成边界样例，搜索并缩减失败反例；可与pytest配合。

**本仓库**：已有大量示例测试与真实文件验证；可补随机分块、边界整数、非法metadata及校准域组合。

**采用建议（推断）**：仅dev依赖，聚焦三类不变量：相同合法事件任意分块应同结果；读写副本计数/坐标守恒；合法校准区间的正反变换/窗口单调性。保存缩减反例作为固定回归夹具。

**边界 / 不确定性**：生成器必须尊重PHI record/cycle协议；随机字节报错不等于深度周期正确；不能替代指定真实RAW和TOF-DR导出对照。

来源：[hypothesis_docs](https://hypothesis.readthedocs.io/en/latest/)；[hypothesis_license](https://raw.githubusercontent.com/HypothesisWorks/hypothesis/master/LICENSE.txt)；[hypothesis_pypi](https://pypi.org/pypi/hypothesis/json)。

#### Playwright (Node playwright-core)

**证据**：真实浏览器自动化、DOM/网络/控制台检查与Trace Viewer；可控制安装的Edge/Chrome。

**本仓库**：已锁playwright-core 1.62.1，使用本机Edge、合成RAW、隔离服务、trace.zip、截图与输入hash；不能把已实现的基建再写成空白建议。

**采用建议（推断）**：复用现有runner，补与科学结果相关的用户路径和明确页面生命周期失败；保留失败trace/console/network。升级1.63.0只有经现有E2E和实际Edge回归通过后再选，不为版本号重写runner。

**边界 / 不确定性**：Node包发布时间与Python binding上传时间不同；锁playwright-core并未锁系统Edge二进制；DOM断言不能替代WebGL像素与数值正确性。

来源：[playwright_trace](https://playwright.dev/docs/trace-viewer)；[playwright_browsers](https://playwright.dev/docs/browsers)；[playwright_license](https://raw.githubusercontent.com/microsoft/playwright/main/LICENSE)；[playwright_npm](https://registry.npmjs.org/playwright-core)。

#### Ruff

**证据**：Python lint与format工具，提供多规则族及逐项配置。

**本仓库**：已有quality.ps1强制ruff；当前选择E/F、忽略E501，target py310；已具备质量门禁。

**采用建议（推断）**：把校验版本固定到可重建开发环境；按新/修改模块逐批试点B等可靠规则，先只报告。格式化和行为修改分开；不要一次全库auto-fix干扰科学回归。

**边界 / 不确定性**：lint通过不说明数值正确、资源释放或科学模型正确；扩大规则必须处理现有基线，不能直接把噪声变成失败门禁。

来源：[ruff_docs](https://docs.astral.sh/ruff/)；[ruff_rules](https://docs.astral.sh/ruff/rules/)；[ruff_license](https://raw.githubusercontent.com/astral-sh/ruff/main/LICENSE)；[ruff_pypi](https://pypi.org/pypi/ruff/json)。

#### uv

**证据**：Python环境、解析、lock/sync及pip兼容工作流；支持基于lock检查/同步。

**本仓库**：HANDOVER把uv pip作为安装备选，但setup_runtime实际仍pip --upgrade；需要验证的重点是重建语义与依赖矩阵。

**采用建议（推断）**：先在独立临时环境建立验证过的Python/依赖lock或constraints，分开runtime、dev、plugins并运行质量/E2E/native GL；之后再决定正式安装入口采用uv还是pip constraints。

**边界 / 不确定性**：uv sync默认exact会移除lock之外的包，不能直接作用于用户现有共享.venv；uv pip install不会自动等价于完整项目lock。Python范围必须与pySPM<3.13、PySide6固定版及数组生态共同求解。

来源：[uv_sync](https://docs.astral.sh/uv/concepts/projects/sync/)；[uv_lock](https://docs.astral.sh/uv/concepts/projects/layout/)；[uv_license_mit](https://raw.githubusercontent.com/astral-sh/uv/main/LICENSE-MIT)；[uv_license_apache](https://raw.githubusercontent.com/astral-sh/uv/main/LICENSE-APACHE)；[uv_pypi](https://pypi.org/pypi/uv/json)。

### 具体推进顺序与验收

风险依次为发生可能性 / 影响 / 检测难度，1（低）至 5（高）；这是研究者定性估计，不是统计概率。

#### P1 — 可重建依赖与原生渲染兼容矩阵

保留当前工作环境，在新环境验证Python、PySide6、napari、vispy、NumPy、h5py及插件组合；固定验证成功的runtime/dev/plugins依赖集合。

验收：干净环境重建两次；完整quality、现有Web E2E、native Windows Qt/napari截图与录像证据；记录锁文件hash和所有版本。

工作量：中。风险：3 / 4 / 2。

#### P1 — 科学不变量与边界反例库

用Hypothesis生成合法event/chunk/cycle和校准参数，聚焦分块不变性、计数守恒及可逆区间。

验收：固定上限和种子/失败数据库策略；缩减反例进入固定pytest；继续保留TOF-DR真实数据对照。

工作量：小至中。风险：2 / 2 / 1。

#### P1 — 性能历史与内存预算

复用现有profiler，以ASV或轻量JSON形成parser、binning、ROI和体读取基线，明确JIT、线程与冷热缓存。

验收：同机多次统计中位数和离散度；同时核验结果hash/容差和峰值内存；变更前后同环境；不上传私有RAW。

工作量：小至中。风险：2 / 2 / 2。

#### P2 — 分块数据源原型：先契约再选后端

引入读取区域/质量窗/归约接口，统一cycle/y/x/mass及原始/校准轴语义；先扩已有HDF5基线，再比较Zarr和Dask可选原型。

验收：小数据逐元素/归约一致；大于内存预算数据峰值受控；窗口计数、取消、句柄关闭、损坏缓存/版本失配均可测；native GL渲染验收另跑。

工作量：中至大。风险：4 / 4 / 3。

#### P1 — 扩大现有Web/质量门禁覆盖，保留诊断证据

复用Playwright trace与错误检查；在校准、ROI、报告和切换样品等关键路径加结果与生命周期断言；Ruff逐条扩展，不重建现有runner。

验收：人工植入失败能被捕获；每次保留版本、输入hash、截图和trace；UI显示值与API/导出值有一致性断言。

工作量：小至中。风险：2 / 2 / 1。

### 证据等级与未完成验证

- 本轮未安装或执行上游新版本，未验证本仓库兼容矩阵、渲染性能或吞吐提升。
- PyPI首次文件上传时间不等于GitHub发布时刻；本文使用日期时明确归属。官方stable文档与main许可证会滚动，集成时应固定版本并复核。
- 未把依赖解析成功等同科学结果、Qt/GL渲染或用户工作流通过。
- 许可证条目仅为官方声明核验；分发时应检查选定版本及附带第三方文件与NOTICE。

本轮未做依赖升级、安装、性能对比或原生渲染验收；报告中的收益为采用判断，不是已测提升。结构化事实与来源见 infra_ecosystem.json，发布元数据快照见 infra_pypi_snapshot.json 和 infra_playwright_npm_snapshot.json。
