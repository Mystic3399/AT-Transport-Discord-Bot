"""Only fake signed-in states are used; no Steam or live database traffic."""
import hashlib
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, patch
import pytest
from aiohttp import web
from multidict import MultiDict
import steam_callback_v2 as callback
import unified_driver_profiles as profiles
import unified_registration_workflow_v2 as registration
import asyncpg

URL="https://example.invalid/auth/steam/callback"
TOKEN="x"*44
EXPECTED=URL+"?state="+TOKEN

class DB:
    def __init__(self,record=None):
        self.record=record;self.execute=AsyncMock()
    def acquire(self):return self
    def transaction(self):return self
    async def __aenter__(self):return self
    async def __aexit__(self,*args):pass
    async def fetchrow(self,sql,*args):return self.record

@pytest.mark.parametrize("message,category",[
    ("Steam account already linked to another Discord user","account_conflict"),
    ("Steam account change requires exception review","identity_change"),
    ("Steam identity changed during verification","identity_change"),
    ("Steam authentication state already used","expired"),
    ("Steam authentication state expired","expired"),
    ("Steam OpenID response was already used","expired"),
    ("Registration is cancelled or unavailable; run /register","registration_unavailable"),
    ("Steam authentication endpoint unavailable","unavailable"),
    ("Steam rejected OpenID assertion","assertion_rejected"),
    ("secret callback/state=should-not-be-output","failed")
])
def test_diagnostic_category_is_whitelisted(message,category):
    assert callback.failure_category(ValueError(message))==category

@pytest.mark.asyncio
@pytest.mark.parametrize("exc,reason,phrase",[
    (ValueError("Steam account already linked to another Discord user"),"account_conflict","another A&T driver"),
    (ValueError("Steam account change requires exception review"),"identity_change","different Steam"),
    (ValueError("Steam OpenID response was already used"),"expired","already used"),
    (asyncpg.UniqueViolationError("private data"),"account_conflict","another A&T driver"),
    (ValueError("secret state / nonce"),"failed","could not be verified")
])
async def test_callback_identifies_bind_failure_without_disclosing_ids(exc,reason,phrase,monkeypatch,capsys):
    record={"discord_user_id":42,"expected_return_to":EXPECTED,"valid":True,"consumed_at":None}
    db=DB(record)
    notify=AsyncMock()
    request=S(app={callback.POOL_KEY:db,callback.ON_STEAM_FAILED_KEY:notify},query=MultiDict({
        "state":TOKEN,"openid.mode":"id_res","openid.return_to":EXPECTED,"openid.response_nonce":"fake-nonce"}))
    monkeypatch.setenv("AT_STEAM_CALLBACK_URL",URL)
    monkeypatch.setattr(registration,"enabled",lambda:True)
    monkeypatch.setattr(callback.steam_openid_v2,"verify_steam_callback",AsyncMock(return_value="76561190000000001"))
    monkeypatch.setattr(profiles,"bind_verified_steam",AsyncMock(side_effect=exc))
    with pytest.raises(web.HTTPBadRequest) as e:await callback.callback(request)
    assert phrase in e.value.text
    notify.assert_awaited_once_with(42,reason,hashlib.sha256(TOKEN.encode()).hexdigest()+":"+reason)
    out=capsys.readouterr().out
    assert "reason="+reason in out
    assert TOKEN not in out and "fake-nonce" not in out and "76561190000000001" not in out
    assert "private data" not in out and "secret state" not in out
    assert e.value.headers["Cache-Control"]=="no-store"

@pytest.mark.asyncio
async def test_most_recent_login_request_retires_only_previous_states_for_same_driver(monkeypatch):
    db=DB()
    lock=AsyncMock()
    monkeypatch.setattr(profiles,"lock_active_registration",lock)
    new_url=await profiles.create_steam_auth_state(db,42,URL)
    lock.assert_awaited_once_with(db,42)
    assert len(db.execute.await_args_list)==2
    revoke,create=db.execute.await_args_list
    assert "UPDATE unified_steam_auth_states SET consumed_at=NOW()" in revoke.args[0]
    assert "discord_user_id=$1 AND consumed_at IS NULL" in revoke.args[0]
    assert revoke.args[1:]==(42,)
    assert "INSERT INTO unified_steam_auth_states" in create.args[0]
    assert create.args[2]==42 and create.args[3]==new_url and new_url.startswith(URL+"?state=")
    assert "unified_steam_links" not in revoke.args[0]
