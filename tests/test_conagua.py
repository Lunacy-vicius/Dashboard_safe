import unittest

import pandas as pd

from core.conagua import classify_seasons


class SeasonClassificationTests(unittest.TestCase):
    def test_classification_preserves_state_column(self):
        climate = pd.DataFrame({
            "entidad": ["B", "A", "A"],
            "month": [1, 2, 1],
            "precip_mm": [0.0, 100.0, 1.0],
            "t_mean_c": [12.0, 24.0, 12.0],
        })

        classified = classify_seasons(climate)

        self.assertEqual(classified["entidad"].tolist(), ["A", "A", "B"])
        self.assertEqual(classified["month"].tolist(), [1, 2, 1])
        self.assertEqual(classified["season"].tolist(), ["fría", "lluviosa", "lluviosa"])
        self.assertTrue(classify_seasons(climate.iloc[:0]).empty)
