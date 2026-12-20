#!/usr/bin/env python3
"""Confronta la pioggia prevista (prev/) con quella misurata dalle stazioni ARPA Lombardia (oss/) e scrive risultati.json.
Uso:  python valuta_verifica.py cartella_archivio"""
import json, os, sys
from datetime import datetime, timezone, timedelta
import numpy as np

FINESTRE = [6, 12, 24]
CLASSI = [('0-12', 0, 12), ('12-24', 12, 24), ('24-48', 24, 48)]
NOMI = {'icond2': 'ICON-D2', 'icch1': 'ICON-CH1', 'icon2i': 'ICON-2I', 'media': 'Media (Frullatore)'}
SOGLIE = [1.0, 5.0]


def leggi(p, d):
    try:
        return json.load(open(p))
    except Exception:  # noqa
        return d


def dt(s):
    return datetime.strptime(s, '%Y%m%d%H').replace(tzinfo=timezone.utc)


def finestra(cum, L, w):
    """Pioggia prevista nelle w ore che finiscono a +L ore dall'inizio del run (cum: {ora: [mm per stazione]}); None se non calcolabile."""
    a = cum.get(str(L))
    if a is None:
        return None
    if L - w == 0:
        b = [0.0] * len(a)
    else:
        b = cum.get(str(L - w))
        if b is None:
            return None
    return [None if (x is None or y is None) else max(0.0, x - y) for x, y in zip(a, b)]


def statistiche(coppie):
    if not coppie:
        return None
    o = np.array([c[0] for c in coppie])
    f = np.array([c[1] for c in coppie])
    r = {'n': int(len(o)), 'oss': round(float(o.mean()), 2), 'prev': round(float(f.mean()), 2),
         'bias': round(float((f - o).mean()), 2), 'mae': round(float(np.abs(f - o).mean()), 2),
         'rmse': round(float(np.sqrt(((f - o) ** 2).mean())), 2)}
    r['corr'] = round(float(np.corrcoef(o, f)[0, 1]), 2) if len(o) > 5 and o.std() > 0 and f.std() > 0 else None
    for s in SOGLIE:
        a, b = o >= s, f >= s
        hit, mis, fa = int((a & b).sum()), int((a & ~b).sum()), int((~a & b).sum())
        r['pod%d' % s] = round(hit / (hit + mis), 2) if hit + mis >= 5 else None      # quante volte ha previsto la pioggia che e' caduta
        r['far%d' % s] = round(fa / (hit + fa), 2) if hit + fa >= 5 else None          # quante volte ha previsto pioggia che non e' caduta
    return r


def raccogli(prev, oss, reg, ambito):
    """Coppie (misurata, prevista) per ogni (finestra, classe, modello) e gruppi per il confronto alla pari. ambito: 'tutte', 'arpa' o 'reti'."""
    ammessa = (lambda sid: True) if ambito == 'tutte' else (lambda sid: reg.get(sid, {}).get('rete') == ambito)
    tutti, gruppi = {}, {}
    for j in prev:
        run = dt(j['run'])
        ids = j['ids']
        for T, ob in oss.items():
            L = int(round((T - run).total_seconds() / 3600.0))
            if L < 6 or L > 48:
                continue
            for wi, w in enumerate(FINESTRE):
                if L < w:
                    continue
                fc = finestra(j['cum'], L, w)
                if fc is None:
                    continue
                cl = next((c for c in CLASSI if c[1] < L <= c[2]), None)
                if cl is None:
                    continue
                coppie = []
                for i, sid in enumerate(ids):
                    v = ob.get(sid)
                    if v is None or v[wi] is None or fc[i] is None or not ammessa(sid):
                        continue
                    coppie.append((sid, float(v[wi]), float(fc[i])))
                if not coppie:
                    continue
                tutti.setdefault((w, cl[0], j['modello']), []).extend((a, b) for _, a, b in coppie)
                gruppi.setdefault((j['run'], T, w, cl[0]), {})[j['modello']] = {sid: (a, b) for sid, a, b in coppie}
    return tutti, gruppi


def tabelle(tutti, gruppi):
    righe = []
    for (w, cl, mod), cp in sorted(tutti.items()):
        s = statistiche(cp)
        if s:
            righe.append(dict(s, finestra=w, classe=cl, modello=mod, nome=NOMI.get(mod, mod)))
    # confronto alla pari: solo dove ci sono tutti e tre i modelli (stesso run, stessa ora, stesse stazioni) + la loro media
    equo = {}
    for (run, T, w, cl), mods in gruppi.items():
        if not all(m in mods for m in ('icond2', 'icch1', 'icon2i')):
            continue
        comuni = set(mods['icond2']) & set(mods['icch1']) & set(mods['icon2i'])
        for sid in comuni:
            o = mods['icond2'][sid][0]
            fs = [mods[m][sid][1] for m in ('icond2', 'icch1', 'icon2i')]
            for m, f in zip(('icond2', 'icch1', 'icon2i'), fs):
                equo.setdefault((w, cl, m), []).append((o, f))
            equo.setdefault((w, cl, 'media'), []).append((o, sum(fs) / 3.0))
    righe_equo = []
    for (w, cl, mod), cp in sorted(equo.items()):
        s = statistiche(cp)
        if s:
            righe_equo.append(dict(s, finestra=w, classe=cl, modello=mod, nome=NOMI.get(mod, mod)))
    return {'tutti': righe, 'equo': righe_equo}


def main():
    arch = sys.argv[1] if len(sys.argv) > 1 else 'archivio-verifica'
    reg = leggi(os.path.join(arch, 'stazioni.json'), {})
    oss = {}
    d = os.path.join(arch, 'oss')
    for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        oss[dt(n.split('.')[0])] = leggi(os.path.join(d, n), {})
    prev = []
    d = os.path.join(arch, 'prev')
    for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        j = leggi(os.path.join(d, n), None)
        if j:
            prev.append(j)
    ambiti = {}
    for amb in ('tutte', 'arpa', 'reti'):
        tutti, gruppi = raccogli(prev, oss, reg, amb)
        ambiti[amb] = tabelle(tutti, gruppi)
    giorni = sorted({T.strftime('%Y-%m-%d') for T in oss})
    n_staz = {'arpa': sum(1 for s in reg.values() if s.get('rete') == 'arpa'), 'reti': sum(1 for s in reg.values() if s.get('rete') == 'reti')}
    doc = {'aggiornato': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ'), 'giorni': giorni, 'stazioni': n_staz,
           'n_run': {m: sum(1 for j in prev if j['modello'] == m) for m in NOMI if m != 'media'},
           'n_istanti_oss': len(oss), 'ambiti': ambiti}
    json.dump(doc, open(os.path.join(arch, 'risultati.json'), 'w'), separators=(',', ':'), ensure_ascii=False)
    print('risultati: %s righe (tutte le stazioni), %d giorni di osservazioni, stazioni %s, run: %s' % (
        len(ambiti['tutte']['tutti']), len(giorni), n_staz, doc['n_run']))


if __name__ == '__main__':
    main()
