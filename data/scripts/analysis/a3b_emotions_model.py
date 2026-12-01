"""Emotions with a transformer classifier, to cross-check the lexicon results (a3_emotions.py).

Not run yet: the cloud environment cannot download models from huggingface.co.
Run on a machine with internet access:

  pip install transformers torch pandas
  python3 a3b_emotions_model.py --per-window 5000
  python3 a3b_emotions_model.py --model SamLowe/roberta-base-go_emotions --per-window 5000

Models
- j-hartmann/emotion-english-distilroberta-base (default): Ekman's six emotions + neutral
  (anger, disgust, fear, joy, neutral, sadness, surprise). Hartmann (2022).
- SamLowe/roberta-base-go_emotions: the 27 GoEmotions categories + neutral (Demszky et al.
  2020), trained on Reddit comments, multi-label.

Each document (first 512 tokens) in a random sample of --per-window documents per
source x event x window is classified. Writes (to <out>/emotions_model/<model-name>/):
  doc_scores.csv     doc_id, source, event, window, community, one probability column per label
  window_summary.csv source, event, window, community, docs, mean probability per label,
                     share of docs whose top label is that label
"""
import pandas as pd
from transformers import pipeline

from common import load_all, outdir, parse_args

args = parse_args(__doc__, lambda ap: (
    ap.add_argument("--model", default="j-hartmann/emotion-english-distilroberta-base"),
    ap.add_argument("--per-window", type=int, default=5000),
    ap.add_argument("--batch", type=int, default=32),
    ap.add_argument("--seed", type=int, default=42)))
out = outdir(args, "emotions_model/" + args.model.split("/")[-1])
clf = pipeline("text-classification", model=args.model, top_k=None, truncation=True, max_length=512)
df = load_all(args)
keys = ["source", "event", "window", "community"]
d = (df.groupby(keys, observed=True, group_keys=False)
       .apply(lambda g: g.sample(min(len(g), args.per_window), random_state=args.seed)))
rows = []
for doc_id, res in zip(d["doc_id"], clf(d["text"].str[:3000].tolist(), batch_size=args.batch)):
    rows.append({"doc_id": doc_id, **{r["label"]: r["score"] for r in res}})
sc = d[["doc_id"] + keys].merge(pd.DataFrame(rows), on="doc_id")
labels = [c for c in sc.columns if c not in ["doc_id"] + keys]
sc.to_csv(out / "doc_scores.csv", index=False)
sc["top"] = sc[labels].idxmax(axis=1)
g = sc.groupby(keys, observed=True)
summ = g[labels].mean().round(4).add_prefix("mean_")
summ.insert(0, "docs", g.size())
top = pd.crosstab([sc[k] for k in keys], sc["top"], normalize="index").round(4).add_prefix("top_share_")
summ.join(top).reset_index().to_csv(out / "window_summary.csv", index=False)
print(f"wrote {out}")
