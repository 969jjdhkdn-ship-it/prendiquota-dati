#!/usr/bin/env python3
"""Prendi Quota - pioggia oraria prevista da ICON-D2 (DWD) e AROME (Météo-France) su una griglia di circa 2 km sul Nord Italia.

Scrive precipitazioni.bin.gz per la mappa interattiva della pagina Precipitazioni.
Formato (dopo la decompressione gzip):
  4 byte  = lunghezza L dell'intestazione JSON (intero senza segno, little-endian)
  L byte  = intestazione JSON (UTF-8) riempita con spazi fino a una lunghezza pari
  poi, per ogni modello elencato in "ordine": nI*nJ*n numeri interi a 16 bit (little-endian) =
  decimi di millimetro caduti in ogni ora, un punto dopo l'altro (indice = punto*n + ora); -1 = dato mancante.
Dati aperti: DWD (ICON-D2) e Météo-France (AROME, Licence Ouverte 2.0).
Richiede mappe_icond2.py e mappe_arome.py nella stessa cartella.
"""
import gzip, json, os, struct, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta

import numpy as np

import mappe_icond2 as M
import mappe_arome as A

USCITA = 'precipitazioni.bin.gz'
LA0, LO0, ST, NI, NJ = 43.5, 6.5, 0.02, 186, 376     # 43,5..47,2 N  ·  6,5..14,0 E
ORE = 48
MIN_ORE_ICON = 30


def griglia_comune():
    return LA0 + ST * np.arange(NI), LO0 + ST * np.arange(NJ)


# ------------------------------------------------------------------ ICON-D2
def trova_run_icon():
    """Ultimo run di TOT_PREC con tutte le ore da 1 a MIN_ORE_ICON; restituisce (run 'AAAAMMGGHH', url cartella, ore massime)."""
    runs = M.run_elenco(M.DIR_PREC)
    for run in sorted(runs, reverse=True)[:6]:
        try:
            f = set(M.elenco(runs[run]))
        except Exception as e:  # noqa
            print('  ICON-D2 %s non leggibile: %s' % (run, e))
            continue
        mx = 0
        while M.nome_passo(mx + 1) in f and mx < 48:
            mx += 1
        print('  ICON-D2 run %s: ore consecutive fino a +%d' % (run, mx))
        if mx >= MIN_ORE_ICON:
            return run, runs[run], mx
    return None


def campo_icon(base, h):
    """Pioggia accumulata dall'inizio del run all'ora h, sulla griglia comune (mm)."""
    if h <= 0:
        return np.zeros((NI, NJ), dtype=np.float32)
    la, lo, v = M.leggi_grib(base + M.nome_passo(h))
    i0 = int(round((LA0 - la[0]) / M.PASSO_GR)); j0 = int(round((LO0 - lo[0]) / M.PASSO_GR))
    return v[i0:i0 + NI, j0:j0 + NJ].astype(np.float32)


# ------------------------------------------------------------------ AROME
def campo_arome(run, h):
    from scipy.ndimage import uniform_filter
    from scipy.interpolate import RegularGridInterpolator
    if h <= 0:
        return np.zeros((NI, NJ), dtype=np.float32)
    la, lo, c = A.leggi_campi(A.url_file(run, 'SP2', h), ['pr', 'ns', 'gr'])
    if 'pr' not in c:
        raise RuntimeError('AROME +%d: nessuna precipitazione nel file' % h)
    tot = np.nan_to_num(c['pr']) + np.nan_to_num(c.get('ns', 0)) + np.nan_to_num(c.get('gr', 0))
    tot = uniform_filter(tot.astype(np.float32), size=2, mode='nearest')
    glat, glon = griglia_comune()
    f = RegularGridInterpolator((la, lo), tot, bounds_error=False, fill_value=np.nan)
    LA, LO = np.meshgrid(glat, glon, indexing='ij')
    return f(np.c_[LA.ravel(), LO.ravel()]).reshape(NI, NJ).astype(np.float32)


# ------------------------------------------------------------------ comune
def serie_oraria(nome, run_dt, hmax, t0, n, leggi):
    """Ritorna un array int16 [NI*NJ, n] con i decimi di mm orari; -1 dove il modello non ha dati."""
    out = np.full((NI * NJ, n), -1, dtype=np.int16)
    h_ini = int((t0 - run_dt).total_seconds() // 3600)          # ora di previsione della prima ora richiesta
    ore = [h for h in range(max(1, h_ini), min(hmax, h_ini + n - 1) + 1)]
    if not ore:
        print('  %s: nessuna ora utile' % nome)
        return None
    da_leggere = sorted(set(ore) | {h - 1 for h in ore})
    campi, errori = {}, []

    def uno(h):
        for t in range(3):
            try:
                return h, leggi(h)
            except Exception as e:  # noqa
                err = e
                time.sleep(3)
        return h, err
    with ThreadPoolExecutor(4) as ex:
        for h, r in ex.map(uno, da_leggere):
            if isinstance(r, Exception):
                errori.append('+%d: %s' % (h, r))
            else:
                campi[h] = r
    for e in errori[:5]:
        print('  AVVISO %s %s' % (nome, e))
    buoni = 0
    for h in ore:
        if h in campi and (h - 1) in campi:
            d = campi[h] - campi[h - 1]
            d = np.clip(d, 0, None)
            m = np.isnan(d)
            q = np.clip(np.rint(d * 10), 0, 30000).astype(np.int16)
            q[m] = -1
            k = h - h_ini
            out[:, k] = q.reshape(-1)
            buoni += 1
    print('  %s: %d ore su %d' % (nome, buoni, len(ore)))
    return out if buoni >= max(6, len(ore) // 2) else None


def main():
    t_ini = time.time()
    adesso = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    t0 = adesso
    n = ORE
    modelli, dati = {}, {}
    # ICON-D2
    try:
        r = trova_run_icon()
        if r:
            run, base, hmax = r
            run_dt = datetime.strptime(run, '%Y%m%d%H').replace(tzinfo=timezone.utc)
            M.prepara_griglia()
            s = serie_oraria('ICON-D2', run_dt, hmax, t0, n, lambda h: campo_icon(base, h))
            if s is not None:
                dati['icon'] = s
                modelli['icon'] = run
    except Exception as e:  # noqa
        import traceback
        print('ICON-D2 non riuscito: %s\n%s' % (e, traceback.format_exc()[-600:]))
    # AROME
    try:
        r = A.trova_run()
        if r:
            run, ore_ar = r
            run_dt = datetime.strptime(run, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
            s = serie_oraria('AROME', run_dt, ore_ar, t0, n, lambda h: campo_arome(run, h))
            if s is not None:
                dati['arome'] = s
                modelli['arome'] = run
    except Exception as e:  # noqa
        import traceback
        print('AROME non riuscito: %s\n%s' % (e, traceback.format_exc()[-600:]))
    if not dati:
        print('nessun dato prodotto')
        sys.exit(2)
    ordine = [k for k in ('icon', 'arome') if k in dati]
    testa = {'emesso': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ'), 't0': t0.strftime('%Y-%m-%dT%H:00Z'), 'n': n,
             'la0': LA0, 'lo0': LO0, 'st': ST, 'nI': NI, 'nJ': NJ, 'ordine': ordine, 'run': modelli}
    tb = json.dumps(testa, separators=(',', ':')).encode('utf-8')
    if len(tb) % 2:
        tb += b' '
    with gzip.open(USCITA, 'wb', compresslevel=9) as f:
        f.write(struct.pack('<I', len(tb)))
        f.write(tb)
        for k in ordine:
            f.write(dati[k].astype('<i2').tobytes())
    print('scritto %s: %.2f MB, modelli %s, %d ore da %s, %.0f s' % (USCITA, os.path.getsize(USCITA) / 1e6, ordine, n, testa['t0'], time.time() - t_ini))


if __name__ == '__main__':
    main()
