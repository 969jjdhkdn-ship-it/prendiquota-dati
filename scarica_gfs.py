#!/usr/bin/env python3
"""GFS (modello americano) direttamente da NOAA, appena i file escono (prima di Open-Meteo).

NOAA pubblica ogni run un pezzo alla volta: i primi giorni escono dopo circa 3 ore e mezza,
l'intero run (16 giorni) dopo circa 5 ore e mezza. Open-Meteo aspetta il run completo.
Qui si scarica ogni passo appena esce e si pubblica a tappe (primo giorno, 3 giorni, 5, 10, 16 giorni).

Salva la zona Italia e dintorni (lat 35-49, lon 5-19) a 0,25 gradi, passo di 1 ora fino a +120 h e di 3 ore fino a +384 h:
  t2 = temperatura a 2 m (gradi C), t850 = temperatura a 850 hPa (gradi C),
  pr = pioggia caduta nell'intervallo del passo (mm), zt = quota dello zero termico (metri sul mare).
La zona e' divisa in riquadri di 2x2 gradi (con un punto in piu' sul bordo per interpolare): il sito scarica solo
il riquadro della localita' scelta. Stesso schema usato per GEFS (scarica_gefs.py, che serve anche come libreria).

Uso: python scarica_gfs.py CARTELLA_USCITA [--durata MINUTI] [--una-volta]
Scrive CARTELLA_USCITA/gfs/meta.json e CARTELLA_USCITA/gfs/<AAAAMMGGHH>/<lat>_<lon>.bin
e, se la cartella e' un deposito git con origine, pubblica ogni tappa sul ramo dati-gfs.
"""
import datetime, json, os, re, shutil, subprocess, sys, time
from multiprocessing import Pool

import numpy as np

import scarica_gefs as G

S3 = "https://noaa-gfs-bdp-pds.s3.amazonaws.com"
STEPS = list(range(0, 121)) + list(range(123, 385, 3))   # 209 passi
NS = len(STEPS)
VARS = ["t2", "t850", "pr", "zt"]
SCALA = [10, 10, 10, 1]
VUOTO = -32768
NLAT, NLON = G.NLAT, G.NLON
TILE, TN, RES = G.TILE, G.TN, G.RES
LAT_MIN, LAT_MAX, LON_MIN, LON_MAX = G.LAT_MIN, G.LAT_MAX, G.LON_MIN, G.LON_MAX
TAPPE = [24, 72, 120, 240, 384]    # si pubblica quando i passi continui arrivano a queste ore
PAUSA = 120
REG = []


def log(*a, **k):
    t = " ".join(str(x) for x in a)
    REG.append(datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M:%S ") + t)
    del REG[:-200]
    print(t, flush=True)


def scrivi_registro(uscita):
    try:
        with open(os.path.join(uscita, "gfs", "registro.txt"), "w") as f:
            f.write("\n".join(REG) + "\n")
    except OSError:
        pass


def percorso(run, passo):
    d, hh = run.strftime("%Y%m%d"), run.strftime("%H")
    return "%s/gfs.%s/%s/atmos/gfs.t%sz.pgrb2.0p25.f%03d" % (S3, d, hh, hh, passo)


def ultimo_ciclo(ora):
    h = (ora.hour // 6) * 6
    t = datetime.datetime(ora.year, ora.month, ora.day, h, tzinfo=datetime.timezone.utc)
    for _ in range(5):
        if G.esiste(percorso(t, 0) + ".idx"):
            return t
        t -= datetime.timedelta(hours=6)
    return None


def ore_acc(fc):
    """'0-6 hour acc fcst' -> (0, 6); '0-5 day acc fcst' -> (0, 120). None se non e' un'accumulata."""
    m = re.match(r"^(\d+)-(\d+) (hour|day) acc", fc or "")
    if not m:
        return None
    k = 24 if m.group(3) == "day" else 1
    return int(m.group(1)) * k, int(m.group(2)) * k


def campo(url, righe, var, livello, filtro=None):
    cand = [i for i, (o, v, l, f) in enumerate(righe) if v == var and l == livello and (filtro is None or filtro(f))]
    if not cand:
        raise KeyError("%s %s non presente" % (var, livello))
    i = cand[-1]
    fine = righe[i + 1][0] - 1 if i + 1 < len(righe) else None
    return G.http(url, (righe[i][0], fine)), righe[i][3]


def lavoro(arg):
    run, passo = arg
    try:
        u = percorso(run, passo)
        r = G.righe_idx(u)
        b, _ = campo(u, r, "TMP", "2 m above ground")
        t2 = G.leggi_grib(b, NLAT, NLON, "g") - 273.15
        b, _ = campo(u, r, "TMP", "850 mb")
        t8 = G.leggi_grib(b, NLAT, NLON, "g") - 273.15
        try:
            b, _ = campo(u, r, "HGT", "0C isotherm")
            zt = G.leggi_grib(b, NLAT, NLON, "g")
        except KeyError:
            zt = np.full((NLAT, NLON), np.nan)
        cum = None
        if passo > 0:
            # la pioggia e' accumulata dall'inizio del run: serve il messaggio "0-N ore"
            b, _ = campo(u, r, "APCP", "surface", lambda f: (ore_acc(f) or (None, None))[0] == 0)
            cum = G.leggi_grib(b, NLAT, NLON, "g")
        return (passo, t2, t8, cum, zt, None)
    except Exception as e:  # noqa
        return (passo, None, None, None, None, "%s: %s" % (type(e).__name__, str(e)[:200]))


class Stato:
    def __init__(self, run):
        self.run = run
        self.A = np.full((4, NS, NLAT, NLON), np.nan, dtype="float64")
        self.cum = np.full((NS, NLAT, NLON), np.nan, dtype="float64")
        self.cum[0] = 0.0
        self.fatti = set()
        self.pubblicati = set()


def contigui(st):
    """Ultimo passo (in ore) tale che tutti i passi fino a li' sono stati scaricati."""
    ultimo = -1
    for i in range(NS):
        if i in st.fatti:
            ultimo = STEPS[i]
        else:
            break
    return ultimo


def tabella_pioggia(st, fino):
    """Pioggia di ogni intervallo (mm) dalle accumulate."""
    pr = np.full((NS, NLAT, NLON), np.nan, dtype="float64")
    pr[0] = 0.0
    for i in range(1, NS):
        if STEPS[i] > fino or i not in st.fatti or (i - 1) not in st.fatti:
            continue
        a, b = st.cum[i], st.cum[i - 1]
        pr[i] = np.maximum(0, a - b)
    return pr


def controllo(A):
    v = A.astype("float64")
    vuoto = A == VUOTO
    limiti = [(-45, 50), (-50, 35), (0, 400), (-600, 7000)]
    for k, (lo, hi) in enumerate(limiti):
        x = v[k][~vuoto[k]] / SCALA[k]
        if x.size == 0:
            if k == 3:
                continue
            raise ValueError("nessun dato per %s" % VARS[k])
        if x.min() < lo or x.max() > hi:
            raise ValueError("valori fuori scala per %s: %s..%s" % (VARS[k], x.min(), x.max()))


def scrivi(st, uscita, fino):
    run = st.run
    nome = run.strftime("%Y%m%d%H")
    A = st.A.copy()
    A[2] = tabella_pioggia(st, fino)
    for i in range(NS):
        if STEPS[i] > fino:
            A[:, i] = np.nan
    Q = np.empty(A.shape, dtype="int16")
    for k in range(4):
        q = np.round(A[k] * SCALA[k])
        q = np.where(np.isnan(q), VUOTO, np.clip(q, -32767, 32767))
        Q[k] = q.astype("int16")
    controllo(Q)
    cart = os.path.join(uscita, "gfs", nome)
    os.makedirs(cart, exist_ok=True)
    n = 0
    la0 = LAT_MIN
    while la0 < LAT_MAX:
        lo0 = LON_MIN
        while lo0 < LON_MAX:
            i0 = int(round((LAT_MAX - (la0 + TILE)) / RES))
            j0 = int(round((lo0 - LON_MIN) / RES))
            t = np.ascontiguousarray(Q[:, :, i0:i0 + TN, j0:j0 + TN])
            with open(os.path.join(cart, "%d_%d.bin" % (la0, lo0)), "wb") as f:
                f.write(t.astype("<i2").tobytes())
            n += 1
            lo0 += TILE
        la0 += TILE
    meta = {
        "run": nome, "runMs": int(run.timestamp() * 1000), "passi": STEPS, "fino": fino, "completo": fino >= STEPS[-1],
        "lat0": LAT_MIN, "lat1": LAT_MAX, "lon0": LON_MIN, "lon1": LON_MAX, "riquadro": TILE, "punti": TN, "res": RES,
        "scala": SCALA, "vuoto": VUOTO, "vars": VARS,
        "formato": "int16 little endian, ordine [var][passo][riga dal nord][colonna da ovest]; t2,t850 gradi C x10; pr mm dell'intervallo x10; zt metri",
        "fonte": "NOAA GFS 0,25 (noaa-gfs-bdp-pds)", "generato": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
    }
    base = os.path.join(uscita, "gfs")
    vecchi = sorted(d for d in os.listdir(base) if re.fullmatch(r"\d{10}", d) and d != nome)
    for d in vecchi[:-1]:
        shutil.rmtree(os.path.join(base, d), ignore_errors=True)
    with open(os.path.join(base, "meta.json"), "w") as f:
        json.dump(meta, f, separators=(",", ":"))
    return n


def pubblica(uscita):
    if not os.path.isdir(os.path.join(uscita, ".git")):
        return
    def g(*a, ok=False):
        r = subprocess.run(("git",) + a, cwd=uscita, capture_output=True, text=True)
        if r.returncode and not ok:
            raise RuntimeError("git %s: %s" % (" ".join(a[:2]), r.stderr.strip()[:200]))
        return r
    g("add", "-A")
    if g("diff", "--cached", "--quiet", ok=True).returncode == 0:
        log("  niente di nuovo da pubblicare")
        return
    ramo = "pub%d" % int(time.time())
    g("checkout", "-q", "--orphan", ramo)
    g("add", "-A")
    g("commit", "-qm", "Dati GFS da NOAA")
    g("push", "-f", "-q", "origin", "%s:dati-gfs" % ramo)
    log("  pubblicato su dati-gfs")


def giro(uscita, st):
    ora = datetime.datetime.now(datetime.timezone.utc)
    run = ultimo_ciclo(ora)
    if run is None:
        log("nessun ciclo GFS trovato"); return st
    if st is None or st.run != run:
        log("ciclo %s: parto" % run.strftime("%Y%m%d %HZ"), flush=True)
        st = Stato(run)
    # quali passi sono gia' usciti (si fermano al primo mancante: escono in ordine)
    nuovi = []
    for i in range(NS):
        if i in st.fatti:
            continue
        if G.esiste(percorso(run, STEPS[i]) + ".idx"):
            nuovi.append(i)
        else:
            break
    if nuovi:
        t0 = time.time()
        compiti = [(run, STEPS[i]) for i in nuovi]
        errori = 0
        with Pool(8) as pool:
            for (p, t2, t8, cum, zt, err) in pool.imap_unordered(lavoro, compiti, chunksize=1):
                i = STEPS.index(p)
                if err:
                    errori += 1
                    if errori <= 3:
                        log("  errore f%03d %s" % (p, err), flush=True)
                    continue
                st.A[0, i], st.A[1, i], st.A[3, i] = t2, t8, zt
                if cum is not None:
                    st.cum[i] = cum
                st.fatti.add(i)
        if errori and not getattr(st, "err_pub", False):
            st.err_pub = True
            scrivi_registro(uscita)
            try:
                pubblica(uscita)
            except Exception as e:  # noqa
                log("  pubblicazione registro fallita: %s" % e)
        log("  scaricati %d passi in %.0f s (errori %d); continui fino a +%d h" % (len(nuovi) - errori, time.time() - t0, errori, contigui(st)), flush=True)
    c = contigui(st)
    da_pubblicare = [t for t in TAPPE if c >= t and t not in st.pubblicati]
    if da_pubblicare:
        try:
            fino = c
            n = scrivi(st, uscita, fino)
            scrivi_registro(uscita)
            log("  scritti %d riquadri, passi fino a +%d h" % (n, fino), flush=True)
            pubblica(uscita)
            st.pubblicati.update(t for t in TAPPE if t <= fino)
        except Exception as e:  # noqa
            log("  pubblicazione fallita: %s" % e, flush=True)
    return st


def main(uscita, durata, una_volta):
    os.makedirs(os.path.join(uscita, "gfs"), exist_ok=True)
    fine = time.time() + durata * 60
    st = None
    while True:
        try:
            st = giro(uscita, st)
        except Exception as e:  # noqa
            log("giro fallito: %s: %s" % (type(e).__name__, e), flush=True)
        if una_volta or time.time() + PAUSA > fine:
            break
        time.sleep(PAUSA)
    return 0


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("uscita", nargs="?", default="uscita-gfs")
    ap.add_argument("--durata", type=int, default=5, help="minuti di funzionamento")
    ap.add_argument("--una-volta", action="store_true")
    a = ap.parse_args()
    sys.exit(main(a.uscita, a.durata, a.una_volta))
