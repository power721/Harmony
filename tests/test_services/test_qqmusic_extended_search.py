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


@pytest.mark.parametrize("entry,expected_title", [
    ({"vid": "video-1", "title": "Music video"}, "Music video"),
    ({"vid": "video-1", "mvname": "晴天", "title_main": "晴天"}, "晴天"),
    ({"vid": "video-1", "title_main": "<em>晴天</em> &amp; Live"}, "晴天 & Live"),
    ({"vid": "video-1", "name": "Name"}, "Name"),
    ({"vid": "video-1"}, "video-1"),
])
def test_mv_search_rows_show_title_and_open_video(qapp, entry, expected_title):
    from unittest.mock import patch
    from PySide6.QtWidgets import QListWidget
    from plugins.builtin.qqmusic.lib.models import SearchResult
    from plugins.builtin.qqmusic.lib.online_music_view import OnlineMusicView
    from tests.test_ui.test_online_music_view_async import _make_view_for_search_callbacks

    view = _make_view_for_search_callbacks()
    view._current_search_type = "mv"
    view._service = PluginOnlineMusicService(SimpleNamespace())
    view._extra_results = QListWidget()
    result = SearchResult(keyword="test", search_type="mv", total=31, videos=[entry])
    view._on_search_completed(result)
    assert view._extra_results.item(0).text() == expected_title
    view._next_btn.setEnabled.assert_called_once_with(True)
    with patch("plugins.builtin.qqmusic.lib.online_music_view.QDesktopServices.openUrl") as open_url:
        OnlineMusicView._open_extra_result(view, view._extra_results.item(0))
    assert open_url.call_args.args[0].path() == "/n/ryqq/mv/video-1"
