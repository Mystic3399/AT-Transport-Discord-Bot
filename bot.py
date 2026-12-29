import os
import re
import asyncio
import math
import sys
import unicodedata
import json
from datetime import date, datetime, time, timedelta, timezone
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

import tachograph
import trailer_catalog
import career_details
import career_ui
import career_summary_art
import website_company_bridge
import career_art
import race_progression
import shared_driver_ranks
import race_announcements
import steam_profile_names
import onboarding_flow
import recruitment_ticket_bridge
import onboarding_sequence
import onboarding_controls
import accepted_application_onboarding
import provider_cards
import haulmp_link_review
import account_unlink
import welcome_access_system

import aiohttp
import asyncpg
import discord
from aiohttp import web
from bs4 import BeautifulSoup
from discord.ext import commands, tasks
import trucky_linking
import trucky_membership_adapter
import unified_driver_profiles
import steam_openid_v2
import trucky_staging_receiver_v2
from pending_race_mileage_v2 import read_pending_race, read_pending_account_inventory
from mileage_audit_confirmation_v2 import (
    SCHEMA as MILEAGE_AUDIT_PREVIEW_SCHEMA, AuditPreviewError,
    create_mileage_audit_preview, validate_mileage_audit_preview,
    consume_mileage_audit_preview, audit_source_allowed, explicit_audit_miles,
    reconciled_repair_delta,
)

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
except ImportError:
    Image = None
    ImageDraw = None
    ImageFilter = None
    ImageFont = None
    ImageOps = None


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

TOKEN = os.getenv("DISCORD_TOKEN")
DATABASE_URL = os.getenv("DATABASE_URL")
GUILD_ID = int(os.getenv("GUILD_ID"))

# Fail closed in isolated staging before any bot connection, DB setup, or
# background task can interact with Discord. Production is unaffected.
if os.getenv("AT_V2_ISOLATED_STAGING") == "YES":
    staging_guild = os.getenv("STAGING_GUILD_ID", "").strip()
    if not staging_guild.isdecimal() or int(staging_guild) <= 0:
        raise RuntimeError("Staging requires a valid STAGING_GUILD_ID")
    if GUILD_ID != int(staging_guild):
        raise RuntimeError("Staging GUILD_ID must equal STAGING_GUILD_ID")
    if not os.getenv("DISCORD_TOKEN", "").strip():
        raise RuntimeError("Staging requires DISCORD_TOKEN")
    if not DATABASE_URL:
        raise RuntimeError("Staging requires isolated DATABASE_URL")



def optional_snowflake_env(variable_name):
    """Read an optional Discord ID without making bot startup fragile."""
    raw_value = os.getenv(variable_name, "").strip()

    if not raw_value:
        return None

    try:
        value = int(raw_value)
    except ValueError:
        print(
            f"CONFIGURATION ERROR: {variable_name} must be a valid "
            "Discord channel ID. Milestone announcements are disabled."
        )
        return None

    if value <= 0:
        print(
            f"CONFIGURATION ERROR: {variable_name} must be a valid "
            "Discord channel ID. Milestone announcements are disabled."
        )
        return None

    return value


MILESTONE_ANNOUNCEMENT_CHANNEL_ID = optional_snowflake_env(
    "MILESTONE_ANNOUNCEMENT_CHANNEL_ID"
)

HALL_OF_FAME_CHANNEL_ID = optional_snowflake_env(
    "HALL_OF_FAME_CHANNEL_ID"
)
MILEAGE_CLUB_40K_CHANNEL_ID = optional_snowflake_env(
    "MILEAGE_CLUB_40K_CHANNEL_ID"
)
DRIVER_LEADERBOARD_CHANNEL_ID = optional_snowflake_env(
    "DRIVER_LEADERBOARD_CHANNEL_ID"
)
WEEKLY_CHAMPION_ROLE_ID = optional_snowflake_env(
    "WEEKLY_CHAMPION_ROLE_ID"
)
DRIVER_OF_THE_MONTH_ROLE_ID = optional_snowflake_env(
    "DRIVER_OF_THE_MONTH_ROLE_ID"
)

UK_TIMEZONE = ZoneInfo("Europe/London")


def first_optional_snowflake_env(*variable_names):
    """Return the first configured ID from a group of compatible names."""
    for variable_name in variable_names:
        if os.getenv(variable_name, "").strip():
            return optional_snowflake_env(variable_name)
    return None


# Achievement roles are cumulative and permanent while the driver is in the
# server. Multiple names are accepted to remain compatible with the Railway
# variables used during planning and with the conventional *_ROLE_ID spelling.
ACHIEVEMENT_ROLES = [
    (40000, first_optional_snowflake_env(
        "ACHIEVEMENT_40K_ROLE_ID", "ACHIEVEMENT_ROLE_40K",
        "ROLE_ACHIEVEMENT_40K", "ROLE_40K_ACHIEVEMENT",
        "ROLE_MILEAGE_CLUB_40K", "ROLE_40K_MILEAGE_CLUB"),
     "40K Mileage Club"),
    (100000, first_optional_snowflake_env(
        "ACHIEVEMENT_100K_ROLE_ID", "ACHIEVEMENT_ROLE_100K",
        "ROLE_ACHIEVEMENT_100K", "ROLE_100K_ACHIEVEMENT",
        "ROLE_MILEAGE_CLUB_100K"),
     "100K Achievement"),
    (250000, first_optional_snowflake_env(
        "ACHIEVEMENT_250K_ROLE_ID", "ACHIEVEMENT_ROLE_250K",
        "ROLE_ACHIEVEMENT_250K", "ROLE_250K_ACHIEVEMENT",
        "ROLE_MILEAGE_CLUB_250K"),
     "250K Achievement"),
    (500000, first_optional_snowflake_env(
        "ACHIEVEMENT_500K_ROLE_ID", "ACHIEVEMENT_ROLE_500K",
        "ROLE_ACHIEVEMENT_500K", "ROLE_500K_ACHIEVEMENT",
        "ROLE_MILEAGE_CLUB_500K"),
     "500K Achievement"),
    (750000, first_optional_snowflake_env(
        "ACHIEVEMENT_750K_ROLE_ID", "ACHIEVEMENT_ROLE_750K",
        "ROLE_ACHIEVEMENT_750K", "ROLE_750K_ACHIEVEMENT",
        "ROLE_MILEAGE_CLUB_750K"),
     "750K Achievement"),
    (1000000, first_optional_snowflake_env(
        "ACHIEVEMENT_1M_ROLE_ID", "ACHIEVEMENT_ROLE_1M",
        "ROLE_ACHIEVEMENT_1M", "ROLE_1M_ACHIEVEMENT",
        "ROLE_MILEAGE_CLUB_1M"),
     "1M Achievement"),
]

# Hall of Fame roles are highest-tier-only. These are deliberately separate
# from both normal progression roles and permanent cumulative achievements.
HALL_OF_FAME_ROLES = [
    (250000, first_optional_snowflake_env(
        "HALL_OF_FAME_VETERAN_ROLE_ID", "HOF_VETERAN_ROLE_ID",
        "ROLE_HOF_VETERAN", "ROLE_HOF_VETERAN_250K",
        "ROLE_HALL_OF_FAME_VETERAN"), "Veteran"),
    (500000, first_optional_snowflake_env(
        "HALL_OF_FAME_ELITE_ROLE_ID", "HOF_ELITE_ROLE_ID",
        "ROLE_HOF_ELITE", "ROLE_HOF_ELITE_500K",
        "ROLE_HALL_OF_FAME_ELITE"), "Elite"),
    (1000000, first_optional_snowflake_env(
        "HALL_OF_FAME_IMMORTAL_ROLE_ID", "HOF_IMMORTAL_ROLE_ID",
        "ROLE_HOF_IMMORTAL", "ROLE_HOF_IMMORTAL_1M",
        "ROLE_HALL_OF_FAME_IMMORTAL"), "Immortal"),
]

PERMANENT_SYNC_LOCK = asyncio.Lock()
LIVE_DISPLAY_LOCK = asyncio.Lock()
LEADERBOARD_UPDATE_LOCK = asyncio.Lock()
permanent_history_synced = False


# --------------------------------------------------
# ONBOARDING CONFIGURATION
# --------------------------------------------------

ONBOARDING_CHANNEL_ID = int(
    os.getenv(
        "ONBOARDING_CHANNEL_ID",
        "1553652697184473210",
    )
)

VERIFICATION_CATEGORY_ID = int(
    os.getenv(
        "VERIFICATION_CATEGORY_ID",
        "1553650713874407504",
    )
)

DRIVER_RECORDS_CATEGORY_ID = int(
    os.getenv(
        "DRIVER_RECORDS_CATEGORY_ID",
        "1553650853393727558",
    )
)

VERIFICATION_LOG_CHANNEL_ID = int(
    os.getenv(
        "VERIFICATION_LOG_CHANNEL_ID",
        "1553650941105020949",
    )
)

VERIFICATION_STAFF_ROLE_IDS = {
    int(role_id.strip())
    for role_id in os.getenv(
        "VERIFICATION_STAFF_ROLE_IDS",
        (
            "1493662151473369280,"
            "1494054587055870012,"
            "1542938047455432734,"
            "1553651916280561735"
        ),
    ).split(",")
    if role_id.strip()
}


# --------------------------------------------------
# A&T PROGRESSION ROLES
# --------------------------------------------------

PROGRESSION_ROLES = [
    (
        0,
        int(os.getenv("ROLE_NEW_DRIVER") or "0"),
        "A&T New Driver",
    ),
    (
        5000,
        int(os.getenv("ROLE_ROAD_RUNNER") or "0"),
        "Road Runner",
    ),
    (
        10000,
        int(os.getenv("ROLE_DISTANCE_DRIVER") or "0"),
        "Distance Driver",
    ),
    (
        15000,
        int(os.getenv("ROLE_AURORA_DRIVER") or "0"),
        "Aurora Driver",
    ),
    (
        20000,
        int(os.getenv("ROLE_WOLF_PACK_DRIVER") or "0"),
        "Wolf Pack Driver",
    ),
    (
        25000,
        int(os.getenv("ROLE_VIKING_HAULER") or "0"),
        "Viking Hauler",
    ),
    (
        30000,
        int(os.getenv("ROLE_ELITE_HAULER") or "0"),
        "Elite Hauler",
    ),
    (
        35000,
        int(os.getenv("ROLE_AT_VETERAN") or "0"),
        "A&T Veteran",
    ),
    (
        40000,
        int(os.getenv("ROLE_AT_ROAD_LEGEND") or "0"),
        "A&T Road Legend",
    ),
    (
        50000,
        int(os.getenv("ROLE_BEYOND_HORIZONS") or "0"),
        "Beyond Horizons",
    ),
    (
        75000,
        int(os.getenv("ROLE_HORIZON_WOLF") or "0"),
        "Horizon Wolf",
    ),
    (
        100000,
        int(os.getenv("ROLE_AT_CENTURION") or "0"),
        "A&T Centurion",
    ),
    (
        150000,
        int(os.getenv("ROLE_VIKING_PATHFINDER") or "0"),
        "Viking Pathfinder",
    ),
    (
        200000,
        int(os.getenv("ROLE_ROAD_GUARDIAN") or "0"),
        "Road Guardian",
    ),
    (
        300000,
        int(os.getenv("ROLE_AURORA_PATHFINDER") or "0"),
        "Aurora Pathfinder",
    ),
    (
        400000,
        int(os.getenv("ROLE_VIKING_ROADMASTER") or "0"),
        "Viking Roadmaster",
    ),
    (
        500000,
        int(os.getenv("ROLE_HORIZON_LEGEND") or "0"),
        "Horizon Legend",
    ),
    (
        600000,
        int(os.getenv("ROLE_ALPHA_ROADMASTER") or "0"),
        "Alpha Roadmaster",
    ),
    (
        700000,
        int(os.getenv("ROLE_AURORA_COMMANDER") or "0"),
        "Aurora Commander",
    ),
    (
        800000,
        int(os.getenv("ROLE_GUARDIAN_HORIZON") or "0"),
        "Guardian of the Horizon",
    ),
    (
        900000,
        int(os.getenv("ROLE_BEYOND_HORIZON") or "0"),
        "Beyond the Horizon",
    ),
    (
        1000000,
        int(os.getenv("ROLE_AT_IMMORTAL") or "0"),
        "A&T Immortal",
    ),
]

PROGRESSION_BADGES = {
    0: "at-new-driver-0.png",
    5000: "road-runner-5000.png",
    10000: "distance-driver-10000.png",
    15000: "aurora-driver-15000.png",
    20000: "wolf-pack-driver-20000.png",
    25000: "viking-hauler-25000.png",
    30000: "elite-hauler-30000.png",
    35000: "at-veteran-35000.png",
    40000: "at-road-legend-40000.png",
    50000: "beyond-horizons-50000.png",
    75000: "horizon-wolf-75000.png",
    100000: "at-centurion-100000.png",
    150000: "viking-pathfinder-150000.png",
    200000: "road-guardian-200000.png",
    300000: "aurora-pathfinder-300000.png",
    400000: "viking-roadmaster-400000.png",
    500000: "horizon-legend-500000.png",
    600000: "alpha-roadmaster-600000.png",
    700000: "aurora-commander-700000.png",
    800000: "guardian-of-the-horizon-800000.png",
    900000: "beyond-the-horizon-900000.png",
    1000000: "at-immortal-1000000.png",
}

BADGE_DIRECTORY = Path(__file__).resolve().parent / "assets" / "badges"
PROFILE_TEMPLATE_PATH = (
    Path(__file__).resolve().parent
    / "assets"
    / "profile"
    / "driver-profile-template.png"
)
PROFILE_ICON_ATLAS_PATH = (
    Path(__file__).resolve().parent
    / "assets" / "profile" / "icons" / "at-profile-icons.png"
)
PROFILE_PRESTIGE_ATLAS_PATH = (
    Path(__file__).resolve().parent
    / "assets" / "profile" / "prestige" / "at-prestige-insignias.png"
)
PROFILE_FONT_DIRECTORY = Path(__file__).resolve().parent / "assets" / "profile" / "fonts"
PROFILE_FONT_REGULAR_PATH = PROFILE_FONT_DIRECTORY / "LiberationSans-Regular.ttf"
PROFILE_FONT_BOLD_PATH = PROFILE_FONT_DIRECTORY / "LiberationSans-Bold.ttf"


# --------------------------------------------------
# ROLE CATEGORY DIVIDERS
# --------------------------------------------------

# Discord has no native parent/child role relationship. These decorative
# divider roles are kept in sync by the bot: a member receives a divider while
# they hold any role in that category and loses it after the last match goes.
ROLE_CATEGORY_DIVIDERS = {
    "━━ 👑 LEADERSHIP & STAFF ━━": {
        "role_names": {
            "Owners", "Owner", "Admin", "Administrator", "Management",
            "Recruitment Manager", "Driver Dispatcher", "Server Moderators",
            "Server Moderator", "Moderator",
        },
    },
    "━━ 🏅 DRIVER RANKS & BADGES ━━": {
        "role_names": set(),
        "role_ids": {
            role_id for _, role_id, _ in (
                PROGRESSION_ROLES + ACHIEVEMENT_ROLES + HALL_OF_FAME_ROLES
            ) if role_id
        } | {
            role_id for role_id in (
                WEEKLY_CHAMPION_ROLE_ID, DRIVER_OF_THE_MONTH_ROLE_ID,
            ) if role_id
        },
    },
    "━━ 🤝 PARTNERS & COMMUNITY ━━": {
        "role_names": {
            "Alliance Partners", "Alliance Partner", "Community Partner",
            "Partners",
        },
    },
    "━━ 🎮 INTERESTS & ACCESS ━━": {
        "role_names": {"Other Games", "New Member", "F1", "Formula 1"},
    },
    "━━ 💜 BOOSTERS & EXTRAS ━━": {
        "role_names": {"Server Booster", "Booster"},
        "include_boosters": True,
    },
    "━━ 🤖 BOTS & INTEGRATIONS ━━": {
        "role_names": {"Bots", "Bot", "Integrations"},
        "include_bots": True,
    },
    "━━ 🔞 AGE ROLES ━━": {
        "role_names": {"Adult", "Adolescent", "Teenager", "Teen", "Child"},
    },
}


def normalise_role_name(value):
    """Return a stable comparison form for a Discord role name."""
    return " ".join(
        unicodedata.normalize("NFKC", str(value)).casefold().split()
    )


def member_matches_role_category(member, configuration):
    """Return whether a member currently belongs to a divider category."""
    member_roles = list(getattr(member, "roles", []))
    member_role_ids = {role.id for role in member_roles}
    member_role_names = {
        normalise_role_name(role.name) for role in member_roles
    }
    configured_names = {
        normalise_role_name(name)
        for name in configuration.get("role_names", set())
    }

    return bool(
        member_role_ids & configuration.get("role_ids", set())
        or member_role_names & configured_names
        or configuration.get("include_bots", False) and member.bot
        or configuration.get("include_boosters", False)
        and member.premium_since is not None
    )


async def sync_member_role_category_dividers(member):
    """Synchronise all decorative category roles for one guild member."""
    if member.guild.id != GUILD_ID:
        return {"added": 0, "removed": 0, "missing": []}

    if welcome_access_system.is_restricted(member):
        return {"added": 0, "removed": 0, "missing": [], "skipped": 1}
    bot_member = member.guild.me
    if (bot_member is None or not bot_member.guild_permissions.manage_roles
            or member.id == member.guild.owner_id
            or member.top_role >= bot_member.top_role):
        print(f"ROLE DIVIDER SKIPPED: {member.id}: Discord role hierarchy/Manage Roles; "
              "staff must manage this member's decorative dividers manually.")
        return {"added": 0, "removed": 0, "missing": [], "skipped": 1}

    roles_by_name = {
        normalise_role_name(role.name): role for role in member.guild.roles
    }
    add_roles = []
    remove_roles = []
    missing = []

    for divider_name, configuration in ROLE_CATEGORY_DIVIDERS.items():
        divider = roles_by_name.get(normalise_role_name(divider_name))
        if divider is None:
            missing.append(divider_name)
            continue

        should_have = member_matches_role_category(member, configuration)
        has_divider = divider in member.roles
        if should_have and not has_divider:
            add_roles.append(divider)
        elif not should_have and has_divider:
            remove_roles.append(divider)

    if remove_roles:
        await member.remove_roles(
            *remove_roles, reason="A&T role category divider sync"
        )
    if add_roles:
        await member.add_roles(
            *add_roles, reason="A&T role category divider sync"
        )

    return {
        "added": len(add_roles),
        "removed": len(remove_roles),
        "missing": missing,
    }


async def sync_all_role_category_dividers(guild):
    """Repair divider roles for every cached member at bot startup."""
    added = 0
    removed = 0
    missing = set()
    failures = 0
    skipped = 0

    for member in guild.members:
        try:
            result = await sync_member_role_category_dividers(member)
            added += result["added"]
            removed += result["removed"]
            missing.update(result["missing"])
            skipped += result.get("skipped", 0)
        except (discord.Forbidden, discord.HTTPException) as error:
            failures += 1
            print(f"ROLE DIVIDER SYNC ERROR: {member.id}: {error}")

    print(
        "Role category divider sync complete: "
        f"{added} added, {removed} removed, {skipped} skipped (permissions), {failures} failed."
    )
    if missing:
        print(
            "ROLE DIVIDER WARNING: Missing divider role(s): "
            + ", ".join(sorted(missing))
        )


# --------------------------------------------------
# TEMPORARY FALLBACK DRIVER MAPPING
# --------------------------------------------------

# Explicit owner-confirmed historical display-name alias. This reuses the
# established link; it does not create a new identity or change verification.
TRUCKSBOOK_NAME_ALIASES = {"mystic3399": "Mystical Custom"}

MILEAGE_AUDIT_CHANNEL_IDS = {
    1549420615868481656: "job-tracker",
    1541473875773362276: "ets2-logbook",
    1541473916147605534: "ats-logbook",
    1541473951899852800: "trucky-tracker",
}

# Re-import ordinary Real jobs only within the observed name-link incident
# window, after the deployed Oct 17 release. Older missing jobs may be in an
# imported baseline and remain excluded. Every source job still needs a link.
MILEAGE_LINK_RECOVERY_SINCE = datetime(2026, 10, 17, 15, 3, 35, tzinfo=timezone.utc)

# Verified against the complete 2026-10-19 reconciliation: no imported balance,
# official Real source, absent processed job, 772-mile shortfall for this driver.
VERIFIED_HISTORICAL_REAL_REPAIRS = {
    "67800837": (146691735865655297, 583698, 772,
                 1541473875773362276, 1556301076901142614),
}


def verified_historical_real_repair(parsed, embed, message, user_id=None):
    expected = VERIFIED_HISTORICAL_REAL_REPAIRS.get(parsed["job_id"])
    if expected is None or not is_real_statistics(parsed["statistics"]):
        return False
    driver_id, provider_id, distance, channel_id, message_id = expected
    return (trucksbook_author_user_id(embed.to_dict()) == provider_id
            and parsed["accepted_distance"] == distance
            and message.channel.id == channel_id and message.id == message_id
            and (user_id is None or int(user_id) == driver_id))

DRIVER_MAPPINGS = {
    "Mystical Custom": int(
        os.getenv("DRIVER_MYSTICAL_CUSTOM")
    ),
}


# --------------------------------------------------
# POSTGRESQL DATABASE
# --------------------------------------------------

db_pool = None
public_http_runner = None
unified_schema_ready = False
staging_trucky_probe_ran = False


staging_registration_commands_synced = False


async def sync_staging_registration_commands():
    """Register application commands in the isolated guild, never globally."""
    global staging_registration_commands_synced
    import unified_registration_workflow_v2 as registration
    if (not registration.enabled() or os.getenv('AT_V2_ISOLATED_STAGING') != 'YES'
            or staging_registration_commands_synced):
        return
    if str(GUILD_ID) != os.getenv("STAGING_GUILD_ID"):
        raise ValueError("Staging slash-command guild mismatch")
    home = discord.Object(id=GUILD_ID)
    bot.tree.copy_global_to(guild=home)
    synced = await bot.tree.sync(guild=home)
    staging_registration_commands_synced = True
    print(f"STAGING REGISTRATION SLASH COMMANDS SYNCED count={len(synced)}", flush=True)


registration_embed_locks = {}


async def refresh_unified_registration(discord_user_id):
    """Update one durable verification embed; never call role/mileage writers."""
    import unified_registration_workflow_v2 as registration
    import onboarding_sequence
    if not registration.enabled() or db_pool is None:
        return
    lock = registration_embed_locks.setdefault(discord_user_id, asyncio.Lock())
    async with lock:
        view = await registration.state(db_pool, discord_user_id)
        controls_kwargs={}
        if "selected_sources" in view:
            import onboarding_controls
            controls_kwargs["controls"]=onboarding_controls.view_for
        session = view["session"]
        if not session or session["status"] == "cancelled":
            return
        channel = bot.get_channel(session["verification_channel_id"])
        if channel is None and session["status"] == "approved" and view["ready"]:
            # !confirm intentionally closes completed onboarding channels.
            # Later signed ownership upgrades must not recreate that channel.
            return
        if channel is None or getattr(getattr(channel, "guild", None), "id", None) != GUILD_ID:
            raise ValueError("Registration channel unavailable in configured guild")
        if not await recruitment_ticket_bridge.safe_room(db_pool,channel,discord_user_id,GUILD_ID,VERIFICATION_CATEGORY_ID,VERIFICATION_STAFF_ROLE_IDS):
            print("RECRUITMENT TICKET: privacy check blocked status delivery",flush=True);return
        haulmp_handle=None
        if view.get('haulmp_requested'):
            async with db_pool.acquire() as conn:
                claim=await provider_cards.haulmp_public_claim(conn,discord_user_id)
            if claim is not None:haulmp_handle=claim[1]
        embed=onboarding_flow.account_status_panel(view,haulmp_handle=haulmp_handle)
        message_id = session.get("verification_message_id")
        message = None
        if message_id:
            try:
                message = await channel.fetch_message(message_id)
            except discord.NotFound:
                pass
        if message is None:
            await onboarding_flow.advance(db_pool,channel,discord_user_id,view,**controls_kwargs)
            message = await onboarding_flow.send(channel,embed)
            async with db_pool.acquire() as conn:
                await conn.execute("UPDATE unified_registration_sessions SET verification_message_id=$2 WHERE discord_user_id=$1", discord_user_id, message.id)
        else:
            await message.edit(embed=embed, attachments=[], allowed_mentions=discord.AllowedMentions.none())
            await onboarding_flow.advance(db_pool,channel,discord_user_id,view,**controls_kwargs)


async def notify_steam_failure(discord_user_id,reason,event_key):
    import unified_registration_workflow_v2 as registration
    if db_pool is None or not registration.enabled():
        return
    view=await registration.state(db_pool,discord_user_id)
    session=view.get("session")
    if not session or session["status"]=="cancelled" or view["steam_status"]=="Verified":
        return
    channel=bot.get_channel(session["verification_channel_id"])
    if channel and channel.guild.id==GUILD_ID and await recruitment_ticket_bridge.safe_room(db_pool,channel,discord_user_id,GUILD_ID,VERIFICATION_CATEGORY_ID,VERIFICATION_STAFF_ROLE_IDS):
        await onboarding_flow.failure(db_pool,channel,discord_user_id,reason,event_key)


async def audit_registration_account(ctx, provider, outcome, account_id=None, display_name=None):
    """Use the existing private verification log; never log raw input or secrets."""
    if provider not in ('trucksbook', 'trucky', 'registration'):
        return
    allowed = {'attempt', 'linked', 'invalid_id', 'membership_unavailable',
               'account_conflict', 'link_rejected', 'provider_unavailable', 'confirmed'}
    if outcome not in allowed or ctx.guild is None or ctx.guild.id != GUILD_ID:
        return
    label = {'trucksbook':'TrucksBook', 'trucky':'Trucky', 'registration':'Driver registration'}[provider]
    details = (f"**Driver:** <@{ctx.author.id}>\n**Channel:** <#{ctx.channel.id}>\n"
               f"**Outcome:** {outcome}\n")
    if account_id and str(account_id).isascii() and str(account_id).isdecimal() and len(str(account_id)) <= 30:
        details += f"**Account ID:** `{int(account_id)}`\n"
    if display_name:
        details += '**Provider account:** ' + discord.utils.escape_markdown(str(display_name))[:150] + '\n'
    details += 'Linking is not independently verified ownership. No mileage or roles awarded.'
    try:
        await log_verification(ctx.guild, f'{label} — {outcome}', details)
    except Exception as error:
        # Notification failure must not misreport a committed account link as failed.
        print(f'REGISTRATION AUDIT DELIVERY FAILED: {type(error).__name__}', flush=True)


async def onboarding_selection_state(ctx):
    import unified_registration_workflow_v2 as registration
    if not onboarding_sequence.selection_enabled() or not registration.enabled() or db_pool is None or ctx.guild is None or ctx.guild.id!=GUILD_ID or ctx.author.bot:
        await ctx.reply("Provider selection is unavailable in this room.",mention_author=False);return None
    verification=await get_verification_by_channel(ctx.channel.id)
    if not verification or int(verification['discord_user_id'])!=ctx.author.id:
        await ctx.reply("Use this in your own private /register room.",mention_author=False);return None
    if not await accepted_application_onboarding.permitted(ctx):
        await ctx.reply(accepted_application_onboarding.guidance(),mention_author=False);return None
    current=await registration.state(db_pool,ctx.author.id)
    if current.get('steam_status')!='Verified' or not current.get('session') or current['session']['verification_channel_id']!=ctx.channel.id or current['session']['status']=='cancelled':
        await ctx.reply("Verify Steam in your own active registration room first using `!linksteam`.",mention_author=False);return None
    return current


async def choose_onboarding_sources(ctx,providers):
    current=await onboarding_selection_state(ctx)
    if current is None:return
    # Skip additional platforms retains already connected trackers as active
    # choices; it must not strand an otherwise linked driver at Step 5.
    if not providers:
        providers=[p for p in onboarding_sequence.ORDER if onboarding_sequence.linked(current,p)]
    if not await onboarding_sequence.select(db_pool,ctx.author.id,ctx.channel.id,providers,current):
        await ctx.reply("Could not save your platform choices. Use !providers to choose again.",mention_author=False);return
    ordered=[onboarding_controls.LABELS[p] for p in onboarding_sequence.ORDER if p in providers]
    await ctx.reply("Platforms selected: "+(", ".join(ordered) if ordered else "None")+". Existing account links and history are retained. Follow the numbered steps; reserve a number, then use !finishlinking. Staff can help if the account checks stall.",mention_author=False)
    await refresh_unified_registration(ctx.author.id)


async def skip_onboarding_provider_button(ctx,provider):
    current=await onboarding_selection_state(ctx)
    if current is None:return
    if not onboarding_sequence.provider_stage_allowed(current,provider):
        await ctx.reply("That step has already passed. Follow the latest numbered step.",mention_author=False);return
    if not await onboarding_sequence.skip(db_pool,ctx.author.id,ctx.channel.id,current):
        await ctx.reply("Could not skip this step. Follow the latest numbered step or retry !skip.",mention_author=False);return
    await ctx.reply(f"{onboarding_controls.LABELS[provider]} skipped. Moving to your next step.",mention_author=False)
    await refresh_unified_registration(ctx.author.id)


async def submit_onboarding_provider(ctx,provider,account_id):
    current=await onboarding_selection_state(ctx)
    if current is None:return
    if not onboarding_sequence.provider_stage_allowed(current,provider):
        await ctx.reply("That step is no longer current. Use !providers or follow the latest numbered step in this room.",mention_author=False);return
    if provider=='haulmp':
        await select_haulmp_onboarding.callback(ctx,account_id)
    else:
        await link_registration_provider(ctx,provider,account_id)


async def link_registration_provider(ctx, provider, account_id):
    """Reuse provider lookups; link existence is distinct from ownership proof."""
    import unified_registration_workflow_v2 as registration
    import accepted_application_onboarding
    if ctx.guild is None or ctx.guild.id != GUILD_ID or ctx.author.bot or db_pool is None:
        return
    verification = await get_verification_by_channel(ctx.channel.id)
    if not verification or int(verification["discord_user_id"]) != ctx.author.id:
        await ctx.reply("Use this command in your own private /register channel.", mention_author=False)
        return
    if not await accepted_application_onboarding.permitted(ctx):
        await ctx.reply(accepted_application_onboarding.guidance(),mention_author=False)
        return
    import onboarding_sequence
    if onboarding_sequence.selection_enabled():
        current=await registration.state(db_pool,ctx.author.id)
        if not onboarding_sequence.provider_stage_allowed(current,provider):
            await ctx.reply("Follow the current numbered step. Use !providers to choose or change your tracking platforms.",mention_author=False);return
    if not account_id:
        label="TrucksBook" if provider=="trucksbook" else "Trucky"
        command="!trucksbook" if provider=="trucksbook" else "!trucky"
        await ctx.reply(f"Enter your {label} numeric account ID after this command:\n```\n{command}\n```\nExample: `{command} 123456`.",mention_author=False);return
    if not account_id.isascii() or not account_id.isdecimal() or len(account_id) > 30 or int(account_id) <= 0:
        await audit_registration_account(ctx, provider, "invalid_id")
        await ctx.reply(embed=onboarding_flow.panel("⚠️ CHECK YOUR PROFILE NUMBER",
            "Use the **number** from your provider profile URL. Do not enter your username.\n\n"
            + ("Example only: **`!trucksbook 123456`**" if provider=="trucksbook" else "Example only: **`!trucky 209123`**")
            + "\nReplace the example number with your own profile ID.","error"),mention_author=False)
        return
    await audit_registration_account(ctx, provider, "attempt", account_id)
    try:
        if provider == "trucksbook":
            profile = await fetch_trucksbook_profile(int(account_id))
            if not profile.get("success") or not profile.get("belongs_to_at"):
                await audit_registration_account(ctx, provider, "membership_unavailable", account_id)
                await ctx.reply("TrucksBook could not confirm this account's A&T membership. No verified ownership was claimed. Try again later.", mention_author=False)
                return
            canonical_name = profile["trucksbook_name"]
        else:
            canonical_name = await trucky_membership_adapter.verify_member(account_id)
            if canonical_name is None:
                await audit_registration_account(ctx, provider, "membership_unavailable", account_id)
                await ctx.reply("Trucky could not confirm this account's active A&T membership.", mention_author=False)
                return
        await registration.link_supported_account(db_pool, ctx.author.id, provider, str(int(account_id)), canonical_name,
            **({'channel_id':ctx.channel.id} if onboarding_sequence.selection_enabled() else {}))
    except asyncpg.UniqueViolationError:
        await audit_registration_account(ctx, provider, "account_conflict", account_id)
        await ctx.reply('This provider account is already recorded for another driver. Contact management if the link is incorrect.', mention_author=False)
        return
    except ValueError as error:
        await audit_registration_account(ctx, provider, "link_rejected", account_id)
        await ctx.reply(embed=onboarding_flow.panel("⚠️ ACCOUNT NOT CONNECTED",str(error)+"\n\nCheck your account ID, then follow the latest numbered step in this room.","error"),mention_author=False)
        return
    except Exception as error:
        await audit_registration_account(ctx, provider, "provider_unavailable", account_id)
        print(f"REGISTRATION PROVIDER LINK FAILED: {type(error).__name__}", flush=True)
        await ctx.reply(embed=onboarding_flow.panel("⚠️ TRACKER NOT CONNECTED • Try again",
            "The provider could not be reached. Your saved accounts have not changed.\n\n"
            + ("Try **`!trucksbook YOUR_ID`** again shortly." if provider=="trucksbook" else "Try **`!trucky YOUR_ID`** again shortly."),"error"),mention_author=False)
        return
    await audit_registration_account(ctx, provider, "linked", account_id, canonical_name)
    label = "TrucksBook" if provider == "trucksbook" else "Trucky"
    verified=False
    try:
        import provider_cards as strict_provider_cards
        async with db_pool.acquire() as conn:
            evidence=await strict_provider_cards.accounts(conn,ctx.author.id)
            verified=evidence[provider]['status']=='Verified' and evidence[provider]['id']==str(int(account_id))
    except Exception as error:
        print(f"REGISTRATION STATUS READ FAILED: {type(error).__name__}",flush=True)
    confirmation = discord.Embed(
        title=f"✅ {label} connected (verified)" if verified else f"🔗 {label} linked — ownership pending",
        description=("Check the account details below, then follow the next numbered platform step in this room." if onboarding_sequence.enabled() else
                     "Check the account details below. Run **!confirm** to finish registration "
                     "and close this channel, or link your other tracking account first."),
        colour=discord.Colour.blue(),
    )
    confirmation.add_field(name="Account", value=discord.utils.escape_markdown(canonical_name), inline=False)
    confirmation.add_field(name="Account ID", value=str(int(account_id)), inline=True)
    confirmation.add_field(name="A&T membership", value="Found by provider lookup", inline=True)
    confirmation.add_field(name="Account status", value="Connected — verified ownership evidence is already recorded" if verified else "Linked — A&T membership found; ownership not independently verified yet", inline=False)
    confirmation.set_footer(text="Existing driver history retained. No mileage or roles awarded. If this is the wrong account, contact management before confirming.")
    await ctx.reply(embed=confirmation, mention_author=False, allowed_mentions=discord.AllowedMentions.none())
    await refresh_unified_registration(ctx.author.id)


async def start_public_integrations():
    """Start Railway's HTTP listener after database/schema readiness."""
    global public_http_runner
    port_value = os.getenv("PORT", "").strip()
    if not port_value or public_http_runner is not None:
        return
    try:
        port = int(port_value)
        if not 1 <= port <= 65535 or db_pool is None:
            raise ValueError("Invalid HTTP port or database not ready")
        async def on_trucky_linked(discord_user_id):
            # Identity linking may refresh registration, but automatic V2 roles
            # require a separate release acceptance and are not activated here.
            await refresh_unified_registration(discord_user_id)

        integration_app = trucky_staging_receiver_v2.create_integrations_app(
                db_pool, on_trucky_linked=on_trucky_linked,
                on_steam_verified=refresh_unified_registration,
                on_steam_failed=notify_steam_failure
            )
        integration_app.router.add_get("/api/driver-card", hub_card_response)
        integration_app.router.add_post("/api/driver-career-settings", hub_settings_response)
        runner = web.AppRunner(integration_app,access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", port)
        await site.start()
        public_http_runner = runner
        print(f"PUBLIC INTEGRATIONS HTTP LISTENER READY on port {port}")
    except Exception as error:
        print(f"PUBLIC INTEGRATIONS HTTP LISTENER ERROR: {type(error).__name__}: {error}")


async def setup_database():
    global db_pool

    if not DATABASE_URL:
        raise RuntimeError(
            "DATABASE_URL has not been configured."
        )

    print(
        "Connecting to A&T PostgreSQL database..."
    )

    pool = await asyncpg.create_pool(
        DATABASE_URL,
        min_size=1,
        max_size=5,
    )

    async with pool.acquire() as connection:

        # ------------------------------------------
        # DRIVER PROGRESSION
        # ------------------------------------------

        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS driver_progress (
                discord_user_id BIGINT PRIMARY KEY,
                trucksbook_name TEXT NOT NULL UNIQUE,
                real_miles BIGINT NOT NULL DEFAULT 0,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            """
        )

        # ------------------------------------------
        # PROCESSED TRUCKSBOOK JOBS
        # ------------------------------------------

        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS processed_jobs (
                job_id TEXT PRIMARY KEY,
                discord_user_id BIGINT NOT NULL,
                trucksbook_name TEXT NOT NULL,
                accepted_distance INTEGER NOT NULL,
                statistics TEXT NOT NULL,
                processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            """
        )

        # Staged corrections discovered by the read-only history audit.
        # Merely populating this table never changes driver mileage.
        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS mileage_repair_candidates (
                job_id TEXT PRIMARY KEY,
                discord_user_id BIGINT NOT NULL,
                trucksbook_name TEXT NOT NULL,
                recorded_distance INTEGER NOT NULL,
                actual_distance INTEGER NOT NULL,
                missing_distance INTEGER NOT NULL CHECK (missing_distance > 0),
                source_channel_id BIGINT NOT NULL,
                source_message_id BIGINT NOT NULL,
                audited_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                applied_at TIMESTAMPTZ,
                applied_by BIGINT
            );
            """
        )

        # Additive migration: keep existing repair candidates and driver totals.
        await connection.execute(MILEAGE_AUDIT_PREVIEW_SCHEMA)
        await connection.execute(
            """
            ALTER TABLE mileage_repair_candidates
                ADD COLUMN IF NOT EXISTS repair_kind TEXT NOT NULL
                    DEFAULT 'distance_correction',
                ADD COLUMN IF NOT EXISTS source_delivered_at TIMESTAMPTZ;
            ALTER TABLE mileage_repair_candidates
                ADD COLUMN IF NOT EXISTS source_webhook_id BIGINT,
                ADD COLUMN IF NOT EXISTS source_provider_account_id TEXT;
            """
        )

        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS repair_achievement_announcements (
                discord_user_id BIGINT NOT NULL,
                milestone_miles BIGINT NOT NULL,
                announced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (discord_user_id, milestone_miles)
            );
            """
        )

        # ------------------------------------------
        # ANNOUNCED PROGRESSION MILESTONES
        # ------------------------------------------

        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS announced_milestones (
                discord_user_id BIGINT NOT NULL,
                milestone_miles BIGINT NOT NULL,
                trucksbook_name TEXT NOT NULL,
                job_id TEXT NOT NULL,
                recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                announced_at TIMESTAMPTZ,
                PRIMARY KEY (
                    discord_user_id,
                    milestone_miles
                )
            );
            """
        )

        # ------------------------------------------
        # DISCORD / TRUCKSBOOK DRIVER LINKS
        # ------------------------------------------

        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS driver_links (
                trucksbook_name TEXT PRIMARY KEY,
                discord_user_id BIGINT NOT NULL UNIQUE,
                trucksbook_user_id BIGINT UNIQUE,
                linked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            """
        )

        # ------------------------------------------
        # DRIVER ONBOARDING / VERIFICATION
        # ------------------------------------------

        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS driver_verifications (
                discord_user_id BIGINT PRIMARY KEY,
                verification_channel_id BIGINT UNIQUE,
                trucksbook_name TEXT,
                trucksbook_user_id BIGINT,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                confirmed_at TIMESTAMPTZ,
                completed_at TIMESTAMPTZ
            );
            """
        )

        # ------------------------------------------
        # PERMANENT ACHIEVEMENTS / HALL OF FAME
        # ------------------------------------------

        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS permanent_achievements (
                discord_user_id BIGINT NOT NULL,
                achievement_miles BIGINT NOT NULL,
                trucksbook_name TEXT NOT NULL,
                earned_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (discord_user_id, achievement_miles)
            );

            CREATE SEQUENCE IF NOT EXISTS immortal_registry_number_seq
                AS BIGINT START WITH 1;

            CREATE TABLE IF NOT EXISTS hall_of_fame (
                discord_user_id BIGINT PRIMARY KEY,
                trucksbook_name TEXT NOT NULL,
                highest_tier TEXT NOT NULL
                    CHECK (highest_tier IN ('Veteran', 'Elite', 'Immortal')),
                highest_verified_real_miles BIGINT NOT NULL,
                veteran_since TIMESTAMPTZ NOT NULL,
                elite_since TIMESTAMPTZ,
                immortal_since TIMESTAMPTZ,
                immortal_number BIGINT UNIQUE,
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                last_seen_at TIMESTAMPTZ,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS bot_controlled_messages (
                purpose TEXT PRIMARY KEY,
                channel_id BIGINT NOT NULL,
                message_id BIGINT NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE INDEX IF NOT EXISTS idx_hall_of_fame_tier
                ON hall_of_fame(highest_tier, highest_verified_real_miles DESC);

            CREATE TABLE IF NOT EXISTS leaderboard_periods (
                period_type TEXT NOT NULL
                    CHECK (period_type IN ('weekly', 'monthly')),
                period_start DATE NOT NULL,
                period_end DATE NOT NULL,
                winner_discord_user_id BIGINT,
                winner_trucksbook_name TEXT,
                winner_real_miles BIGINT,
                rankings JSONB NOT NULL DEFAULT '[]'::jsonb,
                finalized_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (period_type, period_start),
                CHECK (period_end > period_start)
            );

            CREATE TABLE IF NOT EXISTS competition_wins (
                period_type TEXT NOT NULL
                    CHECK (period_type IN ('weekly', 'monthly')),
                period_start DATE NOT NULL,
                discord_user_id BIGINT NOT NULL,
                trucksbook_name TEXT NOT NULL,
                real_miles BIGINT NOT NULL CHECK (real_miles > 0),
                awarded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (period_type, period_start),
                FOREIGN KEY (period_type, period_start)
                    REFERENCES leaderboard_periods(period_type, period_start)
                    ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_processed_jobs_leaderboard
                ON processed_jobs(processed_at, discord_user_id)
                WHERE LOWER(statistics) = 'real';

            CREATE INDEX IF NOT EXISTS idx_competition_wins_driver
                ON competition_wins(discord_user_id, period_type);
            """
        )

        # ------------------------------------------
        # ONBOARDING INDEXES
        # ------------------------------------------

        await connection.execute(
            """
            CREATE INDEX IF NOT EXISTS
                idx_driver_verifications_status
            ON driver_verifications(status);
            """
        )

        await connection.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS
                idx_driver_verifications_trucksbook_user
            ON driver_verifications(trucksbook_user_id)
            WHERE trucksbook_user_id IS NOT NULL
              AND status IN (
                  'pending',
                  'confirmed'
              );
            """
        )

    async with pool.acquire() as connection:
        await connection.execute(tachograph.SCHEMA)
        await connection.execute(race_progression.SCHEMA)
        await connection.execute(race_announcements.SCHEMA)
        await connection.execute(steam_profile_names.SCHEMA)
        await connection.execute(onboarding_flow.SCHEMA)
        await connection.execute(recruitment_ticket_bridge.SCHEMA)
        await connection.execute(onboarding_sequence.SCHEMA)
        await connection.execute(provider_cards.SCHEMA)
        await connection.execute(haulmp_link_review.SCHEMA)
        await connection.execute(account_unlink.SCHEMA)
    db_pool = pool

    print("POSTGRESQL CONNECTED")
    print("Database tables ready.")
    print("Driver onboarding tables ready.")
    print("Permanent achievements and Hall of Fame tables ready.")
    print("Automated driver leaderboard tables ready.")
    print("Tachograph preferences and separate Race career tables ready.", flush=True)
    print("STAGED ONBOARDING AND MANAGEMENT UNLINK SCHEMA READY",flush=True)


# --------------------------------------------------
# DISCORD INTENTS
# --------------------------------------------------

intents = discord.Intents.default()
intents.members = True
intents.message_content = True

async def handle_onboarding_getnumber(message,number_source):
    import unified_registration_workflow_v2 as registration
    if (not onboarding_sequence.enabled() or not registration.enabled() or db_pool is None
        or message.author.bot or message.guild.id!=GUILD_ID or message.content.strip().casefold().split()[0:1]!=['$getnumber']):return False
    verification=await get_verification_by_channel(message.channel.id)
    if not verification:return False
    if int(verification["discord_user_id"])!=message.author.id or message.content.strip().casefold()!='$getnumber':
        await message.reply("Use exactly $getnumber in your own private room.",mention_author=False);return True
    member=await message.guild.fetch_member(message.author.id)
    if not await accepted_application_onboarding.accepted_member_or_bridge(member):
        await message.reply(accepted_application_onboarding.guidance(),mention_author=False);return True
    view=await registration.state(db_pool,member.id)
    if not onboarding_sequence.can_request_number(view):
        await message.reply("Verify Steam, complete every selected platform choice and connect at least one tracking account first.",mention_author=False);return True
    try:
        existing=number_source.get_number(message.guild.id,member.id)
        if member.id==message.guild.owner_id and existing is None:
            await message.reply("Owner protected. Use the private onboarding preview.",mention_author=False);return True
        number=existing if existing is not None else number_source.assign_number(message.guild.id,member.id)
        if not onboarding_sequence.assigned_number(number) or number_source.get_owner(message.guild.id,number)!=member.id:
            await message.reply("No number could be reserved. Accounts and roles unchanged.",mention_author=False);return True
    except Exception:
        await message.reply("Driver number service unavailable. Accounts and roles unchanged.",mention_author=False);return True
    # Use the existing allocator's nickname formatter. Reapplying is
    # idempotent; the stored number—not a nickname claim—is authoritative.
    # Never change the guild owner's nickname through onboarding.
    renamed=False
    if member.id!=message.guild.owner_id:
        try:
            renamed=await number_source.apply_nickname(member,number)
        except Exception as error:
            print(f"ONBOARDING NICKNAME UPDATE FAILED: {type(error).__name__}",flush=True)
    nickname_status=("Nickname updated." if renamed else "Number retained; owner nickname unchanged." if member.id==message.guild.owner_id
                     else "Nickname could not be updated. Ask Management to check the bot's Manage Nicknames permission and role order; retry $getnumber to reapply.")
    next_action="Use !finishlinking when ready. If the account checks stall, authorised staff can help. Mileage verification is separate."
    await message.reply(f"Driver number {number:03d} reserved. {nickname_status} No role granted. {next_action}",mention_author=False)
    await refresh_unified_registration(member.id);return True


class ATCommandBot(commands.Bot):
    async def setup_hook(self):
        self.add_dynamic_items(TachographFlip, CareerButton, ProviderCardSelect, ProviderCardHistory,
                               onboarding_controls.ProviderSelect,onboarding_controls.ProviderEntry,onboarding_controls.ProviderNone,onboarding_controls.ProviderSkip)
        onboarding_controls.configure(select_sources=choose_onboarding_sources,submit_provider=submit_onboarding_provider,skip_provider=skip_onboarding_provider_button,
                                     guild_id=GUILD_ID)
        await website_company_bridge.onboarding_startup_probe()
        self.add_view(staff_copyembed.CopyTextView(GUILD_ID))
        try:
            from driver_number_integration import install
            await install(self, GUILD_ID, onboarding_handler=handle_onboarding_getnumber)
        except Exception:
            import traceback
            print("DRIVER NUMBER INTEGRATION FAILED", flush=True)
            traceback.print_exc()
        try:
            await welcome_access_system.install(self, GUILD_ID)
        except Exception:
            import traceback
            print("WELCOME ACCESS INTEGRATION FAILED", flush=True)
            traceback.print_exc()
        try:
            from member_leave_logger import install as install_leave_logger
            await install_leave_logger(self, GUILD_ID)
        except Exception:
            import traceback
            print("MEMBER LEAVE LOGGER INTEGRATION FAILED", flush=True)
            traceback.print_exc()

    async def close(self):
        global public_http_runner
        if public_http_runner is not None:
            await public_http_runner.cleanup()
            public_http_runner = None
        await super().close()


bot = ATCommandBot(
    command_prefix="!",
    intents=intents,
)

import driver_number_roles

import staff_copyembed
staff_copyembed.register(bot, GUILD_ID, VERIFICATION_STAFF_ROLE_IDS | {
    int(value.strip()) for value in os.getenv('COPYEMBED_STAFF_ROLE_IDS','').split(',') if value.strip().isdigit()
})


@bot.check
async def restrict_commands_to_configured_guild(ctx):
    return ctx.guild is not None and ctx.guild.id == GUILD_ID


# --------------------------------------------------
# BASIC HELPERS
# --------------------------------------------------

def is_real_statistics(statistics):
    """Accept only verified Real classifications, optionally tagged WoTr.

    TrucksBook event deliveries use 'Real, WoTr'. Never infer validity from
    a route, cargo name or the WoTr tag alone.
    """
    if not isinstance(statistics, str):
        return False
    labels = [label.strip().casefold() for label in statistics.split(",")]
    return sorted(labels) in (["real"], ["real", "wotr"])


def extract_integer(value):
    """Parse a non-negative integer with common thousands separators.

    TrucksBook has emitted distances as ``3813``, ``3,813`` and
    ``3 813`` (including non-breaking spaces).  The previous expression
    stopped at whitespace, turning ``3 813`` into ``3``.
    """
    if not value:
        return None

    match = re.search(
        r"\d+(?:(?:\s+|,\s*)\d+)*",
        str(value),
    )

    if not match:
        return None

    try:
        return int(
            re.sub(r"[\s,]", "", match.group(0))
        )
    except ValueError:
        return None


def get_progression_role(real_miles):
    target = PROGRESSION_ROLES[0]

    for progression_role in PROGRESSION_ROLES:
        required_miles = progression_role[0]

        if real_miles >= required_miles:
            target = progression_role
        else:
            break

    return target


def get_next_progression_role(real_miles):
    """Return the next configured rank, or None at maximum rank."""
    for progression_role in PROGRESSION_ROLES:
        if real_miles < progression_role[0]:
            return progression_role

    return None


def build_progress_bar(real_miles, target_miles, width=20):
    """Build a fixed-width bar showing absolute progress to a target."""
    if target_miles <= 0:
        percentage = 100.0
    else:
        percentage = min(
            max(real_miles / target_miles * 100, 0.0),
            100.0,
        )

    filled = round(width * percentage / 100)
    bar = (
        "█" * filled
        + "░" * (width - filled)
    )

    return bar, percentage


# --------------------------------------------------
# DRIVER DATABASE HELPERS
# --------------------------------------------------

def normalise_trucksbook_name(trucksbook_name):
    """Return the stable name used to match profiles and webhooks."""
    name = " ".join((trucksbook_name or "").split())

    # Public profiles may add the VTC prefix while job webhooks omit it.
    return re.sub(
        r"^a\s*&\s*t(?:\s+|$)",
        "",
        name,
        count=1,
        flags=re.IGNORECASE,
    ).strip()


def trucksbook_author_user_id(data):
    """Read the stable provider ID from an exact TrucksBook author profile URL."""
    url = ((data.get("author") or {}).get("url") or "").strip()
    match = re.fullmatch(
        r"https?://(?:www\.)?trucksbook\.eu/(?:user|profile)/([1-9]\d*)(?:[/?#].*)?",
        url, re.IGNORECASE,
    )
    if not match:
        return None
    value = int(match.group(1))
    return value if value <= 9223372036854775807 else None


async def find_driver_link(
    trucksbook_name,
    trucksbook_user_id=None,
):
    if db_pool is None:
        return None

    if trucksbook_user_id is not None:
        async with db_pool.acquire() as connection:
            user_id = await connection.fetchval(
                "SELECT discord_user_id FROM driver_links "
                "WHERE trucksbook_user_id = $1;",
                trucksbook_user_id,
            )
            if user_id is None:
                from mileage_audit_confirmation_v2 import verified_trucksbook_driver
                user_id = await verified_trucksbook_driver(connection, trucksbook_user_id)
        if user_id is not None:
            return int(user_id)

    normalised_name = normalise_trucksbook_name(trucksbook_name)
    normalised_name = TRUCKSBOOK_NAME_ALIASES.get(
        normalised_name.casefold(), normalised_name
    )
    if not normalised_name:
        return None
    async with db_pool.acquire() as connection:
        rows = await connection.fetch(
            """
            SELECT discord_user_id, trucksbook_user_id
            FROM driver_links
            WHERE LOWER(REGEXP_REPLACE(BTRIM(trucksbook_name),
                  '^a\\s*&\\s*t(\\s+|$)', '', 'i')) = LOWER($1);
            """,
            normalised_name,
        )
    # Retain exact-name compatibility for older verified links without IDs.
    # Never let an unknown profile ID override a different saved numeric ID.
    if len(rows) == 1:
        row = rows[0]
        saved_id = row["trucksbook_user_id"]
        if trucksbook_user_id is None or saved_id is None or int(saved_id) == trucksbook_user_id:
            return int(row["discord_user_id"])
        return None
    if rows or trucksbook_user_id is not None:
        return None
    for mapped_name, mapped_user_id in DRIVER_MAPPINGS.items():
        if normalise_trucksbook_name(mapped_name).casefold() == normalised_name.casefold():
            async with db_pool.acquire() as connection:
                detached=await connection.fetchval("SELECT EXISTS(SELECT 1 FROM driver_account_unlink_audit WHERE discord_user_id=$1 AND 'trucksbook'=ANY(providers))",mapped_user_id)
            return None if detached else mapped_user_id
    return None


async def record_real_job(
    job_id,
    trucksbook_name,
    discord_user_id,
    accepted_distance,
    *,
    historical_backfill_source=None,
    historical_provider_account_id=None,
):
    if (os.getenv('AT_V2_ISOLATED_STAGING') == 'YES'
            or os.getenv('AT_V2_PRODUCTION_MILEAGE_ENABLED') == 'YES'):
        # Never let the old writer coexist with the activated V2 ledger.
        # Webhook observation is retained before this point in on_message.
        return {'status':'held_v2_cutover','real_miles':None,'crossed_milestones':[]}

    if db_pool is None:
        print(
            "DATABASE ERROR: Pool is not ready."
        )
        return None

    async with db_pool.acquire() as connection:
        async with connection.transaction():
            # Shared lock with accepted-link Trucky allocation. This also
            # protects retries after disabling that worker or a restart.
            await connection.execute('SELECT pg_advisory_xact_lock($1)', discord_user_id)
            if historical_provider_account_id is not None:
                import mileage_audit_confirmation_v2 as account_review
                if not await account_review.audit_account_matches(
                        connection, dict(discord_user_id=discord_user_id,
                            source_provider_account_id=historical_provider_account_id)):
                    return {'status':'source_account_disagrees','real_miles':None,
                            'crossed_milestones':[]}
            if historical_backfill_source is not None:
                # Recheck authoritative account + fully explained legacy totals
                # INSIDE the writer transaction, after acquiring the same
                # per-driver lock used by live and Trucky jobs.
                import mileage_audit_confirmation_v2 as review
                from automatic_mileage_source_recovery_v2 import (
                    safely_restore_accounted_trucksbook_history)
                if (not historical_provider_account_id
                        or not await review.audit_account_matches(
                            connection,dict(discord_user_id=discord_user_id,
                              source_provider_account_id=historical_provider_account_id))
                        or not await account_unlink.has_valid_tracking_link(
                            connection,discord_user_id)
                        or not await safely_restore_accounted_trucksbook_history(
                            connection,discord_user_id,
                            historical_backfill_source,accepted_distance)):
                    return {'status':'historical_baseline_still_unexplained',
                            'real_miles':None,'crossed_milestones':[]}
            ledger_exists = await connection.fetchval(
                "SELECT to_regclass('unified_v2_production_credit_ledger') IS NOT NULL")
            credit_distance = accepted_distance
            # Never automatically count a TrucksBook Real job alongside an
            # already-credited Trucky Race delivery in the same time window.
            # Historical Jobs without independently dated source proof stay held.
            if ledger_exists and await connection.fetchval("""SELECT EXISTS(
                SELECT 1 FROM unified_v2_production_credit_ledger
                WHERE discord_user_id=$1 AND provider='trucky' AND mileage_type='race')
                """,discord_user_id):
                from automatic_mileage_source_recovery_v2 import valid_temporal_trucksbook_observation
                source_rows = await connection.fetch("""
                    SELECT evidence FROM pending_provider_job_history_v2
                    WHERE provider='trucksbook' AND provider_job_id=$1
                      AND source_kind='verified_webhook_source'
                """, job_id)
                if not source_rows:
                    return {'status':'pending_race_cross_provider_evidence',
                            'real_miles':None,'crossed_milestones':[]}
                for source_row in source_rows:
                    evidence = source_row['evidence']
                    if isinstance(evidence,str):
                        evidence=json.loads(evidence)
                    observed_at = valid_temporal_trucksbook_observation(evidence,accepted_distance)
                    if observed_at is None or await connection.fetchval("""
                        SELECT EXISTS(SELECT 1 FROM unified_v2_production_credit_ledger
                            WHERE discord_user_id=$1 AND provider='trucky' AND mileage_type='race'
                              AND (delivered_at IS NULL OR delivered_at
                                    BETWEEN $2::timestamptz - INTERVAL '120 minutes'
                                        AND $2::timestamptz + INTERVAL '120 minutes'))
                    """,discord_user_id,observed_at):
                        return {'status':'pending_race_cross_provider_review',
                                'real_miles':None,'crossed_milestones':[]}
            automatic = os.getenv('AT_V2_AUTOMATIC_LINKED_RECONCILIATION') == 'YES'
            has_trucky_credit = ledger_exists and await connection.fetchval("""SELECT EXISTS(
                SELECT 1 FROM unified_v2_production_credit_ledger
                WHERE discord_user_id=$1 AND provider='trucky' AND mileage_type='real')""",
                discord_user_id)
            if has_trucky_credit:
                if not automatic:
                    return {'status':'pending_cross_provider_reconciliation',
                            'real_miles':None,'crossed_milestones':[]}
                if await connection.fetchval(
                        "SELECT EXISTS(SELECT 1 FROM processed_jobs WHERE job_id=$1)", job_id):
                    return {'status':'duplicate','real_miles':None,'crossed_milestones':[]}
                from automatic_linked_mileage_v2 import reconcile_trucksbook, SCHEMA as AUTOMATIC_SCHEMA
                await connection.execute(AUTOMATIC_SCHEMA)
                credit_distance, hold = await reconcile_trucksbook(
                    connection, job_id, discord_user_id, accepted_distance)
                if hold:
                    return {'status':hold,'real_miles':None,'crossed_milestones':[]}
                credit_distance = int(credit_distance)

            previous_real_miles = await connection.fetchval(
                """
                SELECT real_miles
                FROM driver_progress
                WHERE discord_user_id = $1
                FOR UPDATE;
                """,
                discord_user_id,
            )

            previous_real_miles = int(
                previous_real_miles or 0
            )

            inserted_job_id = (
                await connection.fetchval(
                    """
                    INSERT INTO processed_jobs (
                        job_id,
                        discord_user_id,
                        trucksbook_name,
                        accepted_distance,
                        statistics
                    )
                    VALUES (
                        $1,
                        $2,
                        $3,
                        $4,
                        'Real'
                    )
                    ON CONFLICT (job_id)
                    DO NOTHING
                    RETURNING job_id;
                    """,
                    job_id,
                    discord_user_id,
                    trucksbook_name,
                    accepted_distance,
                )
            )

            if inserted_job_id is None:
                return {
                    "status": "duplicate",
                    "real_miles": None,
                    "crossed_milestones": [],
                }

            await connection.execute(
                """
                INSERT INTO driver_progress (
                    discord_user_id,
                    trucksbook_name,
                    real_miles,
                    updated_at
                )
                VALUES (
                    $1,
                    $2,
                    $3,
                    NOW()
                )
                ON CONFLICT (discord_user_id)
                DO UPDATE SET
                    trucksbook_name =
                        EXCLUDED.trucksbook_name,
                    real_miles =
                        driver_progress.real_miles
                        + EXCLUDED.real_miles,
                    updated_at =
                        NOW();
                """,
                discord_user_id,
                trucksbook_name,
                credit_distance,
            )
            if automatic and ledger_exists:
                await connection.execute("""
                    UPDATE processed_jobs SET processed_at=COALESCE((
                        SELECT MIN((h.evidence->>'source_message_at')::timestamptz)
                        FROM pending_provider_job_history_v2 h
                        WHERE h.provider='trucksbook' AND h.provider_job_id=$1
                          AND h.source_kind='verified_webhook_source'
                          AND h.evidence ? 'source_message_at'),processed_at)
                    WHERE job_id=$1
                    """, job_id)
                await connection.execute("""
                    UPDATE unified_v2_production_mileage_baselines b
                    SET trucksbook_real_miles=p.real_miles-FLOOR(COALESCE((
                        SELECT SUM(c.miles) FROM unified_v2_production_credit_ledger c
                        WHERE c.discord_user_id=b.discord_user_id AND c.provider='trucky'
                          AND c.mileage_type='real'),0))::bigint
                    FROM driver_progress p
                    WHERE b.discord_user_id=$1 AND p.discord_user_id=b.discord_user_id
                    """, discord_user_id)

            real_miles = (
                await connection.fetchval(
                    """
                    SELECT real_miles
                    FROM driver_progress
                    WHERE discord_user_id = $1;
                    """,
                    discord_user_id,
                )
            )

            real_miles = int(real_miles)

            crossed_milestones = []

            for (
                milestone_miles,
                _,
                milestone_rank,
            ) in PROGRESSION_ROLES:
                if milestone_miles <= 0:
                    continue

                if not (
                    previous_real_miles
                    < milestone_miles
                    <= real_miles
                ):
                    continue

                inserted_milestone = await connection.fetchval(
                    """
                    INSERT INTO announced_milestones (
                        discord_user_id,
                        milestone_miles,
                        trucksbook_name,
                        job_id
                    )
                    VALUES ($1, $2, $3, $4)
                    ON CONFLICT (
                        discord_user_id,
                        milestone_miles
                    )
                    DO NOTHING
                    RETURNING milestone_miles;
                    """,
                    discord_user_id,
                    milestone_miles,
                    trucksbook_name,
                    job_id,
                )

                if inserted_milestone is not None:
                    crossed_milestones.append(
                        {
                            "miles": int(inserted_milestone),
                            "rank": milestone_rank,
                        }
                    )

            return {
                "status": "added",
                "real_miles": real_miles,
                "previous_real_miles": previous_real_miles,
                "crossed_milestones": crossed_milestones,
            }


async def mark_milestone_announced(
    discord_user_id,
    milestone_miles,
):
    if db_pool is None:
        return False

    async with db_pool.acquire() as connection:
        result = await connection.execute(
            """
            UPDATE announced_milestones
            SET announced_at = NOW()
            WHERE discord_user_id = $1
              AND milestone_miles = $2
              AND announced_at IS NULL;
            """,
            discord_user_id,
            milestone_miles,
        )

    return result != "UPDATE 0"


def build_progression_milestone_embed(member, discord_user_id, milestone, real_miles):
    driver = member.mention if member else f"<@{discord_user_id}>"
    next_role = get_next_progression_role(real_miles)
    lines = [
        f"Congratulations, {driver}! **{milestone['rank']}** earned at **{milestone['miles']:,} Real Miles**.",
    ]
    if next_role:
        next_miles, _, next_rank = next_role
        lines.append(f"**{next_miles - real_miles:,} mi** to **{next_rank}**.")
    else:
        lines.append("Highest rank reached.")
    return discord.Embed(description="\n".join(lines), colour=discord.Colour.from_rgb(31, 78, 121))


async def announce_progression_milestone(
    guild,
    member,
    discord_user_id,
    trucksbook_name,
    milestone,
    real_miles,
):
    """Send one newly recorded milestone without affecting saved mileage."""
    milestone_miles = milestone["miles"]
    milestone_rank = milestone["rank"]

    if MILESTONE_ANNOUNCEMENT_CHANNEL_ID is None:
        print(
            "MILESTONE ANNOUNCEMENT SKIPPED: "
            "MILESTONE_ANNOUNCEMENT_CHANNEL_ID is unset or invalid. "
            f"Recorded {milestone_miles:,} miles for {trucksbook_name}."
        )
        return False

    channel = bot.get_channel(
        MILESTONE_ANNOUNCEMENT_CHANNEL_ID
    )

    if channel is None:
        try:
            channel = await bot.fetch_channel(
                MILESTONE_ANNOUNCEMENT_CHANNEL_ID
            )
        except (
            discord.NotFound,
            discord.Forbidden,
            discord.HTTPException,
        ) as error:
            print(
                "MILESTONE ANNOUNCEMENT SKIPPED: Could not access "
                f"channel {MILESTONE_ANNOUNCEMENT_CHANNEL_ID}: {error}"
            )
            return False

    if guild is not None and getattr(channel, "guild", None) != guild:
        print(
            "MILESTONE ANNOUNCEMENT SKIPPED: Configured channel is "
            "not in the A&T Transport LTD server."
        )
        return False

    caption = build_progression_milestone_embed(member, discord_user_id, milestone, real_miles)
    try:
        await send_achievement_post(
            channel, caption, "rank-milestone.png",
            member.display_name if member else trucksbook_name, milestone_rank, milestone_miles,
        )
    except (discord.Forbidden, discord.HTTPException) as error:
        print(
            "MILESTONE ANNOUNCEMENT ERROR: Mileage remains saved; "
            f"Discord send failed for {trucksbook_name} at "
            f"{milestone_miles:,} miles: {error}"
        )
        return False

    try:
        await mark_milestone_announced(
            discord_user_id,
            milestone_miles,
        )
    except Exception as error:
        print(
            "MILESTONE DATABASE WARNING: Announcement was sent, but "
            f"announced_at could not be updated: {error}"
        )

    print(
        "MILESTONE ANNOUNCED: "
        f"{trucksbook_name} reached {milestone_miles:,} Real miles "
        f"and earned {milestone_rank}."
    )
    return True


# --------------------------------------------------
# PERMANENT ACHIEVEMENTS / HALL OF FAME
# --------------------------------------------------

def get_hall_of_fame_tier(real_miles):
    """Return the highest earned Hall of Fame tier, or None."""
    earned = [item for item in HALL_OF_FAME_ROLES if real_miles >= item[0]]
    return earned[-1] if earned else None


async def get_discord_channel(channel_id):
    if channel_id is None:
        return None
    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            return None
    return channel if hasattr(channel, "send") else None


async def reconcile_permanent_records(
    discord_user_id,
    trucksbook_name,
    real_miles,
    is_active,
    *, company_mods_eligible=None,
):
    """Persist every earned achievement and the driver's permanent HOF record."""
    new_achievements = []
    hall_changed = False

    async with db_pool.acquire() as connection:
        async with connection.transaction():
            for threshold, _, achievement_name in ACHIEVEMENT_ROLES:
                eligible = real_miles >= threshold
                if threshold == 40000 and company_mods_eligible is not None:
                    eligible = company_mods_eligible
                if not eligible:
                    continue
                inserted = await connection.fetchval(
                    """
                    INSERT INTO permanent_achievements (
                        discord_user_id, achievement_miles, trucksbook_name
                    ) VALUES ($1, $2, $3)
                    ON CONFLICT (discord_user_id, achievement_miles)
                    DO UPDATE SET trucksbook_name = EXCLUDED.trucksbook_name
                    RETURNING (xmax = 0);
                    """,
                    discord_user_id,
                    threshold,
                    trucksbook_name,
                )
                if inserted:
                    new_achievements.append(
                        {"miles": threshold, "name": achievement_name}
                    )

            tier = get_hall_of_fame_tier(real_miles)
            if tier is not None:
                _, _, tier_name = tier
                existing = await connection.fetchrow(
                    """
                    SELECT highest_tier, immortal_number
                    FROM hall_of_fame
                    WHERE discord_user_id = $1
                    FOR UPDATE;
                    """,
                    discord_user_id,
                )
                previous_tier = existing["highest_tier"] if existing else None
                immortal_number = existing["immortal_number"] if existing else None
                if tier_name == "Immortal" and immortal_number is None:
                    immortal_number = await connection.fetchval(
                        "SELECT nextval('immortal_registry_number_seq');"
                    )

                veteran_since = await connection.fetchval(
                    """
                    SELECT earned_at FROM permanent_achievements
                    WHERE discord_user_id = $1 AND achievement_miles = 250000;
                    """,
                    discord_user_id,
                )
                elite_since = await connection.fetchval(
                    """
                    SELECT earned_at FROM permanent_achievements
                    WHERE discord_user_id = $1 AND achievement_miles = 500000;
                    """,
                    discord_user_id,
                )
                immortal_since = await connection.fetchval(
                    """
                    SELECT earned_at FROM permanent_achievements
                    WHERE discord_user_id = $1 AND achievement_miles = 1000000;
                    """,
                    discord_user_id,
                )

                await connection.execute(
                    """
                    INSERT INTO hall_of_fame (
                        discord_user_id, trucksbook_name, highest_tier,
                        highest_verified_real_miles, veteran_since, elite_since,
                        immortal_since, immortal_number, is_active, last_seen_at
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9,
                              CASE WHEN $9 THEN NOW() ELSE NULL END)
                    ON CONFLICT (discord_user_id) DO UPDATE SET
                        trucksbook_name = EXCLUDED.trucksbook_name,
                        highest_tier = EXCLUDED.highest_tier,
                        highest_verified_real_miles = GREATEST(
                            hall_of_fame.highest_verified_real_miles,
                            EXCLUDED.highest_verified_real_miles
                        ),
                        veteran_since = LEAST(
                            hall_of_fame.veteran_since, EXCLUDED.veteran_since
                        ),
                        elite_since = COALESCE(
                            hall_of_fame.elite_since, EXCLUDED.elite_since
                        ),
                        immortal_since = COALESCE(
                            hall_of_fame.immortal_since, EXCLUDED.immortal_since
                        ),
                        immortal_number = COALESCE(
                            hall_of_fame.immortal_number, EXCLUDED.immortal_number
                        ),
                        is_active = EXCLUDED.is_active,
                        last_seen_at = CASE WHEN EXCLUDED.is_active THEN NOW()
                                            ELSE hall_of_fame.last_seen_at END,
                        updated_at = NOW();
                    """,
                    discord_user_id,
                    trucksbook_name,
                    tier_name,
                    real_miles,
                    veteran_since,
                    elite_since,
                    immortal_since,
                    immortal_number,
                    is_active,
                )
                hall_changed = previous_tier != tier_name

    return {
        "new_achievements": new_achievements,
        "hall_changed": hall_changed,
        "hall_tier": get_hall_of_fame_tier(real_miles),
    }


async def sync_member_permanent_roles(guild, discord_user_id, real_miles, *, company_mods_eligible=None):
    """Add cumulative achievement roles and enforce one highest HOF role."""
    member = guild.get_member(discord_user_id)
    if member is None:
        return {"status": "member_missing"}
    if welcome_access_system.is_restricted(member):
        return {"status": "server_verification_pending"}
    if db_pool is None:
        return {"status": "database_unavailable"}
    async with db_pool.acquire() as connection:
        if not await account_unlink.has_valid_tracking_link(connection, discord_user_id):
            # Retain earned achievement roles but never re-award them after unlink.
            return {"status": "unlinked"}

    add_roles = []
    for threshold, role_id, _ in ACHIEVEMENT_ROLES:
        eligible = (real_miles >= threshold)
        if threshold == 40000 and company_mods_eligible is not None:
            eligible = company_mods_eligible
        if role_id and eligible:
            role = guild.get_role(role_id)
            if role and role not in member.roles:
                add_roles.append(role)

    hall_tier = get_hall_of_fame_tier(real_miles)
    target_hall_role_id = hall_tier[1] if hall_tier else None
    configured_hall_ids = {
        role_id for _, role_id, _ in HALL_OF_FAME_ROLES if role_id
    }
    remove_roles = [
        role for role in member.roles
        if role.id in configured_hall_ids and role.id != target_hall_role_id
    ]
    if target_hall_role_id:
        target_role = guild.get_role(target_hall_role_id)
        if target_role and target_role not in member.roles:
            add_roles.append(target_role)

    if remove_roles:
        await member.remove_roles(
            *remove_roles, reason="A&T Hall of Fame highest-tier sync"
        )
    if add_roles:
        await member.add_roles(
            *add_roles, reason="A&T permanent achievement sync"
        )
    return {"status": "updated" if add_roles or remove_roles else "correct"}


def build_achievement_embed(member, discord_user_id, achievement, real_miles):
    threshold = achievement["miles"]
    driver = member.mention if member else f"<@{discord_user_id}>"
    lines = [
        f"Congratulations, {driver}! **{achievement['name']}** earned at **{threshold:,} Real Miles**.",
    ]
    hall_tier = get_hall_of_fame_tier(real_miles)
    if hall_tier and threshold in {250000, 500000, 1000000}:
        lines.append(f"Hall of Fame • **{hall_tier[2]}**")
    if threshold == 40000 and MILEAGE_CLUB_40K_CHANNEL_ID:
        lines.append(f"Claim your rewards in <#{MILEAGE_CLUB_40K_CHANNEL_ID}>.")
    return discord.Embed(description="\n".join(lines), colour=discord.Colour.gold())


async def send_achievement_post(channel, caption, filename, name, award, miles, *, permanent=False,
                                race=False, badge_threshold=None):
    image_embed = discord.Embed(colour=caption.colour)
    options = {"permanent": permanent}
    if race:
        options.update(race=True, badge_threshold=badge_threshold)
    artwork = await career_art_file(
        image_embed, filename, career_art.achievement, name, award, miles, **options,
    )
    if artwork:
        await channel.send(embeds=[image_embed, caption], file=artwork)
    else:
        await channel.send(embed=caption)


async def announce_permanent_achievement(
    guild, member, discord_user_id, trucksbook_name, achievement, real_miles
):
    channel = await get_discord_channel(MILESTONE_ANNOUNCEMENT_CHANNEL_ID)
    if channel is None:
        print("PERMANENT ACHIEVEMENT ANNOUNCEMENT SKIPPED: channel unavailable.")
        return False
    try:
        caption = build_achievement_embed(member, discord_user_id, achievement, real_miles)
        await send_achievement_post(
            channel, caption, "permanent-achievement.png",
            member.display_name if member else trucksbook_name,
            achievement["name"], achievement["miles"], permanent=True,
        )
        return True
    except (discord.Forbidden, discord.HTTPException) as error:
        print(f"PERMANENT ACHIEVEMENT ANNOUNCEMENT ERROR: {error}")
        return False


async def career_art_file(embed, filename, renderer, *args, **kwargs):
    """Keep the readable Discord embed available if an artwork asset fails."""
    try:
        payload = await asyncio.to_thread(renderer, *args, **kwargs)
    except Exception as error:
        print(f"CAREER ART ERROR ({filename}): {type(error).__name__}")
        return None
    embed.set_image(url=f"attachment://{filename}")
    return discord.File(BytesIO(payload), filename=filename)


async def upsert_controlled_message(purpose, channel_id, embeds, *, artwork=()):
    """Edit the one recorded bot-owned message, recreating only if it vanished."""
    channel = await get_discord_channel(channel_id)
    if channel is None or db_pool is None:
        return False
    async with LIVE_DISPLAY_LOCK:
        async with db_pool.acquire() as connection:
            async with connection.transaction():
                # The PostgreSQL lock also protects against overlapping Railway
                # instances during a deployment, not only tasks in this process.
                await connection.execute(
                    "SELECT pg_advisory_xact_lock(hashtext($1));",
                    f"at-controlled-message-{purpose}",
                )
                row = await connection.fetchrow(
                    "SELECT channel_id, message_id FROM bot_controlled_messages "
                    "WHERE purpose = $1 FOR UPDATE;",
                    purpose,
                )
                message = None
                if row and int(row["channel_id"]) == channel.id:
                    try:
                        message = await channel.fetch_message(int(row["message_id"]))
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                        message = None
                try:
                    if message is None:
                        message = await channel.send(embeds=embeds, files=list(artwork))
                    else:
                        await message.edit(content=None, embeds=embeds, attachments=list(artwork))
                except (discord.Forbidden, discord.HTTPException) as error:
                    print(f"CONTROLLED MESSAGE ERROR ({purpose}): {error}")
                    return False
                await connection.execute(
                    """
                    INSERT INTO bot_controlled_messages (purpose, channel_id, message_id)
                    VALUES ($1, $2, $3)
                    ON CONFLICT (purpose) DO UPDATE SET
                        channel_id = EXCLUDED.channel_id,
                        message_id = EXCLUDED.message_id,
                        updated_at = NOW();
                    """,
                    purpose,
                    channel.id,
                    message.id,
                )
        return True


def leaderboard_period_bounds(period_type, reference=None):
    """Return the current UK-local period as [start, end) calendar dates."""
    local_now = reference or datetime.now(UK_TIMEZONE)
    local_day = local_now.date()
    if period_type == "weekly":
        start = local_day - timedelta(days=local_day.weekday())
        return start, start + timedelta(days=7)
    if period_type == "monthly":
        start = local_day.replace(day=1)
        if start.month == 12:
            end = date(start.year + 1, 1, 1)
        else:
            end = date(start.year, start.month + 1, 1)
        return start, end
    raise ValueError(f"Unsupported leaderboard period: {period_type}")


def leaderboard_period_end(period_type, period_start):
    if period_type == "weekly":
        return period_start + timedelta(days=7)
    if period_start.month == 12:
        return date(period_start.year + 1, 1, 1)
    return date(period_start.year, period_start.month + 1, 1)


def uk_midnight_utc(local_day):
    return datetime.combine(local_day, time.min, UK_TIMEZONE).astimezone(timezone.utc)


def active_driver_ids(guild):
    """Linked leaderboard eligibility is limited to members still in A&T."""
    if guild is None:
        return []
    return [member.id for member in guild.members if not member.bot
            and driver_membership_snapshot_v2.get(member.id, {}).get("company") != "Former company driver"]


async def fetch_period_rankings(connection, guild, period_start, period_end, *, driver_id=None):
    member_ids = active_driver_ids(guild)
    if driver_id is not None:
        member_ids = [user_id for user_id in member_ids if user_id == driver_id]
    if not member_ids:
        return []
    trucky_jobs = ""
    exclude_superseded = ""
    if await connection.fetchval("""
        SELECT EXISTS(SELECT 1 FROM information_schema.columns
                      WHERE table_schema='public'
                        AND table_name='unified_v2_production_credit_ledger'
                        AND column_name='delivered_at')
    """):
        trucky_jobs = """
            UNION ALL
            SELECT c.discord_user_id, 'Trucky:' || c.provider_account_id,
                   c.miles, c.delivered_at
            FROM unified_v2_production_credit_ledger c
            WHERE c.provider='trucky' AND c.mileage_type='real'
              AND c.delivered_at >= $1 AND c.delivered_at < $2
              AND c.discord_user_id = ANY($3::BIGINT[])
        """
    if trucky_jobs and await connection.fetchval(
        "SELECT to_regclass('public.unified_v2_production_mileage_decisions') IS NOT NULL"
    ):
        exclude_superseded = """
            AND NOT EXISTS (
                SELECT 1 FROM unified_v2_production_mileage_decisions d
                WHERE d.provider='trucksbook' AND d.provider_job_id=p.job_id
                  AND d.discord_user_id=p.discord_user_id
                  AND d.decision='duplicate_provider_job'
                  AND d.reason_code='superseded_by_higher_real_credit'
            )
        """
    return await connection.fetch(
        f"""
        WITH eligible_jobs AS (
            SELECT discord_user_id, trucksbook_name, accepted_distance, processed_at
            FROM processed_jobs p
            WHERE LOWER(statistics) LIKE 'real%' AND accepted_distance > 0
              AND processed_at >= $1 AND processed_at < $2
              AND discord_user_id = ANY($3::BIGINT[])
            {exclude_superseded}
            {trucky_jobs}
        )
        SELECT jobs.discord_user_id,
               COALESCE(links.trucksbook_name, MAX(jobs.trucksbook_name)) AS trucksbook_name,
               FLOOR(SUM(jobs.accepted_distance))::BIGINT AS real_miles,
               MIN(jobs.processed_at) AS first_job_at
        FROM eligible_jobs jobs
        LEFT JOIN driver_links links ON links.discord_user_id = jobs.discord_user_id
        GROUP BY jobs.discord_user_id, links.trucksbook_name
        HAVING FLOOR(SUM(jobs.accepted_distance)) > 0
        ORDER BY real_miles DESC, first_job_at ASC, jobs.discord_user_id ASC;
        """,
        uk_midnight_utc(period_start),
        uk_midnight_utc(period_end),
        member_ids,
    )


async def finalize_leaderboard_period(guild, period_type, period_start):
    """Persist one completed period exactly once and permanently record its win."""
    period_end = leaderboard_period_end(period_type, period_start)
    async with db_pool.acquire() as connection:
        async with connection.transaction():
            await connection.execute(
                "SELECT pg_advisory_xact_lock(hashtext($1));",
                f"at-leaderboard-{period_type}-{period_start.isoformat()}",
            )
            exists = await connection.fetchval(
                """
                SELECT TRUE FROM leaderboard_periods
                WHERE period_type = $1 AND period_start = $2;
                """,
                period_type,
                period_start,
            )
            if exists:
                return False

            rows = await fetch_period_rankings(
                connection, guild, period_start, period_end
            )
            saved_rankings = [
                {
                    "rank": index,
                    "discord_user_id": int(row["discord_user_id"]),
                    "trucksbook_name": str(row["trucksbook_name"]),
                    "real_miles": int(row["real_miles"]),
                }
                for index, row in enumerate(rows, start=1)
            ]
            winner = rows[0] if rows else None
            await connection.execute(
                """
                INSERT INTO leaderboard_periods (
                    period_type, period_start, period_end,
                    winner_discord_user_id, winner_trucksbook_name,
                    winner_real_miles, rankings
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7::JSONB)
                ON CONFLICT (period_type, period_start) DO NOTHING;
                """,
                period_type,
                period_start,
                period_end,
                int(winner["discord_user_id"]) if winner else None,
                str(winner["trucksbook_name"]) if winner else None,
                int(winner["real_miles"]) if winner else None,
                json.dumps(saved_rankings),
            )
            if winner:
                await connection.execute(
                    """
                    INSERT INTO competition_wins (
                        period_type, period_start, discord_user_id,
                        trucksbook_name, real_miles
                    )
                    VALUES ($1, $2, $3, $4, $5)
                    ON CONFLICT (period_type, period_start) DO NOTHING;
                    """,
                    period_type,
                    period_start,
                    int(winner["discord_user_id"]),
                    str(winner["trucksbook_name"]),
                    int(winner["real_miles"]),
                )
    print(
        f"LEADERBOARD: Finalized {period_type} period "
        f"{period_start} to {period_end}."
    )
    return True


async def finalize_completed_leaderboard_periods(guild):
    """Catch up missed rollovers; first deployment starts with the last period."""
    if db_pool is None or guild is None:
        return
    for period_type in ("weekly", "monthly"):
        current_start, _ = leaderboard_period_bounds(period_type)
        async with db_pool.acquire() as connection:
            last_end = await connection.fetchval(
                """
                SELECT period_end FROM leaderboard_periods
                WHERE period_type = $1
                ORDER BY period_start DESC LIMIT 1;
                """,
                period_type,
            )
        if last_end is None:
            if period_type == "weekly":
                next_start = current_start - timedelta(days=7)
            else:
                previous_day = current_start - timedelta(days=1)
                next_start = previous_day.replace(day=1)
        else:
            next_start = last_end

        while next_start < current_start:
            await finalize_leaderboard_period(guild, period_type, next_start)
            next_start = leaderboard_period_end(period_type, next_start)


async def sync_competition_role(guild, period_type, role_id):
    if not role_id or guild is None or db_pool is None:
        return
    role = guild.get_role(role_id)
    if role is None:
        print(f"LEADERBOARD ROLE ERROR: Role {role_id} was not found.")
        return
    async with db_pool.acquire() as connection:
        winner_id = await connection.fetchval(
            """
            SELECT winner_discord_user_id
            FROM leaderboard_periods
            WHERE period_type = $1
            ORDER BY period_start DESC
            LIMIT 1;
            """,
            period_type,
        )
    winner = guild.get_member(int(winner_id)) if winner_id else None
    if winner is not None and welcome_access_system.is_restricted(winner):
        winner = None
    if winner is not None:
        async with db_pool.acquire() as connection:
            if not await account_unlink.has_valid_tracking_link(connection, winner.id):
                winner = None  # Historical winner stays recorded; live title is withheld.
    remove_from = [member for member in role.members if member != winner]
    for member in remove_from:
        try:
            await member.remove_roles(
                role, reason=f"A&T {period_type} champion rollover"
            )
        except (discord.Forbidden, discord.HTTPException) as error:
            print(f"LEADERBOARD ROLE REMOVE ERROR ({member.id}): {error}")
    if winner and role not in winner.roles:
        try:
            await winner.add_roles(
                role, reason=f"A&T {period_type} champion"
            )
        except (discord.Forbidden, discord.HTTPException) as error:
            print(f"LEADERBOARD ROLE ADD ERROR ({winner.id}): {error}")


def leaderboard_lines(entries):
    return "\n".join(
        f"{position}. {discord.utils.escape_markdown(str(name)[:64])}"
        f"{' (Former Driver)' if former else ''} · {miles:,} mi"
        for position, (name, miles, former) in enumerate(entries, 1)
    ) or "No qualifying Real Miles recorded yet."


async def refresh_driver_leaderboard(guild=None):
    if DRIVER_LEADERBOARD_CHANNEL_ID is None or db_pool is None:
        return False
    guild = guild or bot.get_guild(GUILD_ID)
    if guild is None:
        return False
    weekly_start, weekly_end = leaderboard_period_bounds("weekly")
    monthly_start, monthly_end = leaderboard_period_bounds("monthly")
    async with db_pool.acquire() as connection:
        weekly_rows = await fetch_period_rankings(
            connection, guild, weekly_start, weekly_end
        )
        monthly_rows = await fetch_period_rankings(
            connection, guild, monthly_start, monthly_end
        )
        if os.getenv("AT_V2_PROGRESSION_ENABLED") == "YES":
            all_time_rows = await connection.fetch("""
                SELECT b.discord_user_id,
                       COALESCE(p.trucksbook_name, l.provider_display_name, 'A&T Driver') AS trucksbook_name,
                       FLOOR(b.trucksbook_real_miles + COALESCE(t.combined_real_miles, 0))::BIGINT AS real_miles
                FROM unified_v2_production_mileage_baselines b
                LEFT JOIN unified_v2_production_mileage_totals t USING (discord_user_id)
                LEFT JOIN driver_progress p USING (discord_user_id)
                LEFT JOIN unified_provider_links l ON l.discord_user_id=b.discord_user_id
                    AND l.provider='trucky'
                WHERE b.trucksbook_real_miles + COALESCE(t.combined_real_miles, 0) >= 1
                ORDER BY real_miles DESC,
                         COALESCE(t.updated_at, p.updated_at, b.snapshotted_at) ASC,
                         b.discord_user_id ASC
                LIMIT 10
            """)
        else:
            all_time_rows = await connection.fetch(
                """
                SELECT discord_user_id, trucksbook_name, real_miles
                FROM driver_progress
                WHERE real_miles > 0
                ORDER BY real_miles DESC, updated_at ASC, discord_user_id ASC
                LIMIT 10;
                """
            )
    next_week = int(uk_midnight_utc(weekly_end).timestamp())
    next_month = int(uk_midnight_utc(monthly_end).timestamp())
    updated_at = datetime.now(timezone.utc)
    embeds = []
    artwork = []
    for period, title, rows, reset, former in (
        ("weekly", "Weekly standings", weekly_rows, next_week, False),
        ("monthly", "Monthly standings", monthly_rows, next_month, False),
        ("all-time", "All-time records", all_time_rows, None, True),
    ):
        reset_text = f"**Resets** <t:{reset}:R>" if reset else None
        embed = discord.Embed(
            title=title, description=reset_text,
            colour=discord.Colour.from_rgb(27, 132, 215),
        )
        if former:
            embed.timestamp = updated_at
            embed.set_footer(text="A&T Transport LTD • All-time records include former drivers")
        entries = []
        for row in rows[:10]:
            user_id = int(row["discord_user_id"])
            member = guild.get_member(user_id)
            is_former = former and (
                member is None or
                driver_membership_snapshot_v2.get(user_id, {}).get("company") == "Former company driver"
            )
            entries.append((member.display_name if member else row["trucksbook_name"],
                            int(row["real_miles"]), is_former))
        image = await career_art_file(
            embed, f"{period}-standings.png", career_art.standings, period, entries
        )
        if image:
            image.description = f"{title} · Real Miles\n{leaderboard_lines(entries)}"[:1024]
            artwork.append(image)
        else:
            embed.description = "\n\n".join(filter(None, (leaderboard_lines(entries), reset_text)))
        embeds.append(embed)
    embeds[0].set_author(name="A&T TRANSPORT LTD  /  DRIVER LEADERBOARD")
    posted = await upsert_controlled_message(
        "driver_leaderboard", DRIVER_LEADERBOARD_CHANNEL_ID, embeds, artwork=artwork
    )
    if posted and guild.id == GUILD_ID:
        await mirror_driver_leaderboard(
            guild, updated_at, weekly_end, monthly_end,
            weekly_rows, monthly_rows, all_time_rows,
        )
    return posted

async def mirror_driver_leaderboard(
    guild, generated_at, weekly_end, monthly_end,
    weekly_rows, monthly_rows, all_time_rows,
):
    """Mirror rankings with the website feed's existing row limits."""
    secret = os.getenv("AT_COMMAND_BRIDGE_SECRET", "")
    if os.getenv("AT_COMMAND_BRIDGE_ENABLED") != "true" or len(secret) < 32:
        return

    def entries(rows, limit, mark_former=False):
        result = []
        for row in rows[:limit]:
            user_id = int(row["discord_user_id"])
            member = guild.get_member(user_id)
            former = mark_former and (
                member is None or
                driver_membership_snapshot_v2.get(user_id, {}).get("company") == "Former company driver"
            )
            result.append(dict(
                discordUserId=str(user_id),
                name=(member.display_name if member else str(row["trucksbook_name"]))[:160],
                realMiles=int(row["real_miles"]),
                former=former,
            ))
        return result

    try:
        import hashlib
        import hmac

        path = "/api/v3/discord-leaderboard"
        body = json.dumps(dict(
            generatedAt=generated_at.isoformat(),
            weeklyResetAt=uk_midnight_utc(weekly_end).isoformat(),
            monthlyResetAt=uk_midnight_utc(monthly_end).isoformat(),
            weekly=entries(weekly_rows, 5),
            monthly=entries(monthly_rows, 5),
            allTime=entries(all_time_rows, 10, mark_former=True),
        ), separators=(",", ":")).encode()
        timestamp = str(int(datetime.now(timezone.utc).timestamp()))
        signed = f"POST\n{path}\n{timestamp}\n".encode() + body
        signature = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
            async with session.post(
                "https://at-transport-ltd.com" + path,
                data=body,
                headers={"content-type": "application/json", "x-at-timestamp": timestamp, "x-at-signature": signature},
                allow_redirects=False,
            ) as response:
                if response.status not in (200, 202):
                    print(f"WEBSITE LEADERBOARD MIRROR HTTP {response.status}", flush=True)
    except Exception as error:
        print(f"WEBSITE LEADERBOARD MIRROR ERROR: {type(error).__name__}", flush=True)


async def maintain_driver_leaderboard():
    """Finalize periods, rotate holder roles, and refresh the one live display."""
    guild = bot.get_guild(GUILD_ID)
    if guild is None or db_pool is None:
        return
    async with LEADERBOARD_UPDATE_LOCK:
        await finalize_completed_leaderboard_periods(guild)
        await sync_competition_role(
            guild, "weekly", WEEKLY_CHAMPION_ROLE_ID
        )
        await sync_competition_role(
            guild, "monthly", DRIVER_OF_THE_MONTH_ROLE_ID
        )
        await refresh_driver_leaderboard(guild)


async def deliver_pending_real_milestones(guild):
    """Recover missed milestone announcements from settled, combined Real Miles."""
    if (guild is None or db_pool is None or MILESTONE_ANNOUNCEMENT_CHANNEL_ID is None
            or os.getenv("AT_V2_ISOLATED_STAGING") == "YES"):
        return
    member_ids = active_driver_ids(guild)
    if not member_ids:
        return
    ranks = {miles: name for miles, _, name in PROGRESSION_ROLES if miles > 0}
    async with db_pool.acquire() as connection:
        await connection.execute("""
            INSERT INTO announced_milestones
                (discord_user_id, milestone_miles, trucksbook_name, job_id)
            SELECT p.discord_user_id, threshold.miles, p.trucksbook_name,
                   'combined-real:' || threshold.miles::text
            FROM driver_progress p
            CROSS JOIN unnest($1::bigint[]) AS threshold(miles)
            WHERE p.discord_user_id = ANY($2::bigint[]) AND p.real_miles >= threshold.miles
            ON CONFLICT (discord_user_id, milestone_miles) DO NOTHING
        """, list(ranks), member_ids)
        pending = await connection.fetch("""
            SELECT m.discord_user_id, m.milestone_miles, p.trucksbook_name, p.real_miles
            FROM announced_milestones m
            JOIN driver_progress p USING (discord_user_id)
            WHERE m.announced_at IS NULL
              AND m.discord_user_id = ANY($1::bigint[])
              AND m.milestone_miles = ANY($2::bigint[])
              AND p.real_miles >= m.milestone_miles
            ORDER BY m.milestone_miles DESC, m.recorded_at, m.discord_user_id
            LIMIT 10
        """, member_ids, list(ranks))
    for row in pending:
        user_id = row["discord_user_id"]
        miles = row["milestone_miles"]
        sent = await announce_progression_milestone(
            guild, guild.get_member(user_id), user_id, row["trucksbook_name"],
            {"miles": miles, "rank": ranks[miles]}, row["real_miles"],
        )
        if not sent:
            break


@tasks.loop(minutes=10)
async def leaderboard_rollover_task():
    try:
        await maintain_driver_leaderboard()
    except Exception as error:
        print(f"LEADERBOARD MAINTENANCE ERROR: {error}")
    try:
        await deliver_pending_real_milestones(bot.get_guild(GUILD_ID))
    except Exception as error:
        print(f"MILESTONE DELIVERY RETRY PENDING: {type(error).__name__}", flush=True)



@leaderboard_rollover_task.before_loop
async def before_leaderboard_rollover_task():
    await bot.wait_until_ready()
    # Startup already rendered the leaderboard. Avoid immediate duplicate
    # message edits and keep Discord's upload/attachment rate limits clear.
    await asyncio.sleep(600)


async def refresh_hall_of_fame_display():
    if HALL_OF_FAME_CHANNEL_ID is None or db_pool is None:
        return False
    async with db_pool.acquire() as connection:
        rows = await connection.fetch(
            """
            SELECT discord_user_id, trucksbook_name, highest_tier,
                   highest_verified_real_miles, veteran_since, elite_since,
                   immortal_since, immortal_number, is_active
            FROM hall_of_fame
            ORDER BY CASE highest_tier WHEN 'Immortal' THEN 1 WHEN 'Elite' THEN 2 ELSE 3 END,
                     immortal_number NULLS LAST,
                     highest_verified_real_miles DESC,
                     veteran_since ASC;
            """
        )
    colours = {
        "Immortal": discord.Colour.from_rgb(31, 160, 225),
        "Elite": discord.Colour.gold(),
        "Veteran": discord.Colour.from_rgb(49, 120, 160),
    }
    icons = {"Immortal": "💎", "Elite": "👑", "Veteran": "⚔️"}
    thresholds = {"Immortal": "1,000,000", "Elite": "500,000", "Veteran": "250,000"}
    header = discord.Embed(colour=discord.Colour.gold())
    inductees = {
        tier: [row["trucksbook_name"] for row in rows if row["highest_tier"] == tier]
        for tier in thresholds
    }
    image = await career_art_file(
        header, "hall-of-fame.png", career_art.hall_of_fame, inductees
    )
    embeds = []
    remaining_budget = 5200
    for tier_name in ("Immortal", "Elite", "Veteran"):
        tier_rows = [row for row in rows if row["highest_tier"] == tier_name]
        if image and not tier_rows:
            continue
        lines = []
        description_limit = min(4000, remaining_budget)
        truncated = "*Additional records are on file.*"
        for row in tier_rows:
            status = "🟢 Active" if row["is_active"] else "⚪ Former A&T Driver"
            registry = (
                f" **#{int(row['immortal_number']):03d}** |"
                if row["immortal_number"] is not None else ""
            )
            since = row[f"{tier_name.lower()}_since"]
            since_text = discord.utils.format_dt(since, style="D") if since else "Recorded"
            line = (
                f"{registry} <@{row['discord_user_id']}> — "
                f"**{int(row['highest_verified_real_miles']):,}** Real Miles\n"
                f"`{row['trucksbook_name']}` • {status} • Since {since_text}"
            )
            if len("\n\n".join([*lines, line, truncated])) > description_limit:
                lines.append(truncated)
                break
            lines.append(line)
        description = "\n\n".join(lines) if lines else "*No drivers recorded in this tier yet.*"
        remaining_budget -= len(description)
        embeds.append(discord.Embed(
            title=f"{icons[tier_name]} {tier_name} • {thresholds[tier_name]} Real Miles",
            description=description,
            colour=colours[tier_name],
        ))
    if embeds:
        embeds[0].set_author(name="A&T TRANSPORT LTD  /  HALL OF FAME")
        embeds[0].description = (
            "Permanent career records • Verified Real Miles\n\n"
            + embeds[0].description
        )
        embeds[-1].set_footer(
            text="A&T Transport LTD • Driven Beyond Horizons"
        )
    if image:
        image.description = "A&T Hall of Fame · Permanent career honours by verified Real Miles."
        embeds.insert(0, header)
    return await upsert_controlled_message(
        "hall_of_fame", HALL_OF_FAME_CHANNEL_ID, embeds, artwork=[image] if image else ()
    )


async def refresh_40k_reward_hub():
    if MILEAGE_CLUB_40K_CHANNEL_ID is None or db_pool is None:
        return False
    async with db_pool.acquire() as connection:
        count = await connection.fetchval(
            "SELECT COUNT(*) FROM permanent_achievements WHERE achievement_miles = 40000;"
        )
    embed = discord.Embed(
        title="🎁 A&T 40K MILEAGE CLUB REWARD HUB",
        description=(
            "Welcome to the reward hub for drivers who have earned "
            "**40,000 verified A&T Real Miles**.\n\n"
            "Your 40K achievement is permanent and remains recorded even as your "
            "normal progression rank continues to change."
        ),
        colour=discord.Colour.from_rgb(31, 150, 135),
    )
    embed.add_field(name="Permanent 40K Members", value=f"**{int(count):,}**")
    embed.set_footer(text="A&T Transport LTD • Driven Beyond Horizons")
    return await upsert_controlled_message(
        "40k_reward_hub", MILEAGE_CLUB_40K_CHANNEL_ID, [embed]
    )


async def sync_permanent_system_for_driver(
    guild, discord_user_id, trucksbook_name, real_miles, announce=False,
    refresh_displays=True,
):
    if db_pool is None:
        return {"new_achievements": [], "hall_changed": False, "status": "database_unavailable"}
    async with db_pool.acquire() as connection:
        if not await account_unlink.has_valid_tracking_link(connection, discord_user_id):
            # Never infer an active achievement from a historical mileage row.
            return {"new_achievements": [], "hall_changed": False, "status": "unlinked"}
    member = guild.get_member(discord_user_id) if guild else None
    result = await reconcile_permanent_records(
        discord_user_id,
        trucksbook_name,
        int(real_miles),
        member is not None,
    )
    if guild and member:
        await sync_member_permanent_roles(guild, discord_user_id, int(real_miles))
    if announce:
        for achievement in result["new_achievements"]:
            await announce_permanent_achievement(
                guild, member, discord_user_id, trucksbook_name,
                achievement, int(real_miles)
            )
    if refresh_displays and result["hall_changed"]:
        await refresh_hall_of_fame_display()
    if refresh_displays and any(
        item["miles"] == 40000 for item in result["new_achievements"]
    ):
        await refresh_40k_reward_hub()
    return result


async def silent_historical_permanent_sync(guild):
    """Backfill history and roles without announcing old threshold crossings."""
    global permanent_history_synced
    if permanent_history_synced or db_pool is None:
        return
    async with PERMANENT_SYNC_LOCK:
        if permanent_history_synced:
            return
        async with db_pool.acquire() as connection:
            rows = await connection.fetch(
                "SELECT discord_user_id, trucksbook_name, real_miles FROM driver_progress;"
            )
        synced = 0
        failures = 0
        for row in rows:
            try:
                await sync_permanent_system_for_driver(
                    guild,
                    int(row["discord_user_id"]),
                    row["trucksbook_name"],
                    int(row["real_miles"]),
                    announce=False,
                    refresh_displays=False,
                )
                synced += 1
            except (discord.Forbidden, discord.HTTPException) as error:
                failures += 1
                print(f"PERMANENT HISTORICAL SYNC ROLE ERROR: {error}")
            except Exception as error:
                failures += 1
                print(f"PERMANENT HISTORICAL SYNC ERROR: {error}")
        await refresh_hall_of_fame_display()
        await refresh_40k_reward_hub()
        permanent_history_synced = True
        print(
            f"Permanent historical sync complete: {synced} driver(s), "
            f"{failures} failure(s), no historical announcements."
        )


# --------------------------------------------------
# ONBOARDING DATABASE HELPERS
# --------------------------------------------------

async def get_verification_by_user(
    discord_user_id,
):
    if db_pool is None:
        return None

    async with db_pool.acquire() as connection:
        return await connection.fetchrow(
            """
            SELECT
                discord_user_id,
                verification_channel_id,
                trucksbook_name,
                trucksbook_user_id,
                status,
                created_at,
                confirmed_at,
                completed_at
            FROM driver_verifications
            WHERE discord_user_id = $1;
            """,
            discord_user_id,
        )


async def get_verification_by_channel(
    channel_id,
):
    if db_pool is None:
        return None

    async with db_pool.acquire() as connection:
        row = await connection.fetchrow(
            """
            SELECT
                discord_user_id,
                verification_channel_id,
                trucksbook_name,
                trucksbook_user_id,
                status,
                created_at,
                confirmed_at,
                completed_at
            FROM driver_verifications
            WHERE verification_channel_id = $1;
            """,
            channel_id,
        )

    if row and await recruitment_ticket_bridge.adopted(db_pool,channel_id,int(row["discord_user_id"])):
        channel=bot.get_channel(channel_id)
        if not await recruitment_ticket_bridge.safe_room(db_pool,channel,int(row["discord_user_id"]),GUILD_ID,VERIFICATION_CATEGORY_ID,VERIFICATION_STAFF_ROLE_IDS):
            return None
    return row


async def driver_already_linked(
    discord_user_id,
):
    if db_pool is None:
        return False

    async with db_pool.acquire() as connection:
        existing = await connection.fetchval(
            """
            SELECT EXISTS (
                SELECT 1
                FROM driver_links
                WHERE discord_user_id = $1
            );
            """,
            discord_user_id,
        )

    return bool(existing)


# --------------------------------------------------
# PROGRESSION ROLE MANAGEMENT
# --------------------------------------------------

async def sync_member_progression_role(
    guild,
    discord_user_id,
    real_miles,
):
    member = guild.get_member(
        discord_user_id
    )

    if member is None:
        try:
            member = await guild.fetch_member(
                discord_user_id
            )
        except (
            discord.NotFound,
            discord.Forbidden,
            discord.HTTPException,
        ):
            return {
                "status": "member_missing",
                "role_name": None,
            }

    if welcome_access_system.is_restricted(member):
        return {"status": "server_verification_pending", "role_name": None}

    # Every role writer, including startup, webhooks, manual recovery and
    # milestone replay, must re-check the current link before granting ranks.
    if db_pool is None:
        return {"status": "database_unavailable", "role_name": None}
    async with db_pool.acquire() as connection:
        active_link = await account_unlink.has_valid_tracking_link(connection, discord_user_id)
        race_miles = None
        retired_rank_ids = set()
        if os.getenv('AT_V2_LINKED_TRUCKY_MILEAGE_ENABLED') == 'YES':
            if active_link:
                race_miles = await shared_driver_ranks.verified_race_miles(connection, discord_user_id)
            retired_rank_ids = await shared_driver_ranks.legacy_rank_ids(connection, guild.id)
    if not active_link:
        ladder_ids = {role_id for _, role_id, _ in PROGRESSION_ROLES if role_id} | retired_rank_ids
        remove = [role for role in member.roles if role.id in ladder_ids]
        if remove:
            await member.remove_roles(*remove, reason="A&T tracking accounts unlinked")
        return {"status": "unlinked_roles_removed" if remove else "unlinked",
                "role_name": None}

    (
        required_miles,
        target_role_id,
        target_role_name,
    ) = get_progression_role(
        shared_driver_ranks.equivalent_miles(real_miles, race_miles)
    )

    target_role = guild.get_role(
        target_role_id
    )

    if target_role is None:
        return {
            "status": "role_missing",
            "role_name": target_role_name,
        }

    progression_role_ids = {
        role_id
        for (
            _,
            role_id,
            _,
        ) in PROGRESSION_ROLES
    }

    roles_to_remove = [
        role
        for role in member.roles
        if (
            role.id in (progression_role_ids | retired_rank_ids)
            and role.id != target_role_id
        )
    ]

    changed = False

    if roles_to_remove:
        await member.remove_roles(
            *roles_to_remove,
            reason=(
                "A&T automatic mileage "
                "progression update"
            ),
        )

        changed = True

    if target_role not in member.roles:
        await member.add_roles(
            target_role,
            reason=(
                "A&T automatic mileage "
                "progression update"
            ),
        )

        changed = True

    if changed:
        return {
            "status": "updated",
            "role_name": target_role_name,
            "required_miles": required_miles,
        }

    return {
        "status": "correct",
        "role_name": target_role_name,
        "required_miles": required_miles,
    }


async def sync_all_driver_roles(
    guild,
):
    if db_pool is None:
        print(
            "ROLE SYNC ERROR: "
            "Database unavailable."
        )
        return

    async with db_pool.acquire() as connection:
        rows = await connection.fetch(
            """
            SELECT
                discord_user_id,
                trucksbook_name,
                real_miles
            FROM driver_progress
            ORDER BY real_miles DESC;
            """
        )

    print("--------------------------------")
    print("Synchronising driver roles...")

    for row in rows:
        discord_user_id = int(
            row["discord_user_id"]
        )

        trucksbook_name = row[
            "trucksbook_name"
        ]

        real_miles = int(
            row["real_miles"]
        )

        try:
            result = (
                await sync_unified_driver_roles(
                    guild,
                    discord_user_id,
                )
            )

            status = result["status"]
            role_name = result["role_name"]

            if status == "updated":
                print(
                    f"ROLE UPDATED: "
                    f"{trucksbook_name} -> "
                    f"{role_name} "
                    f"({real_miles:,} miles)"
                )

            elif status == "correct":
                print(
                    f"ROLE OK: "
                    f"{trucksbook_name} -> "
                    f"{role_name} "
                    f"({real_miles:,} miles)"
                )

            elif status == "member_missing":
                print(
                    f"ROLE SKIPPED: "
                    f"{trucksbook_name} "
                    "is not currently in Discord."
                )

            elif status == "role_missing":
                print(
                    f"ROLE ERROR: "
                    f"{role_name} "
                    "could not be found."
                )

        except discord.Forbidden:
            print(
                f"ROLE ERROR: No permission "
                f"to manage roles for "
                f"{trucksbook_name}."
            )

        except discord.HTTPException as error:
            print(
                f"ROLE ERROR: "
                f"{trucksbook_name}: "
                f"{error}"
            )

    print("Driver role sync complete.")
    print("--------------------------------")


# --------------------------------------------------
# ONBOARDING CONFIGURATION CHECK
# --------------------------------------------------

def check_onboarding_configuration(
    guild,
):
    print("--------------------------------")
    print("Checking A&T onboarding configuration...")

    onboarding_channel = guild.get_channel(
        ONBOARDING_CHANNEL_ID
    )

    verification_category = guild.get_channel(
        VERIFICATION_CATEGORY_ID
    )

    records_category = guild.get_channel(
        DRIVER_RECORDS_CATEGORY_ID
    )

    log_channel = guild.get_channel(
        VERIFICATION_LOG_CHANNEL_ID
    )

    if onboarding_channel:
        print(
            "OK: Driver onboarding channel found."
        )
    else:
        print(
            "ERROR: Driver onboarding channel "
            "could not be found."
        )

    if verification_category:
        print(
            "OK: Driver verification category found."
        )
    else:
        print(
            "ERROR: Driver verification category "
            "could not be found."
        )

    if records_category:
        print(
            "OK: Driver records category found."
        )
    else:
        print(
            "ERROR: Driver records category "
            "could not be found."
        )

    if log_channel:
        print(
            "OK: Verification log channel found."
        )
    else:
        print(
            "ERROR: Verification log channel "
            "could not be found."
        )

    for role_id in VERIFICATION_STAFF_ROLE_IDS:
        role = guild.get_role(
            role_id
        )

        if role:
            print(
                f"OK: Verification staff role: "
                f"{role.name}"
            )
        else:
            print(
                "ERROR: Verification staff role "
                f"{role_id} could not be found."
            )

    print(
        "A&T onboarding configuration check complete."
    )
    print("--------------------------------")


# --------------------------------------------------
# BOT STARTUP
# --------------------------------------------------
# --------------------------------------------------
# A&T BOT ROTATING STATUS
# --------------------------------------------------

BOT_STATUSES = [
    discord.CustomActivity(
        name="📡 Connecting Everyone Together"
    ),
    discord.Activity(
        type=discord.ActivityType.watching,
        name="🚛 A&T Transport LTD"
    ),
    discord.Activity(
        type=discord.ActivityType.watching,
        name="🐺 over the A&T fleet"
    ),
   discord.Game(
    name="🚛 Euro Truck Simulator 2"
    ),
    discord.Game(
    name="🛣️ American Truck Simulator"
    ),
    discord.CustomActivity(
        name="🌌 Driven Beyond Horizons"
    ),
    discord.Activity(
        type=discord.ActivityType.watching,
        name="📦 A&T deliveries"
    ),
    discord.Activity(
        type=discord.ActivityType.watching,
        name="🗺️ drivers across Europe"
    ),
    discord.Activity(
        type=discord.ActivityType.watching,
        name="🛣️ drivers across America"
    ),
    discord.CustomActivity(
        name="⚙️ A&T Command Systems Online"
    ),
    discord.Activity(
        type=discord.ActivityType.watching,
        name="🏁 for the next A&T convoy"
    ),
    discord.Activity(
        type=discord.ActivityType.watching,
        name="📊 A&T driver progress"
    ),
]


@tasks.loop(seconds=60)
async def rotate_bot_status():
    """Rotate the A&T Command Discord presence."""

    if not BOT_STATUSES:
        return

    index = rotate_bot_status.current_loop % len(BOT_STATUSES)
    activity = BOT_STATUSES[index]

    try:
        await bot.change_presence(
            status=discord.Status.online,
            activity=activity,
        )
    except Exception as error:
        print(
            f"BOT STATUS UPDATE ERROR: {error}"
        )


@rotate_bot_status.before_loop
async def before_rotate_bot_status():
    await bot.wait_until_ready()
    
async def apply_verified_v2_progression(discord_user_id, real_miles, company_mods_eligible):
    """Idempotent role delivery from committed credits; never grants from a claim."""
    guild = bot.get_guild(GUILD_ID)
    if guild is None:
        return {'status': 'guild_missing'}
    rank = await sync_member_progression_role(guild, discord_user_id, real_miles)
    if rank.get('status') not in ('updated', 'correct'):
        return rank
    async with db_pool.acquire() as conn:
        name = await conn.fetchval("""SELECT COALESCE(
            (SELECT trucksbook_name FROM driver_links WHERE discord_user_id=$1),
            (SELECT provider_display_name FROM unified_provider_links WHERE discord_user_id=$1
             ORDER BY provider LIMIT 1),'A&T Driver')""", discord_user_id)
    await reconcile_permanent_records(discord_user_id, name, int(real_miles), True,
        company_mods_eligible=company_mods_eligible)
    return await sync_member_permanent_roles(guild, discord_user_id, real_miles,
        company_mods_eligible=company_mods_eligible)


trucky_hall_refresh_pending = True


async def reconcile_linked_trucky_career_records(guild):
    """Catch up permanent records from committed Real Miles after a retry or restart."""
    global trucky_hall_refresh_pending
    thresholds = [miles for miles, _, _ in ACHIEVEMENT_ROLES if miles != 40000]
    hall_threshold = HALL_OF_FAME_ROLES[0][0]
    async with db_pool.acquire() as conn:
        drivers = await conn.fetch("""
            SELECT p.discord_user_id, p.trucksbook_name, p.real_miles
            FROM driver_progress p
            LEFT JOIN hall_of_fame h USING (discord_user_id)
            WHERE EXISTS (
                SELECT 1 FROM unified_v2_production_credit_ledger c
                WHERE c.discord_user_id=p.discord_user_id
                  AND c.provider='trucky' AND c.mileage_type='real'
            ) AND (
                (p.real_miles >= $2
                 AND p.real_miles > COALESCE(h.highest_verified_real_miles, 0))
                OR EXISTS (
                    SELECT 1 FROM unnest($1::bigint[]) AS threshold(miles)
                    WHERE threshold.miles <= p.real_miles
                      AND NOT EXISTS (
                          SELECT 1 FROM permanent_achievements a
                          WHERE a.discord_user_id=p.discord_user_id
                            AND a.achievement_miles=threshold.miles
                      )
                )
            )
        """, thresholds, hall_threshold)
    if drivers:
        trucky_hall_refresh_pending = True
    for driver in drivers:
        async with db_pool.acquire() as connection:
            if not await account_unlink.has_valid_tracking_link(connection, driver["discord_user_id"]):
                continue
        await reconcile_permanent_records(
            driver["discord_user_id"], driver["trucksbook_name"], driver["real_miles"],
            guild.get_member(driver["discord_user_id"]) is not None,
            company_mods_eligible=False,
        )
    if trucky_hall_refresh_pending and HALL_OF_FAME_CHANNEL_ID is not None:
        trucky_hall_refresh_pending = not await refresh_hall_of_fame_display()


async def deliver_automatic_linked_progression(guild):
    """Retry Discord updates only after the mileage transaction has committed."""
    if os.getenv('AT_V2_AUTOMATIC_LINKED_RECONCILIATION') != 'YES' or guild is None:
        return
    async with db_pool.acquire() as connection:
        rows = await connection.fetch("""
            SELECT p.discord_user_id,p.real_miles,
                ARRAY(SELECT d.decision_id FROM unified_v2_production_mileage_decisions d
                    WHERE d.discord_user_id=p.discord_user_id AND d.decision='credited'
                      AND d.reason_code='steam_registered_company_member_link_v1'
                      AND d.progression_delivered_at IS NULL) AS decision_ids,
                ARRAY(SELECT j.trucky_job_id FROM automatic_linked_journey_pairs_v2 j
                    WHERE j.discord_user_id=p.discord_user_id
                      AND j.progression_delivered_at IS NULL) AS pair_ids
            FROM driver_progress p
            WHERE EXISTS(SELECT 1 FROM automatic_linked_journey_pairs_v2 j
                    WHERE j.discord_user_id=p.discord_user_id AND j.progression_delivered_at IS NULL)
               OR EXISTS(SELECT 1 FROM unified_v2_production_mileage_decisions d
                    WHERE d.discord_user_id=p.discord_user_id AND d.decision='credited'
                      AND d.reason_code='steam_registered_company_member_link_v1'
                      AND d.progression_delivered_at IS NULL)
            LIMIT 100
            """)
    delivered = False
    for row in rows:
        result = await apply_verified_v2_progression(row['discord_user_id'], row['real_miles'], False)
        if result.get('status') not in ('updated', 'correct'):
            continue
        async with db_pool.acquire() as connection:
            async with connection.transaction():
                await connection.execute("""
                    UPDATE unified_v2_production_mileage_decisions SET progression_delivered_at=NOW()
                    WHERE decision_id=ANY($1::bigint[]) AND progression_delivered_at IS NULL
                    """, row['decision_ids'])
                await connection.execute("""
                    UPDATE automatic_linked_journey_pairs_v2 SET progression_delivered_at=NOW()
                    WHERE trucky_job_id=ANY($1::text[]) AND progression_delivered_at IS NULL
                    """, row['pair_ids'])
        delivered = True
    if delivered:
        await refresh_driver_leaderboard(guild)
        await refresh_hall_of_fame_display()


# A short-lived cache for positive A&T TrucksBook membership on the exact
# verified provider account. Unknown/nonmember lookups never release miles.
tb_recovery_membership_cache = {}


async def verify_current_trucksbook_recovery_membership(account, report):
    from automatic_mileage_source_recovery_v2 import current_trucksbook_member
    return await current_trucksbook_member(
        account,report,fetch_trucksbook_profile,tb_recovery_membership_cache)


async def replay_saved_trucksbook_jobs():
    """Automatically restore proven new, uncredited TrucksBook Real deliveries.

    Backfilled historical messages are not new credit by themselves: a saved
    preexisting balance snapshot, current numeric account ownership and the
    existing duplicate matcher must all independently allow the award.
    """
    if (db_pool is None or os.getenv("AT_V2_ISOLATED_STAGING") == "YES"
            or os.getenv("AT_V2_AUTOMATIC_LINKED_RECONCILIATION") != "YES"):
        return
    import automatic_mileage_source_recovery_v2 as auto
    import automatic_mileage_holding_v2 as holding
    import mileage_audit_confirmation_v2 as review
    from trucky_linked_allocation_v2 import activation_allowed
    from unified_production_mileage_gate_v2 import read_only_database_fingerprint
    if not activation_allowed():
        return
    async with db_pool.acquire() as conn:
        actual = await read_only_database_fingerprint(conn)
        if actual != os.getenv("AT_V2_LINKED_MILEAGE_DATABASE_SHA256"):
            print("AUTO TB REPLAY: database identity not approved",flush=True)
            return
        rows = await conn.fetch("""
            SELECT h.provider_job_id,h.provider_account_id,h.evidence
            FROM pending_provider_job_history_v2 h
            WHERE h.provider='trucksbook' AND h.source_kind='verified_webhook_source'
              AND h.provider_account_id IS NOT NULL
              AND NOT EXISTS(SELECT 1 FROM processed_jobs p WHERE p.job_id=h.provider_job_id)
              AND NOT EXISTS(SELECT 1 FROM pending_provider_job_history_v2 other
                WHERE other.provider='trucksbook' AND other.provider_job_id=h.provider_job_id
                  AND (other.provider_account_id IS DISTINCT FROM h.provider_account_id
                       OR other.evidence->>'distance' IS DISTINCT FROM h.evidence->>'distance'
                       OR other.evidence->>'unit' IS DISTINCT FROM h.evidence->>'unit'
                       OR other.evidence->>'stats_type' IS DISTINCT FROM h.evidence->>'stats_type'))
            ORDER BY h.first_received_at DESC,h.provider_job_id
            LIMIT 2000
        """)
    # Different evidence versions or ownership accounts for one job are a hold.
    from collections import defaultdict, Counter
    versions = defaultdict(list)
    for row in rows:
        versions[row["provider_job_id"]].append(row)
    credited = 0
    unresolved = 0
    reasons = Counter()
    affected_users = {}
    queued = {}
    company_membership_reports = {}
    for job_id, group in versions.items():
        if len(group) != 1 or not auto.trusted_account_id(group[0]["provider_account_id"]):
            unresolved += 1
            reasons['unverified_or_conflicting_source'] += 1
            queued[job_id]=(None,None,'unknown',None,'source_conflict')
            continue
        row = group[0]
        evidence = json.loads(row["evidence"]) if isinstance(row["evidence"],str) else row["evidence"]
        if (not isinstance(evidence,dict) or evidence.get("unit") != "mi"
                or not is_real_statistics(evidence.get("stats_type"))
                or type(evidence.get("distance")) is not int or evidence["distance"] <= 0):
            unresolved += 1
            reasons['unsupported_or_invalid_source'] += 1
            queued[job_id]=(row["provider_account_id"],None,'unknown',None,'invalid_source')
            continue
        account = row["provider_account_id"]
        async with db_pool.acquire() as conn:
            owners = await conn.fetch("""
                SELECT d.discord_user_id
                FROM driver_links d
                WHERE d.trucksbook_user_id::text=$1
                  AND d.trucksbook_name <> ('__unlinked_driver_'||d.discord_user_id::text||'__')
                UNION
                SELECT l.discord_user_id FROM unified_provider_links l
                JOIN unified_driver_profiles p USING(discord_user_id)
                WHERE l.provider='trucksbook' AND l.provider_account_id=$1
                  AND l.verified_at IS NOT NULL AND p.status='active'
                UNION
                SELECT c.discord_user_id FROM unified_provider_claims c
                LEFT JOIN unified_provider_links l
                  ON l.discord_user_id=c.discord_user_id
                 AND l.provider=c.provider
                 AND l.provider_account_id=c.provider_account_id
                JOIN unified_driver_profiles p
                  ON p.discord_user_id=c.discord_user_id
                WHERE c.provider='trucksbook' AND c.provider_account_id=$1
                  AND c.status='approved'
                  AND c.ownership_confirmed=TRUE
                  AND c.membership_confirmed=TRUE
                  AND c.ownership_evidence_kind='trucksbook_staff_reviewed_profile_steam_mapping'
                  AND c.reviewed_at IS NOT NULL AND c.reviewed_by IS NOT NULL
                  AND (l.verified_at IS NOT NULL OR l.discord_user_id IS NULL)
                  AND p.status='active'
                  AND NOT EXISTS (
                    SELECT 1 FROM driver_links d
                    WHERE d.discord_user_id=c.discord_user_id
                      AND d.trucksbook_user_id IS NOT NULL
                      AND d.trucksbook_user_id::text<>$1)
                  AND NOT EXISTS (
                    SELECT 1 FROM unified_provider_links other
                    WHERE other.provider='trucksbook'
                      AND other.provider_account_id=$1
                      AND other.discord_user_id<>c.discord_user_id)
                UNION
                SELECT d.discord_user_id FROM driver_links d
                JOIN driver_verifications v USING(discord_user_id)
                WHERE v.trucksbook_user_id::text=$1
                  AND v.status='completed' AND v.completed_at IS NOT NULL
                  AND NOT COALESCE((to_jsonb(v)->>'staff_step5_bypass')::boolean,false)
                  AND d.trucksbook_user_id IS NULL
                  AND LEFT(d.trucksbook_name,18)<>'__unlinked_driver_'
                  AND NOT EXISTS(SELECT 1 FROM unified_driver_profiles p
                    WHERE p.discord_user_id=d.discord_user_id AND p.status='suspended')
                  AND NOT EXISTS(SELECT 1 FROM driver_links other
                    WHERE other.trucksbook_user_id::text=$1)
                  AND NOT EXISTS(SELECT 1 FROM unified_provider_links l
                    WHERE l.provider='trucksbook'
                      AND ((l.discord_user_id=d.discord_user_id AND l.provider_account_id<>$1)
                        OR (l.discord_user_id<>d.discord_user_id AND l.provider_account_id=$1)))
            """, account)
            from completed_onboarding_tb_credit import completed_owner
            assigned_owner = await completed_owner(conn, account=account)
            company_assignment = False
            if assigned_owner is not None:
                assigned_id = int(assigned_owner["discord_user_id"])
                if not owners:
                    owners = [{"discord_user_id": assigned_id}]
                    company_assignment = True
                elif any(int(owner["discord_user_id"]) != assigned_id for owner in owners):
                    owners = []
            if len(owners) != 1:
                unresolved += 1
                reasons['provider_link_not_verified'] += 1
                queued[job_id]=(account,None,'real',evidence['distance'],'unverified_owner')
                continue
            user = int(owners[0]["discord_user_id"])
            if not await account_unlink.has_valid_tracking_link(conn,user):
                unresolved += 1
                reasons['inactive_driver'] += 1
                queued[job_id]=(account,user,'real',evidence['distance'],'inactive_driver')
                continue
            if not await review.audit_account_matches(conn,dict(
                    discord_user_id=user, source_provider_account_id=account)):
                unresolved += 1
                reasons['source_account_disagrees'] += 1
                queued[job_id]=(account,None,'real',evidence['distance'],'source_account_disagrees')
                continue
            baseline = await conn.fetchval("""
                SELECT snapshotted_at FROM unified_v2_production_mileage_baselines
                WHERE discord_user_id=$1
            """, user)
        # Current A&T membership on either tracker is necessary before credit.
        # A departed driver keeps the same durable pending source job.
        report = driver_membership_snapshot_v2.get(user)
        current_member = (report is not None
                          and report.get("discord") == "In server"
                          and report.get("company") == "Active company driver")
        if company_assignment:
            # Company-approved routing is never provider ownership proof.
            # Require a fresh lookup of this exact account, even if the
            # driver's other tracking account is an active member.
            # Do not wait for the periodic membership snapshot after startup.
            # Confirm Discord membership directly once per driver per pass.
            if user not in company_membership_reports:
                refreshed = dict(report or {})
                home_guild = bot.get_guild(GUILD_ID)
                member = home_guild.get_member(user) if home_guild else None
                if member is None and home_guild is not None:
                    try:
                        member = await home_guild.fetch_member(user)
                    except discord.HTTPException:
                        member = None
                refreshed["discord"] = "In server" if member is not None and not member.bot else "Not confirmed"
                company_membership_reports[user] = refreshed
            current_member = await verify_current_trucksbook_recovery_membership(
                account, company_membership_reports[user])
        elif not current_member:
            # The periodic membership snapshot may be up to six hours old.
            # A fresh positive check against the EXACT independently verified
            # TrucksBook account can safely release a now-active driver.
            current_member = await verify_current_trucksbook_recovery_membership(
                account, report)
        if not current_member:
            unresolved += 1
            reasons['company_membership_unconfirmed'] += 1
            queued[job_id]=(account,user,'real',evidence['distance'],
                            'company_membership_unconfirmed')
            continue
        historical_backfill_source = None
        if not auto.valid_replay_window(evidence,baseline):
            # For a TrucksBook-only driver with no unexplained old balance,
            # old verified webhook jobs are provably missing from recorded
            # processed_jobs. Recheck this condition under writer lock below.
            async with db_pool.acquire() as conn:
                accounted = await auto.safely_restore_accounted_trucksbook_history(
                    conn,user,evidence,evidence['distance'])
            if accounted:
                historical_backfill_source = evidence
            else:
                unresolved += 1
                reasons['historical_balance_cutoff_or_time_missing'] += 1
                queued[job_id]=(account,user,'real',evidence['distance'],
                                'historical_balance_cutoff_or_time_missing')
                continue
        name = evidence.get("candidate_driver_label") or "A&T Driver"
        result = await record_real_job(
            job_id,name,user,evidence["distance"],
            historical_backfill_source=historical_backfill_source,
            historical_provider_account_id=account)
        if result and result.get("status") == "added":
            credited += 1
            # Defer Discord API updates until the batch has settled. Several
            # jobs for one driver must not PATCH the same leaderboard repeatedly.
            affected_users[user] = name
            queued[job_id]=(account,user,'real',evidence['distance'],'credited')
            if credited >= 50:
                break
        elif result and result.get("status") not in ("duplicate",):
            unresolved += 1
            reason=result.get('status','source_replay_pending')
            reasons[reason] += 1
            queued[job_id]=(account,user,'real',evidence['distance'],reason)
        elif result and result.get("status") == "duplicate":
            queued[job_id]=(account,user,'real',evidence['distance'],'credited')
        else:
            unresolved += 1
            reasons['source_replay_pending'] += 1
            queued[job_id]=(account,user,'real',evidence['distance'],'source_replay_pending')
    # The holding area cannot award mileage; it only records what the
    # verified ledger/replay worker decided. A later link or membership check
    # reevaluates these rows without any owner command.
    async with db_pool.acquire() as conn:
        for item_job_id,(account,driver,kind,miles,reason) in queued.items():
            await holding.store_state(conn,'trucksbook',item_job_id,account,
                    driver_id=driver,mileage_type=kind,miles=miles,reason=reason)
    guild = bot.get_guild(GUILD_ID)
    if affected_users and guild is not None:
        for user, name in affected_users.items():
            try:
                async with db_pool.acquire() as conn:
                    current = await conn.fetchval(
                        "SELECT real_miles FROM driver_progress WHERE discord_user_id=$1",user)
                await sync_member_progression_role(guild,user,int(current or 0))
                await sync_permanent_system_for_driver(
                    guild,user,name,int(current or 0),announce=True)
            except Exception as error:
                print(f"AUTO TB CAREER SYNC RETRY: {type(error).__name__}",flush=True)
        try:
            await refresh_driver_leaderboard(guild)
        except Exception as error:
            print(f"AUTO TB LEADERBOARD RETRY: {type(error).__name__}",flush=True)
    if versions:
        print("AUTO TRUCKSBOOK RECOVERY " + json.dumps({
            'candidates':len(versions),'credited':credited,'held':unresolved,
            'affected_drivers':len(affected_users),'held_in_queue':sum(
                1 for value in queued.values() if value[-1]!='credited'),
            'reasons':dict(reasons)},
            sort_keys=True),flush=True)


@tasks.loop(minutes=4)
async def capture_configured_mileage_history():
    """Backfill original tracking messages into source evidence, not mileage.

    Exactly the existing configured channels/webhook IDs are allowed. A cursor
    advances only after all observed messages in its batch are safely stored.
    The Trucky API remains the only source for Trucky Real and Race mileage.
    """
    if db_pool is None or os.getenv("AT_V2_ISOLATED_STAGING") == "YES":
        return
    from automatic_mileage_source_recovery_v2 import SCHEMA as SOURCE_SCHEMA
    from pending_driver_history_v2 import retain_trucksbook_source_observation
    guild = bot.get_guild(GUILD_ID)
    if guild is None:
        return
    async with db_pool.acquire() as conn:
        await conn.execute(SOURCE_SCHEMA)
    scanned = retained = 0
    for channel_id in MILEAGE_AUDIT_CHANNEL_IDS:
        channel = guild.get_channel(channel_id)
        if channel is None or not isinstance(channel,discord.TextChannel):
            continue
        permissions = channel.permissions_for(guild.me)
        if not permissions.view_channel or not permissions.read_message_history:
            continue
        async with db_pool.acquire() as conn:
            cursor = await conn.fetchval("""
                SELECT last_message_id FROM automatic_mileage_channel_cursors_v2
                WHERE guild_id=$1 AND channel_id=$2
            """, guild.id,channel.id)
        options = dict(limit=300,oldest_first=True)
        if cursor:
            options["after"] = discord.Object(id=int(cursor))
        newest = int(cursor or 0)
        try:
            async for message in channel.history(**options):
                for embed in message.embeds:
                    if not audit_source_allowed(message.webhook_id):
                        continue
                    parsed = trucksbook_job_with_channel_game(extract_trucksbook_job_from_embed(embed),channel.id)
                    if (parsed is None or parsed.get("unit") != "mi"
                            or explicit_audit_miles(embed) != parsed.get("accepted_distance")):
                        continue
                    data = embed.to_dict()
                    account = trucksbook_author_user_id(data)
                    if account is None:
                        continue
                    result = await retain_trucksbook_source_observation(
                        db_pool, webhook_id=message.webhook_id,
                        guild_id=guild.id, expected_guild_id=GUILD_ID,
                        configured_webhook_id=os.getenv("TRUCKSBOOK_WEBHOOK_ID","").strip(),
                        configured_webhook_ids=os.getenv("TRUCKSBOOK_HISTORY_WEBHOOK_IDS","").strip(),
                        parsed_job=parsed,observed_account_id=account,
                        source_message_at=message.created_at,
                        driver_label=(data.get("author") or {}).get("name"))
                    retained += int(result.get("status") == "evidence_retained")
                scanned += 1
                newest = max(newest,message.id)
        except (discord.HTTPException,discord.Forbidden) as error:
            print(f"AUTO MILEAGE SOURCE SKIPPED {channel.id}: {type(error).__name__}",flush=True)
            continue
        except Exception as error:
            print(f"AUTO MILEAGE SOURCE RETRY {channel.id}: {type(error).__name__}",flush=True)
            continue
        if newest > int(cursor or 0):
            async with db_pool.acquire() as conn:
                await conn.execute("""
                    INSERT INTO automatic_mileage_channel_cursors_v2
                      (guild_id,channel_id,last_message_id)
                    VALUES($1,$2,$3)
                    ON CONFLICT(guild_id,channel_id) DO UPDATE SET
                      last_message_id=GREATEST(automatic_mileage_channel_cursors_v2.last_message_id,EXCLUDED.last_message_id),
                      updated_at=NOW()
                """,guild.id,channel.id,newest)
    if scanned:
        print(f"AUTO MILEAGE HISTORY: {scanned} messages inspected; "
              f"{retained} verified job observations retained.",flush=True)


@tasks.loop(seconds=60)
async def ingest_trucky_company_jobs():
    """Poll the existing authenticated API; never awards from tracker messages."""
    if (db_pool is None or os.getenv('AT_V2_ISOLATED_STAGING') == 'YES'
            or os.getenv('AT_V2_TRUCKY_API_INGEST_ENABLED') != 'YES'):
        return
    import trucky_jobs_api_v2
    try:
        result = await trucky_jobs_api_v2.ingest_authenticated_completed_jobs(db_pool)
        import json
        print('TRUCKY_API_INGEST ' + json.dumps(result,sort_keys=True),flush=True)
        if os.getenv('AT_V2_PENDING_HISTORY_ENABLED') == 'YES':
            sweep = await trucky_jobs_api_v2.sweep_saved_trucky_history(db_pool)
            print('TRUCKY_HISTORY_SWEEP ' + json.dumps(sweep,sort_keys=True),flush=True)
        try:
            from trucky_linked_allocation_v2 import allocate_saved_linked_history
            from repair_registered_provider_links_v2 import repair_approved_provider_links
            repair = await repair_approved_provider_links(db_pool)
            if repair["repaired"] or repair["conflicts"] or repair.get("trucksbook_source_account_diagnostics"):
                print("REGISTERED PROVIDER LINK REPAIR " +
                      json.dumps(repair,sort_keys=True),flush=True)
            import completed_onboarding_tb_credit as onboarding_credit
            guild = bot.get_guild(GUILD_ID)
            if onboarding_credit.enabled() and guild is not None:
                try:
                    restored = await onboarding_credit.restore_confirmation_receipts(
                        db_pool, guild.get_channel(VERIFICATION_LOG_CHANNEL_ID), bot.user.id)
                    if restored:
                        print(f"ONBOARDING CONFIRMATION RECEIPTS RESTORED: {restored}",flush=True)
                except Exception as error:
                    print(f"ONBOARDING CONFIRMATION RECEIPTS RETRY: {type(error).__name__}",flush=True)
            await replay_saved_trucksbook_jobs()
            diagnostic_account = os.getenv("AT_V2_MILEAGE_DIAGNOSTIC_ACCOUNT", "")
            if onboarding_credit.enabled() and re.fullmatch(r"[1-9][0-9]{0,18}", diagnostic_account):
                try:
                    async with db_pool.acquire() as conn:
                        report = await onboarding_credit.recovery_report(conn, diagnostic_account)
                    print("POST RECOVERY ACCOUNT " + json.dumps(report,sort_keys=True,default=str),flush=True)
                except Exception as error:
                    print(f"POST RECOVERY ACCOUNT RETRY: {type(error).__name__}",flush=True)
            # Eligibility is membership on either A&T tracker, tied to the
            # same Discord driver. A names-only match cannot release a job.
            alternate_members = frozenset(int(uid) for uid, status
                in driver_membership_snapshot_v2.items()
                if status.get("trucksbook") == "member"
                   and status.get("discord") == "In server")
            linked_credits = await allocate_saved_linked_history(
                db_pool, alternate_member_ids=alternate_members)
            # A deploy that omits the exact approved release SHA must stay
            # fail-closed, but a silent stop was indistinguishable from zero
            # eligible jobs. Log non-sensitive blocker codes as well as awards.
            print('TRUCKY LINKED ALLOCATION ' + json.dumps(linked_credits,sort_keys=True),flush=True)
            guild = bot.get_guild(GUILD_ID)
            if guild is not None and os.getenv("AT_V2_MILEAGE_DIAGNOSTIC_DRIVERS"):
                try:
                    from selected_mileage_diagnostics import report_selected_drivers
                    await report_selected_drivers(db_pool, guild)
                except Exception as error:
                    print(f"SELECTED MILEAGE AUDIT RETRY: {type(error).__name__}",flush=True)
            if guild is not None and linked_credits['status'] == 'linked_history_processed':
                await reconcile_linked_trucky_career_records(guild)
                await deliver_automatic_linked_progression(guild)
        except Exception as error:
            print(f'TRUCKY LINKED ALLOCATION RETRY PENDING: {type(error).__name__}',flush=True)
        try:
            import unified_production_ledger_adapter_v2 as ledger
            approved = ledger.read_approved_mileage_preflight()
            if approved is not None:
                credits = await ledger.process_approved_mileage_batch(db_pool,runtime=approved)
                print('V2 MILEAGE BATCH ' + json.dumps(credits,sort_keys=True),flush=True)
        except Exception as error:
            print(f'V2 MILEAGE BATCH RETRY PENDING: {type(error).__name__}',flush=True)
    except Exception as error:
        print(f'TRUCKY_API_INGEST RETRY PENDING: {type(error).__name__}',flush=True)


@tasks.loop(seconds=30)
async def deliver_v2_progression():
    """Recover pending V2 role deliveries only behind the full activation gate."""
    if db_pool is None or os.getenv('AT_V2_ISOLATED_STAGING') == 'YES':
        return
    import unified_production_ledger_adapter_v2 as ledger
    try:
        runtime = ledger.read_approved_progression_preflight()
        if runtime is None:
            return
        result = await ledger.deliver_pending_progression(db_pool, apply_verified_v2_progression,
            runtime=runtime)
        if result['status'] == 'activation_blocked':
            print('V2 PROGRESSION BLOCKED: ' + ','.join(result['blockers']), flush=True)
    except Exception as error:
        print(f'V2 PROGRESSION RETRY PENDING: {type(error).__name__}', flush=True)


@tasks.loop(minutes=5)
async def publish_website_totals():
    if db_pool is None:
        return
    try:
        import website_company_bridge
        await website_company_bridge.publish(db_pool,bot.get_guild(GUILD_ID),
            fetch_driver_profile_stats,driver_membership_snapshot_v2,career_builder=build_hub_career)
    except Exception as error:
        print(f'WEBSITE COMPANY TOTALS RETRY: {type(error).__name__}: {error}',flush=True)


@publish_website_totals.before_loop
async def before_website_totals():
    await bot.wait_until_ready()


@tasks.loop(count=1)
async def audit_zero_mile_driver_sources_once():
    """One-shot read-only proof of account IDs behind zero-mile cards."""
    if db_pool is None or os.getenv("AT_V2_ISOLATED_STAGING") == "YES":
        return
    import driver_mileage_diagnostics_v2
    try:
        async with db_pool.acquire() as conn:
            rows = await driver_mileage_diagnostics_v2.scan_zero_mile_driver_sources(
                conn,include_credited=True)
        print("LINKED DRIVER SOURCE SNAPSHOT " + json.dumps(
            {'drivers':len(rows),'accounts':rows},sort_keys=True,default=str),flush=True)
    except Exception as error:
        print(f"LINKED DRIVER SOURCE SNAPSHOT RETRY: {type(error).__name__}",
              flush=True)


@audit_zero_mile_driver_sources_once.before_loop
async def before_zero_mile_driver_sources_once():
    await bot.wait_until_ready()


@bot.event
async def on_ready():
    global db_pool, unified_schema_ready, staging_trucky_probe_ran

    if not rotate_bot_status.is_running():
        rotate_bot_status.start()

    isolated_staging = os.getenv("AT_V2_ISOLATED_STAGING") == "YES"
    if isolated_staging:
        if len(bot.guilds) != 1 or bot.guilds[0].id != GUILD_ID:
            raise RuntimeError("Staging bot must belong only to the configured test guild")
        if bot.user is not None:
            print(
                f"STAGING BOT IDENTITY bot_id={bot.user.id} guild_id={GUILD_ID}",
                flush=True,
            )

    if db_pool is None:
        try:
            await setup_database()
            await trucky_linking.install_schema(db_pool)
            await unified_driver_profiles.install_schema(db_pool)
            if os.getenv("AT_V2_PENDING_HISTORY_ENABLED") == "YES":
                import pending_driver_history_v2
                await pending_driver_history_v2.install_schema(db_pool)
            if not isolated_staging:
                import automatic_mileage_holding_v2
                async with db_pool.acquire() as conn:
                    await conn.execute(automatic_mileage_holding_v2.SCHEMA)
            if isolated_staging:
                import unified_staging_shadow_receipts_v2
                await unified_staging_shadow_receipts_v2.install_schema(db_pool)
            else:
                await unified_driver_profiles.backfill_trucksbook_profiles(db_pool)
            unified_schema_ready = True
        except Exception as error:
            print(
                f"DATABASE ERROR: {error}"
            )

    if db_pool is not None and unified_schema_ready:
        await start_public_integrations()
        if not isolated_staging and not publish_website_totals.is_running():
            publish_website_totals.start()
        if not monitor_driver_memberships_v2.is_running():
            monitor_driver_memberships_v2.start()
        if (not isolated_staging and os.getenv('AT_V2_TRUCKY_API_INGEST_ENABLED') == 'YES'
                and not ingest_trucky_company_jobs.is_running()):
            ingest_trucky_company_jobs.start()
        if not isolated_staging and not capture_configured_mileage_history.is_running():
            capture_configured_mileage_history.start()
        if not isolated_staging and not audit_zero_mile_driver_sources_once.is_running():
            audit_zero_mile_driver_sources_once.start()
        if (not isolated_staging and os.getenv('AT_V2_PROGRESSION_ENABLED') == 'YES'
                and not deliver_v2_progression.is_running()):
            deliver_v2_progression.start()

    if isolated_staging:
        import trucky_jobs_probe_v2
        if trucky_jobs_probe_v2.should_run_staging_probe(
            is_staging=True,
            enabled=os.getenv("AT_V2_TRUCKY_SCHEMA_PROBE_ON_START"),
            already_ran=staging_trucky_probe_ran,
        ):
            # Mark before awaiting so Discord reconnects cannot repeat the live
            # read-only API diagnostic within this process.
            staging_trucky_probe_ran = True
            try:
                await trucky_jobs_probe_v2.main()
            except SystemExit:
                print("STAGING TRUCKY SCHEMA PROBE STOPPED", flush=True)
            except Exception as error:
                print(
                    "STAGING TRUCKY SCHEMA PROBE ERROR: "
                    f"{type(error).__name__}",
                    flush=True,
                )
        try:
            await sync_staging_registration_commands()
        except Exception as error:
            print(f"STAGING REGISTRATION COMMAND SYNC FAILED: {type(error).__name__}", flush=True)
        print("STAGING SAFE MODE: historical role sync and leaderboard startup disabled")
        return

    print("--------------------------------")
    print("A&T Transport LTD Bot")
    print(f"Logged in as: {bot.user}")
    print(f"Bot ID: {bot.user.id}")
    print("--------------------------------")

    if db_pool is not None and not cleanup_onboarding_logo_previews.is_running():
        cleanup_onboarding_logo_previews.start()
    if db_pool is not None and not assign_driver_card_trucks.is_running():
        assign_driver_card_trucks.start()
    if db_pool is not None and not refresh_card_account_names.is_running():
        refresh_card_account_names.start()
    if db_pool is not None and not sync_race_careers.is_running():
        sync_race_careers.start()

    guild = bot.get_guild(
        GUILD_ID
    )

    if guild is None:
        print(
            "ERROR: A&T Transport LTD server "
            "could not be found."
        )
    else:
        print(
            f"Connected Server: "
            f"{guild.name}"
        )

        role_inventory=tachograph.company_role_inventory(guild.roles)
        recognised=[t for t in tachograph.MAIN_COMPANY_TITLE_LABELS if t in role_inventory]
        missing=[t for t in tachograph.MAIN_COMPANY_TITLE_LABELS if t not in role_inventory]
        print("A&T STAFF TITLE INVENTORY: recognised="+", ".join(recognised)+"; unmatched="+(", ".join(missing) or "none"),flush=True)
        if missing:
            # Only role-name metadata, no membership list or IDs. Helps catch
            # unusual Discord role spellings without guessing a staff title.
            candidate_names=sorted({tachograph._company_job_name(r.name) for r in guild.roles
                if not tachograph.company_role_inventory([r]) and any(w in tachograph._company_job_name(r.name).split()
                    for w in ("manager","management","recruitment","recruiter","event","events","dispatch","transport","media","owner","night","nights","hr"))})
            print("A&T STAFF UNMATCHED ROLE CANDIDATES: "+", ".join(candidate_names),flush=True)
        print(
            "Checking A&T progression roles..."
        )

        all_roles_found = True

        for (
            miles,
            role_id,
            role_name,
        ) in PROGRESSION_ROLES:
            role = guild.get_role(
                role_id
            )

            if role:
                print(
                    f"OK: {role_name} "
                    f"({miles:,}+ miles)"
                )
            else:
                all_roles_found = False

                print(
                    "ERROR: Could not find role: "
                    f"{role_name}"
                )

        print("--------------------------------")

        if (
            db_pool is not None
            and all_roles_found
        ):
            await sync_all_driver_roles(
                guild
            )
        else:
            print(
                "Automatic role sync skipped."
            )

        if db_pool is not None:
            await silent_historical_permanent_sync(guild)
            try:
                await maintain_driver_leaderboard()
            except Exception as error:
                print(f"LEADERBOARD STARTUP ERROR: {error}")

            if not leaderboard_rollover_task.is_running():
                leaderboard_rollover_task.start()

        check_onboarding_configuration(
            guild
        )
        if recruitment_ticket_bridge.enabled():
            try:
                panel_channel=guild.get_channel(recruitment_ticket_bridge.PANEL_CHANNEL)
                category=guild.get_channel(VERIFICATION_CATEGORY_ID)
                source_present=False
                if panel_channel:
                    async for panel_message in panel_channel.history(limit=15):
                        if panel_message.author.bot and panel_message.author.id==recruitment_ticket_bridge.sender_id() and panel_message.webhook_id is None:
                            source_present=True;break
                print(f"RECRUITMENT TICKET CONFIG: panel={'confirmed' if source_present else 'source_unconfirmed'} category={'found' if category else 'missing'}",flush=True)
            except Exception as error:
                print("RECRUITMENT TICKET CONFIG CHECK FAILED: %s" % type(error).__name__,flush=True)

        try:
            await sync_all_role_category_dividers(guild)
        except Exception as error:
            print(f"ROLE DIVIDER STARTUP SYNC ERROR: {error}")

    if not retry_application_commands.is_running():
        retry_application_commands.start()


application_commands_synced = False


@tasks.loop(minutes=1)
async def retry_application_commands():
    global application_commands_synced
    if application_commands_synced or os.getenv("AT_V2_ISOLATED_STAGING") == "YES":
        return
    commands_to_keep = bot.tree.get_commands()
    try:
        home = discord.Object(id=GUILD_ID)
        bot.tree.copy_global_to(guild=home)
        synced = await bot.tree.sync(guild=home)
        # Delete global duplicates without losing definitions on reconnect/retry.
        try:
            bot.tree.clear_commands(guild=None)
            await bot.tree.sync()
        finally:
            for command in commands_to_keep:
                bot.tree.add_command(command, override=True)
        application_commands_synced = True
        print("SLASH COMMANDS READY: " + ", ".join(command.name for command in synced), flush=True)
    except Exception as error:
        print(f"SLASH COMMAND RETRY: {type(error).__name__}: {error}", flush=True)


@retry_application_commands.before_loop
async def before_application_command_retry():
    await bot.wait_until_ready()


@bot.event
async def on_member_join(member):
    """Reset server access on every human join, preserving saved career records."""
    if member.guild.id != GUILD_ID or os.getenv("AT_V2_ISOLATED_STAGING") == "YES":
        return
    if getattr(bot, "_welcome_v2_installed", False):
        await welcome_access_system.on_member_join(member)


async def restore_returning_driver_after_verify(member):
    """Restore earned career roles only after server verification."""
    if welcome_access_system.is_restricted(member):
        return
    if member.guild.id != GUILD_ID or db_pool is None:
        return
    async with db_pool.acquire() as connection:
        row = await connection.fetchrow(
            """
            SELECT trucksbook_name, real_miles
            FROM driver_progress
            WHERE discord_user_id = $1;
            """,
            member.id,
        )
    if row is None:
        return
    try:
        await sync_permanent_system_for_driver(
            member.guild,
            member.id,
            row["trucksbook_name"],
            int(row["real_miles"]),
            announce=False,
        )
        await sync_member_progression_role(
            member.guild, member.id, int(row["real_miles"])
        )
    except Exception as error:
        print(f"RETURNING DRIVER SYNC ERROR: {member.id}: {error}")
    try:
        await refresh_driver_leaderboard(member.guild)
    except Exception as error:
        print(f"LEADERBOARD MEMBER-JOIN REFRESH ERROR: {error}")


@bot.event
async def on_member_update(before, after):
    """Keep decorative divider roles aligned with functional roles."""
    if os.getenv("AT_V2_ISOLATED_STAGING") == "YES":
        return
    before_role_ids = {role.id for role in before.roles}
    after_role_ids = {role.id for role in after.roles}
    booster_changed = before.premium_since != after.premium_since
    if getattr(bot, "_welcome_v2_installed", False) and after.guild.id == GUILD_ID:
        try:
            await welcome_access_system.on_member_update(before, after)
        except Exception as error:
            print(f"WELCOME MEMBER UPDATE ERROR: {type(error).__name__}", flush=True)
        if (welcome_access_system.UNVERIFIED_ROLE_ID in before_role_ids
                and welcome_access_system.UNVERIFIED_ROLE_ID not in after_role_ids
                and welcome_access_system.VERIFIED_ROLE_ID in after_role_ids
                and not welcome_access_system.is_restricted(after)):
            await restore_returning_driver_after_verify(after)

    if before_role_ids == after_role_ids and not booster_changed:
        return

    if before_role_ids != after_role_ids and after.guild.id == GUILD_ID and db_pool is not None:
        if tachograph.company_titles(before, GUILD_ID) != tachograph.company_titles(after, GUILD_ID):
            await refresh_member_role_cards(after)

    try:
        await sync_member_role_category_dividers(after)
    except (discord.Forbidden, discord.HTTPException) as error:
        print(f"ROLE DIVIDER MEMBER-UPDATE ERROR: {after.id}: {error}")


@bot.event
async def on_member_remove(member):
    """Retain Hall of Fame history and show the member as a former driver."""
    if os.getenv("AT_V2_ISOLATED_STAGING") == "YES":
        return
    if member.guild.id != GUILD_ID or db_pool is None:
        return
    async with db_pool.acquire() as connection:
        result = await connection.execute(
            """
            UPDATE hall_of_fame
            SET is_active = FALSE, updated_at = NOW()
            WHERE discord_user_id = $1 AND is_active = TRUE;
            """,
            member.id,
        )
    if result != "UPDATE 0":
        await refresh_hall_of_fame_display()
    try:
        await refresh_driver_leaderboard(member.guild)
    except Exception as error:
        print(f"LEADERBOARD MEMBER-REMOVE REFRESH ERROR: {error}")


# --------------------------------------------------
# TRUCKSBOOK WEBHOOK PROCESSING
# --------------------------------------------------

@bot.event
async def on_message(message):
    import os
    staging = os.getenv("AT_V2_ISOLATED_STAGING") == "YES"
    message_guild = getattr(message, "guild", None)
    webhook_id = getattr(message, "webhook_id", None)
    if staging and webhook_id is not None:
        from trucksbook_webhook_auth_v2 import inspect_staging_trucksbook_delivery
        channel_id = getattr(getattr(message, "channel", None), "id", None)
        observed = inspect_staging_trucksbook_delivery(
            webhook_id=webhook_id,
            guild_id=getattr(message_guild, "id", None),
            channel_id=channel_id,
            configured_webhook_id=os.getenv("TRUCKSBOOK_WEBHOOK_ID", "").strip(),
            configured_guild_id=GUILD_ID,
            configured_channel_id=os.getenv("TRUCKSBOOK_STAGING_CHANNEL_ID", "").strip(),
        )
        embeds = getattr(message, "embeds", None) or []
        print(
            "STAGING WEBHOOK OBSERVED "
            f"source={'trucksbook_configured' if observed['source_match'] else 'unmatched'} "
            f"source_match={'yes' if observed['source_match'] else 'no'} "
            f"guild_match={'yes' if observed['guild_match'] else 'no'} "
            f"channel_match={observed['channel_status']} "
            f"embed_count={len(embeds)} "
            f"route={'shadow_receipt' if observed['allowed'] else 'rejected'}",
            flush=True,
        )
    if message_guild is not None and message_guild.id != GUILD_ID:
        return
    if message_guild is None and getattr(message, "webhook_id", None) is None:
        return
    # On arrival, the trusted Ticket Tool opening can trigger ONLY a poster.
    # Secure linking instructions are deliberately deferred until /register passes eligibility.
    if not staging and db_pool is not None and recruitment_ticket_bridge.opening(message):
        try:
            import unified_registration_workflow_v2 as registration
            if not registration.enabled():
                return
            owner=recruitment_ticket_bridge.private_owner(message.channel,GUILD_ID,VERIFICATION_CATEGORY_ID,VERIFICATION_STAFF_ROLE_IDS)
            if owner and not welcome_access_system.is_restricted(owner):
                posted=await recruitment_ticket_bridge.welcome_on_arrival(db_pool,message.channel,owner,onboarding_flow)
                if posted:
                    print("RECRUITMENT TICKET: welcome poster sent; awaiting /register",flush=True)
        except Exception as error:
            print("RECRUITMENT TICKET WELCOME POSTER FAILED: %s" % type(error).__name__,flush=True)
        return
    # Dedicated HaulMP channel: never falls into other provider award paths.
    if webhook_id is not None and not staging:
        import haulmp_delivery_observer
        if haulmp_delivery_observer.channel_enabled(message, GUILD_ID):
            try:
                result = await haulmp_delivery_observer.observe(message, GUILD_ID, db_pool)
                if result == "not_corroborated":
                    print("HAULMP SOURCE DELIVERY: not_corroborated no_credit=yes", flush=True)
            except Exception as error:
                print("HAULMP SOURCE OBSERVER ERROR: %s" % type(error).__name__, flush=True)
            return
    # Staging observation only: no mileage, roles, or production DB writes.
    # Configure the rotated Trucky webhook ID in TRUCKY_TRACKER_WEBHOOK_ID.
    if message.channel.id == 1541473951899852800:
        try:
            from trucky_discord_tracker_v2 import inspect_trucky_message
            expected = os.getenv("TRUCKY_TRACKER_WEBHOOK_ID", "").strip()
            expected_id = int(expected) if expected.isdecimal() else 0
            observed = inspect_trucky_message(
                message, expected_webhook_id=expected_id
            )
            if observed:
                from trucky_observation_quarantine_v2 import quarantine_trucky_observation
                quarantine = quarantine_trucky_observation(
                    observed,
                    discord_message_id=message.id,
                    observed_at=message.created_at,
                )
                print(
                    "TRUCKY QUARANTINED: job=%s miles=%s type=%s status=%s; "
                    "no driver match, database write, or mileage award"
                    % (quarantine["provider_job_id"], quarantine["miles"],
                       quarantine["mileage_type"], quarantine["review_status"])
                )
        except Exception as error:
            print("TRUCKY STAGING OBSERVATION ERROR: %s" % type(error).__name__)
    if message.webhook_id is not None:
        from trucksbook_webhook_auth_v2 import is_authorized_trucksbook_webhook
        if staging:
            allowed = observed["allowed"]
        else:
            allowed = is_authorized_trucksbook_webhook(
                message.webhook_id,
                isolated_staging=False,
                configured_id=os.getenv("TRUCKSBOOK_WEBHOOK_ID", "").strip(),
            )
        if not allowed:
            if staging:
                print(
                    "STAGING TRUCKSBOOK WEBHOOK REJECTED "
                    f"source_match={'yes' if observed['source_match'] else 'no'} "
                    f"guild_match={'yes' if observed['guild_match'] else 'no'} "
                    f"channel_match={observed['channel_status']}",
                    flush=True,
                )
            return
        if staging:
            # Persist a redacted source receipt in staging's isolated database,
            # then stop before every legacy database/role/mileage path.
            embeds = getattr(message, "embeds", None) or []
            parsed = extract_trucksbook_job_from_embed(embeds[0]) if len(embeds) == 1 else None
            if db_pool is None:
                print("STAGING TRUCKSBOOK RECEIPT ERROR: database_unavailable")
                return
            receipt = {"status": "quarantined" if parsed else "malformed",
                       "duplicate": False, "delivery_count": 0}
            try:
                import unified_staging_shadow_receipts_v2
                receipt = await unified_staging_shadow_receipts_v2.record_trucksbook_shadow_receipt(
                    db_pool, message_id=message.id, webhook_id=message.webhook_id,
                    configured_webhook_id=os.getenv("TRUCKSBOOK_WEBHOOK_ID", "").strip(),
                    payload=[embed.to_dict() for embed in embeds], parsed_job=parsed,
                )
            except Exception as error:
                # Fail closed: shadow persistence failure must not fall
                # through into the legacy mileage path.
                print("STAGING TRUCKSBOOK RECEIPT ERROR: %s" % type(error).__name__)
                return
            job_id = parsed["job_id"] if parsed else "unknown"
            distance = parsed["accepted_distance"] if parsed else None
            classification = (
                "real" if parsed and is_real_statistics(parsed["statistics"])
                else "non_real" if parsed and parsed["statistics"]
                else "unknown"
            )
            print(
                "STAGING TRUCKSBOOK QUARANTINED "
                f"job_id={job_id} distance={distance if distance is not None else 'unknown'} "
                f"classification={classification} receipt={receipt['status']} "
                f"duplicate_delivery={str(receipt['duplicate']).lower()} "
                f"delivery_count={receipt.get('delivery_count', 0)} "
                "mileage_awarded=no registration_changed=no roles_changed=no"
            )
            return
    if (not staging and message.webhook_id is not None
            and os.getenv("AT_V2_PENDING_HISTORY_ENABLED") == "YES" and db_pool is not None):
        from pending_driver_history_v2 import retain_trucksbook_source_observation
        for history_embed in message.embeds:
            try:
                history_data = history_embed.to_dict()
                await retain_trucksbook_source_observation(
                    db_pool, webhook_id=message.webhook_id,
                    guild_id=getattr(message_guild, "id", None), expected_guild_id=GUILD_ID,
                    configured_webhook_id=os.getenv("TRUCKSBOOK_WEBHOOK_ID", "").strip(),
                    configured_webhook_ids=os.getenv("TRUCKSBOOK_HISTORY_WEBHOOK_IDS", "").strip(),
                    parsed_job=trucksbook_job_with_channel_game(extract_trucksbook_job_from_embed(history_embed),message.channel.id),
                    observed_account_id=trucksbook_author_user_id(history_data),
                    source_message_at=getattr(message, "created_at", None),
                    driver_label=(history_data.get("author") or {}).get("name"))
            except Exception:
                # Evidence capture must not interrupt the established processor.
                print("PENDING TRUCKSBOOK HISTORY retention_failed", flush=True)
    # In the linked mileage production workflow, new source messages follow
    # the same verified, idempotent allocation path as recovered jobs.
    # Never fall through to the old writer (which accepted name-only links,
    # arbitrary webhook sources and unvalidated distance units). A trusted
    # source is retained above; the approved worker performs all checks.
    if (not staging and message.webhook_id is not None
            and os.getenv("AT_V2_LINKED_TRUCKY_MILEAGE_ENABLED") == "YES"):
        return
    if message.webhook_id is None:
        await bot.process_commands(
            message
        )
        return

    if not message.embeds:
        await bot.process_commands(
            message
        )
        return

    for embed in message.embeds:
        data = embed.to_dict()

        title = (
            data.get("title")
            or ""
        )

        description = (
            data.get("description")
            or ""
        )

        author = (
            data.get("author")
            or {}
        )

        trucksbook_name = (
            author.get("name")
            or ""
        ).strip()

        combined_text = (
            f"{title}\n{description}"
        )

        if (
            "Job delivery #"
            not in combined_text
        ):
            continue

        # ------------------------------------------
        # JOB ID
        # ------------------------------------------

        job_match = re.search(
            r"Job delivery #(\d+)",
            combined_text,
            re.IGNORECASE,
        )

        if not job_match:
            print(
                "TRUCKSBOOK: "
                "Could not find Job ID."
            )
            continue

        job_id = job_match.group(1)

        # ------------------------------------------
        # DETAILS FIELD
        # ------------------------------------------

        details = ""

        for field in (
            data.get("fields")
            or []
        ):
            field_name = (
                field.get("name")
                or ""
            )

            if (
                field_name.strip().lower()
                == "details"
            ):
                details = (
                    field.get("value")
                    or ""
                )
                break

        if not details:
            print(
                f"TRUCKSBOOK JOB {job_id}: "
                "Details field missing."
            )
            continue

        from world_of_trucks_policy_v2 import excluded_trucksbook_details

        if excluded_trucksbook_details(details):
            continue

        statistics = None
        accepted_distance = None

        for line in details.splitlines():
            clean_line = (
                line.replace(
                    "**",
                    "",
                )
                .strip()
            )

            lower_line = (
                clean_line.lower()
            )

            if lower_line.startswith(
                "statistics:"
            ):
                statistics = (
                    clean_line
                    .split(
                        ":",
                        1,
                    )[1]
                    .strip()
                )

            elif lower_line.startswith(
                "accepted distance:"
            ):
                distance_text = (
                    clean_line
                    .split(
                        ":",
                        1,
                    )[1]
                    .strip()
                )

                accepted_distance = (
                    extract_integer(
                        distance_text
                    )
                )

        # ------------------------------------------
        # LOG JOB
        # ------------------------------------------

        print("--------------------------------")
        print(
            f"TRUCKSBOOK JOB: {job_id}"
        )
        print(
            f"Driver: {trucksbook_name}"
        )
        print(
            f"Statistics: {statistics}"
        )
        print(
            "Accepted Distance: "
            f"{accepted_distance}"
        )

        # ------------------------------------------
        # ONLY COUNT REAL JOBS
        # ------------------------------------------

        if (
            not is_real_statistics(statistics) or extract_trucksbook_job_from_embed(embed) is None
        ):
            print(
                "ACTION: Job ignored. "
                "Not Real mileage."
            )
            print("--------------------------------")
            continue

        if (
            accepted_distance is None
            or accepted_distance < 0
        ):
            print(
                "ACTION: Job ignored. "
                "Invalid accepted distance."
            )
            print("--------------------------------")
            continue

        if not trucksbook_name:
            print(
                "ACTION: Job ignored. "
                "Driver name missing."
            )
            print("--------------------------------")
            continue

        # ------------------------------------------
        # FIND DRIVER
        # ------------------------------------------

        discord_user_id = (
            await find_driver_link(
                trucksbook_name,
                trucksbook_author_user_id(data),
            )
        )

        if discord_user_id is None:
            print(
                "ACTION: Job ignored. "
                "No Discord link exists for "
                f"{trucksbook_name}."
            )
            print("--------------------------------")
            continue

        guild = bot.get_guild(
            GUILD_ID
        )

        member = None

        if guild is not None:
            member = guild.get_member(
                discord_user_id
            )

        if member:
            print(
                "MATCHED DISCORD MEMBER: "
                f"{member}"
            )
        else:
            print(
                "MATCHED DISCORD USER ID: "
                f"{discord_user_id}"
            )

        # ------------------------------------------
        # SAVE REAL JOB
        # ------------------------------------------

        try:
            result = await record_real_job(
                job_id=job_id,
                trucksbook_name=(
                    trucksbook_name
                ),
                discord_user_id=(
                    discord_user_id
                ),
                accepted_distance=(
                    accepted_distance
                ),
            )

        except Exception as error:
            print(
                "DATABASE JOB ERROR: "
                f"{error}"
            )
            print("--------------------------------")
            continue

        if result is None:
            print(
                "ACTION: Database unavailable."
            )

        elif (
            result["status"]
            == "duplicate"
        ):
            print(
                "ACTION: Duplicate Job ID. "
                "Mileage was not added again."
            )

        elif (
            result["status"]
            == "added"
        ):
            real_miles = result[
                "real_miles"
            ]

            print(
                "ACTION: Real mileage added."
            )

            print(
                f"NEW A&T TOTAL: "
                f"{real_miles:,} miles"
            )

            # --------------------------------------
            # UPDATE PROGRESSION ROLE
            # --------------------------------------

            if guild is None:
                print(
                    "ROLE ACTION: Server "
                    "unavailable."
                )
            else:
                try:
                    role_result = (
                        await sync_member_progression_role(
                            guild,
                            discord_user_id,
                            real_miles,
                        )
                    )

                    role_status = (
                        role_result["status"]
                    )

                    role_name = (
                        role_result["role_name"]
                    )

                    if (
                        role_status
                        == "updated"
                    ):
                        print(
                            "ROLE ACTION: "
                            f"Updated to "
                            f"{role_name}."
                        )

                    elif (
                        role_status
                        == "correct"
                    ):
                        print(
                            "ROLE ACTION: "
                            f"Already "
                            f"{role_name}."
                        )

                    elif (
                        role_status
                        == "member_missing"
                    ):
                        print(
                            "ROLE ACTION: "
                            "Discord member "
                            "not found."
                        )

                    elif (
                        role_status
                        == "role_missing"
                    ):
                        print(
                            "ROLE ACTION: "
                            f"{role_name} "
                            "was not found."
                        )

                except discord.Forbidden:
                    print(
                        "ROLE ACTION ERROR: "
                        "Bot does not have "
                        "permission to manage "
                        "this member's roles."
                    )

                except discord.HTTPException as error:
                    print(
                        "ROLE ACTION ERROR: "
                        f"{error}"
                    )

            # Permanent achievements and Hall of Fame are intentionally
            # independent from the highest-current-only progression role.
            try:
                await sync_permanent_system_for_driver(
                    guild,
                    discord_user_id,
                    trucksbook_name,
                    real_miles,
                    announce=True,
                )
            except Exception as error:
                print(
                    "PERMANENT ACHIEVEMENT ERROR: Mileage remains saved; "
                    f"{error}"
                )

            # --------------------------------------
            # The milestone worker delivers pending announcements from both providers.
            # --------------------------------------

            try:
                await refresh_driver_leaderboard(guild)
            except Exception as error:
                print(
                    "LEADERBOARD REFRESH ERROR: Mileage remains saved; "
                    f"{error}"
                )

        else:
            print(f"ACTION: TrucksBook job {job_id} held ({result['status']}).")

        print("--------------------------------")

    await bot.process_commands(
        message
    )


# --------------------------------------------------
# MILEAGE AUDIT / REPAIR (ADMINISTRATOR ONLY)
# --------------------------------------------------

def trucksbook_job_with_channel_game(parsed, channel_id):
    """A configured game-specific logbook supplies game provenance."""
    if not isinstance(parsed,dict):
        return parsed
    channel=MILEAGE_AUDIT_CHANNEL_IDS.get(channel_id)
    game={"ets2-logbook":"ETS2","ats-logbook":"ATS"}.get(channel)
    if game and not parsed.get("game"):
        return {**parsed,"game":game}
    return parsed


def extract_trucksbook_job_from_embed(embed):
    """Return audit fields from a TrucksBook delivery embed, if present."""
    data = embed.to_dict()
    combined_text = (
        f"{data.get('title') or ''}\n"
        f"{data.get('description') or ''}"
    )
    job_match = re.search(
        r"Job delivery #(\d+)",
        combined_text,
        re.IGNORECASE,
    )
    if not job_match:
        return None

    details = ""
    for field in data.get("fields") or []:
        if (field.get("name") or "").strip().lower() == "details":
            details = field.get("value") or ""
            break

    # TrucksBook can place From/To in Details, separate named fields,
    # or route/journey fields. Read only explicit labelled values; never
    # guess locations from cargo, titles or delivery descriptions.
    comparison = {}
    comparison_labels = {"from": "origin", "to": "destination", "origin": "origin",
                         "destination": "destination", "departure city": "origin",
                         "source city": "origin", "destination city": "destination",
                         "cargo": "cargo", "game": "game"}
    comparisons = {}
    def observe_route(label, value):
        key = comparison_labels.get(label.strip().lower().rstrip(":"))
        if key and isinstance(value, str) and value.strip():
            # Multiple values for a single endpoint are conflicting evidence.
            cleaned=value.strip()
            if key in ("origin","destination"):
                cleaned=re.sub(r"^:flag_[a-z]{2}:\s*","",cleaned,flags=re.I).strip()
            if cleaned:
                comparisons.setdefault(key, set()).add(cleaned)
    for field in data.get("fields") or []:
        label = (field.get("name") or "").replace("**", "").strip()
        value = field.get("value") or ""
        if label.lower().rstrip(":") in comparison_labels:
            observe_route(label, value.replace("**", ""))
        if label.lower() in ("details", "route", "journey"):
            for route_line in value.splitlines():
                field_label, separator, field_value = route_line.replace("**", "").strip().partition(":")
                if separator:
                    observe_route(field_label, field_value)
    comparison.update({key: next(iter(values)) for key, values in comparisons.items()
                       if len(values) == 1})

    from world_of_trucks_policy_v2 import exceeds_mileage_speed_limit

    statistics = None
    accepted_distance = None
    for line in details.splitlines():
        clean_line = line.replace("**", "").strip()
        lower_line = clean_line.lower()
        label, separator, value = clean_line.partition(":")
        if label.strip().lower() in ("status", "statistics") and any(
            part.strip().casefold() in ("cancelled", "canceled", "unlisted")
            for part in value.split(",")
        ):
            return None
        if label.strip().lower() in ("maximal reached speed", "maximum speed", "max speed"):
            speed = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*(mph|km/h|kph)\s*", value, re.I)
            if speed and exceeds_mileage_speed_limit(speed[1], speed[2].lower()):
                return None
        if lower_line.startswith("statistics:"):
            statistics = clean_line.split(":", 1)[1].strip()
        elif lower_line.startswith("accepted distance:"):
            distance_text = value.strip()
            accepted_distance = extract_integer(distance_text)
            explicit = re.fullmatch(
                r"[0-9]+(?:[ ,][0-9]{3})*\s*(mi|mil|miles|km)", distance_text, re.I,
            )
            if explicit:
                comparison["unit"] = "km" if explicit[1].lower() == "km" else "mi"

    return {
        "job_id": job_match.group(1),
        "statistics": statistics,
        "accepted_distance": accepted_distance,
        **comparison,
    }


@bot.command(name="wotrecover")
@commands.guild_only()
@commands.has_guild_permissions(administrator=True)
@commands.max_concurrency(1, per=commands.BucketType.guild, wait=False)
async def wot_recover(ctx, webhook_id: int, message_limit: int = 1000,
                      confirmation: str = ""):
    """Preview/replay missed Real, WoTr jobs in this channel, once per job ID."""
    if ctx.guild.id != GUILD_ID:
        return
    if db_pool is None:
        await ctx.reply("❌ The database is unavailable.", mention_author=False)
        return
    if not 1 <= message_limit <= 100000 or webhook_id <= 0:
        await ctx.reply("Use a positive TrucksBook webhook ID and a history "
                        "limit from 1 to 100000.", mention_author=False)
        return
    if confirmation not in ("", "CONFIRM"):
        await ctx.reply("Use no confirmation for a preview, or CONFIRM to apply.",
                        mention_author=False)
        return
    apply = confirmation == "CONFIRM"
    await ctx.reply(
        ("🔧 Recovering" if apply else "🔎 Previewing")
        + " missed Real, WoTr jobs in this channel from the specified webhook.",
        mention_author=False,
    )
    jobs = miles = duplicates = unlinked = failed = 0
    seen = set()
    try:
        async for message in ctx.channel.history(
            limit=message_limit, before=ctx.message, oldest_first=False
        ):
            if message.webhook_id != webhook_id or len(message.embeds) != 1:
                continue
            parsed = extract_trucksbook_job_from_embed(message.embeds[0])
            if not parsed or not is_real_statistics(parsed["statistics"]):
                continue
            if "wotr" not in [x.strip().casefold()
                              for x in parsed["statistics"].split(",")]:
                continue
            distance = parsed["accepted_distance"]
            if distance is None or distance <= 0:
                continue
            job_id = parsed["job_id"]
            if job_id in seen:
                continue
            seen.add(job_id)
            async with db_pool.acquire() as connection:
                exists = await connection.fetchval(
                    "SELECT 1 FROM processed_jobs WHERE job_id = $1;", job_id
                )
            if exists:
                duplicates += 1
                continue
            name = (message.embeds[0].to_dict().get("author") or {}).get("name", "")
            if not name.strip() or await find_driver_link(
                name.strip(), trucksbook_author_user_id(message.embeds[0].to_dict())
            ) is None:
                unlinked += 1
                continue
            if apply:
                # Reuse normal atomic insertion, totals, roles and achievements.
                # ON CONFLICT(job_id) protects retries and concurrent live delivery.
                await on_message(message)
                async with db_pool.acquire() as connection:
                    exists = await connection.fetchval(
                        "SELECT 1 FROM processed_jobs WHERE job_id = $1;", job_id
                    )
                if not exists:
                    failed += 1
                    continue
            jobs += 1
            miles += distance
    except (discord.Forbidden, discord.HTTPException) as error:
        await ctx.send("❌ History scan stopped. Check View Channel and Read "
                       "Message History permissions. Retrying is safe.")
        print(f"WOT RECOVERY HISTORY ERROR: {error}")
        return
    await ctx.send(
        ("✅ Recovery complete" if apply else "✅ Preview complete — no mileage changed")
        + f"\nEligible jobs {'processed' if apply else 'found'}: {jobs:,}"
        + f"\nAccepted miles {'submitted for credit' if apply else 'to recover'}: {miles:,}"
        + f"\nAlready recorded: {duplicates:,}"
        + f"\nUnlinked drivers skipped: {unlinked:,}"
        + f"\nFailed jobs: {failed:,}"
        + ("" if apply else f"\nAfter verifying the webhook ID and taking a database "
           f"backup, run `!wotrecover {webhook_id} {message_limit} CONFIRM`."),
        allowed_mentions=discord.AllowedMentions.none(),
    )


async def send_mileage_reconciliation(ctx, source_jobs, metadata):
    """Export evidence only; unallocated totals are not proven import credits."""
    async with db_pool.acquire() as connection:
        async with connection.transaction(isolation="repeatable_read", readonly=True):
            progress = [dict(row) for row in await connection.fetch(
                "SELECT discord_user_id, trucksbook_name, real_miles FROM driver_progress "
                "ORDER BY trucksbook_name"
            )]
            stored = [dict(row) for row in await connection.fetch(
                "SELECT job_id, discord_user_id, trucksbook_name, accepted_distance, "
                "statistics FROM processed_jobs ORDER BY job_id"
            )]
    stored_by_id = {row["job_id"]: row for row in stored}
    drivers = {int(row["discord_user_id"]): dict(row, source_real_miles=0,
               source_jobs=0, stored_real_job_miles=0, absent_source_miles=0)
               for row in progress}
    links = {}
    absent = []
    for job in source_jobs:
        identity = (job["name"], job["provider_id"])
        if identity not in links:
            links[identity] = await find_driver_link(*identity) if job["name"] else None
        user_id = links[identity]
        job["linked_discord_user_id"] = user_id
        job["stored_record"] = stored_by_id.get(job["job_id"])
        if user_id is not None:
            user_id = int(user_id)
            driver = drivers.setdefault(user_id, dict(discord_user_id=user_id,
                trucksbook_name=job["name"], real_miles=0, source_real_miles=0,
                source_jobs=0, stored_real_job_miles=0, absent_source_miles=0))
            driver["source_real_miles"] += job["accepted_distance"]
            driver["source_jobs"] += 1
        if job["stored_record"] is None:
            absent.append(job)
            if user_id is not None:
                drivers[user_id]["absent_source_miles"] += job["accepted_distance"]
    for row in stored:
        user_id = int(row["discord_user_id"])
        if user_id in drivers and is_real_statistics(row["statistics"]):
            drivers[user_id]["stored_real_job_miles"] += int(row["accepted_distance"])
    for driver in drivers.values():
        driver["total_minus_stored_jobs"] = (int(driver["real_miles"])
                                             - driver["stored_real_job_miles"])
        driver["total_minus_scanned_source"] = (int(driver["real_miles"])
                                                - driver["source_real_miles"])
        print("MILEAGE RECONCILIATION DRIVER: " + json.dumps(driver, ensure_ascii=True))
    for job in absent:
        print("MILEAGE RECONCILIATION ABSENT: " + json.dumps(job, ensure_ascii=True))
    report = dict(metadata, generated_at=datetime.now(timezone.utc).isoformat(),
        explanation=("Evidence only. Source contains unique positive-distance Real/Real, WoTr "
                     "jobs from scanned channels. Total minus stored jobs is an unexplained "
                     "balance, NOT proof of a historical import. An absent job may already "
                     "be covered by that balance. Do not apply absent miles automatically. "
                     "Source history and database snapshot were collected at different times."),
        drivers=list(drivers.values()), absent_jobs=absent, source_jobs=source_jobs,
        stored_jobs=stored)
    await ctx.send(
        f"📋 **Mileage reconciliation evidence:** {len(absent):,} absent Real jobs listed. "
        "The attached report includes each driver's current total, stored job miles, "
        "scanned Real miles and unexplained balance. Older missing jobs require import "
        "review; this report does not stage or apply extra mileage.",
        file=discord.File(BytesIO(json.dumps(report, indent=2, ensure_ascii=True).encode()),
                          filename="mileage-reconciliation.json"),
        allowed_mentions=discord.AllowedMentions.none(),
    )


@bot.command(name="heldmiles")
@commands.guild_only()
@commands.has_guild_permissions(manage_guild=True)
@commands.max_concurrency(1, per=commands.BucketType.guild, wait=False)
async def reviewed_held_mileage(ctx, driver: discord.Member, job_id: str, action: str = "PREVIEW"):
    """Approve one retained Trucky job by exact ID; never accept arbitrary mileage."""
    if ctx.guild.id != GUILD_ID or db_pool is None:
        return
    if not account_unlink.allowed(ctx.author, VERIFICATION_STAFF_ROLE_IDS):
        await ctx.reply("Only A&T owners and authorised Management can approve held mileage.",
                        mention_author=False)
        return
    if action.upper() not in ("PREVIEW", "CONFIRM"):
        await ctx.reply("Use !heldmiles @Driver JOB_ID, then !heldmiles @Driver JOB_ID CONFIRM.",
                        mention_author=False)
        return
    import held_mileage_approval_v2 as held
    try:
        if action.upper() == "PREVIEW":
            report = await held.preview(
                db_pool, guild_id=ctx.guild.id, channel_id=ctx.channel.id,
                reviewer_id=ctx.author.id, discord_user_id=driver.id, job_id=job_id)
            readiness = ("Ready for confirmed reconciliation" if report["activation_ready"]
                         else "Production mileage activation has not been approved")
            await ctx.reply(
                f"HELD MILEAGE REVIEW #{report['preview_id']} - NOTHING CREDITED\n"
                f"Driver: {driver.mention}\n"
                f"Trucky job: {report['job_id']}\n"
                f"Authenticated distance: {report['miles']} {report['mileage_type'].title()} Miles\n"
                f"Current hold: {report['held_reason']}\n"
                f"{readiness}.\n"
                "Confirm within 15 minutes in the same channel using:\n"
                f"!heldmiles {driver.mention} {job_id} CONFIRM\n"
                "Final confirmation rechecks verified ownership, membership, job evidence, "
                "existing credits, cross-provider duplication and database identity.",
                allowed_mentions=discord.AllowedMentions.none())
            return
        report = await held.confirm(
            db_pool, guild_id=ctx.guild.id, channel_id=ctx.channel.id,
            reviewer_id=ctx.author.id, discord_user_id=driver.id, job_id=job_id)
    except held.HeldMileageApprovalError as error:
        await ctx.reply(f"No mileage added. {error}", mention_author=False)
        return
    except Exception as error:
        print(f"HELD MILEAGE REVIEW ERROR: {type(error).__name__}", flush=True)
        await ctx.reply("Held-mileage review failed. No unverified credits were approved.",
                        mention_author=False)
        return

    if not report["credited"]:
        await ctx.reply(
            f"Job {job_id} remains held: {report['status']}. "
            "No duplicate or uncertain mileage was granted. Review source identity "
            "and route-comparison evidence before trying again.", mention_author=False)
        return

    # A valid credit commits before Discord API work; Discord outages cannot
    # roll it back. Subsequent re-sync is idempotent.
    role_status = "pending"
    achievements = []
    sync_pending = False
    try:
        rank = await sync_unified_driver_roles(ctx.guild, driver.id)
        role_status = rank.get("status", "pending")
        async with db_pool.acquire() as connection:
            progress = await connection.fetchrow(
                "SELECT trucksbook_name,real_miles FROM driver_progress WHERE discord_user_id=$1",
                driver.id)
        if progress:
            result = await sync_permanent_system_for_driver(
                ctx.guild, driver.id, progress["trucksbook_name"],
                int(progress["real_miles"]), announce=True)
            achievements = [a["name"] for a in result.get("new_achievements", [])]
        await refresh_driver_leaderboard(ctx.guild)
    except Exception as error:
        sync_pending = True
        print(f"HELD MILEAGE CAREER SYNC RETRY PENDING: {type(error).__name__}", flush=True)

    await ctx.reply(
        f"Held job credited: {driver.mention} / Trucky job {job_id}\n"
        f"Credited: {report['miles']} {report['mileage_type'].title()} Miles\n"
        f"Progression role: {role_status}"
        + (f"\nNew achievements: {', '.join(achievements)}" if achievements else "")
        + ("\nMileage was committed but Discord career sync needs retry."
           if sync_pending else ""),
        allowed_mentions=discord.AllowedMentions.none())


@bot.command(name="truckybatchpreview")
@commands.guild_only()
@commands.has_guild_permissions(administrator=True)
@commands.max_concurrency(1, per=commands.BucketType.guild, wait=False)
async def trucky_batch_preview(ctx, driver: discord.Member):
    """Validate an attached historical mileage preview without applying credits."""
    import io
    import json
    from collections import Counter
    from trucky_linked_allocation_v2 import preview_historical_real_batch

    if ctx.guild.id != GUILD_ID or db_pool is None:
        return
    attachments = ctx.message.attachments
    if len(attachments) != 1 or attachments[0].size > 65536:
        await ctx.reply("Attach one historical credit preview JSON file (up to 64 KB).")
        return
    try:
        batch = json.loads(await attachments[0].read())
        candidates = batch["candidates"]
        if not isinstance(candidates, list) or not 1 <= len(candidates) <= 200:
            raise ValueError("Invalid batch size")
        approvals = {}
        for row in candidates:
            job_id, miles = row["provider_job_id"], row["miles"]
            if (row["discord_user_id"] != driver.id
                    or not re.fullmatch(r"[1-9][0-9]{0,19}", job_id)
                    or not re.fullmatch(r"[0-9]{1,6}\.[0-9]{10}", miles)
                    or job_id in approvals):
                raise ValueError("Invalid or duplicate job")
            approvals[job_id] = f"{driver.id}:{job_id}:{miles}"
    except (ValueError, TypeError, KeyError, discord.HTTPException):
        await ctx.reply("Invalid preview file. Check that every job belongs to the selected driver.")
        return
    results = await preview_historical_real_batch(
        db_pool, driver.id, approvals, ",".join(approvals.values()),
    )
    summary = "\n".join(f"{status}: {count}" for status, count in sorted(Counter(results.values()).items()))
    report = io.BytesIO(json.dumps(results, indent=2).encode())
    await ctx.reply(
        f"Read-only Trucky batch preview ({len(results)} jobs)\n{summary}",
        file=discord.File(report, filename="trucky-batch-results.json"),
        allowed_mentions=discord.AllowedMentions.none(),
    )


@bot.command(name="truckylogbookaudit")
@commands.guild_only()
@commands.has_guild_permissions(administrator=True)
@commands.max_concurrency(1, per=commands.BucketType.guild, wait=False)
async def trucky_logbook_audit(ctx):
    """Compare trusted-source logbook IDs with authenticated vault and credit records."""
    if ctx.guild.id != GUILD_ID or db_pool is None:
        return
    from trucky_discord_tracker_v2 import TRACKER_CHANNEL_ID, inspect_trucky_message

    source = os.getenv("TRUCKY_TRACKER_WEBHOOK_ID", "").strip()
    channel = ctx.guild.get_channel(TRACKER_CHANNEL_ID)
    job_ids = None
    if channel is not None and re.fullmatch(r"[1-9][0-9]{0,19}", source):
        observed_ids = set()
        try:
            async for message in channel.history(limit=500):
                observation = inspect_trucky_message(message, expected_webhook_id=int(source))
                if observation:
                    observed_ids.add(observation["provider_job_id"])
        except discord.HTTPException:
            pass  # The authenticated vault remains available if Discord history is unreadable.
        else:
            job_ids = sorted(observed_ids)
    async with db_pool.acquire() as conn:
        async with conn.transaction(readonly=True):
            vault_ids = set(await conn.fetchval("""
                SELECT ARRAY(SELECT DISTINCT provider_job_id
                FROM pending_provider_job_history_v2
                WHERE provider='trucky' AND source_kind='authenticated_api'
                  AND ($1::text[] IS NULL OR provider_job_id=ANY($1::text[])))
            """, job_ids))
            credited_ids = set(await conn.fetchval("""
                SELECT ARRAY(SELECT provider_job_id
                FROM unified_v2_production_credit_ledger
                WHERE provider='trucky' AND ($1::text[] IS NULL OR provider_job_id=ANY($1::text[])))
            """, job_ids))
            vault_status = await conn.fetch("""
                SELECT CASE WHEN COUNT(DISTINCT h.provider_account_id) <> 1 THEN 'conflicting account'
                            WHEN COUNT(DISTINCT l.discord_user_id) = 0 THEN 'waiting for profile link'
                            WHEN COUNT(DISTINCT l.discord_user_id) = 1 THEN
                                CASE WHEN BOOL_OR(COALESCE(history.has_trucksbook, FALSE))
                                    THEN 'linked, TrucksBook history'
                                    ELSE 'linked, no TrucksBook history found' END
                            ELSE 'conflicting profile link' END AS status,
                       h.provider_job_id
                FROM pending_provider_job_history_v2 h
                LEFT JOIN unified_provider_links l
                  ON l.provider=h.provider AND l.provider_account_id=h.provider_account_id
                LEFT JOIN LATERAL (
                    SELECT EXISTS(SELECT 1 FROM unified_provider_links b
                                  WHERE b.discord_user_id=l.discord_user_id AND b.provider='trucksbook')
                        OR EXISTS(SELECT 1 FROM driver_links b WHERE b.discord_user_id=l.discord_user_id)
                        OR EXISTS(SELECT 1 FROM processed_jobs b WHERE b.discord_user_id=l.discord_user_id)
                        AS has_trucksbook
                ) history ON TRUE
                WHERE h.provider='trucky' AND h.source_kind='authenticated_api'
                  AND h.provider_job_id=ANY($1::text[])
                GROUP BY h.provider_job_id
            """, sorted(vault_ids - credited_ids))
            route_pairs = await conn.fetch("""
                SELECT t.provider_job_id AS trucky_job_id, t.discord_user_id,
                       t.delivered_at AS trucky_delivered_at,
                       t.source_payload::text AS trucky_payload,
                       b.provider_job_id AS trucksbook_job_id,
                       b.delivered_at AS trucksbook_delivered_at,
                       b.source_payload::text AS trucksbook_payload,
                       p.accepted_distance AS trucksbook_credited_miles
                FROM unified_provider_job_events t
                JOIN unified_provider_links l ON l.provider='trucky'
                  AND l.provider_account_id=t.provider_account_id
                  AND l.discord_user_id=t.discord_user_id
                JOIN unified_provider_job_events b ON b.provider='trucksbook'
                  AND b.discord_user_id=t.discord_user_id
                  AND b.delivered_at BETWEEN t.delivered_at - INTERVAL '30 minutes'
                                         AND t.delivered_at + INTERVAL '30 minutes'
                JOIN processed_jobs p ON p.job_id=b.provider_job_id
                  AND p.discord_user_id=b.discord_user_id
                  AND LOWER(p.statistics)='real' AND p.accepted_distance>0
                WHERE t.provider='trucky' AND t.provider_job_id=ANY($1::text[])
            """, sorted(vault_ids - credited_ids))
            webhook_pairs = await conn.fetch("""
                SELECT t.provider, t.provider_job_id, t.provider_account_id,
                       t.source_kind, t.evidence, l.discord_user_id,
                       b.provider_job_id AS trucksbook_job_id,
                       b.evidence::text AS trucksbook_evidence,
                       p.accepted_distance AS trucksbook_credited_miles
                FROM pending_provider_job_history_v2 t
                JOIN unified_provider_links l ON l.provider='trucky'
                  AND l.provider_account_id=t.provider_account_id
                JOIN driver_links d ON d.discord_user_id=l.discord_user_id
                JOIN pending_provider_job_history_v2 b ON b.provider='trucksbook'
                  AND b.source_kind='verified_webhook_source'
                  AND b.provider_account_id=d.trucksbook_user_id::text
                  AND b.evidence->>'unit'='mi'
                  AND b.evidence ? 'source_message_at'
                JOIN processed_jobs p ON p.job_id=b.provider_job_id
                  AND p.discord_user_id=l.discord_user_id
                  AND LOWER(p.statistics)='real' AND p.accepted_distance>0
                WHERE t.provider='trucky' AND t.source_kind='authenticated_api'
                  AND t.provider_job_id=ANY($1::text[])
                  AND NOT EXISTS (
                      SELECT 1 FROM pending_provider_job_history_v2 other
                      WHERE other.provider=t.provider AND other.provider_job_id=t.provider_job_id
                        AND other.source_kind=t.source_kind
                        AND other.provider_account_id IS DISTINCT FROM t.provider_account_id
                  )
            """, sorted(vault_ids - credited_ids))
    from trucky_linked_allocation_v2 import vault_webhook_overlap_leads
    from unified_job_matching_v2 import credited_route_overlaps, unique_overlap_winners
    overlaps = credited_route_overlaps(route_pairs)
    webhook_leads = vault_webhook_overlap_leads(webhook_pairs)
    winners = unique_overlap_winners(overlaps)
    trucky_winners = sum(provider == "trucky" for provider, _ in winners.values())
    jobs_with_timed_pairs = {row["trucky_job_id"] for row in route_pairs}
    from collections import Counter
    pending_counts = Counter(row["status"] for row in vault_status)
    pending_lines = "".join(f"\n{status.capitalize()}: {count}" for status, count in sorted(pending_counts.items()))
    audited_ids = vault_ids | credited_ids if job_ids is None else set(job_ids)
    scope = ("Trucky mileage audit (authenticated vault and ledger)"
             if job_ids is None else "Trucky logbook audit (latest 500 messages)")
    await ctx.reply(
        f"{scope}\n"
        f"Distinct completed jobs: {len(audited_ids)}\n"
        f"Already credited: {len(credited_ids)}\n"
        f"In authenticated vault, awaiting credit review: {len(vault_ids - credited_ids)}"
        f"{pending_lines}\n"
        f"Pending jobs with a credited TrucksBook record in the delivery window: {len(jobs_with_timed_pairs)}\n"
        f"Possible overlap with a credited TrucksBook trip: {len(overlaps)}\n"
        f"Jobs outside the available comparison records remain unresolved.\n"
        f"Additional review leads using webhook message time: {len(webhook_leads - overlaps.keys())}\n"
        f"One-to-one review leads: {len(winners)}. Higher eligible mileage preview: "
        f"{trucky_winners} Trucky, {len(winners) - trucky_winners} TrucksBook (including ties).\n"
        f"No authenticated vault or credit record: {len(audited_ids - vault_ids - credited_ids)}",
        allowed_mentions=discord.AllowedMentions.none(),
    )


@bot.command(name="mileagequeue")
@commands.guild_only()
@commands.has_guild_permissions(administrator=True)
@commands.cooldown(1, 20, commands.BucketType.guild)
async def mileage_queue_status(ctx, view: str = "summary"):
    """Compact overview or private evidence reasons; never modifies mileage."""
    if ctx.guild.id != GUILD_ID or db_pool is None:
        return
    import automatic_mileage_holding_v2 as holding
    if view.lower() in ('awards','credited'):
        # The ledger, not a preview or queue status, proves an awarded mile.
        # The query reports newly committed automatic Trucky credits only.
        async with db_pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT mileage_type,COUNT(*)::BIGINT AS jobs,
                       COALESCE(SUM(miles),0) AS miles,
                       COUNT(DISTINCT discord_user_id)::BIGINT AS drivers
                FROM unified_v2_production_credit_ledger
                WHERE provider='trucky'
                  AND canonical_credit_key LIKE 'accepted-link-trucky:%'
                  AND credited_at>=NOW()-INTERVAL '24 hours'
                GROUP BY mileage_type
            """)
        amounts={x['mileage_type']:x for x in rows}
        def line(kind):
            item=amounts.get(kind)
            return (f"**{int(item['jobs']):,} jobs / {item['miles']:,.2f} miles**"
                    if item else "**0 jobs / 0.00 miles**")
        await ctx.reply(
            "✅ **Verified automatic Trucky credits — last 24 hours**\n"
            f"Real: {line('real')}\n"
            f"Race: {line('race')}\n"
            "Only committed ledger credits are counted; pending mileage is excluded. "
            "TrucksBook historical repair credits are separate.",
            mention_author=False,allowed_mentions=discord.AllowedMentions.none()
        )
        return
    if view.lower() in ('details','breakdown'):
        async with db_pool.acquire() as conn:
            reasons = await conn.fetch("""
                SELECT provider,reason_code,state,COUNT(*)::BIGINT AS jobs
                FROM automatic_mileage_holding_v2
                WHERE state<>'credited'
                GROUP BY provider,reason_code,state
                ORDER BY provider,COUNT(*) DESC,reason_code
            """)
        names={
            'account_link_pending':'Account awaiting verified link',
            'unverified_owner':'Unmatched provider account',
            'company_not_member':'A&T membership not confirmed',
            'company_membership_unconfirmed':'A&T membership not confirmed',
            'historical_route_coverage_pending':'Historical route/baseline evidence',
            'race_historical_route_coverage_pending':'Race duplicate evidence',
            'historical_balance_pending':'Historical balance unresolved',
            'route_evidence_pending':'Route/delivery fields incomplete',
            'invalid_or_conflicting_pending':'Invalid/conflicting source versions',
            'multiple_provider_owners':'Multiple account owners',
            'invalid_source':'Invalid provider evidence',
        }
        messages=['**A&T Mileage Queue — reasons for held jobs**']
        for provider,label in (('trucksbook','TrucksBook'),('trucky','Trucky')):
            selected=[x for x in reasons if x['provider']==provider]
            messages.append(f"**{label}: {sum(int(x['jobs']) for x in selected):,} pending/excluded records**")
            for record in selected[:6]:
                reason=record['reason_code']
                caption=names.get(reason,reason.replace('_',' ').capitalize())
                messages.append(f"• {caption}: **{int(record['jobs']):,}**")
            if len(selected)>6:
                messages.append(f"• Other reasons: **{sum(int(x['jobs']) for x in selected[6:]):,}**")
        messages.append("These are recorded jobs, **not approved missing miles**. "
                        "Existing verified jobs are retried automatically; conflicting records "
                        "cannot be credited twice.")
        await ctx.reply("\n".join(messages),
                        mention_author=False,allowed_mentions=discord.AllowedMentions.none())
        return
    if view.lower() not in ('summary',''):
        await ctx.reply("Use `!mileagequeue`, `!mileagequeue details` or `!mileagequeue awards`.",mention_author=False)
        return
    async with db_pool.acquire() as conn:
        rows = await holding.holding_summary(conn)
    by_state={}
    for row in rows:
        by_state[row["state"]]=by_state.get(row["state"],0)+int(row["jobs"])
    waiting_link=by_state.get('awaiting_account_link',0)
    waiting_member=by_state.get('awaiting_company_membership',0)
    evidence=sum(by_state.get(kind,0) for kind in (
        'awaiting_source_evidence','awaiting_duplicate_evidence',
        'awaiting_historical_baseline','provider_conflict'))
    credited=by_state.get('credited',0)
    excluded=by_state.get('excluded',0)
    await ctx.reply(
        "🚛 **A&T Automatic Mileage Queue**\n"
        f"✅ Recorded as credited (old or new): **{credited:,} jobs**\n"
        f"🔗 Waiting for verified account link: **{waiting_link:,}**\n"
        f"👷 Waiting for A&T membership: **{waiting_member:,}**\n"
        f"📋 Waiting for independent source/duplicate evidence: **{evidence:,}**\n"
        f"🚫 Invalid/excluded: **{excluded:,}**\n"
        "Linked, eligible deliveries are retried automatically. No CONFIRM is needed. "
        "The queue stores uncredited jobs until ownership, current A&T membership "
        "and nonduplicate delivery evidence can be established.",
        mention_author=False
    )


@bot.command(name="mileagedriver")
@commands.guild_only()
@commands.has_guild_permissions(administrator=True)
@commands.cooldown(1, 15, commands.BucketType.guild)
async def mileage_driver_diagnostic(ctx, member: discord.Member):
    """Read-only tracking-account and missing-credit diagnosis for one driver."""
    if ctx.guild.id != GUILD_ID or db_pool is None:
        return
    import driver_mileage_diagnostics_v2 as diag
    async with db_pool.acquire() as conn:
        facts=await diag.inspect_driver(conn, member.id)
    accounts=facts.get('tb_accounts') or []
    current=None
    if len(accounts)==1:
        result=await fetch_trucksbook_profile(int(accounts[0]))
        if result.get("success") is True:
            current=(result.get("belongs_to_at") is True)
    report=diag.format_driver_report(member.id,facts,company_confirmed=current)
    await ctx.reply(report,mention_author=False,
                    allowed_mentions=discord.AllowedMentions.none())


@bot.command(name="driveraudit")
@commands.guild_only()
@commands.has_guild_permissions(administrator=True)
@commands.cooldown(1, 15, commands.BucketType.guild)
async def specific_driver_mileage_audit(ctx, driver: discord.Member):
    """Read-only exact provider-ID audit for a missing-mileage driver."""
    if ctx.guild.id != GUILD_ID or db_pool is None:
        return
    user = int(driver.id)
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT
              (SELECT trucksbook_user_id::text FROM driver_links
               WHERE discord_user_id=$1) AS legacy_account,
              (SELECT trucksbook_name FROM driver_links
               WHERE discord_user_id=$1) AS legacy_name,
              (SELECT provider_account_id FROM unified_provider_links
               WHERE provider='trucksbook' AND discord_user_id=$1) AS unified_account,
              (SELECT verified_at FROM unified_provider_links
               WHERE provider='trucksbook' AND discord_user_id=$1) AS unified_verified_at,
              (SELECT provider_account_id FROM unified_provider_links
               WHERE provider='trucky' AND discord_user_id=$1) AS trucky_account,
              COALESCE((SELECT real_miles FROM driver_progress
               WHERE discord_user_id=$1),0) AS real_miles,
              (SELECT COUNT(*) FROM processed_jobs
               WHERE discord_user_id=$1 AND accepted_distance>0
                 AND LOWER(statistics) LIKE 'real%') AS real_jobs
        """,user)
        legacy = row['legacy_account'] if row else None
        unified = row['unified_account'] if row else None
        suspended = (row and row['legacy_name']
                     and row['legacy_name'] == f'__unlinked_driver_{user}__')
        conflict = bool(legacy and unified and str(legacy)!=str(unified))
        account = None if conflict or suspended else str(legacy or unified or '') or None
        source = None
        pending = []
        name_only = 0
        if account:
            source = await conn.fetchrow("""
                SELECT COUNT(DISTINCT h.provider_job_id)::BIGINT AS jobs,
                  COUNT(DISTINCT h.provider_job_id)
                    FILTER (WHERE p.job_id IS NULL)::BIGINT AS unprocessed_jobs
                FROM pending_provider_job_history_v2 h
                LEFT JOIN processed_jobs p ON p.job_id=h.provider_job_id
                WHERE h.provider='trucksbook' AND h.source_kind='verified_webhook_source'
                  AND h.provider_account_id=$1
            """,account)
            pending = await conn.fetch("""
                SELECT reason_code,COUNT(*)::BIGINT AS jobs
                FROM automatic_mileage_holding_v2
                WHERE provider='trucksbook' AND provider_account_id=$1
                  AND state<>'credited'
                GROUP BY reason_code ORDER BY COUNT(*) DESC LIMIT 4
            """,account)
        # A display name is never used to award jobs. Report discrepancies
        # so admins can distinguish a wrong provider ID from no jobs at all.
        if row and row['legacy_name'] and not suspended:
            name_only = await conn.fetchval("""
                SELECT COUNT(DISTINCT provider_job_id)::BIGINT
                FROM pending_provider_job_history_v2
                WHERE provider='trucksbook' AND source_kind='verified_webhook_source'
                  AND LOWER(BTRIM(evidence->>'candidate_driver_label'))=LOWER(BTRIM($1))
                  AND provider_account_id IS DISTINCT FROM $2
            """,row['legacy_name'],account)
    if conflict:
        account_caption = "Conflicting legacy and unified TrucksBook IDs — no automatic assignment"
    elif suspended:
        account_caption = "Previously unlinked — retained jobs cannot be awarded"
    elif account:
        kind = ("unified verified" if row['unified_verified_at'] is not None
                else "legacy numeric link" if legacy else "unverified account reference")
        account_caption = f"`{account}` ({kind})"
    else:
        account_caption = "No saved numeric TrucksBook account ID"
    report = driver_membership_snapshot_v2.get(user) or {}
    lines = [
        f"🚛 **A&T Driver Mileage Check — {discord.utils.escape_markdown(driver.display_name)}**",
        f"TrucksBook account: {account_caption}",
        f"Recorded Real Miles: **{int(row['real_miles'] or 0):,}** | "
        f"Recorded Real Jobs: **{int(row['real_jobs'] or 0):,}**",
        f"Trucky account: **{'linked' if row['trucky_account'] else 'not linked'}**",
        f"A&T membership: **{report.get('company','not checked')}** "
        "(last periodic check)",
    ]
    if account:
        lines.append(
            f"Trusted TrucksBook source jobs matching this exact ID: "
            f"**{int(source['jobs'] or 0):,}** "
            f"({int(source['unprocessed_jobs'] or 0):,} not in processed jobs)"
        )
    if name_only:
        lines.append(
            f"⚠️ **{int(name_only):,} source job(s) match the saved name but NOT the ID.** "
            "These are NOT assigned; names do not prove ownership."
        )
    for reason in pending:
        lines.append(f"• Pending {reason['reason_code'].replace('_',' ')}: "
                     f"**{int(reason['jobs']):,}**")
    if not account:
        lines.append("No history can be paid without a verified numeric account match.")
    elif not source or not source['jobs']:
        lines.append("No trusted delivery records currently match this exact account ID.")
    elif source['unprocessed_jobs']:
        lines.append("Stored uncredited deliveries exist. Automatic recovery retries "
                     "only those passing membership, source and duplicate checks.")
    else:
        lines.append("All retained source jobs for this account appear in processed_jobs; "
                     "check whether the saved Real balance needs a separate ledger audit.")
    await ctx.reply("\n".join(lines),mention_author=False,
                    allowed_mentions=discord.AllowedMentions.none())


@bot.command(name="mileageaudit")
@commands.guild_only()
@commands.has_guild_permissions(administrator=True)
@commands.max_concurrency(1, per=commands.BucketType.guild, wait=False)
async def mileage_audit(ctx, message_limit: str = "0", scope: str = "configured", *, detail: str = ""):
    """Audit configured tracking channels and review approved Real/Trucky corrections."""
    if ctx.guild.id != GUILD_ID:
        return False
    if str(message_limit).upper() == "HELD":
        # Keep one management entry point for pending Trucky jobs. This does
        # not start /register or infer ownership from a Discord tracker name.
        mention = re.fullmatch(r"<@!?([0-9]{1,20})>", scope)
        parts = detail.strip().split()
        if not mention or len(parts) not in (1, 2) or not re.fullmatch(r"[1-9][0-9]{0,19}", parts[0]) or (len(parts) == 2 and parts[1].upper() != "CONFIRM"):
            await ctx.reply(
                "Use `!mileageaudit HELD @Driver JOB_ID` to preview, then "
                "`!mileageaudit HELD @Driver JOB_ID CONFIRM` in this channel.",
                mention_author=False,
            )
            return
        driver_id = int(mention.group(1))
        member = ctx.guild.get_member(driver_id)
        if member is None:
            try:
                member = await ctx.guild.fetch_member(driver_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                await ctx.reply("Driver is not available in this Discord server.", mention_author=False)
                return
        action = "CONFIRM" if len(parts) == 2 else "PREVIEW"
        await ctx.invoke(reviewed_held_mileage, driver=member, job_id=parts[0], action=action)
        return
    if str(message_limit).upper()=='CONFIRM':
        await ctx.invoke(mileage_apply,confirmation='CONFIRM')
        return
    # Full evidence reports are opt-in; the default fits on one mobile screen.
    show_details = str(message_limit).upper() == "DETAILS"
    if show_details:
        message_limit = "0"
    target_driver_id=None
    driver_match=re.fullmatch(r'<@!?([0-9]{1,20})>',str(message_limit))
    if driver_match and int(driver_match[1])>0:
        target_driver_id=int(driver_match[1]);message_limit=0
    try:message_limit=int(message_limit)
    except (ValueError,TypeError):
        await ctx.reply('Use `!mileageaudit` or `!mileageaudit @Driver` to preview, then `!mileageaudit CONFIRM` to approve the reviewed additions.',mention_author=False)
        return
    if db_pool is None:
        await ctx.reply("❌ The database is unavailable.", mention_author=False)
        return
    if message_limit < 0 or message_limit > 100000:
        await ctx.reply(
            "Use `!mileageaudit` for all history or a limit up to 100000.",
            mention_author=False,
        )
        return

    if scope not in ("configured", "all"):
        await ctx.reply("Use `!mileageaudit` for configured tracking channels, "
                        "or `!mileageaudit DETAILS` for the full report.", mention_author=False)
        return
    audit_channels = [channel for channel in ctx.guild.text_channels
                      if scope == "all" or channel.id in MILEAGE_AUDIT_CHANNEL_IDS]
    unavailable_channels = (0 if scope == "all" else len(
        set(MILEAGE_AUDIT_CHANNEL_IDS) - {c.id for c in audit_channels}
    ))
    # Avoid a second multi-message progress post for an ordinary audit.
    # Detailed scanning is still visible in service logs.

    scanned = 0
    matched = 0
    staged = 0
    missing_from_database = 0
    missing_event_jobs_staged = 0
    missing_real_jobs_staged = 0
    historical_real_held_jobs = 0
    historical_real_held_miles = 0
    unlinked_event_jobs = 0
    unresolved_links = []
    seen_jobs = set()
    source_jobs = []
    reviewed_job_ids = set()
    channels_scanned = 0
    channels_skipped = 0
    history_limit = message_limit or None

    for channel in audit_channels:
        bot_member = ctx.guild.me
        permissions = channel.permissions_for(bot_member)
        if not (
            permissions.view_channel
            and permissions.read_message_history
        ):
            channels_skipped += 1
            print(
                "MILEAGE AUDIT SKIPPED CHANNEL: "
                f"#{channel.name} ({channel.id}) — missing permissions."
            )
            continue

        try:
            async for historical_message in channel.history(
                limit=history_limit,
                oldest_first=True,
            ):
                if not audit_source_allowed(historical_message.webhook_id):
                    continue
                for embed in historical_message.embeds:
                    parsed = extract_trucksbook_job_from_embed(embed)
                    if parsed is None:
                        continue
                    if explicit_audit_miles(embed)!=parsed['accepted_distance']:
                        continue
                    scanned += 1
                    if (
                        not is_real_statistics(parsed["statistics"])
                        or parsed["accepted_distance"] is None
                        or parsed["accepted_distance"] <= 0
                    ):
                        continue
                    if parsed["job_id"] in seen_jobs:
                        continue
                    seen_jobs.add(parsed["job_id"])
                    author = embed.to_dict().get("author") or {}
                    source_jobs.append(dict(parsed, name=str(author.get("name") or "").strip(),
                        provider_id=trucksbook_author_user_id(embed.to_dict()),
                        source_channel_id=channel.id, source_message_id=historical_message.id,
                        source_message_at=historical_message.created_at.isoformat(),
                        recovery_window_eligible=historical_message.created_at >= MILEAGE_LINK_RECOVERY_SINCE))

                    async with db_pool.acquire() as connection:
                        recorded = await connection.fetchrow(
                            """
                            SELECT
                                discord_user_id,
                                trucksbook_name,
                                accepted_distance,
                                statistics
                            FROM processed_jobs
                            WHERE job_id = $1;
                            """,
                            parsed["job_id"],
                        )
                        actual = int(parsed["accepted_distance"])
                        repair_kind = "distance_correction"
                        if recorded is None:
                            missing_from_database += 1
                            event_job = "wotr" in [x.strip().casefold() for x in
                                                   parsed["statistics"].split(",")]
                            verified_historical = verified_historical_real_repair(
                                parsed, embed, historical_message)
                            if not event_job and historical_message.created_at < MILEAGE_LINK_RECOVERY_SINCE and not verified_historical:
                                historical_real_held_jobs += 1
                                historical_real_held_miles += actual
                                source_jobs[-1]['hold_reason']='historical_baseline_coverage_required'
                                continue
                            name = ((embed.to_dict().get("author") or {})
                                    .get("name") or "").strip()
                            # Resolve outside the acquired connection: find_driver_link
                            # acquires its own connection and must not nest pool leases.
                        else:
                            if not is_real_statistics(recorded["statistics"]):
                                continue
                            matched += 1
                    if recorded is None:
                        user_id = await find_driver_link(
                            name, trucksbook_author_user_id(embed.to_dict())
                        ) if name else None
                        if verified_historical and not verified_historical_real_repair(
                                parsed, embed, historical_message, user_id):
                            continue
                        if user_id is None:
                            unlinked_event_jobs += 1
                            if len(unresolved_links) < 25:
                                author = embed.to_dict().get("author") or {}
                                unresolved_links.append({
                                    "job_id": parsed["job_id"],
                                    "name": name,
                                    "miles": actual,
                                    "provider_id": trucksbook_author_user_id(embed.to_dict()),
                                    "profile_url": str(author.get("url") or "").split("?", 1)[0].split("#", 1)[0][:200],
                                })
                            continue
                        credited = 0
                        repair_kind = "missing_wotr" if event_job else "missing_real"
                    else:
                        user_id = int(recorded["discord_user_id"])
                        name = recorded["trucksbook_name"]
                        credited = int(recorded["accepted_distance"])
                    if actual <= credited:
                        continue
                    if target_driver_id is not None and int(user_id)!=target_driver_id:
                        continue

                    async with db_pool.acquire() as connection:
                        await connection.execute(
                            """
                            INSERT INTO mileage_repair_candidates (
                                job_id,
                                discord_user_id,
                                trucksbook_name,
                                recorded_distance,
                                actual_distance,
                                missing_distance,
                                source_channel_id,
                                source_message_id,
                                audited_at,
                                repair_kind,
                                source_delivered_at,
                                source_webhook_id,
                                source_provider_account_id
                            )
                            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, NOW(), $9, $10, $11, $12)
                            ON CONFLICT (job_id) DO UPDATE SET
                                discord_user_id = EXCLUDED.discord_user_id,
                                trucksbook_name = EXCLUDED.trucksbook_name,
                                recorded_distance = EXCLUDED.recorded_distance,
                                actual_distance = EXCLUDED.actual_distance,
                                missing_distance = EXCLUDED.missing_distance,
                                source_channel_id = EXCLUDED.source_channel_id,
                                source_message_id = EXCLUDED.source_message_id,
                                audited_at = NOW(),
                                repair_kind = EXCLUDED.repair_kind,
                                source_delivered_at = EXCLUDED.source_delivered_at,
                                source_webhook_id = EXCLUDED.source_webhook_id,
                                source_provider_account_id = EXCLUDED.source_provider_account_id
                            WHERE mileage_repair_candidates.applied_at IS NULL;
                            """,
                            parsed["job_id"],
                            int(user_id),
                            name,
                            credited,
                            actual,
                            actual - credited,
                            channel.id,
                            historical_message.id,
                            repair_kind,
                            historical_message.created_at,
                            historical_message.webhook_id,
                            str(trucksbook_author_user_id(embed.to_dict())) if trucksbook_author_user_id(embed.to_dict()) is not None else None,
                        )
                        staged += 1
                        reviewed_job_ids.add(parsed['job_id'])
                        if repair_kind == "missing_wotr":
                            missing_event_jobs_staged += 1
                        elif repair_kind == "missing_real":
                            missing_real_jobs_staged += 1

            channels_scanned += 1

        except (discord.Forbidden, discord.HTTPException) as error:
            channels_skipped += 1
            print(
                "MILEAGE AUDIT SKIPPED CHANNEL: "
                f"#{channel.name} ({channel.id}) — {error}"
            )
            continue

    async with db_pool.acquire() as connection:
        totals = await connection.fetchrow(
            """
            SELECT
                COUNT(*) AS jobs,
                COUNT(DISTINCT discord_user_id) AS drivers,
                COALESCE(SUM(missing_distance), 0) AS missing_miles
            FROM mileage_repair_candidates
            WHERE applied_at IS NULL
              AND ($1::bigint IS NULL OR discord_user_id=$1);
            """,
            target_driver_id,
        )

    preview=await create_mileage_audit_preview(db_pool,ctx.guild.id,ctx.channel.id,ctx.author.id,reviewed_job_ids)
    race=await read_pending_race(db_pool,target_driver_id)
    from mileage_audit_confirmation_v2 import audit_confirmation_guidance, read_trucky_allocation_audit
    trucky_allocation=await read_trucky_allocation_audit(db_pool,target_driver_id)
    from collections import Counter
    hold_counts = Counter(preview["held_reasons"].values())
    hold_labels = {
        "missing_or_mismatched_trucksbook_link": "Account link missing or mismatched",
        "unapproved_webhook_source": "Unverified tracker source",
        "route_evidence_pending": "Missing route or delivery evidence",
        "cross_provider_review_required": "Cross-provider check needed",
        "existing_job_requires_manual_route_review": "Existing job requires route review",
        "ambiguous_journey": "Possible duplicate journey",
        "conflicting_route_evidence": "Conflicting tracker routes",
        "duplicate_provider_job": "Already counted via another provider",
        "historical_balance_pending": "Older mileage needs baseline check",
        "historical_route_coverage_pending": "Older jobs lack route coverage",
    }
    issue_lines = [f"• {hold_labels.get(reason, reason.replace('_', ' ').capitalize())}: **{count} jobs**"
                   for reason, count in hold_counts.most_common(4)]
    if len(hold_counts) > 4:
        issue_lines.append(f"• Other reasons: **{sum(hold_counts.values()) - sum(v for _,v in hold_counts.most_common(4))} jobs**")
    if not issue_lines:
        issue_lines = ["• No repairs currently blocked in this preview"]
    missing_channels = sorted(set(MILEAGE_AUDIT_CHANNEL_IDS) - {c.id for c in audit_channels})
    result_lines = [
        "🚛 **A&T Mileage Audit**",
        f"Source channels read: **{channels_scanned}**",
        f"Jobs checked: **{scanned:,}** | Already recorded: **{matched:,}**",
        f"Possible missing mileage: **{int(totals['jobs']):,} jobs / {int(totals['missing_miles']):,} miles** (not automatically payable)",
        f"✅ **Safe to approve: {preview['jobs']:,} jobs / {preview['addition']:,} Real Miles**",
        f"⏸ **Needs review: {preview['held_jobs']:,} jobs**",
        *issue_lines,
        f"Unlinked jobs skipped: **{unlinked_event_jobs}**",
    ]
    if preview["jobs"]:
        result_lines.append("**Next:** `!mileageaudit CONFIRM` within 20 minutes, in this channel.")
    else:
        result_lines.append("**No mileage will be added by CONFIRM.** Check the reasons above.")
    if missing_channels:
        result_lines.append(f"Note: {len(missing_channels)} older configured channel IDs were not found; the {channels_scanned} accessible channels were still audited.")
    result_lines.append("For the job-by-job files: `!mileageaudit DETAILS`")
    await ctx.send("\n".join(result_lines), allowed_mentions=discord.AllowedMentions.none())

    if show_details:
        await ctx.send(
            "**Detailed provider reconciliation**\n"
            f"Trucky already credited: {float(trucky_allocation['credited_real_miles']):,.2f} Real / "
            f"{float(trucky_allocation['credited_race_miles']):,.2f} Race miles\n"
            f"Trucky Real still held: {trucky_allocation['held_real_jobs']} jobs\n"
            f"Race without proven ownership: {race['unverified_miles']:,.2f} miles "
            f"across {race['unverified_jobs']} jobs\n"
            "Held or unidentified jobs are not awarded automatically."
        )
        for offset in range(0, len(preview["drivers"]), 15):
            lines = [f"<@{d['discord_user_id']}>: {d['current_real_miles']:,} + "
                     f"{d['addition']:,} Real Miles ({d['jobs']} jobs)"
                     for d in preview["drivers"][offset:offset+15]]
            await ctx.send("**Approved preview by driver**\n" + "\n".join(lines),
                           allowed_mentions=discord.AllowedMentions.none())
        await ctx.send(
            f"Reviewed batch #{preview['preview_id']} — full eligibility details:",
            file=discord.File(BytesIO(json.dumps({
                "preview_id":preview["preview_id"], "drivers":preview["drivers"],
                "jobs":preview["job_rows"], "held_reasons":preview["held_reasons"],
                "mileage_changed":False,
            }, indent=2).encode()), filename="mileageaudit-preview.json"),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        inventory=await read_pending_account_inventory(db_pool,target_driver_id)
        if inventory["accounts"]:
            await ctx.send(
                f"Trucky account inventory: {len(inventory['accounts'])} accounts; "
                f"{inventory['accounts_without_link']} need a verified existing account link.",
                file=discord.File(BytesIO(json.dumps(inventory,indent=2).encode()),
                                  filename="pending-provider-accounts.json"),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        await send_mileage_reconciliation(ctx, source_jobs, {
            "scope": scope, "message_limit_per_channel": message_limit,
            "channels_scanned": channels_scanned, "channels_skipped": channels_skipped,
            "configured_channels_unavailable": unavailable_channels,
            "webhook_jobs_inspected": scanned,
        })

    if unresolved_links and show_details:
        # Read-only evidence for staff: do not change ownership or credit guessed links.
        async with db_pool.acquire() as connection:
            saved_links = await connection.fetch(
                "SELECT discord_user_id, trucksbook_name, trucksbook_user_id "
                "FROM driver_links ORDER BY trucksbook_name LIMIT 200;"
            )
        print("TRUCKSBOOK LINK AUDIT: " + json.dumps({
            "unresolved": unresolved_links,
            "saved_links": [dict(row) for row in saved_links],
        }, ensure_ascii=True))
        await ctx.send(
            "⚠️ Account-link diagnostics recorded for "
            f"{len(unresolved_links)} skipped event job(s). No links or mileage changed."
        )


async def announce_pending_repair_achievements(guild):
    """Announce repair-created milestones once, including older repairs."""
    async with db_pool.acquire() as connection:
        pending = await connection.fetch(
            """
            SELECT
                milestones.discord_user_id,
                milestones.milestone_miles,
                milestones.trucksbook_name,
                COALESCE(progress.real_miles, 0) AS real_miles
            FROM announced_milestones AS milestones
            INNER JOIN mileage_repair_candidates AS repairs
                ON repairs.job_id = milestones.job_id
               AND repairs.applied_at IS NOT NULL
            LEFT JOIN repair_achievement_announcements AS sent
                ON sent.discord_user_id = milestones.discord_user_id
               AND sent.milestone_miles = milestones.milestone_miles
            LEFT JOIN driver_progress AS progress
                ON progress.discord_user_id = milestones.discord_user_id
            WHERE sent.discord_user_id IS NULL
            ORDER BY milestones.discord_user_id, milestones.milestone_miles;
            """
        )

    sent_count = 0
    failed_count = 0
    for row in pending:
        milestone_miles = int(row["milestone_miles"])
        rank_name = next(
            (
                role_name
                for required_miles, _, role_name in PROGRESSION_ROLES
                if required_miles == milestone_miles
            ),
            None,
        )
        if rank_name is None:
            failed_count += 1
            continue

        user_id = int(row["discord_user_id"])
        member = guild.get_member(user_id) if guild is not None else None
        sent = await announce_progression_milestone(
            guild=guild,
            member=member,
            discord_user_id=user_id,
            trucksbook_name=row["trucksbook_name"],
            milestone={"miles": milestone_miles, "rank": rank_name},
            real_miles=int(row["real_miles"]),
        )
        if not sent:
            failed_count += 1
            continue

        async with db_pool.acquire() as connection:
            await connection.execute(
                """
                INSERT INTO repair_achievement_announcements (
                    discord_user_id, milestone_miles
                )
                VALUES ($1, $2)
                ON CONFLICT (discord_user_id, milestone_miles)
                DO NOTHING;
                """,
                user_id,
                milestone_miles,
            )
        sent_count += 1

    return sent_count, failed_count


@bot.command(name="repairachievements")
@commands.guild_only()
@commands.has_guild_permissions(administrator=True)
@commands.max_concurrency(1, per=commands.BucketType.guild, wait=False)
async def repair_achievements(ctx):
    """Post any milestone achievements created by the mileage repair."""
    if ctx.guild.id != GUILD_ID:
        return
    if db_pool is None:
        await ctx.reply("❌ The database is unavailable.", mention_author=False)
        return

    await ctx.reply(
        "🏆 Checking repaired mileage for unposted achievements...",
        mention_author=False,
    )
    sent_count, failed_count = await announce_pending_repair_achievements(
        ctx.guild
    )
    await ctx.send(
        "✅ **Repair achievement check complete.**\n"
        f"Achievements posted: `{sent_count:,}`\n"
        f"Could not post: `{failed_count:,}`\n"
        "Running this command again will not repost completed achievements."
    )


@bot.command(name="mileageapply")
@commands.guild_only()
@commands.has_guild_permissions(administrator=True)
@commands.max_concurrency(1, per=commands.BucketType.guild, wait=False)
async def mileage_apply(ctx, confirmation: str = ""):
    """Apply staged positive deltas once and announce earned milestones."""
    if ctx.guild.id != GUILD_ID:
        return
    if confirmation != "CONFIRM":
        await ctx.reply(
            "No changes made. After reviewing the dry run and taking a "
            "database backup, use `!mileageapply CONFIRM`.",
            mention_author=False,
        )
        return
    if db_pool is None:
        await ctx.reply("❌ The database is unavailable.", mention_author=False)
        return

    affected_users = set()
    applied_jobs = 0
    applied_miles = 0

    try:
        async with db_pool.acquire() as connection:
            async with connection.transaction():
                candidates = await connection.fetch(
                    """
                    SELECT *
                    FROM mileage_repair_candidates
                    WHERE applied_at IS NULL
                    ORDER BY discord_user_id, job_id
                    FOR UPDATE;
                    """
                )
                try:
                    approval=await validate_mileage_audit_preview(connection,ctx.guild.id,ctx.channel.id,ctx.author.id,candidates)
                except AuditPreviewError as error:
                    await ctx.reply(str(error),mention_author=False)
                    return
                candidates=[c for c in candidates if c['job_id'] in approval['job_ids']]
                if not candidates:
                    await ctx.reply('This preview contains no eligible repairs. Review the held reasons in the audit attachment and resolve any missing account links or route evidence, then run a fresh audit.',mention_author=False)
                    return

                for candidate in candidates:
                    job = await connection.fetchrow(
                        """
                        SELECT discord_user_id, accepted_distance, statistics
                        FROM processed_jobs
                        WHERE job_id = $1
                        FOR UPDATE;
                        """,
                        candidate["job_id"],
                    )
                    missing_job = candidate["repair_kind"] in ("missing_wotr", "missing_real")
                    if missing_job:
                        # If live delivery or another recovery already inserted it,
                        # consume the candidate without adding another mile.
                        if job is not None:
                            await connection.execute(
                                "UPDATE mileage_repair_candidates SET applied_at = NOW(), "
                                "applied_by = $2 WHERE job_id = $1;",
                                candidate["job_id"], ctx.author.id,
                            )
                            continue
                    elif (
                        job is None
                        or not is_real_statistics(job["statistics"])
                        or int(job["discord_user_id"])
                            != int(candidate["discord_user_id"])
                        or int(job["accepted_distance"])
                            != int(candidate["recorded_distance"])
                    ):
                        continue

                    user_id = int(candidate["discord_user_id"])
                    delta = int(candidate["missing_distance"])
                    verified_repair = VERIFIED_HISTORICAL_REAL_REPAIRS.get(candidate["job_id"])
                    if verified_repair is not None and (
                        user_id != verified_repair[0]
                        or int(candidate["actual_distance"]) != verified_repair[2]
                        or delta != verified_repair[2]
                        or int(candidate["recorded_distance"]) != 0
                        or int(candidate["source_channel_id"]) != verified_repair[3]
                        or int(candidate["source_message_id"]) != verified_repair[4]
                        or not missing_job
                    ):
                        continue
                    previous_total = int(
                        await connection.fetchval(
                            """
                            SELECT real_miles
                            FROM driver_progress
                            WHERE discord_user_id = $1
                            FOR UPDATE;
                            """,
                            user_id,
                        )
                        or 0
                    )
                    delta, hold = await reconciled_repair_delta(connection, candidate)
                    if hold or delta != approval['additions'][candidate['job_id']]:
                        raise AuditPreviewError('Provider evidence changed after review. Run a fresh audit.')
                    new_total = previous_total + delta

                    if missing_job:
                        inserted = await connection.fetchval(
                            """
                            INSERT INTO processed_jobs (
                                job_id, discord_user_id, trucksbook_name,
                                accepted_distance, statistics, processed_at
                            ) VALUES ($1, $2, $3, $4, 'Real', COALESCE($5, NOW()))
                            ON CONFLICT (job_id) DO NOTHING RETURNING job_id;
                            """,
                            candidate["job_id"], user_id, candidate["trucksbook_name"],
                            int(candidate["actual_distance"]),
                            candidate["source_delivered_at"],
                        )
                        if inserted is None:
                            # A concurrent normal delivery won the unique job ID.
                            await connection.execute(
                                "UPDATE mileage_repair_candidates SET applied_at = NOW(), "
                                "applied_by = $2 WHERE job_id = $1;",
                                candidate["job_id"], ctx.author.id,
                            )
                            continue
                    else:
                        await connection.execute(
                            """
                            UPDATE processed_jobs
                            SET accepted_distance = $2
                            WHERE job_id = $1;
                            """,
                            candidate["job_id"],
                            int(candidate["actual_distance"]),
                        )
                    await connection.execute(
                        """
                        INSERT INTO driver_progress (
                            discord_user_id, trucksbook_name, real_miles, updated_at
                        )
                        VALUES ($1, $2, $3, NOW())
                        ON CONFLICT (discord_user_id) DO UPDATE SET
                            real_miles = driver_progress.real_miles + $3,
                            updated_at = NOW();
                        """,
                        user_id,
                        candidate["trucksbook_name"],
                        delta,
                    )

                    if await connection.fetchval(
                        "SELECT to_regclass('unified_v2_production_credit_ledger') IS NOT NULL"
                    ):
                        await connection.execute("""
                            UPDATE unified_v2_production_mileage_baselines b
                            SET trucksbook_real_miles=p.real_miles-FLOOR(COALESCE((
                                SELECT SUM(c.miles) FROM unified_v2_production_credit_ledger c
                                WHERE c.discord_user_id=b.discord_user_id AND c.provider='trucky'
                                  AND c.mileage_type='real'),0))::bigint
                            FROM driver_progress p
                            WHERE b.discord_user_id=$1 AND p.discord_user_id=b.discord_user_id
                        """, user_id)

                    # Record repaired crossings as already announced. This keeps
                    # milestone history coherent without flooding the channel.
                    for milestone_miles, _, _ in PROGRESSION_ROLES:
                        if previous_total < milestone_miles <= new_total:
                            await connection.execute(
                                """
                                INSERT INTO announced_milestones (
                                    discord_user_id, milestone_miles,
                                    trucksbook_name, job_id, announced_at
                                )
                                VALUES ($1, $2, $3, $4, NOW())
                                ON CONFLICT (discord_user_id, milestone_miles)
                                DO NOTHING;
                                """,
                                user_id,
                                milestone_miles,
                                candidate["trucksbook_name"],
                                candidate["job_id"],
                            )

                    await connection.execute(
                        """
                        UPDATE mileage_repair_candidates
                        SET applied_at = NOW(), applied_by = $2
                        WHERE job_id = $1 AND applied_at IS NULL;
                        """,
                        candidate["job_id"],
                        ctx.author.id,
                    )
                    affected_users.add(user_id)
                    applied_jobs += 1
                    applied_miles += delta
                await consume_mileage_audit_preview(connection,approval['preview_id'])
    except AuditPreviewError as error:
        await ctx.reply(str(error), mention_author=False)
        return

    role_failures = 0
    for user_id in affected_users:
        try:
            async with db_pool.acquire() as connection:
                progress_row = await connection.fetchrow(
                    "SELECT trucksbook_name, real_miles FROM driver_progress "
                    "WHERE discord_user_id = $1;",
                    user_id,
                )
            await sync_member_progression_role(
                ctx.guild, user_id, int(progress_row["real_miles"])
            )
            # Repairs restore historical mileage, so backfill permanent records
            # and roles silently just like startup history migration.
            await sync_permanent_system_for_driver(
                ctx.guild,
                user_id,
                progress_row["trucksbook_name"],
                int(progress_row["real_miles"]),
                announce=False,
            )
        except Exception as error:
            role_failures += 1
            print(f"REPAIR ROLE SYNC ERROR for {user_id}: {error}")

    achievements_sent, achievement_failures = (
        await announce_pending_repair_achievements(ctx.guild)
    )

    try:
        await refresh_driver_leaderboard(ctx.guild)
    except Exception as error:
        print(f"LEADERBOARD REPAIR REFRESH ERROR: {error}")

    await ctx.send(
        "✅ **Mileage repair complete.**\n"
        f"Corrected jobs: `{applied_jobs:,}`\n"
        f"Mileage restored: `{applied_miles:,}`\n"
        f"Drivers updated: `{len(affected_users):,}`\n"
        f"Role-sync failures: `{role_failures:,}`\n"
        f"Achievements posted: `{achievements_sent:,}`\n"
        f"Achievement-post failures: `{achievement_failures:,}`"
    )


@wot_recover.error
@mileage_audit.error
@mileage_apply.error
@repair_achievements.error
async def mileage_repair_command_error(ctx, error):
    if isinstance(error, commands.MissingRequiredArgument):
        await ctx.reply(
            "Use `!mileageaudit` to preview missed event mileage, then "
            "`!mileageaudit CONFIRM` to approve the reviewed additions. No webhook ID is needed.",
            mention_author=False,
        )
        return
    if isinstance(error, commands.MissingPermissions):
        await ctx.reply(
            "❌ Only a server administrator can use mileage repair commands.",
            mention_author=False,
        )
        return
    if isinstance(error, commands.MaxConcurrencyReached):
        await ctx.reply(
            "An achievement posting run is already in progress.",
            mention_author=False,
        )
        return
    print(f"MILEAGE REPAIR COMMAND ERROR: {error}")
    await ctx.reply(
        "❌ The mileage operation failed. No uncommitted database changes "
        "were retained.",
        mention_author=False,
    )

# --------------------------------------------------
# DRIVER ONBOARDING SYSTEM
# --------------------------------------------------

def member_is_verification_staff(member):
    return any(
        role.id in VERIFICATION_STAFF_ROLE_IDS
        for role in member.roles
    )


def safe_channel_name(member):
    name = member.display_name.lower()

    name = re.sub(
        r"[^a-z0-9-]+",
        "-",
        name,
    )

    name = re.sub(
        r"-+",
        "-",
        name,
    ).strip("-")

    if not name:
        name = str(member.id)

    return f"verify-{name[:70]}"


async def log_verification(
    guild,
    title,
    description,
):
    channel = guild.get_channel(
        VERIFICATION_LOG_CHANNEL_ID
    )

    if channel is None:
        print(
            "VERIFICATION LOG ERROR: "
            "Log channel not found."
        )
        return

    embed = discord.Embed(
        title=title,
        description=description,
        colour=discord.Colour.blue(),
    )

    try:
        await channel.send(
            embed=embed, allowed_mentions=discord.AllowedMentions.none()
        )
    except discord.HTTPException as error:
        print(
            "VERIFICATION LOG ERROR: "
            f"{error}"
        )


async def save_existing_driver_verification_channel(discord_user_id, channel_id):
    """Attach a private Steam verification channel without resetting legacy identity."""
    if db_pool is None:
        return False
    async with db_pool.acquire() as connection:
        result = await connection.execute(
            """
            UPDATE driver_verifications
            SET verification_channel_id = $2
            WHERE discord_user_id = $1
            """,
            discord_user_id, channel_id,
        )
    if result == "UPDATE 1":
        return True
    # Legacy driver_links may predate the driver_verifications table.
    # Create only the missing verification row; never overwrite an existing one.
    async with db_pool.acquire() as connection:
        await connection.execute(
            """
            INSERT INTO driver_verifications (
                discord_user_id, verification_channel_id, status, created_at
            )
            VALUES ($1, $2, 'pending', NOW())
            ON CONFLICT (discord_user_id) DO UPDATE
            SET verification_channel_id = EXCLUDED.verification_channel_id
            """,
            discord_user_id, channel_id,
        )
    return True


async def save_new_verification(
    discord_user_id,
    channel_id,
):
    if db_pool is None:
        return False

    async with db_pool.acquire() as connection:
        await connection.execute(
            """
            INSERT INTO driver_verifications (
                discord_user_id,
                verification_channel_id,
                status,
                created_at,
                confirmed_at,
                completed_at
            )
            VALUES (
                $1,
                $2,
                'pending',
                NOW(),
                NULL,
                NULL
            )
            ON CONFLICT (discord_user_id)
            DO UPDATE SET
                verification_channel_id =
                    EXCLUDED.verification_channel_id,
                trucksbook_name = NULL,
                trucksbook_user_id = NULL,
                status = 'pending',
                created_at = NOW(),
                confirmed_at = NULL,
                completed_at = NULL;
            """,
            discord_user_id,
            channel_id,
        )

    return True

async def fetch_trucksbook_profile(
    trucksbook_user_id,
):
    profile_url = (
        "https://trucksbook.eu/profile/"
        f"{trucksbook_user_id}"
    )

    headers = {
        "User-Agent": (
            "Mozilla/5.0 "
            "(Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 "
            "(KHTML, like Gecko) "
            "Chrome/120.0 Safari/537.36"
        ),
        "Accept": (
            "text/html,application/xhtml+xml,"
            "application/xml;q=0.9,*/*;q=0.8"
        ),
        "Accept-Language": "en-GB,en;q=0.9",
    }

    timeout = aiohttp.ClientTimeout(
        total=20
    )

    try:
        async with aiohttp.ClientSession(
            timeout=timeout,
            headers=headers,
        ) as session:

            async with session.get(
                profile_url,
                allow_redirects=True,
            ) as response:

                status_code = response.status

                html = await response.text(
                    errors="replace"
                )

    except Exception as error:
        print(
            "TRUCKSBOOK PROFILE REQUEST ERROR: "
            f"{error}"
        )

        return {
            "success": False,
            "reason": "request_failed",
        }

    if status_code != 200:
        return {
            "success": False,
            "reason": "http_error",
            "status_code": status_code,
        }

    soup = BeautifulSoup(
        html,
        "html.parser",
    )

    for unwanted in soup(
        [
            "script",
            "style",
            "noscript",
        ]
    ):
        unwanted.decompose()

    page_text = soup.get_text(
        "\n",
        strip=True,
    )

    lines = [
        line.strip()
        for line in page_text.splitlines()
        if line.strip()
    ]

    # ------------------------------------------
    # FIND PROFILE HEADER
    # ------------------------------------------

    profile_index = None

    profile_pattern = re.compile(
        rf"User\s+Profile\s*#\s*"
        rf"{re.escape(str(trucksbook_user_id))}",
        re.IGNORECASE,
    )

    for index, line in enumerate(lines):
        if profile_pattern.search(line):
            profile_index = index
            break

    if profile_index is None:
        return {
            "success": False,
            "reason": "profile_not_found",
        }

    # ------------------------------------------
    # EXTRACT PROFILE INFORMATION
    # ------------------------------------------

    profile_lines = lines[
        profile_index:
        profile_index + 30
    ]

    trucksbook_name = None
    company_name = None
    company_position = None

    # The first useful line after
    # "User Profile #123456" is the profile name.
    for line in profile_lines[1:]:
        lower_line = line.lower()

        if lower_line.startswith(
            (
                "followers",
                "following",
            )
        ):
            continue

        if (
            "a & t transport ltd"
            in lower_line
        ):
            continue

        trucksbook_name = line
        break

    # ------------------------------------------
    # FIND A&T COMPANY MEMBERSHIP
    # ------------------------------------------

    for line in profile_lines:
        if (
            "a & t transport ltd"
            not in line.lower()
        ):
            continue

        company_line = line.strip()

        company_match = re.match(
            r"^(A\s*&\s*T\s+Transport\s+LTD)"
            r"\s*-\s*(.+)$",
            company_line,
            re.IGNORECASE,
        )

        if company_match:
            company_name = (
                company_match
                .group(1)
                .strip()
            )

            company_position = (
                company_match
                .group(2)
                .strip()
            )

        else:
            company_name = (
                "A & T Transport LTD"
            )

        break

    belongs_to_at = (
        company_name is not None
        and company_name.lower()
        == "a & t transport ltd"
    )

    # ------------------------------------------
    # RESULT
    # ------------------------------------------

    print("--------------------------------")
    print("TRUCKSBOOK PROFILE VERIFIED")
    print(
        f"Profile ID: "
        f"{trucksbook_user_id}"
    )
    print(
        f"Driver: "
        f"{trucksbook_name}"
    )
    print(
        f"Company: "
        f"{company_name}"
    )
    print(
        f"Position: "
        f"{company_position}"
    )
    print(
        f"A&T Member: "
        f"{belongs_to_at}"
    )
    print("--------------------------------")

    return {
        "success": True,
        "trucksbook_user_id": int(
            trucksbook_user_id
        ),
        "trucksbook_name": trucksbook_name,
        "company_name": company_name,
        "company_position": company_position,
        "belongs_to_at": belongs_to_at,
    }



async def save_trucksbook_id(
    discord_user_id,
    trucksbook_user_id,
):
    if db_pool is None:
        return False

    async with db_pool.acquire() as connection:

        already_linked = await connection.fetchval(
            """
            SELECT EXISTS (
                SELECT 1
                FROM driver_links
                WHERE trucksbook_user_id = $1
            );
            """,
            trucksbook_user_id,
        )

        if already_linked:
            return "already_linked"

        pending_owner = await connection.fetchval(
            """
            SELECT discord_user_id
            FROM driver_verifications
            WHERE trucksbook_user_id = $1
              AND discord_user_id != $2
              AND status IN (
                  'pending',
                  'confirmed'
              );
            """,
            trucksbook_user_id,
            discord_user_id,
        )

        if pending_owner:
            return "already_pending"

        result = await connection.execute(
            """
            UPDATE driver_verifications
            SET
                trucksbook_user_id = $1
            WHERE discord_user_id = $2
              AND status = 'pending';
            """,
            trucksbook_user_id,
            discord_user_id,
        )

    if result == "UPDATE 0":
        return False

    return True


async def cancel_verification_record(
    discord_user_id,
):
    if db_pool is None:
        return False

    async with db_pool.acquire() as connection:
        result = await connection.execute(
            """
            UPDATE driver_verifications
            SET
                status = 'cancelled',
                completed_at = NOW()
            WHERE discord_user_id = $1
              AND status IN (
                  'pending',
                  'confirmed'
              );
            """,
            discord_user_id,
        )

    return result != "UPDATE 0"


# --------------------------------------------------
# A&T DRIVER PROFILE
# --------------------------------------------------

def profile_linked_accounts(profile):
    """Display saved account links; Linked never implies authenticated mileage."""
    if 'linked_accounts' in profile:
        return profile['linked_accounts']
    return [dict(provider='TrucksBook',name=profile['trucksbook_name'],
                 account_id=profile.get('trucksbook_user_id'),status='Linked')]



def build_driver_profile_embed(target_member, profile):
    """Build the original read-only embed used as the safe fallback."""
    trucksbook_name = profile["trucksbook_name"]
    real_miles = profile["real_miles"]
    current_rank_name = get_progression_role(real_miles)[2]
    next_role = get_next_progression_role(real_miles)
    embed = discord.Embed(
        title="🌌 A&T TRANSPORT LTD — DRIVER PROFILE",
        description=f"Progression record for {target_member.mention}",
        colour=discord.Colour.from_rgb(31, 78, 121),
    )
    embed.set_thumbnail(url=target_member.display_avatar.url)
    embed.add_field(name="Discord Driver", value=target_member.mention, inline=True)
    for account in profile_linked_accounts(profile):
        label = f"`{discord.utils.escape_markdown(account['name'])}`"
        label += f"\nAccount ID: `{account['account_id']}`" if account['account_id'] else "\nAccount ID not recorded"
        label += f"\nStatus: {account['status']}"
        embed.add_field(name=account['provider'] + " Driver",value=label,inline=True)
    embed.add_field(name="Current Progression Rank", value=f"🏅 **{current_rank_name}**", inline=False)
    embed.add_field(name="Real Miles", value=f"🚛 **{real_miles:,}**", inline=True)
    embed.add_field(
        name="Verified Real Jobs",
        value=f"**{profile['jobs_completed']:,}**",
        inline=True,
    )
    embed.add_field(
        name="Average Job",
        value=f"**{profile['average_job_distance']:,} mi**",
        inline=True,
    )
    embed.add_field(
        name="Longest Job",
        value=f"**{profile['longest_job_distance']:,} mi**",
        inline=True,
    )

    if next_role is None:
        bar, _ = build_progress_bar(real_miles, PROGRESSION_ROLES[-1][0])
        embed.add_field(
            name="Progression Status",
            value=("🌌 **Beyond Horizons achieved**\n" f"`{bar}` **100%**\n" "Maximum A&T progression rank reached."),
            inline=False,
        )
        embed.add_field(name="Miles Remaining", value="**0 — maximum rank achieved**", inline=False)
    else:
        next_required_miles, _, next_rank_name = next_role
        miles_remaining = max(next_required_miles - real_miles, 0)
        bar, percentage = build_progress_bar(real_miles, next_required_miles)
        embed.add_field(name="Next Progression Rank", value=f"🌠 **{next_rank_name}**", inline=True)
        embed.add_field(name="Miles Remaining", value=f"**{miles_remaining:,}**", inline=True)
        embed.add_field(
            name="Progress",
            value=f"`{bar}` **{percentage:.0f}%**\n**{real_miles:,} / {next_required_miles:,} Real miles**",
            inline=False,
        )
    achievement_names = [
        name for threshold, _, name in ACHIEVEMENT_ROLES
        if threshold in profile["permanent_achievements"]
    ]
    embed.add_field(
        name="Permanent Mileage Achievements",
        value=(" • ".join(achievement_names) if achievement_names else "None earned yet"),
        inline=False,
    )
    hall_value = profile["hall_of_fame_tier"] or "Not yet inducted"
    if profile["immortal_number"] is not None:
        hall_value += f" • Immortal #{profile['immortal_number']:03d}"
    embed.add_field(name="Hall of Fame", value=f"**{hall_value}**", inline=True)
    embed.add_field(
        name="Competition Record",
        value=(
            f"Weekly Champion: **{profile['weekly_wins']}**\n"
            f"Driver of the Month: **{profile['monthly_wins']}**"
        ),
        inline=True,
    )
    embed.set_footer(text="A&T Transport LTD • Verified Real data • Driven Beyond Horizons")
    return embed



def profile_font_candidates(bold=False):
    """Return local-only fonts in broad Unicode coverage order."""
    return (
        (
            str(PROFILE_FONT_BOLD_PATH),
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
            "/usr/share/fonts/opentype/noto/NotoSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
            "C:/Windows/Fonts/seguisb.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
        )
        if bold
        else (
            str(PROFILE_FONT_REGULAR_PATH),
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
            "/usr/share/fonts/opentype/noto/NotoSans-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
        )
    )


def load_profile_font(size, bold=False):
    """Load an installed Unicode font without any network dependency."""
    candidates = profile_font_candidates(bold)
    for font_path in candidates:
        try:
            return ImageFont.truetype(font_path, size)
        except (OSError, IOError):
            continue
    return ImageFont.load_default()


def fit_profile_text(draw, text, max_width, start_size, bold=False, min_size=11):
    """Choose a font size that keeps text inside its allocated safe width."""
    minimum = max(int(min_size), 8)
    for size in range(start_size, minimum - 1, -2):
        font = load_profile_font(size, bold=bold)
        box = draw.textbbox((0, 0), str(text), font=font)
        if box[2] - box[0] <= max_width:
            return font
    return load_profile_font(minimum, bold=bold)


def fit_profile_label(draw, text, max_width, start_size, bold=False, min_size=11):
    """Fit a label, adding an ellipsis only when the minimum size still cannot fit."""
    value = str(text)
    font = fit_profile_text(
        draw,
        value,
        max_width,
        start_size,
        bold=bold,
        min_size=min_size,
    )
    if draw.textbbox((0, 0), value, font=font)[2] <= max_width:
        return value, font
    ellipsis = "..."
    while value and draw.textbbox((0, 0), value + ellipsis, font=font)[2] > max_width:
        value = value[:-1].rstrip()
    return (value + ellipsis if value else ellipsis), font


def sanitise_profile_name(value, fallback="A&T DRIVER"):
    """Return a Unicode-safe, display-only name for the profile artwork.

    Compatibility alphabets are folded into ordinary text, invisible controls
    and emoji are discarded, and only conservative punctuation is retained.
    This avoids Linux font tofu without changing the stored Discord or
    TrucksBook value.
    """
    normalised = unicodedata.normalize("NFKC", str(value or ""))
    readable = []
    for character in normalised:
        category = unicodedata.category(character)
        if category[0] in {"L", "M", "N"}:
            readable.append(character)
        elif character.isspace():
            readable.append(" ")
        elif character in " ._-'&+@#()":
            readable.append(character)
    cleaned = " ".join("".join(readable).split()).strip(" ._-'&+@#()")
    return cleaned or fallback


def rounded_profile_image(source, size, radius):
    image = ImageOps.fit(source.convert("RGBA"), size, method=Image.Resampling.LANCZOS)
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius=radius, fill=255)
    image.putalpha(mask)
    return image


def profile_text(draw, position, text, font, fill, anchor=None, shadow=2):
    """Draw crisp profile text with a restrained cinematic shadow."""
    x, y = position
    if shadow:
        draw.text(
            (x + shadow, y + shadow),
            str(text),
            font=font,
            fill=(0, 4, 10, 190),
            anchor=anchor,
        )
    draw.text(position, str(text), font=font, fill=fill, anchor=anchor)


def profile_composite(base, overlay, position=(0, 0)):
    """Composite one RGBA layer while preserving the active Pillow canvas."""
    base.alpha_composite(overlay, dest=position)


class ProfileCanvasDraw:
    """Use a fresh ImageDraw handle per operation around RGBA composites.

    Pillow can invalidate a long-lived drawing handle after an in-place image
    composite.  Reacquiring it prevents intermittent missing or clipped text
    and badges across prestige tiers while keeping the renderer deterministic.
    """

    def __init__(self, image):
        self.image = image

    def __getattr__(self, method_name):
        def draw_operation(*args, **kwargs):
            operation = getattr(ImageDraw.Draw(self.image, "RGBA"), method_name)
            return operation(*args, **kwargs)
        return draw_operation


def profile_panel(draw, box, radius=24, outline=(83, 184, 212, 115)):
    """Paint one translucent, blue-steel panel."""
    draw.rounded_rectangle(
        box,
        radius=radius,
        fill=(5, 16, 29, 168),
        outline=outline,
        width=2,
    )


def profile_prestige_theme(real_miles, hall_of_fame_tier=None):
    """Return one of the seven whole-profile prestige states."""
    if real_miles >= 1000000:
        return {"name": "A&T IMMORTAL", "index": 6, "recognition": "1,000,000+ VERIFIED REAL MILES", "accent": (250, 207, 91, 255), "secondary": (91, 242, 231, 255), "glow": (231, 172, 51, 118), "frame": (250, 213, 116, 245), "aurora": (44, 236, 211, 70), "runes": 3}
    if real_miles >= 750000:
        return {"name": "HORIZON ELITE", "index": 5, "recognition": "THE FINAL HORIZON AWAITS.", "accent": (241, 195, 83, 255), "secondary": (78, 228, 244, 255), "glow": (28, 205, 224, 105), "frame": (225, 190, 100, 230), "aurora": (42, 218, 238, 62), "runes": 3}
    if real_miles >= 500000:
        return {"name": "A&T ELITE", "index": 4, "recognition": "HALF-MILLION CLUB", "accent": (238, 190, 78, 255), "secondary": (87, 225, 239, 255), "glow": (38, 203, 204, 86), "frame": (220, 181, 91, 220), "aurora": (35, 200, 213, 52), "runes": 2}
    if real_miles >= 250000:
        return {"name": "A&T VETERAN", "index": 3, "recognition": "QUARTER MILLION VETERAN", "accent": (215, 181, 105, 255), "secondary": (92, 218, 236, 255), "glow": (37, 177, 205, 70), "frame": (137, 207, 217, 215), "aurora": (32, 181, 208, 45), "runes": 2}
    if real_miles >= 100000:
        return {"name": "A&T CENTURION", "index": 2, "recognition": "100K+ VERIFIED REAL MILES", "accent": (232, 188, 86, 255), "secondary": (83, 216, 236, 255), "glow": (37, 177, 205, 60), "frame": (91, 194, 216, 210), "aurora": (31, 173, 205, 40), "runes": 2}
    if real_miles >= 40000:
        return {"name": "40K MILEAGE CLUB", "index": 1, "recognition": "40K MILEAGE CLUB", "accent": (226, 184, 91, 255), "secondary": (79, 215, 235, 255), "glow": (34, 173, 204, 52), "frame": (184, 165, 104, 205), "aurora": (28, 166, 200, 36), "runes": 1}
    return {"name": "A&T VERIFIED DRIVER", "index": 0, "recognition": "A&T VERIFIED DRIVER", "accent": (181, 205, 214, 255), "secondary": (80, 212, 235, 255), "glow": (32, 160, 194, 40), "frame": (67, 177, 214, 195), "aurora": (24, 151, 188, 30), "runes": 1}


PROFILE_PREVIEW_STATES = (
    ("01-standard", 20000, None, None),
    ("02-40k-mileage-club", 57096, None, None),
    ("03-centurion", 125000, None, None),
    ("04-veteran", 325000, "Veteran", None),
    ("05-elite", 625000, "Elite", None),
    ("06-horizon-elite", 825000, "Elite", None),
    ("07-immortal", 1050000, "Immortal", 1),
)


def load_profile_atlas_cell(path, columns, rows, index, maximum_size):
    """Load one transparent cell from a committed, local-only artwork atlas."""
    if not path.is_file():
        raise FileNotFoundError(f"Profile artwork not found: {path}")
    with Image.open(path) as source:
        source = source.convert("RGBA")
        cell_width = source.width // columns
        cell_height = source.height // rows
        column, row = index % columns, index // columns
        cell = source.crop((column * cell_width, row * cell_height, (column + 1) * cell_width, (row + 1) * cell_height))
        alpha_box = cell.getchannel("A").getbbox()
        if alpha_box:
            cell = cell.crop(alpha_box)
        cell.thumbnail(maximum_size, Image.Resampling.LANCZOS)
        return cell


def load_profile_icon(name, maximum_size):
    icon_order = {"verified": 0, "path": 1, "real_miles": 2, "career": 3, "hall": 4, "achievement": 5, "champion": 6, "brand": 7}
    return load_profile_atlas_cell(PROFILE_ICON_ATLAS_PATH, 4, 2, icon_order[name], maximum_size)


def load_prestige_insignia(index, maximum_size):
    return load_profile_atlas_cell(PROFILE_PRESTIGE_ATLAS_PATH, 7, 1, index, maximum_size)


def build_profile_backdrop(width, height):
    """Load permanent profile art, with a self-contained cinematic fallback."""
    if PROFILE_TEMPLATE_PATH.is_file():
        with Image.open(PROFILE_TEMPLATE_PATH) as template_source:
            return ImageOps.fit(
                template_source.convert("RGBA"),
                (width, height),
                method=Image.Resampling.LANCZOS,
            )

    backdrop = Image.new("RGBA", (width, height), (2, 8, 18, 255))
    draw = ImageDraw.Draw(backdrop, "RGBA")

    # Deep polar-night gradient.
    for y in range(height):
        blend = y / height
        draw.line(
            (0, y, width, y),
            fill=(
                int(3 + 5 * blend),
                int(10 + 15 * blend),
                int(24 + 20 * blend),
                255,
            ),
        )

    # Deterministic stars keep every render stable and inexpensive.
    for index in range(105):
        x = (index * 137 + index * index * 17) % width
        y = (index * 73 + index * index * 7) % 560
        radius = 1 + (index % 7 == 0)
        alpha = 55 + (index * 31) % 130
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=(196, 231, 244, alpha))

    # Layered aurora curtains, created entirely with Pillow for Railway.
    aurora = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    aurora_draw = ImageDraw.Draw(aurora, "RGBA")
    for ribbon, colour in enumerate(((28, 236, 192), (48, 176, 238), (105, 74, 210))):
        upper = []
        lower = []
        base_y = 75 + ribbon * 58
        for x in range(-80, width + 81, 40):
            wave = math.sin((x / 155.0) + ribbon * 1.35) * (34 + ribbon * 5)
            wave += math.sin((x / 67.0) + ribbon) * 11
            upper.append((x, base_y + wave))
            lower.append((x, base_y + 115 + wave + math.sin(x / 90.0) * 24))
        aurora_draw.polygon(
            upper + list(reversed(lower)),
            fill=(*colour, 112 - ribbon * 12),
        )
        aurora_draw.line(upper, fill=(*colour, 180), width=6)
    aurora = aurora.filter(ImageFilter.GaussianBlur(18))
    backdrop.alpha_composite(aurora)

    # A cool horizon bloom adds depth without relying on a downloaded image.
    horizon = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    horizon_draw = ImageDraw.Draw(horizon, "RGBA")
    horizon_draw.ellipse((330, 250, 1270, 780), fill=(30, 142, 174, 58))
    backdrop.alpha_composite(horizon.filter(ImageFilter.GaussianBlur(75)))

    # Layered mountain silhouettes and a road provide the trucking atmosphere.
    draw = ImageDraw.Draw(backdrop, "RGBA")
    draw.polygon(
        [(0, 565), (155, 405), (270, 520), (430, 335), (585, 530),
         (760, 360), (930, 525), (1110, 320), (1315, 520), (1460, 395),
         (1600, 520), (1600, 1000), (0, 1000)],
        fill=(8, 22, 37, 235),
    )
    # Sparse snow caps make the skyline read as mountains rather than a
    # geometric gradient while keeping the foreground dark enough for text.
    draw.polygon([(350, 423), (430, 335), (510, 430), (468, 405), (430, 430), (398, 398)], fill=(143, 185, 196, 72))
    draw.polygon([(1040, 390), (1110, 320), (1182, 404), (1144, 382), (1112, 408), (1080, 374)], fill=(151, 194, 204, 76))
    draw.polygon([(1406, 449), (1460, 395), (1523, 460), (1490, 446), (1461, 462), (1438, 435)], fill=(137, 179, 192, 62))
    draw.polygon(
        [(0, 655), (205, 500), (360, 620), (565, 450), (745, 635),
         (960, 480), (1170, 625), (1390, 455), (1600, 610),
         (1600, 1000), (0, 1000)],
        fill=(4, 14, 26, 248),
    )
    draw.line(
        [(0, 655), (205, 500), (360, 620), (565, 450), (745, 635),
         (960, 480), (1170, 625), (1390, 455), (1600, 610)],
        fill=(44, 133, 157, 105),
        width=3,
    )
    draw.polygon(
        [(510, height), (724, 600), (876, 600), (1090, height)],
        fill=(2, 8, 15, 248),
    )
    draw.line((800, 640, 800, 1000), fill=(213, 235, 236, 115), width=4)
    draw.line((715, 1000, 786, 665), fill=(55, 169, 192, 70), width=3)
    draw.line((885, 1000, 814, 665), fill=(55, 169, 192, 70), width=3)
    for y, half_width in ((704, 5), (750, 8), (812, 12), (898, 18)):
        draw.rounded_rectangle(
            (800 - half_width, y, 800 + half_width, y + 20 + half_width),
            radius=4,
            fill=(224, 238, 232, 150),
        )
    draw.ellipse((756, 610, 790, 638), fill=(123, 229, 239, 95))
    draw.ellipse((810, 610, 844, 638), fill=(238, 196, 102, 90))
    return backdrop


def load_profile_badge(threshold, maximum_size):
    """Load the exact committed PNG for a configured progression rank."""
    badge_path = BADGE_DIRECTORY / PROGRESSION_BADGES[threshold]
    if not badge_path.is_file():
        raise FileNotFoundError(f"Progression badge not found: {badge_path}")
    with Image.open(badge_path) as badge_source:
        badge = badge_source.convert("RGBA")
        badge.thumbnail(maximum_size, Image.Resampling.LANCZOS)
    return badge


def render_driver_profile_png(avatar_bytes, discord_name, trucksbook_name, real_miles):
    """Render the legacy cinematic card from read-only values."""
    if Image is None:
        raise RuntimeError("Pillow is not installed")

    current_miles, _, current_rank_name = get_progression_role(real_miles)
    next_role = get_next_progression_role(real_miles)
    width, height = 1600, 1000
    card = build_profile_backdrop(width, height)

    # Dark veil and metallic outer frame keep text legible over the scenery.
    veil = Image.new("RGBA", (width, height), (1, 8, 17, 80))
    card.alpha_composite(veil)
    draw = ImageDraw.Draw(card, "RGBA")
    draw.rounded_rectangle((20, 20, 1580, 980), 30, fill=(2, 10, 21, 100), outline=(72, 205, 226, 205), width=3)
    draw.rounded_rectangle((28, 28, 1572, 972), 26, outline=(191, 151, 63, 105), width=1)

    white = (235, 244, 247, 255)
    ice = (104, 215, 230, 255)
    muted = (147, 178, 192, 255)
    gold = (226, 181, 75, 255)
    title_font = load_profile_font(38, bold=True)
    heading_font = load_profile_font(17, bold=True)
    value_font = load_profile_font(28, bold=True)
    small_font = load_profile_font(14)

    # Brand masthead.
    profile_text(draw, (55, 45), "A&T TRANSPORT LTD", title_font, white)
    profile_text(draw, (55, 91), "DRIVEN BEYOND HORIZONS", load_profile_font(15, bold=True), gold)
    profile_text(draw, (1545, 55), "DRIVER PROFILE", load_profile_font(18, bold=True), ice, anchor="ra")
    draw.line((55, 116, 1545, 116), fill=(69, 205, 225, 210), width=3)
    draw.line((55, 122, 1545, 122), fill=(223, 177, 69, 75), width=1)

    # Three primary zones: identity, rank hero and complete ladder.
    profile_panel(draw, (40, 145, 365, 650), radius=24)
    profile_panel(draw, (385, 145, 965, 650), radius=24)
    profile_panel(draw, (985, 145, 1560, 950), radius=24)
    profile_panel(draw, (40, 670, 965, 950), radius=24)

    # Compact driver identity, leaving the badge as the visual hero.
    with Image.open(BytesIO(avatar_bytes)) as avatar_source:
        avatar = rounded_profile_image(avatar_source, (142, 142), 71)
    avatar_glow = Image.new("RGBA", (170, 170), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(avatar_glow, "RGBA")
    glow_draw.ellipse((10, 10, 160, 160), outline=(74, 221, 235, 165), width=10)
    avatar_glow = avatar_glow.filter(ImageFilter.GaussianBlur(8))
    card.alpha_composite(avatar_glow, (118, 175))
    card.alpha_composite(avatar, (132, 189))
    draw.ellipse((128, 185, 278, 335), outline=(95, 225, 236, 240), width=4)

    discord_font = fit_profile_text(draw, discord_name, 275, 27, bold=True)
    trucksbook_font = fit_profile_text(draw, trucksbook_name, 275, 21, bold=True)
    profile_text(draw, (202, 370), discord_name, discord_font, white, anchor="ma")
    profile_text(draw, (202, 410), "DISCORD DRIVER", small_font, ice, anchor="ma", shadow=0)
    draw.line((78, 438, 327, 438), fill=(84, 154, 174, 100), width=1)
    profile_text(draw, (202, 475), trucksbook_name, trucksbook_font, white, anchor="ma")
    profile_text(draw, (202, 509), "LINKED TRUCKSBOOK NAME", small_font, muted, anchor="ma", shadow=0)
    profile_text(draw, (202, 568), f"{real_miles:,}", load_profile_font(34, bold=True), gold, anchor="ma")
    profile_text(draw, (202, 610), "LIVE REAL MILES", heading_font, ice, anchor="ma", shadow=0)

    # Current-rank centerpiece uses the exact committed badge artwork.
    current_badge = load_profile_badge(current_miles, (315, 275))
    badge_x = 675 - current_badge.width // 2
    badge_y = 179 + (275 - current_badge.height) // 2
    glow = Image.new("RGBA", (390, 330), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow, "RGBA")
    glow_draw.ellipse((55, 35, 335, 305), fill=(24, 181, 214, 68))
    glow = glow.filter(ImageFilter.GaussianBlur(35))
    card.alpha_composite(glow, (480, 150))
    card.alpha_composite(current_badge, (badge_x, badge_y))
    profile_text(draw, (675, 166), "CURRENT PROGRESSION RANK", heading_font, ice, anchor="ma", shadow=0)
    rank_font = fit_profile_text(draw, current_rank_name.upper(), 515, 37, bold=True)
    profile_text(draw, (675, 476), current_rank_name.upper(), rank_font, white, anchor="ma")

    if next_role is None:
        next_miles = PROGRESSION_ROLES[-1][0]
        next_name = "Maximum rank achieved"
        miles_remaining = 0
        progress = 1.0
        progress_caption = f"{real_miles:,} REAL MILES  •  LEGENDARY STATUS"
    else:
        next_miles, _, next_name = next_role
        miles_remaining = max(next_miles - real_miles, 0)
        stage_span = max(next_miles - current_miles, 1)
        progress = min(max((real_miles - current_miles) / stage_span, 0.0), 1.0)
        progress_caption = f"{real_miles:,}  /  {next_miles:,} REAL MILES"
    next_font = fit_profile_text(draw, next_name.upper(), 290, 20, bold=True)
    profile_text(draw, (430, 539), "NEXT RANK", small_font, muted, shadow=0)
    profile_text(draw, (430, 566), next_name.upper(), next_font, white)
    profile_text(draw, (919, 539), "MILES REMAINING", small_font, muted, anchor="ra", shadow=0)
    profile_text(draw, (919, 566), f"{miles_remaining:,}", value_font, gold, anchor="ra")

    bar_left, bar_top, bar_right, bar_bottom = 430, 596, 920, 618
    draw.rounded_rectangle((bar_left - 3, bar_top - 3, bar_right + 3, bar_bottom + 3), 14, fill=(35, 99, 119, 75))
    draw.rounded_rectangle((bar_left, bar_top, bar_right, bar_bottom), 11, fill=(15, 43, 59, 245), outline=(78, 151, 174, 180), width=1)
    filled_right = bar_left + int((bar_right - bar_left) * progress)
    if filled_right > bar_left:
        draw.rounded_rectangle((bar_left, bar_top, max(filled_right, bar_left + 22), bar_bottom), 11, fill=(46, 211, 220, 255))
        draw.line((bar_left + 10, bar_top + 4, max(filled_right - 10, bar_left + 12), bar_top + 4), fill=(188, 255, 250, 180), width=2)
    profile_text(draw, (bar_left, 626), progress_caption, load_profile_font(13, bold=True), muted, shadow=0)
    profile_text(draw, (bar_right, 626), f"{progress * 100:.1f}%", load_profile_font(14, bold=True), gold, anchor="ra", shadow=0)

    # Recent earned milestones are intentionally large; the ladder records all ranks.
    earned = [role for role in PROGRESSION_ROLES if role[0] <= real_miles]
    shown = earned[-6:]
    profile_text(draw, (75, 694), "EARNED MILESTONES", load_profile_font(20, bold=True), ice)
    profile_text(draw, (930, 699), f"{len(earned)} UNLOCKED", load_profile_font(14, bold=True), gold, anchor="ra", shadow=0)
    slot_width = 140
    start_x = 72
    for index, (threshold, _, rank_name) in enumerate(shown):
        centre_x = start_x + index * slot_width + 62
        earned_badge = load_profile_badge(threshold, (112, 112))
        card.alpha_composite(earned_badge, (centre_x - earned_badge.width // 2, 735 + (112 - earned_badge.height) // 2))
        milestone_font = fit_profile_text(draw, rank_name, 128, 13, bold=True)
        profile_text(draw, (centre_x, 858), rank_name.upper(), milestone_font, white, anchor="ma", shadow=1)
        profile_text(draw, (centre_x, 883), f"{threshold:,} MI", load_profile_font(13, bold=True), gold, anchor="ma", shadow=0)
    if len(earned) > len(shown):
        profile_text(draw, (75, 922), f"+ {len(earned) - len(shown)} EARLIER MILESTONES RECORDED", load_profile_font(13, bold=True), muted, shadow=0)

    # Complete illustrated company-wide ladder, matching the reference's gallery.
    profile_text(draw, (1020, 170), "PROGRESSION RANKS", load_profile_font(22, bold=True), white)
    profile_text(draw, (1525, 174), "0 — 1,000,000 REAL MILES", load_profile_font(13, bold=True), gold, anchor="ra", shadow=0)
    draw.line((1020, 207, 1525, 207), fill=(76, 184, 204, 150), width=2)
    for index, (threshold, _, rank_name) in enumerate(PROGRESSION_ROLES):
        column = index % 5
        row = index // 5
        left = 1007 + column * 106
        top = 224 + row * 139
        centre_x = left + 48
        is_current = threshold == current_miles
        is_earned = threshold <= real_miles
        if is_current:
            draw.rounded_rectangle((left - 4, top - 5, left + 100, top + 128), 12, fill=(20, 105, 126, 120), outline=(91, 227, 233, 235), width=2)
        ladder_badge = load_profile_badge(threshold, (88, 86))
        if not is_earned:
            dimmer = Image.new("RGBA", ladder_badge.size, (3, 10, 18, 105))
            ladder_badge = Image.alpha_composite(ladder_badge, dimmer)
        card.alpha_composite(
            ladder_badge,
            (centre_x - ladder_badge.width // 2, top + (86 - ladder_badge.height) // 2),
        )
        threshold_colour = gold if is_current else ((89, 222, 202, 255) if is_earned else muted)
        draw.rounded_rectangle(
            (centre_x - 43, top + 92, centre_x + 43, top + 116),
            6,
            fill=(4, 21, 34, 225),
            outline=(49, 139, 163, 160),
            width=1,
        )
        profile_text(draw, (centre_x, top + 104), f"{threshold:,}", load_profile_font(12, bold=True), threshold_colour, anchor="mm", shadow=1)

    profile_text(draw, (1525, 925), "LIVE PROGRESSION  •  READ-ONLY", load_profile_font(12, bold=True), muted, anchor="ra", shadow=0)

    output = BytesIO()
    card.convert("RGB").save(output, format="PNG", optimize=True, compress_level=7)
    output.seek(0)
    return output


def render_driver_profile_v5_png(avatar_bytes, discord_name, profile):
    """Render the final cinematic profile from read-only driver values."""
    if Image is None:
        raise RuntimeError("Pillow is not installed")

    trucksbook_name = profile["trucksbook_name"]
    real_miles = profile["real_miles"]
    current_miles, _, current_rank_name = get_progression_role(real_miles)
    next_role = get_next_progression_role(real_miles)
    prestige = profile_prestige_theme(
        real_miles,
        profile.get("hall_of_fame_tier"),
    )
    updated_at = datetime.now(UK_TIMEZONE)
    updated_label = updated_at.strftime("%d %b %Y • %H:%M %Z").upper()
    width, height = 1600, 1200
    card = build_profile_backdrop(width, height)
    # Preserve the full-canvas scenery; only a light vignette is applied here.
    vignette = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    vignette_draw = ImageDraw.Draw(vignette, "RGBA")
    for inset in range(0, 180, 12):
        alpha = max(0, 24 - inset // 9)
        vignette_draw.rounded_rectangle(
            (inset, inset, width - inset, height - inset),
            radius=40,
            outline=(0, 3, 10, alpha),
            width=24,
        )
    profile_composite(card, vignette)
    prestige_wash = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    prestige_draw = ImageDraw.Draw(prestige_wash, "RGBA")
    prestige_draw.ellipse(
        (280, -270, 1450, 720),
        fill=prestige["glow"],
    )
    prestige_draw.ellipse((90, -220, 1510, 610), fill=prestige["aurora"])
    if real_miles >= 500000:
        prestige_draw.arc(
            (1110, -110, 1690, 470),
            90,
            278,
            fill=(*prestige["accent"][:3], 115),
            width=8,
        )
    profile_composite(card, prestige_wash.filter(ImageFilter.GaussianBlur(70)))
    treatment_level = prestige["index"]

    # Prestige atmosphere is deliberately painted before every information
    # panel.  This preserves the frozen geometry and readability while making
    # the seven states recognisable from their silhouette and sky treatment.
    atmosphere = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    atmosphere_draw = ImageDraw.Draw(atmosphere, "RGBA")
    if treatment_level == 0:
        atmosphere_draw.arc((190, -150, 1410, 560), 198, 342, fill=(153, 202, 216, 38), width=3)
    elif treatment_level == 2:
        for inset in (0, 22, 44):
            atmosphere_draw.arc((300 + inset, -160 + inset, 1300 - inset, 510), 205, 335, fill=(232, 188, 86, 31), width=3)
    elif treatment_level == 3:
        atmosphere_draw.rectangle((0, 0, width, height), fill=(0, 5, 13, 24))
        for x in (82, 1518):
            for y in range(210, 990, 112):
                atmosphere_draw.polygon(((x, y - 13), (x + 9, y), (x, y + 13), (x - 9, y)), outline=(215, 181, 105, 82))
    elif treatment_level == 4:
        atmosphere_draw.arc((-80, 80, 1680, 970), 205, 335, fill=(238, 190, 78, 74), width=7)
        atmosphere_draw.line((250, 620, 1350, 620), fill=(238, 190, 78, 42), width=3)
    elif treatment_level >= 5:
        star_positions = ((126, 178), (246, 86), (388, 230), (520, 72), (1044, 180), (1190, 74), (1348, 218), (1480, 104))
        for star_x, star_y in star_positions:
            radius = 3 if treatment_level == 5 else 5
            atmosphere_draw.line((star_x - radius * 2, star_y, star_x + radius * 2, star_y), fill=(*prestige["secondary"][:3], 115), width=1)
            atmosphere_draw.line((star_x, star_y - radius * 2, star_x, star_y + radius * 2), fill=(*prestige["accent"][:3], 125), width=1)
        atmosphere_draw.arc((-130, -260, 1730, 920), 198, 342, fill=(*prestige["accent"][:3], 100), width=7 if treatment_level == 5 else 10)
        if treatment_level == 6:
            atmosphere_draw.arc((-70, -205, 1670, 865), 201, 339, fill=(*prestige["secondary"][:3], 116), width=5)
            atmosphere_draw.ellipse((610, -195, 990, 185), outline=(250, 225, 144, 80), width=5)
    profile_composite(card, atmosphere)
    draw = ProfileCanvasDraw(card)

    white = (238, 246, 249, 255)
    ice = (91, 218, 242, 255)
    muted = (157, 186, 199, 255)
    gold = prestige["accent"]
    teal = prestige["secondary"]

    draw.rounded_rectangle((14, 14, 1586, 1186), 28, outline=prestige["frame"], width=3)
    draw.rounded_rectangle((22, 22, 1578, 1178), 23, outline=(*gold[:3], 125), width=1)
    for rune_index in range(prestige["runes"]):
        inset = 31 + rune_index * 7
        draw.line((inset, 165, inset, 1035), fill=(*teal[:3], 70 + rune_index * 15), width=1)
        draw.line((1600 - inset, 165, 1600 - inset, 1035), fill=(*gold[:3], 65 + rune_index * 15), width=1)
    # Each prestige tier changes the whole card, not only its label. The
    # progressively denser corner rails and Nordic diamonds are deliberately
    # restrained so the shared A&T composition remains intact.
    if treatment_level:
        for ornament in range(1, treatment_level + 1):
            y = 188 + ornament * 78
            size = 7 + ornament
            for x, colour in ((36 + ornament * 7, teal), (1564 - ornament * 7, gold)):
                draw.polygon(
                    ((x, y - size), (x + size, y), (x, y + size), (x - size, y)),
                    outline=(*colour[:3], 90 + ornament * 12),
                )
    if treatment_level >= 4:
        draw.arc((7, 6, 250, 249), 183, 276, fill=(*gold[:3], 185), width=4)
        draw.arc((1350, 6, 1593, 249), 264, 357, fill=(*teal[:3], 185), width=4)
    if treatment_level == 6:
        draw.rounded_rectangle((28, 28, 1572, 1172), 22, outline=(*teal[:3], 165), width=2)
    # Frosted glass is deliberately local, leaving the aurora and mountain
    # skyline visible across the poster instead of recreating a dashboard.
    draw.rounded_rectangle((43, 39, 947, 139), 20, fill=(2, 10, 20, 102), outline=(83, 195, 218, 95), width=1)
    draw.rounded_rectangle((43, 163, 358, 677), 24, fill=(2, 10, 20, 118), outline=(83, 195, 218, 100), width=1)
    draw.rounded_rectangle((376, 610, 947, 758), 24, fill=(2, 10, 20, 112), outline=(83, 195, 218, 100), width=1)
    draw.rounded_rectangle((43, 770, 947, 960), 22, fill=(2, 10, 20, 132), outline=(83, 195, 218, 105), width=1)
    draw.rounded_rectangle((974, 24, 1574, 1176), 24, fill=(1, 9, 18, 128), outline=(41, 142, 178, 145), width=2)

    brand_icon = load_profile_icon("brand", (58, 58))
    profile_composite(card, brand_icon, (64, 51))
    profile_text(draw, (132, 58), "A&T TRANSPORT LTD", load_profile_font(36, True), white)
    verified_icon = load_profile_icon("verified", (34, 34))
    profile_composite(card, verified_icon, (72, 96))
    profile_text(draw, (112, 103), "OFFICIAL VERIFIED DRIVER PROFILE - DRIVEN BEYOND HORIZONS", load_profile_font(14, True), ice, shadow=0)
    draw.line((73, 124, 918, 124), fill=(73, 205, 229, 185), width=2)

    # The complete transparent insignia is contained inside a dedicated header
    # safe area.  Keeping the label above the divider prevents every prestige
    # state (not only 40K) from being clipped or visually squeezed.
    prestige_centre_x = 829
    prestige_insignia = load_prestige_insignia(prestige["index"], (112, 64))
    prestige_insignia_x = prestige_centre_x - prestige_insignia.width // 2
    prestige_insignia_y = 43 + (64 - prestige_insignia.height) // 2
    profile_composite(card, prestige_insignia, (prestige_insignia_x, prestige_insignia_y))
    prestige_label, prestige_font = fit_profile_label(
        draw, prestige["name"], 208, 14, True, min_size=11
    )
    profile_text(draw, (prestige_centre_x, 106), prestige_label, prestige_font, gold, anchor="ma", shadow=0)

    with Image.open(BytesIO(avatar_bytes)) as avatar_source:
        avatar = rounded_profile_image(avatar_source, (152, 152), 76)
    avatar_glow = Image.new("RGBA", (172, 172), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(avatar_glow, "RGBA")
    glow_draw.ellipse((14, 14, 158, 158), outline=(57, 226, 238, 205), width=12)
    profile_composite(card, avatar_glow.filter(ImageFilter.GaussianBlur(10)), (114, 181))
    profile_composite(card, avatar, (124, 191))
    draw.ellipse((120, 187, 280, 347), outline=(121, 236, 242, 245), width=4)

    safe_discord_name = sanitise_profile_name(discord_name)
    safe_trucksbook_name = sanitise_profile_name(trucksbook_name, "UNLINKED DRIVER")
    safe_discord_name, discord_font = fit_profile_label(
        draw, safe_discord_name, 276, 66, True, min_size=18
    )
    safe_trucksbook_name, trucksbook_font = fit_profile_label(
        draw, safe_trucksbook_name, 270, 21, True, min_size=12
    )
    profile_text(draw, (200, 388), safe_discord_name, discord_font, white, anchor="mm", shadow=3)
    profile_text(draw, (200, 431), "DISCORD DRIVER", load_profile_font(13, True), ice, anchor="ma", shadow=0)
    draw.line((78, 455, 323, 455), fill=(91, 197, 214, 130), width=1)
    accounts = profile_linked_accounts(profile)
    heading = "LINKED ACCOUNTS" if len(accounts)>1 else accounts[0]['provider'].upper()+" DRIVER"
    profile_text(draw,(200,480),heading,load_profile_font(12,True),ice,anchor="ma",shadow=0)
    if len(accounts)>1:
        for index,account in enumerate(accounts):
            label = f"{account['provider']}: {account['name']}"
            if account['account_id']:label += f" | {account['account_id']}"
            label,font=fit_profile_label(draw,sanitise_profile_name(label),270,13,True,min_size=9)
            profile_text(draw,(200,510+index*23),label,font,muted,anchor="ma",shadow=0)
    else:
        profile_text(draw,(200,515),safe_trucksbook_name,trucksbook_font,muted,anchor="ma")
        if accounts[0]['account_id']:
            profile_text(draw,(200,535),f"ID {accounts[0]['account_id']}",load_profile_font(11),muted,anchor="ma",shadow=0)
    draw.line((78, 552, 323, 552), fill=(91, 197, 214, 90), width=1)
    identity_verified = load_profile_icon("verified", (45, 45))
    profile_composite(card, identity_verified, (92, 554))
    profile_text(draw, (222, 578), "VERIFIED A&T DRIVER", load_profile_font(14, True), gold, anchor="ma", shadow=0)
    profile_text(draw, (200, 617), prestige["recognition"], fit_profile_text(draw, prestige["recognition"], 270, 12, True), teal, anchor="ma", shadow=0)

    current_badge = load_profile_badge(current_miles, (535, 478))
    hero_x = 659
    badge_x = hero_x - current_badge.width // 2
    badge_y = 164 + (286 - current_badge.height) // 2
    glow = Image.new("RGBA", (590, 465), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow, "RGBA")
    cyan_glow_alpha = {0: 92, 1: 145, 2: 150, 3: 126, 4: 158, 5: 178, 6: 195}[treatment_level]
    gold_glow_alpha = {0: 22, 1: 62, 2: 74, 3: 82, 4: 96, 5: 108, 6: 135}[treatment_level]
    glow_draw.ellipse((50, 15, 540, 450), fill=(24, 190, 221, cyan_glow_alpha))
    glow_draw.ellipse((115, 55, 475, 420), fill=(236, 184, 68, gold_glow_alpha))
    profile_composite(card, glow.filter(ImageFilter.GaussianBlur(40)), (364, 118))
    profile_composite(card, current_badge, (badge_x, badge_y))
    profile_text(draw, (hero_x, 160), "CURRENT A&T RANK", load_profile_font(15, True), ice, anchor="ma", shadow=0)
    # A local glass ribbon protects the two hero lines from bright Aurora
    # artwork at Discord/mobile scale without hiding the surrounding scenery.
    draw.rounded_rectangle(
        (390, 468, 928, 589),
        22,
        fill=(0, 7, 16, 178),
        outline=(*teal[:3], 128),
        width=1,
    )
    hero_rank_label, hero_rank_font = fit_profile_label(
        draw, current_rank_name.upper(), 510, 72, True, min_size=29
    )
    profile_text(draw, (hero_x, 505), hero_rank_label, hero_rank_font, white, anchor="mm", shadow=3)
    mileage_headline = f"{real_miles:,} VERIFIED REAL MILES"
    profile_text(
        draw,
        (hero_x, 559),
        mileage_headline,
        fit_profile_text(draw, mileage_headline, 510, 54, True, min_size=27),
        gold,
        anchor="mm",
        shadow=3,
    )

    if next_role is None:
        next_miles = PROGRESSION_ROLES[-1][0]
        next_name = "Path to Immortal Complete"
        miles_remaining = 0
        progress = 1.0
        progress_caption = f"{real_miles:,} VERIFIED REAL MILES  •  DRIVEN BEYOND HORIZONS"
    else:
        next_miles, _, next_name = next_role
        miles_remaining = max(next_miles - real_miles, 0)
        stage_span = max(next_miles - current_miles, 1)
        progress = min(max((real_miles - current_miles) / stage_span, 0.0), 1.0)
        progress_caption = f"{real_miles:,} / {next_miles:,} VERIFIED REAL MILES"

    if next_role is None:
        path_icon = load_profile_icon("path", (62, 62))
        profile_composite(card, path_icon, (394, 615))
        profile_text(draw, (659, 626), "PATH TO IMMORTAL COMPLETE", load_profile_font(23, True), gold, anchor="ma")
        profile_text(draw, (659, 658), "1,000,000+ VERIFIED REAL MILES", load_profile_font(14, True), white, anchor="ma", shadow=0)
    else:
        profile_text(draw, (407, 626), "NEXT RANK", load_profile_font(12, True), ice, shadow=0)
        next_rank_label, next_rank_font = fit_profile_label(
            draw, next_name.upper(), 320, 22, True, min_size=13
        )
        profile_text(draw, (407, 652), next_rank_label, next_rank_font, white)
        profile_text(draw, (916, 626), "MILES REMAINING", load_profile_font(12, True), ice, anchor="ra", shadow=0)
        remaining_label = f"{miles_remaining:,}"
        profile_text(draw, (916, 652), remaining_label, fit_profile_text(draw, remaining_label, 180, 26, True, min_size=18), gold, anchor="ra")

    bar_left, bar_top, bar_right, bar_bottom = 407, 687, 916, 713
    draw.rounded_rectangle((bar_left - 4, bar_top - 4, bar_right + 4, bar_bottom + 4), 16, fill=(31, 142, 171, 90))
    draw.rounded_rectangle((bar_left, bar_top, bar_right, bar_bottom), 13, fill=(8, 29, 43, 245), outline=(98, 197, 218, 220), width=2)
    filled_right = bar_left + int((bar_right - bar_left) * progress)
    if filled_right > bar_left:
        draw.rounded_rectangle((bar_left, bar_top, max(filled_right, bar_left + 27), bar_bottom), 13, fill=(48, 219, 223, 255))
        draw.line((bar_left + 12, bar_top + 5, max(filled_right - 10, bar_left + 14), bar_top + 5), fill=(215, 255, 251, 205), width=3)
    profile_text(draw, (bar_left, 739), progress_caption, load_profile_font(12, True), white, shadow=1)
    profile_text(
        draw,
        (bar_right, 739),
        "COMPLETE" if next_role is None else f"{progress * 100:.1f}% TO NEXT RANK",
        fit_profile_text(draw, "COMPLETE" if next_role is None else f"{progress * 100:.1f}% TO NEXT RANK", 245, 17, True, min_size=12),
        gold,
        anchor="ra",
    )

    milestone_thresholds = (25000, 50000, 100000, 500000, 1000000)
    profile_text(draw, (69, 787), "CAREER MILESTONES", load_profile_font(20, True), white)
    unlocked_milestones = sum(real_miles >= threshold for threshold in milestone_thresholds)
    profile_text(draw, (920, 791), f"{unlocked_milestones} / 5 UNLOCKED", load_profile_font(13, True), teal, anchor="ra", shadow=0)
    role_names = {threshold: rank_name for threshold, _, rank_name in PROGRESSION_ROLES}
    for index, threshold in enumerate(milestone_thresholds):
        centre_x = 136 + index * 177
        is_earned = real_miles >= threshold
        milestone_badge = load_profile_badge(threshold, (145, 112))
        if not is_earned:
            greyscale = ImageOps.grayscale(milestone_badge).convert("RGBA")
            greyscale.putalpha(milestone_badge.getchannel("A").point(lambda alpha: int(alpha * 0.52)))
            milestone_badge = greyscale
        else:
            earned_glow = Image.new("RGBA", (160, 126), (0, 0, 0, 0))
            earned_glow_draw = ImageDraw.Draw(earned_glow, "RGBA")
            earned_glow_draw.ellipse((18, 12, 142, 118), fill=(35, 211, 220, 72))
            profile_composite(card, earned_glow.filter(ImageFilter.GaussianBlur(18)), (centre_x - 80, 800))
        profile_composite(card,
            milestone_badge,
            (centre_x - milestone_badge.width // 2, 802 + (112 - milestone_badge.height) // 2),
        )
        label_colour = white if is_earned else muted
        threshold_colour = gold if is_earned else (104, 122, 132, 255)
        milestone_label, milestone_font = fit_profile_label(
            draw, role_names[threshold].upper(), 165, 13, True, min_size=10
        )
        profile_text(draw, (centre_x, 914), milestone_label, milestone_font, label_colour, anchor="ma", shadow=1)
        profile_text(draw, (centre_x, 938), f"{threshold:,} MI", load_profile_font(12, True), threshold_colour, anchor="ma", shadow=0)

    path_header_icon = load_profile_icon("path", (45, 45))
    profile_composite(card, path_header_icon, (1010, 37))
    profile_text(draw, (1290, 48), "PATH TO IMMORTAL", load_profile_font(27, True), white, anchor="ma")
    profile_text(draw, (1274, 84), "0 — 1,000,000 REAL MILES", load_profile_font(15, True), gold, anchor="ma", shadow=1)
    draw.line((1006, 114, 1541, 114), fill=(76, 195, 219, 190), width=2)
    for index, (threshold, _, rank_name) in enumerate(PROGRESSION_ROLES):
        column, row = index % 5, index // 5
        left, top = 992 + column * 111, 128 + row * 157
        centre_x = left + 50
        is_current = threshold == current_miles
        is_earned = threshold <= real_miles
        if is_current:
            current_tile_glow = Image.new("RGBA", (122, 164), (0, 0, 0, 0))
            current_tile_draw = ImageDraw.Draw(current_tile_glow, "RGBA")
            current_tile_draw.rounded_rectangle(
                (8, 8, 114, 156), 16, outline=(*teal[:3], 185), width=7
            )
            profile_composite(
                card,
                current_tile_glow.filter(ImageFilter.GaussianBlur(8)),
                (left - 11, top - 12),
            )
            draw.rounded_rectangle((left - 3, top - 4, left + 103, top + 145), 13, fill=(15, 94, 121, 105), outline=(93, 231, 239, 240), width=2)
        elif is_earned:
            draw.rounded_rectangle((left - 2, top - 3, left + 102, top + 144), 13, fill=(8, 51, 64, 45), outline=(56, 177, 183, 90), width=1)
        ladder_badge = load_profile_badge(threshold, (99, 112))
        if not is_earned:
            greyscale = ImageOps.grayscale(ladder_badge).convert("RGBA")
            greyscale.putalpha(ladder_badge.getchannel("A").point(lambda alpha: int(alpha * 0.46)))
            ladder_badge = greyscale
        profile_composite(card, ladder_badge, (centre_x - ladder_badge.width // 2, top + (112 - ladder_badge.height) // 2))
        if is_current:
            draw.rounded_rectangle(
                (centre_x - 43, top + 4, centre_x + 43, top + 26),
                7,
                fill=(4, 29, 40, 225),
                outline=(*gold[:3], 235),
                width=1,
            )
            profile_text(
                draw,
                (centre_x, top + 15),
                "PATH COMPLETE" if treatment_level == 6 else "YOU ARE HERE",
                load_profile_font(9, True),
                gold,
                anchor="mm",
                shadow=0,
            )
        threshold_colour = gold if is_current else (teal if is_earned else muted)
        draw.rounded_rectangle((centre_x - 43, top + 116, centre_x + 43, top + 140), 6, fill=(4, 21, 34, 178), outline=(49, 139, 163, 145), width=1)
        profile_text(draw, (centre_x, top + 128), f"{threshold:,}", load_profile_font(12, True), threshold_colour, anchor="mm", shadow=1)

    # Permanent records live beneath the complete badge ladder. Convoy UI is
    # deliberately absent until that project has a production data source.
    draw.line((1014, 904, 1535, 904), fill=(73, 180, 207, 120), width=1)
    achievement_icon = load_profile_icon("achievement", (28, 28))
    profile_composite(card, achievement_icon, (1014, 910))
    profile_text(draw, (1050, 916), "PERMANENT MILEAGE ACHIEVEMENTS", load_profile_font(13, True), white)
    earned_achievements = set(profile["permanent_achievements"])
    for index, (threshold, _, _) in enumerate(ACHIEVEMENT_ROLES):
        short_label = "1M" if threshold == 1000000 else f"{threshold // 1000}K"
        is_earned = threshold in earned_achievements
        centre_x = 1048 + index * 91
        medallion = load_profile_icon("achievement", (42, 36))
        if not is_earned:
            medallion = ImageOps.grayscale(medallion).convert("RGBA")
            medallion.putalpha(medallion.getchannel("A").point(lambda alpha: int(alpha * 0.40)))
        elif index:
            # Higher permanent milestones retain the same local A&T medal
            # family while gaining increasingly elaborate rings and points.
            evolved_medallion = Image.new("RGBA", (54, 42), (0, 0, 0, 0))
            evolved_draw = ImageDraw.Draw(evolved_medallion, "RGBA")
            evolved_draw.ellipse((8 - index // 2, 2, 46 + index // 2, 40), outline=(*gold[:3], 150 + index * 16), width=1 + index // 2)
            if index >= 2:
                evolved_draw.polygon(((27, 0), (31, 6), (27, 10), (23, 6)), fill=(*teal[:3], 205))
            if index >= 4:
                evolved_draw.line((3, 21, 51, 21), fill=(*gold[:3], 145), width=2)
            evolved_medallion.alpha_composite(medallion, ((54 - medallion.width) // 2, (42 - medallion.height) // 2))
            medallion = evolved_medallion
        profile_composite(card, medallion, (centre_x - medallion.width // 2, 940))
        draw.rounded_rectangle((centre_x - 30, 981, centre_x + 30, 1005), 8, fill=(4, 18, 28, 220), outline=(*gold[:3], 210) if is_earned else (85, 102, 112, 120), width=1)
        profile_text(draw, (centre_x, 993), short_label, load_profile_font(12, True), gold if is_earned else muted, anchor="mm", shadow=1)

    hall_tier = (profile["hall_of_fame_tier"] or "").casefold()
    if hall_tier == "immortal" or profile["immortal_number"] is not None:
        hall_text = "A&T HALL OF FAME - IMMORTAL"
        registry_prefix = "SAMPLE IMMORTAL REGISTRY" if profile.get("is_preview") else "IMMORTAL REGISTRY"
        if profile["immortal_number"] is None:
            hall_subtext = "PERMANENT IMMORTAL REGISTRY"
        else:
            hall_subtext = f"{registry_prefix} #{profile['immortal_number']:03d}"
    elif hall_tier == "elite":
        hall_text = "A&T HALL OF FAME - ELITE"
        hall_subtext = "HORIZON ELITE HONOURS" if treatment_level == 5 else "HALF-MILLION LEGEND"
    elif hall_tier == "veteran":
        hall_text, hall_subtext = "A&T HALL OF FAME - VETERAN", "QUARTER-MILLION INDUCTEE"
    else:
        hall_text, hall_subtext = "A&T HALL OF FAME", "NOT YET INDUCTED"
    is_hall_member = hall_tier in {"veteran", "elite", "immortal"} or profile["immortal_number"] is not None
    draw.rounded_rectangle((1011, 1010, 1537, 1096), 18, fill=(20, 39, 43, 205) if is_hall_member else (5, 19, 31, 185), outline=(*gold[:3], 220) if is_hall_member else (74, 142, 162, 125), width=2)
    hall_icon = load_profile_icon("hall", (68, 68))
    if not is_hall_member:
        hall_icon = ImageOps.grayscale(hall_icon).convert("RGBA")
        hall_icon.putalpha(hall_icon.getchannel("A").point(lambda alpha: int(alpha * 0.42)))
    profile_composite(card, hall_icon, (1022, 1018))
    profile_text(draw, (1100, 1042), hall_text, fit_profile_text(draw, hall_text, 415, 23, True), gold if is_hall_member else white)
    profile_text(draw, (1100, 1073), hall_subtext, fit_profile_text(draw, hall_subtext, 415, 13, True), teal if is_hall_member else muted, shadow=0)
    profile_text(draw, (1274, 1117), "DRIVEN BEYOND HORIZONS", load_profile_font(13, True), ice, anchor="ma", shadow=0)
    profile_text(draw, (1274, 1137), "TOGETHER WE DRIVE  •  TOGETHER WE CONQUER", load_profile_font(10, True), muted, anchor="ma", shadow=0)
    profile_text(draw, (1274, 1152), f"LIVE A&T DRIVER RECORD - UPDATED {updated_label}", load_profile_font(10, True), muted, anchor="ma", shadow=0)

    # Career statistics are a single dynamic overlay over the permanent art.
    draw.rounded_rectangle((43, 980, 947, 1170), 22, fill=(2, 10, 20, 152), outline=(83, 195, 218, 120), width=1)
    career_icon = load_profile_icon("career", (42, 42))
    profile_composite(card, career_icon, (65, 987))
    profile_text(draw, (114, 1003), "VERIFIED CAREER RECORD", load_profile_font(19, True), white)
    stat_items = (
        ("REAL JOBS", f"{profile['jobs_completed']:,}", ""),
        ("AVERAGE JOB", f"{profile['average_job_distance']:,} MI", ""),
        ("LONGEST JOB", f"{profile['longest_job_distance']:,} MI", "PERSONAL BEST"),
        ("WEEKLY WINS", f"{profile['weekly_wins']:,}", "WEEKLY CHAMPION"),
        ("DRIVER OF MONTH", f"{profile['monthly_wins']:,}", "MONTHLY WINNER"),
    )
    for index, (label, value, ribbon) in enumerate(stat_items):
        centre_x = 130 + index * 178
        draw.rounded_rectangle((centre_x - 78, 1033, centre_x + 78, 1130), 15, fill=(5, 24, 38, 205), outline=(62, 166, 190, 125), width=1)
        if index >= 3:
            champion_icon = load_profile_icon("champion", (36, 36))
            profile_composite(card, champion_icon, (centre_x - 70, 1043))
        profile_text(draw, (centre_x, 1063), value, fit_profile_text(draw, value, 128 if index >= 3 else 145, 28, True), gold, anchor="ma")
        profile_text(draw, (centre_x, 1094), label, fit_profile_text(draw, label, 142, 10, True), ice, anchor="ma", shadow=0)
        if ribbon:
            profile_text(draw, (centre_x, 1115), ribbon, fit_profile_text(draw, ribbon, 140, 9, True), muted, anchor="ma", shadow=0)
    profile_text(draw, (69, 1152), "JOB STATS: CREDITED REAL JOBS", load_profile_font(11, True), muted, shadow=0)

    if profile.get("is_preview"):
        draw.rounded_rectangle((504, 1162, 1096, 1192), 10, fill=(1, 8, 17, 225), outline=(*gold[:3], 205), width=1)
        profile_text(
            draw,
            (800, 1177),
            "SYNTHETIC PREVIEW - NO PRODUCTION DATA USED",
            load_profile_font(13, True),
            gold,
            anchor="mm",
            shadow=0,
        )

    output = BytesIO()
    card.convert("RGB").save(output, format="PNG", optimize=True, compress_level=7)
    output.seek(0)
    return output



def generate_profile_prestige_previews(output_directory):
    """Render native and mobile synthetic previews without production reads."""
    output_directory = Path(output_directory)
    output_directory.mkdir(parents=True, exist_ok=True)

    avatar = Image.new("RGBA", (512, 512), (3, 14, 29, 255))
    avatar_draw = ImageDraw.Draw(avatar, "RGBA")
    avatar_draw.ellipse((28, 28, 484, 484), fill=(5, 39, 63, 255), outline=(77, 226, 239, 255), width=14)
    avatar_draw.ellipse((90, 90, 422, 422), outline=(232, 190, 82, 220), width=8)
    avatar_draw.polygon(((256, 102), (340, 256), (256, 410), (172, 256)), fill=(24, 174, 202, 180), outline=(244, 207, 103, 255))
    profile_text(avatar_draw, (256, 256), "A&T", load_profile_font(94, True), (244, 248, 249, 255), anchor="mm", shadow=4)
    avatar_bytes = BytesIO()
    avatar.save(avatar_bytes, format="PNG")
    synthetic_achievement_thresholds = [threshold for threshold, _, _ in ACHIEVEMENT_ROLES]

    generated_paths = []
    preview_cases = list(PROFILE_PREVIEW_STATES) + [
        ("08-long-rank-and-names", 800000, "Elite", None),
        ("09-999999-miles", 999999, "Elite", None),
        ("10-1000000-plus", 1234567, "Immortal", 12345),
    ]
    for slug, real_miles, hall_tier, immortal_number in preview_cases:
        stress_case = slug.startswith(("08-", "09-", "10-"))
        profile = {
            "trucksbook_name": (
                "Extremely Long TrucksBook Driver Display Name"
                if stress_case else "Synthetic Test Driver"
            ),
            "real_miles": real_miles,
            "jobs_completed": max(real_miles // 800, 1),
            "average_job_distance": 800,
            "longest_job_distance": 2189,
            "permanent_achievements": [
                threshold for threshold in synthetic_achievement_thresholds
                if threshold <= real_miles
            ],
            "hall_of_fame_tier": hall_tier,
            "immortal_number": immortal_number,
            "weekly_wins": 27 if stress_case else min(real_miles // 100000, 9),
            "monthly_wins": 14 if stress_case else min(real_miles // 250000, 4),
            "is_preview": True,
        }
        preview = render_driver_profile_v5_png(
            avatar_bytes.getvalue(),
            (
                "MYSTIC THE AURORA ROADMASTER OF THE NORTHERN HORIZON"
                if stress_case else "MYSTIC"
            ),
            profile,
        )
        destination = output_directory / f"at-driver-profile-{slug}.png"
        destination.write_bytes(preview.getvalue())
        generated_paths.append(destination)
        with Image.open(BytesIO(preview.getvalue())) as native_preview:
            mobile_preview = native_preview.resize((800, 600), Image.Resampling.LANCZOS)
            mobile_destination = output_directory / f"at-driver-profile-{slug}-mobile.png"
            mobile_preview.save(mobile_destination, format="PNG", optimize=True, compress_level=7)
        generated_paths.append(mobile_destination)
    return generated_paths


async def fetch_driver_profile_stats(connection, discord_user_id):
    """Read one driver's profile statistics without locking or mutating data."""
    row = await connection.fetchrow(
        """
        SELECT
            COALESCE(tb.provider_display_name,links.trucksbook_name,tr.provider_display_name,'A&T Driver') AS trucksbook_name,
            (links.trucksbook_user_id IS NOT NULL AND links.trucksbook_name<>('__unlinked_driver_'||links.discord_user_id::text||'__')) AS legacy_linked,
            (tb.verified_at IS NOT NULL) AS tb_verified,
            (tb.provider_account_id IS NOT NULL OR
             (links.discord_user_id IS NOT NULL
              AND links.trucksbook_name<>('__unlinked_driver_'||links.discord_user_id::text||'__'))) AS has_tb_name,
            tr.provider_account_id AS trucky_account_id,
            tr.provider_display_name AS trucky_display_name,
            tr.verified_at IS NOT NULL AS trucky_verified,
            COALESCE(links.trucksbook_user_id::text,
                (SELECT provider_account_id FROM unified_provider_links
                 WHERE discord_user_id=driver.discord_user_id AND provider='trucksbook'))
                AS trucksbook_user_id,
            COALESCE(progress.real_miles, 0)::BIGINT AS real_miles,
            COALESCE(jobs.jobs_completed, 0)::BIGINT AS jobs_completed,
            COALESCE(jobs.average_job_distance, 0)::BIGINT
                AS average_job_distance,
            COALESCE(jobs.longest_job_distance, 0)::BIGINT
                AS longest_job_distance,
            COALESCE(achievements.earned_thresholds, ARRAY[]::BIGINT[])
                AS permanent_achievements,
            fame.highest_tier AS hall_of_fame_tier,
            fame.immortal_number,
            COALESCE(wins.weekly_wins, 0)::BIGINT AS weekly_wins,
            COALESCE(wins.monthly_wins, 0)::BIGINT AS monthly_wins
        FROM (SELECT $1::BIGINT AS discord_user_id) AS driver
        LEFT JOIN driver_links AS links ON links.discord_user_id=driver.discord_user_id
        LEFT JOIN unified_provider_links AS tb ON tb.discord_user_id=driver.discord_user_id AND tb.provider='trucksbook'
        LEFT JOIN unified_provider_links AS tr ON tr.discord_user_id=driver.discord_user_id AND tr.provider='trucky' 
        LEFT JOIN driver_progress AS progress
            ON progress.discord_user_id = driver.discord_user_id
        LEFT JOIN LATERAL (
            SELECT
                COUNT(*)::BIGINT AS jobs_completed,
                ROUND(AVG(accepted_distance))::BIGINT
                    AS average_job_distance,
                MAX(accepted_distance)::BIGINT AS longest_job_distance
            FROM processed_jobs
            WHERE discord_user_id = driver.discord_user_id
              AND LOWER(statistics) LIKE 'real%'
              AND accepted_distance > 0
        ) AS jobs ON TRUE
        LEFT JOIN LATERAL (
            SELECT ARRAY_AGG(achievement_miles ORDER BY achievement_miles)
                AS earned_thresholds
            FROM permanent_achievements
            WHERE discord_user_id = driver.discord_user_id
        ) AS achievements ON TRUE
        LEFT JOIN hall_of_fame AS fame
            ON fame.discord_user_id = driver.discord_user_id
        LEFT JOIN LATERAL (
            SELECT
                COUNT(*) FILTER (WHERE period_type = 'weekly')::BIGINT
                    AS weekly_wins,
                COUNT(*) FILTER (WHERE period_type = 'monthly')::BIGINT
                    AS monthly_wins
            FROM competition_wins
            WHERE discord_user_id = driver.discord_user_id
        ) AS wins ON TRUE
        WHERE links.discord_user_id IS NOT NULL OR EXISTS (
            SELECT 1 FROM unified_driver_profiles p
            JOIN unified_registration_sessions r USING(discord_user_id)
            JOIN unified_steam_links steam USING(discord_user_id)
            WHERE p.discord_user_id=driver.discord_user_id AND p.status='active'
              AND r.status='approved' AND steam.verified_at IS NOT NULL
              AND (tb.provider_account_id IS NOT NULL OR tr.provider_account_id IS NOT NULL)
        );
        """,
        discord_user_id,
    )
    if row is None:
        return None
    accounts = []
    # A saved display name alone is not a verified provider account link.
    # The tachograph tick should only appear with a concrete numeric ID
    # supported by a legacy verified link or verified unified provider link.
    if row.get('has_tb_name'):
        linked = bool(row.get('legacy_linked') or row.get('tb_verified'))
        accounts.append(dict(provider='TrucksBook',name=str(row['trucksbook_name']),
                             account_id=row['trucksbook_user_id'],
                             status=('Verified' if row.get('tb_verified') else
                                     'Linked' if linked else 'ID verification required')))
    if row.get('trucky_account_id'):
        accounts.append(dict(provider='Trucky',name=str(row.get('trucky_display_name') or 'Trucky Driver'),
                             account_id=row['trucky_account_id'],
                             status='Verified' if row.get('trucky_verified') else 'ID verification required'))
    linked_race = linked_real = None
    credited_race_jobs = 0
    if os.getenv('AT_V2_LINKED_TRUCKY_MILEAGE_ENABLED') == 'YES':
        if await connection.fetchval("SELECT to_regclass('public.unified_v2_production_mileage_totals') IS NOT NULL"):
            linked_race = await connection.fetchval('SELECT trucky_race_miles FROM unified_v2_production_mileage_totals WHERE discord_user_id=$1', discord_user_id)
            if await connection.fetchval("SELECT to_regclass('public.unified_v2_production_credit_ledger') IS NOT NULL"):
                credited_race_jobs = int(await connection.fetchval(
                    """SELECT COUNT(*) FROM unified_v2_production_credit_ledger
                       WHERE discord_user_id=$1 AND provider='trucky'
                         AND mileage_type='race' AND miles>0""", discord_user_id,
                ) or 0)
                linked_real = await connection.fetchval(
                    """SELECT SUM(miles) FROM unified_v2_production_credit_ledger
                       WHERE discord_user_id=$1 AND provider='trucky' AND mileage_type='real'""",
                    discord_user_id,
                )
    if linked_real is not None:
        career = await connection.fetchrow(
            """
            WITH credited_jobs AS (
                SELECT p.accepted_distance::numeric AS miles
                FROM processed_jobs p
                WHERE p.discord_user_id=$1 AND LOWER(p.statistics) LIKE 'real%'
                  AND p.accepted_distance>0
                  AND NOT EXISTS (
                      SELECT 1 FROM unified_v2_production_mileage_decisions d
                      WHERE d.provider='trucksbook' AND d.provider_job_id=p.job_id
                        AND d.discord_user_id=p.discord_user_id
                        AND d.decision='duplicate_provider_job'
                        AND d.reason_code='superseded_by_higher_real_credit'
                  )
                UNION ALL
                SELECT c.miles FROM unified_v2_production_credit_ledger c
                WHERE c.discord_user_id=$1 AND c.provider='trucky'
                  AND c.mileage_type='real'
            )
            SELECT COUNT(*)::bigint AS jobs_completed,
                   COALESCE(ROUND(AVG(miles)),0)::bigint AS average_job_distance,
                   COALESCE(ROUND(MAX(miles)),0)::bigint AS longest_job_distance
            FROM credited_jobs
            """, discord_user_id,
        )
        row = dict(row)
        row.update(dict(career))
    credited = None
    if os.getenv('AT_V2_PROGRESSION_ENABLED') == 'YES':
        from unified_production_ledger_adapter_v2 import read_credited_progression_totals
        credited = await read_credited_progression_totals(connection, discord_user_id)
        if credited is None:
            raise RuntimeError('Verified mileage baseline unavailable; profile totals preserved')
    return {
        "linked_accounts": accounts,
        "trucksbook_name": str(row["trucksbook_name"]),
        "trucksbook_user_id": row["trucksbook_user_id"],
        "real_miles": max(int(credited["real_miles"] if credited else row["real_miles"] or 0), 0),
        "trucky_real_miles": str(linked_real) if linked_real is not None else None,
        "trucky_race_miles": str(credited["trucky_race_miles"]) if credited else (str(linked_race) if linked_race is not None else None),
        "jobs_completed": max(int(row["jobs_completed"] or 0), 0),
        "total_jobs": max(int(row["jobs_completed"] or 0), 0) + credited_race_jobs,
        "average_job_distance": max(
            int(row["average_job_distance"] or 0), 0
        ),
        "longest_job_distance": max(
            int(row["longest_job_distance"] or 0), 0
        ),
        "permanent_achievements": tuple(
            int(value) for value in (row["permanent_achievements"] or ())
        ),
        "hall_of_fame_tier": row["hall_of_fame_tier"],
        "immortal_number": (
            int(row["immortal_number"])
            if row["immortal_number"] is not None else None
        ),
        "weekly_wins": max(int(row["weekly_wins"] or 0), 0),
        "monthly_wins": max(int(row["monthly_wins"] or 0), 0),
    }


@tasks.loop(count=1)
async def cleanup_onboarding_logo_previews():
    if db_pool is None or os.getenv("AT_V2_ISOLATED_STAGING")=="YES": return
    async with db_pool.acquire() as connection:
        rows=await connection.fetch("SELECT verification_channel_id FROM unified_registration_sessions WHERE verification_channel_id IS NOT NULL AND status<>'cancelled'")
    cleaned=0
    for row in rows:
        channel=bot.get_channel(row["verification_channel_id"])
        if channel is None or channel.guild.id!=GUILD_ID or channel.category_id!=VERIFICATION_CATEGORY_ID:
            continue
        try:
            async for message in channel.history(limit=30):
                if message.author.id!=bot.user.id or not any(a.filename=="at-onboarding.webp" for a in message.attachments):
                    continue
                embeds=[embed.copy().set_thumbnail(url=None) for embed in message.embeds]
                await message.edit(embeds=embeds,attachments=[])
                cleaned+=1
        except discord.HTTPException as error:
            print(f"ONBOARDING LOGO CLEANUP RETRY: {type(error).__name__}",flush=True)
    print(f"ONBOARDING LOGO PREVIEWS CLEANED: {cleaned}",flush=True)


@cleanup_onboarding_logo_previews.before_loop
async def before_onboarding_logo_cleanup():
    await bot.wait_until_ready()


@tasks.loop(minutes=15)
async def refresh_card_account_names():
    if db_pool is None or os.getenv("AT_V2_ISOLATED_STAGING") == "YES":
        return
    try:
        steam_count = await steam_profile_names.refresh(db_pool)
        async with db_pool.acquire() as conn:
            rows = await conn.fetch("""SELECT discord_user_id,provider,provider_account_id FROM unified_provider_links
                UNION SELECT discord_user_id,'trucksbook',trucksbook_user_id::text FROM driver_links
                WHERE trucksbook_user_id IS NOT NULL""")
        try:
            trucky_names = await trucky_membership_adapter.fetch_current_member_names()
        except Exception as error:
            trucky_names = {}
            print(f"CARD NAME REFRESH TRUCKY RETRY: {type(error).__name__}", flush=True)
        updated = 0
        for row in rows:
            account = str(row["provider_account_id"])
            provider = row["provider"]
            name = None
            if provider == "trucky":
                name = trucky_names.get(account)
            elif provider == "trucksbook" and account.isdecimal():
                result = await fetch_trucksbook_profile(int(account))
                if result.get("success"):
                    name = result.get("trucksbook_name")
            if not isinstance(name,str) or not name.strip():
                continue
            async with db_pool.acquire() as conn:
                async with conn.transaction():
                    # Stable account IDs are the guard; names never relink accounts.
                    await conn.execute("""UPDATE unified_provider_links SET provider_display_name=$4
                        WHERE discord_user_id=$1 AND provider=$2 AND provider_account_id=$3""",
                        row["discord_user_id"],provider,account,name.strip())
                    if provider == "trucksbook":
                        await conn.execute("""UPDATE driver_links SET trucksbook_name=$3
                            WHERE discord_user_id=$1 AND trucksbook_user_id=$2""",
                            row["discord_user_id"],int(account),name.strip())
            updated += 1
        print(f"CARD ACCOUNT NAMES REFRESHED: {updated} tracking accounts; {steam_count} Steam names", flush=True)
    except Exception as error:
        print(f"CARD NAME REFRESH RETRY: {type(error).__name__}", flush=True)


@refresh_card_account_names.before_loop
async def before_card_account_names():
    await bot.wait_until_ready()


async def deliver_race_achievements(guild):
    """Backfill and retry Race milestones in the existing announcement channel."""
    if MILESTONE_ANNOUNCEMENT_CHANNEL_ID is None:
        return
    member_ids = active_driver_ids(guild)
    if not member_ids:
        return
    channel = await get_discord_channel(MILESTONE_ANNOUNCEMENT_CHANNEL_ID)
    if channel is None or getattr(channel, "guild", None) != guild:
        return

    async with db_pool.acquire() as connection:
        async with connection.transaction():
            drivers = await connection.fetch("""
                SELECT t.discord_user_id,t.trucky_race_miles
                FROM unified_v2_production_mileage_totals t
                WHERE t.discord_user_id=ANY($1::bigint[]) AND EXISTS (
                    SELECT 1 FROM unified_provider_links l
                    JOIN unified_driver_profiles p USING(discord_user_id)
                    WHERE l.discord_user_id=t.discord_user_id AND l.provider='trucky'
                      AND l.verified_at IS NOT NULL AND p.status='active')
            """, member_ids)
            for row in drivers:
                await race_announcements.enqueue(connection, row["discord_user_id"],
                    row["trucky_race_miles"], PROGRESSION_ROLES, ACHIEVEMENT_ROLES)

    async def send(award):
        member = guild.get_member(award["discord_user_id"])
        if member is None or member.bot:
            return False
        threshold, name = award["threshold"], award["award_name"]
        permanent = award["kind"] == "achievement"
        lines = [f"Congratulations, {member.mention}! **{name}** earned at **{threshold:,} Race Miles**."]
        if permanent:
            hall_tier = get_hall_of_fame_tier(award["race_miles"])
            if hall_tier and threshold in {250000, 500000, 1000000}:
                lines.append(f"Hall of Fame • **{hall_tier[2]} (Race Mileage)**")
            if threshold == 40000:
                lines.append("Company Mods access requires 40,000 Real Miles or 60,000 verified Trucky Race Miles.")
        else:
            next_role = next((role for role in PROGRESSION_ROLES
                if shared_driver_ranks.race_threshold(role[0]) > award["race_miles"]), None)
            if next_role:
                remaining = math.ceil(shared_driver_ranks.race_threshold(next_role[0]) - award["race_miles"])
                lines.append(f"**{remaining:,} Race mi** to **{next_role[2]}**.")
            else:
                lines.append("Highest Race rank reached.")
        caption = discord.Embed(description="\n".join(lines), colour=discord.Colour.gold()
            if permanent else discord.Colour.from_rgb(31, 78, 121))
        try:
            await send_achievement_post(channel, caption,
                "race-permanent-achievement.png" if permanent else "race-rank-milestone.png",
                member.display_name, name, threshold, permanent=permanent,
                race=True, badge_threshold=award["badge_threshold"])
        except (discord.Forbidden, discord.HTTPException) as error:
            print(f"RACE ANNOUNCEMENT RETRY: {type(error).__name__}", flush=True)
            return False
        return True

    # Bound historical catch-up and commit each successful message separately.
    # Row locking prevents duplicate sends by overlapping Railway workers.
    sent = 0
    for _ in range(10):
        async with db_pool.acquire() as connection:
            async with connection.transaction():
                if not await race_announcements.deliver_one(connection, member_ids, send):
                    break
                sent += 1
    if sent:
        print(f"RACE ACHIEVEMENT ANNOUNCEMENTS: {sent} delivered", flush=True)


@tasks.loop(minutes=5)
async def sync_race_careers():
    if (db_pool is None or os.getenv('AT_V2_ISOLATED_STAGING') == 'YES'
            or os.getenv('AT_V2_LINKED_TRUCKY_MILEAGE_ENABLED') != 'YES'):
        return
    guild = bot.get_guild(GUILD_ID)
    if guild is None:
        return
    try:
        async with db_pool.acquire() as connection:
            async with connection.transaction():
                # One worker owns role creation, including during deploy overlap.
                if not await connection.fetchval("SELECT pg_try_advisory_xact_lock(746520032)"):
                    return
                drivers = await connection.fetch("""
                    SELECT t.discord_user_id,t.trucky_race_miles
                    FROM unified_v2_production_mileage_totals t
                    WHERE EXISTS (
                        SELECT 1 FROM unified_provider_links p
                        JOIN unified_driver_profiles d USING (discord_user_id)
                        WHERE p.discord_user_id=t.discord_user_id AND p.provider='trucky'
                          AND p.verified_at IS NOT NULL AND d.status='active')
                """)
                # Keep existing Race achievements and Hall of Fame roles, but
                # stop creating or granting separate Race rank mirrors.
                mapped = await race_progression.ensure_roles(connection,guild,
                    [],ACHIEVEMENT_ROLES,HALL_OF_FAME_ROLES)
                mapped = {key: value for key, value in mapped.items() if key[0] != 'rank'}
                count = 0
                for row in drivers:
                    count += await race_progression.sync_driver(connection,guild,row['discord_user_id'],
                        row['trucky_race_miles'],mapped,[],ACHIEVEMENT_ROLES,HALL_OF_FAME_ROLES)
                print(f"RACE CAREER SYNC: {count} drivers; existing achievement roles maintained", flush=True)
        # Do not acquire a second pool connection while the award transaction
        # holds its advisory lock. The shared role writer rechecks ownership.
        for row in drivers:
            try:
                await sync_unified_driver_roles(guild, row['discord_user_id'])
            except Exception as error:
                print(f"SHARED RANK RETRY: {type(error).__name__}", flush=True)
    except Exception as error:
        print(f"RACE CAREER RETRY: {type(error).__name__}: {error}", flush=True)
    try:
        await deliver_race_achievements(guild)
    except Exception as error:
        print(f"RACE ANNOUNCEMENT DELIVERY RETRY: {type(error).__name__}: {error}", flush=True)


@sync_race_careers.before_loop
async def before_race_careers():
    await bot.wait_until_ready()


@tasks.loop(minutes=5)
async def assign_driver_card_trucks():
    if db_pool is None:
        return
    try:
        async with db_pool.acquire() as connection:
            async with connection.transaction():
                drivers = await connection.fetch(
                    """SELECT discord_user_id FROM driver_links
                       UNION SELECT discord_user_id FROM unified_provider_links"""
                )
                for driver in drivers:
                    await tachograph.appearance(connection, driver["discord_user_id"])
                print(f"TACHOGRAPH ASSIGNMENTS: {len(drivers)} linked drivers ready", flush=True)
    except Exception as error:
        print(f"CARD TRUCK ASSIGNMENT RETRY: {type(error).__name__}")


@assign_driver_card_trucks.before_loop
async def before_card_truck_assignment():
    await bot.wait_until_ready()


async def refresh_member_role_cards(member):
    """Refresh cached public profile cards in their current edition on job changes."""
    if db_pool is None or member.guild.id != GUILD_ID:
        return
    # Reuse images per face/edition across recently posted messages. Do not
    # alter ephemeral/private receipt pages or post new announcements.
    images = {}
    for message in list(bot.cached_messages):
        if message.author.id != bot.user.id or getattr(message.guild, "id", None) != GUILD_ID:
            continue
        destination = None
        source = None
        for row in message.components:
            for component in row.children:
                custom_id = getattr(component, "custom_id", "") or ""
                if custom_id in {f"at:tacho:{member.id}:front", f"at:tacho:{member.id}:back"}:
                    destination = custom_id.rsplit(":", 1)[1]
                if custom_id.startswith(f"at:sourcehistory:{member.id}:"):
                    candidate = custom_id.rsplit(":", 1)[1]
                    if candidate in ("trucksbook","trucky","haulmp"):
                        source = candidate
        if destination is None and source is None:
            continue
        try:
            if source is not None:
                if not provider_cards.enabled():
                    continue
                key = ("source",source)
                if key not in images:
                    actual,image,_ = await load_provider_card(member,source)
                    images[key] = image.getvalue() if image is not None and actual==source else None
                view = source_card_view(member.id,source)
            else:
                side = "back" if destination == "front" else "front"
                key = ("combined",side)
                if key not in images:
                    async with db_pool.acquire() as connection:
                        profile = await fetch_driver_profile_stats(connection, member.id)
                    images[key] = (await make_tachograph(member,profile,side)).getvalue() if profile is not None else None
                view = tachograph_view(member.id,destination)
            if images[key] is not None:
                await message.edit(attachments=[discord.File(BytesIO(images[key]), filename="at-driver-profile.png")],
                                   view=view)
        except (discord.HTTPException, discord.Forbidden) as error:
            print(f"CARD ROLE REFRESH SKIPPED: {type(error).__name__}", flush=True)
        except Exception as error:
            print(f"CARD ROLE REFRESH ERROR: {type(error).__name__}", flush=True)


@bot.event
async def on_guild_role_update(before, after):
    if before.name == after.name or after.guild.id != GUILD_ID or db_pool is None:
        return
    if os.getenv("AT_V2_ISOLATED_STAGING") == "YES":
        return
    if tachograph.company_role_inventory([before]) == tachograph.company_role_inventory([after]):
        return
    for member in after.members:
        await refresh_member_role_cards(member)


async def fetch_card_career_details(connection, member):
    """Use the leaderboard's credited mileage rules for the card's monthly target."""
    start, end = leaderboard_period_bounds("monthly")
    rankings = await fetch_period_rankings(
        connection, member.guild, start, end, driver_id=member.id,
    )
    details = {
        "monthly_real_miles": int(rankings[0]["real_miles"]) if rankings else 0,
        "monthly_target": 10000,
        "monthly_label": start.strftime("%B %Y").upper(),
        "member_since": (
            member.joined_at.astimezone(UK_TIMEZONE).strftime("%d %b %Y").upper()
            if member.joined_at else None
        ),
        "card_updated_at": datetime.now(UK_TIMEZONE).strftime("%d/%m %H:%M UK"),
        "race_permanent_achievements": (),
    }
    awards = list(await connection.fetch(
        """
        SELECT milestone_miles AS miles, 'rank' AS kind, recorded_at AS earned_at,
               'real' AS track
        FROM announced_milestones WHERE discord_user_id=$1
        UNION ALL
        SELECT achievement_miles, 'achievement', earned_at, 'real'
        FROM permanent_achievements WHERE discord_user_id=$1
        """, member.id,
    ))
    if await connection.fetchval("SELECT to_regclass('public.driver_race_achievements') IS NOT NULL"):
        race_awards = await connection.fetch(
            """SELECT threshold AS miles, kind, earned_at, 'race' AS track
               FROM driver_race_achievements
               WHERE discord_user_id=$1 AND kind='achievement'""", member.id,
        )
        awards.extend(race_awards)
        details["race_permanent_achievements"] = tuple(int(row["miles"]) for row in race_awards)
    if awards:
        latest = max(awards, key=lambda row: (row["earned_at"], row["miles"], row["kind"]))
        entries = PROGRESSION_ROLES if latest["kind"] == "rank" else ACHIEVEMENT_ROLES
        name = next((name for miles, _, name in entries if miles == latest["miles"]), None)
        if name:
            details["latest_award"] = f'{name} · {latest["track"].upper()} MILEAGE'
    return details


async def assemble_hub_career(connection, member, profile, prefs):
    summary = (await career_details.fetch(connection, [member.id]))[member.id]
    start, end = leaderboard_period_bounds('monthly')
    monthly = await fetch_period_rankings(connection, member.guild, start, end)
    amount = next((int(r['real_miles']) for r in monthly if r['discord_user_id']==member.id), 0)
    monthly_position = 1+sum(int(r['real_miles'])>amount for r in monthly) if amount else None
    total = int(profile.get('real_miles') or 0)
    all_position = await connection.fetchval('''WITH totals AS (
      SELECT b.discord_user_id, FLOOR(b.trucksbook_real_miles+COALESCE(t.combined_real_miles,0)) miles
      FROM unified_v2_production_mileage_baselines b LEFT JOIN unified_v2_production_mileage_totals t USING(discord_user_id)
      UNION ALL SELECT p.discord_user_id,p.real_miles FROM driver_progress p
      WHERE NOT EXISTS(SELECT 1 FROM unified_v2_production_mileage_baselines b WHERE b.discord_user_id=p.discord_user_id))
      SELECT 1+COUNT(*) FROM totals WHERE miles>$1''', total) if total else None
    real_awards = [int(v) for v in profile.get('permanent_achievements',()) if v in tachograph.CLUBS]
    race_awards = [int(v) for v in profile.get('race_permanent_achievements',()) if v in tachograph.CLUBS]
    divisions = career_details.division_choices(member)
    selected_track=prefs.get('featured_track','real')
    selected=prefs.get('featured_achievement')
    earned=race_awards if selected_track=='race' else real_awards
    if selected not in earned: selected=None
    country=tachograph.countries().get(prefs.get('country_code'),{})
    number,name=tachograph.driver_identity(member.display_name)
    def rank(value, *, race=False):
        result=tachograph.progression(value, race=race)
        return {key:(math.ceil(value) if key=='remaining' else float(value) if key=='miles' else value) for key,value in result.items()} if result else None
    accounts=list(profile.get('linked_accounts',[]))
    accounts.extend([dict(provider='Discord',name=member.display_name,status='Linked')])
    if profile.get('steam_id64'):
        accounts.append(dict(provider='Steam',name=profile.get('steam_display_name') or 'Name unavailable',status='Verified'))
    hub=website_company_bridge.cached_hub_link(member.id)
    if hub: accounts.append(dict(provider='Drivers Hub',name=hub['name'],status='Linked'))
    return dict(**{k:v for k,v in summary.items() if k!='monthlyHistory'},
        discordUserId=str(member.id),displayName=member.display_name,driverNumber=number,name=name,
        role=tachograph.company_role(member,GUILD_ID),staffTitles=list(tachograph.company_titles(member,GUILD_ID)),division=prefs.get('division') if prefs.get('division') in divisions else divisions[0],
        availableDivisions=divisions,truckKey=prefs['truck_key'],truckLabel=tachograph.available_trucks().get(prefs['truck_key'],'Fleet truck'),
        availableTrucks=tachograph.available_trucks(),
        trailerKey=trailer_catalog.chosen(prefs['truck_key'],prefs.get('trailer_key')),
        trailerLabel=trailer_catalog.label(prefs['truck_key'],prefs.get('trailer_key')),
        availableTrailers=trailer_catalog.available(prefs['truck_key']),
        trailersByTruck=trailer_catalog.matrix(tachograph.available_trucks()),countryCode=prefs.get('country_code'),country=country.get('name','Not set'),
        realMiles=total,raceMiles=float(profile['trucky_race_miles']) if profile.get('trucky_race_miles') is not None else None,
        realJobs=int(profile.get('jobs_completed') or 0),longestJob=int(profile.get('longest_job_distance') or 0),
        realRank=rank(total),raceRank=rank(profile.get('trucky_race_miles'), race=True),
        realAchievements=real_awards,raceAchievements=race_awards,
        featuredAchievement=selected or tachograph.current_club(real_awards),featuredTrack=selected_track if selected else 'real',featuredAutomatic=selected is None,
        monthlyPosition=monthly_position,allTimePosition=int(all_position) if all_position else None,
        accounts=accounts,avatarUrl=str(getattr(getattr(member,'display_avatar',None),'url','')) or None,updatedAt=datetime.now(timezone.utc).isoformat())


async def build_hub_career(member, settings=None):
    async with db_pool.acquire() as connection:
        async with connection.transaction():
            profile=await fetch_driver_profile_stats(connection,member.id)
            if profile is None: return None
            profile=dict(profile)
            profile.update(await fetch_card_career_details(connection,member))
            profile['steam_id64']=await connection.fetchval('SELECT steam_id64 FROM unified_steam_links WHERE discord_user_id=$1',member.id)
            profile['steam_display_name']=await connection.fetchval('SELECT display_name FROM driver_card_steam_names WHERE discord_user_id=$1 AND steam_id64=$2',member.id,profile['steam_id64'])
            prefs=await tachograph.appearance(connection,member.id)
            if settings:
                valid,reason=validate_career_settings(member,profile,settings)
                try:
                    requested_at=datetime.fromisoformat(settings.get('changedAt','').replace('Z','+00:00'))
                    if requested_at.tzinfo is None: raise ValueError('Timestamp required')
                    if prefs.get('preferences_updated_at') and requested_at<=prefs['preferences_updated_at']:
                        valid,reason=False,'Newer Discord settings retained'
                except (ValueError,TypeError):
                    valid,reason=False,'Settings timestamp unavailable'
                if valid:
                    trailer=trailer_catalog.chosen(settings['truckKey'],settings.get('trailerKey',prefs.get('trailer_key')))
                    await connection.execute('''UPDATE driver_card_preferences SET truck_key=$2,country_code=$3,featured_achievement=$4,featured_track=$5,division=$6,trailer_key=$7,preferences_updated_at=NOW() WHERE discord_user_id=$1''',member.id,settings['truckKey'],settings.get('countryCode'),settings.get('featuredAchievement'),settings.get('featuredTrack','real'),settings['division'],trailer)
                    prefs=await tachograph.appearance(connection,member.id)
                else:
                    print(f'HUB PREFERENCE REJECTED: {member.id} {reason}',flush=True)
            data=await assemble_hub_career(connection,member,profile,prefs)
            if settings:
                data['preferencesStatus']='Applied' if valid else reason
                data['appliedPreferenceRevision']=settings.get('revision')
            return data


def validate_career_settings(member, profile, settings):
    if not isinstance(settings.get('truckKey'),str) or settings.get('truckKey') not in tachograph.available_trucks(): return False,'Truck unavailable'
    if 'trailerKey' in settings and (not isinstance(settings['trailerKey'], str) or settings['trailerKey'] not in trailer_catalog.available(settings['truckKey'])): return False,'Trailer unavailable for this truck'
    if settings.get('division') not in career_details.division_choices(member): return False,'Division role required'
    code=settings.get('countryCode')
    if code and code not in tachograph.countries(): return False,'Country unavailable'
    track=settings.get('featuredTrack','real')
    if track not in ('real','race'): return False,'Unknown achievement track'
    selected=settings.get('featuredAchievement')
    earned=profile.get('race_permanent_achievements' if track=='race' else 'permanent_achievements',())
    if selected is not None and (selected not in tachograph.CLUBS or selected not in earned): return False,'Achievement not earned'
    return True,'Applied'


async def hub_settings_response(request):
    if request.content_length and request.content_length>8192:return web.Response(status=413)
    body=await request.text()
    if len(body)>8192:return web.Response(status=413)
    if not website_company_bridge.valid_service_request(request,body):return web.Response(status=401,text='Invalid service signature')
    try:
        payload=json.loads(body);uid=str(payload.get('discordUserId',''));settings=payload['settings']
        if not uid.isdigit() or not isinstance(settings,dict):raise ValueError('Invalid settings')
    except (ValueError,KeyError,TypeError):return web.Response(status=400)
    guild=bot.get_guild(GUILD_ID)
    member=guild.get_member(int(uid)) if guild else None
    if member is None or member.bot or db_pool is None:return web.Response(status=404)
    data=await build_hub_career(member,settings)
    if data is None:return web.Response(status=404)
    return web.json_response({'profile':data},status=200 if data.get('preferencesStatus')=='Applied' else 409)


async def hub_card_response(request):
    if not website_company_bridge.valid_service_request(request): return web.Response(status=401,text='Invalid service signature')
    uid=request.query.get('driver','');side=request.query.get('side','front')
    if not uid.isdigit() or side not in ('front','back'): return web.Response(status=400)
    guild=bot.get_guild(GUILD_ID)
    member=guild.get_member(int(uid)) if guild else None
    if member is None or db_pool is None:return web.Response(status=404)
    async with db_pool.acquire() as connection:
        profile=await fetch_driver_profile_stats(connection,member.id)
    if profile is None:return web.Response(status=404)
    try:
        png=await make_tachograph(member,profile,side)
        return web.Response(body=png.getvalue(),content_type='image/png',headers={'Cache-Control':'private, no-store'})
    except Exception as error:
        print(f'HUB CARD RENDER RETRY: {type(error).__name__}',flush=True)
        return web.Response(status=503,text='Card temporarily unavailable')


class CareerButton(discord.ui.DynamicItem[discord.ui.Button],template=r'at:career:(?P<user_id>[0-9]+)'):
    def __init__(self,user_id):
        self.user_id=user_id
        super().__init__(discord.ui.Button(label='Career Details',style=discord.ButtonStyle.secondary,custom_id=f'at:career:{user_id}'))
    @classmethod
    async def from_custom_id(cls,interaction,item,match):return cls(int(match['user_id']))
    async def callback(self,interaction):
        if interaction.guild_id!=GUILD_ID or db_pool is None:
            await interaction.response.send_message('Driver database unavailable.',ephemeral=True);return
        await interaction.response.defer(ephemeral=True)
        member=interaction.guild.get_member(self.user_id)
        if not member:
            await interaction.followup.send('This driver is no longer in the server.',ephemeral=True);return
        try:
            member=await member.guild.fetch_member(member.id)
            data=await build_hub_career(member)
            if not data:
                await interaction.followup.send('Driver profile unavailable.',ephemeral=True);return
            await website_company_bridge.refresh_hub_links()
            avatar=await website_company_bridge.fetch_hub_avatar(self.user_id)
            if avatar is None:
                try:avatar=await member.display_avatar.with_size(256).read()
                except (discord.HTTPException,AttributeError):avatar=None
            artwork=await asyncio.to_thread(career_summary_art.render,data,avatar)
            view=career_ui.CareerView(data,interaction.user.id,website_company_bridge.cached_hub_link(self.user_id),themed=True)
            await interaction.followup.send(embeds=view.embeds(),file=discord.File(artwork,filename='at-career-summary.png'),view=view,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
        except Exception as error:
            print(f'CAREER DETAILS RETRY: {type(error).__name__}',flush=True)
            await interaction.followup.send('Unable to load career details. Please try again shortly.',ephemeral=True)


async def make_tachograph(member, profile, side):
    # Fetch current Discord roles rather than relying on an old command member object.
    member = await member.guild.fetch_member(member.id)
    haulmp_public_claim=None
    async with db_pool.acquire() as connection:
        async with connection.transaction():
            prefs = await tachograph.appearance(connection, member.id)
            profile = dict(profile)
            profile["steam_id64"] = await connection.fetchval(
                "SELECT steam_id64 FROM unified_steam_links WHERE discord_user_id=$1",
                member.id,
            )
            profile["steam_display_name"] = await connection.fetchval(
                "SELECT display_name FROM driver_card_steam_names WHERE discord_user_id=$1 AND steam_id64=$2",
                member.id, profile["steam_id64"],
            )
            profile.update(await fetch_card_career_details(connection, member))
            career=await assemble_hub_career(connection,member,profile,prefs)
            profile['target_streak']=career['targetStreak']
            profile['division']=career['division']
            profile['career_positions']='MONTHLY '+(f"#{career['monthlyPosition']}" if career['monthlyPosition'] else '—')+'  ·  ALL-TIME '+(f"#{career['allTimePosition']}" if career['allTimePosition'] else '—')
            if side == 'front' and provider_cards.enabled():
                source_accounts=await provider_cards.accounts(connection,member.id)
                connections=await provider_cards.connections(connection,member.id,source_accounts,discord_connected=True)
                if source_accounts['haulmp']['status'] in {'Selected — review pending','Verified'}:
                    haulmp_public_claim=await provider_cards.haulmp_public_claim(connection,member.id)
    await website_company_bridge.refresh_hub_links()
    hub=website_company_bridge.cached_hub_link(member.id)
    if hub:
        profile['linked_accounts']=[item for item in profile.get('linked_accounts',[]) if item['provider']!='Drivers Hub']+[dict(provider='Drivers Hub',name=hub['name'],status='Linked')]
    role = tachograph.company_role(member,GUILD_ID)
    if side=='front' and provider_cards.enabled():
        connections['Drivers Hub']=website_company_bridge.hub_connection_status(member.id)
        master=provider_cards.master_record(profile,connections,role)
        master['staff_titles']=tachograph.company_titles(member,GUILD_ID)
        master['connection_names']=provider_cards.connection_names(profile,source_accounts,member.name,connections)
        master['country_code']=prefs.get('country_code')
        master['truck_key']=prefs.get('truck_key')
        master['trailer_key']=prefs.get('trailer_key')
        from driver_number_integration import assigned_number
        master['driver_number']=assigned_number(member.id)
        if haulmp_public_claim is not None:
            await provider_cards.attach_haulmp_public_report(master,haulmp_public_claim,pool=db_pool,user=member.id)
        return await asyncio.to_thread(provider_cards.render_combined,member.display_name,master)
    card_name=member.display_name
    if provider_cards.enabled():
        from driver_number_integration import assigned_number
        number=assigned_number(member.id)
        _,display_name=tachograph.driver_identity(member.display_name)
        card_name=f"[{number:03d}] {display_name}" if number is not None else display_name
        if side=="back":
            return await asyncio.to_thread(provider_cards.render_career,member.display_name,profile,prefs,number)
    return await asyncio.to_thread(tachograph.render,card_name,profile,prefs,side,role)


def tachograph_view(user_id, destination):
    import provider_cards
    view = discord.ui.View(timeout=None)
    view.add_item(TachographFlip(user_id, destination))
    view.add_item(CareerButton(user_id))
    link=website_company_bridge.cached_hub_link(user_id)
    if link:
        view.add_item(discord.ui.Button(label="Open Hub Profile",url=link['url']))
    if provider_cards.enabled():view.add_item(ProviderCardSelect(user_id,"combined"))
    return view


class TachographFlip(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"at:tacho:(?P<user_id>[0-9]+):(?P<side>front|back)",
):
    def __init__(self, user_id, side):
        self.user_id, self.side = user_id, side
        super().__init__(discord.ui.Button(
            label="View Back" if side == "back" else "View Front",
            style=discord.ButtonStyle.primary,
            custom_id=f"at:tacho:{user_id}:{side}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["user_id"]), match["side"])

    async def callback(self, interaction):
        if interaction.guild_id != GUILD_ID or db_pool is None:
            await interaction.response.send_message("Driver database unavailable.", ephemeral=True)
            return
        await interaction.response.defer()
        try:
            member = interaction.guild.get_member(self.user_id)
            if member is None:
                await interaction.followup.send("This driver is no longer in the server.", ephemeral=True)
                return
            async with db_pool.acquire() as connection:
                async with connection.transaction(readonly=True):
                    profile = await fetch_driver_profile_stats(connection, self.user_id)
            if profile is None:
                await interaction.followup.send("Driver profile unavailable.", ephemeral=True)
                return
            image = await make_tachograph(member, profile, self.side)
            await interaction.edit_original_response(
                attachments=[discord.File(image, filename="at-driver-profile.png")],
                view=tachograph_view(self.user_id, "front" if self.side == "back" else "back"),
            )
        except Exception as error:
            print(f"TACHOGRAPH FLIP ERROR: {type(error).__name__}")
            await interaction.followup.send("Unable to load this card. Please try again.", ephemeral=True)


async def load_provider_card(member,source=None):
    # Fetch live roles on every provider view, not a cached interaction identity.
    member = await member.guild.fetch_member(member.id)
    haulmp_public_claim=None
    async with db_pool.acquire() as conn:
        async with conn.transaction(readonly=True):
            profile=await fetch_driver_profile_stats(conn,member.id)
            statuses=await provider_cards.accounts(conn,member.id)
            if profile is None and statuses['haulmp']['status'] not in {'Selected — review pending','Verified'}:return None,None,None
            source=source or provider_cards.default_source(statuses)
            if source=='combined' and profile is None:source='haulmp'
            if source!='combined':
                record=await provider_cards.source_record(conn,member.id,source,statuses)
                if source=='haulmp' and statuses['haulmp']['status'] in {'Selected — review pending','Verified'}:
                    haulmp_public_claim=await provider_cards.haulmp_public_claim(conn,member.id)
                prefs=await conn.fetchrow("SELECT country_code,truck_key,trailer_key FROM driver_card_preferences WHERE discord_user_id=$1",member.id)
                record['country_code']=prefs['country_code'] if prefs else None
                record['truck_key']=prefs['truck_key'] if prefs else None
                record['trailer_key']=prefs.get('trailer_key') if prefs else None
                if profile is not None:
                    master=provider_cards.master_record(profile,{},'')
                    # A HaulMP-only driver with no credited TB/Trucky
                    # history has a single source counter, not invented
                    # Real/Race ranks. Keep earned historic ranks intact.
                    other_link=any(statuses.get(p,{}).get('status') not in (None,'Not linked') for p in ('trucksbook','trucky'))
                    if source!='haulmp' or other_link or (master['real'] or 0)>0 or (master['race'] or 0)>0:
                        record['real_rank']=master['real_rank']
                        record['race_rank']=master['race_rank']
                record['role']=tachograph.company_role(member,GUILD_ID)
                record['staff_titles']=tachograph.company_titles(member,GUILD_ID)
                from driver_number_integration import assigned_number
                record['driver_number']=assigned_number(member.id)
    if source=='combined':return source,await make_tachograph(member,profile,'front'),None
    if source=='haulmp' and haulmp_public_claim is not None:
        await provider_cards.attach_haulmp_public_report(record,haulmp_public_claim,pool=db_pool,user=member.id)
    return source,await asyncio.to_thread(provider_cards.render,member.display_name,source,record),record


def source_card_view(user_id,source):
    if source=='combined':return tachograph_view(user_id,'back')
    view=discord.ui.View(timeout=None)
    view.add_item(ProviderCardHistory(user_id,source))
    view.add_item(CareerButton(user_id))
    link=website_company_bridge.cached_hub_link(user_id)
    if link:
        view.add_item(discord.ui.Button(label="Open Hub Profile",url=link['url']))
    view.add_item(ProviderCardSelect(user_id,source))
    return view


class ProviderCardSelect(discord.ui.DynamicItem[discord.ui.Select],template=r'at:sources:(?P<user_id>[0-9]+)'):
    def __init__(self,user_id,source='combined'):
        self.user_id=user_id
        super().__init__(discord.ui.Select(custom_id=f'at:sources:{user_id}',placeholder='Choose your Tacho Card',row=1,
            options=[discord.SelectOption(label=label,value=key,default=key==source) for key,(label,_) in provider_cards.SOURCES.items()]))
    @classmethod
    async def from_custom_id(cls,interaction,item,match):return cls(int(match['user_id']))
    async def callback(self,interaction):
        if not provider_cards.enabled():
            await interaction.response.send_message('Source cards are not enabled. Use !profile.',ephemeral=True);return
        if interaction.guild_id!=GUILD_ID or db_pool is None:
            await interaction.response.send_message('Driver database unavailable.',ephemeral=True);return
        await interaction.response.defer()
        try:
            member=interaction.guild.get_member(self.user_id)
            values=interaction.data.get('values',[])
            if not member or len(values)!=1 or values[0] not in provider_cards.SOURCES:
                await interaction.followup.send('Source card unavailable.',ephemeral=True);return
            source,image,_=await load_provider_card(member,values[0])
            if image is None:
                await interaction.followup.send('Driver profile unavailable.',ephemeral=True);return
            await interaction.edit_original_response(attachments=[discord.File(image,filename='at-driver-profile.png')],view=source_card_view(member.id,source))
        except Exception as error:
            print(f'PROVIDER CARD RETRY: {type(error).__name__}',flush=True)
            await interaction.followup.send('Unable to load this source card. Please try again.',ephemeral=True)


class ProviderCardHistory(discord.ui.DynamicItem[discord.ui.Button],template=r'at:sourcehistory:(?P<user_id>[0-9]+):(?P<source>trucksbook|trucky|haulmp)'):
    def __init__(self,user_id,source):
        self.user_id,self.source=user_id,source
        super().__init__(discord.ui.Button(label='View Back (Private)',style=discord.ButtonStyle.secondary,custom_id=f'at:sourcehistory:{user_id}:{source}'))
    @classmethod
    async def from_custom_id(cls,interaction,item,match):return cls(int(match['user_id']),match['source'])
    async def callback(self,interaction):
        if not provider_cards.enabled():
            await interaction.response.send_message('Source cards are not enabled. Use !profile.',ephemeral=True);return
        if interaction.guild_id!=GUILD_ID or db_pool is None or interaction.user.id!=self.user_id:
            await interaction.response.send_message('Only this driver can view their source history.',ephemeral=True);return
        await interaction.response.defer(ephemeral=True)
        try:
            member=interaction.guild.get_member(self.user_id)
            if not member:
                await interaction.followup.send('Driver unavailable.',ephemeral=True);return
            _,_,record=await load_provider_card(member,self.source)
            if record is None:
                await interaction.followup.send('Source history unavailable.',ephemeral=True);return
            image=await asyncio.to_thread(provider_cards.render,member.display_name,self.source,record,True)
            pages=provider_cards.history_pages(self.source,record)
            kwargs={"view":ProviderHistoryView(self.user_id,self.source,0,pages)} if pages>1 else {}
            await interaction.followup.send(file=discord.File(image,filename='at-source-history.png'),ephemeral=True,**kwargs)
        except Exception as error:
            print(f'PROVIDER HISTORY RETRY: {type(error).__name__}',flush=True)
            await interaction.followup.send('Unable to load source history. Please try again.',ephemeral=True)


class ProviderHistoryView(discord.ui.View):
    # This view is ephemeral and short-lived; the persistent back button
    # reopens it after a timeout or a bot restart.
    def __init__(self,user_id,source,page,pages):
        super().__init__(timeout=300)
        self.user_id,self.source,self.page,self.pages=user_id,source,page,pages
        self.previous.disabled=page==0
        self.next.disabled=page+1>=pages

    async def interaction_check(self,interaction):
        if interaction.guild_id!=GUILD_ID or db_pool is None or interaction.user.id!=self.user_id:
            await interaction.response.send_message('Only this driver can view their source history.',ephemeral=True)
            return False
        return True

    async def show(self,interaction,delta):
        await interaction.response.defer()
        try:
            if not provider_cards.enabled():
                await interaction.followup.send('Source cards are not enabled. Use !profile.',ephemeral=True);return
            member=interaction.guild.get_member(self.user_id)
            if not member:
                await interaction.followup.send('Driver unavailable.',ephemeral=True);return
            _,_,record=await load_provider_card(member,self.source)
            if record is None:
                await interaction.followup.send('Source history unavailable.',ephemeral=True);return
            pages=provider_cards.history_pages(self.source,record)
            page=max(0,min(self.page+delta,pages-1))
            image=await asyncio.to_thread(provider_cards.render,member.display_name,self.source,record,True,page)
            await interaction.edit_original_response(attachments=[discord.File(image,filename='at-source-history.png')],
                view=ProviderHistoryView(self.user_id,self.source,page,pages))
            self.stop()
        except Exception as error:
            print(f'PROVIDER HISTORY PAGE RETRY: {type(error).__name__}',flush=True)
            await interaction.followup.send('Unable to load this page. Please try again.',ephemeral=True)

    @discord.ui.button(label='Previous',style=discord.ButtonStyle.secondary)
    async def previous(self,interaction,button):
        await self.show(interaction,-1)

    @discord.ui.button(label='Next',style=discord.ButtonStyle.primary)
    async def next(self,interaction,button):
        await self.show(interaction,1)


async def save_card_country(ctx, country: str):
    if ctx.guild is None or ctx.guild.id != GUILD_ID or db_pool is None:
        return
    choices = tachograph.countries()
    choice = tachograph.resolve_country(country)
    if not choice:
        await ctx.reply("Choose a country name or code, for example GB, IE or AU. Use CLEAR to remove it.", mention_author=False)
        return
    if ctx.interaction:
        await ctx.defer(ephemeral=True)
    async with db_pool.acquire() as connection:
        async with connection.transaction():
            if await fetch_driver_profile_stats(connection, ctx.author.id) is None:
                await ctx.reply("Complete driver registration first.", mention_author=False)
                return
            await tachograph.appearance(connection, ctx.author.id)
            await connection.execute(
                "UPDATE driver_card_preferences SET country_code=$2,preferences_updated_at=NOW() WHERE discord_user_id=$1",
                ctx.author.id, None if choice == "CLEAR" else choice,
            )
    label = "Not set" if choice == "CLEAR" else choices[choice]["name"]
    await ctx.reply(f"Card country saved: **{label}**. Use !profile to view it.", mention_author=False)


@bot.hybrid_command(name="country", description="Choose the country displayed on your driver card")
async def card_country(ctx, *, country: str):
    await save_card_country(ctx, country)


class UnlinkConfirmation(discord.ui.View):
    def __init__(self,actor_id,user_id,scope,fingerprint):
        super().__init__(timeout=120)
        self.actor_id,self.user_id,self.scope,self.fingerprint=actor_id,user_id,scope,fingerprint

    async def interaction_check(self,interaction):
        if interaction.user.id!=self.actor_id or interaction.guild_id!=GUILD_ID or not account_unlink.allowed(interaction.user,VERIFICATION_STAFF_ROLE_IDS):
            await interaction.response.send_message("Only the requesting A&T manager can confirm this action.",ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Confirm unlink",style=discord.ButtonStyle.danger)
    async def confirm_unlink(self,interaction,button):
        await interaction.response.defer(ephemeral=True)
        try:
            target=await interaction.guild.fetch_member(self.user_id)
            if account_unlink.protected_owner(target):
                raise ValueError("Owner accounts are protected from unlink testing. Use onboarding preview or /register to add sources.")
            await account_unlink.unlink(db_pool,self.user_id,self.actor_id,self.scope,self.fingerprint)
        except ValueError as error:
            await interaction.edit_original_response(content=str(error),embed=None,view=None)
            self.stop()
            return
        except Exception as error:
            print(f"ACCOUNT UNLINK FAILED: {type(error).__name__}",flush=True)
            await interaction.edit_original_response(content="Unable to unlink the accounts. No partial changes were saved. Try again shortly.",embed=None,view=None)
            self.stop()
            return
        await interaction.edit_original_response(content=f"Accounts unlinked for <@{self.user_id}>. Earned mileage, jobs, badges and truck/flag preferences are retained. The driver can use /register to reconnect.",embed=None,view=None,allowed_mentions=discord.AllowedMentions.none())
        self.stop()
        # Drop stale live ranks immediately, or restore the correct rank if a
        # separate valid tracking provider remains linked.
        try:
            await sync_unified_driver_roles(interaction.guild, self.user_id)
            await sync_competition_role(interaction.guild, "weekly", WEEKLY_CHAMPION_ROLE_ID)
            await sync_competition_role(interaction.guild, "monthly", DRIVER_OF_THE_MONTH_ROLE_ID)
        except Exception as error:
            print(f"UNLINK ROLE CLEANUP RETRY PENDING: {type(error).__name__}", flush=True)
        try:
            await log_verification(interaction.guild,"🔗 Management account unlink",f"Manager: <@{self.actor_id}>\nDriver: <@{self.user_id}>\nAccount selection: **{self.scope}**\nCareer history retained. Audit snapshot saved.")
        except Exception as error:
            print(f"UNLINK NOTICE PENDING: {type(error).__name__}",flush=True)
        # A completed/closed ticket is history. Do not try to refresh it
        # or restart sign-in there after a successful account unlink.
        try:
            async with db_pool.acquire() as conn:
                room=await conn.fetchrow("""SELECT s.verification_channel_id,s.status,f.completion_message_id
                    FROM unified_registration_sessions s LEFT JOIN driver_onboarding_flow f
                    ON f.discord_user_id=s.discord_user_id AND f.channel_id=s.verification_channel_id
                    WHERE s.discord_user_id=$1""",self.user_id)
            if (room and room['status']!='cancelled' and room['verification_channel_id']
                    and not room['completion_message_id'] and bot.get_channel(room['verification_channel_id']) is not None):
                await refresh_unified_registration(self.user_id)
        except Exception as error:
            print(f"UNLINK ACTIVE ROOM REFRESH DEFERRED: {type(error).__name__}",flush=True)

    @discord.ui.button(label="Cancel",style=discord.ButtonStyle.secondary)
    async def cancel_unlink(self,interaction,button):
        await interaction.response.edit_message(content="Unlink cancelled. Accounts are unchanged.",embed=None,view=None)
        self.stop()


@bot.hybrid_command(name="unlink",description="Management only: unlink a driver's selected accounts while retaining career history")
@discord.app_commands.default_permissions(manage_guild=True)
@discord.app_commands.choices(account=[
    discord.app_commands.Choice(name="TrucksBook",value="trucksbook"),
    discord.app_commands.Choice(name="Trucky",value="trucky"),
    discord.app_commands.Choice(name="HaulMP",value="haulmp"),
    discord.app_commands.Choice(name="Steam + all tracking accounts",value="steam"),
    discord.app_commands.Choice(name="All linked accounts",value="all")])
async def unlink_driver(ctx,driver:str,account:str):
    if ctx.guild is None or ctx.guild.id!=GUILD_ID or db_pool is None:
        return
    if not account_unlink.allowed(ctx.author,VERIFICATION_STAFF_ROLE_IDS):
        await ctx.reply("This command is restricted to A&T owners and Management.",ephemeral=True,mention_author=False)
        return
    if ctx.interaction is None:
        await ctx.reply("Use the /unlink slash command so the account review stays private.",mention_author=False)
        return
    scope=account.casefold()
    if scope not in account_unlink.SCOPES:
        await ctx.reply("Choose TrucksBook, Trucky, HaulMP, Steam + all tracking accounts, or All linked accounts.",ephemeral=True,mention_author=False)
        return
    await ctx.defer(ephemeral=True)
    try:
        async with db_pool.acquire() as connection:
            user_id=await account_unlink.resolve_target(connection,ctx.guild,driver)
            if user_id==ctx.guild.owner_id or account_unlink.protected_owner(await ctx.guild.fetch_member(user_id)):
                raise ValueError("Owner accounts are protected from unlink testing. Use onboarding preview or /register to add sources.")
            data,fingerprint,_=await account_unlink.snapshot(connection,user_id)
    except ValueError as error:
        await ctx.reply(str(error),ephemeral=True,mention_author=False)
        return
    lines=[f"**Driver:** <@{user_id}> (`{user_id}`)",f"**Account selection:** {scope}"]
    for row in data['links']:
        lines.append(f"{row['provider'].title()}: {discord.utils.escape_markdown(row.get('provider_display_name') or 'Linked')} (`{row['provider_account_id']}`)")
    if data['legacy'] and data['legacy']['trucksbook_user_id']:
        lines.append(f"Legacy TrucksBook: `{data['legacy']['trucksbook_user_id']}`")
    if data['haulmp'] or data['haulmp_review']:
        lines.append("HaulMP: active membership or reviewed identity recorded")
    if data['steam']:
        lines.append(f"Steam: `{data['steam']['steam_id64']}`")
    lines.append("\nEarned mileage, jobs, achievements and card preferences stay saved.")
    if scope in {'steam','all'}:
        lines.append("Steam unlinking disconnects TrucksBook, Trucky and HaulMP. The driver must verify their own Steam account again.")
    await ctx.reply(embed=onboarding_flow.panel("🔗 REVIEW ACCOUNT UNLINK","\n".join(lines)),
        view=UnlinkConfirmation(ctx.author.id,user_id,scope,fingerprint),ephemeral=True,mention_author=False)


@unlink_driver.autocomplete("driver")
async def unlink_driver_autocomplete(interaction,current):
    if interaction.guild_id!=GUILD_ID or not account_unlink.allowed(interaction.user,VERIFICATION_STAFF_ROLE_IDS): return []
    query=current.casefold().strip().lstrip('@')
    return [discord.app_commands.Choice(name=f"{member.display_name} (@{member.name})"[:100],value=str(member.id))
            for member in interaction.guild.members if not member.bot
            and (query in member.display_name.casefold() or query in member.name.casefold() or query in str(member.id))][:25]


@bot.hybrid_group(name="change", invoke_without_command=True, description="Change your driver card settings")
async def card_change(ctx):
    await ctx.reply("Use `!change country`, `!change truck`, `!change trailer`, `!change achievement` or `!change division` to update your driver card.", mention_author=False)


@card_change.command(name='achievement', description='Choose an earned club honour for the front of your card')
async def change_achievement(ctx, *, achievement: str):
    if ctx.guild is None or ctx.guild.id!=GUILD_ID or db_pool is None:return
    choice=achievement.casefold().strip();track='race' if choice.startswith('race ') else 'real'
    choice=choice.removeprefix('race ').removeprefix('real ').strip()
    selected=None
    if choice not in ('auto','automatic'):
        try:selected=int(float(choice.replace(',','').removesuffix('k').removesuffix('m'))*(1000000 if choice.endswith('m') else 1000 if choice.endswith('k') else 1))
        except (ValueError,OverflowError):selected=-1
    if ctx.interaction:await ctx.defer(ephemeral=True)
    async with db_pool.acquire() as conn:
        async with conn.transaction():
            profile=await fetch_driver_profile_stats(conn,ctx.author.id)
            if profile is None:
                await ctx.reply('Complete driver registration first.',mention_author=False);return
            profile=dict(profile);profile.update(await fetch_card_career_details(conn,ctx.author))
            earned=profile.get('race_permanent_achievements' if track=='race' else 'permanent_achievements',())
            if selected is not None and (selected not in tachograph.CLUBS or selected not in earned):
                await ctx.reply('Choose an earned club honour: `!change achievement 100k`, `!change achievement race 40k`, or `!change achievement auto`.',mention_author=False);return
            await tachograph.appearance(conn,ctx.author.id)
            await conn.execute('UPDATE driver_card_preferences SET featured_achievement=$2,featured_track=$3,preferences_updated_at=NOW() WHERE discord_user_id=$1',ctx.author.id,selected,track)
    await ctx.reply('Featured honour saved. Use `!profile` to view it.',mention_author=False)


@card_change.command(name='division', description='Choose a featured division from your Discord roles')
async def change_division(ctx, *, division: str):
    if ctx.guild is None or ctx.guild.id!=GUILD_ID or db_pool is None:return
    member=await ctx.guild.fetch_member(ctx.author.id)
    chosen=next((v for v in career_details.division_choices(member) if v.casefold()==division.casefold().strip()),None)
    if chosen is None:
        await ctx.reply('Choose one of your divisions: '+', '.join(career_details.division_choices(member)),mention_author=False);return
    if ctx.interaction:await ctx.defer(ephemeral=True)
    async with db_pool.acquire() as conn:
        async with conn.transaction():
            if await fetch_driver_profile_stats(conn,member.id) is None:
                await ctx.reply('Complete driver registration first.',mention_author=False);return
            await tachograph.appearance(conn,member.id)
            await conn.execute('UPDATE driver_card_preferences SET division=$2,preferences_updated_at=NOW() WHERE discord_user_id=$1',member.id,chosen)
    await ctx.reply('Featured division saved. Use `!profile` to view it.',mention_author=False)


@card_change.command(name="country", description="Choose the country displayed on your driver card")
async def change_country(ctx, *, country: str):
    await save_card_country(ctx, country)


@card_change.command(name="truck", description="Choose the fleet truck displayed on your driver card")
async def change_truck(ctx, *, truck: str):
    if ctx.guild is None or ctx.guild.id != GUILD_ID or db_pool is None:
        return
    key=tachograph.resolve_truck(truck)
    if not key:
        await ctx.reply("Choose a truck from the /change truck suggestions. Use its full fleet name.", mention_author=False)
        return
    if ctx.interaction:
        await ctx.defer(ephemeral=True)
    async with db_pool.acquire() as connection:
        async with connection.transaction():
            if await fetch_driver_profile_stats(connection,ctx.author.id) is None:
                await ctx.reply("Complete driver registration first.",mention_author=False)
                return
            prefs=await tachograph.appearance(connection,ctx.author.id)
            trailer=trailer_catalog.chosen(key,prefs.get('trailer_key'))
            await connection.execute("UPDATE driver_card_preferences SET truck_key=$2,trailer_key=$3,preferences_updated_at=NOW() WHERE discord_user_id=$1",ctx.author.id,key,trailer)
    await ctx.reply(f"Card truck saved: **{tachograph.available_trucks()[key]}**. Trailer: **{trailer_catalog.label(key,trailer)}**. Use !profile to view it.",mention_author=False)


@change_truck.autocomplete("truck")
async def truck_autocomplete(interaction,current):
    query=current.casefold().replace("×","x").strip()
    return [discord.app_commands.Choice(name=label,value=key)
            for key,label in tachograph.available_trucks().items()
            if query in label.casefold().replace("×","x") or query in key.casefold()][:25]


@card_change.command(name="trailer", description="Choose compatible trailer or oversize cargo for your driver card")
async def change_trailer(ctx, *, trailer: str):
    if ctx.guild is None or ctx.guild.id!=GUILD_ID or db_pool is None or getattr(ctx.author,'bot',False):
        return
    if ctx.interaction:
        await ctx.defer(ephemeral=True)
    async with db_pool.acquire() as connection:
        async with connection.transaction():
            if await fetch_driver_profile_stats(connection,ctx.author.id) is None:
                await ctx.reply("Complete driver registration first.",mention_author=False)
                return
            prefs=await tachograph.appearance(connection,ctx.author.id)
            truck=prefs['truck_key']
            selected=trailer_catalog.resolve(truck,trailer)
            if not selected:
                options=trailer_catalog.available(truck)
                await ctx.reply("Choose a compatible trailer for this truck: "+", ".join(f"`{key}` — {label}" for key,label in options.items())+".",mention_author=False)
                return
            await connection.execute("UPDATE driver_card_preferences SET trailer_key=$2,preferences_updated_at=NOW() WHERE discord_user_id=$1",ctx.author.id,selected)
    await ctx.reply(f"Card trailer saved: **{trailer_catalog.label(truck,selected)}**. Use !profile to view it.",mention_author=False)


@change_trailer.autocomplete("trailer")
async def trailer_autocomplete(interaction,current):
    if interaction.guild_id!=GUILD_ID or db_pool is None or getattr(interaction.user,'bot',False):
        return []
    async with db_pool.acquire() as connection:
        truck=await connection.fetchval("SELECT truck_key FROM driver_card_preferences WHERE discord_user_id=$1",interaction.user.id)
    query=current.casefold().strip()
    return [discord.app_commands.Choice(name=label,value=key)
            for key,label in trailer_catalog.available(truck).items()
            if query in label.casefold() or query in key.casefold()][:25]


@change_country.autocomplete("country")
@card_country.autocomplete("country")
async def country_autocomplete(interaction, current):
    query = current.casefold()
    choices = [
        discord.app_commands.Choice(name=value["name"], value=key)
        for key, value in tachograph.countries().items()
        if query in value["name"].casefold() or query in key.casefold()
    ]
    return choices[:24] + [discord.app_commands.Choice(name="Clear country", value="CLEAR")]


@bot.command(
    name="profile"
)
async def driver_profile(
    ctx,
    member: discord.Member = None,
):
    """Display a linked driver's read-only A&T progression profile."""
    if ctx.guild is None:
        await ctx.reply(
            (
                "The A&T driver profile command can "
                "only be used inside the server."
            ),
            mention_author=False,
        )
        return

    if ctx.guild.id != GUILD_ID:
        return

    target_member = member or ctx.author

    if db_pool is None:
        await ctx.reply(
            (
                "❌ The A&T driver database is "
                "currently unavailable. Please try "
                "again shortly."
            ),
            mention_author=False,
        )
        return

    try:
        async with db_pool.acquire() as connection:
            async with connection.transaction(readonly=True):
                profile=await fetch_driver_profile_stats(connection,target_member.id)
                pending_haulmp=(provider_cards.enabled() and target_member.id==ctx.author.id and await provider_cards.haulmp_requested(connection,target_member.id))

    except Exception as error:
        print(
            "PROFILE DATABASE ERROR: "
            f"{error}"
        )

        await ctx.reply(
            (
                "❌ The A&T driver database could "
                "not be reached. Please try again "
                "shortly."
            ),
            mention_author=False,
        )
        return

    if profile is None and not pending_haulmp:
        if target_member.id == ctx.author.id:
            message = (
                "❌ Your Discord account is not "
                "linked to an A&T "
                "driver profile. Please complete "
                "driver verification first."
            )
        else:
            message = (
                f"❌ {target_member.mention} is not "
                "linked to an A&T "
                "driver profile."
            )

        await ctx.reply(
            message,
            mention_author=False,
        )
        return

    try:
        if provider_cards.enabled():
            source,profile_png,_=await load_provider_card(target_member)
            if profile_png is None:
                await ctx.reply("Driver profile unavailable.",mention_author=False);return
            view=source_card_view(target_member.id,source)
        else:
            profile_png=await make_tachograph(target_member,profile,"front")
            view=tachograph_view(target_member.id,"back")
        await ctx.send(file=discord.File(profile_png,filename="at-driver-profile.png"),view=view)
    except Exception as error:
        print(f"GRAPHICAL PROFILE FALLBACK: {error}")
        if profile is None:await ctx.reply("Source card unavailable. Your onboarding choice is preserved.",mention_author=False)
        else:await ctx.send(embed=build_driver_profile_embed(target_member,profile))



@driver_profile.error
async def driver_profile_error(
    ctx,
    error,
):
    if isinstance(
        error,
        commands.MemberNotFound,
    ):
        await ctx.reply(
            (
                "❌ I could not find that Discord "
                "member. Mention a current server "
                "member, for example: "
                "`!profile @Driver`"
            ),
            mention_author=False,
        )
        return

    print(
        "PROFILE COMMAND ERROR: "
        f"{error}"
    )

    await ctx.reply(
        (
            "❌ I could not display that driver "
            "profile. Please try again shortly."
        ),
        mention_author=False,
    )


# --------------------------------------------------
# OPTIONAL TRUCKY HUB ACCOUNT LINKING (NO MILEAGE WRITES)
# --------------------------------------------------

TRUCKY_LINK_LOG_CHANNEL_ID = optional_snowflake_env("TRUCKY_LINK_LOG_CHANNEL_ID")


async def notify_trucky_link_staff(guild, heading, message):
    if not TRUCKY_LINK_LOG_CHANNEL_ID:
        print("TRUCKY LINK LOG: TRUCKY_LINK_LOG_CHANNEL_ID is not configured")
        return
    channel = guild.get_channel(TRUCKY_LINK_LOG_CHANNEL_ID)
    if channel is None:
        print("TRUCKY LINK LOG: configured channel not found")
        return
    try:
        await channel.send(embed=discord.Embed(title=heading, description=message, color=0x19B7CA))
    except discord.HTTPException as error:
        print(f"TRUCKY LINK LOG ERROR: {error}")


@bot.command(name="linktrucky")
async def link_trucky(ctx, account_id: str = None, *, display_name: str = None):
    """Redirect to the Steam-backed, signed-event Trucky registration flow."""
    if ctx.guild is None or ctx.guild.id != GUILD_ID or ctx.author.bot:
        return
    await ctx.reply(
        "Use `/register` in the A&T onboarding channel, verify Steam with `!linksteam`, "
        "then submit your Trucky ID with `!registertrucky`. A fresh signed Trucky "
        "completed-job event must match your Steam identity before the link is accepted.",
        mention_author=False,
    )


# Company membership is separate from Discord presence. Reports never repair miles.
driver_membership_snapshot_v2 = {}
driver_membership_lock_v2 = asyncio.Lock()


async def refresh_driver_memberships_v2(guild):
    import driver_membership_v2
    import trucky_membership_adapter
    async with driver_membership_lock_v2:
        async with db_pool.acquire() as connection:
            rows = await connection.fetch("""
                SELECT ids.discord_user_id,
                       CASE WHEN legacy.trucksbook_user_id IS NOT NULL
                                  AND tb.provider_account_id IS NOT NULL
                                  AND legacy.trucksbook_user_id::TEXT <> tb.provider_account_id
                            THEN NULL ELSE COALESCE(legacy.trucksbook_user_id::TEXT,
                                                   tb.provider_account_id) END AS trucksbook_user_id,
                       COALESCE(legacy.trucksbook_name, tb.provider_display_name) AS trucksbook_name,
                       (legacy.trucksbook_user_id IS NOT NULL AND tb.provider_account_id IS NOT NULL
                        AND legacy.trucksbook_user_id::TEXT <> tb.provider_account_id) AS trucksbook_link_conflict,
                       trucky.provider_account_id AS trucky_account_id,
                       verification.status AS registration_status
                FROM (SELECT discord_user_id FROM driver_links
                      UNION SELECT discord_user_id FROM driver_progress
                      UNION SELECT discord_user_id FROM unified_provider_links) ids
                LEFT JOIN driver_links legacy USING (discord_user_id)
                LEFT JOIN driver_verifications verification USING (discord_user_id)
                LEFT JOIN unified_provider_links tb
                  ON tb.discord_user_id=ids.discord_user_id AND tb.provider='trucksbook'
                LEFT JOIN unified_provider_links trucky
                  ON trucky.discord_user_id=ids.discord_user_id
                 AND trucky.provider='trucky' AND trucky.verified_at IS NOT NULL
                ORDER BY ids.discord_user_id
            """)
        try:
            roster = await trucky_membership_adapter.fetch_current_member_ids()
        except trucky_membership_adapter.MembershipUnavailable:
            roster = None
        departures = set()
        channel = guild.get_channel(1541479027024470086)
        source = os.getenv("TRUCKSBOOK_ADMIN_WEBHOOK_ID", "")
        if channel is not None and source.isascii() and source.isdecimal() and len(source) <= 20:
            try:
                departures = await driver_membership_v2.trucksbook_departures(channel, int(source))
            except discord.HTTPException as error:
                print(f"TRUCKSBOOK ADMIN HISTORY unavailable: {error.status}", flush=True)

        async def lookup_membership(account):
            profile = await fetch_trucksbook_profile(account)
            if account in departures and profile.get("belongs_to_at") is not True:
                return dict(profile, success=True, membership_status="not_member")
            return profile

        reports = await driver_membership_v2.inspect_drivers(
            rows, guild, roster, lookup_membership)
        driver_membership_snapshot_v2.clear()
        driver_membership_snapshot_v2.update({r["discord_user_id"]: r for r in reports})
        return reports


@tasks.loop(hours=6)
async def monitor_driver_memberships_v2():
    guild = bot.get_guild(GUILD_ID)
    if guild is None or db_pool is None:
        return
    try:
        await refresh_driver_memberships_v2(guild)
    except Exception as error:
        print(f"DRIVER MEMBERSHIP MONITOR unavailable: {type(error).__name__}", flush=True)


@monitor_driver_memberships_v2.before_loop
async def before_driver_membership_monitor_v2():
    await bot.wait_until_ready()


@bot.command(name="checkdrivers")
@commands.guild_only()
@commands.has_permissions(administrator=True)
@commands.cooldown(1, 300, commands.BucketType.guild)
async def check_drivers_v2(ctx):
    if ctx.guild.id != GUILD_ID or db_pool is None:
        return
    await ctx.reply("Checking saved account IDs against company membership. No mileage or registration changes.",
                    allowed_mentions=discord.AllowedMentions.none())
    reports = await refresh_driver_memberships_v2(ctx.guild)
    lines = [f"<@{r['discord_user_id']}>: {r['company']} | Discord: {r['discord']} | "
             f"TrucksBook: {discord.utils.escape_markdown((r['trucksbook_name'] or 'not linked')[:60])} / ID {r['trucksbook_user_id'] or 'not saved'} / {r['trucksbook']} | Trucky: {r['trucky']} | Registration: {r['registration_status'] or 'not recorded'}" for r in reports]
    for start in range(0, len(lines), 8):
        await ctx.reply("\n".join(lines[start:start+8]), allowed_mentions=discord.AllowedMentions.none())
    if not lines:
        await ctx.reply("No saved driver accounts found.")


@bot.command(name="check", aliases=["Check"])
@commands.guild_only()
@commands.has_permissions(administrator=True)
@commands.cooldown(1, 30, commands.BucketType.user)
async def check_driver_v2(ctx, *, driver: str = ""):
    if ctx.guild.id != GUILD_ID or db_pool is None:
        return
    reports = await refresh_driver_memberships_v2(ctx.guild)
    from driver_membership_v2 import resolve_driver_query
    try:
        driver_id = resolve_driver_query(driver, ctx.guild, reports)
    except ValueError:
        await ctx.reply("More than one driver matches that name. Select their Discord @mention or use their numeric Discord ID.",
                        allowed_mentions=discord.AllowedMentions.none())
        return
    if driver_id is None:
        await ctx.reply("Driver not found. Use `!check @Driver`, their exact Discord/TrucksBook name, or their numeric Discord ID.",
                        allowed_mentions=discord.AllowedMentions.none())
        return
    report = next((r for r in reports if r["discord_user_id"] == driver_id), None)
    if report is None:
        await ctx.reply("No saved account links for that driver; company membership is unknown.")
        return
    await ctx.reply(f"<@{driver_id}>: {report['company']}\nDiscord: {report['discord']}\n"
                    f"TrucksBook: {report['trucksbook']} | Trucky: {report['trucky']}\n"
                    f"Saved TrucksBook name: {discord.utils.escape_markdown(report['trucksbook_name'] or 'not saved')}\n"
                    f"Saved TrucksBook ID: {report['trucksbook_user_id'] or 'not saved'}\n"
                    f"Saved registration status: {report['registration_status'] or 'not recorded'}\n"
                    f"Conflicting saved links: {'yes — review required' if report['trucksbook_link_conflict'] else 'no'}\n"
                    f"Checked: {report['checked_at']}\nRead-only: mileage, registration, roles and achievements unchanged.",
                    allowed_mentions=discord.AllowedMentions.none())


@bot.command(name="myaccounts")
async def my_accounts(ctx):
    if ctx.guild is None or ctx.guild.id != GUILD_ID or db_pool is None:
        return
    async with db_pool.acquire() as conn:
        tb = await conn.fetchrow(
            "SELECT trucksbook_name FROM driver_links WHERE discord_user_id=$1",
            ctx.author.id,
        )
        tr = await conn.fetchrow(
            """SELECT provider_display_name AS trucky_display_name,
                      provider_account_id AS trucky_account_id
               FROM unified_provider_links
               WHERE discord_user_id=$1 AND provider='trucky'
                 AND verified_at IS NOT NULL""",
            ctx.author.id,
        )
        pending = await conn.fetchval(
            """SELECT status FROM unified_provider_claims
               WHERE discord_user_id=$1 AND provider='trucky'""",
            ctx.author.id,
        )
    await ctx.reply(
        f"Discord: {ctx.author.mention}\n"
        f"TrucksBook: {discord.utils.escape_markdown(tb['trucksbook_name']) if tb else 'Not linked'}\n"
        f"Trucky: {discord.utils.escape_markdown(tr['trucky_display_name']) if tr else ('Request ' + pending if pending else 'Not linked (optional)')}",
        mention_author=False,
    )


@bot.command(name="approvetrucky")
async def approve_trucky(ctx, member: discord.Member = None):
    if ctx.guild is None or ctx.guild.id != GUILD_ID or not member_is_verification_staff(ctx.author):
        return
    if member is None or db_pool is None:
        await ctx.reply("Usage: `!approvetrucky @driver`", mention_author=False)
        return
    await ctx.reply(
        "Manual approval cannot prove Trucky ownership. The account must be linked "
        "through Steam OpenID and a fresh, signed Trucky completed-job event.",
        mention_author=False,
    )


@bot.command(name="rejecttrucky")
async def reject_trucky(ctx, member: discord.Member = None):
    if ctx.guild is None or ctx.guild.id != GUILD_ID or not member_is_verification_staff(ctx.author):
        return
    if member is None or db_pool is None:
        await ctx.reply("Usage: `!rejecttrucky @driver`", mention_author=False)
        return
    changed = await trucky_linking.reject_link(db_pool, member.id, ctx.author.id)
    await ctx.reply("Request rejected." if changed else "No pending request.", mention_author=False)
    if changed:
        await notify_trucky_link_staff(ctx.guild, "Trucky account link rejected",
                                      f"Driver: {member.mention}\nReviewed by: {ctx.author.mention}")


@bot.command(name="driverlinks")
async def driver_links_overview(ctx):
    if ctx.guild is None or ctx.guild.id != GUILD_ID or not member_is_verification_staff(ctx.author):
        return
    if db_pool is None:
        return
    async with db_pool.acquire() as conn:
        rows = await conn.fetch(
            """SELECT d.discord_user_id, d.trucksbook_name,
                      t.trucky_display_name, q.status AS request_status
               FROM driver_links d
               LEFT JOIN trucky_driver_links t USING (discord_user_id)
               LEFT JOIN trucky_link_requests q USING (discord_user_id)
               ORDER BY d.trucksbook_name LIMIT 100"""
        )
    lines = [
        f"<@{r['discord_user_id']}> | TB: {discord.utils.escape_markdown(r['trucksbook_name'])} | "
        f"Trucky: {discord.utils.escape_markdown(r['trucky_display_name']) if r['trucky_display_name'] else (r['request_status'] or 'Not linked')}"
        for r in rows
    ]
    chunk = ""
    for line in lines or ["No linked drivers found."]:
        if len(chunk) + len(line) + 1 > 1750:
            await ctx.reply(chunk, mention_author=False)
            chunk = ""
        chunk += line + "\n"
    if chunk:
        await ctx.reply(chunk, mention_author=False)


@bot.hybrid_command(
    name="register",
    description="Start private A&T Steam and tracking-account registration",
)
async def register_driver(ctx):
    async def onboarding_reply(message, **kwargs):
        if ctx.interaction is not None:
            kwargs["ephemeral"] = True
        return await ctx.reply(message, **kwargs)

    # Command must be used in the permanent
    # driver onboarding channel.

    if ctx.guild is None:
        return

    if ctx.guild.id != GUILD_ID:
        return

    member = ctx.author
    if member.bot:
        return
    if ctx.channel.id != ONBOARDING_CHANNEL_ID and not recruitment_ticket_bridge.enabled():
        await onboarding_reply("Please use the A&T driver onboarding channel to start verification.",mention_author=False)
        return

    # Respond to slash commands before database checks and channel creation,
    # which can otherwise exceed Discord's three-second interaction deadline.
    if ctx.interaction is not None:
        await ctx.defer(ephemeral=True)

    if db_pool is None:
        await onboarding_reply(
            "The A&T verification database is "
            "currently unavailable. Please try "
            "again shortly.",
            mention_author=False,
        )
        return

    adopt_ticket=False
    if ctx.channel.id!=ONBOARDING_CHANNEL_ID:
        import unified_registration_workflow_v2 as registration
        if not registration.enabled():
            await onboarding_reply("Secure onboarding is temporarily unavailable. Your existing recruitment ticket is preserved.",mention_author=False);return
        try:
            adopt_ticket=await recruitment_ticket_bridge.identify(db_pool,ctx.channel,member,GUILD_ID,VERIFICATION_CATEGORY_ID,VERIFICATION_STAFF_ROLE_IDS)
        except Exception as error:
            print("RECRUITMENT TICKET CHECK FAILED: %s" % type(error).__name__,flush=True)
        if not adopt_ticket:
            await onboarding_reply("Use /register in your own A&T recruitment ticket or the driver onboarding channel.",mention_author=False);return
    if not await accepted_application_onboarding.permitted(ctx):
        guidance=accepted_application_onboarding.guidance()
        if adopt_ticket:
            guidance="Complete your website application, verify your email and link this Discord account in the Drivers Hub. Once accepted, retry /register here; your private recruitment ticket stays open."
        await onboarding_reply(guidance,mention_author=False);return

    # ------------------------------------------
    # CHECK FOR EXISTING DRIVER LINK
    # ------------------------------------------

    existing_driver_linked = await driver_already_linked(member.id)
    # Existing drivers may complete Steam verification without losing their
    # legacy TrucksBook identity, mileage, rank, or verification status.

    # ------------------------------------------
    # CHECK EXISTING VERIFICATION
    # ------------------------------------------

    existing = await get_verification_by_user(
        member.id
    )

    if existing and (existing_driver_linked or existing["status"] in ("pending", "confirmed", "completed")):
        existing_channel_id = (
            existing[
                "verification_channel_id"
            ]
        )

        if existing_channel_id:
            existing_channel = (
                ctx.guild.get_channel(
                    int(existing_channel_id)
                )
            )

            if existing_channel:
                if adopt_ticket and existing_channel.id!=ctx.channel.id:
                    await onboarding_reply("An active registration already exists. Continue in that private room or contact Recruitment before switching tickets.",mention_author=False);return
                import unified_registration_workflow_v2 as registration
                if registration.enabled():
                    await unified_driver_profiles.begin_registration(db_pool, member.id, existing_channel.id)
                    await registration.complete_if_ready(db_pool, member.id)
                    await refresh_unified_registration(member.id)
                await onboarding_reply(
                    (
                        f"{member.mention}, you already "
                        "have an active verification: "
                        f"{existing_channel.mention}"
                    ),
                    mention_author=False,
                )
                return

        # Stale database record.
        # If its old channel no longer exists,
        # allow a fresh verification channel.

    # ------------------------------------------
    # FIND VERIFICATION CATEGORY
    # ------------------------------------------

    category = ctx.guild.get_channel(
        VERIFICATION_CATEGORY_ID
    )

    if not adopt_ticket and not isinstance(
        category,
        discord.CategoryChannel,
    ):
        await onboarding_reply(
            (
                "A&T verification is not currently "
                "available because the verification "
                "category could not be found."
            ),
            mention_author=False,
        )

        print(
            "ONBOARDING ERROR: "
            "Verification category unavailable."
        )
        return

    # ------------------------------------------
    # PRIVATE CHANNEL PERMISSIONS
    # ------------------------------------------

    overwrites = {
        ctx.guild.default_role:
            discord.PermissionOverwrite(
                view_channel=False
            ),

        member:
            discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                embed_links=True,
                attach_files=True,
            ),

        ctx.guild.me:
            discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
                manage_messages=True,
                embed_links=True,
                attach_files=True,
            ),
    }

    for role_id in (
        VERIFICATION_STAFF_ROLE_IDS
    ):
        role = ctx.guild.get_role(
            role_id
        )

        if role is not None:
            overwrites[role] = (
                discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    manage_messages=True,
                    embed_links=True,
                )
            )

    # ------------------------------------------
    # CREATE PRIVATE CHANNEL
    # ------------------------------------------

    try:
        verification_channel = ctx.channel if adopt_ticket else (
            await ctx.guild.create_text_channel(
                name=safe_channel_name(
                    member
                ),
                category=category,
                overwrites=overwrites,
                reason=(
                    "A&T Transport driver "
                    "verification started"
                ),
            )
        )

    except discord.Forbidden:
        await onboarding_reply(
            (
                "I could not create your private "
                "verification channel. A&T "
                "Management has been notified."
            ),
            mention_author=False,
        )

        print(
            "ONBOARDING ERROR: "
            "Bot cannot create verification channels."
        )
        return

    except discord.HTTPException as error:
        await onboarding_reply(
            (
                "Discord could not create your "
                "verification channel. Please try "
                "again shortly."
            ),
            mention_author=False,
        )

        print(
            "ONBOARDING CHANNEL ERROR: "
            f"{error}"
        )
        return

    # ------------------------------------------
    # SAVE APPLICATION
    # ------------------------------------------

    try:
        if existing_driver_linked or existing:
            saved = await save_existing_driver_verification_channel(
                member.id, verification_channel.id
            )
        else:
            saved = await save_new_verification(
                member.id, verification_channel.id,
            )
        # V2 shadow-write: do not activate or modify legacy mileage.
        await unified_driver_profiles.begin_registration(
            db_pool, member.id, verification_channel.id
        )

    except Exception as error:
        print(
            "ONBOARDING DATABASE ERROR: "
            f"{error}"
        )

        if not adopt_ticket:
            try:
                await verification_channel.delete(reason="A&T verification database save failed")
            except discord.HTTPException:
                pass

        await onboarding_reply(
            (
                "Your verification could not be "
                "started because of a database "
                "error. Please try again shortly."
            ),
            mention_author=False,
        )
        return

    if not saved:
        if not adopt_ticket:
            try:
                await verification_channel.delete(reason="A&T verification database unavailable")
            except discord.HTTPException:
                pass

        await onboarding_reply(
            (
                "The A&T verification database "
                "is currently unavailable."
            ),
            mention_author=False,
        )
        return

    # ------------------------------------------
    # PRIVATE WELCOME MESSAGE
    # ------------------------------------------

    # Welcome poster is idempotent; a ticket already received it on arrival.
    # Only now may the standard numbered secure linking workflow start.
    await onboarding_flow.send_recruitment_banner_once(db_pool,verification_channel,member.id)

    embed = discord.Embed(
        title="🚛 A&T TRANSPORT LTD — UNIFIED DRIVER REGISTRATION",
        description=(
            f"Welcome {member.mention}!\n\n"
            "**Choose your tracking provider: TrucksBook, Trucky, or both.**\n"
            "Only one verified account is required to activate your A&T Driver Profile.\n\n"
            "First verify your identity with `!linksteam`.\n"
            "**TrucksBook** — Submit `!registertrucksbook 123456` using your TrucksBook profile ID. This records a pending claim only.\n"
            "**Trucky** — Submit `!registertrucky 209123` using your Trucky account ID.\n\n"
            "You may submit both IDs. Each provider requires independent membership "
            "and ownership verification by A&T Management before activation. TrucksBook ownership remains pending provider-supported verification; Steam is verified separately.\n"
            "Steam verification is required before a new provider claim can be approved.\n\n"
            "If you started by mistake, type `!cancel`.\n"
            "🔒 This channel is private to you and authorised A&T Management."
        ),
        colour=discord.Colour.blue(),
    )

    embed.set_footer(
        text=(
            "A&T Transport LTD • "
            "Driven Beyond Horizons"
        )
    )

    import unified_registration_workflow_v2 as registration
    if registration.enabled():
        await registration.complete_if_ready(db_pool, member.id)
        await refresh_unified_registration(member.id)
    else:
        await verification_channel.send(content=member.mention, embed=embed)

    await onboarding_reply(
        (
            f"{member.mention}, your private " +
            ("registration continues in this ticket: " if adopt_ticket else "verification channel has been created: ") +
            f"{verification_channel.mention}"
        ),
        mention_author=False,
    )

    if adopt_ticket:
        print("RECRUITMENT TICKET: secure registration started after eligibility",flush=True)

    await log_verification(
        ctx.guild,
        "🔐 Driver Verification Started",
        (
            f"**Driver:** {member.mention}\n"
            f"**Discord ID:** `{member.id}`\n"
            f"**Channel:** "
            f"{verification_channel.mention}\n"
            "**Status:** Pending provider verification"
        ),
    )

    print("--------------------------------")
    print("A&T DRIVER VERIFICATION STARTED")
    print(
        f"Discord User: {member} "
        f"({member.id})"
    )
    print(
        "Verification Channel: "
        f"{verification_channel.id}"
    )
    print("--------------------------------")




@bot.command(name="linksteam")
async def link_steam_for_registration(ctx):
    """Issue a one-time Steam sign-in URL in the applicant's private channel."""
    if ctx.guild is None or ctx.guild.id != GUILD_ID or ctx.author.bot:
        return
    if db_pool is None:
        await ctx.reply("Registration is temporarily unavailable.", mention_author=False)
        return
    verification = await get_verification_by_channel(ctx.channel.id)
    if verification is None or int(verification["discord_user_id"]) != ctx.author.id:
        await ctx.reply("Use `!linksteam` in your own private /register channel.", mention_author=False)
        return
    import accepted_application_onboarding
    if not await accepted_application_onboarding.permitted(ctx):
        await ctx.reply(accepted_application_onboarding.guidance(),mention_author=False);return
    callback = os.getenv("AT_STEAM_CALLBACK_URL", "").strip()
    realm = os.getenv("AT_STEAM_REALM", "").strip()
    if not callback or not realm:
        await ctx.reply("Steam linking is not enabled yet. Your existing registration is unaffected.", mention_author=False)
        return
    try:
        from urllib.parse import urlsplit
        cb, root = urlsplit(callback), urlsplit(realm)
        if (cb.scheme != "https" or root.scheme != "https"
                or cb.netloc != root.netloc or cb.path != "/auth/steam/callback"
                or cb.fragment or cb.username or cb.password):
            raise ValueError("Steam callback configuration is invalid")
        steam_openid_v2.make_login_url(callback, realm)
        return_to = await unified_driver_profiles.create_steam_auth_state(
            db_pool, ctx.author.id, callback
        )
        url = steam_openid_v2.make_login_url(return_to, realm)
    except Exception as error:
        print(f"STEAM LINK ERROR: {type(error).__name__}", flush=True)
        await ctx.reply("Could not create a secure Steam login. Please try later.", mention_author=False)
        return
    await refresh_unified_registration(ctx.author.id)
    await ctx.reply(embed=onboarding_flow.steam_signin(url),mention_author=False)



@bot.command(name="truckyidentitycheck")
async def trucky_identity_diagnostics(ctx, account_id: str = None):
    """Management-only read-only Trucky field inventory; never expose token or IDs."""
    if ctx.guild is None or ctx.guild.id != GUILD_ID:
        await ctx.reply("This diagnostic is only available in the configured staging server.", mention_author=False)
        return
    if not member_is_verification_staff(ctx.author):
        await ctx.reply(
            "This diagnostic requires a configured A&T verification-staff role. "
            "Ask the staging administrator to configure VERIFICATION_STAFF_ROLE_IDS for this server.",
            mention_author=False,
        )
        return
    if not account_id or not account_id.isdecimal():
        await ctx.reply("Usage: `!truckyidentitycheck 209123`", mention_author=False)
        return
    try:
        details = await trucky_membership_adapter.inspect_member_identity_fields(account_id)
    except (ValueError, trucky_membership_adapter.MembershipUnavailable) as error:
        await ctx.reply(f"Identity diagnostic unavailable: {error}", mention_author=False)
        return
    field_types = details["field_types"]
    keys = ", ".join(f"`{key}` ({value})" for key, value in sorted(field_types.items()))
    await ctx.reply(
        f"Trucky roster account found: **{details['found']}**. "
        f"Returned field names/types: {keys or 'none'}. "
        "**No Steam ID has been trusted or approved by this diagnostic.**",
        mention_author=False,
    )


@bot.command(name="steamstatus")
async def steam_registration_status(ctx):
    """Show the applicant whether Steam ownership was verified."""
    if ctx.guild is None or ctx.guild.id != GUILD_ID or db_pool is None:
        return
    verification = await get_verification_by_channel(ctx.channel.id)
    if verification is None or int(verification["discord_user_id"]) != ctx.author.id:
        await ctx.reply("Use this in your own private /register channel.", mention_author=False)
        return
    async with db_pool.acquire() as conn:
        steam_id = await conn.fetchval(
            "SELECT steam_id64 FROM unified_steam_links WHERE discord_user_id=$1",
            ctx.author.id,
        )
    await refresh_unified_registration(ctx.author.id)
    if steam_id:
        await ctx.reply(
            f"✅ Steam identity verified and linked: `{steam_id}`. "
            "Provider account verification is still required.",
            mention_author=False,
        )
    else:
        await ctx.reply(
            "⏳ Steam is not linked yet. Use `!linksteam` to verify your Steam account.",
            mention_author=False,
        )


@bot.command(name="registertrucksbook")
async def register_trucksbook_in_channel(ctx, account_id: str = None):
    """Submit a pending TrucksBook claim; a supplied ID is never proof of ownership."""
    import unified_registration_workflow_v2 as registration
    if registration.enabled():
        await link_registration_provider(ctx, "trucksbook", account_id)
        return
    if ctx.guild is None or ctx.guild.id != GUILD_ID or ctx.author.bot:
        return
    if db_pool is None:
        await ctx.reply("Registration database is unavailable.", mention_author=False)
        return
    verification = await get_verification_by_channel(ctx.channel.id)
    if verification is None or int(verification["discord_user_id"]) != ctx.author.id:
        await ctx.reply("Use this command in your own private /register channel.", mention_author=False)
        return
    if not account_id or not account_id.isascii() or not account_id.isdecimal():
        await ctx.reply("Use `!registertrucksbook <numeric profile ID>` in this private channel.", mention_author=False)
        return
    try:
        await unified_driver_profiles.submit_trucksbook_pending_claim(
            db_pool, ctx.author.id, account_id
        )
    except ValueError as error:
        await ctx.reply(str(error), mention_author=False)
        return
    except Exception as error:
        print(f"V2 TRUCKSBOOK PENDING CLAIM ERROR: {type(error).__name__}: {error}")
        await ctx.reply("Could not record your pending claim. Please contact A&T Management.", mention_author=False)
        return
    await ctx.reply(
        "Your TrucksBook account ID is recorded as **pending verification**. "
        "The ID and profile name alone do not prove ownership, so no verified link or mileage is created. "
        "TrucksBook normally uses email/password login. Verify Steam separately with A&T. "
        "In isolated staging, independent staff can review your signed-in TrucksBook profile, "
        "its read-only Steam mapping and A&T membership. The old Steam-login flow stays disabled. "
        "Do not share passwords, authentication codes, session cookies or recovery codes.",
        mention_author=False,
    )


@bot.command(name="haulmp")
async def select_haulmp_onboarding(ctx,haulmp_id:str=None):
    import unified_registration_workflow_v2 as registration
    import accepted_application_onboarding
    if not registration.enabled() or ctx.guild is None or ctx.guild.id!=GUILD_ID or ctx.author.bot or db_pool is None:return
    if not onboarding_sequence.enabled():
        await ctx.reply("HaulMP account linking is not enabled yet.",mention_author=False);return
    verification=await get_verification_by_channel(ctx.channel.id)
    if not verification or int(verification["discord_user_id"])!=ctx.author.id:
        await ctx.reply("Use this in your own private /register channel.",mention_author=False);return
    if not await accepted_application_onboarding.permitted(ctx):
        await ctx.reply(accepted_application_onboarding.guidance(),mention_author=False);return
    from haulmp_public_roster import lookup_membership
    if onboarding_sequence.selection_enabled():
        current=await registration.state(db_pool,ctx.author.id)
        if not onboarding_sequence.provider_stage_allowed(current,'haulmp'):
            await ctx.reply("Follow the current numbered step. Use !providers to choose or change your tracking platforms.",mention_author=False);return
    if not haulmp_id:
        await ctx.reply("Enter your exact HaulMP username: `!haulmp YOUR_USERNAME` (or your official forum profile URL). I will check A&T roster membership. You can also use `!skip`. No selection has been recorded yet.",mention_author=False);return
    _,handle=haulmp_link_review.pending_input(haulmp_id)
    if not handle:
        await ctx.reply("Use `!haulmp YOUR_USERNAME` or the exact official HaulMP forum profile URL. Use your account handle, not your displayed driver name.",mention_author=False);return
    view=await registration.state(db_pool,ctx.author.id)
    if view.get('steam_status')!='Verified':
        await ctx.reply("Verify Steam first with `!linksteam`.",mention_author=False);return
    match=await lookup_membership(handle)
    if match.status=='not_found':
        await ctx.reply("HaulMP username not found on the current A&T roster. Check the exact username or join A&T in HaulMP, then try again. You remain on this step; `!skip` is available.",mention_author=False);return
    if match.status!='found':
        await ctx.reply("HaulMP roster check is unavailable right now. No selection has been recorded. Retry later or use `!skip`.",mention_author=False);return
    if not await provider_cards.request_haulmp(db_pool,ctx.author.id,ctx.channel.id,match):
        await ctx.reply("Could not record the roster match. Check your own registration room and verified Steam identity, then retry.",mention_author=False);return
    await ctx.reply(provider_cards.haulmp_membership_confirmation(),mention_author=False)
    await refresh_unified_registration(ctx.author.id)


@bot.hybrid_command(name="onboardingpreview",description="Owner-only read-only onboarding walkthrough")
async def onboarding_preview(ctx,step:int=1):
    if ctx.guild is None or ctx.guild.id!=GUILD_ID or ctx.author.id!=ctx.guild.owner_id or ctx.interaction is None:return
    if step not in range(1,7):
        await ctx.reply("Choose step 1–6.",ephemeral=True);return
    view={'onboarding_sequence':True,'steam_status':'Verified' if step>1 else 'Not Linked',
          'accounts':{'trucksbook':{'status':'Linked' if step>2 else 'Not Linked'},'trucky':{'status':'Linked' if step>3 else 'Not Linked'}},
          'haulmp_requested':step>4,'skipped_sources':(),'verified_sources':('trucksbook',) if step>2 else (),
          'assigned_driver_number':1 if step>5 else None}
    embed=onboarding_flow.instruction(view);embed.title='PREVIEW ONLY • '+embed.title
    path=Path(__file__).resolve().parent/'assets/onboarding'/f"{('steam','trucksbook','trucky','haulmp','getnumber','finishlinking')[step-1]}.png"
    if path.is_file():
        embed.set_image(url='attachment://'+path.name)
        await ctx.reply(embed=embed,file=discord.File(path,filename=path.name),ephemeral=True,mention_author=False)
    else:await ctx.reply(embed=embed,ephemeral=True,mention_author=False)


@bot.command(name="providers")
async def choose_providers_command(ctx,*,platforms:str=None):
    current=await onboarding_selection_state(ctx)
    if current is None:return
    if platforms is not None:
        values=[p.strip().casefold() for p in platforms.replace(',',' ').split()]
        if values==['reset']:values=list(onboarding_sequence.ORDER)
        if values==['none']:values=[]
        if any(p not in onboarding_sequence.ORDER for p in values) or len(values)!=len(set(values)):
            await ctx.reply("Use `!providers` to show your current step or `!providers reset` to revisit skipped platforms. Existing links are not removed.",mention_author=False);return
        await choose_onboarding_sources(ctx,values);return
    # No multi-select is required. Repost only the current step.
    controls=onboarding_controls.view_for(ctx.author.id,ctx.channel.id,current)
    kwargs={'view':controls} if controls is not None else {}
    await ctx.reply(embed=onboarding_flow.instruction(current),mention_author=False,**kwargs)


@bot.command(name="skipnumber")
async def skip_existing_driver_number(ctx):
    """Authorised recruitment staff approve step 5 for the driver in this VERIFY room."""
    import unified_registration_workflow_v2 as registration
    import accepted_application_onboarding
    from driver_number_integration import assigned_number
    if (not registration.enabled() or not onboarding_sequence.selection_enabled()
            or ctx.guild is None or ctx.guild.id != GUILD_ID
            or ctx.author.bot or db_pool is None):
        return
    # A stored VERIFY room, not a user-supplied mention/ID or channel name.
    verification = await get_verification_by_channel(ctx.channel.id)
    if (not verification or verification.get("status") not in ("pending","confirmed","completed")
            or ctx.channel.permissions_for(ctx.guild.default_role).view_channel):
        await ctx.reply("Use !skipnumber in an active private A&T VERIFY channel.",mention_author=False)
        return
    try:
        actor=await ctx.guild.fetch_member(ctx.author.id)
        if not tachograph.STAFF_NUMBER_REUSE_TITLES.intersection(tachograph.company_titles(actor,GUILD_ID)) or welcome_access_system.is_restricted(actor):
            await ctx.reply("!skipnumber is for the A&T Owner, General Manager, Recruitment Manager and Recruitment Team.",mention_author=False)
            return
        target=await ctx.guild.fetch_member(int(verification["discord_user_id"]))
    except (discord.HTTPException, discord.NotFound):
        await ctx.reply("Could not confirm the current staff/driver identity. Please try again.",mention_author=False)
        return
    if target.bot or not ctx.channel.permissions_for(target).view_channel:
        await ctx.reply("The applicant's private VERIFY channel could not be confirmed.",mention_author=False);return
    if not await accepted_application_onboarding.accepted_member_or_bridge(target):
        await ctx.reply("This driver's current A&T acceptance must be confirmed first.",mention_author=False);return
    number=assigned_number(target.id)
    if not onboarding_sequence.assigned_number(number):
        await ctx.reply("This driver has no authoritatively assigned number. !skipnumber has made no changes.",mention_author=False);return
    view=await registration.state(db_pool,target.id)
    session=view.get('session')
    if (not session or session['verification_channel_id']!=ctx.channel.id
            or session['status']=='cancelled' or view.get('assigned_driver_number')!=number):
        await ctx.reply("The driver's room or number could not be confirmed. No changes made.",mention_author=False);return
    if not onboarding_sequence.staff_step5_eligible(view):
        await ctx.reply("Step 5 cannot be approved yet. The driver must verify Steam and link or skip every selected platform, with at least one connected tracking account.",mention_author=False);return
    # Approval is persisted under the same registration lock as provider
    # choices, bound to exact current number and links. No role or mileage write.
    if not await onboarding_sequence.approve_staff_step5(db_pool,target.id,ctx.channel.id,actor.id):
        await ctx.reply("The driver's current number or account choices changed or could not be confirmed. No approval recorded.",mention_author=False);return
    await ctx.reply(f"✅ Step 5 approved for driver {number:03d}. Driver number already assigned. The driver can now use !finishlinking. Account ownership and mileage checks are unchanged.",mention_author=False)
    await refresh_unified_registration(target.id)


@bot.command(name="skip")
async def skip_optional_provider(ctx):
    """Skip the current optional provider for the room's applicant only."""
    import unified_registration_workflow_v2 as registration
    if not registration.enabled() or not onboarding_sequence.enabled() or ctx.guild is None or ctx.guild.id!=GUILD_ID or ctx.author.bot or db_pool is None:return
    verification=await get_verification_by_channel(ctx.channel.id)
    if (not verification or verification.get("status") not in ("pending","confirmed","completed")
            or ctx.channel.permissions_for(ctx.guild.default_role).view_channel):
        await ctx.reply("Use !skip in an active private A&T recruitment or VERIFY room.",mention_author=False);return
    target_id=int(verification["discord_user_id"])
    staff_actor=None
    if target_id==ctx.author.id:
        if not await accepted_application_onboarding.permitted(ctx):
            await ctx.reply(accepted_application_onboarding.guidance(),mention_author=False);return
    else:
        # Use the same named current staff roles as !skipnumber; never
        # accept a user-supplied target or operate on the staff account.
        if not onboarding_sequence.selection_enabled() or getattr(ctx.channel,"category_id",None)!=VERIFICATION_CATEGORY_ID:
            await ctx.reply("Staff !skip is only available in an active A&T private verification room.",mention_author=False);return
        try:
            actor=await ctx.guild.fetch_member(ctx.author.id)
            if (actor.bot or welcome_access_system.is_restricted(actor) or
                    not tachograph.STAFF_NUMBER_REUSE_TITLES.intersection(tachograph.company_titles(actor,GUILD_ID))):
                await ctx.reply("Only the A&T Owner, General Manager, Recruitment Manager and Recruitment Team may skip optional platforms for another driver.",mention_author=False);return
            target=await ctx.guild.fetch_member(target_id)
        except (discord.HTTPException, discord.NotFound):
            await ctx.reply("Could not confirm the current staff or applicant identity. No changes made.",mention_author=False);return
        if (target.bot or welcome_access_system.is_restricted(target)
                or not ctx.channel.permissions_for(target).view_channel):
            await ctx.reply("The applicant's private room could not be confirmed. No changes made.",mention_author=False);return
        if not await accepted_application_onboarding.accepted_member_or_bridge(target):
            await ctx.reply("The applicant's website acceptance must be confirmed first. No changes made.",mention_author=False);return
        staff_actor=actor.id
    if not await recruitment_ticket_bridge.safe_room(db_pool,ctx.channel,target_id,GUILD_ID,VERIFICATION_CATEGORY_ID,VERIFICATION_STAFF_ROLE_IDS):
        await ctx.reply("This room's private access could not be confirmed. No changes made.",mention_author=False);return
    view=await registration.state(db_pool,target_id)
    session=view.get("session")
    if not session or session["verification_channel_id"]!=ctx.channel.id or session["status"]=="cancelled":
        await ctx.reply("The applicant's active registration in this room could not be confirmed. No changes made.",mention_author=False);return
    step=onboarding_sequence.stage(view)
    if step==1:
        await ctx.reply("Steam verification is required and cannot be skipped, including by staff. The applicant must use !linksteam with their own Steam account.",mention_author=False);return
    if step not in (2,3,4):
        await ctx.reply("Only optional tracking platforms (TrucksBook, Trucky or HaulMP) can be skipped. At least one tracker, a driver number and final linking are required.",mention_author=False);return
    provider=onboarding_sequence.ORDER[step-2]
    kwargs={"staff_actor":staff_actor} if staff_actor is not None else {}
    if not await onboarding_sequence.skip(db_pool,target_id,ctx.channel.id,view,**kwargs):
        await ctx.reply("This optional step has changed or cannot be skipped. Follow the latest numbered step. No changes made.",mention_author=False);return
    if staff_actor is not None:
        label=onboarding_controls.LABELS[provider]
        await ctx.reply(f"✅ {label} skipped for the applicant by authorised A&T staff. Existing linked accounts, roles and mileage are unchanged. At least one tracking account must still be connected.",mention_author=False)
        print(f"ONBOARDING STAFF OPTIONAL SKIP: provider={provider}",flush=True)
    await refresh_unified_registration(target_id)


@bot.command(name="reviewhaulmp")
async def review_haulmp_registration(ctx,member:discord.Member=None,haulmp_id:str=None,observed_steam_id64:str=None,evidence_sha256:str=None,observed_handle:str=None):
    import unified_registration_workflow_v2 as registration
    if ctx.guild is None or ctx.guild.id!=GUILD_ID or ctx.author.bot or db_pool is None:return
    if not registration.enabled() or not haulmp_link_review.enabled():
        await ctx.reply("HaulMP staff review is not enabled.",mention_author=False);return
    if not is_private_verification_admin_channel(ctx):return
    actor=await ctx.guild.fetch_member(ctx.author.id)
    if not haulmp_link_review.reviewer_allowed(actor) or member is None or member.id==actor.id:return
    member=await ctx.guild.fetch_member(member.id)
    if not await accepted_application_onboarding.accepted_member_or_bridge(member):
        await ctx.reply("Applicant acceptance is not confirmed.",mention_author=False);return
    if any(v is None for v in (haulmp_id,observed_steam_id64,evidence_sha256)):
        await ctx.reply("Use !reviewhaulmp @driver EXACT_HAULMP_ID MATCHING_STEAM_ID EVIDENCE_SHA256 [OBSERVED_FORUM_HANDLE] only after independent signed-in identity review. A forum profile alone is not proof.",mention_author=False);return
    from haulmp_public_roster import fetch_public_company_snapshot
    company_id=os.environ['AT_HAULMP_COMPANY_ID']
    try:
        snapshot,observed_at=await fetch_public_company_snapshot(expected_company_id=company_id)
        async with db_pool.acquire() as conn:
            channel=await conn.fetchval("SELECT verification_channel_id FROM unified_registration_sessions WHERE discord_user_id=$1",member.id)
            reviewed=await haulmp_link_review.record_staff_review(conn,user=member.id,channel=channel,haulmp_id=haulmp_id,reviewer=actor.id,
                 independently_authorised_reviewer=True,evidence_sha256=evidence_sha256,observed_steam_id64=observed_steam_id64,
                 snapshot=snapshot,roster_observed_at=observed_at,company_id=company_id,observed_handle=observed_handle)
        if reviewed:
            await refresh_unified_registration(member.id)
            await ctx.reply("Review recorded. Applicant must reserve a number and finish linking in their own private room. No roles or mileage changed.",mention_author=False)
        else:await ctx.reply("Review not recorded. Check independent proof and current session.",mention_author=False)
    except Exception as error:
        print(f"HAULMP REVIEW RETRY: {type(error).__name__}",flush=True)
        await ctx.reply("Review unavailable. No roles or mileage changed.",mention_author=False)


@bot.command(name="registertrucky", aliases=["trucky"])
async def register_trucky_in_channel(ctx, account_id: str = None):
    """V2 beta: record an unverified Trucky claim inside the existing private channel."""
    import unified_registration_workflow_v2 as registration
    if registration.enabled():
        await link_registration_provider(ctx, "trucky", account_id)
        return
    if ctx.guild is None or ctx.guild.id != GUILD_ID or ctx.author.bot:
        return
    if db_pool is None:
        await ctx.reply("Registration database is unavailable.", mention_author=False)
        return
    verification = await get_verification_by_channel(ctx.channel.id)
    if verification is None or int(verification["discord_user_id"]) != ctx.author.id:
        await ctx.reply("Use this command in your own private /register channel.", mention_author=False)
        return
    if not account_id or not account_id.isdigit():
        await ctx.reply("Please use `!registertrucky 209123` with your numeric Trucky ID.", mention_author=False)
        return
    async with db_pool.acquire() as conn:
        steam_verified = await conn.fetchval(
            """SELECT EXISTS(SELECT 1 FROM unified_steam_links
               WHERE discord_user_id=$1 AND verified_at IS NOT NULL)""",
            ctx.author.id,
        )
    if not steam_verified:
        await ctx.reply("Verify your Steam account first with `!linksteam`.", mention_author=False)
        return
    try:
        canonical_name = await trucky_membership_adapter.verify_member(account_id)
        if canonical_name is None:
            await ctx.reply("This account is not on the active A&T Trucky roster.", mention_author=False)
            return
        await unified_driver_profiles.submit_provider_claim(
            db_pool, ctx.author.id, "trucky", account_id, canonical_name
        )
    except (ValueError, trucky_membership_adapter.MembershipUnavailable) as error:
        await ctx.reply(f"Trucky verification unavailable: {error}. No claim approved.", mention_author=False)
        return
    except Exception as error:
        print(f"V2 TRUCKY CLAIM ERROR: {type(error).__name__}: {error}")
        await ctx.reply("Could not record your Trucky claim. Please contact management.", mention_author=False)
        return
    await ctx.reply(
        f"Trucky account **{canonical_name}** (ID `{account_id}`) recorded as pending. "
        "Complete a Trucky job whenever you're ready; there is no deadline. A&T will link it only after a "
        "signed Trucky event carries the same Steam ID you verified with Steam OpenID "
        "and the authenticated Trucky roster still confirms A&T membership. "
        "No mileage has been imported.",
        mention_author=False,
    )


@bot.command(name="approveprovider")
async def approve_unified_provider(
    ctx, provider: str = None, observed_steam_id64: str = None,
    observed_trucksbook_id: str = None, evidence_sha256: str = None,
    membership_confirmation: str = None, driver: discord.Member = None,
):
    """Management-only V2 beta approval within the applicant's private channel."""
    if ctx.guild is None or ctx.guild.id != GUILD_ID:
        return
    if not member_is_verification_staff(ctx.author):
        await ctx.reply("Only authorised A&T Management can approve accounts.", mention_author=False)
        return
    if provider not in ("trucksbook", "trucky"):
        await ctx.reply(
            "Use `!approveprovider trucky`, or `!approveprovider trucksbook "
            "<observed SteamID64> <observed TrucksBook ID> <evidence SHA-256> witnessed-profile-steam-member` "
            "Independent TrucksBook profile review requires genuine witnessed evidence.", mention_author=False,
        )
        return
    if db_pool is None:
        await ctx.reply("Registration database unavailable.", mention_author=False)
        return
    verification = await get_verification_by_channel(ctx.channel.id)
    if driver is not None:
        if (not ctx.author.guild_permissions.administrator
                or ctx.channel.id != VERIFICATION_LOG_CHANNEL_ID
                or ctx.channel.permissions_for(ctx.guild.default_role).view_channel):
            await ctx.reply("Existing driver reviews require an administrator in the private verification log channel.", mention_author=False)
            return
        applicant_id = driver.id
    elif verification is not None and not ctx.channel.permissions_for(ctx.guild.default_role).view_channel:
        applicant_id = int(verification["discord_user_id"])
    else:
        await ctx.reply("Use the private applicant channel, or add the driver mention in the private verification log channel.", mention_author=False)
        return
    if applicant_id == ctx.author.id:
        await ctx.reply("You cannot approve your own account.", mention_author=False)
        return
    claim = await unified_driver_profiles.get_pending_claim(db_pool, applicant_id, provider)
    if claim is None or (claim["status"] != "pending" and not (provider == "trucksbook" and claim["status"] == "approved")):
        await ctx.reply("No reviewable V2 claim for that provider.", mention_author=False)
        return
    if provider == "trucksbook":
        from unified_registration_workflow_v2 import enabled as registration_enabled
        if (not registration_enabled()
                or membership_confirmation != "witnessed-profile-steam-member"):
            await ctx.reply(
                "TrucksBook review requires the approved registration release. "
                "independent staff may witness the applicant's signed-in account, matching "
                "read-only Steam mapping and active A&T membership, then use "
                "!approveprovider trucksbook <observed SteamID64> <observed TrucksBook ID> "
                "<evidence SHA-256> witnessed-profile-steam-member. "
                "The old confirm-member / Steam-login flow cannot approve ownership.",
                mention_author=False,
            )
            return
        if not observed_trucksbook_id or not re.fullmatch(r"[1-9][0-9]{0,18}", observed_trucksbook_id):
            await ctx.reply("Supply the observed numeric TrucksBook account ID.", mention_author=False)
            return
        profile = await fetch_trucksbook_profile(int(observed_trucksbook_id))
        if profile.get("success") is not True or profile.get("belongs_to_at") is not True:
            await ctx.reply("Current A&T TrucksBook membership could not be confirmed.", mention_author=False)
            return
        try:
            await unified_driver_profiles.review_trucksbook_authenticated_profile(
                db_pool, applicant_id, ctx.author.id, observed_steam_id64,
                observed_trucksbook_id, evidence_sha256, witnessed_profile_mapping=True,
            )
        except ValueError as error:
            await ctx.reply(str(error), mention_author=False)
            return
        except Exception as error:
            print(f"TRUCKSBOOK PROFILE REVIEW ERROR: {type(error).__name__}", flush=True)
            await ctx.reply("Review failed; no partial approval was saved.", mention_author=False)
            return
        await ctx.reply(
            "Independent staff profile review recorded. "
            "Eligible saved jobs will be rechecked by the existing automatic recovery worker. "
            "No mileage was manually awarded.",
            mention_author=False,
        )
        try:
            await refresh_unified_registration(applicant_id)
        except Exception as error:
            print(f"REGISTRATION STATUS REFRESH FAILED: {type(error).__name__}",flush=True)
        return
    try:
        current_name = await trucky_membership_adapter.verify_member(claim["provider_account_id"])
    except (ValueError, trucky_membership_adapter.MembershipUnavailable) as error:
        await ctx.reply(f"Cannot approve: Trucky membership check unavailable: {error}", mention_author=False)
        return
    if current_name is None:
        await ctx.reply("Cannot approve: account is not on the active A&T Trucky roster.", mention_author=False)
        return
    await ctx.reply(
        "The Trucky roster confirms membership only; it does not prove ownership. "
        "A fresh signed Trucky completed-job event must match the Steam identity "
        "already verified by this driver. Manual acknowledgement cannot approve it.",
        mention_author=False,
    )


async def sync_unified_driver_roles(guild, discord_user_id):
    """One existing A&T progression ladder for verified Trucky/TrucksBook drivers.

    Read legacy real miles without creating or resetting driver_progress rows.
    Trucky-only accounts begin at the existing New Driver tier until verified
    mileage is integrated into the shared mileage ledger. Legacy verified
    TrucksBook drivers remain eligible without requiring a second registration.
    """
    if db_pool is None:
        return {"status": "database_unavailable", "role_name": None}
    async with db_pool.acquire() as connection:
        verified = await account_unlink.has_valid_tracking_link(connection, discord_user_id)
        if verified:
            real_miles = await connection.fetchval("""
                SELECT real_miles FROM driver_progress WHERE discord_user_id=$1
            """, discord_user_id)
        else:
            real_miles = 0
        if verified and os.getenv('AT_V2_PROGRESSION_ENABLED') == 'YES':
            from unified_production_ledger_adapter_v2 import read_credited_progression_totals
            credited = await read_credited_progression_totals(connection, discord_user_id)
            if credited is None:
                return {'status':'baseline_unavailable','role_name':None}
            real_miles = credited['real_miles']
    miles = max(0, real_miles or 0)
    return await sync_member_progression_role(guild, discord_user_id, miles)


def is_authorised_staging_owner(discord_user_id):
    """Match the staging owner only when isolated staging and config are valid."""
    if os.getenv("AT_V2_ISOLATED_STAGING") != "YES":
        return False
    configured_owner = os.getenv("AT_V2_STAGING_OWNER_DISCORD_ID", "")
    # Discord snowflakes are decimal IDs; reject whitespace, signs and malformed
    # values rather than coercing them into an authorization match.
    if not configured_owner.isascii() or not configured_owner.isdecimal():
        return False
    if not 17 <= len(configured_owner) <= 20:
        return False
    return str(discord_user_id) == configured_owner


@bot.command(name="stagingidentityaudit")
async def staging_identity_audit(ctx, trucksbook_id: str = None, observed_steam_sha256: str = None):
    """Read only self-audit of Steam and Trucky link state in staging."""
    if os.getenv("AT_V2_ISOLATED_STAGING") != "YES":
        await ctx.reply(
            "This diagnostic is available only in isolated A&T staging.",
            mention_author=False,
        )
        return
    if ctx.guild is None or ctx.guild.id != GUILD_ID:
        await ctx.reply(
            "Use this diagnostic in the configured A&T staging server.",
            mention_author=False,
        )
        return
    if not is_authorised_staging_owner(ctx.author.id):
        await ctx.reply(
            "Only the configured staging owner can inspect link status.",
            mention_author=False,
        )
        return
    if db_pool is None:
        await ctx.reply("The isolated staging database is unavailable.", mention_author=False)
        return
    try:
        import unified_driver_profiles
        state = await unified_driver_profiles.get_trucky_identity_link_diagnostics(
            db_pool, ctx.author.id
        )
    except Exception as error:
        print(f"STAGING IDENTITY AUDIT ERROR: {type(error).__name__}", flush=True)
        await ctx.reply("The read-only identity audit failed.", mention_author=False)
        return
    if trucksbook_id is not None or observed_steam_sha256 is not None:
        try:
            comparison = await unified_driver_profiles.audit_trucksbook_observed_identity(
                db_pool, ctx.author.id, trucksbook_id, observed_steam_sha256
            )
        except ValueError:
            await ctx.reply(
                "Use !stagingidentityaudit <TrucksBook profile ID> <SHA-256 of observed SteamID64>. "
                "Supply both values. Never supply passwords or session credentials.",
                mention_author=False,
            )
            return
        except Exception as error:
            print(f"STAGING TRUCKSBOOK IDENTITY AUDIT ERROR: {type(error).__name__}", flush=True)
            await ctx.reply("The read-only TrucksBook comparison failed.", mention_author=False)
            return
        flags = "; ".join(
            f"{key}={'yes' if comparison[key] else 'no'}" for key in (
                "steam_verified", "observed_steam_match", "claim_matches",
                "existing_link_matches", "conflicting_owner",
            )
        )
        await ctx.reply(
            f"TrucksBook observed-identity comparison (read-only): {flags}. "
            "Ownership not approved. A supplied digest does not authenticate provider evidence; "
            "independent staff review of the signed-in provider mapping is still required. "
            "No registration, mileage, roles or achievements changed.", mention_author=False,
        )
        return
    claim_status = state["trucky_claim_status"] or "none"
    claim_link_match = state["claim_link_match"]
    match_label = "yes" if claim_link_match is True else "no" if claim_link_match is False else "not_applicable"
    await ctx.reply(
        "Staging identity audit (read-only): "
        f"Steam verified={'yes' if state['steam_verified'] else 'no'}; "
        f"Trucky claim={claim_status}; "
        f"Trucky link verified={'yes' if state['trucky_link_verified'] else 'no'}; "
        f"claim/link match={match_label}. No registration or mileage data changed. "
        "This status alone does not prove Trucky ownership; that still requires "
        "a signed Trucky event matching the verified Steam identity.",
        mention_author=False,
    )


@bot.command(name="stagingshadowaudit")
async def staging_shadow_audit(ctx, trucksbook_job_id: str = None):
    """Owner-only, read-only summary of isolated TrucksBook shadow receipts."""
    if os.getenv("AT_V2_ISOLATED_STAGING") != "YES":
        await ctx.reply(
            "This diagnostic is available only in isolated A&T staging.",
            mention_author=False,
        )
        return
    if ctx.guild is None or ctx.guild.id != GUILD_ID:
        await ctx.reply(
            "Use this diagnostic in the configured A&T staging server.",
            mention_author=False,
        )
        return
    if not is_authorised_staging_owner(ctx.author.id):
        await ctx.reply(
            "Only the configured staging owner can inspect shadow receipts.",
            mention_author=False,
        )
        return
    if db_pool is None:
        await ctx.reply("The isolated staging database is unavailable.", mention_author=False)
        return

    try:
        import unified_staging_shadow_receipts_v2 as shadow
        report = await shadow.audit_receipts(db_pool, trucksbook_job_id)
    except (ValueError, RuntimeError) as error:
        await ctx.reply(f"Shadow audit unavailable: {error}.", mention_author=False)
        return
    except Exception as error:
        print(f"STAGING SHADOW AUDIT ERROR: {type(error).__name__}", flush=True)
        await ctx.reply("The read-only shadow audit failed.", mention_author=False)
        return

    latest = report["latest_receipt_at"]
    latest_text = latest.isoformat() if latest is not None else "none"
    source_text = (
        f"{report['source_verified']}/{report['receipt_count']} configured-source verified"
        if report["receipt_count"] else "no receipts to verify"
    )
    safe = report["safety_violations"] == 0
    lines = [
        "Staging TrucksBook shadow audit (read-only):",
        f"Receipts: {report['receipt_count']}; unique jobs: {report['unique_jobs']}; "
        f"replays: {report['replay_count']}; latest: {latest_text}.",
        f"Source: {source_text}. Safety: "
        f"{'no writes recorded' if safe else 'unexpected write marker present'} "
        f"({report['safety_violations']} flagged).",
    ]
    if trucksbook_job_id is not None:
        job = report["job"]
        if job is None:
            lines.append(f"Job {trucksbook_job_id}: no receipt found.")
        else:
            job_latest = job["latest_receipt_at"]
            job_latest_text = job_latest.isoformat() if job_latest is not None else "none"
            lines.append(
                f"Job {trucksbook_job_id}: receipts={job['receipt_count']}; "
                f"replays={job['replay_count']}; latest={job_latest_text}; "
                f"source_verified={job['source_verified']}/{job['receipt_count']}; "
                f"safety={'clean' if job['safety_violations'] == 0 else 'flagged'}."
            )
    await ctx.reply(" ".join(lines), mention_author=False)


@bot.command(name="stagingrolesync")
async def staging_role_sync(ctx):
    """Safely sync the owner's existing progression role in isolated staging."""
    if os.getenv("AT_V2_ISOLATED_STAGING") != "YES":
        await ctx.reply(
            "This command is available only in isolated A&T staging.",
            mention_author=False,
        )
        return
    if ctx.guild is None or ctx.guild.id != GUILD_ID:
        await ctx.reply(
            "Use this command in the configured A&T staging server.",
            mention_author=False,
        )
        return
    if not is_authorised_staging_owner(ctx.author.id):
        await ctx.reply(
            "Only the configured staging owner can synchronise roles.",
            mention_author=False,
        )
        return

    try:
        result = await sync_unified_driver_roles(ctx.guild, ctx.author.id)
    except discord.Forbidden:
        await ctx.reply(
            "Discord denied the role update. Check the bot's Manage Roles "
            "permission and make sure its highest role is above the driver roles.",
            mention_author=False,
        )
        return
    except discord.HTTPException:
        await ctx.reply(
            "Discord could not complete the role update. No mileage or "
            "registration data was changed; try again later.",
            mention_author=False,
        )
        return
    except Exception as error:
        print(f"STAGING ROLE SYNC ERROR: {type(error).__name__}")
        await ctx.reply(
            "Role synchronisation failed. No mileage or registration data "
            "was changed.",
            mention_author=False,
        )
        return

    status = result.get("status")
    role_name = result.get("role_name")
    if status == "updated":
        message = f"✅ Staging role assigned/updated: **{role_name}**."
    elif status == "correct":
        message = f"✅ Roles are already correct: **{role_name}**. No changes needed."
    elif status == "role_missing":
        message = f"⚠️ The configured progression role **{role_name}** is missing from this server."
    elif status == "member_missing":
        message = "⚠️ Your Discord member record could not be found in this server."
    elif status == "unverified":
        message = "No verified driver profile was found; no roles were changed."
    elif status == "database_unavailable":
        message = "The staging database is unavailable; no roles were changed."
    else:
        message = "Role synchronisation returned an unexpected status; no mileage was changed."
    await ctx.reply(message, mention_author=False)


@bot.command(name="truckyjobsprobe")
async def staging_trucky_jobs_probe(ctx, page: int = 1):
    """Read authenticated Trucky schema in isolated staging without exposing job values."""
    if os.getenv("AT_V2_ISOLATED_STAGING") != "YES":
        await ctx.reply(
            "This diagnostic is available only in isolated A&T staging.",
            mention_author=False,
        )
        return
    if ctx.guild is None or ctx.guild.id != GUILD_ID:
        await ctx.reply(
            "Use this command in the configured A&T staging server.",
            mention_author=False,
        )
        return
    if not is_authorised_staging_owner(ctx.author.id):
        await ctx.reply(
            "Only the configured staging owner can run this diagnostic.",
            mention_author=False,
        )
        return

    import trucky_jobs_api_v2
    try:
        payload = await trucky_jobs_api_v2.fetch_trucky_jobs_page(page=page)
        shape = trucky_jobs_api_v2.inspect_jobs_response_shape(payload)
    except (ValueError, trucky_jobs_api_v2.TruckyJobLookupUnavailable) as error:
        await ctx.reply(
            f"Trucky schema lookup unavailable: {error}. No data was changed.",
            mention_author=False,
        )
        return
    except Exception as error:
        print(f"STAGING TRUCKY JOB PROBE ERROR: {type(error).__name__}")
        await ctx.reply(
            "Trucky schema lookup failed. No data was changed.",
            mention_author=False,
        )
        return

    rendered = json.dumps(shape, sort_keys=True)
    if len(rendered) > 1600:
        rendered = rendered[:1590] + "…"
    await ctx.reply(
        "Authenticated Trucky response shape (field names and data types only; "
        "job values and driver details are omitted):\n" + rendered,
        mention_author=False,
    )


@bot.command(name="stagingtruckyjobaudit")
async def staging_trucky_job_audit(ctx, job_id: str, page: int = 1):
    """Read-only exact-job lookup correlated to signed staging receipts."""
    if os.getenv("AT_V2_ISOLATED_STAGING") != "YES":
        await ctx.reply("This diagnostic is available only in isolated A&T staging.", mention_author=False)
        return
    if ctx.guild is None or ctx.guild.id != GUILD_ID:
        await ctx.reply("Use this diagnostic in the configured A&T staging server.", mention_author=False)
        return
    if not is_authorised_staging_owner(ctx.author.id):
        await ctx.reply("Only the configured staging owner can run this diagnostic.", mention_author=False)
        return
    if db_pool is None:
        await ctx.reply("The isolated staging database is unavailable; no data was changed.", mention_author=False)
        return
    if (not isinstance(job_id, str) or not job_id.isascii()
            or not job_id.isdecimal() or int(job_id) <= 0):
        await ctx.reply("Provide a valid numeric Trucky job ID. No data was changed.", mention_author=False)
        return

    import trucky_jobs_api_v2
    import unified_driver_profiles
    try:
        payload = await trucky_jobs_api_v2.fetch_trucky_jobs_page(page=page)
        lookup = trucky_jobs_api_v2.find_job_record(payload, job_id)
        receipts = await unified_driver_profiles.list_trucky_receipt_audit(db_pool, job_id)
    except (ValueError, trucky_jobs_api_v2.TruckyJobLookupUnavailable) as error:
        await ctx.reply(f"Read-only Trucky audit unavailable: {error}. No data was changed.", mention_author=False)
        return
    except Exception as error:
        print(f"STAGING TRUCKY JOB AUDIT ERROR: {type(error).__name__}", flush=True)
        await ctx.reply("Read-only Trucky audit failed. No data was changed.", mention_author=False)
        return

    report = {
        "requested_job_found": lookup["status"] == "found",
        "lookup_status": lookup["status"],
        "page_record_count": lookup["record_count"],
        "signed_hmac_receipt_rows_returned": len(receipts),
        "receipt_matches_requested_provider_job_id": bool(receipts),
        "signed_receipts": [
            {"event_type": row["event_type"],
             "received_at": row["received_at"].isoformat(),
             "review_status": row["review_status"]}
            for row in receipts[:3]
        ],
        "identity_verification": "not_attempted",
        "mileage_awarded": False,
        "registration_changed": False,
        "roles_changed": False,
    }
    record = lookup.get("record")
    if record is not None:
        job_report = trucky_jobs_api_v2.safe_job_record_report(record)
        identity_fields = trucky_jobs_api_v2.inspect_job_identity_fields(record)
        api_job_completed = record.get("status") == "completed"
        # Keep the Discord response deliberately compact so the evidence status
        # cannot be truncated behind a full schema dump.
        safe_delivery = job_report["safe_delivery_fields"]
        preferred_terms = (
            "status", "completed_at", "distance_unit", "driven_distance",
            "real_driven_distance", "mileage_type", "race", "real",
            "game_id", "game_mode", "origin_city_name", "destination_city_name",
        )
        report["provider_job_facts"] = {
            key: value for key, value in safe_delivery.items()
            if any(term in key.lower() for term in preferred_terms)
        }
        report["provider_identity_evidence"] = {
            "driver_account_id_unambiguous": identity_fields["safe_report"].get(
                "driver_account_id_unambiguous", False),
            "steam_identity_present_in_job_api": identity_fields["safe_report"].get(
                "valid_steam_identity_present", False),
        }
        report["authenticated_api_job_completed"] = api_job_completed
        if not receipts:
            report["identity_verification"] = "matching_signed_receipt_missing"
        elif not all(str(row["event_type"]) == "job_completed" for row in receipts):
            report["identity_verification"] = "signed_receipt_event_type_mismatch"
        elif identity_fields["account_id"] is None:
            report["identity_verification"] = "api_driver_account_id_missing_or_ambiguous"
        else:
            report["signed_event_job_id_matches_api_job"] = True
            try:
                import trucky_membership_adapter
                member = await trucky_membership_adapter.verify_member(identity_fields["account_id"])
                if member is None:
                    report["identity_verification"] = "not_active_company_member"
                else:
                    identity = await unified_driver_profiles.verify_trucky_account_against_verified_links(
                        db_pool, identity_fields["account_id"])
                    report["identity_verification"] = identity["status"]
                    if identity["status"] == "verified_trucky_account_link_matches_steam":
                        try:
                            review = await unified_driver_profiles.mark_staging_trucky_receipts_verified_after_api_audit(
                                db_pool, job_id,
                                hmac_receipt_verified=bool(receipts) and all(
                                    str(row["event_type"]) == "job_completed" for row in receipts),
                                authenticated_api_job_verified=(
                                    lookup["status"] == "found" and api_job_completed
                                ),
                                driver_identity_verified=True,
                                active_member=True,
                            )
                            report["receipt_review_transition"] = review["status"]
                            if review["status"] in ("verified", "already_verified"):
                                for receipt in report["signed_receipts"]:
                                    receipt["review_status"] = "verified"
                        except Exception as review_error:
                            report["receipt_review_transition"] = (
                                "unavailable_" + type(review_error).__name__
                            )
            except Exception as error:
                report["identity_verification"] = (
                    "membership_unavailable" if type(error).__name__ == "MembershipUnavailable"
                    else "verification_unavailable"
                )
    rendered = json.dumps(report, sort_keys=True, default=str)
    await ctx.reply(
        "Read-only authenticated Trucky job audit (IDs and personal fields redacted):\n"
        + rendered,
        mention_author=False,
    )


@bot.command(name="stagingjobreview")
async def staging_job_review(
    ctx, action: str, trucky_job_id: str, trucksbook_job_id: str,
    decision: str = None, evidence_kind: str = None, evidence_sha256: str = None,
):
    """Owner-only staging review ledger; it never awards or changes mileage."""
    if os.getenv("AT_V2_ISOLATED_STAGING") != "YES":
        await ctx.reply("Manual job review is available only in isolated A&T staging.", mention_author=False)
        return
    if ctx.guild is None or ctx.guild.id != GUILD_ID:
        await ctx.reply("Use this command in the configured A&T staging server.", mention_author=False)
        return
    if not is_authorised_staging_owner(ctx.author.id):
        await ctx.reply("Only the configured staging owner can record job review.", mention_author=False)
        return
    if db_pool is None:
        await ctx.reply("The isolated staging database is unavailable; no review was recorded.", mention_author=False)
        return

    import unified_manual_job_reconciliation_v2 as job_review
    try:
        if action == "open" and decision is None and evidence_kind is None and evidence_sha256 is None:
            result = await job_review.open_potential_duplicate(
                db_pool, trucky_job_id, trucksbook_job_id, ctx.author.id
            )
        elif action == "resolve" and decision and evidence_kind and evidence_sha256:
            result = await job_review.resolve_review_case(
                db_pool, trucky_job_id, trucksbook_job_id, decision,
                ctx.author.id, evidence_kind, evidence_sha256,
            )
        else:
            await ctx.reply(
                "Use `!stagingjobreview open <trucky_job_id> <trucksbook_job_id>` or "
                "`!stagingjobreview resolve <trucky_job_id> <trucksbook_job_id> "
                "<verified_independent|confirmed_duplicate> "
                "<provider_shared_identifier|provider_job_records|independent_telemetry> <evidence_sha256>`. "
                "This records review only; it never awards mileage.",
                mention_author=False,
            )
            return
    except (ValueError, RuntimeError) as error:
        await ctx.reply(f"Job review was not recorded: {error}.", mention_author=False)
        return
    except Exception as error:
        print(f"STAGING JOB REVIEW ERROR: {type(error).__name__}", flush=True)
        await ctx.reply("Job review failed safely; no mileage was changed.", mention_author=False)
        return

    await ctx.reply(
        f"Review case {result['case_id']}: {result['status']}. "
        "This action did not award mileage or change registrations, roles, achievements, or Company Mods access.",
        mention_author=False,
    )


@bot.command(name="confirmprovider")
async def confirm_unified_provider(ctx, provider: str = None, ownership_evidence: str = None):
    """Final staff confirmation after independent ownership evidence review."""
    if ctx.guild is None or ctx.guild.id != GUILD_ID or not member_is_verification_staff(ctx.author):
        return
    if provider != "trucky" or db_pool is None:
        await ctx.reply("Only Trucky ownership review is supported here.", mention_author=False)
        return
    await ctx.reply(
        "Manual ownership confirmation is disabled. Trucky links are verified "
        "automatically only from a fresh signed job event that matches the driver's "
        "Steam OpenID identity and active company membership.",
        mention_author=False,
    )




def is_private_verification_admin_channel(ctx):
    """Require a configured private management channel, not an applicant channel."""
    raw = os.getenv("AT_V2_VERIFICATIONS_ADMIN_CHANNEL_IDS", "")
    parts = raw.split(",")
    if not parts or any(not p.strip().isascii() or not p.strip().isdecimal()
                        or not 17 <= len(p.strip()) <= 20 for p in parts):
        return False
    if ctx.channel.id not in {int(p.strip()) for p in parts}:
        return False
    if getattr(ctx.channel, "parent", None) is not None:
        # Thread access can differ from its parent; require a normal admin channel.
        return False
    if ctx.channel.permissions_for(ctx.guild.default_role).view_channel:
        return False
    for target, overwrite in ctx.channel.overwrites.items():
        if overwrite.view_channel is not True:
            continue
        if target.id == getattr(ctx.guild.me, "id", None):
            continue
        if getattr(target, "roles", None) is not None:
            if not (member_is_verification_staff(target)
                    or target.guild_permissions.administrator):
                return False
        elif not (target.id in VERIFICATION_STAFF_ROLE_IDS
                  or target.permissions.administrator):
            return False
    return True


@bot.command(name="verifications")
async def verification_status_overview(ctx, page: int = 1):
    """Management-only read-only registration overview; never grants access."""
    import unified_registration_workflow_v2 as registration
    if ctx.guild is None or ctx.guild.id != GUILD_ID or ctx.author.bot:
        return
    if not member_is_verification_staff(ctx.author):
        await ctx.reply("Only authorised A&T Management can view verification status.", mention_author=False)
        return
    if not registration.enabled() or os.getenv('AT_V2_ISOLATED_STAGING') != 'YES':
        await ctx.reply("This overview is available only in isolated staging.", mention_author=False)
        return
    if not is_private_verification_admin_channel(ctx):
        await ctx.reply(
            "Use a private management channel configured in AT_V2_VERIFICATIONS_ADMIN_CHANNEL_IDS. "
            "No member records were read.", mention_author=False)
        return
    if db_pool is None:
        await ctx.reply("The registration database is unavailable.", mention_author=False)
        return
    try:
        report = await registration.list_registration_statuses(db_pool, page)
    except ValueError as error:
        await ctx.reply(str(error), mention_author=False)
        return
    except Exception as error:
        print(f"VERIFICATIONS OVERVIEW FAILED: {type(error).__name__}", flush=True)
        await ctx.reply("Verification status is temporarily unavailable.", mention_author=False)
        return
    embed = discord.Embed(
        title="A&T — Member Verification Status",
        description=f"Page {report['page']}/{report['pages']} • {report['total']} registration records",
        colour=discord.Colour.blue(),
    )
    for row in report["members"]:
        member = ctx.guild.get_member(row["discord_user_id"])
        name = discord.utils.escape_markdown(member.display_name)[:80] if member else "Registered member"
        embed.add_field(
            name=name,
            value=(f"<@{row['discord_user_id']}>\n"
                   f"Steam: **{row['steam']}**\n"
                   f"TrucksBook: **{row['trucksbook']}** • Trucky: **{row['trucky']}**\n"
                   f"Registration: **{row['registration']}**"),
            inline=False,
        )
    if not report["members"]:
        embed.description += "\nNo registration records yet."
    embed.set_footer(text="Linked is not verified ownership. Read-only; no mileage, roles or registrations changed.")
    await ctx.reply(embed=embed, mention_author=False, allowed_mentions=discord.AllowedMentions.none())


async def registration_summary_for(member, *, staff=False):
    """Read only the member's current registration, not telemetry or credentials."""
    import unified_registration_workflow_v2 as registration
    from driver_number_roles import DRIVER_ROLE_ID
    view=await registration.state(db_pool,member.id)
    handle=None
    if not staff and view.get('haulmp_requested'):
        async with db_pool.acquire() as conn:
            claim=await provider_cards.haulmp_public_claim(conn,member.id)
        if claim is not None:handle=claim[1]
    active=(member.id==member.guild.owner_id or DRIVER_ROLE_ID in {r.id for r in member.roles})
    return onboarding_flow.registration_summary_panel(
        view,member_name=member.display_name if staff else None,
        active_driver=active,staff=staff,haulmp_handle=handle)


async def private_registration_response(ctx, *, message=None, embed=None):
    """Self lookup may also be delivered in DM; never post private data publicly."""
    kwargs={"allowed_mentions":discord.AllowedMentions.none()}
    if embed is not None:kwargs["embed"]=embed
    if message is not None:kwargs["content"]=message
    if ctx.interaction is not None:
        await ctx.reply(ephemeral=True,mention_author=False,**kwargs)
        return
    try:
        await ctx.author.send(**kwargs)
    except discord.HTTPException:
        await ctx.reply("Please enable DMs or use the /myregistration slash command for a private response.",mention_author=False)
        return
    try:
        await ctx.message.add_reaction("📩")
    except discord.HTTPException:
        pass


@bot.hybrid_command(name="registration", description="Recruitment staff: privately check a member's linked platforms")
async def staff_registration(ctx, member: discord.Member):
    """Current owner, GM and recruitment staff only; no public or historical lookup."""
    import unified_registration_workflow_v2 as registration
    from driver_number_roles import DRIVER_ROLE_ID, JOINING_ROLE_ID
    if ctx.guild is None or ctx.guild.id!=GUILD_ID or ctx.author.bot:
        return
    if ctx.interaction is None:
        await ctx.reply("Use /registration for a private staff response.",mention_author=False)
        return
    async def respond(message=None,embed=None):
        await private_registration_response(ctx,message=message,embed=embed)
    def allowed(actor):
        return (actor.guild.id==GUILD_ID and not actor.bot
                and not welcome_access_system.is_restricted(actor)
                and bool(tachograph.STAFF_NUMBER_REUSE_TITLES.intersection(tachograph.company_titles(actor,GUILD_ID))))
    denied="Only the A&T Owner, General Manager, Recruitment Manager and Recruitment Team can check another member's registration."
    try:
        await ctx.interaction.response.defer(ephemeral=True,thinking=True)
        actor=await ctx.guild.fetch_member(ctx.author.id)
        if not allowed(actor):
            await respond(denied);return
        if getattr(getattr(member,"guild",None),"id",None)!=GUILD_ID:
            await respond("Select a current A&T member.");return
        target=await ctx.guild.fetch_member(member.id)
        if (target.bot or welcome_access_system.is_restricted(target)
                or not ({DRIVER_ROLE_ID,JOINING_ROLE_ID}&{r.id for r in target.roles}
                        or target.id==ctx.guild.owner_id)):
            await respond("Select a current A&T driver or recruitment applicant.");return
        if db_pool is None or not registration.enabled():
            await respond("Registration status is temporarily unavailable.");return
        embed=await registration_summary_for(target,staff=True)
        actor=await ctx.guild.fetch_member(ctx.author.id)
        target=await ctx.guild.fetch_member(member.id)
        if not allowed(actor):
            await respond(denied);return
        if (target.bot or welcome_access_system.is_restricted(target)
                or not ({DRIVER_ROLE_ID,JOINING_ROLE_ID}&{r.id for r in target.roles}
                        or target.id==ctx.guild.owner_id)):
            await respond("This member is no longer eligible for a staff registration lookup.");return
    except Exception as error:
        print(f"STAFF REGISTRATION LOOKUP FAILED: {type(error).__name__}",flush=True)
        await respond("Registration status is temporarily unavailable.");return
    await respond(embed=embed)


@bot.hybrid_command(name="myregistration", description="Privately view your A&T driver account registration status")
async def myregistration(ctx):
    if ctx.guild is None or ctx.guild.id != GUILD_ID or ctx.author.bot:
        return
    async def respond(message=None,embed=None):
        await private_registration_response(ctx,message=message,embed=embed)
    if db_pool is None:
        await respond("The driver database is temporarily unavailable. Please try again shortly.")
        return
    import unified_registration_workflow_v2 as registration
    if registration.enabled():
        try:
            if ctx.interaction is not None:
                await ctx.interaction.response.defer(ephemeral=True,thinking=True)
            embed=await registration_summary_for(ctx.author)
        except Exception as error:
            print(f"MYREGISTRATION: account lookup failed {type(error).__name__}",flush=True)
            await respond("Account status is temporarily unavailable. Please try again.");return
        await respond(embed=embed)
        return
    try:
        async with db_pool.acquire() as conn:
            tb = await conn.fetchrow("SELECT trucksbook_name FROM driver_links WHERE discord_user_id=$1", ctx.author.id)
            tr = await conn.fetchrow("""SELECT provider_account_id AS trucky_account_id,
                provider_display_name AS trucky_display_name FROM unified_provider_links
                WHERE discord_user_id=$1 AND provider='trucky' AND verified_at IS NOT NULL""", ctx.author.id)
            pending = await conn.fetchrow("""SELECT provider_account_id AS trucky_account_id, status
                FROM unified_provider_claims WHERE discord_user_id=$1 AND provider='trucky'""", ctx.author.id)
    except Exception:
        print("MYREGISTRATION: account lookup failed", flush=True)
        await respond("Account status is temporarily unavailable. Please contact A&T Management if this continues.")
        return
    if not tb:
        trucky = (f"Linked: {tr['trucky_display_name']} (ID {tr['trucky_account_id']})" if tr else
                  f"Request {pending['status']} (ID {pending['trucky_account_id']})" if pending else "Not linked")
        await respond(
            "🚛 **A&T Driver Registration**\n"
            "TrucksBook: Not linked\n"
            f"Trucky: {trucky}\n"
            "Use **/register** in <#1553652697184473210> to link verified accounts."
        )
        return
    trucky = (f"Linked: {tr['trucky_display_name']} (ID {tr['trucky_account_id']})" if tr else
              f"Request {pending['status']} (ID {pending['trucky_account_id']})" if pending else "Not linked (optional)")
    await respond(f"🚛 **Your A&T Driver Registration**\nTrucksBook: Linked — {tb['trucksbook_name']}\nTrucky: {trucky}\nYour existing mileage and progression remain unchanged.")


@bot.command(name="verify")
async def retired_driver_verify(ctx):
    """Legacy driver command: redirect; security verification is separate."""
    if ctx.guild is None or ctx.guild.id != GUILD_ID:
        return
    if ctx.channel.id == ONBOARDING_CHANNEL_ID:
        await ctx.reply(
            "Driver onboarding has moved to `/register`. "
            "Use the slash command to receive a private response. "
            "Security verification uses `!verify` in the Security Verification channel.",
            mention_author=False,
        )

@bot.command(
    name="trucksbook"
)
async def submit_trucksbook(
    ctx,
    trucksbook_user_id: str = None,
):
    import unified_registration_workflow_v2 as registration
    if registration.enabled():
        await link_registration_provider(ctx, "trucksbook", trucksbook_user_id)
        return

    if ctx.guild is None:
        return

    if ctx.guild.id != GUILD_ID:
        return

    # ------------------------------------------
    # FIND VERIFICATION
    # ------------------------------------------

    verification = (
        await get_verification_by_channel(
            ctx.channel.id
        )
    )

    if verification is None:
        await ctx.reply(
            (
                "This command can only be used "
                "inside your private A&T driver "
                "verification channel."
            ),
            mention_author=False,
        )
        return

    applicant_id = int(
        verification["discord_user_id"]
    )

    # ------------------------------------------
    # CHECK USER PERMISSION
    # ------------------------------------------

    if (
        ctx.author.id != applicant_id
        and not member_is_verification_staff(
            ctx.author
        )
    ):
        await ctx.reply(
            (
                "Only the applicant or authorised "
                "A&T Management can submit the "
                "TrucksBook ID for this application."
            ),
            mention_author=False,
        )
        return

    # ------------------------------------------
    # CHECK VERIFICATION STATUS
    # ------------------------------------------

    if verification["status"] != "pending":
        await ctx.reply(
            (
                "This verification is no longer "
                "waiting for a TrucksBook ID."
            ),
            mention_author=False,
        )
        return

    # ------------------------------------------
    # VALIDATE TRUCKSBOOK USER ID
    # ------------------------------------------

    if trucksbook_user_id is None:
        await ctx.reply(
            (
                "Please include your TrucksBook "
                "User ID.\n\n"
                "Example:\n"
                "`!trucksbook 123456`"
            ),
            mention_author=False,
        )
        return

    trucksbook_user_id = trucksbook_user_id.strip()

    if not trucksbook_user_id.isdigit():
        await ctx.reply(
            (
                "That does not look like a valid "
                "TrucksBook User ID.\n\n"
                "Please enter numbers only.\n"
                "Example: `!trucksbook 123456`"
            ),
            mention_author=False,
        )
        return

    numeric_id = int(trucksbook_user_id)

    if numeric_id <= 0:
        await ctx.reply(
            (
                "That does not look like a valid "
                "TrucksBook User ID."
            ),
            mention_author=False,
        )
        return

    # ------------------------------------------
    # CHECK TRUCKSBOOK PROFILE
    # ------------------------------------------

    checking_message = await ctx.reply(
        (
            "🔎 Checking TrucksBook profile "
            f"`{numeric_id}`...\n\n"
            "Please wait while A&T verifies "
            "the driver account."
        ),
        mention_author=False,
    )

    try:
        profile = await fetch_trucksbook_profile(
            numeric_id
        )

    except Exception as error:
        print(
            "TRUCKSBOOK PROFILE ERROR: "
            f"{error}"
        )

        await checking_message.edit(
            content=(
                "❌ An unexpected error occurred "
                "while checking TrucksBook.\n\n"
                "Please try again shortly."
            )
        )
        return

    # ------------------------------------------
    # PROFILE LOOKUP FAILED
    # ------------------------------------------

    if not profile.get("success"):
        reason = profile.get(
            "reason",
            "unknown_error",
        )

        if reason == "request_failed":
            message = (
                "❌ TrucksBook could not be reached "
                "at the moment.\n\n"
                "Please try again shortly."
            )

        elif reason == "http_error":
            status_code = profile.get(
                "status_code",
                "Unknown",
            )

            message = (
                "❌ TrucksBook returned an unexpected "
                "response.\n\n"
                f"HTTP Status: `{status_code}`\n\n"
                "Please try again shortly."
            )

        elif reason == "profile_not_found":
            message = (
                "❌ A TrucksBook profile could not "
                "be verified using that User ID.\n\n"
                "Please check the ID and try again."
            )

        else:
            message = (
                "❌ That TrucksBook profile could "
                "not be verified."
            )

        await checking_message.edit(
            content=message
        )

        await log_verification(
            ctx.guild,
            "❌ TrucksBook Profile Check Failed",
            (
                f"**Applicant:** <@{applicant_id}>\n"
                f"**Discord ID:** `{applicant_id}`\n"
                f"**Submitted TrucksBook ID:** "
                f"`{numeric_id}`\n"
                f"**Channel:** "
                f"{ctx.channel.mention}\n"
                f"**Reason:** `{reason}`"
            ),
        )
        return

    # ------------------------------------------
    # EXTRACT VERIFIED PROFILE
    # ------------------------------------------

    profile_name = profile.get(
        "trucksbook_name"
    )

    company_name = profile.get(
        "company_name"
    )

    company_position = profile.get(
        "company_position"
    )

    belongs_to_at = profile.get(
        "belongs_to_at",
        False,
    )

    # ------------------------------------------
    # REQUIRE A&T MEMBERSHIP
    # ------------------------------------------

    if not belongs_to_at:
        await checking_message.edit(
            content=(
                "❌ **A&T membership could not be "
                "verified.**\n\n"
                "The TrucksBook profile was found, "
                "but it is not currently listed with "
                "**A & T Transport LTD**.\n\n"
                "If you believe this is incorrect, "
                "please contact A&T Management."
            )
        )

        await log_verification(
            ctx.guild,
            "❌ A&T Membership Verification Failed",
            (
                f"**Applicant:** <@{applicant_id}>\n"
                f"**Discord ID:** `{applicant_id}`\n"
                f"**TrucksBook ID:** `{numeric_id}`\n"
                f"**Detected Driver:** "
                f"`{profile_name or 'Unknown'}`\n"
                f"**Detected Company:** "
                f"`{company_name or 'None'}`\n"
                f"**Channel:** "
                f"{ctx.channel.mention}"
            ),
        )
        return

    # ------------------------------------------
    # SAVE VERIFIED TRUCKSBOOK ID
    # ------------------------------------------

    try:
        result = await save_trucksbook_id(
            applicant_id,
            numeric_id,
        )

    except Exception as error:
        print(
            "TRUCKSBOOK ID DATABASE ERROR: "
            f"{error}"
        )

        await checking_message.edit(
            content=(
                "❌ There was a database error while "
                "saving the verified TrucksBook "
                "account.\n\n"
                "Please try again shortly."
            )
        )
        return

    # ------------------------------------------
    # DUPLICATE LINK PROTECTION
    # ------------------------------------------

    if result == "already_linked":
        await checking_message.edit(
            content=(
                "❌ That TrucksBook User ID is "
                "already linked to another A&T "
                "Discord account.\n\n"
                "Please contact A&T Management "
                "if you believe this is incorrect."
            )
        )

        await log_verification(
            ctx.guild,
            "⚠️ Duplicate TrucksBook ID Attempt",
            (
                f"**Applicant:** <@{applicant_id}>\n"
                f"**Discord ID:** `{applicant_id}`\n"
                f"**TrucksBook ID:** `{numeric_id}`\n"
                f"**Channel:** "
                f"{ctx.channel.mention}\n"
                "**Result:** Already linked"
            ),
        )
        return

    if result == "already_pending":
        await checking_message.edit(
            content=(
                "❌ That TrucksBook User ID is "
                "already being used in another "
                "active verification.\n\n"
                "Please contact A&T Management "
                "if you believe this is incorrect."
            )
        )

        await log_verification(
            ctx.guild,
            "⚠️ Duplicate Verification Attempt",
            (
                f"**Applicant:** <@{applicant_id}>\n"
                f"**Discord ID:** `{applicant_id}`\n"
                f"**TrucksBook ID:** `{numeric_id}`\n"
                f"**Channel:** "
                f"{ctx.channel.mention}\n"
                "**Result:** Already pending"
            ),
        )
        return

    if result is not True:
        await checking_message.edit(
            content=(
                "❌ The verified TrucksBook ID "
                "could not be saved.\n\n"
                "Please try again."
            )
        )
        return

    # ------------------------------------------
    # SAVE VERIFIED PROFILE NAME + STATUS
    # ------------------------------------------

    try:
        async with db_pool.acquire() as connection:
            update_result = await connection.execute(
                """
                UPDATE driver_verifications
                SET
                    trucksbook_name = $1,
                    status = 'confirmed',
                    confirmed_at = NOW()
                WHERE discord_user_id = $2
                  AND trucksbook_user_id = $3
                  AND status = 'pending';
                """,
                profile_name,
                applicant_id,
                numeric_id,
            )

    except Exception as error:
        print(
            "TRUCKSBOOK VERIFICATION DATABASE ERROR: "
            f"{error}"
        )

        await checking_message.edit(
            content=(
                "❌ The TrucksBook profile was "
                "verified, but its verification "
                "record could not be updated.\n\n"
                "Please contact A&T Management."
            )
        )
        return

    if update_result == "UPDATE 0":
        await checking_message.edit(
            content=(
                "❌ The verification record changed "
                "before the profile could be saved.\n\n"
                "Please contact A&T Management."
            )
        )
        return

    # V2 shadow claim: reuse the successfully checked TrucksBook account.
    # Existing TrucksBook approval remains authoritative during beta.
    try:
        await unified_driver_profiles.submit_provider_claim(
            db_pool, applicant_id, "trucksbook", str(numeric_id), profile_name
        )
    except Exception as error:
        print(f"V2 TRUCKSBOOK SHADOW CLAIM ERROR: {type(error).__name__}: {error}")
        # Do not invalidate the established legacy verification flow.

    # ------------------------------------------
    # REMOVE CHECKING MESSAGE
    # ------------------------------------------

    try:
        await checking_message.delete()
    except discord.HTTPException:
        pass

    # ------------------------------------------
    # SHOW DRIVER CONFIRMATION
    # ------------------------------------------

    applicant = ctx.guild.get_member(
        applicant_id
    )

    applicant_text = (
        applicant.mention
        if applicant
        else f"<@{applicant_id}>"
    )

    embed = discord.Embed(
        title="✅ TRUCKSBOOK PROFILE VERIFIED",
        description=(
            f"{applicant_text}\n\n"
            "Your TrucksBook profile has been "
            "successfully verified with "
            "**A & T Transport LTD**.\n\n"
            "Please check the information below "
            "before continuing."
        ),
        colour=discord.Colour.green(),
    )

    embed.add_field(
        name="TrucksBook User ID",
        value=f"`{numeric_id}`",
        inline=True,
    )

    embed.add_field(
        name="Driver",
        value=f"`{profile_name or 'Unknown'}`",
        inline=True,
    )

    embed.add_field(
        name="A&T Member",
        value="✅ Yes",
        inline=True,
    )

    embed.add_field(
        name="Company",
        value=f"`{company_name or 'Unknown'}`",
        inline=True,
    )

    embed.add_field(
        name="Company Position",
        value=f"`{company_position or 'Not listed'}`",
        inline=True,
    )

    embed.add_field(
        name="Verification",
        value="✅ Automatically verified",
        inline=True,
    )

    embed.add_field(
        name="Final Confirmation",
        value=(
            "If these details are correct, type:\n"
            "**`!confirm`**\n\n"
            "Your Discord account will **not** be "
            "permanently linked until you confirm."
        ),
        inline=False,
    )

    embed.add_field(
        name="🔗 Optional Trucky Hub Linking",
        value=(
            "Trucky is optional and does not affect your TrucksBook verification. "
            "To request linking later, use `!linktrucky ACCOUNT_ID Display Name` "
            "in the A&T server, or simply skip this step. "
            "A&T Trucky membership must be verified before approval."
        ),
        inline=False,
    )

    embed.set_footer(
        text=(
            "A&T Transport LTD • "
            "Driven Beyond Horizons"
        )
    )

    await ctx.send(
        embed=embed
    )

    # ------------------------------------------
    # PERMANENT MANAGEMENT LOG
    # ------------------------------------------

    await log_verification(
        ctx.guild,
        "✅ TrucksBook Profile Verified",
        (
            f"**Applicant:** {applicant_text}\n"
            f"**Discord ID:** `{applicant_id}`\n"
            f"**TrucksBook ID:** `{numeric_id}`\n"
            f"**Driver:** "
            f"`{profile_name or 'Unknown'}`\n"
            f"**Company:** "
            f"`{company_name or 'Unknown'}`\n"
            f"**Position:** "
            f"`{company_position or 'Not listed'}`\n"
            f"**Channel:** {ctx.channel.mention}\n"
            "**Status:** Awaiting driver confirmation"
        ),
    )

    print("--------------------------------")
    print("TRUCKSBOOK PROFILE VERIFIED")
    print(f"Discord User ID: {applicant_id}")
    print(f"TrucksBook User ID: {numeric_id}")
    print(f"Driver: {profile_name}")
    print(f"Company: {company_name}")
    print(f"Position: {company_position}")
    print("STATUS: Awaiting !confirm")
    print("--------------------------------")

@bot.command(
    name="finishlinking", aliases=["confirm"]
)
async def confirm_verification(
    ctx,
):
    import unified_registration_workflow_v2 as registration
    import accepted_application_onboarding
    import onboarding_sequence
    if registration.enabled():
        if ctx.guild is None or ctx.guild.id != GUILD_ID or ctx.author.bot or db_pool is None:
            return
        verification = await get_verification_by_channel(ctx.channel.id)
        if not verification or int(verification["discord_user_id"]) != ctx.author.id:
            await ctx.reply("Use !confirm in your own private registration channel.", mention_author=False)
            return
        if not await accepted_application_onboarding.permitted(ctx):
            await ctx.reply(accepted_application_onboarding.guidance(),mention_author=False);return
        invoked=getattr(ctx,'invoked_with','').casefold()
        if not onboarding_sequence.enabled() and invoked=='finishlinking':
            await ctx.reply("New linking workflow is not enabled. Use !confirm for existing onboarding.",mention_author=False);return
        if onboarding_sequence.enabled():
            if invoked!='finishlinking':
                await ctx.reply("Use !finishlinking after optional platform steps and $getnumber. !confirm does not bypass them.",mention_author=False);return
            view=await registration.state(db_pool,ctx.author.id)
            if not onboarding_sequence.can_confirm(view):
                await ctx.reply(embed=onboarding_flow.instruction(view),mention_author=False);return
        try:
            completed = await registration.complete_if_ready(db_pool, ctx.author.id, channel_id=ctx.channel.id)
            await refresh_unified_registration(ctx.author.id)
        except Exception as error:
            print(f"REGISTRATION CONFIRM FAILED: {type(error).__name__}", flush=True)
            await ctx.reply("Registration could not be confirmed. Your channel and account links are preserved; retry !confirm shortly.", mention_author=False)
            return
        if not completed:
            view = await registration.state(db_pool, ctx.author.id)
            await ctx.reply(registration.next_steps(view), mention_author=False)
            return
        await audit_registration_account(ctx, "registration", "confirmed")
        # Only this successful, explicit applicant confirmation can promote a
        # joining member. Automatic link completion and $getnumber cannot.
        try:
            handoff_ok = await driver_number_roles.complete_onboarding_handoff(
                ctx, db_pool, GUILD_ID, registration
            )
        except Exception as error:
            print(f"ONBOARDING ROLE HANDOFF ERROR: {type(error).__name__}", flush=True)
            handoff_ok = False
        if not handoff_ok:
            await ctx.reply(
                "Your registration has been saved, but the driver role could not be updated. "
                "Your private channel will stay open. Please contact management and retry !confirm.",
                mention_author=False,
            )
            return
        adopted_ticket=await recruitment_ticket_bridge.adopted(db_pool,ctx.channel.id,ctx.author.id)
        if not await recruitment_ticket_bridge.safe_room(db_pool,ctx.channel,ctx.author.id,GUILD_ID,VERIFICATION_CATEGORY_ID,VERIFICATION_STAFF_ROLE_IDS):
            print("RECRUITMENT TICKET: privacy check blocked completion notice",flush=True);return
        await onboarding_flow.send_completion_once(db_pool,ctx.channel,ctx.author.id,preserve_ticket=adopted_ticket)
        await asyncio.sleep(30)
        # Recheck after the grace period: cancellation/suspension or a different
        # registration channel must not cause deletion of the wrong channel.
        view = await registration.state(db_pool, ctx.author.id)
        if not view['ready'] or not view['session'] or view['session']['verification_channel_id'] != ctx.channel.id:
            return
        if not await recruitment_ticket_bridge.safe_room(db_pool,ctx.channel,ctx.author.id,GUILD_ID,VERIFICATION_CATEGORY_ID,VERIFICATION_STAFF_ROLE_IDS):
            print("RECRUITMENT TICKET: privacy check blocked completion receipt",flush=True);return
        import verification_transcript
        if not await verification_transcript.archive(db_pool,ctx.channel,ctx.author.id,VERIFICATION_LOG_CHANNEL_ID,VERIFICATION_STAFF_ROLE_IDS,"Completed",view):
            await ctx.reply("Registration is complete. The staff transcript could not be safely saved, so this private room will stay open. Contact Management and retry !finishlinking.",mention_author=False)
            return
        if adopted_ticket:
            await ctx.reply("Your full staff transcript has been saved. Recruitment can close this ticket using the normal Ticket Tool Close Ticket button.",mention_author=False)
            return
        try:
            await ctx.channel.delete(reason="A&T driver registration confirmed by applicant")
        except discord.NotFound:
            pass
        except discord.Forbidden:
            await ctx.reply("Registration is complete, but I need Manage Channels permission to close this channel. Please contact management.", mention_author=False)
        except discord.HTTPException:
            await ctx.reply("Registration is complete, but Discord could not close this channel. Retry !confirm or contact management.", mention_author=False)
        return

    if ctx.guild is None:
        return

    if ctx.guild.id != GUILD_ID:
        return

    if db_pool is None:
        await ctx.reply(
            (
                "❌ The A&T verification database is "
                "currently unavailable.\n\n"
                "Please try again shortly."
            ),
            mention_author=False,
        )
        return

    # ------------------------------------------
    # FIND VERIFICATION
    # ------------------------------------------

    verification = (
        await get_verification_by_channel(
            ctx.channel.id
        )
    )

    if verification is None:
        await ctx.reply(
            (
                "This command can only be used "
                "inside an active A&T driver "
                "verification channel."
            ),
            mention_author=False,
        )
        return

    applicant_id = int(
        verification["discord_user_id"]
    )

    # ------------------------------------------
    # APPLICANT MUST CONFIRM THEMSELVES
    # ------------------------------------------

    if ctx.author.id != applicant_id:
        await ctx.reply(
            (
                "Only the applicant can complete "
                "their own driver verification."
            ),
            mention_author=False,
        )
        return

    # ------------------------------------------
    # REQUIRE VERIFIED PROFILE
    # ------------------------------------------

    if verification["status"] != "confirmed":
        await ctx.reply(
            (
                "Your TrucksBook profile has not "
                "been verified yet.\n\n"
                "Please submit your TrucksBook "
                "User ID first using:\n"
                "`!trucksbook YOUR_ID`"
            ),
            mention_author=False,
        )
        return

    trucksbook_name = verification[
        "trucksbook_name"
    ]

    trucksbook_user_id = verification[
        "trucksbook_user_id"
    ]

    if (
        not trucksbook_name
        or trucksbook_user_id is None
    ):
        await ctx.reply(
            (
                "❌ Your verification record is "
                "missing TrucksBook information.\n\n"
                "Please contact A&T Management."
            ),
            mention_author=False,
        )
        return

    trucksbook_user_id = int(
        trucksbook_user_id
    )

    # ------------------------------------------
    # NORMALISE DRIVER NAME
    # ------------------------------------------
    #
    # TrucksBook profiles can display:
    # "A&T Mystical Custom"
    #
    # while the job-delivery webhook can use:
    # "Mystical Custom".
    #
    # Store the webhook-compatible name so
    # automatic mileage matching keeps working.
    # ------------------------------------------

    link_name = normalise_trucksbook_name(
        trucksbook_name
    )

    if not link_name:
        await ctx.reply(
            "❌ The verified TrucksBook driver name is invalid.",
            mention_author=False,
        )
        return

    # ------------------------------------------
    # CREATE PERMANENT DRIVER LINK
    # ------------------------------------------

    final_real_miles = 0

    try:
        async with db_pool.acquire() as connection:
            async with connection.transaction():

                # Lock and re-check the verification inside the same
                # transaction. This makes repeated/concurrent !confirm
                # attempts safe and prevents stale verification data
                # from being committed.
                locked_verification = await connection.fetchrow(
                    """
                    SELECT
                        status,
                        trucksbook_name,
                        trucksbook_user_id
                    FROM driver_verifications
                    WHERE discord_user_id = $1
                      AND verification_channel_id = $2
                    FOR UPDATE;
                    """,
                    applicant_id,
                    ctx.channel.id,
                )

                if (
                    locked_verification is None
                    or locked_verification["status"] != "confirmed"
                    or locked_verification["trucksbook_name"]
                        != trucksbook_name
                    or int(
                        locked_verification["trucksbook_user_id"]
                    ) != trucksbook_user_id
                ):
                    raise RuntimeError(
                        "Verification record changed before completion."
                    )

                # ----------------------------------
                # CHECK DISCORD ACCOUNT
                # ----------------------------------

                existing_discord = (
                    await connection.fetchrow(
                        """
                        SELECT
                            trucksbook_name,
                            trucksbook_user_id
                        FROM driver_links
                        WHERE discord_user_id = $1;
                        """,
                        applicant_id,
                    )
                )

                if existing_discord is not None:
                    await ctx.reply(
                        (
                            "❌ Your Discord account "
                            "is already linked to an "
                            "A&T TrucksBook profile.\n\n"
                            "Please contact A&T "
                            "Management if you believe "
                            "this is incorrect."
                        ),
                        mention_author=False,
                    )
                    return

                # ----------------------------------
                # CHECK TRUCKSBOOK USER ID
                # ----------------------------------

                existing_tb_id = (
                    await connection.fetchval(
                        """
                        SELECT discord_user_id
                        FROM driver_links
                        WHERE trucksbook_user_id = $1;
                        """,
                        trucksbook_user_id,
                    )
                )

                if existing_tb_id is not None:
                    await ctx.reply(
                        (
                            "❌ This TrucksBook account "
                            "is already linked to "
                            "another Discord account.\n\n"
                            "Please contact A&T "
                            "Management."
                        ),
                        mention_author=False,
                    )
                    return

                # ----------------------------------
                # CHECK DRIVER NAME
                # ----------------------------------

                existing_name = (
                    await connection.fetchval(
                        """
                        SELECT discord_user_id
                        FROM driver_links
                        WHERE LOWER(
                            REGEXP_REPLACE(
                                BTRIM(trucksbook_name),
                                '^a\\s*&\\s*t(\\s+|$)',
                                '',
                                'i'
                            )
                        ) = LOWER($1);
                        """,
                        link_name,
                    )
                )

                if existing_name is not None:
                    await ctx.reply(
                        (
                            "❌ This TrucksBook driver "
                            "is already linked to "
                            "another Discord account.\n\n"
                            "Please contact A&T "
                            "Management."
                        ),
                        mention_author=False,
                    )
                    return

                # ----------------------------------
                # INSERT PERMANENT LINK
                # ----------------------------------

                await connection.execute(
                    """
                    INSERT INTO driver_links (
                        trucksbook_name,
                        discord_user_id,
                        trucksbook_user_id,
                        linked_at
                    )
                    VALUES (
                        $1,
                        $2,
                        $3,
                        NOW()
                    );
                    """,
                    link_name,
                    applicant_id,
                    trucksbook_user_id,
                )

                # ----------------------------------
                # INITIALISE DRIVER PROGRESSION
                # ----------------------------------

                await connection.execute(
                    """
                    INSERT INTO driver_progress (
                        discord_user_id,
                        trucksbook_name,
                        real_miles,
                        updated_at
                    )
                    VALUES (
                        $1,
                        $2,
                        0,
                        NOW()
                    )
                    ON CONFLICT (discord_user_id)
                    DO NOTHING;
                    """,
                    applicant_id,
                    link_name,
                )

                # Preserve any legitimate pre-existing mileage record.
                # A normal first-time driver receives zero miles.
                final_real_miles = int(
                    await connection.fetchval(
                        """
                        SELECT real_miles
                        FROM driver_progress
                        WHERE discord_user_id = $1;
                        """,
                        applicant_id,
                    )
                    or 0
                )

                # ----------------------------------
                # V2: ATOMIC UNIFIED TRUCKSBOOK LINK
                # ----------------------------------
                # Same transaction as the authoritative legacy link.
                # If this fails, both registrations roll back.
                await connection.execute(
                    """
                    INSERT INTO unified_driver_profiles
                        (discord_user_id,status,activated_at)
                    VALUES ($1,'active',NOW())
                    ON CONFLICT(discord_user_id) DO UPDATE SET
                        status='active',
                        activated_at=COALESCE(
                            unified_driver_profiles.activated_at,NOW()
                        );
                    """,
                    applicant_id,
                )
                await connection.execute(
                    """
                    INSERT INTO unified_provider_links
                        (provider,provider_account_id,discord_user_id,
                         provider_display_name,verified_at,verified_by)
                    VALUES ('trucksbook',$1,$2,$3,NOW(),$4)
                    ON CONFLICT(provider,provider_account_id) DO NOTHING;
                    """,
                    str(trucksbook_user_id),
                    applicant_id,
                    link_name,
                    ctx.author.id,
                )
                v2_owner = await connection.fetchval(
                    """
                    SELECT discord_user_id FROM unified_provider_links
                    WHERE provider='trucksbook' AND provider_account_id=$1
                      AND verified_at IS NOT NULL;
                    """,
                    str(trucksbook_user_id),
                )
                if v2_owner != applicant_id:
                    raise RuntimeError(
                        "Unified TrucksBook account belongs to another driver."
                    )
                await connection.execute(
                    """
                    UPDATE unified_provider_claims
                    SET status='approved',membership_confirmed=TRUE,
                        ownership_confirmed=TRUE,reviewed_by=$2,
                        reviewed_at=NOW()
                    WHERE discord_user_id=$1 AND provider='trucksbook'
                      AND provider_account_id=$3 AND status='pending';
                    """,
                    applicant_id,
                    ctx.author.id,
                    str(trucksbook_user_id),
                )
                await connection.execute(
                    """
                    UPDATE unified_registration_sessions
                    SET status='approved',updated_at=NOW()
                    WHERE discord_user_id=$1;
                    """,
                    applicant_id,
                )

                # ----------------------------------
                # COMPLETE VERIFICATION
                # ----------------------------------

                update_result = (
                    await connection.execute(
                        """
                        UPDATE driver_verifications
                        SET
                            status = 'completed',
                            completed_at = NOW()
                        WHERE discord_user_id = $1
                          AND verification_channel_id = $2
                          AND status = 'confirmed';
                        """,
                        applicant_id,
                        ctx.channel.id,
                    )
                )

                if update_result == "UPDATE 0":
                    raise RuntimeError(
                        "Verification record changed "
                        "before completion."
                    )

    except asyncpg.UniqueViolationError:
        await ctx.reply(
            (
                "❌ This Discord or TrucksBook "
                "account has already been linked.\n\n"
                "Please contact A&T Management."
            ),
            mention_author=False,
        )
        return

    except Exception as error:
        print(
            "VERIFICATION CONFIRM ERROR: "
            f"{error}"
        )

        await ctx.reply(
            (
                "❌ Your verification could not be "
                "completed because of a database "
                "error.\n\n"
                "No duplicate link will be created. "
                "Please contact A&T Management."
            ),
            mention_author=False,
        )
        return

    # ------------------------------------------
    # ASSIGN NEW DRIVER PROGRESSION ROLE
    # ------------------------------------------

    role_result = None

    try:
        role_result = (
            await sync_unified_driver_roles(
                ctx.guild,
                applicant_id,
            )
        )

    except discord.Forbidden:
        print(
            "CONFIRM ROLE ERROR: "
            "Bot cannot manage applicant roles."
        )

    except discord.HTTPException as error:
        print(
            "CONFIRM ROLE ERROR: "
            f"{error}"
        )

    try:
        await sync_permanent_system_for_driver(
            ctx.guild,
            applicant_id,
            link_name,
            final_real_miles,
            announce=False,
        )
    except Exception as error:
        print(f"CONFIRM PERMANENT ROLE ERROR: {error}")

    # ------------------------------------------
    # SUCCESS MESSAGE
    # ------------------------------------------

    embed = discord.Embed(
        title="🎉 A&T DRIVER VERIFICATION COMPLETE",
        description=(
            f"{ctx.author.mention}\n\n"
            "Your Discord account has now been "
            "successfully linked to your verified "
            "A&T TrucksBook driver profile.\n\n"
            "Welcome to **A&T Transport LTD**."
        ),
        colour=discord.Colour.green(),
    )

    embed.add_field(
        name="TrucksBook Driver",
        value=f"`{trucksbook_name}`",
        inline=True,
    )

    embed.add_field(
        name="TrucksBook User ID",
        value=f"`{trucksbook_user_id}`",
        inline=True,
    )

    embed.add_field(
        name="Mileage",
        value=f"`{final_real_miles:,} Real miles`",
        inline=True,
    )

    embed.add_field(
        name="Progression",
        value="🚛 **A&T New Driver**",
        inline=True,
    )

    embed.add_field(
        name="Mileage Tracking",
        value=(
            "Your qualifying **Real** TrucksBook "
            "jobs can now be added automatically "
            "to your A&T progression."
        ),
        inline=False,
    )

    embed.set_footer(
        text=(
            "A&T Transport LTD • "
            "Driven Beyond Horizons"
        )
    )

    await ctx.send(
        embed=embed
    )

    # ------------------------------------------
    # PERMANENT MANAGEMENT LOG
    # ------------------------------------------

    role_status = "Unknown"

    if role_result:
        role_status = (
            role_result.get("role_name")
            or role_result.get("status")
            or "Unknown"
        )

    await log_verification(
        ctx.guild,
        "🎉 Driver Verification Completed",
        (
            f"**Driver:** {ctx.author.mention}\n"
            f"**Discord ID:** `{applicant_id}`\n"
            f"**TrucksBook Profile:** "
            f"`{trucksbook_name}`\n"
            f"**Webhook Driver Name:** "
            f"`{link_name}`\n"
            f"**TrucksBook ID:** "
            f"`{trucksbook_user_id}`\n"
            f"**Starting Mileage:** "
            f"`{final_real_miles:,} Real miles`\n"
            f"**Progression Role:** "
            f"`{role_status}`\n"
            "**Status:** Completed"
        ),
    )

    print("--------------------------------")
    print("A&T DRIVER VERIFICATION COMPLETE")
    print(f"Discord User ID: {applicant_id}")
    print(
        f"TrucksBook Profile: "
        f"{trucksbook_name}"
    )
    print(
        f"Webhook Driver Name: "
        f"{link_name}"
    )
    print(
        f"TrucksBook User ID: "
        f"{trucksbook_user_id}"
    )
    print(f"Starting Mileage: {final_real_miles}")
    print("--------------------------------")

    # ------------------------------------------
    # CLOSE TEMPORARY CHANNEL
    # ------------------------------------------

    await ctx.send(
        (
            "🔒 Verification complete.\n"
            "This private channel will close "
            "automatically in **30 seconds**."
        )
    )

    await discord.utils.sleep_until(
        discord.utils.utcnow()
        + __import__("datetime").timedelta(
            seconds=30
        )
    )

    try:
        await ctx.channel.delete(
            reason=(
                "A&T driver verification completed"
            )
        )

    except discord.Forbidden:
        print(
            "VERIFICATION CHANNEL DELETE ERROR: "
            "Missing Manage Channels permission."
        )

    except discord.HTTPException as error:
        print(
            "VERIFICATION CHANNEL DELETE ERROR: "
            f"{error}"
        )

@bot.command(
    name="cancel"
)
async def cancel_verification(
    ctx,
):
    if ctx.guild is None:
        return

    if ctx.guild.id != GUILD_ID:
        return

    verification = (
        await get_verification_by_channel(
            ctx.channel.id
        )
    )

    if verification is None:
        return

    applicant_id = int(
        verification["discord_user_id"]
    )

    if (
        ctx.author.id != applicant_id
        and not member_is_verification_staff(
            ctx.author
        )
    ):
        await ctx.reply(
            (
                "Only the applicant or authorised "
                "A&T Management can cancel this "
                "verification."
            ),
            mention_author=False,
        )
        return

    applicant = ctx.guild.get_member(
        applicant_id
    )

    applicant_text = (
        applicant.mention
        if applicant
        else f"<@{applicant_id}>"
    )

    import unified_registration_workflow_v2 as registration
    try:
        if registration.enabled():
            await registration.cancel_registration(db_pool, applicant_id, ctx.channel.id)
        else:
            await cancel_verification_record(applicant_id)
    except Exception as error:
        print(f"REGISTRATION CANCELLATION FAILED: {type(error).__name__}", flush=True)
        await ctx.reply('Cancellation could not be saved. Your channel was retained; please retry.', mention_author=False)
        return

    adopted_ticket=await recruitment_ticket_bridge.adopted(db_pool,ctx.channel.id,applicant_id)
    await log_verification(
        ctx.guild,
        "❌ Driver Verification Cancelled",
        (
            f"**Driver:** {applicant_text}\n"
            f"**Discord ID:** `{applicant_id}`\n"
            f"**Cancelled By:** "
            f"{ctx.author.mention}\n"
            f"**Channel:** `#{ctx.channel.name}`"
        ),
    )

    embed = discord.Embed(
        title=(
            "❌ VERIFICATION CANCELLED"
        ),
        description=(
            "This A&T driver verification has "
            "been cancelled.\n\n"
            + ("Recruitment will close this existing ticket after the transcript is saved." if adopted_ticket else "This private channel will now be removed.")
        ),
        colour=discord.Colour.red(),
    )

    await ctx.send(
        embed=embed
    )

    print("--------------------------------")
    print("A&T DRIVER VERIFICATION CANCELLED")
    print(
        f"Discord User ID: {applicant_id}"
    )
    print(
        f"Cancelled By: {ctx.author}"
    )
    print("--------------------------------")

    # Give Discord a moment to display the
    # cancellation message before deletion.
    import asyncio

    await asyncio.sleep(5)

    if registration.enabled():
        import verification_transcript
        if not await verification_transcript.archive(db_pool,ctx.channel,applicant_id,VERIFICATION_LOG_CHANNEL_ID,VERIFICATION_STAFF_ROLE_IDS,"Cancelled"):
            await ctx.reply("Cancellation saved, but the staff transcript could not be safely saved. This room will stay open for Management.",mention_author=False)
            return
    if adopted_ticket:
        await ctx.reply("Registration cancelled. Recruitment can close this ticket through Ticket Tool.",mention_author=False);return
    try:
        await ctx.channel.delete(
            reason=(
                "A&T driver verification cancelled"
            )
        )
    except discord.Forbidden:
        print(
            "ONBOARDING ERROR: "
            "Bot cannot delete verification channel."
        )
    except discord.HTTPException as error:
        print(
            "ONBOARDING DELETE ERROR: "
            f"{error}"
        )

# --------------------------------------------------
# ONBOARDING COMMAND ERROR HANDLING
# --------------------------------------------------

@register_driver.error
async def register_driver_error(
    ctx,
    error,
):
    print(
        "VERIFY COMMAND ERROR: "
        f"{error}"
    )


@submit_trucksbook.error
async def submit_trucksbook_error(
    ctx,
    error,
):
    print(
        "TRUCKSBOOK COMMAND ERROR: "
        f"{error}"
    )

    await ctx.reply(
        (
            "I couldn't process that TrucksBook "
            "ID. Please use:\n"
            "`!trucksbook 123456`"
        ),
        mention_author=False,
    )


@cancel_verification.error
async def cancel_verification_error(
    ctx,
    error,
):
    print(
        "CANCEL COMMAND ERROR: "
        f"{error}"
    )

# --------------------------------------------------
# START BOT / READ-ONLY ARTWORK PREVIEW
# --------------------------------------------------

if "--render-profile-previews" in sys.argv:
    argument_index = sys.argv.index("--render-profile-previews")
    preview_directory = (
        Path(sys.argv[argument_index + 1])
        if len(sys.argv) > argument_index + 1
        else Path(__file__).resolve().parent / "profile-previews"
    )
    for preview_path in generate_profile_prestige_previews(preview_directory):
        print(preview_path)
else:
    if not TOKEN:
        raise RuntimeError(
            "DISCORD_TOKEN has not been configured."
        )
    from live_calendar import install as install_live_calendar
    install_live_calendar(bot)
    bot.run(TOKEN)


