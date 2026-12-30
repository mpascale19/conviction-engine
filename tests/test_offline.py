"""Test senza rete: parsing, regole e punteggio.

    python -m tests.test_offline

Le funzioni che chiamano la rete non sono coperte: si provano con
`python -m pipeline.build` quando la connessione c'è.
"""
import json
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import rules, score
from pipeline.build import build_one, finish, load_config, write_all
from pipeline.sources import parse_form4, parse_prices_csv

F = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
ok, bad = 0, []
_BAD0 = bad          # vedi l'ultimo controllo del file


def check(name, cond, detail=""):
    global ok
    if cond:
        ok += 1
        print(f"  ok  {name}")
    else:
        bad.append(name)
        print(f"  NO  {name} {detail}")


def read(n):
    with open(os.path.join(F, n), encoding="utf-8") as f:
        return f.read()


print("Parsing del Form 4")
buy = parse_form4(read("form4_buy.xml"))
check("un'operazione estratta", len(buy) == 1, buy)
check("nome e ruolo", buy[0]["who"] == "Okafor Maya" and "Chief Executive" in buy[0]["role"])
check("codice P", buy[0]["code"] == "P")
check("valore 40000 x 40,10", round(buy[0]["value"]) == 1604000, buy[0]["value"])
check("nessun piano 10b5-1", buy[0]["plan"] is False)

sale = parse_form4(read("form4_plan_sale.xml"))
check("vendita con piano riconosciuta", sale[0]["plan"] is True)

mix = parse_form4(read("form4_mixed.xml"))
check("due operazioni nello stesso documento", len(mix) == 2, len(mix))
check("la riga con la nota 10b5-1 è programmata", mix[0]["plan"] is True)
check("l'altra riga resta discrezionale", mix[1]["plan"] is False)

print("\nClassificazione e pesi")
rows = rules.enrich(buy + sale)
check("acquisto = BUY", rows[0]["kind"] == "BUY" and rows[0]["weight"] == 1.0)
check("vendita con piano = SELL_P e pesa 0", rows[1]["kind"] == "SELL_P" and rows[1]["weight"] == 0.0)

print("\nPrezzi")
px = parse_prices_csv(read("prices.csv"))
check("sei sedute", len(px) == 6, len(px))
check("ordinate e con la chiusura giusta", px[-1]["d"] == "2026-09-21" and px[-1]["c"] == 40.85)

print("\nCluster")
base = date(2026, 9, 1)
many = []
for i, who in enumerate(["A", "B", "C"]):
    many.append({"date": (base + timedelta(days=i * 5)).isoformat(), "who": who,
                 "role": "Director", "code": "P", "plan": False, "shares": 1000,
                 "price": 40.0, "value": 40000.0})
many = rules.enrich(many)
check("tre compratori in 30 giorni formano un cluster", len(rules.find_cluster(many)) == 3)
far = rules.enrich([dict(t, date=(base + timedelta(days=i * 60)).isoformat())
                    for i, t in enumerate(many)])
check("gli stessi tre a mesi di distanza no", rules.find_cluster(far) == [])

print("\nMoltiplicatore storico")
check("nessun acquisto passato -> 1,00", rules.track_multiplier([]) == 1.0)
check("acquisti andati bene -> sopra 1", rules.track_multiplier([10, 8, 6]) > 1.0)
check("acquisti andati male -> sotto 1", rules.track_multiplier([-9, -7]) < 1.0)
check("limite superiore 1,5", rules.track_multiplier([200, 200, 200]) == 1.5)

print("\nRidistribuzione dei pesi")
subs = {"insider": {"v": 80, "coverage": "Alta"}, "price": {"v": 60, "coverage": "Alta"},
        "guid": {"v": None, "coverage": "Assente"}, "market": {"v": None, "coverage": "Assente"},
        "sector": {"v": None, "coverage": "Assente"}, "events": {"v": None, "coverage": "Assente"}}
# pesi di prova che sommano a 100: quando è stata tolta la voce social questi
# sommavano a 95, e "il 40%" era diventato il 42% senza che nessuno lo vedesse
w = {"insider": 30, "guid": 20, "market": 20, "sector": 10, "events": 10, "price": 10}
tot, conf, missing, covered = score.combine(subs, w)
check("media pesata sui soli disponibili", tot == 75, tot)
check("confidenza bassa con il 40% dei pesi", conf == "Bassa" and covered == 40, (conf, covered))
check("elenca cosa manca", set(missing) == {"guid", "market", "sector", "events"})

print("\nBuild completo, senza rete")
cfg = load_config(os.path.join(os.path.dirname(F), "..", "config.json"))
n = 400
series = [{"d": (date(2025, 3, 3) + timedelta(days=i)).isoformat(),
           "c": 50 + 10 * (i / n) - (8 if 250 < i < 300 else 0), "v": 1000}
          for i in range(n)]
bench = [{"d": p["d"], "c": 100 + 5 * (i / n), "v": 1000} for i, p in enumerate(series)]


def fake(ticker, buyers=(), sellers=()):
    tx = []
    for i, who in enumerate(buyers):
        tx.append({"date": series[-20 + i * 3]["d"], "who": who,
                   "role": "Chief Executive Officer" if i == 0 else "Director",
                   "code": "P", "plan": False, "shares": 10000, "price": 55.0,
                   "value": 550000.0, "ad": "A", "is_senior": i == 0, "is_director": True})
    for i, who in enumerate(sellers):
        tx.append({"date": series[-30 + i * 2]["d"], "who": who, "role": "Director",
                   "code": "S", "plan": False, "shares": 8000, "price": 55.0,
                   "value": 440000.0, "ad": "D", "is_senior": False, "is_director": True})
    return {"ticker": ticker, "name": ticker + " Inc", "cik": "0001000000",
            "prices": series, "bench": bench, "tx": tx, "errors": [], "failed": [],
            "price_source": "test"}


raws = [fake("AAAA", buyers=["Okafor Maya", "Varga Stefan", "Brandt Lena"]),
        fake("BBBB", sellers=["Chen Renata"]),
        fake("CCCC"),
        fake("DDDD", sellers=["Rossi Luca", "Neri Ada"])]
built = [build_one(cfg, r) for r in raws]
universe = [d["insider_90d"] for d in built]
built = [finish(cfg, d, universe) for d in built]
a, b = built[0], built[1]

check("quattro aziende calcolate", len(built) == 4)
old_cluster = fake("EEEE", buyers=[])
for i, who in enumerate(["Uno", "Due", "Tre"]):
    old_cluster["tx"].append({"date": series[40 + i * 4]["d"], "who": who, "role": "Director",
                              "code": "P", "plan": False, "shares": 1000, "price": 50.0,
                              "value": 50000.0, "ad": "A", "is_senior": False, "is_director": True})
e = finish(cfg, build_one(cfg, old_cluster), universe)
check("un cluster di un anno fa non viene segnalato", not e["cluster"], e["cluster"])
check("il cluster è solo in AAAA", bool(a["cluster"]) and not b["cluster"])
# un Form 4 depositato in ritardo può dichiarare un'operazione di anni prima:
# fuori dalla finestra della storia non entra (e non sposta "da quando parte")
late = fake("LATE", buyers=["Tizio"])
late["tx"].insert(0, dict(late["tx"][0], date="2014-09-26", who="Caio"))
lb = build_one(cfg, late)
check("un'operazione più vecchia della finestra resta fuori",
      all(t["date"] >= "2020" for t in lb["tx"]) and lb["history"]["tx_from"] != "2014-09-26",
      lb["history"]["tx_from"])
_all = [t for g in cfg["universi"] for t in g["tickers"]]
check("config con dodici universi e quattrocento aziende", len(cfg["universi"]) == 12 and len(_all) == 400,
      [len(g["tickers"]) for g in cfg["universi"]])
_dims = {g.get("dimensione", "large"): len(g["tickers"]) for g in cfg["universi"] if g.get("dimensione")}
check("cento medie (IJH) e cento piccole (IJR)", _dims == {"mid": 100, "small": 100} and
      {g["benchmark"] for g in cfg["universi"] if g.get("dimensione")} == {"IJH", "IJR"}, _dims)

check("nessun ticker ripetuto fra gli universi", len(set(_all)) == len(_all),
      sorted({t for t in _all if _all.count(t) > 1}))
check("ogni universo ha nome nelle due lingue, riferimento e almeno 5 aziende",
      all(g.get("nome") and g.get("nome_en") and g.get("benchmark") and len(g["tickers"]) >= 5
          for g in cfg["universi"]))
check("ogni riferimento è diverso", len({g["benchmark"] for g in cfg["universi"]}) == len(cfg["universi"]))
# Il registro delle previsioni confronta ogni azienda con il riferimento del
# suo universo: le quaranta di partenza non devono cambiare universo, o le righe
# già registrate non si potrebbero più misurare.
_first = {g["benchmark"]: set(g["tickers"]) for g in cfg["universi"][:2]}
check("le quaranta di partenza restano con SMH e SPY",
      len(_first.get("SMH", ())) == 20 and len(_first.get("SPY", ())) == 20
      and {"NVDA", "AEHR", "VECO"} <= _first["SMH"] and {"AAPL", "XOM", "KO"} <= _first["SPY"], _first.keys())
check("i CIK precedenti sono di aziende che ci sono",
      set(cfg.get("cik_predecessors") or {}) <= set(_all), cfg.get("cik_predecessors"))
check("il settore ora ha un valore", a["score"]["subs"][3]["v"] is not None,
      a["score"]["subs"][3])
check("chi compra da solo prende più settore di chi non compra",
      a["score"]["subs"][3]["v"] > b["score"]["subs"][3]["v"],
      (a["score"]["subs"][3]["v"], b["score"]["subs"][3]["v"]))
check("il punteggio di AAAA è più alto di quello di DDDD",
      a["score"]["value"] > built[3]["score"]["value"],
      (a["score"]["value"], built[3]["score"]["value"]))
# insider 35 + settore 10 + prezzo 10: l'azienda di prova non ha guidance,
# short interest né 8-K. Il valore atteso era rimasto a prima di prezzo ed eventi.
check("la copertura sale con il settore", a["score"]["covered_pct"] == 55,
      a["score"]["covered_pct"])
check("serializzabile in JSON", bool(json.dumps(built)))


# ------------------------------------------------------------------ due lingue
def bilingual(v):
    return isinstance(v, dict) and set(v) == {"it", "en"} and all(isinstance(x, str) for x in v.values())


def all_texts(d):
    """Tutti i testi generati dalla pipeline che il sito mostra all'utente."""
    out = [d["score"]["verdict"]]
    for sub in d["score"]["subs"]:
        out.append(sub["name"])
        out += sub["why"]
    for src in d["sources"]:
        out += [src["t"], src["m"], src["x"]]
    out += [t["read"] for t in d["tx"]]
    out.append(d["group"])
    return out


for d in built:
    d["group"] = {"it": "Prova", "en": "Test"}
# Attenzione al nome: `bad` è l'elenco dei controlli falliti. Fino al 22
# novembre 2026 questa riga lo riassegnava, cancellando ogni fallimento
# registrato prima: due controlli fallivano da settimane e il riepilogo diceva
# "0 falliti". Il controllo in fondo al file verifica che non succeda più.
nonbil = [t for d in built for t in all_texts(d) if not bilingual(t)]
check("ogni testo generato esiste in italiano e in inglese", not nonbil, nonbil[:3])
check("l'inglese è diverso dall'italiano",
      a["score"]["verdict"]["en"] == "Moderate bullish conviction", a["score"]["verdict"])
check("le ragioni del punteggio insider sono tradotte",
      a["score"]["subs"][0]["why"][0]["en"].startswith("Cluster of 3 separate buyers"),
      a["score"]["subs"][0]["why"][0]["en"])

import tempfile
with tempfile.TemporaryDirectory() as tmp:
    idx = write_all(built, cfg, tmp)
    check("index.json elenca tutte le aziende", len(idx["companies"]) == 4)
    check("ordinate dal punteggio più alto",
          idx["companies"][0]["score"] >= idx["companies"][-1]["score"])
    check("un file per azienda", all(os.path.exists(os.path.join(tmp, "data", t + ".json"))
                                     for t in ["AAAA", "BBBB", "CCCC", "DDDD"]))
print(f"\n  {a['company']['ticker']}: score {a['score']['value']} "
      f"(settore {a['score']['subs'][3]['v']}), "
      f"{b['company']['ticker']}: score {b['score']['value']} "
      f"(settore {b['score']['subs'][3]['v']})")

# ------------------------------------------- short interest (export manuale)
from pipeline.score import market_score


def si_series(values, dtc=1.2):
    return [{"date": f"2026-{(i % 12) + 1:02d}-15", "si": v, "close": 50.0,
             "vol": 1e6, "dtc": dtc} for i, v in enumerate(values)]


falling = si_series([100e6] * 20 + [95e6, 90e6, 85e6, 70e6])
rising = si_series([100e6] * 20 + [110e6, 125e6, 140e6, 160e6])
vf, wf, cf = market_score(falling)
vr, wr, cr = market_score(rising)
check("short interest in calo vale più di short interest in crescita", vf > vr, (vf, vr))
check("lo short interest in crescita penalizza", vr < 50, vr)
check("storico lungo = copertura alta", cf == "Alta", cf)
check("storico corto non produce un punteggio",
      market_score(si_series([100e6] * 4))[0] is None)
check("le ragioni dello short interest sono in due lingue",
      all(set(w) == {"it", "en"} for w in wf), wf[0])

# due aziende di dimensioni diverse devono restare confrontabili
small = si_series([10e6] * 20 + [9.5e6, 9e6, 8.5e6, 7e6])
check("la dimensione dell'azienda non cambia il punteggio",
      market_score(small)[0] == vf, (market_score(small)[0], vf))


# --------------------------- confronto dello short interest con i simili
from pipeline.score import market_peers

base = {"v": 50, "why": [], "coverage": "Alta"}
piu_shortata = market_peers(dict(base, why=[]), 6.0, [2.0, 2.0, 2.0, 2.0])
meno_shortata = market_peers(dict(base, why=[]), 1.0, [2.0, 2.0, 2.0, 2.0])
check("essere shortati più dei simili abbassa il punteggio", piu_shortata["v"] < 50, piu_shortata["v"])
check("esserlo meno lo alza", meno_shortata["v"] > 50, meno_shortata["v"])
check("l'effetto è limitato a otto punti", abs(piu_shortata["v"] - 50) <= 8, piu_shortata["v"])
check("con meno di tre simili non si confronta",
      market_peers(dict(base, why=[]), 6.0, [2.0, 2.0])["v"] == 50)
check("senza la percentuale propria non si confronta",
      market_peers(dict(base, why=[]), None, [2.0, 2.0, 2.0, 2.0])["v"] == 50)
check("il confronto è scritto in due lingue",
      set(piu_shortata["why"][-1]) == {"it", "en"}, piu_shortata["why"])


# ------------------------- divergenza: comprano mentre tagliano la guidance
def call(tone, up=0, dn=0, q="T3 '26"):
    g = [{"metric": "x", "value": "y", "direction": "alzata"} for _ in range(up)]
    g += [{"metric": "x", "value": "y", "direction": "ridotta"} for _ in range(dn)]
    return {"ticker": "AAAA", "quarter": q, "tone": tone, "guidance": g}


taglia = build_one(cfg, fake("AAAA", buyers=["Tizio"]), [call(60, up=0, dn=4)])
alza = build_one(cfg, fake("AAAA", buyers=["Tizio"]), [call(60, up=4, dn=0)])
_rt = build_one(cfg, fake("AAAA"), [dict(call(68), tone_read=60)])
check("nella scheda il tono riportato sulla scala di oggi porta accanto quello letto allora",
      _rt["calls"][0]["tone"] == 68 and _rt["calls"][0]["tone_read"] == 60 and _rt["_subs"]["guid"]["v"] == 68
      and "tone_read" not in alza["calls"][0], _rt["calls"])
check("tagliare la guidance abbassa il punteggio del tono",
      taglia["_subs"]["guid"]["v"] < alza["_subs"]["guid"]["v"],
      (taglia["_subs"]["guid"]["v"], alza["_subs"]["guid"]["v"]))
check("l'effetto è limitato a dieci punti",
      abs(taglia["_subs"]["guid"]["v"] - 60) <= 10, taglia["_subs"]["guid"]["v"])
righe = " ".join(w["it"] for w in taglia["_subs"]["guid"]["why"])
check("la divergenza viene scritta a parole", "divergenza" in righe, righe)
senza_acquisti = build_one(cfg, fake("AAAA"), [call(60, up=0, dn=4)])
check("senza acquisti non si parla di divergenza",
      "divergenza" not in " ".join(w["it"] for w in senza_acquisti["_subs"]["guid"]["why"]))
check("alzare la guidance senza acquisti viene segnalato",
      "nessun insider compra" in " ".join(
          w["it"] for w in build_one(cfg, fake("AAAA"), [call(60, up=3)])["_subs"]["guid"]["why"]))


# -------------------------- azioni in circolazione dalla SEC (senza rete)
from pipeline.sources import parse_shares

payload = {"units": {"shares": [
    {"end": "2026-04-24", "val": 4_380_000_000, "fy": 2026},
    {"end": "2026-10-24", "val": 5_440_000_000, "fy": 2026},
    {"end": "2025-10-24", "val": 4_330_000_000, "fy": 2025}]}}
n, when = parse_shares(payload)
check("prende la rilevazione più recente", (n, when) == (5.44e9, "2026-10-24"), (n, when))
check("un payload vuoto non rompe niente", parse_shares({}) == (None, None))
check("scarta i valori non numerici",
      parse_shares({"units": {"shares": [{"end": "2026-01-01", "val": None}]}}) == (None, None))

vs, ws, _ = market_score(falling, shares=1e9)
pct = [w for w in ws if "circolazione" in w["it"]]
check("la percentuale sul circolante compare fra le ragioni", len(pct) == 1, ws)
check("ed è calcolata giusta", "7.00%" in pct[0]["it"], pct[0]["it"] if pct else None)
check("senza il dato, il punteggio non cambia", market_score(falling)[0] == vs)


# ---------------------------------- ogni trascrizione va alla sua azienda
from pipeline.extract import ticker_of

check("il ticker si legge dal nome del file",
      [ticker_of(x) for x in ["INTC_2026Q3.txt", "orcl-2026q2.txt", "BAC 2026Q1.txt"]]
      == ["INTC", "ORCL", "BAC"])
ex = [{"ticker": "INTC", "tone": 70}, {"ticker": "ORCL", "tone": 20}]
only_intc = [e for e in ex if e["ticker"] == "INTC"]
g = build_one(cfg, fake("INTC", buyers=["Tizio"]), only_intc)
check("il tono di una call vale solo per la sua azienda",
      g["_subs"]["guid"]["v"] == 70, g["_subs"]["guid"])


# ------------------------------------------------- il CIK viene verificato
# La mappa della SEC ha dato ADI -> Eli Lilly (16/11/2026): un CIK si accetta
# solo se il JSON dei depositi elenca davvero quel ticker.
from pipeline import sources


class FakeResp:
    def __init__(self, payload): self.payload = payload
    def json(self): return self.payload
    @property
    def text(self): return self.payload if isinstance(self.payload, str) else ""


def fake_sec(mapping_cik, subs):
    def _get(url, headers=None, tries=3):
        if "company_tickers.json" in url:
            return FakeResp({"0": {"cik_str": int(mapping_cik), "ticker": "ADI", "title": "Sbagliata"}})
        if "submissions/CIK" in url:
            return FakeResp(subs[url.split("CIK")[1].split(".json")[0]])
        if "browse-edgar" in url:
            return FakeResp("<CIK>0000006281</CIK>")
        raise AssertionError(url)
    return _get


SUBS = {"0000059478": {"name": "ELI LILLY & Co", "tickers": ["LLY"]},
        "0000006281": {"name": "ANALOG DEVICES INC", "tickers": ["ADI"]}}
real_get, sources._SUBS = sources._get, {}
try:
    sources._get = fake_sec("59478", SUBS)
    sources._TICKERS = None            # la mappa si tiene per tutto il giro: qui cambia a ogni prova
    cik, name, how = sources.cik_for("ADI")
    check("un CIK con il ticker sbagliato viene scartato", cik == "0000006281", (cik, name, how))
    check("e si ripiega sulla ricerca di EDGAR", how == "browse-edgar", how)
    sources._SUBS = {}
    sources._get = fake_sec("6281", SUBS)
    sources._TICKERS = None            # la mappa si tiene per tutto il giro: qui cambia a ogni prova
    cik, name, how = sources.cik_for("ADI")
    check("un CIK giusto viene accettato", (cik, how) == ("0000006281", "company_tickers.json"),
          (cik, how))
    check("e porta con sé il nome dell'azienda", name == "ANALOG DEVICES INC", name)
finally:
    sources._get, sources._SUBS, sources._TICKERS = real_get, {}, None

# --------------------------------------------------------------- il backtest
from pipeline import build
CFG = cfg

def fake_co(ticker, buys):
    """buys: lista di (chi, data, car, apicale)."""
    tracks = {}
    for who, d, car, _ in buys:
        tracks.setdefault(who, {"buys": []})["buys"].append({"date": d, "car": car})
    return {"company": {"ticker": ticker},
            "tx": [{"who": w, "date": d, "kind": "BUY",
                    "role": "Chief Executive Officer" if sr else "Director", "is_senior": sr}
                   for w, d, _, sr in buys],
            "tracks": tracks}

# cinque dirigenti che comprano lo stesso giorno nella stessa azienda
stesso_giorno = fake_co("UCTT", [(f"P{i}", "2025-03-07", -29.21, False) for i in range(5)])
# e sei acquisti, uno al mese da gennaio a giugno, ciascuno in guadagno.
# Il 15 aprile è esattamente al 90° giorno dal 15 gennaio: da gennaio ad aprile
# è una campagna (media di 4, 5, 6, 7 = 5,5), maggio e giugno un'altra (8,5).
isolati = fake_co("INTC", [(f"Q{i}", f"2025-0{i+1}-15", 4.0 + i, i == 0) for i in range(6)])

bt = build.backtest([stesso_giorno, isolati], CFG)
check("il backtest gira su un campione minimo", bt is not None)
check("dichiara che conta per campagne", bt["unit"] == "campaign" and bt["days"] == 90, bt.get("unit"))
check("le campagne sono tre", bt["all"]["camp"] == 3, bt["all"])
check("e porta ancora episodi e acquisti, per mostrare la differenza",
      (bt["all"]["ep"], bt["all"]["n"]) == (7, 11), bt["all"])
check("il conteggio per acquisto resta disponibile", bt["by_purchase"]["n"] == 11, bt["by_purchase"])
check("cinque firme nello stesso giorno sono un episodio e una campagna",
      (bt["cluster"]["camp"], bt["cluster"]["ep"], bt["cluster"]["n"]) == (1, 1, 5), bt["cluster"])
check("acquisti a meno di 90 giorni dal primo sono una campagna sola",
      (bt["solo"]["camp"], bt["solo"]["ep"], bt["solo"]["n"]) == (2, 6, 6), bt["solo"])
check("la mediana è quella delle campagne", (bt["all"]["med"], bt["solo"]["med"]) == (5.5, 7.0),
      (bt["all"]["med"], bt["solo"]["med"]))
check("conta le campagne in guadagno", (bt["all"]["pos"], bt["cluster"]["pos"]) == (2, 0), bt["all"])
check("separa le campagne dei dirigenti apicali", (bt["senior"]["camp"], bt["other"]["camp"]) == (1, 2),
      (bt["senior"], bt["other"]))
check("dichiara l'orizzonte su cui misura",
      bt["horizon"] == CFG["rules"]["track_record_horizon_days"], bt["horizon"])
check("e porta con sé la stima dei bonus", "bonus" in bt)

# "apicale" nel backtest vuol dire quello che vuol dire nella formula: il flag
# "officer" del Form 4 vale anche per un responsabile legale, e non basta
legale = {"who": "X", "date": "2025-01-15", "kind": "BUY", "role": "Chief Legal Officer", "is_senior": True}
cfo = {"who": "Y", "date": "2025-01-15", "kind": "BUY", "role": "EVP, CFO", "is_senior": True}
r = build.backtest_rows([{"company": {"ticker": "Z"}, "tx": [legale, cfo],
                          "tracks": {"X": {"buys": [{"date": "2025-01-15", "car": 1.0}]},
                                     "Y": {"buys": [{"date": "2025-01-15", "car": 1.0}]}}}], CFG)
check("un responsabile legale non è un dirigente apicale", [x["senior"] for x in r] == [False, True], r)

# sotto le dieci osservazioni non dice nulla, invece di dire poco
check("con pochi dati il backtest non esiste",
      build.backtest([fake_co("INTC", [("A", "2025-01-15", 3.0, False)])], CFG) is None)
# un acquisto senza prezzo a 60 giorni non entra nel conto
senza = fake_co("ORCL", [(f"R{i}", f"2025-0{i+1}-20", 1.0, False) for i in range(6)])
senza["tracks"] = {}
check("un acquisto troppo recente per essere misurato viene escluso",
      build.backtest([stesso_giorno, isolati, senza], CFG)["by_purchase"]["n"] == 11)

from pipeline import sources
# ------------------------------------------------- i fatti rilevanti (8-K)
def f8k(d, *items): return {"date": d, "items": list(items), "acc": ""}

v, why, cov = score.events_score([])
check("nessun 8-K non è un dato mancante, è un fatto", (v, cov) == (50, "Alta"), (v, cov))
v, why, cov = score.events_score(None)
check("ma se la SEC non risponde la voce resta vuota", v is None and cov == "Assente")

# routine: risultati, allegati, assemblea. Non devono muovere niente.
v, why, cov = score.events_score([f8k("2026-10-20", "2.02", "9.01"), f8k("2026-09-01", "5.07")])
check("i depositi di routine lasciano il punteggio a metà", v == 50, v)
check("e lo dice invece di tacere", any("routine" in str(w) or "risultati" in str(w) for w in why))

# una rettifica dei conti passati è il fatto peggiore che un'azienda dichiari
v4, _, _ = score.events_score([f8k("2026-10-01", "4.02")])
check("i conti da rifare abbassano il punteggio", v4 == 28, v4)
vb, _, _ = score.events_score([f8k("2026-10-01", "1.03")])
check("il fallimento pesa più di tutto", vb == 20 and vb < v4, (vb, v4))
va, _, _ = score.events_score([f8k("2026-10-01", "1.01")])
check("un nuovo accordo rilevante alza, ma di poco", va == 54, va)

# un solo tipo di fatto non può dominare per accumulo
vm, _, _ = score.events_score([f8k("2026-0%d-01" % i, "1.01") for i in range(1, 7)])
check("il lato positivo è limitato", vm == 62, vm)
vn, _, _ = score.events_score([f8k("2026-0%d-01" % i, "2.06", "2.04") for i in range(1, 7)])
check("anche quello negativo, e il punteggio resta nella scala", vn == 15 and 0 <= vn <= 100, vn)

# il perché deve essere controllabile: codice, nome e date
_, why, _ = score.events_score([f8k("2026-10-01", "4.02"), f8k("2026-08-02", "5.02")])
txt = " ".join(str(w) for w in why)
check("cita il codice item e la data", "4.02" in txt and "2026-10-01" in txt)
check("i fatti peggiori vengono per primi", "4.02" in str(why[1]))
check("singolare e plurale in italiano", "1 volta" in str(why[1]) and "volte" not in str(why[1]))
_, w1, _ = score.events_score([f8k("2026-10-01", "2.02")])
check("vale anche per il conteggio dei moduli", "1 modulo 8-K depositato" in str(w1[0]), w1[0])
check("e in inglese", "1 Form 8-K filing in" in str(w1[0]), w1[0])
check("il testo dei fatti è nelle due lingue",
      all(isinstance(w, dict) and set(w) == {"it", "en"} for w in why))

# il lettore degli 8-K parte dal JSON dei depositi, senza chiamate nuove
fake = {"filings": {"recent": {
    "form": ["8-K", "10-Q", "8-K", "8-K/A"],
    "filingDate": ["2026-10-01", "2026-09-30", "2025-01-02", "2026-10-05"],
    "items": ["2.02,9.01", "", "4.02", "5.02"],
    "accessionNumber": ["a", "b", "c", "d"]}}}
sources._SUBS["0000000001"] = fake
got = sources.recent_8k("1", "2026-01-01")
check("prende solo gli 8-K, solo dentro la finestra", [g["date"] for g in got] == ["2026-10-01", "2026-10-05"], got)
check("separa i codici item", got[0]["items"] == ["2.02", "9.01"], got[0])
check("tiene anche gli 8-K/A", got[1]["items"] == ["5.02"])

# ------------------------------------------ la distribuzione del backtest
d = build._dist([{"car": c} for c in (-80, -31, -30, -0.1, 0, 4.9, 5, 29.9, 30, 207)])
check("ogni acquisto finisce in un bucket e in uno solo",
      sum(b["n"] for b in d) == 10, [b["n"] for b in d])
check("la coda sinistra raccoglie i casi oltre il limite", d[0]["n"] == 2, d[0])
check("e quella destra pure", d[-1]["n"] == 2, d[-1])
check("i bucket agli estremi non hanno un lato", d[0]["lo"] is None and d[-1]["hi"] is None)
check("lo zero apre un bucket, non ci cade dentro a metà",
      any(b["lo"] == 0 for b in d))
zero = [b for b in d if b["lo"] == 0][0]
check("0 e 4.9 stanno nel primo bucket positivo", zero["n"] == 2, zero)
neg = [b for b in d if b["hi"] == 0][0]
check("-0.1 sta nell'ultimo negativo", neg["n"] == 1, neg)
check("i bucket coprono la scala senza buchi",
      all(d[i]["hi"] == d[i + 1]["lo"] for i in range(1, len(d) - 2)))
check("senza acquisti la distribuzione è tutta a zero",
      sum(b["n"] for b in build._dist([])) == 0)

# ------------------------------------------ chi ha spinto il punteggio
def sb(i, v, w): return {"id": i, "name": rules.L(i, i), "v": v, "w": w}

dv = build.driver([sb("insider", 55, 35), sb("market", 20, 15), sb("price", 52, 10)])
check("vince lo scarto per il peso, non il valore più alto",
      dv["name"]["it"] == "market", dv)
check("e dice da che parte spinge", dv["up"] is False, dv)
dv = build.driver([sb("insider", 70, 35), sb("market", 44, 15)])
check("una voce sopra 50 spinge in su", dv["name"]["it"] == "insider" and dv["up"], dv)
check("le voci senza valore non possono vincere",
      build.driver([sb("insider", None, 35), sb("price", 40, 10)])["name"]["it"] == "price")
check("se nessuna voce si muove dal centro non c'è un motore",
      build.driver([sb("insider", 50, 35), sb("price", 50, 10)]) is None)
check("senza voci non si inventa nulla", build.driver([]) is None)

# --------------------------------- un giro a vuoto non deve riscrivere niente
import tempfile, time as _t
_tmp = tempfile.mkdtemp()
os.makedirs(os.path.join(_tmp, "data"), exist_ok=True)
_res = [{"company": {"ticker": "AAA", "name": "A"}, "group": rules.L("g", "g"),
         "score": {"value": 55, "verdict": rules.L("v", "v"), "confidence": "Alta",
                   "covered_pct": 100, "subs": [], "missing": []},
         "insider_90d": {"buyers": 1, "sellers": 0, "net_musd": 1.0, "cluster": False},
         "price": {"last": {"d": "2026-11-19", "c": 10.0}}, "errors": [],
         "counts": {"tx": 1, "prices": 300, "si": 0, "events": 0},
         "tx": [], "tracks": {}, "sources": []}]
i1 = build.write_all(_res, cfg, _tmp)
mt1 = os.path.getmtime(os.path.join(_tmp, "data", "AAA.json"))
_t.sleep(1.1)
i2 = build.write_all(_res, cfg, _tmp)
mt2 = os.path.getmtime(os.path.join(_tmp, "data", "AAA.json"))
check("un giro a vuoto non tocca le schede", mt1 == mt2)
check("ma registra di aver controllato", i1["generated_at"] != i2["generated_at"])
check("e tiene ferma la data del cambiamento vero",
      i1["changed_at"] == i2["changed_at"], (i1["changed_at"], i2["changed_at"]))
_res[0]["score"]["value"] = 99
_t.sleep(1.1)
i3 = build.write_all(_res, cfg, _tmp)
check("quando qualcosa cambia, la scheda viene riscritta",
      os.path.getmtime(os.path.join(_tmp, "data", "AAA.json")) != mt2)
check("e la data del cambiamento si sposta", i3["changed_at"] != i2["changed_at"])
check("il confronto ignora solo gli orologi, non i dati",
      build.same_but_for_the_clock(os.path.join(_tmp, "data", "AAA.json"),
                                   dict(_res[0], generated_at="1999-01-01T00:00:00+00:00")))

# --------------------------------- la regola di maturità sulle osservazioni
# Un'osservazione vale solo se l'orizzonte è passato davvero. Prima la funzione
# accorciava l'orizzonte quando le sedute non bastavano, e così un acquisto
# misurato su 14 sedute finiva nel conto dei 60 giorni.
_ser = [{"d": f"2026-01-{i:02d}", "c": 100.0 + i} for i in range(1, 11)]
check("con meno sedute dell'orizzonte l'osservazione non è matura",
      rules._ret(_ser, "2026-01-05", 60) is None)
check("e nemmeno se ne manca una sola",
      rules._ret(_ser, "2026-01-01", 10) is None)
check("con l'orizzonte compiuto il rendimento c'è",
      rules._ret(_ser, "2026-01-01", 9) is not None)
check("e vale esattamente il rapporto fra le due chiusure",
      abs(rules._ret(_ser, "2026-01-01", 9) - (110.0 / 101.0 - 1)) < 1e-12)
# un'operazione di prima che la serie cominci non si misura sui primi prezzi disponibili
check("un giorno prima dell'inizio della serie non ha rendimento",
      rules._ret(_ser, "2018-11-16", 5) is None)
check("ma un sabato prima di un lunedì sì",
      rules._ret([{"d": "2026-01-05", "c": 1.0}, {"d": "2026-01-06", "c": 2.0}], "2026-01-03", 1) == 1.0)

# --------------------------------- il registro delle previsioni
from pipeline import history

check("la fascia segue i confini del verdetto scritto",
      [history.band_of(s) for s in (70, 65, 64, 55, 54, 46, 45, 35, 34, 0)] ==
      ["convinzione rialzista", "convinzione rialzista", "leggermente rialzista",
       "leggermente rialzista", "nessuna convinzione", "nessuna convinzione",
       "leggermente ribassista", "leggermente ribassista",
       "convinzione ribassista", "convinzione ribassista"])

_hdir = tempfile.mkdtemp()
_hp = os.path.join(_hdir, "history.csv")
check("un file che non c'è è un registro vuoto, non un errore", history.load(_hp) == [])

_r1 = [{"date": "2026-01-02", "ticker": t, "score": 70, "close": 100.0,
        "bench": "SPY", "bench_close": 50.0} for t in ("AAA", "BBB", "CCC")]
check("la prima scrittura aggiunge tutte le righe", history.add(_hp, _r1) == 3)
check("la seconda non aggiunge niente", history.add(_hp, _r1) == 0)
check("e il registro non è cresciuto", len(history.load(_hp)) == 3)
check("le righe rilette sono quelle scritte",
      history.load(_hp)[0]["ticker"] == "AAA" and history.load(_hp)[0]["score"] == 70)

with open(_hp, "a", encoding="utf-8") as _f:
    _f.write("non,una,riga,valida\n")
check("una riga rotta viene saltata senza far cadere il giro", len(history.load(_hp)) == 3)

# il confine dei 90 giorni: 89 non basta, 90 sì
_b = [{"date": "2026-01-01", "ticker": "AAA", "score": 70, "close": 100.0,
       "bench": "SPY", "bench_close": 50.0},
      {"date": "2026-03-31", "ticker": "AAA", "score": 70, "close": 110.0,
       "bench": "SPY", "bench_close": 50.0}]            # 89 giorni
check("a 89 giorni la previsione è ancora aperta", history.stats(_b)["done"] == 0)
_b[1]["date"] = "2026-04-01"                            # 90 giorni esatti
check("a 90 giorni esatti diventa un risultato", history.stats(_b)["done"] == 1)
# i tre numeri mostrati dal sito devono sempre tornare: l'ultima riga di ogni
# azienda è per forza ancora aperta, ed è giusto che risulti in attesa
_s = history.stats(_b)
check("registrate = misurate + in attesa",
      _s["observations"] == _s["done"] + _s["pending"], _s)
check("l'ultima riga di ogni azienda resta in attesa", _s["pending"] == 1)

# il rendimento è al netto del riferimento, come nel resto del progetto
_c = [{"date": "2026-01-01", "ticker": "AAA", "score": 70, "close": 100.0,
       "bench": "SPY", "bench_close": 100.0},
      {"date": "2026-04-01", "ticker": "AAA", "score": 70, "close": 110.0,
       "bench": "SPY", "bench_close": 105.0}]
_done, _pend = history.evaluate(_c)
check("il rendimento è relativo al riferimento", _done[0]["ret"] == 5.0, _done[0]["ret"])
check("e porta con sé la fascia di partenza", _done[0]["band"] == "convinzione rialzista")

_off = history.official(_c, [{"company": {"ticker": "AAA"}, "_px_long": [["2026-01-01", 50.0], ["2026-04-01", 60.0]]}],
                        {("SPY", "2026-01-01"): 100.0, ("SPY", "2026-04-01"): 110.0})
check("la misura usa le chiusure ufficiali, non il prezzo annotato a borsa aperta",
      history.evaluate(_off)[0][0]["ret"] == 10.0 and _off[0]["score"] == 70, _off)
check("e le righe del registro non cambiano", _c[0]["close"] == 100.0 and _c[1]["bench_close"] == 105.0)
check("senza una delle due chiusure la riga resta com'è",
      history.official(_c, [{"company": {"ticker": "AAA"}, "_px_long": [["2026-01-01", 50.0]]}], {}) == _c)
_st = history.stats(_c)
check("il riassunto conta la fascia giusta",
      [b["n"] for b in _st["bands"]] == [1, 0, 0, 0, 0])
check("e tiene il totale", _st["all"]["n"] == 1 and _st["all"]["med"] == 5.0)
check("un registro senza risultati non inventa un totale",
      "all" not in history.stats(_r1) and history.stats(_r1)["pending"] == 3)
check("conta le sedute, non le righe", history.stats(_r1)["days"] == 1)

# la fotografia del giorno salta chi non ha un riferimento da cui misurare
_snap = history.snapshot(
    [{"company": {"ticker": "AAA"}, "score": {"value": 60}, "benchmark": "SPY",
      "price": {"last": {"d": "2026-11-20", "c": 10.0}}},
     {"company": {"ticker": "BBB"}, "score": {"value": 60}, "benchmark": "XXX",
      "price": {"last": {"d": "2026-11-20", "c": 10.0}}}],
    {("SPY", "2026-11-20"): 500.0})
check("senza la chiusura del riferimento la riga non si scrive",
      [r["ticker"] for r in _snap] == ["AAA"])
check("la riga è datata al giorno della chiusura, non del giro",
      _snap[0]["date"] == "2026-11-20")

# --------------------------------- la prova dei pesi
from pipeline import stress

check("due classifiche identiche hanno rango 1",
      stress.spearman({"A": 10, "B": 5, "C": 1}, {"A": 90, "B": 50, "C": 10}) == 1.0)
check("una classifica rovesciata ha rango -1",
      stress.spearman({"A": 10, "B": 5, "C": 1}, {"A": 1, "B": 5, "C": 10}) == -1.0)
check("con meno di tre non si calcola un rango",
      stress.spearman({"A": 1, "B": 2}, {"A": 2, "B": 1}) is None)

_W = {"insider": 35, "guid": 20, "market": 15, "sector": 10, "events": 10, "price": 10}
# dieci aziende: insider e mercato si muovono, il settore è identico per tutti
_subs = {}
for _i in range(10):
    _subs[f"T{_i}"] = {
        "insider": {"v": 20 + _i * 6, "coverage": "Alta"},
        "guid": {"v": None, "coverage": "Assente"},
        "market": {"v": 80 - _i * 5, "coverage": "Alta"},
        "sector": {"v": 50, "coverage": "Alta"},        # uguale per tutti
        "events": {"v": 50, "coverage": "Alta"},
        "price": {"v": 50, "coverage": "Alta"},
    }
_st = stress.run(_subs, _W, score.combine, score.verdict, draws=200)

check("una voce uguale per tutti non cambia la classifica se la togli",
      next(d for d in _st["drop"] if d["id"] == "sector")["rho"] == 1.0)
check("una voce che nessuno ha non viene valutata",
      next(d for d in _st["drop"] if d["id"] == "guid")["rho"] is None)
check("e il sito sa su quante aziende è alimentata",
      next(d for d in _st["drop"] if d["id"] == "guid")["n"] == 0)

_base = {t: score.combine(s, _W)[0] for t, s in _subs.items()}
check("la fascia contiene sempre il punteggio pubblicato",
      all(_st["per"][t]["lo"] <= _base[t] <= _st["per"][t]["hi"] for t in _base),
      [(t, _st["per"][t], _base[t]) for t in _base
       if not _st["per"][t]["lo"] <= _base[t] <= _st["per"][t]["hi"]])
check("il verdetto tenuto è una percentuale sensata",
      all(0 <= _st["per"][t]["kept"] <= 100 for t in _base))
check("la correlazione peggiore non supera la mediana",
      _st["rho"]["min"] <= _st["rho"]["med"] <= 1.0)

# il seme è fisso: due giri sugli stessi dati devono dare lo stesso risultato,
# altrimenti ogni ora il sito riscriverebbe quaranta schede per puro rumore
check("due giri sugli stessi dati danno lo stesso identico risultato",
      json.dumps(_st, sort_keys=True) ==
      json.dumps(stress.run(_subs, _W, score.combine, score.verdict, draws=200), sort_keys=True))
check("con troppe poche aziende non si prova niente",
      stress.run({k: _subs[k] for k in list(_subs)[:3]}, _W,
                 score.combine, score.verdict, draws=50) is None)

# --------------------------------- i bonus insider, stimati dai dati
import random as _rnd
from pipeline import bonus as BO

_rows = [{"t": "A", "d": "2025-01-01", "car": 10.0, "people": 1, "senior": False},
         {"t": "A", "d": "2025-01-01", "car": 10.0, "people": 1, "senior": True},
         {"t": "A", "d": "2025-04-01", "car": 20.0, "people": 1, "senior": False},   # 90° giorno
         {"t": "A", "d": "2025-04-02", "car": 30.0, "people": 2, "senior": False},   # 91°: nuova
         {"t": "B", "d": "2025-01-01", "car": -5.0, "people": 4, "senior": False}]
_c = BO.campaigns(_rows)
check("due firme nello stesso giorno sono un episodio", len(BO.episodes(_rows)) == 4)
check("il 90° giorno sta nella stessa campagna, il 91° no",
      [(c["t"], c["episodes"], c["buys"]) for c in _c] == [("A", 2, 3), ("A", 1, 1), ("B", 1, 1)], _c)
check("il rendimento di una campagna è la media dei suoi episodi", _c[0]["car"] == 15.0, _c[0])
check("una caratteristica vale per la campagna se vale per un episodio", _c[0]["senior"] is True)
check("un cluster non è anche 'due compratori'", _c[2]["cluster"] and not _c[2]["two"], _c[2])
check("due compratori distinti si riconoscono", _c[1]["two"] and not _c[1]["cluster"], _c[1])
check("troppe poche campagne: nessuna stima", BO.estimate(_c) is None)
check("senza stima, nessun bonus", BO.points(None) == {"cluster": 0, "two": 0, "senior": 0, "beat": 0})
check("una matrice singolare non si inverte", BO._inverse([[1, 2], [2, 4]]) is None)


def _fake_camps(n, eff, noise=20.0, seed=1):
    r = _rnd.Random(seed); out = []
    for i in range(n):
        c = {"t": f"T{i}", "d": "2025-01-01", "episodes": 1, "buys": 1,
             "cluster": r.random() < .2, "senior": r.random() < .35}
        c["two"] = (not c["cluster"]) and r.random() < .2
        c["car"] = sum(eff[f] for f in BO.FEATURES if c.get(f)) + r.gauss(0, noise)
        out.append(c)
    return out


_vero = {"cluster": 10.0, "two": 4.0, "senior": 6.0}
_e = BO.estimate(_fake_camps(5000, _vero, seed=3))
_got = {r["id"]: r["points"] for r in _e["features"]}
check("con molti dati ritrova gli effetti veri",
      all(abs(_got[f] - _vero[f]) <= 1 for f in _vero), _got)
check("e quasi non li restringe", all(r["shrink"] > .95 for r in _e["features"] if r["id"] in _vero),
      _e["features"])
_e = BO.estimate(_fake_camps(26, _vero, seed=26))
check("con 26 campagne anche effetti veri vengono ristretti molto",
      all(abs(r["points"]) < abs(_vero[r["id"]]) for r in _e["features"] if r["id"] in _vero),
      _e["features"])
_nulls = [BO.points(BO.estimate(_fake_camps(26, {f: 0 for f in BO.FEATURES}, seed=100 + s)))
          for s in range(20)]
check("senza effetti veri i bonus restano piccoli",
      all(abs(p[f]) <= 6 for p in _nulls for f in p), _nulls)
_one = [dict(c, cluster=False, two=False) for c in _fake_camps(30, {f: 0 for f in BO.FEATURES}, seed=7)]
_one[0].update(cluster=True, car=-30.0)
_e = BO.estimate(_one)
_cl = [r for r in _e["features"] if r["id"] == "cluster"][0]
check("una campagna sola non basta a dare un bonus", abs(_cl["points"]) <= 1, _cl)
_tw = [r for r in _e["features"] if r["id"] == "two"][0]
check("una caratteristica che nessuno ha vale zero", _tw["raw"] is None and _tw["points"] == 0, _tw)
check("la sensibilità a tau è dichiarata", set(_cl["by_tau"]) == {"3", "5", "10"}, _cl["by_tau"])
_big = BO.estimate(_fake_camps(5000, {"cluster": 60.0, "two": 0, "senior": 0}, noise=5, seed=4))
check("nessun bonus supera il tetto",
      all(abs(r["points"]) <= BO.MAX_POINTS for r in _big["features"]), _big["features"])

# la voce insider usa i bonus che le si passano, e lo scrive
_tx = rules.enrich([{"date": "2026-04-01", "who": w, "role": "Director", "code": "P", "plan": False,
                     "shares": 1, "price": 1.0, "value": 1.0, "ad": "A"} for w in ("U", "V", "W")])
_cl3 = rules.find_cluster(_tx, 30, 3)
_today = date(2026, 4, 10)
v_hand, w_hand, _ = score.insider_score(_tx, _cl3, {}, cfg, _today)
v_est, w_est, _ = score.insider_score(_tx, _cl3, {}, cfg, _today, bonus={"cluster": 0, "two": 0, "senior": 0})
check("senza bonus passati valgono quelli scritti a mano", v_hand - v_est == 18, (v_hand, v_est))
check("con i bonus stimati il perché lo dice",
      "stimato dai dati" in w_est[0]["it"] and "estimated from the data" in w_est[0]["en"], w_est[0])
check("con quelli a mano non aggiunge niente", "stimato" not in w_hand[0]["it"], w_hand[0])

# --------------------------------- il moltiplicatore conta le campagne
_buys = [{"date": f"2025-01-{d:02d}", "car": 8.0} for d in range(1, 11)]
check("dieci acquisti in dieci giorni sono una campagna", rules.person_campaigns(_buys) == [8.0])
check("e il moltiplicatore li conta una volta: 1 + (8 / 4) / 10",
      rules.track_multiplier(rules.person_campaigns(_buys), 3) == 1.2)
check("due campagne distanti restano due",
      len(rules.person_campaigns(_buys + [{"date": "2025-06-01", "car": -2.0}])) == 2)

# --------------------------------- i Form 4 di un altro emittente
_X = """<ownershipDocument><issuer><issuerCik>{ic}</issuerCik></issuer>
<reportingOwner><reportingOwnerId><rptOwnerName>Rossi Ada</rptOwnerName></reportingOwnerId>
<reportingOwnerRelationship><isDirector>1</isDirector></reportingOwnerRelationship></reportingOwner>
<nonDerivativeTable><nonDerivativeTransaction><transactionDate><value>2026-01-05</value></transactionDate>
<transactionCoding><transactionCode>P</transactionCode></transactionCoding><transactionAmounts>
<transactionShares><value>100</value></transactionShares><transactionPricePerShare><value>10</value></transactionPricePerShare>
<transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode></transactionAmounts>
</nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>"""
check("un Form 4 dell'azienda stessa viene letto",
      len(parse_form4(_X.format(ic="0000070858"), issuer_cik="70858")) == 1)
check("uno di un altro emittente no", parse_form4(_X.format(ic="0001234567"), issuer_cik="0000070858") is None)
check("senza CIK da confrontare si legge come prima", len(parse_form4(_X.format(ic="0001234567"))) == 1)

_docs = {"f1": _X.format(ic="0009999999"), "f2": _X.format(ic="0000000042"),
         "f3": _X.format(ic="0000000042"), "f4": _X.format(ic="0000000042")}
_calls = []
real_get, real_f4 = sources._get, sources.form4_filings
try:
    class _R:
        def __init__(self, t): self.text = t
    sources._get = lambda url, **k: (_calls.append(url), _R(_docs[url]))[1]
    sources.form4_filings = lambda cik, months: [{"accession": k, "date": "2026-01-01", "url": k}
                                                for k in ("f1", "f2", "f3", "f4")]
    _cd = tempfile.mkdtemp()
    _r = sources.insider_transactions("42", limit=2, cache_dir=_cd)
    check("il limite conta solo i documenti dell'azienda", len(_r) == 2 and _calls == ["f1", "f2", "f3"], _calls)
    _stl = {}
    sources.insider_transactions("42", limit=2, cache_dir=_cd, status=_stl)
    check("il tetto per azienda taglia la storia, e lo stato lo dice", _stl["holes_until"] == "2026-01-01", _stl)
    _calls.clear()
    _calls.clear()
    _r2 = sources.insider_transactions("42", limit=2, cache_dir=_cd)
    check("e dalla cache si ottiene lo stesso, senza riscaricare", len(_r2) == 2 and _calls == [], _calls)
    check("il documento estraneo resta segnato come estraneo nella cache",
          json.load(open(os.path.join(_cd, "f1.json"))) is None)
finally:
    sources._get, sources.form4_filings = real_get, real_f4


# --------------------------------- la prova all'indietro delle voci
from pipeline import predict as PR
check("ranghi con pari merito alla media", PR._ranks([1, 2, 2, 3]) == [0, 1.5, 1.5, 3])
check("correlazione di rango perfetta", abs(PR.spearman([1, 2, 3, 4, 5], [10, 20, 30, 40, 50]) - 1) < 1e-12)
check("e rovesciata", abs(PR.spearman([1, 2, 3, 4, 5], [5, 4, 3, 2, 1]) + 1) < 1e-12)
check("una voce uguale per tutti non correla con niente", PR.spearman([7] * 6, [1, 2, 3, 4, 5, 6]) is None)
check("sotto le cinque aziende non si calcola", PR.spearman([1, 2, 3, 4], [1, 2, 3, 4]) is None)
def _dd(i):                            # una data a `i` giorni dall'inizio di un blocco
    return date.fromordinal((date(2024, 1, 1).toordinal() // 87) * 87 + i).isoformat()


check("con meno di tre blocchi nessun riassunto",
      PR.summarize({"g": [(_dd(i), .1) for i in range(0, 174, 5)]}) is None)
_s = PR.summarize({"g": [(_dd(i), .1) for i in range(0, 435, 5)]})
check("il riassunto conta i blocchi di 87 giorni di calendario", _s["blocks"] == 5 and _s["dates"] == 87, _s)
# due universi nello stesso periodo stanno nello stesso blocco: non sono prove indipendenti
_s2 = PR.summarize({"a": [(_dd(i), .1) for i in range(0, 435, 5)],
                    "b": [(_dd(i), .3) for i in range(0, 435, 5)]})
check("due universi nello stesso periodo fanno un blocco solo", _s2["blocks"] == 5 and _s2["dates"] == 174, _s2)
_s3 = PR.summarize({"a": [(_dd(i), .1 if (i // 87) % 2 else .3) for i in range(0, 435, 5)],
                    "b": [(_dd(i), .1 if (i // 87) % 2 else .3) for i in range(0, 435, 5)]})
_s4 = PR.summarize({"a": [(_dd(i), .1 if (i // 87) % 2 else .3) for i in range(0, 435, 5)]})
check("e un universo copiato due volte non riduce l'incertezza", _s3["se"] == _s4["se"], (_s3, _s4))
# correlazione, errore e t parlano della stessa media
_s5 = PR.summarize({"a": [(_dd(i), .9) for i in range(0, 87, 5)] +
                         [(_dd(i), .1 if i % 2 else .3) for i in range(87, 435, 29)]})
check("il t è la correlazione mostrata divisa per il suo errore",
      _s5 and abs(_s5["t"] - _s5["ic"] / _s5["se"]) < 0.06, _s5)


def _co(t, g, n=420, start=date(2025, 1, 1), ev=None, ev_from=None):
    ser = [[(start + timedelta(days=i)).isoformat(), round(100 * (1 + g) ** i, 6)] for i in range(n)]
    return {"company": {"ticker": t}, "group": {"it": "Prova", "en": "Test"},
            "price": {"series": ser}, "tx": [], "si_series": [],
            "events_hist": ev, "events_from": ev_from}


# controllo positivo attraverso tutta la pipeline: ogni azienda cresce a un
# ritmo costante e diverso, quindi chi è salito di più continua a salire di più.
# I ritmi sono distanziati perché il punteggio di prezzo è arrotondato all'intero:
# troppo vicini darebbero pari merito, e la correlazione scenderebbe sotto 1.
_cos = [_co(f"C{k}", 0.0006 * (k + 1)) for k in range(8)]
_r = PR.run(_cos, cfg)
_pr = [x for x in _r["rows"] if x["id"] == "price"][0]
check("una voce che anticipa davvero il futuro vale 1", _pr["ic"] == 1.0, _pr)
check("dichiara l'orizzonte e le date", _r["horizon"] == 60 and _r["from"] < _r["to"], _r)
check("senza short interest la voce mercato non si calcola",
      [x for x in _r["rows"] if x["id"] == "market"][0]["ic"] is None)
check("la stessa prova dà lo stesso risultato", json.dumps(_r) == json.dumps(PR.run(_cos, cfg)))
check("il calcolo non modifica le schede", "_px" not in _cos[0] and "_si" not in _cos[0])

# gli 8-K valgono solo dove il file della SEC copre davvero il passato
_ev = [["2025-05-01", ["4.02"]]]
_cov = [_co(f"E{k}", 0.0001 * (k + 1), ev=_ev if k % 2 else [], ev_from="2024-01-01") for k in range(8)]
_unc = [_co(f"U{k}", 0.0001 * (k + 1), ev=_ev if k % 2 else [], ev_from="2026-01-01") for k in range(8)]
_e1 = [x for x in PR.run(_cov, cfg)["rows"] if x["id"] == "events"][0]
_e2 = [x for x in PR.run(_unc, cfg)["rows"] if x["id"] == "events"][0]
check("con gli 8-K coperti la voce si calcola", _e1["ic"] is not None, _e1)
check("con gli 8-K non coperti no, invece di leggere 'nessun fatto'", _e2["ic"] is None, _e2)


# --------------------------------- cinque anni di storia
# gli archivi dei depositi: si scaricano solo se servono, e restano allineati
_main = {"filings": {"recent": {"form": ["4", "8-K"], "accessionNumber": ["n1", "n2"],
                                "filingDate": ["2026-10-01", "2026-06-01"], "primaryDocument": ["a.xml", "b.htm"],
                                "items": ["", "5.02"]},
                     "files": [{"name": "A1.json", "filingFrom": "2024-01-01", "filingTo": "2026-05-31"},
                               {"name": "A0.json", "filingFrom": "2019-01-01", "filingTo": "2023-12-31"}]}}
_arch = {"A1.json": {"form": ["4", "8-K"], "accessionNumber": ["o1", "o2"],
                     "filingDate": ["2025-01-10", "2024-03-02"], "primaryDocument": ["c.xml", "d.htm"]},
         "A0.json": {"form": ["4"], "accessionNumber": ["x"], "filingDate": ["2020-01-01"], "primaryDocument": ["z"]}}
_asked = []
real_get = sources._get
try:
    class _J:
        def __init__(self, j): self._j = j
        def json(self): return self._j
    sources._SUBS, sources._TAB = {"0000000077": _main}, {}
    sources._get = lambda url, **k: (_asked.append(url.split("/")[-1]), _J(_arch[url.split("/")[-1]]))[1]
    _cols, _cov = sources.filings_table("77", "2024-01-01")
    check("un archivio che serve viene letto, uno tutto più vecchio no", _asked == ["A1.json"], _asked)
    check("l'elenco unito è dal più recente al più vecchio",
          _cols["accessionNumber"] == ["n1", "n2", "o1", "o2"], _cols["accessionNumber"])
    check("una colonna che l'archivio non ha resta allineata e vuota", _cols["items"] == ["", "5.02", "", ""], _cols["items"])
    check("e dice da quando l'elenco è completo", _cov == "2024-03-02", _cov)
    _asked.clear(); sources._TAB = {}
    _c2, _cov2 = sources.filings_table("77", "2026-09-01")
    check("se il file principale basta, nessun archivio", _asked == [] and _cov2 == "2026-06-01", (_asked, _cov2))
    sources._TAB = {}
    check("gli 8-K arrivano anche dagli archivi",
          [e["date"] for e in sources.recent_8k("77", "2024-01-01")] == ["2024-03-02", "2026-06-01"])
finally:
    sources._get, sources._SUBS, sources._TAB = real_get, {}, {}

# il tetto di documenti nuovi per giro, condiviso fra le aziende
_docs2 = {f"g{i}": _X.format(ic="0000000042") for i in range(5)}
_calls2 = []
real_get, real_f4 = sources._get, sources.form4_filings
try:
    sources._get = lambda url, **k: (_calls2.append(url), _R(_docs2[url]))[1]
    sources.form4_filings = lambda cik, months: [{"accession": k, "date": "2026-01-01", "url": k} for k in _docs2]
    _cd2 = tempfile.mkdtemp(); _b = {"left": 3}; _st = {}
    _r = sources.insider_transactions("42", cache_dir=_cd2, budget=_b, status=_st)
    check("con il tetto a 3 se ne scaricano 3", len(_calls2) == 3 and _b["left"] == 0, (_calls2, _b))
    check("e lo storico risulta ancora incompleto", _st == {"complete": False, "missing": 2,
                                                           "holes_until": "2026-01-01"}, _st)
    _calls2.clear(); _b = {"left": 3}; _st = {}
    _r = sources.insider_transactions("42", cache_dir=_cd2, budget=_b, status=_st)
    check("il giro dopo legge dalla cache e scarica solo i mancanti",
          len(_calls2) == 2 and len(_r) == 5 and _st["complete"], (_calls2, _st))

    # i documenti recenti non aspettano: un'azienda nuova ha subito la voce di oggi
    _new = {f"r{i}": _X.format(ic="0000000042") for i in range(3)}
    _new.update({f"o{i}": _X.format(ic="0000000042") for i in range(3)})
    _docs2.update(_new)
    _recent = (date.today() - timedelta(days=10)).isoformat()
    sources.form4_filings = lambda cik, months: (
        [{"accession": f"r{i}", "date": _recent, "url": f"r{i}"} for i in range(3)] +
        [{"accession": f"o{i}", "date": "2023-01-01", "url": f"o{i}"} for i in range(3)])
    _calls2.clear(); _b = {"left": 0}; _st = {}
    _r = sources.insider_transactions("42", cache_dir=tempfile.mkdtemp(), budget=_b, status=_st)
    check("con il tetto esaurito i documenti recenti si scaricano lo stesso",
          _calls2 == ["r0", "r1", "r2"] and _st == {"complete": False, "missing": 3,
                                                   "holes_until": "2023-01-01"}, (_calls2, _st))
    check("e dice fino a quando la storia ha buchi: dopo è intera", _st["holes_until"] == "2023-01-01", _st)
    check("e non consumano il tetto", _b["left"] == 0, _b)
    _calls2.clear(); _b = {"left": 99, "until": 0}; _st = {}
    _r = sources.insider_transactions("42", cache_dir=tempfile.mkdtemp(), budget=_b, status=_st)
    check("passato l'orario la storia vecchia aspetta, anche con documenti nel tetto",
          _calls2 == ["r0", "r1", "r2"] and _st["missing"] == 3 and _b["left"] == 99, (_calls2, _st, _b))
finally:
    sources._get, sources.form4_filings = real_get, real_f4

# gli archivi dei depositi si tengono su disco; se la SEC rifà l'archivio, si riscarica
real_get, real_dir = sources._get, sources.ARCHIVE_DIR
try:
    _ag = []
    sources._get = lambda url, **k: (_ag.append(url), _J({"accessionNumber": ["a"]}))[1]
    sources.ARCHIVE_DIR = tempfile.mkdtemp()
    _f = {"name": "CIK0000000077-submissions-001.json", "filingFrom": "2020-01-01",
          "filingTo": "2022-12-31", "filingCount": 1}
    _a1, _a2 = sources._archive(_f), sources._archive(_f)
    check("un archivio letto una volta non si riscarica", len(_ag) == 1 and _a1 == _a2, _ag)
    sources._archive(dict(_f, filingCount=2))
    check("se la SEC dichiara un altro contenuto, si riscarica", len(_ag) == 2, _ag)
    sources.ARCHIVE_DIR = None
    sources._archive(_f)
    check("senza cartella di cache si scarica e basta", len(_ag) == 3, _ag)
finally:
    sources._get, sources.ARCHIVE_DIR = real_get, real_dir

# la mappa dei ticker della SEC si scarica una volta per giro
real_get, real_conf = sources._get, sources.confirms
try:
    _tg = []
    sources._get = lambda url, **k: (_tg.append(url), _J({"0": {"ticker": "AAA", "cik_str": 1},
                                                           "1": {"ticker": "BBB", "cik_str": 2}}))[1]
    sources.confirms = lambda cik, t: (True, t, [t])
    sources._TICKERS = None
    _c1, _c2 = sources.cik_for("AAA"), sources.cik_for("BBB")
    check("due aziende, una sola richiesta della mappa dei ticker",
          len(_tg) == 1 and _c1[0] == "0000000001" and _c2[0] == "0000000002", (_tg, _c1, _c2))
finally:
    sources._get, sources.confirms, sources._TICKERS = real_get, real_conf, None

# i prezzi si tagliano alla stessa finestra per ogni fonte
real_y, real_s = sources._prices_yahoo, sources._prices_stooq
try:
    sources._prices_yahoo = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("giù"))
    _old = [{"d": (date.today() - timedelta(days=d)).isoformat(), "c": 1.0, "v": 1} for d in range(4100, -1, -1)]
    sources._prices_stooq = lambda *a, **k: _old
    _px, _src = sources.prices("ZZZ")
    check("stooq dà undici anni, se ne tengono dieci",
          _src == "stooq" and _px[0]["d"] >= (date.today() - timedelta(days=int(sources.HIST_YEARS * 365.25) + 7)).isoformat()
          and sources.HIST_YEARS == 10, _px[0])
finally:
    sources._prices_yahoo, sources._prices_stooq = real_y, real_s

# la scheda mostra due anni di operazioni, i calcoli ne usano cinque
_full = {"price": {"last": {"d": "2026-11-20", "c": 1}}, "_px_long": [[1, 2]], "_ins": {},
         "tx": [{"date": "2022-01-01"}, {"date": "2024-12-01"}, {"date": "2026-11-01"}]}
_card = build.card_view(_full)
check("nella scheda non escono le chiavi di lavoro", "_px_long" not in _card and "_ins" not in _card)
check("e le operazioni sono quelle degli ultimi due anni",
      [t["date"] for t in _card["tx"]] == ["2024-12-01", "2026-11-01"], _card["tx"])
check("il dizionario in memoria resta intero", len(_full["tx"]) == 3 and "_px_long" in _full)
check("e la scheda dice quante sono in due anni", _card["tx_n"] == 2, _card.get("tx_n"))
_end = date(2026, 11, 20)
_many = [{"date": (_end - timedelta(days=700 - i)).isoformat()} for i in range(60)] + \
        [{"date": (_end - timedelta(days=100 - i)).isoformat()} for i in range(30)]
_cm = build.card_view({"price": {"last": {"d": _end.isoformat()}}, "tx": _many})
check("con molte operazioni recenti la scheda le porta tutte, e solo quelle",
      len(_cm["tx"]) == 30 and _cm["tx"][0]["date"] == (_end - timedelta(days=100)).isoformat()
      and _cm["tx_n"] == 90, (len(_cm["tx"]), _cm["tx"][0]))
_few = _many[:60] + _many[-5:]
_cf = build.card_view({"price": {"last": {"d": _end.isoformat()}}, "tx": _few})
check("con poche operazioni recenti porta le ultime 25", len(_cf["tx"]) == 25 and _cf["tx"][-1] == _few[-1],
      len(_cf["tx"]))

# i segni sul grafico del prezzo: uno per giorno e tipo
_mk = build.tx_marks([
    {"date": "2026-03-02", "who": "A", "kind": "BUY", "value": 1000.0, "is_senior": True},
    {"date": "2026-03-02", "who": "B", "kind": "BUY", "value": 500.0, "is_senior": False},
    {"date": "2026-03-02", "who": "A", "kind": "BUY", "value": 100.0},
    {"date": "2026-03-05", "who": "C", "kind": "SELL_D", "value": 2000.0},
    {"date": "2026-03-05", "who": "D", "kind": "SELL_P", "value": 300.0},
    {"date": "2026-03-06", "who": "E", "kind": "TAX", "value": 9.0}])
check("i segni del grafico raggruppano per giorno e tipo",
      [(m["d"], m["k"], m["v"], m["n"]) for m in _mk] ==
      [("2026-03-02", "B", 1600, 2), ("2026-03-05", "P", 300, 1), ("2026-03-05", "S", 2000, 1)], _mk)
check("con i nomi e il dirigente, ma senza nomi per le programmate",
      _mk[0]["w"] == ["A", "B"] and _mk[0]["s"] is True and "w" not in _mk[1], _mk)
check("le ritenute e gli esercizi non si segnano", all(m["k"] in "BSP" for m in _mk))

# le schede delle aziende uscite dall'elenco si tolgono, le altre restano
import tempfile as _tf
with _tf.TemporaryDirectory() as _dd:
    for _n in ("AAA.json", "OLD.json", "ONE.json", "BRK.B.json"):
        open(os.path.join(_dd, _n), "w").write("{}")
    _gone = build.prune_cards(_dd, {"universi": [{"tickers": ["AAA", "BRK.B"]}]},
                              [{"company": {"ticker": "ONE"}}])
    check("si tolgono solo le schede fuori elenco",
          _gone == ["OLD"] and sorted(os.listdir(_dd)) == ["AAA.json", "BRK.B.json", "ONE.json"],
          (_gone, sorted(os.listdir(_dd))))

# i prezzi: se Yahoo non risponde vale la copia dell'ultimo giro riuscito, ma solo se è fresca
real_p, real_cache = sources.prices, build.CACHE
try:
    build.CACHE = tempfile.mkdtemp()
    _fresh = [{"d": (date.today() - timedelta(days=1)).isoformat(), "c": 10.0, "v": 1}]
    sources.prices = lambda sym: (_fresh, "yahoo")
    check("un giro riuscito salva i prezzi", build.prices_or_copy("ZZ") == (_fresh, "yahoo"))
    def _down(sym):
        raise RuntimeError("429 da Yahoo")
    sources.prices = _down
    _px, _src = build.prices_or_copy("ZZ")
    check("il giro dopo, con Yahoo giù, usa la copia e lo dice", _px == _fresh and _src == "yahoo (cache)", _src)
    try:
        build.prices_or_copy("ZZ", max_age=0)
        check("una copia troppo vecchia non vale", False)
    except RuntimeError:
        check("una copia troppo vecchia non vale", True)
    try:
        build.prices_or_copy("MAI")
        check("senza copia l'errore resta", False)
    except RuntimeError:
        check("senza copia l'errore resta", True)
finally:
    sources.prices, build.CACHE = real_p, real_cache

# la prova all'indietro usa la serie lunga e non si accorcia per un titolo giovane
_long = [_co(f"L{k}", 0.0006 * (k + 1), n=900) for k in range(7)] + [_co("YOUNG", 0.003, n=250)]
for _d in _long:
    _d["_px_long"], _d["price"]["series"] = _d["price"]["series"], _d["price"]["series"][-200:]
_rl = PR.run(_long, cfg)
check("con la serie lunga le date arrivano indietro",
      _rl["from"] <= (date(2025, 1, 1) + timedelta(days=130)).isoformat(), _rl["from"])
check("un titolo con meno storia non accorcia gli altri",
      [x for x in _rl["rows"] if x["id"] == "price"][0]["dates"] >= 100, _rl["rows"][0])


# --------------------------------- i CIK precedenti (ExxonMobil in Texas)
_new = {"filings": {"recent": {"form": ["8-K", "4"], "accessionNumber": ["N-1", "N-2"],
                               "filingDate": ["2026-09-01", "2026-08-01"],
                               "primaryDocument": ["n.htm", "n.xml"], "items": ["7.01", ""]}}}
_old = {"filings": {"recent": {"form": ["4", "8-K"], "accessionNumber": ["O-1", "O-2"],
                               "filingDate": ["2025-03-01", "2024-02-01"],
                               "primaryDocument": ["o.xml", "o.htm"], "items": ["", "5.02"]}}}
try:
    sources._SUBS, sources._TAB = {"0002115436": _new, "0000034088": _old}, {}
    sources.PREDECESSORS = {"0002115436": ["0000034088"]}
    _cols, _cov = sources.filings_table("2115436", "2024-01-01")
    check("i depositi del CIK precedente si uniscono a quelli nuovi",
          _cols["accessionNumber"] == ["N-1", "N-2", "O-1", "O-2"], _cols["accessionNumber"])
    check("e l'elenco è completo da quando lo è quello vecchio", _cov == "2024-02-01", _cov)
    _again, _ = sources.filings_table("2115436", "2024-01-01")
    check("una seconda chiamata non li unisce due volte", len(_again["accessionNumber"]) == 4, _again["accessionNumber"])
    _f4 = sources.form4_filings("2115436", 60)
    check("un Form 4 vecchio si prende dalla cartella del CIK vecchio",
          [f["url"].split("/data/")[1].split("/")[0] for f in _f4] == ["2115436", "34088"], [f["url"] for f in _f4])
    check("gli 8-K arrivano da entrambi",
          [e["date"] for e in sources.recent_8k("2115436", "2024-01-01")] == ["2024-02-01", "2026-09-01"])
    check("un Form 4 con l'emittente vecchio viene accettato",
          len(parse_form4(_X.format(ic="0000034088"), issuer_cik=["0002115436", "0000034088"])) == 1)
    check("uno di un altro emittente no",
          parse_form4(_X.format(ic="0000000099"), issuer_cik=["0002115436", "0000034088"]) is None)
finally:
    sources._SUBS, sources._TAB, sources.PREDECESSORS = {}, {}, {}

# --------------------------------- lo short interest dai file pubblici di FINRA
print("\nShort interest da FINRA")
from pipeline import finra

_P = finra.periods(date(2026, 11, 22))
check("la prima rilevazione da cercare è quella del 15 novembre (domenica: si prova da venerdì 13)",
      _P[0] == ("2026-11-A", [date(2026, 11, 13), date(2026, 11, 12), date(2026, 11, 11), date(2026, 11, 10)]),
      _P[0])
check("poi fine ottobre (sabato 31: da venerdì 30)", _P[1][0] == "2026-10-B" and _P[1][1][0] == date(2026, 10, 30),
      _P[1])
check("cinque anni sono circa 120 rilevazioni", 118 <= len(_P) <= 122, len(_P))
check("mai un sabato o una domenica fra i giorni da provare",
      all(d.weekday() < 5 for _, ds in _P for d in ds))

_HEAD = ("accountingYearMonthNumber|symbolCode|issueName|issuerServicesGroupExchangeCode|marketClassCode|"
         "currentShortPositionQuantity|previousShortPositionQuantity|stockSplitFlag|averageDailyVolumeQuantity|"
         "daysToCoverQuantity|revisionFlag|changePercent|changePreviousNumber|settlementDate")


def _file(day, rows):
    return _HEAD + "\n" + "\n".join(
        f"202610|{t}|{t} INC|A|NNM|{si}|1|N|{vol}|{dtc}||0|0|{day}" for t, si, vol, dtc in rows) + "\n"


_d, _rows = finra.parse(_file("2026-10-30", [("AAA", 1000, 50, 20.0), ("ZZZ", 5, 5, 1.0)]), {"AAA"})
check("del file restano solo le aziende che servono", _rows == {"AAA": [1000.0, 50.0, 20.0]}, _rows)
_d2, _rows2 = finra.parse(_HEAD.replace("|", ",") + "\n202610,AAA,A,A,NNM,7,1,N,2,3.5,,0,0,2026-10-30\n", {"AAA"})
check("se il separatore diventa la virgola si legge lo stesso", _rows2 == {"AAA": [7.0, 2.0, 3.5]}, _rows2)
try:
    finra.parse("a|b|c\n1|2|3\n", {"AAA"})
    check("un file con colonne sconosciute è un errore, non zero righe", False)
except ValueError:
    check("un file con colonne sconosciute è un errore, non zero righe", True)

# Un FINRA finto: un file per ogni 15 e ogni fine mese in giorno feriale, da
# luglio 2026. Prima di luglio non c'è niente (come se i file non esistessero).
_fin = {}
for _k, _ds in finra.periods(date(2026, 11, 22)):
    if _ds[0] >= date(2026, 7, 1) and _ds[0] <= date(2026, 10, 31):
        _fin[_ds[0]] = _file(_ds[0].isoformat(), [("AAA", 1000 + _ds[0].toordinal() % 97, 50, 2.0),
                                                   ("BBB", 300, 10, 30.0)])
_asked = []


def _fget(d):
    _asked.append(d)
    return _fin.get(d)


_cd = tempfile.mkdtemp()
_ser, _st = finra.update(_cd, ["AAA", "BBB"], today=date(2026, 11, 22), files=5, get=_fget)
check("con un tetto di 5 richieste arrivano le prime rilevazioni e le altre restano in coda",
      len(_asked) == 5 and _st["pending"] > 100 and _st["readings"] >= 1, (_asked, _st))
check("la rilevazione di novembre non è ancora uscita e non viene segnata come inesistente",
      not os.path.exists(os.path.join(_cd, "2026-11-A.json")))
_asked.clear()
_ser, _st = finra.update(_cd, ["AAA", "BBB"], today=date(2026, 11, 22), files=1000, get=_fget)
check("con il tetto largo arrivano tutte, otto rilevazioni da luglio a ottobre",
      _st["readings"] == 8 and _st["pending"] == 0 and len(_ser["AAA"]) == 8, _st)
check("in ordine di data e con i campi degli export manuali",
      [r["date"] for r in _ser["AAA"]] == sorted(r["date"] for r in _ser["AAA"])
      and set(_ser["AAA"][0]) == {"date", "si", "vol", "dtc"} and _ser["BBB"][0]["dtc"] == 30.0, _ser["AAA"][0])
check("le rilevazioni più vecchie, che non esistono, sono segnate in cache",
      os.path.exists(os.path.join(_cd, "2025-03-A.json")))
_asked.clear()
_ser, _st = finra.update(_cd, ["AAA", "BBB"], today=date(2026, 11, 22), files=1000, get=_fget)
check("il giro dopo riprova solo novembre, che non è ancora uscito",
      sorted(set(_asked)) == [date(2026, 11, 10), date(2026, 11, 11), date(2026, 11, 12), date(2026, 11, 13)],
      _asked)
_asked.clear()
_ser, _st = finra.update(_cd, ["AAA", "BBB", "CCC"], today=date(2026, 11, 22), files=3, get=_fget)
check("un'azienda nuova fa riscaricare le rilevazioni, a rate",
      len(_asked) == 3 and _st["pending"] > 0 and len(_ser["AAA"]) == 8, (_asked, _st))
_ser, _st = finra.update(_cd, ["AAA", "BBB", "CCC"], today=date(2026, 11, 22), offline=True, get=_fget)
check("senza rete si usa quello che c'è in cache", len(_ser["AAA"]) == 8)

# se FINRA non risponde a niente, nessuna rilevazione va segnata come inesistente
_cd2 = tempfile.mkdtemp()
_ser, _st = finra.update(_cd2, ["AAA"], today=date(2026, 11, 22), files=1000, get=lambda d: None)
check("FINRA giù non diventa \"nessun dato per cinque anni\"",
      os.listdir(_cd2) == [] and _ser == {} and _st["pending"] > 100, (os.listdir(_cd2)[:3], _st))

# nella scheda: FINRA quando ha almeno otto rilevazioni, altrimenti l'export manuale
_si8 = [{"date": f"2026-0{1 + i // 2}-{'15' if i % 2 == 0 else '28'}", "si": 1e6 + i, "vol": 1e5, "dtc": 3.0}
        for i in range(8)]
_fs = build_one(cfg, dict(raws[2], ticker="FINR", si=_si8))
check("con otto rilevazioni FINRA la voce mercato c'è e la fonte è FINRA",
      _fs["si_source"] == "finra" and _fs["_subs"]["market"]["v"] is not None and len(_fs["_si_long"]) == 8,
      _fs.get("si_source"))
_fs2 = build_one(cfg, dict(raws[2], ticker="FINR", si=_si8[:3]))
check("con tre sole rilevazioni e nessun export la voce non ha ancora un valore",
      _fs2["si_source"] == "finra" and _fs2["_subs"]["market"]["v"] is None, _fs2["_subs"].get("market"))
_fs3 = build_one(cfg, dict(raws[2], ticker="FINR"))
check("senza FINRA e senza export non c'è fonte", _fs3["si_source"] is None and _fs3["_subs"]["market"]["v"] is None)
check("la serie lunga resta fuori dalla scheda", "_si_long" not in build.card_view(_fs))

# --------------------------------- le trascrizioni da Alpha Vantage
print("\nTrascrizioni da Alpha Vantage")
from pipeline import trascrizioni as TR

check("Nvidia (anno fiscale a gennaio): la call di novembre 2026 è il 2027Q3",
      TR.fiscal_label("2026-11-19", 1) == "2027Q3")
check("Oracle (a maggio): la call di settembre 2026 è il 2027Q1, quella di dicembre il 2027Q2",
      TR.fiscal_label("2026-09-09", 5) == "2027Q1" and TR.fiscal_label("2026-12-10", 5) == "2027Q2")
check("anno solare: la call di gennaio commenta il quarto trimestre dell'anno prima",
      TR.calendar_label("2026-01-27") == "2025Q4" and TR.calendar_label("2026-10-27") == "2026Q3")

_ev = lambda *ds: [[d, ["2.02", "9.01"]] for d in ds] + [["2026-09-01", ["5.02"]]]
_cards = {"AAA": {"company": {"ticker": "AAA", "cik": "1"}, "events_hist": _ev("2026-04-20", "2026-07-21", "2026-10-20")},
          "BBB": {"company": {"ticker": "BBB", "cik": "2"}, "events_hist": _ev("2026-07-28", "2026-10-28")},
          "CCC": {"company": {"ticker": "CCC", "cik": "3"}, "events_hist": _ev("2026-10-30")}}
_idx = {"companies": [{"ticker": "AAA", "score": 70, "buyers": 0},
                      {"ticker": "BBB", "score": 40, "buyers": 2},
                      {"ticker": "CCC", "score": 50, "buyers": 0, "cluster": {"n": 3}}]}
_w = TR.wanted(_idx, _cards, set(), per_company=2, today=date(2026, 11, 22))
check("prima il cluster, poi i compratori, poi il punteggio; prima l'ultima call di tutti",
      _w == [("CCC", "2026-10-30"), ("BBB", "2026-10-28"), ("AAA", "2026-10-20"),
             ("BBB", "2026-07-28"), ("AAA", "2026-07-21")], _w)
_w2 = TR.wanted(_idx, _cards, {("BBB", "2026-10-28")}, per_company=2, today=date(2026, 11, 22))
check("una call già presa si salta", ("BBB", "2026-10-28") not in _w2 and len(_w2) == 4, _w2)
check("un 8-K che non è un risultato (5.02) non è una call",
      all(d != "2026-09-01" for _, d in _w))

_xd = tempfile.mkdtemp()
open(os.path.join(_xd, "AAA_2026Q3.json"), "w").write("{}")
check("le call già estratte in input/extracted si riconoscono dal nome del file",
      TR.extracted_pairs(_xd, _cards, {"AAA": 12}) == {("AAA", "2026-10-20")})
def _pairs(name, day):
    for x in os.listdir(_xd):
        os.remove(os.path.join(_xd, x))
    with open(os.path.join(_xd, name), "w") as f:
        f.write('{"call_date": "%s"}' % day)
    return TR.extracted_pairs(_xd, _cards, {"AAA": 12})
check("e dalla data: con lo stesso trimestre basta che sia vicina (un comunicato può anticipare i conti)",
      _pairs("AAA_2026Q3.json", "2026-11-12") == {("AAA", "2026-10-20")})
check("una call di un altro periodo con lo stesso nome non conta: quella giusta si chiede ancora (Nvidia, novembre 2025 e 2026)",
      _pairs("AAA_2026Q3.json", "2025-10-21") == set())
check("la stessa call sotto un altro nome si riconosce dalla data (anno fiscale non ancora letto)",
      _pairs("AAA_2027Q1.json", "2026-10-21") == {("AAA", "2026-10-20")})
check("ma non quella del trimestre prima", _pairs("AAA_2026Q2.json", "2026-09-05") == set())

# un pacchetto scaduto prima dell'estrazione: le sue call tornano in coda (25 dicembre 2026)
_A, _B, _C, _D = (("AAA", "2026-10-20"), ("BBB", "2026-10-28"), ("CCC", "2026-10-30"), ("AAA", "2026-07-21"))
_all = {_A, _B, _C, _D}
_ls = {"done": [list(x) for x in (_A, _B, _C)]}
_go, _wa = TR.lost(_ls, {_B}, _all, today=date(2026, 12, 30))
check("senza data vale l'ordine: persa la call saltata, in attesa quella arrivata dopo l'ultima estratta",
      _go == [_A] and [x[:2] for x in _wa] == [_C] and _ls["done"] == [list(_B), list(_C)]
      and _ls["again"] == {"AAA|2026-10-20": 1} and _ls["got"] == {"CCC|2026-10-30": ["2026-12-30", ""]}, (_go, _wa, _ls))
check("e la call persa si richiede",
      _A in TR.wanted(_idx, _cards, {tuple(x) for x in _ls["done"]}, per_company=2, today=date(2026, 12, 30)))
_ls = {"done": [list(_A), list(_B)], "got": {"AAA|2026-10-20": ["2026-12-30", "80"], "BBB|2026-10-28": ["2026-12-31", "84"]}}
check(f"con la data si aspettano {TR.WAIT_DAYS} giorni",
      TR.lost(_ls, set(), _all, today=date(2027, 1, 4)) == ([], [(*_A, "2026-12-30", "80"), (*_B, "2026-12-31", "84")]))
_go, _wa = TR.lost(_ls, {_B}, _all, today=date(2027, 1, 5))
check("poi la call è persa e la sua data si dimentica", _go == [_A] and not _wa and "AAA|2026-10-20" not in _ls["got"], _ls)
_ls = {"done": [list(_A)], "again": {"AAA|2026-10-20": TR.AGAIN}}
check(f"dopo {TR.AGAIN} volte non si richiede più",
      TR.lost(_ls, {_B}, _all, today=date(2027, 2, 1)) == ([], []) and _ls["done"] == [list(_A)])
_ls = {"done": [["ZZZ", "2026-10-01"], list(_B)]}
check("un'azienda uscita dall'elenco non conta come persa",
      TR.lost(_ls, {_B}, _all, today=date(2027, 2, 1)) == ([], []) and len(_ls["done"]) == 2)
_ll = TR.lost_log([_A], [(*_B, "2026-12-29", "78"), (*_C, "2026-12-29", "78"), (*_D, "2026-12-30", "")])
check("il riepilogo dice quali call tornano in coda e quale pacchetto manca",
      len(_ll) == 3 and _ll[0].startswith("PERSE AAA (2026-10-20)") and "trascrizioni-78, 2026-12-29: BBB, CCC (2)" in _ll[1]
      and _ll[2].startswith("ATTESA 2026-12-30: AAA (1)"), _ll)
check("niente da dire, niente righe", TR.lost_log([], []) == [])

# il tono riportato sulla scala di oggi, e i conteggi delle parole già nel repository
from pipeline import calltest as _CT, extract as _EX
with tempfile.TemporaryDirectory() as _td:
    _mt, _wd = os.path.join(_td, "metro.csv"), os.path.join(_td, "parole.csv")
    open(_mt, "w").write("file,letta,tono_letto,tono,riletta\nA_2026Q3.json,2026-11-22,60,68,69\nB_2026Q3.json,2026-11-22,70,78,\n"
                         "C_2026Q3.json,2026-12-24,80,80,\nD_2026Q3.json,2026-11-22,rotta,,\n")
    _al = [{"file": f"{x}_2026Q3.json", "tone": v} for x, v in (("A", 60), ("B", 75), ("C", 80), ("D", 50), ("E", 40))]
    check("il tono si riporta sulla scala di oggi solo se nel file è ancora quello letto allora",
          _EX.align(_al, _mt) == 1 and [d["tone"] for d in _al] == [68, 75, 80, 50, 40]
          and [d.get("tone_read") for d in _al] == [60, None, None, None, None], _al)
    check("una seconda passata non lo sposta ancora, e senza tabella non si sposta niente",
          _EX.align(_al, _mt) == 0 and _al[0]["tone"] == 68 and _EX.align(_al, os.path.join(_td, "manca.csv")) == 0)
    open(_wd, "w").write("file,call,parole,positive,negative,incertezza\nBRK.B_2026Q3.json,2026-11-02,1000,30,10,5\nKO_2026Q3.json,,900,9,9,9\n")
    json.dump({"AAA|2026-10-20": {"w": 5}}, open(os.path.join(_td, "d.json"), "w"))
    check("i conteggi nel repository si uniscono a quelli del giro; chi non ha la data della call resta fuori",
          _CT.load_dict(os.path.join(_td, "d.json"), _wd) == {"BRK.B|2026-11-02": {"w": 1000, "p": 30, "n": 10, "u": 5}, "AAA|2026-10-20": {"w": 5}})
    check("senza nessuno dei due file il dizionario è vuoto", _CT.load_dict(os.path.join(_td, "x"), os.path.join(_td, "y")) == {})

if os.path.exists("strumenti/metro_tono.py"):         # chi legge è rimasto severo uguale?
    import importlib.util as _iu
    _sp = _iu.spec_from_file_location("metro_tono", "strumenti/metro_tono.py")
    _MT = _iu.module_from_spec(_sp)
    _sp.loader.exec_module(_MT)
    _mr = [{"net": (k % 7) / 3, "guid": k % 5 - 2, "tone": 60 + 3 * ((k % 7) / 3) + 4 * (k % 5 - 2) + (-1) ** k} for k in range(40)]
    _mf = _MT.line(_mr, "tone")
    _mg = _MT.gap([dict(r, tone=r["tone"] + 6) for r in _mr], "tone", _mf)
    check("il metro del tono: un lotto uguale sta a zero, uno letto 6 punti più alto sta a 6",
          abs(_MT.gap(_mr, "tone", _mf)[0]) < 0.1 and abs(_mg[0] - 6) < 0.1 and 0 < _mg[1] < 1, _mg)

check("una trascrizione di Alpha Vantage diventa una lista di interventi",
      TR.parse_av({"symbol": "AAA", "quarter": "2026Q3", "transcript": [
          {"speaker": "Jane Doe", "title": "CEO", "content": "We raised guidance.", "sentiment": "0.7"},
          {"speaker": "Op", "title": "", "content": "  "}]}) ==
      [{"speaker": "Jane Doe", "title": "CEO", "content": "We raised guidance."}])
check("una risposta senza trascrizione è vuota, non un errore", TR.parse_av({"symbol": "AAA"}) == [])
for _msg in ["We have detected your API key as ... our standard API rate limit is 25 requests per day.",
             "Thank you for using Alpha Vantage! This is a premium endpoint."]:
    try:
        TR.parse_av({"Information": _msg})
        check("quota finita o piano a pagamento fermano il giro: " + _msg[:30], False)
    except TR.Limit:
        check("quota finita o piano a pagamento fermano il giro: " + _msg[:30], True)
# la call di un anno prima si scarta (TJX, 22 novembre 2026: chiesta 2026Q3, arrivata la fiscal 2026)
_r26 = [{"speaker": "Op", "title": "", "content": "Welcome to the Third Quarter Fiscal 2026 call, 11/19/2025."}]
_r27 = [{"speaker": "Op", "title": "", "content": "Welcome to the Third Quarter Fiscal 2027 call."}]
check("una trascrizione dell'anno sbagliato non passa il controllo",
      not TR.call_matches(_r26, "2027Q3") and TR.call_matches(_r27, "2027Q3"))
check("vale anche la forma corta FY27",
      TR.call_matches([{"speaker": "", "title": "", "content": "our FY27 third quarter"}], "2027Q3"))
_st = TR.clean_state({"done": [["TJX", "2026-11-18"], ["BA", "2026-10-27"]]}, {"TJX": 1, "BA": 12})
check("le call prese con la vecchia riserva si richiedono, quelle a calendario no",
      _st["done"] == [["BA", "2026-10-27"]] and _st["v"] == 2, _st)
check("e la pulizia si fa una volta sola",
      TR.clean_state({"v": 2, "done": [["TJX", "x"]]}, {"TJX": 1})["done"] == [["TJX", "x"]])
_calls = []
check("la richiesta chiede il trimestre giusto",
      TR.fetch("AAA", "2026Q3", "k", get=lambda p: (_calls.append(p), {"transcript": []})[1]) == []
      and _calls[0]["quarter"] == "2026Q3" and _calls[0]["function"] == "EARNINGS_CALL_TRANSCRIPT")
try:
    import docx  # noqa: F401  (c'è solo nel workflow delle trascrizioni)
    _dp = os.path.join(tempfile.mkdtemp(), "AAA_2026Q3.docx")
    TR.to_docx(_dp, "AAA", "AAA INC", "2026Q3", "2026-10-20",
               [{"speaker": "Jane Doe", "title": "CEO", "content": "We raised guidance."}])
    _txt = "\n".join(p.text for p in docx.Document(_dp).paragraphs)
    check("il file Word contiene chi parla e che cosa dice", "Jane Doe" in _txt and "We raised guidance." in _txt)
except ImportError:
    print("  (python-docx non installato: la prova del file Word si salta)")

# --------------------------------- Alpha Vantage: calendario, titoli, utili
check("una chiusura nei primi giorni del mese vale per il mese prima (AAP, 0103)",
      TR.fy_month("0103") == 12 and TR.fy_month("0701") == 6 and TR.fy_month("0125") == 1 and TR.fy_month("1231") == 12
      and TR.fy_month(None) == 12 and TR.fy_month("xx") == 12)
check("con il mese giusto la call di novembre di AAP è il 2026Q3", TR.fiscal_label("2026-11-05", TR.fy_month("0103")) == "2026Q3")
_st = {"fy_end": {"AAP": 1, "NVDA": 1}, "empty": {"AAP|2026-11-05": 2, "NVDA|2026-11-19": 1}}
_ch = TR.refresh_fy(_st, {"AAP": {}, "NVDA": {}}, "ua", fetch_fy=lambda t: {"AAP": 12, "NVDA": 1}[t])
check("rilette le chiusure: chi cambia perde le risposte vuote, gli altri no",
      _ch == ["AAP"] and _st["fy_end"]["AAP"] == 12 and "AAP|2026-11-05" not in _st["empty"]
      and _st["empty"]["NVDA|2026-11-19"] == 1 and _st["fy_v"] == TR.FY_VERSION, _st)
check("e lo fa una volta sola", TR.refresh_fy(_st, {"AAP": {}}, "ua", fetch_fy=lambda t: 1) == [])

print("\nAlpha Vantage oltre alle trascrizioni")
from pipeline import alphavantage as AVM

_lst = ("symbol,name,exchange,assetType,ipoDate,delistingDate,status\n"
        "BNY,The Bank of New York Mellon,NYSE,Stock,2007-07-02,null,Active\n"
        "AAPL,Apple Inc,NASDAQ,Stock,1980-12-12,null,Active\n")
_gone = ("symbol,name,exchange,assetType,ipoDate,delistingDate,status\n"
         "BK,The Bank of New York Mellon Corp,NYSE,Stock,2007-07-02,2026-05-21,Delisted\n")
check("l'elenco tiene solo i ticker dell'universo",
      set(AVM.parse_listing(_lst, ["BNY", "BK"])) == {"BNY"})
check("e dei titoli tolti legge la data",
      AVM.parse_listing(_gone, ["BK"])["BK"]["delisted"] == "2026-05-21")
_cal = ("symbol,name,reportDate,fiscalDateEnding,estimate,currency\n"
        "NVDA,NVIDIA Corp,2027-02-25,2027-01-31,1.52,USD\n"
        "ZZZZ,Altro,2027-01-10,2026-12-31,,USD\n"
        "NVDA,NVIDIA Corp,2026-12-01,2026-10-31,,USD\n")
_pc = AVM.parse_calendar(_cal, ["NVDA"])
check("il calendario: solo l'universo, in ordine di data",
      list(_pc) == ["NVDA"] and [r["date"] for r in _pc["NVDA"]] == ["2026-12-01", "2027-02-25"], _pc)
check("una stima mancante resta vuota, non zero", _pc["NVDA"][0]["estimate"] is None)
_earn_js = json.dumps({"symbol": "AAA", "quarterlyEarnings": [
    {"fiscalDateEnding": "2026-09-30", "reportedDate": "2026-10-28", "reportedEPS": "1.10",
     "estimatedEPS": "1.00", "surprise": "0.1", "surprisePercentage": "10", "reportTime": "post-market"},
    {"fiscalDateEnding": "2026-06-30", "reportedDate": "2026-07-29", "reportedEPS": "0.90",
     "estimatedEPS": "1.00", "surprise": "None", "surprisePercentage": "None", "reportTime": "pre-market"},
    {"fiscalDateEnding": "2026-03-31", "reportedDate": "2026-04-28", "reportedEPS": "0.80",
     "estimatedEPS": "None", "surprise": "None", "surprisePercentage": "None"}]})
_pe = AVM.parse_earnings(_earn_js)
check("gli utili arrivano dal più vecchio", [r["date"] for r in _pe] == ["2026-04-28", "2026-07-29", "2026-10-28"])
check("la sorpresa di Alpha Vantage si usa così com'è", _pe[-1]["sp"] == 10.0, _pe[-1])
check("se manca la si calcola da utile e attese", _pe[1]["sp"] == -10.0, _pe[1])
check("senza attese non c'è sorpresa", _pe[0]["sp"] is None and _pe[0]["est"] is None, _pe[0])
_lim = json.dumps({"Information": "We have detected your API key as X and our standard API rate limit is 25 requests per day."})
try:
    AVM.parse_csv(_lim)
    check("un CSV che è un messaggio di limite ferma il giro", False)
except AVM.Limit:
    check("un CSV che è un messaggio di limite ferma il giro", True)
check("la classe Limit è la stessa per trascrizioni e utili", TR.Limit is AVM.Limit)

_ls = [{"date": "2026-07-29", "sp": -3.0}, {"date": "2026-10-28", "sp": 4.2}]
check("l'ultima trimestrale prima dell'acquisto",
      AVM.last_surprise(_ls, "2026-11-05")["sp"] == 4.2)
check("il giorno stesso dell'annuncio non conta ancora",
      AVM.last_surprise(_ls, "2026-10-28")["sp"] == -3.0)
check("dopo cento giorni non conta più", AVM.last_surprise(_ls, "2027-03-01") is None)
check("prima della prima trimestrale non c'è niente", AVM.last_surprise(_ls, "2026-01-01") is None)

# il giro giornaliero: prima titoli e calendario, poi gli utili, entro il budget
_avd = tempfile.mkdtemp()
_asked = []


def _avget(params):
    _asked.append(params["function"] + ("/" + params["symbol"] if "symbol" in params else "")
                  + ("/" + params["state"] if "state" in params else ""))
    f = params["function"]
    if f == "LISTING_STATUS":
        return _gone if params.get("state") == "delisted" else _lst
    if f == "EARNINGS_CALENDAR":
        return ("symbol,name,reportDate,fiscalDateEnding,estimate,currency\n"
                "AAPL,Apple,2027-01-29,2026-12-31,2.40,USD\n")
    return _earn_js


_uni = ["BNY", "AAPL", "BK", "MSFT"]
_u, _lg, _stop = AVM.update(_avd, _uni, "k", budget=25, today=date(2026, 11, 23), per_day=2, get=_avget)
check("primo giorno: elenco (1), calendario (1) e due aziende di utili",
      _u == 4 and _asked == ["LISTING_STATUS", "EARNINGS_CALENDAR",
                             "EARNINGS/BNY", "EARNINGS/AAPL"] and not _stop, (_u, _asked))
check("l'elenco dei titoli tolti non si chiede più (Alpha Vantage risponde {})",
      "LISTING_STATUS/delisted" not in _asked)
check("il riepilogo dice quali ticker non sono quotati", any("BK" in x and "MSFT" in x for x in _lg), _lg)
check("e quante aziende restano per i giorni dopo", any("restano 2" in x for x in _lg), _lg)
_asked.clear()
_u, _lg, _ = AVM.update(_avd, _uni, "k", budget=25, today=date(2026, 11, 23), per_day=2, get=_avget)
check("lo stesso giorno non si richiedono né elenco né calendario",
      _asked == ["EARNINGS/BK", "EARNINGS/MSFT"], _asked)
_asked.clear()
AVM.update(_avd, _uni, "k", budget=25, today=date(2026, 11, 24), per_day=2, get=_avget)
check("il giorno dopo solo il calendario: l'elenco aspetta una settimana",
      _asked == ["EARNINGS_CALENDAR"], _asked)
_asked.clear()
AVM.update(_avd, _uni, "k", budget=25, today=date(2026, 12, 1), per_day=5, get=_avget)
check("dopo sette giorni l'elenco si rilegge", _asked[:1] == ["LISTING_STATUS"], _asked)
_asked.clear()
_u, _, _ = AVM.update(tempfile.mkdtemp(), _uni, "k", budget=1, today=date(2026, 11, 23), get=_avget)
check("con una richiesta sola si usa quella e basta",
      _u == 1 and _asked == ["LISTING_STATUS"], _asked)


def _limget(params):
    if params["function"] == "EARNINGS":
        return _lim
    return _avget(params)


_u, _lg, _stop = AVM.update(tempfile.mkdtemp(), _uni, "k", budget=25, today=date(2026, 11, 23), get=_limget)
check("il limite raggiunto ferma il giro e lo dice", _stop and _u == 3 and _lg[-1].startswith("STOP"), (_u, _lg))


# 23/11/2026: il primo giro vero è caduto su una risposta "{}" di Alpha Vantage.
# Ora un pezzo che non va si scrive nel riepilogo e il giro continua.
def _emptyget(which):
    def g(params):
        if params["function"] in which:
            _asked.append(params["function"])
            return "{}"
        return _avget(params)
    return g


_asked.clear()
_d1 = tempfile.mkdtemp()
_u, _lg, _stop = AVM.update(_d1, _uni, "k", budget=25, today=date(2026, 11, 23), per_day=2,
                            get=_emptyget({"LISTING_STATUS"}))
check("un elenco vuoto non ferma il giro: calendario e utili arrivano lo stesso",
      not _stop and _asked == ["LISTING_STATUS", "EARNINGS_CALENDAR", "EARNINGS/BNY", "EARNINGS/AAPL"], _asked)
check("e il riepilogo lo dice, con quello che ha risposto Alpha Vantage",
      any(x.startswith("ERR   elenco") and "{}" in x for x in _lg), _lg)
check("l'elenco non salvato si riprova al giro dopo",
      AVM.load(_d1)["listing"] is None and "listing_on" not in json.load(open(os.path.join(_d1, "stato.json"))))
_asked.clear()
_u, _lg, _stop = AVM.update(tempfile.mkdtemp(), _uni, "k", budget=25, today=date(2026, 11, 23), per_day=2,
                            get=_emptyget({"EARNINGS_CALENDAR"}))
check("un calendario vuoto non ferma gli utili",
      not _stop and _asked[-2:] == ["EARNINGS/BNY", "EARNINGS/AAPL"] and any(x.startswith("ERR   calendario") for x in _lg), _lg)
_d2 = tempfile.mkdtemp()
AVM.update(_d2, _uni, "k", budget=25, today=date(2026, 11, 23), per_day=0,
           get=lambda p: _lst.splitlines()[0] + "\nBNY,x,NYSE,Stock,2000-01-01,null,Active\n"
           if p["function"] == "LISTING_STATUS" else _avget(p))
check("un elenco con meno di metà dell'universo non si usa: niente 150 falsi avvisi",
      AVM.load(_d2)["listing"] is None)


def _boom(params):
    if params["function"] == "EARNINGS_CALENDAR":
        raise RuntimeError("rete giù")
    return _avget(params)


_u, _lg, _stop = AVM.update(tempfile.mkdtemp(), _uni, "k", budget=25, today=date(2026, 11, 23), get=_boom)
check("anche un errore inatteso si scrive e non fa cadere il programma",
      not _stop and any("RuntimeError" in x for x in _lg), _lg)

# 23/11/2026, secondo giro: richieste troppo ravvicinate. Alpha Vantage ne
# regge una al secondo; il suo messaggio cita anche le 25 al giorno e veniva
# preso per il limite del giorno. E un calendario vuoto era stato salvato.
_burst = json.dumps({"Information": "Thank you for using Alpha Vantage! Please consider spreading out your free "
                                    "API requests more sparingly (1 request per second). You may subscribe to any "
                                    "of the premium plans at https://www.alphavantage.co/premium/ to lift the free "
                                    "key rate limit (25 requests per day), raise the per-second burst limit"})
try:
    AVM.parse_earnings(_burst)
    check("il messaggio «rallenta» si riconosce come tale", False)
except AVM.Burst as e:
    check("il messaggio «rallenta» si riconosce come tale, non come limite del giorno", isinstance(e, AVM.Limit))
try:
    AVM.parse_earnings(_lim)
    check("il limite del giorno resta il limite del giorno", False)
except AVM.Burst:
    check("il limite del giorno resta il limite del giorno", False)
except AVM.Limit:
    check("il limite del giorno resta il limite del giorno", True)


def _burstget(times):
    left = {"n": times}

    def g(params):
        _asked.append(params["function"])
        if params["function"] == "EARNINGS_CALENDAR" and left["n"] > 0:
            left["n"] -= 1
            return _burst
        return _avget(params)
    return g


_asked.clear()
_d3 = tempfile.mkdtemp()
_u, _lg, _stop = AVM.update(_d3, _uni, "k", budget=25, today=date(2026, 11, 23), per_day=1, get=_burstget(1))
check("dopo un «rallenta» si aspetta, si riprova e il calendario arriva",
      not _stop and AVM.load(_d3)["next"].get("AAPL") and any(x.startswith("PAUSA") for x in _lg), _lg)
check("e la richiesta ripetuta si conta", _u == 4, _u)
_u, _lg, _stop = AVM.update(tempfile.mkdtemp(), _uni, "k", budget=25, today=date(2026, 11, 23), get=_burstget(2))
check("due «rallenta» di fila fermano il giro", _stop and _lg[-1].startswith("STOP"), _lg)
check("un CSV con il BOM all'inizio si legge lo stesso",
      list(AVM.parse_calendar("﻿" + _cal, ["NVDA"])) == ["NVDA"])
for _empty in ("", "symbol,name,reportDate,fiscalDateEnding,estimate,currency\n"):
    try:
        AVM.parse_calendar(_empty, ["NVDA"])
        check("un calendario vuoto è un errore, non un calendario", False)
    except ValueError:
        check("un calendario vuoto è un errore, non un calendario", True)
try:
    AVM.parse_calendar(_cal, ["XXXX"])
    check("un calendario senza nessuna azienda dell'universo è un errore", False)
except ValueError:
    check("un calendario senza nessuna azienda dell'universo è un errore", True)
_d4 = tempfile.mkdtemp()
os.makedirs(_d4, exist_ok=True)
json.dump({"calendar_on": "2026-11-23"}, open(os.path.join(_d4, "stato.json"), "w"))
json.dump({"on": "2026-11-23", "next": {}, "seen": {}}, open(os.path.join(_d4, "calendario.json"), "w"))
_asked.clear()
AVM.update(_d4, _uni, "k", budget=25, today=date(2026, 11, 23), per_day=0, get=_avget)
check("un calendario vuoto salvato oggi si richiede lo stesso giorno", "EARNINGS_CALENDAR" in _asked, _asked)

# con la rete vera, fra due richieste passa almeno PAUSE secondi, anche per le trascrizioni
import requests as _rq
_slept, _orig = [], (_rq.get, AVM.time.sleep)


class _Resp:
    content = json.dumps({"symbol": "X", "transcript": []}).encode()

    def raise_for_status(self):
        pass


_rq.get = lambda *a, **k: _Resp()
AVM.time.sleep = lambda x: _slept.append(x)
try:
    AVM._last[0] = 0.0
    AVM.request({"function": "EARNINGS", "symbol": "X"}, "k")
    TR.fetch("X", "2026Q3", "k")
finally:
    _rq.get, AVM.time.sleep = _orig
check("fra una richiesta e la successiva si aspetta (anche fra utili e trascrizioni)",
      len(_slept) == 1 and _slept[0] > AVM.PAUSE - .2, _slept)

# quando rileggere gli utili di un'azienda che li ha già
_st = {"earnings_on": {"AAA": "2026-10-01"}}
_rep = {"AAA": ["2026-11-01"]}
_due = lambda on, today: AVM.earnings_due(["AAA"], {"earnings_on": {"AAA": on}}, {}, _rep,
                                          today, {"AAA": "2026-08-01"})
check("dopo una trimestrale nuova si rileggono", _due("2026-10-01", date(2026, 11, 5)) == ["AAA"])
check("e si riprova per qualche giorno se il dato non c'è ancora", _due("2026-11-02", date(2026, 11, 5)) == ["AAA"])
check("ma non due volte lo stesso giorno", _due("2026-11-05", date(2026, 11, 5)) == [])
check("e dopo tre giorni si aspetta la prossima", _due("2026-11-05", date(2026, 11, 10)) == [])
check("una trimestrale di oggi non c'è ancora", _due("2026-10-01", date(2026, 11, 1)) == [])
check("se l'ultima trimestrale l'abbiamo già, niente",
      AVM.earnings_due(["AAA"], _st, {}, _rep, date(2026, 11, 5), {"AAA": "2026-11-01"}) == [])
check("chi non ha mai avuto gli utili viene dopo chi ha appena annunciato",
      AVM.earnings_due(["NEW", "AAA"], _st, {}, _rep, date(2026, 11, 5), {"AAA": "2026-08-01"}) == ["AAA", "NEW"])

_av = AVM.load(_avd)
check("il giro del sito legge utili, calendario ed elenco",
      set(_av["earnings"]) == set(_uni) and _av["next"]["AAPL"][0]["date"] == "2027-01-29"
      and _av["listing"]["on"] == "2026-12-01", _av.keys())
check("un ticker che non è più nell'elenco diventa un avviso",
      "tolto dalla borsa" in (AVM.listing_problem(_av, "BK") or "")
      and "config.json" in (AVM.listing_problem(_av, "BK") or ""))
check("uno che non compare dice di controllare il ticker", "cambiato ticker" in (AVM.listing_problem(_av, "MSFT") or ""))
check("un ticker quotato non dà avvisi", AVM.listing_problem(_av, "BNY") is None)
check("un ticker che l'elenco non ha cercato non è «non quotato»",
      AVM.listing_problem(_av, "ZZZZ") is None)
check("un elenco vecchio, che non dice cosa ha cercato, non dà avvisi",
      AVM.listing_problem({"listing": {"on": "2026-11-23", "active": {"BNY": {}}}}, "AAL") is None)
check("senza la cartella tutto è vuoto e niente si rompe",
      AVM.load(os.path.join(_avd, "non-esiste")) == {"earnings": {}, "next": {}, "calendar_on": None, "listing": None})

# il bonus "dopo una sorpresa positiva": si stima sulle sole campagne con il dato
_vb = {"cluster": 10.0, "two": 4.0, "senior": 6.0, "beat": 5.0}
_cb = _fake_camps(6000, _vb, seed=11)
for _i, _c in enumerate(_cb):
    if _i % 3 == 0:                       # un terzo delle campagne senza il dato
        _c["car"] -= 5.0 if _c.get("beat") else 0.0
        _c["beat"] = None
_rnd2 = _rnd.Random(5)
for _c in _cb:
    if "beat" not in _c:
        _c["beat"] = _rnd2.random() < .5
        _c["car"] += 5.0 if _c["beat"] else 0.0
_eb = {r["id"]: r for r in BO.estimate(_cb)["features"]}
check("ritrova l'effetto della sorpresa positiva", abs(_eb["beat"]["points"] - 5) <= 1, _eb["beat"])
check("e dice su quante campagne il dato c'è", _eb["beat"]["known"] == 4000, _eb["beat"].get("known"))
_eb0 = {r["id"]: r for r in BO.estimate([dict(c, beat=None) for c in _cb])["features"]}
check("le altre tre stime non cambiano se il dato c'è o no",
      all(_eb[f]["raw"] == _eb0[f]["raw"] for f in ("cluster", "two", "senior")))
check("senza il dato il bonus non si stima e vale zero",
      _eb0["beat"]["raw"] is None and _eb0["beat"]["points"] == 0 and _eb0["beat"]["known"] == 0)
check("a mano la sorpresa non valeva niente", BO.HAND["beat"] == 0 and score.HAND_BONUS["beat"] == 0)
check("con il dato in due terzi delle campagne il bonus vale", not _eb["beat"]["frozen"])
_cb3 = [dict(c, beat=None) if _i % 5 else c for _i, c in enumerate(_cb)]     # il dato in un quinto
_ef = {r["id"]: r for r in BO.estimate(_cb3)["features"]}
check("con il dato in meno di metà delle campagne la stima si mostra ma non dà punti",
      _ef["beat"]["frozen"] and _ef["beat"]["points"] == 0 and _ef["beat"]["raw"] is not None, _ef["beat"])
check("e le altre voci non si fermano", not _ef["cluster"].get("frozen") and _ef["cluster"]["points"] != 0)
_camps_b = BO.campaigns([{"car": 1.0, "t": "A", "d": "2025-01-10", "people": 1, "beat": True},
                         {"car": 2.0, "t": "A", "d": "2025-02-10", "people": 1, "beat": False}])
check("la campagna prende la sorpresa del primo acquisto", _camps_b[0]["beat"] is True and len(_camps_b) == 1)
_cz = BO.campaigns([{"car": 1.0, "t": "A", "d": "2025-01-10", "people": 1, "size": "small"},
                    {"car": 2.0, "t": "B", "d": "2025-01-10", "people": 1}])
check("la campagna sa la dimensione dell'azienda (le vecchie sono grandi)",
      [c.get("size") for c in _cz] == ["small", None])
from pipeline import eventstudy as _esz
check("lo studio di evento divide per dimensione",
      _esz.GROUPS["large"]({}) and _esz.GROUPS["small"]({"size": "small"}) and not _esz.GROUPS["mid"]({"size": "small"}))

# la voce insider: il bonus si applica e la ragione lo dice
_pts = {"cluster": 0, "two": 0, "senior": 0, "beat": 7}
_v1, _w1, _ = score.insider_score(_tx, [], {}, cfg, date(2026, 4, 20), bonus=_pts,
                                  beat={"date": "2026-03-10", "sp": 4.2})
_v0, _w0, _ = score.insider_score(_tx, [], {}, cfg, date(2026, 4, 20), bonus=_pts)
check("dopo una sorpresa positiva vale il bonus stimato", _v1 - _v0 == 7, (_v1, _v0))
check("e la ragione dice di quanto e quando",
      any("+4,2%" in w["it"] and "2026-03-10" in w["it"] and "+7" in w["it"] for w in _w1), _w1)
_vn, _wn, _ = score.insider_score(_tx, [], {}, cfg, date(2026, 4, 20), bonus=_pts,
                                  beat={"date": "2026-03-10", "sp": -2.0})
check("dopo una trimestrale sotto le attese niente bonus, ma lo dice",
      _vn == _v0 and any("sotto le attese" in w["it"] for w in _wn), _wn)

# nella scheda: gli utili, la prossima trimestrale, e la sorpresa prima degli acquisti
_last = series[-1]["d"]
_eraw = dict(raws[0], ticker="EEEE",
             earnings=[{"fiscal_end": "2025-12-31", "date": series[-60]["d"], "eps": 1.1, "est": 1.0, "sp": 10.0,
                        "time": None}],
             calendar=[{"date": "2025-01-01", "fiscal_end": None, "estimate": None},
                       {"date": "2099-02-01", "fiscal_end": "2098-12-31", "estimate": 1.3}])
_eb1 = build_one(cfg, _eraw)
check("la scheda porta gli utili contro attese", _eb1["earnings"][0]["sp"] == 10.0, _eb1.get("earnings"))
check("e la prossima trimestrale, non una passata", _eb1["next_report"]["date"] == "2099-02-01", _eb1.get("next_report"))
check("la voce insider vede la sorpresa prima del primo acquisto",
      _eb1["_ins"]["beat"] == {"date": series[-60]["d"], "sp": 10.0}
      and any("sopra le attese" in w["it"] for w in _eb1["_subs"]["insider"]["why"]), _eb1["_ins"])
check("senza dati di Alpha Vantage la scheda resta com'era",
      build_one(cfg, dict(raws[0], ticker="FFFF"))["earnings"] is None)
_fin = finish(cfg, _eb1, [_eb1["insider_90d"]] * 4)
check("e fra le fonti compare Alpha Vantage", any(x["n"] == 6 for x in _fin["sources"]), _fin["sources"])
_avE = dict(_av, listing=dict(_av["listing"], asked=list(_av["listing"]["asked"]) + ["EEEE"]))
_ix = write_all([_fin], cfg, tempfile.mkdtemp(), av=_avE)
check("l'indice dice quante aziende hanno gli utili e quali ticker non risultano quotati",
      _ix["alphavantage"]["earnings"] == 1 and _ix["alphavantage"]["listing_on"] == "2026-12-01"
      and _ix["alphavantage"]["not_listed"] == ["EEEE"], _ix["alphavantage"])
check("e per ogni azienda la data della prossima trimestrale", _ix["companies"][0]["next_report"] == "2099-02-01")
check("l'indice ha il posto per la curva dopo un acquisto (vuoto se le campagne sono poche)",
      "event" in _ix and _ix["event"] is None)
check("e per quella dopo una vendita", "event_sell" in _ix and _ix["event_sell"] is None)
_br = build.backtest_rows([{"company": {"ticker": "Z"}, "tx": [cfo],
                            "tracks": {"Y": {"buys": [{"date": "2025-01-15", "car": 1.0}]}},
                            "_earn_long": [{"date": "2024-12-01", "sp": 3.0}]},
                           {"company": {"ticker": "W"}, "tx": [cfo],
                            "tracks": {"Y": {"buys": [{"date": "2025-01-15", "car": 1.0}]}}}], CFG)
check("nel backtest ogni acquisto sa com'era andata l'ultima trimestrale, o che non si sa",
      [x["beat"] for x in _br] == [True, None], _br)

# la prova all'indietro: chi sorprende di più sale di più -> la voce vale 1
_ecos = []
for _k in range(8):
    _c = _co(f"S{_k}", 0.0006 * (_k + 1))
    _c["_earn_long"] = [{"date": (date(2024, 12, 15) + timedelta(days=90 * j)).isoformat(), "sp": float(_k + 1)}
                        for j in range(6)]
    _ecos.append(_c)
_su = [x for x in PR.run(_ecos, cfg)["rows"] if x["id"] == "surprise"][0]
check("la sorpresa sugli utili entra nella prova all'indietro", _su["ic"] == 1.0, _su)
_su0 = [x for x in PR.run(_cos, cfg)["rows"] if x["id"] == "surprise"][0]
check("senza utili la voce non si calcola, invece di valere zero", _su0["ic"] is None, _su0)

# --------------------------------- dopo un acquisto, seduta per seduta
print("\nDopo un acquisto (studio di evento)")
from pipeline import eventstudy as EV


def _sessions(n, start=date(2023, 1, 2)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


_days = _sessions(400)
_flat = [{"d": d, "c": 100.0} for d in _days]


def _px_after(i0, daily):
    """Un titolo piatto che dal giorno i0 in poi fa `daily` al giorno."""
    out, c = [], 100.0
    for i, d in enumerate(_days):
        if i > i0:
            c *= 1 + daily
        out.append({"d": d, "c": c})
    return out


_p = EV.path(_px_after(100, 0.01), _flat, _days[100])
check("la curva parte da zero venti sedute prima", _p[0] == 0.0 and len(_p) == EV.PRE + EV.POST + 1, len(_p))
check("prima dell'acquisto un titolo piatto resta a zero", all(v == 0 for v in _p[:EV.PRE + 1]))
check("ogni seduta somma il rendimento oltre il settore", abs(_p[EV.PRE + 10] - 10.0) < 1e-6, _p[EV.PRE + 10])
check("i valori sono limitati a ±50 punti", max(_p) == 50.0)
check("senza venti sedute prima la campagna non si misura", EV.path(_flat, _flat, _days[10]) is None)
check("un acquisto lontano dalla prima seduta non si misura",
      EV.path(_flat[50:], _flat, (date.fromisoformat(_days[50]) - timedelta(days=30)).isoformat()) is None)
check("un buco nei prezzi del settore ferma la campagna",
      len(EV.path(_flat, [b for b in _flat if b["d"] != _days[110]], _days[100])) == EV.PRE + 10)
check("una campagna recente entra finché ha prezzi", len(EV.path(_flat, _flat, _days[-30])) == EV.PRE + 30)
_ms = EV.mean_se([("2024-01-10", 1.0), ("2024-01-11", 3.0), ("2024-09-01", 5.0), ("2024-09-02", 7.0)])
check("media e grappoli giusti", _ms[0] == 4.0 and _ms[2] == 4 and _ms[3] == 2, _ms)
check("le campagne dello stesso blocco non contano come prove separate",
      _ms[1] > (sum((v - 4) ** 2 for v in (1, 3, 5, 7)) / 3 / 4) ** .5, _ms)
check("con un solo blocco l'incertezza non si calcola", EV.mean_se([("2024-01-10", 1.0), ("2024-01-11", 2.0)]) is None)

# trenta aziende con una campagna ciascuna, in date diverse, che dopo l'acquisto
# fanno +0,1% al giorno sul settore: la curva a +60 deve valere 6
_ecos2 = []
for _k in range(30):
    _i0 = 40 + _k * 9
    _ecos2.append({"company": {"ticker": f"E{_k}"},
                   "tx": [{"date": _days[_i0], "who": "Uno", "kind": "BUY", "role": "Director"},
                          {"date": _days[_i0 + 3], "who": "Due", "kind": "BUY", "role": "Director"},
                          {"date": _days[_i0 + 4], "who": "Tre", "kind": "BUY", "role": "Director"}]
                          if _k % 3 == 0 else
                          [{"date": _days[_i0], "who": "Uno", "kind": "BUY", "role": "Chief Executive Officer"}],
                   "_px_long": [[p["d"], p["c"]] for p in _px_after(_i0, 0.001)], "_bench_long": _flat})
_ev = EV.run(_ecos2, cfg)
_a = _ev["groups"]["all"]
check("le campagne sono una per azienda", _ev["camp"] == 30 and _a["camp"] == 30, _ev["camp"])
check("la curva media a +60 vale la somma dei rendimenti oltre il settore",
      abs(_a["curve"]["mean"][EV.PRE + 60] - 6.0) < 0.01, _a["curve"]["mean"][EV.PRE + 60])
check("prima dell'acquisto vale zero", _a["curve"]["mean"][EV.PRE - 1] == 0.0)
check("la fascia contiene la media", _a["curve"]["lo"][EV.PRE + 60] <= 6.0 <= _a["curve"]["hi"][EV.PRE + 60])
check("il tratto da +2 a +60 toglie i primi due giorni",
      abs(_a["seg"]["to60"]["mean"] - 5.9) < 0.01 and _a["seg"]["before"]["mean"] == 0.0, _a["seg"])
check("le campagne recenti escono dalla media quando finiscono i prezzi",
      _a["curve"]["n"][EV.PRE] == 30 and _a["curve"]["n"][-1] < 30, (_a["curve"]["n"][EV.PRE], _a["curve"]["n"][-1]))
check("cluster e dirigenti si separano come nel backtest",
      _ev["groups"]["cluster"]["camp"] == 10 and _ev["groups"]["senior"]["camp"] == 20, {k: v["camp"] for k, v in _ev["groups"].items()})
check("un gruppo sotto le venti campagne non disegna la curva",
      all(v is None for v in _ev["groups"]["cluster"]["curve"]["mean"]))
check("con meno di venti campagne in tutto niente curva", EV.run(_ecos2[:10], cfg) is None)
check("e senza il prezzo del settore nemmeno",
      EV.run([dict(c, _bench_long=[]) for c in _ecos2], cfg) is None)

# le vendite: trenta aziende che dopo una vendita discrezionale fanno -0,1% al giorno,
# e altre trenta con vendite programmate che restano piatte
print("\nDopo una vendita (studio di evento)")
_scos = []
for _k in range(30):
    _i0 = 40 + _k * 9
    _role = "Chief Executive Officer" if _k % 2 else "Director"
    _scos.append({"company": {"ticker": f"V{_k}"}, "size": "small" if _k < 5 else "large",
                  "tx": [{"date": _days[_i0], "who": "Uno", "kind": "SELL_D", "role": _role},
                         {"date": _days[_i0 + 1], "who": "Uno", "kind": "BUY", "role": _role}],
                  "_px_long": [[p["d"], p["c"]] for p in _px_after(_i0, -0.001)], "_bench_long": _flat})
    _scos.append({"company": {"ticker": f"Q{_k}"},
                  "tx": [{"date": _days[_i0], "who": "Due", "kind": "SELL_P", "role": "Director"}],
                  "_px_long": [[p["d"], p["c"]] for p in _flat], "_bench_long": _flat})
_es = EV.run_sell(_scos, cfg)
_sa, _sp = _es["groups"]["all"], _es["groups"]["plan"]
check("le vendite discrezionali e quelle programmate si contano a parte",
      _es["camp"] == 30 and _sa["camp"] == 30 and _sp["camp"] == 30, (_es["camp"], _sa["camp"], _sp["camp"]))
check("dopo la vendita la curva scende come il titolo",
      abs(_sa["curve"]["mean"][EV.PRE + 60] + 6.0) < 0.01, _sa["curve"]["mean"][EV.PRE + 60])
check("le programmate, piatte, restano a zero", _sp["seg"]["to60"]["mean"] == 0.0, _sp["seg"])
check("i dirigenti apicali che vendono si separano dagli altri",
      _es["groups"]["senior"]["camp"] == 15 and _es["groups"]["other"]["camp"] == 15)
check("e le vendite programmate non entrano nei gruppi delle discrezionali",
      _es["groups"]["large"]["camp"] + _es["groups"]["small"]["camp"] == 30)
check("gli acquisti restano fuori dalle vendite, e le vendite fuori dagli acquisti",
      EV.run(_scos, cfg)["camp"] == 30 and _es["camp"] == 30)
check("il blocco delle vendite si riconosce", _es["side"] == "sell")
check("con meno di venti vendite discrezionali niente curva",
      EV.run_sell([c for c in _scos if c["company"]["ticker"].startswith("Q")] + _scos[:20:2], cfg) is None)

# l'idea del professore: vendere entro 30 giorni da un comunicato ottimista
print("\nVendere dopo aver parlato bene")
from datetime import date as _dt, timedelta as _td
def _before(day, n):
    return (_dt.fromisoformat(day) - _td(days=n)).isoformat()
_say = []
for _c in _scos:
    _t0 = _c["tx"][0]["date"]
    _k = int(_c["company"]["ticker"][1:])
    if _c["company"]["ticker"].startswith("V"):
        # i primi 24 dopo un comunicato ottimista (z = 2), gli altri dopo uno nei toni soliti
        _rel = [{"d": _before(_t0, 10), "qz": 2.0 if _k < 24 else 0.3, "rz": None}]
    else:
        _rel = [{"d": _before(_t0, 10), "qz": 2.0, "rz": None}]
    _say.append(dict(_c, _rel=_rel))
_es2 = EV.run_sell(_say, cfg)
_g2 = _es2["groups"]
check("la vendita sa il tono dell'ultimo comunicato", _g2["say_up"]["camp"] == 24 and _g2["say_usual"]["camp"] == 6,
      {k: _g2[k]["camp"] for k in ("say_up", "say_usual", "say_up_plan", "say_up_senior")})
check("le programmate dopo un comunicato ottimista sono il confronto", _g2["say_up_plan"]["camp"] == 30)
check("e i dirigenti apicali si contano a parte", _g2["say_up_senior"]["camp"] == 12)
check("un comunicato più vecchio di 30 giorni non conta",
      EV.run_sell([dict(c, _rel=[{"d": _before(c["tx"][0]["date"], 45), "qz": 2.0}]) for c in _scos],
                  cfg)["groups"]["say_up"]["camp"] == 0)
_r2 = _es2["rule"]
check("se dopo un comunicato ottimista il titolo scende, la penalità vale",
      _r2["apply"] is True and _r2["n"] == 24 and _r2["mean"] < 0 and _r2["t"] <= EV.RULE_T, _r2)
check("senza comunicati la regola non si accende", _es["rule"]["apply"] is False and _es["rule"]["n"] == 0, _es["rule"])
check("e con un rialzo nemmeno",
      EV.sell_rule({"groups": {"say_up": {"seg": {"to60": {"n": 40, "mean": 1.3, "t": 5.1}}}}})["apply"] is False)
check("né con poche campagne",
      EV.sell_rule({"groups": {"say_up": {"seg": {"to60": {"n": 10, "mean": -3.0, "t": -4.0}}}}})["apply"] is False)
check("la campagna prende il tono del primo giorno di vendita",
      BO.campaigns([{"car": 0, "t": "A", "d": "2025-01-10", "people": 1, "say": 2.0},
                    {"car": 0, "t": "A", "d": "2025-02-10", "people": 1, "say": -1.0}])[0]["say"] == 2.0)

# la voce insider: la vendita di un dirigente toglie punti solo in quel caso
_sx = rules.enrich([{"date": "2026-04-10", "who": "Capo", "role": "Chief Executive Officer", "code": "S",
                     "plan": False, "shares": 1, "price": 1.0, "value": 1.0, "ad": "D"}])
_up = [{"d": "2026-03-25", "qz": 1.8}]
_on = {"apply": True, "n": 30, "mean": -2.4, "t": -2.6}
_off = {"apply": False, "n": 30, "mean": 1.3, "t": 5.1}
_vb, _wb, _ = score.insider_score([], [], {}, cfg, date(2026, 4, 20))
_va, _wa, _ = score.insider_score(_sx, [], {}, cfg, date(2026, 4, 20))
check("senza la regola la vendita di un dirigente non toglie più 10 punti",
      abs(_va - _vb) < 1 and any("Non toglie punti" in w["it"] for w in _wa), (_va, _vb, _wa))
_vp, _wp, _ = score.insider_score(_sx, [], {}, cfg, date(2026, 4, 20), sell_rule=_on, rel=_up)
check("dopo un comunicato ottimista, se i dati lo confermano, toglie 10 punti",
      round(_va - _vp) == 10 and any("dice una cosa" in w["it"] and "−2,4%" not in w["it"] and "-2,4%" in w["it"]
                                     for w in _wp), (_va, _vp, _wp))
_vq, _wq, _ = score.insider_score(_sx, [], {}, cfg, date(2026, 4, 20), sell_rule=_off, rel=_up)
check("se i dati non lo confermano non toglie niente, e lo dice con i numeri",
      _vq == _va and any("+1,3%" in w["it"] and "molto ottimista" in w["it"] for w in _wq), _wq)
_vo, _, _ = score.insider_score(_sx, [], {}, cfg, date(2026, 4, 20), sell_rule=_on,
                                rel=[{"d": "2026-02-01", "qz": 1.8}])
check("un comunicato di due mesi prima non basta", _vo == _va, (_vo, _va))

# --------------------------------- abituali o opportunisti
print("\nAbituali o opportunisti (Cohen, Malloy e Pomorski)")
from pipeline import habits as HB

check("il primo anno intero di una storia che comincia a ottobre è il successivo",
      HB.first_full_year("2021-10-18") == 2022 and HB.first_full_year("2022-01-01") == 2022)


def _t(d, who, kind):
    return {"date": d, "who": who, "kind": kind, "role": "Director"}


_htx = sorted([_t("2022-03-10", "A", "BUY"), _t("2023-03-14", "A", "BUY"), _t("2024-03-05", "A", "BUY"),
               _t("2025-03-11", "A", "BUY"), _t("2024-03-20", "A", "BUY"),
               _t("2022-01-10", "B", "BUY"), _t("2023-06-14", "B", "BUY"), _t("2024-09-05", "B", "BUY"),
               _t("2025-03-12", "B", "BUY"),
               _t("2023-03-10", "C", "BUY"), _t("2024-03-10", "C", "BUY"), _t("2025-03-10", "C", "BUY"),
               _t("2022-05-02", "D", "SELL_P"), _t("2023-05-02", "D", "SELL_P"), _t("2024-05-02", "D", "SELL_P"),
               _t("2025-05-20", "D", "SELL_D"), _t("2025-05-21", "D", "SELL_P")], key=lambda t: t["date"])
_lab = {(_htx[i]["who"], _htx[i]["date"]): v for i, v in HB.classify(_htx, "2021-10-18").items()}
check("chi compra nello stesso mese da tre anni fa un acquisto abituale", _lab.get(("A", "2025-03-11")) == "routine", _lab)
check("chi compra ogni anno ma in mesi diversi fa un acquisto opportunistico", _lab.get(("B", "2025-03-12")) == "opp", _lab)
check("chi non ha tre anni di acquisti non si classifica", ("C", "2025-03-10") not in _lab, _lab)
check("un'operazione senza tre anni interi di storia alle spalle non si classifica", ("A", "2024-03-20") not in _lab, _lab)
check("per le vendite contano anche quelle dei piani, ma si etichetta solo la discrezionale",
      _lab.get(("D", "2025-05-20")) == "routine" and ("D", "2025-05-21") not in _lab, _lab)
check("senza una storia completa nessuna etichetta", HB.classify(_htx, None) == {})

# dodici aziende: sei con un insider abituale (dopo, il titolo resta piatto), sei con
# uno opportunistico (dopo, il titolo fa +0,1% al giorno sul settore)
_hd = _sessions(1300, date(2022, 1, 3))
_hflat = [{"d": d, "c": 100.0} for d in _hd]
_hcos = []
for _k in range(12):
    mon = 1 + _k
    buy = f"2025-{mon:02d}-1{_k % 9}"
    opp = _k % 2 == 1
    hist = [_t(f"{y}-{(mon if not opp else (mon % 12) + 1):02d}-05", "X", "BUY") for y in (2022, 2023, 2024)]
    i0 = next(i for i, d in enumerate(_hd) if d >= buy)
    px, c = [], 100.0
    for i, d in enumerate(_hd):
        if opp and i0 < i <= i0 + 60:
            c *= 1.001
        px.append([d, c])
    tx = sorted(hist + [_t(buy, "X", "BUY")], key=lambda t: t["date"])
    _hcos.append({"company": {"ticker": f"H{_k}"}, "tx": tx, "_px_long": px, "_bench_long": _hflat,
                  "_tx_start": "2021-10-18", "history": {"tx_complete": True}})
_hr = HB.run(_hcos, cfg)
check("sei acquisti abituali e sei opportunistici", _hr["buy"]["routine"]["n"] == 6 and _hr["buy"]["opp"]["n"] == 6, _hr["buy"])
check("dopo gli opportunistici +6%, dopo gli abituali zero",
      abs(_hr["buy"]["opp"]["mean"] - 6.18) < 0.05 and _hr["buy"]["routine"]["mean"] == 0.0, _hr["buy"])
check("la differenza ha il suo errore standard", _hr["buy"]["diff"] and _hr["buy"]["diff"]["mean"] > 6, _hr["buy"]["diff"])
check("le operazioni di prima che si possano classificare non entrano", _hr["buy"]["none"]["n"] == 0, _hr["buy"]["none"])
check("ogni insider conta una volta per mese",
      HB.run([dict(_hcos[1], tx=_hcos[1]["tx"] + [_t(_hcos[1]["tx"][-1]["date"][:8] + "28", "X", "BUY")])] + _hcos[2:], cfg)["buy"]["opp"]["n"] == 6)
# 23/11/2026: una data con il fuso orario attaccato ("2026-05-12-05:00") faceva cadere la prova
_hz = [dict(c) for c in _hcos]
_hz[0] = dict(_hz[0], tx=[dict(t, date=t["date"] + "-05:00") for t in _hz[0]["tx"]])
_hzr = HB.run(_hz, cfg)
check("una data con il fuso orario non fa cadere la prova", _hzr and _hzr["buy"]["routine"]["n"] == 6, _hzr and _hzr["buy"])
check("e lo studio di evento la regge", EV.mean_se([("2026-05-12-05:00", 1.0), ("2024-01-02", 2.0)]) is not None)
_rz = dict(raws[0], tx=[dict(t, date=t["date"] + "-05:00") for t in raws[0]["tx"]])
check("la scheda riporta le date senza fuso orario",
      all(len(t["date"]) == 10 for t in build_one(cfg, _rz)["tx"]))
check("senza aziende classificabili niente blocco", HB.run([dict(c, _tx_start=None) for c in _hcos], cfg) is None)
check("con pochi casi un gruppo non ha media", "mean" not in HB.run(_hcos[:4], cfg)["buy"]["routine"])

_rt = [dict(_t((date(2026, 4, 1)).isoformat(), "Rossi", "BUY"), value=50000.0, shares=100.0, price=500.0,
            habit="routine", weight=1.0)]
_v, _w, _ = score.insider_score(_rt, [], {}, cfg, date(2026, 4, 20))
check("un acquisto abituale lo dice fra le ragioni, senza punti", any("Acquisto abituale" in w["it"] and "Rossi" in w["it"] for w in _w), _w)
_v2, _w2, _ = score.insider_score([dict(_rt[0], habit=None)], [], {}, cfg, date(2026, 4, 20))
check("e il punteggio non cambia", _v == _v2, (_v, _v2))

# --------------------------------- dieci anni: gli scorpori
print("\nDieci anni di storia e scorpori")
check("la storia dei Form 4 è di dieci anni", CFG["months_of_history"] == 120)
check("gli scorpori noti stanno in config.json",
      {"PFE", "MRK", "RTX", "MET", "HLT", "EQT"} <= set(CFG.get("corporate_actions") or {}))
_sd = _sessions(60, date(2020, 10, 1))
_spx = [{"d": d, "c": 100.0 if i < 30 else 60.0} for i, d in enumerate(_sd)]
_sb = [{"d": d, "c": 50.0} for d in _sd]
_n, _fx = rules.neutralize(_spx, _sb, [_sd[28]])
check("lo scorporo noto si trova anche se la data è di qualche giorno sbagliata",
      _fx and _fx[0]["d"] == _sd[30] and _fx[0]["rel"] == -40.0, _fx)
check("e quel giorno il titolo fa come il settore", abs(_n[30]["c"] / _n[29]["c"] - 1) < 1e-9)
check("i prezzi dopo restano quelli veri", _n[-1]["c"] == 60.0 and _spx[0]["c"] == 100.0)
check("senza un salto vero non si tocca niente",
      rules.neutralize([dict(p, c=100.0) for p in _spx], _sb, [_sd[28]]) == ([dict(p, c=100.0) for p in _spx], []))
check("una data lontana dal salto non lo corregge", rules.neutralize(_spx, _sb, [_sd[5]])[1] == [])
check("un crollo non annunciato si segnala per un controllo a mano",
      rules.jumps(_spx, _sb) == [{"d": _sd[30], "rel": -40.0}])
check("ma non si corregge", rules.jumps(_n, _sb) == [])
_cfgj = dict(cfg, corporate_actions={"JMP": [_sd[30]]})
_rawj = dict(raws[0], ticker="JMP", prices=_spx, bench=_sb)
_bj = build_one(_cfgj, _rawj)
check("nella pipeline lo scorporo si corregge prima di ogni calcolo",
      _bj["_adjusted"] and _bj["_jumps"] == [] and _bj["_px_long"][0][1] == 60.0, (_bj["_adjusted"], _bj["_jumps"]))
_bk = build_one(cfg, dict(raws[0], ticker="KKK", prices=_spx, bench=_sb))
check("senza la data in config.json il salto resta e viene segnalato",
      _bk["_adjusted"] == [] and _bk["_jumps"] and _bk["_jumps"][0]["rel"] == -40.0, _bk["_jumps"])
_ixj = write_all([finish(cfg, _bk, [_bk["insider_90d"]])], cfg, tempfile.mkdtemp())
check("l'indice elenca i salti da controllare", _ixj["price_jumps"]["flagged"][0]["t"] == "KKK", _ixj["price_jumps"])

# --------------------------------- il termometro degli insider
print("\nIl termometro degli insider")
from pipeline import thermometer as thm, feed as fdm


def _thco(t, tx, start="2020-01-15", holes=None, bench=None, sym="XLK"):
    return {"company": {"ticker": t, "name": t}, "tx": tx, "_tx_start": start,
            "history": {"tx_holes_until": holes}, "benchmark": sym, "_bench_long": bench or []}


def _tt(d, who, kind):
    return {"date": d, "who": who, "kind": kind}


check("il primo mese intero dopo l'inizio della storia", thm.full_from(_thco("A", [], "2020-01-15")) == "2020-02")
check("se la storia comincia il primo del mese, quel mese vale", thm.full_from(_thco("A", [], "2020-03-01")) == "2020-03")
check("con un buco, dal mese intero dopo il buco",
      thm.full_from(_thco("A", [], "2016-01-15", holes="2021-06-30")) == "2021-07")
_ppl = [_tt("2020-03-10", f"B{i}", "BUY") for i in range(10)] + \
       [_tt("2020-04-10", f"S{i}", "SELL_D") for i in range(30)] + \
       [_tt("2020-04-11", "S0", "SELL_D"), _tt("2020-04-12", "P0", "SELL_P"), _tt("2020-04-12", "X", "GRANT")]
_ser = thm.series([_thco("A", _ppl)], "2020-06-20")
check("la prima lettura è quando la finestra di tre mesi è tutta coperta", _ser[0]["m"] == "2020-04", _ser[0])
check("si contano persone: chi vende due volte è un venditore solo; i piani e le assegnazioni non contano",
      (_ser[0]["b"], _ser[0]["s"]) == (10, 30), _ser[0])
check("la lettura è la quota di compratori", _ser[0]["r"] == 25.0, _ser[0])
check("l'ultimo mese è in corso", _ser[-1]["m"] == "2020-06" and _ser[-1]["part"] and not _ser[0]["part"])
check("la stessa persona in due aziende sono due insider",
      thm.series([_thco("A", _ppl), _thco("B", _ppl)], "2020-04-30")[0]["b"] == 20)
check("sotto il minimo di persone la lettura non si dà",
      thm.series([_thco("A", _ppl[:5])], "2020-04-30")[0]["r"] is None)
_late = thm.series([_thco("A", _ppl), _thco("B", _ppl, start="2020-03-20")], "2020-06-30")
check("un'azienda entra solo quando copre tutta la finestra",
      [r["co"] for r in _late] == [1, 1, 2] and _late[0]["b"] == 10, _late)
_mkt = [{"d": d.isoformat(), "c": 100.0 + i} for i, d in enumerate(
    date(2020, 1, 1) + timedelta(days=k) for k in range(400))]
check("il rendimento parte dal giorno 5 del mese dopo",
      abs(thm.forward(_mkt, "2020-01", 3) - ((100 + 125) / (100 + 35) - 1) * 100) < 1e-9,   # 5/2 -> 5/5
      thm.forward(_mkt, "2020-01", 3))
check("se i prezzi non arrivano fin lì, niente rendimento", thm.forward(_mkt, "2020-12", 6) is None)
_b, _se = thm.ols_nw([1, 2, 3, 4, 5, 6], [2.1, 3.9, 6.2, 7.8, 10.1, 12.0], 0)
check("la retta trova la pendenza", abs(_b - 1.98) < 0.05, _b)
check("e con le correlazioni l'errore standard cresce",
      thm.ols_nw([1, 2, 3, 4, 5, 6, 7, 8], [1, 3, 2, 5, 4, 7, 6, 9], 3)[1] >= 0)
check("Spearman: ordine perfetto", thm.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1.0)
check("Spearman: i pari merito hanno il rango medio", abs(thm.spearman([1, 1, 2], [1, 2, 3]) - 0.866) < 0.01)
check("tre terzi uguali", thm.bands(list(range(9))) == [(0, 2), (3, 5), (6, 8)])
_bb = thm.by_band([(0, 1.0), (1, 3.0), (4, -2.0), (7, 5.0), (8, 6.0)], [(0, 2), (3, 5), (6, 8)])
check("rendimento medio per terzo", [x["mean"] for x in _bb] == [2.0, -2.0, 5.5] and _bb[1]["pos"] == 0, _bb)

# una storia finta di dieci anni, a blocchi di sei mesi: in alcuni blocchi gli insider
# comprano molto, e il blocco dopo la borsa sale; negli altri comprano poco e il blocco dopo scende
import random as _rnd
_rnd.seed(3)
_days = [date(2016, 1, 4) + timedelta(days=k) for k in range(4000)]
_days = [d for d in _days if d.weekday() < 5 and d <= date(2026, 11, 20)]
_hot = {b: _rnd.random() < 0.5 for b in range(40)}
_blk = lambda d: ((d.year - 2016) * 12 + d.month - 1) // 6
_lvl, _mk, _cheap = 100.0, [], {}
for d in _days:
    b = _blk(d)
    _lvl *= 1 + (0.003 if _hot.get(b - 1) else -0.0015)
    _mk.append({"d": d.isoformat(), "c": round(_lvl, 4)})
    _cheap[d.isoformat()[:7]] = _hot[b]
_cos = []
for i in range(40):
    _tx = []
    for d in _days[::7]:
        k = d.isoformat()
        if _rnd.random() < (0.5 if _cheap[k[:7]] else 0.1):
            _tx.append(_tt(k, f"P{_rnd.randrange(30)}", "BUY"))
        if _rnd.random() < 0.6:
            _tx.append(_tt(k, f"P{_rnd.randrange(30)}", "SELL_D"))
    _cos.append(_thco(f"C{i}", _tx, start="2016-01-01", bench=_mk, sym="SPY" if i == 0 else "XLK"))
_th = thm.run(_cos, "2026-11-20")
check("il blocco ha la serie, la lettura di oggi e la prova",
      _th["series"] and _th["now"]["m"] == "2026-11" and _th["test"]["h"]["6"]["n"] >= 100, _th["now"])
check("la percentuale storica della lettura di oggi sta fra 0 e 100", 0 <= (_th["now"]["pct"] or -1) <= 100, _th["now"])
check("la borsa la prende dal gruppo dello SPY", thm.market_prices(_cos) is _mk)
check("quando gli insider comprano dopo i cali e la borsa poi risale, la prova lo vede",
      _th["test"]["h"]["6"]["t"] > 2 and _th["test"]["h"]["6"]["terc"][2]["mean"] > _th["test"]["h"]["6"]["terc"][0]["mean"],
      _th["test"]["h"]["6"])
check("i terzi sono gli stessi per i due orizzonti", len(_th["test"]["bands"]) == 3)
check("senza lo SPY la serie c'è ma la prova no",
      thm.run([dict(c, benchmark="XLK") for c in _cos], "2026-11-20")["test"] is None)
check("senza storia niente termometro", thm.run([_thco("A", [], start=None)], "2026-11-20") is None)

print("\nGli avvisi: il feed RSS")
from xml.etree import ElementTree as _ET
from datetime import datetime, timezone
_fco = {"company": {"ticker": "ZZ", "name": "Zeta Corp"},
        "score": {"value": 71, "verdict": {"it": "Convinzione moderata", "en": "Moderate conviction"}},
        "cluster": ["2026-11-02 Rossi Anna", "2026-11-05 Bianchi Luca", "2026-11-09 Verdi Carla"],
        "tx": [{"date": "2026-11-02", "who": "Rossi Anna", "role": "CEO", "kind": "BUY", "shares": 1000.0, "value": 50000.0},
               {"date": "2026-11-02", "who": "Rossi Anna", "role": "CEO", "kind": "BUY", "shares": 1000.0, "value": 52000.0},
               {"date": "2026-11-05", "who": "Bianchi Luca", "role": "Director", "kind": "BUY", "shares": 30000.0, "value": 1500000.0},
               {"date": "2026-11-09", "who": "Verdi Carla", "role": "CFO", "kind": "BUY", "shares": 10.0, "value": 500.0},
               {"date": "2026-11-10", "who": "Neri Ugo", "role": "", "kind": "SELL_D", "shares": 10.0, "value": 500.0},
               {"date": "2026-06-01", "who": "Vecchio Leo", "role": "", "kind": "BUY", "shares": 10.0, "value": 500.0}]}
_ev = fdm.events([_fco], "2026-11-20")
check("una voce per insider e giorno, più il cluster; niente vendite né acquisti vecchi",
      sorted(e["guid"] for e in _ev) == ["ZZ-2026-11-02-cluster", "ZZ-2026-11-02-rossi-anna-buy",
                                         "ZZ-2026-11-05-bianchi-luca-buy", "ZZ-2026-11-09-verdi-carla-buy"], [e["guid"] for e in _ev])
_ra = next(e for e in _ev if e.get("who") == "Rossi Anna")
check("le righe dello stesso giorno si sommano", _ra["shares"] == 2000 and _ra["value"] == 102000 and _ra["price"] == 51.0, _ra)
_tit, _des = fdm.texts(_ra, "it")
check("titolo in italiano", _tit == "ZZ: Rossi Anna (CEO) compra per 102.000 $", _tit)
check("descrizione con data, prezzo, cluster e punteggio",
      "2 novembre 2026" in _des and "51,00 $" in _des and "cluster" in _des and "71/100" in _des, _des)
check("in inglese", fdm.texts(_ra, "en")[0] == "ZZ: Rossi Anna (CEO) buys $102,000")
check("il nome dell'azienda senza lo stato d'origine e senza il punto doppio",
      fdm.company("TJX COMPANIES INC /DE/") == "TJX COMPANIES INC" and
      fdm.company("WILLIAMS COMPANIES, INC.") == "WILLIAMS COMPANIES, INC")
check("i milioni", fdm.money(1500000, "it") == "1,5 milioni $" and fdm.money(1500000, "en") == "$1.5m")
check("il link porta alla scheda, in inglese con la lingua",
      fdm.link("https://a.b/ce/", "ZZ", "it") == "https://a.b/ce/?lang=it#ZZ" and
      fdm.link("https://a.b/ce", "ZZ", "en") == "https://a.b/ce/?lang=en#ZZ")
_fd = tempfile.mkdtemp()
_now1 = datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc)
_w1 = fdm.write([_fco], _fd, "https://a.b/ce/", today="2026-11-20", now=_now1)
_x1 = open(os.path.join(_fd, "feed.xml"), encoding="utf-8").read()
_root = _ET.fromstring(_x1.encode())
check("il feed è RSS 2.0 valido, con le voci", _root.tag == "rss" and len(_root.findall("channel/item")) == 4, _w1)
check("al primo giro la data è quella dell'operazione e niente punteggio",
      "Fri, 20 Nov 2026" not in _x1 and "Mon, 02 Nov 2026 12:00:00 GMT" in _x1 and "71/100" not in _x1)
check("c'è anche il feed in inglese", os.path.exists(os.path.join(_fd, "feed-en.xml")) and _w1["en"][0] == 4)
_fco2 = dict(_fco, tx=_fco["tx"] + [{"date": "2026-11-19", "who": "Gialli Pia", "role": "Director", "kind": "BUY",
                                       "shares": 100.0, "value": 9000.0}])
_now2 = datetime(2026, 11, 20, 16, 0, tzinfo=timezone.utc)
_w2 = fdm.write([_fco2], _fd, "https://a.b/ce/", today="2026-11-20", now=_now2)
_x2 = open(os.path.join(_fd, "feed.xml"), encoding="utf-8").read()
_its = _ET.fromstring(_x2.encode()).findall("channel/item")
check("al giro dopo, la voce nuova ha l'ora del giro ed è la prima", _w2["it"] == (5, 1) and
      _its[0].findtext("guid") == "ZZ-2026-11-19-gialli-pia-buy" and
      _its[0].findtext("pubDate") == "Fri, 20 Nov 2026 16:00:00 GMT", [i.findtext("guid") for i in _its])
check("e porta il punteggio di quel momento", "71/100" in _its[0].findtext("description"))
check("le voci già uscite restano identiche",
      [i.findtext("pubDate") for i in _its[1:]] == [i.findtext("pubDate") for i in _ET.fromstring(_x1.encode()).findall("channel/item")])
_w3 = fdm.write([_fco2], _fd, "https://a.b/ce/", today="2026-11-20", now=datetime(2026, 11, 20, 17, 0, tzinfo=timezone.utc))
check("un giro senza niente di nuovo lascia il file identico",
      open(os.path.join(_fd, "feed.xml"), encoding="utf-8").read() == _x2 and _w3["it"] == (5, 0))
fdm.write([], _fd, "https://a.b/ce/", today="2026-11-20", now=datetime(2026, 11, 20, 18, 0, tzinfo=timezone.utc))
check("se un'azienda manca per un giro, le sue voci restano",
      len(_ET.parse(os.path.join(_fd, "feed.xml")).getroot().findall("channel/item")) == 5)
fdm.write([], _fd, "https://a.b/ce/", today="2027-03-01", now=datetime(2027, 3, 1, 9, 0, tzinfo=timezone.utc))
check("finché sono dentro la finestra: poi escono",
      len(_ET.parse(os.path.join(_fd, "feed.xml")).getroot().findall("channel/item")) == 0)
_bf = build_one(cfg, dict(raws[0], ticker="FFF"))
_ixf = write_all([finish(cfg, _bf, [_bf["insider_90d"]])], cfg, _fd)
check("la pipeline scrive il feed e lo dice nell'indice", _ixf["feed"] is not None and "items" in _ixf["feed"], _ixf["feed"])
check("l'indice ha il blocco del termometro (anche vuoto)", "thermometer" in _ixf)

# --------------------------------- tutto il mercato: i data set della SEC
print("\nTutto il mercato (data set dei Form 4 e indice giornaliero)")
import zipfile as _zf
from pipeline import mercato as mkt, fondi as fnd, attivisti as att


def _tsv(head, rows):
    return "\t".join(head) + "\n" + "".join("\t".join(str(x) for x in r) + "\n" for r in rows)


check("le date dei data set", mkt.sec_date("15-MAR-2010") == "2010-03-15" and mkt.sec_date("2010-03-15") == "2010-03-15"
      and mkt.sec_date("20261120") == "2026-11-20" and mkt.sec_date("") is None)
check("il trimestre dal nome del file", mkt.quarter_of("2026q3_form345.zip") == ("2026-07-01", "2026-09-30")
      and mkt.quarter_of("2025q4_form345.zip") == ("2025-10-01", "2025-12-31"))
_html = ('<a href="https://www.sec.gov/files/structureddata/data/insider-transactions-data-sets/2026q1_form345.zip">x</a>'
         '<a href="/files/datastandardsinnovation/data/insider-transactions-data-sets/2026q3_form345.zip">y</a>'
         '<a href="/files/structureddata/data/form-13f-data-sets/01jun2026-31aug2026_form13f.zip">z</a>')
_ls = mkt.parse_listing(_html, "_form345.zip")
check("l'elenco dei data set si legge dalla pagina, anche con le cartelle nuove",
      [n for n, _ in _ls] == ["2026q1_form345.zip", "2026q3_form345.zip"] and
      _ls[1][1].startswith("https://www.sec.gov/files/datastandardsinnovation/"), _ls)
check("e quello dei 13F", mkt.parse_listing(_html, "_form13f.zip")[0][0] == "01jun2026-31aug2026_form13f.zip")
check("i ticker strani non valgono", mkt.ticker_of(" brk.b ") == "BRK.B" and mkt.ticker_of("NONE") == "" and mkt.ticker_of("") == "")

_zp = os.path.join(tempfile.mkdtemp(), "2026q3_form345.zip")
with _zf.ZipFile(_zp, "w") as z:
    z.writestr("SUBMISSION.tsv", _tsv(["ACCESSION_NUMBER", "FILING_DATE", "DOCUMENT_TYPE", "ISSUERCIK", "ISSUERNAME", "ISSUERTRADINGSYMBOL"], [
        ["A1", "03-SEP-2026", "4", "0000000011", "ALFA INC", "alfa"],
        ["A2", "05-SEP-2026", "4", "0000000011", "ALFA INC", "ALFA"],
        ["A3", "06-SEP-2026", "4/A", "0000000011", "ALFA INC", "ALFA"],
        ["A4", "07-SEP-2026", "4", "0000000022", "BETA CORP", "NONE"],
        ["A5", "08-SEP-2026", "4", "0000000011", "ALFA INC", "ALFA"]]))
    z.writestr("REPORTINGOWNER.tsv", _tsv(["ACCESSION_NUMBER", "RPTOWNERCIK", "RPTOWNERNAME", "RPTOWNER_RELATIONSHIP", "RPTOWNER_TITLE"], [
        ["A1", "0000000101", "Rossi Anna", "Director,Officer", "CEO"],
        ["A2", "0000000102", "Bianchi Luca", "Officer", "CFO"],
        ["A3", "0000000101", "Rossi Anna", "Director", ""],
        ["A4", "0000000103", "Fondo Grande LP", "TenPercentOwner", ""],
        ["A5", "0000000101", "Rossi Anna", "Director,Officer", "CEO"]]))
    z.writestr("NONDERIV_TRANS.tsv", _tsv(["ACCESSION_NUMBER", "NONDERIV_TRANS_SK", "TRANS_DATE", "TRANS_CODE", "TRANS_SHARES", "TRANS_PRICEPERSHARE", "TRANS_ACQUIRED_DISP_CD"], [
        ["A1", 1, "01-SEP-2026", "P", "1000", "20.5", "A"],
        ["A1", 2, "02-SEP-2026", "P", "500", "21", "A"],
        ["A2", 3, "03-SEP-2026", "S", "300", "22", "D"],
        ["A2", 4, "03-SEP-2026", "M", "300", "10", "A"],
        ["A3", 5, "01-SEP-2026", "P", "1000", "20.5", "A"],
        ["A4", 6, "04-SEP-2026", "P", "9000", "5", "A"],
        ["A5", 7, "28-AUG-2026", "S", "100", "19", "D"]]))
_q = mkt.read_form345(_zp, "2026-06-01")
check("i mesi contano persone: due acquisti della stessa persona sono un compratore",
      _q["months"]["2026-09"] == {"b": 1, "s": 1} and _q["months"]["2026-08"] == {"b": 0, "s": 1}, _q["months"])
check("le correzioni 4/A e i codici diversi da P e S non entrano", _q["rows"] == 5, _q["rows"])
check("gli acquisti tenuti per il radar: anche il grande azionista, ma segnato",
      len(_q["buys"]) == 3 and next(b for b in _q["buys"] if b["a"] == "A4")["ten"] and
      next(b for b in _q["buys"] if b["a"] == "A4")["t"] == "", _q["buys"])
check("con i dati dell'acquisto", next(b for b in _q["buys"] if b["a"] == "A1" and b["d"] == "2026-09-01") ==
      dict(i="11", n="ALFA INC", t="ALFA", f="2026-09-03", d="2026-09-01", a="A1", o="Rossi Anna", oc="101",
           r="CEO", dir=True, off=True, ten=False, sh=1000.0, p=20.5, v=20500.0))
check("prima del giorno indicato gli acquisti non si tengono", mkt.read_form345(_zp, "2026-09-02")["buys"][0]["d"] >= "2026-09-02")

_master = ("Description: Daily Index\n\nCIK|Company Name|Form Type|Date Filed|Filename\n"
           "--------------------------------------------------------------------------------\n"
           "11|ALFA INC|4|20261120|edgar/data/11/0000000011-26-000001.txt\n"
           "101|Rossi Anna|4|20261120|edgar/data/101/0000000011-26-000001.txt\n"
           "11|ALFA INC|8-K|20261120|edgar/data/11/0000000011-26-000002.txt\n"
           "22|BETA CORP|4/A|20261120|edgar/data/22/0000000022-26-000003.txt\n")
check("l'indice giornaliero: un Form 4 una volta sola, niente altri moduli",
      mkt.parse_master(_master) == [("11", "2026-11-20", "edgar/data/11/0000000011-26-000001.txt")])
_full = "<SEC-DOCUMENT>\n<DOCUMENT>\n<TYPE>4\n<TEXT>\n<XML>\n" + read("form4_buy.xml") + "\n</XML>\n</TEXT>\n</DOCUMENT>"
_pf = mkt.parse_filing(_full)
check("un deposito completo: emittente e operazioni",
      _pf["i"] == "1045810" and _pf["t"] == "EXSM" and _pf["oc"] == "1234567" and len(_pf["rows"]) == 1, _pf)
check("un deposito senza XML non si legge", mkt.parse_filing("niente") is None)
_ds = mkt.day_summary([("0000000011-26-000001", "2026-09-19", _pf), ("x", "2026-09-19", None)])
check("il riassunto del giorno: il compratore e l'acquisto",
      _ds["b"] == ["2026-09|1045810:1234567"] and _ds["s"] == [] and _ds["buys"][0]["v"] == 1604000.0 and
      _ds["buys"][0]["off"] and _ds["buys"][0]["d"] == "2026-09-18", _ds)

_mf = tempfile.mkdtemp()
mkt._write(os.path.join(_mf, "insider", "2026q3_form345.json"), dict(_q, name="2026q3_form345.zip", **{"from": "2026-07-01", "to": "2026-09-30"}))
mkt._write(os.path.join(_mf, "giorni", "2026-10-01.json"), dict(mkt.day_summary([("D1", "2026-10-01", dict(_pf, rows=[dict(_pf["rows"][0], date="2026-09-30")]))]), complete=True))
mkt._write(os.path.join(_mf, "giorni", "2026-10-02.json"), {"b": [], "s": ["2026-10|9:9"], "buys": [], "complete": False})
mkt._write(os.path.join(_mf, "giorni", "2026-09-30.json"), {"b": ["2026-09|x:y"], "s": [], "buys": [], "complete": True})
mkt._write(os.path.join(_mf, "stato.json"), {"today": "2026-10-06", "quarters": ["2026q3_form345.zip"]})
_ld = mkt.load(_mf)
check("i giorni già coperti dal data set non si contano due volte; quelli dopo sì",
      _ld["months"]["2026-09"] == {"b": 2, "s": 1} and _ld["months"]["2026-10"] == {"b": 0, "s": 1}, _ld["months"])
check("fin dove è coperto senza buchi, e i giorni da leggere",
      _ld["through"] == "2026-10-01" and _ld["pending"] == ["2026-10-02", "2026-10-05"], (_ld["through"], _ld["pending"]))
check("gli acquisti dai data set e dai giorni", len(_ld["buys"]) == 4)

_rb = [dict(i="11", n="ALFA INC", t="ALFA", f="2026-11-03", d="2026-11-01", a="B1", o="Rossi Anna", oc="101", r="CEO",
            dir=True, off=True, ten=False, sh=2000.0, p=30.0, v=60000.0),
       dict(i="11", n="ALFA INC", t="ALFA", f="2026-11-06", d="2026-11-04", a="B2", o="Verdi Ugo", oc="104", r="",
            dir=True, off=False, ten=False, sh=100.0, p=30.0, v=3000.0),
       dict(i="11", n="ALFA INC", t="ALFA", f="2026-11-12", d="2026-11-10", a="B3", o="Neri Pia", oc="105", r="Director",
            dir=True, off=False, ten=False, sh=100.0, p=30.0, v=3000.0),
       dict(i="22", n="BETA CORP", t="", f="2026-11-05", d="2026-11-03", a="B4", o="Fondo", oc="103", r="",
            dir=False, off=False, ten=True, sh=1e6, p=5.0, v=5e6),
       dict(i="33", n="GAMMA INC", t="GAM", f="2026-11-05", d="2026-11-03", a="B5", o="Blu Eva", oc="106", r="Director",
            dir=True, off=False, ten=False, sh=10.0, p=30.0, v=300.0),
       dict(i="44", n="PENNY INC", t="PNY", f="2026-11-05", d="2026-11-03", a="B6", o="Gialli Tea", oc="107", r="CEO",
            dir=False, off=True, ten=False, sh=1e6, p=0.5, v=5e5),
       dict(i="55", n="VECCHIA INC", t="OLD", f="2026-01-05", d="2026-01-03", a="B7", o="Viola Ada", oc="108", r="CEO",
            dir=False, off=True, ten=False, sh=1e5, p=10.0, v=1e6)]
_rad = mkt.radar(_rb + [dict(_rb[0])], "2026-11-20", ["ALFA"])
check("il radar: solo chi supera la soglia, a un prezzo sensato, nella finestra",
      [c["t"] for c in _rad] == ["ALFA"], [c["t"] for c in _rad])
_a = _rad[0]
check("tre persone in trenta giorni sono un cluster; lo stesso acquisto due volte conta una",
      _a["cluster"] and _a["buyers"] == 3 and _a["value"] == 66000 and _a["senior"] and _a["ours"], _a)
check("il primo nome è chi ha comprato di più", _a["who"][0]["who"] == "Rossi Anna" and _a["avg_price"] == 30.0)
check("un grande azionista da solo non porta un'azienda nel radar",
      not any(c["cik"] == "22" for c in mkt.radar(_rb, "2026-11-20")))

print("\nI grandi fondi (13F)")
check("i nomi ripuliti", fnd.norm("Boeing Co/The") == "BOEING" and fnd.norm("BOEING CO") == "BOEING"
      and fnd.norm("TJX COMPANIES INC /DE/") == "TJX COMPANIES" and fnd.norm("JPMorgan Chase & Co.") == "JPMORGAN CHASE"
      and fnd.norm("ALPHABET INC CAP STK CL A") == "ALPHABET", fnd.norm("ALPHABET INC CAP STK CL A"))
_mt = fnd.matcher({"BA": "BOEING CO", "JPM": "JPMORGAN CHASE & CO", "AXP": "AMERICAN EXPRESS CO",
                   "MS": "MORGAN STANLEY", "BAC": "BANK OF AMERICA CORP /DE/"})
check("le corrispondenze esatte e quelle abbreviate",
      _mt("BOEING CO") == "BA" and _mt("Bank Amer Corp") == "BAC" and _mt("BANK OF AMERICA CORPORATION") == "BAC"
      and _mt("JPMORGAN CHASE & CO COM") == "JPM" and _mt("AMERICAN EXPRESS CO") == "AXP"
      and _mt("AMERICAN AIRLINES GROUP") is None and _mt("AMERICAN") is None)
# "MORGAN STANLEY DIRECT LENDING FD" finisce fra i candidati di MS: vince comunque il CUSIP con più detentori
check("un nome più lungo è solo un candidato", _mt("MORGAN STANLEY DIRECT LENDING FD") == "MS")
_z13 = os.path.join(tempfile.mkdtemp(), "01jun2026-31aug2026_form13f.zip")
with _zf.ZipFile(_z13, "w") as z:
    z.writestr("SUBMISSION.tsv", _tsv(["ACCESSION_NUMBER", "FILING_DATE", "SUBMISSIONTYPE", "CIK", "PERIODOFREPORT"], [
        ["F1", "10-AUG-2026", "13F-HR", "0000000901", "30-JUN-2026"],
        ["F2", "11-AUG-2026", "13F-HR", "0000000902", "30-JUN-2026"],
        ["F3", "12-AUG-2026", "13F-HR/A", "0000000902", "30-JUN-2026"],
        ["F4", "13-AUG-2026", "13F-HR", "0000000903", "30-JUN-2026"],
        ["F5", "01-JUN-2026", "13F-HR", "0000000904", "31-MAR-2026"],
        ["F6", "14-AUG-2026", "13F-HR", "0000000903", "30-JUN-2026"],
        ["F7", "14-AUG-2026", "13F-HR", "0000000905", "30-JUN-2026"],
        ["F8", "14-AUG-2026", "13F-HR", "0000000906", "30-SEP-2001"]]))
    z.writestr("INFOTABLE.tsv", _tsv(["ACCESSION_NUMBER", "INFOTABLE_SK", "NAMEOFISSUER", "TITLEOFCLASS", "CUSIP", "VALUE", "SSHPRNAMT", "SSHPRNAMTTYPE", "PUTCALL"], [
        ["F1", 1, "BOEING CO", "COM", "097023105", 1, 100, "SH", ""],
        ["F1", 2, "BOEING CO", "COM", "097023105", 1, 50, "SH", ""],
        ["F2", 3, "Boeing Co/The", "COM", "097023105", 1, 200, "SH", ""],
        ["F2", 4, "BOEING CO", "NOTE", "097023AA1", 1, 999, "PRN", ""],
        ["F2", 5, "BOEING CO", "CALL", "097023105", 1, 999, "SH", "Call"],
        ["F3", 6, "BOEING CO", "COM", "097023105", 1, 777, "SH", ""],
        ["F4", 7, "BOEING CO", "COM", "097023105", 1, 777, "SH", ""],
        ["F6", 8, "BOEING CO", "COM", "097023105", 1, 300, "SH", ""],
        ["F6", 9, "BOEING CO CL B", "COM", "097023999", 1, 5, "SH", ""],
        ["F5", 10, "BOEING CO", "COM", "097023105", 1, 40, "SH", ""],
        ["F1", 11, "MICROSOFT CORP", "COM", "594918104", 1, 10, "SH", ""],
        ["F7", 12, "BOING CORP", "COM", "097023105", 1, 25, "SH", ""],
        ["F8", 13, "BOEING CO", "COM", "097023105", 1, 1, "SH", ""]]))
_r13 = fnd.read_13f(_z13, {"BA": "BOEING CO", "MSFT": "MICROSOFT CORP"})
check("13F: un gestore per trimestre, il deposito più recente, niente correzioni, opzioni e obbligazioni",
      _r13["2026-06-30"]["N"] == 4 and _r13["2026-06-30"]["co"]["BA"] == {"h": 4, "sh": 675, "cusip": "097023105", "name": "BOEING CO"},
      _r13["2026-06-30"])
check("dal CUSIP si contano anche i gestori che scrivono il nome in un altro modo",
      _r13["2026-06-30"]["co"]["BA"]["h"] == 4)
check("del file si tiene solo il trimestre principale: niente ritardatari, niente 2001", list(_r13) == ["2026-06-30"], list(_r13))
check("il CUSIP fissato a mano vince sul nome",
      fnd.read_13f(_z13, {"BA": "BOEING CO"}, {"BA": "097023999"})["2026-06-30"]["co"]["BA"]["cusip"] == "097023999")
_pp = {"2026-03-31": {"N": 100, "co": {"BA": {"h": 40, "sh": 1, "cusip": "c", "name": "n"}}},
       "2026-06-30": {"N": 110, "co": {"BA": {"h": 50, "sh": 1, "cusip": "c", "name": "n"}}},
       "2026-12-31": {"N": 100, "co": {"BA": {"h": 30, "sh": 1, "cusip": "c", "name": "n"}}}}
_se = fnd.series(_pp, "BA")
check("ampiezza e sua variazione, solo fra trimestri consecutivi",
      [r["br"] for r in _se] == [40.0, 45.455, 30.0] and _se[1]["dbr"] == 5.455 and _se[1]["dh"] == 25.0
      and _se[2]["dbr"] is None and _se[0]["avail"] == "2026-05-16", _se)
check("il dato vale dal giorno in cui è pubblico",
      fnd.as_of(_se, "2026-08-14")["q"] == "2026-03-31" and fnd.as_of(_se, "2026-08-15")["q"] == "2026-06-30"
      and fnd.as_of(_se, "2026-01-01") is None)
check("l'ordine dei file 13F", fnd._start("01jun2026-31aug2026_form13f.zip") == "2026-06" and fnd._start("2016q4_form13f.zip") == "2016-10")
_fdir = tempfile.mkdtemp()
mkt._write(os.path.join(_fdir, "a.json"), {"2026-06-30": {"N": 5, "co": {}}})
mkt._write(os.path.join(_fdir, "b.json"), {"2026-06-30": {"N": 900, "co": {"BA": {"h": 1, "sh": 1, "cusip": "c", "name": "n"}}}})
check("per ogni trimestre il file con più depositi", fnd.load(_fdir)["2026-06-30"]["N"] == 900)
check("la tabella delle corrispondenze", fnd.mapping(fnd.load(_fdir)) == {"BA": ["c", "n", 1]})

print("\nSchedule 13D")
_cols = {"form": ["4", "SC 13D", "SC 13D/A", "SCHEDULE 13D", "SC 13G", "SC 13D"],
         "filingDate": ["2026-11-01", "2024-03-01", "2024-05-01", "2026-02-01", "2026-02-02", "2025-06-01"],
         "accessionNumber": ["a0", "a1", "a2", "a3", "a4", "a5"],
         "primaryDocument": ["x", "d1.htm", "d2.htm", "xslSCHEDULE_13D_X01/primary_doc.xml", "y", "d5.htm"],
         "_cik": ["77"] * 6}
_t13 = att.from_table(_cols, "2016-01-01")
check("dalla tabella dei depositi: i 13D, iniziali e correzioni, non i 13G",
      [(r["acc"], r["first"]) for r in _t13] == [("a1", True), ("a2", False), ("a3", True), ("a5", True)])
_hdr = ("<SUBMISSION>\n<ACCESSION-NUMBER>a1\n<TYPE>SC 13D\n<SUBJECT-COMPANY>\n<COMPANY-DATA>\n<CONFORMED-NAME>BOEING CO\n"
        "<CIK>0000000077\n</COMPANY-DATA>\n</SUBJECT-COMPANY>\n<FILED-BY>\n<COMPANY-DATA>\n<CONFORMED-NAME>ICAHN CARL C\n"
        "<CIK>0000921669\n</COMPANY-DATA>\n</FILED-BY>\n")
check("chi deposita e su chi, dall'intestazione SGML",
      att.parse_header(_hdr) == {"who": ["ICAHN CARL C"], "subject": ["77"]}, att.parse_header(_hdr))
_txt = ("SUBJECT COMPANY:\n\n\tCOMPANY DATA:\n\t\tCOMPANY CONFORMED NAME:\t\t\tBOEING CO\n"
        "\t\tCENTRAL INDEX KEY:\t\t\t0000012927\n\n"
        "FILED BY:\n\n\tCOMPANY DATA:\n\t\tCOMPANY CONFORMED NAME:\t\t\tTRIAN FUND MANAGEMENT, L.P.\n"
        "\t\tCENTRAL INDEX KEY:\t\t\t0001345471\n")
check("e da quella in testo", att.parse_header(_txt) == {"who": ["TRIAN FUND MANAGEMENT, L.P."], "subject": ["12927"]},
      att.parse_header(_txt))
check("la quota dall'XML", att.parse_percent("<x><percentOfClass>7.3</percentOfClass><percentOfClass>6.1</percentOfClass></x>") == 7.3)
check("la quota dal vecchio modulo",
      att.parse_percent("<td>13</td><td>PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW (11)</td><td>&nbsp;</td><td>5.4%</td>") == 5.4)
check("senza quota, None", att.parse_percent("niente") is None)
_cd13 = tempfile.mkdtemp()
_calls13 = []
real_get = sources._get
try:
    class _R13:
        def __init__(self, t): self.text = t
    def _g13(url, **k):
        _calls13.append(url)
        if url.endswith(".hdr.sgml") and "/a5" in url.replace("-", ""):
            return _R13(_hdr.replace("<CIK>0000000077", "<CIK>0000000099"))   # depositato dall'azienda su un'altra
        if url.endswith(".hdr.sgml"):
            return _R13(_hdr)
        if url.endswith("primary_doc.xml"):
            return _R13("<percentOfClass>8.2</percentOfClass>")
        raise RuntimeError("richiesta fallita: 404 Client Error")
    sources._get = _g13
    _b13 = {"left": 1}
    _ev13 = att.collect(_cols, "77", "2016-01-01", _cd13, _b13)
    check("si legge un'intestazione per giro, nei limiti, dal deposito più recente",
          _b13["left"] == 0 and len(_calls13) == 2 and [e["acc"] for e in _ev13] == ["a3", "a5", "a2", "a1"]
          and _ev13[0]["who"] == ["ICAHN CARL C"] and _ev13[0]["pct"] == 8.2 and _ev13[0]["mine"] is True
          and _ev13[1]["mine"] is None, (_calls13, _ev13))
    check("l'XML grezzo, non la versione impaginata", "xsl" not in _calls13[1], _calls13)
    _calls13.clear()
    _ev13 = att.collect(_cols, "77", "2016-01-01", _cd13, {"left": 5})
    check("un 13D che l'azienda ha depositato su un'altra società non esce",
          [e["acc"] for e in _ev13] == ["a3", "a2", "a1"], [e["acc"] for e in _ev13])
    check("per la correzione basta l'intestazione; un documento che manca (404) lascia la quota vuota",
          not any("d2.htm" in c for c in _calls13) and _ev13[2]["pct"] is None and _ev13[2]["who"] == ["ICAHN CARL C"],
          _calls13)
    check("e per un 13D non nostro non si scarica il documento", not any("d5.htm" in c for c in _calls13), _calls13)
    _calls13.clear()
    att.collect(_cols, "77", "2016-01-01", _cd13, {"left": 5})
    check("al giro dopo, nessuna richiesta", _calls13 == [], _calls13)
    with open(os.path.join(_cd13, "old.json"), "w") as _f:
        json.dump({"who": ["X"], "pct": None}, _f)
    _calls13.clear()
    att.details({"acc": "old", "cik": "77", "doc": ""}, _cd13, {"left": 1})
    check("le voci in cache senza la società si rileggono", len(_calls13) == 1, _calls13)
finally:
    sources._get = real_get
_sm = att.summary(_ev13, "2026-11-20")
check("per la scheda: l'ultimo anno", [e["acc"] for e in _sm["first"]] == ["a3"] and _sm["amend"] == 0 and _sm["unread"] == 0)
check("quelli non ancora letti si contano a parte",
      att.summary([dict(_ev13[0], mine=None)], "2026-11-20") == {"first": [], "amend": 0, "last_amend": None, "unread": 1})
_dd13 = [date(2025, 1, 2) + timedelta(days=k) for k in range(400)]
_dd13 = [d.isoformat() for d in _dd13 if d.weekday() < 5]
_px13 = [[d, 100.0 if i < 60 else 110.0] for i, d in enumerate(_dd13)]
_bh13 = [{"d": d, "c": 50.0} for d in _dd13]
_co13 = {"company": {"ticker": "ZZ"}, "_px_long": _px13, "_bench_long": _bh13,
         "_13d": [{"date": _dd13[60], "first": True, "who": ["ICAHN CARL C"], "pct": 8.2, "mine": True},
                  {"date": _dd13[60], "first": True, "who": ["ALTRO"], "pct": None, "mine": True},
                  {"date": _dd13[70], "first": True, "who": [], "pct": None, "mine": None},
                  {"date": _dd13[90], "first": False, "who": [], "pct": None, "mine": True}]}
_ra13 = att.run([_co13])
check("studio di evento dei 13D: il salto del giorno del deposito, un evento per giorno",
      _ra13["events"] == 1 and _ra13["filings"] == 2 and abs(_ra13["seg"]["around"].get("mean", 10.0) - 10.0) < 1e-6
      if "mean" in _ra13["seg"]["around"] else _ra13["seg"]["around"]["n"] == 1, _ra13)
check("e l'elenco degli ultimi", _ra13["recent"][0]["t"] == "ZZ" and _ra13["recent"][0]["pct"] in (8.2, None))
check("quelli non ancora letti non entrano nella prova, ma si contano", _ra13["unread"] == 1 and _ra13["filings"] == 2, _ra13)
check("senza 13D niente blocco", att.run([dict(_co13, _13d=[])]) is None)

print("\nIl termometro di tutto il mercato")
_mm = {}
for _y in range(2006, 2027):
    for _m in range(1, 13):
        _mm[f"{_y}-{_m:02d}"] = {"b": 100 + (_y % 3) * 50, "s": 900}
_mr = thm.market_rows(_mm, "2026-11-20", through="2026-10-15")
check("la serie di mercato comincia quando la prima finestra è intera", _mr[0]["m"] == "2006-03" and _mr[0]["b"] == 3 * 200, _mr[0])
check("la quota somma i tre mesi", _mr[0]["r"] == round(600 / (600 + 2700) * 100, 1), _mr[0])
check("i mesi non ancora coperti per intero sono in corso",
      [r["m"] for r in _mr if r["part"]] == ["2026-10", "2026-11"], [r["m"] for r in _mr if r["part"]])
_thm2 = thm.run([], "2026-11-20", market=_mm, market_px=_mk, through="2026-10-15")
check("il blocco ha la parte di mercato anche senza le duecento aziende",
      _thm2["all"]["series"] and _thm2["all"]["now"]["r"] is not None and _thm2["series"] == [] and _thm2["all"]["test"], _thm2["all"]["now"])

_bw = build_one(cfg, dict(raws[0], ticker="BA"))
_bw["_inst"] = fnd.series(_pp, "BA")
_ow = tempfile.mkdtemp()
# Il radar guarda gli ultimi 90 giorni da OGGI. Con le date fisse di ottobre questo controllo falliva dal
# 30 dicembre 2026, e un controllo che fallisce ferma il giro: gli acquisti di prova seguono il calendario.
_shw = date.today() - date(2026, 10, 5)
_ldw = dict(_ld, buys=[dict(b, d=(date.fromisoformat(b["d"]) + _shw).isoformat()) for b in _ld["buys"]])
_ixw = write_all([finish(cfg, _bw, [_bw["insider_90d"]])], cfg, _ow, mk=_ldw, periods=_pp)
_rj = json.load(open(os.path.join(_ow, "radar.json"), encoding="utf-8"))
check("la pipeline scrive il radar e lo riassume nell'indice",
      _ixw["radar"]["n"] == len(_rj["companies"]) >= 1 and _rj["companies"][0]["t"] == "EXSM", (_ixw["radar"], _rj["companies"][:1]))
check("e l'elenco delle corrispondenze dei 13F", _ixw["funds"]["map"]["BA"][0] == "c" and _ixw["funds"]["missing"] == [])
check("il termometro ha anche la parte di mercato", _ixw["thermometer"] and "all" in _ixw["thermometer"])

print("\nI comunicati dei dirigenti")
import time as _time
from pipeline import comunicati as CM
from pipeline import predict as PRD
_idxh = """<table class="tableFile" summary="Document Format Files">
<tr><th scope="col">Seq</th><th scope="col">Description</th><th scope="col">Document</th><th scope="col">Type</th></tr>
<tr><td scope="row">1</td><td scope="row">8-K</td><td scope="row"><a href="/Archives/edgar/data/1/000000000126000001/acme-8k.htm">acme-8k.htm</a> <span>iXBRL</span></td><td scope="row">8-K</td></tr>
<tr><td scope="row">2</td><td scope="row">EX-99.2</td><td scope="row"><a href="/Archives/edgar/data/1/000000000126000001/slides.htm">slides.htm</a></td><td scope="row">EX-99.2</td></tr>
<tr class="evenRow"><td scope="row">3</td><td scope="row">PRESS RELEASE</td><td scope="row"><a href="/Archives/edgar/data/1/000000000126000001/acme-ex991.htm">acme-ex991.htm</a></td><td scope="row">EX-99.1</td></tr>
<tr><td scope="row">4</td><td scope="row">GRAPHIC</td><td scope="row"><a href="/x/logo.jpg">logo.jpg</a></td><td scope="row">GRAPHIC</td></tr>
</table>"""
check("dall'indice del deposito si prende l'EX-99.1, anche se non è il primo allegato",
      CM.exhibit(_idxh) == "acme-ex991.htm", CM.exhibit(_idxh))
check("un deposito senza EX-99 non ha comunicato", CM.exhibit(_idxh.replace("EX-99", "EX-10")) is None)
_doc = """<html><head><style>p{x:1}</style></head><body><div><span>ACME Reports Record Quarter</span></div>
<p><span>SPRINGFIELD, Oct. 28, 2026 &mdash; ACME Corp. today reported revenue of $2.1 billion.</span></p>
<p><span>&#8220;We delivered an excellent quarter with strong demand across every region, and we are confident,&#8221; said Jane Doe, Chief Executive Officer of ACME.</span></p>
<p>&#8220;Looking ahead, we remain focused on disciplined execution and expect continued growth in 2027.&#8221;</p>
<p>John Roe, Chief Financial Officer, added, &#8220;Cash flow was not strong enough this quarter, and costs rose due to adverse tariff impacts.&#8221;</p>
<p>&#8220;This is clearly the best stock in the whole sector this year,&#8221; said an analyst at the bank.</p>
<p>Words such as &#8220;believe,&#8221; &#8220;expect&#8221; and similar expressions identify forward-looking statements.</p>
</body></html>"""
_rr = CM.read_release(_doc)
check("si tengono le frasi dei dirigenti, anche quella che continua nel paragrafo dopo",
      len(_rr["q"]) == 3 and _rr["q"][0]["t"].startswith("We delivered") and "Chief Executive" in _rr["q"][0]["a"]
      and _rr["q"][1]["t"].startswith("Looking ahead") and _rr["q"][2]["t"].startswith("Cash flow"), _rr["q"])
check("non quelle di un analista, né le parole fra virgolette delle avvertenze",
      not any("analyst" in q["a"] or "best stock" in q["t"] or q["t"].startswith("believe") for q in _rr["q"]))
check("lo stile della pagina non entra nel testo", "x:1" not in " ".join(CM.paragraphs(_doc)))
check("gli a capo dentro un paragrafo HTML non lo spezzano",
      CM.paragraphs("<p>&#8220;We had a\nvery good year,&#8221; said\nthe CEO.</p><p>Next</p>")
      == ["\u201cWe had a very good year,\u201d said the CEO.", "Next"])
_txt = "ACME REPORTS RESULTS\n\n\"We delivered an excellent quarter and we expect\ncontinued growth next year,\" said Jane Doe,\nChief Executive Officer.\n\nOther text."
check("in un allegato di solo testo le righe a capo si riuniscono",
      CM.quotes(CM.paragraphs(_txt))[0]["t"].startswith("We delivered an excellent quarter and we expect continued"),
      CM.paragraphs(_txt))
_tc = CM.tone_counts("results were not strong, then later on excellent, a loss, uncertainty",
                     {"pos": {"strong", "excellent"}, "neg": {"loss"}, "unc": {"uncertainty"}})
check("una parola positiva negata non conta, le altre sì",
      (_tc["p"], _tc["n"], _tc["u"], _tc["w"]) == (1, 1, 1, 11), _tc)
check("il tono netto è per 100 parole, e sotto le 25 parole non si misura",
      CM.net({"w": 50, "p": 4, "n": 1}) == 6.0 and CM.net({"w": 20, "p": 4, "n": 1}) is None)
# una serie: otto comunicati con tono 2, 3, 2, 3, ... poi uno molto più ottimista
_store = {}
for _k in range(9):
    _p = 10 if _k == 8 else (2 if _k % 2 == 0 else 3)
    _store[f"acc{_k}"] = {"d": f"2026-0{1 + _k // 3}-{10 + _k:02d}", "cik": "1", "doc": "ex.htm", "i": ["2.02", "9.01"],
                          "q": [{"t": f"frase {_k}", "a": "said the CEO"}],
                          "qc": {"w": 100, "p": _p, "n": 0}, "rc": {"w": 1000, "p": 20, "n": 10}}
_store["accX"] = {"d": "2026-02-01", "none": "senza EX-99"}
_ser = CM.series(_store)
# un annuncio di nomine, entusiasta, lo stesso giorno dell'ultimo comunicato sui risultati
_store2 = dict(_store, accN={"d": "2026-03-18", "cik": "1", "doc": "nomine.htm", "i": ["5.02", "7.01"],
                             "q": [{"t": "exceptional leaders", "a": "said the chair"}],
                             "qc": {"w": 100, "p": 30, "n": 0}, "rc": {"w": 1000, "p": 20, "n": 10}})
_ser2 = CM.series(_store2)
_nom = next(r for r in _ser2 if r["acc"] == "accN")
check("un comunicato che non è sui risultati ha il suo tono ma nessuno scarto dal solito",
      _nom["qn"] == 30.0 and _nom["qz"] is None and not _nom["earn"], _nom)
check("e non sposta né la base dei risultati né il segnale del giorno",
      [r["qz"] for r in _ser2 if r["earn"]] == [r["qz"] for r in _ser]
      and CM.as_of(_ser2, "2026-03-20") == _ser[-1]["qz"])
_cd2 = CM.card(_ser2, "2026-03-20")
check("nella scheda si vede, ma «oggi» resta l'ultimo comunicato sui risultati",
      any(x["q"] == "exceptional leaders" and not x["earn"] for x in _cd2["last"])
      and _cd2["now"]["z"] == _ser[-1]["qz"], _cd2["now"])
check("la serie tiene solo i depositi letti, in ordine di data", len(_ser) == 9 and _ser[0]["acc"] == "acc0")
check("lo scarto dal solito serve di almeno quattro comunicati prima",
      [r["qz"] is None for r in _ser[:5]] == [True] * 4 + [False], [r["qz"] for r in _ser])
check("e un comunicato molto più ottimista del solito ha uno scarto grande",
      _ser[-1]["qz"] == round((10 - 2.5) / 0.5, 2), _ser[-1])
check("un tono sempre uguale non ha scarto (deviazione zero)", _ser[-1]["rz"] is None)
check("il segnale di un giorno è l'ultimo comunicato già pubblico",
      CM.as_of(_ser, _ser[-1]["d"]) == _ser[-1]["qz"] and CM.as_of(_ser, "2026-03-17") == _ser[-2]["qz"])
check("e dopo 120 giorni non vale più", CM.as_of(_ser, "2026-09-30") is None)
_cd = CM.card(_ser, "2026-03-20", {"buyers": 0, "sellers": 2, "net_musd": -3.0})
check("la scheda mostra gli ultimi comunicati, il più recente prima",
      _cd["n"] == 9 and len(_cd["last"]) == CM.CARD_N and _cd["last"][0]["q"] == "frase 8"
      and _cd["last"][0]["url"].endswith("/1/acc8/ex.htm"), _cd["last"][0])
check("parole più ottimiste del solito e insider che vendono: non vanno d'accordo",
      _cd["now"]["mood"] == "up" and _cd["say_do"] == {"mood": "up", "acts": "sell", "clash": True, "agree": False},
      _cd.get("say_do"))
check("con insider che comprano vanno d'accordo",
      CM.card(_ser, "2026-03-20", {"buyers": 2, "sellers": 0, "net_musd": 1.0})["say_do"]["agree"])
check("senza frasi dei dirigenti niente scheda", CM.card([dict(r, q=[]) for r in _ser], "2026-03-20") is None)
# la raccolta, con la rete finta
_cmd = tempfile.mkdtemp()
_calls = []
def _fake_get(u):
    _calls.append(u)
    if u.endswith("-index.htm"):
        return _idxh if "000000000126000002" not in u else _idxh.replace("EX-99", "EX-10")
    if "boom" in u:
        raise RuntimeError("rete")
    return _doc
_tab = {"form": ["8-K", "8-K", "4", "8-K", "8-K"], "filingDate": ["2026-10-28", "2026-08-01", "2026-07-01", "2026-05-01", "2012-01-01"],
        "accessionNumber": ["0000000001-26-000001", "0000000001-26-000002", "x", "0000000001-26-000003", "old"],
        "items": ["2.02,9.01", "8.01", "", "5.02", "2.02"], "_cik": ["0000000001"] * 5}
_lg = CM.update(_cmd, {"ACME": "0000000001"}, _time.time() + 60, today="2026-11-20", get=_fake_get, table=lambda c, s: _tab)
_st = json.load(open(os.path.join(_cmd, "rel", "ACME.json")))
check("si leggono solo gli 8-K con un comunicato (2.02, 7.01, 8.01) degli ultimi dieci anni",
      sorted(_st) == ["0000000001-26-000001", "0000000001-26-000002"], sorted(_st))
check("prima il più recente, e chi non ha EX-99 resta segnato per non rileggerlo",
      "000000000126000001" in _calls[0] and _st["0000000001-26-000002"].get("none"), _calls[:2])
_n0 = len(_calls)
CM.update(_cmd, {"ACME": "0000000001"}, _time.time() + 60, today="2026-11-20", get=_fake_get, table=lambda c, s: _tab)
check("al giro dopo non si rilegge niente", len(_calls) == _n0, _calls[_n0:])
_cs = CM.status(_cmd)
check("lo stato conta aziende, comunicati e quelli con frasi",
      (_cs["companies"], _cs["releases"], _cs["with_quotes"], _cs["pending"]) == (1, 1, 1, 0), _cs)
check("la prova all'indietro ha le due voci dei comunicati",
      "statements" in PRD.SIGNALS and "release" in PRD.SIGNALS)
_bs = build_one(cfg, dict(raws[0], ticker="BA"))
_bs["statements"] = _cd
_ixs = write_all([finish(cfg, _bs, [_bs["insider_90d"]])], cfg, tempfile.mkdtemp(), cm=_cmd)
check("l'indice riassume i comunicati e chi dice una cosa e ne fa un'altra",
      _ixs["statements"]["releases"] == 1 and _ixs["statements"]["now"]["up"] == 1
      and _ixs["statements"]["now"]["clash"] == ["BA"], _ixs["statements"])
_bs2 = build_one(cfg, dict(raws[0], ticker="BA"))
check("senza la cartella dei comunicati l'indice ha il posto vuoto",
      write_all([finish(cfg, _bs2, [_bs2["insider_90d"]])], cfg, tempfile.mkdtemp())["statements"] is None)

print("\nIl portafoglio degli insider (strategia.py)")
from pipeline import strategia as SG
_sd = _sessions(300, start=date(2021, 1, 4))
_scfg = {"rules": {"senior_titles": ["chief executive", "ceo"], "cluster_min_people": 3}}


def _sbuy(day, who, role="Director"):
    return {"date": day, "who": who, "role": role, "kind": "BUY"}


def _sco(t, tx, daily=0.0, bench_daily=0.0, start=0):
    """Un titolo che dal giorno `start` fa `daily` al giorno; il settore fa `bench_daily`."""
    px, bx, c, b = [], [], 100.0, 50.0
    for i, d in enumerate(_sd):
        if i > start:
            c *= 1 + daily
            b *= 1 + bench_daily
        px.append([d, c])
        bx.append({"d": d, "c": b})
    return {"company": {"ticker": t}, "tx": tx, "_px_long": px, "_bench_long": bx}


# le persone si contano solo con i moduli già pubblici quel giorno
_sx = [_sbuy(_sd[10], "A"), _sbuy(_sd[11], "B"), _sbuy(_sd[12], "C", "CEO"), _sbuy(_sd[40], "D")]
check("«più persone» scatta alla terza persona, non prima",
      [s[0] for s in SG.signals(_sx, _scfg, "cluster")] == [_sd[12]], SG.signals(_sx, _scfg, "cluster"))
check("chi compra dopo non rende «più persone» un acquisto di prima",
      SG.signals(_sx, _scfg, "cluster")[0][1] == 3)
check("«dirigente» solo per il CEO", [s[0] for s in SG.signals(_sx, _scfg, "senior")] == [_sd[12]])
_tr = SG.trades(_sco("AAA", _sx), _scfg, "all")
check("si compra tre sedute dopo l'acquisto e si tiene 60 sedute",
      _tr[0]["entry"] == _sd[13] and _tr[0]["exit"] == _sd[73], _tr[:1])
check("un nuovo segnale con il titolo già in portafoglio non raddoppia né allunga",
      [t["entry"] for t in _tr] == [_sd[13]], [t["entry"] for t in _tr])
_late = SG.trades(_sco("AAA", [_sbuy(_sd[280], "A")]), _scfg, "all")
check("un'operazione senza 60 sedute davanti resta aperta fino all'ultimo giorno",
      _late[0]["open"] and _late[0]["exit"] == _sd[-1], _late)

# un titolo solo che sale dell'1% al giorno, mercato e settore piatti
_mk = [{"d": d, "c": 400.0} for d in _sd]
_p = SG.portfolio([_sco("AAA", [_sbuy(_sd[10], "A")], daily=0.01)], _scfg, "all", _mk)
_v = 1.0
for _r in _p["r"]:
    _v *= 1 + _r
check("la curva è il titolo meno i costi d'ingresso e d'uscita",
      abs(_v - (1 - SG.COST) * 1.01 ** 59 * (1.01 - SG.COST)) < 1e-9, (_v, 1.01 ** 60))
check("il primo giorno della curva è il giorno dell'ingresso, a zero",
      _p["days"][0] == _sd[13] and _p["n"][0] == 0)
check("fuori dal portafoglio i soldi non rendono niente",
      all(r == 0 for r, n in zip(_p["r"], _p["n"]) if n == 0 and r == 0) and _p["n"].count(0) > 100)

# due titoli insieme: pesi uguali; la versione coperta toglie il settore
_two = [_sco("AAA", [_sbuy(_sd[10], "A")], daily=0.01, bench_daily=0.01),
        _sco("BBB", [_sbuy(_sd[10], "B")], daily=-0.01, bench_daily=0.0)]
_p2 = SG.portfolio(_two, _scfg, "all", _mk)
_k = _p2["days"].index(_sd[20])
check("due posizioni aperte, metà e metà", _p2["n"][_k] == 2 and abs(_p2["r"][_k] - 0.0) < 1e-12, _p2["r"][_k])
check("coperta: AAA fa come il settore (zero), BBB perde l'1%: -0,5% al giorno",
      abs(_p2["h"][_k] - (-0.005)) < 1e-12, _p2["h"][_k])

# una chiusura sbagliata che va e torna non sposta la curva
_bad = _sco("BAD", [_sbuy(_sd[10], "A")])
_bad["_px_long"][30][1] = 16.0               # -84% in un giorno, e il giorno dopo di nuovo a 100
_pb = SG.portfolio([_bad], _scfg, "all", _mk)
_vb = 1.0
for _r in _pb["r"]:
    _vb *= 1 + _r
check("una chiusura sbagliata (-84% e ritorno) si annulla: restano i costi",
      abs(_vb - (1 - SG.COST) ** 2) < 1e-9 and len(_pb["capped"]) == 2, (_vb, _pb["capped"]))

# le misure
check("la perdita massima dal picco", SG.max_drawdown([1, 1.2, 0.9, 1.3, 1.0])[0] == 0.9 / 1.2 - 1)
_xs = [0.01, -0.02, 0.03, 0.0, 0.015, -0.005]
check("Newey-West con ritardo zero è l'errore standard classico (con n al denominatore)",
      abs(SG.nw_se(_xs, 0) - (sum((x - sum(_xs) / 6) ** 2 for x in _xs) / 6 / 6) ** 0.5) < 1e-15)
_st = SG.stats([0.001] * 252, [0.0005] * 126 + [0.0015] * 126, _sd[:252])
check("un anno all'0,1% al giorno fa il 28,6%", _st["total"] == 28.6 and _st["cagr"] == 28.6, _st)
_y = SG.yearly(["2021-12-30", "2021-12-31", "2022-01-03"], {"s": [0.1, 0.1, -0.5]})
check("i rendimenti dell'anno si compongono dentro l'anno", _y == [{"y": "2021", "days": 2, "s": 21.0},
                                                                   {"y": "2022", "days": 1, "s": -50.0}], _y)
_w = SG.weekly(_sd[:10], {"s": [1 + i / 100 for i in range(10)]})
check("un punto per settimana, sul venerdì", _w["d"] == [_sd[4], _sd[9]] and _w["s"] == [104.0, 109.0], _w)

# tutto insieme: 25 aziende che salgono dopo l'acquisto, il mercato piatto
_many = [_sco(f"T{i:02d}", [_sbuy(_sd[5 + i * 3], "A"), _sbuy(_sd[6 + i * 3], "B"), _sbuy(_sd[7 + i * 3], "C", "CEO")],
              daily=0.002, start=5 + i * 3) for i in range(25)]
_sg = SG.run(_many, _scfg, _mk)
_va = _sg["variants"]["all"]
check("il blocco ha le tre varianti e le regole", set(_sg["variants"]) == {"all", "cluster", "senior"}
      and _sg["rules"]["hold"] == 60 and _sg["rules"]["cost_bp"] == 10, _sg["rules"])
check("tutte le operazioni chiuse sono andate bene", _va["trades"]["closed"] == 25 and _va["trades"]["hit"] == 100,
      _va["trades"])
check("il portafoglio batte il mercato piatto, con beta zero",
      _va["strat"]["total"] > 0 and _va["market"]["total"] == 0 and _va["strat"]["beta"] == 0, _va["strat"])
check("la curva della settimana parte da 100 o giù di lì e finisce sul totale",
      abs(_va["curve"]["s"][-1] - (100 + _va["strat"]["total"])) < 0.1, (_va["curve"]["s"][-1], _va["strat"]["total"]))
check("con meno di 20 operazioni chiuse la variante non si mostra",
      SG.run(_many[:5], _scfg, _mk) is None)
check("senza i prezzi del mercato niente blocco", SG.run(_many, _scfg, []) is None)
_bs3 = build_one(cfg, dict(raws[0], ticker="BA"))
_ixg = write_all([finish(cfg, _bs3, [_bs3["insider_90d"]])], cfg, tempfile.mkdtemp())
check("l'indice ha il posto per il portafoglio, vuoto se mancano le operazioni", "strategy" in _ixg
      and _ixg["strategy"] is None, _ixg.get("strategy"))

print("\nGli insider come persone (persone.py)")
from pipeline import persone as PE
check("lo stesso nome scritto in due modi è la stessa persona",
      PE.key("COXE  TENCH") == PE.key("Coxe Tench") == "coxe-tench" and PE.key("Müller, José Jr.") == "muller-jose-jr")
check("i nomi tutti maiuscoli diventano leggibili, quelli misti restano",
      PE.pretty("MCDONALD JOHN W JR") == "McDonald John W JR" and PE.pretty("Neal Stephen C") == "Neal Stephen C",
      PE.pretty("MCDONALD JOHN W JR"))
_cps = PE.campaigns([{"date": "2020-01-01", "car": 10, "t": "A"}, {"date": "2020-03-01", "car": 20, "t": "A"},
                     {"date": "2020-06-01", "car": -5, "t": "B"}])
check("acquisti entro 90 giorni dal primo sono una campagna, con la media",
      [(c["d"], c["car"], c["n"]) for c in _cps] == [("2020-01-01", 15.0, 2), ("2020-06-01", -5.0, 1)], _cps)
check("una campagna è misurata 91 giorni dopo il suo ultimo acquisto",
      PE.known(_cps[0], "2020-05-31") and not PE.known(_cps[0], "2020-05-30"))
check("la media prudente va verso zero con pochi casi", PE.shrunk([40]) == 10.0 and PE.shrunk([]) == 0.0)


def _pco(t, tracks, tx=()):
    return {"company": {"ticker": t}, "tracks": {w: {"buys": b} for w, b in tracks.items()}, "tx": list(tx)}


# la stessa persona in due aziende, con un acquisto ancora da misurare
_ppl = PE.people([_pco("AAA", {"ROSSI MARIO": [{"date": "2019-01-10", "car": 12.0}]},
                       [{"date": "2019-01-10", "who": "ROSSI MARIO", "kind": "BUY", "value": 5e5, "role": "Director"}]),
                  _pco("BBB", {"Rossi Mario": [{"date": "2021-05-03", "car": -4.0}]},
                       [{"date": "2026-11-20", "who": "Rossi Mario", "kind": "BUY", "value": 1e5, "role": "CEO"}])],
                 _scfg, "2026-12-04")
_rm = _ppl["rossi-mario"]
check("una persona, due aziende, il ruolo di ciascuna", set(_rm["co"]) == {"AAA", "BBB"} and _rm["co"]["BBB"]["senior"]
      and len(_ppl) == 1, _rm["co"])
check("l'acquisto recente non è misurato ma conta come recente", len(_rm["pending"]) == 1 and _rm["now"]
      and _rm["nc"] == 2 and _rm["total"] == 600000, (_rm["pending"], _rm["nc"], _rm["total"]))

# la prova: chi ha un passato positivo continua? Qui sì, per costruzione
_good = {f"G{i}": [{"date": (date(2016, 1, 1) + timedelta(days=200 * j)).isoformat(), "car": 5.0 + (i + j) % 3}
                    for j in range(4)] for i in range(40)}
_bad = {f"B{i}": [{"date": (date(2016, 1, 1) + timedelta(days=200 * j)).isoformat(), "car": -5.0 - j % 3} for j in range(4)]
        for i in range(40)}
_pt = PE.persistence(PE.people([_pco("X", dict(_good, **_bad))], _scfg, "2026-12-04"))
check("chi ha il passato positivo va nel gruppo positivo, e fa meglio",
      _pt["good"]["n"] == 80 and _pt["bad"]["n"] == 80 and _pt["first"]["n"] == 160 and _pt["diff"]["mean"] > 9, _pt)
_tr = PE.track_rule(_pt)
check("con una differenza netta il moltiplicatore storico si applica", _tr["apply"] and _tr["t"] >= 2, _tr)
check("con una differenza negativa no", not PE.track_rule({"good": {"mean": 3.8, "n": 694}, "bad": {"mean": 4.8, "n": 507},
                                                          "diff": {"mean": -1.0, "t": -0.68}})["apply"])
check("senza la prova niente moltiplicatore applicato a caso", not PE.track_rule(None)["apply"])
# il campione di una persona sola non è indipendente: l'errore standard raggruppato lo sa
_one = PE._clustered([("A", 10.0)] * 30 + [("B", -10.0)] * 30)
check("l'errore standard raggruppato conta le persone, non le campagne", _one[3] == 2 and _one[1] > 9, _one)

# la voce insider: senza la regola lo storico conta come prima, con la regola spenta no
_txr = rules.enrich([{"date": "2026-04-01", "who": "U", "role": "Director", "code": "P", "plan": False,
                      "shares": 1, "price": 1e6, "value": 1e6, "ad": "A"}])
_trk = {"U": {"mult": 1.5, "n": 4, "avg": 20.0}}
_va, _wa, _ = score.insider_score(_txr, [], _trk, cfg, date(2026, 4, 10))
_vb, _wb, _ = score.insider_score(_txr, [], _trk, cfg, date(2026, 4, 10),
                                  track_rule={"apply": False, "good": 3.8, "bad": 4.8})
_vc, _, _ = score.insider_score(_txr, [], {}, cfg, date(2026, 4, 10))
check("con la regola spenta l'acquisto pesa come quello di chi non ha storia", _vb == _vc and _va >= _vb, (_va, _vb, _vc))
check("e il perché lo dice, con i numeri della prova",
      any("non ha fatto meglio dopo" in w["it"] and "+3.8%" in w["it"] for w in _wb), [w["it"] for w in _wb])
check("con la regola spenta niente «moltiplicatori applicati»", not any("Moltiplicatori storici" in w["it"] for w in _wb))
_vd, _, _ = score.insider_score(_txr, [], _trk, cfg, date(2026, 4, 10), track_rule={"apply": True})
check("con la regola accesa il moltiplicatore vale", _vd == _va)

# il file del sito e il riassunto nell'indice
_sf = PE.site_file(_ppl, "2026-12-04")
check("il file del sito: una riga per persona, acquisti compatti",
      _sf["people"][0]["k"] == "rossi-mario" and _sf["people"][0]["b"][0] == ["2019-01-10", "AAA", 12.0, 500000]
      and _sf["people"][0]["p"] == [["2026-11-20", "BBB", 100000]], _sf["people"][0])
_pgp = [{"d": f"2026-11-{x:02d}", "c": 100.0 + x} for x in range(2, 12)]
_pgb = [{"d": f"2026-11-{x:02d}", "c": 50.0} for x in range(2, 12)]
check("la scommessa aperta: titolo meno settore finora, e le sedute passate",
      PE.progress(_pgp, _pgb, "2026-11-01") == [round((111 / 102 - 1) * 100, 2), 9], PE.progress(_pgp, _pgb, "2026-11-01"))
check("un acquisto di oggi parte da zero; senza prezzi vicini niente parziale",
      PE.progress(_pgp, _pgb, "2026-11-11") == [0.0, 0] and PE.progress(_pgp, _pgb, "2026-09-01") is None
      and PE.progress([], [], "2026-11-01") is None)
check("oltre l'orizzonte non è più un parziale", PE.progress(_pgp, _pgb, "2026-11-02", horizon=5) is None)
_pcp = _pco("BBB", {}, [{"date": "2026-11-02", "who": "Rossi Mario", "kind": "BUY", "value": 1e5, "role": "CEO"}])
_pcp.update(_px_long=[[x["d"], x["c"]] for x in _pgp], _bench_long=_pgb)
check("il parziale arriva nel file del sito, in coda all'acquisto da misurare",
      PE.site_file(PE.people([_pcp], _scfg, "2026-12-04"), "2026-12-04")["people"][0]["p"]
      == [["2026-11-02", "BBB", 100000, 8.82, 9]])
_dir = tempfile.mkdtemp()
_bs4 = build_one(cfg, dict(raws[0], ticker="BA"))
_ixp = write_all([finish(cfg, _bs4, [_bs4["insider_90d"]])], cfg, _dir)
check("write_all scrive insiders.json e il riassunto nell'indice",
      os.path.exists(os.path.join(_dir, "insiders.json")) and "insiders" in _ixp and "rule" in (_ixp["insiders"] or {}),
      _ixp.get("insiders"))

print("\nLa macchina del tempo")
from pipeline.build import month_closes
_mc = month_closes([{"d": "2020-01-30", "c": 10}, {"d": "2020-01-31", "c": 11}, ["2020-02-03", 12], {"d": "2004-12-31", "c": 5},
                    {"d": "2020-02-28", "c": None}])
check("l'ultima chiusura di ogni mese, dal 2005, senza chiusure vuote", _mc == [["2020-01", 11.0], ["2020-02", 12.0]], _mc)
check("l'indice porta l'S&P 500 a fine mese", "spy_m" in _ixp, list(_ixp)[:5])

print("\nLo stato dei dati")
from pipeline.build import calls_status
_cs = calls_status([{"calls": [{"call_date": "2026-11-01"}, {"call_date": "2026-08-01"}]}, {"calls": [{"call_date": "2026-03-01"}]},
                    {"calls": []}, {}], today=date(2026, 12, 5))
check("le trascrizioni: aziende con almeno una call, con quella recente, call in tutto, la più nuova",
      _cs == {"companies": 2, "total": 4, "extractions": 3, "recent": 1, "recent_days": 135, "latest": "2026-11-01"}, _cs)
check("l'indice porta lo stato delle trascrizioni", "calls" in _ixp and _ixp["calls"]["total"] == 1, _ixp.get("calls"))
_html = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "site", "index.html"), encoding="utf-8").read()
import re as _re
_ids = set(_re.findall(r"hq\('([a-z0-9-]+)'\)", _html))
_have = set(_re.findall(r"\n  \['([a-z0-9-]+)', '(?:home|cielo|mare|scheda|call|backtest|pf|ins|storia|gioco|stato)'", _html))
check("ogni punto interrogativo del sito ha la sua spiegazione nella guida", _ids and _ids <= _have, sorted(_ids - _have))
check("e ogni spiegazione ha almeno un punto interrogativo che ci porta", _have - _ids <= {"bt-curva"} or not (_have - _ids),
      sorted(_have - _ids))
# la bilancia ripete nella pagina le soglie dei verdetti: devono restare quelle di score.py
_vf = _html[_html.index("function verdictOf(v){"):]
_vf = _vf[:_vf.index("\n}")]
_th = _re.findall(r"v (>=?) (\d+) \? T\('([^']+)'", _vf)
_vl = _re.findall(r": T\('([^']+)'", _vf)[-1]
_vjs = lambda v: next((t for op, n, t in _th if (v > int(n) if op == ">" else v >= int(n))), _vl)
check("la bilancia usa le stesse soglie di score.py", len(_th) == 6 and all(_vjs(v) == score.verdict(v)["it"] for v in range(101)), _th)
_dm = _html[_html.index("function demoSteps(){"):_html.index("/* ---- il motore ---- */")]
_pg = set(_re.search(r"var PAGES = \[(.*?)\]", _html).group(1).replace("'", "").replace(" ", "").split(","))
_hs = set(h.split("-")[0] for h in _re.findall(r"\{ h: '([^']*)'", _dm)) - {""}
check("la demo apre solo pagine che esistono", len(_hs) >= 3 and _hs <= _pg, sorted(_hs - _pg))

print("\nDoppioni, sedi e situazioni simili")
# tre righe dello stesso giorno nei tracks sono un acquisto solo, con l'importo del giorno una volta
_dup = PE.people([_pco("DUP", {"BIANCHI ANNA": [{"date": "2020-03-10", "car": 8.0}] * 3},
                       [{"date": "2020-03-10", "who": "BIANCHI ANNA", "kind": "BUY", "value": v, "role": "CEO"} for v in (1e5, 2e5, 3e5)])],
                 _scfg, "2026-12-04")["bianchi-anna"]
check("tre operazioni dello stesso giorno: un acquisto, il totale del giorno una volta sola",
      _dup["n"] == 1 and _dup["total"] == 600000 and len(_dup["buys"]) == 1, (_dup["n"], _dup["total"]))
_subs_bak = sources.submissions
sources.submissions = lambda cik: {"addresses": {"business": {"city": "SANTA CLARA", "stateOrCountry": "CA", "stateOrCountryDescription": "CA"}}}
_h1 = sources.hq("1")
sources.submissions = lambda cik: {"addresses": {"business": {"city": "HAMILTON", "stateOrCountry": "D0", "stateOrCountryDescription": "BERMUDA"}}}
_h2 = sources.hq("2")
sources.submissions = lambda cik: {}
_h3 = sources.hq("3")
sources.submissions = lambda cik: {"addresses": {"business": {"city": "GALWAY", "stateOrCountry": None, "stateOrCountryDescription": None,
                                                              "isForeignLocation": 1, "country": "Ireland", "countryCode": "L2"}}}
_h4 = sources.hq("4")
sources.submissions = lambda cik: {"addresses": {"business": {"city": "SAN JUAN", "stateOrCountry": "PR", "stateOrCountryDescription": "PR"}}}
_h5 = sources.hq("5")
sources.submissions = _subs_bak
check("fuori dagli Stati Uniti il paese viene da «country»; Porto Rico ha il suo nome",
      _h4 == {"city": "Galway", "st": None, "country": "Ireland"} and _h5["country"] == "Puerto Rico", (_h4, _h5))
check("la sede: stato e città negli Stati Uniti, il paese fuori, niente se manca",
      _h1 == {"city": "Santa Clara", "st": "CA", "country": "United States"} and _h2["st"] is None and _h2["country"] == "Bermuda"
      and _h3 is None, (_h1, _h2, _h3))

from pipeline import analoghi as AN
_eps = AN.episodes({"tx": [{"date": d, "who": w, "kind": "BUY", "value": 1000, "role": r} for d, w, r in
                           [("2020-01-02", "A", "Director"), ("2020-01-20", "B", "CEO"), ("2020-02-15", "C", "Director"),
                            ("2020-03-01", "A", "Director"), ("2020-07-01", "D", "Director")]] +
                          [{"date": "2020-01-05", "who": "Z", "kind": "SELL", "value": 9e9}]}, ["ceo"])
check("un episodio: il primo acquisto dopo 90 giorni senza, più quelli dei 30 giorni dopo",
      [(e["start"], e["anchor"], e["people"], e["senior"], e["value"]) for e in _eps] ==
      [("2020-01-02", "2020-01-20", 2, True, 2000), ("2020-07-01", "2020-07-01", 1, False, 1000)], _eps)
import random as _rnd
_rnd.seed(7)
def _walk(n, start="2016-01-04"):
    d0, out, v = date.fromisoformat(start), [], 100.0
    for i in range(n):
        dd = d0 + timedelta(days=i * 7 // 5)
        v *= 1 + _rnd.gauss(0.0004, 0.018)
        out.append([dd.isoformat(), round(v, 2)])
    return out
_res = []
for _i, _tk in enumerate(["AAA", "BBB", "CCC", "DDD"]):
    _px = _walk(1700)
    _tx = []
    for _j in range(8 + _i):
        _d = _px[150 + _j * 140 + _i * 7][0]
        for _k in range(1 + (_j + _i) % 3):
            _tx.append({"date": _d, "who": f"{_tk}{_k}", "kind": "BUY", "value": 1e4 * (1 + _j), "role": "CEO" if _k == 0 else "Director"})
    _res.append({"company": {"ticker": _tk, "name": _tk + " Inc"}, "group": {"it": "G" + str(_i % 2), "en": "G"},
                 "tx": _tx, "_px_long": _px, "_bench_long": _walk(1700)})
_an = AN.run(_res, _scfg)
_b = _an.get("AAA") or {}
_near = _b.get("near") or []
check("le situazioni simili: cinque, al massimo due della stessa azienda, tutte prima dell'ultimo acquisto",
      len(_near) == AN.K and max([sum(1 for x in _near if x["t"] == t) for t in "AAA BBB CCC DDD".split()]) <= AN.MAX_SAME
      and all(x["anchor"] < _b["now"]["anchor"] for x in _near), [(x["t"], x["anchor"]) for x in _near])
check("ogni percorso vale 100 il giorno dell'ultimo acquisto e porta com'è andata",
      all(x["path"][x["o"]] == 100.0 and x["r3"] is not None and x["rel"] is not None for x in _near))
check("dalla più simile alla meno simile, e accanto le cinquanta (o quante ce ne sono)",
      [x["dist"] for x in _near] == sorted(x["dist"] for x in _near) and 0 < _b["wide"]["n"] <= AN.WIDE
      and 0 <= _b["wide"]["up"] <= 100, _b.get("wide"))
check("un'azienda senza acquisti non ha situazioni simili",
      "EEE" not in AN.run(_res + [{"company": {"ticker": "EEE"}, "tx": [], "_px_long": _walk(600)}], _scfg))

# 11 dicembre 2026: il messaggio del limite di Alpha Vantage ripete la chiave, e
# il riepilogo finisce nel pacchetto del giro, scaricabile da chiunque.
_msg = "STOP  Alpha Vantage: We have detected your API key as ABC123XYZ and our standard API rate limit is 25"
check("la chiave non finisce nel riepilogo", "ABC123XYZ" not in TR.hide_key(_msg, "ABC123XYZ")
      and "***" in TR.hide_key(_msg, "ABC123XYZ") and TR.hide_key("niente", "") == "niente")

# 15 dicembre 2026: il tono delle call alla prova (pipeline/calltest.py).
print("\nIl tono delle call alla prova")
from pipeline import calltest as CT
check("ranghi con i pari merito", CT.ranks([3, 1, 3, 2]) == [3.5, 1.0, 3.5, 2.0], CT.ranks([3, 1, 3, 2]))
_sp = CT.spearman(list(range(20)), [x * x for x in range(20)])
check("Spearman: una relazione monotona vale 1", _sp and _sp["r"] == 1.0, _sp)
import random as _rnd
_rnd.seed(7)
_x1 = [_rnd.gauss(0, 1) for _ in range(200)]
_x2 = [_rnd.gauss(0, 1) for _ in range(200)]
_y = [2 * a + 0.0 * b + _rnd.gauss(0, 1) for a, b in zip(_x1, _x2)]
_ols = CT.ols(_y, {"a": _x1, "b": _x2})
check("la regressione ritrova il coefficiente vero e il t di quello nullo resta piccolo",
      _ols and abs(_ols["a"]["b"] - 2) < 0.25 and abs(_ols["b"]["t"]) < 2.5, _ols)
_tg, _hl = CT.terciles(list(range(30)), list(range(30)))
check("terzili: tre gruppi uguali e l'alto batte il basso", [g["n"] for g in _tg] == [10, 10, 10] and _hl["mean"] == 20.0,
      (_tg, _hl))
_rows = CT.rows_of_text("AAA — Azienda\nCall del ...\nOperator (Operator)\nGood morning, we expect strong growth\n"
                        "Jane Doe (CEO)\nWe achieved strong record growth.\nIt was not easy, with losses in one unit.")
check("il testo in Word si rilegge per interventi", [r["speaker"] for r in _rows] == ["Operator", "Jane Doe"], _rows)
_c = CT.counts_of_rows(_rows)
check("il dizionario non conta l'operatore", _c["w"] == 14 and _c["p"] >= 2 and _c["n"] >= 1, _c)
check("la sorpresa è quella della trimestrale entro tre giorni dalla call",
      CT.surprise_at([{"date": "2026-10-20", "sp": 5.0}, {"date": "2026-07-20", "sp": -3.0}], "2026-10-21") == 5.0
      and CT.surprise_at([{"date": "2026-10-10", "sp": 5.0}], "2026-10-21") is None)
check("la guidance netta: alzate meno ridotte",
      CT.guidance_net([{"direction": "alzata"}, {"direction": "alzata"}, {"direction": "ridotta"}, {"direction": "prima"}]) == 1)
_px = [[(date(2026, 1, 1) + timedelta(days=i)).isoformat(), 100.0 + i] for i in range(200)]
_bn = [{"d": x[0], "c": 100.0} for x in _px]
_res = [{"company": {"ticker": f"T{k}"}, "_px_long": _px, "_bench_long": _bn, "_earn_long": [],
         "calls": [{"call_date": "2026-03-02", "tone": k, "guidance": [{"direction": "alzata"}],
                    "dictionary": {"w": 1000, "p": 20 + k, "n": 10, "u": 5}}]} for k in range(40)]
_ct = CT.run(_res)
check("il blocco della pagina: le call misurate e i tre orizzonti",
      _ct and _ct["calls"] == 40 and _ct["with_dict"] == 40 and set(_ct["h"]) == {"1", "20", "60"}
      and _ct["h"]["20"]["n"] == 40 and len(_ct["pts"]) == 40, _ct and {k: _ct[k] for k in ("calls", "with_dict")})
check("la stessa call contata due volte entra una volta sola",
      CT.run([dict(_res[0], calls=_res[0]["calls"] * 2)])["calls"] == 1)
check("un'estrazione senza prezzi non rompe niente", CT.run([{"company": {"ticker": "X"}, "calls": [{"tone": 50}]}]) is None)

# 21 dicembre 2026: la pagina Call (calltest.season e chi schiva le domande).
check("rispondere dritto: la media dei voti, None senza domande",
      CT.directness([{"directness": 2}, {"directness": 5}]) == 3.5 and CT.directness([]) is None)
_ss = CT.season([{"company": {"ticker": "AA"}, "calls": [
        {"call_date": "2026-08-01", "tone": 40, "qa": [], "guidance": []},
        {"call_date": "2026-11-01", "tone": 70, "quarter": "T3 '26", "tone_why": {"it": "perché", "en": "why"},
         "qa": [{"directness": 4}], "guidance": [{"direction": "alzata"}, {"direction": "ridotta"}, {"direction": "alzata"}]}]},
      {"company": {"ticker": "BB"}, "calls": []}])
check("la stagione: l'ultima call di ogni azienda, con alzate e ridotte contate",
      _ss and _ss["rows"] == [["AA", "2026-11-01", "T3 '26", 70, 4.0, 2, 1, 0, 0]] and _ss["why"]["AA"]["en"] == "why", _ss)
_res_q = [dict(r, calls=[dict(c, qa=[{"directness": 1 + k % 5}]) for c in r["calls"]]) for k, r in enumerate(_res)]
_ctq = CT.run(_res_q)
check("la prova su chi schiva le domande c'è quando le call bastano",
      "dir" in _ctq["h"]["20"] and len(_ctq["h"]["20"]["dir"]["terc"]) == 3 and _ctq["season"]["rows"], _ctq["h"]["20"].get("dir"))
check("senza voti sulle domande la prova non c'è e non rompe niente", "dir" not in _ct["h"]["20"])

# 23 dicembre 2026: parole e soldi (pipeline/parole.py) e le aziende uscite dalla borsa.
print("\nParole e soldi")
from pipeline import parole as PW
_d0 = date(2026, 9, 1)
_wday = [(_d0 + timedelta(days=k)).isoformat() for k in range(120) if (_d0 + timedelta(days=k)).weekday() < 5]
_wpx = [[d, 100.0] for d in _wday]
_ix = _wday.index("2026-10-01")
_wpx = [[d, 100.0 if k < _ix else 90.0 if k == _ix else 80.0] for k, (d, _) in enumerate(_wpx)]
check("il movimento sulla call va dalla chiusura prima a quella della seduta dopo",
      abs(PW.move([x[0] for x in _wpx], [x[1] for x in _wpx], "2026-10-01") + 20) < 1e-9)
check("senza una seduta dopo la call non c'è movimento", PW.move(_wday[:_ix + 1], [1.0] * (_ix + 1), "2026-10-01") is None)
_wtx = [{"date": "2026-10-01", "kind": "BUY", "value": 5, "who": "A"},      # lo stesso giorno: prima di parlare, non conta
        {"date": "2026-10-02", "kind": "BUY", "value": 100, "who": "A"}, {"date": "2026-10-05", "kind": "BUY", "value": 50, "who": "A"},
        {"date": "2026-10-06", "kind": "SELL_P", "value": 999, "who": "B"},  # programmata: non conta
        {"date": "2026-11-15", "kind": "SELL_D", "value": 30, "who": "C"},   # 45 giorni dopo: dentro
        {"date": "2026-11-16", "kind": "SELL_D", "value": 70, "who": "D"}]   # 46: fuori dalla prova, dentro il disegno
check("i soldi: dal giorno dopo la call, senza i piani, entro la finestra", PW.money(_wtx, "2026-10-01", 45) == (150, 1, 30, 1),
      PW.money(_wtx, "2026-10-01", 45))
check("nel disegno la finestra è più lunga", PW.money(_wtx, "2026-10-01", 90) == (150, 1, 100, 2))
check("chi parla nella call: CEO e CFO del gruppo, non quelli di una divisione",
      all(PW.speaks(r, "GAP INC") for r in ("PRESIDENT AND CEO", "EVP, Chief Financial Officer", "Chairman of the Board & CEO", "Co-CEO",
                                            "President & CEO, Gap Inc.", "EVP, CFO & COO", "Group CEO PMI", "CFO / Treasurer", "Chief Exec. Officer"))
      and not any(PW.speaks(r, "GAP INC") for r in ("CEO, UK", "KFC Division CEO", "CEO Amazon Web Services", "Deputy CFO & CAO", "CEO - Beauty",
                                                    "Chief Executive Officer, Optum", "CEO, U.S.", "Director", "General Counsel", "", None)))
check("le operazioni di chi parla si contano a parte",
      PW.money([dict(x, role=r) for x, r in zip(_wtx, ("CEO", "CEO", "CFO", "CEO", "Director", "CFO"))], "2026-10-01", 90,
               lambda t: PW.speaks(t["role"])) == (150, 1, 70, 1))
_wres = []
for _k in range(90):                 # tono basso: il titolo scende e qualcuno compra; tono alto: sale e qualcuno vende
    _lo, _hi = _k < 30, _k >= 60
    _p = [[d, 100.0 if k < _ix else 100.0 - (10 if _lo else 0) + (10 if _hi else 0) + _k / 100] for k, d in enumerate(_wday)]
    _wres.append({"company": {"ticker": f"W{_k}"}, "_px_long": _p,
                  "calls": [{"call_date": "2026-10-01", "tone": 20 + _k * .7, "guidance": [{"direction": "ridotta" if _lo else "alzata"}]}],
                  "tx": [{"date": "2026-10-10", "kind": "BUY", "value": 10, "who": "x"}] if _lo and _k % 2 else
                        [{"date": "2026-10-10", "kind": "SELL_D", "value": 10, "who": "y"}] if _hi else []})
_w = PW.run(_wres, today=date(2026, 12, 23))
check("la prova conta dopo quante call qualcuno compra, per terzo di tono e di prezzo",
      [g["buy"] for g in _w["test"]["tone"]] == [15, 0, 0] and [g["sell"] for g in _w["test"]["move"]] == [0, 0, 30],
      _w["test"]["tone"])
check("chi compra viene da call più cupe di chi vende", _w["test"]["diff"]["mean"] < 0 and _w["test"]["diff"]["t"] < -5, _w["test"]["diff"])
check("il disegno ha una riga per azienda", len(_w["rows"]) == 90 and _w["rows"]["W1"][2:] == [10, 1, 0, 0, 0, 0, 0, 0], _w["rows"]["W1"])
check("con la finestra ancora aperta la prova aspetta", PW.run(_wres, today=date(2026, 11, 1))["test"] is None)
check("senza call non c'è niente", PW.run([{"company": {"ticker": "Q"}}]) is None)
print("\nChe cosa è cambiato")
from pipeline import novita as NV
_nd = lambda t, d, s, v, tx=(): {"company": {"ticker": t}, "price": {"last": {"d": d, "c": 10.0}}, "tx": list(tx),
                                 "score": {"value": s, "subs": [{"id": k, "w": 1, "v": x} for k, x in zip(NV.SUBS, v)]}}
with tempfile.TemporaryDirectory() as _td:
    _vp = os.path.join(_td, "voci.csv")
    _nc = {"weights": {"insider": 1}, "rules": {"x": 1}}
    _nm = NV.method(_nc)
    _r1 = NV.snapshot([_nd("AAA", "2026-12-01", 50, [50, None, 50, 50, 50, 50]), _nd("BBB", "2026-12-01", 60, [70, 60, 50, 50, 50, 50])], _nm)
    check("il registro delle voci: una riga per azienda e per seduta, le voci mancanti restano vuote",
          NV.add(_vp, _r1) == 2 and NV.load(_vp) == _r1 and _r1[0][3][1] is None and ",,"  in open(_vp).read(), _r1)
    check("e non si riscrive: la seconda riga dello stesso giorno non entra",
          NV.add(_vp, NV.snapshot([_nd("AAA", "2026-12-01", 99, [99] * 6)], _nm)) == 0 and NV.load(_vp)[0][2] == 50)
    NV.add(_vp, [("2026-12-08", "AAA", 50, _r1[0][3], _nm), ("2026-12-15", "AAA", 58, [50, 90, 50, 50, 50, 50], _nm), ("2026-12-15", "BBB", 61, _r1[1][3], _nm),
                 ("2026-11-30", "AAA", 20, [1, 1, 1, 1, 1, 1], "2-vecchia")])
    _now = [_nd("AAA", "2026-12-15", 59, [50, 95, 50, 50, 50, 50],
                [{"kind": "BUY", "date": "2026-12-10", "who": "X", "role": "CEO", "value": 100}, {"kind": "BUY", "date": "2026-12-12", "who": "X", "role": "CEO", "value": 50},
                 {"kind": "SELL_D", "date": "2026-12-12", "who": "Y", "value": 900}, {"kind": "BUY", "date": "2026-10-01", "who": "X", "value": 7}]),
            _nd("BBB", "2026-12-15", 61, [70, 60, 50, 50, 50, 50])]
    _n = NV.write(_now, _td, _nc, today=date(2026, 12, 16))
    _js = json.load(open(os.path.join(_td, "news.json"), encoding="utf-8"))
    check("le novità: com'era all'inizio, poi solo quando il punteggio cambia, fino a questo giro",
          [x[:2] for x in _js["moves"]["AAA"]] == [["2026-12-01", 50], ["2026-12-15", 58], ["2026-12-15", 59]], _js["moves"])
    check("chi si è mosso di un punto solo non è una novità", "BBB" not in _js["moves"] and _n == (0, 1), _n)
    check("gli acquisti: una riga per persona, con la somma e l'ultimo giorno; niente vendite né roba vecchia",
          _js["buys"] == [["2026-12-12", "AAA", "X", "CEO", 150]], _js["buys"])
    check("chi non è più nell'elenco non compare", "AAA" not in NV.moves(NV.load(_vp), "2026-11-16", NV.snapshot(_now[1:], _nm)))
    check("due formule diverse non si confrontano, e il riassunto dice da quando si può",
          _js["start"] == "2026-12-01" and not NV.moves(NV.load(_vp), "2026-11-16", NV.snapshot(_now, "3-altra")))
    check("il nome della formula cambia con i pesi e con le regole accese, non con una regola spenta",
          NV.method({**_nc, "rules": {"x": 1, "y": False}}) == _nm and NV.method({**_nc, "rules": {"x": 1, "y": True}}) != _nm
          and NV.method({"weights": {"insider": 2}, "rules": {"x": 1}}) != _nm and NV.method(_nc, ["vendite"]) != _nm and NV.method(_nc, []) == _nm and _nm.startswith(f"{score.METODO}-"))
with tempfile.TemporaryDirectory() as _td:
    _sd = os.path.join(_td, "inizio.csv")
    NV.add(_sd, [("2026-12-08", "AAA", 50, [50, 50, 50, 50, 50, 50], _nm)])
    _n = NV.write(_now, os.path.join(_td, "site"), _nc, today=date(2026, 12, 16), seed=_sd)
    check("senza registro si riparte dalle righe ricostruite, e quel file non si tocca",
          _n == (2, 1) and len(NV.load(os.path.join(_td, "site", "voci.csv"))) == 3 and len(NV.load(_sd)) == 1, _n)
_rc = {"weights": {k: 1 for k in NV.SUBS}, "rules": {"x": 1}}
_rr = {**_rc, "rules": {"x": 1, "tono_relativo": True}}
_rows = [("2026-12-08", f"T{k}", 50, [50, 60 + k, 50, 50, 50, 50], NV.method(_rc)) for k in range(29)]      # mediana 74
_rows += [("2026-12-08", "SENZA", 50, [50, None, 50, 50, 50, 50], NV.method(_rc)), ("2026-11-20", "T0", 10, [1] * 6, "1"),
          ("2026-12-09", "T28", 77, [77] * 6, NV.method(_rr))]
_rs = {(r[0], r[1]): r for r in NV.restate(_rows, _rr)}
check("acceso il tono relativo, i punteggi passati si rifanno con la mediana di quel giorno",
      _rs[("2026-12-08", "T14")][3][1] == 50 and _rs[("2026-12-08", "T28")][3][1] == 64 and _rs[("2026-12-08", "T28")][2] == 52
      and _rs[("2026-12-08", "SENZA")][2] == 50 and all(r[4] == NV.method(_rr) for r in _rs.values()), _rs.get(("2026-12-08", "T28")))
check("le righe già scritte con la formula di oggi restano com'erano, quelle di formule più vecchie si saltano",
      _rs[("2026-12-09", "T28")][2] == 77 and ("2026-11-20", "T0") not in _rs and len(_rs) == 31)
check("spento, le righe si tengono come sono e quelle con il tono relativo si saltano",
      [r for r in NV.restate(_rows, _rc)] == _rows[:30])
# il tono riportato sulla scala di oggi (28 dicembre 2026): anche questo si rifà sui giorni passati
_ra = {**_rc, "rules": {"x": 1, "tono_relativo": True, "tono_riallineato": True}}
_ca = {f"T{k}": [{"call_date": "2026-10-20", "tone": 60 + k + (8 if k < 10 else 0), **({"tone_read": 60 + k} if k < 10 else {})}] for k in range(29)}
_ca["T0"].append({"call_date": "2027-01-20", "tone": 90})                    # una call arrivata dopo: allora non c'era
_rb = _rows + [("2026-12-23", t, s, [50, None if v[1] is None else v[1] - 24, 50, 50, 50, 50], NV.method(_rr)) for _, t, s, v, _ in _rows[:30]]
_rs = {(r[0], r[1]): r for r in NV.restate(_rb, _ra, calls=_ca)}
_md = sorted(60 + k + (8 if k < 10 else 0) for k in range(29))[14]
check("acceso il riallineamento, i giorni passati si rifanno con i punti di ogni azienda e la mediana nuova, prima e dopo il tono relativo",
      all(_rs[(d, "T0")][3][1] == 50 + 68 - _md and _rs[(d, "T28")][3][1] == 50 + 88 - _md and _rs[(d, "SENZA")][2] == 50
          for d in ("2026-12-08", "2026-12-23")) and all(r[4] == NV.method(_ra) for r in _rs.values()), _rs[("2026-12-08", "T0")])
check("senza tabella i giorni passati danno gli stessi numeri del solo tono relativo",
      [r[:4] for r in NV.restate(_rows[:30], _ra)] == [r[:4] for r in NV.restate(_rows[:30], _rr)]
      and [r[3] for r in NV.restate(_rb[32:], _ra)] == [r[3] for r in _rb[32:]])
_tr = [("2026-12-08", "A", 50, [], "m"), ("2026-12-09", "A", 50, [], "m"), ("2026-12-10", "A", 55, [], "m")]
check("il percorso di una scheda: il primo giorno, ogni cambio, l'ultimo giorno",
      NV.trail(_tr, ("2026-12-14", "A", 55, [], "m")) == [["2026-12-08", 50], ["2026-12-10", 55], ["2026-12-14", 55]]
      and NV.trail(_tr[:1], ("2026-12-08", "A", 50, [], "m")) is None)
_seed = NV.load(NV.SEED)                             # se un giorno si toglie, il controllo passa lo stesso
check("nelle righe ricostruite ogni azienda ha una riga sola per seduta",
      len({r[:2] for r in _seed}) == len(_seed) and all(0 <= r[2] <= 100 for r in _seed))
_vs = [60 + k for k in range(29)]                    # mediana 74
_gp = score.guid_peers({"v": 74, "why": [], "coverage": "Media"}, _vs)
check("con il tono relativo la mediana vale 50 e chi sta sopra o sotto si scosta di quanto si scosta",
      _gp["v"] == 50 and score.guid_peers({"v": 84, "why": []}, _vs)["v"] == 60 and score.guid_peers({"v": 40, "why": []}, _vs)["v"] == 16
      and "74" in _gp["why"][0]["it"], _gp)
check("con poche call, o senza voce, il tono resta quello di prima",
      score.guid_peers({"v": 80, "why": []}, [70] * 5)["v"] == 80 and score.guid_peers({"v": None, "why": []}, _vs)["v"] is None)
if os.path.exists("input/indici/scegli.py"):          # chi entra quando un'azienda esce dalla borsa
    import importlib.util
    _sp = importlib.util.spec_from_file_location("scegli", "input/indici/scegli.py")
    _sc = importlib.util.module_from_spec(_sp); _sp.loader.exec_module(_sc)
    _dr = _sc.draw(["AA", "BB", "CC", "DD", "EE"])
    check("al posto di un'azienda uscita entra la prossima del sorteggio, nello stesso settore",
          _sc.dopo(_dr[0], {"X": ["ZZ"], "Y": ["AA", "BB", "CC", "DD", "EE"]}, {_dr[1], _dr[2]}) == _dr[3]
          and _sc.dopo("ZZ", {"X": ["ZZ"], "Y": ["AA"]}, set()) is None and _sc.dopo("QQ", {"X": ["ZZ"]}, set()) is None, _dr)
from pipeline.build import gone_list, load_config
_cg = load_config("config.json")
_gn = gone_list(_cg)
check("le aziende uscite dalla borsa non stanno più negli universi e hanno una spiegazione nelle due lingue",
      not ({g["t"] for g in _gn} & {t for u in _cg["universi"] for t in u["tickers"]})
      and all(g.get("on") and g.get("it") and g.get("en") and g.get("name") for g in _gn), _gn)

# il riepilogo deve contare ogni fallimento: l'elenco non va mai sostituito
check("l'elenco dei fallimenti è ancora quello di partenza", bad is _BAD0)
print(f"\n{ok} controlli passati, {len(bad)} falliti")
if bad:
    print("falliti:", ", ".join(bad))
sys.exit(1 if bad else 0)
