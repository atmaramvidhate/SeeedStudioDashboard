"""Run with: python3 -m unittest"""

import contextlib
import io
import os
import unittest
from datetime import datetime, timezone
from unittest import mock

import build_stocks as b

NOW = datetime(2026, 12, 25, 22, 4, tzinfo=timezone.utc)


def quote(close="701.25", previous="696.72", **extra):
    return {"symbol": "SPY", "name": "SPDR S&P 500 ETF Trust", "datetime": "2026-12-24",
            "open": "697.00", "high": "702.01", "low": "696.14", "close": close,
            "previous_close": previous, "is_market_open": False,
            "fifty_two_week": {"low": "498.28", "high": "712.89"}, **extra}


class Tickers(unittest.TestCase):
    def test_names_comments_and_spacing(self):
        tickers, problems = b.parse_tickers("\ufeff# hi\n\n spy , S&P  500 \nvti # note\nbrk.b\n")
        self.assertEqual(tickers, [("SPY", "S&P 500"), ("VTI", ""), ("BRK.B", "")])
        self.assertEqual(problems, [])

    def test_index_names_become_funds(self):
        tickers, _ = b.parse_tickers("^SPX\n$NDX\nDow Jones\nS&P 500\nRUT\nIXIC")
        self.assertEqual([t for t, _ in tickers], ["SPY", "QQQ", "DIA", "IWM", "ONEQ"])

    def test_bad_input_is_reported_and_never_used(self):
        tickers, problems = b.parse_tickers("SPY&apikey=x\n../etc\nVIX\nAAPL")
        self.assertEqual(tickers, [("AAPL", "")])
        self.assertEqual(len(problems), 3)

    def test_at_most_eight(self):
        tickers, problems = b.parse_tickers("\n".join(f"T{n}" for n in range(10)))
        self.assertEqual(len(tickers), 8)
        self.assertIn("first 8 of 10", problems[0])


class Quotes(unittest.TestCase):
    def test_several_with_one_unknown(self):
        answer = {"SPY": quote(), "NOPE": {"code": 404, "status": "error", "message": "x"}}
        with mock.patch.object(b, "call", return_value=answer) as call:
            self.assertEqual(list(b.fetch(["SPY", "NOPE"], "secret")), ["SPY"])
        self.assertNotIn("secret", call.call_args[0][0])

    def test_single(self):
        with mock.patch.object(b, "call", return_value=quote()):
            self.assertIn("SPY", b.fetch(["SPY"], "k"))
        with mock.patch.object(b, "call", return_value={"code": 404, "status": "error"}):
            self.assertEqual(b.fetch(["NOPE"], "k"), {})

    def test_limit_or_bad_key_raises(self):
        for code in (401, 429):
            with mock.patch.object(b, "call", return_value={"code": code, "status": "error"}):
                with self.assertRaises(b.ServiceError):
                    b.fetch(["SPY", "QQQ"], "k")


class Table(unittest.TestCase):
    def test_row(self):
        row = b.make_row("SPY", "", quote())
        self.assertEqual((row["name"], row["price"], row["change"], row["change_pct"]),
                         ("S&P 500", "701.25", "+4.53", "+0.65%"))
        self.assertEqual((row["open"], row["prev_close"], row["range_52w"]), ("697.00", "696.72", "95%"))

    def test_falls_and_gaps(self):
        row = b.make_row("X", "", quote(close="0.0421", previous="0.05", open=None, fifty_two_week=None))
        self.assertEqual((row["change"], row["change_pct"]), ("−0.0079", "−15.80%"))
        self.assertEqual((row["open"], row["high_52w"], row["range_52w"]), ("–", "–", "–"))

    def test_closed_market(self):
        values = b.table([("SPY", "")], [], {"SPY": quote()}, NOW)
        self.assertEqual(values["updated"], "Updated Dec 25, 2:04 PM")
        self.assertEqual((values["market"], values["note"]), ("Market closed", "Prices from Thu, Dec 24"))

    def test_open_market_and_missing_ticker(self):
        values = b.table([("SPY", ""), ("NOPE", "")], [], {"SPY": quote(is_market_open=True)}, NOW)
        self.assertEqual((values["market"], values["note"]), ("Market open", "Not found: NOPE"))
        self.assertEqual(values["r2_price"], "–")

    def test_every_box_always_has_a_value(self):
        values = b.table([("SPY", "")], [], {"SPY": quote()}, NOW)
        self.assertEqual(len(values), 3 + b.ROWS * len(b.COLUMNS))
        self.assertTrue(all(values.values()))
        self.assertEqual(values["r8_price"], " ")


class Run(unittest.TestCase):
    ENV = {"TWELVE_DATA_API_KEY": "tdkey", "SENSECRAFT_API_KEY": "sckey", "SENSECRAFT_DEVICE_ID": "42"}

    def run_main(self, env, **patches):
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(b.sys, "argv", ["x"]), \
                mock.patch.object(b, "load_env"), mock.patch.object(b.time, "sleep"), \
                mock.patch.multiple(b, **patches), contextlib.redirect_stdout(out):
            return b.main(), out.getvalue()

    def test_waits_quietly_for_keys(self):
        fetch = mock.Mock()
        code, _ = self.run_main({}, fetch=fetch)
        self.assertEqual(code, 0)
        fetch.assert_not_called()

    def test_sends_and_keeps_prices_and_keys_out_of_the_log(self):
        call = mock.Mock(side_effect=[{"SPY": quote(), "QQQ": quote()}, {"code": 200}])
        code, log = self.run_main(self.ENV, call=call)
        self.assertEqual(code, 0)
        self.assertEqual(call.call_args[0][2]["device_id"], 42)
        for private in ("701.25", "tdkey", "sckey"):
            self.assertNotIn(private, log)

    def test_no_quotes_means_nothing_is_sent(self):
        push = mock.Mock()
        code, _ = self.run_main(self.ENV, fetch=mock.Mock(side_effect=b.ServiceError("HTTP 500")), push=push)
        self.assertEqual(code, 1)
        push.assert_not_called()


if __name__ == "__main__":
    unittest.main()
