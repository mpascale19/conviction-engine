"""Il metro del tono: chi legge le call è rimasto severo uguale?

Il tono di una call lo assegna chi la legge, e col tempo chi legge può diventare più
generoso senza accorgersene. Questo programma confronta il tono con due cose che non
dipendono da lui, le parole positive e negative del dizionario di Loughran e McDonald e la
direzione della guidance, e dice di quanto ogni periodo di lettura sta sopra o sotto gli altri.

    python strumenti/metro_tono.py                       le call già nel repository
    python strumenti/metro_tono.py --nuove CARTELLA      un lotto nuovo, prima di caricarlo

Legge solo file del repository: input/extracted/ (i fatti), input/parole-call.csv (i
conteggi delle parole), input/metro-tono.csv (quando una call è stata letta, il tono di
allora, quello riportato sulla scala di oggi e, per 22 call, una seconda lettura fatta alla
cieca). Non usa prezzi: lo spostamento non sa che cosa ha fatto il titolo. Serve solo Python 3.
"""
import argparse
import csv
import glob
import json
import os
import statistics as st
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pipeline import calltest  # noqa: E402

PERIODS = [("2026-11-30", "novembre"), ("2026-12-18", "1-18 dicembre"), ("9999", "dal 21 dicembre")]


def rows_of(folder, words, table):
    """Una riga per estrazione: tono letto e riportato, parole nette ogni cento, guidance netta (fra -3 e 3)."""
    out = []
    for p in sorted(glob.glob(os.path.join(folder, "*.json"))):
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        name = os.path.basename(p)
        c, t = words.get(name) or d.get("dictionary"), table.get(name) or {}
        if not c or not c.get("w") or not isinstance(d.get("tone"), (int, float)):
            continue
        out.append({"file": name, "read": t.get("letta") or "", "tone": d["tone"], "now": int(t.get("tono") or d["tone"]),
                    "net": (c["p"] - c["n"]) / c["w"] * 100, "guid": max(-3, min(3, calltest.guidance_net(d.get("guidance"))))})
    return out


def line(rows, key):
    """La retta tono = a + b·parole + c·guidance su `rows` -> funzione che dà il tono atteso."""
    b = calltest.ols([r[key] for r in rows], {k: [r[k] for r in rows] for k in ("net", "guid")})
    if not b:
        return None
    a = st.mean(r[key] - b["net"]["b"] * r["net"] - b["guid"]["b"] * r["guid"] for r in rows)
    return lambda r: a + b["net"]["b"] * r["net"] + b["guid"]["b"] * r["guid"]


def gap(rows, key, fit):
    """Quanto il tono sta sopra (o sotto) quello atteso -> (media, errore)."""
    e = [r[key] - fit(r) for r in rows]
    return st.mean(e), (st.stdev(e) / len(e) ** .5 if len(e) > 1 else 0.0)


def table_of(path, key="file"):
    try:
        with open(path, newline="", encoding="utf-8") as f:
            return {r[key]: r for r in csv.DictReader(f)}
    except OSError:
        return {}


def main():
    ap = argparse.ArgumentParser(description="Confronta il tono con le parole e la guidance, periodo per periodo.")
    ap.add_argument("--nuove", help="la cartella con le estrazioni di un lotto nuovo")
    a = ap.parse_args()
    words = {k: {"w": int(r["parole"]), "p": int(r["positive"]), "n": int(r["negative"])}
             for k, r in table_of("input/parole-call.csv").items()}
    table = table_of("input/metro-tono.csv")
    rows = rows_of("input/extracted", words, table)
    if a.nuove:
        new = rows_of(a.nuove, {}, {})
        names = {r["file"] for r in new}
        fit = line([r for r in rows if r["file"] not in names], "now")
        if not new or not fit:
            raise SystemExit("Servono estrazioni nuove con i conteggi (campo dictionary) e almeno 30 vecchie.")
        m, s = gap(new, "tone", fit)
        print(f"{len(new)} call nuove: {m:+.1f} punti (errore {s:.1f}) rispetto alle altre, a parità di parole e guidance.")
        print("Il metro è lo stesso." if abs(m) < 2 * s else "Il metro è cambiato: conviene rileggerle con la scala delle altre davanti.")
        return
    read = [r for r in rows if r["read"]]
    fits = {k: line(read, k) for k in ("tone", "now")}
    if not fits["tone"]:
        raise SystemExit("Troppo poche call con la data di lettura.")
    print(f"{'letta':18}{'call':>5}{'tono letto':>12}{'scarto':>16}{'riportato':>12}{'scarto':>16}")
    lo = ""
    for hi, name in PERIODS:
        v = [r for r in read if lo < r["read"] <= hi]
        lo = hi
        if v:
            g = {k: "{:+.1f} ± {:.1f}".format(*gap(v, k, fits[k])) for k in fits}
            print(f"{name:18}{len(v):>5}{st.mean(r['tone'] for r in v):>12.1f}{g['tone']:>16}{st.mean(r['now'] for r in v):>12.1f}{g['now']:>16}")
    d = [int(r["riletta"]) - int(r["tono_letto"]) for r in table.values() if r.get("riletta")]
    if len(d) > 1:
        print(f"\nRilette alla cieca: {len(d)} call di novembre, {st.mean(d):+.1f} punti (errore {st.stdev(d) / len(d) ** .5:.1f}), "
              f"{sum(x > 0 for x in d)} più alte.")


if __name__ == "__main__":
    main()
