# 待办事项（TASKS）

> 最后更新：2026-12-24
> 状态：`[ ]` 待办、`[~]` 进行中、`[x]` 已完成（本文件只保留当前有效项，已完成项定期归档到 CHANGELOG）
> 优先级：P0（阻塞，立即处理）> P1（明显劣化/下一轮优先）> P2（改进建议/Backlog）

## P0 · 立即处理

（无）

## P1 · 技术债与架构改进（优先）

- [ ] **AR-20261224-1 信号展示逻辑去重**（来源：`docs/ARCHITECTURE_REVIEW.md`）
  - 现状：`backend/report.py` 与 `backend/web.py` 各自拼接信号动作标签与对象名称；`take_profit_t1` 已出现两套文案（`分批止盈（第 1 档）` vs `分批止盈 · 第1档`）。
  - 目标：抽出共享展示 helper（动作 label、信号 object），report 与 web 共用；补一致性测试。
  - 触发条件：下一次新增/修改规则类型或信号展示时优先处理；也可单独作为 v0.7 首个任务。

- [ ] **AR-20261224-2 任务流水线收敛**
  - 现状：`backend/cli.py`（`cmd_update/check/report/daily`）与 `backend/web.py`（`run_task`）各写了一遍每日流水线与消息拼装；`write_dashboard_static` 刷新逻辑重复。
  - 目标：抽取 `backend/tasks.py`（或等价模块）统一编排并返回结构化结果；CLI 与 Web 只负责展示/响应。
  - 触发条件：下一次修改 `run_task` 或 `daily` 流程时优先处理。

## P2 · 测试与质量

- [ ] **AR-20261224-3 测试覆盖补齐**
  - [ ] `backend/config.py`：默认值深度合并、`--root`/相对路径解析、缺失配置文件、`Holding` 默认 platform/in_transit。
  - [ ] `backend/db.py`：UPSERT 幂等、`rule_state` 存取/损坏 JSON 容错、`run_log` 覆盖行为。
  - [ ] `backend/notify.py`：未启用/无 webhook 跳过、payload 结构（mock urllib，不联网）。
  - [ ] `backend/fetch/*`：HTTP 错误/超时/重试、异常返回格式（mock）。
  - [ ] `backend/cli.py`：参数解析、状态输出关键字段。
  - 要求：全部离线可跑，不访问网络，不使用真实持仓。

- [ ] **AR-20261224-4 前端体量监控**
  - 现状：`frontend/index.html` 1,073 行，无外部依赖。
  - 触发条件：超过约 1,500 行或需要新增独立页面时，评估拆分/静态资源组织，必要时先写 ADR。

- [x] **验证补强（v0.6 重构后）**（2026-12-24 已完成）
  - [x] `python -m backend serve --no-open` + 无头浏览器（`shot.py`）实时模式验证通过：`/api/overview`（33 只、2 平台、live=true）、`/api/nav`（30 点）、非法任务 400；页面 consoleErrors 0、平台筛选正常；测试后已停止服务。
  - [x] `cmd /c scripts\daily.bat` 实跑退出码 0：33/33 净值、63 指数、0 新信号、日报与看板刷新；残留旧 `fundmon serve` 进程与旧 `__pycache__` 已清理。

## 待用户确认（阻塞相关功能，不阻塞代码改进）

- [ ] **大类目标比例**：合并天天基金后债券、A 股卫星超配，A 股宽基、黄金低配；维持现目标还是修改 `category_targets`？（涉及 `config/funds.yaml`，由用户拍板后再改）
- [ ] **在途份额确认**：部分天天基金持仓有在途金额，其中一只全部在途（`shares=0`）；确认份额后更新 `shares`、`in_transit`、`cost`。
- [ ] **仓库可见性**：GitHub 仓库当前 public；是否改为 private 由用户决定。

## Backlog（按 ROADMAP 排期，不急于动手）

- [ ] v0.8 交易流水导入（CSV/结构化明细 → 预览差异 → 确认后更新 `shares/cost/in_transit`，含测试）
- [ ] v0.9 历史信号回测（重放 `run_rules`，对比普通定投基线）
- [ ] v0.9 自建指数 PE 历史分位（基于每日 `index_eva` 沉淀）
- [ ] v0.10 加仓预算分配器（输入每月新增金额 → 按低配/估值/仓位上限输出分配表）
- [ ] v0.10 周报/月报汇总、前端交易记录录入与历史报告浏览
- [ ] 数据源健康检查与抓取连续失败告警
- [ ] 包版本号与文档里程碑对齐（当前 `backend/__init__.py` 仍为 `0.1.0`，文档已到 v0.6；可在下次功能提交时统一到 `0.6.0` 或采用 git tag）

## 已完成（最近，供追溯）

- [x] v0.6 工程架构与协作文档体系（`29430cc` 重构 + `e473e3a` 文档 + 本记忆文件提交）
- [x] 基线架构审查并记录 5 项发现（`docs/ARCHITECTURE_REVIEW.md`）
- [x] 同步天天基金持仓、多平台与在途金额支持（v0.5，`351263b` / `4a896f0` / `20ec928`）
- [x] 本地 Web 看板、离线快照、桌面快捷方式与每日计划任务（v0.4）
- [x] 首个可用版本（v0.1）：抓取、SQLite、五类规则、日报、雷达、推送、11 个单测