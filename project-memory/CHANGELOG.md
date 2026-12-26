# 开发变更记录（CHANGELOG）

> 格式参考 Keep a Changelog；按版本倒序记录。提交哈希以 `git log` 为准。
> 更新日期：2026-12-26

## [Unreleased] — 2026-12-26 — 018957 中航机遇领航混合C 行业研究补齐与策略二次修订

### Changed

- 真实 `config/strategy.yaml` 的 018957 条目先落地自拟方案（本地忽略，不入库）：不自动买入、三档卖出（250 日低点反弹 30% 卖 50%；反弹 50% 再卖剩余 50%；重新站上 MA60 后连续 5 日跌破清余仓）；随后按用户要求补齐行业研究并二次修订。
- **行业研究后二次修订（2026-12-26）**：写明 2026-2027 光模块需求/订单强、但市场已定价 2027-2028 年 Capex 增速回落与 2027H2 供给缓解风险；基金 Q3 单季亏损与规模缩水、经理/公司依赖及高集中度需折价。删除原 `budget_yuan` 与“Q4 后手动加两档买入（合计 250 元）”计划，`buy_rule` 改为不补仓、同时满足主题仓位回到约 8% 以下 + 季报验证 + 站上 MA120 站稳 5 日才重新评估，不预留预算、不配自动买入；保留三档卖出；补充 `indicators / evidence / invalidation / review_triggers`（2027H2 1.6T 价格、毛利率、经营现金流/净利润、Capex 指引与 2027Q1 验证窗口）。
- 两次写入前均已备份（首次 `backups/fund-sentinel-20261226-135001.zip`，二次修订前 `backups/fund-sentinel-20261226-140307.zip`）；`lint` error 0 / warn 97（018957 无告警）；`dossier 018957` 重生成；只读回放当前动作 `hold / 按计划等待触发 / 0 元`；看板 `/api/overview` 读取新配置；按首次新规则回放补记 1 条 018957 历史事件（2026-10-09，ma_below MA60，事件总数 48→49），无当日动作。

## [0.14.2] — 2026-12-26 — 触发事件回补与实时评估动态取足预热窗口

### Fixed

- **`strategy.py` 触发取数窗口**：新增 `_required_trigger_bars(triggers)`、`_trigger_eval_limit`、`_event_backfill_limit`；实时评估与 `sync_trigger_events` 按基金全部触发条件计算所需条数（均线 `ma + days + 1`、区间 `lookback + 1`，至少 260 条），历史回补再加 `lookback_days`（按交易日保守多取）与 5 条缓冲。
- **修复的真实缺陷**：原固定只取 260 条净值，`ma_below ma=250 days=5` 回补时 MA250 只有最后约 11 个交易日可计算，会把窗口边界误记为触发日（按 12-24 数据误报 2026-12-16，按 12-25 数据误报 2026-12-17，且随新交易日继续漂移）；全量历史真正触发日是 2026-10-14（净值 3.7233、MA250=4.0844）。修复后 018957 中航机遇领航混合C 该条件取 351 条，90 天内只识别 2026-10-14。同时修复 `ma=250, days>11` 合法配置实时评估永远停在“确认中”（如 `days=60`）的问题。
- **测试稳定性**：`tests/test_core.py` 的 DCA 用例调用 `portfolio_snapshot` 时冻结账本日期为 2026-12-25，避免随真实日期推进把 12-25 流水自动确认导致断言漂移（既有测试缺陷，非产品逻辑变更）。

### Added

- **回归测试**：`tests/test_v014.py` 新增 2 例（`ma=250, days=5` 回补使用完整预热窗口且不产生 12 月伪事件；`ma=250, days=60` 实时评估动态扩展窗口并触发），离线测试 106 → 108 例通过。

### Changed

- `backend/__init__.py` 版本 `0.14.1 → 0.14.2`；同步 `docs/{API,ARCHITECTURE,DATABASE,DECISIONS(D026),PRODUCT,ROADMAP}`、`README.md` 与四件套。真实 `config/strategy.yaml` 与真实数据库未写入（只读验证）。

### Verified

- `python -m compileall -q backend tests` 通过；`python -m unittest discover -s tests -q`：108 例通过；真实库只读回放 018957 中航机遇领航混合C 新试点 3 条卖出触发：当前动作 `hold / 按计划等待触发 / 0 元`，回补窗口 351 条，90 天内只产生 2026-10-14 一条历史事件。

## [0.14.1] — 2026-12-25 — 试点评审修补：dossier 有效持仓与口径说明 + lint L12 预算校验

### Fixed

- **`dossier.py` 持仓口径统一**：证据包第 1 节份额/成本/在途改为取叠加账本流水后的有效持仓（与市值/浮亏/收益率同源），修复同一行出现 `市值 − 成本 ≠ 浮亏` 的自相矛盾；未配置 `budget_yuan` 时不再展示易误读的“已占用 = 市值”。
- **dossier 口径说明**：第 5 节新增“预算口径”（`budget_yuan` 是总成本预算，不是新增资金；只想新增 N 元设为“当前有效成本 + N”；卖出会释放预算）与“执行口径”（`label/buy_rule/review_triggers` 不参与执行，系统没有人工闸门字段，人工确认前不要配置对应触发）；研究者待填问题同步增加人工闸门一问。

### Added

- **`lint.py` L12（CLI 传 DB）**：`lint_strategies(cfg, today=None, db=None)`；按叠加流水后的有效持仓成本计算剩余预算，`budget_yuan ≤ 当前有效持仓成本` 报 error（全部买入触发被预算拦截，并提示应设为“成本 + 买入合计”或删除预算），剩余预算 < 买入触发合计报 warn（部分触发被截断）；不传 DB 时退回 `funds.yaml` 原始成本，向后兼容。
- **测试**：`tests/test_v014.py` 新增 2 例（L12 有效成本/截断告警、dossier 有效持仓与口径文案回归），离线测试 104 → 106 例通过。

### Changed

- `backend/__init__.py` 版本 `0.14.0 → 0.14.1`；`config/strategy.example.yaml` 预算注释改为“总持仓成本预算”；同步 `docs/{API,ARCHITECTURE,PRODUCT,ROADMAP,DECISIONS(D025)}`、`README.md` 与四件套。
- 真实配置未改；33 份证据包已重新生成（`reports/` 已忽略）；真实配置 `python -m backend lint` 仍为 error 0 / warn 101；018957 中航机遇领航混合C 试点方案中的 `budget_yuan: 200` 现已可被 L12 拦截。

### Verified

- `python -m unittest discover -s tests -q`：106 例通过；`python -m backend lint`：error 0 / warn 101；`python -m backend dossier --all` 成功；018957 证据包显示有效份额/成本一致（本地查看，不写入仓库）且含预算/执行口径说明。

## [0.14.0] — 2026-12-25 — 策略研究基础设施：触发词表扩展 + 证据/失效/复核字段 + lint + dossier

### Added

- **触发词表扩展**：`ma_below`（连续 `days` 日收于 MA`ma` 下方）、`drawdown_below`（自近 `lookback` 日高点回撤 ≥ `pct`）、`rebound_above`（自近 `lookback` 日低点反弹 ≥ `pct`）；`lookback` 10–250、`pct` (0, 0.5]；首次达标记一次，之后状态“已…（不追）”，回到阈值内再达标记新事件；区间条件至少 20 条净值。`_trigger_key` 纳入 `lookback/pct`；`_evaluate_trigger` 输出 `lookback/pct/extreme_nav/metric_pct`；`plan_text` 与前端策略卡/详情触发卡同步。
- **事件表迁移**：`strategy_trigger_event` 新增 `lookback INTEGER / pct REAL`，`_migrate` 幂等补列并记录 `schema_migrations` 版本 4；`insert_trigger_events` 16 列；`_event_out` 输出新字段。
- **策略研究字段**：`strategy.yaml` 每只基金可选 `rule_family / evidence / invalidation / review_triggers / as_of`；`_validate_strategy` 校验；`build_strategies` 透传到 `strategies[]`；前端“完整规则”折叠区展示；`config/strategy.example.yaml` 补说明与示例。
- **`backend/lint.py` + `python -m backend lint [--json]`**：L01 孤儿配置、L02 重复触发（error）、L03 缺规则族、L04 缺证据、L05 缺失效条件、L06 买入触发合计超预算、L07 非网格角色配网格、L08 观察仓配买入、L09 条件 >6、L10 证据过期、L11 同质化（≥80% 同 kind）；无问题 L00。
- **`backend/dossier.py` + `python -m backend dossier <code> [--all] [--out DIR] [--stdout]`**：只读证据包（持仓/组合背景/净值统计与回撤峰谷/波动/MA/估值快照/相关性 top5/策略原文/触发状态与事件/规则族候选/支持词表/数据缺口/研究者待填模板）→ `reports/dossiers/<code>-<名称>.md`。
- **CLI/版本**：`__version__ = 0.14.0`；`serve`/`dashboard` 输出新字段；`tests/test_v014.py` 新增 21 例（触发语义/校验/迁移/lint/dossier/CLI）。

### Verified

- `python -m unittest discover -s tests -q`：104 例通过；`node --check frontend/app.js`、`compileall` 通过。
- 真实库：`python -m backend dossier --all` 生成 33 份证据包；`python -m backend lint` 输出 error 0 / warn 101（其中 L11：16/19 只配置触发的基金都用 `nav_above`）；`python -m backend dashboard` 成功；8765 看板重启后 `/api/overview` 返回新字段（`rule_family/evidence/invalidation/review_triggers/as_of`、`triggers[].lookback/pct/extreme_nav/metric_pct`）。

## [Unreleased] — 2026-12-25 — 策略触发事件落库与历史回补（修补漏看买点）

### Added

- **`strategy_trigger_event` 表**（`db.py` SCHEMA + `schema_migrations` 版本 3）：记录自定义触发条件每次触发事实，唯一约束 `(code, trigger_key, triggered_date)` 幂等去重；字段含 `trigger_idx/side/kind/label/ma/days/triggered_date/nav/threshold_nav/raw_amount_yuan/ratio/created_at`。
- **事件识别与回补**：`strategy.py` 新增 `STRATEGY_EVENT_BACKFILL_DAYS=90`、`_trigger_key / _nav_bars / _trigger_events_in_series / sync_trigger_events / _event_out`；扫描最近 260 条净值，按与 `_evaluate_trigger` 相同语义识别最近 90 个自然日内所有历史触发日（`ma_above` 连续第 N 日、`nav_above/nav_below` 穿越日）并幂等写入。`run_update / run_check / run_report / write_dashboard_static` 与 `GET /api/overview` 均调用；`run_task` 与 `run_daily` 日志/提示带新增事件数。`backup.py` manifest 统计新增该表计数。
- **策略与详情展示**：`build_strategies` 仍纯读取；每个 `triggers[]` 附加 `trigger_key / events / event_count / last_event / last_triggered_date / last_triggered_today`，每个策略附加 `trigger_events`（最近 10 条）与 `trigger_event_count`。只有触发日等于最新净值日才保留当日 `action_kind=buy/sell`；更早事件只显示为“历史触发（已过当时买点，不追）”。前端策略卡新增 `trigger-event-hint`、详情触发卡新增 `fd-trigger-event`、详情右栏“计划、信号与记录”新增“策略触发记录（最近 5 条）”；样式补 `.trigger-event-hint(.history/.current)` 与 `.fd-trigger-event`。
- **文档**：`docs/DATABASE.md` 新增 §3.8 与迁移版本 3；`docs/API.md` 新增字段与 `GET /api/overview` 幂等回补说明；`docs/ARCHITECTURE.md`、`docs/PRODUCT.md`、`docs/DECISIONS.md` D023 同步（D023 含飞书推送规划：事件通知字段、只推当日确认事件、历史回补不推买入、失败重试、计划任务 StartWhenAvailable）。

### Verified

- 新增 `tests/test_trigger_events.py` 7 例：漏看后回补并标记历史、最新日触发保留买入动作、幂等与第二次站稳周期新增、回看窗口过滤、`run_check` 联动、静态价位上下穿越、数据库去重；`node --check frontend/app.js`、`compileall`、`unittest discover` 共 83 例通过。

## [Unreleased] — 2026-12-25 — 前端体验优化（网格买卖时机 / 类型与操作筛选 / 返回定位）

### Changed

- **统一基金类型**：`backend/config.py` 新增 `fund_type_info(name, category)`（`bond` 债基 / `index` 指数基金（含 `index_enhanced` 子类型“指数增强”） / `active` 主动基金 / `gold` 黄金与商品），按大类与名称判断，不把仅配置 `tracked_index` 代理估值的主动基金误判为指数基金；`dashboard.py` 的 `positions[]` 与 `strategy.py` 的 `strategies[]` 同步输出 `fund_type / fund_type_label / fund_subtype_label`。
- **网格买卖时机上移**：`strategy.py` 为每个网格档位输出 `sell_nav = sell_trigger_nav(anchor, step, level)`，并输出未卖出的已触发档位 `grid_open_levels`；详情页顶部「什么时候买 / 什么时候卖」新增网格档位卡片（第 N 档：净值回落到买入线 → 买入金额；买入后反弹一格至卖出线 → 卖出同档金额；当前净值、较现价幅度与状态），同时有自定义触发时分为“策略触发 / 网格档位”两组；策略卡同步展示网格买入档位与对应卖出参考线，移除详情页末尾重复的网格值区块。
- **筛选增强**：策略页新增基金类型筛选（全部/债基/指数基金/主动基金/黄金商品）与操作筛选（全部/适合买入/适合卖出/可定投/等待持有/复核清理/网格）二维组合；持仓页新增基金类型筛选与类型标签（大类列下方）；后端字段为唯一数据来源，筛选按钮同步 `aria-pressed`。
- **返回定位**：详情页返回来源页时恢复滚动位置与筛选状态（`state.pageScroll` + `sessionStorage` 保存来源页/滚动位置/基金代码）；从应用内进入时返回链接优先 `history.back()`，浏览器返回/直接刷新详情后再返回同样恢复；`history.scrollRestoration='manual'` 避免浏览器抢滚动。
- **展示细节修复**：未登记定投计划（`action_kind=dca` 且 `amount_yuan=0`）时，what-if 不再显示无意义的“1.08% → 1.08%”，改为提示“估值倍数需登记定投计划后生效，当前不会产生在途或自动扣款”；013304 类网格基金对应策略理由同步改为“（登记定投计划后生效）”；详情页标签/基本信息显示基金类型。

### Verified

- `node --check frontend/app.js`、`python -m compileall -q backend tests`、`python -m unittest discover -s tests -q`：76 例通过（新增基金类型分类与 `sell_nav/grid_open_levels` 断言）。
- 真实库只读：33 只基金类型分布 `index 14（含指数增强 1） / active 11 / bond 6 / gold 2`；006241 仍判为主动基金；5 只网格基金 `sell_nav` 正确（013304 三档卖出线 0.8438 / 0.7594 / 0.6750）。
- Chrome DevTools 交互验证：策略筛选（指数 14、主动+买入 1 只 024203、主动+卖出 1 只 019075、网格 5）、类型/操作二维空态、详情返回滚动恢复（策略 900px、持仓 700px）与筛选保留、刷新详情后返回策略恢复 650px、013304 网格 3 卡片、013309 自定义 3 + 网格 3、持仓类型筛选 6/2/14；390px 移动端三页无横向溢出；0 控制台错误。
- 静态快照 `reports/dashboard.html` 重生成；本地 8765 看板重启为单一服务进程并验证 `/api/overview` 新字段生效。

## [Unreleased] — 2026-12-25 — 本地目标配置确认

### Changed（本地 ignored 配置，不入库）

- 用户确认总账户目标配置：`bond 0.4921 / a_core 0.1829 / a_satellite 0.0677 / overseas 0.1896 / gold 0.0677`（含 1 万元债基安全垫；具体个人金额不入库）。
- `config/funds.yaml` 更新 `category_targets` 与 `category_labels`（宽基与价值/行业主题），并将 `023918`、`022720` 从行业主题移入 `a_core`。
- 验证：目标合计 1.0；真实快照债券 49.39%、宽基与价值 12.74%、行业主题 17.21%、海外 17.10%、黄金 3.56%；`reports/dashboard.html` 已重生成；实时 `/api/overview` 已反映新目标。14 只行业主题基金逐只清理名单、安全垫具体债基归属仍待用户确认。

## [v0.13.2] — 2026-12-24 — 仓位上限只提醒 + 显式预算口径 + 网格不再被上限阻断

### Changed

- **所有角色统一取消超上限自动减仓**：`backend/strategy.py` 删除 `core_value / grid / gold` 的自动“超上限减仓”分支；买入金额不再被 `max_weight` 截断，空间不足也不再转 `hold`。`max_weight` 只生成独立 `position_alert`（当前合并仓位、上限、超出权重与参考金额），不覆盖主结论、不阻断本基金自身买卖计划。
- **预算口径简化**：只有显式 `budget_yuan` 才按持仓成本占用（`budget_basis="cost"`）；未配置时 `strategy_budget_yuan=None`、`budget_used_yuan=None`、`budget_remaining_yuan=None`、`budget_basis="none"`、`trigger_budget=inf`。`what_if` 支持预算字段为 `None`。
- **网格规则同步**：`backend/rules.py` 的 `rule_grid` 删除 `max_weight`/全局 `position_cap` 的拦截与金额削减，只保留估值与止盈冲突约束；`position_cap` 规则继续独立提醒。`rule_active_review` 超上限动作码改为 `active_cap_alert`，文案明确“不等于减仓指令”。
- **展示与文案**：`backend/presenters.py` 新增 `active_cap_alert` 标签（保留旧 `active_trim` 兼容历史信号）；前端预算不足提示改为“当前策略预算不足”；日报口径改为“仓位上限仅独立提醒，不阻断本基金自身计划”。
- **引擎顺序**：`core_value`/无网格分支先执行自定义触发，再考虑默认估值定投；`active` 保持“自定义买卖 → 深回撤复核 → 等待/季审”。
- **测试**：`tests/test_v012.py` 调整/新增用例：所有角色不再自动超限减仓、无 `budget_yuan` 时超额主动基金仍可买入且不被截断、`rule_grid` 超限仍买完整档位、`position_cap` 独立提醒；总 75 例通过。
- **文档与版本**：`0.13.1 → 0.13.2`；同步 API、ARCHITECTURE、PRODUCT、DATABASE、README、DECISIONS D022、ROADMAP 与项目记忆。

### Verified

- `python -m unittest discover -s tests -q`：75 例全部通过；`node --check frontend/app.js`、`python -m compileall -q backend tests` 通过。
- 真实配置只读 `build_strategies`：33 只策略全部成功；动作分布 `sell 2 / dca 4 / review 3 / pause 6 / hold 18`；`budget_basis` 为 `none:32 / cost:1`；018957 主结论“按计划等待触发”，买入 100 元触发 `budget_blocked=False`，收盘价 3.78% 超 2.60% 仅输出 `position_alert`，未自动减仓。
- `reports/dashboard.html` 已重生成（约 705KB）；本地 8765 服务已重启并验证 `/api/overview` 200、5 条 `position_alert`、`budget_basis` 口径生效。

## [v0.13.1] — 2026-12-24 — 单只基金投资规划 + 仓位提醒 + 均线/触发价图

### Changed

- **逐只计划优先**：`backend/strategy.py` 中 `active` 角色不再因同基金合并仓位超过 `max_weight` 直接输出“超上限减仓”；改为先判断自身买卖触发/自定义计划，超限时输出独立 `position_alert`（当前合并仓位、上限、超出权重与约减仓金额）并保留 `hold / 按计划等待触发` 主结论。`core_value / grid / gold` 原超上限减仓逻辑不变；`rules.rule_grid` 的 `position_cap` 信号仍独立提示。
- **可执行触发文案**：每条 trigger 新增 `plan_text`（如“净值涨到 2.5900（还需上涨 11.19%） → 卖出约 200.00 元”“连续5日站上MA60（当前 3.0005，还需上涨 28.81%） → 计划买入 150.00 元（当前仓位/预算不足，暂不可执行）”）；等待理由与详情页触发列表直接复用，权重文案由 `.0%` 改为 `.2%`。
- **详情页重排为“单只基金投资规划”**：仓位提醒 → 当前判断 → “什么时候买 / 什么时候卖”（目标净值/均线、较现价幅度、计划金额、预算说明）→ 买入/加仓、止盈/减仓、退出规则 → 观察指标、持仓逻辑、画像 → 估值口径、网格、锚点；策略列表卡新增超限提醒。
- **走势图叠加均线**：`frontend/app.js` 详情页 SVG 增加 MA20（金）与 MA60（紫）、买卖触发价虚线（红卖/绿买）及图例（当前 MA 值、现价距均线幅度、触发价与计划金额）；实时取 `/api/nav?days=320` 计算均线后截最近 250 日，离线快照用 `nav_series` 同步；`/api/nav` 无改动。
- **本地策略文案**：`config/strategy.yaml` 的 018957 保留原数值（`max_weight=2.6%`、2.59 卖 200 元、站稳 MA60 5 日买 150 元等），文案改为“AI光模块主动：反弹分批兑现，回撤控节奏”的单只计划（配置 ignored，不入库）。
- **测试与文档**：`tests/test_v012.py` 补充超上限主动基金按计划等待与 `position_alert/plan_text` 用例，`tests/test_v013.py` 补充新详情页标记与 `plan_text` 断言，总 71 → 72 例；D021、README、PRODUCT、ARCHITECTURE、API、ROADMAP 与四件套同步；版本 `0.13.0 → 0.13.1`。

### Verified

- `python -m unittest discover -s tests -q`：72 例全部通过；`node --check frontend/app.js`、`python -m compileall -q backend tests` 通过。
- 真实 018957（2026-12-23 净值 2.3294）：主结论“按计划等待触发”，仓位提醒 3.78% > 2.60%（超出 1.18%，约 364.85 元）；计划 2.5900（+11.19%）卖约 200 元；MA60 3.0005（+28.81%）对应的买入 150 元标明当前仓位/预算不足暂不可执行；详情页 MA20=2.5923、MA60=3.0005 与 2 条触发线均渲染。
- 无头 Chrome 验证实时/离线 `#/fund/018957`、策略列表 33 行与 5 条仓位提醒，移动端无横向溢出，`consoleErrors: 0`；已重启本地 8765 看板服务使后端改动生效（PID 6364）；`reports/dashboard.html` 已重新生成。

## [v0.13.0] — 2026-12-24 — 基金详情页（基本信息 + 完整策略 + 近一年净值走势）

### Added

- **基金详情子路由 `#/fund/<code>`**：独立页面 `#fundDetailPage`（不占顶部一级标签）；记录进入前页面 `fundReturn` 用于返回来源页，直接打开默认回持仓，顶部标签保持来源页高亮；非法/不存在基金代码显示空态与返回按钮。
- **点击入口**：持仓表整行（`tr[data-fund-code]` 委托点击）与基金名链接、策略卡基金名链接、交易流水与定投计划基金名链接；原生 `href="#/fund/<code>"` 支持键盘与新标签打开。
- **详情聚合内容**：头部名称/代码/大类/平台/角色/跟踪指数标签与当前动作、金额、策略名；6 项 KPI（最新净值与日期、日涨跌、持仓市值与成本、持仓盈亏与收益率、当前仓位与策略上限、在途金额与份额）；完整投资策略（当前理由、what-if、基金画像、持仓/行业逻辑、观察指标、买入/加仓、止盈/减仓、退出规则、关联指数估值或口径说明、自定义触发条件表、网格档位、锚点与复核）；近 250 个交易日净值 SVG 与区间统计（区间涨跌/最高/最低/距高点）；基本信息、持仓与预算明细、定投计划/当前信号/最近交易。
- **跳转与返回**：详情页「在总览查看完整走势」设置总览基金下拉、加载 250 日净值并跳 `#/overview`；正文「返回」回到来源页。
- **测试**：新增 `tests/test_v013.py` 2 例（详情页壳/入口/处理函数标记；详情所需 boot 字段与自定义触发状态），总用例 69 → 71。

### Changed

- **策略渲染复用**：从 `renderStrategies` 抽出 `strategyRuleRows / strategyWhatIfHtml / strategyTriggerHtml / strategyLevelsHtml / strategyAnchorHtml`，策略列表与详情页共用同一口径；`renderStrategies` 行为保持不变。
- **版本与路线图**：`backend/__init__.py` `0.12.0 → 0.13.0`；`ROADMAP.md` 新增 v0.13.0 已完成，原 v0.13 回测/自建分位顺延为 v0.14、资金规划/报表增强顺延为 v0.15；`D020` 记录决策；同步 README、PRODUCT、ARCHITECTURE、API 与四件套。

### Verified

- `python -m unittest discover -s tests -q`：71 个用例全部通过（离线，约 9.2 秒）；`node --check frontend/app.js`、`python -m compileall -q backend tests` 通过。
- 真实数据只读 + 无头 Chrome：`#/fund/018957` 实时/离线渲染 6 KPI、6 条规则、2 条触发、6 项基本信息、4 项走势统计与 SVG；从持仓进入返回 `#/holdings`、从策略进入返回 `#/strategy`、跳总览后下拉选中同一基金且 canvas 就绪；移动端无横向溢出；`consoleErrors: 0`、`markupIntegrity PASS`。
- `reports/dashboard.html` 离线快照已重新生成并验证支持详情页与 SVG 走势；真实库未写入，未提交任何个人金额/持仓数据。

## [v0.12.0] — 2026-12-24 — 组合分析/体检 + 数据状态 + 备份恢复 + 策略 what-if + 前端源拆分与分析页

### Added

- **组合分析 `backend/analytics.py`**（纯标准库）：`xirr` 二分法（账本记录不足 30 天返回空并说明）；`build_analytics` 以当前持仓权重构建每日再平衡模拟曲线（剔除在途现金、净值覆盖率 ≥80% 起算、缺失日沿用前值、最多 120 点采样、至少 20 个交易日），输出 6m/1y/3y 的区间收益、年化、波动率、最大回撤（含峰谷日期）、夏普（无风险 1.5%）、卡玛；`build_account_summary`；`build_concentration`（top1/top5/HHI/有效持仓数/碎片仓；同基金 A/C 合并；平台分布；大类 vs 目标）；`build_health` 规则化四维体检（配置 30% / 风险 30% / 流动性 20% / 纪律与数据 20%，目标偏离只进 observations 不扣分不冻结）。
- **数据状态 `backend/status.py`**：`build_data_status` 纯只读汇总净值/估值新鲜度、最近任务、报告、待确认买入笔数、备份情况，输出 `overall（ok/warn/stale/empty）/items/issues`。
- **备份与恢复 `backend/backup.py`**：`create_backup` 生成 zip（`manifest.json` + SQLite 一致性快照 `data/fundmon.db` + `config/{funds,strategy,rules,settings}.yaml`；manifest 含格式/版本/时间/label、文件大小与 sha256、各表计数）；`inspect_backup` 校验路径穿越/符号链接/体积/清单外文件/校验和/`PRAGMA integrity_check`/必要表；`restore_backup` 恢复前自动创建 `pre-restore` 备份并通过临时文件 + `os.replace` 原子替换 DB/配置。CLI 新增 `backup [--out]`、`restore archive --yes`；Web 新增 `GET /api/backup`（仅实时模式，离线快照隐藏按钮）。
- **策略 what-if 与仓位上限**：`strategy.py` 买入金额受同基金合并 `max_weight` 剩余空间约束（显式 `max_weight` 或 active 启用；空间不足 1 元改为持有并保留条件），每只输出 `what_if`（`actionable / delta_pct / weight_before|after / group_weight_before|after / max_weight / cap_room_after / budget_remaining_before|after / will_exceed_cap`）；`rules.rule_grid` 逐只 `spec.max_weight` 优先于全局 `position_cap`，按剩余空间部分买入并说明“受同基金合并上限 X% 约束”，空间不足 1 元不加入 `open_levels`、不产生幽灵卖出。
- **前端分析页与源拆分**：`frontend/index.html` 拆出 `frontend/styles.css` 与 `frontend/app.js`，`dashboard.render_dashboard` 渲染时内联（离线快照仍是单文件）；顶部导航新增「分析」（`#/analysis`），跨页 `#dataStatusBar`；四张分析卡：组合体检（总分环+四维可展开依据）、收益与风险（账户摘要、6 指标、6m/1y/3y 切换、canvas 悬停提示）、集中度与配置观察、数据状态与备份；策略卡新增 `.strat-whatif` 展示执行后单只/合并权重、上限余量与预算剩余。
- **测试与文档**：新增 `tests/test_v012.py` 18 例（总 51 → 69）；`docs/DECISIONS.md` 新增 D019；同步 `README.md`、`docs/{PRODUCT,ARCHITECTURE,API,ROADMAP}.md` 与四件套。

### Changed

- **版本**：`backend/__init__.py` `0.11.0 → 0.12.0`；`dashboard.py` boot 注入 `data_status` 与 `analytics`。
- **路线图**：v0.12.0 完成；原计划的历史回测顺延 v0.13，资金规划顺延 v0.14，并补充分析增强项。
- **`.gitignore`**：新增 `backups/`、`data/*.db-wal`、`data/*.db-shm`。
- **借鉴 ZFundPilot 取舍**：借鉴 XIRR 二分、回撤/波动/集中度、四维体检、数据状态、备份校验恢复、what-if 可解释；不照搬 pandas/numpy 重依赖、AI 自动交易、伪基准、把短期收益当组合质量分。

### Verified

- `python -m unittest discover -s tests -q`：69 个用例全部通过（离线，约 9 秒）；`python -m compileall -q backend tests` 通过；`node --check frontend/app.js` 通过。
- 真实数据只读渲染约 258KB；3 年回溯累计 +33.91%、年化 +10.24%、波动 10.30%、最大回撤 −15.81%（2026-06-30→2026-11-25）、夏普 0.85、卡玛 0.65；6 个月 −12.18%；持仓收益率约 −9%；账本 1 天 XIRR 不计算并说明；top1 19.33%、top5 47.66%、有效持仓约 13.8、16 只碎片仓；识别 014086/014087 同基金 A/C；体检 94 分（配置 84 / 风险 96 / 流动性 100 / 纪律 100）；数据状态 `overall=ok`；33 只策略均有 `what_if`，卖出 3 条为同基金合并超上限减仓。
- 无头 Chrome（`shot.py` CLI CDP）实测分析页切页/周期/悬停正常，`consoleErrors: 0`、`markupIntegrity PASS`；离线快照隐藏写入口与备份按钮。
- 临时目录恢复演练、篡改/路径穿越/符号链接/格式错误/缺 DB 校验均通过；真实库未恢复，真实备份仅存本地 ignored `backups/`。

## [v0.11.0] — 2026-12-24 — 逐只策略 2.0

### Added

- **逐只策略字段**：`config/strategy.yaml` 的每只基金可配置 `strategy / profile / thesis / indicators / buy_rule / sell_rule / exit_rule / budget_yuan / max_weight / triggers`；`config.py` 扩展白名单与校验（`_ALLOWED_TRIGGER_FIELDS / _ALLOWED_MA`，买入 trigger 必填 `amount_yuan`，卖出 `amount_yuan` 与 `ratio` 二选一，`nav/ma/days/ratio` 合法性检查）。
- **自定义触发引擎**：`strategy.py` 新增 `_unit_series / _ma_at / _evaluate_trigger / _evaluate_triggers`，支持 `nav_below`（回踩买入/跌破卖出）、`nav_above`（站上确认/止盈）、`ma_above`（连续 N 日收盘不低于均线）；采用穿越/首次达标语义，静态价位只在穿越当天触发、均线只在刚好达标当天触发一次，之后显示“已站稳（不追）/已在区间（不重复）”；输出 `status / threshold_nav / distance_pct / amount_yuan / raw_amount_yuan / budget_limited / budget_blocked`。
- **预算与仓位上限**：每只基金输出 `strategy_budget_yuan / budget_used_yuan / budget_remaining_yuan / budget_basis`；配置 `budget_yuan` 按持仓成本占用，未配置时按 `max_weight × 总资产` 的当前市值口径；买入触发金额不超过剩余预算；同基金 A/C 合并超过 `max_weight` 时，主动/核心/网格/黄金分支统一给出“超上限减仓”（按超出市值，不清仓）。
- **策略卡与规则详情**：`frontend/index.html` 策略卡展示预算/已用/剩余、触发条件 chip（买/卖、参考位、金额、状态、预算限制），新增 `<details>` “查看完整规则与观察指标”（基金画像、持仓逻辑、观察指标、买入/加仓、止盈/减仓、退出规则）；卖出 chip 红色样式。
- **模板与测试**：`config/strategy.example.yaml` 同步新字段与 trigger 示例；新增 3 个离线测试（自定义 `nav_above` 触发/预算/大类超配不冻结、次日不重复、网格不被大类超配阻断、非法 trigger 校验），总用例 48 → 51。

### Changed

- **大类定位降级为风险提示**：`rules.rule_grid` 移除 `cat_over` 买入阻断，网格买入只受估值、仓位上限与止盈冲突约束；大类超配仅做再平衡提示与策略卡标记，不再清零单只基金预算。
- **分角色落地**：主动基金不网格，按“超上限减仓 → 自定义卖/买 → 深回撤复核 → 等待策略触发/季度复核”顺序；网格/核心/黄金保留慢网格，自定义卖出不覆盖网格卖出，自定义买入可覆盖持有/估值定投/暂停；观察仓支持回踩补至 1%；债券与限购 QDII 仍不设网格。
- **报告与版本**：`report.py` 策略表展示预算/已用/剩余并更新网格/自定义触发口径说明；版本号 `0.10.1 → 0.11.0`。
- **真实策略配置**：`config/strategy.yaml` 已按逐只画像/持仓逻辑/规模/限购信息与保留的网格配置重写（本地忽略，不入库；不记录个人金额/预算到仓库）。
- **文档**：同步 `docs/{PRODUCT,ARCHITECTURE,API,DECISIONS(D018),ROADMAP}.md`、`README.md` 与 `project-memory/` 四件套。

### Fixed

- **策略标签徽标歧义**：`renderTabBadges` 原先显示“有买卖/定投动作”的数量（买 0 + 卖 3 + 定投 4 = 7），容易被误读为只有 7 条策略；改为显示逐只策略总数（33），悬停提示“33 只基金均有逐只策略建议（其中 7 只有买卖/定投动作）”。策略页内容/筛选不变，仍为 33 张卡片。

### Verified

- `python -m unittest discover -s tests -q`：51 个用例全部通过（离线，约 6 秒）；`python -m compileall -q backend tests` 通过；前端内联脚本 `node --check` 通过。
- 真实 `load_config()` 与只读 `build_strategies`：33 只基金均成功生成，动作分布 `sell 3 / dca 4 / review 10 / pause 6 / hold 10 / buy 0`；3 只触发超上限减仓，自定义触发均处于等待/观察状态；真实库未写入。
- 临时离线看板快照 + 无头浏览器：`consoleErrors: 0`、`markupIntegrity PASS`，33 个策略卡规则详情与预算文案渲染正常；实时接口无头浏览器验证策略标签徽标已显示 33、策略页 33 张卡片。

## [v0.10.1] — 2026-12-24 — 技术审计修复

### Fixed

- **隐私**：`config/funds.example.yaml` 替换为 5 只虚构示例（900001–900005），与真实持仓代码零重叠；旧 Git 历史清理留待用户决定。
- **网格状态机**：`rule_grid` 仅在未被超配/估值 ≥80%/仓位上限拦截且实际发出买入后加入 `open_levels`，不再对未买档位发幽灵卖出；同日止盈触发优先于网格卖出；策略卡片读取 `last_zone/open_levels`，同一档不再每日重复喊买。
- **定投原子性**：`Database.transaction()` + `txn(source, source_ref)` 唯一索引；`apply_due_plans` 将写流水与 `dca_exec` 同事务提交，崩溃回滚后重跑只写一笔。
- **手动确认**：`_resolve_pending_buys` 维护每笔买入剩余在途，手动确认覆盖后原买入 `pending` 更新（全额确认 → False）。
- **历史与移除持仓**：未知代码流水以零期初重放；`drawdown_buy` 旧信号归档、旧状态清理；报告/看板/推送按已知规则过滤；账本/撤销后先将当日旧信号 `superseded` 再重算。
- **规则口径**：估值定投冷却键改为 `(指数, 基金)`；主动基金风险上限按 A/C 合并；消息文案不再声称自动修改定投计划；估值定投“本月”改为“本次参考”。
- **校验与加固**：`load_config` 增加类型/枚举/重复代码/未知字段校验；网格与止盈状态读取清洗夹紧；蛋卷股息率固定百分数量纲与跨年日期回退；东财多行/`equityReturn="--"` 容错；雷达缺失值输出 `—`；Web 限制 1MB/JSON Content-Type/Origin 校验/通用 500/非本机警告；KPI 副标题转义。
- **工程化**：SQLite WAL/busy_timeout/foreign_keys、`schema_migrations`、部分新表 CHECK/外键；`pyproject.toml` 动态读取 `backend.__version__`（0.10.1）；CLI `serve` 不再提前持有 DB 连接。

### Tests

- 新增 11 个审计回归用例（网格幽灵卖出、策略不重复买、DCA 回滚幂等、移除持仓、状态清洗、蛋卷跨年/股息率、东财多行/脏涨跌幅、雷达缺失、配置校验、旧信号归档、superseded）；离线测试 37 → 48 全部通过；前端 `node --check` 与 `compileall` 通过。
- 同步 `docs/{ARCHITECTURE,ARCHITECTURE_REVIEW,DECISIONS(D017),DATABASE,PRODUCT,API,ROADMAP}.md`、`README.md` 与 `project-memory/`；按要求删除临时审查文件 `TECHNICAL_AUDIT.md`。

### 保留后续

- 建议/执行/成交三态分离、结构化信号每次重算、完整规则仲裁层、前端拆分 `app.css/app.js` 与仓库内前端自动化测试。

## [v0.10] — 2026-12-24 — 昨日买入自动确认 + 申购费率 + 顶部多展示页

### Added

- **自动确认规则**：`backend/db.py` 新增 `nav_on_or_after(code, date, end)`；`backend/ledger.py` 新增 `_resolve_pending_buys / _resolved_replay`：`kind='buy'`、`shares=0`、日期早于今天且未被手动确认触及的流水，取申请日当天或之后首个有效单位净值（不晚于今天）外扣法推算份额，不改写原始 `txn` 行；今日买入、非交易日净值缺失、QDII 净值未出继续在途；手动 `confirm` 按 FIFO 覆盖对应自动确认批次且不重复计份额。`list_transactions` 输出 `auto_confirmed / confirm_nav / confirm_nav_date`。
- **申购费率**：`txn` 新增 `fee_rate REAL NOT NULL DEFAULT 0`，`Database._migrate()` 幂等补列不改旧行；`add_transaction` 支持小数费率校验与 `amount/(1+fee_rate)/price` 估算份额；最近操作记录与日报/推送标记自动确认与按日净值，前端交易表单新增「申购费率（%）」与外扣法提示。
- **顶部多展示页**：`frontend/index.html` 改为顶部吸顶导航（总览 / 持仓 / 策略 / 交易 / 定投）+ hash 路由（`#/overview` 等）+ 数量徽标 + 键盘方向键/Home/End + 移动端横向滚动；卡片通过 `data-page` 分组显隐，交易/定投页全宽；非法 hash 与离线快照访问交易/定投页回退总览；切回总览 `requestAnimationFrame` 重绘净值 canvas。
- **交互修正**：最近操作表展示「自动确认」chip 与「按某日净值」小字；「在途确认」可确认额度包含可覆盖的自动确认买入金额，避免自动确认后手工覆盖被前端校验拦截。

### Changed

- `effective_holdings / list_transactions / add_transaction 预校验 / void_transaction / 报告 / 推送` 统一经 `_resolved_replay`；`replay` 保持纯函数；`list_transactions` 回读改用 `today=day` 修正历史日期流水错行。
- `docs/DATABASE.md`、`docs/API.md`（v0.10）、`docs/ARCHITECTURE.md`、`docs/ARCHITECTURE_REVIEW.md`（v0.10 复查）、`docs/DECISIONS.md`（D015/D016）、`docs/PRODUCT.md`、`docs/ROADMAP.md`（v0.10 完成，回测/预算顺延 v0.11/v0.12）、`README.md` 与 `project-memory/` 四件套同步。

### Tests

- 新增 `test_auto_confirm_prior_day_buy_and_today_stays_pending`、`test_auto_confirm_trading_day_fallback_and_fee_rate`、`test_manual_confirm_overrides_auto_without_double_count`、`test_fee_rate_column_migration_preserves_rows` 及 2 项非法费率断言；离线测试 33 → 37 全部通过。
- 真实库只读验证昨日四笔自动确认、今日两笔仍待确认；隔离副本无头浏览器验证五页切换、徽标、费率表单、自动确认展示与移动端无横向溢出，`consoleErrors: 0`；真实库未写入测试流水。

## [v0.9] — 2026-12-24 — 定投计划自动写入 + 逐只投资策略

### Added

- **逐只策略引擎**：新增 `backend/strategy.py`（7 种角色 `core_value / grid / gold / dca_limited / bond / active / watch`、`ROLE_META`、`annualized_vol`、`ref_date / new_grid_state / grid_step / zone_for / sell_trigger_nav / family_key`、`reset_grid_anchor`、`build_strategies`）；每只基金输出角色策略、当前动作、金额（元 + 总资产占比）、理由、规则说明、波动/回撤、锚点与三档网格、DCA 信息、估值信息、权重与风险上限。锚点 `P0` 取 `anchor_date` 当日或之前最近净值；步长 `clamp(0.5×250日年化波动, 8%, 15%)`；三档预算 20/30/50%，每档独立反弹一格卖一格；满 `review_days`（180 天）且上涨且综合分 <70% 才自动上移；人工重设同样受保护并保留 history。`dca_limited` 强制不生成网格。
- **定投计划**：新增 `backend/dca.py`（`FREQUENCIES / FREQUENCY_LABELS / DcaError`、`create_plan / update_plan / disable_plan / list_plans / plan_detail / apply_due_plans / active_daily_amounts`）；支持每日/每周/每月、`weekdays_only`、起止日期、暂停/恢复、改额、软停用；登记当天不补写（`active_from = max(start_date, 明天)`）；到期通过 `ledger.add_transaction` 写 `shares=0` 的在途 `buy` 流水；`dca_exec(plan_id, date)` 唯一保证幂等；交易日优先按库内 `nav` 日期，空库退化为周一至周五；周末/节假日跳过不自动顺延。
- **数据库**：新增 `dca_plan` / `dca_exec` 表与索引；`Database` 增加 `nav_on_or_before / nav_dates_between / has_any_nav` 与定投计划/执行 CRUD；`SCHEMA` 变为 8 张表。
- **规则升级**：`rules.py` 新增 `rule_grid` 状态机（`rule_state.strategy_grid` 保存锚点/步长/未平仓档位/区域/历史，生成 `grid_buy_lN / grid_sell_lN / grid_rebase`）与 `rule_active_review`（深回撤复核或超风险上限减仓）；`valuation_dca` 改用 PE/PB 综合分且仅 `core_value`；`rebalance` 改 5/25 带宽；`position_cap` 同基金 A/C 合并；删除旧 `drawdown_buy`。
- **聚合与配置**：`calc.py` 新增 `valuation_score` 与 `rebalance_band`；`config.py` 新增 `strategy` 路径与 `Config.strategy`；新增 `config/strategy.example.yaml`（模板入库），真实 `config/strategy.yaml` 加入 `.gitignore`。
- **任务与 HTTP**：`tasks.TASKS` 增加 `dca`，daily 流水线改为 `update → dca → check → report → 推送`；新增 `apply_dca_plan / update_dca_plan / disable_dca_plan / reset_grid_anchor`；`web.py` 新增 `GET/POST /api/dca-plans`、`PATCH/DELETE /api/dca-plans/<id>`、`POST /api/strategy/reset-anchor`；`/api/overview` 新增 `dca_plans / strategies / strategy_summary` 与综合估值字段；`cli.py` 新增 `dca` 子命令。
- **报告与看板**：`report.py` 新增「三、定投计划」「七、逐只策略建议」，章节顺延至十章；`dashboard.py` 新增 `dca_plans / strategies / strategy_summary`；`frontend/index.html` 新增「定投计划」卡片（登记/列表/暂停启用/改额/删除/汇总）与「逐只投资策略建议」卡片（筛选/金额元+占比/三档网格/锚点/人工重设锚点），顶部新增「执行定投」按钮；`presenters.py` 增加新规则/动作文案。
- **测试**：`tests/test_core.py` 新增 10 个用例（总 23 → 33），覆盖定投创建/自动写入/幂等/周末跳过/改额/暂停恢复/校验/周月计划/HTTP 流程、策略角色与金额、网格触发与反弹卖出、限额基金无网格、锚点人工保护、主动复核、A/C 合并上限、综合估值分档。
- **文档**：同步 `API.md / DATABASE.md / ARCHITECTURE.md / PRODUCT.md / ROADMAP.md / ARCHITECTURE_REVIEW.md / README.md`；`DECISIONS.md` 新增 D013（逐只策略与慢网格）、D014（定投计划自动写入）。

### Fixed

- 修复 `strategy.py` 多处局部变量与模块函数同名导致的 `UnboundLocalError`（改用 `anchor_ref / fam_key`，并公开必要辅助函数）。
- 修复估值倍数提升逻辑误把 `grid` 角色标成“估值定投 1.5x”，现仅作用于 `core_value`。
- 为 `ledger.add_transaction` 增加可选 `today` 参数，使定投按执行日写入未来到期日时不触发“晚于今天”校验。
- 确认定投执行写入与 `dca_exec` 插入之间若重复，会回滚刚写入流水，避免产生孤立在途记录。

### Commits

- 本版本代码/测试、文档、记忆提交见 `git log`（按 feat/test → docs → memory 惯例）。

### Verified

- `python -m unittest discover -s tests -q`：33 个用例全部通过（离线，约 6 秒）。
- 只读真实数据 `build_dashboard_data + render_dashboard` 成功（33 只策略；汇总 `sell 2 / dca 5 / review 10 / pause 11 / hold 5`），真实库未写入。
- 临时配置与真实库副本 + 本地服务 + `shot.py`：无头浏览器 `consoleErrors: 0`、无横向溢出、33 张策略卡片、2 个测试定投计划卡片渲染正常；截图布局检查通过；临时目录已删除、服务已停止。
- 真实库 `data/fundmon.db` 未创建计划/流水、未跑新规则；真实 `config/strategy.yaml` 未入库。

---

## [v0.8] — 2026-12-24 — 交易流水 / 今日操作录入（手工 MVP）

### Added

- **交易账本**：`backend/ledger.py`（`KINDS / KIND_LABELS / LedgerError / HoldingState`、`replay`、`effective_holdings`、`add_transaction`、`list_transactions`、`void_transaction`）；支持加仓/买入、在途确认、止盈/卖出、现金分红、红利再投；移动加权平均成本、在途先计成本后转份额、卖出已实现盈亏、撤销软删除与级联校验。
- **数据库**：`txn` 表（流水、备注、`voided/voided_at` 软删除）与 `(code, date)` 索引；`Database` 增加 `insert_txn / txns / void_txn / remove_txn`。
- **HTTP API**：`GET /api/transactions?limit=`、`POST /api/transactions`、`DELETE /api/transactions/<id>`；`GET /api/overview` 新增最近 30 条 `transactions`；`web.py` 新增 `_read_json` 请求体校验；业务错误返回 400。
- **任务联动**：`tasks.apply_transaction / void_transaction` 在 `_TASK_LOCK` 内完成写入/撤销后自动执行 `run_check → run_report → write_dashboard_static`（不联网抓净值），返回结构化刷新结果与中文消息。
- **日报**：新增「二、最近操作记录」章节（最近 10 笔），原章节顺延；成本口径说明更新为移动加权平均。
- **看板**：实时模式主列顶部新增「今日操作」卡片（基金/操作类型/日期/金额/份额/确认净值/备注 + 动态份额与在途提示 + 校验 + 保存按钮）与「最近操作记录」表（在途标记、已实现盈亏、撤销确认）；保存/撤销后自动刷新总览与持仓；KPI「累计净投入」改为「持仓成本」；净值走势刷新时保留当前选中基金；离线快照隐藏交易录入与任务按钮。
- **测试**：`tests/test_core.py` 新增 `TestLedger` 3 个（全类型会计口径与快照/看板/日报联动、18 类非法输入、撤销级联保护）与 `TestWeb.test_transaction_http_flow` 1 个（GET/POST/DELETE 与 overview 联动、400 错误）；总用例 19 → 23。
- **文档**：同步 `API.md`、`DATABASE.md`、`ARCHITECTURE.md`、`PRODUCT.md`、`ROADMAP.md`、`ARCHITECTURE_REVIEW.md`、`README.md`；`DECISIONS.md` 新增 D012（交易账本口径），`ARCHITECTURE_REVIEW.md` 追加 v0.8 功能完成复查（0 P0 / 0 P1，前端 1,442 行接近阈值继续监控）。

### Fixed

- 账本预校验原使用 `id=0` 导致新流水排在已有同日流水之前，已修正为 `max(id)+1` 再重放。
- 卖出份额校验容差由 `1e-4` 收紧到 `1e-6`，避免 `100.0001 > 100` 被误判为全卖接受。
- `calc.total_ret` 仅在 `total_cost > 0` 时计算，避免现金分红使成本为负时收益率方向失真。

### Commits

- `53e6d74` feat(ledger): 新增交易流水账本与今日操作录入；保存后自动重算持仓并刷新规则/日报/看板
- `59f03ca` docs: 同步 v0.8 交易账本/交易接口/D012 决策与产品路线图
- 本记忆同步提交见 `git log`

### Verified

- `python -m unittest discover -s tests -v`：23 个用例全部通过（约 3–4 秒，离线）。
- 临时隔离库（`--root` 指向 workspace 临时目录）+ `served` 实时看板 + `shot.py` 无头浏览器端到端：买入确认 120/100 → 在途 100 → 在途确认 50/50 → 分红 10 → 红利再投 5 → 逐笔撤销；KPI 总市值 184.20 → 293.20 → 393.20 → 184.20 正确回到基线；超卖校验提示 400 文案；`consoleErrors: 0`。
- 离线静态快照：`ledgerDisplay=none`、`actionsDisplay=none`、`staticNote=flex`，0 控制台报错。
- 真实库 `data/fundmon.db` 未写入任何测试流水；验证结束后临时目录已删除、8765 端口空闲（并清理了上一轮遗留的旧 `python -m backend serve` 进程）。

---

## [v0.7] — 2026-12-24 — P1 技术债清理：展示与编排单一事实来源

### Changed

- **信号展示收敛**：新增 `backend/presenters.py` 作为唯一事实来源（`RULE_NAMES / ACTION_LABELS / rule_name / action_label / signal_object`）；`report.py`、`dashboard.py`、`notify.py` 改为调用它，删除 `report.py` 的映射与行内分支、`web.py` 的 `_action_label/_signal_object`、`notify.py` 的 `RULE_NAMES` 副本。`take_profit_t*` 统一为 `分批止盈（第 N 档）`；大类对象统一为 `名称（大类）`。
- **任务编排收敛**：新增 `backend/tasks.py`（`run_update / run_check / run_report / run_daily / run_task`、`TASKS`、`_TASK_LOCK`）作为 CLI、Web API、计划任务共用的流水线；删除 `cli.py` 的 `cmd_update/cmd_check/cmd_report/cmd_daily` 与 `web.py` 内的 `run_task` 副本，CLI 与 Web 只做各自的展示/响应。
- **HTTP 与看板分离**：新增 `backend/dashboard.py`（`build_dashboard_data / render_dashboard / write_dashboard_static`、`FRONTEND_DIR/INDEX_FILE/BOOT_TOKEN/NAV_POINTS_STATIC`）；`backend/web.py` 只保留 `make_handler / serve` 传输层。
- **契约说明**：`tasks.run_check` 返回 `{"date", "created", "new"}`（原 CLI 内部 tuple 已无调用方）；Web `run_task("daily")` 的 `run_log(daily)` detail 统一与 CLI 一致为 `signals=… report=… push=…`。

### Added

- `tests/test_core.py` 新增 `TestPresenters`（2 个）、`TestTasks`（2 个，mock 网络/推送验证 `run_task("daily")` 共用流水线并写 `run_log`）、`TestWeb.test_signal_presentation_consistent_between_report_and_dashboard`（1 个）；测试数 14 → 19。
- `docs/DECISIONS.md` 新增 D011（信号展示与任务编排单一事实来源）；`docs/ARCHITECTURE_REVIEW.md` 追加 2026-12-24 复查记录并关闭 AR-20261224-1 / AR-20261224-2；同步更新 `ARCHITECTURE.md`、`API.md`、`DATABASE.md`、`ROADMAP.md`、`README.md` 与 `project-memory/`。

### Verified

- `python -m unittest discover -s tests -v`：19 个用例全部通过（约 2–4 秒，离线）。
- `python -m backend check` / `report` / `dashboard` 正常生成日报与静态看板。
- `python -m backend serve --no-open` + `/api/overview`（ok=true、live=true、33 只 / 13 条信号，信号文案来自 `presenters.py`）、未知任务 HTTP 400、`shot.py` 无头浏览器 consoleErrors 0、平台筛选 33 / 27 / 6；测试后服务已停止，8765 端口空闲。

### Fixed

- 关闭 AR-20261224-1（信号展示重复且 `take_profit_t1` 文案漂移）。
- 关闭 AR-20261224-2（`daily` 流水线在 CLI 与 Web 双实现）。

---

## [v0.6] — 2026-12-24 — 工程架构与协作文档体系

### Changed

- **目录重构**：Python 后端从 `fundmon/` 整体迁移到 `backend/` 包；单页前端从 `backend/web/index.html` 移至 `frontend/index.html`；`backend/web.py` 改为从仓库根解析 `frontend/index.html`（提交 `29430cc`）。
- **命令统一**：所有文档、脚本（`scripts/daily.bat`、`scripts/start_dashboard.bat`）、测试 import、`pyproject.toml` 控制台入口改为 `python -m backend ...` / `backend.cli:main`；日志/数据库文件名 `fundmon.log`、`fundmon.db` 保持不变（仅名称，不影响运行）。
- **文档拆分**：删除旧 `docs/DESIGN.md`，内容迁移并扩充为 `docs/PRODUCT.md`、`ARCHITECTURE.md`、`DATABASE.md`、`API.md`、`DECISIONS.md`、`ROADMAP.md`；新增 `docs/ARCHITECTURE_REVIEW.md`（提交 `e473e3a`）。
- **README**：更新快速开始命令、项目结构树、测试数量（14）、文档入口与路线图（提交 `29430cc`）。
- **隐私脱敏**：`docs/API.md` 示例改为占位数值；`docs/ROADMAP.md`、`docs/DECISIONS.md` 去掉个人真实金额与具体比例；`project-memory/` 仅记录结构/日期/只数，不写个人资产数字。

### Added

- `AGENTS.md`：用户提供的完整开发规范（长期技术负责人理念、禁止屎山、鼓励重构、编码质量、工作流程、架构审查机制、基金项目特别要求）+ 本项目文档与目录地图。
- `docs/ARCHITECTURE_REVIEW.md`：架构劣化审查触发条件、分层硬约束、9 类检查清单、P0/P1/P2 分级与去向规则、证据采集命令、审查记录模板与 2026-12-24 基线审查记录。
- `project-memory/`：`CURRENT_STATE.md`、`TASKS.md`、`CHANGELOG.md`、`HANDOFF.md`。

### Verified

- `python -m unittest discover -s tests`：14 个用例全部通过。
- `python -m backend status`：持仓/净值/估值/信号数量与重构前一致（金额不写入仓库文档）。
- `python -m backend dashboard`：静态快照生成成功。
- `python -m backend serve --no-open` + `shot.py` 无头浏览器：实时模式接口与页面正常，consoleErrors 0，平台筛选 6 / 33 行。
- `cmd /c scripts\daily.bat`：退出码 0，33/33 净值、63 指数、0 新信号（幂等）、日报与静态看板刷新成功。
- 重构后无 `python -m fundmon` / `fundmon/web` 残留（除历史兼容名 `fundmon.db`、`fundmon.log` 与 `fundmon` 控制台脚本名）。
- `project-memory/` 四件套写入并随文档提交（提交哈希见 `git log`）。

### Fixed

- 清理遗留的旧 `python -m fundmon serve` 进程与迁移带入的旧 `__pycache__`，避免实时接口加载旧 `Holding` 定义报错。

### Known debt（基线审查登记；AR-1/AR-2 已在 v0.7 关闭）

- AR-20261224-1（P1）：信号展示在 `report.py` / `web.py` 重复且 `take_profit` 文案已不一致（v0.7 已关闭）。
- AR-20261224-2（P1）：每日流水线在 `cli.py` / `web.py` 重复实现（v0.7 已关闭）。
- AR-20261224-3（P2）：测试覆盖空白（config/db/notify/fetch 异常/CLI）。
- AR-20261224-4（P2）：`frontend/index.html` 1,073 行，持续监控。

---

## [v0.5] — 2026-12-24 — 多平台持仓与在途金额

### Added

- `Holding` 新增 `platform`（默认 `alipay`，支持 `tiantian`，显示名由 `platform_labels` 映射）与 `in_transit`（在途金额）；`Config.platform_labels()`。
- `calc.py`：市值 = `shares × 最新净值 + in_transit`；快照新增 `by_platform` 与 `total_in_transit`；`Position` 增加平台与在途字段。
- 日报：账户概览增加"平台分布""其中在途金额"两行；持仓明细增加"平台"列，在途显示为 `平台（在途 X）`。
- 看板：KPI 总市值副标题显示各平台只数；标题显示各平台市值；持仓表新增平台筛选（全部 / 支付宝 / 天天基金）、平台标签、在途标记；`web.py` 数据增加 `platforms` 与持仓平台字段。
- 同步天天基金 6 只持仓到本地 `config/funds.yaml`（不涉及具体金额写入仓库）；更新 `config/funds.example.yaml` 模板。
- 单测新增 `test_multi_platform_and_in_transit`（总用例 13 → 14）。

### Changed

- 大类配置随新持仓变化：债券、A 股卫星由均衡转为超配，A 股宽基低配加深，黄金仍低配（具体数值见本地日报）。
- 重算 2026-12-23 信号（清理旧 `signal`/`rule_state` 后重跑 `check`，共 13 条）。

### Commits

- `351263b` feat: 支持多平台持仓与在途金额（支付宝/天天基金）
- `4a896f0` test: 补充多平台分组与在途金额单元测试
- `20ec928` docs: 补充平台、在途字段说明与口径

---

## [v0.4] — 2026-12-24 — 本地 Web 看板

### Added

- `backend/web.py`（原 `fundmon/web.py`）：`ThreadingHTTPServer` 本地服务；`build_dashboard_data`、`render_dashboard`、`write_dashboard_static`、`run_task`、`make_handler`、`serve`。
- HTTP 接口：`GET /`、`GET /api/overview`、`GET /api/nav`、`POST /api/run`。
- 单页前端（原 `fundmon/web/index.html`）：KPI、配置环形图、信号卡片、持仓表（搜索/排序）、净值走势、定投倍数、低位雷达、任务按钮、深浅色主题；无外部 CDN。
- CLI：`serve`、`dashboard`；`daily` 自动刷新 `reports/dashboard.html`。
- `scripts/start_dashboard.bat` 与桌面快捷方式；Windows 计划任务 `FundSentinel` 每天 21:20 执行 `scripts/daily.bat`。
- 测试：`TestWeb`（数据组装、静态快照、HTTP 接口），总用例 11 → 13。

### Fixed

- `scripts/register_task.ps1` 使用 UTF-8 BOM，`daily.bat` 统一 UTF-8 输出，避免中文乱码导致命令解析失败（`586f0e0`）。

### Commits

- `1529c76` feat(web): 新增本地 Web 看板
- `0bab5a1` test(web): 补充看板数据组装、静态快照与 HTTP 接口测试
- `586f0e0` fix: 定时脚本编码修复
- `f5a9922` docs: README 增加 Web 看板说明

---

## [v0.1] — 2026-12-23 — 首个可用版本

### Added

- 天天基金 `pingzhongdata` 历史净值抓取（单位净值/累计净值/日涨跌，日涨跌百分数转小数）与蛋卷指数估值快照抓取。
- SQLite 存储：`nav / index_eva / signal / rule_state / run_log`；UPSERT 幂等与信号唯一约束。
- 组合快照（市值/成本/盈亏/占比/大类配置/平台汇总基础）与五类规则：`valuation_dca`、`take_profit`（状态机）、`rebalance`、`drawdown_buy`、`position_cap`；冷却期与信号日期约定。
- Markdown 日报 `reports/daily-YYYY-MM-DD.md`、低位指数雷达、飞书 webhook 推送（可选）。
- CLI：`update / check / report / radar / push / daily / status`。
- 11 个离线单元测试；回撤窗口修正为含最新日的 N 个交易日。
- `funds.yaml` 不入库并从 git 历史移除，仅保留 `funds.example.yaml` 模板。
- README、pyproject、MIT 许可、每日定时脚本与任务注册脚本。

### Commits

- `ad1f28b` feat: 基金哨兵 v0.1 首个可用版本
- `8535771` test: 新增 11 个离线单元测试；修正回撤窗口口径
- `3bdfdd7` chore: 个人持仓配置 funds.yaml 不入库
- `3652230` docs: README、设计文档、pyproject、MIT 许可与定时脚本