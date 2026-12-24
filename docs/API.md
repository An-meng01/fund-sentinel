# 接口文档（API）

> 更新日期：2026-12-24
> 实现位置：`backend/web.py`（HTTP 传输）、`backend/dashboard.py`（视图数据与静态快照）、`backend/tasks.py`（任务编排）、`backend/cli.py`（命令行）
> 适用版本：v0.5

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
| GET | `/api/overview` | 看板总览数据（实时组装） |
| GET | `/api/nav?code=<基金代码>&days=<N>` | 单只基金近 N 个交易日净值序列 |
| POST | `/api/run` | 触发后台任务（`update` / `check` / `report` / `daily`） |
| 其他 | 任意未知路径 | 404 `{"ok": false, "message": "not found"}` |

### 1.3 GET `/api/overview`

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
       "proxy": false, "pe_pct": 0.575, "eva_type": "normal", "mult": 1.0, "label": "标准 1.0x"}
    ],
    "radar": [
      {"index_code": "TEST001", "name": "示例指数", "pe": 18.0, "pb": 1.4,
       "pe_pct": 0.01, "pb_pct": 0.05, "dividend_yield": 0.02,
       "eva_type": "low", "eva_label": "低估", "is_tracked": false}
    ],
    "thresholds": {"low": 0.30, "high": 0.70, "band": 0.05},
    "disclaimer": "……"
  }
}
```

字段说明：

| 字段 | 含义 |
|---|---|
| `live` | 实时服务为 `true`；静态快照内嵌数据为 `false` |
| `generated_at` | 数据组装时间（本地时间） |
| `dates.nav / eva / report` | 最新净值日 / 最新估值日 / 报告日期（默认取最新净值日） |
| `missing_nav` | 无任何净值记录的持仓基金代码列表 |
| `total` | 全账户：市值 `value`、累计净投入 `cost`、浮盈亏 `pnl`、收益率 `ret`（小数）、持仓只数、当日信号数、在途金额 `in_transit` |
| `platforms[]` | 按平台聚合，按市值降序：`key / label / value / cost / pnl / count` |
| `categories[]` | 大类配置：当前市值/占比/目标占比/偏离/状态（超配/低配/均衡/未设目标）/盈亏；偏离超过 `thresholds.band`（默认 0.05）才判超配/低配 |
| `positions[]` | 持仓明细（按估算市值降序）；`market_value` 含 `in_transit`；无净值时 `market_value/pnl/ret` 可能为 `null`；`shares` 为已确认份额，不含在途 |
| `signals[]` | 当日信号（最新在前，最多 50 条）：规则 ID/中文名、动作码/中文标签、对象（基金 `名称（代码）` 或 `大类名称（大类）`）、完整提示；`rule_name / action_label / object` 由 `backend/presenters.py` 统一生成（`take_profit_tN` → `分批止盈（第 N 档）`） |
| `dca[]` | `valuation_dca.bindings` 中每个指数对应的定投倍数行；无估值时 `pe_pct=null, mult=null, label="暂无估值"`；`proxy=true` 表示代理指数 |
| `radar[]` | 全部指数估值按 `pe_pct` 升序（最多 500 条用于前端过滤），`is_tracked` 表示与某只持仓的 `tracked_index` 关联 |
| `thresholds` | `low` / `high` 估值分位阈值、`band` 再平衡偏离带 |
| `disclaimer` | `settings.report.disclaimer` 免责声明文本 |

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
| `check` | 以最新快照日期跑五类规则写信号 | `2026-12-23 触发 0 条新信号` |
| `report` | 生成当日 Markdown 日报 + 刷新快照 | `报告与看板快照已生成：daily-2026-12-23.md` |
| `daily` | update → check → report → 刷新快照 → push（飞书，若启用） | `更新完成：净值 33/33 只，估值 63 个，新信号 0 条，daily-2026-12-23.md` |

- 成功：`200 {"ok": true, "message": "..."}`。
- 未知任务：`400 {"ok": false, "message": "未知任务：xxx"}`。
- 请求体非法 JSON/非 UTF-8：`400 {"ok": false, "message": "请求格式错误：..."}`。
- 执行异常：`500 {"ok": false, "message": "任务执行失败：..."}`。
- 注意：`daily/update` 涉及外网，可能耗时数十秒；请求为同步阻塞，同一时间只允许一个任务执行（其余等待锁）。

## 2. 离线静态快照

`python -m backend dashboard`（或 `daily` / Web 触发任务）会调用 `backend/dashboard.py` 的 `write_dashboard_static`，把 `build_dashboard_data(include_nav=True)` 的结果序列化，替换 `frontend/index.html` 中的 `__BOOT_DATA__`，写入 `reports/dashboard.html`：

- 数据中 `live=false`，额外包含 `nav_series`：`{ "<code>": [{"d": date, "u": unit, "p": daily_pct}, ...] }`，每只基金最近 250 条。
- 静态快照没有后端进程：页面上的任务按钮不可用（前端依据 `live` 判断）；离线时不会调用 API。
- `reports/` 已忽略，不入库。

## 3. 命令行接口（CLI）

入口：`python -m backend <command>`（等价于 `python -m backend.cli`；`pip install -e .` 后也可用 `fundmon` 控制台脚本）。全局参数：`--root <dir>` 指定项目根目录（默认仓库根目录），`--version`。

| 命令 | 参数 | 作用 | 退出码 |
|---|---|---|---|
| `update` | — | 抓取全部持仓净值 + 估值快照，写库并记 `run_log` | 有基金成功或估值成功 0；全失败 1 |
| `check` | `--date YYYY-MM-DD`（默认最新净值日） | 跑规则引擎，写入新信号并打印 | 0 |
| `report` | `--date YYYY-MM-DD` | 生成 `reports/daily-<date>.md` | 0 |
| `radar` | `--top N`、`--low` | 打印全市场低位指数（`--low` 只看低于 `valuation.low_percentile`，最多 20 条） | 0 |
| `push` | `--date YYYY-MM-DD` | 推送当日信号到飞书 | `sent`/`skipped` 为 0，否则 1 |
| `daily` | — | update → check → report → 保存静态看板 → push | 0 |
| `serve` | `--host`（默认 `127.0.0.1`）、`--port`（默认 8765）、`--no-open` | 启动本地看板服务；端口占用打印中文提示 | 启动失败 1 |
| `dashboard` | — | 只生成 `reports/dashboard.html` 离线快照 | 0 |
| `status` | — | 打印版本、数据库大小、持仓/净值/估值/信号数量、总市值盈亏、推送配置 | 0 |

## 4. 契约维护约定

- 修改任何 HTTP 字段、状态码、CLI 参数或默认行为时，必须同步更新本文件与 `docs/ARCHITECTURE.md`、`frontend/index.html` 使用方，并补/改 `tests/test_core.py` 中的接口测试。
- 前端 `frontend/index.html` 与后端之间只通过上述 JSON 字段和 `__BOOT_DATA__` 通信；新增字段须在此登记，禁止依赖未文档化的隐式结构。
- API 无版本前缀（本地单机工具）；若未来拆分为独立前后端服务，再引入 `/api/v1` 与鉴权（见 `DECISIONS.md` D004）。