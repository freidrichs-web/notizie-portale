# notizie-portale

Novità per il mondo della casa, divise per macro-categoria e specializzazione dei professionisti. Ogni mattina lo script legge le fonti (feed RSS/Atom o pagine delle notizie) e aggiunge le novità a `dati/notizie.csv`. Le novità sono proposte: chi gestisce il sito sceglie quali usare e scrive i propri articoli partendo dalla fonte ufficiale.

## File

| File | Contenuto |
|---|---|
| `dati/notizie.csv` | Una riga per novità: data, giorno in cui è stata trovata, fonte, tipo di fonte, titolo, breve sommario del feed, link, macro-categorie e specializzazioni separate da `\|`, ambito (`IT` o `UE`), `duplicato_di` (id della stessa notizia già arrivata da un'altra fonte) e `gia_pubblicata` (link del nostro articolo sullo stesso fatto) |
| `dati/pubblicate.csv` | Gli articoli già pubblicati sul sito (titolo, link, data, link della fonte ufficiale usata): lo aggiorna il sito, e serve a segnare le novità già trattate |
| `dati/visti.json` | Impronte dei link già salvati, per non ripeterli |
| `dati/stato_fonti.json` | Per ogni fonte: ultimo controllo, modo di lettura (feed, pagina), novità dell'ultimo giro, eventuale errore |
| `fonti.json` | L'elenco delle fonti |
| `categorie.json` | Parole chiave per assegnare macro-categorie e specializzazioni |

## Fonti

- **Ufficiali**: Gazzetta Ufficiale, Camera dei Deputati (notizie), AGCM (Antitrust), Agenzia delle Entrate, ENEA, GSE, ARERA, ministeri (MIMIT, MASE, MIT, Lavoro), INAIL, Ispettorato del Lavoro, Albo Gestori Ambientali, ISPRA, Vigili del Fuoco, IVASS, OAM, Banca d'Italia, Notariato, consigli nazionali di ingegneri, architetti e geometri, UNI e CEI (nuove norme e notizie), Consiglio Nazionale dei Geologi, Cassa Geometri, Protezione Civile, Ministero della Cultura, Commissione europea. **Europee**: Parlamento europeo, Consiglio dell UE, Commissione europea (energia, ambiente, mercato interno), BUILD UP, JRC, Agenzia europea dell ambiente, EU-OSHA, ECHA, BCE, EBA, EIOPA, CEN e CENELEC. In più le leggi modificate segnate dalla repo norme-portale.
- **Associazioni di categoria** (tipo `associazione`): ANCE, Confedilizia, ANACI, ANIT, Assotermica, Italia Solare, UNICMI, FederlegnoArredo, Assoverde, ABI, commercialisti, avvocati, ANFUS (spazzacamini), Motus-E (ricarica elettrica), Assovetro, AIPI (interior), ASSIV (vigilanza), ANFIT (finestre), ANIMA, ANACAM (ascensori), ANIA (assicurazioni), CNA, Scenari Immobiliari, Assoambiente (rifiuti e bonifiche), AFIDAMP (pulizia professionale); si salvano titolo, data, link e il sommario del feed.
- **Riviste di settore** (tipo `rivista`): si leggono dal feed RSS o, se non c'è, dalla pagina o dall'archivio delle notizie (le novità servono solo come spunto); si salvano titolo, data, fonte e link. Tra queste Piscine Oggi, Infoimpianti, GuidaFinestra, Il Giornale dell'Architettura, Nomisma, Greenreport, PuntoSicuro. Tra i portali immobiliari si leggono solo le news di Idealista, Immobiliare.it e Tecnocasa.
- **Sommari di riviste e associazioni**: si salva il sommario che la fonte mette nel proprio feed RSS (fino a 600 caratteri), mai il testo degli articoli. Servono a capire di cosa parla la notizia; gli articoli del sito si scrivono partendo dalla fonte ufficiale.

## Regole

- **Duplicati**: due novità sono la stessa notizia se i titoli hanno in comune almeno il 60% delle parole importanti, entro 21 giorni e da fonti diverse; la seconda viene segnata con `duplicato_di`. Una novità è `gia_pubblicata` se il titolo somiglia a un nostro articolo o se il link è la fonte ufficiale che abbiamo già usato.
- Le fonti europee sono solo istituzioni dell'Unione (Commissione, Parlamento, BCE, agenzie UE): valgono in tutti i Paesi dell'UE, non in uno solo.

- Non scarica il testo degli articoli, solo l'elenco delle novità.
- **Proxy solo per alcuni siti**: si leggono tramite proxy solo ANCI, Vigili del Fuoco, GSE, OAM, Consiglio Nazionale Forense, Senato, ECHA, Consiglio UE, Notariato, Cassa Geometri, ANIA, CNA, Scenari Immobiliari, Tecnocasa, Idealista e Immobiliare.it (`DOMINI_PROXY` nello script); tutte le altre fonti si leggono direttamente. Per questi siti ogni pagina https si legge tramite un proxy pubblico italiano (elenchi italiani di proxifly, proxyscrape, solproxy, ProxyGenerator e xyzs996, in `proxy_it.py`, lo stesso file delle altre repo); lo script tiene il proxy che ha funzionato e passa al successivo solo se non risponde. Se nessun proxy risponde, o il sito dà un errore 5xx, si legge direttamente. Un rifiuto esplicito (403, 202, 429) non si aggira né cambiando proxy né leggendo direttamente: un sito che rifiuta le letture automatiche resta escluso. Solo indirizzi https, con verifica del certificato: il proxy fa da tunnel cifrato e non può leggere né cambiare le pagine. Se tramite proxy il certificato risulta non valido (può essere il proxy a intercettare la connessione), si scarta quel proxy o si legge direttamente, sempre con verifica: l'errore `certificato https non valido` resta solo se il certificato non va neanche in lettura diretta.
- **Senato, disegni di legge**: i feed di www.senato.it rispondono 202 (controllo anti-bot), quindi i disegni di legge si leggono dal portale open data `dati.senato.it` (interrogazione SPARQL): una novità per ogni disegno di legge presentato e per ogni approvazione (in Senato o definitiva) degli ultimi 30 giorni, tenuta solo se tocca una categoria del portale.
- **Browser per i siti col proxy**: per i siti di `DOMINI_PROXY` la pagina delle notizie si apre anche con un Chrome senza finestra (Playwright), tramite lo stesso proxy, così si leggono le notizie caricate con JavaScript; se il browser non trova notizie si usa la pagina letta normalmente. I feed si leggono sempre senza browser. Se il sito risponde con un codice diverso da 200 (403, 202, 429...) la pagina si chiude subito: niente attese di controlli anti-bot, niente altri proxy. In `stato_fonti.json` queste fonti hanno `modo: browser`.
- **Specializzazioni predefinite**: le associazioni di un solo mestiere (per esempio ANFUS per gli spazzacamini, ANID per le disinfestazioni) hanno `specializzazioni_predefinite` in `fonti.json`: tutte le loro novità ricevono quella specializzazione e la sua macro-categoria, anche se il titolo non contiene le parole chiave.
- **Browser anche senza proxy**: le fonti con `"browser": true` in `fonti.json` (oggi FederlegnoArredo, che carica le notizie con JavaScript) si aprono col browser direttamente, senza proxy; il proxy resta solo per i siti di `DOMINI_PROXY`.
- **Più pagine per fonte**: con `altre_pagine` in `fonti.json` una fonte legge, oltre al feed o alla pagina principale, altri feed o pagine dello stesso sito (comunicati stampa, archivi delle news brevi...), allo stesso modo; le notizie già trovate nella pagina principale non si ripetono. Oggi: Banca d'Italia, PuntoSicuro, Geometri, MIMIT, CEI, Italia Solare, MEF Finanze, AFIDAMP, Assoambiente, Nomisma.
- **Archivi divisi per anno**: con `segui_link` (oggi il CNI) lo script apre la pagina dell'archivio e poi il primo link che rispetta l'espressione, cioè l'anno più recente, così il cambio d'anno non richiede modifiche.
- **Titoli dalle pagine**: se il link di una notizia non ha testo o dice solo "Leggi tutto" o "Apre in una nuova scheda", il titolo si prende dal titoletto della stessa notizia; si tolgono la data iniziale ("17/12/2026 ...") e il "Leggi tutto >" finale. Header e footer dentro una notizia (`<article>`) non si scartano più, perché molti siti ci mettono titolo e data.
- **Pulizia dei titoli**: si scartano i link di navigazione presi per notizie ("Vedi tutti gli articoli di...", "Scopri la Federazione", "Clicca qui..."), anche nelle righe già salvate, e si tolgono le entità HTML (`&agrave;`, `&nbsp;`) da titoli e sommari.
- Le categorie si assegnano con le parole chiave di `categorie.json`, senza IA. A ogni giro si aggiungono alle righe già salvate le categorie trovate dalle parole chiave nuove (quelle già assegnate restano).
- **Età**: si tengono solo le novità degli ultimi 120 giorni (`MAX_GIORNI` nello script); quelle senza data restano, e la data si completa appena la fonte la mostra.
- **Fonti generaliste** (`solo_con_categoria` in `fonti.json`: Parlamento europeo, Conferenza delle Regioni, ministeri, ISPRA, INAIL, agenzie UE, Monitorimmobiliare, Requadro, Protezione Civile, Ministero della Cultura, ANIMA, CNA, Scenari Immobiliari, Il Giornale dell'Architettura, Nomisma, Greenreport, PuntoSicuro): si tengono solo le novità a cui le parole chiave assegnano una categoria, per non salvare notizie fuori tema.
- **Date dalle pagine**: lo script cerca la data nel blocco della singola notizia (`<time>`, date come `16/12/2026`, `16 dicembre 2026`, `December 16, 2026`), poi nel link e nel titolo; `filtro_link` limita i link presi da una pagina a quelli delle notizie.
- **Feed**: se una fonte ha un feed noto (`feed` in `fonti.json`, o quello trovato e salvato in `stato_fonti.json`), si legge direttamente quello, senza passare dalla home, che alcuni siti bloccano.
- **Tutte le fonti a ogni giro**: ogni fonte di `fonti.json` si prova ogni mattina, anche se il giro prima ha dato errore; nessuna resta spenta per un errore.
- **Errori**: in `stato_fonti.json` ogni fonte non letta ha `ultimo_errore` (data) ed `errore` (motivo, per esempio `risposta 403`). Per norme-portale un 404 vuol dire solo che `modifiche.csv` non c'è ancora, perché nessuna legge è cambiata.

## Aggiornamento

Il workflow gira ogni mattina alle 5:17 UTC, o a mano da Actions → *Raccogli notizie* → *Run workflow*.
