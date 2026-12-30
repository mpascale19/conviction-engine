"""Scarica da Alpha Vantage le trascrizioni delle call che mancano, e le salva in Word.

Non fa parte del giro orario: lo lancia un workflow a sé (trascrizioni.yml), una
volta al giorno o a mano. Il risultato è un pacchetto di file .docx che si
scarica dalla pagina del giro su GitHub e che resta lì tre giorni. Le
trascrizioni NON finiscono nel repository né sul sito: sono testi protetti.
Nel repository entrano solo i fatti estratti (input/extracted/), come sempre.

Perché Word: il passo successivo è a mano. Le trascrizioni si danno a Claude in
una conversazione, Claude ne estrae i fatti con lo schema di extract.py, e il
file JSON che ne esce si carica in input/extracted/. L'estrazione resta
gratuita (dentro l'abbonamento) e il programma non ha bisogno di nessuna chiave
di un modello.

Alpha Vantage, con la chiave gratuita, dà 25 richieste al giorno. Ogni giro ne
usa al massimo `--limit`, nell'ordine in cui servono di più:

1. le aziende con un cluster di acquisti, poi quelle con più compratori negli
   ultimi 90 giorni, poi le altre per punteggio;
2. per ogni azienda prima l'ultima call, poi la penultima (`--per-company`):
   tutte le aziende hanno la call più recente prima che qualcuna abbia la seconda.

Le date delle call sono quelle degli 8-K con item 2.02 (risultati), già nelle
schede del sito. Alpha Vantage vuole il trimestre FISCALE ("2027Q3" per la call
di Nvidia di novembre 2026): lo si ricava dal mese di chiusura dell'anno
fiscale, che la SEC scrive nel file dei depositi (`fiscalYearEnd`).

Niente riserva sul trimestre di calendario. C'era, e il 22 novembre 2026 ha
portato cinque call sbagliate: per TJX, Salesforce, Sysco, Atlassian e Clorox
il trimestre fiscale non ha risposto, e quello di calendario ("2026Q3") per
Alpha Vantage è il terzo trimestre dell'anno FISCALE 2026, cioè una call di
sei o dodici mesi prima. In più ogni trascrizione arrivata si controlla: nelle
prime righe deve comparire l'anno del trimestre chiesto, altrimenti si scarta.

Prima delle trascrizioni, lo stesso giro chiede ad Alpha Vantage il calendario
delle trimestrali, l'elenco dei titoli quotati (una volta alla settimana) e gli
utili contro le attese di al massimo `--earnings` aziende: vedi
pipeline/alphavantage.py. Le 25 richieste della chiave sono una sola quota, e
passano tutte da qui.

Un pacchetto può scadere prima che qualcuno lo scarichi: il 25 dicembre 2026 è
successo, e quelle call non sarebbero più state chieste. Ora una call scaricata e
mai estratta torna in coda da sola (vedi `lost`), e il riepilogo dice quali
pacchetti risultano ancora da estrarre.

Serve la variabile d'ambiente ALPHAVANTAGE_KEY (un segreto del repository).
"""
import argparse
import glob
import json
import os
import time
from datetime import date, timedelta

from . import alphavantage, calltest

AV = "https://www.alphavantage.co/query"
PER_DAY = 25
OUT = "trascrizioni"
STATE = "cache-trascrizioni/scaricate.json"
EMPTY_TRIES = 2   # dopo due risposte vuote per la stessa call si smette di chiederla
WAIT_DAYS = 5     # il pacchetto dura tre giorni, più due per estrarlo: poi la call si dà per persa
AGAIN = 2         # una call persa si richiede al massimo due volte
NEAR, WIDE = 10, 45   # giorni fra una call estratta e il comunicato dei conti: vedi extracted_pairs


Limit = alphavantage.Limit      # Alpha Vantage dice che le richieste di oggi sono finite


# ------------------------------------------------------------------ trimestri
def fiscal_label(call_day, fy_end_month):
    """Il trimestre fiscale che una call commenta, nel formato di Alpha Vantage.

    La call commenta l'ultimo trimestre chiuso prima della call. I trimestri
    fiscali finiscono ogni tre mesi a partire dal mese di chiusura dell'anno
    (`fy_end_month`, da 1 a 12). L'anno fiscale prende il nome dall'anno in cui
    finisce: per Nvidia (chiusura a gennaio) il trimestre chiuso a ottobre 2026
    è il terzo dell'anno fiscale 2027.
    """
    d = date.fromisoformat(call_day) if isinstance(call_day, str) else call_day
    y, m = d.year, d.month - 1           # il trimestre è chiuso al più tardi a fine del mese prima
    if m == 0:
        y, m = y - 1, 12
    while (m - fy_end_month) % 3:
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    fy = y if m <= fy_end_month else y + 1
    q = ((m - fy_end_month - 1) % 12) // 3 + 1
    return f"{fy}Q{q}"


def calendar_label(call_day):
    """Lo stesso, con l'anno solare: la riserva se Alpha Vantage non usa quello fiscale."""
    return fiscal_label(call_day, 12)


# ------------------------------------------------------------------ che cosa serve
def ranked(index):
    """I ticker nell'ordine in cui servono: cluster, poi più compratori, poi punteggio."""
    def rank(r):
        return (0 if r.get("cluster") else 1, -(r.get("buyers") or 0), -(r.get("score") or 0), r["ticker"])
    return [r["ticker"] for r in sorted(index.get("companies") or [], key=rank)]


def wanted(index, cards, have, per_company=2, months=13, today=None):
    """[(ticker, data della call)] nell'ordine in cui servono.

    `index` è site/index.json, `cards` {ticker: scheda}, `have` l'insieme delle
    coppie (ticker, data) già scaricate o già estratte. Si guardano le call
    degli ultimi `months` mesi.
    """
    today = today or date.today()
    oldest = (today - timedelta(days=int(months * 30.44))).isoformat()

    order = ranked(index)
    calls = {t: sorted({e[0] for e in ((cards.get(t) or {}).get("events_hist") or [])
                        if "2.02" in (e[1] or []) and e[0] >= oldest}, reverse=True)[:per_company]
             for t in order}
    out = []
    for k in range(per_company):          # prima l'ultima call di tutti, poi la penultima
        for t in order:
            if k < len(calls[t]) and (t, calls[t][k]) not in have:
                out.append((t, calls[t][k]))
    return out


def _apart(day, other):
    """I giorni fra due date, o None se una manca o non si legge."""
    try:
        return abs((date.fromisoformat(day) - date.fromisoformat(other)).days)
    except (TypeError, ValueError):
        return None


def extracted_pairs(folder, cards, fy_end):
    """Le call già estratte in input/extracted, come coppie (ticker, data della call).

    Contano il trimestre nel nome del file e la data scritta dentro (`call_date`): stesso
    trimestre e al massimo WIDE giorni di distanza (così un comunicato che anticipa i conti
    non passa per un'altra call), oppure qualunque trimestre e al massimo NEAR giorni. Un
    file senza data vale per il nome.

    Fino al 30 dicembre 2026 bastava il nome, provato anche con l'anno solare: la call di
    novembre 2026 di Nvidia passava per "NVDA_2026Q3", che è quella di novembre 2025
    (terzo trimestre FISCALE 2026), e non si chiedeva mai. Lo stesso per Broadcom, Oracle,
    Micron, Hormel e Aehr.
    """
    files = {}                          # {ticker: {trimestre: data della call}}
    for p in glob.glob(os.path.join(folder, "*.json")):
        t, _, lab = os.path.basename(p)[:-5].rpartition("_")
        try:
            with open(p, encoding="utf-8") as f:
                day = json.load(f).get("call_date")
        except (OSError, ValueError, AttributeError):
            day = None
        files.setdefault(t, {})[lab] = day
    out = set()
    for t, c in cards.items():
        for e in c.get("events_hist") or []:
            if "2.02" in (e[1] or []):
                labels = {calendar_label(e[0])}
                if t in fy_end:
                    labels.add(fiscal_label(e[0], fy_end[t]))
                for lab, day in (files.get(t) or {}).items():
                    gap, same = _apart(day, e[0]), lab in labels
                    if (gap is None and same) or (gap is not None and gap <= (WIDE if same else NEAR)):
                        out.add((t, e[0]))
                        break
    return out


def lost(state, extracted, useful, today=None):
    """Le call scaricate e mai estratte: chi torna in coda e chi aspetta ancora.

    Una call in `state["done"]` non si chiede più, ma il suo pacchetto dura solo tre
    giorni: se scade prima di essere estratto, la call resterebbe fuori per sempre.
    Qui esce da `done`, e quindi torna in coda, quando sono passati più di WAIT_DAYS
    giorni dallo scaricamento (`state["got"]`: giorno e numero del pacchetto), al
    massimo AGAIN volte.

    Delle call scaricate prima del 29 dicembre 2026 il giorno non è segnato. Per
    quelle vale l'ordine di arrivo: se una call arrivata dopo è già stata estratta, il
    pacchetto è stato saltato; altrimenti il conto dei giorni parte da oggi.

    `useful` sono le call che servono ancora (vedi `wanted`): le altre non si guardano.
    Restituisce (perse, in attesa): [(ticker, data)] e [(ticker, data, giorno, numero)].
    """
    today = today or date.today()
    got, again = state.setdefault("got", {}), state.setdefault("again", {})
    done = [tuple(x) for x in state.get("done") or []]
    last = max((i for i, c in enumerate(done) if c in extracted), default=-1)
    gone, waiting = [], []
    for i, c in enumerate(done):
        k = "|".join(c)
        if c in extracted or c not in useful or again.get(k, 0) >= AGAIN:
            continue
        if k not in got and i > last:
            got[k] = [today.isoformat(), ""]
        if k in got and (today - date.fromisoformat(got[k][0])).days <= WAIT_DAYS:
            waiting.append((*c, *got[k]))
        else:
            gone.append(c)
            again[k] = again.get(k, 0) + 1
            got.pop(k, None)
    state["done"] = [list(c) for c in done if c not in set(gone)]
    return gone, waiting


def lost_log(gone, waiting):
    """Le righe del riepilogo: le call tornate in coda e i pacchetti ancora da estrarre."""
    log = []
    if gone:
        log.append("PERSE " + ", ".join(f"{t} ({d})" for t, d in gone) +
                   ": scaricate e mai estratte, il pacchetto è scaduto. Tornano in coda.")
    packs = {}
    for t, _, day, n in waiting:
        packs.setdefault((day, n), []).append(t)
    for (day, n), names in sorted(packs.items()):
        log.append(f"ATTESA {'trascrizioni-' + n + ', ' if n else ''}{day}: {', '.join(names)} "
                   f"({len(names)}) non ancora in input/extracted")
    return log


# ------------------------------------------------------------------ Alpha Vantage
def call_matches(rows, label, head_chars=3000):
    """La trascrizione è davvero del trimestre chiesto?

    Le call si aprono quasi sempre con "third quarter 2026" o "third quarter
    fiscal 2027": nelle prime righe deve comparire l'anno del trimestre chiesto
    ("2027", "'27" o "FY27"). È un controllo grossolano ma basta a scartare la
    call di un anno prima, che è l'errore che si è visto davvero.
    """
    year = label[:4]
    text = " ".join(r["content"] for r in rows)[:head_chars]
    return any(x in text for x in (year, f"'{year[2:]}", f"FY{year[2:]}", f"FY {year[2:]}"))


def clean_state(state, fy_end):
    """Toglie dallo stato le call prese con la vecchia riserva di calendario.

    Fino alla versione 2 dello stato, per le aziende con l'anno fiscale sfasato
    (chiusura diversa da dicembre) il trimestre fiscale non rispondeva e la
    riserva prendeva la call sbagliata. Quelle call vanno richieste di nuovo,
    una volta sola.
    """
    if state.get("v", 1) >= 2:
        return state
    state["done"] = [x for x in state.get("done") or [] if fy_end.get(x[0], 12) == 12]
    state["v"] = 2
    return state


def parse_av(payload):
    """La risposta di Alpha Vantage -> [{"speaker", "title", "content"}], o [] se non c'è.

    Alza Limit se la risposta dice che la quota è finita, che serve un piano a
    pagamento o che la chiave non va: in tutti questi casi è inutile continuare oggi.
    """
    parse_av.note = ""
    if not isinstance(payload, dict):
        return []
    parse_av.note = alphavantage.limit_note(payload)   # finisce nel riepilogo se la risposta è vuota
    rows = payload.get("transcript") or []
    out = []
    for r in rows:
        if isinstance(r, dict) and (r.get("content") or "").strip():
            out.append({"speaker": (r.get("speaker") or "").strip(),
                        "title": (r.get("title") or "").strip(),
                        "content": r["content"].strip()})
    return out


def fetch(ticker, label, key, get=None):
    if get is None:
        # la stessa funzione degli utili: tiene la pausa fra una richiesta e l'altra
        def get(params):
            return json.loads(alphavantage.request(params, key))
    return parse_av(get({"function": "EARNINGS_CALL_TRANSCRIPT", "symbol": ticker,
                         "quarter": label, "apikey": key}))


# ------------------------------------------------------------------ Word
def to_docx(path, ticker, name, label, call_day, rows):
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    doc.add_heading(f"{ticker} — {name}", level=1)
    doc.add_paragraph(f"Call del {call_day}, trimestre {label}. Fonte: Alpha Vantage. "
                      f"Uso personale per l'estrazione dei fatti: non ripubblicare.")
    for r in rows:
        p = doc.add_paragraph()
        who = p.add_run(r["speaker"] or "—")
        who.bold = True
        if r["title"]:
            p.add_run(f" ({r['title']})").italic = True
        body = doc.add_paragraph(r["content"])
        body.paragraph_format.space_after = Pt(8)
    doc.save(path)


# ------------------------------------------------------------------ giro
FY_VERSION = 2     # 5 dicembre 2026: le chiusure nei primi giorni del mese (vedi fy_month)


def fy_month(v):
    """fiscalYearEnd della SEC ("MMDD") -> il mese che chiude l'anno fiscale.

    Chi ha l'anno di 52 o 53 settimane lo chiude il sabato più vicino alla fine di
    un mese, che a volte cade nei primi giorni del mese dopo: Advance Auto Parts
    scrive "0103", ma il suo anno è quello solare. Fino al 5 dicembre 2026 qui
    usciva gennaio, e per la call di novembre si chiedeva ad Alpha Vantage il
    2027Q3 invece del 2026Q3: due risposte vuote, e la call persa. Una chiusura
    entro il 7 del mese vale per il mese prima.
    """
    v = str(v or "1231")
    if not (v[:2].isdigit() and 1 <= int(v[:2]) <= 12):
        return 12
    m = int(v[:2])
    if v[2:4].isdigit() and int(v[2:4]) <= 7:
        m = m - 1 or 12
    return m


def _fy_end(cik, ua):
    """Il mese di chiusura dell'anno fiscale, dalla SEC (fiscalYearEnd, "MMDD")."""
    import requests
    r = requests.get(f"https://data.sec.gov/submissions/CIK{str(cik).zfill(10)}.json",
                     headers={"User-Agent": ua}, timeout=30)
    r.raise_for_status()
    return fy_month(r.json().get("fiscalYearEnd"))


def refresh_fy(state, cards, ua, fetch_fy=None):
    """Una volta sola dopo il cambio di fy_month: rilegge i mesi già salvati e, per chi
    cambia, dimentica le risposte vuote (erano domande sul trimestre sbagliato)."""
    if state.get("fy_v") == FY_VERSION:
        return []
    fetch_fy = fetch_fy or (lambda t: _fy_end(cards[t]["company"]["cik"], ua))
    changed = []
    for t, old in list((state.get("fy_end") or {}).items()):
        if t not in cards:
            continue
        try:
            new = fetch_fy(t)
        except Exception:
            continue
        if int(new) != int(old):
            state["fy_end"][t] = new
            changed.append(t)
            for k in [k for k in (state.get("empty") or {}) if k.split("|")[0] == t]:
                del state["empty"][k]
    state["fy_v"] = FY_VERSION
    return changed


def hide_key(text, key):
    """La chiave fuori dal riepilogo: Alpha Vantage la ripete nel messaggio del limite.

    Il riepilogo finisce nel pacchetto del giro, che in un repository pubblico può
    scaricare chiunque abbia un account GitHub; GitHub nasconde i segreti solo nei log.
    """
    return text.replace(key, "***") if key else text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=PER_DAY)
    ap.add_argument("--per-company", type=int, default=2)
    ap.add_argument("--earnings", type=int, default=alphavantage.EARNINGS_PER_DAY,
                    help="quante aziende al giorno per gli utili contro le attese")
    ap.add_argument("--site", default="site")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()
    key = os.environ.get("ALPHAVANTAGE_KEY")
    if not key:
        raise SystemExit("Manca ALPHAVANTAGE_KEY: va messa nei segreti del repository.")
    ua = os.environ.get("SEC_UA", "Conviction Engine (studente) nome@example.com")

    index = json.load(open(os.path.join(a.site, "index.json"), encoding="utf-8"))
    cards = {}
    for p in glob.glob(os.path.join(a.site, "data", "*.json")):
        c = json.load(open(p, encoding="utf-8"))
        cards[c["company"]["ticker"]] = c
    try:
        state = json.load(open(STATE, encoding="utf-8"))
    except (OSError, ValueError):
        state = {"done": [], "fy_end": {}}
    fixed = refresh_fy(state, cards, ua)
    fy_end = {k: int(v) for k, v in (state.get("fy_end") or {}).items()}
    state = clean_state(state, fy_end)
    extracted = extracted_pairs("input/extracted", cards, fy_end)
    gone, waiting = lost(state, extracted, set(wanted(index, cards, set(), a.per_company)))
    have = {tuple(x) for x in state.get("done") or []} | extracted
    # le call che Alpha Vantage non ha: dopo EMPTY_TRIES giorni a vuoto non si chiedono più
    empty = state.setdefault("empty", {})
    have |= {tuple(k.split("|")) for k, n in empty.items() if n >= EMPTY_TRIES}

    os.makedirs(a.out, exist_ok=True)
    # Prima calendario, elenco dei titoli e utili: costano poche richieste e
    # servono al giro orario del sito. Le date delle trimestrali vengono anche
    # dagli 8-K con item 2.02 delle schede.
    since = (date.today() - timedelta(days=alphavantage.REPORT_LOOKBACK)).isoformat()
    reports = {t: [e[0] for e in ((cards.get(t) or {}).get("events_hist") or [])
                   if "2.02" in (e[1] or []) and e[0] >= since] for t in ranked(index)}
    try:
        av_used, log, stopped = alphavantage.update(alphavantage.DIR, ranked(index), key, a.limit,
                                                    reports=reports, per_day=a.earnings)
    except Exception as e:                    # questa parte non deve mai fermare le trascrizioni
        av_used, stopped = 0, False
        log = [f"ERR   Alpha Vantage (utili, calendario, titoli): {type(e).__name__}: {str(e)[:200]}"]
    if fixed:
        log.append("ANNO  chiusura dell'anno fiscale corretta per " + ", ".join(fixed) +
                   ": le loro call vuote si chiedono di nuovo")
    log += lost_log(gone, waiting)
    pack = os.environ.get("GITHUB_RUN_NUMBER", "")      # il numero del pacchetto: trascrizioni-N
    used, got = av_used, 0
    diz = calltest.load_dict()          # il tono col dizionario di ogni call arrivata (calltest.py)
    for t, day in ([] if stopped else wanted(index, cards, have, a.per_company)):
        if used >= a.limit:
            break
        try:
            if t not in fy_end:
                fy_end[t] = _fy_end(cards[t]["company"]["cik"], ua)
                time.sleep(0.15)
            lab = fiscal_label(day, fy_end[t])
            used += 1
            try:
                rows = fetch(t, lab, key)
            except alphavantage.Burst:
                # troppe richieste in un secondo, non nel giorno: si aspetta e si riprova
                log.append(f"PAUSA Alpha Vantage chiede di rallentare: aspetto {alphavantage.BURST_WAIT} "
                           f"secondi e riprovo {t}")
                time.sleep(alphavantage.BURST_WAIT)
                used += 1
                rows = fetch(t, lab, key)      # un secondo Burst è un Limit: il giro si ferma
            time.sleep(1.5)
            why = getattr(parse_av, "note", "") or "nessuna trascrizione"
            if rows and not call_matches(rows, lab):
                why = f"la trascrizione arrivata non è del {lab[:4]}: scartata"
                rows = []
            if rows:
                name = (cards[t].get("company") or {}).get("name") or t
                to_docx(os.path.join(a.out, f"{t}_{lab}.docx"), t, name, lab, day, rows)
                diz[calltest.dict_key(t, day)] = calltest.counts_of_rows(rows)
                state.setdefault("done", []).append([t, day])
                state["got"][f"{t}|{day}"] = [date.today().isoformat(), pack]
                got += 1
                log.append(f"OK    {t} {lab} (call del {day}): {len(rows)} interventi")
            else:
                empty[f"{t}|{day}"] = empty.get(f"{t}|{day}", 0) + 1
                log.append(f"VUOTA {t} call del {day}: chiesto {lab} (chiusura dell'anno fiscale: "
                           f"mese {fy_end[t]}); Alpha Vantage: {why} "
                           f"({empty[f'{t}|{day}']} di {EMPTY_TRIES} tentativi)")
        except Limit as e:
            log.append(f"STOP  Alpha Vantage: {e}")
            stopped = True
            break
        except Exception as e:            # un'azienda che non va non ferma le altre
            log.append(f"ERR   {t} call del {day}: {str(e)[:200]}")

    # Con le richieste che avanzano, il tono col dizionario delle call già estratte che
    # non ce l'hanno ancora (arrivate prima del 15 dicembre 2026): si conta e basta,
    # niente Word. Dalla più recente.
    filled = 0
    if not stopped and used < a.limit:
        missing = sorted(((t, day) for t, day in extracted_pairs("input/extracted", cards, fy_end)
                          if calltest.dict_key(t, day) not in diz
                          and empty.get(f"{t}|{day}|diz", 0) < EMPTY_TRIES),
                         key=lambda x: x[1], reverse=True)
        for t, day in missing:
            if used >= a.limit:
                break
            try:
                lab = fiscal_label(day, fy_end.get(t, 12))
                used += 1
                rows = fetch(t, lab, key)
                time.sleep(1.5)
                if rows and call_matches(rows, lab):
                    diz[calltest.dict_key(t, day)] = calltest.counts_of_rows(rows)
                    filled += 1
                    log.append(f"CONTA {t} {lab} (call del {day}): tono col dizionario")
                else:
                    empty[f"{t}|{day}|diz"] = empty.get(f"{t}|{day}|diz", 0) + 1
            except Limit as e:
                log.append(f"STOP  Alpha Vantage: {e}")
                break
            except Exception as e:
                log.append(f"ERR   {t} call del {day} (dizionario): {str(e)[:200]}")
    calltest.save_dict(diz)

    state["fy_end"] = fy_end
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump(state, open(STATE, "w", encoding="utf-8"))
    head = (f"{date.today()}: {got} trascrizioni, {filled} call già estratte contate col dizionario, {used} richieste ad Alpha Vantage su {a.limit} "
            f"({av_used} per calendario, elenco dei titoli e utili).")
    with open(os.path.join(a.out, "riepilogo.txt"), "w", encoding="utf-8") as f:
        f.write(hide_key(head + "\n\n" + "\n".join(log) + "\n", key))
    print(head)
    print(hide_key("\n".join(log), key))


if __name__ == "__main__":
    main()
