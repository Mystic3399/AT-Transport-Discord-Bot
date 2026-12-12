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
    from PIL import ImageOps, ImageFilter
    root=Path(__file__).resolve().parent/"assets"
    W,H=1600,900
    image=Image.new("RGB",(W,H),"#050e1e")
    def art(path,box,contain=False):
        try:
            a=Image.open(root/path).convert("RGBA")
            size=(box[2],box[3])
            a=ImageOps.contain(a,size) if contain else ImageOps.fit(a,size)
            image.paste(a,(box[0]+(size[0]-a.width)//2,box[1]+(size[1]-a.height)//2),a)
        except OSError: pass
    art("tachograph/career-theme/aurora-cover.webp",(0,0,W,H))
    image=Image.blend(image,Image.new("RGB",(W,H),"#030a16"),.65)
    art("tachograph/landscapes/scania-s-r-next-gen.webp",(0,0,540,250))
    art("tachograph/company-logo.webp",(535,0,530,225),True)
    art("tachograph/design-details/wolf-seal.webp",(1200,0,390,230),True)
    draw=ImageDraw.Draw(image)
    def font(n):
        return ImageFont.truetype(str(root/"profile/fonts/LiberationSans-Bold.ttf"),n)
    def text(x,y,s,n=32,c="#edf6ff",maxw=1500):
        s=str(s);f=font(n)
        while n>24 and draw.textlength(s,font=f)>maxw:
            n-=1;f=font(n)
        if draw.textlength(s,font=f)>maxw:
            while len(s)>1 and draw.textlength(s+"…",font=f)>maxw:s=s[:-1]
            s+="…"
        draw.text((x,y),s,font=f,fill=c)
    def center(x,y,s,n=32,c="#edf6ff"):
        f=font(n);draw.text((x-draw.textlength(s,font=f)/2,y),s,font=f,fill=c)
    def panel(x,y,w,h):
        draw.rounded_rectangle((x,y,x+w,y+h),radius=16,fill="#081525",outline="#9eb9cc",width=3)
        draw.rounded_rectangle((x+5,y+5,x+w-5,y+h-5),radius=12,outline="#17628a",width=2)
        draw.line((x+22,y+2,x+w-22,y+2),fill="#80e6ff",width=4)
    local=now.astimezone(UK)
    panel(22,250,910,575);panel(950,250,628,575)
    text(48,270,local.strftime("%B %Y").upper(),52)
    text(665,285,"● CONVOY",27,"#65ddff")
    dates={date(r["depart_at"]).astimezone(UK).date() for r in rows}
    for i,day in enumerate(["MON","TUE","WED","THU","FRI","SAT","SUN"]):
        center(105+i*124,350,day,28,"#b0d6ee")
    for w,week in enumerate(calendar.Calendar(0).monthdayscalendar(local.year,local.month)):
        for i,d in enumerate(week):
            if not d:continue
            x,y=48+i*124,395+w*66
            active=local.date().replace(day=d) in dates
            draw.rounded_rectangle((x,y,x+110,y+57),radius=9,fill="#126b98" if active else "#14283e",outline="#b8f0ff" if active or d==local.day else "#36516b",width=3)
            center(x+55,y+7,str(d),39)
    text(48,792,"UK TIME  •  UPDATED "+local.strftime("%H:%M"),23,"#9dc7df")
    text(975,270,"NEXT DEPARTURE",34,"#79dfff")
    if rows:
        r=rows[0];depart=date(r["depart_at"])
        days,rem=divmod(max(0,int((depart-now).total_seconds())),86400);hours,rem=divmod(rem,3600)
        text(975,315,r["origin"]+" → "+r["destination"],38,maxw=575)
        text(975,365,depart.astimezone(UK).strftime("%a %d %b • %H:%M UK"),29)
        for i,(value,unit) in enumerate(zip([days,hours,rem//60],["DAYS","HOURS","MINS"])):
            x=975+i*192
            draw.rounded_rectangle((x,410,x+176,510),radius=12,fill="#06101f",outline="#53d8ff",width=3)
            center(x+88,414,f"{value:02d}",58,"#a7efff");center(x+88,477,unit,23)
    else:text(975,330,"No upcoming convoys",32)
    text(975,530,"UPCOMING CONVOYS",31,"#79dfff")
    for i,r in enumerate(rows[:3]):
        y=575+i*77
        draw.rounded_rectangle((970,y,1558,y+68),radius=8,fill="#122b43",outline="#3e789c",width=2)
        dt=date(r["depart_at"]).astimezone(UK)
        text(985,y+5,dt.strftime("%d %b"),28,"#7de4ff")
        text(985,y+36,dt.strftime("%H:%M"),24)
        text(1120,y+4,r["origin"]+" → "+r["destination"],30,maxw=420)
        title=r["title"].replace("We Have Been Invited To - ","").replace("We Have Been Invited To – ","")
        text(1120,y+36,title,24,"#c1d8e9",420)
    center(800,850,"DRIVEN BEYOND HORIZONS",32,"#c5eaff")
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
            
            view=discord.ui.View(timeout=None)
            view.add_item(discord.ui.Button(label="View events and RSVP",url=URL+"/convoys"))
            existing=None
            async for msg in channel.history(limit=100):
                if msg.author.id==bot.user.id and (msg.content.startswith(MARKER) or any(e.title==MARKER for e in msg.embeds)):
                    existing=msg; break
            if existing: await existing.edit(content=MARKER+"\u005cn"+embed.description,embeds=[],attachments=[file],view=view)
            else: await channel.send(content=MARKER+"\u005cn"+embed.description,file=file,view=view)
        except Exception as exc:
            print("LIVE CALENDAR ERROR:",type(exc).__name__,str(exc)[:200])
    @bot.listen("on_ready")
    async def start_calendar():
        if not refresh.is_running(): refresh.start()
