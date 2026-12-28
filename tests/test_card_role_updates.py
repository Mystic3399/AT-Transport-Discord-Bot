import ast
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import AsyncMock
import pytest
import tachograph

@pytest.mark.parametrize('name,expected',[
 ('ʟᴇᴀᴅ ɪᴛ ꜱᴜᴘᴘᴏʀᴛ / ᴅʀɪᴠᴇʀ','LEAD IT SUPPORT'),
 ('Recruitment Manager','RECRUITMENT MANAGER'),
 ('Events Manager','EVENTS MANAGER'),
 ('Lead IT Server Support','LEAD IT SERVER SUPPORT'),
 ('Lead IT Server Support/Driver','LEAD IT SERVER SUPPORT'),
 ('Owner | Chief Executive Officer','A&T OWNER'),
 ('Co-Owner | Chief Operator Officer','CO-OWNER'),
 ('Driver Dispatcher','DISPATCHER'),
 ('Horizon Wolf','DRIVER'),
 ('','DRIVER'),
 ('Night Shift Operations Manager','NIGHTS MANAGER'),
 ('Management','MANAGEMENT'),
 ('LEADERSHIP & STAFF','DRIVER'),
])
def test_company_titles_and_decorative_dividers(name,expected):
    assert tachograph.company_role(N(id=42,guild=N(owner_id=1),roles=[N(name=name)]))==expected

@pytest.mark.asyncio
async def test_role_changes_trigger_card_refresh_but_mileage_roles_do_not():
    tree=ast.parse((Path(__file__).resolve().parents[1]/'bot.py').read_text())
    fn=next(n for n in tree.body if getattr(n,'name',None)=='on_member_update')
    fn.decorator_list=[]
    refresh=AsyncMock()
    ns=dict(os=N(getenv=lambda *_:None),bot=N(_welcome_v2_installed=False),GUILD_ID=1,db_pool=object(),tachograph=tachograph,
        refresh_member_role_cards=refresh,sync_member_role_category_dividers=AsyncMock())
    exec(compile(ast.Module(body=[fn],type_ignores=[]),'bot.py','exec'),ns)
    def member(roles): return N(id=42,guild=N(id=1,owner_id=1),roles=[N(id=i,name=n) for i,n in roles],premium_since=None)
    await ns['on_member_update'](member([(1,'Driver')]),member([(1,'Driver'),(2,'Management')]))
    refresh.assert_awaited_once()
    refresh.reset_mock()
    await ns['on_member_update'](member([(1,'Driver')]),member([(1,'Driver'),(3,'Horizon Wolf')]))
    refresh.assert_not_awaited()

@pytest.mark.parametrize('roles,expected',[
 (['Co-Founder','Dispatch & Transport Manager'],'DISPATCH & TRANSPORT MANAGER'),
 (['Co-Founder'],'CO-FOUNDER'),
 (['Recruitment Team'],'RECRUITMENT TEAM'),
 (['Media Team'],'MEDIA TEAM'),
 (['Event Team'],'EVENTS TEAM'),
 (['Dispatch Team'],'DISPATCH TEAM'),
 (['Co-Founder','General Manager'],'A&T GENERAL MANAGER'),
 (['Co-Owner','Co-Founder'],'CO-OWNER'),
])
def test_current_company_hierarchy_and_honorary_role(roles,expected):
    assert tachograph.company_role(N(id=42,guild=N(owner_id=1),roles=[N(name=n) for n in roles]))==expected

@pytest.mark.parametrize("role,label",[
    ("A&T Owner","A&T OWNER"),("A&T General Manager","A&T GENERAL MANAGER"),
    ("Human Resources Manager (HR)","HUMAN RESOURCES MANAGER (HR)"),
    ("HR Manager | Human Resources","HUMAN RESOURCES MANAGER (HR)"),
    ("Nights Manager","NIGHTS MANAGER"),("Events Team","EVENTS TEAM"),
    ("Recruitment Team","RECRUITMENT TEAM"),("Media Team","MEDIA TEAM"),
    ("Dispatch Team","DISPATCH TEAM"),("Dispatch & Transport Manager","DISPATCH & TRANSPORT MANAGER"),
    ("Events Manager","EVENTS MANAGER"),("Recruitment Manager","RECRUITMENT MANAGER"),
])
def test_exact_requested_live_role_labels(role,label):
    guild=N(id=1,owner_id=1)
    m=N(id=2,guild=guild,roles=[N(name=role),N(name="Management"),N(name="A&T Centurion")])
    assert tachograph.company_titles(m,1)==(label,)
    assert tachograph.company_role(m,1)==label
    m.roles=[N(name="VTC Owner"),N(name="Leadership & Staff"),N(name="A&T Centurion")]
    assert tachograph.company_role(m,1)=="DRIVER"

def test_multiple_titles_primary_priority_and_cofounder():
    m=N(id=2,guild=N(id=1,owner_id=1),roles=[N(name=n) for n in
        ("Recruitment Team","Media Team","A&T General Manager","Co-Founder","Management")])
    assert tachograph.company_titles(m,1)==("A&T GENERAL MANAGER","RECRUITMENT TEAM","MEDIA TEAM","CO-FOUNDER")
    assert tachograph.company_role(m,1)=="A&T GENERAL MANAGER"
    assert tachograph.company_titles(m,99)==()

@pytest.mark.asyncio
async def test_secondary_role_update_also_refreshes_card():
    tree=ast.parse(Path("bot.py").read_text())
    fn=next(n for n in tree.body if getattr(n,"name",None)=="on_member_update")
    fn.decorator_list=[]
    refresh=AsyncMock()
    ns=dict(os=N(getenv=lambda *_:None),bot=N(_welcome_v2_installed=False),GUILD_ID=1,db_pool=object(),
        tachograph=tachograph,refresh_member_role_cards=refresh,sync_member_role_category_dividers=AsyncMock())
    exec(compile(ast.Module(body=[fn],type_ignores=[]),"bot.py","exec"),ns)
    def m(roles):return N(id=2,guild=N(id=1,owner_id=1),roles=[N(id=i,name=n) for i,n in roles],premium_since=None)
    await ns["on_member_update"](m([(7,"Recruitment Manager")]),m([(7,"Recruitment Manager"),(8,"Media Team")]))
    refresh.assert_awaited_once()

@pytest.mark.asyncio
async def test_cached_provider_card_refresh_preserves_selected_edition_and_combined_face():
    import io
    import discord
    tree=ast.parse(Path("bot.py").read_text())
    node=next(n for n in tree.body if getattr(n,"name",None)=="refresh_member_role_cards")
    member=N(id=42,guild=N(id=1))
    def msg(ids):
        return N(author=N(id=10),guild=N(id=1),components=[N(children=[N(custom_id=i) for i in ids])],edit=AsyncMock())
    source=msg(["at:sourcehistory:42:haulmp","at:sources:42"])
    front=msg(["at:tacho:42:back","at:sources:42"])
    other=msg(["at:sourcehistory:43:trucky"])
    class DB:
        def acquire(self):return self
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
    load=AsyncMock(return_value=("haulmp",io.BytesIO(b"png"),{}))
    make=AsyncMock(return_value=io.BytesIO(b"png"))
    ns=dict(db_pool=DB(), GUILD_ID=1,bot=N(cached_messages=[source,front,other],user=N(id=10)),
       provider_cards=N(enabled=lambda:True),load_provider_card=load,make_tachograph=make,
       fetch_driver_profile_stats=AsyncMock(return_value={}),source_card_view=lambda uid,s:("source",s),
       tachograph_view=lambda uid,s:("combined",s),discord=discord,BytesIO=io.BytesIO)
    exec(compile(ast.Module(body=[node],type_ignores=[]),"bot.py","exec"),ns)
    await ns["refresh_member_role_cards"](member)
    load.assert_awaited_once_with(member,"haulmp");make.assert_awaited_once_with(member,{},"front")
    assert source.edit.await_args.kwargs["view"]==("source","haulmp")
    assert front.edit.await_args.kwargs["view"]==("combined","back")
    other.edit.assert_not_awaited()
