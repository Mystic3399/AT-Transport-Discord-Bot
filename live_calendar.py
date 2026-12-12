"""Website-sourced graphical Discord calendar. Explicit channel opt-in."""
import os
import io
import asyncio
import calendar
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import aiohttp
import discord
from discord.ext import tasks
from PIL import Image, ImageDraw, ImageFont

URL = "https://at-transport-ltd.com"
MARKER = "A&T Northern Legends • Live Calendar"
UK = ZoneInfo("Europe/London")

def date(value):
    d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

def render(rows, now):
    from pathlib import Path
    from PIL import ImageOps
    root=Path(__file__).resolve().parent/"assets"
    W,H=1440,1600
    image=Image.new("RGB",(W,H),"#050e1e")
    def art(path,box,contain=False):
        try:
            a=Image.open(root/path).convert("RGBA")
            size=(box[2],box[3])
            a=ImageOps.contain(a,size) if contain else ImageOps.fit(a,size)
            image.paste(a,(box[0]+(size[0]-a.width)//2,box[1]+(size[1]-a.height)//2),a)
        except OSError: pass
    art("tachograph/career-theme/aurora-cover.webp",(0,0,W,390))
    art("tachograph/landscapes/scania-s-r-next-gen.webp",(0,0,475,350))
    art("tachograph/design-details/wolf-seal.webp",(1050,15,370,320),True)
    art("tachograph/company-logo.webp",(465,0,510,235),True)
    draw=ImageDraw.Draw(image)
    def font(n):
        return ImageFont.truetype(str(root/"profile/fonts/LiberationSans-Bold.ttf"),n)
    def text(x,y,s,n=32,c="#edf6ff",maxw=1300):
        f=font(n)
        while n>19 and draw.textlength(str(s),font=f)>maxw:
            n-=1; f=font(n)
        draw.text((x,y),str(s),font=f,fill=c)
    def center(x,y,s,n=32,c="#edf6ff"):
        f=font(n);draw.text((x-draw.textlength(s,font=f)/2,y),s,font=f,fill=c)
    def panel(x,y,w,h):
        draw.rounded_rectangle((x,y,x+w,y+h),radius=20,fill="#0a1c31",outline="#477a9e",width=3)
        draw.line((x+22,y+2,x+w-22,y+2),fill="#70e5ff",width=4)
    draw.rectangle((0,350,W,405),fill="#0a1b30")
    center(720,355,"NORTHERN LEGENDS  /  LIVE CONVOY CALENDAR",38,"#bceeff")
    local=now.astimezone(UK)
    panel(24,425,1392,280)
    text(52,440,"NEXT DEPARTURE",30,"#68dfff")
    if rows:
        r=rows[0]; depart=date(r["depart_at"])
        days,rem=divmod(max(0,int((depart-now).total_seconds())),86400); hours,rem=divmod(rem,3600)
        text(52,485,r["title"],42,maxw=1310)
        text(52,542,r["origin"]+"  →  "+r["destination"],34,"#bceeff",1310)
        text(52,594,depart.astimezone(UK).strftime("%a %d %b  •  %H:%M UK"),30)
        for i,(value,unit) in enumerate(zip([days,hours,rem//60],["DAYS","HOURS","MINS"])):
            x=820+i*188
            draw.rounded_rectangle((x,580,x+165,684),radius=12,fill="#06101f",outline="#42c9ff",width=3)
            center(x+82,581,f"{value:02d}",60,"#9ceaff");center(x+82,650,unit,23)
    else: text(52,500,"No upcoming convoys",40)
    panel(24,725,1392,425)
    text(52,738,local.strftime("%B %Y").upper(),39)
    text(1000,748,"●  EVENT DAY",27,"#72ddff")
    dates={date(r["depart_at"]).astimezone(UK).date() for r in rows}
    for i,day in enumerate(["MON","TUE","WED","THU","FRI","SAT","SUN"]):
        center(122+i*199,795,day,27,"#9cc8e6")
    for w,week in enumerate(calendar.Calendar(0).monthdayscalendar(local.year,local.month)):
        for i,d in enumerate(week):
            if not d: continue
            x,y=44+i*199,837+w*49
            active=local.date().replace(day=d) in dates
            today=d==local.day
            draw.rounded_rectangle((x,y,x+157,y+44),radius=8,fill="#12658c" if active else "#102a43",outline="#ffffff" if today else "#31536d",width=2)
            center(x+78,y+3,str(d)+(" •" if active else ""),33)
    text(35,1164,"UPCOMING EVENTS",36,"#7de4ff")
    for i,r in enumerate(rows[:4]):
        y=1212+i*83
        panel(24,y,1392,76)
        dt=date(r["depart_at"]).astimezone(UK)
        text(42,y+7,dt.strftime("%d %b"),29,"#7de4ff")
        text(42,y+40,dt.strftime("%H:%M"),23)
        title=r["title"].replace("We Have Been Invited To - ","").replace("We Have Been Invited To – ","")
        text(230,y+5,title,33,maxw=1150)
        text(230,y+43,r["origin"]+"  →  "+r["destination"],26,"#a9cce4",1150)
    center(720,1550,"DRIVEN BEYOND HORIZONS  •  A&T TRANSPORT LTD",28,"#a7c9e5")
    out=io.BytesIO();image.save(out,"PNG");out.seek(0);return out

def install(bot):
    @tasks.loop(minutes=1)
    async def refresh():
        try:
            channel_id=os.getenv("LIVE_CALENDAR_CHANNEL_ID","")
            if not channel_id.isdigit(): return
            channel=bot.get_channel(int(channel_id)) or await bot.fetch_channel(int(channel_id))
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
                async with session.get(URL+"/api/public/overview") as response:
                    response.raise_for_status(); data=await response.json()
            now=datetime.now(timezone.utc)
            rows=sorted([r for r in data["convoys"] if date(r["depart_at"])>=now],key=lambda r:date(r["depart_at"]))
            next_event=data.get("nextConvoy")
            if next_event and date(next_event["depart_at"])>=now and not any(r["id"]==next_event["id"] for r in rows):
                rows.insert(0,next_event)
            png=await asyncio.to_thread(render,rows,now)
            file=discord.File(png,filename="live-calendar.png")
            embed=discord.Embed(title=MARKER,color=0x26baff)
            embed.description=("Next departure: <t:"+str(int(date(rows[0]["depart_at"]).timestamp()))+":R>" if rows else "No upcoming convoys.")
            embed.set_image(url="attachment://live-calendar.png")
            view=discord.ui.View(timeout=None)
            view.add_item(discord.ui.Button(label="View events and RSVP",url=URL+"/convoys"))
            existing=None
            async for msg in channel.history(limit=100):
                if msg.author.id==bot.user.id and any(e.title==MARKER for e in msg.embeds):
                    existing=msg; break
            if existing: await existing.edit(embed=embed,attachments=[file],view=view)
            else: await channel.send(embed=embed,file=file,view=view)
        except Exception as exc:
            print("LIVE CALENDAR ERROR:",type(exc).__name__,str(exc)[:200])
    @bot.listen("on_ready")
    async def start_calendar():
        if not refresh.is_running(): refresh.start()
