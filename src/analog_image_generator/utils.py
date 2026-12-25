"""Shared utilities (grids, palettes, helpers).

Each helper maps back to a GEOLOGIC_RULES notebook anchor so generator modules
and reporting code share a single implementation surface. The anchors relevant
to this module live in ``docs/GEOLOGIC_RULES.md`` under the **Utilities**
section.
"""

from __future__ import annotations

from hashlib import blake2b
from typing import Iterable, Mapping, Sequence

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

Array = NDArray[np.float32]
RGBArray = NDArray[np.float32]

PaletteEntry = Mapping[str, str | Sequence[float] | Sequence[int]]

__all__ = [
    "seeded_rng",
    "rng_for_env",
    "make_field",
    "normalized_coords",
    "distance_to_mask",
    "signed_distance",
    "blend_masks",
    "boolean_stack_to_rgb",
    "mask_metadata",
    "palette_for_env",
    "PALETTES",
    # Geometric helpers (physics-based generation)
    "compute_local_curvature",
    "compute_arc_angle",
    "generate_circular_arc",
    "measure_wavelength",
    "measure_sinuosity",
    "measure_radius_of_curvature",
]


PALETTES: dict[str, list[dict[str, str]]] = {
    "fluvial": [
        # Meandering
        {"facies": "channel", "color": "#0f3057"},
        {"facies": "pointbar", "color": "#d98943"},
        {"facies": "levee", "color": "#f2c335"},
        {"facies": "floodplain", "color": "#6b705c"},
        {"facies": "oxbow", "color": "#9a6d38"},
        # Braided
        {"facies": "bar", "color": "#f4a261"},
        {"facies": "chute", "color": "#c06c84"},
        # Anastomosing
        {"facies": "branch_channel", "color": "#264653"},
        {"facies": "marsh", "color": "#81b29a"},
        {"facies": "fan", "color": "#e07a5f"},
        # Overlays / facies textures (kept grayscale-ish)
        {"facies": "channel_fill", "color": "#b0bec5"},
        {"facies": "cross_bed", "color": "#9e9e9e"},
        {"facies": "ripple", "color": "#8c8c8c"},
        {"facies": "fining_upward", "color": "#777777"},
        {"facies": "overbank_mudstone", "color": "#999999"},
        {"facies": "lateral_accretion", "color": "#bbbbbb"},
    ],
    "braided": [
        {"facies": "thread", "color": "#184e77"},
        {"facies": "bar", "color": "#f4a261"},
        {"facies": "chute", "color": "#c06c84"},
        {"facies": "floodplain", "color": "#6d6875"},
    ],
    "anastomosing": [
        {"facies": "channel", "color": "#264653"},
        {"facies": "levee", "color": "#a7c957"},
        {"facies": "marsh", "color": "#81b29a"},
        {"facies": "floodplain", "color": "#b08968"},
        {"facies": "fan", "color": "#e07a5f"},
    ],
    "aeolian": [
        {"facies": "crest", "color": "#d9ae61"},
        {"facies": "slipface", "color": "#a05c17"},
        {"facies": "stoss", "color": "#f2cc8f"},
        {"facies": "interdune", "color": "#6e6a5e"},
    ],
    "estuarine": [
        {"facies": "channel", "color": "#335c67"},
        {"facies": "bar", "color": "#f3a712"},
        {"facies": "mudflat", "color": "#93827f"},
        {"facies": "shoreline", "color": "#f4d58d"},
    ],
}


def seeded_rng(seed: int) -> np.random.Generator:
    """Return a deterministic ``numpy`` Generator (Utilities → RNG anchor)."""

    seed = int(seed) % (2**32)
    bitgen = np.random.PCG64(seed)
    return np.random.Generator(bitgen)


def rng_for_env(env: str, base_seed: int) -> np.random.Generator:
    """Derive a reproducible sub-seed for *env* (Utilities → env-rng anchor)."""

    label = env.strip().lower()
    digest = blake2b(f"{label}:{base_seed}".encode("utf-8"), digest_size=8).digest()
    derived_seed = int.from_bytes(digest, "little") % (2**32)
    return seeded_rng(derived_seed)


def make_field(height: int, width: int, fill: float = 0.0) -> Array:
    """Allocate an ``H×W`` float32 field filled with ``fill`` (utilities-grids)."""

    _validate_hw(height, width)
    return np.full((height, width), fill, dtype=np.float32)


def normalized_coords(
    height: int,
    width: int,
    *,
    space: str = "01",
) -> tuple[Array, Array]:
    """Return normalized coordinate grids (utilities-grids anchor)."""

    _validate_hw(height, width)
    scale = np.linspace(0.0, 1.0, height, dtype=np.float32)
    yy = np.repeat(scale[:, None], width, axis=1)
    scale_x = np.linspace(0.0, 1.0, width, dtype=np.float32)
    xx = np.repeat(scale_x[None, :], height, axis=0)
    if space == "-11":
        yy = yy * 2.0 - 1.0
        xx = xx * 2.0 - 1.0
    elif space != "01":
        raise ValueError("space must be '01' or '-11'")
    return yy.astype(np.float32), xx.astype(np.float32)


def distance_to_mask(mask: np.ndarray, *, sampling: Sequence[float] | float | None = None) -> Array:
    """Unsigned distance (px) to the nearest mask pixel (utilities-distance)."""

    mask_bool = _mask_bool(mask)
    distances = ndimage.distance_transform_edt(~mask_bool, sampling=sampling)
    return distances.astype(np.float32)


def signed_distance(
    mask: np.ndarray,
    *,
    sampling: Sequence[float] | float | None = None,
    invert: bool = False,
) -> Array:
    """Signed EDT, negative inside the mask by default (utilities-distance)."""

    mask_bool = _mask_bool(mask)
    outside = ndimage.distance_transform_edt(~mask_bool, sampling=sampling)
    inside = ndimage.distance_transform_edt(mask_bool, sampling=sampling)
    signed = outside.astype(np.float32)
    signed[mask_bool] = -inside[mask_bool]
    if invert:
        signed = -signed
    return signed


def blend_masks(masks: Sequence[np.ndarray], weights: Sequence[float] | None = None) -> Array:
    """Weighted blend of masks (utilities-blend anchor)."""

    if not masks:
        raise ValueError("At least one mask must be provided")
    stack = np.stack([_ensure_float(mask) for mask in masks], axis=0)
    if weights is None:
        blended = stack.mean(axis=0)
    else:
        weight_arr = np.asarray(weights, dtype=np.float32)
        if weight_arr.shape[0] != stack.shape[0]:
            raise ValueError("weights length must match masks length")
        weight_arr = weight_arr[:, None, None]
        blended = np.sum(stack * weight_arr, axis=0)
        denom = float(weight_arr.sum())
        if denom != 0.0:
            blended /= denom
    return np.clip(blended, 0.0, 1.0).astype(np.float32)


def boolean_stack_to_rgb(
    masks: Mapping[str, np.ndarray],
    palette: Sequence[PaletteEntry],
) -> RGBArray:
    """Map boolean masks to RGB rasters (utilities-rgb anchor)."""

    if not masks:
        raise ValueError("masks must contain at least one entry")
    height, width = _infer_hw(masks.values())
    rgb = np.zeros((height, width, 3), dtype=np.float32)
    for entry in palette:
        facies = entry.get("facies")
        if facies is None or facies not in masks:
            continue
        mask = _ensure_float(masks[facies])
        color = np.asarray(_color_to_rgb(entry.get("color")), dtype=np.float32)
        rgb += mask[..., None] * color
    return np.clip(rgb, 0.0, 1.0)


def mask_metadata(mask: np.ndarray) -> dict[str, int | str]:
    """Return serialization metadata for mask arrays (utilities-rgb anchor)."""

    arr = _ensure_float(mask)
    height, width = arr.shape
    return {"dtype": str(arr.dtype), "height": height, "width": width}


def palette_for_env(env: str) -> list[dict[str, str]]:
    """Lookup the default palette declared in ``docs/PALETTES.md`` (utilities-palettes)."""

    env_key = env.strip().lower()
    if env_key not in PALETTES:
        raise ValueError(f"Unknown environment palette: {env}")
    return [dict(entry) for entry in PALETTES[env_key]]


# ---------------------------------------------------------------------------
# Geometric helper functions for physics-based generation (anchor: geo-helpers)
# ---------------------------------------------------------------------------


def compute_local_curvature(centerline: Array, sigma: float = 2.0) -> Array:
    """Compute local signed curvature along a centerline using finite differences.

    The curvature formula for a plane curve y = f(x) is:
        κ = d²y/dx² / (1 + (dy/dx)²)^(3/2)

    Positive curvature indicates the curve bends upward (left turn in downstream
    direction), negative indicates downward bend (right turn).

    Args:
        centerline: 1D array of y-coordinates at regular x-spacing
        sigma: Gaussian smoothing sigma before differentiation (reduces noise)

    Returns:
        Array of signed curvature values at each x position
    """
    if centerline.ndim != 1:
        raise ValueError("centerline must be 1D array of y-coordinates")
    if len(centerline) < 3:
        raise ValueError("centerline must have at least 3 points")

    # Smooth to reduce noise before differentiation
    if sigma > 0:
        y = ndimage.gaussian_filter1d(centerline.astype(np.float64), sigma=sigma)
    else:
        y = centerline.astype(np.float64)

    # First and second derivatives via central differences
    dy = np.gradient(y)
    d2y = np.gradient(dy)

    # Curvature formula: κ = d²y/dx² / (1 + (dy/dx)²)^(3/2)
    denom = (1.0 + dy**2) ** 1.5
    # Avoid division by zero
    denom = np.maximum(denom, 1e-10)
    curvature = d2y / denom

    return curvature.astype(np.float32)


def compute_arc_angle(wavelength: float, radius: float) -> float:
    """Compute the arc angle for a meander bend given wavelength and radius.

    For a meander bend approximated as a circular arc, the relationship is:
        λ/2 = R × sin(θ)   (half-wavelength spans chord of arc)

    where θ is the arc half-angle. Solving: θ = arcsin(λ / (2R))

    The full arc angle is 2θ.

    Args:
        wavelength: Meander wavelength (λ)
        radius: Radius of curvature (R_c)

    Returns:
        Arc angle in radians (full arc, 2θ)
    """
    if wavelength <= 0 or radius <= 0:
        raise ValueError("wavelength and radius must be positive")

    ratio = wavelength / (2.0 * radius)
    # Clamp to valid arcsin domain
    ratio = np.clip(ratio, -1.0, 1.0)
    half_angle = np.arcsin(ratio)

    return float(2.0 * half_angle)


def generate_circular_arc(
    start_pos: tuple[float, float],
    radius: float,
    arc_angle: float,
    sign: int,
    initial_direction: float,
    num_points: int = 50,
) -> Array:
    """Generate points along a circular arc for meander bend construction.

    Creates a sequence of (x, y) points along a circular arc starting from
    start_pos, with the specified radius and arc angle.

    Args:
        start_pos: Starting position (x, y)
        radius: Arc radius (R_c)
        arc_angle: Total arc angle in radians
        sign: +1 for left bend, -1 for right bend
        initial_direction: Initial downstream direction in radians (0 = +x axis)
        num_points: Number of points to generate along arc

    Returns:
        Array of shape (num_points, 2) with (x, y) coordinates
    """
    if radius <= 0:
        raise ValueError("radius must be positive")
    if num_points < 2:
        raise ValueError("num_points must be at least 2")

    # Compute center of the arc circle
    # Center is perpendicular to initial direction, offset by radius
    perp_angle = initial_direction + sign * np.pi / 2
    cx = start_pos[0] + radius * np.cos(perp_angle)
    cy = start_pos[1] + radius * np.sin(perp_angle)

    # Starting angle from center to start_pos
    start_angle = np.arctan2(start_pos[1] - cy, start_pos[0] - cx)

    # Generate arc angles (direction of sweep depends on sign)
    # Positive sign (left turn) → counterclockwise sweep (increasing angles)
    # Negative sign (right turn) → clockwise sweep (decreasing angles)
    angles = np.linspace(0, sign * arc_angle, num_points)
    arc_angles = start_angle + angles

    # Compute points along the arc
    points = np.zeros((num_points, 2), dtype=np.float32)
    points[:, 0] = cx + radius * np.cos(arc_angles)
    points[:, 1] = cy + radius * np.sin(arc_angles)

    return points


def measure_wavelength(centerline: Array, min_prominence: float = 0.1) -> float:
    """Measure the dominant meander wavelength from a centerline.

    Uses zero-crossing detection to identify meander bends, then computes
    the average distance between successive zero-crossings (half-wavelength)
    and doubles it for full wavelength.

    Args:
        centerline: 1D array of y-coordinates (assumed mean-subtracted or centered)
        min_prominence: Minimum prominence for peak detection (fraction of range)

    Returns:
        Estimated wavelength in pixels (x-spacing units)
    """
    if centerline.ndim != 1:
        raise ValueError("centerline must be 1D array")
    if len(centerline) < 4:
        raise ValueError("centerline must have at least 4 points")

    # Center the signal
    y = centerline - np.mean(centerline)

    # Find zero-crossings
    crossings = np.where(np.diff(np.signbit(y)))[0]

    if len(crossings) < 2:
        # Not enough crossings - return full length as fallback
        return float(len(centerline))

    # Distances between successive crossings (half-wavelengths)
    half_wavelengths = np.diff(crossings)

    # Filter out very short segments (noise)
    min_half_wl = len(centerline) * 0.05  # At least 5% of total length
    valid = half_wavelengths > min_half_wl

    if not np.any(valid):
        return float(len(centerline))

    # Average half-wavelength, doubled for full wavelength
    mean_half_wl = float(np.mean(half_wavelengths[valid]))
    return 2.0 * mean_half_wl


def measure_sinuosity(centerline: Array, straight_length: float | None = None) -> float:
    """Measure sinuosity of a centerline: path_length / straight_line_distance.

    Sinuosity S = 1.0 for straight channels, S > 1.5 typically indicates
    meandering. The physics-based constraint is S ∈ [1.5, 3.0] for meandering.

    Args:
        centerline: 1D array of y-coordinates at unit x-spacing
        straight_length: Override for straight-line distance (defaults to len-1)

    Returns:
        Sinuosity ratio (≥ 1.0)
    """
    if centerline.ndim != 1:
        raise ValueError("centerline must be 1D array")
    if len(centerline) < 2:
        raise ValueError("centerline must have at least 2 points")

    n = len(centerline)

    # Path length: sum of segment lengths
    # At unit x-spacing, segment i has length sqrt(1 + (y[i+1]-y[i])²)
    dy = np.diff(centerline)
    segment_lengths = np.sqrt(1.0 + dy**2)
    path_length = float(np.sum(segment_lengths))

    # Straight-line distance (default: horizontal extent = n-1)
    if straight_length is None:
        # Euclidean distance from first to last point
        dx = float(n - 1)
        dy_total = float(centerline[-1] - centerline[0])
        straight_length = np.sqrt(dx**2 + dy_total**2)
        # Avoid division by zero for very short centerlines
        straight_length = max(straight_length, 1e-10)

    return path_length / straight_length


def measure_radius_of_curvature(
    centerline: Array, sigma: float = 2.0
) -> tuple[float, float]:
    """Measure radius of curvature statistics from a centerline.

    Computes the local curvature at each point, then returns statistics
    of the radius of curvature R_c = 1/|κ| at bend apices (local maxima
    of |curvature|).

    Args:
        centerline: 1D array of y-coordinates
        sigma: Smoothing sigma for curvature computation

    Returns:
        Tuple of (median_Rc, mean_Rc) in pixels
    """
    if centerline.ndim != 1:
        raise ValueError("centerline must be 1D array")
    if len(centerline) < 5:
        raise ValueError("centerline must have at least 5 points")

    curvature = compute_local_curvature(centerline, sigma=sigma)
    abs_curvature = np.abs(curvature)

    # Find local maxima of |curvature| (bend apices)
    # A point is a local max if it's greater than both neighbors
    peaks = []
    for i in range(1, len(abs_curvature) - 1):
        if abs_curvature[i] > abs_curvature[i - 1] and abs_curvature[i] > abs_curvature[i + 1]:
            if abs_curvature[i] > 1e-6:  # Skip near-straight segments
                peaks.append(abs_curvature[i])

    if not peaks:
        # Fallback: use all non-zero curvatures
        nonzero = abs_curvature[abs_curvature > 1e-6]
        if len(nonzero) == 0:
            # Straight line - infinite radius
            return (float("inf"), float("inf"))
        peaks = nonzero.tolist()

    # Radius of curvature R_c = 1/|κ|
    radii = [1.0 / k for k in peaks]

    median_rc = float(np.median(radii))
    mean_rc = float(np.mean(radii))

    return (median_rc, mean_rc)


def _validate_hw(height: int, width: int) -> None:
    if height <= 0 or width <= 0:
        raise ValueError("height and width must be positive")


def _ensure_float(array: np.ndarray) -> Array:
    arr = np.asarray(array, dtype=np.float32)
    if arr.ndim != 2:
        raise ValueError("mask arrays must be HxW")
    return arr


def _mask_bool(mask: np.ndarray) -> np.ndarray:
    arr = np.asarray(mask)
    if arr.ndim != 2:
        raise ValueError("mask must be HxW")
    return arr.astype(bool)


def _infer_hw(arrays: Iterable[np.ndarray]) -> tuple[int, int]:
    first_shape: tuple[int, int] | None = None
    for array in arrays:
        arr = np.asarray(array)
        if arr.ndim != 2:
            raise ValueError("mask arrays must be HxW")
        if first_shape is None:
            first_shape = arr.shape
        elif arr.shape != first_shape:
            raise ValueError("all mask arrays must share the same shape")
    if first_shape is None:
        raise ValueError("no arrays provided")
    return first_shape


def _color_to_rgb(
    color: str | Sequence[float] | Sequence[int] | None,
) -> tuple[float, float, float]:
    if color is None:
        return (1.0, 1.0, 1.0)
    if isinstance(color, str):
        value = color.lstrip("#")
        if len(value) != 6:
            raise ValueError(f"Unsupported color format: {color}")
        r = int(value[0:2], 16) / 255.0
        g = int(value[2:4], 16) / 255.0
        b = int(value[4:6], 16) / 255.0
        return (r, g, b)
    seq = list(color)
    if len(seq) != 3:
        raise ValueError("RGB colors must have three components")
    if max(seq) > 1.0:
        return tuple(float(c) / 255.0 for c in seq)
    return tuple(float(c) for c in seq)
