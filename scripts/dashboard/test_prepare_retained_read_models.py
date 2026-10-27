import importlib.util
from pathlib import Path
import unittest

p = Path(__file__).with_name("prepare-retained-read-models.py")
spec = importlib.util.spec_from_file_location("read_model_operator", p)
operator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(operator)


class ReadModelPreparationTest(unittest.TestCase):
    def test_only_additive_model_and_existing_scoped_roles(self):
        sql = operator.statements()
        self.assertEqual(sql.count("CREATE TABLE"), 1)
        self.assertEqual(sql.count("GRANT "), 2)
        self.assertNotIn("DROP ", sql)
        self.assertNotIn("ALTER ", sql)
        self.assertNotIn("IDENTIFIED", sql)
        self.assertNotIn("*.*", sql)
        self.assertIn("GRANT DELETE ON dashboard.dashboard_retained_read_models TO 'dashboard_privacy'", sql)


if __name__ == "__main__":
    unittest.main()
