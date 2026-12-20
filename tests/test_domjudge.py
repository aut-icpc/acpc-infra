"""Validate rendered Compose projects without starting Docker containers."""
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest
import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]

class DomjudgeComposeTests(unittest.TestCase):
    def values(self, hostname="vm.acm1"):
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        values = {}
        for path in ["roles/domjudge/defaults/main.yml", "inventory/group_vars/all.yml", "inventory/group_vars/domjudge.yml"]:
            values.update(yaml.safe_load((ROOT / path).read_text()))
        values.update(inventory_hostname=hostname, hostvars={"vm.acm1": {"ansible_host": "198.18.130.11"},
                                                             "vm.acm5": {"ansible_host": "198.18.130.15"}},
                      groups={"control": ["vm.acm5"]},
                      lookup=lambda *args, **kwargs: "", playbook_dir="/checkout/acpc-infra/playbooks")
        for _ in range(3):
            values = {k: env.from_string(v).render(values) if isinstance(v, str) else v for k, v in values.items()}
        return values

    def render(self, component, hostname="vm.acm1", **overrides):
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        env.filters["to_json"] = json.dumps
        values = {}
        for path in ["roles/domjudge/defaults/main.yml", "inventory/group_vars/all.yml", "inventory/group_vars/domjudge.yml"]:
            values.update(yaml.safe_load((ROOT / path).read_text()))
        values.update(inventory_hostname=hostname, hostvars={"vm.acm1": {"ansible_host": "198.18.130.11"},
                                                             "vm.acm5": {"ansible_host": "198.18.130.15"}},
                      groups={"control": ["vm.acm5"]},
                      lookup=lambda *args, **kwargs: "", playbook_dir="/checkout/acpc-infra/playbooks")
        for _ in range(3):
            values = {k: env.from_string(v).render(values) if isinstance(v, str) else v for k, v in values.items()}
        values.update(overrides)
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
        self.assertEqual(set(services), {"mariadb", "domserver", "tls"})
        self.assertNotIn("ports", services["mariadb"])
        self.assertEqual(services["domserver"]["ports"][0]["host_ip"], "127.0.0.1")
        for name, service in services.items():
            if name == "tls":
                continue
            self.assertIn("@sha256:", service["image"])
            self.assertEqual(service["restart"], "unless-stopped")
            self.assertIn("healthcheck", service)
            self.assertNotIn("MYSQL_PASSWORD", service["environment"])
            self.assertNotIn("MYSQL_ROOT_PASSWORD", service["environment"])
            self.assertTrue(service["volumes"])
        self.assertEqual(services["domserver"]["depends_on"]["mariadb"]["condition"], "service_healthy")
        self.assertTrue(services["domserver"]["image"].startswith("docker.io/ariahm/domjudge-domserver:" + self.values()["domjudge_version"] + "-acpc."))
        if self.values()["domjudge_image_tag"] == "9.0.3-acpc.1":
            mounts = {v["target"]: v for v in services["domserver"]["volumes"]}
            directory = "/opt/domjudge/domserver/webapp/src/Controller/Team"
            for controller in ("MiscController.php", "SubmissionController.php"):
                self.assertTrue(mounts[f"{directory}/{controller}"]["read_only"])

    def test_mariadb_meets_domjudge_config_checker(self):
        command = " ".join(self.validate(self.render("server"))["services"]["mariadb"]["command"])
        sizes = {"K": 2**10, "M": 2**20, "G": 2**30}
        def size(name):
            value = command.split(f"--{name}=")[1].split()[0]
            return int(value[:-1]) * sizes[value[-1]] if value[-1] in sizes else int(value)
        self.assertGreaterEqual(size("max-connections"), 300)
        # Room for test cases up to 128 MB: packet >= 2x, redo log >= 10x (DOMjudge's checker).
        self.assertGreaterEqual(size("max-allowed-packet"), 2 * 128 * 2**20)
        self.assertGreaterEqual(size("innodb-log-file-size"), 10 * 128 * 2**20)

    def test_backup_script_is_valid_bash(self):
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        env.filters["quote"] = shlex.quote
        text = env.from_string((ROOT / "roles/domjudge/templates/domjudge-backup.sh.j2").read_text()).render(self.values())
        subprocess.run(["bash", "-n"], input=text, text=True, check=True)
        self.assertIn("--single-transaction", text)

    def test_workers_have_unique_identities_and_cpu_assignments(self):
        identities = set()
        for hostname in ["vm.acm2", "vm.acm3", "vm.acm4"]:
            config = self.validate(self.render("judgehost", hostname))
            self.assertEqual(set(config["services"]), {"judgehost-1", "judgehost-2", "judgehost-3"})
            for service in config["services"].values():
                daemon = service["environment"]["DAEMON_ID"]
                identity = service["hostname"] + "-" + daemon
                self.assertNotIn(identity, identities)
                identities.add(identity)
                self.assertIn(daemon, ["1", "2", "3"])
                self.assertTrue(service["privileged"])
                self.assertEqual(service["cgroup"], "host")
                self.assertEqual(service["environment"]["DOMSERVER_BASEURL"], "https://198.18.130.11:443/")
                self.assertNotIn("JUDGEDAEMON_PASSWORD", service["environment"])
                self.assertNotIn("ports", service)
                mounts = {v["target"]: v for v in service["volumes"]}
                expected_mounts = {"/sys/fs/cgroup", "/etc/ssl/certs/ca-certificates.crt"}
                if self.values()["domjudge_image_tag"] == "9.0.3-acpc.1":
                    expected_mounts.add("/opt/acpc-judgehost-start")
                    self.assertTrue(mounts["/opt/acpc-judgehost-start"]["read_only"])
                    self.assertEqual(service["command"], ["/bin/sh", "/opt/acpc-judgehost-start"])
                self.assertEqual(set(mounts), expected_mounts)
                self.assertTrue(service["image"].startswith("docker.io/ariahm/domjudge-judgehost:"))
            run_users = [s["environment"]["RUN_USER_UID_GID"] for s in config["services"].values()]
            self.assertEqual(len(set(run_users)), len(run_users), "daemons on one VM must not share a run uid")
        self.assertEqual(len(identities), 9)

    def test_inventory_scope(self):
        inventory = yaml.safe_load((ROOT / "inventory/hosts.yml.example").read_text())
        groups = inventory["all"]["children"]["domjudge"]["children"]
        self.assertEqual(set(groups["domjudge_servers"]["hosts"]), {"vm.acm1"})
        self.assertEqual(set(groups["domjudge_judgehosts"]["hosts"]), {"vm.acm2", "vm.acm3", "vm.acm4"})



    # HTTPS (docs/domjudge.md, "HTTPS")
    def test_tls_proxy_service(self):
        tls = self.validate(self.render("server"))["services"]["tls"]
        self.assertIn("@sha256:", tls["image"])
        self.assertEqual(tls["restart"], "unless-stopped")
        self.assertEqual(tls["network_mode"], "host")
        self.assertNotIn("ports", tls)
        self.assertEqual(tls["depends_on"]["domserver"]["condition"], "service_healthy")
        mounts = {v["target"]: v for v in tls["volumes"]}
        self.assertEqual(set(mounts), {"/etc/nginx/nginx.conf", "/etc/nginx/tls/server.crt", "/etc/nginx/tls/server.key"})
        self.assertTrue(all(v.get("read_only") for v in mounts.values()))

    def test_tls_nginx_config(self):
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        text = env.from_string((ROOT / "roles/domjudge/templates/tls.nginx.conf.j2").read_text()).render(self.values())
        self.assertIn("listen 198.18.130.11:443 ssl default_server;", text)
        self.assertIn("server 127.0.0.1:8080;", text)
        self.assertIn("ssl_protocols TLSv1.2 TLSv1.3;", text)
        self.assertEqual(text.count("proxy_set_header X-Forwarded-Proto $acpc_proto;"), 2)
        self.assertEqual(text.count("{"), text.count("}"))

    def test_tls_files_from_the_image_repository(self):
        values = self.values()
        self.assertEqual(values["acpc_pki_dir"], "/checkout/acpc-infra/playbooks/../../acpc-pki")
        self.assertTrue(values["domjudge_tls_key_file"].endswith("/judge.key.vault"))


class CapacitySettingsTests(DomjudgeComposeTests):
    def test_mariadb_commit_mode_is_a_setting(self):
        text = self.render("server")
        self.assertIn("--innodb-flush-log-at-trx-commit=1", text)

    def test_judgings_on_disk_by_default(self):
        parsed = yaml.safe_load(self.render("judgehost", "vm.acm2"))
        for service in parsed["services"].values():
            self.assertNotIn("tmpfs", service)

    def test_judgings_tmpfs_when_sized(self):
        parsed = yaml.safe_load(self.render("judgehost", "vm.acm2", domjudge_judgings_tmpfs_size="3g"))
        for service in parsed["services"].values():
            self.assertEqual(service["tmpfs"], ["/opt/domjudge/judgehost/judgings:size=3g,exec,mode=0755"])


class PolicyTests(unittest.TestCase):
    def test_contest_policy(self):
        values = yaml.safe_load((ROOT / "inventory/group_vars/domjudge.yml").read_text())
        profile = values["domjudge_contest_settings"]
        self.assertTrue(values["domjudge_enable_parallel_judging"])
        self.assertEqual(values["domjudge_daemon_ids"], [1, 2, 3])
        self.assertTrue(values["domjudge_base_url"].startswith("https://"))
        self.assertTrue(profile["enable_ranking"])
        self.assertEqual(profile["lazy_eval_results"], 1)
        self.assertFalse(profile["compile_penalty"])
        self.assertEqual(profile["penalty_time"], 20)
        self.assertFalse(profile["adminer_enabled"])
        self.assertFalse(profile["ip_autologin"])
        self.assertTrue(profile["judgehost_activated_by_default"])
        self.assertFalse(profile["show_sample_output"])
        self.assertFalse(profile["show_flags"])
        self.assertFalse(profile["show_public_stats"])
        self.assertTrue(values["domjudge_show_language_versions"])

    def test_full_deploy_configures_languages_after_starting_workers(self):
        deployment = yaml.safe_load((ROOT / "playbooks/domjudge.yml").read_text())
        worker_play = next(i for i, play in enumerate(deployment) if play.get("hosts") == "domjudge_judgehosts")
        language_play = next(i for i, play in enumerate(deployment)
                             if play.get("ansible.builtin.import_playbook") == "domjudge-language-versions.yml")
        self.assertGreater(language_play, worker_play)
        self.assertIn("domjudge", deployment[language_play]["tags"])

    def test_import_precedes_publication_and_purge(self):
        plays = yaml.safe_load((ROOT / "playbooks/contest-day.yml").read_text())
        self.assertTrue(plays[1]["any_errors_fatal"])
        self.assertTrue(plays[2]["any_errors_fatal"])
        acquire, locked = plays[2]["tasks"]
        lock_path = acquire["ansible.builtin.command"]["argv"][-1]
        self.assertEqual(lock_path, "/run/acpc-contest-day.lock")
        self.assertEqual(locked["always"][0]["ansible.builtin.command"]["argv"], ["rmdir", lock_path])
        tasks = next(t for t in locked["block"] if "block" in t)
        api = tasks["block"][0]["ansible.builtin.uri"]
        self.assertEqual(api["follow_redirects"], "none")
        self.assertTrue(api["validate_certs"])
        self.assertIn("ca_path", api)
        self.assertIn("always", tasks)
        self.assertIn("--newer", plays[4]["tasks"][-1]["ansible.builtin.command"])
        inventory = next(t["ansible.builtin.add_host"] for t in plays[3]["tasks"] if "ansible.builtin.add_host" in t)
        self.assertIn("StrictHostKeyChecking=yes", inventory["ansible_ssh_common_args"])
        self.assertIn("pc_keys.path", inventory["ansible_ssh_common_args"])

    def test_control_checks_trust_ca(self):
        for path in ["roles/backup_server/tasks/main.yml", "playbooks/contest-day.yml",
                     "roles/acpc_api/tasks/main.yml"]:
            text = (ROOT / path).read_text()
            self.assertIn("/etc/acpc-backup/ca.crt", text)
            self.assertNotIn("validate_certs: false", text)
            self.assertNotIn("ca_path: /etc/acpc-backup/server.crt", text)


    def test_backup_admin_lock_and_manual_purge_confirmation(self):
        script = (ROOT / "roles/backup_server/files/acpc-backup-admin").read_text()
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            script = script.replace("/etc/acpc-backup/admin.conf", str(base / "admin.conf"))
            script = script.replace("/run/acpc-roster.lock", str(base / "lock"))
            change_lock = base / "contest-day.lock"
            script = script.replace("/run/acpc-contest-day.lock", str(change_lock))
            (base / "teams-version").write_text("2026.12.19-0200")
            def invoke(stage, *args):
                (base / "admin.conf").write_text(f"ROOT={d}\nSTAGE={stage}\n")
                # No service or filesystem operations are allowed in this fixture.
                blocked = "systemctl() { echo forbidden; exit 99; }\n"
                return subprocess.run(["bash", "-c", blocked + script, "admin", *args],
                                      capture_output=True, text=True)
            self.assertEqual(invoke("test", "preflight").returncode, 0)
            for stage in ("contest", "", "unexpected"):
                self.assertEqual(invoke(stage, "version").stdout.strip(), "2026.12.19-0200")
                for command in ("preflight", "load", "purge"):
                    result = invoke(stage, command, "2026.12.19-0200")
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("locked", result.stdout)
            self.assertIn("Refusing purge", invoke("test", "purge").stdout)
            self.assertIn("Refusing purge", invoke("test", "purge", "stale").stdout)
            self.assertIn("use contest-day.yml to lock", invoke("test", "load", d, "none", "new", "digest").stdout)
            change_lock.mkdir()
            result = invoke("test", "purge", "2026.12.19-0200")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("already in progress", result.stdout)
            self.assertTrue(change_lock.is_dir())
