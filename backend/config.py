"""配置加载：settings.yaml / funds.yaml / rules.yaml，并在加载时做类型/重复/取值校验。"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


class ConfigError(ValueError):
    """配置缺失、类型错误或取值非法（加载时立即报错，避免静默错误）。"""


_ALLOWED_HOLDING_FIELDS = {
    "code", "name", "category", "shares", "cost", "tracked_index", "index_proxy", "platform", "in_transit", "note",
}
_ALLOWED_RULE_FIELDS = {
    "id", "name", "enabled", "cooldown_days", "tiers", "bindings", "review_drawdown", "categories",
    "exclude_codes", "reset_below", "min_market_value", "min_amount", "priority", "max_weight",
    "exclude_categories", "band",
}
_ALLOWED_STRATEGY_FIELDS = {
    "role", "grid_budget", "grid_step", "max_weight",
    "strategy", "profile", "thesis", "indicators",
    "buy_rule", "sell_rule", "exit_rule", "budget_yuan", "triggers",
    # v0.14 策略研究字段：规则族 + 证据/失效/复核/证据日期（可选，供 lint 与 dossier 使用）
    "rule_family", "evidence", "invalidation", "review_triggers", "as_of",
}
_ALLOWED_TRIGGER_FIELDS = {"side", "kind", "ma", "days", "nav", "amount_yuan", "ratio", "label", "lookback", "pct"}
_ALLOWED_MA = {5, 10, 20, 30, 60, 120, 200, 250}
# 触发条件词表：
#   nav_above / nav_below       静态净值阈值（穿越日记一次）
#   ma_above / ma_below         连续 N 日站上/收于均线下方（第 N 日记一次）
#   drawdown_below              自近 lookback 日高点回撤 ≥ pct（首次达标记一次，买）
#   rebound_above               自近 lookback 日低点反弹 ≥ pct（首次达标记一次，卖/减仓）
_ALLOWED_TRIGGER_KINDS = {"nav_above", "nav_below", "ma_above", "ma_below", "drawdown_below", "rebound_above"}
_MA_TRIGGER_KINDS = {"ma_above", "ma_below"}
_WINDOW_TRIGGER_KINDS = {"drawdown_below", "rebound_above"}
_ROLE_NAMES = {"core_value", "grid", "gold", "dca_limited", "bond", "active", "watch"}
_RULE_IDS = {"valuation_dca", "grid", "active_review", "take_profit", "rebalance", "position_cap"}


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


DEFAULTS: dict[str, Any] = {
    "paths": {
        "funds": "config/funds.yaml",
        "rules": "config/rules.yaml",
        "strategy": "config/strategy.yaml",
        "database": "data/fundmon.db",
        "reports": "reports",
    },
    "valuation": {"low_percentile": 0.30, "high_percentile": 0.70},
    "fetch": {
        "timeout_sec": 15,
        "retry": 2,
        "sleep_sec": 0.6,
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
        ),
    },
    "radar": {"top_n": 12, "exclude_types": []},
    "report": {"top_signals": 30, "disclaimer": ""},
    "notify": {"enabled": False, "channel": "feishu", "webhook": "", "send_when_no_signal": False},
    "log_dir": "logs",
}


@dataclass
class Holding:
    code: str
    name: str
    category: str
    shares: float = 0.0
    cost: float = 0.0
    tracked_index: str | None = None
    index_proxy: bool = False
    platform: str = "alipay"     # 持仓平台：alipay / tiantian（可在 funds.yaml 的 platform_labels 扩展）
    in_transit: float = 0.0      # 在途金额（已扣款未确认份额，元）；计入市值但不随净值波动
    note: str = ""


FUND_TYPE_LABELS = {
    "bond": "债基",
    "index": "指数基金",
    "active": "主动基金",
    "gold": "黄金/商品",
}


def fund_type_info(name: str, category: str) -> tuple[str, str, str]:
    """标准基金类型（按大类与名称判断，不把 tracked_index 代理误当成指数基金）。

    返回 (fund_type, fund_type_label, fund_subtype_label)。指数增强归入指数基金，
    子类型单独标注；黄金/商品、债基优先按大类判断。
    """
    raw_name = str(name or "")
    cat = str(category or "")
    compact = raw_name.replace(" ", "").upper()
    if cat == "bond" or "债" in compact:
        return "bond", FUND_TYPE_LABELS["bond"], ""
    if cat == "gold" or "黄金" in compact or "上海金" in compact:
        return "gold", FUND_TYPE_LABELS["gold"], ""
    if "指数增强" in compact:
        return "index", FUND_TYPE_LABELS["index"], "指数增强"
    if any(tok in compact for tok in ("指数", "ETF", "联接")):
        return "index", FUND_TYPE_LABELS["index"], ""
    return "active", FUND_TYPE_LABELS["active"], ""


@dataclass
class Config:
    root: Path
    settings: dict
    funds: dict
    rules: list[dict] = field(default_factory=list)
    holdings: list[Holding] = field(default_factory=list)
    strategy: dict = field(default_factory=dict)

    # ---- 路径 ----
    def path(self, key: str) -> Path:
        raw = (self.settings.get("paths") or {}).get(key)
        if not isinstance(raw, str) or not raw.strip():
            raise ConfigError(f"settings.yaml 缺少或空置 paths.{key}")
        p = Path(raw.strip())
        return p if p.is_absolute() else self.root / p

    @property
    def db_path(self) -> Path:
        return self.path("database")

    @property
    def reports_dir(self) -> Path:
        return self.path("reports")

    @property
    def log_dir(self) -> Path:
        p = Path(self.settings.get("log_dir", "logs"))
        return p if p.is_absolute() else self.root / p

    # ---- 持仓便捷访问 ----
    def holding_map(self) -> dict[str, Holding]:
        return {h.code: h for h in self.holdings}

    def category_labels(self) -> dict[str, str]:
        return self.funds.get("category_labels") or {}

    def platform_labels(self) -> dict[str, str]:
        labels = {"alipay": "支付宝", "tiantian": "天天基金"}
        labels.update(self.funds.get("platform_labels") or {})
        return labels

    def category_targets(self) -> dict[str, float]:
        return {k: float(v) for k, v in (self.funds.get("category_targets") or {}).items()}

    def tracked_codes(self) -> list[str]:
        return [h.code for h in self.holdings]

    def tracked_indices(self) -> list[str]:
        out: list[str] = []
        for h in self.holdings:
            if h.tracked_index and h.tracked_index not in out:
                out.append(h.tracked_index)
        for c in self.funds.get("watch_indices") or []:
            if c not in out:
                out.append(c)
        return out

    def rule(self, rule_id: str) -> dict | None:
        for r in self.rules:
            if r.get("id") == rule_id:
                return r
        return None


def _read_yaml(p: Path, label: str = "配置") -> dict:
    if not p.exists():
        return {}
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{label} 不是合法 YAML：{exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"{label} 顶层必须是映射（键值对）")
    return data


def _validate_funds(funds: dict) -> None:
    holdings = funds.get("holdings") or []
    if not isinstance(holdings, list):
        raise ConfigError("funds.yaml: holdings 必须是列表")
    labels = funds.get("category_labels") or {}
    if not isinstance(labels, dict):
        raise ConfigError("funds.yaml: category_labels 必须是映射")
    allowed_cats = set(labels.keys())
    seen: set[str] = set()
    for i, h in enumerate(holdings):
        where = f"funds.yaml holdings[{i}]"
        if not isinstance(h, dict):
            raise ConfigError(f"{where} 必须是映射")
        unknown = set(h.keys()) - _ALLOWED_HOLDING_FIELDS
        if unknown:
            raise ConfigError(f"{where} 含未知字段：{', '.join(sorted(unknown))}")
        code = h.get("code")
        if not isinstance(code, str) or not code.strip() or len(code) > 20:
            raise ConfigError(f"{where}.code 必须是非空字符串（≤20 字符）")
        if code in seen:
            raise ConfigError(f"funds.yaml: 基金代码重复 {code}")
        seen.add(code)
        if not isinstance(h.get("name"), str) or not h["name"].strip():
            raise ConfigError(f"{where}（{code}）name 不能为空")
        cat = h.get("category")
        if not isinstance(cat, str) or not cat.strip():
            raise ConfigError(f"{where}（{code}）category 不能为空")
        if allowed_cats and cat not in allowed_cats:
            raise ConfigError(f"{where}（{code}）category={cat!r} 不在 category_labels 中")
        for key in ("shares", "cost", "in_transit"):
            if key in h:
                if not _is_num(h[key]) or float(h[key]) < 0:
                    raise ConfigError(f"{where}（{code}）{key} 必须是 ≥0 的有限数字")
        if h.get("tracked_index") is not None and not isinstance(h.get("tracked_index"), str):
            raise ConfigError(f"{where}（{code}）tracked_index 必须是字符串或 null")
        if not isinstance(h.get("index_proxy", False), bool):
            raise ConfigError(f"{where}（{code}）index_proxy 必须是布尔值")
        if not isinstance(h.get("platform", "alipay"), str):
            raise ConfigError(f"{where}（{code}）platform 必须是字符串")
    targets = funds.get("category_targets") or {}
    if not isinstance(targets, dict):
        raise ConfigError("funds.yaml: category_targets 必须是映射")
    for key, val in targets.items():
        if allowed_cats and key not in allowed_cats:
            raise ConfigError(f"funds.yaml category_targets.{key} 不在 category_labels 中")
        if not _is_num(val) or float(val) < 0:
            raise ConfigError(f"funds.yaml category_targets.{key} 必须是 ≥0 的有限数字")


def _validate_rules(rules: list) -> None:
    if not isinstance(rules, list):
        raise ConfigError("rules.yaml: rules 必须是列表")
    seen: set[str] = set()
    for i, r in enumerate(rules):
        where = f"rules.yaml rules[{i}]"
        if not isinstance(r, dict):
            raise ConfigError(f"{where} 必须是映射")
        rid = r.get("id")
        if not isinstance(rid, str) or not rid.strip():
            raise ConfigError(f"{where}.id 不能为空")
        if rid in seen:
            raise ConfigError(f"rules.yaml: 规则 id 重复 {rid}")
        seen.add(rid)
        if rid not in _RULE_IDS:
            raise ConfigError(f"{where}.id={rid!r} 不是支持的规则（{', '.join(sorted(_RULE_IDS))}）")
        unknown = set(r.keys()) - _ALLOWED_RULE_FIELDS
        if unknown:
            raise ConfigError(f"{where}（{rid}）含未知字段：{', '.join(sorted(unknown))}")
        if "enabled" in r and not isinstance(r["enabled"], bool):
            raise ConfigError(f"{where}（{rid}）enabled 必须是布尔值")
        for key in ("cooldown_days", "review_drawdown", "reset_below", "min_market_value", "min_amount", "max_weight"):
            if key in r:
                if not _is_num(r[key]):
                    raise ConfigError(f"{where}（{rid}）{key} 必须是有限数字")
                if key == "max_weight" and not (0 < float(r[key]) <= 1):
                    raise ConfigError(f"{where}（{rid}）max_weight 必须在 (0, 1] 内")
                if key in ("min_market_value", "min_amount") and float(r[key]) < 0:
                    raise ConfigError(f"{where}（{rid}）{key} 不能为负")
        tiers = r.get("tiers")
        if tiers is not None:
            if not isinstance(tiers, list):
                raise ConfigError(f"{where}（{rid}）tiers 必须是列表")
            for j, t in enumerate(tiers):
                if not isinstance(t, dict):
                    raise ConfigError(f"{where}.tiers[{j}] 必须是映射")
                if rid == "take_profit":
                    if not _is_num(t.get("gain")) or "sell_ratio" not in t or not _is_num(t.get("sell_ratio")):
                        raise ConfigError(f"{where}.tiers[{j}] 需要 gain 与 sell_ratio 数值")
                    if not (0 < float(t["sell_ratio"]) <= 1):
                        raise ConfigError(f"{where}.tiers[{j}].sell_ratio 必须在 (0, 1] 内")
                elif rid == "valuation_dca":
                    if not _is_num(t.get("below")) or not _is_num(t.get("mult")):
                        raise ConfigError(f"{where}.tiers[{j}] 需要 below 与 mult 数值")
        if rid == "valuation_dca":
            bindings = r.get("bindings") or []
            if not isinstance(bindings, list):
                raise ConfigError(f"{where}（{rid}）bindings 必须是列表")
            for j, b in enumerate(bindings):
                if not isinstance(b, dict) or not isinstance(b.get("fund"), str) or not isinstance(b.get("index"), str):
                    raise ConfigError(f"{where}.bindings[{j}] 需要 index 与 fund 字符串")
        if rid == "rebalance" and "priority" in r and not isinstance(r["priority"], list):
            raise ConfigError(f"{where}（{rid}）priority 必须是列表")


def _validate_strategy(strategy: dict) -> None:
    if not isinstance(strategy, dict):
        raise ConfigError("strategy.yaml 顶层必须是映射")
    review_days = strategy.get("review_days")
    if review_days is not None and (not _is_num(review_days) or float(review_days) <= 0):
        raise ConfigError("strategy.yaml review_days 必须 >0")
    risk = strategy.get("risk_budget")
    if risk is not None and (not _is_num(risk) or not (0 < float(risk) <= 1)):
        raise ConfigError("strategy.yaml risk_budget 必须在 (0, 1] 内")
    limited = strategy.get("limited_dca_codes")
    if limited is not None and (not isinstance(limited, list) or not all(isinstance(x, str) for x in limited)):
        raise ConfigError("strategy.yaml limited_dca_codes 必须是字符串列表")
    funds = strategy.get("funds")
    if funds is None:
        return
    if not isinstance(funds, dict):
        raise ConfigError("strategy.yaml funds 必须是映射")
    for code, spec in funds.items():
        where = f"strategy.yaml funds.{code}"
        if not isinstance(spec, dict):
            raise ConfigError(f"{where} 必须是映射")
        unknown = set(spec.keys()) - _ALLOWED_STRATEGY_FIELDS
        if unknown:
            raise ConfigError(f"{where} 含未知字段：{', '.join(sorted(unknown))}")
        if "role" in spec and spec["role"] not in _ROLE_NAMES:
            raise ConfigError(f"{where}.role={spec['role']!r} 不在支持列表")
        if "grid_budget" in spec and (not _is_num(spec["grid_budget"]) or float(spec["grid_budget"]) < 0):
            raise ConfigError(f"{where}.grid_budget 必须 ≥0")
        if "grid_step" in spec and (not _is_num(spec["grid_step"]) or not (0 < float(spec["grid_step"]) <= 0.5)):
            raise ConfigError(f"{where}.grid_step 必须在 (0, 0.5] 内")
        if "max_weight" in spec and (not _is_num(spec["max_weight"]) or not (0 < float(spec["max_weight"]) <= 1)):
            raise ConfigError(f"{where}.max_weight 必须在 (0, 1] 内")
        for key in ("strategy", "profile", "thesis", "buy_rule", "sell_rule", "exit_rule"):
            if key in spec and not isinstance(spec[key], str):
                raise ConfigError(f"{where}.{key} 必须是字符串")
        if "indicators" in spec:
            if not isinstance(spec["indicators"], list) or not all(isinstance(x, str) and x.strip() for x in spec["indicators"]):
                raise ConfigError(f"{where}.indicators 必须是非空字符串列表")
        if "rule_family" in spec:
            rf = spec["rule_family"]
            if not isinstance(rf, str) or not rf.strip():
                raise ConfigError(f"{where}.rule_family 必须是非空字符串")
        for key in ("evidence", "invalidation", "review_triggers"):
            if key in spec:
                if not isinstance(spec[key], list) or not all(isinstance(x, str) and x.strip() for x in spec[key]):
                    raise ConfigError(f"{where}.{key} 必须是非空字符串列表")
        if "as_of" in spec:
            raw_date = spec["as_of"]
            ok_date = isinstance(raw_date, str) and len(raw_date) == 10
            if ok_date:
                try:
                    date.fromisoformat(raw_date)
                except ValueError:
                    ok_date = False
            if not ok_date:
                raise ConfigError(f"{where}.as_of 必须是 YYYY-MM-DD 日期字符串")
        if "budget_yuan" in spec and (not _is_num(spec["budget_yuan"]) or float(spec["budget_yuan"]) < 0):
            raise ConfigError(f"{where}.budget_yuan 必须 ≥0")
        if "triggers" in spec:
            triggers = spec["triggers"]
            if not isinstance(triggers, list):
                raise ConfigError(f"{where}.triggers 必须是列表")
            for j, trig in enumerate(triggers):
                twhere = f"{where}.triggers[{j}]"
                if not isinstance(trig, dict):
                    raise ConfigError(f"{twhere} 必须是映射")
                unknown_t = set(trig.keys()) - _ALLOWED_TRIGGER_FIELDS
                if unknown_t:
                    raise ConfigError(f"{twhere} 含未知字段：{', '.join(sorted(unknown_t))}")
                side = trig.get("side")
                kind = trig.get("kind")
                if side not in ("buy", "sell"):
                    raise ConfigError(f"{twhere}.side 必须是 buy 或 sell")
                if kind not in _ALLOWED_TRIGGER_KINDS:
                    raise ConfigError(f"{twhere}.kind 必须是 {' / '.join(sorted(_ALLOWED_TRIGGER_KINDS))}")
                if kind in _MA_TRIGGER_KINDS:
                    if not isinstance(trig.get("ma"), int) or isinstance(trig.get("ma"), bool) or trig["ma"] not in _ALLOWED_MA:
                        raise ConfigError(f"{twhere}.ma 必须是 {sorted(_ALLOWED_MA)} 之一")
                    days = trig.get("days", 3)
                    if not isinstance(days, int) or isinstance(days, bool) or not (1 <= days <= 60):
                        raise ConfigError(f"{twhere}.days 必须是 1~60 的整数")
                elif kind in _WINDOW_TRIGGER_KINDS:
                    lb = trig.get("lookback")
                    if not isinstance(lb, int) or isinstance(lb, bool) or not (10 <= lb <= 250):
                        raise ConfigError(f"{twhere}.lookback 必须是 10~250 的整数（交易日数）")
                    if not _is_num(trig.get("pct")) or not (0 < float(trig["pct"]) <= 0.5):
                        raise ConfigError(f"{twhere}.pct 必须在 (0, 0.5] 内（小数，如 0.12 表示 12%）")
                else:
                    if not _is_num(trig.get("nav")) or float(trig["nav"]) <= 0:
                        raise ConfigError(f"{twhere}.nav 必须是 >0 的数字")
                    if "days" in trig and (not isinstance(trig["days"], int) or isinstance(trig["days"], bool) or trig["days"] < 1):
                        raise ConfigError(f"{twhere}.days 必须是正整数")
                if side == "buy":
                    if not _is_num(trig.get("amount_yuan")) or float(trig["amount_yuan"]) <= 0:
                        raise ConfigError(f"{twhere}.amount_yuan 必须是 >0 的数字")
                else:
                    has_amt = "amount_yuan" in trig
                    has_ratio = "ratio" in trig
                    if has_amt == has_ratio:
                        raise ConfigError(f"{twhere} 卖出触发必须且只能配置 amount_yuan 或 ratio 之一")
                    if has_amt and (not _is_num(trig["amount_yuan"]) or float(trig["amount_yuan"]) <= 0):
                        raise ConfigError(f"{twhere}.amount_yuan 必须是 >0 的数字")
                    if has_ratio and (not _is_num(trig["ratio"]) or not (0 < float(trig["ratio"]) <= 1)):
                        raise ConfigError(f"{twhere}.ratio 必须在 (0, 1] 内")
                if "label" in trig and not isinstance(trig["label"], str):
                    raise ConfigError(f"{twhere}.label 必须是字符串")


def load_config(root: Path | str | None = None, settings_path: str | Path | None = None) -> Config:
    root = Path(root) if root else ROOT
    sp = Path(settings_path) if settings_path else root / "config" / "settings.yaml"
    user_settings = _read_yaml(sp, "settings.yaml")
    settings = _deep_merge(DEFAULTS, user_settings)
    for key in ("funds", "rules", "strategy", "database", "reports"):
        if not isinstance((settings.get("paths") or {}).get(key), str) or not (settings["paths"][key]).strip():
            raise ConfigError(f"settings.yaml 缺少或空置 paths.{key}")

    def resolve(p: str) -> Path:
        q = Path(p)
        return q if q.is_absolute() else root / q

    funds = _read_yaml(resolve(settings["paths"]["funds"]), "funds.yaml")
    rules_doc = _read_yaml(resolve(settings["paths"]["rules"]), "rules.yaml")
    strategy = _read_yaml(resolve(settings["paths"]["strategy"]), "strategy.yaml")
    _validate_funds(funds)
    raw_rules = rules_doc.get("rules") or []
    _validate_rules(raw_rules)
    _validate_strategy(strategy)
    holdings: list[Holding] = []
    for h in funds.get("holdings") or []:
        clean = dict(h)
        clean.setdefault("shares", 0.0)
        clean.setdefault("cost", 0.0)
        clean.setdefault("in_transit", 0.0)
        holdings.append(Holding(**clean))
    rules = [r for r in raw_rules if r.get("enabled", True)]
    return Config(root=root, settings=settings, funds=funds, rules=rules, holdings=holdings, strategy=strategy)