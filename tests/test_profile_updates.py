import os
import sys
from types import SimpleNamespace

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import varview as vv  # noqa: E402

ERR = {'error': True, 'message': 'Request failed with status code 404', 'requestId': 'abc'}
OK = {'success': True, 'requestId': 'abc'}


class Notices(dict):
    def delete(self, key):
        self.pop(key, None)


def _ctl(reply, calls, **extra):
    def upd(profile, options=None):
        calls.append(profile)
        if isinstance(reply, Exception):
            raise reply
        return reply
    base = dict(poly=SimpleNamespace(updateJsonProfile=upd, Notices=Notices()))
    base.update(extra)
    return SimpleNamespace(**base)


def test_the_eisys_own_message_is_kept():
    t = vv.profile_error_text(ERR)
    assert 'Request failed with status code 404' in t and "'error': True" in t
    assert 'abc' not in t
    assert 'no message given' in vv.profile_error_text({'error': True})


def test_a_refusal_is_reported_in_full_and_stops_further_updates():
    calls = []
    ctl = _ctl(ERR, calls)
    assert vv.push_editors(ctl, [{'id': 'A'}]) is False
    assert ctl._profile_off is True
    note = ctl.poly.Notices['profile']
    assert 'Request failed with status code 404' in note and 'find box' in note
    assert len(calls) == 2 and 'nodedefs' in calls[1]     # the refused update, then one heal attempt
    assert vv.push_editors(ctl, [{'id': 'B'}]) is False
    assert len(calls) == 2                                # no further request


def test_an_exception_counts_as_a_refusal_too():
    calls = []
    ctl = _ctl(TimeoutError('no reply in 10 seconds'), calls)
    assert vv.push_editors(ctl, [{'id': 'A'}]) is False and ctl._profile_off is True
    assert 'no reply in 10 seconds' in ctl.poly.Notices['profile']


def test_success_clears_an_earlier_notice():
    calls = []
    ctl = _ctl(OK, calls, _profile_note=True, _profile_fails=0)
    ctl.poly.Notices['profile'] = 'old'
    assert vv.push_editors(ctl, [{'id': 'A'}]) is True
    assert 'profile' not in ctl.poly.Notices and ctl._profile_note is False


def test_push_changed_sends_only_new_or_changed_editors():
    calls = []
    ctl = _ctl(OK, calls)
    a, b = {'id': 'A', 'v': 1}, {'id': 'B', 'v': 1}
    assert vv.push_changed(ctl, [a, b]) is True
    assert [e['id'] for e in calls[0]['editors']] == ['A', 'B']
    assert vv.push_changed(ctl, [a, b]) is True and len(calls) == 1
    assert vv.push_changed(ctl, [a, {'id': 'B', 'v': 2}]) is True
    assert [e['id'] for e in calls[1]['editors']] == ['B']


def test_a_refused_push_is_not_remembered_as_sent():
    calls = []
    ctl = _ctl(ERR, calls)
    assert vv.push_changed(ctl, [{'id': 'A'}]) is False
    assert ctl._pushed == {}


def _data():
    return SimpleNamespace(nodes={'n001_x': {'name': 'X'}})


def test_dropdown_entries_follow_what_the_page_can_show():
    rows = [{'lab': 'Status'}]
    ctl = _ctl(ERR, [], _node_choices=list(vv.NODE_FIXED), _search_choices=list(vv.SEARCH_FIXED))
    vv.refresh_choices(ctl, _data(), rows)
    assert ctl._node_choices == vv.NODE_FIXED and ctl._search_choices == vv.SEARCH_FIXED
    ctl = _ctl(OK, [], _node_choices=list(vv.NODE_FIXED), _search_choices=list(vv.SEARCH_FIXED))
    vv.refresh_choices(ctl, _data(), rows)
    assert len(ctl._node_choices) > len(vv.NODE_FIXED)
    assert len(ctl._search_choices) > len(vv.SEARCH_FIXED)


def _page_ctl(sets, rows=()):
    node = SimpleNamespace(setDriver=lambda *a, **k: sets.append((a[0], a[1], k.get('text'))))
    view = SimpleNamespace(rows=list(rows), page=1, summary=vv.HELP, search='', level=0, nodes=0)
    return _ctl(OK, [], _viewer=node, _notes_done=True, _flip=1, _view=view)


def _r01(sets):
    return [v for d, v, _t in sets if d == 'R01']


def test_blank_lines_are_forced_to_refresh_once(monkeypatch):
    monkeypatch.setattr(vv, 'NOTE_PAUSE_S', 0)
    sets = []
    ctl = _page_ctl(sets)
    vv.render(ctl)
    first = _r01(sets)
    assert len(first) == 2 and first[0] != 0 and first[1] == 0   # the value changes, so old text cannot stay
    del sets[:]
    vv.render(ctl)
    assert _r01(sets) == [0]                                      # still blank: nothing to force


def test_a_line_that_becomes_blank_is_forced_to_refresh(monkeypatch):
    monkeypatch.setattr(vv, 'NOTE_PAUSE_S', 0)
    sets = []
    ctl = _page_ctl(sets, rows=[{'sec': 's', 'desc': 'd', 'var': '${v}', 'cur': ''}])
    vv.render(ctl)
    assert _r01(sets)[-1] != 0
    del sets[:]
    ctl._view.rows = []
    vv.render(ctl)
    last = _r01(sets)
    assert len(last) == 2 and last[0] != 0 and last[1] == 0


def test_last_export_line_is_honest_at_startup(tmp_path):
    sets = []
    node = SimpleNamespace(setDriver=lambda *a, **k: sets.append((a[0], k.get('text'))))
    ctl = _ctl(OK, [], _viewer=node, files_dir=str(tmp_path / 'files'), _flip=1)
    vv.init_export_line(ctl)
    assert sets == [('LAST_EXPORT', vv.NOTHING_EXPORTED)]
    (tmp_path / 'files' / vv.EXPORT_NAME).write_text('x')
    del sets[:]
    vv.init_export_line(ctl)
    assert sets == []                                             # a real export file: leave the line alone


def test_startup_line_sends_no_profile_update_when_asked_not_to(tmp_path):
    calls = []
    node = SimpleNamespace(setDriver=lambda *a, **k: None)
    ctl = _ctl(OK, calls, _viewer=node, files_dir=str(tmp_path / 'f'), _flip=1)
    vv.init_export_line(ctl, push=False)
    assert calls == []
    vv.init_export_line(ctl)
    assert len(calls) == 1


def test_reload_from_eisy_lets_profile_updates_try_again(monkeypatch):
    monkeypatch.setattr(vv, 'recompute', lambda *a, **k: None)
    ctl = SimpleNamespace(_notes_done=True, _profile_off=True, _profile_fails=3, _pushed={'A': 1},
                          _row_prev=['x'])
    vv.do_refresh(ctl)
    assert ctl._profile_off is False and ctl._profile_fails == 0
    assert ctl._pushed == {} and ctl._row_prev is None and ctl._notes_done is False


def test_the_plugin_version_is_known():
    assert isinstance(vv.PLUGIN_VERSION, str) and vv.PLUGIN_VERSION
