#!/usr/bin/env python3
"""Prendi Quota - archivio di verifica della pioggia.

Ogni ora (workflow verifica.yml):
 1. legge le osservazioni delle stazioni ARPA Lombardia gia' raccolte dal sito (ramo dati-live) e salva, per le ore
    multiple di 3 UTC, la pioggia caduta nelle 6, 12 e 24 ore che finiscono a quell'ora  ->  oss/AAAAMMGGHH.json
 2. per ogni nuovo run di ICON-D2, ICON-CH1 (run 00/06/12/18Z) e ICON-2I salva la pioggia cumulata prevista
    nei punti delle stazioni, ogni 3 ore di previsione  ->  prev/<modello>_<run>.json
 3. cancella i dati piu' vecchi di 21 giorni.
Il confronto vero e proprio lo fa valuta_verifica.py.
Uso:  python verifica_pioggia.py cartella_archivio
"""
import json, os, sys, time, urllib.request
from datetime import datetime, timezone, timedelta

import numpy as np

import mappe_frullatore as F
import mappe_icch1 as C
import mappe_icon2i as I2

RAW_OSS = 'https://raw.githubusercontent.com/969jjdhkdn-ship-it/prendiquota-dati/dati-live/stazioni.json'
RAW_RETI = 'https://raw.githubusercontent.com/969jjdhkdn-ship-it/prendiquota-dati/dati-pioggia-reti/stato-pioggia.json'
GIORNI = 21


def scarica_json(url):
    err = None
    for _ in range(4):
        try:
            req = urllib.request.Request(url + '?x=%d' % int(time.time()), headers={'User-Agent': 'prendiquota-verifica', 'Cache-Control': 'no-cache'})
            return json.loads(urllib.request.urlopen(req, timeout=60).read().decode('utf-8'))
        except Exception as e:  # noqa
            err = e
            time.sleep(3)
    raise err


def leggi(p, default):
    try:
        return json.load(open(p))
    except Exception:  # noqa
        return default


def scrivi(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w') as f:
        json.dump(obj, f, separators=(',', ':'), ensure_ascii=False)


# ------------------------------------------------------------------ 1. osservazioni
def osservazioni(arch):
    doc = scarica_json(RAW_OSS)
    reg_p = os.path.join(arch, 'stazioni.json')
    reg = leggi(reg_p, {})
    n_nuovi = 0
    per_t = {}
    for s in doc.get('stazioni', []):
        if s.get('f') != 'arpal' or s.get('la') is None or s.get('lo') is None:
            continue
        if all(s.get(k) is None for k in ('r6', 'r12', 'r24')):
            continue
        try:
            o = datetime.strptime(s['o'], '%Y-%m-%dT%H:%MZ').replace(tzinfo=timezone.utc)
        except Exception:  # noqa
            continue
        T = (o + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)
        if abs((o - T).total_seconds()) > 25 * 60 or T.hour % 3:
            continue
        reg[s['id']] = {'n': s.get('n'), 'la': s['la'], 'lo': s['lo'], 'rete': 'arpa'}
        per_t.setdefault(T, {})[s['id']] = [s.get('r6'), s.get('r12'), s.get('r24')]
    try:
        n_reti = reti_amatoriali(reg, per_t)
    except Exception as e:  # noqa
        n_reti = 0
        print('  reti amatoriali non disponibili: %s' % e)
    for T, d in per_t.items():
        p = os.path.join(arch, 'oss', T.strftime('%Y%m%d%H') + '.json')
        gia = leggi(p, {})
        n0 = len(gia)
        gia.update(d)
        scrivi(p, gia)
        n_nuovi += len(gia) - n0
    scrivi(reg_p, reg)
    print('osservazioni: %d stazioni nel registro (di cui %d MeteoNetwork/ilmeteo), %d nuove misure salvate per %s' % (len(reg), n_reti, n_nuovi, sorted(t.strftime('%d %Hz') for t in per_t)))
    return reg


def reti_amatoriali(reg, per_t):
    """Aggiunge le stazioni MeteoNetwork e ilmeteo.it (pioggia oraria stimata da accumula_pioggia.py) per le ore UTC multiple di 3 recenti."""
    doc = scarica_json(RAW_RETI)
    ora = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    Ts = [ora - timedelta(hours=k) for k in range(0, 30) if (ora - timedelta(hours=k)).hour % 3 == 0]
    n = 0
    for k, st in doc.get('st', {}).items():
        sid = 'rn-' + k.replace(' ', '_')[:60]
        h = st.get('h', {})
        for T in Ts:
            if (st.get('o') or '') < T.strftime('%Y-%m-%dT%H:%M:%SZ'):
                continue      # l'ultima ora non e' ancora completa per questa stazione
            vals = []
            for w in (6, 12, 24):
                tot, okk = 0.0, True
                for j in range(1, w + 1):
                    v = h.get((T - timedelta(hours=j)).strftime('%Y%m%d%H'))
                    if v is None or v < 0:
                        okk = False
                        break
                    tot += v
                vals.append(round(tot, 1) if okk and tot < 400 else None)
            if all(v is None for v in vals):
                continue
            reg[sid] = {'n': st.get('n'), 'la': st['la'], 'lo': st['lo'], 'rete': 'reti'}
            per_t.setdefault(T, {})[sid] = vals
            n += 1
    return len({i for i in reg if i.startswith('rn-')})


# ------------------------------------------------------------------ 2. previsioni nei punti delle stazioni
def indici(reg):
    lat, lon = F._GL['lat'], F._GL['lon']
    ids = sorted(reg)
    iy, ix, ok = [], [], []
    for i in ids:
        la, lo = reg[i]['la'], reg[i]['lo']
        y = int(np.argmin(np.abs(lat - la)))
        x = int(np.argmin(np.abs(lon - lo)))
        iy.append(y)
        ix.append(x)
        ok.append(abs(lat[y] - la) < 0.03 and abs(lon[x] - lo) < 0.03)
    return ids, np.array(iy), np.array(ix), np.array(ok)


def campiona(z, iy, ix, ok):
    v = np.asarray(z, dtype=np.float64)[iy, ix]
    return [round(float(a), 2) if (o and np.isfinite(a)) else None for a, o in zip(v, ok)]


def previsioni(arch, reg):
    if not reg:
        print('nessuna stazione nel registro: salto le previsioni')
        return
    mod = F.run_modelli()
    print('run disponibili:', {k: v['run'].strftime('%d %Hz') for k, v in mod.items()})
    daFare = []
    for k, info in mod.items():
        if k == 'icch1b':
            continue
        run = info['run']
        if k in ('icond2', 'icch1') and run.hour % 6:
            continue
        p = os.path.join(arch, 'prev', '%s_%s.json' % (k, run.strftime('%Y%m%d%H')))
        if os.path.exists(p):
            continue
        daFare.append((k, info, p))
    if not daFare:
        print('previsioni: niente di nuovo')
        return
    F._griglia()
    if any(k == 'icch1' for k, _, _ in daFare):
        C.prepara_griglia()
        if (len(C._GR['glat']), len(C._GR['glon'])) != F._GL['forma']:
            raise RuntimeError('le griglie di ICON-D2 e ICON-CH1 non coincidono')
    ids, iy, ix, ok = indici(reg)
    for k, info, p in daFare:
        t0 = time.time()
        leads = list(range(3, info['max'] + 1, 3))
        if k == 'icon2i':
            try:
                info['campi'] = I2.leggi_ore(info['url'], info['run'], set(leads))
            except Exception as e:  # noqa
                print('  AVVISO: ICON-2I non letto: %s' % e)
                continue
        cum = {}
        for h in leads:
            try:
                cum[str(h)] = campiona(F.leggi_cum(k, info, h), iy, ix, ok)
            except Exception as e:  # noqa
                print('  AVVISO: %s +%d: %s' % (k, h, str(e)[:120]))
        if len(cum) < max(4, len(leads) // 2):
            print('  %s: troppe ore mancanti (%d su %d): non salvo' % (k, len(cum), len(leads)))
            continue
        scrivi(p, {'modello': k, 'run': info['run'].strftime('%Y%m%d%H'), 'ids': ids, 'cum': cum})
        print('  salvato %s: %d ore in %.0f s' % (os.path.basename(p), len(cum), time.time() - t0))


# ------------------------------------------------------------------ 3. pulizia
def pulisci(arch):
    lim = (datetime.now(timezone.utc) - timedelta(days=GIORNI)).strftime('%Y%m%d%H')
    for sub in ('oss', 'prev'):
        d = os.path.join(arch, sub)
        if not os.path.isdir(d):
            continue
        for n in os.listdir(d):
            t = n.split('.')[0].split('_')[-1]
            if t < lim:
                os.remove(os.path.join(d, n))


def main():
    arch = sys.argv[1] if len(sys.argv) > 1 else 'archivio-verifica'
    os.makedirs(arch, exist_ok=True)
    reg = osservazioni(arch)
    try:
        previsioni(arch, reg)
    except Exception as e:  # noqa
        import traceback
        print('previsioni: ERRORE', e)
        traceback.print_exc()
    pulisci(arch)


if __name__ == '__main__':
    main()
