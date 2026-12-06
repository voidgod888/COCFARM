"""Optional ONNXRuntime-backed models for deploy-zone segmentation, YOLO building
detection, and CTC digit OCR fallback.

All dependencies are lazy: ``onnxruntime`` is imported only when a model session
is actually instantiated. Pure NumPy/OpenCV pre/post-processing helpers run and
can be tested independently without ``onnxruntime`` installed.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from farmbot import deployzone
from farmbot.config import ZoneConfig
from farmbot.geometry import Point, Rect
from farmbot.redline import RedLine

log = logging.getLogger(__name__)

_MODEL_LOCK = threading.RLock()
_DEPLOY_CACHE: dict[tuple, DeployZoneModel] = {}
_DETECTOR_CACHE: dict[tuple, YoloBuildingDetector] = {}
_OCR_CACHE: dict[tuple, OnnxDigitOCR] = {}

DEFAULT_DIGIT_CHARSET = ("", "0", "1", "2", "3", "4", "5", "6", "7", "8", "9")


def available() -> bool:
    """True when ``onnxruntime`` can be imported."""
    try:
        import onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def select_providers(backend: str = "auto") -> list[str]:
    """Ordered ONNXRuntime execution providers for ``backend`` (auto/cpu/gpu)."""
    try:
        import onnxruntime as ort
        installed = list(ort.get_available_providers())
    except ImportError:
        return ["CPUExecutionProvider"]

    gpu_candidates = [p for p in ("DmlExecutionProvider", "CUDAExecutionProvider") if p in installed]
    if backend == "cpu":
        return ["CPUExecutionProvider"]
    if backend == "gpu":
        return gpu_candidates + ["CPUExecutionProvider"] if gpu_candidates else ["CPUExecutionProvider"]
    # Auto: prefer GPU EP if available, falling back cleanly to CPU.
    return gpu_candidates + ["CPUExecutionProvider"]


@dataclass(frozen=True)
class Detection:
    label: str
    x: int
    y: int
    w: int
    h: int
    score: float


def letterbox(
    image: np.ndarray,
    size: int = 640,
    color: tuple[int, int, int] = (114, 114, 114),
) -> tuple[np.ndarray, float, tuple[float, float]]:
    """Resize ``image`` to fit inside a ``size x size`` square with aspect-ratio padding."""
    h, w = image.shape[:2]
    scale = min(size / max(h, 1), size / max(w, 1))
    nw, nh = round(w * scale), round(h * scale)
    resized = cv2.resize(image, (nw, nh), interpolation=cv2.INTER_LINEAR) if (nw, nh) != (w, h) else image
    dw, dh = (size - nw) / 2.0, (size - nh) / 2.0
    left, right = round(dw - 0.1), round(dw + 0.1)
    top, bottom = round(dh - 0.1), round(dh + 0.1)
    canvas = cv2.copyMakeBorder(resized, top, bottom, left, right, cv2.BORDER_CONSTANT, value=color)
    return canvas, scale, (float(left), float(top))


def decode_yolo_detections(
    output: np.ndarray,
    class_names: Sequence[str],
    *,
    conf_threshold: float = 0.35,
    iou_threshold: float = 0.45,
    scale: float = 1.0,
    pad: tuple[float, float] = (0.0, 0.0),
    orig_shape: tuple[int, int] | None = None,
) -> list[Detection]:
    """Decode YOLO output tensors shaped ``(1, 4+C, N)``, ``(4+C, N)``, ``(1, N, 4+C)``
    or ``(N, 4+C)`` into NMS-filtered :class:`Detection` objects."""
    arr = np.asarray(output, dtype=np.float32)
    if arr.ndim == 3 and arr.shape[0] == 1:
        arr = arr[0]
    if arr.ndim != 2 or not class_names:
        return []
    expected = 4 + len(class_names)
    if arr.shape[0] == expected and arr.shape[1] != expected:
        arr = arr.T
    elif arr.shape[1] != expected:
        if arr.shape[0] >= expected and arr.shape[1] > arr.shape[0]:
            arr = arr.T
        elif arr.shape[1] < expected:
            return []

    boxes_xywh = arr[:, :4]
    cls_scores = arr[:, 4:4 + len(class_names)]
    cls_ids = np.argmax(cls_scores, axis=1)
    scores = cls_scores[np.arange(len(cls_ids)), cls_ids]
    keep = np.flatnonzero(scores >= conf_threshold)
    if keep.size == 0:
        return []

    pad_x, pad_y = pad
    inv_scale = 1.0 / scale if scale > 0 else 1.0
    oh, ow = orig_shape if orig_shape is not None else (10_000, 10_000)

    nms_boxes: list[list[float]] = []
    nms_scores: list[float] = []
    kept_cls: list[int] = []
    for idx in keep:
        cx, cy, bw, bh = (float(v) for v in boxes_xywh[idx])
        cx = (cx - pad_x) * inv_scale
        cy = (cy - pad_y) * inv_scale
        bw = bw * inv_scale
        bh = bh * inv_scale
        if orig_shape is not None:
            cx = max(0.0, min(float(ow - 1), cx))
            cy = max(0.0, min(float(oh - 1), cy))
            bw = max(1.0, min(float(ow), bw))
            bh = max(1.0, min(float(oh), bh))
        nms_boxes.append([cx - bw / 2.0, cy - bh / 2.0, bw, bh])
        nms_scores.append(float(scores[idx]))
        kept_cls.append(int(cls_ids[idx]))

    picked = cv2.dnn.NMSBoxes(nms_boxes, nms_scores, conf_threshold, iou_threshold)
    if len(picked) == 0:
        return []
    indices = np.asarray(picked).reshape(-1).tolist()
    out: list[Detection] = []
    for i in indices:
        x0, y0, bw, bh = nms_boxes[i]
        out.append(Detection(
            label=str(class_names[kept_cls[i]]),
            x=round(x0 + bw / 2.0),
            y=round(y0 + bh / 2.0),
            w=max(1, round(bw)),
            h=max(1, round(bh)),
            score=nms_scores[i],
        ))
    out.sort(key=lambda d: -d.score)
    return out


def mask_to_redline(
    mask: np.ndarray,
    screen: np.ndarray,
    cfg: ZoneConfig,
    *,
    threshold: float = 0.5,
) -> RedLine | None:
    """Convert a model's no-deploy probability/binary mask into a :class:`RedLine`."""
    arr = np.asarray(mask)
    while arr.ndim > 2:
        arr = arr[0]
    if arr.size == 0:
        return None
    h, w = screen.shape[:2]
    binary = (arr >= threshold).astype(np.uint8) * 255
    if (binary.shape[1], binary.shape[0]) != (w, h):
        binary = cv2.resize(binary, (w, h), interpolation=cv2.INTER_NEAREST)
    k = max(3, round(5 * w / 860) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    cleaned = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)
    cleaned = cv2.morphologyEx(cleaned, cv2.MORPH_OPEN, kernel)
    pts = cv2.findNonZero(cleaned)
    if pts is None:
        return None
    hull = cv2.convexHull(pts)
    if cv2.contourArea(hull) <= 0:
        return None
    return deployzone._ring(screen, hull, cfg.offset_px, cfg, None, 0.0)


def _normalize_ocr_crop(img: np.ndarray, width: int, height: int) -> np.ndarray:
    ch, cw = img.shape[:2]
    scale = height / max(ch, 1)
    rw = min(width, max(1, round(cw * scale)))
    resized = cv2.resize(img, (rw, height), interpolation=cv2.INTER_CUBIC if rw > cw else cv2.INTER_AREA)
    if resized.ndim == 2:
        resized = cv2.cvtColor(resized, cv2.COLOR_GRAY2BGR)
    rgb = resized[:, :, ::-1].astype(np.float32)
    norm = (rgb / 255.0 - 0.5) / 0.5
    canvas = np.zeros((height, width, 3), dtype=np.float32)
    canvas[:, :rw, :] = norm
    return canvas.transpose(2, 0, 1)[None, ...]  # (1, 3, H, W)


def prep_ocr_crops(crop: np.ndarray, width: int = 320, height: int = 48) -> list[np.ndarray]:
    """Build 4 normalized ``(1, 3, height, width)`` NCHW variants for robust voting."""
    if crop is None or crop.size == 0:
        return []
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV) if crop.ndim == 3 else None

    # 1. Raw BGR
    variants: list[np.ndarray] = [_normalize_ocr_crop(crop, width, height)]
    # 2. Bright-white text isolate
    if hsv is not None:
        white_mask = ((hsv[..., 1] <= 80) & (hsv[..., 2] >= 170)).astype(np.uint8) * 255
    else:
        white_mask = (gray >= 170).astype(np.uint8) * 255
    variants.append(_normalize_ocr_crop(white_mask, width, height))
    # 3. Otsu thresholded grayscale
    _thr, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    variants.append(_normalize_ocr_crop(otsu, width, height))
    # 4. Vertically trimmed crop focusing on the active text band
    h = crop.shape[0]
    trim = crop[max(0, h // 8):max(h // 8 + 1, h - h // 8)]
    variants.append(_normalize_ocr_crop(trim, width, height))
    return variants


def ctc_decode_digits(logits: np.ndarray, charset: Sequence[str] = DEFAULT_DIGIT_CHARSET) -> tuple[int | None, float]:
    """Greedy CTC decoder retaining only digit characters and mean step confidence."""
    arr = np.asarray(logits, dtype=np.float64)
    if arr.ndim == 3 and arr.shape[0] == 1:
        arr = arr[0]
    if arr.ndim != 2 or arr.shape[0] == 0 or arr.shape[1] == 0:
        return None, 0.0
    shifted = arr - arr.max(axis=1, keepdims=True)
    probs = np.exp(shifted)
    probs /= probs.sum(axis=1, keepdims=True)
    idxs = np.argmax(probs, axis=1)

    digits: list[str] = []
    confs: list[float] = []
    prev = -1
    for t, idx_raw in enumerate(idxs):
        idx = int(idx_raw)
        if idx != 0 and idx != prev and idx < len(charset):
            ch = charset[idx]
            if ch.isdigit():
                digits.append(ch)
                confs.append(float(probs[t, idx]))
        prev = idx
    if not digits:
        return None, 0.0
    return int("".join(digits)), float(sum(confs) / len(confs))


def vote_numbers(readings: Sequence[tuple[int | None, float]], min_confidence: float = 0.75) -> int | None:
    """Multi-variant OCR voting requiring at least two agreeing confident readings."""
    counts: dict[int, list[float]] = {}
    for val, conf in readings:
        if val is None or conf < min_confidence:
            continue
        counts.setdefault(val, []).append(conf)
    if not counts:
        return None
    best_val, best_confs = max(counts.items(), key=lambda kv: (len(kv[1]), sum(kv[1]) / len(kv[1])))
    if len(best_confs) >= 2:
        return best_val
    return None


def _open_session(model_path: str, backend: str):
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return ort.InferenceSession(model_path, sess_options=opts, providers=select_providers(backend))


class _OnnxModelBase:
    def __init__(self, model_path: str, backend: str = "auto", runner: Callable[[np.ndarray], np.ndarray] | None = None):
        self.model_path = model_path
        self.backend = backend
        self._runner = runner
        self._session: Any = None
        self._input_name: str = ""
        self._lock = threading.Lock()

    def _ensure_session(self):
        with self._lock:
            if self._session is None:
                self._session = _open_session(self.model_path, self.backend)
                self._input_name = self._session.get_inputs()[0].name
            return self._session

    def _run(self, tensor: np.ndarray) -> np.ndarray:
        if self._runner is not None:
            return np.asarray(self._runner(tensor))
        session = self._ensure_session()
        return np.asarray(session.run(None, {self._input_name: tensor})[0])


class DeployZoneModel(_OnnxModelBase):
    """ONNX U-Net / segmentation wrapper returning no-deploy masks and :class:`RedLine`."""

    def __init__(
        self,
        model_path: str,
        *,
        backend: str = "auto",
        threshold: float = 0.5,
        input_size: int = 640,
        runner: Callable[[np.ndarray], np.ndarray] | None = None,
    ):
        super().__init__(model_path, backend, runner)
        self.threshold = threshold
        self.input_size = input_size

    def predict_mask(self, screen: np.ndarray) -> np.ndarray:
        resized = cv2.resize(screen, (self.input_size, self.input_size), interpolation=cv2.INTER_LINEAR)
        rgb = resized[:, :, ::-1].astype(np.float32) / 255.0
        tensor = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None, ...])
        out = self._run(tensor)
        while out.ndim > 2:
            out = out[0]
        if out.min() < 0.0 or out.max() > 1.0:
            out = 1.0 / (1.0 + np.exp(-np.clip(out, -30.0, 30.0)))
        return out

    def detect(self, screen: np.ndarray, cfg: ZoneConfig) -> RedLine | None:
        return mask_to_redline(self.predict_mask(screen), screen, cfg, threshold=self.threshold)


class YoloBuildingDetector(_OnnxModelBase):
    """ONNX YOLO wrapper detecting buildings on scouting/attack screens."""

    def __init__(
        self,
        model_path: str,
        class_names: Sequence[str],
        *,
        backend: str = "auto",
        conf_threshold: float = 0.35,
        iou_threshold: float = 0.45,
        input_size: int = 640,
        runner: Callable[[np.ndarray], np.ndarray] | None = None,
    ):
        super().__init__(model_path, backend, runner)
        self.class_names = tuple(class_names)
        self.conf_threshold = conf_threshold
        self.iou_threshold = iou_threshold
        self.input_size = input_size

    def detect(self, screen: np.ndarray) -> list[Detection]:
        boxed, scale, pad = letterbox(screen, self.input_size)
        rgb = boxed[:, :, ::-1].astype(np.float32) / 255.0
        tensor = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None, ...])
        raw = self._run(tensor)
        return decode_yolo_detections(
            raw,
            self.class_names,
            conf_threshold=self.conf_threshold,
            iou_threshold=self.iou_threshold,
            scale=scale,
            pad=pad,
            orig_shape=screen.shape[:2],
        )

    def find(self, screen: np.ndarray, labels: Sequence[str]) -> list[Point]:
        wanted = {lbl.lower() for lbl in labels}
        return [(d.x, d.y) for d in self.detect(screen) if d.label.lower() in wanted]


class OnnxDigitOCR(_OnnxModelBase):
    """Four-variant CTC ONNX digit reader modeled on Harvester's PP-OCRv3 voting."""

    def __init__(
        self,
        model_path: str,
        *,
        charset: Sequence[str] | None = None,
        backend: str = "auto",
        min_confidence: float = 0.75,
        width: int = 320,
        height: int = 48,
        runner: Callable[[np.ndarray], np.ndarray] | None = None,
    ):
        super().__init__(model_path, backend, runner)
        self._explicit_charset = tuple(charset) if charset is not None else None
        self.min_confidence = min_confidence
        self.width = width
        self.height = height

    def _charset(self) -> Sequence[str]:
        if self._explicit_charset is not None:
            return self._explicit_charset
        if self._runner is None:
            session = self._ensure_session()
            meta = session.get_modelmeta().custom_metadata_map
            chars = meta.get("character", "")
            if chars:
                lines = [line for line in chars.splitlines()]
                self._explicit_charset = tuple(["", *lines])
                return self._explicit_charset
        return DEFAULT_DIGIT_CHARSET

    def read_number(self, screen: np.ndarray, region: Rect) -> int | None:
        if screen is None or screen.size == 0:
            return None
        sh, sw = screen.shape[:2]
        x0, y0 = max(0, region.x), max(0, region.y)
        x1, y1 = min(sw, region.x + region.w), min(sh, region.y + region.h)
        if x1 <= x0 or y1 <= y0:
            return None
        crop = screen[y0:y1, x0:x1]
        variants = prep_ocr_crops(crop, self.width, self.height)
        charset = self._charset()
        readings = [ctc_decode_digits(self._run(t), charset) for t in variants]
        return vote_numbers(readings, min_confidence=self.min_confidence)


def get_deploy_zone_model(model_path: str, backend: str = "auto", threshold: float = 0.5) -> DeployZoneModel:
    key = (model_path, backend, float(threshold))
    with _MODEL_LOCK:
        model = _DEPLOY_CACHE.get(key)
        if model is None:
            model = DeployZoneModel(model_path, backend=backend, threshold=threshold)
            _DEPLOY_CACHE[key] = model
        return model


def get_building_detector(
    model_path: str,
    class_names: Sequence[str],
    backend: str = "auto",
    conf_threshold: float = 0.35,
) -> YoloBuildingDetector:
    key = (model_path, tuple(class_names), backend, float(conf_threshold))
    with _MODEL_LOCK:
        model = _DETECTOR_CACHE.get(key)
        if model is None:
            model = YoloBuildingDetector(
                model_path, class_names, backend=backend, conf_threshold=conf_threshold,
            )
            _DETECTOR_CACHE[key] = model
        return model


def get_ocr_model(model_path: str, backend: str = "auto") -> OnnxDigitOCR:
    key = (model_path, backend)
    with _MODEL_LOCK:
        model = _OCR_CACHE.get(key)
        if model is None:
            model = OnnxDigitOCR(model_path, backend=backend)
            _OCR_CACHE[key] = model
        return model
