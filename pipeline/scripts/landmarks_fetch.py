import json, os, re, sys, time, math, urllib.request, urllib.parse, urllib.error
from shapely.geometry import Polygon
from shapely.validation import explain_validity

SP = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
RAW = os.path.join(SP, 'dl_osm', 'landmarks_raw')
OUT = os.path.join(SP, 'work', 'landmarks.json')
os.makedirs(RAW, exist_ok=True)
URLS = ['https://overpass-api.de/api/interpreter', 'https://overpass.kumi.systems/api/interpreter']
RADIUS = 350

# n, name, lat, lon, name regexes (matched against name/alt_name/official_name/old_name/loc_name/short_name), address pairs (housenumber, street regex), kind
L = [
 (1, "One World Trade Center", 40.7130, -74.0132, [r"one world trade|1 world trade|freedom tower"], [("285", r"fulton")]),
 (2, "3 World Trade Center", 40.7105, -74.0119, [r"(3|three) world trade"], [("175", r"greenwich")]),
 (3, "Woolworth Building", 40.7124, -74.0080, [r"woolworth"], [("233", r"broadway")]),
 (4, "70 Pine Street", 40.7062, -74.0073, [r"70 pine|american international building"], [("70", r"pine")]),
 (5, "40 Wall Street", 40.7069, -74.0094, [r"40 wall|trump building|manhattan company"], [("40", r"wall")]),
 (6, "Empire State Building", 40.7484, -73.9857, [r"empire state"], [("350", r"5th|fifth")]),
 (7, "Chrysler Building", 40.7516, -73.9755, [r"chrysler"], [("405", r"lexington")]),
 (8, "One Vanderbilt", 40.7531, -73.9785, [r"one vanderbilt|1 vanderbilt"], [("1", r"vanderbilt"), ("377", r"madison|5th|fifth")]),
 (9, "Central Park Tower", 40.7663, -73.9810, [r"central park tower|nordstrom"], [("217", r"57")]),
 (10, "Steinway Tower / 111 West 57th Street", 40.7646, -73.9776, [r"steinway tower|111 west 57|111 w 57"], [("111", r"57")]),
 (11, "432 Park Avenue", 40.7616, -73.9719, [r"432 park"], [("432", r"park")]),
 (12, "30 Hudson Yards", 40.7540, -74.0010, [r"30 hudson yards"], [("30", r"hudson yards")]),
 (13, "Bank of America Tower (One Bryant Park)", 40.7557, -73.9845, [r"bank of america tower|one bryant park|1 bryant park"], [("1", r"bryant park"), ("110", r"43")]),
 (14, "The New York Times Building", 40.7563, -73.9902, [r"new york times"], [("620", r"8th|eighth")]),
 (15, "30 Rockefeller Plaza", 40.7593, -73.9794, [r"30 rock|ge building|comcast building|rca building"], [("30", r"rockefeller")]),
 (16, "Flatiron Building", 40.7411, -73.9897, [r"flatiron|fuller building"], [("175", r"5th|fifth")]),
 (17, "United Nations Secretariat Building", 40.7489, -73.9680, [r"secretariat"], []),
 (18, "Grand Central Terminal", 40.7527, -73.9772, [r"grand central"], [("89", r"42")]),
 (19, "Madison Square Garden", 40.7505, -73.9934, [r"madison square garden"], [("4", r"pennsylvania")]),
 (20, "Yankee Stadium", 40.8296, -73.9262, [r"yankee stadium"], [("1", r"161|river")]),
 (21, "Barclays Center", 40.6826, -73.9754, [r"barclays center"], [("620", r"atlantic")]),
 (22, "The Brooklyn Tower (9 DeKalb Avenue)", 40.6905, -73.9832, [r"brooklyn tower|9 dekalb"], [("9", r"dekalb")]),
 (23, "Williamsburg Savings Bank Tower (One Hanson Place)", 40.6855, -73.9772, [r"williamsburgh? savings|one hanson|1 hanson|hanson place"], [("1", r"hanson")]),
 (24, "Skyline Tower, Long Island City", 40.7470, -73.9422, [r"skyline tower"], [("3", r"court square")]),
 (25, "99 Hudson Street, Jersey City", 40.7166, -74.0365, [r"99 hudson"], [("99", r"hudson")]),
 (26, "Goldman Sachs Tower (30 Hudson Street), Jersey City", 40.7146, -74.0326, [r"goldman sachs|30 hudson street"], [("30", r"hudson")]),
 (27, "Washington Square Arch", 40.7312, -73.9971, [r"washington (square )?(memorial )?arch|washington square arch"], []),
]


def post(q):
    data = urllib.parse.urlencode({'data': q}).encode()
    last = None
    for attempt in range(6):
        url = URLS[0] if attempt < 3 else URLS[1]
        try:
            req = urllib.request.Request(url, data=data, headers={'User-Agent': 'map-preview-script/0.1'})
            with urllib.request.urlopen(req, timeout=150) as r:
                txt = r.read().decode('utf-8')
            j = json.loads(txt)
            if 'elements' in j:
                if 'remark' in j and 'runtime error' in j.get('remark', ''):
                    raise RuntimeError(j['remark'])
                return j
        except urllib.error.HTTPError as e:
            last = 'HTTP %s' % e.code
        except Exception as e:
            last = repr(e)
        wait = 10 * (attempt + 1)
        print('  retry after', last, 'sleep', wait, flush=True)
        time.sleep(wait)
    raise RuntimeError('failed: ' + str(last))


def query(lat, lon):
    a = '(around:%d,%.5f,%.5f)' % (RADIUS, lat, lon)
    return ('[out:json][timeout:120];(way[building]%s;relation[building]%s;way["building:part"]%s;'
            'relation["building:part"]%s;way[leisure=stadium]%s;relation[leisure=stadium]%s;'
            'way[historic]%s;relation[historic]%s;way[man_made]%s;way[tourism=attraction]%s;);out tags geom;') % ((a,) * 10)


def fetch_all():
    for (n, name, lat, lon, *_ ) in L:
        fn = os.path.join(RAW, 'lm_%02d.json' % n)
        if os.path.exists(fn) and os.path.getsize(fn) > 20:
            continue
        print('fetch', n, name, flush=True)
        j = post(query(lat, lon))
        with open(fn, 'w', encoding='utf-8') as f:
            json.dump(j, f)
        time.sleep(2)


# ---------- parsing ----------
def parse_h(v):
    if v is None:
        return None
    s = str(v).strip().lower().replace(',', '.')
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(m|meters?|metres?)?", s)
    if m:
        return float(m.group(1))
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(ft|feet|')\s*(?:(\d+(?:\.\d+)?)\s*(\"|in|inch|inches)?)?", s)
    if m:
        ft = float(m.group(1)) + (float(m.group(3)) / 12 if m.group(3) else 0)
        return ft * 0.3048
    return None


def r7(c):
    return [round(c[0], 7), round(c[1], 7)]


def geom_to_ring(g):
    pts = [[p['lat'], p['lon']] for p in g]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    return pts


def stitch(ways):
    """ways: list of lists of (lat,lon) tuples. returns (rings, unclosed_count)"""
    segs = [list(w) for w in ways if len(w) >= 2]
    rings = []
    bad = 0
    while segs:
        cur = segs.pop(0)
        progress = True
        while cur[0] != cur[-1] and progress:
            progress = False
            for i, s in enumerate(segs):
                if s[0] == cur[-1]:
                    cur += s[1:]
                elif s[-1] == cur[-1]:
                    cur += s[::-1][1:]
                elif s[-1] == cur[0]:
                    cur = s[:-1] + cur
                elif s[0] == cur[0]:
                    cur = s[::-1][:-1] + cur
                else:
                    continue
                segs.pop(i)
                progress = True
                break
        if cur[0] == cur[-1] and len(cur) >= 4:
            rings.append(cur[:-1])
        else:
            bad += 1
    return rings, bad


def element_rings(e):
    """returns (list of outer rings as [[lat,lon]], note)"""
    if e['type'] == 'way':
        if 'geometry' not in e:
            return [], 'no geometry'
        pts = [(p['lat'], p['lon']) for p in e['geometry']]
        if len(pts) < 4 or pts[0] != pts[-1]:
            return [], 'way not closed'
        return [[list(p) for p in pts[:-1]]], ''
    outers = []
    for m in e.get('members', []):
        if m.get('role') in ('outer', '', 'outline') and m.get('type') == 'way' and 'geometry' in m:
            outers.append([(p['lat'], p['lon']) for p in m['geometry']])
    rings, bad = stitch(outers)
    note = ('%d outer segment group(s) did not close' % bad) if bad else ''
    return [[list(p) for p in r] for r in rings], note


def to_poly(ring):
    try:
        p = Polygon([(c[1] * 84330, c[0] * 110574) for c in ring])
        return p
    except Exception:
        return None


def best_ring(rings):
    best = None
    for r in rings:
        p = to_poly(r)
        if p is not None and (best is None or abs(p.area) > best[1]):
            best = (r, abs(p.area))
    return best[0] if best else None


NAMEKEYS = ['name', 'alt_name', 'official_name', 'old_name', 'loc_name', 'short_name', 'name:en']


def match(e, spec):
    t = e.get('tags', {})
    _, _, _, _, regs, addrs = spec[:6]
    for k in NAMEKEYS:
        v = t.get(k)
        if v:
            for rg in regs:
                if re.search(rg, v, re.I):
                    return k, v
    hn, st = t.get('addr:housenumber'), t.get('addr:street')
    if hn and st:
        for h, s in addrs:
            if hn.split(';')[0].strip() == h and re.search(s, st, re.I):
                return 'address', hn + ' ' + st
    return None


def centroid_dist_m(ring, lat, lon):
    p = to_poly(ring)
    c = p.centroid
    return math.hypot(c.x - lon * 84330, c.y - lat * 110574)


def load_rel(n, e):
    fn = os.path.join(RAW, 'lm_%02d_rel_%d.json' % (n, e['id']))
    if not (os.path.exists(fn) and os.path.getsize(fn) > 20):
        print('fetch relation', n, e['id'], flush=True)
        time.sleep(2)
        j = post('[out:json][timeout:120];relation(%d);out geom;' % e['id'])
        with open(fn, 'w', encoding='utf-8') as f:
            json.dump(j, f)
    j = json.load(open(fn, encoding='utf-8'))
    for x in j['elements']:
        if x['id'] == e['id']:
            x.setdefault('tags', e.get('tags', {}))
            return x
    return e


def process(spec):
    n, name, lat, lon = spec[:4]
    j = json.load(open(os.path.join(RAW, 'lm_%02d.json' % n), encoding='utf-8'))
    els = j['elements']
    cands = []
    notes = []
    for e in els:
        t = e.get('tags', {})
        if 'building:part' in t and 'building' not in t:
            continue
        m = match(e, spec)
        if not m:
            continue
        if e['type'] == 'relation' and 'members' not in e:
            e = load_rel(n, e)
        rings, rn = element_rings(e)
        r = best_ring(rings)
        if r is None:
            notes.append('candidate %s/%d (%s) unusable: %s' % (e['type'], e['id'], t.get('name'), rn or 'no ring'))
            continue
        p = to_poly(r)
        d = centroid_dist_m(r, lat, lon)
        if d > 400 or not (p.is_valid and p.area > 0):
            notes.append('candidate %s/%d (%s) rejected: dist %.0fm valid=%s' % (e['type'], e['id'], t.get('name'), d, p.is_valid))
            continue
        h = parse_h(t.get('height'))
        isb = 'building' in t
        nm_score = 1 if m[0] == 'address' else (3 if m[0] == 'name' else 2)
        cands.append(dict(e=e, ring=r, ringnote=rn, m=m, h=h, area=p.area, d=d, score=(nm_score, 1 if isb else 0, h or 0, p.area)))
    rec = dict(n=n, name=name, found=False, osm=None, matched_on=None, height_m=None, height_raw=None, outline=None, parts=[], notes='')
    if not cands:
        # fallback listing of nearby named features for the notes
        near = sorted({(e.get('tags', {}).get('name') or '?') for e in els if e.get('tags', {}).get('name')})[:25]
        rec['notes'] = 'No matching named/addressed feature within search radius. ' + '; '.join(notes) + ' Nearby named: ' + ', '.join(near)
        return rec
    cands.sort(key=lambda c: c['score'], reverse=True)
    c = cands[0]
    e = c['e']
    t = e['tags']
    rec['found'] = True
    rec['osm'] = '%s/%d' % (e['type'], e['id'])
    rec['matched_on'] = c['m'][0] + ': ' + c['m'][1]
    rec['height_raw'] = t.get('height')
    rec['height_m'] = None if c['h'] is None else round(c['h'], 2)
    rec['outline'] = [r7(p) for p in c['ring']]
    nn = []
    if t.get('name'):
        nn.append('tags name=%r' % t['name'])
    if c['ringnote']:
        nn.append('ring note: ' + c['ringnote'])
    if c['h'] is None:
        extra = {k: t[k] for k in ('building:levels', 'building:height', 'roof:height') if k in t}
        nn.append('main outline has no parseable height tag; ' + (json.dumps(extra) if extra else 'no levels tags either'))
    for o in cands[1:6]:
        nn.append('alt candidate %s/%d name=%r h=%s area=%.0f' % (o['e']['type'], o['e']['id'], o['e']['tags'].get('name'), o['e']['tags'].get('height'), o['area']))
    # parts
    mainpoly = to_poly(c['ring'])
    parts = []
    for pe in els:
        pt = pe.get('tags', {})
        if 'building:part' not in pt:
            continue
        rings, rn = element_rings(pe)
        r = best_ring(rings)
        if r is None:
            continue
        pp = to_poly(r)
        if pp is None or not pp.is_valid or pp.area <= 0:
            continue
        if not mainpoly.buffer(0).intersects(pp):
            continue
        inter = mainpoly.buffer(0).intersection(pp).area
        if inter < 0.3 * pp.area:
            continue
        h = parse_h(pt.get('height'))
        mh = parse_h(pt.get('min_height'))
        part = {'osm': '%s/%d' % (pe['type'], pe['id']), 'height_m': None if h is None else round(h, 2),
                'min_height_m': None if mh is None else round(mh, 2),
                'height_raw': pt.get('height'), 'min_height_raw': pt.get('min_height'),
                'ring': [r7(p) for p in r]}
        for k, kk in (('building:levels', 'levels_raw'), ('building:min_level', 'min_level_raw'), ('roof:height', 'roof_height_raw'), ('name', 'name')):
            if k in pt:
                part[kk] = pt[k]
        if rn:
            part['ring_note'] = rn
        parts.append(part)
    parts.sort(key=lambda p: (p['min_height_m'] or 0, p['height_m'] or 0))
    rec['parts'] = parts
    if parts and all(p['height_m'] is None for p in parts):
        nn.append('no part has a parseable height')
    nmiss = sum(1 for p in parts if p['height_m'] is None)
    if nmiss and nmiss < len(parts):
        nn.append('%d part(s) without height (levels fields recorded where present)' % nmiss)
    rec['notes'] = '; '.join(nn + notes)
    return rec


def validate(rec, spec):
    flags = []
    if not rec['found']:
        return ['NOT FOUND']
    p = to_poly(rec['outline'])
    if p is None or not p.is_valid:
        flags.append('invalid polygon: ' + (explain_validity(p) if p is not None else 'none'))
    else:
        if not (50 <= p.area <= 300000):
            flags.append('area %.0f m2 out of range' % p.area)
    d = centroid_dist_m(rec['outline'], spec[2], spec[3])
    if d > 400:
        flags.append('centroid %.0f m away' % d)
    if rec['outline'][0] == rec['outline'][-1]:
        flags.append('outline repeats first point')
    mh = rec['height_m']
    mx = max([q['height_m'] for q in rec['parts'] if q['height_m'] is not None] or [0])
    if mh is not None and mx > 1.2 * mh:
        flags.append('part height %.1f > 1.2 x main %.1f' % (mx, mh))
    if mh is None:
        flags.append('main height missing' + (' (max part %.1f)' % mx if mx else ''))
    for q in rec['parts']:
        if q['ring'][0] == q['ring'][-1]:
            flags.append('part ring repeats first point')
            break
        pq = to_poly(q['ring'])
        if pq is None or not pq.is_valid:
            flags.append('invalid part ring %s' % q['osm'])
    return flags


def main():
    if '--nofetch' not in sys.argv:
        fetch_all()
    recs = []
    for spec in L:
        rec = process(spec)
        fl = validate(rec, spec)
        rec['flags'] = fl
        recs.append(rec)
        mx = max([q['height_m'] for q in rec['parts'] if q['height_m'] is not None] or [0])
        print(rec['n'], rec['name'], 'FOUND' if rec['found'] else 'no', rec['osm'], rec['height_m'], 'parts=%d' % len(rec['parts']), 'maxpart=%s' % mx, fl)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write('[\n')
        for i, r in enumerate(recs):
            out = {k: v for k, v in r.items() if k != 'flags'}
            if r['flags']:
                out['notes'] = (out['notes'] + ' | FLAGS: ' + '; '.join(r['flags'])).strip(' |')
            f.write(json.dumps(out, separators=(',', ':')) + (',\n' if i < len(recs) - 1 else '\n'))
        f.write(']\n')


main()
