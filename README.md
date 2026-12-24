# 基金哨兵 · Fund Sentinel

> 一个跑在你自己电脑上的轻量基金监控助手：每天自动拉取持仓基金净值与指数估值，按你预设的规则算出「今天该不该投、投多少、该不该止盈」，生成一份 Markdown 日报，可选推送到飞书。

- **不接支付宝/天天基金、不碰你的账户和钱**：本工具只读公开数据（天天基金净值、蛋卷指数估值），所有买入/卖出都需要你自己在支付宝或天天基金里手动操作。
- **不依赖重型框架**：纯 Python 3.10+，唯一第三方依赖是 `PyYAML`，数据存本地 SQLite，不需要 Docker、不需要数据库服务。
- **规则透明可改**：所有买卖规则都写在 `config/rules.yaml` 里，你可以自己改阈值，而不是被黑箱模型牵着走。

> ⚠️ 本工具输出仅为基于公开数据的规则化提示，**不构成投资建议**；基金有风险，投资需谨慎。

---

## 1. 为什么是"自研轻量版"而不是直接套用现成项目

立项前调研过 GitHub 上多个同类开源项目，思路借鉴如下：

| 项目 | 优点 | 没直接采用的原因 |
|---|---|---|
| [Euzohn/ZFundPilot](https://github.com/Euzohn/ZFundPilot) | 功能最全（FastAPI + SQLite + React + 估值/信号/回测），MIT | 栈偏重，需要 Docker / Node 构建，依赖 `akshare`、韭圈儿数据源；本机 Docker daemon 不可用，且维护成本高 |
| [tuzaizi8/asset-allocation-management](https://github.com/tuzaizi8/asset-allocation-management) | 资产配置与再平衡的思路清晰 | 偏配置管理，缺少"指数分位 → 定投倍数"与信号推送 |
| [MrDujing/FundCombination](https://github.com/MrDujing/FundCombination) | 组合/持仓分析完整 | 体量较大，与个人 30 余只持仓的轻量场景不匹配 |
| [MoonlitFlee/fund-smart-dca-monitor](https://github.com/MoonlitFlee/fund-smart-dca-monitor) | 智能定投监控、有回测意识 | 作者自己的回测结论是"花哨定投未必跑赢普通定投"，提醒我们规则要少而稳；功能较单一 |
| [cindylui479-create/valuation-monitor](https://github.com/cindylui479-create/valuation-monitor) | 指数估值监控、低位提醒 | 仅估值监控，没有持仓成本、止盈、再平衡 |

**结论**：这个场景真正需要的是「持仓成本 + 指数估值分位 + 少量确定性规则 + 本地定时跑」。与其搬一个重系统再删改，不如吸收上述项目的设计（估值分位驱动定投、配置再平衡、止盈阶梯、可回测的状态机规则），写一个你能读得懂、改得动的小工具。完整文档见 [`docs/`](docs/)（产品、架构、数据库、接口、决策、路线图与架构审查）。

---

## 2. 功能一览

| 模块 | 做什么 |
|---|---|
| **净值同步** | 从天天基金 `pingzhongdata` 拉取每只持仓基金的全部历史单位净值/累计净值/日涨跌，增量写入 SQLite |
| **估值快照** | 从蛋卷基金估值表拉取 60+ 个宽基/行业/海外指数的 PE、PB、PE 分位、PB 分位、股息率，按日存档（分位序列由本项目逐日自建沉淀） |
| **账户概览** | 按最新净值计算每只基金市值、持仓成本、浮动盈亏与收益率；按五大类（债券 / A股宽基 / A股卫星 / 海外QDII / 黄金）汇总 |
| **交易流水 / 今日操作** | 在实时看板直接记录加仓/买入、在途确认、止盈/卖出、现金分红、红利再投；写入本地 SQLite 账本并保留记录，支持撤销；移动加权平均成本口径，保存后自动重算持仓并刷新规则、日报与看板（不自动联网抓净值，也不改写 `funds.yaml` 期初基线） |
| **五类规则信号** | ① 估值定投倍数 ② 止盈阶梯（状态机） ③ 大类再平衡 ④ 回撤+估值加仓 ⑤ 单只仓位上限 |
| **每日日报** | 生成 `reports/daily-YYYY-MM-DD.md`：账户概览、最近操作记录、今日信号、配置 vs 目标、定投倍数表、持仓明细、低位指数雷达 |
| **本地 Web 看板** | `python -m backend serve` 启动后浏览器打开 `http://127.0.0.1:8765/`：KPI、配置环形图、信号卡片、可排序/搜索持仓表、净值走势（悬停看每日净值）、定投倍数、低位雷达、今日操作表单与最近流水（含撤销），页面上有「一键更新 / 抓净值 / 跑规则 / 生成报告」按钮，支持深色模式 |
| **低位雷达** | 扫描全部指数，按 PE 分位从低到高排序；`--low` 只看低于低估阈值的，每天自动更新 |
| **推送** | 可选：飞书自定义机器人 webhook（默认关闭，不填不发） |
| **每日流水线** | `python -m backend daily` 一键完成 抓取 → 规则 → 报告 → 推送，适合挂 Windows 任务计划 |

---

## 3. 快速开始

### 3.1 环境要求

- Windows / macOS / Linux，Python ≥ 3.10（开发环境 Python 3.13）
- 可访问外网（天天基金、蛋卷基金均为公开接口）

```powershell
cd E:\fund_platform
pip install pyyaml          # 唯一依赖，若已安装可跳过
# 或者：pip install -e .     # 安装成命令行工具后可直接用 fundmon 命令
```

### 3.2 配置你的持仓

仓库里**不包含**任何人的真实持仓。首次使用：

```powershell
copy config\funds.example.yaml config\funds.yaml
```

然后编辑 `config/funds.yaml`：

- `holdings[].shares`：你持有的份额（支付宝 → 基金 → 持有 → 份额；天天基金同理）
- `holdings[].cost`：期初持仓成本（含在途金额）。没有交易流水时就是截图口径 `资产 − 持仓收益`；开始用「今日操作」记账后，当前成本由账本按移动加权平均成本自动重算，`funds.yaml` 仅作期初基线不被改写
- `holdings[].platform`：持有平台，默认 `alipay`（显示为「支付宝」）；另一可选值 `tiantian`（显示为「天天基金」）。显示名称可在 `platform_labels` 里增改
- `holdings[].in_transit`：已扣款但尚未确认份额的在途金额（默认 0）。在途金额计入市值和平台/大类占比，但不随净值波动；有在途时份额只填已确认部分
- `holdings[].note`：备注（可选），用于记录「份额反推」「等待确认」等口径说明，不参与计算
- `category`：`bond` / `a_core` / `a_satellite` / `overseas` / `gold` 五类之一
- `tracked_index`：关联的蛋卷指数代码（用于估值定投、回撤加仓），没有就写 `null`
- `index_proxy: true`：表示用相近指数做代理（例如用"创业板"近似"科创创业50"），信号里会注明
- `category_targets`：五大类的目标比例，合计 1.0

> `config/funds.yaml` 已加入 `.gitignore`；日常提交代码用 `git add` 时不会把你的真实金额推到 GitHub。通过「今日操作」录入的真实交易流水保存在本地 `data/fundmon.db` 的 `txn` 表（同样已忽略），不会写回 `funds.yaml`，也不会上传。

### 3.3 跑起来

```powershell
python -m backend status      # 看配置、数据库、最新净值日期
python -m backend update      # 抓取全部持仓基金净值 + 全市场指数估值（约 40 秒）
python -m backend check       # 跑规则，把今天的信号写入数据库
python -m backend report      # 生成 reports/daily-YYYY-MM-DD.md
python -m backend radar       # 打印 PE 分位最低的 12 个指数
python -m backend radar --low # 只看低于低估阈值（默认 30%）的指数，最多 20 条
python -m backend daily       # 一条龙：update → check → report → push
python -m backend serve       # 启动本地 Web 看板并自动打开浏览器（127.0.0.1:8765）
python -m backend dashboard   # 只生成离线快照 reports/dashboard.html（双击可看）
```

### 3.3.1 Web 看板怎么用（不想碰终端就看这里）

1. 双击 `E:\fund_platform\scripts\start_dashboard.bat`（会自动启动本地服务并弹出浏览器页面 `http://127.0.0.1:8765/`）；
2. 页面右上角「一键更新」= 抓净值 → 跑规则 → 生成报告，约 30 秒；也有「抓净值 / 跑规则 / 生成报告」单步按钮；
3. 看板内容：
   - 顶部 5 个指标：总市值、持仓成本、浮动盈亏、今日信号数、低估指数数；
   - 资产配置 vs 目标：环形图 + 每类占比条（竖线是目标位）+ 超配/低配/均衡标签；
   - 今日操作（仅实时模式）：选择基金与操作类型（加仓/买入、在途确认、止盈/卖出、现金分红、红利再投），填日期、金额/份额/确认净值/备注后点「保存并更新分析」；保存后自动重算持仓、成本、在途、规则信号、日报与静态看板；下方「最近操作记录」显示最近 30 笔，可点「撤销」回滚（若撤销会导致后续流水失效会被拒绝）；不会自动联网抓净值，真实数据只写本地数据库；
   - 今日信号：按规则着色，逐条显示对象、动作和完整提示语；
   - 持仓明细：支持按平台（全部 / 支付宝 / 天天基金）筛选、按名称/代码搜索，点击「市值 / 盈亏 / 收益率 / 占比」表头排序；每条持仓带平台标签，有在途金额的显示「在途 X」；
   - 净值走势：下拉切换基金，3月/6月/1年/全部区间，鼠标悬停看某一天净值与涨跌；
   - 估值定投倍数、低位指数雷达（可按「仅持仓相关 ★」筛选）；
4. 每天 `daily` 跑完后同时刷新 `reports/dashboard.html`，不启动服务也能双击它看离线快照（离线模式隐藏任务按钮与交易录入入口）；
5. 看板只监听本机 `127.0.0.1`，不对外网开放；关掉命令行窗口即停止服务；
6. 不用 Node、不用 Docker、不用装任何前端依赖——前端是内联在 `frontend/index.html` 里的原生 HTML/CSS/JS，后端是 Python 标准库的 `ThreadingHTTPServer`。

### 3.3.2 Markdown 日报包含的章节

1. 账户概览（总市值、持仓成本、浮盈亏、收益率、平台分布、在途金额、最好/最差基金）
2. 最近操作记录（最近 10 笔交易流水：日期/基金/操作/金额/份额/已实现盈亏/备注）
3. 今日信号（规则、对象、动作、具体提示语）
4. 资产配置 vs 目标（各类市值、占比、偏离、超配/低配/均衡）
5. 估值定投倍数（绑定指数的 PE 分位、蛋卷状态、定投倍数、主定投基金）
6. 持仓明细（按市值降序，含平台、份额、净值、日涨跌、市值、成本、盈亏、收益率、占比）
7. 指数估值低位雷达（全市场 PE 分位 < 阈值，★ 标出与持仓相关的）
8. 规则与口径说明 + 免责声明

### 3.4 设为每日自动运行

**方式 A：任务计划程序（推荐）**

```powershell
# 每天 21:20 自动跑一次（此时 A 股净值已更新；QDII 为 T+1，会在次日补上）
schtasks /Create /SC DAILY /ST 21:20 /TN "FundSentinel" /TR "cmd /c cd /d E:\fund_platform && python -m backend daily >> logs\daily.log 2>&1"
schtasks /Run /TN "FundSentinel"     # 立即测试一次
schtasks /Query /TN "FundSentinel" /V /FO LIST
```

或者用仓库自带脚本：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1
```

**方式 B：手动 / 其他机器**

```bash
python -m backend daily
```

> 建议：A 股交易日 20:30 后跑，QDII 净值第二天才公布；周末和节假日重复跑同一天的数据不会产生重复信号（唯一约束去重）。

---

## 4. 规则详解（`config/rules.yaml`）

所有规则共享两个机制：

- **冷却期 `cooldown_days`**：同一规则对同一对象两次触发的最短间隔，避免每天轰炸。
- **只提示不下单**：信号写入 `signal` 表并在报告里展示；要不要操作、操作多少由你决定。

### 4.1 估值定投倍数 `valuation_dca`

按蛋卷 **PE 历史百分位**把指数分三档，映射到"本月基准定投额"的倍数：

| PE 分位 | 倍数 | 含义 |
|---|---|---|
| < 30% | 1.5x | 加码 |
| 30% ~ 70% | 1.0x | 标准（不产生信号） |
| ≥ 70% | 0.5x | 减半 |

`bindings` 把指数绑定到一只"主定投基金"。同一指数在你持仓里可能有多只基金，只提示第一只，避免重复。

### 4.2 止盈阶梯 `take_profit`（状态机）

针对卫星仓位（`a_satellite`），解决"赚了20%没卖、跌回原点"的问题：

- 持有收益率 ≥ 30% → 提示卖出当前持仓的一半（第 1 档）
- 持有收益率 ≥ 50% → 再提示卖出当前持仓的一半（第 2 档）
- 收益率回落到 `reset_below: 0.15` 以下 → 状态重置，允许下一轮止盈
- `min_market_value` 过滤掉几十块钱的迷你仓，避免对 36 元的仓位喊"卖一半"

状态保存在 `rule_state` 表，重启不丢。

### 4.3 大类再平衡 `rebalance`

- 某类占比偏离目标超过 `band`（默认 5 个百分点）且金额差额 ≥ `min_amount`（默认 200 元）时提示；
- **低配 → 提示用下次新增资金补**（买入金额 = 目标市值 − 当前市值）；
- **超配 → 提示停止加仓 / 分批减到目标**；
- 优先补 `priority` 列表里靠前的类别；
- 这是"用新钱把弹药往低处搬"的调仓思路，不强迫你卖掉浮亏的高配仓位。

### 4.4 回撤加仓 `drawdown_buy`

- 计算基金净值相对近 `lookback_days`（默认 250 个交易日）高点的回撤；
- 回撤 ≤ `drawdown`（默认 −15%）**且**关联指数 PE 分位 ≤ `max_index_percentile`（默认 0.50）才提示；
- `require_index: true`：没有关联指数估值的主动基金不提示——避免"只要跌了就喊加仓"；
- 提示语明确写"用计划内的增量资金分批加仓（单次不超过总资产 5%）"。

### 4.5 单只仓位上限 `position_cap`

单只基金（默认不含债券）市值占总资产超过 `max_weight`（默认 8%）时提醒：后续新资金不再加仓，避免"越跌越买成重仓"。

---

## 5. 推送配置（飞书机器人）

1. 飞书群 → 设置 → 群机器人 → 添加"自定义机器人" → 复制 Webhook 地址；
2. 编辑 `config/settings.yaml`：

```yaml
notify:
  enabled: true
  channel: feishu
  webhook: "https://open.feishu.cn/open-apis/bot/v2/hook/xxxxxxxx"
  send_when_no_signal: false   # 无信号是否也推送（默认否，只在有触发时提醒）
```

3. 测试：`python -m backend push`。

> 安全提示：webhook 相当于发消息的钥匙，入库/截图时请打码。`settings.yaml` 里的 webhook 默认为空。

---

## 6. 数据来源与口径

| 数据 | 来源 | 说明 |
|---|---|---|
| 基金历史净值、日涨跌 | 天天基金 `https://fund.eastmoney.com/pingzhongdata/{code}.js` | 公开页面脚本；`Data_netWorthTrend`（单位净值、`equityReturn` 为百分数，入库时 ÷100）、`Data_ACWorthTrend`（累计净值） |
| 指数 PE/PB/分位/股息率/估值状态 | 蛋卷基金 `https://danjuanfunds.com/djapi/index_eva/dj` | 公开 JSON，需 UA；只提供**当前快照**，无历史序列；分位按蛋卷口径（近若干年 PE/PB 历史百分位，0~1） |
| 持仓份额与成本 | 用户从支付宝《基金资产证明》《基金交易明细》、天天基金持仓页整理后手工写入 `config/funds.yaml` | 本工具不连接支付宝或天天基金账户 |

**盈亏口径**：`市值 = 份额 × 最新单位净值 + 在途金额`；`浮动盈亏 = 市值 − cost`。`cost` 为期初持仓成本叠加交易流水后的剩余持仓成本（含在途）：买入增加成本与份额（或记在途）、在途确认只把在途转份额、卖出按移动加权平均成本扣减并计算已实现盈亏、现金分红冲减成本、红利再投只增份额。交易流水保存在本地 SQLite `txn` 表，可撤销（软删除）；`config/funds.yaml` 保持期初基线不改写。在途金额是已扣款未确认份额的钱，计入市值与占比，但不随净值涨跌。不含赎回费、个税；QDII 净值 T+1，报告中会显示各自的净值日期。
**天天基金口径说明**：若从持仓截图整理，`cost = 资产 − 持仓收益`，已确认份额 `shares = (资产 − 在途) ÷ 最新净值`；新买入尚未确认份额时先记为 `in_transit`，确认后再更新 `shares` 并把 `in_transit` 减回 0。按份额反推时可能有小数位四舍五入，与截图金额相差几分钱属正常。

**已知限制**：

- 蛋卷接口无历史分位序列，历史分位需要本项目每天跑 `update` 自己攒；首次使用时只有当天快照。
- 蛋卷有部分长尾指数没有覆盖（如国证绿色电力），这类持仓 `tracked_index` 为 `null`，不参与估值定投/回撤加仓（仍参与止盈、再平衡、仓位上限）。
- 分红/拆分以天天基金单位净值为准，若某基金发生大额分红导致单位净值下台阶，回撤规则可能误报，需要人工核对公告。
- 数据源是公开非官方接口，可能改版或限流；抓取失败会写入日志并继续跑其他基金，不会中断整条流水线。

---

## 7. 项目结构

```
fund_platform/
├── AGENTS.md                  # AI/开发者必须遵守的项目开发规范
├── docs/
│   ├── PRODUCT.md             # 产品需求与数据口径
│   ├── ARCHITECTURE.md        # 技术架构与分层
│   ├── DATABASE.md            # SQLite 表结构与读写约定
│   ├── API.md                 # HTTP 接口与 CLI 契约
│   ├── DECISIONS.md           # 重要技术决策（ADR）
│   ├── ROADMAP.md             # 开发路线图与验收标准
│   └── ARCHITECTURE_REVIEW.md # 架构劣化审查机制与记录
├── project-memory/
│   ├── CURRENT_STATE.md       # 当前项目状态
│   ├── TASKS.md               # 待办事项与待确认事项
│   ├── CHANGELOG.md           # 开发变更记录
│   └── HANDOFF.md             # 对话交接文件
├── backend/                   # Python 后端包（python -m backend ...）
│   ├── cli.py                 # 命令行参数解析与控制台输出
│   ├── config.py              # YAML 加载 + 默认值合并
│   ├── db.py                  # SQLite 表结构与读写（nav/index_eva/signal/rule_state/run_log/txn）
│   ├── ledger.py              # 交易账本：流水重放、有效持仓、校验、撤销
│   ├── calc.py                # 市值/盈亏/配置/回撤/倍数
│   ├── rules.py               # 五个规则 + 冷却期 + 状态机
│   ├── radar.py               # 低位指数雷达
│   ├── presenters.py          # 信号展示唯一事实来源（规则名/动作文案/对象）
│   ├── report.py              # Markdown 日报
│   ├── notify.py              # 飞书推送
│   ├── dashboard.py           # 看板视图数据组装、渲染与静态快照
│   ├── tasks.py               # 任务编排唯一实现（CLI 与 Web 共用）
│   ├── web.py                 # 本地 Web 服务传输层（Handler/serve）
│   └── fetch/
│       ├── eastmoney.py       # 天天基金净值
│       └── danjuan.py         # 蛋卷指数估值
├── frontend/
│   └── index.html             # 单页前端（CSS/JS 全内联，无外部依赖）
├── config/
│   ├── funds.example.yaml     # 持仓模板（份额/成本置 0）
│   ├── funds.yaml             # 你的真实持仓（.gitignore，不入库）
│   ├── rules.yaml             # 五类规则
│   └── settings.yaml          # 路径、估值阈值、抓取、推送
├── scripts/
│   ├── daily.bat              # Windows 每日执行脚本
│   ├── start_dashboard.bat    # 双击启动 Web 看板
│   └── register_task.ps1      # 注册任务计划
├── tests/test_core.py         # 23 个离线单元测试（含账本重算、Web 交易接口、展示一致性与任务编排）
├── data/, reports/, logs/     # 运行时生成（均不入库）
└── README.md
```

---

## 8. 开发与测试

```powershell
python -m unittest discover -s tests -v   # 23 个离线测试，不访问网络（含账本与 Web 接口）
python -m backend daily                   # 端到端跑一遍
```

SQLite 表：`nav`（净值）、`index_eva`（估值快照）、`signal`（信号，`UNIQUE(date, rule_id, fund_code, action)` 去重）、`rule_state`（规则状态/冷却）、`run_log`（运行日志）、`txn`（交易流水账本，软删除撤销）。详见 [`docs/DATABASE.md`](docs/DATABASE.md)。

> 后续 AI 协作：先读 [`AGENTS.md`](AGENTS.md)、[`project-memory/HANDOFF.md`](project-memory/HANDOFF.md) 与相关 `docs/`；每次完成任务后同步更新 `project-memory/`。

---

## 9. 路线图

- [x] v0.1 净值/估值抓取、SQLite、账户概览、五类规则、日报、低位雷达、飞书推送（可选）
- [x] v0.4 本地 Web 看板（原生 HTML/CSS/JS + Python 内置 HTTP 服务，含离线静态快照，不引入重后端）
- [x] v0.5 多平台持仓与在途金额：`platform`（支付宝 / 天天基金）筛选与分组统计，`in_transit` 计入市值但不随净值波动
- [x] v0.6 工程架构与协作文档体系（backend/frontend 分离、`docs/`、`project-memory/`、`AGENTS.md`、架构审查机制）
- [x] v0.7 技术债清理：信号展示与任务编排各收敛为单一事实来源（`presenters.py`、`tasks.py`、`dashboard.py`）
- [x] v0.8 交易流水 / 今日操作录入（实时看板手工表单 + SQLite 账本 + 移动加权成本重算 + 自动刷新分析与撤销）
- [ ] 后续版本（交易明细批量导入、回测与自建分位、资金预算分配、前端增强）见 [`docs/ROADMAP.md`](docs/ROADMAP.md) 与 [`project-memory/TASKS.md`](project-memory/TASKS.md)

---

## 10. 免责声明

本项目仅用于个人学习与投资记录自动化，所有数据来自第三方公开接口，可能存在延迟、缺失或错误；所有"信号"均为按预设规则的机械计算，不构成任何投资建议或收益承诺。因使用本工具产生的任何投资决策与后果由使用者自行承担。