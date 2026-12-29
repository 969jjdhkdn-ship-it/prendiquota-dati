#!/usr/bin/env python3
"""Prendi Quota - cartine del modello ICON-CH2 (MeteoSvizzera, dati aperti CC BY, griglia di circa 2 km) per il Nord Italia e le regioni.

Usa le funzioni di disegno di mappe_icond2.py (deve stare nella stessa cartella).
Dati: MeteoSvizzera (Ufficio federale di meteorologia e climatologia), dati aperti OGD, collezione STAC
ch.meteoschweiz.ogd-forecasting-icon-ch2 su data.geo.admin.ch. Si usa il membro di controllo (ctrl) del sistema ICON-CH2-EPS.
Uso:  python mappe_icch2.py [cartella_uscita] [--forza]
"""
import json, os, re, sys, tempfile, time, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

import numpy as np

import mappe_icond2 as M

STAC = 'https://data.geo.admin.ch/api/stac/v1/'
COLL = 'ch.meteoschweiz.ogd-forecasting-icon-ch2'
RAW_META = 'https://raw.githubusercontent.com/969jjdhkdn-ship-it/prendiquota-dati/dati-icch2/icch2/meta.json'
MIN_ORE = 24
MAX_ORE = 120
PASSI_FINO_48 = list(range(0, 49, 3))
PASSI_OLTRE = list(range(54, 121, 6))
ORE_REG = 48            # le cartine delle regioni solo fino a +48 h (per tenere piccolo l'archivio)
ORE_REG_ESTESE = {'lombardia': 120, 'piemonte': 120}  # queste regioni arrivano fino a +120 h come il Nord Italia
TMM_FINESTRE = [24, 48, 72]
M.MODELLO = 'ICON-CH2'
M.FONTE = 'Dati: MeteoSvizzera, modello ICON-CH2 (CC BY, circa 2 km)'
M.RITAGLIO = (5.6, 14.6, 43.0, 47.6)
M.TIPI_INFO['tmax72'] = 'Temperatura massima tra +48 h e +72 h [°C]'
M.TIPI_INFO['tmin72'] = 'Temperatura minima tra +48 h e +72 h [°C]'
TIPI = ['t2m', 'vento', 'raffica', 'zero', 'limneve', 'pioggia', 'p6', 'p24', 'neve', 'tmax24', 'tmin24', 'tmax48', 'tmin48', 'tmax72', 'tmin72']
# SNOW_GSP: neve accumulata su suolo orografico/a grande scala. ICON-CH2 e' a risoluzione
# convettiva (niente schema di convezione), quindi a differenza di ICON-2I/ICON-D2 non esiste
# una componente SNOW_CON separata da sommare: SNOW_GSP da sola e' gia' la neve totale.
VARIABILI = ['T_2M', 'U_10M', 'V_10M', 'VMAX_10M', 'HZEROCL', 'SNOWLMT', 'TOT_PREC', 'SNOW_GSP']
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
    base = ora - timedelta(hours=ora.hour % 6)
    for k in range(6):
        run = (base - timedelta(hours=6 * k)).strftime('%Y-%m-%dT%H:%M:%SZ')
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
    """Latitudine e longitudine (gradi) di ogni punto della griglia ICON-CH2, dal file delle costanti orizzontali."""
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
    print('  griglia ICON-CH2: %d punti totali, %d nella zona' % (lat.size, idx.size))
    if idx.size < 5000:
        raise RuntimeError('troppo pochi punti della griglia nella zona (%d)' % idx.size)
    pts = np.column_stack([lon[idx], lat[idx]])
    glat = np.arange(c, d + 1e-9, M.PASSO_GR)
    glon = np.arange(a, b + 1e-9, M.PASSO_GR)
    GX, GY = np.meshgrid(glon, glat)
    dist, _ = cKDTree(pts).query(np.column_stack([GX.ravel(), GY.ravel()]))
    _GR.update(idx=idx, tri=Delaunay(pts), glat=glat, glon=glon, GX=GX, GY=GY, n=lat.size, fuori=(dist > 0.08).reshape(GX.shape))


def campo(dati):
    from scipy.interpolate import LinearNDInterpolator
    G = _GR
    v = _valori(dati)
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


def _disegna(compito):
    tipo, passo, reg = compito
    run_dt, campi, confini, terr, extra, uscita = _CTX
    try:
        v = campi[tipo][passo]
        nome = M.disegna(tipo, passo, run_dt, G_LAT, G_LON, v, confini, terr, extra, uscita, reg)
        return {'tipo': tipo, 'reg': reg, 'passo': passo, 'file': nome}, None
    except Exception as e:  # noqa
        import traceback
        return None, '%s %s +%d: %s\n%s' % (tipo, reg, passo, e, traceback.format_exc()[-500:])


def main():
    uscita = os.path.join(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith('--') else 'uscita-icch2', 'icch2')
    forza = '--forza' in sys.argv
    t0 = time.time()
    r = trova_run()
    if not r:
        print('Nessun run ICON-CH2 con file fino a +%d ore trovato.' % MIN_ORE)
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
    ore_t2m = sorted(set(passi) | {h for w in finestre for h in range(w - 23, w + 1)})
    ore_pr = sorted(set(passi))
    prepara_griglia()
    # indirizzi
    indirizzi = {}
    for var in VARIABILI:
        indirizzi[var] = cerca(run, var)
        print('  %s: %d file' % (var, len(indirizzi[var])))
    compiti = []
    for var in VARIABILI:
        wanted = ore_t2m if var == 'T_2M' else (ore_pr if var in ('TOT_PREC', 'SNOW_GSP') else [p for p in passi if not (p == 0 and var in ('VMAX_10M',))])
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
    campi = {}
    t2 = dati['T_2M']
    if not t2:
        raise RuntimeError('nessun campo T_2M letto')
    m_ = float(np.nanmean(next(iter(t2.values()))))
    if not (200 < m_ < 330):
        raise RuntimeError('temperatura non plausibile: %s' % m_)
    campi['t2m'] = {p: t2[p] for p in passi if p in t2}
    u, v_ = dati['U_10M'], dati['V_10M']
    campi['vento'] = {p: np.hypot(u[p], v_[p]) * 3.6 for p in passi if p in u and p in v_}
    campi['raffica'] = {p: dati['VMAX_10M'][p] * 3.6 for p in passi if p in dati['VMAX_10M'] and p > 0}
    campi['zero'] = {p: dati['HZEROCL'][p] for p in passi if p in dati['HZEROCL']}
    campi['limneve'] = {p: dati['SNOWLMT'][p] for p in passi if p in dati['SNOWLMT']}
    pr = dati['TOT_PREC']
    campi['pioggia'] = {p: np.nan_to_num(pr[p]) for p in passi if p in pr and p > 0}
    campi['p6'], campi['p24'] = {}, {}
    for tipo, dh in (('p6', 6), ('p24', 24)):
        for p in passi:
            if p >= dh and p in pr and (p - dh == 0 or (p - dh) in pr):
                a = np.nan_to_num(pr[p])
                b = 0 if p - dh == 0 else np.nan_to_num(pr[p - dh])
                campi[tipo][p] = np.clip(a - b, 0, None)
    neve_src = dati.get('SNOW_GSP', {})
    if neve_src:
        campi['neve'] = {p: np.nan_to_num(neve_src[p]) for p in passi if p in neve_src and p > 0}
    for w in finestre:
        hh = [h for h in range(w - 23, w + 1) if h in t2]
        if len(hh) < 24:
            print('  AVVISO: finestra %d h incompleta (%d ore su 24)' % (w, len(hh)))
            continue
        pila = np.stack([t2[h] for h in hh])
        campi['tmax%d' % w] = {w: np.nanmax(pila, axis=0)}
        campi['tmin%d' % w] = {w: np.nanmin(pila, axis=0)}
    for tipo in [t for t in ('pioggia', 'p6', 'p24', 'neve') if t in campi]:
        for p, z in campi[tipo].items():
            if np.nanmax(z) > 1500:
                raise RuntimeError('%s non plausibile a +%d (max %s)' % (tipo, p, np.nanmax(z)))
    confini = M.carica_confini()
    terr = M.carica_terreno()
    extra = M.carica_extra()
    globals()['_CTX'] = (run_dt, campi, confini, terr, extra, uscita)
    globals()['G_LAT'], globals()['G_LON'] = _GR['glat'], _GR['glon']
    lavori = []
    for tipo, d in campi.items():
        for p in sorted(d):
            for reg in M.REGIONI:
                if reg == 'nord':
                    lavori.append((tipo, p, reg))
                    continue
                limite = ORE_REG_ESTESE.get(reg, ORE_REG)
                if p > limite or ((run_dt.hour + p) % M.STEP_REG != 0 and p != limite):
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
    meta = {'modello': 'ICON-CH2', 'ore': ore, 'run': run_k, 'runMs': int(run_dt.timestamp() * 1000),
            'aggiornato': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ'),
            'regioni': [{'k': k, 'nome': v[0]} for k, v in M.REGIONI.items()],
            'tipi': [{'k': k, 'nome': M.TIPI_INFO[k]} for k in TIPI if k in presenti],
            'immagini': imm}
    os.makedirs(uscita, exist_ok=True)
    json.dump(meta, open(os.path.join(uscita, 'meta.json'), 'w'), ensure_ascii=False)
    print('fatto: %d immagini in %.0f s' % (len(imm), time.time() - t0))


if __name__ == '__main__':
    main()
