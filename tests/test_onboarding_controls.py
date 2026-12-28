import ast
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,patch
import pytest
import discord
import onboarding_controls as controls
import onboarding_sequence as seq
import onboarding_flow as flow
import accepted_application_onboarding as accepted
import unified_registration_workflow_v2 as registration

def actual(name,ns):
    node=next(n for n in ast.parse(Path('bot.py').read_text()).body if isinstance(n,ast.AsyncFunctionDef) and n.name==name)
    node.decorator_list=[]
    exec(compile(ast.Module(body=[node],type_ignores=[]),'bot.py','exec'),ns)
    return ns[name]

def interaction(user=10,room=20,guild=30,values=None):
    return NS(user=NS(id=user,bot=False),channel_id=room,guild_id=guild,
       guild=NS(id=guild),channel=NS(id=room),
       data={'values':values or []},
       response=NS(send_message=AsyncMock(),defer=AsyncMock(),send_modal=AsyncMock()),
       followup=NS(send=AsyncMock()))

def state(selected=None):
    return {'steam_status':'Verified','selected_sources':selected,'onboarding_sequence':True,
        'session':{'verification_channel_id':20,'status':'pending'},
        'accounts':{'trucksbook':{'status':'Not Linked'},'trucky':{'status':'Not Linked'}},
        'verified_sources':(),'skipped_sources':(),'assigned_driver_number':None}

@pytest.mark.asyncio
async def test_private_picker_defaults_no_cross_actor_or_room():
    choose=AsyncMock();submit=AsyncMock()
    controls.configure(select_sources=choose,submit_provider=submit,guild_id=30)
    picker=controls.ProviderSelect(10,20,('trucky',))
    assert [o.value for o in picker.item.options if o.default]==['trucky']
    assert picker.item.min_values==0 and picker.item.max_values==3
    for bad in (interaction(user=11),interaction(room=21),interaction(guild=31)):
        await picker.callback(bad)
        bad.response.send_message.assert_awaited_once()
    choose.assert_not_called()
    good=interaction(values=['trucky','trucksbook'])
    await picker.callback(good);choose.assert_awaited_once()
    ctx,values=choose.await_args.args
    assert ctx.author.id==10 and ctx.channel.id==20 and values==['trucky','trucksbook']
    await controls.ProviderNone(10,20).callback(good)
    assert choose.await_args.args[1]==[]

@pytest.mark.asyncio
async def test_modal_bound_to_own_room_and_shared_submit_handler():
    choose=AsyncMock();submit=AsyncMock()
    controls.configure(select_sources=choose,submit_provider=submit,guild_id=30)
    button=controls.ProviderEntry(10,20,'haulmp')
    bad=interaction(user=11)
    await button.callback(bad);bad.response.send_modal.assert_not_called()
    good=interaction()
    await button.callback(good)
    modal=good.response.send_modal.await_args.args[0]
    assert isinstance(modal,controls.ProviderModal)
    modal.account._value='sample'
    await modal.on_submit(bad);submit.assert_not_called()
    await modal.on_submit(good)
    assert submit.await_args.args[1:]==('haulmp','sample')

@pytest.mark.asyncio
async def test_stage_controls_only_after_steam_in_order():
    v=state()
    with patch.object(seq,'selection_enabled',lambda:True):
        choose=controls.view_for(10,20,v)
        assert isinstance(choose.children[0],controls.ProviderSelect)
        assert isinstance(choose.children[1],controls.ProviderNone)
        assert 'CHOOSE' in flow.instruction(v).title
        assert '```\n!providers\n```' in flow.instruction(v).description
        v['selected_sources']=('trucky','trucksbook')
        assert seq.stage(v)==2 and controls.view_for(10,20,v).children[0].provider=='trucksbook'
        assert '```\n!trucksbook\n```' in flow.instruction(v).description
        v['accounts']['trucksbook']['status']='Linked'
        assert seq.stage(v)==3 and controls.view_for(10,20,v).children[0].provider=='trucky'
        assert '```\n!trucky\n```' in flow.instruction(v).description
        v['selected_sources']=('haulmp',)
        assert seq.stage(v)==4 and controls.view_for(10,20,v).children[0].provider=='haulmp'
        assert '```\n!haulmp\n```' in flow.instruction(v).description
        v['selected_sources']=()
        assert seq.stage(v)==5 and not seq.can_confirm(v)
        assert controls.view_for(10,20,v) is None
        v['steam_status']='Pending'
        assert controls.view_for(10,20,v) is None

@pytest.mark.asyncio
async def test_shared_modal_submit_rechecks_current_stage_and_dispatches_same_handler():
    ctx=NS(author=NS(id=10),channel=NS(id=20),reply=AsyncMock())
    v=state(('trucky','trucksbook'))
    link=AsyncMock();haulmp=NS(callback=AsyncMock())
    command=actual('submit_onboarding_provider',dict(onboarding_selection_state=AsyncMock(return_value=v),
        onboarding_sequence=seq,link_registration_provider=link,select_haulmp_onboarding=haulmp))
    await command(ctx,'trucky','123')
    link.assert_not_called()
    await command(ctx,'trucksbook','123')
    link.assert_awaited_once_with(ctx,'trucksbook','123')
    v['selected_sources']=('haulmp',)
    await command(ctx,'haulmp','example')
    haulmp.callback.assert_awaited_once_with(ctx,'example')

@pytest.mark.asyncio
async def test_selection_rechecks_room_steam_website_acceptance_before_writing():
    ctx=NS(guild=NS(id=30),author=NS(id=10,bot=False),channel=NS(id=20),reply=AsyncMock())
    state_read=AsyncMock(return_value=state())
    room=AsyncMock(return_value={'discord_user_id':11})
    guard=actual('onboarding_selection_state',dict(onboarding_sequence=seq,GUILD_ID=30,db_pool=object(),
        get_verification_by_channel=room,accepted_application_onboarding=accepted))
    with patch.object(seq,'selection_enabled',lambda:True),patch.object(registration,'enabled',lambda:True),patch.object(registration,'state',state_read),patch.object(accepted,'permitted',AsyncMock(return_value=False)) as permit:
        assert await guard(ctx) is None
        permit.assert_not_called()
        room.return_value={'discord_user_id':10}
        assert await guard(ctx) is None
        state_read.assert_not_called()
        permit.return_value=True
        state_read.return_value['steam_status']='Pending'
        assert await guard(ctx) is None
        state_read.return_value['steam_status']='Verified'
        assert await guard(ctx)==state_read.return_value

@pytest.mark.asyncio
async def test_locked_stage_recheck_refuses_excluded_skipped_and_out_of_order():
    import provider_cards
    conn=NS(fetch=AsyncMock(return_value=[]),fetchval=AsyncMock(return_value=False))
    with patch.object(seq,'selection_enabled',lambda:True),patch.object(seq,'room_editable',AsyncMock(return_value=True)) as editable,patch.object(seq,'selection',AsyncMock(return_value=('trucksbook','trucky'))) as selection,patch.object(seq,'choices',AsyncMock(return_value=())) as skipped,patch.object(provider_cards,'haulmp_requested',AsyncMock(return_value=False)):
        assert not await seq.locked_provider_stage_allowed(conn,10,20,'trucky')
        assert await seq.locked_provider_stage_allowed(conn,10,20,'trucksbook')
        assert not await seq.locked_provider_stage_allowed(conn,10,20,'haulmp')
        skipped.return_value=('trucksbook',)
        assert not await seq.locked_provider_stage_allowed(conn,10,20,'trucksbook')
        assert await seq.locked_provider_stage_allowed(conn,10,20,'trucky')
        selection.return_value=('haulmp',)
        assert not await seq.locked_provider_stage_allowed(conn,10,20,'trucky')
        assert await seq.locked_provider_stage_allowed(conn,10,20,'haulmp')
        editable.return_value=False
        assert not await seq.locked_provider_stage_allowed(conn,10,20,'haulmp')

@pytest.mark.asyncio
async def test_selection_modal_no_new_identity_or_role_channel_on_stale_stage():
    import provider_cards
    from haulmp_public_roster import MembershipMatch
    class Context:
        def __init__(self,obj):self.obj=obj
        async def __aenter__(self):return self.obj
        async def __aexit__(self,*args):return False
    conn=NS(fetchrow=AsyncMock(return_value={'status':'pending','verification_channel_id':20}),fetchval=AsyncMock(return_value=True),execute=AsyncMock())
    conn.transaction=lambda:Context(None)
    db=NS(acquire=lambda:Context(conn))
    match=MembershipMatch('found','12345678-1234-5678-1234-567812345678','example')
    with patch.object(seq,'locked_provider_stage_allowed',AsyncMock(return_value=False)):
        assert not await provider_cards.request_haulmp(db,10,20,match)
    conn.execute.assert_not_called()

@pytest.mark.asyncio
async def test_link_response_never_claims_verified_unless_exact_strict_account():
    import asyncpg,provider_cards
    class DB:
        def acquire(self):return self
        async def __aenter__(self):return self
        async def __aexit__(self,*unused):pass
    ctx=NS(guild=NS(id=30),author=NS(id=10,bot=False),channel=NS(id=20),reply=AsyncMock())
    cmd=actual('link_registration_provider',dict(GUILD_ID=30,db_pool=DB(),discord=discord,asyncpg=asyncpg,
        get_verification_by_channel=AsyncMock(return_value={'discord_user_id':10}),
        fetch_trucksbook_profile=AsyncMock(return_value={'success':True,'belongs_to_at':True,'trucksbook_name':'Example'}),
        trucky_membership_adapter=NS(verify_member=AsyncMock(return_value='Example')),
        audit_registration_account=AsyncMock(),refresh_unified_registration=AsyncMock(),onboarding_flow=flow))
    with patch.object(seq,'selection_enabled',lambda:False),patch.object(accepted,'permitted',AsyncMock(return_value=True)),patch.object(registration,'link_supported_account',AsyncMock()),patch.object(provider_cards,'accounts',AsyncMock(return_value={'trucky':{'status':'Verified','id':'123'}})) as source:
        await cmd(ctx,'trucky','123')
        assert 'connected (verified)' in ctx.reply.await_args.kwargs['embed'].title
        source.return_value={'trucky':{'status':'Verified','id':'987'}}
        await cmd(ctx,'trucky','123')
        assert 'ownership pending' in ctx.reply.await_args.kwargs['embed'].title
        source.return_value={'trucksbook':{'status':'Linked — verification pending','id':'123'}}
        await cmd(ctx,'trucksbook','123')
        assert 'ownership pending' in ctx.reply.await_args.kwargs['embed'].title

@pytest.mark.asyncio
async def test_skip_additional_preserves_connected_accounts():
    import ast
    from pathlib import Path
    from types import SimpleNamespace as NS
    from unittest.mock import AsyncMock,patch
    import onboarding_sequence as seq
    import onboarding_controls as controls
    tree=ast.parse(Path('bot.py').read_text())
    node=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='choose_onboarding_sources')
    current={'steam_status':'Verified','accounts':{'trucksbook':{'status':'Linked'},'trucky':{'status':'Linked'}},'haulmp_requested':True}
    ctx=NS(author=NS(id=42),channel=NS(id=9),reply=AsyncMock())
    ns=dict(onboarding_sequence=seq,onboarding_controls=controls,db_pool=object(),
            onboarding_selection_state=AsyncMock(return_value=current),refresh_unified_registration=AsyncMock())
    exec(compile(ast.Module(body=[node],type_ignores=[]),'bot.py','exec'),ns)
    with patch.object(seq,'select',AsyncMock(return_value=True)) as save:
        await ns['choose_onboarding_sources'](ctx,[])
        assert save.await_args.args[3]==list(seq.ORDER)
        assert 'TrucksBook, Trucky, HaulMP' in ctx.reply.await_args.args[0]
        await ns['choose_onboarding_sources'](ctx,['trucky'])
        assert save.await_args.args[3]==['trucky']

@pytest.mark.asyncio
async def test_normal_flow_uses_connect_and_skip_button_for_each_platform():
    v=state(seq.ORDER)
    with patch.object(seq,'selection_enabled',lambda:True):
        for index,p in enumerate(seq.ORDER):
            v['skipped_sources']=seq.ORDER[:index]
            page=controls.view_for(10,20,v)
            assert seq.stage(v)==index+2
            assert isinstance(page.children[0],controls.ProviderEntry)
            assert isinstance(page.children[1],controls.ProviderSkip)
            assert page.children[0].item.label=='Connect '+controls.LABELS[p]
            assert page.children[1].item.label=='Skip '+controls.LABELS[p]
            assert page.children[1].provider==p
        v['skipped_sources']=seq.ORDER
        assert controls.view_for(10,20,v) is None

@pytest.mark.asyncio
async def test_skip_button_is_bound_to_actor_room_and_exact_current_provider():
    skip=AsyncMock();controls.configure(select_sources=AsyncMock(),submit_provider=AsyncMock(),skip_provider=skip,guild_id=30)
    button=controls.ProviderSkip(10,20,'trucksbook')
    bad=interaction(user=11);await button.callback(bad);skip.assert_not_called()
    good=interaction();await button.callback(good);assert skip.await_args.args[1]=='trucksbook'
    ctx=NS(author=NS(id=10),channel=NS(id=20),reply=AsyncMock())
    v=state(seq.ORDER)
    refresh=AsyncMock()
    cmd=actual('skip_onboarding_provider_button',dict(onboarding_sequence=seq,onboarding_controls=controls,db_pool=object(),onboarding_selection_state=AsyncMock(return_value=v),refresh_unified_registration=refresh))
    with patch.object(seq,'skip',AsyncMock(return_value=True)) as skip_stage:
        await cmd(ctx,'trucky');skip_stage.assert_not_awaited()
        await cmd(ctx,'trucksbook');skip_stage.assert_awaited_once()
        refresh.assert_awaited_once_with(10)
        v['skipped_sources']=('trucksbook',)
        await cmd(ctx,'trucksbook');assert skip_stage.await_count==1
        await cmd(ctx,'trucky');assert skip_stage.await_count==2
