"""Seconda sonda: scarica l'ultimo pacchetto MOLOCH (ISAC) di MeteoHub e dice cosa c'e dentro:
griglia, risoluzione, variabili, ore di previsione. Scrive report2.json. Non pubblica i dati."""
import json, os, sys, subprocess
import requests

BASE = 'https://meteohub.agenziaitaliameteo.it'
H = {'User-Agent': 'PrendiQuota-sonda/1.0 (sito non commerciale; prendiquota.com)'}
out = {}

def lista(did):
    r = requests.get('%s/api/datasets/%s/opendata' % (BASE, did), headers=H, timeout=40)
    return r.json() if r.status_code == 200 else []

for did in ('MOLOCH', 'ICON_2I_SURFACE_PRESSURE_LEVELS'):
    rep = {}
    try:
        L = lista(did)
        rep['pacchetti'] = [{k: v for k, v in x.items() if k != 'vars'} for x in L][:20]
        if L:
            rep['variabili'] = L[0].get('vars')
            f = L[0]['filename']
            h = requests.head('%s/api/opendata/%s' % (BASE, f), headers=H, timeout=40, allow_redirects=True)
            rep['dimensione_MB'] = round(int(h.headers.get('content-length', 0)) / 1e6, 1)
            rep['head_status'] = h.status_code
            if 0 < rep['dimensione_MB'] < 900:
                p = '/tmp/' + f
                with requests.get('%s/api/opendata/%s' % (BASE, f), headers=H, timeout=600, stream=True) as r:
                    r.raise_for_status()
                    with open(p, 'wb') as fh:
                        for ch in r.iter_content(1 << 20):
                            fh.write(ch)
                rep['scaricato_MB'] = round(os.path.getsize(p) / 1e6, 1)
                import eccodes
                msgs = []
                with open(p, 'rb') as fh:
                    while True:
                        g = eccodes.codes_grib_new_from_file(fh)
                        if g is None:
                            break
                        m = {k: eccodes.codes_get(g, k) for k in ('shortName', 'name', 'typeOfLevel', 'level', 'dataDate', 'dataTime', 'stepRange', 'gridType')}
                        for k in ('Ni', 'Nj', 'latitudeOfFirstGridPointInDegrees', 'longitudeOfFirstGridPointInDegrees', 'latitudeOfLastGridPointInDegrees', 'longitudeOfLastGridPointInDegrees', 'iDirectionIncrementInDegrees', 'jDirectionIncrementInDegrees', 'latitudeOfSouthernPoleInDegrees', 'longitudeOfSouthernPoleInDegrees', 'numberOfValues'):
                            try:
                                m[k] = eccodes.codes_get(g, k)
                            except Exception:
                                pass
                        msgs.append(m)
                        eccodes.codes_release(g)
                rep['messaggi'] = len(msgs)
                rep['griglia_primo_messaggio'] = msgs[0] if msgs else None
                rep['elenco_unico'] = sorted({'%s|%s|%s' % (m['shortName'], m['typeOfLevel'], m['level']) for m in msgs})[:80]
                rep['step'] = sorted({str(m['stepRange']) for m in msgs}, key=lambda s: (len(s), s))[:200]
    except Exception as e:
        rep['errore'] = repr(e)[:400]
    out[did] = rep

os.makedirs('uscita-sonda2', exist_ok=True)
json.dump(out, open('uscita-sonda2/report2.json', 'w'), indent=1, ensure_ascii=False, default=str)
print(json.dumps(out, indent=1, ensure_ascii=False, default=str)[:5000])
