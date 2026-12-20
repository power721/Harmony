from __future__ import annotations

import logging
import socket
from typing import Any

from .api import QQMusicPluginAPI
from .qqmusic_service import QQMusicService
from .search_normalizers import (
    normalize_album_item,
    normalize_artist_item,
    normalize_detail_song,
    normalize_song_item,
    normalize_playlist_item,
    normalize_top_list_track,
)
from .section_builders import build_section

logger = logging.getLogger(__name__)


class QQMusicPluginClient:
    def __init__(self, context):
        self._context = context
        self._api = QQMusicPluginAPI(context)
        self._legacy_network_reachable: bool | None = None

    def get_quality(self) -> str:
        return str(self._context.settings.get("quality", "320"))

    def _get_credential(self) -> dict[str, Any] | None:
        credential = self._context.settings.get("credential", None)
        return credential if isinstance(credential, dict) else None

    def _get_service(self) -> QQMusicService | None:
        credential = self._get_credential()
        if not credential:
            return None
        return QQMusicService(credential, http_client=self._context.http)

    def _get_public_service(self) -> QQMusicService:
        return QQMusicService(self._get_credential(), http_client=self._context.http)

    def _can_use_legacy_network(self) -> bool:
        if self._legacy_network_reachable is not None:
            return self._legacy_network_reachable
        try:
            sock = socket.create_connection(("u.y.qq.com", 443), timeout=0.5)
            sock.close()
            self._legacy_network_reachable = True
        except OSError:
            self._legacy_network_reachable = False
        return self._legacy_network_reachable

    def is_logged_in(self) -> bool:
        return bool(self._get_credential() or self._context.settings.get("nick", ""))

    def set_credential(self, credential: dict) -> None:
        self._context.settings.set("credential", credential)

    def clear_credential(self) -> None:
        self._context.settings.set("credential", None)

    def search(
        self,
        keyword: str,
        search_type: str = "song",
        limit: int = 20,
        page: int = 1,
    ) -> dict[str, list[dict]]:
        # Prefer QQ Music direct client when logged in
        if self._get_credential() and self._can_use_legacy_network():
            result = self._search_legacy(keyword, search_type, page, limit)
            if self._has_search_results(result, search_type):
                return result

        # Fallback to remote API
        return self._api.search(keyword, search_type=search_type, limit=limit, page=page)

    @staticmethod
    def _has_search_results(result: dict[str, Any] | None, search_type: str) -> bool:
        if not isinstance(result, dict):
            return False
        key_by_type = {
            "song": "tracks",
            "lyric": "tracks",
            "mv": "videos",
            "user": "users",
            "singer": "artists",
            "album": "albums",
            "playlist": "playlists",
        }
        result_key = key_by_type.get(search_type, "tracks")
        items = result.get(result_key, [])
        return isinstance(items, list) and len(items) > 0

    def _search_legacy(
        self,
        keyword: str,
        search_type: str,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, list[dict]] | None:
        """Search using legacy QQ Music client."""
        service = self._get_service()
        if service is None:
            return None

        try:
            raw_data = service.client.search(
                keyword,
                search_type=search_type,
                page_num=page,
                page_size=page_size,
            )
            return self._normalize_legacy_search_payload(raw_data, search_type)
        except Exception:
            return None

    def _normalize_legacy_search_payload(
        self,
        raw_data: dict[str, Any] | None,
        search_type: str,
    ) -> dict[str, list[dict]] | None:
        if not isinstance(raw_data, dict):
            return None

        root = self._extract_legacy_search_root(raw_data)
        meta = raw_data.get("meta", {}) if isinstance(raw_data.get("meta"), dict) else {}
        if search_type in {"song", "lyric"}:
            items = self._extract_legacy_song_items(root)
            total = (
                self._extract_total(meta)
                or self._extract_total(root.get("song", {}) if isinstance(root, dict) else {})
                or len(items)
            )
            return {
                "tracks": [self._normalize_legacy_song_item(item) for item in items if isinstance(item, dict)],
                "total": int(total or 0),
            }

        if search_type in {"mv", "user"}:
            items = self._extract_legacy_section_items(root, search_type, f"item_{search_type}")
            return {
                "videos" if search_type == "mv" else "users": items,
                "total": self._extract_total(meta) or len(items),
            }

        if search_type == "singer":
            singer_section = root.get("singer", {}) if isinstance(root, dict) else {}
            items = self._extract_legacy_section_items(root, "singer")
            total = self._extract_total(meta) or self._extract_total(singer_section) or len(items)
            return {
                "artists": [
                    {
                        **normalize_artist_item(item),
                        "pic_url": item.get("pic") or item.get("pic_url") or "",
                    }
                    for item in items
                    if isinstance(item, dict)
                ],
                "total": int(total or 0),
            }

        if search_type == "album":
            album_section = root.get("album", {}) if isinstance(root, dict) else {}
            items = self._extract_legacy_section_items(root, "album", fallback_item_key="item_album")
            total = self._extract_total(meta) or self._extract_total(album_section) or len(items)
            return {
                "albums": [
                    self._normalize_legacy_album_item(item)
                    for item in items
                    if isinstance(item, dict)
                ],
                "total": int(total or 0),
            }

        if search_type == "playlist":
            playlist_section = root.get("songlist", {}) if isinstance(root, dict) else {}
            items = self._extract_legacy_section_items(root, "songlist", fallback_item_key="item_songlist")
            total = self._extract_total(meta) or self._extract_total(playlist_section) or len(items)
            return {
                "playlists": [
                    self._normalize_legacy_playlist_item(item)
                    for item in items
                    if isinstance(item, dict)
                ],
                "total": int(total or 0),
            }

        return None

    @staticmethod
    def _extract_legacy_search_root(raw_data: dict[str, Any]) -> dict[str, Any]:
        data = raw_data.get("data")
        if isinstance(data, dict):
            body = data.get("body")
            if isinstance(body, dict):
                return body
        body = raw_data.get("body")
        if isinstance(body, dict):
            return body
        return {}

    @staticmethod
    def _extract_legacy_song_items(root: dict[str, Any]) -> list[dict[str, Any]]:
        if not isinstance(root, dict):
            return []
        song_section = root.get("song", {})
        if isinstance(song_section, dict):
            items = song_section.get("list", [])
            if isinstance(items, list) and items:
                return items
        items = root.get("item_song", [])
        return items if isinstance(items, list) else []

    @staticmethod
    def _extract_legacy_section_items(
        root: dict[str, Any],
        section_key: str,
        fallback_item_key: str | None = None,
    ) -> list[dict[str, Any]]:
        if not isinstance(root, dict):
            return []

        section = root.get(section_key, {})
        if isinstance(section, list):
            return section
        if isinstance(section, dict):
            items = section.get("list", [])
            if isinstance(items, list) and items:
                return items

        if fallback_item_key:
            items = root.get(fallback_item_key, [])
            if isinstance(items, list):
                return items

        return []

    @staticmethod
    def _normalize_legacy_song_item(item: dict[str, Any]) -> dict[str, Any]:
        if any(key in item for key in ("songmid", "songname", "albumname")):
            return normalize_song_item(item)
        return normalize_detail_song(item)

    @staticmethod
    def _normalize_legacy_album_item(item: dict[str, Any]) -> dict[str, Any]:
        normalized = normalize_album_item(item)
        return {
            **normalized,
            "mid": str(item.get("albumMID", "") or item.get("mid", "") or normalized.get("mid", "")),
            "artist": str(item.get("singerName", "") or item.get("artist", "") or normalized.get("singer_name", "")),
            "cover_url": item.get("albumPic", "") or item.get("cover_url", "") or normalized.get("cover_url", ""),
        }

    @staticmethod
    def _normalize_legacy_playlist_item(item: dict[str, Any]) -> dict[str, Any]:
        normalized = normalize_playlist_item(item)
        creator = item.get("creator", "")
        if isinstance(creator, dict):
            creator = creator.get("name", "")
        return {
            **normalized,
            "title": str(item.get("dissname", "") or item.get("title", "") or normalized.get("title", "")),
            "creator": str(creator or normalized.get("creator", "")),
            "cover_url": item.get("imgurl", "") or item.get("cover_url", "") or normalized.get("cover_url", ""),
        }

    @staticmethod
    def _extract_total(container: Any) -> int | None:
        if not isinstance(container, dict):
            return None
        for key in ("totalnum", "totalNum", "sum", "estimate_sum"):
            value = container.get(key)
            if value is None:
                continue
            try:
                return int(value)
            except (TypeError, ValueError):
                continue
        return None

    def get_top_lists(self) -> list[dict]:
        return self._api.get_top_lists()

    def get_top_list_tracks(self, top_id: int | str) -> list[dict]:
        api_data = self._api.get_top_list_tracks(top_id)
        if isinstance(api_data, list) and api_data:
            return api_data
        service = self._get_service()
        if service is not None and self._can_use_legacy_network():
            data = service.get_top_list_songs(int(top_id), num=100)
            if isinstance(data, list) and data:
                return [normalize_top_list_track(item) for item in data]
        return api_data if isinstance(api_data, list) else []

    def get_recommendations(self) -> list[dict]:
        service = self._get_service()
        if service is None or not self._can_use_legacy_network():
            return []

        items: list[dict] = []
        for card_id, title, entry_type, loader in (
            ("home_feed", "首页推荐", "songs", service.get_home_feed),
            ("guess", "猜你喜欢", "songs", service.get_guess_recommend),
            ("radar", "雷达歌单", "songs", service.get_radar_recommend),
            ("songlist", "推荐歌单", "playlists", service.get_recommend_songlist),
            ("newsong", "新歌推荐", "songs", service.get_recommend_newsong),
        ):
            try:
                data = loader() or []
            except Exception:
                data = []
            if data:
                items.append(
                    build_section(
                        card_id=card_id,
                        title=title,
                        entry_type=entry_type,
                        items=data,
                    )
                )
        return items

    def get_playlist_category_groups(self) -> list[dict]:
        return self._get_public_service().get_playlist_category_groups()

    def get_playlist_category_content(
        self,
        category_id: int,
        page: int = 0,
        page_size: int = 20,
        source: int = 0,
    ) -> dict[str, Any]:
        return self._get_public_service().get_playlist_category_content(
            category_id, page=page, page_size=page_size, source=source
        )

    def get_favorites(self) -> list[dict]:
        service = self._get_service()
        if service is None or not self._can_use_legacy_network():
            return []

        sections = []
        for card_id, title, entry_type, loader in (
            ("fav_songs", "我喜欢的歌曲", "songs", lambda: service.get_my_fav_songs(page=1, num=30)),
            ("created_playlists", "我创建的歌单", "playlists", service.get_my_created_songlists),
            ("fav_playlists", "我收藏的歌单", "playlists", lambda: service.get_my_fav_songlists(page=1, num=30)),
            ("fav_albums", "我收藏的专辑", "albums", lambda: service.get_my_fav_albums(page=1, num=30)),
            ("followed_singers", "我关注的歌手", "artists", lambda: service.get_followed_singers(page=1, size=30)),
        ):
            try:
                data = loader() or []
            except Exception:
                data = []
            if data:
                sections.append(
                    build_section(
                        card_id=card_id,
                        title=title,
                        entry_type=entry_type,
                        items=data,
                        include_count=True,
                    )
                )
        return sections

    def get_playback_url_info(self, track_id: str, quality: str):
        service = self._get_service()
        if service is not None:
            info = service.get_playback_url_info(track_id, quality)
            if info:
                return info
        logger.debug(f"Fallback to get playback url for track {track_id}")
        return self._api.get_playback_url_info(track_id, quality)

    def get_artist_detail(
        self,
        singer_mid: str,
        order: int = 1,
        page: int = 1,
        page_size: int = 30,
    ) -> dict | None:
        service = self._get_service()
        if service is not None:
            try:
                detail = service.get_singer_info_with_follow_status(
                    singer_mid, page=page, page_size=page_size, order=order
                )
            except Exception:
                detail = None
            if detail and self._has_artist_content(detail):
                name = detail.get("name", "")
                description = detail.get("desc", "")
                return {
                    "mid": detail.get("mid", singer_mid),
                    "name": name,
                    "title": name,
                    "desc": description,
                    "description": description,
                    "avatar": detail.get("avatar", ""),
                    "foreign_name": detail.get("foreign_name", ""),
                    "birthday": detail.get("birthday", ""),
                    "songs": [normalize_detail_song(item) for item in detail.get("songs", [])],
                    "albums": detail.get("albums", []),
                    "album_count": int(detail.get("album_count", 0) or 0),
                    "total": int(detail.get("total", 0) or 0),
                    "page": int(detail.get("page", page) or page),
                    "page_size": int(detail.get("page_size", page_size) or page_size),
                    "follow_status": bool(detail.get("follow_status", False)),
                    "fan_count": int(detail.get("fan_count", 0) or 0),
                    "similar_singers": detail.get("similar_singers", []),
                }
        return self._api.get_artist_detail(
            singer_mid, page=page, page_size=page_size, order=order
        )

    @staticmethod
    def _has_artist_content(detail: dict[str, Any]) -> bool:
        return bool(
            detail.get("songs")
            or detail.get("albums")
        )

    def get_artist_albums(self, singer_mid: str, limit: int = 10) -> list[dict]:
        service = self._get_service()
        if service is None:
            return []
        detail = service.get_singer_albums(singer_mid, number=limit, begin=0)
        if not isinstance(detail, dict):
            return []
        albums = detail.get("albums", [])
        return albums if isinstance(albums, list) else []

    def get_album_detail(self, album_mid: str) -> dict | None:
        service = self._get_service()
        if service is not None:
            detail = service.get_album_info_with_fav_status(album_mid, page=1, page_size=30)
            if detail:
                return {
                    "title": detail.get("name", ""),
                    "description": detail.get("description", ""),
                    "songs": [normalize_detail_song(item) for item in detail.get("songs", [])],
                    "is_faved": bool(detail.get("fav_status", False)),
                }
        return self._api.get_album_detail(album_mid)

    def get_playlist_detail(self, playlist_id: str) -> dict | None:
        service = self._get_service()
        if service is not None:
            detail = service.get_playlist_info_with_fav_status(playlist_id, page=1, page_size=30)
            if detail:
                return {
                    "title": detail.get("name", ""),
                    "description": detail.get("description", ""),
                    "songs": [normalize_detail_song(item) for item in detail.get("songs", [])],
                    "is_faved": bool(detail.get("fav_status", False)),
                }
        return self._api.get_playlist_detail(playlist_id)

    def follow_artist(self, singer_mid: str) -> bool:
        service = self._get_service()
        if service is None:
            return False
        return bool(service.follow_singer(singer_mid))

    def unfollow_artist(self, singer_mid: str) -> bool:
        service = self._get_service()
        if service is None:
            return False
        return bool(service.unfollow_singer(singer_mid))

    def fav_album(self, album_mid: str) -> bool:
        service = self._get_service()
        if service is None:
            return False
        return bool(service.fav_album(album_mid))

    def unfav_album(self, album_mid: str) -> bool:
        service = self._get_service()
        if service is None:
            return False
        return bool(service.unfav_album(album_mid))

    def fav_playlist(self, playlist_id: str) -> bool:
        service = self._get_service()
        if service is None:
            return False
        return bool(service.fav_playlist(playlist_id))

    def unfav_playlist(self, playlist_id: str) -> bool:
        service = self._get_service()
        if service is None:
            return False
        return bool(service.unfav_playlist(playlist_id))

    def get_hotkeys(self) -> list[dict]:
        api_items = self._api.get_hotkeys()
        if isinstance(api_items, list) and api_items:
            return api_items

        service = self._get_service()
        if service is not None and self._can_use_legacy_network():
            try:
                legacy_items = service.get_hotkey() or []
            except Exception:
                legacy_items = []
            normalized = []
            for item in legacy_items:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or item.get("k") or item.get("query") or "").strip()
                query = str(item.get("query") or item.get("k") or title).strip()
                if title:
                    normalized.append({"title": title, "query": query})
            if normalized:
                return normalized

        return []

    def complete(self, keyword: str) -> list[dict]:
        return self._api.complete(keyword)
