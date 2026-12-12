"""Host-only app/media discovery. Clients receive opaque IDs, never launch paths."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

import av
import cv2
import numpy as np

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv", ".ts"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
ROOT = Path(__file__).resolve().parent
_LARGE_IMAGE_LOCK = threading.Semaphore(1)


def stable_id(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def videos_folder() -> Path:
    if os.name == "nt":
        import uuid
        folder = ctypes.create_string_buffer(uuid.UUID("18989b1d-99b5-455b-841c-ab7c74e4ddfc").bytes_le)
        out = ctypes.c_void_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(folder, 0, None, ctypes.byref(out)) == 0:
            try:
                return Path(ctypes.wstring_at(out))
            finally:
                ctypes.windll.ole32.CoTaskMemFree(out)
    return Path.home() / "Videos"


def pictures_folder() -> Path:
    if os.name == "nt":
        import uuid
        folder = ctypes.create_string_buffer(uuid.UUID("33e28130-4e1e-4676-835a-98395c3bc3bb").bytes_le)
        out = ctypes.c_void_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(folder, 0, None, ctypes.byref(out)) == 0:
            try:
                return Path(ctypes.wstring_at(out))
            finally:
                ctypes.windll.ole32.CoTaskMemFree(out)
    return Path.home() / "Pictures"


class MenuLibrary:
    def __init__(self, config_path: Path | None = None, cache: Path | None = None):
        self.config_path = config_path or ROOT / "menu.json"
        self.cache = cache or ROOT / ".menu-cache"
        self.lock = threading.RLock()
        self.apps: dict[str, dict] = {}
        self.media: dict[str, dict] = {}
        self.assets: dict[str, bytes] = {}
        self.busy = False
        self.ready = threading.Event()
        self.error = ""
        self.version = 0
        self.worker = ThreadPoolExecutor(max_workers=2, thread_name_prefix="MenuLibrary")
        self.config = {}
        if self.config_path.is_file():
            try:
                self.config = json.loads(self.config_path.read_text(encoding="utf-8"))
            except (ValueError, OSError) as exc:
                self.error = str(exc)

    def refresh(self):
        with self.lock:
            if self.busy:
                return
            self.busy = True
            self.ready.clear()
        self.worker.submit(self._scan)

    def _probe_image_layout(self, resolved: Path, ext: str, detect_media_layout, probe_dims, valid_layouts: tuple[str, ...]) -> str:
        cache_file = None
        try:
            st = resolved.stat()
            cache_file = self.cache / f"layout_{stable_id(f'{resolved}|{st.st_mtime_ns}|{st.st_size}')}.txt"
            if cache_file.is_file():
                cached_layout = cache_file.read_text(encoding="utf-8").strip()
                if cached_layout in valid_layouts:
                    return cached_layout
        except OSError:
            cache_file = None

        w, h = probe_dims(resolved)
        aspect = (w / float(h)) if (w > 0 and h > 0) else 0.0
        needs_large_lock = (w > 4096 or h > 4096) or (
            ext not in (".jpg", ".jpeg") and w >= 2048 and (0.95 <= aspect <= 1.05 or 1.92 <= aspect <= 2.08)
        )
        if needs_large_lock:
            with _LARGE_IMAGE_LOCK:
                fmt = detect_media_layout(resolved)
        else:
            fmt = detect_media_layout(resolved)

        if cache_file is not None:
            try:
                self.cache.mkdir(parents=True, exist_ok=True)
                cache_file.write_text(fmt, encoding="utf-8")
            except OSError:
                pass
        return fmt

    def _scan(self):
        try:
            apps = {}
            if os.name == "nt":
                proc = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                    "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new(); @(Get-StartApps | Select-Object Name,AppID) | ConvertTo-Json -Compress"],
                    capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
                if proc.returncode:
                    raise RuntimeError("Windows app discovery failed")
                rows = json.loads(proc.stdout.decode("utf-8-sig") or "[]")
                if isinstance(rows, dict):
                    rows = [rows]
                for row in rows:
                    name, appid = str(row.get("Name", "")), str(row.get("AppID", ""))
                    if not name or not appid or appid in self.config.get("excludeApps", []):
                        continue
                    key = stable_id(appid)
                    apps[key] = {"id": key, "title": name, "target": "shell:AppsFolder\\" + appid, "icon": ""}

            raw_media_folder = self.config.get("mediaFolder")
            has_explicit_media = isinstance(raw_media_folder, str) and bool(raw_media_folder.strip())
            video_root = Path(raw_media_folder.strip() if has_explicit_media else videos_folder()).expanduser().resolve()
            video_exts = (VIDEO_EXTENSIONS | IMAGE_EXTENSIONS) if has_explicit_media else VIDEO_EXTENSIONS

            gallery_cfg = self.config.get("galleryFolders", [])
            gallery_candidates: list[Path] = [pictures_folder()]
            if isinstance(gallery_cfg, list):
                gallery_candidates.extend(Path(p) for p in gallery_cfg if isinstance(p, str) and p.strip())

            scan_roots: dict[Path, set[str]] = {}
            scan_roots[video_root] = set(video_exts)
            for g in gallery_candidates:
                gr = Path(g).expanduser().resolve()
                if gr in scan_roots:
                    scan_roots[gr] |= IMAGE_EXTENSIONS
                else:
                    scan_roots[gr] = set(IMAGE_EXTENSIONS)

            media = {}
            from media_player import MEDIA_LAYOUTS, _probe_image_dimensions, detect_media_layout
            any_valid_dir = False
            for root, allowed_exts in scan_roots.items():
                if not root.is_dir():
                    continue
                any_valid_dir = True
                for directory, dirs, files in os.walk(root, followlinks=False):
                    dirs[:] = [d for d in dirs if not Path(directory, d).is_symlink()]
                    for filename in files:
                        p = Path(directory, filename)
                        ext = p.suffix.lower()
                        if ext not in allowed_exts or p.is_symlink():
                            continue
                        resolved = p.resolve()
                        if not resolved.is_relative_to(root):
                            continue
                        key = stable_id(str(resolved).casefold())
                        if key in media:
                            continue
                        kind = "image" if ext in IMAGE_EXTENSIONS else "video"
                        if kind == "image":
                            fmt = self._probe_image_layout(
                                resolved, ext, detect_media_layout, _probe_image_dimensions, MEDIA_LAYOUTS
                            )
                        else:
                            fmt = detect_media_layout(resolved)
                        media[key] = {
                            "id": key,
                            "title": p.stem,
                            "path": str(resolved),
                            "format": fmt,
                            "kind": kind,
                            "icon": "",
                        }
            with self.lock:
                self.apps, self.media = apps, media
                self.version += 1
                self.error = "" if any_valid_dir else "No configured media or gallery directories are available; check menu.json"
        except Exception as exc:
            self.error = str(exc)
        finally:
            self.busy = False
            self.ready.set()

    @staticmethod
    def _item_kind(row: dict) -> str:
        k = row.get("kind")
        if k in ("image", "video"):
            return k
        return "image" if Path(row.get("path", "")).suffix.lower() in IMAGE_EXTENSIONS else "video"

    def page(self, kind: str, offset: int, query: str = "", count: int = 6, media_filter: str = "all") -> dict:
        with self.lock:
            source = self.apps if kind == "apps" else self.media
            q_cf = query.casefold()
            items_iter = (r for r in source.values() if q_cf in r["title"].casefold())
            if kind == "media" and media_filter in ("image", "video"):
                items_iter = (r for r in items_iter if self._item_kind(r) == media_filter)
            rows = sorted(items_iter, key=lambda r: (r["title"].casefold(), r.get("id", "")))
            page = [{k: r[k] for k in ("id", "title", "icon", "format", "kind") if k in r} for r in rows[offset:offset+count]]
            for row in page:
                row["title"] = row["title"][:160]
            return {"kind": kind, "offset": offset, "total": len(rows), "items": page,
                    "busy": self.busy, "error": self.error, "version": self.version}

    def next_prev(self, current_path_or_id: str, delta: int, kind_filter: str | None = None) -> dict | None:
        with self.lock:
            rows = sorted(self.media.values(), key=lambda r: (r["title"].casefold(), r.get("id", "")))
            if kind_filter in ("image", "video"):
                rows = [r for r in rows if self._item_kind(r) == kind_filter]
            if not rows:
                return None
            idx = None
            if current_path_or_id:
                target_cf = current_path_or_id.casefold()
                try:
                    target_resolved_cf = str(Path(current_path_or_id).expanduser().resolve()).casefold()
                except OSError:
                    target_resolved_cf = target_cf
                for i, r in enumerate(rows):
                    if r.get("id") == current_path_or_id:
                        idx = i
                        break
                    rp = r.get("path", "")
                    if rp and (rp.casefold() == target_cf or rp.casefold() == target_resolved_cf):
                        idx = i
                        break
            if idx is None:
                idx = 0 if delta >= 0 else len(rows) - 1
            else:
                idx = (idx + int(delta)) % len(rows)
            return dict(rows[idx])

    def launch(self, key: str):
        with self.lock:
            row = self.apps.get(key)
        if row is None:
            raise ValueError("App is no longer available; refresh the library")
        os.startfile(row["target"])

    def file(self, key: str) -> dict:
        with self.lock:
            row = self.media.get(key)
            if row is None or not Path(row["path"]).is_file():
                raise ValueError("Video is no longer available; refresh the library")
            return dict(row)

    def thumbnail(self, kind: str, key: str) -> tuple[str, bytes] | None:
        with self.lock:
            row = (self.apps if kind == "apps" else self.media).get(key)
            if row is None:
                return None
            if row["icon"] in self.assets:
                return row["icon"], self.assets[row["icon"]]
        data = None
        try:
            self.cache.mkdir(exist_ok=True)
            stamp = str(Path(row["path"]).stat().st_mtime_ns) if kind == "media" else row["target"]
            cached = self.cache / (stable_id(key + stamp) + ".jpg")
            if cached.is_file():
                data = cached.read_bytes()
            elif kind == "media":
                p = Path(row["path"])
                if self._item_kind(row) == "image":
                    from media_player import _probe_image_dimensions
                    ext = p.suffix.lower()
                    w_hdr, h_hdr = _probe_image_dimensions(p)
                    bgr = None
                    if ext in (".jpg", ".jpeg") and max(w_hdr, h_hdr) >= 1280:
                        raw = np.fromfile(str(p), dtype=np.uint8)
                        bgr = cv2.imdecode(raw, cv2.IMREAD_REDUCED_COLOR_8)
                    if bgr is None or bgr.size == 0:
                        if max(w_hdr, h_hdr) > 4096 or w_hdr == 0:
                            with _LARGE_IMAGE_LOCK:
                                raw = np.fromfile(str(p), dtype=np.uint8)
                                decoded = cv2.imdecode(raw, cv2.IMREAD_COLOR)
                                if decoded is not None and decoded.size > 0:
                                    if decoded.shape[1] > 320:
                                        th = max(1, round(320 * decoded.shape[0] / decoded.shape[1]))
                                        bgr = cv2.resize(decoded, (320, th), interpolation=cv2.INTER_AREA)
                                    else:
                                        bgr = decoded
                        else:
                            raw = np.fromfile(str(p), dtype=np.uint8)
                            bgr = cv2.imdecode(raw, cv2.IMREAD_COLOR)
                    if bgr is not None and bgr.size > 0:
                        if bgr.shape[1] > 320:
                            th = max(1, round(320 * bgr.shape[0] / bgr.shape[1]))
                            bgr = cv2.resize(bgr, (320, th), interpolation=cv2.INTER_AREA)
                        ok, encoded = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 75])
                        if ok:
                            data = encoded.tobytes()
                else:
                    with av.open(row["path"]) as container:
                        stream = container.streams.video[0]
                        container.seek(1_000_000)
                        frame = next(container.decode(stream))
                        frame = frame.reformat(width=320, height=max(1, round(320 * frame.height / frame.width)))
                        ok, encoded = cv2.imencode(".jpg", frame.to_ndarray(format="bgr24"), [cv2.IMWRITE_JPEG_QUALITY, 75])
                        if ok:
                            data = encoded.tobytes()
            else:
                from windows_services import shell_icon
                data = shell_icon(row["target"])
            if data and len(data) <= 128 * 1024:
                cached.write_bytes(data)
                digest = hashlib.sha256(data).hexdigest()
                with self.lock:
                    self.assets[digest] = data
                    row["icon"] = digest
                return digest, data
        except Exception:
            return None
        return None

    def close(self):
        self.worker.shutdown(wait=False, cancel_futures=True)
