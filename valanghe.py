#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Prendi Quota - bollettino valanghe nazionale, in formato EAWS/CAAML v6, pubblicato da AINEVA
(l'associazione che raccoglie i bollettini di tutte le regioni/province italiane che lo fanno)
in un unico file giornaliero che copre: Piemonte (IT-21), Valle d'Aosta (IT-23), Lombardia (IT-25),
Trentino e Alto Adige (IT-32-TN, IT-32-BZ), Veneto (IT-34), Friuli Venezia Giulia (IT-36) e Marche
(IT-57).

Lo script:
 1) scarica il bollettino del giorno (o di ieri/l'altro ieri, se quello di oggi non e' ancora uscito);
 2) per ogni zona omogenea valanghe (es. "IT-23-AO-01") estrae il grado di pericolo EAWS (1-5),
    i problemi tipici (tipo, quota, esposizioni) e il nome della zona;
 3) prova a recuperare il confine geografico della zona dai tile vettoriali (Mapbox Vector Tile)
    che lo stesso sito di AINEVA usa per individuare le zone al clic; se per una zona non si trova
    (es. tile mancante o schema del tile diverso dal previsto), la zona viene comunque inclusa
    nell'output ma con "geom": null, cosi' il sito puo' comunque mostrarne il nome e il grado anche
    senza poterci cliccare sopra;
 4) scarica anche i tile RASTER (immagini, gia' colorate da AINEVA secondo il grado di pericolo e
    il vero profilo del terreno) che lo stesso sito usa per disegnare la propria cartina, e li
    incolla insieme in una o piu' immagini uniche: e' quello che il sito mostra come colore delle
    zone, cosi' la cartina e' identica a quella ufficiale invece di essere ridisegnata (a mano, dai
    confini vettoriali) con forme piu' grezze.

Scrive valanghe.json e le immagini valanghe_*.png nella cartella corrente (poi il workflow li
pubblica sul branch dati).
"""
import io
import json
import math
import sys
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone

BULLETIN_BASE = 'https://bollettini.aineva.it/albina_files'

# Tile vettoriali (usati solo per sapere DOVE sono i confini delle zone, per il clic) e tile raster
# (le immagini gia' colorate che bollettini.aineva.it usa per disegnare la propria cartina: e' quella
# che copiamo per il colore vero e proprio). Stesso schema z/x/y per entrambi.
TILE_BASE = 'https://bollettini.aineva.it/eaws_pbf'
RASTER_BASE = 'https://bollettini.aineva.it/albina-base-maps-tms/v1'
TILE_ZOOM = 7
TILE_SIZE = 256
# Due riquadri geografici: l'arco alpino (dove sono quasi tutte le regioni) e l'Appennino marchigiano
# (Monti Sibillini / Fabrianese), molto piu' a sud.
TILE_BBOX = [
    (5.5, 44.0, 14.2, 47.8),   # arco alpino: Piemonte, Valle d'Aosta, Lombardia, Trentino-AA, Veneto, FVG
    (12.4, 42.6, 13.6, 43.4),  # Marche (Sibillini, Fabrianese)
]

LIVELLI = {'low': 1, 'moderate': 2, 'considerable': 3, 'high': 4, 'very_high': 5}
LIVELLI_IT = {1: 'debole', 2: 'moderato', 3: 'marcato', 4: 'forte', 5: 'molto forte'}
PROBLEMI_IT = {
    'new_snow': 'neve fresca', 'wind_slab': 'lastroni da vento', 'persistent_weak_layers': 'strati deboli persistenti',
    'wet_snow': 'neve bagnata', 'gliding_snow': 'slittamento di base', 'favourable_situation': 'situazione favorevole',
    'cornices': 'cornici',
}


def fetch_bytes(url, timeout=20):
    req = urllib.request.Request(url, headers={'User-Agent': 'prendiquota.com (bollettino valanghe)'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch_json(url, timeout=20):
    return json.loads(fetch_bytes(url, timeout).decode('utf-8'))


def fetch_json_ok(url, timeout=20):
    try:
        return fetch_json(url, timeout)
    except Exception:
        return None


def bollettino_del(data):
    url = '%s/%s/%s_AINEVA_it_CAAMLv6.json' % (BULLETIN_BASE, data, data)
    return fetch_json_ok(url)


def trova_bollettino():
    """Prova la data di oggi (ora italiana); se non c'e' ancora, quella di ieri/l'altro ieri."""
    oggi = datetime.now(timezone(timedelta(hours=1))).date()
    for delta in (0, 1, 2):
        d = (oggi - timedelta(days=delta)).isoformat()
        j = bollettino_del(d)
        if j and j.get('bulletins'):
            return d, j
    return None, None


def estrai_zone(j):
    """Da un bollettino CAAML v6 ritorna {regionID: {nome, liv, problemi}} prendendo, per ogni zona,
    il grado di pericolo piu' alto fra le fasce di quota del gruppo bollettino a cui appartiene."""
    zone = {}
    for b in j.get('bulletins', []):
        livs = [LIVELLI.get(dr.get('mainValue'), 0) for dr in b.get('dangerRatings', [])]
        liv = max(livs) if livs else 0
        problemi = []
        for p in b.get('avalancheProblems', []) or []:
            problemi.append({
                'tipo': PROBLEMI_IT.get(p.get('problemType'), p.get('problemType')),
                'quota': p.get('elevation') or {},
                'espo': p.get('aspects') or [],
            })
        for r in b.get('regions', []):
            rid = r.get('regionID')
            if not rid:
                continue
            nome = r.get('name') or rid
            prec = zone.get(rid)
            if prec is None or liv > prec['liv']:
                zone[rid] = {'nome': nome, 'liv': liv, 'problemi': problemi}
    return zone


# ---------------------------------------------------------------------------
# Geometria delle zone, dai tile vettoriali (Mapbox Vector Tile) della cartina
# di bollettini.aineva.it. Si prova a importare la libreria che li decodifica;
# se non e' installata (o il formato cambia), si va avanti senza geometria:
# le zone restano comunque nell'output, solo senza forma da disegnare.
# ---------------------------------------------------------------------------
try:
    import mapbox_vector_tile
    HA_MVT = True
except Exception:
    HA_MVT = False


def deg2num(lat, lon, zoom):
    lat_rad = math.radians(lat)
    n = 2.0 ** zoom
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n)
    return x, y


def tile_xy_range(bbox, zoom):
    lon_min, lat_min, lon_max, lat_max = bbox
    x1, y1 = deg2num(lat_max, lon_min, zoom)  # angolo nord-ovest
    x2, y2 = deg2num(lat_min, lon_max, zoom)  # angolo sud-est
    return range(min(x1, x2), max(x1, x2) + 1), range(min(y1, y2), max(y1, y2) + 1)


def tile_lonlat(zoom, tx, ty, extent):
    n = 2.0 ** zoom

    def transform(px, py):
        fx = tx + px / extent
        fy = ty + py / extent
        lon = fx / n * 360.0 - 180.0
        lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * fy / n))))
        return [round(lon, 6), round(lat, 6)]
    return transform


def raccogli_geometrie(region_ids):
    """Scarica e decodifica i tile vettoriali della mappa AINEVA, cercando nelle proprieta' di ogni
    poligono un valore uguale a uno degli id di zona del bollettino (region_ids). Ritorna
    {regionID: geometry-GeoJSON-o-None}. Qualsiasi errore (tile mancante, formato inatteso, libreria
    assente) viene ignorato zona per zona: non blocca mai lo script."""
    # Una zona puo' attraversare il confine tra due tile adiacenti: in quel caso compare, tagliata,
    # in entrambi. Bisogna quindi raccogliere TUTTI i pezzi trovati per ogni zona (in ogni tile dove
    # compare), non fermarsi al primo: altrimenti la forma risulta tagliata di netto lungo il bordo
    # del tile invece di seguire il profilo reale della zona (questo era il bug della versione precedente).
    pezzi = {}  # regionID -> lista di poligoni, ciascuno lista di anelli [lon,lat]
    if not HA_MVT:
        print('ATTENZIONE: libreria mapbox_vector_tile non disponibile, nessuna geometria scaricata.')
        return {}
    wanted = set(region_ids)
    for bbox in TILE_BBOX:
        xr, yr = tile_xy_range(bbox, TILE_ZOOM)
        for tx in xr:
            for ty in yr:
                url = '%s/%d/%d/%d.pbf' % (TILE_BASE, TILE_ZOOM, tx, ty)
                try:
                    raw = fetch_bytes(url, timeout=15)
                except Exception:
                    continue
                try:
                    layers = mapbox_vector_tile.decode(raw, default_options={'y_coord_down': False})
                except Exception:
                    continue
                for layer_name, layer in (layers or {}).items():
                    # le coordinate del decoder sono ancora in unita' locali del tile (0..extent):
                    # le ritrasformiamo qui in lon/lat, leggendo l'extent vero del layer (di solito
                    # 4096, ma non va assunto).
                    extent = layer.get('extent') or 4096
                    transform = tile_lonlat(TILE_ZOOM, tx, ty, extent)
                    for feat in layer.get('features', []):
                        geom = feat.get('geometry')
                        if not geom or geom.get('type') not in ('Polygon', 'MultiPolygon'):
                            continue
                        props = feat.get('properties') or {}
                        rid = None
                        for v in props.values():
                            if isinstance(v, str) and v in wanted:
                                rid = v
                                break
                        if not rid:
                            continue
                        poligoni = _poligoni_da_geom(geom, transform)
                        if poligoni:
                            pezzi.setdefault(rid, []).extend(poligoni)
    trovate = {}
    for rid, poligoni in pezzi.items():
        if len(poligoni) == 1:
            trovate[rid] = {'type': 'Polygon', 'coordinates': poligoni[0]}
        else:
            trovate[rid] = {'type': 'MultiPolygon', 'coordinates': poligoni}
    return trovate


# ---------------------------------------------------------------------------
# Immagine della cartina, dai tile RASTER (gia' colorati da AINEVA) della stessa mappa. Questa e'
# la parte che il sito mostra come colore delle zone: usando la loro stessa immagine, la cartina
# segue esattamente il profilo del terreno come quella ufficiale, invece di essere ridisegnata (a
# mano, dai confini vettoriali semplificati) con forme piu' grossolane.
# ---------------------------------------------------------------------------
try:
    from PIL import Image
    HA_PIL = True
except Exception:
    HA_PIL = False


def tile_lon(zoom, tx):
    return tx / (2.0 ** zoom) * 360.0 - 180.0


def tile_lat(zoom, ty):
    n = 2.0 ** zoom
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * ty / n))))


def mappa_raster(bbox, nomefile):
    """Scarica tutti i tile raster che coprono bbox e li incolla in un'unica immagine PNG (con
    trasparenza dove non c'e' nessuna zona). Ritorna {'img':nomefile,'bbox':[lonMin,lonMax,latMin,
    latMax]} (la vera area geografica coperta dall'immagine, per posizionarla sulla cartina), o None
    se la libreria Pillow non c'e' o non si riesce a scaricare nessun tile."""
    if not HA_PIL:
        print('ATTENZIONE: libreria Pillow non disponibile, niente immagine valanghe (%s).' % nomefile)
        return None
    xs, ys = (list(r) for r in tile_xy_range(bbox, TILE_ZOOM))
    foglio = Image.new('RGBA', (len(xs) * TILE_SIZE, len(ys) * TILE_SIZE), (0, 0, 0, 0))
    trovati = 0
    for i, tx in enumerate(xs):
        for j, ty in enumerate(ys):
            url = '%s/%d/%d/%d.webp' % (RASTER_BASE, TILE_ZOOM, tx, ty)
            try:
                raw = fetch_bytes(url, timeout=15)
                tile_img = Image.open(io.BytesIO(raw)).convert('RGBA')
                foglio.paste(tile_img, (i * TILE_SIZE, j * TILE_SIZE))
                trovati += 1
            except Exception:
                continue
    if trovati == 0:
        return None
    foglio.save(nomefile, 'PNG')
    bbox_vera = [tile_lon(TILE_ZOOM, xs[0]), tile_lon(TILE_ZOOM, xs[-1] + 1),
                 tile_lat(TILE_ZOOM, ys[-1] + 1), tile_lat(TILE_ZOOM, ys[0])]
    print('Immagine %s: %d/%d tile, area %s' % (nomefile, trovati, len(xs) * len(ys), bbox_vera))
    return {'img': nomefile, 'bbox': [round(v, 6) for v in bbox_vera]}


def _poligoni_da_geom(geom, transform):
    """Ritorna la geometria come lista di poligoni (ciascuno: lista di anelli, ciascuno: lista di
    [lon,lat]), qualunque sia il tipo originale (Polygon o MultiPolygon), cosi' i pezzi di piu' tile
    si possono accumulare tutti allo stesso modo prima di unirli."""
    try:
        if geom['type'] == 'Polygon':
            anelli = [[transform(x, y) for x, y in anello] for anello in geom['coordinates']]
            return [anelli]
        elif geom['type'] == 'MultiPolygon':
            return [[[transform(x, y) for x, y in anello] for anello in poligono]
                    for poligono in geom['coordinates']]
        return None
    except Exception:
        return None


def main():
    out = {'t': datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'), 'zone': [], 'regioni': {}, 'mappe': []}
    data, j = trova_bollettino()
    if not j:
        print('ATTENZIONE: nessun bollettino AINEVA trovato (oggi/ieri/altro ieri).')
        with open('valanghe.json', 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
        sys.exit(1)

    zone = estrai_zone(j)
    print('Bollettino AINEVA del %s: %d zone totali.' % (data, len(zone)))
    out['regioni']['AINEVA'] = {'ok': True, 'data': data, 'n': len(zone)}

    nomi_mappe = ['valanghe_alpi.png', 'valanghe_marche.png']
    for bbox, nomefile in zip(TILE_BBOX, nomi_mappe):
        m = mappa_raster(bbox, nomefile)
        if m:
            out['mappe'].append(m)
    if not out['mappe']:
        print('ATTENZIONE: nessuna immagine della cartina valanghe scaricata.')

    geometrie = raccogli_geometrie(zone.keys())
    senza_geom = []
    for rid, info in zone.items():
        geom = geometrie.get(rid)
        if geom is None:
            senza_geom.append(rid)
        out['zone'].append({
            'id': rid, 'nome': info['nome'], 'liv': info['liv'], 'liv_testo': LIVELLI_IT.get(info['liv'], ''),
            'problemi': info['problemi'], 'geom': geom,
        })
    print('Totale zone: %d, senza confine geografico: %d%s' % (
        len(zone), len(senza_geom),
        (' (' + ', '.join(sorted(senza_geom)) + ')') if senza_geom else ''))

    with open('valanghe.json', 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
    if len(zone) == 0:
        sys.exit(1)


if __name__ == '__main__':
    main()
