"""数据抓取：天天基金净值 + 蛋卷指数估值。"""
from .danjuan import fetch_index_eva
from .eastmoney import fetch_nav_history

__all__ = ["fetch_nav_history", "fetch_index_eva"]