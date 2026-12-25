#!/usr/bin/env python3
"""Expose ACPC services on vm.acm1 (DOMjudge) and vm.acm5 (Grafana, Print UI) over Tailscale.

Two exposure modes:
- Private tailnet (default): publishes via `tailscale serve` so only devices signed into
  your Tailscale tailnet can reach the services.
- Public password-protected (`--public`): publishes via `tailscale funnel` (free on
  Tailscale Personal, HTTPS ports 443/8443/10000) behind a built-in password gate so
  anyone with the link + password can connect without installing or signing into Tailscale.

Pressing Ctrl+C immediately closes all tunnels, removes every `tailscale serve`/`funnel`
rule this script created, and (in userspace mode) stops the private `tailscaled` process.

Reads host addresses from the local gitignored inventory/hosts.yml.
"""

import argparse
import asyncio
import base64
import hashlib
import hmac
import html
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.parse import parse_qs, quote, urlparse

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INVENTORY = REPO_ROOT / "inventory" / "hosts.yml"
DEFAULT_STATE_DIR = Path.home() / ".local" / "state" / "acpc-tailscale"
SYSTEM_SOCKET = Path("/var/run/tailscale/tailscaled.sock")
FUNNEL_ALLOWED_PORTS = (443, 8443, 10000)
AUTH_COOKIE_NAME = "acpc_gw_auth"
AUTH_COOKIE_MAX_AGE = 12 * 3600
LOGIN_PATH = "/__acpc_gateway_login"
LOGOUT_PATH = "/__acpc_gateway_logout"


def load_inventory_hosts(path: Path) -> tuple[dict[str, str], int]:
    """Read host -> ansible_host and ssh_port from inventory/hosts.yml without requiring PyYAML."""
    if not path.is_file():
        sys.exit(f"Inventory not found: {path}\nCopy inventory/hosts.yml.example to inventory/hosts.yml first.")
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(text) or {}
        acm = (data.get("all") or {}).get("children", {}).get("acm", {})
        ssh_port = int((acm.get("vars") or {}).get("ssh_port", 22))
        hosts = {
            name: str(info["ansible_host"])
            for name, info in (acm.get("hosts") or {}).items()
            if isinstance(info, dict) and info.get("ansible_host")
        }
        return hosts, ssh_port
    except ImportError:
        hosts: dict[str, str] = {}
        current = None
        ssh_port = 22
        for line in text.splitlines():
            m_port = re.match(r"^\s*ssh_port:\s*(\d+)\s*$", line)
            if m_port:
                ssh_port = int(m_port.group(1))
            m_host = re.match(r"^\s*(vm\.acm\d+):\s*$", line)
            if m_host:
                current = m_host.group(1)
                continue
            if current:
                m_ip = re.match(r"^\s*ansible_host:\s*(\S+)\s*$", line)
                if m_ip:
                    hosts[current] = m_ip.group(1)
                    current = None
        return hosts, ssh_port


def ts_cmd(socket_path: Path | None, *args: str) -> list[str]:
    cmd = ["tailscale"]
    if socket_path is not None:
        cmd.append(f"--socket={socket_path}")
    cmd.extend(args)
    return cmd


def sanitize_proxy_url(url: str) -> str:
    """Return proxy URL with any embedded credentials redacted for safe logging."""
    parsed = urlparse(url)
    if parsed.username or parsed.password:
        host = parsed.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        port = f":{parsed.port}" if parsed.port else ""
        return f"{parsed.scheme}://***@{host}{port}{parsed.path}"
    return url


def build_tailscaled_env(
    proxy_override: str | None,
    *,
    direct_udp: bool,
    no_proxy_hosts: list[str],
) -> tuple[dict[str, str], str | None, bool]:
    """Build environment for userspace tailscaled honoring shell proxy variables.

    Go's net/http / tshttpproxy uses HTTP_PROXY/HTTPS_PROXY (not ALL_PROXY), and
    Tailscale's magicsock uses direct UDP for peers unless TS_DEBUG_ALWAYS_USE_DERP=true.
    When any proxy is active we normalize HTTP(S)_PROXY, bypass loopback/campus targets
    via NO_PROXY, and force DERP-over-HTTPS so all Tailscale traffic traverses the proxy.
    """
    env = os.environ.copy()
    if proxy_override == "":
        for key in (
            "HTTP_PROXY",
            "http_proxy",
            "HTTPS_PROXY",
            "https_proxy",
            "ALL_PROXY",
            "all_proxy",
            "TS_DEBUG_ALWAYS_USE_DERP",
        ):
            env.pop(key, None)
        return env, None, False

    https_proxy = (
        proxy_override
        or env.get("HTTPS_PROXY")
        or env.get("https_proxy")
        or env.get("ALL_PROXY")
        or env.get("all_proxy")
        or env.get("HTTP_PROXY")
        or env.get("http_proxy")
    )
    http_proxy = (
        proxy_override
        or env.get("HTTP_PROXY")
        or env.get("http_proxy")
        or env.get("ALL_PROXY")
        or env.get("all_proxy")
        or env.get("HTTPS_PROXY")
        or env.get("https_proxy")
    )
    active_proxy = https_proxy or http_proxy
    if not active_proxy:
        return env, None, False

    if https_proxy:
        env["HTTPS_PROXY"] = https_proxy
        env["https_proxy"] = https_proxy
    if http_proxy:
        env["HTTP_PROXY"] = http_proxy
        env["http_proxy"] = http_proxy
    if proxy_override:
        env["ALL_PROXY"] = proxy_override
        env["all_proxy"] = proxy_override

    existing_no_proxy = env.get("NO_PROXY") or env.get("no_proxy") or ""
    entries: list[str] = [e.strip() for e in existing_no_proxy.split(",") if e.strip()]
    for host in ("127.0.0.1", "localhost", "::1", *no_proxy_hosts):
        if host and host not in entries:
            entries.append(host)
    merged_no_proxy = ",".join(entries)
    env["NO_PROXY"] = merged_no_proxy
    env["no_proxy"] = merged_no_proxy

    force_derp = not direct_udp
    if force_derp:
        env["TS_DEBUG_ALWAYS_USE_DERP"] = "true"
    else:
        env.pop("TS_DEBUG_ALWAYS_USE_DERP", None)
    return env, active_proxy, force_derp


def start_userspace_tailscaled(
    state_dir: Path,
    hostname: str,
    env: dict[str, str],
) -> tuple[subprocess.Popen[bytes], Path, Path]:
    """Start an unprivileged, no-TUN userspace tailscaled child process (no root, no systemd)."""
    if not shutil.which("tailscaled") or not shutil.which("tailscale"):
        sys.exit(
            "tailscale / tailscaled binaries not found.\n"
            "Install the package (no need to enable the systemd daemon):\n"
            "  sudo pacman -S tailscale"
        )
    state_dir = state_dir.resolve()
    state_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(state_dir, 0o700)
    run_dir = Path(tempfile.mkdtemp(prefix="acpc-ts-"))
    sock_path = run_dir / "tailscaled.sock"
    state_file = state_dir / "tailscaled.state"
    log_file = state_dir / "tailscaled.log"

    log_fh = open(log_file, "ab")
    proc = subprocess.Popen(
        [
            "tailscaled",
            "--tun=userspace-networking",
            f"--statedir={state_dir}",
            f"--state={state_file}",
            f"--socket={sock_path}",
            "--port=0",
        ],
        stdout=log_fh,
        stderr=log_fh,
        env=env,
        start_new_session=True,
    )
    log_fh.close()

    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            sys.exit(f"userspace tailscaled exited early (rc={proc.returncode}). See {log_file}")
        if sock_path.exists():
            r = subprocess.run(ts_cmd(sock_path, "status", "--self", "--json"), capture_output=True)
            if r.returncode in (0, 1) and r.stdout.strip().startswith(b"{"):
                break
        time.sleep(0.15)
    else:
        proc.terminate()
        sys.exit(f"Timed out waiting for userspace tailscaled socket ({sock_path}). See {log_file}")

    print(f"Starting userspace Tailscale node '{hostname}' (no system daemon, no TUN)...", flush=True)
    up = subprocess.run(ts_cmd(sock_path, "up", f"--hostname={hostname}"))
    if up.returncode != 0:
        proc.terminate()
        sys.exit("`tailscale up` failed or was cancelled.")
    return proc, sock_path, run_dir


def check_tailscale(socket_path: Path | None) -> tuple[str, str, bool]:
    """Return (dns_name, ipv4, has_https_certs) from tailscale status."""
    if not shutil.which("tailscale"):
        sys.exit(
            "tailscale CLI is not installed on this machine.\n"
            "Install without enabling a daemon: sudo pacman -S tailscale"
        )
    r = subprocess.run(ts_cmd(socket_path, "status", "--self", "--json"), capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"tailscale status failed: {r.stderr.strip() or r.stdout.strip()}")
    try:
        info = json.loads(r.stdout)
    except ValueError as e:
        sys.exit(f"Could not parse tailscale status JSON: {e}")
    if info.get("BackendState") != "Running":
        sys.exit(f"Tailscale is not running (state: {info.get('BackendState')}).")
    self_node = info.get("Self") or {}
    dns_name = str(self_node.get("DNSName") or "").rstrip(".")
    ips = [ip for ip in (self_node.get("TailscaleIPs") or []) if ":" not in ip]
    ipv4 = ips[0] if ips else ""
    has_certs = bool(info.get("CertDomains"))
    return dns_name, ipv4, has_certs


def check_tcp_reachable(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def run_tailscale_publish(
    socket_path: Path | None,
    subcommand: str,
    args: list[str],
    *,
    check: bool = True,
    interactive: bool = False,
) -> subprocess.CompletedProcess[str]:
    cmd = ts_cmd(socket_path, subcommand, *args)
    if interactive:
        r = subprocess.run(cmd, text=True)
        if check and r.returncode != 0:
            raise RuntimeError(f"`{' '.join(cmd)}` failed (rc={r.returncode}).")
        return r
    r = subprocess.run(cmd, capture_output=True, text=True)
    if check and r.returncode != 0:
        msg = (r.stderr or r.stdout).strip()
        hint = ""
        if socket_path is None and ("Access denied" in msg or "operator" in msg.lower() or "permission" in msg.lower()):
            user = os.environ.get("USER", "$USER")
            hint = f"\nHint: run with --no-daemon, or grant permission once with:\n  sudo tailscale set --operator={user}"
        raise RuntimeError(f"`{' '.join(cmd)}` failed: {msg}{hint}")
    return r


def sanitize_next_path(raw: str | None, default: str = "/") -> str:
    """Keep login redirect targets strictly relative to prevent open redirects."""
    if not raw or not raw.startswith("/") or raw.startswith("//") or "\\" in raw:
        return default
    if raw.startswith(LOGIN_PATH) or raw.startswith(LOGOUT_PATH):
        return default
    return raw


class GatewayAuth:
    """Per-run password + HMAC-signed HttpOnly cookie gate shared across all exposed ports."""

    def __init__(self, password: str) -> None:
        self.password = password
        self._secret = secrets.token_bytes(32)

    def make_token(self) -> str:
        ts = str(int(time.time()))
        sig = hmac.new(self._secret, ts.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{ts}.{sig}"

    def verify_token(self, token: str) -> bool:
        parts = token.split(".", 1)
        if len(parts) != 2:
            return False
        ts_str, sig = parts
        if not ts_str.isdigit():
            return False
        expected = hmac.new(self._secret, ts_str.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return False
        return abs(int(time.time()) - int(ts_str)) <= AUTH_COOKIE_MAX_AGE

    def verify_password(self, candidate: str) -> bool:
        return hmac.compare_digest(candidate.encode("utf-8"), self.password.encode("utf-8"))

    def verify_basic_header(self, auth_header: str) -> bool:
        if not auth_header.lower().startswith("basic "):
            return False
        try:
            decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
        except Exception:
            return False
        if ":" not in decoded:
            return False
        _, pw = decoded.split(":", 1)
        return self.verify_password(pw)

    def render_login_html(self, next_path: str, *, error: bool = False) -> bytes:
        err_html = '<div class="err">Incorrect password.</div>' if error else ""
        safe_next = html.escape(next_path, quote=True)
        return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ACPC Gateway</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin: 0; min-height: 100vh; display: grid; place-items: center;
         background: #0d1117; color: #e6edf3; font: 15px/1.5 system-ui, -apple-system, sans-serif; }}
  form {{ width: min(360px, 90vw); padding: 28px; border-radius: 12px;
         background: #161b22; border: 1px solid #30363d; box-shadow: 0 12px 36px rgba(0,0,0,.45); }}
  h1 {{ margin: 0 0 6px; font-size: 20px; }}
  p {{ margin: 0 0 18px; color: #8b949e; font-size: 13px; }}
  input[type=password] {{ width: 100%; box-sizing: border-box; padding: 10px 12px; border-radius: 8px;
         border: 1px solid #30363d; background: #0d1117; color: #e6edf3; font-size: 15px; }}
  input[type=password]:focus {{ outline: none; border-color: #58a6ff; }}
  button {{ width: 100%; margin-top: 12px; padding: 10px 14px; border: 0; border-radius: 8px;
         background: #238636; color: #fff; font-weight: 600; font-size: 15px; cursor: pointer; }}
  button:hover {{ background: #2ea043; }}
  .err {{ margin-bottom: 12px; padding: 8px 10px; border-radius: 6px;
         background: rgba(248,81,73,.15); border: 1px solid #f85149; color: #ffa198; font-size: 13px; }}
</style>
</head>
<body>
  <form method="post" action="{LOGIN_PATH}">
    <h1>ACPC Gateway</h1>
    <p>Enter the session password to access DOMjudge, Grafana, and Print UI.</p>
    {err_html}
    <input type="hidden" name="next" value="{safe_next}">
    <input type="password" name="password" placeholder="Password" autocomplete="current-password" autofocus required>
    <button type="submit">Unlock</button>
  </form>
</body>
</html>
""".encode("utf-8")


async def _read_http_head(reader: asyncio.StreamReader, max_bytes: int = 65536) -> bytes | None:
    buf = bytearray()
    while b"\r\n\r\n" not in buf:
        chunk = await reader.read(4096)
        if not chunk:
            return None
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise ValueError("HTTP header block too large")
    return bytes(buf)


def _parse_headers(raw_lines: list[bytes]) -> list[tuple[str, str]]:
    headers: list[tuple[str, str]] = []
    for raw in raw_lines:
        if b":" not in raw:
            continue
        k, v = raw.split(b":", 1)
        headers.append((k.decode("latin-1").strip(), v.decode("latin-1").strip()))
    return headers


def _extract_and_strip_auth_cookie(headers: list[tuple[str, str]]) -> tuple[str | None, list[tuple[str, str]]]:
    token: str | None = None
    cleaned: list[tuple[str, str]] = []
    for k, v in headers:
        if k.lower() != "cookie":
            cleaned.append((k, v))
            continue
        kept_parts: list[str] = []
        for part in v.split(";"):
            item = part.strip()
            if not item:
                continue
            if item.startswith(f"{AUTH_COOKIE_NAME}="):
                token = item[len(AUTH_COOKIE_NAME) + 1 :]
            else:
                kept_parts.append(item)
        if kept_parts:
            cleaned.append((k, "; ".join(kept_parts)))
    return token, cleaned


async def _read_exact_body(
    reader: asyncio.StreamReader, leftover: bytes, length: int, writer: asyncio.StreamWriter | None = None
) -> bytes:
    """Read exact HTTP body bytes (optionally streaming to writer instead of buffering)."""
    remaining = length
    collected = bytearray() if writer is None else None
    if leftover:
        take = leftover[:remaining]
        remaining -= len(take)
        if writer is not None:
            writer.write(take)
            await writer.drain()
        elif collected is not None:
            collected.extend(take)
    while remaining > 0:
        chunk = await reader.read(min(65536, remaining))
        if not chunk:
            break
        remaining -= len(chunk)
        if writer is not None:
            writer.write(chunk)
            await writer.drain()
        elif collected is not None:
            collected.extend(chunk)
    return bytes(collected) if collected is not None else b""


class _BufferedReader:
    """Wrap an asyncio.StreamReader with pre-read leftover bytes."""

    def __init__(self, reader: asyncio.StreamReader, initial: bytes) -> None:
        self._reader = reader
        self._buf = bytearray(initial)

    async def readline(self) -> bytes:
        while True:
            idx = self._buf.find(b"\n")
            if idx != -1:
                line = bytes(self._buf[: idx + 1])
                del self._buf[: idx + 1]
                return line
            chunk = await self._reader.read(4096)
            if not chunk:
                line = bytes(self._buf)
                self._buf.clear()
                return line
            self._buf.extend(chunk)

    async def readexactly(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = await self._reader.read(min(65536, n - len(self._buf)))
            if not chunk:
                break
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[: len(out)]
        return out


async def _forward_chunked_body(reader: asyncio.StreamReader, leftover: bytes, writer: asyncio.StreamWriter) -> None:
    br = _BufferedReader(reader, leftover)
    while True:
        size_line = await br.readline()
        if not size_line:
            break
        writer.write(size_line)
        size_str = size_line.split(b";", 1)[0].strip()
        chunk_size = int(size_str, 16)
        if chunk_size == 0:
            while True:
                trailer = await br.readline()
                writer.write(trailer)
                if not trailer or trailer in (b"\r\n", b"\n"):
                    break
            await writer.drain()
            break
        data = await br.readexactly(chunk_size + 2)
        writer.write(data)
        await writer.drain()


async def _send_http_response(
    writer: asyncio.StreamWriter,
    status: str,
    headers: list[tuple[str, str]],
    body: bytes = b"",
) -> None:
    lines = [f"HTTP/1.1 {status}".encode("latin-1")]
    for k, v in headers:
        lines.append(f"{k}: {v}".encode("latin-1"))
    lines.append(f"Content-Length: {len(body)}".encode("latin-1"))
    lines.append(b"Connection: close")
    writer.write(b"\r\n".join(lines) + b"\r\n\r\n" + body)
    await writer.drain()


async def start_auth_http_proxy(
    target_host: str,
    target_port: int,
    auth: GatewayAuth,
    *,
    default_path: str = "/",
    upstream_tls: bool = True,
) -> tuple[asyncio.Server, int]:
    """Run a password-gated HTTP/1.1 + WebSocket reverse proxy to an upstream service."""
    ssl_ctx: ssl.SSLContext | None = None
    if upstream_tls:
        ssl_ctx = ssl.create_default_context()
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE

    async def handle(client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter) -> None:
        up_writer: asyncio.StreamWriter | None = None
        try:
            raw_head = await asyncio.wait_for(_read_http_head(client_reader), timeout=30.0)
            if not raw_head:
                return
            sep = raw_head.index(b"\r\n\r\n")
            head_bytes = raw_head[:sep]
            leftover = raw_head[sep + 4 :]

            lines = head_bytes.split(b"\r\n")
            req_parts = lines[0].decode("latin-1").split(" ", 2)
            if len(req_parts) != 3:
                await _send_http_response(client_writer, "400 Bad Request", [("Content-Type", "text/plain")], b"Bad Request")
                return
            method, target, version = req_parts
            headers = _parse_headers(lines[1:])
            parsed_target = urlparse(target)
            path = parsed_target.path or "/"

            # Gateway login / logout endpoints.
            if path == LOGIN_PATH:
                qs = parse_qs(parsed_target.query)
                if method == "GET":
                    next_path = sanitize_next_path((qs.get("next") or [default_path])[0], default_path)
                    page = auth.render_login_html(next_path, error="err" in qs)
                    await _send_http_response(
                        client_writer,
                        "200 OK",
                        [("Content-Type", "text/html; charset=utf-8"), ("Cache-Control", "no-store")],
                        page,
                    )
                    return
                if method == "POST":
                    cl = 0
                    for k, v in headers:
                        if k.lower() == "content-length":
                            cl = min(int(v), 8192)
                            break
                    body = await _read_exact_body(client_reader, leftover, cl)
                    form = parse_qs(body.decode("utf-8", errors="replace"))
                    submitted_pw = (form.get("password") or [""])[0]
                    next_path = sanitize_next_path((form.get("next") or [default_path])[0], default_path)
                    if auth.verify_password(submitted_pw):
                        token = auth.make_token()
                        cookie = (
                            f"{AUTH_COOKIE_NAME}={token}; Path=/; HttpOnly; Secure; "
                            f"SameSite=Lax; Max-Age={AUTH_COOKIE_MAX_AGE}"
                        )
                        await _send_http_response(
                            client_writer,
                            "303 See Other",
                            [("Location", next_path), ("Set-Cookie", cookie), ("Cache-Control", "no-store")],
                        )
                    else:
                        await asyncio.sleep(0.5)
                        dest = f"{LOGIN_PATH}?err=1&next={quote(next_path, safe='/')}"
                        await _send_http_response(
                            client_writer,
                            "303 See Other",
                            [("Location", dest), ("Cache-Control", "no-store")],
                        )
                    return
                await _send_http_response(client_writer, "405 Method Not Allowed", [("Allow", "GET, POST")])
                return

            if path == LOGOUT_PATH:
                clear_cookie = f"{AUTH_COOKIE_NAME}=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0"
                await _send_http_response(
                    client_writer,
                    "303 See Other",
                    [("Location", LOGIN_PATH), ("Set-Cookie", clear_cookie), ("Cache-Control", "no-store")],
                )
                return

            # Authenticate via gateway cookie or Basic Auth fallback.
            cookie_token, cleaned_headers = _extract_and_strip_auth_cookie(headers)
            authed = bool(cookie_token and auth.verify_token(cookie_token))
            used_basic_auth = False
            if not authed:
                for k, v in cleaned_headers:
                    if k.lower() == "authorization" and auth.verify_basic_header(v):
                        authed = True
                        used_basic_auth = True
                        break

            if not authed:
                if method in ("GET", "HEAD"):
                    raw_next = default_path if (target == "/" and default_path != "/") else target
                    next_path = sanitize_next_path(raw_next, default_path)
                    dest = f"{LOGIN_PATH}?next={quote(next_path, safe='/?&=')}"
                    await _send_http_response(
                        client_writer,
                        "302 Found",
                        [("Location", dest), ("Cache-Control", "no-store")],
                    )
                else:
                    await _send_http_response(
                        client_writer,
                        "401 Unauthorized",
                        [("Content-Type", "text/plain"), ("Cache-Control", "no-store")],
                        b"Gateway authentication required.",
                    )
                return

            if method in ("GET", "HEAD") and path == "/" and default_path != "/":
                await _send_http_response(
                    client_writer,
                    "302 Found",
                    [("Location", default_path), ("Cache-Control", "no-store")],
                )
                return

            # Build upstream request headers.
            hdr_lower = {k.lower(): v for k, v in cleaned_headers}
            is_upgrade = (
                "upgrade" in hdr_lower.get("connection", "").lower()
                and bool(hdr_lower.get("upgrade"))
            )
            expect_continue = "100-continue" in hdr_lower.get("expect", "").lower()
            forwarded_host = hdr_lower.get("x-forwarded-host")
            content_length = int(hdr_lower["content-length"]) if "content-length" in hdr_lower and hdr_lower["content-length"].isdigit() else 0
            is_chunked = "chunked" in hdr_lower.get("transfer-encoding", "").lower()

            out_headers: list[tuple[str, str]] = []
            has_xfp = False
            for k, v in cleaned_headers:
                kl = k.lower()
                if used_basic_auth and kl == "authorization":
                    continue
                if kl == "expect":
                    continue
                if kl in ("proxy-connection", "keep-alive"):
                    continue
                if kl == "connection" and not is_upgrade:
                    continue
                if kl == "host" and forwarded_host:
                    out_headers.append(("Host", forwarded_host))
                    continue
                if kl == "x-forwarded-proto":
                    has_xfp = True
                    out_headers.append((k, "https"))
                    continue
                out_headers.append((k, v))
            if not has_xfp:
                out_headers.append(("X-Forwarded-Proto", "https"))
            if not is_upgrade:
                out_headers.append(("Connection", "close"))

            try:
                up_reader, up_writer = await asyncio.wait_for(
                    asyncio.open_connection(target_host, target_port, ssl=ssl_ctx), timeout=10.0
                )
            except (OSError, asyncio.TimeoutError):
                await _send_http_response(
                    client_writer,
                    "502 Bad Gateway",
                    [("Content-Type", "text/plain")],
                    b"Upstream service unreachable.",
                )
                return

            req_head = [f"{method} {target} {version}".encode("latin-1")]
            req_head.extend(f"{k}: {v}".encode("latin-1") for k, v in out_headers)
            up_writer.write(b"\r\n".join(req_head) + b"\r\n\r\n")
            await up_writer.drain()

            if expect_continue:
                client_writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
                await client_writer.drain()

            if is_upgrade:
                if leftover:
                    up_writer.write(leftover)
                    await up_writer.drain()
                t1 = asyncio.create_task(pipe(client_reader, up_writer))
                t2 = asyncio.create_task(pipe(up_reader, client_writer))
                await asyncio.gather(t1, t2, return_exceptions=True)
                return

            if is_chunked:
                await _forward_chunked_body(client_reader, leftover, up_writer)
            elif content_length > 0:
                await _read_exact_body(client_reader, leftover, content_length, writer=up_writer)

            resp_head = await asyncio.wait_for(_read_http_head(up_reader), timeout=300.0)
            if not resp_head:
                await _send_http_response(
                    client_writer,
                    "502 Bad Gateway",
                    [("Content-Type", "text/plain")],
                    b"Empty response from upstream.",
                )
                return
            rsep = resp_head.index(b"\r\n\r\n")
            rlines = resp_head[:rsep].split(b"\r\n")
            rleftover = resp_head[rsep + 4 :]

            out_resp = [rlines[0]]
            for k, v in _parse_headers(rlines[1:]):
                if k.lower() in ("connection", "keep-alive", "proxy-connection"):
                    continue
                out_resp.append(f"{k}: {v}".encode("latin-1"))
            out_resp.append(b"Connection: close")
            client_writer.write(b"\r\n".join(out_resp) + b"\r\n\r\n")
            if rleftover:
                client_writer.write(rleftover)
            await client_writer.drain()

            await pipe(up_reader, client_writer)
        except (OSError, asyncio.TimeoutError, asyncio.CancelledError, ValueError):
            pass
        finally:
            for w in (up_writer, client_writer):
                if w is not None:
                    try:
                        w.close()
                        await w.wait_closed()
                    except OSError:
                        pass

    server = await asyncio.start_server(handle, host="127.0.0.1", port=0)
    local_port = server.sockets[0].getsockname()[1]
    return server, local_port


async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    except (OSError, asyncio.CancelledError):
        pass
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except OSError:
            pass


async def start_tcp_relay(target_host: str, target_port: int) -> tuple[asyncio.Server, int]:
    async def handle(client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter) -> None:
        try:
            up_reader, up_writer = await asyncio.wait_for(
                asyncio.open_connection(target_host, target_port), timeout=10.0
            )
        except (OSError, asyncio.TimeoutError):
            client_writer.close()
            return
        t1 = asyncio.create_task(pipe(client_reader, up_writer))
        t2 = asyncio.create_task(pipe(up_reader, client_writer))
        await asyncio.gather(t1, t2, return_exceptions=True)

    server = await asyncio.start_server(handle, host="127.0.0.1", port=0)
    local_port = server.sockets[0].getsockname()[1]
    return server, local_port


async def serve_all(args: argparse.Namespace) -> int:
    hosts, ssh_port = load_inventory_hosts(args.inventory)
    acm1 = hosts.get("vm.acm1")
    acm5 = hosts.get("vm.acm5")
    if not acm1 or not acm5:
        sys.exit(f"Missing vm.acm1 or vm.acm5 in {args.inventory}")

    is_public = args.public
    if is_public and args.ssh:
        sys.exit("--ssh cannot be combined with --public (never expose raw SSH on the public internet).")
    if is_public and args.tcp:
        sys.exit("--tcp cannot be combined with --public (Funnel requires HTTPS so the gateway password gate can protect HTTP traffic).")

    domjudge_port = args.domjudge_port
    grafana_port = args.grafana_port if args.grafana_port is not None else (8443 if is_public else 3000)
    print_port = args.print_port if args.print_port is not None else (10000 if is_public else 8631)

    if is_public:
        chosen_ports = [domjudge_port, grafana_port, print_port]
        bad_ports = [p for p in chosen_ports if p not in FUNNEL_ALLOWED_PORTS]
        if bad_ports:
            sys.exit(
                f"Tailscale Funnel only supports ports {FUNNEL_ALLOWED_PORTS}; invalid port(s): {bad_ports}."
            )
        if len(set(chosen_ports)) != len(chosen_ports):
            sys.exit(f"Funnel ports must be distinct (got {chosen_ports}).")

    gateway_password = args.password or os.environ.get("ACPC_GATEWAY_PASSWORD")
    generated_password = False
    if is_public and not gateway_password:
        gateway_password = secrets.token_urlsafe(12)
        generated_password = True
    auth: GatewayAuth | None = GatewayAuth(gateway_password) if gateway_password else None

    services: list[tuple[str, str, int, int, str, str]] = [
        ("DOMjudge (vm.acm1)", acm1, 443, domjudge_port, "tcp" if args.tcp else "https", "/"),
        ("Grafana  (vm.acm5)", acm5, 3000, grafana_port, "tcp" if args.tcp else "https", "/"),
        ("Print UI (vm.acm5)", acm5, 8631, print_port, "tcp" if args.tcp else "https", "/print"),
    ]
    if args.ssh:
        services.extend([
            ("SSH      (vm.acm1)", acm1, ssh_port, args.acm1_ssh_port, "tcp", ""),
            ("SSH      (vm.acm5)", acm5, ssh_port, args.acm5_ssh_port, "tcp", ""),
        ])

    ts_subcmd = "funnel" if is_public else "serve"
    use_userspace = args.no_daemon or (not args.use_system_daemon and not SYSTEM_SOCKET.exists())
    proxy_override = "" if args.no_proxy else args.proxy
    ts_env, active_proxy, force_derp = build_tailscaled_env(
        proxy_override,
        direct_udp=args.direct_udp,
        no_proxy_hosts=[acm1, acm5],
    )

    if active_proxy:
        parsed_proxy = urlparse(active_proxy)
        proxy_desc = sanitize_proxy_url(active_proxy)
        if parsed_proxy.hostname and parsed_proxy.port and not check_tcp_reachable(parsed_proxy.hostname, parsed_proxy.port):
            print(f"Warning: proxy {proxy_desc} is not reachable on TCP.", file=sys.stderr)
    else:
        proxy_desc = None

    if args.dry_run:
        mode_desc = "userspace tailscaled (no systemd daemon)" if use_userspace else "system tailscaled daemon"
        vis_desc = "PUBLIC via Tailscale Funnel + password gate" if is_public else (
            "private tailnet via tailscale serve + password gate" if auth else "private tailnet via tailscale serve"
        )
        print(f"Dry run ({mode_desc}; {vis_desc}) — services that would be exposed:")
        if proxy_desc:
            derp_note = " + TS_DEBUG_ALWAYS_USE_DERP=true (all peer/DERP traffic via proxy)" if force_derp else " (direct UDP allowed)"
            print(f"  Proxy: {proxy_desc}{derp_note}")
            print(f"  NO_PROXY: {ts_env.get('NO_PROXY', '')}")
        else:
            print("  Proxy: none (direct)")
        for label, host, port, ts_port, mode, path_hint in services:
            reachable = "ok" if check_tcp_reachable(host, port) else "UNREACHABLE"
            print(f"  {label}: {host}:{port} [{reachable}] -> tailscale {ts_subcmd} --{mode}={ts_port} {path_hint}")
        return 0

    if not use_userspace and proxy_desc:
        print(
            f"Warning: shell proxy ({proxy_desc}) is set, but the system tailscaled daemon does not inherit\n"
            "shell environment variables. Re-run with --no-daemon to route Tailscale traffic through your proxy.",
            file=sys.stderr,
        )

    ts_proc: subprocess.Popen[bytes] | None = None
    sock_path: Path | None = None
    run_dir: Path | None = None
    relays: list[asyncio.Server] = []
    published: list[tuple[str, str, int]] = []
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)

    try:
        if use_userspace:
            if proxy_desc:
                derp_note = " (DERP-only via proxy; direct UDP disabled)" if force_derp else " (controlplane/DERP via proxy; direct UDP enabled)"
                print(f"Routing Tailscale traffic through proxy {proxy_desc}{derp_note}.", flush=True)
            ts_proc, sock_path, run_dir = start_userspace_tailscaled(args.state_dir, args.hostname, ts_env)

        dns_name, ipv4, has_certs = check_tailscale(sock_path)
        if is_public and not has_certs:
            raise RuntimeError(
                "Tailscale HTTPS Certificates are not enabled on this tailnet (required for --public Funnel).\n"
                "Enable MagicDNS + HTTPS Certificates once (free) at:\n"
                "  https://login.tailscale.com/admin/dns\n"
                "Then re-run this script."
            )
        if not is_public and not args.tcp and not has_certs:
            if auth is not None:
                raise RuntimeError(
                    "Tailscale HTTPS Certificates are required when using --password.\n"
                    "Enable HTTPS Certificates at https://login.tailscale.com/admin/dns or omit --password."
                )
            print("Note: Tailscale HTTPS certificates are not enabled on this tailnet; falling back to --tcp passthrough.")
            services = [(l, h, p, tp, "tcp", ph) for (l, h, p, tp, _, ph) in services]

        unreachable = [f"{l} ({h}:{p})" for (l, h, p, _, _, _) in services if not check_tcp_reachable(h, p)]
        if unreachable:
            print("Warning: could not reach from this machine (check campus network):", file=sys.stderr)
            for u in unreachable:
                print(f"  - {u}", file=sys.stderr)

        display_host = dns_name or ipv4 or "<tailscale-host>"
        urls: list[tuple[str, str]] = []
        for label, target_host, target_port, ts_port, mode, path_hint in services:
            if mode == "https" and auth is not None:
                srv, local_port = await start_auth_http_proxy(
                    target_host, target_port, auth, default_path=path_hint or "/"
                )
                relays.append(srv)
                publish_args = ["--bg"]
                if is_public:
                    publish_args.append("--yes")
                publish_args.extend([f"--https={ts_port}", f"http://127.0.0.1:{local_port}"])
                run_tailscale_publish(sock_path, ts_subcmd, publish_args, interactive=is_public)
                published.append((ts_subcmd, "https", ts_port))
                port_suffix = "" if ts_port == 443 else f":{ts_port}"
                urls.append((label, f"https://{display_host}{port_suffix}{path_hint}"))
            elif mode == "https":
                srv, local_port = await start_tcp_relay(target_host, target_port)
                relays.append(srv)
                run_tailscale_publish(
                    sock_path,
                    ts_subcmd,
                    ["--bg", f"--https={ts_port}", f"https+insecure://127.0.0.1:{local_port}"],
                )
                published.append((ts_subcmd, "https", ts_port))
                port_suffix = "" if ts_port == 443 else f":{ts_port}"
                urls.append((label, f"https://{display_host}{port_suffix}{path_hint}"))
            else:
                srv, local_port = await start_tcp_relay(target_host, target_port)
                relays.append(srv)
                run_tailscale_publish(
                    sock_path,
                    ts_subcmd,
                    ["--bg", f"--tcp={ts_port}", f"tcp://127.0.0.1:{local_port}"],
                )
                published.append((ts_subcmd, "tcp", ts_port))
                if path_hint:
                    urls.append((label, f"https://{display_host}:{ts_port}{path_hint}  (ACPC TLS passthrough)"))
                else:
                    urls.append((label, f"tcp://{display_host}:{ts_port}"))

        if is_public:
            print("\nExposing ACPC services PUBLICLY via Tailscale Funnel (password-protected):\n")
        else:
            print("\nExposing ACPC services on your private Tailscale tailnet:\n")
        for label, url in urls:
            print(f"  {label}  ->  {url}")
        if auth is not None:
            pw_source = " (auto-generated for this session)" if generated_password else ""
            print(f"\n  Gateway password{pw_source}: {auth.password}")
            print("  Sign in once in your browser to unlock all three links (no Tailscale needed on the other end).")

        print("\nPress Ctrl+C to stop forwarding and tear everything down.", flush=True)
        await stop_event.wait()
    except Exception as exc:
        print(f"\nError: {exc}", file=sys.stderr)
        return 1
    finally:
        if published or relays or ts_proc is not None:
            print("\nShutting down Tailscale exposure...", flush=True)
        for subcmd, mode, ts_port in reversed(published):
            run_tailscale_publish(sock_path, subcmd, [f"--{mode}={ts_port}", "off"], check=False)
        for srv in relays:
            srv.close()
        for srv in relays:
            await srv.wait_closed()
        if ts_proc is not None:
            if sock_path is not None and sock_path.exists():
                subprocess.run(ts_cmd(sock_path, "down"), capture_output=True, timeout=5)
            ts_proc.terminate()
            try:
                ts_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                ts_proc.kill()
        if run_dir is not None:
            shutil.rmtree(run_dir, ignore_errors=True)
        if published or relays or ts_proc is not None:
            print("Done — all exposed endpoints removed and Tailscale stopped.", flush=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inventory", type=Path, default=DEFAULT_INVENTORY, help="Path to Ansible inventory/hosts.yml")
    ap.add_argument("--public", action="store_true",
                    help="Expose publicly via Tailscale Funnel (ports 443/8443/10000) behind a password gate (no Tailscale needed on clients)")
    ap.add_argument("--password", default=None,
                    help="Gateway password (or set ACPC_GATEWAY_PASSWORD). In --public mode, auto-generated if omitted.")
    ap.add_argument("--no-daemon", action="store_true",
                    help="Run a private unprivileged userspace tailscaled child process (auto-selected when system tailscaled is not running)")
    ap.add_argument("--use-system-daemon", action="store_true",
                    help="Require the system tailscaled service instead of starting a userspace child process")
    ap.add_argument("--hostname", default="acpc-gateway", help="Tailscale node name in userspace mode (default: acpc-gateway)")
    ap.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR,
                    help=f"Userspace Tailscale state dir (default: {DEFAULT_STATE_DIR})")
    ap.add_argument("--domjudge-port", type=int, default=443, help="Tailscale port for DOMjudge (default: 443)")
    ap.add_argument("--grafana-port", type=int, default=None,
                    help="Tailscale port for Grafana (default: 8443 with --public, 3000 otherwise)")
    ap.add_argument("--print-port", type=int, default=None,
                    help="Tailscale port for Print UI (default: 10000 with --public, 8631 otherwise)")
    ap.add_argument("--tcp", action="store_true", help="Use raw TCP passthrough instead of Tailscale HTTPS termination (private mode only)")
    ap.add_argument("--ssh", action="store_true", help="Also forward SSH to vm.acm1 (2221) and vm.acm5 (2225) (private mode only)")
    ap.add_argument("--acm1-ssh-port", type=int, default=2221, help="Tailscale TCP port for vm.acm1 SSH with --ssh")
    ap.add_argument("--acm5-ssh-port", type=int, default=2225, help="Tailscale TCP port for vm.acm5 SSH with --ssh")
    ap.add_argument("--proxy", default=None,
                    help="Override proxy URL for Tailscale traffic (default: inherit HTTPS_PROXY/HTTP_PROXY/ALL_PROXY)")
    ap.add_argument("--no-proxy", action="store_true",
                    help="Ignore shell proxy environment variables and connect directly")
    ap.add_argument("--direct-udp", action="store_true",
                    help="Allow direct UDP peer connections even when a proxy is configured (by default DERP-over-HTTPS is forced so all traffic traverses the proxy)")
    ap.add_argument("--dry-run", action="store_true", help="Check inventory and campus reachability without calling tailscale")
    args = ap.parse_args()
    return asyncio.run(serve_all(args))


if __name__ == "__main__":
    sys.exit(main())
