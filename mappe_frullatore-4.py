#!/usr/bin/env python3
"""Prendi Quota - "Il Frullatore": pioggia prevista come media di tre modelli (ICON-D2, ICON-CH1, ICON-2I).

Usa le funzioni di mappe_icond2.py, mappe_icch1.py e mappe_icon2i.py (devono stare nella stessa cartella).
Per ogni modello prende l'ultimo run disponibile, porta la pioggia cumulata sulla stessa griglia (0,02 gradi),
calcola la pioggia che cade a partire da un'ora comune (T0, multiplo di 3 ore UTC) e ne fa la media.
Cartine prodotte (stile ICON-D2):
  fr_cum  pioggia accumulata dalle ore T0 (media dei modelli)
  fr_p6   pioggia nelle 6 ore precedenti (media dei modelli)
  fr_dis  disaccordo: differenza tra il modello piu' piovoso e quello meno piovoso, sulla pioggia dalle ore T0
Dati aperti: DWD (ICON-D2), MeteoSvizzera (ICON-CH1, CC BY), ItaliaMeteo (ICON-2I, CC BY).
Uso:  python mappe_frullatore.py [cartella_uscita] [--forza]
"""
import faulthandler, inspect, json, os, sys, time
from datetime import datetime, timezone, timedelta

import numpy as np

faulthandler.enable()

import mappe_icond2 as M
import mappe_icch1 as C
import mappe_icon2i as I2

RAW_META = 'https://raw.githubusercontent.com/969jjdhkdn-ship-it/prendiquota-dati/dati-frullatore/frullatore/meta.json'
MAX_PASSO = 48
M.MODELLO = 'Il Frullatore'
M.FONTE = 'Dati aperti: DWD (ICON-D2), MeteoSvizzera (ICON-CH1), ItaliaMeteo (ICON-2I). Media dei modelli'
NOMI_MOD = {'icond2': 'ICON-D2', 'icch1': 'ICON-CH1', 'icch1b': 'ICON-CH1 (run lungo delle 03Z)', 'icon2i': 'ICON-2I'}


MAPPA_TIPO = {'fr_cum': 'pioggia', 'fr_p6': 'p6', 'fr_dis': 'p24'}   # tipo del Frullatore -> tipo ICON-D2 con la stessa scala di colori
ETICHETTA = ''


def _adatta_disegna():
    """Cambia solo la scritta del run in alto a destra (con il nome del Frullatore e l'ora di partenza)."""
    try:
        src = inspect.getsource(M.disegna)
        a = "MODELLO + ' · run %sZ del %d %s %d' % (run_dt.strftime('%H'), run_dt.day, MESI_B[run_dt.month - 1], run_dt.year)"
        if a not in src:
            raise RuntimeError('scritta del run non trovata')
        M.ETICHETTA = ''
        exec(compile(src.replace(a, "MODELLO + ' · ' + ETICHETTA"), 'disegna_frullatore', 'exec'), M.__dict__)
    except Exception as e:  # noqa
        print('  AVVISO: disegna non adattata (%s): resta la scritta standard' % e)


# ------------------------------------------------------------------ scelta dei run
def run_modelli():
    """{modello: {'run': datetime UTC, 'max': ore massime di previsione, ...}} per i modelli con un run utilizzabile."""
    out = {}
    try:
        r = M.trova_run()
        if r and 'pioggia' in r[1]:
            run, urls = r
            out['icond2'] = {'run': datetime.strptime(run, '%Y%m%d%H').replace(tzinfo=timezone.utc), 'max': 48,
                             'url3': urls['pioggia'][3]}
    except Exception as e:  # noqa
        print('  ICON-D2 non disponibile: %s' % e)
    try:
        r = C.trova_run()
        if r:
            run, ore = r
            urls = C.cerca(run, 'TOT_PREC')
            mx = 0
            while (mx + 1) in urls:
                mx += 1
            if mx >= 6:
                out['icch1'] = {'run': datetime.strptime(run, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc), 'max': min(mx, 45),
                                'run_s': run, 'urls': urls}
    except Exception as e:  # noqa
        print('  ICON-CH1 non disponibile: %s' % e)
    try:   # il run delle 03Z di ICON-CH1 arriva a 45 ore (gli altri a 33): serve per le ultime ore
        ora = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        r3 = ora.replace(hour=3)
        if r3 > ora:
            r3 -= timedelta(days=1)
        run3 = r3.strftime('%Y-%m-%dT%H:%M:%SZ')
        if 'icch1' not in out or out['icch1']['run'] != r3:
            urls3 = C.cerca(run3, 'TOT_PREC')
            mx = 0
            while (mx + 1) in urls3:
                mx += 1
            if mx >= 34:
                out['icch1b'] = {'run': r3, 'max': min(mx, 45), 'run_s': run3, 'urls': urls3}
                print('  ICON-CH1 run delle 03Z: arriva a +%d ore' % mx)
    except Exception as e:  # noqa
        print('  ICON-CH1 run delle 03Z non disponibile: %s' % e)
    try:
        r = I2.trova_run()
        if r:
            run, ind = r
            out['icon2i'] = {'run': datetime.strptime(run, '%Y%m%d%H').replace(tzinfo=timezone.utc), 'max': 72, 'url': ind['TOT_PREC'], 'campi': {}}
    except Exception as e:  # noqa
        print('  ICON-2I non disponibile: %s' % e)
    return out


# ------------------------------------------------------------------ lettura della pioggia cumulata, sulla griglia comune
_GL = {}


def _griglia():
    M.prepara_griglia()
    G = M._GRIGLIA
    _GL['lat'], _GL['lon'] = G['glat'], G['glon']
    _GL['forma'] = (len(G['glat']), len(G['glon']))


def _su_griglia(lat, lon, v):
    """Porta un campo (lat 1D crescente, lon 1D) sulla griglia comune, mediando i punti piu' fitti."""
    from scipy.interpolate import RegularGridInterpolator
    from scipy.ndimage import uniform_filter
    dx = abs(lon[1] - lon[0])
    if dx < 0.015:
        w = np.where(np.isfinite(v), v, 0.0)
        n = np.isfinite(v).astype(float)
        k = max(1, int(round(0.02 / dx)))
        s = uniform_filter(w, size=k, mode='nearest')
        c = uniform_filter(n, size=k, mode='nearest')
        v = np.where(c > 0.5, s / np.maximum(c, 1e-6), np.nan)
    f = RegularGridInterpolator((lat, lon), np.asarray(v, dtype=float), bounds_error=False, fill_value=np.nan)
    GX, GY = np.meshgrid(_GL['lon'], _GL['lat'])
    return f(np.c_[GY.ravel(), GX.ravel()]).reshape(GX.shape).astype(np.float32)


def leggi_cum(modello, info, h):
    """Pioggia cumulata dall'inizio del run del modello fino a +h ore, sulla griglia comune (mm)."""
    if h <= 0:
        return np.zeros(_GL['forma'], dtype=np.float32)
    err = None
    for _ in range(3):
        try:
            if modello == 'icond2':
                url = info['url3'].replace(M.nome_passo(3), M.nome_passo(h))
                lat, lon, z = M.leggi_grib(url)
                return np.asarray(z, dtype=np.float32)
            if modello == 'icon2i':
                if h not in info['campi']:
                    raise RuntimeError('ICON-2I +%d non presente' % h)
                return info['campi'][h]
            if modello in ('icch1', 'icch1b'):
                urls = info['urls']
                if h not in urls:
                    raise RuntimeError('ICON-CH1 +%d non presente' % h)
                try:
                    dati = C.scarica(urls[h])
                except Exception:  # noqa
                    urls.update(C.cerca(info['run_s'], 'TOT_PREC'))
                    dati = C.scarica(urls[h])
                return C.campo(dati)
        except Exception as e:  # noqa
            err = e
            time.sleep(3)
    raise RuntimeError('%s +%d: %s' % (modello, h, err))


# ------------------------------------------------------------------ disegno
_CTX = None


def _lavora(c):
    tipo, passo, reg = c
    t0, campi, nmod, confini, terr, extra, uscita = _CTX
    try:
        v = campi[tipo][passo]
        n = nmod[passo]
        loc = M.ora_roma(t0)
        t = MAPPA_TIPO[tipo]
        if tipo == 'fr_cum':
            M.TIPI_INFO[t] = 'Pioggia dalle %02d:00, media dei modelli [mm]' % loc.hour
        elif tipo == 'fr_p6':
            M.TIPI_INFO[t] = 'Pioggia ultime 6 ore, media dei modelli [mm]'
        else:
            M.TIPI_INFO[t] = 'Differenza tra i modelli [mm]'
        M.ETICHETTA = 'dalle %02dZ del %d %s · fino a %d modelli' % (t0.hour, t0.day, M.MESI_B[t0.month - 1], n)
        nome = M.disegna(t, passo, t0, _GL['lat'], _GL['lon'], v, confini, terr, extra, uscita, reg)
        nuovo = nome.replace(t + '_', tipo + '_', 1)
        for a, b in ((nome, nuovo), (M.nome_n(nome), M.nome_n(nuovo))):
            if os.path.exists(os.path.join(uscita, a)):
                os.replace(os.path.join(uscita, a), os.path.join(uscita, b))
        return {'tipo': tipo, 'reg': reg, 'passo': passo, 'file': nuovo, 'n': n}, None
    except Exception as e:  # noqa
        import traceback
        return None, '%s %s +%d: %s\n%s' % (tipo, reg, passo, e, traceback.format_exc()[-500:])


def main():
    global _CTX
    uscita = os.path.join(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith('--') else 'uscita-frullatore', 'frullatore')
    forza = '--forza' in sys.argv
    t_ini = time.time()
    _adatta_disegna()
    mod = run_modelli()
    print('modelli con un run utilizzabile:', {k: (v['run'].strftime('%Y-%m-%d %HZ'), v['max']) for k, v in mod.items()})
    if len(mod) < 2:
        print('Servono almeno due modelli: ne ho %d.' % len(mod))
        sys.exit(1)
    ora = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    t0 = ora - timedelta(hours=ora.hour % 3) + timedelta(hours=3)
    chiave = '%s|%s' % (t0.strftime('%Y%m%d%H'), ','.join('%s:%s' % (k, mod[k]['run'].strftime('%Y%m%d%H')) for k in sorted(mod)))
    print('T0 =', t0.strftime('%Y-%m-%d %HZ'), '· chiave:', chiave)
    if not forza:
        try:
            prec = json.loads(M.http(RAW_META, binario=False, tentativi=1))
            if prec.get('chiave') == chiave:
                print("gia' pubblicato: non faccio niente")
                os.makedirs(os.path.dirname(uscita), exist_ok=True)
                open(os.path.join(os.path.dirname(uscita), 'NIENTE'), 'w').write('1')
                sys.exit(0)
        except SystemExit:
            raise
        except Exception:
            pass
    _griglia()
    if 'icch1' in mod:
        C.prepara_griglia()
    if 'icch1' in mod and (len(C._GR['glat']), len(C._GR['glon'])) != _GL['forma']:
        raise RuntimeError('le griglie di ICON-D2 e ICON-CH1 non coincidono')
    # ore di anticipo di ogni modello per ogni passo: lead = (T0 - run) + passo
    lead0 = {k: int(round((t0 - mod[k]['run']).total_seconds() / 3600.0)) for k in mod}
    for k, v in lead0.items():
        if v < 0:
            print('  %s: run piu\' recente di T0, escluso' % k)
    mod = {k: v for k, v in mod.items() if lead0[k] >= 0}
    def attivi(p):
        ks = [k for k in mod if lead0[k] + p <= mod[k]['max']]
        if 'icch1b' in ks and 'icch1' in ks:
            ks.remove('icch1b')      # il run lungo serve solo dove l'ultimo run di CH1 non arriva piu'
        return ks
    passi = []
    for p in range(3, MAX_PASSO + 1, 3):
        n_ok = attivi(p)
        if len(n_ok) >= 2:
            passi.append(p)
    if not passi:
        raise RuntimeError('nessun passo con almeno due modelli')
    print('passi da disegnare: %s' % passi)
    # letture: tutti i leads necessari
    compiti = set()
    for k in mod:
        for p in [0] + passi + [p - 6 for p in passi if p - 6 > 0]:
            L = lead0[k] + p
            if 0 < L <= mod[k]['max']:
                compiti.add((k, L))
    compiti = sorted(compiti)
    print('letture: %d' % len(compiti))
    if 'icon2i' in mod:
        try:
            ore2i = {L for (k, L) in compiti if k == 'icon2i'}
            mod['icon2i']['campi'] = I2.leggi_ore(mod['icon2i']['url'], mod['icon2i']['run'], ore2i)
        except Exception as e:  # noqa
            print('  AVVISO: ICON-2I non letto: %s' % e)
    from concurrent.futures import ThreadPoolExecutor
    cum, errori = {}, []

    def uno(c):
        k, L = c
        try:
            return c, leggi_cum(k, mod[k], L), None
        except Exception as e:  # noqa
            return c, None, str(e)
    with ThreadPoolExecutor(4) as ex:
        for c, z, err in ex.map(uno, compiti):
            if err:
                errori.append(err)
                print('  AVVISO:', err[:200])
            else:
                cum[c] = z
    print('letture riuscite: %d/%d in %.0f s' % (len(cum), len(compiti), time.time() - t_ini))

    def c_(k, p):
        L = lead0[k] + p
        if L <= 0:
            return np.zeros(_GL['forma'], dtype=np.float32)
        return cum.get((k, L))
    campi = {'fr_cum': {}, 'fr_p6': {}, 'fr_dis': {}}
    nmod = {}
    for p in list(passi):
        fin, p6, ok = [], [], []
        for k in attivi(p):
            a, b = c_(k, p), c_(k, 0)
            if a is None or b is None:
                continue
            fin.append(np.clip(a - b, 0, None))
            ok.append(k)
            if p >= 6:
                a6 = c_(k, p - 6)
                if a6 is not None:
                    p6.append(np.clip(a - a6, 0, None))
        if len(fin) < 2:
            passi.remove(p)
            continue
        S = np.stack(fin)
        n_ok = np.sum(np.isfinite(S), axis=0)
        with np.errstate(all='ignore'):
            media = np.nanmean(S, axis=0)
            dis = np.nanmax(S, axis=0) - np.nanmin(S, axis=0)
        media = np.where(n_ok >= 2, media, np.nan).astype(np.float32)
        dis = np.where(n_ok >= 2, dis, np.nan).astype(np.float32)
        campi['fr_cum'][p] = media
        campi['fr_dis'][p] = dis
        nmod[p] = len(fin)
        if p >= 6 and len(p6) >= 2:
            S6 = np.stack(p6)
            with np.errstate(all='ignore'):
                m6 = np.nanmean(S6, axis=0)
            campi['fr_p6'][p] = np.where(np.sum(np.isfinite(S6), axis=0) >= 2, m6, np.nan).astype(np.float32)
    if not campi['fr_cum']:
        raise RuntimeError('nessun campo calcolato. Errori: %s' % errori[:5])
    for tipo, d in campi.items():
        for p, v in d.items():
            mx = float(np.nanmax(v)) if np.isfinite(v).any() else 0.0
            print('  %s +%d: max %.1f mm' % (tipo, p, mx))
            if mx > 1500:
                raise RuntimeError('pioggia non plausibile: %s +%d max %s' % (tipo, p, mx))
    confini = M.carica_confini()
    terr = M.carica_terreno()
    extra = M.carica_extra()
    _CTX = (t0, campi, nmod, confini, terr, extra, uscita)
    ultimo = max(passi)
    compiti_d = []
    for tipo, d in campi.items():
        for p in sorted(d):
            for reg in M.REGIONI:
                if reg != 'nord' and p % 6 != 0 and p != ultimo:
                    continue
                compiti_d.append((tipo, p, reg))
    print('cartine da disegnare: %d' % len(compiti_d))
    import multiprocessing as mp
    imm = []
    n_proc = max(1, min(4, os.cpu_count() or 1))
    with mp.get_context('fork').Pool(n_proc) as pool:
        for r, e in pool.imap_unordered(_lavora, compiti_d):
            if e:
                errori.append(e)
            else:
                imm.append(r)
    for e in errori[:8]:
        print('  AVVISO:', e)
    if not imm:
        raise RuntimeError('nessuna cartina disegnata')
    imm.sort(key=lambda x: (x['tipo'], x['reg'], x['passo']))
    loc0 = M.ora_roma(t0)
    meta = {'run': t0.strftime('%Y%m%d%H'), 'runMs': int(t0.timestamp() * 1000), 'chiave': chiave,
            'aggiornato': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ'),
            'modelli': {NOMI_MOD[k]: mod[k]['run'].strftime('%Y-%m-%dT%HZ') for k in mod},
            'regioni': [{'k': k, 'nome': v[0]} for k, v in M.REGIONI.items()],
            'tipi': [{'k': 'fr_cum', 'nome': 'Pioggia dalle %02d:00 locali (media dei modelli) [mm]' % loc0.hour},
                     {'k': 'fr_p6', 'nome': 'Pioggia nelle 6 ore precedenti (media dei modelli) [mm]'},
                     {'k': 'fr_dis', 'nome': 'Differenza tra i modelli [mm]'}],
            'immagini': imm}
    os.makedirs(uscita, exist_ok=True)
    json.dump(meta, open(os.path.join(uscita, 'meta.json'), 'w'), ensure_ascii=False)
    print('fatto: %d immagini in %.0f s' % (len(imm), time.time() - t_ini))


if __name__ == '__main__':
    main()
