#!/usr/bin/env python3
"""
Oguz VPN — device register + free demo → subscription links / server list

API (api.habarlas.com / api.meridianvpn.net):
  POST /api/app/devices/register   {"installId","platform":"android"}
  POST /api/app/orders             {"planName":"demo"}   # 0₽, 3 days, once
  GET  /api/app/me
  GET  /api/app/subscription       # body = base64(vless lines) or JSON

Usage:
  python3 oguz_demo_fetch.py
  python3 oguz_demo_fetch.py -o oguz_out --base https://api.habarlas.com
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import ssl
import sys
import uuid
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_BASES = [
    "https://api.habarlas.com",
    "https://api.meridianvpn.net",
]
UA = "OguzVPN/1.0 (Android)"
CTX = ssl.create_default_context()


def http(
    method: str,
    url: str,
    data: dict | None = None,
    token: str | None = None,
    timeout: float = 30,
) -> tuple[int, bytes, dict]:
    body = None
    headers = {"User-Agent": UA, "Accept": "application/json, text/plain, */*"}
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)
    except Exception as e:
        return 0, str(e).encode(), {}


def decode_sub_body(raw: bytes) -> str:
    text = raw.decode("utf-8", "replace").strip()
    # JSON error?
    if text.startswith("{"):
        return text
    # plain vless/ss lines
    if "://" in text and not re.fullmatch(r"[A-Za-z0-9+/=\s]+", text):
        return text
    # base64 subscription
    try:
        pad = "=" * ((4 - len(text) % 4) % 4)
        dec = base64.b64decode(text + pad)
        return dec.decode("utf-8", "replace")
    except Exception:
        return text


def collect_urls(obj: dict) -> list[str]:
    out: list[str] = []
    sub = obj.get("subscription") if isinstance(obj.get("subscription"), dict) else obj

    def add(v):
        if isinstance(v, str) and v.strip():
            out.append(v.strip())
        elif isinstance(v, list):
            for x in v:
                add(x)

    add(sub.get("vpnSubUrlPlain"))
    add(sub.get("vpnSubUrlEncoded"))
    add(sub.get("vpnSubUrlsPlain"))
    add(obj.get("subscriptionUrl"))
    add(obj.get("subscriptionUrls"))
    # de-dup preserve order
    seen: set[str] = set()
    uniq = []
    for u in out:
        if u not in seen:
            seen.add(u)
            uniq.append(u)
    return uniq


def pick_base(bases: list[str]) -> str:
    for b in bases:
        st, raw, _ = http("GET", f"{b.rstrip('/')}/api/tenant")
        if st == 200:
            print(f"[+] API base: {b}")
            return b.rstrip("/")
    raise RuntimeError(f"no reachable API among {bases}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-o", "--outdir", default="oguz_out")
    ap.add_argument("--base", action="append", dest="bases", help="API base URL (repeatable)")
    ap.add_argument("--token", help="existing deviceToken (skip register)")
    ap.add_argument("--skip-demo", action="store_true", help="do not POST planName=demo")
    ap.add_argument("--fetch-remote", action="store_true", help="also download vpnSubUrlPlain mirrors")
    args = ap.parse_args()
    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)

    bases = args.bases or DEFAULT_BASES
    base = pick_base(bases)

    if args.token:
        token = args.token
        print("[*] using provided deviceToken")
        reg = {"deviceToken": token}
    else:
        install_id = str(uuid.uuid4())
        st, raw, _ = http(
            "POST",
            f"{base}/api/app/devices/register",
            {"installId": install_id, "platform": "android"},
        )
        print(f"[*] register: {st}")
        if st != 200:
            print(raw.decode(), file=sys.stderr)
            return 1
        reg = json.loads(raw.decode())
        (out / "register.json").write_text(
            json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        token = reg["deviceToken"]
        client = reg.get("client") or {}
        print(
            f"[+] publicId={client.get('publicId')} "
            f"demoAvailable={client.get('demoPeriodAvailable')} "
            f"demoDays={client.get('demoPeriodDays')}"
        )

    if not args.skip_demo:
        st, raw, _ = http(
            "POST", f"{base}/api/app/orders", {"planName": "demo"}, token=token
        )
        print(f"[*] orders demo: {st}")
        (out / "demo_order.json").write_text(
            raw.decode("utf-8", "replace"), encoding="utf-8"
        )
        print(raw.decode("utf-8", "replace")[:400])
        if st != 200:
            # already used demo is ok to continue if sub still active
            try:
                err = json.loads(raw.decode())
            except Exception:
                err = {}
            if err.get("code") != "demo_period_unavailable":
                print("[-] demo order failed", file=sys.stderr)
                return 1
            print("[!] demo already used for this client — trying existing subscription")

    st, raw, _ = http("GET", f"{base}/api/app/me", token=token)
    print(f"[*] /me: {st}")
    me_text = raw.decode("utf-8", "replace")
    (out / "me.json").write_text(me_text, encoding="utf-8")
    me = json.loads(me_text) if st == 200 else {}
    sub = me.get("subscription") or {}
    print(
        f"[+] plan={sub.get('planName')} status={sub.get('status')} "
        f"isDemo={sub.get('isDemo')} expire={sub.get('expireAt')}"
    )
    if sub.get("token"):
        # sometimes single vless in subscription.token
        (out / "subscription_token.txt").write_text(sub["token"] + "\n", encoding="utf-8")
        print(f"[+] subscription.token -> subscription_token.txt")

    urls = collect_urls(me)
    print(f"[+] sub URLs ({len(urls)}):")
    for u in urls:
        print(f"    {u[:100]}{'...' if len(u)>100 else ''}")
    (out / "sub_urls.txt").write_text("\n".join(urls) + ("\n" if urls else ""), encoding="utf-8")

    st, raw, _ = http("GET", f"{base}/api/app/subscription", token=token)
    print(f"[*] /api/app/subscription: {st} ({len(raw)} bytes)")
    (out / "subscription_raw.bin").write_bytes(raw)
    if st == 200:
        decoded = decode_sub_body(raw)
        (out / "subscription_decoded.txt").write_text(decoded, encoding="utf-8")
        links = re.findall(
            r"(?:vless|vmess|trojan|ss|ssr|hysteria2?|hy2|tuic|wireguard|happ)://[^\s<>\"']+",
            decoded,
            flags=re.I,
        )
        # unique
        seen: set[str] = set()
        links = [x for x in links if not (x in seen or seen.add(x))]
        (out / "links.txt").write_text("\n".join(links) + ("\n" if links else ""), encoding="utf-8")
        print(f"[+] {len(links)} share-link(s) -> links.txt")
        for L in links[:12]:
            print(f"    {L[:110]}{'...' if len(L)>110 else ''}")
        if len(links) > 12:
            print(f"    ... +{len(links)-12} more")
    else:
        print(raw.decode("utf-8", "replace")[:300], file=sys.stderr)

    # optional: external sub mirrors (often alternate CDN; may fail DNS)
    if args.fetch_remote:
        for i, u in enumerate(urls):
            if not u.startswith("http"):
                try:
                    pad = "=" * ((4 - len(u) % 4) % 4)
                    u2 = base64.b64decode(u + pad).decode()
                    if u2.startswith("http"):
                        u = u2
                    else:
                        continue
                except Exception:
                    continue
            st, raw, hdr = http("GET", u, token=None, timeout=10)
            print(f"[*] fetch {u[:60]}... -> {st}")
            if st == 200 and raw:
                path = out / f"remote_sub_{i}.txt"
                path.write_bytes(raw)
                dec = decode_sub_body(raw)
                (out / f"remote_sub_{i}_decoded.txt").write_text(dec, encoding="utf-8")

    print(f"[+] done → {out}/")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n[!] interrupted", file=sys.stderr)
        raise SystemExit(130)
        
