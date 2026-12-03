from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
import discord
import pytest
import driver_number_roles as d

class Role:
 def __init__(self,id,position):self.id=id;self.position=position;self.managed=False
 def __le__(self,other):return self.position<=other.position

def setup(joining=True,driver=False,content='$getnumber',manage=True,top=10):
 join=Role(d.JOINING_ROLE_ID,2);drive=Role(d.DRIVER_ROLE_ID,3)
 me=NS(guild_permissions=NS(manage_roles=manage),top_role=Role(99,top))
 roles=([join] if joining else [])+([drive] if driver else [])
 member=NS(id=42,roles=roles,add_roles=AsyncMock(),remove_roles=AsyncMock())
 guild=NS(id=100,me=me,fetch_member=AsyncMock(return_value=member),get_role=lambda id:{join.id:join,drive.id:drive}.get(id))
 msg=NS(guild=guild,author=NS(id=42,bot=False),webhook_id=None,content=content)
 handlers=[];d.register(NS(add_listener=lambda fn,event:handlers.append(fn)),100)
 return handlers[0],msg,member,join,drive

@pytest.mark.asyncio
async def test_adds_driver_before_removing_joining():
 handler,msg,member,join,drive=setup();order=[]
 async def add(*args,**kwargs):order.append('add')
 async def remove(*args,**kwargs):order.append('remove')
 member.add_roles.side_effect=add;member.remove_roles.side_effect=remove
 await handler(msg)
 assert order==['add','remove']
 assert member.add_roles.call_args.args==(drive,)
 assert member.remove_roles.call_args.args==(join,)
 assert member.add_roles.call_args.kwargs['atomic']

@pytest.mark.asyncio
async def test_failed_add_never_removes_joining_role():
 handler,msg,member,*_=setup()
 member.add_roles.side_effect=discord.Forbidden(NS(status=403,reason='Forbidden'),'No access')
 await handler(msg)
 member.remove_roles.assert_not_awaited()

@pytest.mark.asyncio
async def test_driver_already_granted_only_removes_joining():
 handler,msg,member,*_=setup(driver=True)
 await handler(msg)
 member.add_roles.assert_not_awaited();member.remove_roles.assert_awaited_once()

@pytest.mark.asyncio
@pytest.mark.parametrize('options',[dict(joining=False),dict(content='hello $getnumber'),dict(content='$getnumber extra'),dict(manage=False),dict(top=3)])
async def test_ineligible_or_missing_permissions_do_not_change_roles(options):
 handler,msg,member,*_=setup(**options)
 await handler(msg)
 member.add_roles.assert_not_awaited();member.remove_roles.assert_not_awaited()

@pytest.mark.asyncio
@pytest.mark.parametrize('kind',['dm','other-guild','bot','webhook'])
async def test_ignores_nonmember_command_events(kind):
 handler,msg,member,*_=setup()
 if kind=='dm':msg.guild=None
 elif kind=='other-guild':msg.guild.id=200
 elif kind=='bot':msg.author.bot=True
 else:msg.webhook_id=77
 await handler(msg)
 member.add_roles.assert_not_awaited();member.remove_roles.assert_not_awaited()

@pytest.mark.asyncio
async def test_removal_failure_can_be_retried_without_duplicating_addition():
 handler,msg,member,join,drive=setup()
 member.remove_roles.side_effect=discord.Forbidden(NS(status=403,reason='Forbidden'),'No access')
 await handler(msg)
 member.roles=[join,drive];member.remove_roles.side_effect=None
 await handler(msg)
 assert member.add_roles.await_count==1
 assert member.remove_roles.await_count==2
