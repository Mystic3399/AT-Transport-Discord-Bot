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
                    providers.append({"provider":provider,"account":account,"verified":link["verified"],
                                      "source_counts":[dict(x) for x in source],
                                      "held_jobs":[dict(x) for x in held]})
                reports.append({"driver_number":number,"display_name":member.display_name,
                                "totals":dict(totals),"ledger":[dict(x) for x in ledger],"providers":providers})
    payload=json.dumps(reports,sort_keys=True,default=str)
    if payload != _last_report:
        print("SELECTED MILEAGE AUDIT "+payload,flush=True)
        _last_report=payload
