"""Semantics: what "AI" (and a few other words) means in each window, from word embeddings.

Method: a separate word2vec model (gensim, skip-gram) is trained on each event x window of
the Hacker News corpus, and the nearest neighbours of each target word are listed. A word's
neighbours approximate the contexts it is used in, so a change in neighbours between
windows points to a change in usage (a standard approach to semantic change; Hamilton,
Leskovec & Jurafsky 2016). Models are trained with --seeds different random seeds and
neighbours are ranked by mean similarity across seeds, which makes them more stable.
Small windows (AlphaGo, about 4,000 documents each) give noisier neighbours.

Writes (to <out>/semantics/):
  neighbours.csv     event, window, target, rank, neighbour, similarity
  neighbour_overlap.csv  event, target, window_a, window_b, jaccard of top-25 neighbours
"""
import itertools

import pandas as pd
from gensim.models import Word2Vec

from common import load_all, outdir, parse_args, tokenize

args = parse_args(__doc__, lambda ap: (
    ap.add_argument("--targets", default="ai,human,jobs,future,intelligence,model,artists,china,code"),
    ap.add_argument("--seeds", type=int, default=3),
    ap.add_argument("--topn", type=int, default=25)))
out = outdir(args, "semantics")
df = load_all(args)
df = df[df.source == "hn"]

rows, sets = [], {}
for (ev, w), d in df.groupby(["event", "window"], observed=True):
    sents = [tokenize(t, None) for t in d["text"]]
    targets = args.targets.split(",") + ([ev.lower()] if w != "before" else [])
    sims = {t: {} for t in targets}
    for s in range(args.seeds):
        m = Word2Vec(sents, vector_size=100, window=5, min_count=10, sg=1, epochs=5, workers=4, seed=s)
        for t in targets:
            if t in m.wv:
                for nb, sim in m.wv.most_similar(t, topn=100):
                    sims[t][nb] = sims[t].get(nb, 0) + sim / args.seeds
    for t in targets:
        top = sorted(sims[t].items(), key=lambda x: -x[1])[: args.topn]
        sets[(ev, w, t)] = {nb for nb, _ in top}
        rows += [[ev, w, t, r, nb, round(sim, 3)] for r, (nb, sim) in enumerate(top, 1)]
    print(ev, w, len(sents), "docs")
pd.DataFrame(rows, columns=["event", "window", "target", "rank", "neighbour", "similarity"]
             ).to_csv(out / "neighbours.csv", index=False)
ov = []
for (ev, t) in {(k[0], k[2]) for k in sets}:
    for a, b in itertools.combinations(["before", "immediate", "long"], 2):
        A, B = sets.get((ev, a, t)), sets.get((ev, b, t))
        if A and B:
            ov.append([ev, t, a, b, round(len(A & B) / len(A | B), 3)])
pd.DataFrame(ov, columns=["event", "target", "window_a", "window_b", "jaccard_top25"]
             ).sort_values(["event", "target"]).to_csv(out / "neighbour_overlap.csv", index=False)
print(f"wrote {out}")
