"""Internet access for local Demon: web search + page fetch (no API keys, no cloud AI).

Search uses DuckDuckGo's HTML endpoint. Fetch refuses localhost / private network addresses (SSRF guard) and only
returns text. Everything returned is UNTRUSTED web content and is labelled as such for the model.
"""
import asyncio, html, ipaddress, re, socket
from urllib.parse import parse_qs, unquote, urlparse
import httpx

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) GodsEye/1.0"
MAX_BYTES = 1_500_000


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


async def search(query: str, limit: int = 6) -> list[dict]:
    async with httpx.AsyncClient(timeout=20, headers={"User-Agent": UA}, follow_redirects=True) as c:
        r = await c.post("https://html.duckduckgo.com/html/", data={"q": query})
        r.raise_for_status()
    out = []
    blocks = re.split(r'<div class="result results_links', r.text)[1:]
    for b in blocks:
        m = re.search(r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, re.S)
        if not m:
            continue
        href = html.unescape(m.group(1))
        if "uddg=" in href:
            href = unquote(parse_qs(urlparse(href if href.startswith("http") else "https:" + href).query).get("uddg", [href])[0])
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', b, re.S)
        if href.startswith("http") and "duckduckgo.com/y.js" not in href:
            out.append({"title": _clean(m.group(2)), "url": href, "snippet": _clean(sn.group(1)) if sn else ""})
        if len(out) >= limit:
            break
    return out


def _public(host: str) -> bool:
    try:
        for fam, _, _, _, sa in socket.getaddrinfo(host, None):
            ip = ipaddress.ip_address(sa[0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        return True
    except Exception:
        return False


async def fetch(url: str, max_chars: int = 7000) -> dict:
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        return {"error": "only http(s) URLs are allowed"}
    if not await asyncio.to_thread(_public, u.hostname):
        return {"error": "refused: address is not on the public internet"}
    async with httpx.AsyncClient(timeout=20, headers={"User-Agent": UA}, follow_redirects=True, max_redirects=4) as c:
        async with c.stream("GET", url) as r:
            ctype = r.headers.get("content-type", "")
            if not any(t in ctype for t in ("text/", "json", "xml")):
                return {"error": f"unsupported content type {ctype or 'unknown'}"}
            if not await asyncio.to_thread(_public, r.url.host):
                return {"error": "refused: redirected to a non-public address"}
            buf = b""
            async for chunk in r.aiter_bytes():
                buf += chunk
                if len(buf) > MAX_BYTES:
                    break
    raw = buf.decode("utf-8", "ignore")
    title = _clean(re.search(r"<title[^>]*>(.*?)</title>", raw, re.S).group(1)) if re.search(r"<title", raw, re.S | re.I) else ""
    raw = re.sub(r"<(script|style|noscript|svg|nav|footer|header|form)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    text = _clean(raw)
    if len(text) < 400 and re.search(r"just a moment|enable javascript|verify you are human|access denied|attention required", text, re.I):
        return {"error": "the site blocked automated access (anti-bot page); try a different source"}
    return {"url": str(url), "title": title, "text": text[:max_chars], "truncated": len(text) > max_chars}
