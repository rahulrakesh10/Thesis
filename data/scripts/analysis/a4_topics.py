"""Topic analysis: which themes the AI discussion is about, and how their share changes.

Method: NMF topic model on TF-IDF (unigrams + bigrams), fitted once per event on all three
windows together (Hacker News), so the same topics can be compared before / immediately
after / a year after the event. Documents shorter than --min-tokens are left out.
Topics are numbered, not named: the top words and example documents are there so the
topics can be labelled by a person.

Writes (to <out>/topics/):
  topics_terms.csv       event, topic, top 15 terms
  topics_by_window.csv   event, window, topic, mean weight share (%), share of docs where
                         it is the dominant topic (%)
  topics_weekly.csv      event, window, days_from_event (week), topic, mean weight share (%)
  topics_examples.csv    event, topic, 3 example documents (first 300 characters)
"""
import numpy as np
import pandas as pd
from sklearn.decomposition import NMF
from sklearn.feature_extraction.text import TfidfVectorizer

from common import load_all, outdir, parse_args, stopwords, tokenize

args = parse_args(__doc__, lambda ap: (
    ap.add_argument("--k", type=int, default=12, help="topics per event"),
    ap.add_argument("--min-tokens", type=int, default=12),
    ap.add_argument("--fit-max", type=int, default=40000, help="max docs used to fit per event"),
    ap.add_argument("--seed", type=int, default=42)))
out = outdir(args, "topics")
stop = stopwords()
df = load_all(args)
df = df[df.source == "hn"].copy()
df["toks"] = df["text"].map(lambda t: tokenize(t, stop))
df = df[df["toks"].str.len() >= args.min_tokens].reset_index(drop=True)

terms, by_win, weekly, examples = [], [], [], []
for ev, d in df.groupby("event"):
    d = d.reset_index(drop=True)
    vec = TfidfVectorizer(analyzer=lambda toks: toks + [a + " " + b for a, b in zip(toks, toks[1:])],
                          min_df=10, max_df=0.4, sublinear_tf=True)
    X = vec.fit_transform(d["toks"])
    fit_idx = d.sample(min(len(d), args.fit_max), random_state=args.seed).index
    nmf = NMF(n_components=args.k, init="nndsvd", random_state=args.seed, max_iter=400)
    nmf.fit(X[fit_idx])
    W = nmf.transform(X)
    vocab = np.array(vec.get_feature_names_out())
    for k in range(args.k):
        terms.append([ev, k + 1, ", ".join(vocab[np.argsort(-nmf.components_[k])[:15]])])
        for i in np.argsort(-W[:, k])[:3]:
            examples.append([ev, k + 1, d.loc[i, "window"], d.loc[i, "text"][:300]])
    share = W / np.clip(W.sum(1, keepdims=True), 1e-12, None)
    dom = W.argmax(1)
    has = W.sum(1) > 0
    win = d["window"].astype(str).values
    for w in ["before", "immediate", "long"]:
        m = (win == w) & has
        for k in range(args.k):
            by_win.append([ev, w, k + 1, round(100 * share[m, k].mean(), 2), round(100 * (dom[m] == k).mean(), 2)])
    wk = (d["days_from_event"] // 7 * 7).values
    for (w, day), idx in pd.Series(range(len(d))).groupby([win, wk]).groups.items():
        idx = [i for i in idx if has[i]]
        for k in range(args.k):
            weekly.append([ev, w, day, k + 1, round(100 * share[idx, k].mean(), 2)])
    print(f"{ev}: {len(d):,} docs, reconstruction err {nmf.reconstruction_err_:.1f}")

pd.DataFrame(terms, columns=["event", "topic", "top_terms"]).to_csv(out / "topics_terms.csv", index=False)
pd.DataFrame(by_win, columns=["event", "window", "topic", "mean_share_pct", "dominant_share_pct"]
             ).to_csv(out / "topics_by_window.csv", index=False)
pd.DataFrame(weekly, columns=["event", "window", "days_from_event", "topic", "mean_share_pct"]
             ).to_csv(out / "topics_weekly.csv", index=False)
pd.DataFrame(examples, columns=["event", "topic", "window", "text_start"]).to_csv(out / "topics_examples.csv", index=False)
print(f"wrote {out}")
