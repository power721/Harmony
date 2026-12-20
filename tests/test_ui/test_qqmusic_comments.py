from threading import Event
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QDialog

from plugins.builtin.qqmusic.lib.models import OnlineTrack
from plugins.builtin.qqmusic.lib.online_detail_view import QQMusicCommentsDialog
from tests.test_plugins.qqmusic_test_context import bind_test_context


@pytest.mark.parametrize('action', ['close', 'reject'])
def test_comments_wait_for_worker_before_closing(qtbot, action):
    bind_test_context()
    release = Event()

    def comments(*args, **kwargs):
        release.wait(2)
        return {'comments': [{'user': 'Listener', 'text': 'Hello', 'likes': 1}], 'total': 40}

    dialog = QQMusicCommentsDialog(SimpleNamespace(get_song_comments=comments),
                                   OnlineTrack(id=123, title='Song'))
    qtbot.addWidget(dialog)
    dialog.show()
    try:
        assert not dialog._prev_btn.isEnabled()
        assert not dialog._next_btn.isEnabled()
        dialog._next_page()
        assert dialog._page == 1
        getattr(dialog, action)()
        assert dialog.isVisible()
        release.set()
        qtbot.waitUntil(lambda: dialog._worker is None)
        assert not dialog.isVisible()
        assert dialog.result() == QDialog.Rejected
    finally:
        release.set()
        if dialog._worker is not None:
            dialog._worker.wait(3000)


def test_comments_show_heart_before_like_count(qtbot):
    bind_test_context()

    def comments(*args, **kwargs):
        return {'comments': [{'user': 'Listener', 'text': 'Hello', 'likes': 12}], 'total': 1}

    dialog = QQMusicCommentsDialog(SimpleNamespace(get_song_comments=comments),
                                   OnlineTrack(id=123, title='Song'))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog._worker is None)

    assert dialog._list.item(0).text() == "Listener · ♥ 12\nHello"
