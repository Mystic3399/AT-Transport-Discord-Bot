"""Focused real Embed/hybrid command tests with isolated async Discord/DB doubles."""
import ast
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace as S
from unittest.mock import AsyncMock,Mock
import discord
from discord.ext import commands
import onboarding_flow as flow
import pytest

GUILD=123
DRIVER=1562499224178794546
JOINER=1565389173727301774
STAFF={"A&T OWNER","A&T GENERAL MANAGER","RECRUITMENT MANAGER","RECRUITMENT TEAM"}
NAMES={"registration_summary_for","private_registration_response","myregistration","staff_registration"}

def state(**kwargs):
    v=dict(steam_status="Verified",steam_id64="76561190000000001",
        accounts={"trucksbook":{"status":"Linked","display_name":"TBprivate","account_id":"991"},
                  "trucky":{"status":"Verified","display_name":"TRprivate","account_id":"992"}},
        onboarding_sequence=True,haulmp_requested=True,haulmp_verified=False,
        selected_sources=["trucksbook","trucky","haulmp"],skipped_sources=(),
        assigned_driver_number=5,ready=True)
    v.update(kwargs)
    return v

def fields(embed):
    return {f.name:f.value for f in embed.fields}

def test_self_panel_connected_names_and_number():
    e=flow.registration_summary_panel(state(),active_driver=True,haulmp_handle="HMPprivate")
    f=fields(e)
    assert "✅ Steam — Connected" in f
    assert "TBprivate" in f["✅ TrucksBook — Connected"]
    assert "TRprivate" in f["✅ Trucky — Connected"]
    assert "HMPprivate" in f["✅ HaulMP — Linked"]
    assert "Given to you" in f["✅ Driver number — assigned"]
    assert "✅ A&T driver access active" in f
    assert "Retained" not in str(e.to_dict()) and "Choose via !providers" not in str(e.to_dict())

def test_staff_panel_no_identifiers_or_private_links():
    e=flow.registration_summary_panel(state(),member_name="Driver Five",staff=True,active_driver=True,
                                      haulmp_handle="HMPprivate")
    assert "Driver Five" in e.title
    data=str(e.to_dict())
    assert not any(x in data for x in ("TBprivate","TRprivate","HMPprivate","76561190000000001","991","992","https://"))
    assert "✅ HaulMP — Linked" in fields(e)
    assert "✅ A&T driver access active" in fields(e)

def test_verified_and_skipped_are_distinct():
    v=state(steam_status="Pending",assigned_driver_number=None,
            accounts={"trucksbook":{"status":"Pending"},"trucky":{"status":"Not Linked"}},
            haulmp_verified=True,selected_sources=["trucksbook","haulmp"])
    f=fields(flow.registration_summary_panel(v,staff=True))
    assert "⏳ Steam — Awaiting sign-in" in f
    assert "⏳ TrucksBook — Pending" in f
    assert "⏭ Trucky — Skipped" in f
    assert "✅ HaulMP — Verified" in f
    assert "⚪ Driver number — Awaiting assignment" in f
    assert "⏳ Registration recorded" in f

def fixtures(monkeypatch, *, title="RECRUITMENT TEAM", roles=(DRIVER,), slash=True, actor_restricted=False, target_restricted=False):
    guild=S(id=GUILD,owner_id=10)
    actor=S(id=11,guild=guild,bot=False,roles=[],title=title,restricted=actor_restricted,
            send=AsyncMock(),display_name="Staff")
    target=S(id=12,guild=guild,bot=False,roles=[S(id=x) for x in roles],restricted=target_restricted,display_name="Test driver")
    guild.fetch_member=AsyncMock(side_effect=lambda id: {11:actor,12:target}[id])
    ctx=S(guild=guild,author=actor,interaction=S(response=S(defer=AsyncMock())) if slash else None,
          reply=AsyncMock(),message=S(add_reaction=AsyncMock()))
    bot=commands.Bot(command_prefix="!",intents=discord.Intents.none())
    reg=S(enabled=lambda:True,state=AsyncMock(return_value=state()))
    monkeypatch.setitem(sys.modules,"unified_registration_workflow_v2",reg)
    monkeypatch.setitem(sys.modules,"driver_number_roles",S(DRIVER_ROLE_ID=DRIVER,JOINING_ROLE_ID=JOINER))
    claim=AsyncMock()
    conn=S()
    class Acquire:
        async def __aenter__(self):return conn
        async def __aexit__(self,*args):pass
    db=S(acquire=lambda:Acquire())
    tacho=S(STAFF_NUMBER_REUSE_TITLES=STAFF,company_titles=lambda m,g: (m.title,))
    scope=dict(discord=discord,bot=bot,db_pool=db,onboarding_flow=flow,GUILD_ID=GUILD,
               tachograph=tacho,welcome_access_system=S(is_restricted=lambda m:m.restricted),
               provider_cards=S(haulmp_public_claim=claim))
    tree=ast.parse(Path(__file__).resolve().parents[1].joinpath("bot.py").read_text())
    selected=[n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name in NAMES]
    assert len(selected)==len(NAMES)
    exec(compile(ast.Module(body=selected,type_ignores=[]),"bot.py","exec"),scope)
    return bot,ctx,target,reg,claim,guild

@pytest.mark.parametrize("title",sorted(STAFF))
def test_authorised_staff_guild_slash_only(monkeypatch,title):
    bot,ctx,target,reg,claim,guild=fixtures(monkeypatch,title=title)
    c=bot.get_command("registration")
    assert c.app_command is not None
    asyncio.run(c.callback(ctx,target))
    reg.state.assert_awaited_once_with(reg.state.call_args.args[0],target.id)
    claim.assert_not_awaited()
    assert ctx.reply.call_args.kwargs["ephemeral"] is True
    assert "✅ HaulMP — Linked" in fields(ctx.reply.call_args.kwargs["embed"])
    assert guild.fetch_member.await_count==4

@pytest.mark.parametrize("title",["EVENTS TEAM","MEDIA TEAM","IT SUPPORT","STAFF","MANAGEMENT","DISPATCH & TRANSPORT MANAGER","DRIVER"])
def test_other_roles_do_not_query_registration(monkeypatch,title):
    bot,ctx,target,reg,claim,guild=fixtures(monkeypatch,title=title)
    asyncio.run(bot.get_command("registration").callback(ctx,target))
    reg.state.assert_not_awaited();claim.assert_not_awaited()
    assert ctx.reply.call_args.kwargs["ephemeral"] and "Only the A&T Owner" in ctx.reply.call_args.kwargs["content"]

@pytest.mark.parametrize("options",[dict(slash=False),dict(actor_restricted=True),dict(target_restricted=True),dict(roles=())])
def test_staff_lookup_blocks_ineligible_contexts_before_db(monkeypatch,options):
    bot,ctx,target,reg,claim,guild=fixtures(monkeypatch,**options)
    asyncio.run(bot.get_command("registration").callback(ctx,target))
    reg.state.assert_not_awaited();claim.assert_not_awaited()
    assert "embed" not in ctx.reply.call_args.kwargs

def test_recruitment_applicant_may_be_checked(monkeypatch):
    bot,ctx,target,reg,claim,guild=fixtures(monkeypatch,roles=(JOINER,))
    asyncio.run(bot.get_command("registration").callback(ctx,target))
    assert "✅ A&T driver access active" not in fields(ctx.reply.call_args.kwargs["embed"])
    reg.state.assert_awaited_once()

def test_revoked_role_after_lookup_blocks_response(monkeypatch):
    bot,ctx,target,reg,claim,guild=fixtures(monkeypatch)
    async def change(*args):
        ctx.author.title="DRIVER"
        return state()
    reg.state.side_effect=change
    asyncio.run(bot.get_command("registration").callback(ctx,target))
    assert "embed" not in ctx.reply.call_args.kwargs
    assert ctx.reply.call_args.kwargs["ephemeral"]

@pytest.mark.parametrize("slash",[True,False])
def test_myregistration_uses_same_panel_privately(monkeypatch,slash):
    bot,ctx,target,reg,claim,guild=fixtures(monkeypatch,slash=slash)
    claim.return_value=("id","HMPprivate")
    asyncio.run(bot.get_command("myregistration").callback(ctx))
    reg.state.assert_awaited_once_with(reg.state.call_args.args[0],ctx.author.id)
    dest=ctx.reply if slash else ctx.author.send
    assert "HMPprivate" in fields(dest.call_args.kwargs["embed"])["✅ HaulMP — Linked"]
    assert (dest.call_args.kwargs.get("ephemeral") is True) if slash else not ctx.reply.called

def test_cross_guild_selection_fails_before_read(monkeypatch):
    bot,ctx,target,reg,claim,guild=fixtures(monkeypatch)
    target.guild=S(id=999)
    asyncio.run(bot.get_command("registration").callback(ctx,target))
    reg.state.assert_not_awaited()
    assert ctx.reply.call_args.kwargs["ephemeral"]
    assert "embed" not in ctx.reply.call_args.kwargs

def test_staff_database_failure_never_reports_private_details(monkeypatch):
    bot,ctx,target,reg,claim,guild=fixtures(monkeypatch)
    reg.state.side_effect=RuntimeError("sensitive test marker")
    asyncio.run(bot.get_command("registration").callback(ctx,target))
    assert ctx.reply.call_args.kwargs["ephemeral"]
    assert "sensitive test marker" not in str(ctx.reply.call_args.kwargs)
    assert "embed" not in ctx.reply.call_args.kwargs

def test_myregistration_dm_failure_never_posts_embed(monkeypatch):
    bot,ctx,target,reg,claim,guild=fixtures(monkeypatch,slash=False)
    claim.return_value=None
    ctx.author.send.side_effect=discord.Forbidden(S(status=403,reason="Forbidden"),"No DM")
    asyncio.run(bot.get_command("myregistration").callback(ctx))
    assert "embed" not in ctx.reply.call_args.kwargs
    assert "enable DMs" in ctx.reply.call_args.args[0]

def test_staff_role_remains_current(monkeypatch):
    bot,ctx,target,reg,claim,guild=fixtures(monkeypatch)
    async def leave(*args):
        target.roles=[]
        return state()
    reg.state.side_effect=leave
    asyncio.run(bot.get_command("registration").callback(ctx,target))
    assert "embed" not in ctx.reply.call_args.kwargs

def test_onboarding_original_panel_keeps_provider_ids_for_own_private_room():
    f=fields(flow.account_status_panel(state(),haulmp_handle="HMPprivate"))
    assert "991" in f["✅ TrucksBook — Connected"]
    assert "76561190000000001" in f["✅ Steam — Connected"]
    assert "HMPprivate" in f["✅ HaulMP — Linked"]
