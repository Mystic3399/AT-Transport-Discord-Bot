"""Exact independently verified additional current-driver correction."""
import os
from decimal import Decimal
from datetime import timedelta

BATCH="company-20261227-one-verified-overlap-68431261-v1"
PAIR=("68431261","28225073",Decimal("418"),Decimal("418.8041835680"))
completed_this_process=False


async def apply(pool,guild,channels,parse,account_id,source_allowed,channel_game,approved):
    if approved!=BATCH or os.getenv("AT_V2_COMPANY_VERIFIED_CORRECTION_APPROVED")!=BATCH:
        return {"status":"approval_missing"}
    from trucky_linked_allocation_v2 import activation_allowed,vault_candidate
    from unified_production_mileage_gate_v2 import read_only_database_fingerprint
    from company_duplicate_dry_run_v1 import read_only_tb_identity,inspect_raw,moment,proposal,j
    from historical_tacho_correction_v1 import _apply_pair_batch
    if not activation_allowed():return {"status":"release_not_approved"}
    tb_id,tr_id,tb_m,tr_m=PAIR
    async with pool.acquire() as conn:
        if await read_only_database_fingerprint(conn)!=os.getenv("AT_V2_LINKED_MILEAGE_DATABASE_SHA256"):
            return {"status":"database_identity_mismatch"}
        async with conn.transaction(readonly=True,isolation="repeatable_read"):
            prior=await conn.fetchval("SELECT EXISTS(SELECT 1 FROM historical_tacho_correction_archive_v1 WHERE batch_id=$1)",BATCH)
            if prior:return {"status":"already_applied"}
            pair=await conn.fetchrow("""SELECT p.discord_user_id,c.provider_account_id trucky_account,c.source_evidence_sha256,c.delivered_at
                FROM processed_jobs p JOIN unified_v2_production_credit_ledger c USING(discord_user_id)
                WHERE p.job_id=$1 AND c.provider='trucky' AND c.provider_job_id=$2 AND LOWER(p.statistics) LIKE 'real%'
                  AND p.accepted_distance=$3 AND c.mileage_type='real' AND c.miles=$4""",tb_id,tr_id,int(tb_m),tr_m)
            if not pair:return {"status":"exact_pair_not_found"}
            user=pair["discord_user_id"]
            if guild.get_member(user) is None:return {"status":"current_member_no_longer_present"}
            history=[dict(r) for r in await conn.fetch("""SELECT provider,provider_job_id,provider_account_id,source_kind,evidence
                FROM pending_provider_job_history_v2 WHERE provider='trucksbook' AND provider_job_id=$1
                  AND source_kind='verified_webhook_source'""",tb_id)]
            accounts={r["provider_account_id"] for r in history}
            times={moment(j(r["evidence"]).get("source_message_at")) for r in history}
            if len(accounts)!=1 or len(times)!=1 or None in times:return {"status":"source_history_conflicts"}
            tb_account=next(iter(accounts));posted=next(iter(times))
            if not await read_only_tb_identity(conn,user,tb_account):return {"status":"tb_identity_no_longer_proven"}
            rows=[dict(r) for r in await conn.fetch("""SELECT provider,provider_job_id,provider_account_id,source_kind,evidence
                FROM pending_provider_job_history_v2 WHERE provider='trucky' AND provider_job_id=$1 AND source_kind='authenticated_api'""",tr_id)]
            candidate=vault_candidate(rows,user)
            if (not candidate or candidate["source_sha256"]!=pair["source_evidence_sha256"] or candidate["provider_account_id"]!=pair["trucky_account"]
                    or candidate["miles"]!=tr_m or candidate["mileage_type"]!="real" or candidate["delivered_at"]!=pair["delivered_at"]):
                return {"status":"trucky_proof_changed"}
    observed=await inspect_raw(guild,channels,tb_id,tb_account,tb_m,posted,parse,account_id,source_allowed,channel_game,return_source=True)
    if not observed:return {"status":"exact_original_webhook_not_available"}
    parsed=observed["parsed"]
    actual=proposal(dict(provider="trucksbook",provider_job_id=tb_id,discord_user_id=user,mileage_type="real",
                 delivered_at=posted,miles=tb_m,metadata={k:parsed[k] for k in ("game","origin","destination","cargo")}),
                 dict(candidate,metadata=candidate["job_metadata"]))
    if not actual or actual["deduction"]!="418" or actual["winner"]!="trucky":
        return {"status":"pair_proof_changed"}
    # Original configured webhook/source identity/time and distance verified.
    # Enrich the existing source vault ONLY; existing worker cannot re-credit
    # this processed TB job.
    from pending_driver_history_v2 import retain_trucksbook_source_observation
    message=observed["message"]
    result=await retain_trucksbook_source_observation(pool,webhook_id=message.webhook_id,guild_id=guild.id,
        expected_guild_id=guild.id,configured_webhook_id=os.getenv("TRUCKSBOOK_WEBHOOK_ID","").strip(),
        configured_webhook_ids=os.getenv("TRUCKSBOOK_HISTORY_WEBHOOK_IDS","").strip(),
        parsed_job=parsed,driver_label=observed["driver_label"],observed_account_id=observed["account_id"],
        source_message_at=message.created_at)
    if result.get("status")!="evidence_retained":return {"status":"source_enrichment_failed"}
    applied=await _apply_pair_batch(pool,user,BATCH,(PAIR,))
    return {**applied,"metadata_enriched":True}
