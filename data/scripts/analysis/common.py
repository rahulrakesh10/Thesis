"""Shared loading and text helpers for the longitudinal analysis scripts.

Corpus = one row per document (HN story/comment, or Reddit post) with columns:
  source, event, window, community, doc_id, author, created (UTC datetime),
  days_from_event, kind (story/comment/post), text

Sources
- Hacker News: data/hn/<Event>_<window>.csv from collect_hn.py (rows whose `match`
  column is empty are false hits from Algolia and are dropped).
- Reddit: sample_<Event>.csv files (posts only, capped per day; see data/exploration/SUMMARY.md).
  The full Reddit text corpus has not been fetched yet.
"""
import argparse, pathlib, re

import pandas as pd

EVENT_DATES = {"AlphaGo": "2016-03-09", "ChatGPT": "2022-11-30", "DeepSeek": "2025-01-20"}
EVENTS = list(EVENT_DATES)
WINDOWS = ["before", "immediate", "long"]
EMPTY = {"", "[removed]", "[deleted]", "nan"}

HERE = pathlib.Path(__file__).resolve().parent
DATA = HERE.parent.parent  # data/
STOPWORDS_FILE = HERE.parent / "explore" / "stopwords.txt"

URL_RE = re.compile(r"https?://\S+|www\.\S+")
TOKEN_RE = re.compile(r"[a-z][a-z0-9'+#\-]*[a-z0-9+#]|[a-z]")
# Extra stopwords for analysis: web/markup noise and very generic discourse words.
EXTRA_STOP = set("""
http https www com org net html htm amp quot gt lt nbsp png jpg jpeg webp gif width format auto
preview redd it's i'm don't doesn't isn't can't won't that's there's they're you're we're i've
i'd you've didn't wasn't aren't haven't let's what's he's she's who's here's
also just like really would could should might will can one two get got going make made
think know see say said says way thing things lot much many even still well yes yeah
actually probably maybe pretty quite something anything everything nothing someone anyone
use used using want need people time good new
""".split())


def stopwords(extra=True):
    words = set()
    for line in STOPWORDS_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            continue
        words.update(w.strip().lower() for w in line.split())
    if extra:
        words |= EXTRA_STOP
    words.discard("ai")
    return words


def clean(s):
    s = "" if s is None else str(s)
    if s.strip() in EMPTY:
        return ""
    return URL_RE.sub(" ", s)


def tokenize(text, stop=None, min_len=2):
    toks = TOKEN_RE.findall(text.lower().replace("\u2019", "'").replace("\u2018", "'"))
    if stop is None:
        return [t for t in toks if len(t) >= min_len or t == "ai"]
    return [t for t in toks if (len(t) >= min_len or t == "ai") and t not in stop]


def _days(created, event):
    return (created.dt.tz_convert(None).dt.normalize() - pd.Timestamp(EVENT_DATES[event])).dt.days


def load_hn(hn_dir):
    frames = []
    for ev in EVENTS:
        for w in WINDOWS:
            f = pathlib.Path(hn_dir) / f"{ev}_{w}.csv"
            if not f.exists():
                print(f"missing {f}")
                continue
            d = pd.read_csv(f, dtype=str, keep_default_na=False)
            d = d[d["match"] != ""]
            created = pd.to_datetime(d["created_at"], utc=True)
            frames.append(pd.DataFrame({
                "source": "hn", "event": ev, "window": w, "community": "HackerNews",
                "doc_id": "hn_" + d["objectID"], "author": d["author"],
                "created": created, "days_from_event": _days(created, ev),
                "kind": d["type"], "story_id": d["story_id"],
                "points": pd.to_numeric(d["points"], errors="coerce"),
                "text": (d["title"].map(clean) + " " + d["text"].map(clean)).str.strip(),
            }))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def load_reddit_sample(sample_dir):
    frames = []
    for ev in EVENTS:
        f = pathlib.Path(sample_dir) / f"sample_{ev}.csv"
        if not f.exists():
            continue
        d = pd.read_csv(f, dtype=str, keep_default_na=False)
        created = pd.to_datetime(pd.to_numeric(d["created_utc"]), unit="s", utc=True)
        frames.append(pd.DataFrame({
            "source": "reddit_sample", "event": d["event"], "window": d["window"],
            "community": "r/" + d["subreddit"], "doc_id": "rd_" + d["id"],
            "author": d.get("author", ""), "created": created,
            "days_from_event": _days(created, ev), "kind": "post", "story_id": d["id"],
            "points": pd.to_numeric(d["score"], errors="coerce"),
            "text": (d["title"].map(clean) + " " + d["selftext"].map(clean)).str.strip(),
        }))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def parse_args(description, extra=None):
    ap = argparse.ArgumentParser(description=description)
    ap.add_argument("--hn", default=str(DATA / "hn"), help="folder with HN <Event>_<window>.csv")
    ap.add_argument("--reddit", default=str(DATA.parent),
                    help="folder with sample_<Event>.csv (default: repo root)")
    ap.add_argument("--out", default=str(DATA / "analysis"), help="output folder")
    if extra:
        extra(ap)
    return ap.parse_args()


def load_all(args, need_text=True):
    parts = [load_hn(args.hn), load_reddit_sample(args.reddit)]
    df = pd.concat([p for p in parts if len(p)], ignore_index=True)
    if need_text:
        df = df[df["text"].str.len() > 0].reset_index(drop=True)
    df["window"] = pd.Categorical(df["window"], WINDOWS, ordered=True)
    print(f"loaded {len(df):,} documents:", df.groupby(["source", "event"], observed=True).size().to_dict())
    return df


def outdir(args, name):
    p = pathlib.Path(args.out) / name
    p.mkdir(parents=True, exist_ok=True)
    return p
