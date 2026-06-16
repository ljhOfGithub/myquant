from decimal import Decimal
import os
import tempfile
import unittest

from supertrend_longbridge_bot import Candle, decide_trade, load_env_file, supertrend


def candle(open_, high, low, close):
    return Candle(
        open=Decimal(str(open_)),
        high=Decimal(str(high)),
        low=Decimal(str(low)),
        close=Decimal(str(close)),
    )


class SupertrendStrategyTest(unittest.TestCase):
    def test_generates_sell_signal_when_close_breaks_up_band(self):
        candles = [
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 7, 7),
        ]

        bars = supertrend(candles, atr_period=10, multiplier=Decimal("1.0"))

        self.assertEqual(bars[-1].trend, -1)
        self.assertTrue(bars[-1].sell_signal)

    def test_decision_sells_existing_position_on_sell_signal(self):
        candles = [
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 9, 10),
            candle(10, 11, 7, 7),
        ]

        decision = decide_trade(
            candles,
            position_quantity=Decimal("12"),
            atr_period=10,
            multiplier=Decimal("1.0"),
        )

        self.assertEqual(decision.action, "sell")
        self.assertEqual(decision.reason, "Supertrend Sell")

    def test_close_on_last_bar_is_opt_in_for_live_use(self):
        candles = [candle(10, 11, 9, 10) for _ in range(12)]

        normal = decide_trade(candles, Decimal("3"), close_on_last_bar=False)
        forced = decide_trade(candles, Decimal("3"), close_on_last_bar=True)

        self.assertEqual(normal.action, "hold")
        self.assertEqual(forced.action, "sell")
        self.assertEqual(forced.reason, "最新一天清仓")


class EnvFileTest(unittest.TestCase):
    def test_load_env_file_supports_oauth_client_id(self):
        old_value = os.environ.pop("LONGBRIDGE_CLIENT_ID", None)
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as file:
                file.write("LONGBRIDGE_CLIENT_ID=test-client-id\n")
                path = file.name
            try:
                load_env_file(path)
                self.assertEqual(os.environ["LONGBRIDGE_CLIENT_ID"], "test-client-id")
            finally:
                os.remove(path)
        finally:
            os.environ.pop("LONGBRIDGE_CLIENT_ID", None)
            if old_value is not None:
                os.environ["LONGBRIDGE_CLIENT_ID"] = old_value


if __name__ == "__main__":
    unittest.main()
