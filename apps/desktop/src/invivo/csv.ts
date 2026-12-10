/** CSV minimo: lettura dell'anteprima e scrittura della lista di randomizzazione. */

import type { InVivoRandomisation } from "../toolsApi";

/** Righe e celle da un CSV RFC 4180 (virgolette doppie, virgole e a capo nelle celle). */
export function csvRows(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let quoted = false;
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (quoted) {
      if (char === '"' && text[index + 1] === '"') {
        cell += '"';
        index += 1;
      } else if (char === '"') {
        quoted = false;
      } else {
        cell += char;
      }
    } else if (char === '"') {
      quoted = true;
    } else if (char === ",") {
      row.push(cell);
      cell = "";
    } else if (char === "\n" || char === "\r") {
      if (char === "\r" && text[index + 1] === "\n") index += 1;
      row.push(cell);
      rows.push(row);
      row = [];
      cell = "";
    } else {
      cell += char;
    }
  }
  if (cell !== "" || row.length > 0) {
    row.push(cell);
    rows.push(row);
  }
  return rows;
}

const escapeCell = (value: string | number | null) => {
  const text = value === null ? "" : String(value);
  return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
};

/** Lista di randomizzazione come CSV; seme e id della lista su ogni riga per riprodurla. */
export function randomisationCsv(randomisation: InVivoRandomisation): string {
  const header = ["sequence", "allocation_unit_id", "stratum", "cohort_id", "sex", "factor_level", "seed", "list_id"];
  const lines = randomisation.entries.map((entry) =>
    [
      entry.sequence,
      entry.allocation_unit_id,
      entry.stratum,
      entry.cohort_id,
      entry.sex,
      entry.factor_level,
      randomisation.seed,
      randomisation.list_id,
    ]
      .map(escapeCell)
      .join(","),
  );
  return `${[header.join(","), ...lines].join("\n")}\n`;
}
