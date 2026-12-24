# 对话交接（HANDOFF）

> 用途：新会话 / 下一个 AI 从这里快速接手，不必回读历史对话。
> 最后更新：2026-12-24
> 交接时仓库状态：v0.6 工程架构与协作文档体系完成，已提交并推送（最新提交见 `git log --oneline -5`）。

## 1. 一句话现状

基金哨兵是本地 Python 3.13 + SQLite + 单页原生前端的个人基金监控工具，已支持 33 只多平台持仓（支付宝 + 天天基金，含在途金额）、五类规则、日报、辐射雷达与本地 Web 看板；本轮刚完成 `backend/` + `frontend/` 目录重构，并建立了 `AGENTS.md`、完整 `docs/` 与 `project-memory/` 体系。

## 2. 接手必读（按顺序）

1. `AGENTS.md` —— 开发规范与文档地图（最高优先级）。
2. `project-memory/CURRENT_STATE.md` —— 当前状态、数据规模、命令、已知债务。
3. `project-memory/TASKS.md` —— 当前待办与待用户确认事项。
4. 与任务相关的 `docs/`：架构看 `ARCHITECTURE.md`，表结构看 `DATABASE.md`，接口/命令看 `API.md`，决策背景看 `DECISIONS.md`，排期看 `ROADMAP.md`，架构审查看 `ARCHITECTURE_REVIEW.md`。

## 3. 本轮完成了什么

- 目录迁移：`fundmon/` → `backend/`（入口 `python -m backend`）；`fundmon/web/index.html` → `frontend/index.html`；`backend/web.py` 的 `INDEX_FILE` 指向根目录 `frontend/index.html`。旧 `fundmon/` 与 `backend/web/` 目录已不存在。
- 同步修改：`scripts/daily.bat`、`scripts/start_dashboard.bat`、`tests/test_core.py` import、`pyproject.toml`、`README.md`。
- 删除 `docs/DESIGN.md`，拆分为 `PRODUCT / ARCHITECTURE / DATABASE / API / DECISIONS / ROADMAP` 六份，并新增 `ARCHITECTURE_REVIEW.md`。
- 写入根目录 `AGENTS.md`（用户提供的第 1–10 节规范 + 附录文档地图）。
- 建立 `project-memory/` 四件套（本文件所在目录）。
- 完成首次基线架构审查：2 项 P1、3 项 P2 已登记。
- 提交历史（本轮）：`29430cc`（代码/脚本/README/测试重构）→ `e473e3a`（AGENTS + docs）→ 本 memory 文件提交（见 `git log -1`）。

## 4. 已验证（2026-12-24 全部通过）

- `python -m unittest discover -s tests`：14 个用例全部通过（离线）。
- `python -m backend status`：33 只持仓 / 43,398 条净值 / 63 个指数 / 13 条信号；总市值、成本、盈亏与重构前一致。
- `python -m backend dashboard`：成功重新生成 `reports/dashboard.html`。
- `python -m backend serve --no-open` + `shot.py` 无头浏览器：实时模式 `live=true`、`/api/overview` 33 只 / 2 平台、`/api/nav` 30 个点、非法任务 400；页面 consoleErrors 0、平台筛选 6 行、KPI 正常；验证后进程已停止，8765 端口空闲。
- `cmd /c scripts\daily.bat`：退出码 0；33/33 净值、63 指数、0 条新信号（幂等）、日报与看板刷新成功。

> 踩坑：迁移时把旧 `__pycache__/*.cpython-314.pyc` 一起带进了 `backend/`，加上 13:50 遗留的旧 `python -m fundmon serve` 进程占着 8765，第一次实时接口报 `Holding.__init__() got an unexpected keyword argument 'platform'`。已清理 pycache 并杀掉残留进程；以后遇到 "旧字段缺失" 类怪错，先查是否旧进程/旧字节码，并清理 `__pycache__`。

## 5. 下一步建议（按优先级）

1. **v0.7 技术债**（详见 `TASKS.md` P1）：
   - AR-20261224-1：抽共享信号展示 helper，消除 `report.py` / `web.py` 的文案分叉；
   - AR-20261224-2：收敛任务流水线到共享模块，去掉 `cli.cmd_daily` 与 `web.run_task` 双实现；
   - AR-20261224-3：补 config/db/notify/fetch 异常/CLI 的离线单测。
3. **向用户确认**（不要擅自改用户配置）：
   - `category_targets` 是否调整（合并天天基金后债券/卫星超配、宽基/黄金低配）；
   - 在途持仓确认份额后的配置更新；
   - 公开仓库是否要改为 private。
4. 之后按 `ROADMAP.md`：v0.8 交易流水导入 → v0.9 回测与自建分位 → v0.10 预算分配器/报表增强。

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

- 真实持仓：`E:\fund_platform\config\funds.yaml`（已忽略，绝不提交）；模板 `config/funds.example.yaml`。
- 本地数据：`data/fundmon.db`；日志：`logs/`；日报/看板：`reports/`（均忽略）。
- 计划任务：`FundSentinel` 每天 21:20 → `E:\fund_platform\scripts\daily.bat` → `python -m backend daily`。
- 桌面快捷方式：`基金哨兵看板.lnk` → `scripts/start_dashboard.bat` → `python -m backend serve`。
- GitHub：`https://github.com/An-meng01/fund-sentinel`（public，main）。`gh` CLI 不可用，`git push` 可直接用 Windows 凭据。

## 7. 环境与踩坑记录（Windows）

- 当前环境为本地 Windows，Shell 用 **PowerShell**（Bash 工具不可用）。PowerShell 里避免多行 `python -c "..."`（会触发 ScriptBlock 错误），用 here-string 写临时 `.py` 再执行。
- `.bat` 中注释只用 ASCII；设置 `set PYTHONUTF8=1` / `PYTHONIOENCODING=utf-8`；`register_task.ps1` 需要 UTF-8 BOM（Windows PowerShell 5.1）。
- 无头校验脚本：`C:\Users\zengyue\AppData\Local\Doubao\User Data\Profile 2\.doubao\agent_mode\workspace\.skills\html\scripts\shot.py`，CLI 用法 `python shot.py <src> [out.png] --eval "<js>"`；本机 `python playwright` 未安装，只能走 CLI 模式；可传 URL 或本地 HTML。
- 本地 `docker` CLI 存在但 daemon 不可用（npipe 不存在），项目运行时也不需要它。
- 修改组合宇宙（增删持仓）后重算当日信号：旧 `signal`/`rule_state` 会使冷却期阻止新结论，需按 `DATABASE.md` 第 6 节清理后重跑 `check`（注意影响范围）。
- 隐私红线：`config/funds.yaml`、`data/*.db`、`logs/`、`reports/` 绝不提交；`docs/` 与 `project-memory/` 里不写个人金额/份额；提交前必看 `git status`。
- 每个改进完成后提交并推送（用户明确要求）；commit message 用中文 `feat/test/docs/fix/refactor` 前缀。

## 8. 与用户的沟通约定

- 用户是武汉大学计算机学院学生，希望从基础学投资、规则透明；涉及投资建议要区分事实/推测，不保证收益。
- 用户强调：没有明确指令不要创建/写入文件；本轮是用户明确要求建立该架构，所以已落盘。
- 用户要求“每过一次改进就要提交仓库”。
- 不连接支付宝/天天基金账户，不自动交易；本项目只读公开数据，所有买卖由用户手动操作。
- 回答用中文，重要数字注明数据日期与来源；需要用户拍板的事项先问清楚再改配置。