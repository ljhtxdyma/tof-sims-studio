# Reference Assets

`reference/` 是本机只读参考区，不属于 TOF-SIMS Studio 发布包，也不是默认源码上下文。不要批量提交、移动或修改其中的厂商文件。

## 当前可能存在的内容

- `Database/`：TOF-DR 光谱、结构、碎片、同位素和学习支持文件的本地快照。
- `Bin/`、`Configuration/`、`Setting/`：厂商程序和配置参考。
- `ToF_SIMS_Viewer/`：旧 napari/H5 三维查看器参考工程（Git 忽略）。
- `tof-apt/`：旧 ToF/APT 峰识别参考工程（Git 忽略）。
- `*TemporaryFiles/`、`Log/`：厂商程序运行生成物，不是产品源码。

官方安装通常位于项目外部的 `C:\TOF-DR`。仓库内快照可能不完整，不能假定其存在。

## 运行时解析

标注模块按资产逐项查找，优先级为：

1. `TOF_DR_HOME`；
2. `TOFDR_HOME`；
3. 仓库 `reference/Database`；
4. `C:\TOF-DR\Database`；
5. Studio 打包回退资源或内置小表。

环境变量可以指向 TOF-DR 安装根目录或直接指向 `Database`。逐项回退意味着一个不完整的高优先级目录不会遮蔽后续可用资产。

没有厂商数据库时，功能必须显式报告缺失或使用回退；不得宣称完整 TOF-DR 谱库/模型已经接入。

## 使用边界

- 可以从 TOF-DR 学习工作流组织、校准模型和可审计证据设计。
- 可以使用旧参考工程验证算法思路，但正式实现必须进入 `tof_sims_studio/` 并有测试。
- 不把 vendor DLL、EXE、数据库或私有样品复制进发布 wheel。
- COM/Automation 接口调查见 `docs/TOF_DR_BACKEND_AUDIT.md`；当前 Studio 不依赖该后端。
