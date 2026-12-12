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
    image = Image.new("RGB", (1500, 1000), "#071326")
    draw = ImageDraw.Draw(image)
    def font(n):
        try: return ImageFont.truetype("DejaVuSans-Bold.ttf", n)
        except OSError: return ImageFont.load_default(size=n)
    def label(x,y,s,n=25,c="#e8f4ff",limit=1400):
        f=font(n)
        s=str(s)
        while len(s)>1 and draw.textlength(s,font=f)>limit: s=s[:-1]
        draw.text((x,y),s,font=f,fill=c)
    def panel(x,y,w,h):
        draw.rounded_rectangle((x,y,x+w,y+h),radius=15,fill="#0b2039",outline="#26baff",width=3)
    for y in range(200):
        draw.line((0,y,1500,y),fill=(5,18+y//5,40+y//3))
    label(35,25,"A&T TRANSPORT LTD",62)
    label(38,100,"DRIVEN BEYOND HORIZONS  /  LIVE CALENDAR",30,"#47dfff")
    local=now.astimezone(UK)
    panel(25,185,900,425); panel(945,185,530,425)
    label(45,200,local.strftime("%B %Y").upper(),34)
    for i,day in enumerate(["MON","TUE","WED","THU","FRI","SAT","SUN"]):
        label(50+i*124,255,day,20,"#75d8ff")
    dates={date(r["depart_at"]).astimezone(UK).date() for r in rows}
    for w,week in enumerate(calendar.monthcalendar(local.year,local.month)):
        for i,d in enumerate(week):
            if not d: continue
            x,y=50+i*124,295+w*49
            active=local.date().replace(day=d) in dates
            if active: draw.rounded_rectangle((x-5,y-3,x+100,y+40),radius=8,fill="#075b87")
            label(x,y,str(d)+(" •" if active else ""),25)
    label(965,200,"NEXT EVENT",34,"#47dfff")
    if rows:
        r=rows[0]; depart=date(r["depart_at"]); seconds=max(0,int((depart-now).total_seconds()))
        days,rem=divmod(seconds,86400); hours,rem=divmod(rem,3600); mins=rem//60
        label(965,260,r["title"],27,limit=485)
        label(965,305,r["origin"]+" → "+r["destination"],23,limit=485)
        label(965,350,depart.astimezone(UK).strftime("%d %b %Y • %H:%M UK"),23)
        label(965,415,f"{days:02d} : {hours:02d} : {mins:02d}",58,"#47dfff",485)
        label(970,490,"DAYS       HOURS      MINUTES",20)
        label(965,550,"Countdown to departure",22)
    else: label(965,270,"No upcoming convoys",26)
    panel(25,630,1450,345); label(45,645,"UPCOMING EVENTS",30,"#47dfff")
    for i,r in enumerate(rows[:5]):
        y=695+i*53
        label(45,y,date(r["depart_at"]).astimezone(UK).strftime("%d %b • %H:%M"),22,"#47dfff")
        label(290,y,r["title"],22,limit=620)
        label(930,y,r["origin"]+" → "+r["destination"],21,limit=510)
    out=io.BytesIO(); image.save(out,"PNG"); out.seek(0); return out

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
