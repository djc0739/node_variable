import os
import sys
import time
from types import SimpleNamespace

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import varview as vv  # noqa: E402

OK = {'success': True, 'requestId': 'a'}
ERR = {'error': True, 'message': 'Request failed with status code 404', 'requestId': 'a'}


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


def _ctl(reply, calls, age=0, **extra):
    '''A running plugin age seconds after it started; the eisy answers reply to profile updates.'''
    def upd(profile, options=None):
        calls.append(profile)
        if isinstance(reply, Exception):
            raise reply
        return reply
    base = dict(poly=SimpleNamespace(updateJsonProfile=upd, Notices=Notices()), _isy=object(),
                _t0=time.time() - age, _stopping=False, _viewer=None)
    base.update(extra)
    return SimpleNamespace(**base)


def _late():
    return vv.STARTUP_WINDOW_S + 5


# ---------------------------------------------------------------- the schedule
def test_retry_delays_back_off_then_settle():
    assert [vv.retry_delay(i, True) for i in range(6)] == [10, 20, 40, 60, 60, 60]
    assert vv.retry_delay(0, False) == vv.retry_delay(9, False) == vv.SLOW_RETRY_S


def test_about_a_dozen_tries_fit_in_the_quiet_period():
    t, n = 0, 0
    while t < vv.STARTUP_WINDOW_S:
        t += vv.retry_delay(n, True)
        n += 1
    assert 10 <= n <= 14


def test_the_quiet_period_is_measured_from_the_start():
    assert vv.in_window(SimpleNamespace(_t0=time.time() - 5))
    assert not vv.in_window(SimpleNamespace(_t0=time.time() - _late()))
    assert not vv.in_window(SimpleNamespace())
    assert not vv.in_window(SimpleNamespace(_t0=None))


def test_the_notice_text_names_the_slow_retry_interval():
    assert 'every %d minutes' % (vv.SLOW_RETRY_S // 60) in vv.PROFILE_OFF_MSG
    assert 'find box' in vv.PROFILE_OFF_MSG


# ---------------------------------------------------------------- profile updates
def test_a_refusal_in_the_quiet_period_shows_no_notice_and_tries_again():
    calls = []
    ctl = _ctl(ERR, calls, age=30)
    assert vv.push_editors(ctl, [{'id': 'A'}]) is False
    assert 'profile' not in ctl.poly.Notices
    assert not getattr(ctl, '_profile_off', False) and ctl._profile_wait
    assert len(FakeTimer.made) == 1 and FakeTimer.made[0].delay == 10 and FakeTimer.made[0].started
    n = len(calls)
    assert n == 2                                            # the refused update, then one heal attempt
    assert vv.push_editors(ctl, [{'id': 'B'}]) is False
    assert len(calls) == n                                   # no more requests until the retry
    assert len(FakeTimer.made) == 1                          # one timer at a time


def test_an_exception_in_the_quiet_period_is_waited_out_too():
    calls = []
    ctl = _ctl(BrokenPipeError('EPIPE'), calls, age=30)
    assert vv.push_editors(ctl, [{'id': 'A'}]) is False
    assert 'profile' not in ctl.poly.Notices and ctl._profile_wait


def test_after_the_quiet_period_the_notice_comes_and_slow_tries_go_on():
    calls = []
    ctl = _ctl(ERR, calls, age=_late())
    assert vv.push_editors(ctl, [{'id': 'A'}]) is False
    assert ctl._profile_off and 'Request failed with status code 404' in ctl.poly.Notices['profile']
    assert FakeTimer.made[-1].delay == vv.SLOW_RETRY_S


def test_a_retry_reads_again_and_lets_profile_updates_try_again(monkeypatch):
    ran = []
    monkeypatch.setattr(vv, '_spawn', lambda ctl, fn, *a: ran.append((fn, a)))
    ctl = _ctl(ERR, [], age=30)
    vv.push_editors(ctl, [{'id': 'A'}])
    assert ctl._profile_wait
    t = FakeTimer.made[0]
    t.fn(*t.args)
    assert ctl._wait_timer is None and ctl._profile_wait is False
    assert ran == [(vv.recompute, (ctl, True, True))]


def test_a_timer_that_is_no_longer_needed_does_nothing(monkeypatch):
    ran = []
    monkeypatch.setattr(vv, '_spawn', lambda ctl, fn, *a: ran.append(fn))
    ctl = _ctl(OK, [], age=30, _wait_timer=object(), _wait_tries=3)
    vv._retry_fire(ctl)
    assert ran == [] and ctl._wait_tries == 0 and ctl._wait_timer is None


def test_a_slow_retry_lets_updates_try_again_after_the_notice(monkeypatch):
    ran = []
    monkeypatch.setattr(vv, '_spawn', lambda ctl, fn, *a: ran.append(fn))
    ctl = _ctl(ERR, [], age=_late(), _profile_off=True, _profile_fails=1)
    vv._retry_fire(ctl)
    assert ctl._profile_off is False and ctl._profile_fails == 0 and ran == [vv.recompute]


def test_success_clears_the_notice_a_slow_retry_left_behind():
    calls = []
    ctl = _ctl(OK, calls, age=_late(), _profile_note=True, _profile_fails=1)
    ctl.poly.Notices['profile'] = 'old'
    assert vv.push_editors(ctl, [{'id': 'A'}]) is True
    assert 'profile' not in ctl.poly.Notices


# ---------------------------------------------------------------- reading the eisy
def test_a_read_failure_in_the_quiet_period_shows_no_banner():
    ctl = _ctl(OK, [], age=20)
    vv.conn_failed(ctl, RuntimeError('[Errno 32] Broken pipe'))
    assert 'conn' not in ctl.poly.Notices
    assert ctl._read_wait is True
    assert len(FakeTimer.made) == 1 and FakeTimer.made[0].delay == 10


def test_a_login_problem_is_shown_at_once():
    ctl = _ctl(OK, [], age=20)
    vv.conn_failed(ctl, RuntimeError('/rest/nodes returned HTTP 401 (login rejected)'))
    assert 'Allow API Access' in ctl.poly.Notices['conn']
    assert FakeTimer.made == [] and ctl._read_wait is False
    vv.conn_failed(ctl, RuntimeError('no eisy login information yet'))
    assert FakeTimer.made == []


def test_a_read_failure_after_the_quiet_period_shows_the_banner_and_keeps_trying():
    ctl = _ctl(OK, [], age=_late())
    vv.conn_failed(ctl, RuntimeError('boom'))
    assert 'boom' in ctl.poly.Notices['conn']
    assert FakeTimer.made[0].delay == vv.SLOW_RETRY_S


def test_without_a_login_no_retry_is_scheduled():
    ctl = _ctl(OK, [], age=20, _isy=None)
    vv.conn_failed(ctl, RuntimeError('boom'))
    assert FakeTimer.made == []


def _nodes(n):
    return SimpleNamespace(ts=time.time(),
                           nodes={'n001_%03d' % i: {'name': 'Node %d' % i, 'props': [], 'nodedef': '',
                                                    'family': 1, 'instance': 1} for i in range(n)},
                           profile={}, defs={1: {}, 2: {}}, vals={1: {}, 2: {}}, warnings=[])


def _view_attrs():
    view = SimpleNamespace(text='', search='', level=0, rows=[], trig=[], page=1, summary=vv.HELP,
                           nodes=0, warnings=[])
    return dict(_view=view, _node_choices=list(vv.NODE_FIXED), _search_choices=list(vv.SEARCH_FIXED),
                _retries=0, _data=None)


def test_a_failed_first_read_is_waited_out_and_then_ends_cleanly(monkeypatch):
    monkeypatch.setattr(vv, '_save_state', lambda *a, **k: None)
    monkeypatch.setattr(vv, 'sync_params', lambda *a, **k: None)
    monkeypatch.setattr(vv, 'render', lambda *a, **k: None)
    monkeypatch.setattr(vv, '_spawn', lambda ctl, fn, *a: fn(*a))
    reads = []

    def fake_load(ctl, force=False):
        reads.append(force)
        if len(reads) == 1:
            raise RuntimeError('[Errno 32] Broken pipe')
        return _nodes(3)
    monkeypatch.setattr(vv, 'load_data', fake_load)
    calls = []
    ctl = _ctl(OK, calls, age=20, **_view_attrs())
    vv.recompute(ctl, True)
    assert ctl._read_wait and ctl._view.summary == vv.WAITING_SUMMARY
    assert 'conn' not in ctl.poly.Notices and len(FakeTimer.made) == 1
    t = FakeTimer.made[0]
    t.fn(*t.args)                                            # the retry timer goes off
    assert reads == [True, True]
    assert not ctl._read_wait and not ctl._profile_wait and not vv._needs_retry(ctl)
    assert any(c.get('editors') and c['editors'][0]['id'] == 'vnode' for c in calls)
    assert ctl._wait_tries == 0 and len(FakeTimer.made) == 1  # nothing more is scheduled
    assert ctl._view.summary.startswith(vv.HELP)


def test_a_refused_push_in_the_quiet_period_is_retried_until_it_works(monkeypatch):
    monkeypatch.setattr(vv, '_save_state', lambda *a, **k: None)
    monkeypatch.setattr(vv, 'sync_params', lambda *a, **k: None)
    monkeypatch.setattr(vv, 'render', lambda *a, **k: None)
    monkeypatch.setattr(vv, '_spawn', lambda ctl, fn, *a: fn(*a))
    monkeypatch.setattr(vv, 'load_data', lambda ctl, force=False: _nodes(3))
    state = {'up': False}
    calls = []

    def upd(profile, options=None):
        calls.append(profile)
        if not state['up']:
            raise BrokenPipeError('EPIPE')
        return OK
    ctl = _ctl(OK, [], age=20, **_view_attrs())
    ctl.poly.updateJsonProfile = upd
    vv.recompute(ctl, True)
    assert ctl._profile_wait and 'profile' not in ctl.poly.Notices
    assert ctl._node_choices == vv.NODE_FIXED                 # the page keeps the entries it really shows
    assert len(FakeTimer.made) == 1
    state['up'] = True                                        # the eisy has finished starting
    t = FakeTimer.made[0]
    t.fn(*t.args)
    assert not vv._needs_retry(ctl) and len(ctl._node_choices) > len(vv.NODE_FIXED)
    assert len(FakeTimer.made) == 1


def test_reload_from_eisy_clears_the_waiting_flags(monkeypatch):
    monkeypatch.setattr(vv, 'recompute', lambda *a, **k: None)
    ctl = SimpleNamespace(_notes_done=True, _profile_off=True, _profile_wait=True, _profile_fails=3,
                          _wait_tries=5, _pushed={'A': 1}, _row_prev=['x'])
    vv.do_refresh(ctl)
    assert ctl._profile_wait is False and ctl._profile_off is False and ctl._wait_tries == 0


def test_stop_cancels_a_waiting_retry(monkeypatch):
    ran = []
    monkeypatch.setattr(vv, '_spawn', lambda ctl, fn, *a: ran.append(fn))
    ctl = _ctl(OK, [], age=20)
    vv.conn_failed(ctl, RuntimeError('x'))
    t = FakeTimer.made[0]
    vv.stop(ctl)
    assert t.cancelled and ctl._stopping
    vv._retry_fire(ctl)
    assert ran == []
    ctl._wait_timer = None
    vv._schedule_retry(ctl)
    assert len(FakeTimer.made) == 1                           # nothing new once stopping


# ---------------------------------------------------------------- the node list refresh (long poll)
def test_the_long_poll_re_reads_only_when_the_last_read_is_old(monkeypatch):
    ran = []
    monkeypatch.setattr(vv, '_spawn', lambda ctl, fn, *a: ran.append(fn))
    fresh = SimpleNamespace(ts=time.time() - 60)
    old = SimpleNamespace(ts=time.time() - vv.NODE_REFRESH_S - 1)
    ctl = _ctl(OK, [], age=7200, _started=True, _data=fresh)
    vv.on_long_poll(ctl)
    assert ran == []
    ctl._data = old
    vv.on_long_poll(ctl)
    assert ran == [vv.refresh_node_list]
    del ran[:]
    ctl._data = None                                          # nothing read yet: startup does that
    vv.on_long_poll(ctl)
    assert ran == []


def test_the_long_poll_stays_out_of_the_way_of_a_retry_or_a_stop(monkeypatch):
    ran = []
    monkeypatch.setattr(vv, '_spawn', lambda ctl, fn, *a: ran.append(fn))
    old = SimpleNamespace(ts=time.time() - vv.NODE_REFRESH_S - 1)
    for flag in ('_profile_off', '_profile_wait', '_read_wait', '_stopping'):
        ctl = _ctl(OK, [], age=7200, _started=True, _data=old)
        setattr(ctl, flag, True)
        vv.on_long_poll(ctl)
    ctl = _ctl(OK, [], age=7200, _started=False, _data=old)
    vv.on_long_poll(ctl)
    ctl = _ctl(OK, [], age=7200, _started=True, _data=old, _isy=None)
    vv.on_long_poll(ctl)
    assert ran == []


def test_a_new_node_reaches_the_dropdown(monkeypatch):
    calls = []
    monkeypatch.setattr(vv, 'load_data', lambda ctl, force=False: _nodes(3))
    ctl = _ctl(OK, calls, age=7200, _node_choices=vv.node_choices(_nodes(2)))
    vv.refresh_node_list(ctl)
    assert len(calls) == 1 and [e['id'] for e in calls[0]['editors']] == ['vnode']
    assert len(ctl._node_choices) == len(vv.node_choices(_nodes(3)))
    names = calls[0]['editors'][0]['ranges'][0]['names'].values()
    assert any(n.startswith('Node 2 (n001_002)') for n in names)


def test_an_unchanged_node_list_sends_nothing(monkeypatch):
    calls = []
    monkeypatch.setattr(vv, 'load_data', lambda ctl, force=False: _nodes(3))
    ctl = _ctl(OK, calls, age=7200, _node_choices=vv.node_choices(_nodes(3)))
    vv.refresh_node_list(ctl)
    assert calls == []


def test_a_refused_dropdown_update_keeps_the_entries_the_page_shows(monkeypatch):
    monkeypatch.setattr(vv, 'load_data', lambda ctl, force=False: _nodes(3))
    old = vv.node_choices(_nodes(2))
    ctl = _ctl(ERR, [], age=7200, _node_choices=list(old))
    vv.refresh_node_list(ctl)
    assert ctl._node_choices == old


def test_a_failed_background_read_is_quiet(monkeypatch):
    def boom(ctl, force=False):
        raise RuntimeError('boom')
    monkeypatch.setattr(vv, 'load_data', boom)
    calls = []
    old = vv.node_choices(_nodes(2))
    ctl = _ctl(OK, calls, age=7200, _node_choices=list(old))
    vv.refresh_node_list(ctl)
    assert calls == [] and ctl._node_choices == old and dict(ctl.poly.Notices) == {}


def test_after_a_heal_the_page_is_redrawn(monkeypatch):
    redraws = []
    monkeypatch.setattr(vv, 'recompute', lambda *a, **k: redraws.append(a))
    monkeypatch.setattr(vv, 'load_data', lambda ctl, force=False: _nodes(3))
    n = {'calls': 0}

    def upd(profile, options=None):
        n['calls'] += 1
        return ERR if n['calls'] == 1 else OK
    ctl = SimpleNamespace(poly=SimpleNamespace(updateJsonProfile=upd, Notices=Notices()), _isy=object(),
                          _t0=None, _viewer=None, _stopping=False,
                          _node_choices=vv.node_choices(_nodes(2)), _pushed={'A': 1})
    vv.refresh_node_list(ctl)
    assert redraws == [(ctl, False)] and ctl._healed is False
