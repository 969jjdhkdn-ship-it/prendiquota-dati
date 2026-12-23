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
TIPI = ['t2m', 't850', 't925', 'vento', 'v850', 'v925', 'raffica', 'zero', 'limneve', 'pioggia', 'p6', 'p24', 'neve', 'tmax24', 'tmin24', 'tmax48', 'tmin48', 'tmax72', 'tmin72']
LIVELLI = [850, 925]    # livelli di pressione disponibili in ICON-2I che ci servono (non c'e' il 950)
OPZIONALI = ['HZEROCL', 'SNOWLMT', 'VMAX_10M', 'SNOW_GSP', 'SNOW_CON', 'T', 'U', 'V']    # se mancano, le relative cartine non si disegnano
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
    """Legge dal GRIB le ore richieste: {ora: campo 2D sulla griglia comune}. Con livello (hPa) tiene solo quel livello di pressione."""
    if livello is None:
        return leggi_multi(url, run_dt, ore, [None])[None]
    return leggi_multi(url, run_dt, ore, [livello])[livello]


def leggi_multi(url, run_dt, ore, livelli):
    """Un solo scaricamento del file: {livello: {ora: campo}} per ciascun livello di pressione richiesto (None = file senza livelli)."""
    import pygrib
    from scipy.interpolate import RegularGridInterpolator
    glat, glon = griglia_comune()
    GX, GY = np.meshgrid(glon, glat)
    punti = np.c_[GY.ravel(), GX.ravel()]
    nome = scarica_file(url)
    risultato = {lv: {} for lv in livelli}
    try:
        g = pygrib.open(nome)
        tutti = list(g)
        print('  %d messaggi nel file' % len(tutti))
        for lv in livelli:
            if lv is None:
                msgs = tutti
            else:
                msgs = []
                for m in tutti:
                    try:
                        if int(m.level) == lv and 'isobaric' in str(m.typeOfLevel).lower():
                            msgs.append(m)
                    except Exception:  # noqa
                        pass
                if not msgs:
                    print('  AVVISO: livello %s hPa non presente nel file' % lv)
                    continue
            nmsg = len(msgs)
            hv = []
            for m in msgs:
                try:
                    hv.append(int(round((m.validDate.replace(tzinfo=timezone.utc) - run_dt).total_seconds() / 3600.0)))
                except Exception:  # noqa
                    hv.append(None)
            if None in hv or len(set(hv)) != nmsg:
                print('  nota (livello %s): date dei messaggi non utilizzabili, uso l\'ordine' % lv)
                hv = list(range(nmsg))
            out = risultato[lv]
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
            print('  livello %s: ore lette: %d' % (lv, len(out)))
    finally:
        os.unlink(nome)
    return risultato


# ------------------------------------------------------------ cartine "a livelli di pressione" (950 e 850 hPa): stessa grafica di t850 e vento
ALIAS = {'t925': 't850', 'v850': 'vento', 'v925': 'vento'}
TITOLI = {'t925': 'Temperatura a 925 hPa [°C]', 'v925': 'Vento a 925 hPa [km/h]', 'v850': 'Vento a 850 hPa [km/h]'}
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
    run_dt, campi, campi_uv, confini, terr, extra, uscita, glat, glon = _CTX
    try:
        uv = campi_uv.get(tipo, {}).get(passo)
        nome = disegna_tipo(tipo, passo, run_dt, glat, glon, campi[tipo][passo], confini, terr, extra, uscita, reg, uv=uv)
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
    liv_ind = {}
    for var in OPZIONALI:
        if var in ('T', 'U', 'V'):      # un file GRIB per ogni livello di pressione (1000, 925, 850, 700, 500, 250)
            try:
                nomi = elenco('%s%s/%s/' % (BASE, run, var))
            except Exception as e:  # noqa
                print('  %s non leggibile: %s' % (var, e))
                continue
            for lv in LIVELLI:
                g = [n for n in nomi if re.search(r'-%d\.grib2?$' % lv, n)]
                if g:
                    liv_ind[(var, lv)] = '%s%s/%s/%s' % (BASE, run, var, g[0])
            continue
        f = file_variabile(run, var)
        if f:
            extra_ind[var] = '%s%s/%s/%s' % (BASE, run, var, f)
    print('variabili opzionali trovate: %s' % sorted(extra_ind))
    opz = {}
    liv = {}
    for var, ind_v in extra_ind.items():
        try:
            opz[var] = leggi_ore(ind_v, run_dt, set(PASSI))
            print('  %s letta in %.0f s' % (var, time.time() - t0))
        except Exception as e:  # noqa
            print('  AVVISO: %s non letta: %s' % (var, e))
    for (var, lv), ind_v in sorted(liv_ind.items()):
        try:
            liv.setdefault(var, {})[lv] = leggi_ore(ind_v, run_dt, set(PASSI))
            print('  %s a %d hPa letta in %.0f s' % (var, lv, time.time() - t0))
        except Exception as e:  # noqa
            print('  AVVISO: %s a %d hPa non letta: %s' % (var, lv, e))
    t2, u, v_, pr = dati['T_2M'], dati['U_10M'], dati['V_10M'], dati['TOT_PREC']
    if not t2 or not pr:
        raise RuntimeError('campi T_2M o TOT_PREC non letti')
    m_ = float(np.nanmean(next(iter(t2.values()))))
    if not (200 < m_ < 330):
        raise RuntimeError('temperatura non plausibile: %s' % m_)
    campi = {'t2m': {p: t2[p] for p in PASSI if p in t2},
             'vento': {p: np.hypot(u[p], v_[p]) * 3.6 for p in PASSI if p in u and p in v_}}
    # componenti u/v grezze (non la sola intensita'), per disegnare le linee di flusso stile Windy sulle cartine di vento
    campi_uv = {'vento': {p: (u[p], v_[p]) for p in PASSI if p in u and p in v_}}
    if opz.get('HZEROCL'):
        campi['zero'] = {p: np.clip(z, 0, None) for p, z in opz['HZEROCL'].items()}
    if opz.get('SNOWLMT'):
        campi['limneve'] = dict(opz['SNOWLMT'])
    if opz.get('VMAX_10M'):
        campi['raffica'] = {p: z * 3.6 for p, z in opz['VMAX_10M'].items() if p > 0}
    for lv in LIVELLI:
        tl = liv.get('T', {}).get(lv)
        if tl:
            d = {p: z for p, z in tl.items() if np.isfinite(z).any() and 200 < float(np.nanmean(z)) < 330}
            if d:
                campi['t%d' % lv] = d
        ul, vl = liv.get('U', {}).get(lv), liv.get('V', {}).get(lv)
        if ul and vl:
            d = {p: np.hypot(ul[p], vl[p]) * 3.6 for p in ul if p in vl}
            if d:
                campi['v%d' % lv] = d
                campi_uv['v%d' % lv] = {p: (ul[p], vl[p]) for p in ul if p in vl}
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
    _CTX = (run_dt, campi, campi_uv, confini, terr, extra, uscita, glat, glon)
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
