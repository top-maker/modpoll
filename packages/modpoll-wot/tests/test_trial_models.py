"""Trial Thing Models of devices outside electricity meters and I/O modules, and what the format cannot express."""

import json
from pathlib import Path
import unittest

from modpoll_wot import load_model, model_fingerprint, point_fingerprints
from modpoll_wot.fields import RESERVED

TRIAL = Path(__file__).resolve().parent / "fixtures" / "trial"
LEFT_OUT = json.loads((TRIAL / "left-out.json").read_text(encoding="utf-8"))["models"]


class TrialModelTests(unittest.TestCase):
    def test_models_load_with_fingerprints_and_record_their_sources(self):
        self.assertEqual(sorted(LEFT_OUT), sorted(path.name for path in TRIAL.glob("*.tm.json")))
        self.assertEqual(len(LEFT_OUT), 3)
        for filename in LEFT_OUT:
            with self.subTest(filename):
                content = (TRIAL / filename).read_bytes()
                load_model(TRIAL / filename)
                document = json.loads(content)
                self.assertTrue(model_fingerprint(content).startswith("mf1:"))
                self.assertEqual(set(point_fingerprints(content)), set(document["properties"]))
                info = document["modpoll:info"]
                for source in [info["source"], *info["source"].get("otherDocuments", [])]:
                    self.assertTrue(source["edition"])
                    self.assertRegex(source["sha256"], "^[0-9a-f]{64}$")
                for name in document["properties"]:
                    self.assertTrue({"page", "row"} & set(info[name]), name)

    def test_every_point_left_out_names_one_reserved_field(self):
        for filename, lists in LEFT_OUT.items():
            with self.subTest(filename):
                properties = json.loads((TRIAL / filename).read_bytes())["properties"]
                for entry in lists["leftOut"]:
                    self.assertNotIn(entry["point"], properties)
                    self.assertTrue({"page", "source"} & set(entry), entry["point"])
                    self.assertIn(entry["field"], RESERVED, entry["point"])
                for entry in lists["partial"]:
                    self.assertIn(entry["field"], RESERVED)
                    self.assertTrue(entry["page"])
                    self.assertLessEqual(set(entry["points"]), set(properties))


if __name__ == "__main__":
    unittest.main()
