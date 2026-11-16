import unittest

import matplotlib.pyplot as plt
import pandas as pd

from core.number_format import format_excel, round_measurements
from core.plots import heatmap_summary, plot_timeseries


class ExcelRoundingTests(unittest.TestCase):
    def tearDown(self):
        plt.close("all")

    def test_exact_ties_round_away_from_zero_and_zero_has_no_sign(self):
        for value, decimals, expected in [
            (2.15, 1, "2.2"), (2.149, 1, "2.1"),
            (-1.475, 2, "-1.48"), (2.675, 2, "2.68"),
            (-0.0001, 2, "0.00"), (6.5, 0, "7"), (-6.5, 0, "-7"),
            (32.1, 3, "32.100"), (float("nan"), 2, ""),
        ]:
            with self.subTest(value=value, decimals=decimals):
                self.assertEqual(format_excel(value, decimals), expected)

    def test_heatmap_rounds_annotations_without_changing_acceptance_or_scale(self):
        summary = pd.DataFrame({
            "sensor": ["S1", "S2"], "min": [30.025, 30.035], "max": [30.025, 30.035],
            "mean": [30.025, 30.035], "n": [1, 1],
        })
        figure = heatmap_summary(summary, "temp_C", 0, 30.034, "Prueba", decimals=2)
        axis = figure.axes[0]
        self.assertEqual(axis.images[0].get_array()[0, 0], 30.025)
        self.assertIn("30.03", [item.get_text() for item in axis.texts])
        self.assertIn("⚠ 30.04", [item.get_text() for item in axis.texts])
        coarse = heatmap_summary(summary, "temp_C", 0, 30.034, "Prueba", decimals=1)
        self.assertIn("⚠ 30.0", [item.get_text() for item in coarse.axes[0].texts])
        self.assertEqual([item.get_text() for item in coarse.axes[1].get_yticklabels()], ["30.0"])

    def test_zero_decimals_uses_integer_ticks_but_preserves_actual_limit_positions(self):
        readings = pd.DataFrame({
            "sensor": ["S1", "S1"], "variable": ["temp_C", "temp_C"],
            "timestamp": pd.date_range("2026-11-12", periods=2, freq="5min"), "value": [30.7, 30.8],
        })
        figure = plot_timeseries(readings, "S1", "temp_C", low=30.5, high=31.5, decimals=0)
        axis = figure.axes[0]
        self.assertEqual([line.get_ydata()[0] for line in axis.lines[1:]], [30.5, 31.5])
        self.assertEqual([text.get_text() for text in figure.legends[0].texts],
                         ["S1", "Límite bajo 31", "Límite alto 32"])
        labels = [item.get_text() for item in axis.get_yticklabels()]
        self.assertEqual(len(labels), len(set(labels)))
        self.assertTrue(all(label.lstrip("-").isdigit() for label in labels))

    def test_display_keeps_counts_and_raw_numeric_values(self):
        table = pd.DataFrame({"Temperatura": [32.25], "N": [2]})
        formatted = round_measurements(table, 1)
        self.assertEqual(formatted.at[0, "Temperatura"], 32.3)
        self.assertEqual(formatted.at[0, "N"], 2)
        self.assertEqual(formatted.dtypes.to_dict(), table.dtypes.to_dict())
        self.assertEqual(table.at[0, "Temperatura"], 32.25)
