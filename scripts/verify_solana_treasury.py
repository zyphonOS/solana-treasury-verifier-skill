#!/usr/bin/env python3
"""Verify Solana wallet and transaction evidence from RPC.

This script intentionally avoids SDK dependencies so an agent can run it in
minimal environments. It prints JSON that can be attached to payment reports.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from typing import Any


DEFAULT_RPC_URL = "https://api.mainnet-beta.solana.com"
LAMPORTS_PER_SOL = 1_000_000_000


def rpc_call(rpc_url: str, method: str, params: list[Any]) -> Any:
    payload = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    ).encode("utf-8")
    request = urllib.request.Request(
        rpc_url,
        data=payload,
        headers={"content-type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = json.loads(response.read().decode("utf-8"))
    if "error" in body:
        raise RuntimeError(f"{method} failed: {body['error']}")
    return body.get("result")


def get_sol_balance(rpc_url: str, wallet: str) -> dict[str, Any]:
    result = rpc_call(rpc_url, "getBalance", [wallet, {"commitment": "confirmed"}])
    lamports = int(result.get("value", 0))
    return {
        "wallet": wallet,
        "lamports": lamports,
        "sol": lamports / LAMPORTS_PER_SOL,
        "context": result.get("context", {}),
    }


def get_token_accounts(rpc_url: str, wallet: str, mint: str | None = None) -> list[dict[str, Any]]:
    filters: dict[str, Any] = {"programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"}
    config = {"encoding": "jsonParsed", "commitment": "confirmed"}
    result = rpc_call(rpc_url, "getTokenAccountsByOwner", [wallet, filters, config])
    accounts = []
    for item in result.get("value", []):
        parsed = (
            item.get("account", {})
            .get("data", {})
            .get("parsed", {})
            .get("info", {})
        )
        token_amount = parsed.get("tokenAmount", {})
        account_mint = parsed.get("mint", "")
        if mint and account_mint != mint:
            continue
        accounts.append(
            {
                "account": item.get("pubkey", ""),
                "mint": account_mint,
                "owner": parsed.get("owner", ""),
                "amount": token_amount.get("amount", "0"),
                "decimals": token_amount.get("decimals"),
                "ui_amount": token_amount.get("uiAmount"),
                "ui_amount_string": token_amount.get("uiAmountString"),
            }
        )
    return accounts


MAX_SUPPORTED_TX_VERSION = 1


def get_signature_status(rpc_url: str, signature: str) -> dict[str, Any]:
    """Signature status first, then the full transaction as detail.

    The status is the proven part and must never be destroyed by a failure
    to decode the detail. Nodes reject versioned transactions unless they
    are told a high enough maxSupportedTransactionVersion: passing 0 fails
    on any version 1 transaction, which is why --signature used to exit 1.
    Try the current version, fall back to legacy, and if both fail keep the
    status and mark the detail explicitly unverified.
    """
    status = rpc_call(
        rpc_url,
        "getSignatureStatuses",
        [[signature], {"searchTransactionHistory": True}],
    )
    value = (status.get("value") or [None])[0]

    out: dict[str, Any] = {"signature": signature, "status": value}

    tx = None
    tx_error = None
    for version in (MAX_SUPPORTED_TX_VERSION, 0):
        try:
            tx = rpc_call(
                rpc_url,
                "getTransaction",
                [
                    signature,
                    {
                        "encoding": "jsonParsed",
                        "maxSupportedTransactionVersion": version,
                    },
                ],
            )
            break
        except Exception as exc:  # noqa: BLE001
            tx_error = str(exc)

    if tx is not None:
        out["transaction"] = tx
    else:
        # Keep what IS proven. Mark the detail unverified rather than
        # losing the status or implying the lookup succeeded.
        out["transaction"] = None
        out["transaction_detail_unavailable"] = tx_error
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Solana treasury evidence")
    parser.add_argument("--wallet", help="Solana wallet address to inspect")
    parser.add_argument("--signature", help="Transaction signature to verify")
    parser.add_argument("--mint", help="Optional SPL token mint filter")
    parser.add_argument("--include-tokens", action="store_true")
    parser.add_argument("--rpc-url", default=DEFAULT_RPC_URL)
    args = parser.parse_args()

    if not args.wallet and not args.signature:
        parser.error("--wallet or --signature is required")

    report: dict[str, Any] = {
        "checked_at_unix": time.time(),
        "rpc_url": args.rpc_url,
        "wallet": args.wallet,
        "signature": args.signature,
        "mint_filter": args.mint,
        "evidence": {},
    }

    try:
        if args.wallet:
            report["evidence"]["sol_balance"] = get_sol_balance(args.rpc_url, args.wallet)
            if args.include_tokens:
                report["evidence"]["token_accounts"] = get_token_accounts(
                    args.rpc_url, args.wallet, args.mint
                )
        if args.signature:
            report["evidence"]["signature_status"] = get_signature_status(
                args.rpc_url, args.signature
            )
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    except Exception as exc:
        report["error"] = str(exc)
        print(json.dumps(report, indent=2, sort_keys=True), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

