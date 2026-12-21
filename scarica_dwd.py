#!/usr/bin/env python3
"""ICON-D2 e ICON globale direttamente dal DWD (dati aperti), appena i file escono (prima di Open-Meteo).

Salva, per i punti di una griglia regolare, queste grandezze per ogni passo del modello:
  t2 = temperatura a 2 m (gradi C), t850 = temperatura a 850 hPa (gradi C),
  pr = pioggia caduta nell'intervallo del passo (mm), zt = quota dello zero termico (metri sul mare).
La zona e' divisa in riquadri di 2x2 gradi (con un punto in piu' sul bordo per interpolare): il sito scarica solo
il riquadro della localita' scelta. Stesso formato di scarica_gfs.py.

Modelli:
  icond2 -> ICON-D2 (circa 2 km, 48 h, un run ogni 3 ore): lat 43-49, lon 5-15, griglia 0,05 gradi, ramo dati-icond2pt
  icon   -> ICON globale (13 km, 180 h, un run ogni 6 ore): lat 35-49, lon 5-19, griglia 0,125 gradi, ramo dati-icon

Uso: python scarica_dwd.py MODELLO CARTELLA_USCITA [--durata MINUTI] [--una-volta]
Scrive CARTELLA_USCITA/<cartella>/meta.json e CARTELLA_USCITA/<cartella>/<AAAAMMGGHH>/<lat>_<lon>.bin
e, se la cartella e' un deposito git con origine, pubblica ogni tappa sul ramo del modello.
"""
import datetime, json, os, re, shutil, subprocess, sys, tempfile, time, urllib.request, urllib.error
from multiprocessing import Pool
from urllib.parse import unquote

import numpy as np

BASE = "https://opendata.dwd.de/weather/nwp/v1/m/"
UA = "PrendiQuota/1.0 (+https://prendiquota.com; dati aperti DWD, sito non commerciale)"
VARS = ["t2", "t850", "pr", "zt", "nuv"]
SCALA = [10, 10, 10, 1, 1]
VUOTO = -32768
TILE = 2.0
ETA_MIN = 60          # un file e' usato solo se e' fermo da almeno 60 secondi (non in scrittura)
PAUSA = 90

CFG = {
    "icond2": dict(dom="icon-d2", ramo="dati-icond2pt", cart="icond2pt", nome="DWD ICON-D2", ore_run=3,
                   lat=(43.0, 49.0), lon=(5.0, 15.0), res=0.05, steps=list(range(0, 49)), tappe=[6, 12, 24, 48]),
    "icon": dict(dom="icon", ramo="dati-icon", cart="icon", nome="DWD ICON globale", ore_run=6,
                 lat=(35.0, 49.0), lon=(5.0, 19.0), res=0.125, steps=list(range(0, 79)) + list(range(81, 181, 3)),
                 tappe=[24, 72, 120, 180]),
}
VARDIR = {"t2": "T_2M", "t850": "T/lvt1/100/lv1/85000", "pr": "TOT_PREC", "zt": "HZEROCL", "nuv": "CLCT"}

C = None          # configurazione scelta
REG = []
GR = {}           # griglia: pesi di interpolazione
STEPS = []
NS = NLAT = NLON = TN = 0


def log(*a, **k):
    t = " ".join(str(x) for x in a)
    REG.append(datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M:%S ") + t)
    del REG[:-200]
    print(t, flush=True)


def scrivi_registro(uscita):
    try:
        with open(os.path.join(uscita, C["cart"], "registro.txt"), "w") as f:
            f.write("\n".join(REG) + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- rete
def http(url, binario=True, tentativi=4):
    ultimo = None
    for n in range(tentativi):
        try:
            rq = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(rq, timeout=120) as r:
                d = r.read()
            return d if binario else d.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                raise
            ultimo = e
        except Exception as e:  # noqa
            ultimo = e
        time.sleep(2 * (n + 1))
    raise ultimo


MESI = {m: i + 1 for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}


def elenco(url):
    """{nome: istante UTC (datetime) di modifica o None} di una cartella di opendata.dwd.de."""
    h = http(url, binario=False, tentativi=2)
    out = {}
    for m in re.finditer(r'href="([^"?/][^"]*)"[^\n]*?(\d\d)-(\w{3})-(\d{4}) (\d\d):(\d\d)', h):
        n = unquote(m.group(1))
        try:
            t = datetime.datetime(int(m.group(4)), MESI[m.group(3)], int(m.group(2)), int(m.group(5)), int(m.group(6)), tzinfo=datetime.timezone.utc)
        except Exception:  # noqa
            t = None
        out[n] = t
    for n in re.findall(r'href="([^"?/][^"]*)"', h):
        out.setdefault(unquote(n), None)
    return out


def cartelle_run(base):
    """{'AAAAMMGGHH': url della cartella s/ del run} per una variabile."""
    out = {}
    for n in elenco(base):
        n = n.strip("/")
        m = re.match(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):00", n)
        if m:
            out["".join(m.groups())] = base + n.replace(":", "%3A") + "/s/"
    return out


def nome_passo(h):
    return "PT%03dH00M.grib2" % h


def base_var(v):
    return "%s%s/p/%s/r/" % (BASE, C["dom"], VARDIR[v])


# ---------------------------------------------------------------- griglia nativa -> punti regolari
def prepara_griglia():
    if GR:
        return
    from scipy.spatial import Delaunay
    rl = cartelle_run("%s%s/p/CLAT/r/" % (BASE, C["dom"]))
    ro = cartelle_run("%s%s/p/CLON/r/" % (BASE, C["dom"]))
    comuni = sorted(set(rl) & set(ro), reverse=True)
    if not comuni:
        raise RuntimeError("coordinate CLAT/CLON non trovate")
    lat = valori_grib(http(rl[comuni[0]] + nome_passo(0)))
    lon = valori_grib(http(ro[comuni[0]] + nome_passo(0)))
    if np.nanmax(np.abs(lat)) < 3.5:
        lat, lon = np.degrees(lat), np.degrees(lon)
    la0, la1 = C["lat"]
    lo0, lo1 = C["lon"]
    marg = 0.6
    idx = np.where((lon >= lo0 - marg) & (lon <= lo1 + marg) & (lat >= la0 - marg) & (lat <= la1 + marg))[0]
    log("  griglia %s: %d punti totali, %d nella zona" % (C["nome"], lat.size, idx.size))
    if idx.size < 500:
        raise RuntimeError("troppo pochi punti della griglia nella zona (%d)" % idx.size)
    pts = np.column_stack([lon[idx], lat[idx]])
    tri = Delaunay(pts)
    glat = la1 - np.arange(NLAT) * C["res"]            # dal nord
    glon = lo0 + np.arange(NLON) * C["res"]
    GX, GY = np.meshgrid(glon, glat)
    P = np.column_stack([GX.ravel(), GY.ravel()])
    simp = tri.find_simplex(P)
    ok = simp >= 0
    s = np.where(ok, simp, 0)
    Tm = tri.transform[s]
    b = np.einsum("ijk,ik->ij", Tm[:, :2, :], P - Tm[:, 2, :])
    w = np.column_stack([b, 1 - b.sum(axis=1)])
    verts = tri.simplices[s]
    # fuori dall'area coperta dal modello: vuoto
    from scipy.spatial import cKDTree
    dist, _ = cKDTree(pts).query(P)
    ok &= dist < (0.08 if C["cart"] == "icond2pt" else 0.3)
    GR.update(idx=idx, w=w, verts=verts, ok=ok, n=lat.size)


def valori_grib(dati):
    import pygrib
    with tempfile.NamedTemporaryFile(suffix=".grib2", delete=False) as f:
        f.write(dati)
        nome = f.name
    try:
        g = pygrib.open(nome)[1]
        v = np.ma.filled(g.values, np.nan).astype(np.float64).ravel()
        v[(v >= 9998) | (v <= -9998) | ~np.isfinite(v)] = np.nan
        return v
    finally:
        os.unlink(nome)


def campo(url):
    """Scarica un file e lo porta sulla griglia regolare (NLAT x NLON, dal nord)."""
    v = valori_grib(http(url))
    if v.size != GR["n"]:
        raise RuntimeError("numero di punti inatteso: %d invece di %d" % (v.size, GR["n"]))
    vz = v[GR["idx"]]
    z = np.einsum("ij,ij->i", vz[GR["verts"]], GR["w"])    # NaN se un vertice e' vuoto
    z[~GR["ok"]] = np.nan
    return z.reshape(NLAT, NLON)


def lavoro(arg):
    i, urls = arg
    try:
        t2 = campo(urls["t2"]) - 273.15
        t8 = campo(urls["t850"]) - 273.15
        cum = campo(urls["pr"]) if STEPS[i] > 0 else np.zeros((NLAT, NLON))
        try:
            zt = campo(urls["zt"])
        except Exception:  # noqa
            zt = np.full((NLAT, NLON), np.nan)
        try:
            nuv = campo(urls["nuv"])
        except Exception:  # noqa
            nuv = np.full((NLAT, NLON), np.nan)
        return (i, t2, t8, cum, zt, nuv, None)
    except Exception as e:  # noqa
        return (i, None, None, None, None, None, "%s: %s" % (type(e).__name__, str(e)[:200]))


# ---------------------------------------------------------------- stato e pubblicazione
class Stato:
    def __init__(self, run):
        self.run = run
        self.A = np.full((len(VARS), NS, NLAT, NLON), np.nan, dtype="float32")
        self.cum = np.full((NS, NLAT, NLON), np.nan, dtype="float32")
        self.fatti = set()
        self.pubblicati = set()
        self.err_pub = False


def contigui(st):
    ultimo = -1
    for i in range(NS):
        if i in st.fatti:
            ultimo = STEPS[i]
        else:
            break
    return ultimo


def tabella_pioggia(st, fino):
    pr = np.full((NS, NLAT, NLON), np.nan, dtype="float32")
    pr[0] = 0.0
    for i in range(1, NS):
        if STEPS[i] > fino or i not in st.fatti or (i - 1) not in st.fatti:
            continue
        pr[i] = np.maximum(0, st.cum[i] - st.cum[i - 1])
    return pr


def controllo(Q):
    limiti = [(-45, 50), (-50, 35), (0, 400), (-600, 7000), (0, 100)]
    for k, (lo, hi) in enumerate(limiti):
        x = Q[k][Q[k] != VUOTO].astype("float64") / SCALA[k]
        if x.size == 0:
            if k in (3, 4):  # zt e nuv possono mancare (campo non sempre pubblicato) senza bloccare il resto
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
    for k in range(len(VARS)):
        q = np.round(A[k].astype("float64") * SCALA[k])
        q = np.where(np.isnan(q), VUOTO, np.clip(q, -32767, 32767))
        Q[k] = q.astype("int16")
    controllo(Q)
    base = os.path.join(uscita, C["cart"])
    cart = os.path.join(base, nome)
    os.makedirs(cart, exist_ok=True)
    la0, la1 = C["lat"]
    lo0, lo1 = C["lon"]
    res = C["res"]
    n = 0
    a = la0
    while a < la1 - 1e-9:
        b = lo0
        while b < lo1 - 1e-9:
            i0 = int(round((la1 - (a + TILE)) / res))
            j0 = int(round((b - lo0) / res))
            t = np.ascontiguousarray(Q[:, :, i0:i0 + TN, j0:j0 + TN])
            with open(os.path.join(cart, "%d_%d.bin" % (a, b)), "wb") as f:
                f.write(t.astype("<i2").tobytes())
            n += 1
            b += TILE
        a += TILE
    meta = {
        "run": nome, "runMs": int(run.timestamp() * 1000), "passi": STEPS, "fino": fino, "completo": fino >= STEPS[-1],
        "lat0": la0, "lat1": la1, "lon0": lo0, "lon1": lo1, "riquadro": TILE, "punti": TN, "res": res,
        "scala": SCALA, "vuoto": VUOTO, "vars": VARS,
        "formato": "int16 little endian, ordine [var][passo][riga dal nord][colonna da ovest]; t2,t850 gradi C x10; pr mm dell'intervallo x10; zt metri; nuv nuvolosita' totale % (CLCT)",
        "fonte": C["nome"] + " (opendata.dwd.de)", "generato": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
    }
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
    g("commit", "-qm", "Dati %s" % C["nome"])
    g("push", "-f", "-q", "origin", "%s:%s" % (ramo, C["ramo"]))
    log("  pubblicato su %s" % C["ramo"])


# ---------------------------------------------------------------- ciclo
def elenchi_run():
    """{var: {run: url cartella s/}} per le 4 variabili."""
    return {v: cartelle_run(base_var(v)) for v in VARS}


def ultimo_run(E):
    comuni = set(E["t2"])
    for v in VARS:
        comuni &= set(E[v])
    for run in sorted(comuni, reverse=True):
        # il run vale se il passo 0 c'e' per tutte le variabili
        try:
            ok = all(nome_passo(0) in elenco(E[v][run]) for v in VARS)
        except Exception:  # noqa
            ok = False
        if ok:
            return run
    return None


def giro(uscita, st):
    E = elenchi_run()
    run_s = ultimo_run(E)
    if run_s is None:
        log("nessun run trovato")
        return st
    run = datetime.datetime.strptime(run_s, "%Y%m%d%H").replace(tzinfo=datetime.timezone.utc)
    if st is None or st.run != run:
        log("run %s: parto" % run.strftime("%Y%m%d %HZ"))
        st = Stato(run)
    prepara_griglia()
    # passi massimi del run (i run delle 06 e 18 dell'ICON globale arrivano a 120 ore)
    passi_run = [h for h in STEPS if not (C["cart"] == "icon" and run.hour in (6, 18) and h > 120)]
    liste = {v: elenco(E[v][run_s]) for v in VARS}
    ora = datetime.datetime.now(datetime.timezone.utc)
    nuovi = []
    for i, h in enumerate(STEPS):
        if h not in passi_run:
            break
        if i in st.fatti:
            continue
        pronto = True
        for v in VARS:
            t = liste[v].get(nome_passo(h), "mancante")
            if t == "mancante":
                pronto = False
            elif t is not None and 0 <= (ora - t).total_seconds() < ETA_MIN:
                pronto = False
        if pronto:
            nuovi.append(i)
        else:
            break
    if nuovi:
        t0 = time.time()
        compiti = [(i, {v: E[v][run_s] + nome_passo(STEPS[i]) for v in VARS}) for i in nuovi]
        errori = 0
        with Pool(4) as pool:
            for (i, t2, t8, cum, zt, nuv, err) in pool.imap_unordered(lavoro, compiti, chunksize=1):
                if err:
                    errori += 1
                    if errori <= 3:
                        log("  errore +%d h %s" % (STEPS[i], err))
                    continue
                st.A[0, i], st.A[1, i], st.A[3, i], st.A[4, i] = t2, t8, zt, nuv
                st.cum[i] = cum if STEPS[i] > 0 else 0.0
                st.fatti.add(i)
        if errori and not st.err_pub:
            st.err_pub = True
            scrivi_registro(uscita)
            try:
                pubblica(uscita)
            except Exception as e:  # noqa
                log("  pubblicazione registro fallita: %s" % e)
        log("  scaricati %d passi in %.0f s (errori %d); continui fino a +%d h" % (len(nuovi) - errori, time.time() - t0, errori, contigui(st)))
    c = contigui(st)
    fine_run = max(passi_run)
    tappe = [t for t in C["tappe"] if t <= fine_run]
    da_pub = [t for t in tappe if c >= t and t not in st.pubblicati]
    if c >= fine_run and fine_run not in st.pubblicati:
        da_pub.append(fine_run)
    if da_pub:
        try:
            n = scrivi(st, uscita, c)
            scrivi_registro(uscita)
            log("  scritti %d riquadri, passi fino a +%d h" % (n, c))
            pubblica(uscita)
            st.pubblicati.update(t for t in tappe + [fine_run] if t <= c)
        except Exception as e:  # noqa
            log("  pubblicazione fallita: %s" % e)
    return st


def init(nome):
    global C, STEPS, NS, NLAT, NLON, TN
    C = CFG[nome]
    STEPS = C["steps"]
    NS = len(STEPS)
    NLAT = int(round((C["lat"][1] - C["lat"][0]) / C["res"])) + 1
    NLON = int(round((C["lon"][1] - C["lon"][0]) / C["res"])) + 1
    TN = int(round(TILE / C["res"])) + 1


def main(nome, uscita, durata, una_volta):
    init(nome)
    os.makedirs(os.path.join(uscita, C["cart"]), exist_ok=True)
    fine = time.time() + durata * 60
    st = None
    while True:
        try:
            st = giro(uscita, st)
        except Exception as e:  # noqa
            log("giro fallito: %s: %s" % (type(e).__name__, e))
        if una_volta or time.time() + PAUSA > fine:
            break
        time.sleep(PAUSA)
    return 0


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("modello", choices=sorted(CFG))
    ap.add_argument("uscita", nargs="?", default=None)
    ap.add_argument("--durata", type=int, default=5, help="minuti di funzionamento")
    ap.add_argument("--una-volta", action="store_true")
    a = ap.parse_args()
    sys.exit(main(a.modello, a.uscita or ("uscita-" + a.modello), a.durata, a.una_volta))
