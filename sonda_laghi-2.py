#!/usr/bin/env python3
"""Sonda (una tantum): trova nel catalogo del Geoportale della Lombardia
il dataset dei LAGHI (specchi d'acqua), di cui non conosciamo ancora
l'identificativo esatto.

Non tocca il sito. Non indovina un link: scarica il catalogo completo
che il Geoportale stesso mette a disposizione (pulsante "Scarica il
catalogo completo" nella pagina di ricerca) e ci cerca dentro le righe
che parlano di laghi / specchi d'acqua, prendendo l'identificativo e il
link di download veri.
"""
import json
import os
import re
import urllib.request

UA = {"User-Agent": "prendiquota-laghi-sonda/1.0 (sito non commerciale)"}
PAGINA_RICERCA = "https://www.geoportale.regione.lombardia.it/ricerca"


def get(url, timeout=120):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def main():
    rapporto = {}
    print("Apro la pagina di ricerca del Geoportale...")
    html = get(PAGINA_RICERCA).decode("utf-8", "replace")

    # il pulsante "Scarica il catalogo completo" e' un <a href> vero (link JSF,
    # senza estensione nell'URL: il file arriva comunque, lo capiamo dal
    # contenuto scaricato, non dal nome)
    candidati_catalogo = []
    m = re.search(r'id="[^"]*downloadCatalogoLink"[^>]*href="([^"]+)"', html)
    if m:
        candidati_catalogo.append(m.group(1).replace("&amp;", "&"))
    rapporto["candidati_link_catalogo"] = candidati_catalogo
    print("  link al catalogo trovati:", candidati_catalogo)

    # in alternativa, cerchiamo direttamente nella pagina stessa link o id che
    # citino "specchi" o "lagh"
    menzioni = re.findall(r'[^"\'<>]{0,80}(?:specchi|lagh)[^"\'<>]{0,80}', html, re.IGNORECASE)
    rapporto["menzioni_dirette_in_pagina"] = menzioni[:30]
    print("  menzioni dirette di laghi/specchi nella pagina:", len(menzioni))

    if not candidati_catalogo:
        os.makedirs("uscita-sonda", exist_ok=True)
        with open("uscita-sonda/ricerca.html", "w") as f:
            f.write(html)
        rapporto["nota"] = "nessun link diretto al catalogo; vedi ricerca.html allegato e menzioni_dirette_in_pagina"
        return salva(rapporto)

    for link in candidati_catalogo[:3]:
        url = link if link.startswith("http") else "https://www.geoportale.regione.lombardia.it" + link
        print("Scarico catalogo da:", url)
        try:
            dati = get(url, timeout=180)
        except Exception as e:  # noqa
            print("  fallito:", e)
            continue
        print("  scaricati %d byte, firma: %r" % (len(dati), dati[:4]))
        testo = None
        if dati[:2] == b"PK":  # xlsx/zip: proviamo a leggerlo come foglio Excel
            os.makedirs("catalogo", exist_ok=True)
            with open("catalogo/catalogo.xlsx", "wb") as f:
                f.write(dati)
            try:
                import subprocess, sys as _sys
                subprocess.run([_sys.executable, "-m", "pip", "install", "-q", "openpyxl"], check=True)
                import openpyxl
                wb = openpyxl.load_workbook("catalogo/catalogo.xlsx", read_only=True, data_only=True)
                righe_testo = []
                for ws in wb.worksheets:
                    for row in ws.iter_rows(values_only=True):
                        riga = " | ".join(str(c) for c in row if c is not None)
                        righe_testo.append(riga)
                testo = "\n".join(righe_testo)
            except Exception as e:  # noqa
                print("  non leggibile come xlsx:", e)
        else:
            testo = dati.decode("utf-8", "replace")
        if testo is None:
            continue
        righe = [r for r in testo.splitlines() if re.search(r"specchi|lagh", r, re.IGNORECASE)]
        rapporto.setdefault("righe_catalogo_laghi", {})[url] = righe[:50]
        print("  righe che citano laghi/specchi:", len(righe))
        for r in righe[:15]:
            print("   -", r[:300])

    salva(rapporto)


def salva(rapporto):
    os.makedirs("uscita-sonda", exist_ok=True)
    with open("uscita-sonda/laghi.json", "w") as f:
        json.dump(rapporto, f, indent=1, ensure_ascii=False)
    print(json.dumps(rapporto, indent=1, ensure_ascii=False)[:6000])


if __name__ == "__main__":
    main()
