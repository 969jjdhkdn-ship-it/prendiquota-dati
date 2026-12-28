#!/usr/bin/env python3
"""Legge le stazioni della rete MeteoNetwork tramite l'API ufficiale v3 (token BULK)
e salva un file compatto nello stesso formato usato finora per le stazioni "mnw"
(quelle che prima arrivavano, insieme a quelle di ilmeteo.it, dalla pagina pubblica
di ilmeteo.it). Da qui in avanti le stazioni MeteoNetwork arrivano invece
direttamente da loro, con accesso ufficiale.

Serve la variabile d'ambiente METEONETWORK_TOKEN (token di tipo BULK, da GitHub Secrets).

Uso: python raccogli_meteonetwork.py CARTELLA_USCITA   ->   CARTELLA_USCITA/meteonetwork.json
"""
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.meteonetwork.it/v3/data-realtime"
UA = "PrendiQuota/1.0 (+https://prendiquota.com; accesso API ufficiale MeteoNetwork)"
# Nome delle regioni cosi' come li vuole l'API (region_name), e zona interna usata dal sito.
REGIONI = [("Lombardia", "lombardia"), ("Piemonte", "piemonte"), ("Valle d'Aosta", "valdaosta")]


def num(x, nd=2):
    if x is None or x == "":
        return None
    try:
        return round(float(x), nd)
    except (TypeError, ValueError):
        return None


def ora_utc(testo):
    """'2026-12-28 16:10:00' (UTC) -> '2026-12-28T16:10Z'."""
    if not testo:
        return None
    try:
        d = datetime.datetime.strptime(testo[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    return d.strftime("%Y-%m-%dT%H:%MZ")


def scarica_regione(regione, token):
    url = API + "?" + urllib.parse.urlencode({"region": regione})
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code == 204:  # nessun risultato, non e' un errore
            return []
        raise


def main(uscita):
    token = os.environ.get("METEONETWORK_TOKEN")
    if not token:
        print("manca la variabile d'ambiente METEONETWORK_TOKEN")
        return 2
    out, viste = [], set()
    for regione, zona in REGIONI:
        dati = scarica_regione(regione, token)
        presi = 0
        for s in dati:
            cod = s.get("station_code")
            if not cod or cod in viste:
                continue
            la, lo = num(s.get("latitude"), 4), num(s.get("longitude"), 4)
            t = num(s.get("temperature"), 1)
            if la is None or lo is None or t is None or not -60 <= t <= 60:
                continue
            viste.add(cod)
            out.append({
                "id": "mnw-%s" % cod, "n": (s.get("name") or s.get("place") or cod)[:60],
                "f": "mnw", "r": "METEONETWORK", "zona": zona,
                "la": la, "lo": lo, "q": s.get("altitude"), "t": t,
                "wk": num(s.get("wind_speed"), 1), "pr": num(s.get("rain_rate"), 1),
                "o": ora_utc(s.get("observation_time_utc")),
            })
            presi += 1
        print("%s: %d stazioni" % (regione, presi))
    out = [s for s in out if s.get("o")]
    os.makedirs(uscita, exist_ok=True)
    doc = {"aggiornato": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
           "fonte": "MeteoNetwork (API ufficiale)", "stazioni": out}
    with open(os.path.join(uscita, "meteonetwork.json"), "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(",", ":"))
    print("totale: %d stazioni" % len(out))
    return 0 if out else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "uscita-meteonetwork"))
