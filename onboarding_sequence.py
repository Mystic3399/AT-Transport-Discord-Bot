"""Resumable optional platform steps, independent of provider identity/mileage."""
import os
import hashlib
import json
ORDER=('trucksbook','trucky','haulmp')
SCHEMA="""
CREATE TABLE IF NOT EXISTS driver_onboarding_skips (
 discord_user_id BIGINT NOT NULL,
 verification_channel_id BIGINT NOT NULL,
 provider TEXT NOT NULL CHECK(provider IN ('trucksbook','trucky','haulmp')),
 skipped_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 PRIMARY KEY(discord_user_id,verification_channel_id,provider)
);
ALTER TABLE driver_onboarding_skips ADD COLUMN IF NOT EXISTS skipped_by BIGINT;
CREATE TABLE IF NOT EXISTS driver_onboarding_selections (
 discord_user_id BIGINT NOT NULL,
 verification_channel_id BIGINT NOT NULL,
 providers TEXT[] NOT NULL CHECK(providers <@ ARRAY['trucksbook','trucky','haulmp']::TEXT[]),
 selected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 finished_at TIMESTAMPTZ,
 PRIMARY KEY(discord_user_id,verification_channel_id)
);
ALTER TABLE driver_onboarding_selections ADD COLUMN IF NOT EXISTS finished_at TIMESTAMPTZ;
ALTER TABLE driver_verifications ADD COLUMN IF NOT EXISTS staff_step5_bypass BOOLEAN NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS driver_onboarding_staff_approvals (
 discord_user_id BIGINT NOT NULL, verification_channel_id BIGINT NOT NULL,
 approved_by BIGINT NOT NULL, driver_number INT NOT NULL CHECK(driver_number BETWEEN 1 AND 999),
 snapshot_sha256 TEXT NOT NULL CHECK(snapshot_sha256 ~ '^[0-9a-f]{64}$'),
 approved_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 PRIMARY KEY(discord_user_id,verification_channel_id)
);
"""
def enabled(env=None):
    env=os.environ if env is None else env
    return env.get('AT_SEQUENTIAL_ONBOARDING_ENABLED')=='YES' and env.get('AT_ACCEPTED_APPLICATION_ONBOARDING_ENABLED')=='YES'

def selection_enabled(env=None):
    if env is None:return os.environ.get('AT_ONBOARDING_PROVIDER_SELECT_ENABLED')=='YES' and enabled()
    return env.get('AT_ONBOARDING_PROVIDER_SELECT_ENABLED')=='YES' and enabled(env)

async def selection(conn,user,channel):
    row=await conn.fetchrow("""SELECT providers FROM driver_onboarding_selections
       WHERE discord_user_id=$1 AND verification_channel_id=$2""",user,channel)
    return tuple(p for p in ORDER if p in row['providers']) if row is not None else None

async def effective_selection(conn,user,channel):
    # The normal flow needs no picker: unconfigured rooms walk all optional
    # platforms in order. Explicit legacy choices remain intact.
    current=await selection(conn,user,channel)
    return ORDER if current is None else current

def selection_defaults(view):
    """Use existing links as picker defaults; never infer an ownership proof."""
    previous=view.get('selected_sources')
    if previous is not None:
        return tuple(p for p in ORDER if p in previous)
    return tuple(p for p in ORDER if linked(view,p))

def linked(view,provider):
    if provider=='haulmp':
        return bool(view.get('haulmp_verified') or view.get('haulmp_requested'))
    return view.get('accounts',{}).get(provider,{}).get('status') in ('Linked','Verified','A&T tracking linked') or provider in view.get('verified_sources',())

async def choices(conn,user,channel):
    rows=await conn.fetch("""SELECT provider FROM driver_onboarding_skips
       WHERE discord_user_id=$1 AND verification_channel_id=$2""",user,channel)
    return tuple(r['provider'] for r in rows if r['provider'] in ORDER)

def resolved(view,provider):
    return linked(view,provider) or provider in view.get('skipped_sources',())

def selected_order(view):
    selected=view.get('selected_sources',ORDER)
    if selected is None:return None
    return tuple(p for p in ORDER if p in selected)

def assigned_number(value):
    return type(value) is int and 1<=value<=999

def eligible_provider(view):
    return bool(view.get('haulmp_verified') or set(view.get('verified_sources',()))&set(ORDER[:2]))

def stage(view):
    if view.get('steam_status')!='Verified':return 1
    selected=selected_order(view)
    if selected is None:return 0
    next_optional=next((ORDER.index(provider)+2 for provider in selected if not resolved(view,provider)),None)
    if next_optional:return next_optional
    return 6 if can_confirm(view) else 5

def provider_stage_allowed(view,provider):
    if provider not in ORDER:return False
    if 'selected_sources' not in view:return True
    return stage(view)==ORDER.index(provider)+2

def can_reserve_number(view):
    selected=selected_order(view)
    return view.get('steam_status')=='Verified' and selected is not None and all(resolved(view,p) for p in selected) and eligible_provider(view)

def can_request_number(view):
    # Reserving a unique number is not an ownership proof or role handoff.
    # Reservation is independent from account ownership and role handoff.
    selected=selected_order(view)
    return (can_reserve_number(view) or
            (view.get('steam_status')=='Verified' and selected is not None
             and all(resolved(view,p) for p in selected)
             and any(linked(view,p) for p in selected)))

def staff_step5_eligible(view):
    selected=selected_order(view)
    return (assigned_number(view.get('assigned_driver_number'))
            and view.get('steam_status')=='Verified' and selected is not None
            and all(resolved(view,p) for p in selected)
            and any(linked(view,p) for p in selected))

def can_confirm(view):
    if can_reserve_number(view) and assigned_number(view.get('assigned_driver_number')):
        return True
    return bool((view.get('automatic_finish_ready') or view.get('staff_step5_approved')) and staff_step5_eligible(view))

def staff_step5_fingerprint(steam,number,selected,skipped,strict,haulmp_claim):
    """Bound approval to exact current identities, number and platform choices.
    No bare claim, skipped-all configuration, missing Steam or ambiguous HMP
    claim may qualify. Verify status changes do not alter a stable account ID.
    """
    if not steam or not steam.get('verified_at') or not steam.get('steam_id64') or not assigned_number(number) or selected is None:
        return None
    accounts={}
    for p in ORDER[:2]:
        account=strict.get(p,{})
        if account.get('status') in ('Verified','Linked — verification pending','A&T tracking linked') and account.get('id'):
            accounts[p]=str(account['id'])
    if haulmp_claim and haulmp_claim[0] and haulmp_claim[1]:
        accounts['haulmp']=tuple(map(str,haulmp_claim))
    if not all(p in accounts or p in skipped for p in selected) or not any(p in accounts for p in selected):
        return None
    payload=[str(steam['steam_id64']),str(steam['verified_at']),number,list(selected),sorted(skipped),accounts]
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest()


async def automatic_finish_ready(conn,user,steam,number,selected,skipped,strict,haulmp_requested):
    """Require a current, concrete, nonconflicting membership-linked account.
    The fingerprint covers the exact saved choices and identifiers, not proof of
    ownership. HaulMP is only accepted with its unique roster-checked claim.
    """
    if not steam or not assigned_number(number) or selected is None:return False
    from provider_cards import haulmp_public_claim
    claim=await haulmp_public_claim(conn,user) if haulmp_requested else None
    return bool(staff_step5_fingerprint(steam,number,selected,skipped,strict,claim))

async def staff_approval_valid(conn,user,channel,steam,number,selected,skipped,strict,haulmp_requested):
    if not assigned_number(number) or selected is None or not steam or not steam.get('verified_at') or not steam.get('steam_id64'):return False
    row=await conn.fetchrow("""SELECT driver_number,snapshot_sha256 FROM driver_onboarding_staff_approvals
        WHERE discord_user_id=$1 AND verification_channel_id=$2""",user,channel)
    if not row or row.get('driver_number')!=number or not row.get('snapshot_sha256'):return False
    from provider_cards import haulmp_public_claim
    claim=await haulmp_public_claim(conn,user) if haulmp_requested else None
    fingerprint=staff_step5_fingerprint(steam,number,selected,skipped,strict,claim)
    return bool(fingerprint and fingerprint==row['snapshot_sha256'])

async def approve_staff_step5(pool,user,channel,actor):
    """Save only a room-bound onboarding approval; no identity/mileage writes."""
    if not selection_enabled():return False
    from provider_cards import accounts,haulmp_requested,haulmp_public_claim
    from driver_number_integration import assigned_number as get_number
    async with pool.acquire() as conn:
        async with conn.transaction():
            session=await conn.fetchrow("SELECT status,verification_channel_id FROM unified_registration_sessions WHERE discord_user_id=$1 FOR UPDATE",user)
            if not session or session['status']=='cancelled' or session['verification_channel_id']!=channel:return False
            profile=await conn.fetchrow("SELECT status FROM unified_driver_profiles WHERE discord_user_id=$1 FOR UPDATE",user)
            if not profile or profile['status']=='suspended' or not await room_editable(conn,user,channel):return False
            steam=await conn.fetchrow("SELECT steam_id64,verified_at FROM unified_steam_links WHERE discord_user_id=$1 FOR UPDATE",user)
            number=get_number(user)
            selected=await effective_selection(conn,user,channel)
            skipped=await choices(conn,user,channel)
            strict=await accounts(conn,user)
            claim=await haulmp_public_claim(conn,user) if await haulmp_requested(conn,user) else None
            fingerprint=staff_step5_fingerprint(steam,number,selected,skipped,strict,claim)
            if not fingerprint:return False
            await conn.execute("""INSERT INTO driver_onboarding_staff_approvals
                (discord_user_id,verification_channel_id,approved_by,driver_number,snapshot_sha256)
                VALUES($1,$2,$3,$4,$5) ON CONFLICT(discord_user_id,verification_channel_id)
                DO UPDATE SET approved_by=EXCLUDED.approved_by,driver_number=EXCLUDED.driver_number,
                    snapshot_sha256=EXCLUDED.snapshot_sha256,approved_at=NOW()""",user,channel,actor,number,fingerprint)
            return True

async def room_editable(conn,user,channel):
    """Current private room may be reopened for a driver with completed history.

    Same-room finalization freezes selections immediately, before role handoff;
    legacy rooms with a sent completion message are frozen as well. Caller holds
    the registration session row lock, serializing finalization and edits.
    """
    return bool(await conn.fetchval("""SELECT EXISTS(SELECT 1 FROM driver_verifications v
      WHERE v.discord_user_id=$1 AND v.verification_channel_id=$2
        AND v.status IN ('pending','confirmed','completed')
        AND NOT EXISTS(SELECT 1 FROM driver_onboarding_selections s
          WHERE s.discord_user_id=$1 AND s.verification_channel_id=$2 AND s.finished_at IS NOT NULL)
        AND NOT EXISTS(SELECT 1 FROM driver_onboarding_flow f
          WHERE f.discord_user_id=$1 AND f.channel_id=$2 AND f.completion_message_id IS NOT NULL))""",user,channel))

async def mark_finished(conn,user,channel):
    await conn.execute("""INSERT INTO driver_onboarding_selections(discord_user_id,verification_channel_id,providers,finished_at)
      VALUES($1,$2,$3,NOW()) ON CONFLICT(discord_user_id,verification_channel_id)
      DO UPDATE SET finished_at=COALESCE(driver_onboarding_selections.finished_at,NOW())""",user,channel,list(ORDER))

async def locked_provider_stage_allowed(conn,user,channel,provider):
    """Recheck the chosen ordered stage inside the registration row lock."""
    if not selection_enabled():return True
    if not await room_editable(conn,user,channel):return False
    selected=await effective_selection(conn,user,channel)
    if selected is None or provider not in selected:return False
    skipped=await choices(conn,user,channel)
    if provider in skipped:return False
    rows=await conn.fetch("SELECT provider FROM unified_provider_links WHERE discord_user_id=$1",user)
    linked_sources={r['provider'] for r in rows}
    if await conn.fetchval("""SELECT EXISTS(SELECT 1 FROM driver_links WHERE discord_user_id=$1
        AND trucksbook_name<>('__unlinked_driver_'||discord_user_id::text||'__'))""",user):
        linked_sources.add('trucksbook')
    from provider_cards import haulmp_requested
    if await haulmp_requested(conn,user):linked_sources.add('haulmp')
    return next((p for p in selected if p not in linked_sources and p not in skipped),None)==provider

async def select(pool,user,channel,providers,view):
    """Record explicit per-room preferences; preserve actual linked accounts.

    Lock the current registration row before changing preferences, require a
    verified Steam record and an unfinished private verification room. Re-selecting
    an optional provider reopens its previously skipped step, not its account.
    """
    if not selection_enabled() or view.get('steam_status')!='Verified':return False
    if not isinstance(providers,(list,tuple)) or any(not isinstance(p,str) or p not in ORDER for p in providers) or len(set(providers))!=len(providers):return False
    selected=[p for p in ORDER if p in providers]
    async with pool.acquire() as conn:
        async with conn.transaction():
            session=await conn.fetchrow("""SELECT verification_channel_id,status FROM unified_registration_sessions
                WHERE discord_user_id=$1 FOR UPDATE""",user)
            if not session or session['status']=='cancelled' or session['verification_channel_id']!=channel:return False
            if not await room_editable(conn,user,channel):return False
            if not await conn.fetchval("""SELECT EXISTS(SELECT 1 FROM unified_steam_links
                WHERE discord_user_id=$1 AND verified_at IS NOT NULL)""",user):return False
            await conn.execute("""INSERT INTO driver_onboarding_selections(discord_user_id,verification_channel_id,providers)
                VALUES($1,$2,$3) ON CONFLICT(discord_user_id,verification_channel_id)
                DO UPDATE SET providers=EXCLUDED.providers,selected_at=NOW()""",user,channel,selected)
            # Only remove skip markers from selected but unresolved providers;
            # never mutate links, verification state, or mileage history.
            reopen=[p for p in selected if not linked(view,p)]
            if reopen:
                await conn.execute("""DELETE FROM driver_onboarding_skips
                  WHERE discord_user_id=$1 AND verification_channel_id=$2 AND provider=ANY($3::text[])""",user,channel,reopen)
    return True

async def skip(pool,user,channel,view,*,staff_actor=None):
    """Skip exactly one current optional provider; staff actor is authorised by the command."""
    if staff_actor is not None and (type(staff_actor) is not int or staff_actor<=0 or staff_actor==user or not selection_enabled()):return False
    step=stage(view)
    if not enabled() or step not in (2,3,4):return False
    provider=ORDER[step-2]
    async with pool.acquire() as conn:
        async with conn.transaction():
            session=await conn.fetchrow("""SELECT verification_channel_id,status FROM unified_registration_sessions
                WHERE discord_user_id=$1 FOR UPDATE""",user)
            if not session or session['status']=='cancelled' or session['verification_channel_id']!=channel:return False
            if not await conn.fetchval("""SELECT EXISTS(SELECT 1 FROM unified_steam_links
                WHERE discord_user_id=$1 AND verified_at IS NOT NULL)""",user):return False
            if selection_enabled():
                selected=await effective_selection(conn,user,channel)
                if selected is None or provider not in selected:return False
                if not await room_editable(conn,user,channel):return False
            if staff_actor is not None:
                # Recheck the actual ordered stage under the same lock as
                # linking and finalisation. Do not overwrite existing links.
                profile=await conn.fetchrow("SELECT status FROM unified_driver_profiles WHERE discord_user_id=$1 FOR UPDATE",user)
                if not profile or profile['status']=='suspended':return False
                if not await locked_provider_stage_allowed(conn,user,channel,provider):return False
                await conn.execute("""INSERT INTO driver_onboarding_skips(discord_user_id,verification_channel_id,provider,skipped_by)
                    VALUES($1,$2,$3,$4) ON CONFLICT DO NOTHING""",user,channel,provider,staff_actor)
            else:
                await conn.execute("""INSERT INTO driver_onboarding_skips(discord_user_id,verification_channel_id,provider)
                    VALUES($1,$2,$3) ON CONFLICT DO NOTHING""",user,channel,provider)
    return True
