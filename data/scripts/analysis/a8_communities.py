"""How each community reacts to AI: subreddit volume shares and distinctive vocabulary.

1. Volume, all planned subreddits (data/volume_table.csv, counts only): share of posts with
   "AI" in the title, per subreddit x event x window, and its change from the before window.
2. Vocabulary, communities with text (Reddit sample: r/technology, r/singularity; Hacker News):
   terms distinctive of each community within an event, all windows pooled, using the
   weighted log-odds ratio with an informative Dirichlet prior (as in a2_keywords.py).
   Hacker News is down-sampled to --hn-docs documents per event so it does not swamp the prior.
   The Reddit sample is small (about 35 to 45 posts per subreddit and window), so these
   lists are a first look only; the full Reddit corpus is needed for firm comparisons.
Emotion profiles per community are in emotions/emotions_window.csv (community column).

Writes (to <out>/communities/):
  subreddit_ai_share.csv     subreddit, event, window, posts_total, posts_title_AI, share %, change vs before
  community_distinctive.csv  event, community, term, z, count_in, count_rest, doc_freq
"""
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import CountVectorizer

from common import DATA, load_all, outdir, parse_args, stopwords, tokenize

args = parse_args(__doc__, lambda ap: (
    ap.add_argument("--hn-docs", type=int, default=3000),
    ap.add_argument("--top", type=int, default=40),
    ap.add_argument("--seed", type=int, default=42)))
out = outdir(args, "communities")
stop = stopwords()

vt = pd.read_csv(DATA / "volume_table.csv")
vt["AI_title_share_pct"] = (100 * vt["posts_title_AI"] / vt["posts_total_approx"]).round(2)
base = vt[vt.window == "before"].set_index(["event", "subreddit"])["AI_title_share_pct"]
vt["share_change_vs_before_pp"] = [
    round(s - base.get((e, sub)), 2) if (e, sub) in base.index else np.nan
    for e, sub, s in zip(vt["event"], vt["subreddit"], vt["AI_title_share_pct"])]
vt[["subreddit", "event", "window", "posts_total_approx", "posts_title_AI", "AI_title_share_pct",
    "share_change_vs_before_pp", "note"]].sort_values(["subreddit", "event", "window"]
                                                     ).to_csv(out / "subreddit_ai_share.csv", index=False)

df = load_all(args)
rows = []
for ev, d in df.groupby("event"):
    hn = d[d.source == "hn"]
    d = pd.concat([d[d.source != "hn"], hn.sample(min(len(hn), args.hn_docs), random_state=args.seed)])
    cv = CountVectorizer(tokenizer=lambda t: tokenize(t, stop), lowercase=False, token_pattern=None, min_df=3)
    X = cv.fit_transform(d["text"])
    vocab = np.array(cv.get_feature_names_out())
    com = d["community"].values
    total = np.asarray(X.sum(0)).ravel()
    a0 = 500.0 * total / total.sum()
    A0 = a0.sum()
    for c in sorted(set(com)):
        m = com == c
        y_i = np.asarray(X[m].sum(0)).ravel()
        y_j = total - y_i
        n_i, n_j = y_i.sum(), y_j.sum()
        delta = (np.log((y_i + a0) / (n_i + A0 - y_i - a0)) - np.log((y_j + a0) / (n_j + A0 - y_j - a0)))
        z = delta / np.sqrt(1 / (y_i + a0) + 1 / (y_j + a0))
        dfreq = np.asarray((X[m] > 0).sum(0)).ravel()
        ok = dfreq >= 3
        for i in np.argsort(-z * ok)[: args.top]:
            if ok[i]:
                rows.append([ev, c, vocab[i], round(z[i], 2), int(y_i[i]), int(y_j[i]), int(dfreq[i])])
pd.DataFrame(rows, columns=["event", "community", "term", "z", "count_in", "count_rest", "doc_freq"]
             ).to_csv(out / "community_distinctive.csv", index=False)
print(f"wrote {out}")
