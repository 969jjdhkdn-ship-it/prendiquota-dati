#!/usr/bin/env python3
"""Prendi Quota - cartine del modello AROME (Météo-France, dati aperti, griglia 0,01 gradi) per il Nord Italia e le regioni.

Usa le funzioni di disegno di mappe_icond2.py (deve stare nella stessa cartella).
Dati: Météo-France, Licence Ouverte 2.0, file AROME 0,01 gradi pubblicati su
https://meteofrance-pnt.s3.rbx.io.cloud.ovh.net/pnt/<run>/arome/001/<pacchetto>/ (pacchetti SP1 e SP2, un file all'ora).
Uso:  python mappe_arome.py [cartella_uscita] [--forza]
"""
import io, json, os, re, sys, tempfile, time
from datetime import datetime, timezone

import numpy as np

import mappe_icond2 as M

S3 = 'https://meteofrance-pnt.s3.rbx.io.cloud.ovh.net/'
RAW_META = 'https://raw.githubusercontent.com/969jjdhkdn-ship-it/prendiquota-dati/dati-arome/arome/meta.json'
MIN_ORE = 24          # un run si pubblica quando i suoi file arrivano almeno a +24 ore; se poi ne arrivano altre, si ripubblica
MAX_ORE = 48
OGNI = 3              # un passo ogni 3 ore
M.MODELLO = 'AROME'
M.FONTE = 'Dati: Météo-France, modello AROME (Licence Ouverte 2.0, circa 1 km)'
M.RITAGLIO = (5.6, 14.6, 43.0, 47.6)
TIPI = ['t2m', 'vento', 'raffica', 'pioggia', 'p6', 'p24', 'neve', 'tmax24', 'tmin24', 'tmax48', 'tmin48']
SP1_TIPI = ['t2m', 'vento', 'raffica']
SP2_TIPI = ['pioggia', 'neve']


def url_file(run, pk, h):
    return '%spnt/%s/arome/001/%s/arome__001__%s__%02dH__%s.grib2' % (S3, run, pk, pk, h, run)


def lista_s3(prefisso, delim='/'):
    from urllib.parse import quote
    x = M.http('%s?delimiter=%s&max-keys=1000&prefix=%s' % (S3, delim, quote(prefisso)), binario=False)
    return re.findall(r'<Key>([^<]+)</Key>', x), re.findall(r'<Prefix>([^<]+)</Prefix>', x)


def trova_run():
    """Ultimo run (formato 2026-12-13T09:00:00Z) con i file SP1 e SP2 di tutte le ore da 0 a MIN_ORE; restituisce (run, ore_massime)."""
    _, pre = lista_s3('pnt/')
    runs = sorted([p.split('/')[1] for p in pre if re.match(r'pnt/\d{4}-\d\d-\d\dT\d\d:00:00Z/', p)], reverse=True)
    print('  run AROME visti: %s' % runs[:4])
    for run in runs[:6]:
        ore = None
        for pk in ('SP1', 'SP2'):
            try:
                chiavi, _ = lista_s3('pnt/%s/arome/001/%s/' % (run, pk))
            except Exception as e:  # noqa
                print('  %s %s non leggibile: %s' % (run, pk, e))
                chiavi = []
            h = {int(m.group(1)) for k in chiavi for m in [re.search(r'__(\d+)H__', k)] if m}
            mx = -1
            while mx + 1 in h:
                mx += 1
            ore = mx if ore is None else min(ore, mx)
        print('  run %s: file continui fino a +%d ore' % (run, ore))
        if ore is not None and ore >= MIN_ORE:
            return run, min(ore, MAX_ORE)
    return None


# classi: (disciplina, categoria, numero, tipo di superficie)
CAMPI = {
    't2m': (0, 0, 0, 103),
    'u10': (0, 2, 2, 103), 'v10': (0, 2, 3, 103),
    'ug': (0, 2, 23, 103), 'vg': (0, 2, 24, 103),
    'pr': (0, 1, 65, 1), 'ns': (0, 1, 66, 1), 'gr': (0, 1, 75, 1),
}


def ident(m):
    """(disciplina, categoria, numero, tipo di superficie) di un messaggio GRIB2, provando i vari modi di pygrib."""
    def chiave(*nomi):
        for n in nomi:
            try:
                return int(m[n])
            except Exception:  # noqa
                try:
                    return int(getattr(m, n))
                except Exception:  # noqa
                    pass
        return None
    try:
        d = chiave('discipline')
        return (0 if d is None else d, chiave('parameterCategory'), chiave('parameterNumber'), chiave('typeOfFirstFixedSurface', 'levelType'))
    except Exception:  # noqa
        return None


def leggi_campi(url, voluti):
    """Scarica un file GRIB2 e restituisce (lat 1D crescente, lon 1D, {nome: 2D}) ritagliati sulla zona."""
    import pygrib
    with tempfile.NamedTemporaryFile(suffix='.grib2', delete=False) as f:
        f.write(M.http(url))
        nome = f.name
    out, lat, lon = {}, None, None
    visti = []
    try:
        g = pygrib.open(nome)
        for m in g:
            ch = ident(m)
            if len(visti) < 12:
                visti.append(ch)
            for k in voluti:
                if k not in out and ch is not None and ch[:3] == CAMPI[k][:3] and (CAMPI[k][3] is None or ch[3] in (None, CAMPI[k][3])):
                    if lat is None:
                        try:
                            ni, nj = int(m['Ni']), int(m['Nj'])
                            la1, lo1 = m['latitudeOfFirstGridPointInDegrees'], m['longitudeOfFirstGridPointInDegrees']
                            di, dj = m['iDirectionIncrementInDegrees'], m['jDirectionIncrementInDegrees']
                            su = bool(m['jScansPositively'])
                            lat = la1 + (dj if su else -dj) * np.arange(nj)
                            lon = lo1 + di * np.arange(ni)
                        except Exception:  # noqa
                            la_, lo_ = m.latlons()
                            lat, lon = la_[:, 0], lo_[0, :]
                        lon = np.where(lon > 180, lon - 360, lon)
                    v = np.ma.filled(m.values, np.nan).astype(np.float32)
                    v[(v > 1e10) | (v < -1e10)] = np.nan
                    out[k] = v
    finally:
        os.unlink(nome)
    if lat is None:
        raise RuntimeError('nessun campo utile in %s; messaggi visti (disciplina, categoria, numero, superficie): %s' % (url, visti))
    if lat[0] > lat[-1]:
        lat = lat[::-1]
        out = {k: v[::-1] for k, v in out.items()}
    a, b, c, d = M.RITAGLIO
    ix = np.where((lon >= a) & (lon <= b))[0]
    iy = np.where((lat >= c) & (lat <= d))[0]
    sl = (slice(iy[0], iy[-1] + 1), slice(ix[0], ix[-1] + 1))
    return lat[sl[0]], lon[sl[1]], {k: v[sl] for k, v in out.items()}


def _tmm(passo):
    """Temperatura massima e minima su 24 ore (T a 2 m oraria): passo 24 = ore 1-24, passo 48 = ore 25-48."""
    from concurrent.futures import ThreadPoolExecutor
    run, run_dt, confini, terr, extra, uscita = _CTX
    ore = list(range(passo - 23, passo + 1))

    def leggi(h):
        for t in range(3):
            try:
                la, lo, c = leggi_campi(url_file(run, 'SP1', h), ['t2m'])
                return la, lo, c['t2m']
            except Exception as e:  # noqa
                err = e
                time.sleep(3)
        raise err
    mx = mn = lat = lon = None
    with ThreadPoolExecutor(3) as ex:
        for la, lo, v in ex.map(leggi, ore):
            lat, lon = la, lo
            mx = v if mx is None else np.fmax(mx, v)
            mn = v if mn is None else np.fmin(mn, v)
    out = []
    for nome, campo in (('tmax%d' % passo, mx), ('tmin%d' % passo, mn)):
        m_ = float(np.nanmean(campo))
        if not (150 < m_ < 340):
            raise RuntimeError('temperatura non plausibile: %s' % m_)
        for reg in M.REGIONI:
            f = M.disegna(nome, passo, run_dt, lat, lon, campo, confini, terr, extra, uscita, reg)
            out.append({'tipo': nome, 'reg': reg, 'passo': passo, 'file': f})
    return {'immagini': out, 'errore': None}


def _lavora(compito):
    pk, passo = compito
    run, run_dt, confini, terr, extra, uscita = _CTX
    try:
        if pk == 'TMM':
            return _tmm(passo)
        if pk == 'SP1':
            tipi = SP1_TIPI
            lat, lon, c = leggi_campi(url_file(run, 'SP1', passo), ['t2m', 'u10', 'v10', 'ug', 'vg'])
        else:
            tipi = SP2_TIPI
            lat, lon, c = leggi_campi(url_file(run, 'SP2', passo), ['pr', 'ns', 'gr'])
        campi = {}
        if pk == 'SP1':
            if 't2m' in c:
                campi['t2m'] = c['t2m']   # in kelvin: disegna() toglie 273,15
            if 'u10' in c and 'v10' in c:
                campi['vento'] = np.hypot(c['u10'], c['v10']) * 3.6
            if 'ug' in c and 'vg' in c and passo > 0:
                campi['raffica'] = np.hypot(c['ug'], c['vg']) * 3.6
        else:
            if 'pr' in c:
                tot = np.nan_to_num(c['pr']) + np.nan_to_num(c.get('ns', 0)) + np.nan_to_num(c.get('gr', 0))
                campi['pioggia'] = tot
                campi['neve'] = np.nan_to_num(c.get('ns', 0)) + np.nan_to_num(c.get('gr', 0))
        if pk == 'SP2' and 'pioggia' in campi:
            for tipo_p, ore_p in (('p6', 6), ('p24', 24)):
                if passo >= ore_p:
                    if passo - ore_p == 0:
                        campi[tipo_p] = campi['pioggia'].copy()      # a +0 non c'e' accumulo
                    else:
                        la2, lo2, c0 = leggi_campi(url_file(run, 'SP2', passo - ore_p), ['pr', 'ns', 'gr'])
                        t0_ = np.nan_to_num(c0['pr']) + np.nan_to_num(c0.get('ns', 0)) + np.nan_to_num(c0.get('gr', 0))
                        campi[tipo_p] = np.clip(campi['pioggia'] - t0_, 0, None)
        if passo == 0 and 'pioggia' in campi:
            campi = {}          # a +0 non c'e' accumulo
        out, errori = [], []
        for tipo, v in campi.items():
            m_ = float(np.nanmean(v))
            if tipo == 't2m' and not (200 < m_ < 330):
                errori.append('t2m non plausibile: %s' % m_)
                continue
            if tipo in ('vento', 'raffica') and not (0 <= m_ < 150):
                errori.append('%s non plausibile: %s' % (tipo, m_))
                continue
            if tipo in ('pioggia', 'neve', 'p6', 'p24') and (np.nanmax(v) > 1500 or np.nanmin(v) < -0.5):
                errori.append('%s non plausibile (max %s)' % (tipo, np.nanmax(v)))
                continue
            for reg in M.REGIONI:
                if reg != 'nord' and (run_dt.hour + passo) % M.STEP_REG != 0 and passo != M.PASSO_FINALE:
                    continue
                nome = M.disegna(tipo, passo, run_dt, lat, lon, v, confini, terr, extra, uscita, reg)
                out.append({'tipo': tipo, 'reg': reg, 'passo': passo, 'file': nome})
        return {'immagini': out, 'errore': '; '.join(errori) or None}
    except Exception as e:  # noqa
        import traceback
        return {'errore': '%s +%d: %s\n%s' % (pk, passo, e, traceback.format_exc()[-600:])}


def main():
    uscita = os.path.join(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith('--') else 'uscita-arome', 'arome')
    forza = '--forza' in sys.argv
    t0 = time.time()
    r = trova_run()
    if not r:
        print('Nessun run AROME con file fino a +%d ore trovato.' % MIN_ORE)
        sys.exit(1)
    run, ore = r
    print('run scelto:', run, '· ore disponibili:', ore)
    if not forza:
        try:
            prec = json.loads(M.http(RAW_META, binario=False, tentativi=1))
            if prec.get('run') == run and int(prec.get('ore', 0) or 0) >= ore:
                print('gia\' pubblicato (fino a +%d ore): non faccio niente' % int(prec.get('ore', 0) or 0))
                os.makedirs(os.path.dirname(uscita), exist_ok=True)
                open(os.path.join(os.path.dirname(uscita), 'NIENTE'), 'w').write('1')
                sys.exit(0)
        except SystemExit:
            raise
        except Exception:
            pass
    run_dt = datetime.strptime(run, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    confini = M.carica_confini()
    terr = M.carica_terreno()
    extra = M.carica_extra()
    M.PASSO_FINALE = (ore // OGNI) * OGNI
    passi = list(range(0, ore + 1, OGNI))
    compiti = [(pk, p) for p in passi for pk in ('SP1', 'SP2') if not (pk == 'SP2' and p == 0)]   # a +0 non ci sono precipitazioni
    compiti += [('TMM', 24)] + ([('TMM', 48)] if ore >= 47 else [])
    globals()['_CTX'] = (run, run_dt, confini, terr, extra, uscita)
    n_proc = max(1, min(4, os.cpu_count() or 1))
    print('compiti: %d, processi: %d' % (len(compiti), n_proc))
    imm, errori = [], []
    import multiprocessing as mp
    if n_proc > 1:
        with mp.get_context('fork').Pool(n_proc) as pool:
            for ris in pool.imap_unordered(_lavora, compiti):
                imm.extend(ris.get('immagini', []))
                if ris.get('errore'):
                    errori.append(ris['errore'])
    else:
        for c in compiti:
            ris = _lavora(c)
            imm.extend(ris.get('immagini', []))
            if ris.get('errore'):
                errori.append(ris['errore'])
    for e in errori:
        print('  AVVISO:', e)
    presenti = {x['tipo'] for x in imm}
    if 't2m' not in presenti or 'pioggia' not in presenti:
        raise RuntimeError('cartine fondamentali mancanti (presenti: %s)' % sorted(presenti))
    imm.sort(key=lambda x: (x['tipo'], x['reg'], x['passo']))
    meta = {'modello': 'AROME', 'ore': ore, 'run': run_dt.strftime('%Y%m%d%H'), 'runMs': int(run_dt.timestamp() * 1000),
            'aggiornato': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ'),
            'regioni': [{'k': k, 'nome': v[0]} for k, v in M.REGIONI.items()],
            'tipi': [{'k': k, 'nome': M.TIPI_INFO[k]} for k in TIPI if k in presenti],
            'immagini': imm}
    # nel meta il campo "run" deve confrontarsi con quello letto sopra
    meta['run'] = run
    json.dump(meta, open(os.path.join(uscita, 'meta.json'), 'w'), ensure_ascii=False)
    print('fatto: %d immagini in %.0f s' % (len(imm), time.time() - t0))


if __name__ == '__main__':
    main()
