from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
import pytest
import account_unlink as unlink


def member(*roles,uid=2):
    return SimpleNamespace(id=uid,bot=False,guild=SimpleNamespace(owner_id=1),roles=[SimpleNamespace(name=n) for n in roles])


def test_unlink_is_owners_and_management_only():
    assert unlink.allowed(member(uid=1))
    assert unlink.allowed(member('Management'))
    assert unlink.allowed(member('Co-Owner | Chief Operator Officer'))
    assert not unlink.allowed(member('Recruitment Manager'))
    assert not unlink.allowed(member('Server Moderator'))
    assert not unlink.allowed(member('━━ 👑 LEADERSHIP & STAFF ━━'))


@pytest.mark.asyncio
async def test_target_resolves_a_private_registration_channel_to_its_driver():
    conn=SimpleNamespace(fetch=AsyncMock(return_value=[dict(discord_user_id=123456789012345678)]))
    guild=SimpleNamespace(get_member=lambda uid:None)
    assert await unlink.resolve_target(conn,guild,'<#223456789012345678>')==123456789012345678
    assert await unlink.resolve_target(conn,guild,'<@123456789012345678>')==123456789012345678
    with pytest.raises(ValueError): await unlink.resolve_target(conn,guild,'arbitrary-username')


class DB:
    acquire=lambda self:self
    transaction=lambda self:self
    async def __aenter__(self):return self
    async def __aexit__(self,*args):pass
    fetchrow=AsyncMock()
    fetchval=AsyncMock(return_value=True)
    def __init__(self):self.execute=AsyncMock()


@pytest.mark.asyncio
@pytest.mark.parametrize('scope',['trucksbook','trucky','haulmp','steam','all'])
async def test_unlink_only_removes_selected_identity_tables_never_career_history(scope):
    db=DB()
    with patch.object(unlink,'snapshot',AsyncMock(return_value=({},'fingerprint','{}'))):
        await unlink.unlink(db,2,1,scope,'fingerprint')
    sql=[c.args[0].lower() for c in db.execute.call_args_list]
    assert 'insert into driver_account_unlink_audit' in sql[0]
    for forbidden in ('driver_progress','processed_jobs','permanent_achievements','hall_of_fame','credit_ledger','mileage_totals','driver_card_preferences'):
        assert not any(forbidden in query for query in sql)
    steam_deleted=any('delete from unified_steam_links' in q for q in sql)
    assert steam_deleted==(scope in {'steam','all'})
    assert db.execute.call_args_list[1].args[2]==(['trucksbook','trucky','haulmp'] if scope in {'steam','all'} else [scope])
    assert any('delete from driver_haulmp_intent' in q for q in sql)==(scope in {'haulmp','steam','all'})
    assert any('delete from driver_haulmp_staff_review' in q for q in sql)==(scope in {'haulmp','steam','all'})
    assert all('truncate ' not in q for q in sql)
    assert any('delete from driver_onboarding_staff_approvals' in q for q in sql)


@pytest.mark.asyncio
async def test_changed_accounts_reject_stale_confirmation_before_any_writes():
    db=DB()
    with patch.object(unlink,'snapshot',AsyncMock(return_value=({},'new','{}'))):
        with pytest.raises(ValueError,match='changed'):
            await unlink.unlink(db,2,1,'all','old')
    db.execute.assert_not_awaited()


def test_management_slash_command_has_account_choices_and_permission_defaults():
    import ast
    from pathlib import Path
    import discord
    from discord.ext import commands
    tree=ast.parse((Path(__file__).resolve().parents[1]/'bot.py').read_text())
    nodes=[n for n in tree.body if getattr(n,'name',None) in {'UnlinkConfirmation','unlink_driver','unlink_driver_autocomplete'}]
    bot=commands.Bot(command_prefix='!',intents=discord.Intents.none())
    ns=dict(bot=bot,discord=discord,account_unlink=unlink)
    exec(compile(ast.Module(body=nodes,type_ignores=[]),'bot.py','exec'),ns)
    command=bot.tree.get_command('unlink')
    assert command.default_permissions.manage_guild
    assert [p.name for p in command.parameters]==['driver','account']
    assert len(command.parameters[1].choices)==5
    assert {c.value for c in command.parameters[1].choices}==unlink.SCOPES


def test_management_role_must_match_the_configured_staff_id():
    candidate=member('Management')
    candidate.roles[0].id=50
    assert unlink.allowed(candidate,{50})
    assert not unlink.allowed(candidate,{99})

@pytest.mark.asyncio
async def test_haulmp_only_account_is_found_and_fingerprinted_in_review():
    class Conn:
        async def fetchrow(self,sql,user):
            if "FROM driver_haulmp_intent" in sql:return {"discord_user_id":user,"requested_haulmp_id":"test-haulmp-id"}
            if "FROM driver_haulmp_staff_review" in sql:return {"discord_user_id":user,"evidence_sha256":"a"*64}
            return None
        async def fetch(self,sql,user):
            if "FROM driver_onboarding_staff_approvals" in sql:return [{"approved_by":3,"driver_number":9}]
            return []
    data,fp,encoded=await unlink.snapshot(Conn(),2)
    assert data["haulmp"]["requested_haulmp_id"]=="test-haulmp-id"
    assert data["haulmp_review"]["evidence_sha256"]=="a"*64
    assert data["staff_step5"]==[{"approved_by":3,"driver_number":9}]
    assert len(fp)==64
    assert "test-haulmp-id" in encoded

@pytest.mark.asyncio
async def test_tracker_only_unlink_preserves_steam_and_other_tracker_records():
    db=DB()
    with patch.object(unlink,'snapshot',AsyncMock(return_value=({},'fingerprint','{}'))):
        await unlink.unlink(db,2,1,'haulmp','fingerprint')
    sql=[c.args[0].lower() for c in db.execute.call_args_list]
    assert not any('delete from unified_steam_links' in q or 'delete from trucky_driver_links' in q or 'update driver_links set' in q for q in sql)
    assert any('delete from driver_haulmp_staff_review' in q for q in sql)
    assert any('delete from driver_haulmp_intent' in q for q in sql)

@pytest.mark.asyncio
@pytest.mark.parametrize("room,exists,refresh_expected",[
    (None,False,False),
    ({"verification_channel_id":10,"status":"pending","completion_message_id":None},False,False),
    ({"verification_channel_id":10,"status":"approved","completion_message_id":100},True,False),
    ({"verification_channel_id":10,"status":"cancelled","completion_message_id":None},True,False),
    ({"verification_channel_id":10,"status":"pending","completion_message_id":None},True,True),
])
async def test_unlink_refreshes_only_open_incomplete_room(room,exists,refresh_expected):
    import ast
    from pathlib import Path
    import discord
    tree=ast.parse(Path("bot.py").read_text())
    cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=="UnlinkConfirmation")
    fn=next(n for n in cls.body if isinstance(n,ast.AsyncFunctionDef) and n.name=="confirm_unlink")
    fn.decorator_list=[]
    class Pool:
        def acquire(self):return self
        async def __aenter__(self):return self
        async def __aexit__(self,*a):pass
        async def fetchrow(self,*a):return room
    calls=SimpleNamespace(unlink=AsyncMock(),protected_owner=lambda _:False)
    obj=SimpleNamespace(actor_id=1,user_id=2,scope="all",fingerprint="fake",stop=lambda:None)
    interaction=SimpleNamespace(response=SimpleNamespace(defer=AsyncMock()),edit_original_response=AsyncMock(),
        guild=SimpleNamespace(fetch_member=AsyncMock(return_value=member("Management",uid=2))))
    refresh=AsyncMock()
    log=AsyncMock()
    ns={"discord":discord,"db_pool":Pool(),"account_unlink":calls,
        "sync_unified_driver_roles":AsyncMock(),"sync_competition_role":AsyncMock(),
        "WEEKLY_CHAMPION_ROLE_ID":1,"DRIVER_OF_THE_MONTH_ROLE_ID":2,
        "log_verification":log,"refresh_unified_registration":refresh,
        "bot":SimpleNamespace(get_channel=lambda i:object() if exists else None)}
    exec(compile(ast.Module(body=[fn],type_ignores=[]),"unlink_test","exec"),ns)
    await ns["confirm_unlink"](obj,interaction,None)
    calls.unlink.assert_awaited_once()
    log.assert_awaited_once()
    if refresh_expected:refresh.assert_awaited_once_with(2)
    else:refresh.assert_not_awaited()
