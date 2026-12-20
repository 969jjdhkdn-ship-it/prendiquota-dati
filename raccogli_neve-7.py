#!/usr/bin/env python3
"""Prendi Quota - neve al suolo dai nivometri delle reti regionali del Nord Italia.

Raccoglie l'ultimo valore di altezza neve (cm) da fonti aperte e scrive CARTELLA/neve/neve.json.
Nessuna chiave o password: solo servizi pubblici. Ogni fonte e' indipendente: se una non risponde, le altre vanno avanti.

Fonti attive:
  - Lombardia: ARPA Lombardia, Open Data Lombardia (dati.lombardia.it, Socrata)
  - Trentino: Meteotrentino, tramite l'Open Data Hub (mobility.api.opendatahub.com)
  - Alto Adige: Provincia autonoma di Bolzano, tramite l'Open Data Hub
  - Piemonte: ARPA Piemonte, API Realtime (utility.arpa.piemonte.it), nessuna chiave
  - Friuli Venezia Giulia: Protezione Civile Regione FVG, API aperta CC BY 4.0 (monitor.protezionecivile.fvg.it)
Per aggiungere una regione: scrivere una funzione che restituisce una lista di stazioni
{n, la, lo, q, hs, ts} e aggiungerla alla lista FONTI in fondo al file.

Uso: python raccogli_neve.py CARTELLA_USCITA
"""
import json, os, re, sys, time, urllib.parse, urllib.request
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


# ---------------------------------------------------------------- Piemonte
# ARPA Piemonte, "API Realtime" (utility.arpa.piemonte.it/api_realtime). Nessuna chiave richiesta.
# pie_anag = anagrafica stazioni (nome, coordinate, quota); pie_neve = altezza neve validata per stazione/giorno.
# E' un dato giornaliero (una lettura al mattino): la finestra di validita' e' piu' larga del solito (ORE_MAX_PIEMONTE).
ORE_MAX_PIEMONTE = 36


def piemonte(adesso):
    base = 'https://utility.arpa.piemonte.it/api_realtime/'
    anag = get_json(base + 'pie_anag')
    info = {}
    for a in anag:
        try:
            info[a['station_code']] = (str(a.get('name') or '?').title(), float(a['lat']), float(a['lng']), float(a.get('quote') or 0))
        except Exception:
            continue
    if not info:
        raise RuntimeError('anagrafica vuota')
    dati = get_json(base + 'pie_neve')
    ultimo = {}  # station_code -> (data, valore), teniamo solo la lettura piu' recente
    for r in dati:
        cod = r.get('station_code')
        if cod not in info or not r.get('date'):
            continue
        try:
            t = datetime.fromisoformat(r['date'])
        except Exception:
            continue
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        prec = ultimo.get(cod)
        if prec is None or t > prec[0]:
            ultimo[cod] = (t, r.get('validated_snow_height'))
    limite = adesso - timedelta(hours=ORE_MAX_PIEMONTE)
    risultato = []
    for cod, (t, v) in ultimo.items():
        hs = valido(v)
        if hs is None:
            continue
        t_utc = t.astimezone(timezone.utc)
        if t_utc < limite:
            continue
        nome, la, lo, quota = info[cod]
        risultato.append({'n': nome, 'la': la, 'lo': lo, 'q': quota, 'hs': hs, 'ts': t_utc.strftime('%Y-%m-%dT%H:%MZ')})
    if not risultato:
        raise RuntimeError('nessuna stazione piemontese con dato recente')
    return risultato


# ---------------------------------------------------------------- Friuli Venezia Giulia
# Protezione Civile della Regione FVG, API aperta con licenza CC BY 4.0 (monitor.protezionecivile.fvg.it).
# Nessuna chiave richiesta. Il sensore "NIVO" (id 23, nome "Nivometro") da' in una sola chiamata
# l'ultima misura di tutte le stazioni che lo possiedono.
def friuli(adesso):
    base = 'https://monitor.protezionecivile.fvg.it/api/'
    d = get_json(base + 'sensors/23/measures/latest')
    misure = d.get('measures') or []
    if not misure:
        raise RuntimeError('risposta senza misure')
    limite = adesso - timedelta(hours=ORE_MAX)
    from zoneinfo import ZoneInfo
    roma = ZoneInfo('Europe/Rome')
    risultato = []
    for m in misure:
        hs = valido(m.get('value'))
        if hs is None:
            continue
        try:
            t_loc = datetime.strptime(m['dt'][:19], '%Y-%m-%d %H:%M:%S').replace(tzinfo=roma)
        except Exception:
            continue
        t_utc = t_loc.astimezone(timezone.utc)
        if t_utc < limite:
            continue
        risultato.append({'n': m.get('station_name', '?'), 'la': m['lat'], 'lo': m['lon'], 'q': None,
                           'hs': hs, 'ts': t_utc.strftime('%Y-%m-%dT%H:%MZ')})
    if not risultato:
        raise RuntimeError('nessuna stazione FVG con dato recente')
    return risultato


# ---------------------------------------------------------------- Valle d'Aosta
# Bollettini orari "dettaglio dati stazioni" del Centro Funzionale regionale.
# Sono PDF pubblici, in tempo reale; li leggiamo con pypdf (testo, non immagini).
VDA_ZONE = ['A', 'B', 'C', 'D']
MESI_IT = {'gennaio': 1, 'febbraio': 2, 'marzo': 3, 'aprile': 4, 'maggio': 5, 'giugno': 6,
           'luglio': 7, 'agosto': 8, 'settembre': 9, 'ottobre': 10, 'novembre': 11, 'dicembre': 12}

RE_PAGINA = re.compile(
    r'DETTAGLIO DATI STAZIONI ULTIME ORE\s*\n'
    r'(\d{1,2}) (' + '|'.join(MESI_IT) + r') (\d{4}) - (\d{2}):(\d{2})\s*\n\s*([^\n]+?)\s*\n')
RE_QUOTA = re.compile(r'Quota:\s*(\d+\.?\d*)\s*m')
RE_COORD = re.compile(r'Coordinate WGS84:\s*latitudine\s*(\d+\.\d+)\s*;\s*longitudine\s*(\d+\.\d+)')
RE_RIGA = re.compile(r'^\s*(\d{1,2})\s*-\s*(\d{2}):(\d{2})[ \t]+([\-\d.]+)(?:[ \t]+([\-\d.]+))?\s*$', re.MULTILINE)


def _vda_un_pdf(zona, adesso):
    from pypdf import PdfReader
    import io
    url = 'https://cf.regione.vda.it/allegati/bollettini/dettaglio/nivometri_Zona_' + zona + '.pdf'
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        dati = r.read()
    testo = ''
    for pagina in PdfReader(io.BytesIO(dati)).pages:
        testo += (pagina.extract_text() or '') + '\n'
    pezzi = re.split(r"Torna all.indice", testo)
    limite = adesso - timedelta(hours=ORE_MAX)
    risultato = []
    for blocco in pezzi:
        m = RE_PAGINA.search(blocco)
        if not m:
            continue
        giorno_i, mese_i, anno_i, ore_i, min_i, nome = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5), m.group(6)
        mq = RE_QUOTA.search(blocco)
        mc = RE_COORD.search(blocco)
        quota = mq.group(1) if mq else None
        lat, lon = (mc.group(1), mc.group(2)) if mc else (None, None)
        if lat is None or lon is None:
            continue
        intestazione_dt = datetime(int(anno_i), MESI_IT[mese_i], int(giorno_i), int(ore_i), int(min_i), tzinfo=timezone.utc)
        migliore = None
        for rm in RE_RIGA.finditer(blocco):
            if rm.group(5) is None:
                continue              # una sola misura: e' temperatura, non c'e' il nivometro
            hs = valido(rm.group(5))
            if hs is None:
                continue
            giorno_r = int(rm.group(1))
            anno_r, mese_r = int(anno_i), MESI_IT[mese_i]
            if giorno_r > int(giorno_i) + 1:
                mese_r -= 1
                if mese_r < 1:
                    mese_r, anno_r = 12, anno_r - 1
            try:
                t = datetime(anno_r, mese_r, giorno_r, int(rm.group(2)), int(rm.group(3)), tzinfo=timezone.utc)
            except ValueError:
                continue
            if t > intestazione_dt + timedelta(hours=2):
                continue
            if migliore is None or t > migliore[0]:
                migliore = (t, hs)
        if migliore and migliore[0] >= limite:
            risultato.append({'n': nome.strip(), 'la': float(lat), 'lo': float(lon),
                               'q': float(quota) if quota else None, 'hs': migliore[1],
                               'ts': migliore[0].strftime('%Y-%m-%dT%H:%MZ')})
    return risultato


def valle_aosta(adesso):
    risultato = []
    errori = []
    for zona in VDA_ZONE:
        try:
            risultato += _vda_un_pdf(zona, adesso)
        except Exception as e:                    # noqa
            errori.append(f'{zona}: {e}')
    if not risultato:
        raise RuntimeError('nessuna stazione VdA letta; ' + '; '.join(errori[:2]))
    return risultato


# ---------------------------------------------------------------- Veneto
def veneto(adesso):
    url = 'https://api.arpa.veneto.it/REST/v1/meteo_meteogrammi?coordcd=20002&orario=0&rete=MGRAMMI'
    d = get_json(url)
    if not d.get('success'):
        raise RuntimeError('ARPAV: risposta senza successo')
    limite = adesso - timedelta(hours=ORE_MAX)
    risultato = []
    for x in d.get('data') or []:
        hs = valido(x.get('valore'))
        if hs is None:
            continue
        try:
            t = datetime.strptime(x['dataora'][:19], '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc)
        except Exception:
            continue
        if t < limite:
            continue
        risultato.append({'n': x.get('nome_stazione', '?'), 'la': x['latitudine'], 'lo': x['longitudine'],
                           'q': x.get('quota'), 'hs': hs, 'ts': t.strftime('%Y-%m-%dT%H:%MZ')})
    if not risultato:
        raise RuntimeError('nessuna stazione ARPAV con dato recente')
    return risultato


# Regioni senza una fonte aperta verificata (da aggiungere qui sotto quando la si trova)
NON_DISPONIBILI = {}

FONTI = [
    ('Lombardia', lombardia, 'ARPA Lombardia (Open Data Lombardia)'),
    ('Trentino', trentino, 'Meteotrentino (Open Data Hub)'),
    ('Alto Adige', alto_adige, 'Provincia autonoma di Bolzano (Open Data Hub)'),
    ('Piemonte', piemonte, 'ARPA Piemonte - API Realtime (dati aperti)'),
    ('Friuli Venezia Giulia', friuli, 'Protezione Civile Regione FVG (dati aperti CC BY 4.0)'),
    ("Valle d'Aosta", valle_aosta, 'Centro Funzionale regionale - Regione Autonoma Valle d\'Aosta'),
    ('Veneto', veneto, 'ARPAV (dati aperti)'),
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
            regioni[nome] = {'ok': False, 'n': 0, 'fonte': fonte, 'nota': 'servizio non raggiungibile in questo momento', 'errore': str(e)[:200]}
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
