import ast
import json
from datetime import datetime,timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo
import pytest
import career_details as c
import career_ui
import tachograph
import trailer_catalog
import website_company_bridge as bridge

UK=ZoneInfo('Europe/London')
def row(miles,when,kind='real',provider='trucky',payload=None):
 return dict(job_id='123',discord_user_id=42,miles=Decimal(str(miles)),delivered_at=datetime.fromisoformat(when),mileage_type=kind,provider=provider,source_payload=payload)

def test_monthly_streak_does_not_break_during_an_unfinished_month():
 rows=[row(10000,'2026-09-30T22:30:00+00:00'),row(10000,'2026-10-30T12:00:00+00:00'),row(9999,'2026-11-02T12:00:00+00:00'),row(999999,'2026-11-03T12:00:00+00:00','race')]
 # First delivery falls in September in London, despite BST.
 result=c.summarise(rows,datetime(2026,11,28,tzinfo=UK))
 assert result['targetStreak']==2
 assert result['monthlyRealMiles']==9999
 assert result['bestMonthMiles']==10000
 rows.append(row(1,'2026-11-04T12:00:00+00:00',provider='trucksbook'))
 assert c.summarise(rows,datetime(2026,11,28,tzinfo=UK))['targetStreak']==3
 # A missed completed month ends the streak.
 assert c.summarise(rows,datetime(2027,1,3,tzinfo=UK))['targetStreak']==0

def test_uk_month_boundary_and_fractional_miles():
 rows=[row('6000.6','2026-03-31T23:30:00+00:00'),row('3999.4','2026-04-01T08:00:00+00:00')]
 result=c.summarise(rows,datetime(2026,4,2,tzinfo=UK))
 assert result['monthlyRealMiles']==10000 and result['targetStreak']==1
 assert result['mostMonthlyJobs']==2 and result['monthlyLabel']=='April 2026'

def test_missing_and_nested_route_metadata_remain_truthful():
 unknown=c.delivery(row(12,'2026-11-01T00:00:00+00:00',payload='bad json'))
 assert unknown['game'] is None and unknown['origin']=='' and unknown['destination']==''
 known=c.delivery(row(12,'2026-11-01T00:00:00+00:00',payload=json.dumps({'job_metadata':{'game':'ATS','origin':{'city':{'name':'Seattle'}},'destination':'Spokane','cargo':'Logs'}})))
 assert (known['game'],known['origin'],known['destination'],known['cargo'])==('ATS','Seattle','Spokane','Logs')

@pytest.mark.asyncio
async def test_private_native_view_paginates_filters_and_restricts_viewer():
 data=c.summarise([row(20,'2026-11-01T00:00:00+00:00',kind='race' if i%2 else 'real') for i in range(12)],datetime(2026,11,28,tzinfo=UK))
 data.update(name='Mystic',driverNumber='001',longestJob=5346,monthlyPosition=2,allTimePosition=2)
 view=career_ui.CareerView(data,42)
 assert view.previous.disabled and not view.next.disabled
 assert len(view.embed().fields[-1].value.split('\n\n'))==5
 view.mode='race';view.sync_buttons();assert len(view.rows())==6
 view.page=1;view.sync_buttons();assert view.next.disabled and not view.previous.disabled
 assert len(view.embed().fields[-1].value.split('\n\n'))==1
 interaction=SimpleNamespace(user=SimpleNamespace(id=99),response=SimpleNamespace(send_message=AsyncMock()))
 assert not await view.interaction_check(interaction)
 interaction.response.send_message.assert_awaited_once()
 assert interaction.response.send_message.call_args.kwargs['ephemeral']


def test_signed_card_request_cannot_be_reused_for_another_driver(monkeypatch):
 monkeypatch.setenv('AT_COMMAND_BRIDGE_SECRET','example-secret-for-unit-tests-only-123456')
 monkeypatch.setenv('AT_COMMAND_BRIDGE_ENABLED','true')
 path='/api/driver-card?driver=42&side=front'
 request=SimpleNamespace(method='GET',path_qs=path,headers=bridge.service_headers('GET',path))
 assert bridge.valid_service_request(request)
 request.path_qs='/api/driver-card?driver=43&side=front'
 assert not bridge.valid_service_request(request)
 request.path_qs=path;request.headers['x-at-timestamp']='1'
 assert not bridge.valid_service_request(request)


def test_appearance_settings_cannot_claim_an_unearned_achievement_or_role():
 tree=ast.parse((Path(__file__).resolve().parents[1]/'bot.py').read_text())
 node=next(n for n in tree.body if getattr(n,'name',None)=='validate_career_settings')
 ns=dict(tachograph=tachograph,career_details=c,trailer_catalog=trailer_catalog)
 exec(compile(ast.Module(body=[node],type_ignores=[]),'bot.py','exec'),ns)
 member=SimpleNamespace(roles=[SimpleNamespace(name='Driver')]);profile=dict(permanent_achievements=(40000,),race_permanent_achievements=())
 settings=dict(truckKey=tachograph.truck_keys()[0],division='Transport',featuredAchievement=40000,featuredTrack='real',countryCode='GB')
 assert ns['validate_career_settings'](member,profile,settings)[0]
 settings['featuredAchievement']=100000;assert not ns['validate_career_settings'](member,profile,settings)[0]
 settings['featuredAchievement']=40000;settings['featuredTrack']='race';assert not ns['validate_career_settings'](member,profile,settings)[0]
 settings['featuredAchievement']=None;settings['division']='Recovery';assert not ns['validate_career_settings'](member,profile,settings)[0]
 settings['division']='Transport';settings['truckKey']='../../other-user';assert not ns['validate_career_settings'](member,profile,settings)[0]

@pytest.mark.asyncio
async def test_career_projection_serializes_real_records_and_preserves_automatic_selection():
 tree=ast.parse((Path(__file__).resolve().parents[1]/'bot.py').read_text())
 node=next(n for n in tree.body if getattr(n,'name',None)=='assemble_hub_career')
 raw=[row('10000.75','2026-11-01T10:00:00+00:00',payload={'job_metadata':{'game':'ATS','origin':'Seattle','destination':'Spokane'}})]
 data=c.summarise(raw,datetime(2026,11,28,tzinfo=UK))
 fake_c=SimpleNamespace(fetch=AsyncMock(return_value={42:data}),division_choices=c.division_choices)
 ns=dict(career_details=fake_c,tachograph=tachograph,trailer_catalog=trailer_catalog,GUILD_ID=1,
  fetch_period_rankings=AsyncMock(return_value=[dict(discord_user_id=43,real_miles=20000),dict(discord_user_id=42,real_miles=10000)]),
  leaderboard_period_bounds=lambda period:(None,None),datetime=datetime,timezone=timezone,
  website_company_bridge=SimpleNamespace(cached_hub_link=lambda uid:dict(name='Mystic',url='https://at-transport-ltd.com/drivers-hub/profile/42')))
 import math
 ns['math']=math
 exec(compile(ast.Module(body=[node],type_ignores=[]),'bot.py','exec'),ns)
 member=SimpleNamespace(id=42,display_name='[001] CEO | Mystic',roles=[SimpleNamespace(name='Owner')],guild=SimpleNamespace(id=1))
 profile=dict(real_miles=174023,trucky_race_miles=Decimal('18915.99'),jobs_completed=207,longest_job_distance=5346,permanent_achievements=(40000,100000),race_permanent_achievements=())
 prefs=dict(truck_key=tachograph.truck_keys()[0],country_code='GB',featured_achievement=None)
 result=await ns['assemble_hub_career'](SimpleNamespace(fetchval=AsyncMock(return_value=2)),member,profile,prefs)
 assert result['featuredAutomatic'] is True
 assert result['featuredAchievement']==100000
 assert result['name']=='Mystic' and result['driverNumber']=='001'
 assert result['monthlyPosition']==2 and result['allTimePosition']==2
 assert result['raceRank']['remaining']==3585
 assert result['deliveries'][0]['origin']=='Seattle'
 assert result['accounts'][-1]['provider']=='Drivers Hub'
 assert json.loads(json.dumps(result))['raceMiles']==18915.99

@pytest.mark.asyncio
async def test_themed_career_keeps_artwork_while_deliveries_change():
 data=c.summarise([row(20,'2026-11-01T00:00:00+00:00') for _ in range(8)],datetime(2026,11,28,tzinfo=UK))
 data.update(name='Mystic',driverNumber='001')
 view=career_ui.CareerView(data,42,themed=True)
 assert len(view.embeds())==2
 assert view.embeds()[0].image.url=='attachment://at-career-summary.png'
 assert len(view.embeds()[1].fields)==1
 response=SimpleNamespace(edit_message=AsyncMock())
 await view.go_next(SimpleNamespace(response=response))
 args=response.edit_message.call_args.kwargs
 assert 'attachments' not in args  # Discord retains the original uploaded artwork.
 assert args['embeds'][0].image.url=='attachment://at-career-summary.png'
 assert 'Page 2/2' in args['embeds'][1].fields[0].name
 assert view.next.disabled


def test_themed_artwork_renders_uploaded_photo_and_handles_long_identity():
 from io import BytesIO
 from PIL import Image
 import career_summary_art
 photo=BytesIO();Image.new('RGB',(30,50),'#dd1155').save(photo,'PNG')
 data=dict(name='Long driver name '*12,driverNumber='001',role='Lead IT Server Support / Driver',division='Transport',realMiles=174023,raceMiles=18915.99,monthlyRealMiles=64984,targetPercent=649.8,targetStreak=3)
 output=career_summary_art.render(data,photo.getvalue())
 with Image.open(output) as actual:
  assert actual.size==(1000,620)
  assert actual.getpixel((110,210))==(221,17,85)
 # An unreadable uploaded photo safely uses an initial instead.
 with Image.open(career_summary_art.render(data,b'invalid')) as fallback:
  assert fallback.size==(1000,620)


def test_signed_settings_body_cannot_be_changed(monkeypatch):
 monkeypatch.setenv('AT_COMMAND_BRIDGE_SECRET','example-secret-for-unit-tests-only-123456')
 monkeypatch.setenv('AT_COMMAND_BRIDGE_ENABLED','true')
 path='/api/driver-career-settings';body='{"discordUserId":"42","settings":{"truckKey":"volvo-fh6"}}'
 request=SimpleNamespace(method='POST',path_qs=path,headers=bridge.service_headers('POST',path,body))
 assert bridge.valid_service_request(request,body)
 assert not bridge.valid_service_request(request,body.replace('42','43'))
 assert not bridge.valid_service_request(request,'')

@pytest.mark.asyncio
async def test_website_settings_persist_for_the_target_driver():
 tree=ast.parse((Path(__file__).resolve().parents[1]/'bot.py').read_text())
 node=next(n for n in tree.body if getattr(n,'name',None)=='build_hub_career')
 prefs={'truck_key':'scania-s-wrecker','preferences_updated_at':datetime(2026,1,1,tzinfo=timezone.utc)}
 class Connection:
  def transaction(self):return self
  async def __aenter__(self):return self
  async def __aexit__(self,*args):pass
  async def fetchval(self,*args):return None
  async def execute(self,sql,uid,truck,*args):
   assert uid==42
   prefs['truck_key']=truck
 connection=Connection()
 class Pool:
  def acquire(self):return connection
 async def appearance(*args):return prefs.copy()
 async def assemble(conn,member,profile,settings):return {'truckKey':settings['truck_key']}
 ns=dict(trailer_catalog=trailer_catalog,db_pool=Pool(),fetch_driver_profile_stats=AsyncMock(return_value={}),fetch_card_career_details=AsyncMock(return_value={}),tachograph=SimpleNamespace(appearance=appearance),validate_career_settings=lambda *a:(True,'Applied'),assemble_hub_career=assemble,datetime=datetime)
 exec(compile(ast.Module(body=[node],type_ignores=[]),'bot.py','exec'),ns)
 settings=dict(truckKey='volvo-fh6',countryCode='GB',division='Transport',revision='new-truck',changedAt='2026-11-28T14:00:00Z')
 updated=await ns['build_hub_career'](SimpleNamespace(id=42),settings)
 assert updated['truckKey']=='volvo-fh6' and updated['preferencesStatus']=='Applied'
 assert (await ns['build_hub_career'](SimpleNamespace(id=42)))['truckKey']=='volvo-fh6'
 assert updated['appliedPreferenceRevision']=='new-truck'

def test_landscape_assets_cover_every_fleet_selection():
 from PIL import Image
 import career_summary_art
 for key in tachograph.truck_keys():
  path=tachograph.ART/'landscapes'/f'{key}.webp'
  with Image.open(path) as artwork:
   assert artwork.width/artwork.height>=2.9, key
   artwork.verify()
 # A selected truck uses the dedicated wide artwork rather than its portrait.
 data=dict(name='Driver',truckKey='volvo-fh6')
 with Image.open(career_summary_art.render(data)) as image:
  assert image.size==(1000,620)

@pytest.mark.asyncio
async def test_trucksbook_saved_verified_route_reaches_discord_card_without_credit_changes():
    legacy=row(103,'2026-12-24T00:00:00+00:00',provider='trucksbook')
    observed=dict(account_id='456',distance=103,unit='mi',stats_type='Real, WoTr',
                  origin='Calais',destination='Paris',game='ETS2',cargo='Pet Food')
    legacy['source_history']=json.dumps([observed,observed])
    data=c.summarise([legacy],datetime(2026,12,27,tzinfo=UK))
    data.update(name='Test',driverNumber='001',longestJob=103,monthlyPosition=1,allTimePosition=1)
    assert data['monthlyRealMiles']==103
    card=career_ui.CareerView(data,42).embed()
    assert 'Calais → Paris' in card.fields[-1].value
    assert '103 mi' in card.fields[-1].value
    for invalid in ([dict(observed,distance=104)],[dict(observed,account_id=None)],
                    [dict(observed,unit='km')],[dict(observed,stats_type='Race')],
                    [observed,dict(observed,destination='Berlin')],
                    [observed,dict(observed,account_id='789')]):
        assert c.delivery(dict(legacy,source_history=invalid))['origin']==''
    assert c.delivery(dict(legacy,source_history=[observed],source_payload={'job_metadata':{
        'origin':'Dover','destination':'London'}}))['origin']=='Dover'


def test_legacy_source_without_route_merges_exact_enriched_observation():
    legacy=row(1955,'2026-12-26T23:51:35+00:00',provider='trucksbook')
    original=dict(account_id='456',distance=1955,unit='mi',stats_type='Real',cargo='Polystyrene Boxes')
    enriched=dict(original,origin='Lisboa',destination='Hirtshals',game='ETS2')
    route=c.delivery(dict(legacy,source_history=[original,enriched]))
    assert (route['origin'],route['destination'],route['game'])==('Lisboa','Hirtshals','ETS2')
    assert route['miles']==1955
