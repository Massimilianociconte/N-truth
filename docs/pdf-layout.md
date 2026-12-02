# Lettura dei PDF: layout, sezioni e misura

Il ruolo di una sezione decide che cosa viene estratto: Metodi, campioni,
statistica, risultati e didascalie sì; Introduzione, Discussione e Bibliografia
no. Il citation guard rifiuta anche le citazioni prese da quelle sezioni. Un PDF
senza sezioni corrette produce quindi fattori, livelli e conteggi presi dal
testo sbagliato.

## Il problema (fino al 28 settembre 2026)

Il parser usava soltanto il testo di pypdf. Poi divideva i paragrafi sulle righe
vuote, che pypdf quasi non produce.

Misura su 120 articoli preclinici reali:

- 120 su 120 diventavano un'unica sezione;
- per ripiego, quella sezione era trattata come Metodi, con Introduzione,
  Discussione e Bibliografia comprese;
- in media solo il 23% del testo marcato come Metodi era davvero Metodi.

## Come funziona ora

`ntruth.parsers.pdf_layout` lavora sulle parole di pdfplumber. Per ogni parola
usa coordinate, corpo e stile del font.

1. **Filtri.**
   - Via le filigrane minuscole, il testo ruotato e le note nei margini esterni
     al blocco di testo.
   - Via testatine, piedi e numeri di pagina, se si ripetono in almeno il 30%
     delle pagine.
2. **Colonne per regione.**
   - Un bordo di colonna è una posizione di inizio riga ricorrente, lontana dal
     margine sinistro.
   - Vale solo nelle sequenze di righe che non lo attraversano. Così una prima
     pagina con "article info" stretto e abstract largo, sopra due colonne
     uguali, ha regioni con bordi diversi.
   - Le celle strette delle tabelle non creano colonne.
   - Le pagine con poco testo (figure grandi) usano le colonne ricorrenti nel
     documento.
3. **Ordine di lettura a bande.** Fra due elementi a tutta larghezza si legge
   prima la colonna sinistra, poi le successive.
4. **Paragrafi.** Un nuovo paragrafo inizia con:
   - spazio verticale;
   - rientro della prima riga;
   - riga precedente corta e chiusa da un punto;
   - cambio di corpo.

   Un paragrafo continua fra colonne e pagine finché la frase non è chiusa.
5. **Titoli.**
   - **Riconoscimento:** righe brevi in grassetto, in corpo maggiore o in
     maiuscolo, fino a quattro righe dello stesso stile. Oppure righe brevi in
     tondo che sono esattamente un termine di sezione ("Methods"), anche
     numerate ("2.1. Animals", "2 | METHODS").
   - **Livello:** dalla numerazione o dal rango dello stile, con lo stile delle
     grandi sezioni al primo livello.
   - **Titoli in linea:** i titoli in grassetto a inizio paragrafo ("Animals.
     Male mice ...") vengono separati dal testo.
6. **Parole ricomposte.**
   - Maiuscoletto: "I NTRODUCTION" diventa "INTRODUCTION".
   - Esponenti di dieci: "10 4" diventa "10^4".
   - Apici e pedici su riga propria ("stroke.^15,16,18") tornano nella riga,
     se toccano una parola più grande alla stessa altezza.
   - Sillabazione: il trattino a fine riga cade solo fra lettere minuscole, quindi
     "6-hydroxydopamine" resta intatto.
7. **Didascalie.**
   - Una didascalia comincia con l'etichetta ("Fig. 3.", "FIGURE 3 |", "Table 1")
     seguita da punteggiatura, da un titolo in maiuscolo in grassetto o da un
     corpo minore. "Figure 3 shows ..." in tondo è testo corrente.
   - Finisce al cambio di pagina, di corpo o di colonna (fra colonne continua
     solo a frase aperta). Un'etichetta su riga propria si unisce al testo.
     Paragrafi in corpo minore attaccati sotto ("(B) Data are ...") restano
     nella stessa legenda.
   - Se la figura cade dentro una frase del testo (paragrafo con l'ultima riga
     piena e senza punto), la frase si ricompone e la didascalia, con le
     etichette interne alla figura, viene dopo.
8. **Testatine e margini.** Le testatine si confrontano sulle sole lettere, così
   pagine pari e dispari ed errori di OCR non le separano. Copyright, DOI e
   indirizzi web nei margini cadono anche se compaiono una volta sola, quando
   sono in corpo minore o staccati dal testo.

Sezioni (`parsers/sections.py`, `parsers/registry.py`):

- I titoli vengono normalizzati prima della classificazione: senza numerazione,
  senza lettere spaziate ("a b s t r a c t"), senza maiuscoletto spezzato.
- **Parti finali.** Ringraziamenti, finanziamenti, contributi, conflitti di
  interesse e disponibilità dei dati chiudono la sezione precedente e non ne
  ereditano il ruolo.
- **Titoli ignoti.** Un titolo ignoto allo stesso livello di "Methods" resta nei
  Metodi (`inherited_from_preceding_section`, confidenza 0.55) fino alla grande
  sezione successiva.
- **Indizi lessicali.** Gli indizi dei Metodi ("treatment", "imaging") non
  valgono dentro Risultati, Discussione o Introduzione, né nel titolo
  dell'articolo.
- **Didascalie.** Ogni didascalia è una sezione propria, `figure_legend` o
  `table_caption`, con l'etichetta come titolo. Il testo che segue riprende il
  ruolo della sezione interrotta. Le sole didascalie non bastano a evitare il
  ripiego sui Metodi.
- **Sommario.** I titoli di un sommario strutturato sono parti del sommario
  quando si ripetono dopo in sezioni lunghe (almeno due, meno di 300 parole
  ciascuna fino al titolo successivo). Senza titolo, il sommario è il primo
  paragrafo di almeno 80 parole, in frasi e senza affiliazioni, prima delle
  grandi sezioni (`front_matter_paragraph`, confidenza 0.6).
- **Statistica.** Vale anche "Data analysis". Un titolo in linea che è
  esattamente una sottosezione dei Metodi ("Statistical Analysis.") vale anche
  senza grassetto riconosciuto. Prima dell'Introduzione o del titolo "Methods"
  una sottosezione dei Metodi appartiene al sommario.

**Ripiego.** Se la lettura del layout fallisce, resta il testo di pypdf, con i
titoli riconosciuti riga per riga e un avviso nel documento. Le pagine con testo
ruotato (tabelle in orizzontale) sono lette da pypdf ed entrano nel flusso
nell'ordine delle pagine.

## Misura

**Corpus.** PreClinIE: articoli preclinici con la sezione Metodi estratta a mano
dagli annotatori, licenza MIT. Uso consentito dalla determinazione D3 per lo
studio locale; nessun testo entra nel repository o nel training. Gli articoli
sono divisi per hash dell'identificativo:

- sviluppo: guardato durante le correzioni;
- controllo: 412 articoli mai guardati.

**Metrica.** Sovrapposizione delle parole fra le sezioni marcate come Metodi
(Metodi, campioni, statistica, esclusioni) e i Metodi curati.

**Risultati sul controllo** (412 PDF, una sola misura finale):

| | prima | dopo |
|---|---|---|
| Articoli ridotti a una sola sezione | 247/250 | 3/412 |
| Articoli con una sezione Metodi riconosciuta | 2/250 | 402/412 |
| Precisione del testo Metodi (media) | 0.236 | 0.905 |
| Richiamo del testo Metodi (media) | 0.978 (tutto il documento) | 0.924 |
| F1 medio | 0.372 | 0.905 |
| Articoli con F1 ≥ 0.8 | 2/250 | 366/412 |
| Tempo per PDF (mediana, p95) | 1.64 s, 3.1 s | 0.71 s, 1.45 s |

Il "prima" è stato misurato sui primi 250 articoli del controllo.

Sullo sviluppo (120 articoli) l'F1 medio è 0.941, con 113/120 articoli ≥ 0.8.

**Seconda misura (29 settembre, legende, sommario, statistica).** Stesso
metodo; il sommario è confrontato con quello curato di PreClinIE, la
sottosezione statistica con i Metodi curati che la intitolano.

| Controllo, 412 PDF | prima | dopo |
|---|---|---|
| Precisione del testo Metodi | 0.905 | 0.937 |
| Richiamo del testo Metodi | 0.924 | 0.919 |
| F1 medio | 0.905 | 0.918 |
| Articoli con F1 ≥ 0.8 | 366 | 371 |
| Sommario riconosciuto | non misurato | 392 (F1 0.786) |
| Sottosezione statistica | non misurato | 287 su 299 |
| Legende come sezione propria | 0 | 2 339 |

| Sviluppo, 444 PDF | prima | dopo |
|---|---|---|
| F1 medio del testo Metodi | 0.917 | 0.935 |
| Sommario riconosciuto | 256 (F1 0.466) | 432 (F1 0.836) |
| Sottosezione statistica | 272 su 325 | 313 su 325 |
| Paragrafi che cominciano in minuscolo (frasi spezzate) | 6 865 | 6 187 |

Il richiamo dei Metodi sul controllo scende di 0.005: parte del testo che prima
cadeva nei Metodi erano didascalie, che i Metodi curati non contengono. Il
tempo di ricostruzione del layout è 0.03 s per articolo (mediana); il resto è la
lettura di pdfplumber (0.85 s di mediana su un campione letto un PDF alla
volta).

**Terza misura (29 settembre, sera).** Correzioni trovate guardando gli
articoli di sviluppo sotto 0.8:

- i manoscritti degli autori (NIH, PMC) spostano "Results" a sinistra del testo
  e il filtro dei margini lo cancellava: ora nel margine restano le parole in
  grassetto o in corpo maggiore;
- titoli dei Metodi mancanti ("Animals and Methods", "Research design and
  methods", "Experimental methods", "STAR+METHODS", "Materials"); "Results" vale
  solo come titolo intero, non "Results of EVAC embolization";
- "Materials and Methods" in corpo minore resta di primo livello; un titolo del
  vocabolario non assorbe il sottotitolo sotto; "1. Introduction" in tondo e da
  solo nella sua banda e un titolo;
- non sono titoli: code di frase ("CA, USA)."), righe fatte per meta di cifre
  e simboli, diciture editoriali ("2010 WILEY-LISS, INC."), righe che completano
  una frase lasciata aperta dalla riga piena sopra;
- bibliografie senza titolo: tre o piu voci consecutive diventano Bibliografia
  (1 336 voci su 97 articoli di sviluppo, nessun paragrafo vero preso);
- sottosezione statistica: titoli numerati in linea ("2.10. Statistical
  Analysis."), tutti minuscoli ma in grassetto, separati solo da spazio,
  in grassetto senza punto;
- sommario: parti di sommari strutturati per rivista ("BACKGROUND AND
  PURPOSE", "KEY RESULTS", "Objective"), "Background" subito prima di
  "Introduction", "Significance" escluso; un sommario intitolato oltre 400
  parole cede il resto (introduzione senza titolo);
- piedi di pagina NIH ripetuti poco sopra il margine e righe di solo DOI tolti.

| Controllo, 412 PDF | prima misura | seconda | terza |
|---|---|---|---|
| Precisione del testo Metodi | 0.905 | 0.937 | 0.956 |
| Richiamo del testo Metodi | 0.924 | 0.919 | 0.922 |
| F1 medio | 0.905 | 0.918 | 0.931 |
| Articoli con F1 ≥ 0.8 | 366 | 371 | 378 |
| Sommario riconosciuto | - | 392 (F1 0.786) | 394 (F1 0.812) |
| Sottosezione statistica | - | 287 su 299 | 290 su 299 |
| Tempo per PDF (mediana) | 0.71 s | - | 0.54 s |

Sullo sviluppo (444 PDF) l'F1 medio dei Metodi e 0.949, 425 articoli ≥ 0.8, la
sottosezione statistica e trovata in 324 su 325 (l'ultimo non ha titolo). Quasi
tutti gli articoli sotto 0.8 rimasti hanno Metodi curati che includono altro
(Risultati, Ringraziamenti, piedi di pagina, bibliografia): oltre questo punto
la misura non distingue piu i miglioramenti.

**Guasti residui.**

- Titoli di sezione con lo stesso stile del testo e senza termini noti.
- Articoli brevi il cui titolo "Methods" non esiste.
- PDF senza font riconoscibili (scansioni con OCR incorporato).
- Ordine di lettura su pagine con bibliografia e testo affiancati.
- Etichette interne alle figure vettoriali: restano come brevi paragrafi.

Il banco di misura resta locale perché usa i testi degli articoli. Lo si rifà con
lo stesso metodo quando cambia il parser.
