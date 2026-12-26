#!/usr/bin/env python3
"""Salva nell'archivio storico una copia della cartina di riepilogo (quella
"Adesso", senza numeri) gia' disegnata da mappe_riepilogo.py in questo stesso
giro, per poterla poi rivedere con una timeline delle ultime 24 ore.

Non ridisegna nulla: riusa il PNG gia' pronto (nessun costo in piu' di CPU),
lo converte in JPEG per occupare meno spazio e lo aggiunge a una cartella per
zona dentro l'archivio, con un meta.json che elenca i fotogrammi disponibili
(stesso stile del radar). Tiene solo le ultime 24 ore.

Uso: python archivia_riepilogo.py CARTELLA_USCITA CARTELLA_ARCHIVIO ZONA [ZONA ...]
  CARTELLA_USCITA  = dove mappe_riepilogo.py ha appena scritto le cartine
                     (es. uscita-riepilogo o uscita-regioni)
  CARTELLA_ARCHIVIO = il clone del ramo dati-storico-riepilogo (gia' esistente
                     o appena creato vuoto): qui dentro si legge/scrive
  ZONA ...          = le zone di cui archiviare la cartina in questo giro
                     (le altre cartelle dentro CARTELLA_ARCHIVIO non si toccano)
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

from PIL import Image

MINUTI_FRAME = 10   # arrotondamento: evita doppioni se il giro parte con pochi minuti di scarto
ORE_STORICO = 24
MAX_FRAME = (ORE_STORICO * 60) // MINUTI_FRAME


def main():
    if len(sys.argv) < 4:
        print(__doc__)
        return 2
    uscita, archivio, zone = sys.argv[1], sys.argv[2], sys.argv[3:]
    os.makedirs(archivio, exist_ok=True)

    adesso = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    adesso = adesso.replace(minute=(adesso.minute // MINUTI_FRAME) * MINUTI_FRAME)
    etichetta = adesso.strftime("%Y-%m-%dT%H:%MZ")
    nome_frame = "f" + adesso.strftime("%Y%m%dT%H%M") + ".jpg"
    limite = adesso - timedelta(hours=ORE_STORICO)

    for zona in zone:
        src = os.path.join(uscita, zona + "_attuale_pulita.png")
        cart = os.path.join(archivio, zona)
        if not os.path.isfile(src):
            print("manca %s, salto questa zona per questo giro" % src)
            continue
        os.makedirs(cart, exist_ok=True)

        meta_path = os.path.join(cart, "meta.json")
        if os.path.exists(meta_path):
            with open(meta_path, encoding="utf-8") as f:
                meta = json.load(f)
        else:
            meta = {"frames": []}

        if meta["frames"] and meta["frames"][-1]["t"] == etichetta:
            print("%s: scatto gia' presente per le %s, non duplico" % (zona, etichetta))
        else:
            img = Image.open(src).convert("RGB")
            img.save(os.path.join(cart, nome_frame), "JPEG", quality=82, optimize=True)
            meta["frames"].append({"t": etichetta, "f": nome_frame})
            print("%s: aggiunto %s" % (zona, nome_frame))

        tenuti, via = [], []
        for fr in meta["frames"]:
            ft = datetime.strptime(fr["t"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
            (tenuti if ft >= limite else via).append(fr)
        meta["frames"] = tenuti[-MAX_FRAME:]
        nomi_tenuti = {fr["f"] for fr in meta["frames"]}
        for fr in via:
            if fr["f"] not in nomi_tenuti:
                p = os.path.join(cart, fr["f"])
                if os.path.exists(p):
                    os.remove(p)

        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, separators=(",", ":"))

    return 0


if __name__ == "__main__":
    sys.exit(main())
