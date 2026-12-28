"""Readable, private VERIFY audit archive. Never copy auth links or attachment bytes."""
from html import escape
from io import BytesIO
import re
import discord

MAX_BYTES=7_000_000
_URL=re.compile(r'(?i)(?:https?://|www\.)[^\s<>]+')
_CREDENTIAL=re.compile(r'(?im)^([^\n]*(?:password|passcode|otp|verification code|auth(?:entication)? token|api key|secret key)\s*[:=]\s*).+$')
_TOKEN=re.compile(r'(?i)\b(?:bearer\s+[A-Za-z0-9._~+/-]+|(?:[\w-]{20,}\.){2}[\w-]{20,}|mfa\.[\w-]{20,})\b')
def clean(value):
    value=str(value or "")
    value=_URL.sub("[private link removed]",value)
    value=_CREDENTIAL.sub(r'\1[redacted]',value)
    return _TOKEN.sub("[credential removed]",value)

def h(value):
    return escape(clean(value),quote=True)

def block(value):
    return '<div class="text">'+h(value)+'</div>' if value else ''

def render(channel_name, user_id, outcome, messages, summary=None):
    items=[]
    for msg in messages:
        author=getattr(msg,'author',None)
        name=getattr(author,'display_name',None) or getattr(author,'name',None) or 'Unknown'
        timestamp=getattr(msg,'created_at',None)
        stamp=timestamp.strftime('%Y-%m-%d %H:%M:%S UTC') if timestamp else ''
        lines=[f'<article><header><strong>{h(name)}</strong><time>{h(stamp)}</time></header>']
        if getattr(msg,'edited_at',None):lines.append('<small>Edited message (final visible version)</small>')
        lines.append(block(getattr(msg,'content','')))
        for embed in getattr(msg,'embeds',()):
            lines.append('<section class="embed">')
            e=embed.to_dict()
            lines.append(block(e.get('author',{}).get('name')))
            if e.get('title'):lines.append('<h3>'+h(e['title'])+'</h3>')
            lines.append(block(e.get('description')))
            for field in e.get('fields',()):
                lines.append('<h4>'+h(field.get('name'))+'</h4>'+block(field.get('value')))
            lines.append(block(e.get('footer',{}).get('text')))
            if e.get('image') or e.get('thumbnail'):lines.append('<small>Image / visual guide shown in original message.</small>')
            lines.append('</section>')
        for attachment in getattr(msg,'attachments',()):
            lines.append('<small>Attachment: '+h(getattr(attachment,'filename','file'))+' (not copied)</small>')
        for row in getattr(msg,'components',()):
            for child in getattr(row,'children',()):
                label=getattr(child,'label',None) or getattr(child,'placeholder',None)
                if label:lines.append('<small>Control: '+h(label)+'</small>')
        lines.append('</article>')
        items.append(''.join(lines))
    details=''
    if summary:
        details='<section class="summary"><h2>Final account and registration status</h2>'+''.join('<h4>'+h(k)+'</h4>'+block(v) for k,v in summary.items())+'</section>'
    return ('''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"><title>A&amp;T VERIFY transcript</title><style>body{background:#0b1421;color:#e7eef8;font:16px/1.5 system-ui,sans-serif;max-width:920px;margin:auto;padding:22px}h1{color:#00d8ff;margin:0}h2,h3{color:#8ce8ff}h4{margin:10px 0 0;color:#b7d5e5}article,.summary{background:#142235;border:1px solid #29435b;border-radius:12px;padding:16px;margin:12px 0}header{display:flex;gap:12px;flex-wrap:wrap;justify-content:space-between;color:#8ce8ff}time,small{color:#aabbd0;font-size:.87rem}small{display:block}.text{white-space:pre-wrap;overflow-wrap:anywhere;margin:.35rem 0}.embed{border-left:3px solid #00d8ff;padding:8px 14px;margin-top:10px;background:#0f1c2d;border-radius:6px}h3{margin:.15rem 0}</style></head><body><h1>A&amp;T TRANSPORT LTD</h1><h2>PRIVATE VERIFY TRANSCRIPT</h2>'''
        +f'<p>Room: {h(channel_name)}<br>Applicant Discord ID: {h(user_id)}<br>Outcome: {h(outcome)}<br>Messages: {len(items)}</p>'
        +'<p>Chronological visible messages, final edited text and embed fields. Private sign-in links and credentials are removed. Ephemeral replies, deleted messages and attachment contents are not available in channel history.</p>'
        +details+''.join(items)+'<p>Driven Beyond Horizons • A&amp;T recruitment records</p></body></html>').encode('utf-8')

def final_summary(view):
    if not view:return {}
    result={'Steam':view.get('steam_status','Unavailable')}
    for key,label in [('trucksbook','TrucksBook'),('trucky','Trucky')]:
        account=view.get('accounts',{}).get(key,{})
        result[label]=' • '.join(str(x) for x in (account.get('status','Not linked'),account.get('display_name'),account.get('account_id')) if x)
    result['HaulMP']='Verified' if view.get('haulmp_verified') else 'A&T membership confirmed' if view.get('haulmp_requested') else 'Not connected'
    n=view.get('assigned_driver_number')
    result['Driver number']=f'{n:03d}' if type(n) is int else 'Not reserved'
    result['Selected platforms']=', '.join(view.get('selected_sources') or ()) or 'None'
    result['Skipped platforms']=', '.join(view.get('skipped_sources') or ()) or 'None'
    result['Staff Step 5 approval']='Recorded (onboarding only)' if view.get('staff_step5_approved') else 'Not recorded'
    return result

def staff_only(channel,guild,staff_roles):
    # Deny a public, unrelated, or non-staff explicit audience. Administrators
    # already have access to source rooms; never widen access to drivers.
    if getattr(channel,'guild',None) != guild or getattr(channel,'parent',None) is not None:
        return False
    if channel.permissions_for(guild.default_role).view_channel:return False
    for role in guild.roles:
        if role.id not in staff_roles and not role.permissions.administrator and channel.permissions_for(role).view_channel:
            return False
    for target,overwrite in channel.overwrites.items():
        if overwrite.view_channel is not True:continue
        if target.id==getattr(guild.me,'id',None):continue
        if hasattr(target,'roles'):
            if not(target.guild_permissions.administrator or any(r.id in staff_roles for r in target.roles)):return False
        elif target.id not in staff_roles and not target.permissions.administrator:return False
    return True

async def archive(pool,source,applicant_id,destination_id,staff_roles,outcome,view=None):
    """Store a checked staff-log message ID before deletion. Keep room on failure."""
    try:
        guild=source.guild
        if source.permissions_for(guild.default_role).view_channel:return False
        destination=await guild.fetch_channel(destination_id)
        if destination.id==source.id or not staff_only(destination,guild,staff_roles):return False
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute('INSERT INTO driver_onboarding_flow(discord_user_id,channel_id) VALUES($1,$2) ON CONFLICT DO NOTHING',applicant_id,source.id)
                saved=await conn.fetchrow('SELECT transcript_message_id FROM driver_onboarding_flow WHERE discord_user_id=$1 AND channel_id=$2 FOR UPDATE',applicant_id,source.id)
                if saved['transcript_message_id']:
                    try:
                        await destination.fetch_message(saved['transcript_message_id'])
                        return True
                    except discord.NotFound:pass
                messages=[m async for m in source.history(limit=None,oldest_first=True)]
                content=render(source.name,applicant_id,outcome,messages,final_summary(view))
                if len(content)>MAX_BYTES:return False
                file=discord.File(BytesIO(content),filename=f'AT-VERIFY-{source.id}.html')
                embed=discord.Embed(title=f'🗂️ VERIFY transcript • {outcome}',description=f'Applicant: <@{applicant_id}>\nMessages: {len(messages)}\nDownload the readable HTML transcript below.',colour=0x16BFF0)
                sent=await destination.send(embed=embed,file=file,allowed_mentions=discord.AllowedMentions.none(),nonce=f't{source.id}')
                await conn.execute('UPDATE driver_onboarding_flow SET transcript_message_id=$3 WHERE discord_user_id=$1 AND channel_id=$2',applicant_id,source.id,sent.id)
                return True
    except Exception as error:
        print(f'VERIFY TRANSCRIPT ARCHIVE FAILED: {type(error).__name__}',flush=True)
        return False
