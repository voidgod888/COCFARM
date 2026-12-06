"""Scouting-time detector for progress bases (aligned collector rows or
densely packed isometric wall grids).

Ported from MIT-licensed ``ARTA-MA/Harvester`` (``wall_grid.rs`` and
``progress_scores``): pure NumPy + OpenCV at ``960 x 540`` with zero Qt or
Windows dependencies.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np
from numpy.lib.stride_tricks import as_strided

NORMAL_SIZE = (960, 540)  # (width, height)

# Isometric wall-grid sampling constants (960 x 540).
_GRID_COLS = 81
_GRID_ROWS = 40
_GRID_X0 = 80
_GRID_Y0 = 42
_GRID_STEP = 10
_PATCH_N = 81
_MIN_VAR = float((_PATCH_N * 13) ** 2)
_MIN_R2 = 0.40
_WALL_OFFSETS = ((8, 6), (7, 5), (9, 7), (6, 4), (10, 7), (11, 8), (13, 10))
_MIN_WALL_CELLS = 48

# Precompute HUD exclusion mask for 960x540 wall grids.
_XS = _GRID_X0 + _GRID_STEP * np.arange(_GRID_COLS, dtype=np.intp)
_YS = _GRID_Y0 + _GRID_STEP * np.arange(_GRID_ROWS, dtype=np.intp)
_X2D, _Y2D = np.meshgrid(_XS, _YS)
_HUD_MASK = (
    ((((_X2D < 165) | (_X2D > 770)) & (_Y2D < 155)) | ((_X2D > 795) & (_Y2D > 360)))
)
_ACTIVE_MASK = ~_HUD_MASK


@dataclass(frozen=True)
class ProgressScore:
    cluster: float
    blobs: int
    group: int
    aligned: int
    wall_grid: tuple[int, tuple[int, int]] | None = None

    @property
    def collector_layout(self) -> bool:
        return self.aligned >= 5 and self.aligned * 5 >= self.group * 4 and self.cluster >= 0.75

    @property
    def hit(self) -> bool:
        return self.wall_grid is not None or self.collector_layout

    def consistent_with(self, other: ProgressScore) -> bool:
        if self.wall_grid is not None and other.wall_grid is not None:
            a, b = self.wall_grid[1], other.wall_grid[1]
            if abs(a[0] - b[0]) <= 65 and abs(a[1] - b[1]) <= 65:
                return True
        return self.collector_layout and other.collector_layout and abs(self.aligned - other.aligned) <= 1

    @property
    def reason(self) -> str:
        if self.wall_grid is not None:
            return "densely packed walls repeating in both directions"
        if self.collector_layout:
            return f"{self.aligned} of {self.blobs} similar domes in a repeating layout"
        return f"cluster={self.cluster:.2f} group={self.group}/{self.blobs}"


def _patch_view(features: np.ndarray, y0: int, x0: int) -> np.ndarray:
    """Zero-copy ``(2, 40, 81, 9, 9)`` strided patch view into ``(2, 540, 960)`` features."""
    sub = features[:, y0 - 12:, x0 - 12:]
    sc, sy, sx = sub.strides
    return as_strided(
        sub,
        shape=(2, _GRID_ROWS, _GRID_COLS, 9, 9),
        strides=(sc, _GRID_STEP * sy, _GRID_STEP * sx, 3 * sy, 3 * sx),
        writeable=False,
    )


def detect_wall_grid(frame_960: np.ndarray) -> tuple[int, tuple[int, int]] | None:
    """Detect a dense isometric repeating wall block on a ``960 x 540`` BGR frame."""
    if frame_960.shape[0] != NORMAL_SIZE[1] or frame_960.shape[1] != NORMAL_SIZE[0]:
        raise ValueError(f"expected {NORMAL_SIZE[0]}x{NORMAL_SIZE[1]} frame, got {frame_960.shape[1]}x{frame_960.shape[0]}")
    b8, g8, r8 = cv2.split(frame_960)
    cmax = cv2.max(cv2.max(b8, g8), r8)
    cmin = cv2.min(cv2.min(b8, g8), r8)
    chroma = cv2.subtract(cmax, cmin).astype(np.float32)
    luma = (
        (b8.astype(np.uint16) + (g8.astype(np.uint16) << 1) + r8.astype(np.uint16)) >> 2
    ).astype(np.float32)
    features = np.stack((luma, chroma), axis=0)

    a = np.ascontiguousarray(_patch_view(features, _GRID_Y0, _GRID_X0)).reshape(2, _GRID_ROWS, _GRID_COLS, _PATCH_N)
    a_sum = a.sum(axis=-1)
    a_zm = a - (a_sum * (1.0 / _PATCH_N))[..., None]
    var_a = float(_PATCH_N) * np.einsum("...i,...i->...", a_zm, a_zm)
    base_ok = (var_a >= _MIN_VAR) & _ACTIVE_MASK
    if int((base_ok[0] | base_ok[1]).sum()) < _MIN_WALL_CELLS:
        return None

    best: tuple[int, tuple[int, int]] | None = None
    for dx, dy in _WALL_OFFSETS:
        left = np.ascontiguousarray(
            _patch_view(features, _GRID_Y0 + dy, _GRID_X0 - dx)
        ).reshape(2, _GRID_ROWS, _GRID_COLS, _PATCH_N)
        l_sum = left.sum(axis=-1)
        l_sq = np.einsum("...i,...i->...", left, left)
        var_l = float(_PATCH_N) * l_sq - l_sum * l_sum
        cov_l = float(_PATCH_N) * np.einsum("...i,...i->...", a_zm, left)
        ok_l = (
            base_ok
            & (var_l >= _MIN_VAR)
            & (cov_l > 0.0)
            & ((cov_l * cov_l) > (_MIN_R2 * var_a * var_l))
        )
        if int((ok_l[0] | ok_l[1]).sum()) < _MIN_WALL_CELLS:
            continue

        right = np.ascontiguousarray(
            _patch_view(features, _GRID_Y0 + dy, _GRID_X0 + dx)
        ).reshape(2, _GRID_ROWS, _GRID_COLS, _PATCH_N)
        r_sum = right.sum(axis=-1)
        r_sq = np.einsum("...i,...i->...", right, right)
        var_r = float(_PATCH_N) * r_sq - r_sum * r_sum
        cov_r = float(_PATCH_N) * np.einsum("...i,...i->...", a_zm, right)
        ok = (
            ok_l
            & (var_r >= _MIN_VAR)
            & (cov_r > 0.0)
            & ((cov_r * cov_r) > (_MIN_R2 * var_a * var_r))
        )
        grid_mask = ok[0] | ok[1]
        if int(grid_mask.sum()) < _MIN_WALL_CELLS:
            continue

        count, _labels, stats, centroids = cv2.connectedComponentsWithStats(
            grid_mask.astype(np.uint8), connectivity=4,
        )
        for idx in range(1, count):
            _x, _y, cw, ch, area = (int(v) for v in stats[idx])
            if area >= _MIN_WALL_CELLS and cw >= 7 and ch >= 5 and area * 7 >= cw * ch:
                if best is None or area > best[0]:
                    cx, cy = float(centroids[idx][0]), float(centroids[idx][1])
                    best = (area, (_GRID_X0 + _GRID_STEP * int(cx), _GRID_Y0 + _GRID_STEP * int(cy)))
    return best


def detect_collector_layout(frame_960: np.ndarray) -> tuple[float, int, int, int]:
    """Detect repeating rows/grids of elixir collectors/storages on ``960 x 540`` BGR."""
    if frame_960.shape[0] != NORMAL_SIZE[1] or frame_960.shape[1] != NORMAL_SIZE[0]:
        raise ValueError(f"expected {NORMAL_SIZE[0]}x{NORMAL_SIZE[1]} frame, got {frame_960.shape[1]}x{frame_960.shape[0]}")
    hsv = cv2.cvtColor(frame_960, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (140, 81, 121), (170, 255, 255))
    # Exclude HUD corners matching Harvester.
    mask[:165, :170] = 0
    mask[:180, 750:] = 0
    mask[450:, :] = 0
    mask[370:, 800:] = 0

    count, _labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=4)
    if count <= 1:
        return 0.0, 0, 0, 0
    st = stats[1:]
    areas = st[:, cv2.CC_STAT_AREA]
    ws = st[:, cv2.CC_STAT_WIDTH]
    hs = st[:, cv2.CC_STAT_HEIGHT]
    safe_hs = np.maximum(hs, 1)
    keep = (
        (areas >= 50)
        & (areas <= 1000)
        & (ws * 100 >= safe_hs * 65)
        & (ws * 10 <= safe_hs * 19)
        & (areas * 100 >= ws * hs * 44)
    )
    idxs = np.flatnonzero(keep)
    if idxs.size == 0:
        return 0.0, 0, 0, 0
    domes: list[tuple[float, float, int, int, int]] = [
        (float(centroids[i + 1, 0]), float(centroids[i + 1, 1]), int(ws[i]), int(hs[i]), int(areas[i]))
        for i in idxs
    ]

    best_cluster, best_group, best_aligned = 0.0, 0, 0
    total = len(domes)
    for cx, cy, cw, ch, carea in domes:
        nearby = [
            b for b in domes
            if (b[0] - cx) ** 2 + (b[1] - cy) ** 2 < 90.0 * 90.0
            and (min(carea, b[4]) / max(carea, b[4])) >= 0.65
            and (min(cw, b[2]) / max(cw, b[2])) >= 0.72
            and (min(ch, b[3]) / max(ch, b[3])) >= 0.72
        ]
        share = len(nearby) / total
        aligned = 0
        if len(nearby) >= 5 and share >= 0.75:
            min_space = float(max(cw, ch))
            for ox, oy, *_ in nearby:
                dx, dy = ox - cx, oy - cy
                spacing = (dx * dx + dy * dy) ** 0.5
                if not (min_space <= spacing <= 58.0):
                    continue
                tol = max(1.8, min(4.5, spacing * 0.13))
                support = [False] * len(nearby)
                pairs = 0
                for i, (ax, ay, *_) in enumerate(nearby):
                    for j, (bx, by, *_) in enumerate(nearby):
                        if (((bx - ax - dx) ** 2 + (by - ay - dy) ** 2) ** 0.5) <= tol:
                            support[i] = True
                            support[j] = True
                            pairs += 1
                            break
                if pairs >= 3:
                    aligned = max(aligned, sum(1 for flag in support if flag))
        if (aligned, len(nearby)) > (best_aligned, best_group):
            best_aligned = aligned
            best_group = len(nearby)
            best_cluster = share
    return best_cluster, total, best_group, best_aligned


def score(screen: np.ndarray) -> ProgressScore:
    """Score a scouting ``screen`` (any resolution) for progress-base patterns."""
    if screen is None or screen.size == 0:
        return ProgressScore(0.0, 0, 0, 0, None)
    if (screen.shape[1], screen.shape[0]) != NORMAL_SIZE:
        frame = cv2.resize(screen, NORMAL_SIZE, interpolation=cv2.INTER_AREA)
    else:
        frame = screen
    cluster, blobs, group, aligned = detect_collector_layout(frame)
    grid = None if (aligned >= 5 and aligned * 5 >= group * 4 and cluster >= 0.75) else detect_wall_grid(frame)
    return ProgressScore(cluster=cluster, blobs=blobs, group=group, aligned=aligned, wall_grid=grid)


def confirm(frames: Sequence[np.ndarray], required: int = 2) -> ProgressScore | None:
    """Verify at least ``required`` frames agree on a consistent progress-base hit."""
    if len(frames) < required:
        return None
    scores = [score(f) for f in frames]
    hits = [s for s in scores if s.hit]
    if len(hits) < required:
        return None
    first = hits[0]
    if all(first.consistent_with(s) for s in hits[1:]):
        return hits[-1]
    return None
