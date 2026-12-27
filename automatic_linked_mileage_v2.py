"""Per-job reconciliation within the existing per-driver credit transaction."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json

from unified_job_matching_v2 import is_candidate_duplicate, _normalized_metadata

SCHEMA = """
CREATE TABLE IF NOT EXISTS automatic_linked_journey_pairs_v2 (
 trucky_job_id TEXT PRIMARY KEY,
 trucksbook_job_id TEXT NOT NULL UNIQUE,
 discord_user_id BIGINT NOT NULL,
 winner TEXT NOT NULL CHECK(winner IN ('trucky','trucksbook')),
 trucky_miles NUMERIC(24,10) NOT NULL CHECK(trucky_miles>0),
 trucksbook_miles NUMERIC(24,10) NOT NULL CHECK(trucksbook_miles>0),
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 progression_delivered_at TIMESTAMPTZ
);
ALTER TABLE automatic_linked_journey_pairs_v2
 ADD COLUMN IF NOT EXISTS progression_delivered_at TIMESTAMPTZ;
"""


def trucksbook_comparison(job_id, user, evidence, miles, *, allow_missing_cargo=False):
    value = json.loads(evidence) if isinstance(evidence, str) else evidence
    if not isinstance(value, dict):
        raise ValueError("Invalid stored delivery")
    from world_of_trucks_policy_v2 import classify_event_mileage, exceeds_mileage_speed_limit
    if (classify_event_mileage("trucksbook", value.get("stats_type")) is None
            or exceeds_mileage_speed_limit(value.get("max_speed"), value.get("max_speed_unit"))):
        raise ValueError("Ineligible TrucksBook delivery")
    if Decimal(str(value.get("distance"))) != Decimal(str(miles)):
        raise ValueError("Stored source mileage differs from the credit")
    if value.get("unit") != "mi":
        raise ValueError("Explicit miles required")
    record = dict(provider="trucksbook", provider_job_id=job_id, discord_user_id=user,
                  mileage_type="real", miles=Decimal(str(miles)), metadata=value,
                  delivered_at=datetime.fromisoformat(value["source_message_at"]))
    if allow_missing_cargo and not value.get("cargo"):
        # Validate the route without inventing cargo in the retained evidence.
        _normalized_metadata(dict(value, cargo="missing cargo"))
    else:
        _normalized_metadata(value)
    if record["delivered_at"].tzinfo is None or record["miles"] <= 0:
        raise ValueError("Invalid delivery")
    return record


def matches(first, second):
    return is_candidate_duplicate(first, second, max_miles_delta=None)


def same_route_window(first, second):
    first_route = _normalized_metadata(first["metadata"])
    second_route = _normalized_metadata(second["metadata"])
    return (all(first_route[key] == second_route[key] for key in ("game", "origin", "destination"))
            and abs(first["delivered_at"]-second["delivered_at"]) <= timedelta(minutes=30))


async def mark_suppressed(conn, provider, job_id, user, reason):
    digest = hashlib.sha256(f"{provider}:{job_id}:{user}:{reason}".encode()).hexdigest()
    await conn.execute("""
        INSERT INTO unified_v2_production_mileage_decisions
            (provider,provider_job_id,discord_user_id,decision,reason_code,evidence_sha256)
        SELECT $1,$2,$3,'duplicate_provider_job',$4,$5 WHERE NOT EXISTS (
            SELECT 1 FROM unified_v2_production_mileage_decisions
            WHERE provider=$1 AND provider_job_id=$2 AND discord_user_id=$3
              AND decision='duplicate_provider_job' AND reason_code=$4)
        """, provider, job_id, user, reason, digest)


async def safely_independent_trucky_real_without_trucksbook(conn, candidate):
    """Prove there is NO earlier TrucksBook mileage to duplicate.

    Used only for an authenticated, owned Trucky Real job after the caller's
    membership gates. No guessed route, unknown historical balance or recent
    potentially matching Trucky Race credit may pass. This is a positive
    all-zero check, not a waiver for incomplete provider evidence.
    """
    if candidate.get("mileage_type") != "real":
        return False
    delivered = candidate.get("delivered_at")
    if (not isinstance(delivered, datetime) or delivered.tzinfo is None
            or delivered > datetime.now(timezone.utc) - timedelta(minutes=30)):
        return False
    user = candidate["discord_user_id"]
    facts = await conn.fetchrow("""
        SELECT
          COALESCE((SELECT real_miles FROM driver_progress
                    WHERE discord_user_id=$1),0) AS profile_real,
          COALESCE((SELECT SUM(miles)
                    FROM unified_v2_production_credit_ledger
                    WHERE provider='trucky' AND discord_user_id=$1
                      AND mileage_type='real'),0) AS trucky_real,
          (SELECT COUNT(*) FROM processed_jobs
           WHERE discord_user_id=$1 AND LOWER(statistics) LIKE 'real%'
             AND accepted_distance>0) AS trucksbook_jobs,
          (SELECT COUNT(*) FROM pending_provider_job_history_v2 h
           WHERE h.provider='trucksbook' AND h.source_kind='verified_webhook_source'
             AND (
               EXISTS(SELECT 1 FROM driver_links d
                      WHERE d.discord_user_id=$1
                        AND d.trucksbook_user_id::text=h.provider_account_id)
               OR EXISTS(SELECT 1 FROM unified_provider_links l
                      WHERE l.discord_user_id=$1 AND l.provider='trucksbook'
                        AND l.provider_account_id=h.provider_account_id)
             )) AS trucksbook_observations,
          (SELECT COUNT(*) FROM unified_provider_claims c
           WHERE c.discord_user_id=$1 AND c.provider='trucksbook'
             AND c.status IN ('pending','approved')) AS trucksbook_claims,
          (SELECT COUNT(*) FROM unified_v2_production_credit_ledger
           WHERE provider='trucky' AND discord_user_id=$1
             AND mileage_type='race'
             AND (delivered_at IS NULL OR
                  delivered_at BETWEEN $2::timestamptz - INTERVAL '120 minutes'
                                   AND $2::timestamptz + INTERVAL '120 minutes'))
           AS race_overlap
    """,user,delivered)
    if not facts:
        return False
    recorded = Decimal(str(facts["profile_real"]))
    prior_trucky = Decimal(str(facts["trucky_real"]))
    if not recorded.is_finite() or not prior_trucky.is_finite():
        return False
    return (
        recorded == prior_trucky.to_integral_value(rounding="ROUND_FLOOR")
        and all(int(facts[k]) == 0 for k in (
            "trucksbook_jobs","trucksbook_observations",
            "trucksbook_claims","race_overlap"))
    )


async def safely_independent_trucky_real_after_trucksbook_processing(conn, candidate):
    """Approve only if every *credited* TB delivery predates this Trucky job.

    processed_at is when the bot accepted a completed TrucksBook webhook, so a
    subsequently completed Trucky job cannot be that previously processed
    delivery. The saved whole-mile profile must be fully explained by immutable
    tracked credits; any unprocessed matching-account TB source or nearby Race
    credit prevents release. Does not infer routes from account names.
    """
    if candidate.get("mileage_type") != "real":
        return False
    delivered = candidate.get("delivered_at")
    if (not isinstance(delivered, datetime) or delivered.tzinfo is None
            or delivered > datetime.now(timezone.utc) - timedelta(minutes=30)):
        return False
    user = candidate["discord_user_id"]
    facts = await conn.fetchrow("""
        SELECT
          COALESCE((SELECT real_miles FROM driver_progress
            WHERE discord_user_id=$1),0) AS profile_real,
          COALESCE((SELECT SUM(p.accepted_distance) FROM processed_jobs p
            WHERE p.discord_user_id=$1 AND LOWER(p.statistics) LIKE 'real%'
              AND p.accepted_distance>0 AND NOT EXISTS(
                SELECT 1 FROM unified_v2_production_mileage_decisions d
                WHERE d.provider='trucksbook' AND d.provider_job_id=p.job_id
                  AND d.discord_user_id=$1 AND d.decision='duplicate_provider_job'
                  AND d.reason_code='superseded_by_higher_real_credit')),0) AS tb_real,
          COALESCE((SELECT SUM(miles) FROM unified_v2_production_credit_ledger
            WHERE discord_user_id=$1 AND provider='trucky'
              AND mileage_type='real'),0) AS trucky_real,
          (SELECT COUNT(*) FROM processed_jobs p
            WHERE p.discord_user_id=$1 AND LOWER(p.statistics) LIKE 'real%'
              AND p.accepted_distance>0) AS tb_count,
          (SELECT MAX(p.processed_at) FROM processed_jobs p
            WHERE p.discord_user_id=$1 AND LOWER(p.statistics) LIKE 'real%'
              AND p.accepted_distance>0) AS last_tb_processed,
          (SELECT COUNT(*) FROM pending_provider_job_history_v2 h
            WHERE h.provider='trucksbook'
              AND h.source_kind='verified_webhook_source'
              AND NOT EXISTS(SELECT 1 FROM processed_jobs p
                             WHERE p.job_id=h.provider_job_id)
              AND (
                EXISTS(SELECT 1 FROM driver_links d
                  WHERE d.discord_user_id=$1
                    AND d.trucksbook_user_id::text=h.provider_account_id
                    AND d.trucksbook_name <> ('__unlinked_driver_'||d.discord_user_id::text||'__'))
                OR EXISTS(SELECT 1 FROM unified_provider_links l
                  WHERE l.discord_user_id=$1 AND l.provider='trucksbook'
                    AND l.provider_account_id=h.provider_account_id)
              )) AS unpaid_tb_observations,
          (SELECT COUNT(*) FROM unified_v2_production_credit_ledger
            WHERE discord_user_id=$1 AND provider='trucky'
              AND mileage_type='race'
              AND (delivered_at IS NULL OR delivered_at BETWEEN
                $2::timestamptz - INTERVAL '120 minutes'
                AND $2::timestamptz + INTERVAL '120 minutes')
          ) AS close_race_credits
    """, user, delivered)
    if not facts or int(facts["tb_count"]) < 1:
        return False
    last = facts["last_tb_processed"]
    if not isinstance(last, datetime) or last.tzinfo is None:
        return False
    # A processed TrucksBook job must already have completed. A delivery after
    # its processing timestamp cannot be the same physical journey.
    if delivered <= last + timedelta(hours=2):
        return False
    if int(facts["unpaid_tb_observations"]) or int(facts["close_race_credits"]):
        return False
    try:
        total = Decimal(str(facts["profile_real"]))
        tb = Decimal(str(facts["tb_real"]))
        trucky = Decimal(str(facts["trucky_real"]))
        if not all(x.is_finite() and x >= 0 for x in (total,tb,trucky)):
            return False
        return total == tb + trucky.to_integral_value(rounding="ROUND_FLOOR")
    except (ValueError,TypeError,InvalidOperation,KeyError):
        return False


def plausible_unverified_trucksbook_overlap(candidate, rows):
    """A near-time, near-distance credited TB job is a lead, never an award.

    The TB credit belongs to this Discord driver already. A verified-source
    observation for the exact job can distinguish routes/cargo, but an
    unverified link may not establish provider ownership. Missing evidence
    leaves an otherwise plausible pair held for review.
    """
    import re
    from collections import defaultdict
    def label(value):
        if not isinstance(value,str):
            return ""
        return " ".join(re.sub(r"^:flag_[a-z]{2}:\s*", "", value.strip(),flags=re.I).casefold().split())
    incoming=candidate.get("job_metadata") or {}
    grouped=defaultdict(list)
    for row in rows:
        if (abs(Decimal(str(row["accepted_distance"]))-Decimal(str(candidate["miles"])))>Decimal(5)
                or abs(row["processed_at"]-candidate["delivered_at"])>timedelta(minutes=30)):
            continue
        grouped[row["job_id"]].append(row)
    for versions in grouped.values():
        # All observations must positively distinguish the route/cargo; if
        # any observation is absent or compatible, keep the possible overlap.
        distinguish=[]
        for row in versions:
            value=row.get("evidence")
            try:
                value=json.loads(value) if isinstance(value,str) else value
            except ValueError:
                value=None
            if not isinstance(value,dict):
                distinguish.append(False);continue
            # Use explicit game, two endpoints or cargo, never a guessed field.
            # Full game-specific normalisation preserves known city aliases.
            try:
                left=_normalized_metadata(dict(incoming))
                right=_normalized_metadata({k:label(value.get(k)) for k in ("game","origin","destination","cargo")})
                distinguish.append(any(left[k]!=right[k] for k in left))
            except ValueError:
                # Partial evidence can distinguish by explicit cargo/game,
                # not by an incomplete or possibly transliterated city name.
                distinguish.append(any(label(value.get(k)) and label(incoming.get(k))
                                       and label(value.get(k))!=label(incoming.get(k))
                                       for k in ("game","cargo")))
        if not all(distinguish):
            return True
    return False


async def unverified_close_trucksbook_overlap(conn,candidate):
    rows = await conn.fetch("""
        SELECT p.job_id,p.accepted_distance,p.processed_at,h.evidence
        FROM processed_jobs p LEFT JOIN pending_provider_job_history_v2 h
          ON h.provider='trucksbook' AND h.provider_job_id=p.job_id
          AND h.source_kind='verified_webhook_source'
          AND (EXISTS(SELECT 1 FROM unified_provider_links l
            WHERE l.discord_user_id=p.discord_user_id AND l.provider='trucksbook'
              AND l.provider_account_id=h.provider_account_id)
            OR EXISTS(SELECT 1 FROM driver_links d WHERE d.discord_user_id=p.discord_user_id
              AND d.trucksbook_user_id::text=h.provider_account_id))
        WHERE p.discord_user_id=$1 AND LOWER(p.statistics) LIKE 'real%'
          AND p.accepted_distance>0
          AND ABS(p.accepted_distance::numeric-$2::numeric)<=5
          AND p.processed_at BETWEEN $3::timestamptz - INTERVAL '30 minutes'
                                 AND $3::timestamptz + INTERVAL '30 minutes'
          AND NOT EXISTS(SELECT 1 FROM pending_provider_job_history_v2 v
            WHERE v.provider='trucksbook' AND v.provider_job_id=p.job_id
              AND v.source_kind='verified_webhook_source'
              AND (EXISTS(SELECT 1 FROM driver_links d WHERE d.discord_user_id=p.discord_user_id
                  AND d.trucksbook_user_id::text=v.provider_account_id)
                OR EXISTS(SELECT 1 FROM unified_provider_links l WHERE l.discord_user_id=p.discord_user_id
                  AND l.provider='trucksbook' AND l.provider_account_id=v.provider_account_id
                  AND l.verified_at IS NOT NULL)))
        """,candidate["discord_user_id"],candidate["miles"],candidate["delivered_at"])
    return plausible_unverified_trucksbook_overlap(candidate,[dict(r) for r in rows])


async def reconcile_trucky(conn, candidate):
    """Return the credited TrucksBook amount being replaced, or a hold reason."""
    user = candidate["discord_user_id"]
    paired = await conn.fetchrow(
        "SELECT * FROM automatic_linked_journey_pairs_v2 WHERE trucky_job_id=$1",
        candidate["provider_job_id"])
    if paired:
        return None, "duplicate_provider_job"
    # A verified Trucky-only Real journey cannot double-count TrucksBook
    # when independent live ledger/baseline facts prove no TB exposure at all.
    # This can safely release old jobs even if the API omitted cargo/route.
    if await safely_independent_trucky_real_without_trucksbook(conn, candidate):
        return Decimal(0), None
    if await safely_independent_trucky_real_after_trucksbook_processing(conn, candidate):
        return Decimal(0), None
    if not candidate.get("job_metadata"):
        return None, "route_evidence_pending"
    incoming = dict(candidate, metadata=candidate["job_metadata"])
    # An approved-routing (unverified) TB account must not make a close
    # already-credited journey invisible and thereby release a second credit.
    if await unverified_close_trucksbook_overlap(conn,candidate):
        return None, "unverified_trucksbook_overlap_pending"
    rows = await conn.fetch("""
        SELECT p.job_id,p.accepted_distance,h.evidence
        FROM processed_jobs p JOIN pending_provider_job_history_v2 h
          ON h.provider='trucksbook' AND h.provider_job_id=p.job_id
          AND h.source_kind='verified_webhook_source'
          AND (
            EXISTS(SELECT 1 FROM driver_links d WHERE d.discord_user_id=p.discord_user_id
              AND d.trucksbook_user_id::text=h.provider_account_id
              AND d.trucksbook_name <> ('__unlinked_driver_'||d.discord_user_id::text||'__'))
            OR EXISTS(SELECT 1 FROM unified_provider_links l
              WHERE l.discord_user_id=p.discord_user_id AND l.provider='trucksbook'
                AND l.provider_account_id=h.provider_account_id AND l.verified_at IS NOT NULL)
          )
        WHERE p.discord_user_id=$1 AND LOWER(p.statistics) LIKE 'real%'
          AND p.accepted_distance>0
        """, user)
    by_job = {}
    for row in rows:
        by_job.setdefault(row["job_id"], []).append(row)
    found = []
    comparable_jobs = set()
    uncertain_route = False
    from automatic_mileage_source_recovery_v2 import (
        valid_temporal_trucksbook_observation, temporally_independent)
    for job_id, versions in by_job.items():
        comparisons = []
        for version in versions:
            try:
                comparisons.append(trucksbook_comparison(
                    job_id, user, version["evidence"], version["accepted_distance"],
                    allow_missing_cargo=True))
            except (ValueError, TypeError, KeyError, InvalidOperation):
                comparisons = []
                break
        if not comparisons:
            # Old genuine webhook posts may have only delivery time and miles.
            # Never invent a route: prove time separation from EVERY authentic
            # source version, or keep the whole job held for further evidence.
            timestamps = [valid_temporal_trucksbook_observation(
                (v["evidence"] if isinstance(v["evidence"],dict)
                 else json.loads(v["evidence"])),v["accepted_distance"])
                for v in versions]
            if (any(value is None for value in timestamps) or not all(
                    temporally_independent(incoming["delivered_at"],value)
                    for value in timestamps)):
                return None, "historical_route_coverage_pending"
            comparable_jobs.add(job_id)
            continue
        if any(not item["metadata"].get("cargo") for item in comparisons):
            if any(not temporally_independent(incoming["delivered_at"],item["delivered_at"])
                   for item in comparisons):
                return None, "route_evidence_pending"
            comparable_jobs.add(job_id)
            continue
        if comparisons:
            comparable_jobs.add(job_id)
            uncertain_route = uncertain_route or any(
                same_route_window(incoming, item) and not matches(incoming, item)
                for item in comparisons)
        if comparisons and any(matches(incoming, item) for item in comparisons):
            if not all(matches(incoming, item) for item in comparisons):
                return None, "conflicting_route_evidence"
            found.append(comparisons[0])
    if len(found) > 1 or uncertain_route:
        return None, "ambiguous_journey"
    if found:
        other = found[0]
        peers = await linked_trucky_comparisons(conn, user)
        if any(not peer.get("metadata") and abs(peer["delivered_at"]-other["delivered_at"]) <= timedelta(minutes=30)
               for peer in peers):
            return None, "route_evidence_pending"
        if sum(matches(peer, other) for peer in peers if peer.get("metadata")) != 1:
            return None, "ambiguous_journey"
        # A TrucksBook job already paired to a different Trucky delivery cannot
        # be reused even when the route happens to repeat.
        if await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM automatic_linked_journey_pairs_v2 WHERE trucksbook_job_id=$1)",
                other["provider_job_id"]):
            return None, "ambiguous_journey"
        winner = "trucky" if candidate["miles"] > other["miles"] else "trucksbook"
        await conn.execute("""
            INSERT INTO automatic_linked_journey_pairs_v2
                (trucky_job_id,trucksbook_job_id,discord_user_id,winner,trucky_miles,trucksbook_miles)
            VALUES($1,$2,$3,$4,$5,$6)
            """, candidate["provider_job_id"], other["provider_job_id"], user,
            winner, candidate["miles"], other["miles"])
        if winner == "trucksbook":
            await mark_suppressed(conn, "trucky", candidate["provider_job_id"], user,
                                  "lower_or_equal_real_credit")
            return None, "duplicate_provider_job"
        await mark_suppressed(conn, "trucksbook", other["provider_job_id"], user,
                              "superseded_by_higher_real_credit")
        return other["miles"], None
    # Missing historical balance is preserved. Only deliveries after its saved
    # snapshot can be proved absent from that historical balance.
    baseline = await conn.fetchrow("""
        SELECT b.snapshotted_at,
               COALESCE((SELECT real_miles FROM driver_progress WHERE discord_user_id=$1),0) AS total,
               COALESCE((SELECT SUM(accepted_distance) FROM processed_jobs
                   WHERE discord_user_id=$1 AND LOWER(statistics) LIKE 'real%'
                     AND NOT EXISTS (SELECT 1 FROM unified_v2_production_mileage_decisions d
                         WHERE d.provider='trucksbook' AND d.provider_job_id=processed_jobs.job_id
                           AND d.discord_user_id=$1 AND d.decision='duplicate_provider_job'
                           AND d.reason_code='superseded_by_higher_real_credit')),0) AS tb_jobs,
               COALESCE((SELECT SUM(miles) FROM unified_v2_production_credit_ledger
                   WHERE discord_user_id=$1 AND provider='trucky' AND mileage_type='real'),0) AS tr_jobs
        FROM (SELECT $1::bigint AS id) u
        LEFT JOIN unified_v2_production_mileage_baselines b ON b.discord_user_id=u.id
        """, user)
    processed_count = await conn.fetchval(
        "SELECT COUNT(*) FROM processed_jobs WHERE discord_user_id=$1 AND LOWER(statistics) LIKE 'real%' AND accepted_distance>0",
        user)
    if processed_count != len(comparable_jobs) and (
            baseline["snapshotted_at"] is None or candidate["delivered_at"] <= baseline["snapshotted_at"]):
        return None, "historical_route_coverage_pending"
    accounted = Decimal(baseline["tb_jobs"]) + Decimal(baseline["tr_jobs"]).to_integral_value(rounding="ROUND_FLOOR")
    if Decimal(baseline["total"]) != accounted and (
            baseline["snapshotted_at"] is None or candidate["delivered_at"] <= baseline["snapshotted_at"]):
        return None, "historical_balance_pending"
    if candidate["delivered_at"] > datetime.now(timezone.utc) - timedelta(minutes=30):
        return None, "delivery_window_pending"
    return Decimal(0), None


async def linked_trucky_comparisons(conn, user):
    from collections import defaultdict
    from trucky_linked_allocation_v2 import vault_candidate
    from unified_production_ledger_adapter_v2 import comparison_metadata_from_history

    rows = await conn.fetch("""
        SELECT h.provider,h.provider_job_id,h.provider_account_id,h.source_kind,h.evidence
        FROM pending_provider_job_history_v2 h
        WHERE h.provider='trucky' AND h.source_kind='authenticated_api'
          AND EXISTS (SELECT 1 FROM unified_provider_links l WHERE l.provider='trucky'
              AND l.provider_account_id=h.provider_account_id AND l.discord_user_id=$1)
        """, user)
    groups = defaultdict(list)
    for row in rows:
        groups[row["provider_job_id"]].append(dict(row))
    result = []
    for versions in groups.values():
        candidate = vault_candidate(versions, user)
        if candidate and candidate["mileage_type"] == "real":
            metadata = comparison_metadata_from_history(
                candidate, dict(mileage_type="real", canonical_miles=str(candidate["miles"])), versions)
            result.append(dict(candidate, metadata=metadata))
    return result


async def reconcile_trucksbook(conn, job_id, user, miles):
    """Return net legacy change for a new TB job, or a reason to hold it."""
    from decimal import ROUND_FLOOR
    rows = await conn.fetch("""
        SELECT evidence,provider_account_id FROM pending_provider_job_history_v2
        WHERE provider='trucksbook' AND provider_job_id=$1
          AND source_kind='verified_webhook_source'
        """, job_id)
    if not rows:
        return None, "route_evidence_pending"
    # A source's author name is never proof. Its immutable provider account
    # must match the driver's active or completed verified registration.
    from mileage_audit_confirmation_v2 import audit_account_matches
    for row in rows:
        if not await audit_account_matches(conn,dict(
                discord_user_id=user,
                source_provider_account_id=row["provider_account_id"])):
            return None, "unverified_trucksbook_account"
    incoming_versions = []
    try:
        for row in rows:
            incoming_versions.append(trucksbook_comparison(
                job_id, user, row["evidence"], miles, allow_missing_cargo=True,
            ))
    except (ValueError, TypeError, KeyError, InvalidOperation):
        incoming_versions = []
    if not incoming_versions:
        # Trusted old logbook messages may omit cargo, city or game. Where
        # complete route data is absent, avoid inventing it. The only safe
        # automatic approval here is when EVERY authenticated message has a
        # valid delivery timestamp, and every existing Trucky Real credit is
        # more than two hours away.
        from automatic_mileage_source_recovery_v2 import (
            valid_temporal_trucksbook_observation,temporally_independent)
        times = []
        for row in rows:
            evidence = (json.loads(row["evidence"])
                        if isinstance(row["evidence"],str) else row["evidence"])
            observed_at = valid_temporal_trucksbook_observation(evidence,miles)
            if observed_at is None:
                return None, "route_evidence_pending"
            times.append(observed_at)
        credits = await conn.fetch("""
            SELECT provider_job_id,miles,delivered_at
            FROM unified_v2_production_credit_ledger
            WHERE discord_user_id=$1 AND provider='trucky' AND mileage_type='real'
        """,user)
        if any(credit["delivered_at"] is None or not all(
                temporally_independent(credit["delivered_at"],observed)
                for observed in times) for credit in credits):
            return None, "route_evidence_pending"
        return Decimal(miles), None
    credits = await conn.fetch("""
        SELECT provider_job_id,miles,delivered_at FROM unified_v2_production_credit_ledger
        WHERE discord_user_id=$1 AND provider='trucky' AND mileage_type='real'
        """, user)
    if any(not job["metadata"].get("cargo") for job in incoming_versions):
        # Cargo-free jobs cannot be paired. Only credit them when all
        # existing Trucky credits are outside the duplicate matching window.
        for credit in credits:
            delivered_at = credit["delivered_at"]
            if delivered_at is None or any(
                abs(delivered_at - job["delivered_at"]) <= timedelta(minutes=30)
                for job in incoming_versions
            ):
                return None, "route_evidence_pending"
        return Decimal(miles), None
    credited = {row["provider_job_id"]: row["miles"] for row in credits}
    candidates = await linked_trucky_comparisons(conn, user)
    if any(not candidate.get("metadata")
           and abs(candidate["delivered_at"]-incoming_versions[0]["delivered_at"]) <= timedelta(minutes=30)
           for candidate in candidates):
        return None, "route_evidence_pending"
    found = [candidate for candidate in candidates
             if candidate.get("metadata") and any(matches(candidate, item) for item in incoming_versions)]
    uncertain_route = any(candidate.get("metadata")
        and same_route_window(candidate, incoming_versions[0])
        and not matches(candidate, incoming_versions[0]) for candidate in candidates)
    if len(found) > 1 or uncertain_route:
        return None, "ambiguous_journey"
    if not found:
        # Every existing credit needs comparison metadata before absence can
        # be established. A missing old route must never become a second award.
        if not set(credited).issubset({candidate["provider_job_id"] for candidate in candidates if candidate.get("metadata")}):
            return None, "route_evidence_pending"
        return Decimal(miles), None
    candidate = found[0]
    if not all(matches(candidate, item) for item in incoming_versions):
        return None, "conflicting_route_evidence"
    pair = await conn.fetchrow("""
        SELECT * FROM automatic_linked_journey_pairs_v2
        WHERE trucky_job_id=$1 OR trucksbook_job_id=$2
        """, candidate["provider_job_id"], job_id)
    if pair:
        if pair["trucksbook_job_id"] != job_id or pair["trucky_job_id"] != candidate["provider_job_id"]:
            return None, "ambiguous_journey"
        return None, "duplicate_provider_job"
    # An uncredited Trucky counterpart will be handled by the vault worker
    # after this ordinary TrucksBook job has been committed.
    if candidate["provider_job_id"] not in credited:
        return Decimal(miles), None
    amount = credited[candidate["provider_job_id"]]
    winner = "trucky" if amount > Decimal(miles) else "trucksbook"
    await conn.execute("""
        INSERT INTO automatic_linked_journey_pairs_v2
            (trucky_job_id,trucksbook_job_id,discord_user_id,winner,trucky_miles,trucksbook_miles)
        VALUES($1,$2,$3,$4,$5,$6)
        """, candidate["provider_job_id"], job_id, user, winner, amount, Decimal(miles))
    if winner == "trucky":
        await mark_suppressed(conn, "trucksbook", job_id, user, "superseded_by_higher_real_credit")
        return Decimal(0), None
    before = await conn.fetchval("""
        SELECT combined_real_miles FROM unified_v2_production_mileage_totals
        WHERE discord_user_id=$1 FOR UPDATE
        """, user)
    if before is None or before < amount:
        raise ValueError("Trucky totals inconsistent with credit ledger")
    await conn.execute("""
        DELETE FROM unified_v2_production_credit_ledger
        WHERE provider='trucky' AND provider_job_id=$1 AND discord_user_id=$2
        """, candidate["provider_job_id"], user)
    await conn.execute("""
        UPDATE unified_v2_production_mileage_totals
        SET combined_real_miles=combined_real_miles-$2,updated_at=NOW()
        WHERE discord_user_id=$1
        """, user, amount)
    await mark_suppressed(conn, "trucky", candidate["provider_job_id"], user,
                          "superseded_by_higher_real_credit")
    removed = before.to_integral_value(rounding=ROUND_FLOOR) - (before-amount).to_integral_value(rounding=ROUND_FLOOR)
    return Decimal(miles)-removed, None
