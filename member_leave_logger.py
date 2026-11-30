import asyncio
import os
from datetime import datetime, timedelta, timezone

import discord
LOG_CHANNEL_ID = 1566757781497843803
client = None


def format_duration(joined_at: datetime | None) -> str:
    if joined_at is None:
        return "Unknown"
    delta = datetime.now(timezone.utc) - joined_at
    days = delta.days
    years, days = divmod(days, 365)
    months, days = divmod(days, 30)
    hours, rem = divmod(delta.seconds, 3600)
    minutes = rem // 60

    parts = []
    if years:
        parts.append(f"{years} year{'s' if years != 1 else ''}")
    if months:
        parts.append(f"{months} month{'s' if months != 1 else ''}")
    if days:
        parts.append(f"{days} day{'s' if days != 1 else ''}")
    if not parts:  # under a day: show hours/minutes
        if hours:
            parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    return ", ".join(parts[:3])


async def find_leave_reason(guild: discord.Guild, member: discord.Member) -> str:
    """Discord doesn't send a 'reason' when someone leaves, so we check the
    audit log for a kick/ban. If nothing is found, they left on their own."""
    await asyncio.sleep(2)  # give the audit log time to update
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=30)

    if not guild.me.guild_permissions.view_audit_log:
        return "Unknown (bot needs **View Audit Log** permission)"

    try:
        for action, label in (
            (discord.AuditLogAction.ban, "Banned"),
            (discord.AuditLogAction.kick, "Kicked"),
        ):
            async for entry in guild.audit_logs(limit=10, action=action):
                if entry.target and entry.target.id == member.id and entry.created_at >= cutoff:
                    reason = entry.reason or "No reason provided"
                    return f"{label} by {entry.user.mention}: {reason}"
    except discord.Forbidden:
        return "Unknown (missing audit log access)"

    return "Left the server voluntarily"


async def on_member_remove(member: discord.Member):
    channel = client.get_channel(LOG_CHANNEL_ID) or await client.fetch_channel(LOG_CHANNEL_ID)

    roles = [r.mention for r in member.roles if r != member.guild.default_role]
    roles_text = ", ".join(roles) if roles else "No roles"
    if len(roles_text) > 1000:
        roles_text = roles_text[:1000] + "…"

    reason = await find_leave_reason(member.guild, member)

    embed = discord.Embed(
        title="📤 Member Left",
        color=discord.Color.red(),
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="👤 Who Left", value=f"{member.mention}\n`{member}`", inline=False)
    embed.add_field(name="🎭 Roles", value=roles_text, inline=False)
    embed.add_field(name="⏳ Time in Server", value=format_duration(member.joined_at), inline=False)
    embed.add_field(name="📝 Reason", value=reason, inline=False)
    embed.add_field(name="🆔 Discord ID", value=f"`{member.id}`", inline=False)

    await channel.send(embed=embed)


async def install(command_bot, guild_id):
    """Attach the supplied leave logger without replacing the existing event."""
    global client
    if os.getenv("AT_V2_ISOLATED_STAGING") == "YES":
        return
    if getattr(command_bot, "_member_leave_logger_installed", False):
        return
    client = command_bot

    async def leave_listener(member):
        if member.guild.id != guild_id:
            return
        try:
            await on_member_remove(member)
        except Exception as error:
            print(f"MEMBER LEAVE LOGGER ERROR: {type(error).__name__}: {error}", flush=True)

    command_bot.add_listener(leave_listener, "on_member_remove")
    command_bot._member_leave_logger_installed = True
    print("MEMBER LEAVE LOGGER READY", flush=True)
