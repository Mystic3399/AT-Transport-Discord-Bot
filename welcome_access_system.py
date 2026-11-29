"""A&T welcome/verification/blacklist integration adapted from the owner-supplied bot.py."""
import asyncio
import json
import os
from pathlib import Path

import discord
from discord import app_commands

# ---------- CONFIG ----------
GUILD_ID = 1493657615102775508
WELCOME_CHANNEL_ID = 1566757691303530516
RULES_CHANNEL_ID = 1493669498388222002
VERIFY_CHANNEL_ID_LINK = 1573800671512236072  # same as VERIFY_CHANNEL_ID below
INTRO_CHANNEL_ID = 1566900514883375217

# Role buttons on the welcome message
REACTION_ROLES = {
    "👋": 1565388942508036136,  # Visitor
    "🚛": 1565389173727301774,  # Want to Join A&T
    "📷": 1566763046297407549,  # Media Fans
    "✨": 1565390745039278100,  # Other VTC
}

# Blacklist command config
BLACKLIST_CHANNEL_ID = 1576613992137236603
BLACKLIST_ROLE_ID = 1576702486239117352
# Verification config
VERIFY_CHANNEL_ID = 1573800671512236072
UNVERIFIED_ROLE_ID = 1573800818250088658  # given to every new member until they verify
VERIFIED_ROLE_ID = 1560631461735039127    # given when they click the verify button

# Extra role given (along with the blacklist role) when a blacklisted user rejoins
BLACKLIST_REJOIN_EXTRA_ROLE_ID = UNVERIFIED_ROLE_ID
BLACKLIST_ALLOWED_ROLE_IDS = {
    1493662151473369280,
    1494054587055870012,
    1573498775111204954,
    1576706457632636988,
}

# Banner image on the welcome embed.
# Discord CDN links EXPIRE, so for a permanent image save the GIF as "welcome.gif" in the same folder as bot.py.
# If that file exists the bot uploads it; otherwise it falls back to the link below.
_stored_images = [p for p in (Path("/driver-number-data/welcome.gif"), Path("/driver-number-data/welcome.png")) if p.is_file()]
WELCOME_IMAGE_FILE = max(_stored_images, key=lambda p: p.stat().st_mtime) if _stored_images else next((p for p in (Path(__file__).parent / "welcome.gif", Path(__file__).parent / "wolf.gif") if p.is_file()), Path(__file__).parent / "welcome.gif")
WELCOME_SOURCE_CHANNEL_ID = 1562933497310744597
WELCOME_SOURCE_ATTACHMENT_ID = 1573495210766368778
WELCOME_SOURCE_LIMIT = 40 * 1024 * 1024
WELCOME_UPLOAD_LIMIT = 8 * 1024 * 1024
WELCOME_IMAGE_URL = (
    "https://cdn.discordapp.com/attachments/1562933497310744597/1573495210766368778/"
    "Continuous_cinematic_shot__the_exact_blue_aurora_wolf_Viking.gif"
    "?ex=6b0d6bdc&is=6b0c1a5c&hm=3399bb40d464a5ecec9325c33c8731d51616a477dcb72533f325c8a4d2d1d817&"
)

WELCOME_TITLE = "🚛 Welcome to A&T Transport LTD!"

WELCOME_TEXT = """We're really glad to have you here. Whether you're a driver, a dispatcher, a customer, or just curious about what we do, you're in the right place.

Here's how to get started:

📜 Read the rules in {rules} so we all keep this a friendly and professional space.

✅ You must go to {verify} to verify.

💬 Say hello in {hello} and tell us a bit about yourself.

**What you'll find here:**

* Company news and announcements
* Route and schedule updates
* Team chat and community discussion
* Support and answers to your questions

Please be respectful, keep things on topic, and help each other out. We're a team, on and off the road. 🚛

Enjoy your stay, and welcome aboard!

**The A&T Transport LTD Management Team**

**Click a button below to get your role!**
👋 = Visitor
🚛 = Want to Join A&T
📷 = Media Fans
✨ = Other VTC"""


def _channel_ref(channel_id: int, dm: bool) -> str:
    # In a server a channel mention works; in DMs a full link is needed
    if dm:
        return f"https://discord.com/channels/{GUILD_ID}/{channel_id}"
    return f"<#{channel_id}>"


def build_welcome_embed(member: discord.Member | None = None, dm: bool = False) -> discord.Embed:
    description = (
        WELCOME_TEXT
        .replace("{rules}", _channel_ref(RULES_CHANNEL_ID, dm))
        .replace("{verify}", _channel_ref(VERIFY_CHANNEL_ID_LINK, dm))
        .replace("{hello}", _channel_ref(INTRO_CHANNEL_ID, dm))
    )
    if member is not None:
        description = f"**You are member #{member.guild.member_count} in the server!**\n\n" + description
    embed = discord.Embed(
        title=WELCOME_TITLE,
        description=description,
        colour=discord.Colour.blue(),
    )
    if member is not None:
        embed.set_thumbnail(url=member.display_avatar.url)
    if WELCOME_IMAGE_FILE.exists():
        embed.set_image(url=f"attachment://{WELCOME_IMAGE_FILE.name}")
    else:
        embed.set_image(url=WELCOME_IMAGE_URL)
    embed.set_footer(text="A&T Transport LTD Management Team")
    return embed


class WelcomeRolesView(discord.ui.View):
    """4 role buttons under the welcome message. Clicking toggles the role on/off."""

    def __init__(self):
        super().__init__(timeout=None)  # persistent: keeps working after restarts

    async def _toggle(self, interaction: discord.Interaction, role_id: int):
        if interaction.guild_id not in (None, GUILD_ID):
            await interaction.response.send_message("This button belongs to A&T Transport LTD.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        async with member_lock(interaction.user.id):
            await self._toggle_locked(interaction, role_id)

    async def _toggle_locked(self, interaction: discord.Interaction, role_id: int):
        # In a DM there is no interaction.guild, so fall back to the server's ID
        guild = interaction.guild or client.get_guild(GUILD_ID)
        if guild is None:
            await interaction.followup.send("❌ I couldn't find the server. Please contact staff.", ephemeral=True)
            return
        role = guild.get_role(role_id)
        if role is None:
            await interaction.followup.send("❌ That role doesn't exist. Please contact staff.", ephemeral=True)
            return
        try:
            member = await guild.fetch_member(interaction.user.id)
        except discord.HTTPException:
            await interaction.followup.send("❌ You need to be in the server to get a role.", ephemeral=True)
            return
        try:
            if role in member.roles:
                await member.remove_roles(role, reason="Welcome button")
                await interaction.followup.send(f"Removed the **{role.name}** role.", ephemeral=True)
            else:
                await member.add_roles(role, reason="Welcome button")
                await interaction.followup.send(f"You now have the **{role.name}** role! ✅", ephemeral=True)
        except discord.HTTPException:
            await interaction.followup.send("❌ I couldn't change that role. Please contact staff.", ephemeral=True)

    @discord.ui.button(label="Visitor", emoji="👋", style=discord.ButtonStyle.secondary, custom_id="welcome_role_visitor")
    async def visitor(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._toggle(interaction, REACTION_ROLES["👋"])

    @discord.ui.button(label="Want to Join A&T", emoji="🚛", style=discord.ButtonStyle.primary, custom_id="welcome_role_join")
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._toggle(interaction, REACTION_ROLES["🚛"])

    @discord.ui.button(label="Media Fans", emoji="📷", style=discord.ButtonStyle.secondary, custom_id="welcome_role_media")
    async def media(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._toggle(interaction, REACTION_ROLES["📷"])

    @discord.ui.button(label="Other VTC", emoji="✨", style=discord.ButtonStyle.secondary, custom_id="welcome_role_vtc")
    async def vtc(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._toggle(interaction, REACTION_ROLES["✨"])


async def send_welcome_message(destination, member: discord.Member | None = None, dm: bool = False):
    """Posts the welcome embed with the 4 role buttons (to a channel, or to a member's DMs)."""
    kwargs = {}
    if WELCOME_IMAGE_FILE.exists():
        kwargs["file"] = discord.File(WELCOME_IMAGE_FILE)
    if not dm and member is not None:
        kwargs["content"] = member.mention
        kwargs["allowed_mentions"] = discord.AllowedMentions(users=[member], roles=False, everyone=False)
    return await destination.send(
        embed=build_welcome_embed(member, dm=dm),
        view=WelcomeRolesView(),
        **kwargs,
    )


def build_verify_embed() -> discord.Embed:
    embed = discord.Embed(
        title="✅ Verification",
        description=(
            "Welcome to **A&T Transport LTD**!\n\n"
            "To get access to the rest of the server, click the **Verify** button below."
        ),
        colour=discord.Colour.green(),
    )
    embed.set_footer(text="A&T Transport LTD Management Team")
    return embed


class VerifyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)  # persistent: keeps working after restarts

    @discord.ui.button(label="Verify", style=discord.ButtonStyle.success, emoji="✅", custom_id="verify_button")
    async def verify(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild_id != GUILD_ID or interaction.channel_id != VERIFY_CHANNEL_ID:
            await interaction.response.send_message("Use the A&T verification channel.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        async with member_lock(interaction.user.id):
            await self._verify_locked(interaction)

    async def _verify_locked(self, interaction):
        guild = interaction.guild
        try:
            member = await guild.fetch_member(interaction.user.id)
        except discord.HTTPException:
            await interaction.followup.send("Unable to check your membership. Try again.", ephemeral=True)
            return
        verified_role = guild.get_role(VERIFIED_ROLE_ID)
        unverified_role = guild.get_role(UNVERIFIED_ROLE_ID)

        if verified_role is None:
            await interaction.followup.send(
                "❌ The verified role doesn't exist. Please contact a staff member.", ephemeral=True
            )
            return
        if verified_role in member.roles and unverified_role not in member.roles:
            await interaction.followup.send("You're already verified! ✅", ephemeral=True)
            return

        try:
            if verified_role not in member.roles:
                await member.add_roles(verified_role, reason="Verified via button")
            if unverified_role is not None and unverified_role in member.roles:
                await member.remove_roles(unverified_role, reason="Verified via button")
        except discord.HTTPException:
            await interaction.followup.send(
                "❌ I couldn't give you the role. Please contact a staff member.", ephemeral=True
            )
            return
        await interaction.followup.send("You're verified, welcome aboard! 🚛", ephemeral=True)


# ---------- STORAGE (remembers the reaction-role message) ----------
DATA_FILE = Path("/driver-number-data/data.json")
_joining = set()
_locks = {}

def member_lock(user_id):
    return _locks.setdefault(user_id, asyncio.Lock())

def is_restricted(member):
    return (member.guild.id == GUILD_ID and not member.bot and
            (member.id in _joining or any(r.id in (UNVERIFIED_ROLE_ID, BLACKLIST_ROLE_ID) for r in member.roles)))


def load_data() -> dict:
    try:
        return json.loads(DATA_FILE.read_text())
    except FileNotFoundError:
        return {}


def save_data(data: dict) -> None:
    temporary = DATA_FILE.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(data, indent=2), encoding='utf-8')
    os.replace(temporary, DATA_FILE)


# ---------- CLIENT ----------
intents = discord.Intents.default()
intents.members = True  # privileged: enable in Developer Portal
intents.message_content = True  # privileged: enable in Developer Portal (needed for ?blacklist)

client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)


@tree.command(
    name="setupwelcome",
    description="Post the welcome / reaction-role message in the welcome channel",
)
@app_commands.default_permissions(administrator=True)
async def setupwelcome(interaction: discord.Interaction):
    if interaction.guild_id != GUILD_ID or not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("Only A&T administrators can use this command.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        channel = client.get_channel(WELCOME_CHANNEL_ID) or await client.fetch_channel(
            WELCOME_CHANNEL_ID
        )
        await send_welcome_message(channel)

        await interaction.followup.send(
            f"Welcome message posted in <#{WELCOME_CHANNEL_ID}>.", ephemeral=True
        )
    except Exception as e:
        print("Setup error:", e)
        await interaction.followup.send(
            "Something went wrong. Check my permissions in the welcome channel.",
            ephemeral=True,
        )


@tree.command(
    name="setupverify",
    description="Post the verification embed with the Verify button",
)
@app_commands.default_permissions(administrator=True)
async def setupverify(interaction: discord.Interaction):
    if interaction.guild_id != GUILD_ID or not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("Only A&T administrators can use this command.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        channel = client.get_channel(VERIFY_CHANNEL_ID) or await client.fetch_channel(VERIFY_CHANNEL_ID)
        msg = await channel.send(embed=build_verify_embed(), view=VerifyView())
        data = load_data()
        data["verify_message_id"] = msg.id
        save_data(data)
        await interaction.followup.send(f"Verification message posted in <#{VERIFY_CHANNEL_ID}>.", ephemeral=True)
    except Exception as e:
        print("Verify setup error:", e)
        await interaction.followup.send(
            "Something went wrong. Check my permissions in the verification channel.", ephemeral=True
        )


# When someone joins: reset their roles, then post the welcome embed (with role buttons)
async def on_member_join(member: discord.Member):
    if member.guild.id != GUILD_ID or member.bot:
        return
    _joining.add(member.id)
    async with member_lock(member.id):
        try:
            role_ids = [UNVERIFIED_ROLE_ID]
            if str(member.id) in load_data().get("blacklisted", {}):
                role_ids.append(BLACKLIST_ROLE_ID)
            wanted = [member.guild.get_role(rid) for rid in role_ids]
            if any(r is None for r in wanted):
                raise RuntimeError("Required join role missing")
            me = member.guild.me
            if me is None or not me.guild_permissions.manage_roles:
                raise RuntimeError("Manage Roles permission missing")
            if any(r >= me.top_role for r in wanted):
                raise RuntimeError("Required join role is above the bot")
            # Discord-managed and higher roles cannot be removed by this bot.
            keep = [r for r in member.roles if not r.is_default()
                    and (r.managed or r >= me.top_role)]
            updated = await member.edit(roles=list(set(wanted + keep)), reason="Join: reset roles")
            if updated is not None and UNVERIFIED_ROLE_ID in {r.id for r in updated.roles}:
                _joining.discard(member.id)
            if any(not r.managed for r in keep):
                print("WELCOME JOIN RESET: hierarchy-protected roles retained", flush=True)
        except Exception as error:
            print(f"WELCOME JOIN RESET ERROR: {type(error).__name__}: {error}", flush=True)
            # Do not silently treat a failed reset as verification.
            try:
                role = member.guild.get_role(UNVERIFIED_ROLE_ID)
                if role is not None:
                    await member.add_roles(role, reason="Join: ensure unverified access")
            except discord.HTTPException:
                print("WELCOME UNVERIFIED ROLE ERROR", flush=True)
    try:
        channel = client.get_channel(WELCOME_CHANNEL_ID) or await client.fetch_channel(WELCOME_CHANNEL_ID)
        if channel.guild.id == GUILD_ID:
            await send_welcome_message(channel, member)
            print("WELCOME CHANNEL DELIVERED", flush=True)
    except Exception as error:
        print(f"WELCOME CHANNEL ERROR: {type(error).__name__}: {error}", flush=True)
    try:
        await send_welcome_message(member, member, dm=True)
        print("WELCOME DM DELIVERED", flush=True)
    except discord.Forbidden:
        print("WELCOME DM CLOSED", flush=True)
    except Exception as error:
        print(f"WELCOME DM ERROR: {type(error).__name__}", flush=True)


# If staff manually remove the blacklist role, stop re-applying it on rejoin
async def on_member_update(before: discord.Member, after: discord.Member):
    if after.guild.id != GUILD_ID or after.bot:
        return
    if UNVERIFIED_ROLE_ID in {r.id for r in after.roles}:
        _joining.discard(after.id)
    had = any(r.id == BLACKLIST_ROLE_ID for r in before.roles)
    has = any(r.id == BLACKLIST_ROLE_ID for r in after.roles)
    if had and not has:
        data = load_data()
        if data.get("blacklisted", {}).pop(str(after.id), None) is not None:
            save_data(data)


# ---------- ?blacklist <discord id> <reason> ----------
async def on_message(message: discord.Message):
    if message.author.bot or message.guild is None or message.guild.id != GUILD_ID:
        return
    if not message.content.split() or message.content.split()[0].lower() != "?blacklist":
        return
    # Only works in the designated channel
    if message.channel.id != BLACKLIST_CHANNEL_ID:
        return
    # Only works for the allowed roles
    author_role_ids = {r.id for r in message.author.roles}
    if not author_role_ids & BLACKLIST_ALLOWED_ROLE_IDS:
        await message.reply("❌ You don't have permission to use this command.")
        return

    parts = message.content.split(maxsplit=2)
    if len(parts) < 3:
        await message.reply("Usage: `?blacklist <discord id> <reason>`")
        return

    raw_id = parts[1].strip("<@!>")
    reason = parts[2].strip()
    if not raw_id.isascii() or not raw_id.isdigit() or not 15 <= len(raw_id) <= 20:
        await message.reply("❌ Please provide a valid Discord ID.\nUsage: `?blacklist <discord id> <reason>`")
        return

    try:
        target = message.guild.get_member(int(raw_id)) or await message.guild.fetch_member(int(raw_id))
    except discord.NotFound:
        await message.reply("❌ I couldn't find that user in this server.")
        return

    role = message.guild.get_role(BLACKLIST_ROLE_ID)
    if role is None:
        await message.reply("❌ The blacklist role doesn't exist. Check the role ID in the bot config.")
        return

    try:
        await target.add_roles(role, reason=f"Blacklisted by {message.author} | {reason}")
    except discord.Forbidden:
        await message.reply("❌ I don't have permission to give that role. Move my role above the blacklist role.")
        return
    except Exception as e:
        print("Blacklist error:", e)
        await message.reply("❌ Something went wrong while blacklisting that user.")
        return

    # Remember them so the role is re-applied if they leave and rejoin
    data = load_data()
    data.setdefault("blacklisted", {})[str(target.id)] = reason
    save_data(data)

    embed = discord.Embed(
        title="🚫 User Blacklisted",
        colour=discord.Colour.red(),
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(
        name="Blacklisted User",
        value=f"{target.mention}\n`{target}` ({target.id})",
        inline=False,
    )
    embed.add_field(
        name="Blacklisted By",
        value=f"{message.author.mention}\n`{message.author}` ({message.author.id})",
        inline=False,
    )
    embed.add_field(name="Reason", value=reason[:1024], inline=False)
    embed.set_thumbnail(url=target.display_avatar.url)
    await message.channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())


@tree.command(name="testwelcome", description="Test the new welcome channel message and DM")
@app_commands.default_permissions(administrator=True)
async def testwelcome(interaction: discord.Interaction):
    if interaction.guild_id != GUILD_ID or not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("Only A&T administrators can use this command.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    posted = sent = False
    try:
        channel = client.get_channel(WELCOME_CHANNEL_ID) or await client.fetch_channel(WELCOME_CHANNEL_ID)
        await send_welcome_message(channel, interaction.user)
        posted = True
    except discord.HTTPException:
        pass
    try:
        await send_welcome_message(interaction.user, interaction.user, dm=True)
        sent = True
    except discord.HTTPException:
        pass
    await interaction.followup.send(f"Welcome channel: {'sent' if posted else 'failed'} | DM: {'sent' if sent else 'failed or closed'}", ephemeral=True)


class LegacyWelcomeView(discord.ui.View):
    """Keep older role buttons working after the new welcome system replaces them."""
    def __init__(self):
        super().__init__(timeout=None)
        for old_id, emoji in (("role_visiting","👋"), ("role_join_vtc","🚛"), ("role_media_pings","📷")):
            button = discord.ui.Button(label=emoji, custom_id=old_id)
            async def callback(interaction, role_id=REACTION_ROLES[emoji]):
                await WelcomeRolesView()._toggle(interaction, role_id)
            button.callback = callback
            self.add_item(button)


def _prepare_welcome_asset(payload):
    """Keep the original image if it fits, or optimise GIF animation for Discord."""
    from io import BytesIO
    from PIL import Image
    if not payload.startswith((b"GIF87a", b"GIF89a", b"\x89PNG\r\n\x1a\n")):
        raise ValueError("Attach a genuine GIF or PNG image")
    with Image.open(BytesIO(payload)) as image:
        fmt = image.format
        if fmt not in ("GIF", "PNG") or image.width * image.height > 4000000:
            raise ValueError("Unsupported or oversized image dimensions")
        frames = getattr(image, "n_frames", 1)
        if frames > 600:
            raise ValueError("Animation exceeds 600 frames")
        suffix = ".gif" if fmt == "GIF" else ".png"
        if len(payload) <= WELCOME_UPLOAD_LIMIT:
            # Decode all frames to catch truncated/corrupt attachments.
            for k in range(frames):
                image.seek(k)
                image.load()
            return bytes(payload), suffix, frames, False
        if fmt != "GIF":
            raise ValueError("PNG exceeds the 8 MiB attachment limit")
        # Preserve motion and elapsed time when reducing a large GIF.
        from PIL import ImageOps
        for width, step in ((960, 1), (768, 2), (640, 3), (480, 4), (320, 6)):
            output = []
            durations = []
            for k in range(frames):
                image.seek(k)
                duration = max(20, int(image.info.get("duration", 100) or 100))
                if k % step == 0:
                    frame = ImageOps.contain(image.convert("RGB"), (width, width * 2), Image.Resampling.LANCZOS)
                    output.append(frame.quantize(colors=128))
                    durations.append(duration)
                else:
                    durations[-1] += duration
            buffer = BytesIO()
            output[0].save(buffer, format="GIF", save_all=True, append_images=output[1:],
                           duration=durations, loop=image.info.get("loop", 0), optimize=True,
                           disposal=2)
            if buffer.tell() <= WELCOME_UPLOAD_LIMIT:
                return buffer.getvalue(), ".gif", len(output), True
    raise ValueError("Animation could not be reduced to Discord's attachment limit")


async def _store_welcome_asset(payload):
    global WELCOME_IMAGE_FILE
    data, suffix, frames, optimised = await asyncio.to_thread(_prepare_welcome_asset, payload)
    destination = DATA_FILE.parent / ("welcome" + suffix)
    temporary = destination.with_suffix(suffix + ".tmp")
    temporary.write_bytes(data)
    os.replace(temporary, destination)
    WELCOME_IMAGE_FILE = destination
    # The other extension is stale, so do not prefer it after a restart.
    other = DATA_FILE.parent / ("welcome.png" if suffix == ".gif" else "welcome.gif")
    other.unlink(missing_ok=True)
    print(f"WELCOME IMAGE SAVED: format={suffix} bytes={len(data)} frames={frames} optimised={optimised}", flush=True)
    return frames, optimised


async def _download_welcome_url(url):
    import aiohttp
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=45)) as session:
        async with session.get(url, allow_redirects=False) as response:
            response.raise_for_status()
            if response.content_length is not None and response.content_length > WELCOME_SOURCE_LIMIT:
                raise ValueError("Source attachment exceeds 40 MiB")
            payload = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                payload.extend(chunk)
                if len(payload) > WELCOME_SOURCE_LIMIT:
                    raise ValueError("Source attachment exceeds 40 MiB")
    return bytes(payload)


async def cache_welcome_image():
    """Recover the exact original attachment, including a renewed CDN URL."""
    if WELCOME_IMAGE_FILE.is_file():
        print("WELCOME IMAGE PERSISTENT STORAGE READY", flush=True)
        return
    try:
        payload = await _download_welcome_url(WELCOME_IMAGE_URL)
        await _store_welcome_asset(payload)
        return
    except Exception as error:
        print(f"WELCOME ORIGINAL URL UNAVAILABLE: {type(error).__name__}: {error}", flush=True)
    try:
        channel = await client.fetch_channel(WELCOME_SOURCE_CHANNEL_ID)
        if channel.guild.id != GUILD_ID:
            raise ValueError("Source channel is not in configured guild")
        async for message in channel.history(limit=200):
            for attachment in message.attachments:
                if attachment.id != WELCOME_SOURCE_ATTACHMENT_ID:
                    continue
                if attachment.size > WELCOME_SOURCE_LIMIT:
                    raise ValueError("Source attachment exceeds 40 MiB")
                await _store_welcome_asset(await _download_welcome_url(attachment.url))
                return
        raise ValueError("Original attachment not found in recent history")
    except Exception as error:
        print(f"WELCOME IMAGE RECOVERY UNAVAILABLE: {type(error).__name__}: {error}", flush=True)


@tree.command(name="setwelcomeimage", description="Save a GIF or PNG permanently for welcome messages")
@app_commands.default_permissions(administrator=True)
async def setwelcomeimage(interaction: discord.Interaction, image: discord.Attachment):
    if interaction.guild_id != GUILD_ID or not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("Only A&T administrators can use this command.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        if image.size > WELCOME_SOURCE_LIMIT:
            raise ValueError("Image must be 40 MiB or smaller.")
        frames, optimised = await _store_welcome_asset(await _download_welcome_url(image.url))
        detail = f"{frames} animation frames" if frames > 1 else "single-frame image"
        await interaction.followup.send(
            f"Welcome image saved permanently ({detail}{', optimised for Discord' if optimised else ''}). Run /testwelcome to preview.",
            ephemeral=True)
    except ValueError as error:
        await interaction.followup.send(str(error), ephemeral=True)
    except Exception as error:
        print(f"WELCOME IMAGE UPLOAD FAILED: {type(error).__name__}", flush=True)
        await interaction.followup.send("Unable to save the image. The existing welcome image was retained.", ephemeral=True)


async def install(command_bot, guild_id):
    global client
    if os.getenv("AT_V2_ISOLATED_STAGING") == "YES" or guild_id != GUILD_ID:
        return
    if getattr(command_bot, "_welcome_v2_installed", False):
        return
    if not os.path.ismount(DATA_FILE.parent):
        raise RuntimeError("Welcome blacklist persistent volume is not mounted")
    commands = tree.get_commands()
    for command in commands:
        if command_bot.tree.get_command(command.name):
            raise RuntimeError(f"Welcome command conflict: {command.name}")
    client = command_bot
    await cache_welcome_image()
    for command in commands:
        command_bot.tree.add_command(command)
    command_bot.add_view(WelcomeRolesView())
    command_bot.add_view(VerifyView())
    command_bot.add_view(LegacyWelcomeView())
    command_bot.add_listener(on_message, "on_message")
    command_bot._welcome_v2_installed = True
    print("WELCOME VERIFICATION BLACKLIST INTEGRATION READY", flush=True)
