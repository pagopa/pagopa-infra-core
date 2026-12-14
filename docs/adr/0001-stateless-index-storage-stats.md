# Stateless index storage statistics, one record per rolled-over index

The storage-used runbook records one document per **Rolled-over index** (`_id` = index name) in a regular Elasticsearch index. That same index is the only state: each run skips indexes already recorded there, so Elasticsearch is queried only for new ones. The **Daily total** is a dashboard aggregation by **Index day**, not a stored value.

## Considered Options

- **One stored document per day with a summed size**: rejected, because several indexes can roll over on the same day and a rerun would have to know the earlier ones to recompute the sum.
- **Data stream destination**: rejected, because data streams are append-only and reruns could not overwrite by `_id`.
- **Local or external run state** (file, blob, key vault): rejected, because the stats index already says what has been analyzed and the runbook stays stateless.
- **Record the write index too**: rejected, because its size is provisional and would mix with final values.

## Consequences

- Missed runs self-heal: the candidate window is `max(7 days, now − last recorded run)`.
- The stats index must be created outside the script, with an explicit mapping, and is kept indefinitely.
- The **Index day** is the UTC date of `creation.date`, because the date in the index name is unreliable.
