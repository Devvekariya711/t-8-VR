"""A single media worker owns PyAV/audio; render only reads completed frames."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import queue
import threading

import numpy as np

from depth_card import DepthCardGenerator
from media_player import IMAGE_EXTENSIONS, MediaPlayer


class MediaSession:
    def __init__(self, audio_mixer=None):
        self.queue = queue.Queue(maxsize=128)
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.audio_mixer = audio_mixer
        self.latest = None
        self.state = {
            "play": False,
            "pos": 0.0,
            "dur": 0.0,
            "format": "flat",
            "loading": False,
            "error": "",
            "mediaKind": "none",
        }
        self._depth_gen = DepthCardGenerator()
        self._depth_seq = 0
        self._depth_map: tuple[int, int, int, bytes] | None = None
        self.thread = threading.Thread(target=self._run, name="MediaSession", daemon=True)
        self.thread.start()

    def command(self, action, value=None):
        self.queue.put_nowait((action, value))

    def get_frame(self):
        with self.lock:
            return self.latest

    def get_depth_map(self) -> tuple[int, int, int, bytes] | None:
        with self.lock:
            return self._depth_map

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def _run(self):
        player = None
        active = False
        seq = 0
        upload_seq = 0
        last_source_key: tuple[int, int] | None = None
        last_published_layout: str | None = None
        depth_done_for_player = False
        try:
            while not self.stop.is_set():
                try:
                    action, value = self.queue.get(timeout=0.001 if active else 0.1)
                    if action == "load":
                        with self.lock:
                            self.state.update(loading=True, error="", mediaKind="none")
                            self.latest = None
                            self._depth_map = None
                        if player:
                            player.close()
                        player = None
                        src, req_layout = value[0], value[1]
                        is_img = bool(src) and Path(str(src)).suffix.lower() in IMAGE_EXTENSIONS
                        audio_cb = (
                            (lambda pcm: self.audio_mixer.push_source("media", pcm, yaw_deg=0.0, pitch_deg=0.0, gain=1.0))
                            if self.audio_mixer is not None
                            else None
                        )
                        flush_cb = (
                            (lambda: self.audio_mixer.clear_source("media"))
                            if self.audio_mixer is not None
                            else None
                        )
                        if is_img:
                            player = MediaPlayer(
                                source=src,
                                layout=req_layout,
                                loop=True,
                                max_edge=4096,
                                audio_callback=audio_cb,
                                audio_flush_callback=flush_cb,
                            )
                        else:
                            player = MediaPlayer(
                                source=src,
                                layout=req_layout,
                                loop=True,
                                audio_callback=audio_cb,
                                audio_flush_callback=flush_cb,
                            )
                        active = True
                        last_source_key = None
                        last_published_layout = None
                        depth_done_for_player = False
                    elif action == "active":
                        active = bool(value)
                        if player and player.paused == active:
                            player.toggle_pause()
                        if player and not active:
                            if self.audio_mixer is not None:
                                self.audio_mixer.clear_source("media")
                            with self.lock:
                                self.state["play"] = False
                    elif player:
                        if action == "play" and player.paused == bool(value):
                            player.toggle_pause()
                        elif action == "toggle":
                            player.toggle_pause()
                        elif action == "seek":
                            player.seek(value)
                        elif action == "cycle":
                            player.cycle_layout()
                        elif action == "format":
                            player.layout = value
                except queue.Empty:
                    pass
                except Exception as exc:
                    with self.lock:
                        self.state.update(error=str(exc)[:160], loading=False, play=False, mediaKind="none")
                        self._depth_map = None
                    active = False

                if player and active:
                    try:
                        raw_frame = player.get_frame()
                        source_key = (id(player), raw_frame.seq)
                        new_pixels = source_key != last_source_key
                        layout_changed = player.layout != last_published_layout
                        if new_pixels:
                            upload_seq += 1
                            last_source_key = source_key

                        if player.is_image and not depth_done_for_player:
                            depth_done_for_player = True
                            try:
                                src_arr = None
                                if (
                                    not raw_frame.is_yuv
                                    and raw_frame.bgra_bytes
                                    and raw_frame.width > 0
                                    and raw_frame.height > 0
                                ):
                                    src_arr = np.frombuffer(raw_frame.bgra_bytes, dtype=np.uint8).reshape(
                                        raw_frame.height, raw_frame.width, 4
                                    )
                                dw, dh, gray_bytes = self._depth_gen.generate(player.source or "", src_arr)
                                with self.lock:
                                    self._depth_seq += 1
                                    self._depth_map = (self._depth_seq, dw, dh, gray_bytes)
                            except Exception:
                                pass

                        media_kind = "image" if player.is_image else "video"
                        if new_pixels or layout_changed or self.latest is None:
                            seq += 1
                            last_published_layout = player.layout
                            # Renderer sees one immutable publication at a time; upload_seq only bumps on new pixels.
                            pub_frame = replace(
                                raw_frame,
                                seq=seq,
                                upload_seq=upload_seq,
                                layout=player.layout,
                            )
                            with self.lock:
                                self.latest = pub_frame
                                self.state.update(
                                    play=not player.paused,
                                    pos=round(player.current_pts_sec, 2),
                                    dur=round(player.duration_sec, 2),
                                    format=player.layout,
                                    loading=False,
                                    error="",
                                    mediaKind=media_kind,
                                )
                        else:
                            with self.lock:
                                self.state.update(
                                    play=not player.paused,
                                    pos=round(player.current_pts_sec, 2),
                                    dur=round(player.duration_sec, 2),
                                    format=player.layout,
                                    loading=False,
                                    error="",
                                    mediaKind=media_kind,
                                )
                    except Exception as exc:
                        active = False
                        with self.lock:
                            self.state.update(error=str(exc)[:160], loading=False, play=False)
                self.stop.wait(1 / 60)
        finally:
            if player:
                player.close()

    def close(self):
        self.stop.set()
        self.thread.join(timeout=3)
