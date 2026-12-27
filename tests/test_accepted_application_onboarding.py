from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,patch
import pytest
import accepted_application_onboarding as gate
import account_unlink
import haulmp_link_review
import driver_number_roles
import welcome_access_system
ROLE=123456789012345678
def member(uid=2,roles=(),owner=1):
    return NS(id=uid,bot=False,guild=NS(id=welcome_access_system.GUILD_ID,owner_id=owner),
              roles=[NS(id=r,name='Role') for r in roles])
def test_accepted_role_or_current_driver_required_never_interest_role():
    env={'AT_ACCEPTED_APPLICATION_ROLE_ID':str(ROLE)}
    assert gate.accepted_member(member(roles=(ROLE,)),env)
    assert gate.accepted_member(member(roles=(driver_number_roles.DRIVER_ROLE_ID,)),{})
    assert not gate.accepted_member(member(roles=(driver_number_roles.JOINING_ROLE_ID,)),env)
    assert not gate.accepted_member(member(roles=(driver_number_roles.JOINING_ROLE_ID,)),{'AT_ACCEPTED_APPLICATION_ROLE_ID':str(driver_number_roles.JOINING_ROLE_ID)})
    assert not gate.accepted_member(member(roles=(ROLE,welcome_access_system.BLACKLIST_ROLE_ID)),env)
@pytest.mark.asyncio
async def test_gate_fetches_fresh_membership_only_when_enabled():
    ctx=NS(author=NS(id=2),guild=NS(fetch_member=AsyncMock(return_value=member(roles=(ROLE,)))))
    assert await gate.permitted(ctx,{})
    ctx.guild.fetch_member.assert_not_called()
    assert await gate.permitted(ctx,{'AT_ACCEPTED_APPLICATION_ONBOARDING_ENABLED':'YES','AT_ACCEPTED_APPLICATION_ROLE_ID':str(ROLE)})
    ctx.guild.fetch_member.assert_awaited_once_with(2)
    ctx.guild.fetch_member.return_value=member(roles=(driver_number_roles.JOINING_ROLE_ID,))
    assert not await gate.permitted(ctx,{'AT_ACCEPTED_APPLICATION_ONBOARDING_ENABLED':'YES','AT_ACCEPTED_APPLICATION_ROLE_ID':str(ROLE)})
def test_owner_only_haulmp_reviewer_until_explicit_delegation():
    assert haulmp_link_review.reviewer_allowed(member(uid=1),{})
    staff=member(roles=(ROLE,))
    assert not haulmp_link_review.reviewer_allowed(staff,{})
    assert not haulmp_link_review.reviewer_allowed(staff,{'AT_HAULMP_RECRUITMENT_REVIEWER_ROLE_ID':str(ROLE)})
    assert haulmp_link_review.reviewer_allowed(staff,{'AT_HAULMP_RECRUITMENT_REVIEW_ENABLED':'YES','AT_HAULMP_RECRUITMENT_REVIEWER_ROLE_ID':str(ROLE)})
def test_unlink_owner_protected_and_management_not_automatically_owner():
    assert account_unlink.protected_owner(member(uid=1))
    staff=member();staff.roles=[NS(id=ROLE,name='Management')]
    assert not account_unlink.protected_owner(staff)
    staff.roles=[NS(id=ROLE,name='Owner / Chief Executive Officer')]
    assert account_unlink.protected_owner(staff)
@pytest.mark.asyncio
async def test_owner_handoff_does_not_change_roles():
    owner=member(uid=1,roles=(driver_number_roles.JOINING_ROLE_ID,))
    owner.add_roles=AsyncMock();owner.remove_roles=AsyncMock()
    guild=NS(id=welcome_access_system.GUILD_ID,owner_id=1,fetch_member=AsyncMock(return_value=owner))
    ctx=NS(guild=guild,author=owner,channel=NS(id=9))
    registration=NS(enabled=lambda:True,state=AsyncMock(return_value={'ready':True,'steam_status':'Verified',
        'session':{'verification_channel_id':9},'accounts':{'trucksbook':{'status':'Verified'},'trucky':{'status':'Not linked'}}}))
    class DB:
        def acquire(self):return self
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def fetchval(self,*args):return True
    with patch.dict(driver_number_roles.os.environ,{'AT_V2_ISOLATED_STAGING':'NO'}):
        assert await driver_number_roles.complete_onboarding_handoff(ctx,DB(),guild.id,registration)
    owner.add_roles.assert_not_called();owner.remove_roles.assert_not_called()
def test_denial_guidance_requests_website_discord_link_without_status_disclosure():
    text=gate.guidance()
    assert 'https://at-transport-ltd.com/drivers-hub' in text and 'connect this Discord account' in text
    assert '!linksteam' in text and '/register' in text
    assert 'your application was declined' not in text.lower()
