# Elastic index storage statistics (storage-used)

Terms in **bold** are defined in the root `GLOSSARY.md`. The rationale is in `docs/adr/0001-stateless-index-storage-stats.md`.

## Goal

A Python runbook, run once a day (shortly after midnight UTC), that collects statistics about the Elasticsearch trace and log indexes and stores them in a stats index. Dashboards and alerts are built on that index.

## Configuration

Same conventions as `ilm-stuck.py`: the Elastic API key and base URL come from the Key Vault (`CLOUDO_ENVIRONMENT_SHORT`), and calls use `requests`.

| Env var | Default | Meaning |
| --- | --- | --- |
| `STORAGE_USED_INDEX_PATTERNS` | `traces-*,logs-*` | Data streams to analyze; use `expand_wildcards=all` because `.ds-*` backing indexes are hidden |
| `STORAGE_USED_WINDOW_DAYS` | `7` | Minimum look-back window |
| `STORAGE_USED_DEBUG` | off | Set to `true` to print `[DEBUG]` lines (calls, window, per-index decisions) |
| `STORAGE_USED_DESTINATION_INDEX` | `index-storage-stats` | Regular index with an explicit mapping, created outside the script (Terraform or manual); on the first run it may not exist yet (see below) |

## Algorithm

1. Look up the newest recorded `@timestamp`. If the destination index does not exist (first run), treat it as having no history: no newest record and no **Analyzed indexes**, and the window is the default `window days`. The bulk write then creates the index with dynamic mapping, so create it beforehand with an explicit mapping if you need one.
2. Compute the window: `max(window days, now − newest recorded @timestamp)`. Log a warning if the gap is larger than the window days.
3. Read the names of the already **Analyzed indexes** from the destination index for that window. No local state is kept.
4. List candidates with `GET _cat/indices/<patterns>?format=json&expand_wildcards=all&bytes=b&h=index,docsCount,creation.date,dataset.size&s=creation.date:desc`, keeping only the window and dropping **Analyzed indexes**. `dataset.size` is the primary size.
5. For the remaining names, make one `GET <names>/_ilm/explain` call. A **Rolled-over index** is one whose `phase` is not `hot`. The **Write index** is never recorded.
6. Bulk-index one **Index statistics record** per **Rolled-over index**, using `_id` = index name.
7. Exit 1 on any failed call or bulk item error. Unwritten indexes are retried on the next run through step 3.

## Index statistics record

| Field | Value |
| --- | --- |
| `index` | Index name (also the `_id`) |
| `dataset` | Data stream the index belongs to |
| `day` | **Index day**: UTC date (no time) of `creation.date` |
| `size_bytes` | Primary size in bytes (integer) |
| `docs` | Document count |
| `@timestamp` | Time of the run |

## Notes

- The date in the index name is not reliable: a rollover can happen at any time of day, and several indexes can exist for the same day.
- The **Daily total** is a `sum` of `size_bytes` and `docs` grouped by `day` at query time, and is never stored.
- The stats index has no retention: records are kept indefinitely.
- Out of scope: dashboards, alerts, and the index template/mapping.
