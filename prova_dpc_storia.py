#!/usr/bin/env python3
"""Prova: fino a quanti giorni indietro il radar della Protezione Civile (DPC) fa scaricare la pioggia accumulata?
Chiede il prodotto CUM24 (pioggia delle 24 ore) per la mezzanotte italiana di ognuno degli ultimi 40 giorni e scrive l'esito."""
import json, sys, time, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import mappe_riepilogo as R

ROMA = ZoneInfo('Europe/Rome')


def prova(tipo, ms):
    try:
        j = R.dpc_json(R.DPC + '/downloadProduct', {'productType': tipo, 'productDate': ms})
        rq = urllib.request.Request(j['url'], headers={'User-Agent': R.UA})
        with urllib.request.urlopen(rq, timeout=120) as r:
            n = len(r.read())
        return 'ok %d KB' % (n // 1024)
    except Exception as e:  # noqa
        return 'NO (%s)' % str(e)[:90]


def main():
    ora = datetime.now(ROMA)
    mezzanotte = ora.replace(hour=0, minute=0, second=0, microsecond=0)
    print('ora italiana:', ora.strftime('%Y-%m-%d %H:%M'))
    try:
        j = R.dpc_json(R.DPC + '/findLastProductByType?type=CUM24')
        print('ultimo CUM24:', datetime.fromtimestamp(int(j['lastProducts'][0]['time']) / 1000, timezone.utc).strftime('%Y-%m-%d %H:%MZ'))
    except Exception as e:  # noqa
        print('ultimo CUM24 non letto:', e)
    for k in range(0, 41):
        t = (mezzanotte - timedelta(days=k)).astimezone(timezone.utc)
        print('CUM24 per la mezzanotte italiana del %s (%s): %s' % ((mezzanotte - timedelta(days=k)).strftime('%Y-%m-%d'), t.strftime('%Y-%m-%d %HZ'),
                                                                   prova('CUM24', int(t.timestamp() * 1000))))
        sys.stdout.flush()
    # un orario 'storto' per capire se serve l'orario esatto dei prodotti
    t = (mezzanotte - timedelta(days=2)).astimezone(timezone.utc) + timedelta(minutes=7)
    print('CUM24 con 7 minuti di scarto (2 giorni fa):', prova('CUM24', int(t.timestamp() * 1000)))
    for tipo in ('CUM1', 'CUM3', 'CUM6', 'CUM12', 'CUM24', 'CUM48', 'CUM72', 'SRI', 'SRT1', 'SRT24'):
        try:
            j = R.dpc_json(R.DPC + '/findLastProductByType?type=' + tipo)
            print('prodotto %s esiste, ultimo: %s' % (tipo, datetime.fromtimestamp(int(j['lastProducts'][0]['time']) / 1000, timezone.utc).strftime('%Y-%m-%d %H:%MZ')))
        except Exception as e:  # noqa
            print('prodotto %s: no (%s)' % (tipo, str(e)[:70]))


if __name__ == '__main__':
    main()
