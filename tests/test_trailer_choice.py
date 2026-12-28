import ast
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,patch
import discord
from discord.ext import commands
from PIL import Image
import pytest
import trailer_catalog as tc
import tachograph
import legacy_cards as art
import career_summary_art

@pytest.fixture
def fleet(tmp_path,monkeypatch):
    scene=tmp_path/'scenes';scene.mkdir()
    trailers=tmp_path/'trailer-scenes';trailers.mkdir()
    def make(p,color): Image.new('RGB',(1200,800),color).save(p)
    for truck in ('volvo-fh6','scania-s-wrecker','volvo-fh16-heavy-haul','daf-xf'):
        make(scene/f'{truck}.webp','navy')
    for truck,trailer in [('volvo-fh6','reefer'),('volvo-fh6','flatbed'),('volvo-fh6','low-loader-blade'),('volvo-fh16-heavy-haul','low-loader-blade'),('scania-s-wrecker','reefer')]:
        make(trailers/f'{truck}--{trailer}.webp','red')
    monkeypatch.setattr(tc,'ART',tmp_path)
    return tmp_path

def test_compatible_catalog_fails_closed(fleet):
    assert tc.available('volvo-fh6')=={'auto':'Default — Dry Box','reefer':'Refrigerated Trailer','flatbed':'Flatbed'}
    assert tc.available('scania-s-wrecker')=={'auto':'Fixed Underlift Recovery'}
    assert set(tc.available('volvo-fh16-heavy-haul'))=={'auto','low-loader-blade'}
    assert not tc.resolve('volvo-fh6','low-loader-blade')
    assert not tc.resolve('daf-xf','reefer')
    assert tc.resolve('volvo-fh6','Refrigerated Trailer')=='reefer'
    assert tc.resolve('volvo-fh6','Dry Box')=='auto'
    assert tc.chosen('volvo-fh6','../invalid')=='auto'
    assert tc.chosen('daf-xf','reefer')=='auto'
    assert tc.chosen('volvo-fh6',['reefer'])=='auto'
    assert tc.available('../volvo-fh6')=={}
    assert tc.scene_path('volvo-fh6','reefer')==fleet/'trailer-scenes'/'volvo-fh6--reefer.webp'
    assert tc.scene_path('volvo-fh6','tanker')==fleet/'scenes'/'volvo-fh6.webp'

def test_selected_trailer_actually_draws_scene(fleet):
    canvas=Image.new('RGB',(1584,993))
    art._vehicle(canvas,{'truck_key':'volvo-fh6','trailer_key':'reefer'},(805,181,1507,654))
    red,green,blue=canvas.getpixel((1000,400))
    assert red>230 and green<20 and blue<20
    assert 'REFRIGERATED' in art._vehicle_caption({'truck_key':'volvo-fh6','trailer_key':'reefer'},'VOLVO FH6')
    with patch.object(art.Image,'open',wraps=art.Image.open) as opened:
        career_summary_art.render({'driverNumber':'001','name':'Driver','truckKey':'volvo-fh6','trailerKey':'reefer'})
        assert any(str(c.args[0]).endswith('volvo-fh6--reefer.webp') for c in opened.call_args_list)

@pytest.mark.asyncio
async def test_hybrid_trailer_command_persists_own_preference(fleet):
    nodes=[node for node in ast.parse(Path('bot.py').read_text()).body if getattr(node,'name',None) in {'card_change','change_trailer','trailer_autocomplete'}]
    conn=NS(execute=AsyncMock(),fetchval=AsyncMock(return_value='volvo-fh6'))
    class Context:
        async def __aenter__(self): return conn
        async def __aexit__(self,*args): pass
    conn.transaction=lambda:Context()
    appearance=AsyncMock(return_value={'truck_key':'volvo-fh6','trailer_key':'auto'})
    profile=AsyncMock(return_value={})
    bot=commands.Bot(command_prefix='!',intents=discord.Intents.none())
    ns=dict(bot=bot,discord=discord,trailer_catalog=tc,tachograph=NS(appearance=appearance),GUILD_ID=1,db_pool=NS(acquire=lambda:Context()),fetch_driver_profile_stats=profile)
    exec(compile(ast.Module(body=nodes,type_ignores=[]),'bot.py','exec'),ns)
    command=bot.tree.get_command('change').get_command('trailer')
    assert command.parameters[0].autocomplete
    assert bot.get_command('change trailer')
    ctx=NS(guild=NS(id=1),author=NS(id=42,bot=False),interaction=None,reply=AsyncMock())
    callback=ns['change_trailer'].callback
    await callback(ctx,trailer='reefer')
    assert conn.execute.call_args.args[1:]==(42,'reefer')
    assert 'truck_key' not in conn.execute.call_args.args[0]
    conn.execute.reset_mock()
    await callback(ctx,trailer='low-loader-blade')
    await callback(ctx,trailer='../../invalid')
    conn.execute.assert_not_awaited()
    profile.return_value=None
    await callback(ctx,trailer='reefer')
    conn.execute.assert_not_awaited()
    profile.return_value={}
    ctx.guild.id=2
    await callback(ctx,trailer='reefer')
    conn.execute.assert_not_awaited()
    interaction=NS(guild_id=1,user=NS(id=42,bot=False))
    opts=await ns['trailer_autocomplete'](interaction,'')
    assert {x.value for x in opts}=={'auto','reefer','flatbed'}
    assert conn.fetchval.call_args.args[1:]==(42,)
    assert len(opts)<=25
    assert await ns['trailer_autocomplete'](NS(guild_id=2,user=interaction.user),'')==[]

def test_bridge_validates_only_compatible_trailer(fleet):
    import career_details as c
    node=next(n for n in ast.parse(Path('bot.py').read_text()).body if getattr(n,'name',None)=='validate_career_settings')
    ns=dict(tachograph=tachograph,career_details=c,trailer_catalog=tc)
    exec(compile(ast.Module(body=[node],type_ignores=[]),'bot.py','exec'),ns)
    member=NS(roles=[NS(name='Driver')]); profile={}
    valid=ns['validate_career_settings']
    settings=dict(truckKey='volvo-fh6',division='Transport',trailerKey='reefer')
    assert valid(member,profile,settings)[0]
    for key in ['tanker','../invalid',[],None]:
        settings['trailerKey']=key
        assert not valid(member,profile,settings)[0]
    settings.pop('trailerKey')
    assert valid(member,profile,settings)[0]

@pytest.mark.asyncio
async def test_heavy_truck_autocomplete_normalizes_multiplication_sign(monkeypatch):
    nodes=[node for node in ast.parse(Path('bot.py').read_text()).body if getattr(node,'name',None) in {'card_change','change_truck','truck_autocomplete'}]
    keys=['volvo-fh6','volvo-fh16-heavy-haul','scania-s-8x4-heavy-haul','man-tgx-8x4-heavy-haul']
    monkeypatch.setattr(tachograph,'truck_keys',lambda:keys)
    bot=commands.Bot(command_prefix='!',intents=discord.Intents.none())
    ns=dict(bot=bot,discord=discord,trailer_catalog=tc,tachograph=tachograph)
    exec(compile(ast.Module(body=nodes,type_ignores=[]),'bot.py','exec'),ns)
    for query in ('8x4','8×4','heavy'):
        choices=await ns['truck_autocomplete'](None,query)
        assert {x.value for x in choices}==set(keys[1:])
        assert len(choices)<=25
    assert tachograph.resolve_truck('Scania S 8x4 Heavy Haul')=='scania-s-8x4-heavy-haul'

@pytest.mark.asyncio
async def test_website_omitting_trailer_preserves_compatible_and_resets_incompatible(fleet):
    from datetime import datetime,timezone
    node=next(n for n in ast.parse(Path('bot.py').read_text()).body if getattr(n,'name',None)=='build_hub_career')
    prefs={'truck_key':'volvo-fh6','trailer_key':'reefer','preferences_updated_at':datetime(2026,1,1,tzinfo=timezone.utc)}
    class Conn:
        def transaction(self):return self
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def fetchval(self,*args):return None
        async def execute(self,sql,uid,truck,country,achievement,track,division,trailer):
            assert uid==42 and 'trailer_key=$7' in sql
            prefs.update(truck_key=truck,trailer_key=trailer)
    conn=Conn()
    ns=dict(db_pool=NS(acquire=lambda:conn),fetch_driver_profile_stats=AsyncMock(return_value={}),
            fetch_card_career_details=AsyncMock(return_value={}),
            tachograph=NS(appearance=AsyncMock(side_effect=lambda *a:prefs.copy())),trailer_catalog=tc,
            validate_career_settings=lambda *a:(True,'Applied'),
            assemble_hub_career=AsyncMock(side_effect=lambda c,m,p,pr:pr.copy()),datetime=datetime)
    exec(compile(ast.Module(body=[node],type_ignores=[]),'bot.py','exec'),ns)
    settings=dict(truckKey='volvo-fh6',division='Transport',changedAt='2026-12-28T10:00:00Z')
    out=await ns['build_hub_career'](NS(id=42),settings)
    assert out['trailer_key']=='reefer'
    settings['trailerKey']='flatbed'
    out=await ns['build_hub_career'](NS(id=42),settings)
    assert out['trailer_key']=='flatbed'
    settings.pop('trailerKey');settings['truckKey']='daf-xf'
    out=await ns['build_hub_career'](NS(id=42),settings)
    assert out['trailer_key']=='auto'

def test_classic_renderer_preserves_explicit_trailer_art(fleet):
    with patch.object(art.Image,'open',wraps=art.Image.open) as opened:
        tachograph.render('Driver',{}, {'truck_key':'volvo-fh6','trailer_key':'reefer'}, 'front','DRIVER')
        assert any(str(c.args[0]).endswith('volvo-fh6--reefer.webp') for c in opened.call_args_list)


def test_production_fleet_has_complete_distinct_compatible_scenes():
    """No selectable trailer may point to absent or another combination's art."""
    from PIL import Image
    import hashlib
    matrix=tc.matrix(tachograph.available_trucks())
    assert len(matrix)>=30 and len(tc.HEAVY)>=5
    paths=set()
    hashes=set()
    for truck,choices in matrix.items():
        assert 'auto' in choices
        assert len(choices)==1 if truck in tc.RECOVERY else len(choices)>=2
        for selected in choices:
            path=tc.scene_path(truck,selected)
            assert path.is_file()
            with Image.open(path) as im:
                assert im.size==(1200,800) and im.mode=='RGB'
                im.verify()
            paths.add(path)
            hashes.add(hashlib.sha256(path.read_bytes()).digest())
    assert len(paths)==sum(map(len,matrix.values()))==len(hashes)
    assert len(paths)>=60
    assert set((tc.ART/'trailer-scenes').glob('*.webp')).issubset(paths)
