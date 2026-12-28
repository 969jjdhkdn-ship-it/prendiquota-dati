#!/usr/bin/env python3
"""Pioggia oraria delle stazioni MeteoNetwork e ilmeteo.it, ricavata dall'intensita' (mm/h) che il sito legge gia' ogni 15 minuti
(ilmeteo.it) o ogni 2 minuti (MeteoNetwork, via API ufficiale).

Non fa richieste dirette a ilmeteo.it o a MeteoNetwork: legge i file che il sito ha gia' pubblicato
(rami dati-ilmeteo e dati-meteonetwork).
Per ogni stazione somma l'intensita' media tra due letture consecutive moltiplicata per il tempo trascorso e la assegna
all'ora (UTC) giusta. Le ore con buchi nelle letture (piu' di 40 minuti senza dati) vengono segnate come non valide.
E' una STIMA, meno precisa di un pluviometro a vaschetta ma utile con tante stazioni.
Uso:  python accumula_pioggia.py STATO.json   (legge e riscrive lo stato)
"""
import json, os, sys, time, urllib.request
from datetime import datetime, timezone, timedelta

FONTI = (
    'https://raw.githubusercontent.com/969jjdhkdn-ship-it/prendiquota-dati/dati-ilmeteo/ilmeteo.json',
    'https://raw.githubusercontent.com/969jjdhkdn-ship-it/prendiquota-dati/dati-meteonetwork/meteonetwork.json',
)
BOX = (43.5, 6.4, 47.2, 11.2)         # lat min, lon min, lat max, lon max: Piemonte, Valle d'Aosta, Lombardia e dintorni
ORE_TENUTE = 36
BUCO_MIN = 40


def scarica_una(url):
    err = None
    for _ in range(4):
        try:
            req = urllib.request.Request(url + '?x=%d' % int(time.time()), headers={'User-Agent': 'prendiquota-accumulo', 'Cache-Control': 'no-cache'})
            return json.loads(urllib.request.urlopen(req, timeout=60).read().decode('utf-8'))
        except Exception as e:  # noqa
            err = e
            time.sleep(3)
    print('ATTENZIONE: salto', url, err)
    return None


def scarica():
    """Unisce le stazioni di tutte le fonti (ilmeteo.it + MeteoNetwork) in un unico elenco."""
    stazioni = []
    ok = False
    for url in FONTI:
        doc = scarica_una(url)
        if doc:
            ok = True
            stazioni += doc.get('stazioni', [])
    if not ok:
        raise RuntimeError('nessuna fonte disponibile')
    return {'stazioni': stazioni}


def chiave_ora(d):
    return d.strftime('%Y%m%d%H')


def aggiungi(st, t0, t1, mm, valido):
    """Distribuisce mm (o segna come non valido) sulle ore comprese tra t0 e t1, in proporzione al tempo."""
    tot = (t1 - t0).total_seconds()
    if tot <= 0:
        return
    t = t0
    while t < t1:
        fine = min(t1, t.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
        k = chiave_ora(t)
        if not valido:
            st['h'][k] = -1
        elif st['h'].get(k) != -1:
            st['h'][k] = round(st['h'].get(k, 0.0) + mm * (fine - t).total_seconds() / tot, 3)
        t = fine


def aggiorna(stato, doc):
    ora = datetime.now(timezone.utc)
    n_agg = 0
    for s in doc.get('stazioni', []):
        la, lo = s.get('la'), s.get('lo')
        if la is None or lo is None or not (BOX[0] <= la <= BOX[2] and BOX[1] <= lo <= BOX[3]):
            continue
        if not s.get('o'):
            continue
        try:
            o = datetime.strptime(s['o'], '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        pr = s.get('pr')
        if pr is not None and not (0 <= pr <= 250):
            pr = None
        k = '%s|%.4f|%.4f' % ((s.get('n') or '')[:40], la, lo)
        st = stato['st'].get(k)
        if st is None:
            st = stato['st'][k] = {'n': s.get('n'), 'la': la, 'lo': lo, 'rete': s.get('r') or s.get('f'), 'h': {}, 'o': None, 'pr': None}
        ultimo = datetime.strptime(st['o'], '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc) if st['o'] else None
        if ultimo is not None and o <= ultimo:
            continue
        if ultimo is not None:
            dmin = (o - ultimo).total_seconds() / 60.0
            if dmin > BUCO_MIN or st['pr'] is None or pr is None:
                aggiungi(st, ultimo, o, 0.0, False)
            else:
                aggiungi(st, ultimo, o, (st['pr'] + pr) / 2.0 * dmin / 60.0, True)
            n_agg += 1
        st['o'], st['pr'] = o.strftime('%Y-%m-%dT%H:%M:%SZ'), pr
    lim = chiave_ora(ora - timedelta(hours=ORE_TENUTE))
    for k in list(stato['st']):
        st = stato['st'][k]
        st['h'] = {h: v for h, v in st['h'].items() if h >= lim}
        if st['o'] and (ora - datetime.strptime(st['o'], '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)) > timedelta(hours=ORE_TENUTE):
            del stato['st'][k]
    stato['aggiornato'] = ora.strftime('%Y-%m-%dT%H:%MZ')
    print('accumulo: %d stazioni seguite, %d aggiornate' % (len(stato['st']), n_agg))


def main():
    p = sys.argv[1] if len(sys.argv) > 1 else 'stato-pioggia.json'
    try:
        stato = json.load(open(p))
        if 'st' not in stato:
            raise ValueError
    except Exception:  # noqa
        stato = {'st': {}}
    aggiorna(stato, scarica())
    json.dump(stato, open(p, 'w'), separators=(',', ':'), ensure_ascii=False)


if __name__ == '__main__':
    main()
