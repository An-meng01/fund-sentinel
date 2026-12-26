# 接口文档（API）

> 更新日期：2026-12-26
> 实现位置：`backend/web.py`（HTTP 传输）、`backend/dashboard.py`（视图数据与静态快照）、`backend/tasks.py`（任务编排）、`backend/cli.py`（命令行）
> 适用版本：v0.14.2（2026-12-26：补丁版，HTTP 接口与字段不变；修复策略触发事件回补窗口固定 260 条导致 MA250 等长周期条件预热不足、产生伪历史事件的问题——现在按触发配置动态取足预热与 90 天回补窗口，并同步修正长确认天数（如 `ma_above ma=250 days=60`）的实时评估取数。v0.14.1 补丁：`python -m backend lint` 传入 DB，新增 L12 预算口径检查——`budget_yuan` 是总成本预算，`≤ 当前有效持仓成本` 报 error（买入全被拦截）、剩余预算 < 买入触发合计报 warn；`python -m backend dossier` 的份额/成本统一取叠加流水后的有效持仓，并在第 5 节写明预算口径与执行口径/人工闸门限制。v0.14.0 基础：`strategies[]` 新增研究字段 `rule_family / evidence / invalidation / review_triggers / as_of`；`triggers[]` 新增 `lookback / pct / extreme_nav / metric_pct`，`days` 对非均线条件为 `null`；`kind` 词表扩展为 `nav_above / nav_below / ma_above / ma_below / drawdown_below / rebound_above`；触发事件字段新增 `lookback / pct`；新增 CLI 命令 `python -m backend dossier <code> [--all] [--out DIR] [--stdout]` 与 `python -m backend lint [--json]`，不新增 HTTP 路由；v0.13.2/触发事件回补字段沿用）
> 前端源码：`frontend/index.html`（骨架）+ `frontend/styles.css` + `frontend/app.js`，`/` 返回三者内联后的单页 HTML。

## 1. HTTP 服务

### 1.1 基本信息

- 启动：`python -m backend serve [--host 127.0.0.1] [--port 8765] [--no-open]`
- 默认地址：`http://127.0.0.1:8765/`
- 仅监听本机回环地址，无鉴权、无 CORS 头（个人本地工具，不对外暴露；不要绑定到 `0.0.0.0` 以外的公网网卡）。
- 编码：UTF-8；响应头 `Cache-Control: no-store`。
- 并发：`ThreadingHTTPServer` 处理连接，所有写库任务在进程内由 `tasks._TASK_LOCK` 串行执行。
- 通用 JSON 包裹：
  - 成功：`{"ok": true, ...}`
  - 失败：`{"ok": false, "message": "中文错误原因"}`

### 1.2 接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` 或 `/index.html` | 返回注入 boot 占位符的前端单页 `frontend/index.html`（CSS/JS 内联） |
| GET | `/favicon.ico` | 204 No Content |
| GET | `/api/overview` | 看板总览数据（实时组装，含最近 30 笔操作记录 `transactions`、数据状态 `data_status`、分析 `analytics`；组装前幂等回补最近 90 天策略触发事件） |
| GET | `/api/nav?code=<基金代码>&days=<N>` | 单只基金近 N 个交易日净值序列 |
| GET | `/api/transactions?limit=<N>` | 最近交易流水（默认 30，范围 1~500） |
| POST | `/api/transactions` | 记录一笔操作，写入账本并自动刷新规则信号、日报与看板 |
| DELETE | `/api/transactions/<id>` | 撤销（作废）一笔操作并自动刷新分析 |
| GET | `/api/dca-plans` | 定投计划列表（含累计执行次数/金额、下次起算日 `active_from`） |
| POST | `/api/dca-plans` | 新建定投计划（当天不补写，从次日起自动执行） |
| PATCH | `/api/dca-plans/<id>` | 修改金额/频率/截止日期/备注，或暂停/恢复（`enabled`） |
| DELETE | `/api/dca-plans/<id>` | 停用定投计划（软停用，保留历史执行与流水） |
| POST | `/api/strategy/reset-anchor` | 人工重设某只网格基金的锚点（受下跌/高估值保护，保留历史） |
| GET | `/api/backup` | 创建并下载备份 zip（SQLite 一致性快照 + 本地配置 + manifest；含个人数据） |
| POST | `/api/run` | 触发后台任务（`update` / `dca` / `check` / `report` / `daily`） |
| 其他 | 任意未知路径 | 404 `{"ok": false, "message": "not found"}` |

### 1.3 GET `/api/overview`

> 唯一带幂等写入的 GET：读取配置与数据库后先调用 `strategy.sync_trigger_events(db, cfg)`，把最近 90 个自然日内确实发生过但尚未落库的自定义策略触发日补记到 `strategy_trigger_event`（只新增事件，不改净值/交易/信号，不把旧触发变成当日追买建议）。重复请求不会产生重复事件。

成功响应 `200`（以下为**结构示例，数值均为占位，数组为节选**，不代表真实账户）：

```json
{
  "ok": true,
  "data": {
    "live": true,
    "generated_at": "2026-01-02 21:30:00",
    "dates": {"nav": "2026-01-02", "eva": "2026-01-02", "report": "2026-01-02"},
    "missing_nav": [],
    "total": {
      "value": 10000.0, "cost": 10500.0, "pnl": -500.0, "ret": -0.0476,
      "count": 2, "signal_count": 1, "in_transit": 100.0
    },
    "platforms": [
      {"key": "alipay", "label": "支付宝", "value": 8000.0, "cost": 8400.0, "pnl": -400.0, "count": 1},
      {"key": "tiantian", "label": "天天基金", "value": 2000.0, "cost": 2100.0, "pnl": -100.0, "count": 1}
    ],
    "categories": [
      {"key": "bond", "label": "债券", "value": 10000.0, "weight": 1.0, "target": 0.40,
       "deviation": 0.60, "status": "超配", "pnl": -500.0}
    ],
    "positions": [
      {"code": "000001", "name": "示例基金A", "category": "bond", "label": "债券",
       "fund_type": "bond", "fund_type_label": "债基", "fund_subtype_label": "",
       "shares": 100.0, "cost": 900.0, "unit": 1.0, "nav_date": "2026-01-02", "daily_pct": 0.001,
       "market_value": 200.0, "pnl": -700.0, "ret": -0.7778, "weight": 0.02,
       "platform": "tiantian", "platform_label": "天天基金", "in_transit": 100.0,
       "tracked_index": null, "index_proxy": false}
    ],
    "signals": [
      {"rule_id": "rebalance", "rule_name": "大类再平衡", "action": "rebalance_sell",
       "action_label": "减仓/停止加仓", "date": "2026-01-02", "fund_code": "cat:bond",
       "object": "债券（大类）", "message": "【债券】当前 ..."}
    ],
    "dca": [
      {"index": "SH000300", "index_name": "沪深300", "fund_code": "000001", "fund_name": "示例基金A",
       "proxy": false, "pe_pct": 0.575, "pb_pct": 0.40, "score": 0.4875, "eva_type": "mid", "mult": 1.0, "label": "综合分30%~70% · 标准 1.0x"}
    ],
    "dca_plans": [
      {"id": 1, "code": "000004", "name": "示例限额基金", "platform": "alipay", "platform_label": "支付宝",
       "amount": 100.0, "frequency": "daily", "frequency_label": "每交易日", "schedule_label": "每个交易日",
       "weekdays_only": true, "start_date": "2026-01-01", "active_from": "2026-01-02", "end_date": null,
       "enabled": true, "note": "每日限额定投", "exec_count": 3, "invested_amount": 300.0,
       "last_exec_date": "2026-01-05", "created_at": "2026-01-01 20:00:00", "updated_at": "2026-01-01 20:00:00"}
    ],
    "strategies": [
      {"code": "000002", "name": "示例网格基金", "category": "a_satellite", "category_label": "A股卫星",
       "fund_type": "index", "fund_type_label": "指数基金", "fund_subtype_label": "",
       "platform": "alipay", "platform_label": "支付宝", "role": "grid", "role_label": "卫星网格",
       "strategy_name": "慢网格（锚点 P0 + 三档）", "action_kind": "buy", "action": "第1档买入",
       "amount_yuan": 100.0, "amount_pct": 0.01, "reason": "……", "detail": "……",
       "buy_rule": "……", "sell_rule": "……", "exit_rule": "……",
       "profile": "……", "thesis": "……", "indicators": ["MA60", "回撤"],
       "triggers": [{"idx": 0, "trigger_key": "buy:nav_below:nav=0.9000", "side": "buy", "kind": "nav_below", "label": "回踩 0.90 买入",
                      "ma": null, "days": null, "nav": 0.90, "threshold_nav": 0.90,
                      "current_nav": 0.90, "distance_pct": 0.0, "triggered": true, "status": "已触发",
                      "ratio": null, "amount_yuan": 100.0, "raw_amount_yuan": 100.0,
                      "budget_limited": false, "budget_blocked": false,
                      "plan_text": "净值回落到 0.9000（还需下跌 0.00%） → 买入约 100.00 元",
                      "last_triggered_date": "2026-01-05", "last_triggered_today": true, "event_count": 1,
                      "events": [{"id": 1, "trigger_key": "buy:nav_below:nav=0.9000", "triggered_date": "2026-01-05",
                                  "label": "回踩 0.90 买入", "side": "buy", "kind": "nav_below", "ma": null, "days": null,
                                  "nav": 0.90, "threshold_nav": 0.90, "raw_amount_yuan": 100.0, "ratio": null,
                                  "created_at": "2026-01-05 21:20:03", "is_today": true}],
                      "last_event": {"id": 1, "triggered_date": "2026-01-05", "label": "回踩 0.90 买入", "is_today": true, "nav": 0.90, "threshold_nav": 0.90, "raw_amount_yuan": 100.0, "ratio": null}}],
       "trigger_events": [{"id": 1, "triggered_date": "2026-01-05", "label": "回踩 0.90 买入", "is_today": true}],
       "trigger_event_count": 1,
       "position_alert": null,
       "strategy_budget_yuan": 500.0, "budget_used_yuan": 100.0, "budget_remaining_yuan": 400.0,
       "budget_basis": "cost", "weight": 0.02, "group_weight": 0.02, "max_weight": 0.05,
       "vol": 0.21, "drawdown_250": -0.18, "nav": 0.90, "nav_date": "2026-01-05",
       "anchor": {"p0": 1.0, "date": "2026-01-02", "step": 0.10, "next_review": "2026-07-01",
                  "history": [{"date": "2026-01-02", "anchor": 1.0, "reason": "initial"}]},
       "levels": [{"level": 1, "nav": 0.90, "sell_nav": 1.0, "drop_pct": 0.10, "ratio": 0.2, "amount_yuan": 100.0,
                   "amount_pct": 0.01, "status": "等待"}],
       "grid_open_levels": [], "grid_budget": 500.0, "dca": null, "valuation": null,
       "what_if": {"actionable": true, "delta_pct": 0.01, "weight_before": 0.02, "weight_after": 0.03,
                   "group_weight_before": 0.02, "group_weight_after": 0.03, "max_weight": 0.05,
                   "cap_room_after": 0.02, "budget_remaining_before": 400.0,
                   "budget_remaining_after": 300.0, "will_exceed_cap": false},
       "category_overweight": false, "category_underweight": false}
    ],
    "strategy_summary": {
      "counts": {"buy": 0, "sell": 0, "dca": 1, "review": 0, "pause": 0, "hold": 1},
      "suggested_buy_yuan": 0.0, "suggested_sell_yuan": 0.0
    },
    "radar": [
      {"index_code": "TEST001", "name": "示例指数", "pe": 18.0, "pb": 1.4,
       "pe_pct": 0.01, "pb_pct": 0.05, "dividend_yield": 0.02,
       "eva_type": "low", "eva_label": "低估", "is_tracked": false}
    ],
    "thresholds": {"low": 0.30, "high": 0.70, "band": 0.05},
    "transactions": [
      {"id": 1, "date": "2026-01-02", "code": "000001", "name": "示例基金A",
       "platform": "alipay", "platform_label": "支付宝", "kind": "buy", "kind_label": "加仓/买入",
       "amount": 100.0, "shares": 0.0, "price": null, "fee_rate": 0.0, "fee": 0.0,
       "note": "定投扣款", "realized_pnl": null, "pending": true,
       "auto_confirmed": false, "confirm_nav": null, "confirm_nav_date": null,
       "created_at": "2026-01-02 21:30:00"}
    ],
    "data_status": {
      "overall": "ok", "as_of": "2026-01-02",
      "items": [{"key": "nav", "label": "净值", "value": "2026-01-02", "status": "ok", "detail": "2/2 只新鲜"}],
      "issues": [{"level": "info", "key": "no_backup", "title": "尚未创建备份", "detail": "……"}]
    },
    "analytics": {
      "as_of": "2026-01-02",
      "method": {"curve": "……", "annualized": "……", "xirr": "……", "health": "……"},
      "periods": {
        "6m": {"available": true, "label": "近6个月", "lookback_days": 183,
               "cum_return": 0.01, "annualized_return": 0.02, "volatility": 0.10,
               "max_drawdown": -0.05, "sharpe": 0.1, "calmar": 0.4,
               "curve": [{"d": "2026-01-02", "v": 1.01}]},
        "1y": {"available": false, "reason": "历史净值不足，无法计算该窗口", "label": "近1年", "lookback_days": 365, "curve": []},
        "3y": {"available": false, "reason": "历史净值不足，无法计算该窗口", "label": "近3年", "lookback_days": 1095, "curve": []}
      },
      "account": {"total_value": 10000.0, "total_cost": 10500.0, "total_pnl": -500.0, "holding_return": -0.0476,
                  "realized_pnl": 0.0, "txn_count": 1, "xirr": null, "xirr_reason": "账本记录仅 0 天，不足 30 天不计算年化", "xirr_days": 0},
      "concentration": {"top1": 0.5, "top5": 1.0, "hhi": 0.5, "effective_n": 2.0, "top": [], "families": [],
                        "families_duplicated": [], "tiny_count": 0, "tiny_weight": 0.0, "platforms": [], "categories": []},
      "health": {"overall_score": 92, "tier": "excellent", "tier_label": "优秀", "headline": "……",
                 "dimensions": [{"key": "allocation", "name": "配置分散", "score": 84, "status": "warning", "summary": "……", "items": []}],
                 "weights": {"allocation": 0.3, "risk": 0.3, "liquidity": 0.2, "discipline": 0.2},
                 "flags": [], "observations": [], "disclaimer": "……"},
      "data_status": {"overall": "ok"},
      "risk_asset_weight": 0.5
    },
    "disclaimer": "……"
  }
}
```

字段说明：

注：`data_status / analytics` 上方为节选示例，完整结构分别见 `backend/status.py: build_data_status` 与 `backend/analytics.py: build_analytics`。

| 字段 | 含义 |
|---|---|
| `live` | 实时服务为 `true`；静态快照内嵌数据为 `false` |
| `generated_at` | 数据组装时间（本地时间） |
| `dates.nav / eva / report` | 最新净值日 / 最新估值日 / 报告日期（默认取最新净值日） |
| `missing_nav` | 无任何净值记录的持仓基金代码列表 |
| `total` | 全账户：市值 `value`、持仓成本 `cost`（含在途，按账本重放后的剩余成本）、浮盈亏 `pnl`、收益率 `ret`（小数，成本 ≤ 0 时为 `null`）、持仓只数、当日信号数、在途金额 `in_transit` |
| `platforms[]` | 按平台聚合，按市值降序：`key / label / value / cost / pnl / count` |
| `categories[]` | 大类配置：当前市值/占比/目标占比/偏离/状态（超配/低配/均衡/未设目标）/盈亏；偏离超过 `thresholds.band`（默认 0.05）才判超配/低配 |
| `positions[]` | 持仓明细（按估算市值降序）；`market_value` 含 `in_transit`；无净值时 `market_value/pnl/ret` 可能为 `null`；`shares` 为已确认份额，不含在途；`fund_type` 为统一基金类型（`bond` 债基 / `index` 指数基金（含指数增强） / `active` 主动基金 / `gold` 黄金与商品），另含 `fund_type_label` 与 `fund_subtype_label`（如“指数增强”）；分类按大类与基金名称判断，不把只配置了 `tracked_index` 代理估值的主动基金误判为指数基金 |
| `signals[]` | 当日信号（最新在前，最多 50 条）：规则 ID/中文名、动作码/中文标签、对象（基金 `名称（代码）` 或 `大类名称（大类）`）、完整提示；`rule_name / action_label / object` 由 `backend/presenters.py` 统一生成（`take_profit_tN` → `分批止盈（第 N 档）`） |
| `dca[]` | `valuation_dca.bindings` 中每个指数对应的定投倍数行；`score` 为 PE/PB 综合分（`pe_pct`、`pb_pct` 的平均，缺一个时用另一个）；无估值时 `score=null, mult=null, label="暂无估值"`；`proxy=true` 表示代理指数 |
| `dca_plans[]` | 定投计划（含已停用）；`active_from` 为首次自动执行起算日（登记次日与 `start_date` 较晚者；恢复后重置为恢复次日）；`exec_count/invested_amount` 只统计未撤销流水；`last_exec_date` 为最近一次有效执行日（无则为 `null`） |
| `strategies[]` | 逐只策略建议（按动作优先级 sell→buy→dca→review→pause→hold 排序）：`code/name/category/fund_type/fund_type_label/fund_subtype_label/role/role_label/strategy_name/action_kind/action/amount_yuan/amount_pct/reason/detail/buy_rule/sell_rule/exit_rule/profile/thesis/indicators/rule_family/evidence/invalidation/review_triggers/as_of/triggers/position_alert/strategy_budget_yuan/budget_used_yuan/budget_remaining_yuan/budget_basis/weight/group_weight/max_weight/vol/drawdown_250/nav/nav_date/anchor/levels/grid_open_levels/grid_budget/dca/valuation/what_if/category_overweight/category_underweight`；`position_alert`（v0.13.2）在有 `max_weight` 且同基金合并仓位超限时为 `{over_cap, max_weight, group_weight, excess_weight, trim_amount_yuan, text}`，否则 `null`；它只是独立仓位提醒，不覆盖主动作、不阻断本基金自身买卖计划，也不等于减仓指令；`anchor` 为 `{p0, date, step, next_review, history}`（无网格为 `null`）；`levels[]` 每档 `{level, nav, sell_nav, drop_pct, ratio, amount_yuan, amount_pct, status}`（`status` 为中文状态如 等待/已进入；`sell_nav` 为对应档位买入后反弹一格的卖出参考线 `round(P0×(1−step×(level−1)), 4)`）；`grid_open_levels` 为尚未卖出的已触发档位编号数组（无网格为 `[]`）；`dca` 为启用中的定投计划摘要（日投/月投折算与计划数）或无则 `null`；`triggers[]` 每项为自定义条件状态：`idx/trigger_key/side/kind/label/ma/days/nav/threshold_nav/current_nav/distance_pct/triggered/status/ratio/amount_yuan/raw_amount_yuan/budget_limited/budget_blocked/plan_text/events/event_count/last_event/last_triggered_date/last_triggered_today`，v0.14.0 新增 `lookback/pct/extreme_nav/metric_pct`（`kind=drawdown_below/rebound_above` 时为回看交易日数、阈值小数、近 lookback 日高点/低点、当前回撤/反弹幅度；其余条件为 `null`；`days` 仅对 `ma_above/ma_below` 有值）；`plan_text` 为可执行中文描述，含触发价/均线、距现价幅度与金额说明；`trigger_key` 为条件稳定身份（如 `buy:ma_above:ma=20:days=3`）；`events` 为该条件最近 5 条已落库触发事件，`last_event` 为最近一条；`last_triggered_date` 为最近触发确认日；`last_triggered_today=true` 表示触发日等于该基金最新净值日（此时才会产生当日买卖动作）；若触发日早于最新净值日则只作为“历史触发（已过当时买点，不追）”展示，不改变 `action_kind`；`strategies[]` 另含 `trigger_events`（该基金最近 10 条触发事件，倒序，含 `is_today` 标记）与 `trigger_event_count`（全部已记录事件数）；`budget_basis` 为 `cost`（配置了 `budget_yuan`，按持仓成本占用）或 `none`（未配置；不再用 `max_weight` 推导预算，`strategy_budget_yuan/budget_remaining_yuan` 为 `null`、买入触发不因仓位上限被截断）；`max_weight` 仅用于生成 `position_alert`；`what_if` 为执行后模拟（`actionable/delta_pct/weight_before/weight_after/group_weight_before/group_weight_after/max_weight/cap_room_after/budget_remaining_before/budget_remaining_after/will_exceed_cap`，总资产为 0 时为 `null`；未配置预算时预算字段为 `null`） |
| `data_status` | 数据状态（v0.12）：`overall`（`ok/warn/stale/empty`）、`as_of`、`items[]`（顶部状态条：`key/label/value/status/detail`）、`issues[]`（`level/error|warn|info`、`key/title/detail`）及净值/估值/任务/待确认/备份明细；与 `analytics.data_status` 同源 |
| `analytics` | 组合分析（v0.12，纯只读）：`as_of / method / periods{6m,1y,3y} / account / concentration / health / data_status / risk_asset_weight`；`periods.*` 含 `available/reason/start/end/trading_days/calendar_days/cum_return/annualized_return/volatility/max_drawdown/max_drawdown_peak/max_drawdown_trough/sharpe/calmar/best_day/worst_day/curve[{d,v}]/weight_coverage`；`health` 含 `overall_score/tier/tier_label/headline/dimensions[{key,name,score,status,summary,items[{level,title,detail,deduction,key}]}]/weights/flags/observations/disclaimer` |
| `valuation`（行内） | 估值定投倍数章节/策略的估值信息：`index, index_name, pe_pct, pb_pct, composite`（综合分）, `mult, label`；无对应指数为 `null` |
| `strategy_summary` | 逐只策略动作计数与建议买入/卖出金额合计（元） |
| `radar[]` | 全部指数估值按 `pe_pct` 升序（最多 500 条用于前端过滤），`is_tracked` 表示与某只持仓的 `tracked_index` 关联 |
| `thresholds` | `low` / `high` 估值分位阈值、`band` 再平衡偏离带 |
| `disclaimer` | `settings.report.disclaimer` 免责声明文本 |
| `transactions[]` | 最近操作记录（默认最多 30 笔，按 `(date, id)` 倒序）；字段见 1.6；持仓数值已按账本重算 |

错误：读取配置/数据库失败 → `500 {"ok": false, "message": "<异常信息>"}`。

### 1.4 GET `/api/nav`

查询参数：

| 参数 | 必填 | 说明 |
|---|---|---|
| `code` | 是 | 基金代码，必须存在于 `config/funds.yaml` 的持仓中 |
| `days` | 否 | 返回最近多少个交易日，默认 250；服务端钳制到 `[20, 4000]`；非法数字按 250 处理 |

成功 `200`：

```json
{
  "ok": true,
  "code": "013309",
  "series": [
    {"d": "2026-01-02", "u": 1.0123, "p": 0.01}
  ]
}
```

- `series` 按日期升序，只包含 `unit` 非空的记录；`p` 为日涨跌小数（缺失为 `null`）。
- 基金不在持仓中 → `404 {"ok": false, "message": "未找到该基金"}`。

### 1.5 POST `/api/run`

请求头 `Content-Type: application/json`，请求体：

```json
{"task": "update"}
```

| `task` | 行为（成功后都会刷新 `reports/dashboard.html`） | 成功 `message` 示例 |
|---|---|---|
| `update` | 抓取全部持仓净值 + 指数估值，写库 | `净值成功 33 只、失败 0 只；指数估值 63 个（耗时 42.1 秒）` |
| `dca` | 执行所有启用中计划在最新净值日到期的定投，写入在途买入流水并刷新分析 | `定投计划：执行 2 笔、金额 200.00 元` |
| `check` | 以最新快照日期跑六类规则写信号 | `2026-12-23 触发 0 条新信号` |
| `report` | 生成当日 Markdown 日报 + 刷新快照 | `报告与看板快照已生成：daily-2026-12-23.md` |
| `daily` | update → dca → check → report → 刷新快照 → push（飞书，若启用） | `更新完成：净值 33/33 只，估值 63 个，定投 2 笔，新信号 0 条，daily-2026-12-23.md` |

- 成功：`200 {"ok": true, "message": "..."}`。
- 未知任务：`400 {"ok": false, "message": "未知任务：xxx"}`。
- 请求体非法 JSON/非 UTF-8：`400 {"ok": false, "message": "请求格式错误：..."}`。
- 执行异常：`500 {"ok": false, "message": "任务执行失败：..."}`。
- 注意：`daily/update` 涉及外网，可能耗时数十秒；请求为同步阻塞，同一时间只允许一个任务执行（其余等待锁）。

### 1.6 GET `/api/transactions`

查询参数 `limit`：可选，默认 30，服务端钳制到 `[1, 500]`；非法数字按 30 处理。

成功 `200`：

```json
{
  "ok": true,
  "transactions": [
    {"id": 7, "date": "2026-01-02", "code": "000001", "name": "示例基金A",
     "platform": "alipay", "platform_label": "支付宝", "kind": "sell", "kind_label": "止盈/卖出",
     "amount": 120.0, "shares": 40.3877, "price": 1.238, "fee_rate": 0.0, "fee": 0.0,
     "note": "", "realized_pnl": 16.0, "pending": false,
     "auto_confirmed": true, "confirm_nav": 1.238, "confirm_nav_date": "2026-01-02",
     "created_at": "2026-01-02 21:31:00"}
  ]
}
```

- `kind`：`buy` 加仓/买入、`confirm` 在途确认、`sell` 止盈/卖出、`dividend` 现金分红、`reinvest` 红利再投。
- `pending=true` 表示加仓尚未确认份额、金额仍在途（今天买入、净值未出或手动确认覆盖前）；`auto_confirmed=true` 表示该买入日期早于今天，系统按 `confirm_nav_date` 当日净值 `confirm_nav` 自动确认了 `shares`（原始流水仍为未确认，数据库不重写）。
- `fee_rate` 为小数申购费率，`fee` 为按外扣法折算的申购费（仅 `buy`，默认 0）。
- `realized_pnl` 仅卖出流水可能有值（按移动加权平均成本计算），其余为 `null`。
- 已撤销（`voided=1`）的记录不返回。

### 1.7 POST `/api/transactions`

请求体（`Content-Type: application/json`）：

```json
{
  "code": "000001",
  "kind": "buy",
  "date": "2026-01-02",
  "amount": 120.0,
  "shares": 100.0,
  "price": null,
  "fee_rate": 0.0015,
  "note": "测试加仓"
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `code` | 是 | 必须存在于 `config/funds.yaml` 的持仓 |
| `kind` | 是 | `buy / confirm / sell / dividend / reinvest` |
| `date` | 否 | `YYYY-MM-DD`，默认今天；不得晚于今天。按**交易申请日 T** 填写（交易日 15:00 后下单请记下一交易日）；date 早于今天且净值已入库时自动确认份额 |
| `amount` | 视类型 | 四舍五入到 2 位；`buy/confirm/dividend` 必须 > 0；`sell` 可选（实际到手金额）；`reinvest` 可选（配合 `price` 估算份额） |
| `shares` | 视类型 | 四舍五入到 4 位（卖出/重投/确认后重放取 6 位）；`sell/reinvest` 必须 > 0（或提供金额+净值）；`buy` 留空且未提供 `price` 时为未确认（今天在途，早于今天则按净值自动确认）；`dividend` 应留空 |
| `price` | 否 | 确认净值，若填必须 > 0；用于 `buy/confirm/reinvest` 在未填份额时按 `净申购金额 ÷ price`（confirm/reinvest 按 `amount ÷ price`）估算份额 |
| `fee_rate` | 否 | 小数申购费率，默认 0，范围 `[0, 1)`；仅 `buy` 生效，例如 `0.0015` 表示 0.15%；按外扣法 `净申购金额 = amount / (1 + fee_rate)` 估算份额 |
| `note` | 否 | 备注文本，最长 200 字 |

各类型口径：

- `buy`：`amount` 为实付（含费），成本按实付计入；填 `shares`（或 `amount + price`）→ 立即确认份额；份额与净值均留空且 `date < today` 时，若净值表能查到 T 日或之后首个有效单位净值（不晚于今天；非交易日顺延，QDII 净值未出则继续在途），自动按 `amount / (1 + fee_rate) / 净值` 确认份额；`date == today` 时始终记在途。
- `confirm`：`amount` 为本次确认的在途金额，不能超过当前在途余额（容差 0.01，超过时归一到在途余额）；`shares` 为到账份额（未填可用 `amount ÷ price` 估算）；在途减少、份额增加，成本不变。手动确认按时间顺序优先消耗未确认买入批次，被手动确认触及的批次不再自动确认，避免重复计份额。
- `sell`：只能卖已确认份额（含自动确认份额）；按移动加权平均成本减少成本（`cost -= shares × avg`），卖光后 `shares=0`、`cost=in_transit`；`amount` 可选，提供时计算 `realized_pnl = amount - shares × avg`。
- `dividend`：`cost -= amount`（允许为负），份额不变。
- `reinvest`：份额增加，成本不变。

成功 `200`：

```json
{
  "ok": true,
  "message": "2026-01-02 示例基金A（000001）加仓/买入：实付 120.00 元，确认 100.0000 份；新信号 0 条，日报与看板已刷新",
  "transaction": {"id": 8, "date": "2026-01-02", "code": "000001", "kind": "buy", "amount": 120.0, "shares": 100.0, "pending": false, "...": "同 1.6 字段"},
  "holding": {"code": "000001", "shares": 200.0, "cost": 220.0, "in_transit": 0.0},
  "refresh": {"new_signals": 0, "signal_date": "2026-01-02", "report": "daily-2026-01-02.md", "dashboard": "dashboard.html"}
}
```

- 写入后自动执行：`run_check` → `run_report` → `write_dashboard_static`（不联网抓净值）；与 `/api/run` 共用 `tasks._TASK_LOCK` 串行写库。
- 业务校验失败（未知基金/类型、负数、超卖、确认金额超过在途、日期非法等）→ `400 {"ok": false, "message": "<中文原因>"}`，不写库。
- 请求体非法 JSON/非对象 → `400`；内部异常 → `500 {"ok": false, "message": "保存操作失败：..."}`。
- 写入前会完整重放现有流水+新流水做一致性校验；插入后自检失败会删除该条回滚。

### 1.8 DELETE `/api/transactions/<id>`

- 撤销一笔有效流水（数据库置 `voided=1`，保留审计痕迹），随后自动执行 `run_check → run_report → write_dashboard_static`。
- 成功 `200`：

```json
{
  "ok": true,
  "message": "已撤销操作 #8（2026-01-02 000001 加仓/买入）；新信号 0 条，日报与看板已刷新",
  "voided": {"id": 8, "code": "000001", "kind": "buy", "date": "2026-01-02"},
  "holding": {"code": "000001", "shares": 100.0, "cost": 100.0, "in_transit": 0.0},
  "refresh": {"new_signals": 0, "signal_date": "2026-01-02", "report": "daily-2026-01-02.md", "dashboard": "dashboard.html"}
}
```

- 撤销前会模拟重放剩余流水；若撤销会导致后续卖出超卖或在途确认金额不足，返回 `400`（如 `无法撤销：撤销后会导致后续交易份额不足（...）`），且不修改数据。
- 记录不存在/已撤销 → `400`；编号非正整数 → `400 {"ok": false, "message": "无效的操作记录编号"}`；内部异常 → `500`。

### 1.9 GET `/api/dca-plans`

返回 `200 {"ok": true, "plans": [...]}`，字段与 `GET /api/overview` 的 `dca_plans[]` 相同；包含已停用计划（按 `enabled DESC, id DESC`）。

### 1.10 POST `/api/dca-plans`

请求体：

```json
{
  "code": "000004",
  "amount": 100.0,
  "frequency": "daily",
  "weekdays_only": true,
  "start_date": "2026-01-01",
  "end_date": null,
  "note": "每日限额定投"
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `code` | 是 | 持仓基金代码；同一基金同时最多一个启用计划（重复返回 400） |
| `amount` | 是 | 每次定投金额（元，`> 0`，≤ 1,000,000，四舍五入 2 位） |
| `frequency` | 否 | `daily`（默认）/ `weekly` / `monthly` |
| `weekdays_only` | 否 | 默认 `true`；周计划选周六/日会被拒绝；非交易日跳过不自动顺延 |
| `day_of_week` | weekly 必填 | `0=周一` … `6=周日` |
| `day_of_month` | monthly 必填 | `1~28` |
| `start_date` | 否 | 默认今天；不能早于今天（历史定投用「今日操作」补记） |
| `end_date` | 否 | 可空；不能早于 `start_date` |
| `note` | 否 | 最长 200 字 |

- 登记当天**不会补写**：`active_from = max(start_date, 明天)`，避免与当天已手工买入重复；
- 成功 `200`：`{"ok": true, "message": "已登记定投计划 #1：…", "plan": {...}, "refresh": {...}}`；校验失败 `400`；写入后自动刷新规则、日报与静态看板。

### 1.11 PATCH `/api/dca-plans/<id>` 与 DELETE `/api/dca-plans/<id>`

- PATCH 请求体可含 `amount`、`frequency`/`day_of_week`/`day_of_month`/`weekdays_only`、`end_date`、`note`、`enabled`（`true` 恢复 / `false` 暂停）；开始日期不可改；暂停后重新启用 `active_from` 设为次日，不补暂停期间；空更新返回 `400 {"ok": false, "message": "没有可更新的字段"}`。
- DELETE 为软停用（`enabled=0`），不删除历史执行与流水；对已停用计划再次 DELETE 返回 `400`。
- 成功 `200 {"ok": true, "message": "...", "plan": {...}, "refresh": {...}}`；计划不存在/参数非法 `400`。

### 1.12 POST `/api/strategy/reset-anchor`

请求体 `{"code": "000002"}`。人工重设逐只网格基金的锚点为当前最新净值（重新取整轮网格）：

- 仍受保护：处于明显下跌（最新净值低于 `P0×(1+0.5s)`）或估值综合分 ≥ 70% 时返回 `400`；
- 非网格角色（如 `dca_limited` / `bond` / `active`）或网格预算为 0 的基金返回 `400`；
- 成功 `200`：`{"ok": true, "message": "...", "anchor": {"code", "old_anchor", "new_anchor", "date", "step"}, "refresh": {...}}`，旧锚点与变更历史保留在 `rule_state.strategy_grid.history`，未平仓档位清空并触发重算。

### 1.13 GET `/api/backup`（v0.12）

创建并下载备份。无请求参数，不需要请求体：

- 成功 `200`：响应体为 zip 二进制，`Content-Type: application/zip`，`Content-Disposition: attachment; filename="fund-sentinel-YYYYMMDD-HHMMSS.zip"`；同时在 `backups/` 下保留同一份 zip。
- 备份内容：`manifest.json`（格式/版本/app 版本/创建时间/label/文件大小与 sha256/表计数）、`data/fundmon.db`（SQLite 一致性快照）、`config/{funds,strategy,rules,settings}.yaml`（存在则打包）。
- 失败 `500 {"ok": false, "message": "备份失败：..."}`（如数据库不存在或一致性检查失败）。
- 备份包含个人持仓与交易数据，不要提交或公开分享；恢复请使用 CLI `python -m backend restore <zip> --yes`。

## 2. 离线静态快照

`python -m backend dashboard`（或 `daily` / Web 触发任务）会调用 `backend/dashboard.py` 的 `write_dashboard_static`，把 `build_dashboard_data(include_nav=True)` 的结果序列化，交给 `render_dashboard` 把 `frontend/styles.css`、`frontend/app.js` 内联进 `frontend/index.html` 并替换 `__BOOT_DATA__`，写入 `reports/dashboard.html`：

- 数据中 `live=false`，额外包含 `nav_series`：`{ "<code>": [{"d": date, "u": unit, "p": daily_pct}, ...] }`，每只基金最近 250 条。
- 静态快照没有后端进程：页面上的任务按钮、「今日操作」「定投计划」卡片与分析页「下载备份」按钮均隐藏（前端依据 `live=false` 判断）；离线时不会调用 API。分析页（体检/回溯/集中度/数据状态）与基金详情页（`#/fund/<code>`，走势取 boot `nav_series[code]`）仍可查看；快照数据中仍包含 `transactions`（最近流水）字段，仅随数据序列化，不在离线页展示写入口。
- 输出是单文件 HTML（CSS/JS 已内联），不依赖 `frontend/` 下的独立文件；`reports/` 已忽略，不入库。

## 3. 命令行接口（CLI）

入口：`python -m backend <command>`（等价于 `python -m backend.cli`；`pip install -e .` 后也可用 `fundmon` 控制台脚本）。全局参数：`--root <dir>` 指定项目根目录（默认仓库根目录），`--version`。

| 命令 | 参数 | 作用 | 退出码 |
|---|---|---|---|
| `update` | — | 抓取全部持仓净值 + 估值快照，写库并记 `run_log` | 有基金成功或估值成功 0；全失败 1 |
| `check` | `--date YYYY-MM-DD`（默认最新净值日） | 跑规则引擎，写入新信号并打印 | 0 |
| `report` | `--date YYYY-MM-DD` | 生成 `reports/daily-<date>.md` | 0 |
| `radar` | `--top N`、`--low` | 打印全市场低位指数（`--low` 只看低于 `valuation.low_percentile`，最多 20 条） | 0 |
| `push` | `--date YYYY-MM-DD` | 推送当日信号到飞书 | `sent`/`skipped` 为 0，否则 1 |
| `dca` | — | 执行所有启用中计划在最新净值日到期的定投并刷新分析 | 0 |
| `daily` | — | update → dca → check → report → 保存静态看板 → push | 0 |
| `serve` | `--host`（默认 `127.0.0.1`）、`--port`（默认 8765）、`--no-open` | 启动本地看板服务；端口占用打印中文提示 | 启动失败 1 |
| `dashboard` | — | 只生成 `reports/dashboard.html` 离线快照 | 0 |
| `status` | — | 打印版本、数据库大小、持仓/净值/估值/信号数量、总市值盈亏、推送配置 | 0 |
| `backup` | `--out PATH`（可选，默认 `backups/fund-sentinel-时间戳.zip`） | 创建数据库+配置备份 zip 并打印路径/大小 | 失败 1 |
| `restore` | `<zip>`、`--yes`（必须显式确认） | 校验备份→自动创建 `pre-restore` 备份→原子恢复数据库与配置 | 缺少 `--yes` 或校验失败 1 |

## 4. 契约维护约定

- 修改任何 HTTP 字段、状态码、CLI 参数或默认行为时，必须同步更新本文件与 `docs/ARCHITECTURE.md`、`frontend/` 使用方，并补/改 `tests/` 中的接口测试。
- 前端 `frontend/index.html` 与后端之间只通过上述 JSON 字段和 `__BOOT_DATA__` 通信；新增字段须在此登记，禁止依赖未文档化的隐式结构。
- API 无版本前缀（本地单机工具）；若未来拆分为独立前后端服务，再引入 `/api/v1` 与鉴权（见 `DECISIONS.md` D004）。