import asyncio
import base64
import importlib.util
from pathlib import Path
import unittest

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "tailscale-expose.py"
SPEC = importlib.util.spec_from_file_location("tailscale_expose", SCRIPT_PATH)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


async def send_raw_http(port: int, payload: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(payload)
    await writer.drain()
    data = await reader.read()
    writer.close()
    await writer.wait_closed()
    return data


class TailscaleExposeTest(unittest.TestCase):
    def test_sanitize_next_path(self) -> None:
        self.assertEqual(MOD.sanitize_next_path("/print?x=1"), "/print?x=1")
        self.assertEqual(MOD.sanitize_next_path("//evil.example/a"), "/")
        self.assertEqual(MOD.sanitize_next_path("https://evil.example/"), "/")
        self.assertEqual(MOD.sanitize_next_path(r"/\evil"), "/")
        self.assertEqual(MOD.sanitize_next_path("/__acpc_gateway_login"), "/")
        self.assertEqual(MOD.sanitize_next_path("", "/print"), "/print")

    def test_proxy_env_normalization(self) -> None:
        old = {k: MOD.os.environ.get(k) for k in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy")}
        try:
            for k in old:
                MOD.os.environ.pop(k, None)
            MOD.os.environ["ALL_PROXY"] = "http://127.0.0.1:10808"
            env, proxy, force_derp = MOD.build_tailscaled_env(None, direct_udp=False, no_proxy_hosts=["10.0.0.1"])
            self.assertEqual(proxy, "http://127.0.0.1:10808")
            self.assertTrue(force_derp)
            self.assertEqual(env["HTTPS_PROXY"], "http://127.0.0.1:10808")
            self.assertEqual(env["HTTP_PROXY"], "http://127.0.0.1:10808")
            self.assertEqual(env["TS_DEBUG_ALWAYS_USE_DERP"], "true")
            self.assertIn("127.0.0.1", env["NO_PROXY"])
            self.assertIn("10.0.0.1", env["NO_PROXY"])

            env_no, proxy_no, derp_no = MOD.build_tailscaled_env("", direct_udp=False, no_proxy_hosts=[])
            self.assertIsNone(proxy_no)
            self.assertFalse(derp_no)
            self.assertNotIn("HTTPS_PROXY", env_no)
            self.assertNotIn("TS_DEBUG_ALWAYS_USE_DERP", env_no)
        finally:
            for k, v in old.items():
                if v is None:
                    MOD.os.environ.pop(k, None)
                else:
                    MOD.os.environ[k] = v

    def test_auth_proxy_flow_and_forwarding(self) -> None:
        async def run() -> None:
            received: list[dict[str, object]] = []

            async def upstream_handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
                raw = await MOD._read_http_head(reader)
                assert raw is not None
                sep = raw.index(b"\r\n\r\n")
                head = raw[:sep].split(b"\r\n")
                leftover = raw[sep + 4 :]
                method, target, _ = head[0].decode("latin-1").split(" ", 2)
                hdrs = {k.lower(): v for k, v in MOD._parse_headers(head[1:])}

                if hdrs.get("upgrade", "").lower() == "websocket":
                    writer.write(
                        b"HTTP/1.1 101 Switching Protocols\r\n"
                        b"Upgrade: websocket\r\n"
                        b"Connection: Upgrade\r\n\r\n"
                    )
                    await writer.drain()
                    ping = await reader.read(64)
                    writer.write(b"ECHO:" + ping)
                    await writer.drain()
                    writer.close()
                    await writer.wait_closed()
                    return

                body = b""
                if "chunked" in hdrs.get("transfer-encoding", "").lower():
                    br = MOD._BufferedReader(reader, leftover)
                    buf = bytearray()
                    while True:
                        sz_line = await br.readline()
                        sz = int(sz_line.strip(), 16)
                        if sz == 0:
                            await br.readline()
                            break
                        chunk = await br.readexactly(sz + 2)
                        buf.extend(chunk[:-2])
                    body = bytes(buf)
                elif "content-length" in hdrs:
                    body = await MOD._read_exact_body(reader, leftover, int(hdrs["content-length"]))

                received.append({"method": method, "target": target, "headers": hdrs, "body": body})
                resp_body = b"upstream-ok:" + body
                writer.write(
                    b"HTTP/1.1 200 OK\r\n"
                    b"Content-Type: text/plain\r\n"
                    + f"Content-Length: {len(resp_body)}\r\n".encode("ascii")
                    + b"Connection: close\r\n\r\n"
                    + resp_body
                )
                await writer.drain()
                writer.close()
                await writer.wait_closed()

            upstream = await asyncio.start_server(upstream_handler, "127.0.0.1", 0)
            up_port = upstream.sockets[0].getsockname()[1]

            auth = MOD.GatewayAuth("s3cret-pass")
            proxy, proxy_port = await MOD.start_auth_http_proxy(
                "127.0.0.1", up_port, auth, default_path="/print", upstream_tls=False
            )
            try:
                # 1. Unauthenticated GET redirects to login page.
                r1 = await send_raw_http(
                    proxy_port,
                    b"GET /print?tab=1 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n",
                )
                self.assertIn(b"HTTP/1.1 302 Found", r1)
                self.assertIn(b"Location: /__acpc_gateway_login?next=/print?tab=1", r1)

                # 2. Unauthenticated POST returns 401.
                r2 = await send_raw_http(
                    proxy_port,
                    b"POST /print HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 4\r\n\r\ntest",
                )
                self.assertIn(b"HTTP/1.1 401 Unauthorized", r2)

                # 3. Login POST with right password returns 303 + HttpOnly Secure cookie.
                form = b"password=s3cret-pass&next=%2Fprint"
                r3 = await send_raw_http(
                    proxy_port,
                    b"POST /__acpc_gateway_login HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                    b"Content-Type: application/x-www-form-urlencoded\r\n"
                    + f"Content-Length: {len(form)}\r\n\r\n".encode("ascii")
                    + form,
                )
                self.assertIn(b"HTTP/1.1 303 See Other", r3)
                self.assertIn(b"Location: /print\r\n", r3)
                self.assertIn(b"HttpOnly; Secure; SameSite=Lax", r3)
                cookie_val = ""
                for line in r3.split(b"\r\n"):
                    if line.lower().startswith(b"set-cookie: acpc_gw_auth="):
                        cookie_val = line.split(b"=", 1)[1].split(b";", 1)[0].decode("ascii")
                self.assertTrue(cookie_val)

                # 4. Authenticated GET forwards upstream cookie, strips gateway cookie, rewrites Host.
                r4 = await send_raw_http(
                    proxy_port,
                    b"GET /print HTTP/1.1\r\n"
                    b"Host: 127.0.0.1:9999\r\n"
                    b"X-Forwarded-Host: acpc-gateway.example.ts.net:10000\r\n"
                    + f"Cookie: acpc_gw_auth={cookie_val}; PHPSESSID=xyz123\r\n\r\n".encode("ascii"),
                )
                self.assertIn(b"HTTP/1.1 200 OK", r4)
                self.assertTrue(r4.endswith(b"upstream-ok:"))
                self.assertEqual(received[-1]["headers"]["host"], "acpc-gateway.example.ts.net:10000")
                self.assertEqual(received[-1]["headers"]["cookie"], "PHPSESSID=xyz123")
                self.assertEqual(received[-1]["headers"]["x-forwarded-proto"], "https")

                # 5. Authenticated POST with chunked encoding forwards body cleanly.
                r5 = await send_raw_http(
                    proxy_port,
                    b"POST /submit HTTP/1.1\r\n"
                    b"Host: acpc-gateway.example.ts.net\r\n"
                    b"Transfer-Encoding: chunked\r\n"
                    + f"Cookie: acpc_gw_auth={cookie_val}\r\n\r\n".encode("ascii")
                    + b"5\r\nhello\r\n6\r\n world\r\n0\r\n\r\n",
                )
                self.assertIn(b"HTTP/1.1 200 OK", r5)
                self.assertTrue(r5.endswith(b"upstream-ok:hello world"))

                # 6. Basic Auth fallback works and strips gateway Authorization header.
                b64 = base64.b64encode(b"acpc:s3cret-pass").decode("ascii")
                r6 = await send_raw_http(
                    proxy_port,
                    b"GET /api/health HTTP/1.1\r\n"
                    b"Host: acpc-gateway.example.ts.net:8443\r\n"
                    + f"Authorization: Basic {b64}\r\n\r\n".encode("ascii"),
                )
                self.assertIn(b"HTTP/1.1 200 OK", r6)
                self.assertNotIn("authorization", received[-1]["headers"])

                # 7. WebSocket upgrade tunnels bidirectionally when authenticated.
                ws_reader, ws_writer = await asyncio.open_connection("127.0.0.1", proxy_port)
                ws_writer.write(
                    b"GET /api/live/ws HTTP/1.1\r\n"
                    b"Host: acpc-gateway.example.ts.net:8443\r\n"
                    b"Connection: Upgrade\r\n"
                    b"Upgrade: websocket\r\n"
                    + f"Cookie: acpc_gw_auth={cookie_val}\r\n\r\n".encode("ascii")
                )
                await ws_writer.drain()
                resp_101 = await MOD._read_http_head(ws_reader)
                assert resp_101 is not None
                self.assertIn(b"101 Switching Protocols", resp_101)
                ws_writer.write(b"ping-frame")
                await ws_writer.drain()
                echoed = await ws_reader.read(64)
                self.assertEqual(echoed, b"ECHO:ping-frame")
                ws_writer.close()
                await ws_writer.wait_closed()
            finally:
                proxy.close()
                await proxy.wait_closed()
                upstream.close()
                await upstream.wait_closed()

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
