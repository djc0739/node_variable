'''Node Variable -- Variable Viewer node and helpers.

Lists the notification substitution variables (${sys.node.<addr>.<ID>} ...) for nodes on the
eisy. Only the node class below is a class; everything else is plain functions so the pure parts
(parsing, matching, formatting) can be tested without a running plugin.

Syntax source: Universal Devices wiki, EMail and Networking Substitution Variables.
'''

from __future__ import annotations

import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from collections import Counter
from types import SimpleNamespace

import udi_interface

try:
    from version import ud_plugin_version as PLUGIN_VERSION
except Exception:              # not run from the plugin folder (for example in a test)
    PLUGIN_VERSION = 'unknown'

LOGGER = udi_interface.LOGGER

PAGE_VARS = 10                 # variables per page; each uses two property lines (item + variable)
ROWS = PAGE_VARS * 2
CACHE_S = 60                   # reuse data read from eisy for this long (Search/Detail/paging)
RETRY_S = 45                   # re-read this long after a selected node came back without properties
RETRIES = 3
MAX_ROWS = 20000
TEXT_MAX = 200                 # longest text put on a node page line
LABEL_MAX = 80                 # longest dropdown entry
MAX_CHOICES = 1500             # most entries in the Node dropdown (the range form of the subset has no length limit)
SUBSET_LIST_MAX = 200          # a subset written as a comma list longer than this is written as a range, 0-N
MAX_TERMS = 60                 # most property names offered in the Search dropdown
EXPORT_NAME = 'notify_vars.txt'
FILES_DIRNAME = 'files'        # the File Manager folder (eisy-ui 1.4.13+); not data/
VIEW_ADDRESS = 'viewer'
ROW_IDS = ['R%02d' % i for i in range(1, ROWS + 1)]
ROW_EDITORS = ['VROW%02d' % i for i in range(1, ROWS + 1)]
CONN_NONE, CONN_OK, CONN_LOGIN, CONN_FAIL = 0, 1, 2, 3
LEVEL_NAMES = ['Basic', 'Plus raw values']
HELP = 'Nothing selected - pick one from the Node dropdown'
TRIGGER_TAG = ' (triggering node)'
TRIGGER_SEC = 'Triggering node forms'
NOTE_PAUSE_S = 1               # between setting a note to 0 and to 1 (the core needs a value change)
ECHO_KEEP = 8                  # most values remembered as written by the plugin itself
ECHO_TTL_S = 5                 # a remembered value only counts as an echo for this long
PROFILE_FAIL_LIMIT = 1         # refusals in a row (after the quiet period) before the notice is shown
STARTUP_WINDOW_S = 600         # after the plugin starts, a read or profile update the eisy will not take is retried quietly this long
RETRY_STEPS_S = (10, 20, 40)   # waits before the first retries, then RETRY_LATER_S
RETRY_LATER_S = 60
SLOW_RETRY_S = 300             # once the quiet period is over, keep trying this often
NODE_REFRESH_S = 1800          # the long poll re-reads the node list when the last read is older than this
LOGIN_WAIT_S = 25              # how long to wait for the eisy login information before looking at the saved marker
LOGIN_SEEN_KEY = 'login_seen'  # persist/state.json: a read of the eisy has worked at least once
WAITING_TEXT = 'Waiting for eisy to finish starting - trying again'
WAITING_SUMMARY = 'Waiting for eisy to finish starting - trying again shortly'
NOTHING_EXPORTED = 'Nothing exported yet'
PROFILE_OFF_MSG = ('The eisy refused a profile update: %s. Node Variable will try again every '
                   + str(SLOW_RETRY_S // 60) + ' minutes. Until it works the Node dropdown lists only the fixed '
                   'choices and some display text may be out of date. Type a node address or name in the '
                   'find box on the Configuration page to choose a node. Reload From eisy tries again now.')
_STARTUP = None                # the startup profile document (profile.json), read once and kept

# The two note lines at the top of the node page. profile.json holds the same text (a test checks
# it); they are also written onto the node as display text, because eisy-ui kept showing the
# text an earlier version had stored on the node. No number sign here: the core puts a backslash
# in front of it in stored text.
NOTE1_TEXT = 'Add .raw at the end of a property variable to get its raw value'
NOTE2_TEXT = 'Replace the node address with the number sign to indicate the node that ran the program.'

# Dropdown entries that never change: (label, text applied). The profile's static 'vnode' and
# 'vsearch' editors must list exactly these (a test checks it); the rest is added from live data.
NODE_FIXED = [('None - clear the list', ''), ('System variables', 'system'),
              ('User variables', 'variables'), ('Everything (long)', 'all')]
SEARCH_FIXED = [('No search - show all', ''), ('Names - .name', '.name}'),
                ('Addresses - .addr', '.addr}'), ('Raw values - .raw', '.raw}')]
_LABEL_SUFFIXES = (' (raw value)',)
_PLAIN_LABELS = ('Name of the node', 'Address of the node')

SYSTEM_VARS = [
    ('sys.date', 'Date'), ('sys.time', 'Time'), ('sys.time24', 'Time (24 hour)'),
    ('sys.time12', 'Time (am/pm)'), ('sys.sunrise', 'Sunrise'), ('sys.sunrise12', 'Sunrise (am/pm)'),
    ('sys.sunrise24', 'Sunrise (24 hour)'), ('sys.sunset', 'Sunset'),
    ('sys.sunset12', 'Sunset (am/pm)'), ('sys.sunset24', 'Sunset (24 hour)'),
]

# Only used in the export file (written directly, so # and = are safe there).
NOTES = [
    'Put a variable in a notification exactly as shown, for example ${sys.node.<address>.ST}.',
    '.raw gives the raw value; a :url or :std format tag may be added at the very end of any',
    'variable (for example ${sys.node.#.name:url}).',
    'The # forms at the end of the list (a number sign in place of the address) refer to the node',
    'that triggered the program; they do not work in Network Resources.',
    'System variables are filled in when the notification is sent, so no current value is shown.',
]


# ---------------------------------------------------------------- parsing
def _to_int(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _ln(tag):
    return str(tag).split('}')[-1]


def _ctext(el, tag):
    for c in el:
        if _ln(c.tag) == tag:
            return (c.text or '').strip()
    return ''


def _natkey(s):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r'(\d+)', str(s))]


def parse_nodes(text):
    '''/rest/nodes XML -> {address: {name, nodedef, family, instance, props:[...]}} (devices only).'''
    out = {}
    for el in ET.fromstring(text).iter():
        if _ln(el.tag) != 'node':
            continue
        addr = _ctext(el, 'address')
        if not addr:
            continue
        fam = None
        props = []
        for c in el:
            if _ln(c.tag) == 'family':
                fam = c
            elif _ln(c.tag) == 'property' and c.get('id'):
                props.append({'id': c.get('id'), 'value': c.get('value', ''),
                              'formatted': c.get('formatted', ''), 'uom': c.get('uom', ''),
                              'name': c.get('name', '')})
        out[addr] = {
            'name': _ctext(el, 'name') or addr,
            'nodedef': el.get('nodeDefId', ''),
            'family': (_to_int(fam.text) if fam is not None else None) or 1,
            'instance': (_to_int(fam.get('instance')) if fam is not None else None) or 1,
            'props': props,
        }
    return out


def parse_profile(raw):
    '''/rest/profiles JSON -> {(family, instance): {nodedef_id: [(property_id, name), ...]}}.'''
    out = {}
    if not isinstance(raw, dict):
        return out
    for fam in raw.get('families') or []:
        for inst in fam.get('instances') or []:
            nds = {}
            for nd in inst.get('nodedefs') or []:
                if isinstance(nd, dict) and 'id' in nd:
                    nds[nd['id']] = [(p['id'], p.get('name') or p['id'])
                                     for p in nd.get('properties') or []
                                     if isinstance(p, dict) and 'id' in p]
            out[(_to_int(fam.get('id')), _to_int(inst.get('id')))] = nds
    return out


def parse_vars_defs(text):
    '''/rest/vars/definitions/<type> XML -> {id: name}.'''
    out = {}
    for el in ET.fromstring(text).iter():
        if _ln(el.tag) == 'e' and _to_int(el.get('id')) is not None and el.get('name'):
            out[_to_int(el.get('id'))] = el.get('name')
    return out


def parse_vars_vals(text):
    '''/rest/vars/get/<type> XML -> {id: current value}. (Response format unconfirmed.)'''
    out = {}
    for el in ET.fromstring(text).iter():
        if _ln(el.tag) == 'var' and _to_int(el.get('id')) is not None:
            out[_to_int(el.get('id'))] = _ctext(el, 'val')
    return out


def declared_props(profile, info):
    '''Properties the node type declares, in declared order ([] if the profile does not know it).'''
    nds = (profile or {}).get((info.get('family'), info.get('instance'))) or {}
    if info.get('nodedef') in nds:
        return nds[info['nodedef']]
    for nds in (profile or {}).values():
        if info.get('nodedef') in nds:
            return nds[info['nodedef']]
    return []


def incomplete(data, addrs):
    '''Selected nodes with no declared and no reported property at all -- usually the eisy had not
    finished loading when the data was read.'''
    return [a for a in addrs
            if not declared_props(data.profile, data.nodes[a]) and not data.nodes[a].get('props')]


# ---------------------------------------------------------------- variable rows
def _row(sec, desc, var, cur='', lab=None):
    return {'sec': sec, 'desc': desc, 'var': '${%s}' % var, 'cur': '' if cur is None else str(cur),
            'lab': desc if lab is None else lab}


def system_rows():
    return [_row('System', desc, var) for var, desc in SYSTEM_VARS]


def user_rows(data):
    rows = []
    for t, label in ((1, 'Integer variable'), (2, 'State variable')):
        defs, vals = data.defs.get(t, {}), data.vals.get(t, {})
        for i in sorted(set(defs) | set(vals)):
            desc = '%s %d%s' % (label, i, (': ' + defs[i]) if defs.get(i) else '')
            rows.append(_row('User variables', desc, 'var.%d.%d' % (t, i), vals.get(i, '')))
    return rows


def node_rows(addr, info, profile, level=0):
    '''Variables for one node. Level 0: name, addr and each property. Level 1 also adds the .raw
    form of each property. The number sign forms are not listed here (see trigger_rows).'''
    name = info['name']
    sec = 'Node %s (%s)' % (name, addr)
    rows = []

    def add(suffix, desc, cur):
        rows.append(_row(sec, '%s: %s' % (name, desc), 'sys.node.%s.%s' % (addr, suffix), cur, desc))

    add('name', 'Name of the node', name)
    add('addr', 'Address of the node', addr)
    declared = declared_props(profile, info)
    reported = {p['id']: p for p in info.get('props', [])}
    ids = [pid for pid, _ in declared]
    ids += [pid for pid in reported if pid not in ids]
    labels = dict(declared)
    none = '(no value reported yet)'
    for pid in ids:
        rp = reported.get(pid)
        label = labels.get(pid) or (rp and rp.get('name')) or pid
        add(pid, label, (rp['formatted'] or rp['value']) if rp else none)
        if level >= 1:
            add(pid + '.raw', label + ' (raw value)', rp['value'] if rp else none)
    return rows


def trigger_rows(nodes, profile, addrs):
    '''Number sign forms (the node that ran the program) for the selected nodes: one line per
    distinct name or property, because the form does not depend on the node address. These are
    written to the export file only, never to the node page.'''
    if not addrs:
        return []
    order = ['name', 'addr']
    labels = {'name': ['Name of the node'], 'addr': ['Address of the node']}
    for a in addrs:
        info = nodes[a]
        declared = declared_props(profile, info)
        reported = {p['id']: p for p in info.get('props', [])}
        known = dict(declared)
        ids = [pid for pid, _ in declared] + [pid for pid in reported if pid not in known]
        for pid in ids:
            label = known.get(pid) or (reported.get(pid) or {}).get('name') or pid
            if pid not in labels:
                order.append(pid)
                labels[pid] = []
            if label not in labels[pid]:
                labels[pid].append(label)
    rows = []
    for key in order:
        labs = labels[key]
        desc = ' / '.join(labs[:3]) + (' / ...' if len(labs) > 3 else '')
        rows.append(_row(TRIGGER_SEC, desc + TRIGGER_TAG, 'sys.node.#.' + key, '', desc))
    return rows


def find_nodes(nodes, text):
    '''Addresses matching text: exact address, else exact name, else substring; abc* is a prefix.'''
    t = (text or '').strip()
    if not t:
        return []
    low = t.lower()
    if low.endswith('*'):
        p = low[:-1]
        hits = [a for a, i in nodes.items() if a.lower().startswith(p) or i['name'].lower().startswith(p)]
    else:
        hits = [a for a in nodes if a.lower() == low]
        if not hits:
            hits = [a for a, i in nodes.items() if i['name'].lower() == low]
        if not hits:
            hits = [a for a, i in nodes.items() if low in a.lower() or low in i['name'].lower()]
    return sorted(hits, key=_natkey)


def select_rows(data, text, level=0):
    '''-> (rows, summary, node_count, node_addresses) for the current Node selection.'''
    t = (text or '').strip()
    low = t.lower()
    if not t:
        return [], HELP, 0, []
    if low == 'system':
        return system_rows(), 'System variables', 0, []
    if low in ('variables', 'variable', 'vars', 'user'):
        rows = user_rows(data)
        return rows, 'User variables (%d)' % len(rows), 0, []
    if low == 'all':
        addrs = sorted(data.nodes, key=_natkey)
        rows = system_rows() + user_rows(data)
        for a in addrs:
            if len(rows) >= MAX_ROWS:
                break
            rows += node_rows(a, data.nodes[a], data.profile, level)
        summary = 'Everything: system, user variables and %d nodes' % len(addrs)
        if len(rows) > MAX_ROWS:
            rows = rows[:MAX_ROWS]
            summary += ' (first %d variables only)' % MAX_ROWS
        return rows, summary, len(addrs), addrs
    addrs = find_nodes(data.nodes, t)
    if not addrs:
        return [], 'No node matches %s. Pick one from the Node dropdown' % t, 0, []
    rows = []
    for a in addrs:
        if len(rows) >= MAX_ROWS:
            break
        rows += node_rows(a, data.nodes[a], data.profile, level)
    if len(addrs) == 1:
        summary = '%s (%s)' % (data.nodes[addrs[0]]['name'], addrs[0])
    else:
        summary = '%d nodes match %s: %s%s' % (len(addrs), t, ', '.join(addrs[:3]),
                                               ', ...' if len(addrs) > 3 else '')
    if len(rows) > MAX_ROWS:
        rows = rows[:MAX_ROWS]
        summary += ' (first %d variables only)' % MAX_ROWS
    return rows, summary, len(addrs), addrs


def filter_rows(rows, needle):
    '''Keep rows whose description or variable text contains needle (case-insensitive).'''
    n = (needle or '').strip().lower()
    if not n:
        return rows
    return [r for r in rows if n in (r['desc'] + ' ' + r['var']).lower()]


def no_match_note(search, level):
    '''Appended to the Selection line when a search leaves nothing.'''
    note = ' - nothing matches the search'
    if '.raw' in (search or '').lower() and level < 1:
        note += ' (raw values show at Detail Level Plus)'
    return note


# ---------------------------------------------------------------- dropdown choices
def _all_node_choices(data):
    '''Every entry the Node dropdown would list before the cap: [(label, text)].'''
    out = list(NODE_FIXED)
    groups = Counter()
    for a in data.nodes:
        m = re.match(r'(n\d{3})_', a)
        if m:
            groups[m.group(1)] += 1
    for g in sorted(groups):
        out.append(('All %s nodes (%d)' % (g, groups[g]), g + '_*'))
    for a in sorted(data.nodes, key=lambda x: (data.nodes[x]['name'].lower(), _natkey(x))):
        out.append(('%s (%s)' % (data.nodes[a]['name'], a), a))
    return out


def node_choices(data):
    '''[(label, text)] for the Node dropdown; a pick's index in this list is the command value.'''
    return _all_node_choices(data)[:MAX_CHOICES]


def cap_note(data):
    '''Said on the Selection line (nothing selected) when the dropdown could not list every node.'''
    total = len(_all_node_choices(data))
    if total <= MAX_CHOICES:
        return ''
    n = len(data.nodes)
    listed = max(0, n - (total - MAX_CHOICES))
    return (' - the Node dropdown lists %d of %d nodes; type a name in find (Configuration page) for '
            'the rest' % (listed, n))


def search_choices(rows):
    '''[(label, text)] for the Search dropdown: the fixed entries plus the property names that
    occur in the current (unfiltered) list.'''
    cnt = Counter()
    for r in rows:
        lab = r.get('lab') or ''
        for s in _LABEL_SUFFIXES:
            lab = lab.replace(s, '')
        if lab and lab not in _PLAIN_LABELS:
            cnt[lab] += 1
    terms = sorted(lab for lab, _n in cnt.most_common(MAX_TERMS))
    return list(SEARCH_FIXED) + [(t, t) for t in terms]


def pick_choice(choices, command):
    '''The text for the entry a dropdown command picked (its value is the entry's index), or None.'''
    i = _to_int(_cmd_text(command))
    if i is None or not 0 <= i < len(choices):
        return None
    return choices[i][1]


# ---------------------------------------------------------------- display + file text
def page_count(n_rows):
    return max(1, -(-n_rows // PAGE_VARS))


def page_label(n_rows, page):
    return '%d of %d' % (page, page_count(n_rows)) if n_rows else '-'


def _clip(s, n=TEXT_MAX):
    s = str(s)
    return s if len(s) <= n else s[:n - 3] + '...'


def _safe(s):
    '''Text for display on the node page: eisy-ui shows quotes and ampersands double-escaped and
    puts a backslash before an equals sign, so drop them (the export file is not affected).'''
    s = str(s)
    for a, b in (('&', ' and '), (chr(34), ''), (chr(39), ''), ('<', '('), ('>', ')'), ('=', '-')):
        s = s.replace(a, b)
    return s


def _show(s):
    return _clip(_safe(s))


def _label(s):
    '''A dropdown entry: safe text without a number sign, kept short.'''
    return _clip(_safe(s).replace('#', ''), LABEL_MAX)


def subset_text(n):
    '''The subset text for an editor with entries 0..n-1. A short list is written out (0,1,2,3);
    a longer one as a range (0-399). The eisy refuses a runtime editor update whose subset text is
    longer than about 1,010 characters (HTTP 404, and then every later update on that slot), and
    0,1,2,...,N-1 reaches that at about 281 entries. A range has no such limit (5,000 entries were
    accepted in a test), and eisy-ui expands it again when it draws the dropdown.'''
    if n <= 1:
        return '0'
    listed = ','.join(str(i) for i in range(n))
    return listed if len(listed) <= SUBSET_LIST_MAX else '0-%d' % (n - 1)


def choice_editor(editor_id, choices):
    names = {str(i): _label(c[0]) for i, c in enumerate(choices)}
    return {'id': editor_id, 'ranges': [{'uom': '25', 'subset': subset_text(len(choices)), 'names': names}]}


def page_texts(rows, page):
    '''The ROWS display strings for one page: [description, variable, description, variable, ...].
    Each description starts with its running number, e.g. 11 of 17: ...'''
    start = (page - 1) * PAGE_VARS
    total = len(rows)
    out = []
    for i in range(PAGE_VARS):
        idx = start + i
        if 0 <= idx < total:
            r = rows[idx]
            desc = '%d of %d: %s' % (idx + 1, total, r['desc']) + ((' - ' + r['cur']) if r['cur'] != '' else '')
            out += [_show(desc), _show(r['var'])]
        else:
            out += ['', '']
    return out


def names_editor(editor_id, text):
    t = _show(text) if text else '-'
    return {'id': editor_id, 'ranges': [{'uom': '25', 'subset': '0,1,2',
                                         'names': {'0': '-', '1': t, '2': t}}]}


def format_text(rows, text, summary, warnings=(), when=None, level=0, search='', trig=()):
    '''The plain-text export for a selection: every variable, then the number sign forms.'''
    when = when or time.strftime('%Y-%m-%d %H:%M:%S')
    lines = ['Node Variable export - %s' % when, 'Selection: %s' % (summary or text),
             'Detail level: %s' % LEVEL_NAMES[level if 0 <= level < len(LEVEL_NAMES) else 0]]
    if search:
        lines.append('Search: %s' % search)
    lines.append('')
    lines += NOTES
    for w in warnings:
        lines.append('Note: ' + w)
    every = list(rows) + list(trig)
    width = min(max([len(r['var']) for r in every] or [10]), 72)
    sec = None
    for r in every:
        if r['sec'] != sec:
            sec = r['sec']
            lines += ['', '== %s ==' % sec]
        line = r['var'].ljust(width) + '  ' + r['desc']
        if r['cur'] != '':
            line += '  = ' + r['cur']
        lines.append(line)
    return '\n'.join(lines) + '\n'


def export_message(n_rows, n_trig, when=None):
    '''The Last Export line. It carries the time so a repeat export is visibly a new one.'''
    when = when or time.strftime('%H:%M:%S')
    msg = 'Saved %s to %s/%s (%d variables' % (when, FILES_DIRNAME, EXPORT_NAME, n_rows)
    if n_trig:
        msg += ', %d number sign forms' % n_trig
    return msg + ')'


def _cmd_text(command):
    '''The value a command carries (value, or the first query entry).'''
    if not isinstance(command, dict):
        return ''
    v = command.get('value')
    if v in (None, ''):
        for _k, x in (command.get('query') or {}).items():
            v = x
            break
    return str(v if v is not None else '').strip()


# ---------------------------------------------------------------- Configuration boxes (pure part)
def param_changes(cur_find, cur_search, find, search, echo, now=None):
    '''Which Configuration-box values (find / search) should be applied to the viewer.
    A value equal to what the viewer shows is the box catching up; a value the plugin itself wrote
    in the last ECHO_TTL_S seconds is treated as a late echo and ignored (the platform has not been
    seen to echo, so this is only a safeguard); anything else, including an empty box, is the
    person's change. echo is {key: [(value, time written), ...]}.'''
    now = time.time() if now is None else now
    out = {}
    for key, cur, val in (('find', cur_find, find), ('search', cur_search, search)):
        echo[key][:] = [(x, t) for x, t in echo[key] if now - t < ECHO_TTL_S]
        if val == cur:
            echo[key].clear()
        elif val in [x for x, _t in echo[key]]:
            continue
        else:
            out[key] = val
    return out


# ---------------------------------------------------------------- eisy access
def make_isy(info):
    '''Minimal authenticated GET client from the platform's ISY info event.
    The platform login (username + local JWT as password) is accepted as HTTP Basic on /rest/*.'''
    https = info.get('isy_https') == 1
    base = '%s://%s:%s' % ('https' if https else 'http', info['isy_ip_address'], info['isy_port'])
    auth = (info['isy_username'], info['isy_password'])

    def get(path):
        import requests
        try:
            import urllib3
            urllib3.disable_warnings()
        except Exception:
            pass
        r = requests.get(base + path, auth=auth, timeout=60, verify=False)
        if r.status_code != 200:
            hint = ' (login rejected)' if r.status_code in (401, 403) else ''
            raise RuntimeError('%s returned HTTP %s%s' % (path, r.status_code, hint))
        return r

    return SimpleNamespace(base=base, get=get)


def load_data(ctl, force=False):
    d = ctl._data
    if d is not None and not force and time.time() - d.ts < CACHE_S:
        return d
    isy = ctl._isy
    if isy is None:
        raise RuntimeError('no eisy login information yet')
    nodes = parse_nodes(isy.get('/rest/nodes').text)
    warnings = []
    profile = {}
    try:
        profile = parse_profile(isy.get('/rest/profiles').json())
    except Exception as ex:
        LOGGER.warning('Could not read node profiles (%s); listing reported properties only', ex)
        warnings.append('node profiles could not be read; only properties each node has reported are listed')
    defs, vals = {1: {}, 2: {}}, {1: {}, 2: {}}
    for t in (1, 2):
        try:
            defs[t] = parse_vars_defs(isy.get('/rest/vars/definitions/%d' % t).text)
        except Exception as ex:
            LOGGER.warning('Could not read variable names type %d (%s)', t, ex)
            warnings.append('variable names (type %d) could not be read' % t)
        try:
            vals[t] = parse_vars_vals(isy.get('/rest/vars/get/%d' % t).text)
        except Exception as ex:
            LOGGER.warning('Could not read variable values type %d (%s)', t, ex)
    d = SimpleNamespace(ts=time.time(), nodes=nodes, profile=profile, defs=defs, vals=vals,
                        warnings=warnings)
    ctl._data = d
    LOGGER.info('Read %d nodes, %d profile instances, %d integer and %d state variables',
                len(nodes), len(profile), len(defs[1] | vals[1]), len(defs[2] | vals[2]))
    return d


# ---------------------------------------------------------------- plugin glue
def _ensure(ctl):
    if not hasattr(ctl, '_work'):
        ctl._work = threading.RLock()
        ctl._isy = None
        ctl._data = None
        ctl._viewer = None
        ctl._started = False
        ctl._flip = 1
        ctl._retries = 0
        ctl._notes_done = False
        ctl._profile_fails = 0
        ctl._profile_off = False
        ctl._profile_note = False
        ctl._profile_wait = False      # a profile update was refused during the quiet period; waiting for a retry
        ctl._read_wait = False         # the eisy could not be read; waiting for a retry
        ctl._wait_tries = 0
        ctl._wait_timer = None
        ctl._t0 = None                 # when the plugin started (start() sets it)
        ctl._login_seen = False        # a read of the eisy has worked before (start() reads the saved marker)
        ctl._login_timer = None        # the check at the end of the quiet period, when the login has not arrived
        ctl._login_missing = False     # the eisy sent its login event without credentials (Allow API Access is off)
        ctl._healed = False
        ctl._pushed = {}
        ctl._row_prev = None
        ctl._params = None
        ctl._echo = {'find': [], 'search': []}
        ctl._param_find = ''
        ctl._param_search = ''
        ctl._node_choices = list(NODE_FIXED)
        ctl._search_choices = list(SEARCH_FIXED)
        ctl._view = SimpleNamespace(text='', search='', level=0, rows=[], trig=[], page=1,
                                    summary=HELP, nodes=0, warnings=[])


def _spawn(ctl, fn, *args):
    '''Run fn on a worker thread (eisy reads and profile updates can block).'''
    def run():
        with ctl._work:
            try:
                fn(*args)
            except Exception:
                LOGGER.exception('%s failed', getattr(fn, '__name__', 'task'))
    threading.Thread(target=run, daemon=True).start()


# ---------------------------------------------------------------- waiting for the eisy to finish starting
def in_window(ctl):
    '''True during the first STARTUP_WINDOW_S seconds after the plugin started. After an eisy
    restart the eisy can need several minutes to finish starting; in that time it refuses requests
    or breaks the connection, so a failure now is not reported to the person yet.'''
    t0 = getattr(ctl, '_t0', None)
    return t0 is not None and time.time() - t0 < STARTUP_WINDOW_S


def retry_delay(tries, quiet):
    '''Seconds to wait before retry number tries (0 is the first): 10, 20, 40, then every 60 during the
    quiet period; every SLOW_RETRY_S after it.'''
    if not quiet:
        return SLOW_RETRY_S
    return RETRY_STEPS_S[tries] if tries < len(RETRY_STEPS_S) else RETRY_LATER_S


def _needs_retry(ctl):
    return bool(getattr(ctl, '_read_wait', False) or getattr(ctl, '_profile_wait', False)
                or getattr(ctl, '_profile_off', False))


def _schedule_retry(ctl):
    '''Arrange one more try (one timer at a time). Does nothing once the plugin is stopping or
    before it has the eisy login (a missing login is not something waiting fixes).'''
    if getattr(ctl, '_stopping', False) or getattr(ctl, '_isy', None) is None:
        return
    if getattr(ctl, '_wait_timer', None) is not None:
        return
    n = getattr(ctl, '_wait_tries', 0)
    delay = retry_delay(n, in_window(ctl))
    ctl._wait_tries = n + 1
    LOGGER.info('Will try the eisy again in %d seconds (try %d)', delay, n + 1)
    t = threading.Timer(delay, _retry_fire, [ctl])
    t.daemon = True
    ctl._wait_timer = t
    t.start()


def _retry_fire(ctl):
    '''The retry timer went off: if something is still failing, read the eisy again and send every
    editor again (a heal puts the editors back to their startup text).'''
    ctl._wait_timer = None
    if getattr(ctl, '_stopping', False):
        return
    if not _needs_retry(ctl):
        ctl._wait_tries = 0
        return
    ctl._profile_wait = False
    if getattr(ctl, '_profile_off', False):
        ctl._profile_off = False
        ctl._profile_fails = 0
    _spawn(ctl, recompute, ctl, True, True)


def _after_cycle(ctl):
    '''End of a full read + redraw: keep trying if something still failed, else reset the waits.'''
    if _needs_retry(ctl):
        _schedule_retry(ctl)
    else:
        ctl._wait_tries = 0


def _state_path(ctl):
    return os.path.join(ctl.persist_dir, 'state.json')


def _load_state(ctl):
    try:
        with open(_state_path(ctl), encoding='utf-8') as fh:
            s = json.load(fh)
            return s if isinstance(s, dict) else {}
    except Exception:
        return {}


def _save_state(ctl, **extra):
    try:
        s = _load_state(ctl)
        s.update({'find': ctl._view.text, 'search': ctl._view.search, 'level': ctl._view.level})
        s.update(extra)
        with open(_state_path(ctl), 'w', encoding='utf-8') as fh:
            json.dump(s, fh)
    except Exception:
        LOGGER.warning('Could not save state')


def note_login_ok(ctl):
    '''A read of the eisy worked, so its login is known to be good. Remember that once in the
    plugin's own persist folder: after a later restart, if the eisy sends no login information at
    all, that is waited out quietly (the eisy is probably still starting) instead of being reported
    as Allow API Access missing. A new install has no marker and is told after LOGIN_WAIT_S seconds.'''
    if getattr(ctl, '_login_seen', False):
        return
    ctl._login_seen = True
    _save_state(ctl, **{LOGIN_SEEN_KEY: True})


def sync_params(ctl):
    '''Write the viewer's current Node / Search text into the Configuration boxes (only when they
    differ), remembering what was written and when so a late echo is not taken for a new change.'''
    p = ctl._params
    if p is None:
        try:
            p = ctl._params = udi_interface.Custom(ctl.poly, 'customparams')
        except Exception:
            LOGGER.warning('Could not open the Configuration values')
            return
    v = ctl._view
    for key, val in (('find', v.text), ('search', v.search)):
        if (p.get(key, '') or '') != val:
            ctl._echo[key].append((val, time.time()))
            del ctl._echo[key][:-ECHO_KEEP]
            p[key] = val


def _notice(ctl, key, msg):
    try:
        if msg:
            ctl.poly.Notices[key] = msg
        else:
            ctl.poly.Notices.delete(key)
    except Exception:
        pass


def set_conn(ctl, code, msg='', notice=True):
    node = ctl._viewer
    if node is not None:
        node.setDriver('CONN', code, report=True, force=True, text=_show(msg) if msg else None)
    if notice:
        _notice(ctl, 'conn', '' if code == CONN_OK else msg)


def conn_failed(ctl, ex):
    '''A read of the eisy failed. A login problem is shown at once. Any other failure during the
    quiet period after the plugin started is only logged (the eisy may still be starting) and
    tried again; after it the notice is shown and the tries go on, slowly.'''
    msg = str(ex)
    code = CONN_LOGIN if ('HTTP 401' in msg or 'HTTP 403' in msg or 'no eisy login' in msg) else CONN_FAIL
    if code == CONN_LOGIN:
        msg += ' - turn on Allow API Access for this plugin and restart it.'
    ctl._read_wait = (code == CONN_FAIL)
    if code == CONN_FAIL and in_window(ctl):
        LOGGER.warning('eisy read failed (%s: %s) - the eisy may still be starting; no notice for the first '
                       '%d minutes, trying again', type(ex).__name__, msg, STARTUP_WINDOW_S // 60)
        set_conn(ctl, code, WAITING_TEXT, notice=False)
    else:
        LOGGER.error('eisy read failed: %s', msg)
        set_conn(ctl, code, msg)
    if code == CONN_FAIL:
        _schedule_retry(ctl)
    return msg


def profile_error_text(resp):
    '''PG3's own words for a refused profile update, followed by its whole reply (without the
    request id). Earlier versions kept only the word True and lost the message.'''
    msg = str(resp.get('message') or '').strip() or 'no message given'
    rest = {k: v for k, v in resp.items() if k != 'requestId'}
    return '%s (PG3 reply: %s)' % (msg, rest)


def startup_profile():
    '''The profile document sent at startup (profile.json), read once and kept in memory. None if
    it cannot be read.'''
    global _STARTUP
    if _STARTUP is None:
        try:
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'profile.json')
            with open(path, encoding='utf-8') as fh:
                _STARTUP = json.load(fh)
        except Exception as ex:
            LOGGER.warning('Could not read profile.json: %s', ex)
            return None
    return _STARTUP


def _send_profile(upd, doc):
    '''One profile update; raises when the platform answers with an error.'''
    resp = upd(doc, {'waitResponse': True})
    if isinstance(resp, dict) and resp.get('error'):
        raise RuntimeError(profile_error_text(resp))
    return resp


def _heal_and_retry(ctl, upd, editors, first):
    '''After a refused update: send the startup profile again once (in tests the eisy refused every
    further update on the slot until that was done), then retry the refused editors once. The
    startup profile puts the fixed dropdown lists back, so the live Node / Search lists go out with
    the retry. -> (True, None) or (False, the error to report).'''
    doc = startup_profile()
    if not doc:
        return False, first
    LOGGER.warning('Sending the startup profile again once, then retrying the refused update')
    try:
        _send_profile(upd, doc)
    except Exception as ex:
        LOGGER.warning('Sending the startup profile again was refused too: %s', ex)
        return False, first
    ctl._pushed = {}
    ctl._healed = True
    have = {e.get('id') for e in editors}
    extra = []
    for eid, cur, fixed in (('vnode', getattr(ctl, '_node_choices', None), NODE_FIXED),
                            ('vsearch', getattr(ctl, '_search_choices', None), SEARCH_FIXED)):
        if cur and eid not in have and cur != fixed:
            extra.append(choice_editor(eid, cur))
    try:
        _send_profile(upd, {'editors': list(editors) + extra})
    except Exception as ex:
        LOGGER.warning('The update was refused again after the startup profile was sent again: %s', ex)
        return False, ex
    LOGGER.info('The update was accepted after the startup profile was sent again')
    return True, None


def push_editors(ctl, editors):
    '''Replace display editors (add/replace by id) so the node page shows the new text. True when
    the eisy took them. A refusal first triggers one heal-and-retry (see _heal_and_retry). If that
    fails too: during the quiet period after the plugin started it is only logged and tried again
    later (no notice, and no further requests until then); after it, the plugin stops sending,
    shows the notice and tries again every SLOW_RETRY_S (Reload From eisy tries at once).'''
    if (getattr(ctl, '_profile_off', False) or getattr(ctl, '_profile_wait', False)
            or getattr(ctl, '_read_wait', False)):
        return False
    upd = getattr(getattr(ctl, 'poly', None), 'updateJsonProfile', None)
    if upd is None:
        return False
    ids = ', '.join(str(e.get('id')) for e in editors[:4]) + (', ...' if len(editors) > 4 else '')
    try:
        _send_profile(upd, {'editors': editors})
    except Exception as ex:
        LOGGER.warning('Profile update refused (%d editors: %s): %s', len(editors), ids, ex)
        ok, err = _heal_and_retry(ctl, upd, editors, ex)
        if not ok:
            fails = getattr(ctl, '_profile_fails', 0) + 1
            ctl._profile_fails = fails
            if in_window(ctl):
                ctl._profile_wait = True
                LOGGER.warning('The eisy has not taken a profile update yet (%s: %s) - it may still be starting; '
                               'no notice for the first %d minutes, trying again', type(err).__name__, err,
                               STARTUP_WINDOW_S // 60)
                _schedule_retry(ctl)
                return False
            if fails >= PROFILE_FAIL_LIMIT:
                ctl._profile_off = True
                ctl._profile_note = True
                LOGGER.error('Stopped sending profile updates after %d refusal(s). Last answer: %s', fails, err)
                _notice(ctl, 'profile', PROFILE_OFF_MSG % err)
                _schedule_retry(ctl)
            return False
    ctl._profile_fails = 0
    if getattr(ctl, '_profile_note', False):
        ctl._profile_note = False
        _notice(ctl, 'profile', '')
    return True


def push_changed(ctl, editors):
    '''push_editors, but only for editors that are new or whose text changed since the last one the
    eisy took. A refused push is not remembered as sent. If the push needed a heal (the startup
    profile was sent again), every other editor is sent again too, because that put them back to
    their startup text.'''
    sent = getattr(ctl, '_pushed', None)
    if sent is None:
        sent = ctl._pushed = {}
    todo = [e for e in editors if sent.get(e['id']) != e]
    if not todo:
        return True
    if not push_editors(ctl, todo):
        return False
    sent = ctl._pushed
    for e in todo:
        sent[e['id']] = e
    if getattr(ctl, '_healed', False):
        ctl._healed = False
        rest = [e for e in editors if e not in todo]
        if rest and push_editors(ctl, rest):
            for e in rest:
                ctl._pushed[e['id']] = e
    return True


def refresh_choices(ctl, data, rows):
    '''Rebuild the Node and Search dropdown entries from live data; push them only if changed. The
    entry list a pick is read against stays the one the page really shows if the push is refused.'''
    nc = node_choices(data)
    sc = search_choices(rows)
    old = (ctl._node_choices, ctl._search_choices)
    editors = []
    if nc != ctl._node_choices:
        ctl._node_choices = nc
        editors.append(choice_editor('vnode', nc))
    if sc != ctl._search_choices:
        ctl._search_choices = sc
        editors.append(choice_editor('vsearch', sc))
    if editors and not push_editors(ctl, editors):
        ctl._node_choices, ctl._search_choices = old


def _flip(ctl):
    ctl._flip = 2 if ctl._flip == 1 else 1
    return ctl._flip


def show_status(ctl, driver, editor_id, text, push=True):
    node = ctl._viewer
    if node is None:
        return
    if push:
        push_changed(ctl, [names_editor(editor_id, text)])
    node.setDriver(driver, _flip(ctl), report=True, force=True, text=_show(text) or '-')


def set_notes(ctl):
    '''Write the two note lines onto the node as display text. The core keeps the text it already
    has when the value does not change, so each note goes to 0 first and then to 1 with the text.'''
    node = ctl._viewer
    if node is None:
        return
    notes = (('NOTE1', NOTE1_TEXT), ('NOTE2', NOTE2_TEXT))
    for drv, _txt in notes:
        node.setDriver(drv, 0, report=True, force=True, text='-')
    time.sleep(NOTE_PAUSE_S)
    for drv, txt in notes:
        node.setDriver(drv, 1, report=True, force=True, text=_show(txt))
    ctl._notes_done = True


def render(ctl):
    '''Write the current page to the viewer node.'''
    node = ctl._viewer
    if node is None:
        return
    if not ctl._notes_done:
        set_notes(ctl)
    v = ctl._view
    pages = page_count(len(v.rows))
    v.page = min(max(1, v.page), pages)
    texts = page_texts(v.rows, v.page)
    search_txt = ('%s - %d shown' % (v.search, len(v.rows))) if v.search else '(none)'
    page_txt = page_label(len(v.rows), v.page)
    editors = [names_editor(ROW_EDITORS[i], t) for i, t in enumerate(texts)]
    editors += [names_editor('VRESULT', v.summary), names_editor('VSRCH', search_txt),
                names_editor('VPAGE', page_txt)]
    push_changed(ctl, editors)
    flip = _flip(ctl)
    # A blank line keeps whatever text the core already has when its value stays 0, so a line that
    # is blank now (and was not blank before, or has not been written since the plugin started)
    # first goes to a non-zero value and then back to 0, the same way the notes are refreshed.
    prev = getattr(ctl, '_row_prev', None)
    stale = [i for i, t in enumerate(texts) if not t and (prev is None or prev[i])]
    if stale:
        for i in stale:
            node.setDriver(ROW_IDS[i], flip, report=True, force=True, text='-')
        time.sleep(NOTE_PAUSE_S)
    for i, t in enumerate(texts):
        node.setDriver(ROW_IDS[i], flip if t else 0, report=True, force=True, text=t or '-')
    ctl._row_prev = list(texts)
    node.setDriver('SELECTION', flip, report=True, force=True, text=_show(v.summary))
    node.setDriver('SEARCH', flip, report=True, force=True, text=_show(search_txt))
    node.setDriver('PAGE_OF', flip, report=True, force=True, text=page_txt)
    node.setDriver('DETAIL', v.level, report=True, force=True)
    node.setDriver('ST', v.nodes, report=True, force=True)
    node.setDriver('VAR_COUNT', len(v.rows), report=True, force=True)


def _retry_later(ctl, data, addrs):
    bad = incomplete(data, addrs) if len(addrs) <= 20 else []
    if bad and ctl._retries < RETRIES and not getattr(ctl, '_stopping', False):
        ctl._retries += 1
        LOGGER.info('Node(s) %s have no properties yet; re-reading in %ds (try %d of %d)',
                    ', '.join(bad[:3]), RETRY_S, ctl._retries, RETRIES)
        t = threading.Timer(RETRY_S, lambda: _spawn(ctl, recompute, ctl, True, True))
        t.daemon = True
        t.start()
    elif not bad:
        ctl._retries = 0


def recompute(ctl, force=False, is_retry=False):
    '''Rebuild the row list from eisy data + the current Node / Search / Detail Level and show it.'''
    v = ctl._view
    if not is_retry:
        ctl._retries = 0
    try:
        data = load_data(ctl, force)
    except Exception as ex:
        msg = conn_failed(ctl, ex)
        if getattr(ctl, '_read_wait', False) and in_window(ctl):
            v.summary = WAITING_SUMMARY
        else:
            v.summary = 'Cannot read eisy: ' + msg
        v.rows, v.trig, v.nodes, v.page = [], [], 0, 1
        render(ctl)
        return
    ctl._read_wait = False
    set_conn(ctl, CONN_OK, 'Connected')
    note_login_ok(ctl)
    rows, summary, n, addrs = select_rows(data, v.text, v.level)
    if summary == HELP:
        summary += cap_note(data)
    trig = trigger_rows(data.nodes, data.profile, addrs)
    refresh_choices(ctl, data, rows)
    shown = filter_rows(rows, v.search)
    if v.search and rows and not shown:
        summary += no_match_note(v.search, v.level)
    v.rows, v.summary, v.nodes, v.warnings = shown, summary, n, list(data.warnings)
    v.trig = filter_rows(trig, v.search)
    v.page = 1
    _save_state(ctl)
    sync_params(ctl)
    render(ctl)
    _retry_later(ctl, data, addrs)
    _after_cycle(ctl)


def refresh_node_list(ctl):
    '''Background re-read of the node list (the long poll). Pushes the Node dropdown only when its
    entries changed, so a node added since the last read (for example by a newly installed plugin)
    appears without Reload From eisy. Quiet on failure: the next poll or a retry tries again. The
    page itself is not redrawn (pick the node again or Reload From eisy for that).'''
    try:
        data = load_data(ctl, True)
    except Exception as ex:
        LOGGER.warning('Background read of the node list failed (%s: %s)', type(ex).__name__, ex)
        return
    nc = node_choices(data)
    if nc == ctl._node_choices:
        LOGGER.debug('The node list is unchanged (%d entries)', len(nc))
        return
    old = ctl._node_choices
    ctl._node_choices = nc
    if not push_editors(ctl, [choice_editor('vnode', nc)]):
        ctl._node_choices = old
        return
    LOGGER.info('The node list changed: the Node dropdown now has %d entries', len(nc))
    if getattr(ctl, '_healed', False):
        ctl._healed = False
        recompute(ctl, False)            # the heal put every other editor back to its startup text


def on_long_poll(ctl):
    '''The platform's long poll: re-read the node list when the last read is older than
    NODE_REFRESH_S. Does nothing before the first read, while a retry is under way, or while stopping.'''
    try:
        if (not getattr(ctl, '_started', False) or getattr(ctl, '_isy', None) is None
                or getattr(ctl, '_stopping', False) or _needs_retry(ctl)):
            return
        d = getattr(ctl, '_data', None)
        if d is None or time.time() - d.ts < NODE_REFRESH_S:
            return
        _spawn(ctl, refresh_node_list, ctl)
    except Exception:
        LOGGER.exception('Long poll failed')


def do_node(ctl, text):
    ctl._view.text = (text or '').strip()
    recompute(ctl, True)


def do_search(ctl, text):
    ctl._view.search = (text or '').strip()
    recompute(ctl, False)


def do_detail(ctl, level):
    if isinstance(level, int) and 0 <= level < len(LEVEL_NAMES):
        ctl._view.level = level
        recompute(ctl, False)


def do_params(ctl, changes):
    '''Apply Configuration-box values (find / search, possibly empty) that the person changed.'''
    v = ctl._view
    if 'find' in changes:
        v.text = changes['find']
    if 'search' in changes:
        v.search = changes['search']
    recompute(ctl, True)


def do_page(ctl, step):
    ctl._view.page += step
    render(ctl)


def do_refresh(ctl):
    ctl._notes_done = False
    ctl._profile_off = False       # Reload From eisy lets profile updates try again
    ctl._profile_wait = False
    ctl._profile_fails = 0
    ctl._wait_tries = 0
    ctl._healed = False
    ctl._pushed = {}
    ctl._row_prev = None
    recompute(ctl, True)


def _out_dir(ctl):
    d = getattr(ctl, 'files_dir', None) or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                         FILES_DIRNAME)
    os.makedirs(d, exist_ok=True)
    try:
        os.chmod(d, 0o775)
    except OSError:
        pass
    return d


def do_export(ctl):
    v = ctl._view
    if v.text:
        recompute(ctl, True)           # export what eisy reports now, not an old read
    if not v.rows and not v.trig:
        show_status(ctl, 'LAST_EXPORT', 'VFILE', 'Nothing to export - pick a node first')
        return
    path = os.path.join(_out_dir(ctl), EXPORT_NAME)
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write(format_text(v.rows, v.text, v.summary, v.warnings, level=v.level, search=v.search,
                             trig=v.trig))
    try:
        os.chmod(path, 0o664)
    except OSError:
        pass
    LOGGER.info('Exported %d variables and %d number sign forms to %s', len(v.rows), len(v.trig), path)
    show_status(ctl, 'LAST_EXPORT', 'VFILE', export_message(len(v.rows), len(v.trig)))


def on_files_changed(ctl, changes):
    '''The File Manager reported changes under files/. They are only logged: files/ belongs to the
    customer, so nothing is moved, rewritten or deleted here (the export is rewritten on demand).'''
    try:
        for c in changes or []:
            if isinstance(c, dict):
                LOGGER.info('Files changed: %s %s %s%s', c.get('op'), c.get('type'), c.get('path'),
                            (' -> ' + str(c['newPath'])) if c.get('newPath') else '')
    except Exception:
        LOGGER.warning('Could not read the files change list')


def export_exists(ctl):
    try:
        return os.path.isfile(os.path.join(_out_dir(ctl), EXPORT_NAME))
    except OSError:
        return False


def init_export_line(ctl, push=True):
    '''The Last Export line keeps whatever an earlier run, or an earlier plugin in the same slot,
    left on the node. When there is no export file, say so. push=False sets the line without any
    profile update.'''
    if ctl._viewer is not None and not export_exists(ctl):
        show_status(ctl, 'LAST_EXPORT', 'VFILE', NOTHING_EXPORTED, push=push)


def startup_load(ctl):
    try:
        init_export_line(ctl)
    except Exception:
        LOGGER.exception('Could not set the Last Export line')
    st = _load_state(ctl)
    v = ctl._view
    v.text = st.get('find') or ctl._param_find
    v.search = st.get('search') or ctl._param_search
    lv = st.get('level')
    v.level = lv if isinstance(lv, int) and 0 <= lv < len(LEVEL_NAMES) else 0
    recompute(ctl, True)


def on_isy_info(ctl, info):
    '''The platform's login event. When Allow API Access is off the platform still sends it, but
    without a user name and password (seen in the log of a test copy): that is reported at once, and
    remembered so the later LOGIN_WAIT_S check does not replace the notice with the waiting text.'''
    _ensure(ctl)
    need = ('isy_ip_address', 'isy_port', 'isy_username', 'isy_password')
    if not isinstance(info, dict) or not all(info.get(k) for k in need):
        ctl._login_missing = True
        set_conn(ctl, CONN_LOGIN, 'eisy login information is not available - turn on Allow API '
                                  'Access for this plugin and restart it.')
        return
    ctl._login_missing = False
    ctl._isy = make_isy(info)
    _spawn(ctl, startup_load, ctl)


def _login_show(ctl):
    '''Tell the person the plugin has no eisy login information (unless it has arrived since, or
    the plugin is stopping).'''
    if getattr(ctl, '_isy', None) is not None or getattr(ctl, '_stopping', False):
        return
    set_conn(ctl, CONN_LOGIN, 'No eisy login information received - turn on Allow API Access '
                              'for this plugin and restart it.')
    try:
        init_export_line(ctl, push=False)      # no profile update when the plugin has no API access
    except Exception:
        LOGGER.exception('Could not set the Last Export line')


def _login_timeout(ctl):
    '''LOGIN_WAIT_S seconds after the start and still no eisy login information. If the eisy already
    sent its login event without credentials, the notice for that is on screen: leave it alone.
    Otherwise, on a new install (no read of the eisy has ever worked) say so at once. If a read has
    worked before and the plugin is still within the quiet period, the eisy is probably still
    starting after a restart: show only the waiting text on the Connection line (no notice) and look
    again when the quiet period ends. A login that arrives meanwhile starts the normal read and
    replaces the waiting text with Connected.'''
    if getattr(ctl, '_isy', None) is not None or getattr(ctl, '_stopping', False):
        return
    if getattr(ctl, '_login_missing', False):
        return
    if getattr(ctl, '_login_seen', False) and in_window(ctl):
        left = STARTUP_WINDOW_S - (time.time() - ctl._t0)
        LOGGER.warning('No eisy login information yet, but a read of the eisy has worked before - the eisy may '
                       'still be starting; no notice until %d seconds from now', int(left))
        set_conn(ctl, CONN_FAIL, WAITING_TEXT, notice=False)
        try:
            init_export_line(ctl, push=False)
        except Exception:
            LOGGER.exception('Could not set the Last Export line')
        t = threading.Timer(max(1, left) + 1, _login_final, [ctl])
        t.daemon = True
        ctl._login_timer = t
        t.start()
        return
    _login_show(ctl)


def _login_final(ctl):
    '''The quiet period is over: if there is still no eisy login information, say so now.'''
    ctl._login_timer = None
    if getattr(ctl, '_isy', None) is None and not getattr(ctl, '_stopping', False):
        LOGGER.error('No eisy login information after %d minutes', STARTUP_WINDOW_S // 60)
    _login_show(ctl)


def on_params(ctl, params):
    '''Configuration page saved: remember find/search, and apply what the person changed.'''
    _ensure(ctl)
    p = params or {}
    try:
        if ctl._params is None:
            ctl._params = udi_interface.Custom(ctl.poly, 'customparams')
        ctl._params.load(p)
    except Exception:
        LOGGER.warning('Could not load the Configuration values')
    find = str(p.get('find', '') or '').strip()
    search = str(p.get('search', '') or '').strip()
    ctl._param_find, ctl._param_search = find, search
    if not (ctl._started and ctl._isy is not None):
        return
    v = ctl._view
    changes = param_changes(v.text, v.search, find, search, ctl._echo)
    LOGGER.info('Configuration saved: find=%r search=%r (viewer shows %r / %r); applying %s',
                find, search, v.text, v.search, changes or 'nothing')
    if changes:
        _spawn(ctl, do_params, ctl, changes)


def start(ctl):
    _ensure(ctl)
    ctl._t0 = time.time()              # the quiet period (STARTUP_WINDOW_S) counts from here
    st = _load_state(ctl)
    ctl._login_seen = bool(st.get(LOGIN_SEEN_KEY))
    if not st.get('migrated_040'):
        # 0.2.0 saved Node picks as plain numbers (for example 0); start again from the Configuration values.
        _save_state(ctl, migrated_040=True)
    addr = ctl.poly.getValidAddress(VIEW_ADDRESS)
    name = ctl.poly.getValidName('Variable Viewer')
    node = VarViewNode(ctl.poly, ctl.address, addr, name, ctl)
    ctl.poly.addNode(node)
    ctl._viewer = node
    ctl.poly.subscribe(ctl.poly.ISY, lambda info: on_isy_info(ctl, info))
    try:
        ctl.poly.send({'getIsyInfo': {}}, 'system')
    except Exception:
        LOGGER.exception('getIsyInfo request failed')
    ctl._started = True
    t = threading.Timer(LOGIN_WAIT_S, _login_timeout, [ctl])
    t.daemon = True
    t.start()
    LOGGER.info('Node Variable %s started', PLUGIN_VERSION)


def stop(ctl):
    ctl._stopping = True
    for name in ('_wait_timer', '_login_timer'):
        t = getattr(ctl, name, None)
        if t is not None:
            try:
                t.cancel()
            except Exception:
                pass


# ---------------------------------------------------------------- node class
_DRIVERS = (
    [{'driver': 'NOTE1', 'value': 1, 'uom': 25, 'name': 'Note'},
     {'driver': 'NOTE2', 'value': 1, 'uom': 25, 'name': 'Note'},
     {'driver': 'ST', 'value': 0, 'uom': 56, 'name': 'Nodes Matched'},
     {'driver': 'SELECTION', 'value': 0, 'uom': 25, 'name': 'Selection'},
     {'driver': 'SEARCH', 'value': 0, 'uom': 25, 'name': 'Search'},
     {'driver': 'VAR_COUNT', 'value': 0, 'uom': 56, 'name': 'Variables Found'},
     {'driver': 'PAGE_OF', 'value': 0, 'uom': 25, 'name': 'Page'},
     {'driver': 'DETAIL', 'value': 0, 'uom': 25, 'name': 'Detail Level'},
     {'driver': 'CONN', 'value': 0, 'uom': 25, 'name': 'Connection'},
     {'driver': 'LAST_EXPORT', 'value': 0, 'uom': 25, 'name': 'Last Export'}]
    + [{'driver': rid, 'value': 0, 'uom': 25, 'name': rid} for rid in ROW_IDS]
)


class VarViewNode(udi_interface.Node):
    id = 'varview'
    drivers = _DRIVERS

    def __init__(self, polyglot, primary, address, name, ctl):
        super().__init__(polyglot, primary, address, name)
        self.ctl = ctl

    def set_node(self, command=None):
        text = pick_choice(self.ctl._node_choices, command)
        if text is None:
            LOGGER.warning('Node pick not understood: %s', command)
            return
        _spawn(self.ctl, do_node, self.ctl, text)

    def search(self, command=None):
        text = pick_choice(self.ctl._search_choices, command)
        if text is None:
            LOGGER.warning('Search pick not understood: %s', command)
            return
        _spawn(self.ctl, do_search, self.ctl, text)

    def clear_search(self, command=None):
        _spawn(self.ctl, do_search, self.ctl, '')

    def detail(self, command=None):
        _spawn(self.ctl, do_detail, self.ctl, _to_int(_cmd_text(command)))

    def next_page(self, command=None):
        _spawn(self.ctl, do_page, self.ctl, 1)

    def prev_page(self, command=None):
        _spawn(self.ctl, do_page, self.ctl, -1)

    def refresh(self, command=None):
        _spawn(self.ctl, do_refresh, self.ctl)

    def export(self, command=None):
        _spawn(self.ctl, do_export, self.ctl)

    commands = {'NODE': set_node, 'SEARCH': search, 'CLRSEARCH': clear_search, 'DETAIL': detail,
                'NEXT': next_page, 'PREV': prev_page, 'REFRESH': refresh, 'EXPORT': export}
