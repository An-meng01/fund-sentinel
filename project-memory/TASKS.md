# 待办事项（TASKS）

> 最后更新：2026-12-24
> 状态：`[ ]` 待办、`[~]` 进行中、`[x]` 已完成（本文件只保留当前有效项，已完成项定期归档到 CHANGELOG）
> 优先级：P0（阻塞，立即处理）> P1（明显劣化/下一轮优先）> P2（改进建议/Backlog）

## P0 · 立即处理

（无）

## P1 · 技术债与架构改进（优先）

（当前无未关闭 P1；AR-20261224-1 / AR-20261224-2 已于 2026-12-24 完成，见下方“已完成”。）

## P2 · 测试与质量

- [ ] **AR-20261224-3 测试覆盖补齐**
  - [ ] `backend/config.py`：默认值深度合并、`--root`/相对路径解析、缺失配置文件、`Holding` 默认 platform/in_transit。
  - [ ] `backend/db.py`：UPSERT 幂等、`rule_state` 存取/损坏 JSON 容错、`run_log` 覆盖行为。
  - [ ] `backend/notify.py`：未启用/无 webhook 跳过、payload 结构（mock urllib，不联网）。
  - [ ] `backend/fetch/*`：HTTP 错误/超时/重试、异常返回格式（mock）。
  - [ ] `backend/cli.py`：参数解析、状态输出关键字段。
  - 要求：全部离线可跑，不访问网络，不使用真实持仓。

- [ ] **AR-20261224-4 前端体量监控**
  - 现状：`frontend/index.html` 1,442 行（v0.8 新增今日操作样式/表单/JS 后从 1,073 增至 1,442），无外部依赖。
  - 触发条件：超过约 1,500 行或需要新增独立页面时，评估拆分/静态资源组织，必要时先写 ADR；下次大改前先评估。

- [x] **交易账本与 HTTP 接口测试补强（v0.8）**（2026-12-24 已完成）
  - [x] `TestLedger` 3 个：五类操作会计口径与快照/看板/日报联动、18 类非法输入、撤销级联保护与恢复；`TestWeb.test_transaction_http_flow` 1 个：GET/POST/DELETE 与 overview 联动及 400 错误。
  - [x] 临时隔离库 + 无头浏览器端到端：买入/在途/确认/分红/红利再投/撤销全流程 `consoleErrors: 0`；离线快照隐藏录入入口；真实库未写入测试流水。

- [x] **验证补强（v0.6 重构后）**（2026-12-24 已完成）
  - [x] `python -m backend serve --no-open` + 无头浏览器（`shot.py`）实时模式验证通过：`/api/overview`（33 只、2 平台、live=true）、`/api/nav`（30 点）、非法任务 400；页面 consoleErrors 0、平台筛选正常；测试后已停止服务。
  - [x] `cmd /c scripts\daily.bat` 实跑退出码 0：33/33 净值、63 指数、0 新信号、日报与看板刷新；残留旧 `fundmon serve` 进程与旧 `__pycache__` 已清理。

## 待用户确认（阻塞相关功能，不阻塞代码改进）

- [ ] **大类目标比例**：合并天天基金后债券、A 股卫星超配，A 股宽基、黄金低配；维持现目标还是修改 `category_targets`？（涉及 `config/funds.yaml`，由用户拍板后再改）
- [ ] **在途份额确认**：部分天天基金持仓有在途金额，其中一只全部在途（`shares=0`）；v0.8 起可在实时看板「今日操作 → 在途确认」录入，待用户核对确认单后自行录入实际金额/份额/净值。
- [ ] **仓库可见性**：GitHub 仓库当前 public；是否改为 private 由用户决定。
- [ ] **真实交易开始入账**：账本 `txn` 目前为空；由用户自行在前端录入第一笔真实操作，或用户提供脱敏流水再做回放对账。

## Backlog（按 ROADMAP 排期，不急于动手）

- [ ] v0.8 后续：交易明细批量导入（CSV/结构化文件 → 预览差异 → 确认入账，脱敏真实流水回放对账）
- [ ] v0.9 历史信号回测（重放 `run_rules`，对比普通定投基线）
- [ ] v0.9 自建指数 PE 历史分位（基于每日 `index_eva` 沉淀）
- [ ] v0.10 加仓预算分配器（输入每月新增金额 → 按低配/估值/仓位上限输出分配表）
- [ ] v0.10 周报/月报汇总、前端预算可视化与历史报告浏览
- [ ] 数据源健康检查与抓取连续失败告警
- [ ] 包版本号与文档里程碑对齐（当前 `backend/__init__.py` 仍为 `0.1.0`，文档已到 v0.8；可在下次功能提交时统一或采用 git tag）

## 已完成（最近，供追溯）

- [x] **v0.8 交易流水 / 今日操作录入（手工 MVP）**（2026-12-24，提交见 `git log`）：新增 `backend/ledger.py`、`txn` 表与 `insert_txn/txns/void_txn/remove_txn`；`calc.py` 改用 `effective_holdings`；`tasks.py` 新增 `apply_transaction/void_transaction`（自动刷新规则/日报/看板）；`report.py` 新增最近操作记录；`web.py` 新增 `/api/transactions` GET/POST/DELETE；`frontend/index.html` 新增今日操作表单与最近流水撤销；测试 19 → 23；同步 D012 与全量文档/记忆。
- [x] **AR-20261224-1 信号展示逻辑去重**（P1，2026-12-24，提交 `bca5291`）：新增 `backend/presenters.py`（`rule_name/action_label/signal_object`）；`report.py`、`dashboard.py`、`notify.py` 共用，删除 `web.py` 与 `report.py` 的重复映射/分支；`TestPresenters` + report/dashboard 一致性测试通过。
- [x] **AR-20261224-2 任务流水线收敛**（P1，2026-12-24，提交 `bca5291`）：新增 `backend/tasks.py`（`run_update/run_check/run_report/run_daily/run_task`）；原 `web.py` 看板组装/渲染/静态快照拆入 `backend/dashboard.py`，`web.py` 只留 HTTP 传输；CLI 与 Web 共用流水线；`TestTasks` 2 个用例通过。
- [x] v0.6 工程架构与协作文档体系（`29430cc` 重构 + `e473e3a` 文档 + 本记忆文件提交）
- [x] 基线架构审查并记录 5 项发现（`docs/ARCHITECTURE_REVIEW.md`）
- [x] 同步天天基金持仓、多平台与在途金额支持（v0.5，`351263b` / `4a896f0` / `20ec928`）
- [x] 本地 Web 看板、离线快照、桌面快捷方式与每日计划任务（v0.4）
- [x] 首个可用版本（v0.1）：抓取、SQLite、五类规则、日报、雷达、推送、11 个单测