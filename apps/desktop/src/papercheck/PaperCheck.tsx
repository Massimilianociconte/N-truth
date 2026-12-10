/** Schermata "Controlla un articolo / Check a paper": coerenza delle statistiche riportate.
 *
 * Il file va solo al motore locale (/v1/forensics/document/upload). Gli esiti
 * sono "coerente", "incoerenza da verificare" o "non verificabile": mai giudizi
 * sugli autori. L'aiuto ARRIVE dice cosa è stato trovato nel testo, non se
 * l'articolo rispetta le linee guida.
 */

import { FileSearch } from "lucide-react";
import { useId, useState } from "react";

import { TechnicalDetails, TechToken } from "../plainLanguage";
import { ApiError } from "../apiTransport";
import {
  checkPaperUpload,
  PAPER_CHECK_ACCEPT,
  PAPER_CHECK_MAX_BYTES,
  parseInteger,
  toolError,
  type ArriveReport,
  type ArriveStatus,
  type DescriptiveFinding,
  type DocumentForensics,
  type ForensicsErrorDetail,
  type ForensicsLocation,
  type ForensicsVerdict,
  type StatisticFinding,
  type ToolError,
  type ToolLanguage,
} from "../toolsApi";
import { formatNumber, ToolErrorNotice, tr } from "../tools/ToolCommon";

const VERDICT_LABEL: Record<ForensicsVerdict | "NOT_APPLICABLE", { it: string; en: string }> = {
  INCONSISTENT: { it: "Incoerenza da verificare", en: "Inconsistency to check" },
  NOT_VERIFIABLE: { it: "Non verificabile", en: "Not verifiable" },
  CONSISTENT: { it: "Coerente", en: "Consistent" },
  NOT_APPLICABLE: { it: "Non applicabile", en: "Not applicable" },
};

/** Le risposte di errore del motore hanno solo ``message`` in italiano: qui la frase semplice, il resto nei dettagli. */
const PAPER_ERROR_TEXT: Record<string, { it: string; en: string }> = {
  forensics_unsupported_format: {
    it: "Questo tipo di file non si può controllare. Usa un PDF, un DOCX, un Markdown (.md) o un testo (.txt).",
    en: "This kind of file cannot be checked. Use a PDF, DOCX, Markdown (.md) or text (.txt) file.",
  },
  forensics_document_unreadable: {
    it: "Il file non si riesce a leggere. Prova a salvarlo di nuovo dal programma di origine, oppure in un altro formato.",
    en: "The file could not be read. Try saving it again from the program it came from, or in another format.",
  },
  forensics_input_rejected: {
    it: "Il file non è stato accettato dai controlli di sicurezza locali.",
    en: "The file was not accepted by the local safety checks.",
  },
  forensics_empty_upload: { it: "Il file è vuoto.", en: "The file is empty." },
  forensics_payload_too_large: {
    it: "Il file è troppo grande: il limite è 64 MB.",
    en: "The file is too large: the limit is 64 MB.",
  },
  forensics_invalid_options: {
    it: "Una delle opzioni non è valida. Controlla n per gruppo.",
    en: "One of the options is not valid. Check n per group.",
  },
};

function paperCheckError(caught: unknown, language: ToolLanguage): ToolError {
  const base = toolError(caught, language);
  if (!(caught instanceof ApiError) || !caught.detail || typeof caught.detail !== "object" || Array.isArray(caught.detail)) return base;
  const detail = caught.detail as ForensicsErrorDetail;
  const text = PAPER_ERROR_TEXT[detail.code];
  const technical = [`HTTP ${caught.status}`, detail.message].filter(Boolean).join(" · ");
  return {
    ...base,
    message: text ? tr(language, text.it, text.en) : base.message,
    code: detail.code,
    technical,
  };
}

const VERDICT_ORDER: ForensicsVerdict[] = ["INCONSISTENT", "NOT_VERIFIABLE", "CONSISTENT"];

const ARRIVE_LABEL: Record<ArriveStatus, { it: string; en: string }> = {
  FOUND: { it: "Trovato", en: "Found" },
  UNCLEAR: { it: "Poco chiaro", en: "Unclear" },
  NOT_FOUND: { it: "Non trovato", en: "Not found" },
};

const CHECK_LABEL: Record<DescriptiveFinding["check"], { it: string; en: string }> = {
  grim: { it: "Medie di dati interi (GRIM)", en: "Means of whole-number data (GRIM)" },
  percentage: { it: "Percentuali", en: "Percentages" },
  summary_statistics: { it: "Test ricalcolati da medie e SD (t, ANOVA)", en: "Tests recomputed from means and SD (t, ANOVA)" },
};

const SOURCE_LABEL: Record<string, { it: string; en: string }> = {
  body: { it: "Testo", en: "Text" },
  caption: { it: "Didascalia", en: "Legend" },
  table: { it: "Tabella", en: "Table" },
  table_text: { it: "Testo di una tabella", en: "Table text" },
};

export function locationText(location: ForensicsLocation, language: ToolLanguage): string {
  const parts: string[] = [];
  const source = SOURCE_LABEL[location.source];
  if (location.table) {
    // Il motore chiama le tabelle "table-1", "table-2"…: si mostra il numero; altri nomi restano tra virgolette.
    const numbered = /^table-(\d+)$/.exec(location.table);
    parts.push(
      numbered
        ? tr(language, `Tabella ${numbered[1]}`, `Table ${numbered[1]}`)
        : tr(language, `Tabella «${location.table}»`, `Table “${location.table}”`),
    );
  } else if (source) parts.push(tr(language, source.it, source.en));
  // Righe e paragrafi arrivano contati da 0: si mostrano contati da 1, come fa il motore.
  if (location.row != null) parts.push(tr(language, `riga ${location.row + 1}`, `row ${location.row + 1}`));
  if (location.column) parts.push(tr(language, `colonna «${location.column}»`, `column “${location.column}”`));
  if (location.section) parts.push(tr(language, `sezione «${location.section}»`, `section “${location.section}”`));
  if (location.paragraph != null)
    parts.push(tr(language, `paragrafo ${location.paragraph + 1}`, `paragraph ${location.paragraph + 1}`));
  if (location.page != null) parts.push(tr(language, `pagina ${location.page}`, `page ${location.page}`));
  if (location.label) parts.push(location.label);
  return parts.join(" · ");
}

export function PaperCheck({ language, active }: { language: ToolLanguage; active: boolean }) {
  const id = useId();
  const [file, setFile] = useState<File>();
  const [tables, setTables] = useState(true);
  const [integerData, setIntegerData] = useState(false);
  const [nPerGroup, setNPerGroup] = useState("");
  const [arrive, setArrive] = useState(false);
  const [busy, setBusy] = useState(false);
  const [localError, setLocalError] = useState<string>();
  const [apiError, setApiError] = useState<ToolError>();
  const [report, setReport] = useState<DocumentForensics>();
  const [checkedIntegerData, setCheckedIntegerData] = useState(false);

  const submit = async () => {
    setLocalError(undefined);
    setApiError(undefined);
    if (!file) {
      setLocalError(tr(language, "Scegli un file da controllare.", "Choose a file to check."));
      return;
    }
    if (file.size > PAPER_CHECK_MAX_BYTES) {
      setLocalError(tr(language, "Il file è troppo grande: il limite è 64 MB.", "The file is too large: the limit is 64 MB."));
      return;
    }
    const n = nPerGroup.trim() ? parseInteger(nPerGroup) : undefined;
    if (nPerGroup.trim() && (n === undefined || n < 2 || n > 100000)) {
      setLocalError(tr(language, "n per gruppo: numero intero da 2 a 100000.", "n per group: whole number from 2 to 100000."));
      return;
    }
    setBusy(true);
    setReport(undefined);
    try {
      const response = await checkPaperUpload(file, {
        tables,
        integer_data: integerData,
        arrive,
        ...(n !== undefined ? { n_per_group: n } : {}),
      });
      setReport(response.document_forensics);
      setCheckedIntegerData(integerData);
    } catch (caught) {
      setApiError(paperCheckError(caught, language));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      id="papercheck-panel"
      className={`panel tool-screen ${active ? "focused-panel" : ""}`}
      aria-labelledby="papercheck-heading"
    >
      <header className="tool-heading">
        <span className="eyebrow">{tr(language, "Strumenti · Lettura critica", "Tools · Critical reading")}</span>
        <h2 id="papercheck-heading">
          <FileSearch size={22} aria-hidden="true" /> {tr(language, "Controlla un articolo", "Check a paper")}
        </h2>
        <p>
          {tr(
            language,
            "Ricalcola le statistiche riportate in testo, didascalie e tabelle e indica dove i numeri non tornano tra loro. Funziona anche senza un progetto aperto.",
            "Recomputes the statistics reported in text, legends and tables and shows where the numbers do not agree with each other. Works without an open project.",
          )}
        </p>
        <p className="tool-disclaimer" role="note">
          {tr(
            language,
            "Un'incoerenza è da verificare: può dipendere da arrotondamenti, refusi o da un test diverso da quello assunto. Non è un giudizio sugli autori. Il file resta su questo computer: lo legge solo il motore locale.",
            "An inconsistency is something to check: it can come from rounding, typos or a test different from the one assumed. It is not a judgement on the authors. The file stays on this computer: only the local engine reads it.",
          )}
        </p>
      </header>

      <div className="tool-layout">
        <form
          className="tool-form"
          noValidate
          aria-label={tr(language, "File e opzioni del controllo", "File and check options")}
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <fieldset className="tool-card">
            <legend>{tr(language, "Articolo", "Paper")}</legend>
            <label className="field-label" htmlFor={`${id}-file`}>
              {tr(language, "File dell'articolo (PDF, DOCX, Markdown o testo)", "Paper file (PDF, DOCX, Markdown or text)")}
              <input
                id={`${id}-file`}
                type="file"
                accept={PAPER_CHECK_ACCEPT}
                onChange={(event) => {
                  setFile(event.target.files?.[0]);
                  setReport(undefined);
                }}
              />
            </label>
          </fieldset>
          <fieldset className="tool-card">
            <legend>{tr(language, "Opzioni", "Options")}</legend>
            <label className="tool-check">
              <input type="checkbox" checked={tables} onChange={(event) => setTables(event.target.checked)} />
              <span>{tr(language, "Leggi anche le tabelle", "Also read the tables")}</span>
            </label>
            <label className="tool-check">
              <input type="checkbox" checked={integerData} onChange={(event) => setIntegerData(event.target.checked)} />
              <span>
                {tr(language, "I dati originali sono numeri interi (punteggi, conteggi)", "The original data are whole numbers (scores, counts)")}
                <small>
                  {tr(
                    language,
                    "Solo se lo sai: abilita il controllo delle medie di dati interi (GRIM).",
                    "Only if you know it: enables the check of means of whole-number data (GRIM).",
                  )}
                </small>
              </span>
            </label>
            <label className="field-label" htmlFor={`${id}-n`}>
              {tr(language, "n per gruppo, se dichiarato (facoltativo)", "n per group, if stated (optional)")}
              <input id={`${id}-n`} type="text" inputMode="numeric" value={nPerGroup} onChange={(event) => setNPerGroup(event.target.value)} />
            </label>
            <label className="tool-check">
              <input type="checkbox" checked={arrive} onChange={(event) => setArrive(event.target.checked)} />
              <span>
                {tr(language, "Cerca i punti ARRIVE Essential 10 (studi su animali)", "Look for the ARRIVE Essential 10 items (animal studies)")}
              </span>
            </label>
          </fieldset>
          <div className="tool-actions">
            <button type="submit" className="button primary" disabled={busy}>
              {busy ? tr(language, "Controllo in corso…", "Checking…") : tr(language, "Controlla", "Check")}
            </button>
            {localError && <span className="field-error" role="alert">{localError}</span>}
          </div>
        </form>

        <div className="tool-results" aria-live="polite">
          {apiError && <ToolErrorNotice error={apiError} language={language} />}
          {!report && !apiError && (
            <p className="muted tool-empty">
              {tr(language, "Scegli un file e premi Controlla: qui compare cosa è stato trovato.", "Choose a file and press Check: what was found appears here.")}
            </p>
          )}
          {report && <PaperReport report={report} language={language} integerData={checkedIntegerData} />}
        </div>
      </div>
    </section>
  );
}

function StatisticItem({ finding, language }: { finding: StatisticFinding; language: ToolLanguage }) {
  const lines: string[] = [];
  if (finding.p_value != null)
    lines.push(tr(language, `p riportato ${finding.p_relation ?? "="} ${formatNumber(language, finding.p_value, 4)}`, `reported p ${finding.p_relation ?? "="} ${formatNumber(language, finding.p_value, 4)}`));
  if (finding.computed_p != null) lines.push(tr(language, `p ricalcolato ≈ ${formatNumber(language, finding.computed_p, 4)}`, `recomputed p ≈ ${formatNumber(language, finding.computed_p, 4)}`));
  if (finding.computed_range)
    lines.push(
      tr(
        language,
        `con l'arrotondamento del valore riportato: tra ${formatNumber(language, finding.computed_range[0], 4)} e ${formatNumber(language, finding.computed_range[1], 4)}`,
        `allowing for rounding of the reported value: between ${formatNumber(language, finding.computed_range[0], 4)} and ${formatNumber(language, finding.computed_range[1], 4)}`,
      ),
    );
  if (finding.one_tailed_considered) lines.push(tr(language, "considerato anche il test a una coda", "one-sided test also considered"));
  return (
    <li className="paper-finding">
      <p className="paper-finding-head">
        <code>{finding.raw}</code>
        <span className="paper-location">{locationText(finding.location, language)}</span>
      </p>
      {lines.length > 0 && (
        <ul className="paper-arithmetic">
          {lines.map((line) => <li key={line}>{line}</li>)}
        </ul>
      )}
      {finding.conclusion_changes && (
        <p className="paper-conclusion">
          {tr(
            language,
            "Con il valore ricalcolato cambierebbe la conclusione (significativo o no): da verificare con attenzione.",
            "With the recomputed value the conclusion (significant or not) would change: check carefully.",
          )}
        </p>
      )}
      <TechnicalDetails language={language}>
        {(finding.note || finding.origin_note) && (
          <p>
            {tr(language, "Nota del motore: ", "Engine note (Italian only): ")}
            {[finding.note, finding.origin_note].filter(Boolean).join(" ")}
          </p>
        )}
        <p>
          <TechToken>{finding.kind}</TechToken> · <TechToken>{finding.status}</TechToken>
          {finding.statistic != null && <> · stat = {formatNumber(language, finding.statistic, 4)}</>}
          {finding.df1 != null && <> · df1 = {finding.df1}</>}
          {finding.df2 != null && <> · df2 = {finding.df2}</>}
          {finding.implied_n.length > 0 && <> · implied n = {finding.implied_n.join(", ")}</>}
          {finding.origin && <> · <TechToken>{finding.origin}</TechToken></>}
        </p>
      </TechnicalDetails>
    </li>
  );
}

function DescriptiveItem({ finding, language }: { finding: DescriptiveFinding; language: ToolLanguage }) {
  // GRIM: media e n controllati (``details`` di ``ntruth.forensics.descriptives.grim``) distinguono i gruppi della stessa riga.
  const grimMean = finding.check === "grim" && typeof finding.details.mean === "string" ? finding.details.mean : undefined;
  const grimN = finding.check === "grim" && typeof finding.details.n === "number" ? finding.details.n : undefined;
  return (
    <li className="paper-finding">
      <p className="paper-finding-head">
        <span className="paper-verdict">{tr(language, VERDICT_LABEL[finding.verdict].it, VERDICT_LABEL[finding.verdict].en)}</span>
        <span className="paper-location">{locationText(finding.location, language)}</span>
      </p>
      <p>{language === "it" ? finding.message_it : finding.message_en}</p>
      {grimMean !== undefined && (
        <p className="paper-grim-input">
          {tr(language, `Media controllata: ${grimMean}`, `Mean checked: ${grimMean}`)}
          {grimN !== undefined && ` · n = ${grimN}`}
        </p>
      )}
      {finding.excerpt && <blockquote className="paper-quote">{finding.excerpt}</blockquote>}
      {finding.arithmetic.length > 0 && (
        <>
          {/* Le righe di calcolo arrivano dal motore solo in italiano. */}
          {language === "en" && <p className="muted paper-arithmetic-caption">Calculation as written by the engine (Italian):</p>}
          <ul className="paper-arithmetic">
            {finding.arithmetic.map((line) => <li key={line}><code>{line}</code></li>)}
          </ul>
        </>
      )}
      {(finding.flags.length > 0 || finding.context.length > 0) && (
        <TechnicalDetails language={language}>
          {finding.context.length > 0 && (
            <p>
              {tr(language, "Note del motore: ", "Engine notes (Italian only): ")}
              {finding.context.join(" · ")}
            </p>
          )}
          {finding.flags.length > 0 && <p>{finding.flags.map((flag) => <TechToken key={flag}>{flag}</TechToken>)}</p>}
        </TechnicalDetails>
      )}
    </li>
  );
}

function ArriveSection({ arrive, language }: { arrive: ArriveReport; language: ToolLanguage }) {
  return (
    <section className="tool-card" aria-labelledby="paper-arrive-title">
      <h3 id="paper-arrive-title">{tr(language, "Aiuto ARRIVE Essential 10", "ARRIVE Essential 10 aid")}</h3>
      <p className="tool-disclaimer" role="note">{language === "it" ? arrive.disclaimer_it : arrive.disclaimer_en}</p>
      <p>
        {tr(language, "Trovati", "Found")} {arrive.counts.FOUND ?? 0} · {tr(language, "poco chiari", "unclear")} {arrive.counts.UNCLEAR ?? 0} ·{" "}
        {tr(language, "non trovati", "not found")} {arrive.counts.NOT_FOUND ?? 0}
      </p>
      <ol className="paper-arrive-list">
        {arrive.items.map((item) => (
          <li key={item.key}>
            <p className="paper-finding-head">
              <strong>{item.number}. {language === "it" ? item.title_it : item.title_en}</strong>
              <span className="paper-verdict">{tr(language, ARRIVE_LABEL[item.status].it, ARRIVE_LABEL[item.status].en)}</span>
            </p>
            {(language === "it" ? item.note_it : item.note_en) && <p className="muted">{language === "it" ? item.note_it : item.note_en}</p>}
            {item.quotes.slice(0, 3).map((quote, index) => (
              <blockquote key={index} className="paper-quote">
                {quote.text}
                {quote.section && <cite> — {quote.section}</cite>}
              </blockquote>
            ))}
            {item.aspects_missing.length > 0 && (
              <TechnicalDetails language={language}>
                <p>
                  {tr(language, "Aspetti non trovati:", "Aspects not found:")}{" "}
                  {item.aspects_missing.map((aspect) => <TechToken key={aspect}>{aspect}</TechToken>)}
                </p>
              </TechnicalDetails>
            )}
          </li>
        ))}
      </ol>
      {arrive.conformity_statements.length > 0 && (
        <div>
          <h4>{tr(language, "Cosa dichiara l'articolo sulle linee guida (citato, non verificato)", "What the paper states about the guidelines (quoted, not verified)")}</h4>
          {arrive.conformity_statements.map((quote, index) => (
            <blockquote key={index} className="paper-quote">{quote.text}</blockquote>
          ))}
        </div>
      )}
      <TechnicalDetails language={language}>
        <p>
          {arrive.reference} · <TechToken>{arrive.crosswalk_status}</TechToken> ·{" "}
          <TechToken>{`scientific_validation_status = ${arrive.scientific_validation_status}`}</TechToken>
        </p>
      </TechnicalDetails>
    </section>
  );
}

function PaperReport({ report, language, integerData }: { report: DocumentForensics; language: ToolLanguage; integerData: boolean }) {
  const byVerdict = (verdict: ForensicsVerdict) => report.statistics.filter((item) => item.verdict === verdict);
  const descriptives = report.descriptives.filter((item) => item.check !== "grim" || integerData);
  const checks: DescriptiveFinding["check"][] = integerData ? ["grim", "percentage", "summary_statistics"] : ["percentage", "summary_statistics"];
  const sourceCounts = Object.entries(report.counts.statistics_by_source ?? {}).map(([source, verdicts]) => ({
    source,
    total: Object.values(verdicts ?? {}).reduce((sum, value) => sum + (Number(value) || 0), 0),
  }));
  return (
    <>
      <section className="tool-card" aria-labelledby="paper-summary-title">
        <h3 id="paper-summary-title">{tr(language, "Riepilogo", "Summary")}</h3>
        <dl className="tool-big-numbers">
          <div>
            <dt>{tr(language, "Statistiche trovate", "Statistics found")}</dt>
            <dd>{report.statistics.length}</dd>
          </div>
          {VERDICT_ORDER.map((verdict) => (
            <div key={verdict}>
              <dt>{tr(language, VERDICT_LABEL[verdict].it, VERDICT_LABEL[verdict].en)}</dt>
              <dd>{byVerdict(verdict).length}</dd>
            </div>
          ))}
        </dl>
        {sourceCounts.length > 0 && (
          <p className="muted">
            {sourceCounts
              .map(({ source, total }) => `${tr(language, SOURCE_LABEL[source]?.it ?? source, SOURCE_LABEL[source]?.en ?? source)}: ${total}`)
              .join(" · ")}
          </p>
        )}
        <TechnicalDetails language={language}>
          <p>
            {tr(language, "Lettore:", "Parser:")} <TechToken>{report.parser}</TechToken> · <TechToken>{report.parser_status}</TechToken> ·{" "}
            {tr(language, "avvisi di lettura", "read warnings")} {report.read_warnings.length} · {tr(language, "avvisi del lettore", "parser warnings")} {report.parser_warnings.length}
          </p>
        </TechnicalDetails>
      </section>

      <section className="tool-card" aria-labelledby="paper-stats-title">
        <h3 id="paper-stats-title">{tr(language, "Statistiche riportate", "Reported statistics")}</h3>
        {report.statistics.length === 0 && (
          <p className="muted">{tr(language, "Nessuna statistica riconosciuta nel file.", "No statistics recognised in the file.")}</p>
        )}
        {VERDICT_ORDER.map((verdict) => {
          const items = byVerdict(verdict);
          if (items.length === 0) return null;
          return (
            <div key={verdict} className="paper-group">
              <h4>
                {tr(language, VERDICT_LABEL[verdict].it, VERDICT_LABEL[verdict].en)} ({items.length})
              </h4>
              <ul className="paper-finding-list">
                {items.map((finding, index) => <StatisticItem key={`${finding.raw}-${index}`} finding={finding} language={language} />)}
              </ul>
            </div>
          );
        })}
      </section>

      <section className="tool-card" aria-labelledby="paper-desc-title">
        <h3 id="paper-desc-title">{tr(language, "Controlli sui valori descrittivi", "Checks on descriptive values")}</h3>
        {!integerData && (
          <p className="muted">
            {tr(
              language,
              "Il controllo GRIM non è stato eseguito: serve sapere che i dati originali sono numeri interi.",
              "The GRIM check was not run: it needs to know that the original data are whole numbers.",
            )}
          </p>
        )}
        {checks.map((check) => {
          const items = descriptives.filter((item) => item.check === check);
          return (
            <div key={check} className="paper-group">
              <h4>{tr(language, CHECK_LABEL[check].it, CHECK_LABEL[check].en)} ({items.length})</h4>
              {items.length === 0 ? (
                <p className="muted">{tr(language, "Niente da controllare in questo file.", "Nothing to check in this file.")}</p>
              ) : (
                <ul className="paper-finding-list">
                  {items.map((finding, index) => <DescriptiveItem key={`${check}-${index}`} finding={finding} language={language} />)}
                </ul>
              )}
            </div>
          );
        })}
      </section>

      {report.arrive && <ArriveSection arrive={report.arrive} language={language} />}
    </>
  );
}
