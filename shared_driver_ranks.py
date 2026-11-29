"""Shared driver ranks: independent verified Real or Trucky Race routes."""
from decimal import Decimal, InvalidOperation

RACE_MULTIPLIER = Decimal("1.5")


def mileage(value):
    """Reject invalid totals rather than letting them grant a rank."""
    try:
        result = Decimal(str(value if value is not None else 0))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(0)
    return result if result.is_finite() and result >= 0 else Decimal(0)


def race_threshold(real_threshold):
    return int(Decimal(real_threshold) * RACE_MULTIPLIER)


def equivalent_miles(real_miles, verified_race_miles):
    # Floor to the nearest whole Real-equivalent mile so a fractional
    # Race total immediately below a threshold cannot round up.
    return max(int(mileage(real_miles)), int(mileage(verified_race_miles) / RACE_MULTIPLIER))


async def verified_race_miles(conn, user_id):
    """Read only committed totals belonging to an active verified Trucky link."""
    return await conn.fetchval("""
        SELECT t.trucky_race_miles
        FROM unified_v2_production_mileage_totals t
        WHERE t.discord_user_id=$1 AND EXISTS (
            SELECT 1 FROM unified_provider_links l
            JOIN unified_driver_profiles p USING (discord_user_id)
            WHERE l.discord_user_id=t.discord_user_id AND l.provider='trucky'
              AND l.verified_at IS NOT NULL AND p.status='active'
        )
    """, user_id)


async def legacy_rank_ids(conn, guild_id):
    """Only mapped Race rank mirrors; achievements and Hall of Fame stay intact."""
    return {row["role_id"] for row in await conn.fetch("""
        SELECT role_id FROM driver_race_role_map
        WHERE guild_id=$1 AND kind='rank'
    """, guild_id)}
