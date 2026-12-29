"""Prepare local-only remote access plans and verify an already configured host."""

import http.client
import os
import re
import shutil
import ssl
from pathlib import Path
from urllib.parse import urlsplit

import cloud_plan


MODES = ("local", "cloudflare-private", "cloudflare-published", "caddy", "tailscale")
HOST = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
TEAM = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
AUDIENCE = re.compile(r"[a-f0-9]{64}")
TUNNEL = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
SECURITY_KEYS = ("privateHost", "cloudflareAccess")


def hostname(value):
    if (type(value) is not str or not HOST.fullmatch(value)
            or value == "localhost.localdomain" or value.endswith(".localhost")):
        raise ValueError("Enter an exact lowercase DNS hostname")
    return value


def detect():
    config_names = ("config.yml", "config.yaml")
    directories = [Path.home() / ".cloudflared"]
    for key in ("ProgramData", "SystemRoot"):
        if os.environ.get(key):
            base = Path(os.environ[key])
            directories.append(base / ("cloudflared" if key == "ProgramData"
                                       else "System32/config/systemprofile/.cloudflared"))
    return {
        "cloudflared": bool(shutil.which("cloudflared")),
        "cloudflaredConfig": any((directory / name).is_file()
                                 for directory in directories for name in config_names),
        "caddy": bool(shutil.which("caddy")),
        "tailscale": bool(shutil.which("tailscale")),
    }


def caddy_config(host, port, private):
    bind = "    bind PRIVATE_INTERFACE_IP\n" if private else ""
    return (
        f"https://{host} {{\n{bind}"
        f"    reverse_proxy 127.0.0.1:{port} {{\n"
        f"        header_up Host {host}\n"
        "        header_up -Forwarded*\n"
        "        header_up -X-Forwarded-*\n"
        "        header_up -X-Real-IP*\n"
        "        header_up -CF-*\n"
        "    }\n"
        "}\n"
    )


def plan(cfg, port, body):
    mode = body.get("mode")
    if mode not in MODES:
        raise ValueError("Choose a remote access mode")
    previous = {key: cfg[key] for key in (*SECURITY_KEYS, "privateAccess", "browserLogin") if key in cfg}
    changes = {
        "mode": mode,
        "status": "pending",
        "set": {},
        "remove": list(SECURITY_KEYS),
        "configuration": "",
        "steps": [],
        "rollback": {
            "set": previous,
            "remove": sorted(set(SECURITY_KEYS + ("privateAccess", "browserLogin")) - previous.keys()),
            "steps": [
                "Disable only the hostname route and proxy entry configured for this plan.",
                "Restore the previous ServerByte access settings and restart ServerByte.",
            ],
        },
    }
    if mode == "local":
        changes["steps"] = ["Disable the previous hostname route before restoring loopback-only access."]
        return changes

    host = hostname(body.get("hostname"))
    changes["set"] = {"privateAccess": True, "browserLogin": True, "privateHost": host}
    changes["remove"].remove("privateHost")
    steps = ["Confirm local sign-in and test a viewer account before enabling the route."]
    changes["steps"] = steps

    if mode == "cloudflare-published":
        tunnel, team, audience = (body.get(key) for key in ("tunnel", "team", "audience"))
        for value, pattern, message in (
            (tunnel, TUNNEL, "Select or enter the existing tunnel UUID"),
            (team, TEAM, "Enter the Cloudflare Access team slug"),
            (audience, AUDIENCE, "Enter the lowercase 64-character Access audience tag"),
        ):
            if type(value) is not str or not pattern.fullmatch(value):
                raise ValueError(message)
        inventory = cloud_plan.inspect(host)
        conflicts = []
        if "tunnels" in inventory and not any(
                entry["id"] == tunnel for entry in inventory["tunnels"]):
            conflicts.append("The selected tunnel is missing from the inventory.")
        for record in inventory.get("records", []):
            if (record["name"].rstrip(".").lower() == host
                    and record["type"] in ("A", "AAAA", "CNAME")
                    and (record["type"] != "CNAME"
                         or record["content"].rstrip(".").lower() != f"{tunnel}.cfargotunnel.com")):
                conflicts.append("This hostname already resolves to a different destination.")
                break
        if any(app["domain"].rstrip(".").lower() == host and app["audience"] != audience
               for app in inventory.get("applications", [])):
            conflicts.append("An Access application for this hostname has a different audience.")
        if conflicts:
            changes.update(status="blocked", set={}, remove=[], conflicts=conflicts)
            return changes
        changes["set"]["cloudflareAccess"] = {"team": team, "audience": audience}
        changes["remove"].remove("cloudflareAccess")
        changes["configuration"] = (
            f"  - hostname: {host}\n"
            f"    service: http://127.0.0.1:{port}\n"
            "    originRequest:\n"
            f"      httpHostHeader: {host}\n"
            "      access:\n"
            "        required: true\n"
            f"        teamName: {team}\n"
            "        audTag:\n"
            f"          - {audience}\n"
        )
        changes["tunnel"] = tunnel
        steps += [
            "Confirm DNS and Access records in Cloudflare before editing the existing tunnel.",
            "Create or verify a self-hosted Access application for this exact hostname. Restrict it to approved identities and require MFA.",
            "For a locally managed tunnel, add the ingress entry before its catch-all. For a remotely managed tunnel, configure equivalent origin settings in Cloudflare.",
            f"After Access is enforced, route the hostname to the selected tunnel ({tunnel}.cfargotunnel.com).",
        ]
    elif mode == "tailscale":
        if not host.endswith(".ts.net"):
            raise ValueError("Enter the machine HTTPS hostname ending in .ts.net")
        changes["configuration"] = caddy_config(host, port, private=True)
        steps += [
            "Use a tailnet-restricted HTTPS proxy that pins Host and strips forwarding metadata.",
            "For the Caddy template, replace PRIVATE_INTERFACE_IP with this machine's Tailscale address and arrange a trusted certificate for its HTTPS hostname.",
            "Restrict the port to approved tailnet devices using grants. Keep Funnel disabled.",
        ]
    else:
        changes["configuration"] = caddy_config(host, port, private=True)
        steps += [
            "Replace PRIVATE_INTERFACE_IP with the address of the approved private interface.",
            "Set up private DNS and a certificate trusted by approved devices. Restrict the proxy port to those devices.",
        ]
        if mode == "cloudflare-private":
            steps.append("Use an existing Cloudflare One private route and a policy restricted to enrolled devices and approved identities.")
    steps += [
        "Apply the ServerByte settings and restart. Check HTTPS and sign in as viewer from an approved device.",
        "Check from an unauthorized device that the route is denied before relying on it.",
    ]
    return changes


def verify(host):
    connection = http.client.HTTPSConnection(host, 443, timeout=5, context=ssl.create_default_context())
    try:
        connection.request("GET", "/api/state", headers={"Accept": "application/json"})
        response = connection.getresponse()
        status = response.status
        location = response.getheader("Location") or ""
        redirect = urlsplit(location)
        login_redirect = (300 <= status < 400 and redirect.scheme == "https"
                          and bool(redirect.hostname) and redirect.hostname.endswith(".cloudflareaccess.com")
                          and redirect.path.startswith("/cdn-cgi/access/login"))
        denied = status in (401, 403) or login_redirect
        return {"tls": True, "reachable": True, "status": status, "denied": denied,
                "cloudflareChallenge": login_redirect}
    except (OSError, http.client.HTTPException, ValueError):
        return {"tls": False, "reachable": False, "status": None, "denied": False}
    finally:
        connection.close()


def mobile_qr(host):
    try:
        from qrcode import QRCode
    except ImportError:
        return None
    code = QRCode(border=4)
    code.add_data(f"https://{host}")
    return code.get_matrix()


def handle(station, port, body):
    if type(body) is not dict:
        raise ValueError("Remote access requests must be an object")
    action = body.get("action")
    if action == "detect":
        return {**detect(), "configuredHost": station.cfg.get("privateHost", "")}
    if action == "inspect":
        return cloud_plan.inspect(hostname(body.get("hostname")))
    if action == "plan":
        return plan(station.cfg, port, body)
    if action == "verify":
        configured = hostname(station.cfg.get("privateHost"))
        if "hostname" in body and body["hostname"] != configured:
            raise ValueError("Verification requires the currently configured private hostname")
        result = verify(configured)
        if (station.cfg.get("browserLogin") is True and station.cfg.get("privateAccess") is True
                and all(result.get(key) is True for key in ("tls", "reachable", "denied"))):
            matrix = mobile_qr(configured)
            if matrix is None:
                result["mobileQrUnavailable"] = True
            else:
                result["mobileQr"] = matrix
        return result
    raise ValueError("Choose a remote access action")
