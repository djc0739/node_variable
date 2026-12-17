import json
import os
import sys
import time
from types import SimpleNamespace

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import varview as vv  # noqa: E402

OK = {'success': True, 'requestId': 'a'}


class Notices(dict):
    def delete(self, key):
        self.pop(key, None)


class FakeTimer:
    made = []

    def __init__(self, delay, fn, args=None, kwargs=None):
        self.delay, self.fn, self.args = delay, fn, list(args or [])
        self.daemon = False
        self.started = False
        self.cancelled = False
        FakeTimer.made.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


@pytest.fixture(autouse=True)
def fake_timer(monkeypatch):
    FakeTimer.made = []
    monkeypatch.setattr(vv.threading, 'Timer', FakeTimer)


def _view():
    return SimpleNamespace(text='', search='', level=0, rows=[], trig=[], page=1, summary=vv.HELP,
                           nodes=0, warnings=[])


def _ctl(tmp_path, age=25, seen=False, **extra):
    '''A plugin age seconds after it started that has no eisy login information (_isy is None).'''
    base = dict(poly=SimpleNamespace(Notices=Notices(), updateJsonProfile=lambda p, o=None: OK),
                _isy=None, _t0=time.time() - age, _stopping=False, _viewer=None,
                _login_seen=seen, _login_timer=None, persist_dir=str(tmp_path), _view=_view(),
                files_dir=str(tmp_path / 'files'))
    base.update(extra)
    return SimpleNamespace(**base)


# ---------------------------------------------------------------- the 25 second check
def test_a_new_install_is_told_at_once(tmp_path):
    ctl = _ctl(tmp_path, seen=False)
    vv._login_timeout(ctl)
    assert 'Allow API Access' in ctl.poly.Notices['conn']
    assert FakeTimer.made == []


def test_after_a_good_read_a_missing_login_is_waited_out_quietly(tmp_path):
    ctl = _ctl(tmp_path, age=25, seen=True)
    vv._login_timeout(ctl)
    assert 'conn' not in ctl.poly.Notices
    assert len(FakeTimer.made) == 1 and FakeTimer.made[0].started
    left = vv.STARTUP_WINDOW_S - 25
    assert left <= FakeTimer.made[0].delay <= left + 3          # looks again when the quiet period ends
    assert FakeTimer.made[0].fn is vv._login_final
    assert ctl._login_timer is FakeTimer.made[0]


def test_the_waiting_text_goes_on_the_connection_line(tmp_path):
    calls = []
    node = SimpleNamespace(setDriver=lambda *a, **k: calls.append((a, k)))
    ctl = _ctl(tmp_path, seen=True, _viewer=node)
    vv._login_timeout(ctl)
    conn = [c for c in calls if c[0][0] == 'CONN']
    assert conn and conn[0][0][1] == vv.CONN_FAIL
    assert 'Waiting for eisy to finish starting' in conn[0][1]['text']


def test_a_good_read_does_not_help_after_the_quiet_period(tmp_path):
    ctl = _ctl(tmp_path, age=vv.STARTUP_WINDOW_S + 5, seen=True)
    vv._login_timeout(ctl)
    assert 'Allow API Access' in ctl.poly.Notices['conn']
    assert FakeTimer.made == []


def test_a_login_that_arrived_means_nothing_to_report(tmp_path):
    ctl = _ctl(tmp_path, seen=False, _isy=object())
    vv._login_timeout(ctl)
    assert 'conn' not in ctl.poly.Notices and FakeTimer.made == []


def test_a_stopping_plugin_reports_nothing(tmp_path):
    ctl = _ctl(tmp_path, seen=False, _stopping=True)
    vv._login_timeout(ctl)
    assert 'conn' not in ctl.poly.Notices and FakeTimer.made == []


# ---------------------------------------------------------------- a login event without credentials (Allow API Access off)
def _bare_ctl(tmp_path):
    '''A plugin that has only been started, before any login event (on_isy_info sets up the rest).'''
    return SimpleNamespace(poly=SimpleNamespace(Notices=Notices(), updateJsonProfile=lambda p, o=None: OK),
                           persist_dir=str(tmp_path), files_dir=str(tmp_path / 'files'))


def test_a_login_event_without_credentials_is_shown_at_once_and_left_alone(tmp_path):
    ctl = _bare_ctl(tmp_path)
    vv.on_isy_info(ctl, {})                                     # what the platform sends when API access is off
    assert ctl._login_missing is True
    note = ctl.poly.Notices['conn']
    assert 'login information is not available' in note
    calls = []
    ctl._viewer = SimpleNamespace(setDriver=lambda *a, **k: calls.append((a, k)))
    ctl._login_seen = True                                      # a read worked before
    ctl._t0 = time.time() - vv.LOGIN_WAIT_S                     # inside the quiet period
    vv._login_timeout(ctl)                                      # the 25 second check
    assert FakeTimer.made == []                                 # no quiet wait started
    assert calls == []                                          # the Connection line is not replaced
    assert ctl.poly.Notices['conn'] == note                     # and the notice stays as it was


def test_a_login_event_with_credentials_clears_the_flag(tmp_path, monkeypatch):
    spawned = []
    monkeypatch.setattr(vv, '_spawn', lambda ctl, fn, *a: spawned.append(fn))
    ctl = _bare_ctl(tmp_path)
    vv.on_isy_info(ctl, {})
    assert ctl._login_missing is True
    vv.on_isy_info(ctl, {'isy_ip_address': '127.0.0.1', 'isy_port': 8080, 'isy_username': 'u',
                         'isy_password': 'p', 'isy_https': 0})
    assert ctl._login_missing is False and ctl._isy is not None
    assert spawned == [vv.startup_load]


def test_no_login_event_at_all_is_still_waited_out_after_a_good_read(tmp_path):
    ctl = _ctl(tmp_path, age=vv.LOGIN_WAIT_S, seen=True)        # no on_isy_info call: _login_missing is not set
    vv._login_timeout(ctl)
    assert 'conn' not in ctl.poly.Notices and len(FakeTimer.made) == 1


# ---------------------------------------------------------------- the check at the end of the quiet period
def test_the_final_check_shows_the_notice_when_there_is_still_no_login(tmp_path):
    ctl = _ctl(tmp_path, age=vv.STARTUP_WINDOW_S + 2, seen=True)
    vv._login_final(ctl)
    assert 'Allow API Access' in ctl.poly.Notices['conn']
    assert ctl._login_timer is None


def test_the_final_check_is_silent_when_the_login_came_late(tmp_path):
    ctl = _ctl(tmp_path, age=vv.STARTUP_WINDOW_S + 2, seen=True, _isy=object())
    vv._login_final(ctl)
    assert 'conn' not in ctl.poly.Notices


def test_the_final_check_is_silent_once_stopping(tmp_path):
    ctl = _ctl(tmp_path, age=vv.STARTUP_WINDOW_S + 2, seen=True, _stopping=True)
    vv._login_final(ctl)
    assert 'conn' not in ctl.poly.Notices


def test_stop_cancels_the_login_check_and_the_retry_timer(tmp_path):
    ctl = _ctl(tmp_path, seen=True)
    vv._login_timeout(ctl)
    login_t = FakeTimer.made[0]
    retry_t = FakeTimer(5, vv._retry_fire, [ctl])
    ctl._wait_timer = retry_t
    vv.stop(ctl)
    assert login_t.cancelled and retry_t.cancelled and ctl._stopping


# ---------------------------------------------------------------- the saved marker
def test_the_marker_is_saved_once_and_read_back(tmp_path):
    ctl = _ctl(tmp_path, seen=False)
    assert not vv._load_state(ctl).get(vv.LOGIN_SEEN_KEY)
    vv.note_login_ok(ctl)
    assert ctl._login_seen is True
    assert vv._load_state(ctl)[vv.LOGIN_SEEN_KEY] is True
    path = os.path.join(str(tmp_path), 'state.json')
    with open(path, 'w', encoding='utf-8') as fh:           # a second call must not write again
        json.dump({'login_seen': True, 'marker': 'untouched'}, fh)
    vv.note_login_ok(ctl)
    assert vv._load_state(ctl).get('marker') == 'untouched'


def test_the_marker_survives_the_other_state_being_saved(tmp_path):
    ctl = _ctl(tmp_path, seen=False)
    vv.note_login_ok(ctl)
    ctl._view.text = 'n001_*'
    vv._save_state(ctl)
    st = vv._load_state(ctl)
    assert st[vv.LOGIN_SEEN_KEY] is True and st['find'] == 'n001_*'


def _nodes(n):
    return SimpleNamespace(ts=time.time(),
                           nodes={'n001_%03d' % i: {'name': 'Node %d' % i, 'props': [], 'nodedef': '',
                                                    'family': 1, 'instance': 1} for i in range(n)},
                           profile={}, defs={1: {}, 2: {}}, vals={1: {}, 2: {}}, warnings=[])


def test_a_successful_read_records_the_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(vv, 'sync_params', lambda *a, **k: None)
    monkeypatch.setattr(vv, 'render', lambda *a, **k: None)
    monkeypatch.setattr(vv, 'load_data', lambda ctl, force=False: _nodes(2))
    ctl = _ctl(tmp_path, age=60, seen=False, _isy=object(), _node_choices=list(vv.NODE_FIXED),
               _search_choices=list(vv.SEARCH_FIXED), _retries=0, _data=None)
    vv.recompute(ctl, True)
    assert ctl._login_seen is True
    assert vv._load_state(ctl).get(vv.LOGIN_SEEN_KEY) is True


def test_a_failed_read_does_not_record_the_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(vv, 'render', lambda *a, **k: None)

    def boom(ctl, force=False):
        raise RuntimeError('boom')
    monkeypatch.setattr(vv, 'load_data', boom)
    ctl = _ctl(tmp_path, age=60, seen=False, _isy=object(), _node_choices=list(vv.NODE_FIXED),
               _search_choices=list(vv.SEARCH_FIXED), _retries=0, _data=None)
    vv.recompute(ctl, True)
    assert ctl._login_seen is False
    assert not vv._load_state(ctl).get(vv.LOGIN_SEEN_KEY)
