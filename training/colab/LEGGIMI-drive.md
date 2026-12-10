# Estrattore rapido su Google Colab: istruzioni

Questa cartella va su Google Drive, in `Il mio Drive/dataset-n-truth/` (la stessa
cartella della lane E18; se non c'è, creala con questo nome). Trascina dentro tutto
il contenuto: i due notebook, `lanes/` e `selection/`. Se Drive chiede di
sostituire un notebook che esiste già, rispondi sì.

Serve un runtime con GPU **A100** (va bene **L4**; non T4). Ogni notebook verifica
da solo file, hash, librerie e modello, e si ferma con un messaggio chiaro se
qualcosa non torna.

## Ordine

1. **Controllo di equivalenza, una volta sola.** Apri
   `fast_extract_select_colab.ipynb` in Colab, lascia `MODE = "equivalence"`,
   *Runtime → Esegui tutto*. Valuta `e20-base` sul dev E20 e lo confronta con le
   predizioni fatte sul Mac. Deve stampare `EQUIVALENZA OK`. Se stampa
   `EQUIVALENZA NON SUPERATA`, il training su Colab resta valido, ma la selezione
   dei checkpoint si fa sul Mac.
2. **Riferimento.** Stesso notebook, `MODE = "reference"`: `e20-base` sul nuovo
   dev E21, il termine di confronto.
3. **Training di una variante.** Apri `fast_extract_colab.ipynb`, scegli
   `VARIANT = "e21-base"`, *Esegui tutto*. Tieni aperta la scheda; se la sessione
   cade, *Esegui tutto* di nuovo con la stessa variante e riprende dall'ultimo
   checkpoint.
4. **Selezione della variante.** `fast_extract_select_colab.ipynb` con
   `MODE = "select"` e la stessa `VARIANT`.
5. Ripeti 3 e 4 per `e21-taskweights` e `e21-taskweights-lr2e-4`. L'ultima cella
   del notebook di selezione mette a confronto tutte le varianti e il riferimento.
6. **Test, una volta, sul Mac**: scarica `runs/<variante>/selection/selected-adapter`
   della variante vincente (le istruzioni sono in fondo al notebook di selezione).

### In parallelo

Ogni notebook aperto in una sua scheda ha un runtime suo. Se il piano Colab
concede due GPU insieme:

- il training (passo 3) non dipende dai passi 1 e 2: può girare in una scheda
  mentre l'altra fa equivalenza e poi riferimento;
- la selezione (passo 4) parte solo a training finito: il notebook lo controlla
  e si ferma con un messaggio se il training non è finito;
- mentre si seleziona una variante, nell'altra scheda può già partire il
  training della successiva;
- equivalenza e riferimento sono lo stesso notebook: uno dopo l'altro (cambia
  `MODE`, poi di nuovo *Esegui tutto*).

Le unità di calcolo totali sono le stesse: si risparmia solo tempo. Se Colab non
dà la seconda GPU, si va in sequenza.

## Tempi e costi stimati (A100)

| Passo | Tempo | Unità di calcolo Colab, circa |
|---|---|---|
| Equivalenza (misurata: 35 min, superata) | 35-40 min | 3-4 |
| Riferimento (misurato: 38 min) | 35-40 min | 3-4 |
| Training `e21-base` (misurato: 3,2 h attive) | 3-3,5 h | 18-21 |
| Training di una variante taskweights (23 003 iterazioni) | 3,5-4 h (su L4, misurato: 6 h) | 21-24 (su L4 meno) |
| Selezione di una variante (misurata: 6,25 h per 10 candidati; base riusata dopo la prima) | 5,5-6,5 h | 33-39 |

Tempi misurati su A100 80 GB, salvo dove indicato. Il training usa meno di 9 GB:
una L4 basta (1,1 iterazioni al secondo contro 1,7), con un costo orario molto
più basso. Per la selezione conviene l'A100. Se la sessione cade, *Esegui tutto*
riprende dall'ultimo checkpoint (perdi al massimo l'ultimo tratto, circa 25
minuti).

## Cosa c'è (e cosa no)

- `lanes/<variante>-<hash>/`: dati di training compressi, config, codice di
  training, attribuzioni delle licenze, registro d'uso dei dati.
- `selection/<nome>/`: codice di valutazione, file di sviluppo di E21 ed E20,
  adapter di `e20-base` con le sue predizioni MLX.
- Mai file di test, casi locali o pesi del modello (si scarica dal Hub alla
  revisione fissata e si verifica file per file).

Revoca: cancella `lanes/`, `selection/` e `runs/` da Drive e svuota il cestino.
