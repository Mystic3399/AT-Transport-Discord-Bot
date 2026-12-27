from datetime import datetime,timezone,timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
import copy
import pytest
import haulmp_delivery_observer as h
from haulmp_public_roster import AT_COMPANY_ID, COMPANY_SLUG
CH=111111111111111111
WH=222222222222222222
MSG=333333333333333333
GUILD=444444444444444444
USER_ID='12345678-1234-5678-1234-567812345678'
JOB_ID='87654321-1234-5678-1234-567812345678'
AT=datetime(2026,12,27,17,54,tzinfo=timezone.utc)
ENV={'AT_HAULMP_DELIVERY_OBSERVER_ENABLED':'YES','AT_HAULMP_TRACKER_CHANNEL_ID':str(CH)}

def embed():
    return {'title':'A&T Transport Limited · delivery completed',
      'description':'**Example City → Sample City**\n\n**Example cargo**\nClean run, on time.\n*Driving figures cover recorded sections of this trip.*',
      'footer':{'text':'HaulMP'},'fields':[{'name':'Driver','value':'`example_driver`'},
      {'name':'Distance','value':'907 mi'},{'name':'Paid','value':'€64,116'}]}
def message(data=None, **kw):
    default=dict(id=MSG,guild=SimpleNamespace(id=GUILD),channel=SimpleNamespace(id=CH),
                  webhook_id=WH,created_at=AT,embeds=[SimpleNamespace(to_dict=lambda:embed() if data is None else data)])
    return SimpleNamespace(**(default|kw))
def payload():
    driver={'id':USER_ID,'handle':'example_driver'}
    return {'company':{'id':AT_COMPANY_ID,'slug':COMPANY_SLUG},'roster':[
        {'driver':driver,'kmTotal':20000,'km30':10000,'deliveriesTotal':18,'deliveries30':10,
         'joinedAt':'2026-12-01T00:00:00Z'}],
        'recent':[{'id':JOB_ID,'driver':driver,'origin':'Example City','destination':'Sample City',
            'cargo':'Example cargo','km':1460,'status':'delivered','at':AT.isoformat()}]}
def test_shape_and_public_match():
    hint=h.parse_hint(message())
    assert hint.reported_miles==907
    job=h.corroborate(hint,payload())
    assert job.job_id==JOB_ID and job.kilometres==1460
    e=embed();e['author']={'name':e['title']};e['title']='Example City → Sample City'
    e['description']='**Example cargo**\nClean run'
    assert h.parse_hint(message(e))==hint
@pytest.mark.parametrize('change',['cancelled','wrong_company','wrong_handle','wrong_route','wrong_cargo','wrong_distance','wrong_time','ambiguous','bad_id','prejoin'])
def test_reject_unsupported_or_ambiguous_public_record(change):
    p=payload()
    if change=='cancelled':p['recent'][0]['status']='cancelled'
    elif change=='wrong_company':p['company']['id']='other'
    elif change=='wrong_handle':p['roster'][0]['driver']['handle']='someone_else'
    elif change=='wrong_route':p['recent'][0]['destination']='Other'
    elif change=='wrong_cargo':p['recent'][0]['cargo']='Other'
    elif change=='wrong_distance':p['recent'][0]['km']=200
    elif change=='wrong_time':p['recent'][0]['at']='2026-12-27T17:00:00Z'
    elif change=='ambiguous':p['recent'].append(copy.deepcopy(p['recent'][0]));p['recent'][1]['id']='98765432-1234-5678-1234-567812345678'
    elif change=='bad_id':p['recent'][0]['id']='unknown'
    elif change=='prejoin':p['roster'][0]['joinedAt']='2026-12-28T00:00:00Z'
    assert h.corroborate(h.parse_hint(message()),p) is None
@pytest.mark.parametrize('change',['cancelled','wrong_footer','bad_distance','missing_driver','duplicate_driver','other_format'])
def test_reject_unrecognized_embeds(change):
    e=embed()
    if change=='cancelled':e['title']='A&T Transport Limited · delivery cancelled'
    elif change=='wrong_footer':e['footer']['text']='Other'
    elif change=='bad_distance':e['fields'][1]['value']='907 km'
    elif change=='missing_driver':e['fields'].pop(0)
    elif change=='duplicate_driver':e['fields'].append(e['fields'][0])
    elif change=='other_format':e['description']='no route'
    assert h.parse_hint(message(e)) is None

@pytest.mark.asyncio
async def test_only_exact_channel_webhooks_and_no_unpinned_write(capsys):
    feed=SimpleNamespace(match=AsyncMock(return_value=h.corroborate(h.parse_hint(message()),payload())))
    pool=SimpleNamespace(acquire=lambda:pytest.fail('No database write in discovery'))
    assert await h.observe(message(webhook_id=None),GUILD,pool,env=ENV,source_feed=feed)=='disabled'
    assert await h.observe(message(channel=SimpleNamespace(id=1)),GUILD,pool,env=ENV,source_feed=feed)=='disabled'
    assert await h.observe(message(),1,pool,env=ENV,source_feed=feed)=='disabled'
    assert await h.observe(message(),GUILD,pool,env=ENV|{'AT_V2_ISOLATED_STAGING':'YES'},source_feed=feed)=='disabled'
    assert await h.observe(message(),GUILD,pool,env=ENV|{'AT_HAULMP_TRACKER_WEBHOOK_ID':'123456789012345678'},source_feed=feed)=='wrong_sender'
    assert feed.match.await_count==0
    assert await h.observe(message(),GUILD,pool,env=ENV,source_feed=feed)=='candidate'
    assert feed.match.await_count==1
    output=capsys.readouterr().out
    assert f'webhook_id={WH}' in output and 'no_credit=yes' in output
    assert USER_ID not in output and JOB_ID not in output and 'example_driver' not in output

@pytest.mark.asyncio
async def test_pinned_public_record_insert_only_source_table():
    class Conn:
        execute=AsyncMock(side_effect=['CREATE TABLE','INSERT 0 1','CREATE TABLE','INSERT 0 0'])
    class Lease:
        async def __aenter__(self):return Conn
        async def __aexit__(self,*args):pass
    pool=SimpleNamespace(acquire=lambda:Lease())
    feed=SimpleNamespace(match=AsyncMock(return_value=h.corroborate(h.parse_hint(message()),payload())))
    env=ENV|{'AT_HAULMP_TRACKER_WEBHOOK_ID':str(WH)}
    assert await h.observe(message(),GUILD,pool,env=env,source_feed=feed)=='recorded'
    assert await h.observe(message(),GUILD,pool,env=env,source_feed=feed)=='duplicate'
    queries=Conn.execute.await_args_list
    assert all('haulmp_public_delivery_observations' in q.args[0] for q in queries)
    assert 'ON CONFLICT DO NOTHING' in queries[1].args[0]
    assert queries[1].args[1:5]==(JOB_ID,USER_ID,AT,1460)

@pytest.mark.asyncio
async def test_bounded_feed_coalesces_and_throttles():
    fetch=AsyncMock(side_effect=[payload(),ValueError('unavailable')])
    now=[AT]
    async def sleep(seconds):now[0]+=timedelta(seconds=seconds)
    f=h.BoundedFeed(fetch=fetch,now=lambda:now[0],sleep=sleep)
    assert await f.read(AT)==payload()
    assert await f.read(AT)==payload()
    assert fetch.await_count==1
    now[0]+=timedelta(seconds=10)
    assert await f.read(now[0]) is None
    assert now[0]==AT+timedelta(seconds=60)
    assert await f.read(now[0]) is None
    assert fetch.await_count==2

@pytest.mark.asyncio
async def test_delivery_after_old_snapshot_triggers_fresh_coalesced_fetch():
    older=payload();older['recent']=[]
    fetch=AsyncMock(side_effect=[older,payload()])
    now=[AT-timedelta(seconds=20)]
    async def sleep(seconds):now[0]+=timedelta(seconds=seconds)
    f=h.BoundedFeed(fetch=fetch,now=lambda:now[0],sleep=sleep)
    await f.read(now[0])
    now[0]=AT
    hint=h.parse_hint(message())
    job=await f.match(hint)
    assert job.job_id==JOB_ID and fetch.await_count==2
    assert now[0]==AT+timedelta(seconds=40)
    assert (await f.match(hint)).job_id==JOB_ID
    assert fetch.await_count==2

@pytest.mark.asyncio
async def test_provider_lags_retry_once_and_never_false_credit():
    empty=payload();empty['recent']=[]
    now=[AT]
    async def sleep(seconds):now[0]+=timedelta(seconds=seconds)
    fetch=AsyncMock(side_effect=[empty,payload()])
    f=h.BoundedFeed(fetch=fetch,now=lambda:now[0],sleep=sleep)
    assert (await f.match(h.parse_hint(message()))).job_id==JOB_ID
    assert fetch.await_count==2 and now[0]==AT+timedelta(seconds=70)
    fetch=AsyncMock(return_value=empty)
    f=h.BoundedFeed(fetch=fetch,now=lambda:now[0],sleep=sleep)
    assert await f.match(h.parse_hint(message())) is None
    assert fetch.await_count==2 and f.pending==0

@pytest.mark.asyncio
async def test_bot_entry_point_isolated_before_legacy_webhook_processing(monkeypatch):
    from test_staging_webhook_no_awards_v2 import load_function
    from unittest.mock import AsyncMock
    from types import SimpleNamespace
    for k,v in ENV.items():monkeypatch.setenv(k,v)
    monkeypatch.delenv('AT_V2_ISOLATED_STAGING',raising=False)
    observer=AsyncMock(return_value='candidate')
    monkeypatch.setattr(h,'observe',observer)
    record=AsyncMock()
    commands=AsyncMock()
    ns={'GUILD_ID':GUILD,'db_pool':object(),'record_real_job':record,
        'bot':SimpleNamespace(process_commands=commands)}
    entry=load_function('on_message',ns)
    msg=message()
    await entry(msg)
    observer.assert_awaited_once_with(msg,GUILD,ns['db_pool'])
    record.assert_not_awaited()
    commands.assert_not_awaited()
