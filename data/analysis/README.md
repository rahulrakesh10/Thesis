# Longitudinal analysis (first full run, 2026-12-01)

Plan (Rahul, Dec 2026): how the discourse changes over time; how many people talk about AI
(increase / decrease); keywords; emotions (actual emotions, not positive / negative); topics;
words that go together for each event; entities; semantics; how each subreddit reacts to AI.

Scripts: `data/scripts/analysis/` (Python 3.10+). Each writes plain CSV tables here, one
folder per question. The tables describe the corpus; reading what they mean for the thesis
is Rahul's work.

## Data used in this run

| Source | What | Size |
|---|---|---|
| Hacker News | every story and comment matching the "AI" rule in all 9 event windows (`data/hn/`, from `collect_hn.py`, run on the Mac 2026-11-05; false hits with empty `match` dropped) | 249,000 items with text (260,000 incl. empty) |
| Reddit, counts | posts per subreddit and window, all posts and posts with "AI" in the title (`data/volume_table.csv`) | 13 subreddits |
| Reddit, text | the sample only: r/technology and r/singularity, posts, max 5 per time slice (`sample_<Event>.csv`) | 657 posts |

The full Reddit text corpus (posts and comments in all planned subreddits) has not been
downloaded yet; Arctic Shift has to be queried from the Mac. Until then, text-based Reddit
results rest on 657 posts and are a first look only. Hacker News carries the text analyses.

HN windows are 3 months (event date to +3 months, and the matching 3 months before and a
year later); see `data/hn/counts.csv` for exact dates.

## How to run

```
pip install pandas scikit-learn gensim nrclex spacy
python -m spacy download en_core_web_sm
cd data/scripts/analysis
python3 a1_volume.py --reddit <folder with sample_*.csv>
python3 a2_keywords.py --reddit <...>     # and so on for a3 ... a8
```

`--hn` defaults to `data/hn/`, `--out` to `data/analysis/`. Run time on 4 cores: about 1 minute
each, except entities (about 25 minutes) and semantics (about 10 minutes).

## What each script does

| Script | Question | Method | Main tables |
|---|---|---|---|
| `a1_volume.py` | How many people talk about AI, up or down | counts of items and distinct authors per window and per week; Reddit "AI"-in-title share per subreddit | `volume/` |
| `a2_keywords.py` | Keywords | top terms; distinctive terms per window vs the event's other windows (weighted log-odds, informative Dirichlet prior; Monroe et al. 2008) | `keywords/` |
| `a3_emotions.py` | Emotions | NRC Emotion Lexicon, Plutchik's 8 emotions (Mohammad & Turney 2013), negation skip, domain words excluded | `emotions/` |
| `a3b_emotions_model.py` | Emotions, cross-check | transformer classifiers (Ekman 6 + neutral; GoEmotions 27 + neutral). **Not run yet**: needs huggingface.co, which the cloud blocks | `emotions_model/` |
| `a4_topics.py` | Topics | NMF on TF-IDF, 12 topics per event fitted on all three windows, so topic shares compare across windows | `topics/` |
| `a5_cooccurrence.py` | Words that go together | document co-occurrence lift / PMI with the event name; adjacent collocations with "ai" and the event name | `cooccurrence/` |
| `a6_entities.py` | Entities | spaCy `en_core_web_sm` NER on up to 12,000 random documents per window | `entities/` |
| `a7_semantics.py` | Semantics | word2vec per window (3 seeds averaged); nearest neighbours of "ai" and other words; neighbour overlap between windows (Hamilton et al. 2016) | `semantics/` |
| `a8_communities.py` | Each subreddit's reaction | "AI"-in-title share per subreddit and its change; distinctive vocabulary of r/technology, r/singularity and HN | `communities/` |

## Known limits (read before using a number)

- Keyword-filtered corpus: every item mentions AI by construction, so "volume" is AI talk,
  not all activity. HN's overall activity also changes between 2016 and 2026; the HN counts
  are not yet divided by total HN activity. The Reddit share columns are.
- Lexicon emotions measure emotional vocabulary, not what a writer felt; they miss sarcasm
  and context, and big windows average out to similar profiles. Use the changes between
  windows and the top-words table, and cross-check with `a3b` before relying on them.
- HN includes monthly "Who is hiring" threads; they form their own topic (job ads) in every
  event and add words like "engineer", "remote", "python" to keyword lists.
- Topics are numbered, not named. Labels need a human reading of the top terms and examples.
- `en_core_web_sm` mislabels new product names (e.g. "ChatGPT", "DeepSeek" as ORG, PRODUCT
  or PERSON). The label column shows its choice.
- Word2vec on the AlphaGo windows (about 4,000 documents each) gives noisy neighbours.
