"""Market-data source adapters. Metrics never talk to a vendor directly."""

from get_portfolio.sources.chain import fetch_price_history, history_is_sufficient

__all__ = ["fetch_price_history", "history_is_sufficient"]
