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
