"""Turn collected Reddit posts/comments into the per-segment AI emotion dataset.

Steps 2-7 of Yadira's task list (2026-12-04):
  2. split every post/comment into segments of 1-2 sentences, linked to the original post
  3. score subjectivity and drop objective and non-relevant segments
  4. sentiment polarity, keeping the numeric scores
  5. fine-grained emotions per segment
  6. flag whether the segment is associated with one of the three events
  7. write one row per segment: id, text, emotion, polarity, event, day, month, year, ...

Input: the folder written by collect_reddit_ai.py (posts.csv, comments.csv,
parent_posts.csv). `--input-sample` instead reads the older sample_<Event>.csv files
(posts only), which is how the script was tested in the cloud.

Method (every choice is a flag; record any change in data/dataset/README.md)
- Cleaning: URLs, markdown links/formatting, code blocks and quoted lines ("> ...",
  text the commenter is quoting from someone else) are removed. Deleted/removed
  texts and bot accounts (AutoModerator, names ending in "bot") are dropped.
  Exact duplicate texts are kept once (first by time).
- AI rule (document level): a post/comment is kept only if its text contains
  "AI"/"AIs" as a whole word in capitals, "A.I.", or "artificial intelligence"
  (any case). Arctic Shift's search is not case-sensitive, so this removes e.g. "ai"
  in other languages. Posts are checked on title + body.
- Segments: text is split into sentences with a rule-based splitter (sentence end
  = . ! ? followed by space and a capital/quote/digit, or a line break; common
  abbreviations protected). Each sentence is a segment; a sentence of fewer than
  --min-words words is joined to the next one, so a segment has 1 or 2 sentences.
  The post title is its own segment. segment_id = <reddit fullname>_s<nn>
  (t3_ = post, t1_ = comment), so every segment links back to its post/comment.
- Relevance: "direct" if the segment mentions AI (AI rule above, or an AI-system
  term: machine/deep learning, neural network, LLM, GPT, ChatGPT, AlphaGo,
  DeepMind, DeepSeek, OpenAI, chatbot, AGI); "context" if it is the sentence right
  before/after a direct one in the same post/comment (pronouns like "it" usually
  refer back); otherwise "none". Kept: direct + context (--relevance).
- Subjectivity: TextBlob (pattern lexicon), 0 = objective, 1 = subjective. Kept:
  subjectivity >= --min-subjectivity (default 0.1). All scores are kept in
  segments_all.parquet, so the cut can be changed later without re-running.
- Polarity: three numeric scores are kept.
    polarity_model = P(positive) - P(negative), -1..1, from
      cardiffnlp/twitter-roberta-base-sentiment-latest (RoBERTa, 124M tweets);
    polarity_vader = VADER compound (-1..1), a lexicon made for social media;
    polarity_textblob = TextBlob polarity (-1..1).
  `polarity` = polarity_model (or VADER with --skip-models); `polarity_label` =
  the model's top class (VADER: >= 0.05 positive, <= -0.05 negative).
- Emotions: SamLowe/roberta-base-go_emotions (RoBERTa fine-tuned on GoEmotions,
  58k Reddit comments, 27 emotions + neutral; Demszky et al. 2020, cited in the
  proposal). `emotion` = top label (may be "neutral"), `emotion_score` its
  probability, `emotion_nonneutral` = top label other than neutral, and
  `emotion_ekman` = the GoEmotions authors' mapping to Ekman's six + neutral.
  All 28 probabilities go to emotion_probs.parquet.
- Events: event_mention = event names in the segment (AlphaGo / Lee Sedol,
  ChatGPT, DeepSeek; any case). event_window = the event whose before (3 months
  before), immediate (first 3 months) or long (months 12-15 after) window the
  date falls in. `event` = the mentioned event(s), else the window event, else
  "none"; `event_link` says which (mention / window / both / none).
- Authors are replaced by a salted hash (proposal: anonymize usernames). The salt is
  stored in <out>/.salt; keep it private and do not commit it.

Outputs (in --out)
  dataset.csv / dataset.parquet  kept segments, one row each (columns: see README)
  emotion_probs.parquet          segment_id + 28 GoEmotions probabilities
  segments_all.parquet           every segment before filtering, with relevance,
                                 subjectivity and lexicon polarity (no model output)
  posts.csv                      post table for linking (post_id, subreddit, date, title, score)
  filter_log.csv                 how many items/segments each step kept
Model outputs are cached in <out>/cache/ in chunks, so an interrupted run resumes.

Examples
  python3 build_segments.py --in ~/thesis-data/reddit_ai --out ~/thesis-data/ai_dataset
  python3 build_segments.py --input-sample ../../.. --out /tmp/ds --skip-models   # no downloads
"""
import argparse, hashlib, html, json, pathlib, re, secrets, sys

import pandas as pd

EVENT_DATES = {"AlphaGo": "2016-03-09", "ChatGPT": "2022-11-30", "DeepSeek": "2025-01-20"}
EVENT_NAMES = {
    "AlphaGo": re.compile(r"\balpha\s?go\b|\blee\s?se-?dol\b", re.I),
    "ChatGPT": re.compile(r"\bchat\s?-?gpt\b", re.I),
    "DeepSeek": re.compile(r"\bdeep\s?seek\b", re.I),
}
AI_STRICT = re.compile(r"\bAIs?\b|\bA\.I\.?(?=\W|$)")  # case-sensitive on purpose
AI_PHRASE = re.compile(r"artificial\s+intelligence", re.I)
AI_SYSTEMS = re.compile(
    r"\b(machine\s+learning|deep\s+learning|neural\s+net(?:work)?s?|LLMs?|large\s+language\s+models?|"
    r"GPT-?\d*o?|chat\s?-?gpt|alpha\s?go|alpha\s?zero|deep\s?mind|deep\s?seek|open\s?ai|chat\s?bots?|AGI)\b", re.I)

GO_EMOTIONS = ["admiration", "amusement", "anger", "annoyance", "approval", "caring", "confusion",
               "curiosity", "desire", "disappointment", "disapproval", "disgust", "embarrassment",
               "excitement", "fear", "gratitude", "grief", "joy", "love", "nervousness", "optimism",
               "pride", "realization", "relief", "remorse", "sadness", "surprise", "neutral"]
# Ekman mapping published with GoEmotions (google-research/goemotions, ekman_mapping.json)
EKMAN = {"anger": ["anger", "annoyance", "disapproval"], "disgust": ["disgust"],
         "fear": ["fear", "nervousness"],
         "joy": ["joy", "amusement", "approval", "excitement", "gratitude", "love", "optimism",
                 "relief", "pride", "admiration", "desire", "caring"],
         "sadness": ["sadness", "disappointment", "embarrassment", "grief", "remorse"],
         "surprise": ["surprise", "realization", "confusion", "curiosity"], "neutral": ["neutral"]}

EMPTY = {"", "[removed]", "[deleted]", "nan", "None"}
URL_RE = re.compile(r"https?://\S+|www\.\S+")
MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
CODE_BLOCK = re.compile(r"```.*?```", re.S)
INLINE_FMT = re.compile(r"[*_~`#^]+|&gt;!|!&lt;|\^\(|\)\^")
ABBREV = ["e.g.", "i.e.", "etc.", "vs.", "Mr.", "Mrs.", "Ms.", "Dr.", "Prof.", "Inc.", "Ltd.", "Jr.",
          "Sr.", "St.", "U.S.", "U.K.", "U.S.A.", "A.I.", "approx.", "a.m.", "p.m.", "No.", "Fig.", "cf."]
SENT_END = re.compile(r"(?<=[.!?])[\"')\]]*\s+(?=[\"'(\[]?[A-Z0-9])")


# ---------------------------------------------------------------- text helpers
def clean(text):
    text = "" if text is None else str(text)
    if text.strip() in EMPTY:
        return ""
    text = html.unescape(text)
    text = CODE_BLOCK.sub(" ", text)
    lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith(">")]  # quoted text
    text = "\n".join(lines)
    text = MD_LINK.sub(r"\1", text)
    text = URL_RE.sub(" ", text)
    text = INLINE_FMT.sub("", text)
    text = re.sub(r"[ \t ]+", " ", text)
    return text.strip()


def sentences(text):
    out = []
    for para in re.split(r"\n\s*\n|\n(?=\s*[-*\d]+[.)]?\s)|\n", text):
        para = para.strip(" -*\t")
        if not para:
            continue
        protected = para
        for i, ab in enumerate(ABBREV):
            protected = protected.replace(ab, ab.replace(".", f"\u0000{i}\u0000"))
        for s in SENT_END.split(protected):
            s = re.sub(r"\u0000\d+\u0000", ".", s).strip()
            if re.search(r"[A-Za-z]", s):
                out.append(s)
    return out


def segments(text, min_words):
    """Group sentences into segments of 1-2 sentences: a short sentence is joined to the next."""
    sents, segs, i = sentences(text), [], 0
    while i < len(sents):
        s = sents[i]
        if len(s.split()) < min_words and i + 1 < len(sents):
            segs.append(s + " " + sents[i + 1]); i += 2
        else:
            segs.append(s); i += 1
    return segs


def is_ai(text):
    return bool(AI_STRICT.search(text) or AI_PHRASE.search(text))


def ai_terms(text):
    found = [m.group(0) for m in AI_STRICT.finditer(text)] + [m.group(0) for m in AI_PHRASE.finditer(text)]
    found += [m.group(0) for m in AI_SYSTEMS.finditer(text)]
    return "|".join(sorted({f.lower() for f in found}))


# ---------------------------------------------------------------- loading
def load_collected(folder):
    folder = pathlib.Path(folder).expanduser()
    p = pd.read_csv(folder / "posts.csv", dtype=str, keep_default_na=False)
    docs = [pd.DataFrame({
        "doc_id": "t3_" + p["id"], "doc_type": "post", "post_id": p["id"], "parent_id": "",
        "subreddit": p["subreddit"], "created_utc": p["created_utc"], "author": p["author"],
        "title": p["title"], "body": p["selftext"], "reddit_score": p["score"], "keyword": p["keyword"]})]
    posts = p[["id", "subreddit", "created_utc", "title", "score", "num_comments", "permalink"]]
    cpath = folder / "comments.csv"
    if cpath.exists():
        c = pd.read_csv(cpath, dtype=str, keep_default_na=False)
        docs.append(pd.DataFrame({
            "doc_id": "t1_" + c["id"], "doc_type": "comment", "post_id": c["link_id"].str.replace("t3_", "", regex=False),
            "parent_id": c["parent_id"], "subreddit": c["subreddit"], "created_utc": c["created_utc"],
            "author": c["author"], "title": "", "body": c["body"], "reddit_score": c["score"], "keyword": c["keyword"]}))
    ppath = folder / "parent_posts.csv"
    if ppath.exists():
        posts = pd.concat([posts, pd.read_csv(ppath, dtype=str, keep_default_na=False)], ignore_index=True)
    return pd.concat(docs, ignore_index=True), posts.drop_duplicates("id")


def load_sample(folder):
    frames = []
    for f in sorted(pathlib.Path(folder).expanduser().glob("sample_*.csv")):
        d = pd.read_csv(f, dtype=str, keep_default_na=False)
        frames.append(d)
    p = pd.concat(frames, ignore_index=True).drop_duplicates("id")
    p["author"] = p.get("author", "")
    p["permalink"] = p.get("permalink", "")
    docs = pd.DataFrame({
        "doc_id": "t3_" + p["id"], "doc_type": "post", "post_id": p["id"], "parent_id": "",
        "subreddit": p["subreddit"], "created_utc": p["created_utc"], "author": p["author"],
        "title": p["title"], "body": p["selftext"], "reddit_score": p["score"], "keyword": "AI"})
    return docs, p[["id", "subreddit", "created_utc", "title", "score", "num_comments", "permalink"]]


# ---------------------------------------------------------------- events
def event_window(dates):
    """Name of the event whose before/immediate/long window contains each date, plus the window."""
    ev = pd.Series("", index=dates.index)
    win = pd.Series("", index=dates.index)
    for name, d0 in EVENT_DATES.items():
        d0 = pd.Timestamp(d0)
        for w, (a, b) in {"before": (-3, 0), "immediate": (0, 3), "long": (12, 15)}.items():
            m = (dates >= d0 + pd.DateOffset(months=a)) & (dates < d0 + pd.DateOffset(months=b))
            ev[m], win[m] = name, w
    return ev, win


def nearest_event_days(dates):
    diffs = pd.DataFrame({n: (dates - pd.Timestamp(d)).dt.days for n, d in EVENT_DATES.items()})
    nearest = diffs.abs().idxmin(axis=1)
    return nearest, diffs.to_numpy()[range(len(diffs)), diffs.columns.get_indexer(nearest)]


# ---------------------------------------------------------------- models
def device():
    try:
        import torch
        if torch.backends.mps.is_available():
            return "mps"
        if torch.cuda.is_available():
            return 0
    except Exception:
        pass
    return -1


def run_model(name, seg, cache_dir, batch, chunk, max_length=128):
    """Run a text-classification model on seg (segment_id, text); cached in chunks. Returns a wide frame."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    done = pd.concat([pd.read_parquet(f) for f in sorted(cache_dir.glob("part_*.parquet"))], ignore_index=True) \
        if any(cache_dir.glob("part_*.parquet")) else pd.DataFrame(columns=["segment_id"])
    todo = seg[~seg["segment_id"].isin(set(done["segment_id"]))]
    print(f"  {name}: {len(done)} cached, {len(todo)} to score", flush=True)
    if len(todo):
        from transformers import pipeline
        clf = pipeline("text-classification", model=name, top_k=None, truncation=True,
                       max_length=max_length, device=device())
        n0 = len(list(cache_dir.glob("part_*.parquet")))
        for k, i in enumerate(range(0, len(todo), chunk)):
            part = todo.iloc[i:i + chunk]
            res = clf(part["text"].tolist(), batch_size=batch)
            rows = [{"segment_id": sid, **{r["label"]: r["score"] for r in rr}} for sid, rr in zip(part["segment_id"], res)]
            pd.DataFrame(rows).to_parquet(cache_dir / f"part_{n0 + k:05d}.parquet", index=False)
            print(f"    {min(i + chunk, len(todo))}/{len(todo)}", flush=True)
        done = pd.concat([pd.read_parquet(f) for f in sorted(cache_dir.glob("part_*.parquet"))], ignore_index=True)
    return done.drop_duplicates("segment_id")


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--in", dest="inp", help="folder from collect_reddit_ai.py")
    src.add_argument("--input-sample", help="folder with sample_<Event>.csv (posts only; for testing)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--min-words", type=int, default=5, help="sentences shorter than this are joined to the next")
    ap.add_argument("--max-words", type=int, default=120, help="drop segments longer than this (list dumps, tables)")
    ap.add_argument("--min-subjectivity", type=float, default=0.1)
    ap.add_argument("--relevance", nargs="+", default=["direct", "context"])
    ap.add_argument("--skip-models", action="store_true", help="lexicon scores only (no transformer downloads)")
    ap.add_argument("--emotion-model", default="SamLowe/roberta-base-go_emotions")
    ap.add_argument("--sentiment-model", default="cardiffnlp/twitter-roberta-base-sentiment-latest")
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--chunk", type=int, default=5000, help="segments per cached model chunk")
    ap.add_argument("--limit", type=int, default=0, help="only the first N kept segments go to the models (testing)")
    a = ap.parse_args()

    from textblob import TextBlob
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

    out = pathlib.Path(a.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    log = []
    docs, posts = load_collected(a.inp) if a.inp else load_sample(a.input_sample)
    log.append(("documents collected", len(docs)))

    # documents: clean, drop deleted/bots/duplicates, strict AI rule
    docs["created"] = pd.to_datetime(pd.to_numeric(docs["created_utc"], errors="coerce"), unit="s", utc=True)
    docs = docs.dropna(subset=["created"]).sort_values("created").drop_duplicates("doc_id")
    docs["title_c"] = docs["title"].map(clean)
    docs["body_c"] = docs["body"].map(clean)
    docs = docs[(docs["title_c"] != "") | (docs["body_c"] != "")]
    log.append(("not deleted/removed/empty", len(docs)))
    bot = docs["author"].str.fullmatch(r"(?i)automoderator|.*bot", na=False)
    docs = docs[~bot]
    log.append(("not a bot account", len(docs)))
    full = (docs["title_c"] + " " + docs["body_c"]).str.strip()
    docs = docs[~full.duplicated()]
    log.append(("not an exact duplicate text", len(docs)))
    docs = docs[(docs["title_c"] + " " + docs["body_c"]).map(is_ai)]
    log.append(("strict AI rule (AI / A.I. / artificial intelligence)", len(docs)))
    print("\n".join(f"{k}: {v}" for k, v in log), flush=True)

    # segments
    salt_f = out / ".salt"
    if not salt_f.exists():
        salt_f.write_text(secrets.token_hex(16))
    salt = salt_f.read_text().strip()
    rows = []
    for d in docs.itertuples(index=False):
        segs = ([d.title_c] if d.title_c else []) + segments(d.body_c, a.min_words)
        for i, s in enumerate(segs):
            rows.append((f"{d.doc_id}_s{i:02d}", d.doc_id, i, len(segs), s))
    seg = pd.DataFrame(rows, columns=["segment_id", "doc_id", "segment_index", "n_segments_in_doc", "text"])
    seg = seg.merge(docs[["doc_id", "doc_type", "post_id", "parent_id", "subreddit", "created", "author",
                          "reddit_score", "keyword"]], on="doc_id")
    seg["author_hash"] = seg["author"].map(
        lambda u: "" if u in EMPTY or u == "[deleted]" else hashlib.sha256((salt + u).encode()).hexdigest()[:12])
    seg = seg.drop(columns="author")
    seg["n_words"] = seg["text"].str.split().str.len()
    log.append(("segments (all)", len(seg)))

    # relevance
    direct = seg["text"].map(lambda t: bool(is_ai(t) or AI_SYSTEMS.search(t)))
    prev_d = direct.groupby(seg["doc_id"]).shift(1, fill_value=False)
    next_d = direct.groupby(seg["doc_id"]).shift(-1, fill_value=False)
    seg["relevance"] = "none"
    seg.loc[prev_d | next_d, "relevance"] = "context"
    seg.loc[direct, "relevance"] = "direct"
    seg["ai_terms"] = seg["text"].map(ai_terms)

    # lexicon scores on every segment
    vader = SentimentIntensityAnalyzer()
    tb = seg["text"].map(lambda t: TextBlob(t).sentiment)
    seg["subjectivity"] = tb.map(lambda s: round(s.subjectivity, 4))
    seg["polarity_textblob"] = tb.map(lambda s: round(s.polarity, 4))
    seg["polarity_vader"] = seg["text"].map(lambda t: vader.polarity_scores(t)["compound"])

    # dates and events
    dates = seg["created"].dt.tz_convert(None)
    seg["date"] = dates.dt.strftime("%Y-%m-%d")
    seg["day"], seg["month"], seg["year"] = dates.dt.day, dates.dt.month, dates.dt.year
    seg["year_month"] = dates.dt.strftime("%Y-%m")
    seg["event_mention"] = seg["text"].map(lambda t: "+".join(n for n, r in EVENT_NAMES.items() if r.search(t)))
    seg["event_window"], seg["window"] = event_window(dates)
    seg["nearest_event"], seg["days_from_nearest_event"] = nearest_event_days(dates)
    seg["event"] = seg["event_mention"].where(seg["event_mention"] != "", seg["event_window"]).replace("", "none")
    seg["event_link"] = "none"
    seg.loc[seg["event_window"] != "", "event_link"] = "window"
    seg.loc[seg["event_mention"] != "", "event_link"] = "mention"
    both = (seg["event_mention"] != "") & seg.apply(lambda r: r["event_window"] != "" and r["event_window"] in r["event_mention"], axis=1)
    seg.loc[both, "event_link"] = "both"

    # filters
    seg["keep_relevant"] = seg["relevance"].isin(a.relevance)
    seg["keep_subjective"] = seg["subjectivity"] >= a.min_subjectivity
    seg["keep_length"] = seg["n_words"].between(3, a.max_words)
    seg["keep"] = seg["keep_relevant"] & seg["keep_subjective"] & seg["keep_length"]
    log += [("segments relevant to AI (" + "+".join(a.relevance) + ")", int(seg["keep_relevant"].sum())),
            (f"... and subjectivity >= {a.min_subjectivity}", int((seg["keep_relevant"] & seg["keep_subjective"]).sum())),
            (f"... and 3-{a.max_words} words (final)", int(seg["keep"].sum()))]
    seg.drop(columns=["created"]).to_parquet(out / "segments_all.parquet", index=False)
    kept = seg[seg["keep"]].drop(columns=["created", "keep", "keep_relevant", "keep_subjective", "keep_length"]).copy()
    if a.limit:
        kept = kept.head(a.limit)

    # models
    if a.skip_models:
        kept["polarity_model"] = float("nan")
        kept["polarity"] = kept["polarity_vader"]
        kept["polarity_label"] = pd.cut(kept["polarity_vader"], [-1.01, -0.05, 0.05, 1.01], right=False,
                                        labels=["negative", "neutral", "positive"]).astype(str)
        kept["polarity_source"] = "vader"
        for c in ["emotion", "emotion_score", "emotion_nonneutral", "emotion_nonneutral_score", "emotion_ekman"]:
            kept[c] = pd.NA
    else:
        sm = run_model(a.sentiment_model, kept[["segment_id", "text"]], out / "cache" / a.sentiment_model.split("/")[-1], a.batch, a.chunk)
        sm.columns = [c if c == "segment_id" else c.lower() for c in sm.columns]
        sm["polarity_model"] = (sm["positive"] - sm["negative"]).round(4)
        sm["polarity_label"] = sm[["negative", "neutral", "positive"]].idxmax(axis=1)
        sm = sm.rename(columns={"negative": "p_negative", "neutral": "p_neutral", "positive": "p_positive"})
        kept = kept.merge(sm, on="segment_id", how="left")
        kept["polarity"] = kept["polarity_model"]
        kept["polarity_source"] = a.sentiment_model

        em = run_model(a.emotion_model, kept[["segment_id", "text"]], out / "cache" / a.emotion_model.split("/")[-1], a.batch, a.chunk)
        labels = [c for c in GO_EMOTIONS if c in em.columns]
        em[labels] = em[labels].round(4)
        em.to_parquet(out / "emotion_probs.parquet", index=False)
        nn = [c for c in labels if c != "neutral"]
        e = pd.DataFrame({"segment_id": em["segment_id"],
                          "emotion": em[labels].idxmax(axis=1), "emotion_score": em[labels].max(axis=1).round(4),
                          "emotion_nonneutral": em[nn].idxmax(axis=1), "emotion_nonneutral_score": em[nn].max(axis=1).round(4)})
        ek = pd.DataFrame({k: em[[x for x in v if x in em.columns]].max(axis=1) for k, v in EKMAN.items()})
        e["emotion_ekman"] = ek.idxmax(axis=1)
        kept = kept.merge(e, on="segment_id", how="left")

    cols = ["segment_id", "text", "emotion", "emotion_score", "emotion_nonneutral", "emotion_nonneutral_score",
            "emotion_ekman", "polarity", "polarity_label", "polarity_source", "polarity_model", "polarity_vader",
            "polarity_textblob", "subjectivity", "event", "event_link", "event_mention", "event_window", "window",
            "nearest_event", "days_from_nearest_event", "date", "day", "month", "year", "year_month",
            "subreddit", "doc_type", "doc_id", "post_id", "parent_id", "segment_index", "n_segments_in_doc",
            "n_words", "reddit_score", "author_hash", "relevance", "ai_terms", "keyword"]
    extra = [c for c in ["p_negative", "p_neutral", "p_positive"] if c in kept.columns]
    kept = kept[cols + extra]
    # write to a temp name, then rename, so a crash never leaves a half-written file
    kept.to_parquet(out / "dataset.parquet.tmp", index=False)
    (out / "dataset.parquet.tmp").replace(out / "dataset.parquet")
    kept.to_csv(out / "dataset.csv.tmp", index=False)
    (out / "dataset.csv.tmp").replace(out / "dataset.csv")
    pt = posts.rename(columns={"id": "post_id"}).copy()
    pt["date"] = pd.to_datetime(pd.to_numeric(pt["created_utc"], errors="coerce"), unit="s").dt.strftime("%Y-%m-%d")
    pt[pt["post_id"].isin(set(kept["post_id"]))].to_csv(out / "posts.csv", index=False)
    pd.DataFrame(log, columns=["step", "count"]).to_csv(out / "filter_log.csv", index=False)
    print("\n".join(f"{k}: {v}" for k, v in log[-4:]))
    print(f"wrote {out}/dataset.csv ({len(kept)} segments)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
