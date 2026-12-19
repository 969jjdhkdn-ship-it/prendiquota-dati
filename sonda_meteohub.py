"""Sonda per MeteoHub (ItaliaMeteo): guarda quali modelli sono in open data (MOLOCH, ICON-2I...) e che file ci sono.
Non scarica i dati veri: elenca i dataset, i pacchetti disponibili e le loro dimensioni. Scrive report.json."""
import json, sys, os, re
import requests

BASE = 'https://meteohub.agenziaitaliameteo.it'
H = {'User-Agent': 'PrendiQuota-sonda/1.0 (sito non commerciale; prendiquota.com)', 'Accept': 'application/json'}
out = {'passi': []}

def prova(url, **kw):
    try:
        r = requests.get(url, headers=H, timeout=40, **kw)
        info = {'url': url.replace(BASE, ''), 'status': r.status_code, 'tipo': r.headers.get('content-type', ''), 'byte': len(r.content)}
        out['passi'].append(info)
        return r
    except Exception as e:
        out['passi'].append({'url': url.replace(BASE, ''), 'errore': str(e)[:200]})
        return None

# 1) elenco dei dataset
elenco = None
for p in ('/api/datasets', '/api/datasets/', '/api/v1/datasets'):
    r = prova(BASE + p)
    if r is not None and r.status_code == 200:
        try:
            elenco = r.json(); out['elenco_da'] = p; break
        except Exception:
            out['passi'][-1]['nota'] = 'non e JSON: ' + r.text[:160].replace('\n', ' ')
if elenco is not None:
    voci = elenco if isinstance(elenco, list) else (elenco.get('data') or elenco.get('datasets') or [])
    riassunto = []
    for d in voci:
        if isinstance(d, dict):
            riassunto.append({k: d.get(k) for k in ('id', 'name', 'description', 'category', 'license', 'license_name', 'attribution', 'opendata', 'open_data', 'type') if k in d})
    out['dataset'] = riassunto[:200]
    # 2) per i modelli che ci interessano, i pacchetti open data
    for d in riassunto:
        testo = json.dumps(d, ensure_ascii=False).lower()
        if re.search(r'moloch|icon-2i|icon_2i|bolam', testo) and d.get('id'):
            did = d['id']
            r = prova('%s/api/datasets/%s/opendata' % (BASE, did))
            if r is not None and r.status_code == 200:
                try:
                    j = r.json()
                    out.setdefault('pacchetti', {})[str(did)] = (j if len(json.dumps(j)) < 6000 else json.loads(json.dumps(j)[:6000].rsplit(',', 1)[0] + ']' if isinstance(j, list) else '{}'))
                except Exception:
                    out.setdefault('pacchetti', {})[str(did)] = r.text[:1500]
else:
    out['nota'] = 'elenco dei dataset non trovato: provo alcuni nomi noti'
    for did in ('moloch-aim', 'MOLOCH-AIM', 'moloch-isac', 'MOLOCH-ISAC', 'icon-2i', 'ICON-2I'):
        r = prova('%s/api/datasets/%s/opendata' % (BASE, did))
        if r is not None and r.status_code == 200:
            out.setdefault('pacchetti', {})[did] = r.text[:2500]

# 3) pagina della licenza (testo)
for p in ('/app/license', '/api/license', '/api/licenses'):
    r = prova(BASE + p)
    if r is not None and r.status_code == 200 and 'json' in r.headers.get('content-type', ''):
        out['licenze'] = r.json(); break

os.makedirs('uscita-sonda', exist_ok=True)
json.dump(out, open('uscita-sonda/report.json', 'w'), indent=1, ensure_ascii=False)
print(json.dumps(out, indent=1, ensure_ascii=False)[:6000])
