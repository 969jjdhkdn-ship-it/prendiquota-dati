#!/usr/bin/env python3
"""Prendi Quota - riepilogo giornaliero: pioggia accumulata su un periodo scelto (dal giorno A al giorno B).

Per ogni giorno completo (da mezzanotte a mezzanotte, ora italiana) scarica dal radar nazionale (Radar-DPC) la pioggia delle 24 ore
e le somma. Disegna le cartine di tutti i periodi di al massimo MAX_GIORNI giorni consecutivi negli ultimi FINESTRA giorni, per
Lombardia, Nord Italia e Italia. Le cartine gia' fatte non si rifanno (il passato non cambia).
Uso:  python mappe_periodo.py CARTELLA_USCITA   (la cartella puo' contenere le cartine dei giorni scorsi)
"""
import inspect, json, os, sys, time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
from PIL import Image

import mappe_riepilogo as R

ROMA = ZoneInfo('Europe/Rome')
GRUPPO = os.environ.get('PQ_GRUPPO', '')   # 'reg1' / 'reg2': regioni (finestra piu' corta per tenere leggero l'archivio)
if GRUPPO:
    FINESTRA = 7         # giorni completi disponibili nei menu
    MAX_GIORNI = 4       # lunghezza massima di un periodo
    R.ZONE.update({k: c for k, c in R.ZONE_REG.items() if c['gruppo'] == GRUPPO})
    R.CITTA.update(R.CITTA_REG)
    ZONE_P = tuple(k for k, c in R.ZONE_REG.items() if c['gruppo'] == GRUPPO)
else:
    FINESTRA = 14        # giorni completi disponibili nei menu
    MAX_GIORNI = 7       # lunghezza massima di un periodo
    ZONE_P = ('lombardia', 'nord', 'italia')
MESI = ['gen', 'feb', 'mar', 'apr', 'mag', 'giu', 'lug', 'ago', 'set', 'ott', 'nov', 'dic']


def adatta_disegna():
    """Fa scrivere in alto a destra il periodo (radar['etichetta']) al posto di 'Fino alle ...'."""
    src = inspect.getsource(R.disegna)
    a = "('Fino alle ' + radar['fine'].strftime('%d/%m %H:%M') + ' ora locale' if radar else"
    if a not in src:
        raise RuntimeError('scritta della cartina non trovata')
    exec(compile(src.replace(a, "(radar.get('etichetta', 'Fino alle ' + radar['fine'].strftime('%d/%m %H:%M') + ' ora locale') if radar else"), 'disegna_periodo', 'exec'), R.__dict__)


def giorno_ms(d):
    """Istante (ms UTC) della mezzanotte italiana che CHIUDE il giorno d (cioe' le 00:00 del giorno dopo)."""
    fine = datetime(d.year, d.month, d.day, tzinfo=ROMA) + timedelta(days=1)
    return int(fine.astimezone(timezone.utc).timestamp() * 1000)


def nome_giorno(d):
    return '%d %s' % (d.day, MESI[d.month - 1])


def etichetta(a, b):
    if a == b:
        return 'Giorno %s (00:00-24:00)' % nome_giorno(a)
    return 'Dal %s al %s (%d giorni, 00:00-24:00)' % (nome_giorno(a), nome_giorno(b), (b - a).days + 1)


def titolo(a, b):
    if a == b:
        return 'Pioggia del %s [mm]' % nome_giorno(a)
    return 'Pioggia dal %s al %s [mm]' % (nome_giorno(a), nome_giorno(b))


def main():
    uscita = sys.argv[1] if len(sys.argv) > 1 else 'uscita-periodo'
    os.makedirs(uscita, exist_ok=True)
    adatta_disegna()
    oggi = datetime.now(ROMA).date()
    giorni = [oggi - timedelta(days=k) for k in range(FINESTRA, 0, -1)]         # dal piu' vecchio a ieri
    # 1. pioggia di ogni giorno
    rast, falliti = {}, []
    for d in giorni:
        try:
            dati, ms = R.dpc_scarica('CUM24', giorno_ms(d))
            r = R.dpc_leggi(dati)
            rast[d] = r
        except Exception as e:  # noqa
            falliti.append(d)
            print('  giorno %s non disponibile: %s' % (d, str(e)[:100]))
    if len(rast) < 2:
        raise RuntimeError('troppi pochi giorni dal radar')
    rif = next(iter(rast.values()))
    for d in list(rast):
        if rast[d]['a'].shape != rif['a'].shape:
            print('  giorno %s: griglia diversa, escluso' % d)
            del rast[d]
    disp = [d for d in giorni if d in rast]
    # 2. periodi da disegnare
    periodi = []
    for i, a in enumerate(disp):
        for b in disp[i:]:
            n = (b - a).days + 1
            if n > MAX_GIORNI:
                break
            if all((a + timedelta(days=k)) in rast for k in range(n)):
                periodi.append((a, b))
    chiave = lambda a, b: '%s_%s' % (a.strftime('%Y%m%d'), b.strftime('%Y%m%d'))
    # pulizia: cartine di periodi fuori finestra
    voluti = {chiave(a, b) for a, b in periodi}
    for f in os.listdir(uscita):
        if f.startswith('periodo_') and f.endswith('.jpg'):
            k = f.split('_', 3)
            if len(k) < 4 or ('%s_%s' % (k[2], k[3].split('_')[0].split('.')[0])) not in voluti:
                os.remove(os.path.join(uscita, f))
    da_fare = [(z, a, b) for z in ZONE_P for a, b in periodi if not os.path.exists(os.path.join(uscita, 'periodo_%s_%s.jpg' % (z, chiave(a, b))))]
    print('giorni disponibili: %d, periodi: %d, cartine da disegnare: %d' % (len(disp), len(periodi), len(da_fare)))
    # 3. disegno, zona per zona
    confini = R.carica_confini()
    Rg = confini[0]
    adesso = datetime.now(timezone.utc)
    roma = R.ora_roma(adesso)
    t0 = time.time()
    for zona in ZONE_P:
        lavori = [(a, b) for z, a, b in da_fare if z == zona]
        if not lavori:
            continue
        cfg = R.ZONE[zona]
        dem, (ox, oy) = R.carica_dem(cfg['bbox'], cfg['z'])
        h, w = dem.shape
        z = cfg['z']
        ombre = R.ombreggiatura(dem, z, (cfg['bbox'][1] + cfg['bbox'][3]) / 2)
        poli_zona = [x for c, x in Rg if c in cfg['reg']]
        poli_it = [x for c, x in Rg]
        poli_vic = [x for c, x in Rg if c in cfg['vicini']]
        m_zona = R.maschera([p for g in poli_zona for p in g], ox, oy, z, w, h)
        m_it = R.maschera([p for g in poli_it for p in g], ox, oy, z, w, h)
        m_vic = R.maschera([p for g in poli_vic for p in g], ox, oy, z, w, h) if poli_vic else np.zeros_like(m_zona)
        campi = {d: R.dpc_campo(rast[d], ox, oy, z, w, h) for d in disp}
        for a, b in lavori:
            n = (b - a).days + 1
            S = np.stack([campi[a + timedelta(days=k)] for k in range(n)])
            tot = np.where(np.isfinite(S).all(axis=0), S.sum(axis=0), np.nan)
            try:
                if not np.isfinite(tot[m_zona]).any():
                    raise RuntimeError('il radar non copre la zona')
                info = dict(fine=roma, etichetta=etichetta(a, b))
                cv = []
                for nome, la, lo in R.CITTA[zona]:
                    x, y = R.px(lo, la, z)
                    xi, yi = int(x - ox), int(y - oy)
                    if 0 <= xi < w and 0 <= yi < h and np.isfinite(tot[yi, xi]):
                        cv.append((nome, la, lo, float(tot[yi, xi])))
                tmp = os.path.join(uscita, '_tmp')
                f = R.disegna(zona, 'pioggiaP', True, tot, dem, ombre, m_zona, m_it, m_vic, ox, oy, z, cfg, titolo(a, b), roma, 0, confini, cv, tmp, radar=info)
                Image.open(f).convert('RGB').save(os.path.join(uscita, 'periodo_%s_%s.jpg' % (zona, chiave(a, b))), quality=76, optimize=True)
                os.remove(f)
            except Exception as e:  # noqa
                import traceback
                print('  %s %s: ERRORE %s' % (zona, chiave(a, b), e))
                traceback.print_exc()
        print('%s: %d cartine in %.0f s' % (zona, len(lavori), time.time() - t0))
    try:
        os.rmdir(os.path.join(uscita, '_tmp'))
    except OSError:
        pass
    # 4. elenco per la pagina
    meta = {'aggiornato': adesso.strftime('%Y-%m-%dT%H:%MZ'), 'giorni': [d.strftime('%Y-%m-%d') for d in disp], 'max_giorni': MAX_GIORNI,
            'zone': {z: R.ZONE[z]['nome'] for z in ZONE_P}, 'periodi': [[a.strftime('%Y-%m-%d'), b.strftime('%Y-%m-%d')] for a, b in periodi]}
    json.dump(meta, open(os.path.join(uscita, 'meta.json'), 'w'), ensure_ascii=False)
    print('fatto: %d giorni, %d periodi' % (len(disp), len(periodi)))


if __name__ == '__main__':
    main()
