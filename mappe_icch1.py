#!/usr/bin/env python3
"""Prendi Quota - cartine del modello ICON-CH1 (MeteoSvizzera, dati aperti CC BY, griglia di circa 1 km, previsioni fino a +33 ore, o +45 per alcuni run) per il Nord Italia e le regioni.

Usa le funzioni di disegno di mappe_icond2.py (deve stare nella stessa cartella).
Dati: MeteoSvizzera (Ufficio federale di meteorologia e climatologia), dati aperti OGD, collezione STAC
ch.meteoschweiz.ogd-forecasting-icon-ch1 su data.geo.admin.ch. Si usa il membro di controllo (ctrl) del sistema ICON-CH1-EPS.
Uso:  python mappe_icch1.py [cartella_uscita] [--forza]
"""
import json, os, re, sys, tempfile, time, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

import numpy as np

import mappe_icond2 as M

STAC = 'https://data.geo.admin.ch/api/stac/v1/'
COLL = 'ch.meteoschweiz.ogd-forecasting-icon-ch1'
LUNGO = '--lungo' in sys.argv      # modalita' "run lungo": solo il run delle 03Z (45 ore), pubblicato a parte
RAW_META = 'https://raw.githubusercontent.com/969jjdhkdn-ship-it/prendiquota-dati/dati-icch1%s/icch1%s/meta.json' % (('lungo', 'lungo') if LUNGO else ('', ''))
MIN_ORE = 44 if '--lungo' in sys.argv else 12
MAX_ORE = 45
PASSI_FINO_48 = list(range(0, 46, 3))
PASSI_OLTRE = []
# cartine ORARIE (un passo ogni ora) solo per i tipi che servono col limite neve, solo per queste zone e fino a questo passo
ORARI = ('t2m', 't850', 'zero', 'limneve')
ZONE_ORARIE = ('nord', 'lombardia', 'piemonte')
ORE_ORARIE = 33
ORE_REG = 45            # le cartine delle regioni solo fino a +48 h (per tenere piccolo l'archivio)
TMM_FINESTRE = [24]
M.MODELLO = 'ICON-CH1'
M.FONTE = 'Dati: MeteoSvizzera, modello ICON-CH1 (CC BY, circa 1 km)'
M.RITAGLIO = (5.6, 14.6, 43.0, 47.6)
M.TIPI_INFO['tmax72'] = 'Temperatura massima tra +48 h e +72 h [°C]'
M.TIPI_INFO['tmin72'] = 'Temperatura minima tra +48 h e +72 h [°C]'
TIPI = ['t2m', 't850', 't925', 'vento', 'v850', 'v925', 'raffica', 'zero', 'limneve', 'pioggia', 'p6', 'p24', 'tmax24', 'tmin24', 'tmax48', 'tmin48', 'tmax72', 'tmin72']
VARIABILI = ['T_2M', 'U_10M', 'V_10M', 'VMAX_10M', 'HZEROCL', 'SNOWLMT', 'TOT_PREC']
UA = 'PrendiQuota/1.0 (+https://prendiquota.com; dati aperti MeteoSvizzera, sito non commerciale)'


def jpost(url, corpo):
    rq = urllib.request.Request(url, data=json.dumps(corpo).encode(), headers={'User-Agent': UA, 'Content-Type': 'application/json', 'Accept': 'application/json'})
    for n in range(4):
        try:
            with urllib.request.urlopen(rq, timeout=90) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):
                raise
            err = e
        except Exception as e:  # noqa
            err = e
        time.sleep(2 * (n + 1))
    raise err


def ore_da_orizzonte(s):
    m = re.match(r'P(?:(\d+)D)?T(?:(\d+)H)?(?:(\d+)M)?', s or '')
    if not m:
        return None
    return int(m.group(1) or 0) * 24 + int(m.group(2) or 0) + (1 if int(m.group(3) or 0) >= 60 else 0)


def cerca(run_iso, var):
    """{ore: indirizzo del file} del membro di controllo per una variabile e un run (indirizzi firmati: durano poco)."""
    corpo = {'collections': [COLL], 'forecast:reference_datetime': run_iso, 'forecast:variable': var, 'forecast:perturbed': False, 'limit': 100}
    out = {}
    url = STAC + 'search'
    for _ in range(10):
        r = jpost(url, corpo)
        for it in r.get('features', []):
            h = ore_da_orizzonte(it.get('properties', {}).get('forecast:horizon'))
            if h is None or not it.get('assets'):
                continue
            a = next(iter(it['assets'].values()))
            out[h] = a['href']
        nx = [l for l in r.get('links', []) if l.get('rel') == 'next']
        if not nx:
            break
        if nx[0].get('body'):
            corpo = dict(corpo, **nx[0]['body']) if nx[0].get('merge') else nx[0]['body']
        url = nx[0]['href']
    return out


def trova_run():
    """Ultimo run (formato 2026-12-16T06:00:00Z) con T_2M continuo almeno fino a MIN_ORE; restituisce (run, ore_massime)."""
    ora = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    base = ora - timedelta(hours=ora.hour % 3)
    for k in range(12 if LUNGO else 8):
        cand = base - timedelta(hours=3 * k)
        if LUNGO and cand.hour != 3:
            continue
        run = cand.strftime('%Y-%m-%dT%H:%M:%SZ')
        try:
            h = set(cerca(run, 'T_2M'))
        except Exception as e:  # noqa
            print('  %s non leggibile: %s' % (run, e))
            continue
        mx = -1
        while mx + 1 in h:
            mx += 1
        print('  run %s: T_2M continuo fino a +%d ore (%d file)' % (run, mx, len(h)))
        if mx >= MIN_ORE:
            return run, min(mx, MAX_ORE)
    return None


def scarica(url):
    rq = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(rq, timeout=120) as r:
        return r.read()


# ------------------------------------------------------------ lettura GRIB e griglia
_GR = {}


def _valori(dati):
    import pygrib
    with tempfile.NamedTemporaryFile(suffix='.grib2', delete=False) as f:
        f.write(dati)
        nome = f.name
    try:
        g = pygrib.open(nome)
        m = g[1]
        v = np.ma.filled(m.values, np.nan).astype(np.float64).ravel()
        v[(v >= 9998) | (v <= -9998) | ~np.isfinite(v)] = np.nan
        return v
    finally:
        os.unlink(nome)


def coordinate():
    """Latitudine e longitudine (gradi) di ogni punto della griglia ICON-CH1, dal file delle costanti orizzontali."""
    import pygrib
    c = jpost_get(STAC + 'collections/' + COLL)
    href = None
    for k, a in c.get('assets', {}).items():
        if k.startswith('horizontal_constants'):
            href = a['href']
    if not href:
        raise RuntimeError('file delle costanti orizzontali non trovato nella collezione')
    with tempfile.NamedTemporaryFile(suffix='.grib2', delete=False) as f:
        f.write(scarica(href))
        nome = f.name
    lat = lon = None
    visti = []
    try:
        g = pygrib.open(nome)
        cand = []
        for m in g:
            nomi = []
            for k in ('shortName', 'name', 'parameterName'):
                try:
                    nomi.append(str(m[k]).lower())
                except Exception:  # noqa
                    pass
            v = np.ma.filled(m.values, np.nan).astype(np.float64).ravel()
            if v.size < 1000:
                continue
            visti.append((nomi, v.size, float(np.nanmin(v)), float(np.nanmax(v))))
            cand.append((nomi, v))
        for nomi, v in cand:
            t = ' '.join(nomi)
            if lat is None and ('clat' in t or 'latitude' in t or 'tlat' in t):
                lat = v
            if lon is None and ('clon' in t or 'longitude' in t or 'tlon' in t):
                lon = v
        if lat is None or lon is None:       # ripiego: dai valori
            for nomi, v in cand:
                a, b = float(np.nanmin(v)), float(np.nanmax(v))
                if lat is None and ((38 < a and b < 56) or (0.65 < a and b < 0.98)):
                    lat = v
                elif lon is None and ((-3 < a < 9 and 11 < b < 22) or (-0.05 < a < 0.16 and 0.19 < b < 0.39)):
                    lon = v
    finally:
        os.unlink(nome)
    print('  messaggi delle costanti: %s' % [(n[0], round(a, 3), round(b, 3)) for n, _, a, b in visti])
    if lat is None or lon is None:
        raise RuntimeError('coordinate non trovate; messaggi visti (nomi, punti, min, max): %s' % visti[:12])
    print('  lat prima della conversione: %.4f..%.4f, lon %.4f..%.4f' % (np.nanmin(lat), np.nanmax(lat), np.nanmin(lon), np.nanmax(lon)))
    if np.nanmax(np.abs(lat)) < 3.5:
        lat, lon = np.degrees(lat), np.degrees(lon)
    if np.nanmax(np.abs(lat)) > 60 or np.nanmax(lon) > 60:      # scambiati?
        if 30 < np.nanmin(lon) and np.nanmax(lon) < 56:
            lat, lon = lon, lat
    print('  lat %.3f..%.3f, lon %.3f..%.3f' % (np.nanmin(lat), np.nanmax(lat), np.nanmin(lon), np.nanmax(lon)))
    return lat, lon


def jpost_get(url):
    rq = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/json'})
    with urllib.request.urlopen(rq, timeout=90) as r:
        return json.loads(r.read().decode())


def prepara_griglia():
    if _GR:
        return
    from scipy.spatial import Delaunay, cKDTree
    lat, lon = coordinate()
    a, b, c, d = M.RITAGLIO
    idx = np.where((lon >= a - 0.3) & (lon <= b + 0.3) & (lat >= c - 0.3) & (lat <= d + 0.3))[0]
    print('  griglia ICON-CH1: %d punti totali, %d nella zona' % (lat.size, idx.size))
    if idx.size < 5000:
        raise RuntimeError('troppo pochi punti della griglia nella zona (%d)' % idx.size)
    pts = np.column_stack([lon[idx], lat[idx]])
    glat = np.arange(c, d + 1e-9, M.PASSO_GR)
    glon = np.arange(a, b + 1e-9, M.PASSO_GR)
    GX, GY = np.meshgrid(glon, glat)
    dist, _ = cKDTree(pts).query(np.column_stack([GX.ravel(), GY.ravel()]))
    _GR.update(idx=idx, tri=Delaunay(pts), glat=glat, glon=glon, GX=GX, GY=GY, n=lat.size, fuori=(dist > 0.08).reshape(GX.shape))


def campo(dati):
    return campo_v(_valori(dati))


def campo_v(v):
    """Porta un vettore di valori (uno per ogni punto della griglia ICON) sulla griglia regolare; i buchi si riempiono per interpolazione."""
    from scipy.interpolate import LinearNDInterpolator
    G = _GR
    if v.size != G['n']:
        raise RuntimeError('numero di punti inatteso: %d invece di %d' % (v.size, G['n']))
    vz = v[G['idx']]
    ok = np.isfinite(vz)
    if ok.all():
        f = LinearNDInterpolator(G['tri'], vz, fill_value=np.nan)
    else:
        from scipy.spatial import Delaunay
        pts = G['tri'].points[ok]
        f = LinearNDInterpolator(Delaunay(pts), vz[ok], fill_value=np.nan)
    z = f(G['GX'], G['GY']).astype(np.float32)
    z[G['fuori']] = np.nan
    return z


# ------------------------------------------------------------ temperatura a 850 hPa (dai livelli del modello)
LIV_MIN = 30      # si leggono solo i livelli bassi (numero >= 30 su 80): bastano per arrivare a 850 hPa


def _livelli(dati):
    """{numero livello: valori nei punti della zona} per i livelli del modello (strati verticali) con numero >= LIV_MIN."""
    import pygrib
    G = _GR
    with tempfile.NamedTemporaryFile(suffix='.grib2', delete=False) as f:
        f.write(dati)
        nome = f.name
    out = {}
    try:
        g = pygrib.open(nome)
        for m in g:
            try:
                lev = int(m.level)
                if 'generalvertical' not in str(m.typeOfLevel).lower() or lev < LIV_MIN:
                    continue
            except Exception:  # noqa
                continue
            v = np.ma.filled(m.values, np.nan).astype(np.float32).ravel()
            if v.size != G['n']:
                raise RuntimeError('numero di punti inatteso nei livelli: %d' % v.size)
            out[lev] = v[G['idx']]
    finally:
        os.unlink(nome)
    return out


def a_pressione(F, P, ptarget):
    """Campo F (dict livello -> valori) portato alla pressione ptarget (Pa) per interpolazione in log(pressione) tra i due livelli del modello
    che la racchiudono. Dove la superficie e' sopra quella pressione: nan (poi riempito per interpolazione tra i punti vicini)."""
    levs = sorted(set(F) & set(P))
    if len(levs) < 5:
        raise RuntimeError('troppi pochi livelli (%d)' % len(levs))
    Fm = np.stack([F[l] for l in levs]).astype(np.float64)
    Pm = np.stack([P[l] for l in levs]).astype(np.float64)
    if np.nanmean(Pm) < 5000:      # ettopascal -> pascal
        Pm = Pm * 100.0
    sopra = Pm >= ptarget
    primo = np.argmax(sopra, axis=0)
    ok = sopra.any(axis=0) & (primo > 0)
    j = np.arange(Fm.shape[1])
    k1 = primo
    k0 = np.clip(primo - 1, 0, None)
    lp0, lp1 = np.log(Pm[k0, j]), np.log(Pm[k1, j])
    w = (np.log(ptarget) - lp0) / np.where(lp1 - lp0 == 0, np.nan, lp1 - lp0)
    out = Fm[k0, j] + w * (Fm[k1, j] - Fm[k0, j])
    out[~ok] = np.nan
    return out


def t850_da_livelli(T, P):
    """Temperatura (K) a 850 hPa dai livelli del modello (usata anche nei collaudi)."""
    t = a_pressione(T, P, 85000.0)
    if not (200 < np.nanmean(t) < 330):
        raise RuntimeError('temperatura dei livelli non plausibile: %s' % np.nanmean(t))
    return t


def _vettore(t):
    v = np.full(_GR['n'], np.nan, dtype=np.float32)
    v[_GR['idx']] = t
    return v


def _t850_ora(c):
    """Per un'ora: scarica T, P, U, V a tutti i livelli e ricava T a 850 e 925 hPa e vento a 850 e 925 hPa."""
    run, h, url = c      # url: {'T':..., 'P':..., 'U':..., 'V':...}
    err = None
    for n in range(4):
        try:
            liv = {}
            for var in ('P', 'T', 'U', 'V'):
                try:
                    dati = scarica(url[var])
                except urllib.error.HTTPError as e:
                    if e.code in (401, 403):      # indirizzo scaduto: ne chiedo uno nuovo
                        url[var] = cerca(run, var)[h]
                        dati = scarica(url[var])
                    else:
                        raise
                liv[var] = _livelli(dati)
                del dati
            res = {}
            res['t850'] = campo_v(_vettore(t850_da_livelli(liv['T'], liv['P'])))
            res['t925'] = campo_v(_vettore(a_pressione(liv['T'], liv['P'], 92500.0)))
            for lv, pp in (('850', 85000.0), ('925', 92500.0)):
                u = a_pressione(liv['U'], liv['P'], pp)
                v = a_pressione(liv['V'], liv['P'], pp)
                res['v' + lv] = campo_v(_vettore(np.hypot(u, v) * 3.6))
                # componenti grezze (griglia regolare), per le linee di flusso stile Windy
                res['v' + lv + '_u'] = campo_v(_vettore(u))
                res['v' + lv + '_v'] = campo_v(_vettore(v))
            return h, res, None
        except Exception as e:  # noqa
            err = e
            time.sleep(3)
    return h, None, 'livelli di pressione +%d: %s' % (h, err)


def calcola_t850(run, passi):
    """{tipo: {ora: campo 2D}} per t850, t925, v850, v925 (T in K, vento in km/h)."""
    ind = {var: cerca(run, var) for var in ('T', 'P', 'U', 'V')}
    compiti = [(run, h, {var: ind[var][h] for var in ind}) for h in passi if all(h in ind[var] for var in ind)]
    print('livelli di pressione: %d ore da calcolare (file T, P, U, V a tutti i livelli)' % len(compiti))
    import multiprocessing as mp
    out = {'t850': {}, 't925': {}, 'v850': {}, 'v925': {}, 'v850_u': {}, 'v850_v': {}, 'v925_u': {}, 'v925_v': {}}
    with mp.get_context('fork').Pool(3) as pool:
        for h, res, err in pool.imap_unordered(_t850_ora, compiti):
            if err:
                print('  AVVISO:', err)
            else:
                for k, z in res.items():
                    out[k][h] = z
    return out


# ------------------------------------------------------------ lavoro
def _scarica_uno(compito):
    run, var, h, url = compito
    for t in range(4):
        try:
            return (var, h, campo(scarica(url)), None)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):          # indirizzo scaduto: ne chiedo uno nuovo
                try:
                    url = cerca(run, var)[h]
                except Exception:  # noqa
                    pass
            err = e
        except Exception as e:  # noqa
            err = e
        time.sleep(3)
    return (var, h, None, '%s +%d: %s' % (var, h, err))


# ------------------------------------------------------------ cartine "a livelli di pressione" (950 e 850 hPa): stessa grafica di t850 e vento
ALIAS = {'t925': 't850', 'v850': 'vento', 'v925': 'vento'}
TITOLI = {'t925': 'Temperatura a 925 hPa [°C]', 'v850': 'Vento a 850 hPa [km/h]', 'v925': 'Vento a 925 hPa [km/h]'}
for _k, _t in TITOLI.items():
    M.TIPI_INFO[_k] = _t


def disegna_tipo(tipo, passo, run_dt, lat, lon, v, confini, terr, extra, uscita, reg, uv=None):
    """Disegna una cartina; i tipi di ALIAS usano la scala dei colori di un tipo gia' esistente e poi il file prende il nome giusto."""
    base = ALIAS.get(tipo)
    if not base:
        return M.disegna(tipo, passo, run_dt, lat, lon, v, confini, terr, extra, uscita, reg, uv=uv)
    vecchio = M.TIPI_INFO[base]
    tmp = os.path.join(uscita, '_tmp_%s_%s_%s' % (tipo, reg, passo))
    os.makedirs(tmp, exist_ok=True)
    try:
        M.TIPI_INFO[base] = TITOLI[tipo]
        nome = M.disegna(base, passo, run_dt, lat, lon, v, confini, terr, extra, tmp, reg, uv=uv)
    finally:
        M.TIPI_INFO[base] = vecchio
    nuovo = tipo + nome[len(base):]
    for a, b in ((nome, nuovo), (M.nome_n(nome), M.nome_n(nuovo))):
        if os.path.exists(os.path.join(tmp, a)):
            os.replace(os.path.join(tmp, a), os.path.join(uscita, b))
    try:
        os.rmdir(tmp)
    except OSError:
        pass
    return nuovo



def _disegna(compito):
    tipo, passo, reg = compito
    run_dt, campi, campi_uv, confini, terr, extra, uscita = _CTX
    try:
        v = campi[tipo][passo]
        uv = campi_uv.get(tipo, {}).get(passo)
        nome = disegna_tipo(tipo, passo, run_dt, G_LAT, G_LON, v, confini, terr, extra, uscita, reg, uv=uv)
        return {'tipo': tipo, 'reg': reg, 'passo': passo, 'file': nome}, None
    except Exception as e:  # noqa
        import traceback
        return None, '%s %s +%d: %s\n%s' % (tipo, reg, passo, e, traceback.format_exc()[-500:])


def main():
    uscita = os.path.join(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith('--') else 'uscita-icch1', 'icch1lungo' if LUNGO else 'icch1')
    forza = '--forza' in sys.argv
    t0 = time.time()
    r = trova_run()
    if not r:
        print('Nessun run ICON-CH1 con file fino a +%d ore trovato.' % MIN_ORE)
        if LUNGO:   # il run delle 03Z puo' non essere ancora completo: niente di grave, si riprova al prossimo giro
            os.makedirs(os.path.dirname(uscita), exist_ok=True)
            open(os.path.join(os.path.dirname(uscita), 'NIENTE'), 'w').write('1')
            sys.exit(0)
        sys.exit(1)
    run, ore = r
    print('run scelto:', run, '· ore disponibili:', ore)
    run_dt = datetime.strptime(run, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    run_k = run_dt.strftime('%Y%m%d%H')
    if not forza:
        try:
            prec = json.loads(M.http(RAW_META, binario=False, tentativi=1))
            if prec.get('run') == run_k and int(prec.get('ore', 0) or 0) >= ore:
                print("gia' pubblicato (fino a +%d ore): non faccio niente" % int(prec.get('ore', 0) or 0))
                os.makedirs(os.path.dirname(uscita), exist_ok=True)
                open(os.path.join(os.path.dirname(uscita), 'NIENTE'), 'w').write('1')
                sys.exit(0)
        except SystemExit:
            raise
        except Exception:
            pass
    passi = [p for p in PASSI_FINO_48 + PASSI_OLTRE if p <= ore]
    finestre = [w for w in TMM_FINESTRE if w <= ore]
    passi_h = list(range(0, min(ore, ORE_ORARIE) + 1))
    passi_o = sorted(set(passi) | set(passi_h))      # passi dei tipi orari
    ore_t2m = sorted(set(passi_o) | {h for w in finestre for h in range(w - 23, w + 1)})
    ore_pr = sorted(set(passi))
    prepara_griglia()
    # indirizzi
    indirizzi = {}
    for var in VARIABILI:
        indirizzi[var] = cerca(run, var)
        print('  %s: %d file' % (var, len(indirizzi[var])))
    compiti = []
    for var in VARIABILI:
        wanted = ore_t2m if var == 'T_2M' else (ore_pr if var == 'TOT_PREC' else [p for p in (passi_o if var in ('HZEROCL', 'SNOWLMT') else passi) if not (p == 0 and var in ('VMAX_10M',))])
        for h in wanted:
            if h in indirizzi[var]:
                compiti.append((run, var, h, indirizzi[var][h]))
    print('file da leggere: %d' % len(compiti))
    import multiprocessing as mp
    dati = {v: {} for v in VARIABILI}
    errori = []
    n_proc = max(1, min(6, (os.cpu_count() or 1) * 2))
    with mp.get_context('fork').Pool(n_proc) as pool:
        for var, h, z, err in pool.imap_unordered(_scarica_uno, compiti, chunksize=2):
            if err:
                errori.append(err)
            else:
                dati[var][h] = z
    print('letti in %.0f s, errori: %d' % (time.time() - t0, len(errori)))
    for e in errori[:10]:
        print('  AVVISO:', e)
    try:
        t850 = calcola_t850(run, [p for p in passi_o])
    except Exception as e:  # noqa
        print('  AVVISO: T850 non calcolata: %s' % e)
        t850 = {}
    campi = {}
    t2 = dati['T_2M']
    if not t2:
        raise RuntimeError('nessun campo T_2M letto')
    m_ = float(np.nanmean(next(iter(t2.values()))))
    if not (200 < m_ < 330):
        raise RuntimeError('temperatura non plausibile: %s' % m_)
    campi['t2m'] = {p: t2[p] for p in passi_o if p in t2}
    campi_uv = {}   # componenti u/v grezze (non la sola intensita'), per le linee di flusso stile Windy
    for k, d in t850.items():
        if k.endswith('_u') or k.endswith('_v'):
            continue   # le componenti si appaiano sotto, solo per i k gia' confermati plausibili
        if k not in ORARI:
            d = {p: z for p, z in d.items() if p in passi}
        ok_ = {p: z for p, z in d.items() if np.isfinite(z).any() and ((200 < float(np.nanmean(z)) < 330) if k[0] == 't' else (0 <= float(np.nanmean(z)) < 250))}
        if ok_:
            campi[k] = ok_
            if k in ('v850', 'v925'):
                du, dv = t850.get(k + '_u', {}), t850.get(k + '_v', {})
                campi_uv[k] = {p: (du[p], dv[p]) for p in ok_ if p in du and p in dv}
    u, v_ = dati['U_10M'], dati['V_10M']
    campi['vento'] = {p: np.hypot(u[p], v_[p]) * 3.6 for p in passi if p in u and p in v_}
    campi_uv['vento'] = {p: (u[p], v_[p]) for p in passi if p in u and p in v_}
    campi['raffica'] = {p: dati['VMAX_10M'][p] * 3.6 for p in passi if p in dati['VMAX_10M'] and p > 0}
    campi['zero'] = {p: dati['HZEROCL'][p] for p in passi_o if p in dati['HZEROCL']}
    campi['limneve'] = {p: dati['SNOWLMT'][p] for p in passi_o if p in dati['SNOWLMT']}
    pr = dati['TOT_PREC']
    campi['pioggia'] = {p: np.nan_to_num(pr[p]) for p in passi if p in pr and p > 0}
    campi['p6'], campi['p24'] = {}, {}
    for tipo, dh in (('p6', 6), ('p24', 24)):
        for p in passi:
            if p >= dh and p in pr and (p - dh == 0 or (p - dh) in pr):
                a = np.nan_to_num(pr[p])
                b = 0 if p - dh == 0 else np.nan_to_num(pr[p - dh])
                campi[tipo][p] = np.clip(a - b, 0, None)
    for w in finestre:
        hh = [h for h in range(w - 23, w + 1) if h in t2]
        if len(hh) < 24:
            print('  AVVISO: finestra %d h incompleta (%d ore su 24)' % (w, len(hh)))
            continue
        pila = np.stack([t2[h] for h in hh])
        campi['tmax%d' % w] = {w: np.nanmax(pila, axis=0)}
        campi['tmin%d' % w] = {w: np.nanmin(pila, axis=0)}
    for tipo in ('pioggia', 'p6', 'p24'):
        for p, z in campi[tipo].items():
            if np.nanmax(z) > 1500:
                raise RuntimeError('%s non plausibile a +%d (max %s)' % (tipo, p, np.nanmax(z)))
    confini = M.carica_confini()
    terr = M.carica_terreno()
    extra = M.carica_extra()
    globals()['_CTX'] = (run_dt, campi, campi_uv, confini, terr, extra, uscita)
    globals()['G_LAT'], globals()['G_LON'] = _GR['glat'], _GR['glon']
    lavori = []
    for tipo, d in campi.items():
        for p in sorted(d):
            for reg in M.REGIONI:
                if tipo in ORARI and reg in ZONE_ORARIE and p <= ORE_ORARIE:
                    lavori.append((tipo, p, reg))
                    continue
                if reg != 'nord' and (p > ORE_REG or ((run_dt.hour + p) % M.STEP_REG != 0 and p != ORE_REG)):
                    continue
                lavori.append((tipo, p, reg))
    print('cartine da disegnare: %d' % len(lavori))
    imm = []
    with mp.get_context('fork').Pool(max(1, min(4, os.cpu_count() or 1))) as pool:
        for ris, err in pool.imap_unordered(_disegna, lavori):
            if err:
                errori.append(err)
                print('  AVVISO:', err)
            else:
                imm.append(ris)
    presenti = {x['tipo'] for x in imm}
    if 't2m' not in presenti or 'pioggia' not in presenti:
        raise RuntimeError('cartine fondamentali mancanti (presenti: %s)' % sorted(presenti))
    imm.sort(key=lambda x: (x['tipo'], x['reg'], x['passo']))
    meta = {'modello': 'ICON-CH1', 'ore': ore, 'run': run_k, 'runMs': int(run_dt.timestamp() * 1000),
            'aggiornato': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ'),
            'regioni': [{'k': k, 'nome': v[0]} for k, v in M.REGIONI.items()],
            'tipi': [{'k': k, 'nome': M.TIPI_INFO[k]} for k in TIPI if k in presenti],
            'immagini': imm}
    os.makedirs(uscita, exist_ok=True)
    json.dump(meta, open(os.path.join(uscita, 'meta.json'), 'w'), ensure_ascii=False)
    print('fatto: %d immagini in %.0f s' % (len(imm), time.time() - t0))


if __name__ == '__main__':
    main()
