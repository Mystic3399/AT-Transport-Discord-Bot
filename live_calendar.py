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
    visible=rows[:3]
    W,H=1600,390+max(2,len(visible))*220+90
    image=Image.new("RGB",(W,H),"#050e1e")
    def art(path,box,contain=False):
        try:
            a=Image.open(path).convert("RGBA")
            size=(box[2],box[3])
            a=ImageOps.contain(a,size) if contain else ImageOps.fit(a,size)
            image.paste(a,(box[0]+(size[0]-a.width)//2,box[1]+(size[1]-a.height)//2),a)
        except (OSError,ValueError) as exc: print("LIVE CALENDAR ART ERROR:",str(exc)[:160])
    art(root/"tachograph/career-theme/aurora-cover.webp",(0,0,W,H))
    image=Image.blend(image,Image.new("RGB",(W,H),"#030a16"),.76)
    art(root/"tachograph/design-details/wolf-seal.webp",(15,0,390,235),True)
    art(root/"tachograph/company-logo.webp",(440,0,680,235),True)
    art(root/"tachograph/landscapes/scania-s-r-next-gen.webp",(1130,0,470,235))
    draw=ImageDraw.Draw(image)
    def font(n):
        return ImageFont.truetype(str(root/"profile/fonts/LiberationSans-Bold.ttf"),n)
    def text(x,y,s,n=32,c="#edf6ff"):
        draw.text((x,y),str(s),font=font(n),fill=c)
    def wrap(s,width,n):
        lines=[];line=""
        for word in str(s).split():
            test=(line+" "+word).strip()
            if line and draw.textlength(test,font=font(n))>width:lines.append(line);line=word
            else:line=test
        if line:lines.append(line)
        return lines
    def panel(x,y,w,h):
        p=[(x+16,y),(x+w-16,y),(x+w,y+16),(x+w,y+h-16),(x+w-16,y+h),(x+16,y+h),(x,y+h-16),(x,y+16)]
        draw.polygon(p,fill="#081525");draw.line(p+[p[0]],fill="#69dfff",width=4)
    panel(20,240,1560,130)
    text(45,250,"LIVE CALENDAR",52,"#d8efff")
    text(48,313,"UPCOMING CONVOYS  /  UK TIME",30,"#70dfff")
    if rows:
        seconds=max(0,int((date(rows[0]["depart_at"])-now).total_seconds()))
        days,rem=divmod(seconds,86400);hours,rem=divmod(rem,3600)
        text(880,251,"NEXT DEPARTURE",29,"#70dfff")
        text(880,289,f"{days:02d} DAYS  :  {hours:02d} HRS  :  {rem//60:02d} MINS",42)
    for i,r in enumerate(visible):
        y=390+i*220
        panel(20,y,1560,205)
        dt=date(r["depart_at"]).astimezone(UK)
        text(45,y+15,dt.strftime("%a").upper(),34,"#70dfff")
        text(45,y+52,dt.strftime("%d"),76)
        text(45,y+140,dt.strftime("%b").upper(),35)
        draw.line((170,y+15,170,y+190),fill="#286c95",width=3)
        banner=r.get("_banner")
        if banner:art(io.BytesIO(banner),(1120,y+10,440,185),True)
        else:
            draw.rounded_rectangle((1120,y+10,1560,y+195),radius=12,fill="#142b45",outline="#52caff",width=2)
            text(1150,y+70,"NO EVENT BANNER",30,"#b4cde0")
        title=r["title"]
        lines=wrap(title,905,35)
        for j,line in enumerate(lines[:2]):text(195,y+12+j*39,line,35)
        text(195,y+94,r["origin"]+" → "+r["destination"],34,"#83e5ff")
        meet=r.get("meet_at")
        try:meet_label=date(meet).astimezone(UK).strftime("%H:%M") if meet else "TBC"
        except (ValueError,TypeError):meet_label="TBC"
        text(195,y+140,"MEET "+meet_label+"  |  DEPART "+dt.strftime("%H:%M"),29)
        text(195,y+174,str(r.get("server") or r.get("game") or ""),23,"#b4cde0")
    if not visible:text(45,380,"No upcoming convoys",34)
    text(45,H-65,"DRIVEN BEYOND HORIZONS",37,"#9ceaff")
    text(1100,H-60,"VIEW ALL EVENTS BELOW",27)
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
            async def load_banner(session,r):
                if not r.get("id"): return
                try:
                    async with session.get(URL+"/api/convoys/image",params={"id":str(r["id"]),"v":str(r.get("image_uploaded_at") or "")}) as response:
                        response.raise_for_status()
                        data=await response.read()
                        if len(data)<=8*1024*1024:
                            with Image.open(io.BytesIO(data)) as check: check.verify()
                            r["_banner"]=data
                            print("LIVE CALENDAR BANNER OK:",r["id"],len(data))
                except Exception as exc:
                    print("LIVE CALENDAR BANNER ERROR:",str(exc)[:150])
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
                await asyncio.gather(*(load_banner(session,r) for r in rows[:6]))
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
            if existing: await existing.edit(content=MARKER+chr(10)+embed.description,embeds=[],attachments=[file],view=view)
            else: await channel.send(content=MARKER+chr(10)+embed.description,file=file,view=view)
            print("LIVE CALENDAR UPDATED:",len(rows),"events",sum(bool(r.get("_banner")) for r in rows[:3]),"visible banners")
        except Exception as exc:
            print("LIVE CALENDAR ERROR:",type(exc).__name__,str(exc)[:200])
    @bot.listen("on_ready")
    async def start_calendar():
        if not refresh.is_running(): refresh.start()
