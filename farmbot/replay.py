"""Lightweight rolling ring buffer of recent frames and input events saved on
unexpected failures (no FFmpeg required; pure OpenCV + stdlib zip).
"""

from __future__ import annotations

import html
import json
import threading
import time
import zipfile
from collections import deque
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

_PLAYER_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>COCFARM Error Replay</title><style>
body{margin:0;padding:16px;font:14px/1.4 system-ui,sans-serif;background:#18181b;color:#f4f4f5}
h1{font-size:18px;margin:0 0 6px}.muted{color:#a1a1aa;margin-bottom:12px}
img{max-width:100%;border-radius:8px;border:1px solid #3f3f46;display:block;background:#000}
.bar{display:flex;gap:8px;align-items:center;margin:10px 0}
input[type=range]{flex:1}button{padding:4px 10px;border-radius:6px;border:1px solid #3f3f46;background:#27272a;color:#fff;cursor:pointer}
</style></head><body>
<h1>COCFARM Replay</h1><div class="muted">__REASON__</div>
<img id="view" alt="replay frame">
<div class="bar"><button id="play" type="button">Play</button>
<input id="scrub" type="range" min="0" max="__MAX__" value="0">
<span id="lbl">1 / __COUNT__</span></div>
<script>
var frames=__FRAMES__,idx=0,timer=null,img=document.getElementById('view'),sc=document.getElementById('scrub'),lbl=document.getElementById('lbl'),btn=document.getElementById('play');
function show(i){idx=Math.max(0,Math.min(frames.length-1,i));img.src=frames[idx];sc.value=String(idx);lbl.textContent=(idx+1)+' / '+frames.length;}
sc.addEventListener('input',function(){show(Number(sc.value));});
btn.addEventListener('click',function(){if(timer){clearInterval(timer);timer=null;btn.textContent='Play';}else{btn.textContent='Pause';timer=setInterval(function(){show((idx+1)%frames.length);},400);}});
show(0);
</script></body></html>"""


def annotate_frame(
    img: np.ndarray,
    orig_size: tuple[int, int],
    events: Sequence[dict],
    rel_ms: int,
) -> np.ndarray:
    """Draw input markers (green taps, cyan slides), amber state labels, and timestamp."""
    out = img.copy()
    fh, fw = out.shape[:2]
    ow, oh = max(1, orig_size[0]), max(1, orig_size[1])
    sx, sy = fw / ow, fh / oh

    recent = [e for e in events if abs(int(e.get("ms", 0)) - rel_ms) <= 1200]
    for ev in recent:
        kind = ev.get("kind", "")
        if "point" in ev and ev["point"] is not None:
            px, py = round(ev["point"][0] * sx), round(ev["point"][1] * sy)
            cv2.circle(out, (px, py), 10, (0, 220, 0), 2)
            cv2.circle(out, (px, py), 3, (0, 255, 0), -1)
        if "points" in ev and ev["points"]:
            pts = [(round(p[0] * sx), round(p[1] * sy)) for p in ev["points"]]
            if kind == "slide" and len(pts) >= 2:
                cv2.polylines(out, [np.array(pts, dtype=np.int32)], False, (255, 220, 0), 2)
            else:
                for px, py in pts:
                    cv2.circle(out, (px, py), 6, (0, 220, 0), 2)

    caption = f"t={rel_ms / 1000.0:.2f}s"
    status_evs = [e for e in events if e.get("ms", 0) <= rel_ms and e.get("detail")]
    if status_evs:
        caption = f"{caption} | {status_evs[-1]['detail']}"
    cv2.rectangle(out, (0, 0), (fw, 24), (24, 24, 27), -1)
    cv2.putText(out, caption[:96], (8, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (0, 200, 255), 1, cv2.LINE_AA)
    return out


class ReplayRecorder:
    """Bounded thread-safe rolling buffer of JPEG frames and input events."""

    def __init__(
        self,
        max_seconds: float = 30.0,
        max_frames: int = 60,
        min_interval: float = 0.4,
        max_width: int = 640,
        jpeg_quality: int = 75,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.max_seconds = max(1.0, float(max_seconds))
        self.max_frames = max(1, int(max_frames))
        self.min_interval = max(0.0, float(min_interval))
        self.max_width = max(64, int(max_width))
        self.jpeg_quality = max(10, min(100, int(jpeg_quality)))
        self.clock = clock
        self._lock = threading.Lock()
        self._frames: deque[tuple[float, int, int, bytes]] = deque()
        self._events: deque[dict] = deque()
        self._last_frame_at: float | None = None

    def _prune(self, now: float) -> None:
        cutoff = now - self.max_seconds
        while self._frames and (self._frames[0][0] < cutoff or len(self._frames) > self.max_frames):
            self._frames.popleft()
        while self._events and (self._events[0]["_t"] < cutoff or len(self._events) > self.max_frames * 8):
            self._events.popleft()

    def record_frame(self, screen: np.ndarray, *, now: float | None = None) -> bool:
        if screen is None or screen.size == 0:
            return False
        t = self.clock() if now is None else float(now)
        with self._lock:
            if self._last_frame_at is not None and (t - self._last_frame_at) < self.min_interval:
                return False
            self._last_frame_at = t

        orig_h, orig_w = screen.shape[:2]
        small = screen
        if orig_w > self.max_width:
            scale = self.max_width / orig_w
            small = cv2.resize(screen, (self.max_width, max(1, round(orig_h * scale))), interpolation=cv2.INTER_AREA)
        ok, encoded = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
        if not ok:
            return False
        with self._lock:
            self._frames.append((t, orig_w, orig_h, bytes(encoded)))
            self._prune(t)
        return True

    def record_event(
        self,
        kind: str,
        *,
        point: tuple[int, int] | None = None,
        points: Sequence[tuple[int, int]] | None = None,
        detail: str = "",
        now: float | None = None,
    ) -> None:
        t = self.clock() if now is None else float(now)
        entry: dict = {"_t": t, "kind": str(kind)}
        if point is not None:
            entry["point"] = [int(point[0]), int(point[1])]
        if points:
            entry["points"] = [[int(p[0]), int(p[1])] for p in points]
        if detail:
            entry["detail"] = str(detail)
        with self._lock:
            self._events.append(entry)
            self._prune(t)

    def save_bundle(
        self,
        folder: str | Path,
        reason: str = "",
        *,
        keep: int = 10,
        now_dt: datetime | None = None,
    ) -> Path | None:
        with self._lock:
            frames = list(self._frames)
            events = [dict(e) for e in self._events]
        if not frames:
            return None

        t0 = frames[0][0]
        rel_events = []
        for ev in events:
            t_ev = ev.pop("_t")
            ev["ms"] = round((t_ev - t0) * 1000)
            rel_events.append(ev)

        stamp = (now_dt or datetime.now()).strftime("%Y%m%d-%H%M%S")
        out_dir = Path(folder)
        out_dir.mkdir(parents=True, exist_ok=True)
        old = sorted(out_dir.glob("replay-" + "[0-9]" * 8 + "-" + "[0-9]" * 6 + ".zip"))
        for stale in old[:max(0, len(old) - keep + 1)]:
            try:
                stale.unlink()
            except OSError:
                pass

        dest = out_dir / f"replay-{stamp}.zip"
        frame_names: list[str] = []
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            lines = "\n".join(json.dumps(e) for e in rel_events)
            zf.writestr("events.jsonl", lines + ("\n" if lines else ""))
            for idx, (ft, ow, oh, raw) in enumerate(frames, 1):
                rel_ms = round((ft - t0) * 1000)
                decoded = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
                if decoded is not None:
                    drawn = annotate_frame(decoded, (ow, oh), rel_events, rel_ms)
                    ok, jpg = cv2.imencode(".jpg", drawn, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
                    data = bytes(jpg) if ok else raw
                else:
                    data = raw
                name = f"frames/{idx:04d}.jpg"
                frame_names.append(name)
                zf.writestr(name, data)
            page = (
                _PLAYER_HTML
                .replace("__REASON__", html.escape(reason or "Unexpected failure"))
                .replace("__MAX__", str(max(0, len(frame_names) - 1)))
                .replace("__COUNT__", str(len(frame_names)))
                .replace("__FRAMES__", json.dumps(frame_names))
            )
            zf.writestr("index.html", page)
        return dest
