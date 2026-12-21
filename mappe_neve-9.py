#!/usr/bin/env python3
"""Prendi Quota - cartine della neve al suolo (nivometri) nello stesso stile delle cartine dei modelli.

Legge CARTELLA/neve/neve.json (scritto da raccogli_neve.py) e disegna, per il Nord Italia e per ogni regione,
la neve misurata: colori a classi sul rilievo (stima tra stazioni vicine), cerchi con i centimetri sulle stazioni.
Riusa confini, laghi, rilievo, citta' e impaginazione di mappe_icond2.py (deve stare nella stessa cartella).

Scrive in CARTELLA/neve/:  neve_<regione>.jpg (con i numeri), neve_<regione>_s.jpg (solo colori), mappe.json
Uso: python mappe_neve.py CARTELLA_USCITA
"""
import io, json, math, os, sys, time
from datetime import datetime, timezone

import numpy as np

import mappe_icond2 as M

LIV = [0, 1, 2, 5, 10, 20, 30, 40, 50, 75, 100, 150, 200, 300]
COL = ['#ffffff', '#c6dcff', '#8ebcff', '#4f8fff', '#2c5ee8', '#4a35d0', '#7a2cc8', '#a824b4', '#d02a98', '#ec5a80',
       '#f98e6a', '#ffc070', '#ffe8a0', '#fff8d8']
TILE = 256             # lato dei riquadri della mappa interattiva (stile Google Maps/Leaflet)
TILE_MAX_PX = 4096     # risoluzione del livello di zoom piu' alto (lato lungo), come le cartine _x2 di prima
QUOTA_MIN = 450.0     # sotto questa quota non si stima (fondovalle e pianura)
RAGGIO_KM = 12.0       # stima piu' localizzata (prima 32 km, poi 18): ancora meno sfumata, piu' aderente ai dati veri
QUOTA_TOLL = 350.0     # quanto penalizzare una stazione a quota molto diversa dal punto stimato (prima 700 m)
W_PX, TOP, BOT = 1100, 108, 168
DPI_FIG = 380          # risoluzione di disegno (prima 200, poi 300): cartine piu' nitide, file piu' pesanti
SEA = (205, 213, 222)
NODATA = (228, 228, 228)

Z_DEM_NEVE = 10        # un livello di zoom in piu' delle cartine dei modelli: rilievo di base piu' definito
RES_F_NEVE = 0.0025    # passo della griglia fine (prima 0.005, circa 500 m): circa 250 m, il doppio di dettaglio


def carica_terreno_fine():
    """Quote del terreno (AWS Terrain Tiles) su una griglia piu' fine di quella delle cartine dei modelli,
    solo per la mappa della neve: stessa zona (M.LON0..M.LAT1), ma piu' dettagliata."""
    import io as _io
    from PIL import Image
    from concurrent.futures import ThreadPoolExecutor
    from scipy.ndimage import map_coordinates
    LON0, LON1, LAT0, LAT1 = M.LON0, M.LON1, M.LAT0, M.LAT1
    z = Z_DEM_NEVE
    x0, y1 = M.px(LON0, LAT0, z)
    x1, y0 = M.px(LON1, LAT1, z)
    tx0, tx1, ty0, ty1 = int(x0 // 256), int(x1 // 256), int(y0 // 256), int(y1 // 256)
    mos = np.zeros(((ty1 - ty0 + 1) * 256, (tx1 - tx0 + 1) * 256), dtype=np.float32)

    def uno(t):
        tx, ty = t
        d = M.http(M.URL_DEM.format(z=z, x=tx, y=ty))
        a = np.asarray(Image.open(_io.BytesIO(d)).convert('RGB')).astype(np.float32)
        return tx, ty, a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256.0 - 32768.0
    lav = [(x, y) for y in range(ty0, ty1 + 1) for x in range(tx0, tx1 + 1)]
    with ThreadPoolExecutor(8) as ex:
        for tx, ty, e in ex.map(uno, lav):
            mos[(ty - ty0) * 256:(ty - ty0 + 1) * 256, (tx - tx0) * 256:(tx - tx0 + 1) * 256] = e
    lonF = np.arange(LON0, LON1 + 1e-9, RES_F_NEVE)
    latF = np.arange(LAT0, LAT1 + 1e-9, RES_F_NEVE)
    LO, LA = np.meshgrid(lonF, latF)
    X, Y = M.px(LO, LA, z)
    dem = map_coordinates(mos, [Y - ty0 * 256, X - tx0 * 256], order=1, mode='nearest')
    dx = RES_F_NEVE * 111320.0 * np.cos(np.radians(LA))
    dy = RES_F_NEVE * 110540.0
    gx = np.gradient(dem, axis=1) / dx
    gy = np.gradient(dem, axis=0) / dy
    esager = 2.0
    pend = np.arctan(np.hypot(gx * esager, gy * esager))
    asp = np.arctan2(gy, -gx)
    az, alt = np.radians(315), np.radians(40)
    sh = np.sin(alt) * np.cos(pend) + np.cos(alt) * np.sin(pend) * np.cos(az - asp)
    return {'lon': lonF, 'lat': latF, 'dem': dem, 'shade': np.clip(sh, 0, 1)}


def classe(v):
    return int(np.clip(np.digitize(v, LIV) - 1, 0, len(COL) - 1))


def rgb_hex(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def chiaro(h):
    r, g, b = rgb_hex(h)
    return 0.299 * r + 0.587 * g + 0.114 * b > 150


def leggi_stazioni(cartella):
    j = json.load(open(os.path.join(cartella, 'neve', 'neve.json'), encoding='utf-8'))
    viste, out = set(), []
    for s in j['stazioni']:
        try:
            k = (s.get('n'), round(float(s['la']), 3), round(float(s['lo']), 3))
            if k in viste:
                continue
            viste.add(k)
            out.append({'n': s.get('n', ''), 'la': float(s['la']), 'lo': float(s['lo']), 'q': float(s.get('q') or 0), 'hs': float(s['hs'])})
        except Exception:
            continue
    return j, out


def campo_neve(terr, st):
    """Stima della neve (cm) sulla griglia fine: media pesata delle stazioni vicine, con peso che cala
    morbidamente (non a scatto) con la distanza e con la differenza di quota, poi sfumata ulteriormente
    cosi' non si vedono i "cerchi" attorno a ogni stazione ma una transizione naturale. Restituisce
    (valore, distanza dalla stazione piu' vicina)."""
    lon, lat, dem = terr['lon'], terr['lat'], terr['dem']
    ny, nx = dem.shape
    num = np.zeros((ny, nx)); den = np.zeros((ny, nx)); dmin = np.full((ny, nx), 1e9)
    lat0 = float(np.mean(lat))
    kx = 111.32 * math.cos(math.radians(lat0)); ky = 110.54
    dlon = lon[1] - lon[0]; dlat = lat[1] - lat[0]
    raggio_calc = RAGGIO_KM * 2.0   # finestra di calcolo piu' ampia del raggio "ufficiale": serve per sfumare morbidamente il bordo
    for s in st:
        i = (s['lo'] - lon[0]) / dlon; j = (s['la'] - lat[0]) / dlat
        rx = int(raggio_calc / (kx * dlon)) + 2; ry = int(raggio_calc / (ky * dlat)) + 2
        i0, i1 = max(0, int(i) - rx), min(nx, int(i) + rx + 1)
        j0, j1 = max(0, int(j) - ry), min(ny, int(j) + ry + 1)
        if i0 >= i1 or j0 >= j1:
            continue
        LO, LA = np.meshgrid(lon[i0:i1], lat[j0:j1])
        d = np.hypot((LO - s['lo']) * kx, (LA - s['la']) * ky)
        w = 1.0 / (d + 1.0) ** 2.6
        if s['q'] > 0:
            w = w * np.exp(-(((dem[j0:j1, i0:i1] - s['q']) / QUOTA_TOLL) ** 2))
        w = w * np.exp(-((d / RAGGIO_KM) ** 2))   # sfumatura morbida al posto del taglio netto a RAGGIO_KM
        num[j0:j1, i0:i1] += w * s['hs']; den[j0:j1, i0:i1] += w
        dmin[j0:j1, i0:i1] = np.minimum(dmin[j0:j1, i0:i1], d)
    # sfuma il campo cosi' due stazioni vicine si fondono invece di restare due cerchi separati
    from scipy.ndimage import gaussian_filter
    sigma_px = max(1.2, (RAGGIO_KM * 0.4) / (kx * dlon))
    num_s = gaussian_filter(num, sigma_px); den_s = gaussian_filter(den, sigma_px)
    with np.errstate(invalid='ignore', divide='ignore'):
        v = np.where(den_s > 1e-6, num_s / den_s, np.nan)
    v = np.where(dem >= QUOTA_MIN, v, np.nan)
    v = np.where(dmin <= RAGGIO_KM * 1.6, v, np.nan)   # oltre questa distanza nessuna stazione e' abbastanza vicina: resta grigio
    return v, dmin


def genera_tile(img, cartella_tile, tile=TILE, max_dim=TILE_MAX_PX):
    """Taglia 'img' (PIL RGB, solo rilievo+neve, senza cornice) in una piramide di riquadri quadrati
    stile Google Maps/Leaflet: zoom 0 = un solo riquadro, ogni zoom successivo raddoppia la risoluzione,
    fino a che il lato lungo arriva a 'max_dim'. Scrive cartella_tile/<z>/<x>/<y>.jpg.
    Restituisce i metadati (zoom massimo, lato del riquadro, dimensioni in pixel al livello massimo)."""
    from PIL import Image
    w0, h0 = img.size
    scala = max_dim / max(w0, h0)
    lw, lh = int(round(w0 * scala)), int(round(h0 * scala))
    livelli = [(lw, lh)]
    while lw > tile or lh > tile:
        lw, lh = max(tile, (lw + 1) // 2), max(tile, (lh + 1) // 2)
        livelli.append((lw, lh))
    livelli.reverse()   # dal piu' piccolo (zoom 0) al piu' grande (zoom massimo)
    for z, (lw, lh) in enumerate(livelli):
        im = img.resize((lw, lh), Image.LANCZOS)
        pw, ph = -(-lw // tile) * tile, -(-lh // tile) * tile   # arrotonda ai multipli del riquadro
        tela = Image.new('RGB', (pw, ph), SEA)
        tela.paste(im, (0, 0))
        for ty in range(ph // tile):
            for tx in range(pw // tile):
                if tx * tile >= lw or ty * tile >= lh:
                    continue   # riquadro del tutto fuori dall'immagine vera: non serve
                t = tela.crop((tx * tile, ty * tile, (tx + 1) * tile, (ty + 1) * tile))
                d = os.path.join(cartella_tile, str(z), str(tx))
                os.makedirs(d, exist_ok=True)
                t.save(os.path.join(d, '%d.jpg' % ty), 'JPEG', quality=84)
    lwMax, lhMax = livelli[-1]
    return {'tileSize': tile, 'maxZoom': len(livelli) - 1, 'tileW': lwMax, 'tileH': lhMax}


def disegna(reg, st, meta, confini, terr, extra, campo, distmin, uscita, stat):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import matplotlib.patheffects as pe
    from matplotlib.colors import ListedColormap
    from PIL import Image

    LON0, LON1, LAT0, LAT1 = M.REGIONI[reg][1]
    j0, j1 = np.searchsorted(terr['lat'], [LAT0, LAT1])
    i0, i1 = np.searchsorted(terr['lon'], LON0), np.searchsorted(terr['lon'], LON1) + 1
    sl = (slice(j0, j1 + 1), slice(i0, i1))
    dem, shade, zf, dmn = terr['dem'][sl], terr['shade'][sl], campo[sl], distmin[sl]
    TLO, TLA = np.meshgrid(terr['lon'][i0:i1], terr['lat'][j0:j1 + 1])
    k = math.cos(math.radians((LAT0 + LAT1) / 2))
    h_map = int(W_PX * (LAT1 - LAT0) / ((LON1 - LON0) * k))
    H = h_map + TOP + BOT
    zoom = reg != 'nord'

    # colori: sfumatura continua tra i colori della scala (non a fasce nette) sul rilievo; grigio dove non c'e' stima; mare piatto
    tab = np.array([rgb_hex(c) for c in COL], dtype=float)
    livelli = np.array(LIV, dtype=float)
    zf_c = np.clip(np.nan_to_num(zf, nan=0.0), livelli[0], livelli[-1])
    rgb = np.stack([np.interp(zf_c, livelli, tab[:, k]) for k in range(3)], axis=-1)
    rgb = rgb * np.clip(1.0 + 0.55 * (shade - 0.5), 0.7, 1.2)[..., None]
    grigio = np.array(NODATA, dtype=float) * np.clip(1.0 + 0.7 * (shade - 0.5), 0.6, 1.15)[..., None]
    # passaggio morbido al grigio (niente bordo netto): piena stima entro RAGGIO_KM, sfuma fino a 1.6x RAGGIO_KM
    alpha = np.clip(1.0 - (dmn - RAGGIO_KM) / (0.6 * RAGGIO_KM), 0.0, 1.0)
    alpha = np.where(np.isnan(zf), 0.0, alpha)[..., None]
    rgb = alpha * rgb + (1.0 - alpha) * grigio
    rgb = np.where((dem <= 0)[..., None], np.array(SEA, dtype=float), rgb)
    rgb = np.clip(rgb, 0, 255).astype(np.uint8)

    def figura(con_numeri):
        fig = plt.figure(figsize=(W_PX / 100, H / 100), dpi=100)
        fig.patch.set_facecolor('white')
        ax = fig.add_axes([0, BOT / H, 1, h_map / H])
        ax.set_facecolor('#9f9f9f')
        ax.set_xlim(LON0, LON1); ax.set_ylim(LAT0, LAT1); ax.set_aspect(1.0 / k, adjustable='box'); ax.axis('off')
        ax.imshow(rgb, extent=[LON0, LON1, LAT0, LAT1], origin='lower', interpolation='bilinear', aspect=1.0 / k, zorder=1)
        ax.contour(TLO, TLA, dem, levels=[0.0], colors='#1b2733', linewidths=1.0, zorder=4)
        for p in confini['prov']:
            ax.plot(p[:, 0], p[:, 1], color='#222222', lw=0.9 if zoom else 0.35, alpha=0.75 if zoom else 0.5, zorder=5, ls='--' if zoom else '-')
        for p in confini['reg']:
            ax.plot(p[:, 0], p[:, 1], color='#111111', lw=1.8 if zoom else 1.0, alpha=0.9, zorder=6)
        for p in extra['laghi']:
            ax.plot(p[:, 0], p[:, 1], color='#1b2733', lw=0.9, zorder=5)
        for p in extra['stati']:
            ax.plot(p[:, 0], p[:, 1], color='#000000', lw=1.8, zorder=7, solid_joinstyle='round')
        ax.set_xlim(LON0, LON1); ax.set_ylim(LAT0, LAT1)
        bianco = [pe.withStroke(linewidth=2.4, foreground='white')]
        for nome, la, lo in M.NOMI:
            if LON0 + 0.1 < lo < LON1 - 0.3 and LAT0 + 0.1 < la < LAT1 - 0.1:
                ax.text(lo, la, nome, fontsize=11, fontstyle='italic', color='#26323f', ha='center', va='center', zorder=9, path_effects=bianco)
        for nome, la, lo in (M.CAPOLUOGHI if zoom else M.CITTA):
            if LON0 + 0.1 < lo < LON1 - 0.1 and LAT0 + 0.1 < la < LAT1 - 0.1:
                ax.plot([lo], [la], 'o', ms=4.5, mfc='white', mec='black', mew=0.8, zorder=8)
                ax.text(lo + 0.05, la + 0.03, nome, fontsize=11.5, fontweight='bold', color='#111', zorder=9, path_effects=bianco)
        n_vis = 0
        if con_numeri:
            ppx = W_PX / (LON1 - LON0)
            r = 15 if zoom else 11.5
            fs = 10.5 if zoom else 8.2
            occ = []
            for s in sorted(st, key=lambda s: -s['hs']):
                if not (LON0 + 0.02 < s['lo'] < LON1 - 0.02 and LAT0 + 0.02 < s['la'] < LAT1 - 0.02):
                    continue
                x, y = (s['lo'] - LON0) * ppx, (s['la'] - LAT0) * ppx / k
                if any((x - a) ** 2 + (y - b) ** 2 < (2 * r + 1) ** 2 for a, b in occ):
                    continue
                occ.append((x, y)); n_vis += 1
                c = COL[classe(s['hs'])]
                if s['hs'] < 1:
                    c = '#e9e9e9'
                ax.scatter([s['lo']], [s['la']], s=(2 * r * 0.72) ** 2, c=c, edgecolors='white', linewidths=1.6, zorder=10)
                ax.text(s['lo'], s['la'], '%d' % int(round(s['hs'])), fontsize=fs, fontweight='bold', ha='center', va='center',
                        color='#10233a' if (chiaro(c) or s['hs'] < 1) else 'white', zorder=11)
        # titolo
        rd = M.ora_roma(stat['t'])
        gd = '%s %d %s %d' % (M.GG[rd.weekday()], rd.day, M.MESI[rd.month - 1], rd.year)
        riga1 = ('%s · %s' % (gd[0].upper() + gd[1:], rd.strftime('%H:%M'))) if not zoom else \
            '%s %d %s · %s · %s' % (M.GG[rd.weekday()][:3].capitalize(), rd.day, M.MESI_B[rd.month - 1], rd.strftime('%H:%M'), M.REGIONI[reg][0])
        t1 = fig.text(16 / W_PX, 1 - 32 / H, riga1, fontsize=19, fontweight='bold', color='#0E1C2B', va='center')
        fig.text(16 / W_PX, 1 - 74 / H, 'Neve al suolo misurata dai nivometri [cm]', fontsize=19, color='#0E1C2B', va='center')
        t2 = fig.text(1 - 16 / W_PX, 1 - 32 / H, 'NIVOMETRI · %d stazioni' % stat['n'], fontsize=14, color='white', ha='right', va='center',
                      bbox=dict(boxstyle='square,pad=0.5', fc='#111111', ec='none'))
        try:
            rend = fig.canvas.get_renderer()
            while t1.get_window_extent(rend).x1 + 18 > t2.get_window_extent(rend).x0 - 12 and t1.get_fontsize() > 14:
                t1.set_fontsize(t1.get_fontsize() - 0.5)
        except Exception:
            pass
        fig.text(1 - 16 / W_PX, 1 - 74 / H, 'PRENDI QUOTA · prendiquota.com', fontsize=14, fontweight='bold', color='#0E1C2B', ha='right', va='center')
        # scala
        cax = fig.add_axes([36 / W_PX, 92 / H, 1 - 72 / W_PX, 40 / H])
        n = len(COL)
        cax.imshow(np.arange(n)[None, :], aspect='auto', cmap=ListedColormap(COL), extent=[0, n, 0, 1], interpolation='nearest')
        cax.set_yticks([])
        cax.set_xticks(list(range(1, n)))
        cax.set_xticklabels(['%g' % LIV[i] for i in range(1, n)], fontsize=14, fontweight='bold')
        cax.tick_params(length=5, pad=3)
        for sp in cax.spines.values():
            sp.set_linewidth(0.6)
        fig.text(16 / W_PX, 30 / H,
                 'Dati: ' + stat['fonti'] + ' (dati aperti) · elaborazione Prendi Quota · Confini: ISTAT/openpolis CC BY 4.0\n'
                 'Colori: stima tra nivometri vicini (sopra 450 m, entro circa 12 km); grigio = nessuna misura vicina. Misure automatiche non verificate.',
                 fontsize=10.5, color='#444', va='center', linespacing=1.6)
        return fig, n_vis

    def figura_pulita():
        """Solo il rilievo/neve/confini/citta' (niente cornice, titolo, legenda o numeri): e' la base
        della mappa interattiva (Leaflet), tagliata poi in riquadri. A tutta pagina, senza margini."""
        fw, fh = W_PX / 100.0, h_map / 100.0
        fig = plt.figure(figsize=(fw, fh), dpi=100)
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_facecolor('#9f9f9f')
        ax.set_xlim(LON0, LON1); ax.set_ylim(LAT0, LAT1); ax.set_aspect(1.0 / k, adjustable='box'); ax.axis('off')
        ax.imshow(rgb, extent=[LON0, LON1, LAT0, LAT1], origin='lower', interpolation='bilinear', aspect=1.0 / k, zorder=1)
        ax.contour(TLO, TLA, dem, levels=[0.0], colors='#1b2733', linewidths=1.0, zorder=4)
        for p in confini['prov']:
            ax.plot(p[:, 0], p[:, 1], color='#222222', lw=0.9 if zoom else 0.35, alpha=0.75 if zoom else 0.5, zorder=5, ls='--' if zoom else '-')
        for p in confini['reg']:
            ax.plot(p[:, 0], p[:, 1], color='#111111', lw=1.8 if zoom else 1.0, alpha=0.9, zorder=6)
        for p in extra['laghi']:
            ax.plot(p[:, 0], p[:, 1], color='#1b2733', lw=0.9, zorder=5)
        for p in extra['stati']:
            ax.plot(p[:, 0], p[:, 1], color='#000000', lw=1.8, zorder=7, solid_joinstyle='round')
        ax.set_xlim(LON0, LON1); ax.set_ylim(LAT0, LAT1)
        bianco = [pe.withStroke(linewidth=2.4, foreground='white')]
        for nome, la, lo in M.NOMI:
            if LON0 + 0.1 < lo < LON1 - 0.3 and LAT0 + 0.1 < la < LAT1 - 0.1:
                ax.text(lo, la, nome, fontsize=11, fontstyle='italic', color='#26323f', ha='center', va='center', zorder=9, path_effects=bianco)
        for nome, la, lo in (M.CAPOLUOGHI if zoom else M.CITTA):
            if LON0 + 0.1 < lo < LON1 - 0.1 and LAT0 + 0.1 < la < LAT1 - 0.1:
                ax.plot([lo], [la], 'o', ms=4.5, mfc='white', mec='black', mew=0.8, zorder=8)
                ax.text(lo + 0.05, la + 0.03, nome, fontsize=11.5, fontweight='bold', color='#111', zorder=9, path_effects=bianco)
        dpi_tile = TILE_MAX_PX / fw if fw >= fh else TILE_MAX_PX / fh
        return fig, dpi_tile

    def figura_terreno():
        """Come figura(con_numeri=False), ma senza i colori della neve: solo rilievo/ombreggiatura, confini,
        citta' e mare (stessa impaginazione - W_PX/H/TOP/BOT - cosi' le zone valanghe, che si posizionano
        con questi stessi riferimenti, cadono nel punto giusto). Serve da sfondo quando si esporta/copia la
        cartina con solo l'allerta valanghe attiva, senza i dati dei nivometri sotto.
        """
        rgb_t = np.where((dem <= 0)[..., None], np.array(SEA, dtype=float), grigio)
        rgb_t = np.clip(rgb_t, 0, 255).astype(np.uint8)
        fig = plt.figure(figsize=(W_PX / 100, H / 100), dpi=100)
        fig.patch.set_facecolor('white')
        ax = fig.add_axes([0, BOT / H, 1, h_map / H])
        ax.set_facecolor('#9f9f9f')
        ax.set_xlim(LON0, LON1); ax.set_ylim(LAT0, LAT1); ax.set_aspect(1.0 / k, adjustable='box'); ax.axis('off')
        ax.imshow(rgb_t, extent=[LON0, LON1, LAT0, LAT1], origin='lower', interpolation='bilinear', aspect=1.0 / k, zorder=1)
        ax.contour(TLO, TLA, dem, levels=[0.0], colors='#1b2733', linewidths=1.0, zorder=4)
        for p in confini['prov']:
            ax.plot(p[:, 0], p[:, 1], color='#222222', lw=0.9 if zoom else 0.35, alpha=0.75 if zoom else 0.5, zorder=5, ls='--' if zoom else '-')
        for p in confini['reg']:
            ax.plot(p[:, 0], p[:, 1], color='#111111', lw=1.8 if zoom else 1.0, alpha=0.9, zorder=6)
        for p in extra['laghi']:
            ax.plot(p[:, 0], p[:, 1], color='#1b2733', lw=0.9, zorder=5)
        for p in extra['stati']:
            ax.plot(p[:, 0], p[:, 1], color='#000000', lw=1.8, zorder=7, solid_joinstyle='round')
        ax.set_xlim(LON0, LON1); ax.set_ylim(LAT0, LAT1)
        # NOTA: qui NON disegniamo i nomi di citta'/monti ne' i pallini delle citta' (a differenza di
        # figura()/figura_pulita()): su questa cartina ci vanno sopra, in trasparenza, le zone colorate
        # delle valanghe, e un testo scuro gia' "cotto" nell'immagine ci si sporcherebbe sotto in modo
        # illeggibile. Le etichette sono disegnate a parte da figura_etichette() e incollate DOPO le zone.
        rd = M.ora_roma(stat['t'])
        gd = '%s %d %s %d' % (M.GG[rd.weekday()], rd.day, M.MESI[rd.month - 1], rd.year)
        riga1 = ('%s · %s' % (gd[0].upper() + gd[1:], rd.strftime('%H:%M'))) if not zoom else \
            '%s %d %s · %s · %s' % (M.GG[rd.weekday()][:3].capitalize(), rd.day, M.MESI_B[rd.month - 1], rd.strftime('%H:%M'), M.REGIONI[reg][0])
        t1 = fig.text(16 / W_PX, 1 - 32 / H, riga1, fontsize=19, fontweight='bold', color='#0E1C2B', va='center')
        fig.text(16 / W_PX, 1 - 74 / H, 'Allerta valanghe', fontsize=19, color='#0E1C2B', va='center')
        t2 = fig.text(1 - 16 / W_PX, 1 - 32 / H, 'ALLERTA VALANGHE', fontsize=14, color='white', ha='right', va='center',
                      bbox=dict(boxstyle='square,pad=0.5', fc='#111111', ec='none'))
        try:
            rend = fig.canvas.get_renderer()
            while t1.get_window_extent(rend).x1 + 18 > t2.get_window_extent(rend).x0 - 12 and t1.get_fontsize() > 14:
                t1.set_fontsize(t1.get_fontsize() - 0.5)
        except Exception:
            pass
        fig.text(1 - 16 / W_PX, 1 - 74 / H, 'PRENDI QUOTA · prendiquota.com', fontsize=14, fontweight='bold', color='#0E1C2B', ha='right', va='center')
        fig.text(16 / W_PX, 30 / H,
                 'Dati: AINEVA · elaborazione Prendi Quota · Confini: ISTAT/openpolis CC BY 4.0',
                 fontsize=10.5, color='#444', va='center', linespacing=1.6)
        return fig

    def figura_etichette():
        """Solo i nomi di citta'/monti e i pallini delle citta' (niente rilievo, confini o mare), su sfondo
        trasparente: stessa impaginazione di figura_terreno(), cosi' si sovrappone esattamente. Va incollata
        SOPRA le zone colorate delle valanghe nell'immagine esportata, cosi' le scritte restano leggibili
        invece di restare "sotto" la tinta della zona."""
        fig = plt.figure(figsize=(W_PX / 100, H / 100), dpi=100)
        fig.patch.set_alpha(0)
        ax = fig.add_axes([0, BOT / H, 1, h_map / H])
        ax.patch.set_alpha(0)
        ax.set_xlim(LON0, LON1); ax.set_ylim(LAT0, LAT1); ax.set_aspect(1.0 / k, adjustable='box'); ax.axis('off')
        bianco = [pe.withStroke(linewidth=2.4, foreground='white')]
        for nome, la, lo in M.NOMI:
            if LON0 + 0.1 < lo < LON1 - 0.3 and LAT0 + 0.1 < la < LAT1 - 0.1:
                ax.text(lo, la, nome, fontsize=11, fontstyle='italic', color='#26323f', ha='center', va='center', zorder=9, path_effects=bianco)
        for nome, la, lo in (M.CAPOLUOGHI if zoom else M.CITTA):
            if LON0 + 0.1 < lo < LON1 - 0.1 and LAT0 + 0.1 < la < LAT1 - 0.1:
                ax.plot([lo], [la], 'o', ms=4.5, mfc='white', mec='black', mew=0.8, zorder=8)
                ax.text(lo + 0.05, la + 0.03, nome, fontsize=11.5, fontweight='bold', color='#111', zorder=9, path_effects=bianco)
        return fig

    out = []
    for suff, con in (('', True), ('_s', False)):
        fig, nv = figura(con)
        buf = io.BytesIO()
        fig.savefig(buf, format='png', dpi=DPI_FIG, facecolor='white')  # disegnata a risoluzione piu' alta: resta nitida zoomando
        plt.close(fig)
        im = Image.open(io.BytesIO(buf.getvalue())).convert('RGB')
        nome = 'neve_%s%s.jpg' % (reg, suff)
        im.resize((W_PX, int(round(im.height * W_PX / im.width))), Image.LANCZOS).save(os.path.join(uscita, nome), 'JPEG', quality=88, optimize=True, progressive=True)
        im.save(os.path.join(uscita, nome[:-4] + '_x2.jpg'), 'JPEG', quality=95, optimize=True, progressive=True)
        out.append(nome)

    # cartina solo-rilievo (niente colori neve): usata come sfondo quando si esporta/copia l'immagine con
    # solo l'allerta valanghe attiva, cosi' chi la riceve non vede sotto i dati dei nivometri.
    figt = figura_terreno()
    buft = io.BytesIO()
    figt.savefig(buft, format='png', dpi=DPI_FIG, facecolor='white')
    plt.close(figt)
    imt = Image.open(io.BytesIO(buft.getvalue())).convert('RGB')
    nomeT = 'neve_%s_terreno.jpg' % reg
    imt.resize((W_PX, int(round(imt.height * W_PX / imt.width))), Image.LANCZOS).save(os.path.join(uscita, nomeT), 'JPEG', quality=88, optimize=True, progressive=True)
    imt.save(os.path.join(uscita, nomeT[:-4] + '_x2.jpg'), 'JPEG', quality=95, optimize=True, progressive=True)

    # etichette (nomi citta'/monti) su sfondo trasparente, da incollare SOPRA le zone valanghe: stessa
    # risoluzione della cartina solo-rilievo '_x2' qui sopra, cosi' coincidono esattamente pixel per pixel.
    fige = figura_etichette()
    bufe = io.BytesIO()
    fige.savefig(bufe, format='png', dpi=DPI_FIG, transparent=True)
    plt.close(fige)
    nomeTL = 'neve_%s_terreno_etichette.png' % reg
    with open(os.path.join(uscita, nomeTL), 'wb') as f:
        f.write(bufe.getvalue())

    # mappa interattiva (Leaflet): base pulita ad alta risoluzione, tagliata in riquadri 256x256
    figp, dpi_tile = figura_pulita()
    bufp = io.BytesIO()
    figp.savefig(bufp, format='png', dpi=dpi_tile, facecolor=[c / 255 for c in SEA])
    plt.close(figp)
    imp = Image.open(io.BytesIO(bufp.getvalue())).convert('RGB')
    tiledir = os.path.join(uscita, 'tiles', reg)
    tilemeta = genera_tile(imp, tiledir)

    return {'k': reg, 'nome': M.REGIONI[reg][0], 'bbox': [LON0, LON1, LAT0, LAT1], 'w': W_PX, 'h': H, 'top': TOP, 'mapH': h_map,
            'img': out[0], 'imgS': out[1], 'imgT': nomeT, 'imgTL': nomeTL, 'tile': tilemeta}


def main():
    cartella = sys.argv[1] if len(sys.argv) > 1 else 'uscita-neve'
    t0 = time.time()
    j, st = leggi_stazioni(cartella)
    if not st:
        print('nessuna stazione: niente cartine'); sys.exit(1)
    uscita = os.path.join(cartella, 'neve')
    fonti = ', '.join(sorted(k for k, v in j.get('regioni', {}).items() if v.get('ok')))
    stat = {'t': datetime.strptime(j['t'], '%Y-%m-%dT%H:%MZ').replace(tzinfo=timezone.utc), 'n': len(st), 'fonti': fonti or 'reti regionali'}
    confini = M.carica_confini(); extra = M.carica_extra(); terr = carica_terreno_fine()
    print('terreno e confini caricati in %.0f s' % (time.time() - t0), flush=True)
    v, dmin = campo_neve(terr, st)
    elenco = []
    for reg in M.REGIONI:
        try:
            elenco.append(disegna(reg, st, j, confini, terr, extra, v, dmin, uscita, stat))
            print('  ok', reg, flush=True)
        except Exception as e:      # noqa
            import traceback
            print('  ERRORE', reg, e, traceback.format_exc()[-500:], flush=True)
    if not elenco:
        sys.exit(1)
    json.dump({'t': j['t'], 'n': len(st), 'regioni': elenco}, open(os.path.join(uscita, 'mappe.json'), 'w'), ensure_ascii=False)
    print('fatto: %d cartine in %.0f s' % (len(elenco) * 2, time.time() - t0))


if __name__ == '__main__':
    main()
