"""acpc-api (role acpc_api): signatures, records, idempotency, and acpc-pcs on what it wrote. Also signs
with curl's own SigV4 and with the contestant image's acpc-record, when that repository is next to this one."""
import hashlib, hmac, importlib.machinery, importlib.util, json, os, shutil, subprocess, sys, tempfile, threading
import time, unittest, urllib.error, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / "roles/acpc_api/files"
IMAGE_REPORT = ROOT.parent / "icpc-image/ansible/roles/acpc/files/acpc-record"
PC_KEY = "k" * 40
TEAMS = {"team01": {"password": 'p"w\\1 x', "location": "Room 2 / Seat 14"}, "team02": {"password": "two"}}


def load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


api = load(FILES / "acpc-api", "acpc_api")


def sign(key_id, secret, method, url, headers, body, when=None):
    from urllib.parse import urlsplit, quote
    u = urlsplit(url)
    t = time.gmtime(when if when is not None else time.time())
    amzdate, day = time.strftime("%Y%m%dT%H%M%SZ", t), time.strftime("%Y%m%d", t)
    h = {k.lower(): v for k, v in headers.items()}
    h.update(host=u.netloc, **{"x-amz-date": amzdate, "x-amz-content-sha256": hashlib.sha256(body).hexdigest()})
    names = sorted(h)
    canonical = "\n".join([method, quote(u.path, safe="/-_.~"), "", "".join(f"{k}:{h[k]}\n" for k in names),
                           ";".join(names), h["x-amz-content-sha256"]])
    scope = f"{day}/acpc/api/aws4_request"
    sts = "\n".join(["AWS4-HMAC-SHA256", amzdate, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    k = ("AWS4" + secret).encode()
    for p in (day, "acpc", "api", "aws4_request"):
        k = hmac.new(k, p.encode(), hashlib.sha256).digest()
    out = dict(headers, **{"X-Amz-Date": amzdate, "X-Amz-Content-Sha256": h["x-amz-content-sha256"]})
    out["Authorization"] = (f"AWS4-HMAC-SHA256 Credential={key_id}/{scope}, SignedHeaders={';'.join(names)}, "
                            f"Signature={hmac.new(k, sts.encode(), hashlib.sha256).hexdigest()}")
    return out


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = api.Store(os.path.join(self.dir, "records.jsonl"))
        self.srv = api.http.server.ThreadingHTTPServer(("127.0.0.1", 0),
                                                       api.make_handler({"pc_key": PC_KEY, "teams": TEAMS}, self.store))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.dir)

    def post(self, path, obj, key_id=api.PC_KEY_ID, secret=PC_KEY, idem="0123456789abcdef", when=None,
             tamper=None, machine=True):
        body = json.dumps(obj).encode()
        h = {"Content-Type": "application/json", "Idempotency-Key": idem}
        if machine:
            h["X-Acpc-Machine"] = obj.get("machine", "")
        h = sign(key_id, secret, "POST", self.base + path, h, body, when)
        if tamper:
            body = tamper(body)
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base + path, data=body, headers=h)) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def records(self):
        return [json.loads(l) for l in open(os.path.join(self.dir, "records.jsonl"))]

    BOOT = {"machine": "525400123456", "addresses": ["198.18.140.7/16"], "version": "v1", "boot_id": "b1"}

    def test_health_has_a_date(self):
        with urllib.request.urlopen(self.base + "/v1/health") as r:
            self.assertEqual(json.load(r), {"ok": True, "open": False})
            self.assertTrue(r.headers["Date"])

    def test_boot_once_per_idempotency_key(self):
        self.assertEqual(self.post("/v1/boots", self.BOOT)[0], 201)
        self.assertEqual(self.post("/v1/boots", self.BOOT)[0], 200)
        self.assertEqual(self.post("/v1/boots", self.BOOT, idem="another-key-1")[0], 201)
        recs = self.records()
        self.assertEqual(len(recs), 2)
        self.assertEqual((recs[0]["kind"], recs[0]["peer"], recs[0]["machine"]), ("boot", "127.0.0.1", "525400123456"))
        # a restarted server still knows the key
        self.assertIn((api.PC_KEY_ID, "0123456789abcdef"), api.Store(os.path.join(self.dir, "records.jsonl")).seen)

    def test_refusals(self):
        self.assertEqual(self.post("/v1/boots", self.BOOT, secret="wrong" * 8)[0], 401)
        self.assertEqual(self.post("/v1/boots", self.BOOT, when=time.time() - 600)[0], 401)
        self.assertEqual(self.post("/v1/boots", self.BOOT, tamper=lambda b: b.replace(b"198", b"199"))[0], 401)
        self.assertEqual(self.post("/v1/boots", self.BOOT, key_id="team01", secret=TEAMS["team01"]["password"])[0], 403)
        self.assertEqual(self.post("/v1/logins", dict(self.BOOT, event="login"))[0], 403)
        self.assertEqual(self.post("/v1/boots", dict(self.BOOT, machine="xyz"))[0], 400)
        self.assertEqual(self.post("/v1/logins", dict(self.BOOT, event="dance"), key_id="team02", secret="two")[0], 400)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "records.jsonl")))

    def test_unsigned_machine_header_refused(self):
        body = json.dumps(self.BOOT).encode()
        h = sign(api.PC_KEY_ID, PC_KEY, "POST", self.base + "/v1/boots",
                 {"Content-Type": "application/json", "Idempotency-Key": "0123456789abcdef"}, body)
        h["X-Acpc-Machine"] = "aaaaaaaaaaaa"
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(self.base + "/v1/boots", data=body, headers=h))
        self.assertEqual(e.exception.code, 401)

    def test_login_logout_and_acpc_pcs(self):
        self.post("/v1/boots", self.BOOT)
        self.post("/v1/boots", dict(self.BOOT, machine="525400aaaaaa", boot_id="b2"), idem="boot-of-pc2-0001")
        pw = TEAMS["team01"]["password"]
        self.assertEqual(self.post("/v1/logins", dict(self.BOOT, event="login"), "team01", pw, "login-0001")[0], 201)
        self.assertEqual(self.post("/v1/logins", dict(self.BOOT, machine="525400aaaaaa", boot_id="b2", event="login"),
                                   "team01", pw, "login-0002")[0], 201)
        rec = self.records()[2]
        self.assertEqual((rec["team"], rec["location"], rec["event"]), ("team01", "Room 2 / Seat 14", "login"))
        pcs = [sys.executable, str(FILES / "acpc-pcs"), "--records", os.path.join(self.dir, "records.jsonl")]
        out = subprocess.run(pcs, capture_output=True, text=True, check=True).stdout
        self.assertIn("team01", out)
        self.assertIn("Room 2 / Seat 14", out)
        self.assertIn("warning: team team01 is logged in on 2 PCs", out)
        self.assertIn("warning: 127.0.0.1 was last used by 2 PCs", out)
        self.post("/v1/logins", dict(self.BOOT, event="logout"), "team01", pw, "logout-0001")
        out = subprocess.run(pcs, capture_output=True, text=True, check=True).stdout
        self.assertNotIn("is logged in on 2 PCs", out)
        self.assertEqual(subprocess.run(pcs + ["--ips"], capture_output=True, text=True).stdout, "127.0.0.1\n")
        self.assertIn("logout team01", subprocess.run(pcs + ["--log"], capture_output=True, text=True).stdout)

    def test_curl_sigv4(self):
        if not shutil.which("curl"):
            self.skipTest("no curl")
        body = json.dumps(self.BOOT)
        out = subprocess.run(["curl", "-s", "--noproxy", "*", "-o", "/dev/null", "-w", "%{http_code}",
                              "--aws-sigv4", "aws:amz:acpc:api", "--user", f"{api.PC_KEY_ID}:{PC_KEY}",
                              "-H", "Content-Type: application/json", "-H", "Idempotency-Key: curl-test-0001",
                              "--data-binary", body, self.base + "/v1/boots"], capture_output=True, text=True)
        self.assertEqual(out.stdout, "201")

    def test_image_client(self):
        if not IMAGE_REPORT.exists():
            self.skipTest("contestant image repository not checked out next to this one")
        report = load(IMAGE_REPORT, "acpc_record")
        s = report.Server(self.base, 5, api.PC_KEY_ID, PC_KEY)
        s.sync()
        self.assertEqual(s.offset, 0)
        self.assertEqual(s.post("/v1/boots", self.BOOT, "image-client-0001")[0], 201)
        t = report.Server(self.base, 5, "team02", "two")
        t.offset = -1000                       # a PC clock 1000 s ahead: sync() puts it right
        self.assertEqual(t.post("/v1/logins", dict(self.BOOT, event="login"), "image-client-0002")[0], 401)
        t.sync()
        self.assertEqual(t.post("/v1/logins", dict(self.BOOT, event="login"), "image-client-0002")[0], 201)
        self.assertEqual(self.records()[-1]["team"], "team02")


if __name__ == "__main__":
    unittest.main()
