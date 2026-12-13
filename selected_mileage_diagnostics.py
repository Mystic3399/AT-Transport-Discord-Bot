"""Opt-in, read-only audit of exact Discord driver numbers. Never awards mileage."""
import json
import os
import re

_last_report = None

async def report_selected_drivers(pool, guild):
    global _last_report
    numbers = {x.strip() for x in os.getenv("AT_V2_MILEAGE_DIAGNOSTIC_DRIVERS", "").split(",")
               if re.fullmatch(r"[0-9]{3}", x.strip())}
    if not numbers or len(numbers) > 10:
        return
    # Driver number is for selecting an audit subject only, not linking accounts.
    members = {}
    for member in guild.members:
        match = re.match(r"^\[([0-9]{3})\]", member.display_name)
        if match and match[1] in numbers and not member.bot:
            members.setdefault(match[1], []).append(member)
    reports = []
    async with pool.acquire() as conn:
        async with conn.transaction(readonly=True):
            for number in sorted(numbers):
                matches = members.get(number, [])
                if len(matches) != 1:
                    reports.append({"driver_number": number, "status": "member_not_unique", "matches":len(matches)})
                    continue
                member = matches[0]
                uid = member.id
                links = await conn.fetch("""
                    SELECT provider,provider_account_id,provider_display_name,
                           verified_at IS NOT NULL AS verified
                    FROM unified_provider_links WHERE discord_user_id=$1
                    ORDER BY provider
                """, uid)
                totals = await conn.fetchrow("""
                    SELECT COALESCE((SELECT real_miles FROM driver_progress WHERE discord_user_id=$1),0) AS real_miles,
                           COALESCE((SELECT trucky_race_miles FROM unified_v2_production_mileage_totals WHERE discord_user_id=$1),0) AS race_miles,
                           (SELECT COUNT(*) FROM processed_jobs WHERE discord_user_id=$1 AND LOWER(statistics) LIKE 'real%') AS legacy_real_jobs
                """,uid)
                ledger = await conn.fetch("""
                    SELECT provider,mileage_type,COUNT(*) AS jobs,SUM(miles) AS miles
                    FROM unified_v2_production_credit_ledger
                    WHERE discord_user_id=$1 GROUP BY provider,mileage_type
                """,uid)
                providers = []
                for link in links:
                    provider, account = link["provider"],link["provider_account_id"]
                    source = await conn.fetch("""
                        SELECT LOWER(COALESCE(evidence->>'stats_type','unknown')) AS statistics,
                               COUNT(DISTINCT provider_job_id) AS jobs
                        FROM pending_provider_job_history_v2
                        WHERE provider=$1 AND provider_account_id=$2
                          AND source_kind=CASE WHEN $1='trucky' THEN 'authenticated_api' ELSE 'verified_webhook_source' END
                        GROUP BY 1 ORDER BY 1
                    """,provider,account)
                    held = await conn.fetch("""
                        SELECT provider_job_id,mileage_type,source_miles,reason_code,state
                        FROM automatic_mileage_holding_v2
                        WHERE provider=$1 AND provider_account_id=$2 AND state<>'credited'
                        ORDER BY provider_job_id LIMIT 100
                    """,provider,account)
                    coach_jobs = await conn.fetch("""
                        SELECT h.provider_job_id,
                               ARRAY_AGG(DISTINCT h.evidence->>'stats_type') AS stats,
                               ARRAY_AGG(DISTINCT h.evidence->>'game_id') AS games,
                               ARRAY_AGG(DISTINCT h.evidence->>'max_speed_kmh') AS speeds_kmh,
                               ARRAY_AGG(DISTINCT h.evidence->>'driven_distance_km') AS distances_km,
                               MAX(c.mileage_type) AS credited_type, MAX(c.miles) AS credited_miles,
                               MAX(q.reason_code) AS hold_reason
                        FROM pending_provider_job_history_v2 h
                        LEFT JOIN unified_v2_production_credit_ledger c ON c.provider=h.provider
                          AND c.provider_job_id=h.provider_job_id AND c.discord_user_id=$3
                        LEFT JOIN automatic_mileage_holding_v2 q ON q.provider=h.provider
                          AND q.provider_job_id=h.provider_job_id
                        WHERE h.provider=$1 AND h.provider_account_id=$2
                          AND h.source_kind='authenticated_api'
                          AND h.evidence->>'stats_type' IN ('coaches_race_miles','coaches_real_miles')
                        GROUP BY h.provider_job_id ORDER BY h.provider_job_id LIMIT 100
                    """,provider,account,uid)
                    providers.append({"provider":provider,"account":account,"verified":link["verified"],
                                      "source_counts":[dict(x) for x in source],
                                      "held_jobs":[dict(x) for x in held],
                                      "coach_jobs":[dict(x) for x in coach_jobs]})
                reports.append({"driver_number":number,"display_name":member.display_name,
                                "totals":dict(totals),"ledger":[dict(x) for x in ledger],"providers":providers})
    payload=json.dumps(reports,sort_keys=True,default=str)
    if payload != _last_report:
        print("SELECTED MILEAGE AUDIT "+payload,flush=True)
        _last_report=payload
