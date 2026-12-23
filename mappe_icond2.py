#!/usr/bin/env python3
"""Prendi Quota - cartine del modello ICON-D2 (DWD, dati aperti) per il Nord Italia.

Scarica da https://opendata.dwd.de l'ultimo run completo di ICON-D2 (circa 2 km, fino a +48 ore) e disegna:
  - temperatura a 850 hPa con isoterme, ogni 3 ore (da +0 a +48)
  - pioggia accumulata dall'inizio del run, ogni 6 ore (da +6 a +48)

Uso: python mappe_icond2.py CARTELLA_USCITA [--forza]
Scrive CARTELLA_USCITA/icond2/meta.json e le immagini PNG. Se l'ultimo run e' gia' pubblicato non fa niente (salvo --forza).
"""
import io, json, math, os, re, sys, tempfile, time, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

import numpy as np

DWD = 'https://opendata.dwd.de/weather/nwp/icon-d2/grib/'
RAW_META = 'https://raw.githubusercontent.com/969jjdhkdn-ship-it/prendiquota-dati/dati-icond2/icond2/meta.json'
URL_REG = 'https://raw.githubusercontent.com/openpolis/geojson-italy/master/geojson/limits_IT_regions.geojson'
URL_PROV = 'https://raw.githubusercontent.com/openpolis/geojson-italy/master/geojson/limits_IT_provinces.geojson'
UA = 'PrendiQuota/1.0 (+https://prendiquota.com; dati aperti DWD, sito non commerciale)'
LON0, LON1, LAT0, LAT1 = 6.3, 13.9, 43.2, 47.3      # zona disegnata
RITAGLIO = (5.6, 14.6, 43.0, 47.6)                  # zona tenuta in memoria (lon0, lon1, lat0, lat1)
STEP_T850 = list(range(0, 49, 3))
STEP_PIOGGIA = list(range(3, 49, 3))
STEP_RAFF = list(range(3, 49, 3))
PASSO_FINALE = 48   # l'ultimo passo si disegna sempre anche nelle regioni
STEP_REG = 6   # nelle cartine delle regioni un passo ogni 6 ore
ORE_RUN = ['21', '18', '15', '12', '09', '06', '03', '00']
REGIONI = {  # chiave: (nome, (lon0, lon1, lat0, lat1))
    'nord': ('Nord Italia', (6.3, 13.9, 43.2, 47.3)),
    'lombardia': ('Lombardia', (8.35, 11.5, 44.6, 46.75)),
    'piemonte': ('Piemonte e Valle d\'Aosta', (6.5, 9.4, 43.9, 46.55)),
    'veneto': ('Veneto', (10.5, 13.2, 44.6, 46.8)),
    'emilia': ('Emilia-Romagna', (9.1, 12.9, 43.7, 45.15)),
    'trentino': ('Trentino-Alto Adige', (10.3, 12.5, 45.6, 47.15)),
    'friuli': ('Friuli Venezia Giulia', (12.2, 13.95, 45.5, 46.7)),
    'liguria': ('Liguria', (7.4, 10.3, 43.7, 44.8)),
}
TIPI_INFO = {  # chiave: (titolo, passi ogni quante ore nella cartina del Nord, accumulata?)
    't850': 'Temperatura a 850 hPa [°C]',
    't2m': 'Temperatura a 2 metri [°C]',
    'zero': 'Quota dello zero termico [m]',
    'limneve': 'Limite delle nevicate [m]',
    'pioggia': 'Precipitazioni accumulate dall\'inizio del run [mm]',
    'p6': 'Precipitazioni nelle 6 ore precedenti [mm]',
    'p24': 'Precipitazioni nelle 24 ore precedenti [mm]',
    'neve': 'Neve accumulata, acqua equivalente [mm]',
    'tmax24': 'Temperatura massima delle prime 24 ore [°C]',
    'tmin24': 'Temperatura minima delle prime 24 ore [°C]',
    'tmax48': 'Temperatura massima tra +24 h e +48 h [°C]',
    'tmin48': 'Temperatura minima tra +24 h e +48 h [°C]',
    'raffica': 'Raffica massima di vento [km/h]',
    'vento': 'Vento medio a 10 m [km/h]',
    'v850': 'Vento a 850 hPa [km/h]',
}
MODELLO = 'ICON-D2'
FONTE = 'Dati: DWD, modello ICON-D2 (dati aperti, circa 2 km)'
LIV_V = [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 120, 140, 160]
STOPS_V = [(0, '#ffffff'), (10, '#b8e8ff'), (20, '#6cc8ff'), (30, '#2ea0ff'), (40, '#22cc88'), (50, '#8ae02a'), (60, '#f0e600'),
           (70, '#ffb000'), (80, '#ff7000'), (90, '#f02a1a'), (100, '#c00060'), (120, '#8a1aa8'), (140, '#4a1a90'), (160, '#201050')]
# scala dello zero termico / quota neve: 47 classi, gradini non uniformi (50 m in basso, fino a 500 m in alto), colori della scala di riferimento
LIV_Z = [0, 50, 100, 150, 200, 250, 300, 350, 400, 450, 500, 550, 600, 650, 700, 750, 833, 917, 1000, 1100, 1200, 1300, 1400, 1500, 1600, 1700, 1800, 1900, 2000, 2100, 2200, 2300, 2400, 2500, 2600, 2700, 2800, 2950, 3100, 3250, 3500, 3750, 4000, 4500, 5000, 5500, 6000, 6500]
COL_Z = ['#a629b3', '#9724a7', '#88209d', '#6d1488', '#5a0e7a', '#44087a', '#2c0379', '#160178', '#000078', '#081c7a', '#11317a', '#1c457b', '#2860aa', '#3070c8', '#448ef7', '#4d97f6', '#65aaf8', '#72b3f9', '#8fc2f9', '#9ecaf9', '#add2fc', '#bcdbfa', '#cde3fb', '#baf490', '#c0f07a', '#c8ef6e', '#cfed67', '#dfeb59', '#e7ea51', '#f2e64c', '#efda4b', '#eabf41', '#e8b33f', '#e7a63c', '#e58d34', '#e58030', '#e3682f', '#e1532b', '#c93b25', '#b42f1e', '#a92920', '#962222', '#881b16', '#76150c', '#5b0e08', '#440905', '#290302']
TICK_Z_ALTO = [150, 450, 750, 1300, 1900, 2500, 3250, 5500]
TICK_Z_BASSO = [300, 600, 1000, 1600, 2200, 2800, 4000, 6000]
LIV_P6 = [0, 0.2, 0.5, 1, 2, 5, 10, 20, 30, 40, 50, 75, 100, 150, 200]
LIV_N = [0, 0.5, 1, 2, 5, 10, 20, 30, 40, 50, 75, 100, 150, 200, 300]
COL_N = ['#ffffff', '#c6dcff', '#8ebcff', '#4f8fff', '#2c5ee8', '#4a35d0', '#7a2cc8', '#a824b4', '#d02a98', '#ec5a80', '#f98e6a', '#ffc070', '#ffe8a0', '#fff8d8']
CAPOLUOGHI = [('Torino', 45.07, 7.69), ('Vercelli', 45.32, 8.42), ('Novara', 45.45, 8.62), ('Biella', 45.57, 8.05), ('Verbania', 45.92, 8.55),
              ('Cuneo', 44.38, 7.54), ('Asti', 44.90, 8.21), ('Alessandria', 44.91, 8.61), ('Aosta', 45.74, 7.32), ('Milano', 45.46, 9.19),
              ('Varese', 45.82, 8.83), ('Como', 45.81, 9.09), ('Lecco', 45.86, 9.40), ('Sondrio', 46.17, 9.87), ('Bergamo', 45.70, 9.68),
              ('Brescia', 45.54, 10.21), ('Monza', 45.58, 9.27), ('Lodi', 45.31, 9.50), ('Pavia', 45.19, 9.16), ('Cremona', 45.13, 10.02),
              ('Mantova', 45.16, 10.79), ('Bolzano', 46.50, 11.36), ('Trento', 46.07, 11.12), ('Verona', 45.44, 10.99), ('Vicenza', 45.55, 11.55),
              ('Padova', 45.41, 11.88), ('Treviso', 45.67, 12.24), ('Venezia', 45.44, 12.32), ('Belluno', 46.14, 12.22), ('Rovigo', 45.07, 11.79),
              ('Udine', 46.06, 13.24), ('Pordenone', 45.96, 12.66), ('Gorizia', 45.94, 13.62), ('Trieste', 45.65, 13.78), ('Genova', 44.41, 8.93),
              ('Savona', 44.31, 8.48), ('Imperia', 43.89, 8.03), ('La Spezia', 44.10, 9.82), ('Piacenza', 45.05, 9.69), ('Parma', 44.80, 10.33),
              ('Reggio Emilia', 44.70, 10.63), ('Modena', 44.65, 10.93), ('Bologna', 44.49, 11.34), ('Ferrara', 44.84, 11.62),
              ('Ravenna', 44.42, 12.20), ('Forlì', 44.22, 12.04), ('Rimini', 44.06, 12.57)]
GG = ['lunedì', 'martedì', 'mercoledì', 'giovedì', 'venerdì', 'sabato', 'domenica']
MESI = ['gennaio', 'febbraio', 'marzo', 'aprile', 'maggio', 'giugno', 'luglio', 'agosto', 'settembre', 'ottobre', 'novembre', 'dicembre']
MESI_B = ['gen', 'feb', 'mar', 'apr', 'mag', 'giu', 'lug', 'ago', 'set', 'ott', 'nov', 'dic']

# scala 850 hPa e 2 m: un colore per ogni classe di mezzo grado, da -26 a +44 (colori interpolati tra i punti sotto)
# scala 850 hPa e 2 m: un colore per ogni grado, da -36 a +48 (colori presi da una scala di riferimento indicata dal gestore)
COL_T = [
    '#ff6eff', '#ff46f8', '#f627eb', '#e522de', '#d41dd1', '#c318c4', '#b414b9', '#a510ae',
    '#960ca3', '#870898', '#78048d', '#64007f', '#57007f', '#4b007f', '#3e007f', '#32007f',
    '#00287f', '#00327f', '#003c7f', '#00467f', '#00528f', '#0062af', '#0072cf', '#0082ef',
    '#1392ff', '#259aff', '#49acff', '#5bb4ff', '#6dbcff', '#7fc4ff', '#91ccff', '#9ad0ff',
    '#a3d4ff', '#b5dcff', '#c7e4ff', '#d9ecff', '#b1f1d6', '#95dfbc', '#87d3ab', '#62af88',
    '#4a9775', '#07a127', '#08b30f', '#21bb0e', '#39c20c', '#52ca0b', '#84d908', '#9ce106',
    '#b5e805', '#cef003', '#e6f702', '#f3fb01', '#ebe816', '#f4d90b', '#f4cb0b', '#f4bd0b',
    '#f4a30b', '#f48b0b', '#f47f0b', '#f47a0b', '#f46d0b', '#f4520b', '#e83709', '#dc2708',
    '#c41a0a', '#ba130f', '#af0f14', '#8c0000', '#780000', '#640000', '#8c3232', '#b46464',
    '#c87878', '#ee9e9e', '#f1a2a2', '#ffb5b5', '#ffc8c8', '#ffdcdc', '#fff0f0', '#e2e2e2',
    '#c5c5c5', '#a8a8a8', '#8a8a8a', '#6d6d6d',
]
LIV_T = list(range(-36, 49))
# scala pioggia (mm): classi come nelle cartine dei siti specializzati
LIV_P = [0, 0.1, 1, 2, 3, 5, 7, 10, 15, 20, 25, 30, 40, 50, 60, 70, 80, 90, 100, 125, 150, 175, 200, 250, 300, 400, 500]
COL_P = ['#ffffff', '#ececec', '#dcdcf2', '#b4d2fa', '#82b4f8', '#4e8cf2', '#2e6ee0', '#17408f', '#3b8a2a', '#5ecb3c', '#92e84a',
         '#f6ee5e', '#e2d840', '#e06e20', '#ee8836', '#f0a878', '#e8587a', '#e03050', '#b21f1f', '#7e1414', '#5e1070', '#b020e0',
         '#cc68f0', '#e0a8f8', '#f4e4fc', '#d0d0d0', '#989898']
CITTA = [('Torino', 45.070, 7.687), ('Aosta', 45.737, 7.320), ('Milano', 45.464, 9.190), ('Trento', 46.067, 11.121),
         ('Bolzano', 46.499, 11.356), ('Venezia', 45.441, 12.316), ('Genova', 44.407, 8.934), ('Bologna', 44.494, 11.343),
         ('Verona', 45.438, 10.992), ('Bergamo', 45.698, 9.677), ('Parma', 44.801, 10.328), ('Cuneo', 44.384, 7.543),
         ('Udine', 46.063, 13.235), ('Sondrio', 46.170, 9.872),
         ('Como', 45.808, 9.085), ('Brescia', 45.541, 10.212), ('Padova', 45.407, 11.877), ('Trieste', 45.650, 13.777),
         ('Modena', 44.647, 10.926), ('Novara', 45.446, 8.622), ('Piacenza', 45.052, 9.693), ('La Spezia', 44.103, 9.824)]


NOMI = [('Svizzera', 46.75, 8.1), ('Francia', 44.7, 6.7), ('Austria', 47.1, 12.9), ('Slovenia', 46.1, 14.0),
        ('Mar Ligure', 43.75, 9.0), ('Adriatico', 44.0, 13.4), ('Lago Maggiore', 45.95, 8.65), ('L. di Como', 46.1, 9.27),
        ('L. di Garda', 45.65, 10.67), ('L. d\'Iseo', 45.72, 10.05), ('Appennino', 44.2, 10.4), ('Alpi', 46.4, 7.3)]


def http(url, binario=True, tentativi=4):
    ultimo = None
    for n in range(tentativi):
        try:
            rq = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(rq, timeout=90) as r:
                d = r.read()
            return d if binario else d.decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                raise
            ultimo = e
        except Exception as e:  # noqa
            ultimo = e
        time.sleep(2 * (n + 1))
    raise ultimo


def elenco(url):
    """Nomi dei file di una cartella di opendata.dwd.de."""
    h = http(url, binario=False)
    return [n for n in re.findall(r'href="([^"?/][^"]*)"', h)]


def ora_roma(t):
    def ultima_dom(anno, mese):
        d = datetime(anno, mese, 31, 1, tzinfo=timezone.utc)
        return d - timedelta(days=(d.weekday() + 1) % 7)
    est = ultima_dom(t.year, 3) <= t < ultima_dom(t.year, 10)
    return t + timedelta(hours=2 if est else 1)


# ---------------------------------------------------------------- scelta del run
# Struttura attuale del DWD (v1): .../icon-d2/p/<VARIABILE>/.../r/<run>/s/PTgggHmmM.grib2 (file non compressi, griglia nativa ICON)
BASE = 'https://opendata.dwd.de/weather/nwp/v1/m/icon-d2/p/'
DIR_T850 = BASE + 'T/lvt1/100/lv1/85000/r/'
DIR_U850 = BASE + 'U/lvt1/100/lv1/85000/r/'
DIR_V850 = BASE + 'V/lvt1/100/lv1/85000/r/'
DIR_PREC = BASE + 'TOT_PREC/r/'
DIR_CLAT = BASE + 'CLAT/r/'
DIR_CLON = BASE + 'CLON/r/'


def nome_passo(h):
    return 'PT%03dH00M.grib2' % h


def run_elenco(base):
    """Cartelle-run di una variabile: {'AAAAMMGGHH': url cartella run}."""
    from urllib.parse import unquote
    out = {}
    for n in elenco(base):
        n = unquote(n).strip('/')
        m = re.match(r'(\d{4})-(\d\d)-(\d\d)T(\d\d):00', n)
        if m:
            out[''.join(m.groups())] = base + n.replace(':', '%3A') + '/s/'
    return out


VARIABILI = {  # tipo/sorgente: (cartella DWD, passi richiesti, obbligatoria)
    't850': (DIR_T850, STEP_T850, True),
    'pioggia': (DIR_PREC, STEP_PIOGGIA, True),
    't2m': (BASE + 'T_2M/r/', STEP_T850, False),
    'zero': (BASE + 'HZEROCL/r/', STEP_T850, False),
    'limneve': (BASE + 'SNOWLMT/r/', STEP_T850, False),
    'neve_g': (BASE + 'SNOW_GSP/r/', STEP_PIOGGIA, False),
    'neve_c': (BASE + 'SNOW_CON/r/', STEP_PIOGGIA, False),
    'u10': (BASE + 'U_10M/r/', STEP_T850, False),
    'v10': (BASE + 'V_10M/r/', STEP_T850, False),
    'raff': (BASE + 'VMAX_10M/r/', STEP_RAFF, False),
    'u850': (DIR_U850, STEP_T850, False),   # vento a 850 hPa (intensita' + direzione, per le streamline): opzionali,
    'v850': (DIR_V850, STEP_T850, False),   # se mancano la cartina 'v850' (vento in quota) semplicemente non si disegna
}


def trova_run():
    """Restituisce (run 'AAAAMMGGHH', {variabile: {passo: url}}) dell'ultimo run con tutti i dati obbligatori; le variabili opzionali incomplete sono saltate."""
    elenchi = {}
    for k, (base, passi, obbl) in VARIABILI.items():
        try:
            elenchi[k] = run_elenco(base)
        except Exception as e:  # noqa
            print('  %s: elenco dei run non leggibile (%s)' % (k, e))
            elenchi[k] = {}
            if obbl:
                return None
    print('  run temperatura: %s' % sorted(elenchi['t850'])[-6:])
    comuni = set(elenchi['t850']) & set(elenchi['pioggia'])
    for run in sorted(comuni, reverse=True):
        out, ok = {}, True
        for k, (base, passi, obbl) in VARIABILI.items():
            if run not in elenchi[k]:
                if obbl:
                    ok = False
                else:
                    print('  %s: manca il run %s, salto' % (k, run))
                continue
            try:
                f = set(elenco(elenchi[k][run]))
            except Exception as e:  # noqa
                print('  %s run %s non leggibile: %s' % (k, run, e))
                if obbl:
                    ok = False
                continue
            mancano = [h for h in passi if nome_passo(h) not in f]
            if mancano:
                print('  %s run %s incompleto (mancano %s)' % (k, run, mancano))
                if obbl:
                    ok = False
                continue
            out[k] = {h: elenchi[k][run] + nome_passo(h) for h in passi}
        if ok:
            return run, out
    return None


# ---------------------------------------------------------------- lettura GRIB (griglia nativa ICON -> griglia regolare)
_GRIGLIA = {}
PASSO_GR = 0.02   # gradi (~2 km)


def _valori_grib(url):
    import pygrib
    with tempfile.NamedTemporaryFile(suffix='.grib2', delete=False) as f:
        f.write(http(url))
        nome = f.name
    try:
        g = pygrib.open(nome)[1]
        v = np.ma.filled(g.values, np.nan).astype(np.float64).ravel()
        v[(v >= 9998) | (v <= -9998) | ~np.isfinite(v)] = np.nan   # valore "mancante" (es. sotto il suolo a 850 hPa)
        return v
    finally:
        os.unlink(nome)


def prepara_griglia():
    """Legge le coordinate dei punti ICON-D2 (CLAT/CLON) e prepara l'interpolazione verso una griglia regolare."""
    if _GRIGLIA:
        return
    from scipy.spatial import Delaunay
    ru = run_elenco(DIR_CLAT)
    rl = run_elenco(DIR_CLON)
    comuni = sorted(set(ru) & set(rl), reverse=True)
    if not comuni:
        raise RuntimeError('coordinate CLAT/CLON non trovate')
    lat = _valori_grib(ru[comuni[0]] + nome_passo(0))
    lon = _valori_grib(rl[comuni[0]] + nome_passo(0))
    if np.nanmax(np.abs(lat)) < 3.5:          # in radianti
        lat, lon = np.degrees(lat), np.degrees(lon)
    a, b, c, d = RITAGLIO
    m = (lon >= a - 0.3) & (lon <= b + 0.3) & (lat >= c - 0.3) & (lat <= d + 0.3)
    idx = np.where(m)[0]
    print('  griglia ICON-D2: %d punti totali, %d nella zona' % (lat.size, idx.size))
    if idx.size < 1000:
        raise RuntimeError('troppo pochi punti della griglia nella zona (%d)' % idx.size)
    tri = Delaunay(np.column_stack([lon[idx], lat[idx]]))
    glat = np.arange(c, d + 1e-9, PASSO_GR)
    glon = np.arange(a, b + 1e-9, PASSO_GR)
    GX, GY = np.meshgrid(glon, glat)
    _GRIGLIA.update(idx=idx, tri=tri, glat=glat, glon=glon, GX=GX, GY=GY,
                    pts=np.column_stack([lon[idx], lat[idx]]), n=lat.size)


def leggi_grib(url):
    """Scarica un file .grib2 e restituisce (lat 1D crescente, lon 1D, valori 2D) su griglia regolare nella zona."""
    from scipy.interpolate import LinearNDInterpolator
    prepara_griglia()
    G = _GRIGLIA
    v = _valori_grib(url)
    if v.size != G['n']:
        raise RuntimeError('numero di punti inatteso: %d invece di %d' % (v.size, G['n']))
    vz = v[G['idx']]
    ok = np.isfinite(vz)
    if ok.all():
        f = LinearNDInterpolator(G['tri'], vz, fill_value=np.nan)
    else:
        # punti senza dato (es. quote sopra 850 hPa): triangolazione dei soli punti validi, i buchi si riempiono per interpolazione
        chiave = ok.tobytes()
        if G.get('chiave') != chiave:
            from scipy.spatial import Delaunay
            G['chiave'] = chiave
            G['tri_ok'] = Delaunay(G['pts'][ok])
        f = LinearNDInterpolator(G['tri_ok'], vz[ok], fill_value=np.nan)
    z = f(G['GX'], G['GY']).astype(np.float32)
    # fuori dall'area del modello: vuoto
    if 'fuori' not in G:
        from scipy.spatial import cKDTree
        dist, _ = cKDTree(G['pts']).query(np.column_stack([G['GX'].ravel(), G['GY'].ravel()]))
        G['fuori'] = (dist > 0.08).reshape(z.shape)
    z[G['fuori']] = np.nan
    return G['glat'], G['glon'], z


# ---------------------------------------------------------------- confini
def carica_confini():
    def anelli(g):
        return [g['coordinates']] if g['type'] == 'Polygon' else g['coordinates']
    out = {}
    for nome, url in (('reg', URL_REG), ('prov', URL_PROV)):
        j = json.loads(http(url, binario=False))
        linee = []
        for f in j['features']:
            for poly in anelli(f['geometry']):
                for anello in poly:
                    p = np.array(anello)
                    if len(p) > 2 and (p[:, 0] > LON0 - 1).any() and (p[:, 0] < LON1 + 1).any() and (p[:, 1] > LAT0 - 1).any() and (p[:, 1] < LAT1 + 1).any():
                        linee.append(p)
        out[nome] = linee
    return out


# ---------------------------------------------------------------- confini degli Stati e laghi (Natural Earth, pubblico dominio)
NE = ['https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/',
      'https://cdn.jsdelivr.net/gh/nvkelso/natural-earth-vector@master/geojson/']


def carica_ne(nome):
    for base in NE:
        try:
            return json.loads(http(base + nome, binario=False, tentativi=2))
        except Exception as e:  # noqa
            print('  %s non letto da %s: %s' % (nome, base.split('/')[2], e))
    return None


def carica_extra():
    out = {'stati': [], 'laghi': []}

    def dentro(p):
        return (p[:, 0] > LON0 - 1).any() and (p[:, 0] < LON1 + 1).any() and (p[:, 1] > LAT0 - 1).any() and (p[:, 1] < LAT1 + 1).any()
    j = carica_ne('ne_10m_admin_0_boundary_lines_land.geojson')
    if j:
        for f in j['features']:
            g = f['geometry']
            linee = [g['coordinates']] if g['type'] == 'LineString' else (g['coordinates'] if g['type'] == 'MultiLineString' else [])
            for l in linee:
                p = np.array(l)
                if len(p) > 1 and dentro(p):
                    out['stati'].append(p)
    else:
        print('ATTENZIONE: confini degli Stati non disponibili, li salto')
    j = carica_ne('ne_10m_lakes.geojson')
    if j:
        for f in j['features']:
            g = f['geometry']
            polys = [g['coordinates']] if g['type'] == 'Polygon' else (g['coordinates'] if g['type'] == 'MultiPolygon' else [])
            for poly in polys:
                p = np.array(poly[0])
                if len(p) > 3 and dentro(p) and (p[:, 0].max() - p[:, 0].min()) > 0.05:
                    out['laghi'].append(p)
    else:
        print('ATTENZIONE: laghi non disponibili, li salto')
    print('  Stati: %d linee, laghi: %d' % (len(out['stati']), len(out['laghi'])))
    return out


# ---------------------------------------------------------------- terreno
URL_DEM = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png'
Z_DEM = 9
RES_F = 0.005   # gradi: passo della griglia fine usata per colori e rilievo (circa 500 m)


def px(lon, lat, z):
    n = 256 * (2 ** z)
    return ((lon + 180.0) / 360.0 * n,
            (1 - np.log(np.tan(np.radians(lat)) + 1 / np.cos(np.radians(lat))) / np.pi) / 2 * n)


def carica_terreno():
    """Quote del terreno (AWS Terrain Tiles, dati aperti) sulla griglia fine lon/lat e ombreggiatura del rilievo."""
    from PIL import Image
    from concurrent.futures import ThreadPoolExecutor
    from scipy.ndimage import map_coordinates
    z = Z_DEM
    x0, y1 = px(LON0, LAT0, z)
    x1, y0 = px(LON1, LAT1, z)
    tx0, tx1, ty0, ty1 = int(x0 // 256), int(x1 // 256), int(y0 // 256), int(y1 // 256)
    mos = np.zeros(((ty1 - ty0 + 1) * 256, (tx1 - tx0 + 1) * 256), dtype=np.float32)

    def uno(t):
        tx, ty = t
        d = http(URL_DEM.format(z=z, x=tx, y=ty))
        a = np.asarray(Image.open(io.BytesIO(d)).convert('RGB')).astype(np.float32)
        return tx, ty, a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256.0 - 32768.0
    lav = [(x, y) for y in range(ty0, ty1 + 1) for x in range(tx0, tx1 + 1)]
    with ThreadPoolExecutor(6) as ex:
        for tx, ty, e in ex.map(uno, lav):
            mos[(ty - ty0) * 256:(ty - ty0 + 1) * 256, (tx - tx0) * 256:(tx - tx0 + 1) * 256] = e
    lonF = np.arange(LON0, LON1 + 1e-9, RES_F)
    latF = np.arange(LAT0, LAT1 + 1e-9, RES_F)
    LO, LA = np.meshgrid(lonF, latF)
    X, Y = px(LO, LA, z)
    dem = map_coordinates(mos, [Y - ty0 * 256, X - tx0 * 256], order=1, mode='nearest')
    # ombreggiatura con luce da nord-ovest
    dx = RES_F * 111320.0 * np.cos(np.radians(LA))
    dy = RES_F * 110540.0
    gy, gx = np.gradient(dem, RES_F * 110540.0)
    gx = np.gradient(dem, axis=1) / dx
    gy = np.gradient(dem, axis=0) / dy
    esager = 2.0
    pend = np.arctan(np.hypot(gx * esager, gy * esager))
    asp = np.arctan2(gy, -gx)
    az, alt = np.radians(315), np.radians(40)
    sh = np.sin(alt) * np.cos(pend) + np.cos(alt) * np.sin(pend) * np.cos(az - asp)
    return {'lon': lonF, 'lat': latF, 'dem': dem, 'shade': np.clip(sh, 0, 1)}


# ---------------------------------------------------------------- disegno
def colori_t():
    return [tuple(int(c[i:i + 2], 16) / 255.0 for i in (1, 3, 5)) for c in COL_T]


def colori_v():
    xs = np.array([a for a, _ in STOPS_V], dtype=float)
    cols = np.array([[int(c[i:i + 2], 16) for i in (1, 3, 5)] for _, c in STOPS_V], dtype=float)
    return [tuple(np.interp(l + 5.0, xs, cols[:, k]) / 255.0 for k in range(3)) for l in LIV_V[:-1]]


def colori_z():
    return [tuple(int(c[i:i + 2], 16) / 255.0 for i in (1, 3, 5)) for c in COL_Z]


def data_it(t):
    r = ora_roma(t)
    return '%s %d %s %d' % (GG[r.weekday()], r.day, MESI[r.month - 1], r.year), r.strftime('%H:%M')


def nome_n(nome):
    """Nome della variante con i numeri: stesso file con _n prima di .jpg"""
    return nome[:-4] + '_n.jpg'


def disegna(tipo, passo, run_dt, lat, lon, v, confini, terr, extra, uscita, reg='nord', uv=None):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap, BoundaryNorm
    from PIL import Image

    LON0, LON1, LAT0, LAT1 = REGIONI[reg][1]
    j0, j1 = np.searchsorted(terr['lat'], [LAT0, LAT1])
    i0, i1 = np.searchsorted(terr['lon'], LON0), np.searchsorted(terr['lon'], LON1) + 1
    terr = {'lon': terr['lon'][i0:i1], 'lat': terr['lat'][j0:j1 + 1], 'dem': terr['dem'][j0:j1 + 1, i0:i1], 'shade': terr['shade'][j0:j1 + 1, i0:i1]}
    W_PX = 1100
    k = math.cos(math.radians((LAT0 + LAT1) / 2))
    h_map = int(W_PX * (LAT1 - LAT0) / ((LON1 - LON0) * k))
    TOP, BOT = 108, 168
    H = h_map + TOP + BOT
    fig = plt.figure(figsize=(W_PX / 100, H / 100), dpi=100)
    fig.patch.set_facecolor('white')
    ax = fig.add_axes([0, BOT / H, 1, h_map / H])
    ax.set_facecolor('#9f9f9f')
    ax.set_xlim(LON0, LON1)
    ax.set_ylim(LAT0, LAT1)
    ax.set_aspect(1.0 / k, adjustable='box')
    ax.axis('off')

    tt = 't2m' if tipo[:4] in ('tmax', 'tmin') else tipo
    classi = tt in ('t850', 't2m', 'zero', 'limneve', 'raffica', 'vento', 'v850')      # scala continua a classi (non accumulata)
    titolo = TIPI_INFO[tipo]
    if tt in ('t850', 't2m'):
        liv, cols = LIV_T, colori_t()
        z = v - 273.15
    elif tt in ('zero', 'limneve'):
        liv, cols = LIV_Z, colori_z()
        z = np.clip(v, 0, None)
    elif tt in ('raffica', 'vento', 'v850'):
        liv, cols = LIV_V, colori_v()
        z = v
    elif tt == 'neve':
        liv, cols = LIV_N, COL_N[1:]
        z = v
    else:
        liv, cols = LIV_P, COL_P[1:]
        z = v
    LON, LAT = np.meshgrid(lon, lat)
    # campo a classi di colore su griglia fine, moltiplicato per l'ombreggiatura del rilievo (cosi' si vede il territorio)
    from scipy.interpolate import RegularGridInterpolator
    tlon, tlat = terr['lon'], terr['lat']
    TLO, TLA = np.meshgrid(tlon, tlat)
    fz = RegularGridInterpolator((lat, lon), np.asarray(z, dtype=float), bounds_error=False, fill_value=np.nan)
    zf = fz(np.c_[TLA.ravel(), TLO.ravel()]).reshape(TLA.shape)
    if classi:
        idx = np.clip(np.digitize(zf, liv) - 1, 0, len(cols) - 1)
        tab = np.array([[int(round(c * 255)) for c in col] for col in cols], dtype=float)
    else:
        bordi = [0] + liv[1:]
        idx = np.clip(np.digitize(zf, bordi) - 1, 0, len(cols))
        tab = np.array([[255, 255, 255]] + [[int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in cols], dtype=float)
    rgb = tab[idx]
    if tt in ('t850', 't2m'):      # temperatura: rilievo appena accennato, i colori restano quelli della scala
        luce = np.clip(1.0 + 0.22 * (terr['shade'] - 0.5), 0.92, 1.08)[..., None]
    elif tt in ('pioggia', 'p6', 'p24', 'neve', 'zero', 'limneve'):      # precipitazioni e quote: rilievo leggero, cosi' i colori restano quelli della scala
        luce = np.clip(1.0 + 0.55 * (terr['shade'] - 0.5), 0.7, 1.2)[..., None]
    else:
        luce = (0.42 + 0.95 * terr['shade'])[..., None]
    rgb = np.clip(rgb * luce, 0, 255)
    fuori = np.isnan(zf)
    grigio = (120 + 110 * terr['shade'])[..., None] * np.ones((1, 1, 3))
    rgb = np.where(fuori[..., None], grigio, rgb)
    ax.imshow(rgb.astype(np.uint8), extent=[LON0, LON1, LAT0, LAT1], origin='lower', interpolation='bilinear', aspect=1.0 / k, zorder=1)
    ax.contour(TLO, TLA, terr['dem'], levels=[0.0], colors='#1b2733', linewidths=1.0, zorder=4)
    if tt in ('t850', 't2m', 'zero', 'limneve'):
        import matplotlib.patheffects as pe0
        from scipy.ndimage import gaussian_filter
        zs = gaussian_filter(np.nan_to_num(z, nan=float(np.nanmean(z))), 1.2 * 0.02 / abs(lon[1] - lon[0]))
        zs = np.where(np.isnan(z), np.nan, zs)
        halo = [pe0.withStroke(linewidth=3.0, foreground='white')]
        if tt in ('t850', 't2m'):
            lv, zero_l = [l for l in range(-36, 49, 1) if l != 0], True
        else:
            lv, zero_l = list(range(200, 4001, 200)) + [4500, 5000, 5500], False
        if zero_l:
            cs = ax.contour(LON, LAT, zs, levels=lv, colors='#ffffff', linewidths=0.8, alpha=0.65, zorder=4)      # contorni delle classi di colore
        else:   # zero termico / quota neve: curve sottili ogni 200 m con la quota scritta, piu' spesse ogni 1000 m
            cs = ax.contour(LON, LAT, zs, levels=lv, colors='#2a2a2a', linewidths=0.8, alpha=0.9, zorder=4)
            ax.contour(LON, LAT, zs, levels=[l for l in lv if l % 1000 == 0], colors='#111111', linewidths=1.8, alpha=0.95, zorder=4)
        etich_curve = ax.clabel(cs, fontsize=10 if zero_l else 11.5, fmt='%d', inline=True, inline_spacing=3, colors='#111111')
        for t in etich_curve:
            t.set_fontweight('bold'); t.set_path_effects(halo)
        if zero_l:
            c0 = ax.contour(LON, LAT, zs, levels=[0], colors='#000000', linewidths=1.8, zorder=5)
            for t in ax.clabel(c0, fontsize=13, fmt='0', inline=True):
                t.set_fontweight('bold'); t.set_path_effects(halo)
    # confini: province sottili, regioni piu' marcate
    zoom = reg != 'nord'
    for p in confini['prov']:
        ax.plot(p[:, 0], p[:, 1], color='#222222', lw=0.9 if zoom else 0.35, alpha=0.75 if zoom else 0.5, zorder=5, ls='--' if zoom else '-')
    for p in confini['reg']:
        ax.plot(p[:, 0], p[:, 1], color='#111111', lw=1.8 if zoom else 1.0, alpha=0.9, zorder=6)
    for p in extra['laghi']:
        ax.plot(p[:, 0], p[:, 1], color='#1b2733', lw=0.9, zorder=5)
    for p in extra['stati']:
        ax.plot(p[:, 0], p[:, 1], color='#000000', lw=1.8, zorder=7, solid_joinstyle='round')
    # linee di flusso del vento (stile Windy): solo sulle cartine di vento, quando sono state passate le componenti u/v grezze
    if uv is not None and tt in ('vento', 'raffica', 'v850'):
        uu, vv = uv
        try:
            uu = np.nan_to_num(uu, nan=0.0)
            vv = np.nan_to_num(vv, nan=0.0)
            ax.streamplot(lon, lat, uu, vv, color='white', linewidth=1.1, density=1.5, arrowsize=1.1, arrowstyle='->', zorder=6.5)
        except Exception:
            pass   # un campo degenere (tutto zero, griglia troppo piccola, ecc.) non deve far fallire l'intera cartina
    ax.set_xlim(LON0, LON1)
    ax.set_ylim(LAT0, LAT1)
    import matplotlib.patheffects as pe
    bianco = [pe.withStroke(linewidth=2.4, foreground='white')]
    for nome, la, lo in NOMI:
        if LON0 + 0.1 < lo < LON1 - 0.3 and LAT0 + 0.1 < la < LAT1 - 0.1:
            ax.text(lo, la, nome, fontsize=11, fontstyle='italic', color='#26323f', ha='center', va='center', zorder=9, path_effects=bianco)
    for nome, la, lo in (CAPOLUOGHI if reg != 'nord' else CITTA):
        if LON0 + 0.1 < lo < LON1 - 0.1 and LAT0 + 0.1 < la < LAT1 - 0.1:
            ax.plot([lo], [la], 'o', ms=4.5, mfc='white', mec='black', mew=0.8, zorder=8)
            ax.text(lo + 0.05, la + 0.03, nome, fontsize=11.5, fontweight='bold', color='#111', zorder=9, path_effects=bianco)

    # numeri sulla mappa (variante "_n"): valori su una griglia e riquadri con il valore sulle citta'. Compaiono solo nella seconda immagine.
    num_txt = []
    num_nascondi = []
    if tt in ('t850', 't2m', 'zero', 'limneve'):
        fnum = RegularGridInterpolator((lat, lon), np.asarray(zs, dtype=float), bounds_error=False, fill_value=np.nan)
        ppx = W_PX / (LON1 - LON0)                      # pixel per grado di longitudine
        elenco_c = CAPOLUOGHI if reg != 'nord' else CITTA

        def txt_val(x):
            return '%d' % int(round(x / 100.0)) if tt in ('zero', 'limneve') else '%d' % int(round(x))
        if tt in ('t850', 't2m'):      # temperature: pochi numeri sulla griglia, in piu' un riquadro con il valore sulle citta'
            ncol = 14 if reg == 'nord' else 11
        else:
            ncol = 28 if reg == 'nord' else 22
        pos_et = [t.get_position() for t in etich_curve] if tt in ('t850', 't2m') else []      # le curve con il numero restano visibili: niente numeri sopra
        dx = (LON1 - LON0) / ncol
        dy = dx * k
        yy = LAT0 + dy * 0.6
        riga_n = 0
        while yy < LAT1 - dy * 0.3:
            xx = LON0 + dx * (0.5 + (0.5 if riga_n % 2 else 0.0))
            while xx < LON1 - dx * 0.3:
                vv = float(fnum([[yy, xx]])[0])
                vicino = (any(-16 < (xx - lo) * ppx < 84 and -24 < (yy - la) * ppx / k < 30 for _, la, lo in elenco_c)
                          or any(abs(xx - lo) * ppx < 50 and abs(yy - la) * ppx / k < 14 for _, la, lo in NOMI)
                          or any(abs(xx - ex) * ppx < 22 and abs(yy - ey) * ppx / k < 13 for ex, ey in pos_et)
                          or ((LAT1 - yy) * ppx / k < 42 and abs(xx - (LON0 + LON1) / 2) * ppx < 150))
                if np.isfinite(vv) and not vicino:
                    t = ax.text(xx, yy, txt_val(vv), fontsize=12.5, fontweight='bold', color='#1b1b1b', ha='center', va='center', zorder=8.5, path_effects=[pe.withStroke(linewidth=2.4, foreground=(1, 1, 1, 0.85))])
                    t.set_visible(False); num_txt.append(t)
                xx += dx
            yy += dy; riga_n += 1
        if tt in ('t850', 't2m'):
            for nome, la, lo in elenco_c:
                if LON0 + 0.1 < lo < LON1 - 0.1 and LAT0 + 0.1 < la < LAT1 - 0.1:
                    vc = float(fnum([[la, lo]])[0])
                    if np.isfinite(vc):
                        t = ax.annotate('%d' % int(round(vc)), (lo, la), xytext=(0, -9), textcoords='offset points', ha='center', va='top', fontsize=11, fontweight='bold', color='#111',
                                        bbox=dict(boxstyle='round,pad=0.2', fc='white', ec='#555555', lw=0.7), zorder=9.5)
                        t.set_visible(False); num_txt.append(t)
        # etichetta che spiega i numeri
        spieg = 'Numeri in centinaia di metri' if tt in ('zero', 'limneve') else 'Numeri in gradi'
        t = ax.text(0.5, 0.985, spieg, transform=ax.transAxes, ha='center', va='top', fontsize=11.5, fontweight='bold', color='#111', zorder=10,
                    bbox=dict(boxstyle='round,pad=0.35', fc='white', ec='#888888', lw=0.6, alpha=0.95))
        t.set_visible(False); num_txt.append(t)
        # nella versione con i numeri le scritte sulle curve spariscono (ci sono gia' i numeri sulla griglia)
        num_nascondi = [] if tt in ('t850', 't2m') else list(etich_curve)

    valido = run_dt + timedelta(hours=passo)
    gd, hh = data_it(valido)
    if reg != 'nord':   # titolo piu' corto nelle regioni, per non finire sotto il riquadro del run
        rv = ora_roma(valido)
        riga1 = '%s %d %s · %s (+%d h) · %s' % (GG[rv.weekday()][:3].capitalize(), rv.day, MESI_B[rv.month - 1], hh, passo, REGIONI[reg][0])
    else:
        riga1 = '%s · %s (+%d h)' % (gd[0].upper() + gd[1:], hh, passo)
    t_riga1 = fig.text(16 / W_PX, 1 - 32 / H, riga1, fontsize=19, fontweight='bold', color='#0E1C2B', va='center')
    fig.text(16 / W_PX, 1 - 74 / H, titolo, fontsize=19, color='#0E1C2B', va='center')
    rd = ora_roma(run_dt)
    t_run = fig.text(1 - 16 / W_PX, 1 - 32 / H, MODELLO + ' · run %sZ del %d %s %d' % (run_dt.strftime('%H'), run_dt.day, MESI_B[run_dt.month - 1], run_dt.year),
             fontsize=14, color='white', ha='right', va='center', bbox=dict(boxstyle='square,pad=0.5', fc='#111111', ec='none'))
    # se il titolo e il riquadro del run si toccano: prima si rimpicciolisce un po' il riquadro, poi il titolo (mai sotto 14 pt)
    try:
        rend = fig.canvas.get_renderer()
        ci_sta = lambda: t_riga1.get_window_extent(rend).x1 + 18 <= t_run.get_window_extent(rend).x0 - 12
        if not ci_sta():
            t_run.set_fontsize(12)
        while not ci_sta() and t_riga1.get_fontsize() > 14:
            t_riga1.set_fontsize(t_riga1.get_fontsize() - 0.5)
    except Exception:
        pass
    fig.text(1 - 16 / W_PX, 1 - 74 / H, 'PRENDI QUOTA · prendiquota.com', fontsize=14, fontweight='bold', color='#0E1C2B', ha='right', va='center')

    # scala colori a classi
    cax = fig.add_axes([36 / W_PX, 92 / H, 1 - 72 / W_PX, 40 / H])
    if tt in ('t850', 't2m'):
        cl, tick = cols, [(int(q + 36), '%d' % q) for q in range(-30, 43, 6)]
    elif tt in ('zero', 'limneve'):
        cl, tick = cols, [(LIV_Z.index(q), '%d' % q) for q in TICK_Z_BASSO]
    elif tt in ('raffica', 'vento', 'v850'):
        cl, tick = cols, [(i, '%d' % LIV_V[i]) for i in range(0, len(LIV_V), 1)]
    elif tt == 'neve':
        cl, tick = COL_N, [(i + 1, '%g' % LIV_N[i + 1]) for i in range(len(LIV_N) - 1)]
    else:
        cl, tick = ['#ffffff'] + cols, [(i + 1, '%g' % LIV_P[i + 1]) for i in range(len(LIV_P) - 1)]
    n = len(cl)
    cax.imshow(np.arange(n)[None, :], aspect='auto', cmap=ListedColormap(cl), extent=[0, n, 0, 1], interpolation='nearest')
    cax.set_yticks([])
    cax.set_xticks([i for i, _ in tick])
    cax.set_xticklabels([t for _, t in tick], fontsize=11.5 if len(tick) > 20 else 14, fontweight='bold')
    cax.tick_params(length=5, pad=3)
    if tt in ('t850', 't2m'):          # seconda fila di numeri sopra la barra (ogni 6 gradi, sfalsata di 3)
        for q in range(-36, 40, 6) if False else [-36] + list(range(-27, 40, 6)):
            cax.text(q + 36, 1.12, '%d' % q, ha='left' if q == -36 else 'center', va='bottom', fontsize=13, fontweight='bold', clip_on=False)
    if tt in ('zero', 'limneve'):      # seconda fila di numeri sopra la barra, come nella scala di riferimento
        for q in TICK_Z_ALTO:
            cax.text(LIV_Z.index(q), 1.12, '%d' % q, ha='center', va='bottom', fontsize=14, fontweight='bold', clip_on=False)
    for sp in cax.spines.values():
        sp.set_linewidth(0.6)
    fig.text(16 / W_PX, 30 / H,
             FONTE + ' · elaborazione Prendi Quota · Confini: ISTAT/openpolis CC BY 4.0\n'
             'Orari italiani. Il grigio indica la zona fuori dal dominio del modello. Previsione di un modello: non è una misura.',
             fontsize=10.5, color='#444', va='center', linespacing=1.6)
    nome = '%s_%s_%03d.jpg' % (tipo, reg, passo)
    os.makedirs(uscita, exist_ok=True)

    def salva(nf):
        buf = io.BytesIO()
        fig.savefig(buf, format='png', dpi=100, facecolor='white')
        im = Image.open(io.BytesIO(buf.getvalue())).convert('RGB')
        im.save(os.path.join(uscita, nf), 'JPEG', quality=88, optimize=True, progressive=True)
    salva(nome)
    if num_txt:     # seconda immagine, con i numeri: stesso nome + _n
        for t in num_txt:
            t.set_visible(True)
        for t in num_nascondi:
            t.set_visible(False)
        salva(nome_n(nome))
    plt.close(fig)
    return nome


def main():
    uscita = os.path.join(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith('--') else 'uscita-icond2', 'icond2')
    forza = '--forza' in sys.argv
    t0 = time.time()
    r = trova_run()
    if not r:
        print('Nessun run completo di ICON-D2 trovato (con t a 850 hPa e pioggia fino a +48 ore).')
        sys.exit(1)
    run, urls = r
    print('ultimo run completo:', run, '· variabili:', sorted(urls))
    if not forza:
        try:
            prec = json.loads(http(RAW_META, binario=False, tentativi=1))
            if prec.get('run') == run:
                print('gia\' pubblicato: non faccio niente')
                os.makedirs(os.path.dirname(uscita), exist_ok=True)
                open(os.path.join(os.path.dirname(uscita), 'NIENTE'), 'w').write('1')
                sys.exit(0)
        except SystemExit:
            raise
        except Exception:
            pass
    run_dt = datetime.strptime(run, '%Y%m%d%H').replace(tzinfo=timezone.utc)
    confini = carica_confini()
    terr = carica_terreno()
    extra = carica_extra()
    # compiti: un campo per (tipo, passo); ogni campo viene disegnato per tutte le regioni
    compiti = []
    for tipo in ('t850', 't2m', 'zero', 'limneve'):
        if tipo in urls:
            compiti += [(tipo, p) for p in STEP_T850]
    for tipo, sorgenti in (('pioggia', ['pioggia']), ('neve', ['neve_g', 'neve_c']), ('p6', ['pioggia']), ('p24', ['pioggia'])):
        if all(x in urls for x in sorgenti):
            compiti += [(tipo, p) for p in STEP_PIOGGIA if (tipo != 'p24' or p >= 24) and (tipo != 'p6' or p >= 6)]
    if 'u10' in urls and 'v10' in urls:
        compiti += [('vento', p) for p in STEP_T850]
    if 'u850' in urls and 'v850' in urls:
        compiti += [('v850', p) for p in STEP_T850]
    if 'raff' in urls:
        compiti += [('raffica', p) for p in STEP_RAFF]
    if 't2m' in urls:
        compiti += [('tmm', 24), ('tmm', 48)]
    prepara_griglia()
    globals()['_CTX'] = (run_dt, urls, confini, terr, extra, uscita)
    n_proc = max(1, min(4, os.cpu_count() or 1))
    print('compiti: %d, processi: %d' % (len(compiti), n_proc))
    imm, errori = [], []
    import multiprocessing as mp
    if n_proc > 1:
        with mp.get_context('fork').Pool(n_proc) as pool:
            risultati = pool.imap_unordered(_lavora, compiti)
            for ris in risultati:
                _raccogli(ris, imm, errori)
    else:
        for c in compiti:
            _raccogli(_lavora(c), imm, errori)
    nt = sum(1 for x in imm if x['tipo'] == 't850')
    npz = sum(1 for x in imm if x['tipo'] == 'pioggia')
    if not nt or not npz:
        raise RuntimeError('cartine fondamentali mancanti (t850: %d, pioggia: %d). Errori: %s' % (nt, npz, errori[:5]))
    for e in errori:
        print('  AVVISO:', e)
    imm.sort(key=lambda x: (x['tipo'], x['reg'], x['passo']))
    meta = {'run': run, 'runMs': int(run_dt.timestamp() * 1000), 'aggiornato': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ'),
            'regioni': [{'k': k, 'nome': v[0]} for k, v in REGIONI.items()],
            'tipi': [{'k': k, 'nome': TIPI_INFO[k]} for k in TIPI_INFO if any(x['tipo'] == k for x in imm)],
            'immagini': imm}
    json.dump(meta, open(os.path.join(uscita, 'meta.json'), 'w'), ensure_ascii=False)
    print('fatto: %d immagini in %.0f s' % (len(imm), time.time() - t0))


def _raccogli(ris, imm, errori):
    if ris.get('errore'):
        errori.append(ris['errore'])
    imm.extend(ris.get('immagini', []))


def _campo(tipo, passo, urls):
    """Legge il campo (lat, lon, valori, uv) di un tipo di cartina a un dato passo, con controlli di plausibilità.
    'uv' e' (componente_u, componente_v) grezze per le cartine di vento (servono per le streamline), None per le altre."""
    if tipo == 'neve':
        la, lo, a = leggi_grib(urls['neve_g'][passo])
        _, _, b = leggi_grib(urls['neve_c'][passo])
        v = np.nan_to_num(a) + np.nan_to_num(b)
        v[np.isnan(a) & np.isnan(b)] = np.nan
        return la, lo, v, None
    if tipo == 'vento':
        la, lo, a = leggi_grib(urls['u10'][passo])
        _, _, b = leggi_grib(urls['v10'][passo])
        return la, lo, np.hypot(a, b) * 3.6, (a, b)
    if tipo == 'v850':
        la, lo, a = leggi_grib(urls['u850'][passo])
        _, _, b = leggi_grib(urls['v850'][passo])
        return la, lo, np.hypot(a, b) * 3.6, (a, b)
    if tipo == 'raffica':
        la, lo, a = leggi_grib(urls['raff'][passo])
        return la, lo, a * 3.6, None
    if tipo in ('p6', 'p24'):
        la, lo, v = leggi_grib(urls['pioggia'][passo])
        prec = passo - (6 if tipo == 'p6' else 24)
        if prec > 0:
            _, _, v0 = leggi_grib(urls['pioggia'][prec])
            v = np.nan_to_num(v) - np.nan_to_num(v0)
            v[v < 0] = 0
        return la, lo, v, None
    la, lo, v = leggi_grib(urls[tipo][passo])
    return la, lo, v, None


def _tmm(passo, run_dt, urls, confini, terr, extra, uscita):
    """Temperatura massima e minima su una finestra di 24 ore (ore orarie di T_2M): passo 24 = ore 1-24, passo 48 = ore 25-48."""
    base = urls['t2m'][3].rsplit('/', 1)[0] + '/'
    ore = range(passo - 23, passo + 1)
    mx = mn = lat = lon = None
    for h in ore:
        lat, lon, v = leggi_grib(base + nome_passo(h))
        mx = v if mx is None else np.fmax(mx, v)
        mn = v if mn is None else np.fmin(mn, v)
    for nome, campo in (('tmax%d' % passo, mx), ('tmin%d' % passo, mn)):
        m = np.nanmean(campo)
        if not (150 < m < 340):
            raise RuntimeError('temperatura non plausibile: %s' % m)
    out = []
    for nome, campo in (('tmax%d' % passo, mx), ('tmin%d' % passo, mn)):
        for reg in REGIONI:
            f = disegna(nome, passo, run_dt, lat, lon, campo, confini, terr, extra, uscita, reg)
            out.append({'tipo': nome, 'reg': reg, 'passo': passo, 'file': f})
    return {'immagini': out}


def _lavora(compito):
    """Un campo -> una cartina per ogni regione. Gira in un processo separato; non solleva mai eccezioni."""
    tipo, passo = compito
    run_dt, urls, confini, terr, extra, uscita = _CTX
    try:
        if tipo == 'tmm':
            return _tmm(passo, run_dt, urls, confini, terr, extra, uscita)
        lat, lon, v, uv = _campo(tipo, passo, urls)
        m = np.nanmean(v)
        if tipo in ('t850', 't2m') and not (150 < m < 340):
            raise RuntimeError('temperatura non plausibile: %s' % m)
        if tipo in ('vento', 'raffica', 'v850') and not (0 <= m < 150):
            raise RuntimeError('vento non plausibile: %s' % m)
        if tipo in ('zero', 'limneve') and not (-100 < m < 8000):
            raise RuntimeError('quota non plausibile: %s' % m)
        if tipo in ('pioggia', 'neve', 'p6', 'p24') and (np.nanmax(v) > 1500 or np.nanmin(v) < -0.5):
            raise RuntimeError('accumulo non plausibile')
        if tipo in ('pioggia', 'neve', 'p6', 'p24'):
            v = np.nan_to_num(v)
        out = []
        for reg in REGIONI:
            if reg != 'nord' and (run_dt.hour + passo) % STEP_REG != 0 and passo != PASSO_FINALE:
                continue
            nome = disegna(tipo, passo, run_dt, lat, lon, v, confini, terr, extra, uscita, reg, uv=uv)
            out.append({'tipo': tipo, 'reg': reg, 'passo': passo, 'file': nome})
        return {'immagini': out}
    except Exception as e:  # noqa
        import traceback
        return {'errore': '%s +%d: %s\n%s' % (tipo, passo, e, traceback.format_exc()[-600:])}


if __name__ == '__main__':
    main()
