# 项目路线图（ROADMAP）

> 更新日期：2026-12-24
> 状态标记：`[x]` 已完成、`[ ]` 未开始、`[~]` 进行中
> 每个版本完成后需通过对应验收标准，并同步更新 `CHANGELOG.md` 与 `CURRENT_STATE.md`。

## 已完成版本

### v0.1 首个可用版本（2026-12-23，`ad1f28b`）

- [x] 天天基金 `pingzhongdata` 历史净值抓取 + 蛋卷指数估值快照抓取
- [x] SQLite 五张表（`nav / index_eva / signal / rule_state / run_log`）与幂等 UPSERT
- [x] 组合快照（市值/成本/盈亏/占比/大类配置）与五类规则（估值定投、止盈阶梯、大类再平衡、回撤加仓、单只仓位上限）
- [x] Markdown 日报、低位指数雷达、飞书推送（可选）
- [x] 11 个离线单元测试；回撤窗口修正为含最新日的 N 个交易日（`8535771`）
- [x] `funds.yaml` 不入库、提供模板（`3bdfdd7`）
- [x] README、pyproject、MIT 许可、每日定时脚本（`3652230`）

**验收**：27 只支付宝持仓全部入库；`daily` 一条龙可复跑；11 个单测通过。

### v0.4 本地 Web 看板（2026-12-24，`1529c76` / `0bab5a1` / `586f0e0` / `f5a9922`）

- [x] `serve` 启动标准库 HTTP 服务并自动打开浏览器（127.0.0.1:8765）
- [x] `dashboard` 生成离线静态快照 `reports/dashboard.html`；`daily` 自动刷新
- [x] 单页原生 HTML/CSS/JS：5 个 KPI、配置环形图、信号卡片、可排序/搜索持仓表、净值走势、定投倍数、低位雷达、任务触发按钮、深浅色主题
- [x] 接口：`GET /api/overview`、`GET /api/nav`、`POST /api/run`
- [x] 桌面快捷方式 `基金哨兵看板.lnk` → `scripts/start_dashboard.bat`；Windows 计划任务 `FundSentinel` 每天 21:20 运行 `scripts/daily.bat`
- [x] 无头浏览器校验 0 控制台报错；单测扩充至 13 个

**验收**：看板可交互无报错；任务按钮可触发 update/check/report；13 个单测通过。

### v0.5 多平台持仓与在途金额（2026-12-24，`351263b` / `4a896f0` / `20ec928`）

- [x] `Holding` 新增 `platform`（alipay / tiantian）与 `in_transit`（在途金额）
- [x] 市值 = `shares × 最新净值 + in_transit`；快照新增 `by_platform`、`total_in_transit`
- [x] 日报账户概览新增平台分布、在途金额行；持仓明细增加平台列
- [x] 看板增加平台筛选（全部/支付宝/天天基金）、平台标签与在途标记；KPI/标题显示平台只数与市值
- [x] 同步天天基金 6 只持仓（33 只：支付宝 27 + 天天基金 6），反推份额校验与截图逐只一致
- [x] 单测扩充至 14 个（覆盖平台分组、在途市值、日报与看板数据）；看板无头校验 0 报错

**验收**：全部持仓（支付宝 + 天天基金）入库；总市值、成本、浮盈亏、平台分布与来源账单/截图逐只一致。

### v0.6 工程架构与协作文档体系（2026-12-24）

- [x] 后端迁入 `backend/` 包，命令统一为 `python -m backend ...`；前端迁至 `frontend/index.html`
- [x] 根目录 `AGENTS.md`：长期开发理念、反屎山规则、重构原则、工作流程、基金项目特别要求
- [x] `docs/` 完整拆分：`PRODUCT.md`、`ARCHITECTURE.md`、`DATABASE.md`、`API.md`、`DECISIONS.md`、`ROADMAP.md`、`ARCHITECTURE_REVIEW.md`；旧 `DESIGN.md` 迁移后删除
- [x] `project-memory/` 四件套：`CURRENT_STATE.md`、`TASKS.md`、`CHANGELOG.md`、`HANDOFF.md`
- [x] 首次架构基线审查，登记 2 项 P1 技术债与 3 项 P2 改进项到 `TASKS.md`
- [x] 脚本、测试 import、pyproject、README 同步更新并验证

**验收**：`python -m unittest discover -s tests` 14 个用例全部通过；`python -m backend status/dashboard` 正常；看板无头校验 0 报错；文档命令与实际一致；无 `python -m fundmon` / `fundmon/web` 残留。

## 下一步计划（按优先级）

### v0.7 技术债清理与测试补齐（优先度最高，改动相关模块时先做）

- [x] AR-20261224-1：抽取信号展示 helper `backend/presenters.py`，`report.py` / `dashboard.py` / `notify.py` 共用，统一 `take_profit` 为 `分批止盈（第 N 档）`；补一致性测试（提交 `bca5291`）
- [x] AR-20261224-2：任务编排收敛到 `backend/tasks.py`，`cli.py` 与 `web.py` 复用；`dashboard.py` 承接看板组装与静态快照（提交 `bca5291`）
- [ ] AR-20261224-3：补齐 `config` 合并/路径、`db` 幂等、`notify` 关闭与 payload、`fetch` 失败/重试、CLI 参数解析的离线测试
- [ ] 评估是否需要在 `docs/ARCHITECTURE.md` 与实际代码间加入可自动检查的分层规则（轻量脚本即可，不引入重型工具）

**验收**：`report.py` 与 `web.py` 对同一 `signal` 输出完全一致（已达成，`TestWeb.test_signal_presentation_consistent_between_report_and_dashboard`）；流水线仅一处实现（已达成）；测试数 14 → 19 且全部离线通过；架构审查记录已关闭 AR-1/AR-2。

### v0.8 交易流水导入（替代手改 YAML）

- [ ] 支持导入支付宝/天天基金交易明细（CSV/PDF 提取后的结构化文件）生成持仓变更预览
- [ ] 自动计算 `shares`、`cost`（买入/卖出/现金分红）、`in_transit`，更新前先展示差异并要求确认
- [ ] 校验未知基金代码、重复流水、跨平台合并与金额合计；保留原始流水文件可追溯
- [ ] 单元测试覆盖：买入、卖出、分红、在途确认、手续费口径

**验收**：用用户真实交易明细（脱敏副本）回放，能逐只复现当前 `shares/cost/in_transit` 与市值（误差仅允许份额小数四舍五入）；不会误改未确认记录；不把真实数据写入仓库。

### v0.9 回测与自建分位

- [ ] 历史信号回测：按交易日向前重放 `run_rules`，对 `valuation_dca` / `take_profit` / `drawdown_buy` 输出信号次数与后续收益，和普通定投基线比较
- [ ] 基于每日 `index_eva` 沉淀数据自建滚动 PE 分位，提供与蛋卷分位并列对比
- [ ] 回测结果输出到 `reports/backtest-*.md` 或看板新页签；明确"历史不代表未来"

**验收**：给定 2024–2026 数据输出可复算的统计；结果不依赖网络；文档注明数据窗口与局限。

### v0.10 资金规划与报表增强

- [ ] 加仓预算分配器：输入当月新增资金，结合低配大类、估值档位、仓位上限输出分配建议表
- [ ] 周报/月报汇总（收益变化、信号回顾、配置漂移）
- [ ] 前端增强：交易记录录入、预算分配可视化、历史报告在线浏览（不破坏单文件无构建约束前先评估，必要时记录新 ADR）
- [ ] 数据源健康检查（最近更新时间告警、连续抓取失败提示）

**验收**：给定预算与当前持仓，分配表总和等于预算且遵守仓位上限/低配约束；旧功能回归测试通过。

## 待用户确认事项（阻塞相关功能，不阻塞 v0.7）

1. **大类目标比例**：合并天天基金后实际配置出现债券、A 股卫星明显超配，A 股宽基、黄金明显低配（具体比例见本地日报/看板）。是否维持现目标（则再平衡信号提示减超配、补低配），或调整 `category_targets`？
2. **在途份额确认**：部分天天基金持仓存在在途金额（其中一只全部在途、`shares=0`）；确认份额后需更新 `shares`、`in_transit=0` 并核对 `cost`。
3. **仓库可见性**：GitHub 仓库 `An-meng01/fund-sentinel` 当前 public，`funds.yaml` 已忽略，但 `data/`、`reports/` 之外是否希望仓库改为 private 由用户决定。

## 路线图维护规则

- 新需求先判断属于哪个版本/是否值得做，再进入 `project-memory/TASKS.md` 拆解；不要直接跳过产品边界（不接账户、不自动交易、不预测涨跌）。
- 每个版本完成时把实际完成项、验收结果、提交哈希（或提交范围）写回本文件与 `CHANGELOG.md`。
- 若某项长期搁置或与架构冲突，允许删除并在 `DECISIONS.md` 记录原因。