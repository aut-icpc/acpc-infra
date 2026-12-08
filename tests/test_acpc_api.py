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
            return e.code, json.loads(e.read())

    def records(self):
        return [json.loads(l) for l in open(os.path.join(self.dir, "records.jsonl"))]

    FACTS = {"machine": "525400123456", "addresses": ["10.0.2.15/24"], "version": "v1", "teams_version": "t1",
             "boot_id": "b1", "uptime": 30, "clock": {"synced": True, "offset": 0.001}, "clone": "complete",
             "pcdata": True}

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
        json.dump({"image": "v1", "teams": "t1"}, open(exp, "w"))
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


if __name__ == "__main__":
    unittest.main()
