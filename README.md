# IM_Calculator
---
## v.beta 0.1
 Demostrative IM calculator for simple stock portfolio: long-short; major market: US\HK\CH

initially implemented 2 rules:

- GS 2018: Mkt_Default_R + Liq_R
- JPM 2023: BBG_base + Add_on(5_equity & 3_concentration)


---
# GS 2018
- Mkt Default Risk: fixed number, PDF given; 
- Liquidity Requirement: cumulative layered from $L_{days}$ by $Q/ADV_{60}$; (p8)



---
# Calc_IM_beta_v1 — step 1: portfolio fetch and inspection

This appendix is added after the handwritten notes above. The handwritten text is kept verbatim. Broker rule functions (GS 2018, JPM 2023, etc.) are **not** implemented in this step; they wait for desensitized rule copies.

## How to run

From this folder (Python 3.10+ recommended):

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Inspect a book in the browser:

```bash
streamlit run app.py
```

The page lets you add / edit / remove names (ticker, market US/HK/CN, quantity Q in shares, long or short), pick a historical as-of date, and fetch. One failed ticker does not stop the rest of the book.

Fetch and print the same metrics without Streamlit:

```bash
python run_portfolio.py --as-of 2026-11-20 --book samples/sample_book.csv
# or: PYTHONPATH=src python -m get_portfolio --as-of 2026-11-20 --book samples/sample_book.csv
```

History is cached under `data/cache/` (keyed by vendor, ticker, and adjust mode). Calculations always slice `date <= as-of`, so a cache that also contains later bars cannot leak future data into a historical run. Use `--force-refresh` or the Streamlit checkbox to ignore the cache.

## Ticker conventions

| Listing | Accepted forms | Canonical id |
| --- | --- | --- |
| US stock | `AAPL`, `AAPL.US` | `AAPL.US` |
| Hong Kong | `00700.HK`, `0700.HK`, `700.HK`, `700` (1–5 digits, padded to 5) | `00700.HK` |
| A-share | `000001.SZ`, `600519.SH`, `000001.SS` (Yahoo SS = Shanghai), or a 6-digit code with market=CN | `000001.SZ`, `600519.SH` |

This step covers **individual stocks** in the US, Hong Kong, and A-share markets only (no warrants or ETFs yet).

## Exchange region and trading currency

After a successful fetch, every name is tagged with:

- **exchange region** of the listing venue: US → United States, HK → Hong Kong, A-share `.SH` / `.SZ` (and `.BJ`) → China
- **trading currency of that listing**: USD / HKD / CNY

These describe the *listing*, not the client's swap or prime-brokerage contract. The tool **does not assume** which currency the client uses in the contract, and **does not** convert position values into USD or any other reporting / contract currency.

Per-name market values (`signed_MV = sign × Q × close`) stay in the listing trading currency and are shown with that currency in the tables.

## Portfolio metrics and mixed-currency books

`P_LS_weighted_mkt_cap`, `P_LS_weighted_vol`, `P_neutrality`, and LMV / SMV / GMV / NMV are computed **only within a single trading currency**, after lots of the same listing have been netted so an issuer's market cap is not counted twice in the weight denominator.

If the book mixes currencies, the page and CLI show a **by-currency breakdown** and a clear note that a cross-currency total is **not** computed, because a contract currency is not assumed. No FX rate is applied to force a single-currency total.

## Metric definitions

As-of rule: if the requested date is not a trading day for that listing, the previous trading day is used and displayed.

Per listing, using bars on or before the used as-of date (no future data):

- **Close**: unadjusted official close in the listing currency.
- **ADV20 / ADV60**: average daily *share* volume over the last 20 / 60 trading days ending on the used as-of close.
- **vol20 / vol60**: sample standard deviation (ddof=1) of the last 20 / 60 log returns, times √252. A forward-adjusted (`qfq`) series is preferred when the window is all-positive; otherwise unadjusted closes are used. The series actually used is labeled.

Lots of the same underlying are netted first (signed shares; a long and a short on the same name offset). Then:

- **S_Lq_Days20** = \(|\sum \text{signed shares}| / \text{ADV20}\)
- **S_Lq_Days60** = \(|\sum \text{signed shares}| / \text{ADV60}\)
- **S_Ownership** = \(|\sum \text{signed shares}| / \text{shares outstanding}\)

If a name has mixed long/short lots, the tables show both the net quantity and the ratio based on \(|\text{net shares}|\).

Portfolio-level, **per trading currency**, after the same aggregation:

- **signed_MV_i** = net signed shares × close, in that listing's currency.
- **P_LS_weighted_mkt_cap** = \(\sum_i ((MktCap_i / \sum_j MktCap_j) \times signed\_MV_i)\). `MktCap_i` is the issuer's company market cap in the listing currency. Names missing a usable market cap are dropped from this metric only and listed in the notes.
- **P_LS_weighted_vol** = \(\sum (|signed\_MV_i| \times vol_i) / \sum |signed\_MV_i|\). Headline uses 60-day vol; 20-day is also shown. Absolute contract MV is used so shorts still add risk and the average cannot go negative.
- **P_neutrality** = \(|(L-S)/(L+S)| = |NMV|/GMV\), where L is the sum of long market values and S is the absolute short market value (S ≥ 0), in that currency.

Ordinary LMV, SMV, GMV and NMV are shown alongside.

Windows, 252, ddof, ADV/vol definitions and the formula text are listed on the Streamlit page and in the CLI "Parameters" block. Change them in `src/get_portfolio/config.py`, not in scattered call sites.

## Data sources

Price and volume history (akshare first; later sources are used when Sina or Yahoo fail or return a series too short for 60-day ADV/vol):

1. **akshare** is tried first (Sina daily; A-shares can fall back to Tencent `stock_zh_a_hist_tx`). A-share Sina / Tencent volume is in **shares**.
2. **East Money** daily kline via numbered `*.push2his.eastmoney.com` hosts (the un-numbered host is often rate-limited). Used for US, HK and A-shares. US symbols try secid prefixes 105/106/107. A-share 成交量 is in 手 and is converted ×100 to shares; the conversion is labeled.
3. **Nasdaq** official historical quotes (`api.nasdaq.com`, no API key) for **US** names — official close and share volume.
4. **Tencent Finance** `hkfqkline` for **HK** names (this endpoint only returns a full series when requested with the qfq flag; the source label says so).
5. **stooq** daily CSV for US/HK (HTTPS, then HTTP if TLS fails). Stooq prices are typically split-adjusted; labeled when used. This source may be unreachable from some networks.
6. **yfinance** is last for US/HK (often rate-limited or blocked). It remains a fallback for A-shares after akshare and East Money.

The **actual source used for each name** (and the as-of date actually used) is shown as `price_source` / `vol_source` on the Streamlit page and in the CLI. If ADV still cannot be computed, `adv20_error` / `adv60_error` show the concrete reason (missing volume column, too few valid days, etc.). ADV is not silently left blank when volume exists under another column or unit. Vendors are cached separately so series are never silently mixed in one file.

ADV rule: mean of valid (non-NaN) *share* volume in the last 20 / 60 sessions; at least max(10, ceil(0.8×N)) valid days required. NaN days are skipped and noted. If the volume column is missing but amount and close exist, volume may be inferred as amount/close and labeled as approximate.

Shares outstanding and market cap:

- **A-shares:** `outstanding_share` on the Sina daily history is treated as a **point-in-time** figure for the used as-of date; market cap = outstanding shares × unadjusted close. If that field is missing, baidu 总市值 (quoted in 亿 of CNY, converted × 1e8) on or before the as-of date may be used and is labeled.
- **HK:** historical baidu 总市值 (in 亿 of HKD, × 1e8) on or before the as-of date is preferred; shares outstanding are then implied as market cap / close and labeled as implied. If historical market cap is unavailable, a **latest** snapshot from akshare (`stock_hk_financial_indicator_em`) or yfinance may be used and is **explicitly labeled as latest available, not historical**.
- **US:** market cap is **SEC shares outstanding × unadjusted close on the used as-of session**. Shares come from the last EDGAR `EntityCommonStockSharesOutstanding` (or `CommonStockSharesOutstanding`) figure whose period end **and filing date** are on or before the as-of date (no look-ahead). The source label shows the period end, form, and filing date. This is not a daily shares series: buybacks between the report date and the as-of close are not reflected. If SEC is unavailable, fallbacks in order are: (1) baidu 总市值 on the as-of session, or shares implied from the last baidu point / close on that baidu date × as-of close (labeled when baidu has no as-of session point); (2) Nasdaq official summary latest MarketCap / PreviousClose as shares × as-of close, labeled as **latest shares, not historical**; (3) yfinance latest shares × as-of close, also labeled latest. A raw later-than-as-of snapshot is never silently used as the as-of market cap. If market cap still cannot be computed, `mkt_cap_error` shows the concrete reason (same idea as `adv20_error`).

The app does not search the open web for extra data beyond these configured libraries.

## Layout

- `src/get_portfolio/` — ticker parsing, source adapters (`sources/`), fetch, metrics, CLI
- `src/demo_page/portfolio_app.py` — Streamlit portfolio viewer
- `app.py` — `streamlit run app.py`
- `samples/sample_book.csv` — mixed long/short, three-market sample
- `data/cache/` — local history cache (not for sharing)

This step does not implement GS / JPM / other broker rule functions and does not read any prime-broker private manuals or ISDA methodology files.

---
# Calc_IM_beta_v1 — step 2: snapshot middle layer and Method_1_GS_1806

This appendix is added after the handwritten notes and the step-1 appendix. The handwritten prefix is kept verbatim. JPM 2023 and other broker rules are still not implemented.

## Middle layer (save / replay / Excel)

After a successful fetch, step-1 results (lots, underlyings, per-currency portfolio metrics, sources, errors, used as-of, and all computed indicators) are written to a dated folder under `data/outputs/`:

```
data/outputs/<YYYYMMDD_HHMMSS>_asof_<YYYY-MM-DD>/
  manifest.json
  step1_snapshot.json
  method_1_gs_1806.json
  im_output.xlsx
```

Timestamps use Asia/Shanghai. Step-2 rules read this structured result in memory from the same run, or reload `step1_snapshot.json`; they do not scrape the Streamlit UI and do not re-fetch market data just to recover indicators step 1 already has.

The Excel workbook (also offered as a Streamlit download, and via `python run_portfolio.py … --excel path.xlsx`) contains:

- `lots`, `underlyings`, `portfolio_by_currency`, `parameters`, `notes` — step-1 metrics
- `M1_per_name`, `M1_by_currency`, `M1_parameters` — Method_1_GS_1806 breakdown (MDR rate/amount, L_days, each LR layer, LR_ttl, Default_Margin_Req / IM, currency, and per-currency totals)

## Method_1_GS_1806

Liquidity layer formulas are taken only from the user-imported desensitized file `rules/Method_1_GS_1806/M1.md`. Maintainable parameters (MDR rates, Core/New market tags, layer coefficients) live in `src/rule_match/method_1_gs_1806/config.py`. Entry point: `rule_match.method_1_gs_1806.apply_method_1_gs_1806(portfolio_result)`.

Current market assumption (every name is US, HK, or A-share):

- USA: CoreMarket, long MDR 25%, short MDR 20%
- HK: CoreMarket, long MDR 30%, short MDR 30%
- A-share: NewMarket, long MDR 35%, short MDR 35%

Per-name IM = Default_Margin_Req = MDR × Market_Value + LiquidityReq. Market_Value = |net shares| × used-as-of unadjusted close, in the listing trading currency. MDR is not applied to the portfolio-by-currency LMV / SMV / GMV / NMV aggregates. Lots of the same underlying are netted first; one IM is computed on the residual; the MDR rate follows the residual side.

`L_days` reuses step-1 ADV60 (NaN days skipped, then averaged; same valid-day rule) and equals `S_Lq_Days60`. M1.md's footnote that missing ADV days are assumed to be 0 is **not** used. If ADV60 is missing, `LR` / `IM` are left empty and a visible `error` is shown (same idea as `adv60_error`).

New Market prose in M1.md once says “one and ten days”; the New Market formulas use 1 to 5. The implementation follows the formulas (`LR_<5`, not a 1–10 band).

Portfolio IM is listed per name with its currency. Same-currency names may be summed. There is no FX conversion and no cross-currency total.

The ABC Inc. worked example (USA Core long, Q = 475,000, ADV = 11,875, MV = $9,500,000) has Combined / Default_Margin_Req = **$6,367,375**.

## Streamlit pages

`streamlit run app.py` opens two pages via `st.navigation` (sidebar):

- **Step 1 · Portfolio** (`src/demo_page/portfolio_app.py`) — enter the book, Fetch and compute, inspect lots / underlyings / per-currency metrics.
- **Step 2 · Methods** (`src/demo_page/method_app.py`) — choose a method from the dropdown (currently only `M1_GS_1806`). The page uses the in-session step-1 result, or you can load the latest saved snapshot under `data/outputs/`. It does not re-fetch market data just to apply the rule.

On the M1 result view, directly below **M1 IM totals by trading currency**, a prominent section titled **non-FX-adjusted_Combined_Req** compares Combined Requirement (sum of per-name Default_Margin_Req) with that currency’s GMV (`Σ|signed_mv|`) and NMV (`Σ signed_mv`), as values and percentages, and lists each name’s IM vs its signed_mv (percentage = IM / |signed_mv|). The same comparison is on the Excel sheets `non-FX-adjusted_Combined_Req` and `Combined_Req_per_name`. Excel download is on the Methods page.
