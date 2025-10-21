#!/usr/bin/env python3
"""
eth_wallet.py

Search files, directories, or a URL for Ethereum addresses, validate/normalize them,
and optionally query public balances using the Etherscan API.

Notes:
- This only inspects public data. It does NOT attempt to access private keys or
  brute-force wallets.
- Requires: requests, eth_utils
  pip install requests eth-utils
"""

import argparse
import os
import re
import sys
import requests
from eth_utils import to_checksum_address, is_checksum_address

ETH_ADDR_RE = re.compile(r"\b0x[a-fA-F0-9]{40}\b")


def extract_addresses(text):
    return set(m.group(0) for m in ETH_ADDR_RE.finditer(text))


def read_file(path, max_size=5_000_000):
    try:
        size = os.path.getsize(path)
        if size > max_size:
            # avoid loading very large binaries into memory
            return ""
        with open(path, "r", errors="ignore") as f:
            return f.read()
    except Exception:
        return ""


def walk_and_extract(path, extensions=None):
    found = set()
    if os.path.isfile(path):
        text = read_file(path)
        found |= extract_addresses(text)
    else:
        for root, dirs, files in os.walk(path):
            for fname in files:
                if extensions:
                    if not any(fname.lower().endswith(ext) for ext in extensions):
                        continue
                p = os.path.join(root, fname)
                text = read_file(p)
                found |= extract_addresses(text)
    return found


def fetch_url(url, timeout=10):
    try:
        r = requests.get(url, timeout=timeout)
        r.raise_for_status()
        return r.text
    except Exception as e:
        print(f"Failed to fetch {url}: {e}", file=sys.stderr)
        return ""


def check_balances_etherscan(addresses, api_key, module="account", action="balancemulti"):
    """
    Uses Etherscan API to fetch balances for up to 20 addresses per request.
    Returns dict address -> balance_in_wei (int) or None on error.
    """
    if not api_key:
        raise ValueError("Etherscan API key required")
    out = {}
    addr_list = list(addresses)
    batch_size = 20
    for i in range(0, len(addr_list), batch_size):
        batch = addr_list[i:i+batch_size]
        addr_param = ",".join(batch)
        url = (
            f"https://api.etherscan.io/api"
            f"?module={module}&action={action}"
            f"&address={addr_param}&tag=latest&apikey={api_key}"
        )
        try:
            r = requests.get(url, timeout=10)
            r.raise_for_status()
            data = r.json()
            if data.get("status") == "1" and "result" in data:
                for item in data["result"]:
                    a = item.get("account") or item.get("address") or item.get("account")
                    bal = item.get("balance")
                    if a and bal is not None:
                        out[a] = int(bal)
            else:
                # Etherscan returns status "0" for no data / error
                # Fill None for this batch addresses
                for a in batch:
                    out[a] = None
        except Exception as e:
            for a in batch:
                out[a] = None
            print(f"Error querying Etherscan for batch starting {i}: {e}", file=sys.stderr)
    return out


def wei_to_eth(wei):
    try:
        return int(wei) / 1e18
    except Exception:
        return None


def summarize_addresses(addresses, check_balance=False, etherscan_key=None):
    results = []
    # Normalize to checksum form for display
    for a in sorted(addresses, key=lambda x: x.lower()):
        try:
            checksum = to_checksum_address(a)
        except Exception:
            checksum = a
        is_checksum = is_checksum_address(a)
        results.append({
            "raw": a,
            "checksum": checksum,
            "was_checksum_cased": is_checksum
        })
    balances = {}
    if check_balance and etherscan_key and results:
        addr_list = [r["raw"] for r in results]
        balances = check_balances_etherscan(addr_list, etherscan_key)
    # merge balances
    for r in results:
        bal_wei = balances.get(r["raw"])
        r["balance_wei"] = bal_wei
        r["balance_eth"] = wei_to_eth(bal_wei) if bal_wei is not None else None
    return results


def main():
    p = argparse.ArgumentParser(description="Search for Ethereum addresses in files, directories or a URL.")
    p.add_argument("targets", nargs="+", help="Files, directories, or URLs to scan")
    p.add_argument("--ext", nargs="*", default=None, help="File extensions to include when scanning directories (e.g. .txt .md .sol). If omitted, all files are scanned.")
    p.add_argument("--balance", action="store_true", help="Query Etherscan for public balances (requires --etherscan-key).")
    p.add_argument("--etherscan-key", default=None, help="Etherscan API key. Required if --balance is used.")
    p.add_argument("--show-only-positives", action="store_true", help="If --balance used, only print addresses with non-zero balance.")
    args = p.parse_args()

    all_addresses = set()
    for t in args.targets:
        if t.startswith("http://") or t.startswith("https://"):
            text = fetch_url(t)
            all_addresses |= extract_addresses(text)
        elif os.path.exists(t):
            all_addresses |= walk_and_extract(t, extensions=args.ext)
        else:
            print(f"Target not found and not a URL: {t}", file=sys.stderr)

    if not all_addresses:
        print("No Ethereum addresses found.")
        return

    results = summarize_addresses(all_addresses, check_balance=args.balance, etherscan_key=args.etherscan_key)
    # Print results
    for r in results:
        if args.show_only_positives and r.get("balance_wei") in (None, 0):
            continue
        line = f"{r['raw']}  -> checksum: {r['checksum']}  checksum-cased-original: {r['was_checksum_cased']}"
        if args.balance:
            if r["balance_wei"] is None:
                line += "  balance: (unknown / query failed)"
            else:
                line += f"  balance: {r['balance_eth']:.18g} ETH  ({r['balance_wei']} wei)"
        print(line)

if __name__ == "__main__":
    main()