"""Exact owner-approved correction for five proven duplicate journeys.

Never delete provider history. Archive the full original active-credit rows and
both provider source observations, then remove the two lower Trucky legs from
the active credit ledger using the existing pair/suppression convention.
The archive is retained for provider-specific source views and reversal.
"""
from decimal import Decimal,ROUND_FLOOR
from datetime import timedelta
import json
import os
import re

BATCH="owner-001-20261227-five-verified-overlaps-v1"
PAIRS=(
    ("69365893","29163004",Decimal("1955"),Decimal("1958.5619979321")),
    ("69348474","29146483",Decimal("2567"),Decimal("2569.3698799014")),
    ("69346116","29142517",Decimal("1987"),Decimal("1987.1450727750")),
    ("69330811","29127628",Decimal("1867"),Decimal("1866.5990614810")),
    ("69328486","29125613",Decimal("954"),Decimal("953.8047800843")),
)
SCHEMA="""
CREATE TABLE IF NOT EXISTS historical_tacho_correction_archive_v1 (
 batch_id TEXT PRIMARY KEY,discord_user_id BIGINT NOT NULL,
 approved_scope TEXT NOT NULL, evidence JSONB NOT NULL,
 before_totals JSONB NOT NULL,after_totals JSONB NOT NULL,
 original_legs JSONB NOT NULL,pair_ids JSONB NOT NULL,
 applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


def unpack(value):
    return json.loads(value) if isinstance(value,str) else value


def encode(value):
    return json.dumps(value,sort_keys=True,default=str)


def projection(before,pairs=PAIRS):
    tb_removed=sum((tb for _,_,tb,tr in pairs if tr>tb),Decimal(0))
    tr_removed=sum((tr for _,_,tb,tr in pairs if tb>=tr),Decimal(0))
    baseline=Decimal(str(before["baseline"]))
    ledger=Decimal(str(before["trucky_real"]))
    real=Decimal(str(before["profile_real"]))
    if baseline+ledger.to_integral_value(rounding=ROUND_FLOOR)!=real:
        raise ValueError("Canonical baseline and ledger disagree with profile")
    if baseline<tb_removed or ledger<tr_removed:
        raise ValueError("Correction exceeds existing balance")
    after=baseline-tb_removed+ledger-tr_removed
    return dict(tb_removed=str(tb_removed),trucky_removed=str(tr_removed),
        exact_real_before=str(baseline+ledger),exact_real_after=str(after),
        real_before=int(real),real_after=int(after.to_integral_value(rounding=ROUND_FLOOR)),
        baseline_after=int(baseline-tb_removed),trucky_real_after=str(ledger-tr_removed),
        race_miles=str(before["race"]),jobs_removed=len(pairs))


def select_proven_tb_source(rows,account,distance,trucky):
    """Require a genuine exact-source observation matching the authenticated trip."""
    from automatic_linked_mileage_v2 import trucksbook_comparison
    from unified_job_matching_v2 import is_candidate_duplicate
    matched=[]
    for r in rows:
        if r["source_kind"]!="verified_webhook_source" or r["provider_account_id"]!=account:
            raise ValueError("TrucksBook source account disagreement")
        ev=unpack(r["evidence"])
        # An older incomplete source version does not contradict a newer,
        # original-source re-read, but a changed time/distance/class never passes.
        if ev.get("unit")!="mi" or Decimal(str(ev.get("distance")))!=distance:
            raise ValueError("TrucksBook source mileage/unit mismatch")
        from world_of_trucks_policy_v2 import classify_event_mileage
        if classify_event_mileage("trucksbook",ev.get("stats_type")) is None:
            raise ValueError("TrucksBook source is not eligible Real")
        if not all(ev.get(k) for k in ("game","origin","destination","cargo")):
            from automatic_mileage_source_recovery_v2 import valid_temporal_trucksbook_observation
            observed=valid_temporal_trucksbook_observation(ev,distance)
            if observed is None or abs(observed-trucky["delivered_at"])>timedelta(seconds=90):
                raise ValueError("Incomplete observation does not match exact delivery time")
            continue
        other=trucksbook_comparison(r["provider_job_id"],trucky["discord_user_id"],ev,distance)
        if abs(other["delivered_at"]-trucky["delivered_at"])>timedelta(seconds=90):
            raise ValueError("Completion timestamps differ")
        if not is_candidate_duplicate(dict(trucky,metadata=trucky["job_metadata"]),other,max_minutes=2,max_miles_delta="5"):
            raise ValueError("Route, cargo, game or distance mismatch")
        matched.append(dict(r))
    if not matched:
        raise ValueError("Missing independently re-read route evidence")
    return matched


async def plan_locked(conn,user,pairs=PAIRS):
    from trucky_linked_allocation_v2 import vault_candidate
    from unified_job_matching_v2 import is_candidate_duplicate
    facts=await conn.fetchrow("""
      SELECT p.real_miles AS profile_real,b.trucksbook_real_miles AS baseline,
             t.combined_real_miles AS trucky_real,t.trucky_race_miles AS race,
             to_jsonb(p) AS profile_row,to_jsonb(b) AS baseline_row,to_jsonb(t) AS totals_row
      FROM driver_progress p JOIN unified_v2_production_mileage_baselines b USING(discord_user_id)
      JOIN unified_v2_production_mileage_totals t USING(discord_user_id)
      WHERE p.discord_user_id=$1 FOR UPDATE OF p,b,t
    """,user)
    if not facts: raise ValueError("Missing canonical owner totals")
    before=dict(facts);after=projection(before,pairs)
    ledger_total=await conn.fetchval("""SELECT COALESCE(SUM(miles),0) FROM unified_v2_production_credit_ledger
       WHERE provider='trucky' AND discord_user_id=$1 AND mileage_type='real'""",user)
    if Decimal(ledger_total)!=Decimal(before["trucky_real"]):
        raise ValueError("Active Real ledger does not reconcile")
    links=await conn.fetch("""SELECT provider,provider_account_id,verified_at IS NOT NULL verified
      FROM unified_provider_links WHERE discord_user_id=$1 AND provider IN ('trucksbook','trucky') FOR SHARE""",user)
    link={r["provider"]:r for r in links}
    if "trucky" not in link or not link["trucky"]["verified"]:
        raise ValueError("Required retained Trucky binding unavailable")
    legacy=await conn.fetchval("SELECT trucksbook_user_id::text FROM driver_links WHERE discord_user_id=$1",user)
    tb_account=link.get("trucksbook",{}).get("provider_account_id") or legacy
    if not tb_account or (legacy and str(legacy)!=str(tb_account)):
        raise ValueError("Required retained TrucksBook binding conflicts or is absent")
    tr_account=link["trucky"]["provider_account_id"]
    proof=[];original=[];loser_ids=[]
    for tb_id,tr_id,tb_m,tr_m in pairs:
        pair=await conn.fetchval("""SELECT EXISTS(SELECT 1 FROM automatic_linked_journey_pairs_v2
          WHERE trucksbook_job_id=$1 OR trucky_job_id=$2)""",tb_id,tr_id)
        suppressed=await conn.fetchval("""SELECT EXISTS(SELECT 1 FROM unified_v2_production_mileage_decisions
          WHERE discord_user_id=$1 AND decision='duplicate_provider_job'
            AND ((provider='trucksbook' AND provider_job_id=$2) OR (provider='trucky' AND provider_job_id=$3)))""",user,tb_id,tr_id)
        if pair or suppressed:raise ValueError("A pair or suppression already exists; refusing a partial correction")
        tb=await conn.fetchrow("""SELECT p.*,to_jsonb(p)::text original_row FROM processed_jobs p
           WHERE job_id=$1 AND discord_user_id=$2 AND LOWER(statistics) LIKE 'real%' FOR UPDATE""",tb_id,user)
        tr=await conn.fetchrow("""SELECT c.*,to_jsonb(c)::text original_row FROM unified_v2_production_credit_ledger c
           WHERE provider='trucky' AND provider_job_id=$1 AND discord_user_id=$2 AND mileage_type='real' FOR UPDATE""",tr_id,user)
        if not tb or not tr or Decimal(tb["accepted_distance"])!=tb_m or Decimal(tr["miles"])!=tr_m or tr["provider_account_id"]!=tr_account:
            raise ValueError("Stored job, mileage, bucket or account changed")
        rows=await conn.fetch("""SELECT provider,provider_job_id,provider_account_id,source_kind,payload_sha256,evidence
           FROM pending_provider_job_history_v2 WHERE provider='trucky' AND provider_job_id=$1 AND source_kind='authenticated_api'
           ORDER BY payload_sha256""",tr_id)
        candidate=vault_candidate([dict(r) for r in rows],user)
        if (not candidate or candidate["provider_account_id"]!=tr_account or candidate["mileage_type"]!="real"
                or candidate["miles"]!=tr_m or candidate["source_sha256"]!=tr["source_evidence_sha256"]
                or candidate["delivered_at"]!=tr["delivered_at"]):
            raise ValueError("Authenticated Trucky evidence no longer matches credit")
        source=await conn.fetch("""SELECT provider,provider_job_id,provider_account_id,source_kind,payload_sha256,evidence
          FROM pending_provider_job_history_v2 WHERE provider='trucksbook' AND provider_job_id=$1 AND source_kind='verified_webhook_source'
          ORDER BY payload_sha256""",tb_id)
        matched=select_proven_tb_source([dict(r) for r in source],tb_account,tb_m,candidate)
        winner="trucky" if tr_m>tb_m else "trucksbook"
        proof.append(dict(tb_id=tb_id,trucky_id=tr_id,winner=winner,
            tb_miles=str(tb_m),trucky_miles=str(tr_m),tb_source_sha256=[r["payload_sha256"] for r in matched],
            trucky_source_sha256=candidate["source_sha256"],route=candidate["job_metadata"],
            delivered_at=candidate["delivered_at"],reason="same verified source route/cargo/game and near-equal distance/time"))
        # Full exact original records (including the archived lower Trucky
        # credit), source observations from both providers and evidence hashes.
        original.append(dict(trucksbook_original_json=tb["original_row"],trucky_original_json=tr["original_row"],
            trucksbook_source=[dict(r) for r in source],trucky_source=[dict(r) for r in rows]))
        if winner=="trucksbook":loser_ids.append(tr_id)
    return before,after,proof,original,loser_ids


async def apply_exact(pool,guild,approved):
    if approved!=BATCH or os.getenv("AT_V2_OWNER_HISTORICAL_CORRECTION_APPROVED")!=BATCH:
        return {"status":"approval_missing"}
    from trucky_linked_allocation_v2 import activation_allowed
    from unified_production_mileage_gate_v2 import read_only_database_fingerprint
    if not activation_allowed():return {"status":"release_not_approved"}
    owners=[m for m in guild.members if not m.bot and re.match(r"^\[001\]",m.display_name)]
    if len(owners)!=1 or owners[0].id!=guild.owner_id:
        return {"status":"owner_not_unique_or_not_guild_owner"}
    user=owners[0].id
    return await _apply_pair_batch(pool,user,BATCH,PAIRS)


async def _apply_pair_batch(pool,user,batch,pairs):
    # Only called by exact-batch, environment-approved entry points.
    from trucky_linked_allocation_v2 import activation_allowed
    from unified_production_mileage_gate_v2 import read_only_database_fingerprint
    if not activation_allowed():return {"status":"release_not_approved"}
    async with pool.acquire() as conn:
        if await read_only_database_fingerprint(conn)!=os.getenv("AT_V2_LINKED_MILEAGE_DATABASE_SHA256"):
            return {"status":"database_identity_mismatch"}
        async with conn.transaction(isolation="serializable"):
            await conn.execute("SELECT pg_advisory_xact_lock($1)",user)
            await conn.execute(SCHEMA)
            prior=await conn.fetchrow("SELECT discord_user_id,after_totals FROM historical_tacho_correction_archive_v1 WHERE batch_id=$1",batch)
            if prior:
                if prior["discord_user_id"]!=user:raise ValueError("Existing correction belongs to another account")
                return {"status":"already_applied","after":unpack(prior["after_totals"])}
            before,after,proof,original,loser_ids=await plan_locked(conn,user,pairs)
            await conn.execute("""INSERT INTO historical_tacho_correction_archive_v1
              (batch_id,discord_user_id,approved_scope,evidence,before_totals,after_totals,original_legs,pair_ids)
              VALUES($1,$2,$3,$4::jsonb,$5::jsonb,$6::jsonb,$7::jsonb,$8::jsonb)""",
              batch,user,batch,encode(proof),encode(before),encode(after),encode(original),encode([(p["tb_id"],p["trucky_id"]) for p in proof]))
            from automatic_linked_mileage_v2 import mark_suppressed
            for item in proof:
                await conn.execute("""INSERT INTO automatic_linked_journey_pairs_v2
                    (trucky_job_id,trucksbook_job_id,discord_user_id,winner,trucky_miles,trucksbook_miles,progression_delivered_at)
                    VALUES($1,$2,$3,$4,$5,$6,NOW())""",item["trucky_id"],item["tb_id"],user,item["winner"],
                    Decimal(item["trucky_miles"]),Decimal(item["tb_miles"]))
                loser="trucksbook" if item["winner"]=="trucky" else "trucky"
                await mark_suppressed(conn,loser,item["tb_id"] if loser=="trucksbook" else item["trucky_id"],user,"superseded_by_higher_real_credit")
            # Move only the two already-archived lower Trucky records out of
            # the active effective ledger. Source vault and audit remain intact.
            moved=await conn.fetch("""DELETE FROM unified_v2_production_credit_ledger
               WHERE provider='trucky' AND discord_user_id=$1 AND mileage_type='real'
                 AND provider_job_id=ANY($2::text[]) RETURNING provider_job_id""",user,loser_ids) if loser_ids else []
            if {r["provider_job_id"] for r in moved}!=set(loser_ids):
                raise ValueError("Exact active ledger exclusions did not complete")
            await conn.execute("""UPDATE unified_v2_production_mileage_baselines SET trucksbook_real_miles=$2
               WHERE discord_user_id=$1""",user,after["baseline_after"])
            await conn.execute("""UPDATE unified_v2_production_mileage_totals SET combined_real_miles=$2,updated_at=NOW()
               WHERE discord_user_id=$1""",user,Decimal(after["trucky_real_after"]))
            await conn.execute("""UPDATE driver_progress SET real_miles=$2,updated_at=NOW()
               WHERE discord_user_id=$1""",user,after["real_after"])
            # A replay or subsequent card publication reads the same effective
            # totals; require it before committing the transaction.
            effective=await conn.fetchval("""SELECT COALESCE(SUM(miles),0) FROM unified_v2_production_credit_ledger
               WHERE discord_user_id=$1 AND provider='trucky' AND mileage_type='real'""",user)
            if Decimal(effective)!=Decimal(after["trucky_real_after"]):
                raise ValueError("Post-correction effective ledger total mismatch")
            return {"status":"applied","after":after,"exact_pairs":len(proof),"archived_lower_trucky":len(moved),"permanent_awards_changed":False}
