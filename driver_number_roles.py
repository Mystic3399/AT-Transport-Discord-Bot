"""A&T role handover after successful explicit driver onboarding confirmation."""
import os
import discord
import welcome_access_system

JOINING_ROLE_ID = 1565389173727301774
DRIVER_ROLE_ID = 1562499224178794546


async def complete_onboarding_handoff(ctx, pool, guild_id, registration):
    """Grant the driver role only after the applicant's own completed !confirm.

    Not an on_message listener: $getnumber and failed !confirm attempts never
    call this function. Return False on failure so the channel remains retryable.
    """
    guild = ctx.guild
    if (guild is None or guild.id != guild_id or ctx.author.bot
            or os.getenv("AT_V2_ISOLATED_STAGING") == "YES"
            or not registration.enabled()):
        return False
    async with welcome_access_system.member_lock(ctx.author.id):
        try:
            # Recheck persisted completion in the applicant's exact channel.
            view = await registration.state(pool, ctx.author.id)
            session = view.get("session")
            if (not view["ready"] or view["steam_status"] != "Verified"
                    or not session or session["verification_channel_id"] != ctx.channel.id
                    or not any(view["accounts"][p]["status"] in ("Linked", "Verified")
                               for p in ("trucksbook", "trucky"))):
                return False
            async with pool.acquire() as conn:
                confirmed = await conn.fetchval("""
                    SELECT EXISTS(SELECT 1 FROM driver_verifications
                      WHERE discord_user_id=$1 AND verification_channel_id=$2
                        AND status='completed' AND completed_at IS NOT NULL)
                """, ctx.author.id, ctx.channel.id)
            if not confirmed:
                return False

            member = await guild.fetch_member(ctx.author.id)
            role_ids = {r.id for r in member.roles}
            if JOINING_ROLE_ID not in role_ids:
                return True  # Existing drivers and non-joining users are unchanged.
            if welcome_access_system.is_restricted(member):
                print(f"ONBOARDING ROLE HANDOFF BLOCKED user={member.id}: server verification or blacklist", flush=True)
                return False
            joining = guild.get_role(JOINING_ROLE_ID)
            driver = guild.get_role(DRIVER_ROLE_ID)
            me = guild.me
            if (joining is None or driver is None or me is None
                    or not me.guild_permissions.manage_roles
                    or joining.managed or driver.managed
                    or me.top_role <= joining or me.top_role <= driver):
                print(f"ONBOARDING ROLE HANDOFF BLOCKED user={member.id}: role hierarchy or permissions", flush=True)
                return False
            if DRIVER_ROLE_ID not in role_ids:
                await member.add_roles(driver, reason="A&T driver onboarding !confirm completed", atomic=True)
            # Keep the joining role until the driver role has been granted.
            # If removal fails, repeating !confirm retries without duplication.
            await member.remove_roles(joining, reason="A&T driver onboarding !confirm completed", atomic=True)
            print(f"ONBOARDING ROLE HANDOFF COMPLETE user={member.id}", flush=True)
            return True
        except discord.HTTPException as error:
            print(f"ONBOARDING ROLE HANDOFF RETRY user={ctx.author.id} status={error.status}", flush=True)
            return False
