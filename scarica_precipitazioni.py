#!/usr/bin/env python3
"""Scarica la pioggia prevista da ICON-D2 e AROME su una griglia del Nord Italia (via Open-Meteo)
e la salva in precipitazioni.json: valori orari in decimi di millimetro, un punto ogni 0,2 gradi.

Usa solo la libreria standard di Python. Le richieste sono distanziate per rispettare i limiti
gratuiti di Open-Meteo; se arriva "troppe richieste" (429) aspetta e riprova."""
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

USCITA = "precipitazioni.json"
UA = {"User-Agent": "prendiquota-precipitazioni/1.0 (sito non commerciale)"}
LA0, LO0, ST, NI, NJ = 43.4, 6.4, 0.2, 20, 40  # 43,4..47,2 N · 6,4..14,2 E
ORE = 49
MODELLI = [("icon", "icon_d2"), ("arome", "meteofrance_arome_france_hd")]
GRUPPO = 40
PAUSA = 8


def richiesta(url):
    for tentativo in range(5):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            print("  HTTP %s (tentativo %d)" % (e.code, tentativo + 1))
            if e.code in (429, 502, 503, 504):
                time.sleep(70 if e.code == 429 else 20)
                continue
            raise
        except Exception as e:  # noqa
            print("  errore %s (tentativo %d)" % (e, tentativo + 1))
            time.sleep(15)
    raise RuntimeError("richiesta fallita")


def main():
    punti = [(round(LA0 + i * ST, 2), round(LO0 + j * ST, 2)) for i in range(NI) for j in range(NJ)]
    nm = len(MODELLI)
    dati = {k: [None] * len(punti) for k, _ in MODELLI}
    tempi = None
    ok_gruppi = 0
    for g0 in range(0, len(punti), GRUPPO):
        gr = punti[g0:g0 + GRUPPO]
        url = ("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s&hourly=precipitation&models=%s"
               "&timezone=GMT&forecast_days=3" % (",".join(str(p[0]) for p in gr), ",".join(str(p[1]) for p in gr), ",".join(m[1] for m in MODELLI)))
        try:
            r = richiesta(url)
        except Exception as e:  # noqa
            print("gruppo %d saltato: %s" % (g0, e))
            continue
        lista = r if isinstance(r, list) else [r]
        for n, x in enumerate(lista):
            h = x.get("hourly") or {}
            if tempi is None and h.get("time"):
                tempi = h["time"]
            for k, mid in MODELLI:
                a = h.get("precipitation_" + mid) or (h.get("precipitation") if nm == 1 else None)
                if a:
                    dati[k][g0 + n] = a
        ok_gruppi += 1
        print("gruppo %d/%d ok" % (g0 // GRUPPO + 1, (len(punti) + GRUPPO - 1) // GRUPPO))
        time.sleep(PAUSA)
    if not tempi or not ok_gruppi:
        print("nessun dato scaricato")
        sys.exit(2)
    ora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:00")
    i0 = next((i for i, t in enumerate(tempi) if t >= ora), 0)
    n = min(ORE, len(tempi) - i0)

    def conv(a):
        out = []
        for i in range(i0, i0 + n):
            v = a[i] if a and i < len(a) else None
            out.append(-1 if v is None else int(round(v * 10)))
        return out
    doc = {"emesso": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "t0": tempi[i0] + "Z", "n": n,
           "la0": LA0, "lo0": LO0, "st": ST, "nI": NI, "nJ": NJ, "mod": {k: [conv(a) for a in v] for k, v in dati.items()}}
    # modelli senza nessun dato (per esempio AROME fuori area): lista vuota
    for k in list(doc["mod"]):
        if all(all(x < 0 for x in p) for p in doc["mod"][k]):
            doc["mod"][k] = []
    with open(USCITA, "w", encoding="utf-8") as f:
        json.dump(doc, f, separators=(",", ":"))
    print("scritto %s: %d punti, %d ore, gruppi riusciti %d" % (USCITA, len(punti), n, ok_gruppi))


if __name__ == "__main__":
    main()
