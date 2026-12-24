"""V5 asset-based A&T live calendar. No network or Discord dependency in renderer."""
import io
import re
from pathlib import Path
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT=Path(__file__).resolve().parent/'assets'
UK=ZoneInfo('Europe/London')

def date(value):
    dt=datetime.fromisoformat(value.replace('Z','+00:00'))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

@lru_cache(maxsize=64)
def font(size,italic=False):
    paths=[ROOT/'profile/fonts'/('LiberationSans-BoldItalic.ttf' if italic else 'LiberationSans-Bold.ttf'), ROOT/'profile/fonts'/'LiberationSans-Bold.ttf', 'LiberationSans-BoldItalic.ttf' if italic else 'LiberationSans-Bold.ttf','DejaVuSans-Bold.ttf']
    for p in paths:
        try: return ImageFont.truetype(str(p),size)
        except OSError: pass
    return ImageFont.load_default()

def clean(s):
    s=re.sub(r'[*#_`]+','',str(s or ''))
    return ' '.join(''.join(c for c in s if ord(c)<0x1f000 and c not in '\ufe0f\u200d').split())

@lru_cache(maxsize=16)
def asset(name,w,h):
    with Image.open(ROOT/'live_calendar'/(name+'.webp')) as a:
        return a.convert('RGBA').resize((w,h),Image.Resampling.LANCZOS)

def upcoming_events(data, now):
    # Keep the website's published feed as the source of truth. Never invent
    # dates, routes, RSVPs or posters. Deduplicate the highlighted next event.
    if not isinstance(data,dict) or not isinstance(data.get('convoys'),list):
        raise ValueError('Invalid public calendar feed')
    rows={}
    for r in [*data['convoys'],data.get('nextConvoy')]:
        if not isinstance(r,dict) or not r.get('id') or r.get('id') in rows:
            continue
        if str(r.get('event_status') or r.get('status') or '').lower() in ('cancelled','archived','draft','unpublished'):
            continue
        try:
            if date(r['depart_at'])>=now: rows[r['id']]=dict(r)
        except (KeyError,TypeError,ValueError,AttributeError):
            continue
    return sorted(rows.values(),key=lambda r:date(r['depart_at']))

def render(rows,now,output_format='JPEG'):
    W,H=1800,1456
    im=Image.new('RGBA',(W,H),'#020916')
    d=ImageDraw.Draw(im)
    def paste(name,x,y,w,h): im.alpha_composite(asset(name,w,h),(x,y))
    def text(x,y,s,n=32,c='#eef8ff',anchor='lt',width=None,italic=False,minsize=15):
        s=str(s)
        if width:
            while n>minsize and d.textlength(s,font=font(n,italic))>width: n-=1
            if d.textlength(s,font=font(n,italic))>width:
                while s and d.textlength(s+'…',font=font(n,italic))>width: s=s[:-1]
                s+='…'
        d.text((x,y),s,font=font(n,italic),fill=c,anchor=anchor,stroke_width=1,stroke_fill='#020915')
    def wrap(s,w,n):
        out=[]; line=''
        for word in s.split():
            t=(line+' '+word).strip()
            if line and d.textlength(t,font=font(n,True))>w: out.append(line);line=word
            else: line=t
        if line:out.append(line)
        return out
    paste('hero',8,0,1784,360)
    paste('title',10,350,1780,225)
    if rows:
        seconds=max(0,int((date(rows[0]['depart_at'])-now).total_seconds()))
        days,rem=divmod(seconds,86400);hours,rem=divmod(rem,3600)
        vals=[f'{days:02}',f'{hours:02}',f'{rem//60:02}']
    else: vals=['—','—','—']
    for x,val in zip((1278,1455,1628),vals):text(x,459,val,43,anchor='mm',width=115)
    X,Y,CW,RH,GAP=10,580,1354,228,6
    for i,r in enumerate(rows[:3]):
        y=Y+i*(RH+GAP)
        # Banner sits behind the transparent opening, clipped to its inner polygon.
        bw,bh=500,166; bx,by=X+841,y+42
        if r.get('_banner'):
            try:
                with Image.open(io.BytesIO(r['_banner'])) as a:
                    a=ImageOps.fit(a.convert('RGBA'),(bw,bh),centering=(.5,.36))
                mask=Image.new('L',(bw,bh),0)
                ImageDraw.Draw(mask).polygon([(0,96),(89,0),(bw-15,0),(bw,12),(bw,bh-12),(bw-15,bh),(0,bh)],fill=255)
                im.paste(a,(bx,by),mask)
            except (ValueError,OSError) as exc: print('LIVE CALENDAR ART ERROR:',str(exc)[:160])
        paste('event',X,y,CW,RH)
        dt=date(r['depart_at']).astimezone(UK)
        text(X+111,y+43,dt.strftime('%a').upper(),29,'#90edff','mt')
        text(X+111,y+74,dt.strftime('%d'),72,anchor='mt')
        text(X+111,y+156,dt.strftime('%b').upper(),29,'#90edff','mt')
        title=clean(r.get('title')) or 'Convoy'
        n=30; ls=wrap(title,608,n)
        while len(ls)>2 and n>23: n-=1;ls=wrap(title,608,n)
        for j,line in enumerate(ls[:2]):text(X+225,y+34+j*(n+2),line+('…' if j==1 and len(ls)>2 else ''),n,width=608,italic=True)
        text(X+258,y+105,clean(r.get('origin'))+'  →  '+clean(r.get('destination')),30,'#90edff',width=530)
        meet=r.get('meet_at')
        try: meet_label=date(meet).astimezone(UK).strftime('%H:%M') if meet else 'TBC'
        except (TypeError,ValueError):meet_label='TBC'
        text(X+258,y+148,'MEET '+meet_label+'  |  DEPART '+dt.strftime('%H:%M'),24,width=385)
        distance=r.get('distance_miles') or r.get('distanceMiles')
        if distance:text(X+682,y+149,str(distance)+' mi',22,width=100)
        text(X+258,y+180,clean(r.get('server') or r.get('game')),21,'#c3dcf0',width=480)
    if not rows:
        paste('event',X,Y,CW,RH)
        text(X+420,Y+92,'NO UPCOMING CONVOYS',31,anchor='mm',width=440)
    sx,sy,sw,sh=1367,580,423,696
    paste('info',sx,sy,sw,sh)
    tx=sx+131
    def side(y,label,value):
        text(tx,sy+y,label,19,'#8de8ff',width=260,italic=True)
        text(tx,sy+y+24,value,28,width=260)
    side(112,'UPCOMING',f'{len(rows):02} EVENTS')
    side(210,'UK TIME',now.astimezone(UK).strftime('%H:%M %Z'))
    side(306,'NEXT CONVOY',clean(rows[0].get('server') or rows[0].get('game') or 'Convoy') if rows else 'No events')
    side(403,'WEBSITE SYNC','Every minute')
    text(tx,sy+505,'MORE EVENTS',19,'#8de8ff',width=260,italic=True)
    more=rows[3:6] if len(rows)<=6 else rows[3:5]
    for i,r in enumerate(more):
        text(tx,sy+530+21*i,date(r['depart_at']).astimezone(UK).strftime('%d %b').upper()+'  '+clean(r.get('origin'))+' → '+clean(r.get('destination')),17,width=260)
    if len(rows)>6:text(tx,sy+572,f'+{len(rows)-5} more on website',18,width=260)
    if not more:text(tx,sy+534,'All events shown',20,width=260)
    text(sx+sw//2,sy+642,'VIEW EVENTS & RSVP BELOW',20,'#d9f7ff','mm',width=330,italic=True)
    paste('footer',10,1280,1780,175)
    out=io.BytesIO()
    # High-quality 4:4:4 JPEG keeps the original visual hierarchy and crisp
    # lettering while avoiding multi-megabyte uploads every minute.
    if output_format=='JPEG': im.convert('RGB').save(out,'JPEG',quality=94,subsampling=0,optimize=True)
    else: im.convert('RGB').save(out,'PNG')
    out.seek(0);return out
