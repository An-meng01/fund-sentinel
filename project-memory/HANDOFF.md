# 对话交接（HANDOFF）

> 用途：新会话 / 下一个 AI 从这里快速接手，不必回读历史对话。
> 最后更新：2026-12-26
> 交接时仓库状态：v0.14.2（触发事件回补与实时评估按配置动态取足预热窗口；修复 `ma=250` 回补误记历史事件；108 个离线测试；工作区干净后推送 main）。基础为 v0.14.1（dossier 有效持仓/预算口径 + lint L12，106 测试）与 v0.14.0（触发词表扩展、研究字段、lint、dossier，104 测试）；此前 v0.13.2 + 前端体验优化 + 策略触发事件回补（83 测试）。

## 0. 最新更新（2026-12-26 v0.14.2 触发窗口修复）

- **触发背景**：评审 `018957 中航机遇领航混合C` 外部 AI 第二版试点方案时发现：`ma_below ma=250 days=5` 在 v0.14.1 回补时仍固定只取 260 条净值，MA250 只有最后约 11 个交易日可计算，系统会把 2026-12-16（12-24 口径）/ 2026-12-17（12-25 口径）误记为历史触发日，而全量历史真正触发日是 2026-10-14（净值 3.7233、MA250=4.0844）；每天新净值还会让伪事件日期继续后移。同时 `ma=250, days>11` 的合法配置在实时评估中永远只能数到 11 天。
- **已完成**：`strategy.py` 新增 `_required_trigger_bars / _trigger_eval_limit / _event_backfill_limit`：按基金全部触发条件取 `max(ma+days+1, lookback+1)`，实时评估至少 260 条并按需扩展；历史回补再加 90 自然日保守缓冲 + 5 条；`_evaluate_triggers` 与 `sync_trigger_events` 改用动态窗口。`tests/test_v014.py` 新增 2 例（MA250 回补完整预热、MA250 长确认日动态评估），总 108 例通过；`tests/test_core.py` 修复 DCA 用例依赖系统真实日期导致 12-26 起失败的既有脆弱断言。真实库只读验证：018957 新试点 S3 取 351 条，回补候选仅 2026-10-14；真实 `config/strategy.yaml` 与真实数据库未写入。版本 `0.14.1 → 0.14.2`；D026、API/ARCHITECTURE/DATABASE/PRODUCT/ROADMAP/README 与本轮四件套同步。
- **后续进展（2026-12-26 018957 行业研究补齐与策略二次修订）**：按用户指令先写入自拟方案，再按“去做行业研究补齐方案完善度”检索核对 2026-12 公开研报/公告/媒体后修订真实 `config/strategy.yaml`（本地忽略不入库）：不补仓（删除原 `budget_yuan` 与 250 元两档待加买入，改为不预留预算、不配自动 trigger；仅当主题仓位回到约 8% 以下 + 2026Q4/2027Q1 季报验证 + 站上 MA120 站稳 5 日才人工重评）；三档卖出保留（250 日低点反弹 30% 卖 50%、反弹 50% 再卖剩余 50%、重新站上 MA60 后连续 5 日跌破清余仓）；补充行业研究结论到 `evidence / invalidation / review_triggers`。二次修订前已备份 `backups/fund-sentinel-20261226-140307.zip`；`lint` error 0 / warn 97（018957 无告警）；`dossier 018957` 重生成；只读回放当前 `hold / 按计划等待触发 / 0 元`、`budget_basis=none`；看板 `/api/overview` 读取新配置；首次落地时已幂等补记 018957 历史事件 1 条（2026-10-09，ma_below MA60，净值 3.9413 / 阈值 4.4691），事件总数 48→49，不产生当日动作。**研究要点**：2026Q3 北美四大 CSP Capex 同比 +84%~108%，2027 年 1.6T 出货预期 3283 万→7136 万只、订单能见度到 2027/部分 2028；但三大龙头 2026Q1-3 存货 425.6 亿元≈Q3 单季营收 105%、经营现金流/归母净利仅 30.6%，2027H2 供给缓解后价格/毛利率下行是核心风险窗口；市场已定价 2027-2028 增速回落与政策风险；基金 Q3 单季亏损 63.97 亿元、规模缩水、经理仍超配科技且韩浩在管规模占公司混合型基金八成以上。**下一步**：2026Q4 季报披露后 3 个交易日内复核订单/毛利率/前十大持仓/规模/经理；2027Q1 季报与北美云厂商 2027 Capex 指引是下一验证窗口；S1/S2 触发价随 250 日低点动态下移，S3 当前“已跌破（已触发过）”不追卖，重新站上 MA60 后再跌破才重新触发。

## 0.1 前序更新（2026-12-25 v0.14.1 试点评审修补）

- **触发背景**：018957 中航机遇领航混合C 外部 AI 试点方案严格评审不通过：① `budget_yuan: 200` 按系统“总成本预算”口径被已有有效持仓成本占满，两条买入触发全部 `budget_blocked`（金额 0），而 lint 只比买入合计与 budget_yuan；② 证据包份额/成本用原始 `funds.yaml`、市值/浮亏用有效持仓，导致 `市值 − 成本 ≠ 浮亏`；③ `label/buy_rule/review_triggers` 不参与执行、系统无“人工闸门”字段，试点把“Q4季报确认后买入”写进文案却交给纯均线触发。
- **已完成**：`dossier.py` 第 1 节份额/成本/在途改用 `portfolio_snapshot` 有效持仓；第 5 节写明预算口径（总成本预算、`成本+N`、卖出释放预算）与执行口径（人工闸门不能写进 trigger，确认前不配置对应触发），未配置 `budget_yuan` 时不算“已占用”；研究者待填增加人工闸门一问。`lint.py` 新增 L12（`lint_strategies(cfg, today=None, db=None)`，CLI 传 DB）：`budget_yuan ≤ 有效成本` → error（全部买入被拦截，提示改为“成本+买入合计”或删除预算），剩余 < 买入合计 → warn；不传 DB 退回原始成本保持兼容。版本 `0.14.0 → 0.14.1`；`tests/test_v014.py` 新增 2 例（总 106 通过）；真实 lint 仍 0 error / 101 warn；`dossier --all` 已重生成；D025、API/ARCHITECTURE/PRODUCT/ROADMAP/README/CHANGELOG/CURRENT_STATE/TASKS 同步。真实 `config/strategy.yaml` 未改。
- **下一步**：用重生成的 `reports/dossiers/018957-中航机遇领航混合C.md` 重开外部 AI 试点（建议：Q4 季报前只配卖出端或买入触发延迟到季报确认后再写入；若保留买入端，`budget_yuan` 设为有效成本+200 或删除；`nav_above 4.0267` 改动态 `ma_above ma=250 days=1`）；产出先跑 `python -m backend lint` 与内存回放，确认后才写入真实配置。

## 1. 一句话现状

基金哨兵是本地 Python 3.14 + SQLite + 原生前端的个人基金监控工具；已支持 33 只多平台持仓（支付宝 + 天天基金，含在途金额）、交易账本 `ledger.py`、定投计划（每日/每周/每月自动写入在途，幂等）、逐只策略引擎 `strategy.py`（7 种角色、慢网格锚点与三档、逐只画像/规则文本、自定义触发、显式预算、独立仓位提醒、what-if、大类超配不冻结单只策略、限购基金只定投不网格）、六类规则、日报、低位指数雷达与本地 Web 看板（六页：总览/分析/持仓/策略/交易/定投 + 独立基金详情子路由 `#/fund/<code>`）；v0.13.2 所有角色超过 `max_weight` 都只做独立 `position_alert`（不覆盖策略、不自动减仓、不阻断/截断买入），未配置 `budget_yuan` 时 `budget_basis="none"`；`rule_grid` 不再按仓位上限拦截或削减档位。真实库已有 6 条有效交易流水（12-23 四笔已自动确认、12-24 两笔在途），尚未登记定投计划。2026-12-25 用户已确认总账户目标配置：债券 49.21%（含独立债基安全垫，金额仅本地）、宽基与价值 18.29%、海外 QDII 18.96%、行业主题 6.77%、黄金 6.77%；`config/funds.yaml` 已更新 `category_targets` 与 `category_labels`，023918、022720 已归入 `a_core`；当前快照债券 49.39%、宽基与价值 12.74%、行业主题 17.21%、海外 17.10%、黄金 3.56%。待确认：1 万元安全垫具体放在哪只债基、14 只行业主题基金最终名单与逐只策略。2026-12-25 前端体验优化：新增统一 `fund_type`（持仓/策略输出）、网格 `levels[].sell_nav`/`grid_open_levels`；详情页顶部按档展示网格买入/卖出时机，策略卡显示基金类型与网格卖出参考，未登记定投计划时 what-if 不再显示 0→0；策略页支持类型 × 操作二维筛选（适合买入/适合卖出独立），持仓页支持类型筛选；详情返回恢复原滚动位置与筛选（刷新详情后返回也可恢复）。2026-12-25 策略触发事件回补：新增 `strategy_trigger_event` 表（迁移版本 3），`sync_trigger_events` 在更新/检查/日报/静态看板/`GET /api/overview` 时幂等回补最近 90 自然日触发日；只有触发日等于最新净值日才保留当日买卖动作，更早的显示“历史触发（已过当时买点，不追）”；真实库回补前已备份并写入 48 条事件、覆盖 14 只基金；83 例离线测试通过，Chrome 验证实时/离线一致、0 错误；本地看板单一进程 PID 39492；`reports/dashboard.html` 已重生成。飞书推送本轮仅规划（D023），未启用 webhook、未改 `notify.py`。

## 2. 接手必读（按顺序）

1. `AGENTS.md` —— 开发规范与文档地图（最高优先级）。
2. `project-memory/CURRENT_STATE.md` —— 当前状态、数据规模、命令、已知债务。
3. `project-memory/TASKS.md` —— 当前待办与待用户确认事项。
4. 与任务相关的 `docs/`：架构看 `ARCHITECTURE.md`，表结构看 `DATABASE.md`，接口/命令看 `API.md`，决策背景看 `DECISIONS.md`，排期看 `ROADMAP.md`，架构审查看 `ARCHITECTURE_REVIEW.md`。

## 3. 本轮完成了什么（2026-12-25 策略触发事件回补 + 飞书推送规划）

- **事件落库与幂等**：`db.py` 新增 `strategy_trigger_event` 表（唯一约束 `(code, trigger_key, triggered_date)`，索引 `idx_trigger_event_code_date`）与 `insert_trigger_events / trigger_events`；`schema_migrations` 升至版本 3；`backup.py` manifest 统计新增事件数。
- **回补与状态语义**：`strategy.py` 新增 `STRATEGY_EVENT_BACKFILL_DAYS=90`、`_trigger_key / _nav_bars / _trigger_events_in_series / sync_trigger_events / _event_out`；`sync_trigger_events` 扫最近 260 条净值，回补最近 90 自然日所有历史触发日；`build_strategies` 仍纯读取，附加 `trigger_events / trigger_event_count` 与每条触发的 `events / last_event / last_triggered_date / last_triggered_today`；触发日==最新净值日才保留 `buy/sell` 当日动作，更早触发改为只展示“历史触发（已过当时买点，不追）”，避免漏看后追买。
- **调用链**：`tasks.run_update / run_check / run_report`、`dashboard.write_dashboard_static`、`web.py GET /api/overview` 都调用 `sync_trigger_events`；`run_task` / CLI `update`、`check` 输出新增事件数。
- **前端展示**：策略卡新增 `.trigger-event-hint`（最近触发日期、当日/历史状态、共 N 条）；详情触发卡新增 `fd-trigger-event` 历史提示；详情右栏“计划、信号与记录”新增“策略触发记录（最近 5 条）”。
- **真实库验证**：先备份 `backups/fund-sentinel-20261225-141953.zip`（971.9 KB），重启 8765 服务为 PID 39492；`GET /api/overview` 触发迁移并回补 48 条（14 只策略基金），重复请求仍为 48；最新净值日 2026-12-24 当日事件仅 `024203 永赢制造升级智选混合C` 突破1.36（20日高）买入；`015868 国泰海通中证1000指数增强C` 有 2026-12-02、2026-12-10 两条历史触发；静态快照 775,810 bytes（2026-12-25 14:20:25）已含记录；Chrome CDP 实时/离线验证 0 JS 错误，14 个 `.trigger-event-hint`。
- **测试与文档**：新增 `tests/test_trigger_events.py` 7 例（总 83 例通过）；`tests/test_v013.py` 补充事件渲染标记；同步 DATABASE、API、ARCHITECTURE、PRODUCT、DECISIONS D023、CHANGELOG、README、CURRENT_STATE、TASKS、HANDOFF。
- **飞书推送（仅规划）**：设计记录在 `docs/DECISIONS.md` D023；事件表预留 `notified_at / notify_status / notify_error` 字段规划（当前表尚未加列）；只推“触发日==最新净值日”的当日事件，历史回补不推买入；按日 digest、失败重试与幂等；webhook/secret 只放本地忽略配置；`notify.enabled=false`、webhook 为空；计划任务 `FundSentinel` 仍为 Interactive only，待推正式接入时改 `StartWhenAvailable`。

## 3.1 前序：2026-12-25 前端体验优化
- **统一分类与网格卖出线**：`config.fund_type_info` 统一 `bond/index/active/gold`（含指数增强子类型，不按 `tracked_index` 误判主动基金），`dashboard.positions[]` 与 `strategy.strategies[]` 输出 `fund_type/fund_type_label/fund_subtype_label`；`strategy.levels[]` 增加 `sell_nav`，顶层增加 `grid_open_levels`。
- **网格基金顶部买卖时机**：详情页「什么时候买 / 什么时候卖」新增 `.grid-trigger` 卡片（每档买入线/金额 + 买入后反弹一格卖出线/金额 + 当前净值/较现价幅度/状态），013309 等混合策略分“策略触发/网格档位”；移除页尾重复网格值；策略卡显示基金类型与卖出参考；DCA 金额为 0 时 what-if 改为“登记定投计划后生效，当前不扣款”。
- **筛选与返回定位**：策略页类型（全部/债基/指数基金/主动基金/黄金商品）× 操作（全部/适合买入/适合卖出/可定投/等待持有/复核清理/网格），持仓页类型筛选；返回时通过 `state.pageScroll + sessionStorage` 恢复滚动位置与筛选，应用内优先 `history.back()`，刷新详情后返回也能恢复。
- **验证与文档**：76 例离线测试通过；真实库 33 只类型分布 `index 14（增强 1）/ active 11 / bond 6 / gold 2`；Chrome DevTools 验证策略/持仓筛选、013304/013309 网格卡片、策略 900px/持仓 700px/刷新后 650px 滚动恢复、390px 三页无横向溢出、0 console error；静态快照重生成，本地 8765 仅保留 PID 9228；API/PRODUCT/四件套同步。

## 3.2 前序：v0.13.2 仓位上限仅提醒 + 显式预算口径 + 网格同步（2026-12-24）
- **所有角色取消超限自动减仓**：`strategy.py` 删除 `core_value/grid/gold` 自动“超上限减仓”分支与买入截断；`max_weight` 只生成独立 `position_alert`，不覆盖主结论；`what_if.will_exceed_cap` 继续展示执行后是否越过提醒线。
- **预算只认显式 `budget_yuan`**：未配置时 `budget_basis="none"`、`strategy_budget_yuan/budget_used_yuan/budget_remaining_yuan=None`、`trigger_budget=inf`，买入触发不因仓位上限被 `budget_blocked` 或截断；`what_if` 支持预算字段为 `None`。
- **网格规则同步**：`rules.rule_grid` 删除 `max_weight`/全局 `position_cap` 的拦截与金额削减，只保留估值与止盈冲突约束；`position_cap` 规则继续独立提醒；`rule_active_review` 超上限动作改为 `active_cap_alert`（`presenters.py` 新增标签，保留旧 `active_trim` 兼容历史信号）。
- **展示与文档**：前端预算不足文案改为“当前策略预算不足”；日报同步口径；API、ARCHITECTURE、PRODUCT、DATABASE、README、DECISIONS D022、ROADMAP、CHANGELOG、CURRENT_STATE、TASKS 同步；版本 `0.13.1 → 0.13.2`。
- **测试**：75 例通过；覆盖所有角色不自动超限减仓、无预算时超额主动基金仍可买、网格超限仍买完整档位、`position_cap` 独立提醒。

### v0.13.1 已完成（背景，保留备查）

### v0.13.0 已完成（背景，保留备查）
- **路由与入口**：新增 `#/fund/<code>` 子路由（不占顶部一级标签），记录 `fundReturn` 返回来源页；持仓表整行/基金名、策略卡基金名、交易流水/定投计划基金名均可进入；非法代码显示空态。
- **详情内容**：头部动作/金额/角色标签 + 6 项 KPI；左侧完整投资策略（当前理由、what-if、画像、逻辑、观察指标、买入/加仓、止盈/减仓、退出规则、估值口径、触发条件表、网格档位、锚点）+ 近 250 交易日 SVG 净值走势与区间统计；右侧基本信息、持仓与预算、定投计划/当前信号/最近交易；支持返回来源页与跳总览选中同一基金。
- **实现约束**：纯前端改动，无新增后端接口/表；复用策略辅助函数（规则/触发/档位/what-if/锚点）；实时走势走 `/api/nav?code=&days=250`，离线优先 `nav_series[code]`；`tests/test_v013.py` 2 例，总 69 → 71；D020、README、docs 与四件套同步；静态快照已重新生成。

### v0.12.0 已完成（背景，保留备查）
- **组合分析/体检**：新增 `backend/analytics.py`（XIRR 二分、当前权重每日再平衡模拟曲线 6m/1y/3y、收益/年化/波动/最大回撤/夏普/卡玛、集中度 A/C 合并、账户摘要、四维体检）；纯标准库，只用真实库只读验证。
- **数据状态**：新增 `backend/status.py`，`/api/overview` 与静态快照包含 `data_status`，看板顶部跨页状态条。
- **备份恢复**：新增 `backend/backup.py`（zip = manifest + SQLite 一致性快照 + 本地配置；校验路径/符号链接/大小/清单外文件/sha256/integrity_check；恢复前自动 `pre-restore` 备份并原子替换）；CLI `backup / restore`，Web `GET /api/backup`。
- **策略 what-if/上限**：`strategy.py` 买入受合并 `max_weight` 剩余空间约束，逐只输出 `what_if`；`rules.rule_grid` 逐只 `max_weight` 优先、部分买入、无空间不建档/不产生幽灵卖出。
- **前端拆分与分析页**：`frontend/{index.html,styles.css,app.js}`，渲染时内联保持单文件离线快照；新增「分析」页四张卡片（体检、收益与风险 canvas、集中度与配置观察、数据状态与备份）；策略卡显示 what-if。
- **测试与文档**：新增 `tests/test_v012.py` 18 例，总 51 → 69 全部通过；D019、`README`、`docs/{PRODUCT,ARCHITECTURE,API,ROADMAP}` 与四件套同步；v0.12.0 完成，回测顺延 v0.13、资金规划顺延 v0.14。

### v0.11.0 已完成（背景，保留备查）
- **自下而上优先**：每只基金在 `config/strategy.yaml` 可写 `strategy / profile / thesis / indicators / buy_rule / sell_rule / exit_rule / budget_yuan / max_weight / triggers`；大类超配只做提示与再平衡参考，`rule_grid` 移除 `cat_over` 买入阻断，不再清零单只基金预算。
- **自定义触发**：`strategy.py` 新增 `nav_below / nav_above / ma_above` 触发评估，采用穿越/首次达标语义（不每日重复），输出触发状态、参考位、距离、金额与预算限制；买入金额受剩余预算约束。
- **预算与上限**：`budget_yuan` 成本口径剩余预算；未配置按 `max_weight × 总资产`；同基金 A/C 合并超上限在主动/核心/网格/黄金分支统一提示“超上限减仓”（不清仓）。
- **分角色落地**：主动基金不网格，按“超上限 → 自定义卖/买 → 深回撤复核 → 等待/季度复核”顺序；网格/核心/黄金保留慢网格并支持自定义触发；观察仓支持回踩补仓；债券与限购 QDII 仍不网格。
- **展示与报告**：策略卡新增预算/已用/剩余、触发 chip（买/卖、参考位、金额、状态、预算限制）与 `<details>` 完整规则文本；`report.py` 展示预算并更新口径说明；`config/strategy.example.yaml` 同步模板。
- **真实配置**：`config/strategy.yaml` 已按逐只画像/持仓逻辑/规模/限购信息与保留的网格配置重写（本地忽略，不入库，不记录个人金额/预算到仓库）。
- **测试与文档**：总用例 48 → 51 全部通过；同步 D018、`ROADMAP`（回测顺延 v0.12、资金规划顺延 v0.13）与全量文档/记忆。

### v0.10 已完成（背景，保留备查）
- **自动确认**：`db.py` 新增 `nav_on_or_after` 与 `_migrate()` 幂等补 `txn.fee_rate`；`ledger.py` 新增 `_resolve_pending_buys / _resolved_replay`，昨日及更早未确认买入按申请日或下一交易日首个有效净值外扣法自动确认，今日买入/QDII 净值未出保持在途，手动 confirm 按 FIFO 覆盖且不重复计；`replay` 保持纯函数；报告/推送/流水输出自动确认标记与确认净值日期。
- **申购费率**：交易表单新增费率（%），后端存小数并校验；成本按实付、份额按外扣法估算。最近操作表显示自动确认 chip 与按日净值；「在途确认」可确认额度包含可覆盖的自动确认买入。
- **顶部多展示页**：`frontend/index.html` 顶部吸顶标签（总览/持仓/策略/交易/定投）+ hash 路由 + 徽标 + 键盘/移动端支持；卡片 `data-page` 分组显隐，交易/定投页全宽，切回总览重绘 canvas，离线快照隐藏交易/定投标签。
- **测试与文档**：总用例 33 → 37 全部通过；同步 D015/D016 与全量文档/记忆。

### v0.9 已完成（背景，保留备查）


- **定投计划**：新增 `backend/dca.py` 与 `dca_plan/dca_exec` 表；看板登记每日/每周/每月定投，登记次日起自动把到期定投经 `ledger.add_transaction` 写为 `shares=0` 的在途 `buy` 流水（计入在途与成本），用户确认份额后在「在途确认」录入；`dca_exec(plan_id,date)` 唯一防重复；暂停恢复从次日算、不补暂停期；删除软停用保留历史；交易日优先库内净值日期，空库退化周一至周五。
- **逐只策略**：新增 `config/strategy.example.yaml`（真实 `strategy.yaml` 被 .gitignore 忽略）与 `backend/strategy.py`；7 种角色（`core_value / grid / gold / dca_limited / bond / active / watch`）；每只基金输出角色策略、当前动作、金额（元+占总资产%）、理由、网格锚点/步长/三档（20/30/50%、每档反弹一格卖一格）、自动复核（180 天 + 上涨 + 综合分<70%）与人工重设保护、限购基金强制无网格。
- **规则升级**：`rules.py` 改为六类（`valuation_dca` 用 PE/PB 综合分仅 `core_value`、`grid` 状态机、`active_review`、`take_profit`、`rebalance` 5/25 带宽、`position_cap` A/C 合并），删除 `drawdown_buy`；`calc.py` 新增 `valuation_score / rebalance_band`。
- **聚合/任务/接口**：`config.py` 新增 strategy 配置；`tasks.py` 的 `TASKS` 增加 `dca`，daily 改为 `update → dca → check → report → push`，新增定投增改停与锚点重设任务封装；`web.py` 新增 `/api/dca-plans` GET/POST/PATCH/DELETE 与 `/api/strategy/reset-anchor`；`/api/overview` 增加 `dca_plans / strategies / strategy_summary`；`cli.py` 新增 `dca`。
- **前端与报告**：`frontend/index.html` 新增「定投计划」卡片与「逐只投资策略建议」卡片（筛选、金额元+占比、三档网格、重设锚点），顶部新增「执行定投」；`report.py` 新增「三、定投计划」「七、逐只策略建议」；`presenters.py` 补新规则/动作文案。
- **测试**：总用例 23 → 33，全部离线通过；临时库 + 无头浏览器验证通过，真实库未写入测试数据。
- **文档与记忆**：`DECISIONS.md` 新增 D013/D014；同步 `PRODUCT / ARCHITECTURE / DATABASE / API / ROADMAP / ARCHITECTURE_REVIEW / README` 与四件套。

### v0.8 已完成（背景，保留备查）

- **账本**：新增 `backend/ledger.py`（`KINDS / KIND_LABELS / LedgerError / HoldingState`、`replay`、`effective_holdings`、`add_transaction`、`list_transactions`、`void_transaction`）。`config/funds.yaml` 保持期初持仓基线不被直接改写；有效持仓 = 期初 + 有效流水按 `(date, id)` 重放；移动加权平均成本，在途先计成本后转份额，卖出按均价扣减并计算已实现盈亏，现金分红冲减成本，红利再投只增份额；撤销软删除，若导致后续流水失效则拒绝。
- **存储**：`backend/db.py` 新增 `txn` 表与索引、`insert_txn / txns / void_txn / remove_txn`。
- **快照与报告**：`calc.portfolio_snapshot` 通过 `effective_holdings` 取持仓，`total_ret` 仅在 `total_cost > 0` 时计算；`report.py` 新增「二、最近操作记录」（最近 10 笔）并顺延章节；`dashboard.py` 总览新增 `transactions`（最近 30 条）。
- **任务与 HTTP**：`tasks.apply_transaction / void_transaction` 统一 `_TASK_LOCK`，写入/撤销后自动 `run_check → run_report → write_dashboard_static`（不联网抓净值）；`web.py` 新增 `GET /api/transactions?limit=`、`POST /api/transactions`、`DELETE /api/transactions/<id>` 与 `_read_json` 校验（业务错误 400）。
- **前端**：`frontend/index.html` 实时模式主列顶部新增「今日操作」表单（基金/操作类型/日期/金额/份额/确认净值/备注 + 动态当前份额/在途提示 + 前端校验 + 保存并更新分析）与「最近操作记录」表（在途标记、已实现盈亏、撤销确认弹窗）；保存/撤销后 `refreshLive()` 自动刷新；净值走势刷新保留当前选中基金；KPI 标签「累计净投入」改为「持仓成本」；离线快照隐藏录入与任务按钮。
- **测试**：`tests/test_core.py` 新增 `TestLedger` 3 个 + `TestWeb.test_transaction_http_flow` 1 个，总用例 19 → 23；覆盖五类操作、非法输入、撤销级联、HTTP 全流程与日报/看板联动。
- **文档与记忆**：`docs/DECISIONS.md` 新增 D012；同步 `PRODUCT / ARCHITECTURE / DATABASE / API / ROADMAP / ARCHITECTURE_REVIEW / README` 与 `project-memory/` 四件套。提交历史（本轮）：`feat` 代码/测试 → `docs` → `memory`（哈希见 `git log`）。

### v0.7 已完成（背景，保留备查）

- 新增 `backend/presenters.py`：`RULE_NAMES / ACTION_LABELS / rule_name / action_label / signal_object` 成为信号展示唯一事实来源；`report.py`、`dashboard.py`、`notify.py` 共用，删除旧的重复映射与行内分支；`take_profit_t*` 统一 `分批止盈（第 N 档）`，大类对象统一 `名称（大类）`。
- 新增 `backend/tasks.py`：`run_update / run_check / run_report / run_daily / run_task`、`TASKS`、`_TASK_LOCK` 成为任务编排唯一实现；删除 `cli.py` 的 `cmd_update/check/report/daily` 与 `web.py` 的 `run_task` 副本；CLI 与 Web 共用 `run_daily`，`run_log(daily)` detail 统一 `signals=… report=… push=…`。
- 新增 `backend/dashboard.py`：从 `web.py` 拆出 `build_dashboard_data / render_dashboard / write_dashboard_static` 与前端路径常量；`web.py` 只保留 `make_handler / serve` 传输层。
- `tests/test_core.py`：原 `TestWeb` 改为从 `backend.dashboard` 导入；新增 `TestPresenters`（2）、`TestTasks`（2）、`TestWeb.test_signal_presentation_consistent_between_report_and_dashboard`（1），共 19 个用例。
- 文档与记忆：`docs/ARCHITECTURE_REVIEW.md` 追加复查记录并关闭 AR-20261224-1/2；同步 `ARCHITECTURE.md`、`API.md`、`DATABASE.md`、`DECISIONS.md`（新增 D011）、`ROADMAP.md`、`README.md` 与 `project-memory/` 四件套。
- 提交历史（本轮）：`bca5291`（代码与测试）→ 本 memory/文档同步提交（见 `git log -1`）；上一轮 v0.6 为 `29430cc → e473e3a → e744448 → e9d6632 → 1561771`。

### v0.6 已完成（背景，保留备查）

- 目录迁移：`fundmon/` → `backend/`（入口 `python -m backend`）；`fundmon/web/index.html` → `frontend/index.html`。旧 `fundmon/` 与 `backend/web/` 目录已不存在。
- 同步修改：`scripts/daily.bat`、`scripts/start_dashboard.bat`、`tests/test_core.py` import、`pyproject.toml`、`README.md`。
- 删除 `docs/DESIGN.md`，拆分为 `PRODUCT / ARCHITECTURE / DATABASE / API / DECISIONS / ROADMAP` 六份，并新增 `ARCHITECTURE_REVIEW.md`；写入根目录 `AGENTS.md`；建立 `project-memory/` 四件套；完成首次基线架构审查（2 项 P1、3 项 P2）。

## 4. 已验证（2026-12-24 全部通过）

- v0.13.0：`python -m unittest discover -s tests -q`：71 个用例全部通过（离线，约 9 秒）；`node --check frontend/app.js`、`compileall` 通过；真实只读 + 无头 Chrome 实测 `#/fund/018957` 实时与离线详情渲染（6 KPI / 6 规则 / 2 触发 / 6 基本信息 / SVG 走势）、从持仓与策略进入及返回、跳总览选中同一基金、移动端无横向溢出，`consoleErrors: 0`、`markupIntegrity PASS`；`reports/dashboard.html` 已重新生成。
- v0.12.0：`python -m unittest discover -s tests -q`：69 个用例全部通过（离线，约 9 秒）；`compileall`、`node --check frontend/app.js` 通过；真实只读渲染约 258KB，3 年回溯累计 +33.91%、年化 +10.24%、波动 10.30%、最大回撤 −15.81%、夏普 0.85；体检 94 分；数据状态 `overall=ok`；33 只策略均含 `what_if`；无头 Chrome 分析页切页/周期/悬停正常，`consoleErrors: 0`、`markupIntegrity PASS`；临时目录恢复演练通过，真实库未写入/未恢复。
- v0.11.0：`python -m unittest discover -s tests -q`：51 个用例全部通过（离线，约 6 秒）；`python -m compileall -q backend tests` 通过；前端脚本 `node --check` 通过；只读 `load_config()` + `build_strategies` 返回 33 只策略（`sell 3 / dca 4 / review 10 / pause 6 / hold 10 / buy 0`），3 只触发超上限减仓，自定义触发等待状态正常；真实库与真实策略配置未被写入。
- v0.10：`python -m unittest discover -s tests -q`：37 个用例全部通过（离线，约 25 秒）；真实库只读验证 12-23 四笔自动确认、12-24 两笔在途；隔离副本 + `shot.py` 无头浏览器五页切换、徽标、费率表单、自动确认展示与移动端无横向溢出，`consoleErrors: 0`。
- v0.9：33 个用例全部通过（离线，约 6 秒）；只读 `build_dashboard_data` 返回 33 只策略（`sell 2 / dca 5 / review 10 / pause 11 / hold 5`）；临时副本 + `shot.py` 无头浏览器 `consoleErrors: 0`、无横向溢出、33 张策略卡片与 2 个测试定投计划渲染正常；截图布局检查通过；真实库与真实策略配置未被写入，临时目录已清理、服务已停止。
- v0.8（上一轮）：23 个用例全部通过；临时隔离库 + `shot.py` 完成买入确认 120 元/100 份、在途加仓、在途确认、分红、红利再投与逐笔撤销全流程，`consoleErrors: 0`；离线快照隐藏写入口；真实库 `data/fundmon.db` 未写入测试流水。

> 踩坑：
> 1. 迁移时旧 `__pycache__` 与旧 `python -m fundmon serve` 进程曾导致接口报旧字段缺失；本轮又发现**上一轮遗留的旧 `python -m backend serve`（PID 19904）仍占着 8765**，因 Windows `SO_REUSEADDR` 新旧进程可同时绑定，请求被旧进程接走（首页是新代码的静态文件，但 `/api/overview` 不含 `transactions`、`/api/transactions` 404）。以后启动看板验证前先查 `Get-CimInstance Win32_Process -Filter "Name='python.exe'"` 与 `Get-NetTCPConnection -LocalPort 8765`，先清理旧服务；验证结束确认端口空闲。
> 2. `shot.py` CLI 的 `--eval` 测试脚本在远端 URL 下最多等待约 10 秒；多步端到端脚本拆成两个 eval 文件、或单次控制在 3–4 秒内。`Start-Process` 子进程在部分工具调用间隔可能被回收，验证时把“启动服务 → 跑 shot → finally 停止服务”放在同一条 PowerShell 命令里最稳。
> 3. 账本预校验候选流水 id 必须用 `max(现有 id)+1`，不能用 0，否则同日会排到已有流水前面；卖出容差用 1e-6 防止 `100.0001 > 100` 被当作全卖。

## 5. 下一步建议（按优先级）

1. **刷新看板试用 v0.13.0 基金详情页**：实时服务 `render_dashboard` 每次请求读 `frontend/`，通常强刷即可看到；若 `#/fund/<code>` 未生效再重启看板。离线快照 `reports/dashboard.html` 已重新生成，可直接双击。点击持仓行/基金名、策略卡名称、交易流水或定投计划基金名进入详情；后续可按用户反馈补经理/规模/前十大重仓等外部元数据（需要新数据源，不在 v0.13 范围）。
2. **定投计划与逐只策略**：在实时看板「定投计划」填写纳指/标普等限购基金每日最大额度；策略预算/触发位按用户实际月投入（约 500–1000 元）微调前先与用户确认。
3. **下一里程碑 v0.14 历史信号回测**：重放 `run_rules` 对比普通定投基线（覆盖 `grid` / `active_review` 及自定义触发），自建指数 PE 历史分位；v0.15 加仓预算分配器。
4. **P2 技术债**：AR-20261224-3 补齐 config/db/notify/fetch 异常/CLI 离线测试。
5. **向用户确认（不要擅自改配置）**：
   - `category_targets` 是否调整（现在只做提示/再平衡参考，不再冻结单只策略）；
   - 在途持仓确认份额（用户可用「在途确认」录入）；
   - 公开仓库是否改 private；
   - 逐只策略预算/触发位是否按实际使用调整。
6. 之后按 `ROADMAP.md`：v0.14 回测与自建分位 → v0.15 预算分配器/报表与分析增强。

## 6. 关键路径与运行方式

```powershell
Set-Location E:\fund_platform
python -m unittest discover -s tests -v
python -m backend status
python -m backend update      # 抓净值 + 估值，约 40 秒，需外网
python -m backend check
python -m backend report
python -m backend dashboard
python -m backend serve       # http://127.0.0.1:8765/
```

- 真实持仓：`E:\fund_platform\config\funds.yaml`（已忽略，绝不提交）、真实逐只策略/画像/触发位/预算：`config\strategy.yaml`（已忽略，绝不提交）；模板 `config/funds.example.yaml`、`config/strategy.example.yaml`。
- 本地数据：`data/fundmon.db`（含 `txn / dca_plan / dca_exec`）；日志：`logs/`；日报/看板：`reports/`（均忽略）。
- 计划任务：`FundSentinel` 每天 21:20 → `E:\fund_platform\scripts\daily.bat` → `python -m backend daily`。
- 桌面快捷方式：`基金哨兵看板.lnk` → `scripts/start_dashboard.bat` → `python -m backend serve`。
- GitHub：`https://github.com/An-meng01/fund-sentinel`（public，main）。`gh` CLI 不可用，`git push` 可直接用 Windows 凭据。

## 7. 环境与踩坑记录（Windows）

- 当前环境为本地 Windows，Shell 用 **PowerShell**（Bash 工具不可用）。PowerShell 里避免多行 `python -c "..."`（会触发 ScriptBlock 错误），用 here-string 写临时 `.py` 再执行。
- `.bat` 中注释只用 ASCII；设置 `set PYTHONUTF8=1` / `PYTHONIOENCODING=utf-8`；`register_task.ps1` 需要 UTF-8 BOM（Windows PowerShell 5.1）。
- 无头校验脚本：`C:\Users\zengyue\AppData\Local\Doubao\User Data\Profile 2\.doubao\agent_mode\workspace\.skills\html\scripts\shot.py`，CLI 用法 `python shot.py <src> [out.png] --eval "<js>"`（或 `--eval-file <file>`）；本机 `python playwright` 未安装，只能走 CLI 模式；可传 URL 或本地 HTML。
- 实时验证必须用临时隔离 root：`python -m backend --root <临时目录> serve --no-open --port 8765`，临时目录需含 `config/settings.yaml`（database 指向临时 `data/test.db`）、`funds.yaml`、`rules.yaml`（含 `strategy.yaml` 如需要）；可复制真实库副本到临时目录做只读预览，或 `tests.test_core.make_env` 生成再 seed `upsert_nav` / `upsert_index_eva`；绝不对真实 root 发 POST/DELETE/PATCH 交易、定投或锚点重设。验证前清理旧 8765 进程，验证后停止服务并确认端口空闲。
- 本地 `docker` CLI 存在但 daemon 不可用（npipe 不存在），项目运行时也不需要它。
- 修改组合宇宙（增删持仓）后重算当日信号：旧 `signal`/`rule_state` 会使冷却期阻止新结论，需按 `DATABASE.md` 第 6 节清理后重跑 `check`（注意影响范围）。
- 隐私红线：`config/funds.yaml`、`config/strategy.yaml`、`data/*.db`、`logs/`、`reports/` 绝不提交；`docs/` 与 `project-memory/` 里不写个人金额/份额/预算；提交前必看 `git status`。
- 每个改进完成后提交并推送（用户明确要求）；commit message 用中文 `feat/test/docs/fix/refactor` 前缀。

## 8. 与用户的沟通约定

- 用户是武汉大学计算机学院学生，希望从基础学投资、规则透明；涉及投资建议要区分事实/推测，不保证收益。
- 用户强调：没有明确指令不要创建/写入文件；本轮是用户明确要求建立该架构，所以已落盘。
- 用户要求“每过一次改进就要提交仓库”。
- 不连接支付宝/天天基金账户，不自动交易；本项目只读公开数据，所有买卖由用户手动操作并自行在前端「今日操作」录入，系统不自动抓净值或自动改 `funds.yaml`。
- 隐私红线：`config/funds.yaml`、`data/*.db`（含 `txn` 交易流水）、`logs/`、`reports/` 绝不提交或写入文档/记忆。
- 回答用中文，重要数字注明数据日期与来源；需要用户拍板的事项先问清楚再改配置。

## v0.10.1 交接补充（2026-12-24，技术审计修复）

- 已完成并测试：隐私模板替换、网格幽灵卖出、策略重复买、DCA 事务/幂等键、手动确认 pending、移除持仓重放、旧 `drawdown_buy` 归档与展示过滤、账本变化 `superseded` 重建、状态/配置校验、规则冲突（仓位上限/止盈优先/估值冷却键/主动基金合并）、解析器/雷达/Web/转义/版本/WAL。
- 测试：`python -m unittest discover -s tests -q` → 48 OK；`python -m compileall -q backend tests` 通过；前端 `node --check` 通过；真实配置 `load_config()` 通过且示例配置与真实持仓零重叠。
- 未做（不要误以为已解决）：建议/执行/成交三态、结构化信号全量重算、完整规则仲裁层、前端拆分、`state_version`、旧 Git 历史清理由用户决定。
- 本地真实库未在本次测试中写入；下次启动应用时 `_migrate()` 会幂等为 `txn` 补 `source/source_ref` 列与索引、归档 `drawdown_buy` 信号/清理其状态、记录 `schema_migrations`。建议先备份 `data/fundmon.db`。
