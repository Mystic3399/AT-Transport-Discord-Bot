"""A&T fleet-branded twelve-month visual availability board."""
import calendar
import hashlib
import io
import json
from datetime import date
from functools import lru_cache
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT=Path(__file__).resolve().parent/'assets'
W,H=1800,1720
STATUS={
 'open':('MOST CLEAR','#70e6b7','#153a35'), 'limited':('LIMITED','#ffc36b','#3a2c1b'),
 'full':('BOOKED','#ff7b8c','#3e202c'), 'unknown':('CHECK','#b6c0d2','#273140')
}
@lru_cache(maxsize=70)
def font(size,bold=True):
    file='LiberationSans-Bold.ttf' if bold else 'LiberationSans-Regular.ttf'
    return ImageFont.truetype(str(ROOT/'profile/fonts'/file),size)
@lru_cache(maxsize=4)
def asset(name,w,h):
    with Image.open(ROOT/'live_calendar'/(name+'.webp')) as art:
        return art.convert('RGBA').resize((w,h),Image.Resampling.LANCZOS)

def board_key(snapshot):
    # The art reflects date-level state. A minute-by-minute sync timestamp is
    # printed in the message text, not baked into unchanged artwork.
    state={'design':1,'today':snapshot['today'].isoformat(),'months':snapshot['months'],
           'dates':sorted((day.isoformat(),len(keys)) for day,keys in snapshot['scheduled'].items()),
           'coverage':snapshot['coverage_limited']}
    return hashlib.sha256(json.dumps(state,sort_keys=True,separators=(',',':')).encode()).hexdigest()[:14]

def board_alt(snapshot):
    return 'A&T 12-month event availability. '+ '; '.join(
      f"{m['month']}: {m['clear']} of {m['remaining']} dates clear, {m['booked']} booked" if m['status']!='unknown' else f"{m['month']}: verify with Event Team" for m in snapshot['months']
    )+'. Clear dates are not guaranteed staff availability.'

def render_availability(snapshot):
    im=Image.new('RGBA',(W,H),'#030a17')
    d=ImageDraw.Draw(im)
    def paste(name,x,y,w,h):im.alpha_composite(asset(name,w,h),(x,y))
    def text(x,y,value,size=26,color='#e7f4ff',anchor='lt',bold=True,max_width=None,minsize=15):
        value=str(value)
        if max_width:
            while size>minsize and d.textlength(value,font=font(size,bold))>max_width:size-=1
            if d.textlength(value,font=font(size,bold))>max_width:
                while value and d.textlength(value+'…',font=font(size,bold))>max_width:value=value[:-1]
                value+='…'
        d.text((x,y),value,font=font(size,bold),fill=color,anchor=anchor)
    def frame(x,y,w,h,active=False,cut=18,fill='#091727'):
        points=[(x+cut,y),(x+w-cut,y),(x+w,y+cut),(x+w,y+h-cut),(x+w-cut,y+h),(x+cut,y+h),(x,y+h-cut),(x,y+cut)]
        d.polygon(points,fill=fill)
        for color,sw in [('#061021',9),('#145084' if active else '#183754',6),('#44c7ff' if active else '#326c98',3),('#b6f1ff' if active else '#6387a4',1)]:
            d.line(points+[points[0]],fill=color,width=sw,joint='curve')
        d.line((x+cut+6,y+3,x+min(w-cut-6,cut+110),y+3),fill='#b5f4ff' if active else '#749db7',width=2)
    # Original A&T brand artwork, with a purpose-built availability title plate.
    paste('hero',8,0,1784,335)
    frame(32,344,1736,106,True,cut=24,fill='#071a2c')
    text(60,365,'EVENT AVAILABILITY',55,'#f1f7ff',max_width=1050)
    text(62,421,'A&T TRANSPORT LTD  /  ROLLING EVENT PLANNING',18,'#87dcff')
    d.line((1125,367,1125,431),fill='#29648a',width=2)
    text(1150,365,'12-MONTH OUTLOOK',30,'#7ee8ff')
    text(1150,407,snapshot['months'][0]['month']+'  —  '+snapshot['months'][-1]['month'],23,'#dceafe',max_width=590)
    today=snapshot['today']
    # 12 date grids: actual calendar dates, not merely traffic lights.
    tw,th,gap=568,254,14
    X,Y=34,466
    for i,m in enumerate(snapshot['months']):
        x=X+(i%3)*(tw+gap);y=Y+(i//3)*(th+gap)
        frame(x,y,tw,th,active=i==0,cut=16,fill='#0a182a')
        status,col,shade=STATUS[m['status']]
        text(x+21,y+15,m['month'].upper(),30,'#dceeff',max_width=355)
        d.rounded_rectangle((x+399,y+13,x+tw-17,y+45),radius=10,fill=shade,outline=col,width=2)
        text(x+483,y+29,status,19,col,'mm',max_width=147)
        if m['status']=='unknown': text(x+22,y+52,'CHECK WITH EVENTS TEAM',19,'#b6c0d2')
        else:
            text(x+22,y+51,f"{m['clear']:02} / {m['remaining']:02} DAYS CLEAR",21,'#75e6bb')
            text(x+tw-22,y+51,f"{m['booked']:02} BOOKED",20,'#ffc36b','rt')
        # Thin capacity bar in the familiar A&T cyan neon frame.
        barx,bary,barw=x+22,y+80,tw-44
        d.rounded_rectangle((barx,bary,barx+barw,bary+5),radius=3,fill='#24384c')
        if m['status']!='unknown' and m['remaining']:
            clear=int(barw*m['clear']/m['remaining'])
            if clear:d.rounded_rectangle((barx,bary,barx+clear,bary+5),radius=3,fill='#54d9ad')
            if clear<barw:d.rectangle((barx+clear,bary,barx+barw,bary+5),fill='#e49a56')
        for j,day in enumerate(['MON','TUE','WED','THU','FRI','SAT','SUN']):
            cx=x+25+(j+.5)*(tw-50)/7
            text(cx,y+94,day,15,'#87a9c5','mt')
        weeks=calendar.Calendar(firstweekday=0).monthdayscalendar(m['year'],m['number'])
        for wi,week in enumerate(weeks):
            for j,day in enumerate(week):
                if not day:continue
                day_date=date(m['year'],m['number'],day)
                count=len(snapshot['scheduled'].get(day_date,set()))
                past=day_date<today
                cellx=int(x+25+j*(tw-50)/7); cellw=int((tw-50)/7)-6
                cy=y+112+wi*22
                if past:fill,ink='#101d2c','#667b90'
                elif count:fill,ink='#372a1d','#ffc078'
                elif m['status']=='unknown':fill,ink='#203044','#bac8da'
                else:fill,ink='#123227','#9aefc8'
                d.rounded_rectangle((cellx,cy,cellx+cellw,cy+19),radius=5,fill=fill,outline='#7ce6ff' if day_date==today else None,width=2)
                text(cellx+cellw//2,cy+10,f'{day:02}',18,ink,'mm')
                if count:
                    dot='#eaad62' if not past else '#886345'
                    d.ellipse((cellx+cellw-9,cy+4,cellx+cellw-4,cy+9),fill=dot)
                    if count>1:d.ellipse((cellx+cellw-16,cy+4,cellx+cellw-11,cy+9),fill=dot)
    # Compact legend and availability disclaimer, not partner-style embeds.
    ly=1545
    frame(34,ly,1732,55,False,cut=12,fill='#08182b')
    for x,c,t in [(56,'#75e6bb','CLEAR DATE'),(254,'#ffc36b','BOOKED DATE'),(468,'#7ce6ff','TODAY'),(634,'#667b90','ELAPSED')]:
        d.rounded_rectangle((x,ly+18,x+18,ly+36),radius=4,fill=c)
        text(x+26,ly+27,t,18,'#dceeff','lm',max_width=180)
    text(815,ly+27,'• EVENT  ·  •• MULTIPLE',15,'#bdcbdf','lm',max_width=305)
    text(1739,ly+10,'PUBLISHED SCHEDULE • EVENT TEAM CONFIRMATION REQUIRED',18,'#9ec8e4','rt',max_width=870)
    text(1739,ly+34,'Live sync timestamp in the Discord message',16,'#6bc8ef','rt',bold=False)
    paste('footer',10,1600,1780,120)
    out=io.BytesIO();im.convert('RGB').save(out,'JPEG',quality=90,subsampling=0,optimize=True)
    out.seek(0);return out
