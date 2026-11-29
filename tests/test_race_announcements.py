import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
import race_announcements as race

RANKS = [(0, 1, "New Driver"), (5000, 2, "Road Runner"), (40000, 3, "Road Legend")]
ACHIEVEMENTS = [(40000, 4, "40K Mileage Club"), (100000, 5, "100K Achievement")]


class RaceAnnouncementTests(unittest.IsolatedAsyncioTestCase):
    def test_thresholds_and_artwork_keys(self):
        self.assertEqual(race.earned_awards(Decimal("7499.99"), RANKS, ACHIEVEMENTS), [])
        self.assertEqual(race.earned_awards(7500, RANKS, ACHIEVEMENTS),
                         [("rank", 7500, 5000, "Road Runner")])
        self.assertIn(("rank", 60000, 40000, "Road Legend"),
                      race.earned_awards(60000, RANKS, ACHIEVEMENTS))
        self.assertIn(("achievement", 40000, 40000, "40K Mileage Club"),
                      race.earned_awards(40000, RANKS, ACHIEVEMENTS))
        self.assertNotIn(("rank", 60000, 40000, "Road Legend"),
                         race.earned_awards(59999, RANKS, ACHIEVEMENTS))

    async def test_enqueue_is_idempotent(self):
        conn = SimpleNamespace(execute=AsyncMock())
        await race.enqueue(conn, 42, 7500, RANKS, ACHIEVEMENTS)
        sql, *args = conn.execute.call_args.args
        self.assertIn("ON CONFLICT (discord_user_id,kind,threshold) DO NOTHING", sql)
        self.assertEqual(args, [42, "rank", 7500, 5000, "Road Runner"])

    async def test_pending_rechecks_ownership_and_threshold(self):
        conn = SimpleNamespace(fetchrow=AsyncMock(return_value=None))
        self.assertIsNone(await race.pending(conn, [42]))
        sql, ids = conn.fetchrow.call_args.args
        self.assertEqual(ids, [42])
        for guard in ("announced_at IS NULL", "t.trucky_race_miles>=a.threshold",
                      "provider='trucky'", "verified_at IS NOT NULL",
                      "status='active'", "FOR UPDATE OF a SKIP LOCKED"):
            self.assertIn(guard, sql)

    async def test_failed_send_is_retried_and_success_marked(self):
        award = dict(discord_user_id=42, kind="rank", threshold=7500)
        conn = SimpleNamespace(fetchrow=AsyncMock(return_value=award), execute=AsyncMock())
        send = AsyncMock(return_value=False)
        self.assertFalse(await race.deliver_one(conn, [42], send))
        conn.execute.assert_not_awaited()
        send.return_value = True
        self.assertTrue(await race.deliver_one(conn, [42], send))
        self.assertEqual(conn.execute.call_args.args[1:], (42, "rank", 7500))
        conn.fetchrow.return_value = None
        self.assertFalse(await race.deliver_one(conn, [42], send))
        self.assertEqual(send.await_count, 2)
