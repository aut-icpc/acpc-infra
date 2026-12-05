"""The stand-in S3 server's identities: valid JSON, each team confined to its own prefix."""
import json
from pathlib import Path
import unittest
import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]


class S3DummyTests(unittest.TestCase):
    def render(self, teams):
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        env.filters["to_json"] = json.dumps
        values = yaml.safe_load((ROOT / "roles/s3_dummy/defaults/main.yml").read_text())
        values.update(s3_dummy_teams=teams, s3_dummy_admin_access_key="a", s3_dummy_admin_secret_key="b")
        return json.loads(env.from_string((ROOT / "roles/s3_dummy/templates/s3.json.j2").read_text()).render(values))

    def test_teams_get_their_own_prefix(self):
        teams = [{"name": "team01", "password": 'p"w\\1'}, {"name": "team02", "password": "x"}]
        identities = {i["name"]: i for i in self.render(teams)["identities"]}
        self.assertEqual(set(identities), {"acpc-admin", "team01", "team02"})
        team = identities["team01"]
        self.assertEqual(team["credentials"], [{"accessKey": "team01", "secretKey": 'p"w\\1'}])
        self.assertEqual(team["actions"], ["Read:acpc-backup/team01/*", "Write:acpc-backup/team01/*", "List:acpc-backup"])
        self.assertNotIn("Admin", team["actions"])

    def test_bucket_matches_the_image(self):
        image_vars = ROOT.parent / "icpc-image/ansible/group_vars/all.yml"
        if not image_vars.exists():
            self.skipTest("contestant image repository not checked out next to this one")
        self.assertEqual(yaml.safe_load(image_vars.read_text())["s3_bucket"],
                         yaml.safe_load((ROOT / "roles/s3_dummy/defaults/main.yml").read_text())["s3_dummy_bucket"])


if __name__ == "__main__":
    unittest.main()
