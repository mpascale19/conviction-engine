"""Parole e soldi: che cosa dicono i manager nelle call, e che cosa fanno dopo con i loro soldi.

La call trimestrale è l'unico momento in cui chi guida l'azienda parla in
pubblico e, pochi giorni dopo, può comprare o vendere azioni sul mercato. Qui si
mettono le due cose una accanto all'altra.

- **Le parole**: il tono della call, da 0 a 100, estratto dall'LLM.
- **I soldi**: gli acquisti sul mercato (BUY) e le vendite decise sul momento
  (SELL_D) di amministratori e dirigenti, dal giorno DOPO la call. Le vendite
  dei piani 10b5-1 non contano: sono state decise mesi prima della call.
- **Chi era al microfono**: fra chi compra e chi vende ci sono anche
  consiglieri e fondi che nella call non hanno detto una parola. Per questo si
  contano a parte le operazioni di CEO e CFO, che sono quelli che parlano.
- **Il prezzo**: quanto si è mosso il titolo sulla call, dalla chiusura prima a
  quella della seduta dopo. È il rendimento grezzo, non quello contro il
  settore, perché è quello che l'insider vede quando decide.

Due finestre, perché servono a due cose diverse:

- il disegno della pagina guarda l'ultima call di ogni azienda e le operazioni
  fino a oggi (al massimo SHOW giorni);
- la prova guarda tutte le call con almeno WINDOW giorni alle spalle e solo le
  operazioni dei primi WINDOW: così ogni call ha avuto lo stesso tempo.

Che cosa misura la prova: su cento call, dopo quante qualcuno ha comprato e
dopo quante qualcuno ha venduto, dividendo le call in tre gruppi uguali, prima
per tono e poi per movimento del titolo. In più la differenza di tono fra le
call seguite da acquisti netti e quelle seguite da vendite nette, e una
regressione in cui tono e prezzo corrono insieme.

**I limiti**, che la pagina dice: le call sono quasi tutte della stessa
stagione, quindi vivono la stessa borsa; una vendita ha mille ragioni che con
l'azienda non c'entrano (tasse, una casa, il patrimonio da diversificare).
"""
import re
from datetime import date, timedelta

from . import calltest

WINDOW = 45             # giorni dopo la call, per la prova
SHOW = 90               # giorni dopo la call, per il disegno
MIN_CALLS = 60          # sotto, niente prova

# CEO e CFO del gruppo: sono loro a parlare nella call. Il CEO di una divisione
# («CEO, UK», «KFC Division CEO», «CEO - Beauty») no: tolte le parole che stanno
# in qualunque titolo e quelle del nome dell'azienda, non deve restare niente.
MIC = re.compile(r"\b(?:co-?)?(?:ceo|cfo)\b|chief\s+exec\w*\.?\s+officer|chief\s+financial\s+officer", re.I)
PLAIN = set("""chief executive exec executives financial officer officers ceo cfo co coo cao cio pao pfo peo president pres
chairman chairwoman chairperson chair vice board bd bod cob of the and to member director directors evp svp sevp gevp sr
senior vp v p treasurer treas secretary interim founder cofounder principal accounting operating administrative finance
global group corporate controller ctlr strategy inc corp company plc ltd""".split())


def speaks(role, name=""):
    """Vero se il ruolo è quello di CEO o CFO del gruppo, cioè di chi parla nella call."""
    role = role or ""
    if not MIC.search(role):
        return False
    if re.search(r"\bgroup\s+(?:ceo|cfo|chief)", role, re.I):
        return True
    word = lambda s: set(re.findall(r"[a-z0-9]+", (s or "").lower().replace("co-", "co ")))
    return not (word(role) - PLAIN - word(name))


def _closes(d):
    """Le chiusure dell'azienda: ([date], [prezzi])."""
    s = d.get("_px_long") or (d.get("price") or {}).get("series") or []
    s = [x for x in s if x and x[1]]
    return [x[0] for x in s], [x[1] for x in s]


def move(dates, px, day):
    """Il movimento del titolo sulla call, in %: dalla chiusura prima a quella della seduta dopo, o None."""
    i = next((k for k, x in enumerate(dates) if x >= day), None)
    if not i or i + 1 >= len(px) or not px[i - 1]:
        return None
    if (date.fromisoformat(dates[i]) - date.fromisoformat(day)).days > 7:
        return None                      # la prima seduta utile è troppo lontana: buco nei prezzi
    return (px[i + 1] / px[i - 1] - 1) * 100


def money(tx, day, days, who=None):
    """Le operazioni dal giorno dopo la call a `days` giorni dopo: comprato, da quanti, venduto, da quanti.
    Con `who` contano solo le operazioni per cui la funzione dice di sì."""
    a = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    b = (date.fromisoformat(day) + timedelta(days=days)).isoformat()
    out = {"BUY": [0.0, set()], "SELL_D": [0.0, set()]}
    for t in tx or []:
        if t.get("kind") in out and a <= t["date"][:10] <= b and (who is None or who(t)):
            out[t["kind"]][0] += t.get("value") or 0
            out[t["kind"]][1].add(t.get("who"))
    (bv, bw), (sv, sw) = out["BUY"], out["SELL_D"]
    return round(bv), len(bw), round(sv), len(sw)


def rows(results, today):
    """Una riga per call con tono e data: le parole, il prezzo e i soldi dopo."""
    out, seen = [], set()
    for d in results:
        t, name = d["company"]["ticker"], d["company"].get("name")
        mic = lambda x, name=name: speaks(x.get("role"), name)
        dates, px = _closes(d)
        last = max((c.get("call_date") or "" for c in d.get("calls") or []), default="")
        for c in d.get("calls") or []:
            day, tone = (c.get("call_date") or "")[:10], c.get("tone")
            if not day or not isinstance(tone, (int, float)) or (t, day) in seen:
                continue
            seen.add((t, day))
            out.append({"t": t, "d": day, "tone": float(tone), "guid": calltest.guidance_net(c.get("guidance")),
                        "move": move(dates, px, day), "age": (today - date.fromisoformat(day)).days,
                        "last": day == last[:10],
                        "w": money(d.get("tx"), day, WINDOW), "s": money(d.get("tx"), day, SHOW),
                        "wm": money(d.get("tx"), day, WINDOW, mic), "sm": money(d.get("tx"), day, SHOW, mic)})
    return out


def _share(ev):
    """Dopo quante call qualcuno ha comprato, e dopo quante ha venduto."""
    return {"n": len(ev), "buy": sum(1 for e in ev if e["w"][0] > 0), "sell": sum(1 for e in ev if e["w"][2] > 0)}


def _thirds(ev, key):
    ev = sorted(ev, key=lambda e: e[key])
    n = len(ev)
    cut = [0, round(n / 3), round(2 * n / 3), n]
    return [dict(_share(ev[a:b]), **{"from": round(ev[a][key], 1), "to": round(ev[b - 1][key], 1)})
            for a, b in zip(cut, cut[1:])]


def _mean(ev, key):
    """Il tono medio delle call seguite da acquisti netti, da vendite nette e da niente, e la differenza fra le prime due."""
    g = {"buy": [], "sell": [], "none": []}
    for e in ev:
        g["buy" if e[key][0] > e[key][2] else "sell" if e[key][2] > e[key][0] else "none"].append(e["tone"])
    return ({k: {"n": len(v), "tone": round(sum(v) / len(v), 1) if v else None} for k, v in g.items()},
            calltest._diff(g["buy"], g["sell"]))


def test(ev):
    """La prova sulle call con la finestra intera, o None se sono poche."""
    ev = [e for e in ev if e["age"] >= WINDOW and e["move"] is not None]
    if len(ev) < MIN_CALLS:
        return None
    side = [(e["w"][0] > e["w"][2]) - (e["w"][2] > e["w"][0]) for e in ev]      # +1 comprano, -1 vendono, 0 fermi
    (mean, diff), (mic, mdiff) = _mean(ev, "w"), _mean(ev, "wm")
    out = {"n": len(ev), "from": min(e["d"] for e in ev), "to": max(e["d"] for e in ev),
           "tone": _thirds(ev, "tone"), "move": _thirds(ev, "move"),
           "guid": {"up": _share([e for e in ev if e["guid"] > 0]), "none": _share([e for e in ev if e["guid"] == 0]),
                    "down": _share([e for e in ev if e["guid"] < 0])},
           "mean": mean, "diff": diff, "mic": dict(mic, diff=mdiff)}
    out["ols"] = calltest.ols([float(s) for s in side], {"tone": calltest.zrank([e["tone"] for e in ev]),
                                                         "move": calltest.zrank([e["move"] for e in ev])})
    return out


def run(results, today=None):
    """-> il blocco "words" dell'indice: il disegno (rows) e la prova (test), o None senza call.

    Una riga del disegno: giorno della call, movimento %, comprato, da quanti, venduto, da quanti,
    e le stesse quattro cifre contando solo CEO e CFO."""
    ev = rows(results, today or date.today())
    if not ev:
        return None
    show = {e["t"]: [e["d"], None if e["move"] is None else round(e["move"], 1), *e["s"], *e["sm"]] for e in ev if e["last"]}
    return {"window": WINDOW, "show": SHOW, "rows": show, "test": test(ev)}
