import copy, json, tempfile, unittest
from pathlib import Path
from generator import render, write_outputs, check_outputs

class GeneratorTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads(Path("platform.json").read_text())

    def test_regions_and_workspace_override(self):
        files = render(self.config)
        self.assertEqual(len(files), 6)
        self.assertEqual(files["qa/us-east-2/ecs.auto.tfvars.json"]["desired_count"], 1)
        self.assertEqual(files["qa/us-east-1/ecs.auto.tfvars.json"]["desired_count"], 2)

    def test_deterministic(self):
        self.assertEqual(render(self.config), render(copy.deepcopy(self.config)))

    def test_unknown_keys_rejected(self):
        self.config["workspaces"]["ecs"]["defaults"]["password"] = "dummy"
        with self.assertRaises(ValueError): render(self.config)

    def test_invalid_cpu_memory_rejected(self):
        self.config["workspaces"]["ecs"]["defaults"]["memory"] = 513
        with self.assertRaises(ValueError): render(self.config)

    def test_network_overlap_rejected(self):
        self.config["workspaces"]["network"]["defaults"]["private_subnets"] = ["10.10.1.0/24", "10.10.1.0/25"]
        with self.assertRaises(ValueError): render(self.config)

    def test_prod_guard(self):
        self.config["environment"] = "prod"
        self.config["workspaces"]["database"]["defaults"]["deletion_protection"] = False
        with self.assertRaises(ValueError): render(self.config)

    def test_path_traversal_rejected(self):
        self.config["environment"] = "../unsafe"
        with self.assertRaises(ValueError): render(self.config)

    def test_drift_detection(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "generated"
            expected = render(self.config)
            write_outputs(expected, output)
            self.assertEqual(check_outputs(expected, output), [])
            changed = output / "qa/us-east-1/ecs.auto.tfvars.json"
            changed.write_text("{}")
            (output / "qa/us-east-1/stale.auto.tfvars.json").write_text("{}")
            (output / "qa/us-east-2/ecs.auto.tfvars.json").unlink()
            self.assertEqual(check_outputs(expected, output), [
                "changed: qa/us-east-1/ecs.auto.tfvars.json",
                "unexpected: qa/us-east-1/stale.auto.tfvars.json",
                "missing: qa/us-east-2/ecs.auto.tfvars.json"])

    def test_write_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "generated"
            write_outputs(render(self.config), output)
            self.assertEqual(len(list(output.rglob("*.json"))), 6)
            with self.assertRaises(ValueError): write_outputs(render(self.config), output)

if __name__ == "__main__":
    unittest.main()
