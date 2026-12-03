"""Streamlit entry point. From the project root: streamlit run app.py

Two pages (st.navigation):
  Step 1 · Portfolio  — fetch and inspect the book
  Step 2 · Methods    — apply M1_GS_1806 (and later methods) to a step-1 result
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import streamlit as st

from demo_page.method_app import render_methods
from demo_page.portfolio_app import render

st.set_page_config(page_title="IM Calculator", layout="wide")

pages = {
    "Step 1": [
        st.Page(render, title="Portfolio", icon=":material/query_stats:", default=True),
    ],
    "Step 2": [
        st.Page(render_methods, title="Methods", icon=":material/calculate:"),
    ],
}
pg = st.navigation(pages, position="sidebar")
pg.run()
