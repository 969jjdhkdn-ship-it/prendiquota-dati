#!/usr/bin/env python3
"""Prendi Quota - radar della pioggia di MeteoSvizzera (dati aperti) per il Nord Italia.

Scarica gli ultimi fotogrammi del prodotto RZC (intensita' di pioggia in mm/h, uno ogni 5 minuti, griglia svizzera LV95 a 1 km),
li riproietta e li salva come immagini PNG trasparenti pronte da sovrapporre a una mappa (proiezione Web Mercator), piu' meta.json.
Dati: MeteoSvizzera / MeteoSwiss, dati aperti (OGD) - citare sempre la fonte. Collezione STAC: ch.meteoschweiz.ogd-radar-precip.
Uso:  python radar_ch.py [cartella_uscita]
Richiede: numpy, pillow, h5py.
"""
import io, json, math, os, re, sys, tempfile, time, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

import numpy as np

STAC = 'https://data.geo.admin.ch/api/stac/v1'
COLL = 'ch.meteoschweiz.ogd-radar-precip'
UA = {'User-Agent': 'PrendiQuota/1.0 (+https://prendiquota.com; dati aperti MeteoSvizzera, sito non commerciale)'}
N_FRAME = 24            # fotogrammi tenuti (24 x 5 minuti = 2 ore)
PASSO_LON = 0.012       # gradi di longitudine per pixel dell'immagine (circa 0,9 km)
AREA = (2.8, 13.6, 42.6, 49.8)   # lon0, lon1, lat0, lat1 entro cui cercare il dominio del radar
# dominio standard della composita svizzera in LV95: 710 x 640 pixel da 1 km (angolo in alto a sinistra; N da 840000 a 1480000)
DEF = {'xsize': 710, 'ysize': 640, 'xscale': 1000.0, 'yscale': 1000.0, 'E_ul': 2255000.0, 'N_ul': 1480000.0}


def http(url, binario=True, tentativi=4):
    for t in range(tentativi):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                d = r.read()
            return d if binario else d.decode('utf-8')
        except urllib.error.HTTPError as e:
            print('  HTTP %s su %s (tentativo %d)' % (e.code, url.split('?')[0][-70:], t + 1))
            if e.code in (400, 404):
                raise
            time.sleep(4 * (t + 1))
        except Exception as e:  # noqa
            print('  errore %s (tentativo %d)' % (e, t + 1))
            time.sleep(4 * (t + 1))
    raise RuntimeError('richiesta fallita: ' + url)


# ---------------------------------------------------------------- elenco dei file (STAC)
RE_RZC = re.compile(r'rzc(\d{2})(\d{3})(\d{2})(\d{2})', re.I)


def tempo_da_nome(testo):
    m = RE_RZC.search(testo)
    if not m:
        return None
    yy, ddd, hh, mm = (int(x) for x in m.groups())
    try:
        return datetime(2000 + yy, 1, 1, hh, mm, tzinfo=timezone.utc) + timedelta(days=ddd - 1)
    except Exception:  # noqa
        return None


def lista_frame():
    """{istante UTC: url del file .h5} dei fotogrammi RZC di oggi e di ieri (un item STAC per giorno, es. 20261213-ch)."""
    adesso = datetime.now(timezone.utc)
    trovati = {}
    for giorni in (0, 1):
        giorno = (adesso - timedelta(days=giorni)).strftime('%Y%m%d')
        url = '%s/collections/%s/items/%s-ch' % (STAC, COLL, giorno)
        try:
            j = json.loads(http(url, binario=False, tentativi=3))
        except Exception as e:  # noqa
            print('item %s-ch non letto: %s' % (giorno, e))
            continue
        n_ass = 0
        for nome, a in (j.get('assets') or {}).items():
            href = a.get('href', '')
            if not nome.lower().startswith('rzc'):
                continue
            n_ass += 1
            t = tempo_da_nome(nome) or tempo_da_nome(href)
            if t:
                trovati[t] = href
        print('item %s-ch: %d file RZC' % (giorno, n_ass))
        if len([t for t in trovati if t > adesso - timedelta(hours=3)]) >= N_FRAME:
            break
    if trovati:
        print('  ultimo fotogramma: %s UTC' % max(trovati).strftime('%d/%m %H:%M'))
    return trovati


# ---------------------------------------------------------------- lettura ODIM HDF5
def leggi_odim(percorso):
    """Ritorna (matrice float32 in mm/h con NaN dove non c'e' dato, informazioni geografiche)."""
    import h5py
    with h5py.File(percorso, 'r') as f:
        def attr(g, k, d=None):
            try:
                v = f[g].attrs[k]
                if isinstance(v, bytes):
                    v = v.decode()
                if isinstance(v, np.ndarray) and v.size == 1:
                    v = v.item()
                return v
            except Exception:  # noqa
                return d
        # primo dataset con un campo 'data'
        gruppo = None
        for d in sorted(k for k in f.keys() if k.startswith('dataset')):
            for dd in sorted(k for k in f[d].keys() if k.startswith('data')):
                if 'data' in f[d + '/' + dd]:
                    gruppo = d + '/' + dd
                    break
            if gruppo:
                break
        if not gruppo:
            raise RuntimeError('nessun campo dati nel file; contenuto: %s' % list(f.keys()))
        raw = f[gruppo + '/data'][()]
        print('  dati grezzi: tipo %s, forma %s, min %s, max %s' % (raw.dtype, raw.shape, raw.min(), raw.max()))
        gain = float(attr(gruppo + '/what', 'gain', 1.0))
        offset = float(attr(gruppo + '/what', 'offset', 0.0))
        nodata = attr(gruppo + '/what', 'nodata', None)
        undetect = attr(gruppo + '/what', 'undetect', None)
        quantita = attr(gruppo + '/what', 'quantity', '?')
        v = raw.astype(np.float32) * gain + offset
        mask = np.zeros(raw.shape, bool)
        if nodata is not None:
            mask |= raw == nodata
        v[mask] = np.nan
        if undetect is not None:
            v[raw == undetect] = 0.0
        geo = {k: attr('where', k) for k in ('xsize', 'ysize', 'xscale', 'yscale', 'projdef', 'UL_lon', 'UL_lat', 'LL_lon', 'LL_lat', 'UR_lon', 'UR_lat')}
        geo['quantita'] = quantita
        geo['gain'], geo['offset'] = gain, offset
        return v, geo


# ---------------------------------------------------------------- coordinate: WGS84 -> LV95 (formule approssimate di swisstopo, errore ~1 m)
def lv95(lat, lon):
    p = (lat * 3600 - 169028.66) / 10000.0
    l = (lon * 3600 - 26782.5) / 10000.0
    E = 2600072.37 + 211455.93 * l - 10938.51 * l * p - 0.36 * l * p ** 2 - 44.54 * l ** 3
    N = 1200147.07 + 308807.95 * p + 3745.25 * l ** 2 + 76.63 * p ** 2 - 194.56 * l ** 2 * p + 119.79 * p ** 3
    return E, N


# ---------------------------------------------------------------- colori
# Scala dei colori presa dalla barra del radar del Centro Meteo Lombardo (24 punti, poi interpolati)
_BARRA = ['#d6f8f9', '#67dff7', '#4193f3', '#2f6ed4', '#3d8a8b', '#4aa442', '#5bc73a', '#6eec47', '#d6fd51', '#f7ff54', '#fcec4f', '#f6c844',
          '#f09a37', '#ec662b', '#ea3323', '#d32d1f', '#b82619', '#901c12', '#901c7f', '#9b47a2', '#be74c5', '#d9a1df', '#eec3f3', '#f8defb']
N_CLASSI = 48                                  # gradini quasi continui, da 0,1 a 100 mm/h su scala logaritmica
V_MIN, V_MAX = 0.05, 1000.0                      # la barra va da 0,1 a 1000 mm/h (messa a punto confrontando con il radar CML)
SOGLIE = [round(V_MIN * ((V_MAX / V_MIN) ** (i / (N_CLASSI - 1))), 3) for i in range(N_CLASSI)]
RIF = [0.1, 1, 5, 10, 20, 50, 100, 300, 1000]    # valori scritti sotto la legenda


def _colore(t):
    pos = t * (len(_BARRA) - 1)
    i = min(int(pos), len(_BARRA) - 2)
    f = pos - i
    a = [int(_BARRA[i][k:k + 2], 16) for k in (1, 3, 5)]
    b = [int(_BARRA[i + 1][k:k + 2], 16) for k in (1, 3, 5)]
    return tuple(int(round(a[k] + (b[k] - a[k]) * f)) for k in range(3))


GAMMA = 1.3                                    # >1 sposta i colori caldi verso piogge più forti
COLORI = [_colore(((i + 0.5) / N_CLASSI) ** GAMMA) for i in range(N_CLASSI)]


class Griglia:
    """Mappa dei pixel dell'immagine di uscita verso gli indici della matrice radar."""
    def __init__(self, geo, forma):
        ny, nx = forma
        xs = float(geo.get('xscale') or DEF['xscale'])
        ys = float(geo.get('yscale') or DEF['yscale'])
        E_ul, N_ul = DEF['E_ul'], DEF['N_ul']
        if geo.get('UL_lat') is not None and geo.get('UL_lon') is not None:
            e, n = lv95(float(geo['UL_lat']), float(geo['UL_lon']))
            print('  angolo in alto a sinistra dal file -> E %.0f N %.0f (standard: %.0f, %.0f)' % (e, n, E_ul, N_ul))
            if abs(e - E_ul) < 3000 and abs(n - N_ul) < 3000:
                E_ul, N_ul = e, n
            else:
                print('  ATTENZIONE: angolo diverso dallo standard, uso quello standard')
        # righe/colonne dell'immagine: passo uniforme in longitudine e in y di Mercatore
        lon0, lon1, lat0, lat1 = AREA
        R = 6378137.0
        mx0, mx1 = math.radians(lon0) * R, math.radians(lon1) * R
        dx = math.radians(PASSO_LON) * R
        my = lambda lat: R * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
        inv = lambda y: math.degrees(2 * math.atan(math.exp(y / R)) - math.pi / 2)
        ncol = int((mx1 - mx0) / dx)
        nrig = int((my(lat1) - my(lat0)) / dx)
        lon = lon0 + np.arange(ncol) * PASSO_LON + PASSO_LON / 2
        ymerc = my(lat1) - (np.arange(nrig) + 0.5) * dx
        lat = np.array([inv(y) for y in ymerc])
        LON, LAT = np.meshgrid(lon, lat)
        E, N = lv95(LAT, LON)
        col = (E - E_ul) / xs
        rig = (N_ul - N) / ys
        dentro = (col >= 0) & (col < nx - 1) & (rig >= 0) & (rig < ny - 1)
        if not dentro.any():
            raise RuntimeError('il dominio del radar non cade nell\'area scelta')
        ii, jj = np.where(dentro)
        r0, r1, c0, c1 = ii.min(), ii.max() + 1, jj.min(), jj.max() + 1
        self.col, self.rig, self.dentro = col[r0:r1, c0:c1], rig[r0:r1, c0:c1], dentro[r0:r1, c0:c1]
        # limiti geografici dell'immagine ritagliata (lat in alto/basso dai bordi delle righe)
        self.nord = inv(my(lat1) - r0 * dx)
        self.sud = inv(my(lat1) - r1 * dx)
        self.ovest = lon0 + c0 * PASSO_LON
        self.est = lon0 + c1 * PASSO_LON
        print('  immagine %d x %d pixel, limiti lat %.3f..%.3f lon %.3f..%.3f' % (c1 - c0, r1 - r0, self.sud, self.nord, self.ovest, self.est))

    def campiona(self, v):
        from scipy.ndimage import map_coordinates
        vv = np.nan_to_num(v, nan=-1.0)
        z = map_coordinates(vv, [self.rig, self.col], order=1, mode='nearest')
        z[~self.dentro] = np.nan
        z[z < 0] = np.nan          # senza dato
        return z


def disegna(z, uscita):
    from PIL import Image
    classe = np.digitize(z, SOGLIE)           # 0 = sotto la prima soglia
    h, w = z.shape
    pal = [0, 0, 0]
    for c in COLORI:
        pal += list(c)
    pal += [0] * (768 - len(pal))
    idx = np.zeros((h, w), dtype=np.uint8)
    ok = ~np.isnan(z) & (classe > 0)
    idx[ok] = classe[ok].astype(np.uint8)
    im = Image.fromarray(idx, mode='P')
    im.putpalette(pal)
    im.save(uscita, 'PNG', optimize=True, transparency=0)


def main():
    t0 = time.time()
    uscita = os.path.join(sys.argv[1] if len(sys.argv) > 1 else 'uscita-radar', 'radar')
    os.makedirs(uscita, exist_ok=True)
    frames = lista_frame()
    if not frames:
        print('Nessun fotogramma trovato: controllare la struttura STAC nel registro.')
        sys.exit(1)
    ultimi = sorted(frames)[-N_FRAME:]
    print('fotogrammi da scaricare: %d (da %s a %s)' % (len(ultimi), ultimi[0].strftime('%H:%MZ'), ultimi[-1].strftime('%H:%MZ')))
    gr, out, errori = None, [], []
    for t in ultimi:
        try:
            with tempfile.NamedTemporaryFile(suffix='.h5', delete=False) as f:
                f.write(http(frames[t]))
                nome = f.name
            try:
                v, geo = leggi_odim(nome)
            finally:
                os.unlink(nome)
            if gr is None:
                print('  matrice %s, quantita %s, gain %s offset %s, geo %s' % (v.shape, geo.get('quantita'), geo.get('gain'), geo.get('offset'), {k: geo[k] for k in ('xsize', 'ysize', 'xscale', 'yscale', 'projdef')}))
                gr = Griglia(geo, v.shape)
            z = gr.campiona(v)
            if np.nanmax(z) > 600:
                raise RuntimeError('valori non plausibili (max %s mm/h)' % np.nanmax(z))
            fn = 'rad_%s.png' % t.strftime('%Y%m%d%H%M')
            disegna(z, os.path.join(uscita, fn))
            out.append({'t': t.strftime('%Y-%m-%dT%H:%MZ'), 'file': fn})
            if len(out) == 1:
                print('  primo fotogramma: max %.1f mm/h, pixel con pioggia %d' % (np.nanmax(z), int(np.nansum(z >= 0.1))))
        except Exception as e:  # noqa
            errori.append('%s: %s' % (t.strftime('%H:%MZ'), e))
            print('  AVVISO %s: %s' % (t.strftime('%H:%MZ'), e))
    if len(out) < 3:
        raise RuntimeError('troppi pochi fotogrammi riusciti (%d). Errori: %s' % (len(out), errori[:3]))
    meta = {'aggiornato': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ'), 'fonte': 'MeteoSvizzera', 'prodotto': 'RZC',
            'bounds': [[round(gr.sud, 4), round(gr.ovest, 4)], [round(gr.nord, 4), round(gr.est, 4)]],
            'soglie': SOGLIE, 'colori': ['#%02x%02x%02x' % c for c in COLORI], 'rif': RIF, 'intervallo': [V_MIN, V_MAX], 'frames': out}
    json.dump(meta, open(os.path.join(uscita, 'meta.json'), 'w'))
    print('fatto: %d fotogrammi in %.0f s' % (len(out), time.time() - t0))


if __name__ == '__main__':
    main()
