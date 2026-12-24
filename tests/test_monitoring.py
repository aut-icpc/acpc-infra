"""Role monitoring (docs/monitoring.md): Prometheus's configuration renders for the five VMs, the alert rules and
the dashboard parse and use only metrics something exports, and the compose file renders."""
import json, re, runpy, unittest
from pathlib import Path
import jinja2, yaml

ROOT = Path(__file__).resolve().parents[1]
HOSTS = {f"vm.acm{i}": {"ansible_host": f"198.18.130.1{i}"} for i in range(1, 6)}


def render(name, **extra):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    env.filters["to_json"] = json.dumps
    values = yaml.safe_load((ROOT / "roles/monitoring/defaults/main.yml").read_text())
    values.update(groups={"acm": list(HOSTS), "control": ["vm.acm5"]}, hostvars=HOSTS, ansible_host="198.18.130.15",
                  inventory_hostname="vm.acm5", domjudge_server_host="vm.acm1", acpc_pki_dir="/x", **extra)
    for _ in range(2):
        values = {k: env.from_string(v).render(values) if isinstance(v, str) else v for k, v in values.items()}
    return env.from_string((ROOT / "roles/monitoring/templates" / name).read_text()).render(values)


class MonitoringTests(unittest.TestCase):
    def test_queue_and_missing_workers(self):
        collector = runpy.run_path(str(ROOT / "roles/monitoring/files/acpc-judge-metrics"))
        output = collector["render"]("24\t6\t1000\n72\n12\n21\nworkers\na\t999\t1\nb\t997\t0\nextra\t1\t1", ["a", "b", "c"])
        self.assertIn("acpc_judge_queued 24", output)
        self.assertIn("acpc_judge_oldest_wait_seconds 72", output)
        self.assertIn("acpc_judge_verdict_p95_seconds 21", output)
        self.assertIn("acpc_judge_verdict_count 2", output)
        idle = collector["render"]("0 0 1000\n0\nworkers".replace(" ", "\t"), [])
        self.assertIn("acpc_judge_verdict_count 0", idle)
        self.assertIn("acpc_judge_active 6", output)
        self.assertIn("acpc_judge_sample_seconds 1000", output)
        for name, value in [("a", 999), ("b", 0), ("c", 0)]:
            self.assertIn('acpc_judge_last_poll_seconds{worker="%s"} %d' % (name, value), output)
        self.assertNotIn("extra", output)
        with self.assertRaises(ValueError):
            collector["render"]("incomplete", ["a"])

    def test_prometheus_targets(self):
        cfg = yaml.safe_load(render("prometheus.yml.j2"))
        jobs = {j["job_name"]: j for j in cfg["scrape_configs"]}
        self.assertEqual(set(jobs), {"prometheus", "node", "domjudge", "acpc_api"})
        self.assertEqual([s["targets"][0] for s in jobs["node"]["static_configs"]],
                         [f"198.18.130.1{i}:9100" for i in range(1, 6)])
        self.assertEqual(jobs["domjudge"]["static_configs"][0]["targets"], ["198.18.130.11:443"])
        self.assertEqual(jobs["domjudge"]["metrics_path"], "/api/v4/metrics/prometheus")
        self.assertEqual(jobs["acpc_api"]["static_configs"][0]["targets"], ["198.18.130.15:8631"])

    def test_compose(self):
        c = yaml.safe_load(render("compose.yml.j2"))
        self.assertEqual(set(c["services"]), {"prometheus", "grafana"})
        for s in c["services"].values():
            self.assertEqual(s["network_mode"], "host")
            self.assertIn("@sha256:", s["image"])
            self.assertNotIn("ports", s)
        self.assertIn("--web.listen-address=127.0.0.1:9090", c["services"]["prometheus"]["command"])
        self.assertEqual(c["services"]["grafana"]["environment"]["GF_AUTH_ANONYMOUS_ENABLED"], "false")

    def test_rules_and_dashboard_use_exported_metrics(self):
        exported = (ROOT / "roles/acpc_api/files/acpc-api").read_text() + \
                   (ROOT / "roles/monitoring/files/acpc-monitor-textfile").read_text() + \
                   (ROOT / "roles/monitoring/files/acpc-judge-metrics").read_text()
        rules = yaml.safe_load((ROOT / "roles/monitoring/files/rules.yml").read_text())
        exprs = [r["expr"] for g in rules["groups"] for r in g["rules"]]
        dash = json.loads((ROOT / "roles/monitoring/files/dashboards/acpc-overview.json").read_text())
        exprs += [t["expr"] for p in dash["panels"] for t in p.get("targets", [])]
        self.assertNotIn("domjudge_submissions_queued", " ".join(exprs))
        self.assertNotIn("domjudge_submissions_judging", " ".join(exprs))
        for name in ("acpc_judge_queued", "acpc_judge_active", "acpc_judge_last_poll_seconds"):
            self.assertTrue(any(name in e for e in exprs))
        for name in set(re.findall(r"\bacpc_[a-z_]+", " ".join(exprs))):
            self.assertIn(name, exported, f"{name} is not exported by acpc-api or the textfile script")
        self.assertTrue(all(r.get("labels", {}).get("severity") in ("warning", "critical")
                            for g in rules["groups"] for r in g["rules"]))
        # Table panels must use instant queries so Prometheus range steps never duplicate rows.
        for p in dash["panels"]:
            if p.get("type") == "table":
                for t in p.get("targets", []):
                    self.assertTrue(t.get("instant"), f"Table panel {p['title']!r} target {t['refId']} must be instant")
                    self.assertEqual(t.get("format"), "table", f"Table panel {p['title']!r} target {t['refId']} must use table format")
        # Every alert rule must carry a human-readable problem label and summary annotation.
        for g in rules["groups"]:
            for r in g["rules"]:
                self.assertTrue(r.get("labels", {}).get("problem"), f"Rule {r['alert']} missing problem label")
                self.assertTrue(r.get("annotations", {}).get("summary"), f"Rule {r['alert']} missing summary annotation")


if __name__ == "__main__":
    unittest.main()
