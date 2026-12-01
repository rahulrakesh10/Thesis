"""Keywords per window: most frequent terms, and terms distinctive of a window.

Distinctiveness uses the weighted log-odds ratio with an informative Dirichlet prior
(Monroe, Colaresi & Quinn 2008, "Fightin' Words"): each window of an event is compared
with the other two windows of the same event; the prior is the event's whole corpus.
z > 1.96 means the term is used notably more in that window. Terms must appear in at
least --min-df documents of the window so one long post cannot dominate.

Writes (to <out>/keywords/), for each source (hn, reddit_sample):
  <source>_top_terms.csv       event, window, term, count, doc_freq, per_10k_tokens, rank
  <source>_distinctive.csv     event, window, term, z, count_window, count_rest, doc_freq
"""
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import CountVectorizer

from common import WINDOWS, load_all, outdir, parse_args, stopwords, tokenize

args = parse_args(__doc__, lambda ap: (
    ap.add_argument("--top", type=int, default=60),
    ap.add_argument("--min-df", type=int, default=0, help="0 = 0.2%% of window docs, at least 3")))
out = outdir(args, "keywords")
stop = stopwords()
df = load_all(args)


def analyse(sub, name):
    top_rows, dist_rows = [], []
    for ev, d in sub.groupby("event"):
        cv = CountVectorizer(tokenizer=lambda t: tokenize(t, stop), lowercase=False,
                             token_pattern=None, ngram_range=(1, 2), min_df=3)
        X = cv.fit_transform(d["text"])
        vocab = np.array(cv.get_feature_names_out())
        win = d["window"].astype(str).values
        counts = {w: np.asarray(X[win == w].sum(0)).ravel() for w in WINDOWS if (win == w).any()}
        dfreq = {w: np.asarray((X[win == w] > 0).sum(0)).ravel() for w in counts}
        ntok = {w: X[win == w][:, [i for i, v in enumerate(vocab) if " " not in v]].sum() for w in counts}
        total = sum(counts.values())
        a0 = 1000.0 * total / total.sum()  # informative prior, scaled
        A0 = a0.sum()
        for w in counts:
            ndocs = (win == w).sum()
            mdf = args.min_df or max(3, int(0.002 * ndocs))
            y_i = counts[w]
            y_j = total - y_i
            n_i, n_j = y_i.sum(), y_j.sum()
            delta = (np.log((y_i + a0) / (n_i + A0 - y_i - a0))
                     - np.log((y_j + a0) / (n_j + A0 - y_j - a0)))
            z = delta / np.sqrt(1.0 / (y_i + a0) + 1.0 / (y_j + a0))
            ok = dfreq[w] >= mdf
            order = np.argsort(-z * ok)[: args.top]
            for i in order:
                if ok[i]:
                    dist_rows.append([ev, w, vocab[i], round(z[i], 2), int(y_i[i]), int(y_j[i]), int(dfreq[w][i])])
            uni = np.array([" " not in v for v in vocab])
            order = np.argsort(-(dfreq[w] * uni))[: args.top]
            for r, i in enumerate(order, 1):
                top_rows.append([ev, w, vocab[i], int(y_i[i]), int(dfreq[w][i]),
                                 round(1e4 * y_i[i] / max(ntok[w], 1), 2), r])
    pd.DataFrame(top_rows, columns=["event", "window", "term", "count", "doc_freq", "per_10k_tokens", "rank"]
                 ).to_csv(out / f"{name}_top_terms.csv", index=False)
    pd.DataFrame(dist_rows, columns=["event", "window", "term", "z", "count_window", "count_rest", "doc_freq"]
                 ).to_csv(out / f"{name}_distinctive.csv", index=False)
    print(f"wrote {out}/{name}_*.csv")


for src, sub in df.groupby("source"):
    analyse(sub, src)
