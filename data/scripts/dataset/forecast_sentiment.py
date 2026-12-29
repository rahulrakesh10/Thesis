"""Forecast monthly AI sentiment and emotions 3, 6 and 12 months ahead.

Step 8 of Yadira's task list (2026-12-04). Input: dataset.parquet from
build_segments.py. Run after the dataset is built.

Monthly series
- For every month, each subreddit's segments are averaged first, then the
  subreddit averages are averaged with equal weight, over a fixed set of "core"
  subreddits that exist for the whole period (--core). This keeps the series from
  jumping when a big new subreddit (r/ChatGPT 2022, r/LocalLLaMA 2023) appears,
  and stops one busy subreddit from dominating. A pooled series (all subreddits,
  every segment weighted equally) is also written for comparison.
- Targets: mean polarity (the dataset's `polarity` column), share of negative
  segments, and the share of segments whose Ekman emotion is joy, fear, anger,
  sadness, surprise, disgust or neutral (when the emotion model has been run).
- Months where a core subreddit has fewer than --min-segments segments leave that
  subreddit out of that month's average; months with no data are filled by linear
  interpolation if the gap is at most 2 months (listed in monthly_series.csv,
  column `filled`).

Models (all simple and standard, statsmodels only)
  naive            last observed value
  seasonal_naive   value 12 months earlier
  mean12           mean of the last 12 months
  drift            last value + average monthly change over the history
  ets              Holt's exponential smoothing with damped additive trend
  arima            ARIMA(p,d,q), p,q in 0..2, d in 0..1, chosen by AIC on each fit

Evaluation (rolling origin)
For each forecast origin in the last --test-months months (where the 12-month
target is still observed), every model is fitted on data up to the origin and
asked for the next 12 months. Errors at horizons 3, 6 and 12 are averaged (MAE,
RMSE) and compared with the naive model (skill = 1 - MAE/MAE_naive; > 0 means
better than "no change").

Final forecast
Each model is refitted on the whole series and forecasts the 12 months after the
last month. Prediction intervals (80% and 95%) are the empirical quantiles of that
model's backtest errors at the same horizon, so every model's interval is built
the same way. The model with the lowest backtest MAE at each horizon is marked
`best` (a description of past accuracy, not a claim about the future).

Outputs (in --out, default <dataset folder>/forecast/)
  monthly_series.csv        month, target, value (core and pooled), n_segments, filled
  backtest_errors.csv       target, model, origin, horizon, actual, forecast, error
  backtest_summary.csv      target, model, horizon, mae, rmse, skill_vs_naive, n_origins
  forecasts.csv             target, model, month, horizon, forecast, lo80, hi80, lo95, hi95, best
  forecast_3_6_12.csv       the best model's forecast at horizons 3, 6 and 12, per target
  plots/<target>.png        history + best model forecast with intervals

Example
  python3 forecast_sentiment.py --dataset ~/thesis-data/ai_dataset/dataset.parquet
"""
import argparse, itertools, pathlib, sys, warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
CORE = ["technology", "Futurology", "artificial", "singularity", "MachineLearning", "programming",
        "cscareerquestions", "compsci"]
EKMAN = ["joy", "fear", "anger", "sadness", "surprise", "disgust", "neutral"]
HORIZONS = [3, 6, 12]


# ---------------------------------------------------------------- series
def monthly(df, core, min_n):
    df = df.copy()
    df["neg"] = (df["polarity_label"] == "negative").astype(float)
    targets = {"polarity": "polarity", "share_negative": "neg"}
    if "emotion_ekman" in df and df["emotion_ekman"].notna().any():
        for e in EKMAN:
            df[f"emo_{e}"] = (df["emotion_ekman"] == e).astype(float)
            targets[f"share_{e}"] = f"emo_{e}"
    cols = list(targets.values())
    c = df[df["subreddit"].isin(core)]
    per_sub = c.groupby(["year_month", "subreddit"])[cols].mean()
    n_sub = c.groupby(["year_month", "subreddit"]).size()
    per_sub = per_sub[n_sub >= min_n]
    core_m = per_sub.groupby("year_month").mean()
    pooled = df.groupby("year_month")[cols].mean()
    n = df.groupby("year_month").size().rename("n_segments")
    n_core = c.groupby("year_month").size().rename("n_segments_core")
    subs = per_sub.reset_index().groupby("year_month").size().rename("n_core_subreddits")
    idx = pd.period_range(min(df["year_month"]), max(df["year_month"]), freq="M").strftime("%Y-%m")
    rows = []
    for t, col in targets.items():
        s = core_m[col].reindex(idx)
        filled = s.isna()
        s = s.interpolate(limit=2, limit_area="inside")
        frame = pd.DataFrame({"month": idx, "target": t, "value": s.values, "value_pooled": pooled[col].reindex(idx).values,
                              "filled": filled.values & s.notna().values})
        rows.append(frame)
    out = pd.concat(rows, ignore_index=True)
    out = out.merge(n.reindex(idx).rename_axis("month").reset_index(), on="month") \
             .merge(n_core.reindex(idx).rename_axis("month").reset_index(), on="month") \
             .merge(subs.reindex(idx).rename_axis("month").reset_index(), on="month")
    return out, list(targets)


# ---------------------------------------------------------------- models
def f_naive(y, h):
    return np.repeat(y[-1], h)


def f_seasonal(y, h):
    return np.array([y[len(y) - 12 + (i % 12)] for i in range(h)]) if len(y) >= 12 else f_naive(y, h)


def f_mean12(y, h):
    return np.repeat(np.mean(y[-12:]), h)


def f_drift(y, h):
    slope = (y[-1] - y[0]) / max(len(y) - 1, 1)
    return y[-1] + slope * np.arange(1, h + 1)


def f_ets(y, h):
    from statsmodels.tsa.holtwinters import ExponentialSmoothing
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return np.asarray(ExponentialSmoothing(y, trend="add", damped_trend=True).fit().forecast(h))


def f_arima(y, h):
    from statsmodels.tsa.arima.model import ARIMA
    best = None
    for p, d, q in itertools.product(range(3), range(2), range(3)):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                m = ARIMA(y, order=(p, d, q), trend="n" if d else "c").fit()
        except Exception:
            continue
        if best is None or m.aic < best.aic:
            best = m
    return np.asarray(best.forecast(h)) if best is not None else f_naive(y, h)


MODELS = {"naive": f_naive, "seasonal_naive": f_seasonal, "mean12": f_mean12, "drift": f_drift,
          "ets": f_ets, "arima": f_arima}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", required=True, help="dataset.parquet (or .csv) from build_segments.py")
    ap.add_argument("--out")
    ap.add_argument("--core", nargs="+", default=CORE)
    ap.add_argument("--min-segments", type=int, default=20, help="min segments for a subreddit-month to count")
    ap.add_argument("--start", default="2015-01", help="first month used for modelling")
    ap.add_argument("--end", help="last complete month used (default: last month in the data)")
    ap.add_argument("--test-months", type=int, default=36, help="rolling-origin backtest period")
    ap.add_argument("--max-horizon", type=int, default=12)
    ap.add_argument("--models", nargs="+", default=list(MODELS))
    a = ap.parse_args()

    path = pathlib.Path(a.dataset).expanduser()
    df = pd.read_parquet(path) if path.suffix == ".parquet" else pd.read_csv(path)
    out = pathlib.Path(a.out).expanduser() if a.out else path.parent / "forecast"
    (out / "plots").mkdir(parents=True, exist_ok=True)
    df = df[df["year_month"] >= a.start]
    if a.end:
        df = df[df["year_month"] <= a.end]
    series, targets = monthly(df, a.core, a.min_segments)
    series.to_csv(out / "monthly_series.csv", index=False)

    H = a.max_horizon
    errs, fcs = [], []
    for t in targets:
        s = series[series["target"] == t].set_index("month")["value"]
        first_ok = s.first_valid_index()
        s = s.loc[first_ok:]
        if s.isna().any():
            gap = s[s.isna()].index.tolist()
            print(f"{t}: gaps longer than 2 months at {gap[:5]}...; using the series after the last gap")
            s = s.loc[gap[-1]:].iloc[1:]
        y, months = s.to_numpy(float), s.index.tolist()
        if len(y) < 24 + H:
            print(f"{t}: only {len(y)} months; need at least {24 + H} for a backtest, skipped")
            continue
        origins = range(max(24, len(y) - H - a.test_months + 1), len(y) - H + 1)
        for name in a.models:
            f = MODELS[name]
            for o in origins:
                fc = f(y[:o], H)
                for h in range(1, H + 1):
                    errs.append((t, name, months[o - 1], h, y[o + h - 1], fc[h - 1]))
            fc = f(y, H)
            last = pd.Period(months[-1], "M")
            for h in range(1, H + 1):
                fcs.append((t, name, str(last + h), h, fc[h - 1]))
        print(f"{t}: {len(y)} months ({months[0]} to {months[-1]}), {len(origins)} backtest origins", flush=True)

    if not errs:
        print("no target had enough months; wrote monthly_series.csv only")
        return 0
    E = pd.DataFrame(errs, columns=["target", "model", "origin", "horizon", "actual", "forecast"])
    E["error"] = E["actual"] - E["forecast"]
    E.to_csv(out / "backtest_errors.csv", index=False)
    S = E.groupby(["target", "model", "horizon"]).agg(
        mae=("error", lambda e: e.abs().mean()), rmse=("error", lambda e: np.sqrt((e ** 2).mean())),
        n_origins=("error", "size")).reset_index()
    naive = S[S["model"] == "naive"].set_index(["target", "horizon"])["mae"]
    S["skill_vs_naive"] = 1 - S["mae"] / S.set_index(["target", "horizon"]).index.map(naive)
    S = S.round(5)
    S.to_csv(out / "backtest_summary.csv", index=False)

    F = pd.DataFrame(fcs, columns=["target", "model", "month", "horizon", "forecast"])
    q = E.groupby(["target", "model", "horizon"])["error"].quantile([0.025, 0.1, 0.9, 0.975]).unstack()
    q.columns = ["q025", "q10", "q90", "q975"]
    F = F.merge(q.reset_index(), on=["target", "model", "horizon"], how="left")
    F["lo95"], F["lo80"] = F["forecast"] + F["q025"], F["forecast"] + F["q10"]
    F["hi80"], F["hi95"] = F["forecast"] + F["q90"], F["forecast"] + F["q975"]
    best = S.loc[S.groupby(["target", "horizon"])["mae"].idxmin(), ["target", "horizon", "model"]]
    F = F.merge(best.assign(best=True), on=["target", "horizon", "model"], how="left")
    F["best"] = F["best"].fillna(False).astype(bool)
    F = F.drop(columns=["q025", "q10", "q90", "q975"]).round(5)
    F.to_csv(out / "forecasts.csv", index=False)
    F[F["best"] & F["horizon"].isin(HORIZONS)].merge(
        S[["target", "model", "horizon", "mae", "skill_vs_naive"]], on=["target", "model", "horizon"]) \
        .to_csv(out / "forecast_3_6_12.csv", index=False)

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        for t in F["target"].unique():
            s = series[series["target"] == t].dropna(subset=["value"])
            # one model for the whole plot: the most often best across the three horizons
            m = best[(best["target"] == t) & best["horizon"].isin(HORIZONS)]["model"].mode().iloc[0]
            f = F[(F["target"] == t) & (F["model"] == m)]
            fig, ax = plt.subplots(figsize=(10, 4))
            ax.plot(pd.PeriodIndex(s["month"], freq="M").to_timestamp(), s["value"], color="#333", lw=1.2, label="observed (core subreddits)")
            x = pd.PeriodIndex(f["month"], freq="M").to_timestamp()
            ax.fill_between(x, f["lo95"], f["hi95"], color="#4C72B0", alpha=0.15, label="95% interval")
            ax.fill_between(x, f["lo80"], f["hi80"], color="#4C72B0", alpha=0.3, label="80% interval")
            ax.plot(x, f["forecast"], color="#4C72B0", lw=1.8, label=f"forecast ({m})")
            for d in ["2016-03-09", "2022-11-30", "2025-01-20"]:
                ax.axvline(pd.Timestamp(d), color="#999", ls=":", lw=1)
            ax.set_title(t); ax.legend(loc="best", fontsize=8); fig.tight_layout()
            fig.savefig(out / "plots" / f"{t}.png", dpi=130); plt.close(fig)
    except ImportError:
        print("matplotlib not installed; plots skipped")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
