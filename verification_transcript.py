"""Readable, private VERIFY receipt archive. Never export authentication links."""
from html import escape
from io import BytesIO
from collections import Counter
from PIL import Image, ImageOps
import base64
import re
import discord

MAX_BYTES=7_000_000
MAX_IMAGE_BUDGET=3_500_000
MAX_ATTACHMENT_SIZE=5_000_000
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
    # Escape all user-supplied text first; render only simple formatting, never
    # raw HTML, external links, scripts, or interaction custom IDs.
    if not value:return ''
    content=h(value)
    content=re.sub(r'```(?:[a-zA-Z0-9_-]+)?\n([\s\S]*?)```',r'<pre>\1</pre>',content)
    content=re.sub(r'`([^`\n]+)`',r'<code>\1</code>',content)
    content=re.sub(r'\*\*([^*\n]+)\*\*',r'<strong>\1</strong>',content)
    return '<div class="text">'+content+'</div>'

def participant_counts(messages):
    counts=Counter()
    names={}
    for msg in messages:
        author=getattr(msg,'author',None)
        name=getattr(author,'display_name',None) or getattr(author,'name',None) or 'Unknown'
        key=getattr(author,'id',None) or name
        counts[key]+=1
        names[key]=(name,getattr(author,'name',None),bool(getattr(author,'bot',False)))
    return [(key,*names[key],count) for key,count in counts.most_common()]

def image_preview(data):
    """Decode, bound and re-encode trusted raster attachment bytes. No SVG/HTML."""
    with Image.open(BytesIO(data)) as source:
        if source.format not in ('PNG','JPEG','WEBP','GIF') or source.width*source.height>16_000_000:
            return None
        image=ImageOps.exif_transpose(source).convert('RGBA')
        image.thumbnail((1440,960),Image.Resampling.LANCZOS)
        bg=Image.new('RGB',image.size,'#152235')
        bg.paste(image,mask=image.getchannel('A'))
        out=BytesIO();bg.save(out,'JPEG',quality=86,optimize=True)
    return 'data:image/jpeg;base64,'+base64.b64encode(out.getvalue()).decode('ascii')

async def capture_images(messages):
    """Copy only safe inline raster previews from this exact private room.
    Separate non-image / oversized files remain listed, never fetched remotely.
    """
    previews={};budget=MAX_IMAGE_BUDGET;attachments=0
    for msg in messages:
        for attachment in getattr(msg,'attachments',()):
            attachments+=1
            aid=getattr(attachment,'id',None)
            mime=(getattr(attachment,'content_type',None) or '').split(';')[0].lower()
            if not aid or mime not in ('image/png','image/jpeg','image/webp','image/gif') or not 0<getattr(attachment,'size',0)<=MAX_ATTACHMENT_SIZE or budget<=0:
                continue
            try:
                data=await attachment.read()
                if len(data)>MAX_ATTACHMENT_SIZE:continue
                preview=image_preview(data)
                if preview and len(preview)<=budget:
                    previews[aid]=preview;budget-=len(preview)
            except Exception:
                # Missing or malformed individual attachment never loses text.
                continue
    return previews,attachments

def render(channel_name, user_id, outcome, messages, summary=None, images=None, guild_name='A&T TRANSPORT LIMITED'):
    images=images or {}
    items=[]
    participants=participant_counts(messages)
    known_ids={getattr(m,'id',0) for m in messages}
    for msg in messages:
        author=getattr(msg,'author',None)
        name=getattr(author,'display_name',None) or getattr(author,'name',None) or 'Unknown'
        username=getattr(author,'name',None)
        bot=bool(getattr(author,'bot',False))
        timestamp=getattr(msg,'created_at',None)
        stamp=timestamp.strftime('%Y-%m-%d %H:%M:%S UTC') if timestamp else ''
        msg_id=getattr(msg,'id',0)
        message_anchor=f' id="m-{msg_id}"' if type(msg_id) is int and msg_id else ''
        label=('<span class="app">APP</span>' if bot else '')
        lines=[f'<article{message_anchor}><div class="avatar" aria-hidden="true">{h(name[:2].upper())}</div><div class="conversation"><header><strong>{h(name)}</strong>{label}<time>{h(stamp)}</time></header>']
        if username and username!=name:lines.append('<small>@'+h(username)+'</small>')
        ref_id=getattr(getattr(msg,'reference',None),'message_id',None)
        if type(ref_id) is int and ref_id in known_ids:lines.append(f'<small class="reply">↳ <a href="#m-{ref_id}">Reply to earlier message</a></small>')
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
            if e.get('image') or e.get('thumbnail'):
                lines.append('<small>Visual guide / image in original embed; any attached image appears below.</small>')
            lines.append('</section>')
        for attachment in getattr(msg,'attachments',()):
            filename=getattr(attachment,'filename','file')
            preview=images.get(getattr(attachment,'id',None))
            # Only internally generated JPEG data URLs (never user-supplied URLs).
            if preview and re.fullmatch(r'data:image/jpeg;base64,[A-Za-z0-9+/=]+',preview):
                lines.append('<figure><img alt="'+h(filename)+'" src="'+escape(preview,quote=True)+'"><figcaption>'+h(filename)+' • archived image preview</figcaption></figure>')
            else:lines.append('<small class="file">Attachment: '+h(filename)+' (not copied)</small>')
        for row in getattr(msg,'components',()):
            for child in getattr(row,'children',()):
                label=getattr(child,'label',None) or getattr(child,'placeholder',None)
                if label:lines.append('<small class="control">'+h(label)+'</small>')
        lines.append('</div></article>')
        items.append(''.join(lines))
    details=''
    if summary:
        details='<section class="summary"><h2>Final account and registration status</h2><div class="grid">'+''.join('<div><h4>'+h(k)+'</h4>'+block(v)+'</div>' for k,v in summary.items())+'</div></section>'
    roster='<section class="summary"><h2>Participants</h2><div class="grid">'+''.join('<div><strong>'+h(name)+'</strong>'+(' <span class="app">APP</span>' if bot else '')+'<small>'+h('@'+username if username else '')+' • '+str(count)+' messages</small></div>' for _,name,username,bot,count in participants)+'</div></section>'
    attachment_count=sum(len(getattr(m,'attachments',())) for m in messages)
    return ('''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'"><title>A&amp;T VERIFY receipt</title><style>body{background:#101927;color:#e8edf4;font:15px/1.52 system-ui,sans-serif;max-width:1050px;margin:auto;padding:24px}h1{color:#00d8ff;margin:0;font-size:22px;letter-spacing:.06em}h2,h3{color:#8ce8ff}h2{font-size:18px;margin-top:0}h4{margin:9px 0 0;color:#b7d5e5}.mast{border-bottom:3px solid #00d8ff;padding:18px 0;margin-bottom:18px}.caps{font-size:11px;color:#8ce8ff;letter-spacing:.13em;text-transform:uppercase}.summary{background:#142235;border:1px solid #29435b;border-radius:12px;padding:16px;margin:12px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}.grid>div{padding:8px;background:#101b2a;border-radius:7px;overflow-wrap:anywhere}article{display:flex;gap:13px;padding:14px 4px;border-bottom:1px solid #28384b}.avatar{flex:none;width:40px;height:40px;border-radius:50%;background:#204764;color:#bdf4ff;display:grid;place-items:center;font-weight:700}.conversation{min-width:0;flex:1}header{display:flex;align-items:center;gap:9px;flex-wrap:wrap;color:#e7f6ff}time,small,figcaption{color:#aabbd0;font-size:.82rem}small{display:block}.text{white-space:pre-wrap;overflow-wrap:anywhere;margin:.35rem 0}.embed{border-left:4px solid #00d8ff;padding:12px 16px;margin:8px 0;background:#1b293b;border-radius:5px;max-width:650px}h3{margin:.15rem 0}.app{display:inline-block;background:#5264ac;color:white;font-weight:700;font-size:10px;padding:1px 5px;border-radius:4px}.control{display:inline-block;background:#283c55;padding:5px 9px;margin:4px;border-radius:4px}.file{padding:8px;border:1px solid #29435b;border-radius:5px}figure{margin:12px 0}img{max-width:100%;height:auto;border-radius:6px}a{color:#8ce8ff}pre,code{background:#101927;border-radius:4px;padding:3px 6px;white-space:pre-wrap;overflow-wrap:anywhere}pre{padding:10px}footer{color:#aabbd0;font-size:.83rem;margin-top:28px}@media(max-width:520px){body{padding:12px}.avatar{width:30px;height:30px;font-size:11px}article{gap:8px}.embed{padding:8px 10px}}</style></head><body><div class="mast"><div class="caps">Private recruitment record</div><h1>A&amp;T TRANSPORT LTD</h1><h2>VERIFY ROOM RECEIPT</h2>'''
        +f'<p>Server: {h(guild_name)}<br>Room: {h(channel_name)}<br>Applicant Discord ID: {h(user_id)}<br>Outcome: {h(outcome)}<br>{len(items)} messages • {len(participants)} participants • {len(images)} image previews saved / {attachment_count} attachments</p></div>'
        +'<p>Chronological visible messages, final edited text, embed fields and safe attachment previews. Private sign-in links and credentials are removed. Ephemeral replies, deleted messages and unsupported attachments cannot be exported from channel history.</p>'
        +details+roster+'<h2>Full room conversation</h2>'+''.join(items)+'<footer>Driven Beyond Horizons • A&amp;T recruitment records</footer></body></html>').encode('utf-8')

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
                previews,attachment_count=await capture_images(messages)
                content=render(source.name,applicant_id,outcome,messages,final_summary(view),previews,getattr(guild,'name','A&T TRANSPORT LIMITED'))
                if len(content)>MAX_BYTES:
                    # Preserve the full text before sacrificing preview images.
                    previews={};content=render(source.name,applicant_id,outcome,messages,final_summary(view),previews,getattr(guild,'name','A&T TRANSPORT LIMITED'))
                if len(content)>MAX_BYTES:return False
                safe_name=re.sub(r'[^a-zA-Z0-9_-]','-',source.name)[:80]
                filename=f'transcript-{safe_name}-{source.id}.html'
                file=discord.File(BytesIO(content),filename=filename)
                participants=participant_counts(messages)
                embed=discord.Embed(title=f'🗂️ A&T VERIFY receipt • {outcome}',description=f'**#{discord.utils.escape_markdown(source.name)}**\nDownload the attached HTML to open the complete room transcript in a browser.',colour=0x16BFF0)
                embed.add_field(name='Applicant',value=f'<@{applicant_id}>',inline=True)
                number=(view or {}).get('assigned_driver_number')
                embed.add_field(name='Driver number',value=f'{number:03d}' if type(number) is int else 'Not reserved',inline=True)
                embed.add_field(name='Messages / participants',value=f'{len(messages)} / {len(participants)}',inline=True)
                embed.add_field(name='Image attachments',value=f'{len(previews)} saved • {attachment_count-len(previews)} not copied',inline=True)
                lines=[f'{count} — {discord.utils.escape_markdown(clean(name))[:85]}' for _,name,_,_,count in participants[:10]]
                if len(participants)>10:lines.append(f'+{len(participants)-10} more in transcript')
                embed.add_field(name='Users in transcript',value=('\n'.join(lines) or 'None')[:1024],inline=False)
                embed.set_footer(text='A&T Transport LTD • Private recruitment records')
                sent=await destination.send(embed=embed,file=file,allowed_mentions=discord.AllowedMentions.none(),nonce=f't{source.id}')
                await conn.execute('UPDATE driver_onboarding_flow SET transcript_message_id=$3 WHERE discord_user_id=$1 AND channel_id=$2',applicant_id,source.id,sent.id)
                return True
    except Exception as error:
        print(f'VERIFY TRANSCRIPT ARCHIVE FAILED: {type(error).__name__}',flush=True)
        return False
