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
    """Northern Legends calendar: one continuous scene, angular frames and live posters."""
    from pathlib import Path
    from PIL import ImageOps, ImageFilter
    from functools import lru_cache
    import re
    root = Path(__file__).resolve().parent / "assets"
    visible = rows[:3]
    W, H = 1800, 1180
    image = Image.new("RGB", (W,H), "#020917")
    @lru_cache(maxsize=32)
    def font(n):
        try:
            return ImageFont.truetype(str(root/"profile/fonts/LiberationSans-Bold.ttf"), n)
        except OSError:
            return ImageFont.truetype("DejaVuSans-Bold.ttf", n)
    def load(path):
        try:
            with Image.open(root/path) as a:
                return a.convert("RGBA")
        except (OSError, ValueError) as exc:
            print("LIVE CALENDAR ART ERROR:", str(exc)[:160])
            return None
    def scene(path, box, mode="cover", feather=0):
        a = load(path)
        if a is None:
            return
        x,y,w,h = box
        a = ImageOps.contain(a,(w,h)) if mode=="contain" else ImageOps.fit(a,(w,h))
        mask = a.getchannel("A")
        if feather:
            m = Image.new("L",a.size,255)
            md = ImageDraw.Draw(m)
            for i in range(min(feather,a.width//2,a.height//2)):
                md.rectangle((i,i,a.width-1-i,a.height-1-i),outline=int(i*255/feather))
            from PIL import ImageChops
            mask = ImageChops.multiply(mask,m)
        image.paste(a,(x+(w-a.width)//2,y+(h-a.height)//2),mask)
    scene("tachograph/career-theme/aurora-cover.webp",(0,0,W,H))
    image=Image.blend(image,Image.new("RGB",(W,H),"#020917"),.70)
    # Hero: overlap and feather the wolf and truck into the same aurora scene.
    scene("tachograph/career-theme/aurora-cover.webp",(0,0,W,320))
    scene("tachograph/design-details/wolf-seal.webp",(-40,-40,610,360),feather=95)
    scene("tachograph/landscapes/scania-s-r-next-gen.webp",(1130,-35,700,360),feather=95)
    scene("tachograph/company-logo.webp",(480,5,840,260),"contain",feather=8)
    # If the exact blank approved artwork is installed, use its original hero.
    try:
        with Image.open(root/"calendar-approved.webp") as a:
            a=a.convert("RGB")
            hero=a.crop((0,0,a.width,round(a.height*.30)))
            image.paste(ImageOps.fit(hero,(W,294)),(0,0))
    except (OSError, ValueError):
        pass
    draw=ImageDraw.Draw(image)
    def txt(x,y,s,n=32,c="#f0f8ff",anchor=None):
        draw.text((x,y),str(s),font=font(n),fill=c,anchor=anchor,stroke_width=1,stroke_fill="#020914")
    def fit(x,y,s,width,n=32,minsize=18,c="#f0f8ff",anchor=None):
        s=str(s or "")
        while n>minsize and draw.textlength(s,font=font(n))>width:
            n-=1
        if draw.textlength(s,font=font(n))>width:
            while s and draw.textlength(s+"…",font=font(n))>width:
                s=s[:-1]
            s+="…"
        txt(x,y,s,n,c,anchor)
    def clean(s):
        return re.sub(r"[*#_]+","",str(s or "")).strip()
    def lines(s,width,n):
        result=[]; line=""
        for word in clean(s).split():
            test=(line+" "+word).strip()
            if line and draw.textlength(test,font=font(n))>width:
                result.append(line); line=word
            else:
                line=test
        if line: result.append(line)
        return result
    def polygon(x,y,w,h,cut=23):
        return [(x+cut,y),(x+w-cut,y),(x+w,y+cut),(x+w,y+h-cut),(x+w-cut,y+h),(x+cut,y+h),(x,y+h-cut),(x,y+cut)]
    def frame(x,y,w,h,fill="#071426",cut=23):
        p=polygon(x,y,w,h,cut)
        if fill:
            draw.polygon(p,fill=fill)
        for c,stroke in [("#031023",16),("#095198",11),("#0aa9ee",6),("#a9eaff",2)]:
            draw.line(p+[p[0]],fill=c,width=stroke,joint="curve")
        draw.line((x+cut+6,y+4,x+min(w-40,cut+125),y+4),fill="#e7fcff",width=3)
        draw.line((x+w-cut-100,y+h-4,x+w-cut-5,y+h-4),fill="#37d5ff",width=3)
    # A continuous metallic divider keeps the hero and cards visually connected.
    frame(24,260,1752,78,fill="#07182b",cut=22)
    txt(56,267,"LIVE CALENDAR",53,"#e7f8ff")
    if rows:
        seconds=max(0,int((date(rows[0]["depart_at"])-now).total_seconds()))
        days,rem=divmod(seconds,86400); hours,rem=divmod(rem,3600)
        txt(1055,270,"NEXT DEPARTURE",21,"#64d8ff")
        txt(1055,296,f"{days:02d} DAYS  :  {hours:02d} HRS  :  {rem//60:02d} MINS",29)
    else:
        txt(1055,287,"NO UPCOMING EVENTS",29,"#83d9ff")
    X, CW, RH, GAP = 24, 1360, 239, 14
    for i,r in enumerate(visible):
        y=354+i*(RH+GAP)
        frame(X,y,CW,RH,cut=22)
        # Actual event art occupies the complete right section, not a thumbnail.
        bx,by,bw,bh=797,y+8,579,RH-16
        banner=r.get("_banner")
        if banner:
            try:
                with Image.open(io.BytesIO(banner)) as a:
                    a=a.convert("RGB")
                    art=ImageOps.fit(a,(bw,bh),centering=(.5,.40))
                mask=Image.new("L",(bw,bh),0)
                md=ImageDraw.Draw(mask)
                md.polygon([(0,0),(bw-17,0),(bw,17),(bw,bh-17),(bw-17,bh),(0,bh)],fill=255)
                for dx in range(32):
                    md.line((dx,0,dx,bh-1),fill=int(255*dx/32))
                image.paste(art,(bx,by),mask)
            except (OSError,ValueError) as exc:
                print("LIVE CALENDAR ART ERROR:",str(exc)[:160])
        else:
            scene("tachograph/company-logo.webp",(bx+40,by+10,bw-80,bh-20),"contain")
        # Preserve sharp borders over art.
        frame(X,y,CW,RH,fill=None,cut=22)
        dt=date(r["depart_at"]).astimezone(UK)
        # Custom slanted date capsule.
        p=[(X+20,y+10),(X+174,y+10),(X+142,y+RH-10),(X+20,y+RH-10),(X+8,y+RH-28),(X+8,y+28)]
        draw.polygon(p,fill="#071e36")
        draw.line(p+[p[0]],fill="#167cb6",width=5)
        draw.line((X+174,y+10,X+142,y+RH-10),fill="#b1f4ff",width=3)
        txt(X+85,y+27,dt.strftime("%a").upper(),29,"#8ce7ff",anchor="mt")
        txt(X+83,y+65,dt.strftime("%d"),82,anchor="mt")
        txt(X+76,y+153,dt.strftime("%b").upper(),31,"#8ce7ff",anchor="mt")
        tx=202
        title=clean(r.get("title")) or "Convoy"
        title_size=34
        title_lines=lines(title,565,title_size)
        while len(title_lines)>2 and title_size>24:
            title_size-=1; title_lines=lines(title,565,title_size)
        for j,line in enumerate(title_lines[:2]):
            if j==1 and len(title_lines)>2: line+="…"
            fit(tx,y+13+j*(title_size+3),line,565,title_size,22)
        route=clean(r.get("origin"))+"  →  "+clean(r.get("destination"))
        fit(tx,y+95,route,565,32,22,"#9ceaff")
        meet=r.get("meet_at")
        try:
            meet_label=date(meet).astimezone(UK).strftime("%H:%M") if meet else "TBC"
        except (ValueError,TypeError):
            meet_label="TBC"
        fit(tx,y+142,"MEET "+meet_label+"   |   DEPART "+dt.strftime("%H:%M"),565,27,20)
        details=clean(r.get("server") or r.get("game") or "")
        distance=r.get("distance_miles") or r.get("distanceMiles")
        if distance:
            details+=("  •  " if details else "")+str(distance)+" mi"
        fit(tx,y+189,details,565,23,18,"#b2cce1")
    if not visible:
        frame(X,354,CW,745)
        txt(X+CW//2,650,"NO UPCOMING CONVOYS",42,anchor="mm")
    # Live sidebar; no fake events, dates or attendance data.
    sx,sy,sw,sh=1402,354,374,745
    frame(sx,sy,sw,sh,cut=22)
    scene("tachograph/design-details/wolf-seal.webp",(sx+30,sy+250,sw-60,410),"contain",feather=65)
    # Dark translucent overlay preserves legibility.
    shade=Image.new("RGBA",(sw-16,sh-16),(3,13,27,200))
    image.paste(shade,(sx+8,sy+8),shade)
    frame(sx,sy,sw,sh,fill=None,cut=22)
    txt(sx+sw//2,sy+24,"EVENT INFO",34,"#c6f5ff",anchor="mt")
    draw.line((sx+24,sy+78,sx+sw-24,sy+78),fill="#25a9e7",width=2)
    txt(sx+25,sy+103,"UPCOMING",24,"#77dfff")
    txt(sx+25,sy+134,f"{len(rows):02d} EVENTS",40)
    txt(sx+25,sy+205,"LIVE WEBSITE SYNC",24,"#77dfff")
    txt(sx+25,sy+238,"Every minute",28)
    txt(sx+25,sy+304,"UK TIME",24,"#77dfff")
    txt(sx+25,sy+337,now.astimezone(UK).strftime("%H:%M %Z"),35)
    draw.line((sx+24,sy+396,sx+sw-24,sy+396),fill="#25658c",width=2)
    txt(sx+25,sy+423,"MORE EVENTS",24,"#77dfff")
    for j,event in enumerate(rows[3:6]):
        d=date(event["depart_at"]).astimezone(UK).strftime("%d %b").upper()
        fit(sx+25,sy+462+j*56,d+"  •  "+clean(event.get("title")),sw-50,22,18)
    if len(rows)<=3:
        txt(sx+25,sy+466,"All events shown",24)
    txt(sx+25,sy+660,"VIEW EVENTS & RSVP",24,"#92e7ff")
    frame(24,1115,1752,46,fill="#061323",cut=14)
    txt(52,1119,"DRIVEN BEYOND HORIZONS",32,"#caefff")
    txt(1745,1123,"A&T TRANSPORT LTD  /  LIVE CONVOYS",24,"#b7e9ff",anchor="ra")
    out=io.BytesIO()
    image.save(out,"PNG")
    out.seek(0)
    return out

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
            if existing:
                message=await existing.edit(content=MARKER+chr(10)+embed.description,embeds=[],attachments=[file],view=view)
            else:
                message=await channel.send(content=MARKER+chr(10)+embed.description,file=file,view=view)
            verified=await channel.fetch_message(message.id)
            print("LIVE CALENDAR UPDATED: V4",len(rows),"events",sum(bool(r.get("_banner")) for r in rows[:3]),"visible banners", "channel",verified.channel.id,"message",verified.id,"attachments",len(verified.attachments))
        except Exception as exc:
            print("LIVE CALENDAR ERROR:",type(exc).__name__,str(exc)[:200])
    @bot.listen("on_ready")
    async def start_calendar():
        if not refresh.is_running(): refresh.start()
