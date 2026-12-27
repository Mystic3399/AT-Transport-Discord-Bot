"""Allocate authenticated vault jobs under the owner's accepted-link policy.

Linked is not relabelled Verified. Race is independent of legacy Real balances.
Real is held whenever historical/other-provider overlap cannot be excluded.
Uses the existing production ledger; never writes registration or Discord roles.
"""
from collections import defaultdict
from decimal import Decimal, ROUND_FLOOR
import hashlib
import json
import os
import re

from pending_race_mileage_v2 import merge_history_observations
from unified_distance_units import KM_TO_MILES
from unified_production_ledger_adapter_v2 import SCHEMA
from unified_production_mileage_gate_v2 import read_only_database_fingerprint
from trucky_verified_job_candidate_v2 import normalize_verified_trucky_job

POLICY = 'steam_registered_company_member_link_v1'


def activation_blockers(config=None):
    """Reason codes for existing fail-closed guards; never reveal config values."""
    c = os.environ if config is None else config
    blockers = []
    for flag,code in (
        ('AT_V2_LINKED_TRUCKY_MILEAGE_ENABLED','linked_mileage_disabled'),
        ('AT_V2_PENDING_HISTORY_ENABLED','pending_history_disabled'),
        ('AT_V2_TRUCKY_API_INGEST_ENABLED','api_ingestion_disabled'),
    ):
        if c.get(flag) != 'YES':
            blockers.append(code)
    if any(c.get(k) == 'YES' for k in (
        'AT_V2_ISOLATED_STAGING','AT_V2_TEST_DATABASE_DISPOSABLE',
        'AT_V2_MILEAGE_ENGINE_TEST_ENABLED','AT_V2_PRODUCTION_MILEAGE_ENABLED',
        'AT_V2_PROGRESSION_ENABLED')):
        blockers.append('incompatible_mileage_runtime')
    if any(c.get(k) != expected for k,expected in (
        ('RAILWAY_PROJECT_ID','00313eef-3512-45ec-a4fa-fdcb815235a2'),
        ('RAILWAY_ENVIRONMENT_ID','72d029c5-98b4-4440-8492-8db12620d9da'),
        ('RAILWAY_SERVICE_ID','73f8817c-36be-423a-b68b-b457232cfcfd'))):
        blockers.append('production_target_mismatch')
    if not c.get('AT_V2_LINKED_MILEAGE_OWNER_APPROVAL_REF','').strip():
        blockers.append('owner_approval_missing')
    if not re.fullmatch('[0-9a-f]{64}',c.get('AT_V2_LINKED_MILEAGE_DATABASE_SHA256','')):
        blockers.append('database_approval_missing')
    sha = c.get('RAILWAY_GIT_COMMIT_SHA','')
    if not re.fullmatch('[0-9a-f]{40}',sha):
        blockers.append('deployment_commit_unavailable')
    elif sha != c.get('AT_V2_REGISTRATION_APPROVED_COMMIT'):
        blockers.append('approved_release_commit_mismatch')
    return tuple(blockers)


def activation_allowed(config=None):
    return not activation_blockers(config)


def vault_candidate(versions, driver_id):
    """Validate all authenticated versions, not a favourable latest version."""
    if not versions or any(v.get('source_kind') != 'authenticated_api'
                           or v.get('provider') != 'trucky' for v in versions):
        return None
    ids = {v.get('provider_job_id') for v in versions}
    if len(ids) != 1:
        return None
    job_id = next(iter(ids))
    if not isinstance(job_id, str) or not job_id.isascii() or not job_id.isdecimal() or int(job_id) <= 0:
        return None
    merged = merge_history_observations(versions)
    if merged is None:
        return None
    # Company provenance was checked before retention by the authenticated
    # company-49041 jobs adapter. These are reconstructed retained fields,
    # not a claim to have found a provider-supplied shared journey identifier.
    job = dict(merged['evidence'], id=int(job_id), company_id=49041,
               user_id=int(merged['provider_account_id']))
    candidate = normalize_verified_trucky_job(job,
        verified_provider_account_id=merged['provider_account_id'], discord_user_id=driver_id)
    if candidate is None:
        return None
    candidate['provider_account_id'] = merged['provider_account_id']
    candidate['miles'] = (candidate['kilometers'] * KM_TO_MILES).quantize(Decimal('.0000000001'))
    candidate['source_sha256'] = hashlib.sha256(json.dumps({
        'job': job_id, 'account': merged['provider_account_id'],
        'evidence': merged['evidence'], 'source': 'authenticated_api'
    }, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    from unified_production_ledger_adapter_v2 import comparison_metadata_from_history
    metadata = comparison_metadata_from_history(
        candidate, {"mileage_type": candidate["mileage_type"], "canonical_miles": str(candidate["miles"])},
        versions,
    )
    if metadata:
        candidate["job_metadata"] = metadata
    return candidate


def vault_webhook_overlap_leads(rows):
    """Find review leads using the Discord post time, never award from it."""
    from datetime import datetime
    from decimal import InvalidOperation
    from unified_job_matching_v2 import is_candidate_duplicate
    from unified_production_ledger_adapter_v2 import comparison_metadata_from_history

    versions = defaultdict(list)
    comparisons = defaultdict(dict)
    for row in rows:
        key = (row["discord_user_id"], row["provider_job_id"])
        version = {field: row[field] for field in (
            "provider", "provider_job_id", "provider_account_id", "source_kind", "evidence",
        )}
        if version not in versions[key]:
            versions[key].append(version)
        comparisons[key][(row["trucksbook_job_id"], row["trucksbook_evidence"])] = row["trucksbook_credited_miles"]

    leads = set()
    for (driver_id, job_id), observations in versions.items():
        candidate = vault_candidate(observations, driver_id)
        if not candidate or candidate["mileage_type"] != "real":
            continue
        metadata = comparison_metadata_from_history(
            candidate, {"mileage_type": "real", "canonical_miles": str(candidate["miles"])},
            observations,
        )
        if metadata is None:
            continue
        incoming = dict(candidate, metadata=metadata)
        for (trucksbook_id, payload), miles in comparisons[(driver_id, job_id)].items():
            try:
                evidence = json.loads(payload)
                other = {
                    "provider": "trucksbook", "discord_user_id": driver_id,
                    "mileage_type": "real", "metadata": evidence, "miles": miles,
                    "delivered_at": datetime.fromisoformat(evidence["source_message_at"]),
                }
                if is_candidate_duplicate(incoming, other):
                    leads.add((job_id, trucksbook_id))
            except (KeyError, ValueError, TypeError, InvalidOperation):
                continue
    return {trucky_id for trucky_id, _ in leads}


def historical_job_approved(candidate, approvals):
    """Accept only explicitly reviewed driver, provider-job and exact-mile tuples."""
    reference = (
        f"{candidate['discord_user_id']}:{candidate['provider_job_id']}:"
        f"{candidate['miles']:.10f}"
    )
    return reference in {item.strip() for item in approvals.split(",") if item.strip()}


async def preview_historical_real_batch(pool, discord_user_id, job_ids, approvals):
    """Check the requested job IDs against live vault evidence and existing credits."""
    async with pool.acquire() as conn:
        async with conn.transaction(readonly=True, isolation="repeatable_read"):
            versions = await conn.fetch("""
                SELECT h.provider, h.provider_job_id, h.provider_account_id, h.source_kind,
                       h.evidence, l.discord_user_id AS linked_driver_id,
                       c.provider_job_id IS NOT NULL AS already_credited
                FROM pending_provider_job_history_v2 h
                LEFT JOIN unified_provider_links l
                  ON l.provider=h.provider AND l.provider_account_id=h.provider_account_id
                LEFT JOIN unified_v2_production_credit_ledger c
                  ON c.provider=h.provider AND c.provider_job_id=h.provider_job_id
                WHERE h.provider='trucky' AND h.source_kind='authenticated_api'
                  AND h.provider_job_id=ANY($1::text[])
            """, sorted(set(job_ids)))
    by_job = defaultdict(list)
    for row in versions:
        by_job[row["provider_job_id"]].append(dict(row))
    results = {}
    for job_id in sorted(set(job_ids)):
        rows = by_job[job_id]
        if not rows:
            results[job_id] = "missing_authenticated_evidence"
        elif any(row["already_credited"] for row in rows):
            results[job_id] = "already_credited"
        elif {row["linked_driver_id"] for row in rows} != {discord_user_id}:
            results[job_id] = "driver_link_mismatch"
        else:
            candidate = vault_candidate(rows, discord_user_id)
            results[job_id] = (
                "matches_reviewed_real_evidence"
                if candidate and candidate["mileage_type"] == "real"
                and historical_job_approved(candidate, approvals)
                else "evidence_mismatch"
            )
    return results


async def _settle_candidate(conn, candidate, member_ids, *, reviewed=False,
                            alternate_member_ids=frozenset()):
    """One transaction per job. Caller must have checked the runtime boundary."""
    user = candidate['discord_user_id']
    account = candidate['provider_account_id']
    job_id = candidate['provider_job_id']
    async with conn.transaction():
        # Shared with legacy TrucksBook writer; serializes first-row creation.
        await conn.execute('SELECT pg_advisory_xact_lock($1)', user)
        previous = await conn.fetchrow("""SELECT discord_user_id,provider_account_id,
            mileage_type,miles,source_evidence_sha256 FROM unified_v2_production_credit_ledger
            WHERE provider='trucky' AND provider_job_id=$1""", job_id)
        if previous:
            if (
                previous['discord_user_id'] == user and previous['provider_account_id'] == account
                and previous['mileage_type'] == candidate['mileage_type']
                and previous['miles'] == candidate['miles']
                and previous['source_evidence_sha256'] == candidate['source_sha256']
            ):
                await conn.execute(
                    "UPDATE unified_v2_production_credit_ledger SET delivered_at=$2 "
                    "WHERE provider='trucky' AND provider_job_id=$1 AND delivered_at IS NULL",
                    job_id, candidate['delivered_at'],
                )
                return 'replayed'
            return 'conflicting_job_pending'
        owner = await conn.fetchrow("""
            SELECT l.provider_account_id,s.steam_id64
            FROM unified_provider_links l
            JOIN unified_steam_links s USING(discord_user_id)
            JOIN unified_driver_profiles p USING(discord_user_id)
            WHERE l.provider='trucky' AND l.provider_account_id=$1
              AND l.discord_user_id=$2 AND l.verified_at IS NOT NULL
              AND s.verified_at IS NOT NULL AND p.status='active'
            FOR SHARE OF l,s,p
        """, account, user)
        # A driver is eligible when currently in A&T on EITHER provider.
        # A verified TrucksBook company membership must belong to the same
        # Discord driver as this verified Trucky account, never a name match.
        if owner is None:
            return 'account_link_pending'
        if account not in member_ids and user not in alternate_member_ids:
            return 'company_not_member'
        totals = await conn.fetchrow("""SELECT combined_real_miles,trucky_race_miles
            FROM unified_v2_production_mileage_totals WHERE discord_user_id=$1 FOR UPDATE""", user)
        existing_real = totals['combined_real_miles'] if totals else Decimal(0)
        # This adapter owns only its own Trucky credits. Never combine with a
        # prior/full-cutover ledger or silently reinterpret its baseline.
        foreign_credit = await conn.fetchval("""SELECT EXISTS(SELECT 1
            FROM unified_v2_production_credit_ledger WHERE discord_user_id=$1
              AND canonical_credit_key NOT LIKE 'accepted-link-trucky:%')""", user)
        if foreign_credit:
            return 'ledger_cutover_pending'
        replaced_tb = Decimal(0)
        if candidate['mileage_type'] == 'real':
            overlap = await conn.fetchval("""SELECT
                EXISTS(SELECT 1 FROM unified_provider_links WHERE discord_user_id=$1 AND provider='trucksbook')
                OR EXISTS(SELECT 1 FROM driver_links WHERE discord_user_id=$1)
                OR EXISTS(SELECT 1 FROM processed_jobs WHERE discord_user_id=$1)
            """, user)
            legacy = await conn.fetchval('SELECT real_miles FROM driver_progress WHERE discord_user_id=$1 FOR UPDATE', user)
            # Even without a saved TB link, an existing unexplained balance is
            # historical evidence, never permission to add a second total.
            if overlap or int(legacy or 0) != int(existing_real.to_integral_value(rounding=ROUND_FLOOR)):
                if not reviewed and os.getenv('AT_V2_AUTOMATIC_LINKED_RECONCILIATION') != 'YES':
                    await _record_decision(conn, candidate, 'pending_reconciliation', 'historical_or_trucksbook_overlap')
                    return 'pending_reconciliation'
                from automatic_linked_mileage_v2 import reconcile_trucky
                replaced_tb, hold = await reconcile_trucky(conn, candidate)
                if hold:
                    await _record_decision(conn, candidate, 'pending_reconciliation', hold)
                    return hold
        if candidate['mileage_type'] == 'race':
            # A Race bucket does not make an identical TrucksBook Real delivery
            # independent. Do not credit Race and Real for the same journey.
            from trucky_race_overlap_guard_v2 import race_overlap_hold
            race_hold = await race_overlap_hold(conn, candidate)
            if race_hold:
                await _record_decision(conn, candidate, 'pending_reconciliation', race_hold)
                return race_hold
        ownership_digest = hashlib.sha256(json.dumps({
            'policy': POLICY, 'discord': user, 'account': account,
            'steam': owner['steam_id64'], 'active_company': 49041
        }, sort_keys=True).encode()).hexdigest()
        inserted = await conn.fetchval("""INSERT INTO unified_v2_production_credit_ledger
            (provider,provider_job_id,discord_user_id,provider_account_id,mileage_type,miles,
             canonical_credit_key,source_evidence_sha256,ownership_evidence_sha256,delivered_at)
            VALUES('trucky',$1,$2,$3,$4,$5,$6,$7,$8,$9)
            ON CONFLICT DO NOTHING RETURNING provider_job_id""", job_id, user, account,
            candidate['mileage_type'], candidate['miles'], 'accepted-link-trucky:' + job_id,
            candidate['source_sha256'], ownership_digest, candidate['delivered_at'])
        if inserted is None:
            return 'replayed'
        await conn.execute("""INSERT INTO unified_v2_production_mileage_baselines
            (discord_user_id,trucksbook_real_miles)
            VALUES($1,COALESCE((SELECT real_miles FROM driver_progress WHERE discord_user_id=$1),0))
            ON CONFLICT(discord_user_id) DO NOTHING""", user)
        if replaced_tb:
            await conn.execute("""
                UPDATE unified_v2_production_mileage_baselines
                SET trucksbook_real_miles=(
                    SELECT real_miles FROM driver_progress WHERE discord_user_id=$1)
                    - FLOOR($3::numeric)::bigint - $2 WHERE discord_user_id=$1
                """, user, int(replaced_tb), existing_real)
        real = candidate['miles'] if candidate['mileage_type'] == 'real' else Decimal(0)
        race = candidate['miles'] if candidate['mileage_type'] == 'race' else Decimal(0)
        await conn.execute("""INSERT INTO unified_v2_production_mileage_totals
            (discord_user_id,combined_real_miles,trucky_race_miles)
            VALUES($1,$2,$3) ON CONFLICT(discord_user_id) DO UPDATE SET
            combined_real_miles=unified_v2_production_mileage_totals.combined_real_miles+EXCLUDED.combined_real_miles,
            trucky_race_miles=unified_v2_production_mileage_totals.trucky_race_miles+EXCLUDED.trucky_race_miles,
            updated_at=NOW()""", user, real, race)
        if real:
            # Integer carry is derived from exact cumulative ledger amounts;
            # never round each individual job to legacy BIGINT precision.
            added = int((existing_real + real).to_integral_value(rounding=ROUND_FLOOR)) - int(existing_real.to_integral_value(rounding=ROUND_FLOOR))
            await conn.execute("""INSERT INTO driver_progress(discord_user_id,trucksbook_name,real_miles)
                VALUES($1,$2,$3) ON CONFLICT(discord_user_id) DO UPDATE SET
                real_miles=driver_progress.real_miles+EXCLUDED.real_miles,updated_at=NOW()""",
                user, 'Trucky:' + account, added - int(replaced_tb))
        await _record_decision(conn, candidate, 'credited', POLICY)
        return 'credited_' + candidate['mileage_type']


async def _record_decision(conn, candidate, decision, reason):
    await conn.execute("""INSERT INTO unified_v2_production_mileage_decisions
        (provider,provider_job_id,discord_user_id,decision,reason_code,evidence_sha256)
        SELECT 'trucky',$1,$2,$3,$4,$5 WHERE NOT EXISTS(
            SELECT 1 FROM unified_v2_production_mileage_decisions WHERE provider='trucky'
             AND provider_job_id=$1 AND discord_user_id=$2 AND decision=$3
             AND reason_code=$4 AND evidence_sha256=$5)""",
        candidate['provider_job_id'], candidate['discord_user_id'], decision, reason, candidate['source_sha256'])


async def allocate_saved_linked_history(pool, *, alternate_member_ids=frozenset()):
    """Reassociates old vault jobs automatically after registration; bounded credits.

    Unlinked jobs stay in the same durable vault, with separate Real/Race audit
    inventories. A failed roster fetch prevents credits, never deletes evidence.
    """
    if not activation_allowed():
        return {'status': 'disabled', 'mileage_awarded': False,
                'blockers': list(activation_blockers())}
    from trucky_membership_adapter import fetch_current_member_ids
    members = await fetch_current_member_ids()
    async with pool.acquire() as conn:
        actual = await read_only_database_fingerprint(conn)
        if actual != os.environ.get('AT_V2_LINKED_MILEAGE_DATABASE_SHA256'):
            return {'status': 'database_identity_blocked', 'mileage_awarded': False}
        await conn.execute(SCHEMA)
        from automatic_mileage_holding_v2 import SCHEMA as HOLDING_SCHEMA
        await conn.execute(HOLDING_SCHEMA)
        if os.getenv('AT_V2_AUTOMATIC_LINKED_RECONCILIATION') == 'YES':
            from automatic_linked_mileage_v2 import SCHEMA as AUTOMATIC_SCHEMA
            await conn.execute(AUTOMATIC_SCHEMA)
        rows = await conn.fetch("""SELECT h.provider,h.provider_job_id,h.provider_account_id,
                h.source_kind,h.evidence,l.discord_user_id
            FROM pending_provider_job_history_v2 h
            LEFT JOIN unified_provider_links l
              ON l.provider=h.provider AND l.provider_account_id=h.provider_account_id
             AND l.verified_at IS NOT NULL
            WHERE h.provider='trucky' AND h.source_kind='authenticated_api'
            ORDER BY h.provider_job_id,h.payload_sha256""")
    from automatic_mileage_holding_v2 import store_state
    groups = defaultdict(list)
    for row in rows:
        groups[row['provider_job_id']].append(dict(row))
    # Account-level diagnostics are derived from the same verified-link join
    # used for allocation. Never print IDs or infer ownership from names.
    linked_accounts = {str(row['provider_account_id']) for row in rows
                       if row['discord_user_id'] is not None}
    unlinked_accounts = {str(row['provider_account_id']) for row in rows
                         if row['discord_user_id'] is None}
    link_diagnostics = {'verified_linked_accounts': len(linked_accounts),
                        'unlinked_source_accounts': len(unlinked_accounts),
                        'source_accounts_with_mixed_link_state': len(linked_accounts & unlinked_accounts)}
    # An old immutable credit remains earned when its driver later departs.
    # Read those ledger facts in bulk so the pending queue never relabels
    # already-paid history as newly unpaid just because membership changed.
    async with pool.acquire() as conn:
        ledgers = await conn.fetch("""
            SELECT provider_job_id,discord_user_id,provider_account_id,
                   mileage_type,miles,source_evidence_sha256
            FROM unified_v2_production_credit_ledger
            WHERE provider='trucky' AND provider_job_id = ANY($1::text[])
        """, list(groups))
    existing = {row['provider_job_id']:dict(row) for row in ledgers}
    counts = defaultdict(int)
    credits = 0
    for versions in groups.values():
        job_id = versions[0]['provider_job_id']
        owners = {v['discord_user_id'] for v in versions if v['discord_user_id'] is not None}
        accounts = {v['provider_account_id'] for v in versions}
        account = next(iter(accounts)) if len(accounts)==1 else None
        user = next(iter(owners)) if len(owners)==1 else None
        if len(accounts) != 1 or len(owners) > 1:
            counts['invalid_or_conflicting_pending'] += 1
            async with pool.acquire() as conn:
                await store_state(conn,'trucky',job_id,None,driver_id=None,
                                  reason='multiple_provider_owners')
            continue
        prior=existing.get(job_id)
        if prior:
            previously_credited=vault_candidate(versions,int(prior['discord_user_id']))
            if previously_credited is None or not (
                prior['provider_account_id']==account
                and prior['mileage_type']==previously_credited['mileage_type']
                and prior['miles']==previously_credited['miles']
                and prior['source_evidence_sha256']==previously_credited['source_sha256']
            ):
                counts['conflicting_job_pending'] += 1
                async with pool.acquire() as conn:
                    await store_state(conn,'trucky',job_id,account,
                                      reason='conflicting_job_pending')
                continue
            async with pool.acquire() as conn:
                await store_state(conn,'trucky',job_id,account,
                    driver_id=int(prior['discord_user_id']),
                    mileage_type=previously_credited['mileage_type'],
                    miles=previously_credited['miles'],reason='replayed')
            counts['replayed'] += 1
            continue
        if user is None:
            reason = ('company_not_member' if account not in members else
                      'account_link_pending')
            counts[reason] += 1
            async with pool.acquire() as conn:
                await store_state(conn,'trucky',job_id,account,reason=reason)
            continue
        candidate = vault_candidate(versions, user)
        if candidate is None:
            counts['invalid_or_conflicting_pending'] += 1
            async with pool.acquire() as conn:
                await store_state(conn,'trucky',job_id,account,driver_id=user,
                                  reason='invalid_or_conflicting_pending')
            continue
        # Inspect all saved versions, including accounts that no longer have
        # a link; an ambiguous owner/job can never be settled by a new link.
        async with pool.acquire() as conn:
            all_versions = await conn.fetch("""SELECT provider,provider_job_id,provider_account_id,source_kind,evidence
                FROM pending_provider_job_history_v2 WHERE provider='trucky'
                AND provider_job_id=$1 AND source_kind='authenticated_api'""", candidate['provider_job_id'])
            candidate = vault_candidate([dict(v) for v in all_versions], candidate['discord_user_id'])
            if candidate is None:
                counts['invalid_or_conflicting_pending'] += 1
                await store_state(conn,'trucky',job_id,account,
                                  reason='invalid_or_conflicting_pending')
                continue
            outcome = await _settle_candidate(
                conn,candidate,members,alternate_member_ids=alternate_member_ids)
            await store_state(conn,'trucky',job_id,account,
                      driver_id=user,mileage_type=candidate['mileage_type'],
                      miles=candidate['miles'],reason=outcome)
        counts[outcome] += 1
        if outcome.startswith('credited_'):
            credits += 1
            if credits >= 100:
                break
    # Read from committed ledger, never assume previewed/queued miles were paid.
    # Include previously recovered jobs from this day even on subsequent polls.
    async with pool.acquire() as conn:
        paid = await conn.fetch("""
            SELECT mileage_type,COUNT(*)::BIGINT AS jobs,
                   COALESCE(SUM(miles),0) AS miles
            FROM unified_v2_production_credit_ledger
            WHERE provider='trucky'
              AND canonical_credit_key LIKE 'accepted-link-trucky:%'
              AND credited_at >= NOW() - INTERVAL '24 hours'
            GROUP BY mileage_type
        """)
    verified_awards = {
        row['mileage_type']: {'jobs':int(row['jobs']),
                              'miles':str(row['miles'])}
        for row in paid
    }
    return {'status': 'linked_history_processed', 'counts': dict(counts),
            'mileage_awarded': credits > 0,
            'credited_this_run': credits,
            'ledger_awards_last_24h': verified_awards,
            'registration_changed': False,
            'queued_unverified': counts.get('account_link_pending',0)+counts.get('company_not_member',0),
            'roles_changed': False, 'company_mods_unlocked': False,
            'source_link_diagnostics': link_diagnostics}
