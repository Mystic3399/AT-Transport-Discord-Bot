import ast
import discord
from io import BytesIO
from pathlib import Path
from datetime import datetime,timezone
from decimal import Decimal
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,patch
import pytest
import provider_cards as pc
import onboarding_sequence as seq
import accepted_application_onboarding as acceptance
import unified_registration_workflow_v2 as registration
import onboarding_flow as flow

def actual(name,ns):
    node=next(n for n in ast.parse(Path('bot.py').read_text()).body if isinstance(n,ast.AsyncFunctionDef) and n.name==name)
    node.decorator_list=[];exec(compile(ast.Module(body=[node],type_ignores=[]),'bot.py','exec'),ns);return ns[name]
class DB:
    def acquire(self):return self
    def transaction(self,**kwargs):return self
    async def __aenter__(self):return self
    async def __aexit__(self,*args):pass

def test_source_projection_and_original_archive_separate_from_combined():
    stamp=datetime(2026,12,25,tzinfo=timezone.utc)
    row={'provider':'trucksbook','job_id':'123','miles':418,'mileage_type':'real','delivered_at':stamp,'event_account':None,
         'source_history':[{'account_id':'77','distance':418,'unit':'mi','stats_type':'Real','origin':'A','destination':'B','cargo':'Cargo','game':'ETS2'}]}
    assert pc.trusted_tb_source(row,'77')
    assert not pc.trusted_tb_source(row,'88')
    assert pc.project([row,row])['real']==418
    row['source_history'].append(dict(row['source_history'][0],account_id='88'));assert not pc.trusted_tb_source(row,'77')
    original={'provider':'trucky','discord_user_id':42,'provider_account_id':'77','provider_job_id':'123','source_evidence_sha256':'a'*64,
              'mileage_type':'real','miles':'418.8','delivered_at':stamp.isoformat()}
    c={'provider_account_id':'77','provider_job_id':'123','source_sha256':'a'*64,'mileage_type':'real','miles':Decimal('418.8'),'delivered_at':stamp}
    archives=[{'original_legs':[{'trucky_original_json':original,'trucky_source':[{}]}]}]
    with patch.object(pc,'vault_candidate',return_value=c):
        rows=pc.archived_trucky_rows(archives,42,'77')
        assert pc.project(rows+rows)['real']==Decimal('418.8')
        assert pc.archived_trucky_rows(archives,99,'77')==[]
    master=pc.master_record({'real_miles':39999,'trucky_race_miles':'59999.99'}, {},'DRIVER')
    assert master['real']==39999 and not master['eligible_mileage'] and master['haulmp'] is None

@pytest.mark.asyncio
async def test_default_source_and_legacy_flag():
    ctx=NS(guild=NS(id=1),author=NS(id=42),reply=AsyncMock(),send=AsyncMock())
    load=AsyncMock(return_value=('trucky',BytesIO(b'png'),None));old=AsyncMock(return_value=BytesIO(b'old'))
    marker=object()
    cmd=actual('driver_profile',dict(GUILD_ID=1,db_pool=DB(),discord=discord,provider_cards=pc,
            fetch_driver_profile_stats=AsyncMock(return_value={'existing':True}),load_provider_card=load,
            make_tachograph=old,tachograph_view=lambda u,s:marker,source_card_view=lambda u,s:marker))
    with patch.object(pc,'enabled',lambda:False),patch.object(pc,'haulmp_requested',AsyncMock()) as request:
        await cmd(ctx);assert ctx.send.await_args.kwargs['view'] is marker
        request.assert_not_called();load.assert_not_called();old.assert_awaited_once()
    with patch.object(pc,'enabled',lambda:True),patch.object(pc,'haulmp_requested',AsyncMock(return_value=False)):
        await cmd(ctx);load.assert_awaited_once_with(ctx.author)

@pytest.mark.asyncio
async def test_real_haulmp_entry_own_channel_and_pending_no_role():
    import haulmp_public_roster as roster
    import haulmp_link_review as review
    ctx=NS(guild=NS(id=1),author=NS(id=42,bot=False),channel=NS(id=9),reply=AsyncMock())
    check=AsyncMock(return_value={'discord_user_id':99});refresh=AsyncMock()
    cmd=actual('select_haulmp_onboarding',dict(GUILD_ID=1,db_pool=DB(),provider_cards=pc,onboarding_sequence=seq,
           haulmp_link_review=review,get_verification_by_channel=check,refresh_unified_registration=refresh))
    match=roster.MembershipMatch('found','12345678-1234-5678-1234-567812345678','example')
    with patch.object(registration,'enabled',lambda:True),patch.object(seq,'enabled',lambda:True),patch.object(pc,'request_haulmp',AsyncMock(return_value=True)) as request,patch.object(acceptance,'permitted',AsyncMock(return_value=True)),patch.object(registration,'state',AsyncMock(return_value={'steam_status':'Verified'})),patch.object(roster,'lookup_membership',AsyncMock(return_value=match)) as lookup:
        await cmd(ctx);request.assert_not_called();lookup.assert_not_called()
        check.return_value={'discord_user_id':42}
        await cmd(ctx);request.assert_not_called();lookup.assert_not_called();refresh.assert_not_called()
        assert 'YOUR_USERNAME' in ctx.reply.await_args.args[0]
        await cmd(ctx,'https://example.com/u/example');lookup.assert_not_called()
        for status in ('not_found','unavailable'):
            lookup.return_value=roster.MembershipMatch(status)
            await cmd(ctx,'example');request.assert_not_called();refresh.assert_not_called()
            assert ('not found' if status=='not_found' else 'unavailable') in ctx.reply.await_args.args[0]
        lookup.return_value=match
        await cmd(ctx,'https://forum.haulmp.com/u/example');request.assert_awaited_once_with(cmd.__globals__['db_pool'],42,9,match)
        refresh.assert_awaited_once_with(42)
    assert ctx.reply.await_args.args[0]=='✅ A&T HaulMP membership confirmed. Mileage tracking will activate once a secure account-linking API is available.'

def view(verified=True,number=None):
    return {'steam_status':'Verified','accounts':{'trucksbook':{'status':'Verified' if verified else 'Linked'},'trucky':{'status':'Not Linked'}},
          'verified_sources':('trucksbook',) if verified else (), 'skipped_sources':('trucky','haulmp'),
          'assigned_driver_number':number,'onboarding_sequence':True}

@pytest.mark.asyncio
async def test_number_reserve_and_repeat_no_roles():
    class Book:
        number=None
        assignments=0
        def get_number(self,*args):return self.number
        def get_owner(self,guild,no):return 42 if no==self.number else None
        def assign_number(self,*args):self.number=17;self.assignments+=1;return 17
    member=NS(id=42,bot=False,roles=[],add_roles=AsyncMock(),remove_roles=AsyncMock())
    guild=NS(id=1,owner_id=2,fetch_member=AsyncMock(return_value=member));member.guild=guild
    msg=NS(author=member,guild=guild,channel=NS(id=9),content='$getnumber',reply=AsyncMock())
    handler=actual('handle_onboarding_getnumber',dict(GUILD_ID=1,db_pool=DB(),onboarding_sequence=seq,accepted_application_onboarding=acceptance,
        get_verification_by_channel=AsyncMock(return_value={'discord_user_id':42}),refresh_unified_registration=AsyncMock()))
    book=Book()
    with patch.object(seq,'enabled',lambda:True),patch.object(registration,'enabled',lambda:True),patch.object(registration,'state',AsyncMock(return_value=view(False))) as state,patch.object(acceptance,'accepted_member_or_bridge',AsyncMock(return_value=True)):
        assert await handler(msg,book);assert book.assignments==0
        state.return_value=view()
        assert await handler(msg,book);assert await handler(msg,book);assert book.assignments==1
    member.add_roles.assert_not_called();member.remove_roles.assert_not_called()

@pytest.mark.asyncio
async def test_finish_only_verified_with_authoritative_number_and_old_alias_denied():
    ctx=NS(guild=NS(id=1),author=NS(id=42,bot=False),channel=NS(id=9),reply=AsyncMock(),invoked_with='confirm')
    cmd=actual('confirm_verification',dict(GUILD_ID=1,db_pool=DB(),onboarding_flow=flow,get_verification_by_channel=AsyncMock(return_value={'discord_user_id':42})))
    with patch.object(registration,'enabled',lambda:True),patch.object(seq,'enabled',lambda:True),patch.object(acceptance,'permitted',AsyncMock(return_value=True)),patch.object(registration,'state',AsyncMock(return_value=view())) as state,patch.object(registration,'complete_if_ready',AsyncMock()) as complete:
        await cmd(ctx);complete.assert_not_called();assert '!finishlinking' in ctx.reply.await_args.args[0]
        ctx.invoked_with='finishlinking';await cmd(ctx);complete.assert_not_called()
        state.return_value=view(False,17);await cmd(ctx);complete.assert_not_called()

@pytest.mark.asyncio
async def test_owner_unlink_guard_occurs_before_db_write_or_sync():
    import account_unlink
    tree=ast.parse(Path('bot.py').read_text())
    fn=next(n for n in ast.walk(tree) if isinstance(n,ast.AsyncFunctionDef) and n.name=='confirm_unlink')
    fn.decorator_list=[]
    mock=AsyncMock();ns={'db_pool':DB(),'account_unlink':NS(unlink=mock,protected_owner=lambda _:True),'sync_unified_driver_roles':AsyncMock(),
                        'sync_competition_role':AsyncMock(),'discord':discord}
    exec(compile(ast.Module(body=[fn],type_ignores=[]),'bot.py','exec'),ns)
    item=NS(user_id=42,actor_id=42,scope='all',fingerprint='x',stop=lambda:None)
    interaction=NS(guild=NS(fetch_member=AsyncMock(return_value=NS(id=42))),response=NS(defer=AsyncMock()),edit_original_response=AsyncMock())
    await ns['confirm_unlink'](item,interaction,None)
    mock.assert_not_called();ns['sync_unified_driver_roles'].assert_not_called()

@pytest.mark.asyncio
async def test_explicit_finish_role_order_and_idempotent_retry():
    import driver_number_roles as roles
    import welcome_access_system
    class Role:
        def __init__(self,id,level):self.id=id;self.level=level;self.managed=False
        def __le__(self,other):return self.level<=other.level
    joining=Role(roles.JOINING_ROLE_ID,1);driver=Role(roles.DRIVER_ROLE_ID,2)
    member=NS(id=42,bot=False,roles=[joining],add_roles=AsyncMock(),remove_roles=AsyncMock())
    guild=NS(id=welcome_access_system.GUILD_ID,owner_id=99,fetch_member=AsyncMock(return_value=member),
             me=NS(guild_permissions=NS(manage_roles=True),top_role=Role(1,10)),
             get_role=lambda id:{joining.id:joining,driver.id:driver}.get(id))
    member.guild=guild;ctx=NS(guild=guild,author=member,channel=NS(id=9),invoked_with='finishlinking')
    v=view(True,17);v.update(ready=True,session={'verification_channel_id':9})
    reg=NS(enabled=lambda:True,state=AsyncMock(return_value=v))
    db=DB();db.fetchval=AsyncMock(return_value=True)
    order=[]
    async def add(role,**kwargs):order.append('add');member.roles.append(role)
    async def remove(role,**kwargs):order.append('remove');member.roles.remove(role)
    member.add_roles.side_effect=add;member.remove_roles.side_effect=remove
    with patch.dict(roles.os.environ,{'AT_V2_ISOLATED_STAGING':'NO'}),patch.object(seq,'enabled',lambda:True),patch.object(acceptance,'enabled',lambda:True),patch.object(acceptance,'accepted_member_or_bridge',AsyncMock(return_value=True)):
        ctx.invoked_with='confirm';assert not await roles.complete_onboarding_handoff(ctx,db,guild.id,reg)
        ctx.invoked_with='finishlinking';v['assigned_driver_number']=None
        assert not await roles.complete_onboarding_handoff(ctx,db,guild.id,reg)
        assert order==[]
        v['assigned_driver_number']=17
        assert await roles.complete_onboarding_handoff(ctx,db,guild.id,reg)
        assert order==['add','remove']
        assert await roles.complete_onboarding_handoff(ctx,db,guild.id,reg)
        assert order==['add','remove']

@pytest.mark.asyncio
async def test_haulmp_roster_request_requires_found_result_and_preserves_reviewed_identity():
    from haulmp_public_roster import MembershipMatch
    class Context:
        def __init__(self,obj):self.obj=obj
        async def __aenter__(self):return self.obj
        async def __aexit__(self,*args):return False
    conn=NS(fetchrow=AsyncMock(return_value={'status':'pending','verification_channel_id':9}),
            fetchval=AsyncMock(side_effect=[True,False]),execute=AsyncMock())
    conn.transaction=lambda:Context(None)
    db=NS(acquire=lambda:Context(conn))
    for candidate in (None,'example',MembershipMatch('unavailable'),MembershipMatch('not_found')):
        assert not await pc.request_haulmp(db,42,9,candidate)
    conn.fetchrow.assert_not_called();conn.execute.assert_not_called()
    stable='12345678-1234-5678-1234-567812345678'
    assert await pc.request_haulmp(db,42,9,MembershipMatch('found',stable,'example'))
    assert conn.execute.await_args.args[1:]==(42,9,stable,'example')
    assert 'roster_membership_checked_at' in conn.execute.await_args.args[0]
    conn.execute.reset_mock();conn.fetchval.side_effect=[True,True]
    assert not await pc.request_haulmp(db,42,9,MembershipMatch('found',stable,'example'))
    conn.execute.assert_not_called()

@pytest.mark.asyncio
async def test_old_bare_intent_cannot_advance_sequence_after_fix():
    conn=NS(fetchval=AsyncMock(side_effect=[True,False]))
    assert not await pc.haulmp_requested(conn,42)
    assert 'roster_membership_checked_at IS NOT NULL' in conn.fetchval.await_args.args[0]
    v=view(True,17);v['skipped_sources']=('trucky',);v['haulmp_requested']=False
    assert seq.stage(v)==4 and not seq.can_confirm(v)
