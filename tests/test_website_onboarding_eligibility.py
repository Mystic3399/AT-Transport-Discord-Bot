import json
import os
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,patch
import pytest
import website_company_bridge as bridge
import accepted_application_onboarding as gate
import driver_number_roles
import welcome_access_system
UID=123456789012345678
class AsyncContext:
    def __init__(self,value):self.value=value
    async def __aenter__(self):return self.value
    async def __aexit__(self,*args):pass
class Content:
    def __init__(self,data):self.data=data
    async def iter_chunked(self,n):
        yield self.data
@pytest.mark.asyncio
async def test_signed_get_contract_only_true_eligible():
    env={'AT_WEBSITE_ONBOARDING_ELIGIBILITY_ENABLED':'YES','AT_COMMAND_BRIDGE_ENABLED':'true','AT_COMMAND_BRIDGE_SECRET':'x'*32}
    path=f'/api/integrations/onboarding-eligibility?discordUserId={UID}'
    for body,expected in [({'eligible':True},True),({'eligible':False},False),({'eligible':'true'},False),({'eligible':True,'private':1},False)]:
        response=NS(status=200,content_type='application/json',content=Content(json.dumps(body).encode()))
        calls=[]
        def get(url,**kwargs):calls.append((url,kwargs));return AsyncContext(response)
        session=AsyncContext(NS(get=get))
        with patch.dict(os.environ,env,clear=True),patch.object(bridge.aiohttp,'ClientSession',return_value=session):
            assert await bridge.onboarding_eligibility(UID)==expected
            assert calls[0][0]=='https://at-transport-ltd.com'+path
            assert calls[0][1]['allow_redirects'] is False
            assert set(calls[0][1]['headers'])=={'content-type','x-at-timestamp','x-at-signature'}
@pytest.mark.asyncio
async def test_web_eligibility_authoritative_for_applicants_and_owner_current_driver_preserved():
    role=223456789012345678;env={'AT_WEBSITE_ONBOARDING_ELIGIBILITY_ENABLED':'YES','AT_ACCEPTED_APPLICATION_ROLE_ID':str(role)}
    applicant=NS(id=UID,bot=False,guild=NS(id=welcome_access_system.GUILD_ID,owner_id=99),roles=[NS(id=role)])
    with patch.object(bridge,'onboarding_eligibility',AsyncMock(return_value=False)) as lookup:
        assert not await gate.accepted_member_or_bridge(applicant,env)
        lookup.assert_awaited_once_with(UID)
        lookup.return_value=True
        assert await gate.accepted_member_or_bridge(applicant,env)
        applicant.roles.append(NS(id=driver_number_roles.DRIVER_ROLE_ID))
        lookup.reset_mock()
        assert await gate.accepted_member_or_bridge(applicant,env)
        lookup.assert_not_awaited()
@pytest.mark.asyncio
@pytest.mark.parametrize('status,ctype,data',[(401,'application/json',b'{"eligible":true}'),
    (403,'application/json',b'{"eligible":true}'),(302,'application/json',b'{"eligible":true}'),
    (200,'text/html',b'{"eligible":true}'),(200,'application/json',b'invalid'),
    (200,'application/json',b'{"eligible":true}'+b' '*4096)])
async def test_negative_invalid_signature_malformed_and_oversize_response_fail_closed(status,ctype,data):
    env={'AT_WEBSITE_ONBOARDING_ELIGIBILITY_ENABLED':'YES','AT_COMMAND_BRIDGE_ENABLED':'true','AT_COMMAND_BRIDGE_SECRET':'x'*32}
    result=NS(status=status,content_type=ctype,content=Content(data))
    session=AsyncContext(NS(get=lambda *args,**kwargs:AsyncContext(result)))
    with patch.dict(os.environ,env,clear=True),patch.object(bridge.aiohttp,'ClientSession',return_value=session):
        assert not await bridge.onboarding_eligibility(UID)
@pytest.mark.asyncio
async def test_timeout_and_disabled_feature_fail_closed():
    env={'AT_WEBSITE_ONBOARDING_ELIGIBILITY_ENABLED':'YES','AT_COMMAND_BRIDGE_ENABLED':'true','AT_COMMAND_BRIDGE_SECRET':'x'*32}
    with patch.dict(os.environ,env,clear=True),patch.object(bridge.aiohttp,'ClientSession',side_effect=TimeoutError):
        assert not await bridge.onboarding_eligibility(UID)
    with patch.dict(os.environ,{},clear=True),patch.object(bridge.aiohttp,'ClientSession') as request:
        assert not await bridge.onboarding_eligibility(UID)
        request.assert_not_called()
@pytest.mark.asyncio
async def test_revoked_website_acceptance_rechecked_before_role_handoff():
    class Role:
        def __init__(self,id):self.id=id
    joining=Role(driver_number_roles.JOINING_ROLE_ID)
    member=NS(id=UID,bot=False,roles=[joining],add_roles=AsyncMock(),remove_roles=AsyncMock())
    guild=NS(id=welcome_access_system.GUILD_ID,owner_id=99,fetch_member=AsyncMock(return_value=member))
    member.guild=guild;ctx=NS(guild=guild,author=member,channel=NS(id=1),invoked_with='finishlinking')
    view={'ready':True,'steam_status':'Verified','accounts':{'trucksbook':{'status':'Verified'},'trucky':{'status':'Not Linked'}},
          'verified_sources':('trucksbook',),'skipped_sources':('trucky','haulmp'),'assigned_driver_number':17,
          'session':{'verification_channel_id':1}}
    reg=NS(enabled=lambda:True,state=AsyncMock(return_value=view))
    class DB:
        def acquire(self):return self
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def fetchval(self,*args):return True
    env={'AT_WEBSITE_ONBOARDING_ELIGIBILITY_ENABLED':'YES','AT_ACCEPTED_APPLICATION_ONBOARDING_ENABLED':'YES','AT_SEQUENTIAL_ONBOARDING_ENABLED':'YES'}
    with patch.dict(os.environ,env,clear=True),patch.object(bridge,'onboarding_eligibility',AsyncMock(return_value=False)) as eligibility:
        assert not await driver_number_roles.complete_onboarding_handoff(ctx,DB(),guild.id,reg)
        eligibility.assert_awaited_once_with(UID)
    member.add_roles.assert_not_called();member.remove_roles.assert_not_called()
@pytest.mark.asyncio
async def test_startup_probe_fixed_synthetic_id_opt_in_and_no_real_onboarding(capsys):
    env={'AT_ONBOARDING_SIGNED_PROBE_ENABLED':'YES','AT_COMMAND_BRIDGE_ENABLED':'true','AT_COMMAND_BRIDGE_SECRET':'x'*32}
    with patch.dict(os.environ,env,clear=True),patch.object(bridge,'_signed_onboarding_read',AsyncMock(return_value=(200,False))) as read:
        await bridge.onboarding_startup_probe()
        read.assert_awaited_once_with(9223372036854775807)
        text=capsys.readouterr().out
        assert 'status=200 expected_false=True' in text
        assert '9223372036854775807' not in text and 'x'*32 not in text
        read.reset_mock()
        with patch.dict(os.environ,{'AT_SEQUENTIAL_ONBOARDING_ENABLED':'YES'}):
            await bridge.onboarding_startup_probe()
        read.assert_not_called()
    with patch.dict(os.environ,{},clear=True),patch.object(bridge,'_signed_onboarding_read',AsyncMock()) as read:
        await bridge.onboarding_startup_probe()
        read.assert_not_called()
