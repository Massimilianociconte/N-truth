/** Pezzi condivisi dalle schermate strumenti (Potenza, Piano in vivo, Controlla un articolo). */

import { Copy, Download } from "lucide-react";
import { useState } from "react";

import { TechnicalDetails, TechToken } from "../plainLanguage";
import { copyText, downloadText, type ToolError, type ToolLanguage } from "../toolsApi";

export const tr = (language: ToolLanguage, it: string, en: string) => (language === "it" ? it : en);

export function formatNumber(language: ToolLanguage, value: number | null | undefined, digits = 3): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return new Intl.NumberFormat(language === "it" ? "it-IT" : "en-GB", {
    maximumFractionDigits: digits,
  }).format(value);
}

export function formatPercent(language: ToolLanguage, value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return new Intl.NumberFormat(language === "it" ? "it-IT" : "en-GB", {
    style: "percent",
    maximumFractionDigits: 1,
  }).format(value);
}

/** Messaggio di blocco o errore del motore, in parole semplici; il codice resta nei dettagli. */
export function ToolErrorNotice({
  error,
  language,
  fieldLabels = {},
}: {
  error: ToolError;
  language: ToolLanguage;
  fieldLabels?: Record<string, string>;
}) {
  const missing = error.missingFields.map((field) => fieldLabels[field] ?? field);
  return (
    <div className="tool-notice" role="alert">
      <strong>
        {error.gate
          ? tr(language, "Il calcolo si ferma a un controllo", "The computation stops at a check")
          : tr(language, "Il calcolo non è stato eseguito", "The computation was not run")}
      </strong>
      <p>{error.message}</p>
      {missing.length > 0 && (
        <p>
          {tr(language, "Da completare: ", "To complete: ")}
          {missing.join(", ")}
        </p>
      )}
      {(error.code || error.technical) && (
        <TechnicalDetails language={language}>
          <p>
            {error.code && <TechToken>{error.code}</TechToken>}
            {error.missingFields.length > 0 && (
              <> · {error.missingFields.map((field) => <TechToken key={field}>{field}</TechToken>)}</>
            )}
          </p>
          {error.technical && <pre className="tool-pre">{error.technical}</pre>}
        </TechnicalDetails>
      )}
    </div>
  );
}

export type ExportFormat = { extension: "md" | "txt" | "csv"; text: string; type?: string };

/** Copia negli appunti e scarica come file, tutto sul computer. */
export function CopyDownloadBar({
  language,
  copyLabel,
  copyValue,
  baseName,
  formats,
  groupLabel,
}: {
  language: ToolLanguage;
  copyLabel?: string;
  copyValue?: string;
  baseName: string;
  formats: ExportFormat[];
  groupLabel: string;
}) {
  const [copied, setCopied] = useState<"ok" | "fail">();
  return (
    <div className="tool-actions" role="group" aria-label={groupLabel}>
      {copyValue !== undefined && (
        <button
          type="button"
          className="button compact secondary"
          onClick={async () => setCopied((await copyText(copyValue)) ? "ok" : "fail")}
        >
          <Copy size={15} aria-hidden="true" /> {copyLabel ?? tr(language, "Copia", "Copy")}
        </button>
      )}
      {formats.map((format) => (
        <button
          key={format.extension}
          type="button"
          className="button compact"
          onClick={() => downloadText(`${baseName}.${format.extension}`, format.text, format.type)}
        >
          <Download size={15} aria-hidden="true" /> {tr(language, "Scarica", "Download")} .{format.extension}
        </button>
      ))}
      <span className="tool-copy-status" role="status">
        {copied === "ok"
          ? tr(language, "Copiato negli appunti.", "Copied to the clipboard.")
          : copied === "fail"
            ? tr(language, "Copia non riuscita: usa il download.", "Copy failed: use the download.")
            : ""}
      </span>
    </div>
  );
}
