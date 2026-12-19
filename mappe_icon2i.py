#!/usr/bin/env python3
"""Prendi Quota - cartine del modello ICON-2I (ItaliaMeteo / ARPAE, dati aperti CC BY, circa 2,2 km) per il Nord Italia e le regioni.

Usa le funzioni di disegno di mappe_icond2.py (deve stare nella stessa cartella).
Dati: Agenzia ItaliaMeteo, piattaforma MeteoHub, dataset "ICON-2I surface and pressure levels" (accesso libero, senza registrazione):
https://meteohub.agenziaitaliameteo.it/nwp/ICON-2I_SURFACE_PRESSURE_LEVELS/<AAAAMMGGHH>/<VARIABILE>/ (un file GRIB per variabile con tutte le ore).
Il modello gira alle 00 e alle 12 UTC, previsioni fino a +72 ore, griglia regolare 0,025 x 0,02 gradi.
Uso:  python mappe_icon2i.py [cartella_uscita] [--forza]
"""
import json, os, re, sys, tempfile, time, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

import numpy as np

import mappe_icond2 as M

BASE = 'https://meteohub.agenziaitaliameteo.it/nwp/ICON-2I_SURFACE_PRESSURE_LEVELS/'
RAW_META = 'https://raw.githubusercontent.com/969jjdhkdn-ship-it/prendiquota-dati/dati-icon2i/icon2i/meta.json'
UA = 'PrendiQuota/1.0 (+https://prendiquota.com; dati aperti ItaliaMeteo, sito non commerciale)'
MAX_ORE = 72
PASSI = list(range(0, 49, 3)) + list(range(54, 73, 6))
ORE_REG = 48
M.MODELLO = 'ICON-2I'
M.FONTE = 'Dati aperti: ItaliaMeteo (MeteoHub), modello ICON-2I (CC BY, circa 2,2 km)'
M.RITAGLIO = (5.6, 14.6, 43.0, 47.6)
M.TIPI_INFO['tmax72'] = 'Temperatura massima tra +48 h e +72 h [°C]'
M.TIPI_INFO['tmin72'] = 'Temperatura minima tra +48 h e +72 h [°C]'
TIPI = ['t2m', 't850', 'vento', 'raffica', 'zero', 'limneve', 'pioggia', 'p6', 'p24', 'neve', 'tmax24', 'tmin24', 'tmax48', 'tmin48', 'tmax72', 'tmin72']
OPZIONALI = ['HZEROCL', 'SNOWLMT', 'VMAX_10M', 'SNOW_GSP', 'SNOW_CON', 'T']    # se mancano, le relative cartine non si disegnano
VARIABILI = ['T_2M', 'U_10M', 'V_10M', 'TOT_PREC']


def get(url, binario=False, tentativi=4):
    err = None
    for n in range(tentativi):
        try:
            rq = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(rq, timeout=90) as r:
                d = r.read()
            return d if binario else d.decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                raise
            err = e
        except Exception as e:  # noqa
            err = e
        time.sleep(2 * (n + 1))
    raise err


def elenco(url):
    from urllib.parse import unquote
    h = get(url)
    out = []
    for n in re.findall(r'href="([^"?#]+)"', h):
        n = unquote(n).strip()
        if n.startswith('..'):
            continue
        out.append(n.rstrip('/').split('/')[-1] if n.endswith('/') else n.split('/')[-1])
    return [x for x in out if x and x not in ('.', '..')]


def file_variabile(run, var):
    """Nome del file GRIB della variabile per il run, oppure None se non c'e' ancora."""
    try:
        nomi = elenco('%s%s/%s/' % (BASE, run, var))
    except Exception as e:  # noqa
        print('  %s %s non leggibile: %s' % (run, var, e))
        return None
    g = [n for n in nomi if re.search(r'\.grib2?$', n, re.I)]
    return g[0] if g else None


def trova_run():
    """Ultimo run (AAAAMMGGHH, 00 o 12) con il file GRIB di tutte le variabili; restituisce (run, {var: indirizzo})."""
    ora = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    base = ora - timedelta(hours=ora.hour % 12)
    for k in range(6):
        run = (base - timedelta(hours=12 * k)).strftime('%Y%m%d%H')
        ind = {}
        for var in VARIABILI:
            f = file_variabile(run, var)
            if not f:
                break
            ind[var] = '%s%s/%s/%s' % (BASE, run, var, f)
        if len(ind) == len(VARIABILI):
            return run, ind
        print('  run %s incompleto o assente' % run)
    return None


def scarica_file(url):
    """Scarica un GRIB grande in un file temporaneo e ne restituisce il percorso."""
    err = None
    for n in range(4):
        nome = None
        try:
            rq = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(rq, timeout=180) as r, tempfile.NamedTemporaryFile(suffix='.grib', delete=False) as f:
                nome = f.name
                primo = True
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    if primo and b[:4] != b'GRIB':
                        raise RuntimeError('il file scaricato non e\' un GRIB')
                    primo = False
                    f.write(b)
            return nome
        except Exception as e:  # noqa
            err = e
            if nome and os.path.exists(nome):
                os.unlink(nome)
            time.sleep(4 * (n + 1))
    raise err


def griglia_comune():
    a, b, c, d = M.RITAGLIO
    return np.arange(c, d + 1e-9, M.PASSO_GR), np.arange(a, b + 1e-9, M.PASSO_GR)


def leggi_ore(url, run_dt, ore, livello=None):
    """Legge dal GRIB le ore richieste: {ora: campo 2D sulla griglia comune}. Le ore si ricavano dalla data di validita'."""
    import pygrib
    from scipy.interpolate import RegularGridInterpolator
    glat, glon = griglia_comune()
    GX, GY = np.meshgrid(glon, glat)
    punti = np.c_[GY.ravel(), GX.ravel()]
    nome = scarica_file(url)
    out = {}
    try:
        g = pygrib.open(nome)
        msgs = list(g)
        if livello is not None:      # file con piu' livelli (pressione): tengo solo quello richiesto
            msgs = [m for m in msgs if int(m.level) == livello and 'isobaric' in str(m.typeOfLevel).lower()]
        nmsg = len(msgs)
        # ore: dalla data di validita' se e' tutta diversa, altrimenti dall'ordine dei messaggi (il primo e' l'ora 0)
        hv = []
        for m in msgs:
            try:
                hv.append(int(round((m.validDate.replace(tzinfo=timezone.utc) - run_dt).total_seconds() / 3600.0)))
            except Exception:  # noqa
                hv.append(None)
        if None in hv or len(set(hv)) != nmsg:
            print('  AVVISO: date dei messaggi non utilizzabili, uso l\'ordine')
            hv = list(range(nmsg))
        elif hv != list(range(nmsg)):
            print('  nota: ore ricavate dalle date (prima %s, ultima %s)' % (hv[0], hv[-1]))
        for m, h in zip(msgs, hv):
            if h not in ore or h in out:
                continue
            lat, lon = m.latlons()
            la, lo = np.asarray(lat)[:, 0], np.asarray(lon)[0, :]
            v = np.ma.filled(m.values, np.nan).astype(np.float64)
            v[(v >= 9998) | (v <= -9998)] = np.nan
            if la[0] > la[-1]:
                la, v = la[::-1], v[::-1]
            f = RegularGridInterpolator((la, lo), v, bounds_error=False, fill_value=np.nan)
            out[h] = f(punti).reshape(GX.shape).astype(np.float32)
        print('  %d messaggi nel file, ore lette: %d' % (nmsg, len(out)))
    finally:
        os.unlink(nome)
    return out


_CTX = None


def _disegna(compito):
    tipo, passo, reg = compito
    run_dt, campi, confini, terr, extra, uscita, glat, glon = _CTX
    try:
        nome = M.disegna(tipo, passo, run_dt, glat, glon, campi[tipo][passo], confini, terr, extra, uscita, reg)
        return {'tipo': tipo, 'reg': reg, 'passo': passo, 'file': nome}, None
    except Exception as e:  # noqa
        import traceback
        return None, '%s %s +%d: %s\n%s' % (tipo, reg, passo, e, traceback.format_exc()[-500:])


def main():
    global _CTX
    uscita = os.path.join(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith('--') else 'uscita-icon2i', 'icon2i')
    forza = '--forza' in sys.argv
    t0 = time.time()
    r = trova_run()
    if not r:
        print('Nessun run ICON-2I completo trovato su MeteoHub.')
        sys.exit(1)
    run, ind = r
    print('run scelto:', run)
    run_dt = datetime.strptime(run, '%Y%m%d%H').replace(tzinfo=timezone.utc)
    if not forza:
        try:
            prec = json.loads(M.http(RAW_META, binario=False, tentativi=1))
            if prec.get('run') == run:
                print("gia' pubblicato: non faccio niente")
                os.makedirs(os.path.dirname(uscita), exist_ok=True)
                open(os.path.join(os.path.dirname(uscita), 'NIENTE'), 'w').write('1')
                sys.exit(0)
        except SystemExit:
            raise
        except Exception:
            pass
    ore_t = sorted(set(PASSI) | {h for w in (24, 48, 72) for h in range(w - 23, w + 1)})
    dati = {}
    for var in VARIABILI:
        ore = ore_t if var != 'TOT_PREC' else sorted(set(PASSI) | {p - 6 for p in PASSI if p >= 6} | {p - 24 for p in PASSI if p >= 24})
        dati[var] = leggi_ore(ind[var], run_dt, set(ore))
        print('  %s: %d ore in %.0f s' % (var, len(dati[var]), time.time() - t0))
    extra_ind = {}
    for var in OPZIONALI:
        f = file_variabile(run, var)
        if f:
            extra_ind[var] = '%s%s/%s/%s' % (BASE, run, var, f)
    print('variabili opzionali trovate: %s' % sorted(extra_ind))
    opz = {}
    for var, ind_v in extra_ind.items():
        try:
            opz[var] = leggi_ore(ind_v, run_dt, set(PASSI), 850 if var == 'T' else None)
            print('  %s: %d ore in %.0f s' % (var, len(opz[var]), time.time() - t0))
        except Exception as e:  # noqa
            print('  AVVISO: %s non letta: %s' % (var, e))
    t2, u, v_, pr = dati['T_2M'], dati['U_10M'], dati['V_10M'], dati['TOT_PREC']
    if not t2 or not pr:
        raise RuntimeError('campi T_2M o TOT_PREC non letti')
    m_ = float(np.nanmean(next(iter(t2.values()))))
    if not (200 < m_ < 330):
        raise RuntimeError('temperatura non plausibile: %s' % m_)
    campi = {'t2m': {p: t2[p] for p in PASSI if p in t2},
             'vento': {p: np.hypot(u[p], v_[p]) * 3.6 for p in PASSI if p in u and p in v_}}
    if opz.get('HZEROCL'):
        campi['zero'] = {p: np.clip(z, 0, None) for p, z in opz['HZEROCL'].items()}
    if opz.get('SNOWLMT'):
        campi['limneve'] = dict(opz['SNOWLMT'])
    if opz.get('VMAX_10M'):
        campi['raffica'] = {p: z * 3.6 for p, z in opz['VMAX_10M'].items() if p > 0}
    if opz.get('T'):
        t850 = {p: z for p, z in opz['T'].items() if np.isfinite(z).any() and 200 < float(np.nanmean(z)) < 330}
        if t850:
            campi['t850'] = t850
    if opz.get('SNOW_GSP') and opz.get('SNOW_CON'):
        campi['neve'] = {p: np.nan_to_num(opz['SNOW_GSP'][p]) + np.nan_to_num(opz['SNOW_CON'][p]) for p in PASSI if p > 0 and p in opz['SNOW_GSP'] and p in opz['SNOW_CON']}
    campi['pioggia'] = {p: np.nan_to_num(pr[p]) for p in PASSI if p in pr and p > 0}
    campi['p6'], campi['p24'] = {}, {}
    for tipo, dh in (('p6', 6), ('p24', 24)):
        for p in PASSI:
            if p >= dh and p in pr and (p - dh) in pr:
                campi[tipo][p] = np.clip(np.nan_to_num(pr[p]) - np.nan_to_num(pr[p - dh]), 0, None)
    for w in (24, 48, 72):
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
    glat, glon = griglia_comune()
    confini, terr, extra = M.carica_confini(), M.carica_terreno(), M.carica_extra()
    _CTX = (run_dt, campi, confini, terr, extra, uscita, glat, glon)
    lavori = []
    for tipo, d in campi.items():
        for p in sorted(d):
            for reg in M.REGIONI:
                if reg != 'nord' and (p > ORE_REG or ((run_dt.hour + p) % M.STEP_REG != 0 and p != ORE_REG)):
                    continue
                lavori.append((tipo, p, reg))
    print('cartine da disegnare: %d' % len(lavori))
    import multiprocessing as mp
    imm, errori = [], []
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
    meta = {'modello': 'ICON-2I', 'ore': MAX_ORE, 'run': run, 'runMs': int(run_dt.timestamp() * 1000),
            'aggiornato': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ'),
            'regioni': [{'k': k, 'nome': v[0]} for k, v in M.REGIONI.items()],
            'tipi': [{'k': k, 'nome': M.TIPI_INFO[k]} for k in TIPI if k in presenti],
            'immagini': imm}
    os.makedirs(uscita, exist_ok=True)
    json.dump(meta, open(os.path.join(uscita, 'meta.json'), 'w'), ensure_ascii=False)
    print('fatto: %d immagini in %.0f s' % (len(imm), time.time() - t0))


if __name__ == '__main__':
    main()
