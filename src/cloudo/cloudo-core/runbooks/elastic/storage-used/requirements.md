# Elastic index storage statistics (storage-used)

Terms in **bold** are defined in `GLOSSARY.md` (same folder).

## Goal

A Python runbook, run once a day (shortly after midnight UTC), that collects statistics about the Elasticsearch trace and log indexes of the **Namespace** of the environment it runs in, and stores them in the stats index of that namespace. Dashboards and alerts are built on that index.

## Configuration

Same conventions as `ilm-stuck.py`: the Elastic API key and base URL come from the Key Vault (`CLOUDO_ENVIRONMENT_SHORT`), and calls use `requests`.

Environment variables set by the Cloudo worker:

| Env var | Default | Meaning |
| --- | --- | --- |
| `CLOUDO_ENVIRONMENT` | required | `dev`, `uat` or `prod`; the script exits 2 if it is not set |
| `CLOUDO_ENVIRONMENT_SHORT` | `p` | Selects the Key Vault `pagopa-<short>-itn-cloudo-kv` |

Command line arguments (the schedule's `run_args`, for example `--window-days 14 --debug`). Invalid values make the script exit 2:

| Argument | Default | Meaning |
| --- | --- | --- |
| `--platform` | `pagopa` | Platform part of the **Namespace** (`<platform>.<env>`, for example `pagopa.dev`) |
| `--stream-prefixes` | `traces,logs` | Comma-separated data stream prefixes to analyze; each becomes the pattern `<prefix>-*-<namespace>`, listed with `expand_wildcards=all` because `.ds-*` backing indexes are hidden |
| `--window-days` | `7` | Minimum look-back window, a positive integer |
| `--data-stream` | `stats-cluster-<namespace>` (for example `stats-cluster-pagopa.dev`) | The **Stats data stream** to write to. Its index template (with `data_stream: {}`) must be created outside the script (Terraform or manual); the data stream itself is created by the first write |
| `--debug` | off | Print `[DEBUG]` lines (calls, window, per-index decisions) |

## Algorithm

1. Look up the newest recorded `recorded_at`. If the **Stats data stream** does not exist (first run), treat it as having no history: no newest record and no **Analyzed indexes**, and the window is the default `window days`. The first bulk write creates the data stream from its index template.
2. Compute the window: `max(window days, now − newest recorded recorded_at)`. Log a warning if the gap is larger than the window days.
3. List candidates with `GET _cat/indices/<patterns>?format=json&expand_wildcards=all&bytes=b&h=index,docsCount,creation.date,dataset.size&s=creation.date:desc`, keeping only indexes whose `creation.date` falls in the window. `dataset.size` is the primary size. An index created before the window that becomes a **Settled index** only later is intentionally never recorded, unless ILM replaces it with a copy (`shrink-<hash>-`, `partial-`, `restored-`): a copy's `creation.date` is the time it was made, so it enters the window again. A warm shrink therefore always brings the index back into the window, but with only a forcemerge (no shrink) in warm the index keeps its original `creation.date`: `--window-days` must be longer than the largest warm `min_age` plus the time the warm actions take, or such indexes are never recorded.
4. If any candidate is left, read the names of the already **Analyzed indexes** from the **Stats data stream**: the records with `day` greater than or equal to the oldest **Index day** among the candidates, read with a `composite` aggregation on `index.keyword`, 1,000 names per page, following `after_key` until a page is empty. `index` is a `text` field, so aggregating on it directly is rejected by Elasticsearch. The lookup goes by `day`, not `recorded_at`, because a copy can appear long after its **Original backing index** was recorded. Drop every candidate whose **Original backing index** is the **Original backing index** of an **Analyzed index**. No local state is kept.
5. For the remaining names, call `GET <names>/_ilm/explain` (50 names per call). A **Settled index** is one whose ILM `phase` is `warm` with `action` `complete`. A `hot` index (including the **Write index** and `hot` with `action` `complete`) or a `warm` index with an action still running (`shrink`, `forcemerge`, …) is skipped and retried on the next run. Indexes in a later phase (`cold`, `frozen`, `delete`), in `new`, or not managed by ILM (no `phase`) are never recorded; if any in-window index is in `cold`, `frozen` or `delete`, a `[WARN]` reports how many **Original backing indexes** passed the warm phase without being recorded. Of several **Settled indexes** with the same **Original backing index**, only the one with the fewest copy prefixes is kept.
6. Bulk-index one **Index statistics record** per **Settled index**, with the bulk `create` action (data streams are append-only) and `_id` = index name. Afterwards check that `GET _data_stream/<name>` succeeds: if not, the index template is missing and a plain index was created, so exit 1.
7. Exit 1 on any failed call or bulk item error. Unwritten indexes are retried on the next run through step 4, as long as they are still inside the window.

## Index statistics record

| Field | Value |
| --- | --- |
| `index` | Index name (also the `_id`) |
| `dataset` | Data stream the index belongs to, taken from its **Original backing index** |
| `name` | **Clean name**: `traces`, or `<service>` from `logs-<service>-<namespace>` |
| `day` | **Index day**: the `yyyy.mm.dd` date in the **Original backing index** name; UTC date of `creation.date` if the name has no date |
| `size_bytes` | Primary size in bytes (integer) |
| `docs` | Document count |
| `@timestamp` | Midnight UTC of `day` (the creation time of the original is lost in a copy's name); `creation.date` if the name has no date |
| `recorded_at` | Time of the run; its newest value drives the look-back window |

## Notes

- Only indexes whose name ends with `-<namespace>` (before the rollover suffix) are analyzed, so each environment only sees and stores its own indexes.
- Records written before this shape (run-time `@timestamp`, no `name`) live in the old `index-storage-stats*` indexes and are ignored; delete them by hand.
- Records cannot be overwritten, so in the rare case the already-analyzed lookup misses an index it can be recorded twice.
- Elasticsearch names backing indexes `.ds-<data stream>-<yyyy.mm.dd>-<generation>`, where the date is the UTC creation day of the backing index. Several indexes can share the same day. When ILM moves an index to the frozen tier, it clones it (`fm-clone-…`), takes a snapshot and mounts it as `partial-…`. The mounted index's `creation.date` is the clone time, so the name is the only place where the original creation day is kept. In the same way, a shrink (in `hot` or `warm`) creates `shrink-<hash>-<original>` and deletes the original. Stripping the `shrink-<hash>-`, `partial-` and `restored-` prefixes gives the **Original backing index**, from which `dataset`, `name` and `day` are taken.
- Only warm indexes with every warm action complete are recorded, so sizes are taken after any shrink or forcemerge and do not depend on when the run happens. Indexes of policies without a `warm` phase (for example `hot` to `frozen` at `0ms`) are never recorded. The `warm`/`complete` state lasts until the next phase's `min_age`: if that is shorter than a day, or runs are missed for longer, the index reaches `cold`/`frozen` first and is never recorded (reported by the `[WARN]` of step 5).
- Records written before this rule may have been taken in `hot`/`complete`, before a shrink or forcemerge. They block their warm copy from being recorded (step 4). To record those indexes again, delete the recent records from the backing indexes of the **Stats data stream** by hand, for example `POST .ds-stats-cluster-<namespace>-*/_delete_by_query` with `{"query": {"range": {"day": {"gte": "<yyyy-mm-dd>"}}}}`, choosing a day still inside the window.
- The **Daily total** is a `sum` of `size_bytes` and `docs` grouped by `day` at query time, and is never stored.
- The **Stats data stream** has no retention: records are kept indefinitely. Its template should map `@timestamp` and `recorded_at` as `date`, `size_bytes` and `docs` as `long`, `index` as `text` with a `keyword` sub-field (queried as `index.keyword`), and `dataset`, `name` and `day` as `keyword` (or `date` for `day`).
- Out of scope: dashboards, alerts, and the index template/mapping.
