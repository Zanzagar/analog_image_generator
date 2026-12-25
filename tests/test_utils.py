import numpy as np
import pytest

from analog_image_generator import utils


def test_seeded_rng_is_deterministic():
    rng_a = utils.seeded_rng(123)
    rng_b = utils.seeded_rng(123)
    assert np.allclose(rng_a.random(5), rng_b.random(5))


def test_rng_for_env_derives_distinct_streams():
    rng_fluvial = utils.rng_for_env("fluvial", base_seed=1)
    rng_aeolian = utils.rng_for_env("aeolian", base_seed=1)
    assert not np.allclose(rng_fluvial.random(3), rng_aeolian.random(3))


def test_make_field_and_normalized_coords_shapes():
    field = utils.make_field(2, 3, fill=0.25)
    assert field.shape == (2, 3)
    assert np.allclose(field, 0.25)
    yy, xx = utils.normalized_coords(2, 3, space="01")
    assert yy.min() == pytest.approx(0.0)
    assert yy.max() == pytest.approx(1.0)
    assert xx.shape == (2, 3)


def test_distance_helpers_behave():
    mask = np.zeros((3, 3), dtype=bool)
    mask[1, 1] = True
    dist = utils.distance_to_mask(mask)
    assert dist[1, 1] == pytest.approx(0.0)
    signed = utils.signed_distance(mask)
    assert signed[1, 1] <= 0.0
    assert signed[0, 0] > 0.0


def test_blend_masks_weighted():
    m1 = np.zeros((2, 2), dtype=np.float32)
    m2 = np.ones((2, 2), dtype=np.float32)
    blended = utils.blend_masks([m1, m2], weights=[1, 3])
    assert blended.min() >= 0.0
    assert blended.max() <= 1.0
    assert blended[0, 0] == pytest.approx(0.75)


def test_boolean_stack_to_rgb_and_metadata():
    masks = {
        "channel": np.ones((2, 2), dtype=bool),
        "floodplain": np.zeros((2, 2), dtype=bool),
    }
    palette = utils.palette_for_env("fluvial")
    rgb = utils.boolean_stack_to_rgb(masks, palette)
    assert rgb.shape == (2, 2, 3)
    metadata = utils.mask_metadata(masks["channel"])
    assert metadata == {"dtype": "float32", "height": 2, "width": 2}


def test_palette_for_env_unknown():
    with pytest.raises(ValueError):
        utils.palette_for_env("unknown")


# ---------------------------------------------------------------------------
# Geometric helper function tests (physics-based generation)
# ---------------------------------------------------------------------------


class TestComputeLocalCurvature:
    """Tests for compute_local_curvature."""

    def test_straight_line_zero_curvature(self):
        """Straight line should have zero curvature everywhere."""
        y = np.linspace(0, 10, 100).astype(np.float32)
        curv = utils.compute_local_curvature(y, sigma=0)
        assert np.allclose(curv, 0.0, atol=1e-6)

    def test_sinusoid_alternating_sign(self):
        """Sinusoid curvature alternates sign at inflection points."""
        x = np.linspace(0, 4 * np.pi, 200)
        y = np.sin(x).astype(np.float32)
        curv = utils.compute_local_curvature(y, sigma=1.0)
        # Check alternating sign at peaks/troughs
        # Peak at x=π/2 (index~25) should have negative curvature
        # Trough at x=3π/2 (index~75) should have positive curvature
        assert curv[25] < 0  # concave down at peak
        assert curv[75] > 0  # concave up at trough

    def test_invalid_input_1d(self):
        """Non-1D input should raise ValueError."""
        with pytest.raises(ValueError, match="1D"):
            utils.compute_local_curvature(np.zeros((10, 10), dtype=np.float32))

    def test_too_short_raises(self):
        """Input with fewer than 3 points should raise."""
        with pytest.raises(ValueError, match="at least 3"):
            utils.compute_local_curvature(np.array([1.0, 2.0], dtype=np.float32))


class TestComputeArcAngle:
    """Tests for compute_arc_angle."""

    def test_half_circle_arc(self):
        """λ/2R = 1.0 yields arc angle of π (180°)."""
        angle = utils.compute_arc_angle(wavelength=100.0, radius=50.0)
        assert angle == pytest.approx(np.pi, rel=1e-6)

    def test_quarter_wavelength_ratio(self):
        """λ/2R = 0.5 yields arc angle of 2*arcsin(0.5) = π/3."""
        angle = utils.compute_arc_angle(wavelength=50.0, radius=50.0)
        expected = 2 * np.arcsin(0.5)  # π/3 ≈ 60°
        assert angle == pytest.approx(expected, rel=1e-6)

    def test_invalid_inputs(self):
        """Negative or zero inputs should raise."""
        with pytest.raises(ValueError):
            utils.compute_arc_angle(wavelength=0, radius=50)
        with pytest.raises(ValueError):
            utils.compute_arc_angle(wavelength=100, radius=-10)


class TestGenerateCircularArc:
    """Tests for generate_circular_arc."""

    def test_output_shape(self):
        """Output shape should be (num_points, 2)."""
        arc = utils.generate_circular_arc(
            start_pos=(0, 0), radius=50, arc_angle=np.pi / 2,
            sign=1, initial_direction=0, num_points=25
        )
        assert arc.shape == (25, 2)

    def test_quarter_arc_endpoints(self):
        """Quarter circle from (0,0) heading right, bending left."""
        arc = utils.generate_circular_arc(
            start_pos=(0, 0), radius=10, arc_angle=np.pi / 2,
            sign=1, initial_direction=0, num_points=50
        )
        # Start should be at (0, 0)
        assert arc[0, 0] == pytest.approx(0, abs=1e-4)
        assert arc[0, 1] == pytest.approx(0, abs=1e-4)
        # End of quarter arc: should be roughly at (10, 10)
        # For left bend from +x direction: center is at (0, 10)
        # End should be at (10, 10) after 90° arc
        assert arc[-1, 0] == pytest.approx(10, abs=0.5)
        assert arc[-1, 1] == pytest.approx(10, abs=0.5)

    def test_invalid_radius(self):
        """Negative radius should raise."""
        with pytest.raises(ValueError):
            utils.generate_circular_arc(
                start_pos=(0, 0), radius=-10, arc_angle=np.pi,
                sign=1, initial_direction=0
            )


class TestMeasureWavelength:
    """Tests for measure_wavelength."""

    def test_known_sinusoid_period(self):
        """Sinusoid with 2 complete periods over 200 points → λ ≈ 100."""
        x = np.linspace(0, 4 * np.pi, 200)
        y = np.sin(x).astype(np.float32)
        wl = utils.measure_wavelength(y)
        # 2 periods over 200 points → wavelength ≈ 100 samples
        assert wl == pytest.approx(100, rel=0.1)

    def test_straight_line_fallback(self):
        """Straight line with no crossings returns full length."""
        y = np.ones(100, dtype=np.float32) * 5
        wl = utils.measure_wavelength(y)
        assert wl == 100  # Full length fallback

    def test_invalid_input(self):
        """Non-1D or too-short input should raise."""
        with pytest.raises(ValueError):
            utils.measure_wavelength(np.zeros((10, 10), dtype=np.float32))
        with pytest.raises(ValueError):
            utils.measure_wavelength(np.array([1, 2, 3], dtype=np.float32))


class TestMeasureSinuosity:
    """Tests for measure_sinuosity."""

    def test_straight_line_sinuosity_one(self):
        """Perfectly straight line should have sinuosity = 1.0."""
        y = np.zeros(100, dtype=np.float32)
        s = utils.measure_sinuosity(y)
        assert s == pytest.approx(1.0, rel=1e-6)

    def test_high_amplitude_sinusoid(self):
        """High amplitude sinusoid should have sinuosity > 1."""
        x = np.linspace(0, 2 * np.pi, 100)
        y = (20 * np.sin(x)).astype(np.float32)  # Amplitude 20
        s = utils.measure_sinuosity(y)
        assert s > 1.0

    def test_sinuosity_lower_bound(self):
        """Sinuosity should never be less than 1.0."""
        rng = np.random.default_rng(42)
        y = rng.normal(0, 1, 100).astype(np.float32)
        s = utils.measure_sinuosity(y)
        assert s >= 1.0

    def test_invalid_input(self):
        """Non-1D or too-short input should raise."""
        with pytest.raises(ValueError):
            utils.measure_sinuosity(np.zeros((10, 10), dtype=np.float32))
        with pytest.raises(ValueError):
            utils.measure_sinuosity(np.array([1], dtype=np.float32))


class TestMeasureRadiusOfCurvature:
    """Tests for measure_radius_of_curvature."""

    def test_straight_line_infinite_radius(self):
        """Straight line should have infinite radius of curvature."""
        y = np.zeros(100, dtype=np.float32)
        median_rc, mean_rc = utils.measure_radius_of_curvature(y, sigma=0)
        assert median_rc == float("inf")
        assert mean_rc == float("inf")

    def test_sinusoid_finite_radius(self):
        """Sinusoid should have finite measurable radius."""
        x = np.linspace(0, 4 * np.pi, 200)
        y = (10 * np.sin(x)).astype(np.float32)
        median_rc, mean_rc = utils.measure_radius_of_curvature(y, sigma=2.0)
        assert median_rc > 0 and median_rc < float("inf")
        assert mean_rc > 0 and mean_rc < float("inf")

    def test_returns_tuple(self):
        """Should return (median, mean) tuple."""
        y = np.sin(np.linspace(0, 4 * np.pi, 100)).astype(np.float32)
        result = utils.measure_radius_of_curvature(y)
        assert isinstance(result, tuple)
        assert len(result) == 2

    def test_invalid_input(self):
        """Non-1D or too-short input should raise."""
        with pytest.raises(ValueError):
            utils.measure_radius_of_curvature(np.zeros((10, 10), dtype=np.float32))
        with pytest.raises(ValueError):
            utils.measure_radius_of_curvature(np.array([1, 2, 3, 4], dtype=np.float32))
