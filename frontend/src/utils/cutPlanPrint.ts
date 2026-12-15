// Plan de découpe 2D, A4 portrait, noir et blanc, à imprimer derrière la feuille de commande D365.
// Mise en page seulement : toutes les cotes (dév, butées, chute) viennent du backend (/calculate).
// Seule mise à l'échelle : la largeur de chaque tôle est proportionnelle à la plus large du plan (affichage).
// L'impression passe par la boîte d'impression du navigateur (copie du cadre caché de boundSheetPrint.ts).
import type { ShapedPiece, SlitNestResult, ScrapKind } from '../types';
import type { PieceSummaryEntry } from '../api';

export interface CutPlanSheet {
  motherWidth: number;
  motherLength: number;
  material?: string;
  slits: SlitNestResult[];
}

export interface CutPlanData {
  sheets: CutPlanSheet[];
  chutePieces: PieceSummaryEntry[];
  manualPieces: ShapedPiece[]; // pièces hors découpe : absentes du plan, rappelées en bas
  orderNumber: string; // vide si absent ou invalide
  timestamp: string; // heure du calcul, déjà formatée par l'adaptateur
}

const esc = (s: string) =>
  s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c] as string);

const num = (n: number) => n.toLocaleString('fr-BE', { maximumFractionDigits: 3 });
// Longueur en mètres avec deux décimales (« 0,30 m ») pour les reprises raccourcies
const metres = (n: number) => n.toLocaleString('fr-BE', { minimumFractionDigits: 2, maximumFractionDigits: 3 });

// Proportion d'affichage (0..1) d'une cote sur la largeur de la tôle : place les traits, n'imprime aucun chiffre
const pct = (x: number, width: number) => (width > 0 ? (x / width) * 100 : 0);
// En dessous de cette part de la page, un texte ne tient plus dans sa bande : il passe sur la ligne du dessus
const NARROW_PAGE_FRACTION = 0.07;
const SCRAP_TEXT_PAGE_FRACTION = 0.22;

// reuser : tôle qui reprend la chute ; son bout tronçonné en tête (offcutCutLength) vient du backend
function scrapText(slit: SlitNestResult, kind: ScrapKind, reuser?: SlitNestResult): string {
  if (kind === 'REEMPLOYEE') {
    const shortened =
      reuser?.offcutCutLength && reuser.motherLength
        ? ` × ${metres(reuser.motherLength)} m (${metres(reuser.offcutCutLength)} m tronçonnés)`
        : '';
    return `Réemployée${slit.scrapReusedByOpIndex ? ` en #${slit.scrapReusedByOpIndex}` : ''} ${slit.scrapWidth}${shortened}`;
  }
  if (kind === 'RANGEE') return `Chute ${slit.scrapWidth}`;
  if (kind === 'PERTE') return `Perte ${slit.scrapWidth}`;
  return '';
}

interface Label {
  text: string;
  centerPct: number;
  widthFrac: number; // part de la largeur du plan occupée par la zone
  cls: string;
}

function sheetHtml(sheet: CutPlanSheet, index: number, maxWidth: number, sheets: CutPlanSheet[]): string {
  const slit = sheet.slits[0];
  if (!slit) return '';
  const W = sheet.motherWidth;
  const kind: ScrapKind = slit.scrapKind ?? 'AUCUNE';
  const cuts = slit.cutPositions ?? [];
  const reused = slit.sourceType === 'REUSED_OFFCUT';
  const length = sheet.motherLength; // longueur gardée ; sur une reprise, la longueur d'origine de la chute est écrite à côté
  const svgWidthPct = (W / maxWidth) * 100; // échelle commune à toutes les tôles
  const wPage = W / maxWidth; // part de la page

  const above: Label[] = [];
  const inside: Label[] = [];
  const below: Label[] = [];
  const place = (l: Label, minFrac = NARROW_PAGE_FRACTION) =>
    l.widthFrac * wPage < minFrac ? above.push(l) : inside.push(l);

  cuts.forEach((c) => {
    place({ text: String(c.dev), centerPct: pct((c.xStartMm + c.xEndMm) / 2, W), widthFrac: (c.xEndMm - c.xStartMm) / W, cls: 'dev' });
    below.push({ text: String(c.xEndMm), centerPct: pct(c.xEndMm, W), widthFrac: (c.xEndMm - c.xStartMm) / W, cls: 'stop' });
  });
  const scrapStart = cuts.length ? cuts[cuts.length - 1].xEndMm : slit.usedWidth;
  const reuser = slit.scrapReusedByOpIndex ? sheets[slit.scrapReusedByOpIndex - 1]?.slits[0] : undefined;
  const scrapLabel = scrapText(slit, kind, reuser);
  if (slit.scrapWidth > 0 && scrapLabel) {
    // Texte long : dans la zone seulement si elle est assez large, sinon sur la 3e ligne au-dessus, calé à droite
    place(
      { text: scrapLabel, centerPct: pct(scrapStart + slit.scrapWidth / 2, W), widthFrac: slit.scrapWidth / W, cls: 'scrap' },
      SCRAP_TEXT_PAGE_FRACTION
    );
  }

  // Deux lignes en quinconce pour les textes qui ne tiennent pas côte à côte
  const LINE_MM = 3.2;
  const row = (labels: Label[], inBar: boolean) => {
    let narrowIdx = 0;
    return labels
      .map((l) => {
        const narrow = l.widthFrac * wPage < NARROW_PAGE_FRACTION;
        const line = l.cls === 'scrap' ? 2 : narrow ? narrowIdx++ % 2 : 0;
        const rightEdge = (l.cls === 'stop' || l.cls === 'scrap') && !inBar;
        const left = l.cls === 'scrap' && !inBar ? 100 : l.centerPct;
        const edge = rightEdge ? 'transform:translateX(-100%);padding-right:0.6mm;' : 'transform:translateX(-50%);';
        return `<span class="lb ${l.cls}" style="left:${left}%;top:${line * LINE_MM}mm;${edge}">${esc(l.text)}</span>`;
      })
      .join('');
  };
  const aboveLines = above.some((l) => l.cls === 'scrap') ? 3 : above.length ? 2 : 0;
  const belowLines = below.some((l) => l.widthFrac * wPage < NARROW_PAGE_FRACTION) ? 2 : 1;

  const id = `h${index}`;
  const strokes = cuts
    .map((c) => `<line x1="${c.xEndMm}" y1="0" x2="${c.xEndMm}" y2="10" class="cutline"/>`)
    .join('');
  const scrapRect =
    slit.scrapWidth > 0
      ? `<rect x="${scrapStart}" y="0" width="${slit.scrapWidth}" height="10" fill="${
          kind === 'PERTE' ? '#c8c8c8' : `url(#${id})`
        }"/>`
      : '';
  const rack =
    slit.scrapRackWidthsMm && slit.scrapRackWidthsMm.length > 1
      ? ` · rack ${slit.scrapRackWidthsMm.join(' + ')}${slit.scrapRackLossMm ? `, perte ${slit.scrapRackLossMm}` : ''}`
      : '';
  // Reprise raccourcie : chute d'origine, bout tronçonné en tête et longueur gardée, tels que rendus par le backend
  const shortened =
    slit.offcutCutLength && slit.originalOffcutLength
      ? ` : chute ${metres(slit.originalOffcutLength)} m → tronçonner ${metres(slit.offcutCutLength)} m en tête, reste ${metres(sheet.motherLength)} m`
      : '';
  // Jauge de longueur (reprise raccourcie) : partie gardée pleine, bout à tronçonner hachuré.
  // Seule mise à l'échelle d'affichage : longueur gardée / chute d'origine, nombres du backend.
  const gauge =
    reused && slit.offcutCutLength && slit.originalOffcutLength
      ? `<span class="gauge"><svg viewBox="0 0 100 10" preserveAspectRatio="none" aria-hidden="true">
            <defs><pattern id="g${index}" patternUnits="userSpaceOnUse" width="4" height="10">
              <line x1="0" y1="10" x2="4" y2="0" stroke="#000" stroke-width="1" vector-effect="non-scaling-stroke"/>
            </pattern></defs>
            <rect x="0" y="0" width="100" height="10" fill="url(#g${index})"/>
            <rect x="0" y="0" width="${pct(sheet.motherLength, slit.originalOffcutLength)}" height="10" fill="#000"/>
            <rect x="0" y="0" width="100" height="10" fill="none" stroke="#000" stroke-width="1.2" vector-effect="non-scaling-stroke"/>
          </svg><b>✂ ${esc(metres(slit.offcutCutLength))} m</b></span>`
      : '';
  const origin =
    reused && slit.sourceOpIndex
      ? ` · Reprise de #${slit.sourceOpIndex}${shortened}, cotes depuis le bord de la chute`
      : '';
  const hatchW = maxWidth / 40; // pas des hachures, identique sur toutes les tôles (affichage)

  return `<tr><td>
    <div class="sheet">
      <div class="info"><b class="n">#${index + 1}</b> ${slit.dedicatedSheet ? '<b>Feuille seule</b> ' : ''}<span>${esc(sheet.material || '')}</span>
        <b>${num(W)} mm × ${num(length)} m</b>${gauge}${esc(origin)}${esc(rack)}</div>
      <div class="plan" style="width:${svgWidthPct}%">
        <div class="lbrow" style="height:${aboveLines * LINE_MM}mm">${row(above, false)}</div>
        <div class="bar">
          <svg viewBox="0 0 ${W} 10" preserveAspectRatio="none" aria-hidden="true">
            <defs><pattern id="${id}" patternUnits="userSpaceOnUse" width="${hatchW}" height="10">
              <line x1="0" y1="10" x2="${hatchW}" y2="0" stroke="#000" stroke-width="1" vector-effect="non-scaling-stroke"/>
            </pattern></defs>
            ${scrapRect}${strokes}
            <rect x="0" y="0" width="${W}" height="10" fill="none" stroke="#000" stroke-width="1.2" vector-effect="non-scaling-stroke"/>
          </svg>
          <div class="lbrow lbin">${row(inside, true)}</div>
        </div>
        <div class="lbrow" style="height:${belowLines * LINE_MM}mm">${row(below, false)}</div>
      </div>
    </div>
  </td></tr>`;
}

export function buildCutPlanHtml(data: CutPlanData): string {
  const title = `Plan de découpe${data.orderNumber ? ` ${data.orderNumber}` : ''} ${new Date().toISOString().slice(0, 10)}`;
  const maxWidth = Math.max(1, ...data.sheets.map((s) => s.motherWidth));

  // Un titre par matière, tôles dans l'ordre de l'écran, numéros du plan conservés
  const materials: string[] = [];
  data.sheets.forEach((s) => {
    const m = s.material || '';
    if (!materials.includes(m)) materials.push(m);
  });
  const body = materials
    .map((m) => {
      const rows = data.sheets
        .map((s, i) => ((s.material || '') === m ? sheetHtml(s, i, maxWidth, data.sheets) : ''))
        .join('');
      return `<tr class="mat"><td>${esc(m)}</td></tr>${rows}`;
    })
    .join('');

  const chute = data.chutePieces.length
    ? `<section class="chute"><h2>Pièces sur chute</h2><ul>${data.chutePieces
        .map(
          (p) =>
            `<li><b>${p.quantity}</b> × DEV ${p.dev} × ${num(p.unit_length_m)} m — ${esc(p.material)}</li>`
        )
        .join('')}</ul></section>`
    : '';
  const manual = data.manualPieces.length
    ? `<section class="chute"><h2>Pièces hors découpe (bobine saisie)</h2><ul>${data.manualPieces
        .map((p) => `<li><b>${p.quantity}</b> × DEV ${p.dev} × ${num(p.length)} m — ${esc(p.material ?? '')}</li>`)
        .join('')}</ul></section>`
    : '';

  const head = `<div class="hd"><b class="t">Plan de découpe</b>${
    data.orderNumber ? ` <b class="order">${esc(data.orderNumber)}</b>` : ''
  }<span class="meta">Calcul du ${esc(data.timestamp)}</span></div>`;

  return `<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><title>${esc(title)}</title>
<style>
  @page { size: A4 portrait; margin: 10mm; @bottom-right { content: counter(page) " / " counter(pages); font: 9pt Arial, sans-serif; } }
  * { box-sizing: border-box; }
  html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  body { font-family: Arial, Helvetica, sans-serif; font-size: 9pt; color: #000; margin: 0; }
  table.main { width: 100%; border-collapse: collapse; }
  thead { display: table-header-group; }
  thead td { border-bottom: 2px solid #000; padding: 0 0 3px; }
  .hd { display: flex; align-items: baseline; gap: 10px; }
  .hd .t { font-size: 14pt; }
  .hd .order { font-size: 13pt; font-family: "Courier New", monospace; }
  .hd .meta { margin-left: auto; font-size: 9pt; }
  tbody tr { break-inside: avoid; }
  tr.mat { break-after: avoid; }
  tr.mat td { font-weight: bold; font-size: 10.5pt; padding: 6px 0 2px; }
  tbody td { padding: 0; }
  .sheet { padding: 3mm 0 2mm; border-bottom: 0.3mm solid #000; break-inside: avoid; }
  .info { margin-bottom: 1mm; font-size: 9.5pt; }
  .info .n { font-size: 10.5pt; margin-right: 2mm; }
  .info span { margin-right: 2mm; }
  .info .gauge { display: inline-flex; align-items: center; gap: 1mm; margin: 0 1mm 0 2mm; vertical-align: middle; }
  .info .gauge svg { width: 24mm; height: 3mm; display: block; }
  .plan { max-width: 100%; }
  .bar { position: relative; height: 12mm; }
  .bar svg { position: absolute; inset: 0; width: 100%; height: 100%; display: block; }
  .cutline { stroke: #000; stroke-width: 1; vector-effect: non-scaling-stroke; }
  .lbrow { position: relative; width: 100%; }
  .lbin { position: absolute; inset: 0; }
  .lb { position: absolute; white-space: nowrap; font-size: 8.5pt; line-height: 3.2mm; background: #fff; }
  .lbin .lb { top: 50% !important; margin-top: -1.6mm; }
  .lb.dev { font-weight: bold; }
  .lb.stop { font-size: 8pt; }
  section.chute { margin-top: 6mm; break-inside: avoid; }
  section.chute h2 { font-size: 10.5pt; margin: 0 0 2mm; }
  section.chute ul { margin: 0; padding-left: 5mm; }
</style></head>
<body>
  <table class="main">
    <thead><tr><td>${head}</td></tr></thead>
    <tbody>${body}</tbody>
  </table>
  ${chute}${manual}
</body></html>`;
}

// Imprime via un cadre caché (pas de fenêtre pop-up bloquée), comme l'impression de ①.
export function printCutPlan(data: CutPlanData): void {
  const frame = document.createElement('iframe');
  frame.setAttribute('aria-hidden', 'true');
  frame.style.cssText = 'position:fixed;right:0;bottom:0;width:0;height:0;border:0;visibility:hidden;';
  document.body.appendChild(frame);
  const doc = frame.contentDocument;
  const win = frame.contentWindow;
  if (!doc || !win) {
    frame.remove();
    throw new Error('Impression impossible dans ce navigateur.');
  }
  doc.open();
  doc.write(buildCutPlanHtml(data));
  doc.close();
  // Le titre du document parent sert de nom de fichier PDF dans Edge
  const previousTitle = document.title;
  document.title = doc.title;
  const cleanup = () => {
    document.title = previousTitle;
    window.setTimeout(() => frame.remove(), 1000);
  };
  win.addEventListener('afterprint', cleanup, { once: true });
  window.setTimeout(() => {
    win.focus();
    win.print();
  }, 150);
  window.setTimeout(() => {
    if (frame.isConnected) cleanup();
  }, 120000);
}
