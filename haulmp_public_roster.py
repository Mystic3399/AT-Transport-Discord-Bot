"""Read-only adapter for the observed HaulMP public A&T company JSON.

The public endpoint reveals stable HaulMP member and recent delivery IDs but
not Steam/Discord identity. Only independently verified account mapping may
select a driver's mileage. Do not infer ownership from names. No automatic
poller, job credit writer or role mutations.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Mapping
from unified_distance_units import KM_TO_MILES

COMPANY_SLUG='ATransportLtd'
PUBLIC_COMPANY_URL='https://vtc.haulmp.com/api/public/company/ATransportLtd'

def _text(value, field, limit=200):
    if not isinstance(value,str) or not value.strip() or len(value)>limit:
        raise ValueError(f'Invalid HaulMP {field}')
    return value

def _integer(value,field):
    if type(value) is not int or value<0:
        raise ValueError(f'Invalid HaulMP {field}')
    return value

def _timestamp(value):
    try:
        result=datetime.fromisoformat(_text(value,'timestamp').replace('Z','+00:00'))
    except (ValueError,AttributeError):raise ValueError('Invalid HaulMP timestamp') from None
    if result.tzinfo is None: raise ValueError('HaulMP timestamp requires an offset')
    return result

@dataclass(frozen=True)
class Member:
    haulmp_id:str
    joined_at:datetime
    kilometres_total:int
    kilometres_30_days:int
    deliveries_total:int
    deliveries_30_days:int

@dataclass(frozen=True)
class RecentDelivery:
    job_id:str
    haulmp_id:str
    origin:str
    destination:str
    cargo:str
    kilometres:int
    status:str
    at:datetime

@dataclass(frozen=True)
class Snapshot:
    company_id:str
    members:Mapping[str,Member]
    recent:tuple[RecentDelivery,...]

def parse_public_company(payload,*,expected_company_id):
    """Validate observed response fields; reject different company/duplicates.

    The immutable company ID must be pinned by an authorised operator before
    enabling this integration. Ignore names and unrelated private information.
    """
    expected=_text(expected_company_id,'configured company ID',100)
    if not isinstance(payload,dict) or not isinstance(payload.get('company'),dict):
        raise ValueError('Invalid HaulMP company response')
    company=payload['company']
    if _text(company.get('slug'),'company slug').casefold()!=COMPANY_SLUG.casefold() or company.get('id')!=expected:
        raise ValueError('HaulMP company identity mismatch')
    roster=payload.get('roster')
    recent=payload.get('recent')
    if not isinstance(roster,list) or not isinstance(recent,list) or len(roster)>5000 or len(recent)>500:
        raise ValueError('Invalid HaulMP roster or recent deliveries')
    members={}
    for row in roster:
        if not isinstance(row,dict) or not isinstance(row.get('driver'),dict):
            raise ValueError('Invalid HaulMP roster member')
        driver=_text(row['driver'].get('id'),'driver ID',100)
        if driver in members:
            raise ValueError('Duplicate HaulMP roster ID')
        km_total=_integer(row.get('kmTotal'),'kmTotal')
        km30=_integer(row.get('km30'),'km30')
        delivery_total=_integer(row.get('deliveriesTotal'),'deliveriesTotal')
        delivery30=_integer(row.get('deliveries30'),'deliveries30')
        if km30>km_total or delivery30>delivery_total:
            raise ValueError('Inconsistent HaulMP roster counters')
        members[driver]=Member(driver,_timestamp(row.get('joinedAt')),km_total,km30,delivery_total,delivery30)
    jobs={}
    for row in recent:
        if not isinstance(row,dict) or not isinstance(row.get('driver'),dict):
            raise ValueError('Invalid HaulMP recent delivery')
        job=_text(row.get('id'),'delivery ID',100)
        delivery=RecentDelivery(job,_text(row['driver'].get('id'),'driver ID',100),
            _text(row.get('origin'),'origin'),_text(row.get('destination'),'destination'),
            _text(row.get('cargo'),'cargo'),_integer(row.get('km'),'job km'),
            _text(row.get('status'),'job status',100),_timestamp(row.get('at')))
        if job in jobs and jobs[job]!=delivery:raise ValueError('Conflicting HaulMP delivery ID')
        jobs[job]=delivery
    return Snapshot(expected,members,tuple(sorted(jobs.values(),key=lambda x:x.at,reverse=True)))

def source_metrics_for_verified_id(snapshot,*,independently_verified_haulmp_id):
    """Select only a preverified unique HaulMP ID; does NOT verify ownership.

    Requires trusted active Steam/Discord-to-HaulMP mapping and A&T membership.
    Missing/removed membership means unavailable; no fallback by username.
    """
    if independently_verified_haulmp_id is None:return None
    member=snapshot.members.get(independently_verified_haulmp_id)
    if member is None:return None
    def mi(km):return Decimal(km)*KM_TO_MILES
    return dict(scope='HaulMP-reported roster total on A&T company page — company-only vs lifetime not confirmed',
        original_unit='km',kilometres_total=member.kilometres_total,
        kilometres_30_days=member.kilometres_30_days,
        reported_roster_miles=mi(member.kilometres_total),reported_roster_miles_30_days=mi(member.kilometres_30_days),
        at_company_miles_driven=None,
        deliveries_total=member.deliveries_total,deliveries_30_days=member.deliveries_30_days,
        # Public list is bounded; do not sum into an implied complete total.
        recent_post_join_company_page_records=[dict(id=j.job_id,origin=j.origin,destination=j.destination,cargo=j.cargo,
                     kilometres=j.kilometres,miles=mi(j.kilometres),status=j.status,at=j.at)
                for j in snapshot.recent if j.haulmp_id==member.haulmp_id and j.at>=member.joined_at],
        history_is_complete=False)

async def fetch_public_company_snapshot(*,expected_company_id):
    """Explicit single read only; no cookies, redirects, credentials or retries."""
    import aiohttp,json
    from datetime import timezone
    # Check pinned ID before network access, not solely after.
    _text(expected_company_id,'configured company ID',100)
    timeout=aiohttp.ClientTimeout(total=12)
    async with aiohttp.ClientSession(timeout=timeout,cookie_jar=aiohttp.DummyCookieJar()) as session:
        async with session.get(PUBLIC_COMPANY_URL,headers={'Accept':'application/json'},allow_redirects=False) as response:
            if response.status!=200 or response.content_type!='application/json':
                raise ValueError('HaulMP public roster unavailable')
            max_bytes=1_048_576
            parts=[];total=0
            async for chunk in response.content.iter_chunked(65536):
                total+=len(chunk)
                if total>max_bytes:raise ValueError('HaulMP public roster response too large')
                parts.append(chunk)
            payload=json.loads(b''.join(parts))
    return parse_public_company(payload,expected_company_id=expected_company_id),datetime.now(timezone.utc)

# Public membership checks are separate from account ownership and mileage.
# This company pin was observed identically in both A&T public endpoints.
PUBLIC_VTC_URL='https://vtc.haulmp.com/api/public/vtcs/ATransportLtd'
AT_COMPANY_ID='cf343b68-14c9-4e1f-838e-ac683c705b5e'

@dataclass(frozen=True)
class MembershipMatch:
    status:str
    stable_id:str|None=None
    handle:str|None=None

def exact_membership_match(payload,handle,*,expected_company_id=AT_COMPANY_ID):
    """Only canonical public handles, never display names or ownership proof."""
    import re
    from uuid import UUID
    if not isinstance(handle,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,40}',handle):
        return MembershipMatch('invalid')
    if not isinstance(payload,dict) or not isinstance(payload.get('company'),dict):
        return MembershipMatch('unavailable')
    company=payload['company']
    if company.get('id')!=expected_company_id or str(company.get('slug','')).casefold()!=COMPANY_SLUG.casefold():
        return MembershipMatch('unavailable')
    rows=payload.get('members')
    if not isinstance(rows,list) or not rows or len(rows)>5000:
        return MembershipMatch('unavailable')
    handles={}; ids=set()
    for row in rows:
        if not isinstance(row,dict):return MembershipMatch('unavailable')
        name=row.get('handle');stable=row.get('id')
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,40}',name):
            return MembershipMatch('unavailable')
        try:
            if not isinstance(stable,str) or str(UUID(stable)).casefold()!=stable.casefold():return MembershipMatch('unavailable')
        except (ValueError,TypeError,AttributeError):return MembershipMatch('unavailable')
        key=name.casefold()
        if stable.casefold() in ids or key in handles:return MembershipMatch('unavailable')
        ids.add(stable.casefold());handles[key]=(stable,key)
    if handle.casefold() not in handles:return MembershipMatch('not_found')
    stable,canonical=handles[handle.casefold()]
    return MembershipMatch('found',stable,canonical)

async def lookup_membership(handle):
    """One bounded no-credential public API GET; never send the claimed name."""
    import aiohttp,json,asyncio
    timeout=aiohttp.ClientTimeout(total=12)
    try:
        async with aiohttp.ClientSession(timeout=timeout,cookie_jar=aiohttp.DummyCookieJar()) as session:
            async with session.get(PUBLIC_VTC_URL,headers={'Accept':'application/json','User-Agent':'A&T Transport Discord membership check'},allow_redirects=False) as response:
                if response.status!=200 or response.content_type!='application/json':return MembershipMatch('unavailable')
                parts=[];total=0
                async for chunk in response.content.iter_chunked(65536):
                    total+=len(chunk)
                    if total>1_048_576:return MembershipMatch('unavailable')
                    parts.append(chunk)
                payload=json.loads(b''.join(parts))
        return exact_membership_match(payload,handle)
    except (aiohttp.ClientError,asyncio.TimeoutError,ValueError,TypeError):
        return MembershipMatch('unavailable')
