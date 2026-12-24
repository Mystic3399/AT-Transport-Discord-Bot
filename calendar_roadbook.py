"""Compact A&T-branded text roadbook alongside the live graphical calendars."""
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
from urllib.parse import quote
import re

UK=ZoneInfo('Europe/London')
BASE='https://at-transport-ltd.com'
TITLE='A&T EVENT ROADBOOK | Upcoming Convoys'
COLOR=0x26baff

def time(value):
    if not isinstance(value,str) or not value:return None
    try:
        d=datetime.fromisoformat(value.replace('Z','+00:00'))
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(UK)
    except (ValueError,TypeError):return None

def clean(value,limit=100):
    s=' '.join(str(value or '').split())
    # Public event text is display data, never Discord mentions or extra links.
    s=re.sub(r'[*#_`~<>\[\]\\]+','',s).strip()
    s=s.replace('@','＠')
    return s[:limit-1]+'…' if len(s)>limit else s

def plain(line):
    # Strip decoration (bullets, Markdown, emoji) only from the label prefix.
    line=re.sub(r'[*#_`]+','',line).strip()
    return re.sub(r'^[^A-Za-z0-9]+','',line).strip()

def road_facts(notes):
    """Only extract expressly labelled public distance/DLC fields, not narrative."""
    if not isinstance(notes,str):return {}
    lines=notes[:24000].splitlines()
    found={}
    for i,line in enumerate(lines):
        s=plain(line)
        m=re.match(r'^(?:total\s+)?distance\s*:\s*((?:approximately\s+|approx\.?\s+|~\s*)?[\d,.]+\s*(?:miles?|mi|kilometres?|kilometers?|km))\b',s,re.I)
        if m and 'distance' not in found:found['distance']=clean(m[1],55)
        if 'dlc' in found:continue
        m=re.match(r'^(?:required\s+dlcs?|dlcs?\s+required)\s*(?::\s*(.*))?$',s,re.I)
        if not m:continue
        if m[1] and m[1].strip():
            found['dlc']=clean(m[1],130);continue
        # Explicit heading followed by DLC bullet(s) or a single named expansion.
        vals=[]
        for candidate in lines[i+1:i+7]:
            item=plain(candidate)
            if not item:
                if vals:break
                continue
            if re.match(r'^(?:server|game|route|departure|destination|parking|event|why|join|additional|notes|difficulty)\b',item,re.I) or ':' in item:
                break
            if len(item)>100 or 'http' in item.lower():break
            vals.append(clean(item,80))
            if len(vals)==4:break
        if vals:found['dlc']=clean(' + '.join(vals),130)
    return found

def classification(row):
    kind=str(row.get('event_type') or '').lower()
    title=str(row.get('title') or '')
    if kind=='invitation' or re.search(r'\b(invited|invitation)\b',title,re.I):return 'INVITATION'
    return {'partner_event':'PARTNERSHIP','company_convoy':'A&T CONVOY','community_convoy':'COMMUNITY','special':'SPECIAL EVENT'}.get(kind,'CONVOY')

def roadbook_embed(rows,now,calendar_events=()):
    entries=[]
    count=0
    for row in rows:
        depart=time(row.get('depart_at'))
        if not depart or depart<now:continue
        count+=1
        if len(entries)>=12:continue
        meet=time(row.get('meet_at'))
        idx=len(entries)+1
        heading=f"{idx:02} | {depart.strftime('%a %d %b %Y').upper()} · {clean(row.get('title'),112) or 'Upcoming convoy'}"
        route=f"{clean(row.get('origin'),90) or 'TBC'} → {clean(row.get('destination'),90) or 'TBC'}"
        meeting=meet.strftime('%H:%M %Z') if meet else 'TBC'
        if meet and meet.date()!=depart.date():meeting=meet.strftime('%d %b %H:%M %Z')
        game=clean(row.get('game'),20).upper() or 'Game TBC'
        server=clean(row.get('server'),100) or 'Server TBC'
        parts=[f"**{route}**",
               f"🕒 Meet **{meeting}** | Depart **{depart.strftime('%H:%M %Z')}**",
               f"🚚 {game} · {server} · {classification(row)}"]
        facts=road_facts(row.get('notes'))
        if facts.get('distance'):parts.append(f"🛣️ **Published distance:** {facts['distance']}")
        if facts.get('dlc'):parts.append(f"🌍 **DLC:** {facts['dlc']}")
        event_id=row.get('id')
        if isinstance(event_id,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}',event_id):
            parts.append(f"[View full event / RSVP]({BASE}/convoys/{quote(event_id,safe='')})")
        else:parts.append(f"[View convoys]({BASE}/convoys)")
        value='\n'.join(parts)
        # Discord allows 6000 aggregate embed chars; keep a conservative margin.
        if sum(len(e['name'])+len(e['value']) for e in entries)+len(heading)+len(value)>4700:continue
        entries.append(dict(name=heading,value=value,inline=False))
    convoy_count=len(entries)
    other=[]
    for event in calendar_events or ():
        if not isinstance(event,dict) or str(event.get('event_status') or event.get('status') or '').lower() in ('cancelled','archived','draft','unpublished','rejected'):continue
        if event.get('published') is False or event.get('visibility') in ('private','management','drivers'):continue
        starts=time(event.get('starts_at'))
        if starts and starts>=now:other.append((starts,event))
    other.sort(key=lambda v:v[0])
    if other:
        lines=[]
        for starts,event in other[:6]:
            end=time(event.get('ends_at'))
            timing=starts.strftime('%d %b %Y · %H:%M %Z')
            if end:timing+=' – '+(end.strftime('%H:%M %Z') if end.date()==starts.date() else end.strftime('%d %b %H:%M %Z'))
            line=f"• {timing} — **{clean(event.get('title'),90) or 'Published event'}**"
            if len('\n'.join([*lines,line]))>850:break
            lines.append(line)
        if len(other)>len(lines):lines.append(f"+ {len(other)-len(lines)} more on website")
        value='\n'.join(lines)
        if sum(len(e['name'])+len(e['value']) for e in entries)+len(value)<=5400:
            entries.append(dict(name='CALENDAR • Other upcoming events',value=value,inline=False))
    summary=f"**{count} upcoming convoys**"+(f" · {len(other)} other published events" if other else '')+" · UK local time (GMT/BST)\nLive from the official A&T website. Choose an event for its full details and RSVP."
    if count>convoy_count:summary+=f"\nShowing {convoy_count} nearest convoys · [see all convoys]({BASE}/convoys)."
    if not count and not other:summary='No upcoming public events are currently listed. [View the website]('+BASE+'/convoys).'
    return dict(title=TITLE,description=summary,color=COLOR,fields=entries,
       author={'name':'A&T TRANSPORT LTD • EVENTS NETWORK','icon_url':BASE+'/company-logo.png'},
       footer={'text':'Driven Beyond Horizons • source: published A&T calendar'},timestamp=now.isoformat())
