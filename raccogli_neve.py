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


# ---------------------------------------------------------------- Friuli Venezia Giulia
# Stazioni nivometriche ARPA FVG - OSMER e GRN (dati aperti, CC BY). Elenco con coordinate dall'anagrafe OSMER.
FVG_STAZIONI = [
    ('A464', 'Andreis', 46.1989, 12.6118, 455),
    ('A409', 'Baldass', 46.2423, 12.573, 1817),
    ('C445', 'Bivacco Bianchi', 46.4562, 13.2487, 1685),
    ('A603', 'Candaglia', 46.0641, 12.4429, 1258),
    ('C236', 'Casera Del Mestri', 46.4813, 13.1412, 1515),
    ('C104', 'Casera Pieltinis', 46.4841, 12.723, 1742),
    ('A410', 'Casera Podestine', 46.2973, 12.6018, 1015),
    ('A411', 'Casera Pradut', 46.2558, 12.564, 1425),
    ('C208', 'Casera Zoufplan bassa', 46.5574, 12.9836, 1671),
    ('C235', 'Cason di Lanza', 46.5679, 13.1686, 1554),
    ('C103', 'Chiansaveit', 46.452, 12.6269, 1710),
    ('A401', 'Cimolais', 46.2856, 12.4408, 650),
    ('A417', 'Claut Tre Pini', 46.2636, 12.5002, 563),
    ('C420', 'Coritis', 46.3479, 13.3922, 641),
    ('ENE', 'Enemonzo', 46.4104, 12.8625, 438),
    ('B001', 'Erto e Casso', 46.2777, 12.3706, 851),
    ('A414', 'Forcella Savalons', 46.3493, 12.4858, 1935),
    ('FSP', 'Forni di Sopra', 46.4098, 12.5937, 845),
    ('V013', 'Fusine Alpe del Lago', 46.4668, 13.6621, 1007),
    ('V005', 'Fusine Valico', 46.496, 13.6869, 849),
    ('N108', 'Gran Monte', 46.2907, 13.3508, 1422),
    ('C412', 'Livinal Lunc', 46.3751, 13.4697, 1837),
    ('C307', 'Malga Acomizza', 46.5482, 13.5154, 1729),
    ('C032', 'Malga Chiampiuz', 46.3512, 12.679, 1710),
    ('C467', 'Malga Cjariguart', 46.3602, 13.1877, 1666),
    ('C206', 'Malga Plotta', 46.5943, 12.8998, 1983),
    ('A204', 'Malga Rest', 46.3482, 12.7985, 1520),
    ('A226', 'Malga Valine', 46.2359, 12.6761, 1346),
    ('N417', 'Malghe Mersino', 46.2123, 13.5243, 1479),
    ('C603', 'Monte Prat', 46.2411, 12.9932, 776),
    ('N101', 'Musi', 46.3073, 13.2726, 523),
    ('A467', 'Pala Barzana', 46.196, 12.6591, 845),
    ('C203', 'Paluzza', 46.5281, 13.012, 578),
    ('C338', 'Passo Pramollo', 46.5597, 13.2751, 1530),
    ('V008', 'Passo Predil', 46.4188, 13.5738, 1148),
    ('C154', 'Pesariis', 46.5219, 12.7752, 710),
    ('PIA', 'Piancavallo', 46.1149, 12.5244, 1275),
    ('C207', 'Pramosio', 46.5873, 13.0293, 1522),
    ('A422', 'Prescudin', 46.1928, 12.489, 640),
    ('B004', 'Rifugio Maniago', 46.3207, 12.3937, 1717),
    ('A415', 'Rifugio Pordenone', 46.3787, 12.4893, 1173),
    ('A416', 'Rifugio Pussa', 46.3452, 12.591, 925),
    ('C211', 'Rifugio Tamai', 46.5014, 12.9316, 1710),
    ('C100', 'Sauris di Sopra', 46.4673, 12.682, 1414),
    ('C052', 'Sella Chianzutan', 46.3589, 12.9403, 954),
    ('C361', 'Sella di Sompdogna', 46.4622, 13.4485, 1392),
    ('C164', 'Stadio Biathlon Piani di Luzza', 46.5705, 12.7466, 1045),
    ('TAR', 'Tarvisio', 46.5108, 13.5519, 724),
    ('V001', 'Tarvisio', 46.5044, 13.5939, 725),
    ('A202', 'Tramonti di Sotto', 46.2982, 12.7931, 370),
    ('A601', 'Val Sughet', 46.1181, 12.5058, 1704),
    ('C301', 'Val Ugovizza', 46.5432, 13.4749, 1146),
    ('C009', 'Varmost M.te Simone', 46.4548, 12.5602, 1870),
]


def friuli(adesso):
    from concurrent.futures import ThreadPoolExecutor
    from zoneinfo import ZoneInfo
    roma = ZoneInfo('Europe/Rome')
    limite = adesso - timedelta(hours=ORE_MAX)

    errori = []

    def una(st):
        cod, nome, la, lo, q = st
        url = 'https://www.meteo.fvg.it/ajax/getData4graphNeve.php?stazione=' + cod + '&n=8&delta_t=3600'
        try:
            req = urllib.request.Request(url, headers={
                'User-Agent': 'Mozilla/5.0 (compatible; PrendiQuota/1.0; +https://prendiquota.com)',
                'Accept': 'application/json, text/javascript, */*; q=0.01',
                'X-Requested-With': 'XMLHttpRequest',
                'Referer': 'https://www.meteo.fvg.it/neve.php'})
            with urllib.request.urlopen(req, timeout=40) as r:
                serie = json.loads(r.read().decode('utf-8')).get('HS') or []
        except Exception as e:                     # noqa
            errori.append(str(e)[:120])
            return None
        for ms, v in reversed(serie):
            hs = valido(v)
            if hs is None:
                continue
            # l'orario del servizio e' ora locale scritta come se fosse UTC
            loc = datetime.fromtimestamp(ms / 1000, timezone.utc).replace(tzinfo=None).replace(tzinfo=roma)
            t = loc.astimezone(timezone.utc)
            if t > adesso + timedelta(minutes=30) or t < limite:
                return None
            return {'n': nome, 'la': la, 'lo': lo, 'q': q, 'hs': hs, 'ts': t.strftime('%Y-%m-%dT%H:%MZ')}
        return None

    with ThreadPoolExecutor(8) as ex:
        ris = [r for r in ex.map(una, FVG_STAZIONI) if r]
    if not ris:
        raise RuntimeError('nessuna stazione FVG con dato recente; ' + (errori[0] if errori else 'dati vecchi'))
    return ris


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
NON_DISPONIBILI = {
    'Piemonte': 'dati ARPA esistenti ma servizio con accesso protetto: fonte aperta da trovare',
}

FONTI = [
    ('Lombardia', lombardia, 'ARPA Lombardia (Open Data Lombardia)'),
    ('Trentino', trentino, 'Meteotrentino (Open Data Hub)'),
    ('Alto Adige', alto_adige, 'Provincia autonoma di Bolzano (Open Data Hub)'),
    ('Friuli Venezia Giulia', friuli, 'ARPA FVG - OSMER e GRN (dati aperti CC BY)'),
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
