#!/usr/bin/env python3
"""Legge le stazioni meteo della Valle d'Aosta (reti ARPA Valle d'Aosta e Centro
Funzionale) dall'API pubblica usata dalla mappa ufficiale del Centro Funzionale
Regionale della Valle d'Aosta (cf.regione.vda.it).

Licenza dei dati: CC BY 4.0 (Licenza per il riutilizzo dei dati pubblici),
dichiarata sul portale ufficiale di scarico dati:
https://presidi2.regione.vda.it/str_dataview_download

Non serve nessuna chiave o password: l'endpoint e' pubblico, lo stesso usato
dalla mappa del sito del Centro Funzionale.

Uso: python raccogli_vda.py CARTELLA_USCITA   ->   CARTELLA_USCITA/vda.json
"""
import json, os, re, sys, time, urllib.parse, urllib.request
from datetime import datetime, timezone

BASE = "https://cf.regione.vda.it/ajax.php"
# (prid, aggr, nome) - vedi home_sezione_dati_georeferenziati.js della mappa ufficiale
TEMP = (1, "hh")
PIOGGIA_1H = (7, "hh")
VENTO = (10, "hh")

QUOTA_RE = re.compile(r"Quota\s*:\s*</strong>\s*(-?\d+)")


def chiama(prid, aggr, tentativi=4):
    dati = urllib.parse.urlencode({
        "action": "home_sezione_dati_georeferenziati_data",
        "prid": prid,
        "aggr": aggr,
    }).encode("ascii")
    ultimo_errore = None
    for _ in range(tentativi):
        try:
            req = urllib.request.Request(BASE, data=dati, headers={
                "User-Agent": "prendiquota-raccolta",
                "X-Requested-With": "XMLHttpRequest",
            })
            with urllib.request.urlopen(req, timeout=30) as r:
                j = json.loads(r.read().decode("utf-8"))
            if j.get("success") != 1:
                raise RuntimeError("risposta non valida: " + str(j.get("message")))
            return j.get("stations", [])
        except Exception as e:  # noqa
            ultimo_errore = e
            time.sleep(3)
    raise RuntimeError(f"prid={prid} aggr={aggr} fallito: {ultimo_errore}")


def numero(v):
    if v is None:
        return None
    s = str(v).strip().replace(",", ".")
    if not s or s.lower() in ("n.d.", "nd", "-", "--"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def quota_da_desc(desc):
    if not desc:
        return None
    m = QUOTA_RE.search(desc)
    return numero(m.group(1)) if m else None


def main(uscita):
    stazioni = {}

    def aggiungi(lista, campo, conv=numero):
        for s in lista:
            sid = s.get("marker_id")
            if sid is None:
                continue
            la, lo = numero(s.get("marker_lat")), numero(s.get("marker_lon"))
            if la is None or lo is None:
                continue
            st = stazioni.setdefault(sid, {
                "id": "vda-" + str(sid),
                "n": s.get("marker_name"),
                "f": "vda",
                "r": s.get("marker_layer"),
                "la": la, "lo": lo,
                "q": quota_da_desc(s.get("marker_desc")),
                "t": None, "wk": None, "wd": None, "pr": None,
            })
            st[campo] = conv(s.get("marker_value"))
            if campo == "wk":
                st["wd"] = numero(s.get("marker_dir"))

    aggiungi(chiama(*TEMP), "t")
    aggiungi(chiama(*VENTO), "wk")
    aggiungi(chiama(*PIOGGIA_1H), "pr")

    out = [s for s in stazioni.values() if s["t"] is not None]
    adesso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    for s in out:
        s["o"] = adesso

    os.makedirs(uscita, exist_ok=True)
    doc = {
        "aggiornato": adesso,
        "fonte": "Centro Funzionale Regionale Valle d'Aosta (reti ARPA VdA e CF) - licenza CC BY 4.0",
        "stazioni": out,
    }
    with open(os.path.join(uscita, "vda.json"), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    print("totale stazioni con temperatura:", len(out))
    return 0 if out else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("uso: python raccogli_vda.py CARTELLA_USCITA", file=sys.stderr)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
