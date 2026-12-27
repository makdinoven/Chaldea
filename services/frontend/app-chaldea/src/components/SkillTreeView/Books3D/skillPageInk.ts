import type { PaperStock } from './bookTextures';
import { BLOOD, box, link, picture, wrap } from './nodePageInk';
import { pathInkFor } from './spreadTextures';
import { skillActionKey, type SkillPageAction, type SkillPageModel, type SkillPagePerk, type SkillValue } from './skillPageModel';

/*
  A skill's spread, written in ink on transparent page-sized sheets: its card
  on the left-hand page, its perks on the right. Like a node's page, controls
  are drawn — ruled boxes, underlined words, wax seals — and come back as
  regions for the book to hit-test clicks against.
*/

export interface SkillRegion {
  action: SkillPageAction;
  x: number;
  y: number;
  w: number;
  h: number;
}

/** Lines of a glanced-at skill's description before it is cut short: it has the page to itself. */
const DESCRIPTION_LINES = 14;
/** A value a perk added to the skill: a green ink, apart from the class's ink for changed ones. */
const ADDED_INK = '#2f6a35';

/** Text columns: the left page's gutter is on its right, the right page's on its left. */
const CARD = { left: 100, right: 910 } as const;
const PERKS = { left: 130, right: 930 } as const;

const ink = (ctx: CanvasRenderingContext2D, font: string, colour: string) => {
  ctx.font = font;
  ctx.fillStyle = colour;
};

/** The loading and failure states, shared by both pages. */
const pending = (ctx: CanvasRenderingContext2D, width: number, height: number, model: SkillPageModel, stock: PaperStock) => {
  ctx.textAlign = 'center';
  ink(ctx, 'italic 38px serif', stock.faintInk);
  ctx.fillText(model.error ? 'Чернила расплылись…' : 'Чернила ещё сохнут…', width / 2, height / 2);
  ctx.textAlign = 'left';
};

/** Left-hand page: the skill's picture, name, level, numbers and what can be done with it. */
export const drawSkillCard = (
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  model: SkillPageModel,
  stock: PaperStock,
  classInk: string,
  hovered: string | null,
): SkillRegion[] => {
  const regions: SkillRegion[] = [];
  const isHovered = (a: SkillPageAction) => hovered === skillActionKey(a);
  const { left, right } = CARD;
  const column = right - left;
  ctx.textBaseline = 'alphabetic';
  ctx.textAlign = 'left';

  const back: SkillPageAction = { kind: 'back' };
  ctx.font = 'italic 34px serif';
  const bw = link(ctx, '← К древу', left, 100, stock.ink, isHovered(back));
  regions.push({ action: back, x: left - 10, y: 60, w: bw + 20, h: 60 });

  if (!model.title) {
    pending(ctx, width, height, model, stock);
    if (model.error) {
      const retry: SkillPageAction = { kind: 'retry' };
      ctx.font = 'italic 34px serif';
      const rw = link(ctx, 'Попробовать снова', width / 2 - 140, height / 2 + 70, classInk, isHovered(retry));
      regions.push({ action: retry, x: width / 2 - 150, y: height / 2 + 30, w: rw + 20, h: 60 });
    }
    return regions;
  }

  const inkOf = (change: SkillValue['change']) =>
    change === 'changed' ? classInk : change === 'added' ? ADDED_INK : stock.ink;
  let y: number;
  if (model.glance) {
    // A glance: the skill's picture and name head the page, its description below.
    picture(ctx, model.image, left + 86, 250, 86, stock.ink);
    const tx = left + 200;
    y = 225;
    ink(ctx, 'bold 56px serif', stock.ink);
    for (const line of wrap(ctx, model.title.toUpperCase(), right - tx)) {
      ctx.fillText(line, tx, y);
      y += 62;
    }
    y = Math.max(y + 36, 400);
  } else {
    // The card for upgrading: no picture or name (the node's page showed them),
    // the level beside the way back, then the costs and the hit in one row.
    ink(ctx, 'italic 28px serif', stock.faintInk);
    const r = 13;
    const circles = model.maxLevel * 38;
    ctx.textAlign = 'right';
    ctx.fillText('Уровень', right - circles - 12, 100);
    ctx.textAlign = 'left';
    for (let i = 0; i < model.maxLevel; i++) {
      // Each level reached is a circle filled with ink.
      ctx.beginPath();
      ctx.arc(right - circles + r + i * 38, 91, r, 0, Math.PI * 2);
      ctx.strokeStyle = stock.ink;
      ctx.lineWidth = 2.2;
      ctx.stroke();
      if (i < model.level) {
        ctx.fillStyle = classInk;
        ctx.fill();
      }
    }

    // The row: three short cells, and the hit taking the rest of the width.
    const top = 175;
    const SMALL = 150;
    let cx = left;
    model.header.forEach((cell, i) => {
      const last = i === model.header.length - 1 && cell.label === 'Урон';
      const w = last ? right - cx : SMALL;
      ink(ctx, 'italic 26px serif', stock.faintInk);
      ctx.fillText(cell.label, cx, top);
      // The value shrinks to its cell rather than run past it.
      let size = 34;
      ctx.font = `bold ${size}px serif`;
      while (size > 22 && ctx.measureText(cell.value).width > w - 16) {
        size -= 2;
        ctx.font = `bold ${size}px serif`;
      }
      ctx.fillStyle = inkOf(cell.change);
      ctx.fillText(cell.value, cx, top + 44);
      cx += w;
    });
    y = top + 70;
    // A thin rule under the row.
    ctx.strokeStyle = stock.faintInk;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(left, y);
    ctx.lineTo(right, y);
    ctx.stroke();
    y += 56;
    if (model.freePerkPoints > 0) {
      ink(ctx, 'italic bold 31px serif', classInk);
      ctx.fillText(`Свободных очков перка: ${model.freePerkPoints} — выберите перк справа`, left, y);
      y += 56;
    }
  }

  // The description belongs to a glance; the card for upgrading lists the numbers instead.
  if (model.glance && model.description) {
    ink(ctx, 'italic 37px serif', stock.ink);
    // A long description is cut short rather than run into the note below.
    const lines = wrap(ctx, model.description, column);
    const shown = lines.slice(0, DESCRIPTION_LINES);
    if (lines.length > shown.length) shown[shown.length - 1] = `${shown[shown.length - 1].replace(/[\s.,;:]+$/, '')}…`;
    for (const line of shown) {
      ctx.fillText(line, left, y);
      y += 48;
    }
    y += 18;
  }

  // The values, perks already counted in: written-on ones in plain ink, a perk's
  // change in the class's ink, a perk's addition in green. A short key below says so.
  const foot = height - 290;
  const marked = [...model.header, ...model.values].some((v) => v.change !== 'base');
  const keyHeight = marked ? 56 : 0;
  // The list never runs into the controls at the foot of the page.
  const room = foot - 40 - keyHeight - y;
  // One property a line: its name on the left, its value on the right, a dotted
  // leader between. The smaller pen is taken up only when the list wouldn't fit.
  let size = 34;
  const step = () => Math.round(size * 1.45);
  while (size > 24 && model.values.length * step() > room) size -= 2;
  const fits = Math.max(1, Math.floor(room / step()));
  const shown = model.values.length > fits ? model.values.slice(0, fits - 1) : model.values;
  for (const v of shown) {
    const colour = inkOf(v.change);
    ink(ctx, `bold ${size}px serif`, colour);
    const vw = ctx.measureText(v.value).width;
    ctx.textAlign = 'right';
    ctx.fillText(v.value, right, y);
    ctx.textAlign = 'left';
    ink(ctx, `${v.change === 'base' ? '' : 'bold '}italic ${size}px serif`, colour);
    // A name too long for its share of the line is cut short.
    let label = v.label;
    const maxLabel = column - vw - 40;
    while (label.length > 4 && ctx.measureText(label).width > maxLabel) label = `${label.slice(0, -2)}…`;
    ctx.fillText(label, left, y);
    const lw = ctx.measureText(label).width;
    // The dotted leader from the name to the value.
    ctx.fillStyle = stock.faintInk;
    for (let dx = left + lw + 14; dx < right - vw - 14; dx += 14) ctx.fillRect(dx, y - 4, 3, 3);
    y += step();
  }
  if (shown.length < model.values.length) {
    ink(ctx, `italic ${size}px serif`, stock.faintInk);
    ctx.fillText(`…и ещё ${model.values.length - shown.length}`, left, y);
  }
  if (marked) {
    // The key: what the coloured values mean.
    const ky = foot - 40;
    ctx.font = 'italic 28px serif';
    let kx = left;
    for (const [change, text] of [
      ['changed', 'изменено перком'],
      ['added', 'добавлено перком'],
    ] as const) {
      if (![...model.header, ...model.values].some((v) => v.change === change)) continue;
      ctx.fillStyle = inkOf(change);
      ctx.beginPath();
      ctx.arc(kx + 9, ky - 9, 9, 0, Math.PI * 2);
      ctx.fill();
      ink(ctx, 'italic 28px serif', stock.faintInk);
      ctx.fillText(text, kx + 28, ky);
      kx += 28 + ctx.measureText(text).width + 44;
    }
  }

  if (model.glance) {
    // Only reading: say why there is nothing to press, where the buttons would be.
    if (model.note) {
      ink(ctx, 'italic 33px serif', stock.faintInk);
      let py = foot + 30;
      for (const line of wrap(ctx, model.note, column)) {
        ctx.fillText(line, left, py);
        py += 46;
      }
    }
  } else if (model.confirmingReset) {
    ink(ctx, 'italic 31px serif', BLOOD);
    let qy = foot;
    for (const line of wrap(
      ctx,
      'Сбросить навык? Потраченный на улучшения опыт не вернётся, а следующий сброс откроется только через 24 часа.',
      column,
    )) {
      ctx.fillText(line, left, qy);
      qy += 42;
    }
    const yes: SkillPageAction = { kind: 'confirmReset' };
    const no: SkillPageAction = { kind: 'cancelReset' };
    const half = (column - 30) / 2;
    ctx.font = 'bold 34px serif';
    box(ctx, 'ДА, СБРОСИТЬ', left, qy + 10, half, 84, BLOOD, isHovered(yes), false);
    box(ctx, 'ОТМЕНА', left + half + 30, qy + 10, half, 84, stock.ink, isHovered(no), false);
    regions.push({ action: yes, x: left, y: qy + 10, w: half, h: 84 });
    regions.push({ action: no, x: left + half + 30, y: qy + 10, w: half, h: 84 });
  } else {
    const upgrade: SkillPageAction = { kind: 'upgrade' };
    ctx.font = 'bold 38px serif';
    box(
      ctx,
      model.upgrade.label.toUpperCase(),
      left,
      foot,
      column,
      96,
      model.upgrade.enabled ? classInk : stock.faintInk,
      model.upgrade.enabled && isHovered(upgrade),
      model.upgrade.busy,
    );
    if (model.upgrade.enabled) regions.push({ action: upgrade, x: left, y: foot, w: column, h: 96 });

    const reset: SkillPageAction = { kind: 'reset' };
    ctx.font = 'italic 32px serif';
    if (model.reset.enabled) {
      const rw = link(ctx, model.reset.label, left, foot + 170, BLOOD, isHovered(reset));
      regions.push({ action: reset, x: left - 10, y: foot + 130, w: rw + 20, h: 60 });
    } else {
      ink(ctx, 'italic 32px serif', stock.faintInk);
      ctx.fillText(model.reset.label, left, foot + 170);
    }
  }
  return regions;
};

/** A wax seal pressed onto the page beside a chosen perk. */
const waxSeal = (ctx: CanvasRenderingContext2D, x: number, y: number, r: number, wax: string) => {
  ctx.save();
  // An uneven blob of wax...
  ctx.beginPath();
  for (let i = 0; i <= 20; i++) {
    const a = (i / 20) * Math.PI * 2;
    const rr = r * (1 + 0.08 * Math.sin(a * 5 + x));
    if (i === 0) ctx.moveTo(x + Math.cos(a) * rr, y + Math.sin(a) * rr);
    else ctx.lineTo(x + Math.cos(a) * rr, y + Math.sin(a) * rr);
  }
  const g = ctx.createRadialGradient(x - r * 0.3, y - r * 0.3, 2, x, y, r * 1.1);
  g.addColorStop(0, '#ffffff');
  g.addColorStop(0.08, wax);
  g.addColorStop(1, 'rgba(0,0,0,0.85)');
  ctx.fillStyle = wax;
  ctx.fill();
  ctx.globalCompositeOperation = 'multiply';
  ctx.fillStyle = g;
  ctx.fill();
  ctx.globalCompositeOperation = 'source-over';
  // ...with a ring and a star pressed into it.
  ctx.strokeStyle = 'rgba(255,255,255,0.35)';
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.arc(x, y, r * 0.68, 0, Math.PI * 2);
  ctx.stroke();
  ctx.beginPath();
  for (let i = 0; i <= 10; i++) {
    const a = (i / 10) * Math.PI * 2 - Math.PI / 2;
    const rr = i % 2 === 0 ? r * 0.5 : r * 0.2;
    if (i === 0) ctx.moveTo(x + Math.cos(a) * rr, y + Math.sin(a) * rr);
    else ctx.lineTo(x + Math.cos(a) * rr, y + Math.sin(a) * rr);
  }
  ctx.fillStyle = 'rgba(255,255,255,0.3)';
  ctx.fill();
  ctx.restore();
};

const PERK_TOP = 280;
const PERK_FOOT_ROOM = 170;
const SEAL_R = 38;
/** A perk's description and its changes, and the height of each of their lines. */
const PERK_TEXT = { font: 'italic 34px serif', line: 44 } as const;

/** How tall a perk's entry is once written, in canvas pixels. */
const entryHeight = (ctx: CanvasRenderingContext2D, perk: SkillPagePerk, textWidth: number) => {
  ctx.font = PERK_TEXT.font;
  const desc = perk.description ? Math.min(2, wrap(ctx, perk.description, textWidth).length) : 0;
  const changes = perk.changes.length ? wrap(ctx, perk.changes.join(' · '), textWidth).length : 0;
  return 60 + (desc + changes) * PERK_TEXT.line + 30;
};

/** Splits the perks into pages that each fit the right-hand page. */
const paginate = (ctx: CanvasRenderingContext2D, perks: SkillPagePerk[], height: number, textWidth: number) => {
  const pages: SkillPagePerk[][] = [[]];
  let y = PERK_TOP;
  for (const perk of perks) {
    const h = entryHeight(ctx, perk, textWidth);
    if (y + h > height - PERK_FOOT_ROOM && pages[pages.length - 1].length > 0) {
      pages.push([]);
      y = PERK_TOP;
    }
    pages[pages.length - 1].push(perk);
    y += h;
  }
  return pages;
};

/** Right-hand page: the skill's perks, chosen ones sealed in wax, and paging if they run over. */
export const drawPerks = (
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  model: SkillPageModel,
  stock: PaperStock,
  classInk: string,
  hovered: string | null,
): SkillRegion[] => {
  const regions: SkillRegion[] = [];
  const isHovered = (a: SkillPageAction) => hovered === skillActionKey(a);
  const { left, right } = PERKS;
  const textX = left + SEAL_R * 2 + 30;
  const textWidth = right - textX;
  ctx.textBaseline = 'alphabetic';
  ctx.textAlign = 'left';

  if (!model.title) {
    pending(ctx, width, height, model, stock);
    return regions;
  }

  ink(ctx, 'bold 50px serif', stock.ink);
  if (model.glance) {
    // Only a glance at the skill: its perks stay closed until it is learned.
    ctx.fillText('ПЕРКИ', left, 150);
    ink(ctx, 'italic 34px serif', stock.faintInk);
    let py = 215;
    for (const line of wrap(ctx, model.perkNote ?? '', right - left)) {
      ctx.fillText(line, left, py);
      py += 46;
    }
    return regions;
  }
  ctx.fillText(`ПЕРКИ (${model.perks.length})`, left, 150);
  if (model.perkNote) {
    ink(ctx, 'italic bold 34px serif', model.freePerkPoints > 0 ? classInk : stock.faintInk);
    ctx.fillText(model.perkNote, left, 205);
  }

  if (model.perks.length === 0) {
    ink(ctx, 'italic 32px serif', stock.faintInk);
    ctx.fillText('Перки этого навыка ещё не записаны.', left, PERK_TOP + 40);
    return regions;
  }

  const pages = paginate(ctx, model.perks, height, textWidth);
  const page = Math.min(model.perkPage, pages.length - 1);
  let y = PERK_TOP;
  for (const perk of pages[page]) {
    const top = y;
    const h = entryHeight(ctx, perk, textWidth);
    const pick: SkillPageAction = { kind: 'pick', perkId: perk.id };
    const hot = perk.state === 'available' && isHovered(pick);
    const sx = left + SEAL_R;
    const sy = top + 34;

    if (perk.state === 'selected') waxSeal(ctx, sx, sy, SEAL_R, classInk);
    else {
      ctx.beginPath();
      ctx.arc(sx, sy, SEAL_R, 0, Math.PI * 2);
      ctx.strokeStyle = perk.state === 'available' ? classInk : 'rgba(70,70,70,0.45)';
      ctx.lineWidth = perk.state === 'available' ? (hot ? 4.5 : 3) : 1.5;
      ctx.stroke();
      if (perk.state === 'available') {
        ctx.beginPath();
        ctx.arc(sx, sy, SEAL_R - 8, 0, Math.PI * 2);
        ctx.lineWidth = 1;
        ctx.stroke();
      }
    }

    // A chosen perk is named in the colour its class lays its path in, as its seal is.
    const nameColour =
      perk.state === 'selected' ? pathInkFor(classInk).dark : perk.state === 'available' ? stock.ink : stock.faintInk;
    ink(ctx, `bold ${hot ? 44 : 42}px serif`, nameColour);
    ctx.fillText(perk.name, textX, top + 46);
    let ly = top + 46;
    if (perk.description) {
      ink(ctx, PERK_TEXT.font, stock.faintInk);
      for (const line of wrap(ctx, perk.description, textWidth).slice(0, 2)) {
        ly += PERK_TEXT.line;
        ctx.fillText(line, textX, ly);
      }
    }
    if (perk.changes.length) {
      ink(ctx, PERK_TEXT.font, perk.state === 'locked' ? stock.faintInk : classInk);
      for (const line of wrap(ctx, perk.changes.join(' · '), textWidth)) {
        ly += PERK_TEXT.line;
        ctx.fillText(line, textX, ly);
      }
    }
    if (perk.state === 'available') regions.push({ action: pick, x: left - 10, y: top - 6, w: right - left + 20, h: h - 14 });
    y += h;
  }

  if (pages.length > 1) {
    const ny = height - 100;
    ctx.font = 'italic 32px serif';
    if (page > 0) {
      const prev: SkillPageAction = { kind: 'perkPage', page: page - 1 };
      const pw = link(ctx, '← назад', left, ny, stock.ink, isHovered(prev));
      regions.push({ action: prev, x: left - 10, y: ny - 40, w: pw + 20, h: 60 });
    }
    ink(ctx, 'italic 28px serif', stock.faintInk);
    ctx.textAlign = 'center';
    ctx.fillText(`${page + 1} / ${pages.length}`, (left + right) / 2, ny);
    ctx.textAlign = 'left';
    if (page < pages.length - 1) {
      const next: SkillPageAction = { kind: 'perkPage', page: page + 1 };
      ctx.font = 'italic 32px serif';
      const label = 'далее →';
      const nw = ctx.measureText(label).width;
      link(ctx, label, right - nw, ny, stock.ink, isHovered(next));
      regions.push({ action: next, x: right - nw - 10, y: ny - 40, w: nw + 20, h: 60 });
    }
  }
  return regions;
};

/** The control at a point on a page, if any. */
export const skillRegionAt = (regions: SkillRegion[], x: number, y: number) =>
  regions.find((r) => x >= r.x && x <= r.x + r.w && y >= r.y && y <= r.y + r.h) ?? null;
