"""Test actual Discord render entry points and proof of non-crediting."""
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import patch
from PIL import Image
import provider_cards as pc
import tachograph
import legacy_cards as art


def sample():
    return dict(driver_number=17,country_code='GB',truck_key='volvo-fh6',role='DISPATCH & TRANSPORT MANAGER',
                status='Verified',mileage={'real':Decimal('12345.5'),'race':Decimal('6789.6'),'jobs':42,
                    'history':[dict(origin='Calais',destination='Barcelona',miles=791.2,type='real',game='ETS2',cargo='Metal',deliveredAt='2026-12-27T23:10:00+00:00')]},
                real_rank=tachograph.progression(39999),race_rank=tachograph.progression(59999,race=True))


def test_actual_entrypoints_render_all_cards_and_history():
    r=sample()
    for source in ('trucksbook','trucky','haulmp'):
        for back in (False,True):
            with Image.open(pc.render('[999] Demo',source,r,back)) as img:
                assert img.size==((1584,993) if back else (1584,1113))
    master=pc.master_record({'real_miles':39999,'trucky_race_miles':'59999.99'},dict(Steam='Verified',Discord='Connected',TrucksBook='Verified',Trucky='Pending verification',HaulMP='Selected — review pending',**{'Drivers Hub':'Connected'}),'DEMO')
    with Image.open(pc.render_combined('Demo',{**master,**{'truck_key':'volvo-fh6'}})) as img:
        assert img.size==(1584,1113)
    with Image.open(pc.render_career('Demo',{'real_miles':39999,'trucky_race_miles':'59999.99'}, {},17)) as img:
        assert img.size==(1584,993)


def test_pending_no_source_miles_or_route_leak_and_only_authoritative_number():
    r=sample();r.update(status='Linked — verification pending')
    with patch.object(art,'_text',wraps=art._text) as line:
        pc.render('[999] Demo','trucky',r)
        strings=[str(c.args[2]) for c in line.call_args_list]
        assert 'DRIVER 017' in strings and 'DEMO' in strings
        assert 'DRIVER 999' not in strings
        assert '12,345' not in strings and '6,789' not in strings and '42' not in strings
        assert not any('CALAIS' in x.upper() for x in strings)
        assert 'CONNECTED' in strings and 'MILEAGE VERIFICATION PENDING' in strings
    with patch.object(art,'_text',wraps=art._text) as line:
        pc.render('[999] Demo','trucky',r,True)
        strings=[str(c.args[2]) for c in line.call_args_list]
        assert not any('CALAIS' in x.upper() for x in strings)


def test_master_and_haulmp_display_public_miles_separately_without_credit():
    r=sample();r.update(status='Selected — review pending',haulmp_public_report={'miles':Decimal('500000.19'),'status':'stale',
        'checked_at':datetime(2026,12,27,23,10,tzinfo=timezone.utc)})
    master=pc.master_record({'real_miles':39999,'trucky_race_miles':'59999.99'},{'HaulMP':'Selected — review pending'},'DEMO')
    master['haulmp_public_report']=r['haulmp_public_report']
    with patch.object(art,'_text',wraps=art._text) as line:
        pc.render_combined('Demo',master)
        strings=[str(c.args[2]) for c in line.call_args_list]
        assert {'39,999','59,999','500,000','SEPARATE TRACKER • STALE','PENDING'}<=set(strings)
        assert 'MODS: 40K COMBINED REAL OR 60K TRUCKY RACE' in strings
        assert master['real']==39999 and master['race']==Decimal('59999.99') and not master['eligible_mileage']
        line.reset_mock()
        pc.render('Demo','haulmp',{**r,'real_rank':None,'race_rank':None})
        strings=[str(c.args[2]) for c in line.call_args_list]
        assert '500,000' in strings and 'HAULMP REPORTED TOTAL • STALE' in strings and 'HAULMP TOTAL MILEAGE TRACKER' in strings
        assert 'SEPARATE HAULMP TOTAL • NOT COMBINED WITH REAL / RACE' in strings
        assert not any('OWNERSHIP PENDING' in x or 'NO CREDIT' in x for x in strings)
        assert 'REAL MILES' not in strings and 'RACE MILES' not in strings


def test_badge_progression_uses_company_mileage_not_source_subtotal():
    r=sample()
    with patch.object(art.tachograph,'badge',wraps=tachograph.badge) as badge:
        with patch.object(art.tachograph,'race_badge',wraps=tachograph.race_badge) as race_badge:
            pc.render('Demo','trucky',r)
            assert badge.call_args_list[0].args[0]==35000
            assert race_badge.call_args.args[0]==35000
    with patch.object(art,'_text',wraps=art._text) as line:
        pc.render('Demo','trucksbook',r,True)
        strings=[str(c.args[2]) for c in line.call_args_list]
        assert 'CALAIS → BARCELONA' in strings and '791.2 mi' in strings
        assert any('27 Dec 2026' in s for s in strings)

def test_invalid_mileage_unavailable_not_zero():
    for value in (None,Decimal('NaN'),Decimal('-1'),Decimal('Infinity'),'invalid'):
        assert art._num(value)=='UNAVAILABLE'
    assert art._num(0)=='0'


def test_legacy_uses_actual_selected_truck_and_country():
    r=sample()
    with patch.object(art.Image,'open',wraps=art.Image.open) as opened:
        pc.render('Demo','trucky',{**r,'truck_key':'daf-xg-plus','country_code':'AU'})
        paths=[str(c.args[0]) for c in opened.call_args_list]
        assert any(path.endswith('legacy/edition-scenes/trucky/daf-xg-plus.webp') or path.endswith('legacy/scenes/daf-xg-plus.webp') for path in paths)
    with patch.object(art,'_text',wraps=art._text) as text:
        pc.render('Demo','haulmp',{**r,'truck_key':'kenworth-w900-highway-killer','country_code':'US','real_rank':None,'race_rank':None})
        strings=[str(c.args[2]) for c in text.call_args_list]
        assert 'UNITED STATES OF AMERICA' in strings
        assert any('KENWORTH W900' in x for x in strings)
        assert 'REAL MILES' not in strings and 'RACE MILES' not in strings


def test_legacy_all_eight_templates_and_26_vehicle_assets_are_available():
    from pathlib import Path
    for source in ('combined','trucksbook','trucky','haulmp'):
        for side in ('front','back'):
            with Image.open(art.ART / f'{source}-{side}.webp') as img:
                assert img.size==(1584,993)
    for key in tachograph.truck_keys():
        with Image.open(art.ART/'scenes'/(key+'.webp')) as img:
            assert img.mode=='RGB' and img.size==(1200,800)
            img.verify()
    import hashlib
    scenes=list((art.ART/'scenes').glob('*.webp'))
    assert len(scenes)==len(tachograph.truck_keys())
    assert len({hashlib.sha256(f.read_bytes()).digest() for f in scenes})==len(scenes)
    # Exact model selection for every established truck key, across all card layouts.
    for key in tachograph.truck_keys():
        canvas=Image.new('RGB',(1584,993))
        assert art._vehicle(canvas,{'truck_key':key},(805,181,1507,654))==tachograph.available_trucks()[key].upper()

def test_private_source_history_paginates_retained_receipts_and_hides_pending():
    history=[{'origin':f'Origin {i}','destination':f'Dest {i}','miles':100+i,
              'type':'race','game':'ATS','cargo':'Freight','deliveredAt':'2026-12-27T23:10:00+00:00'} for i in range(9)]
    r=sample();r['mileage']={**r['mileage'],'history':history}
    assert pc.history_pages('trucky',r)==3
    with patch.object(art,'_text',wraps=art._text) as text:
        pc.render('Demo','trucky',r,True,1)
        strings=[str(c.args[2]) for c in text.call_args_list]
        assert 'ORIGIN 4 → DEST 4' in strings and 'ORIGIN 7 → DEST 7' in strings
        assert 'ORIGIN 0 → DEST 0' not in strings and 'ORIGIN 8 → DEST 8' not in strings
        assert 'PRIVATE HISTORY • PAGE 2/3' in strings
    r['status']='Linked — verification pending'
    assert pc.history_pages('trucky',r)==1
    with patch.object(art,'_text',wraps=art._text) as text:
        pc.render('Demo','trucky',r,True,1)
        strings=[str(c.args[2]) for c in text.call_args_list]
        assert not any('ORIGIN ' in v for v in strings)
        assert 'NO VERIFIED SOURCE RECEIPTS' in strings

def test_career_reverse_uses_real_earned_thresholds_and_all_rank_art():
    p={'real_miles':135000,'trucky_race_miles':59000,'permanent_achievements':(40000,),
       'race_permanent_achievements':(),'monthly_real_miles':12500,'monthly_target':10000}
    with patch.object(art.tachograph,'club_insignia',wraps=tachograph.club_insignia) as clubs, \
         patch.object(art,'_text',wraps=art._text) as text:
        pc.render_career('[999] Demo',p,{},17)
        assert clubs.call_args_list[0].args==(40000,True)
        assert clubs.call_args_list[1].args==(100000,False)
        strings=[str(c.args[2]) for c in text.call_args_list]
        assert 'DRIVER 017 • DEMO' in strings
        assert '135,000 MI' in strings and '59,000 MI' in strings
        assert 'TARGET MET' in strings
        for m in tachograph.MILES:
            assert tachograph.threshold_key(m).upper() in strings

def test_haulmp_reverse_never_exposes_unverified_private_history_or_claims_credit():
    r=sample();r.update(status='Selected — review pending',haulmp_public_report={'miles':Decimal('239392'),'status':'fresh','checked_at':datetime(2026,12,27,23,10,tzinfo=timezone.utc)})
    with patch.object(art,'_text',wraps=art._text) as text:
        pc.render('Demo','haulmp',r,True)
        strings=[str(c.args[2]) for c in text.call_args_list]
        assert {'239,392','CONFIRMED','PENDING','NOT CREDITED','PERSONAL JOB HISTORY NOT AVAILABLE'}<=set(strings)
        assert not any('CALAIS' in v.upper() for v in strings)
        assert '12,345' not in strings and '6,789' not in strings


async def _private_view_checks():
    import ast
    import discord
    from pathlib import Path
    from types import SimpleNamespace as NS
    from unittest.mock import AsyncMock
    node=next(n for n in ast.parse(Path('bot.py').read_text()).body
              if isinstance(n,ast.ClassDef) and n.name=='ProviderHistoryView')
    ns={'discord':discord,'GUILD_ID':111,'db_pool':object()}
    exec(compile(ast.Module(body=[node],type_ignores=[]),'bot.py','exec'),ns)
    view=ns['ProviderHistoryView'](17,'trucky',0,3)
    try:
        assert view.previous.disabled and not view.next.disabled
        interaction=NS(guild_id=111,user=NS(id=18),response=NS(send_message=AsyncMock()))
        assert not await view.interaction_check(interaction)
        interaction.response.send_message.assert_awaited_once_with('Only this driver can view their source history.',ephemeral=True)
        interaction.user.id=17
        assert await view.interaction_check(interaction)
        interaction.guild_id=112
        assert not await view.interaction_check(interaction)
    finally:view.stop()

def test_private_page_view_checks_driver_and_guild():
    import asyncio
    asyncio.run(_private_view_checks())


def test_names_render_all_editions_without_changing_account_status():
    status={'Steam':'Verified','Discord':'Connected','TrucksBook':'A&T tracking linked','Trucky':'Verified','HaulMP':'Selected — review pending','Drivers Hub':'Connected'}
    accounts={'trucksbook':{'name':'RoadbookDemo','status':status['TrucksBook']},'trucky':{'name':'TruckyDemo','status':'Verified'},'haulmp':{'name':'ConvoyDemo','status':status['HaulMP']}}
    names=pc.connection_names({'steam_display_name':'SteamDemo'},accounts,'discorddemo',status)
    assert names=={'Steam':'SteamDemo','Discord':'discorddemo','TrucksBook':'RoadbookDemo','Trucky':'TruckyDemo','HaulMP':'ConvoyDemo'}
    master=pc.master_record({'real_miles':39999,'trucky_race_miles':59999},status,'DEMO')
    master.update(connection_names=names,truck_key='volvo-fh6')
    with patch.object(art,'_text',wraps=art._text) as text:
        pc.render_combined('Demo',master)
        strings={str(c.args[2]) for c in text.call_args_list}
        assert set(names.values())<=strings
        assert 'CONNECTED' in strings and not ({'TRACKING LINKED','VERIFIED','MEMBER CONFIRMED'} & strings)
        for source,account in accounts.items():
            for back in (False,True):
                text.reset_mock()
                pc.render('Demo',source,{**sample(),**account},back)
                assert 'ACCOUNT: '+account['name'] in {str(c.args[2]) for c in text.call_args_list}
    assert art._account_line('trucky',{'status':'Not linked','name':'OldName'})=='ACCOUNT NOT LINKED'
    for value in (None,'123456789','secret@example.com','https://example.com','__unlinked_driver_42__','Trucky Driver'):
        assert art._account_name(value) is None
    assert art._account_name('MixedCase_Truck')=='MixedCase_Truck'
    assert art._account_name('Long'+('X'*200))=='Long'+('X'*96)


def test_hub_identity_only_from_current_signed_profile_link():
    profile={'real_miles':100,'trucky_race_miles':0,'linked_accounts':[{'provider':'Drivers Hub','name':'HubDemo','status':'Linked'}]}
    status={'Drivers Hub':'Connected'}
    names=pc.connection_names(profile,{},'discorddemo',status)
    assert names['Drivers Hub']=='HubDemo'
    master=pc.master_record(profile,status,'DEMO')
    master['connection_names']=names
    with patch.object(art,'_text',wraps=art._text) as text:
        pc.render_combined('Demo',master)
        assert 'HubDemo' in {c.args[2] for c in text.call_args_list}
        profile['linked_accounts'][0]['name']='private@example.com'
        master['connection_names']=pc.connection_names(profile,{},'discorddemo',status)
        text.reset_mock()
        pc.render_combined('Demo',master)
        strings={c.args[2] for c in text.call_args_list}
        assert 'private@example.com' not in strings and 'LINKED PROFILE' in strings
    for state in ('Not linked','Status unavailable'):
        assert 'Drivers Hub' not in pc.connection_names(profile,{},'discorddemo',{'Drivers Hub':state})
    profile['linked_accounts'].append(dict(profile['linked_accounts'][0]))
    assert 'Drivers Hub' not in pc.connection_names(profile,{},'discorddemo',status)
