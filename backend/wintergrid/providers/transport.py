"""HTTPS transport for the two allowlisted public provider origins."""

import http.client
import ipaddress
import json
import socket
from time import monotonic

WEATHER_HOST = "api.open-meteo.com"
ROAD_HOST = "routing.openstreetmap.de"
PREFIXES = {
    WEATHER_HOST: ("/v1/forecast?",),
    ROAD_HOST: ("/routed-car/table/v1/driving/", "/routed-car/route/v1/driving/"),
}
MAX_RESPONSE = 512_000


class ProviderError(RuntimeError):
    def __init__(self, *, retryable=False):
        super().__init__("provider unavailable")
        self.retryable = retryable


class PublicConnection(http.client.HTTPSConnection):
    def connect(self):
        addresses = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        ips = [ipaddress.ip_address(record[4][0]) for record in addresses]
        if not ips or any(not _public(ip) for ip in ips):
            raise ProviderError
        family, kind, protocol, _, address = addresses[0]
        # Connect to the inspected numeric address without resolving again.
        with socket.socket(family, kind, protocol) as raw:
            raw.settimeout(self.timeout)
            raw.connect(address)
            self.sock = self._context.wrap_socket(raw.dup(), server_hostname=self.host)


def _public(ip):
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.scope_id or ip.sixtofour or ip.teredo:
            return False
        ip = ip.ipv4_mapped or ip
    return ip.is_global and not (ip.is_multicast or ip.is_reserved)


def fetch_json(host: str, path: str) -> dict:
    if (
        host not in PREFIXES
        or not path.startswith(PREFIXES[host])
        or any(ch in path for ch in "\r\n#")
        or "://" in path
        or len(path) > 4096
    ):
        raise ProviderError
    connection = PublicConnection(host, port=443, timeout=3)
    started = monotonic()
    try:
        connection.request(
            "GET",
            path,
            headers={
                "User-Agent": "WinterGrid/1.0 (non-commercial synthetic logistics demo)",
                "Accept": "application/json",
            },
        )
        response = connection.getresponse()
        if response.status != 200:
            # No redirects or proxy discovery. 429 is handled as a fallback, not retried.
            raise ProviderError(retryable=response.status in {500, 502, 503, 504})
        if (
            "application/json" not in response.getheader("Content-Type", "").lower()
            or response.getheader("Content-Encoding", "identity").lower() != "identity"
        ):
            raise ProviderError
        payload = bytearray()
        while len(payload) <= MAX_RESPONSE and monotonic() - started <= 3:
            chunk = response.read1(min(16384, MAX_RESPONSE + 1 - len(payload)))
            if not chunk:
                decoded = json.loads(payload)
                if isinstance(decoded, dict):
                    return decoded
                break
            payload.extend(chunk)
        raise ProviderError
    except (OSError, http.client.HTTPException) as exc:
        raise ProviderError(retryable=True) from exc
    except (ValueError, RecursionError) as exc:
        raise ProviderError from exc
    finally:
        connection.close()
