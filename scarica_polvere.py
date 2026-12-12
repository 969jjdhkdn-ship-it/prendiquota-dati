#!/usr/bin/env python3
"""Scarica da Copernicus (CAMS, Atmosphere Data Store) la polvere desertica ai livelli 850, 700 e 500 hPa
e scrive polvere.json (concentrazione stimata in microgrammi per metro cubo, fino a 72 ore).
Serve la chiave personale nella variabile d'ambiente ADS_KEY (Secret di GitHub)."""
import json
import os
import sys
import zipfile
from datetime import datetime, timedelta, timezone

URL = "https://ads.atmosphere.copernicus.eu/api"
DATASET = "cams-global-atmospheric-composition-forecasts"
VARIABILI = ["dust_aerosol_0.03-0.55um_mixing_ratio", "dust_aerosol_0.55-0.9um_mixing_ratio", "dust_aerosol_0.9-20um_mixing_ratio"]
LIVELLI = [850, 700, 500]
ORE = list(range(0, 73, 6))
AREA = [48, 5, 35, 20]  # nord, ovest, sud, est
# densita' approssimata dell'aria (kg/m3) per passare da rapporto di mescolanza a concentrazione
DENS = {850: 1.06, 700: 0.90, 500: 0.70}
USCITA = "polvere.json"


def run_disponibili():
    """Le ultime due esecuzioni del modello (00 e 12 UTC), la piu' recente per prima. I dati arrivano dopo circa 9 ore."""
    ora = datetime.now(timezone.utc) - timedelta(hours=9)
    r = ora.replace(minute=0, second=0, microsecond=0, hour=12 if ora.hour >= 12 else 0)
    return [r, r - timedelta(hours=12)]


def scarica(run):
    import cdsapi
    c = cdsapi.Client(url=URL, key=os.environ["ADS_KEY"], quiet=False)
    ultimo = None
    for formato in ("netcdf", "netcdf_zip"):
        richiesta = {
            "variable": VARIABILI,
            "pressure_level": [str(l) for l in LIVELLI],
            "date": [run.strftime("%Y-%m-%d/%Y-%m-%d")],
            "time": [run.strftime("%H:00")],
            "leadtime_hour": [str(h) for h in ORE],
            "type": ["forecast"],
            "data_format": formato,
            "area": AREA,
        }
        nome = "cams_%s_%s" % (run.strftime("%Y%m%d%H"), formato)
        try:
            print("richiesta", richiesta)
            c.retrieve(DATASET, richiesta, nome)
            return nome
        except Exception as e:  # noqa
            ultimo = e
            print("richiesta fallita (%s): %s" % (formato, e))
    raise ultimo


def apri(percorso):
    """Restituisce il percorso del file NetCDF (decomprime se e' uno zip)."""
    with open(percorso, "rb") as f:
        testa = f.read(4)
    if testa[:2] == b"PK":
        with zipfile.ZipFile(percorso) as z:
            nomi = [n for n in z.namelist() if n.endswith(".nc")]
            if not nomi:
                raise RuntimeError("zip senza file .nc: %s" % z.namelist())
            z.extract(nomi[0], "estratto")
            return os.path.join("estratto", nomi[0])
    return percorso


def trova_dim(dims, parole):
    for d in dims:
        if any(p in d.lower() for p in parole):
            return d
    return None


def elabora(Dataset, np, percorso, run):
    ds = Dataset(percorso)
    print("variabili nel file:", {k: (v.dimensions, getattr(v, "long_name", "")) for k, v in ds.variables.items()})
    polveri = [k for k, v in ds.variables.items()
               if "dust" in (getattr(v, "long_name", "") + k).lower() and ("mixing" in getattr(v, "long_name", "").lower() or k.startswith("aermr"))]
    if not polveri:
        raise RuntimeError("nessuna variabile di polvere nel file")
    print("variabili di polvere:", polveri)
    base = ds.variables[polveri[0]]
    dims = list(base.dimensions)
    d_lat = trova_dim(dims, ["lat"])
    d_lon = trova_dim(dims, ["lon"])
    d_liv = trova_dim(dims, ["level", "isobaric", "pressure"])
    if not (d_lat and d_lon and d_liv):
        raise RuntimeError("dimensioni inattese: %s" % dims)
    tot = None
    for k in polveri:
        a = np.ma.filled(ds.variables[k][:].astype("float64"), np.nan)
        tot = a if tot is None else tot + a
    lat = np.array(ds.variables[d_lat][:], dtype="float64")
    lon = np.array(ds.variables[d_lon][:], dtype="float64")
    liv = [int(round(x)) for x in np.array(ds.variables[d_liv][:], dtype="float64")]
    ia, io, il = dims.index(d_lat), dims.index(d_lon), dims.index(d_liv)
    altre = [i for i in range(len(dims)) if i not in (ia, io, il)]
    tot = np.transpose(tot, altre + [il, ia, io])
    n_t = int(np.prod([tot.shape[i] for i in range(len(altre))])) if altre else 1
    tot = tot.reshape((n_t,) + tot.shape[len(altre):])  # tempo, livello, lat, lon
    if lat[0] > lat[-1]:
        lat = lat[::-1]
        tot = tot[:, :, ::-1, :]
    if lon[0] > lon[-1]:
        lon = lon[::-1]
        tot = tot[:, :, :, ::-1]
    ore = ORE[:n_t]
    if n_t != len(ORE):
        print("attenzione: %d istanti nel file, %d richiesti" % (n_t, len(ORE)))
    st = round(float(np.median(np.diff(lat))), 4)
    out = {"aggiornato": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "run": run.strftime("%Y-%m-%dT%H:%MZ"),
           "st": st, "la0": round(float(lat[0]), 4), "lo0": round(float(lon[0]), 4), "nI": len(lat), "nJ": len(lon), "ore": ore, "livelli": {}}
    for n, p in enumerate(liv):
        dens = DENS.get(p, 0.9)
        serie = []
        for t in range(n_t):
            v = tot[t, n] * dens * 1e9  # kg/kg -> microgrammi/m3
            v = np.nan_to_num(v, nan=0.0, posinf=0.0, neginf=0.0)
            serie.append([round(float(x), 1) for x in v.reshape(-1)])
        out["livelli"][str(p)] = serie
    return out


def main():
    if not os.environ.get("ADS_KEY"):
        print("manca ADS_KEY: aggiungi il Secret su GitHub")
        sys.exit(2)
    import numpy as np
    from netCDF4 import Dataset
    ultimo = None
    for run in run_disponibili():
        try:
            f = scarica(run)
            doc = elabora(Dataset, np, apri(f), run)
            with open(USCITA, "w", encoding="utf-8") as fo:
                json.dump(doc, fo, separators=(",", ":"))
            print("scritto %s: run %s, %d istanti, griglia %dx%d" % (USCITA, doc["run"], len(doc["ore"]), doc["nI"], doc["nJ"]))
            return
        except Exception as e:  # noqa
            ultimo = e
            print("run %s non riuscito: %s" % (run, e))
    print("ERRORE:", ultimo)
    sys.exit(1)


if __name__ == "__main__":
    main()
