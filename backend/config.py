"""配置加载：settings.yaml / funds.yaml / rules.yaml。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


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
        p = Path(self.settings["paths"].get(key, ""))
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


def _read_yaml(p: Path) -> dict:
    if not p.exists():
        return {}
    with open(p, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_config(root: Path | str | None = None, settings_path: str | Path | None = None) -> Config:
    root = Path(root) if root else ROOT
    sp = Path(settings_path) if settings_path else root / "config" / "settings.yaml"
    user_settings = _read_yaml(sp)
    settings = _deep_merge(DEFAULTS, user_settings)

    def resolve(p: str) -> Path:
        q = Path(p)
        return q if q.is_absolute() else root / q

    funds = _read_yaml(resolve(settings["paths"]["funds"]))
    rules_doc = _read_yaml(resolve(settings["paths"]["rules"]))
    strategy = _read_yaml(resolve(settings["paths"].get("strategy", "config/strategy.yaml")))
    holdings = [Holding(**h) for h in (funds.get("holdings") or [])]
    rules = [r for r in (rules_doc.get("rules") or []) if r.get("enabled", True)]
    return Config(root=root, settings=settings, funds=funds, rules=rules, holdings=holdings, strategy=strategy)