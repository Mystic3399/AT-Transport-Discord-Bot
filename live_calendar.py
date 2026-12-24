"""Website-sourced graphical Discord calendar. Explicit channel opt-in."""
import os
import io
import asyncio
import hashlib
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import aiohttp
import discord
from discord.ext import tasks
from PIL import Image

URL = "https://at-transport-ltd.com"
MARKER = "A&T Northern Legends • Live Calendar"
UK = ZoneInfo("Europe/London")

def date(value):
    d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

from calendar_art import render, upcoming_events

def install(bot):
    banner_cache = {}
    last_message = None
    image_verified = False
    @tasks.loop(minutes=1)
    async def refresh():
        nonlocal last_message,image_verified
        try:
            channel_id=os.getenv("LIVE_CALENDAR_CHANNEL_ID","")
            if not channel_id.isdigit(): return
            channel=bot.get_channel(int(channel_id)) or await bot.fetch_channel(int(channel_id))
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
                async with session.get(URL+"/api/public/overview") as response:
                    response.raise_for_status(); data=await response.json()
            now=datetime.now(timezone.utc)
            rows=upcoming_events(data,now)
            async def load_banner(session,r):
                if not r.get("id") or r.get("has_image") is False: return
                key=(str(r["id"]),str(r.get("image_uploaded_at") or ""))
                cached=banner_cache.get(key)
                if cached and time.monotonic()-cached[0] < (3600 if key[1] else 300):
                    r["_banner"]=cached[1]
                    return
                try:
                    async with session.get(URL+"/api/convoys/image",params={"id":key[0],"v":key[1]}) as response:
                        response.raise_for_status()
                        if response.content_length and response.content_length>8*1024*1024: return
                        art=bytearray()
                        async for chunk in response.content.iter_chunked(65536):
                            art.extend(chunk)
                            if len(art)>8*1024*1024: return
                        with Image.open(io.BytesIO(art)) as check: check.verify()
                        image=bytes(art)
                        banner_cache[key]=(time.monotonic(),image)
                        while len(banner_cache)>12:
                            del banner_cache[min(banner_cache,key=lambda k:banner_cache[k][0])]
                        r["_banner"]=image
                        print("LIVE CALENDAR BANNER OK:",r["id"],len(image))
                except Exception as exc:
                    print("LIVE CALENDAR BANNER ERROR:",str(exc)[:150])
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
                await asyncio.gather(*(load_banner(session,r) for r in rows[:3]))
            picture=await asyncio.to_thread(render,rows,now)
            image_bytes=picture.getvalue()
            file=discord.File(picture,filename="live-calendar.jpg")
            embed=discord.Embed(title=MARKER,color=0x26baff)
            embed.description=("Next departure: <t:"+str(int(date(rows[0]["depart_at"]).timestamp()))+":R>" if rows else "No upcoming convoys.")
            
            view=discord.ui.View(timeout=None)
            view.add_item(discord.ui.Button(label="View events and RSVP",url=URL+"/convoys"))
            view.add_item(discord.ui.Button(label="VTC Hub / Parking",url=URL+"/vtc-hub/events"))
            existing=None
            if last_message and last_message[0]==channel.id:
                try:
                    candidate=await channel.fetch_message(last_message[1])
                    if candidate.author.id==bot.user.id and (candidate.content.startswith(MARKER) or any(e.title==MARKER for e in candidate.embeds)):
                        existing=candidate
                except discord.NotFound:
                    last_message=None
            if not existing:
                async for msg in channel.history(limit=100):
                    if msg.author.id==bot.user.id and (msg.content.startswith(MARKER) or any(e.title==MARKER for e in msg.embeds)):
                        existing=msg; break
            if existing:
                message=await existing.edit(content=MARKER+chr(10)+embed.description,embeds=[],attachments=[file],view=view)
            else:
                message=await channel.send(content=MARKER+chr(10)+embed.description,file=file,view=view)
            verified=await channel.fetch_message(message.id)
            last_message=(verified.channel.id,verified.id)
            if len(verified.attachments)!=1 or verified.attachments[0].size!=len(image_bytes):
                raise RuntimeError("Calendar attachment readback size mismatch")
            if not image_verified:
                exact=await verified.attachments[0].read()
                if hashlib.sha256(exact).digest()!=hashlib.sha256(image_bytes).digest():
                    raise RuntimeError("Calendar attachment readback hash mismatch")
                image_verified=True
                print("LIVE CALENDAR IMAGE VERIFIED: V5",len(image_bytes),"bytes",hashlib.sha256(image_bytes).hexdigest())
            print("LIVE CALENDAR UPDATED: V5",len(rows),"events",sum(bool(r.get("_banner")) for r in rows[:3]),"visible banners", "channel",verified.channel.id,"message",verified.id,"attachments",len(verified.attachments),"image bytes",len(image_bytes))
        except Exception as exc:
            print("LIVE CALENDAR ERROR:",type(exc).__name__,str(exc)[:200])
    @bot.listen("on_ready")
    async def start_calendar():
        if not refresh.is_running(): refresh.start()

