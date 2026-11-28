# Week 8 homework: a model the bot can trade

**Team STT_11:** Megan Maloney, Brett Suazo, Hannah Kong

**Result.** A logistic regression on 15 price/book/news features, trained on a label that already pays the spread and two taker fees. Out of sample, across 6 walk-forward folds (643 test sessions), it makes **+104 bps per trade after costs**, with a **session Sharpe of 3.58 ± 0.10** and no losing fold. Run through the Week 4 backtester at real book depth, it makes **+$1,620 per session** (Sharpe 3.55), and every one of the 643 sessions is positive. Four higher model rungs had better log-loss but lower Sharpe, so the simplest model is the one deployed. It loads from `models/signal_v1.joblib` in the trader's `__init__`.

The edge is a **speed edge**: after an earnings or econ print, the book mid lags the venue's mark (§7). With one extra tick of latency it shrinks to +$306 per session (Sharpe 1.17). Read every number below with that in mind.

| Deliverable | File |
|---|---|
| Features (offline + O(1) online, one module) | [`team/ml_features.py`](../team/ml_features.py) |
| Data, universe, label | [`homework_8/data.py`](data.py) |
| Training, walk-forward, ladder, metrics, controls, artifact | [`homework_8/train.py`](train.py) |
| Saved model + metadata | [`models/signal_v1.joblib`](../models/signal_v1.joblib), [`models/signal_v1.json`](../models/signal_v1.json) |
| Trader code that loads it (`ml` role) | [`team/ml_signal.py`](../team/ml_signal.py), [`team/trader.py`](../team/trader.py) (`_ml_order`, `ml_on_book`) |
| OOS equity curve through the Week 4 backtester | [`homework_8/backtest_oos.py`](backtest_oos.py) → [`results/equity_curve.png`](results/equity_curve.png) |
| Look-ahead and model-ops tests | [`tests/test_ml_signal.py`](../tests/test_ml_signal.py) (25 tests) |
| Leak positive control, simulator smoke test | [`homework_8/leak_demo.py`](leak_demo.py), [`homework_8/sim_smoke.py`](sim_smoke.py) |
| All raw outputs | [`homework_8/results/`](results/) |

**Reproduce** (needs the week-8 history in `week8/`, and `pip install -r requirements.txt`):

```bash
export PYTHONPATH=engine:.
python homework_8/train.py                  # ~18 min: features, walk-forward, ladder, controls, artifact
python homework_8/backtest_oos.py           # OOS decisions through the Week 4 backtester
python homework_8/backtest_oos.py --latency 2
python homework_8/train.py --verify         # refit from scratch == saved artifact, bit for bit
python homework_8/leak_demo.py              # what a missing shift would be worth
python homework_8/make_tables.py            # the tables in this file
pytest tests/test_ml_signal.py -v
```

---

## 1. Data

- **Sessions.** 750 distinct simulated week-8 sessions, from parts 1, 3 and 4 of the history. `week08_history-2` is a copy of part 4 and is skipped.
- **Time axis.** Sessions are numbered in generation order, and that order is the time axis: we train on lower session numbers and test on higher ones.
- **Universe.** The ten equities, fixed before looking at any outcome: AAPL, AMD, AMZN, GOOGL, INTC, META, MSFT, NFLX, NVDA, TSLA. ARENA10 (a locked future) and LUNA (an IPO that lists mid-session) are excluded. No session is dropped for how it turned out; halts and crashes stay in.
- **Rows.** One row every 5 ticks per symbol (`STRIDE = 5`), from tick 30 on. That gives **3,507,079 rows**.

## 2. Features

There are 15 features, all from the top of book, the venue mark (`ref_price`) and the CALENDAR_EVENT prints. Each is a raw series computed at snapshot t and then **`.shift(1)`**, so the row for tick t only sees snapshots ≤ t−1. Its order fills on book t, which is the one-tick latency of the Week 4 backtester.

| feature | raw series at snapshot t | shift |
|---|---|---|
| `ret_1`, `ret_5`, `ret_20` | log mid return over 1 / 5 / 20 ticks (bps) | 1 |
| `mark_ret_1`, `mark_ret_5` | log return of the venue mark over 1 / 5 ticks (bps) | 1 |
| `mark_gap` | log(mark / mid) (bps) | 1 |
| `ema_gap` | log(mid / EMA20(mid)) (bps) | 1 |
| `rsi_14` | (Wilder RSI14 − 50) / 50 | 1 |
| `macd_hist` | (EMA12 − EMA26 − its EMA9) / mid (bps) | 1 |
| `boll_z` | (mid − SMA20) / SD20 | 1 |
| `rvol_20` | √EWMA20(ret_1²) (bps) | 1 |
| `spread_bps` | (ask1 − bid1) / mid (bps) | 1 |
| `imb_1` | (bid_qty1 − ask_qty1) / (bid_qty1 + ask_qty1) | 1 |
| `news` | Σ over prints with t_e ≤ t of pct · e^−(t−t_e)/30, own symbol or market-wide (bps) — the decayed news-sentiment feature | 1 |
| `tod` | t / 2400 (ticks since the opening cross) | 1 |

- **Empty books.** While a book is empty (a halt), the mid and spread are **carried forward** from the last real book. That uses past data only; nothing is ever back-filled.
- **One definition, two implementations.** The offline version is pandas (`build_offline`). The online version is `OnlineFeatures`: O(1) per tick per symbol, using fixed-size state (a few EMAs, a 21-mid and a 6-mark ring buffer, and running sums for SD20). A test checks the two agree to **1e-6 on recorded sessions**; the measured gap is ≤ 4e-7 on `boll_z` and ≤ 1e-11 elsewhere. An online update costs **~10 µs**.

**`X.std(0)` before training** (all 3.5M rows; [`results/x_std.txt`](results/x_std.txt)). No feature is constant, and the scaler handles the range of scales:

| ret_1 | ret_5 | ret_20 | mark_ret_1 | mark_ret_5 | mark_gap | ema_gap | rsi_14 | macd_hist | boll_z | rvol_20 | spread_bps | imb_1 | news | tod |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2.76 | 9.63 | 25.51 | 2.16 | 8.79 | 3.49 | 11.62 | 0.66 | 1.83 | 1.51 | 2.85 | 13.42 | 0.096 | 21.76 | 0.284 |

**Parameter-explosion count: 44 configurations evaluated in total.**

- **Feature windows.** The 13 window/span values (1, 5, 20 | 1, 5 | EMA 20 | RSI 14 | MACD 12/26/9 | Bollinger 20 | vol 20 | news τ 30) are textbook defaults, fixed once and never searched.
- **Pre-study, 36 configurations.** These ran on sessions 0–39 only, which sit inside fold 1's training window and are never tested on:
  - Direction label: k ∈ {5, 10, 20} × 4 probability thresholds = 12.
  - Cost-aware label: k ∈ {10, 20, 40} × {logistic, HGB} × 4 thresholds = 24.
- **Walk-forward, 8 configurations.** 3 baselines and 5 rungs, one hyperparameter set each, with no decision threshold.

## 3. Target and decision

- **Why not direction.** The pre-study showed a plain direction label is the wrong target here. Logistic regression called direction with AUC 0.8 and 90% hit rates on confident calls, yet lost 15–39 bps a trade: the predictable moves are a few bps, and a round trip costs ~36 bps (a 16 bps spread plus 2 × 10 bps fees).
- **The label used** (k = 10 ticks, taker fee 10 bps a side, the cheap student venues' level):
  - **2 "long"**: buying at ask[t] and selling at bid[t+k] clears two taker fees.
  - **0 "short"**: selling at bid[t] and buying back at ask[t+k] clears two taker fees.
  - **1 "flat"**: neither. This is 99.05% of rows; long is 0.46% and short 0.49%.
- **Decision.** Trade the argmax class at $10k notional. There's no threshold to tune, so none could be overfit. The pre-study picked k = 10 for the best net bps per trade, which also gives the shortest hold.

## 4. Walk-forward

```python
folds = TimeSeriesSplit(n_splits=6, gap=EMBARGO).split(X)   # rows in (session, tick, symbol) order
for tr, te in folds:
    assert_purged(df, tr, te)        # no training label (t .. t+k) reaches the test block
    pipe = Pipeline([("scaler", StandardScaler()), ("model", model)]).fit(X[tr], y[tr])
```

- **Windows.** Expanding train window. `EMBARGO = 200` rows (about 100 ticks) are dropped between train and test, against a 10-tick label.
- **Purge check.** `assert_purged` runs on every fold. It checks that every training row in the test block's first session has `label_end` < the first test tick; labels never cross sessions.
- **Fold ranges.** Fold 1 tests sessions 107–214 (trained on 0–107) … fold 6 tests 892–999 (trained on 0–892).
- **Seeds.** Fixed (`SEED = 42`) for every model.

## 5. Metric panel (out of sample, mean ± sd over 6 folds)

*Precision/recall/F1 are for the two trade classes: of the trades we took, how many paid (precision), and of the trades that would have paid, how many we took (recall). Hit rate = share of trades with net P&L > 0. Sharpe = mean / sd of P&L per session. Turnover = notional traded per session. Max DD = largest peak-to-trough fall of the fold's P&L.*

| model | accuracy | precision | recall | F1 | ROC-AUC | log-loss | IC | hit rate | trades/session | net bps/trade | P&L/session | Sharpe/session | turnover/session | max DD | ladder |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| always-up | 0.005 | 0.005 | 0.489 | 0.009 | 0.500 | 0.0601 | 0.000 | 0.5% | 4,639 | −42.6 | −$197,493 | −13.88 | $92.8M | $21.3M | baseline |
| momentum (sign of ret_20) | 0.006 | 0.006 | 0.659 | 0.012 | 0.553 | 0.0596 | 0.310 | 0.6% | 4,639 | −39.9 | −$184,909 | −14.84 | $92.8M | $20.0M | baseline |
| do-nothing | 0.991 | — | 0 | 0 | 0.500 | 0.0601 | 0 | — | 0 | 0 | $0 | 0 | $0 | $0 | baseline |
| **logistic regression** | 0.996 | 0.979 | 0.610 | 0.752 | **0.881 ± 0.002** | 0.0257 ± 0.0002 | 0.234 | **97.9% ± 0.2%** | 27.4 | **+104.2** | **$2,852 ± $60** | **+3.58 ± 0.10** | $547k | $160 | **kept** |
| decision tree | 0.996 | 0.769 | 0.710 | 0.738 | 0.977 | 0.0131 | 0.060 | 76.9% ± 3.4% | 40.6 | +57.3 | $2,317 ± $242 | +1.50 ± 0.13 | $812k | $2,521 | dropped |
| random forest | 0.996 | 0.962 | 0.548 | 0.698 | 0.992 | 0.0165 | 0.160 | 96.2% ± 7.7% | 24.9 | +110.1 | $2,743 ± $270 | +3.34 ± 0.54 | $498k | $49 | dropped |
| HistGradientBoosting | 0.998 | 0.849 | 0.767 | 0.806 | 0.999 | 0.0062 | 0.224 | 84.9% ± 0.9% | 39.7 | +64.2 | $2,552 ± $117 | +2.49 ± 0.20 | $794k | $1,834 | dropped |
| MLP (32, 16) | 0.997 | 0.924 | 0.688 | 0.786 | 0.979 | 0.0147 | 0.099 | 92.4% ± 4.8% | 32.9 | +85.8 | $2,767 ± $189 | +2.83 ± 0.88 | $658k | $930 | dropped |

The model beats both baselines by a wide margin, and do-nothing too. The baselines trade every row and pay the spread and fees ~4,600 times a session; the model trades 27 times. Per-fold and per-model rows are in [`results/metrics_folds.csv`](results/metrics_folds.csv).

**Per fold, deployed model.** Stable across folds, with no lucky fold carrying the mean:

| fold | test sessions | train rows | log-loss | ROC-AUC | IC | hit rate | trades | net P&L | P&L/session | Sharpe/session | max DD |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 107–214 | 500,813 | 0.0258 | 0.881 | 0.232 | 98.0% | 2,935 | $303,925 | $2,814 | +3.75 | $129 |
| 2 | 214–571 | 1,001,824 | 0.0259 | 0.880 | 0.218 | 98.2% | 2,954 | $308,732 | $2,859 | +3.60 | $124 |
| 3 | 571–678 | 1,502,835 | 0.0254 | 0.884 | 0.224 | 97.9% | 2,954 | $306,640 | $2,839 | +3.51 | $169 |
| 4 | 678–785 | 2,003,846 | 0.0255 | 0.882 | 0.250 | 97.9% | 3,008 | $320,434 | $2,967 | +3.54 | $150 |
| 5 | 785–892 | 2,504,857 | 0.0259 | 0.882 | 0.247 | 97.6% | 2,933 | $303,033 | $2,806 | +3.48 | $159 |
| 6 | 892–999 | 3,005,868 | 0.0259 | 0.878 | 0.233 | 97.9% | 2,949 | $305,098 | $2,825 | +3.57 | $231 |

**Ladder rule, fixed before the results.** A rung is kept only if it beats the last *kept* rung on **both** of these, on the same folds:

- mean walk-forward log-loss, better in ≥ 4 of 6 folds;
- the Sharpe of its net P&L over all 643 test sessions pooled.

Every rung above logistic regression wins on log-loss in 6/6 folds and loses on Sharpe (tree 1.50, forest 3.30, HGB 2.53, MLP 2.60, against 3.77), so each was dropped. Their probabilities are sharper on the 99% "flat" class, which is what log-loss mostly scores. But at the argmax they take more marginal trades: HGB takes 40 a session at +64 bps against logistic's 27 at +104.

The two tree ensembles would also break the per-tick budget: predicting one tick (10 rows) takes **16 ms** for the forest and **11 ms** for HGB, against **0.13 ms** for logistic regression.

## 6. Equity curve: OOS decisions through the Week 4 backtester

![OOS equity curve](results/equity_curve.png)

How the backtest is run ([`backtest_oos.py`](backtest_oos.py)):

- Each test session becomes a Week 4 `Tape` built from the 5-level week-8 books, run by `homework4/backtest_parquet.run`.
- At tick t the strategy reads only the walk-forward fold's decision for row t+1, which was computed from snapshots ≤ t.
- Orders are IOCs with `latency=1` and `mode="sweep"`, so a $10k order walks the real depth. Each fill pays the 10 bps fee.
- Positions exit k ticks after entry. There's one position per symbol, and exits wait for a fresh book during halts.

| | sessions | net P&L | P&L/session | Sharpe/session | max DD (intra-session curve) | fees | entries/session | sessions > 0 |
|---|---|---|---|---|---|---|---|---|
| latency 1 (as trained) | 643 | **$1,041,946** | **$1,620** | **+3.55** | $164 | $176,555 | 16.3 | 100% |
| latency 2 (stress) | 643 | $196,920 | $306 | +1.17 | $304 | $90,926 | 23.2 | 100% |

- **Per fold.** All 6 folds land at $1,597–$1,688 a session, Sharpe 3.38–3.63 ([`results/backtest_oos.json`](results/backtest_oos.json)).
- **Why below the panel's $2,852.** The panel counts overlapping rows as separate $10k trades; the backtester holds one position per symbol and pays for depth.
- **Annualizing.** The "×√252" Sharpe (+56) assumes one session per trading day. It isn't meaningful for a 40-minute simulated block, so we report the per-session figure.

## 7. Where the edge comes from

Of the 17,733 OOS trades, **17,550 come within a few ticks of a print** (|news| > 50 bps) and earn +105 bps each. The other 183, in quiet markets, earn +18 bps.

The model learned what our Phase 2 event-gap strategy trades by hand. The largest standardized coefficients are `ema_gap` (±1.7, the stale mid snapping back), `news` (±1.3), `macd_hist` and `mark_ret_1` (±0.5). After a print, the venue mark moves first and the book mid follows over the next ticks.

That is also why one extra tick of latency costs 80% of the P&L. **Live, the edge depends on reacting within a tick of the print.**

## 8. Look-ahead audit

Each way look-ahead could have crept in, and the code or test that rules it out (all in `tests/test_ml_signal.py`):

| # | How look-ahead could creep in | What rules it out |
|---|---|---|
| 1 | **Scaler fit on the full sample** | The scaler is a step of the `Pipeline`, refit inside each fold on that fold's training rows only. `test_the_scaler_is_fit_inside_each_fold_not_on_the_full_sample` checks the fitted mean equals the training rows' mean, not the full sample's. The artifact also stores scaler + model together, so the bot can't pair a model with a differently fit scaler. |
| 2 | **Label leakage from overlapping windows.** Row t's label covers t..t+10, and rows are 5 ticks apart, so neighbours overlap. | `TimeSeriesSplit(gap=200 rows)` plus `assert_purged` on every fold: no training label ends at or after the first test tick. `test_walk_forward_has_a_purge_gap_and_assert_purged_catches_a_leak` shows the assertion fires when the gap is 0. Labels are shifted inside a (session, symbol) group, so none crosses a session (`test_labels_need_real_books_and_never_cross_a_session`). |
| 3 | **Forward-filled / back-filled data** across halts | Empty books are carried *forward* from the last real book (past data), never back-filled. Labels need a real book at both entry and exit. `test_empty_books_are_carried_forward_never_back_filled`. |
| 4 | **A forward as-of merge of news.** A print attached to ticks before it happened. | `news` is a backward as-of merge: a print at t_e first reaches row t_e + 1. `test_news_is_a_backward_asof_merge` checks this, and checks that a print moved 50 ticks later does not show up earlier. |
| 5 | **A feature using the current tick** (a forgotten `shift`, a centred window) | `test_every_feature_is_shifted_one_tick`: changing snapshot t leaves row t unchanged and changes row t+1. The catch-all `test_no_feature_changes_when_the_future_is_cut_off` recomputes every feature with all data after T deleted (T at a print, a halt and the econ print), and requires bit-identical rows ≤ T. It passes with future events deliberately left in. |
| 6 | **Survivorship in the symbol list** | The universe is fixed in advance as the ten names listed from the open in every session (`test_universe_is_fixed_before_outcomes_and_trades_from_the_open`). No session is filtered on outcome. The live bot scores only the artifact's recorded universe, so LUNA is never fed to the model. |
| 7 | **Train/serve skew.** The bot computes features differently from training. | `test_online_features_reproduce_the_training_features_on_recorded_sessions` (1e-6 on 47k rows), plus `test_the_bot_path_reproduces_the_offline_predictions_and_meets_the_budget`: a recorded session replayed through `MLSignal` makes exactly the offline pipeline's calls. |

**Leakage gap (lab step 4): shuffled 6-fold minus walk-forward, same model** ([`results/controls.json`](results/controls.json)):

| model | log-loss | ROC-AUC | IC | hit rate | net bps/trade |
|---|---|---|---|---|---|
| logistic regression (deployed) | 0.0257 − 0.0257 = **−0.0000** | 0.8804 − 0.8812 = **−0.0008** | +0.0019 | +0.0000 | +0.39 |
| HistGradientBoosting | 0.0060 − 0.0062 = −0.0002 | +0.0000 | +0.0241 | +0.0040 | +1.34 |

- **The gap is near zero.** Shuffling would not have flattered these numbers by much. The sessions are independent simulations, and with 3.5M rows a regularized model can't memorize its neighbours. The higher-capacity HGB shows the larger gap (IC +0.024, +1.3 bps a trade), the direction we'd expect.
- **Per-session metrics are excluded from the gap.** A shuffled fold holds 1/6 of every session's rows, so P&L per session isn't comparable. The gap uses per-row and per-trade metrics only.

**Shuffled-label control (bonus).** We permuted labels inside each training fold and evaluated on the true test labels. Logistic regression collapses to the do-nothing baseline: **0 trades, $0 P&L in all 6 folds**, log-loss 0.0603 (do-nothing 0.0601), ROC-AUC 0.42 ± 0.07, i.e. no usable ranking.

**Positive control: what a leak would have bought** ([`leak_demo.py`](leak_demo.py), sessions 0–149, logistic regression, same walk-forward):

| features see… | ROC-AUC | log-loss | P&L/session |
|---|---|---|---|
| snapshots ≤ t−1 (honest, `shift(1)`) | 0.883 | 0.0260 | $2,829 |
| snapshot t, the entry book (`shift(0)`) | 0.888 | 0.0252 | $2,840 |
| snapshot t+1 (`shift(−1)`) | 0.886 | 0.0255 | $2,825 |
| snapshot t+10, the label's end (`shift(−10)`) | **0.998** | **0.0028** | **$4,280** |

- **Small leaks are nearly invisible.** One tick of look-ahead barely moves logistic regression: one tick of mid move (~3 bps) is small next to the ~36 bps hurdle. That is exactly why we rely on the *tests* above, which reject any of these variants, rather than on the scores looking reasonable.
- **A gross leak is obvious.** AUC 0.998 and +51% P&L.
- **The edge isn't the fill price.** Since shift(0) gains nothing, the edge doesn't come from peeking at the book the order fills on.

## 9. Model ops

**Artifact.** `joblib.dump(pipeline)` → `models/signal_v1.joblib` (scaler + model, 2 KB). Next to it:

- `models/signal_v1.json` with `version`, `features`, `trained_through` (session 0999, tick 2385), `metrics` (walk-forward summary and every fold), `git_sha`, plus:
  - the ladder log, label/horizon/fee/stride/universe, seed and sklearn version;
  - sha256 of the artifact, of `team/ml_features.py` and of the training matrix;
  - a hash of the predictions on 500 recorded sample rows (`signal_v1_sample.npy`).
- **Reproducibility.** `train.py --verify` checks five things, and all are **OK**: artifact hash, unchanged feature code, identical training data, reloaded predictions equal to recorded ones, and **a refit from scratch with the same seed equal to the saved model bit for bit** (max |Δ| = 0). Re-running the full pipeline reproduced every number in this file to the dollar.

**In the trader** (`ml` role on `stt_11_trader_1`):

- **Load once.** `MLSignal()` is built in `MyTrader.__init__`. A test patches `joblib.load` and checks it is called once across 60 ticks of `on_tick`.
- **Validate at load, else fall back.** Anything wrong puts the role on the fallback path, which by default does **nothing**. The checks:
  - file missing or unloadable;
  - artifact hash differs;
  - **feature list ≠ the live `FEATURES`**;
  - `ml_features.py` changed since training (train/serve skew);
  - older than 30 days (**stale**);
  - a different sklearn minor version;
  - the sample rows predicting differently.

  `ML_FALLBACK=momentum` swaps in the momentum baseline, gated to moves above 40 bps. Plain momentum loses ~40 bps a trade (§5), hence the do-nothing default. Each check has a test. (While building this the `skew` check fired for real: a lint auto-fix reformatted `ml_features.py`, and the bot refused the old artifact until it was retrained.)
- **Per tick, arithmetic only.**
  - `on_snapshot` is the O(1) feature update.
  - `decide()` runs one `predict_proba` over the symbols due on the 5-tick grid and returns intents. It has no side effects.
  - `_ml_order` turns intents into IOCs ($10k, 10 bps through the touch). Every order still passes `gate()` (Phase 3 risk layer) and `route()`.
  - Exits fire k ticks later and undo exactly the role's own shares, so the engine's share grant (or another role's position) is left as it was. At most 4 ML positions are open. If a position stop flattens a name, the stop ends the ML trade first, so its exit can't reverse the stop.
  - It stands aside if the route's taker fee is more than 1.5× the 10 bps it was trained on.
- **Budget.** Features + predict are timed every tick against `ML_BUDGET_US = 2000`, with p50/p99/max and an over-budget count in the stats line. Replaying a recorded session meets the budget at p99 (a test). In the simulator a tick took **0.7 ms at p50**, and **1.1–2.6 ms at p99** across runs (wall-clock noise on a laptop). A handful of ticks per session go over budget and are logged; `predict_proba` alone is 0.13 ms.
- **Drift monitor.** Every model call is scored k ticks later the way the training hit rate was (did it clear spread + two fees?), over a rolling 100 calls, and logged. If the rolling hit rate falls more than 20 points below the walk-forward 97.9% after ≥ 50 calls, the role switches itself to the fallback (`test_drift_monitor_switches_to_the_fallback`).

**Simulator smoke test** ([`sim_smoke.py`](sim_smoke.py), run before the last trader fix in §10; the fix is covered by unit tests). The real seat ran against the course engine's house bots, week-8 rules, 10 bps fee, seed 1, `STARTING_SHARES=0`. It shows the whole cycle: load, 106 calls, 18 IOCs through `gate()`, fills, and exits 10 ticks later. The result was +$714 after $138 fees ([`results/sim_smoke.json`](results/sim_smoke.json)). The rolling hit rate there was ~0.56: the house-bot simulator isn't the market the model was trained on, and the drift monitor is what would catch that live.

## 10. Limits and open items

- **Simulated data.** Everything is out of sample *in time* but in the same simulator. Live, other teams react to the same prints, and the edge needs a reaction within one tick (§6, §7).
- **Fees.** The label assumes 10 bps a side. On the primary (200+ bps) the role stands aside; on our 7/5 venue it would earn a little more.
- **The share grant meets the Phase 3 position stop.** Every seat gets free shares of every name from the engine. If a print moves a granted name enough to fire the old position stop (loss ≥ max(4% of the position, $150), `team/risk.py`), its 60-tick cool-down blocks new entries in that name, including the ML role's, and the print's ramp is over in ~15 ticks. Live this should be rare: the 20-share grant is split across our 5 seats (~4 shares each), and $150 on 4 shares needs a ~6% move in a $650 name like NFLX. It fired often in the simulator only because the simulator grants the full 20 shares. We kept both the stop and the cool-down: the cool-down also protects the ML role's own $10k positions.
- **`git_sha` in the metadata is f84afcd,** the branch's latest commit when the model was trained. The homework code sits uncommitted on top of it. The exact feature code is pinned by `feature_code_sha256`, which the trader checks against the file on disk at start-up.
- **Three bugs found and fixed while wiring it up:**
  - the seat caps gave an `ml`-only seat zero position room;
  - the bot would have scored LUNA, which isn't in the training universe;
  - the role refused any name the seat already held. Because of the share grant that is every name, so live it would almost never have traded. It now tracks only its own shares (`test_ml_trades_a_name_the_seat_already_holds_and_exits_back_to_the_grant`, `test_a_position_stop_ends_the_ml_trade`).
