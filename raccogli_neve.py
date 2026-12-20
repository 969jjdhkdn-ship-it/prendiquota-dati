#!/usr/bin/env python3
"""Prendi Quota - neve al suolo dai nivometri delle reti regionali del Nord Italia.

Raccoglie l'ultimo valore di altezza neve (cm) da fonti aperte e scrive CARTELLA/neve/neve.json.
Nessuna chiave o password: solo servizi pubblici. Ogni fonte e' indipendente: se una non risponde, le altre vanno avanti.

Fonti attive:
  - Lombardia: ARPA Lombardia, Open Data Lombardia (dati.lombardia.it, Socrata)
  - Trentino: Meteotrentino, tramite l'Open Data Hub (mobility.api.opendatahub.com)
  - Alto Adige: Provincia autonoma di Bolzano, tramite l'Open Data Hub
Per aggiungere una regione: scrivere una funzione che restituisce una lista di stazioni
{n, la, lo, q, hs, ts} e aggiungerla alla lista FONTI in fondo al file.

Uso: python raccogli_neve.py CARTELLA_USCITA
"""
import json, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta

UA = {'User-Agent': 'PrendiQuota/1.0 (+https://prendiquota.com; meteo non commerciale)', 'Accept': 'application/json'}
ORE_MAX = 12          # i valori piu' vecchi di cosi' non vengono mostrati


def get_json(url, tentativi=3, timeout=60):
    ultimo = None
    for i in range(tentativi):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as e:           # noqa
            ultimo = e
            time.sleep(2 + 3 * i)
    raise RuntimeError(f'{url[:90]}... -> {ultimo}')


def valido(hs):
    """Altezza neve plausibile in cm. Piccoli negativi (rumore del sensore) diventano 0."""
    if hs is None:
        return None
    try:
        hs = float(hs)
    except Exception:
        return None
    if hs < -15 or hs > 1000:
        return None
    return round(max(hs, 0.0), 1)


# ---------------------------------------------------------------- Lombardia
def lombardia(adesso):
    base = 'https://www.dati.lombardia.it/resource/'
    q = urllib.parse.quote
    sens = get_json(base + 'nf78-nj6b.json?$select=idsensore,nomestazione,quota,lat,lng'
                    '&$where=' + q("tipologia='Altezza Neve' AND storico='N'") + '&$limit=2000')
    info = {}
    for s in sens:
        try:
            info[s['idsensore']] = (s['nomestazione'], float(s['lat']), float(s['lng']), float(s.get('quota') or 0))
        except Exception:
            continue
    if not info:
        raise RuntimeError('elenco sensori vuoto')
    # ARPA Lombardia pubblica l'ora solare (UTC+1): cerchiamo le ultime ORE_MAX ore con un po' di margine
    da = (adesso + timedelta(hours=1) - timedelta(hours=ORE_MAX + 1)).strftime('%Y-%m-%dT%H:%M:%S')
    ids = list(info)
    out = {}
    for i in range(0, len(ids), 60):
        blocco = ids[i:i + 60]
        elenco = ','.join("'" + x + "'" for x in blocco)
        w = q(f"idsensore in({elenco}) AND data > '{da}' AND stato='VA'")
        righe = get_json(base + '647i-nhxk.json?$select=idsensore,data,valore&$where=' + w + '&$order=data%20DESC&$limit=50000')
        for r in righe:
            if r['idsensore'] not in out:
                out[r['idsensore']] = r
    risultato = []
    for sid, r in out.items():
        hs = valido(r.get('valore'))
        if hs is None:
            continue
        nome, la, lo, quota = info[sid]
        t = datetime.strptime(r['data'][:19], '%Y-%m-%dT%H:%M:%S') - timedelta(hours=1)   # da ora solare a UTC
        risultato.append({'n': nome, 'la': la, 'lo': lo, 'q': quota, 'hs': hs, 'ts': t.strftime('%Y-%m-%dT%H:%MZ')})
    return risultato


# ---------------------------------------------------------------- Open Data Hub (Trentino e Alto Adige)
def odh(tipo, adesso):
    url = ('https://mobility.api.opendatahub.com/v2/flat,node/MeteoStation/' + tipo +
           '/latest?limit=-1&select=mvalue,mvalidtime,sname,scoordinate,sorigin&where=sactive.eq.true')
    d = get_json(url).get('data') or []
    limite = adesso - timedelta(hours=ORE_MAX)
    risultato = []
    for x in d:
        hs = valido(x.get('mvalue'))
        c = x.get('scoordinate') or {}
        if hs is None or 'x' not in c:
            continue
        try:
            t = datetime.strptime(x['mvalidtime'][:19], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
        except Exception:
            continue
        if t < limite:
            continue
        risultato.append({'n': x.get('sname', '?'), 'la': c['y'], 'lo': c['x'], 'q': None, 'hs': hs, 'ts': t.strftime('%Y-%m-%dT%H:%MZ')})
    return risultato


def trentino(adesso):
    return odh('snow_depth', adesso)


def alto_adige(adesso):
    return odh('snow-level', adesso)


# Regioni senza una fonte aperta verificata (da aggiungere qui sotto quando la si trova)
NON_DISPONIBILI = {
    'Piemonte': 'dati ARPA esistenti ma servizio con accesso protetto: fonte aperta da trovare',
    "Valle d'Aosta": 'dati solo in bollettini PDF: fonte aperta da trovare',
    'Veneto': 'dati sul sito ARPAV senza servizio scaricabile verificato',
    'Friuli Venezia Giulia': 'dati OSMER: servizio scaricabile da verificare',
}

FONTI = [
    ('Lombardia', lombardia, 'ARPA Lombardia (Open Data Lombardia)'),
    ('Trentino', trentino, 'Meteotrentino (Open Data Hub)'),
    ('Alto Adige', alto_adige, 'Provincia autonoma di Bolzano (Open Data Hub)'),
]


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else 'uscita-neve'
    os.makedirs(os.path.join(out, 'neve'), exist_ok=True)
    adesso = datetime.now(timezone.utc)
    stazioni, regioni = [], {}
    for nome, fn, fonte in FONTI:
        try:
            r = fn(adesso)
            for s in r:
                s['r'] = nome
            stazioni += r
            regioni[nome] = {'ok': True, 'n': len(r), 'fonte': fonte}
            print(f'{nome}: {len(r)} stazioni', flush=True)
        except Exception as e:                       # noqa
            regioni[nome] = {'ok': False, 'n': 0, 'fonte': fonte, 'nota': 'servizio non raggiungibile in questo momento'}
            print(f'{nome}: ERRORE {e}', flush=True)
    for nome, nota in NON_DISPONIBILI.items():
        regioni[nome] = {'ok': False, 'n': 0, 'nota': nota}
    if not stazioni:
        print('nessun dato: non aggiorno il file', flush=True)
        sys.exit(1)
    stazioni.sort(key=lambda s: -s['hs'])
    with open(os.path.join(out, 'neve', 'neve.json'), 'w', encoding='utf-8') as f:
        json.dump({'t': adesso.strftime('%Y-%m-%dT%H:%MZ'), 'ore_max': ORE_MAX, 'regioni': regioni, 'stazioni': stazioni},
                  f, ensure_ascii=False, separators=(',', ':'))
    print(f'totale {len(stazioni)} stazioni', flush=True)


if __name__ == '__main__':
    main()
