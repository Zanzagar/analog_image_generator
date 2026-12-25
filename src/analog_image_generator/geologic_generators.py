"""Core geologic generators with notebook/document anchors for traceability."""

from __future__ import annotations

from dataclasses import dataclass, field
from math import pi
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

from . import utils
from .stacked_channels import build_stacked_fluvial

Array = NDArray[np.float32]


# ---------------------------------------------------------------------------
# Braided Network Dataclass
# ---------------------------------------------------------------------------


@dataclass
class BraidedChannel:
    """Track state of a single channel in braided network."""

    y: float  # Current y position (cross-stream)
    width: float  # Channel width in pixels
    flow: float = 1.0  # Relative flow (0-1), used for weighted merging
    active: bool = True  # Whether channel is still active

_MEANDER_DEFAULTS: dict[str, float | int] = {
    "height": 512,
    "width": 512,
    "seed": 42,
    "n_control_points": 6,
    "amplitude_range": (0.08, 0.22),
    "drift_fraction": 0.08,
    "channel_width_min": 26.0,
    "channel_width_max": 46.0,
    "levee_iterations": 5,
    "scroll_lambda_px": 28.0,
    "oxbow_probability": 0.25,
    "floodplain_noise": 0.08,
}

_BRAIDED_DEFAULTS: dict[str, float | int] = {
    "height": 512,
    "width": 512,
    "seed": 42,
    "style": "braided",
    "thread_count": 5,
    "mean_thread_width": 18.0,
    "bar_spacing_factor": 4.2,
    "chute_frequency": 0.35,
    "floodplain_noise": 0.05,
}

_ANASTO_DEFAULTS: dict[str, float | int] = {
    "height": 512,
    "width": 512,
    "seed": 42,
    "style": "anastomosing",
    "branch_count": 3,
    "levee_width_px": 6.0,
    "levee_height_scale": 0.65,
    "marsh_fraction": 0.45,
    "fan_length_px": 35.0,
    "floodplain_noise": 0.04,
}


def generate_fluvial(params: dict) -> tuple[Array, dict[str, Array]]:
    """Return grayscale analog and masks for fluvial environments."""

    params = params or {}
    # Allow UI sliders that emit amplitude_min / amplitude_max to feed amplitude_range
    if "amplitude_min" in params and "amplitude_max" in params:
        params["amplitude_range"] = (float(params["amplitude_min"]), float(params["amplitude_max"]))

    mode = params.get("mode", "single").lower()
    if mode == "stacked":
        return build_stacked_fluvial(params)

    style = params.get("style", "meandering").lower()
    if style == "braided":
        cfg = {**_BRAIDED_DEFAULTS, **params}
        rng = utils.seeded_rng(int(cfg.get("seed", 42)))
        return generate_braided(cfg, rng)
    if style == "anastomosing":
        cfg = {**_ANASTO_DEFAULTS, **params}
        rng = utils.seeded_rng(int(cfg.get("seed", 42)))
        return generate_anastomosing(cfg, rng)

    cfg = {**_MEANDER_DEFAULTS, **params}
    rng = utils.seeded_rng(int(cfg.get("seed", 42)))
    return generate_meandering(cfg, rng)


def generate_aeolian(params: dict) -> tuple[Array, dict[str, Array]]:
    """Return grayscale analog and masks for aeolian environments."""
    raise NotImplementedError("Implemented during aeolian-v1 milestone.")


def generate_estuarine(params: dict) -> tuple[Array, dict[str, Array]]:
    """Return grayscale analog and masks for estuarine environments."""
    raise NotImplementedError("Implemented during estuarine-v1 milestone.")


def generate_meandering(params: dict, rng: np.random.Generator) -> tuple[Array, Dict[str, Array]]:
    """Orchestrate the meandering pipeline (GEOLOGIC_RULES meandering anchors)."""

    height = int(params.get("height", _MEANDER_DEFAULTS["height"]))
    width = int(params.get("width", _MEANDER_DEFAULTS["width"]))

    w_min = float(params.get("channel_width_min", 25.0))
    w_max = float(params.get("channel_width_max", 45.0))
    if w_max < w_min:
        w_min, w_max = w_max, w_min

    # Use physics-based centerline generation by default
    use_physics = params.get("physics_centerline", True)
    centerline_metrics: dict = {}

    if use_physics:
        # Physics-based arc generation with λ = 10-14×W and R_c = 2-3×W
        channel_width = (w_min + w_max) / 2.0
        centerline, centerline_metrics = meander_centerline_physics(
            height,
            width,
            channel_width,
            rng,
            wavelength_k=_as_pair(params.get("wavelength_k", (10.0, 14.0))),
            curvature_m=_as_pair(params.get("curvature_m", (2.0, 3.0))),
        )
    else:
        # Legacy sinusoidal generation
        amp_range = _as_pair(params.get("amplitude_range", _MEANDER_DEFAULTS["amplitude_range"]))
        drift_frac = float(params.get("drift_fraction", _MEANDER_DEFAULTS["drift_fraction"]))
        centerline = meander_centerline(
            height,
            width,
            int(params.get("n_control_points", 6)),
            amp_range,
            drift_frac,
            rng,
        )
    # Use physics-based curvature-driven width by default
    mean_channel_width = (w_min + w_max) / 2.0
    use_physics_width = params.get("physics_width", True)
    if use_physics_width:
        channel_mask = meander_variable_channel_curvature(
            centerline,
            (height, width),
            mean_channel_width,
            rng,
            variation_range=_as_pair(params.get("width_variation_range", (0.15, 0.30))),
        )
    else:
        # Legacy arbitrary interpolation
        channel_mask = meander_variable_channel(
            centerline,
            (height, width),
            w_min,
            w_max,
            rng,
        )

    # Generate point bars on inner banks of bends (physics-based)
    point_bar_mask = add_point_bars(
        centerline,
        channel_mask,
        mean_channel_width,
        rng,
        extent_range=_as_pair(params.get("point_bar_extent", (1.5, 2.0))),
    )

    # Use physics-based exponential levee by default
    use_physics_levees = params.get("physics_levees", True)
    if use_physics_levees:
        levee_mask = add_levees_exponential(
            channel_mask,
            mean_channel_width,
            rng,
            h0=float(params.get("levee_h0", 1.0)),
            decay_length_range=_as_pair(params.get("levee_decay_range", (5.0, 15.0))),
            extent_range=_as_pair(params.get("levee_extent_range", (3.0, 5.0))),
        )
    else:
        # Legacy Gaussian blur method
        levee_mask = add_levees(channel_mask, int(params.get("levee_iterations", 5)))

    # Use physics-based scroll bars by default (confined to point bar regions)
    use_physics_scrolls = params.get("physics_scroll_bars", True)
    if use_physics_scrolls:
        scroll_mask = add_scroll_bars_physics(
            centerline,
            point_bar_mask,
            mean_channel_width,
            rng,
            spacing_range=_as_pair(params.get("scroll_spacing_range", (0.05, 0.15))),
        )
    else:
        # Legacy behavior (incorrect - applies to cutbanks too)
        scroll_mask = add_scroll_bars(channel_mask, float(params.get("scroll_lambda_px", 28.0)))

    # Use physics-based oxbow generation by default
    use_physics_oxbow = params.get("physics_oxbow", True)
    cutoff_locations: list = []
    if use_physics_oxbow:
        oxbow_mask, cutoff_locations = add_oxbow_physics(
            centerline,
            channel_mask,
            mean_channel_width,
            rng,
            cutoff_multiplier=float(params.get("oxbow_cutoff_multiplier", 1.0)),
            min_loop_length=int(params.get("oxbow_min_loop_length", 50)),
        )
    else:
        # Legacy behavior (random circle placement)
        oxbow_mask = add_oxbow(
            centerline,
            (height, width),
            float(params.get("oxbow_probability", 0.25)),
            rng,
        )

    floodplain_mask = np.clip(
        1.0 - np.clip(channel_mask + oxbow_mask + point_bar_mask, 0.0, 1.0), 0.0, 1.0
    )

    masks: Dict[str, Array] = {
        "channel": channel_mask,
        "pointbar": point_bar_mask,
        "levee": levee_mask,
        "scroll_bar": scroll_mask,
        "oxbow": oxbow_mask,
        "floodplain": floodplain_mask,
        "_oxbow_cutoffs": cutoff_locations,  # Metadata for validation
    }

    base_gray = (
        channel_mask * 0.65
        + point_bar_mask * 0.55
        + levee_mask * 0.2
        + scroll_mask * 0.1
        + oxbow_mask * 0.15
        + floodplain_mask * 0.35
    )
    analog, masks = compose_meandering(
        base_gray,
        masks,
        float(params.get("floodplain_noise", 0.08)),
        rng,
    )
    analog, masks = apply_sedimentary_overlays(analog, masks, rng, env="meandering", params=params)
    return analog, masks


def generate_braided(params: dict, rng: np.random.Generator) -> tuple[Array, Dict[str, Array]]:
    """Orchestrate braided belt generation (GEOLOGIC_RULES braided anchors)."""

    height = int(params.get("height", _BRAIDED_DEFAULTS["height"]))
    width = int(params.get("width", _BRAIDED_DEFAULTS["width"]))
    thread_count = int(params.get("thread_count", _BRAIDED_DEFAULTS["thread_count"]))
    mean_width = float(params.get("mean_thread_width", _BRAIDED_DEFAULTS["mean_thread_width"]))
    bar_spacing = float(params.get("bar_spacing_factor", _BRAIDED_DEFAULTS["bar_spacing_factor"]))
    chute_freq = float(params.get("chute_frequency", _BRAIDED_DEFAULTS["chute_frequency"]))

    # Use physics-based braided network by default
    use_physics_braided = params.get("physics_braided", True)

    if use_physics_braided:
        # Physics-based bifurcation-confluence network
        channel_mask, bar_mask, network_metadata = braided_network(
            height, width, mean_width, rng,
            bifurcation_spacing_range=_as_pair(params.get("bifurcation_spacing", (4.0, 5.0))),
            bar_aspect_ratio=float(params.get("bar_aspect_ratio", 5.0)),
            bifurcation_probability=float(params.get("bifurcation_probability", 0.6)),
            confluence_distance=float(params.get("confluence_distance", 2.0)),
            initial_channel_count=int(params.get("initial_channel_count", 2)),
        )
        # Generate chutes between channels
        chute_mask = np.zeros((height, width), dtype=np.float32)
        # Simple chute approximation: thin connections where channels are close
        dist_to_channel = utils.distance_to_mask(channel_mask > 0.5)
        potential_chutes = (dist_to_channel > mean_width * 0.5) & (dist_to_channel < mean_width * 1.5)
        chute_mask = potential_chutes.astype(np.float32) * rng.uniform(0.3, 0.5)
        chute_mask = ndimage.gaussian_filter(chute_mask, sigma=2.0)
        chute_mask = chute_mask * (rng.random((height, width)) < chute_freq)
    else:
        # Legacy parallel sinusoidal threads
        thread_masks, thread_info, centerlines = braided_threads(
            height, width, thread_count, mean_width, rng
        )
        channel_mask = np.clip(np.sum(thread_masks, axis=0), 0.0, 1.0)
        bar_mask = seed_bars(thread_masks, thread_info, bar_spacing, rng, (height, width))
        chute_mask = add_chutes(centerlines, thread_info, chute_freq, rng, (height, width))
        network_metadata = []

    floodplain_mask = np.clip(
        1.0 - np.clip(channel_mask + bar_mask + chute_mask, 0.0, 1.0), 0.0, 1.0
    )

    masks: Dict[str, Array] = {
        "channel": channel_mask,
        "bar": bar_mask,
        "chute": chute_mask,
        "floodplain": floodplain_mask,
        "_network_metadata": network_metadata,  # Store bifurcation/confluence events
    }
    gray = channel_mask * 0.6 + bar_mask * 0.25 + chute_mask * 0.15 + floodplain_mask * 0.45
    analog, masks = compose_braided(
        gray,
        masks,
        float(params.get("floodplain_noise", _BRAIDED_DEFAULTS["floodplain_noise"])),
        rng,
    )
    analog, masks = apply_sedimentary_overlays(analog, masks, rng, env="braided", params=params)
    return analog, masks


def generate_anastomosing(params: dict, rng: np.random.Generator) -> tuple[Array, Dict[str, Array]]:
    """Build anastomosing belts (GEOLOGIC_RULES anastomosing anchors)."""

    height = int(params.get("height", _ANASTO_DEFAULTS["height"]))
    width = int(params.get("width", _ANASTO_DEFAULTS["width"]))
    branch_count = int(params.get("branch_count", _ANASTO_DEFAULTS["branch_count"]))
    levee_width = float(params.get("levee_width_px", _ANASTO_DEFAULTS["levee_width_px"]))
    levee_scale = float(params.get("levee_height_scale", _ANASTO_DEFAULTS["levee_height_scale"]))
    marsh_fraction = float(params.get("marsh_fraction", _ANASTO_DEFAULTS["marsh_fraction"]))
    fan_length = float(params.get("fan_length_px", _ANASTO_DEFAULTS["fan_length_px"]))

    branch_mask, centerlines, branch_info = anasto_paths(height, width, branch_count, rng)
    levee_mask = add_levees_narrow(branch_mask, levee_width, levee_scale)
    marsh_mask, overbank_mask, wetland_water = make_marsh(
        branch_mask, marsh_fraction, rng, (height, width)
    )
    breach_points = _select_breach_points(branch_mask, rng)
    fan_mask, fan_intensity = seed_fans(breach_points, fan_length, rng, (height, width))

    masks: Dict[str, Array] = {
        "branch_channel": branch_mask,
        "levee": levee_mask,
        "marsh": marsh_mask,
        "fan": fan_mask,
        "overbank": overbank_mask,
        "wetland_water": wetland_water,
    }
    gray = (
        branch_mask * 0.55
        + levee_mask * 0.35
        + fan_intensity * 0.4
        + marsh_mask * 0.25
        + overbank_mask * 0.2
    )
    analog, masks = compose_anasto(
        gray,
        masks,
        float(params.get("floodplain_noise", _ANASTO_DEFAULTS["floodplain_noise"])),
        rng,
    )
    masks["_metadata_branch_stability"] = np.array([1.0 / max(branch_count, 1)], dtype=np.float32)
    analog, masks = apply_sedimentary_overlays(analog, masks, rng, env="anastomosing", params=params)
    return analog, masks


def meander_centerline(
    height: int,
    width: int,
    n_ctrl: int,
    amp_range: Tuple[float, float],
    drift_frac: float,
    rng: np.random.Generator,
) -> Array:
    """Sinuous belt centerline from control points (anchor-fluvial-meander-centerline).

    NOTE: This is the legacy sinusoidal implementation. For physics-based generation,
    use meander_centerline_physics() which enforces λ = 10-14×W and R_c = 2-3×W.
    """

    n_ctrl = max(3, n_ctrl)
    ctrl_x = np.linspace(0, width - 1, n_ctrl)
    base_y = np.full(n_ctrl, height / 2.0, dtype=np.float32)
    drift_scale = drift_frac * height * 0.5
    drift = rng.normal(0.0, drift_scale, size=n_ctrl)
    base_y = np.clip(base_y + np.cumsum(drift), height * 0.2, height * 0.8)
    amp_low, amp_high = sorted((float(amp_range[0]), float(amp_range[1])))
    amps = rng.uniform(amp_low, amp_high, size=n_ctrl) * height
    phase = rng.uniform(0, 2 * pi)
    modulation = np.sin(np.linspace(0, 2 * pi, n_ctrl) + phase) * amps
    ctrl_y = np.clip(base_y + modulation, 0, height - 1)
    samples = np.arange(width)
    centerline = np.interp(samples, ctrl_x, ctrl_y)
    return centerline.astype(np.float32)


def meander_centerline_physics(
    height: int,
    width: int,
    channel_width: float,
    rng: np.random.Generator,
    *,
    wavelength_k: Tuple[float, float] = (10.0, 14.0),
    curvature_m: Tuple[float, float] = (2.0, 3.0),
) -> Tuple[Array, dict]:
    """Generate meander centerline with physics constraints (anchor-fluvial-meander-centerline-physics).

    Implements Leopold & Wolman (1960) empirical relationships:
        G1: λ = k × W, where k ∈ [10, 14]
        G2: R_c = m × W, where m ∈ [2, 3]
        G5: Bends are circular arcs, not sinusoids

    Args:
        height: Image height in pixels
        width: Image width in pixels
        channel_width: Bankfull channel width in pixels
        rng: Random number generator
        wavelength_k: Range for wavelength multiplier k (default 10-14)
        curvature_m: Range for curvature multiplier m (default 2-3)

    Returns:
        centerline: 1D array of y-coordinates at regular x-spacing
        metrics: Dict with measured wavelength_ratio, curvature_ratio, sinuosity
    """
    # Sample physics parameters
    k = rng.uniform(*wavelength_k)
    m = rng.uniform(*curvature_m)
    wavelength = k * channel_width
    base_radius = m * channel_width

    # Calculate arc geometry
    half_wavelength = wavelength / 2.0
    n_bends = max(2, int(width / half_wavelength) + 1)

    # Generate centerline using circular arcs
    centerline_points: list[tuple[float, float]] = []
    current_x = 0.0
    current_y = float(height) / 2.0
    current_direction = 0.0  # radians, 0 = downstream (+x axis)

    # Add starting point
    centerline_points.append((current_x, current_y))

    for i in range(n_bends):
        # Add per-bend variation to radius (±15%)
        R = base_radius * rng.uniform(0.85, 1.15)

        # Compute arc angle from geometry
        arc_angle = utils.compute_arc_angle(wavelength, R)
        # Clamp to reasonable range (30° to 144°)
        arc_angle = float(np.clip(arc_angle, pi / 6, pi * 0.8))

        # Alternate left/right bends
        sign = 1 if i % 2 == 0 else -1

        # Generate arc points
        arc_pts = utils.generate_circular_arc(
            (current_x, current_y),
            R,
            arc_angle,
            sign,
            current_direction,
            num_points=max(15, int(half_wavelength / 2)),
        )

        # Keep points that advance in x and stay within bounds
        for pt in arc_pts[1:]:  # Skip first point (same as current position)
            px, py = float(pt[0]), float(pt[1])
            if px > current_x and 0 <= px < width:
                # Soft-clamp y to stay within image bounds
                py = float(np.clip(py, height * 0.1, height * 0.9))
                centerline_points.append((px, py))
                current_x = px
                current_y = py

        # Update direction for next bend based on last segment
        if len(arc_pts) > 1:
            last_seg = arc_pts[-1] - arc_pts[-2]
            current_direction = float(np.arctan2(last_seg[1], last_seg[0]))

        # Stop if we've reached the end
        if current_x >= width - 1:
            break

    # Extend to reach full width if needed
    if current_x < width - 1:
        centerline_points.append((float(width - 1), current_y))

    # Handle degenerate case
    if len(centerline_points) < 2:
        fallback = np.full(width, height / 2.0, dtype=np.float32)
        return fallback, {"error": True, "reason": "insufficient_points"}

    # Convert to regular x-spacing via interpolation
    points_arr = np.array(centerline_points, dtype=np.float64)
    xs = np.arange(width, dtype=np.float64)
    centerline = np.interp(xs, points_arr[:, 0], points_arr[:, 1])

    # Final boundary clamp
    centerline = np.clip(centerline, height * 0.1, height * 0.9)
    centerline = centerline.astype(np.float32)

    # Measure validation metrics
    measured_wavelength = utils.measure_wavelength(centerline)
    measured_sinuosity = utils.measure_sinuosity(centerline, float(width - 1))
    median_rc, mean_rc = utils.measure_radius_of_curvature(centerline)

    metrics = {
        "wavelength_ratio": measured_wavelength / channel_width,
        "curvature_ratio": mean_rc / channel_width if mean_rc != float("inf") else float("inf"),
        "sinuosity": measured_sinuosity,
        "target_wavelength_ratio": k,
        "target_curvature_ratio": m,
    }

    return centerline, metrics


def meander_variable_channel(
    centerline: Array,
    shape: Tuple[int, int] | Array,
    width_min: float,
    width_max: float,
    rng: Optional[np.random.Generator] = None,
) -> Array:
    """Variable bankfull width along belt (anchor-fluvial-variable-width).

    NOTE: This is the LEGACY implementation using arbitrary interpolation.
    Use meander_variable_channel_curvature() for physics-based width variation.
    """

    rng = rng or utils.seeded_rng(31415)
    if isinstance(shape, np.ndarray):
        height, width = shape.shape
    else:
        height, width = shape
    # Guard against inverted bounds
    if width_max < width_min:
        width_min, width_max = width_max, width_min
    span = max(1.0, abs(width_max - width_min))
    columns = np.linspace(0.0, 1.0, width)
    width_profile = np.interp(
        columns,
        [0.0, 0.3, 0.7, 1.0],
        [width_min, width_max, width_min * 1.1, width_max * 0.9],
    )
    width_profile += rng.normal(0.0, span * 0.1, size=width)
    width_profile = np.clip(width_profile, width_min, width_max)
    rows = np.arange(height, dtype=np.float32)[:, None]
    center = centerline[None, :]
    half_width = (width_profile / 2.0).astype(np.float32)[None, :]
    mask = (np.abs(rows - center) <= half_width).astype(np.float32)
    return mask


def meander_variable_channel_curvature(
    centerline: Array,
    shape: Tuple[int, int],
    base_width: float,
    rng: np.random.Generator,
    *,
    variation_range: Tuple[float, float] = (0.15, 0.30),
) -> Array:
    """Variable width driven by curvature (anchor-fluvial-variable-width-curvature).

    Implements physics-based width variation:
        C1: Channel is WIDER in bends, NARROWER in straights
        C2: Width variation is ±15-30% of mean width

    Physics: In meander bends, flow decelerates due to increased path length
    and energy dissipation against centrifugal forces. This lower velocity
    reduces transport capacity, causing deposition that widens the channel.
    Straight sections maintain higher velocity and narrower cross-section.

    Args:
        centerline: 1D array of y-coordinates at each x position
        shape: (height, width) of output mask
        base_width: Mean bankfull channel width in pixels
        rng: Random number generator
        variation_range: Range for width variation as fraction of base_width

    Returns:
        Channel mask with curvature-driven width variation
    """
    height, width = shape

    # Compute local curvature along centerline
    curvature = utils.compute_local_curvature(centerline, sigma=3.0)

    # Normalize curvature to [0, 1] range
    max_curv = np.abs(curvature).max() + 1e-9
    curvature_normalized = np.abs(curvature) / max_curv

    # Sample variation scale for this realization
    variation_scale = rng.uniform(*variation_range)

    # Width increases with curvature magnitude
    # In bends (high curvature): width = base + variation
    # In straights (low curvature): width = base - small_amount
    width_increase = variation_scale * base_width * curvature_normalized

    # Slight reduction in straight sections for contrast
    straight_reduction = variation_scale * base_width * 0.3 * (1 - curvature_normalized)

    width_profile = base_width + width_increase - straight_reduction
    width_profile = np.clip(width_profile, base_width * 0.7, base_width * 1.5)

    # Smooth the width profile to avoid abrupt changes
    sigma = max(3.0, base_width / 4.0)
    width_profile = ndimage.gaussian_filter1d(width_profile, sigma=sigma)

    # Create mask with variable widths
    rows = np.arange(height, dtype=np.float32)[:, None]
    center = centerline[None, :]
    half_width = (width_profile / 2.0).astype(np.float32)[None, :]

    # Smooth transition at channel edges for more realistic rendering
    dist_from_center = np.abs(rows - center)
    # Sigmoid-like falloff at edges
    edge_zone = half_width * 0.15
    mask = np.clip(1.0 - (dist_from_center - half_width + edge_zone) / (edge_zone * 2), 0.0, 1.0)

    return mask.astype(np.float32)


def add_levees(chan: Array, iterations: int) -> Array:
    """Simulate levee rims as a dilation/gaussian rim (anchor-fluvial-levees).

    NOTE: This is the LEGACY implementation using Gaussian blur.
    Use add_levees_exponential() for physics-based exponential decay profile.
    """

    iterations = max(1, iterations)
    dilated = ndimage.grey_dilation(chan, size=(iterations, iterations))
    blurred = ndimage.gaussian_filter(dilated, sigma=max(1.0, iterations / 2.0))
    levees = np.clip(blurred - chan, 0.0, 1.0)
    return levees.astype(np.float32)


def add_levees_exponential(
    channel_mask: Array,
    channel_width: float,
    rng: np.random.Generator,
    *,
    h0: float = 1.0,
    decay_length_range: Tuple[float, float] = (5.0, 15.0),
    extent_range: Tuple[float, float] = (3.0, 5.0),
) -> Array:
    """Create levees with exponential decay profile (anchor-fluvial-levees-exponential).

    Implements physics-based levee generation:
        L1: h_levee(x) = h0 × exp(-x / L_d)
        L2: Levees extend to ~3-5× channel width from bank

    Physics: Natural levees form when floodwater spills over channel banks.
    Coarse sediment settles immediately (high h0 near channel), while finer
    particles travel further before depositing (exponential tail). This creates
    the characteristic wedge-shaped profile steeper than a Gaussian bell.

    Args:
        channel_mask: Binary mask of channel
        channel_width: Mean channel width in pixels
        rng: Random number generator
        h0: Maximum levee height at channel edge (normalized, default 1.0)
        decay_length_range: L_d multiplier range (× channel_width, default 5-15)
        extent_range: Max extent multiplier range (× channel_width, default 3-5)

    Returns:
        Levee mask with exponential decay profile
    """
    height, width = channel_mask.shape

    # Sample decay length and extent
    decay_multiplier = rng.uniform(*decay_length_range)
    decay_length = decay_multiplier * channel_width
    decay_length = max(decay_length, 1.0)  # Prevent division by zero

    extent_multiplier = rng.uniform(*extent_range)
    max_extent = extent_multiplier * channel_width

    # Compute distance from channel
    dist = utils.distance_to_mask(channel_mask >= 0.5)

    # Exponential decay: h(x) = h0 * exp(-x / L_d)
    levee = h0 * np.exp(-dist / decay_length)

    # Levee is adjacent to channel, not in channel
    levee = levee * (channel_mask < 0.3)

    # Levees extend only to max_extent
    levee = levee * (dist < max_extent)

    # Add subtle variation along the channel for natural appearance
    variation = rng.uniform(0.85, 1.0, size=(1, width))
    variation = ndimage.gaussian_filter1d(variation, sigma=channel_width / 4)
    levee = levee * variation

    return np.clip(levee, 0.0, 1.0).astype(np.float32)


def add_point_bars(
    centerline: Array,
    channel_mask: Array,
    channel_width: float,
    rng: np.random.Generator,
    *,
    extent_range: Tuple[float, float] = (1.5, 2.0),
    curvature_threshold: float = 0.001,
) -> Array:
    """Create point bar deposits on inner bank of meander bends (anchor-fluvial-point-bars).

    Implements physics-based point bar generation:
        P1: Point bars form ONLY on inner bank of bends (opposite sign of curvature)
        P2: Point bar extent = 1.5-2× channel width from inner bank edge

    Physics: Helicoidal flow in meander bends creates secondary circulation where:
        - Surface flow moves toward outer bank (cutbank erosion)
        - Near-bed flow moves toward inner bank (point bar deposition)
        - Sediment accumulates on inner bank, creating characteristic sandy deposits

    Args:
        centerline: 1D array of y-coordinates at each x position
        channel_mask: 2D binary/float mask of channel (1.0 inside channel)
        channel_width: Average channel width in pixels
        rng: Random number generator
        extent_range: Range for point bar extent as multiple of channel_width
        curvature_threshold: Minimum |curvature| to consider as a bend

    Returns:
        Point bar mask with intensity decreasing away from channel edge
    """
    height, width = channel_mask.shape
    point_bar_mask = np.zeros((height, width), dtype=np.float32)

    # Compute local curvature along centerline
    curvature = utils.compute_local_curvature(centerline, sigma=3.0)

    # Sample base extent for this realization
    base_extent_mult = rng.uniform(*extent_range)

    # Process each column
    for x in range(width):
        curv = curvature[x]

        # Skip straight sections (no point bar in straights)
        if abs(curv) < curvature_threshold:
            continue

        # Determine inner bank side based on curvature sign:
        # Positive curvature = bending upward (concave up) = inner bank is BELOW centerline
        # Negative curvature = bending downward (concave down) = inner bank is ABOVE centerline
        # inner_side: +1 means inner bank is above (y > centerline), -1 means below
        inner_side = -1 if curv > 0 else 1

        # Scale extent by curvature magnitude (more curvature = larger bar)
        curvature_factor = min(abs(curv) * channel_width * 8.0, 1.0)
        bar_extent = base_extent_mult * channel_width * (0.7 + 0.3 * curvature_factor)

        y_center = centerline[x]
        half_channel = channel_width / 2.0

        # Generate point bar for this column
        for y in range(height):
            # Signed distance from centerline (positive in inner_side direction)
            offset = (y - y_center) * inner_side

            # Point bar starts at inner channel edge and extends outward
            if half_channel < offset < half_channel + bar_extent:
                # Normalized distance into point bar (0 at channel edge, 1 at outer limit)
                normalized_dist = (offset - half_channel) / bar_extent
                # Intensity decreases with distance (fining-outward pattern)
                intensity = (1.0 - normalized_dist**0.6) * 0.85
                point_bar_mask[y, x] = max(point_bar_mask[y, x], intensity)

    # Apply Gaussian smoothing to reduce pixelation
    point_bar_mask = ndimage.gaussian_filter(point_bar_mask, sigma=2.0)

    # Ensure no overlap with channel
    point_bar_mask = point_bar_mask * (channel_mask < 0.3)

    return np.clip(point_bar_mask, 0.0, 1.0).astype(np.float32)


def add_scroll_bars(chan: Array, lambda_px: float) -> Array:
    """Apply cosine banding tied to channel distance (anchor-fluvial-scroll-bars).

    NOTE: This is the LEGACY implementation that incorrectly applies scroll bars
    everywhere around the channel (including cutbanks). Use add_scroll_bars_physics()
    for geologically correct behavior that confines scroll bars to point bar regions.
    """

    if lambda_px <= 0:
        return np.zeros_like(chan)
    dist = utils.distance_to_mask(chan >= 0.5)
    scroll = 0.5 * (np.cos((2 * pi * dist) / max(lambda_px, 1.0)) + 1.0)
    scroll *= (chan >= 0.2).astype(np.float32)
    return np.clip(scroll, 0.0, 1.0).astype(np.float32)


def add_scroll_bars_physics(
    centerline: Array,
    point_bar_mask: Array,
    channel_width: float,
    rng: np.random.Generator,
    *,
    spacing_range: Tuple[float, float] = (0.05, 0.15),
) -> Array:
    """Create scroll bar pattern within point bars only (anchor-fluvial-scroll-bars-physics).

    Implements physics-based scroll bar generation:
        P3: Scroll bars are arcuate ridges marking successive point bar growth
        - Concentric arcs following bend shape
        - Spacing reflects episodic lateral accretion
        - Confined to inner bank (point bar) regions ONLY

    Physics: Scroll bars form as the channel migrates laterally, leaving behind
    arcuate ridges of coarser sediment. They record the history of point bar
    growth and should ONLY appear on the depositional (inner) bank.

    Args:
        centerline: 1D array of y-coordinates at each x position
        point_bar_mask: 2D mask of point bar regions (from add_point_bars)
        channel_width: Average channel width in pixels
        rng: Random number generator
        spacing_range: Range for scroll spacing as fraction of channel width (default 5-15%)

    Returns:
        Scroll bar mask with periodic ridges confined to point bar regions
    """
    height, width = point_bar_mask.shape
    scroll_mask = np.zeros((height, width), dtype=np.float32)

    # Only process where point bars exist
    if point_bar_mask.max() < 0.1:
        return scroll_mask

    # Compute curvature for direction information
    curvature = utils.compute_local_curvature(centerline, sigma=3.0)

    # Scroll bar spacing (fraction of channel width)
    base_spacing = rng.uniform(*spacing_range) * channel_width
    base_spacing = max(3.0, base_spacing)  # At least 3 pixels

    # Create coordinate grids
    yy = np.arange(height, dtype=np.float32)[:, None]
    center = centerline[None, :]
    half_channel = channel_width / 2.0

    # Distance from centerline (positive = above, negative = below)
    dist_from_center = yy - center

    # Process each column where point bars exist
    for x in range(width):
        col_pb = point_bar_mask[:, x]
        if col_pb.max() < 0.1:
            continue

        curv = curvature[x]

        # Determine inner bank direction (where point bar is)
        # Positive curvature = inner bank below; Negative = inner bank above
        if abs(curv) > 1e-6:
            inner_side = -1 if curv > 0 else 1
        else:
            # In straight sections, use the point bar mask to determine direction
            pb_centroid = (np.arange(height) * col_pb).sum() / (col_pb.sum() + 1e-8)
            inner_side = 1 if pb_centroid > centerline[x] else -1

        # Distance from channel edge on inner side
        signed_dist = dist_from_center[:, x] * inner_side
        dist_from_edge = signed_dist - half_channel
        dist_from_edge = np.clip(dist_from_edge, 0, None)

        # Add per-column phase variation for natural appearance
        phase = rng.uniform(0, 0.5 * np.pi)  # Small phase jitter

        # Scroll bar ridges: cosine pattern based on distance from channel edge
        scroll_phase = (dist_from_edge / base_spacing) * 2 * np.pi + phase
        scroll_intensity = 0.5 * (np.cos(scroll_phase) + 1.0)

        # Apply only within point bar region
        scroll_mask[:, x] = np.maximum(
            scroll_mask[:, x],
            scroll_intensity * col_pb * 0.85
        )

    # Add along-channel variation (ridges aren't perfectly continuous)
    variation = rng.uniform(0.7, 1.0, size=(1, width))
    scroll_mask *= variation

    # Light smoothing to reduce pixelation
    scroll_mask = ndimage.gaussian_filter(scroll_mask, sigma=0.8)

    return np.clip(scroll_mask, 0.0, 1.0).astype(np.float32)


def add_oxbow(
    centerline: Array,
    shape: Tuple[int, int] | Array,
    neck_tol: float,
    rng: Optional[np.random.Generator] = None,
) -> Array:
    """Seed oxbow scars adjacent to neck cutoffs (anchor-fluvial-oxbow).

    NOTE: This is the LEGACY implementation that places random circles.
    Use add_oxbow_physics() for geologically correct behavior that creates
    oxbows only at neck cutoff locations with meander-loop shapes.
    """

    rng = rng or utils.seeded_rng(2718)
    if isinstance(shape, np.ndarray):
        height, width = shape.shape
    else:
        height, width = shape
    mask = np.zeros((height, width), dtype=np.float32)
    step = max(10, width // 32)
    probability = np.clip(neck_tol, 0.0, 1.0)
    for col in range(step, width - step, step):
        if rng.random() > probability:
            continue
        row = int(np.clip(centerline[col] + rng.normal(0.0, height * 0.05), 0, height - 1))
        radius = int(max(4, rng.uniform(6, min(height, width) * 0.08)))
        yy, xx = np.ogrid[:height, :width]
        circle = ((yy - row) ** 2 + (xx - col) ** 2) <= radius**2
        mask[circle] = 1.0
    return mask


def add_oxbow_physics(
    centerline: Array,
    channel_mask: Array,
    channel_width: float,
    rng: np.random.Generator,
    *,
    cutoff_multiplier: float = 1.0,
    min_loop_length: int = 50,
) -> Tuple[Array, list]:
    """Create oxbow lakes at neck cutoff locations (anchor-fluvial-oxbow-physics).

    Implements physics-based oxbow generation:
        O1: Cutoff occurs when neck_distance < channel_width
        O2: Oxbow shape matches abandoned meander loop (not circles!)
        O3: Oxbow location determined by geometry meeting cutoff criterion

    Physics: Neck cutoff occurs when lateral erosion brings two parts of a meander
    bend close enough that the river breaks through. The abandoned loop becomes
    an oxbow lake, preserving the characteristic horseshoe shape.

    Args:
        centerline: 1D array of y-coordinates at each x position
        channel_mask: 2D binary/float mask of channel
        channel_width: Average channel width in pixels
        rng: Random number generator
        cutoff_multiplier: Multiplier for cutoff threshold (default 1.0 = channel_width)
        min_loop_length: Minimum x-distance for a valid meander loop

    Returns:
        oxbow_mask: Combined mask of all oxbow lakes
        cutoff_locations: List of dicts with cutoff metadata
    """
    height, width = channel_mask.shape
    oxbow_mask = np.zeros((height, width), dtype=np.float32)
    cutoff_locations: list = []

    cutoff_threshold = channel_width * cutoff_multiplier
    min_loop_length = max(min_loop_length, int(channel_width * 2))

    # Scan for potential neck cutoffs
    x1 = 0
    while x1 < width - min_loop_length:
        y1 = centerline[x1]

        # Look ahead for neck cutoff opportunity
        found_cutoff = False
        max_lookahead = min(x1 + int(20 * channel_width), width)

        for x2 in range(x1 + min_loop_length, max_lookahead):
            y2 = centerline[x2]
            neck_distance = abs(y1 - y2)

            # Check cutoff criterion: neck narrower than channel width
            if neck_distance < cutoff_threshold:
                # Found potential cutoff! Measure loop amplitude
                loop_segment = centerline[x1:x2]
                loop_amplitude = float(np.max(np.abs(loop_segment - y1)))

                # Only create oxbow if loop is significant (amplitude > channel_width)
                if loop_amplitude > channel_width:
                    # Create oxbow from abandoned meander loop shape
                    oxbow = _create_oxbow_from_loop(
                        loop_segment, x1, x2, y1, y2,
                        channel_width, height, width, rng
                    )
                    oxbow_mask = np.maximum(oxbow_mask, oxbow)

                    cutoff_locations.append({
                        "x1": x1,
                        "x2": x2,
                        "neck_distance": float(neck_distance),
                        "loop_amplitude": loop_amplitude,
                        "loop_length": x2 - x1,
                    })

                    # Skip past this cutoff
                    x1 = x2
                    found_cutoff = True
                    break

        if not found_cutoff:
            x1 += int(channel_width)  # Step forward

    # Apply clay plug infilling effect (oxbows partially fill with sediment)
    if oxbow_mask.max() > 0:
        dist = utils.distance_to_mask(oxbow_mask > 0.5)
        # Infill from edges creates more realistic sediment pattern
        infill = np.exp(-dist / (channel_width * 0.3))
        oxbow_mask = oxbow_mask * 0.7 + infill * 0.3 * (oxbow_mask > 0.1)
        oxbow_mask = np.clip(oxbow_mask, 0.0, 1.0)

    return oxbow_mask.astype(np.float32), cutoff_locations


def _create_oxbow_from_loop(
    loop_centerline: Array,
    x1: int,
    x2: int,
    y1: float,
    y2: float,
    channel_width: float,
    height: int,
    width: int,
    rng: np.random.Generator,
) -> Array:
    """Create an oxbow mask from an abandoned meander loop segment.

    Args:
        loop_centerline: Y-coordinates of the meander loop being abandoned
        x1, x2: Start and end x-coordinates of the loop
        y1, y2: Y-coordinates at the cutoff points
        channel_width: Active channel width
        height, width: Image dimensions
        rng: Random number generator

    Returns:
        Binary mask of the oxbow lake following the loop shape
    """
    oxbow = np.zeros((height, width), dtype=np.float32)

    # Oxbow is narrower than active channel (silting up over time)
    oxbow_width = channel_width * rng.uniform(0.3, 0.5)
    half_width = oxbow_width / 2.0

    # Offset the oxbow slightly from current channel position
    # (channel has migrated since cutoff)
    offset = rng.uniform(-channel_width * 0.3, channel_width * 0.3)

    # Trace the abandoned loop shape
    for i, y_center in enumerate(loop_centerline):
        x = x1 + i
        if x >= width:
            break

        y_center_offset = y_center + offset

        y_min = int(max(0, y_center_offset - half_width))
        y_max = int(min(height, y_center_offset + half_width + 1))

        if y_min < y_max:
            oxbow[y_min:y_max, x] = 1.0

    # Smooth the oxbow edges for natural appearance
    oxbow = ndimage.gaussian_filter(oxbow, sigma=1.5)

    return oxbow


def compose_meandering(
    gray: Array,
    masks: Dict[str, Array],
    noise_scale: float = 0.05,
    rng: Optional[np.random.Generator] = None,
) -> tuple[Array, Dict[str, Array]]:
    """Compose grayscale + masks payload (anchor-fluvial-compose)."""

    rng = rng or utils.seeded_rng(4242)
    noise = rng.normal(0.0, noise_scale, size=gray.shape).astype(np.float32)
    blended = np.clip(gray + noise, 0.0, None)
    analog = _normalize(blended)
    normalized_masks = {}
    for name, mask in masks.items():
        if isinstance(mask, np.ndarray):
            normalized_masks[name] = np.clip(mask, 0.0, 1.0).astype(np.float32)
        else:
            # Pass through metadata (lists, dicts, etc.) unchanged
            normalized_masks[name] = mask
    return analog, normalized_masks


def compose_braided(
    gray: Array,
    masks: Dict[str, Array],
    noise_scale: float = 0.03,
    rng: Optional[np.random.Generator] = None,
) -> tuple[Array, Dict[str, Array]]:
    """Compose braided grayscale + masks (anchor-fluvial-braided-compose)."""

    rng = rng or utils.seeded_rng(5151)
    noise = rng.normal(0.0, noise_scale, size=gray.shape).astype(np.float32)
    blended = np.clip(gray + noise, 0.0, None)
    analog = _normalize(blended)
    normalized_masks = {}
    for name, mask in masks.items():
        if isinstance(mask, np.ndarray):
            normalized_masks[name] = np.clip(mask, 0.0, 1.0).astype(np.float32)
        else:
            # Pass through metadata (lists, dicts, etc.) unchanged
            normalized_masks[name] = mask
    return analog, normalized_masks


def _normalize(field: Array) -> Array:
    arr = field.astype(np.float32)
    min_val = float(arr.min())
    max_val = float(arr.max())
    if max_val - min_val <= 1e-6:
        return np.zeros_like(arr)
    return (arr - min_val) / (max_val - min_val)


def _as_pair(value) -> Tuple[float, float]:
    if isinstance(value, (tuple, list)) and len(value) == 2:
        return float(value[0]), float(value[1])
    return (0.1, 0.2)


def braided_threads(
    height: int,
    width: int,
    thread_count: int,
    mean_width: float,
    rng: np.random.Generator,
) -> tuple[list[Array], list[dict], list[Array]]:
    """Generate braided threads (anchor-fluvial-braided-threads).

    NOTE: This is the LEGACY implementation using parallel sinusoidal threads.
    Use braided_network() for physics-based bifurcation-confluence dynamics.
    """

    if not 3 <= thread_count <= 9:
        raise ValueError("thread_count must be between 3 and 9 for braided belts")
    if not 12.0 <= mean_width <= 28.0:
        raise ValueError("mean_thread_width must be between 12 and 28 pixels")

    base_rows = np.linspace(height * 0.2, height * 0.8, thread_count)
    xs = np.linspace(0.0, 1.0, width)
    thread_masks: list[Array] = []
    thread_info: list[dict] = []
    centerlines: list[Array] = []
    phases = rng.uniform(0, 2 * pi, size=thread_count)
    freqs = rng.uniform(1.0, 2.0, size=thread_count)
    for idx in range(thread_count):
        amp = rng.uniform(0.04, 0.18) * height
        center = base_rows[idx] + amp * np.sin(freqs[idx] * 2 * pi * xs + phases[idx])
        center = np.clip(center, 2.0, height - 3.0)
        width_px = float(np.clip(rng.normal(mean_width, mean_width * 0.2), 12.0, 28.0))
        mask = _centerline_mask(center, height, width, width_px)
        thread_masks.append(mask)
        centerlines.append(center.astype(np.float32))
        thread_info.append({"width_px": width_px, "drift_px": float(amp)})
    return thread_masks, thread_info, centerlines


def braided_network(
    height: int,
    width: int,
    initial_channel_width: float,
    rng: np.random.Generator,
    *,
    bifurcation_spacing_range: Tuple[float, float] = (4.0, 5.0),
    bar_aspect_ratio: float = 5.0,
    bifurcation_probability: float = 0.6,
    confluence_distance: float = 2.0,
    initial_channel_count: int = 2,
) -> Tuple[Array, Array, List[dict]]:
    """Generate braided network with bifurcation-confluence dynamics (anchor-fluvial-braided-network).

    Implements physics-based braided river generation:
        B2: Confluence-bifurcation spacing = k × W, k ∈ [4, 5]
        B3: Channels SPLIT and MERGE, not run parallel
        B4: Bar aspect ratio L/W ≈ 5:1
        B5: Bars form at BIFURCATION POINTS

    Physics: Braided rivers form when sediment supply exceeds transport capacity,
    causing channel instability. Channels bifurcate around growing bars (bedload
    deposition) and merge when flow reconcentrates. The network is dynamic,
    not static parallel threads.

    Args:
        height, width: Image dimensions
        initial_channel_width: Mean channel width in pixels
        rng: Random number generator
        bifurcation_spacing_range: Multiplier range for bifurcation spacing (× width)
        bar_aspect_ratio: Length/width ratio of bars (default 5:1)
        bifurcation_probability: Probability of bifurcation when spacing criterion met
        confluence_distance: Multiplier for confluence distance (× width)
        initial_channel_count: Number of channels to start with

    Returns:
        channel_mask: Combined channel network mask
        bar_mask: Mid-channel and braid bar mask
        network_metadata: List of bifurcation/confluence events
    """
    channel_mask = np.zeros((height, width), dtype=np.float32)
    bar_mask = np.zeros((height, width), dtype=np.float32)
    network_metadata: List[dict] = []

    # Bifurcation spacing
    spacing_multiplier = rng.uniform(*bifurcation_spacing_range)
    bifurcation_spacing = spacing_multiplier * initial_channel_width

    # Start with a few channels spread across the belt
    channels: List[BraidedChannel] = []
    belt_top = height * 0.25
    belt_bottom = height * 0.75
    belt_height = belt_bottom - belt_top

    for i in range(initial_channel_count):
        y_pos = belt_top + belt_height * (i + 0.5) / initial_channel_count
        channels.append(BraidedChannel(
            y=y_pos,
            width=initial_channel_width * rng.uniform(0.8, 1.0),
            flow=1.0 / initial_channel_count,
        ))

    distance_since_event = rng.uniform(0, bifurcation_spacing * 0.5)
    x = 0

    while x < width:
        distance_since_event += 1.0

        # Check for bifurcations
        new_channels: List[BraidedChannel] = []
        bifurcated_indices: set = set()

        if distance_since_event >= bifurcation_spacing:
            for idx, ch in enumerate(channels):
                if not ch.active:
                    continue
                if rng.random() < bifurcation_probability and ch.width > 8:
                    # BIFURCATION: channel splits around a bar
                    bar_length = rng.uniform(4, 6) * ch.width
                    bar_width = bar_length / bar_aspect_ratio

                    # Create bar at bifurcation point
                    bar = _create_braided_bar(
                        x, ch.y, bar_length, bar_width, height, width, rng
                    )
                    bar_mask = np.maximum(bar_mask, bar)

                    # Split into two channels around bar
                    offset = bar_width * 0.6 + ch.width * 0.3
                    flow_split = rng.uniform(0.35, 0.65)

                    ch1 = BraidedChannel(
                        y=ch.y - offset,
                        width=ch.width * rng.uniform(0.55, 0.65),
                        flow=ch.flow * flow_split,
                    )
                    ch2 = BraidedChannel(
                        y=ch.y + offset,
                        width=ch.width * rng.uniform(0.50, 0.60),
                        flow=ch.flow * (1 - flow_split),
                    )

                    # Clip to belt boundaries
                    ch1.y = np.clip(ch1.y, belt_top + ch1.width, belt_bottom - ch1.width)
                    ch2.y = np.clip(ch2.y, belt_top + ch2.width, belt_bottom - ch2.width)

                    new_channels.extend([ch1, ch2])
                    ch.active = False
                    bifurcated_indices.add(idx)

                    network_metadata.append({
                        "event": "bifurcation",
                        "x": x,
                        "y": float(ch.y),
                        "bar_length": float(bar_length),
                        "bar_width": float(bar_width),
                    })
                    distance_since_event = 0

        # Combine active channels
        active_channels = [ch for ch in channels if ch.active] + new_channels

        # Check for confluences (merge nearby channels)
        merged: set = set()
        for i, ch1 in enumerate(active_channels):
            if i in merged or not ch1.active:
                continue
            for j, ch2 in enumerate(active_channels[i + 1:], i + 1):
                if j in merged or not ch2.active:
                    continue
                if abs(ch1.y - ch2.y) < confluence_distance * initial_channel_width:
                    # CONFLUENCE: merge channels
                    total_flow = ch1.flow + ch2.flow + 1e-6
                    merged_y = (ch1.y * ch1.flow + ch2.y * ch2.flow) / total_flow
                    ch1.y = merged_y
                    ch1.width = max(ch1.width, ch2.width) * 1.1
                    ch1.flow = ch1.flow + ch2.flow
                    ch2.active = False
                    merged.add(j)

                    network_metadata.append({
                        "event": "confluence",
                        "x": x,
                        "y": float(merged_y),
                    })

        # Update channel positions with slight wandering
        final_channels: List[BraidedChannel] = []
        for ch in active_channels:
            if ch.active:
                ch.y += rng.normal(0, 0.3)
                ch.y = np.clip(ch.y, belt_top + ch.width / 2, belt_bottom - ch.width / 2)
                final_channels.append(ch)

                # Draw channel segment
                y_min = int(max(0, ch.y - ch.width / 2))
                y_max = int(min(height, ch.y + ch.width / 2))
                channel_mask[y_min:y_max, x] = 1.0

        channels = final_channels if final_channels else channels
        x += 1

    # Smooth channel mask for natural appearance
    channel_mask = ndimage.gaussian_filter(channel_mask, sigma=1.2)
    channel_mask = np.clip(channel_mask, 0.0, 1.0)

    return channel_mask.astype(np.float32), bar_mask.astype(np.float32), network_metadata


def _create_braided_bar(
    x: int,
    y: float,
    length: float,
    bar_width: float,
    height: int,
    width: int,
    rng: np.random.Generator,
) -> Array:
    """Create elongated bar with ~5:1 aspect ratio at bifurcation point.

    Args:
        x, y: Bifurcation point coordinates
        length: Bar length in pixels (along flow direction)
        bar_width: Bar width in pixels (cross-flow)
        height, width: Image dimensions
        rng: Random number generator

    Returns:
        Bar mask with tapered ends
    """
    bar = np.zeros((height, width), dtype=np.float32)

    # Bar extends more downstream than upstream
    half_length = length / 2.0
    half_width = bar_width / 2.0

    x_start = int(max(0, x - half_length * 0.3))
    x_end = int(min(width, x + half_length * 0.7))

    for xi in range(x_start, x_end):
        # Tapered ends (elliptical cross-section)
        dist_from_center = abs(xi - x) / (half_length + 1e-6)
        dist_from_center = min(dist_from_center, 1.0)
        local_width = half_width * np.sqrt(1 - dist_from_center ** 2)

        y_min = int(max(0, y - local_width))
        y_max = int(min(height, y + local_width + 1))

        if y_min < y_max:
            bar[y_min:y_max, xi] = 1.0

    # Smooth for natural appearance
    if bar.max() > 0:
        bar = ndimage.gaussian_filter(bar, sigma=1.2)

    return bar


def seed_bars(
    thread_masks: Sequence[Array],
    metadata: Sequence[dict],
    bar_spacing_factor: float,
    rng: np.random.Generator,
    shape: Tuple[int, int],
) -> Array:
    """Place mid-channel bar masks (anchor-fluvial-bar-spacing)."""

    if not 3.5 <= bar_spacing_factor <= 5.5:
        raise ValueError("bar_spacing_factor must be between 3.5 and 5.5")
    height, width = shape
    bars = np.zeros(shape, dtype=np.float32)
    y_idx = np.arange(height, dtype=np.float32)[:, None]
    for mask, info in zip(thread_masks, metadata):
        if np.count_nonzero(mask) == 0:
            continue
        col_sum = mask.sum(axis=0) + 1e-5
        row_positions = (mask * y_idx).sum(axis=0) / col_sum
        width_px = float(info["width_px"])
        spacing = max(4.0, bar_spacing_factor * width_px)
        for column in np.arange(0, width, spacing):
            col_idx = int(np.clip(column, 0, width - 1))
            row_idx = int(np.clip(row_positions[col_idx], 0, height - 1))
            bar = _ellipse_patch(row_idx, col_idx, height, width, width_px * 0.6, spacing * 0.3)
            bars = np.maximum(bars, bar * (mask > 0.1))
    return np.clip(bars, 0.0, 1.0)


def add_chutes(
    centerlines: Sequence[Array],
    metadata: Sequence[dict],
    chute_frequency: float,
    rng: np.random.Generator,
    shape: Tuple[int, int],
) -> Array:
    """Create chute masks (anchor-fluvial-chutes)."""

    height, width = shape
    chute_frequency = float(np.clip(chute_frequency, 0.0, 1.0))
    chutes = np.zeros(shape, dtype=np.float32)
    if not centerlines:
        return chutes
    n_chutes = max(1, int(chute_frequency * len(centerlines) * 2))
    for _ in range(n_chutes):
        start_idx = rng.integers(0, len(centerlines))
        end_idx = (start_idx + rng.integers(1, len(centerlines))) % len(centerlines)
        start_col = int(rng.uniform(0, width * 0.3))
        end_col = int(rng.uniform(width * 0.7, width - 1))
        cols = np.linspace(start_col, end_col, num=max(2, end_col - start_col))
        width_px = float(np.clip(rng.normal(metadata[start_idx]["width_px"] * 0.4, 2.0), 4.0, 12.0))
        rows = np.linspace(
            centerlines[start_idx][start_col],
            centerlines[end_idx][end_col],
            num=cols.shape[0],
        )
        for col, row in zip(cols.astype(int), rows.astype(int)):
            r0 = max(0, row - int(width_px // 2))
            r1 = min(height, row + int(width_px // 2) + 1)
            c0 = max(0, col - int(width_px // 4))
            c1 = min(width, col + int(width_px // 4) + 1)
            chutes[r0:r1, c0:c1] = 1.0
    return np.clip(chutes, 0.0, 1.0)


def _centerline_mask(centerline: Array, height: int, width: int, width_px: float) -> Array:
    rows = np.arange(height, dtype=np.float32)[:, None]
    center = centerline[None, :]
    half_width = width_px / 2.0
    return (np.abs(rows - center) <= half_width).astype(np.float32)


def _ellipse_patch(
    row: int,
    col: int,
    height: int,
    width: int,
    half_height: float,
    half_width: float,
) -> Array:
    r0 = max(0, int(row - half_height))
    r1 = min(height, int(row + half_height + 1))
    c0 = max(0, int(col - half_width))
    c1 = min(width, int(col + half_width + 1))
    yy, xx = np.ogrid[r0:r1, c0:c1]
    ellipse = (
        ((yy - row) / max(half_height, 1.0)) ** 2 + ((xx - col) / max(half_width, 1.0)) ** 2
    ) <= 1.0
    patch = np.zeros((height, width), dtype=np.float32)
    patch[r0:r1, c0:c1] = ellipse.astype(np.float32)
    return patch


def anasto_paths(
    height: int,
    width: int,
    branch_count: int,
    rng: np.random.Generator,
) -> tuple[Array, list[Array], list[dict]]:
    """Create narrow, low-sinuosity branches (anchor-fluvial-anasto-paths)."""

    if not 2 <= branch_count <= 6:
        raise ValueError("branch_count must be between 2 and 6 for anastomosing belts")

    combined = np.zeros((height, width), dtype=np.float32)
    base_rows = np.linspace(height * 0.35, height * 0.65, branch_count)
    centerlines: list[Array] = []
    branch_info: list[dict] = []
    for idx, base in enumerate(base_rows):
        drift = rng.normal(0.0, height * 0.01, size=width)
        smooth = ndimage.gaussian_filter1d(drift, sigma=max(1, width // 80))
        center = base + np.cumsum(smooth) * 0.05
        center += rng.normal(0.0, height * 0.01)
        center = np.clip(center, 3.0, height - 3.0)
        width_px = float(np.clip(rng.uniform(8.0, 14.0), 6.0, 16.0))
        mask = _centerline_mask(center, height, width, width_px)
        combined = np.maximum(combined, mask)
        centerlines.append(center.astype(np.float32))
        branch_info.append({"width_px": width_px})
    return np.clip(combined, 0.0, 1.0), centerlines, branch_info


def add_levees_narrow(branch_channel: Array, width_px: float, height_scale: float) -> Array:
    """Thin levees hugging anastomosing channels (anchor-fluvial-anasto-levees)."""

    width_px = max(width_px, 1.0)
    height_scale = float(np.clip(height_scale, 0.2, 1.0))
    dist = utils.distance_to_mask(branch_channel >= 0.5)
    levee = np.exp(-dist / width_px) * height_scale
    levee = np.clip(levee - 0.2, 0.0, 1.0)
    levee = levee * (branch_channel < 0.3)
    return levee.astype(np.float32)


def make_marsh(
    branch_channel: Array,
    marsh_fraction: float,
    rng: np.random.Generator,
    shape: Tuple[int, int],
) -> tuple[Array, Array, Array]:
    """Derive marsh and overbank masks (anchor-fluvial-anasto-marsh)."""

    height, width = shape
    marsh_fraction = float(np.clip(marsh_fraction, 0.2, 0.7))
    dist = utils.distance_to_mask(branch_channel >= 0.5)
    yy, xx = utils.normalized_coords(height, width)
    base = 0.4 * yy + 0.3 * xx + 0.3 * rng.normal(0.0, 0.05, size=(height, width))
    score = np.clip(dist / (dist.max() + 1e-5), 0.0, 1.0) * 0.6 + base
    thresh = np.quantile(score, 1.0 - marsh_fraction)
    marsh = (score >= thresh).astype(np.float32)
    marsh = np.clip(marsh * (branch_channel < 0.2), 0.0, 1.0)
    overbank = np.clip((1.0 - marsh) * (branch_channel < 0.3), 0.0, 1.0)
    wetland = np.clip(score / (score.max() + 1e-5), 0.0, 1.0) * marsh
    return marsh.astype(np.float32), overbank.astype(np.float32), wetland.astype(np.float32)


def seed_fans(
    breach_points: Sequence[tuple[int, int]],
    fan_length_px: float,
    rng: np.random.Generator,
    shape: Tuple[int, int],
) -> tuple[Array, Array]:
    """Emit crevasse fans (anchor-fluvial-anasto-fans)."""

    if not 15.0 <= fan_length_px <= 60.0:
        raise ValueError("fan_length_px must be between 15 and 60")
    height, width = shape
    fan_values = np.zeros(shape, dtype=np.float32)
    if not breach_points:
        return np.zeros(shape, dtype=np.float32), fan_values
    yy, xx = np.ogrid[:height, :width]
    fan_count = max(1, int(len(breach_points) * 0.2))
    for _ in range(fan_count):
        row, col = breach_points[rng.integers(0, len(breach_points))]
        length = float(np.clip(rng.normal(fan_length_px, fan_length_px * 0.15), 10.0, 80.0))
        spread = np.deg2rad(rng.uniform(15.0, 35.0))
        angle = rng.uniform(-np.pi / 3, np.pi / 3)
        distance = np.sqrt((yy - row) ** 2 + (xx - col) ** 2)
        theta = np.arctan2(yy - row, xx - col)
        angle_mask = np.abs(_angle_diff(theta, angle)) <= spread
        cone = (distance <= length) & angle_mask
        if not np.any(cone):
            continue
        intensity = float(np.clip(rng.normal(0.6, 0.05), 0.3, 0.9))
        decay = np.clip(1.0 - distance / length, 0.0, 1.0)
        fan_values = np.maximum(fan_values, intensity * decay * cone)
    fan_mask = (fan_values > 0.05).astype(np.float32)
    return fan_mask, fan_values


def compose_anasto(
    gray: Array,
    masks: Dict[str, Array],
    noise_scale: float = 0.03,
    rng: Optional[np.random.Generator] = None,
) -> tuple[Array, Dict[str, Array]]:
    """Compose anastomosing grayscale + masks (anchor-fluvial-anasto-compose)."""

    rng = rng or utils.seeded_rng(6060)
    noise = rng.normal(0.0, noise_scale, size=gray.shape).astype(np.float32)
    analog = _normalize(np.clip(gray + noise, 0.0, None))
    normalized_masks = {
        name: np.clip(mask, 0.0, 1.0).astype(np.float32) for name, mask in masks.items()
    }
    return analog, normalized_masks


def _select_breach_points(branch_mask: Array, rng: np.random.Generator) -> list[tuple[int, int]]:
    edge = branch_mask > 0.2
    edge = edge & ~ndimage.binary_erosion(edge)
    coords = np.argwhere(edge)
    if coords.size == 0:
        return []
    rng.shuffle(coords)
    count = max(1, min(len(coords), len(coords) // 20 + 1))
    return [(int(r), int(c)) for r, c in coords[:count]]


def _angle_diff(angle_a: Array, angle_b: float) -> Array:
    return np.arctan2(np.sin(angle_a - angle_b), np.cos(angle_a - angle_b))


def _first_available(masks: Dict[str, Array], *keys: str) -> Optional[Array]:
    for key in keys:
        value = masks.get(key)
        if value is not None:
            return value
    return None


def channel_fill_sandstone(
    gray: Array,
    masks: Dict[str, Array],
    rng: np.random.Generator,
    strength: float = 0.5,
) -> tuple[Array, Dict[str, Array]]:
    """Apply channel-fill textures (anchor-fluvial-channel-fill)."""

    channel = _first_available(masks, "channel", "branch_channel")
    if channel is None:
        return gray, masks
    channel_mask = channel.astype(bool)
    if not np.any(channel_mask):
        masks.setdefault("channel_fill", np.zeros_like(gray))
        return gray, masks
    base_noise = rng.normal(0.0, 1.0, size=gray.shape).astype(np.float32)
    base_noise = ndimage.gaussian_filter(base_noise, sigma=5)
    distance = utils.distance_to_mask(~channel_mask)
    distance = distance / (distance.max() + 1e-5)
    fill = np.clip((1.0 - distance) * 0.7 + base_noise * 0.3, 0.0, 1.0)
    updated = gray.copy()
    updated[channel_mask] = np.clip(
        gray[channel_mask] * (1 - strength) + fill[channel_mask] * strength,
        0.0,
        1.0,
    )
    masks["channel_fill"] = channel_mask.astype(np.float32)
    return updated, masks


def apply_cross_bedding(
    mask: Optional[Array],
    style: str,
    rng: np.random.Generator,
) -> Array:
    """Apply oriented cross-bedding bands (anchor-fluvial-cross-bedding)."""

    if mask is None:
        return np.zeros((), dtype=np.float32)
    if mask.ndim != 2:
        return np.zeros_like(mask, dtype=np.float32)
    height, width = mask.shape
    yy, xx = np.mgrid[0:height, 0:width]
    orientation = rng.uniform(-np.pi / 4, np.pi / 4)
    frequency = 0.25 if style == "planar" else 0.4
    phase = rng.uniform(0, 2 * np.pi)
    bands = 0.5 * (
        1
        + np.sin(
            frequency * (xx * np.cos(orientation) + yy * np.sin(orientation)) * 2 * np.pi + phase
        )
    )
    overlay = np.clip(bands * mask, 0.0, 1.0).astype(np.float32)
    return overlay


def ripple_mark_texture(
    overbank_mask: Optional[Array],
    rng: np.random.Generator,
    wavelength_px: float | None = None,
) -> Array:
    """Create ripple textures on overbank areas (anchor-fluvial-ripple-marks)."""

    if overbank_mask is None:
        return np.zeros((), dtype=np.float32)
    if overbank_mask.ndim != 2:
        return np.zeros_like(overbank_mask, dtype=np.float32)
    height, width = overbank_mask.shape
    yy, xx = np.mgrid[0:height, 0:width]
    wavelength = wavelength_px if wavelength_px is not None else rng.uniform(8.0, 14.0)
    ripple = 0.5 * (1 + np.sin((yy / wavelength + xx / (wavelength * 0.7)) * 2 * np.pi))
    ripple = ndimage.gaussian_filter(ripple, sigma=1.0)
    return np.clip(ripple * overbank_mask, 0.0, 1.0).astype(np.float32)


def lateral_accretion_surface(channel_mask: Optional[Array], rng: np.random.Generator) -> Array:
    """Approximate lateral accretion surfaces (anchor-fluvial-lateral-accretion)."""

    if channel_mask is None:
        return np.zeros((), dtype=np.float32)
    dist = utils.distance_to_mask(channel_mask >= 0.5)
    band = np.clip(1.0 - dist / (dist.max() + 1e-5), 0.0, 1.0)
    gradient = ndimage.sobel(band)
    overlay = np.clip(np.abs(gradient) * channel_mask, 0.0, 1.0)
    jitter = rng.normal(0.0, 0.05, size=channel_mask.shape).astype(np.float32)
    return np.clip(overlay + jitter, 0.0, 1.0)


def fining_upward_and_mudstone(
    channel_mask: Optional[Array],
    floodplain_mask: Optional[Array],
    rng: np.random.Generator,
) -> tuple[Array, Array]:
    """Generate fining-upward and overbank mudstone masks."""

    if channel_mask is None:
        shape = floodplain_mask.shape if isinstance(floodplain_mask, np.ndarray) else (0,)
        return np.zeros(shape, dtype=np.float32), np.zeros(shape, dtype=np.float32)
    dist = utils.distance_to_mask(channel_mask >= 0.5)
    fining = np.clip(1.0 - dist / (dist.max() + 1e-5), 0.0, 1.0)
    fining = ndimage.gaussian_filter(fining, sigma=2.0)
    fining_mask = np.clip(fining * channel_mask, 0.0, 1.0)
    if floodplain_mask is None:
        mud = np.zeros_like(fining_mask)
    else:
        base = ndimage.gaussian_filter(floodplain_mask, sigma=3.0)
        mud = np.clip(base + rng.normal(0.0, 0.05, size=base.shape), 0.0, 1.0)
    return fining_mask.astype(np.float32), mud.astype(np.float32)


def apply_sedimentary_overlays(
    gray: Array,
    masks: Dict[str, Array],
    rng: np.random.Generator,
    env: str,
    params: Optional[dict] = None,
) -> tuple[Array, Dict[str, Array]]:
    """Apply sedimentary overlays and metadata across fluvial environments."""

    params = params or {}
    cross_strength = float(params.get("cross_bed_strength", 0.1))
    ripple_strength = float(params.get("ripple_strength", 0.05))
    fining_strength = float(params.get("fining_strength", 1.0))
    mudstone_strength = float(params.get("mudstone_strength", 1.0))
    lateral_strength = float(params.get("lateral_accretion_strength", 1.0))
    ripple_wavelength = params.get("ripple_wavelength_px")
    if ripple_wavelength is not None and float(ripple_wavelength) <= 0:
        ripple_wavelength = None
    updated, masks = channel_fill_sandstone(gray, masks, rng)
    ripple_overlay = np.zeros(1, dtype=np.float32)
    cross_target = masks.get("channel_fill")
    cross_overlay = apply_cross_bedding(
        cross_target, "trough" if env == "braided" else "planar", rng
    )
    if cross_overlay.size != 1:
        updated = np.clip(updated + cross_overlay * cross_strength, 0.0, 1.0)
        masks["cross_bed"] = cross_overlay
        ripple_base = _first_available(masks, "overbank", "floodplain")
        ripple_overlay = ripple_mark_texture(
            ripple_base,
            rng,
            wavelength_px=float(ripple_wavelength) if ripple_wavelength is not None else None,
        )
    if ripple_overlay.size != 1:
        updated = np.clip(updated + ripple_overlay * ripple_strength, 0.0, 1.0)
        masks["ripple"] = ripple_overlay
    channel_base = _first_available(masks, "channel", "branch_channel")
    accretion = lateral_accretion_surface(channel_base, rng)
    if accretion.size != 1:
        masks["lateral_accretion"] = np.clip(accretion * lateral_strength, 0.0, 1.0)
    floodplain_base = _first_available(masks, "overbank", "floodplain")
    fining_mask, mudstone_mask = fining_upward_and_mudstone(
        channel_base,
        floodplain_base,
        rng,
    )
    if fining_mask.size != 1:
        masks["fining_upward"] = np.clip(fining_mask * fining_strength, 0.0, 1.0)
    if mudstone_mask.size != 1:
        masks["overbank_mudstone"] = np.clip(mudstone_mask * mudstone_strength, 0.0, 1.0)
    masks["realization_metadata"] = _petrology_metadata(masks)
    return updated, masks


def _petrology_metadata(masks: Dict[str, Array]) -> dict:
    channel_fill = float(masks.get("channel_fill", np.zeros(1)).mean())
    overbank_arr = _first_available(masks, "overbank", "floodplain")
    if overbank_arr is None:
        overbank_arr = np.zeros(1)
    overbank = float(overbank_arr.mean())
    marsh = float(masks.get("marsh", np.zeros(1)).mean())
    total = channel_fill + overbank + marsh + 1e-6
    feldspar = np.clip(channel_fill / total, 0.2, 0.7)
    clay = np.clip((overbank + marsh) / total * 0.5, 0.1, 0.6)
    quartz = max(0.0, 1.0 - feldspar - clay)
    norm = feldspar + clay + quartz + 1e-9
    mineralogy = {
        "feldspar": round(feldspar / norm, 3),
        "quartz": round(quartz / norm, 3),
        "clay": round(clay / norm, 3),
    }
    cement = "kaolinite" if marsh > 0.2 else "calcite"
    mud_clasts = bool(overbank > 0.1)
    return {
        "mineralogy": mineralogy,
        "cement_signature": cement,
        "mud_clasts_bool": mud_clasts,
    }
