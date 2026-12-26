"""Integration tests for refactored QueueView."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from unittest.mock import patch, MagicMock
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication(sys.argv)


class MockTheme:
    name = "dark"
    background = "#121212"
    background_alt = "#282828"
    background_hover = "#2a2a2a"
    text = "#ffffff"
    text_secondary = "#b3b3b3"
    highlight = "#1db954"
    highlight_hover = "#1ed760"
    selection = "rgba(40,40,40,0.8)"
    border = "#3a3a3a"


class MockThemeManager:
    _instance = None
    current_theme = MockTheme()

    @classmethod
    def instance(cls, config=None):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def register_widget(self, w):
        pass

    def get_qss(self, template):
        return template

    @staticmethod
    def get_combobox_style():
        return ""


def make_mock_player(playlist=None, current_index=-1, state_value="stopped"):
    """Create a mock PlaybackService with a mock engine."""
    mock_player = MagicMock()
    mock_engine = MagicMock()
    mock_engine.playlist = playlist or []
    mock_engine.current_index = current_index
    state_mock = MagicMock()
    state_mock.value = state_value
    mock_engine.state = state_mock
    mock_engine.current_track_changed = MagicMock()
    mock_engine.state_changed = MagicMock()
    mock_engine.playlist_changed = MagicMock()
    mock_player.engine = mock_engine
    return mock_player


def test_queue_view_creates():
    """QueueView can be instantiated with mock services."""
    with patch('system.theme.ThemeManager', MockThemeManager):
        from ui.views.queue_view import QueueView
        view = QueueView(make_mock_player(), MagicMock(), MagicMock(), MagicMock())
        assert view is not None


def test_queue_view_has_model():
    """QueueView should have a QueueTrackModel."""
    with patch('system.theme.ThemeManager', MockThemeManager):
        from ui.views.queue_view import QueueView, QueueTrackModel
        view = QueueView(make_mock_player(), MagicMock(), MagicMock(), MagicMock())
        assert isinstance(view._model, QueueTrackModel)


def test_queue_view_has_delegate():
    """QueueView should have a QueueItemDelegate."""
    with patch('system.theme.ThemeManager', MockThemeManager):
        from ui.views.queue_view import QueueView, QueueItemDelegate
        view = QueueView(make_mock_player(), MagicMock(), MagicMock(), MagicMock())
        assert isinstance(view._delegate, QueueItemDelegate)


def test_queue_view_refresh():
    """refresh_queue updates model without crash."""
    with patch('system.theme.ThemeManager', MockThemeManager):
        from ui.views.queue_view import QueueView
        tracks = [
            {"id": 1, "title": "A", "artist": "B", "album": "C", "duration": 180, "path": "/a.mp3"},
        ]
        view = QueueView(
            make_mock_player(playlist=tracks, current_index=0, state_value="playing"),
            MagicMock(), MagicMock(), MagicMock()
        )
        view._refresh_queue()
        assert view._model.rowCount() == 1
        assert view._model.current_index == 0


def test_queue_view_refresh_empty():
    """refresh_queue with empty playlist."""
    with patch('system.theme.ThemeManager', MockThemeManager):
        from ui.views.queue_view import QueueView
        view = QueueView(make_mock_player(playlist=[]), MagicMock(), MagicMock(), MagicMock())
        view._refresh_queue()
        assert view._model.rowCount() == 0


def test_queue_view_search_filters_queue_tracks():
    with patch('system.theme.ThemeManager', MockThemeManager):
        from ui.views.queue_view import QueueView

        tracks = [
            {"id": 1, "title": "First Song", "artist": "Singer A", "album": "Album A"},
            {"id": 2, "title": "Second Song", "artist": "Singer B", "album": "Album B"},
        ]
        view = QueueView(make_mock_player(playlist=tracks), MagicMock(), MagicMock(), MagicMock())
        view._refresh_queue()

        view._search_input.setText("singer b")

        assert view._filter_model.rowCount() == 1
        assert view._filter_model.index(0, 0).data(view._model.TrackRole)["id"] == 2


def test_queue_view_search_double_click_plays_original_queue_row():
    with patch('system.theme.ThemeManager', MockThemeManager):
        from ui.views.queue_view import QueueView

        tracks = [
            {"id": 1, "title": "First Song"},
            {"id": 2, "title": "Second Song"},
        ]
        player = make_mock_player(playlist=tracks)
        view = QueueView(player, MagicMock(), MagicMock(), MagicMock())
        view._refresh_queue()
        view._search_input.setText("second")

        view._on_item_double_clicked(view._filter_model.index(0, 0))

        player.engine.play_at.assert_called_once_with(1)


def test_queue_view_signals():
    """QueueView should define expected signals."""
    with patch('system.theme.ThemeManager', MockThemeManager):
        from ui.views.queue_view import QueueView
        view = QueueView(make_mock_player(), MagicMock(), MagicMock(), MagicMock())
        # These signals should exist
        assert hasattr(view, 'play_track')
        assert hasattr(view, 'queue_reordered')


def test_queue_view_remove_failed_button_only_shown_for_download_failed_tracks():
    """The remove-failed button appears, with a count, only while failed tracks are queued."""
    with patch('system.theme.ThemeManager', MockThemeManager):
        from ui.views.queue_view import QueueView

        clean = [{"id": 1, "title": "First Song"}]
        view = QueueView(make_mock_player(playlist=clean), MagicMock(), MagicMock(), MagicMock())
        view._refresh_queue()
        assert not view._remove_failed_btn.isVisibleTo(view)

        failed = clean + [
            {"id": 2, "title": "Second Song", "download_failed": True},
            {"id": 3, "title": "Third Song", "download_failed": True},
        ]
        view._player.engine.playlist = failed
        view._refresh_queue()

        assert view._remove_failed_btn.isVisibleTo(view)
        assert view._remove_failed_btn.text().endswith("(2)")


def test_queue_view_refreshes_when_download_failed_count_changes():
    """A download failing while the queue is open should refresh rows and the remove-failed button."""
    with patch('system.theme.ThemeManager', MockThemeManager):
        from ui.views.queue_view import QueueView

        player = make_mock_player(playlist=[{"id": 1, "title": "First Song"}], current_index=0)
        view = QueueView(player, MagicMock(), MagicMock(), MagicMock())
        view._refresh_queue()
        assert not view._remove_failed_btn.isVisibleTo(view)

        # Same queue size, but the engine flagged the current track as failed and skipped it
        player.engine.playlist = [{"id": 1, "title": "First Song", "download_failed": True}]
        view._on_current_track_changed(None)

        assert view._remove_failed_btn.isVisibleTo(view)


def test_queue_view_remove_download_failed_trims_queue_and_saves():
    with patch('system.theme.ThemeManager', MockThemeManager):
        from ui.views.queue_view import QueueView

        player = make_mock_player(playlist=[
            {"id": 1, "title": "First Song"},
            {"id": 2, "title": "Second Song", "download_failed": True},
        ])
        player.engine.remove_download_failed_items.return_value = 1
        view = QueueView(player, MagicMock(), MagicMock(), MagicMock())
        view._refresh_queue()
        reordered = []
        view.queue_reordered.connect(lambda: reordered.append(True))

        view._remove_failed_btn.click()

        player.engine.remove_download_failed_items.assert_called_once_with()
        assert reordered == [True]


def test_queue_view_items_use_pointing_hand_cursor():
    """Queue list items should show a pointing hand cursor on hover."""
    with patch('system.theme.ThemeManager', MockThemeManager):
        from ui.views.queue_view import QueueView

        view = QueueView(make_mock_player(), MagicMock(), MagicMock(), MagicMock())

        assert view._list_view.viewport().cursor().shape() == Qt.PointingHandCursor


def test_get_tracks_by_ids_uses_batch_api_when_available():
    """QueueView should use batch track lookup when library service supports it."""
    from domain.track import Track, TrackSource
    from ui.views.queue_view import QueueView

    view = QueueView.__new__(QueueView)
    view._library_service = MagicMock()
    view._library_service.get_tracks_by_ids.return_value = [
        Track(id=1, title="One", source=TrackSource.ONLINE, online_provider_id="qqmusic"),
        Track(id=2, title="Two", source=TrackSource.ONLINE, online_provider_id="qqmusic"),
    ]
    view._library_service.get_track.side_effect = AssertionError("Should not call per-item lookup")

    tracks = QueueView._get_tracks_by_ids(view, [1, 2])

    assert [track.id for track in tracks] == [1, 2]
    view._library_service.get_tracks_by_ids.assert_called_once_with([1, 2])


def test_get_tracks_by_ids_falls_back_to_single_lookup():
    """QueueView should keep compatibility with old library services without batch API."""
    from domain.track import Track, TrackSource
    from ui.views.queue_view import QueueView

    class LegacyLibraryService:
        def __init__(self):
            self.calls = []

        def get_track(self, track_id):
            self.calls.append(track_id)
            return Track(id=track_id, title=str(track_id), source=TrackSource.ONLINE, online_provider_id="qqmusic")

    view = QueueView.__new__(QueueView)
    view._library_service = LegacyLibraryService()

    tracks = QueueView._get_tracks_by_ids(view, [3, 4])

    assert [track.id for track in tracks] == [3, 4]
    assert view._library_service.calls == [3, 4]


class _FakeSingleShotTimer:
    def __init__(self):
        self.active = False
        self.start_calls = 0
        self.last_interval = None

    def isActive(self):
        return self.active

    def start(self, interval):
        self.start_calls += 1
        self.last_interval = interval
        self.active = True


def test_schedule_queue_refresh_coalesces_multiple_signals():
    """Multiple playlist change events should be collapsed into one refresh."""
    from ui.views.queue_view import QueueView

    view = QueueView.__new__(QueueView)
    view._playlist_refresh_pending = False
    view._playlist_refresh_timer = _FakeSingleShotTimer()
    view._refresh_count = 0

    def _refresh():
        view._refresh_count += 1

    view._refresh_queue = _refresh

    QueueView._schedule_queue_refresh(view)
    QueueView._schedule_queue_refresh(view)
    QueueView._schedule_queue_refresh(view)

    assert view._playlist_refresh_timer.start_calls == 1
    assert view._playlist_refresh_timer.last_interval == 30
    assert view._playlist_refresh_pending is True

    view._playlist_refresh_timer.active = False
    QueueView._on_playlist_refresh_timeout(view)

    assert view._refresh_count == 1
    assert view._playlist_refresh_pending is False
