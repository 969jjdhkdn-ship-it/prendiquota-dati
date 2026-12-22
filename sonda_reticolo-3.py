#!/usr/bin/env python3
"""Sonda (una tantum): scarica il Reticolo Idrografico Regionale Unificato
(RIRU) di Regione Lombardia dal Geoportale, e prima di ogni altra cosa
legge la licenza inclusa nel pacchetto e conta cosa contiene.

Non tocca il sito. Non assume nessuna licenza: la cerca nei file che
arrivano dentro lo zip stesso (quasi sempre un PDF o un file di testo
"leggimi"/metadati), e la riporta cosi' com'e' scritta.

Serve solo a capire, con il file vero, come sono fatti gli attributi
(per distinguere il Reticolo Principale dal Reticolo Minore) prima di
disegnare qualunque mappa.
"""
import json
import os
import re
import urllib.request
import zipfile

UA = {"User-Agent": "prendiquota-reticolo-sonda/1.0 (sito non commerciale)"}
METADATA_ID = "r_lombar:e8f83865-9405-48e3-ae4f-168d851f7208"
PAGINA_METADATI = (
    "https://www.geoportale.regione.lombardia.it/it/metadati"
    "?p_p_id=detailSheetMetadata_WAR_gptmetadataportlet&p_p_lifecycle=0"
    "&p_p_state=normal&p_p_mode=view"
    "&_detailSheetMetadata_WAR_gptmetadataportlet_identifier=" + METADATA_ID.replace(":", "%3A")
    + "&_jsfBridgeRedirect=true"
)
PAGINA_DOWNLOAD = (
    "https://www.geoportale.regione.lombardia.it/download-pacchetti"
    "?p_p_id=dwnpackageportlet_WAR_gptdownloadportlet&p_p_lifecycle=0"
    "&p_p_state=normal&p_p_mode=view"
    "&_dwnpackageportlet_WAR_gptdownloadportlet_metadataid=" + METADATA_ID
)


def get(url, timeout=120):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def trova_link_zip(html):
    """Cerca nella pagina di download il link vero al file .zip.

    Il pulsante "scarica" non e' un <a href>: e' una chiamata JavaScript
    del tipo downloadPackageJs('https://.../rlregis_download/service/
    package?dbId=NN&cod=NN', '_BLANK'), abbinata altrove nello stesso
    onclick a un fileName (es. "REGIONE_LOMBARDIA.zip"). Prendiamo
    entrambi dallo stesso attributo onclick.
    """
    testo = html.decode("utf-8", "replace").replace("&quot;", '"').replace("&amp;", "&")
    risultati = []
    pat = re.compile(r"downloadPackageJs\('([^']+)'.*?\"fileName\"\s*,\s*value\s*:\s*\"([^\"]+\.zip)\"", re.DOTALL)
    for m in pat.finditer(testo):
        url, nome = m.group(1), m.group(2)
        risultati.append((url.replace("http://", "https://", 1) if url.startswith("http://") else url, nome))
    # link .zip "normali" come riserva
    for l in re.findall(r'href="([^"]+\.zip[^"]*)"', testo, re.IGNORECASE):
        url = l if l.startswith("http") else "https://www.geoportale.regione.lombardia.it" + l
        risultati.append((url, os.path.basename(l)))
    return risultati


def cerca_licenza_in_pagina(html):
    """Cerca nella scheda metadati ufficiale la dicitura esatta della licenza
    (es. 'IODL 2.0', 'CC-BY-NC-SA 3.0 Italia', 'CC-BY 4.0', 'CC-BY-NC-ND 4.0')."""
    testo = html.decode("utf-8", "replace")
    pulito = re.sub(r"<[^>]+>", " ", testo)
    pulito = re.sub(r"\s+", " ", pulito)
    trovate = re.findall(r"(IODL\s*2\.0|CC[\s-]?BY[\s-]?NC[\s-]?SA\s*3\.0[^.<]*|CC[\s-]?BY[\s-]?NC[\s-]?ND\s*4\.0[^.<]*|CC[\s-]?BY\s*4\.0)",
                          pulito, re.IGNORECASE)
    # contesto attorno alla parola "Licenza"/"License" per leggerla a mano
    contesti = []
    for m in re.finditer(r"Licen[zs]", pulito, re.IGNORECASE):
        i = m.start()
        contesti.append(pulito[max(0, i - 30):i + 150].strip())
    return trovate, contesti[:10]


def main():
    rapporto = {"pagina_download": PAGINA_DOWNLOAD, "pagina_metadati": PAGINA_METADATI}

    print("Apro la scheda metadati ufficiale per leggere la licenza...")
    try:
        html_meta = get(PAGINA_METADATI)
        trovate, contesti = cerca_licenza_in_pagina(html_meta)
        rapporto["licenza_trovata_in_metadati"] = sorted(set(t.strip() for t in trovate))
        rapporto["licenza_contesti"] = contesti
        print("  licenze menzionate:", rapporto["licenza_trovata_in_metadati"])
        for c in contesti:
            print("   contesto:", c)
    except Exception as e:  # noqa
        rapporto["errore_metadati"] = str(e)
        print("  pagina metadati non raggiungibile:", e)

    print("Apro la pagina di download del Reticolo Idrografico...")
    try:
        html = get(PAGINA_DOWNLOAD)
    except Exception as e:  # noqa
        rapporto["errore"] = "pagina di download non raggiungibile: %s" % e
        return salva(rapporto)

    link = trova_link_zip(html)
    rapporto["link_zip_trovati"] = ["%s -> %s" % (u, n) for u, n in link]
    print("  link .zip trovati nella pagina:", len(link))
    for u, n in link[:15]:
        print("   -", n, u)

    if not link:
        rapporto["errore"] = "nessun link .zip trovato nella pagina (probabilmente il pulsante scarica usa javascript)"
        rapporto["suggerimento"] = "vedere html_pagina.html allegato per capire come e' fatto il pulsante"
        os.makedirs("uscita-sonda", exist_ok=True)
        with open("uscita-sonda/html_pagina.html", "wb") as f:
            f.write(html)
        return salva(rapporto)

    # prova il primo link che sembra la regione intera, altrimenti il primo in assoluto
    scelto_url, scelto_nome = next(((u, n) for u, n in link if "LOMBARDIA" in n.upper() or "REGIONE" in n.upper()), link[0])
    print("Scarico %s da: %s" % (scelto_nome, scelto_url))
    try:
        dati = get(scelto_url, timeout=300)
    except Exception as e:  # noqa
        rapporto["errore"] = "download del file zip fallito: %s" % e
        return salva(rapporto)
    print("  scaricati %.1f MB" % (len(dati) / 1_000_000))

    os.makedirs("reticolo", exist_ok=True)
    zpath = "reticolo/reticolo.zip"
    with open(zpath, "wb") as f:
        f.write(dati)

    with zipfile.ZipFile(zpath) as z:
        nomi = z.namelist()
        rapporto["file_nello_zip"] = nomi
        print("  file nello zip:", len(nomi))
        z.extractall("reticolo")

    # cerca la licenza: qualunque file che sembri un leggimi/metadati/licenza
    rapporto["licenza_testo"] = {}
    for root, _, files in os.walk("reticolo"):
        for fn in files:
            low = fn.lower()
            if any(p in low for p in ("leggimi", "readme", "licenz", "license", "metadat")) and low.endswith((".txt", ".xml", ".htm", ".html")):
                p = os.path.join(root, fn)
                try:
                    with open(p, "r", errors="replace") as f:
                        testo = f.read()
                    rapporto["licenza_testo"][fn] = testo[:4000]
                    print("  trovato possibile file di licenza/metadati:", fn, "(%d caratteri)" % len(testo))
                except Exception as e:  # noqa
                    print("  non leggibile:", fn, e)

    # elenca gli shapefile (.shp) trovati
    shp = [os.path.join(root, fn) for root, _, files in os.walk("reticolo") for fn in files if fn.lower().endswith(".shp")]
    rapporto["shapefile_trovati"] = shp
    print("  shapefile (.shp) trovati:", len(shp))
    for s in shp:
        print("   -", s)

    try:
        import subprocess, sys
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pyshp"], check=True)
        import shapefile  # pyshp
        rapporto["analisi_shapefile"] = {}
        for s in shp[:5]:
            try:
                sf = shapefile.Reader(s, encoding="cp1252", encodingErrors="replace")
                campi = [c[0] for c in sf.fields[1:]]
                n = len(sf)
                esempio = sf.record(0).as_dict() if n else {}
                # valori distinti di eventuali campi "tipo"/classificazione (sui primi 3000 record, per velocita')
                distinti = {}
                for campo in campi:
                    if re.search(r"tipo|class|strato|compet|rip|rim|stato", campo, re.IGNORECASE):
                        vals = {}
                        for i, rec in enumerate(sf.iterRecords()):
                            if i > 3000:
                                break
                            v = rec.as_dict().get(campo)
                            vals[str(v)] = vals.get(str(v), 0) + 1
                        distinti[campo] = dict(sorted(vals.items(), key=lambda kv: -kv[1])[:20])
                rapporto["analisi_shapefile"][s] = {
                    "numero_elementi": n, "campi": campi, "esempio_record": esempio,
                    "valori_distinti_campi_rilevanti": distinti,
                }
                print("  %s: %d elementi, campi: %s" % (s, n, campi))
                for campo, vals in distinti.items():
                    print("     %s ->" % campo, vals)
            except Exception as e:  # noqa
                print("  errore leggendo", s, ":", e)
                rapporto.setdefault("errori_shapefile", []).append("%s: %s" % (s, e))
    except Exception as e:  # noqa
        print("pyshp non disponibile/errore generale:", e)
        rapporto["errore_pyshp"] = str(e)

    salva(rapporto)


def salva(rapporto):
    os.makedirs("uscita-sonda", exist_ok=True)
    with open("uscita-sonda/reticolo.json", "w") as f:
        json.dump(rapporto, f, indent=1, ensure_ascii=False)
    corto = json.loads(json.dumps(rapporto))
    if "licenza_testo" in corto:
        corto["licenza_testo"] = {k: v[:500] for k, v in corto["licenza_testo"].items()}
    print(json.dumps(corto, indent=1, ensure_ascii=False)[:6000])


if __name__ == "__main__":
    main()
