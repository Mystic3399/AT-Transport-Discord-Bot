from types import SimpleNamespace as NS
from datetime import datetime, timezone
from unittest.mock import AsyncMock
import pytest
import discord
import verification_transcript as t

def test_transcript_contains_chronological_messages_and_embeds_without_tokens():
    ts=datetime(2026,12,28,19,49,tzinfo=timezone.utc)
    e=discord.Embed(title='Registration complete',description='[Sign in](https://steam.example/token=SECRET) <script>untrusted</script>')
    e.add_field(name='Driver number',value='028')
    m=NS(author=NS(display_name='Driver <x>'),created_at=ts,content='Password: super-secret\n!finishlinking',embeds=[e],attachments=[NS(filename='test.png')])
    payload=t.render('verify-driver',42,'Completed',[m],{'Driver number':'028'}).decode()
    for marker in ('!finishlinking','Registration complete','028','2026-12-28 19:49:00 UTC','test.png','&lt;script&gt;','[private link removed]','[redacted]'):
        assert marker in payload
    for secret in ('super-secret','token=SECRET','<script>untrusted','https://steam.example'):
        assert secret not in payload
    assert 'Content-Security-Policy' in payload

class Role:
    def __init__(self,id,admin=False):
        self.id=id;self.permissions=NS(administrator=admin)

def make_channel():
    staff,driver,everyone,admin=Role(1),Role(2),Role(3),Role(4,True)
    guild=NS(default_role=everyone,roles=[staff,driver,everyone,admin],me=NS(id=99))
    allowed={1,4}
    channel=NS(guild=guild,parent=None,id=99,permissions_for=lambda role:NS(view_channel=role.id in allowed),overwrites={})
    return guild,channel,allowed,driver

def test_private_destination_guard():
    guild,channel,allowed,driver=make_channel()
    assert t.staff_only(channel,guild,{1})
    allowed.add(2);assert not t.staff_only(channel,guild,{1});allowed.remove(2)
    allowed.add(3);assert not t.staff_only(channel,guild,{1});allowed.remove(3)
    channel.overwrites[driver]=NS(view_channel=True)
    assert not t.staff_only(channel,guild,{1})

class DB:
    def acquire(self):return self
    def transaction(self):return self
    async def __aenter__(self):return self
    async def __aexit__(self,*args):pass

@pytest.mark.asyncio
async def test_archive_success_idempotency_and_fail_closed():
    guild,dest,allowed,driver=make_channel()
    guild.fetch_channel=AsyncMock(return_value=dest)
    dest.send=AsyncMock(return_value=NS(id=123));dest.fetch_message=AsyncMock(return_value=NS(id=123))
    async def history(**kwargs):
        yield NS(author=NS(display_name='Driver'),content='$getnumber',created_at=None,embeds=[])
    source=NS(id=88,name='verify-driver',guild=guild,permissions_for=lambda role:NS(view_channel=False),history=history)
    db=DB();db.execute=AsyncMock();db.fetchrow=AsyncMock(return_value={'transcript_message_id':None})
    assert await t.archive(db,source,42,99,{1},'Completed')
    dest.send.assert_awaited_once()
    assert db.execute.await_args.args[1:]==(42,88,123)
    db.fetchrow.return_value={'transcript_message_id':123}
    assert await t.archive(db,source,42,99,{1},'Completed')
    dest.send.assert_awaited_once()
    allowed.add(2)
    assert not await t.archive(db,source,42,99,{1},'Completed')
    dest.send.assert_awaited_once()
