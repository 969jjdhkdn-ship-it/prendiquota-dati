#!/usr/bin/env python3
"""Prendi Quota - mappa a emoji (sole/nuvoloso/pioggia/neve) per le province della Lombardia,
oggi e domani, divisa in 4 fasce (notte/mattina/pomeriggio/sera).

Legge i tile .bin gia' pubblicati da scarica_dwd.py sul ramo dati-icond2pt (nuvolosita' CLCT,
pioggia, zero termico, temperatura a 2 m - vedi meta.json per il formato), estrae il valore nel
pixel piu' vicino a ciascun capoluogo lombardo, aggrega i passi orari in 4 fasce da 6 ore per
oggi e domani (ora locale Europe/Rome) e scrive un piccolo JSON con una categoria per fascia.

Uso: python mappa_meteo_lombardia.py CARTELLA_USCITA
Scrive CARTELLA_USCITA/meteo-lombardia.json
e, se la cartella e' un deposito git con origine, lo pubblica sul ramo dati-meteo-lombardia.
"""
import datetime, json, os, subprocess, sys, time
import urllib.request

try:
    from zoneinfo import ZoneInfo
except ImportError:  # noqa (non dovrebbe servire: Python 3.9+)
    from backports.zoneinfo import ZoneInfo

import numpy as np

RAW = "https://raw.githubusercontent.com/969jjdhkdn-ship-it/prendiquota-dati/"
RAMO = "dati-icond2pt"
CART = "icond2pt"
UA = "PrendiQuota/1.0 (+https://prendiquota.com; dati aperti DWD, sito non commerciale)"
ROMA = ZoneInfo("Europe/Rome")
TILE = 2.0

# capoluoghi lombardi: stesse coordinate di mappe_icond2.py (CAPOLUOGHI), con una quota approssimativa
# (serve solo a distinguere pioggia/neve quando precipita: non deve essere precisissima)
PROVINCE = [
    {"n": "Varese", "la": 45.82, "lo": 8.83, "q": 380},
    {"n": "Como", "la": 45.81, "lo": 9.09, "q": 201},
    {"n": "Lecco", "la": 45.86, "lo": 9.40, "q": 214},
    {"n": "Sondrio", "la": 46.17, "lo": 9.87, "q": 307},
    {"n": "Bergamo", "la": 45.70, "lo": 9.68, "q": 249},
    {"n": "Brescia", "la": 45.54, "lo": 10.21, "q": 149},
    {"n": "Monza", "la": 45.58, "lo": 9.27, "q": 162},
    {"n": "Lodi", "la": 45.31, "lo": 9.50, "q": 87},
    {"n": "Pavia", "la": 45.19, "lo": 9.16, "q": 77},
    {"n": "Cremona", "la": 45.13, "lo": 10.02, "q": 45},
    {"n": "Mantova", "la": 45.16, "lo": 10.79, "q": 19},
]
FASCE = ["Notte", "Mattina", "Pomeriggio", "Sera"]  # 0-6, 6-12, 12-18, 18-24 (ora locale)
SOGLIA_PIOGGIA = 0.5  # mm cumulati nella fascia (6 h), sotto i quali non la consideriamo "pioggia"
MARGINE_NEVE = 100     # metri: se lo zero termico e' sotto quota+margine, e' neve invece di pioggia


def http_json(url):
    rq = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(rq, timeout=60) as r:
        return json.load(r)


def http_bin(url):
    rq = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(rq, timeout=60) as r:
        return r.read()


def tile_di(meta, la, lo):
    """(a, b) del riquadro 2x2 gradi che contiene il punto, come li nomina scarica_dwd.py."""
    a = meta["lat0"] + TILE * int((la - meta["lat0"]) // TILE)
    b = meta["lon0"] + TILE * int((lo - meta["lon0"]) // TILE)
    return int(round(a)), int(round(b))


def pixel_in_tile(meta, a, b, la, lo):
    res = meta["res"]
    riga = int(round(((a + TILE) - la) / res))
    col = int(round((lo - b) / res))
    tn = int(round(TILE / res)) + 1
    return max(0, min(tn - 1, riga)), max(0, min(tn - 1, col))


def classifica(pr_mm, nuv_pct, zt_m, quota):
    if pr_mm is not None and pr_mm >= SOGLIA_PIOGGIA:
        if zt_m is not None and zt_m < quota + MARGINE_NEVE:
            return "neve"
        return "pioggia"
    if nuv_pct is None:
        return None
    if nuv_pct < 25:
        return "sole"
    if nuv_pct < 60:
        return "poco_nuvoloso"
    return "nuvoloso"


def main(uscita):
    meta = http_json(RAW + RAMO + "/" + CART + "/meta.json?t=" + str(int(time.time())))
    run = datetime.datetime.strptime(meta["run"], "%Y%m%d%H").replace(tzinfo=datetime.timezone.utc)
    passi = meta["passi"]
    nvar = len(meta["vars"])
    iv = {v: i for i, v in enumerate(meta["vars"])}
    tn = int(round(TILE / meta["res"])) + 1

    # scarica solo i tile che servono davvero (piu' province possono condividere lo stesso riquadro)
    tile_di_provincia = {p["n"]: tile_di(meta, p["la"], p["lo"]) for p in PROVINCE}
    tiles = {}
    for (a, b) in set(tile_di_provincia.values()):
        dati = http_bin(RAW + RAMO + "/" + CART + "/" + meta["run"] + "/%d_%d.bin?t=%d" % (a, b, int(time.time())))
        arr = np.frombuffer(dati, dtype="<i2").reshape(nvar, len(passi), tn, tn)
        tiles[(a, b)] = arr

    ora_ref = datetime.datetime.now(ROMA)
    oggi = ora_ref.date()
    domani = oggi + datetime.timedelta(days=1)
    giorni = {"oggi": oggi, "domani": domani}

    def valore(arr, k, i, riga, col):
        raw = int(arr[k, i, riga, col])
        if raw == meta["vuoto"]:
            return None
        return raw / meta["scala"][k]

    risultato = {"generato": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
                 "run": meta["run"], "fasce": FASCE, "province": []}
    for p in PROVINCE:
        a, b = tile_di_provincia[p["n"]]
        arr = tiles[(a, b)]
        riga, col = pixel_in_tile(meta, a, b, p["la"], p["lo"])
        # per ogni passo orario: ora locale, e i 4 valori nel pixel di questa provincia
        serie = []
        for i, h in enumerate(passi):
            ora_loc = (run + datetime.timedelta(hours=h)).astimezone(ROMA)
            serie.append({
                "ora": ora_loc,
                "pr": valore(arr, iv["pr"], i, riga, col),
                "nuv": valore(arr, iv["nuv"], i, riga, col),
                "zt": valore(arr, iv["zt"], i, riga, col),
                "t2": valore(arr, iv["t2"], i, riga, col),
            })
        voce = {"n": p["n"], "la": p["la"], "lo": p["lo"]}
        for chiave, giorno in giorni.items():
            fasce_out = []
            for f in range(4):
                sotto = [s for s in serie if s["ora"].date() == giorno and (s["ora"].hour // 6) == f]
                pr = [s["pr"] for s in sotto if s["pr"] is not None]
                nuv = [s["nuv"] for s in sotto if s["nuv"] is not None]
                zt = [s["zt"] for s in sotto if s["zt"] is not None]
                t2 = [s["t2"] for s in sotto if s["t2"] is not None]
                if not sotto or (not pr and not nuv):
                    fasce_out.append(None)
                    continue
                pr_tot = round(sum(pr), 1) if pr else None
                nuv_m = sum(nuv) / len(nuv) if nuv else None
                zt_m = min(zt) if zt else None
                t2_m = round(sum(t2) / len(t2)) if t2 else None
                cat = classifica(pr_tot, nuv_m, zt_m, p["q"])
                fasce_out.append({"cat": cat, "t": t2_m, "pr": pr_tot} if cat else None)
            voce[chiave] = fasce_out
        risultato["province"].append(voce)

    os.makedirs(uscita, exist_ok=True)
    with open(os.path.join(uscita, "meteo-lombardia.json"), "w") as f:
        json.dump(risultato, f, separators=(",", ":"))
    print("scritto meteo-lombardia.json (run %s)" % meta["run"])
    return risultato


def pubblica(uscita, ramo="dati-meteo-lombardia"):
    if not os.path.isdir(os.path.join(uscita, ".git")):
        return

    def g(*a, ok=False):
        r = subprocess.run(("git",) + a, cwd=uscita, capture_output=True, text=True)
        if r.returncode and not ok:
            raise RuntimeError("git %s: %s" % (" ".join(a[:2]), r.stderr.strip()[:200]))
        return r
    g("add", "-A")
    if g("diff", "--cached", "--quiet", ok=True).returncode == 0:
        print("niente di nuovo da pubblicare")
        return
    tappa = "pub%d" % int(time.time())
    g("checkout", "-q", "--orphan", tappa)
    g("add", "-A")
    g("commit", "-qm", "Mappa meteo Lombardia")
    g("push", "-f", "-q", "origin", "%s:%s" % (tappa, ramo))
    print("pubblicato su", ramo)


if __name__ == "__main__":
    uscita = sys.argv[1] if len(sys.argv) > 1 else "uscita-meteo-lombardia"
    main(uscita)
    pubblica(uscita)
