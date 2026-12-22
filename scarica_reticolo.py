#!/usr/bin/env python3
"""Scarica il Reticolo Idrografico Principale (fiumi e torrenti importanti)
di Regione Lombardia e lo trasforma in un file leggero (fiumi.json) pronto
per essere disegnato su una mappa Leaflet.

Fonte: Geoportale della Lombardia, "Reticolo Idrografico Regionale
Unificato" (RIRU) - licenza CC-BY 4.0 (citare "Regione Lombardia").
Usiamo solo i due strati che contengono i corsi d'acqua importanti:
  - Corsi_acqua_RIP  (Reticolo Idrico Principale, di competenza Regione)
  - Corsi_acqua_AIPO (corsi d'acqua di competenza dell'Agenzia Interregionale
    per il fiume Po)
Scartiamo il Reticolo Minore (RIM, canali comunali) e la Bonifica (RIB,
canali agricoli), che sono migliaia di piccoli tratti non significativi
per un bollettino pubblico.

Le coordinate originali sono in UTM32N (EPSG:32632): le convertiamo noi
stessi in latitudine/longitudine (WGS84) con la formula di proiezione
standard, senza bisogno di librerie pesanti, e semplifichiamo ogni tratto
(Douglas-Peucker) per non appesantire la pagina.
"""
import json
import math
import os
import re
import subprocess
import sys
import urllib.request
import zipfile

UA = {"User-Agent": "prendiquota-reticolo/1.0 (sito non commerciale)"}
PAGINA_DOWNLOAD = (
    "https://www.geoportale.regione.lombardia.it/download-pacchetti"
    "?p_p_id=dwnpackageportlet_WAR_gptdownloadportlet&p_p_lifecycle=0"
    "&p_p_state=normal&p_p_mode=view"
    "&_dwnpackageportlet_WAR_gptdownloadportlet_metadataid=r_lombar%3Ae8f83865-9405-48e3-ae4f-168d851f7208"
)
FONTE = "Regione Lombardia - Geoportale della Lombardia (CC-BY 4.0)"


def get(url, timeout=120):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def trova_link_zip(html):
    testo = html.decode("utf-8", "replace").replace("&quot;", '"').replace("&amp;", "&")
    pat = re.compile(r"downloadPackageJs\('([^']+)'.*?\"fileName\"\s*,\s*value\s*:\s*\"([^\"]+\.zip)\"", re.DOTALL)
    return [(u.replace("http://", "https://", 1), n) for u, n in pat.findall(testo)]


# ------------------------------------------------------------- UTM32N -> WGS84
# Formula standard di Snyder per la proiezione trasversa di Mercatore (UTM),
# ellissoide WGS84. Precisione ampiamente sufficiente per disegnare una mappa.
_A = 6378137.0
_F = 1 / 298.257223563
_K0 = 0.9996
_E2 = _F * (2 - _F)
_EP2 = _E2 / (1 - _E2)


def utm_a_wgs84(e, n, zona=32, nord=True):
    x = e - 500000.0
    y = n if nord else n - 10000000.0
    m = y / _K0
    mu = m / (_A * (1 - _E2 / 4 - 3 * _E2 ** 2 / 64 - 5 * _E2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - _E2)) / (1 + math.sqrt(1 - _E2))
    phi1 = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu)
            + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
            + (151 * e1 ** 3 / 96) * math.sin(6 * mu))
    c1 = _EP2 * math.cos(phi1) ** 2
    t1 = math.tan(phi1) ** 2
    n1 = _A / math.sqrt(1 - _E2 * math.sin(phi1) ** 2)
    r1 = _A * (1 - _E2) / (1 - _E2 * math.sin(phi1) ** 2) ** 1.5
    d = x / (n1 * _K0)
    lat = phi1 - (n1 * math.tan(phi1) / r1) * (
        d ** 2 / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1 ** 2 - 9 * _EP2) * d ** 4 / 24
        + (61 + 90 * t1 + 298 * c1 + 45 * t1 ** 2 - 252 * _EP2 - 3 * c1 ** 2) * d ** 6 / 720)
    lon0 = math.radians(zona * 6 - 183)
    lon = lon0 + (d - (1 + 2 * t1 + c1) * d ** 3 / 6
                  + (5 - 2 * c1 + 28 * t1 - 3 * c1 ** 2 + 8 * _EP2 + 24 * t1 ** 2) * d ** 5 / 120) / math.cos(phi1)
    return math.degrees(lat), math.degrees(lon)


# ------------------------------------------------------------- semplificazione
def douglas_peucker(punti, tolleranza):
    if len(punti) < 3:
        return punti
    (x1, y1), (x2, y2) = punti[0], punti[-1]
    dx, dy = x2 - x1, y2 - y1
    norma = math.hypot(dx, dy)
    dmax, idx = -1.0, 0
    for i in range(1, len(punti) - 1):
        px, py = punti[i]
        if norma == 0:
            d = math.hypot(px - x1, py - y1)
        else:
            d = abs(dy * px - dx * py + x2 * y1 - y2 * x1) / norma
        if d > dmax:
            dmax, idx = d, i
    if dmax > tolleranza:
        sinistra = douglas_peucker(punti[:idx + 1], tolleranza)
        destra = douglas_peucker(punti[idx:], tolleranza)
        return sinistra[:-1] + destra
    return [punti[0], punti[-1]]


def main():
    print("Apro la pagina di download del Geoportale...")
    html = get(PAGINA_DOWNLOAD)
    link = trova_link_zip(html)
    scelto_url, scelto_nome = next(((u, n) for u, n in link if "LOMBARDIA" in n.upper()), link[0])
    print("Scarico %s ..." % scelto_nome)
    dati = get(scelto_url, timeout=300)
    print("  %.1f MB scaricati" % (len(dati) / 1_000_000))

    os.makedirs("reticolo", exist_ok=True)
    zpath = "reticolo/reticolo.zip"
    with open(zpath, "wb") as f:
        f.write(dati)
    with zipfile.ZipFile(zpath) as z:
        z.extractall("reticolo")

    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pyshp"], check=True)
    import shapefile  # pyshp

    corsi = []
    for file_shp, fonte_corta, campo_nome, campo_tipo in (
        ("reticolo/Corsi_acqua_RIP.shp", "RIP", "NOME_PRINC", "TIPOLOGIA_"),
        ("reticolo/Corsi_acqua_AIPO.shp", "AIPO", "NOME", None),
    ):
        sf = shapefile.Reader(file_shp, encoding="cp1252", encodingErrors="replace")
        for sr in sf.iterShapeRecords():
            rec = sr.record.as_dict()
            geom = sr.shape
            if not geom.points:
                continue
            nome = (rec.get(campo_nome) or "").strip().title()
            tipo = (rec.get(campo_tipo) or "").strip(" ()").title() if campo_tipo else ""
            if not nome:
                continue
            # un contorno puo' avere piu' "parti" (segmenti separati)
            parti = list(geom.parts) + [len(geom.points)]
            tratti = []
            for i in range(len(parti) - 1):
                pts_utm = geom.points[parti[i]:parti[i + 1]]
                if len(pts_utm) < 2:
                    continue
                pts_piani = [(x, y) for x, y in pts_utm]
                pts_semplici = douglas_peucker(pts_piani, 15.0)  # tolleranza ~15 metri
                pts_wgs = [list(utm_a_wgs84(x, y))[::-1] for x, y in pts_semplici]  # [lon, lat]
                tratti.append(pts_wgs)
            if tratti:
                corsi.append({"nome": nome, "tipo": tipo, "fonte": fonte_corta, "tratti": tratti})
        print("  %s: %d elementi letti" % (file_shp, len(sf)))

    print("Totale corsi d'acqua inclusi:", len(corsi))
    fiumi = {"fonte": FONTE, "licenza": "CC-BY 4.0", "numero_corsi": len(corsi), "corsi": corsi}

    os.makedirs("uscita", exist_ok=True)
    with open("uscita/fiumi.json", "w") as f:
        json.dump(fiumi, f, ensure_ascii=False, separators=(",", ":"))
    dimensione = os.path.getsize("uscita/fiumi.json")
    print("fiumi.json scritto: %.2f MB" % (dimensione / 1_000_000))


if __name__ == "__main__":
    main()
