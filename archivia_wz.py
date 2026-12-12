#!/usr/bin/env python3
"""Archivio dei grafici ensemble di Wetterzentrale (usati con il loro permesso, con citazione della fonte).

Ogni due ore legge da Wetterzentrale qual è l'ultimo run uscito e, se è nuovo, ne salva il grafico:
(Wetterzentrale disegna sempre i dati più recenti: il run si legge dalla loro pagina, non si può chiedere un run vecchio, quindi l'archivio parte da quando è attivo.)
    wz/<geoid>/<modello>/<grafico>/<AAAAMMGGHH>.png
Tiene gli ultimi GIORNI giorni e scrive wz/index.json, che il sito legge.

Per aggiungere una località: scrivi in LUOGHI il numero (geoid) e il nome. Il numero lo trovi nell'indirizzo
della pagina di Wetterzentrale ("geoid=..."). Più località = più spazio: ogni run di ogni grafico pesa circa 100 KB.
"""
import datetime, json, os, re, sys, time, urllib.request

LUOGHI = {  # geoid: nome
    "77497": "Alzate Brianza",
    "73478": "Milano",
    "70768": "Varese",
}
# (modello su Wetterzentrale, grafico)
SERIE = [("gfs", "201"), ("ecm", "201"), ("aifs", "201"), ("gem", "201"), ("ico", "202"), ("gfs", "202"), ("ecm", "202")]
GIORNI = 14
BASE = "https://wetterzentrale.de/de/ens_image.php"
PAGINA = "https://wetterzentrale.de/de/show_diagrams.php"
UA = "PrendiQuotaArchivio/1.0 (+https://prendiquota.com; uso autorizzato da Wetterzentrale)"
MIN_BYTE = 15000


def scarica(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as r:
        tipo = r.headers.get("Content-Type", "")
        dati = r.read()
    if not tipo.startswith("image/") or len(dati) < MIN_BYTE:
        raise ValueError("risposta non valida (%s, %d byte)" % (tipo, len(dati)))
    return dati


def pagina(g, modello, var):
    """Legge la pagina di Wetterzentrale (senza indicare il run): dentro c'è il grafico dell'ultimo run vero."""
    url = "%s?geoid=%s&model=%s&var=%s&lid=ENS&bw=1" % (PAGINA, g, modello, var)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as r:
        html = r.read().decode("utf-8", "replace")
    m = re.search(r"ens_image\.php\?([^\"'\s<>]+)", html)
    if not m:
        raise ValueError("grafico non trovato nella pagina")
    q = m.group(1).replace("&amp;", "&")
    run = re.search(r"(?:^|&)run=(\d+)", q)
    dt = re.search(r"(?:^|&)date=(\d{4})-(\d{2})-(\d{2})", q)
    if not run or not dt:
        raise ValueError("run non indicato nella pagina")
    t = datetime.datetime(int(dt.group(1)), int(dt.group(2)), int(dt.group(3)), int(run.group(1)), tzinfo=datetime.timezone.utc)
    return t, BASE + "?" + q


def indice(radice):
    base = os.path.join(radice, "wz")
    serie = []
    for g in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        pg = os.path.join(base, g)
        if not os.path.isdir(pg):
            continue
        for m in sorted(os.listdir(pg)):
            for v in sorted(os.listdir(os.path.join(pg, m))):
                runs = sorted(f[:-4] for f in os.listdir(os.path.join(pg, m, v)) if re.fullmatch(r"\d{10}\.png", f))
                if runs:
                    serie.append({"g": g, "n": LUOGHI.get(g, g), "m": m, "v": v, "runs": runs})
    with open(os.path.join(base, "index.json"), "w") as f:
        json.dump({"aggiornato": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "serie": serie}, f, separators=(",", ":"))
    return len(serie)


def pulisci(radice, ora):
    limite = (ora - datetime.timedelta(days=GIORNI)).strftime("%Y%m%d00")
    tolti = 0
    for cart, _, files in os.walk(os.path.join(radice, "wz")):
        for f in files:
            if re.fullmatch(r"\d{10}\.png", f) and f[:-4] < limite:
                os.remove(os.path.join(cart, f)); tolti += 1
    return tolti


def main(radice):
    ora = datetime.datetime.now(datetime.timezone.utc)
    os.makedirs(os.path.join(radice, "wz"), exist_ok=True)
    nuovi = errori = 0
    for g in LUOGHI:
        for modello, var in SERIE:
            try:
                t, url = pagina(g, modello, var)
                cart = os.path.join(radice, "wz", g, modello, var)
                dest = os.path.join(cart, t.strftime("%Y%m%d%H") + ".png")
                if os.path.exists(dest):
                    time.sleep(0.6)
                    continue
                dati = scarica(url)
            except Exception as e:  # noqa
                errori += 1
                print("  non salvato", LUOGHI[g], modello, var, "->", e)
                time.sleep(1)
                continue
            os.makedirs(cart, exist_ok=True)
            with open(dest, "wb") as f:
                f.write(dati)
            nuovi += 1
            print("  salvato", LUOGHI[g], modello, var, t.strftime("%d/%m %HZ"), len(dati) // 1024, "KB")
            time.sleep(1.2)
    tolti = pulisci(radice, ora)
    n = indice(radice)
    print("grafici nuovi: %d, errori: %d, eliminati (vecchi): %d, serie in archivio: %d" % (nuovi, errori, tolti, n))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "archivio-wz")
