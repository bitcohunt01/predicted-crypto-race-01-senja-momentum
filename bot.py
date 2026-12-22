#!/usr/bin/env python3.13
"""Senja Momentum — live paper bot for predicted-crypto-race-01.

Long/flat momentum over BTC/ETH/SOL-USD on predicted.gg (paper only).
Signal: Kraken public hourly candles, score = 0.7*mom6h + 0.3*mom1h.
Risk: one position at a time; 15-25% of equity on a genuinely positive
signal, ~2% minimum size otherwise (fill/tagging gates without forcing
risk in a falling tape); split stop -0.35% of split-start equity
(flatten + halt the split); profit lock at +0.25% (minimum size after);
flat 20 minutes before each split boundary and the deadline.
Venue volume cap (order <= 10% of last-minute volume) is respected by
building/unwinding in <=US$500 clips with adaptive halving on refusal.
Every race order is tagged mf1.<commit8>.<n>; the counter is persisted
in a state file outside the repository and recovered from the API on
restart, and any open position is adopted from the API.
"""
import argparse
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36"
DEADLINE = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
SPLITS = [
    (datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc),
     datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc)),
    (datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc), DEADLINE),
]
SYMBOLS = {"BTC-USD": "XBTUSD", "ETH-USD": "ETHUSD", "SOL-USD": "SOLUSD"}
CLIP_USD = 500.0
MIN_CLIP_USD = 40.0
TAG_RE = re.compile(r"^mf1\.[0-9a-f]{8}\.(\d+)$")


def log(msg):
    print(f"{datetime.now(timezone.utc).isoformat()} {msg}", flush=True)


def mppm(returns, gamma=10.0, periods=365.0):
    """Annualized MPPM for a list of split returns (rf = 0)."""
    if not returns:
        return 0.0
    total = sum((1.0 + r) ** (1.0 - gamma) for r in returns)
    return (periods / (1.0 - gamma)) * math.log(total / len(returns))


class Client:
    def __init__(self, api_key):
        self.key = api_key

    def call(self, method, path, body=None, retries=6):
        url = API + path
        data = json.dumps(body).encode() if body is not None else None
        delay = 2.0
        for attempt in range(retries):
            req = urllib.request.Request(url, data=data, method=method)
            req.add_header("Authorization", f"Bearer {self.key}")
            req.add_header("User-Agent", UA)
            if data is not None:
                req.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return resp.status, json.loads(resp.read().decode())
            except urllib.error.HTTPError as exc:
                raw = exc.read().decode(errors="replace")
                if exc.code in (429, 502, 503) and attempt < retries - 1:
                    wait = delay
                    retry_after = exc.headers.get("Retry-After")
                    if retry_after:
                        try:
                            wait = min(120.0, max(wait, float(retry_after)))
                        except ValueError:
                            pass
                    log(f"http {exc.code} {path}; retry in {wait:.0f}s")
                    time.sleep(wait)
                    delay = min(60.0, delay * 2)
                    continue
                try:
                    return exc.code, json.loads(raw)
                except ValueError:
                    return exc.code, {"raw": raw[:400]}
            except (urllib.error.URLError, ConnectionError, TimeoutError,
                    OSError) as exc:
                if attempt >= retries - 1:
                    raise
                log(f"conn error {path}: {exc}; retry in {delay:.0f}s")
                time.sleep(delay)
                delay = min(60.0, delay * 2)
        raise RuntimeError("unreachable")

    def account(self):
        status, body = self.call("GET", "/v1/account")
        if status != 200:
            raise RuntimeError(f"account {status} {body}")
        return body

    def positions(self):
        status, body = self.call("GET", "/v1/positions")
        if status != 200:
            raise RuntimeError(f"positions {status} {body}")
        return [p for p in body.get("items", [])
                if abs(float(p.get("qty", 0))) > 0]

    def orders(self):
        status, body = self.call("GET", "/v1/orders?limit=200")
        if status != 200:
            return []
        return body.get("items", body.get("orders", []))


class State:
    def __init__(self, path):
        self.path = path
        self.data = {"counter": 0, "split_start_equity": {},
                      "round_trips": {}, "halted": [], "entry": None}
        if os.path.exists(path):
            try:
                with open(path) as fh:
                    self.data.update(json.load(fh))
            except (ValueError, OSError) as exc:
                log(f"state unreadable ({exc}); starting fresh")

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(self.data, fh, indent=2)
        os.replace(tmp, self.path)

    def next_tag(self, commit8):
        self.data["counter"] = int(self.data.get("counter", 0)) + 1
        self.save()
        return f"mf1.{commit8}.{self.data['counter']}"


def kraken_scores():
    """Return {symbol: (score, last_price)} from hourly candles."""
    out = {}
    for symbol, pair in SYMBOLS.items():
        url = f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval=60"
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode())
        result = payload["result"]
        key = [k for k in result if k != "last"][0]
        closes = [float(c[4]) for c in result[key]]
        done = closes[:-1]  # drop the still-forming candle
        mom1 = done[-1] / done[-2] - 1.0
        mom6 = done[-1] / done[-7] - 1.0
        out[symbol] = (0.7 * mom6 + 0.3 * mom1, closes[-1], mom6, mom1)
    return out


class Bot:
    def __init__(self, args):
        self.args = args
        with open(args.secret_file) as fh:
            secret = json.load(fh)
        self.client = Client(secret["api_key"])
        self.state = State(args.state_file)
        self.recover_counter()

    def recover_counter(self):
        seen = int(self.state.data.get("counter", 0))
        for order in self.client.orders():
            match = TAG_RE.match(order.get("client_order_id", ""))
            if match:
                seen = max(seen, int(match.group(1)))
        if seen != self.state.data.get("counter"):
            log(f"counter recovered from API: {seen}")
            self.state.data["counter"] = seen
            self.state.save()

    def place(self, symbol, side, qty):
        """One tagged market clip; returns (ok, body)."""
        tag = self.state.next_tag(self.args.commit8)
        body = {"client_order_id": tag, "symbol": symbol,
                "asset_class": "crypto", "side": side, "type": "market",
                "qty": f"{qty:.8f}", "time_in_force": "gtc"}
        if self.args.dry_run:
            log(f"DRY {tag} {side} {qty:.8f} {symbol}")
            return True, {"order": {"status": "dry"}}
        status, resp = self.client.call("POST", "/v1/orders", body)
        order = resp.get("order", {}) if isinstance(resp, dict) else {}
        log(f"order {tag} {side} {qty:.8f} {symbol} -> {status} "
            f"{order.get('status', resp if status >= 400 else '')}")
        return status in (200, 201, 202), resp

    def trade_notional(self, symbol, side, notional, price):
        """Build/unwind in <=US$500 clips, halving on volume_cap refusal."""
        remaining = notional
        clip = CLIP_USD
        filled_usd = 0.0
        max_clips = 400 if side == "sell" else 60
        clips = 0
        while remaining > 1.0 and clips < max_clips:
            clips += 1
            this = min(clip, remaining)
            ok, resp = self.place(symbol, side, this / price)
            if ok:
                filled_usd += this
                remaining -= this
                time.sleep(1.5)
                continue
            text = json.dumps(resp).lower()
            if "volume" in text and clip > MIN_CLIP_USD:
                clip = max(MIN_CLIP_USD, clip / 2)
                log(f"volume cap; clip halved to ${clip:.0f}")
                time.sleep(5)
                continue
            log(f"clip refused, stopping: {resp}")
            break
        return filled_usd

    def flatten(self, positions, prices, reason):
        for pos in positions:
            symbol = pos["symbol"]
            qty = float(pos["qty"])
            price = prices.get(symbol, (0, float(pos.get("avg_cost", 0))))[1]
            if qty > 0 and price > 0:
                log(f"flatten {symbol} qty={qty} ({reason})")
                self.trade_notional(symbol, "sell", qty * price, price)
        self.state.data["entry"] = None
        self.state.save()


    def split_index(self, now):
        for idx, (start, end) in enumerate(SPLITS):
            if start <= now < end:
                return idx
        return None

    def step(self):
        now = datetime.now(timezone.utc)
        account = self.client.account()
        equity = float(account["equity"])
        positions = self.client.positions()
        try:
            scores = kraken_scores()
        except Exception as exc:  # feed hiccup: hold, retry next loop
            log(f"kraken error: {exc}")
            return
        prices = {s: (v[0], v[1]) for s, v in scores.items()}
        idx = self.split_index(now)
        log("equity=%.2f pos=%s scores=%s" % (
            equity,
            [(p["symbol"], p["qty"]) for p in positions],
            {s: round(v[0] * 100, 3) for s, v in scores.items()}))
        if now >= DEADLINE:
            if positions:
                self.flatten(positions, prices, "deadline")
            log("deadline reached; bot done")
            raise SystemExit(0)
        if idx is None:
            return
        key = str(idx)
        starts = self.state.data["split_start_equity"]
        if key not in starts:
            starts[key] = equity
            self.state.save()
            log(f"split {idx} start equity {equity:.2f}")
        split_ret = equity / starts[key] - 1.0
        split_end = SPLITS[idx][1]
        minutes_left = (split_end - now).total_seconds() / 60.0

        if split_ret <= -0.0035 and key not in self.state.data["halted"]:
            log(f"split stop hit ({split_ret:.4%}); flatten + halt split")
            self.state.data["halted"].append(key)
            self.state.save()
            if positions:
                self.flatten(positions, prices, "split stop")
            return
        if minutes_left <= 20:
            if positions:
                self.flatten(positions, prices, "flat before boundary")
                self.bump_round_trip(key)
            return
        if key in self.state.data["halted"]:
            return

        if positions:
            pos = positions[0]
            symbol = pos["symbol"]
            entry = self.state.data.get("entry") or {}
            if entry.get("symbol") != symbol:  # adopted after restart
                entry = {"symbol": symbol,
                         "at": now.isoformat(), "adopted": True}
                self.state.data["entry"] = entry
                self.state.save()
                log(f"adopted open position {symbol} {pos['qty']}")
            held_min = (now - datetime.fromisoformat(
                entry["at"])).total_seconds() / 60.0
            avg = float(pos.get("avg_cost", 0))
            mark = float(pos.get("mark_price", prices[symbol][1]))
            pnl = mark / avg - 1.0 if avg > 0 else 0.0
            trips = int(self.state.data["round_trips"].get(key, 0))
            max_hold = 150.0 if trips < 3 else 90.0
            reason = None
            if pnl >= 0.006:
                reason = f"take profit {pnl:.3%}"
            elif pnl <= -0.008:
                reason = f"position stop {pnl:.3%}"
            elif scores[symbol][0] < -0.001:
                reason = f"momentum flip {scores[symbol][0]:.3%}"
            elif held_min >= max_hold:
                reason = f"max hold {held_min:.0f}m (quota cycle)"
            if reason:
                self.flatten(positions, prices, reason)
                self.bump_round_trip(key)
            return

        # Flat: enter the strongest symbol.
        symbol, (score, price, mom6, mom1) = max(
            scores.items(), key=lambda kv: kv[1][0])
        profit_locked = split_ret >= 0.0025
        if profit_locked or score <= 0:
            frac = 0.02
        elif score >= 0.004:
            frac = 0.25
        elif score >= 0.0015:
            frac = 0.20
        else:
            frac = 0.15
        notional = equity * frac
        log(f"enter {symbol} score={score:.3%} mom6={mom6:.3%} "
            f"mom1={mom1:.3%} frac={frac:.0%} notional=${notional:.0f}"
            f"{' (profit lock)' if profit_locked else ''}")
        filled = self.trade_notional(symbol, "buy", notional, price)
        if filled > 0:
            self.state.data["entry"] = {
                "symbol": symbol, "at": now.isoformat(),
                "notional": filled, "score": score}
            self.state.save()

    def bump_round_trip(self, key):
        trips = self.state.data["round_trips"]
        trips[key] = int(trips.get(key, 0)) + 1
        self.state.save()
        log(f"round trips split {key}: {trips[key]}")

    def run(self):
        log(f"bot start commit8={self.args.commit8} dry={self.args.dry_run}")
        while True:
            try:
                self.step()
            except SystemExit:
                raise
            except Exception as exc:
                log(f"step error: {exc!r}")
            if self.args.once:
                return
            time.sleep(60)


def selftest():
    cases = [([0.001, 0.001], 0.365), ([0.01, 0.01], 3.632),
             ([0.01, -0.01], -0.182), ([0.005, 0.0], 0.900),
             ([-0.002, 0.004], 0.348)]
    for returns, expected in cases:
        got = mppm(returns)
        assert abs(got - expected) < 0.01, (returns, got, expected)
        print(f"mppm{returns} = {got:.3f} (expect ~{expected})")
    assert TAG_RE.match("mf1.18cb46a0.12")
    assert not TAG_RE.match("mf1:abc")
    assert DEADLINE == SPLITS[1][1] and SPLITS[0][1] == SPLITS[1][0]
    print("selftest OK")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit8", default="00000000")
    parser.add_argument("--secret-file", required=True)
    parser.add_argument("--state-file", required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        selftest()
        return
    Bot(args).run()


if __name__ == "__main__":
    main()
