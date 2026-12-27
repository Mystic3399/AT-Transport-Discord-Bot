from datetime import datetime,timezone,timedelta
from unittest.mock import AsyncMock,patch
import pytest
import haulmp_link_review as review
import haulmp_public_roster as roster

NOW=datetime(2026,12,27,12,tzinfo=timezone.utc)
class DB:
    def __init__(self):
        self.fetchrow=AsyncMock(side_effect=[{'status':'pending','verification_channel_id':8},{'status':'pending'},
            {'steam_id64':'steam-proof','verified_at':NOW},{'verification_channel_id':8,'requested_haulmp_id':'haulmp-uuid'},None])
        self.fetchval=AsyncMock(return_value=False);self.execute=AsyncMock()
    def transaction(self):return self
    async def __aenter__(self):return self
    async def __aexit__(self,*args):pass

def args():
    s=roster.Snapshot('company-proof',{'haulmp-uuid':roster.Member('haulmp-uuid',NOW,100,10,10,1)},())
    return dict(user=42,channel=8,haulmp_id='haulmp-uuid',reviewer=43,independently_authorised_reviewer=True,
        evidence_sha256='a'*64,observed_steam_id64='steam-proof',snapshot=s,
        roster_observed_at=NOW,company_id='company-proof',now=NOW)

ENV={'AT_HAULMP_STAFF_REVIEW_ENABLED':'YES','AT_ACCEPTED_APPLICATION_ONBOARDING_ENABLED':'YES','AT_HAULMP_COMPANY_ID':'company-proof'}

@pytest.mark.asyncio
async def test_valid_staff_review_requires_no_other_provider_and_writes_only_review():
    db=DB()
    with patch.dict(review.os.environ,ENV,clear=True):
        assert await review.record_staff_review(db,**args())
    sql=db.execute.await_args.args[0]
    assert 'INSERT INTO driver_haulmp_staff_review' in sql
    assert 'driver_progress' not in sql and 'provider_links' not in sql and 'UPDATE unified_registration_sessions' not in sql

@pytest.mark.asyncio
@pytest.mark.parametrize('change',[{'reviewer':42},{'independently_authorised_reviewer':False},
    {'haulmp_id':'other-uuid'},{'evidence_sha256':'bad'},{'roster_observed_at':NOW-timedelta(minutes=6)}])
async def test_reject_self_claim_non_member_stale_or_unauthorised(change):
    db=DB();a=args();a.update(change)
    with patch.dict(review.os.environ,ENV,clear=True):
        assert not await review.record_staff_review(db,**a)
    db.execute.assert_not_called()

@pytest.mark.asyncio
async def test_owner_disabled_and_pending_review_cannot_confirm():
    db=DB()
    with patch.dict(review.os.environ,{'AT_HAULMP_STAFF_REVIEW_ENABLED':'NO','AT_HAULMP_COMPANY_ID':'company-proof'},clear=True):
        assert not await review.record_staff_review(db,**args())
        assert not await review.confirmable(db,42,8)
    db.fetchval.assert_not_called()
    with patch.dict(review.os.environ,ENV,clear=True):
        assert not await review.confirmable(db,42,8)
        db.fetchval.return_value=True
        assert await review.confirmable(db,42,8)
        sql=db.fetchval.await_args.args[0]
        assert 'verified_at IS NOT NULL' in sql and "INTERVAL '5 minutes'" in sql
        assert 'trucksbook' not in sql and 'trucky' not in sql

@pytest.mark.parametrize('raw,expected',[
    ('ExampleDriver',(None,'exampledriver')),('@ExampleDriver',(None,'exampledriver')),
    ('https://forum.haulmp.com/u/exampledriver',(None,'exampledriver')),
    ('https://forum.haulmp.com/u/exampledriver/',(None,'exampledriver')),
    ('https://evil.test/u/exampledriver',(None,None)),
    ('https://forum.haulmp.com.evil.test/u/exampledriver',(None,None)),
    ('https://forum.haulmp.com/u/exampledriver?token=bad',(None,None)),
    ('https://forum.haulmp.com/u/exampledriver/private',(None,None)),
    ('5f0c2a9e-3b1d-4c8e-9a7f-2d6b1e4c8a30',('5f0c2a9e-3b1d-4c8e-9a7f-2d6b1e4c8a30',None))])
def test_pending_handle_or_exact_profile_syntax(raw,expected):
    assert review.pending_input(raw)==expected

@pytest.mark.asyncio
async def test_forum_hint_requires_independent_exact_roster_and_observed_handle():
    db=DB()
    db.fetchrow=AsyncMock(side_effect=[{'status':'pending','verification_channel_id':8},{'status':'pending'},
            {'steam_id64':'steam-proof','verified_at':NOW},{'verification_channel_id':8,'requested_haulmp_id':None,'requested_haulmp_handle':'exampledriver'}])
    with patch.dict(review.os.environ,ENV,clear=True):
        assert not await review.record_staff_review(db,**args())
        db.execute.assert_not_called()
    db.fetchrow=AsyncMock(side_effect=[{'status':'pending','verification_channel_id':8},{'status':'pending'},
            {'steam_id64':'steam-proof','verified_at':NOW},{'verification_channel_id':8,'requested_haulmp_id':None,'requested_haulmp_handle':'exampledriver'},None])
    with patch.dict(review.os.environ,ENV,clear=True):
        assert await review.record_staff_review(db,**args(),observed_handle='exampledriver')
    assert db.execute.await_count==2
    assert 'UPDATE driver_haulmp_intent SET requested_haulmp_id' in db.execute.await_args_list[0].args[0]
    assert 'INSERT INTO driver_haulmp_staff_review' in db.execute.await_args_list[1].args[0]
