#!/usr/bin/env python3
"""Raccoglie le letture idrometriche (livello/portata) delle stazioni ARPA
Lombardia e scrive un idrometri.json compatto e pronto per il sito.

Dataset ARPA Lombardia (portale open data dati.lombardia.it, licenza
CC BY 4.0), gia' individuati e testati in sonda_idrometri.py:
  - nf78-nj6b: anagrafica sensori (idsensore, tipologia, lat, lng,
    nomestazione, idstazione, quota, provincia, comune, datastop)
  - 647i-nhxk: misure del mese corrente (idsensore, data, valore, stato)

A differenza della sonda, qui gli ID sono fissi (niente ricerca nel
catalogo Socrata ad ogni esecuzione: piu' veloce e piu' affidabile per
un'esecuzione pianificata) e l'output e' appiattito per stazione,
pronto da leggere dalla mappa del sito (niente liste di sensori da
scorrere).

Usa solo la libreria standard di Python.
"""
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

DOM = "www.dati.lombardia.it"
ID_SENSORI = "nf78-nj6b"
ID_MISURE = "647i-nhxk"
UA = {"User-Agent": "prendiquota-idrometri/1.0 (sito non commerciale)"}


def get(url, timeout=90):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def soda(idd, params, tentativi=3, attesa=10):
    url = "https://%s/resource/%s.json?%s" % (DOM, idd, urllib.parse.urlencode(params))
    ultimo = None
    for t in range(1, tentativi + 1):
        try:
            return json.loads(get(url))
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError,
                json.JSONDecodeError) as e:
            ultimo = e
            print("    tentativo %d/%d fallito: %s" % (t, tentativi, e))
            if t < tentativi:
                time.sleep(attesa)
    raise RuntimeError("dati.lombardia.it irraggiungibile: %s" % ultimo)


def fnum(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if v <= -999 else v


def e_idrico(tipologia):
    t = (tipologia or "").lower()
    if "livello idrometrico" in t or "livello lago" in t or (re.search(r"\blivello\b", t) and "acqua" in t):
        return "livello"
    if "portata" in t:
        return "portata"
    return None


def main():
    print("Scarico l'anagrafica sensori ARPA Lombardia (%s)..." % ID_SENSORI)
    anag = soda(ID_SENSORI, {"$limit": 20000})
    print("  righe anagrafica: %d" % len(anag))

    stazioni = {}
    sensori_idrici = {}
    for r in anag:
        cat = e_idrico(r.get("tipologia"))
        if cat is None or r.get("datastop"):
            continue
        la, lo = fnum(r.get("lat")), fnum(r.get("lng"))
        if la is None or lo is None:
            continue
        idst = str(r.get("idstazione") or r.get("nomestazione"))
        s = stazioni.setdefault(idst, {
            "id": idst,
            "nome": (r.get("nomestazione") or idst).title(),
            "provincia": r.get("provincia"),
            "comune": r.get("comune") or None,
            "lat": la, "lon": lo,
            "quota": fnum(r.get("quota")),
        })
        chiave_sensore = str(r.get("idsensore"))
        s[cat] = {"idsensore": chiave_sensore, "unita": r.get("unit_dimisura")}
        sensori_idrici[chiave_sensore] = (idst, cat)

    print("  stazioni idrometriche trovate: %d" % len(stazioni))
    print("  sensori idrici totali: %d" % len(sensori_idrici))

    letture_ok = 0
    if sensori_idrici:
        print("Scarico le ultime misure...")
        righe = soda(ID_MISURE, {"$order": "data DESC", "$limit": 50000})
        print("  righe misure scaricate: %d" % len(righe))
        viste = set()
        for r in righe:
            ids = str(r.get("idsensore"))
            if ids not in sensori_idrici or ids in viste:
                continue
            v = fnum(r.get("valore"))
            if v is None:
                continue
            idst, cat = sensori_idrici[ids]
            stazioni[idst][cat]["valore"] = v
            stazioni[idst][cat]["data"] = r.get("data")
            stazioni[idst][cat]["stato"] = (r.get("stato") or "VA").upper()
            letture_ok += 1
            viste.add(ids)
    print("  sensori con lettura recente: %d" % letture_ok)

    # tiene solo le stazioni con almeno una lettura valida (livello o portata)
    stazioni_finali = [s for s in stazioni.values()
                        if ("livello" in s and "valore" in s["livello"])
                        or ("portata" in s and "valore" in s["portata"])]

    out = {
        "generato": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "fonte": "ARPA Lombardia / Regione Lombardia (dati.lombardia.it)",
        "licenza": "CC BY 4.0",
        "numero_stazioni": len(stazioni_finali),
        "stazioni": stazioni_finali,
    }
    os.makedirs("uscita", exist_ok=True)
    with open("uscita/idrometri.json", "w") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("idrometri.json scritto: %d stazioni, %.1f KB" %
          (len(stazioni_finali), os.path.getsize("uscita/idrometri.json") / 1000))


if __name__ == "__main__":
    main()
