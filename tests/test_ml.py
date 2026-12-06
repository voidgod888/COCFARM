"""Unit tests for farmbot.ml (pure NumPy/OpenCV helpers, injected runners, and integrations)."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from farmbot import accounts, buildings, ml
from farmbot.config import Config, RegionsConfig, ZoneConfig
from farmbot.tasks import search
from farmbot.vision import Match


def test_ml_config_is_shared_and_validates(tmp_path):
    assert "ml" in accounts.SHARED_SECTIONS
    cfg = Config()
    assert cfg.ml.backend == "auto"
    cfg.validate()
    cfg.ml.backend = "invalid"
    try:
        cfg.validate()
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


def test_letterbox_and_yolo_decoding_layouts():
    img = np.zeros((360, 640, 3), dtype=np.uint8)
    boxed, scale, pad = ml.letterbox(img, size=640)
    assert boxed.shape == (640, 640, 3) and abs(scale - 1.0) < 1e-6 and pad == (0.0, 140.0)

    # Box around (cx=200, cy=180 + pad_y=140 = 320), w=40, h=40 for class 1 ("air_defense")
    arr_nchw = np.zeros((1, 6, 3), dtype=np.float32)
    arr_nchw[0, :, 0] = [200.0, 320.0, 40.0, 40.0, 0.1, 0.9]
    arr_nchw[0, :, 1] = [202.0, 321.0, 40.0, 40.0, 0.1, 0.7]  # overlapping duplicate suppressed by NMS
    arr_nchw[0, :, 2] = [400.0, 320.0, 30.0, 30.0, 0.85, 0.05]

    dets1 = ml.decode_yolo_detections(arr_nchw, ["clan_castle", "air_defense"], scale=scale, pad=pad,
                                      orig_shape=img.shape[:2])
    dets2 = ml.decode_yolo_detections(np.transpose(arr_nchw, (0, 2, 1)), ["clan_castle", "air_defense"],
                                      scale=scale, pad=pad, orig_shape=img.shape[:2])
    assert len(dets1) == 2 and len(dets2) == 2
    assert dets1[0].label == "air_defense" and abs(dets1[0].x - 200) <= 1 and abs(dets1[0].y - 180) <= 1
    assert dets1[1].label == "clan_castle" and abs(dets1[1].x - 400) <= 1 and abs(dets1[1].y - 180) <= 1


def test_yolo_detector_merges_with_buildings_find():
    class StubLib:
        def has(self, _name: str) -> bool:
            return True

    class StubVision:
        library = StubLib()

        def find_all(self, _screen, name: str, _thresh: float):
            if name == "buildings/air_defense":
                return [Match("ad", 200, 180, 0.9, 40, 40)]
            return []

    raw = np.zeros((1, 5, 2), dtype=np.float32)
    raw[0, :, 0] = [205.0, 320.0, 40.0, 40.0, 0.8]  # duplicate near template match (200, 180) -> deduped
    raw[0, :, 1] = [480.0, 320.0, 40.0, 40.0, 0.85]  # new ML detection at (480, 180)
    detector = ml.YoloBuildingDetector("dummy.onnx", ["air_defense"], input_size=640, runner=lambda _t: raw)

    screen = np.zeros((360, 640, 3), dtype=np.uint8)
    pts = buildings.find(StubVision(), screen, "buildings/air_defense", detector=detector)
    assert (200, 180) in pts and (480, 180) in pts and len(pts) == 2


def test_mask_to_redline_and_deploy_zone_model():
    screen = np.zeros((400, 600, 3), dtype=np.uint8)
    mask = np.zeros((100, 150), dtype=np.float32)
    mask[30:70, 45:105] = 0.95  # solid central no-deploy rectangle
    model = ml.DeployZoneModel("zone.onnx", threshold=0.5, input_size=128, runner=lambda _t: mask[None, None, ...])
    ring = model.detect(screen, ZoneConfig())
    assert ring is not None
    assert abs(ring.center[0] - 300) <= 15 and abs(ring.center[1] - 200) <= 15
    assert any(ring.sides.values())


def test_ocr_ctc_decode_voting_and_search_fallback():
    crop = np.full((34, 150, 3), 255, dtype=np.uint8)
    variants = ml.prep_ocr_crops(crop)
    assert len(variants) == 4 and all(v.shape == (1, 3, 48, 320) and v.dtype == np.float32 for v in variants)

    # Charset: blank=0, digits '0'..'9' at indices 1..10. Encode "125": idx 2, 2, 0, 3, 6
    logits = np.full((6, 11), -5.0, dtype=np.float32)
    for t, idx in enumerate((2, 2, 0, 3, 6, 0)):
        logits[t, idx] = 5.0
    val, conf = ml.ctc_decode_digits(logits)
    assert val == 125 and conf > 0.95

    assert ml.vote_numbers([(125, 0.9), (999, 0.95), (125, 0.85)]) == 125
    assert ml.vote_numbers([(125, 0.9), (126, 0.9), (127, 0.9), (128, 0.9)]) is None

    ocr = ml.OnnxDigitOCR("ocr.onnx", runner=lambda _t: logits[None, ...])
    screen = np.full((300, 400, 3), 200, dtype=np.uint8)
    game = SimpleNamespace(
        screen=screen,
        ocr_fallback=ocr,
        region=lambda r: r,
        read_number=lambda *_a: None,
    )
    assert search._loot_number(game, RegionsConfig(), "loot_gold") == 125

    # Must still reject impossible digits exceeding LOOT_MOST.
    # 8 unique 9s interleaved with blanks => 99,999,999 > 30M
    logits_9 = np.full((17, 11), -5.0, dtype=np.float32)
    for t in range(17):
        logits_9[t, 10 if t % 2 == 0 else 0] = 5.0
    game_huge = SimpleNamespace(
        screen=screen,
        ocr_fallback=ml.OnnxDigitOCR("ocr.onnx", runner=lambda _t: logits_9[None, ...]),
        region=lambda r: r,
        read_number=lambda *_a: None,
    )
    assert search._loot_number(game_huge, RegionsConfig(), "loot_gold") is None
