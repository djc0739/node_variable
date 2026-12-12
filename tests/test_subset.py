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


def _expand(subset):
    '''What eisy-ui does with a subset: split on commas, expand a-b ranges.'''
    out = []
    for part in subset.split(','):
        if '-' in part:
            a, b = part.split('-')
            out += list(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out


def _choices(n):
    return [('Name %d (n001_x%d)' % (i, i), 'a%d' % i) for i in range(n)]


def test_short_lists_stay_lists_and_long_ones_become_a_range():
    assert vv.subset_text(1) == '0'
    assert vv.subset_text(2) == '0,1'
    assert vv.subset_text(4) == '0,1,2,3'
    for n in (281, 400, 1500, 2000):
        assert vv.subset_text(n) == '0-%d' % (n - 1)


def test_every_subset_expands_to_exactly_the_entries():
    for n in (1, 2, 3, 70, 71, 100, 281, 400, 1500, 2000):
        assert _expand(vv.subset_text(n)) == list(range(n)), n


def test_subset_never_gets_near_the_eisys_limit():
    # the eisy refused a runtime update whose subset text was longer than about 1,010 characters
    for n in range(1, 5001):
        assert len(vv.subset_text(n)) <= 900, n


def test_choice_editor_uses_the_range_form_for_a_long_list():
    r = vv.choice_editor('vnode', _choices(400))['ranges'][0]
    assert r['subset'] == '0-399' and len(r['names']) == 400
    assert r['names']['399'].startswith('Name 399')
    r = vv.choice_editor('vnode', _choices(3))['ranges'][0]
    assert r['subset'] == '0,1,2'


def test_the_node_dropdown_is_capped_and_the_page_says_so():
    nodes = {'n001_%04d' % i: {'name': 'Node %04d' % i} for i in range(vv.MAX_CHOICES + 500)}
    d = SimpleNamespace(nodes=nodes)
    ch = vv.node_choices(d)
    assert len(ch) == vv.MAX_CHOICES and ch[:4] == vv.NODE_FIXED
    note = vv.cap_note(d)
    listed = vv.MAX_CHOICES - len(vv.NODE_FIXED) - 1          # one 'All n001 nodes' line
    assert 'lists %d of %d nodes' % (listed, len(nodes)) in note
    assert vv._show(vv.HELP + note) == vv.HELP + note         # not shortened or altered on the page
    small = SimpleNamespace(nodes={'n001_a': {'name': 'A'}})
    assert vv.cap_note(small) == ''


def test_the_startup_profile_is_available_for_the_heal():
    doc = vv.startup_profile()
    assert doc and doc['nodedefs'] and doc['editors']


def _sticky(calls, retry_ok=True):
    '''A slot that refuses everything until the startup profile (it has nodedefs) is sent again.'''
    state = {'stuck': True}

    def upd(profile, options=None):
        calls.append(profile)
        if 'nodedefs' in profile:
            state['stuck'] = False
            return OK
        if state['stuck'] or not retry_ok:
            state['stuck'] = True
            return ERR
        return OK
    return upd


def _ctl_with(upd, **extra):
    base = dict(poly=SimpleNamespace(updateJsonProfile=upd, Notices=Notices()))
    base.update(extra)
    return SimpleNamespace(**base)


def test_a_refused_update_is_healed_with_the_startup_profile_and_retried():
    calls = []
    ctl = _ctl_with(_sticky(calls))
    assert vv.push_editors(ctl, [{'id': 'A'}]) is True
    assert len(calls) == 3
    assert calls[0] == {'editors': [{'id': 'A'}]}
    assert 'nodedefs' in calls[1]
    assert calls[2] == {'editors': [{'id': 'A'}]}
    assert getattr(ctl, '_profile_off', False) is False and 'profile' not in ctl.poly.Notices
    assert ctl._healed is True and ctl._pushed == {}


def test_the_heal_is_tried_once_and_then_the_plugin_stops_and_says_so():
    calls = []
    ctl = _ctl_with(_sticky(calls, retry_ok=False))
    assert vv.push_editors(ctl, [{'id': 'A'}]) is False
    assert len(calls) == 3 and ctl._profile_off is True
    assert 'Request failed with status code 404' in ctl.poly.Notices['profile']
    assert vv.push_editors(ctl, [{'id': 'B'}]) is False
    assert len(calls) == 3


def test_the_live_dropdowns_are_sent_again_after_a_heal():
    calls = []
    ctl = _ctl_with(_sticky(calls), _node_choices=_choices(400), _search_choices=list(vv.SEARCH_FIXED))
    assert vv.push_editors(ctl, [{'id': 'R01'}]) is True
    retry = calls[2]['editors']
    assert [e['id'] for e in retry] == ['R01', 'vnode']       # the search list is still the fixed one
    assert retry[1]['ranges'][0]['subset'] == '0-399'


def test_editors_not_in_the_refused_push_are_sent_again_after_a_heal():
    calls = []
    ctl = _ctl_with(_sticky(calls))
    a, b = {'id': 'A', 'v': 1}, {'id': 'B', 'v': 1}
    ctl._pushed = {'B': b}
    assert vv.push_changed(ctl, [a, b]) is True
    assert [list(c) for c in calls][-1] == ['editors'] and calls[-1]['editors'] == [b]
    assert ctl._pushed == {'A': a, 'B': b} and ctl._healed is False
