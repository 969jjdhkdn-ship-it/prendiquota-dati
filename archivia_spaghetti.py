#!/usr/bin/env python3
"""Archivia gli spaghetti meteo: per ogni località e modello salva un file per ogni run
(T 850 hPa, T 2 m e pioggia accumulata di tutti i membri, un valore ogni 6 ore).
Dati: Open-Meteo Ensemble API. Usa solo la libreria standard di Python.

Uso: python archivia_spaghetti.py CARTELLA_ARCHIVIO   (la cartella è il ramo dati-archivio)"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

UA = {"User-Agent": "prendiquota-archivio/1.0 (sito non commerciale)"}
# Per aggiungere una località basta una riga: (sigla, nome, latitudine, longitudine)
LUOGHI = [
    ("malpensa", "Milano Malpensa", 45.63, 8.72), ("linate", "Milano Linate", 45.45, 9.28),
    ("varese", "Varese", 45.82, 8.83), ("torino", "Torino", 45.20, 7.65),
    ("genova", "Genova", 44.41, 8.84), ("verona", "Verona", 45.40, 10.89),
    ("venezia", "Venezia", 45.50, 12.35), ("bologna", "Bologna", 44.53, 11.29),
    ("bolzano", "Bolzano", 46.46, 11.33), ("roma", "Roma", 41.80, 12.25),
]
# sigla, identificativi possibili, giorni, ore dei run (UTC), ritardo tipico di disponibilità (ore)
MODELLI = [
    ("gfs", ["ncep_gefs025", "ncep_gefs05"], 10, [0, 6, 12, 18], 5),
    ("ecmwf", ["ecmwf_ifs025_ensemble", "ecmwf_ifs025"], 10, [0, 12], 8),
    ("aifs", ["ecmwf_aifs025_ensemble", "ecmwf_aifs025"], 10, [0, 6, 12, 18], 8),
    ("aigfs", ["ncep_aigefs025", "ncep_aigfs025"], 10, [0, 6, 12, 18], 6),
    ("icon", ["dwd_icon_seamless_eps", "dwd_icon_global_eps", "icon_seamless_eps"], 7, [0, 6, 12, 18], 5),
]
VARIABILI = "temperature_850hPa,temperature_2m,precipitation"
PASSO = 6          # ore tra un valore e il successivo nei file salvati
CONSERVA_GIORNI = 45
PAUSA = 4
BASE = "https://ensemble-api.open-meteo.com"


def get(url, tentativi=4):
    for t in range(tentativi):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=90) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 400:
                return {"error": True}
            if e.code in (429, 502, 503, 504):
                time.sleep(70 if e.code == 429 else 20)
                continue
            return None
        except Exception as e:  # noqa
            print("  errore:", e)
            time.sleep(10)
    return None


def run_del_modello(ident, cicli, ritardo):
    """Ora (UTC) dell'ultimo run disponibile: la legge dal sito, altrimenti la stima."""
    m = get("%s/data/%s/static/meta.json" % (BASE, ident), 2)
    if isinstance(m, dict) and m.get("last_run_initialisation_time"):
        return datetime.fromtimestamp(m["last_run_initialisation_time"], timezone.utc)
    ora = datetime.now(timezone.utc) - timedelta(hours=ritardo)
    c = [h for h in cicli if h <= ora.hour]
    if c:
        return ora.replace(hour=c[-1], minute=0, second=0, microsecond=0)
    return (ora - timedelta(days=1)).replace(hour=cicli[-1], minute=0, second=0, microsecond=0)


def membri(h, chiave):
    """Restituisce [controllo, membro1, ...] come liste di valori."""
    import re
    rx = re.compile(r"^%s(_member(\d+))?(_[a-z0-9_]+)?$" % re.escape(chiave))
    ctrl, mem = None, []
    for k, v in h.items():
        m = rx.match(k)
        if not m:
            continue
        if m.group(2) is not None:
            mem.append((int(m.group(2)), v))
        elif ctrl is None:
            ctrl = v
    mem.sort(key=lambda x: x[0])
    return ([ctrl] if ctrl is not None else []) + [v for _, v in mem]


def ha_dati(lista):
    return any(isinstance(x, (int, float)) for s in lista for x in s)


def scarica(la, lo, ids, giorni):
    for ident in ids:
        url = ("%s/v1/ensemble?latitude=%s&longitude=%s&hourly=%s&models=%s&timezone=GMT&forecast_days=%d"
               % (BASE, la, lo, VARIABILI, ident, giorni))
        j = get(url)
        if j and not j.get("error") and j.get("hourly", {}).get("time") and ha_dati(membri(j["hourly"], "temperature_850hPa")):
            return ident, j
        time.sleep(1)
    return None, None


def campiona(h, tempi, run, chiave, cumulata):
    """Un valore ogni PASSO ore a partire dal run, in decimi."""
    serie = membri(h, chiave)
    if not serie:
        return []
    idx0 = next((i for i, t in enumerate(tempi) if t >= run), None)
    if idx0 is None:
        return []
    out = []
    for s in serie:
        acc, partito, riga = 0.0, False, []
        for i in range(idx0, len(tempi)):
            x = s[i] if i < len(s) else None
            if cumulata:
                if isinstance(x, (int, float)):
                    acc += x
                    partito = True
                v = acc if partito else None
            else:
                v = x if isinstance(x, (int, float)) else None
            if (i - idx0) % PASSO == 0:
                riga.append(None if v is None else int(round(v * 10)))
        out.append(riga)
    return out


def main():
    arch = sys.argv[1] if len(sys.argv) > 1 else "archivio"
    base = os.path.join(arch, "spaghetti")
    os.makedirs(base, exist_ok=True)
    nuovi = 0
    for sigla, ids, giorni, cicli, rit in MODELLI:
        run = None
        for ident in ids:
            run = run_del_modello(ident, cicli, rit)
            break
        tag = run.strftime("%Y%m%d%H")
        print("== %s: ultimo run %s" % (sigla, tag))
        mancano = [l for l in LUOGHI if not os.path.exists(os.path.join(base, l[0], sigla, tag + ".json"))]
        if not mancano:
            print("   già archiviato")
            continue
        for lid, nome, la, lo in mancano:
            ident, j = scarica(la, lo, ids, giorni)
            time.sleep(PAUSA)
            if not j:
                print("   %s: nessun dato" % nome)
                continue
            h = j["hourly"]
            tempi = [datetime.strptime(t, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc) for t in h["time"]]
            doc = {"run": run.strftime("%Y-%m-%dT%H:%MZ"), "t0": run.strftime("%Y-%m-%dT%H:%M"), "dt": PASSO, "modello": sigla, "id": ident,
                   "v": {"t850": campiona(h, tempi, run, "temperature_850hPa", False),
                         "t2": campiona(h, tempi, run, "temperature_2m", False),
                         "p": campiona(h, tempi, run, "precipitation", True)}}
            if not doc["v"]["t850"]:
                print("   %s: run non ancora presente nei dati" % nome)
                continue
            cart = os.path.join(base, lid, sigla)
            os.makedirs(cart, exist_ok=True)
            with open(os.path.join(cart, tag + ".json"), "w") as f:
                json.dump(doc, f, separators=(",", ":"))
            nuovi += 1
            print("   %s: salvato (%d membri)" % (nome, len(doc["v"]["t850"])))
    # pulizia dei file vecchi e indice
    limite = (datetime.now(timezone.utc) - timedelta(days=CONSERVA_GIORNI)).strftime("%Y%m%d00")
    indice = {"agg": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "luoghi": {}}
    for lid, nome, la, lo in LUOGHI:
        d = {"nome": nome, "la": la, "lo": lo, "modelli": {}}
        for sigla, *_ in MODELLI:
            cart = os.path.join(base, lid, sigla)
            if not os.path.isdir(cart):
                continue
            runs = []
            for fn in sorted(os.listdir(cart)):
                if not fn.endswith(".json"):
                    continue
                if fn[:-5] < limite:
                    os.remove(os.path.join(cart, fn))
                else:
                    runs.append(fn[:-5])
            if runs:
                d["modelli"][sigla] = runs
        if d["modelli"]:
            indice["luoghi"][lid] = d
    with open(os.path.join(base, "index.json"), "w") as f:
        json.dump(indice, f, ensure_ascii=False, separators=(",", ":"))
    print("Nuovi file: %d" % nuovi)


if __name__ == "__main__":
    main()
