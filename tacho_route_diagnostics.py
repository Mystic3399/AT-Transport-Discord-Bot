"""Explicit scoped, read-only Taco Card evidence audit. No credit or role writes."""
from datetime import timedelta
import json
from decimal import Decimal
import re

_done=False
TARGET_MILES={Decimal(1955),Decimal(2567),Decimal(1987),Decimal(1867),Decimal(954)}
TARGET_IDS={"69365893","69348474","69346116","69330811","69328486"}

def _clean(value):
    if isinstance(value,str):
        return value[:180]
    return value

def _json(value):
    if isinstance(value,str):
        try:return json.loads(value)
        except ValueError:return {}
    return value or {}

def _metadata(evidence):
    return {k:_clean(evidence.get(k)) for k in ('origin','destination','game','cargo','stats_type','distance','unit','source_message_at') if evidence.get(k) is not None}

async def report(pool,guild,number,channels,parse,account_id,source_allowed,channel_game=None):
    global _done
    if _done or number != "001":
        return
    members=[m for m in guild.members if not m.bot and re.match(r"^\[001\]",m.display_name)]
    if len(members)!=1:
        print('TACHO ROUTE EVIDENCE AUDIT '+json.dumps({'status':'driver_not_unique'}),flush=True)
        _done=True;return
    uid=members[0].id
    from career_details import CREDITED_SQL,delivery
    async with pool.acquire() as conn:
        async with conn.transaction(readonly=True,isolation='repeatable_read'):
            rows=[dict(r) for r in await conn.fetch(CREDITED_SQL,[uid])]
            all_real=[r for r in rows if r['mileage_type']=='real']
            recent=rows[:12]
            tb=[r for r in recent if r['provider']=='trucksbook' and r['job_id'] in TARGET_IDS and Decimal(str(r['miles'])) in TARGET_MILES]
            ids=[r['job_id'] for r in recent]
            facts=await conn.fetchrow("""SELECT
               (SELECT real_miles FROM driver_progress WHERE discord_user_id=$1) profile_total,
               (SELECT trucksbook_real_miles FROM unified_v2_production_mileage_baselines WHERE discord_user_id=$1) baseline,
               (SELECT trucksbook_user_id IS NOT NULL FROM driver_links WHERE discord_user_id=$1) legacy_numeric,
               (SELECT verified_at IS NOT NULL FROM unified_provider_links WHERE discord_user_id=$1 AND provider='trucksbook') unified_verified,
               (SELECT verified_at IS NOT NULL FROM unified_provider_links WHERE discord_user_id=$1 AND provider='trucky') trucky_verified,
               (SELECT SUM(miles) FROM unified_v2_production_credit_ledger WHERE discord_user_id=$1 AND provider='trucky' AND mileage_type='real') trucky_real_ledger
            """,uid)
            pairs=await conn.fetch("""SELECT trucky_job_id,trucksbook_job_id,winner,trucky_miles,trucksbook_miles
                FROM automatic_linked_journey_pairs_v2 WHERE discord_user_id=$1 AND
                (trucky_job_id=ANY($2::text[]) OR trucksbook_job_id=ANY($2::text[]))""",uid,ids)
            decisions=await conn.fetch("""SELECT provider,provider_job_id,decision,reason_code
                FROM unified_v2_production_mileage_decisions WHERE discord_user_id=$1
                AND provider_job_id=ANY($2::text[]) ORDER BY created_at""",uid,ids)
            records=await conn.fetch("""SELECT h.provider,h.provider_job_id,h.evidence,h.source_kind,
                EXISTS(SELECT 1 FROM unified_provider_links l WHERE l.discord_user_id=$1 AND l.provider=h.provider AND l.provider_account_id=h.provider_account_id) AS linked_account_match,
                EXISTS(SELECT 1 FROM driver_links l WHERE l.discord_user_id=$1 AND h.provider='trucksbook' AND l.trucksbook_user_id::text=h.provider_account_id) AS legacy_account_match
                FROM pending_provider_job_history_v2 h WHERE h.provider_job_id=ANY($2::text[])
                ORDER BY h.provider,h.provider_job_id,h.first_received_at LIMIT 100""",uid,ids)
            sources=[]
            for r in records:
                value=_json(r['evidence'])
                sources.append(dict(provider=r['provider'],id=r['provider_job_id'],source_kind=r['source_kind'],
                    linked_account_match=r['linked_account_match'],legacy_account_match=r['legacy_account_match'],metadata=_metadata(value)))
            candidates=[dict(r) for r in await conn.fetch("""SELECT job_id,source_channel_id,source_message_id,source_delivered_at,
               source_provider_account_id FROM mileage_repair_candidates WHERE discord_user_id=$1 AND job_id=ANY($2::text[])""",uid,[r['job_id'] for r in tb])]
            links=await conn.fetch("""SELECT provider_account_id FROM unified_provider_links WHERE discord_user_id=$1 AND provider='trucksbook'
                 UNION SELECT trucksbook_user_id::text FROM driver_links WHERE discord_user_id=$1 AND trucksbook_user_id IS NOT NULL""",uid)
            accounts={str(x['provider_account_id']) for x in links}
    report_rows=[dict(delivery(r),has_unified_payload=bool(r['source_payload']),history_rows=len(_json(r.get('source_history')))) for r in recent]
    total=sum((Decimal(str(r['miles'])) for r in all_real),Decimal(0))
    print('TACHO ROUTE EVIDENCE AUDIT '+json.dumps({'recent':report_rows,'owner_facts':dict(facts),
        'recorded_real_jobs':len(all_real),'recorded_real_miles':str(total),'recorded_average':str(total/len(all_real)) if all_real else None,
        'pairs':[dict(x) for x in pairs],'decisions':[dict(x) for x in decisions], 'sources':sources},default=str,sort_keys=True),flush=True)
    # Fetch only exact owner deliveries from configured company channels. Never
    # retain another driver's payload or change the source vault.
    target_ids={r['job_id'] for r in tb}
    matched={}
    observations={}
    def inspect(message,channel_id):
        if not source_allowed(message.webhook_id):return
        for embed in message.embeds:
            data=embed.to_dict()
            result=parse(embed)
            if channel_game is not None: result=channel_game(result,channel_id)
            if not result or result.get('job_id') not in target_ids:continue
            provider=account_id(data)
            if str(provider) not in accounts:continue
            credit=next(r for r in tb if r['job_id']==result['job_id'])
            if result.get('unit')!='mi' or Decimal(str(result.get('accepted_distance'))) != Decimal(str(credit['miles'])):
                continue
            from world_of_trucks_policy_v2 import classify_event_mileage
            if classify_event_mileage('trucksbook',result.get('statistics')) is None:
                continue
            # Require original source timestamp to match an already-stored, exact account observation.
            original=[v for v in sources if v['provider']=='trucksbook' and v['id']==result['job_id'] and v['source_kind']=='verified_webhook_source' and v['linked_account_match']]
            from datetime import datetime
            if not original or not any(v['metadata'].get('source_message_at') and datetime.fromisoformat(v['metadata']['source_message_at'])==message.created_at for v in original):continue
            fields=[]
            for field in data.get('fields',[]):
                title=str(field.get('name',''))[:80]
                value=str(field.get('value',''))
                if title.casefold().strip()=="details":
                    value="\n".join(line for line in value.splitlines() if line.split(":",1)[0].strip("* ").casefold() in ("cargo","accepted distance","statistics","game","from","to","origin","destination"))
                allowed=title.casefold().strip().rstrip(':') in ('details','route','journey','from','to','origin','destination','game','cargo','source city','destination city')
                fields.append({'name':title,'value':value[:700] if allowed else None})
            matched[result['job_id']]=dict(id=result['job_id'],created_at=str(message.created_at),
                source_account_match=True,channel_kind=channels[channel_id],fields=fields,parsed=result)
            observations[result['job_id']]=(message,provider,data,result)
    for c in candidates:
        if int(c['source_channel_id']) not in channels:continue
        chan=guild.get_channel(c['source_channel_id'])
        if chan is None:continue
        try:inspect(await chan.fetch_message(c['source_message_id']),c['source_channel_id'])
        except Exception:pass
    for r in tb:
        if r['job_id'] in matched or not r['delivered_at']:continue
        for channel_id in channels:
            chan=guild.get_channel(channel_id)
            if chan is None:continue
            try:
                async for message in chan.history(limit=200,after=r['delivered_at']-timedelta(minutes=25),
                                                  before=r['delivered_at']+timedelta(minutes=25)):
                    inspect(message,channel_id)
            except Exception:continue
            if r['job_id'] in matched:break
    print('TACHO ROUTE RAW SOURCE AUDIT '+json.dumps({'target_ids':sorted(target_ids),'matches':list(matched.values()),
        'unavailable_ids':sorted(target_ids-set(matched))},default=str,sort_keys=True),flush=True)
    # Only opt-in exact owner scope. Append original-source metadata to the
    # verified observation vault, never credit, change totals or pair jobs.
    import os
    if os.getenv("AT_V2_TACHO_ROUTE_ENRICH_EXISTING") == "001":
        from pending_driver_history_v2 import retain_trucksbook_source_observation
        enriched=[]
        for job_id,(message,provider,data,result) in observations.items():
            if not result.get("origin") or not result.get("destination"):
                continue
            observation=await retain_trucksbook_source_observation(
                pool,webhook_id=message.webhook_id,guild_id=guild.id,expected_guild_id=guild.id,
                configured_webhook_id=os.getenv("TRUCKSBOOK_WEBHOOK_ID","").strip(),
                configured_webhook_ids=os.getenv("TRUCKSBOOK_HISTORY_WEBHOOK_IDS","").strip(),
                parsed_job=result,observed_account_id=provider,source_message_at=message.created_at,
                driver_label=(data.get("author") or {}).get("name"))
            if observation.get("status")=="evidence_retained":
                enriched.append(job_id)
        print("TACHO ROUTE EVIDENCE ENRICHED "+json.dumps({"jobs":sorted(enriched),"mileage_awarded":False}),flush=True)
    _done=True
