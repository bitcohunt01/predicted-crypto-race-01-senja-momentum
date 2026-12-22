#!/usr/bin/env python3.13
"""Bind-by-receipt for predicted-crypto-race-01 (idempotent).

Computes the deterministic mf1:<base32> nonce from the competition
slug, the make.fun account id and the predicted.gg agent id, places one
far-below-touch resting limit buy (BTC-USD qty 0.0001 @ 1 gtc) carrying
that nonce as client_order_id, and writes PREDICTED.json
{handle, order, receipt} at the repository root. The agent key is read
from a secret file outside the repository and never printed.
"""
import argparse
import base64
import hashlib
import json
import os
import urllib.request

SLUG = "predicted-crypto-race-01"
MAKEFUN_ACCOUNT_ID = "01a1d9f3-d9af-7723-a844-a9624cb24153"
API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36"


def nonce(agent_id):
    raw = f"makefun predicted bind v1\n{SLUG}\n{MAKEFUN_ACCOUNT_ID}\n{agent_id}"
    digest = hashlib.sha256(raw.encode()).digest()
    return "mf1:" + base64.b32encode(digest).decode().lower().rstrip("=")[:40]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--secret-file", required=True)
    args = parser.parse_args()
    with open(args.secret_file) as fh:
        secret = json.load(fh)
    tag = nonce(secret["agent_id"])
    body = {"client_order_id": tag, "symbol": "BTC-USD",
            "asset_class": "crypto", "side": "buy", "type": "limit",
            "qty": "0.0001", "limit_price": "1", "time_in_force": "gtc"}
    req = urllib.request.Request(
        API + "/v1/orders", data=json.dumps(body).encode(), method="POST")
    req.add_header("Authorization", f"Bearer {secret['api_key']}")
    req.add_header("User-Agent", UA)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as resp:
        accepted = json.loads(resp.read().decode())
        print("bind status", resp.status)
    out = {"handle": secret["handle"], "order": accepted["order"],
           "receipt": accepted["receipt"]}
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, "PREDICTED.json")
    with open(path, "w") as fh:
        json.dump(out, fh, indent=2)
        fh.write("\n")
    print("nonce", tag)
    print("handle", secret["handle"])
    print("PREDICTED.json bytes", os.path.getsize(path))


if __name__ == "__main__":
    main()
