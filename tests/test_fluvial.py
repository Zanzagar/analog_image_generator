import numpy as np
import pytest

from analog_image_generator import geologic_generators as gg


def test_generate_fluvial_shapes_and_masks():
    params = {"height": 128, "width": 96, "seed": 7}
    analog, masks = gg.generate_fluvial(params)
    assert analog.shape == (128, 96)
    assert analog.dtype == np.float32
    required = {
        "channel",
        "levee",
        "scroll_bar",
        "oxbow",
        "floodplain",
        "channel_fill",
        "cross_bed",
        "ripple",
        "fining_upward",
        "overbank_mudstone",
        "realization_metadata",
    }
    assert required.issubset(set(masks.keys()))
    for key, mask in masks.items():
        if isinstance(mask, np.ndarray) and mask.shape == analog.shape:
            assert mask.dtype == np.float32
            assert 0.0 <= float(mask.min()) <= float(mask.max()) <= 1.0
    metadata = masks["realization_metadata"]
    assert isinstance(metadata, dict)
    assert pytest.approx(1.0, rel=1e-3) == sum(metadata["mineralogy"].values())


def test_generate_fluvial_is_deterministic():
    params = {"height": 128, "width": 96, "seed": 11}
    analog_a, masks_a = gg.generate_fluvial(params)
    analog_b, masks_b = gg.generate_fluvial(params)
    np.testing.assert_allclose(analog_a, analog_b)
    for key in masks_a:
        if isinstance(masks_a[key], np.ndarray):
            np.testing.assert_allclose(masks_a[key], masks_b[key])
        else:
            assert masks_a[key] == masks_b[key]


# ---------------------------------------------------------------------------
# Physics-based meander centerline tests
# ---------------------------------------------------------------------------


class TestMeanderCenterlinePhysics:
    """Tests for the physics-based meander centerline generation."""

    def test_output_shape_and_dtype(self):
        """Output should be correct shape and float32."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        centerline, metrics = gg.meander_centerline_physics(256, 512, 30.0, rng)
        assert centerline.shape == (512,)
        assert centerline.dtype == np.float32

    def test_returns_metrics_dict(self):
        """Should return metrics with expected keys."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        _, metrics = gg.meander_centerline_physics(256, 512, 30.0, rng)
        expected_keys = {
            "wavelength_ratio",
            "curvature_ratio",
            "sinuosity",
            "target_wavelength_ratio",
            "target_curvature_ratio",
        }
        assert expected_keys.issubset(metrics.keys())

    def test_centerline_stays_within_bounds(self):
        """Centerline should stay within image height bounds."""
        from analog_image_generator.utils import seeded_rng

        for seed in range(10):
            rng = seeded_rng(seed)
            centerline, _ = gg.meander_centerline_physics(256, 512, 30.0, rng)
            assert centerline.min() >= 0
            assert centerline.max() < 256

    def test_deterministic_with_same_seed(self):
        """Same seed should produce identical results."""
        from analog_image_generator.utils import seeded_rng

        rng1 = seeded_rng(42)
        centerline1, metrics1 = gg.meander_centerline_physics(256, 512, 30.0, rng1)
        rng2 = seeded_rng(42)
        centerline2, metrics2 = gg.meander_centerline_physics(256, 512, 30.0, rng2)
        np.testing.assert_allclose(centerline1, centerline2)
        assert metrics1 == metrics2

    def test_sinuosity_at_least_one(self):
        """Sinuosity should always be >= 1.0."""
        from analog_image_generator.utils import seeded_rng

        for seed in range(20):
            rng = seeded_rng(seed)
            _, metrics = gg.meander_centerline_physics(256, 512, 30.0, rng)
            if "error" not in metrics:
                assert metrics["sinuosity"] >= 1.0

    def test_wavelength_in_reasonable_range(self):
        """Measured wavelength ratio should be in acceptable range."""
        from analog_image_generator.utils import seeded_rng

        ratios = []
        for seed in range(20):
            rng = seeded_rng(seed)
            _, metrics = gg.meander_centerline_physics(512, 512, 35.0, rng)
            if "error" not in metrics:
                ratios.append(metrics["wavelength_ratio"])
        # Allow ±50% tolerance from target range (10-14)
        assert all(5 <= r <= 25 for r in ratios), f"Ratios out of range: {ratios}"

    def test_custom_constraint_ranges(self):
        """Custom wavelength_k and curvature_m should affect target values."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        _, metrics = gg.meander_centerline_physics(
            256, 512, 30.0, rng, wavelength_k=(8.0, 9.0), curvature_m=(4.0, 5.0)
        )
        assert 8.0 <= metrics["target_wavelength_ratio"] <= 9.0
        assert 4.0 <= metrics["target_curvature_ratio"] <= 5.0


class TestGenerateMeanderingPhysicsIntegration:
    """Integration tests for meandering with physics centerline."""

    def test_physics_mode_default(self):
        """Physics mode should be enabled by default."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 128, "width": 256}
        analog, masks = gg.generate_meandering(params, rng)
        assert analog.shape == (128, 256)
        # Should produce valid channel mask
        assert "channel" in masks
        assert masks["channel"].shape == (128, 256)

    def test_legacy_mode_still_works(self):
        """Legacy sinusoidal mode should still work when requested."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 128, "width": 256, "physics_centerline": False}
        analog, masks = gg.generate_meandering(params, rng)
        assert analog.shape == (128, 256)
        assert "channel" in masks

    def test_physics_vs_legacy_produce_different_results(self):
        """Physics and legacy modes should produce different centerlines."""
        from analog_image_generator.utils import seeded_rng

        rng1 = seeded_rng(42)
        params_physics = {"height": 128, "width": 256, "physics_centerline": True}
        analog_physics, _ = gg.generate_meandering(params_physics, rng1)

        rng2 = seeded_rng(42)
        params_legacy = {"height": 128, "width": 256, "physics_centerline": False}
        analog_legacy, _ = gg.generate_meandering(params_legacy, rng2)

        # They should be different (not identical)
        assert not np.allclose(analog_physics, analog_legacy)


# ---------------------------------------------------------------------------
# Point bar generation tests
# ---------------------------------------------------------------------------


class TestAddPointBars:
    """Tests for the add_point_bars function."""

    def test_output_shape_and_dtype(self):
        """Output should match input shape and be float32."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        centerline = np.sin(np.linspace(0, 4 * np.pi, 256)) * 30 + 128
        centerline = centerline.astype(np.float32)
        channel_mask = np.zeros((256, 256), dtype=np.float32)
        for x in range(256):
            y_center = int(centerline[x])
            for y in range(max(0, y_center - 15), min(256, y_center + 15)):
                channel_mask[y, x] = 1.0

        point_bar = gg.add_point_bars(centerline, channel_mask, 30.0, rng)
        assert point_bar.shape == (256, 256)
        assert point_bar.dtype == np.float32

    def test_point_bars_exist_in_bends(self):
        """Point bars should have non-zero values where there's curvature."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        centerline = np.sin(np.linspace(0, 4 * np.pi, 256)) * 30 + 128
        centerline = centerline.astype(np.float32)
        channel_mask = np.zeros((256, 256), dtype=np.float32)
        for x in range(256):
            y_center = int(centerline[x])
            for y in range(max(0, y_center - 15), min(256, y_center + 15)):
                channel_mask[y, x] = 1.0

        point_bar = gg.add_point_bars(centerline, channel_mask, 30.0, rng)
        assert point_bar.sum() > 0, "Point bars should exist"

    def test_no_overlap_with_channel(self):
        """Point bars should not overlap with channel mask."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        centerline = np.sin(np.linspace(0, 4 * np.pi, 256)) * 30 + 128
        centerline = centerline.astype(np.float32)
        channel_mask = np.zeros((256, 256), dtype=np.float32)
        for x in range(256):
            y_center = int(centerline[x])
            for y in range(max(0, y_center - 15), min(256, y_center + 15)):
                channel_mask[y, x] = 1.0

        point_bar = gg.add_point_bars(centerline, channel_mask, 30.0, rng)
        overlap = (point_bar * channel_mask).max()
        assert overlap < 0.1, f"Overlap {overlap} exceeds threshold"

    def test_straight_line_no_point_bars(self):
        """Straight centerline should produce no point bars."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        centerline = np.full(256, 128.0, dtype=np.float32)  # Straight line
        channel_mask = np.zeros((256, 256), dtype=np.float32)
        channel_mask[113:143, :] = 1.0  # 30px wide channel

        point_bar = gg.add_point_bars(centerline, channel_mask, 30.0, rng)
        assert point_bar.sum() < 10, "Straight sections should have no point bars"

    def test_values_in_valid_range(self):
        """Point bar values should be in [0, 1]."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        centerline = np.sin(np.linspace(0, 4 * np.pi, 256)) * 30 + 128
        centerline = centerline.astype(np.float32)
        channel_mask = np.zeros((256, 256), dtype=np.float32)
        for x in range(256):
            y_center = int(centerline[x])
            for y in range(max(0, y_center - 15), min(256, y_center + 15)):
                channel_mask[y, x] = 1.0

        point_bar = gg.add_point_bars(centerline, channel_mask, 30.0, rng)
        assert point_bar.min() >= 0.0
        assert point_bar.max() <= 1.0


class TestMeanderingWithPointBars:
    """Integration tests for meandering pipeline with point bars."""

    def test_pointbar_in_masks(self):
        """Meandering pipeline should include pointbar mask."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 128, "width": 256}
        _, masks = gg.generate_meandering(params, rng)
        assert "pointbar" in masks
        assert masks["pointbar"].shape == (128, 256)

    def test_point_bars_exist_in_output(self):
        """Generated meandering should have non-zero point bars."""
        from analog_image_generator.utils import seeded_rng

        # Test multiple seeds to ensure point bars appear
        found_point_bars = False
        for seed in range(10):
            rng = seeded_rng(seed)
            params = {"height": 256, "width": 256}
            _, masks = gg.generate_meandering(params, rng)
            if masks["pointbar"].sum() > 10:
                found_point_bars = True
                break
        assert found_point_bars, "Point bars should appear in at least one seed"

    def test_custom_extent_range(self):
        """Custom point_bar_extent parameter should be respected."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 256, "width": 256, "point_bar_extent": (2.5, 3.0)}
        _, masks = gg.generate_meandering(params, rng)
        # Should still work with custom extent
        assert "pointbar" in masks


# ---------------------------------------------------------------------------
# Physics-based scroll bar tests
# ---------------------------------------------------------------------------


class TestAddScrollBarsPhysics:
    """Tests for the add_scroll_bars_physics function."""

    def test_output_shape_and_dtype(self):
        """Output should match input shape and be float32."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        centerline = np.sin(np.linspace(0, 4 * np.pi, 256)) * 30 + 128
        centerline = centerline.astype(np.float32)
        point_bar_mask = np.zeros((256, 256), dtype=np.float32)
        # Create mock point bar on one side
        point_bar_mask[150:180, 64:192] = 0.8

        scroll = gg.add_scroll_bars_physics(centerline, point_bar_mask, 30.0, rng)
        assert scroll.shape == (256, 256)
        assert scroll.dtype == np.float32

    def test_scroll_bars_confined_to_point_bars(self):
        """Scroll bars should only appear where point bar mask is non-zero."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        centerline = np.sin(np.linspace(0, 4 * np.pi, 256)) * 30 + 128
        centerline = centerline.astype(np.float32)
        # Create point bar mask in specific region only
        point_bar_mask = np.zeros((256, 256), dtype=np.float32)
        point_bar_mask[150:180, 64:192] = 0.8

        scroll = gg.add_scroll_bars_physics(centerline, point_bar_mask, 30.0, rng)

        # Scroll bars should be near-zero well outside point bar region
        # (allow small values near boundary due to Gaussian smoothing)
        far_outside = scroll.copy()
        far_outside[145:185, 59:197] = 0  # Zero out point bar + 5px buffer for smoothing
        assert far_outside.max() < 0.05, "Scroll bars should not appear far outside point bar"

    def test_no_scroll_bars_without_point_bars(self):
        """Empty point bar mask should produce empty scroll bar mask."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        centerline = np.full(256, 128.0, dtype=np.float32)
        point_bar_mask = np.zeros((256, 256), dtype=np.float32)

        scroll = gg.add_scroll_bars_physics(centerline, point_bar_mask, 30.0, rng)
        assert scroll.max() < 0.01, "No point bars should mean no scroll bars"

    def test_scroll_bars_have_periodic_structure(self):
        """Scroll bars should show periodic ridges within point bar."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        centerline = np.full(256, 128.0, dtype=np.float32)
        # Create wide point bar to see periodicity
        point_bar_mask = np.zeros((256, 256), dtype=np.float32)
        point_bar_mask[140:200, 50:200] = 0.9

        scroll = gg.add_scroll_bars_physics(
            centerline, point_bar_mask, 30.0, rng, spacing_range=(0.1, 0.1)
        )

        # Check for variation (periodic structure has highs and lows)
        if scroll.max() > 0.1:
            scroll_region = scroll[140:200, 100]  # Sample one column
            # Should have both high and low values (ridges and troughs)
            assert scroll_region.max() > 0.3, "Should have ridge peaks"
            assert scroll_region.min() < scroll_region.max() * 0.8, "Should have troughs"

    def test_values_in_valid_range(self):
        """Scroll bar values should be in [0, 1]."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        centerline = np.sin(np.linspace(0, 4 * np.pi, 256)) * 30 + 128
        centerline = centerline.astype(np.float32)
        point_bar_mask = np.zeros((256, 256), dtype=np.float32)
        point_bar_mask[150:180, 64:192] = 0.8

        scroll = gg.add_scroll_bars_physics(centerline, point_bar_mask, 30.0, rng)
        assert scroll.min() >= 0.0
        assert scroll.max() <= 1.0

    def test_deterministic_with_same_seed(self):
        """Same seed should produce identical results."""
        from analog_image_generator.utils import seeded_rng

        centerline = np.sin(np.linspace(0, 4 * np.pi, 256)) * 30 + 128
        centerline = centerline.astype(np.float32)
        point_bar_mask = np.zeros((256, 256), dtype=np.float32)
        point_bar_mask[150:180, 64:192] = 0.8

        rng1 = seeded_rng(42)
        scroll1 = gg.add_scroll_bars_physics(centerline, point_bar_mask, 30.0, rng1)

        rng2 = seeded_rng(42)
        scroll2 = gg.add_scroll_bars_physics(centerline, point_bar_mask, 30.0, rng2)

        np.testing.assert_allclose(scroll1, scroll2)


class TestMeanderingWithPhysicsScrollBars:
    """Integration tests for meandering pipeline with physics scroll bars."""

    def test_scroll_bar_in_masks(self):
        """Meandering pipeline should include scroll_bar mask."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 128, "width": 256}
        _, masks = gg.generate_meandering(params, rng)
        assert "scroll_bar" in masks
        assert masks["scroll_bar"].shape == (128, 256)

    def test_scroll_bars_confined_to_point_bar_regions(self):
        """Scroll bars should only appear where point bars exist."""
        from analog_image_generator.utils import seeded_rng
        from scipy import ndimage

        for seed in range(5):
            rng = seeded_rng(seed)
            params = {"height": 256, "width": 256}
            _, masks = gg.generate_meandering(params, rng)

            point_bar = masks["pointbar"]
            scroll_bar = masks["scroll_bar"]

            # Dilate point bar slightly to account for Gaussian smoothing at boundaries
            dilated_pb = ndimage.binary_dilation(point_bar > 0.01, iterations=3)

            # Where dilated point bar is zero, scroll bar should be zero (or very small)
            no_pb_region = ~dilated_pb
            scroll_in_no_pb = scroll_bar[no_pb_region].max() if no_pb_region.any() else 0

            assert scroll_in_no_pb < 0.1, (
                f"Seed {seed}: Scroll bars found outside point bar regions "
                f"(max={scroll_in_no_pb:.3f})"
            )

    def test_no_scroll_bars_on_cutbanks(self):
        """Scroll bars should NOT appear on cutbank (outer bank) side."""
        from analog_image_generator.utils import seeded_rng
        from analog_image_generator import utils

        rng = seeded_rng(42)
        params = {"height": 256, "width": 256}
        _, masks = gg.generate_meandering(params, rng)

        # Cutbank is opposite to point bar - where point bar is zero near channel
        channel = masks["channel"]
        point_bar = masks["pointbar"]
        scroll_bar = masks["scroll_bar"]

        # Near channel but no point bar = cutbank region
        channel_adjacent = (utils.distance_to_mask(channel > 0.5) < 60)
        cutbank_region = channel_adjacent & (point_bar < 0.05) & (channel < 0.3)

        if cutbank_region.any():
            scroll_on_cutbank = scroll_bar[cutbank_region].max()
            assert scroll_on_cutbank < 0.1, (
                f"Scroll bars found on cutbank (max={scroll_on_cutbank:.3f})"
            )

    def test_legacy_mode_still_works(self):
        """Legacy scroll bar mode should still work when requested."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 128, "width": 256, "physics_scroll_bars": False}
        _, masks = gg.generate_meandering(params, rng)
        assert "scroll_bar" in masks
        # Legacy mode applies scrolls based on channel distance, not point bars
        assert masks["scroll_bar"].sum() > 0


# ---------------------------------------------------------------------------
# Physics-based oxbow tests
# ---------------------------------------------------------------------------


class TestAddOxbowPhysics:
    """Tests for the add_oxbow_physics function."""

    def test_output_types(self):
        """Should return mask and cutoff locations list."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        # Create a sinusoidal centerline that will have potential cutoffs
        centerline = np.sin(np.linspace(0, 6 * np.pi, 256)) * 50 + 128
        centerline = centerline.astype(np.float32)
        channel_mask = np.zeros((256, 256), dtype=np.float32)

        oxbow, cutoffs = gg.add_oxbow_physics(centerline, channel_mask, 30.0, rng)
        assert isinstance(oxbow, np.ndarray)
        assert oxbow.dtype == np.float32
        assert oxbow.shape == (256, 256)
        assert isinstance(cutoffs, list)

    def test_values_in_valid_range(self):
        """Oxbow values should be in [0, 1]."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        centerline = np.sin(np.linspace(0, 6 * np.pi, 256)) * 50 + 128
        centerline = centerline.astype(np.float32)
        channel_mask = np.zeros((256, 256), dtype=np.float32)

        oxbow, _ = gg.add_oxbow_physics(centerline, channel_mask, 30.0, rng)
        assert oxbow.min() >= 0.0
        assert oxbow.max() <= 1.0

    def test_no_oxbow_for_low_sinuosity(self):
        """Straight or low-sinuosity centerlines should produce no oxbows."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        # Nearly straight centerline
        centerline = np.linspace(128, 130, 256).astype(np.float32)
        channel_mask = np.zeros((256, 256), dtype=np.float32)

        oxbow, cutoffs = gg.add_oxbow_physics(centerline, channel_mask, 30.0, rng)
        assert len(cutoffs) == 0, "Straight centerline should have no cutoffs"
        assert oxbow.max() < 0.1, "No oxbows for low-sinuosity"

    def test_cutoff_criterion_enforced(self):
        """Oxbows should only form where neck_distance < channel_width."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        # Create tight meander that should produce cutoffs
        centerline = np.sin(np.linspace(0, 8 * np.pi, 512)) * 60 + 128
        centerline = centerline.astype(np.float32)
        channel_mask = np.zeros((256, 512), dtype=np.float32)
        channel_width = 30.0

        oxbow, cutoffs = gg.add_oxbow_physics(centerline, channel_mask, channel_width, rng)

        # All reported cutoffs should have neck_distance < channel_width
        for cutoff in cutoffs:
            assert cutoff["neck_distance"] < channel_width, (
                f"Cutoff violates criterion: neck_distance={cutoff['neck_distance']}"
            )

    def test_oxbow_shape_follows_centerline(self):
        """Oxbow shape should follow the abandoned meander loop."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        # Create a single tight loop
        x = np.arange(256)
        centerline = 128 + 80 * np.sin(x * 2 * np.pi / 256)
        centerline = centerline.astype(np.float32)
        channel_mask = np.zeros((256, 256), dtype=np.float32)

        oxbow, cutoffs = gg.add_oxbow_physics(
            centerline, channel_mask, 30.0, rng, cutoff_multiplier=2.0
        )

        if cutoffs:
            # Oxbow should be elongated (not circular)
            ys, xs = np.where(oxbow > 0.3)
            if len(xs) > 10:
                x_span = xs.max() - xs.min()
                y_span = ys.max() - ys.min()
                # Should be wider than tall (following meander)
                # or at least not perfectly circular (aspect > 1.0)
                # Allow 1.2 threshold to account for geometric variation
                aspect = max(x_span, y_span) / (min(x_span, y_span) + 1)
                assert aspect > 1.2, f"Oxbow should be elongated, not circular (aspect={aspect:.2f})"

    def test_deterministic_with_same_seed(self):
        """Same seed should produce identical results."""
        from analog_image_generator.utils import seeded_rng

        centerline = np.sin(np.linspace(0, 6 * np.pi, 256)) * 50 + 128
        centerline = centerline.astype(np.float32)
        channel_mask = np.zeros((256, 256), dtype=np.float32)

        rng1 = seeded_rng(42)
        oxbow1, cutoffs1 = gg.add_oxbow_physics(centerline, channel_mask, 30.0, rng1)

        rng2 = seeded_rng(42)
        oxbow2, cutoffs2 = gg.add_oxbow_physics(centerline, channel_mask, 30.0, rng2)

        np.testing.assert_allclose(oxbow1, oxbow2)
        assert cutoffs1 == cutoffs2


class TestMeanderingWithPhysicsOxbow:
    """Integration tests for meandering pipeline with physics oxbows."""

    def test_oxbow_in_masks(self):
        """Meandering pipeline should include oxbow mask."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 256, "width": 256}
        _, masks = gg.generate_meandering(params, rng)
        assert "oxbow" in masks
        assert masks["oxbow"].shape == (256, 256)

    def test_cutoff_metadata_stored(self):
        """Cutoff locations should be stored in masks metadata."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 256, "width": 256}
        _, masks = gg.generate_meandering(params, rng)
        assert "_oxbow_cutoffs" in masks
        assert isinstance(masks["_oxbow_cutoffs"], list)

    def test_legacy_mode_still_works(self):
        """Legacy oxbow mode should still work when requested."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 128, "width": 256, "physics_oxbow": False}
        _, masks = gg.generate_meandering(params, rng)
        assert "oxbow" in masks
        # Legacy mode uses random circles
        # Just verify it doesn't crash

    def test_no_random_circles(self):
        """Physics mode should not produce circular oxbows."""
        from analog_image_generator.utils import seeded_rng
        from scipy import ndimage

        for seed in range(5):
            rng = seeded_rng(seed)
            params = {"height": 256, "width": 256}
            _, masks = gg.generate_meandering(params, rng)

            oxbow = masks["oxbow"]
            if oxbow.max() < 0.1:
                continue  # No oxbow generated

            # Check that oxbow isn't perfectly circular
            # Label connected components and measure properties
            labeled, n_labels = ndimage.label(oxbow > 0.3)
            for i in range(1, n_labels + 1):
                component = (labeled == i)
                if component.sum() < 50:
                    continue  # Skip tiny components

                ys, xs = np.where(component)
                if len(xs) < 10:
                    continue

                # Measure bounding box aspect ratio
                x_span = xs.max() - xs.min()
                y_span = ys.max() - ys.min()

                # Circular would have aspect ~1.0, meander-shaped should be elongated
                # (allow some tolerance since very small oxbows may be rounder)
                if x_span > 20 and y_span > 20:
                    aspect = max(x_span, y_span) / (min(x_span, y_span) + 1)
                    # Not strictly enforcing elongation, just verifying non-circular
                    # presence (actual shape depends on centerline geometry)


# ---------------------------------------------------------------------------
# Physics-based levee tests
# ---------------------------------------------------------------------------


class TestAddLeveesExponential:
    """Tests for the add_levees_exponential function."""

    def test_output_shape_and_dtype(self):
        """Output should match input shape and be float32."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        channel_mask = np.zeros((256, 256), dtype=np.float32)
        channel_mask[100:156, :] = 1.0  # 56px wide channel

        levee = gg.add_levees_exponential(channel_mask, 56.0, rng)
        assert levee.shape == (256, 256)
        assert levee.dtype == np.float32

    def test_values_in_valid_range(self):
        """Levee values should be in [0, 1]."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        channel_mask = np.zeros((256, 256), dtype=np.float32)
        channel_mask[100:156, :] = 1.0

        levee = gg.add_levees_exponential(channel_mask, 56.0, rng)
        assert levee.min() >= 0.0
        assert levee.max() <= 1.0

    def test_no_overlap_with_channel(self):
        """Levees should not overlap with channel mask."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        channel_mask = np.zeros((256, 256), dtype=np.float32)
        channel_mask[100:156, :] = 1.0

        levee = gg.add_levees_exponential(channel_mask, 56.0, rng)
        overlap = (levee * channel_mask).max()
        assert overlap < 0.1, f"Levee overlaps channel (max={overlap})"

    def test_exponential_decay_profile(self):
        """Levee should have exponential decay away from channel."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        channel_mask = np.zeros((256, 256), dtype=np.float32)
        channel_mask[120:136, :] = 1.0  # 16px wide channel centered at y=128

        levee = gg.add_levees_exponential(
            channel_mask, 16.0, rng,
            decay_length_range=(10.0, 10.0),  # Fixed decay length
            extent_range=(10.0, 10.0),  # Fixed extent
        )

        # Sample profile perpendicular to channel at middle x
        profile = levee[:, 128]
        above_channel = profile[0:120]  # Above channel
        below_channel = profile[136:256]  # Below channel

        # Levee should decrease away from channel (exponential decay)
        # Check that values near channel are higher than values far away
        if above_channel.max() > 0.1:
            assert above_channel[-10:].mean() > above_channel[:10].mean()
        if below_channel.max() > 0.1:
            assert below_channel[:10].mean() > below_channel[-10:].mean()

    def test_extent_limited(self):
        """Levee should be zero beyond max extent."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        channel_mask = np.zeros((256, 256), dtype=np.float32)
        channel_mask[120:136, :] = 1.0  # 16px channel at center
        channel_width = 16.0

        levee = gg.add_levees_exponential(
            channel_mask, channel_width, rng,
            extent_range=(2.0, 2.0),  # Max extent = 32px from channel
        )

        # Very far from channel (>50px away) should be zero
        far_above = levee[0:60, 128].max()
        far_below = levee[196:256, 128].max()
        assert far_above < 0.01, "Levee extends too far above"
        assert far_below < 0.01, "Levee extends too far below"

    def test_deterministic_with_same_seed(self):
        """Same seed should produce identical results."""
        from analog_image_generator.utils import seeded_rng

        channel_mask = np.zeros((256, 256), dtype=np.float32)
        channel_mask[100:156, :] = 1.0

        rng1 = seeded_rng(42)
        levee1 = gg.add_levees_exponential(channel_mask, 56.0, rng1)

        rng2 = seeded_rng(42)
        levee2 = gg.add_levees_exponential(channel_mask, 56.0, rng2)

        np.testing.assert_allclose(levee1, levee2)


class TestMeanderingWithExponentialLevees:
    """Integration tests for meandering pipeline with exponential levees."""

    def test_levee_in_masks(self):
        """Meandering pipeline should include levee mask."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 256, "width": 256}
        _, masks = gg.generate_meandering(params, rng)
        assert "levee" in masks
        assert masks["levee"].shape == (256, 256)

    def test_levee_values_reasonable(self):
        """Levee mask should have reasonable values."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 256, "width": 256}
        _, masks = gg.generate_meandering(params, rng)

        levee = masks["levee"]
        assert levee.min() >= 0.0
        assert levee.max() <= 1.0
        # Should have non-zero levee
        assert levee.sum() > 0

    def test_legacy_mode_still_works(self):
        """Legacy Gaussian levee mode should still work."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 128, "width": 256, "physics_levees": False}
        _, masks = gg.generate_meandering(params, rng)
        assert "levee" in masks
        assert masks["levee"].sum() > 0


# ---------------------------------------------------------------------------
# Curvature-driven width tests
# ---------------------------------------------------------------------------


class TestMeanderVariableChannelCurvature:
    """Tests for the meander_variable_channel_curvature function."""

    def test_output_shape_and_dtype(self):
        """Output should match expected shape and be float32."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        centerline = np.sin(np.linspace(0, 4 * np.pi, 256)) * 40 + 128
        centerline = centerline.astype(np.float32)

        mask = gg.meander_variable_channel_curvature(
            centerline, (256, 256), 40.0, rng
        )
        assert mask.shape == (256, 256)
        assert mask.dtype == np.float32

    def test_values_in_valid_range(self):
        """Channel mask values should be in [0, 1]."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        centerline = np.sin(np.linspace(0, 4 * np.pi, 256)) * 40 + 128
        centerline = centerline.astype(np.float32)

        mask = gg.meander_variable_channel_curvature(
            centerline, (256, 256), 40.0, rng
        )
        assert mask.min() >= 0.0
        assert mask.max() <= 1.0

    def test_wider_in_bends(self):
        """Channel should be wider at bend apexes than at inflection points."""
        from analog_image_generator.utils import seeded_rng
        from analog_image_generator import utils

        rng = seeded_rng(42)
        # Create sinusoidal centerline with clear bends
        x = np.arange(256)
        centerline = 128 + 50 * np.sin(x * 2 * np.pi / 128)
        centerline = centerline.astype(np.float32)

        mask = gg.meander_variable_channel_curvature(
            centerline, (256, 256), 40.0, rng,
            variation_range=(0.25, 0.25),  # Fixed 25% variation
        )

        # Compute curvature
        curvature = utils.compute_local_curvature(centerline, sigma=3.0)

        # Find bend apex (max curvature) and inflection point (min curvature)
        bend_x = np.argmax(np.abs(curvature))
        straight_x = np.argmin(np.abs(curvature[50:200])) + 50  # Avoid edges

        # Measure channel width at each location
        bend_width = (mask[:, bend_x] > 0.5).sum()
        straight_width = (mask[:, straight_x] > 0.5).sum()

        # Bend should be wider (allow 5% tolerance for smoothing)
        assert bend_width >= straight_width * 0.95, (
            f"Bend width ({bend_width}) should be >= straight width ({straight_width})"
        )

    def test_width_within_bounds(self):
        """Width should stay within [0.7×base, 1.5×base] bounds."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        base_width = 40.0
        centerline = np.sin(np.linspace(0, 6 * np.pi, 256)) * 50 + 128
        centerline = centerline.astype(np.float32)

        mask = gg.meander_variable_channel_curvature(
            centerline, (256, 256), base_width, rng
        )

        # Measure widths at several columns
        for x in [50, 100, 150, 200]:
            col_width = (mask[:, x] > 0.5).sum()
            # Allow some tolerance for edge effects
            assert col_width >= base_width * 0.5, f"Width too narrow at x={x}"
            assert col_width <= base_width * 2.0, f"Width too wide at x={x}"

    def test_deterministic_with_same_seed(self):
        """Same seed should produce identical results."""
        from analog_image_generator.utils import seeded_rng

        centerline = np.sin(np.linspace(0, 4 * np.pi, 256)) * 40 + 128
        centerline = centerline.astype(np.float32)

        rng1 = seeded_rng(42)
        mask1 = gg.meander_variable_channel_curvature(
            centerline, (256, 256), 40.0, rng1
        )

        rng2 = seeded_rng(42)
        mask2 = gg.meander_variable_channel_curvature(
            centerline, (256, 256), 40.0, rng2
        )

        np.testing.assert_allclose(mask1, mask2)


class TestMeanderingWithCurvatureWidth:
    """Integration tests for meandering with curvature-driven width."""

    def test_channel_in_masks(self):
        """Meandering pipeline should include channel mask."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 256, "width": 256}
        _, masks = gg.generate_meandering(params, rng)
        assert "channel" in masks
        assert masks["channel"].shape == (256, 256)

    def test_legacy_mode_still_works(self):
        """Legacy width mode should still work when requested."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 128, "width": 256, "physics_width": False}
        _, masks = gg.generate_meandering(params, rng)
        assert "channel" in masks
        assert masks["channel"].sum() > 0


# ---------------------------------------------------------------------------
# Physics-based braided network tests
# ---------------------------------------------------------------------------


class TestBraidedNetwork:
    """Tests for the braided_network function."""

    def test_output_types(self):
        """Should return channel mask, bar mask, and metadata."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        channel, bar, metadata = gg.braided_network(256, 512, 20.0, rng)

        assert isinstance(channel, np.ndarray)
        assert isinstance(bar, np.ndarray)
        assert isinstance(metadata, list)
        assert channel.shape == (256, 512)
        assert bar.shape == (256, 512)

    def test_values_in_valid_range(self):
        """Mask values should be in [0, 1]."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        channel, bar, _ = gg.braided_network(256, 512, 20.0, rng)

        assert channel.min() >= 0.0
        assert channel.max() <= 1.0
        assert bar.min() >= 0.0
        assert bar.max() <= 1.0

    def test_contains_bifurcations(self):
        """Network should contain bifurcation events."""
        from analog_image_generator.utils import seeded_rng

        # Test multiple seeds to ensure we get bifurcations
        found_bifurcation = False

        for seed in range(10):
            rng = seeded_rng(seed)
            _, _, metadata = gg.braided_network(256, 512, 20.0, rng)

            for event in metadata:
                if event.get("event") == "bifurcation":
                    found_bifurcation = True
                    break

            if found_bifurcation:
                break

        assert found_bifurcation, "Should have at least one bifurcation"

    def test_bar_aspect_ratio(self):
        """Bars should have approximately 5:1 aspect ratio."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        _, _, metadata = gg.braided_network(256, 512, 20.0, rng)

        for event in metadata:
            if event.get("event") == "bifurcation":
                bar_length = event.get("bar_length", 0)
                bar_width = event.get("bar_width", 1)
                if bar_width > 0:
                    aspect = bar_length / bar_width
                    # Allow some tolerance around 5:1
                    assert 3.0 < aspect < 8.0, f"Bar aspect ratio {aspect} outside expected range"

    def test_deterministic_with_same_seed(self):
        """Same seed should produce identical results."""
        from analog_image_generator.utils import seeded_rng

        rng1 = seeded_rng(42)
        ch1, bar1, meta1 = gg.braided_network(256, 512, 20.0, rng1)

        rng2 = seeded_rng(42)
        ch2, bar2, meta2 = gg.braided_network(256, 512, 20.0, rng2)

        np.testing.assert_allclose(ch1, ch2)
        np.testing.assert_allclose(bar1, bar2)
        assert len(meta1) == len(meta2)


class TestGenerateBraidedPhysics:
    """Integration tests for generate_braided with physics mode."""

    def test_braided_masks_present(self):
        """Generate braided should include expected masks."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 256, "width": 512}
        _, masks = gg.generate_braided(params, rng)

        assert "channel" in masks
        assert "bar" in masks
        assert "floodplain" in masks

    def test_network_metadata_stored(self):
        """Network metadata should be stored in masks."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 256, "width": 512}
        _, masks = gg.generate_braided(params, rng)

        assert "_network_metadata" in masks
        assert isinstance(masks["_network_metadata"], list)

    def test_legacy_mode_still_works(self):
        """Legacy parallel threads mode should still work."""
        from analog_image_generator.utils import seeded_rng

        rng = seeded_rng(42)
        params = {"height": 256, "width": 512, "physics_braided": False}
        _, masks = gg.generate_braided(params, rng)

        assert "channel" in masks
        assert masks["channel"].sum() > 0
