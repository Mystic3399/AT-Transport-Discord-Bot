# Owner 001: exact historical duplicate correction
The five exact cross-provider pairs in historical_tacho_correction_v1.py were
identified from original configured ETS2 logbook messages and authenticated
Trucky ledger evidence. Only the lower already-counted leg is removed from
effective calculations. The source vault, processed TrucksBook rows, original
credit decisions and earned achievements are retained.

The owner-approved batch is atomic and idempotent under the per-driver lock.
An existing batch rejects a second application. Any changing identity, distance,
time, route, classification, digest, pair, suppression, ledger or balance
aborts. The two lower Trucky rows are moved out of the active effective ledger
after their full original PostgreSQL JSON representation is archived. The
archive also stores all five original TrucksBook rows, all source evidence
versions, source hashes, prior totals, new totals and original pair IDs.

Current monthly/weekly/overall rankings and card job counts read only the
effective ledger and existing TB suppression decisions. The original delivery
dates do not change. Permanent achievements and Race totals are untouched.
Provider-specific future cards can read all original source observations from
pending_provider_job_history_v2 and exact archived Trucky credit rows from
historical_tacho_correction_archive_v1.original_legs; do not sum them into
canonical totals again.

Reversal requires a separate owner-approved transaction under the same lock:
confirm the archived batch and all current exact pairs/suppression decisions,
reinsert only the two exact archived Trucky rows from their stored full
PostgreSQL JSON via jsonb_populate_record, remove the five batch-specific
effective pair exclusions/decision markers, and restore the TB baseline and
Trucky total by the original additive deltas rather than overwriting later
legitimate credits. Recompute the whole-mile profile from restored canonical
totals; retain the original correction archive and append a reversal audit.
Never reverse merely by setting the displayed profile balance.
