"""Cached 2.5D depth-parallax card generator with optional local ML hook and deterministic OpenCV fallback."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import uuid

import cv2
import numpy as np

DEPTH_WIDTH = 256
DEPTH_HEIGHT = 144
DEFAULT_CACHE_DIR = Path(__file__).resolve().parent / ".menu-cache"


def _atomic_write_bytes(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, dest)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


class DepthCardGenerator:
    """Generates and caches 256x144 uint8 disparity maps for 2D still photos."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
        self._ort_session = None
        self._ort_input_name = ""
        self._torch_model = None
        self._torch_device = None
        self._ml_checked = False

    def _init_optional_local_ml(self) -> None:
        """Probe optional local-only ONNX/Torch depth models without ever triggering network downloads."""
        if self._ml_checked:
            return
        self._ml_checked = True

        onnx_path = os.environ.get("T8VR_DEPTH_ONNX", "").strip()
        if onnx_path and Path(onnx_path).is_file():
            try:
                import onnxruntime as ort  # type: ignore

                sess = ort.InferenceSession(onnx_path, providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
                self._ort_input_name = sess.get_inputs()[0].name
                self._ort_session = sess
                return
            except Exception:
                self._ort_session = None

        # Only attempt torch hub if MiDaS_small is already cached locally (never downloads).
        try:
            import torch  # type: ignore

            hub_dir = Path(torch.hub.get_dir())
            cached_repo = next(hub_dir.glob("intel-isl_MiDaS*"), None)
            if cached_repo is not None and cached_repo.is_dir():
                model = torch.hub.load(str(cached_repo), "MiDaS_small", source="local", pretrained=False)
                ckpt = next((hub_dir / "checkpoints").glob("*midas*small*.pt"), None)
                if ckpt is not None and ckpt.is_file():
                    state = torch.load(str(ckpt), map_location="cpu", weights_only=True)
                    model.load_state_dict(state)
                    model.eval()
                    self._torch_device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
                    self._torch_model = model.to(self._torch_device)
        except Exception:
            self._torch_model = None

    def _cache_key(self, path: str | Path | None, small_bgr: np.ndarray | None) -> str:
        h = hashlib.sha256()
        if path:
            p = Path(path)
            try:
                st = p.stat()
                h.update(f"{p.resolve()}|{st.st_mtime_ns}|{st.st_size}".encode("utf-8"))
                return h.hexdigest()
            except OSError:
                h.update(str(p).encode("utf-8"))
        if small_bgr is not None:
            h.update(small_bgr.tobytes())
        return h.hexdigest()

    def _infer_ml_disparity(self, small_bgr: np.ndarray) -> np.ndarray | None:
        self._init_optional_local_ml()
        if self._ort_session is not None:
            try:
                rgb = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
                inp = np.transpose(rgb, (2, 0, 1))[None, :, :, :]
                out = self._ort_session.run(None, {self._ort_input_name: inp})[0]
                disp = np.squeeze(out).astype(np.float32)
                if disp.ndim == 2:
                    return disp
            except Exception:
                pass
        if self._torch_model is not None and self._torch_device is not None:
            try:
                import torch  # type: ignore

                rgb = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
                inp = torch.from_numpy(np.transpose(rgb, (2, 0, 1))[None, ...]).to(self._torch_device)
                with torch.no_grad():
                    out = self._torch_model(inp).squeeze().detach().cpu().numpy().astype(np.float32)
                if out.ndim == 2:
                    return out
            except Exception:
                pass
        return None

    @staticmethod
    def _infer_opencv_disparity(small_bgr: np.ndarray) -> np.ndarray:
        """Deterministic fast multi-cue OpenCV depth estimator (256x144 smooth disparity)."""
        h, w = small_bgr.shape[:2]
        gray = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
        lab = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2LAB).astype(np.float32) / 255.0

        # 1) Vertical perspective prior (upper regions tend to be sky/far, lower ground/foreground near)
        y_coord = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
        x_coord = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
        vert_prior = 0.15 + 0.70 * (y_coord ** 1.15)

        # 2) Local sharpness / detail energy (foreground subjects usually have crisper focus)
        gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
        grad_mag = np.sqrt(gx * gx + gy * gy)
        sharpness = cv2.GaussianBlur(grad_mag, (21, 21), sigmaX=7.0, sigmaY=7.0)
        s_max = float(sharpness.max())
        if s_max > 1e-5:
            sharpness = sharpness / s_max

        # 3) Local chroma/luminance contrast saliency relative to smooth background
        bg_lab = cv2.GaussianBlur(lab, (45, 45), sigmaX=15.0, sigmaY=15.0)
        saliency = np.linalg.norm(lab - bg_lab, axis=2)
        saliency = cv2.GaussianBlur(saliency, (19, 19), sigmaX=6.0, sigmaY=6.0)
        sal_max = float(saliency.max())
        if sal_max > 1e-5:
            saliency = saliency / sal_max

        # 4) Gentle center-foreground bias (radial falloff toward frame corners)
        center_prior = np.exp(-((x_coord * 0.85) ** 2 + ((y_coord - 0.56) * 1.45) ** 2))

        raw_disp = (
            0.40 * vert_prior
            + 0.28 * sharpness
            + 0.20 * saliency
            + 0.12 * center_prior
        ).astype(np.float32)

        # Edge-preserving bilateral + Gaussian smoothing for artifact-free vertex displacement
        smooth = cv2.bilateralFilter(raw_disp, d=9, sigmaColor=0.25, sigmaSpace=12.0)
        smooth = cv2.GaussianBlur(smooth, (15, 15), sigmaX=4.5, sigmaY=4.5)

        lo = float(np.percentile(smooth, 2.0))
        hi = float(np.percentile(smooth, 98.0))
        if hi - lo > 1e-5:
            norm = np.clip((smooth - lo) / (hi - lo), 0.0, 1.0)
        else:
            norm = np.full((h, w), 0.5, dtype=np.float32)
        return (norm * 255.0).astype(np.uint8)

    def generate(
        self,
        path: str | Path,
        bgra_or_bgr: np.ndarray | None = None,
    ) -> tuple[int, int, bytes]:
        """Generate or load cached 256x144 grayscale uint8 disparity map for an image."""
        p = Path(path) if path else None
        small_bgr: np.ndarray | None = None

        if p is not None and p.is_file():
            key = self._cache_key(p, None)
            cache_path = self.cache_dir / f"depth_{key}.png"
            if cache_path.is_file():
                try:
                    raw = np.fromfile(str(cache_path), dtype=np.uint8)
                    cached_img = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)
                    if cached_img is not None and cached_img.shape == (DEPTH_HEIGHT, DEPTH_WIDTH):
                        return DEPTH_WIDTH, DEPTH_HEIGHT, np.ascontiguousarray(cached_img).tobytes()
                except Exception:
                    pass
        else:
            key = ""

        if bgra_or_bgr is not None and bgra_or_bgr.size > 0:
            src = bgra_or_bgr
            if src.ndim == 2:
                src = cv2.cvtColor(src, cv2.COLOR_GRAY2BGR)
            elif src.shape[2] == 4:
                src = cv2.cvtColor(src, cv2.COLOR_BGRA2BGR)
            small_bgr = cv2.resize(src, (DEPTH_WIDTH, DEPTH_HEIGHT), interpolation=cv2.INTER_AREA)
        elif p is not None and p.is_file():
            raw = np.fromfile(str(p), dtype=np.uint8)
            decoded = cv2.imdecode(raw, cv2.IMREAD_COLOR)
            if decoded is None or decoded.size == 0:
                raise ValueError(f"Could not decode image for depth card: {p}")
            small_bgr = cv2.resize(decoded, (DEPTH_WIDTH, DEPTH_HEIGHT), interpolation=cv2.INTER_AREA)
        else:
            raise FileNotFoundError(f"Image not found for depth card: {path}")

        if not key:
            key = self._cache_key(p, small_bgr)
        cache_path = self.cache_dir / f"depth_{key}.png"

        disp_ml = self._infer_ml_disparity(small_bgr)
        if disp_ml is not None:
            if disp_ml.shape != (DEPTH_HEIGHT, DEPTH_WIDTH):
                disp_ml = cv2.resize(disp_ml, (DEPTH_WIDTH, DEPTH_HEIGHT), interpolation=cv2.INTER_AREA)
            lo = float(np.percentile(disp_ml, 2.0))
            hi = float(np.percentile(disp_ml, 98.0))
            if hi - lo > 1e-5:
                norm = np.clip((disp_ml - lo) / (hi - lo), 0.0, 1.0)
            else:
                norm = np.full((DEPTH_HEIGHT, DEPTH_WIDTH), 0.5, dtype=np.float32)
            disp_u8 = (norm * 255.0).astype(np.uint8)
        else:
            disp_u8 = self._infer_opencv_disparity(small_bgr)

        try:
            ok, encoded = cv2.imencode(".png", disp_u8)
            if ok:
                _atomic_write_bytes(cache_path, encoded.tobytes())
        except Exception:
            pass

        return DEPTH_WIDTH, DEPTH_HEIGHT, np.ascontiguousarray(disp_u8).tobytes()
