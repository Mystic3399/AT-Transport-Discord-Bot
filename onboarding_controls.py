"""Private, persistent onboarding picker and modal controls.

Callbacks reuse existing accepted-account handlers. Component IDs carry no
provider account identifier; every interaction binds to its applicant and room.
"""
import discord

LABELS={'trucksbook':'TrucksBook','trucky':'Trucky','haulmp':'HaulMP'}
_callbacks={}


def configure(*,select_sources,submit_provider,guild_id,skip_provider=None):
    _callbacks.update(select_sources=select_sources,submit_provider=submit_provider,
                      guild_id=guild_id,skip_provider=skip_provider)


def own_room(interaction,user_id,channel_id):
    return (interaction.guild_id==_callbacks.get('guild_id') and
            interaction.channel_id==channel_id and interaction.user.id==user_id and
            not getattr(interaction.user,'bot',False))


async def deny(interaction):
    await interaction.response.send_message('This control is only for your own private A&T registration room.',ephemeral=True)


class InteractionReply:
    """Minimal command-style private reply surface for the same link handlers."""
    def __init__(self,interaction):
        self.guild=interaction.guild
        self.author=interaction.user
        self.channel=interaction.channel
        self.interaction=interaction

    async def reply(self,content=None,**kwargs):
        kwargs.pop('mention_author',None)
        kwargs['ephemeral']=True
        return await self.interaction.followup.send(content,**kwargs)


class ProviderSelect(discord.ui.DynamicItem[discord.ui.Select],template=r'at:onboard:pick:(?P<user_id>[0-9]+):(?P<channel_id>[0-9]+)'):
    def __init__(self,user_id,channel_id,defaults=()):
        self.user_id,self.channel_id=user_id,channel_id
        options=[discord.SelectOption(label=label,value=key,default=key in defaults)
                 for key,label in LABELS.items()]
        super().__init__(discord.ui.Select(custom_id=f'at:onboard:pick:{user_id}:{channel_id}',
            placeholder='Select the platforms you use',min_values=0,max_values=3,options=options))

    @classmethod
    async def from_custom_id(cls,interaction,item,match):
        return cls(int(match['user_id']),int(match['channel_id']))

    async def callback(self,interaction):
        if not own_room(interaction,self.user_id,self.channel_id):
            await deny(interaction);return
        await interaction.response.defer(ephemeral=True,thinking=True)
        choices=interaction.data.get('values',[])
        try:
            await _callbacks['select_sources'](InteractionReply(interaction),choices)
        except Exception as error:
            print(f'ONBOARDING PICKER FAILED: {type(error).__name__}',flush=True)
            await interaction.followup.send('Unable to save your choices. Try !providers in this room.',ephemeral=True)


class ProviderNone(discord.ui.DynamicItem[discord.ui.Button],template=r'at:onboard:none:(?P<user_id>[0-9]+):(?P<channel_id>[0-9]+)'):
    def __init__(self,user_id,channel_id):
        self.user_id,self.channel_id=user_id,channel_id
        super().__init__(discord.ui.Button(label='Skip additional platforms',style=discord.ButtonStyle.secondary,
            custom_id=f'at:onboard:none:{user_id}:{channel_id}',row=1))

    @classmethod
    async def from_custom_id(cls,interaction,item,match):
        return cls(int(match['user_id']),int(match['channel_id']))

    async def callback(self,interaction):
        if not own_room(interaction,self.user_id,self.channel_id):
            await deny(interaction);return
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            await _callbacks['select_sources'](InteractionReply(interaction),[])
        except Exception as error:
            print(f'ONBOARDING PICKER FAILED: {type(error).__name__}',flush=True)
            await interaction.followup.send('Unable to save your choices. Try !providers none in this room.',ephemeral=True)


class ProviderModal(discord.ui.Modal):
    def __init__(self,user_id,channel_id,provider):
        self.user_id,self.channel_id,self.provider=user_id,channel_id,provider
        label=LABELS[provider]
        super().__init__(title=f'Connect {label}',timeout=300)
        self.account=discord.ui.TextInput(label='HaulMP username or profile URL' if provider=='haulmp' else f'{label} numeric account ID',
            placeholder='YOUR_USERNAME' if provider=='haulmp' else 'YOUR_ID',max_length=200 if provider=='haulmp' else 30)
        self.add_item(self.account)

    async def on_submit(self,interaction):
        if not own_room(interaction,self.user_id,self.channel_id):
            await deny(interaction);return
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            await _callbacks['submit_provider'](InteractionReply(interaction),self.provider,self.account.value.strip())
        except Exception as error:
            print(f'ONBOARDING MODAL LINK FAILED: {type(error).__name__}',flush=True)
            await interaction.followup.send('Unable to check this account. Try the typed command in your room.',ephemeral=True)


class ProviderEntry(discord.ui.DynamicItem[discord.ui.Button],template=r'at:onboard:entry:(?P<user_id>[0-9]+):(?P<channel_id>[0-9]+):(?P<provider>trucksbook|trucky|haulmp)'):
    def __init__(self,user_id,channel_id,provider):
        self.user_id,self.channel_id,self.provider=user_id,channel_id,provider
        suffix='username' if provider=='haulmp' else 'ID'
        super().__init__(discord.ui.Button(label=f'Connect {LABELS[provider]}',style=discord.ButtonStyle.primary,
            custom_id=f'at:onboard:entry:{user_id}:{channel_id}:{provider}'))

    @classmethod
    async def from_custom_id(cls,interaction,item,match):
        return cls(int(match['user_id']),int(match['channel_id']),match['provider'])

    async def callback(self,interaction):
        # No external lookup before the modal response; submit performs full
        # acceptance, current stage and private-room checks again.
        if not own_room(interaction,self.user_id,self.channel_id):
            await deny(interaction);return
        await interaction.response.send_modal(ProviderModal(self.user_id,self.channel_id,self.provider))



class ProviderSkip(discord.ui.DynamicItem[discord.ui.Button],template=r'at:onboard:skip:(?P<user_id>[0-9]+):(?P<channel_id>[0-9]+):(?P<provider>trucksbook|trucky|haulmp)'):
    def __init__(self,user_id,channel_id,provider):
        self.user_id,self.channel_id,self.provider=user_id,channel_id,provider
        super().__init__(discord.ui.Button(label=f'Skip {LABELS[provider]}',style=discord.ButtonStyle.secondary,
            custom_id=f'at:onboard:skip:{user_id}:{channel_id}:{provider}'))

    @classmethod
    async def from_custom_id(cls,interaction,item,match):
        return cls(int(match['user_id']),int(match['channel_id']),match['provider'])

    async def callback(self,interaction):
        if not own_room(interaction,self.user_id,self.channel_id):
            await deny(interaction);return
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            await _callbacks['skip_provider'](InteractionReply(interaction),self.provider)
        except Exception as error:
            print(f'ONBOARDING SKIP BUTTON FAILED: {type(error).__name__}',flush=True)
            await interaction.followup.send('Could not skip this step. Try !skip in your private room.',ephemeral=True)

def selection_view(user_id,channel_id,defaults=()):
    view=discord.ui.View(timeout=None)
    view.add_item(ProviderSelect(user_id,channel_id,defaults))
    view.add_item(ProviderNone(user_id,channel_id))
    return view


def view_for(user_id,channel_id,state):
    import onboarding_sequence as seq
    if not seq.selection_enabled() or 'selected_sources' not in state:return None
    step=seq.stage(state)
    if step==0:return selection_view(user_id,channel_id,seq.selection_defaults(state))
    if step in (2,3,4):
        view=discord.ui.View(timeout=None)
        view.add_item(ProviderEntry(user_id,channel_id,seq.ORDER[step-2]))
        view.add_item(ProviderSkip(user_id,channel_id,seq.ORDER[step-2]))
        return view
    return None
