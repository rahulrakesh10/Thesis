"""Emotions per window (eight emotions, not just positive/negative).

Method: NRC Word-Emotion Association Lexicon (EmoLex; Mohammad & Turney 2013), as bundled
in the `nrclex` package. Plutchik's eight basic emotions: anger, anticipation, disgust,
fear, joy, sadness, surprise, trust. Each document's tokens are looked up in the lexicon;
a word preceded within three tokens by a negator (not, no, never, n't ...) is skipped.
Domain words whose lexicon emotion comes from their everyday sense, not their AI sense
(e.g. "intelligence" -> fear/joy/trust, "machine" -> trust, "art" -> joy/sadness, and
software terms such as "execution", "terminal", "bug"), are excluded; the list is DOMAIN_EXCLUDE below and is written to the output for the record.

Lexicon counts show emotional vocabulary, not what a writer felt; they miss sarcasm and
context. See a3b_emotions_model.py for a transformer classifier to cross-check them.

Writes (to <out>/emotions/):
  emotions_window.csv  source, event, window, community, docs, tokens, emotion-word rate per
                       1,000 tokens for each emotion, share of docs with >= 1 word of it,
                       and each emotion's share of all emotion words (profile, sums to 100)
  emotions_weekly.csv  HN only: the same rates per week (days_from_event)
  emotions_top_words.csv  the words that drive each emotion per event x window (top 15)
  domain_exclude.txt   the excluded words
"""
import collections, json, os

import nrclex
import pandas as pd

from common import load_all, outdir, parse_args, tokenize

EMOTIONS = ["anger", "anticipation", "disgust", "fear", "joy", "sadness", "surprise", "trust"]
NEGATORS = {"not", "no", "never", "nobody", "nothing", "none", "neither", "nor", "without",
            "isn't", "aren't", "wasn't", "weren't", "don't", "doesn't", "didn't", "can't",
            "cannot", "won't", "wouldn't", "shouldn't", "couldn't", "hardly"}
DOMAIN_EXCLUDE = set("""
intelligence artificial machine machines learning model models system systems art arts
word words score network networks computer data code deep chat engine technology program
programming language generative intelligent tree trees mining bot bots agent agents
execution terminal default bug react ram lines error production architecture team level
content case
""".split())

args = parse_args(__doc__)
out = outdir(args, "emotions")
lex_path = os.path.join(os.path.dirname(nrclex.__file__), "data", "nrc_en.json")
LEX = {w: [e for e in es if e in EMOTIONS] for w, es in json.load(open(lex_path)).items()
       if w not in DOMAIN_EXCLUDE}
LEX = {w: es for w, es in LEX.items() if es}
(out / "domain_exclude.txt").write_text("\n".join(sorted(DOMAIN_EXCLUDE)) + "\n")

df = load_all(args)


def score(text):
    toks = tokenize(text, None, min_len=1)
    c = collections.Counter()
    words = collections.defaultdict(list)
    for i, t in enumerate(toks):
        es = LEX.get(t)
        if not es:
            continue
        if any(p in NEGATORS or p.endswith("n't") for p in toks[max(0, i - 3):i]):
            continue
        for e in es:
            c[e] += 1
            words[e].append(t)
    return len(toks), c, words


rows = []
for text in df["text"]:
    n, c, _ = score(text)
    rows.append([n] + [c.get(e, 0) for e in EMOTIONS])
em = pd.DataFrame(rows, columns=["tokens"] + EMOTIONS)
df = pd.concat([df.reset_index(drop=True), em], axis=1)


def summarise(g):
    tok = g["tokens"].sum()
    r = {"docs": len(g), "tokens": int(tok)}
    allw = sum(g[e].sum() for e in EMOTIONS)
    for e in EMOTIONS:
        r[f"{e}_per_1k"] = round(1000 * g[e].sum() / tok, 3)
    for e in EMOTIONS:
        r[f"{e}_doc_share"] = round((g[e] > 0).mean(), 4)
    for e in EMOTIONS:
        r[f"{e}_profile_pct"] = round(100 * g[e].sum() / allw, 2) if allw else 0
    return pd.Series(r)


keys = ["source", "event", "window"]
a = df.groupby(keys, observed=True).apply(summarise, include_groups=False).reset_index()
a.insert(3, "community", "ALL")
b = df.groupby(keys + ["community"], observed=True).apply(summarise, include_groups=False).reset_index()
b = b[b["source"] == "reddit_sample"]
pd.concat([a, b]).to_csv(out / "emotions_window.csv", index=False)

hn = df[df.source == "hn"].copy()
hn["days_from_event"] = (hn["days_from_event"] // 7) * 7
w = hn.groupby(["event", "window", "days_from_event"], observed=True).apply(summarise, include_groups=False).reset_index()
w.to_csv(out / "emotions_weekly.csv", index=False)

top = []
for (src, ev, win), g in df.groupby(keys, observed=True):
    cnt = {e: collections.Counter() for e in EMOTIONS}
    for text in g["text"]:
        _, _, words = score(text)
        for e, ws in words.items():
            cnt[e].update(ws)
    for e in EMOTIONS:
        top.append([src, ev, win, e, "; ".join(f"{t} ({n})" for t, n in cnt[e].most_common(15))])
pd.DataFrame(top, columns=keys + ["emotion", "top_words"]).to_csv(out / "emotions_top_words.csv", index=False)
print(a[["source", "event", "window"] + [f"{e}_profile_pct" for e in EMOTIONS]].to_string(index=False))
