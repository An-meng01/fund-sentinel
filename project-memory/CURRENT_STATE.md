# 当前项目状态（CURRENT_STATE）

> 最后更新：2026-12-26
> 对应最新版本：v0.14.2（触发事件回补与实时评估按配置动态取足 MA250 等长周期预热窗口；108 个离线测试）。基础为 v0.14.1（dossier 有效持仓 + 预算/执行口径、lint L12；106 测试）与 v0.14.0（触发词表扩展、策略研究字段、lint L01–L11、dossier 证据包；104 测试）；此前 v0.13.2 + 前端体验优化 + 策略触发事件回补（83 测试）。
> 维护要求：每次任务完成后更新本节状态、验证结果与最新提交。

## 1. 项目基本信息

| 项 | 值 |
|---|---|
| 项目名 | 基金哨兵 Fund Sentinel |
| 本地路径 | `E:\fund_platform` |
| GitHub 仓库 | `https://github.com/An-meng01/fund-sentinel`（public，main 分支） |
| Git 用户 | `An-meng01` / 邮箱见 git config |
| Python | Python 3.13.16（要求 ≥ 3.10） |
| 唯一第三方依赖 | `PyYAML>=6.0` |
| 版本号 | `backend/__init__.py: __version__ = "0.14.2"`；`pyproject.toml` 动态读取该值（单一来源） |
| 入口命令 | `python -m backend <command>`（`pip install -e .` 后另有 `fundmon` 控制台脚本） |
| 前端入口 | `frontend/index.html` + `styles.css` + `app.js`（`backend/dashboard.py` 渲染时内联为单文件；`backend/web.py` 提供 HTTP 服务） |
| 后端目录 | `backend/`（原 `fundmon/` 已整体迁移，旧目录已不存在） |
| 运行数据 | `data/fundmon.db`、`logs/`、`reports/`、`backups/`（均 `.gitignore`，含个人数据） |
| 真实持仓配置 | `config/funds.yaml`（`.gitignore`，未入库；`config/funds.example.yaml` 已在 v0.10.1 替换为 5 只虚构示例，与真实代码零重叠） |
| 真实策略配置 | `config/strategy.yaml`（`.gitignore`，含个人逐只角色、画像/规则、预算/上限与 `triggers`，未入库；模板 `config/strategy.example.yaml` 已同步新字段） |

## 2. 当前数据状态（2026-12-25 本地库）

> 隐私约定：本文件随仓库公开，**不记录个人账户金额、成本、盈亏、平台分布金额与具体持仓明细**；这些信息只在本地 `config/funds.yaml` 与本地数据库/日报中查看（`python -m backend status`）。

| 指标 | 值 |
|---|---|
| 持仓基金 | 33 只（多平台：支付宝 + 天天基金，明细见本地 `config/funds.yaml`） |
| 最新净值日期 | 2026-12-25（本机 2026-12-26 查看：26/33 只已更新，其余为 2026-12-24；QDII 通常早一天） |
| 已入库净值 | 33 / 33 只，43,431 条 |
| 指数估值快照 | 63 个指数，最新日期 2026-12-24 |
| 累计信号 | 13 条（最新信号日 2026-12-23；真实库尚未用新规则重跑，现有记录来自旧 5 规则，用户下次 `update + check` / `daily` 后按新日期生成新信号） |
| 策略触发事件 `strategy_trigger_event` | 49 条，覆盖 15 只基金（2026-12-25 首次回补 48 条；2026-12-26 落地 018957 中航机遇领航混合C 新策略后幂等补记其 2026-10-09 历史触发 1 条） |
| 总市值 / 成本 / 浮盈亏 | 本地 `python -m backend status` 查看（不入库） |
| 在途金额 | 存在若干笔在途（计入市值但不随净值波动，金额本地查看） |
| 交易流水 `txn` | 6 条有效流水（12-23 四笔买入按昨日净值自动确认，12-24 两笔买入保持在途；`txn` 已幂等新增 `fee_rate` 列，历史行未改写；明细金额/份额不入库） |
| 定投计划 `dca_plan` / `dca_exec` | 0 条（v0.9 新表；用户尚未填写纳指/标普每日最大额度，系统未替用户编造计划） |

大类占比（本机 2026-12-25 快照）：`category_targets` 已按用户 2026-12-25 确认更新为 债券 49.21%（含独立债基安全垫，金额仅本地）、宽基与价值 18.29%、海外 QDII 18.96%、行业主题 6.77%、黄金 6.77%；同时将 023918 自由现金流、022720 港股通央企红利从行业主题归入“宽基与价值”，两类汇总口径与目标一致。当前债券接近目标带、海外接近均衡，行业主题仍超配，宽基与价值、黄金仍低配；具体金额与占比见本地日报/看板。

当前真实策略快照（2026-12-25 净值，v0.14.2）：33 只基金均有逐只策略建议；`max_weight` 对所有角色只产生独立 `position_alert`，不覆盖主结论、不自动减仓、不阻断/截断买入；未配置 `budget_yuan` 的基金 `budget_basis="none"`；**`budget_yuan` 是总持仓成本预算（已占用 = 叠加流水后的有效持仓成本，不是新增资金），lint L12 会拦截 `budget_yuan ≤ 有效成本`（买入全被拦截，error）与剩余预算不足买入合计（warn）**；`dossier` 证据包第 1 节统一使用有效持仓份额/成本，第 5 节写明预算口径与“label/buy_rule/review_triggers 不参与执行、人工闸门不能写进 trigger”的执行口径。018957 中航机遇领航混合C 已于 2026-12-26 完成行业研究后二次修订为“不补仓、反弹分批减仓、破MA60清余仓”的本地策略（三档卖出已配置；不预留预算、不配置自动买入，仅在主题仓位回到约 8% 以下 + 季报验证 + 站上 MA120 站稳 5 日后才人工重评），当前主结论仍为“按计划等待触发”；3 只限购 QDII 为 `dca_limited` 且无网格；主动基金不网格。动作分布/金额/预算以实时看板为准，不写入仓库文档。真实配置 `python -m backend lint` 为 error 0 / warn 97（018957 无告警；L11 同质化 16/19 用 `nav_above` 仍在）；`dossier --all` 已重新生成 33 份证据包（`reports/` 忽略）；真实库本轮未改净值/交易/信号。

## 3. 架构与文档现状（v0.13.2 + 前端体验优化 + 策略触发事件回补）

- `AGENTS.md`：用户提供的完整项目开发规范 + 本项目文档/目录地图。
- `docs/`：`PRODUCT.md`、`ARCHITECTURE.md`、`DATABASE.md`、`API.md`、`DECISIONS.md`（D001–D026：D018 逐只策略 2.0、D019 ZFundPilot 借鉴与 v0.12 取舍、D020 基金详情页、D021 单只基金投资规划、D022 仓位上限降级、D023 策略触发事件落库/回补与飞书推送规划、D024 v0.14.0 策略研究基础设施、D025 v0.14.1 预算口径 lint L12 与 dossier 有效持仓/口径、D026 v0.14.2 触发事件回补/实时评估动态取足预热窗口）、`ROADMAP.md`（v0.14.0–v0.14.2 已完成，下一步 v0.15 回测闸门/PE 历史分位/前向跟踪）、`ARCHITECTURE_REVIEW.md`（含 v0.10 复查）。
- `project-memory/`：本文件、`TASKS.md`、`CHANGELOG.md`、`HANDOFF.md`。
- 代码结构（v0.9 新增策略与定投两个领域模块，v0.11 扩展策略引擎）：
  - `backend/ledger.py`：交易账本唯一实现（流水重放、有效持仓、移动加权成本、在途、已实现盈亏、校验、软删除撤销）；v0.10 新增 `_resolve_pending_buys / _resolved_replay`：昨日及更早未确认买入按申请日或下一交易日首个有效净值动态确认份额，手动确认优先且不重复计，支持外扣法 `fee_rate`。
  - `backend/db.py`：`_migrate()` 幂等为 `txn` 补 `fee_rate` 列；新增 `nav_on_or_after(code, date, end)`；SCHEMA 新增 `strategy_trigger_event`（10 表）与 `insert_trigger_events / trigger_events`，迁移版本 1–3。
  - `backend/dca.py`：定投计划领域模块（CRUD、交易日判定、到期写入在途买入流水、幂等执行 `dca_exec`、活跃日投汇总）。
  - `backend/strategy.py`：逐只策略领域模块（7 种角色、慢网格锚点/步长/三档、风险预算、主动复核、锚点保护与历史）；v0.11 新增 `_unit_series / _ma_at / _evaluate_trigger / _evaluate_triggers`，输出逐只 `strategy_budget_yuan / budget_used_yuan / budget_remaining_yuan / budget_basis / profile / thesis / indicators / buy_rule / sell_rule / exit_rule / triggers`；v0.13.1 起主动基金超 `max_weight` 只输出 `position_alert` 并新增 `plan_text`；v0.13.2 所有角色统一取消自动超限减仓与买入截断，`max_weight` 只输出独立 `position_alert`，未配置 `budget_yuan` 时 `budget_basis="none"`；2026-12-25 新增 `_trigger_key / _nav_bars / _trigger_events_in_series / sync_trigger_events / _event_out`（最近 90 个自然日回补），v0.14.2 新增 `_required_trigger_bars / _trigger_eval_limit / _event_backfill_limit` 按配置动态取足 MA250 等长周期预热窗口；`build_strategies` 仍纯读取，附加 `trigger_events / trigger_event_count` 与每条触发的 `events / last_event / last_triggered_date / last_triggered_today`。
  - `backend/config.py`：v0.11 扩展 `_ALLOWED_STRATEGY_FIELDS`（新增 `strategy/profile/thesis/indicators/buy_rule/sell_rule/exit_rule/budget_yuan/triggers`）与 `_ALLOWED_TRIGGER_FIELDS / _ALLOWED_MA` 校验；买入 trigger 必填 `amount_yuan`，卖出 `amount_yuan` 与 `ratio` 二选一；新增 `fund_type_info(name, category)` 统一基金类型（债基/指数基金/主动基金/黄金商品，指数增强单独标注子类型，不按 `tracked_index` 代理误判）。
  - `backend/rules.py`：六类规则（`valuation_dca` 用 PE/PB 综合分仅 `core_value`、`grid` 状态机、`active_review`、`take_profit`、`rebalance` 5/25 带宽、`position_cap` A/C 合并），删除旧 `drawdown_buy`；v0.11 移除 `rule_grid` 的 `cat_over` 买入阻断；v0.13.2 起 `rule_grid` 不再按 `max_weight` 拦截/削减档位，`active_review` 超上限动作为 `active_cap_alert` 提醒。
  - `backend/presenters.py`：信号展示唯一来源（新增网格/主动复核规则与动作文案；v0.13.2 新增 `active_cap_alert` 标签，保留旧 `active_trim` 兼容历史信号）。
  - `backend/dashboard.py` / `backend/web.py` / `backend/tasks.py`：看板数据组装含 `dca_plans / strategies / strategy_summary`、`fund_type` 字段；`write_dashboard_static`、`GET /api/overview`、`run_update / run_check / run_report` 均幂等调用 `sync_trigger_events`；`run_task` 提示与 `run_log` detail 带 `trigger_events` 新增数；`backup.py` manifest 统计新增 `strategy_trigger_event`。
  - `backend/tasks.py`：任务编排唯一实现（`TASKS` 增加 `dca`，daily = update→dca→check→report→push；新增定投增改停与重设锚点任务封装）。
  - `backend/web.py` 只保留 HTTP 传输层，新增 `/api/dca-plans` GET/POST/PATCH/DELETE 与 `/api/strategy/reset-anchor`；`cli.py` 新增 `dca` 子命令。
  - 前端 `frontend/`（v0.12 拆分，v0.13 新增详情页；2026-12-25 前端体验优化）：`index.html` 骨架（顶部六页 + 独立详情区 `#fundDetailPage`）+ `styles.css`（深浅色设计系统 + 响应式）+ `app.js`；`dashboard.render_dashboard` 内联替换占位符，离线快照仍为单文件；hash 路由支持 `#/overview` 等六页与 `#/fund/<code>` 子路由；详情页入口：持仓表整行/基金名、策略卡基金名、交易流水/定投计划基金名；详情页展示头部动作/金额/角色/基金类型标签、6 项 KPI、完整投资策略（仓位提醒、当前理由、what-if、什么时候买/卖（含网格档位买卖线）、规则文本、估值口径、锚点）、近 250 交易日 SVG 净值走势与区间统计、基本信息、持仓与预算、定投计划/当前信号/最近交易；网格基金顶部按档展示买入线/金额与买入后反弹一格卖出线/金额（与自定义触发并存时分“策略触发/网格档位”），移除页尾重复网格值；未登记定投计划时 what-if 提示不扣款；返回来源页恢复滚动位置与筛选状态（浏览器返回/刷新详情后返回也恢复）；策略页支持基金类型 × 操作（适合买入/适合卖出/可定投/等待持有/复核清理/网格）二维筛选，持仓页支持基金类型筛选；策略卡新增 `trigger-event-hint`（最近触发日/历史触发提示），详情触发卡新增 `fd-trigger-event`，详情右栏“计划、信号与记录”新增“策略触发记录（最近 5 条）”；离线详情取 `nav_series[code]`，实时取 `/api/nav?code=&days=250`。
  - `backend/analytics.py`：`xirr / build_concentration / build_account_summary / build_health / build_analytics`，只用标准库；当前持仓权重每日再平衡模拟曲线（剔除在途、覆盖率 ≥80%、120 点采样）、6m/1y/3y 指标、集中度/A+C 合并、账本 XIRR（不足 30 天不硬算）、四维体检。
  - `backend/status.py`：`build_data_status`，净值/估值/任务/报告/待确认/备份状态，输出 `overall/items/issues`，纯只读。
  - `backend/backup.py`：`create_backup / inspect_backup / restore_backup`，SQLite 一致性快照 + 配置 zip + sha256 manifest；恢复前校验并自动 `pre-restore` 备份、原子替换；CLI `backup / restore` 与 `GET /api/backup`。
  - `backend/strategy.py` / `rules.py`：v0.13.2 起买入金额只受显式 `budget_yuan` 成本预算约束，未配置预算时不再用 `max_weight` 推导或截断；`max_weight` 只生成独立 `position_alert`；`rule_grid` 不再按上限拦截/削减档位；逐只仍输出 `what_if`；2026-12-25 起网格 `levels[]` 增加 `sell_nav`（对应档位买入后反弹一格卖出线），顶层增加 `grid_open_levels`，并输出 `fund_type / fund_type_label / fund_subtype_label`。
- 代码目录：`backend/`（23 个 .py，含 `fetch/`）、`frontend/{index.html,styles.css,app.js}`（0 外部 URL）、`tests/` 共 108 例离线测试（`test_core.py` + `test_v012.py` + `test_v013.py` + `test_trigger_events.py` + `test_v014.py`）、`scripts/`、`config/`。
- 计划任务 `FundSentinel`：每天 21:20 执行 `E:\fund_platform\scripts\daily.bat`（`python -m backend daily`，无需重新注册）。
- 桌面快捷方式 `基金哨兵看板.lnk` → `scripts/start_dashboard.bat`（`python -m backend serve`）。
- 看板本地服务：`python -m backend serve`（端口 8765，当前单一进程 PID 11936，2026-12-26 重启加载 v0.14.2 动态触发窗口代码；`/api/overview` ok=true / live=true，018957 中航机遇领航混合C 已读取新策略“按计划等待触发”，事件表 49 条）；前端每次请求读取最新 `frontend/` 文件；后端字段变化需重启服务；策略配置每次请求重新读取无需重启；静态快照需 `python -m backend dashboard` 重新生成。

## 4. 运行与验证命令

```powershell
Set-Location E:\fund_platform
python -m unittest discover -s tests -v    # 108 个离线测试
python -m backend status                   # 配置/数据库/持仓概况
python -m backend update                   # 抓净值 + 估值（约 40 秒，需外网）
python -m backend check                    # 跑规则
python -m backend report                   # 生成日报
python -m backend dashboard                # 生成 reports/dashboard.html
python -m backend backup                   # 备份数据库+本地配置到 backups/（含个人数据）
python -m backend restore <zip> --yes      # 校验并恢复（自动 pre-restore 备份）
python -m backend serve                    # 本地看板 127.0.0.1:8765
```

本轮 2026-12-26 018957 中航机遇领航混合C 本地策略落地与行业研究二次修订（仅本地配置，未入库）：
- 首次写入前先备份数据库与本地配置到 `backups/fund-sentinel-20261226-135001.zip`；随后按用户“去做行业研究补齐方案完善度”的要求检索并核对 2026-12 公开研报/公告/媒体（东方财富研报、证券时报、新华财经、财联社、腾讯新闻、证券之星、基金季报等），二次修订前再备份到 `backups/fund-sentinel-20261226-140307.zip`。
- 最终 018957 条目：`rule_family=rebound_tranche`、`as_of=2026-12-26`；三档卖出为 250 日低点反弹 30% 卖 50%、反弹 50% 再卖剩余 50%、重新站上 MA60 后连续 5 日跌破清余仓；**删除 `budget_yuan` 与原 250 元两档待加买入**，改为不补仓、仅在行业主题回到约 8% 以下 + 2026Q4/2027Q1 季报确认 + 站上 MA120 站稳 5 日后人工重评（不配自动 trigger、不预留预算）。
- 研究结论已写入 `evidence / invalidation / review_triggers`：2026Q3 北美四大 CSP Capex 同比 +84%~108%，2027 年 1.6T 出货预期 3283 万→7136 万只、头部订单能见度到 2027/部分 2028；但 2026Q1-3 三大龙头存货 425.6 亿元≈Q3 单季营收 105%、经营现金流/归母净利仅 30.6%，2027H2 供给缓解后价格/毛利率下行是核心风险；市场已从“Capex 永续高增”转向定价 2027-2028 增速回落与政策风险；基金 Q3 单季亏损 63.97 亿元、规模缩水、经理仍超配科技且韩浩在管规模占公司混合型基金八成以上，其他份额任职回报多为负且一只新发募集失败。
- 验收：`python -m backend lint` error 0 / warn 97，018957 无任何 error/warn；`python -m backend dossier 018957` 重生成证据包；`build_strategies` 只读回放当前动作 `hold / 按计划等待触发 / 0 元`、`budget_basis=none`，仓位上限 2.60% 只做独立提醒；`/api/overview` 读取新配置；按首次新规则回放幂等补记 018957 一条历史触发（2026-10-09，ma_below MA60 5 日，净值 3.9413 / 阈值 4.4691），事件总数 49，不产生当日动作。
- 正确性边界：行业研究是 2026-12-26 的公开资料快照，含机构预测与口径差异；S1/S2 触发价随 250 日滚动低点动态变化；S3 当前处于“已跌破（已触发过）”状态，不追卖，只有重新站上 MA60 后再连续 5 日跌破才重新触发；历史触发仅作记录，不是今日操作指令；不预测涨跌、不保证收益。

本轮 2026-12-26 v0.14.2 验证（触发事件回补/实时评估动态窗口）：
- `python -m compileall -q backend tests` 通过；`python -m unittest discover -s tests -q`：108 例全部通过（新增 2 例：MA250 回补预热窗口、MA250 长确认日动态评估；另修复 DCA 测试依赖系统日期的断言）。
- 真实库只读回放 018957 中航机遇领航混合C 外部 AI 第二版试点 3 条卖出触发（未写入真实 `config/strategy.yaml` / 数据库）：YAML 字段校验通过，`lint` 对 018957 无 error/warn；当前动作 `hold / 按计划等待触发 / 0.00 元`；`ma_below ma=250 days=5` 按修复后的 351 条窗口在 90 天回补范围内只识别出 2026-10-14（净值 3.7233、MA250 4.0844），修复前会被误记为 2026-12-16/12-17 并每日漂移。
- 本次未改真实策略配置、未改真实库事件（重启看板并请求 `/api/overview` 后事件仍 48 条）；本地 8765 服务已重启为 PID 11936 加载 v0.14.2 代码，首页 200、`/api/overview` ok=true / live=true。

本轮 2026-12-25 策略触发事件回补验证：
- `node --check frontend/app.js`、`python -m compileall -q backend tests`、`python -m unittest discover -s tests -q`：83 例全部通过（新增 `tests/test_trigger_events.py` 7 例）。
- 回补前已创建真实备份 `backups/fund-sentinel-20261225-141953.zip`（971.9 KB，净值 43,431 条 / 流水 8 条 / 定投 0 个）；随后重启本地 8765 服务（单一进程 PID 39492），`GET /api/overview` 自动迁移 `schema_migrations` 至版本 3 并补记 48 条事件、覆盖 14 只基金；再次请求及 `python -m backend dashboard` 后事件总数仍为 48（幂等）。最新净值日 2026-12-24 当日事件 1 条：`024203 永赢制造升级智选混合C` 突破1.36（20日高）。
- 实测 `015868 国泰海通中证1000指数增强C` 补记 2 条历史触发（2026-12-02、2026-12-10，均“站上MA20站稳3日”）；策略卡显示“触发记录：最近 2026-12-10…历史触发（已过当时买点，不追）· 共 2 条”，详情触发卡显示“历史触发：2026-12-10（已过当时买点，不追）· 共记录 2 次”，详情右栏“策略触发记录”列出事件；实时与离线快照（`reports/dashboard.html` 约 776 KB，已重生成）Chrome CDP 验证一致、无 JS 错误；策略页 14 个 `.trigger-event-hint`。
- 飞书推送本轮按用户要求仅规划（见 `docs/DECISIONS.md` D023），未修改 `notify.py`、未启用 webhook；当前推送仍只含规则引擎 `signal`。

本轮 v0.13.2 验证（2026-12-24）：
- `python -m unittest discover -s tests -q`：75 个用例全部通过（约 10 秒）；新增/调整覆盖：所有角色超 `max_weight` 不再自动减仓、无 `budget_yuan` 时 `budget_basis="none"` 且触发不被截断、`rule_grid` 超限仍按完整档位买入、`position_cap` 独立提醒、`active_cap_alert` 标签；`node --check frontend/app.js`、`python -m compileall -q backend tests` 通过。
- 文档同步：API `budget_basis`/`position_alert`、ARCHITECTURE 预算/网格口径、PRODUCT 自定义触发与仓位上限、DATABASE 动作码、README、DECISIONS D022、ROADMAP 与项目记忆。
- 下一步（另项）：重算目标配置（1 万元债基安全垫、长期账户约 -25% 回撤）与 14 只行业主题基金清理筛选，待用户确认后再改 `config/funds.yaml` / 本地策略。

本轮 v0.13.0 实际验证（2026-12-24）：
- `python -m unittest discover -s tests -q`：71 个用例全部通过（51 + 18 + 2 新，约 9.2 秒）；`tests/test_v013.py` 覆盖详情页壳/入口/处理函数标记与详情所需 boot 字段（画像/逻辑/指标/买卖退出规则/what-if/自定义触发状态）。
- `node --check frontend/app.js`、`python -m compileall -q backend tests` 通过。
- 真实数据只读 + 无头 Chrome（`shot.py` CLI CDP）：直接打开 `#/fund/018957` 渲染 6 KPI / 6 条完整规则 / 2 条触发 / 6 项基本信息 / 4 项区间统计 / SVG 走势，`consoleErrors: 0`、`markupIntegrity PASS`；从持仓页点击行进入详情并返回 `#/holdings`；从策略页点击名称进入详情并返回 `#/strategy`；详情点「在总览查看完整走势」跳 `#/overview` 且下拉选中同一基金、canvas 就绪；离线快照 `reports/dashboard.html#/fund/018957` 同样渲染详情与 SVG，`0` 控制台错误、无占位符；移动端无横向溢出（`scrollWidth == innerWidth`）。

本轮 v0.12.0 验证记录（2026-12-24）：
- `python -m unittest discover -s tests -q`：69 个用例全部通过（51 旧 + 18 新，约 9 秒）；新增 `tests/test_v012.py` 覆盖 XIRR、回溯指标与曲线、集中度及 A/C 合并、四维体检、数据状态 fresh/stale、dashboard boot、策略 what-if/仓位上限截断/不足 1 元转持有/卖出回补、网格逐只 `max_weight` 优先与部分买入/无空间不建档、备份创建/校验/篡改/路径穿越/符号链接/格式错误/临时环境恢复演练。
- `python -m compileall -q backend tests` 通过；`node --check frontend/app.js` 通过；`render_dashboard` 内联后 HTML 约 258KB，无未替换占位符。
- 真实数据只读 `build_dashboard_data` / `render_dashboard` + `shot.py` 无头浏览器：分析页切换/周期切换/卡片显隐正常，`consoleErrors: 0`、`markupIntegrity PASS`；数据状态 `overall=ok`（净值 12-23、估值 12-23、最近更新 12-24、待确认若干、备份按本地实际）；真实数据 3 年回溯累计 +33.91%、年化 +10.24%、波动 10.30%、最大回撤 −15.81%（2026-06-30→2026-11-25）、夏普 0.85；卡玛 0.65；持仓收益率约 −9%；账本 1 天 XIRR 不计算并说明；top1 19.33%、top5 47.66%、HHI 0.0726、有效持仓 13.8；同基金 A/C（014086/014087）合并；体检 94 分（配置 84 / 风险 96 / 流动性 100 / 纪律 100）；33 只策略均有 `what_if`；3 条卖出为同基金合并超上限减仓。
- 临时目录备份恢复演练通过（不碰真实库）；真实库未恢复、未写入测试流水；真实本地备份在 `backups/` 创建（已忽略，含个人数据，不提交）。

本轮 v0.11.0 验证记录（2026-12-24）：
- `python -m unittest discover -s tests -q`：51 个用例全部通过（离线，约 6 秒）；新增 3 个用例覆盖自定义 `nav_above` 触发/预算/大类超配不冻结、`nav_below` 次日不重复、网格不被大类超配阻断、非法 trigger 校验；`python -m compileall -q backend tests` 通过；前端内联脚本提取后 `node --check` 通过。
- 真实配置 `load_config()` 与只读 `build_strategies`：33 只基金均成功生成；动作分布 `sell 3 / dca 4 / review 10 / pause 6 / hold 10 / buy 0`；超上限减仓 3 只，自定义触发均处于等待/观察状态；真实库未写入、真实策略文件未入库。
- 临时离线看板快照 + `shot.py` 无头浏览器：`consoleErrors: 0`、`markupIntegrity PASS`，33 个策略卡 `details` 规则详情渲染、预算/已用/剩余文案正常；临时预览文件已删除。
- `config/strategy.example.yaml` 已同步新字段与 trigger 示例。

本轮 v0.10 实际验证（2026-12-24）：
- `python -m unittest discover -s tests -q`：37 个用例全部通过（离线，约 25 秒）；新增 4 个自动确认/交易日顺延/费率/手动覆盖/列迁移用例与 2 项非法费率断言；`node --check` 检查前端脚本语法通过。
- 真实库只读验证：12-23 四笔买入按 12-23 净值自动确认份额，12-24 两笔买入保持在途；`txn` 仅幂等补 `fee_rate` 列，未改写任何历史行。
- 隔离副本 + 临时 `serve` + `shot.py` 无头浏览器：五个展示页 hash 切换正常，切回总览后 canvas 正常重绘；交易页显示 4 个自动确认 chip 与 2 个在途 chip，费率表单提交成功；移动端无横向溢出；`consoleErrors: 0`、`markupIntegrity PASS`。
- 修复自动确认后用「在途确认」覆盖被前端余额校验挡住的问题；真实库未写入测试流水；`config/strategy.yaml` 未入库。

v0.9 验证记录（2026-12-24）：
- `python -m unittest discover -s tests -q`：33 个用例全部通过（离线，约 6 秒）；新增 10 个用例覆盖定投自动写入/幂等/周月计划/HTTP 全流程、逐只策略角色与金额、网格买卖状态机、限额基金无网格、锚点人工保护、主动复核、A/C 合并上限与综合估值分档。
- 只读真实数据 `build_dashboard_data` + `render_dashboard`：33 只策略、汇总 `buy 0 / sell 2 / dca 5 / review 10 / pause 11 / hold 5`，HTML 渲染成功（152,903 字节），未写真实库。
- 临时目录复制配置与真实库副本（不碰真实库）+ 2 个测试定投计划 + 本地服务 + `shot.py` 无头浏览器：页面 `consoleErrors: 0`、`markupIntegrity: []`、无横向溢出；33 张策略卡片与 2 行定投计划渲染正常；截图检查「定投计划」「逐只投资策略建议」布局正常；验证后已停服务、清理临时目录与截图。
- 真实库未创建定投计划、未跑 `check`、未写入测试交易；`config/strategy.yaml` 被 `.gitignore` 忽略未进入暂存区。

v0.8 验证记录（2026-12-24）：
- `python -m unittest discover -s tests -v`：23 个用例全部通过（离线，约 3–4 秒）；新增 `TestLedger` 3 个 + `TestWeb.test_transaction_http_flow` 1 个，原 19 个全部保持通过。
- 临时隔离库（workspace `tmp_ui_v08`，通过 `--root` 启动 `serve --no-open --port 8765`）+ `shot.py` 无头浏览器端到端：
  - 初始总市值 184.20 元；买入 000001 120 元/100 份 → 293.20 元；000002 在途加仓 100 元 → 393.20 元；逐笔撤销后回到 184.20 元；流水计数 1→2→1→0；超卖输入 999 份被前端/后端拒绝且不写库。
  - 在途确认（50 元按净值 1.0 估算 50 份）、现金分红 10 元（份额/净值控件禁用且不入库）、红利再投 5 份、逐笔撤销全部通过；`consoleErrors: 0`；`/api/overview` 返回 3 只测试持仓且含 `transactions`。
  - 离线快照：`ledgerDisplay=none`、`actionsDisplay=none`、`staticNote=flex`、`consoleErrors: 0`。
  - 真实库 `data/fundmon.db` 未写入测试流水；临时目录已删除；8765 端口已确认空闲（并清理了上一轮遗留的旧 `python -m backend serve` 进程 PID 19904）。
- 文档与记忆已同步（D012、API/DATABASE/ARCHITECTURE/PRODUCT/ROADMAP/ARCHITECTURE_REVIEW/README/四件套）。

v0.7 整改后验证记录（2026-12-24）：
- `python -m unittest discover -s tests -v`：19 个用例全部通过（约 2–4 秒）：新增 `TestPresenters` 2 个、`TestTasks` 2 个、report/dashboard 同信号文案一致性 1 个，原 14 个全部保持通过。
- `python -m backend check` / `report` / `dashboard`：正常输出（规则检查 0 新信号、日报与静态看板刷新）。
- `python -m backend serve --no-open` 实时冒烟：`/api/overview` ok=true、live=true、33 只 / 13 条信号；首条信号展示 `易方达恒生科技ETF联接（QDII）C（013309）`；未知任务 HTTP 400；`shot.py` 无头浏览器 `consoleErrors: 0`、平台筛选 33 / 27 / 6、持仓表 33 行。验证后已停止服务，8765 端口空闲。

v0.6 重构后验证记录（同一数据基线，2026-12-24）：
- `python -m unittest discover -s tests`：14 个用例全部通过（约 2–5 秒）。
- `python -m backend status`：33 只持仓 / 43,398 条净值 / 63 指数 / 13 信号，总市值、成本、浮盈亏与重构前完全一致。
- `python -m backend dashboard`：成功生成 `reports/dashboard.html`。
- `python -m backend serve --no-open` 实时模式冒烟：`/api/overview` ok=true、live=true、33 只、2 个平台；`/api/nav?code=006848&days=30` 返回 30 个点；非法任务返回 400。无头浏览器（shot.py）访问 `http://127.0.0.1:8765/`：consoleErrors 0、平台筛选 6 行（天天基金）、页面显示「支付宝 27 / 天天基金 6」与正确 KPI。测试后已停止服务，端口 8765 空闲。
- `cmd /c scripts\daily.bat` 实跑成功退出码 0：净值成功 33 只 / 失败 0 只、估值 63 个指数、检查 0 条新信号（既有幂等）、日报与静态看板刷新、push skipped。
- 处理了一个历史遗留：13:50 启动的旧 `python -m fundmon serve` 进程（旧代码）仍占用 8765，且迁移时带入了旧 `backend/__pycache__/*.cpython-314.pyc`，导致第一次实时接口报 `Holding.__init__() got an unexpected keyword argument 'platform'`。已停止残留进程、清理全部 `__pycache__` 后重启验证通过。

## 5. 已知技术债与风险

| 编号 | 级别 | 摘要 | 状态 |
|---|---|---|---|
| AR-20261224-1 | P1 | 信号动作文案/对象描述在 `backend/report.py` 与 `backend/web.py` 重复，`take_profit_t1` 文案已出现两套 | 已关闭（2026-12-24，`presenters.py`，复查通过） |
| AR-20261224-2 | P1 | `daily` 等任务流水线在 `backend/cli.py` 与 `backend/web.py` 各实现一遍 | 已关闭（2026-12-24，`tasks.py`，复查通过） |
| AR-20261224-3 | P2 | 测试覆盖空白：config 合并/路径、db 幂等细节、notify、fetch 失败重试、CLI 参数（交易账本/自动确认/费率/HTTP 交易流程已补 8 个用例） | 待补充其余细项 |
| AR-20261224-4 | P2 | `frontend/index.html` 单文件超 1,500 行阈值 | 已关闭（2026-12-24，v0.12 拆为 `index.html + styles.css + app.js`，渲染时内联保留单文件离线快照，D019） |
| AR-20261224-5 | P2 | 旧命令/路径文档漂移 | 已关闭 |
| AR-20261224-6 | P3 | 组合回溯为“当前持仓权重模拟”而非实际历史账户收益；XIRR 记录不足 30 天为空；备份恢复只有 CLI 没有网页恢复按钮 | 已明示口径与 UI 说明，后续按需扩展 |

其他已知限制：蛋卷无历史分位序列；部分长尾指数/NASDAQ 等主动或海外基金无对应估值指数（`tracked_index: null`）；分红导致单位净值台阶可能触发回撤误报；数据源为非官方公开接口，存在改版/限流风险；交易流水目前为**手工表单 MVP**（CSV/截图批量导入与真实脱敏流水回放尚未实现）；`config/funds.yaml` 仍作为期初持仓基线，账本不直接改写它；现金分红使成本为负时 `total_ret` 置空而不强行计算；定投自动执行写入在途买入，下一交易日净值入库后由账本自动确认（手动确认可覆盖），遇到节假日/周末跳过不自动顺延；周/月计划如果当天非交易日会跳过；网格自动复核依赖 `rule_state.strategy_grid`，首次生成锚点可能被真实库写入；个人真实交易流水、真实策略预算属于隐私数据，只存本地，不得提交或写进文档/记忆。

## 6. 待用户确认事项

1. **大类目标比例是否调整**：合并天天基金后债券、卫星超配，宽基、黄金低配，偏离原目标草案；用户尚未拍板维持原目标或改 `category_targets`。
2. **在途份额确认**：部分天天基金持仓有在途金额（其中一只全部在途、`shares=0`）；v0.8 起可在实时看板「今日操作 → 在途确认」录入实际确认金额/到账份额/确认净值，待用户核对交易确认单后自行录入（不要替用户猜份额，也不要向真实库写测试交易）。
3. **仓库可见性**：GitHub 仓库当前 public；`funds.yaml`、数据库、报告、交易流水已本地忽略；是否改 private 由用户决定。
4. **是否启用真实交易记账**：账本目前为空（期初仍来自 `funds.yaml`）；用户第一笔真实操作由用户自行在前端录入，或用户明确提供脱敏数据做回放对账。
5. **定投每日最大额度**：用户尚未在实时看板「定投计划」填写纳指/标普限购基金的每日最大额；真实库尚未创建计划。`019172` 与 `016452` 同指数是否分别定投或二选一由用户决定。
6. **逐只策略预算与触发位**：`config/strategy.yaml` 已按逐只画像/持仓逻辑/规模/限购信息与网格配置重写（本地个人配置、未提交）；具体预算、触发净值与上限由用户按实际资金与风险偏好微调，不建议未确认前替用户调整真实触发位。

## 7. 隐私红线（每次提交前必查）

- 禁止 `git add -f config/funds.yaml` 或 `config/strategy.yaml`；提交前 `git status` 确认无 `config/funds.yaml`、`config/strategy.yaml`、`data/*.db`、`data/*.db-wal`、`data/*.db-shm`、`logs/`、`reports/`、`backups/`、`*.zip`（交易流水位于本地 `txn` 表，定投计划位于 `dca_plan/dca_exec`，备份 zip 含全部个人数据，同样绝不提交）。
- 随仓库提交的 `docs/` 与 `project-memory/` 不得写入个人账户金额、成本、盈亏、平台金额、具体持仓份额/成本及个人真实交易流水；只记录结构、日期、只数、流程与不敏感的汇总状态。个人数字留在本地配置/数据库/日报中。
- 示例、测试、截图不得使用真实持仓金额；如需举例使用占位数字。

## 7. v0.10.1 技术审计修复记录（2026-12-24）

- 审计文件 `TECHNICAL_AUDIT.md` 已按用户要求处理后删除；采纳 P0/P1 与低风险 P2 加固，暂缓“建议/执行/成交三态分离、结构化信号全量重算、规则仲裁层、前端拆分”。
- 关键修复：网格仅在实际发出买入后记录 `open_levels`（无幽灵卖出），策略同档不重复喊买；DCA 写流水与 `dca_exec` 同事务 + `source_ref` 唯一索引；手动确认后原买入 `pending` 清除；未知历史基金零期初重放；`drawdown_buy` 归档清理与展示过滤、账本变化 `superseded` 重建；状态/配置校验；解析器/雷达/Web/KPI 转义加固。
- 回归测试 37 → 48 全部通过；`compileall`、前端 `node --check` 通过；真实 `load_config()`（33 持仓/6 规则）通过；示例配置 5 只虚构代码与真实 0 重叠。
- 新增技术债/保留项：`rule_state` 无 `state_version`、规则提示即推进状态未改为用户确认后推进、信号仍是事件快照、前端仍为 2,085 行单文件、旧 Git 历史可能保留原真实模板需用户自行决定是否清理。
