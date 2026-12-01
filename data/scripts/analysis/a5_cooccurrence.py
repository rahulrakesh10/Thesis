"""Words that go together with AI and with each event, per window.

For each event x window (Hacker News) after the event, with the event name as anchor,
counts the documents that contain both the anchor and a word, and computes the lift
(how many times more likely the word is in documents with the anchor than overall) and
PMI = log2(lift). Words must co-occur with the anchor in at least --min-co documents.
"ai" is not used as a PMI anchor: the corpus was collected on "AI", so nearly every document
contains it and lift is close to 1 for every word. For "ai", and for the event name, the
script lists the most frequent adjacent word pairs (collocations) instead.

Writes (to <out>/cooccurrence/):
  cooc_anchor.csv     event, window, anchor, word, co_docs, word_docs, anchor_docs, lift, pmi
  collocations.csv    event, window, anchor, phrase, count (phrases like "generative ai", "ai slop")
"""
import collections, math

import pandas as pd

from common import WINDOWS, load_all, outdir, parse_args, stopwords, tokenize

args = parse_args(__doc__, lambda ap: (
    ap.add_argument("--min-co", type=int, default=0, help="0 = 1%% of anchor docs, at least 10"),
    ap.add_argument("--top", type=int, default=40)))
out = outdir(args, "cooccurrence")
stop = stopwords()
df = load_all(args)
df = df[df.source == "hn"]

rows, coll = [], []
for (ev, w), d in df.groupby(["event", "window"], observed=True):
    anchors = ["ai", ev.lower()] if w != "before" else ["ai"]
    docs = [set(tokenize(t, stop)) for t in d["text"]]
    n = len(docs)
    wdf = collections.Counter(x for s in docs for x in s)
    for a in anchors:
        with_a = [s for s in docs if a in s]
        na = len(with_a)
        if na < 20:
            continue
        min_co = args.min_co or max(10, int(0.01 * na))
        co = collections.Counter(x for s in with_a for x in s if x != a)
        cand = []
        for x, c in co.items():
            if c < min_co:
                continue
            lift = (c / na) / (wdf[x] / n)
            cand.append([ev, w, a, x, c, wdf[x], na, round(lift, 3), round(math.log2(lift), 3)])
        cand.sort(key=lambda r: -r[-1])
        if a != "ai":
            rows += cand[: args.top]
        # adjacent collocations with the anchor
        bc = collections.Counter()
        for t in d["text"]:
            toks = tokenize(t, None)
            for x, y in zip(toks, toks[1:]):
                if a in (x, y) and x != y and (x not in stop or y not in stop) and not (x in stop and y == a) and not (x == a and y in stop):
                    bc[f"{x} {y}"] += 1
        coll += [[ev, w, a, p, c] for p, c in bc.most_common(args.top)]
    print(ev, w, n, "docs")

pd.DataFrame(rows, columns=["event", "window", "anchor", "word", "co_docs", "word_docs", "anchor_docs", "lift", "pmi"]
             ).to_csv(out / "cooc_anchor.csv", index=False)
pd.DataFrame(coll, columns=["event", "window", "anchor", "phrase", "count"]).to_csv(out / "collocations.csv", index=False)
print(f"wrote {out}")
