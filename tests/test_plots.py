import unittest

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from core.plots import TEMPERATURE_PALETTE_COLORS, heatmap_summary, plot_timeseries


class ProfileGraphTests(unittest.TestCase):
    def tearDown(self):
        plt.close("all")

    def test_visible_acceptance_limits_and_shading_with_no_excursions(self):
        for variable, measurements, low, high in (
            ("temp_C", [31.0, 32.0], 30, 35),
            ("rh_pct", [47.0, 48.0], 30, 65),
        ):
            with self.subTest(variable=variable):
                readings = pd.DataFrame({
                    "sensor": ["S1", "S1"], "variable": variable,
                    "timestamp": pd.to_datetime(["2026-11-12 10:00", "2026-11-12 10:05"]),
                    "value": measurements,
                })
                ax = plot_timeseries(readings, "S1", variable, low=low, high=high).axes[0]
                self.assertLess(ax.get_ylim()[0], low)
                self.assertGreater(ax.get_ylim()[1], high)
                self.assertEqual([line.get_ydata()[0] for line in ax.lines if line.get_linestyle() == "--"],
                                 [low, high])
                self.assertEqual(len(ax.patches), 2)
                no_shade = plot_timeseries(readings, "S1", variable, low=low, high=high, shade_outside=False)
                self.assertEqual(len(no_shade.axes[0].patches), 0)
                self.assertEqual(len(no_shade.axes[0].lines), 3)

    def test_heatmap_centers_on_weighted_profile_mean_and_is_relative(self):
        colors_by_profile = []
        for offset, variable in ((0, "temp_C"), (-90, "temp_C")):
            summary = pd.DataFrame({
                "sensor": ["S1", "S2"], "min": [30.0 + offset, 32.0 + offset],
                "max": [32.0 + offset, 36.0 + offset], "mean": [31.0 + offset, 34.0 + offset],
                "n": [1, 3],
            })
            image = heatmap_summary(summary, variable, None, None, "Prueba").axes[0].images[0]
            self.assertAlmostEqual(image.norm.vcenter, 33.25 + offset)
            self.assertAlmostEqual(image.norm(33.25 + offset), 0.5)
            colors_by_profile.append([image.cmap(image.norm(value))[:3]
                                      for value in (30 + offset, 33.25 + offset, 36 + offset)])
        for palette in colors_by_profile:
            from matplotlib.colors import to_rgb
            expected = [to_rgb(color) for color in TEMPERATURE_PALETTE_COLORS["perfil_relativo"]]
            np.testing.assert_allclose(palette, expected)

    def test_constant_profile_stays_neutral(self):
        summary = pd.DataFrame({"sensor": ["S1"], "min": [32.1], "max": [32.1], "mean": [32.1], "n": [10]})
        image = heatmap_summary(summary, "temp_C", None, None, "Prueba").axes[0].images[0]
        from matplotlib.colors import to_rgb
        np.testing.assert_allclose(image.cmap(image.norm(32.1))[:3],
                                   to_rgb(TEMPERATURE_PALETTE_COLORS["perfil_relativo"][1]))

    def test_humidity_restores_original_sequential_palette(self):
        summary = pd.DataFrame({
            "sensor": ["S1", "S2"], "min": [30.0, 40.0],
            "max": [60.0, 70.0], "mean": [35.0, 45.0], "n": [1, 9],
        })
        image = heatmap_summary(summary, "rh_pct", 30, 65, "Humedad").axes[0].images[0]
        values = np.array([30.0, 40.0, 50.0, 60.0, 70.0])
        expected = plt.get_cmap("YlGnBu")([0.0, 0.25, 0.5, 0.75, 1.0])
        np.testing.assert_allclose(image.to_rgba(values), expected)

    def test_temperature_and_humidity_reject_each_others_palettes(self):
        summary = pd.DataFrame({"sensor": ["S1"], "min": [30.0], "max": [60.0], "mean": [40.0]})
        for variable, palette in (("temp_C", "YlGnBu"), ("rh_pct", "coolwarm"),
                                  ("temp_C", "Blues"), ("rh_pct", "bwr")):
            with self.subTest(variable=variable, palette=palette):
                with self.assertRaisesRegex(ValueError, "no está permitida"):
                    heatmap_summary(summary, variable, None, None, "Prueba", palette_name=palette)
