"""
Tests for PlayerEngine queue update edge cases.
"""

import logging
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from domain.playlist_item import PlaylistItem
from domain.track import TrackSource
from infrastructure.audio.audio_engine import PlayerEngine


def test_update_playlist_item_updates_all_duplicate_cloud_ids():
    """Updating one cloud_file_id should keep duplicate queue entries in sync."""
    engine = PlayerEngine.__new__(PlayerEngine)
    engine._playlist_lock = threading.RLock()
    engine._playlist = [
        PlaylistItem(
            source=TrackSource.ONLINE,
            online_provider_id="qqmusic",
            cloud_file_id="song_mid_123",
            title="A",
            needs_download=True,
        ),
        PlaylistItem(
            source=TrackSource.ONLINE,
            online_provider_id="qqmusic",
            cloud_file_id="song_mid_123",
            title="B",
            needs_download=True,
        ),
    ]
    engine._cloud_file_id_to_index = {"song_mid_123": 0}

    updated_index = PlayerEngine.update_playlist_item(
        engine,
        cloud_file_id="song_mid_123",
        local_path="/tmp/downloaded.mp3",
        needs_download=False,
    )

    assert updated_index == 0
    assert engine._playlist[0].local_path == "/tmp/downloaded.mp3"
    assert engine._playlist[0].needs_download is False
    assert engine._playlist[1].local_path == "/tmp/downloaded.mp3"
    assert engine._playlist[1].needs_download is False


def test_update_playlist_item_prefers_cloud_id_index_for_primary_match():
    """Mapped cloud-file index should be used as the primary match before list scanning."""
    engine = PlayerEngine.__new__(PlayerEngine)
    engine._playlist_lock = threading.RLock()
    engine._playlist = [
        PlaylistItem(
            source=TrackSource.ONLINE,
            online_provider_id="qqmusic",
            cloud_file_id="song_mid_123",
            title="First",
            needs_download=True,
        ),
        PlaylistItem(
            source=TrackSource.ONLINE,
            online_provider_id="qqmusic",
            cloud_file_id="song_mid_123",
            title="Second",
            needs_download=True,
        ),
    ]
    engine._cloud_file_id_to_index = {"song_mid_123": 1}

    updated_index = PlayerEngine.update_playlist_item(
        engine,
        cloud_file_id="song_mid_123",
        local_path="/tmp/downloaded.mp3",
        needs_download=False,
    )

    assert updated_index == 1
    assert engine._playlist[0].local_path == "/tmp/downloaded.mp3"
    assert engine._playlist[1].local_path == "/tmp/downloaded.mp3"


def test_insert_track_rebuilds_cloud_index_when_incremental_update_fails():
    class _ExplodingIndex(dict):
        def __init__(self, *args, fail_key=None, **kwargs):
            super().__init__(*args, **kwargs)
            self._fail_key = fail_key
            self._failed_once = False

        def __setitem__(self, key, value):
            if key == self._fail_key and not self._failed_once:
                self._failed_once = True
                raise RuntimeError("boom")
            return super().__setitem__(key, value)

    existing = PlaylistItem(
        source=TrackSource.ONLINE,
        online_provider_id="qqmusic",
        cloud_file_id="old",
        title="Old",
    )
    inserted = PlaylistItem(
        source=TrackSource.ONLINE,
        online_provider_id="qqmusic",
        cloud_file_id="new",
        title="New",
    )

    engine = PlayerEngine.__new__(PlayerEngine)
    engine._playlist_lock = threading.RLock()
    engine._playlist = [existing]
    engine._original_playlist = [existing]
    engine._current_index = 0
    engine._cloud_file_id_to_index = _ExplodingIndex({"old": 0}, fail_key="old")
    engine.playlist_changed = SimpleNamespace(emit=lambda: None)

    PlayerEngine.insert_track(engine, 0, inserted)

    assert engine._playlist[0] is inserted
    assert engine._playlist[1] is existing
    assert engine._cloud_file_id_to_index == {"new": 0, "old": 1}


class _FakeBackend:
    def __init__(self):
        self.set_source_calls = []
        self.play_calls = 0
        self.stop_calls = 0
        self._source_path = ""

    def set_source(self, path: str):
        self.set_source_calls.append(path)
        self._source_path = path

    def play(self):
        self.play_calls += 1

    def stop(self):
        self.stop_calls += 1

    def get_source_path(self) -> str:
        return self._source_path


class _SignalRecorder:
    def __init__(self):
        self.calls = []

    def emit(self, payload):
        self.calls.append(payload)


def _build_engine(items: list[PlaylistItem], current_index: int) -> PlayerEngine:
    engine = PlayerEngine.__new__(PlayerEngine)
    engine._playlist_lock = threading.RLock()
    engine._playlist = items
    engine._original_playlist = items.copy()
    engine._current_index = current_index
    engine._play_mode = None
    engine._backend = _FakeBackend()
    engine._cloud_file_id_to_index = {}
    engine.current_track_changed = _SignalRecorder()
    engine.current_track_pending = _SignalRecorder()
    engine.track_needs_download = _SignalRecorder()
    engine.error_occurred = SimpleNamespace(emit=lambda _x: None)
    engine.playlist_changed = SimpleNamespace(emit=lambda: None)
    engine._media_loaded_flag = False
    return engine


def test_play_next_skips_missing_local_track_and_plays_following_track():
    with tempfile.TemporaryDirectory() as tmp:
        current_path = str(Path(tmp) / "current.mp3")
        playable_next_path = str(Path(tmp) / "next.mp3")
        Path(current_path).write_bytes(b"current")
        Path(playable_next_path).write_bytes(b"next")

        items = [
            PlaylistItem(source=TrackSource.LOCAL, local_path=current_path, title="Current"),
            PlaylistItem(source=TrackSource.LOCAL, local_path=str(Path(tmp) / "missing.mp3"), title="Missing"),
            PlaylistItem(source=TrackSource.LOCAL, local_path=playable_next_path, title="Playable"),
        ]
        engine = _build_engine(items, current_index=0)

        PlayerEngine.play_next(engine)

        assert engine.current_index == 2
        assert engine._backend.set_source_calls == [playable_next_path]
        assert engine._backend.play_calls == 1


def test_play_at_emits_pending_signal_for_online_track_needing_download():
    item = PlaylistItem(
        source=TrackSource.ONLINE,
        online_provider_id="qqmusic",
        cloud_file_id="song_mid_456",
        local_path="",
        title="Pending Song",
        needs_download=True,
    )
    engine = _build_engine([item], current_index=-1)

    PlayerEngine.play_at(engine, 0)

    assert len(engine.current_track_pending.calls) == 1
    assert engine.current_track_pending.calls[0]["cloud_file_id"] == "song_mid_456"
    assert engine.current_track_changed.calls == []
    assert len(engine.track_needs_download.calls) == 1
    assert engine.track_needs_download.calls[0].cloud_file_id == "song_mid_456"


def _online_item(song_mid: str, title: str, *, download_failed: bool = False) -> PlaylistItem:
    return PlaylistItem(
        source=TrackSource.ONLINE,
        online_provider_id="qqmusic",
        cloud_file_id=song_mid,
        local_path="" if download_failed else f"/tmp/{song_mid}.mp3",
        title=title,
        needs_download=download_failed,
        download_failed=download_failed,
    )


def test_remove_download_failed_items_keeps_current_track_and_shuffle_order():
    """Failed items are dropped from both the shuffled and original order without moving the current track."""
    keep_a = _online_item("a", "A")
    failed_b = _online_item("b", "B", download_failed=True)
    keep_c = _online_item("c", "C")
    current_d = _online_item("d", "D")
    failed_e = _online_item("e", "E", download_failed=True)
    items = [keep_a, failed_b, keep_c, current_d, failed_e]
    engine = _build_engine(items, current_index=3)
    # In shuffle mode the original order is a different arrangement of the same items
    engine._original_playlist = [keep_a, current_d, failed_e, keep_c, failed_b]

    removed = PlayerEngine.remove_download_failed_items(engine)

    assert removed == 2
    assert engine._playlist == [keep_a, keep_c, current_d]
    assert engine._original_playlist == [keep_a, current_d, keep_c]
    assert engine.current_index == 2
    assert engine._cloud_file_id_to_index == {"a": 0, "c": 1, "d": 2}
    assert engine._backend.stop_calls == 0


def test_remove_download_failed_items_stops_when_current_track_is_failed():
    """Removing the current track clears the index and stops playback like remove_track."""
    playing = _online_item("a", "A")
    failed = _online_item("b", "B", download_failed=True)
    engine = _build_engine([playing, failed], current_index=1)

    removed = PlayerEngine.remove_download_failed_items(engine)

    assert removed == 1
    assert engine._playlist == [playing]
    assert engine._original_playlist == [playing]
    assert engine.current_index == -1
    assert engine._backend.stop_calls == 1


def test_remove_download_failed_items_is_noop_without_failures():
    item = _online_item("a", "A")
    engine = _build_engine([item], current_index=0)
    engine.playlist_changed = SimpleNamespace(emit=Mock())

    removed = PlayerEngine.remove_download_failed_items(engine)

    assert removed == 0
    assert engine._playlist == [item]
    assert engine.current_index == 0
    assert engine._backend.stop_calls == 0
    engine.playlist_changed.emit.assert_not_called()


def test_del_logs_backend_cleanup_failure_and_still_cleans_temp_files(caplog):
    """Destructor should continue temp cleanup even if backend cleanup fails."""

    class _FailingBackend:
        def cleanup(self):
            raise RuntimeError("backend cleanup failed")

    engine = PlayerEngine.__new__(PlayerEngine)
    engine._backend = _FailingBackend()
    temp_cleanup_calls = []
    engine.cleanup_temp_files = lambda: temp_cleanup_calls.append("cleaned")

    with caplog.at_level(logging.ERROR, logger="infrastructure.audio.audio_engine"):
        PlayerEngine.__del__(engine)

    assert temp_cleanup_calls == ["cleaned"]
    assert "Error cleaning up backend" in caplog.text


def test_explicit_shutdown_cleans_backend_once():
    """Explicit shutdown should be idempotent and not rely on __del__ ordering."""

    class _Backend:
        def __init__(self):
            self.cleanup_calls = 0

        def cleanup(self):
            self.cleanup_calls += 1

    engine = PlayerEngine.__new__(PlayerEngine)
    engine._backend = _Backend()
    engine._shutdown_complete = False
    temp_cleanup_calls = []
    engine.cleanup_temp_files = lambda: temp_cleanup_calls.append("cleaned")

    PlayerEngine.shutdown(engine)
    PlayerEngine.shutdown(engine)
    PlayerEngine.__del__(engine)

    assert engine._backend.cleanup_calls == 1
    assert temp_cleanup_calls == ["cleaned"]


def test_add_temp_file_prunes_once_threshold_is_exceeded():
    engine = PlayerEngine.__new__(PlayerEngine)
    engine._temp_files = []
    cleanup_calls = []
    engine._cleanup_old_temp_files = lambda: cleanup_calls.append("pruned")

    for index in range(50):
        PlayerEngine.add_temp_file(engine, f"/tmp/{index}.tmp")

    assert cleanup_calls == []

    PlayerEngine.add_temp_file(engine, "/tmp/50.tmp")

    assert cleanup_calls == ["pruned"]


def test_cleanup_old_temp_files_keeps_recent_thirty(tmp_path):
    engine = PlayerEngine.__new__(PlayerEngine)
    temp_files = []
    for index in range(40):
        path = tmp_path / f"{index}.tmp"
        path.write_text("x", encoding="utf-8")
        temp_files.append(str(path))
    engine._temp_files = temp_files

    PlayerEngine._cleanup_old_temp_files(engine)

    assert len(engine._temp_files) == 30
    assert engine._temp_files == temp_files[-30:]
    assert not any((tmp_path / f"{index}.tmp").exists() for index in range(10))
    assert all((tmp_path / f"{index}.tmp").exists() for index in range(10, 40))
