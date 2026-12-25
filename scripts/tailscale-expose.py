#!/usr/bin/env python3
"""Expose ACPC services on vm.acm1 (DOMjudge) and vm.acm5 (Grafana, Print UI) over Tailscale.

Runs a local loopback TCP relay on this machine and publishes it to your private Tailscale
tailnet via `tailscale serve`. Pressing Ctrl+C immediately closes all tunnels, removes
every `tailscale serve` rule this script created, and (in --no-daemon mode) stops the
private userspace `tailscaled` process so nothing stays running in the background.

Reads host addresses from the local gitignored inventory/hosts.yml.
"""

import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INVENTORY = REPO_ROOT / "inventory" / "hosts.yml"
DEFAULT_STATE_DIR = Path.home() / ".local" / "state" / "acpc-tailscale"
SYSTEM_SOCKET = Path("/var/run/tailscale/tailscaled.sock")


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


def run_tailscale_serve(
    socket_path: Path | None, args: list[str], *, check: bool = True
) -> subprocess.CompletedProcess[str]:
    cmd = ts_cmd(socket_path, "serve", *args)
    r = subprocess.run(cmd, capture_output=True, text=True)
    if check and r.returncode != 0:
        msg = (r.stderr or r.stdout).strip()
        hint = ""
        if socket_path is None and ("Access denied" in msg or "operator" in msg.lower() or "permission" in msg.lower()):
            user = os.environ.get("USER", "$USER")
            hint = f"\nHint: run with --no-daemon, or grant permission once with:\n  sudo tailscale set --operator={user}"
        raise RuntimeError(f"`{' '.join(cmd)}` failed: {msg}{hint}")
    return r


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

    services: list[tuple[str, str, int, int, str, str]] = [
        ("DOMjudge (vm.acm1)", acm1, 443, args.domjudge_port, "tcp" if args.tcp else "https", "/"),
        ("Grafana  (vm.acm5)", acm5, 3000, args.grafana_port, "tcp" if args.tcp else "https", "/"),
        ("Print UI (vm.acm5)", acm5, 8631, args.print_port, "tcp" if args.tcp else "https", "/print"),
    ]
    if args.ssh:
        services.extend([
            ("SSH      (vm.acm1)", acm1, ssh_port, args.acm1_ssh_port, "tcp", ""),
            ("SSH      (vm.acm5)", acm5, ssh_port, args.acm5_ssh_port, "tcp", ""),
        ])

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
        print(f"Dry run ({mode_desc}) — services that would be exposed over Tailscale:")
        if proxy_desc:
            derp_note = " + TS_DEBUG_ALWAYS_USE_DERP=true (all peer/DERP traffic via proxy)" if force_derp else " (direct UDP allowed)"
            print(f"  Proxy: {proxy_desc}{derp_note}")
            print(f"  NO_PROXY: {ts_env.get('NO_PROXY', '')}")
        else:
            print("  Proxy: none (direct)")
        for label, host, port, ts_port, mode, path_hint in services:
            reachable = "ok" if check_tcp_reachable(host, port) else "UNREACHABLE"
            print(f"  {label}: {host}:{port} [{reachable}] -> tailscale --{mode}={ts_port} {path_hint}")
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
    published: list[tuple[str, int]] = []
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
        if not args.tcp and not has_certs:
            print("Note: Tailscale HTTPS certificates are not enabled on this tailnet; falling back to --tcp passthrough.")
            services = [(l, h, p, tp, "tcp", ph) for (l, h, p, tp, _, ph) in services]

        unreachable = [f"{l} ({h}:{p})" for (l, h, p, _, _, _) in services if not check_tcp_reachable(h, p)]
        if unreachable:
            print("Warning: could not reach from this machine (check campus network):", file=sys.stderr)
            for u in unreachable:
                print(f"  - {u}", file=sys.stderr)

        display_host = dns_name or ipv4 or "<tailscale-host>"
        print("\nExposing ACPC services on your private Tailscale tailnet:\n")
        for label, target_host, target_port, ts_port, mode, path_hint in services:
            srv, local_port = await start_tcp_relay(target_host, target_port)
            relays.append(srv)
            if mode == "https":
                run_tailscale_serve(sock_path, ["--bg", f"--https={ts_port}", f"https+insecure://127.0.0.1:{local_port}"])
                published.append(("https", ts_port))
                port_suffix = "" if ts_port == 443 else f":{ts_port}"
                print(f"  {label}  ->  https://{display_host}{port_suffix}{path_hint}")
            else:
                run_tailscale_serve(sock_path, ["--bg", f"--tcp={ts_port}", f"tcp://127.0.0.1:{local_port}"])
                published.append(("tcp", ts_port))
                if path_hint:
                    print(f"  {label}  ->  https://{display_host}:{ts_port}{path_hint}  (ACPC TLS passthrough)")
                else:
                    print(f"  {label}  ->  tcp://{display_host}:{ts_port}")

        print("\nPress Ctrl+C to stop forwarding and tear everything down.", flush=True)
        await stop_event.wait()
    except Exception as exc:
        print(f"\nError: {exc}", file=sys.stderr)
        return 1
    finally:
        if published or relays or ts_proc is not None:
            print("\nShutting down Tailscale exposure...", flush=True)
        for mode, ts_port in reversed(published):
            run_tailscale_serve(sock_path, [f"--{mode}={ts_port}", "off"], check=False)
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
    ap.add_argument("--no-daemon", action="store_true",
                    help="Run a private unprivileged userspace tailscaled child process (auto-selected when system tailscaled is not running)")
    ap.add_argument("--use-system-daemon", action="store_true",
                    help="Require the system tailscaled service instead of starting a userspace child process")
    ap.add_argument("--hostname", default="acpc-gateway", help="Tailscale node name in userspace mode (default: acpc-gateway)")
    ap.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR,
                    help=f"Userspace Tailscale state dir (default: {DEFAULT_STATE_DIR})")
    ap.add_argument("--domjudge-port", type=int, default=443, help="Tailscale port for DOMjudge (default: 443)")
    ap.add_argument("--grafana-port", type=int, default=3000, help="Tailscale port for Grafana (default: 3000)")
    ap.add_argument("--print-port", type=int, default=8631, help="Tailscale port for Print UI (default: 8631)")
    ap.add_argument("--tcp", action="store_true", help="Use raw TCP passthrough instead of Tailscale HTTPS termination")
    ap.add_argument("--ssh", action="store_true", help="Also forward SSH to vm.acm1 (2221) and vm.acm5 (2225)")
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
