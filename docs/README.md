# Documentation

`docs/` 只保留现行文档和难以从代码重新推导的技术证据。已完成的计划、规格和会话记录不在活动文档树中维护；需要追溯时使用 Git 历史。

## 现行文档

- `WORKFLOW.md`：GUI/CLI 用户操作与鼠标交互。
- `HANDOVER.md`：交接文档（上手路径、环境坑点、能力地图、下一步候选）。
- `PROJECT_STATUS.md`：当前能力、最近验证、已知风险和下一步。
- `ARCHITECTURE.md`：分层架构、数据流、UI 状态流和扩展边界。
- `MAINTENANCE.md`：文件归属、全目录清点、Git 边界、代码/数据备份、开发路径与发布检查。
- `OPEN_SOURCE_ECOSYSTEM.md`：开源生态调研、许可来源、适用边界与采用决策。
- `phi_raw_format_forensics.md`：PHI RAW、ASC、TXT、DAT 的解析与对照证据。
- `TOF_DR_BACKEND_AUDIT.md`：官方 TOF-DR 后端/COM 接口调查。
- `TOF_DR_UI_WORKFLOW_REVIEW.md`：官方 TOF-DR 界面/工作流程截图取证、与 Studio 的差距矩阵和优化路线。
- `RESEARCHER_ACCEPTANCE_20260926.md`：代表性真实 RAW 的研究工作流、计数对照范围、等待反馈与结果可访问性验收证据。
- `INTERACTION_ACCEPTANCE_20260926.md`：深度普通滚轮、Z-up 三维控件和 GPU 完成反馈、RGB ROI 与键盘操作的回归方法及证据边界。

开发、主题分支、审阅、提交、回滚与发布规则统一放在根目录 [CONTRIBUTING.md](../CONTRIBUTING.md)；目录地图统一放在 [PROJECT_INDEX.md](../PROJECT_INDEX.md)；代理规则统一放在 [AGENTS.md](../AGENTS.md)。当前整理分支、验证与备份状态只在 PROJECT_STATUS 记录。PR 和问题模板位于 `.github/`，模板存在不代表已经配置远程服务。

更新规则：行为变化更新 WORKFLOW，架构变化更新 ARCHITECTURE，验证或风险变化只更新 PROJECT_STATUS，专有格式事实变化更新对应技术证据文档。
