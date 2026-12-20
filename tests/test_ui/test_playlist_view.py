"""
Tests for PlaylistView list-view behavior.
"""

import os
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication

from domain.playlist import Playlist
from domain.playback import PlayMode
from domain.playlist_folder import PlaylistFolder, PlaylistFolderGroup, PlaylistTree
from domain.track import Track, TrackSource
from system.event_bus import EventBus
from system.theme import ThemeManager
from ui.views.playlist_view import PlaylistView
from ui.dialogs.message_dialog import Yes

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


@pytest.fixture(autouse=True)
def reset_theme_singleton():
    ThemeManager._instance = None
    yield
    ThemeManager._instance = None


@pytest.fixture
def mock_theme_config():
    config = Mock()
    config.get.return_value = "dark"
    return config


def _build_playlist_view(
    mock_theme_config,
    *,
    tree: PlaylistTree | None = None,
    tree_side_effect=None,
):
    ThemeManager.instance(mock_theme_config)

    playlist_service = MagicMock()
    favorite_service = MagicMock()
    library_service = MagicMock()
    player = MagicMock()
    player.engine = MagicMock()

    if tree_side_effect is not None:
        playlist_service.get_playlist_tree.side_effect = tree_side_effect
    else:
        playlist_service.get_playlist_tree.return_value = (
            tree if tree is not None else PlaylistTree(root_playlists=[], folders=[])
        )
    favorite_service.get_all_favorite_track_ids.return_value = set()

    view = PlaylistView(
        playlist_service=playlist_service,
        favorite_service=favorite_service,
        library_service=library_service,
        player=player,
    )
    return view, playlist_service, favorite_service, library_service, player


def test_playlist_view_loads_tracks_into_list_view(qapp, mock_theme_config):
    playlist = Playlist(id=1, name="My Playlist")
    view, playlist_service, favorite_service, library_service, player = _build_playlist_view(
        mock_theme_config,
        tree=PlaylistTree(root_playlists=[playlist], folders=[]),
    )
    tracks = [
        Track(id=1, path="/music/1.mp3", title="One", source=TrackSource.LOCAL),
        Track(
            id=2,
            path="online://qqmusic/track/2",
            title="Two",
            source=TrackSource.ONLINE,
            cloud_file_id="2",
            online_provider_id="qqmusic",
        ),
    ]

    playlist_service.get_playlist.return_value = playlist
    playlist_service.get_playlist_tracks.return_value = tracks
    favorite_service.get_all_favorite_track_ids.return_value = {1}

    view._load_playlist(playlist.id)
    qapp.processEvents()

    assert hasattr(view, "_tracks_list_view")
    assert view._tracks_list_view.row_count() == 2


def test_delete_playlist_confirmation_includes_playlist_name(qapp, mock_theme_config, monkeypatch):
    playlist = Playlist(id=1, name="晚间歌单")
    view, playlist_service, _, _, _ = _build_playlist_view(
        mock_theme_config,
        tree=PlaylistTree(root_playlists=[playlist], folders=[]),
    )
    playlist_service.get_playlist.return_value = playlist
    playlist_service.delete_playlist.return_value = True
    view._current_playlist_id = playlist.id
    captured = {}

    def confirm(parent, title, text, *args, **kwargs):
        captured.update(title=title, text=text)
        return Yes

    monkeypatch.setattr("ui.views.playlist_view.MessageDialog.question", confirm)

    view._delete_playlist()

    assert "晚间歌单" in captured["text"]
    playlist_service.delete_playlist.assert_called_once_with(playlist.id)


def test_playlist_view_renders_folder_and_root_nodes(qapp, mock_theme_config):
    folder = PlaylistFolder(id=10, name="Gym", position=0)
    tree = PlaylistTree(
        root_playlists=[Playlist(id=1, name="Inbox", position=0)],
        folders=[
            PlaylistFolderGroup(
                folder=folder,
                playlists=[Playlist(id=2, name="Run", folder_id=10, position=0)],
            )
        ],
    )
    view, playlist_service, favorite_service, library_service, player = _build_playlist_view(
        mock_theme_config,
        tree=tree,
    )

    assert view._playlist_tree.topLevelItemCount() == 2
    assert view._playlist_tree.topLevelItem(0).text(0) == "📁 Gym"
    assert view._playlist_tree.topLevelItem(1).text(0) == "Inbox"


def test_clicking_folder_only_toggles_expansion(qapp, mock_theme_config):
    folder = PlaylistFolder(id=10, name="Gym", position=0)
    tree = PlaylistTree(
        root_playlists=[],
        folders=[PlaylistFolderGroup(folder=folder, playlists=[])],
    )
    view, playlist_service, favorite_service, library_service, player = _build_playlist_view(
        mock_theme_config,
        tree=tree,
    )
    item = view._playlist_tree.topLevelItem(0)

    view._on_tree_item_clicked(item, 0)

    assert view._current_playlist_id is None
    assert item.isExpanded() is True


class _FakeSignal:
    def __init__(self):
        self.connected = []

    def connect(self, slot):
        self.connected.append(slot)

    def disconnect(self, slot):
        self.connected.remove(slot)


def test_playlist_view_close_event_disconnects_event_bus(qapp, mock_theme_config, monkeypatch):
    ThemeManager.instance(mock_theme_config)

    fake_bus = SimpleNamespace(
        favorite_changed=_FakeSignal(),
        track_changed=_FakeSignal(),
        playback_state_changed=_FakeSignal(),
        cover_updated=_FakeSignal(),
        playlist_created=_FakeSignal(),
        playlist_modified=_FakeSignal(),
        playlist_structure_changed=_FakeSignal(),
    )
    monkeypatch.setattr(EventBus, "instance", classmethod(lambda cls: fake_bus))

    playlist_service = MagicMock()
    favorite_service = MagicMock()
    library_service = MagicMock()
    player = MagicMock()
    player.engine = MagicMock()

    playlist_service.get_playlist_tree.return_value = PlaylistTree(root_playlists=[], folders=[])
    favorite_service.get_all_favorite_track_ids.return_value = set()

    view = PlaylistView(
        playlist_service=playlist_service,
        favorite_service=favorite_service,
        library_service=library_service,
        player=player,
    )

    assert view._on_playlist_created in fake_bus.playlist_created.connected
    assert view._on_playlist_modified in fake_bus.playlist_modified.connected

    view.closeEvent(QCloseEvent())

    assert view._on_playlist_created not in fake_bus.playlist_created.connected
    assert view._on_playlist_modified not in fake_bus.playlist_modified.connected


def test_playlist_view_subscribes_to_structure_signal(qapp, mock_theme_config, monkeypatch):
    ThemeManager.instance(mock_theme_config)

    fake_bus = SimpleNamespace(
        favorite_changed=_FakeSignal(),
        track_changed=_FakeSignal(),
        playback_state_changed=_FakeSignal(),
        cover_updated=_FakeSignal(),
        playlist_created=_FakeSignal(),
        playlist_modified=_FakeSignal(),
        playlist_structure_changed=_FakeSignal(),
    )
    monkeypatch.setattr(EventBus, "instance", classmethod(lambda cls: fake_bus))

    playlist_service = MagicMock()
    favorite_service = MagicMock()
    library_service = MagicMock()
    player = MagicMock()
    player.engine = MagicMock()
    playlist_service.get_playlist_tree.return_value = PlaylistTree(root_playlists=[], folders=[])
    favorite_service.get_all_favorite_track_ids.return_value = set()

    view = PlaylistView(playlist_service, favorite_service, library_service, player)

    assert view._on_playlist_structure_changed in fake_bus.playlist_structure_changed.connected


def test_delete_folder_keeps_current_playlist_selected(qapp, mock_theme_config):
    folder = PlaylistFolder(id=10, name="Gym", position=0)
    moved_playlist = Playlist(id=2, name="Run", folder_id=10, position=0)
    first_tree = PlaylistTree(
        root_playlists=[],
        folders=[PlaylistFolderGroup(folder=folder, playlists=[moved_playlist])],
    )
    second_tree = PlaylistTree(root_playlists=[moved_playlist], folders=[])
    view, playlist_service, favorite_service, library_service, player = _build_playlist_view(
        mock_theme_config,
        tree_side_effect=[first_tree, second_tree],
    )
    playlist_service.get_playlist.return_value = moved_playlist
    playlist_service.get_playlist_tracks.return_value = []
    playlist_service.delete_folder.return_value = True
    view._load_playlist(2)

    view._on_delete_folder_requested(10)

    assert view._current_playlist_id == 2


def test_playlist_view_folder_context_actions_refresh_tree(qapp, mock_theme_config):
    folder = PlaylistFolder(id=10, name="Gym", position=0)
    playlist = Playlist(id=2, name="Run", folder_id=10, position=0)
    view, playlist_service, favorite_service, library_service, player = _build_playlist_view(
        mock_theme_config,
        tree_side_effect=[
            PlaylistTree(
                root_playlists=[],
                folders=[PlaylistFolderGroup(folder=folder, playlists=[playlist])],
            ),
            PlaylistTree(root_playlists=[playlist], folders=[]),
        ],
    )
    playlist_service.delete_folder.return_value = True

    view._on_delete_folder_requested(10)

    assert view._playlist_tree.topLevelItemCount() == 1
    assert view._playlist_tree.topLevelItem(0).text(0) == "Run"


def test_play_folder_randomly_combines_distinct_tracks(qapp, mock_theme_config):
    folder = PlaylistFolder(id=10, name="QQ singers")
    tree = PlaylistTree(
        folders=[
            PlaylistFolderGroup(
                folder=folder,
                playlists=[
                    Playlist(id=2, name="Singer A", folder_id=10),
                    Playlist(id=3, name="Singer B", folder_id=10),
                ],
            )
        ]
    )
    view, playlist_service, _, _, player = _build_playlist_view(
        mock_theme_config,
        tree=tree,
    )
    playlist_service.get_playlist_tracks.side_effect = {
        2: [Track(id=21, title="Song 1"), Track(id=22, title="Song 2")],
        3: [Track(id=22, title="Song 2"), Track(id=31, title="Song 3")],
    }.get

    view._play_folder_randomly(10)

    player.engine.set_play_mode.assert_called_once_with(PlayMode.RANDOM)
    player.play_local_tracks.assert_called_once_with([21, 22, 31])


def test_playlist_view_defers_move_to_folder_signal_handling(qapp, mock_theme_config):
    folder = PlaylistFolder(id=10, name="Gym", position=0)
    playlist = Playlist(id=2, name="Run", position=0)
    view, playlist_service, favorite_service, library_service, player = _build_playlist_view(
        mock_theme_config,
        tree=PlaylistTree(
            root_playlists=[playlist],
            folders=[PlaylistFolderGroup(folder=folder, playlists=[])],
        ),
    )
    playlist_service.move_playlist_to_folder.return_value = True

    view._playlist_tree.move_to_folder_requested.emit(2, 10)

    playlist_service.move_playlist_to_folder.assert_not_called()
    qapp.processEvents()
    playlist_service.move_playlist_to_folder.assert_called_once_with(2, 10)


def test_playlist_view_defers_reorder_folder_signal_handling(qapp, mock_theme_config):
    folder = PlaylistFolder(id=10, name="Gym", position=0)
    playlist = Playlist(id=2, name="Run", folder_id=10, position=0)
    view, playlist_service, favorite_service, library_service, player = _build_playlist_view(
        mock_theme_config,
        tree=PlaylistTree(
            root_playlists=[],
            folders=[PlaylistFolderGroup(folder=folder, playlists=[playlist])],
        ),
    )
    playlist_service.reorder_folder_playlists.return_value = True

    view._playlist_tree.reorder_folder_requested.emit(10, [2])

    playlist_service.reorder_folder_playlists.assert_not_called()
    qapp.processEvents()
    playlist_service.reorder_folder_playlists.assert_called_once_with(10, [2])


def test_playlist_view_defers_context_menu_move_to_folder(qapp, mock_theme_config, monkeypatch):
    folder = PlaylistFolder(id=10, name="Gym", position=0)
    playlist = Playlist(id=2, name="Run", position=0)
    view, playlist_service, favorite_service, library_service, player = _build_playlist_view(
        mock_theme_config,
        tree=PlaylistTree(
            root_playlists=[playlist],
            folders=[PlaylistFolderGroup(folder=folder, playlists=[])],
        ),
    )
    playlist_service.get_all_folders.return_value = [folder]
    playlist_service.move_playlist_to_folder.return_value = True

    class _FakeAction:
        pass

    class _FakeSubMenu:
        def __init__(self):
            self._actions = []

        def addAction(self, text):
            action = _FakeAction()
            self._actions.append(action)
            return action

    class _FakeMenu:
        last_submenu = None

        def __init__(self, parent=None):
            self._submenu = None

        def addAction(self, text):
            return _FakeAction()

        def addMenu(self, text):
            self._submenu = _FakeSubMenu()
            _FakeMenu.last_submenu = self._submenu
            return self._submenu

        def exec(self, *args, **kwargs):
            return self._submenu._actions[0]

    monkeypatch.setattr("ui.views.playlist_view.QMenu", _FakeMenu)

    item = view._playlist_tree.topLevelItem(1)
    rect = view._playlist_tree.visualItemRect(item)
    view._show_tree_context_menu(rect.center())

    playlist_service.move_playlist_to_folder.assert_not_called()
    qapp.processEvents()
    playlist_service.move_playlist_to_folder.assert_called_once_with(2, 10)
