"""Novità per categoria: ogni giorno legge le fonti di fonti.json (feed RSS/Atom o pagine delle notizie) e salva
le novità con data, fonte, titolo, link e categorie (macro-categorie e specializzazioni di categorie.json).

Regole:
- delle fonti ufficiali salva titolo, data, link e il breve sommario del feed, quando c'è;
- di riviste e associazioni salva il sommario che la fonte mette nel proprio feed, mai il testo dell'articolo;
- delle riviste (tipo "rivista") salva titolo, data, fonte e link (più il sommario del feed, se c'è): mai il testo;
- senza feed basta la pagina o l'archivio delle notizie, perché le novità servono solo come spunto;
- non scarica gli articoli: il testo si legge sulla fonte;
- tiene solo le novità degli ultimi MAX_GIORNI giorni (quelle senza data restano);
- le fonti con "solo_con_categoria" tengono solo le novità che le parole chiave assegnano a una categoria;
- a ogni giro ricalcola le categorie di tutte le righe e completa le date mancanti, se la fonte ora le mostra.

Uso: python raccogli_notizie.py [chiave ...]   (vuoto = tutte le fonti attive)"""

from __future__ import annotations

import csv
import hashlib
import html
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlparse

import requests
from lxml import etree

import proxy_it

BASE = Path(__file__).resolve().parent
DATI = BASE / "dati"
NOTIZIE = DATI / "notizie.csv"
VISTI = DATI / "visti.json"
STATO = DATI / "stato_fonti.json"
UA = "notizie-portale/1.0 (+https://github.com/freidrichs-web/notizie-portale)"
S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "it-IT,it;q=0.9"})
ORA = datetime.now(timezone.utc)
PUBBLICATE = DATI / "pubblicate.csv"
MAX_GIORNI = 120
ULTIMO_ERRORE = ""
# Proxy (proxy_it.py, uguale nelle altre repo): solo le pagine https dei siti di DOMINI_PROXY si leggono prima
# tramite un proxy pubblico italiano (la lettura diretta si usa solo se nessun proxy risponde); tutti gli altri siti
# si leggono direttamente. Un rifiuto esplicito del sito (403, 202,
# 429...) non si aggira cambiando proxy né leggendo direttamente: un sito che rifiuta le letture automatiche resta
# escluso. Solo indirizzi https, con verifica del certificato: il proxy fa da tunnel cifrato e non può leggere né
# cambiare le pagine.
# (24/12/2026: provati tutti anche direttamente; tolti CNF, Notariato, Consiglio UE e Tecnocasa, che rispondono senza
# proxy, e il CNF rifiutava proprio i proxy)
DOMINI_PROXY = ("anci.it", "vigilfuoco.it", "gse.it", "organismo-am.it", "senato.it",
                "echa.europa.eu", "cassageometri.it", "ania.it", "cna.it",
                "scenari-immobiliari.it", "idealista.it", "immobiliare.it")
# sottodomini dei siti di DOMINI_PROXY che si leggono direttamente: gli open data del Senato rispondono a tutti,
# ma rifiutano (403) gli indirizzi dei proxy pubblici
SENZA_PROXY = ("dati.senato.it",)


def usa_proxy(url: str) -> bool:
    """Vero se l'indirizzo è https ed è di uno dei siti di DOMINI_PROXY (o di un loro sottodominio)."""
    if not url.startswith("https://"):
        return False
    host = (urlparse(url).hostname or "").lower()
    if any(host == d or host.endswith("." + d) for d in SENZA_PROXY):
        return False
    return any(host == d or host.endswith("." + d) for d in DOMINI_PROXY)


CAMPI = ["id", "data", "trovata", "fonte", "tipo_fonte", "ambito", "titolo", "sommario", "link", "macro",
         "specializzazioni", "duplicato_di", "gia_pubblicata"]
PAROLE_VUOTE = set("""il lo la i gli le un uno una di a da in con su per tra fra e o ed che del dello della dei degli delle
al allo alla ai agli alle dal dallo dalla dai dagli dalle nel nello nella nei negli nelle sul sullo sulla sui sugli sulle
è non come più anche ecco cosa quali quale quando dove nuovo nuova nuovi nuove the of and to for on with new""".split())


def get(url: str) -> requests.Response | None:
    """Pagina con risposta 200, altrimenti None; il motivo resta in ULTIMO_ERRORE.
    Le pagine https dei siti di DOMINI_PROXY passano prima dal proxy; se nessun proxy risponde si legge
    direttamente. Gli altri siti si leggono direttamente.
    403, 404, 410, 429 e 202 (di solito un controllo anti-bot) non si ritentano; un timeout si ritenta una volta."""
    global ULTIMO_ERRORE
    proxy = usa_proxy(url)
    try:
        r = proxy_it.get(S, url, timeout=(8, 30)) if proxy else None
    except requests.exceptions.SSLError:
        # con un proxy pubblico il certificato sbagliato può essere del proxy (che intercetta la connessione), non del
        # sito: si legge direttamente, sempre con verifica; se anche così il certificato non va, è davvero del sito
        print("  certificato non valido tramite proxy: lettura diretta")
        r = None
    if r is not None:
        if r.status_code == 200:
            ULTIMO_ERRORE = ""
            return r
        ULTIMO_ERRORE = f"risposta {r.status_code} da {url} (tramite proxy)"
        print(f"  {ULTIMO_ERRORE}")
        return None  # il sito ha risposto: un rifiuto non si aggira cambiando proxy
    if proxy:
        print("  nessun proxy ha risposto: lettura diretta")
    timeout = 0
    for n in range(3):
        try:
            r = S.get(url, timeout=45)
            if r.status_code == 200:
                ULTIMO_ERRORE = ""
                return r
            ULTIMO_ERRORE = f"risposta {r.status_code} da {url}"
            print(f"  {ULTIMO_ERRORE}")
            if r.status_code < 500:
                return None
        except requests.exceptions.SSLError as e:
            if "CERTIFICATE_VERIFY_FAILED" in str(e) or "certificate verify failed" in str(e):
                ULTIMO_ERRORE = f"certificato https non valido per {url}"  # del sito: inutile riprovare
                print(f"  {ULTIMO_ERRORE}")
                return None
            ULTIMO_ERRORE = f"errore {str(e)[:150]}"
            print(f"  {ULTIMO_ERRORE}")
        except requests.Timeout:
            ULTIMO_ERRORE = f"timeout da {url}"
            print(f"  {ULTIMO_ERRORE}")
            timeout += 1
            if timeout >= 2:
                break
        except requests.RequestException as e:
            ULTIMO_ERRORE = f"errore {str(e)[:150]}"
            print(f"  {ULTIMO_ERRORE}")
        time.sleep(5 * (n + 1))
    return None


# Browser senza finestra (Playwright con Chromium) per le pagine dei siti di DOMINI_PROXY che caricano le notizie con
# JavaScript: la pagina si apre tramite lo stesso proxy italiano e se ne legge l'HTML dopo il caricamento. I feed si
# leggono sempre con requests. Stesse regole del proxy: certificato verificato, e se il sito risponde con un codice
# diverso da 200 (403, 202, 429...) la pagina si chiude subito, senza aspettare controlli anti-bot né cambiare proxy.
_BROWSER: dict = {"pw": None, "browser": None, "spento": False}
BROWSER_PROXY_MAX = 5  # proxy da provare col browser per pagina, prima della lettura diretta


def _browser():
    if _BROWSER["browser"] is not None or _BROWSER["spento"]:
        return _BROWSER["browser"]
    try:
        from playwright.sync_api import sync_playwright
        _BROWSER["pw"] = sync_playwright().start()
        _BROWSER["browser"] = _BROWSER["pw"].chromium.launch(headless=True)
    except Exception as e:  # Playwright o Chromium non installati: si continua con requests
        print(f"  browser non disponibile: {str(e)[:150]}")
        _BROWSER["spento"] = True
    return _BROWSER["browser"]


def chiudi_browser() -> None:
    if _BROWSER["browser"] is not None:
        _BROWSER["browser"].close()
    if _BROWSER["pw"] is not None:
        _BROWSER["pw"].stop()


def rendi(url: str, con_proxy: bool = True) -> bytes | None:
    """HTML della pagina dopo il JavaScript, aperta col browser: tramite proxy per i siti di DOMINI_PROXY (poi
    direttamente se nessun proxy risponde), direttamente per le altre fonti con "browser": true in fonti.json.
    None se il browser non c'è, se il sito rifiuta o se la pagina non si apre."""
    from playwright.sync_api import Error as PwError
    browser = _browser()
    if browser is None:
        return None
    tentativi = [None]
    if con_proxy:
        tentativi = [p for _, p in zip(range(BROWSER_PROXY_MAX), proxy_it.candidati(BROWSER_PROXY_MAX))] + [None]
    for p in tentativi:
        server = p.replace("socks5h://", "socks5://") if p else None
        ctx = browser.new_context(user_agent=UA, locale="it-IT", proxy={"server": server} if server else None)
        try:
            page = ctx.new_page()
            try:
                risposta = page.goto(url, wait_until="domcontentloaded", timeout=40000)
            except PwError as e:
                msg = str(e)
                if "ERR_CERT" in msg:
                    if p:
                        proxy_it.scarta(p)  # il certificato sbagliato può essere del proxy: si prova il successivo
                        continue
                    print(f"  browser: certificato https non valido per {url}")
                    return None
                if p:
                    proxy_it.scarta(p)  # proxy spento o lento: si prova il successivo
                    continue
                print(f"  browser: pagina non aperta ({msg.splitlines()[0][:120]})")
                return None
            codice = risposta.status if risposta else 0
            if codice == 522 and p:
                proxy_it.scarta(p)
                continue
            if codice != 200:
                print(f"  browser: risposta {codice} da {url}" + (" (tramite proxy)" if p else ""))
                return None  # il sito ha risposto: un rifiuto non si aggira
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except PwError:
                pass  # pagine che non smettono mai di caricare: si legge quello che c'è
            print("  pagina letta col browser" + (f" tramite il proxy {p}" if p else ""))
            return page.content().encode("utf-8")
        finally:
            ctx.close()
    return None


def pulisci(t: str | None) -> str:
    """Testo senza tag HTML e senza entità (&agrave;, &nbsp;...: alcuni feed le mettono due volte)."""
    t = html.unescape(re.sub(r"<[^>]+>", " ", t or ""))
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return " ".join(t.split())


MESI = {}
for _i, _nomi in enumerate([("gennaio", "january", "gen", "jan"), ("febbraio", "february", "feb"),
                            ("marzo", "march", "mar"), ("aprile", "april", "apr"), ("maggio", "may", "mag"),
                            ("giugno", "june", "giu", "jun"), ("luglio", "july", "lug", "jul"),
                            ("agosto", "august", "ago", "aug"), ("settembre", "september", "set", "sep", "sept"),
                            ("ottobre", "october", "ott", "oct"), ("novembre", "november", "nov"),
                            ("dicembre", "december", "dic", "dec")], 1):
    for _n in _nomi:
        MESI[_n] = _i
_MESE = "|".join(sorted(MESI, key=len, reverse=True))
RE_GMA = re.compile(rf"(?<!\d)(\d{{1,2}})(?:°|º)?\s+({_MESE})\.?,?\s+(\d{{4}})(?!\d)", re.I)
RE_MGA = re.compile(rf"(?<![a-z])({_MESE})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})(?!\d)", re.I)


def _valida(a: int, m: int, g: int) -> str:
    try:
        d = datetime(a, m, g, tzinfo=timezone.utc)
    except ValueError:
        return ""
    if d.year < 2000 or (d - ORA).days > 1:
        return ""
    return d.date().isoformat()


def data_iso(t: str | None) -> str:
    """Prima data riconosciuta nel testo: RFC 822, ISO, gg/mm/aaaa, '15 dicembre 2026', 'December 15, 2026'."""
    if not t:
        return ""
    t = " ".join(t.split())
    try:
        d = parsedate_to_datetime(t)
        return _valida(d.year, d.month, d.day)
    except (TypeError, ValueError, IndexError):
        pass
    trovate = []
    for m in re.finditer(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)", t):
        trovate.append((m.start(), int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in re.finditer(r"(?<!\d)(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})(?!\d)", t):
        trovate.append((m.start(), int(m.group(3)), int(m.group(2)), int(m.group(1))))
    for m in RE_GMA.finditer(t):
        trovate.append((m.start(), int(m.group(3)), MESI[m.group(2).lower()], int(m.group(1))))
    for m in RE_MGA.finditer(t):
        trovate.append((m.start(), int(m.group(3)), MESI[m.group(1).lower()], int(m.group(2))))
    for _, a, me, g in sorted(trovate):
        d = _valida(a, me, g)
        if d:
            return d
    return ""


def data_da_link(url: str) -> str:
    m = re.search(r"/(20\d{2})[/-](\d{1,2})[/-](\d{1,2})(?:/|$|-)", url)
    return _valida(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else ""


def leggi_feed(xml: bytes, base: str) -> list[dict] | None:
    try:
        root = etree.fromstring(xml, etree.XMLParser(recover=True, huge_tree=True))
    except etree.XMLSyntaxError:
        return None
    if root is None:
        return None
    nome = etree.QName(root).localname.lower()
    if nome not in ("rss", "feed", "rdf"):
        return None
    out = []
    for it in root.iter("{*}item", "{*}entry", "item", "entry"):
        def campo(*nomi):
            for n in nomi:
                el = it.find(f"{{*}}{n}")
                if el is None:
                    el = it.find(n)
                if el is not None:
                    return el
            return None
        tit = campo("title")
        link = campo("link")
        href = ""
        if link is not None:
            href = (link.get("href") or link.text or "").strip()
        dt = campo("pubDate", "published", "updated", "date")
        som = campo("description", "summary")
        titolo = pulisci("".join(tit.itertext()) if tit is not None else "")
        if titolo and href:
            out.append({"titolo": titolo, "link": urljoin(base, href),
                        "data": data_iso(dt.text if dt is not None else ""),
                        "sommario": pulisci("".join(som.itertext()) if som is not None else "")[:600]})
    return out


def trova_feed(html: bytes, base: str) -> str | None:
    root = etree.fromstring(html, etree.HTMLParser(recover=True))
    if root is None:
        return None
    for el in root.iter("link"):
        if (el.get("rel") or "").lower() == "alternate" and "xml" in (el.get("type") or "").lower() and el.get("href"):
            return urljoin(base, el.get("href"))
    return None


def _testo_fuori(el, a) -> str:
    """Testo di el senza quello del link a (così una data nel titolo non conta come data della notizia)."""
    parti = []
    def giro(x):
        if x is a:
            if a.tail:
                parti.append(a.tail)
            return
        if isinstance(x.tag, str):
            if x.text:
                parti.append(x.text)
            for c in x:
                giro(c)
        if x is not el and x.tail:
            parti.append(x.tail)
    giro(el)
    return " ".join(parti)


def data_vicino(a, link: str, titolo_ok) -> str:
    """Data della notizia: si sale dal link finché il blocco contiene solo questa notizia, cercando
    prima <time datetime>, poi una data scritta; se non c'è, la data nel link."""
    p = a
    for _ in range(5):
        p = p.getparent()
        if p is None:
            break
        altri = {x.get("href") for x in p.iter("a") if x.get("href") and titolo_ok(x)}
        if len(altri) > 1:
            break
        for t in p.iter("time"):
            d = data_iso(t.get("datetime") or "") or data_iso("".join(t.itertext()))
            if d:
                return d
        d = data_iso(_testo_fuori(p, a))
        if d:
            return d
    return data_da_link(link)


def titolo_vicino(a) -> str:
    """Titolo di una notizia il cui link dice solo "Leggi tutto" (o non ha testo): il titoletto (h1-h6, o un elemento
    con "title"/"titolo"/"headline" nella classe) del blocco che contiene il link, salendo al massimo di 4 livelli.
    Se a un livello i titoletti sono più di uno e nessuno è stato trovato prima, il blocco contiene più notizie:
    si prende il primo solo se è il primo livello, altrimenti nessuno (per non dare a una notizia il titolo di un'altra)."""
    el = a
    for livello in range(4):
        el = el.getparent()
        if el is None:
            break
        titoli = [t for t in (pulisci("".join(h.itertext())) for h in el.xpath(
            ".//h1|.//h2|.//h3|.//h4|.//h5|.//h6")) if t]
        if not titoli:
            titoli = [t for t in (pulisci("".join(h.itertext())) for h in el.xpath(
                ".//*[contains(@class,'title') or contains(@class,'titolo') or contains(@class,'headline')]")) if t]
        if len(titoli) == 1 or (titoli and livello == 0):
            return titoli[0]
        if titoli:
            return ""
    return ""


# Testo dei link che non è un titolo: il titolo si cerca nel titoletto vicino.
RE_GENERICO = re.compile(r"^(leggi( di più| tutto| l'articolo)?|continua a leggere|read more|scopri di più|approfondisci|"
                         r"dettagli|vai alla notizia|apre in una nuova (scheda|finestra))$", re.I)
# Link di navigazione presi per notizie ("Vedi tutti gli articoli di...", "Scopri la Federazione"): si scartano.
RE_NAV = re.compile(r"^(vedi tutt|tutti gli |tutte le |scopri la |scopri il |scopri tutt|clicca qui|leggi tutt|vai all|"
                    r"informativa (privacy|sulla privacy|sull'utilizzo dei cookie)|condizioni generali|cookie policy|"
                    r"privacy policy)", re.I)


def leggi_pagina(html: bytes, base: str, filtro: str | None, titolo_min: int = 35) -> list[dict]:
    """Elenco delle notizie da una pagina HTML: i link del contenuto principale con un titolo vero
    (almeno titolo_min caratteri; meno per gli archivi con titoli brevi, come "N. 412 del 14 dicembre 2026")."""
    root = etree.fromstring(html, etree.HTMLParser(recover=True))
    if root is None:
        return []
    # menu, testata e piede della pagina; non header e footer dentro una notizia (<article>), dove molti siti
    # mettono il titolo e la data
    for el in root.xpath("//nav|//header[not(ancestor::article)]|//footer[not(ancestor::article)]|//script|//style"
                         "|//aside"):
        el.getparent().remove(el)
    host = urlparse(base).netloc

    def titolo_ok(a, titolo: str | None = None) -> bool:
        href = a.get("href") or ""
        n = len(titolo if titolo is not None else pulisci("".join(a.itertext())))
        if not titolo_min <= n <= 300 or href.startswith(("#", "mailto:", "javascript:")):
            return False
        return not filtro or bool(re.search(filtro, urljoin(base, href)))

    out, visti = [], set()
    for a in root.iter("a"):
        href = a.get("href") or ""
        testo = pulisci("".join(a.itertext()))
        titolo = re.sub(r"^(leggi di più|leggi tutto|continua a leggere|read more|scopri di più)\s*:?\s*", "", testo,
                        flags=re.I)
        # "Titolo... Scopri di più", "Titolo Leggi tutto >": l'invito a leggere non fa parte del titolo
        titolo = re.sub(r"\s*(\.\.\.|…)?\s*(leggi tutto|leggi di più|continua a leggere|read more|scopri di più)\s*[>»›]*\s*$",
                        "", titolo, flags=re.I)
        if RE_NAV.search(titolo):
            continue
        generico = not titolo or RE_GENERICO.match(titolo)
        if generico and ((not titolo and a.text and pulisci(a.text)) or (filtro and re.search(filtro, urljoin(base, href)))):
            # link "Leggi tutto", "Apre in una nuova scheda" o senza testo (per questi solo con filtro_link):
            # il titolo è nel titoletto della stessa notizia
            titolo = titolo_vicino(a)
            if not titolo_ok(a, titolo):
                continue
        elif not titolo_ok(a):
            continue
        # "17/12/2026 Titolo" e "Titolo Leggi tutto >": data e invito a leggere non fanno parte del titolo
        pulito = re.sub(r"\s*(leggi tutto|leggi di più|continua a leggere|read more)\s*[>»›]*\s*$", "", titolo, flags=re.I)
        pulito = re.sub(r"^\d{1,2}[/.-]\d{1,2}[/.-]\d{4}\s+", "", pulito)
        url = urljoin(base, href)
        if urlparse(url).netloc != host or url.rstrip("/") == base.rstrip("/"):
            continue
        if url in visti:
            continue
        visti.add(url)
        data = data_vicino(a, url, titolo_ok)
        if not data:  # titoli con la data, come "(12/11/2026) DOC..." o "N. 412 del 14 dicembre 2026"
            data = data_iso(titolo)
        out.append({"titolo": pulito or titolo, "link": url, "data": data, "sommario": ""})
    return out[:60]


def leggi_modifiche_norme(testo_csv: str, link_base: str) -> list[dict]:
    """Righe di modifiche.csv della repo norme-portale: una novità per ogni norma cambiata."""
    out = []
    for r in csv.DictReader(testo_csv.splitlines(), delimiter=";"):
        art = (r.get("articoli_cambiati") or "").split()
        dove = f": articoli {', '.join(art[:8])}" + ("…" if len(art) > 8 else "") if art else ""
        out.append({"titolo": f"Modificata {r['titolo']}{dove}", "data": r["data"],
                    "link": f"{link_base}#{r['chiave']}-{r['data']}", "sommario": ""})
    return out


# Disegni di legge dal portale open data del Senato (dati.senato.it, interrogazione SPARQL): i feed di www.senato.it
# rispondono 202 (controllo anti-bot) dal 20/12/2026, dati.senato.it risponde normalmente.
SPARQL_SENATO = "https://dati.senato.it/sparql"
GIORNI_DDL = 30
STATI_DDL = {"appr. definit. Legge": "Approvato definitivamente", "appr. def. non pubbl": "Approvato definitivamente",
             "approvato": "Approvato dal Senato", "appr. con modificaz": "Approvato dal Senato con modifiche"}


def url_ddl_senato() -> str:
    """Interrogazione dei disegni di legge presentati o con uno stato nuovo negli ultimi GIORNI_DDL giorni."""
    da = (ORA - timedelta(days=GIORNI_DDL)).strftime("%Y-%m-%d")
    q = ("PREFIX osr: <http://dati.senato.it/osr/> "
         "SELECT ?id ?legislatura ?titolo ?presentato ?stato ?dataStato ?fase WHERE { "
         "?d a osr:Ddl ; osr:idDdl ?id ; osr:titolo ?titolo ; osr:dataPresentazione ?presentato ; "
         "osr:legislatura ?legislatura ; osr:statoDdl ?stato ; osr:dataStatoDdl ?dataStato . "
         "OPTIONAL { ?d osr:fase ?fase } "
         f'FILTER(STR(?presentato) >= "{da}" || STR(?dataStato) >= "{da}") }} LIMIT 2000')
    return SPARQL_SENATO + "?" + urlencode({"query": q, "format": "application/sparql-results+json"})


def leggi_ddl_senato(contenuto: bytes) -> list[dict] | None:
    """Una novità per ogni disegno di legge presentato e una per ogni approvazione (in Senato o definitiva)."""
    try:
        righe = json.loads(contenuto)["results"]["bindings"]
    except (ValueError, KeyError, TypeError):
        return None
    da = (ORA - timedelta(days=GIORNI_DDL)).strftime("%Y-%m-%d")
    out, visti = [], set()
    for b in righe:
        v = {k: x["value"] for k, x in b.items()}
        scheda = f"https://www.senato.it/leg/{v['legislatura']}/BGT/Schede/Ddliter/{v['id']}.htm"
        titolo = pulisci(v["titolo"])
        fase = f" ({v['fase']})" if v.get("fase") else ""
        eventi = []
        if v["presentato"][:10] >= da:
            eventi.append(("presentato", f"Disegno di legge presentato{fase}: {titolo}", v["presentato"][:10]))
        if v["stato"] in STATI_DDL and v["dataStato"][:10] >= da:
            eventi.append((v["stato"], f"{STATI_DDL[v['stato']]}{fase}: {titolo}", v["dataStato"][:10]))
        for chiave, testo, data in eventi:
            link = f"{scheda}#{re.sub(r'[^a-z]+', '-', chiave.lower()).strip('-')}"
            if link not in visti:
                visti.add(link)
                out.append({"titolo": testo, "data": data, "link": link, "sommario": ""})
    return out


def predefinite(f: dict, cat: dict) -> tuple[list[str], list[str]]:
    """Macro-categorie e specializzazioni da dare sempre alle novità della fonte (associazioni di un solo mestiere):
    'macro_predefinite' e 'specializzazioni_predefinite' di fonti.json; ogni specializzazione porta la sua macro."""
    macro = list(f.get("macro_predefinite", []))
    spec = []
    for s in f.get("specializzazioni_predefinite", []):
        m = next((m for m, specs in cat.items() if not m.startswith("_") and isinstance(specs, dict) and s in specs), None)
        if m is None:
            print(f"  specializzazione predefinita sconosciuta: {s}")
            continue
        spec.append(s)
        if m not in macro:
            macro.append(m)
    return macro, spec


def categorie(testo: str, cat: dict) -> tuple[list[str], list[str]]:
    t = " " + testo.lower() + " "
    macro, spec = set(), []
    for m, specs in cat.items():
        if m.startswith("_"):
            continue
        for s, parole in specs.items():
            if any(re.search(r"(?<![a-zà-ù])" + re.escape(p.lower()), t) for p in parole):
                if not s.startswith("_"):
                    spec.append(s)
                macro.add(m)
    return sorted(macro), spec


def parole(titolo: str) -> set[str]:
    t = re.sub(r"[^0-9a-zà-ù ]", " ", titolo.lower())
    return {w[:7] for w in t.split() if len(w) > 2 and w not in PAROLE_VUOTE}


def simili(a: set[str], b: set[str]) -> bool:
    """Stessa notizia se i titoli hanno almeno il 60% di parole importanti in comune (radici di 7 lettere)."""
    if len(a) < 3 or len(b) < 3:
        return False
    return len(a & b) / len(a | b) >= 0.6 or len(a & b) >= 5 and len(a & b) / min(len(a), len(b)) >= 0.8


def gia_pubblicate() -> list[tuple[set[str], str, str]]:
    """Articoli già pubblicati sul sito (dati/pubblicate.csv: titolo, link, data, fonte_ufficiale), se il file c'è."""
    if not PUBBLICATE.exists():
        return []
    out = []
    for r in csv.DictReader(PUBBLICATE.open(encoding="utf-8")):
        out.append((parole(r.get("titolo", "")), r.get("link", ""), r.get("fonte_ufficiale", "")))
    return out


def segna_duplicati(righe: list[dict]) -> None:
    """Per ogni novità: duplicato_di = id della prima novità uguale arrivata negli ultimi 21 giorni da un'altra fonte;
    gia_pubblicata = link del nostro articolo se ne abbiamo già pubblicato uno sullo stesso fatto."""
    pubbl = gia_pubblicate()
    viste: list[tuple[set[str], str, str, str]] = []  # parole, id, data trovata, fonte
    for r in righe:
        p = parole(r["titolo"])
        r["duplicato_di"] = ""
        for pv, idv, dv, fv in reversed(viste):
            if dv and r["trovata"] and (datetime.fromisoformat(r["trovata"]) - datetime.fromisoformat(dv)).days > 21:
                break
            if fv != r["fonte"] and simili(p, pv):
                r["duplicato_di"] = idv
                break
        r["gia_pubblicata"] = ""
        for pp, link, fonte_uff in pubbl:
            if (fonte_uff and fonte_uff == r["link"]) or simili(p, pp):
                r["gia_pubblicata"] = link or "si"
                break
        viste.append((p, r["id"], r["trovata"], r["fonte"]))


def sommario_per(f: dict, v: dict) -> str:
    return v["sommario"]


def segna_errore(st: dict, motivo: str = "") -> None:
    st["ultimo_errore"] = ORA.date().isoformat()
    st["errore"] = (motivo or ULTIMO_ERRORE or "errore sconosciuto")[:200]


def sistema_vecchie(vecchie: list[dict], fonti: dict, cat: dict, date_lette: dict,
                    sommari_letti: dict) -> list[dict]:
    """Righe già salvate: completa le date che ora si leggono, aggiunge le categorie che categorie.json ora trova
    (quelle già assegnate restano: per le riviste il sommario del feed non è salvato),
    toglie le novità più vecchie di MAX_GIORNI e quelle fuori tema delle fonti con solo_con_categoria."""
    per_nome = {f["nome"]: f for f in fonti.values()}
    limite = (ORA - timedelta(days=MAX_GIORNI)).date().isoformat()
    out = []
    for r in vecchie:
        r["titolo"], r["sommario"] = pulisci(r.get("titolo")), pulisci(r.get("sommario"))  # entità HTML salvate prima
        if not r.get("data") and date_lette.get(r["link"]):
            r["data"] = date_lette[r["link"]]
        if not r.get("sommario") and sommari_letti.get(r["link"]):
            r["sommario"] = sommari_letti[r["link"]]
        if r.get("data") and r["data"] < limite:
            continue
        if RE_NAV.search(r["titolo"]):  # link di navigazione salvati prima del filtro
            continue
        if re.search(r"scopri di più$", r["titolo"], re.I) and len(r["titolo"]) < 50:  # "Database ... SCOPRI DI PIÙ"
            continue
        f = per_nome.get(r["fonte"], {})
        predef, spec_predef = predefinite(f, cat)
        macro, spec = categorie(r["titolo"] + " " + (r.get("sommario") or ""), cat)
        macro = set(macro) | {m for m in (r.get("macro") or "").split("|") if m and m not in predef}
        spec = list(dict.fromkeys([x for x in (r.get("specializzazioni") or "").split("|") if x] + spec + spec_predef))
        if f.get("solo_con_categoria") and not macro:
            continue
        macro |= set(predef)
        r["macro"], r["specializzazioni"] = "|".join(sorted(macro)), "|".join(spec)
        out.append(r)
    print(f"Righe già salvate: {len(vecchie)}, tenute {len(out)}")
    return out


def main() -> int:
    fonti = json.loads((BASE / "fonti.json").read_text(encoding="utf-8"))["fonti"]
    cat = json.loads((BASE / "categorie.json").read_text(encoding="utf-8"))
    DATI.mkdir(exist_ok=True)
    visti = set(json.loads(VISTI.read_text(encoding="utf-8"))) if VISTI.exists() else set()
    stato = json.loads(STATO.read_text(encoding="utf-8")) if STATO.exists() else {}
    scelte = sys.argv[1:] or [k for k, f in fonti.items() if f.get("attiva", True)]
    nuove, date_lette, sommari_letti = [], {}, {}
    sconosciute = [k for k in scelte if k not in fonti]
    if sconosciute:
        print(f"Chiavi non presenti in fonti.json, saltate: {' '.join(sconosciute)}")
    for k in scelte:
        if k not in fonti:
            continue
        f = fonti[k]
        print(f"== {f['nome']}", flush=True)
        st = stato.setdefault(k, {})
        st["controllata"] = ORA.isoformat(timespec="seconds")
        voci, modo, r = None, "feed", None
        feed = f.get("feed") or st.get("feed")
        if feed and f.get("tipo") != "norme":  # feed già trovato: si legge quello, senza passare dalla home
            rf = get(feed)
            voci = leggi_feed(rf.content, feed) if rf is not None else None
        if f.get("sparql") == "senato_ddl":
            r = get(url_ddl_senato())
            voci = leggi_ddl_senato(r.content) if r is not None else None
            if voci is None:
                segna_errore(st)
                continue
            modo = "sparql"
        if voci is None:
            r = get(f["url"])
            if r is not None and f.get("segui_link"):
                # archivi divisi per anno (es. CNI): si apre il primo link che rispetta segui_link, cioè l'anno in corso
                sotto = next((urljoin(f["url"], h) for h in etree.fromstring(r.content, etree.HTMLParser(recover=True)
                              ).xpath("//a/@href") if re.search(f["segui_link"], urljoin(f["url"], h))), None)
                r = get(sotto) if sotto else None
                if sotto:
                    print(f"  pagina dell'archivio: {sotto}")
            if r is None and f.get("tipo") == "norme" and ULTIMO_ERRORE.startswith("risposta 404"):
                # norme-portale crea modifiche.csv solo alla prima legge cambiata: finché non c'è, nessuna novità
                print("  modifiche.csv non c'è ancora: nessuna legge modificata")
                st.update(modo="norme", ultime_nuove=0)
                st.pop("ultimo_errore", None)
                st.pop("errore", None)
                continue
            if r is None:
                segna_errore(st)
                continue
            if f.get("tipo") == "norme":
                voci, modo = leggi_modifiche_norme(r.text, f.get("link", f["url"])), "norme"
            else:
                voci = leggi_feed(r.content, f["url"])
        if voci is None and modo == "feed":
            feed = trova_feed(r.content, f["url"])
            if feed:
                rf = get(feed)
                voci = leggi_feed(rf.content, feed) if rf is not None else None
                if voci:
                    st["feed"] = feed
                else:  # un feed trovato ma vuoto (come quello del Notariato) non vale: si legge la pagina
                    voci = None
        if voci is None:
            # senza feed basta la pagina o l'archivio delle notizie: le novità servono solo come spunto
            voci, modo = [], "pagina"
            if usa_proxy(f["url"]) or f.get("browser"):
                # siti col proxy e fonti con "browser": prima la pagina aperta col browser (notizie caricate con
                # JavaScript); il proxy solo per i siti di DOMINI_PROXY
                html = rendi(f["url"], con_proxy=usa_proxy(f["url"]))
                if html:
                    voci = leggi_pagina(html, f["url"], f.get("filtro_link"), f.get("titolo_min", 35))
                    modo = "browser" if voci else modo
            if not voci:
                voci = leggi_pagina(r.content, r.url, f.get("filtro_link"), f.get("titolo_min", 35))
            if f.get("tipo") == "rivista":  # delle riviste lette dalla pagina solo titolo, data e link
                for v in voci:
                    v["sommario"] = ""
        # "altre_pagine" di fonti.json: altri feed o pagine delle notizie dello stesso sito (comunicati, archivi...),
        # letti allo stesso modo; le voci già trovate nella pagina principale non si ripetono
        for extra in f.get("altre_pagine", []):
            extra = {"url": extra} if isinstance(extra, str) else extra
            rx = get(extra["url"])
            if rx is None:
                print(f"  altra pagina non letta: {extra['url']}")
                continue
            vx = leggi_feed(rx.content, extra["url"])
            if vx is None:
                vx = leggi_pagina(rx.content, rx.url, extra.get("filtro_link"), extra.get("titolo_min", 35))
                if f.get("tipo") == "rivista":
                    for v in vx:
                        v["sommario"] = ""
            gia = {v["link"] for v in voci}
            aggiunte = [v for v in vx if v["link"] not in gia]
            voci = voci + aggiunte
            print(f"  altra pagina {extra['url']}: {len(vx)} voci, {len(aggiunte)} in più")
        st["modo"] = modo
        st.pop("ultimo_errore", None)
        st.pop("errore", None)
        n = scartate = 0
        limite = (ORA - timedelta(days=MAX_GIORNI)).date().isoformat()
        for v in voci:
            if v["data"]:
                date_lette[v["link"]] = v["data"]
            if sommario_per(f, v):
                sommari_letti[v["link"]] = sommario_per(f, v)
            chiave = hashlib.sha1(v["link"].encode()).hexdigest()[:16]
            if chiave in visti:
                continue
            visti.add(chiave)
            if v["data"] and v["data"] < limite:
                scartate += 1
                continue
            macro, spec = categorie(v["titolo"] + " " + v["sommario"], cat)
            if f.get("solo_con_categoria") and not macro:
                scartate += 1
                continue
            predef, spec_predef = predefinite(f, cat)
            for m in predef:
                if m not in macro:
                    macro.append(m)
            spec = list(dict.fromkeys(spec + spec_predef))
            nuove.append({"id": chiave, "ambito": f.get("ambito", "IT"), "data": v["data"], "trovata": ORA.date().isoformat(), "fonte": f["nome"],
                          "tipo_fonte": f.get("tipo", "ufficiale"), "titolo": v["titolo"],
                          "sommario": sommario_per(f, v),
                          "link": v["link"], "macro": "|".join(sorted(macro)), "specializzazioni": "|".join(spec)})
            n += 1
        st["ultime_nuove"] = n
        print(f"  {len(voci)} voci ({modo}), {n} nuove" + (f", {scartate} scartate (vecchie o fuori tema)" if scartate else ""))
        time.sleep(2)
    vecchie = list(csv.DictReader(NOTIZIE.open(encoding="utf-8"))) if NOTIZIE.exists() else []
    for r in vecchie:  # righe salvate prima delle colonne nuove
        r.setdefault("id", hashlib.sha1(r["link"].encode()).hexdigest()[:16])
        if not r.get("ambito"):
            r["ambito"] = next((x.get("ambito", "IT") for x in fonti.values() if x["nome"] == r["fonte"]), "IT")
    tutte = sistema_vecchie(vecchie, fonti, cat, date_lette, sommari_letti) + nuove
    tutte.sort(key=lambda r: (r["trovata"], r["data"] or r["trovata"]))
    segna_duplicati(tutte)
    with NOTIZIE.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CAMPI, extrasaction="ignore")
        w.writeheader()
        w.writerows(tutte)
    print(f"Duplicati segnati: {sum(1 for r in tutte if r['duplicato_di'])}, già pubblicate: "
          f"{sum(1 for r in tutte if r['gia_pubblicata'])}")
    VISTI.write_text(json.dumps(sorted(visti)), encoding="utf-8")
    STATO.write_text(json.dumps(stato, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    print(f"Totale nuove: {len(nuove)}")
    return 0


if __name__ == "__main__":
    try:
        codice = main()
    finally:
        chiudi_browser()
    sys.exit(codice)
