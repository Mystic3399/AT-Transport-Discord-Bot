"""Feature-gated acceptance guard. Interest/self-service role is not approval."""
import os
import re
import driver_number_roles
import welcome_access_system

def enabled(env=None):
    env=os.environ if env is None else env
    return env.get('AT_ACCEPTED_APPLICATION_ONBOARDING_ENABLED')=='YES'

def accepted_member(member,env=None):
    env=os.environ if env is None else env
    if getattr(member,'bot',False) or welcome_access_system.is_restricted(member):return False
    if member.id==getattr(member.guild,'owner_id',None):return True
    roles={r.id for r in member.roles}
    if driver_number_roles.DRIVER_ROLE_ID in roles:return True
    raw=env.get('AT_ACCEPTED_APPLICATION_ROLE_ID','')
    if not re.fullmatch(r'[0-9]{17,20}',raw):return False
    role=int(raw)
    if role in welcome_access_system.REACTION_ROLES.values() or role in {
        welcome_access_system.VERIFIED_ROLE_ID,welcome_access_system.UNVERIFIED_ROLE_ID,
        welcome_access_system.BLACKLIST_ROLE_ID,driver_number_roles.JOINING_ROLE_ID}:return False
    return role in roles

async def accepted_member_or_bridge(member,env=None):
    env=os.environ if env is None else env
    if getattr(member,'bot',False) or welcome_access_system.is_restricted(member):return False
    if env.get('AT_WEBSITE_ONBOARDING_ELIGIBILITY_ENABLED')=='YES':
        if accepted_member(member,{}):return True
        from website_company_bridge import onboarding_eligibility
        return await onboarding_eligibility(member.id)
    return accepted_member(member,env)

async def permitted(ctx,env=None):
    if not enabled(env):return True
    try:member=await ctx.guild.fetch_member(ctx.author.id)
    except Exception:return False
    return await accepted_member_or_bridge(member,env)

def guidance():
    """Same safe response for absent, rejected, unlinked or unavailable status."""
    return ("To continue linking, sign into your own A&T account at https://at-transport-ltd.com/drivers-hub "
            "and connect this Discord account in the linked-accounts settings. Make sure your A&T application "
            "has been accepted. Then use /register in the onboarding channel, or retry !linksteam if you already "
            "have your private room. If you still cannot continue, ask A&T Recruitment privately.")
