/** "Testo per comitato etico / finanziamento": giustificazione della numerosità. */

import { useId, useState } from "react";

import { TechnicalDetails, TechToken } from "../plainLanguage";
import {
  powerJustification,
  toolError,
  type SampleSizeJustification,
  type SimplePowerRequest,
  type ToolError,
  type ToolLanguage,
} from "../toolsApi";
import { CopyDownloadBar, ToolErrorNotice, tr } from "../tools/ToolCommon";

export function JustificationPanel({
  language,
  request,
}: {
  language: ToolLanguage;
  /** Richiesta già calcolata con successo; undefined finché non c'è un risultato. */
  request: SimplePowerRequest | undefined;
}) {
  const baseId = useId();
  const [question, setQuestion] = useState("");
  const [textLanguage, setTextLanguage] = useState<ToolLanguage>(language);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<SampleSizeJustification>();
  const [error, setError] = useState<ToolError>();

  const prepare = async () => {
    if (!request) return;
    setBusy(true);
    setError(undefined);
    setResult(undefined);
    try {
      const trimmed = question.trim();
      const response = await powerJustification({
        request,
        ...(trimmed ? { question: trimmed } : {}),
      });
      setResult(response.justification);
    } catch (caught) {
      setError(toolError(caught, language));
    } finally {
      setBusy(false);
    }
  };

  const markdown = result ? (textLanguage === "it" ? result.markdown_it : result.markdown_en) : "";
  const plain = result ? (textLanguage === "it" ? result.text_it : result.text_en) : "";

  return (
    <section className="tool-card" aria-labelledby={`${baseId}-title`}>
      <h3 id={`${baseId}-title`}>{tr(language, "Testo per comitato etico / finanziamento", "Text for the ethics committee / funding")}</h3>
      <p className="muted">
        {tr(
          language,
          "Prepara una giustificazione della numerosità dal calcolo qui sopra. È una bozza da rivedere con il biostatistico.",
          "Prepares a sample-size justification from the calculation above. It is a draft to review with the biostatistician.",
        )}
      </p>
      <label className="field-label" htmlFor={`${baseId}-question`}>
        {tr(language, "Domanda dello studio (facoltativa)", "Study question (optional)")}
        <textarea
          id={`${baseId}-question`}
          rows={2}
          maxLength={2000}
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
        />
      </label>
      <div className="tool-actions">
        <button type="button" className="button compact" onClick={prepare} disabled={!request || busy}>
          {busy ? tr(language, "Preparo il testo…", "Preparing the text…") : tr(language, "Prepara il testo", "Prepare the text")}
        </button>
        {!request && (
          <span className="muted">
            {tr(language, "Serve prima un calcolo riuscito.", "A successful calculation is needed first.")}
          </span>
        )}
      </div>
      {error && <ToolErrorNotice error={error} language={language} />}
      {result && (
        <>
          <fieldset className="tool-inline-choice">
            <legend>{tr(language, "Lingua del testo", "Text language")}</legend>
            <label>
              <input type="radio" name={`${baseId}-lang`} checked={textLanguage === "it"} onChange={() => setTextLanguage("it")} />
              Italiano
            </label>
            <label>
              <input type="radio" name={`${baseId}-lang`} checked={textLanguage === "en"} onChange={() => setTextLanguage("en")} />
              English
            </label>
          </fieldset>
          <pre className="tool-pre tool-justification" aria-label={tr(language, "Testo della giustificazione", "Justification text")}>
            {markdown}
          </pre>
          <CopyDownloadBar
            language={language}
            groupLabel={tr(language, "Copia o scarica la giustificazione", "Copy or download the justification")}
            copyLabel={tr(language, "Copia il testo", "Copy the text")}
            copyValue={markdown}
            baseName={`giustificazione-numerosita-${textLanguage}`}
            formats={[
              { extension: "md", text: markdown, type: "text/markdown" },
              { extension: "txt", text: plain },
            ]}
          />
          <TechnicalDetails language={language}>
            <p>
              <TechToken>{result.strategy}</TechToken> · {result.software} ·{" "}
              <TechToken>{`scientific_validation_status = ${result.scientific_validation_status}`}</TechToken>
            </p>
            {result.references.length > 0 && (
              <ul>
                {result.references.map((reference) => (
                  <li key={reference}>{reference}</li>
                ))}
              </ul>
            )}
          </TechnicalDetails>
        </>
      )}
    </section>
  );
}
