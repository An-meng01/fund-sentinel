# 待办事项（TASKS）

> 最后更新：2026-12-26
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

- [x] **AR-20261224-4 前端拆分（2026-12-24 v0.12 已完成）**
  - 结果：`frontend/index.html` 拆为 `index.html + styles.css + app.js`，`dashboard.render_dashboard` 渲染时内联，离线快照仍为单文件；已记录 D019。
  - 后续：新增前端功能直接改拆分后的源文件，不再往 `index.html` 堆样式/脚本。

- [x] **v0.9 定投计划与逐只策略测试补强**（2026-12-24 已完成）
  - [x] 新增 10 个离线测试（总 23 → 33）：定投创建/自动写入/幂等/周末跳过/改额/暂停恢复/校验/周月计划/HTTP 全流程、策略角色与金额、网格买入卖出状态机、限额基金无网格、锚点人工保护、主动复核、A/C 合并上限、PE/PB 综合分。
  - [x] 临时隔离库（真实库副本）+ 无头浏览器验证：33 张策略卡片、2 个测试定投计划渲染正常、0 控制台报错、无横向溢出；真实库未写入。

- [x] **交易账本与 HTTP 接口测试补强（v0.8）**（2026-12-24 已完成）
  - [x] `TestLedger` 3 个：五类操作会计口径与快照/看板/日报联动、18 类非法输入、撤销级联保护与恢复；`TestWeb.test_transaction_http_flow` 1 个：GET/POST/DELETE 与 overview 联动及 400 错误。
  - [x] 临时隔离库 + 无头浏览器端到端：买入/在途/确认/分红/红利再投/撤销全流程 `consoleErrors: 0`；离线快照隐藏录入入口；真实库未写入测试流水。

- [x] **验证补强（v0.6 重构后）**（2026-12-24 已完成）
  - [x] `python -m backend serve --no-open` + 无头浏览器（`shot.py`）实时模式验证通过：`/api/overview`（33 只、2 平台、live=true）、`/api/nav`（30 点）、非法任务 400；页面 consoleErrors 0、平台筛选正常；测试后已停止服务。
  - [x] `cmd /c scripts\daily.bat` 实跑退出码 0：33/33 净值、63 指数、0 新信号、日报与看板刷新；残留旧 `fundmon serve` 进程与旧 `__pycache__` 已清理。

## 待用户确认（阻塞相关功能，不阻塞代码改进）

- [ ] **018957 中航机遇领航混合C 2026Q4 季报复核与买入触发待加（P1）**：策略已于 2026-12-26 落地真实 `config/strategy.yaml`（不摊薄、三档卖出：250 日低点反弹 30% 卖 50%、反弹 50% 再卖剩余 50%、重新站上 MA60 后连续 5 日跌破清余仓；预算仅本地）。2026Q4 季报披露后 3 个交易日内复核订单/毛利率/前十大持仓/规模/经理：未恶化再手动添加两档右侧买入（站上 MA60 站稳 5 日 + 站上 MA120 站稳 5 日，金额仅本地）；若恶化则不补并执行退出。当前 `hold / 0 元`；买入未写入自动 trigger 是刻意为之（系统无人工季报闸门），不得在复核前自行添加。
- [ ] **行业主题基金清理**：14 只行业主题基金已按 2026-12-23 规模/费率/波动/趋势/持仓/重复度筛出“归核心/保留/观察/退出合并”建议；总账户顶层目标比例已于 2026-12-25 确认，但逐只保留/退出名单、021180 合并到 002910、防御/进攻内部比例仍待用户确认后再改本地 `config/strategy.yaml`（不自动卖出）。
- [ ] **债基安全垫具体归属**：目标配置已包含安全垫口径，但 1 万元安全垫具体放在哪只债基尚未确认；014086/014087 有 180 天持有期、006848 为 5–10 年农发债且 2,000 元全在途，需确认流动性安排后再调整债基策略。
- [ ] **在途份额确认**：部分天天基金持仓有在途金额，其中一只全部在途（`shares=0`）；v0.8 起可在实时看板「今日操作 → 在途确认」录入，待用户核对确认单后自行录入实际金额/份额/净值。
- [ ] **仓库可见性**：GitHub 仓库当前 public；是否改为 private 由用户决定。
- [ ] **真实交易对账**：账本 `txn` 已有 6 条有效手工流水（12-23 四笔已自动确认、12-24 两笔在途）；后续由用户核对平台确认份额，如需修正用「在途确认」覆盖，或提供脱敏流水做回放对账。
- [ ] **定投每日最大额度**：用户尚未在实时看板「定投计划」录入纳指/标普等限购基金的每日最大额；`019172` 与 `016452` 同指数是否分别定投或二选一由用户决定。系统不替用户编造金额。
- [ ] **逐只策略预算与触发位复核**：`config/strategy.yaml` 已按逐只画像/持仓逻辑/规模/限购信息重写（本地忽略，不入库）；用户实际使用后可微调某只基金的角色、预算、最大仓位与触发净值，由用户确认后再改。

## Backlog（按 ROADMAP 排期，不急于动手）

- [ ] v0.8 后续：交易明细批量导入（CSV/结构化文件 → 预览差异 → 确认入账，脱敏真实流水回放对账）
- [ ] v0.14 历史信号回测（重放 `run_rules`，对比普通定投基线；覆盖 `grid` / `active_review` 及自定义触发）
- [ ] v0.14 自建指数 PE 历史分位（基于每日 `index_eva` 沉淀）
- [ ] v0.15 加仓预算分配器（输入每月新增金额 → 按低配/估值/仓位上限输出分配表）
- [ ] v0.15 周报/月报汇总、前端预算可视化与历史报告浏览
- [ ] 飞书策略触发事件推送（v0.14 候选，待用户确认并自行提供飞书自定义机器人 webhook）：按 D023 方案扩展 `notify.py`，仅推送“触发日==最新净值日”的当日 buy/sell 事件、按日 digest、失败重试与幂等；历史回补不推买入；事件表补 `notified_at / notify_status / notify_error`；`notify.enabled=false` 与 webhook 保持本地忽略配置，启用前不修改系统计划任务。
- [ ] 数据源健康检查与抓取连续失败告警（v0.12 数据状态已提供基础）
- [ ] 分析增强：策略触发条件回放（可复用 `strategy_trigger_event`）、目标组合对比、体检阈值可配置、网页端恢复备份（误操作保护）

## 已完成（最近，供追溯）
- [x] **018957 中航机遇领航混合C 本地策略落地（2026-12-26，非代码改动）**：先备份 `backups/fund-sentinel-20261226-135001.zip`，再更新真实 `config/strategy.yaml` 018957 条目（`rule_family=rebound_tranche`、`as_of=2026-12-25`、三档卖出、预算=有效成本+计划新增；买卖参数见本地配置，不写入公开文档）；`lint` error 0 / warn 97（018957 无告警）；`dossier 018957` 重生成；看板 `/api/overview` 显示 `hold / 按计划等待触发 / 0 元` 并补记 2026-10-09 历史触发 1 条（事件 48→49）；Q4 季报后手动添加两档买入仍待办。
- [x] **v0.14.2 触发事件回补/实时评估动态取足预热窗口（2026-12-26）**：`strategy.py` 新增 `_required_trigger_bars / _trigger_eval_limit / _event_backfill_limit`，按最大 `ma + days` / `lookback` 动态取数，修复 `ma=250` 回补只取 260 条导致 MA250 预热不足、误记 2026-12-16/12-17 伪历史事件的问题，同时修复 `ma=250, days>11` 实时状态永远“确认中”；新增 2 个回归测试（总 108 例通过），并修复 DCA 测试依赖真实日期的既有脆弱断言；真实库只读验证 018957 中航机遇领航混合C 新试点：回补 351 条、90 天内只识别 2026-10-14；版本 `0.14.1 → 0.14.2`，D026/API/ARCHITECTURE/DATABASE/PRODUCT/ROADMAP/README/四件套同步；真实策略与真实库未写入。
- [x] **v0.14.1 试点评审修补（2026-12-25）**：`dossier.py` 第 1 节份额/成本/在途统一取叠加流水后的有效持仓（修复“市值−原始成本≠浮亏”），第 5 节新增预算口径与执行口径（`budget_yuan` 是总成本预算；`label/buy_rule/review_triggers` 不参与执行、人工闸门不能写进 trigger），未配置预算时显示“未配置”而非误导性“已占用=市值”；`lint.py` 新增 L12（CLI 传 DB）：`budget_yuan ≤ 当前有效持仓成本` error、剩余 < 买入合计 warn；新增 2 个回归测试（总 106 例通过）；真实配置 lint error 0 / warn 101，33 份证据包重生成；版本 `0.14.0 → 0.14.1`，D025/API/ARCHITECTURE/PRODUCT/ROADMAP/README/四件套同步。
- [x] **策略触发事件落库与历史回补（2026-12-25）**：新增 `strategy_trigger_event` 表（迁移版本 3，唯一约束防重）；`strategy.sync_trigger_events` 扫最近 260 条净值回补最近 90 自然日触发日，`run_update / run_check / run_report / write_dashboard_static / GET /api/overview` 均幂等调用；只有触发日==最新净值日显示当日买/卖动作，更早显示“历史触发（已过当时买点，不追）”；策略卡 `trigger-event-hint`、详情触发卡 `fd-trigger-event` 与右栏“策略触发记录（最近 5 条）”；真实库先备份（`backups/fund-sentinel-20261225-141953.zip`）再迁移回补 48 条（14 只基金），`015868 国泰海通中证1000指数增强C` 补记 2026-12-02 与 2026-12-10；服务 PID 39492，静态快照已重生成；新增 `tests/test_trigger_events.py` 7 例（总 83 例通过）；实时/离线 Chrome 验证 0 错误；D023、DATABASE/API/ARCHITECTURE/PRODUCT/README/CHANGELOG 与本轮四件套同步；飞书推送仅规划未实现。
- [x] **前端体验优化（2026-12-25）**：`config.fund_type_info` 统一基金类型（债基/指数基金/主动基金/黄金商品，指数增强子类型）并写入持仓/策略；详情页顶部为网格基金展示每档“买入线 → 金额 / 买入后反弹一格卖出线 → 金额”的买卖时机卡片，同时有自定义触发时分“策略触发/网格档位”，移除页尾重复网格值；策略卡片显示基金类型与网格卖出参考，未登记定投计划时 what-if 改为不扣款提示；策略页新增类型 × 操作（适合买入/适合卖出/可定投/等待/复核/网格）二维筛选，持仓页新增类型筛选；详情返回恢复滚动位置与筛选状态（含刷新详情后返回）；真实数据/Chrome DevTools 交互/390px 响应式验证通过，76 例离线测试通过，静态快照与文档同步。
- [x] **目标配置确认（2026-12-25）**：用户确认总账户目标 债券 49.21%（含独立债基安全垫，金额仅本地）、宽基与价值 18.29%、海外 QDII 18.96%、行业主题 6.77%、黄金 6.77%；`config/funds.yaml` 已更新 `category_targets`、`category_labels`（宽基与价值/行业主题），并将 023918、022720 从行业主题归入 `a_core`；`reports/dashboard.html` 已重生成，实时 `/api/overview` 已反映新目标；当前快照债券 49.39%、宽基与价值 12.74%、行业主题 17.21%、海外 17.10%、黄金 3.56%。
- [x] **v0.13.2 仓位上限仅提醒 + 显式预算口径 + 网格同步**（2026-12-24）：所有角色取消 `max_weight` 自动减仓与买入截断；`max_weight` 只生成独立 `position_alert`；未配置 `budget_yuan` 时 `budget_basis="none"`；`rule_grid` 不再按上限拦截/削减档位；`active_cap_alert` 文案；测试 75 通过；真实只读构建 33 只策略、`/api/overview` 200、静态快照重生成、本地 8765 服务重启（PID 19396）；API/ARCHITECTURE/PRODUCT/DATABASE/README/DECISIONS D022/ROADMAP/四件套同步。
- [x] **v0.13.1 单只基金投资规划 + 均线/触发价可视化**（2026-12-24）：`strategy.py` 主动基金超 `max_weight` 改为独立 `position_alert`、不覆盖逐只买卖计划；增加 `triggers[].plan_text` 与 `.2%` 精度；详情页按“仓位提醒→当前判断→什么时候买/卖→买卖/退出/观察/逻辑/画像”展示；SVG 叠加 MA20/MA60 与买卖触发价虚线及图例；018957 本地策略文案改写（数值不变）；测试 71 → 72 通过，实时/离线无头验证 0 错误，本地 8765 服务已重启；D021 与全量文档/快照/记忆同步。
- [x] **v0.13.0 基金详情页**（2026-12-24）：新增 `#/fund/<code>` 独立子路由与 `#fundDetailPage`（不占顶部一级标签，记录来源页返回）；持仓表整行/基金名、策略卡基金名、交易流水/定投计划基金名可点击进入；详情聚合当前动作与金额、6 项 KPI、完整投资策略（理由/what-if/画像/逻辑/指标/买卖/止盈/退出/估值口径/触发条件表/网格档位/锚点）、近 250 交易日净值 SVG 与区间统计、基本信息、持仓与预算、定投计划/当前信号/最近交易；支持跳总览选中同一基金；复用策略渲染辅助函数与 `/api/overview`、`/api/nav`，无新增后端接口/表；新增 `tests/test_v013.py` 2 例（总 69 → 71 通过）；真实只读 + 无头 Chrome 实测实时/离线详情、进入返回、跳总览、移动端无溢出；版本 `0.12.0 → 0.13.0`，D020 与全量文档/静态快照/记忆同步。
- [x] **v0.12.0 组合分析/体检 + 数据状态 + 备份 + 策略 what-if + 前端分析页**（2026-12-24）：新增 `backend/analytics.py / status.py / backup.py`；`strategy.py` 买入受合并 `max_weight` 约束并输出 `what_if`；`rules.py` 网格逐只上限优先/部分买入/空余不建档；`dashboard.py` 注入 `data_status/analytics` 并内联拆分后的 `frontend/`；前端拆为 `index.html + styles.css + app.js`，顶部六页新增「分析」页、状态条、策略 what-if；CLI `backup / restore` 与 `GET /api/backup`；新增 `tests/test_v012.py` 18 例（总 51 → 69 全部通过），真实数据只读验证，D019 与全量文档/记忆同步；`.gitignore` 加入 `backups/` 与 WAL/SHM。
- [x] **v0.11.0 逐只策略 2.0**（2026-12-24）：`config.py` 扩展逐只策略/trigger 白名单校验；`strategy.py` 新增自定义触发（`nav_below / nav_above / ma_above`）、预算/剩余/画像/规则文本输出与超上限减仓；`rules.py` 移除网格大类超配阻断；前端策略卡新增预算/触发 chip/完整规则详情；`report.py` 展示预算并更新口径；模板与测试同步（48 → 51）；真实 `strategy.yaml` 已按逐只画像重写（本地忽略）；文档/记忆同步。
- [x] **v0.10.1 技术审计修复**（2026-12-24）：虚构示例模板；网格幽灵卖出/策略重复喊买；DCA 事务+幂等键；手动确认 pending；移除持仓重放；旧规则迁移与过滤；状态/配置校验；解析/雷达/Web/转义加固；测试 37 → 48；文档/记忆同步；删除 `TECHNICAL_AUDIT.md`。
- [x] **v0.10 昨日买入自动确认 + 申购费率 + 顶部多展示页**（2026-12-24，提交见 `git log`）：`db.py` 幂等补 `txn.fee_rate` 与 `nav_on_or_after`；`ledger.py` 新增 `_resolve_pending_buys / _resolved_replay`（T 日或之后首个有效净值自动确认、手动确认 FIFO 覆盖、外扣法费率）；`report.py` / `tasks.py` 展示自动确认；前端新增顶部吸顶标签 + hash 路由 + 徽标 + 费率字段 + 在途确认可覆盖自动确认；测试 33 → 37；同步 D015/D016 与全量文档/记忆。

- [x] **v0.9 定投计划自动写入 + 逐只投资策略**（2026-12-24，提交见 `git log`）：新增 `backend/dca.py`、`backend/strategy.py`、`dca_plan/dca_exec` 表、`config/strategy.example.yaml`；`rules.py` 升级为六类规则（综合估值、慢网格状态机、主动复核、5/25 再平衡、A/C 合并上限），删除 `drawdown_buy`；`tasks.py` daily 流水线加入 `dca`；`web.py` 新增定投计划 CRUD 与锚点重设接口；前端新增「定投计划」与「逐只投资策略建议」卡片；`report.py` 新增两章；测试 23 → 33；同步 D013/D014 与全量文档/记忆。
- [x] **v0.8 交易流水 / 今日操作录入（手工 MVP）**（2026-12-24，提交见 `git log`）：新增 `backend/ledger.py`、`txn` 表与 `insert_txn/txns/void_txn/remove_txn`；`calc.py` 改用 `effective_holdings`；`tasks.py` 新增 `apply_transaction/void_transaction`（自动刷新规则/日报/看板）；`report.py` 新增最近操作记录；`web.py` 新增 `/api/transactions` GET/POST/DELETE；`frontend/index.html` 新增今日操作表单与最近流水撤销；测试 19 → 23；同步 D012 与全量文档/记忆。
- [x] **AR-20261224-1 信号展示逻辑去重**（P1，2026-12-24，提交 `bca5291`）：新增 `backend/presenters.py`（`rule_name/action_label/signal_object`）；`report.py`、`dashboard.py`、`notify.py` 共用，删除 `web.py` 与 `report.py` 的重复映射/分支；`TestPresenters` + report/dashboard 一致性测试通过。
- [x] **AR-20261224-2 任务流水线收敛**（P1，2026-12-24，提交 `bca5291`）：新增 `backend/tasks.py`（`run_update/run_check/run_report/run_daily/run_task`）；原 `web.py` 看板组装/渲染/静态快照拆入 `backend/dashboard.py`，`web.py` 只留 HTTP 传输；CLI 与 Web 共用流水线；`TestTasks` 2 个用例通过。
- [x] v0.6 工程架构与协作文档体系（`29430cc` 重构 + `e473e3a` 文档 + 本记忆文件提交）
- [x] 基线架构审查并记录 5 项发现（`docs/ARCHITECTURE_REVIEW.md`）
- [x] 同步天天基金持仓、多平台与在途金额支持（v0.5，`351263b` / `4a896f0` / `20ec928`）
- [x] 本地 Web 看板、离线快照、桌面快捷方式与每日计划任务（v0.4）
- [x] 首个可用版本（v0.1）：抓取、SQLite、五类规则、日报、雷达、推送、11 个单测
## 审计暂缓项（后续产品设计）

- [ ] 建议/执行/成交三态分离与结构化 `signal.payload_json/eval_date/data_date` 重算；规则仲裁层统一每只基金每日最终动作
- [ ] `rule_state` 增加 `state_version`；止盈/网格仅在用户确认成交或账本出现对应交易后推进
- [ ] 前端进一步自动化冒烟测试进仓库（v0.12 已拆源文件并人工无头验证）
- [ ] 用户决定是否清理 Git 历史中的旧版真实持仓模板
