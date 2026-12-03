"""Staff publishing tool for branded, copyable plain text in Discord."""
import re
from io import BytesIO
from pathlib import Path
from contextlib import closing
import unicodedata
import discord
from discord import app_commands

BANNER=Path(__file__).resolve().parent/'assets/branding/copyembed-banner.webp'

STAFF_NAMES={
 'owner','co owner','owner chief executive officer','co owner chief operator officer',
 'management','staff','general manager','events manager','event manager',
 'recruitment manager','hr manager','media manager','night shift operations manager',
 'night shift ops','lead it server support','lead it support','driver manager',
 'driver dispatcher','temp admin','recruitment team','media team','event team','events team',
}

def allowed(member, role_ids):
    if getattr(member,'bot',False) or not getattr(member,'guild',None):return False
    if member.id==member.guild.owner_id:return True
    for role in member.roles:
        name=' '.join(re.sub(r'[^a-z0-9]+',' ',unicodedata.normalize('NFKC',role.name).casefold()).split())
        if role.id in role_ids or name in STAFF_NAMES:return True
    return False

def make_embed(title,text,description=None):
    title=title.strip();text=text.strip();description=(description or '').strip()
    if not 1<=len(title)<=256:raise ValueError('Use a title between 1 and 256 characters.')
    if not 1<=len(text)<=3500:raise ValueError('Use copyable text between 1 and 3,500 characters.')
    if len(description)>500:raise ValueError('Keep the description within 500 characters.')
    if '```' in text:raise ValueError('Enter plain text without triple-backtick code fences; the bot adds those for you.')
    embed=discord.Embed(title=title,description=(description+'\n\n' if description else '')+'```\n'+text+'\n```',colour=0x1B84D7)
    embed.set_author(name='A&T TRANSPORT LTD')
    embed.set_footer(text='A&T Transport LTD • Driven Beyond Horizons')
    return embed

def copy_payload(message):
    for embed in reversed(message.embeds):
        description=embed.description or ''
        if '```\n' in description and description.endswith('\n```'):
            return description.rsplit('```\n',1)[1][:-4]
    return None

class CopyTextView(discord.ui.View):
    def __init__(self,guild_id):
        super().__init__(timeout=None)
        self.guild_id=guild_id

    @discord.ui.button(label='Get Copyable Text',style=discord.ButtonStyle.primary,custom_id='at:copyembed:plain:v1')
    async def get_text(self,interaction:discord.Interaction,button:discord.ui.Button):
        message=interaction.message
        if (interaction.guild_id!=self.guild_id or not message
            or not interaction.client.user or message.author.id!=interaction.client.user.id):
            await interaction.response.send_message('This copy tool is only available on A&T Command posts.',ephemeral=True);return
        payload=copy_payload(message)
        if not payload:
            await interaction.response.send_message('The original copyable text is unavailable. Ask staff to recreate this post.',ephemeral=True);return
        if len(payload)<=1900:
            await interaction.response.send_message(payload,ephemeral=True,suppress_embeds=True,allowed_mentions=discord.AllowedMentions.none())
        else:
            with closing(discord.File(BytesIO(payload.encode('utf-8')),filename='copyable-text.txt')) as attachment:
                await interaction.response.send_message('Open the text file to copy the full message.',file=attachment,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

async def publish(interaction,title,text,description,channel,guild_id,role_ids):
    if interaction.guild_id!=guild_id or not allowed(interaction.user,role_ids):
        await interaction.response.send_message('This command is available to authorised A&T Management and Staff only.',ephemeral=True);return
    target=channel or interaction.channel
    if not isinstance(target,(discord.TextChannel,discord.Thread)) or target.guild.id!=guild_id:
        await interaction.response.send_message('Choose a text channel in this A&T server.',ephemeral=True);return
    member_perms=target.permissions_for(interaction.user)
    bot_perms=target.permissions_for(interaction.guild.me)
    send_permission='send_messages_in_threads' if isinstance(target,discord.Thread) else 'send_messages'
    if not member_perms.view_channel or not getattr(member_perms,send_permission):
        await interaction.response.send_message('You need permission to view and send messages in the destination channel.',ephemeral=True);return
    if not bot_perms.view_channel or not getattr(bot_perms,send_permission) or not bot_perms.embed_links or not bot_perms.attach_files:
        await interaction.response.send_message('A&T Command needs View Channel, Send Messages, Embed Links and Attach Files in that channel.',ephemeral=True);return
    if isinstance(target,discord.Thread) and (target.archived or target.locked):
        await interaction.response.send_message('Choose an open, unlocked thread or a text channel.',ephemeral=True);return
    try:embed=make_embed(title,text,description)
    except ValueError as error:
        await interaction.response.send_message(str(error),ephemeral=True);return
    if interaction.client.user:
        embed.set_author(name='A&T TRANSPORT LTD',icon_url=str(interaction.client.user.display_avatar.url))
    await interaction.response.defer(ephemeral=True,thinking=True)
    try:
        embed.set_image(url='attachment://at-copyembed-banner.webp')
        with closing(discord.File(BANNER,filename='at-copyembed-banner.webp')) as artwork:
            message=await target.send(embed=embed,file=artwork,view=CopyTextView(guild_id),allowed_mentions=discord.AllowedMentions.none())
    except (discord.HTTPException,OSError):
        await interaction.followup.send('The embed could not be published. Check channel permissions and try again.',ephemeral=True);return
    await interaction.followup.send(f'Published. [View post]({message.jump_url})',ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

def register(bot,guild_id,role_ids):
    @app_commands.command(name='copyembed',description='Staff: publish branded text or commands that drivers can copy')
    @app_commands.guild_only()
    @app_commands.describe(title='Embed heading',text='Plain text or command to copy (up to 3,500 characters)',description='Optional instructions above the copyable text',channel='Destination text channel; defaults to the current channel')
    async def copyembed(interaction:discord.Interaction,title:str,text:str,description:str|None=None,channel:discord.TextChannel|None=None):
        await publish(interaction,title,text,description,channel,guild_id,role_ids)
    bot.tree.add_command(copyembed)
