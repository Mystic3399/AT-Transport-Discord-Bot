"""Read-only company-wide review of effective dual-provider credits.

Select possible duplicates from the existing authoritative source tables,
including departed members. Never grant, deduct, link accounts or change roles.
Only exact same-driver, verified-source, same-game/cargo/route and close
delivery timestamp/distance matches are proposed. Unproven leads are held.
"""
from collections import Counter,defaultdict
from datetime import datetime,timedelta,timezone
from decimal import Decimal,ROUND_FLOOR
import json
import os

_done=False
LIMIT=500
RAW_LIMIT=80

def j(value):
    if isinstance(value,str):
        try:return json.loads(value)
        except ValueError:return {}
    return value or {}

def moment(value):
    try:
        out=datetime.fromisoformat(value.replace('Z','+00:00'))
        return out if out.tzinfo is not None and out<=datetime.now(timezone.utc) else None
    except (AttributeError,ValueError,TypeError):
        return None

def proposal(tb,tr):
    from unified_job_matching_v2 import is_candidate_duplicate
    try:
        if abs(tb['delivered_at']-tr['delivered_at'])>timedelta(seconds=90):
            return None
        if not is_candidate_duplicate(tb,tr,max_minutes=2,max_miles_delta="5"):
            return None
        winner='trucky' if tr['miles']>tb['miles'] else 'trucksbook'
        return dict(tb_id=tb['provider_job_id'],trucky_id=tr['provider_job_id'],winner=winner,
                    tb_miles=str(tb['miles']),trucky_miles=str(tr['miles']),
                    deduction=str(min(tb['miles'],tr['miles'])),
                    time_delta_seconds=abs(tb['delivered_at']-tr['delivered_at']).total_seconds())
    except (ValueError,KeyError,TypeError,ArithmeticError):
        return None

async def inspect_raw(guild,channels,target_id,account,miles,posted,parse,account_id,source_allowed,channel_game,*,return_source=False):
    """Search only the exact owner/provider job in a bounded original-source window."""
    if posted is None:return None
    for channel_id in channels:
        if channels[channel_id] not in ('ets2-logbook','ats-logbook','job-tracker'):continue
        chan=guild.get_channel(channel_id)
        if chan is None:continue
        try:
            async for msg in chan.history(limit=60,after=posted-timedelta(seconds=3),before=posted+timedelta(seconds=3)):
                if not source_allowed(msg.webhook_id) or msg.created_at!=posted:continue
                for embed in msg.embeds:
                    parsed=channel_game(parse(embed),channel_id)
                    if not parsed or parsed.get('job_id')!=target_id:continue
                    if str(account_id(embed.to_dict()))!=str(account):continue
                    if parsed.get('unit')!='mi' or Decimal(str(parsed.get('accepted_distance')))!=miles:continue
                    from world_of_trucks_policy_v2 import classify_event_mileage
                    if classify_event_mileage('trucksbook',parsed.get('statistics')) is None:continue
                    if all(parsed.get(k) for k in ('game','origin','destination','cargo')):
                        if return_source:
                            return dict(message=msg,parsed=parsed,account_id=account_id(embed.to_dict()),
                                        driver_label=(embed.to_dict().get("author") or {}).get("name"))
                        return dict(game=parsed['game'],origin=parsed['origin'],destination=parsed['destination'],cargo=parsed['cargo'])
        except Exception:
            continue
    return None

async def read_only_tb_identity(conn,user,account):
    """Verify stable historical binding without row locks or active-status requirement.

    A formerly active member's independently verified, conflict-free numeric
    binding can prove an old credit. Mere self-entered or routing-only links do
    not prove account ownership and remain held. This SELECT never grants
    membership, changes registration, or locks provider rows.
    """
    if not str(account or "").isascii() or not str(account or "").isdigit() or int(account)<=0:
        return False
    return bool(await conn.fetchval("""
        SELECT NOT EXISTS(SELECT 1 FROM driver_links d WHERE
            (d.discord_user_id=$1 AND d.trucksbook_user_id IS NOT NULL AND d.trucksbook_user_id::text<>$2)
             OR (d.discord_user_id<>$1 AND d.trucksbook_user_id::text=$2))
          AND NOT EXISTS(SELECT 1 FROM unified_provider_links l WHERE l.provider='trucksbook' AND
            ((l.discord_user_id=$1 AND l.provider_account_id<>$2) OR (l.discord_user_id<>$1 AND l.provider_account_id=$2)))
          AND (
            EXISTS(SELECT 1 FROM driver_links d WHERE d.discord_user_id=$1 AND d.trucksbook_user_id::text=$2
               AND d.trucksbook_name<>('__unlinked_driver_'||d.discord_user_id::text||'__'))
            OR EXISTS(SELECT 1 FROM unified_provider_links l WHERE l.discord_user_id=$1
               AND l.provider='trucksbook' AND l.provider_account_id=$2 AND l.verified_at IS NOT NULL)
            OR EXISTS(SELECT 1 FROM unified_provider_claims c WHERE c.discord_user_id=$1
               AND c.provider='trucksbook' AND c.provider_account_id=$2 AND c.status='approved'
               AND c.ownership_confirmed=TRUE AND c.membership_confirmed=TRUE
               AND c.ownership_evidence_kind='trucksbook_staff_reviewed_profile_steam_mapping'
               AND c.reviewed_at IS NOT NULL AND c.reviewed_by IS NOT NULL)
          )
    """,user,str(account)))


async def run(pool,guild,channels,parse,account_id,source_allowed,channel_game,membership):
    global _done
    if _done or os.getenv("AT_V2_COMPANY_DUPLICATE_DRY_RUN")!="YES":return
    from trucky_linked_allocation_v2 import vault_candidate
    async with pool.acquire() as conn:
        async with conn.transaction(readonly=True,isolation="repeatable_read"):
            edges=await conn.fetch("""
            SELECT p.discord_user_id,p.job_id tb_id,p.accepted_distance tb_miles,p.processed_at,
                   c.provider_job_id trucky_id,c.provider_account_id trucky_account,c.miles trucky_miles,
                   c.source_evidence_sha256,c.delivered_at
            FROM processed_jobs p JOIN unified_v2_production_credit_ledger c
              ON c.discord_user_id=p.discord_user_id AND c.provider='trucky' AND c.mileage_type='real'
             AND ABS(p.accepted_distance::numeric-c.miles)<=5
            WHERE LOWER(p.statistics) LIKE 'real%' AND p.accepted_distance>0 AND c.delivered_at IS NOT NULL
              AND (p.processed_at BETWEEN c.delivered_at - INTERVAL '30 minutes' AND c.delivered_at + INTERVAL '30 minutes'
                OR EXISTS(SELECT 1 FROM pending_provider_job_history_v2 h
                  WHERE h.provider='trucksbook' AND h.provider_job_id=p.job_id AND h.source_kind='verified_webhook_source'
                    AND LEFT(h.evidence->>'source_message_at',10) IN (
                      TO_CHAR((c.delivered_at AT TIME ZONE 'UTC')::date,'YYYY-MM-DD'),
                      TO_CHAR((c.delivered_at AT TIME ZONE 'UTC')::date-1,'YYYY-MM-DD'),
                      TO_CHAR((c.delivered_at AT TIME ZONE 'UTC')::date+1,'YYYY-MM-DD'))))
              AND NOT EXISTS(SELECT 1 FROM automatic_linked_journey_pairs_v2 p2
                  WHERE p2.trucksbook_job_id=p.job_id OR p2.trucky_job_id=c.provider_job_id)
              AND NOT EXISTS(SELECT 1 FROM unified_v2_production_mileage_decisions d
                WHERE d.discord_user_id=p.discord_user_id AND d.decision='duplicate_provider_job'
                  AND ((d.provider='trucksbook' AND d.provider_job_id=p.job_id)
                       OR (d.provider='trucky' AND d.provider_job_id=c.provider_job_id)))
            ORDER BY p.discord_user_id,c.delivered_at,p.job_id LIMIT $1
            """,LIMIT+1)
            truncated=len(edges)>LIMIT;edges=[dict(r) for r in edges[:LIMIT]]
            all_ids=list({r['tb_id'] for r in edges}|{r['trucky_id'] for r in edges})
            vault=await conn.fetch("""SELECT provider,provider_job_id,provider_account_id,source_kind,payload_sha256,evidence
               FROM pending_provider_job_history_v2 WHERE provider_job_id=ANY($1::text[])
                 AND source_kind IN ('verified_webhook_source','authenticated_api') ORDER BY provider,provider_job_id,payload_sha256""",all_ids)
            by_key=defaultdict(list)
            for v in vault:by_key[(v['provider'],v['provider_job_id'])].append(dict(v))
            identity={}
            for edge in edges:
                uid=edge['discord_user_id']
                for v in by_key[('trucksbook',edge['tb_id'])]:
                    account=v['provider_account_id']
                    key=(uid,account)
                    if key not in identity:
                        identity[key]=await read_only_tb_identity(conn,uid,account)
            balances={}
            for uid in {e['discord_user_id'] for e in edges}:
                row=await conn.fetchrow("""SELECT p.real_miles,b.trucksbook_real_miles baseline,t.combined_real_miles trucky_real,
                    t.trucky_race_miles AS race FROM driver_progress p
                    LEFT JOIN unified_v2_production_mileage_baselines b USING(discord_user_id)
                    LEFT JOIN unified_v2_production_mileage_totals t USING(discord_user_id)
                    WHERE p.discord_user_id=$1""",uid)
                balances[uid]=dict(row) if row else {}
    # No transaction or database writes during bounded Discord history reads.
    reasons=Counter();possible=[];hits=[];raw_checked=0
    for edge in edges:
        uid=edge['discord_user_id'];tb_id=edge['tb_id'];tr_id=edge['trucky_id']
        candidate=vault_candidate(by_key[('trucky',tr_id)],uid)
        if (not candidate or candidate['mileage_type']!='real' or candidate['miles']!=edge['trucky_miles'] or candidate['source_sha256']!=edge['source_evidence_sha256'] or candidate['provider_account_id']!=edge['trucky_account'] or candidate['delivered_at']!=edge['delivered_at']):
            if abs(edge['processed_at']-edge['delivered_at'])<=timedelta(seconds=90):possible.append((tb_id,tr_id))
            reasons['trucky_evidence_mismatch']+=1;continue
        observed=by_key[('trucksbook',tb_id)]
        if not observed:
            # Processing time is not enough to establish a delivery but a
            # close credit remains a lead, not a proof of independence.
            if abs(edge['processed_at']-candidate['delivered_at'])<=timedelta(seconds=90):
                possible.append((tb_id,tr_id));reasons['missing_tb_source']+=1
            continue
        accounts={v['provider_account_id'] for v in observed}
        times={moment(j(v['evidence']).get('source_message_at')) for v in observed}
        near=[t for t in times if t is not None and abs(t-candidate['delivered_at'])<=timedelta(seconds=90)]
        if not near:
            if None in times and abs(edge['processed_at']-candidate['delivered_at'])<=timedelta(seconds=90):
                possible.append((tb_id,tr_id));reasons['missing_tb_time']+=1
            continue
        possible.append((tb_id,tr_id))
        if len(accounts)!=1 or len(times)!=1 or None in times:
            reasons['conflicting_tb_history']+=1;continue
        account=next(iter(accounts))
        if not identity.get((uid,account)):
            reasons['unverified_tb_identity']+=1;continue
        exact=[];invalid=False
        from world_of_trucks_policy_v2 import classify_event_mileage
        for v in observed:
            data=j(v['evidence'])
            if data.get('unit')!='mi' or data.get('distance')!=edge['tb_miles'] or classify_event_mileage('trucksbook',data.get('stats_type')) is None:
                invalid=True;break
            if all(data.get(k) for k in ('game','origin','destination','cargo')):
                exact.append({k:data[k] for k in ('game','origin','destination','cargo')})
        if invalid:
            reasons['invalid_tb_source']+=1;continue
        raw=False
        if not exact and raw_checked<RAW_LIMIT:
            raw_checked+=1
            recovered=await inspect_raw(guild,channels,tb_id,account,Decimal(edge['tb_miles']),near[0],parse,account_id,source_allowed,channel_game)
            if recovered:
                exact=[recovered];raw=True
        if not exact:
            reasons['missing_route_evidence']+=1;continue
        # Source versions may be partial, but contradictory full versions
        # cannot prove a correction.
        incoming=dict(candidate,metadata=candidate.get('job_metadata'))
        results=[proposal(dict(provider='trucksbook',provider_job_id=tb_id,discord_user_id=uid,
                      mileage_type='real',miles=Decimal(edge['tb_miles']),metadata=m,delivered_at=near[0]),incoming) for m in exact]
        if not all(results):
            reasons['distinct_or_conflicting_route']+=1;continue
        hit=results[0]
        hit.update(uid=uid,raw_source_reread=raw)
        hits.append(hit)
    tb_counts=Counter(tb for tb,_ in possible);tr_counts=Counter(tr for _,tr in possible)
    # Ambiguous alternative possibilities remain holds even if one match has
    # complete metadata, unless independent evidence narrows the exact pair.
    proven=[h for h in hits if tb_counts[h['tb_id']]==1 and tr_counts[h['trucky_id']]==1]
    reasons['ambiguous_pair']+=len(hits)-len(proven)
    report=[]
    accepted=[]
    total=Decimal(0)
    for n,uid in enumerate(sorted({h['uid'] for h in proven}),1):
        subject=[h for h in proven if h['uid']==uid]
        status=membership.get(uid,{}).get('company')
        if not guild.get_member(uid) or status=='Former company driver':
            group='former_or_departed'
        elif status=='Active company driver':
            group='current'
        else:
            group='membership_unconfirmed'
        before=balances.get(uid,{})
        try:
            baseline=Decimal(str(before['baseline']));ledger=Decimal(str(before['trucky_real']))
            profile=Decimal(str(before['real_miles']))
            if baseline+ledger.to_integral_value(rounding=ROUND_FLOOR)!=profile:raise ValueError()
            tb_removed=sum((Decimal(h['tb_miles']) for h in subject if h['winner']=='trucky'),Decimal(0))
            tr_removed=sum((Decimal(h['trucky_miles']) for h in subject if h['winner']=='trucksbook'),Decimal(0))
            if tb_removed>baseline or tr_removed>ledger:raise ValueError()
        except (ValueError,KeyError,ArithmeticError):
            reasons['balance_inconsistent']+=len(subject);continue
        deduction=tb_removed+tr_removed
        exact_after=baseline+ledger-deduction
        accepted.extend(subject);total+=deduction
        report.append(dict(subject=n,status=group,pairs=[{k:v for k,v in h.items() if k!='uid'} for h in subject],
             deduction=str(deduction),before=before,projected_exact_real=str(exact_after),
             projected_display_real=int(exact_after.to_integral_value(rounding=ROUND_FLOOR))))
    print('COMPANY DUPLICATE DRY RUN '+json.dumps(dict(candidate_edges=len(edges),truncated=truncated,
        plausible_pairs=len(possible),proven_pairs=len(accepted),affected_subjects=len(report),
        raw_source_windows_checked=raw_checked,held_reasons=dict(reasons),
        exact_deduction=str(total),subjects=report,credits_changed=False),default=str,sort_keys=True),flush=True)
    _done=True
