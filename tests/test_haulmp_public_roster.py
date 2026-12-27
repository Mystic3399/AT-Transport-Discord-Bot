import copy
from decimal import Decimal
import pytest
import haulmp_public_roster as h
from unified_distance_units import KM_TO_MILES

def fixture():
    return {'company':{'id':'company-demo','slug':'ATransportLtd'},'roster':[
      {'driver':{'id':'driver-1','displayName':'SAME NAME','country':'ignored'},
       'joinedAt':'2026-12-01T12:00:00Z','role':'driver','kmTotal':1500,'km30':500,'deliveriesTotal':5,'deliveries30':2},
      {'driver':{'id':'driver-2','displayName':'SAME NAME'},
       'joinedAt':'2026-12-02T12:00:00Z','role':'driver','kmTotal':0,'km30':0,'deliveriesTotal':0,'deliveries30':0}],
      'recent':[{'id':'job-1','driver':{'id':'driver-1','displayName':'SAME NAME'},'origin':'A','destination':'B','cargo':'cargo',
                 'km':100,'status':'example-provider-status','at':'2026-12-03T12:00:00Z'}]}

def test_no_identity_match_by_display_name_and_no_false_zero():
    result=h.parse_public_company(fixture(),expected_company_id='company-demo')
    assert h.source_metrics_for_verified_id(result,independently_verified_haulmp_id=None) is None
    assert h.source_metrics_for_verified_id(result,independently_verified_haulmp_id='SAME NAME') is None
    assert h.source_metrics_for_verified_id(result,independently_verified_haulmp_id='driver-removed') is None
    partial=h.source_metrics_for_verified_id(result,independently_verified_haulmp_id='driver-1')
    assert partial['reported_roster_miles']==Decimal(1500)*KM_TO_MILES
    assert partial['reported_roster_miles_30_days']==Decimal(500)*KM_TO_MILES
    assert not partial['history_is_complete'] and len(partial['recent_post_join_company_page_records'])==1
    assert partial['recent_post_join_company_page_records'][0]['status']=='example-provider-status'
    assert all(x not in partial for x in ('real','race','rank','eligible','displayName','country'))
    zero=h.source_metrics_for_verified_id(result,independently_verified_haulmp_id='driver-2')
    assert zero['reported_roster_miles']==Decimal(0)

@pytest.mark.parametrize('value',[True,-1,100.1,'100',None])
def test_reject_bad_distance(value):
    p=fixture();p['roster'][0]['kmTotal']=value
    with pytest.raises(ValueError):h.parse_public_company(p,expected_company_id='company-demo')

def test_company_pin_and_duplicates():
    p=fixture()
    with pytest.raises(ValueError):h.parse_public_company(p,expected_company_id='unknown')
    p['company']['slug']='another-company'
    with pytest.raises(ValueError):h.parse_public_company(p,expected_company_id='company-demo')
    p=fixture();p['roster'].append(copy.deepcopy(p['roster'][0]))
    with pytest.raises(ValueError):h.parse_public_company(p,expected_company_id='company-demo')
    p=fixture();p['recent'].append(copy.deepcopy(p['recent'][0]))
    assert len(h.parse_public_company(p,expected_company_id='company-demo').recent)==1
    p['recent'][1]['km']=101
    with pytest.raises(ValueError):h.parse_public_company(p,expected_company_id='company-demo')

def test_haulmp_only_verified_member_does_not_claim_prejoin_or_lifetime_as_at_mileage():
    p=fixture()
    p['roster'][0]['kmTotal']=10000
    p['recent'][0]['status']='delivered'
    prejoin=copy.deepcopy(p['recent'][0]);prejoin.update(id='prejoin',at='2026-11-30T12:00:00Z',km=8000)
    independent=copy.deepcopy(p['recent'][0]);independent['id']='other-driver';independent['driver']['id']='driver-2'
    p['recent'] += [prejoin,independent]
    snapshot=h.parse_public_company(p,expected_company_id='company-demo')
    result=h.source_metrics_for_verified_id(snapshot,independently_verified_haulmp_id='driver-1')
    assert result['reported_roster_miles']==10000*KM_TO_MILES
    assert result['at_company_miles_driven'] is None
    assert 'company-only vs lifetime not confirmed' in result['scope']
    assert [j['id'] for j in result['recent_post_join_company_page_records']]==['job-1']
    assert not any(key in result for key in ('real','race','eligible','rank','permanent_achievements'))
    assert h.source_metrics_for_verified_id(snapshot,independently_verified_haulmp_id=None) is None

def membership_fixture():
    return {'company':{'id':h.AT_COMPANY_ID,'slug':'ATransportLtd'},'members':[
        {'id':'12345678-1234-5678-1234-567812345678','handle':'Driver_One','display_name':'Example'},
        {'id':'12345678-1234-5678-1234-567812345679','handle':'Driver_Two','display_name':'Example'}]}

def test_exact_canonical_handle_only():
    p=membership_fixture()
    found=h.exact_membership_match(p,'driver_ONE')
    assert found.status=='found' and found.stable_id==p['members'][0]['id'] and found.handle=='driver_one'
    assert h.exact_membership_match(p,'Driver').status=='not_found'
    assert h.exact_membership_match(p,'Example').status=='not_found'
    assert h.exact_membership_match(p,'invalid name').status=='invalid'
    assert not hasattr(found,'verified')

@pytest.mark.parametrize('mutation',['duplicate_handle','duplicate_id','missing_handle','missing_id','wrong_company','wrong_slug','empty'])
def test_membership_fails_closed(mutation):
    p=membership_fixture()
    if mutation=='duplicate_handle':p['members'][1]['handle']='DRIVER_ONE'
    elif mutation=='duplicate_id':p['members'][1]['id']=p['members'][0]['id']
    elif mutation=='missing_handle':del p['members'][1]['handle']
    elif mutation=='missing_id':del p['members'][1]['id']
    elif mutation=='wrong_company':p['company']['id']='other'
    elif mutation=='wrong_slug':p['company']['slug']='other'
    else:p['members']=[]
    assert h.exact_membership_match(p,'Driver_One').status=='unavailable'

@pytest.mark.asyncio
async def test_live_adapter_uses_one_fixed_public_request_and_no_claim_in_url(monkeypatch):
    import aiohttp,json
    class Response:
        status=200
        content_type='application/json'
        async def __aenter__(self):return self
        async def __aexit__(self,*unused):pass
        @property
        def content(self):return self
        async def iter_chunked(self,unused):
            yield json.dumps(membership_fixture()).encode()
    calls=[]
    class Session:
        def __init__(self,**kw):assert isinstance(kw['cookie_jar'],aiohttp.DummyCookieJar)
        async def __aenter__(self):return self
        async def __aexit__(self,*unused):pass
        def get(self,url,**kw):calls.append((url,kw));return Response()
    monkeypatch.setattr(aiohttp,'ClientSession',Session)
    result=await h.lookup_membership('Driver_One')
    assert result.status=='found'
    assert len(calls)==1 and calls[0][0]==h.PUBLIC_VTC_URL
    assert calls[0][1]['allow_redirects'] is False
    assert set(calls[0][1]['headers'])=={'Accept','User-Agent'}
    assert 'Driver_One' not in str(calls)

def report_fixture():
    return {'company':{'id':h.AT_COMPANY_ID,'slug':h.COMPANY_SLUG},'roster':[
        {'driver':{'id':'12345678-1234-5678-1234-567812345678','handle':'Driver_One','displayName':'Not a handle'},'kmTotal':2000},
        {'driver':{'id':'12345678-1234-5678-1234-567812345679','handle':'Driver_Two'},'kmTotal':0}
    ],'recent':[{'private':'ignored'}]}


@pytest.mark.asyncio
async def test_report_cache_exact_match_and_explicit_zero():
    p=report_fixture();calls=[]
    async def fetch():
        calls.append(1)
        return p
    cache=h._PublicReportCache(fetch=fetch)
    first,second=[row['driver']['id'] for row in p['roster']]
    assert (await cache.report(first,'wrong')).status=='unavailable'
    r=await cache.report(first,'DRIVER_ONE')
    assert r.status=='fresh' and r.miles==2000*KM_TO_MILES
    assert (await cache.report(second,'Driver_Two')).miles == 0
    assert (await cache.report(second,'Driver_One')).miles is None
    assert (await cache.report(first,'Not a handle')).miles is None
    assert len(calls)==1
    assert not hasattr(cache._snapshot,'recent')
    assert 'Not a handle' not in str(cache._snapshot)


@pytest.mark.asyncio
@pytest.mark.parametrize('mutation',['missing','rename','changed-id','duplicate-handle','duplicate-id','bad-km','wrong-company'])
async def test_report_cache_never_uses_stale_after_authoritative_change(mutation):
    from datetime import datetime,timezone,timedelta
    p=report_fixture()
    clock=[datetime.now(timezone.utc)]
    async def fetch(): return p
    cache=h._PublicReportCache(fetch=fetch,now=lambda:clock[0])
    first=p['roster'][0]['driver']['id']
    assert (await cache.report(first,'Driver_One')).miles is not None
    clock[0]+=timedelta(minutes=5)
    if mutation=='missing':p['roster'].pop(0)
    if mutation=='rename':p['roster'][0]['driver']['handle']='Renamed'
    if mutation=='changed-id':p['roster'][0]['driver']['id']='12345678-1234-5678-1234-567812345680'
    if mutation=='duplicate-handle':p['roster'][1]['driver']['handle']='DRIVER_ONE'
    if mutation=='duplicate-id':p['roster'][1]['driver']['id']=first
    if mutation=='bad-km':p['roster'][0]['kmTotal']=True
    if mutation=='wrong-company':p['company']['id']='other'
    result=await cache.report(first,'Driver_One')
    assert result.status=='unavailable' and result.miles is None


@pytest.mark.asyncio
async def test_report_coalesces_refresh_timeout_stale_and_recovers_decrease():
    import asyncio
    from datetime import datetime,timezone,timedelta
    clock=[datetime.now(timezone.utc)]
    calls=[]
    p=report_fixture()
    failed=False
    async def fetch():
        calls.append(1)
        await asyncio.sleep(.01)
        if failed:raise asyncio.TimeoutError()
        return p
    cache=h._PublicReportCache(fetch=fetch,now=lambda:clock[0])
    first=p['roster'][0]['driver']['id']
    async def many():return await asyncio.gather(*[cache.report(first,'Driver_One') for _ in range(20)])
    results=await many()
    assert len(calls)==1 and all(x.status=='fresh' for x in results)
    original=results[0]
    clock[0]+=timedelta(minutes=5)
    failed=True
    results=await many()
    assert len(calls)==2 and all(x.status=='stale' and x.checked_at==original.checked_at for x in results)
    clock[0]+=timedelta(minutes=11)
    results=await many()
    assert len(calls)==3 and all(x.status=='unavailable' and x.miles is None for x in results)
    failed=False
    clock[0]+=timedelta(minutes=5)
    p['roster'][0]['kmTotal']=1200
    fresh=await cache.report(first,'Driver_One')
    assert fresh.status=='fresh' and fresh.miles==1200*KM_TO_MILES


@pytest.mark.asyncio
async def test_report_rejects_malformed_input_before_fetch():
    async def fetch():raise AssertionError('Unexpected network call')
    cache=h._PublicReportCache(fetch=fetch)
    for identity,handle in [(None,'Driver'),('invalid','Driver'),('12345678-1234-5678-1234-567812345678','https://evil.com')]:
        assert (await cache.report(identity,handle)).status=='unavailable'

@pytest.mark.asyncio
@pytest.mark.parametrize('response_type',['valid','malformed','too_large','redirect','timeout','5xx'])
async def test_report_network_fixed_bounded_no_private_inputs(monkeypatch,response_type):
    import aiohttp, json, asyncio
    calls=[]
    class Response:
        status=503 if response_type=='5xx' else 302 if response_type=='redirect' else 200
        content_type='application/json'
        async def __aenter__(self):
            if response_type=='timeout':raise asyncio.TimeoutError()
            return self
        async def __aexit__(self,*unused):pass
        @property
        def content(self):return self
        async def iter_chunked(self,unused):
            if response_type=='malformed':yield b'{{'
            elif response_type=='too_large':yield b'x'*1_048_577
            else:yield json.dumps(report_fixture()).encode()
    class Session:
        def __init__(self,**kw):
            assert isinstance(kw['cookie_jar'],aiohttp.DummyCookieJar)
            assert kw['timeout'].total==12
        async def __aenter__(self):return self
        async def __aexit__(self,*unused):pass
        def get(self,url,**kw):
            calls.append((url,kw));return Response()
    monkeypatch.setattr(aiohttp,'ClientSession',Session)
    cache=h._PublicReportCache(fetch=h._read_report_payload)
    first=report_fixture()['roster'][0]['driver']['id']
    result=await cache.report(first,'Driver_One')
    assert result.status==('fresh' if response_type=='valid' else 'unavailable')
    assert len(calls)==1 and calls[0][0]==h.PUBLIC_COMPANY_URL
    assert calls[0][1]['allow_redirects'] is False
    assert set(calls[0][1]['headers'])=={'Accept','User-Agent'}
    assert first not in str(calls) and 'Driver_One' not in str(calls)
