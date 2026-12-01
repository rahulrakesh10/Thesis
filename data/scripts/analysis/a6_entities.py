"""Named entities talked about in each window (people, organisations, places, products).

Method: spaCy `en_core_web_sm` named-entity recogniser on a random sample of up to
--per-window documents per event x window (text cut at 1,500 characters). Entity text is
normalised (whitespace, leading "the", trailing possessive 's). Counts are documents
mentioning the entity, also per 1,000 sampled documents so windows can be compared.
The small spaCy model makes mistakes on new product names (e.g. it may tag "ChatGPT" as
ORG or PRODUCT, or miss it); the label column shows what it chose.

Install: pip install spacy && python -m spacy download en_core_web_sm

Writes (to <out>/entities/):
  entities.csv         source, event, window, label, entity, docs, per_1k_docs, rank_in_label
  entities_merged.csv  source, event, window, entity, labels, docs, per_1k_docs, rank: one row per
                       entity whatever label(s) the model gave it (case folded, most common
                       spelling shown); generic terms in GENERIC (AI, ML, API ...) are left out
"""
import collections, re

import pandas as pd
import spacy

from common import load_all, outdir, parse_args

LABELS = {"PERSON", "ORG", "GPE", "NORP", "PRODUCT", "EVENT", "LAW", "WORK_OF_ART", "LOC"}
GENERIC = {"ai", "ml", "agi", "llm", "llms", "api", "apis", "gpu", "gpus", "ui", "cli", "nlp", "ux",
           "ai/ml", "ml/ai", "artificial intelligence", "onsite", "remote", "saas", "cpu", "os", "devs",
           "hn", "ceo", "ceos", "faq", "sql", "url", "ide", "sdk", "json", "pdf", "rag", "gpt"}
args = parse_args(__doc__, lambda ap: (
    ap.add_argument("--per-window", type=int, default=12000),
    ap.add_argument("--top", type=int, default=40),
    ap.add_argument("--seed", type=int, default=42)))
out = outdir(args, "entities")
nlp = spacy.load("en_core_web_sm", disable=["tagger", "parser", "lemmatizer", "attribute_ruler"])
df = load_all(args)


def norm(t):
    t = re.sub(r"\s+", " ", t).strip(" \"'()[].,:;")
    t = re.sub(r"^(the|The) ", "", t)
    return re.sub(r"['’]s$", "", t)


rows, merged = [], []
for (src, ev, w), d in df.groupby(["source", "event", "window"], observed=True):
    d = d.sample(min(len(d), args.per_window), random_state=args.seed)
    cnt, mcnt, spell, labs = collections.Counter(), collections.Counter(), collections.defaultdict(collections.Counter), collections.defaultdict(set)
    for doc in nlp.pipe((t[:1500] for t in d["text"]), batch_size=256, n_process=4):
        ents = {(e.label_, norm(e.text)) for e in doc.ents if e.label_ in LABELS and len(norm(e.text)) > 1}
        cnt.update(ents)
        keys = set()
        for lab, ent in ents:
            k = ent.lower()
            spell[k][ent] += 1
            labs[k].add(lab)
            keys.add(k)
        mcnt.update(k for k in keys if k not in GENERIC)
    n = len(d)
    by_label = collections.defaultdict(list)
    for (lab, ent), c in cnt.items():
        by_label[lab].append((c, ent))
    for lab, items in by_label.items():
        for r, (c, ent) in enumerate(sorted(items, reverse=True)[: args.top], 1):
            rows.append([src, ev, w, lab, ent, c, round(1000 * c / n, 2), r])
    for r, (k, c) in enumerate(mcnt.most_common(args.top * 2), 1):
        merged.append([src, ev, w, spell[k].most_common(1)[0][0], "/".join(sorted(labs[k])), c, round(1000 * c / n, 2), r])
    print(src, ev, w, n, "docs")
pd.DataFrame(rows, columns=["source", "event", "window", "label", "entity", "docs", "per_1k_docs", "rank_in_label"]
             ).to_csv(out / "entities.csv", index=False)
pd.DataFrame(merged, columns=["source", "event", "window", "entity", "labels", "docs", "per_1k_docs", "rank"]
             ).to_csv(out / "entities_merged.csv", index=False)
print(f"wrote {out}")
