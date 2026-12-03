from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
import discord
import pytest
import staff_copyembed as c

def member(name='General Manager',uid=42):
 return NS(id=uid,bot=False,guild=NS(owner_id=1),roles=[NS(id=7,name=name)])

def test_access_is_staff_only():
 assert c.allowed(member(),set())
 assert c.allowed(member('Driver',1),set())
 assert c.allowed(member('Custom Support'),{7})
 assert not c.allowed(member('Driver'),set())
 assert not c.allowed(member('A&T Centurion'),set())
 assert not c.allowed(NS(id=1,bot=True,guild=NS(owner_id=1),roles=[]),set())


def test_branding_multiline_limits_and_code_fences():
 e=c.make_embed('Confirm Your Registration','!confirm','Copy the command below.')
 assert e.description=='Copy the command below.\n\n```\n!confirm\n```'
 assert e.footer.text=='A&T Transport LTD • Driven Beyond Horizons'
 assert c.make_embed('Recruitment','line one\nline two').description=='```\nline one\nline two\n```'
 assert len(c.make_embed('t'*256,'x'*3500,'d'*500).description)<=4096
 for title,text,desc in [('','a',None),('x','',None),('x','a'*3501,None),('x','```bad```',None),('x','a','d'*501)]:
  with pytest.raises(ValueError):c.make_embed(title,text,desc)

class Channel:
 def __init__(self,viewer=True,bot=True,guild_id=100):
  self.guild=NS(id=guild_id);self.viewer=viewer;self.bot=bot;self.mention='#test'
  self.send=AsyncMock(return_value=NS(jump_url='https://discord.com/channels/100/200/300'))
 def permissions_for(self,m):return NS(view_channel=True,send_messages=self.bot if m.id==99 else self.viewer,embed_links=self.bot,attach_files=self.bot)

def interaction(channel,name='General Manager'):
 return NS(guild_id=100,user=member(name),guild=NS(me=NS(id=99)),channel=channel,client=NS(user=None),response=NS(send_message=AsyncMock(),defer=AsyncMock()),followup=NS(send=AsyncMock()))

@pytest.mark.asyncio
async def test_publishes_to_selected_channel_with_private_receipt(monkeypatch):
 monkeypatch.setattr(c.discord,'TextChannel',Channel)
 source=Channel();target=Channel();i=interaction(source)
 await c.publish(i,'Title','!confirm',None,target,100,set())
 target.send.assert_awaited_once();source.send.assert_not_awaited()
 assert target.send.call_args.kwargs['embed'].image.url=='attachment://at-copyembed-banner.webp'
 assert '!confirm' in target.send.call_args.kwargs['embed'].description
 assert target.send.call_args.kwargs['file'].filename=='at-copyembed-banner.webp'
 assert target.send.call_args.kwargs['allowed_mentions'].everyone is False
 assert target.send.call_args.kwargs['allowed_mentions'].users is False
 assert i.response.defer.call_args.kwargs['ephemeral'] is True
 assert i.followup.send.call_args.kwargs['ephemeral'] is True

@pytest.mark.asyncio
async def test_denials_do_not_post(monkeypatch):
 monkeypatch.setattr(c.discord,'TextChannel',Channel)
 for channel,name in [(Channel(),'Driver'),(Channel(viewer=False),'General Manager'),(Channel(bot=False),'General Manager'),(Channel(guild_id=999),'General Manager')]:
  i=interaction(channel,name)
  await c.publish(i,'Title','!confirm',None,None,100,set())
  channel.send.assert_not_awaited()
  assert i.response.send_message.call_args.kwargs['ephemeral'] is True

@pytest.mark.asyncio
async def test_current_channel_default_and_send_failure(monkeypatch):
 monkeypatch.setattr(c.discord,'TextChannel',Channel)
 channel=Channel();i=interaction(channel)
 await c.publish(i,'Title','!confirm',None,None,100,set())
 channel.send.assert_awaited_once()
 channel.send.side_effect=discord.Forbidden(NS(status=403,reason='Forbidden'),'No access')
 i=interaction(channel)
 await c.publish(i,'Title','!confirm',None,None,100,set())
 assert 'could not be published' in i.followup.send.call_args.args[0]
 assert i.followup.send.call_args.kwargs['ephemeral']

@pytest.mark.asyncio
async def test_slash_registration():
 from discord.ext import commands
 bot=commands.Bot(command_prefix='!',intents=discord.Intents.none())
 c.register(bot,100,{7})
 command=bot.tree.get_command('copyembed')
 assert command.guild_only
 assert [p.name for p in command.parameters]==['title','text','description','channel']
 assert [p.required for p in command.parameters]==[True,True,False,False]
 await bot.close()

@pytest.mark.asyncio
async def test_plain_text_button_is_private_exact_and_persistent():
 view=c.CopyTextView(100)
 assert view.is_persistent()
 assert view.children[0].label=='Get Copyable Text'
 i=NS(guild_id=100,message=NS(author=NS(id=99),embeds=[c.make_embed('Join','$getnumber','Instructions')]),client=NS(user=NS(id=99)),response=NS(send_message=AsyncMock()))
 await view.children[0].callback(i)
 args=i.response.send_message.call_args
 assert args.args==('$getnumber',)
 assert args.kwargs['ephemeral'] and args.kwargs['suppress_embeds']
 assert args.kwargs['allowed_mentions'].everyone is False
 # A fresh view after a restart recovers text from the post, not memory.
 i.message.embeds=[c.make_embed('Support','!confirm\nsecond line')]
 await c.CopyTextView(100).children[0].callback(i)
 assert i.response.send_message.call_args.args==('!confirm\nsecond line',)

@pytest.mark.asyncio
async def test_copy_button_long_text_file_and_guild_guard():
 i=NS(guild_id=100,message=NS(author=NS(id=99),embeds=[c.make_embed('Recruitment','x'*3500)]),client=NS(user=NS(id=99)),response=NS(send_message=AsyncMock()))
 await c.CopyTextView(100).children[0].callback(i)
 assert i.response.send_message.call_args.kwargs['file'].filename=='copyable-text.txt'
 assert i.response.send_message.call_args.kwargs['ephemeral']
 i.guild_id=200
 await c.CopyTextView(100).children[0].callback(i)
 assert 'only available' in i.response.send_message.call_args.args[0]
