#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "ai-edge-litert>=1.0",
#   "numpy>=1.26",
#   "pillow>=10.0",
#   "pypdfium2>=4.0",
#   "rarfile>=4.0",
# ]
# ///
"""
Generate embedded CBXY panel metadata.

This tool uses the same TFLite model as Chika
(`manga_panel_detector_int8.tflite`) and ports Chika's detection post-processing
(YOLO decode + suppression, gap filling, reading order, merge/divide planning).

The output follows the CBXY Embedded Format Specification v0.2.0:
https://github.com/Jesuslconde/cbxy-embedded/blob/main/spec/v0.2.0.md

    comic.cbz
    ├── page-001.jpg
    └── cbxy/
        └── page-001.json

The exported boxes are the final regions produced by the detection pipeline,
WITHOUT the reader's visual breathing margin. That margin is a presentation
choice of each reader and is not part of the CBXY specification.

Usage:
    python cbx2_tool.py comic.cbz
    python cbx2_tool.py comic.cbr --rtl
    python cbx2_tool.py comic.pdf
    python cbx2_tool.py comics/ --in-place
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

try:
    import numpy as np
    from PIL import Image
except ImportError as exc:  # pragma: no cover - exercised only without deps
    sys.stderr.write(
        "Missing dependencies. Install them with:\n"
        "  pip install -r requirements.txt\n"
        "or run this file with uv:\n"
        "  uv run cbx2_tool.py comic.cbz\n"
    )
    raise SystemExit(2) from exc

try:
    from ai_edge_litert.interpreter import Interpreter
except ImportError:  # pragma: no cover - alternative LiteRT/TFLite runtimes
    try:
        from tflite_runtime.interpreter import Interpreter
    except ImportError:
        try:
            from tensorflow.lite.python.interpreter import Interpreter
        except ImportError as exc:
            sys.stderr.write(
                "Missing a TFLite runtime. Install 'ai-edge-litert' "
                "(pip install -r requirements.txt).\n"
            )
            raise SystemExit(2) from exc


# ---------------------------------------------------------------------------
# Version
# ---------------------------------------------------------------------------

__version__ = "0.1.0"


# ---------------------------------------------------------------------------
# Shared model constants
# ---------------------------------------------------------------------------

MODEL_INPUT_SIZE = 640
CONFIDENCE = 0.25
NMS_IOU = 0.45
CONTAINMENT = 0.6
MIN_AREA_FRACTION = 0.008
PANEL_CLASS = 0
TEXT_CLASS = 1

IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "gif", "bmp", "avif"}
METADATA_DIR = "cbxy/"

# Pillow warns at ~89 MP and aborts at ~179 MP because huge images can be
# decompression bombs. Comic scans are trusted local files, and a 2x upscaled
# page (e.g. 5000x7000 -> 10000x14000) easily exceeds both limits. Raise the
# ceiling so valid pages are neither noisy nor rejected, while keeping a bound
# for unexpectedly huge files.
MAX_IMAGE_PIXELS = 256_000_000
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS


# ---------------------------------------------------------------------------
# Panel model and post-processing (port of :shared detection code)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Panel:
    left: float
    top: float
    right: float
    bottom: float

    @property
    def width(self) -> float:
        return max(0.0, self.right - self.left)

    @property
    def height(self) -> float:
        return max(0.0, self.bottom - self.top)

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def center_x(self) -> float:
        return (self.left + self.right) / 2.0

    @property
    def center_y(self) -> float:
        return (self.top + self.bottom) / 2.0


FULL_PAGE = Panel(0.0, 0.0, 1.0, 1.0)


@dataclass(frozen=True)
class Letterbox:
    scale: float
    pad_x: int
    pad_y: int
    new_w: int
    new_h: int

    @staticmethod
    def fit(page_w: int, page_h: int, input_size: int = MODEL_INPUT_SIZE) -> "Letterbox":
        scale = min(input_size / float(page_w), input_size / float(page_h))
        new_w = max(1, int(page_w * scale))
        new_h = max(1, int(page_h * scale))
        return Letterbox(
            scale=scale,
            pad_x=(input_size - new_w) // 2,
            pad_y=(input_size - new_h) // 2,
            new_w=new_w,
            new_h=new_h,
        )


@dataclass
class DetectResult:
    panels: list[Panel]
    bubbles: list[Panel]


def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, value))


def _iou(a: Sequence[float], b: Sequence[float]) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    union = area_a + area_b - inter
    return 0.0 if union <= 0.0 else inter / union


def _contained_fraction(inner: Sequence[float], outer: Sequence[float]) -> float:
    ix = max(0.0, min(inner[2], outer[2]) - max(inner[0], outer[0]))
    iy = max(0.0, min(inner[3], outer[3]) - max(inner[1], outer[1]))
    inner_area = (inner[2] - inner[0]) * (inner[3] - inner[1])
    return 0.0 if inner_area <= 0.0 else (ix * iy) / inner_area


def _suppress(boxes: Sequence[Sequence[float]]) -> list[list[float]]:
    """Greedy suppression by confidence, matching YoloPanelDecoder.suppress."""
    ordered = sorted(boxes, key=lambda b: b[4], reverse=True)
    kept: list[list[float]] = []
    for box in ordered:
        redundant = any(
            _iou(existing, box) > NMS_IOU
            or _contained_fraction(box, existing) > CONTAINMENT
            for existing in kept
        )
        if redundant:
            continue
        kept = [
            existing
            for existing in kept
            if _contained_fraction(existing, box) <= CONTAINMENT
        ]
        kept.append(list(box))
    return kept


def _to_panels(
    boxes: Sequence[Sequence[float]],
    lb: Letterbox,
    page_w: int,
    page_h: int,
    min_area_fraction: float,
) -> list[Panel]:
    min_area = min_area_fraction * MODEL_INPUT_SIZE * MODEL_INPUT_SIZE
    result: list[Panel] = []
    for box in boxes:
        w = max(0.0, box[2] - box[0])
        h = max(0.0, box[3] - box[1])
        if w * h < min_area:
            continue
        left = _clamp01((box[0] - lb.pad_x) / lb.scale / page_w)
        top = _clamp01((box[1] - lb.pad_y) / lb.scale / page_h)
        right = _clamp01((box[2] - lb.pad_x) / lb.scale / page_w)
        bottom = _clamp01((box[3] - lb.pad_y) / lb.scale / page_h)
        if right > left and bottom > top:
            result.append(Panel(left, top, right, bottom))
    return result


class MangaPanelDetector:
    """Runs the Chika TFLite model and decodes panels/bubbles like the app."""

    def __init__(self, model_path: Path, num_threads: int = 4):
        self.interpreter = Interpreter(
            model_path=str(model_path),
            num_threads=max(1, num_threads),
        )
        self.interpreter.allocate_tensors()
        self.input_detail = self.interpreter.get_input_details()[0]
        self.output_detail = self.interpreter.get_output_details()[0]

        shape = self.input_detail["shape"]
        if len(shape) != 4 or int(shape[1]) != MODEL_INPUT_SIZE or int(shape[2]) != MODEL_INPUT_SIZE:
            raise ValueError(
                f"Unexpected model input shape {tuple(int(v) for v in shape)}; "
                f"this tool expects [1,{MODEL_INPUT_SIZE},{MODEL_INPUT_SIZE},3]."
            )

    def detect(self, image: Image.Image) -> DetectResult:
        page_w, page_h = image.size
        lb = Letterbox.fit(page_w, page_h, MODEL_INPUT_SIZE)

        resized = image.resize((lb.new_w, lb.new_h), Image.Resampling.BILINEAR)
        canvas = np.full((MODEL_INPUT_SIZE, MODEL_INPUT_SIZE, 3), 114, dtype=np.uint8)
        canvas[lb.pad_y : lb.pad_y + lb.new_h, lb.pad_x : lb.pad_x + lb.new_w] = np.asarray(
            resized, dtype=np.uint8
        )
        self.interpreter.set_tensor(
            self.input_detail["index"], self._input_tensor(canvas)
        )
        self.interpreter.invoke()

        raw = self.interpreter.get_tensor(self.output_detail["index"])
        raw = self._dequantize_output(raw)
        return self._decode(raw, lb, page_w, page_h)

    def _input_tensor(self, rgb: np.ndarray) -> np.ndarray:
        dtype = self.input_detail["dtype"]
        if dtype == np.float32:
            tensor = rgb.astype(np.float32) / 255.0
        elif dtype == np.uint8:
            tensor = rgb
        elif dtype == np.int8:
            scale, zero = self.input_detail["quantization"]
            if scale == 0:
                raise ValueError("int8 input tensor has no quantization params")
            tensor = np.clip(
                np.rint(rgb.astype(np.float32) / 255.0 / scale + zero), -128, 127
            ).astype(np.int8)
        else:
            raise ValueError(f"Unsupported input dtype: {dtype}")
        return np.expand_dims(tensor, axis=0)

    def _dequantize_output(self, raw: np.ndarray) -> np.ndarray:
        if raw.dtype not in (np.int8, np.uint8):
            return raw.astype(np.float32)
        scale, zero = self.output_detail["quantization"]
        if scale == 0:
            return raw.astype(np.float32)
        return (raw.astype(np.float32) - float(zero)) * float(scale)

    def _decode(
        self, raw: np.ndarray, lb: Letterbox, page_w: int, page_h: int
    ) -> DetectResult:
        if raw.ndim == 3:
            raw = raw[0]
        if raw.ndim != 2:
            return DetectResult([], [])

        rows, cols = raw.shape
        transposed = rows < cols  # [attrs, anchors] instead of [anchors, attrs]
        if transposed:
            attrs, preds = rows, cols
        else:
            attrs, preds = cols, rows

        def at(pred: int, attr: int) -> float:
            return float(raw[attr, pred] if transposed else raw[pred, attr])

        if attrs < 6:
            return DetectResult([], [])

        end_to_end = preds <= 1000

        max_coord = 0.0
        sampled = 0
        p = 0
        while p < preds and sampled < 64:
            value = max(at(p, 0), at(p, 1), at(p, 2), at(p, 3))
            if math.isfinite(value):
                max_coord = max(max_coord, value)
                sampled += 1
            p += 1
        coord_scale = float(MODEL_INPUT_SIZE) if max_coord <= 1.5 else 1.0

        panel_boxes: list[list[float]] = []
        bubble_boxes: list[list[float]] = []

        for i in range(preds):
            if end_to_end:
                score = at(i, 4)
                cls = int(at(i, 5))
            else:
                cls0 = at(i, 4)
                cls1 = at(i, 5)
                if cls0 >= cls1:
                    cls, score = PANEL_CLASS, cls0
                else:
                    cls, score = TEXT_CLASS, cls1

            if score < CONFIDENCE or cls not in (PANEL_CLASS, TEXT_CLASS):
                continue

            a = at(i, 0) * coord_scale
            b = at(i, 1) * coord_scale
            c = at(i, 2) * coord_scale
            d = at(i, 3) * coord_scale
            if end_to_end:
                x1, y1, x2, y2 = a, b, c, d
            else:
                x1, y1 = a - c / 2.0, b - d / 2.0
                x2, y2 = a + c / 2.0, b + d / 2.0

            box = [x1, y1, x2, y2, score]
            (panel_boxes if cls == PANEL_CLASS else bubble_boxes).append(box)

        panels = _to_panels(
            _suppress(panel_boxes), lb, page_w, page_h, MIN_AREA_FRACTION
        )
        bubbles = _to_panels(_suppress(bubble_boxes), lb, page_w, page_h, 0.0)
        return DetectResult(panels, bubbles)


# ---------------------------------------------------------------------------
# PanelGapFiller (port)
# ---------------------------------------------------------------------------


class PanelGapFiller:
    MIN_AREA_FRACTION = 0.07
    MIN_SIDE_FRACTION = 0.12
    GRID = 64
    MAX_FILLS = 8

    @dataclass(frozen=True)
    class Rect:
        x0: int
        y0: int
        x1: int
        y1: int
        cells: int

    @classmethod
    def fill(cls, panels: Sequence[Panel]) -> list[Panel]:
        if not panels:
            return list(panels)

        n = cls.GRID
        covered = [False] * (n * n)
        for gy in range(n):
            cy = (gy + 0.5) / n
            row = gy * n
            for gx in range(n):
                cx = (gx + 0.5) / n
                covered[row + gx] = any(
                    p.left <= cx <= p.right and p.top <= cy <= p.bottom for p in panels
                )

        cell_area = 1.0 / (n * n)
        gaps: list[Panel] = []
        for _ in range(cls.MAX_FILLS):
            rect = cls._largest_empty_rectangle(covered, n)
            if rect is None:
                break
            if rect.cells * cell_area < cls.MIN_AREA_FRACTION:
                break

            w_fraction = (rect.x1 - rect.x0 + 1) / n
            h_fraction = (rect.y1 - rect.y0 + 1) / n
            for yy in range(rect.y0, rect.y1 + 1):
                start = yy * n
                for xx in range(rect.x0, rect.x1 + 1):
                    covered[start + xx] = True

            if (
                w_fraction >= cls.MIN_SIDE_FRACTION
                and h_fraction >= cls.MIN_SIDE_FRACTION
            ):
                gaps.append(
                    Panel(
                        left=rect.x0 / n,
                        top=rect.y0 / n,
                        right=(rect.x1 + 1) / n,
                        bottom=(rect.y1 + 1) / n,
                    )
                )

        return list(panels) + gaps if gaps else list(panels)

    @classmethod
    def _largest_empty_rectangle(
        cls, covered: Sequence[bool], n: int
    ) -> "PanelGapFiller.Rect | None":
        height = [0] * n
        best: PanelGapFiller.Rect | None = None

        for y in range(n):
            for x in range(n):
                height[x] = 0 if covered[y * n + x] else height[x] + 1

            stack: list[int] = []
            for x in range(n + 1):
                h = height[x] if x < n else 0
                while stack and height[stack[-1]] >= h:
                    bar_height = height[stack.pop()]
                    left = 0 if not stack else stack[-1] + 1
                    right = x - 1
                    if bar_height > 0:
                        cells = bar_height * (right - left + 1)
                        if best is None or cells > best.cells:
                            best = cls.Rect(
                                x0=left,
                                y0=y - bar_height + 1,
                                x1=right,
                                y1=y,
                                cells=cells,
                            )
                if x < n:
                    stack.append(x)

        return best


# ---------------------------------------------------------------------------
# PanelOrdering (port)
# ---------------------------------------------------------------------------


class PanelOrdering:
    STRADDLE_TOLERANCE = 0.25
    ROW_BAND = 0.12

    @classmethod
    def order(cls, panels: Sequence[Panel], right_to_left: bool = False) -> list[Panel]:
        if len(panels) <= 1:
            return list(panels)
        return cls._cut(list(panels), right_to_left)

    @classmethod
    def _cut(cls, panels: list[Panel], right_to_left: bool) -> list[Panel]:
        if len(panels) <= 1:
            return panels

        horizontal = cls._find_cut(panels, vertical=False)
        if horizontal is not None:
            top, bottom = horizontal
            return cls._cut(top, right_to_left) + cls._cut(bottom, right_to_left)

        vertical = cls._find_cut(panels, vertical=True)
        if vertical is not None:
            left, right = vertical
            if right_to_left:
                return cls._cut(right, right_to_left) + cls._cut(left, right_to_left)
            return cls._cut(left, right_to_left) + cls._cut(right, right_to_left)

        by_top = sorted(panels, key=lambda p: p.top)
        rows: list[list[Panel]] = []
        for panel in by_top:
            if rows and panel.top - rows[-1][0].top <= cls.ROW_BAND:
                rows[-1].append(panel)
            else:
                rows.append([panel])

        return [
            panel
            for row in rows
            for panel in sorted(
                row,
                key=(lambda p: -p.left) if right_to_left else (lambda p: p.left),
            )
        ]

    @classmethod
    def _find_cut(
        cls, panels: Sequence[Panel], vertical: bool
    ) -> tuple[list[Panel], list[Panel]] | None:
        def start(p: Panel) -> float:
            return p.left if vertical else p.top

        def end(p: Panel) -> float:
            return p.right if vertical else p.bottom

        max_end = max(end(p) for p in panels)
        candidates = sorted(set(end(p) for p in panels))

        for line in candidates:
            if line >= max_end:
                continue
            first: list[Panel] = []
            second: list[Panel] = []
            valid = True

            for panel in panels:
                s, e = start(panel), end(panel)
                if e <= line:
                    first.append(panel)
                elif s >= line:
                    second.append(panel)
                else:
                    length = max(e - s, 1e-4)
                    cross_depth = min(e - line, line - s)
                    if cross_depth / length > cls.STRADDLE_TOLERANCE:
                        valid = False
                        break
                    if line - s >= e - line:
                        first.append(panel)
                    else:
                        second.append(panel)

            if valid and first and second:
                return first, second

        return None


# ---------------------------------------------------------------------------
# PanelPlanner (port)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PlannerConfig:
    small_area_fraction: float = 0.10
    big_area_fraction: float = 0.35
    square_aspect_low: float = 0.8
    square_aspect_high: float = 1.25
    adjacency_gap: float = 0.05
    adjacency_overlap: float = 0.4
    max_merge_count: int = 3
    max_merged_width_fraction: float = 0.55
    max_merged_height_fraction: float = 0.45
    cut_central_min: float = 0.30
    cut_central_max: float = 0.70
    full_width_fraction: float = 0.85
    broad_height_fraction: float = 0.55
    min_divide_height_fraction: float = 0.10
    spread_aspect_min: float = 1.15
    cross_page_width_fraction: float = 0.85
    spread_page_width_fraction: float = 0.42


MANGA_CONFIG = PlannerConfig(small_area_fraction=0.05, max_merge_count=2)


@dataclass
class _Region:
    panel: Panel
    merged: bool


class _Dir:
    NONE = "none"
    HORIZONTAL = "horizontal"
    VERTICAL = "vertical"


class PanelPlanner:
    @classmethod
    def plan(
        cls,
        ordered: Sequence[Panel],
        bubbles: Sequence[Panel],
        page_w: int,
        page_h: int,
        right_to_left: bool,
        config: PlannerConfig,
    ) -> list[Panel]:
        if not ordered:
            return []
        page_aspect = page_w / float(page_h)

        merged = cls._merge_small(ordered, config)
        result: list[Panel] = []
        for region in merged:
            panel = region.panel
            if not region.merged and cls._should_divide(panel, page_aspect, config):
                result.extend(
                    cls._divide(panel, bubbles, page_aspect, right_to_left, config)
                )
            else:
                result.append(panel)
        return result

    @classmethod
    def _merge_small(
        cls, ordered: Sequence[Panel], config: PlannerConfig
    ) -> list[_Region]:
        regions: list[_Region] = []
        i = 0
        while i < len(ordered):
            current = ordered[i]
            if not cls._is_small(current, config):
                regions.append(_Region(current, False))
                i += 1
                continue

            union = current
            j = i
            count = 1
            direction = _Dir.NONE
            while (
                j + 1 < len(ordered)
                and count < config.max_merge_count
                and cls._is_small(ordered[j + 1], config)
            ):
                next_panel = ordered[j + 1]
                step_direction = cls._adjacency_dir(ordered[j], next_panel, config)
                if step_direction == _Dir.NONE:
                    break
                if direction == _Dir.NONE:
                    direction = step_direction
                elif step_direction != direction:
                    break

                candidate = cls._union(union, next_panel)
                if (
                    candidate.width > config.max_merged_width_fraction
                    or candidate.height > config.max_merged_height_fraction
                ):
                    break

                union = candidate
                j += 1
                count += 1

            regions.append(_Region(union, count > 1))
            i = j + 1
        return regions

    @classmethod
    def _should_divide(
        cls, panel: Panel, page_aspect: float, config: PlannerConfig
    ) -> bool:
        spread = cls._is_spread(page_aspect, config)
        if spread and cls._is_cross_page(panel, config):
            return True
        if (
            cls._is_full_width(panel, config, spread)
            and panel.height >= config.min_divide_height_fraction
        ):
            return True
        return cls._is_big(panel, config) and not cls._is_square(
            panel, page_aspect, config
        )

    @classmethod
    def _divide(
        cls,
        panel: Panel,
        bubbles: Sequence[Panel],
        page_aspect: float,
        right_to_left: bool,
        config: PlannerConfig,
    ) -> list[Panel]:
        spread = cls._is_spread(page_aspect, config)
        if spread and cls._is_cross_page(panel, config):
            rows = 2 if panel.height >= config.broad_height_fraction else 1
            return cls._grid_split(panel, cols=4, rows=rows, rtl=right_to_left)

        if cls._is_full_width(panel, config, spread):
            return cls._split_by_breadth(panel, bubbles, right_to_left, config)

        return cls._classic_divide(
            panel, bubbles, page_aspect, right_to_left, config
        )

    @staticmethod
    def _grid_split(panel: Panel, cols: int, rows: int, rtl: bool) -> list[Panel]:
        column_width = panel.width / cols
        row_height = panel.height / rows
        pieces: list[Panel] = []
        for r in range(rows):
            top = panel.top if r == 0 else panel.top + r * row_height
            bottom = (
                panel.bottom if r == rows - 1 else panel.top + (r + 1) * row_height
            )
            column_order = range(cols - 1, -1, -1) if rtl else range(cols)
            for c in column_order:
                left = panel.left if c == 0 else panel.left + c * column_width
                right = (
                    panel.right
                    if c == cols - 1
                    else panel.left + (c + 1) * column_width
                )
                pieces.append(Panel(left, top, right, bottom))
        return pieces

    @classmethod
    def _split_by_breadth(
        cls,
        panel: Panel,
        bubbles: Sequence[Panel],
        rtl: bool,
        config: PlannerConfig,
    ) -> list[Panel]:
        inside = cls._bubbles_inside(panel, bubbles)
        if panel.height >= config.broad_height_fraction:
            return cls._quarter(panel, inside, rtl, config)
        return cls._halve_left_right(panel, inside, rtl, config)

    @classmethod
    def _halve_left_right(
        cls,
        panel: Panel,
        inside: Sequence[Panel],
        rtl: bool,
        config: PlannerConfig,
    ) -> list[Panel]:
        cut = cls._cut_position(
            [p.left for p in inside],
            [p.right for p in inside],
            panel.left,
            panel.right,
            config,
        )
        left = Panel(panel.left, panel.top, cut, panel.bottom)
        right = Panel(cut, panel.top, panel.right, panel.bottom)
        return [right, left] if rtl else [left, right]

    @classmethod
    def _quarter(
        cls,
        panel: Panel,
        inside: Sequence[Panel],
        rtl: bool,
        config: PlannerConfig,
    ) -> list[Panel]:
        vertical_cut = cls._cut_position(
            [p.left for p in inside],
            [p.right for p in inside],
            panel.left,
            panel.right,
            config,
        )
        horizontal_cut = cls._cut_position(
            [p.top for p in inside],
            [p.bottom for p in inside],
            panel.top,
            panel.bottom,
            config,
        )
        tl = Panel(panel.left, panel.top, vertical_cut, horizontal_cut)
        tr = Panel(vertical_cut, panel.top, panel.right, horizontal_cut)
        bl = Panel(panel.left, horizontal_cut, vertical_cut, panel.bottom)
        br = Panel(vertical_cut, horizontal_cut, panel.right, panel.bottom)
        return [tr, tl, br, bl] if rtl else [tl, tr, bl, br]

    @classmethod
    def _classic_divide(
        cls,
        panel: Panel,
        bubbles: Sequence[Panel],
        page_aspect: float,
        rtl: bool,
        config: PlannerConfig,
    ) -> list[Panel]:
        inside = cls._bubbles_inside(panel, bubbles)
        if cls._real_aspect(panel, page_aspect) >= config.square_aspect_high:
            return cls._halve_left_right(panel, inside, rtl, config)

        cut = cls._cut_position(
            [p.top for p in inside],
            [p.bottom for p in inside],
            panel.top,
            panel.bottom,
            config,
        )
        return [
            Panel(panel.left, panel.top, panel.right, cut),
            Panel(panel.left, cut, panel.right, panel.bottom),
        ]

    @staticmethod
    def _bubbles_inside(panel: Panel, bubbles: Sequence[Panel]) -> list[Panel]:
        return [
            bubble
            for bubble in bubbles
            if panel.left <= bubble.center_x <= panel.right
            and panel.top <= bubble.center_y <= panel.bottom
        ]

    @classmethod
    def _cut_position(
        cls,
        low_edges: Sequence[float],
        high_edges: Sequence[float],
        start: float,
        end: float,
        config: PlannerConfig,
    ) -> float:
        center = (start + end) / 2.0
        lo = start + (end - start) * config.cut_central_min
        hi = start + (end - start) * config.cut_central_max

        if len(low_edges) >= 2:
            spans = sorted(zip(low_edges, high_edges), key=lambda pair: pair[0])
            best_gap = 0.0
            best_mid = center
            cursor = spans[0][1]
            for next_low, next_high in spans[1:]:
                gap = next_low - cursor
                if gap > best_gap:
                    best_gap = gap
                    best_mid = (cursor + next_low) / 2.0
                cursor = max(cursor, next_high)
            if best_gap > 0.0 and lo <= best_mid <= hi:
                return best_mid

        return min(hi, max(lo, center))

    @staticmethod
    def _is_small(panel: Panel, config: PlannerConfig) -> bool:
        return panel.area < config.small_area_fraction

    @staticmethod
    def _is_big(panel: Panel, config: PlannerConfig) -> bool:
        return panel.area > config.big_area_fraction

    @staticmethod
    def _is_full_width(panel: Panel, config: PlannerConfig, spread: bool) -> bool:
        threshold = (
            config.spread_page_width_fraction
            if spread
            else config.full_width_fraction
        )
        return panel.width >= threshold

    @staticmethod
    def _is_spread(page_aspect: float, config: PlannerConfig) -> bool:
        return page_aspect >= config.spread_aspect_min

    @staticmethod
    def _is_cross_page(panel: Panel, config: PlannerConfig) -> bool:
        return panel.width >= config.cross_page_width_fraction

    @staticmethod
    def _real_aspect(panel: Panel, page_aspect: float) -> float:
        return 1.0 if panel.height <= 0.0 else (panel.width / panel.height) * page_aspect

    @classmethod
    def _is_square(
        cls, panel: Panel, page_aspect: float, config: PlannerConfig
    ) -> bool:
        aspect = cls._real_aspect(panel, page_aspect)
        return config.square_aspect_low <= aspect <= config.square_aspect_high

    @staticmethod
    def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
        return max(0.0, min(a1, b1) - max(a0, b0))

    @classmethod
    def _adjacency_dir(
        cls, a: Panel, b: Panel, config: PlannerConfig
    ) -> str:
        v_overlap = cls._overlap(a.top, a.bottom, b.top, b.bottom) / max(
            min(a.height, b.height), 1e-4
        )
        h_overlap = cls._overlap(a.left, a.right, b.left, b.right) / max(
            min(a.width, b.width), 1e-4
        )
        h_gap = max(0.0, max(a.left, b.left) - min(a.right, b.right))
        v_gap = max(0.0, max(a.top, b.top) - min(a.bottom, b.bottom))
        side_by_side = (
            v_overlap >= config.adjacency_overlap and h_gap <= config.adjacency_gap
        )
        stacked = (
            h_overlap >= config.adjacency_overlap and v_gap <= config.adjacency_gap
        )
        if side_by_side and stacked:
            return _Dir.HORIZONTAL if h_gap <= v_gap else _Dir.VERTICAL
        if side_by_side:
            return _Dir.HORIZONTAL
        if stacked:
            return _Dir.VERTICAL
        return _Dir.NONE

    @staticmethod
    def _union(a: Panel, b: Panel) -> Panel:
        return Panel(
            min(a.left, b.left),
            min(a.top, b.top),
            max(a.right, b.right),
            max(a.bottom, b.bottom),
        )


# ---------------------------------------------------------------------------
# PanelPipeline (port; deliberately without the reader's final padding)
# ---------------------------------------------------------------------------


class PanelPipeline:
    @staticmethod
    def regions(
        panels: Sequence[Panel],
        bubbles: Sequence[Panel],
        page_w: int,
        page_h: int,
        right_to_left: bool,
    ) -> list[Panel]:
        config = MANGA_CONFIG if right_to_left else PlannerConfig()

        filled = PanelGapFiller.fill(panels)
        ordered = PanelOrdering.order(filled, right_to_left)
        planned = PanelPlanner.plan(
            ordered, bubbles, page_w, page_h, right_to_left, config
        )
        if len(planned) >= 2:
            return planned

        return PanelPlanner.plan(
            [FULL_PAGE], bubbles, page_w, page_h, right_to_left, config
        )


# ---------------------------------------------------------------------------
# Archive handling
# ---------------------------------------------------------------------------


def natural_key(value: str) -> list[object]:
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", value)
    ]


def normalize_path(path: str) -> str:
    return "/".join(
        part
        for part in path.replace("\\", "/").split("/")
        if part and part != "."
    )


def is_image_entry(name: str) -> bool:
    clean = normalize_path(name).rsplit("/", 1)[-1]
    if clean.startswith(".") or clean.startswith("__MACOSX"):
        return False
    if "." not in clean:
        return False
    return clean.rsplit(".", 1)[-1].lower() in IMAGE_EXTENSIONS


def is_metadata_entry(name: str) -> bool:
    normalized = normalize_path(name)
    return normalized.lower().startswith(METADATA_DIR) and normalized.lower().endswith(
        ".json"
    )


def cbxy_entry_name(page_name: str) -> str:
    normalized = normalize_path(page_name)
    slash = normalized.rfind("/")
    dot = normalized.rfind(".")
    stem = normalized[:dot] if dot > slash else normalized
    return METADATA_DIR + stem + ".json"


PDF_RENDER_SCALE = 2.0  # 144 DPI (PDF points are 1/72 inch)


class _PdfPageInfo:
    """Minimal archive-info object for a page rendered from a PDF."""

    __slots__ = ("filename", "index")

    def __init__(self, filename: str, index: int):
        self.filename = filename
        self.index = index

    def is_dir(self) -> bool:
        return False


class ComicArchive:
    """Read-only facade over a ZIP, RAR or PDF file."""

    def __init__(self, path: Path):
        self.path = path
        self._zip: zipfile.ZipFile | None = None
        self._rar = None
        self._pdf = None
        self._pdf_names: list[str] = []
        with path.open("rb") as stream:
            head = stream.read(8)
        if head.startswith(b"PK"):
            self._zip = zipfile.ZipFile(path, "r")
        elif head.startswith(b"Rar!"):
            self._open_rar()
        elif head.startswith(b"%PDF") or path.suffix.lower() == ".pdf":
            self._open_pdf()
        else:
            # Fall back to extension; otherwise reject.
            suffix = path.suffix.lower()
            if suffix in {".cbz", ".zip"}:
                self._zip = zipfile.ZipFile(path, "r")
            elif suffix in {".cbr", ".rar"}:
                self._open_rar()
            else:
                raise ValueError(f"Unsupported comic format: {path}")

    def _open_rar(self) -> None:
        try:
            import rarfile
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "CBR support needs the 'rarfile' package and an unrar/7z backend"
            ) from exc
        self._rar = rarfile.RarFile(self.path)

    def _open_pdf(self) -> None:
        try:
            import pypdfium2 as pdfium
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "PDF support needs the 'pypdfium2' package (pip install pypdfium2)"
            ) from exc
        try:
            pdf = pdfium.PdfDocument(str(self.path))
            page_count = len(pdf)
        except Exception as exc:
            raise ValueError(f"Could not open PDF {self.path}: {exc}") from exc
        if page_count <= 0:
            pdf.close()
            raise ValueError(f"PDF has no pages: {self.path}")
        self._pdf = pdf
        digits = max(3, len(str(page_count)))
        self._pdf_names = [
            f"page-{index + 1:0{digits}d}.png" for index in range(page_count)
        ]

    def __enter__(self) -> "ComicArchive":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def close(self) -> None:
        if self._zip is not None:
            self._zip.close()
            self._zip = None
        if self._rar is not None:
            self._rar.close()
            self._rar = None
        if self._pdf is not None:
            self._pdf.close()
            self._pdf = None

    @property
    def is_zip(self) -> bool:
        return self._zip is not None

    @property
    def is_pdf(self) -> bool:
        return self._pdf is not None

    def infos(self) -> list[object]:
        if self._pdf is not None:
            return [
                _PdfPageInfo(name, index)
                for index, name in enumerate(self._pdf_names)
            ]
        if self._zip is not None:
            return self._zip.infolist()
        assert self._rar is not None
        return self._rar.infolist()

    def read(self, info: object) -> bytes:
        if self._pdf is not None:
            assert isinstance(info, _PdfPageInfo)
            try:
                page = self._pdf[info.index]
                bitmap = page.render(scale=PDF_RENDER_SCALE)
                image = bitmap.to_pil()
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
                return buffer.getvalue()
            except Exception as exc:
                raise RuntimeError(
                    f"Could not render page {info.index + 1} of "
                    f"{self.path.name}: {exc}"
                ) from exc
        if self._zip is not None:
            return self._zip.read(info)
        assert self._rar is not None
        return self._rar.read(info)

    @staticmethod
    def info_name(info: object) -> str:
        return getattr(info, "filename", getattr(info, "name", ""))

    @staticmethod
    def info_is_dir(info: object) -> bool:
        if hasattr(info, "is_dir"):
            return bool(info.is_dir())
        return str(getattr(info, "filename", "")).endswith("/")

    def page_names(self) -> list[str]:
        names = [
            self.info_name(info)
            for info in self.infos()
            if not self.info_is_dir(info) and is_image_entry(self.info_name(info))
        ]
        return sorted(names, key=natural_key)


def _downsample_for_inference(image: Image.Image, max_dimension: int) -> Image.Image:
    """Mirror PageLoader's power-of-two long-edge limit (default 2560)."""
    if max_dimension <= 0:
        return image
    width, height = image.size
    long_edge = max(width, height)
    if long_edge <= max_dimension or long_edge <= 0:
        return image
    sample = 1
    while long_edge // (sample * 2) >= max_dimension:
        sample *= 2
    if sample <= 1:
        return image
    return image.resize(
        (max(1, width // sample), max(1, height // sample)),
        Image.Resampling.NEAREST,
    )


def _page_document(
    page_name: str,
    width: int,
    height: int,
    panels: Sequence[Panel],
    reading_direction: str | None = None,
) -> str:
    def rounded(value: float) -> float:
        return round(float(value), 6)

    panel_docs = []
    for panel in panels:
        w = panel.width
        h = panel.height
        if w <= 0.0 or h <= 0.0:
            continue
        panel_docs.append(
            {
                "x": rounded(panel.left),
                "y": rounded(panel.top),
                "w": rounded(w),
                "h": rounded(h),
            }
        )

    document: dict[str, Any] = {
        "page": normalize_path(page_name),
        "width": int(width),
        "height": int(height),
        "panels": panel_docs,
    }
    if reading_direction in {"ltr", "rtl", "ttb"}:
        document["readingDirection"] = reading_direction

    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def process_comic(
    path: Path,
    output: Path,
    detector: MangaPanelDetector,
    right_to_left: bool,
    max_dimension: int,
    overwrite: bool,
    quiet: bool,
) -> int:
    if output.exists() and output != path and not overwrite:
        raise FileExistsError(
            f"Output already exists: {output} (pass --overwrite to replace it)"
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_name = tempfile.mkstemp(
        prefix=".cbx2-tool-", suffix=".tmp", dir=str(output.parent)
    )
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)
    processed = 0

    try:
        with ComicArchive(path) as archive:
            pages = archive.page_names()
            if not pages:
                raise ValueError(f"No image pages found in {path}")

            infos = archive.infos()
            info_by_name = {
                archive.info_name(info): info
                for info in infos
                if not archive.info_is_dir(info)
            }

            if not quiet:
                print(f"Processing {path.name}: {len(pages)} page(s)")

            metadata: dict[str, str] = {}
            for index, page_name in enumerate(pages, start=1):
                try:
                    info = info_by_name[page_name]
                    payload = archive.read(info)
                    image = Image.open(io.BytesIO(payload))
                    image.load()
                    image = image.convert("RGB")
                    original_size = image.size
                    detection_image = _downsample_for_inference(image, max_dimension)

                    result = detector.detect(detection_image)
                    regions = PanelPipeline.regions(
                        result.panels,
                        result.bubbles,
                        detection_image.width,
                        detection_image.height,
                        right_to_left,
                    )
                    metadata[cbxy_entry_name(page_name)] = _page_document(
                        page_name,
                        original_size[0],
                        original_size[1],
                        regions,
                        "rtl" if right_to_left else "ltr",
                    )
                    processed += 1
                    if not quiet:
                        print(
                            f"  [{index}/{len(pages)}] {page_name}: "
                            f"{len(regions)} panel(s)"
                        )
                except Exception as exc:  # keep going; one bad page shouldn't abort
                    print(
                        f"  ! skipping {page_name}: {exc}",
                        file=sys.stderr,
                    )

            if processed == 0:
                raise ValueError(f"Could not process any page in {path}")

            replaced_metadata = {name.lower() for name in metadata}
            with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_STORED) as out:
                for info in infos:
                    name = archive.info_name(info)
                    if archive.info_is_dir(info):
                        continue
                    if (
                        is_metadata_entry(name)
                        and normalize_path(name).lower() in replaced_metadata
                    ):
                        # Replacing this page's metadata; skip the stale entry.
                        continue
                    out.writestr(name, archive.read(info))

                for name, text in sorted(metadata.items()):
                    out.writestr(
                        zipfile.ZipInfo(name),
                        text.encode("utf-8"),
                        compress_type=zipfile.ZIP_DEFLATED,
                    )
    except BaseException:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
        raise

    # The source archive is closed above; atomically swap in the finished file.
    try:
        # mkstemp creates 0600; keep the original mode for in-place edits and use a normal
        # read/write mode for new output files.
        try:
            mode = (path.stat().st_mode & 0o777) if output == path else 0o644
            os.chmod(tmp_path, mode)
        except OSError:
            pass
        os.replace(tmp_path, output)
    except BaseException:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
        raise
    return processed


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def default_model_path() -> Path | None:
    env = os.environ.get("CBX2_MODEL")
    here = Path(__file__).resolve().parent
    candidates = [
        Path(env) if env else None,
        here / "models" / "manga_panel_detector_int8.tflite",
        here / "manga_panel_detector_int8.tflite",
        here.parent / "chika" / "app" / "src" / "main" / "assets" / "manga_panel_detector_int8.tflite",
        Path.cwd() / "manga_panel_detector_int8.tflite",
        Path.cwd() / "app" / "src" / "main" / "assets" / "manga_panel_detector_int8.tflite",
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate
    return None


def expand_inputs(paths: Iterable[str]) -> Iterator[Path]:
    allowed = {".cbz", ".cbr", ".zip", ".rar", ".pdf"}
    for raw in paths:
        path = Path(raw).expanduser()
        if path.is_dir():
            for child in sorted(path.iterdir(), key=lambda p: natural_key(p.name)):
                if child.is_file() and child.suffix.lower() in allowed:
                    yield child
        elif path.is_file():
            yield path
        else:
            raise FileNotFoundError(f"Not found: {raw}")


def output_path_for(path: Path, args: argparse.Namespace) -> Path:
    if args.output is not None:
        return args.output

    is_zip = path.suffix.lower() in {".cbz", ".zip"}
    if args.in_place:
        if is_zip:
            return path
        return path.with_suffix(".cbz")

    # A CBR/PDF cannot be updated in place, so the natural output is a CBZ with the same name.
    if not is_zip:
        return path.with_suffix(".cbz")
    return path.with_name(path.stem + ".cbxy.cbz")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate embedded CBXY v0.2.0 panel metadata for comic archives.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python cbx2_tool.py comic.cbz\n"
            "  python cbx2_tool.py comic.cbz --in-place\n"
            "  python cbx2_tool.py comic.cbr --rtl\n"
            "  python cbx2_tool.py comic.pdf\n"
            "  python cbx2_tool.py comics/ --in-place --overwrite\n"
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument("inputs", nargs="+", help="CBZ/CBR/PDF files or directories")
    parser.add_argument(
        "--model",
        type=Path,
        default=None,
        help="Path to manga_panel_detector_int8.tflite (default: find Chika's asset)",
    )
    parser.add_argument(
        "--rtl",
        action="store_true",
        help="Use Chika's manga/RTL ordering and merge profile",
    )
    parser.add_argument(
        "--in-place",
        action="store_true",
        help="Replace a CBZ in place. CBR/PDF are converted to a sibling .cbz.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output path (only valid with a single input)",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Allow replacing an existing output file",
    )
    parser.add_argument(
        "--max-dimension",
        type=int,
        default=2560,
        help="Long-edge limit before inference (default: 2560; 0 disables)",
    )
    parser.add_argument(
        "--threads",
        type=int,
        default=4,
        help="TFLite interpreter threads (default: 4)",
    )
    parser.add_argument("--quiet", action="store_true", help="Suppress progress output")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)

    model_path = (args.model or default_model_path())
    if model_path is None or not Path(model_path).is_file():
        print(
            "Could not find manga_panel_detector_int8.tflite.\n"
            "Pass --model /path/to/manga_panel_detector_int8.tflite or set CBX2_MODEL.",
            file=sys.stderr,
        )
        return 2

    inputs = list(expand_inputs(args.inputs))
    if not inputs:
        print("No CBZ/CBR/PDF files found.", file=sys.stderr)
        return 2
    if args.output is not None and len(inputs) != 1:
        print("--output can only be used with a single input file.", file=sys.stderr)
        return 2

    try:
        detector = MangaPanelDetector(Path(model_path), num_threads=args.threads)
    except Exception as exc:
        print(f"Could not load model {model_path}: {exc}", file=sys.stderr)
        return 2

    if not args.quiet:
        print(
            f"[detección] CPU (XNNPACK, {max(1, args.threads)} hilos)",
            flush=True,
        )

    failures = 0
    for path in inputs:
        output = output_path_for(path, args)
        if args.in_place and path.suffix.lower() not in {".cbz", ".zip"}:
            print(
                f"Note: cannot update a {path.suffix.lstrip('.').upper() or 'comic'} "
                f"in place; writing {output.name} instead.",
                file=sys.stderr,
            )
        try:
            count = process_comic(
                path=path,
                output=output,
                detector=detector,
                right_to_left=args.rtl,
                max_dimension=args.max_dimension,
                overwrite=args.overwrite,
                quiet=args.quiet,
            )
            if not args.quiet:
                print(f"  -> {output} ({count} page(s) with metadata)")
        except Exception as exc:
            failures += 1
            print(f"Failed {path}: {exc}", file=sys.stderr)

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
