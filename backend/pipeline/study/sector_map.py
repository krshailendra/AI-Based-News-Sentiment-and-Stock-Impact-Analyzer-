"""Reviewed mapping: NSE industry (Nifty 500 list) -> sectoral index candidates
(guideline 16). Index names are the exact `Index Name` values in NSE's daily
ind_close_all file. For each event the first candidate with prices covering its
estimation window is used; industries with none fall back to an equal-weighted
portfolio of Nifty 500 stocks in that industry (labelled EW:<industry>)."""
from __future__ import annotations

MARKET_INDEX = "Nifty 500"
ROBUSTNESS_INDEX = "Nifty 50"

SECTOR_INDEX_CANDIDATES: dict[str, list[str]] = {
    "Financial Services": ["Nifty Financial Services"],
    "Capital Goods": ["Nifty Capital Goods", "Nifty India Manufacturing"],
    "Healthcare": ["Nifty Healthcare Index", "Nifty Pharma"],
    "Automobile and Auto Components": ["Nifty Auto"],
    "Fast Moving Consumer Goods": ["Nifty FMCG"],
    "Chemicals": ["Nifty Chemicals"],
    "Information Technology": ["Nifty IT"],
    "Consumer Services": ["Nifty Consumer Services", "Nifty India Consumption"],
    "Metals & Mining": ["Nifty Metal"],
    "Power": ["Nifty Power", "Nifty Energy"],
    "Oil Gas & Consumable Fuels": ["Nifty Oil & Gas", "Nifty Energy"],
    "Consumer Durables": ["Nifty Consumer Durables"],
    "Services": ["Nifty Services Sector"],
    "Realty": ["Nifty Realty"],
    "Construction": ["Nifty Construction", "Nifty Infrastructure"],
    "Construction Materials": ["Nifty Cement"],
    "Telecommunication": ["Nifty Telecommunications"],
    "Media Entertainment & Publication": ["Nifty Media"],
    "Textiles": [],
    "Diversified": [],
}


def ew_label(industry: str) -> str:
    return f"EW:{industry}"
