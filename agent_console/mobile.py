from __future__ import annotations

import base64
import io
import ipaddress
import os
import platform
import secrets
import socket
from dataclasses import dataclass
from typing import Mapping
from urllib.parse import urlencode


DEFAULT_CAPACITOR_ORIGINS = ("capacitor://localhost", "http://localhost", "http://localhost:5173")
TRUE_VALUES = {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class MobileSettings:
    token: str | None
    host: str = "127.0.0.1"
    port: int = 7878
    unsafe_no_token: bool = False
    server_name: str = "CliDeck"
    capacitor_origins: tuple[str, ...] = DEFAULT_CAPACITOR_ORIGINS


def load_mobile_settings(environ: Mapping[str, str] | None = None) -> MobileSettings:
    env = os.environ if environ is None else environ
    token = _clean(env.get("CLIDECK_MOBILE_TOKEN"))
    host = _clean(env.get("CLIDECK_SERVER_HOST")) or "127.0.0.1"
    port = _int_or_default(env.get("CLIDECK_SERVER_PORT"), 7878)
    unsafe_no_token = (env.get("CLIDECK_UNSAFE_NO_MOBILE_TOKEN") or "").strip().casefold() in TRUE_VALUES
    server_name = _clean(env.get("CLIDECK_SERVER_NAME")) or _default_server_name()
    origins = _parse_origins(env.get("CLIDECK_MOBILE_CORS_ORIGINS"))
    return MobileSettings(
        token=token,
        host=host,
        port=port,
        unsafe_no_token=unsafe_no_token,
        server_name=server_name,
        capacitor_origins=origins,
    )


def generate_mobile_token() -> str:
    return secrets.token_urlsafe(24)


def is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    value = host.strip().strip("[]").casefold()
    if value == "localhost":
        return True
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def extract_bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, value = authorization.strip().partition(" ")
    token = value.strip()
    if scheme.casefold() != "bearer" or not token:
        return None
    return token


def validate_mobile_token(settings: MobileSettings, authorization: str | None) -> bool:
    if not settings.token:
        return settings.unsafe_no_token
    token = extract_bearer_token(authorization)
    if token is None:
        return False
    return secrets.compare_digest(token, settings.token)


def lan_ip_candidates() -> list[str]:
    candidates: set[str] = set()
    for host in {socket.gethostname(), socket.getfqdn()}:
        try:
            infos = socket.getaddrinfo(host, None, family=socket.AF_INET, type=socket.SOCK_DGRAM)
        except socket.gaierror:
            continue
        for info in infos:
            address = info[4][0]
            if _is_lan_address(address):
                candidates.add(address)
    default_route_address = _default_route_lan_address()
    if default_route_address:
        candidates.add(default_route_address)
    return _prioritize_lan_addresses(candidates, default_route_address=default_route_address)


def build_pairing_payload(settings: MobileSettings, *, host: str | None = None) -> dict[str, str | int]:
    selected_host = host or _pairing_host(settings)
    token = settings.token or ""
    query = urlencode({"host": selected_host, "port": settings.port, "token": token, "name": settings.server_name})
    uri = f"clideck://pair?{query}"
    return {
        "host": selected_host,
        "port": settings.port,
        "token": token,
        "token_preview": redact_token(token),
        "name": settings.server_name,
        "uri": uri,
    }


def qr_svg_data_uri(value: str) -> str:
    import qrcode
    import qrcode.image.svg

    image = qrcode.make(value, image_factory=qrcode.image.svg.SvgPathImage, border=2)
    stream = io.BytesIO()
    image.save(stream)
    encoded = base64.b64encode(stream.getvalue()).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"


def redact_token(value: str) -> str:
    if not value:
        return ""
    if len(value) < 9:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}"


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _int_or_default(value: str | None, default: int) -> int:
    if not value:
        return default
    try:
        parsed = int(value)
    except ValueError:
        return default
    return parsed if 1 <= parsed <= 65535 else default


def _parse_origins(value: str | None) -> tuple[str, ...]:
    if not value:
        return DEFAULT_CAPACITOR_ORIGINS
    origins = tuple(item.strip() for item in value.split(",") if item.strip())
    return origins or DEFAULT_CAPACITOR_ORIGINS


def _default_server_name() -> str:
    return platform.node() or os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME") or "CliDeck"


def _pairing_host(settings: MobileSettings) -> str:
    if settings.host not in {"0.0.0.0", "::"}:
        return settings.host
    candidates = lan_ip_candidates()
    if not candidates:
        raise RuntimeError("no LAN IP address was found for mobile pairing; pass an explicit host")
    return candidates[0]


def _default_route_lan_address() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("8.8.8.8", 80))
            address = probe.getsockname()[0]
            return address if _is_lan_address(address) else None
    except OSError:
        return None


def _prioritize_lan_addresses(
    addresses,
    *,
    default_route_address: str | None = None,
) -> list[str]:
    unique = {address for address in addresses if _is_lan_address(address)}
    return sorted(unique, key=lambda address: _lan_address_priority(address, default_route_address))


def _lan_address_priority(address: str, default_route_address: str | None) -> tuple[int, int, str]:
    if default_route_address and address == default_route_address:
        return (0, 0, address)
    return (1, _virtual_adapter_penalty(address), address)


def _virtual_adapter_penalty(address: str) -> int:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return 99
    virtual_networks = (
        ipaddress.ip_network("172.16.0.0/12"),
        ipaddress.ip_network("192.168.56.0/24"),
        ipaddress.ip_network("192.168.131.0/24"),
        ipaddress.ip_network("192.168.179.0/24"),
        ipaddress.ip_network("198.18.0.0/15"),
    )
    return 10 if any(ip in network for network in virtual_networks) else 0


def _is_lan_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    private_lan_networks = (
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("172.16.0.0/12"),
        ipaddress.ip_network("192.168.0.0/16"),
    )
    tailscale_cgnat = ipaddress.ip_network("100.64.0.0/10")
    return (
        (any(address in network for network in private_lan_networks) or address in tailscale_cgnat)
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_multicast
        and not address.is_unspecified
    )
