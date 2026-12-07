import json
import os
import sys
from types import SimpleNamespace

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import varview as vv  # noqa: E402

NODES_XML = '''<?xml version='1.0'?>
<nodes>
 <node flag='128' nodeDefId='zone'>
  <address>n002_zone_7</address><name>Zone 7</name><family instance='2'>10</family>
  <property id='ST' value='2' formatted='Short' uom='25' name='Physical Status'/>
  <property id='GV1' value='1' formatted='Normal' uom='25' name='Logical Status'/>
 </node>
 <node flag='128' nodeDefId='zone'>
  <address>n002_zone_70</address><name>Zone 70</name><family instance='2'>10</family>
 </node>
 <node flag='128' nodeDefId='area'>
  <address>n002_area_1</address><name>Area 1</name><family instance='2'>10</family>
  <property id='GV0' value='0' formatted='Disarmed' uom='25' name='Armed State'/>
 </node>
 <node flag='128' nodeDefId='DimmerLamp'>
  <address>11 22 AA 1</address><name>Lamp</name><family>1</family>
  <property id='ST' value='255' formatted='100%' uom='51'/>
 </node>
 <node flag='128' nodeDefId='mystery'>
  <address>n009_x</address><name>Mystery</name><family instance='9'>10</family>
 </node>
 <node flag='128' nodeDefId='varview'>
  <address>n014_viewer</address><name>Variable Viewer</name><family instance='14'>10</family>
 </node>
 <group><address>12345</address><name>A Scene</name></group>
</nodes>'''

PROFILE_RAW = {'families': [{'id': 10, 'instances': [{'id': 2, 'nodedefs': [
    {'id': 'zone', 'properties': [{'id': 'ST', 'name': 'Physical Status'},
                                  {'id': 'GV1', 'name': 'Logical Status'},
                                  {'id': 'GV2', 'name': 'Zone Voltage'}]}]}]}]}


def _data():
    return SimpleNamespace(nodes=vv.parse_nodes(NODES_XML), profile=vv.parse_profile(PROFILE_RAW),
                           defs={1: {1: 'Counter'}, 2: {}}, vals={1: {1: '5'}, 2: {3: '0'}},
                           warnings=[])


def test_parse_nodes_keeps_devices_only_and_properties():
    n = vv.parse_nodes(NODES_XML)
    assert set(n) == {'n002_zone_7', 'n002_zone_70', 'n002_area_1', '11 22 AA 1', 'n009_x', 'n014_viewer'}
    z = n['n002_zone_7']
    assert z['name'] == 'Zone 7' and z['nodedef'] == 'zone' and z['instance'] == 2
    assert [p['id'] for p in z['props']] == ['ST', 'GV1']
    assert z['props'][0]['formatted'] == 'Short'


def test_find_exact_beats_substring_and_prefix_star():
    n = vv.parse_nodes(NODES_XML)
    assert vv.find_nodes(n, 'n002_zone_7') == ['n002_zone_7']
    assert vv.find_nodes(n, 'zone 7') == ['n002_zone_7']          # exact name beats substring
    assert vv.find_nodes(n, 'one 7') == ['n002_zone_7', 'n002_zone_70']   # substring
    assert vv.find_nodes(n, 'N002_*') == ['n002_area_1', 'n002_zone_7', 'n002_zone_70']
    assert vv.find_nodes(n, 'nothing') == []
    assert vv.find_nodes(n, '') == []


def test_basic_level_has_only_plain_variables():
    d = _data()
    rows = vv.node_rows('n002_zone_7', d.nodes['n002_zone_7'], d.profile)
    vars_ = [r['var'] for r in rows]
    assert vars_ == ['${sys.node.n002_zone_7.name}', '${sys.node.n002_zone_7.addr}',
                     '${sys.node.n002_zone_7.ST}', '${sys.node.n002_zone_7.GV1}',
                     '${sys.node.n002_zone_7.GV2}']
    gv2 = rows[-1]
    assert gv2['cur'] == '(no value reported yet)' and gv2['desc'].endswith('Zone Voltage')
    assert rows[2]['cur'] == 'Short'


def test_level_one_adds_raw_only():
    d = _data()
    rows = vv.node_rows('n002_zone_7', d.nodes['n002_zone_7'], d.profile, 1)
    vars_ = [r['var'] for r in rows]
    assert '${sys.node.n002_zone_7.ST.raw}' in vars_
    assert not any('uom' in x for x in vars_)
    assert not any('#' in x for x in vars_)
    assert len(vars_) == 2 + 3 * 2


def test_there_are_two_detail_levels_and_page_rows_never_have_a_number_sign():
    assert vv.LEVEL_NAMES == ['Basic', 'Plus raw values']
    d = _data()
    for level in (0, 1):
        rows, *_ = vv.select_rows(d, 'all', level)
        assert not any('#' in r['var'] for r in rows)
        rows, *_ = vv.select_rows(d, 'n002_zone_7', level)
        assert not any('#' in r['var'] for r in rows)
    assert not any('#' in t for _label, t in vv.SEARCH_FIXED)


def test_trigger_rows_are_one_line_per_name_or_property():
    d = _data()
    rows = vv.trigger_rows(d.nodes, d.profile, ['n002_zone_7', 'n002_area_1'])
    assert [r['var'] for r in rows] == ['${sys.node.#.name}', '${sys.node.#.addr}', '${sys.node.#.ST}',
                                        '${sys.node.#.GV1}', '${sys.node.#.GV2}', '${sys.node.#.GV0}']
    assert all(r['sec'] == vv.TRIGGER_SEC for r in rows)
    assert rows[2]['desc'] == 'Physical Status (triggering node)'
    assert vv.trigger_rows(d.nodes, d.profile, []) == []
    # the same property id with different names on different nodes is listed once, with both names
    def node(label):
        return {'name': 'N', 'nodedef': 'x', 'family': 1, 'instance': 1,
                'props': [{'id': 'ST', 'value': '1', 'formatted': '1', 'uom': '', 'name': label}]}
    rows = vv.trigger_rows({'a': node('Foo'), 'b': node('Bar')}, {}, ['a', 'b'])
    assert [r['var'] for r in rows] == ['${sys.node.#.name}', '${sys.node.#.addr}', '${sys.node.#.ST}']
    assert rows[2]['desc'] == 'Foo / Bar (triggering node)'


def test_reported_only_properties_still_listed_without_profile():
    d = _data()
    rows = vv.node_rows('11 22 AA 1', d.nodes['11 22 AA 1'], {})
    assert '${sys.node.11 22 AA 1.ST}' in [r['var'] for r in rows]


def test_incomplete_detects_nodes_with_no_properties():
    d = _data()
    assert vv.incomplete(d, ['n009_x', 'n002_zone_7', 'n002_zone_70']) == ['n009_x']
    assert vv.incomplete(d, ['n002_zone_7']) == []


def test_select_keywords_and_no_match():
    d = _data()
    rows, summary, n, addrs = vv.select_rows(d, 'system')
    assert [r['var'] for r in rows][:2] == ['${sys.date}', '${sys.time}'] and len(rows) == 10
    rows, summary, n, addrs = vv.select_rows(d, 'variables')
    assert [r['var'] for r in rows] == ['${var.1.1}', '${var.2.3}']
    assert rows[0]['desc'] == 'Integer variable 1: Counter' and rows[0]['cur'] == '5'
    rows, summary, n, addrs = vv.select_rows(d, 'all')
    assert n == 6 and any(r['var'] == '${sys.date}' for r in rows)
    rows, summary, n, addrs = vv.select_rows(d, 'zzz')
    assert rows == [] and 'No node matches zzz' in summary and addrs == []
    assert chr(34) not in summary
    rows, summary, n, addrs = vv.select_rows(d, 'n002_zone_7')
    assert n == 1 and summary == 'Zone 7 (n002_zone_7)' and addrs == ['n002_zone_7']
    rows, summary, n, addrs = vv.select_rows(d, 'n002_*')
    assert n == 3 and summary.startswith('3 nodes match n002_*') and chr(34) not in summary
    rows, summary, n, addrs = vv.select_rows(d, '')
    assert rows == [] and summary == vv.HELP


def test_filter_rows():
    d = _data()
    rows, *_ = vv.select_rows(d, 'n002_zone_7', 1)
    assert len(vv.filter_rows(rows, '')) == len(rows)
    raw = vv.filter_rows(rows, '.RAW')
    assert len(raw) == 3 and all(r['var'].endswith('.raw}') for r in raw)
    assert [r['var'] for r in vv.filter_rows(rows, 'logical')][0] == '${sys.node.n002_zone_7.GV1}'
    assert vv.filter_rows(rows, 'zzzz') == []


def test_raw_search_at_basic_explains_itself():
    d = _data()
    rows, *_ = vv.select_rows(d, 'n002_zone_7', 0)
    assert vv.filter_rows(rows, '.raw}') == []
    assert 'Detail Level Plus' in vv.no_match_note('.raw}', 0)
    assert 'Detail Level' not in vv.no_match_note('.raw}', 1)
    assert vv.no_match_note('zzz', 0) == ' - nothing matches the search'


def test_paging_numbering_and_display_texts():
    rows = [{'sec': 's', 'desc': 'd%d' % i, 'var': '${v%d}' % i, 'cur': 'c' if i % 2 else ''}
            for i in range(12)]
    assert vv.page_count(12) == 2 and vv.page_count(0) == 1
    assert vv.page_label(12, 2) == '2 of 2' and vv.page_label(0, 1) == '-'
    p1 = vv.page_texts(rows, 1)
    assert len(p1) == vv.ROWS and p1[0] == '1 of 12: d0' and p1[1] == '${v0}'
    assert p1[2] == '2 of 12: d1 - c'
    p2 = vv.page_texts(rows, 2)
    assert p2[0] == '11 of 12: d10' and p2[2] == '12 of 12: d11 - c' and p2[4:] == [''] * (vv.ROWS - 4)


def test_names_editor_shape():
    e = vv.names_editor('VROW02', '${sys.node.x.ST}')
    r = e['ranges'][0]
    assert e['id'] == 'VROW02' and r['uom'] == '25' and r['subset'] == '0,1,2'
    assert r['names']['1'] == r['names']['2'] == '${sys.node.x.ST}' and r['names']['0'] == '-'
    assert vv.names_editor('X', '')['ranges'][0]['names']['1'] == '-'
    assert len(vv.names_editor('X', 'a' * 500)['ranges'][0]['names']['1']) == vv.TEXT_MAX


def test_display_text_drops_characters_eisy_ui_mangles():
    raw = 'Bob' + chr(39) + 's ' + chr(34) + 'Lamp' + chr(34) + ' & Fan <1>'
    assert vv._safe(raw) == 'Bobs Lamp  and  Fan (1)'
    assert vv._safe('Area = Armed') == 'Area - Armed'
    assert vv._label('a # b') == 'a  b' and len(vv._label('x' * 300)) == vv.LABEL_MAX
    rows = [{'sec': 's', 'desc': 'Say ' + chr(34) + 'hi' + chr(34) + ' = ok', 'var': '${v}', 'cur': ''}]
    assert vv.page_texts(rows, 1)[0] == '1 of 1: Say hi - ok'


def test_format_text_ends_with_the_number_sign_forms():
    d = _data()
    rows, summary, _, addrs = vv.select_rows(d, 'n002_area_1', 1)
    trig = vv.trigger_rows(d.nodes, d.profile, addrs)
    txt = vv.format_text(rows, 'n002_area_1', summary, ['example warning'], when='T', level=1, search='',
                         trig=trig)
    assert 'Selection: Area 1 (n002_area_1)' in txt and 'Note: example warning' in txt
    assert 'Detail level: Plus raw values' in txt
    assert '== Node Area 1 (n002_area_1) ==' in txt and '== Triggering node forms ==' in txt
    assert '${sys.node.n002_area_1.GV0}' in txt and '= Disarmed' in txt
    assert '${sys.node.#.name}' in txt and '${sys.node.#.GV0}' in txt and 'Network Resources' in txt
    assert txt.index('== Triggering node forms ==') > txt.index('${sys.node.n002_area_1.GV0.raw}')
    assert chr(92) + '#' not in txt
    assert 'uom' not in txt
    assert 'Search:' not in txt
    assert 'Search: foo' in vv.format_text(rows, 'x', 's', when='T', search='foo')
    assert '== Triggering' not in vv.format_text(rows, 'x', 's', when='T')


def test_cmd_text_variants():
    assert vv._cmd_text({'cmd': 'NODE', 'value': ' 3 '}) == '3'
    assert vv._cmd_text({'cmd': 'NODE', 'query': {'Node.uom25': '5'}}) == '5'
    assert vv._cmd_text({'cmd': 'NODE'}) == ''
    assert vv._cmd_text(None) == ''


def test_node_choices_groups_and_nodes():
    ch = vv.node_choices(_data())
    assert ch[:4] == vv.NODE_FIXED
    assert ch[4] == ('All n002 nodes (3)', 'n002_*') and ch[5] == ('All n009 nodes (1)', 'n009_*')
    assert ch[6] == ('All n014 nodes (1)', 'n014_*')
    assert ch[7] == ('Area 1 (n002_area_1)', 'n002_area_1')
    assert ('Lamp (11 22 AA 1)', '11 22 AA 1') in ch and len(ch) == 4 + 3 + 6
    d = _data()
    for label, text in ch[4:]:
        assert vv.find_nodes(d.nodes, text), label


def test_search_choices_fixed_plus_property_names():
    d = _data()
    rows, *_ = vv.select_rows(d, 'n002_zone_7', 1)
    ch = vv.search_choices(rows)
    assert ch[:len(vv.SEARCH_FIXED)] == vv.SEARCH_FIXED
    assert [t for _l, t in ch[len(vv.SEARCH_FIXED):]] == ['Logical Status', 'Physical Status', 'Zone Voltage']
    # a property-name pick keeps that property's plain and raw rows
    assert len(vv.filter_rows(rows, 'Zone Voltage')) == 2
    assert len(vv.filter_rows(rows, '.name}')) == 1 and len(vv.filter_rows(rows, '.raw}')) == 3
    assert vv.search_choices([]) == vv.SEARCH_FIXED


def test_pick_choice_by_index():
    ch = vv.NODE_FIXED
    assert vv.pick_choice(ch, {'cmd': 'NODE', 'value': '0'}) == ''
    assert vv.pick_choice(ch, {'cmd': 'NODE', 'value': '1'}) == 'system'
    assert vv.pick_choice(ch, {'cmd': 'NODE', 'value': 3}) == 'all'
    assert vv.pick_choice(ch, {'cmd': 'NODE', 'value': '4'}) is None
    assert vv.pick_choice(ch, {'cmd': 'NODE', 'value': 'abc'}) is None
    assert vv.pick_choice(ch, {'cmd': 'NODE'}) is None


def test_choice_editor_shape():
    e = vv.choice_editor('vnode', [('A & B', 'a'), ('C', 'c')])
    r = e['ranges'][0]
    assert e['id'] == 'vnode' and r['uom'] == '25' and r['subset'] == '0,1'
    assert r['names'] == {'0': 'A  and  B', '1': 'C'}


def test_static_profile_dropdowns_and_notes_match_code():
    path = os.path.join(HERE, 'profile.json')
    if not os.path.exists(path):
        return
    with open(path, encoding='utf-8') as fh:
        prof = json.load(fh)
    eds = {e['id']: e for e in prof['editors']}
    assert eds['vnode'] == vv.choice_editor('vnode', vv.NODE_FIXED)
    assert eds['vsearch'] == vv.choice_editor('vsearch', vv.SEARCH_FIXED)
    names = eds['vdetail']['ranges'][0]['names']
    assert len(names) == len(vv.LEVEL_NAMES)
    assert [names[str(i)] for i in range(len(vv.LEVEL_NAMES))] == vv.LEVEL_NAMES
    assert eds['vnote1']['ranges'][0]['names']['1'] == vv.NOTE1_TEXT
    assert eds['vnote2']['ranges'][0]['names']['1'] == vv.NOTE2_TEXT
    nd = [n for n in prof['nodedefs'] if n['id'] == 'varview'][0]
    cmds = {c['id']: c for c in nd['cmds']['accepts']}
    assert cmds['NODE']['parameters'][0]['editor'] == 'vnode'
    assert cmds['SEARCH']['parameters'][0]['editor'] == 'vsearch'
    assert cmds['DETAIL']['parameters'][0]['editor'] == 'vdetail'


def test_note_text_has_no_character_the_core_escapes():
    assert vv.NOTE2_TEXT == 'Replace the node address with the number sign to indicate the node that ran the program.'
    for txt in (vv.NOTE1_TEXT, vv.NOTE2_TEXT):
        assert not any(c in txt for c in '#=&' + chr(34) + chr(39))
        assert vv._show(txt) == txt
        assert 'uom' not in txt.lower() and 'hash' not in txt.lower()


def test_notes_change_value_so_the_core_takes_the_new_text(monkeypatch):
    monkeypatch.setattr(vv, 'NOTE_PAUSE_S', 0)
    calls = []
    node = SimpleNamespace(setDriver=lambda *a, **k: calls.append((a, k)))
    ctl = SimpleNamespace(_viewer=node, _notes_done=False)
    vv.set_notes(ctl)
    assert ctl._notes_done is True
    assert [(c[0][0], c[0][1]) for c in calls] == [('NOTE1', 0), ('NOTE2', 0), ('NOTE1', 1), ('NOTE2', 1)]
    assert calls[2][1]['text'] == vv.NOTE1_TEXT and calls[3][1]['text'] == vv.NOTE2_TEXT
    assert all(c[1]['force'] is True for c in calls)


def test_param_changes_applies_person_edits_and_ignores_only_fresh_echoes():
    echo = {'find': [], 'search': []}
    assert vv.param_changes('A', '', 'B', '', echo, now=100) == {'find': 'B'}
    assert vv.param_changes('A', '', '', '', echo, now=100) == {'find': ''}   # clearing the box clears the viewer
    assert vv.param_changes('A', 'x', 'A', 'y', echo, now=100) == {'search': 'y'}
    echo['find'] = [('A', 100.0), ('B', 101.0)]                                # plugin wrote A then B
    assert vv.param_changes('B', '', 'A', '', echo, now=102) == {}            # fresh late echo of A
    assert echo['find'] == [('A', 100.0), ('B', 101.0)]
    # a stale remembered empty value (an earlier None pick) must not swallow a later clear
    echo['find'] = [('', 100.0)]
    assert vv.param_changes('Z', '', '', '', echo, now=100 + vv.ECHO_TTL_S + 1) == {'find': ''}
    assert echo['find'] == []
    echo['find'] = [('B', 100.0)]
    assert vv.param_changes('B', '', 'B', '', echo, now=101) == {}            # box caught up
    assert echo['find'] == []


def test_sync_params_mirrors_the_viewer_into_the_boxes():
    writes = []

    class Fake:
        def __init__(self):
            self.d = {}

        def get(self, k, default=None):
            return self.d.get(k, default)

        def __setitem__(self, k, v):
            writes.append((k, v))
            self.d[k] = v

    ctl = SimpleNamespace(_params=Fake(), _echo={'find': [], 'search': []},
                          _view=SimpleNamespace(text='n002_zone_7', search=''))
    vv.sync_params(ctl)
    assert writes == [('find', 'n002_zone_7')] and [x for x, _t in ctl._echo['find']] == ['n002_zone_7']
    vv.sync_params(ctl)
    assert len(writes) == 1                                                    # nothing new to write
    ctl._view.text = ''
    vv.sync_params(ctl)
    assert writes[-1] == ('find', '') and [x for x, _t in ctl._echo['find']] == ['n002_zone_7', '']
    for i in range(20):
        ctl._view.text = 'n%d' % i
        vv.sync_params(ctl)
    assert len(ctl._echo['find']) == vv.ECHO_KEEP


def test_export_goes_to_the_files_folder_with_the_number_sign_forms(tmp_path):
    d = _data()
    rows, summary, _n, addrs = vv.select_rows(d, 'n002_area_1', 0)
    view = SimpleNamespace(text='', search='', level=0, rows=rows, summary=summary, warnings=[],
                           trig=vv.trigger_rows(d.nodes, d.profile, addrs))
    ctl = SimpleNamespace(files_dir=str(tmp_path / 'files'), _view=view, _viewer=None)
    assert vv._out_dir(ctl).endswith('files')
    vv.do_export(ctl)
    with open(os.path.join(ctl.files_dir, vv.EXPORT_NAME), encoding='utf-8') as fh:
        txt = fh.read()
    assert vv.EXPORT_NAME == 'notify_vars.txt'
    assert '${sys.node.n002_area_1.GV0}' in txt and '${sys.node.#.GV0}' in txt
    assert '== Triggering node forms ==' in txt


def test_export_message_carries_the_time_so_a_repeat_export_looks_new():
    a = vv.export_message(17, 17, when='13:00:54')
    b = vv.export_message(17, 17, when='13:05:10')
    assert a == 'Saved 13:00:54 to files/notify_vars.txt (17 variables, 17 number sign forms)'
    assert a != b
    assert vv.export_message(3, 0, when='01:02:03') == 'Saved 01:02:03 to files/notify_vars.txt (3 variables)'
    # nothing the core escapes, and it survives the display-text clean-up unchanged
    assert vv._show(a) == a and not any(c in a for c in '#=&' + chr(34) + chr(39))
    assert len(vv.export_message(1, 1)) < vv.TEXT_MAX


def test_files_changed_is_logged_only_and_tolerates_odd_input(tmp_path):
    keep = tmp_path / 'notify_vars.txt'
    keep.write_text('keep me')
    vv.on_files_changed(None, [{'op': 'created', 'path': '/a.txt', 'type': 'file'},
                               {'op': 'renamed', 'path': '/a.txt', 'type': 'file', 'newPath': '/b.txt'},
                               'junk', None])
    vv.on_files_changed(None, None)
    vv.on_files_changed(None, 'not a list')
    assert keep.read_text() == 'keep me'


def test_vars_parsers():
    assert vv.parse_vars_defs('''<CList type='1'><e id='3' name='Counter'/></CList>''') == {3: 'Counter'}
    assert vv.parse_vars_vals('''<vars><var type='1' id='3'><init>0</init><val>7</val></var></vars>''') == {3: '7'}


def test_fixed_boxes_are_even_and_commands_covered():
    drivers = [d['driver'] for d in vv.VarViewNode.drivers]
    fixed = [d for d in drivers if not (d.startswith('R') and d[1:].isdigit())]
    assert len(fixed) % 2 == 0 and len(fixed) == 10
    assert set(vv.VarViewNode.commands) == {'NODE', 'SEARCH', 'CLRSEARCH', 'DETAIL', 'NEXT', 'PREV',
                                           'REFRESH', 'EXPORT'}
