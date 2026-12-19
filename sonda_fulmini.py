"""Sonda fulmini: con le chiavi EUMETSAT (nei Secrets di GitHub) elenca le collezioni del Lightning Imager (MTG-LI),
cerca gli ultimi prodotti, scarica il primo e descrive il contenuto. Non stampa mai le chiavi. Scrive report4.json."""
import os, sys, json, datetime, traceback, tempfile, shutil

out = {'passi': []}


def passo(nome, **kw):
    kw['passo'] = nome
    out['passi'].append(kw)
    print(nome, json.dumps(kw, ensure_ascii=False, default=str)[:600])


def descrivi(path):
    info = {}
    try:
        import netCDF4
        ds = netCDF4.Dataset(path)
        def walk(g, pre=''):
            for n, v in g.variables.items():
                info[pre + n] = {'dim': list(v.dimensions), 'shape': list(v.shape), 'dtype': str(v.dtype),
                                 'unita': getattr(v, 'units', None), 'nome': getattr(v, 'long_name', None)}
            for n, sg in g.groups.items():
                walk(sg, pre + n + '/')
        walk(ds)
        info['_attributi'] = {k: str(ds.getncattr(k))[:120] for k in list(ds.ncattrs())[:25]}
        return info
    except Exception as e:
        info['_errore_netcdf4'] = repr(e)[:300]
    try:
        import h5py
        with h5py.File(path, 'r') as f:
            def v(n, o):
                if isinstance(o, h5py.Dataset):
                    info[n] = {'shape': list(o.shape), 'dtype': str(o.dtype)}
            f.visititems(v)
    except Exception as e:
        info['_errore_h5py'] = repr(e)[:300]
    return info


try:
    import eumdac
    key, sec = os.environ.get('EUMETSAT_CONSUMER_KEY', ''), os.environ.get('EUMETSAT_CONSUMER_SECRET', '')
    passo('chiavi presenti', key=bool(key), secret=bool(sec))
    if not key or not sec:
        raise SystemExit('mancano i Secrets')
    token = eumdac.AccessToken((key, sec))
    passo('token ottenuto', scade=str(token.expiration))
    ds = eumdac.DataStore(token)
    li = []
    for c in ds.collections:
        t = str(getattr(c, 'title', ''))
        if 'ightning' in t or 'LI ' in t or ' LI' in t:
            li.append((str(c), t))
    passo('collezioni lightning', n=len(li), elenco=li)
    out['collezioni'] = li
    ora = datetime.datetime.utcnow()
    for cid, titolo in li[:8]:
        try:
            col = ds.get_collection(cid)
            prods = list(col.search(dtstart=ora - datetime.timedelta(minutes=40), dtend=ora))
            passo('prodotti ' + cid, titolo=titolo, trovati=len(prods), primi=[str(p) for p in prods[:3]],
                  tempi=[str(getattr(p, 'sensing_start', '')) for p in prods[:3]], dimensioni=[getattr(p, 'size', None) for p in prods[:3]])
            if prods and ('lash' in titolo or 'LFL' in titolo):
                p = prods[0]
                d = tempfile.mkdtemp()
                passo('entries', lista=list(p.entries)[:10])
                for e in list(p.entries):
                    if e.endswith('.nc'):
                        dest = os.path.join(d, e)
                        with p.open(entry=e) as fsrc, open(dest, 'wb') as fdst:
                            shutil.copyfileobj(fsrc, fdst)
                        passo('contenuto ' + e, byte=os.path.getsize(dest), variabili=descrivi(dest))
                        break
        except Exception as e:
            passo('errore su ' + cid, errore=repr(e)[:400])
except SystemExit as e:
    passo('stop', motivo=str(e))
except Exception as e:
    passo('errore generale', errore=repr(e)[:500], traccia=traceback.format_exc()[-800:])

os.makedirs('uscita-sonda4', exist_ok=True)
json.dump(out, open('uscita-sonda4/report4.json', 'w'), indent=1, ensure_ascii=False, default=str)
