"""Gated staff-review draft. A public HaulMP ID or SDK UUID is not ownership proof.

Disabled by default. Accept only independent evidence plus current pinned
company roster from a trusted management entry point, never applicant claims.
"""
from datetime import datetime,timezone,timedelta
import os,re
from haulmp_public_roster import Snapshot

SCHEMA="""
ALTER TABLE driver_haulmp_intent ADD COLUMN IF NOT EXISTS requested_haulmp_id TEXT;
ALTER TABLE driver_haulmp_intent ADD COLUMN IF NOT EXISTS requested_haulmp_handle TEXT;
CREATE TABLE IF NOT EXISTS driver_haulmp_staff_review (
 discord_user_id BIGINT PRIMARY KEY,
 verification_channel_id BIGINT NOT NULL,
 steam_id64 TEXT NOT NULL,
 haulmp_id TEXT NOT NULL UNIQUE,
 company_id TEXT NOT NULL,
 reviewer_discord_id BIGINT NOT NULL,
 evidence_sha256 TEXT NOT NULL CHECK(evidence_sha256 ~ '^[0-9a-f]{64}$'),
 evidence_kind TEXT NOT NULL CHECK(evidence_kind='staff_observed_signed_in_haulmp_and_matching_steam'),
 roster_observed_at TIMESTAMPTZ NOT NULL,
 reviewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 CHECK(discord_user_id<>reviewer_discord_id)
);
"""

def pending_input(value):
    """Stable UUID, plain public forum handle, or exact forum profile URL.

    The handle is only a review hint, never proof or a roster matcher.
    No forum fetch. Reject URLs with credentials/query/other paths.
    """
    from urllib.parse import urlsplit
    from uuid import UUID
    if value is None:return None,None
    if not isinstance(value,str) or len(value)>200:return None,None
    value=value.strip()
    try:
        parsed=UUID(value)
        if str(parsed).casefold()==value.casefold():return str(parsed),None
    except (ValueError,TypeError,AttributeError):pass
    if value.startswith('https://'):
        try:
            u=urlsplit(value)
            if u.scheme!='https' or u.netloc!='forum.haulmp.com' or u.query or u.fragment:return None,None
            m=re.fullmatch(r'/u/([A-Za-z0-9_.-]{1,40})/?',u.path)
            if not m:return None,None
            value=m[1]
        except ValueError:return None,None
    if value.startswith('@'):value=value[1:]
    return (None,value.casefold()) if re.fullmatch(r'[A-Za-z0-9_.-]{1,40}',value) else (None,None)

def reviewer_allowed(member,env=None):
    env=os.environ if env is None else env
    if getattr(member,'bot',False):return False
    if member.id==member.guild.owner_id:return True
    raw=env.get('AT_HAULMP_RECRUITMENT_REVIEWER_ROLE_ID','')
    return (env.get('AT_HAULMP_RECRUITMENT_REVIEW_ENABLED')=='YES'
            and re.fullmatch(r'[0-9]{17,20}',raw) is not None
            and int(raw) in {r.id for r in member.roles})

def enabled(env=None):
    env=os.environ if env is None else env
    return (env.get('AT_HAULMP_STAFF_REVIEW_ENABLED')=='YES'
            and env.get('AT_ACCEPTED_APPLICATION_ONBOARDING_ENABLED')=='YES'
            and bool(env.get('AT_HAULMP_COMPANY_ID','').strip()))

def fresh(observed_at,now):
    return (isinstance(observed_at,datetime) and observed_at.tzinfo is not None
            and timedelta(0)<=now-observed_at<=timedelta(minutes=5))

async def record_staff_review(conn,*,user,channel,haulmp_id,reviewer,
                              independently_authorised_reviewer,
                              evidence_sha256,observed_steam_id64,
                              snapshot,roster_observed_at,company_id,
                              observed_handle=None,now=None):
    """Transactional backend called only by authorised private staff workflow.

    Reviewer must independently see signed-in HaulMP account with matching
    verified Steam identity and current membership. A public username,
    profile bio or self-supplied UUID alone is insufficient. Never write
    roles, mileage or registration status; applicant confirms separately.
    """
    now=now or datetime.now(timezone.utc)
    if not enabled() or independently_authorised_reviewer is not True or reviewer==user:
        return False
    if company_id!=os.environ.get('AT_HAULMP_COMPANY_ID') or not isinstance(snapshot,Snapshot) or snapshot.company_id!=company_id:
        return False
    if not isinstance(evidence_sha256,str) or re.fullmatch(r'[0-9a-f]{64}',evidence_sha256) is None:
        return False
    if not isinstance(haulmp_id,str) or haulmp_id not in snapshot.members or not fresh(roster_observed_at,now):
        return False
    async with conn.transaction():
        session=await conn.fetchrow("""SELECT status,verification_channel_id FROM unified_registration_sessions
            WHERE discord_user_id=$1 FOR UPDATE""",user)
        if not session or session['status']=='cancelled' or session['verification_channel_id']!=channel:
            return False
        profile=await conn.fetchrow("""SELECT status FROM unified_driver_profiles WHERE discord_user_id=$1 FOR UPDATE""",user)
        if not profile or profile['status']=='suspended':return False
        steam=await conn.fetchrow("""SELECT steam_id64,verified_at FROM unified_steam_links
            WHERE discord_user_id=$1 FOR UPDATE""",user)
        if not steam or steam['verified_at'] is None or str(steam['steam_id64'])!=str(observed_steam_id64):
            return False
        intent=await conn.fetchrow("""SELECT verification_channel_id,requested_haulmp_id,requested_haulmp_handle FROM driver_haulmp_intent
            WHERE discord_user_id=$1 FOR UPDATE""",user)
        if not intent or intent['verification_channel_id']!=channel:
            return False
        hint=intent.get('requested_haulmp_handle')
        if intent['requested_haulmp_id'] is not None:
            if intent['requested_haulmp_id']!=haulmp_id:return False
        else:
            # Independently bind the public handle to the exact stable roster
            # ID + verified Steam. Never infer from roster display name.
            _,handle=pending_input(observed_handle)
            if not hint or handle!=hint:return False
        if hint and observed_handle is not None and pending_input(observed_handle)[1]!=hint:return False
        if await conn.fetchval("""SELECT EXISTS(SELECT 1 FROM driver_haulmp_staff_review
            WHERE haulmp_id=$1 AND discord_user_id<>$2)""",haulmp_id,user):
            return False
        previous=await conn.fetchrow("""SELECT haulmp_id,steam_id64,company_id FROM driver_haulmp_staff_review
            WHERE discord_user_id=$1 FOR UPDATE""",user)
        if previous and (previous['haulmp_id']!=haulmp_id or previous['steam_id64']!=str(observed_steam_id64)
                         or previous['company_id']!=company_id):
            return False
        if intent['requested_haulmp_id'] is None:
            await conn.execute("UPDATE driver_haulmp_intent SET requested_haulmp_id=$2 WHERE discord_user_id=$1 AND verification_channel_id=$3",
                user,haulmp_id,channel)
        await conn.execute("""INSERT INTO driver_haulmp_staff_review
            (discord_user_id,verification_channel_id,steam_id64,haulmp_id,company_id,
             reviewer_discord_id,evidence_sha256,evidence_kind,roster_observed_at)
            VALUES($1,$2,$3,$4,$5,$6,$7,'staff_observed_signed_in_haulmp_and_matching_steam',$8)
            ON CONFLICT(discord_user_id) DO UPDATE SET
             reviewer_discord_id=EXCLUDED.reviewer_discord_id,evidence_sha256=EXCLUDED.evidence_sha256,
             verification_channel_id=EXCLUDED.verification_channel_id,roster_observed_at=EXCLUDED.roster_observed_at,
             reviewed_at=NOW()
            WHERE driver_haulmp_staff_review.haulmp_id=EXCLUDED.haulmp_id
              AND driver_haulmp_staff_review.steam_id64=EXCLUDED.steam_id64
              AND driver_haulmp_staff_review.company_id=EXCLUDED.company_id""",
            user,channel,str(observed_steam_id64),haulmp_id,company_id,reviewer,evidence_sha256,roster_observed_at)
    return True

async def confirmable(conn,user,channel):
    """Read-only guard: exact current verified Steam, session and fresh roster.

    Pending or stale membership evidence fails closed; no TB/Trucky required.
    This does not grant roles or mileage.
    """
    if not enabled():return False
    return bool(await conn.fetchval("""SELECT EXISTS(
       SELECT 1 FROM driver_haulmp_staff_review h
       JOIN driver_haulmp_intent i USING(discord_user_id)
       JOIN unified_registration_sessions r USING(discord_user_id)
       JOIN unified_driver_profiles p USING(discord_user_id)
       JOIN unified_steam_links s USING(discord_user_id)
       WHERE h.discord_user_id=$1 AND h.verification_channel_id=$2
         AND i.verification_channel_id=$2 AND r.verification_channel_id=$2
         AND r.status<>'cancelled' AND p.status<>'suspended'
         AND i.requested_haulmp_id=h.haulmp_id AND s.verified_at IS NOT NULL
         AND s.steam_id64::text=h.steam_id64 AND h.company_id=$3
         AND h.roster_observed_at BETWEEN NOW()-INTERVAL '5 minutes' AND NOW())""",
         user,channel,os.environ['AT_HAULMP_COMPANY_ID']))
