"""acpc-api (role acpc_api): authentication, records, idempotency, and acpc-pcs on what it wrote. Also the
contestant image's acpc-record against it, when that repository is next to this one. Plain HTTP here (the
server wraps the same handler in TLS); bcrypt is stubbed when the controller's Python lacks it."""
import base64, hashlib, hmac, importlib.machinery, importlib.util, json, os, shutil, subprocess, sys, tempfile
import threading, types, unittest, urllib.error, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / "roles/acpc_api/files"
IMAGE_RECORD = Path(os.environ.get("ACPC_IMAGE_DIR") or ROOT.parent / "icpc-image") / "ansible/roles/acpc/files/acpc-record"
PC_KEY = "k" * 40
TEAMS = {"team01": {"name": "team01", "uid": 2001, "location": "Room 2 / Seat 14"},
         "team02": {"name": "team02", "uid": 2002, "location": ""}}
TOKENS = {"team01": hmac.new(b'p"w\\1 x', b"acpc-server-auth", hashlib.sha256).hexdigest(),
          "team02": hmac.new(b"two", b"acpc-server-auth", hashlib.sha256).hexdigest()}

try:
    import bcrypt
except ImportError:      # a stand-in with bcrypt's interface: "$2b$" + sha256 of the secret
    bcrypt = types.ModuleType("bcrypt")
    bcrypt.hashpw = lambda pw, salt: b"$2b$" + hashlib.sha256(pw).hexdigest().encode()
    bcrypt.gensalt = lambda rounds=12: b""
    bcrypt.checkpw = lambda pw, h: hmac.compare_digest(bcrypt.hashpw(pw, b""), h)
    sys.modules["bcrypt"] = bcrypt


# the contestant image's scripts import what they share from their own folder
sys.path.insert(0, str(IMAGE_RECORD.parent))


def load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


api = load(FILES / "acpc-api", "acpc_api")


def basic(user, secret):
    return "Basic " + base64.b64encode(f"{user}:{secret}".encode()).decode()


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        ht = os.path.join(self.dir, "htpasswd")
        with open(ht, "w") as f:
            for t, tok in TOKENS.items():
                f.write(f"{t}:{bcrypt.hashpw(tok.encode(), bcrypt.gensalt(4)).decode().replace('$2b$', '$2y$', 1)}\n")
        self.store = api.Store(os.path.join(self.dir, "records.jsonl"))
        auth = api.Auth(bcrypt.hashpw(PC_KEY.encode(), bcrypt.gensalt(4)).decode(), ht)
        self.srv = api.http.server.ThreadingHTTPServer(("127.0.0.1", 0), api.make_handler(auth, TEAMS, self.store))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.dir)

    def post(self, path, obj, user=api.PC_USER, secret=PC_KEY, idem="0123456789abcdef"):
        body = json.dumps(obj).encode()
        req = urllib.request.Request(self.base + path, data=body, method="POST", headers={
            "Content-Type": "application/json", "Idempotency-Key": idem, "Authorization": basic(user, secret)})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def records(self):
        return [json.loads(line) for line in (Path(self.dir) / "records.jsonl").read_text().splitlines()]

    FACTS = {"machine": "525400123456", "addresses": ["10.0.2.15/24"], "version": "v1", "teams_version": "t1",
             "boot_id": "b1", "uptime": 30, "clock": {"synced": True, "offset": 0.001}, "clone": "complete",
             "pcdata": True}


    def test_only_authenticated_boot_keys_are_push_targets(self):
        import time
        pcs = load(FILES / "acpc-pcs", "pc_inventory")
        key = "ssh-ed25519 " + base64.b64encode(
            b"\0\0\0\x0bssh-ed25519\0\0\0\x20" + bytes(range(32))).decode()
        self.assertEqual(self.post("/v1/boots", dict(self.FACTS, ssh_host_key=key))[0], 201)
        self.assertEqual(self.post("/v1/logins", dict(self.FACTS, event="login", ssh_host_key=key),
                                   "team01", TOKENS["team01"], "login-key-123")[0], 201)
        boot, login = self.records()
        self.assertNotIn("ssh_host_key", login)
        self.assertEqual(boot["ssh_host_key"], key)
        boot["peer"] = "10.0.2.15"
        def lines(*extra):
            return list(pcs.known_hosts([boot, login, *extra], 720))
        self.assertEqual(lines(), ["10.0.2.15 " + key])
        self.assertEqual(lines(dict(boot, machine="abcdef123456")), [])
        self.assertEqual(lines(dict(boot, ssh_host_key="")), [])
        self.assertEqual(lines(dict(boot, ssh_host_key=key + "\nextra")), [])
        self.assertEqual(lines(dict(boot, addresses=["10.0.2.16/24"])), [])
        boot["t"] = time.time() - 800
        self.assertEqual(lines(), [])

    def test_staff_map_independent_of_team_and_client(self):
        def command(*args, check=True):
            return subprocess.run([sys.executable, str(FILES / "acpc-pcs"), "--records", self.store.path,
                                   *args], text=True, capture_output=True, check=check)

        self.post("/v1/boots", self.FACTS)
        self.assertNotEqual(command("--assign", "99999", "No PC", check=False).returncode, 0)
        self.assertNotEqual(command("--unassign", "999999", check=False).returncode, 0)
        walk = subprocess.run([sys.executable, str(FILES / "acpc-pcs"), "--records", self.store.path, "--walk"],
                              input="123456 Lab A 14\n\n", text=True, capture_output=True, check=True)
        self.assertIn("525400123456  Lab A 14", walk.stdout)
        health = {"backup": "restore_failed", "available_mb": 1399, "swap_used_mb": -1,
                  "data_free_mb": 32, "failed_units": 1, "password": "discard"}
        self.post("/v1/heartbeats", dict(self.FACTS, team="team01", desk="fake", health=health),
                  idem="heart-beat-1")
        self.assertEqual(self.records()[-1]["desk"], "Lab A 14")
        row, = json.loads(command("--json").stdout)
        self.assertEqual((row["desk"], row["location"]), ("Lab A 14", "Room 2 / Seat 14"))
        self.assertNotIn("password", row["health"])
        self.assertNotIn("swap_used_mb", row["health"])
        self.assertIn("restore_failed", command().stdout)
        for key in ("backup_errors", "data_low", "units_failed"):
            self.assertIn(f"acpc_pcs_{key} 1", api.metrics(self.store, None))
        self.post("/v1/boots", dict(self.FACTS, machine="aaaaaa123456"), idem="other-pc-1")
        self.assertNotEqual(command("--assign", "123456", "Anywhere", check=False).returncode, 0)
        self.assertNotEqual(command("--assign", "aaaaaa123456", "Lab A 14", check=False).returncode, 0)
        command("--unassign", "52:54:00:12:34:56")
        command("--assign", "aaaaaa123456", "Lab A 14")
        self.assertEqual(self.records()[1]["desk"], "Lab A 14")  # immutable history

    def test_desks_before_the_first_report(self):
        def command(*args, check=True, stdin=None):
            return subprocess.run([sys.executable, str(FILES / "acpc-pcs"), "--records", self.store.path,
                                   *args], text=True, capture_output=True, check=check, input=stdin)

        def saved():
            return json.loads((Path(self.dir) / "locations.json").read_text())

        # nothing has reported at all, not even a records file
        walk = command("--walk", stdin="123456 R01-D01\nABCDEF R01-D03\n123456 R09-D09\nBBBBBB r01-d01\n\n").stdout
        self.assertEqual(saved(), {"123456": "R01-D01", "abcdef": "R01-D03"})
        self.assertIn("Already assigned to R01-D01", walk)
        self.assertIn("Desk already assigned to 123456", walk)
        self.assertIn("waiting: ABCDEF R01-D03", walk)
        # the PC's first report gets its desk, in the log and in the table
        self.post("/v1/boots", self.FACTS)
        self.assertEqual(self.records()[-1]["desk"], "R01-D01")
        out = command().stdout
        self.assertRegex(out, r"525400123456  R01-D01 ")
        self.assertNotIn("waiting: 123456", out)
        self.assertIn("waiting: ABCDEF R01-D03", out)
        # a second PC with the same six digits: neither is guessed, the full MAC settles it
        self.post("/v1/boots", dict(self.FACTS, machine="aaaaaa123456"), idem="other-pc-1")
        self.assertEqual(self.records()[-1]["desk"], "")
        self.assertEqual({r["desk"] for r in json.loads(command("--json").stdout)}, {""})
        self.assertIn("several PCs have this code", command().stdout)
        command("--assign", "52:54:00:12:34:56", "R01-D01")
        self.assertEqual(saved(), {"525400123456": "R01-D01", "abcdef": "R01-D03"})
        # a typo is taken back by its code; a full MAC can wait too
        command("--unassign", "ABCDEF")
        command("--assign", "cccccc000001", "R01-D05")
        self.assertEqual(saved(), {"525400123456": "R01-D01", "cccccc000001": "R01-D05"})
        self.post("/v1/boots", dict(self.FACTS, machine="cccccc000001"), idem="other-pc-2")
        self.assertEqual(self.records()[-1]["desk"], "R01-D05")

    def test_damaged_files_do_not_stop_reports(self):
        desks = Path(self.dir) / "locations.json"
        for i, bad in enumerate(('{"123456": "R01-D01",}', '["R01-D01"]')):
            desks.write_text(bad)
            self.assertEqual(self.post("/v1/heartbeats", self.FACTS, idem=f"bad-desk-map-{i}")[0], 201)
        with open(self.store.path, "ab") as f:
            f.write(b'\xff\xfe\n[1, 2]\n"x"\n{"half": \n')
        self.assertEqual(api.Store(self.store.path).n, 2)
        out = subprocess.run([sys.executable, str(FILES / "acpc-pcs"), "--records", self.store.path], text=True,
                             capture_output=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("no desks shown", out.stdout)
        bad = subprocess.run([sys.executable, str(FILES / "acpc-pcs"), "--records", self.store.path, "--assign", "123456",
                              "R01-D01"], text=True, capture_output=True)
        self.assertNotEqual(bad.returncode, 0)
        self.assertEqual(desks.read_text(), '["R01-D01"]')      # kept for staff to repair

    def test_debug_mode_is_reported(self):
        self.post("/v1/boots", dict(self.FACTS, mode="debug"))
        out = subprocess.run([sys.executable, str(FILES / "acpc-pcs"), "--records", self.store.path], text=True,
                             capture_output=True, check=True).stdout
        self.assertIn("started from the staff menu (debug)", out)

    def test_team_at_another_desk(self):
        pcs = load(FILES / "acpc-pcs", "pc_inventory")
        self.assertTrue(pcs.wrong_seat("R01-D01", "R02-D04"))
        self.assertFalse(pcs.wrong_seat("r1-d4", "R01-D04"))
        self.assertFalse(pcs.wrong_seat("Lab 2 / 14", "R02-D04"))       # written another way: no comparison
        self.assertFalse(pcs.wrong_seat("", "R02-D04"))
        subprocess.run([sys.executable, str(FILES / "acpc-pcs"), "--records", self.store.path, "--assign", "123456",
                        "Room 2 / Seat 15"], check=True, capture_output=True)
        self.post("/v1/logins", dict(self.FACTS, event="login"), "team01", TOKENS["team01"])
        out = subprocess.run([sys.executable, str(FILES / "acpc-pcs"), "--records", self.store.path], text=True,
                             capture_output=True, check=True).stdout
        self.assertIn("team team01 is at desk Room 2 / Seat 15, its seat is Room 2 / Seat 14", out)

    def test_health(self):
        with urllib.request.urlopen(self.base + "/v1/health", timeout=5) as r:
            self.assertEqual(r.status, 200)

    def test_boot_once_per_idempotency_key(self):
        self.assertEqual(self.post("/v1/boots", self.FACTS)[0], 201)
        self.assertEqual(self.post("/v1/boots", self.FACTS)[0], 200)
        self.assertEqual(self.post("/v1/boots", self.FACTS, idem="another-key-123")[0], 201)
        r = self.records()
        self.assertEqual(len(r), 2)
        self.assertEqual((r[0]["kind"], r[0]["teams_version"], r[0]["clock"]["synced"]), ("boot", "t1", True))

    def test_refusals(self):
        self.assertEqual(self.post("/v1/boots", self.FACTS, secret="wrong" * 8)[0], 401)
        self.assertEqual(self.post("/v1/logins", dict(self.FACTS, event="login"))[0], 403)       # the PC key
        self.assertEqual(self.post("/v1/boots", self.FACTS, user="team01", secret=TOKENS["team01"])[0], 403)
        self.assertEqual(self.post("/v1/logins", dict(self.FACTS, event="login"), user="team01", secret="x")[0], 401)
        self.assertEqual(self.post("/v1/logins", dict(self.FACTS, event="dance"), user="team01",
                                   secret=TOKENS["team01"])[0], 400)
        self.assertEqual(self.post("/v1/boots", dict(self.FACTS, machine="nope"))[0], 400)
        self.assertEqual(self.post("/v1/nothing", self.FACTS)[0], 404)

    def test_login_heartbeat_and_acpc_pcs(self):
        self.post("/v1/boots", self.FACTS)
        self.assertEqual(self.post("/v1/logins", dict(self.FACTS, event="login"), user="team01",
                                   secret=TOKENS["team01"], idem="login-key-0001")[0], 201)
        self.assertEqual(self.post("/v1/heartbeats", dict(self.FACTS, team="team01", teams_version="t0",
                                                          clock={"synced": False}), idem="hb-key-00001")[0], 201)
        r = self.records()
        self.assertEqual((r[1]["team"], r[1]["location"]), ("team01", "Room 2 / Seat 14"))
        self.assertEqual(r[2]["kind"], "heartbeat")
        exp = os.path.join(self.dir, "expected.json")
        Path(exp).write_text(json.dumps({"image": "v1", "teams": "t1"}))
        out = subprocess.run([sys.executable, str(FILES / "acpc-pcs"), "--records", os.path.join(self.dir, "records.jsonl"),
                              "--expected", exp], capture_output=True, text=True, check=True).stdout
        self.assertIn("team01", out)
        self.assertIn("has team list t0, expected t1", out)
        self.assertIn("clock is not synchronised", out)
        ips = subprocess.run([sys.executable, str(FILES / "acpc-pcs"), "--records", os.path.join(self.dir, "records.jsonl"),
                              "--ips"], capture_output=True, text=True, check=True).stdout
        self.assertEqual(ips.strip(), "127.0.0.1")

    @unittest.skipUnless(IMAGE_RECORD.exists(), "the contestant image's repository is not next to this one")
    def test_image_client(self):
        rec = load(IMAGE_RECORD, "acpc_record")
        rec.facts = lambda: dict(self.FACTS)
        srv = rec.Server(self.base, 5, rec.PC_KEY_ID, PC_KEY)
        self.assertTrue(rec.send(srv, "/v1/boots", "boot", {}, [], False))
        team = rec.Server(self.base, 5, "team02", TOKENS["team02"])
        self.assertTrue(rec.send(team, "/v1/logins", "login team02", {"event": "login"}, [], False))
        bad = rec.Server(self.base, 5, "team02", "wrong")
        self.assertFalse(rec.send(bad, "/v1/logins", "login team02", {"event": "login"}, [1, 1], False))
        self.assertEqual([r["kind"] for r in self.records()], ["boot", "login"])

    @unittest.skipUnless(IMAGE_RECORD.exists(), "the contestant image's repository is not next to this one")
    def test_image_heartbeat_carries_the_team_and_its_backup_state(self):
        """from systemd 255's session list on the PC to the alert's metric here (never arrived until 2026-12-22)"""
        rec = load(IMAGE_RECORD, "acpc_record_heartbeat")
        listing = json.dumps([{"session": "c2", "uid": 2001, "user": "team01", "seat": "seat0", "tty": "tty7",
                               "state": "active", "idle": False, "since": None}])
        rec.team_sessions.__globals__["subprocess"] = types.SimpleNamespace(
            run=lambda *a, **k: types.SimpleNamespace(stdout=listing), SubprocessError=subprocess.SubprocessError)
        rec.read = lambda path, default="": '{"restore_failed": true}' if path.endswith("state.json") else default
        rec.facts = lambda: dict(self.FACTS)
        team = rec.team_now()
        self.assertEqual(team, "team01")
        srv = rec.Server(self.base, 5, rec.PC_KEY_ID, PC_KEY)
        self.assertIsNotNone(rec.send(srv, "/v1/heartbeats", "heartbeat", {"team": team, "health": rec.health(team)}, [], False))
        record = self.records()[-1]
        self.assertEqual((record["team"], record["health"]["backup"]), ("team01", "restore_failed"))


class TeamListTests(ApiTests):
    """/v1/teamlist and the versions in the replies (the image's TODO 2b): a PC that missed the push fetches it"""
    LIST = b'{"format": 1, "version": "2026.12.09-1500-test2", "teams": []}\n'
    SIG = b"\x01signature\x02"

    def setUp(self):
        self.tl_dir = tempfile.mkdtemp()
        lst, sig = os.path.join(self.tl_dir, "teams.json"), os.path.join(self.tl_dir, "teams.json.sig")
        Path(lst).write_bytes(self.LIST)
        Path(sig).write_bytes(self.SIG)
        self.teamlist = api.load_teamlist(lst, sig)
        real = api.make_handler
        api.make_handler = lambda auth, teams, store: real(auth, teams, store, self.teamlist)
        try:
            super().setUp()
        finally:
            api.make_handler = real

    def tearDown(self):
        super().tearDown()
        shutil.rmtree(self.tl_dir)

    def get(self, path, user=api.PC_USER, secret=PC_KEY):
        req = urllib.request.Request(self.base + path, headers={"Authorization": basic(user, secret)})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_unsigned_or_empty_list_is_not_served(self):
        lst = os.path.join(self.tl_dir, "teams.json")
        self.assertIsNone(api.load_teamlist(lst, None))
        empty = os.path.join(self.tl_dir, "empty.sig")
        open(empty, "w").close()
        self.assertIsNone(api.load_teamlist(lst, empty))
        none = os.path.join(self.tl_dir, "none.json")
        Path(none).write_text('{"version": "none", "teams": []}')
        self.assertIsNone(api.load_teamlist(none, os.path.join(self.tl_dir, "teams.json.sig")))

    def test_served_byte_for_byte_to_the_pcs_only(self):
        code, j = self.get("/v1/teamlist")
        self.assertEqual(code, 200)
        self.assertEqual(j["version"], "2026.12.09-1500-test2")
        self.assertEqual((base64.b64decode(j["list"]), base64.b64decode(j["sig"])), (self.LIST, self.SIG))
        self.assertEqual(self.get("/v1/teamlist", user="team01", secret=TOKENS["team01"])[0], 403)
        self.assertEqual(self.get("/v1/teamlist", secret="wrong" * 8)[0], 401)

    def test_replies_name_the_version(self):
        self.assertEqual(self.post("/v1/boots", self.FACTS)[1]["teams_version"], "2026.12.09-1500-test2")
        self.assertEqual(self.post("/v1/heartbeats", self.FACTS, idem="hb-key-00002")[1]["teams_version"],
                         "2026.12.09-1500-test2")
        self.assertNotIn("teams_version", self.post("/v1/logins", dict(self.FACTS, event="login"), user="team01",
                                                     secret=TOKENS["team01"], idem="login-key-0002")[1])

    @unittest.skipUnless(IMAGE_RECORD.exists(), "the contestant image's repository is not next to this one")
    def test_image_client_fetches_only_a_newer_list(self):
        rec = load(IMAGE_RECORD, "acpc_record_fetch")
        rec.facts = lambda: dict(self.FACTS)
        rec.FETCH_DIR = os.path.join(self.tl_dir, "fetch")
        ours = {"v": "2026.12.08-2114-test"}
        rec.read = lambda p, default="": ours["v"] if p == "/run/acpc-teams/version" else default
        calls = []

        def run(argv, **kw):
            d = os.path.dirname(argv[2])
            calls.append((argv[3:], Path(argv[2]).read_bytes(), Path(argv[2] + ".sig").read_bytes(), d))
            return types.SimpleNamespace(returncode=0)
        rec.subprocess = types.SimpleNamespace(run=run)
        srv = rec.Server(self.base, 5, rec.PC_KEY_ID, PC_KEY)
        reply = rec.send(srv, "/v1/heartbeats", "heartbeat", {"team": None}, [], False)
        self.assertTrue(rec.fetch_teamlist(srv, reply))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:3], (["--force", "--newer"], self.LIST, self.SIG))
        self.assertFalse(os.path.exists(calls[0][3]))          # the fetched copy is removed
        for v in ("2026.12.09-1500-test2", "2026.12.10-0900"):  # the same, or ours is newer: no fetch
            ours["v"] = v
            self.assertTrue(rec.fetch_teamlist(srv, reply))
        ours["v"] = "none"
        self.assertTrue(rec.fetch_teamlist(srv, reply))
        self.assertEqual(len(calls), 2)
        self.assertTrue(rec.fetch_teamlist(srv, {"teams_version": "none"}))
        self.assertTrue(rec.fetch_teamlist(srv, {}))
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()


PRINT_KEY = "p" * 40
STAFF_PW = "staff-pass-123"


class PrintTests(unittest.TestCase):
    """printing (decided 2026-12-10): DOMjudge's acpc-print posts jobs, the print person's page lists them"""
    METRICS_FROM = ()

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        ht = os.path.join(self.dir, "htpasswd")
        with open(ht, "w") as f:
            f.write(f"team01:{bcrypt.hashpw(TOKENS['team01'].encode(), bcrypt.gensalt(4)).decode()}\n")
        h = lambda s: bcrypt.hashpw(s.encode(), bcrypt.gensalt(4)).decode()
        auth = api.Auth(h(PC_KEY), ht, {api.PRINT_USER: h(PRINT_KEY), api.STAFF_USER: h(STAFF_PW)})
        self.prints = api.PrintStore(os.path.join(self.dir, "print"), 100, 86400)
        store = api.Store(os.path.join(self.dir, "records.jsonl"))
        self.srv = api.http.server.ThreadingHTTPServer(("127.0.0.1", 0),
                                                       api.make_handler(auth, TEAMS, store, None, self.prints,
                                                                        self.METRICS_FROM))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.dir)

    def req(self, method, path, body=None, user=None, secret=None):
        headers = {"Content-Type": "application/json"} if body is not None else {}
        if user:
            headers["Authorization"] = basic(user, secret)
        r = urllib.request.Request(self.base + path, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read(), e.headers

    def job(self, text, team="team01", user=api.PRINT_USER, secret=PRINT_KEY):
        body = json.dumps({"file": base64.b64encode(text.encode()).decode(), "original": "a.cpp",
                           "language": "cpp", "team": team, "teamname": "Team One", "location": ""}).encode()
        code, out, _ = self.req("POST", "/v1/print", body, user, secret)
        return code, json.loads(out)

    def test_pdf_layout(self):
        pdf, pages = api.make_pdf("x\n" * 150 + "(a) \\ b\t" + "y" * 200 + " ف é", lambda n, of: ("Head", f"page {n} of {of}"))
        self.assertEqual(pages, 3)                       # 150 + 3 wrapped lines over 72 a page
        self.assertTrue(pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF"))
        self.assertIn(b"(  1 | x)", pdf)                 # line numbers in generated PDF
        self.assertIn(b"(151 | \\(a\\) \\\\ b", pdf)     # escaped, the tab expanded, with line number
        self.assertIn(b"? \xe9", pdf)                     # outside cp1252: ?; Latin-1 kept
        self.assertIn(b"/Count 3", pdf)
        self.assertIn(b"(page 3 of 3)", pdf)
        xref = int(pdf.rsplit(b"startxref\n", 1)[1].split(b"\n")[0])
        self.assertTrue(pdf[xref:].startswith(b"xref"))
        if shutil.which("pdfinfo"):
            p = os.path.join(self.dir, "t.pdf")
            Path(p).write_bytes(pdf)
            info = subprocess.run(["pdfinfo", p], capture_output=True, text=True)
            self.assertRegex(info.stdout, r"Pages:\s+3\n", info.stderr)
            self.assertIn("A4", info.stdout)

    def test_job_list_and_done(self):
        code, out = self.job("int main() {}\n")
        self.assertEqual((code, out["pages"]), (201, 1))
        code, page, hdr = self.req("GET", "/print")
        self.assertEqual(code, 401)
        self.assertIn("Basic", hdr["WWW-Authenticate"])
        self.assertEqual(self.req("GET", "/print", user="team01", secret=TOKENS["team01"])[0], 401)
        code, page, _ = self.req("GET", "/print", user=api.STAFF_USER, secret=STAFF_PW)
        self.assertEqual(code, 200)
        self.assertIn(b"To print: 1", page)
        self.assertIn(b"Room 2 / Seat 14", page)          # the seat from the team list when DOMjudge has none
        code, pdf, hdr = self.req("GET", f"/print/{out['id']}.pdf", user=api.STAFF_USER, secret=STAFF_PW)
        self.assertEqual((code, hdr["Content-Type"]), (200, "application/pdf"))
        self.assertIn(b"(seat Room 2 / Seat 14  team01 \\(Team One\\): a.cpp)", pdf)
        code, _, _ = self.req("POST", f"/print/{out['id']}/done", b"", user=api.STAFF_USER, secret=STAFF_PW)
        self.assertIn(code, (200, 303))
        page = self.req("GET", "/print", user=api.STAFF_USER, secret=STAFF_PW)[1]
        self.assertIn(b"To print: 0", page)
        self.assertIn(b"Reprint", page)                   # kept for reprints
        self.assertIn(f'data-fragment-url="/print/{out["id"]}?fragment=1"'.encode(), page)
        self.assertIn(b'id="print-sheet"', page)
        # Fragment endpoint returns clean printable article with line numbers (no iframe needed)
        code, frag, _ = self.req("GET", f"/print/{out['id']}?fragment=1", user=api.STAFF_USER, secret=STAFF_PW)
        self.assertEqual(code, 200)
        self.assertIn(b'<span class="line-number" aria-hidden="true">1</span>', frag)
        self.assertIn(b"int main() {}", frag)
        # Preview page renders line-numbered source, seat, Open PDF link, and auto-print flag
        code, prev, _ = self.req("GET", f"/print/{out['id']}?print=1", user=api.STAFF_USER, secret=STAFF_PW)
        self.assertEqual(code, 200)
        self.assertIn(b"int main() {}", prev)
        self.assertIn(b"Room 2 / Seat 14", prev)
        self.assertIn(b"Open PDF", prev)
        self.assertIn(b'data-auto-print="1"', prev)
        # Toggle back to pending via /status and check assets
        code, _, _ = self.req("POST", f"/print/{out['id']}/status", b"printed=0", user=api.STAFF_USER, secret=STAFF_PW)
        self.assertIn(code, (200, 303))
        page = self.req("GET", "/print?status=pending&team=team01", user=api.STAFF_USER, secret=STAFF_PW)[1]
        self.assertIn(b"To print: 1", page)
        self.assertIn(b"a.cpp", page)
        self.assertEqual(self.req("GET", "/print/style.css", user=api.STAFF_USER, secret=STAFF_PW)[0], 200)
        self.assertEqual(self.req("GET", "/print/print.js", user=api.STAFF_USER, secret=STAFF_PW)[0], 200)

    def test_pdf_upload_preview_and_quota(self):
        raw_pdf, expected_pages = api.make_pdf("line\n" * 150, lambda n, of: ("Problem A", f"{n}/{of}"))
        self.assertEqual(expected_pages, 3)
        body = json.dumps({"file": base64.b64encode(raw_pdf).decode(), "original": "statement.pdf",
                           "language": "", "team": "team01", "teamname": "Team One", "location": ""}).encode()
        code, out, _ = self.req("POST", "/v1/print", body, api.PRINT_USER, PRINT_KEY)
        res = json.loads(out)
        self.assertEqual((code, res["pages"]), (201, 3))
        # Stored PDF is returned byte-for-byte unchanged
        code, served, hdr = self.req("GET", f"/print/{res['id']}.pdf", user=api.STAFF_USER, secret=STAFF_PW)
        self.assertEqual((code, hdr["Content-Type"], served), (200, "application/pdf", raw_pdf))
        # Queue shows PDF badge and preview embeds the PDF iframe
        queue = self.req("GET", "/print", user=api.STAFF_USER, secret=STAFF_PW)[1]
        self.assertIn(b"statement.pdf", queue)
        self.assertIn(b">PDF<", queue)
        prev = self.req("GET", f"/print/{res['id']}?print=1", user=api.STAFF_USER, secret=STAFF_PW)[1]
        self.assertIn(f'src="/print/{res["id"]}/page/1.png"'.encode(), prev)
        self.assertIn(f'src="/print/{res["id"]}/page/3.png"'.encode(), prev)
        self.assertIn(b"Print PDF", prev)
        if shutil.which("pdftoppm"):
            code, png, hdr = self.req("GET", f"/print/{res['id']}/page/1.png", user=api.STAFF_USER, secret=STAFF_PW)
            self.assertEqual((code, hdr["Content-Type"]), (200, "image/png"))
            self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        # Corrupted PDF and arbitrary binary are rejected cleanly
        bad_pdf = json.dumps({"file": base64.b64encode(b"%PDF-1.4 broken").decode(), "original": "bad.pdf",
                              "language": "", "team": "team01", "teamname": "Team One", "location": ""}).encode()
        self.assertEqual(self.req("POST", "/v1/print", bad_pdf, api.PRINT_USER, PRINT_KEY)[0], 400)
        bad_bin = json.dumps({"file": base64.b64encode(b"\x89PNG\r\n\x1a\n\x00\x00").decode(), "original": "img.png",
                              "language": "", "team": "team01", "teamname": "Team One", "location": ""}).encode()
        self.assertEqual(self.req("POST", "/v1/print", bad_bin, api.PRINT_USER, PRINT_KEY)[0], 400)

    def test_only_domjudges_key_prints(self):
        self.assertEqual(self.job("x", user="team01", secret=TOKENS["team01"])[0], 403)
        self.assertEqual(self.job("x", user=api.STAFF_USER, secret=STAFF_PW)[0], 403)
        self.assertEqual(self.job("x", secret="wrong")[0], 401)

    def test_page_limit_per_team(self):
        code, out = self.job("x\n" * (72 * 60))          # 60 pages
        self.assertEqual((code, out["pages"]), (201, 60))
        code, out = self.job("x\n" * (72 * 41))          # 41 more would pass 100
        self.assertEqual((code, out["error"]), (403, "page_limit"))
        self.assertIn("60 of 100", out["message"])
        self.assertEqual(self.job("x\n" * (72 * 40))[0], 201)   # exactly 100
        self.assertEqual(self.job("x", team="team02")[0], 201)  # another team's own budget

    def test_jobs_survive_a_restart(self):
        self.job("one")
        again = api.PrintStore(os.path.join(self.dir, "print"), 100, 86400)
        self.assertEqual([j["original"] for j in again.jobs.values()], ["a.cpp"])


class PrintCommandTests(unittest.TestCase):
    """role printing's acpc-print (in DOMjudge's container) against the server, over HTTPS skipped: HTTP here"""

    def test_print_command_reports_refusal(self):
        mod = load(ROOT / "roles/printing/files/acpc-print", "acpc_print")
        d = tempfile.mkdtemp()
        try:
            src = os.path.join(d, "a.cpp")
            Path(src).write_text("int main() {}\n")
            # an unreachable server: the team gets one line and a failure exit
            mod.HERE = d
            (Path(d) / "acpc-print.conf").write_text(json.dumps({"url": "https://127.0.0.1:9/v1/print", "key": PRINT_KEY}))
            if not (ROOT.parent / "acpc-pki/ca.crt").exists():
                self.skipTest("acpc-pki's ca.crt not next to this repository")
            shutil.copy(ROOT.parent / "acpc-pki/ca.crt", os.path.join(d, "ca.crt"))
            self.assertEqual(mod.main([src, "a.cpp", "cpp", "team01", "Team One", ""]), 1)
        finally:
            shutil.rmtree(d)


class MetricsTests(PrintTests):
    METRICS_FROM = {"127.0.0.1"}

    def test_metrics_from_this_vm_only(self):
        self.job("int main() {}\n")
        code, body, _ = self.req("GET", "/metrics")
        self.assertEqual(code, 200)
        text = body.decode()
        self.assertIn('acpc_pcs{state="heard"} 0', text)
        self.assertIn("acpc_print_jobs_pending 1", text)
        self.assertIn("acpc_print_pages_total 1", text)
        self.srv.RequestHandlerClass = api.make_handler(api.Auth("$2b$x", "/nonexistent"), TEAMS,
                                                        api.Store(os.path.join(self.dir, "r2.jsonl")), None, self.prints, {"10.9.9.9"})
        self.assertEqual(self.req("GET", "/metrics")[0], 403)    # from anywhere else

    def test_metrics_count_pcs(self):
        store = api.Store(os.path.join(self.dir, "r3.jsonl"))
        old = {"machine": "aaaaaaaaaaaa", "kind": "heartbeat", "version": "v1", "teams_version": "t1", "clock": {"synced": True}}
        store.add("acpc-pc", "k1", dict(old))
        store.add("acpc-pc", "k2", dict(old, machine="bbbbbbbbbbbb", version="v2", clock={"synced": False}))
        store.seen["acpc-pc", "k1"]["t"] -= 1000             # silent for 16 minutes
        text = api.metrics(store, None)
        self.assertIn('acpc_pcs{state="heard"} 1', text)
        self.assertIn('acpc_pcs{state="silent"} 1', text)
        self.assertIn("acpc_pcs_unsynced 1", text)
        self.assertIn('acpc_pcs_by_image{version="v2"} 1', text)

    def test_per_pc_metrics_fast_threshold_and_suppression(self):
        store = api.Store(os.path.join(self.dir, "r4.jsonl"))
        (Path(self.dir) / "locations.json").write_text(json.dumps({
            "111111": "R01-D01",
            "222222": "R01-D02",
            "333333": "R01-D03",
        }))
        exp = Path(self.dir) / "expected.json"
        exp.write_text(json.dumps({"image": "v2", "teams": "t2"}))
        # PC 1: updated 45s heartbeat -> 120s silent threshold; goes silent at 150s with prior failed unit & backup error
        store.add("acpc-pc", "p1", {
            "machine": "aaaaaa111111", "kind": "heartbeat", "peer": "198.18.1.11",
            "version": "v2", "teams_version": "t2", "mode": "release", "clone": "complete", "pcdata": True,
            "team": "team01", "location": "R01-D01", "heartbeat_interval": 45,
            "clock": {"synced": False, "offset": 3.5},
            "health": {"failed_units": 1, "failed_unit_names": ["nginx.service"], "backup": "backup_failed",
                       "data_free_mb": 50, "available_mb": 100},
        })
        # PC 2: online with failed systemd unit name, wrong image, and low disk
        store.add("acpc-pc", "p2", {
            "machine": "bbbbbb222222", "kind": "heartbeat", "peer": "198.18.1.12",
            "version": "v1", "teams_version": "t2", "mode": "release", "clone": "complete", "pcdata": True,
            "team": "team02", "location": "R01-D09", "heartbeat_interval": 45,
            "clock": {"synced": True, "offset": 0.002},
            "health": {"failed_units": 1, "failed_unit_names": ["container-devdocs.service"], "backup": "ok",
                       "data_free_mb": 64, "available_mb": 2048},
        })
        # Age PC 1 by 150s (> 120s threshold for 45s heartbeat, even though < 420s legacy threshold)
        store.seen["acpc-pc", "p1"]["t"] -= 150
        text = api.metrics(store, None, expected_path=str(exp))
        # PC 1 is silent (online=0) with desk R01-D01 and its secondary health alerts are suppressed!
        self.assertIn('acpc_pc_online{desk="R01-D01",code="111111",machine="aaaaaa111111",ip="198.18.1.11",team="team01",seat="R01-D01"} 0', text)
        self.assertIn('acpc_pc_silent_threshold_seconds{desk="R01-D01",code="111111",machine="aaaaaa111111",ip="198.18.1.11",team="team01",seat="R01-D01"} 120', text)
        self.assertNotIn('acpc_pc_failed_unit{desk="R01-D01"', text)
        self.assertNotIn('acpc_pc_backup_status{desk="R01-D01"', text)
        # PC 2 is online (online=1) and exposes exact failed unit, version mismatch, and wrong seat
        self.assertIn('acpc_pc_online{desk="R01-D02",code="222222",machine="bbbbbb222222",ip="198.18.1.12",team="team02",seat="R01-D09"} 1', text)
        self.assertIn('acpc_pc_failed_unit{desk="R01-D02",code="222222",machine="bbbbbb222222",ip="198.18.1.12",team="team02",unit="container-devdocs.service"} 1', text)
        self.assertIn('acpc_pc_version_mismatch{desk="R01-D02",code="222222",machine="bbbbbb222222",ip="198.18.1.12",team="team02",kind="image",actual="v1",expected="v2"} 1', text)
        self.assertIn('acpc_pc_wrong_seat{desk="R01-D02",code="222222",machine="bbbbbb222222",ip="198.18.1.12",team="team02",seat="R01-D09"} 1', text)
        # PC 3 is mapped in locations.json but never reported -> waiting
        self.assertIn('acpc_pc_waiting{code="333333",desk="R01-D03"} 1', text)
        # Mapped PC 1 does NOT vanish even after > 1 hour (fixes the 1-hour vanish bug)
        store.seen["acpc-pc", "p1"]["t"] -= 5000
        text_later = api.metrics(store, None, expected_path=str(exp))
        self.assertIn('acpc_pc_online{desk="R01-D01"', text_later)
        self.assertIn('acpc_pcs{state="silent"} 1', text_later)
        # Top-down site map metric (Rx-y -> row=Rxx, col=Cyy)
        self.assertIn('acpc_pc_site_status{row="R01",col="C01",desk="R01-D01",code="111111",machine="aaaaaa111111",ip="198.18.1.11",team="team01",cell="OFFLINE · team01"} 0', text_later)
        self.assertIn('acpc_pc_site_status{row="R01",col="C02",desk="R01-D02",code="222222",machine="bbbbbb222222",ip="198.18.1.12",team="team02",cell="CRIT · container-devdocs.service"} 1', text_later)
        self.assertIn('acpc_pc_site_status{row="R01",col="C03",desk="R01-D03",code="333333",machine="",ip="",team="none",cell="WAITING"} 3', text_later)

    def test_reboot_to_legacy_image_resets_heartbeat_interval(self):
        store = api.Store(os.path.join(self.dir, "r5.jsonl"))
        (Path(self.dir) / "locations.json").write_text(json.dumps({"444444": "R01-D06"}))
        exp = Path(self.dir) / "expected.json"
        exp.write_text(json.dumps({"image": "v2", "teams": "t2"}))
        # Prior boot ran a 45s-heartbeat image
        store.add("acpc-pc", "b1", {
            "machine": "cccccc444444", "kind": "heartbeat", "boot_id": "boot-new", "peer": "198.18.1.16",
            "version": "v2", "teams_version": "t2", "mode": "release", "clone": "complete", "pcdata": True,
            "heartbeat_interval": 45, "clock": {"synced": True, "offset": 0.0},
        })
        # Rebooted into an older unpatched 5-min image (omits heartbeat_interval)
        store.add("acpc-pc", "b2", {
            "machine": "cccccc444444", "kind": "boot", "boot_id": "boot-old", "peer": "198.18.1.16",
            "version": "v1", "teams_version": "t2", "mode": "release", "clone": "complete", "pcdata": True,
            "clock": {"synced": True, "offset": 0.0},
        })
        # After 180s (> 120s fast threshold, < 420s legacy threshold) PC must still be online and report mismatch
        store.pcs["cccccc444444"]["seen_t"] -= 180
        text = api.metrics(store, None, expected_path=str(exp))
        self.assertIn('acpc_pc_online{desk="R01-D06",code="444444",machine="cccccc444444",ip="198.18.1.16",team="none",seat="none"} 1', text)
        self.assertIn('acpc_pc_silent_threshold_seconds{desk="R01-D06",code="444444",machine="cccccc444444",ip="198.18.1.16",team="none",seat="none"} 420', text)
        self.assertIn('acpc_pc_version_mismatch{desk="R01-D06",code="444444",machine="cccccc444444",ip="198.18.1.16",team="none",kind="image",actual="v1",expected="v2"} 1', text)
