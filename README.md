# daily_learning

A personal **aggregator of AI/ML aggregators**. It pulls newsletters, arXiv, Hugging Face Daily
Papers and lab blogs into one searchable feed. Duplicates collapse into a single item, and the
number of *independent sources* mentioning something becomes the main signal of importance.

The full roadmap is in the plan (phases 1–7). **Phase 1 (current)** delivers:

- Source adapters: generic RSS/Atom (newsletters + blogs), arXiv daily listings, HF Daily Papers
- Canonical IDs, so one paper is one item whether it was linked as `arxiv.org/pdf/…v2`,
  `huggingface.co/papers/…`, `alphaxiv.org/abs/…` or cited as `arXiv:2610.31678`. The same
  applies to GitHub repos, HF models/datasets/spaces, tweets and DOIs.
- Newsletter link extraction: every outbound link becomes a *mention* that keeps the blurb the
  newsletter wrote about it
- Paper → code links, from HF's `githubRepo` field and GitHub URLs in arXiv abstracts
- A web UI with a feed, full-text search, filters (kind, source, window, minimum sources, has-code),
  item pages showing what every source said, and a **Sources** page that shows each source's
  unique share (what you'd lose by unsubscribing)

## Quick start

```bash
cp .env.example .env               # defaults work as-is
docker compose up -d db            # Postgres 16 + pgvector on localhost:5433
uv sync
uv run dl db-upgrade               # create tables
uv run dl ingest                   # fetch all sources (~20s)
uv run dl serve                    # http://127.0.0.1:8000
```

To run everything in containers (web app plus an hourly ingest worker):

```bash
docker compose --profile app up -d --build
```

## Commands

| Command | What it does |
|---|---|
| `dl ingest [-s KEY ...]` | Fetch sources, store new/changed documents, extract items + mentions |
| `dl process [-s KEY] [--reprocess]` | Re-run extraction on stored documents without refetching (use after improving an adapter) |
| `dl stats` | Item counts by kind, docs/mentions per source |
| `dl serve [--reload]` | Web UI |
| `dl worker --interval-minutes 60` | Ingest on a loop |
| `dl db-upgrade` | Apply migrations |

## Adding a source

Most newsletters and blogs only need an entry in [config/sources.yaml](config/sources.yaml):

```yaml
  - key: my-newsletter          # stable slug
    name: My Newsletter
    adapter: rss
    kind: newsletter            # newsletter | blog | papers | discussion | social
    trust: 0.6                  # 0..1, weight of its mentions in ranking (Phase 3)
    options:
      url: https://example.substack.com/feed
      self_item: false          # true if posts are essays worth listing themselves
```

Substack feeds are at `<publication>/feed`. A new *kind* of source (IMAP inbox, Hacker News,
Bluesky, X) is one subclass of `SourceAdapter` in [src/dl/adapters/](src/dl/adapters/) with
`fetch()` (network) and `extract()` (pure), registered with `@register("name")`.

## How it fits together

```
sources.yaml ─► adapter.fetch() ─► raw_documents ─► adapter.extract() ─► ItemCandidates
                (network)          (dedup by         (pure, re-runnable)      │
                                    content hash)                            ▼
                                                    items (by canonical_id) + mentions + item_links
                                                                             │
                                                                       web UI / queries
```

- **items**: one row per canonical thing (`arxiv:…`, `github:owner/repo`, `tweet:…`, `url:…`)
- **mentions**: "source X referenced item Y on date D, saying …"
- **item_links**: paper → code (more relations later)
- **stories, enrichments, summaries, feedback, watchlists, llm_runs**: tables are created now and
  get used from Phase 2 onward

## Tests

```bash
uv run pytest            # DB tests use a throwaway dl_test database; skipped if Postgres is down
uv run ruff check .
```

## Known gaps (and the phase that closes them)

- **Newsletters without RSS** (The Batch, AlphaSignal, TLDR AI's full issues): IMAP inbox adapter, Phase 2
- **Tracking-link redirects** in newsletters aren't resolved yet, so some links don't dedupe: Phase 2
- **No story clustering yet**: a paper, its repo and the blog post about it are linked but shown separately; Phase 2
- **Ranking** is simple (distinct sources → HF upvotes → recency). The weighted score with "why ranked" comes in Phase 3
- **Tweets** show the author handle plus the newsletter's description; tweet text (via oEmbed) comes in Phase 2
- **AINews** now publishes inside the Latent Space feed (configured that way); its standalone feed stopped updating in Sept 2026
