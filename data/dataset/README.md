# AI emotion segment dataset and forecasts

Status (2026-12-07): scripts written and tested (lexicon steps on the 657-post sample,
collection and forecasting against fake/synthetic data). The full collection and the
transformer models have **not** been run yet; they need Rahul's Mac (the cloud
environment cannot reach Arctic Shift or Hugging Face).

This follows Yadira's task list from the 2026-12-04 meeting: dataset first, then forecasting.

| Yadira's step | Script | What it does |
|---|---|---|
| 1. Collect everything around AI from Reddit | `scripts/dataset/collect_reddit_ai.py` | Posts + comments matching "AI" / "artificial intelligence", 14 subreddits, every month 2015-01 to 2026-11 |
| 2. Segments of 1-2 sentences linked to posts | `scripts/dataset/build_segments.py` | Sentence split; short sentences joined to the next; `segment_id` = `<post or comment id>_s<nn>`, plus `post_id` |
| 3. Keep opinions using subjectivity scores | same | TextBlob subjectivity + AI-relevance rule; all scores kept so the cut can change |
| 4. Polarity with numeric scores | same | RoBERTa sentiment (P(pos) - P(neg)), plus VADER and TextBlob scores |
| 5. Fine-grained emotions | same | GoEmotions RoBERTa: 27 emotions + neutral, Ekman grouping, all probabilities kept |
| 6. Linked to an event or not | same | Event name in the text (`mention`) and/or date inside an event window (`window`) |
| 7. Dataset per segment | same | `dataset.csv` / `dataset.parquet` (columns below) |
| 8. Forecast 3, 6, 12 months | `scripts/dataset/forecast_sentiment.py` | Monthly series, 6 standard models, rolling-origin backtest, forecasts with intervals |

## How to run (on the Mac)

```
cd ~/thesis-data/Thesis && git pull
bash data/scripts/dataset/run_mac.sh test    # about 5 minutes; checks every step on 2 months of r/artificial
bash data/scripts/dataset/run_mac.sh full    # overnight; resumable (run it again after an interruption)
```

The script makes its own Python environment in `~/thesis-data/.venv-dataset`. Raw data goes
to `~/thesis-data/reddit_ai_monthly/`, the dataset to `~/thesis-data/ai_dataset/`, forecasts to
`~/thesis-data/ai_dataset/forecast/`. None of it is committed (the repo is public, and the
data contains Reddit text).

## Scope chosen (and why)

Collecting every AI post and comment is not realistic on a laptop: r/technology alone has
millions of comments since 2022. The chosen scope gives a continuous monthly series for
forecasting while staying around 0.2-0.4 million posts/comments (under 1 GB of CSV):

- **Subreddits (14):** technology, Futurology, artificial, singularity, MachineLearning,
  compsci, programming, cscareerquestions, baduk, Teachers, ChatGPT, LocalLLaMA, stocks,
  wallstreetbets (the planned subreddits for the three events).
- **Period:** every month from January 2015 to November 2026, not only the event windows,
  because forecasting needs an unbroken series.
- **Keywords:** posts: "AI" and "artificial intelligence" (Yadira, 2026-10-20), in title/text.
  Comments: "AI" only, because comment keyword searches are the slowest and most rate-limited;
  comments that say only "artificial intelligence" are therefore missed. The strict rule is applied after download: "AI" as a capitalised whole word,
  "A.I.", or "artificial intelligence".
- **Sampling cap:** per month and keyword, up to 100 posts and 100 comments, taken as a run
  of consecutive items starting at a random time in the month. Quiet subreddits are
  therefore complete; busy ones are a sample. When the archive times out on a busy
  subreddit, the window is shortened and `coverage.csv` notes it (`narrowed_to`).
  `coverage.csv` also records where the cap was hit. Caps are flags.
- **Run time:** about 6,000 searches. The first attempt (2 half-months, both keywords for
  comments) was rate-limited to about 11 months of r/technology per 50 minutes, about a
  week in total, so the defaults were cut to the above. Expect about a day; the 8 core
  subreddits run first, so a stopped run still covers the forecast series. The models then
  take roughly 1-3 hours on an Apple Silicon Mac.

Things to confirm with Yadira: whether this sampling is acceptable for "everything around AI",
whether r/wallstreetbets and r/stocks should stay, and the subjectivity cut-off.

## Dataset columns (`dataset.csv`, one row per kept segment)

| Column | Meaning |
|---|---|
| segment_id | `<fullname>_s<nn>`: t3_ = post, t1_ = comment, nn = position in that post/comment |
| text | the segment (1-2 sentences, cleaned) |
| emotion, emotion_score | top GoEmotions label (may be "neutral") and its probability |
| emotion_nonneutral, emotion_nonneutral_score | top label other than neutral |
| emotion_ekman | GoEmotions authors' mapping to Ekman's six + neutral |
| polarity | main polarity score, -1..1 (= polarity_model) |
| polarity_label | negative / neutral / positive (model's top class) |
| polarity_model, p_negative, p_neutral, p_positive | RoBERTa sentiment scores |
| polarity_vader, polarity_textblob | lexicon polarity scores, -1..1 |
| subjectivity | TextBlob subjectivity, 0 objective .. 1 subjective |
| event | AlphaGo / ChatGPT / DeepSeek (or e.g. ChatGPT+DeepSeek) / none |
| event_link | mention (name in text), window (date in an event window), both, none |
| event_mention, event_window, window | the parts behind `event`; window = before / immediate / long |
| nearest_event, days_from_nearest_event | closest event date and signed distance in days |
| date, day, month, year, year_month | UTC date of the post/comment |
| subreddit, doc_type, doc_id, post_id, parent_id | where the segment comes from; `post_id` links comments to their post (`posts.csv` has titles) |
| segment_index, n_segments_in_doc, n_words | position and size |
| reddit_score | Reddit score of the post/comment at archive time |
| author_hash | salted hash of the username (no usernames are stored in the dataset) |
| relevance, ai_terms, keyword | why the segment counts as about AI, and which search keyword found the item |

Other files: `emotion_probs.parquet` (all 28 emotion probabilities), `segments_all.parquet`
(every segment before filtering, with relevance and lexicon scores), `posts.csv`,
`filter_log.csv` (how many items each step kept).

## Method choices and limits (Claude's choices; Rahul and Yadira to review)

1. **Event windows** match the earlier plan: before = 3 months before the event date,
   immediate = first 3 months, long = months 12-15 after. Event dates: AlphaGo 2016-03-09,
   ChatGPT 2022-11-30, DeepSeek-R1 2025-01-20.
2. **Event mention** uses only the event names (AlphaGo or Lee Sedol, ChatGPT, DeepSeek).
   A 2025 comment that mentions ChatGPT counts as linked to ChatGPT; use `event_link` and
   `window` to narrow this.
3. **Relevance:** a segment is kept if it mentions AI (or an AI system such as LLM, GPT,
   AlphaGo) or sits right next to one that does, because follow-up sentences often say "it".
4. **Subjectivity** uses TextBlob, a word-list method. In the sample, 30% of segments score 0,
   including some clear opinions ("I'm worried AI will ..." scored 0.14) and headlines. The
   default cut is low (0.1) for that reason; a transformer subjectivity classifier would be
   more accurate and can be added if Yadira prefers. Hand-check a sample before relying on it.
5. **Polarity and emotion models** were trained on tweets (sentiment) and Reddit comments
   (GoEmotions). Neither was trained on AI discussion; a hand-labelled check of ~200 segments
   is recommended before the thesis reports results.
6. **Sampling:** busy subreddit-months are capped, so counts are not volumes. Use
   `data/scripts/ai_keyword_timeseries.py` for volume.
7. **Reddit is not the public.** As the proposal says, platform demographics bias the data.

## Forecasting method

- Monthly series = average over 8 "core" subreddits that exist for the whole period
  (technology, Futurology, artificial, singularity, MachineLearning, programming,
  cscareerquestions, compsci), each subreddit weighted equally; a pooled series over all
  subreddits is written next to it.
- Targets: mean polarity, share of negative segments, share of each Ekman emotion.
- Models: naive, seasonal naive, 12-month mean, drift, damped Holt (ETS), ARIMA (order by AIC).
- Evaluation: rolling origin over the last 36 months; MAE and RMSE at horizons 3, 6, 12;
  skill against the naive "no change" forecast.
- Forecasts: 12 months after the last complete month (November 2026), with 80% and 95%
  intervals from each model's backtest errors. `forecast_3_6_12.csv` lists the best model
  per target and horizon.
- Not done yet: testing whether pre-event discourse predicts post-event trajectories (the
  proposal's research question), and models with event dummies. Those come after the
  dataset is checked.
