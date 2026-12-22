#!/usr/bin/env python3
"""Scarica i contorni dei laghi della Lombardia da OpenStreetMap (Overpass
API) e li trasforma in un file leggero (laghi.json) pronto per la mappa.

Regione Lombardia non pubblica i laghi come dataset scaricabile a parte
(sono dentro pacchetti topografici generici, poco pratici da usare). Per
i laghi usiamo quindi OpenStreetMap, dati liberi sotto licenza ODbL -
basta citare "OpenStreetMap contributors" - interrogati con l'Overpass
API pubblica (nessuna chiave richiesta, nessun costo).

Prendiamo solo i laghi naturali con un nome e un'area minima (per
escludere stagni e laghetti insignificanti), dentro i confini della
Lombardia.
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

UA = {"User-Agent": "prendiquota-laghi/1.0 (sito non commerciale)"}

# più server Overpass pubblici equivalenti: se uno è sovraccarico (502/504)
# o irraggiungibile, si prova il successivo
SERVER_OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.openstreetmap.ru/api/interpreter",
]

# bounding box approssimativo della Lombardia (sud, ovest, nord, est)
BBOX = (44.6, 8.4, 46.7, 11.5)

QUERY = """
[out:json][timeout:120];
(
  relation["natural"="water"]["water"="lake"]["name"]({s},{w},{n},{e});
  way["natural"="water"]["water"="lake"]["name"]({s},{w},{n},{e});
  relation["natural"="water"]["name"]["water"!="reservoir"]["water"!="river"]["water"!="stream"]["water"!="canal"]["water"!="ditch"]["water"!="fish_pass"]({s},{w},{n},{e});
);
out geom;
""".format(s=BBOX[0], w=BBOX[1], n=BBOX[2], e=BBOX[3])


def get(url, dati=None, timeout=150):
    req = urllib.request.Request(url, data=dati, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def interroga_overpass(corpo, tentativi_per_server=2, attesa=20):
    """Prova i server Overpass in lista, con qualche tentativo e attesa su
    ciascuno, prima di passare al successivo (i 502/504 sono spesso
    sovraccarichi momentanei, non errori permanenti)."""
    ultimo_errore = None
    for server in SERVER_OVERPASS:
        for tentativo in range(1, tentativi_per_server + 1):
            try:
                print("  provo %s (tentativo %d/%d)..." % (server, tentativo, tentativi_per_server))
                corpo_risposta = get(server, dati=corpo)
                if not corpo_risposta.strip():
                    raise ValueError("risposta vuota dal server")
                # verifica che sia JSON valido prima di accettarla, altrimenti
                # si passa al prossimo server/tentativo invece di far esplodere
                # il json.loads fuori da questo ciclo
                json.loads(corpo_risposta)
                return corpo_risposta
            except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError,
                    ValueError, json.JSONDecodeError) as e:
                ultimo_errore = e
                print("    fallito:", e)
                if tentativo < tentativi_per_server:
                    time.sleep(attesa)
    raise RuntimeError("Tutti i server Overpass hanno fallito. Ultimo errore: %s" % ultimo_errore)


def area_approssimata(punti):
    """Area approssimata (in km^2) di un poligono lat/lon, per scartare laghetti."""
    if len(punti) < 3:
        return 0.0
    area = 0.0
    km_per_grado_lat = 111.0
    lat_media = sum(p[0] for p in punti) / len(punti)
    km_per_grado_lon = 111.0 * abs(__import__("math").cos(__import__("math").radians(lat_media)))
    for i in range(len(punti)):
        lat1, lon1 = punti[i]
        lat2, lon2 = punti[(i + 1) % len(punti)]
        x1, y1 = lon1 * km_per_grado_lon, lat1 * km_per_grado_lat
        x2, y2 = lon2 * km_per_grado_lon, lat2 * km_per_grado_lat
        area += x1 * y2 - x2 * y1
    return abs(area) / 2.0


def main():
    print("Interrogo Overpass (OpenStreetMap) per i laghi della Lombardia...")
    corpo = urllib.parse.urlencode({"data": QUERY}).encode()
    risposta = json.loads(interroga_overpass(corpo))
    elementi = risposta.get("elements", [])
    print("  elementi ricevuti:", len(elementi))

    # prefissi tipici di fiumi/torrenti/canali, nel caso qualche corso
    # d'acqua sfugga comunque al filtro Overpass sul tag "water"
    PREFISSI_NON_LAGO = ("fiume ", "torrente ", "rio ", "roggia ", "canale ",
                         "colatore ", "fosso ", "naviglio ", "scolmatore ")

    laghi = []
    visti = set()
    for el in elementi:
        tag = el.get("tags", {})
        nome = (tag.get("name") or "").strip()
        if not nome or nome.lower() in visti:
            continue
        if nome.lower().startswith(PREFISSI_NON_LAGO):
            continue
        anelli = []
        if el["type"] == "way" and "geometry" in el:
            anelli.append([[p["lat"], p["lon"]] for p in el["geometry"]])
        elif el["type"] == "relation":
            for m in el.get("members", []):
                if m.get("role") in ("outer", "") and "geometry" in m:
                    anelli.append([[p["lat"], p["lon"]] for p in m["geometry"]])
        if not anelli:
            continue
        area = max(area_approssimata(a) for a in anelli)
        if area < 0.05:  # scarta specchi d'acqua sotto 0.05 km^2 (laghetti insignificanti)
            continue
        visti.add(nome.lower())
        laghi.append({"nome": nome, "area_km2": round(area, 2), "anelli": anelli})

    laghi.sort(key=lambda x: -x["area_km2"])
    print("Totale laghi inclusi:", len(laghi))
    for l in laghi[:15]:
        print("  - %-30s %7.2f km2  (%d punti)" % (l["nome"], l["area_km2"], sum(len(a) for a in l["anelli"])))

    out = {"fonte": "© OpenStreetMap contributors (openstreetmap.org/copyright)",
           "licenza": "ODbL 1.0", "numero_laghi": len(laghi), "laghi": laghi}
    os.makedirs("uscita", exist_ok=True)
    with open("uscita/laghi.json", "w") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("laghi.json scritto: %.2f MB" % (os.path.getsize("uscita/laghi.json") / 1_000_000))


if __name__ == "__main__":
    main()
