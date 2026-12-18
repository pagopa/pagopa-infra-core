# Elastic Index Storage Statistics

Daily statistics on the size and document count of Elasticsearch trace and log indexes, kept so dashboards and alerts can track storage growth.

## Language

**Settled index**:
An ILM-managed index in the warm phase with all its warm actions complete, so its size and document count no longer change. Indexes still in the hot phase, in the warm phase with actions pending, or in later phases are not Settled indexes. It is not closed in Elasticsearch terms.
_Avoid_: Rolled-over index, closed index, old index

**Write index**:
The index currently receiving new data for a data stream; it is not yet a **Settled index**.
_Avoid_: Hot index, current index

**Original backing index**:
The backing index a data stream first created (`.ds-<data stream>-<yyyy.mm.dd>-<generation>`), before ILM replaced it with shrunk (`shrink-<hash>-`), mounted (`partial-`) or restored (`restored-`) copies. All copies share the same **Original backing index**, and at most one **Index statistics record** is kept for it.
_Avoid_: Source index, base index

**Analyzed index**:
A **Settled index** whose **Original backing index** already has a recorded **Index statistics record**, so neither it nor any other copy of it is recorded again.
_Avoid_: Processed index

**Index statistics record**:
The recorded statistics of one **Settled index**: name, **Clean name**, primary size, document count and creation timestamp.
_Avoid_: Metric, snapshot

**Index day**:
The calendar date (year, month, day, no time, UTC) on which the original backing index was created, taken from the `yyyy.mm.dd` in the backing index name. It is not the `creation.date` of a mounted (`partial-`) index, which is the time the index was cloned and mounted.
_Avoid_: Index date

**Daily total**:
The sum of the **Index statistics records** of all **Settled indexes** that share the same **Index day**.
_Avoid_: Daily size

**Namespace**:
The `<platform>.<env>` suffix of an index name, such as `pagopa.dev`, `pagopa.uat` or `pagopa.prod`. Each environment only analyzes and stores its own namespace.
_Avoid_: Environment suffix

**Clean name**:
The short name of an index: `traces` for trace indexes, or the service for log indexes, without prefixes, **Namespace** and rollover suffix.
_Avoid_: Short name, dataset

**Stats data stream**:
The Elasticsearch data stream, one per **Namespace** and named `stats-cluster-<namespace>`, that holds the **Index statistics records**.
_Avoid_: Stats index, destination index
