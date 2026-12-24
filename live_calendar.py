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
from availability_calendar import monthly_snapshot, MARKER as AVAILABILITY_MARKER
from availability_art import render_availability, board_key, board_alt
from calendar_roadbook import roadbook_embed
from calendar_layout import calendar_embeds, verify_layout, embedded_attachment_data

async def load_availability(overview,now):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
        async with session.get(URL+"/api/v3/public-events") as response:
            response.raise_for_status();public=await response.json()
    return monthly_snapshot(overview,public,now)

# The user asked to combine the two bot-owned posts. Delete only this known,
# superseded standalone after verified delivery of both graphics together.
OLD_AVAILABILITY_CHANNEL=1577767126897266698
OLD_AVAILABILITY_MESSAGE=1585566897842167932

def availability_attachment(message):
    if not message:
        return None
    explicit=next((a for a in message.attachments if a.filename.startswith("at-availability-") and a.filename.endswith(".jpg")),None)
    if explicit:
        return explicit
    # Discord omits an attachment from Message.attachments when it is used
    # inside an embed. Recover only our board on the same channel from the
    # fetched bot-owned message's official CDN image data.
    data=embedded_attachment_data([e.to_dict() for e in message.embeds], message.channel.id)
    return discord.Attachment(data=data,state=message._state) if data else None

def install(bot):
    banner_cache = {}
    last_message = None
    image_verified = False
    cleanup_done = False
    verified_board_id = None
    @tasks.loop(minutes=1)
    async def refresh():
        nonlocal last_message,image_verified,cleanup_done,verified_board_id
        try:
            channel_id=os.getenv("LIVE_CALENDAR_CHANNEL_ID","")
            if not channel_id.isdigit(): return
            channel=bot.get_channel(int(channel_id)) or await bot.fetch_channel(int(channel_id))
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
                async with session.get(URL+"/api/public/overview") as response:
                    response.raise_for_status(); data=await response.json()
            snapshot=None
            try:
                snapshot=await load_availability(data,datetime.now(timezone.utc))
            except Exception as exc:
                print("LIVE AVAILABILITY ERROR:",type(exc).__name__,str(exc)[:160],flush=True)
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
            roadbook_payload=roadbook_embed(rows,now,data.get("calendarEvents",[]))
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
            # Keep the date board attached until published commitments or the
            # UK calendar date change; only the small timestamp and countdown
            # image need updating each minute. The explicit embed layout places
            # live calendar first, roadbook second and annual availability last.
            prior_board=availability_attachment(existing)
            board=None
            new_board_bytes=None
            expected_board_name=None
            if snapshot:
                expected_board_name=f"at-availability-{board_key(snapshot)}.jpg"
                if prior_board and prior_board.filename==expected_board_name:
                    board=prior_board
                else:
                    picture_board=await asyncio.to_thread(render_availability,snapshot)
                    new_board_bytes=picture_board.getvalue()
                    board=discord.File(picture_board,filename=expected_board_name,description=board_alt(snapshot)[:1024])
            elif prior_board:
                board=prior_board
                expected_board_name=prior_board.filename
            attachments=([board] if board else [])+[file]
            message_text=MARKER+chr(10)+embed.description
            stamp=datetime.now(timezone.utc)
            if snapshot:
                availability_text=f"Checked {stamp.astimezone(UK).strftime('%d %b %Y %H:%M %Z')} (<t:{int(stamp.timestamp())}:R>). Clear dates show no published clash; confirm with Event Team."
            elif board:
                availability_text="Availability sync delayed — last verified date board retained."
            else:
                availability_text=None
            layout=calendar_embeds(roadbook_payload,expected_board_name if board else None,availability_text)
            embeds=[discord.Embed.from_dict(item) for item in layout]
            if existing:
                message=await existing.edit(content=message_text,embeds=embeds,attachments=attachments,view=view,allowed_mentions=discord.AllowedMentions.none())
            else:
                message=await channel.send(content=message_text,files=attachments,embeds=embeds,view=view,allowed_mentions=discord.AllowedMentions.none())
            verified=await channel.fetch_message(message.id)
            last_message=(verified.channel.id,verified.id)
            verify_layout([e.to_dict() for e in verified.embeds],layout)
            print("LIVE CALENDAR LAYOUT VERIFIED: calendar → roadbook"+(" → annual availability" if board else ""), "channel",verified.channel.id,"message",verified.id,flush=True)
            print("LIVE ROADBOOK UPDATED:",len(rows),"convoys",len(roadbook_payload['fields']),"fields","channel",verified.channel.id,"message",verified.id,flush=True)
            attached_calendar=next((a for a in verified.attachments if a.filename=="live-calendar.jpg"),None)
            attached_board=availability_attachment(verified) if board else None
            if not attached_calendar or attached_calendar.size!=len(image_bytes):
                raise RuntimeError("Calendar attachment readback size mismatch")
            if board and (not attached_board or attached_board.filename!=expected_board_name):
                raise RuntimeError("Availability board missing from combined post")
            if not image_verified:
                exact=await attached_calendar.read()
                if hashlib.sha256(exact).digest()!=hashlib.sha256(image_bytes).digest():
                    raise RuntimeError("Calendar attachment readback hash mismatch")
                image_verified=True
                print("LIVE CALENDAR IMAGE VERIFIED: V5",len(image_bytes),"bytes",hashlib.sha256(image_bytes).hexdigest())
            if attached_board and (new_board_bytes is not None or verified_board_id!=attached_board.id):
                exact=await attached_board.read()
                with Image.open(io.BytesIO(exact)) as check: check.verify()
                if new_board_bytes is not None and hashlib.sha256(exact).digest()!=hashlib.sha256(new_board_bytes).digest():
                    raise RuntimeError("Availability image readback hash mismatch")
                verified_board_id=attached_board.id
                print("LIVE AVAILABILITY ART VERIFIED:",expected_board_name,len(exact),"bytes",hashlib.sha256(exact).hexdigest(),"attachment",attached_board.id,flush=True)
            if attached_board:
                print("LIVE AVAILABILITY BOARD REFERENCE:",attached_board.id,"reused",bool(prior_board and prior_board.id==attached_board.id),flush=True)
            print("LIVE CALENDAR UPDATED: V5",len(rows),"events",sum(bool(r.get("_banner")) for r in rows[:3]),"visible banners", "channel",verified.channel.id,"message",verified.id,"attachments",len(verified.attachments),"image bytes",len(image_bytes))
            if snapshot and attached_board:
                print("LIVE AVAILABILITY COMBINED:",snapshot['months'][0]['month'],"12 months","channel",verified.channel.id,"message",verified.id,"graphics",2,"board",expected_board_name,"as of",now.isoformat(),flush=True)
                if not cleanup_done and channel.id==OLD_AVAILABILITY_CHANNEL:
                    try:
                        old=await channel.fetch_message(OLD_AVAILABILITY_MESSAGE)
                        if old.id!=verified.id and old.author.id==bot.user.id and old.content==AVAILABILITY_MARKER:
                            await old.delete()
                            print("LIVE AVAILABILITY SUPERSEDED POST REMOVED:",old.id,flush=True)
                    except discord.NotFound:
                        print("LIVE AVAILABILITY SUPERSEDED POST ALREADY ABSENT",flush=True)
                    except discord.Forbidden:
                        print("LIVE AVAILABILITY CLEANUP ERROR: missing delete permission",flush=True)
                    cleanup_done=True
        except Exception as exc:
            print("LIVE CALENDAR ERROR:",type(exc).__name__,str(exc)[:200])
    @bot.listen("on_ready")
    async def start_calendar():
        if not refresh.is_running(): refresh.start()


