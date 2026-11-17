"""Fetch small public HTTPS pages with DNS, redirect, and size protections."""

from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
from collections.abc import Callable
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from exangent.domain.sources import canonicalize_https_url


class PageReadError(Exception):
    def __init__(self, code: str, message: str, *, retry_search: bool = False):
        super().__init__(message)
        self.code = code
        self.retry_search = retry_search


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connect to a validated address while retaining hostname TLS verification."""

    def __init__(self, host: str, port: int, pinned_ip: str, timeout: float):
        super().__init__(host, port=port, timeout=timeout, context=ssl.create_default_context())
        self.pinned_ip = pinned_ip

    def connect(self) -> None:
        raw_socket = socket.create_connection((self.pinned_ip, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw_socket, server_hostname=self.host)
        except BaseException:
            raw_socket.close()
            raise


class OfficialPageReader:
    """Read a bounded, public web page without following unsafe redirects."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 8.0,
        max_bytes: int = 1_000_000,
        max_redirects: int = 4,
        resolver: Callable = socket.getaddrinfo,
        fetcher: Callable | None = None,
    ) -> None:
        if timeout_seconds <= 0 or max_bytes <= 0 or max_redirects < 0:
            raise ValueError("page reader limits must be positive")
        self.timeout_seconds = timeout_seconds
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects
        self.resolver = resolver
        self.fetcher = fetcher or self._fetch_pinned

    def read(self, url: str) -> dict[str, str]:
        try:
            current = canonicalize_https_url(url)
        except ValueError as exc:
            raise PageReadError("unsafe_url", str(exc)) from exc
        original = urlsplit(current)
        for redirect_count in range(self.max_redirects + 1):
            parsed = urlsplit(current)
            if parsed.hostname != original.hostname or parsed.port != original.port:
                raise PageReadError("domain_mismatch", "Page redirected to a different host.")
            addresses = self._public_addresses(parsed.hostname, parsed.port or 443)
            try:
                status, headers, body = self.fetcher(
                    current,
                    addresses[0],
                    self.timeout_seconds,
                    self.max_bytes,
                )
            except PageReadError:
                raise
            except TimeoutError as exc:
                raise PageReadError("timeout", "The official page timed out.", retry_search=True) from exc
            except (OSError, http.client.HTTPException) as exc:
                raise PageReadError("network_error", "The official page could not be read.", retry_search=True) from exc

            if status in {301, 302, 303, 307, 308}:
                location = _header(headers, "location")
                if not location:
                    raise PageReadError("invalid_redirect", "Page redirect did not include a location.", retry_search=True)
                if redirect_count >= self.max_redirects:
                    raise PageReadError("redirect_limit", "Page exceeded the redirect limit.", retry_search=True)
                try:
                    destination = canonicalize_https_url(urljoin(current, location))
                except ValueError as exc:
                    raise PageReadError("unsafe_redirect", "Page redirected away from HTTPS.") from exc
                destination_parts = urlsplit(destination)
                if (
                    destination_parts.hostname != original.hostname
                    or destination_parts.port != original.port
                ):
                    raise PageReadError("domain_mismatch", "Page redirected to a different host.")
                current = destination
                continue
            if status < 200 or status >= 300:
                raise PageReadError("http_error", f"Official page returned HTTP {status}.", retry_search=True)
            if len(body) > self.max_bytes:
                raise PageReadError("page_too_large", "Official page exceeded the configured size limit.", retry_search=True)
            content_type = _header(headers, "content-type").split(";", 1)[0].strip().lower()
            if content_type not in {"text/html", "application/xhtml+xml", "text/plain"}:
                raise PageReadError("unsupported_content_type", "Official page is not readable text.", retry_search=True)
            charset = _charset(_header(headers, "content-type"))
            try:
                html_or_text = body.decode(charset, errors="replace")
            except LookupError:
                html_or_text = body.decode("utf-8", errors="replace")
            if content_type == "text/plain":
                title = parsed.hostname or "Official page"
                text = " ".join(html_or_text.split())
                document_year = None
            else:
                soup = BeautifulSoup(html_or_text, "html.parser")
                document_year = None
                for key in ("article:modified_time", "dateModified", "datePublished", "article:published_time"):
                    metadata = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
                    if metadata:
                        match = re.match(r"^(20\d{2})[-/]\d{2}[-/]\d{2}", str(metadata.get("content") or ""))
                        if match:
                            document_year = match.group(1)
                            break
                for element in soup(["script", "style", "noscript", "svg", "iframe", "form"]):
                    element.decompose()
                title = " ".join(soup.title.get_text(" ", strip=True).split()) if soup.title else "Official page"
                text = " ".join(soup.get_text(" ", strip=True).split())
            if not text:
                raise PageReadError("empty_page", "Official page contained no readable text.", retry_search=True)
            result = {
                "canonical_url": current,
                "final_url": current,
                "title": title[:300],
                "text": text[:2_000_000],
                "content_type": content_type,
            }
            if document_year:
                result["document_year"] = document_year
            return result
        raise PageReadError("redirect_limit", "Page exceeded the redirect limit.", retry_search=True)

    def read_binary(self, url: str, *, content_type: str = "application/pdf") -> dict:
        """Use the same pinned DNS, TLS, redirect and byte limits for a binary source."""
        try:
            current = canonicalize_https_url(url)
        except ValueError as exc:
            raise PageReadError("unsafe_url", str(exc)) from exc
        original = urlsplit(current)
        for redirect_count in range(self.max_redirects + 1):
            parsed = urlsplit(current)
            if parsed.hostname != original.hostname or parsed.port != original.port:
                raise PageReadError("domain_mismatch", "Source redirected to a different host.")
            addresses = self._public_addresses(parsed.hostname, parsed.port or 443)
            try:
                status, headers, body = self.fetcher(current, addresses[0], self.timeout_seconds, self.max_bytes)
            except PageReadError:
                raise
            except TimeoutError as exc:
                raise PageReadError("timeout", "The official source timed out.", retry_search=True) from exc
            except (OSError, http.client.HTTPException) as exc:
                raise PageReadError("network_error", "The official source could not be read.", retry_search=True) from exc
            if status in {301, 302, 303, 307, 308}:
                location = _header(headers, "location")
                if not location or redirect_count >= self.max_redirects:
                    raise PageReadError("redirect_limit", "Source exceeded the redirect limit.", retry_search=True)
                try:
                    current = canonicalize_https_url(urljoin(current, location))
                except ValueError as exc:
                    raise PageReadError("unsafe_redirect", "Source redirected away from HTTPS.") from exc
                continue
            if status < 200 or status >= 300:
                raise PageReadError("http_error", f"Official source returned HTTP {status}.", retry_search=True)
            if len(body) > self.max_bytes:
                raise PageReadError("page_too_large", "Official source exceeded the configured size limit.", retry_search=True)
            actual_type = _header(headers, "content-type").split(";", 1)[0].strip().lower()
            if actual_type != content_type:
                raise PageReadError("unsupported_content_type", "Official source is not the expected file type.")
            return {"final_url": current, "body": body, "content_type": actual_type}
        raise PageReadError("redirect_limit", "Source exceeded the redirect limit.", retry_search=True)

    def _public_addresses(self, hostname: str | None, port: int) -> list[str]:
        if not hostname:
            raise PageReadError("unsafe_url", "Page URL has no hostname.")
        try:
            resolved = self.resolver(hostname, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise PageReadError("dns_error", "Page hostname could not be resolved.", retry_search=True) from exc
        addresses = list(dict.fromkeys(item[4][0] for item in resolved))
        if not addresses:
            raise PageReadError("dns_error", "Page hostname has no addresses.", retry_search=True)
        for value in addresses:
            try:
                address = ipaddress.ip_address(value)
            except ValueError as exc:
                raise PageReadError("unsafe_target", "Page resolved to an invalid IP address.") from exc
            if not address.is_global:
                raise PageReadError("unsafe_target", "Page resolved to a non-public IP address.")
        return addresses

    def _fetch_pinned(self, url: str, pinned_ip: str, timeout: float, max_bytes: int):
        parsed = urlsplit(url)
        port = parsed.port or 443
        connection = _PinnedHTTPSConnection(parsed.hostname or "", port, pinned_ip, timeout)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        try:
            connection.request(
                "GET",
                path,
                headers={
                    "User-Agent": "ExchangentPublicResearch/0.1",
                    "Accept": "text/html,application/xhtml+xml,text/plain;q=0.8",
                    "Accept-Encoding": "identity",
                    "Connection": "close",
                },
            )
            response = connection.getresponse()
            headers = {key.lower(): value for key, value in response.getheaders()}
            if response.status in {301, 302, 303, 307, 308}:
                return response.status, headers, b""
            content_length = headers.get("content-length")
            if content_length and content_length.isdigit() and int(content_length) > max_bytes:
                raise PageReadError("page_too_large", "Official page exceeded the configured size limit.", retry_search=True)
            body = response.read(max_bytes + 1)
            return response.status, headers, body
        finally:
            connection.close()


def _header(headers: dict, key: str) -> str:
    return next((str(value) for name, value in headers.items() if name.lower() == key), "")


def _charset(content_type: str) -> str:
    for part in content_type.split(";")[1:]:
        name, separator, value = part.strip().partition("=")
        if separator and name.strip().lower() == "charset":
            return value.strip(' "\'')
    return "utf-8"
