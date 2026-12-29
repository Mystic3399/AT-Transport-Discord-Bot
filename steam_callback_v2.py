"""Standalone Steam callback for A&T V2 (staging only).

Run behind HTTPS at /auth/steam/callback using the SAME PostgreSQL database
as the staging bot. Set DATABASE_URL, AT_STEAM_CALLBACK_URL, AT_STEAM_REALM.
Do not expose this service publicly before reviewing reverse-proxy settings.
"""
import hashlib
import asyncio
import re
import os
from urllib.parse import urlsplit

import asyncpg
import aiohttp
from aiohttp import web

import steam_openid_v2
import unified_driver_profiles

POOL_KEY = web.AppKey("pool", object)
ON_STEAM_VERIFIED_KEY = web.AppKey("on_steam_verified", object)
ON_STEAM_FAILED_KEY = web.AppKey("on_steam_failed", object)


def failure_category(error):
    """Stable, non-sensitive support reason; never emit raw callback or SQL data."""
    if isinstance(error,asyncpg.UniqueViolationError):
        return "account_conflict"
    return {
        "Steam account already linked to another Discord user":"account_conflict",
        "Steam account change requires exception review":"identity_change",
        "Steam identity changed during verification":"identity_change",
        "Steam authentication state already used":"expired",
        "Steam authentication state expired":"expired",
        "Steam OpenID response was already used":"expired",
        "Unknown Steam authentication state":"expired",
        "Registration is cancelled or unavailable; run /register":"registration_unavailable",
        "Registration is unavailable; contact management":"registration_unavailable",
        "Steam authentication endpoint unavailable":"unavailable",
        "Steam rejected OpenID assertion":"assertion_rejected",
    }.get(str(error),"failed")


FAILURE_TEXT={
    "account_conflict":"This Steam account is already connected to another A&T driver. Ask Management to check the existing account link. No account was transferred.",
    "identity_change":"A different Steam identity is already recorded. Ask Management to review the existing link; no account was changed.",
    "expired":"This Steam sign-in was already used or expired. Return to Discord and request a new !linksteam link.",
    "registration_unavailable":"Your registration is not active. Return to your private ticket and ask Recruitment to confirm it.",
    "unavailable":"Steam verification is temporarily unavailable. Return to Discord and retry shortly.",
    "assertion_rejected":"Steam did not confirm the sign-in. Return to Discord, request a fresh !linksteam link and sign in to your own Steam account.",
    "failed":"Steam sign-in could not be verified. Return to Discord and ask Recruitment for help.",
}


async def callback(request):
    # Isolated staging acceptance is read-only for driver registration.
    import unified_registration_workflow_v2 as registration
    if os.getenv("AT_V2_ISOLATED_STAGING") == "YES" and not registration.enabled():
        raise web.HTTPServiceUnavailable(
            text="Steam registration writes are disabled during staging acceptance"
        )
    if (os.getenv('RAILWAY_ENVIRONMENT_ID') == registration.PRODUCTION_ENVIRONMENT
            and not registration.enabled()):
        raise web.HTTPServiceUnavailable(text='Steam registration is not enabled for this release')
    pool = request.app[POOL_KEY] if POOL_KEY in request.app else request.app["pool"]
    values = request.query
    if len(values) > 30 or any(len(values.getall(k)) != 1 for k in values):
        raise web.HTTPBadRequest(text="Invalid Steam callback")
    state = values.get("state", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", state):
        raise web.HTTPBadRequest(text="Missing or malformed authentication state")
    state_hash = hashlib.sha256(state.encode("ascii")).hexdigest()
    async with pool.acquire() as conn:
        record = await conn.fetchrow("""
            SELECT discord_user_id,expected_return_to,
                   (expires_at > NOW()) AS valid,consumed_at
            FROM unified_steam_auth_states WHERE state_hash=$1
        """, state_hash)
    async def report_failure(reason):
        # Only bounded reason labels; never record Steam IDs, state, query,
        # nonce, signatures or credentials in Railway logs.
        print(f"STEAM CALLBACK RESULT: reason={reason}",flush=True)
        notify=request.app.get(ON_STEAM_FAILED_KEY)
        if record is not None and notify is not None:
            try:
                await notify(record["discord_user_id"],reason,state_hash+":"+reason)
            except Exception as error:
                print(f"STEAM FAILURE NOTICE RETRY: {type(error).__name__}",flush=True)
    if record is None or not record["valid"] or record["consumed_at"] is not None:
        await report_failure("expired")
        raise web.HTTPBadRequest(text="Steam login expired or already used")
    expected = record["expected_return_to"]
    configured = os.getenv("AT_STEAM_CALLBACK_URL", '')
    if not configured:
        raise web.HTTPServiceUnavailable(text='Steam callback is not configured')
    expected_parts, configured_parts = urlsplit(expected), urlsplit(configured)
    if (expected_parts.scheme != "https" or configured_parts.scheme != "https"
            or expected_parts.netloc != configured_parts.netloc
            or expected_parts.path != configured_parts.path
            or expected_parts.path != "/auth/steam/callback"):
        raise web.HTTPBadRequest(text="Unexpected callback origin or route")
    if values.get("openid.mode")=="cancel":
        await report_failure("cancelled")
        raise web.HTTPBadRequest(text="Steam sign-in cancelled. Return to Discord and type !linksteam to try again.")
    if (values.get("openid.return_to") != expected
            or values.get("openid.return_to", "").count("state=") != 1):
        await report_failure("failed")
        raise web.HTTPBadRequest(text="Steam callback mismatch")
    try:
        steam_id = await steam_openid_v2.verify_steam_callback(
            {k: values[k] for k in values}, expected
        )
        await unified_driver_profiles.bind_verified_steam(
            pool, record["discord_user_id"], steam_id, state_hash,
            values.get("openid.response_nonce", "")
        )
    except (ValueError, asyncpg.UniqueViolationError) as error:
        reason=failure_category(error)
        await report_failure(reason)
        response=web.HTTPServiceUnavailable if reason=='unavailable' else web.HTTPBadRequest
        raise response(text=FAILURE_TEXT[reason],headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})
    except (aiohttp.ClientError, asyncio.TimeoutError):
        await report_failure("unavailable")
        raise web.HTTPServiceUnavailable(text='Steam is temporarily unavailable; retry this sign-in')
    completion_pending = False
    if registration.enabled():
        try:
            await registration.complete_if_ready(pool, record["discord_user_id"])
        except Exception as error:
            # Steam state is already consumed. Preserve that verified identity
            # and let /register resume completion instead of requesting replay.
            completion_pending = True
            print(f"STEAM REGISTRATION COMPLETION PENDING: {type(error).__name__}", flush=True)
    notify = request.app.get(ON_STEAM_VERIFIED_KEY)
    if notify is not None:
        try:
            await notify(record["discord_user_id"])
        except Exception as error:
            # Authentication committed successfully. A failed Discord edit must
            # not ask the driver to replay a consumed OpenID callback.
            print(f"STEAM REGISTRATION EMBED UPDATE FAILED: {type(error).__name__}", flush=True)
    print('STEAM CALLBACK RESULT: reason=verified',flush=True)
    return web.Response(
        text=("Steam account verified for A&T registration. Return to your private Discord channel."
              + (" Run /register to resume onboarding completion." if completion_pending else "")),
        content_type="text/plain",
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


async def pool_context(app):
    pool = await asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=1, max_size=5)
    app[POOL_KEY] = pool
    try:
        yield
    finally:
        await pool.close()


def make_app():
    app = web.Application(client_max_size=8192)
    app.cleanup_ctx.append(pool_context)
    app.router.add_get("/auth/steam/callback", callback)
    return app


if __name__ == "__main__":
    web.run_app(make_app(), host="127.0.0.1", port=int(os.getenv("PORT", "8081")))

