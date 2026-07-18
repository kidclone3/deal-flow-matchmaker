"""Small, safe public-website metadata collector used by snapshot mode."""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpx

MAX_BYTES = 2_000_000
MAX_REDIRECTS = 4


class MetadataParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.in_title = False
        self.title = ""
        self.description = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag.lower() == "title":
            self.in_title = True
        if tag.lower() == "meta":
            key = (attrs.get("name") or attrs.get("property") or "").lower()
            if key in {"description", "og:description"} and not self.description:
                self.description = (attrs.get("content") or "").strip()

    def handle_endtag(self, tag):
        if tag.lower() == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title and len(self.title) < 500:
            self.title += data.strip()


async def _assert_public_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username:
        raise ValueError("website phải là URL HTTP(S) công khai")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    infos = await asyncio.to_thread(socket.getaddrinfo, parsed.hostname, port, type=socket.SOCK_STREAM)
    if not infos:
        raise ValueError("không phân giải được website")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise ValueError("website trỏ tới địa chỉ mạng riêng hoặc không an toàn")


async def fetch_website_metadata(url: str) -> dict:
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    current = url
    headers = {"User-Agent": "DealFlowMatchmaker/0.1 (+localhost research)"}
    async with httpx.AsyncClient(timeout=10, follow_redirects=False, headers=headers) as client:
        for _ in range(MAX_REDIRECTS + 1):
            await _assert_public_url(current)
            async with client.stream("GET", current) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location:
                        raise ValueError("website redirect nhưng thiếu location")
                    current = urljoin(current, location)
                    continue
                response.raise_for_status()
                content_type = response.headers.get("content-type", "").lower()
                if "text/html" not in content_type:
                    raise ValueError("website không trả về HTML")
                chunks, size = [], 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError("website vượt giới hạn 2 MB")
                    chunks.append(chunk)
                encoding = response.encoding or "utf-8"
                html = b"".join(chunks).decode(encoding, errors="replace")
                parser = MetadataParser()
                parser.feed(html)
                return {
                    "url": str(response.url), "title": parser.title.strip()[:300],
                    "description": parser.description[:1000],
                    "content_type": content_type.split(";")[0],
                }
    raise ValueError("website redirect quá nhiều lần")
