"""Recruitment panel 13 integration, limited to its trusted private ticket."""
import os

JOINING_ROLE=1565389173727301774
DRIVER_ROLE=1562499224178794546
TICKET_TOOL_ID=557628352828014614
PANEL_CHANNEL=1551422942171242556
RECRUITMENT_ROLE=1559538231542808648
MARKER="A&T Recruitment • Panel 13"
SCHEMA="""
ALTER TABLE driver_onboarding_flow ADD COLUMN IF NOT EXISTS recruitment_ticket BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE driver_onboarding_flow ADD COLUMN IF NOT EXISTS recruitment_intro_message_id BIGINT;
"""

def enabled():
    return os.getenv("AT_RECRUITMENT_TICKET_ENABLED")=="YES"

def sender_id():
    return int(os.getenv("AT_RECRUITMENT_TICKET_BOT_ID",str(TICKET_TOOL_ID)))

def opening(message):
    """Exact Ticket Tool author and panel-specific opening template; never trust user text."""
    author=getattr(message,"author",None)
    if not enabled() or getattr(message,"webhook_id",None) is not None or not getattr(author,"bot",False) or author.id!=sender_id():
        return False
    for e in getattr(message,"embeds",()):
        footer=getattr(getattr(e,"footer",None),"text",None)
        if footer==MARKER:
            return True
        # Current panel 13 template observed on the owner's dashboard.
        if footer=="A&T Transport Application" and e.title=="Step 1" and e.description=="This is Step 1 on your journey to A&T Transport LTD.":
            fields={f.name:f.value for f in e.fields}
            if "?newdriver" in fields.get("New Drivers to ETS2/ATS?","") and "?currentdriver" in fields.get("Familiar with ETS2/ATS?",""):
                return True
    return False

def private_owner(channel,guild_id,category_id,staff_roles,expected=None):
    """Only the exact category and a single explicit member; no unapproved viewers."""
    guild=getattr(channel,"guild",None)
    if not enabled() or not guild or guild.id!=guild_id or channel.id==PANEL_CHANNEL or getattr(channel,"category_id",None)!=category_id:
        return None
    overwrites=getattr(channel,"overwrites",{})
    if getattr(overwrites.get(guild.default_role),"view_channel",None) is not False or not guild.me:
        return None
    allowed_roles=set(staff_roles)|{RECRUITMENT_ROLE}
    allowed_bots={guild.me.id,sender_id()}
    candidates=[]
    for target,overwrite in overwrites.items():
        if getattr(overwrite,"view_channel",None) is not True:
            continue
        if target.id in allowed_roles and not hasattr(target,"roles"):
            continue
        if getattr(getattr(target,"tags",None),"bot_id",None) in allowed_bots:
            continue
        if getattr(target,"bot",False) and target.id in allowed_bots:
            continue
        if not hasattr(target,"roles") or getattr(target,"bot",False):
            return None
        candidates.append(target)
    if len(candidates)!=1:
        return None
    member=candidates[0]
    roles={r.id for r in member.roles}
    if expected is None and (JOINING_ROLE not in roles or DRIVER_ROLE in roles):
        return None
    if expected is not None and (expected!=member.id or not roles.intersection({JOINING_ROLE,DRIVER_ROLE})):
        return None
    p=channel.permissions_for(guild.me)
    q=channel.permissions_for(member)
    if not all(getattr(p,x,False) for x in ("view_channel","send_messages","read_message_history","embed_links","attach_files")):
        return None
    if not all(getattr(q,x,False) for x in ("view_channel","send_messages","read_message_history")):
        return None
    return member

async def mark(pool,channel_id,user_id):
    async with pool.acquire() as conn:
        await conn.execute("""INSERT INTO driver_onboarding_flow(discord_user_id,channel_id,recruitment_ticket)
            VALUES($1,$2,TRUE) ON CONFLICT(discord_user_id,channel_id) DO UPDATE SET recruitment_ticket=TRUE""",user_id,channel_id)

async def adopted(pool,channel_id,user_id):
    async with pool.acquire() as conn:
        return bool(await conn.fetchval("SELECT recruitment_ticket FROM driver_onboarding_flow WHERE discord_user_id=$1 AND channel_id=$2",user_id,channel_id))

async def safe_room(pool,channel,user_id,guild_id,category_id,staff_roles):
    if not channel:
        return False
    if not await adopted(pool,channel.id,user_id):
        return True
    return private_owner(channel,guild_id,category_id,staff_roles,expected=user_id) is not None

async def identify(pool,channel,member,guild_id,category_id,staff_roles):
    """Accept an earlier correctly marked ticket only after current access checks."""
    owner=private_owner(channel,guild_id,category_id,staff_roles,expected=member.id)
    if not owner:
        return False
    if await adopted(pool,channel.id,member.id):
        return True
    # Existing onboarding channels lack the trusted Ticket Tool opening.
    async for message in channel.history(limit=30,oldest_first=True):
        if opening(message):
            await mark(pool,channel.id,member.id)
            return True
    return False

INTRO=(
    "Welcome to your private A&T recruitment ticket! The Recruitment Team can help you at any stage.\n\n"
    "**1 • Your experience**\nUse **?newdriver** if you are brand new to ETS2/ATS, or **?currentdriver** if you already know the game. Follow your relevant setup guide; Recruitment can help at any stage.\n\n"
    "**2 • Apply and connect Discord**\n[Apply to A&T](https://at-transport-ltd.com/apply), verify your email and connect your Discord account in the Drivers Hub. "
    "Tell Recruitment when your applications are complete. Your website application must be accepted before secure linking begins.\n\n"
    "**3 • Start account linking here**\nUse **/register** in this ticket after acceptance. Follow the numbered steps: Steam, TrucksBook, Trucky, HaulMP, then **$getnumber** and **!finishlinking**. "
    "Connect or Skip optional platforms; at least one tracker must be connected.\n\n"
    "Wait until **!finishlinking** succeeds before opening your Tacho Card. No second room is needed. Please never post passwords or verification codes. Your full ticket is archived for authorised staff only."
)

async def intro(pool,channel,member,flow):
    await mark(pool,channel.id,member.id)
    await flow.send_recruitment_banner_once(pool,channel,member.id)
    async with pool.acquire() as conn:
        async with conn.transaction():
            previous=await conn.fetchval("SELECT recruitment_intro_message_id FROM driver_onboarding_flow WHERE discord_user_id=$1 AND channel_id=$2 FOR UPDATE",member.id,channel.id)
            if previous:
                return False
            msg=await flow.send(channel,flow.panel("🚛 WELCOME • A&T RECRUITMENT",INTRO),nonce=f"j{channel.id}")
            await conn.execute("UPDATE driver_onboarding_flow SET recruitment_intro_message_id=$3 WHERE discord_user_id=$1 AND channel_id=$2",member.id,channel.id,msg.id)
            return True
