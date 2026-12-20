"""
Online music detail view.
Shows details for artist, album, or playlist.
"""

import logging
import re
import html
from typing import Optional, List, Dict, Any

from PySide6.QtCore import Qt, Signal, QThread, QRect, QTimer, QUrl
from PySide6.QtGui import QColor, QPixmap, QPainter, QFont, QDesktopServices
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
    QComboBox,
    QStackedWidget,
    QDialog,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QFrame,
    QMenu,
)
from shiboken6 import isValid

from .i18n import t
from .models import OnlineTrack, OnlineAlbum, OnlineSinger, AlbumInfo
from .runtime_bridge import (
    IconName,
    add_track_ids_to_playlist,
    bootstrap,
    create_online_download_service,
    create_online_music_service,
    current_theme,
    event_bus,
    format_duration,
    get_icon,
    get_qss,
    image_cache_get,
    image_cache_set,
    register_themed_widget,
    show_cover_preview,
    show_information,
    show_warning,
)

logger = logging.getLogger(__name__)
_QQ_PREVIEW_SIZE_PATTERN = re.compile(r"R\d+x\d+")


class DetailWorker(QThread):
    """Background worker for loading detail data."""

    detail_loaded = Signal(str, object, int)  # (type, data, request_id)

    def __init__(self, service: Any, detail_type: str, mid: str,
                 page: int = 1, page_size: int = 30, order: int = 1,
                 request_id: int = 0):
        super().__init__()
        self._service = service
        self._detail_type = detail_type
        self._mid = mid
        self._page = page
        self._page_size = page_size
        self._order = order
        self._request_id = request_id

    def run(self):
        try:
            if self._detail_type == "artist":
                data = self._service.get_artist_detail(
                    self._mid,
                    page=self._page,
                    page_size=self._page_size,
                    order=self._order,
                )
            elif self._detail_type == "album":
                data = self._service.get_album_detail(self._mid, page=self._page, page_size=self._page_size)
            elif self._detail_type == "playlist":
                data = self._service.get_playlist_detail(self._mid, page=self._page, page_size=self._page_size)
            else:
                data = None

            self.detail_loaded.emit(self._detail_type, data, self._request_id)
        except Exception as e:
            logger.error(f"Failed to load detail: {e}")
            self.detail_loaded.emit(self._detail_type, None, self._request_id)


class CommentsWorker(QThread):
    comments_loaded = Signal(object)

    def __init__(self, service: Any, song_id: int | str, page: int, parent=None):
        super().__init__(parent)
        self._service = service
        self._song_id = song_id
        self._page = page

    def run(self):
        try:
            self.comments_loaded.emit(
                self._service.get_song_comments(self._song_id, page=self._page, page_size=20)
            )
        except Exception as exc:
            logger.warning("Failed to load QQ Music comments: %s", exc)
            self.comments_loaded.emit({})


class QQMusicCommentsDialog(QDialog):
    """Small paginated dialog for QQ Music song comments."""

    def __init__(self, service: Any, track: OnlineTrack, parent=None):
        super().__init__(parent)
        self._service = service
        self._track = track
        self._page = 1
        self._total = 0
        self._worker: Optional[CommentsWorker] = None
        self._pending_result = None
        self._has_next_page = False
        self.setWindowTitle(f"{t('comments')} · {track.title}")
        self.resize(620, 460)

        layout = QVBoxLayout(self)
        self._list = QListWidget()
        self._list.setWordWrap(True)
        layout.addWidget(self._list)

        controls = QHBoxLayout()
        self._prev_btn = QPushButton(t("previous_page"))
        self._prev_btn.clicked.connect(self._previous_page)
        self._next_btn = QPushButton(t("next_page"))
        self._next_btn.clicked.connect(self._next_page)
        self._page_label = QLabel("1")
        controls.addWidget(self._prev_btn)
        controls.addWidget(self._page_label)
        controls.addWidget(self._next_btn)
        controls.addStretch()
        close_btn = QPushButton(t("close"))
        close_btn.clicked.connect(self.close)
        controls.addWidget(close_btn)
        layout.addLayout(controls)
        self._load_page()

    def _load_page(self):
        if self._worker is not None:
            return
        self._list.clear()
        self._list.addItem(t("loading"))
        self._prev_btn.setEnabled(False)
        self._next_btn.setEnabled(False)
        self._worker = CommentsWorker(self._service, self._track.id, self._page, self)
        self._worker.comments_loaded.connect(self._on_comments_loaded)
        self._worker.finished.connect(self._on_worker_finished)
        self._worker.start()

    def _on_comments_loaded(self, payload: object):
        data = payload if isinstance(payload, dict) else {}
        comments = data.get("comments", [])
        self._total = int(data.get("total", 0) or 0)
        self._list.clear()
        if not comments:
            self._list.addItem(t("no_comments"))
        for comment in comments:
            user = comment.get("user", t("unknown"))
            likes = comment.get("likes", 0)
            text = comment.get("text", "")
            self._list.addItem(QListWidgetItem(f"{user} · ♥ {likes}\n{text}"))
        self._page_label.setText(str(self._page))
        self._has_next_page = bool(comments) and self._page * 20 < self._total

    def _on_worker_finished(self):
        worker = self._worker
        self._worker = None
        worker.deleteLater()
        if self._pending_result is not None:
            super().done(self._pending_result)
            return
        self._prev_btn.setEnabled(self._page > 1)
        self._next_btn.setEnabled(self._has_next_page)

    def done(self, result):
        if self._worker is not None:
            self._pending_result = result
            return
        super().done(result)

    def closeEvent(self, event):
        if self._worker is not None:
            self._pending_result = QDialog.Rejected
            event.ignore()
            return
        super().closeEvent(event)

    def _previous_page(self):
        if self._worker is None and self._page > 1:
            self._page -= 1
            self._load_page()

    def _next_page(self):
        if self._worker is not None or not self._has_next_page:
            return
        self._page += 1
        self._load_page()


class AlbumListWorker(QThread):
    """Background worker for loading artist albums."""

    albums_loaded = Signal(list, int, int)  # (albums list, total count, request_id)

    def __init__(self, service: Any, singer_mid: str, number: int = 10, begin: int = 0,
                 request_id: int = 0):
        super().__init__()
        self._service = service
        self._singer_mid = singer_mid
        self._number = number
        self._begin = begin
        self._request_id = request_id

    def run(self):
        try:
            result = self._service.get_artist_albums(self._singer_mid, number=self._number, begin=self._begin)
            albums = result.get('albums', [])
            total = result.get('total', 0)
            self.albums_loaded.emit(albums, total, self._request_id)
        except Exception as e:
            logger.error(f"Failed to load artist albums: {e}", exc_info=True)
            self.albums_loaded.emit([], 0, self._request_id)


class AlbumCoverLoader(QThread):
    """Background worker for loading album cover images with disk caching."""

    cover_loaded = Signal(QPixmap)

    def __init__(self, url: str, size: int):
        super().__init__()
        self._url = url
        self._size = size

    def run(self):
        try:
            import requests

            # Check disk cache first
            image_data = image_cache_get(self._url)
            if not image_data:
                # Download from network
                response = requests.get(self._url, timeout=10)
                response.raise_for_status()
                image_data = response.content
                # Save to cache
                image_cache_set(self._url, image_data)

            pixmap = QPixmap()
            if pixmap.loadFromData(image_data):
                scaled = pixmap.scaled(
                    self._size, self._size,
                    Qt.KeepAspectRatioByExpanding,
                    Qt.SmoothTransformation
                )
                try:
                    self.cover_loaded.emit(scaled)
                except RuntimeError:
                    pass  # Target widget already deleted
        except Exception as e:
            logger.debug(f"Error loading album cover: {e}")


class AllTracksWorker(QThread):
    """Background worker for fetching all tracks from all pages."""

    all_tracks_loaded = Signal(list)  # List of OnlineTrack

    def __init__(self, service: Any, detail_type: str, mid: str,
                 total_songs: int, page_size: int = 30, order: int = 1):
        super().__init__()
        self._service = service
        self._detail_type = detail_type
        self._mid = mid
        self._total_songs = total_songs
        self._page_size = page_size
        self._order = order

    def run(self):
        """Fetch all tracks from all pages."""
        try:
            all_tracks = []
            total_pages = (self._total_songs + self._page_size - 1) // self._page_size

            for page in range(1, total_pages + 1):
                # Get detail for this page
                if self._detail_type == "artist":
                    data = self._service.get_artist_detail(
                        self._mid,
                        page=page,
                        page_size=self._page_size,
                        order=self._order,
                    )
                elif self._detail_type == "album":
                    data = self._service.get_album_detail(self._mid, page=page, page_size=self._page_size)
                elif self._detail_type == "playlist":
                    data = self._service.get_playlist_detail(self._mid, page=page, page_size=self._page_size)
                else:
                    break

                if not data:
                    break

                # Parse songs
                songs = data.get("songs", [])
                if not songs:
                    break

                # Parse tracks
                tracks = self._parse_songs(songs)
                all_tracks.extend(tracks)

            self.all_tracks_loaded.emit(all_tracks)
        except Exception as e:
            logger.error(f"Failed to fetch all tracks: {e}", exc_info=True)
            self.all_tracks_loaded.emit([])

    def _parse_songs(self, songs: List[Dict]) -> List[OnlineTrack]:
        """Parse song data into OnlineTrack objects."""
        tracks = []
        for song in songs:
            try:
                # Parse singers
                singers_data = song.get("singer", [])
                singers = [OnlineSinger(
                        mid=s.get("mid", ""),
                        name=s.get("name", "")
                    ) for s in singers_data]

                # Parse album
                album_data = song.get("album", {})
                album = None
                if album_data or song.get("albummid"):
                    album = AlbumInfo(
                        mid=album_data.get("mid", song.get("albummid", "")),
                        name=album_data.get("name", song.get("albumname", "")),
                    )

                # Create track
                track = OnlineTrack(
                    mid=song.get("mid", ""),
                    id=song.get("id"),
                    title=song.get("title", song.get("name", "")),
                    singer=singers,
                    album=album,
                    duration=song.get("interval", song.get("duration", 0)),
                    pay_play=song.get("pay_play", 0),
                    mv_id=str(
                        (song.get("mv") or {}).get("vid", "")
                        if isinstance(song.get("mv"), dict)
                        else song.get("mv_id", song.get("vid", ""))
                    ),
                )
                tracks.append(track)
            except Exception as e:
                logger.debug(f"Failed to parse song: {e}")
                continue

        return tracks


class OnlineAlbumCard(QWidget):
    """Card widget for displaying online album information."""

    clicked = Signal(object)  # Emits OnlineAlbum object

    COVER_SIZE = 150
    CARD_WIDTH = 150
    CARD_HEIGHT = 200
    BORDER_RADIUS = 8

    def __init__(self, album_data: Dict[str, Any], parent=None):
        super().__init__(parent)
        self._album_data = album_data
        self._album = OnlineAlbum(
            mid=album_data.get("mid", ""),
            name=album_data.get("name", ""),
            singer_mid=album_data.get("singer_mid", ""),
            singer_name=album_data.get("singer_name", ""),
            cover_url=album_data.get("cover_url", ""),
            song_count=album_data.get("song_count", 0),
            publish_date=album_data.get("publish_date", ""),
        )
        self._is_hovering = False
        self._cover_loaded = False

        self._setup_ui()
        self._set_default_cover()
        QTimer.singleShot(10, self._load_cover)

        # Register with theme system
        register_themed_widget(self)

    def _setup_ui(self):
        """Set up the card UI."""
        self.setFixedSize(self.CARD_WIDTH, self.CARD_HEIGHT)
        self.setCursor(Qt.PointingHandCursor)

        # Main layout
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        # Cover container
        self._cover_container = QFrame()
        self._cover_container.setFixedSize(self.COVER_SIZE, self.COVER_SIZE)

        # Pre-computed stylesheets for hover (H-08 optimization)
        theme = current_theme()
        radius = self.BORDER_RADIUS
        self._style_normal = f"QFrame {{ background-color: {theme.background_hover}; border-radius: {radius}px; }}"
        self._style_hover = f"QFrame {{ background-color: {theme.background_hover}; border-radius: {radius}px; border: 2px solid {theme.highlight}; }}"
        self._cover_container.setStyleSheet(self._style_normal)

        # Cover label
        self._cover_label = QLabel(self._cover_container)
        self._cover_label.setFixedSize(self.COVER_SIZE, self.COVER_SIZE)
        self._cover_label.setAlignment(Qt.AlignCenter)

        # Info container
        info_widget = QWidget()
        info_layout = QVBoxLayout(info_widget)
        info_layout.setContentsMargins(4, 0, 4, 0)
        info_layout.setSpacing(2)

        # Album name
        self._name_label = QLabel(self._album.name or "Unknown")
        self._name_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._name_label.setStyleSheet(get_qss("""
            QLabel {
                color: %text%;
                font-size: 12px;
                font-weight: bold;
                background: transparent;
            }
        """))
        self._name_label.setWordWrap(True)
        self._name_label.setMaximumHeight(32)

        info_layout.addWidget(self._name_label)
        info_layout.addStretch()

        layout.addWidget(self._cover_container, 0, Qt.AlignHCenter)
        layout.addWidget(info_widget)

    def _load_cover(self, force: bool = False):
        """Load album cover image asynchronously."""
        if self._cover_loaded and not force:
            return

        cover_url = self._album.cover_url
        if not cover_url:
            return

        # Create a worker thread for loading cover
        self._cover_loader = AlbumCoverLoader(cover_url, self.COVER_SIZE)
        self._cover_loader.cover_loaded.connect(self._on_cover_loaded)
        self._cover_loader.start()

    def _on_cover_loaded(self, pixmap: QPixmap):
        """Handle cover loaded."""
        if not pixmap.isNull():
            self._cover_label.setPixmap(pixmap)
            self._cover_loaded = True

    def _set_default_cover(self):
        """Set default cover when no cover is available."""
        theme = current_theme()

        pixmap = QPixmap(self.COVER_SIZE, self.COVER_SIZE)
        pixmap.fill(QColor(theme.border))

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QColor(theme.text_secondary))
        font = QFont()
        font.setPixelSize(48)
        painter.setFont(font)
        painter.drawText(
            QRect(0, 0, self.COVER_SIZE, self.COVER_SIZE),
            Qt.AlignCenter, "\u266B"
        )
        painter.end()

        self._cover_label.setPixmap(pixmap)

    def enterEvent(self, event):
        """Handle mouse enter for hover effect."""
        self._is_hovering = True
        self._cover_container.setStyleSheet(self._style_hover)
        super().enterEvent(event)

    def leaveEvent(self, event):
        """Handle mouse leave for hover effect."""
        self._is_hovering = False
        self._cover_container.setStyleSheet(self._style_normal)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        """Handle mouse click."""
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self._album)
        super().mousePressEvent(event)

    def get_album(self) -> OnlineAlbum:
        """Get the album object."""
        return self._album

    def refresh_theme(self):
        """Refresh all styles using current theme tokens."""
        theme = current_theme()
        radius = self.BORDER_RADIUS

        # Update pre-computed stylesheets
        self._style_normal = f"QFrame {{ background-color: {theme.background_hover}; border-radius: {radius}px; }}"
        self._style_hover = f"QFrame {{ background-color: {theme.background_hover}; border-radius: {radius}px; border: 2px solid {theme.highlight}; }}"

        # Apply current state
        if self._is_hovering:
            self._cover_container.setStyleSheet(self._style_hover)
        else:
            self._cover_container.setStyleSheet(self._style_normal)

        # Update text labels
        self._name_label.setStyleSheet(get_qss("""
            QLabel {
                color: %text%;
                font-size: 12px;
                font-weight: bold;
                background: transparent;
            }
        """))

        # Update default cover with new theme colors
        self._set_default_cover()


class OnlineDetailView(QWidget):
    """Detail view for artist, album, or playlist."""

    provider_id = "qqmusic"

    back_requested = Signal()
    play_all = Signal(list, int)  # List of OnlineTrack (current page)
    insert_all_to_queue = Signal(list)  # List of OnlineTrack (current page)
    add_all_to_queue = Signal(list)  # List of OnlineTrack (current page)
    play_all_tracks = Signal(list)  # List of OnlineTrack (all tracks)
    insert_all_tracks_to_queue = Signal(list)  # List of OnlineTrack (all tracks)
    add_all_tracks_to_queue = Signal(list)  # List of OnlineTrack (all tracks)
    album_clicked = Signal(object)  # OnlineAlbum
    favorites_collection_changed = Signal(str)  # fav_songs, fav_albums, fav_playlists, followed_singers

    _STYLE_BUTTONS = """
        QPushButton {
            background: %background_alt%;
            color: %text%;
            border: none;
            padding: 4px 16px;
            border-radius: 14px;
            font-size: 12px;
        }
        QPushButton:hover {
            background: %border%;
        }
        QPushButton#primaryBtn {
            background: %highlight%;
            color: %background%;
            font-weight: bold;
        }
        QPushButton#primaryBtn:hover {
            background: %highlight_hover%;
        }
    """
    _STYLE_SORT_COMBO = """
        QComboBox {
            background-color: %background%;
            color: %text%;
            border: 1px solid %border%;
            border-radius: 6px;
            padding: 0 28px 0 10px;
            min-height: 32px;
        }
        QComboBox:hover {
            background-color: %background_hover%;
            border-color: %highlight%;
        }
        QComboBox::drop-down {
            border: none;
            width: 24px;
        }
        QComboBox QAbstractItemView {
            background-color: %background_alt%;
            color: %text%;
            border: 1px solid %border%;
            selection-background-color: %highlight%;
            selection-color: %background%;
        }
    """
    _STYLE_COVER_LABEL = """
        background: %background_alt%;
        border-radius: 8px;
    """
    _STYLE_TYPE_LABEL = "color: %text_secondary%; font-size: 11px;"
    _STYLE_NAME_LABEL = "color: %text%; font-size: 18px; font-weight: bold;"
    _STYLE_SECONDARY_LABEL = "color: %text_secondary%; font-size: 12px;"
    _STYLE_EXTRA_LABEL = "color: %text_secondary%; font-size: 11px;"
    _STYLE_STATS_LABEL = "color: %highlight%; font-size: 12px;"
    _STYLE_DESC_LABEL = "color: %text_secondary%; font-size: 11px;"
    _STYLE_PAGE_LABEL = "color: %text_secondary%; padding: 0 10px;"
    _STYLE_ALBUMS_SECTION = "background-color: %background_alt%;"
    _STYLE_ALBUMS_TITLE = """
        QLabel {
            color: %highlight%;
            font-size: 18px;
            font-weight: bold;
            padding: 4px 0;
        }
    """
    _STYLE_LOAD_MORE_ALBUMS = """
        QPushButton {
            background: transparent;
            color: %highlight%;
            border: 1px solid %highlight%;
            border-radius: 14px;
            padding: 4px 16px;
            font-size: 12px;
        }
        QPushButton:hover {
            background: %highlight%;
            color: %text%;
        }
    """
    _STYLE_SCROLL_AREA = """
        QScrollArea {
            background-color: transparent;
            border: none;
        }
        QScrollBar:horizontal {
            background-color: %background_alt%;
            height: 8px;
            border-radius: 4px;
        }
        QScrollBar::handle:horizontal {
            background-color: %border%;
            border-radius: 4px;
            min-width: 30px;
        }
        QScrollBar::handle:horizontal:hover {
            background-color: %text_secondary%;
        }
        QScrollBar::add-line, QScrollBar::sub-line {
            width: 0px;
        }
    """
    _STYLE_SONGS_TITLE = """
        QLabel {
            color: %highlight%;
            font-size: 18px;
            font-weight: bold;
            padding: 4px 0;
        }
    """
    _STYLE_SONGS_TABLE = """
        QTableWidget#detailSongsTable {
            background-color: %background_alt%;
            border: none;
            border-radius: 8px;
            gridline-color: %background_hover%;
        }
        QTableWidget#detailSongsTable::item {
            padding: 12px 8px;
            color: %text%;
            border: none;
            border-bottom: 1px solid %background_hover%;
        }
        QTableWidget#detailSongsTable::item:alternate {
            background-color: %background_hover%;
        }
        QTableWidget#detailSongsTable::item:!alternate {
            background-color: %background_alt%;
        }
        QTableWidget#detailSongsTable::item:selected {
            background-color: %highlight%;
            color: %background%;
            font-weight: 500;
        }
        QTableWidget#detailSongsTable::item:selected:!alternate {
            background-color: %highlight%;
        }
        QTableWidget#detailSongsTable::item:selected:alternate {
            background-color: %highlight_hover%;
        }
        QTableWidget#detailSongsTable::item:hover {
            background-color: %border%;
        }
        QTableWidget#detailSongsTable::item:selected:hover {
            background-color: %highlight_hover%;
        }
        QTableWidget#detailSongsTable::item:focus {
            outline: none;
            border: none;
        }
        QTableWidget#detailSongsTable:focus {
            outline: none;
            border: none;
        }
        QTableWidget#detailSongsTable QHeaderView::section {
            background-color: %background_hover%;
            color: %highlight%;
            padding: 14px 12px;
            border: none;
            border-bottom: 2px solid %highlight%;
            font-weight: bold;
            font-size: 12px;
        }
        QTableWidget#detailSongsTable QTableCornerButton::section {
            background-color: %background_hover%;
            border: none;
            border-right: 1px solid %border%;
            border-bottom: 2px solid %highlight%;
        }
        QTableWidget#detailSongsTable QScrollBar:vertical {
            background-color: %background_alt%;
            width: 12px;
            border-radius: 6px;
            margin: 0px;
        }
        QTableWidget#detailSongsTable QScrollBar::handle:vertical {
            background-color: %border%;
            border-radius: 6px;
            min-height: 40px;
        }
        QTableWidget#detailSongsTable QScrollBar::handle:vertical:hover {
            background-color: %text_secondary%;
        }
        QTableWidget#detailSongsTable QScrollBar:horizontal {
            background-color: %background_alt%;
            height: 12px;
            border-radius: 6px;
        }
        QTableWidget#detailSongsTable QScrollBar::handle:horizontal {
            background-color: %border%;
            border-radius: 6px;
            min-width: 40px;
        }
        QTableWidget#detailSongsTable QScrollBar::handle:horizontal:hover {
            background-color: %text_secondary%;
        }
        QTableWidget#detailSongsTable QScrollBar::add-line, QScrollBar::sub-line {
            height: 0px;
            width: 0px;
        }
    """
    _STYLE_MENU = """
        QMenu {
            background: %background_hover%;
            color: %text%;
            border: 1px solid %border%;
        }
        QMenu::item:selected {
            background: %highlight%;
            color: %background%;
        }
    """

    def __init__(
            self,
            config_manager=None,
            qqmusic_service=None,
            parent=None
    ):
        super().__init__(parent)

        self._config = config_manager
        self._service = create_online_music_service(
            config_manager=config_manager,
            credential_provider=qqmusic_service
        )
        self._download_service = create_online_download_service(
            config_manager=config_manager,
            credential_provider=qqmusic_service,
            online_music_service=self._service
        )
        self._event_bus = event_bus()

        self._detail_type = ""  # "artist", "album", "playlist"
        self._mid = ""
        self._cover_url = ""  # Store actual cover URL for full-size display
        self._tracks: List[OnlineTrack] = []
        self._detail_worker: Optional[DetailWorker] = None
        self._album_list_worker: Optional[AlbumListWorker] = None
        self._all_tracks_worker: Optional[AllTracksWorker] = None
        self._album_cards: List[OnlineAlbumCard] = []
        self._albums_loaded = 0  # Track how many albums have been loaded
        self._albums_total = 0  # Total album count from API
        self._albums_append = False  # Flag for append mode
        self._is_faved = False
        self._album_request_id = 0
        self._song_order = 1  # 1: popularity, 2: release time
        self._song_version_filter = "all"
        self._detail_view_mode = "table"
        self._raw_tracks: List[OnlineTrack] = []

        # Pagination state
        self._current_page = 1
        self._total_pages = 1
        self._total_songs = 0
        self._page_size = 30  # QQ Music API max per page
        self._full_description = ""  # Full description for dialog
        self._use_tracks_list_view = False  # Use OnlineTracksListView for recommendations

        self._setup_ui()

        # Register with theme system
        register_themed_widget(self)
        self.refresh_theme()

    def _setup_ui(self):
        """Setup UI components."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 10, 20, 10)
        layout.setSpacing(8)

        # Header
        header = self._create_header()
        layout.addWidget(header)

        # Info section
        self._info_section = self._create_info_section()
        layout.addWidget(self._info_section)

        # Albums section (for artist detail)
        self._albums_section = self._create_albums_section()
        layout.addWidget(self._albums_section)

        # Songs section (title + table)
        self._songs_section = self._create_songs_section()
        layout.addWidget(self._songs_section, 1)  # Give stretch priority

    def _create_header(self) -> QWidget:
        """Create header with back button."""
        widget = QWidget()
        widget.setFixedHeight(28)
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)

        # Back button
        self._back_btn = QPushButton("← " + t("back"))
        self._back_btn.setCursor(Qt.PointingHandCursor)
        self._back_btn.clicked.connect(self.back_requested.emit)
        layout.addWidget(self._back_btn)

        layout.addStretch()

        return widget

    def _create_info_section(self) -> QWidget:
        """Create info section."""
        widget = QWidget()
        self._info_layout = QHBoxLayout(widget)
        self._info_layout.setContentsMargins(0, 0, 0, 0)
        self._info_layout.setSpacing(12)

        # Cover/Avatar placeholder - clickable
        self._cover_label = QLabel()
        self._cover_label.setFixedSize(120, 120)
        self._cover_label.setAlignment(Qt.AlignCenter)
        self._cover_label.setCursor(Qt.PointingHandCursor)
        self._cover_label.mousePressEvent = self._on_cover_clicked
        self._info_layout.addWidget(self._cover_label)

        # Info
        info_widget = QWidget()
        info_layout = QVBoxLayout(info_widget)
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setSpacing(2)

        # Type label
        self._type_label = QLabel()
        info_layout.addWidget(self._type_label)

        # Name
        self._name_label = QLabel()
        self._name_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        info_layout.addWidget(self._name_label)

        # Secondary info (artist/creator)
        self._secondary_label = QLabel()
        self._secondary_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        info_layout.addWidget(self._secondary_label)

        # Extra info row (company, genre, language, etc.)
        self._extra_label = QLabel()
        self._extra_label.setWordWrap(True)
        self._extra_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        info_layout.addWidget(self._extra_label)

        # Stats
        self._stats_label = QLabel()
        info_layout.addWidget(self._stats_label)

        self._similar_label = QLabel()
        self._similar_label.setWordWrap(True)
        self._similar_label.setTextFormat(Qt.RichText)
        self._similar_label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self._similar_label.setOpenExternalLinks(False)
        self._similar_label.linkActivated.connect(self._on_similar_singer_activated)
        info_layout.addWidget(self._similar_label)

        # Follow button (for artist detail)
        self._follow_btn = QPushButton(t("follow"))
        self._follow_btn.setFixedHeight(28)
        self._follow_btn.setFixedWidth(160)
        self._follow_btn.setCursor(Qt.PointingHandCursor)
        self._follow_btn.hide()
        self._follow_btn.clicked.connect(self._on_follow_clicked)
        info_layout.addWidget(self._follow_btn)

        self._is_followed = False
        self._similar_singers = []

        # Favorite button (for album/playlist detail)
        self._fav_btn = QPushButton(t("add_to_qq_favorites"))
        self._fav_btn.setFixedHeight(28)
        self._fav_btn.setFixedWidth(160)
        self._fav_btn.setCursor(Qt.PointingHandCursor)
        self._fav_btn.hide()
        self._fav_btn.clicked.connect(self._on_fav_clicked)
        info_layout.addWidget(self._fav_btn)

        self._is_faved = False

        # Description (truncated, click to show full)
        self._desc_label = QLabel()
        self._desc_label.setWordWrap(True)
        self._desc_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self._desc_label.mousePressEvent = self._on_desc_clicked
        info_layout.addWidget(self._desc_label)

        info_layout.addStretch()
        self._info_layout.addWidget(info_widget, 1)

        return widget

    def _create_actions(self) -> QWidget:
        """Create action buttons."""
        widget = QWidget()
        widget.setFixedHeight(32)
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # 立即播放 (current page)
        self._play_btn = QPushButton(t("play_now"))
        self._play_btn.setObjectName("primaryBtn")
        self._play_btn.setCursor(Qt.PointingHandCursor)
        self._play_btn.setFixedHeight(28)
        self._play_btn.clicked.connect(self._on_play_current)
        layout.addWidget(self._play_btn)

        # 插入到队列 (current page)
        self._insert_queue_btn = QPushButton(t("insert_to_queue"))
        self._insert_queue_btn.setCursor(Qt.PointingHandCursor)
        self._insert_queue_btn.setFixedHeight(28)
        self._insert_queue_btn.clicked.connect(self._on_insert_current_to_queue)
        layout.addWidget(self._insert_queue_btn)

        # 添加到队列 (current page)
        self._add_queue_btn = QPushButton(t("add_to_queue"))
        self._add_queue_btn.setCursor(Qt.PointingHandCursor)
        self._add_queue_btn.setFixedHeight(28)
        self._add_queue_btn.clicked.connect(self._on_add_current_to_queue)
        layout.addWidget(self._add_queue_btn)

        # 播放全部 (all pages)
        self._play_all_btn = QPushButton(t("play_all"))
        self._play_all_btn.setCursor(Qt.PointingHandCursor)
        self._play_all_btn.setFixedHeight(28)
        self._play_all_btn.clicked.connect(self._on_play_all)
        layout.addWidget(self._play_all_btn)

        # 全部插入队列 (all pages)
        self._insert_all_queue_btn = QPushButton(t("insert_all_to_queue"))
        self._insert_all_queue_btn.setCursor(Qt.PointingHandCursor)
        self._insert_all_queue_btn.setFixedHeight(28)
        self._insert_all_queue_btn.clicked.connect(self._on_insert_all_to_queue)
        layout.addWidget(self._insert_all_queue_btn)

        # 全部加到队列 (all pages)
        self._add_all_queue_btn = QPushButton(t("add_all_to_queue"))
        self._add_all_queue_btn.setCursor(Qt.PointingHandCursor)
        self._add_all_queue_btn.setFixedHeight(28)
        self._add_all_queue_btn.clicked.connect(self._on_add_all_to_queue)
        layout.addWidget(self._add_all_queue_btn)

        # Create a local playlist from all songs on the current artist/playlist page.
        self._create_playlist_btn = QPushButton(t("create_playlist"))
        self._create_playlist_btn.setCursor(Qt.PointingHandCursor)
        self._create_playlist_btn.setFixedHeight(28)
        self._create_playlist_btn.clicked.connect(self._on_create_playlist_clicked)
        self._create_playlist_btn.hide()
        layout.addWidget(self._create_playlist_btn)

        layout.addStretch()

        return widget

    def _create_pagination(self) -> QWidget:
        """Create pagination widget."""
        widget = QWidget()
        widget.setFixedHeight(32)
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)

        # Previous button
        self._prev_page_btn = QPushButton("← " + t("previous_page"))
        self._prev_page_btn.setFixedHeight(28)
        self._prev_page_btn.setCursor(Qt.PointingHandCursor)
        self._prev_page_btn.clicked.connect(self._on_prev_page)
        layout.addWidget(self._prev_page_btn)

        # Page label
        self._page_label = QLabel("1 / 1")
        layout.addWidget(self._page_label)

        # Next button
        self._next_page_btn = QPushButton(t("next_page") + " →")
        self._next_page_btn.setFixedHeight(28)
        self._next_page_btn.setCursor(Qt.PointingHandCursor)
        self._next_page_btn.clicked.connect(self._on_next_page)
        layout.addWidget(self._next_page_btn)

        layout.addStretch()

        # Initially hidden
        widget.hide()

        return widget

    def _create_albums_section(self) -> QWidget:
        """Create albums grid section for artist detail."""
        section = QWidget()
        section_layout = QVBoxLayout(section)
        section_layout.setContentsMargins(0, 8, 0, 8)
        section_layout.setSpacing(12)

        # Header with title and load more button
        header_widget = QWidget()
        header_layout = QHBoxLayout(header_widget)
        header_layout.setContentsMargins(0, 0, 0, 0)

        # Section title
        self._albums_title_label = QLabel(t("albums"))
        header_layout.addWidget(self._albums_title_label)

        header_layout.addStretch()

        # Load more button
        self._load_more_albums_btn = QPushButton(t("load_more"))
        self._load_more_albums_btn.setCursor(Qt.PointingHandCursor)
        self._load_more_albums_btn.setFixedHeight(28)
        self._load_more_albums_btn.clicked.connect(self._on_load_more_albums)
        header_layout.addWidget(self._load_more_albums_btn)

        section_layout.addWidget(header_widget)

        # Albums container with horizontal scroll area
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(False)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll_area.setFixedHeight(210)

        # Albums container
        self._albums_container = QWidget()
        self._albums_container.setMinimumHeight(200)
        self._albums_layout = QHBoxLayout(self._albums_container)
        self._albums_layout.setContentsMargins(0, 0, 0, 0)
        self._albums_layout.setSpacing(16)
        self._albums_layout.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        scroll_area.setWidget(self._albums_container)
        section_layout.addWidget(scroll_area)

        # Initially hidden
        section.hide()

        return section

    def _create_songs_section(self) -> QWidget:
        """Create songs section with title, table (for playlist) and list view (for album)."""
        section = QWidget()
        section_layout = QVBoxLayout(section)
        section_layout.setContentsMargins(0, 0, 0, 0)
        section_layout.setSpacing(8)

        # Section title and artist-only sort selector
        songs_header = QWidget()
        songs_header_layout = QHBoxLayout(songs_header)
        songs_header_layout.setContentsMargins(0, 0, 0, 0)
        self._songs_title_label = QLabel(t("songs"))
        songs_header_layout.addWidget(self._songs_title_label)
        songs_header_layout.addStretch()

        self._song_sort_combo = QComboBox()
        self._song_sort_combo.addItem(t("sort_by_popularity"), 1)
        self._song_sort_combo.addItem(t("sort_by_time"), 2)
        # The shared QComboBox style has a 32px minimum height. A shorter
        # fixed height clips the bottom border on some platforms.
        self._song_sort_combo.setFixedHeight(34)
        self._song_sort_combo.currentIndexChanged.connect(self._on_song_sort_changed)
        self._song_sort_combo.hide()
        songs_header_layout.addWidget(self._song_sort_combo)

        self._song_version_combo = QComboBox()
        self._song_version_combo.addItem(t("all_versions"), "all")
        self._song_version_combo.addItem(t("official_versions"), "official")
        self._song_version_combo.addItem(t("instrumental_versions"), "instrumental")
        self._song_version_combo.addItem(t("live_versions"), "live")
        self._song_version_combo.setFixedHeight(34)
        self._song_version_combo.currentIndexChanged.connect(self._on_song_version_filter_changed)
        self._song_version_combo.hide()
        songs_header_layout.addWidget(self._song_version_combo)
        self._detail_view_toggle_btn = QPushButton()
        self._detail_view_toggle_btn.setFixedSize(32, 32)
        self._detail_view_toggle_btn.setToolTip(t("toggle_view"))
        self._detail_view_toggle_btn.setCursor(Qt.PointingHandCursor)
        self._detail_view_toggle_btn.clicked.connect(self._toggle_detail_view_mode)
        self._detail_view_toggle_btn.hide()
        songs_header_layout.addWidget(self._detail_view_toggle_btn)
        section_layout.addWidget(songs_header)

        # Actions
        actions = self._create_actions()
        section_layout.addWidget(actions)

        # Pagination
        self._pagination_widget = self._create_pagination()
        section_layout.addWidget(self._pagination_widget)

        # Songs table and list (for playlist / artist)
        self._songs_table = self._create_songs_table()
        self._songs_stack = QStackedWidget()
        self._songs_stack.addWidget(self._songs_table)

        # Online tracks list view (for album)
        from .online_tracks_list_view import OnlineTracksListView
        self._tracks_list_view = OnlineTracksListView()
        self._tracks_list_view.track_activated.connect(self._on_track_activated)
        self._tracks_list_view.play_requested.connect(self._on_list_play_requested)
        self._tracks_list_view.insert_to_queue_requested.connect(self._on_list_insert_to_queue)
        self._tracks_list_view.add_to_queue_requested.connect(self._on_list_add_to_queue)
        self._tracks_list_view.add_to_playlist_requested.connect(self._on_list_add_to_playlist)
        self._tracks_list_view.favorites_toggle_requested.connect(self._on_list_favorites_toggle)
        self._tracks_list_view.qq_fav_toggle_requested.connect(self._on_list_qq_fav_toggle)
        self._tracks_list_view.download_requested.connect(self._on_list_download_requested)
        self._songs_stack.addWidget(self._tracks_list_view)
        section_layout.addWidget(self._songs_stack, 1)
        self._load_detail_view_mode()

        return section

    def _create_songs_table(self) -> QTableWidget:
        """Create songs table."""
        table = QTableWidget()
        table.setObjectName("detailSongsTable")
        table.setColumnCount(6)
        table.setHorizontalHeaderLabels([
            "#", t("title"), t("artist"), t("album"), t("duration"), "VIP"
        ])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Fixed)
        table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Fixed)
        table.setColumnWidth(0, 50)
        table.setColumnWidth(4, 80)
        table.setColumnWidth(5, 56)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.doubleClicked.connect(self._on_track_double_clicked)
        table.setContextMenuPolicy(Qt.CustomContextMenu)
        table.customContextMenuRequested.connect(self._show_track_context_menu)

        return table

    def refresh_theme(self):
        """Refresh all styles using current theme tokens."""
        qss = get_qss
        # Main button styles
        self.setStyleSheet(qss(self._STYLE_BUTTONS))

        # Info section labels
        self._cover_label.setStyleSheet(qss(self._STYLE_COVER_LABEL))
        self._type_label.setStyleSheet(qss(self._STYLE_TYPE_LABEL))
        self._name_label.setStyleSheet(qss(self._STYLE_NAME_LABEL))
        self._secondary_label.setStyleSheet(qss(self._STYLE_SECONDARY_LABEL))
        self._extra_label.setStyleSheet(qss(self._STYLE_EXTRA_LABEL))
        self._stats_label.setStyleSheet(qss(self._STYLE_STATS_LABEL))
        self._similar_label.setStyleSheet(qss(self._STYLE_EXTRA_LABEL))
        self._desc_label.setStyleSheet(qss(self._STYLE_DESC_LABEL))

        # Follow button
        self._update_follow_btn_style()
        # Favorite button
        self._update_fav_btn_style()

        # Page label
        self._page_label.setStyleSheet(qss(self._STYLE_PAGE_LABEL))

        # Albums section
        self._albums_section.setStyleSheet(qss(self._STYLE_ALBUMS_SECTION))
        self._albums_title_label.setStyleSheet(qss(self._STYLE_ALBUMS_TITLE))
        self._load_more_albums_btn.setStyleSheet(qss(self._STYLE_LOAD_MORE_ALBUMS))

        # Scroll area in albums section
        scroll_area = self._albums_section.findChild(QScrollArea)
        if scroll_area:
            scroll_area.setStyleSheet(qss(self._STYLE_SCROLL_AREA))

        # Albums container
        if hasattr(self, '_albums_container'):
            self._albums_container.setStyleSheet("background-color: transparent;")

        # Songs section
        self._songs_title_label.setStyleSheet(qss(self._STYLE_SONGS_TITLE))

        if hasattr(self, '_song_sort_combo'):
            self._song_sort_combo.setStyleSheet(qss(self._STYLE_SORT_COMBO))
        if hasattr(self, '_song_version_combo'):
            self._song_version_combo.setStyleSheet(qss(self._STYLE_SORT_COMBO))

        # Songs table
        self._songs_table.setStyleSheet(qss(self._STYLE_SONGS_TABLE))

        # Refresh all album cards
        for card in self._album_cards:
            if hasattr(card, 'refresh_theme'):
                card.refresh_theme()

    def load_artist(self, mid: str, name: str = ""):
        """Load artist detail."""
        self._clear_detail_content()
        self._detail_type = "artist"
        self._tracks = []
        self._total_songs = 0
        self._create_playlist_btn.show()
        self._create_playlist_btn.setEnabled(False)
        self._fan_count = 0
        self._similar_singers = []
        self._similar_label.clear()
        self._use_tracks_list_view = False
        self._mid = mid
        self._current_page = 1  # Reset to first page
        self._total_pages = 1
        self._page_size = 30
        self._song_order = 1
        self._song_version_filter = "all"
        self._raw_tracks = []
        self._song_sort_combo.blockSignals(True)
        self._song_sort_combo.setCurrentIndex(0)
        self._song_sort_combo.blockSignals(False)
        self._song_sort_combo.show()
        self._song_version_combo.blockSignals(True)
        self._song_version_combo.setCurrentIndex(0)
        self._song_version_combo.blockSignals(False)
        self._song_version_combo.show()

        # Set placeholder info
        self._type_label.setText(t("artist"))
        self._name_label.setText(name)
        self._secondary_label.setText("")
        self._extra_label.setText("")
        self._stats_label.setText("")
        self._set_description("")

        # Show albums section for artist
        self._albums_section.show()

        self._is_followed = False
        self._update_social_action_visibility()
        self._update_follow_btn_style()

        # Note: Follow status will be fetched together with detail in batch request
        # No need to call _query_follow_status() separately

        self._load_detail()

    def load_album(self, mid: str, name: str = "", singer_name: str = ""):
        """Load album detail."""
        self._clear_detail_content()
        self._detail_type = "album"
        self._create_playlist_btn.hide()
        self._fan_count = 0
        self._similar_singers = []
        self._similar_label.clear()
        self._use_tracks_list_view = False
        self._mid = mid
        self._current_page = 1  # Reset to first page
        self._total_pages = 1
        self._page_size = 50
        self._song_sort_combo.hide()
        self._song_version_combo.hide()

        # Set placeholder info
        self._type_label.setText(t("album"))
        self._name_label.setText(name)
        self._secondary_label.setText(singer_name)
        self._extra_label.setText("")
        self._stats_label.setText("")
        self._set_description("")

        # Hide albums section for album detail
        self._albums_section.hide()

        self._is_faved = False
        self._update_social_action_visibility()
        self._update_fav_btn_style()

        # Note: Fav status will be fetched together with detail in batch request
        # No need to call _query_fav_status() separately

        self._load_detail()

    def load_playlist(self, playlist_id: str, title: str = "", creator: str = ""):
        """Load playlist detail."""
        self._clear_detail_content()
        self._detail_type = "playlist"
        self._tracks = []
        self._total_songs = 0
        self._create_playlist_btn.setEnabled(False)
        self._create_playlist_btn.setVisible(bool(playlist_id))
        self._fan_count = 0
        self._similar_singers = []
        self._similar_label.clear()
        self._use_tracks_list_view = False
        self._mid = playlist_id
        self._current_page = 1  # Reset to first page
        self._total_pages = 1
        self._page_size = 50
        self._song_sort_combo.hide()
        self._song_version_combo.hide()

        self._is_faved = False
        self._update_social_action_visibility()
        self._update_fav_btn_style()

        # Set placeholder info
        self._type_label.setText(t("playlists"))
        self._name_label.setText(t(title))
        self._secondary_label.setText(creator)
        self._extra_label.setText("")
        self._stats_label.setText("")
        self._set_description("")

        # Hide albums section for playlist detail
        self._albums_section.hide()

        self._load_detail()

    def load_songs_directly(self, songs: List[Dict], title: str = "", cover_url: str = ""):
        """
        Load songs directly without API call.
        Used for displaying recommendation song lists.

        Args:
            songs: List of song dictionaries from API
            title: Title for the song list
            cover_url: Cover URL for the song list
        """
        self._clear_detail_content()
        self._detail_type = "playlist"
        self._create_playlist_btn.hide()
        self._fan_count = 0
        self._similar_singers = []
        self._similar_label.clear()
        self._mid = ""  # No playlist ID for direct songs
        self._current_page = 1
        self._use_tracks_list_view = True  # Use OnlineTracksListView for recommendations
        self._song_sort_combo.hide()
        self._song_version_combo.hide()

        # Hide follow/fav buttons for recommendation song lists
        self._update_social_action_visibility()

        # Set info
        self._type_label.setText(t("playlists"))
        self._name_label.setText(t(title))
        self._secondary_label.setText("")
        self._extra_label.setText("")
        self._stats_label.setText("")
        self._set_description("")

        # Hide albums section
        self._albums_section.hide()

        # Load cover if provided
        if cover_url:
            self._cover_url = cover_url
            self._load_cover(cover_url)

        # Parse and display songs directly
        self._total_songs = len(songs)
        self._page_size = 50
        self._total_pages = 1  # All songs are already loaded
        self._tracks = self._parse_songs(songs)

        # Display stats
        self._stats_label.setText(f"{len(self._tracks)} {t('songs')}")

        # Update pagination controls (disable since all songs are loaded)
        self._update_pagination()

        # Display songs
        self._display_songs(self._tracks)

    def _clear_detail_content(self):
        """Clear content from the previous detail before starting a new request."""
        self._tracks = []
        self._raw_tracks = []
        self._total_songs = 0
        self._total_pages = 1
        self._albums_loaded = 0
        self._albums_total = 0
        self._albums_append = False
        self._album_request_id = getattr(self, "_album_request_id", 0) + 1

        if hasattr(self, "_songs_table"):
            self._songs_table.setRowCount(0)
        if hasattr(self, "_tracks_list_view"):
            self._tracks_list_view.clear()
        if hasattr(self, "_pagination_widget"):
            self._pagination_widget.hide()
        if hasattr(self, "_create_playlist_btn"):
            self._create_playlist_btn.setEnabled(False)
        if hasattr(self, "_load_more_albums_btn"):
            self._load_more_albums_btn.hide()
        if hasattr(self, "_albums_section"):
            self._albums_section.hide()
        if hasattr(self, "_album_cards") and hasattr(self, "_albums_layout"):
            for card in self._album_cards:
                self._albums_layout.removeWidget(card)
                card.deleteLater()
            self._album_cards.clear()

    def _has_qqmusic_credential(self) -> bool:
        """Return whether QQ Music social actions are available."""
        checker = getattr(self._service, "_has_qqmusic_credential", None)
        if callable(checker):
            try:
                return bool(checker())
            except Exception:
                logger.debug("[OnlineDetailView] Failed to query QQ credential status", exc_info=True)
        return False

    def _update_social_action_visibility(self):
        """Show social action buttons only when the user is authenticated."""
        self._follow_btn.hide()
        self._fav_btn.hide()

        if not self._has_qqmusic_credential():
            return

        if self._detail_type == "artist":
            self._follow_btn.show()
        elif self._detail_type in {"album", "playlist"} and self._mid:
            self._fav_btn.show()

    def _load_detail(self):
        """Load detail data."""
        # Increment request ID to invalidate any pending requests
        self._request_id = getattr(self, '_request_id', 0) + 1
        current_request_id = self._request_id

        # Clean up old worker if exists
        if hasattr(self, '_detail_worker') and self._detail_worker:
            if isValid(self._detail_worker) and self._detail_worker.isRunning():
                self._detail_worker.quit()
                self._detail_worker.wait()
            self._detail_worker.deleteLater()

        self._detail_worker = DetailWorker(
            self._service,
            self._detail_type,
            self._mid,
            self._current_page,
            self._page_size,
            order=self._song_order,
            request_id=current_request_id
        )
        self._detail_worker.detail_loaded.connect(self._on_detail_loaded, Qt.QueuedConnection)

        # Clean up worker after thread has fully stopped
        def on_thread_finished():
            if hasattr(self, '_detail_worker') and self._detail_worker:
                self._detail_worker.deleteLater()
                self._detail_worker = None

        self._detail_worker.finished.connect(on_thread_finished)
        self._detail_worker.start()

    def _on_detail_loaded(self, detail_type: str, data: Optional[Dict], request_id: int):
        """Handle detail loaded."""
        # Ignore outdated requests
        if request_id != self._request_id:
            return

        if not data:
            self._clear_detail_content()
            self._name_label.setText(t("detail_not_available"))
            self._secondary_label.setText(t("qqmusic_login_required"))
            return

        try:
            if detail_type == "artist":
                self._display_artist_detail(data)
            elif detail_type == "album":
                self._display_album_detail(data)
            elif detail_type == "playlist":
                self._display_playlist_detail(data)
        except Exception as e:
            logger.error(f"Failed to display detail: {e}", exc_info=True)

    def _set_description(self, text: str):
        """Display truncated description. Click to show full text in dialog."""
        if not text or not text.strip():
            self._full_description = ""
            self._desc_label.setText("")
            self._desc_label.setVisible(False)
            return
        self._full_description = text
        text = text.replace("\n", " ")
        max_len = 100
        if len(text) > max_len:
            self._desc_label.setText(f"{text[:max_len]}...")
        else:
            self._desc_label.setText(text)
        self._desc_label.setVisible(True)

    def _on_desc_clicked(self, event):
        """Show full description in a dialog."""
        if not self._full_description:
            return
        show_information(
            self.window(),
            self._name_label.text() or t("view_details"),
            self._full_description,
        )

    def _display_artist_detail(self, data: Dict):
        """Display artist detail."""
        self._name_label.setText(data.get("name", ""))
        self._secondary_label.setText(data.get("foreign_name", ""))
        self._extra_label.setText(data.get("birthday", ""))
        self._set_description(data.get("desc", ""))

        # Load artist cover
        avatar_url = data.get("avatar", "")
        if avatar_url:
            self._cover_url = avatar_url
            self._load_cover(avatar_url)

        songs = data.get("songs") or []
        albums = data.get("albums") or []
        total = data.get("total", len(songs))
        page_size = data.get("page_size", self._page_size)

        # Update pagination state
        # Only update total_songs on first page (API returns accurate total then)
        if self._current_page == 1:
            self._total_songs = total
            self._page_size = page_size if page_size > 0 else 30
            self._total_pages = (
                                        self._total_songs + self._page_size - 1) // self._page_size if self._total_songs > 0 else 1

        self._raw_tracks = self._parse_songs(songs)
        self._tracks = self._filter_song_versions(self._raw_tracks)
        self._create_playlist_btn.setEnabled(bool(self._tracks))

        if self._current_page == 1:
            self._albums_total = data.get("album_count", 0)
            self._fan_count = int(data.get("fan_count", 0) or 0)
            self._similar_singers = [
                item for item in (data.get("similar_singers") or [])
                if isinstance(item, dict)
                and str(item.get("name") or item.get("singer_name") or item.get("singerName") or "").strip()
            ]
            self._render_similar_singers()
        self._update_artist_stats()

        # Update follow status from batch request response
        if "follow_status" in data:
            self._is_followed = data["follow_status"]
            self._update_follow_btn_style()

        # Update pagination controls
        self._update_pagination()
        self._display_songs(self._tracks)
        # Embedded albums belong to the same detail generation.  Passing the
        # current request ID keeps them from being discarded after navigation
        # invalidated an older album request.
        self._on_albums_loaded(
            albums,
            self._albums_total,
            self._album_request_id,
        )

    def _render_similar_singers(self):
        """Render similar singers as links to their artist detail pages."""
        try:
            theme = current_theme()
        except RuntimeError:
            theme = None
        link_color = getattr(theme, "highlight", "")
        link_style = (
            f' style="color: {html.escape(str(link_color), quote=True)}; '
            'text-decoration: none;"'
            if link_color else ""
        )
        links = []
        for item in getattr(self, "_similar_singers", []):
            mid = str(item.get("mid") or item.get("singer_mid") or item.get("singerMID") or "").strip()
            name = str(item.get("name") or item.get("singer_name") or item.get("singerName") or "").strip()
            if mid and name:
                links.append(f'<a href="singer://{html.escape(mid, quote=True)}"{link_style}>'
                             f"{html.escape(name)}</a>")
            elif name:
                links.append(html.escape(name))
        self._similar_label.setText(
            f"{t('similar_singers')}: {' · '.join(links)}" if links else ""
        )

    def _on_similar_singer_activated(self, link: str):
        """Open a similar singer in the current detail view."""
        prefix = "singer://"
        if not link.startswith(prefix):
            return
        mid = link[len(prefix):].strip()
        for item in getattr(self, "_similar_singers", []):
            item_mid = str(item.get("mid") or item.get("singer_mid") or item.get("singerMID") or "").strip()
            if item_mid == mid:
                name = str(item.get("name") or item.get("singer_name") or item.get("singerName") or "").strip()
                self.load_artist(mid, name)
                return

    def _update_pagination(self):
        """Update pagination controls visibility and state."""
        show_all_actions = self._total_pages > 1
        self._play_all_btn.setVisible(show_all_actions)
        self._insert_all_queue_btn.setVisible(show_all_actions)
        self._add_all_queue_btn.setVisible(show_all_actions)

        # Show pagination for any detail type with multiple pages
        if show_all_actions:
            self._pagination_widget.show()
            self._page_label.setText(f"{self._current_page} / {self._total_pages}")
            self._prev_page_btn.setEnabled(self._current_page > 1)
            self._next_page_btn.setEnabled(self._current_page < self._total_pages)
        else:
            self._pagination_widget.hide()

    def _update_artist_stats(self):
        """Update artist stats label with song and album counts."""
        if self._detail_type != "artist":
            return

        stats_parts = []
        # Song count
        total = self._total_songs
        if total > len(self._tracks):
            stats_parts.append(f"{len(self._tracks)} / {total} {t('songs')}")
        else:
            stats_parts.append(f"{total} {t('songs')}")

        # Album count
        if self._albums_total > 0:
            stats_parts.append(f"{self._albums_total} {t('albums')}")

        fan_count = getattr(self, "_fan_count", 0)
        if fan_count > 0:
            stats_parts.append(f"{fan_count:,} {t('fans')}")

        self._stats_label.setText(" · ".join(stats_parts))

    def _on_prev_page(self):
        """Handle previous page button click."""
        if self._current_page > 1:
            self._current_page -= 1
            self._load_detail()

    def _on_next_page(self):
        """Handle next page button click."""
        if self._current_page < self._total_pages:
            self._current_page += 1
            self._load_detail()

    def _on_song_sort_changed(self, index: int):
        """Reload the artist song list with the selected QQ Music ordering."""
        if self._detail_type != "artist" or not self._mid:
            return
        order = self._song_sort_combo.itemData(index)
        if order not in (1, 2) or order == self._song_order:
            return
        self._song_order = int(order)
        self._current_page = 1
        self._load_detail()

    def _on_song_version_filter_changed(self, index: int):
        """Filter the currently loaded artist page by version type."""
        if self._detail_type != "artist":
            return
        self._song_version_filter = str(self._song_version_combo.itemData(index) or "all")
        self._tracks = self._filter_song_versions(self._raw_tracks)
        self._update_artist_stats()
        self._display_songs(self._tracks)

    def _filter_song_versions(self, tracks: List[OnlineTrack]) -> List[OnlineTrack]:
        """Filter accompaniment and live versions using QQ's title labels."""
        mode = self._song_version_filter
        if mode == "all":
            return list(tracks)

        def is_instrumental(title: str) -> bool:
            lowered = title.casefold()
            return any(token in lowered for token in ("伴奏", "instrumental", "karaoke", "和声"))

        def is_live(title: str) -> bool:
            lowered = title.casefold()
            return any(token in lowered for token in ("live", "现场"))

        if mode == "instrumental":
            return [track for track in tracks if is_instrumental(track.title)]
        if mode == "live":
            return [track for track in tracks if is_live(track.title)]
        return [track for track in tracks if not is_instrumental(track.title) and not is_live(track.title)]

    def _load_cover(self, url: str):
        """Load cover image from URL."""
        from PySide6.QtGui import QPixmap
        from PySide6.QtCore import QThread, Signal
        import requests

        class CoverLoader(QThread):
            loaded = Signal(QPixmap, int)  # (pixmap, request_id)

            def __init__(self, url, request_id=0):
                super().__init__()
                self.url = url
                self._request_id = request_id

            def run(self):
                try:
                    # Check disk cache first
                    image_data = image_cache_get(self.url)
                    if not image_data:
                        response = requests.get(self.url, timeout=10)
                        response.raise_for_status()
                        image_data = response.content
                        image_cache_set(self.url, image_data)
                    pixmap = QPixmap()
                    if pixmap.loadFromData(image_data):
                        self.loaded.emit(pixmap, self._request_id)
                except Exception as e:
                    logger.debug(f"Failed to load cover: {e}")

        # Increment cover request ID
        self._cover_request_id = getattr(self, '_cover_request_id', 0) + 1
        current_request_id = self._cover_request_id

        self._cover_loader = CoverLoader(url, request_id=current_request_id)

        def on_cover_loaded(pixmap, request_id):
            # Ignore outdated requests
            if request_id != self._cover_request_id:
                return
            self._cover_label.setPixmap(
                pixmap.scaled(self._cover_label.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            )

        self._cover_loader.loaded.connect(on_cover_loaded, Qt.QueuedConnection)
        self._cover_loader.start()

    def _on_cover_clicked(self, event):
        """Handle cover click with the shared preview dialog."""
        if not self._cover_url:
            return

        cover_url = self._build_preview_cover_url(self._cover_url)

        self._cover_preview_dialog = show_cover_preview(
            self,
            cover_url,
            title=self._name_label.text() or t("cover"),
        )

    @staticmethod
    def _build_preview_cover_url(cover_url: str) -> str:
        """Upgrade QQ photo_new covers to the 800px preview variant when possible."""
        if "music/photo_new/" not in cover_url:
            return cover_url
        return _QQ_PREVIEW_SIZE_PATTERN.sub("R800x800", cover_url, count=1)

    def _display_album_detail(self, data: Dict):
        """Display album detail."""
        self._name_label.setText(data.get("name", ""))
        self._secondary_label.setText(data.get("singer", ""))

        # Extra info: company, genre, language, publish date
        extra_parts = []
        if data.get("publish_date"):
            extra_parts.append(data.get("publish_date", "")[:10])
        if data.get("company"):
            extra_parts.append(data.get("company", ""))
        if data.get("language"):
            extra_parts.append(data.get("language", ""))
        if data.get("album_type"):
            extra_parts.append(data.get("album_type", ""))
        self._extra_label.setText(" · ".join(extra_parts))

        # Description
        self._set_description(data.get("description", ""))

        # Load album cover
        cover_url = data.get("cover_url", "")
        if not cover_url:
            album_mid = data.get("mid", "")
            if album_mid:
                cover_url = f"https://y.gtimg.cn/music/photo_new/T002R300x300M000{album_mid}.jpg"
        if cover_url:
            self._cover_url = cover_url
            self._load_cover(cover_url)

        songs = data.get("songs", [])
        total = data.get("total", len(songs))
        page_size = data.get("page_size", 50)

        # Update pagination state
        self._total_songs = total
        self._page_size = page_size  # Update page_size from response
        self._total_pages = (total + page_size - 1) // page_size if total > 0 else 1

        self._tracks = self._parse_songs(songs)

        # Display stats
        if total > len(self._tracks):
            self._stats_label.setText(f"{len(self._tracks)} / {total} {t('songs')}")
        else:
            self._stats_label.setText(f"{len(self._tracks)} {t('songs')}")

        # Update fav status from batch request response
        if "fav_status" in data:
            self._is_faved = data["fav_status"]
            logger.info(f"[OnlineDetailView] Album fav status from batch request: {self._is_faved}")
            self._update_fav_btn_style()

        # Update pagination controls
        self._update_pagination()
        self._display_songs(self._tracks)

    def _display_playlist_detail(self, data: Dict):
        """Display playlist detail."""
        self._name_label.setText(data.get("name", ""))
        self._secondary_label.setText(data.get("creator", ""))
        self._extra_label.setText("")

        # Description
        self._set_description(data.get("description", ""))

        # Load playlist cover
        cover_url = data.get("cover_url", "") or data.get("cover", "")
        if cover_url:
            self._cover_url = cover_url
            self._load_cover(cover_url)

        songs = data.get("songs", [])
        total = data.get("total", len(songs))
        page_size = data.get("page_size", 50)

        # Update pagination state
        self._total_songs = total
        self._page_size = page_size  # Update page_size from response
        self._total_pages = (total + page_size - 1) // page_size if total > 0 else 1

        self._tracks = self._parse_songs(songs)
        self._create_playlist_btn.setEnabled(bool(self._tracks))

        # Display stats
        if total > len(self._tracks):
            self._stats_label.setText(f"{len(self._tracks)} / {total} {t('songs')}")
        else:
            self._stats_label.setText(f"{len(self._tracks)} {t('songs')}")

        # Update fav status from batch request response
        if "fav_status" in data:
            self._is_faved = data["fav_status"]
            logger.info(f"[OnlineDetailView] Playlist fav status from batch request: {self._is_faved}")
            self._update_fav_btn_style()

        # Update pagination controls
        self._update_pagination()
        self._display_songs(self._tracks)

    def _parse_songs(self, songs: List[Dict]) -> List[OnlineTrack]:
        """Parse songs from API response."""
        from .models import OnlineSinger, AlbumInfo

        tracks = []
        for song in songs:
            # Parse singers - handle different formats
            singers = []
            singer_data = song.get("singer", [])
            if isinstance(singer_data, list):
                for s in singer_data:
                    if isinstance(s, dict):
                        singers.append(OnlineSinger(
                            mid=s.get("mid", ""),
                            name=s.get("name", "")
                        ))
                    elif isinstance(s, str):
                        singers.append(OnlineSinger(mid="", name=s))
            elif isinstance(singer_data, dict):
                singers.append(OnlineSinger(
                    mid=singer_data.get("mid", ""),
                    name=singer_data.get("name", "")
                ))
            elif isinstance(singer_data, str):
                singers.append(OnlineSinger(mid="", name=singer_data))

            # Parse album - handle different formats
            album_data = song.get("album")
            if isinstance(album_data, dict):
                album = AlbumInfo(
                    mid=album_data.get("mid", song.get("albummid", song.get("albumMid", song.get("album_mid", "")))),
                    name=album_data.get("name", song.get("albumname", song.get("albumName", "")))
                )
            elif isinstance(album_data, str):
                album = AlbumInfo(
                    mid=song.get("albummid", song.get("albumMid", song.get("album_mid", ""))),
                    name=album_data or song.get("albumname", song.get("albumName", "")),
                )
            else:
                album = AlbumInfo(
                    mid=song.get("albummid", song.get("albumMid", song.get("album_mid", ""))),
                    name=song.get("albumname", song.get("albumName", ""))
                )

            track = OnlineTrack(
                mid=song.get("mid", song.get("songmid", song.get("songMid", ""))),
                id=song.get("id", song.get("songid", song.get("songId"))),
                    title=song.get("title", song.get("name", song.get("songname", song.get("songName", "")))),
                singer=singers,
                album=album,
                    duration=song.get("interval", song.get("duration", 0)),
                    pay_play=self._song_pay_play(song),
                    mv_id=str(
                        (song.get("mv") or {}).get("vid", "")
                        if isinstance(song.get("mv"), dict)
                        else song.get("mv_id", song.get("vid", ""))
                    )
            )
            tracks.append(track)

        return tracks

    @staticmethod
    def _song_pay_play(song: Dict[str, Any]) -> int:
        """Read the VIP playback flag from normalized or raw QQ song data."""
        pay = song.get("pay")
        value = pay.get("pay_play", 0) if isinstance(pay, dict) else 0
        value = value or song.get("pay_play", 0)
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    def _display_songs(self, songs: List[OnlineTrack]):
        """Display songs — use list view for album/recommendations, table for playlist/artist."""
        if self._detail_type == "album" or self._use_tracks_list_view:
            if hasattr(self, "_detail_view_toggle_btn"):
                self._detail_view_toggle_btn.hide()
            if hasattr(self, "_songs_stack"):
                self._songs_stack.setCurrentWidget(self._tracks_list_view)
            else:
                self._songs_table.hide()
                self._tracks_list_view.show()
            mids = []
            seen = set()
            for song in songs:
                mid = str(getattr(song, "mid", "") or "").strip()
                if not mid or mid in seen:
                    continue
                seen.add(mid)
                mids.append(mid)
            qq_favorite_mids = set()
            if hasattr(self._service, "get_song_favorite_mids"):
                qq_favorite_mids = self._service.get_song_favorite_mids(mids)
            self._tracks_list_view.load_tracks(songs, qq_favorite_mids=qq_favorite_mids)
        else:
            if hasattr(self, "_detail_view_toggle_btn"):
                self._detail_view_toggle_btn.show()
            if hasattr(self, "_songs_stack"):
                self._songs_stack.setCurrentIndex(0 if self._detail_view_mode == "table" else 1)
            else:
                self._tracks_list_view.hide()
                self._songs_table.show()
            try:
                self._songs_table.setRowCount(len(songs))
                start = (self._current_page - 1) * self._page_size

                for i, song in enumerate(songs):
                    # Index
                    self._songs_table.setItem(i, 0, QTableWidgetItem(str(start + i + 1)))

                    # Title
                    title_item = QTableWidgetItem(song.title)
                    self._songs_table.setItem(i, 1, title_item)

                    # Artist
                    self._songs_table.setItem(i, 2, QTableWidgetItem(song.singer_name))

                    # Album
                    self._songs_table.setItem(i, 3, QTableWidgetItem(song.album_name))

                    # Duration
                    duration_str = format_duration(song.duration) if song.duration else ""
                    self._songs_table.setItem(i, 4, QTableWidgetItem(duration_str))
                    vip_item = QTableWidgetItem("VIP" if song.is_vip else "")
                    vip_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self._songs_table.setItem(i, 5, vip_item)
                self._tracks_list_view.load_tracks(songs)
            except Exception as e:
                logger.error(f"Failed to display songs: {e}", exc_info=True)

    def _load_detail_view_mode(self):
        self._detail_view_mode = (
            self._config.get("view/qqmusic_detail_view_mode", "table") if self._config else "table"
        )
        self._update_detail_view_toggle_icon()

    def _toggle_detail_view_mode(self):
        self._detail_view_mode = "list" if self._detail_view_mode == "table" else "table"
        if self._config:
            self._config.set("view/qqmusic_detail_view_mode", self._detail_view_mode)
        self._update_detail_view_toggle_icon()
        self._songs_stack.setCurrentIndex(0 if self._detail_view_mode == "table" else 1)

    def _update_detail_view_toggle_icon(self):
        theme = current_theme()
        if self._detail_view_mode == "list":
            self._detail_view_toggle_btn.setIcon(get_icon(IconName.GRID, theme.text_secondary))
            self._detail_view_toggle_btn.setToolTip(t("switch_to_table_view"))
        else:
            self._detail_view_toggle_btn.setIcon(get_icon(IconName.LIST, theme.text_secondary))
            self._detail_view_toggle_btn.setToolTip(t("switch_to_list_view"))

    def _load_artist_albums(self, append: bool = False):
        """Load artist albums in background.

        Args:
            append: If True, append to existing albums; otherwise replace
        """
        if self._detail_type != "artist" or not self._mid:
            self._albums_section.hide()
            return

        # Increment request ID to invalidate any pending requests
        self._album_request_id = getattr(self, '_album_request_id', 0) + 1
        current_request_id = self._album_request_id

        begin = self._albums_loaded if append else 0
        number = 10

        # Store append flag for callback
        self._albums_append = append

        # Clean up old worker if exists
        if hasattr(self, '_album_list_worker') and self._album_list_worker:
            if isValid(self._album_list_worker) and self._album_list_worker.isRunning():
                self._album_list_worker.quit()
                self._album_list_worker.wait()
            self._album_list_worker.deleteLater()

        self._album_list_worker = AlbumListWorker(self._service, self._mid, number=number, begin=begin,
                                                  request_id=current_request_id)
        self._album_list_worker.albums_loaded.connect(self._on_albums_loaded, Qt.QueuedConnection)

        # Clean up worker after thread has fully stopped
        def on_thread_finished():
            if hasattr(self, '_album_list_worker') and self._album_list_worker:
                self._album_list_worker.deleteLater()
                self._album_list_worker = None

        self._album_list_worker.finished.connect(on_thread_finished)
        self._album_list_worker.start()

    def _on_albums_loaded(self, albums: List[Dict[str, Any]], total: int = 0, request_id: int = 0):
        """Handle artist albums loaded.

        Args:
            albums: List of album data
            total: Total album count from API
            request_id: Request ID for validation
        """
        # Ignore outdated requests
        if request_id != self._album_request_id:
            return

        append = getattr(self, '_albums_append', False)

        if not append:
            # Clear existing cards
            for card in self._album_cards:
                self._albums_layout.removeWidget(card)
                card.deleteLater()
            self._album_cards.clear()
            self._albums_loaded = 0
            self._update_artist_stats()

        if not albums:
            if not append:
                self._albums_section.hide()
            self._load_more_albums_btn.hide()
            return

        # Create album cards
        for album_data in albums:
            card = OnlineAlbumCard(album_data)
            card.clicked.connect(self._on_album_card_clicked)
            self._albums_layout.addWidget(card)
            self._album_cards.append(card)

        # Update loaded count - add to existing if appending
        self._albums_loaded += len(albums)

        # Update container width
        total_width = len(self._album_cards) * (OnlineAlbumCard.CARD_WIDTH + 16)
        self._albums_container.setFixedWidth(max(total_width, self.width()))
        self._albums_container.setMinimumHeight(200)

        # Force layout update
        self._albums_layout.update()
        self._albums_container.updateGeometry()

        # Show/hide load more button based on whether there are more albums
        if self._albums_loaded < self._albums_total:
            self._load_more_albums_btn.show()
        else:
            self._load_more_albums_btn.hide()

        self._albums_section.show()
        self._albums_section.raise_()  # Bring to front

    def _on_load_more_albums(self):
        """Handle load more albums button click."""
        self._load_artist_albums(append=True)

    def _on_album_card_clicked(self, album: OnlineAlbum):
        """Handle album card click."""
        self.album_clicked.emit(album)

    def set_followed(self, is_followed: bool):
        """Set follow state and update button."""
        self._is_followed = is_followed
        self._update_follow_btn_style()

    def _update_follow_btn_style(self):
        """Update follow button text and style."""
        if self._is_followed:
            self._follow_btn.setText(t("followed"))
            self._follow_btn.setStyleSheet(get_qss("""
                QPushButton {
                    background: transparent;
                    color: %text_secondary%;
                    border: 1px solid %border%;
                    border-radius: 14px;
                    font-size: 12px;
                    padding: 4px 16px;
                }
                QPushButton:hover {
                    border-color: #ff4444;
                }
            """))
        else:
            self._follow_btn.setText(t("follow"))
            self._follow_btn.setStyleSheet(get_qss("""
                QPushButton {
                    background: %highlight%;
                    color: %background%;
                    border: none;
                    border-radius: 14px;
                    font-size: 12px;
                    font-weight: bold;
                    padding: 4px 16px;
                }
                QPushButton:hover {
                    background: %highlight_hover%;
                }
            """))

    def _on_follow_clicked(self):
        """Handle follow/unfollow button click."""
        if self._detail_type != "artist" or not self._mid:
            return
        if self._is_followed:
            success = self._service.unfollow_singer(self._mid)
        else:
            success = self._service.follow_singer(self._mid)
        if success:
            self._is_followed = not self._is_followed
            self._update_follow_btn_style()
            self._notify_favorites_collection_changed("followed_singers")

    def _update_fav_btn_style(self):
        """Update favorite button text and style for album/playlist."""
        if self._is_faved:
            self._fav_btn.setText(t("remove_from_qq_favorites"))
            self._fav_btn.setStyleSheet(get_qss("""
                QPushButton {
                    background: transparent;
                    color: %text_secondary%;
                    border: 1px solid %border%;
                    border-radius: 14px;
                    font-size: 12px;
                    padding: 4px 16px;
                }
                QPushButton:hover {
                    border-color: #ff4444;
                }
            """))
        else:
            self._fav_btn.setText(t("add_to_qq_favorites"))
            self._fav_btn.setStyleSheet(get_qss("""
                QPushButton {
                    background: %highlight%;
                    color: %background%;
                    border: none;
                    border-radius: 14px;
                    font-size: 12px;
                    font-weight: bold;
                    padding: 4px 16px;
                }
                QPushButton:hover {
                    background: %highlight_hover%;
                }
            """))

    def _on_fav_clicked(self):
        """Handle favorite/unfavorite button click for album/playlist."""
        if not self._mid:
            return
        if self._detail_type == "album":
            if self._is_faved:
                success = self._service.unfav_album(self._mid)
            else:
                success = self._service.fav_album(self._mid)
        elif self._detail_type == "playlist":
            playlist_id = int(self._mid) if self._mid.isdigit() else self._mid
            if self._is_faved:
                success = self._service.unfav_playlist(playlist_id)
            else:
                success = self._service.fav_playlist(playlist_id)
        else:
            return
        if success:
            self._is_faved = not self._is_faved
            self._update_fav_btn_style()
            if self._detail_type == "album":
                self._notify_favorites_collection_changed("fav_albums")
            elif self._detail_type == "playlist":
                self._notify_favorites_collection_changed("fav_playlists")

    def _on_play_current(self):
        """Play current page tracks."""
        if self._tracks:
            self.play_all.emit(self._tracks, 0)

    def _on_insert_current_to_queue(self):
        """Insert current page tracks to queue."""
        if self._tracks:
            self.insert_all_to_queue.emit(self._tracks)

    def _on_add_current_to_queue(self):
        """Add current page tracks to queue."""
        if self._tracks:
            self.add_all_to_queue.emit(self._tracks)

    def _on_play_all(self):
        """Play all tracks (from all pages)."""
        if self._total_songs <= len(self._tracks):
            # All tracks already loaded
            self.play_all_tracks.emit(self._tracks)
        else:
            # Need to fetch all tracks
            self._fetch_all_tracks(callback=lambda tracks: self.play_all_tracks.emit(tracks))

    def _on_insert_all_to_queue(self):
        """Insert all tracks to queue (from all pages)."""
        if self._total_songs <= len(self._tracks):
            # All tracks already loaded
            self.insert_all_tracks_to_queue.emit(self._tracks)
        else:
            # Need to fetch all tracks
            self._fetch_all_tracks(callback=lambda tracks: self.insert_all_tracks_to_queue.emit(tracks))

    def _on_add_all_to_queue(self):
        """Add all tracks to queue (from all pages)."""
        if self._total_songs <= len(self._tracks):
            # All tracks already loaded
            self.add_all_tracks_to_queue.emit(self._tracks)
        else:
            # Need to fetch all tracks
            self._fetch_all_tracks(callback=lambda tracks: self.add_all_tracks_to_queue.emit(tracks))

    def _on_create_playlist_clicked(self):
        """Create a local playlist from all songs in the current artist/playlist."""
        if self._detail_type not in {"artist", "playlist"} or not self._mid:
            return
        playlist_name = self._name_label.text().strip()
        if not playlist_name:
            return
        self._create_playlist_btn.setEnabled(False)
        if self._total_songs <= len(self._tracks):
            self._create_local_playlist_from_tracks(self._tracks, playlist_name)
            return
        self._fetch_all_tracks(
            callback=lambda tracks, name=playlist_name:
                self._create_local_playlist_from_tracks(tracks, name)
        )

    def _create_local_playlist_from_tracks(self, tracks: List[OnlineTrack], name: str):
        """Persist tracks and create a same-named local playlist."""
        if not tracks:
            show_warning(self, t("create_playlist"), t("no_valid_tracks"))
            self._create_playlist_btn.setEnabled(False)
            return

        current_bootstrap = bootstrap()
        library_service = getattr(current_bootstrap, "library_service", None)
        if library_service is None:
            self._create_playlist_btn.setEnabled(bool(self._tracks))
            return

        track_ids = [
            track_id
            for track in tracks
            if (track_id := self._add_online_track_to_library(track))
        ]
        if not track_ids:
            self._create_playlist_btn.setEnabled(bool(self._tracks))
            show_warning(self, t("create_playlist"), t("no_valid_tracks"))
            return

        playlist_id = library_service.create_playlist(name)
        if not playlist_id:
            self._create_playlist_btn.setEnabled(bool(self._tracks))
            return

        added_count = sum(
            bool(library_service.add_track_to_playlist(playlist_id, track_id))
            for track_id in track_ids
        )
        self._create_playlist_btn.setEnabled(bool(self._tracks))
        show_information(
            self,
            t("success"),
            t("playlist_created_with_tracks").format(name=name, count=added_count),
        )

    def _fetch_all_tracks(self, callback):
        """
        Fetch all tracks from all pages.

        Args:
            callback: Function to call with all tracks when complete
        """
        # Show loading state
        self._play_all_btn.setEnabled(False)
        self._insert_all_queue_btn.setEnabled(False)
        self._add_all_queue_btn.setEnabled(False)
        self._create_playlist_btn.setEnabled(False)
        self._play_all_btn.setText(t("loading"))
        self._insert_all_queue_btn.setText(t("loading"))
        self._add_all_queue_btn.setText(t("loading"))

        # Clean up old worker if exists
        if hasattr(self, '_all_tracks_worker') and self._all_tracks_worker:
            if isValid(self._all_tracks_worker) and self._all_tracks_worker.isRunning():
                self._all_tracks_worker.quit()
                self._all_tracks_worker.wait()
            self._all_tracks_worker.deleteLater()

        # Start background worker to fetch all tracks
        self._all_tracks_worker = AllTracksWorker(
            service=self._service,
            detail_type=self._detail_type,
            mid=self._mid,
            total_songs=self._total_songs,
            page_size=self._page_size,
            order=self._song_order,
        )
        self._all_tracks_worker.all_tracks_loaded.connect(
            lambda tracks: self._on_all_tracks_loaded(tracks, callback)
        )

        # Clean up worker after thread has fully stopped
        def on_thread_finished():
            if hasattr(self, '_all_tracks_worker') and self._all_tracks_worker:
                self._all_tracks_worker.deleteLater()
                self._all_tracks_worker = None

        self._all_tracks_worker.finished.connect(on_thread_finished)
        self._all_tracks_worker.start()

    def _on_all_tracks_loaded(self, tracks, callback):
        """Handle all tracks loaded."""
        # Restore button state
        self._play_all_btn.setEnabled(True)
        self._insert_all_queue_btn.setEnabled(True)
        self._add_all_queue_btn.setEnabled(True)
        self._play_all_btn.setText(t("play_all"))
        self._insert_all_queue_btn.setText(t("insert_all_to_queue"))
        self._add_all_queue_btn.setText(t("add_all_to_queue"))
        self._create_playlist_btn.setEnabled(
            self._detail_type in {"artist", "playlist"} and bool(self._tracks)
        )

        if self._detail_type == "artist":
            tracks = self._filter_song_versions(tracks)

        # Call callback with all tracks
        callback(tracks)

    def _on_track_double_clicked(self, index):
        """Handle track double click on table."""
        row = index.row()
        if 0 <= row < len(self._tracks):
            self._play_track(self._tracks[row])

    def _show_track_context_menu(self, pos):
        """Show context menu for track on table."""
        selected_rows = self._songs_table.selectionModel().selectedRows()
        if not selected_rows:
            return

        selected_tracks = []
        for index in sorted(selected_rows, key=lambda x: x.row()):
            row = index.row()
            if 0 <= row < len(self._tracks):
                selected_tracks.append(self._tracks[row])

        if not selected_tracks:
            return

        is_single = len(selected_tracks) == 1
        track = selected_tracks[0] if is_single else None

        menu = QMenu(self)
        menu.setStyleSheet(get_qss(self._STYLE_MENU))

        play_action = menu.addAction(t("play"))
        insert_action = menu.addAction(t("insert_to_queue"))
        add_action = menu.addAction(t("add_to_queue"))
        menu.addSeparator()
        add_to_favorites_action = menu.addAction(t("add_to_favorites"))
        add_to_playlist_action = menu.addAction(t("add_to_playlist"))
        menu.addSeparator()
        download_action = menu.addAction(t("download"))

        if is_single:
            play_action.triggered.connect(lambda: self._play_track(track))
            insert_action.triggered.connect(lambda: self._insert_track_to_queue(track))
            add_action.triggered.connect(lambda: self._add_track_to_queue(track))
            add_to_favorites_action.triggered.connect(lambda: self._add_track_to_favorites(track))
            add_to_playlist_action.triggered.connect(lambda: self._add_track_to_playlist(track))
            download_action.triggered.connect(lambda: self._download_track(track))
            if track.mv_id:
                menu.addSeparator()
                mv_action = menu.addAction(t("open_mv"))
                mv_action.triggered.connect(lambda: self._open_mv(track))
            if track.id:
                comments_action = menu.addAction(t("comments"))
                comments_action.triggered.connect(lambda: self._show_comments(track))
        else:
            play_action.triggered.connect(lambda: self._play_tracks(selected_tracks))
            insert_action.triggered.connect(lambda: self._insert_tracks_to_queue(selected_tracks))
            add_action.triggered.connect(lambda: self._add_tracks_to_queue(selected_tracks))
            add_to_favorites_action.triggered.connect(lambda: self._add_tracks_to_favorites(selected_tracks))
            add_to_playlist_action.triggered.connect(lambda: self._add_tracks_to_playlist(selected_tracks))
            download_action.triggered.connect(lambda: self._download_tracks(selected_tracks))

        menu.exec(self._songs_table.viewport().mapToGlobal(pos))

    def _open_mv(self, track: OnlineTrack):
        """Open the QQ Music MV page for a track when one is available."""
        if track.mv_id:
            QDesktopServices.openUrl(QUrl(f"https://y.qq.com/n/ryqq/mv/{track.mv_id}"))

    def _show_comments(self, track: OnlineTrack):
        if track.id:
            dialog = QQMusicCommentsDialog(self._service, track, self)
            dialog.exec()

    def _on_track_activated(self, track: OnlineTrack):
        """Handle track double click from list view."""
        self._play_track(track)

    def _on_list_play_requested(self, tracks: list):
        """Handle play requested from list view context menu."""
        if tracks:
            self._play_tracks(tracks)

    def _on_list_insert_to_queue(self, tracks: list):
        """Handle insert to queue from list view context menu."""
        self.insert_all_to_queue.emit(tracks)

    def _on_list_add_to_queue(self, tracks: list):
        """Handle add to queue from list view context menu."""
        self.add_all_to_queue.emit(tracks)

    def _on_list_add_to_playlist(self, tracks: list):
        """Handle add to playlist from list view context menu."""
        self._add_tracks_to_playlist(tracks)

    def _on_list_favorites_toggle(self, tracks: list, all_favorited: bool):
        """Handle favorites toggle from list view context menu."""
        if all_favorited:
            for track in tracks:
                self._remove_track_from_favorites(track)
        else:
            self._add_tracks_to_favorites(tracks)

    def _on_list_qq_fav_toggle(self, tracks: list, all_favorited: bool):
        """Handle QQ Music favorites toggle from list view context menu."""
        changed = False
        for track in tracks:
            if not track.id:
                logger.warning(f"Cannot toggle QQ favorite for track without id: {track.title}")
                continue
            if all_favorited:
                succeeded = bool(self._service.unfav_song(track.id))
                if succeeded and getattr(track, "mid", None):
                    self._tracks_list_view.set_track_qq_favorite(str(track.mid), False)
            else:
                succeeded = bool(self._service.fav_song(track.id))
                if succeeded and getattr(track, "mid", None):
                    self._tracks_list_view.set_track_qq_favorite(str(track.mid), True)
            changed = succeeded or changed
        if changed:
            self._notify_favorites_collection_changed("fav_songs")

    def _notify_favorites_collection_changed(self, collection_type: str):
        """Notify parent views that QQ Music collection data should be reloaded."""
        self.favorites_collection_changed.emit(collection_type)

    def _on_list_download_requested(self, tracks: list):
        """Handle download from list view context menu."""
        for track in tracks:
            self._download_track(track)

    def _play_track(self, track: OnlineTrack):
        """Play a single track."""
        if self._tracks:
            # Find the track index and play all from that track
            try:
                index = self._tracks.index(track)
                self.play_all.emit(self._tracks, index)
            except ValueError:
                logger.warning(f"Track not found in list: {track.title}")

    def _add_track_to_queue(self, track: OnlineTrack):
        """Add track to queue."""
        self.add_all_to_queue.emit([track])

    def _add_tracks_to_queue(self, tracks: list):
        """Add multiple tracks to queue."""
        self.add_all_to_queue.emit(tracks)

    def _insert_track_to_queue(self, track: OnlineTrack):
        """Insert track after current playing track."""
        self.insert_all_to_queue.emit([track])

    def _insert_tracks_to_queue(self, tracks: list):
        """Insert multiple tracks after current playing track."""
        self.insert_all_to_queue.emit(tracks)

    def _play_tracks(self, tracks: list):
        """Play multiple tracks."""
        if tracks:
            self._play_track(tracks[0])

    def _download_track(self, track: OnlineTrack):
        """Download a track."""
        if self._download_service.is_cached(track.mid, provider_id=self.provider_id):
            logger.info(f"Track already cached: {track.title}")
            return

        # Start download
        worker = DownloadWorker(
            self._download_service,
            track.mid,
            track.title,
            provider_id=self.provider_id,
        )

        # Handle download result
        worker.download_finished.connect(self._on_download_finished)

        # Clean up worker after thread has fully stopped
        def on_thread_finished():
            if hasattr(self, '_download_workers') and worker in self._download_workers:
                self._download_workers.remove(worker)
                worker.deleteLater()

        worker.finished.connect(on_thread_finished)
        worker.start()

        # Keep reference to prevent garbage collection
        if not hasattr(self, '_download_workers'):
            self._download_workers = []
        self._download_workers.append(worker)

    def _download_tracks(self, tracks: list):
        """Download multiple tracks."""
        for track in tracks:
            self._download_track(track)

    def _on_download_finished(self, song_mid: str, local_path: str):
        """Handle download finished."""
        if local_path:
            logger.info(f"Download completed: {song_mid} -> {local_path}")
        else:
            logger.warning(f"Download failed: {song_mid}")

    def _add_track_to_favorites(self, track: OnlineTrack):
        """Add track to favorites."""
        self._add_tracks_to_favorites([track])

    def _add_tracks_to_favorites(self, tracks: list):
        """Add multiple tracks to favorites."""
        current_bootstrap = bootstrap()
        if current_bootstrap is None:
            return
        favorites_service = current_bootstrap.favorites_service

        added_count = 0
        for track in tracks:
            track_id = self._add_online_track_to_library(track)
            if track_id:
                favorites_service.add_favorite(track_id=track_id)
                added_count += 1

        if added_count > 0:
            logger.info(f"[OnlineDetailView] Added {added_count} tracks to favorites")
            show_information(
                self,
                t("success"),
                t("added_x_tracks_to_favorites").format(count=added_count)
            )

    def _remove_track_from_favorites(self, track: OnlineTrack):
        """Remove a track from favorites."""
        current_bootstrap = bootstrap()
        if current_bootstrap is None:
            return
        library_track = current_bootstrap.library_service.get_track_by_cloud_file_id(track.mid)
        if library_track:
            current_bootstrap.favorites_service.remove_favorite(track_id=library_track.id)
            return

        current_bootstrap.favorites_service.remove_favorite(cloud_file_id=track.mid)

    def _add_track_to_playlist(self, track: OnlineTrack):
        """Add track to playlist."""
        self._add_tracks_to_playlist([track])

    def _add_tracks_to_playlist(self, tracks: list):
        """Add multiple tracks to playlist."""
        # Add tracks to library first and collect track IDs
        track_ids = []
        for track in tracks:
            track_id = self._add_online_track_to_library(track)
            if track_id:
                track_ids.append(track_id)

        if not track_ids:
            return

        add_track_ids_to_playlist(self, track_ids, "[OnlineDetailView]")

    def _add_online_track_to_library(self, track: OnlineTrack):
        """Add online track to library, return track_id."""
        current_bootstrap = bootstrap()
        if current_bootstrap is None or not current_bootstrap.library_service:
            return None

        cover_url = self._get_cover_url(track)

        return current_bootstrap.library_service.add_online_track(
            provider_id=self.provider_id,
            song_mid=track.mid,
            title=track.title,
            artist=track.singer_name,
            album=track.album_name,
            duration=float(track.duration),
            cover_url=cover_url
        )

    def _get_cover_url(self, track: OnlineTrack) -> str:
        """Get cover URL for online track."""
        if track.album and track.album.mid:
            return f"https://y.qq.com/music/photo_new/T002R300x300M000{track.album.mid}.jpg"
        return ""

    def refresh_ui(self):
        """Refresh UI texts after language change."""
        # Update back button
        if hasattr(self, '_back_btn'):
            self._back_btn.setText("← " + t("back"))

        # Update action buttons
        if hasattr(self, '_play_all_btn'):
            self._play_all_btn.setText(t("play_all"))
        if hasattr(self, '_play_btn'):
            self._play_btn.setText(t("play_now"))
        if hasattr(self, '_insert_queue_btn'):
            self._insert_queue_btn.setText(t("insert_to_queue"))
        if hasattr(self, '_add_queue_btn'):
            self._add_queue_btn.setText(t("add_to_queue"))
        if hasattr(self, '_insert_all_queue_btn'):
            self._insert_all_queue_btn.setText(t("insert_all_to_queue"))
        if hasattr(self, '_add_all_queue_btn'):
            self._add_all_queue_btn.setText(t("add_all_to_queue"))
        if hasattr(self, '_create_playlist_btn'):
            self._create_playlist_btn.setText(t("create_playlist"))

        # Update follow button
        if hasattr(self, '_follow_btn'):
            self._follow_btn.setText(t("followed") if self._is_followed else t("follow"))
        # Update favorite button
        if hasattr(self, '_fav_btn'):
            self._fav_btn.setText(t("remove_from_qq_favorites") if self._is_faved else t("add_to_qq_favorites"))

        # Update pagination buttons
        if hasattr(self, '_prev_page_btn'):
            self._prev_page_btn.setText("← " + t("previous_page"))
        if hasattr(self, '_next_page_btn'):
            self._next_page_btn.setText(t("next_page") + " →")

        # Update albums section title
        if hasattr(self, '_albums_title_label'):
            self._albums_title_label.setText(t("albums"))
        if hasattr(self, '_song_sort_combo'):
            self._song_sort_combo.setItemText(0, t("sort_by_popularity"))
            self._song_sort_combo.setItemText(1, t("sort_by_time"))
        if hasattr(self, '_song_version_combo'):
            self._song_version_combo.setItemText(0, t("all_versions"))
            self._song_version_combo.setItemText(1, t("official_versions"))
            self._song_version_combo.setItemText(2, t("instrumental_versions"))
            self._song_version_combo.setItemText(3, t("live_versions"))

        # Update songs section title
        if hasattr(self, '_songs_title_label'):
            self._songs_title_label.setText(t("songs"))
        if hasattr(self, "_detail_view_toggle_btn"):
            self._update_detail_view_toggle_icon()
        if hasattr(self, '_similar_label'):
            self._render_similar_singers()

        # Update table headers
        if hasattr(self, '_songs_table'):
            header = self._songs_table.horizontalHeader()
            if header.count() >= 5:
                header.model().setHeaderData(0, Qt.Horizontal, "#")
                header.model().setHeaderData(1, Qt.Horizontal, t("title"))
                header.model().setHeaderData(2, Qt.Horizontal, t("artist"))
                header.model().setHeaderData(3, Qt.Horizontal, t("album"))
                header.model().setHeaderData(4, Qt.Horizontal, t("duration"))


class DownloadWorker(QThread):
    """Background worker for downloading online music."""

    download_finished = Signal(str, str)  # (song_mid, local_path)

    def __init__(
        self,
        download_service: Any,
        song_mid: str,
        song_title: str,
        provider_id: str = "",
    ):
        super().__init__()
        self._download_service = download_service
        self._song_mid = song_mid
        self._song_title = song_title
        self._provider_id = provider_id

    def run(self):
        """Run download."""
        try:
            result = self._download_service.download(
                self._song_mid,
                self._song_title,
                provider_id=self._provider_id,
            )
            self.download_finished.emit(self._song_mid, result or "")
        except Exception as e:
            logger.error(f"Download worker error: {e}")
            self.download_finished.emit(self._song_mid, "")
