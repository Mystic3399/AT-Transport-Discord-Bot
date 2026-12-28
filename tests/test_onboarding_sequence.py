from unittest.mock import AsyncMock,patch
import pytest
import onboarding_sequence as seq
import onboarding_flow as flow

def view(*,steam='Verified',tb='Not Linked',trucky='Not Linked',haulmp=False,verified=False,skipped=(),number=None,verified_sources=()):
    return {'onboarding_sequence':True,'steam_status':steam,'accounts':{'trucksbook':{'status':tb},
           'trucky':{'status':trucky}},'haulmp_requested':haulmp,'haulmp_verified':verified,'skipped_sources':skipped,
            'assigned_driver_number':number,'verified_sources':verified_sources}

def test_order_and_optional_skip_for_haulmp_only():
    assert seq.stage(view(steam='Not Linked'))==1
    assert seq.stage(view())==2
    assert seq.stage(view(skipped=('trucksbook',)))==3
    assert seq.stage(view(skipped=('trucksbook','trucky')))==4
    pending=view(skipped=('trucksbook','trucky'),haulmp=True)
    assert seq.stage(pending)==5 and not seq.can_confirm(pending)
    assert seq.can_reserve_number(dict(pending,haulmp_verified=True))
    assert not seq.can_confirm(dict(pending,haulmp_verified=True))
    assert seq.can_confirm(dict(pending,haulmp_verified=True,assigned_driver_number=7))

def test_already_linked_sources_preserved_and_all_skipped_denied():
    assert seq.stage(view(tb='Verified'))==3
    assert seq.stage(view(tb='Verified',trucky='Linked'))==4
    assert seq.can_reserve_number(view(tb='Verified',trucky='Linked',skipped=('haulmp',),verified_sources=('trucksbook',)))
    assert seq.can_confirm(view(tb='Verified',trucky='Linked',skipped=('haulmp',),verified_sources=('trucksbook',),number=7))
    assert not seq.can_confirm(view(skipped=seq.ORDER))
    assert not seq.can_confirm(view(steam='Not Linked',tb='Verified',skipped=('trucky','haulmp')))
    assert not seq.can_reserve_number(view(tb='Linked',skipped=('trucky','haulmp')))

def test_embed_only_current_provider_and_final_review():
    for v,step,command in [(view(steam='Not Linked'),1,'!linksteam'),(view(),2,'!trucksbook YOUR_ID'),
        (view(skipped=('trucksbook',)),3,'!trucky YOUR_ID'),
        (view(skipped=('trucksbook','trucky')),4,'!haulmp'),
        (view(tb='Verified',skipped=('trucky','haulmp'),verified_sources=('trucksbook',)),5,'$getnumber'),
        (view(tb='Verified',skipped=('trucky','haulmp'),verified_sources=('trucksbook',),number=7),6,'!finishlinking')]:
        embed=flow.instruction(v);assert f'STEP {step} OF 6' in embed.title and command in embed.description
        assert ('!skip' in embed.description)==(step in (2,3,4))

class DB:
    def acquire(self):return self
    def transaction(self):return self
    async def __aenter__(self):return self
    async def __aexit__(self,*args):pass

@pytest.mark.asyncio
async def test_skip_only_records_current_session_non_destructively():
    db=DB();db.fetchrow=AsyncMock(return_value={'status':'pending','verification_channel_id':10});db.fetchval=AsyncMock(return_value=True);db.execute=AsyncMock()
    with patch.dict(seq.os.environ,{'AT_SEQUENTIAL_ONBOARDING_ENABLED':'YES','AT_ACCEPTED_APPLICATION_ONBOARDING_ENABLED':'YES'}):
        assert not await seq.skip(db,42,10,view(steam='Not Linked'))
        assert not await seq.skip(db,42,99,view())
        assert await seq.skip(db,42,10,view())
        assert db.execute.await_args.args[1:]==(42,10,'trucksbook')
        assert await seq.skip(db,42,10,view(skipped=('trucksbook',)))
        assert db.execute.await_args.args[1:]==(42,10,'trucky')
        assert not await seq.skip(db,42,10,view(skipped=seq.ORDER))
    for call in db.execute.await_args_list:
        assert 'INSERT INTO driver_onboarding_skips' in call.args[0]
        assert 'DELETE' not in call.args[0]


SELECT_ENV={'AT_SEQUENTIAL_ONBOARDING_ENABLED':'YES','AT_ACCEPTED_APPLICATION_ONBOARDING_ENABLED':'YES','AT_ONBOARDING_PROVIDER_SELECT_ENABLED':'YES'}

def test_explicit_selection_after_steam_and_ordered_providers():
    assert seq.stage(dict(view(steam='Pending'),selected_sources=None))==1
    unselected=dict(view(tb='Verified',verified_sources=('trucksbook',),number=7),selected_sources=None)
    assert seq.stage(unselected)==0 and not seq.can_confirm(unselected)
    assert seq.selection_defaults(unselected)==('trucksbook',)
    assert seq.selection_defaults(dict(view(tb='Linked',haulmp=True),selected_sources=None))==('trucksbook','haulmp')
    picked=dict(view(),selected_sources=('haulmp','trucky'))
    assert seq.stage(picked)==3
    assert not seq.provider_stage_allowed(picked,'trucksbook')
    assert seq.provider_stage_allowed(picked,'trucky')
    assert not seq.provider_stage_allowed(picked,'haulmp')
    assert seq.stage(dict(picked,skipped_sources=('trucky',)))==4
    assert seq.stage(dict(picked,skipped_sources=('trucky',),haulmp_requested=True))==5
    verified=dict(picked,skipped_sources=('trucky',),haulmp_requested=True,haulmp_verified=True,assigned_driver_number=7)
    assert seq.stage(verified)==6 and seq.can_confirm(verified)
    assert not seq.provider_stage_allowed(verified,'haulmp')
    assert seq.provider_stage_allowed(view(),'haulmp')  # legacy typed flow

def test_empty_and_skipped_choices_never_replace_verification():
    empty=dict(view(),selected_sources=())
    assert seq.stage(empty)==5 and not seq.can_reserve_number(empty)
    existing=dict(view(tb='Verified',number=7,verified_sources=('trucksbook',)),selected_sources=())
    assert seq.can_confirm(existing) # previously verified link is retained, not disconnected
    assert seq.selection_defaults(existing)==()
    assert not seq.can_confirm(dict(view(trucky='Linked',number=7),selected_sources=('trucky',)))
    assert not seq.can_confirm(dict(view(haulmp=True,number=7),selected_sources=('haulmp',)))
    assert not seq.can_confirm(dict(view(number=7,skipped=seq.ORDER),selected_sources=seq.ORDER))

def test_selection_requires_all_flags():
    assert seq.selection_enabled(SELECT_ENV)
    assert all(not seq.selection_enabled({k:v for k,v in SELECT_ENV.items() if k!=missing}) for missing in SELECT_ENV)

@pytest.mark.asyncio
async def test_selection_persistence_round_trip_and_exact_validation():
    db=DB();db.fetchrow=AsyncMock(return_value={'status':'approved','verification_channel_id':10});db.fetchval=AsyncMock(return_value=True);db.execute=AsyncMock()
    v=dict(view(tb='Verified',skipped=('trucky','haulmp'),verified_sources=('trucksbook',)),selected_sources=None)
    with patch.dict(seq.os.environ,SELECT_ENV,clear=True):
        assert not await seq.select(db,42,10,['bogus'],v)
        assert not await seq.select(db,42,10,['trucky','trucky'],v)
        assert not await seq.select(db,42,99,['trucky'],v)
        assert not await seq.select(db,42,10,['trucky'],dict(v,steam_status='Pending'))
        db.execute.assert_not_awaited()
        assert await seq.select(db,42,10,['haulmp','trucksbook','trucky'],v)
        insert,clear=db.execute.await_args_list
        assert 'INSERT INTO driver_onboarding_selections' in insert.args[0]
        assert insert.args[1:]==(42,10,list(seq.ORDER))
        assert 'DELETE FROM driver_onboarding_skips' in clear.args[0]
        assert clear.args[1:]==(42,10,['trucky','haulmp']) # existing verified preserved
        db.execute.reset_mock();db.fetchval.return_value=False
        assert not await seq.select(db,42,10,['trucky'],v)
        db.execute.assert_not_awaited()
        db.fetchval.return_value=True;db.fetchrow.return_value={'status':'cancelled','verification_channel_id':10}
        assert not await seq.select(db,42,10,['trucky'],v)
        db.execute.assert_not_awaited()
    db.fetchrow.return_value={'providers':['haulmp','trucksbook']}
    assert await seq.selection(db,42,10)==('trucksbook','haulmp')
    db.fetchrow.return_value={'providers':[]}
    assert await seq.selection(db,42,10)==()
    db.fetchrow.return_value=None
    assert await seq.selection(db,42,10) is None

@pytest.mark.asyncio
async def test_skip_cannot_act_on_stale_excluded_selection():
    db=DB();db.fetchrow=AsyncMock(side_effect=[{'status':'approved','verification_channel_id':10},{'providers':['haulmp']}]);db.fetchval=AsyncMock(return_value=True);db.execute=AsyncMock()
    with patch.dict(seq.os.environ,SELECT_ENV,clear=True):
        assert not await seq.skip(db,42,10,dict(view(),selected_sources=('trucky',)))
        db.execute.assert_not_awaited()
        db.fetchrow.side_effect=[{'status':'approved','verification_channel_id':10},{'providers':['trucky','haulmp']}]
        assert await seq.skip(db,42,10,dict(view(),selected_sources=('trucky','haulmp')))
        assert db.execute.await_args.args[1:]==(42,10,'trucky')


@pytest.mark.asyncio
async def test_finish_rechecks_latest_selection_before_completing_room():
    import unified_registration_workflow_v2 as workflow
    import provider_cards,haulmp_link_review,driver_number_integration
    db=DB();db.fetchrow=AsyncMock(side_effect=[{'status':'approved','verification_channel_id':10},{'status':'active'},{'verified_at':object()}]);db.fetch=AsyncMock(return_value=[{'provider':'trucksbook'}]);db.execute=AsyncMock()
    strict={'trucksbook':{'status':'Verified'},'trucky':{'status':'Not linked'}}
    with patch.dict(seq.os.environ,SELECT_ENV,clear=True),patch.object(workflow,'enabled',return_value=True),patch.object(provider_cards,'accounts',AsyncMock(return_value=strict)),patch.object(provider_cards,'haulmp_requested',AsyncMock(return_value=False)),patch.object(haulmp_link_review,'confirmable',AsyncMock(return_value=False)),patch.object(driver_number_integration,'assigned_number',return_value=7),patch.object(seq,'selection',AsyncMock(return_value=('trucksbook','trucky'))) as selected,patch.object(seq,'choices',AsyncMock(return_value=())):
        assert not await workflow.complete_if_ready(db,42,10)
        db.execute.assert_not_awaited()
        db.fetchrow.side_effect=[{'status':'approved','verification_channel_id':10},{'status':'active'},{'verified_at':object()}]
        selected.return_value=('trucksbook',)
        assert await workflow.complete_if_ready(db,42,10)
        sql=[call.args[0] for call in db.execute.await_args_list]
        assert next(i for i,q in enumerate(sql) if 'SET finished_at=COALESCE' in q)<next(i for i,q in enumerate(sql) if 'UPDATE driver_verifications' in q)


@pytest.mark.asyncio
async def test_reopened_existing_driver_and_same_room_freeze():
    db=DB();db.execute=AsyncMock();db.fetchrow=AsyncMock(return_value={'status':'approved','verification_channel_id':10})
    # Simulate legacy completed status in a newly reopened room, then finish it.
    completed_markers=set();legacy_completion=set()
    async def fetchval(query,user,*args):
        if 'FROM driver_verifications v' in query:
            assert "'pending','confirmed','completed'" in query
            assert 's.finished_at IS NOT NULL' in query and 'f.completion_message_id IS NOT NULL' in query
            return args[0]==10 and args[0] not in completed_markers|legacy_completion
        return True
    db.fetchval=AsyncMock(side_effect=fetchval)
    v=dict(view(),selected_sources=None)
    with patch.dict(seq.os.environ,SELECT_ENV,clear=True):
        assert await seq.select(db,42,10,['trucky'],v)
        await seq.mark_finished(db,42,10)
        assert 'SET finished_at=COALESCE' in db.execute.await_args.args[0]
        completed_markers.add(10)
        db.execute.reset_mock()
        assert not await seq.select(db,42,10,['haulmp'],v)
        db.execute.assert_not_awaited()
        completed_markers.clear();legacy_completion.add(10)
        assert not await seq.select(db,42,10,['haulmp'],v)
        db.execute.assert_not_awaited()
        legacy_completion.clear()
        assert await seq.select(db,42,10,['haulmp'],v)

def test_haulmp_membership_presentation_keeps_secure_finish_gate():
    v=view(tb='Verified',skipped=('trucky',),verified_sources=('trucksbook',),number=7)
    v['haulmp_requested']=True
    assert seq.stage(v)==6
    description=flow.instruction(v).description
    assert '**HaulMP:** A&T member confirmed' in description
    assert 'Mileage tracking' in description or 'mileage tracking' in description
    assert 'Not connected (secure API unavailable)' in description
    assert 'ownership pending' not in description
    v['verified_sources']=()
    assert seq.stage(v)==5 and not seq.can_confirm(v)

def test_active_public_report_summary_does_not_qualify_haulmp_only():
    import provider_cards as pc
    from unittest.mock import patch
    v=view(tb='Verified',skipped=('trucky',),verified_sources=('trucksbook',),number=7)
    v['haulmp_requested']=True
    with patch.object(pc,'enabled',lambda:True),patch.object(pc,'haulmp_public_report_enabled',lambda:True):
        description=flow.instruction(v).description
        assert '**HaulMP:** A&T member confirmed' in description
        assert 'Public mileage report: Available on !profile' in description
        assert 'when the feed is available' in description
        assert 'Verified mileage credit: Pending secure account link' in description
        v['verified_sources']=()
        assert seq.stage(v)==5 and not seq.can_confirm(v)

@pytest.mark.asyncio
@pytest.mark.parametrize("staff,number,session_ok,verified,allowed",[
    ("A&T Owner",1,True,True,True),("A&T General Manager",5,True,True,True),
    ("Recruitment Manager",7,True,True,True),("Recruitment Team",17,True,True,True),
    ("A&T Driver",17,True,True,False),("Recruitment Team",None,True,True,False),
    ("Recruitment Team",17,False,True,False),("Recruitment Team",17,True,False,True),
])
async def test_staff_skipnumber_exact_private_command_keeps_number_and_proofs(staff,number,session_ok,verified,allowed,monkeypatch):
    import ast
    from pathlib import Path
    from types import SimpleNamespace as N
    import discord, tachograph, driver_number_integration as numbers
    import unified_registration_workflow_v2 as reg
    import accepted_application_onboarding as accepted
    monkeypatch.setattr(reg,"enabled",lambda:True)
    monkeypatch.setattr(seq,"enabled",lambda:True)
    monkeypatch.setattr(numbers,"assigned_number",lambda uid:number)
    monkeypatch.setattr(accepted,"accepted_member_or_bridge",AsyncMock(return_value=True))
    state=view(tb="Verified" if verified else "Linked",skipped=("trucky","haulmp"),
               verified_sources=("trucksbook",) if verified else (),number=number)
    state.update(session={"status":"pending","verification_channel_id":10 if session_ok else 11})
    monkeypatch.setattr(reg,"state",AsyncMock(return_value=state))
    node=next(n for n in ast.parse(Path("bot.py").read_text()).body if getattr(n,"name",None)=="skip_existing_driver_number")
    node.decorator_list=[]
    guild=N(id=1,owner_id=99)
    member=N(id=42,bot=False,roles=[N(name=staff)],guild=guild)
    guild.fetch_member=AsyncMock(return_value=member)
    ctx=N(guild=guild,channel=N(id=10),author=member,reply=AsyncMock())
    refresh=AsyncMock()
    ns=dict(GUILD_ID=1,db_pool=object(),onboarding_sequence=seq,tachograph=tachograph,discord=discord,
       get_verification_by_channel=AsyncMock(return_value={"discord_user_id":42}),
       refresh_unified_registration=refresh)
    exec(compile(ast.Module(body=[node],type_ignores=[]),"bot.py","exec"),ns)
    await ns["skip_existing_driver_number"](ctx)
    assert ("Number step skipped" in ctx.reply.await_args.args[0])==allowed
    assert refresh.await_count==int(allowed)
    if allowed:
        assert f"{number:03d} confirmed and retained" in ctx.reply.await_args.args[0]
        assert seq.can_confirm(state)==verified
        if not verified:assert "remaining account-linking and verification" in ctx.reply.await_args.args[0]
