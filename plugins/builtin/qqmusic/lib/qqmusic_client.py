"""
QQ Music API client.
Handles direct communication with QQ Music servers.
"""

import json
import logging
import time
from typing import Dict, List, Optional, Any

import requests

from .crypto import generate_sign, hash33
from .common import (
    APIConfig, get_guid, get_search_id, parse_quality, normalize_quality,
    parse_search_type
)

logger = logging.getLogger(__name__)


class QQMusicClient:
    """
    Client for QQ Music API.
    """

    def __init__(
        self,
        credential: Optional[Dict[str, Any]] = None,
        on_credential_updated: Optional[callable] = None,
        http_client=None,
    ):
        """
        Initialize QQ Music client.

        Args:
            credential: Optional credential dict with musicid, musickey, login_type
            on_credential_updated: Optional callback when credential is refreshed
        """
        self.credential = credential
        self._on_credential_updated = on_credential_updated
        self._http_client = http_client or requests.Session()

        if credential:
            self._set_credential_headers()

    def _set_credential_headers(self):
        """Set credential-related headers and cookies."""
        return

    def _build_cookie_header(self) -> str:
        if not self.credential:
            return ""
        cookies = [
            f"uin={self.credential.get('musicid', '')}",
            f"qqmusic_key={self.credential.get('musickey', '')}",
            f"qm_keyst={self.credential.get('musickey', '')}",
            f"tmeLoginType={self.credential.get('login_type') or self.credential.get('loginType', 2)}",
        ]
        return "; ".join(cookies)

    def _http_post(self, url: str, *, data=None, headers=None, timeout: int = 30):
        if self._http_client is not None and hasattr(self._http_client, "post"):
            return self._http_client.post(url, data=data, headers=headers, timeout=timeout)
        return requests.post(url, data=data, headers=headers, timeout=timeout)

    def _http_get(self, url: str, *, params=None, headers=None, timeout: int = 10):
        if self._http_client is not None and hasattr(self._http_client, "get"):
            return self._http_client.get(url, params=params, headers=headers, timeout=timeout)
        return requests.get(url, params=params, headers=headers, timeout=timeout)

    def needs_refresh(self) -> bool:
        """
        Check if credential needs refresh.

        Returns:
            True if credential needs refresh, False otherwise
        """
        if not self.credential:
            return False

        # Check if we have refresh capability
        if not self.credential.get('refresh_key') or not self.credential.get('refresh_token'):
            return False

        # Check expiration
        create_time = self.credential.get('musickey_createtime') or self.credential.get('musickeyCreateTime', 0)
        expires_in = self.credential.get('key_expires_in') or self.credential.get('keyExpiresIn', 259200)  # Default 3 days

        if not create_time:
            return False

        # Refresh if less than 48 hours remaining
        remaining = (create_time + expires_in) - time.time()
        return remaining < 48 * 3600

    def refresh_credential(self) -> Optional[Dict[str, Any]]:
        """
        Refresh credential using refresh_key and refresh_token.

        Returns:
            Updated credential dict or None if refresh failed
        """
        if not self.credential:
            logger.warning("No credential to refresh")
            return None

        refresh_key = self.credential.get('refresh_key')
        refresh_token = self.credential.get('refresh_token')

        if not refresh_key or not refresh_token:
            logger.warning("Missing refresh_key or refresh_token")
            return None

        logger.info("Attempting to refresh QQ Music credential...")

        params = {
            'openid': self.credential.get('openid', ''),
            'access_token': self.credential.get('access_token', ''),
            'unionid': self.credential.get('unionid', ''),
            'refresh_key': refresh_key,
            'refresh_token': refresh_token,
            'musickey': self.credential.get('musickey', ''),
            'musicid': int(self.credential.get('musicid', 0) or 0),
            'loginMode': 2,
        }

        try:
            new_data = self._make_request(
                'music.login.LoginServer',
                'Login',
                params,
            )
            if not new_data:
                logger.error("Credential refresh failed: empty response")
                return None

            now = int(time.time())
            updated = {
                **self.credential,
                **new_data,
                'musickey_createtime': now,
                'key_expires_in': new_data.get('keyExpiresIn', 259200),
            }
            if 'encryptUin' in new_data and 'encrypt_uin' not in updated:
                updated['encrypt_uin'] = new_data['encryptUin']
            if 'loginType' in new_data and 'login_type' not in updated:
                updated['login_type'] = new_data['loginType']

            self.credential = updated
            self._set_credential_headers()

            if self._on_credential_updated:
                try:
                    self._on_credential_updated(updated)
                except Exception as e:
                    logger.warning(f"Credential update callback failed: {e}")

            logger.info(f"Credential refreshed successfully, valid for {updated['key_expires_in'] // 3600} hours")
            return updated

        except Exception as e:
            logger.error(f"Failed to refresh credential: {e}")
            return None

    def _build_common_params(self) -> Dict[str, Any]:
        """Build common request parameters."""
        params = {
            'cv': APIConfig.VERSION_CODE,
            'v': APIConfig.VERSION_CODE,
            'QIMEI36': '8888888888888888',
            'ct': '11',
            'tmeAppID': 'qqmusic',
            'format': 'json',
            'inCharset': 'utf-8',
            'outCharset': 'utf-8',
            'uid': '3931641530',
        }

        if self.credential:
            musicid = str(self.credential.get('musicid', ''))
            musickey = self.credential.get('musickey', '')
            params['qq'] = musicid
            params['authst'] = musickey
            params['tmeLoginType'] = str(self.credential.get('login_type', 2))
            # g_tk is required for search and other APIs to return results
            g_tk = hash33(musickey, 5381) if musickey else 0
            params['uin'] = int(musicid) if musicid.isdigit() else 0
            params['g_tk'] = g_tk
            params['g_tk_new_20200303'] = g_tk

        return params

    def _make_request(self, module: str, method: str, params: Dict, _retry: bool = False, use_sign: bool = False) -> Dict:
        """
        Make API request.

        Args:
            module: Module name
            method: Method name
            params: Request parameters
            _retry: Internal flag to prevent infinite retry loop
            use_sign: Whether to use signed endpoint

        Returns:
            Response data
        """
        common = self._build_common_params()

        request_data = {
            'comm': common,
            f'{module}.{method}': {
                'module': module,
                'method': method,
                'param': params,
            }
        }

        # Build headers with Cookie if credential exists
        headers = {
            'Content-Type': 'application/json',
            'Referer': 'https://y.qq.com/',
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Origin': 'https://y.qq.com',
        }

        # Add Cookie header if credential exists
        if self.credential:
            cookies = [
                f"uin={self.credential.get('musicid', '')}",
                f"qqmusic_key={self.credential.get('musickey', '')}",
                f"qm_keyst={self.credential.get('musickey', '')}",
                f"tmeLoginType={self.credential.get('login_type') or self.credential.get('loginType', 2)}",
            ]
            headers['Cookie'] = '; '.join(cookies)

        if use_sign:
            # Use signed endpoint
            json_str = json.dumps(request_data, separators=(',', ':'), ensure_ascii=False)
            signature = generate_sign(request_data)
            url = f"{APIConfig.ENDPOINT_SIGNED}?sign={signature}"
            data_to_send = json_str.encode('utf-8')
        else:
            # Use unsigned endpoint (works for most APIs)
            url = APIConfig.ENDPOINT
            data_to_send = json.dumps(request_data, separators=(',', ':'), ensure_ascii=False).encode('utf-8')

        response = self._http_post(
            url,
            data=data_to_send,
            headers=headers,
            timeout=30
        )
        response.raise_for_status()

        try:
            data = response.json()
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid JSON response: {e}") from e

        result_key = f'{module}.{method}'

        if result_key not in data:
            raise ValueError(f"Invalid response: missing {result_key}")

        result = data[result_key]

        if result.get('code') != 0:
            code = result.get('code')
            if code == 1000 and module == "music.musicasset.SongFavRead" and method == "IsSongFanByMid":
                return {"__qqmusic_code__": 1000}
            # Code 2000 = need login - try refresh if possible
            if code == 2000:
                if not _retry and self._try_refresh_credential():
                    # Retry with new credential
                    return self._make_request(module, method, params, _retry=True)
                logger.debug(f"QQ Music API requires login credential for {module}.{method}, has_credential={bool(self.credential)}")
                if self.credential:
                    logger.debug(f"  Credential musicid={self.credential.get('musicid')}, has_key={bool(self.credential.get('musickey'))}")
            else:
                logger.error(f"API error: {code} for {module}.{method}")
            return {}

        return result.get('data', result)

    def _try_refresh_credential(self) -> bool:
        """
        Try to refresh credential if refresh_key and refresh_token are available.

        Returns:
            True if refresh was successful, False otherwise
        """
        if not self.credential:
            return False

        refresh_key = self.credential.get('refresh_key')
        refresh_token = self.credential.get('refresh_token')

        if not refresh_key or not refresh_token:
            logger.debug("No refresh capability (missing refresh_key or refresh_token)")
            return False

        logger.info("Credential expired, attempting refresh...")
        return self.refresh_credential() is not None

    def search(self, keyword: str, search_type: str = 'song',
               page_num: int = 1, page_size: int = 20) -> Dict:
        """
        Search for songs, artists, albums, or playlists.

        Args:
            keyword: Search keyword
            search_type: Type of search (song/singer/album/playlist)
            page_num: Page number (1-based)
            page_size: Number of results per page

        Returns:
            Search results dictionary
        """
        search_type_enum = parse_search_type(search_type)

        params = {
            'searchid': get_search_id(),
            'query': keyword,
            'search_type': search_type_enum.value,
            'num_per_page': page_size,
            'page_num': page_num,
            'highlight': False,
            'grp': 1,
        }

        return self._make_request('music.search.SearchCgiService', 'DoSearchForQQMusicMobile', params)

    def complete(self, keyword: str) -> Dict:
        """
        搜索词补全建议.

        Args:
            keyword: 关键词.

        Returns:
            搜索建议字典
        """
        params = {
            'search_id': get_search_id(),
            'query': keyword,
            'num_per_page': 0,
            'page_idx': 0,
        }

        return self._make_request('music.smartboxCgi.SmartBoxCgi', 'GetSmartBoxResult', params)

    def get_hotkey(self) -> Dict:
        """
        获取热搜词列表.

        Returns:
            热搜词字典，包含 vecHotkey 列表
        """
        params = {
            'search_id': get_search_id(),
        }

        return self._make_request('music.musicsearch.HotkeyService', 'GetHotkeyForQQMusicMobile', params)

    def get_song_url(self, song_mid: str, quality: str = 'flac') -> Dict:
        """
        Get playback URL for a song.

        Args:
            song_mid: Song MID (can be comma-separated for multiple songs)
            quality: Audio quality code, alias, or display name

        Returns:
            Dictionary with song URLs
        """
        # Support comma-separated MIDs
        mids = [m.strip() for m in song_mid.split(',') if m.strip()]

        if not mids:
            return {}

        quality = normalize_quality(quality)

        # Try quality fallback
        if quality not in APIConfig.QUALITY_FALLBACK:
            quality = APIConfig.QUALITY_FALLBACK[0]
        start_idx = APIConfig.QUALITY_FALLBACK.index(quality)
        for i, q in enumerate(APIConfig.QUALITY_FALLBACK):
            if i < start_idx:
                continue

            file_type = parse_quality(q)
            domain = "https://isure.stream.qqmusic.qq.com/"

            file_names = [f"{file_type['s']}{mid}{mid}{file_type['e']}" for mid in mids]

            params = {
                'filename': file_names,
                'guid': get_guid(),
                'songmid': mids,
                'songtype': [0] * len(mids),
            }

            result = self._make_request('music.vkey.GetVkey', 'UrlGetVkey', params)

            if result and result.get('midurlinfo'):
                urls = {}
                has_valid = False

                for info in result['midurlinfo']:
                    purl = info.get('purl') or info.get('wifiurl', '')
                    if purl:
                        urls[info['songmid']] = domain + purl
                        has_valid = True
                    else:
                        urls[info['songmid']] = ''

                if has_valid:
                    return {
                        'urls': urls,
                        'quality': q,
                        'file_type': file_type,
                        'extension': file_type.get('e'),
                    }

        return {'urls': {}, 'quality': None, 'file_type': None, 'extension': None}

    def get_song_detail(self, song_mid: str) -> Dict:
        """
        Get detailed information about a song.

        Args:
            song_mid: Song MID

        Returns:
            Song detail dictionary
        """
        params = {
            'song_mid': song_mid,
        }

        return self._make_request('music.pf_song_detail_svr', 'get_song_detail_yqq', params)

    def get_lyric(self, song_mid: str, qrc: bool = True,
                  trans: bool = False, roma: bool = False) -> Dict:
        """
        Get lyrics for a song.

        Args:
            song_mid: Song MID
            qrc: Include word-by-word lyrics (QRC)
            trans: Include translation
            roma: Include romanization

        Returns:
            Lyrics dictionary
        """
        # Use musichallSong.PlayLyricInfo API (more reliable than music.lyric.GetLyric)
        params = {
            'crypt': 1,
            'ct': 11,
            'cv': 13020508,
            'lrc_t': 0,
            'qrc': 1 if qrc else 0,
            'qrc_t': 0,
            'roma': 1 if roma else 0,
            'roma_t': 0,
            'trans': 1 if trans else 0,
            'trans_t': 0,
            'type': 1,
            'songMid': song_mid,
        }

        result = self._make_request('music.musichallSong.PlayLyricInfo', 'GetPlayLyricInfo', params)

        # Parse lyric content
        if not result:
            return {}

        lyric_data = {}
        from .tripledes import qrc_decrypt

        def decrypt_if_str(value):
            """Decrypt value if it's a non-empty string, otherwise return empty."""
            if isinstance(value, str) and value:
                return qrc_decrypt(value)
            return ""

        # Regular lyrics (encrypted with crypt=1)
        lyric_data['lyric'] = decrypt_if_str(result.get('lyric'))

        # QRC (word-by-word) lyrics
        if qrc:
            lyric_data['qrc'] = decrypt_if_str(result.get('qrc'))

        # Translation
        if trans:
            lyric_data['trans'] = decrypt_if_str(result.get('trans'))

        # Romanization
        if roma:
            lyric_data['roma'] = decrypt_if_str(result.get('roma'))

        return lyric_data

    def get_song_comments(self, song_id: int | str, page: int = 1,
                          page_size: int = 20) -> Dict[str, Any]:
        """Get paginated QQ Music comments for a song ID."""
        params = {
            "biztype": 1,
            "topid": str(song_id),
            "cmd": 8,
            "pagenum": max(page - 1, 0),
            "pagesize": page_size,
            "format": "json",
            "inCharset": "utf8",
            "outCharset": "utf-8",
            "notice": 0,
            "platform": "yqq",
            "needNewCode": 0,
        }
        response = self._http_get(
            "https://c.y.qq.com/base/fcgi-bin/fcg_global_comment_h5.fcg",
            params=params,
            headers={"Referer": "https://y.qq.com/"},
            timeout=15,
        )
        response.raise_for_status()
        payload = response.json()
        comment = payload.get("comment", {}) if isinstance(payload, dict) else {}
        raw_comments = comment.get("commentlist", []) if isinstance(comment, dict) else []
        comments = []
        for item in raw_comments:
            if not isinstance(item, dict):
                continue
            comments.append({
                "id": str(item.get("commentid", item.get("rootcommentid", ""))),
                "user": str(item.get("rootcommentnick", "")).lstrip("@"),
                "text": str(item.get("rootcommentcontent", "")),
                "time": item.get("time", 0),
                "likes": int(item.get("praisenum", 0) or 0),
            })
        return {
            "comments": comments,
            "total": int(comment.get("commenttotal", len(comments)) or 0),
        }

    def get_album(self, album_mid: str) -> Dict:
        """
        Get album basic information.

        Args:
            album_mid: Album MID

        Returns:
            Album detail dictionary with basicInfo, singer, company
        """
        params = {
            'albumMid': album_mid,
        }

        return self._make_request('music.musichallAlbum.AlbumInfoServer', 'GetAlbumDetail', params)

    def get_album_songs(self, album_mid: str = '', album_id: int = 0,
                         begin: int = 0, num: int = 50) -> Dict:
        """
        Get songs in an album.

        Args:
            album_mid: Album MID
            album_id: Album ID (optional, use if MID not available)
            begin: Start index (0-based)
            num: Number of songs to return

        Returns:
            Dictionary with songList and totalNum
        """
        params = {
            'albumMid': album_mid,
            'albumID': album_id,
            'begin': begin,
            'num': num,
            'order': 2,  # 2 = 按曲目顺序排序
        }

        return self._make_request('music.musichallAlbum.AlbumSongList', 'GetAlbumSongList', params)

    def get_playlist(self, playlist_id: str) -> Dict:
        """
        Get playlist information.

        Args:
            playlist_id: Playlist ID

        Returns:
            Playlist detail dictionary
        """
        params = {
            'disstid': int(playlist_id),
            'song_num': 1000,  # Get up to 1000 songs
        }

        return self._make_request('music.srfDissInfo.DissInfo', 'CgiGetDiss', params)

    def get_singer(self, singer_mid: str) -> Dict:
        """
        Get singer information.

        Args:
            singer_mid: Singer MID

        Returns:
            Singer detail dictionary
        """
        params = {
            'singer_mids': [singer_mid],
        }

        return self._make_request('music.musichallSinger.SingerInfoInter', 'GetSingerDetail', params)

    def get_similar_singers(self, singer_mid: str, limit: int = 5) -> List[Dict[str, Any]]:
        response = self._http_get(
            "https://c.y.qq.com/v8/fcg-bin/fcg_v8_simsinger.fcg",
            params={
                "utf8": 1, "singer_mid": singer_mid, "start": 0, "num": limit,
                "g_tk": 5381, "loginUin": 0, "hostUin": 0, "format": "json",
                "inCharset": "utf8", "outCharset": "utf-8", "platform": "yqq",
                "needNewCode": 0,
            },
            headers={"Referer": "https://y.qq.com/"},
            timeout=15,
        )
        response.raise_for_status()
        data = response.json()
        return data.get("singers", {}).get("items", []) if isinstance(data, dict) else []

    def get_singer_fans_count(self, singer_mid: str) -> int:
        response = self._http_get(
            "https://c.y.qq.com/rsc/fcgi-bin/fcg_order_singer_getnum.fcg",
            params={
                "singermid": singer_mid, "g_tk": 5381, "loginUin": 0,
                "hostUin": 0, "format": "json", "inCharset": "utf8",
                "outCharset": "utf-8", "platform": "yqq", "needNewCode": 0,
            },
            headers={"Referer": "https://y.qq.com/"},
            timeout=15,
        )
        response.raise_for_status()
        data = response.json()
        return int(data.get("num", 0) or 0) if isinstance(data, dict) else 0

    def get_singer_songs(self, singer_mid: str, number: int = 50, begin: int = 0,
                         order: int = 1) -> Dict:
        """
        获取歌手的歌曲列表.

        Args:
            singer_mid: 歌手 MID
            number: 返回歌曲数量
            begin: 分页起始位置
            order: 排序方式，1 为热度，2 为时间

        Returns:
            歌曲列表字典，包含 songList 和 totalNum
        """
        params = {
            'singerMid': singer_mid,
            'order': order,
            'number': number,
            'begin': begin,
        }

        return self._make_request('musichall.song_list_server', 'GetSingerSongList', params)

    def get_album_list(self, singer_mid: str, number: int = 10, begin: int = 0) -> Dict:
        """
        获取歌手的专辑列表.

        Args:
            singer_mid: 歌手 MID
            number: 返回专辑数量
            begin: 分页起始位置

        Returns:
            专辑列表字典
        """
        params = {
            'singerMid': singer_mid,
            'order': 0,
            'number': number,
            'begin': begin,
        }

        return self._make_request('music.musichallAlbum.AlbumListServer', 'GetAlbumList', params)

    def get_top_lists(self) -> Dict:
        """
        Get music top lists.

        Returns:
            Top lists dictionary with group structure
        """
        params = {}

        # Use same module as JS: music.musicToplist.Toplist with GetAll
        return self._make_request('music.musicToplist.Toplist', 'GetAll', params)

    def get_top_list_detail(self, top_id: int, num: int = 100) -> Dict:
        """
        Get songs from a specific top list.

        Args:
            top_id: Top list ID
            num: Number of songs to return

        Returns:
            Top list detail with songs
        """
        params = {
            'topId': top_id,
            'num': num,
            'offset': 0,
        }

        return self._make_request('music.musicToplist.Toplist', 'GetDetail', params)

    def get_home_feed(self) -> Dict:
        """获取主页推荐数据."""
        data = {
            "direction": 0,
            "page": 1,
            "s_num": 0,
        }
        return self._make_request("music.recommend.RecommendFeed", "get_recommend_feed", data)

    def get_guess_recommend(self) -> Dict:
        """获取猜你喜欢推荐数据."""
        data = {
            "id": 99,
            "num": 5,
            "from": 0,
            "scene": 0,
            "song_ids": [],
            "ext": {"bluetooth": ""},
            "should_count_down": 1,
        }
        return self._make_request("music.radioProxy.MbTrackRadioSvr", "get_radio_track", data)

    def get_radar_recommend(self) -> Dict:
        """获取雷达推荐数据."""
        data = {
            "Page": 1,
            "ReqType": 0,
            "FavSongs": [],
            "EntranceSongs": [],
        }
        return self._make_request("music.recommend.TrackRelationServer", "GetRadarSong", data)

    def get_recommend_songlist(self) -> Dict:
        """
        获取推荐歌单数据.

        Returns:
            推荐歌单字典
        """
        data = {"From": 0, "Size": 25}
        return self._make_request('music.playlist.PlaylistSquare', 'GetRecommendFeed', data)

    def get_playlist_category_groups(self) -> Dict:
        """Fetch the playlist-square category groups and tags."""
        return self._make_request(
            "music.playlist.PlaylistSquare", "GetAllTag", {}, use_sign=True
        )

    def get_playlist_category_content(
        self,
        category_id: int,
        page: int = 0,
        page_size: int = 20,
        source: int = 0,
    ) -> Dict:
        """Fetch one batch of playlists for a QQ Music category."""
        music_id = str((self.credential or {}).get("musicid", "0") or "0")
        if int(source) == 1:
            module = "music.playlist.AiPlCategory"
            method = "get_ai_category_content"
        else:
            module = "music.playlist.PlayListCategory"
            method = "get_category_content"
        return self._make_request(
            module,
            method,
            {
                "caller": music_id,
                "category_id": int(category_id),
                "size": int(page_size),
                "page": int(page),
                "use_page": 1,
            },
            use_sign=True,
        )

    def get_recommend_newsong(self) -> Dict:
        """获取推荐新歌数据."""
        data = {"type": 5}
        return self._make_request("newsong.NewSongServer", "get_new_song_info", data)

    def query_songs_by_ids(self, song_ids: List[int]) -> List[Dict]:
        """
        Query song info by ids to get mids.

        Args:
            song_ids: List of song ids

        Returns:
            List of song info with mids
        """
        params = {
            'ids': song_ids,
            'types': [0] * len(song_ids),
            'modify_stamp': [0] * len(song_ids),
            'ctx': 0,
            'client': 1,
        }

        result = self._make_request('music.trackInfo.UniformRuleCtrl', 'CgiGetTrackInfo', params)
        return result.get('tracks', [])

    def get_fav_song(self, euin: str, page: int = 1, num: int = 30) -> Dict:
        """Get user's favorite songs (dirid=201)."""
        params = {
            "disstid": 0,
            "dirid": 201,
            "tag": True,
            "song_begin": num * (page - 1),
            "song_num": num,
            "userinfo": True,
            "orderlist": True,
            "enc_host_uin": euin,
        }
        return self._make_request("music.srfDissInfo.DissInfo", "CgiGetDiss", params)

    def get_created_songlist(self, uin: str) -> Dict:
        """Get user's created playlists."""
        params = {"uin": uin}
        return self._make_request("music.musicasset.PlaylistBaseRead", "GetPlaylistByUin", params)

    def get_fav_songlist(self, euin: str, page: int = 1, num: int = 30) -> Dict:
        """Get user's favorited external playlists."""
        params = {"uin": euin, "offset": (page - 1) * num, "size": num}
        return self._make_request("music.musicasset.PlaylistFavRead", "CgiGetPlaylistFavInfo", params)

    def get_fav_album(self, euin: str, page: int = 1, num: int = 30) -> Dict:
        """Get user's favorited albums."""
        params = {"euin": euin, "offset": (page - 1) * num, "size": num}
        return self._make_request("music.musicasset.AlbumFavRead", "CgiGetAlbumFavInfo", params)

    def get_followed_singers(self, host_uin: str, from_idx: int = 0, size: int = 10) -> Dict:
        """Get user's followed singers."""
        params = {"From": from_idx, "Size": size, "HostUin": host_uin}
        return self._make_request("music.concern.RelationList", "GetFollowSingerList", params)

    def follow_singer(self, singer_mid: str) -> Dict:
        """Follow a singer."""
        params = {"opertype": 0, "source": 0, "userinfo": {"usertype": 1, "userid": singer_mid}, "encrypt_singerid": 1}
        return self._make_request("Concern.ConcernSystemServer", "cgi_concern_user_v2", params)

    def unfollow_singer(self, singer_mid: str) -> Dict:
        """Unfollow a singer."""
        params = {"opertype": 1, "source": 0, "userinfo": {"usertype": 1, "userid": singer_mid}, "encrypt_singerid": 1}
        return self._make_request("Concern.ConcernSystemServer", "cgi_concern_user_v2", params)

    def fav_song(self, song_id: int) -> Dict:
        """Add a song to favorites (dirId=201 is favorites folder)."""
        params = {"dirId": 201, "v_songInfo": [{"songType": 0, "songId": song_id}]}
        return self._make_request("music.musicasset.PlaylistDetailWrite", "AddSonglist", params)

    def get_song_fav_status(self, song_mids: List[str]) -> Dict[str, bool]:
        """Get QQ Music favorite status for song mids."""
        mids = [str(mid).strip() for mid in song_mids if str(mid).strip()]
        if not mids:
            return {}

        result = self._make_request(
            "music.musicasset.SongFavRead",
            "IsSongFanByMid",
            {"v_songMid": mids},
        )
        if result.get("__qqmusic_code__") == 1000:
            return {mid: False for mid in mids}

        fan_map = result.get("m_fan", result)
        if not isinstance(fan_map, dict):
            return {mid: False for mid in mids}

        return {
            mid: bool(fan_map.get(mid, False))
            for mid in mids
        }

    def unfav_song(self, song_id: int) -> Dict:
        """Remove a song from favorites."""
        params = {"dirId": 201, "v_songInfo": [{"songType": 0, "songId": song_id}]}
        return self._make_request("music.musicasset.PlaylistDetailWrite", "DelSonglist", params)

    def fav_album(self, album_mid: str) -> Dict:
        """Favorite an album."""
        uin = str(self.credential.get("musicid", "")) if self.credential else ""
        params = {"uin": uin, "v_albumMid": [album_mid]}
        return self._make_request("music.musicasset.AlbumFavWrite", "FavAlbum", params)

    def unfav_album(self, album_mid: str) -> Dict:
        """Unfavorite an album."""
        uin = str(self.credential.get("musicid", "")) if self.credential else ""
        params = {"uin": uin, "v_albumMid": [album_mid]}
        return self._make_request("music.musicasset.AlbumFavWrite", "CancelFavAlbum", params)

    def fav_playlist(self, playlist_id) -> Dict:
        """Favorite a playlist."""
        playlist_tid = int(playlist_id) if str(playlist_id).isdigit() else playlist_id
        uin = str(self.credential.get("musicid", "")) if self.credential else ""
        params = {"uin": uin, "v_tid": [playlist_tid], "opertype": 1}
        return self._make_request("music.musicasset.PlaylistFavWrite", "FavPlaylist", params)

    def unfav_playlist(self, playlist_id) -> Dict:
        """Unfavorite a playlist."""
        playlist_tid = int(playlist_id) if str(playlist_id).isdigit() else playlist_id
        uin = str(self.credential.get("musicid", "")) if self.credential else ""
        params = {"uin": uin, "v_tid": [playlist_tid], "opertype": 2}
        return self._make_request("music.musicasset.PlaylistFavWrite", "FavPlaylist", params)

    def make_batch_request(self, requests: Dict[str, Dict]) -> Dict:
        """
        Make a batch API request with multiple sub-requests.

        Args:
            requests: Dict of {req_key: {"module": str, "method": str, "param": dict}}
                    Example: {"req_1": {"module": "Music", "method": "GetSongInfo", "param": {...}}}

        Returns:
            Full response dict with all req_N responses
        """
        import json

        common = self._build_common_params()

        request_data = {
            'comm': common,
        }

        # Add all sub-requests
        for req_key, req_data in requests.items():
            request_data[req_key] = {
                'module': req_data['module'],
                'method': req_data['method'],
                'param': req_data['param']
            }

        # Build headers with Cookie if credential exists
        headers = {
            'Content-Type': 'application/json',
            'Referer': 'https://y.qq.com/',
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Origin': 'https://y.qq.com',
        }

        # Add Cookie header if credential exists
        if self.credential:
            cookies = [
                f"uin={self.credential.get('musicid', '')}",
                f"qqmusic_key={self.credential.get('musickey', '')}",
                f"qm_keyst={self.credential.get('musickey', '')}",
                f"tmeLoginType={self.credential.get('login_type') or self.credential.get('loginType', 2)}",
            ]
            headers['Cookie'] = '; '.join(cookies)

        url = APIConfig.ENDPOINT
        data_to_send = json.dumps(request_data, separators=(',', ':'), ensure_ascii=False).encode('utf-8')

        response = self._http_post(url, data=data_to_send, headers=headers, timeout=30)
        response.raise_for_status()

        try:
            data = response.json()
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid JSON response: {e}") from e

        return data

    def get_euin(self) -> str:
        """
        Get encrypted UIN (encrypt_uin) from musicid via profile homepage API.

        Returns:
            encrypt_uin string, or empty string if failed
        """
        if not self.credential:
            return ""

        try:
            musicid = self.credential.get('musicid', '')
            if not musicid:
                return ""

            # Check cache in credential first
            euin = self.credential.get("encrypt_uin") or self.credential.get("encryptUin")
            if euin:
                return euin

            url = 'https://c6.y.qq.com/rsc/fcgi-bin/fcg_get_profile_homepage.fcg'

            params = {
                'format': 'json',
                'userid': musicid,
                'cid': '205360838',
                'reqfrom': '1',
            }

            headers = {
                'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36',
                'Referer': 'https://y.qq.com/',
            }

            response = self._http_get(url, params=params, headers=headers, timeout=10)
            response.raise_for_status()

            data = response.json()
            resp_data = data.get('data', {})
            euin = resp_data.get('creator', {}).get('encrypt_uin', '') or resp_data.get('encrypt_uin', '')

            if euin:
                # Cache in credential
                self.credential['encrypt_uin'] = euin
                self.credential['encryptUin'] = euin

            return euin or ""

        except Exception as e:
            logger.error(f"Failed to get euin: {e}")
            return ""

    def verify_login(self) -> Dict[str, Any]:
        """
        Verify if current credential is valid by calling profile API.

        Returns:
            Dict with keys:
                - valid: bool - whether login is valid
                - nick: str - nickname if valid
                - uin: int - user ID if valid
        """
        result = {'valid': False, 'nick': '', 'uin': 0}
        if not self.credential:
            return result

        try:
            profile = self._make_request(
                "music.userInfo.UserInfoServer",
                "GetLoginUserInfo",
                {},
            )
            hostname = ""
            if isinstance(profile, dict):
                if isinstance(profile.get("data"), dict):
                    hostname = str(profile["data"].get("hostname", "") or "")
                if not hostname:
                    hostname = str(profile.get("hostname", "") or "")
            if hostname:
                return {
                    "valid": True,
                    "nick": hostname,
                    "uin": int(self.credential.get("musicid", 0) or 0),
                }
        except Exception:
            pass

        return self._verify_login_fallback()

    def _verify_login_fallback(self) -> Dict[str, Any]:
        result = {'valid': False, 'nick': '', 'uin': 0}
        try:
            musicid = self.credential.get('musicid', '')

            # Use profile homepage API to verify login
            url = 'https://c6.y.qq.com/rsc/fcgi-bin/fcg_get_profile_homepage.fcg'

            headers = {
                'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36',
                'Referer': 'https://y.qq.com/',
                'Cookie': self._build_cookie_header(),
            }

            params = {
                'format': 'json',
                'uin': musicid,
                'cid': '205360838',
                'reqfrom': '1',
                'reqtype': '0',
            }

            response = self._http_get(
                url,
                params=params,
                headers=headers,
                timeout=10
            )
            response.raise_for_status()

            data = response.json()

            if data.get('code') == 0:
                creator = data.get('data', {}).get('creator', {})
                if creator:
                    result['valid'] = True
                    result['nick'] = creator.get('nick', '')
                    result['uin'] = creator.get('uin', 0)

            return result

        except Exception as e:
            logger.error(f"Failed to verify login: {e}")
            return result
