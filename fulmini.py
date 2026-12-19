#!/usr/bin/env python3
"""Prendi Quota - fulmini dal satellite Meteosat (MTG Lightning Imager, EUMETSAT) sul Nord Italia.

Scarica con eumdac i prodotti "LI Lightning Flashes" (uno ogni 10 minuti) delle ultime 3 ore e disegna, per il Nord Italia e per le regioni,
una mappa degli ultimi 60 minuti e una delle ultime 3 ore. I lampi sono colorati dall'eta'.
Servono i Secrets EUMETSAT_CONSUMER_KEY e EUMETSAT_CONSUMER_SECRET (mai scritti nel codice).
Uso: python fulmini.py CARTELLA_USCITA
Scrive CARTELLA_USCITA/fulmini/meta.json, fulmini.json e le immagini JPEG.
"""
import io, json, math, os, shutil, sys, tempfile, time, faulthandler
faulthandler.enable()
from datetime import datetime, timezone, timedelta

import numpy as np

import mappe_moloch as M   # riuso di confini, terreno, citta' e stile

COLLEZIONE = 'EO:EUM:DAT:0691'
EPOCA = datetime(2000, 1, 1, tzinfo=timezone.utc)
BBOX = (4.0, 17.0, 35.5, 48.8)          # lon0, lon1, lat0, lat1 dei lampi tenuti
ORE_MAX = 3.0
PERIODI = {60: [0, 10, 20, 30, 45, 60], 180: [0, 15, 30, 60, 120, 180]}
COL_ETA = ['#e60000', '#ff8a00', '#ffd800', '#47c04a', '#2f80ff']
FONTE = 'Dati: EUMETSAT, MTG Lightning Imager (© EUMETSAT)'


def leggi_prodotti(ds, adesso):
    """Scarica i prodotti degli ultimi ORE_MAX ore e restituisce (tempi datetime64[s] UTC, lat, lon, radianza, ultimo_fine)."""
    import netCDF4
    col = ds.get_collection(COLLEZIONE)
    prodotti = list(col.search(dtstart=adesso - timedelta(hours=ORE_MAX, minutes=15), dtend=adesso))
    print('prodotti trovati:', len(prodotti), flush=True)
    T, LA, LO, RA = [], [], [], []
    ultimo = None
    tmp = tempfile.mkdtemp()
    for p in sorted(prodotti, key=lambda x: str(x)):
        try:
            fine = getattr(p, 'sensing_end', None)
            ok = False
            for e in [x for x in p.entries if x.endswith('.nc') and 'BODY' in x]:
                dest = os.path.join(tmp, 'f.nc')
                with p.open(entry=e) as a, open(dest, 'wb') as b:
                    shutil.copyfileobj(a, b)
                d = netCDF4.Dataset(dest, 'r')
                if 'flash_time' not in d.variables:
                    d.close()
                    continue
                t = np.asarray(d.variables['flash_time'][:], dtype='float64')
                la = np.asarray(d.variables['latitude'][:], dtype='float64')
                lo = np.asarray(d.variables['longitude'][:], dtype='float64')
                ra = np.asarray(d.variables['radiance'][:], dtype='float64') if 'radiance' in d.variables else np.zeros_like(t)
                d.close()
                m = np.isfinite(t) & np.isfinite(la) & np.isfinite(lo) & (lo >= BBOX[0]) & (lo <= BBOX[1]) & (la >= BBOX[2]) & (la <= BBOX[3])
                T.append(t[m]); LA.append(la[m]); LO.append(lo[m]); RA.append(ra[m])
                ok = True
                print('  ok %s: %d lampi in zona su %d' % (str(p)[-45:], int(m.sum()), len(t)), flush=True)
            if ok and fine and (ultimo is None or fine > ultimo):
                ultimo = fine
        except Exception as ex:  # noqa
            print('  prodotto saltato:', str(p)[:60], repr(ex)[:150], flush=True)
    shutil.rmtree(tmp, ignore_errors=True)
    if not T:
        return np.array([]), np.array([]), np.array([]), np.array([]), ultimo
    t = np.concatenate(T)
    secondi = EPOCA.timestamp() + t
    return secondi, np.concatenate(LA), np.concatenate(LO), np.concatenate(RA), ultimo


def disegna(reg, minuti, ts, la, lo, ra, adesso, confini, terr, extra, uscita, ultimo):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import matplotlib.patheffects as pe
    from PIL import Image
    LON0, LON1, LAT0, LAT1 = M.REGIONI[reg][1]
    j0, j1 = np.searchsorted(terr['lat'], [LAT0, LAT1])
    i0, i1 = np.searchsorted(terr['lon'], LON0), np.searchsorted(terr['lon'], LON1) + 1
    sh = terr['shade'][j0:j1 + 1, i0:i1]
    dem = terr['dem'][j0:j1 + 1, i0:i1]
    W_PX = 1100
    k = math.cos(math.radians((LAT0 + LAT1) / 2))
    h_map = int(W_PX * (LAT1 - LAT0) / ((LON1 - LON0) * k))
    TOP, BOT = 108, 168
    H = h_map + TOP + BOT
    fig = plt.figure(figsize=(W_PX / 100, H / 100), dpi=100)
    fig.patch.set_facecolor('white')
    ax = fig.add_axes([0, BOT / H, 1, h_map / H])
    ax.set_xlim(LON0, LON1); ax.set_ylim(LAT0, LAT1); ax.set_aspect(1.0 / k, adjustable='box'); ax.axis('off')
    # fondo: terra grigio chiaro con rilievo, mare azzurro grigio
    lum = (150 + 95 * sh)
    terra = np.stack([lum, lum, lum + 4], axis=-1)
    mare = np.zeros_like(terra); mare[...] = (176, 196, 210)
    rgb = np.where((dem > 0)[..., None], terra, mare)
    ax.imshow(np.clip(rgb, 0, 255).astype(np.uint8), extent=[LON0, LON1, LAT0, LAT1], origin='lower', interpolation='bilinear', aspect=1.0 / k, zorder=1)
    zoom = reg != 'nord'
    for p in confini['prov']:
        ax.plot(p[:, 0], p[:, 1], color='#333333', lw=0.8 if zoom else 0.3, alpha=0.6, zorder=3, ls='--' if zoom else '-')
    for p in confini['reg']:
        ax.plot(p[:, 0], p[:, 1], color='#111111', lw=1.6 if zoom else 0.9, alpha=0.9, zorder=4)
    for p in extra['laghi']:
        ax.plot(p[:, 0], p[:, 1], color='#4a6a80', lw=0.8, zorder=3)
    for p in extra['stati']:
        ax.plot(p[:, 0], p[:, 1], color='#000000', lw=1.6, zorder=5)
    ax.set_xlim(LON0, LON1); ax.set_ylim(LAT0, LAT1)
    bianco = [pe.withStroke(linewidth=2.4, foreground='white')]
    for nome, la_, lo_ in (M.CAPOLUOGHI if zoom else M.CITTA):
        if LON0 + 0.1 < lo_ < LON1 - 0.1 and LAT0 + 0.1 < la_ < LAT1 - 0.1:
            ax.plot([lo_], [la_], 'o', ms=3.6, mfc='white', mec='black', mew=0.7, zorder=6)
            ax.text(lo_ + 0.05, la_ + 0.03, nome, fontsize=10.5, fontweight='bold', color='#222', zorder=7, path_effects=bianco)
    # lampi
    eta = (adesso.timestamp() - ts) / 60.0 if len(ts) else np.array([])
    sel = (eta >= 0) & (eta <= minuti) & (lo >= LON0) & (lo <= LON1) & (la >= LAT0) & (la <= LAT1) if len(ts) else np.array([], dtype=bool)
    n_tot = int(((eta >= 0) & (eta <= minuti) & (lo >= LON0) & (lo <= LON1) & (la >= LAT0) & (la <= LAT1)).sum()) if len(ts) else 0
    lim = PERIODI[minuti]
    if n_tot:
        e, x, y = eta[sel], lo[sel], la[sel]
        ordine = np.argsort(-e)          # prima i vecchi, sopra i nuovi
        e, x, y = e[ordine], x[ordine], y[ordine]
        cl = np.clip(np.digitize(e, lim[1:-1]), 0, len(COL_ETA) - 1)
        dim = 34 if zoom else 22
        ax.scatter(x, y, s=dim, c=[COL_ETA[i] for i in cl], edgecolors='black', linewidths=0.6, zorder=8)
    # titoli
    rv = M.ora_roma(adesso)
    riga1 = 'Fulmini · ultimi %s · %s' % ('60 minuti' if minuti == 60 else '3 ore', M.REGIONI[reg][0])
    fig.text(16 / W_PX, 1 - 32 / H, riga1, fontsize=19, fontweight='bold', color='#0E1C2B', va='center')
    fine_txt = ''
    if ultimo is not None:
        try:
            fu = M.ora_roma(ultimo.replace(tzinfo=timezone.utc) if ultimo.tzinfo is None else ultimo)
            fine_txt = ' · dati fino alle %s' % fu.strftime('%H:%M')
        except Exception:
            pass
    fig.text(16 / W_PX, 1 - 74 / H, '%d %s%s' % (n_tot, 'fulmine' if n_tot == 1 else 'fulmini', fine_txt), fontsize=17, color='#0E1C2B', va='center')
    fig.text(1 - 16 / W_PX, 1 - 32 / H, 'MTG-LI · %s' % rv.strftime('%d/%m %H:%M'), fontsize=13, color='white', ha='right', va='center', bbox=dict(boxstyle='square,pad=0.5', fc='#111111', ec='none'))
    fig.text(1 - 16 / W_PX, 1 - 74 / H, 'PRENDI QUOTA · prendiquota.com', fontsize=14, fontweight='bold', color='#0E1C2B', ha='right', va='center')
    # legenda eta'
    for i, c in enumerate(COL_ETA):
        xx = (60 + i * 195) / W_PX
        fig.patches.append(matplotlib.patches.Circle((xx, 112 / H), 0.0065, transform=fig.transFigure, fc=c, ec='black', lw=0.7))
        a, b = lim[i], lim[i + 1]
        t = ('%d–%d min fa' % (a, b)) if a else ('ultimi %d min' % b)
        fig.text(xx + 0.014, 112 / H, t, fontsize=12.5, fontweight='bold', color='#111', va='center')
    fig.text(16 / W_PX, 66 / H, 'Fulmini rilevati dall\'alto da un satellite (Meteosat MTG): i temporali veri si vedono bene, un fulmine isolato può sfuggire.', fontsize=10.5, color='#444', va='center')
    fig.text(16 / W_PX, 30 / H, FONTE + ' · elaborazione Prendi Quota · Confini: ISTAT/openpolis CC BY 4.0\nOrari italiani. I lampi vanno letti con il radar: segnalano dove ci sono temporali.', fontsize=10.5, color='#444', va='center', linespacing=1.6)
    nome = 'fulmini_%s_%d.jpg' % (reg, minuti)
    os.makedirs(uscita, exist_ok=True)
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=100, facecolor='white')
    Image.open(io.BytesIO(buf.getvalue())).convert('RGB').save(os.path.join(uscita, nome), 'JPEG', quality=88, optimize=True, progressive=True)
    plt.close(fig)
    return nome, n_tot


def principale(ts, la, lo, ra, adesso, ultimo, uscita):
    confini = M.carica_confini()
    terr = M.carica_terreno()
    extra = M.carica_extra()
    imm, conteggi = [], {}
    for reg in M.REGIONI:
        for minuti in PERIODI:
            nome, n = disegna(reg, minuti, ts, la, lo, ra, adesso, confini, terr, extra, uscita, ultimo)
            imm.append({'reg': reg, 'minuti': minuti, 'file': nome, 'n': n})
            conteggi.setdefault(reg, {})[str(minuti)] = n
    # elenco compatto dei lampi (per usi futuri nel sito): minuti fa, lat, lon
    if len(ts):
        eta = (adesso.timestamp() - ts) / 60.0
        m = (eta >= 0) & (eta <= 180) & (lo >= 3.5) & (lo <= 16.5) & (la >= 42.0) & (la <= 48.8)
        lista = [[round(float(a), 1), round(float(b), 3), round(float(c), 3)] for a, b, c in zip(eta[m], la[m], lo[m])]
    else:
        lista = []
    json.dump({'t': adesso.strftime('%Y-%m-%dT%H:%M:%SZ'), 'ultimo': ultimo.strftime('%Y-%m-%dT%H:%M:%SZ') if ultimo else None, 'lampi': lista}, open(os.path.join(uscita, 'fulmini.json'), 'w'))
    meta = {'aggiornato': adesso.strftime('%Y-%m-%dT%H:%M:%SZ'), 'aggiornatoMs': int(adesso.timestamp() * 1000),
            'ultimoDato': ultimo.strftime('%Y-%m-%dT%H:%M:%SZ') if ultimo else None,
            'regioni': [{'k': k, 'nome': v[0]} for k, v in M.REGIONI.items()], 'periodi': list(PERIODI), 'conteggi': conteggi, 'immagini': imm}
    json.dump(meta, open(os.path.join(uscita, 'meta.json'), 'w'), ensure_ascii=False)
    print('fatto: %d immagini; fulmini nel Nord (3 h): %d' % (len(imm), conteggi.get('nord', {}).get('180', 0)), flush=True)


def main():
    uscita = os.path.join(sys.argv[1] if len(sys.argv) > 1 else 'uscita-fulmini', 'fulmini')
    import eumdac
    key, sec = os.environ.get('EUMETSAT_CONSUMER_KEY', ''), os.environ.get('EUMETSAT_CONSUMER_SECRET', '')
    if not key or not sec:
        print('Mancano i Secrets EUMETSAT'); sys.exit(1)
    token = eumdac.AccessToken((key, sec))
    ds = eumdac.DataStore(token)
    adesso = datetime.now(timezone.utc)
    ts, la, lo, ra, ultimo = leggi_prodotti(ds, adesso.replace(tzinfo=None))
    print('lampi letti nella zona:', len(ts), '· ultimo prodotto:', ultimo, flush=True)
    principale(ts, la, lo, ra, adesso, ultimo, uscita)


if __name__ == '__main__':
    main()
