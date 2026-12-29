"""Read-only independent provider cards; source rows never award Combined miles."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal,InvalidOperation,ROUND_CEILING
from io import BytesIO
from pathlib import Path
import json,os
from PIL import Image,ImageDraw,ImageFont,ImageOps
from career_details import delivery
from trucky_linked_allocation_v2 import vault_candidate
SOURCES={'combined':('Combined','#00D8FF'),'trucksbook':('TrucksBook','#67A8FF'),'trucky':('Trucky','#FF7859'),'haulmp':('HaulMP','#39DCAB')}
ROOT=Path(__file__).resolve().parent
TB_TRACKING_LINKED='A&T tracking linked'
SCHEMA="""CREATE TABLE IF NOT EXISTS driver_haulmp_intent (
 discord_user_id BIGINT PRIMARY KEY,verification_channel_id BIGINT NOT NULL,
 requested_haulmp_id TEXT,requested_haulmp_handle TEXT,requested_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE driver_haulmp_intent ADD COLUMN IF NOT EXISTS requested_haulmp_id TEXT;
ALTER TABLE driver_haulmp_intent ADD COLUMN IF NOT EXISTS requested_haulmp_handle TEXT;
ALTER TABLE driver_haulmp_intent ADD COLUMN IF NOT EXISTS roster_membership_checked_at TIMESTAMPTZ;
"""
def enabled(env=None):
    return (os.environ if env is None else env).get('AT_PROVIDER_CARDS_ENABLED')=='YES'

def haulmp_public_report_enabled(env=None):
    return (os.environ if env is None else env).get('AT_HAULMP_PUBLIC_REPORT_ENABLED')=='YES'

def haulmp_public_reporting_active():
    """UI availability describes an enabled on-demand feed, not a fresh fetch."""
    return enabled() and haulmp_public_report_enabled()

def haulmp_membership_confirmation():
    if haulmp_public_reporting_active():
        return ('✅ A&T HaulMP membership confirmed. Public mileage reporting is active on your Tacho Card. '
                'Verified mileage credit requires a secure account link.')
    return '✅ A&T HaulMP membership confirmed. Mileage tracking will activate once a secure account-linking API is available.'

def haulmp_reporting_summary():
    if haulmp_public_reporting_active():
        return ('Public mileage report: Available on !profile for a unique roster match when the feed is available.',
                'Verified mileage credit: Pending secure account link.')
    return ('Mileage tracking: Not connected (secure API unavailable).',)


async def haulmp_public_claim(conn,user):
    """Read only the current exact roster-checked claim, never infer ownership.

    Conflicting local claims are suppressed even if the other claim is in a
    closed historical room. No user can present another member's public total
    as a uniquely matched account when multiple local claims exist.
    """
    if not haulmp_public_report_enabled():return None
    row=await conn.fetchrow("""SELECT h.requested_haulmp_id,h.requested_haulmp_handle
        FROM driver_haulmp_intent h JOIN unified_registration_sessions s USING(discord_user_id)
          JOIN unified_driver_profiles p USING(discord_user_id)
        WHERE h.discord_user_id=$1 AND s.status<>'cancelled' AND p.status<>'suspended'
          AND h.verification_channel_id=s.verification_channel_id
          AND h.roster_membership_checked_at IS NOT NULL
          AND h.requested_haulmp_id IS NOT NULL AND h.requested_haulmp_handle IS NOT NULL
          AND NOT EXISTS(SELECT 1 FROM driver_haulmp_intent other
             WHERE other.discord_user_id<>h.discord_user_id
               AND LOWER(other.requested_haulmp_id)=LOWER(h.requested_haulmp_id))""",user)
    return (row['requested_haulmp_id'],row['requested_haulmp_handle']) if row else None

async def attach_haulmp_public_report(record,claim,*,pool=None,user=None):
    """Presentation only; separate field, never source history or canonical miles."""
    if not haulmp_public_report_enabled() or claim is None:return
    import haulmp_public_roster
    try:
        report=await haulmp_public_roster.public_report(*claim)
        if report.status not in ('fresh','stale','unavailable'):return
        # Network work has completed outside the database transaction. Recheck
        # the current exact unique claim before rendering; a competing local
        # claim/session change during a cache refresh suppresses display.
        if pool is not None:
            async with pool.acquire() as conn:
                if await haulmp_public_claim(conn,user)!=claim:return
        # A canonical, unique roster handle may be displayed alongside the
        # pending ownership label; it never grants verified credit.
        if 'connections' in record:
            record.setdefault('connection_names',{})['HaulMP']=claim[1]
        else:
            record['name']=claim[1]
        record['haulmp_public_report']={'miles':report.miles,'checked_at':report.checked_at,'status':report.status}
        if 'note' in record and report.status in ('fresh','stale') and report.miles is not None:
            record['note']='HaulMP public roster total; ownership and company/lifetime scope unverified. Display only — not credited.'
    except Exception as error:
        print(f'HAULMP PUBLIC REPORT UNAVAILABLE: {type(error).__name__}',flush=True)

async def request_haulmp(pool,user,channel,membership):
    from haulmp_public_roster import MembershipMatch
    # Never record bare requests or self-claimed stable IDs. The read-only
    # roster lookup is a membership finding only, not an ownership assertion.
    if not isinstance(membership,MembershipMatch) or membership.status!='found' or not membership.stable_id or not membership.handle:return False
    async with pool.acquire() as conn:
        async with conn.transaction():
            session=await conn.fetchrow("SELECT status,verification_channel_id FROM unified_registration_sessions WHERE discord_user_id=$1 FOR UPDATE",user)
            if not session or session['status']=='cancelled' or session['verification_channel_id']!=channel:return False
            if not await conn.fetchval("SELECT EXISTS(SELECT 1 FROM unified_steam_links WHERE discord_user_id=$1 AND verified_at IS NOT NULL)",user):return False
            import onboarding_sequence
            if not await onboarding_sequence.locked_provider_stage_allowed(conn,user,channel,'haulmp'):return False
            # Never overwrite an independently reviewed account with a public
            # username claim; public membership is not ownership proof.
            if await conn.fetchval("SELECT EXISTS(SELECT 1 FROM driver_haulmp_staff_review WHERE discord_user_id=$1 AND haulmp_id<>$2)",user,membership.stable_id):return False
            await conn.execute("""INSERT INTO driver_haulmp_intent(discord_user_id,verification_channel_id,requested_haulmp_id,requested_haulmp_handle,roster_membership_checked_at)
              VALUES($1,$2,$3,$4,NOW()) ON CONFLICT(discord_user_id) DO UPDATE SET verification_channel_id=EXCLUDED.verification_channel_id,
              requested_haulmp_id=EXCLUDED.requested_haulmp_id,requested_haulmp_handle=EXCLUDED.requested_haulmp_handle,
              roster_membership_checked_at=NOW(),requested_at=NOW()""",user,channel,membership.stable_id,membership.handle)
    return True

async def haulmp_requested(conn,user):
    if not await conn.fetchval("SELECT to_regclass('driver_haulmp_intent')"):return False
    return bool(await conn.fetchval("""SELECT EXISTS(SELECT 1 FROM driver_haulmp_intent h
      JOIN unified_registration_sessions s USING(discord_user_id) WHERE h.discord_user_id=$1 AND s.status<>'cancelled'
      AND h.verification_channel_id=s.verification_channel_id
      AND (h.roster_membership_checked_at IS NOT NULL OR EXISTS(SELECT 1 FROM driver_haulmp_staff_review v
          WHERE v.discord_user_id=h.discord_user_id AND v.haulmp_id=h.requested_haulmp_id)))""",user))

async def accounts(conn,user):
    # Evidence gates match the verified ownership model rather than a cosmetic tick.
    rows=await conn.fetch("""SELECT l.provider,l.provider_account_id,l.provider_display_name,
      (l.verified_at IS NOT NULL AND EXISTS(SELECT 1 FROM unified_provider_claims c
      JOIN unified_steam_links s ON s.discord_user_id=c.discord_user_id AND s.verified_at IS NOT NULL
      WHERE c.discord_user_id=l.discord_user_id AND c.provider=l.provider AND c.provider_account_id=l.provider_account_id
      AND c.status='approved' AND c.ownership_confirmed AND c.membership_confirmed AND c.ownership_evidence_sha256 IS NOT NULL
      AND (c.expires_at IS NULL OR c.expires_at>NOW())
      AND ((l.provider='trucky' AND c.ownership_evidence_kind='trucky_signed_job_steam_match')
        OR(l.provider='trucksbook' AND c.ownership_evidence_kind='trucksbook_staff_reviewed_profile_steam_mapping'
          AND c.reviewed_by IS NOT NULL AND c.reviewed_at IS NOT NULL)))) AS verified
      FROM unified_provider_links l WHERE l.discord_user_id=$1""",user)
    result={p:{'status':'Not linked','id':None,'name':None} for p in SOURCES if p!='combined'}
    for r in rows:
        if r['provider'] in result:
            result[r['provider']]={'status':'Verified' if r['verified'] else 'Linked — verification pending',
             'id':r['provider_account_id'],'name':r['provider_display_name']}
    claims=await conn.fetch("""SELECT provider,provider_account_id,provider_display_name FROM unified_provider_claims
      WHERE discord_user_id=$1 AND status<>'rejected'""",user)
    for r in claims:
        if r['provider'] in result and result[r['provider']]['id'] is None:
            result[r['provider']]={'status':'Pending verification','id':r['provider_account_id'],'name':r['provider_display_name']}
    # Existing company-confirmed tracking is not independent provider identity
    # proof. Preserve it as a distinct status and never promote a bare claim.
    if result['trucksbook']['status']!='Verified':
        from completed_onboarding_tb_credit import completed_owner
        confirmed=await completed_owner(conn,user=user,readonly=True)
        legacy=await conn.fetchrow("""SELECT d.trucksbook_user_id::text AS account,d.trucksbook_name AS name
          FROM driver_links d WHERE d.discord_user_id=$1 AND d.trucksbook_user_id>0
          AND d.trucksbook_name<>('__unlinked_driver_'||d.discord_user_id::text||'__')
          AND NOT EXISTS(SELECT 1 FROM unified_driver_profiles p WHERE p.discord_user_id=$1 AND p.status='suspended')
          AND NOT EXISTS(SELECT 1 FROM driver_links o WHERE o.discord_user_id<>$1 AND o.trucksbook_user_id=d.trucksbook_user_id)
          AND NOT EXISTS(SELECT 1 FROM unified_provider_links l WHERE l.provider='trucksbook' AND
            ((l.discord_user_id=$1 AND l.provider_account_id<>d.trucksbook_user_id::text)
            OR (l.discord_user_id<>$1 AND l.provider_account_id=d.trucksbook_user_id::text)))
          AND NOT EXISTS(SELECT 1 FROM unified_provider_claims c WHERE c.provider='trucksbook'
            AND c.status IN ('approved','pending') AND
            ((c.discord_user_id=$1 AND c.provider_account_id<>d.trucksbook_user_id::text)
            OR (c.discord_user_id<>$1 AND c.provider_account_id=d.trucksbook_user_id::text)))""",user)
        account=confirmed['provider_account_id'] if confirmed else legacy['account'] if legacy else None
        if account and result['trucksbook']['id'] in (None,account):
            result['trucksbook']={'status':TB_TRACKING_LINKED,'id':account,
                 'name':result['trucksbook']['name'] or (legacy['name'] if legacy else None)}
    if await haulmp_requested(conn,user):
        result['haulmp']['status']='Selected — review pending'
        import haulmp_link_review as review
        if review.enabled():
            channel=await conn.fetchval('SELECT verification_channel_id FROM unified_registration_sessions WHERE discord_user_id=$1',user)
            if channel and await review.confirmable(conn,user,channel):result['haulmp']['status']='Verified'
    return result

def default_source(status):
    # A second selected/pending provider is still a connection the driver
    # needs to see. Do not hide it by defaulting to the single verified source.
    linked=[p for p,a in status.items() if a['status']!='Not linked']
    return linked[0] if len(linked)==1 else 'combined'

def project(rows):
    grouped=defaultdict(list)
    for row in rows:grouped[str(row['job_id'])].append(row)
    accepted=[]
    for versions in grouped.values():
        try:
            facts={(r['mileage_type'],Decimal(str(r['miles']))) for r in versions}
            if len(facts)!=1:continue
            kind,n=next(iter(facts))
            if kind not in ('real','race') or not n.is_finite() or n<=0:continue
        except (InvalidOperation,ValueError,TypeError):continue
        accepted.append(versions[0])
    accepted.sort(key=lambda r:r['delivered_at'].isoformat() if r.get('delivered_at') else '',reverse=True)
    return dict(real=sum((Decimal(str(r['miles'])) for r in accepted if r['mileage_type']=='real'),Decimal(0)),
     race=sum((Decimal(str(r['miles'])) for r in accepted if r['mileage_type']=='race'),Decimal(0)),
     jobs=len(accepted),history=[delivery(dict(r)) for r in accepted[:25]])

def unpack(value):
    if isinstance(value,str):
        try:return json.loads(value)
        except (ValueError,TypeError):return None
    return value

def trusted_tb_source(row,account_id):
    raw=row.get('source_history');history=unpack(raw)
    if raw is not None and history is None:return False
    if not history:return row.get('event_account')==account_id
    if not isinstance(history,list):return False
    from world_of_trucks_policy_v2 import classify_event_mileage,exceeds_mileage_speed_limit
    ids=set()
    try:
        for item in history:
            if not isinstance(item,dict):return False
            if item.get('account_id') is not None:ids.add(item['account_id'])
            if item.get('unit')!='mi' or classify_event_mileage('trucksbook',item.get('stats_type')) is None or exceeds_mileage_speed_limit(item.get('max_speed'),item.get('max_speed_unit')) or type(item.get('distance')) is not int or Decimal(item['distance'])!=Decimal(str(row['miles'])):return False
        return ids=={account_id} and row.get('event_account') in (None,account_id)
    except (TypeError,ValueError,InvalidOperation,KeyError):return False

def archived_trucky_rows(archives,user,account_id):
    results=[]
    for archive in archives:
        originals=unpack(archive.get('original_legs'))
        if not isinstance(originals,list):continue
        for leg in originals:
            if not isinstance(leg,dict):continue
            original=unpack(leg.get('trucky_original_json'));obs=unpack(leg.get('trucky_source'))
            if not isinstance(original,dict) or not isinstance(obs,list):continue
            if original.get('provider')!='trucky' or str(original.get('discord_user_id'))!=str(user) or original.get('provider_account_id')!=account_id:continue
            try:
                c=vault_candidate(obs,user)
                if not c or c['provider_account_id']!=account_id or c['provider_job_id']!=original['provider_job_id']:continue
                if c['source_sha256']!=original['source_evidence_sha256'] or c['mileage_type']!=original['mileage_type'] or c['miles']!=Decimal(str(original['miles'])):continue
                at=datetime.fromisoformat(original['delivered_at']) if isinstance(original.get('delivered_at'),str) else original.get('delivered_at')
                if at!=c.get('delivered_at'):continue
                results.append(dict(provider='trucky',job_id=c['provider_job_id'],mileage_type=c['mileage_type'],miles=c['miles'],delivered_at=c['delivered_at'],source_payload={'job_metadata':c.get('job_metadata',{})}))
            except (ValueError,TypeError,KeyError,InvalidOperation):continue
    return results

async def historical_link_allowed(conn,user,source,account_id):
    """Current linked account + verified Steam, never bare or conflicting claims."""
    if source not in ('trucksbook','trucky') or not isinstance(account_id,str) or not account_id.isascii() or not account_id.isdecimal() or int(account_id)<=0:
        return False
    return bool(await conn.fetchval("""SELECT EXISTS(
        SELECT 1 FROM unified_provider_links l JOIN unified_steam_links s USING(discord_user_id)
        JOIN unified_driver_profiles p USING(discord_user_id)
        WHERE l.discord_user_id=$1 AND l.provider=$2 AND l.provider_account_id=$3
          AND s.verified_at IS NOT NULL AND p.status<>'suspended'
          AND NOT EXISTS(SELECT 1 FROM unified_provider_claims c WHERE c.provider=$2
             AND c.provider_account_id=$3 AND c.discord_user_id<>$1 AND c.status IN ('pending','approved')))""",user,source,account_id))


async def historical_relink_cutoff(conn,user,source,account_id):
    """Exact prior same-Steam/account evidence; display-only, never ownership reapproval."""
    return await conn.fetchval("""SELECT MAX(a.created_at) FROM driver_account_unlink_audit a
      JOIN unified_steam_links s ON s.discord_user_id=a.discord_user_id
      WHERE a.discord_user_id=$1 AND $2=ANY(a.providers)
      AND s.verified_at IS NOT NULL AND a.before_state->'steam'->>'steam_id64'=s.steam_id64
      AND a.before_state->'steam'->>'verified_at' IS NOT NULL
      AND (
        ($2='trucksbook' AND a.before_state->'legacy'->>'trucksbook_user_id'=$3
          AND a.before_state->'legacy'->>'trucksbook_name' NOT LIKE '__unlinked_driver_%')
        OR EXISTS(SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(a.before_state->'links')='array'
                    THEN a.before_state->'links' ELSE '[]'::jsonb END) l
          WHERE l->>'provider'=$2 AND l->>'provider_account_id'=$3 AND l->>'verified_at' IS NOT NULL
          AND EXISTS(SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(a.before_state->'claims')='array'
                     THEN a.before_state->'claims' ELSE '[]'::jsonb END) c
            WHERE c->>'provider'=$2 AND c->>'provider_account_id'=$3 AND c->>'status'='approved'
             AND c->>'membership_confirmed'='true' AND c->>'ownership_confirmed'='true'
             AND c->>'ownership_evidence_sha256' IS NOT NULL
             AND (($2='trucky' AND c->>'ownership_evidence_kind'='trucky_signed_job_steam_match')
               OR ($2='trucksbook' AND c->>'ownership_evidence_kind'='trucksbook_staff_reviewed_profile_steam_mapping'
                 AND c->>'reviewed_by' IS NOT NULL AND c->>'reviewed_at' IS NOT NULL)))))""",user,source,account_id)


def _before_cutoff(when,cutoff):
    try:return when is not None and cutoff is not None and when<=cutoff
    except TypeError:return False


def retained_tb_rows(rows,user,account_id,cutoff):
    """Exact own credited jobs, plus source-unknown legacy credits only with prior identity proof."""
    own=[]
    for r in rows:
        row=dict(r)
        if row.get('discord_user_id')!=user:continue
        if trusted_tb_source(row,account_id):own.append(row);continue
        # No conflicting identity, malformed evidence or route information
        # may be attributed to this account. Historical A&T credits lacking
        # account evidence may show their own distance only.
        if not _before_cutoff(row.get('delivered_at'),cutoff) or row.get('event_account') is not None:continue
        raw=row.get('source_history')
        history=unpack(raw)
        if raw is not None and (not isinstance(history,list) or any(not isinstance(x,dict) or x.get('account_id') is not None for x in history)):continue
        row['source_payload']=None;row['source_history']=None;row['event_account']=None
        own.append(row)
    return own


async def source_record(conn,user,source,status):
    account=status[source]
    if source=='haulmp':
        report_enabled=account['status']=='Selected — review pending' and haulmp_public_reporting_active()
        note=('A&T roster member confirmed. Public mileage report unavailable or unmatched. Verified mileage credit pending secure account link.'
              if report_enabled else 'A&T roster member confirmed. Mileage tracking: Not connected (secure API unavailable). Miles Driven only; no Real/Race distinction.'
              if account['status']=='Selected — review pending' else 'Miles Driven only; no Real/Race distinction. Verified HaulMP tracking scope is unavailable.')
        return {**account,'mileage':None,'note':note,'haulmp_public_reporting_active':report_enabled}
    historical=account['status']=='Linked — verification pending' and await historical_link_allowed(conn,user,source,account['id'])
    if account['status']!='Verified' and not (source=='trucksbook' and account['status']==TB_TRACKING_LINKED) and not historical:return {**account,'mileage':None,'note':'Mileage withheld pending independent ownership and membership verification.'}
    cutoff=await historical_relink_cutoff(conn,user,source,account['id']) if historical else None
    if source=='trucksbook':
        rows=await conn.fetch("""SELECT 'trucksbook' AS provider,p.job_id,p.discord_user_id,p.accepted_distance AS miles,
        'real' AS mileage_type,p.processed_at AS delivered_at,e.source_payload,e.provider_account_id AS event_account,history.source_history
        FROM processed_jobs p LEFT JOIN unified_provider_job_events e ON e.provider='trucksbook' AND e.provider_job_id=p.job_id AND e.discord_user_id=p.discord_user_id
        LEFT JOIN LATERAL (SELECT jsonb_agg(jsonb_build_object('account_id',h.provider_account_id,'distance',h.evidence->'distance','unit',h.evidence->'unit',
         'stats_type',h.evidence->'stats_type','max_speed',h.evidence->'max_speed','max_speed_unit',h.evidence->'max_speed_unit','origin',h.evidence->'origin',
         'destination',h.evidence->'destination','game',h.evidence->'game','cargo',h.evidence->'cargo')) source_history
         FROM pending_provider_job_history_v2 h WHERE h.provider='trucksbook' AND h.provider_job_id=p.job_id AND h.source_kind='verified_webhook_source') history ON TRUE
        WHERE p.discord_user_id=$1 AND p.accepted_distance>0 AND LOWER(p.statistics) LIKE 'real%'""",user)
        if historical:
            result=project(retained_tb_rows(rows,user,account['id'],cutoff))
            return {**account,'mileage':result if result['jobs'] else None,'scope':'historical_source',
                    'note':'Previously recorded A&T TrucksBook history; current source ownership and new mileage verification remain separate.' if result['jobs'] else 'No previously confirmed source jobs found for this account.'}
        if account['status']==TB_TRACKING_LINKED:
            # A&T-owned processed_jobs are already credited to this Discord
            # driver, not imported from a claimed external account. Show those
            # accepted amounts without changing the mileage ledger. Never expose
            # uncertain external route/cargo metadata.
            own=[]
            for r in rows:
                row=dict(r)
                if row['discord_user_id']!=user:continue
                if not trusted_tb_source(row,account['id']):
                    row['source_payload']=None
                    row['source_history']=None
                    row['event_account']=None
                own.append(row)
            result=project(own)
            note='A&T credited TrucksBook jobs only; independent provider ownership pending.'
            return {**account,'mileage':result,'scope':'at_credited','note':note}
        result=project([dict(r) for r in rows if trusted_tb_source(dict(r),account['id'])])
        note='Verified accepted Real source records only; historical totals without account evidence excluded.'
    else:
        # Unverified relinks may display already credited exact-account jobs.
        # Retained authenticated receipts are available only with exact prior
        # verified Steam/account evidence and a historical unlink cutoff.
        rows=await conn.fetch("""SELECT provider,provider_job_id,provider_account_id,source_kind,evidence
          FROM pending_provider_job_history_v2 WHERE provider='trucky' AND source_kind='authenticated_api'
          AND provider_job_id IN(SELECT provider_job_id FROM pending_provider_job_history_v2 WHERE provider='trucky'
          AND provider_account_id=$1 AND source_kind='authenticated_api')""",account['id']) if not historical or cutoff is not None else []
        groups=defaultdict(list)
        for r in rows:groups[r['provider_job_id']].append(dict(r))
        valid=[]
        for versions in groups.values():
            c=vault_candidate(versions,user)
            if c and c['provider_account_id']==account['id'] and (not historical or _before_cutoff(c.get('delivered_at'),cutoff)):
                valid.append(dict(provider='trucky',job_id=c['provider_job_id'],mileage_type=c['mileage_type'],miles=c['miles'],delivered_at=c.get('delivered_at'),source_payload={'job_metadata':c.get('job_metadata',{})}))
        credited=await conn.fetch("""SELECT c.provider,c.provider_job_id AS job_id,c.mileage_type,c.miles,c.delivered_at,e.source_payload
          FROM unified_v2_production_credit_ledger c LEFT JOIN unified_provider_job_events e ON e.provider=c.provider
          AND e.provider_job_id=c.provider_job_id AND e.discord_user_id=c.discord_user_id AND e.provider_account_id=c.provider_account_id
          WHERE c.provider='trucky' AND c.discord_user_id=$1 AND c.provider_account_id=$2""",user,account['id'])
        archives=[]
        if await conn.fetchval("SELECT to_regclass('historical_tacho_correction_archive_v1')"):
            archives=await conn.fetch("SELECT original_legs FROM historical_tacho_correction_archive_v1 WHERE discord_user_id=$1",user)
        result=project(valid+[dict(r) for r in credited]+archived_trucky_rows([dict(a) for a in archives],user,account['id']))
        note='Validated retained API and credited source jobs; no historical aggregates.'
    if historical:
        return {**account,'mileage':result if result['jobs'] else None,'scope':'historical_source',
                'note':'Previously recorded Trucky source history; source totals may overlap Combined. Current new mileage verification remains separate.' if result['jobs'] else 'No previously confirmed source jobs found for this account.'}
    return {**account,'mileage':result if result['jobs'] else None,'note':note if result['jobs'] else 'No independently confirmed source jobs available yet.'}

async def connections(conn,user,provider_status,*,discord_connected):
    steam=await conn.fetchrow("SELECT verified_at FROM unified_steam_links WHERE discord_user_id=$1",user)
    if steam and steam['verified_at'] is not None:status='Verified'
    elif steam or await conn.fetchval("""SELECT EXISTS(SELECT 1 FROM unified_steam_auth_states WHERE discord_user_id=$1 AND consumed_at IS NULL AND expires_at>NOW())""",user):status='Pending verification'
    else:status='Not linked'
    return {'Discord':'Connected' if discord_connected else 'Not linked','Steam':status,
        'TrucksBook':provider_status['trucksbook']['status'],'Trucky':provider_status['trucky']['status'],
        'HaulMP':provider_status['haulmp']['status'],'Drivers Hub':'Status unavailable'}

def connection_names(profile,provider_status,discord_username,connection_status):
    """Use the platform's stored display name, never substitute an account ID.

    Connection status is independently preserved. The Drivers Hub name comes
    from the signed, current website profile link, never from a login email.
    """
    result={'Discord':discord_username}
    if connection_status.get('Steam')=='Verified':
        result['Steam']=profile.get('steam_display_name')
    for key,label in (('trucksbook','TrucksBook'),('trucky','Trucky'),('haulmp','HaulMP')):
        account=provider_status.get(key,{})
        if account.get('status') not in (None,'Not linked'):
            result[label]=account.get('name')
    if connection_status.get('Drivers Hub')=='Connected':
        hub=[a for a in profile.get('linked_accounts',[]) if a.get('provider')=='Drivers Hub' and a.get('status')=='Linked']
        if len(hub)==1:
            result['Drivers Hub']=hub[0].get('name')
    return result

def master_record(profile,connection_status,role):
    import tachograph
    from company_mods_eligibility_v2 import COMBINED_REAL_MILES_REQUIRED,TRUCKY_RACE_MILES_REQUIRED
    def miles(value):
        if value is None:return None
        try:
            n=Decimal(str(value));return n if n.is_finite() and n>=0 else None
        except (ValueError,InvalidOperation):return None
    real=miles(profile.get('real_miles'));race=miles(profile.get('trucky_race_miles'))
    qualifying=(real is not None and real>=COMBINED_REAL_MILES_REQUIRED) or (race is not None and race>=TRUCKY_RACE_MILES_REQUIRED)
    return dict(real=real,race=race,haulmp=None,connections=dict(connection_status),role=role,real_rank=tachograph.progression(real),
        haulmp_public_reporting_active=connection_status.get('HaulMP')=='Selected — review pending' and haulmp_public_reporting_active(),
        race_rank=tachograph.progression(race,race=True),eligible_mileage=qualifying,real_target=COMBINED_REAL_MILES_REQUIRED,
        race_target=TRUCKY_RACE_MILES_REQUIRED,real_jobs=profile.get('jobs_completed'),total_jobs=profile.get('total_jobs'))

def render_combined(name,record):
    from edition_showcase import render
    from legacy_cards import output
    return output(render(name,'combined',record))

def render(name,source,record,back=False,page=0):
    from legacy_cards import output,render_history
    if back:return render_history(name,source,record,page)
    from edition_showcase import render as showcase
    return output(showcase(name,source,record))

def render_career(name,profile,prefs,driver_number):
    from legacy_cards import render_career as career
    return career(name,profile,prefs,driver_number)

def history_pages(source,record):
    from legacy_cards import history_pages as pages
    return pages(source,record)
