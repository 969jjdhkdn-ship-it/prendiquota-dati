#!/usr/bin/env python3
"""Prendi Quota - riepilogo giornaliero: cartine di temperatura (attuale, massima e minima di oggi).

Legge le stazioni gia' raccolte dal sito (ARPA, aeroporti, MeteoNetwork, Mistral, Valle d'Aosta),
tiene il minimo e il massimo del giorno per ogni stazione, stima la temperatura su tutta
la zona con una interpolazione che tiene conto della quota e disegna le cartine in PNG.

Uso: python mappe_riepilogo.py CARTELLA_USCITA
Test senza rete: PQ_TEST=cartella_con_file_finti (vedi leggi_url / carica_dem)
"""
import io, json, math, os, sys, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta

import numpy as np
from PIL import Image, ImageDraw
from scipy.spatial import cKDTree
from scipy.ndimage import gaussian_filter

RAW = 'https://raw.githubusercontent.com/969jjdhkdn-ship-it/prendiquota-dati/'
URL_LIVE = RAW + 'dati-live/stazioni.json'
URL_MNW = RAW + 'dati-meteonetwork/meteonetwork.json'
URL_MST = RAW + 'dati-mistral/mistral.json'
URL_ILM = RAW + 'dati-ilmeteo/ilmeteo.json'
URL_VDA = RAW + 'dati-vda/vda.json'
URL_STATO = RAW + 'dati-riepilogo/stato.json'
URL_REG = 'https://raw.githubusercontent.com/openpolis/geojson-italy/master/geojson/limits_IT_regions.geojson'
URL_PROV = 'https://raw.githubusercontent.com/openpolis/geojson-italy/master/geojson/limits_IT_provinces.geojson'
URL_DEM = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png'
UA = 'PrendiQuota/1.0 (+https://prendiquota.com; mappe non commerciali)'
TEST = os.environ.get('PQ_TEST')

GRADIENTE = 0.0060      # gradi per metro: temperatura che cala con la quota
ETA_MAX_MIN = 120        # una stazione conta solo se ha misurato negli ultimi 120 minuti

# codici ISTAT delle regioni
NORD = {1, 2, 3, 4, 5, 6, 7, 8}
ZONE = {
    'lombardia': dict(nome='Lombardia', reg={3}, bbox=(8.35, 44.6, 11.5, 46.75), z=9, vicini={1, 2, 4, 5, 8}),
    'nord': dict(nome='Nord Italia', reg=NORD, bbox=(6.5, 43.4, 14.0, 47.2), z=8, vicini=set()),
    'italia': dict(nome='Italia', reg=set(range(1, 21)), bbox=(6.4, 35.4, 18.9, 47.2), z=7, vicini=set()),
}
# regioni (gruppi calcolati da due lavori separati per stare nei tempi): codice ISTAT, riquadro, ingrandimento
_R = [  # chiave, nome, codice, (lon0, lat0, lon1, lat1), z, gruppo
    ('piemonte', 'Piemonte', 1, (6.55, 44.0, 9.3, 46.55), 9, 'reg1'),
    ('valdaosta', "Valle d'Aosta", 2, (6.75, 45.40, 7.95, 46.05), 10, 'reg1'),
    ('trentinoaltoadige', 'Trentino-Alto Adige', 4, (10.35, 45.6, 12.55, 47.15), 9, 'reg1'),
    ('veneto', 'Veneto', 5, (10.6, 44.7, 13.15, 46.7), 9, 'reg1'),
    ('friuli', 'Friuli Venezia Giulia', 6, (12.3, 45.5, 13.95, 46.7), 10, 'reg1'),
    ('liguria', 'Liguria', 7, (7.45, 43.7, 10.1, 44.7), 9, 'reg1'),
    ('emiliaromagna', 'Emilia-Romagna', 8, (9.15, 43.7, 12.85, 45.2), 9, 'reg1'),
    ('toscana', 'Toscana', 9, (9.6, 42.2, 12.45, 44.55), 9, 'reg1'),
    ('umbria', 'Umbria', 10, (11.8, 42.3, 13.4, 43.7), 10, 'reg1'),
    ('marche', 'Marche', 11, (12.05, 42.65, 13.95, 44.0), 9, 'reg1'),
    ('lazio', 'Lazio', 12, (11.3, 40.75, 14.1, 42.9), 9, 'reg2'),
    ('abruzzo', 'Abruzzo', 13, (13.0, 41.65, 14.85, 42.95), 10, 'reg2'),
    ('molise', 'Molise', 14, (13.9, 41.3, 15.2, 42.1), 10, 'reg2'),
    ('campania', 'Campania', 15, (13.7, 39.95, 15.9, 41.55), 9, 'reg2'),
    ('puglia', 'Puglia', 16, (14.9, 39.7, 18.65, 42.2), 9, 'reg2'),
    ('basilicata', 'Basilicata', 17, (15.3, 39.9, 16.95, 41.2), 10, 'reg2'),
    ('calabria', 'Calabria', 18, (15.6, 37.85, 17.3, 40.2), 9, 'reg2'),
    ('sicilia', 'Sicilia', 19, (12.3, 36.5, 15.8, 38.5), 9, 'reg2'),
    ('sardegna', 'Sardegna', 20, (8.0, 38.8, 9.95, 41.35), 9, 'reg2'),
]
ZONE_REG = {k: dict(nome=n, reg={c}, bbox=b, z=z, vicini=set(), gruppo=g) for k, n, c, b, z, g in _R}
CAPOLUOGHI_IT = [
    ('Torino', 45.070, 7.687), ('Cuneo', 44.384, 7.543), ('Asti', 44.900, 8.206), ('Alessandria', 44.913, 8.615), ('Novara', 45.446, 8.622),
    ('Vercelli', 45.321, 8.423), ('Biella', 45.566, 8.053), ('Verbania', 45.921, 8.552), ('Aosta', 45.737, 7.320), ('Trento', 46.067, 11.121),
    ('Bolzano', 46.499, 11.356), ('Venezia', 45.441, 12.316), ('Verona', 45.438, 10.992), ('Vicenza', 45.547, 11.545), ('Padova', 45.407, 11.877),
    ('Treviso', 45.667, 12.243), ('Belluno', 46.140, 12.216), ('Rovigo', 45.070, 11.790), ('Trieste', 45.650, 13.777), ('Udine', 46.063, 13.235),
    ('Gorizia', 45.941, 13.622), ('Pordenone', 45.956, 12.660), ('Genova', 44.407, 8.934), ('Savona', 44.309, 8.477), ('Imperia', 43.888, 8.039),
    ('La Spezia', 44.103, 9.824), ('Bologna', 44.494, 11.343), ('Modena', 44.647, 10.925), ('Parma', 44.801, 10.328), ('Reggio Emilia', 44.698, 10.630),
    ('Piacenza', 45.052, 9.693), ('Ferrara', 44.836, 11.620), ('Ravenna', 44.418, 12.203), ('Forlì', 44.222, 12.041), ('Rimini', 44.061, 12.566),
    ('Firenze', 43.770, 11.256), ('Pisa', 43.716, 10.401), ('Livorno', 43.548, 10.311), ('Lucca', 43.843, 10.503), ('Arezzo', 43.463, 11.881),
    ('Siena', 43.318, 11.331), ('Grosseto', 42.760, 11.110), ('Massa', 44.036, 10.139), ('Pistoia', 43.933, 10.917), ('Prato', 43.881, 11.097),
    ('Perugia', 43.111, 12.389), ('Terni', 42.563, 12.643), ('Ancona', 43.617, 13.517), ('Pesaro', 43.910, 12.913), ('Macerata', 43.300, 13.453),
    ('Ascoli Piceno', 42.854, 13.575), ('Fermo', 43.160, 13.719), ('Roma', 41.903, 12.496), ('Latina', 41.467, 12.903), ('Frosinone', 41.640, 13.340),
    ('Viterbo', 42.420, 12.108), ('Rieti', 42.404, 12.857), ("L'Aquila", 42.350, 13.399), ('Pescara', 42.461, 14.216), ('Chieti', 42.351, 14.168),
    ('Teramo', 42.659, 13.704), ('Campobasso', 41.560, 14.660), ('Isernia', 41.596, 14.233), ('Napoli', 40.852, 14.268), ('Salerno', 40.682, 14.768),
    ('Caserta', 41.073, 14.333), ('Avellino', 40.915, 14.790), ('Benevento', 41.130, 14.782), ('Bari', 41.117, 16.872), ('Lecce', 40.352, 18.169),
    ('Taranto', 40.464, 17.247), ('Foggia', 41.462, 15.544), ('Brindisi', 40.632, 17.936), ('Potenza', 40.640, 15.805), ('Matera', 40.667, 16.604),
    ('Catanzaro', 38.910, 16.587), ('Cosenza', 39.299, 16.254), ('Reggio Calabria', 38.111, 15.661), ('Crotone', 39.081, 17.127),
    ('Vibo Valentia', 38.676, 16.101), ('Palermo', 38.116, 13.361), ('Catania', 37.502, 15.087), ('Messina', 38.194, 15.554),
    ('Siracusa', 37.075, 15.287), ('Trapani', 38.018, 12.514), ('Agrigento', 37.311, 13.577), ('Caltanissetta', 37.490, 14.062),
    ('Enna', 37.567, 14.280), ('Ragusa', 36.927, 14.726), ('Cagliari', 39.223, 9.121), ('Sassari', 40.726, 8.556), ('Nuoro', 40.321, 9.330),
    ('Oristano', 39.906, 8.592)]
TIPI = {
    'attuale': 'Temperatura a 2 m [°C]',
    'massima': 'Temperatura massima di oggi [°C]',
    'minima': 'Temperatura minima di oggi [°C]',
    'pioggia3': 'Pioggia delle ultime 3 ore [mm]',
    'pioggia6': 'Pioggia delle ultime 6 ore [mm]',
    'pioggia12': 'Pioggia delle ultime 12 ore [mm]',
    'pioggia24': 'Pioggia delle ultime 24 ore [mm]',
    'pioggia48': 'Pioggia delle ultime 48 ore [mm]',
}
CITTA = {
    'lombardia': [('Milano', 45.464, 9.190), ('Bergamo', 45.698, 9.677), ('Brescia', 45.541, 10.212), ('Como', 45.808, 9.085),
                  ('Cremona', 45.133, 10.042), ('Lecco', 45.856, 9.397), ('Lodi', 45.314, 9.503), ('Mantova', 45.156, 10.791),
                  ('Monza', 45.584, 9.274), ('Pavia', 45.186, 9.155), ('Sondrio', 46.170, 9.872), ('Varese', 45.820, 8.825)],
    'nord': [('Torino', 45.070, 7.687), ('Aosta', 45.737, 7.320), ('Milano', 45.464, 9.190), ('Trento', 46.067, 11.121),
             ('Bolzano', 46.499, 11.356), ('Venezia', 45.441, 12.316), ('Trieste', 45.650, 13.777), ('Genova', 44.407, 8.934),
             ('Bologna', 44.494, 11.343), ('Verona', 45.438, 10.992), ('Bergamo', 45.698, 9.677), ('Brescia', 45.541, 10.212),
             ('Parma', 44.801, 10.328), ('Cuneo', 44.384, 7.543), ('Udine', 46.063, 13.235), ('Sondrio', 46.170, 9.872)],
    'italia': [('Torino', 45.070, 7.687), ('Aosta', 45.737, 7.320), ('Milano', 45.464, 9.190), ('Trento', 46.067, 11.121),
               ('Venezia', 45.441, 12.316), ('Trieste', 45.650, 13.777), ('Genova', 44.407, 8.934), ('Bologna', 44.494, 11.343),
               ('Firenze', 43.770, 11.256), ('Perugia', 43.111, 12.389), ('Ancona', 43.617, 13.517), ('Roma', 41.903, 12.496),
               ('L\'Aquila', 42.350, 13.399), ('Campobasso', 41.560, 14.660), ('Napoli', 40.852, 14.268), ('Bari', 41.117, 16.872),
               ('Potenza', 40.640, 15.805), ('Catanzaro', 38.910, 16.587), ('Palermo', 38.116, 13.361), ('Cagliari', 39.223, 9.121)],
}
CITTA_REG = {k: [c for c in CAPOLUOGHI_IT if cfg['bbox'][0] + 0.05 < c[2] < cfg['bbox'][2] - 0.05 and cfg['bbox'][1] + 0.05 < c[1] < cfg['bbox'][3] - 0.05]
             for k, cfg in ZONE_REG.items()}
# scala colori: (gradi, colore)
SCALA = [(-20, '#4a2a7a'), (-15, '#3f3fb0'), (-10, '#3f72d8'), (-6, '#4a9eec'), (-3, '#79c2f0'), (0, '#bfe6ec'),
         (3, '#c8ecac'), (6, '#a6e072'), (9, '#cde356'), (12, '#eeda3c'), (15, '#f8c23a'), (18, '#f4982c'),
         (21, '#ee6c26'), (24, '#e0391e'), (27, '#c21e1e'), (30, '#9c1222'), (33, '#780e22'), (36, '#5a0b1e'),
         (39, '#3f0918'), (42, '#2a0712')]
TMIN_SC, TMAX_SC = -20.0, 42.0
SCALA_PIOGGIA = [(0, '#f1f5f8'), (0.2, '#cfe8f7'), (1, '#9fd3f5'), (2, '#5fb4ee'), (5, '#2f86dd'), (10, '#1f5fc4'), (20, '#7a3fc0'),
                 (30, '#a01fa8'), (50, '#d0207a'), (75, '#e8402a'), (100, '#f08020'), (150, '#f5c030'), (200, '#fff060')]
PMIN_SC, PMAX_SC = 0.0, 200.0
TICK_PIOGGIA = [0.2, 1, 2, 5, 10, 20, 30, 50, 75, 100, 150, 200]

# ---------- pioggia da radar (Radar-DPC, Dipartimento della Protezione Civile, CC BY-SA 4.0) ----------
# scala a 15 gradini (mm), colori letti dalla barra della cartina di riferimento
LIV_R = [0.2, 0.5, 1, 2, 5, 10, 15, 20, 30, 40, 50, 75, 100, 150, 200]
COL_R = ['#cbe7f6', '#9ecef2', '#68aee5', '#4278d1', '#2b4cbd', '#4f9f60', '#7ec25a', '#cae25a', '#f2e15b', '#ecb64c',
         '#e47e3c', '#ce4834', '#a52b3d', '#942485', '#632499']
DPC = 'https://radar-api.protezionecivile.it'
DPC_ORIGIN = 'https://radar.protezionecivile.it'      # l'API chiede questa intestazione (lo dice la sua documentazione)
PROD_RADAR = {'pioggia3': ('CUM3', 3), 'pioggia6': ('CUM6', 6), 'pioggia12': ('CUM12', 12), 'pioggia24': ('CUM24', 24)}


def dpc_json(url, dati=None):
    ultimo = None
    for k in range(3):
        try:
            rq = urllib.request.Request(url, data=(json.dumps(dati).encode() if dati is not None else None),
                                        headers={'User-Agent': UA, 'origin': DPC_ORIGIN, 'content-type': 'application/json'},
                                        method='POST' if dati is not None else 'GET')
            with urllib.request.urlopen(rq, timeout=60) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as e:
            ultimo = e
            time.sleep(2 + 3 * k)
    raise RuntimeError('API radar: %s' % ultimo)


def dpc_scarica(tipo, ms=None):
    """Scarica un prodotto del radar DPC. Senza orario prende l'ultimo disponibile. Restituisce (byte, orario in ms)."""
    if ms is None:
        j = dpc_json(DPC + '/findLastProductByType?type=' + tipo)
        ms = int(j['lastProducts'][0]['time'])
    j = dpc_json(DPC + '/downloadProduct', {'productType': tipo, 'productDate': ms})
    rq = urllib.request.Request(j['url'], headers={'User-Agent': UA})
    for k in range(3):
        try:
            with urllib.request.urlopen(rq, timeout=120) as r:
                return r.read(), ms
        except Exception as e:
            time.sleep(2 + 3 * k)
            err = e
    raise RuntimeError('download radar: %s' % err)


def dpc_leggi(dati):
    from rasterio.io import MemoryFile
    with MemoryFile(dati) as mf:
        with mf.open() as ds:
            a = ds.read(1).astype(np.float64)
            nd, tr, crs = ds.nodata, ds.transform, ds.crs
            sc = (ds.scales or (1.0,))[0] or 1.0
            of = (ds.offsets or (0.0,))[0] or 0.0
    if nd is not None:
        a[a == nd] = np.nan
    a = a * sc + of
    a[(a < 0) | (a > 3000)] = np.nan
    ok = np.isfinite(a)
    print('  radar: matrice %s, crs %s, passo %.4f, valori validi %d, max %.1f mm, 99%% %.1f mm' % (
        a.shape, crs, abs(tr.a), int(ok.sum()), float(np.nanmax(a)) if ok.any() else -1, float(np.nanpercentile(a, 99)) if ok.any() else -1))
    if not ok.any() or np.nanmax(a) < 0.05:
        raise RuntimeError('radar senza valori utili')
    return dict(a=a, tr=tr, crs=crs)


def dpc_campo(r, ox, oy, z, w, h):
    """Porta il raster radar sulla griglia della cartina (pixel Mercatore). NaN dove il radar non vede."""
    from scipy.ndimage import map_coordinates
    n = 256.0 * (2 ** z)
    lon = (ox + np.arange(w) + 0.5) / n * 360.0 - 180.0
    lat = np.degrees(np.arctan(np.sinh(math.pi * (1 - 2 * (oy + np.arange(h) + 0.5) / n))))
    LON, LAT = np.meshgrid(lon, lat)
    X, Y = LON.ravel(), LAT.ravel()
    epsg = r['crs'].to_epsg() if r['crs'] else None
    if epsg != 4326:
        from rasterio.warp import transform as rtr
        X, Y = rtr('EPSG:4326', r['crs'], X.tolist(), Y.tolist())
        X, Y = np.asarray(X), np.asarray(Y)
    inv = ~r['tr']
    col = inv.a * X + inv.b * Y + inv.c - 0.5
    rig = inv.d * X + inv.e * Y + inv.f - 0.5
    a = r['a']
    val = np.isfinite(a)
    v0 = np.where(val, a, 0.0)
    num = map_coordinates(v0, [rig, col], order=1, mode='constant', cval=0.0)
    den = map_coordinates(val.astype(np.float64), [rig, col], order=1, mode='constant', cval=0.0)
    out = np.where(den > 0.5, num / np.maximum(den, 1e-6), np.nan)
    return out.reshape(h, w)


def leggi_url(url, binario=False, ammetti404=False):
    if TEST:
        nome = os.path.join(TEST, url.replace('https://', '').replace('/', '_'))
        if not os.path.exists(nome):
            if ammetti404:
                return None
            raise FileNotFoundError(nome)
        return open(nome, 'rb').read() if binario else open(nome, encoding='utf-8').read()
    ultimo = None
    for k in range(4):
        try:
            rq = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(rq, timeout=60) as r:
                d = r.read()
            return d if binario else d.decode('utf-8')
        except urllib.error.HTTPError as e:
            if e.code == 404 and ammetti404:
                return None
            ultimo = e
        except Exception as e:
            ultimo = e
        time.sleep(2 + 3 * k)
    raise RuntimeError('non riesco a leggere %s: %s' % (url, ultimo))


def ora_roma(t):
    # ora legale italiana: UTC+1 (inverno) o UTC+2 (estate), regola dell'UE
    def ultima_dom(anno, mese):
        d = datetime(anno, mese, 31, 1, tzinfo=timezone.utc)
        return d - timedelta(days=(d.weekday() + 1) % 7)
    est = ultima_dom(t.year, 3) <= t < ultima_dom(t.year, 10)
    return t + timedelta(hours=2 if est else 1)


def parse_o(o):
    if not o:
        return None
    try:
        o = o.replace('Z', '+00:00')
        d = datetime.fromisoformat(o)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


# ---------- stazioni ----------
def raccogli(adesso):
    out = []
    for url in (URL_LIVE, URL_MNW, URL_MST, URL_ILM, URL_VDA):
        try:
            j = json.loads(leggi_url(url))
        except Exception as e:
            print('ATTENZIONE: salto', url, e)
            continue
        for s in j.get('stazioni', []):
            t, la, lo = s.get('t'), s.get('la'), s.get('lo')
            if la is None or lo is None:
                continue
            if t is not None and not (-45 <= t <= 50):
                t = None
            def numero(x):
                return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None
            if s.get('f') in ('mnw', 'mst', 'ilm', 'vda'):
                # nei dati di MeteoNetwork/Mistral/Valle d'Aosta il campo "r" e' il nome della rete, non la pioggia
                pr, r1, r24 = numero(s.get('pr')), None, None
            else:
                pr, r1, r24 = numero(s.get('pr')), numero(s.get('r')), numero(s.get('r24'))
            if t is None and pr is None and r1 is None:
                continue
            d = parse_o(s.get('o'))
            if not d or (adesso - d).total_seconds() > ETA_MAX_MIN * 60 or (adesso - d).total_seconds() < -600:
                continue
            out.append(dict(la=float(la), lo=float(lo), q=s.get('q'), t=None if t is None else float(t), n=s.get('n') or s.get('id') or '', f=s.get('f') or '', pr=pr, r1=r1, r24=r24))
    # doppioni: la stessa stazione puo' arrivare da due fonti; si tiene la prima (ARPA/METAR prima delle altre)
    visti, uniche = set(), []
    for s in out:
        k = (round(s['la'] / 0.004), round(s['lo'] / 0.005))
        if k in visti:
            continue
        visti.add(k)
        uniche.append(s)
    return uniche


def anomali(punti, soglia=7.0, raggio_km=25.0, minimi=4):
    """punti: lista (la, lo, q, valore). Restituisce un array di booleani: True = valore sospetto.
    Un valore e' sospetto se, ridotto al livello del mare, si discosta molto dalle stazioni vicine
    (soglia base 7 gradi, piu' larga se la quota e' molto diversa e se i vicini sono discordi tra loro)."""
    n = len(punti)
    cattivo = np.zeros(n, dtype=bool)
    if n < minimi + 1:
        return cattivo
    la = np.array([p[0] for p in punti], dtype=np.float64)
    lo = np.array([p[1] for p in punti], dtype=np.float64)
    q = np.array([p[2] if isinstance(p[2], (int, float)) else 0.0 for p in punti], dtype=np.float64)
    v = np.array([p[3] for p in punti], dtype=np.float64)
    r = v + GRADIENTE * q
    xy = np.c_[lo * 111.3 * math.cos(math.radians(float(np.mean(la)))), la * 111.2]
    albero = cKDTree(xy)
    vicini = albero.query_ball_point(xy, raggio_km)
    for _ in range(2):
        nuovo = False
        for i in range(n):
            if cattivo[i]:
                continue
            nb = [j for j in vicini[i] if j != i and not cattivo[j]]
            if len(nb) < minimi:
                continue
            med = float(np.median(r[nb]))
            mad = float(np.median(np.abs(r[nb] - med)))
            lim = max(soglia, 4.0 * 1.4826 * mad) + 0.003 * abs(q[i] - float(np.median(q[nb])))
            if abs(r[i] - med) > lim:
                cattivo[i] = True
                nuovo = True
        if not nuovo:
            break
    return cattivo


def pulisci_stazioni(staz):
    """Toglie le temperature sospette dalle misure correnti (cosi' non entrano nelle minime e massime del giorno)."""
    idx = [i for i, s in enumerate(staz) if s['t'] is not None]
    brutti = anomali([(staz[i]['la'], staz[i]['lo'], staz[i]['q'], staz[i]['t']) for i in idx])
    for k, i in enumerate(idx):
        if brutti[k]:
            print('  dato scartato (temperatura attuale): %s %.2f,%.2f valore %.1f' % (staz[i]['n'], staz[i]['la'], staz[i]['lo'], staz[i]['t']))
            staz[i]['t'] = None
    return staz


def pulisci_serie(punti, nomi, etichetta):
    """Per le serie costruite dallo stato del giorno (minime e massime): scarta i valori sospetti."""
    brutti = anomali(punti)
    out = []
    for p, n, b in zip(punti, nomi, brutti):
        if b:
            print('  dato scartato (%s): %s %.2f,%.2f valore %.1f' % (etichetta, n, p[0], p[1], p[3]))
        else:
            out.append(p)
    return out


def chiave(s):
    return '%.3f,%.3f' % (s['la'], s['lo'])


def aggiorna_stato(stato, staz, giorno, adesso=None):
    if not stato or stato.get('giorno') != giorno:
        stato = {'giorno': giorno, 'st': {}, 'da': (adesso or datetime.now(timezone.utc)).strftime('%Y-%m-%dT%H:%MZ')}
    for s in [x for x in staz if x['t'] is not None]:
        k = chiave(s)
        v = stato['st'].get(k)
        if v is None:
            stato['st'][k] = [s['t'], s['t'], s['la'], s['lo'], s['q'], s['n']]
        else:
            v[0] = min(v[0], s['t'])
            v[1] = max(v[1], s['t'])
            v[4] = s['q'] if s['q'] is not None else v[4]
    return stato


def aggiorna_pioggia(stato, staz, adesso):
    """Tiene, per ogni stazione con pluviometro, la pioggia caduta ora per ora (ultime 49 ore).
    MeteoNetwork / Mistral / Valle d'Aosta danno solo l'intensita' del momento (mm/h): la moltiplico per il tempo passato dall'ultimo giro.
    ARPA dà la pioggia dell'ultima ora: l'ultimo valore di ogni ora vale per quell'ora."""
    pi = stato.setdefault('pi', {})
    ult = parse_o(stato.get('ult'))
    dt = 0.25
    if ult:
        dt = min(max((adesso - ult).total_seconds() / 3600.0, 0.05), 0.5)
    ora = int(adesso.timestamp() // 3600)
    if 'da_pi' not in stato:
        stato['da_pi'] = adesso.strftime('%Y-%m-%dT%H:%MZ')
    for s in staz:
        if s['f'] in ('metar', 'mia'):
            continue
        inc = None
        arpa = s['r1'] is not None
        if arpa:
            inc = float(s['r1'])
        elif s['pr'] is not None:
            inc = float(s['pr']) * dt
        if inc is None or inc < 0 or inc > 400:
            continue
        k = chiave(s)
        e = pi.get(k)
        if e is None:
            e = pi[k] = {'p': [s['la'], s['lo'], s['q']], 'h': {}}
        h = e['h']
        if arpa:
            h[str(ora)] = round(inc, 2)
        else:
            h[str(ora)] = round(h.get(str(ora), 0.0) + inc, 2)
        if s['r24'] is not None:
            e['r24'] = [round(float(s['r24']), 1), adesso.strftime('%Y-%m-%dT%H:%MZ')]
    # pulizia: oltre 49 ore o stazioni spente da due giorni
    for k in list(pi.keys()):
        h = pi[k]['h']
        for hh in list(h.keys()):
            if int(hh) < ora - 49:
                del h[hh]
        if not h:
            del pi[k]
    stato['ult'] = adesso.strftime('%Y-%m-%dT%H:%MZ')
    return stato


def serie_pioggia(stato, adesso, ore):
    ora = int(adesso.timestamp() // 3600)
    out = []
    for k, e in stato.get('pi', {}).items():
        h = e['h']
        if str(ora) not in h and str(ora - 1) not in h:
            continue  # stazione ferma: non conta
        a = sum(v for hh, v in h.items() if ora - ore < int(hh) <= ora)
        r24 = e.get('r24')
        if r24 and (adesso - parse_o(r24[1])).total_seconds() < 3 * 3600:
            # ARPA: la somma delle 24 ore e' gia' esatta
            if ore == 24:
                a = r24[0]
            elif ore == 48:
                a = r24[0] + sum(v for hh, v in h.items() if ora - 48 < int(hh) <= ora - 24)
        la, lo, q = e['p']
        out.append((la, lo, q, round(a, 1)))
    return out


# ---------- terreno ----------
def px(lon, lat, z):
    n = 256 * (2 ** z)
    x = (lon + 180.0) / 360.0 * n
    y = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def carica_dem(bbox, z):
    lo0, la0, lo1, la1 = bbox
    x0, y1 = px(lo0, la0, z)
    x1, y0 = px(lo1, la1, z)
    tx0, tx1, ty0, ty1 = int(x0 // 256), int(x1 // 256), int(y0 // 256), int(y1 // 256)
    w, h = (tx1 - tx0 + 1) * 256, (ty1 - ty0 + 1) * 256
    mos = np.zeros((h, w), dtype=np.float32)

    def un(tt):
        tx, ty = tt
        d = leggi_url(URL_DEM.format(z=z, x=tx, y=ty), binario=True)
        a = np.asarray(Image.open(io.BytesIO(d)).convert('RGB')).astype(np.float32)
        return tx, ty, a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256.0 - 32768.0
    lavori = [(x, y) for y in range(ty0, ty1 + 1) for x in range(tx0, tx1 + 1)]
    with ThreadPoolExecutor(6) as ex:
        for tx, ty, e in ex.map(un, lavori):
            mos[(ty - ty0) * 256:(ty - ty0 + 1) * 256, (tx - tx0) * 256:(tx - tx0 + 1) * 256] = e
    ox, oy = tx0 * 256, ty0 * 256
    a, b, c, d = int(x0 - ox), int(y0 - oy), int(x1 - ox), int(y1 - oy)
    return mos[b:d, a:c], (x0, y0)


def ombreggiatura(dem, z, lat_c):
    m_px = 156543.03 * math.cos(math.radians(lat_c)) / (2 ** z)
    gy, gx = np.gradient(dem, m_px)
    esager = 2.2 if z >= 9 else (1.8 if z == 8 else 1.4)
    gx, gy = gx * esager, gy * esager
    # luce da nord-ovest
    az, alt = math.radians(315), math.radians(42)
    pend = np.arctan(np.hypot(gx, gy))
    asp = np.arctan2(gy, -gx)
    sh = np.sin(alt) * np.cos(pend) + np.cos(alt) * np.sin(pend) * np.cos(az - asp)
    return np.clip(sh, 0, 1)


# ---------- confini ----------
def carica_confini():
    reg = json.loads(leggi_url(URL_REG))
    prov = json.loads(leggi_url(URL_PROV))

    def codice(p):
        for k in ('reg_istat_code_num', 'reg_istat_code'):
            if p.get(k) is not None:
                try:
                    return int(p[k])
                except Exception:
                    pass
        return -1

    def anelli(g):
        if g['type'] == 'Polygon':
            return [g['coordinates']]
        return g['coordinates']
    R = [(codice(f['properties']), anelli(f['geometry'])) for f in reg['features']]
    P = [(codice(f['properties']), anelli(f['geometry'])) for f in prov['features']]
    if not R or all(c < 0 for c, _ in R):
        raise RuntimeError('confini: codici regione non trovati')
    return R, P


def maschera(poligoni, ox, oy, z, w, h):
    im = Image.new('L', (w, h), 0)
    dr = ImageDraw.Draw(im)
    for poly in poligoni:
        for i, anello in enumerate(poly):
            pts = [(px(lo, la, z)[0] - ox, px(lo, la, z)[1] - oy) for lo, la in anello]
            dr.polygon(pts, fill=255 if i == 0 else 0)
    return np.asarray(im) > 127


# ---------- campo di temperatura ----------
def campo(punti, dem, ox, oy, z, valori_key, pioggia=False):
    """punti: lista (la, lo, q, valore). Restituisce la griglia stimata (gradi)."""
    h, w = dem.shape
    lat_px = np.array([px(p[1], p[0], z) for p in punti])
    xs, ys = lat_px[:, 0] - ox, lat_px[:, 1] - oy
    q = np.array([p[2] if p[2] is not None else np.nan for p in punti], dtype=np.float64)
    v = np.array([p[3] for p in punti], dtype=np.float64)
    # temperatura "ridotta al livello del mare" per stazioni con quota nota
    qs = np.where(np.isnan(q), 0.0, q)
    t0 = v if pioggia else v + GRADIENTE * qs
    # griglia di calcolo piu' rada (1 punto ogni 3 px) per velocita', poi ingrandita
    passo = 3
    gx = np.arange(0, w, passo, dtype=np.float64)
    gy = np.arange(0, h, passo, dtype=np.float64)
    GX, GY = np.meshgrid(gx, gy)
    alb = cKDTree(np.c_[xs, ys])
    k = min(10, len(punti))
    dist, idx = alb.query(np.c_[GX.ravel(), GY.ravel()], k=k)
    dist = np.maximum(dist, 10.0 if pioggia else 1.0)
    if k == 1:
        dist, idx = dist[:, None], idx[:, None]
    wgt = 1.0 / dist ** (2.0 if pioggia else 2.2)
    t0g = (wgt * t0[idx]).sum(1) / wgt.sum(1)
    t0g = t0g.reshape(GX.shape)
    # ingrandisco alla risoluzione piena
    from scipy.ndimage import zoom as zm
    t0f = zm(t0g, passo, order=1)[:h, :w]
    if t0f.shape != (h, w):
        t0f = np.pad(t0f, ((0, h - t0f.shape[0]), (0, w - t0f.shape[1])), mode='edge')
    t0f = gaussian_filter(t0f, 4.0 if pioggia else 2.0)
    demc = np.clip(dem, 0, None)
    if pioggia:
        return np.clip(t0f, 0, None)
    return t0f - GRADIENTE * demc


def colora(temp, scala=None):
    scala = scala or SCALA
    xs = np.array([a for a, _ in scala], dtype=np.float64)
    cols = np.array([[int(c[i:i + 2], 16) for i in (1, 3, 5)] for _, c in scala], dtype=np.float64)
    t = np.clip(temp, xs[0], xs[-1])
    out = np.stack([np.interp(t, xs, cols[:, i]) for i in range(3)], -1)
    return out


# ---------- disegno ----------
def plt_contorni(campo, livelli):
    """Segmenti delle isolinee (x,y in pixel) senza disegnarle."""
    import matplotlib.pyplot as _p
    f, a = _p.subplots()
    cs = a.contour(campo, levels=sorted(set(livelli)))
    out = []
    for lev, segs in zip(cs.levels, cs.allsegs):
        out.append((float(lev), [np.asarray(x) for x in segs]))
    _p.close(f)
    return out


def disegna(zona, tipo, num, temp, dem, ombre, m_zona, m_it, m_vic, ox, oy, z, cfg, titolo, adesso_roma, n_staz, confini, citta_val, uscita, radar=None):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import matplotlib.patheffects as pe
    from matplotlib.colors import LinearSegmentedColormap, Normalize

    h, w = dem.shape
    # sfondo: rilievo grigio; mare azzurro; zona colorata con rilievo
    grigio = 150 + 95 * ombre
    img = np.stack([grigio, grigio, grigio], -1)
    mare = (~m_it) & (~m_vic) & (dem <= 0.5)
    img[mare] = np.array([196, 218, 232])
    # i paesi vicini restano grigi; la zona e' colorata
    pioggia = tipo.startswith('pioggia')
    col = colora(np.nan_to_num(temp), SCALA_PIOGGIA if pioggia else None)
    luce = (0.62 + 0.52 * ombre)[..., None]
    col = np.clip(col * luce, 0, 255)
    if pioggia and radar:
        # gradini di colore come nella scala di riferimento, rilievo appena percettibile
        v = np.nan_to_num(temp, nan=-1.0)
        kk = np.digitize(v, LIV_R) - 1
        tab = np.array([[int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in COL_R], dtype=np.float64)
        colr = tab[np.clip(kk, 0, len(tab) - 1)] * (0.86 + 0.24 * ombre)[..., None]
        colr = np.clip(colr, 0, 255)
        piove = m_zona & (kk >= 0)
        img = np.where(piove[..., None], 0.94 * colr + 0.06 * img, img)
        sec = m_zona & (kk < 0) & (v >= 0)
        img[sec] = 0.35 * img[sec] + 0.65 * 245
    elif pioggia:
        # senza pioggia si vede il rilievo; con la pioggia il colore copre piu' decisamente
        a = np.clip(np.nan_to_num(temp) / 0.6, 0, 1)[..., None] * 0.9
        base = img.copy()
        img = np.where(m_zona[..., None], base * (1 - a) + col * a, img)
        sec = m_zona & (temp < 0.1)
        img[sec] = 0.35 * img[sec] + 0.65 * 245
    else:
        img[m_zona] = col[m_zona]
    # le altre regioni italiane fuori dalla zona: grigio piu' chiaro
    altre = m_it & (~m_zona)
    img[altre] = 0.55 * img[altre] + 0.45 * np.array([225, 228, 230])
    img = np.clip(img, 0, 255).astype(np.uint8)

    W = w
    TOP, BOT = 64, 124
    H = h + TOP + BOT
    fig = plt.figure(figsize=(W / 100, H / 100), dpi=100)
    fig.patch.set_facecolor('white')
    ax = fig.add_axes([0, BOT / H, 1, h / H])
    ax.imshow(img, interpolation='bilinear')
    ax.set_xlim(0, w)
    ax.set_ylim(h, 0)
    ax.axis('off')

    def traccia(anelli_list, lw, colore, alpha=1.0, zo=3):
        for poly in [pp for g in anelli_list for pp in g]:
            for anello in poly:
                p = np.array([px(lo, la, z) for lo, la in anello])
                ax.plot(p[:, 0] - ox, p[:, 1] - oy, color=colore, lw=lw, alpha=alpha, zorder=zo, solid_joinstyle='round')
    R, P = confini
    traccia([a for c, a in P if c in cfg['reg']], 0.5, '#444444', 0.45, 3)
    traccia([a for c, a in R if c in cfg['reg']], 1.8, '#000000', 1.0, 4)
    traccia([a for c, a in R if c not in cfg['reg']], 0.5, '#555555', 0.5, 3)

    bianco = [pe.withStroke(linewidth=2.6, foreground='white')]
    # isoterme (solo cartine di temperatura, solo nella versione con i numeri)
    if num and not pioggia:
        from scipy.ndimage import gaussian_filter as gf
        passo_iso = 2 if zona == 'lombardia' else 3
        liscio = gf(temp.astype(np.float64), 9.0)
        mz = m_zona & np.isfinite(liscio)
        lv_min = math.floor(float(liscio[mz].min()) / passo_iso) * passo_iso
        lv_max = math.ceil(float(liscio[mz].max()) / passo_iso) * passo_iso
        livelli = [x for x in np.arange(lv_min, lv_max + 0.1, passo_iso) if abs(x) > 1e-6]
        campo_iso = np.where(mz, liscio, np.nan)
        sigma = 14.0 if zona == 'lombardia' else 9.0
        liscio = gf(temp.astype(np.float64), sigma)
        campo_iso = np.where(mz, liscio, np.nan)
        lung_min = 140 if zona == 'lombardia' else 90   # pixel: scarta anellini piccoli
        gen = plt_contorni(campo_iso, livelli + ([0.0] if lv_min <= 0 <= lv_max else []))
        for lev, segs in gen:
            zero = abs(lev) < 1e-6
            for sg in segs:
                if len(sg) < 4:
                    continue
                d = np.hypot(np.diff(sg[:, 0]), np.diff(sg[:, 1]))
                L = float(d.sum())
                if L < lung_min:
                    continue
                ax.plot(sg[:, 0], sg[:, 1], color='#0b3d91' if zero else '#1b1b1b',
                        lw=2.2 if zero else 0.9, alpha=1.0 if zero else 0.7,
                        zorder=5.5 if zero else 5, solid_joinstyle='round')
                # una sola etichetta per linea lunga, a meta' percorso
                if L >= lung_min * 1.6:
                    cum = np.concatenate([[0], np.cumsum(d)])
                    k = int(np.searchsorted(cum, L / 2))
                    k = min(max(k, 1), len(sg) - 2)
                    dx, dy = sg[k + 1, 0] - sg[k - 1, 0], sg[k + 1, 1] - sg[k - 1, 1]
                    ang = math.degrees(math.atan2(-dy, dx))
                    if ang > 90: ang -= 180
                    if ang < -90: ang += 180
                    testo = '0 °C' if zero else '%d°' % round(lev)
                    ax.text(sg[k, 0], sg[k, 1], testo, fontsize=9 if zero else 8.2,
                            fontweight='bold' if zero else 'normal',
                            color='#0b3d91' if zero else '#1b1b1b', rotation=ang,
                            ha='center', va='center', zorder=6,
                            path_effects=[pe.withStroke(linewidth=2.6, foreground='white')])
    # capoluoghi: nella versione "senza numeri" solo pallino + nome (come una mappa stradale),
    # in quella "con i numeri" anche il valore in grassetto sotto al nome
    for nome, la, lo, val in citta_val:
        x, y = px(lo, la, z)
        x, y = x - ox, y - oy
        if not (8 < x < w - 8 and 8 < y < h - 8):
            continue
        ax.plot([x], [y], 'o', ms=3.4, mfc='white', mec='black', mew=0.9, zorder=6)
        if num:
            ax.text(x + 5, y - 4, nome, fontsize=8.2 if zona != 'italia' else 7.2, color='#111', zorder=7, path_effects=bianco, ha='left', va='bottom')
            ax.text(x + 5, y + 3, ('%d' % round(val)) if (not pioggia or val >= 10) else ('%.1f' % val), fontsize=11.5 if zona != 'italia' else 9.5, fontweight='bold', color='#111',
                    zorder=7, path_effects=bianco, ha='left', va='top')
        else:
            ax.text(x + 5, y, nome, fontsize=8.6 if zona != 'italia' else 7.6, color='#111', zorder=7, path_effects=bianco, ha='left', va='center')
    # riquadro marchio
    fs = 9.5
    ax.text(w - 12, 14, 'PRENDI QUOTA', fontsize=14, fontweight='bold', color='#0E1C2B', ha='right', va='top', zorder=8,
            bbox=dict(boxstyle='round,pad=0.45', fc='white', ec='#cccccc', lw=0.8))
    ax.text(w - 12, 54, ('prendiquota.com · cumulata radar' if radar else 'prendiquota.com · mappa stimata da dati di stazioni'), fontsize=7.4, color='#444', ha='right', va='top', zorder=9,
            bbox=dict(boxstyle='round,pad=0.25', fc='white', ec='none', alpha=0.85))
    if not radar:
        ax.text(10, h - 10, '%d stazioni usate' % n_staz, fontsize=10, color='#111', ha='left', va='bottom', zorder=8,
                bbox=dict(boxstyle='round,pad=0.35', fc='white', ec='#999999', lw=0.8))

    # intestazione
    fig.text(14 / W, 1 - 34 / H, titolo + ' · ' + cfg['nome'], fontsize=15, fontweight='bold', color='#111', ha='left', va='center')
    fig.text(1 - 14 / W, 1 - 34 / H, ('Fino alle ' + radar['fine'].strftime('%d/%m %H:%M') + ' ora locale' if radar else 'Aggiornamento: ' + adesso_roma.strftime('%d %b %Y, %H:%M').replace('Dec', 'dic').replace('Jan', 'gen').replace('Feb', 'feb').replace('Mar', 'mar').replace('Apr', 'apr').replace('May', 'mag').replace('Jun', 'giu').replace('Jul', 'lug').replace('Aug', 'ago').replace('Sep', 'set').replace('Oct', 'ott').replace('Nov', 'nov') + ' ora locale'),
             fontsize=10.5, color='#111', ha='right', va='center')

    # barra colori
    cax = fig.add_axes([14 / W, 84 / H, 1 - 28 / W, 12 / H])
    if pioggia and radar:
        from matplotlib.colors import ListedColormap
        n = len(COL_R)
        cax.imshow(np.arange(n)[None, :], aspect='auto', cmap=ListedColormap(COL_R), extent=[0, n, 0, 1], interpolation='nearest')
        cax.set_xticks(range(n))
        cax.set_xticklabels([('%g' % a) for a in LIV_R])
    elif pioggia:
        # scala non lineare: ogni gradino ha la stessa larghezza
        n = len(SCALA_PIOGGIA)
        cmapp = LinearSegmentedColormap.from_list('pqp', [(i / (n - 1), c) for i, (_, c) in enumerate(SCALA_PIOGGIA)])
        cax.imshow(np.linspace(0, 1, 512)[None, :], aspect='auto', cmap=cmapp, extent=[0, n - 1, 0, 1])
        cax.set_xticks(range(1, n))
        cax.set_xticklabels([('%g' % a) for a, _ in SCALA_PIOGGIA[1:]])
    else:
        cmap = LinearSegmentedColormap.from_list('pq', [((a - TMIN_SC) / (TMAX_SC - TMIN_SC), c) for a, c in SCALA])
        cax.imshow(np.linspace(0, 1, 512)[None, :], aspect='auto', cmap=cmap, extent=[TMIN_SC, TMAX_SC, 0, 1])
        cax.set_xticks(range(-18, 43, 3))
    cax.set_yticks([])
    cax.tick_params(labelsize=8.5, length=3, pad=1)
    for s in cax.spines.values():
        s.set_linewidth(0.6)
    fig.text(14 / W, 26 / H,
             ('Pioggia cumulata stimata dal radar meteorologico nazionale: dove il radar non vede bene (montagna, bordi) il valore reale può differire.\n' if (pioggia and radar) else 'Stima per interpolazione delle sole stazioni con pluviometro: la pioggia cambia molto da un posto all\'altro, il valore reale può differire.\n' if pioggia else 'Stima per interpolazione delle stazioni con correzione per quota: nelle valli strette e dove mancano stazioni il valore reale può differire.\n') +
             ('Dati radar: Radar-DPC, Dipartimento della Protezione Civile (CC BY-SA 4.0) · Immagine elaborata da Prendi Quota, licenza CC BY-SA 4.0 · Rilievo: AWS Terrain Tiles (SRTM, Copernicus ed altri) · Confini: ISTAT/openpolis CC BY 4.0' if radar else 'Dati: ARPA Lombardia, MeteoNetwork, Mistral (Protezione Civile), Centro Funzionale Valle d\'Aosta, aeroporti (METAR) · Rilievo: AWS Terrain Tiles (SRTM, Copernicus ed altri) · Confini: ISTAT/openpolis CC BY 4.0'),
             fontsize=6.6, color='#555', ha='left', va='center', linespacing=1.5)
    os.makedirs(uscita, exist_ok=True)
    nomef = os.path.join(uscita, '%s_%s_%s.png' % (zona, tipo, 'num' if num else 'pulita'))
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=100, facecolor='white')
    plt.close(fig)
    im = Image.open(io.BytesIO(buf.getvalue())).convert('RGB')
    im.save(nomef, optimize=True)
    return nomef


def main():
    uscita = sys.argv[1] if len(sys.argv) > 1 else 'uscita-riepilogo'
    adesso = datetime.now(timezone.utc)
    if os.environ.get('PQ_ORA'):
        adesso = datetime.fromisoformat(os.environ['PQ_ORA']).replace(tzinfo=timezone.utc)
    roma = ora_roma(adesso)
    giorno = roma.strftime('%Y-%m-%d')

    staz = pulisci_stazioni(raccogli(adesso))
    print('stazioni con dato recente: %d' % len(staz))
    if len([x for x in staz if x['t'] is not None]) < 150:
        print('Troppe poche stazioni (%d): non aggiorno le cartine.' % len(staz))
        sys.exit(1)

    prec = leggi_url(URL_STATO, ammetti404=True)
    stato = json.loads(prec) if prec else None
    # la pioggia tiene la storia su 48 ore, anche oltre la mezzanotte: lo stato del giorno si azzera solo per le temperature
    pioggia_prec = {k: stato[k] for k in ('pi', 'ult', 'da_pi') if stato and k in stato} if stato else {}
    stato = aggiorna_stato(stato, staz, giorno, adesso)
    stato.update(pioggia_prec)
    stato = aggiorna_pioggia(stato, staz, adesso)
    os.makedirs(uscita, exist_ok=True)
    json.dump(stato, open(os.path.join(uscita, 'stato.json'), 'w'), separators=(',', ':'))

    confini = carica_confini()
    R = confini[0]
    # serie di punti per ogni tipo
    serie = {
        'attuale': [(s['la'], s['lo'], s['q'], s['t']) for s in staz if s['t'] is not None],
        'massima': pulisci_serie([(v[2], v[3], v[4], v[1]) for v in stato['st'].values()], [v[5] for v in stato['st'].values()], 'massima'),
        'minima': pulisci_serie([(v[2], v[3], v[4], v[0]) for v in stato['st'].values()], [v[5] for v in stato['st'].values()], 'minima'),
        'pioggia3': serie_pioggia(stato, adesso, 3),
        'pioggia6': serie_pioggia(stato, adesso, 6),
        'pioggia12': serie_pioggia(stato, adesso, 12),
        'pioggia24': serie_pioggia(stato, adesso, 24),
        'pioggia48': serie_pioggia(stato, adesso, 48),
    }
    # pioggia dal radar nazionale (se non risponde, restano le cartine fatte con le stazioni)
    radar_r, meta_radar = {}, {}
    if not TEST:
        for tp, (prod, ore) in PROD_RADAR.items():
            try:
                dati, ms = dpc_scarica(prod)
                r = dpc_leggi(dati)
                r['ms'] = ms
                radar_r[tp] = r
                print('radar %s: fino alle %s UTC' % (prod, datetime.fromtimestamp(ms / 1000, timezone.utc).strftime('%d/%m %H:%M')))
            except Exception as e:
                print('radar %s non disponibile: %s' % (prod, e))
        if 'pioggia24' in radar_r:
            try:
                r1 = radar_r['pioggia24']
                dati2, _ = dpc_scarica('CUM24', r1['ms'] - 24 * 3600 * 1000)
                r2 = dpc_leggi(dati2)
                if r2['a'].shape == r1['a'].shape:
                    radar_r['pioggia48'] = dict(a=r1['a'] + r2['a'], tr=r1['tr'], crs=r1['crs'], ms=r1['ms'])
                else:
                    print('radar 48 ore: griglie diverse, uso le stazioni')
            except Exception as e:
                print('radar 48 ore non disponibile: %s' % e)
        for tp, r in radar_r.items():
            meta_radar[tp] = {'fine': datetime.fromtimestamp(r['ms'] / 1000, timezone.utc).strftime('%Y-%m-%dT%H:%MZ')}
    meta = {'aggiornato': adesso.strftime('%Y-%m-%dT%H:%MZ'), 'giorno': giorno, 'da': stato.get('da'), 'da_pioggia': stato.get('da_pi'), 'stazioni': len(staz), 'zone': {}, 'tipi': TIPI, 'radar': meta_radar}
    gruppo = os.environ.get('PQ_GRUPPO', '')
    zone_attive = {k: c for k, c in ZONE_REG.items() if c['gruppo'] == gruppo} if gruppo else ZONE
    CITTA.update(CITTA_REG)
    for zona, cfg in zone_attive.items():
        t_zona = time.time()
        dem, (ox, oy) = carica_dem(cfg['bbox'], cfg['z'])
        h, w = dem.shape
        z = cfg['z']
        lat_c = (cfg['bbox'][1] + cfg['bbox'][3]) / 2
        ombre = ombreggiatura(dem, z, lat_c)
        poli_zona = [a for c, a in R if c in cfg['reg']]
        poli_it = [a for c, a in R]
        poli_vic = [a for c, a in R if c in cfg['vicini']]
        m_zona = maschera([p for g in poli_zona for p in g], ox, oy, z, w, h)
        m_it = maschera([p for g in poli_it for p in g], ox, oy, z, w, h)
        m_vic = maschera([p for g in poli_vic for p in g], ox, oy, z, w, h) if poli_vic else np.zeros_like(m_zona)
        meta['zone'][zona] = cfg['nome']
        lo0, la0, lo1, la1 = cfg['bbox']
        for tipo, titolo in TIPI.items():
            if tipo in radar_r:
                try:
                    campo_r = dpc_campo(radar_r[tipo], ox, oy, z, w, h)
                    if not np.isfinite(campo_r[m_zona]).any():
                        raise RuntimeError('il radar non copre la zona')
                    info = dict(fine=ora_roma(datetime.fromtimestamp(radar_r[tipo]['ms'] / 1000, timezone.utc)))
                    cv = []
                    for nome, la, lo in CITTA[zona]:
                        x, y = px(lo, la, z)
                        xi, yi = int(x - ox), int(y - oy)
                        if 0 <= xi < w and 0 <= yi < h and np.isfinite(campo_r[yi, xi]) and (not gruppo or m_zona[yi, xi]):
                            cv.append((nome, la, lo, float(campo_r[yi, xi])))
                    for num in (True, False):
                        disegna(zona, tipo, num, campo_r, dem, ombre, m_zona, m_it, m_vic, ox, oy, z, cfg, titolo, roma, 0, confini, cv, uscita, radar=info)
                    continue
                except Exception as e:
                    print('  %s/%s: radar non utilizzabile (%s), uso le stazioni' % (zona, tipo, e))
            punti = [p for p in serie[tipo] if la0 - 0.7 <= p[0] <= la1 + 0.7 and lo0 - 0.9 <= p[1] <= lo1 + 0.9]
            if len(punti) < (20 if not tipo.startswith('pioggia') else 12):
                print('  %s/%s: pochi punti (%d), salto' % (zona, tipo, len(punti)))
                continue
            temp = campo(punti, dem, ox, oy, z, tipo, tipo.startswith('pioggia'))
            # valori sulle citta'
            cv = []
            for nome, la, lo in CITTA[zona]:
                x, y = px(lo, la, z)
                xi, yi = int(x - ox), int(y - oy)
                if 0 <= xi < w and 0 <= yi < h and (not gruppo or m_zona[yi, xi]):
                    cv.append((nome, la, lo, float(temp[yi, xi])))
            for num in (True, False):
                f = disegna(zona, tipo, num, temp, dem, ombre, m_zona, m_it, m_vic, ox, oy, z, cfg, titolo, roma, len(punti), confini, cv, uscita)
        print('%s fatta in %.0f s' % (zona, time.time() - t_zona))
    json.dump(meta, open(os.path.join(uscita, 'meta.json'), 'w'), ensure_ascii=False)
    print('fatto')


if __name__ == '__main__':
    main()
