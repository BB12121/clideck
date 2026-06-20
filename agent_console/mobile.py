from __future__ import annotations

import base64
import io
import ipaddress
import hashlib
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
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("8.8.8.8", 80))
            address = probe.getsockname()[0]
            if _is_lan_address(address):
                candidates.add(address)
    except OSError:
        pass
    return sorted(candidates)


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
    try:
        import qrcode
        import qrcode.image.svg

        image = qrcode.make(value, image_factory=qrcode.image.svg.SvgPathImage, border=2)
        stream = io.BytesIO()
        image.save(stream)
        encoded = base64.b64encode(stream.getvalue()).decode("ascii")
        return f"data:image/svg+xml;base64,{encoded}"
    except ModuleNotFoundError:
        return _fallback_qr_svg_data_uri(value)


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
    return candidates[0] if candidates else "127.0.0.1"


def _is_lan_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return (
        address.is_private
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_multicast
        and not address.is_unspecified
    )


def _fallback_qr_svg_data_uri(value: str) -> str:
    digest = hashlib.sha256(value.encode("utf-8")).digest()
    size = 21
    cell = 10
    margin = 2
    dim = (size + margin * 2) * cell
    squares: list[str] = []

    def bit_at(index: int) -> bool:
        byte = digest[index % len(digest)]
        return bool(byte & (1 << (index % 8)))

    for row in range(size):
        for col in range(size):
            in_finder = (
                (row < 7 and col < 7)
                or (row < 7 and col >= size - 7)
                or (row >= size - 7 and col < 7)
            )
            dark = in_finder or bit_at(row * size + col)
            if dark:
                x = (col + margin) * cell
                y = (row + margin) * cell
                squares.append(f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" fill="#111827"/>')

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{dim}" height="{dim}" shape-rendering="crispEdges">'
        f'<rect width="100%" height="100%" fill="#ffffff"/>'
        f'<rect x="{margin * cell}" y="{margin * cell}" width="{size * cell}" height="{size * cell}" fill="#ffffff" stroke="#111827" stroke-width="2"/>'
        + "".join(squares)
        + "</svg>"
    )
    encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"
