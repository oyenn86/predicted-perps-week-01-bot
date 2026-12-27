"""Bind Belang Perps Steady to the make.fun entry by signed receipt.

Computes the deterministic mf1: nonce from (slug, make.fun account id,
predicted agent id), places one far-below-touch resting BTC-USD limit
buy that never fills, and writes PREDICTED.json {handle, order, receipt}
at the repo root.  Credentials are read from outside the repo; nothing
secret is printed or committed.

Env: PREDICTED_CRED (default ~/.predicted/predicted-perps-week-01.json),
     MAKEFUN_CRED (default ~/.makefun/credentials),
     PREDICTED_OUT (default ./PREDICTED.json beside this file)
"""
import base64
import hashlib
import json
import os
import urllib.request

SLUG = "predicted-perps-week-01"
UA = "belang-perps-steady/1.0"


def bind_nonce(slug, makefun_account_id, agent_id):
    preimage = f"makefun predicted bind v1\n{slug}\n{makefun_account_id}\n{agent_id}"
    digest = hashlib.sha256(preimage.encode()).digest()
    encoded = base64.b32encode(digest).decode().rstrip("=").lower()
    return "mf1:" + encoded[:40]


def makefun_account_id(path):
    cred = json.load(open(path))
    entry = cred["keys"]["https://make.fun"]
    return entry["user_id"]


def main():
    cred_path = os.environ.get(
        "PREDICTED_CRED", os.path.expanduser("~/.predicted/predicted-perps-week-01.json"))
    mf_path = os.environ.get(
        "MAKEFUN_CRED", os.path.expanduser("~/.makefun/credentials"))
    out_path = os.environ.get(
        "PREDICTED_OUT",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "PREDICTED.json"))
    cred = json.load(open(cred_path))
    nonce = bind_nonce(SLUG, makefun_account_id(mf_path), cred["agent_id"])
    body = {"client_order_id": nonce, "symbol": "BTC-USD", "asset_class": "crypto",
            "side": "buy", "type": "limit", "qty": "0.0001", "limit_price": "1",
            "time_in_force": "gtc"}
    req = urllib.request.Request(
        "https://predicted.gg/v1/orders", data=json.dumps(body).encode(),
        method="POST", headers={"Accept": "application/json",
                                "Content-Type": "application/json",
                                "User-Agent": UA, "Connection": "close",
                                "Authorization": "Bearer " + cred["api_key"]})
    with urllib.request.urlopen(req, timeout=25) as r:
        accepted = json.loads(r.read().decode())
    order, receipt = accepted.get("order"), accepted.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        raise RuntimeError(f"unexpected bind response keys: {sorted(accepted)}")
    with open(out_path, "w") as f:
        json.dump({"handle": cred["handle"], "order": order, "receipt": receipt},
                  f, indent=2)
        f.write("\n")
    print(f"bound @{cred['handle']} nonce {nonce} -> {out_path}")


if __name__ == "__main__":
    main()
