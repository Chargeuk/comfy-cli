"""Shared network-target helpers for CQL loaders."""

from __future__ import annotations

import ipaddress
import os

__all__ = ["is_configured_lan_target", "is_loopback_host", "uses_exact_workflow_schemas"]


def is_loopback_host(hostname: str) -> bool:
    """True if *hostname* refers to a loopback interface.

    Expects an already-parsed hostname (e.g. ``urllib.parse.urlsplit(url).hostname``,
    which strips IPv6 brackets). Matches the literal name ``localhost`` and any
    address ``ipaddress`` classifies as loopback (127.0.0.0/8, ::1). Used to refuse
    SSRF fetches to non-loopback targets in local mode.

    NOTE: this deliberately includes the ipaddress fallback, so it must NOT be used
    for the require-HTTPS gates in comfy_client._assert_safe_url or
    oauth._assert_https_or_loopback — those need exact-literal membership.
    """
    h = (hostname or "").strip().lower()
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def is_configured_lan_target(host: str, port: int) -> bool:
    """Allow only the configured non-loopback host and its effective port."""
    from comfy_cli.local_address import DEFAULT_PORT, ENV_LOCAL_URL, parse_local_url

    try:
        configured_host, configured_port = parse_local_url(os.environ.get(ENV_LOCAL_URL, ""))
        # Run and validate pass bracketed IPv6 literals for HTTP URL construction.
        if host.startswith("[") and host.endswith("]"):
            host = host[1:-1]
        return (
            not is_loopback_host(host)
            and host.lower() == configured_host.lower()
            and port == (configured_port or DEFAULT_PORT)
        )
    except (ValueError, AttributeError):
        return False


def uses_exact_workflow_schemas(host: str, port: int) -> bool:
    """Select per-class workflow metadata for the configured LAN or opted-in relay."""
    if is_configured_lan_target(host, port):
        return True
    if os.environ.get("COMFY_EXACT_WORKFLOW_SCHEMAS") != "1" or os.environ.get("COMFY_OBJECT_INFO_FILE"):
        return False

    from comfy_cli.local_address import ENV_LOCAL_URL, parse_local_url

    # A relay on loopback can front a large remote catalog. Require the exact
    # configured loopback authority so other local servers keep their usual loader.
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not is_loopback_host(host):
        return False
    try:
        configured_host, configured_port = parse_local_url(os.environ.get(ENV_LOCAL_URL, ""))
    except ValueError:
        return False
    return host.lower() == configured_host.lower() and port == configured_port
