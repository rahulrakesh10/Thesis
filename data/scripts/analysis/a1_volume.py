"""Volume over time: how many items and how many distinct people talk about AI per window.

Writes (to <out>/volume/):
  hn_window_volume.csv     per event x window: items, stories, comments, distinct authors,
                           items per day, ratio to the event's before window
  hn_weekly.csv            per event x window x week: items and distinct authors, days_from_event
  reddit_window_volume.csv per event x window x subreddit, from data/volume_table.csv:
                           all posts, posts with "AI" in the title, AI share, ratio to before
"""
import pandas as pd

from common import DATA, WINDOWS, load_hn, outdir, parse_args

args = parse_args(__doc__)
out = outdir(args, "volume")

hn = load_hn(args.hn)
hn["window"] = pd.Categorical(hn["window"], WINDOWS, ordered=True)
g = hn.groupby(["event", "window"], observed=True)
win = pd.DataFrame({
    "items": g.size(),
    "stories": g["kind"].apply(lambda s: (s == "story").sum()),
    "comments": g["kind"].apply(lambda s: (s == "comment").sum()),
    "distinct_authors": g["author"].nunique(),
    "days": g["created"].apply(lambda s: s.dt.normalize().nunique()),
}).reset_index()
win["items_per_day"] = (win["items"] / win["days"]).round(1)
win["items_per_author"] = (win["items"] / win["distinct_authors"]).round(2)
for col in ["items", "distinct_authors"]:
    base = win[win.window == "before"].set_index("event")[col]
    win[f"{col}_vs_before"] = (win[col] / win["event"].map(base)).round(2)
win.to_csv(out / "hn_window_volume.csv", index=False)
print(win.to_string(index=False))

hn["week"] = hn["days_from_event"] // 7
wk = (hn.groupby(["event", "window", "week"], observed=True)
        .agg(items=("doc_id", "size"), distinct_authors=("author", "nunique"),
             week_start=("created", lambda s: s.min().date()))
        .reset_index())
wk["days_from_event"] = wk["week"] * 7
wk.drop(columns="week").to_csv(out / "hn_weekly.csv", index=False)

vt = pd.read_csv(DATA / "volume_table.csv")
vt["AI_title_share_pct"] = (100 * vt["posts_title_AI"] / vt["posts_total_approx"]).round(2)
base = vt[vt.window == "before"].set_index(["event", "subreddit"])
for col in ["posts_title_AI", "posts_total_approx", "AI_title_share_pct"]:
    key = list(zip(vt["event"], vt["subreddit"]))
    b = pd.Series([base[col].get(k) for k in key], index=vt.index)
    vt[f"{col}_vs_before"] = (vt[col] / b).round(2)
vt.to_csv(out / "reddit_window_volume.csv", index=False)
print(f"wrote {out}")
