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
"""
def enabled(env=None):
    env=os.environ if env is None else env
    return env.get('AT_SEQUENTIAL_ONBOARDING_ENABLED')=='YES' and env.get('AT_ACCEPTED_APPLICATION_ONBOARDING_ENABLED')=='YES'

async def choices(conn,user,channel):
    rows=await conn.fetch("""SELECT provider FROM driver_onboarding_skips
       WHERE discord_user_id=$1 AND verification_channel_id=$2""",user,channel)
    return tuple(r['provider'] for r in rows if r['provider'] in ORDER)

def resolved(view,provider):
    if provider=='haulmp':
        return bool(view.get('haulmp_verified') or view.get('haulmp_requested') or provider in view.get('skipped_sources',()))
    return view.get('accounts',{}).get(provider,{}).get('status') in ('Linked','Verified') or provider in view.get('skipped_sources',())

def assigned_number(value):
    return type(value) is int and 1<=value<=999

def eligible_provider(view):
    return bool(view.get('haulmp_verified') or set(view.get('verified_sources',()))&set(ORDER[:2]))

def stage(view):
    if view.get('steam_status')!='Verified':return 1
    next_optional=next((i+2 for i,provider in enumerate(ORDER) if not resolved(view,provider)),None)
    if next_optional:return next_optional
    return 6 if eligible_provider(view) and assigned_number(view.get('assigned_driver_number')) else 5

def can_reserve_number(view):
    return view.get('steam_status')=='Verified' and all(resolved(view,p) for p in ORDER) and eligible_provider(view)

def can_confirm(view):
    return can_reserve_number(view) and assigned_number(view.get('assigned_driver_number'))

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
            await conn.execute("""INSERT INTO driver_onboarding_skips(discord_user_id,verification_channel_id,provider)
                VALUES($1,$2,$3) ON CONFLICT DO NOTHING""",user,channel,provider)
    return True
