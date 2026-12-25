#!/usr/bin/env python3
"""Salva ogni 10 minuti un piccolo scatto della temperatura delle stazioni,
cosi' da poter poi rivedere come e' cambiata nelle ultime 24 ore.

Non rifa' la raccolta delle stazioni (ci pensa gia' raccogli_stazioni.py):
legge solo il file gia' pubblicato su dati-live e ne salva una versione
ridotta (solo id, posizione e temperatura) in una cartella che fa da
archivio, con al suo interno un meta.json che elenca gli scatti disponibili.

Uso: python archivia_temperatura.py [cartella]
La cartella di default e' "storico-temperatura" nella directory corrente.
"""
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

URL = "https://raw.githubusercontent.com/969jjdhkdn-ship-it/prendiquota-dati/dati-live/stazioni.json"
MINUTI_FRAME = 10
ORE_STORICO = 24
MAX_FRAME = (ORE_STORICO * 60) // MINUTI_FRAME  # 144, come il radar: uno scatto ogni 10 minuti per 24 ore


def scarica():
    req = urllib.request.Request(URL, headers={"User-Agent": "prendiquota-storico-temperatura/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def main():
    cartella = sys.argv[1] if len(sys.argv) > 1 else "storico-temperatura"
    os.makedirs(cartella, exist_ok=True)

    doc = scarica()
    staz = doc.get("stazioni") or []
    scatto = []
    for s in staz:
        if s.get("t") is None or s.get("la") is None or s.get("lo") is None:
            continue
        scatto.append([s["id"], round(s["la"], 3), round(s["lo"], 3), round(s["t"], 1)])

    if not scatto:
        print("nessuna stazione con temperatura nel file live, non salvo nulla")
        return 1

    # Arrotonda l'orario al multiplo di 10 minuti piu' vicino (in basso), cosi'
    # due raccolte ravvicinate non creano due scatti quasi uguali.
    adesso = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    adesso = adesso.replace(minute=(adesso.minute // MINUTI_FRAME) * MINUTI_FRAME)
    etichetta = adesso.strftime("%Y-%m-%dT%H:%MZ")
    nome_frame = "f" + adesso.strftime("%Y%m%dT%H%M") + ".json"

    meta_path = os.path.join(cartella, "meta.json")
    if os.path.exists(meta_path):
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)
    else:
        meta = {"frames": []}

    if meta["frames"] and meta["frames"][-1]["t"] == etichetta:
        print("scatto gia' presente per le %s, non duplico" % etichetta)
        return 0

    with open(os.path.join(cartella, nome_frame), "w", encoding="utf-8") as f:
        json.dump(scatto, f, separators=(",", ":"))

    meta["frames"].append({"t": etichetta, "f": nome_frame})

    # Tiene solo le ultime ORE_STORICO ore (e al massimo MAX_FRAME scatti),
    # cancellando i file degli scatti troppo vecchi.
    limite = adesso - timedelta(hours=ORE_STORICO)
    tenuti, via = [], []
    for fr in meta["frames"]:
        ft = datetime.strptime(fr["t"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
        (tenuti if ft >= limite else via).append(fr)
    meta["frames"] = tenuti[-MAX_FRAME:]
    nomi_tenuti = {fr["f"] for fr in meta["frames"]}
    for fr in via:
        if fr["f"] not in nomi_tenuti:
            p = os.path.join(cartella, fr["f"])
            if os.path.exists(p):
                os.remove(p)

    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, separators=(",", ":"))

    print("scatto salvato: %s (%d stazioni, %d scatti in archivio)" % (nome_frame, len(scatto), len(meta["frames"])))
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
