"""Promote joining drivers when they send the external number bot's command."""
import discord

JOINING_ROLE_ID=1565389173727301774
DRIVER_ROLE_ID=1562499224178794546

def register(bot,guild_id):
    inflight=set()
    async def on_driver_number_request(message):
        if (message.guild is None or message.guild.id!=guild_id
            or message.author.bot or message.webhook_id is not None
            or message.content.strip().casefold()!='$getnumber'):
            return
        key=(message.guild.id,message.author.id)
        if key in inflight:return
        inflight.add(key)
        try:
            guild=message.guild
            member=await guild.fetch_member(message.author.id)
            if JOINING_ROLE_ID not in {r.id for r in member.roles}:return
            joining=guild.get_role(JOINING_ROLE_ID);driver=guild.get_role(DRIVER_ROLE_ID)
            me=guild.me
            if (joining is None or driver is None or me is None
                or not me.guild_permissions.manage_roles
                or joining.managed or driver.managed
                or me.top_role<=joining or me.top_role<=driver):
                print(f'DRIVER NUMBER ROLE HANDOFF BLOCKED user={member.id}: check Manage Roles and bot role hierarchy for both configured roles',flush=True)
                return
            if DRIVER_ROLE_ID not in {r.id for r in member.roles}:
                await member.add_roles(driver,reason='A&T joining driver used $getnumber',atomic=True)
            # Never remove the joining role before the driver role has been granted.
            await member.remove_roles(joining,reason='A&T driver role granted after $getnumber',atomic=True)
            print(f'DRIVER NUMBER ROLE HANDOFF COMPLETE user={member.id}',flush=True)
        except discord.NotFound:
            print(f'DRIVER NUMBER ROLE HANDOFF SKIPPED user={message.author.id}: member or role no longer exists',flush=True)
        except discord.HTTPException as error:
            # Failed additions leave the joining role intact. A failed removal can
            # be retried by the next command, without adding the driver role again.
            print(f'DRIVER NUMBER ROLE HANDOFF RETRY user={message.author.id} status={error.status}',flush=True)
        finally:
            inflight.discard(key)
    bot.add_listener(on_driver_number_request,'on_message')
