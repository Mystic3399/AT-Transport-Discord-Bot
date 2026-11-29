import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
import shared_driver_ranks as ranks


class SharedRankTests(unittest.IsolatedAsyncioTestCase):
    def test_all_rank_boundaries(self):
        for real in (5000, 10000, 15000, 20000, 25000, 30000, 35000,
                     40000, 50000, 75000, 100000, 150000, 200000, 300000,
                     400000, 500000, 600000, 700000, 800000, 900000, 1000000):
            race = ranks.race_threshold(real)
            with self.subTest(real=real):
                self.assertEqual(ranks.equivalent_miles(0, race), real)
                self.assertLess(ranks.equivalent_miles(0, Decimal(race)-Decimal("0.01")), real)
                self.assertEqual(ranks.equivalent_miles(real, 0), real)

    def test_independent_routes_never_add(self):
        self.assertEqual(ranks.equivalent_miles(39000, 59000), 39333)
        self.assertEqual(ranks.equivalent_miles(40000, 7500), 40000)
        self.assertEqual(ranks.equivalent_miles(0, 60000), 40000)
        self.assertEqual(ranks.equivalent_miles(5000, None), 5000)
        self.assertEqual(ranks.equivalent_miles(5000, "NaN"), 5000)
        self.assertEqual(ranks.equivalent_miles(5000, -500), 5000)

    async def test_only_active_verified_trucky_credited_totals(self):
        conn = SimpleNamespace(fetchval=AsyncMock(return_value=Decimal("15000")))
        self.assertEqual(await ranks.verified_race_miles(conn, 42), Decimal("15000"))
        sql, user = conn.fetchval.call_args.args
        self.assertEqual(user, 42)
        for guard in ("unified_v2_production_mileage_totals", "provider='trucky'",
                      "verified_at IS NOT NULL", "status='active'"):
            self.assertIn(guard, sql)
        conn.fetchval.return_value = None
        self.assertIsNone(await ranks.verified_race_miles(conn, 42))

    async def test_only_mapped_legacy_rank_ids(self):
        conn = SimpleNamespace(fetch=AsyncMock(return_value=[{"role_id": 10}]))
        self.assertEqual(await ranks.legacy_rank_ids(conn, 8), {10})
        sql, guild = conn.fetch.call_args.args
        self.assertEqual(guild, 8)
        self.assertIn("kind='rank'", sql)
