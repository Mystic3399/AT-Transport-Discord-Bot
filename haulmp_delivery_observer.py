"""Prospective HaulMP delivery observer, independent of mileage/identity credit.

Discord notifications are hints, not accounting evidence. Only a unique
completed record from the pinned public company API corroborates a hint.
Unpinned webhook discoveries never persist observations. No history fetch,
webhook credentials, Discord-account link, Real/Race or eligibility writes.
"""
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
import re
import unicodedata
from uuid import UUID

import haulmp_public_roster as roster
from unified_distance_units import KM_TO_MILES

SCHEMA = """
CREATE TABLE IF NOT EXISTS haulmp_public_delivery_observations (
    provider_job_id TEXT PRIMARY KEY,
    provider_account_id TEXT NOT NULL,
    delivered_at TIMESTAMPTZ NOT NULL,
    kilometres BIGINT NOT NULL CHECK(kilometres>0),
    origin TEXT NOT NULL,
    destination TEXT NOT NULL,
    cargo TEXT NOT NULL,
    source_message_id BIGINT NOT NULL UNIQUE,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""
@dataclass(frozen=True)
class Hint:
    handle: str
    origin: str
    destination: str
    cargo: str
    reported_miles: int
    at: datetime

def _norm(s):
    return unicodedata.normalize("NFC", s).strip().casefold()

def _plain(s):
    return s.strip().strip("*`").strip()

def _snowflake(value):
    return type(value) is int and 0 < value < 2**63

def _configured(value):
    return int(value) if isinstance(value,str) and re.fullmatch(r"[0-9]{16,19}",value) and _snowflake(int(value)) else None

def channel_enabled(message, guild_id, env=None):
    env=os.environ if env is None else env
    channel=_configured(env.get("AT_HAULMP_TRACKER_CHANNEL_ID"))
    return (env.get("AT_HAULMP_DELIVERY_OBSERVER_ENABLED")=="YES"
        and env.get("AT_V2_ISOLATED_STAGING")!="YES"
        and channel is not None
        and getattr(getattr(message,"guild",None),"id",None)==guild_id
        and getattr(getattr(message,"channel",None),"id",None)==channel
        and _snowflake(getattr(message,"webhook_id",None)))

def parse_hint(message):
    """Parse only complete delivery layout; no invented IDs or mileage."""
    embeds=getattr(message,"embeds",None)
    stamp=getattr(message,"created_at",None)
    if not embeds or len(embeds)!=1 or not isinstance(stamp,datetime) or stamp.tzinfo is None:return None
    try:
        data=embeds[0].to_dict()
        if not isinstance(data,dict):return None
        title=data.get("title","")
        author=data.get("author",{}).get("name","")
        if "A&T Transport Limited · delivery completed" not in (title,author):return None
        if not re.fullmatch(r"HaulMP(?:\s*[•·].*)?",data.get("footer",{}).get("text","")):return None
        desc=data.get("description","")
        if not isinstance(desc,str) or len(desc)>4096:return None
        lines=[_plain(x) for x in desc.splitlines() if _plain(x)]
        # Observed screenshot: route, cargo, then driving details.
        if title=="A&T Transport Limited · delivery completed":
            if len(lines)<2:return None
            route,cargo=lines[:2]
        else:
            if not lines:return None
            route,cargo=_plain(title),lines[0]
        match=re.fullmatch(r"(.{1,200})\s*→\s*(.{1,200})",route)
        if not match or not cargo or len(cargo)>200:return None
        fields={}
        for field in data.get("fields",[]):
            name=field["name"]
            if name in fields:return None
            fields[name]=_plain(field["value"])
        handle=fields["Driver"]
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}",handle):return None
        distance=re.fullmatch(r"(\d{1,3}(?:,\d{3})+|\d{1,8})\s+mi",fields["Distance"])
        if not distance:return None
        miles=int(distance[1].replace(",",""))
        if miles<=0:return None
        return Hint(handle.casefold(),match[1].strip(),match[2].strip(),cargo,miles,stamp)
    except (AttributeError,KeyError,TypeError,ValueError):return None

def corroborate(hint,payload):
    """Use provider stable IDs and km, not rounded Discord miles."""
    try:
        snapshot=roster.parse_public_company(payload,expected_company_id=roster.AT_COMPANY_ID)
        report=roster._parse_report_snapshot(payload,datetime.now(timezone.utc))
        members=[member_id for member_id,(handle,_) in report.members.items() if handle==hint.handle]
        if len(members)!=1:return None
        member=members[0]
        candidates=[]
        for job in snapshot.recent:
            if job.haulmp_id!=member or job.status.casefold() not in ("completed","delivered"):continue
            if not 0<job.kilometres<10**9 or job.at<snapshot.members[member].joined_at:continue
            if abs(job.at-hint.at)>timedelta(minutes=10):continue
            if tuple(map(_norm,(job.origin,job.destination,job.cargo)))!=tuple(map(_norm,(hint.origin,hint.destination,hint.cargo))):continue
            if abs(Decimal(job.kilometres)*KM_TO_MILES-Decimal(hint.reported_miles))>Decimal(1):continue
            # Job ID is the API's unique source record key, not Discord ID.
            if str(UUID(job.job_id)).casefold()!=job.job_id.casefold():continue
            candidates.append(job)
        return candidates[0] if len(candidates)==1 else None
    except (KeyError,ValueError,TypeError,AttributeError):return None

class BoundedFeed:
    """Event-driven, coalesced API reads, at most one request per minute.

    A snapshot fetched before a delivery cannot corroborate a new delivery.
    Wait for the next bounded refresh, then permit one delayed retry in case
    the provider publishes the completed record after sending the webhook.
    Do not run a timer or poll when no real deliveries arrive.
    """
    MIN_INTERVAL=timedelta(seconds=60)
    PUBLICATION_DELAY=timedelta(seconds=10)
    MAX_PENDING=32
    def __init__(self,fetch=roster._read_report_payload,now=lambda:datetime.now(timezone.utc),sleep=asyncio.sleep):
        self.fetch=fetch
        self.now=now
        self.sleep=sleep
        self.lock=asyncio.Lock()
        self.last_attempt=None
        self.checked_at=None
        self.payload=None
        self.pending=0
    async def read(self,not_before):
        async with self.lock:
            now=self.now()
            if not_before>now+timedelta(minutes=2):return None
            if self.checked_at is not None and self.checked_at>=not_before:
                return self.payload
            due=not_before
            if self.last_attempt is not None:
                due=max(due,self.last_attempt+self.MIN_INTERVAL)
            delay=max(0,(due-now).total_seconds())
            if delay:
                await self.sleep(delay)
            self.payload=None
            self.checked_at=self.now()
            try:self.payload=await self.fetch()
            except (roster._PublicReportTransient,ValueError,TypeError,asyncio.TimeoutError):pass
            finally:self.last_attempt=self.now()
            return self.payload
    async def match(self,hint):
        if self.pending>=self.MAX_PENDING:return None
        self.pending+=1
        try:
            data=await self.read(hint.at+self.PUBLICATION_DELAY)
            job=corroborate(hint,data) if data is not None else None
            if job is not None:return job
            # A single bounded retry shares the same global interval. No
            # refresh loops, no history scraping, and no tentative credit.
            data=await self.read(self.now()+timedelta(seconds=1))
            return corroborate(hint,data) if data is not None else None
        finally:self.pending-=1
feed=BoundedFeed()

async def observe(message, guild_id, pool, *, env=None, source_feed=None):
    """No historical read. Unpinned sender can only yield a discovery log."""
    env=os.environ if env is None else env
    if not channel_enabled(message,guild_id,env):return "disabled"
    raw_pin=env.get("AT_HAULMP_TRACKER_WEBHOOK_ID","")
    pin=_configured(raw_pin)
    if raw_pin and pin is None:return "invalid_pin"
    if pin is not None and message.webhook_id!=pin:return "wrong_sender"
    hint=parse_hint(message)
    if hint is None:return "not_delivery"
    job=await (feed if source_feed is None else source_feed).match(hint)
    if job is None:return "not_corroborated"
    if pin is None:
        # Sender snowflake is non-secret metadata. Do not print message contents,
        # usernames, job IDs, or API payloads.
        print(f"HAULMP SOURCE CANDIDATE: webhook_id={message.webhook_id} public_job_match=yes no_credit=yes",flush=True)
        return "candidate"
    if pool is None or not _snowflake(getattr(message,"id",None)):return "not_persisted"
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)
        outcome=await conn.execute("""INSERT INTO haulmp_public_delivery_observations
          (provider_job_id,provider_account_id,delivered_at,kilometres,origin,destination,cargo,source_message_id)
          VALUES($1,$2,$3,$4,$5,$6,$7,$8) ON CONFLICT DO NOTHING""",
          job.job_id,job.haulmp_id,job.at,job.kilometres,job.origin,job.destination,job.cargo,message.id)
    status="recorded" if outcome=="INSERT 0 1" else "duplicate"
    print(f"HAULMP SOURCE DELIVERY: {status} no_credit=yes",flush=True)
    return status
