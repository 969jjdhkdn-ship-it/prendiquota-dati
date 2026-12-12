#!/usr/bin/env python3
"""Scarica direttamente da NOAA (archivio pubblico su Amazon S3) i 31 membri di GEFS e prepara i dati per gli spaghetti di Prendi Quota.

Salva solo la zona Italia e dintorni (lat 35-49, lon 5-19) a 0,25 gradi, ogni 6 ore fino a 384 ore (16 giorni):
  - temperatura a 2 m, temperatura a 850 hPa (portata a 0,25 gradi), pioggia di ogni intervallo di 6 ore.
La zona è divisa in riquadri di 2x2 gradi (con un punto in più sul bordo per interpolare): il sito scarica solo il riquadro
della località scelta.

Uso: python scarica_gefs.py CARTELLA_USCITA [--forza]
Scrive CARTELLA_USCITA/gefs/meta.json e CARTELLA_USCITA/gefs/<AAAAMMGGHH>/<lat>_<lon>.bin (interi a 16 bit, vedi LEGGIMI nel meta).
Se l'ultimo run completo è già in meta.json non fa niente (a meno di --forza).
"""
import datetime, json, math, os, re, shutil, sys, tempfile, time, urllib.request
from multiprocessing import Pool

import numpy as np

S3 = "https://noaa-gefs-pds.s3.amazonaws.com"
UA = "PrendiQuota/1.0 (+https://prendiquota.com; dati aperti NOAA)"
LAT_MAX, LAT_MIN, LON_MIN, LON_MAX = 49.0, 35.0, 5.0, 19.0
RES = 0.25
NLAT = int(round((LAT_MAX - LAT_MIN) / RES)) + 1   # 57
NLON = int(round((LON_MAX - LON_MIN) / RES)) + 1   # 57
STEPS = list(range(0, 385, 6))
PASSO_025_MAX = 240   # la griglia a 0,25 gradi di NOAA arriva a 240 ore
MEMBRI = ["c00"] + ["p%02d" % i for i in range(1, 31)]
TILE = 2.0
TN = int(TILE / RES) + 1                            # 9 punti per lato
VARS = ["t2", "t850", "pr"]
TENTATIVI = 4


# ---------------------------------------------------------------- rete
def http(url, intervallo=None, metodo="GET"):
    ultimo = None
    for n in range(TENTATIVI):
        try:
            h = {"User-Agent": UA}
            if intervallo:
                h["Range"] = "bytes=%d-%s" % (intervallo[0], "" if intervallo[1] is None else intervallo[1])
            req = urllib.request.Request(url, headers=h, method=metodo)
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read() if metodo == "GET" else b""
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                raise
            ultimo = e
        except Exception as e:  # noqa
            ultimo = e
        time.sleep(1.5 * (n + 1))
    raise ultimo


def esiste(url):
    try:
        http(url, metodo="HEAD")
        return True
    except Exception:  # noqa
        return False


def percorso(run, m, passo, tipo):
    d, hh = run.strftime("%Y%m%d"), run.strftime("%H")
    if tipo == "s":
        return "%s/gefs.%s/%s/atmos/pgrb2sp25/ge%s.t%sz.pgrb2s.0p25.f%03d" % (S3, d, hh, m, hh, passo)
    return "%s/gefs.%s/%s/atmos/pgrb2ap5/ge%s.t%sz.pgrb2a.0p50.f%03d" % (S3, d, hh, m, hh, passo)


def ultimo_run_completo(ora):
    """L'ultimo ciclo (00/06/12/18 UTC) di cui sono già usciti gli ultimi file dell'ultimo membro."""
    h = (ora.hour // 6) * 6
    t = datetime.datetime(ora.year, ora.month, ora.day, h, tzinfo=datetime.timezone.utc)
    for _ in range(6):
        if esiste(percorso(t, "p30", PASSO_025_MAX, "s") + ".idx") and esiste(percorso(t, "p30", STEPS[-1], "a") + ".idx"):
            return t
        t -= datetime.timedelta(hours=6)
    return None


# ---------------------------------------------------------------- GRIB
def righe_idx(url):
    testo = http(url + ".idx").decode("utf-8", "replace")
    righe = []
    for r in testo.strip().splitlines():
        p = r.split(":")
        if len(p) >= 6 and p[1].isdigit():
            righe.append((int(p[1]), p[3], p[4], p[5]))
    return righe


def pezzo(url, righe, var, livello):
    for i, (off, v, lev, fc) in enumerate(righe):
        if v == var and lev == livello:
            fine = righe[i + 1][0] - 1 if i + 1 < len(righe) else None
            return http(url, (off, fine)), fc
    raise KeyError("%s %s non presente in %s" % (var, livello, url))


_IND = {}


def leggi_grib(dati, n_lat, n_lon, passo_gr):
    """Decodifica un messaggio GRIB e ritaglia la zona. Restituisce un array (lat decrescente, lon crescente)."""
    import pygrib
    f = tempfile.NamedTemporaryFile(suffix=".grib2", delete=False)
    try:
        f.write(dati); f.close()
        g = pygrib.open(f.name)
        msg = g.message(1)
        val = np.ma.filled(msg.values.astype("float64"), np.nan)
        if passo_gr not in _IND:
            lats, lons = msg.latlons()
            la, lo = lats[:, 0], lons[0, :]
            lo = np.where(lo > 180, lo - 360, lo)
            ri = np.where((la <= LAT_MAX + 1e-6) & (la >= LAT_MIN - 1e-6))[0]
            ci = np.where((lo >= LON_MIN - 1e-6) & (lo <= LON_MAX + 1e-6))[0]
            ri = ri[np.argsort(-la[ri])]
            ci = ci[np.argsort(lo[ci])]
            _IND[passo_gr] = (ri, ci)
        ri, ci = _IND[passo_gr]
        out = val[np.ix_(ri, ci)]
        if out.shape != (n_lat, n_lon):
            raise ValueError("ritaglio inatteso %s invece di %s" % (out.shape, (n_lat, n_lon)))
        g.close()
        return out
    finally:
        try:
            os.unlink(f.name)
        except OSError:
            pass


def raddoppia(a):
    """Da griglia a 0,5 gradi a griglia a 0,25 (interpolazione lineare)."""
    for ax in (0, 1):
        a = np.moveaxis(a, ax, 0)
        o = np.empty((2 * a.shape[0] - 1,) + a.shape[1:], dtype=a.dtype)
        o[0::2] = a
        o[1::2] = (a[:-1] + a[1:]) / 2
        a = np.moveaxis(o, 0, ax)
    return a


def lavoro(arg):
    run, m, passo = arg
    try:
        us = percorso(run, m, passo, "s")
        ua = percorso(run, m, passo, "a")
        ra = righe_idx(ua)
        rs = righe_idx(us) if passo <= PASSO_025_MAX else None
        lungo = passo > PASSO_025_MAX   # oltre 240 ore NOAA pubblica solo la griglia a 0,5 gradi
        if lungo:
            b, _ = pezzo(ua, ra, "TMP", "2 m above ground")
            t2 = raddoppia(leggi_grib(b, (NLAT - 1) // 2 + 1, (NLON - 1) // 2 + 1, "a")) - 273.15
        else:
            b, _ = pezzo(us, rs, "TMP", "2 m above ground")
            t2 = leggi_grib(b, NLAT, NLON, "s") - 273.15
        b, _ = pezzo(ua, ra, "TMP", "850 mb")
        t8 = raddoppia(leggi_grib(b, (NLAT - 1) // 2 + 1, (NLON - 1) // 2 + 1, "a")) - 273.15
        pr, fc = None, None
        if passo > 0:
            if lungo:
                b, fc = pezzo(ua, ra, "APCP", "surface")
                pr = raddoppia(leggi_grib(b, (NLAT - 1) // 2 + 1, (NLON - 1) // 2 + 1, "a"))
            else:
                b, fc = pezzo(us, rs, "APCP", "surface")
                pr = leggi_grib(b, NLAT, NLON, "s")
        return (m, passo, t2, t8, pr, fc, None)
    except Exception as e:  # noqa
        return (m, passo, None, None, None, None, "%s: %s" % (type(e).__name__, str(e)[:200]))


def intervallo_acc(fc):
    mm = re.search(r"(\d+)-(\d+) hour acc", fc or "")
    if mm:
        return int(mm.group(1)), int(mm.group(2))
    return None


# ---------------------------------------------------------------- uscita
def scrivi(A, run, uscita):
    """A: array int16 [var][membro][passo][riga][colonna]. Scrive i riquadri e meta.json."""
    nome = run.strftime("%Y%m%d%H")
    cart = os.path.join(uscita, "gefs", nome)
    os.makedirs(cart, exist_ok=True)
    n = 0
    la0 = LAT_MIN
    while la0 < LAT_MAX:
        lo0 = LON_MIN
        while lo0 < LON_MAX:
            i0 = int(round((LAT_MAX - (la0 + TILE)) / RES))
            j0 = int(round((lo0 - LON_MIN) / RES))
            t = np.ascontiguousarray(A[:, :, :, i0:i0 + TN, j0:j0 + TN])
            with open(os.path.join(cart, "%d_%d.bin" % (la0, lo0)), "wb") as f:
                f.write(t.astype("<i2").tobytes())
            n += 1
            lo0 += TILE
        la0 += TILE
    meta = {
        "run": nome, "runMs": int(run.timestamp() * 1000), "passi": STEPS, "membri": len(MEMBRI),
        "lat0": LAT_MIN, "lat1": LAT_MAX, "lon0": LON_MIN, "lon1": LON_MAX, "riquadro": TILE, "punti": TN, "res": RES,
        "scala": 10, "vuoto": -32768, "vars": VARS,
        "formato": "int16 little endian, ordine [var][membro 0=controllo][passo][riga dal nord][colonna da ovest], valori x10 (gradi C; mm per ciascun intervallo di 6 ore)",
        "fonte": "NOAA GEFS (noaa-gefs-pds)", "generato": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
    }
    # tiene l'ultimo run e quello prima (chi ha ancora in cache il vecchio meta.json trova i suoi riquadri)
    base = os.path.join(uscita, "gefs")
    vecchi = sorted(d for d in os.listdir(base) if re.fullmatch(r"\d{10}", d) and d != nome)
    for d in vecchi[:-1]:
        shutil.rmtree(os.path.join(base, d), ignore_errors=True)
    with open(os.path.join(base, "meta.json"), "w") as f:
        json.dump(meta, f, separators=(",", ":"))
    return n


def controllo(A):
    """Sanità dei valori: se sono assurdi non si pubblica niente."""
    v = A.astype("float64")
    vuoto = A == -32768
    for k, (lo, hi) in enumerate([(-45, 50), (-50, 35), (0, 400)]):
        x = v[k][~vuoto[k]] / 10
        if x.size == 0 or x.min() < lo or x.max() > hi:
            raise ValueError("valori fuori scala per %s: %s..%s" % (VARS[k], x.min() if x.size else None, x.max() if x.size else None))
    if vuoto.mean() > 0.02:
        raise ValueError("troppi punti vuoti: %.1f%%" % (100 * vuoto.mean()))


def main(uscita, forza=False):
    ora = datetime.datetime.now(datetime.timezone.utc)
    run = ultimo_run_completo(ora)
    if not run:
        print("nessun run completo trovato negli ultimi 36 ore"); return 1
    nome = run.strftime("%Y%m%d%H")
    mp = os.path.join(uscita, "gefs", "meta.json")
    if not forza and os.path.exists(mp):
        try:
            if json.load(open(mp)).get("run") == nome:
                print("run %s già presente: niente da fare" % nome); return 0
        except Exception:  # noqa
            pass
    print("scarico il run %s (%d membri x %d passi)" % (nome, len(MEMBRI), len(STEPS)), flush=True)
    t0 = time.time()
    compiti = [(run, m, p) for m in MEMBRI for p in STEPS]
    NM, NS = len(MEMBRI), len(STEPS)
    A = np.full((3, NM, NS, NLAT, NLON), np.nan, dtype="float64")
    acc = {}
    errori = []
    with Pool(10) as pool:
        for k, (m, p, t2, t8, pr, fc, err) in enumerate(pool.imap_unordered(lavoro, compiti, chunksize=3)):
            if err:
                errori.append((m, p, err))
                if len(errori) <= 5:
                    print("  errore", m, "f%03d" % p, err, flush=True)
                continue
            im, ip = MEMBRI.index(m), STEPS.index(p)
            A[0, im, ip] = t2
            A[1, im, ip] = t8
            if pr is not None:
                acc[(im, ip)] = (pr, intervallo_acc(fc))
            else:
                A[2, im, ip] = 0
            if (k + 1) % 200 == 0:
                print("  %d/%d (%.0f s)" % (k + 1, len(compiti), time.time() - t0), flush=True)
    if len(errori) > 0.01 * len(compiti):
        print("troppi errori (%d su %d): non pubblico" % (len(errori), len(compiti)))
        for e in errori[:10]:
            print("  ", e)
        return 2
    # pioggia: da accumulata (come la dà NOAA) a quantità di ogni intervallo di 6 ore
    for im in range(NM):
        C = {0: 0.0}
        for ip in range(1, NS):
            if (im, ip) not in acc:
                continue
            v, iv = acc[(im, ip)]
            p = STEPS[ip]
            ini, fin = iv if iv else (p - 6, p)
            base = C.get(ini, 0.0) if ini > 0 else 0.0
            C[p] = base + v
            A[2, im, ip] = np.maximum(0, C[p] - C.get(p - 6, 0.0))
    A = np.nan_to_num(np.round(A * 10), nan=-32768).astype("int16")
    controllo(A)
    n = scrivi(A, run, uscita)
    print("fatto: %d riquadri, run %s, %d errori ignorati, %.0f s" % (n, nome, len(errori), time.time() - t0))
    return 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    sys.exit(main(args[0] if args else "uscita-gefs", "--forza" in sys.argv))
