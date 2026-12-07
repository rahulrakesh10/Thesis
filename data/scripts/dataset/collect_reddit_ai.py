"""Collect Reddit posts and comments about AI, month by month, from Arctic Shift.

Step 1 of the segment dataset (Yadira's task list, 2026-12-04: "collect everything
around AI from Reddit"). Run it on a machine that can reach
arctic-shift.photon-reddit.com (Rahul's Mac; the cloud environment blocks it).
Standard library only.

Scope (defaults; every one is a flag)
- Subreddits: the 14 planned subreddits (see SUBREDDITS below).
- Period: 2015-01-01 to 2026-12-01, every month, so the forecasting step has a
  continuous monthly series (not only the three event windows).
- Keywords: "AI" and "artificial intelligence" (Yadira, 2026-10-20). Arctic Shift
  search is not case-sensitive, so build_segments.py re-applies the strict rule
  (whole-word, case-sensitive "AI", or "artificial intelligence", or "A.I.").
- Posts are searched in title + selftext (`query`), comments in `body`.

Sampling (to keep the corpus laptop-sized)
Collecting every matching item is not realistic (r/technology alone has millions of
comments after 2022). Each month is cut into --slices equal slices. In each slice,
for each keyword, the script asks for up to --posts-per-slice posts and
--comments-per-slice comments, oldest first, starting at a random (seeded) time
inside the slice; if that returns fewer than the cap it also fetches from the slice
start up to that random time. So:
  - quiet subreddits: every matching item in the slice is collected (complete);
  - busy subreddits: a capped run of consecutive items from a random point in time.
coverage.csv records, per subreddit x month x slice x kind x keyword, how many items
came back and whether the cap was hit, so the dataset can say where it is a sample.

Linking comments to posts
After the search, the parent post of every collected comment is looked up
(/api/posts/ids, 500 ids per call) and written to parent_posts.csv, so each comment
can be linked to its original post title and date.

Outputs (in --out, default ./reddit_ai/)
  posts.csv         id, subreddit, created_utc, author, title, selftext, score,
                    num_comments, permalink, keyword
  comments.csv      id, link_id, parent_id, subreddit, created_utc, author, body,
                    score, keyword
  parent_posts.csv  id, subreddit, created_utc, title, score, num_comments, permalink
  coverage.csv      subreddit, month, slice, kind, keyword, after, before, returned, hit_cap
  errors.csv        subreddit, month, slice, kind, keyword, error   (missing is NOT zero)

Resumable: a subreddit x month x slice x kind x keyword already in coverage.csv is
skipped, so the script can be stopped (Ctrl-C) and started again. Rerun with
--retry-errors to try only the rows in errors.csv again.

Rough size with the defaults: up to 14 subs x 143 months x 2 slices x 2 keywords x
(50 posts + 100 comments) items; in practice ~300-500k items, ~1-2 GB of CSV, and
16k API calls (about 6-10 hours; leave it running overnight).

Example:
  python3 collect_reddit_ai.py --out ~/thesis-data/reddit_ai
  python3 collect_reddit_ai.py --out ~/thesis-data/reddit_ai --subreddits artificial --start 2016-01 --end 2016-04   # quick test
"""
import argparse, calendar, csv, datetime as dt, json, os, pathlib, random, sys, time
import urllib.error, urllib.parse, urllib.request

csv.field_size_limit(min(sys.maxsize, 2**31 - 1))

API = os.environ.get("ARCTIC_SHIFT_API", "https://arctic-shift.photon-reddit.com/api")
UA = "uwo-thesis-ai-dataset/0.1"
SUBREDDITS = ["technology", "Futurology", "artificial", "singularity", "MachineLearning",
              "compsci", "programming", "cscareerquestions", "baduk", "Teachers",
              "ChatGPT", "LocalLLaMA", "stocks", "wallstreetbets"]
KEYWORDS = ["AI", "artificial intelligence"]

# Arctic Shift rejects `permalink` as a field (HTTP 400); it is rebuilt from subreddit + id.
POST_FIELDS = ["id", "subreddit", "created_utc", "author", "title", "selftext", "score", "num_comments"]
COMMENT_FIELDS = ["id", "link_id", "parent_id", "subreddit", "created_utc", "author", "body", "score"]
PARENT_FIELDS = ["id", "subreddit", "created_utc", "title", "score", "num_comments"]


def permalink(d):
    return f"https://www.reddit.com/r/{d.get('subreddit', '')}/comments/{d.get('id', '')}/"
COV_HEAD = ["subreddit", "month", "slice", "kind", "keyword", "after", "before", "returned", "hit_cap"]
ERR_HEAD = ["subreddit", "month", "slice", "kind", "keyword", "error"]


def get(path, params, tries=5, pause=1.0):
    url = f"{API}/{path}?{urllib.parse.urlencode(params)}"
    err = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = json.load(r)
            if isinstance(data, dict) and data.get("error"):
                err = str(data["error"])[:200]
            else:
                time.sleep(pause)
                return data, None
        except urllib.error.HTTPError as e:
            err = f"HTTP {e.code}: {e.read()[:200].decode('utf-8', 'replace')}"
            if e.code == 429:
                wait = int(e.headers.get("X-RateLimit-Reset", "60") or 60)
                print(f"  rate limited, waiting {wait}s", flush=True)
                time.sleep(min(wait, 600) + 1)
                continue
        except KeyboardInterrupt:
            raise
        except Exception as e:  # timeouts, resets
            err = repr(e)[:200]
        time.sleep(2 ** i)
    return None, err


class Appender:
    def __init__(self, path, header):
        new = not path.exists() or path.stat().st_size == 0
        self.fh = open(path, "a", newline="", encoding="utf-8")
        self.w = csv.writer(self.fh)
        if new:
            self.w.writerow(header)

    def rows(self, rows):
        self.w.writerows(rows)
        self.fh.flush()

    def close(self):
        self.fh.close()


def read_csv(path):
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def months(start, end):
    y, m = map(int, start.split("-"))
    ey, em = map(int, end.split("-"))
    while (y, m) < (ey, em):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def slices(y, m, n):
    t0 = calendar.timegm((y, m, 1, 0, 0, 0))
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    t1 = calendar.timegm((ny, nm, 1, 0, 0, 0))
    step = (t1 - t0) // n
    return [(t0 + i * step, t1 if i == n - 1 else t0 + (i + 1) * step) for i in range(n)]


def search(kind, sub, kw, after, before, limit, pause):
    """Up to `limit` items in [after, before), oldest first. Returns (items, error)."""
    if kind == "posts":
        params = {"subreddit": sub, "query": kw, "fields": ",".join(POST_FIELDS)}
    else:
        params = {"subreddit": sub, "body": kw, "fields": ",".join(COMMENT_FIELDS)}
    params.update({"after": after, "before": before, "limit": min(limit, 100), "sort": "asc"})
    items = []
    while len(items) < limit:
        data, err = get(f"{kind}/search", params, pause=pause)
        if err:
            return items, err
        batch = data.get("data") or []
        items += batch
        if len(batch) < params["limit"]:
            break
        last = batch[-1].get("created_utc")
        if last is None or int(last) >= before:
            break
        params["after"] = int(last)  # exclusive; ties at the same second may be missed (rare)
        params["limit"] = min(100, limit - len(items))
    return items[:limit], None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="reddit_ai")
    ap.add_argument("--subreddits", nargs="+", default=SUBREDDITS)
    ap.add_argument("--keywords", nargs="+", default=KEYWORDS)
    ap.add_argument("--start", default="2015-01", help="first month, YYYY-MM")
    ap.add_argument("--end", default="2026-12", help="month after the last one, YYYY-MM (exclusive)")
    ap.add_argument("--slices", type=int, default=2, help="slices per month")
    ap.add_argument("--posts-per-slice", type=int, default=50)
    ap.add_argument("--comments-per-slice", type=int, default=100)
    ap.add_argument("--no-comments", action="store_true")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--pause", type=float, default=1.0, help="seconds between requests")
    ap.add_argument("--retry-errors", action="store_true", help="only retry rows listed in errors.csv")
    ap.add_argument("--skip-parents", action="store_true", help="do not look up parent posts of comments")
    a = ap.parse_args()

    out = pathlib.Path(a.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    done = {(r["subreddit"], r["month"], r["slice"], r["kind"], r["keyword"]) for r in read_csv(out / "coverage.csv")}
    retry = None
    if a.retry_errors:
        retry = {(r["subreddit"], r["month"], r["slice"], r["kind"], r["keyword"])
                 for r in read_csv(out / "errors.csv")} - done
        print(f"retrying {len(retry)} failed requests")
    seen = {"posts": {r["id"] for r in read_csv(out / "posts.csv")},
            "comments": {r["id"] for r in read_csv(out / "comments.csv")}}
    w = {"posts": Appender(out / "posts.csv", POST_FIELDS + ["permalink", "keyword"]),
         "comments": Appender(out / "comments.csv", COMMENT_FIELDS + ["keyword"])}
    cov = Appender(out / "coverage.csv", COV_HEAD)
    errs = Appender(out / "errors.csv", ERR_HEAD)
    kinds = ["posts"] + ([] if a.no_comments else ["comments"])
    cap = {"posts": a.posts_per_slice, "comments": a.comments_per_slice}
    rng = random.Random(a.seed)
    t_start, calls = time.time(), 0
    try:
        for sub in a.subreddits:
            for y, m in months(a.start, a.end):
                month = f"{y}-{m:02d}"
                for si, (s0, s1) in enumerate(slices(y, m, a.slices)):
                    for kind in kinds:
                        for kw in a.keywords:
                            # draw every time (even when skipping) so random starts stay the same on resume
                            pivot = rng.randrange(s0, s1)
                            key = (sub, month, str(si), kind, kw)
                            if key in done or (retry is not None and key not in retry):
                                continue
                            items, err = search(kind, sub, kw, pivot, s1, cap[kind], a.pause)
                            if not err and len(items) < cap[kind] and pivot > s0:
                                more, err = search(kind, sub, kw, s0, pivot, cap[kind] - len(items), a.pause)
                                items = more + items
                            calls += 1
                            if err:
                                errs.rows([[sub, month, si, kind, kw, err]])
                                continue
                            new = [it for it in items if it.get("id") not in seen[kind]]
                            seen[kind].update(it.get("id") for it in new)
                            fields = POST_FIELDS if kind == "posts" else COMMENT_FIELDS
                            extra = (lambda it: [permalink(it), kw]) if kind == "posts" else (lambda it: [kw])
                            w[kind].rows([[it.get(f, "") for f in fields] + extra(it) for it in new])
                            cov.rows([[sub, month, si, kind, kw, s0, s1, len(items), int(len(items) >= cap[kind])]])
            print(f"{sub}: done ({len(seen['posts'])} posts, {len(seen['comments'])} comments so far, "
                  f"{calls} searches, {(time.time() - t_start) / 60:.0f} min)", flush=True)
    except KeyboardInterrupt:
        print("stopped; run again to resume")
        return 1
    finally:
        for x in list(w.values()) + [cov, errs]:
            x.close()

    if a.no_comments or a.skip_parents:
        return 0
    # parent posts of collected comments
    have = {r["id"] for r in read_csv(out / "parent_posts.csv")} | seen["posts"]
    need = sorted({(r["link_id"] or "").removeprefix("t3_") for r in read_csv(out / "comments.csv")} - have - {""})
    print(f"looking up {len(need)} parent posts")
    pp = Appender(out / "parent_posts.csv", PARENT_FIELDS + ["permalink"])
    perr = Appender(out / "errors.csv", ERR_HEAD)
    for i in range(0, len(need), 500):
        chunk = need[i:i + 500]
        data, err = get("posts/ids", {"ids": ",".join(chunk), "fields": ",".join(PARENT_FIELDS)}, pause=a.pause)
        if err:
            perr.rows([["", "", "", "parent_posts", f"ids {chunk[0]}..{chunk[-1]}", err]])
            continue
        pp.rows([[d.get(f, "") for f in PARENT_FIELDS] + [permalink(d)] for d in data.get("data") or []])
    pp.close(); perr.close()
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
