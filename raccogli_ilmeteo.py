#!/usr/bin/env python3
"""Legge le stazioni in tempo reale dalla pagina pubblica di ilmeteo.it (usata con la loro autorizzazione scritta,
citando sempre la fonte) e salva un file compatto per la mappa di Prendi Quota.

Uso: python raccogli_ilmeteo.py CARTELLA_USCITA     ->   CARTELLA_USCITA/ilmeteo.json
Una sola richiesta alla pagina a ogni esecuzione (il sito la lancia ogni 15 minuti).
Si tengono le stazioni dell'area Italia (lat 35-48,5, lon 5,5-19) delle reti MISTRAL e DATIMETEOASTI.
Le stazioni MeteoNetwork NON si prendono piu' da qui: arrivano a parte, con accesso
ufficiale alla loro API (vedi raccogli_meteonetwork.py).
Gli aeroporti (METAR) non si prendono da qui: il sito li ha già per conto suo.
"""
import datetime, json, os, re, sys, urllib.request
from zoneinfo import ZoneInfo

URL = "https://www.ilmeteo.it/portale/dati-tempo-reale"
UA = "PrendiQuota/1.0 (+https://prendiquota.com; dati di ilmeteo.it usati con loro autorizzazione scritta)"
LAT0, LAT1, LON0, LON1 = 35.0, 48.5, 5.5, 19.0
FONTI = {"MISTRAL": "ilm", "DATIMETEOASTI": "ilm"}
ROMA = ZoneInfo("Europe/Rome")


def scarica():
    req = urllib.request.Request(URL, headers={"User-Agent": UA, "Accept-Language": "it-IT,it;q=0.9"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def estrai(html):
    m = re.search(r"let\s+data\s*=\s*\[", html)
    if not m:
        raise ValueError("elenco delle stazioni non trovato nella pagina (la pagina è cambiata?)")
    dati, _ = json.JSONDecoder().raw_decode(html[m.end() - 1:])
    if not isinstance(dati, list) or len(dati) < 100:
        raise ValueError("elenco delle stazioni troppo corto: %d" % (len(dati) if isinstance(dati, list) else -1))
    return dati


def ora_utc(testo, adesso):
    """'12/12 ore 21:50' (ora italiana) -> '2026-12-12T20:50:00Z'."""
    m = re.match(r"\s*(\d{1,2})/(\d{1,2}) ore (\d{1,2}):(\d{2})", testo or "")
    if not m:
        return None
    g, me, h, mi = map(int, m.groups())
    anno = adesso.year
    try:
        d = datetime.datetime(anno, me, g, h, mi, tzinfo=ROMA)
        if d > adesso + datetime.timedelta(days=2):
            d = datetime.datetime(anno - 1, me, g, h, mi, tzinfo=ROMA)
    except ValueError:
        return None
    return d.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:00Z")


def num(x, nd=1):
    return None if not isinstance(x, (int, float)) else round(float(x), nd)


def main(uscita):
    adesso = datetime.datetime.now(datetime.timezone.utc)
    dati = estrai(scarica())
    out, vist = [], set()
    for s in dati:
        f = FONTI.get(s.get("source"))
        la, lo = s.get("lat"), s.get("lon")
        if not f or not isinstance(la, (int, float)) or not isinstance(lo, (int, float)):
            continue
        if not (LAT0 <= la <= LAT1 and LON0 <= lo <= LON1):
            continue
        chiave = (round(la, 4), round(lo, 4), s.get("name"))
        if chiave in vist:
            continue
        vist.add(chiave)
        t = num(s.get("t"))
        if t is None or not -60 <= t <= 60:
            continue
        w = s.get("w_speed")  # km/h
        out.append({
            "n": (s.get("name") or s.get("station") or "").strip()[:60], "f": f, "r": s.get("source"),
            "la": round(la, 4), "lo": round(lo, 4), "q": num(s.get("alt"), 0), "t": t,
            "wk": num(w) if isinstance(w, (int, float)) and 0 <= w < 400 else None,
            "pr": num(s.get("p_rate")), "o": ora_utc(s.get("str_localtime"), adesso),
        })
    if len(out) < 150:  # soglia abbassata: prima includeva anche le stazioni MeteoNetwork, ora solo MISTRAL/DATIMETEOASTI
        raise ValueError("troppe poche stazioni (%d): non pubblico" % len(out))
    os.makedirs(uscita, exist_ok=True)
    with open(os.path.join(uscita, "ilmeteo.json"), "w", encoding="utf-8") as fh:
        json.dump({"aggiornato": adesso.strftime("%Y-%m-%dT%H:%M:00Z"), "fonte": "ilmeteo.it", "stazioni": out}, fh, ensure_ascii=False, separators=(",", ":"))
    n = {}
    for s in out:
        n[s["r"]] = n.get(s["r"], 0) + 1
    print("stazioni salvate: %d %s" % (len(out), n))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "uscita-ilmeteo")
