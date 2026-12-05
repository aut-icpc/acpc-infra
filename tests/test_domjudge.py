"""Validate rendered Compose projects without starting Docker containers."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]

class DomjudgeComposeTests(unittest.TestCase):
    def render(self, component, hostname="vm.acm1"):
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        env.filters["to_json"] = json.dumps
        values = {}
        for path in ["roles/domjudge/defaults/main.yml", "inventory/group_vars/domjudge.yml"]:
            values.update(yaml.safe_load((ROOT / path).read_text()))
        values.update(inventory_hostname=hostname, hostvars={"vm.acm1": {"ansible_host": "198.18.130.11"}})
        for _ in range(3):
            values = {k: env.from_string(v).render(values) if isinstance(v, str) else v for k, v in values.items()}
        path = ROOT / "roles/domjudge/templates" / f"{component}.compose.yml.j2"
        return env.from_string(path.read_text()).render(values)

    def validate(self, text):
        parsed = yaml.safe_load(text)
        if not shutil.which("docker"):
            self.skipTest("Docker Compose CLI required for schema validation")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "compose.yml").write_text(text)
            (path / "secrets").mkdir()
            for secret in parsed["secrets"]:
                (path / "secrets" / secret).write_text("test-only-placeholder")
            result = subprocess.run(["docker", "compose", "--project-directory", directory, "config", "--format", "json"], text=True, capture_output=True, check=True)
            return json.loads(result.stdout)

    def test_server_persistence_and_secret_isolation(self):
        services = self.validate(self.render("server"))["services"]
        self.assertEqual(set(services), {"mariadb", "domserver"})
        self.assertNotIn("ports", services["mariadb"])
        self.assertEqual(services["domserver"]["ports"][0]["host_ip"], "198.18.130.11")
        for service in services.values():
            self.assertIn("@sha256:", service["image"])
            self.assertEqual(service["restart"], "unless-stopped")
            self.assertIn("healthcheck", service)
            self.assertNotIn("MYSQL_PASSWORD", service["environment"])
            self.assertNotIn("MYSQL_ROOT_PASSWORD", service["environment"])
            self.assertTrue(service["volumes"])
        self.assertEqual(services["domserver"]["depends_on"]["mariadb"]["condition"], "service_healthy")

    def test_workers_have_unique_identities_and_cpu_assignments(self):
        identities = set()
        for hostname in ["vm.acm2", "vm.acm3", "vm.acm4"]:
            config = self.validate(self.render("judgehost", hostname))
            self.assertEqual(set(config["services"]), {"judgehost-1", "judgehost-2"})
            for service in config["services"].values():
                daemon = service["environment"]["DAEMON_ID"]
                identity = service["hostname"] + "-" + daemon
                self.assertNotIn(identity, identities)
                identities.add(identity)
                self.assertIn(daemon, ["1", "2"])
                self.assertTrue(service["privileged"])
                self.assertEqual(service["cgroup"], "host")
                self.assertEqual(service["environment"]["DOMSERVER_BASEURL"], "http://198.18.130.11:80/")
                self.assertNotIn("JUDGEDAEMON_PASSWORD", service["environment"])
                self.assertNotIn("ports", service)
                self.assertEqual([v["target"] for v in service["volumes"]], ["/sys/fs/cgroup"])
        self.assertEqual(len(identities), 6)

    def test_inventory_scope(self):
        inventory = yaml.safe_load((ROOT / "inventory/hosts.yml").read_text())
        groups = inventory["all"]["children"]["domjudge"]["children"]
        self.assertEqual(set(groups["domjudge_servers"]["hosts"]), {"vm.acm1"})
        self.assertEqual(set(groups["domjudge_judgehosts"]["hosts"]), {"vm.acm2", "vm.acm3", "vm.acm4"})

if __name__ == "__main__":
    unittest.main()
