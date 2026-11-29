"""Durable Race milestone announcements; never changes mileage or permissions."""
from shared_driver_ranks import mileage, race_threshold

SCHEMA = """
CREATE TABLE IF NOT EXISTS driver_race_announcements (
    discord_user_id BIGINT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('rank', 'achievement')),
    threshold BIGINT NOT NULL,
    badge_threshold BIGINT NOT NULL,
    award_name TEXT NOT NULL,
    queued_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    announced_at TIMESTAMPTZ,
    PRIMARY KEY (discord_user_id, kind, threshold)
);
"""


def earned_awards(total, ranks, achievements):
    total = mileage(total)
    result = []
    for base, _, name in ranks:
        threshold = race_threshold(base)
        if base > 0 and total >= threshold:
            result.append(("rank", threshold, base, name))
    # Permanent Race achievement thresholds were already independent.
    for threshold, _, name in achievements:
        if threshold > 0 and total >= threshold:
            result.append(("achievement", threshold, threshold, name))
    return result


async def enqueue(conn, user_id, total, ranks, achievements):
    for kind, threshold, badge_threshold, name in earned_awards(total, ranks, achievements):
        await conn.execute("""
            INSERT INTO driver_race_announcements
                (discord_user_id,kind,threshold,badge_threshold,award_name)
            VALUES ($1,$2,$3,$4,$5)
            ON CONFLICT (discord_user_id,kind,threshold) DO NOTHING
        """, user_id, kind, threshold, badge_threshold, name)


async def pending(conn, member_ids):
    # Only current active, verified Trucky owners with settled totals.
    # Hold the row lock until Discord delivery and the delivery marker finish.
    return await conn.fetchrow("""
        SELECT a.*, t.trucky_race_miles AS race_miles
        FROM driver_race_announcements a
        JOIN unified_v2_production_mileage_totals t USING (discord_user_id)
        WHERE a.announced_at IS NULL
          AND a.discord_user_id=ANY($1::bigint[])
          AND t.trucky_race_miles>=a.threshold
          AND EXISTS (
              SELECT 1 FROM unified_provider_links l
              JOIN unified_driver_profiles p USING(discord_user_id)
              WHERE l.discord_user_id=a.discord_user_id
                AND l.provider='trucky' AND l.verified_at IS NOT NULL
                AND p.status='active'
          )
        ORDER BY a.queued_at, a.discord_user_id, a.threshold, a.kind
        LIMIT 1 FOR UPDATE OF a SKIP LOCKED
    """, member_ids)


async def mark_sent(conn, award):
    await conn.execute("""
        UPDATE driver_race_announcements SET announced_at=NOW()
        WHERE discord_user_id=$1 AND kind=$2 AND threshold=$3
          AND announced_at IS NULL
    """, award["discord_user_id"], award["kind"], award["threshold"])


async def deliver_one(conn, member_ids, send):
    """Caller owns transaction. Failed or unavailable delivery stays pending."""
    award = await pending(conn, member_ids)
    if award is None or not await send(award):
        return False
    await mark_sent(conn, award)
    return True
