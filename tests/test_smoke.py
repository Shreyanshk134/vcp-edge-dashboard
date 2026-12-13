import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config
import database


class TestVCPEdgeSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.TemporaryDirectory()
        tmp_db = Path(cls.tmp_dir.name) / "test_vcp_edge.db"
        config.DB_PATH = tmp_db
        database.DB_PATH = tmp_db
        database.init_db()

        from engine.universe import seed_starter_universe
        from engine.data_fetcher import seed_demo_market_data

        seed_starter_universe()
        cls.seed_res = seed_demo_market_data(days=300)

    @classmethod
    def tearDownClass(cls):
        cls.tmp_dir.cleanup()

    def test_scanner_detects_vcps_and_stages(self):
        self.assertGreater(self.seed_res["scan"]["scanned"], 100)
        self.assertGreater(self.seed_res["scan"]["vcp_count"], 10)

    def test_backtester_runs_causally(self):
        from engine.backtester import run_vcp_backtest

        res = run_vcp_backtest({
            "screen": "vcp_breakout",
            "entry_mode": "at_pivot",
            "stop_pct": 7.0,
            "trailing_ma": "EMA21",
            "initial_capital": 500000,
            "max_positions": 8,
            "min_rs": 65,
            "min_vol_mult": 1.3,
        })
        self.assertNotIn("error", res)
        self.assertGreater(res["summary"]["total_trades"], 0)
        self.assertGreater(len(res["equity_curve"]), 10)

    def test_forward_tester_sync(self):
        from engine.forward_tester import sync_forward_tests

        ft = sync_forward_tests()
        self.assertIn("updated", ft)

    def test_tradebook_csv_fifo_matching(self):
        from engine.trade_journal import import_tradebook_csv, get_journal_analytics

        sample_csv = (
            b"symbol,trade_date,trade_type,quantity,price\n"
            b"HAL,2026-08-05,buy,10,4200.0\n"
            b"HAL,2026-09-10,sell,10,4600.0\n"
        )
        imp = import_tradebook_csv(sample_csv)
        self.assertEqual(imp["status"], "ok")
        self.assertEqual(imp["imported_count"], 1)
        ana = get_journal_analytics()
        self.assertAlmostEqual(ana["summary"]["total_pnl_inr"], 4000.0, places=1)


if __name__ == "__main__":
    unittest.main()
