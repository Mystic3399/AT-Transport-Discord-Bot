"""Public schedule availability for A&T's existing Discord live calendar."""
import calendar
import re
from collections import defaultdict
from datetime import datetime, timezone, date, timedelta
from zoneinfo import ZoneInfo

UK=ZoneInfo('Europe/London')
MARKER='A&T Transport LTD • Monthly Availability'
DAYS=timedelta(days=1)
COLOR=0x26baff
BASE='https://at-transport-ltd.com'

def parse_time(value):
    if not isinstance(value,str) or not value.strip():
        raise ValueError('Missing calendar date')
    parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

def label(value,limit=105):
    cleaned=' '.join(str(value or '').split())
    cleaned=re.sub(r'[*#_`~]+','',cleaned).strip()
    return cleaned[:limit-1]+'…' if len(cleaned)>limit else cleaned

def month_start(today,offset):
    index=today.year*12+today.month-1+offset
    return date(index//12,index%12+1,1)

def collect_events(overview,public,now):
    """Only the website's public calendar and accepted/published convoy feeds."""
    if not isinstance(overview,dict) or not isinstance(overview.get('convoys'),list) or not isinstance(overview.get('calendarEvents'),list):
        raise ValueError('Missing public calendar feed')
    if not isinstance(public,dict) or not isinstance(public.get('events'),list):
        raise ValueError('Missing public event feed')
    detailed={str(r['id']):r for r in overview['convoys'] if isinstance(r,dict) and r.get('id')}
    for r in public['events']:
        if not isinstance(r,dict) or not r.get('id'):raise ValueError('Invalid public event row')
        key=str(r['id'])
        detailed[key]={**detailed.get(key,{}),**r}
    result=[]
    seen=set()
    for kind,records in [('convoy',detailed.values()),('event',overview['calendarEvents'])]:
        for r in records:
            if not isinstance(r,dict) or not r.get('id'):raise ValueError('Invalid calendar row')
            if str(r.get('event_status') or r.get('status') or '').lower() in ('cancelled','archived','draft','unpublished','rejected'):
                continue
            if r.get('published') is False or r.get('visibility') in ('private','management','drivers'):continue
            at=parse_time(r['depart_at'] if kind=='convoy' else r['starts_at']).astimezone(UK)
            start=at
            end=at
            if kind=='convoy' and r.get('meet_at'):
                start=min(at,parse_time(r['meet_at']).astimezone(UK))
            elif kind=='event' and r.get('ends_at'):
                end=max(at,parse_time(r['ends_at']).astimezone(UK)-timedelta(microseconds=1))
            title=label(r.get('title')) or 'Scheduled event'
            dedupe=(title.casefold(),at.strftime('%Y-%m-%d %H:%M'))
            if dedupe in seen:continue
            seen.add(dedupe)
            event_type=str(r.get('event_type') or '').lower()
            invited=event_type=='invitation' or bool(re.search(r'\b(invited|invitation)\b',title,re.I))
            category='🟡' if invited else ('🔵' if event_type=='partner_event' else '🟢')
            result.append(dict(id=str(r['id']),title=title,at=at,start=start.date(),end=end.date(),category=category))
    return sorted(result,key=lambda e:e['at'])

def monthly_snapshot(overview,public,now):
    local=now.astimezone(UK)
    today=local.date()
    beginning=month_start(today,0)
    boundary=month_start(today,12)
    events=collect_events(overview,public,now)
    scheduled=defaultdict(set)
    for ev in events:
        day=max(ev['start'],beginning)
        stop=min(ev['end'],boundary-DAYS)
        while day<=stop:
            scheduled[day].add(ev['id']);day+=DAYS
    # A bounded feed at its apparent capacity is not evidence of clear dates.
    limited_feed=len(public['events'])>=100 or len(overview['calendarEvents'])>=100
    months=[]
    for offset in range(12):
        start=month_start(today,offset)
        size=calendar.monthrange(start.year,start.month)[1]
        remaining=[start+n*DAYS for n in range(size) if start+n*DAYS>=today]
        booked=sum(bool(scheduled.get(d)) for d in remaining)
        free=len(remaining)-booked
        status='unknown' if limited_feed else ('full' if free==0 else 'limited' if free<=booked else 'open')
        months.append(dict(month=start.strftime('%B %Y'),year=start.year,number=start.month,remaining=len(remaining),booked=booked,clear=free,status=status))
    return dict(today=today,local=local,months=months,events=events,scheduled=scheduled,coverage_limited=limited_feed)

def status_text(status):
    return {'open':('🟢','Most dates clear'),'limited':('🟠','Limited clear dates'),'full':('🔴','No clear dates'),'unknown':('⚪','Check with Event Team')}[status]

def calendar_grid(snapshot):
    today=snapshot['today']
    year,month=today.year,today.month
    result=['Mon  Tue  Wed  Thu  Fri  Sat  Sun']
    for week in calendar.Calendar(firstweekday=0).monthdayscalendar(year,month):
        cells=[]
        for day in week:
            if not day:
                cells.append('    ');continue
            current=date(year,month,day)
            count=len(snapshot['scheduled'].get(current,set()))
            marker='#' if count>1 else '*' if count else ' '
            time_marker='>' if current==today else '·' if current<today else ' '
            cells.append(f'{day:02d}{marker}{time_marker}')
        result.append(' '.join(cells).rstrip())
    return '\n'.join(result)

def availability_embeds(overview,public,now):
    snap=monthly_snapshot(overview,public,now)
    current=snap['months'][0]
    symbol,state=status_text(current['status'])
    local=snap['local']
    current_rows=[r for r in snap['events'] if r['at'].year==local.year and r['at'].month==local.month]
    summary=[]
    for e in current_rows[:12]:
        part=' (elapsed)' if e['at'].date()<local.date() else ''
        line=f"{e['category']} {e['at'].strftime('%d %b %H:%M')}{part} — **{e['title']}**"
        # Keep complete lines so long titles cannot break Discord's field limit.
        if len('\n'.join([*summary,line]))>900:break
        summary.append(line)
    shown=len(summary)
    if len(current_rows)>shown:summary.append(f"+ {len(current_rows)-shown} more events on the website")
    if not summary:summary=['No published events listed for this month.']
    if not any(e['at'].date()>=local.date() for e in current_rows):
        summary.append('**No further published events this month.**')
    status_line=(f"{current['clear']} of {current['remaining']} remaining dates have no published clash." if current['status']!='unknown' else 'The feed may be incomplete; verify dates with the Event Team.')
    next_lines=[]
    for m in snap['months']:
        icon,status=status_text(m['status'])
        if m['status']=='unknown':detail='Check with Event Team'
        else:detail=f"{m['clear']}/{m['remaining']} clear • {m['booked']} booked"
        next_lines.append(f"{icon} **{m['month']}** — {detail}")
    common={'color':COLOR,'timestamp':now.isoformat(),'footer':{'text':'A&T Transport LTD • live website sync • UK time'}}
    current_embed={**common,'title':f"📅 A&T Calendar — {current['month']}",
      'description':f"**{symbol} {state}**\n{status_line}\n\n```\n{calendar_grid(snap)}\n```\n`>` today · `*` one event · `#` multiple · `·` elapsed",
      'fields':[{'name':'Events this month','value':'\n'.join(summary),'inline':False},
      {'name':'Legend','value':'🟢 scheduled · 🟡 invited · 🔵 partnership\nDates with published commitments count as booked.','inline':False}]}
    annual={**common,'title':'🗓️ A&T Availability — next 12 months',
      'description':'\n'.join(next_lines)+'\n\n🟢 Most dates clear · 🟠 Limited dates clear · 🔴 No dates clear\n'+'⚪ Check with Event Team\n\n**Published schedule only.** Clear dates are not guaranteed staff availability or acceptance of an invitation. Please confirm with our Event Team.\n'+f"Updated {local.strftime('%d %b %Y %H:%M %Z')} · <t:{int(now.timestamp())}:R>"}
    return [current_embed,annual],snap
