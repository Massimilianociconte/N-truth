/** Curva di potenza in SVG semplice, con tabella dei dati come alternativa accessibile. */

import type { PowerCurve } from "../toolsApi";
import { formatNumber, formatPercent, tr } from "../tools/ToolCommon";
import type { ToolLanguage } from "../toolsApi";

const WIDTH = 560;
const HEIGHT = 260;
const PAD = { top: 16, right: 18, bottom: 42, left: 52 };

export function PowerCurveChart({
  curve,
  language,
  perGroup,
}: {
  curve: PowerCurve;
  language: ToolLanguage;
  /** Vero se N sull'asse è per gruppo (famiglie a due o più gruppi). */
  perGroup: boolean;
}) {
  const points = curve.points.filter((point) => point.power !== null) as Array<
    PowerCurve["points"][number] & { power: number }
  >;
  if (points.length < 2) {
    return (
      <p className="muted">
        {tr(language, "Non ci sono abbastanza punti per disegnare la curva.", "There are not enough points to draw the curve.")}
      </p>
    );
  }
  const xs = points.map((point) => point.x);
  const xMin = Math.min(...xs);
  const xMax = Math.max(...xs);
  const plotW = WIDTH - PAD.left - PAD.right;
  const plotH = HEIGHT - PAD.top - PAD.bottom;
  const sx = (x: number) => PAD.left + (xMax === xMin ? 0 : ((x - xMin) / (xMax - xMin)) * plotW);
  const sy = (y: number) => PAD.top + (1 - y) * plotH;
  const path = points.map((point, index) => `${index === 0 ? "M" : "L"}${sx(point.x).toFixed(1)},${sy(point.power).toFixed(1)}`).join(" ");
  const target = curve.target_power ?? undefined;
  const xLabel = perGroup
    ? tr(language, "N analizzabili per gruppo", "Analysable N per group")
    : tr(language, "N analizzabili in totale", "Total analysable N");
  const xTicks = [xMin, Math.round((xMin + xMax) / 2), xMax];
  const yTicks = [0, 0.25, 0.5, 0.75, 1];
  const description = tr(
    language,
    `Curva di potenza: con ${xLabel.toLowerCase()} da ${xMin} a ${xMax} la potenza va da ${formatPercent(language, points[0].power)} a ${formatPercent(language, points[points.length - 1].power)}.${target !== undefined ? ` Linea di riferimento alla potenza obiettivo ${formatPercent(language, target)}.` : ""} I valori sono nella tabella dei dati.`,
    `Power curve: with ${xLabel.toLowerCase()} from ${xMin} to ${xMax} the power goes from ${formatPercent(language, points[0].power)} to ${formatPercent(language, points[points.length - 1].power)}.${target !== undefined ? ` Reference line at the target power ${formatPercent(language, target)}.` : ""} The values are in the data table.`,
  );

  return (
    <figure className="power-curve">
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        role="img"
        aria-label={description}
        className="power-curve-svg"
        preserveAspectRatio="xMidYMid meet"
      >
        {yTicks.map((tick) => (
          <g key={`y-${tick}`}>
            <line x1={PAD.left} x2={WIDTH - PAD.right} y1={sy(tick)} y2={sy(tick)} className="power-grid" />
            <text x={PAD.left - 8} y={sy(tick) + 4} textAnchor="end" className="power-axis-text">
              {formatPercent(language, tick)}
            </text>
          </g>
        ))}
        {xTicks.map((tick, index) => (
          <text key={`x-${index}`} x={sx(tick)} y={HEIGHT - PAD.bottom + 18} textAnchor="middle" className="power-axis-text">
            {tick}
          </text>
        ))}
        <text x={PAD.left + plotW / 2} y={HEIGHT - 6} textAnchor="middle" className="power-axis-label">
          {xLabel}
        </text>
        <text
          x={14}
          y={PAD.top + plotH / 2}
          textAnchor="middle"
          transform={`rotate(-90 14 ${PAD.top + plotH / 2})`}
          className="power-axis-label"
        >
          {tr(language, "Potenza", "Power")}
        </text>
        {target !== undefined && (
          <g>
            <line x1={PAD.left} x2={WIDTH - PAD.right} y1={sy(target)} y2={sy(target)} className="power-target" />
            <text x={WIDTH - PAD.right} y={sy(target) - 6} textAnchor="end" className="power-axis-text">
              {tr(language, "obiettivo", "target")} {formatPercent(language, target)}
            </text>
          </g>
        )}
        <path d={path} className="power-line" />
        {points.map((point) => (
          <circle key={point.x} cx={sx(point.x)} cy={sy(point.power)} r={2.6} className="power-dot" />
        ))}
      </svg>
      <figcaption className="muted">
        {tr(
          language,
          "La curva mostra come cambia la potenza al variare di N, con l'effetto e l'alfa dichiarati.",
          "The curve shows how power changes as N changes, with the declared effect and alpha.",
        )}
      </figcaption>
      <details className="tool-data-table">
        <summary>{tr(language, "Tabella dei dati del grafico", "Chart data table")}</summary>
        <div className="d0-table-wrap">
          <table>
            <caption className="sr-only">{tr(language, "Potenza per ciascun N della curva", "Power for each N on the curve")}</caption>
            <thead>
              <tr>
                <th scope="col">{xLabel}</th>
                <th scope="col">{tr(language, "N analizzabili in totale", "Total analysable N")}</th>
                <th scope="col">{tr(language, "Potenza", "Power")}</th>
              </tr>
            </thead>
            <tbody>
              {points.map((point) => (
                <tr key={point.x}>
                  <td>{point.x}</td>
                  <td>{point.n_total ?? "—"}</td>
                  <td>{formatPercent(language, point.power)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="muted">
          {tr(language, "Effetto usato:", "Effect used:")} {formatNumber(language, points[0].effect)}
        </p>
      </details>
    </figure>
  );
}
