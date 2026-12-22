"""Gli insider come persone: chi compra bene, e se chi ha comprato bene continua.

Il punteggio di un'azienda pesa ogni acquisto con la storia di chi lo fa
(rules.track_records e rules.track_multiplier): chi in passato ha comprato
prima di un rialzo conta di più. Qui la stessa storia diventa una pagina,
"Gli insider", con due cose.

1. **Le persone.** Ogni insider che ha comprato almeno una volta, con le sue
   aziende, i suoi acquisti e come sono andati: il rendimento del titolo
   meno quello del settore nelle 60 sedute dopo (lo stesso numero di
   rules.abnormal_return). Lo stesso nome in due aziende è la stessa persona:
   gli amministratori siedono spesso in più consigli.
2. **La prova.** Il moltiplicatore della formula presuppone che la bravura
   duri: chi ha indovinato prima indovina ancora. Questo è da dimostrare,
   non da credere. Per ogni campagna di una persona si guarda soltanto ciò
   che si sapeva il giorno in cui è cominciata (le campagne precedenti già
   misurate, cioè finite da almeno HORIZON_DAYS giorni) e si divide in tre:
   chi non ha ancora un passato, chi l'ha positivo, chi l'ha negativo. Poi si
   confronta come vanno le campagne nuove di ciascun gruppo. L'errore
   standard è raggruppato per persona: le campagne della stessa persona non
   sono indipendenti.

Le campagne sono quelle di rules.person_campaigns: acquisti entro 90 giorni
dal primo diventano un rendimento solo, la loro media. Dieci acquisti in tre
settimane non sono dieci prove.
"""
import re
import unicodedata
from datetime import date, timedelta

from . import rules

CAMPAIGN_DAYS = 90     # come rules.person_campaigns
HORIZON_DAYS = 91      # quando una campagna è misurata: 60 sedute sono circa 87 giorni
MIN_PRIOR = 2          # campagne già misurate perché una persona abbia "un passato"
PRIOR = 3              # la prudenza della media, come rules.track_multiplier
RECENT_DAYS = 90       # "compra adesso"


def key(name):
    """'COXE TENCH', 'Coxe  Tench' -> 'coxe-tench': lo stesso nome, la stessa persona,
    e un pezzo di indirizzo del sito (solo lettere, cifre e trattini)."""
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def pretty(name):
    """'COXE TENCH' -> 'Coxe Tench'. Un nome già scritto misto resta com'è."""
    n = " ".join((name or "").split())
    if n.isupper() or n.islower():
        n = " ".join(w if len(w) <= 2 and w.upper() in ("II", "IV", "JR", "SR") else w.capitalize() for w in n.split())
        n = re.sub(r"\b(Ii|Iii|Iv)\b", lambda m: m.group(0).upper(), n)
        n = re.sub(r"\bMc([a-z])", lambda m: "Mc" + m.group(1).upper(), n)
    return n


def campaigns(buys):
    """[{date, car, t, value}] di una persona -> [{d, end, car, n, t, value}] in ordine.

    Come rules.person_campaigns ma tiene le date: la prova deve sapere quando una
    campagna è cominciata e quando è diventata misurabile.
    """
    out = []
    for x in sorted(buys, key=lambda x: x["date"]):
        if out and (date.fromisoformat(x["date"]) - date.fromisoformat(out[-1]["d"])).days <= CAMPAIGN_DAYS:
            c = out[-1]
            c["_cars"].append(x["car"])
            c["end"] = x["date"]
            c["value"] += x.get("value") or 0
            c["_t"].add(x["t"])
        else:
            out.append({"d": x["date"], "end": x["date"], "_cars": [x["car"]],
                        "value": x.get("value") or 0, "_t": {x["t"]}})
    for c in out:
        cars = c.pop("_cars")
        c["car"] = round(sum(cars) / len(cars), 2)
        c["n"] = len(cars)
        c["t"] = sorted(c.pop("_t"))
    return out


def known(c, day):
    """La campagna `c` era già misurata il giorno `day`?"""
    return (date.fromisoformat(day) - date.fromisoformat(c["end"])).days >= HORIZON_DAYS


def shrunk(cars):
    """La media con la prudenza di rules.track_multiplier: con pochi casi va verso zero."""
    return round(sum(cars) / (len(cars) + PRIOR), 2) if cars else 0.0


def progress(px, bench, day, horizon=60):
    """Una scommessa ancora aperta: come sta andando, sulla stessa misura del giudizio finale.

    -> [titolo meno settore finora in punti percentuali, sedute passate], o None se i
    prezzi non ci sono. È un parziale e resta tale: non entra in nessuna statistica
    (vedi rules._ret). Serve alla pagina «Il cielo».
    """
    pm = {p["d"]: p["c"] for p in px if p["c"]}
    bm = {p["d"]: p["c"] for p in bench if p["c"]}
    days = sorted(d for d in pm if d in bm and d >= day[:10])
    if not days or (date.fromisoformat(days[0]) - date.fromisoformat(day[:10])).days > rules.START_GAP_DAYS:
        return None
    n = len(days) - 1
    if n > horizon:
        return None
    a, z = days[0], days[-1]
    return [round((pm[z] / pm[a] - bm[z] / bm[a]) * 100, 2), n]


def people(results, cfg, today=None):
    """Le aziende -> {chiave: persona}. Gli acquisti misurati vengono da tracks;
    ruolo e importo dalle operazioni (tx), che hanno anche gli acquisti troppo
    recenti per essere misurati."""
    today = today or date.today().isoformat()
    titles = cfg["rules"]["senior_titles"]
    out = {}
    for d in results:
        tk = d["company"]["ticker"]
        val, role = {}, {}
        for t in d.get("tx") or []:
            if t.get("kind") != "BUY":
                continue
            k = (key(t["who"]), t["date"][:10])
            val[k] = val.get(k, 0) + (t.get("value") or 0)
            role[key(t["who"])] = (t.get("role") or "", rules.is_senior(t, titles), t["who"])
        measured = set()
        for who, tr in (d.get("tracks") or {}).items():
            p = out.setdefault(key(who), {"name": pretty(who), "co": {}, "buys": [], "pending": []})
            for b in tr["buys"]:
                # tracks ha una riga per operazione: tre righe dello stesso giorno sono un
                # acquisto solo, che val[] conta già per intero (prima l'importo si triplicava)
                if (key(who), b["date"]) in measured:
                    continue
                p["buys"].append({"date": b["date"], "car": b["car"], "t": tk,
                                  "value": round(val.get((key(who), b["date"]), 0))})
                measured.add((key(who), b["date"]))
            p["co"].setdefault(tk, {"role": "", "senior": False})
        px = bench = None
        done = {}
        for (k, dd), v in val.items():
            if (k, dd) in measured:
                continue
            if px is None:
                px = [{"d": x[0], "c": x[1]} for x in (d.get("_px_long") or [])]
                bench = d.get("_bench_long") or []
            if dd not in done:
                done[dd] = progress(px, bench, dd)
            r = role.get(k)
            p = out.setdefault(k, {"name": pretty(r[2] if r else k), "co": {}, "buys": [], "pending": []})
            p["pending"].append({"date": dd, "t": tk, "value": round(v), "so_far": done[dd]})
            p["co"].setdefault(tk, {"role": "", "senior": False})
        for k, r in role.items():
            if k in out and tk in out[k]["co"]:
                out[k]["co"][tk] = {"role": r[0], "senior": r[1]}
    recent = (date.fromisoformat(today) - timedelta(days=RECENT_DAYS)).isoformat()
    for k, p in out.items():
        cs = campaigns(p["buys"])
        cars = [c["car"] for c in cs]
        p["camps"] = cs
        p["n"] = len(p["buys"])
        p["nc"] = len(cs)
        p["avg"] = round(sum(cars) / len(cars), 2) if cars else None
        p["score"] = shrunk(cars)
        p["hit"] = round(sum(1 for x in cars if x > 0) / len(cars) * 100) if cars else None
        dates = [b["date"] for b in p["buys"]] + [b["date"] for b in p["pending"]]
        p["last"] = max(dates) if dates else None
        p["now"] = bool(p["last"] and p["last"] >= recent)
        p["total"] = round(sum(b["value"] for b in p["buys"]) + sum(b["value"] for b in p["pending"]))
    return out


# ----------------------------------------------------------------- la prova
def _clustered(rows):
    """[(persona, valore)] -> (media, errore standard raggruppato per persona, n, persone)."""
    if len(rows) < 2:
        return None
    m = sum(v for _, v in rows) / len(rows)
    by = {}
    for who, v in rows:
        by[who] = by.get(who, 0.0) + (v - m)
    g = len(by)
    if g < 2:
        return None
    var = sum(s * s for s in by.values()) / len(rows) ** 2 * g / (g - 1)
    return m, var ** 0.5, len(rows), g


def persistence(ppl):
    """Le campagne nuove, divise per il passato che allora si conosceva.
    -> {first, good, bad: {n, people, mean, se, t}, diff: {mean, se, t}}."""
    groups = {"first": [], "good": [], "bad": []}
    for k, p in ppl.items():
        cs = p["camps"]
        for i, c in enumerate(cs):
            past = [x["car"] for x in cs[:i] if known(x, c["d"])]
            g = "first" if len(past) < MIN_PRIOR else ("good" if sum(past) / len(past) > 0 else "bad")
            groups[g].append((k, c["car"]))
    out = {}
    for g, rows in groups.items():
        r = _clustered(rows)
        out[g] = None if not r else {"n": r[2], "people": r[3], "mean": round(r[0], 2), "se": round(r[1], 2),
                                     "t": round(r[0] / r[1], 2) if r[1] else None}
    if out["good"] and out["bad"]:
        dm = out["good"]["mean"] - out["bad"]["mean"]
        se = (out["good"]["se"] ** 2 + out["bad"]["se"] ** 2) ** 0.5
        out["diff"] = {"mean": round(dm, 2), "se": round(se, 2), "t": round(dm / se, 2) if se else None}
    else:
        out["diff"] = None
    out["rules"] = {"min_prior": MIN_PRIOR, "horizon_days": HORIZON_DAYS, "campaign_days": CAMPAIGN_DAYS}
    return out


RULE_T = 2.0         # quanto deve essere netta la differenza perché il passato conti
RULE_N = 50          # campagne minime nel gruppo "passato positivo"


def track_rule(test):
    """La prova -> se il moltiplicatore storico della formula si applica.

    Si applica solo se le campagne di chi aveva un passato positivo vanno meglio
    di quelle di chi lo aveva negativo, con t >= RULE_T e almeno RULE_N campagne.
    """
    g, b, d = (test or {}).get("good"), (test or {}).get("bad"), (test or {}).get("diff")
    ok = bool(g and b and d and d["t"] is not None and d["mean"] > 0 and d["t"] >= RULE_T and g["n"] >= RULE_N)
    return {"apply": ok, "good": g and g["mean"], "bad": b and b["mean"], "diff": d and d["mean"],
            "t": d and d["t"], "n_good": g and g["n"], "n_bad": b and b["n"], "min_t": RULE_T}


# ----------------------------------------------------------------- per il sito
def site_file(ppl, today=None):
    """-> il contenuto di site/insiders.json: le persone in forma compatta.

    Ogni persona: k (indirizzo), name, co [[ticker, ruolo, apicale]], n, nc, avg,
    score, hit, last, now, total, b [[data, ticker, car, importo]] (gli acquisti
    misurati), p [[data, ticker, importo]] (quelli ancora da misurare, con in coda il
    parziale e le sedute passate quando i prezzi ci sono: vedi progress).
    """
    rows = []
    for k, p in ppl.items():
        rows.append({"k": k, "name": p["name"],
                     "co": [[t, c["role"], c["senior"]] for t, c in sorted(p["co"].items())],
                     "n": p["n"], "nc": p["nc"], "avg": p["avg"], "score": p["score"], "hit": p["hit"],
                     "last": p["last"], "now": p["now"], "total": p["total"],
                     "b": [[b["date"], b["t"], b["car"], b["value"]] for b in sorted(p["buys"], key=lambda b: b["date"])],
                     "p": [[b["date"], b["t"], b["value"]] + (b.get("so_far") or []) for b in sorted(p["pending"], key=lambda b: b["date"])]})
    rows.sort(key=lambda r: (-r["score"], r["name"]))
    return {"generated": today or date.today().isoformat(), "people": rows,
            "test": persistence(ppl)}


def summary(sf):
    """Il riassunto che va nell'indice: quante persone, la prova, i migliori che comprano adesso."""
    ps = sf["people"]
    good_now = [p for p in ps if p["now"] and p["nc"] >= MIN_PRIOR and p["score"] > 0]
    return {"people": len(ps), "measured": sum(1 for p in ps if p["nc"]), "rule": track_rule(sf["test"]),
            "multi": sum(1 for p in ps if len(p["co"]) > 1), "test": sf["test"],
            "now": [{"k": p["k"], "name": p["name"], "co": [c[0] for c in p["co"]], "score": p["score"],
                     "nc": p["nc"], "last": p["last"]} for p in good_now[:12]]}
