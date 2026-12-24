"""每日 Markdown 报告生成。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .calc import portfolio_snapshot, valuation_tier
from .config import Config
from .ledger import list_transactions
from .presenters import action_label, rule_name, signal_object
from .radar import EVA_LABELS, build_radar, radar_table


def _fmt_money(v: float | None) -> str:
    if v is None:
        return "—"
    return f"{v:,.2f}"


def _fmt_pct(v: float | None, signed: bool = True) -> str:
    if v is None:
        return "—"
    return f"{v:+.2%}" if signed else f"{v:.2%}"


def build_report(db, cfg: Config, date: str | None = None) -> tuple[str, str]:
    """返回 (报告日期, Markdown 文本)。"""
    snap = portfolio_snapshot(db, cfg)
    report_date = date or snap["date"] or datetime.now().strftime("%Y-%m-%d")
    rcfg = cfg.settings.get("report", {})
    vcfg = cfg.settings.get("valuation", {})
    low_pct = float(vcfg.get("low_percentile", 0.30))
    top_n = int(rcfg.get("top_signals", 30))

    lines: list[str] = []
    w = lines.append
    w(f"# 基金哨兵 · 每日报告（{report_date}）")
    w("")
    w(f"- 净值日期：{snap['date'] or '暂无数据'}　|　估值快照日期：{snap['eva_date'] or '暂无数据'}")
    w(f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}　|　数据来源：天天基金（净值）、蛋卷基金（指数估值）")
    if snap["missing_nav"]:
        w(f"- ⚠ 未取到净值的基金：{', '.join(snap['missing_nav'])}（按成本计入配置比例）")
    w("")

    # 一、账户概览
    w("## 一、账户概览")
    w("")
    w("| 指标 | 数值 |")
    w("|---|---:|")
    w(f"| 持仓基金数 | {len(snap['positions'])} 只 |")
    w(f"| 总市值 | {snap['total_value']:,.2f} 元 |")
    w(f"| 累计净投入（成本） | {snap['total_cost']:,.2f} 元 |")
    w(f"| 累计浮盈/亏 | {snap['total_pnl']:+,.2f} 元 |")
    w(f"| 累计收益率 | {_fmt_pct(snap['total_ret'])} |")
    w("")
    if snap.get("by_platform"):
        parts = [
            f"{p['label']} {p['value']:,.2f} 元（{p['count']} 只，成本 {p['cost']:,.2f}，盈亏 {p['pnl']:+,.2f}）"
            for p in sorted(snap["by_platform"].values(), key=lambda x: -x["value"])
        ]
        w("- 平台分布：" + "　|　".join(parts))
    if snap.get("total_in_transit"):
        w(f"- 其中在途金额（已扣款未确认份额）：{snap['total_in_transit']:,.2f} 元，计入市值但不随净值波动")
    if snap["positions"]:
        best = max((p for p in snap["positions"] if p.ret is not None), key=lambda p: p.ret, default=None)
        worst = min((p for p in snap["positions"] if p.ret is not None), key=lambda p: p.ret, default=None)
        if best and worst:
            w(f"- 表现最好：{best.holding.name}（{best.holding.code}）{_fmt_pct(best.ret)}")
            w(f"- 表现最差：{worst.holding.name}（{worst.holding.code}）{_fmt_pct(worst.ret)}")
            w("")

    # 二、最近操作记录
    w("## 二、最近操作记录")
    w("")
    txns = list_transactions(db, cfg, limit=10)
    if not txns:
        w("_暂无操作记录。在实时看板「今日操作」里记录加仓、止盈、分红或在途确认后，会自动刷新此表。_")
    else:
        w("| 日期 | 基金 | 操作 | 金额（元） | 份额 | 已实现盈亏（元） | 备注 |")
        w("|---|---|---|---:|---:|---:|---|")
        for t in txns:
            op = t["kind_label"] + ("（在途）" if t["pending"] else "")
            amt = _fmt_money(t["amount"]) if t["amount"] > 0 else "—"
            sh = f"{t['shares']:,.4f}" if t["shares"] > 0 else "—"
            realized = _fmt_money(t["realized_pnl"]) if t.get("realized_pnl") is not None else "—"
            note = str(t.get("note") or "").replace("|", "｜")
            w(f"| {t['date']} | {t['name']}（{t['code']}） | {op} | {amt} | {sh} | {realized} | {note or '—'} |")
    w("")

    # 三、今日信号
    w("## 三、今日信号")
    w("")
    signals = db.signals(date=report_date, limit=top_n)
    if not signals:
        w("_今日没有触发任何规则。没有信号也是信息：说明当前价格/估值不在你预设的动作区间，按原计划即可。_")
    else:
        w("| 规则 | 对象 | 动作 | 提示 |")
        w("|---|---|---|---|")
        for s in signals:
            rname = rule_name(s["rule_id"])
            act = action_label(s["action"])
            obj = signal_object(s["fund_code"], snap)
            msg = str(s["message"]).replace("|", "｜")
            w(f"| {rname} | {obj} | {act} | {msg} |")
    w("")

    # 四、资产配置
    w("## 四、资产配置 vs 目标")
    w("")
    w("| 大类 | 市值（元） | 当前占比 | 目标占比 | 偏离 | 状态 |")
    w("|---|---:|---:|---:|---:|---|")
    for cat, c in sorted(snap["by_category"].items(), key=lambda kv: -kv[1]["value"]):
        if c["target"] is None:
            status, target = "未设目标", "—"
            dev = "—"
        else:
            dev_v = c["deviation"]
            dev = f"{dev_v:+.1%}"
            target = f"{c['target']:.0%}"
            band = 0.05
            rule = cfg.rule("rebalance")
            if rule:
                band = float(rule.get("band", 0.05))
            status = "超配" if dev_v > band else ("低配" if dev_v < -band else "均衡")
        w(f"| {c['label']} | {_fmt_money(c['value'])} | {c['weight']:.1%} | {target} | {dev} | {status} |")
    w("")
    w(f"**合计**：{snap['total_value']:,.2f} 元（目标比例合计 {sum(cfg.category_targets().values()):.0%}）")
    w("")

    # 五、定投倍数
    w("## 五、估值定投倍数")
    w("")
    dca_rule = cfg.rule("valuation_dca")
    evas = db.latest_eva_map()
    hmap = cfg.holding_map()
    if not dca_rule or not dca_rule.get("bindings"):
        w("_未配置估值定投绑定。_")
    else:
        w("| 指数 | PE分位 | 蛋卷状态 | 定投倍数 | 档位 | 主定投基金 |")
        w("|---|---:|---|---:|---|---|")
        for b in dca_rule["bindings"]:
            idx = b["index"]
            fund = str(b["fund"])
            eva = evas.get(idx)
            h = hmap.get(fund)
            fname = f"{h.name}（{fund}）" if h else fund
            if not eva or eva["pe_pct"] is None:
                w(f"| {idx} | — | — | — | 暂无估值 | {fname} |")
                continue
            tier = valuation_tier(cfg.rules, eva["pe_pct"])
            mult = float(tier.get("mult", 1.0)) if tier else 1.0
            label = tier.get("label", "—") if tier else "—"
            proxy = "（代理）" if h and h.index_proxy else ""
            w(f"| {eva['name']}（{idx}）{proxy} | {eva['pe_pct']:.1%} | {EVA_LABELS.get(eva['eva_type'], eva['eva_type'] or '—')} | {mult:g}x | {label} | {fname} |")
        w("")
        w("> 倍数是相对你**每月基准定投额**的倍数，不是仓位建议；1.0x 表示按原计划投。")
    w("")

    # 六、持仓明细
    w("## 六、持仓明细（按市值降序）")
    w("")
    w("| 代码 | 基金 | 大类 | 平台 | 份额 | 最新净值 | 净值日期 | 日涨跌 | 市值（元） | 成本（元） | 盈亏（元） | 收益率 | 占比 |")
    w("|---|---|---|---|---:|---:|---|---:|---:|---:|---:|---:|---:|")
    for p in sorted(snap["positions"], key=lambda p: -(p.est_value or 0)):
        h = p.holding
        plat = p.platform_label + (f"（在途 {p.in_transit:,.2f}）" if p.in_transit else "")
        w(
            f"| {h.code} | {h.name} | {p.label} | {plat} | {h.shares:,.2f} | "
            f"{(f'{p.unit:.4f}' if p.unit is not None else '—')} | {p.nav_date or '—'} | {_fmt_pct(p.daily_pct)} | "
            f"{_fmt_money(p.market_value)} | {_fmt_money(p.cost)} | {_fmt_money(p.pnl)} | {_fmt_pct(p.ret)} | {_fmt_pct(p.weight, signed=False)} |"
        )
    w("")

    # 七、指数估值低位
    w("## 七、指数估值低位雷达")
    w("")
    w(f"全部指数（{len(evas)} 个）中 PE 分位 < {low_pct:.0%} 的，按分位从低到高：")
    w("")
    low = build_radar(db, cfg, top_n=15, max_percentile=low_pct)
    w(radar_table(low))
    w("")
    w("## 八、规则与口径说明")
    w("")
    w("1. 估值分位来自蛋卷基金公开估值表（PE/PB 历史百分位，0~1），仅代表指数层面，不代表单只基金；标 ★ 表示与你持仓相关，代理指数只作近似参考。")
    w("2. 盈亏 = 最新市值 − 持仓成本。持仓成本按移动加权平均法核算：买入（含在途）增加成本，卖出按份额比例减少对应成本，现金分红冲减成本，红利再投增加份额、成本不变；卖出已实现盈亏在操作记录中单列，未计赎回费与个税（金额均按实际收付口径填写）。")
    w("3. 所有信号只是按你预设规则的机械提示；QDII 净值通常 T+1 公布，日期以最后一期净值为准。")
    if rcfg.get("disclaimer"):
        w(f"4. {rcfg['disclaimer']}")
    w("")
    return report_date, "\n".join(lines)


def write_report(db, cfg: Config, date: str | None = None) -> Path:
    report_date, text = build_report(db, cfg, date=date)
    cfg.reports_dir.mkdir(parents=True, exist_ok=True)
    path = cfg.reports_dir / f"daily-{report_date}.md"
    path.write_text(text, encoding="utf-8")
    return path