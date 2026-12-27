"""Resumable optional platform steps, independent of provider identity/mileage."""
import os
ORDER=('trucksbook','trucky','haulmp')
SCHEMA="""
CREATE TABLE IF NOT EXISTS driver_onboarding_skips (
 discord_user_id BIGINT NOT NULL,
 verification_channel_id BIGINT NOT NULL,
 provider TEXT NOT NULL CHECK(provider IN ('trucksbook','trucky','haulmp')),
 skipped_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 PRIMARY KEY(discord_user_id,verification_channel_id,provider)
);
CREATE TABLE IF NOT EXISTS driver_onboarding_selections (
 discord_user_id BIGINT NOT NULL,
 verification_channel_id BIGINT NOT NULL,
 providers TEXT[] NOT NULL CHECK(providers <@ ARRAY['trucksbook','trucky','haulmp']::TEXT[]),
 selected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 finished_at TIMESTAMPTZ,
 PRIMARY KEY(discord_user_id,verification_channel_id)
);
ALTER TABLE driver_onboarding_selections ADD COLUMN IF NOT EXISTS finished_at TIMESTAMPTZ;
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

def selection_defaults(view):
    """Use existing links as picker defaults; never infer an ownership proof."""
    previous=view.get('selected_sources')
    if previous is not None:
        return tuple(p for p in ORDER if p in previous)
    return tuple(p for p in ORDER if linked(view,p))

def linked(view,provider):
    if provider=='haulmp':
        return bool(view.get('haulmp_verified') or view.get('haulmp_requested'))
    return view.get('accounts',{}).get(provider,{}).get('status') in ('Linked','Verified') or provider in view.get('verified_sources',())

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
    return 6 if eligible_provider(view) and assigned_number(view.get('assigned_driver_number')) else 5

def provider_stage_allowed(view,provider):
    if provider not in ORDER:return False
    if 'selected_sources' not in view:return True
    return stage(view)==ORDER.index(provider)+2

def can_reserve_number(view):
    selected=selected_order(view)
    return view.get('steam_status')=='Verified' and selected is not None and all(resolved(view,p) for p in selected) and eligible_provider(view)

def can_confirm(view):
    return can_reserve_number(view) and assigned_number(view.get('assigned_driver_number'))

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
    await conn.execute("""UPDATE driver_onboarding_selections SET finished_at=COALESCE(finished_at,NOW())
      WHERE discord_user_id=$1 AND verification_channel_id=$2""",user,channel)

async def locked_provider_stage_allowed(conn,user,channel,provider):
    """Recheck the chosen ordered stage inside the registration row lock."""
    if not selection_enabled():return True
    if not await room_editable(conn,user,channel):return False
    selected=await selection(conn,user,channel)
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

async def skip(pool,user,channel,view):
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
                selected=await selection(conn,user,channel)
                if selected is None or provider not in selected:return False
                if not await room_editable(conn,user,channel):return False
            await conn.execute("""INSERT INTO driver_onboarding_skips(discord_user_id,verification_channel_id,provider)
                VALUES($1,$2,$3) ON CONFLICT DO NOTHING""",user,channel,provider)
    return True
