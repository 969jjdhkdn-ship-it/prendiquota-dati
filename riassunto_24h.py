#!/usr/bin/env python3
"""Prendi Quota - PREVISIONE automatica per le prossime 24 ore (da adesso in avanti) sul Nord Italia.

Nessuna intelligenza artificiale e nessuna chiave: legge i numeri del modello ICON-D2 (DWD, dati aperti)
e li trasforma in 2-4 righe con regole fisse (soglie e frasi). Scrive CARTELLA/riassunto.json.

Uso: python riassunto_24h.py CARTELLA_USCITA
"""
import json, math, os, sys
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import numpy as np

ROMA = ZoneInfo('Europe/Rome')
GIORNI = ['lunedì', 'martedì', 'mercoledì', 'giovedì', 'venerdì', 'sabato', 'domenica']


# ------------------------------------------------------------------ testo (regole)
def fascia(h):
    if h < 6: return 'nella notte'
    if h < 12: return 'in mattinata'
    if h < 15: return 'verso mezzogiorno'
    if h < 19: return 'nel pomeriggio'
    if h < 23: return 'in serata'
    return 'nella notte'


def elenca(v):
    v = list(v)
    if len(v) <= 1: return ''.join(v)
    return ', '.join(v[:-1]) + ' e ' + v[-1]


def intensita(mm):
    if mm < 5: return 'deboli'
    if mm < 20: return 'moderate'
    if mm < 50: return 'abbondanti'
    return 'molto abbondanti'


def componi(d):
    """d: numeri gia' calcolati (vedi calcola). Restituisce le righe di testo: stabilita', evoluzione, zero termico, avvisi."""
    righe = []
    p = d.get('pioggia')
    if p:
        fr = p['frazione']
        reg = sorted(p['regioni'], key=lambda r: -r[1])
        bagn = [r[0] for r in reg if r[3] >= 0.15 or r[1] >= 1.0]
        secche = [r[0] for r in reg if r[3] < 0.05 and r[1] < 0.3]
        mx = max([r[2] for r in reg] + [0])
        if fr < 0.03 and p['massimo'] < 3:
            t = 'Situazione stabile sul Nord Italia: nelle prossime 24 ore non sono attese precipitazioni di rilievo.'
        elif fr < 0.15:
            t = 'Tempo in prevalenza stabile sul Nord Italia'
            if bagn:
                t += ', con qualche precipitazione %s su %s' % (intensita(mx).replace('deboli','debole').replace('moderate','moderata').replace('abbondanti','abbondante'), elenca(bagn[:3]))
            else:
                t += ', con qualche piovasco isolato'
            if secche:
                t += ' e asciutto sul resto del territorio'
            t += '.'
        elif fr < 0.40:
            t = 'Tempo variabile sul Nord Italia, con precipitazioni %s sparse' % intensita(mx)
            if bagn:
                t += ', soprattutto su %s' % elenca(bagn[:4])
            if secche:
                t += ', mentre restano asciutti %s' % elenca(secche[:3])
            t += '.'
        else:
            t = 'Tempo instabile su gran parte del Nord Italia, con precipitazioni %s diffuse' % intensita(mx)
            if bagn:
                t += ', in particolare su %s' % elenca(bagn[:4])
            if secche:
                t += '; più asciutto su %s' % elenca(secche[:2])
            t += '.'
        righe.append(t)
        # evoluzione nel corso delle 24 ore
        if fr >= 0.03 or p['massimo'] >= 3:
            a, b2 = p.get('prima', 0.0), p.get('dopo', 0.0)
            ev = None
            if a + b2 > 0.2:
                if b2 > 2 * a + 0.2: ev = 'Il tempo tende a peggiorare nella seconda parte del periodo'
                elif a > 2 * b2 + 0.2: ev = 'Le precipitazioni si attenuano nella seconda parte del periodo, con tendenza a un miglioramento'
                else: ev = 'La situazione resta mediamente invariata nel corso delle 24 ore'
            if ev:
                if p.get('picco') is not None:
                    ev += ' (momento più instabile: %s)' % fascia(p['picco'])
                if p['massimo'] >= 10:
                    ev += '. Le punte più alte arrivano a circa %d mm in 24 ore' % round(p['massimo'])
                righe.append(ev + '.')
            if p.get('neve'):
                righe[-1] = righe[-1].rstrip('.') + '. Sopra i %d m circa la precipitazione cade come neve.' % p['neve'] if ev else righe[-1]
    z = d.get('zero')
    if z:
        a, b2 = z['inizio'], z['fine']
        if max(a, b2) < 300:
            s = 'Zero termico vicino al suolo: neve fino a quote molto basse'
        else:
            s = 'Zero termico attorno a %d m' % (round(a / 100) * 100)
            if abs(b2 - a) >= 300:
                s += ', %s verso i %d m' % ('in salita' if b2 > a else 'in discesa', round(b2 / 100) * 100)
        righe.append(s + '.')
    # avvisi, solo se ci sono fatti rilevanti
    avv = []
    w = d.get('vento')
    if w and w['raffica'] >= 50:
        avv.append('vento %s, con raffiche fino a %d km/h (%s)' % ('molto forte' if w['raffica'] >= 90 else 'forte', w['raffica'], w['citta']))
    t = d.get('temp')
    if t and abs(t['fine'] - t['inizio']) >= 4:
        avv.append('temperature in %s di circa %d gradi' % ('netto aumento' if t['fine'] > t['inizio'] else 'netto calo', round(abs(t['fine'] - t['inizio']))))
    if avv:
        righe.append('Da segnalare: ' + ' e '.join(avv) + '.')
    return righe


# ------------------------------------------------------------------ calcolo dai campi del modello
def calcola(c, passi, lat, lon, ore_loc):
    """c: {'tp': {passo: 2D}, 't2': {...}, 'raff': {...}, 'zero': {...}}; passi: lista di passi (ore dal run); ore_loc: ora locale di ogni passo."""
    from mappe_icond2 import REGIONI, CITTA
    d = {}
    LA, LO = np.meshgrid(lat, lon, indexing='ij')
    nord = REGIONI['nord'][1]
    mnord = (LO >= nord[0]) & (LO <= nord[1]) & (LA >= nord[2]) & (LA <= nord[3])

    def idx(la, lo):
        return int(np.abs(lat - la).argmin()), int(np.abs(lon - lo).argmin())
    pt = [(n, idx(la, lo)) for n, la, lo in CITTA]

    # pioggia: TOT_PREC e' cumulata dall'inizio del run
    if c.get('tp'):
        p0, p1 = passi[0], passi[-1]
        tot = np.nan_to_num(c['tp'][p1] - c['tp'][p0], nan=0.0)
        tot[tot < 0] = 0
        base = mnord & np.isfinite(c['tp'][p1])
        fr = float((tot[base] >= 1.0).mean()) if base.any() else 0.0
        reg = []
        for k, (nome, (a, b, la0, la1)) in REGIONI.items():
            if k == 'nord': continue
            m = (LO >= a) & (LO <= b) & (LA >= la0) & (LA <= la1) & base
            if m.any():
                reg.append((nome, float(tot[m].mean()), float(np.percentile(tot[m], 95)), float((tot[m] >= 1).mean())))
        bins = []
        for i in range(len(passi) - 1):
            x = np.nan_to_num(c['tp'][passi[i + 1]] - c['tp'][passi[i]], nan=0.0)
            x[x < 0] = 0
            bins.append(float(x[base].mean()) if base.any() else 0.0)
        picco = None
        if bins and max(bins) > 0.05 and fr >= 0.03:
            i = int(np.argmax(bins))
            picco = (ore_loc[i] + ore_loc[i + 1]) / 2 % 24
        mezzo = len(bins) // 2
        d['pioggia'] = {'frazione': fr, 'prima': float(sum(bins[:mezzo])), 'dopo': float(sum(bins[mezzo:])),
                        'regioni': reg,
                        'massimo': float(np.percentile(tot[base], 99.5)) if base.any() else 0.0,
                        'picco': picco}
        if c.get('zero') and fr >= 0.03:
            zz = np.nanmedian(c['zero'][passi[len(passi) // 2]][mnord])
            if np.isfinite(zz) and zz < 1500:
                d['pioggia']['neve'] = int(round(max(zz - 300, 0) / 100) * 100)
    # temperatura sulle citta' (pianura e fondovalle)
    if c.get('t2'):
        serie = {n: [float(c['t2'][s][i, j]) - 273.15 for s in passi] for n, (i, j) in pt}
        serie = {n: v for n, v in serie.items() if np.all(np.isfinite(v))}
        if serie:
            mn = min(serie, key=lambda n: min(serie[n]))
            mx = max(serie, key=lambda n: max(serie[n]))
            medie0 = float(np.mean([v[0] for v in serie.values()]))
            medie1 = float(np.mean([v[-1] for v in serie.values()]))
            d['temp'] = {'min': min(serie[mn]), 'min_c': mn, 'max': max(serie[mx]), 'max_c': mx,
                         'inizio': medie0, 'fine': medie1}
    # vento: raffiche massime sulle citta'
    if c.get('raff'):
        best, bc, bs = 0.0, None, None
        for s in passi[1:]:
            for n, (i, j) in pt:
                v = float(c['raff'][s][i, j]) * 3.6
                if np.isfinite(v) and v > best:
                    best, bc, bs = v, n, s
        if bc:
            k = passi.index(bs)
            ora = (ore_loc[k - 1] + ore_loc[k]) / 2 % 24
            d['vento'] = {'raffica': int(round(best / 5) * 5), 'citta': bc, 'picco': ora}
    if c.get('zero'):
        z0 = np.nanmedian(c['zero'][passi[0]][mnord])
        z1 = np.nanmedian(c['zero'][passi[-1]][mnord])
        if np.isfinite(z0) and np.isfinite(z1):
            d['zero'] = {'inizio': float(z0), 'fine': float(z1)}
    return d


# ------------------------------------------------------------------ scarico
def main():
    out = sys.argv[1] if len(sys.argv) > 1 else 'uscita-riassunto'
    os.makedirs(out, exist_ok=True)
    import mappe_icond2 as M
    base = M.BASE
    var = {'tp': base + 'TOT_PREC/r/', 't2': base + 'T_2M/r/', 'raff': base + 'VMAX_10M/r/', 'zero': base + 'HZEROCL/r/'}
    elenchi = {k: M.run_elenco(u) for k, u in var.items()}
    comuni = set(elenchi['tp']) & set(elenchi['t2'])
    if not comuni:
        sys.exit('nessun run comune trovato')
    adesso = datetime.now(timezone.utc)
    run = None
    for r in sorted(comuni, reverse=True):
        rd = datetime.strptime(r, '%Y%m%d%H').replace(tzinfo=timezone.utc)
        s0 = int(math.ceil((adesso - rd).total_seconds() / 3600 / 3.0 - 0.34)) * 3  # primo passo non nel passato
        s0 = max(0, min(s0, 24))
        passi = list(range(s0, s0 + 25, 3))
        ok = True
        for k in ('tp', 't2'):
            f = set(M.elenco(elenchi[k][r]))
            if any(M.nome_passo(h) not in f for h in passi):
                ok = False
        if ok:
            run, run_dt = r, rd
            break
    if not run:
        sys.exit('nessun run completo')
    print('run', run, 'passi', passi)
    campi = {}
    for k in var:
        if run not in elenchi[k]:
            continue
        try:
            f = set(M.elenco(elenchi[k][run]))
        except Exception as e:  # noqa
            print(k, 'non leggibile', e); continue
        ps = passi if k != 'raff' else passi
        need = [h for h in ps if h > 0] if k in ('raff', 'tp') else ps
        if any(M.nome_passo(h) not in f for h in need):
            print(k, 'incompleto, salto'); continue
        campi[k] = {}
        try:
            for h in ps:
                if k in ('raff', 'tp') and h == 0:
                    continue
                la, lo, v = M.leggi_grib(elenchi[k][run] + M.nome_passo(h))
                campi[k][h] = v
        except Exception as e:  # noqa
            print(k, 'errore', e); campi.pop(k, None)
    if 'tp' in campi and 0 in passi:  # all'inizio del run la pioggia accumulata e' zero
        campi['tp'][0] = np.zeros_like(campi['tp'][passi[1]])
    ore_loc = [(run_dt + timedelta(hours=h)).astimezone(ROMA).hour + (run_dt + timedelta(hours=h)).astimezone(ROMA).minute / 60 for h in passi]
    # le ore locali devono crescere: le porto in scala continua
    cont, prev, add = [], None, 0
    for h in ore_loc:
        if prev is not None and h + add < prev:
            add += 24
        cont.append(h + add); prev = cont[-1]
    d = calcola(campi, passi, la, lo, cont)
    righe = componi(d)
    t0 = (run_dt + timedelta(hours=passi[0])).astimezone(ROMA)
    t1 = (run_dt + timedelta(hours=passi[-1])).astimezone(ROMA)
    ris = {'emesso': adesso.strftime('%Y-%m-%dT%H:%MZ'), 'run': run,
           'da': t0.strftime('%Y-%m-%dT%H:%M'), 'a': t1.strftime('%Y-%m-%dT%H:%M'),
           'da_txt': '%s %d %02d:00' % (GIORNI[t0.weekday()], t0.day, t0.hour),
           'a_txt': '%s %d %02d:00' % (GIORNI[t1.weekday()], t1.day, t1.hour),
           'righe': righe, 'fonte': 'DWD ICON-D2'}
    with open(os.path.join(out, 'riassunto.json'), 'w', encoding='utf-8') as f:
        json.dump(ris, f, ensure_ascii=False)
    print(json.dumps(ris, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
