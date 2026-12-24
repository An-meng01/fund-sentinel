# 架构劣化审查（Architecture Review）

> 依据 `AGENTS.md` 第 8 节制定。目的不是做一次性的架构设计，而是让 AI 和人类在项目持续演进中**定期、可重复地发现架构劣化**，并在它变成屎山之前处理。

## 1. 什么时候必须做审查

满足任一条件即触发一次审查，不得跳过：

1. **每个独立功能完成之后**（新增规则类型、新增接口、新增数据源、新增前端页面、新增命令等）。
2. **任何一次大型重构开始前与结束后**：开始前审查用于确认问题与目标架构，结束后审查用于确认没有引入新的耦合与重复。
3. **每积累 10 个提交**，或距离上次审查超过 **14 天**（以 `project-memory/CHANGELOG.md` 与本节"审查记录"为准）。
4. 出现以下劣化信号时随时触发：
   - 一个新需求需要同时改 3 个以上互不相关的模块，或改动中出现大量"顺手改一下"；
   - 同一条业务规则（如信号文案、金额口径、日期口径）在两个以上文件里各写了一份；
   - 修复一个 bug 需要在多个地方加相同的 `if`；
   - 有人提出"先复制一份旧的，新的另写"，或"为了兼容先保留旧代码"；
   - 测试运行时间明显变长、经常需要联网或手工准备才能跑。

审查本身是轻量的：以读代码和运行现成命令为主，不要求新增代码；发现的问题按第 4 节处理。

## 2. 审查范围与硬约束

以 `docs/ARCHITECTURE.md` 的分层为基准，逐项核对实际代码是否仍然符合：

| 层 | 目录 / 文件 | 允许依赖 | 禁止事项 |
|---|---|---|---|
| 数据抓取 | `backend/fetch/` | 仅标准库 | 不得读写数据库、不得依赖 config/占位业务逻辑；对外部 JSON/JS 返回值必须校验 |
| 存储 | `backend/db.py` | 标准库 `sqlite3`、`json` | 不得包含业务计算、不得发起网络请求 |
| 配置 | `backend/config.py` | PyYAML、dataclasses | 不得写业务规则；不得隐式读取持仓以外的运行数据 |
| 领域计算 | `backend/calc.py`、`rules.py`、`radar.py` | config、db（只读查询）、彼此 | 不得发起网络请求、不得拼 HTML/Markdown、不得调用 CLI |
| 展示输出 | `backend/report.py`、`notify.py`、`web.py` | 领域模块、config、db | 展示层不得反向定义领域规则；信号文案/动作语义只能有一个权威来源 |
| 编排入口 | `backend/cli.py`、`__main__.py` | 以上各层 | 不得把核心业务逻辑写在 CLI 参数解析里；同一流水线不得在 CLI 与 Web 各复制一份 |
| 前端 | `frontend/index.html` | 仅浏览器原生能力 + 后端 JSON API | 不得引入外部 CDN 运行时依赖、不得在 JS 里重新实现业务规则（只做格式化与展示） |

## 3. 审查清单（逐项打勾并给出证据）

每项都要写明"通过 / 有问题（列出文件:行号）/ 不适用"，不允许只写"感觉还行"。

### A. 重复与单一事实来源

- [ ] 同一条业务口径（市值、盈亏、在途、平台、信号动作文案、日期选择、定投倍数）是否只有一个实现？
- [ ] `backend/` 中是否存在多个生成同一类文案/标签/对象的函数？
- [ ] 同一段任务流水线（如 `update → check → report → dashboard → push`）是否只在 CLI 和 Web 的其中一处定义？
- [ ] 前端展示层的文案/计算是否与后端重复，且可能随时间漂移？

### B. 耦合与模块边界

- [ ] `backend/web.py` 是否同时承担"HTTP 传输 + 视图数据组装 + 任务编排"？体量是否已接近需要拆分的阈值？
- [ ] `backend/cli.py` 中的 `cmd_*` 是否被 Web 复用，还是 Web 又写了一份？
- [ ] 是否存在循环 import、或为了绕开循环而使用局部 import 的合理性问题？
- [ ] 新增功能是否只落在合适层，而不是"哪里能跑就塞哪里"？

### C. 死代码与遗留物

- [ ] 是否存在无调用方的函数、类、常量、配置项、HTML 元素、CSS 类？
- [ ] 是否存在注释掉的旧代码、`TODO`/`FIXME` 长期未处理、临时调试输出？
- [ ] 旧文档中的过时命令/路径（如仍写 `python -m fundmon`）是否已清除？
- [ ] 依赖（`pyproject.toml`）是否都是当前真正需要的？

### D. 测试与可验证性

- [ ] 当前自动化测试是否全部离线通过？`python -m unittest discover -s tests` 结果是多少？
- [ ] 新增/修复的功能是否有对应测试？Bug 修复是否带回归测试？
- [ ] 测试是否覆盖：规则触发/冷却/状态机、多平台与在途口径、报告关键字段、看板数据与接口、外部数据解析与异常？
- [ ] 是否存在只能靠手工点击或联网才能验证的核心逻辑？

### E. 基金业务与数据口径（项目特别要求）

- [ ] 是否严格区分**基金正式净值**与**盘中估值**？（本项目只使用正式单位净值，不引入盘中估算值）
- [ ] 是否区分**指数估值数据**与**基金自身数据**？主动型基金与无对应指数的基金是否仍保持 `tracked_index: null`，没有被硬套指数 PE/PB？
- [ ] 报告、看板、信号中是否体现数据来源、净值日期/估值日期？
- [ ] 外部接口的超时、重试、失败降级、空数据/异常值处理是否仍在？
- [ ] 持仓（份额、成本、在途）与历史净值是否保持可追溯，反推口径是否在配置或文档中注明？

### F. 前端与文档

- [ ] `frontend/index.html` 单文件规模是否仍可控（基线 1073 行）？是否仍无外部 CDN / 构建依赖？
- [ ] 前端是否只消费 API / 内嵌 boot 数据，没有偷偷复制业务计算？
- [ ] `docs/PRODUCT.md`、`ARCHITECTURE.md`、`DATABASE.md`、`API.md`、`DECISIONS.md`、`ROADMAP.md` 与实际代码/命令/表结构是否一致？
- [ ] `project-memory/` 四个文件是否反映最近一次改动？

## 4. 问题分级与处理规则

| 级别 | 定义 | 处理要求 |
|---|---|---|
| **P0 架构阻塞** | 已导致数据错误、口径混乱、无法测试，或继续开发必然大面积返工 | 立即停止新功能开发，先提交重构方案并修复；修复前不得在该区域叠加新功能 |
| **P1 明显劣化** | 已有实质重复、职责混杂、边界破坏，短期不修会持续放大维护成本 | 写入 `project-memory/TASKS.md` 的 P1；下一次触及相关模块时优先处理，或专门排期重构 |
| **P2 改进建议** | 暂时可接受，但值得记录 | 写入 `project-memory/TASKS.md` 的 P2/Backlog，不阻塞当前任务 |
| **通过** | 未发现问题 | 在审查记录中简要写明 |

原则：

- P1 及以上问题**必须**有明确去向（立即修 / 进入 TASKS 并注明触发条件），不能只在对话里提一句就忘掉。
- 若判断属于"值得直接推翻重来"的结构性问题，按 `AGENTS.md` 第 3、4 节提交重构方案（问题、目标架构、成本/风险评估、迁移与回滚方式），得到确认后再改代码。
- 审查报告本身不直接改业务代码；修复完成后要在下一次审查记录中确认关闭。

## 5. 证据采集命令（Windows PowerShell，项目根目录执行）

```powershell
# 1) 测试是否全绿、耗时多少
python -m unittest discover -s tests

# 2) 后端各模块规模（关注单文件异常膨胀）
Get-ChildItem backend -Recurse -Filter *.py | ForEach-Object {
  "{0,5} {1}" -f (Get-Content $_.FullName).Count, $_.FullName.Replace((Get-Location).Path + '\', '')
}

# 3) 前端规模与外部依赖
(Get-Content frontend\index.html).Count
Select-String -Path frontend\index.html -Pattern 'https?://|cdn|unpkg|jsdelivr' | Select-Object -First 20

# 4) 分层违规粗查：抓取层是否碰了 db/config，领域层是否碰了网络/HTML
Select-String -Path backend\fetch\*.py -Pattern 'from \.|import sqlite3|from \.\.|config|db'
Select-String -Path backend\calc.py,backend\rules.py,backend\radar.py -Pattern 'urllib|http|html|markdown'

# 5) 过时命令/路径残留
Select-String -Path README.md,docs\*.md,project-memory\*.md,scripts\* -Pattern 'python -m fundmon|fundmon/web|docs/DESIGN'

# 6) 重复定义粗查（同名函数/相似文案）
Select-String -Path backend\*.py -Pattern '^def '
```

> 注意：粗查命令只用于提示线索，最终结论以阅读代码为准；不要在审查时顺手改业务代码（除非问题本身是 P0）。

## 6. 审查记录格式

每次审查在文件末尾"审查记录"表格追加一行，并在需要时把详细说明写入 `project-memory/CHANGELOG.md` 或 `TASKS.md`：

| 日期 | 触发原因 | 结论 | P0 | P1 | P2 | 记录位置 |
|---|---|---|---|---:|---:|---|
| YYYY-MM-DD | 功能完成 / 10 次提交 / 14 天 / 信号 | 健康 / 需关注 / 需重构 | 0 | 0 | 0 | `TASKS.md` |

详细发现使用以下模板（写在当次审查的补充段落或对应任务项中）：

```text
### AR-YYYYMMDD-N 标题
- 级别：P1
- 位置：backend/xxx.py:12（证据）
- 现象：做了什么重复/耦合/遗留
- 影响：会导致什么具体问题
- 建议：最小可行修复方案
- 去向：立即修复 / TASKS P1（触发条件：下次修改 xxx 时）/ P2 Backlog
```

## 7. 审查记录

| 日期 | 触发原因 | 结论 | P0 | P1 | P2 | 记录位置 |
|---|---|---|---|---:|---:|---|
| 2026-12-24 | 项目目录与文档体系重构（backend/frontend 分离）后首次基线审查 | 整体健康，存在 2 项 P1 技术债，不阻塞当前功能 | 0 | 2 | 3 | 下方基线记录 + `project-memory/TASKS.md` |
| 2026-12-24 | P1 技术债整改（AR-20261224-1 / AR-20261224-2）完成后复查 | 两项 P1 已关闭，分层与单一事实来源恢复 | 0 | 0 | 3 | 下方复查记录 |
| 2026-12-24 | v0.8 交易流水 / 今日操作录入功能完成后复查 | 健康：账本独立模块、写入/撤销统一经 `tasks` 串行加锁、无新增 P1；前端接近 1,500 行阈值需继续监控 | 0 | 0 | 2 | 本行 + 下方 v0.8 复查记录 |
| 2026-12-24 | v0.10 昨日买入自动确认 / 费率 / 顶部多页导航完成后复查 | 健康：自动确认与费率口径只在 `ledger.py`，多页导航无外部依赖、移动端无横向溢出；无新增 P1，前端单文件超阈值继续监控 | 0 | 0 | 2 | 本行 + 下方 v0.10 复查记录 |

### 基线审查 2026-12-24（重构后首次）

**通过项**

- 分层职责基本清晰：`backend/fetch/` 仅标准库、独立于 db/config；`backend/db.py` 只做 SQLite 存取；`calc/rules/radar` 不发起网络请求、不生成 HTML；`frontend/index.html` 为纯原生单页，全文 0 条外部 URL / CDN 引用。
- 外部数据解析与异常有基本防线：东财 `parse_pingzhong` 校验失败抛 `FetchError`；`cmd_update` 单只基金失败不阻断整体；估值抓取失败记录日志并继续。
- 业务口径已写入文档并在配置中可追溯：`tracked_index: null` 明确表示无对应指数，不套用代理；多平台与在途金额在日报/看板一致。
- 自动化测试 14 个用例离线全部通过，覆盖解析、回撤/倍数、五类规则核心路径、多平台与在途、报告关键字段、看板数据与 HTTP 接口。

**发现的问题**

```text
### AR-20261224-1 信号动作文案/对象描述在 report 与 web 两处实现
- 级别：P1
- 位置：backend/report.py 的 ACTION_LABELS / 信号渲染 与 backend/web.py:42-57 `_action_label` / `_signal_object`
- 现象：`_action_label` 在 web.py 里重新拼接 `dca_*` / `take_profit_t*` 文案，而 report.py 自己也有一套分支拼接；两处对同一个 `take_profit_t1` 已出现不一致（web: `分批止盈 · 第1档`，report: `分批止盈（第 1 档）`）。
- 影响：未来新增规则或调整文案时容易只改一处，日报与看板显示已开始漂移。
- 建议：抽一个共享的展示辅助模块（例如 backend/presenters.py 或 signals 相关模块），report 与 web 都调用它；补一条断言两处输出一致的测试。
- 去向：TASKS P1（触发条件：下一次新增/修改规则类型或信号展示时优先处理）
```

```text
### AR-20261224-2 每日任务流水线在 CLI 与 Web 各实现一遍
- 级别：P1
- 位置：backend/cli.py `cmd_daily` / `cmd_update` / `cmd_check` / `cmd_report` 与 backend/web.py `run_task`
- 现象：`run_task("daily")` 重新按顺序调用 update/check/report/write_dashboard_static/push 并自行组装消息；`update/check/report` 分支也重复调用 `write_dashboard_static`；部分消息格式与 CLI 日志重复。
- 影响：一处改了步骤（例如新增快照或通知），另一处容易漏改；后续加任务类型成本翻倍。
- 建议：把"任务编排"收敛到一个模块（例如 backend/tasks.py），CLI 与 Web 都调用同一套函数并返回结构化结果，展示层各自格式化。
- 去向：TASKS P1（触发条件：下一次改动 `run_task` 或 `daily` 流程时优先处理）
```

```text
### AR-20261224-3 自动化测试仍有覆盖空白
- 级别：P2
- 位置：tests/test_core.py（14 个用例）
- 现象：尚未覆盖 config 默认值深度合并/路径解析边界、db 重复 upsert 幂等与 rule_state 细节、notify 推送 payload/关闭分支、fetch 的 HTTP 失败/超时/重试路径、CLI 参数解析。
- 影响：改动这些区域时缺少回归保护。
- 建议：触及对应模块时补充离线测试（用本地假数据/monkeypatch），不要求一次补齐。
- 去向：TASKS P2
```

```text
### AR-20261224-4 frontend/index.html 单文件体量已过千行
- 级别：P2
- 位置：frontend/index.html（1073 行，内联 CSS/JS）
- 现象：在"无构建链、单文件可离线打开"的约束下可接受，但继续增加页面/交互会降低可读性。
- 影响：多人/AI 同时改动容易冲突，定位样式与逻辑成本上升。
- 建议：维持当前单文件方案；当超过约 1500 行或需要新增独立页面时，再评估是否引入无依赖的多文件静态结构或构建工具（届时记录 ADR）。
- 去向：TASKS P2
```

```text
### AR-20261224-5 文档与命令路径曾长期写死旧包名
- 级别：P2（本次重构已处理）
- 位置：README.md、scripts/*.bat、旧 docs/DESIGN.md
- 现象：旧文档与脚本均使用 `python -m fundmon` 和 `fundmon/web/index.html`；本次重构已全部改为 `python -m backend` 与 `frontend/index.html`，旧 DESIGN.md 内容已拆分迁移到 PRODUCT/ARCHITECTURE/DATABASE/DECISIONS/ROADMAP 并删除。
- 影响：已消除。
- 建议：每次改目录/命令时执行第 5 节第 5 条粗查，避免文档漂移。
- 去向：已关闭
```

### 复查记录 2026-12-24（P1 整改后）

**整改内容**

- 新增 `backend/presenters.py`：`RULE_NAMES`、`ACTION_LABELS`、`rule_name()`、`action_label()`、`signal_object()` 成为信号展示的唯一事实来源；`report.py`、`dashboard.py`（原 `web.py` 的看板组装逻辑）、`notify.py` 全部改为调用它，旧的 `RULE_NAMES` / `ACTION_LABELS` / `_action_label` / `_signal_object` 与行内分支已删除。`take_profit_t*` 统一采用 `分批止盈（第 N 档）`；大类信号对象统一为 `名称（大类）`。
- 新增 `backend/tasks.py`：`run_update()`、`run_check()`、`run_report()`、`run_daily()`、`run_task()` 统一任务编排；`cli.py` 的 `cmd_update/check/report/daily` 删除，改为调用 `tasks` 并只负责控制台输出；`web.py` 的 `run_task` 删除，HTTP 层改为调用 `tasks.run_task()`；`dashboard.py` 接管原 `web.py` 的 `build_dashboard_data / render_dashboard / write_dashboard_static`，`web.py` 只保留 Handler 与 `serve`。`run_task("daily")` 与 CLI 共用 `run_daily`，`run_log(daily)` detail 统一为 `signals=… report=… push=…`。

**验证证据**

- `python -m unittest discover -s tests -v`：19 个用例全部通过（原 14 + 新增 `TestPresenters` 2 个、`TestTasks` 2 个、信号展示一致性 1 个）。
- 新增一致性测试：同一 `take_profit_t1` 与 `dca_1.5x` 信号在 `dashboard` 数据与 `report` Markdown 中均为 `分批止盈（第 1 档）` / `定投 1.5x`、对象均为 `宽基C（000001）`。
- `python -m backend check` / `report` / `dashboard` 正常；实时 `serve` 后 `/api/overview` 返回 `ok=true`、33 只持仓 / 13 条信号，未知任务返回 HTTP 400；无头浏览器加载看板 `consoleErrors: 0`，平台筛选 33 / 27 / 6。验证后已停止服务并确认 8765 端口空闲。

**待办变化**

- AR-20261224-1：已关闭（复查通过）。
- AR-20261224-2：已关闭（复查通过）。
- AR-20261224-3（P2）、AR-20261224-4（P2）仍保留在 `project-memory/TASKS.md`。

### 复查记录 2026-12-24（v0.8 交易流水功能完成后）

**通过项**

- 会计口径只在 `backend/ledger.py` 一处实现；`calc.py` 通过 `effective_holdings` 取数，`report.py` / `dashboard.py` / `web.py` 不重复计算成本/盈亏。
- 所有写操作（录入/撤销/任务）统一经 `tasks._TASK_LOCK` 串行执行；新增前全量重放预校验、插入后自检失败回滚、撤销前模拟重放，超卖/在途不足/非法日期均被 400 拒绝。
- `config/funds.yaml` 保持不变作为期初基线；`txn` 软删除保留审计痕迹；测试全部使用临时目录（`make_env`），真实库未写入测试流水。
- 23 个离线测试中新增 4 个（`TestLedger` 3 个 + `TestWeb.test_transaction_http_flow` 1 个）；无头浏览器对临时隔离库完成买入/在途/确认/分红/红利再投/撤销全流程验证，`consoleErrors: 0`，离线快照隐藏录入入口且无请求。
- 隐私检查：无 `funds.yaml`、`data/*.db`、`logs/`、`reports/` 改动进入工作区；文档与记忆不写个人交易细节。

**待办变化**

- AR-20261224-3：仍为 P2，但交易账本/交易 HTTP 接口覆盖已补强；剩余 config/db/notify/fetch/CLI 细项保留。
- AR-20261224-4：`frontend/index.html` 增至 1,442 行（含今日操作样式/表单/JS），接近 1,500 行触发阈值；下次新增独立页面或大改前先评估拆分方案并记录 ADR。
- 未发现新增 P1/P0。

### 复查记录 2026-12-24（v0.9 定投计划与逐只策略功能完成后）

**通过项**

- 策略角色、风险预算、网格锚点/三档与金额元+占比只在 `backend/strategy.py` 计算；`rules.rule_grid` 只消费其锚点/档位辅助函数并持久化 `rule_state.strategy_grid`，`report.py` / `dashboard.py` 不重复实现策略或网格计算。
- 定投到期写入只经 `backend/dca.py → ledger.add_transaction`（`shares=0` 在途 `buy`），会计口径仍只在 `ledger.py`；`dca_exec(plan_id, date)` 唯一约束防重复，写入失败/重复插入时回滚刚写流水。
- 规则配置与逐只预算分离：`config/rules.yaml` 管规则总开关/阈值，`config/strategy.yaml` 管逐只角色与网格预算（模板 `strategy.example.yaml` 入库，真实预算忽略）；`dca_limited` 在策略层与规则层双重禁止生成网格。
- 写操作（交易、定投计划增改停、锚点重设、任务）统一经 `tasks._TASK_LOCK`；人工重设锚点受下跌/高估值保护并保留 `history`。
- 新增 10 个离线测试（定投创建/自动写入/幂等/周末跳过/改额/暂停恢复/校验/周月计划/HTTP 流程、策略角色与金额、网格买卖状态机、限额基金无网格、锚点保护、主动复核、A/C 合并上限、综合估值），总用例 33 个全部通过。
- 临时隔离库 + 无头浏览器验证：实时看板 33 只策略卡片、2 个测试定投计划渲染正常，`consoleErrors: 0`，无横向溢出；真实库未写入测试计划/流水；临时目录已清理。

**待办变化**

- AR-20261224-4 触发：`frontend/index.html` 增至 1,877 行，已超过 1,500 行阈值；登记为下一轮优先的技术债（拆分样式/脚本或引入轻量静态资源组织，先写 ADR），本次不阻塞功能交付。
- AR-20261224-3 仍为 P2（测试总数增加，但 config/db/notify/fetch/CLI 细项未补）。
- 未发现新增 P0/P1。

### 复查记录 2026-12-24（v0.10 昨日买入自动确认与顶部多页导航完成后）

**通过项**

- 自动确认只在 `ledger._resolve_pending_buys` 动态推导，不重写原始 `txn` 行；`replay` 保持纯函数；`effective_holdings / list_transactions / add_transaction 预校验 / void_transaction / 报告与推送` 统一经 `_resolved_replay`，持仓、流水、撤销与文案口径一致。
- 自动确认匹配 `nav_on_or_after(code, date, today)`（T 日或之后首个有效净值，不晚于今天），非交易日/节假日顺延、QDII 净值未出保持待确认、今日买入保持在途；手动 `confirm` 按 FIFO 触及在途批次后不再自动确认，避免重复计份额；前端「在途确认」可确认额度已包含可覆盖的自动确认买入金额。
- `txn.fee_rate` 幂等迁移不改历史行；费率仅参与外扣法估算份额，成本按实付金额；非法费率（负数 / ≥100%）被拒绝。
- 前端顶部吸顶标签页 + hash 路由（总览 / 持仓 / 策略 / 交易 / 定投），每页独立 URL、当前页 `aria-current`、键盘方向键与移动端横向滚动；卡片用 `data-page` 分组，隐藏交易/定投标签于离线快照，切回总览时重绘 canvas。
- 新增 4 个离线测试及 2 项非法费率断言，总用例 37 个全部通过；真实库只读验证和隔离副本无头浏览器验证通过（`consoleErrors: 0`，桌面与移动端无横向溢出）。
- 隐私检查：无 `config/funds.yaml`、`config/strategy.yaml`、`data/*.db`、`logs/`、`reports/` 改动进入提交；文档不写个人金额/份额明细。

**待办变化**

- AR-20261224-4：`frontend/index.html` 增至 2,085 行（顶部多页导航 + 费率字段 + 自动确认/手动覆盖交互），仍为下一轮优先技术债，届时记录拆分 ADR。
- AR-20261224-3 仍为 P2，测试总数增加但 config/db/notify/fetch/CLI 细项未补。
- 未发现新增 P0/P1。

### 复查记录 2026-12-24（v0.10.1 技术审计修复完成后）

**审计结论核对**：审计指出的 P0（模板隐私泄漏、网格幽灵卖出、定投非原子、旧信号/已删除规则展示）与 P1（策略重复喊买、手动确认 pending 错、移除持仓全局报错、状态越界崩溃、规则冲突）均已在代码与回归测试中处理；其“不建议重写/换框架”的总体判断采纳。完整“建议/执行/成交三态分离 + 结构化信号重算 + 规则仲裁层 + 前端拆文件”作为产品级重构暂缓，未在文档中冒充已完成。

**已修复项**：虚构示例模板（与真实配置零重叠）；网格仅在实际发出买入后加入 `open_levels`，策略页同档不再重复喊买；DCA `txn + dca_exec` 单事务并加 `(source, source_ref)` 唯一幂等索引；手动确认 FIFO 后清除原买入在途标记；历史未知代码零期初重放；`drawdown_buy` 信号/状态迁移 + 展示过滤 + 账本变化旧信号 `superseded`；网格/止盈状态清洗；配置加载 schema 校验；网格买入受仓位上限拦截、同日止盈优先、估值冷却键 `(指数, 基金)`、主动基金 A/C 合并；解析器、雷达、Web、前端转义、WAL/迁移版本、版本单一来源。

**验证**：`python -m unittest discover -s tests -q` → 48 个用例全部通过（新增 11 个审计回归）；`python -m compileall -q backend tests` 通过；前端脚本 `node --check` 通过；真实 `load_config()` 通过（33 只持仓/6 条启用规则），虚构示例校验通过且与真实代码零重叠。

**保留风险**：`rule_state` 仅有读取清洗、未引入 `state_version` 与“用户确认后才推进止盈/网格状态”；信号仍是事件快照+失效标记而非每次全量重算；前端单文件超阈值与无仓库内前端自动化测试仍在；旧 Git 历史可能含原真实模板需用户自行决定是否清理。未发现新增 P0。