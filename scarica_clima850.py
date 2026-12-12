#!/usr/bin/env python3
"""Scarica la temperatura media giornaliera a 850 hPa del periodo 1991-2020 (NOAA PSL, rianalisi NCEP/NCAR,
griglia 2,5 gradi) per il Nord Italia e la salva in clima850.json (decimi di grado, 365 giorni).
Serve una volta sola (la media del periodo non cambia). Usa solo la libreria standard di Python."""
import json
import re
import sys
import urllib.request

BASE = "https://psl.noaa.gov/thredds/dodsC/Datasets/ncep.reanalysis.derived/pressure/air.day.ltm.1991-2020.nc"
UA = {"User-Agent": "prendiquota-clima/1.0 (sito non commerciale)"}
# indici della griglia NCEP (lat da 90 a -90 passo 2,5; lon da 0 a 357,5; livelli 1000,925,850,...)
LAT_I = (17, 20)   # 47,5 .. 40
LON_I = (2, 6)     # 5 .. 15
LIV_I = 2          # 850 hPa


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=180) as r:
        return r.read().decode("utf-8", "replace")


def numeri(testo):
    return [float(x) for x in re.findall(r"-?\d+\.?\d*(?:[eE][-+]?\d+)?", testo)]


def asse(nome, a, b):
    t = get("%s.ascii?%s[%d:%d]" % (BASE, nome, a, b))
    righe = t.split("---------------------------------------------")[-1].strip().splitlines()
    return numeri(" ".join(righe[1:]))


def leggi_valori(testo, nt, nla, nlo):
    """Estrae i valori di 'air' dal formato ASCII di OPeNDAP: righe '[t][liv][lat], v1, v2, ...'."""
    dopo = testo.split("---------------------------------------------", 1)[-1].splitlines()
    out = [[None] * (nla * nlo) for _ in range(nt)]
    dentro = False
    visti = 0
    for riga in dopo:
        if riga.startswith("air.air["):
            dentro = True
            continue
        if dentro and not riga.startswith("["):
            if riga.strip():
                break
            continue
        if dentro:
            m = re.match(r"\[(\d+)\]\[(\d+)\]\[(\d+)\],\s*(.*)", riga)
            if not m:
                continue
            t, _, la = int(m.group(1)), int(m.group(2)), int(m.group(3))
            v = [float(x) for x in m.group(4).split(",") if x.strip()]
            for j, x in enumerate(v):
                out[t][la * nlo + j] = x
            visti += 1
    if not visti:
        raise RuntimeError("formato inatteso: nessuna riga di dati")
    return out


def main():
    lat = asse("lat", *LAT_I)
    lon = asse("lon", *LON_I)
    liv = asse("level", LIV_I, LIV_I)
    print("lat", lat, "lon", lon, "livello", liv)
    if not (abs(liv[0] - 850) < 1 and abs(lat[0] - 47.5) < 0.01 and abs(lon[0] - 5) < 0.01):
        sys.exit("La griglia non è quella attesa: serve controllare gli indici")
    nla, nlo = len(lat), len(lon)
    t = get("%s.ascii?air[0:364][%d:%d][%d:%d][%d:%d]" % (BASE, LIV_I, LIV_I, LAT_I[0], LAT_I[1], LON_I[0], LON_I[1]))
    val = leggi_valori(t, 365, nla, nlo)
    # ordine: latitudine crescente (da sud a nord)
    giorni = []
    for g in range(365):
        riga = []
        for i in range(nla - 1, -1, -1):
            for j in range(nlo):
                x = val[g][i * nlo + j]
                riga.append(None if x is None or x < -900 else x)
        giorni.append(riga)
    tutti = [x for r in giorni for x in r if x is not None]
    if not tutti:
        sys.exit("Nessun valore letto")
    kelvin = sum(tutti) / len(tutti) > 100
    out = {"fonte": "NOAA PSL, NCEP/NCAR Reanalysis, media giornaliera 1991-2020, 850 hPa",
           "la0": min(lat), "lo0": min(lon), "st": 2.5, "nI": nla, "nJ": nlo,
           "d": [[None if x is None else int(round(((x - 273.15) if kelvin else x) * 10)) for x in r] for r in giorni]}
    with open("clima850.json", "w") as f:
        json.dump(out, f, separators=(",", ":"))
    print("salvato clima850.json: media %.1f °C" % (sum(tutti) / len(tutti) - (273.15 if kelvin else 0)))


if __name__ == "__main__":
    main()
