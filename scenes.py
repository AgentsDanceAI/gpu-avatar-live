"""Optional live compositor. RVM assets are installed separately on the rendering host."""
import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import numpy as np

MODEL_SHA = "847a8b5139498afbf7abde9cc347b41030540f6498db593a0e3d9dde1eccdd96"
SCENES = ("room", "volcano", "wild", "sea", "falls", "city", "rain", "hearth", "coral", "stage", "aurora")
_decoder = ThreadPoolExecutor(1, thread_name_prefix="scene-decode")

# Optional calibration on a 300 × 450 reference grid, stored alongside the private assets.
def desk_profiles(directory):
    config = directory / "desk.json"
    if not config.is_file():
        return {}, {}
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
        return data.get("edges", {}), data.get("interiors", {})
    except (OSError, ValueError, AttributeError):
        logging.warning("Invalid desk calibration, using defaults")
        return {}, {}


def desk_matte(width, height, edge, interior):
    import cv2

    y = round(height * min(450, max(10, edge)) / 450)
    matte = np.zeros((height, width), np.float32)
    if interior:
        points = np.array(interior) * (width / 300, height / 450)
        cv2.fillPoly(matte, [points.round().astype(np.int32)], 1.)
        matte = cv2.GaussianBlur(matte, (0, 0), max(1., width / 100))
    # Feather only above the table. Hands and objects along the lip stay opaque.
    feather = max(2, round(height * .009))
    matte[y:] = 1
    matte[y-feather:y] = np.maximum(matte[y-feather:y], np.linspace(0, 1, feather)[:, None])
    return matte


@lru_cache(maxsize=3)
def load_loop(path):
    """Keep the prepared 12 s, 24 fps loops in host memory, away from live VRAM."""
    import cv2

    cap = cv2.VideoCapture(str(path))
    try:
        if abs(cap.get(cv2.CAP_PROP_FPS) - 24) > .01:
            raise ValueError("expected 24 fps")
        h, w = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)), int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        if (h, w) not in ((864, 576), (576, 384)):
            raise ValueError("unexpected background size")
        frames = np.empty((288, h, w, 3), dtype=np.uint8)
        for dst in frames:
            ok, frame = cap.read()
            if not ok or frame.shape != dst.shape:
                raise ValueError("expected 288 frames of consistent size")
            cv2.cvtColor(frame, cv2.COLOR_BGR2RGB, dst=dst)
        return frames
    finally:
        cap.release()


def cover(rgb, width, height):
    import cv2

    h, w = rgb.shape[:2]
    if w * height > width * h:
        span = max(1, round(h * width / height))
        left = (w - span) // 2
        rgb = rgb[:, left:left + span]
    else:
        span = max(1, round(w * height / width))
        top = (h - span) // 2
        rgb = rgb[top:top + span]
    return cv2.resize(rgb, (width, height))


def clean_plate(rgb, mask):
    """Fill the space behind the reference person so movement cannot reveal a second face."""
    import cv2

    h, w = mask.shape
    size = (max(1, w // 4), max(1, h // 4))
    small = cv2.resize(rgb, size, interpolation=cv2.INTER_AREA)
    cut = cv2.resize(mask, size) > 0.10
    dilated = cv2.dilate(cut.astype(np.uint8), np.ones((7, 7), np.uint8))
    if not cut.any() or dilated.all():
        raise ValueError("reference has no usable foreground or background")
    fill = cv2.inpaint(small, dilated, 3, cv2.INPAINT_NS)
    fill = cv2.resize(fill, (w, h))
    edge = cv2.resize(cv2.GaussianBlur(dilated.astype(np.float32), (9, 9), 1.3), (w, h))
    return np.where((edge > 0.1)[:, :, None], fill, rgb)


class Scenes:
    def __init__(self, directory: Path, portrait: Path, width: int, height: int, desk=False, preset=""):
        import cv2
        import torch

        self.torch = torch
        torch.set_num_threads(1)
        cv2.setNumThreads(1)
        path = directory / "matte.ts"
        if hashlib.sha256(path.read_bytes()).hexdigest() != MODEL_SHA:
            raise ValueError("unexpected RVM model")
        self.model = torch.jit.load(str(path), map_location="cuda").eval()
        self.ratio = min(1., 336 / max(width, height))
        self.rec = [None] * 4
        ref = cv2.resize(cv2.imread(str(portrait)), (width, height))[:, :, ::-1].copy()
        with torch.inference_mode():
            for _ in range(4):
                _, alpha = self.segment(ref)
            plate = clean_plate(ref, alpha[0, 0].float().cpu().numpy())
            self.protected = None
            edges, interiors = desk_profiles(directory)
            role = preset.removesuffix("-desk")
            self.illustrated = role in interiors
            if desk:
                mask = desk_matte(width, height, edges.get(role, 370), interiors.get(role))
                self.protected = torch.from_numpy(mask).to("cuda", dtype=torch.float16)[None, None]
            self.plates = {"room": self.tensor(plate)}
            self.directory = directory
            self.active = self.pending = self.frames = None
            for name in SCENES[1:]:
                path = directory / (name + ".jpg")
                if not path.is_file():
                    continue
                img = cv2.imread(str(path))
                if img is None:
                    continue
                scene = cover(img[:, :, ::-1], width, height)
                self.plates[name] = self.tensor(scene)
            self.render(ref, "room")

    def tensor(self, rgb):
        return self.torch.from_numpy(np.ascontiguousarray(rgb)).to("cuda", dtype=self.torch.float16).permute(2, 0, 1).unsqueeze(0).div_(255)

    def segment(self, rgb):
        src = self.tensor(rgb)
        _, alpha, *self.rec = self.model(src, *self.rec, self.ratio)
        return src, alpha

    def render(self, rgb, name, frame_index=0):
        with self.torch.inference_mode():
            src, alpha = self.segment(rgb)
            if self.illustrated:
                alpha = (alpha * 2.2).clamp_(0, 1)
            if self.protected is not None:
                alpha = self.torch.maximum(alpha, self.protected)
            bg = self.plates[name]
            # Show the poster immediately. Decode only the selected loop off the frame clock.
            if self.active != name:
                if self.pending is not None:
                    self.pending.cancel()
                self.active, self.frames, self.pending = name, None, None
                path = self.directory / (name + ".mp4")
                if name != "room" and path.is_file():
                    self.pending = _decoder.submit(load_loop, path)
            if self.pending is not None and self.pending.done():
                try:
                    self.frames = self.pending.result()
                except Exception:
                    logging.exception("动态背景读取失败，使用静态图 %s", name)
                self.pending = None
            if self.frames is not None:
                frames = self.frames
                h, w = rgb.shape[:2]
                bg = self.tensor(cover(frames[frame_index % len(frames)], w, h))
            result = self.torch.lerp(bg, src, alpha)
            return result[0].permute(1, 2, 0).mul_(255).round_().byte().contiguous().cpu().numpy()
