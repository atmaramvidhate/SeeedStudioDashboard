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
    def test_two_titled_columns(self):
        columns, problems = b.parse_tickers(
            "\ufeff# hi\nIndices:\n spy , S&P  500 \nvti # note\n\n Stocks :\nbrk.b\naapl\nAAPL\n")
        self.assertEqual(columns, [("Indices", [("SPY", "S&P 500"), ("VTI", "")]),
                                   ("Stocks", [("BRK.B", ""), ("AAPL", "")])])
        self.assertEqual(problems, [])

    def test_plain_list_fills_left_then_right(self):
        columns, _ = b.parse_tickers("\n".join(f"T{n}" for n in range(10)))
        self.assertEqual([len(t) for _, t in columns], [8, 2])

    def test_too_many_is_reported(self):
        columns, problems = b.parse_tickers("A:\n" + "\n".join(f"T{n}" for n in range(9)) + "\nB:\nX\nC:\nY")
        self.assertEqual([len(t) for _, t in columns], [8, 2])
        self.assertEqual(problems, ["No room for 1 more (8 per column)"])

    def test_index_names_become_funds(self):
        columns, _ = b.parse_tickers("^SPX\n$NDX\nDow Jones\nS&P 500\nRUT\nIXIC")
        self.assertEqual([t for t, _ in columns[0][1]], ["SPY", "QQQ", "DIA", "IWM", "ONEQ"])

    def test_bad_input_is_reported_and_never_used(self):
        columns, problems = b.parse_tickers("SPY&apikey=x\n../etc\nVIX\nAAPL")
        self.assertEqual(columns[0][1], [("AAPL", "")])
        self.assertEqual(len(problems), 3)

    def test_the_real_list(self):
        text = (b.Path(b.__file__).parent / "tickers.txt").read_text()
        columns, problems = b.parse_tickers(text)
        self.assertEqual(problems, [])
        for _, tickers in columns:
            for symbol, name in tickers:
                self.assertNotIn("…", b.make_row(symbol, name, None)["name"])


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


    def test_batches_stay_within_the_minute_limit(self):
        symbols = [f"T{n}" for n in range(13)]
        with mock.patch.object(b, "fetch", side_effect=lambda s, k: {x: quote() for x in s}) as fetch, \
                mock.patch.object(b.time, "sleep") as sleep:
            self.assertEqual(len(b.fetch_all(symbols, "k")), 13)
        self.assertEqual([len(c[0][0]) for c in fetch.call_args_list], [8, 5])
        sleep.assert_called_once_with(b.MINUTE)

    def test_one_retry_then_failure(self):
        with mock.patch.object(b, "fetch", side_effect=b.ServiceError("x")) as fetch, \
                mock.patch.object(b.time, "sleep"), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(b.ServiceError):
                b.fetch_all(["SPY"], "k")
        self.assertEqual(fetch.call_count, 2)


class Table(unittest.TestCase):
    ONE = [("Indices", [("SPY", "")]), ("Stocks", [])]

    def test_row(self):
        self.assertEqual(b.make_row("SPY", "", quote()),
                         {"name": "S&P 500 (SPY)", "price": "701.25", "change": "+0.65%"})
        self.assertEqual(b.make_row("AAPL", "", quote(close="95", previous="100")),
                         {"name": "AAPL", "price": "95.00", "change": "−5.00%"})
        self.assertEqual(b.make_row("AAPL", "", None)["price"], "–")

    def test_closed_market(self):
        values = b.table(self.ONE, [], {"SPY": quote()}, NOW)
        self.assertEqual(values["updated"], "Updated Dec 25, 2:04 PM")
        self.assertEqual((values["market"], values["note"]), ("Market closed", "Prices from Thu, Dec 24"))

    def test_open_market_and_missing_ticker(self):
        columns = [("", [("SPY", "")]), ("", [("NOPE", "")])]
        values = b.table(columns, [], {"SPY": quote(is_market_open=True)}, NOW)
        self.assertEqual((values["market"], values["note"]), ("Market open", "Not found: NOPE"))
        self.assertEqual(values["r9_price"], "–")

    def test_every_box_always_has_a_value(self):
        values = b.table(self.ONE, [], {"SPY": quote()}, NOW)
        self.assertEqual(len(values), 5 + b.SLOTS * 3)
        self.assertTrue(all(values.values()))
        self.assertEqual(values["r16_price"], " ")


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
        code, _ = self.run_main({}, fetch_all=fetch)
        self.assertEqual(code, 0)
        fetch.assert_not_called()

    def test_sends_and_keeps_prices_and_keys_out_of_the_log(self):
        everything = {s: quote() for s in ("SPY", "QQQ", "AAPL", "ANT")}
        call = mock.Mock(side_effect=[everything, everything, {"code": 200}])
        code, log = self.run_main(self.ENV, call=call)
        self.assertEqual(code, 0)
        self.assertEqual(call.call_args[0][2]["device_id"], 42)
        for private in ("701.25", "tdkey", "sckey"):
            self.assertNotIn(private, log)

    def test_no_quotes_means_nothing_is_sent(self):
        push = mock.Mock()
        code, _ = self.run_main(self.ENV, fetch_all=mock.Mock(side_effect=b.ServiceError("HTTP 500")), push=push)
        self.assertEqual(code, 1)
        push.assert_not_called()


if __name__ == "__main__":
    unittest.main()
