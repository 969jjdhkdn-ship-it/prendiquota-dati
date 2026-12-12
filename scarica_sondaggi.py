#!/usr/bin/env python3
"""Scarica i radiosondaggi misurati (Università del Wyoming) e li salva in sondaggi.json.

Parte da sola su GitHub Actions dopo i lanci delle 00 e delle 12 UTC.
Usa solo la libreria standard di Python. Se una stazione non risponde,
tiene i dati già salvati e scrive il motivo nel log.
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

STAZIONI = {
    "16064": "Cameri",
    "16113": "Cuneo Levaldigi",
}
FILE = "sondaggi.json"
TENERE = 8          # lanci conservati per stazione (4 giorni)
GIORNI_INDIETRO = 2  # quanti giorni di lanci cercare a ogni giro
ATTESA = 1.5        # secondi tra una richiesta e l'altra

# Indirizzi da provare, nell'ordine. {dt} = 2026-12-12 12:00:00, {st} = codice stazione
MODELLI_URL = [
    "https://weather.uwyo.edu/wsgi/sounding?datetime={dt}&id={st}&src=BUFR&type=TEXT:LIST",
    "https://weather.uwyo.edu/wsgi/sounding?datetime={dt}&id={st}&src=UNKNOWN&type=TEXT:LIST",
    "https://weather.uwyo.edu/wsgi/sounding?datetime={dt}&id={st}&src=TEMP&type=TEXT:LIST",
    "https://weather.uwyo.edu/cgi-bin/sounding?region=europe&TYPE=TEXT%3ALIST&YEAR={y}&MONTH={m}&FROM={d}{h}&TO={d}{h}&STNM={st}",
]


def scarica(url):
    req = urllib.request.Request(url, headers={"User-Agent": "prendiquota-sondaggi/1.0 (sito non commerciale)"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode("utf-8", "replace")


def num(s):
    s = s.strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def interpreta(testo):
    """Legge la tabella a colonne fisse (PRES HGHT TEMP DWPT RELH MIXR DRCT SKNT ...)."""
    testo = re.sub(r"<[^>]+>", "", testo)
    righe = testo.splitlines()
    inizio = None
    for i, r in enumerate(righe):
        if "PRES" in r and "HGHT" in r and "TEMP" in r:
            inizio = i
            break
    if inizio is None:
        return None
    p, z, t, d, wd, ws = [], [], [], [], [], []
    ultimo_p = None
    for r in righe[inizio + 1:]:
        if not r.strip():
            if p:
                break
            continue
        if r.lstrip().startswith("-") or "hPa" in r:
            continue
        if not re.match(r"^\s*\d", r):
            if p:
                break
            continue
        r = r.ljust(56)
        pp, zz, tt = num(r[0:7]), num(r[7:14]), num(r[14:21])
        if pp is None or zz is None or tt is None:
            continue
        if not (1 <= pp <= 1100):
            continue
        if ultimo_p is not None and pp >= ultimo_p:
            continue
        ultimo_p = pp
        p.append(pp); z.append(zz); t.append(tt)
        d.append(num(r[21:28]))
        wd.append(num(r[42:49]))
        ws.append(num(r[49:56]))
    if len(p) < 10:
        return None
    return {"p": p, "z": z, "t": t, "d": d, "wd": wd, "ws": ws}


def prova(st, quando, ordine):
    dt = quando.strftime("%Y-%m-%d %H:%M:%S")
    quoted = urllib.parse.quote(dt)
    for idx in ordine:
        url = MODELLI_URL[idx].format(
            dt=quoted, st=st, y=quando.year, m="%02d" % quando.month,
            d="%02d" % quando.day, h="%02d" % quando.hour)
        try:
            testo = scarica(url)
        except Exception as e:  # noqa
            print("   errore %s: %s" % (url.split("?")[0].split("/")[-1], e))
            time.sleep(ATTESA)
            continue
        prof = interpreta(testo)
        time.sleep(ATTESA)
        if prof:
            return idx, prof
    return None, None


def main():
    adesso = datetime.now(timezone.utc)
    try:
        with open(FILE, encoding="utf-8") as f:
            dati = json.load(f)
    except Exception:
        dati = {}
    dati.setdefault("stazioni", {})

    slot = []
    giorno = adesso.replace(hour=0, minute=0, second=0, microsecond=0)
    for k in range(GIORNI_INDIETRO + 1):
        for h in (12, 0):
            s = giorno - timedelta(days=k) + timedelta(hours=h)
            if s <= adesso - timedelta(hours=1):
                slot.append(s)

    buono = None  # indirizzo che ha funzionato
    for st, nome in STAZIONI.items():
        s_dati = dati["stazioni"].setdefault(st, {"nome": nome, "lanci": {}})
        s_dati["nome"] = nome
        trovati = 0
        for q in slot:
            chiave = q.strftime("%Y-%m-%dT%H:%MZ")
            if chiave in s_dati["lanci"]:
                continue
            ordine = [buono] if buono is not None else range(len(MODELLI_URL))
            print("%s %s ore %s" % (st, nome, chiave))
            idx, prof = prova(st, q, ordine)
            if prof:
                buono = idx
                s_dati["lanci"][chiave] = prof
                trovati += 1
                print("   ok, %d livelli (indirizzo %d)" % (len(prof["p"]), idx))
            else:
                print("   nessun dato")
        chiavi = sorted(s_dati["lanci"], reverse=True)[:TENERE]
        s_dati["lanci"] = {c: s_dati["lanci"][c] for c in sorted(chiavi)}
        print("%s: %d nuovi, %d conservati" % (nome, trovati, len(s_dati["lanci"])))

    dati["stazioni"] = {k: v for k, v in dati["stazioni"].items() if v["lanci"]}
    dati["aggiornato"] = adesso.strftime("%Y-%m-%dT%H:%MZ")
    with open(FILE, "w", encoding="utf-8") as f:
        json.dump(dati, f, separators=(",", ":"), ensure_ascii=False)
    print("scritto", FILE)


if __name__ == "__main__":
    main()
