#!/usr/bin/env python3
"""Sonda (una tantum): elenca le stazioni idrometriche ARPA Lombardia.

Non tocca il sito. Serve solo a vedere, con dati veri, quante stazioni
di livello idrometrico / portata esistono in Lombardia, come si chiamano
i valori del campo "tipologia", e come sono fatte le ultime letture -
prima di disegnare qualunque mappa.

Stessa fonte e stesso metodo gia' usati in raccogli_stazioni_prima_pioggia.py
per le stazioni meteo ARPA Lombardia (portale open data dati.lombardia.it,
dataset "sensori" nf78-nj6b e "misure" 647i-nhxk, licenza CC BY 4.0),
qui filtrati per i sensori idrici invece che meteo.

Usa solo la libreria standard di Python.
"""
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

DOM = "www.dati.lombardia.it"
ID_NOTI = ["647i-nhxk", "nf78-nj6b", "i95f-5avh"]
UA = {"User-Agent": "prendiquota-idrometri-sonda/1.0 (sito non commerciale)"}


def get(url, timeout=90):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def soda(idd, params):
    url = "https://%s/resource/%s.json?%s" % (DOM, idd, urllib.parse.urlencode(params))
    return json.loads(get(url))


def candidati():
    visti, out = set(), []
    for q in ("sensori meteo", "stazioni meteorologiche", "dati sensori meteo", "arpa meteo",
              "livello idrometrico", "portata", "idrometri"):
        try:
            url = "https://api.us.socrata.com/api/catalog/v1?" + urllib.parse.urlencode(
                {"domains": DOM, "search_context": DOM, "q": q, "only": "datasets", "limit": 15})
            for r in json.loads(get(url))["results"]:
                i = r["resource"]["id"]
                if i not in visti:
                    visti.add(i)
                    out.append((i, r["resource"].get("name", "")))
        except Exception as e:  # noqa
            print("  catalogo Socrata non disponibile (%s): %s" % (q, e))
    for i in ID_NOTI:
        if i not in visti:
            visti.add(i)
            out.append((i, "(id noto)"))
    return out


def riconosci():
    """Trova da sola il dataset 'misure' (idsensore, valore, data) e
    quello 'sensori/anagrafica' (idsensore, tipologia, lat/lng)."""
    misure = sensori = None
    for idd, nome in candidati():
        if misure and sensori:
            break
        try:
            righe = soda(idd, {"$limit": 2})
        except Exception as e:  # noqa
            print("  %s non raggiungibile: %s" % (idd, e))
            continue
        if not righe:
            continue
        k = set(righe[0].keys())
        if {"idsensore", "valore", "data"} <= k and not misure:
            misure = idd
            print("  misure: %s (%s) colonne %s" % (idd, nome, sorted(k)))
        elif "idsensore" in k and "tipologia" in k and (("lat" in k) or ("lng" in k)) and not sensori:
            sensori = idd
            print("  sensori: %s (%s) colonne %s" % (idd, nome, sorted(k)))
    return misure, sensori


def fnum(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if v <= -999 else v


def e_idrico(tipologia):
    """Vero se il campo 'tipologia' riguarda livelli o portate d'acqua
    (fiumi o laghi). Teniamo il testo esatto trovato, per poterlo
    controllare a occhio nel rapporto."""
    t = (tipologia or "").lower()
    if "livello idrometrico" in t or "livello lago" in t or re.search(r"\blivello\b", t) and "acqua" in t:
        return "livello"
    if "portata" in t:
        return "portata"
    return None


def main():
    print("Cerco i due dataset ARPA Lombardia (anagrafica sensori + misure)...")
    misure, sensori = riconosci()
    rapporto = {"generato": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
                "dataset_misure": misure, "dataset_sensori": sensori}
    if not misure or not sensori:
        rapporto["errore"] = "dataset non riconosciuti"
        salva(rapporto)
        return

    print("Scarico l'anagrafica completa dei sensori...")
    anag = soda(sensori, {"$limit": 20000})
    print("  righe anagrafica: %d" % len(anag))

    tipologie_viste = {}
    stazioni = {}
    sensori_idrici = {}
    for r in anag:
        tipologie_viste[r.get("tipologia")] = tipologie_viste.get(r.get("tipologia"), 0) + 1
        cat = e_idrico(r.get("tipologia"))
        if cat is None:
            continue
        if r.get("datastop"):
            continue
        la, lo = fnum(r.get("lat")), fnum(r.get("lng"))
        if la is None or lo is None:
            continue
        idst = r.get("idstazione") or r.get("nomestazione")
        s = stazioni.setdefault(idst, {
            "nome": (r.get("nomestazione") or str(idst)).title(),
            "provincia": r.get("provincia"),
            "comune": r.get("comune"),
            "lat": la, "lon": lo, "quota": fnum(r.get("quota")),
            "sensori": [],
        })
        s["sensori"].append({"idsensore": str(r.get("idsensore")), "tipo": cat,
                              "tipologia_originale": r.get("tipologia"),
                              "unita": r.get("unit_dimisura")})
        sensori_idrici[str(r.get("idsensore"))] = (idst, cat)

    print("  tipologie viste nell'anagrafica (tutte, per controllo):")
    for t, n in sorted(tipologie_viste.items(), key=lambda kv: -kv[1]):
        print("    %-45s %5d" % (t, n))
    print("  stazioni con almeno un sensore idrico utile: %d" % len(stazioni))
    print("  sensori idrici totali: %d" % len(sensori_idrici))

    letture_ok = 0
    if sensori_idrici:
        print("Scarico le ultime misure (puo' volerci un minuto)...")
        righe = soda(misure, {"$order": "data DESC", "$limit": 50000})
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
            stato = (r.get("stato") or "VA").upper()
            for s in stazioni[idst]["sensori"]:
                if s["idsensore"] == ids:
                    s["ultimo_valore"] = v
                    s["ultima_data"] = r.get("data")
                    s["stato"] = stato
                    letture_ok += 1
            viste.add(ids)
    print("  sensori con almeno una lettura recente: %d" % letture_ok)

    rapporto["tipologie_viste"] = tipologie_viste
    rapporto["numero_stazioni_idriche"] = len(stazioni)
    rapporto["numero_sensori_idrici"] = len(sensori_idrici)
    rapporto["numero_sensori_con_lettura"] = letture_ok
    rapporto["stazioni"] = list(stazioni.values())
    salva(rapporto)


def salva(rapporto):
    os.makedirs("uscita-sonda", exist_ok=True)
    with open("uscita-sonda/idrometri.json", "w") as f:
        json.dump(rapporto, f, indent=1, ensure_ascii=False)
    corto = dict(rapporto)
    corto["stazioni"] = corto.get("stazioni", [])[:5]
    print(json.dumps(corto, indent=1, ensure_ascii=False)[:6000])


if __name__ == "__main__":
    main()
