"""Prepara un file di confini leggero (regioni italiane e Stati vicini) per il radar del sito.
Scarica i due file originali (openpolis/ISTAT CC BY 4.0 e world.geo.json), tiene solo la zona del radar,
semplifica le linee e scrive confini.json (poche centinaia di KB invece di molti MB)."""
import json, os, sys, urllib.request

URL_REG = 'https://raw.githubusercontent.com/openpolis/geojson-italy/master/geojson/limits_IT_regions.geojson'
URL_PAESI = 'https://raw.githubusercontent.com/johan/world.geo.json/master/countries.geo.json'
PAESI = {'CHE', 'FRA', 'DEU', 'AUT', 'SVN', 'LIE'}
VISTA = (42.6, 1.8, 50.5, 13.6)       # lat min, lon min, lat max, lon max
TOL = 0.004                           # gradi (circa 400 m): invisibile alla scala del radar


def scarica(url):
    err = None
    for n in range(4):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'prendiquota-confini'})
            return json.loads(urllib.request.urlopen(req, timeout=120).read().decode('utf-8'))
        except Exception as e:  # noqa
            err = e
    raise err


def semplifica(pts, tol):
    """Douglas-Peucker iterativo."""
    if len(pts) < 3:
        return pts
    tieni = [False] * len(pts)
    tieni[0] = tieni[-1] = True
    pila = [(0, len(pts) - 1)]
    while pila:
        a, b = pila.pop()
        ax, ay = pts[a]
        bx, by = pts[b]
        dx, dy = bx - ax, by - ay
        den = dx * dx + dy * dy
        dmax, imax = 0.0, -1
        for i in range(a + 1, b):
            px, py = pts[i]
            if den == 0:
                d = ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
            else:
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / den))
                d = ((px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2) ** 0.5
            if d > dmax:
                dmax, imax = d, i
        if dmax > tol and imax > 0:
            tieni[imax] = True
            pila += [(a, imax), (imax, b)]
    return [p for p, k in zip(pts, tieni) if k]


def anelli(geom, out):
    if not geom:
        return
    polis = [geom['coordinates']] if geom['type'] == 'Polygon' else geom['coordinates'] if geom['type'] == 'MultiPolygon' else []
    for p in polis:
        for ring in p:
            xs = [c[0] for c in ring]
            ys = [c[1] for c in ring]
            if max(xs) < VISTA[1] or min(xs) > VISTA[3] or max(ys) < VISTA[0] or min(ys) > VISTA[2]:
                continue
            s = semplifica([(c[0], c[1]) for c in ring], TOL)
            if len(s) >= 4:
                out.append([[round(y, 3), round(x, 3)] for x, y in s])      # [lat, lon] come vuole Leaflet


def main():
    uscita = sys.argv[1] if len(sys.argv) > 1 else 'uscita-confini'
    os.makedirs(uscita, exist_ok=True)
    paesi, reg = [], []
    for f in scarica(URL_PAESI)['features']:
        if f.get('id') in PAESI:
            anelli(f['geometry'], paesi)
    for f in scarica(URL_REG)['features']:
        anelli(f['geometry'], reg)
    if len(reg) < 15 or len(paesi) < 5:
        raise SystemExit('confini incompleti: regioni %d, Stati %d' % (len(reg), len(paesi)))
    with open(os.path.join(uscita, 'confini.json'), 'w') as fp:
        json.dump({'paesi': paesi, 'reg': reg}, fp, separators=(',', ':'))
    print('fatto: %d anelli di regioni, %d di Stati, %.0f KB' % (len(reg), len(paesi), os.path.getsize(os.path.join(uscita, 'confini.json')) / 1024))


if __name__ == '__main__':
    main()
