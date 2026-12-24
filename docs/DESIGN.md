# 基金哨兵 · 设计说明

## 1. 目标与非目标

**目标**：给一个持有 20~40 只公募基金的个人投资者，提供一套完全本地、可读可改、每天自动运行的"估值 → 规则 → 提示 → 报告"流水线，解决三个具体问题：

1. 每天不用手动翻十几只基金的净值，自动算出市值、盈亏和配置偏离；
2. 把"低估值多投、高估值少投、赚到了分批止盈、某类太重要减"这些朴素原则固化成规则，避免情绪化追涨杀跌；
3. 每天自动给出"当前处于低位的指数清单"，供挑选新的定投方向时参考。

**非目标**：

- 不连接支付宝/券商账户，不自动下单（合规与安全边界，且支付宝没有面向个人的开放交易 API）；
- 不做高频、不做日内、不做择时预测；
- 不引入 Docker / 前端构建 / 外部数据库，尽量降低维护成本；
- 不做"AI 猜涨跌"，所有信号可由规则和输入数据逐一复算。

## 2. 架构

```
         ┌────────────────────────────┐
         │ 天天基金 pingzhongdata      │  单位净值 / 累计净值 / 日涨跌
         └─────────────┬──────────────┘
                       │ urllib (UA + Referer)
┌──────────────┐  fetch/eastmoney.py     ┌─────────────────┐
│ config/*.yaml │──fetch/danjuan.py──────▶│ SQLite          │
│ funds/rules/  │   蛋卷指数估值快照       │ nav / index_eva │
│ settings      │                         │ signal/state/log│
└──────┬───────┘                         └────────┬────────┘
       │                                          │
       │            calc.py（市值/成本/回撤/倍数）  │
       │            rules.py（五规则 + 冷却 + 状态机）│
       │            radar.py（全市场低位排序）      │
       └──────────────▶ report.py（Markdown）◀─────┘
                              │
                        notify.py → 飞书 webhook（可选）

       web.py（内置 ThreadingHTTPServer，127.0.0.1:8765）
         ├── GET  /               单页前端 web/index.html（CSS/JS 内联，无 CDN）
         ├── GET  /api/overview   组合快照 / 信号 / 定投倍数 / 雷达
         ├── GET  /api/nav        某只基金近 N 日净值（走势图用）
         └── POST /api/run        触发 update / check / report / daily
                                   ↓ 复用 cli.cmd_* 与 rules.run_rules
                                   └→ 同时刷新 reports/dashboard.html（离线快照）
```

**前端选型**：不引入 React/Vite/Node 构建链，前端就是一个 `fundmon/web/index.html`（原生 JS + SVG/Canvas 图表，全部内联），由 Python 标准库直接托管。理由：本机即可运行、无 npm 依赖漂移、离线快照双击可看；若未来需要独立前端工程（React + FastAPI），现有 JSON 接口可以直接复用。

**设计取舍**

- **标准库优先**：HTTP 用 `urllib.request`，存储用 `sqlite3`，配置用 `PyYAML`，报告用字符串模板。依赖越少，在你自己的 Windows 电脑上越不容易装不上、跑不起来。
- **配置即规则**：新增一条规则或改阈值，只改 YAML，不改代码；只有新增"规则类型"才需要动 `rules.py`。
- **信号去重**：`signal` 表 `UNIQUE(date, rule_id, fund_code, action)`，同一天重复跑 `daily` 不会产生重复信号；`rule_state.last_fired` + `cooldown_days` 控制跨天频率。
- **幂等**：`update` / `check` / `report` 均可重复执行；`nav` 与 `index_eva` 都是 UPSERT。

## 3. 数据模型

| 表 | 主键 | 字段 | 用途 |
|---|---|---|---|
| `nav` | (code, date) | unit, acc, daily_pct | 每只基金每日净值；`daily_pct` 为小数（0.02 = +2%） |
| `index_eva` | (index_code, date) | name, pe, pb, pe_pct, pb_pct, dividend_yield, eva_type, source | 每日估值快照；`pe_pct` 0~1 小数 |
| `signal` | id；UNIQUE(date, rule_id, fund_code, action) | message, status | 规则输出；`fund_code` 对大类再平衡用 `cat:<category>` |
| `rule_state` | (rule_id, key) | last_fired, state_json | 冷却期与状态机（如止盈档位） |
| `run_log` | (task, run_date) | status, detail | 每次运行的结果摘要 |

**数据流**：`update` 写入 `nav` / `index_eva` → `check` 读取最新快照，计算组合、执行规则、写 `signal` / `rule_state` → `report` 读取 `nav` / `index_eva` / `signal` 渲染 Markdown → `push` 读取当日 `signal` 发飞书。

**日期约定**：信号日期与报告日期默认取"持仓基金最新净值日期的最大值"（A 股基金为当日，QDII 可能早一天）。这样周末/节假日重跑不会生成一个没有数据的空日期。

## 4. 算法细节

### 4.1 组合快照

对每只持仓：`mv = shares × unit + in_transit`，`pnl = mv − cost`，`ret = pnl / cost`，`weight = mv / Σmv`。某只基金暂无净值时，用 `cost` 作为市值占位（计入配置比例，但不计盈亏）。

- **多平台**：每只持仓带 `platform`（默认 `alipay`），显示名由 `platform_labels` 映射（`alipay → 支付宝`、`tiantian → 天天基金`）；快照额外汇总 `by_platform`（每平台市值、成本、盈亏、只数），日报、看板按平台展示，互不混算。
- **在途金额**：`in_transit` 表示已扣款但未确认份额的钱，计入 `mv`、大类占比和平台占比，但不乘净值、不随行情波动。全部在途的基金（`shares = 0`）市值恒等于 `in_transit`。由持仓截图整理时，`cost = 资产 − 持仓收益`，`shares = (资产 − in_transit) ÷ 最新净值`，从而保证反推市值与截图逐只一致。
- 大类汇总后再与 `category_targets` 比较；在途金额按所属基金的大类计入。

### 4.2 估值分位与倍数

`valuation_dca.tiers` 按 `below` 升序，取第一个 `pe_pct < below` 的档位；`mult == 1` 不产生信号。PE 分位为负值或缺失时取 1.0x。

### 4.3 止盈状态机

```
state.tier: 已触发到第几档（0 = 新一轮）
gain >= 档位阈值（从低到高） 且 当前满足档数 > state.tier
    → 提示 sell_ratio，state.tier += 1, last_fired = today
gain < reset_below
    → state.tier = 0（允许新一轮）
```

档位按 `gain` 降序定义（50%、30%），触发顺序从低到高（先 30%，再 50%），避免跳档。

### 4.4 回撤

`window = 最近 lookback 个交易日（含最新日）`；`dd = latest / max(window) − 1`。回撤口径用单位净值；若基金大额分红造成单位净值下台阶，需要人工核对（见 README 已知限制）。

### 4.5 再平衡

`diff = target × total − current`；`|deviation| ≥ band` 且 `|diff| ≥ min_amount` 才进入候选；按 `priority` 排序后逐类检查冷却期。低配输出 `rebalance_buy`（补 `diff` 元），超配输出 `rebalance_sell`（超出 `−diff` 元）。

## 5. 信号示例（非真实持仓金额）

```
[估值定投倍数] 恒生科技（HKHSTECH）PE分位 3.4% · PE分位<30% · 加码 1.5x
              → 「易方达恒生科技ETF联接（QDII）C」（013309）本月定投按 1.5x 执行
[止盈阶梯]     「XX卫星混合C」持有收益率 +32.1%，达到 盈利≥30%：卖出当前持仓的一半
[大类再平衡]   A股卫星占比 21.9%，高于目标 8%（偏离 +13.9%）：超出约 3,518 元，
              不建议继续加仓，止盈/新资金不要投向这里
[回撤加仓]     「XX中证1000指数增强C」回撤 -30.3%，关联指数 PE分位 30%：
              可用计划内增量资金分批加仓，单次不超过总资产 5%
[单只仓位上限] 「XX」占 9.2% > 8%：后续新资金不再加仓
```

## 6. 扩展点

- **新增规则类型**：在 `fundmon/rules.py` 写 `rule_xxx(db, cfg, rule, today, snap, out)`，注册到 `RULE_FUNCS`，在 `config/rules.yaml` 增加条目即可。
- **新增数据源**：在 `fundmon/fetch/` 加模块，返回与 `nav`/`index_eva` 相同的字段，再在 `cmd_update` 调用。
- **新增推送渠道**：在 `notify.py` 实现 `send_xxx(webhook, text)` 并在 `push()` 按 `channel` 分发。
- **回测**：所有规则只依赖 `nav`、`index_eva` 和按日期重放的状态，可直接按交易日向前回放 `run_rules` 验证历史信号与后续收益。

## 7. 路线图与验收标准

| 版本 | 内容 | 验收 |
|---|---|---|
| v0.1（当前） | 抓取、存储、计算、5 规则、日报、雷达、飞书推送、单测 | 27 只基金全部入库；`daily` 一条龙可复跑；11 个单测通过 |
| v0.2 | 历史信号回测 + 分位自建序列 | 给定 2024-2026 数据，输出每只基金的信号次数与情景收益，且不劣于"普通定投"基线 |
| v0.3 | 交易明细导入 + 加仓预算分配器 | 上传支付宝交易明细 CSV 后自动更新 `shares/cost`，给出当月新增资金的分配表 |
| v0.4（已完成） | 本地 Web 看板 | `serve` 启动后浏览器可用；5 个 KPI、配置环形图、信号卡片、可排序持仓表、净值走势悬停、定投倍数、低位雷达、任务按钮；无控制台报错；13 个单测通过 |
| v0.5（已完成） | 多平台持仓与在途金额 | 33 只（支付宝 27 + 天天基金 6）全部入库，反推市值与截图/账单逐只一致；日报含平台分布与在途行，持仓表带平台列；看板可按平台筛选并显示在途；14 个单测通过，看板 0 控制台报错 |

## 8. 参考与借鉴

- [Euzohn/ZFundPilot](https://github.com/Euzohn/ZFundPilot)：估值/信号/回测的产品化思路，数据源选型（蛋卷指数估值 + 天天基金净值）
- [tuzaizi8/asset-allocation-management](https://github.com/tuzaizi8/asset-allocation-management)：目标配置与再平衡
- [MrDujing/FundCombination](https://github.com/MrDujing/FundCombination)：组合持仓分析
- [MoonlitFlee/fund-smart-dca-monitor](https://github.com/MoonlitFlee/fund-smart-dca-monitor)：定投监控与"规则要简单"的教训
- [cindylui479-create/valuation-monitor](https://github.com/cindylui479-create/valuation-monitor)：指数估值监控