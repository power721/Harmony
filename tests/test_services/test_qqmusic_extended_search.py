from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from plugins.builtin.qqmusic.lib.client import QQMusicPluginClient
from plugins.builtin.qqmusic.lib.plugin_online_music_service import PluginOnlineMusicService


@pytest.mark.parametrize("kind,key,section", [
    ("mv", "videos", "item_mv"), ("user", "users", "item_user"),
    ("lyric", "tracks", "item_song"),
])
def test_extended_search_preserves_results(kind, key, section):
    client = QQMusicPluginClient(SimpleNamespace())
    item = {"vid": "video-1", "title": "Title"} if kind == "mv" else (
        {"uin": "user-1", "nick": "Listener"} if kind == "user" else
        {"mid": "song-1", "title": "Song (Live)"}
    )
    payload = client._normalize_legacy_search_payload(
        {"body": {section: [item]}, "meta": {"sum": 45}}, kind
    )
    assert payload["total"] == 45
    assert len(payload[key]) == 1
    service = PluginOnlineMusicService(SimpleNamespace())
    service._client_adapter = MagicMock()
    service._client_adapter.search.return_value = payload
    result = service.search("keyword", kind, page=2)
    assert result.total == 45
    assert len(getattr(result, key)) == 1


@pytest.mark.parametrize("kind,entry,path", [
    ("mv", {"vid": "video-1", "title": "Music video"}, "/n/ryqq/mv/video-1"),
    ("user", {"uin": "123456", "nick": "Listener"}, "/n/ryqq/profile/123456"),
])
def test_extended_search_rows_open_matching_page(qapp, kind, entry, path):
    from unittest.mock import patch
    from PySide6.QtWidgets import QListWidget
    from plugins.builtin.qqmusic.lib.models import SearchResult
    from plugins.builtin.qqmusic.lib.online_music_view import OnlineMusicView
    from tests.test_ui.test_online_music_view_async import _make_view_for_search_callbacks

    view = _make_view_for_search_callbacks()
    view._current_search_type = kind
    view._service = PluginOnlineMusicService(SimpleNamespace())
    view._extra_results = QListWidget()
    result = SearchResult(keyword="test", search_type=kind, total=31)
    setattr(result, "videos" if kind == "mv" else "users", [entry])
    view._on_search_completed(result)
    assert view._extra_results.item(0).text() == entry.get("title", entry.get("nick"))
    view._next_btn.setEnabled.assert_called_once_with(True)
    with patch("plugins.builtin.qqmusic.lib.online_music_view.QDesktopServices.openUrl") as open_url:
        OnlineMusicView._open_extra_result(view, view._extra_results.item(0))
    assert open_url.call_args.args[0].path() == path


def test_lyric_search_displays_playable_tracks():
    from plugins.builtin.qqmusic.lib.models import OnlineTrack, SearchResult, SearchType
    from tests.test_ui.test_online_music_view_async import _make_view_for_search_callbacks

    view = _make_view_for_search_callbacks()
    view._current_search_type = SearchType.LYRIC
    result = SearchResult(keyword="words", search_type=SearchType.LYRIC,
                          tracks=[OnlineTrack(mid="song", title="Song")], total=1)
    view._on_search_completed(result)
    view._display_tracks.assert_called_once_with(result.tracks)
    view._results_stack.setCurrentWidget.assert_called_once_with(view._songs_page)
    view._next_btn.setEnabled.assert_called_once_with(False)
