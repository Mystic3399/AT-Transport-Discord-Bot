"""Regression tests for room-bound, staff-assisted optional provider skips."""
import ast
from pathlib import Path
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest
import onboarding_sequence as seq
import unified_registration_workflow_v2 as registration
import onboarding_flow as flow


def state(*, steam="Verified", skipped=(), linked=(), number=None, channel=11, status="pending"):
    return {"steam_status":steam, "onboarding_sequence":True,
            "accounts":{"trucksbook":{"status":"Verified" if "trucksbook" in linked else "Not Linked"},
                        "trucky":{"status":"Verified" if "trucky" in linked else "Not Linked"}},
            "haulmp_verified":"haulmp" in linked, "skipped_sources":skipped,
            "verified_sources":linked, "assigned_driver_number":number,
            "session":{"verification_channel_id":channel,"status":status}}

ROLES={"A&T OWNER","A&T GENERAL MANAGER","RECRUITMENT MANAGER","RECRUITMENT TEAM"}

def harness(*, role="A&T OWNER", actor_id=77, target_id=42, accepted=True, public=False,
            privacy=True, verification_status="pending", category=101, target_restricted=False,
            target_view=True, actor_restricted=False, registration_state=None, save=True):
    actor=S(id=actor_id,bot=False,role=role,restricted=actor_restricted)
    target=actor if target_id==actor_id else S(id=target_id,bot=False,role="DRIVER",restricted=target_restricted)
    guild=S(id=5,default_role=object(),fetch_member=AsyncMock(side_effect=lambda i: actor if i==actor_id else target))
    channel=S(id=11,category_id=category,permissions_for=lambda m:S(view_channel=public if m is guild.default_role else target_view))
    ctx=S(guild=guild,channel=channel,author=actor,reply=AsyncMock())
    state_fn=AsyncMock(return_value=registration_state or state())
    skip=AsyncMock(return_value=save)
    permitted=AsyncMock(return_value=accepted)
    accepted_member=AsyncMock(return_value=accepted)
    safe_room=AsyncMock(return_value=privacy)
    refresh=AsyncMock()
    ns={"discord":discord,"GUILD_ID":5,"VERIFICATION_CATEGORY_ID":101,"VERIFICATION_STAFF_ROLE_IDS":set(),
        "db_pool":object(),"onboarding_sequence":S(enabled=lambda:True,selection_enabled=lambda:True,stage=seq.stage,ORDER=seq.ORDER,skip=skip),
        "get_verification_by_channel":AsyncMock(return_value={"discord_user_id":target_id,"status":verification_status}),
        "accepted_application_onboarding":S(permitted=permitted,accepted_member_or_bridge=accepted_member,guidance=lambda:"application required"),
        "welcome_access_system":S(is_restricted=lambda m:m.restricted),
        "tachograph":S(STAFF_NUMBER_REUSE_TITLES=ROLES,company_titles=lambda m,g:{m.role}),
        "recruitment_ticket_bridge":S(safe_room=safe_room),
        "onboarding_controls":S(LABELS={"trucksbook":"TrucksBook","trucky":"Trucky","haulmp":"HaulMP"}),
        "refresh_unified_registration":refresh}
    fn=next(n for n in ast.parse(Path("bot.py").read_text()).body if isinstance(n,ast.AsyncFunctionDef) and n.name=="skip_optional_provider")
    fn.decorator_list=[]
    exec(compile(ast.Module(body=[fn],type_ignores=[]),"staff_skip_test","exec"),ns)
    return S(ctx=ctx,ns=ns,fn=ns["skip_optional_provider"],skip=skip,state_fn=state_fn,refresh=refresh,
             accepted_member=accepted_member,permitted=permitted,safe_room=safe_room,target=target)

async def run(h):
    with patch.object(registration,"enabled",return_value=True),patch.object(registration,"state",h.state_fn):
        await h.fn(h.ctx)
    return str(h.ctx.reply.await_args.args[0]) if h.ctx.reply.await_count else ""

@pytest.mark.asyncio
@pytest.mark.parametrize("role", sorted(ROLES))
@pytest.mark.parametrize("skipped,provider",[((),"TrucksBook"),(("trucksbook",),"Trucky"),(("trucksbook","trucky"),"HaulMP")])
async def test_authorised_staff_skip_exact_applicant_step(role,skipped,provider):
    h=harness(role=role,registration_state=state(skipped=skipped))
    msg=await run(h)
    h.accepted_member.assert_awaited_once_with(h.target)
    h.permitted.assert_not_awaited()
    h.state_fn.assert_awaited_once_with(h.ns["db_pool"],42)
    h.skip.assert_awaited_once_with(h.ns["db_pool"],42,11,h.state_fn.return_value,staff_actor=77)
    h.refresh.assert_awaited_once_with(42)
    assert provider in msg and "at least one" in msg.lower()

@pytest.mark.asyncio
@pytest.mark.parametrize("kw",[
    {"role":"EVENTS MANAGER"},{"role":"ADMINISTRATOR"},{"role":"DISPATCH TEAM"},
    {"actor_restricted":True},{"target_restricted":True},{"target_view":False},
    {"accepted":False},{"public":True},{"privacy":False},{"category":999},
    {"verification_status":"cancelled"},{"registration_state":state(channel=99)},
    {"registration_state":state(status="cancelled")},
    {"registration_state":state(steam="Not Linked")},
    {"registration_state":state(skipped=seq.ORDER)},
    {"registration_state":state(skipped=("trucky","haulmp"),linked=("trucksbook",),number=9)}
])
async def test_staff_denied_wrong_role_room_or_mandatory_step(kw):
    h=harness(**kw)
    msg=await run(h)
    assert msg
    h.skip.assert_not_awaited()
    h.refresh.assert_not_awaited()

@pytest.mark.asyncio
async def test_staff_steam_error_explains_required_identity():
    h=harness(registration_state=state(steam="Not Linked"))
    msg=await run(h)
    assert "cannot be skipped" in msg and "!linksteam" in msg

@pytest.mark.asyncio
async def test_applicant_still_skips_own_provider_without_staff_override():
    h=harness(actor_id=42,target_id=42,role="DRIVER")
    await run(h)
    h.permitted.assert_awaited_once_with(h.ctx)
    h.accepted_member.assert_not_awaited()
    h.skip.assert_awaited_once_with(h.ns["db_pool"],42,11,h.state_fn.return_value)
    h.refresh.assert_awaited_once_with(42)

@pytest.mark.asyncio
async def test_changed_step_never_advances_or_reports_success():
    h=harness(save=False)
    msg=await run(h)
    assert "No changes made" in msg
    h.refresh.assert_not_awaited()

class DB:
    def __init__(self,*,steam=True,session=True,profile="pending"):
        self.steam=steam;self.session=session;self.profile=profile;self.execute=AsyncMock()
    def acquire(self):return self
    def transaction(self):return self
    async def __aenter__(self):return self
    async def __aexit__(self,*args):pass
    async def fetchrow(self,sql,*args):
        if "unified_registration_sessions" in sql:return {"status":"pending","verification_channel_id":11} if self.session else None
        if "unified_driver_profiles" in sql:return {"status":self.profile}
        raise AssertionError(sql)
    async def fetchval(self,sql,*args):
        if "unified_steam_links" in sql:return self.steam
        raise AssertionError(sql)

@pytest.mark.asyncio
async def test_staff_persistence_records_actor_for_current_provider_only(monkeypatch):
    db=DB()
    monkeypatch.setattr(seq,"enabled",lambda:True)
    monkeypatch.setattr(seq,"selection_enabled",lambda:True)
    monkeypatch.setattr(seq,"effective_selection",AsyncMock(return_value=seq.ORDER))
    monkeypatch.setattr(seq,"room_editable",AsyncMock(return_value=True))
    locked=AsyncMock(return_value=True)
    monkeypatch.setattr(seq,"locked_provider_stage_allowed",locked)
    assert await seq.skip(db,42,11,state(skipped=("trucksbook",)),staff_actor=77)
    locked.assert_awaited_once_with(db,42,11,"trucky")
    assert db.execute.await_args.args[1:]==(42,11,"trucky",77)
    assert "skipped_by" in db.execute.await_args.args[0]
    assert "skipped_by BIGINT" in seq.SCHEMA

@pytest.mark.asyncio
@pytest.mark.parametrize("steam,session,profile,locked",[(False,True,"pending",True),(True,False,"pending",True),(True,True,"suspended",True),(True,True,"pending",False)])
async def test_staff_atomic_checks_reject_absent_steam_stale_room_suspension_or_concurrent_link(monkeypatch,steam,session,profile,locked):
    db=DB(steam=steam,session=session,profile=profile)
    monkeypatch.setattr(seq,"enabled",lambda:True)
    monkeypatch.setattr(seq,"selection_enabled",lambda:True)
    monkeypatch.setattr(seq,"effective_selection",AsyncMock(return_value=seq.ORDER))
    monkeypatch.setattr(seq,"room_editable",AsyncMock(return_value=True))
    monkeypatch.setattr(seq,"locked_provider_stage_allowed",AsyncMock(return_value=locked))
    assert not await seq.skip(db,42,11,state(),staff_actor=77)
    db.execute.assert_not_awaited()

def test_all_skipped_cannot_finish_or_reserve_number():
    v=state(skipped=seq.ORDER,number=9)
    assert not seq.can_request_number(v) and not seq.can_confirm(v)
