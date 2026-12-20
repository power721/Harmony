"""Tests for OnlineDetailView action button visibility based on page count."""

import os
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from system.theme import ThemeManager
from plugins.builtin.qqmusic.lib.online_detail_view import OnlineDetailView
from plugins.builtin.qqmusic.lib.models import OnlineTrack
from plugins.builtin.qqmusic.lib import i18n as plugin_i18n
from tests.test_plugins.qqmusic_test_context import bind_test_context


def _app():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _init_theme_manager():
    ThemeManager._instance = None
    config = MagicMock()
    config.get.return_value = "dark"
    ThemeManager.instance(config)


@pytest.fixture
def plugin_translation_language():
    previous_language = plugin_i18n.get_language()
    yield plugin_i18n.set_language
    plugin_i18n.set_language(previous_language)


def _create_detail_view(*, logged_in: bool) -> OnlineDetailView:
    _app()
    _init_theme_manager()
    context = bind_test_context()
    if logged_in:
        context.settings.set("credential", {"musicid": "1", "musickey": "secret"})
    view = OnlineDetailView()
    view._load_detail = MagicMock()
    return view


def test_all_actions_hidden_when_only_one_page():
    """All-pages action buttons should be hidden when there is only one page."""
    _app()
    _init_theme_manager()
    bind_test_context()
    view = OnlineDetailView()

    view._total_pages = 1
    view._update_pagination()

    assert view._play_all_btn.isHidden()
    assert view._insert_all_queue_btn.isHidden()
    assert view._add_all_queue_btn.isHidden()


def test_all_actions_visible_when_multiple_pages():
    """All-pages action buttons should be visible when there are multiple pages."""
    _app()
    _init_theme_manager()
    bind_test_context()
    view = OnlineDetailView()

    view._total_pages = 1
    view._update_pagination()
    view._total_pages = 2
    view._update_pagination()

    assert not view._play_all_btn.isHidden()
    assert not view._insert_all_queue_btn.isHidden()
    assert not view._add_all_queue_btn.isHidden()


def test_play_tracks_plays_current_page_from_first_selected_track():
    """Detail view play should use the full current page starting at the first selected track."""
    view = OnlineDetailView.__new__(OnlineDetailView)
    track_a = SimpleNamespace(mid="a", title="Song A")
    track_b = SimpleNamespace(mid="b", title="Song B")
    track_c = SimpleNamespace(mid="c", title="Song C")
    emitted = []
    view._tracks = [track_a, track_b, track_c]
    view.play_all = SimpleNamespace(
        emit=lambda tracks, index: emitted.append((tracks, index))
    )

    OnlineDetailView._play_tracks(view, [track_b, track_c])

    assert emitted == [([track_a, track_b, track_c], 1)]


def test_parse_songs_keeps_album_mid_for_flat_search_payload():
    """Album detail fallback search payload should still preserve album MID for cover resolution."""
    view = OnlineDetailView.__new__(OnlineDetailView)

    tracks = OnlineDetailView._parse_songs(
        view,
        [
            {
                "mid": "song-1",
                "title": "Song 1",
                "artist": "Singer 1",
                "singer": "Singer 1",
                "album": "Album 1",
                "album_mid": "album-1",
                "duration": 180,
            }
        ],
    )

    assert len(tracks) == 1
    assert tracks[0].album is not None
    assert tracks[0].album.name == "Album 1"
    assert tracks[0].album.mid == "album-1"


@pytest.mark.parametrize(
    ("loader_name", "args"),
    [
        ("load_artist", ("artist-1", "Artist 1")),
        ("load_album", ("album-1", "Album 1", "Singer 1")),
        ("load_playlist", ("playlist-1", "Playlist 1", "User 1")),
    ],
)
def test_detail_actions_hidden_when_not_logged_in(loader_name, args):
    """Unauthenticated detail pages should not show QQ social action buttons."""
    view = _create_detail_view(logged_in=False)

    getattr(view, loader_name)(*args)

    assert view._follow_btn.isHidden()
    assert view._fav_btn.isHidden()


def test_artist_follow_button_visible_when_logged_in():
    """Logged-in artist detail should still show the follow button."""
    view = _create_detail_view(logged_in=True)
    view.show()
    _app().processEvents()

    view.load_artist("artist-1", "Artist 1")
    _app().processEvents()

    assert view._follow_btn.isVisibleTo(view)
    assert view._fav_btn.isHidden()


def test_online_detail_view_cover_click_uses_shared_preview(monkeypatch):
    """Cover clicks should use the shared preview dialog with upgraded QQ cover URLs."""
    calls = []

    monkeypatch.setattr(
        "plugins.builtin.qqmusic.lib.online_detail_view.show_cover_preview",
        lambda parent, image_source, title="", request_headers=None: calls.append(
            (parent, image_source, title, request_headers)
        ),
    )

    view = OnlineDetailView.__new__(OnlineDetailView)
    view._cover_url = "https://y.gtimg.cn/music/photo_new/T002R300x300M000albummid.jpg"
    view._name_label = SimpleNamespace(text=lambda: "Album Name")

    OnlineDetailView._on_cover_clicked(view, None)

    assert calls == [
        (
            view,
            "https://y.gtimg.cn/music/photo_new/T002R800x800M000albummid.jpg",
            "Album Name",
            None,
        )
    ]


@pytest.mark.parametrize(
    ("source_url", "expected_url"),
    [
        (
            "https://y.gtimg.cn/music/photo_new/T002R500x500M000albummid.jpg",
            "https://y.gtimg.cn/music/photo_new/T002R800x800M000albummid.jpg",
        ),
        (
            "https://y.qq.com/music/photo_new/T002R300x300M000albummid.jpg",
            "https://y.qq.com/music/photo_new/T002R800x800M000albummid.jpg",
        ),
    ],
)
def test_online_detail_view_cover_click_upgrades_more_qq_cover_url_variants(
    monkeypatch,
    source_url,
    expected_url,
):
    """QQ cover clicks should normalize multiple photo_new URL variants to 800px previews."""
    calls = []

    monkeypatch.setattr(
        "plugins.builtin.qqmusic.lib.online_detail_view.show_cover_preview",
        lambda parent, image_source, title="", request_headers=None: calls.append(
            (parent, image_source, title, request_headers)
        ),
    )

    view = OnlineDetailView.__new__(OnlineDetailView)
    view._cover_url = source_url
    view._name_label = SimpleNamespace(text=lambda: "Album Name")

    OnlineDetailView._on_cover_clicked(view, None)

    assert len(calls) == 1
    assert calls[0][1] == expected_url
    assert calls[0][2] == "Album Name"
    assert calls[0][3] is None


def test_artist_version_filter_refreshes_with_each_page():
    view = _create_detail_view(logged_in=False)
    view.load_artist("artist-1")
    view._display_artist_detail({
        "songs": [{"mid": "a", "title": "Song"}, {"mid": "b", "title": "Song (伴奏)"}],
        "total": 60, "page_size": 30,
    })
    view._song_version_combo.setCurrentIndex(2)
    assert [track.mid for track in view._tracks] == ["b"]
    view._current_page = 2
    view._display_artist_detail({
        "songs": [{"mid": "c", "title": "Other (伴奏)"}],
        "total": 60, "page_size": 30,
    })
    assert [track.mid for track in view._tracks] == ["c"]
    view.load_songs_directly([{"mid": "d", "title": "Recommendation"}])
    assert [track.mid for track in view._tracks] == ["d"]


def test_artist_sort_and_previous_page_reload_the_requested_page():
    view = _create_detail_view(logged_in=False)
    view.load_artist("artist-1")
    view._load_detail.reset_mock()

    view._current_page = 2
    view._on_song_sort_changed(1)
    assert view._song_order == 2
    assert view._current_page == 1
    view._load_detail.assert_called_once()

    view._load_detail.reset_mock()
    view._current_page = 2
    view._total_pages = 3
    view._on_prev_page()
    assert view._current_page == 1
    view._load_detail.assert_called_once()


def test_artist_metadata_survives_paging_and_clears_on_navigation():
    view = _create_detail_view(logged_in=False)
    view.load_artist("artist-1")
    view._display_artist_detail({
        "songs": [], "total": 60, "page_size": 30,
        "fan_count": 12345, "similar_singers": [{"name": "Similar Artist"}],
    })
    view._current_page = 2
    view._display_artist_detail({"songs": [], "total": 60})
    view._update_artist_stats()
    assert "12,345" in view._stats_label.text()
    assert "Similar Artist" in view._similar_label.text()
    view.load_album("album-1")
    assert view._similar_label.text() == ""
    assert view._fan_count == 0


def test_create_playlist_uses_current_singer_name_and_all_tracks(qapp, monkeypatch):
    view = _create_detail_view(logged_in=False)
    view.load_artist("artist-1", "黄霄雲")
    first = OnlineTrack(mid="song-1", title="First")
    second = OnlineTrack(mid="song-2", title="Second")
    view._tracks = [first]
    view._total_songs = 2
    fetch_args = {}
    view._fetch_all_tracks = lambda callback: fetch_args.setdefault("callback", callback)
    view._create_local_playlist_from_tracks = MagicMock()

    view._on_create_playlist_clicked()
    assert view._create_playlist_btn.isEnabled() is False
    view._on_all_tracks_loaded([first, second], fetch_args["callback"])

    view._create_local_playlist_from_tracks.assert_called_once_with(
        [first, second], "黄霄雲"
    )


def test_create_playlist_persists_all_tracks_in_library_service(
    monkeypatch, plugin_translation_language
):
    plugin_translation_language("en")
    view = _create_detail_view(logged_in=False)
    view.load_playlist("remote-1", "精选歌单")
    tracks = [OnlineTrack(mid="song-1", title="First"), OnlineTrack(mid="song-2", title="Second")]
    library_service = MagicMock()
    library_service.create_playlist.return_value = 72
    library_service.add_track_to_playlist.return_value = True
    monkeypatch.setattr(
        "plugins.builtin.qqmusic.lib.online_detail_view.bootstrap",
        lambda: SimpleNamespace(library_service=library_service),
    )
    view._add_online_track_to_library = MagicMock(side_effect=[101, 102])
    messages = []
    monkeypatch.setattr(
        "plugins.builtin.qqmusic.lib.online_detail_view.show_information",
        lambda parent, title, text: messages.append((title, text)),
    )
    view._create_local_playlist_from_tracks(tracks, "精选歌单")

    library_service.create_playlist.assert_called_once_with("精选歌单")
    assert library_service.add_track_to_playlist.call_args_list == [
        ((72, 101),), ((72, 102),)
    ]
    assert messages[0][1] == "Created playlist '精选歌单' with 2 tracks"


@pytest.mark.parametrize(
    ("language", "expected", "button_text"),
    [
        ("en", "Created playlist 'Songs' with 3 tracks", "Create Playlist"),
        ("zh", "已创建播放列表「Songs」，包含 3 首歌曲", "创建播放列表"),
    ],
)
def test_create_playlist_success_message_is_translated(
    language, expected, button_text, plugin_translation_language
):
    plugin_translation_language(language)
    assert plugin_i18n.t("playlist_created_with_tracks").format(name="Songs", count=3) == expected
    assert plugin_i18n.t("no_valid_tracks") != "no_valid_tracks"
    assert plugin_i18n.t("create_playlist") == button_text


def test_create_playlist_action_only_shows_on_named_artist_and_playlist_pages():
    view = _create_detail_view(logged_in=False)
    view.load_album("album-1", "Album")
    assert view._create_playlist_btn.isHidden()

    view.load_artist("artist-1", "Artist")
    assert not view._create_playlist_btn.isHidden()

    view.load_playlist("remote-1", "Playlist")
    assert not view._create_playlist_btn.isHidden()

    view.load_songs_directly([{"mid": "song-1", "title": "Song"}], title="Recommendation")
    assert view._create_playlist_btn.isHidden()


def test_similar_singer_is_rendered_as_clickable_link_and_loads_detail():
    view = _create_detail_view(logged_in=False)
    view.load_artist("artist-1")
    view._display_artist_detail({
        "songs": [],
        "total": 0,
        "similar_singers": [{"mid": "similar-mid", "name": "Similar Artist"}],
    })

    assert 'href="singer://similar-mid"' in view._similar_label.text()
    assert 'color: #1db954; text-decoration: none;' in view._similar_label.text()
    assert 'color: #1db954; text-decoration: none;' in view._similar_label.text()
    assert "Similar Artist" in view._similar_label.text()

    view._on_similar_singer_activated("singer://similar-mid")

    assert view._mid == "similar-mid"
    assert view._name_label.text() == "Similar Artist"
    view._load_detail.assert_called()


def test_artist_detail_clears_previous_content_before_empty_response():
    """A failed/empty second artist response must not leave the first artist visible."""
    view = _create_detail_view(logged_in=False)
    view.load_artist("jay-mid", "周杰伦")
    view._display_artist_detail({
        "name": "周杰伦",
        "songs": [{"mid": "jay-song", "title": "Jay Song", "singer": []}],
        "albums": [{"mid": "jay-album", "name": "Jay Album"}],
        "total": 1,
        "page_size": 1,
        "album_count": 1,
    })
    assert view._songs_table.rowCount() == 1
    assert len(view._album_cards) == 1

    view.load_artist("yang-mid", "杨超越")
    # The new page is cleared synchronously while the request is in flight.
    assert view._name_label.text() == "杨超越"
    assert view._songs_table.rowCount() == 0
    assert len(view._tracks_list_view._model._tracks) == 0
    assert len(view._album_cards) == 0


def test_artist_detail_accepts_empty_optional_similar_singers_response():
    """QQ may return null for similar singers while songs are present."""
    view = _create_detail_view(logged_in=False)
    view.load_artist("artist-1", "Artist 1")

    view._display_artist_detail({
        "songs": [{"mid": "song-1", "title": "Song 1"}],
        "albums": [],
        "total": 1,
        "page_size": 30,
        "similar_singers": None,
    })

    assert view._songs_table.rowCount() == 1
    assert view._similar_singers == []
