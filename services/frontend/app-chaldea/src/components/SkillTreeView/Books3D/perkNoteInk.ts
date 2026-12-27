import * as THREE from 'three';
import type { CharacterPerk } from '../../../types/perks';
import { describePerk } from '../../ProfilePage/SkillsTab/perks/perkText';
import { mulberry32 } from './bookTextures';
import { wrap } from './nodePageInk';
import { SKY_CATEGORIES, categoryOf } from './perkSky';

/*
  The slip of parchment beside the celestial sphere (FEAT-269), written in
  ink like the pages of the books: with no star chosen, a tally of the sky;
  with one chosen, that perk — told only as much as its rarity allows (the
  same rules as the profile's perk window, see describePerk).
*/

export const NOTE_PX = { w: 640, h: 860 } as const;
const MARGIN = 62;
const INK = '#2b1a0c';
const FAINT = 'rgba(43,26,12,0.55)';
/** Opened: a darker, warmer ink, like the gold the books use for a chosen path. */
const GILT = '#7a4a0c';

const ink = (ctx: CanvasRenderingContext2D, font: string, colour: string) => {
  ctx.font = font;
  ctx.fillStyle = colour;
};

/** Parchment: warm and uneven, browner at the edges, the edge itself ragged. */
const paper = (ctx: CanvasRenderingContext2D) => {
  const { w, h } = NOTE_PX;
  const rand = mulberry32(269);
  ctx.clearRect(0, 0, w, h);
  ctx.save();
  // Ragged outline.
  ctx.beginPath();
  const steps = 60;
  const edge = (i: number) => 6 + rand() * 9;
  for (let i = 0; i <= steps; i++) ctx.lineTo((i / steps) * w, edge(i));
  for (let i = 0; i <= steps; i++) ctx.lineTo(w - edge(i), (i / steps) * h);
  for (let i = steps; i >= 0; i--) ctx.lineTo((i / steps) * w, h - edge(i));
  for (let i = steps; i >= 0; i--) ctx.lineTo(edge(i), (i / steps) * h);
  ctx.closePath();
  ctx.clip();
  ctx.fillStyle = '#e2cfa4';
  ctx.fillRect(0, 0, w, h);
  for (let i = 0; i < 30; i++) {
    const cx = rand() * w;
    const cy = rand() * h;
    const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, 60 + rand() * 160);
    g.addColorStop(0, `rgba(${rand() < 0.5 ? '170,130,70' : '240,225,190'},${0.08 + rand() * 0.1})`);
    g.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
  }
  for (let i = 0; i < 260; i++) {
    ctx.strokeStyle = `rgba(110,80,40,${0.05 + rand() * 0.08})`;
    ctx.lineWidth = 1;
    const x = rand() * w;
    const y = rand() * h;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + (rand() - 0.5) * 30, y + (rand() - 0.5) * 8);
    ctx.stroke();
  }
  const rim = ctx.createRadialGradient(w / 2, h / 2, Math.min(w, h) * 0.3, w / 2, h / 2, Math.max(w, h) * 0.72);
  rim.addColorStop(0, 'rgba(90,55,20,0)');
  rim.addColorStop(1, 'rgba(90,55,20,0.5)');
  ctx.fillStyle = rim;
  ctx.fillRect(0, 0, w, h);
  ctx.restore();
};

/** A ruled line, a little unsteady, as a pen draws it. */
const rule = (ctx: CanvasRenderingContext2D, y: number, colour = FAINT) => {
  ctx.strokeStyle = colour;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(MARGIN, y);
  ctx.quadraticCurveTo(NOTE_PX.w / 2, y + 2, NOTE_PX.w - MARGIN, y - 1);
  ctx.stroke();
};

/** A small five-pointed star, inked or only outlined. */
const star = (ctx: CanvasRenderingContext2D, x: number, y: number, r: number, colour: string, filled: boolean) => {
  ctx.beginPath();
  for (let i = 0; i < 10; i++) {
    const a = -Math.PI / 2 + (i * Math.PI) / 5;
    const rr = i % 2 ? r * 0.45 : r;
    ctx.lineTo(x + Math.cos(a) * rr, y + Math.sin(a) * rr);
  }
  ctx.closePath();
  if (filled) {
    ctx.fillStyle = colour;
    ctx.fill();
  } else {
    ctx.strokeStyle = colour;
    ctx.lineWidth = 2;
    ctx.stroke();
  }
};

/** How far along a condition is: an inked frame, hatched as far as it has come. */
const bar = (ctx: CanvasRenderingContext2D, y: number, share: number, colour: string) => {
  const x0 = MARGIN;
  const x1 = NOTE_PX.w - MARGIN;
  const h = 14;
  ctx.strokeStyle = FAINT;
  ctx.lineWidth = 2;
  ctx.strokeRect(x0, y, x1 - x0, h);
  const end = x0 + (x1 - x0) * Math.max(0, Math.min(1, share));
  ctx.strokeStyle = colour;
  ctx.lineWidth = 2;
  ctx.save();
  ctx.beginPath();
  ctx.rect(x0, y, end - x0, h);
  ctx.clip();
  for (let x = x0 - h; x < end; x += 6) {
    ctx.beginPath();
    ctx.moveTo(x, y + h);
    ctx.lineTo(x + h, y);
    ctx.stroke();
  }
  ctx.restore();
};

const formatDate = (iso: string | null) => {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d.toLocaleDateString('ru-RU');
};

/** With no star chosen: the sky's tally, constellation by constellation. */
const overview = (ctx: CanvasRenderingContext2D, perks: CharacterPerk[], turn: string) => {
  const { w } = NOTE_PX;
  ctx.textAlign = 'center';
  ink(ctx, 'bold 46px serif', INK);
  ctx.fillText('Небесная сфера', w / 2, 120);
  const open = perks.filter((p) => p.is_unlocked).length;
  ink(ctx, 'italic 32px serif', FAINT);
  ctx.fillText(`Зажжено звёзд: ${open} из ${perks.length}`, w / 2, 172);
  rule(ctx, 205);
  ctx.textAlign = 'left';
  let y = 268;
  for (const category of SKY_CATEGORIES) {
    const list = perks.filter((p) => p.category === category);
    if (!list.length) continue;
    const { name, colour } = categoryOf(category);
    const lit = list.filter((p) => p.is_unlocked).length;
    star(ctx, MARGIN + 14, y - 11, 13, colour, lit > 0);
    ink(ctx, '34px serif', INK);
    ctx.fillText(name, MARGIN + 42, y);
    ctx.textAlign = 'right';
    ink(ctx, 'italic 32px serif', lit ? GILT : FAINT);
    ctx.fillText(`${lit} / ${list.length}`, w - MARGIN, y);
    ctx.textAlign = 'left';
    bar(ctx, y + 16, list.length ? lit / list.length : 0, colour);
    y += 96;
  }
  ctx.textAlign = 'center';
  ink(ctx, 'italic 30px serif', FAINT);
  ctx.fillText(`Поверните ${turn} и коснитесь звезды,`, w / 2, NOTE_PX.h - 110);
  ctx.fillText('чтобы прочесть её', w / 2, NOTE_PX.h - 72);
  ctx.textAlign = 'left';
};

/** One perk, as much of it as may be told. */
const perkPage = (ctx: CanvasRenderingContext2D, perk: CharacterPerk) => {
  const d = describePerk(perk);
  const { w, h } = NOTE_PX;
  const column = w - MARGIN * 2;
  const colour = categoryOf(perk.category).colour;
  let y = 108;
  star(ctx, MARGIN + 18, y - 14, 18, d.unlocked ? GILT : FAINT, d.unlocked);
  ink(ctx, 'bold 44px serif', d.unlocked ? GILT : INK);
  for (const line of wrap(ctx, d.title, column - 50).slice(0, 2)) {
    ctx.fillText(line, MARGIN + 50, y);
    y += 50;
  }
  ink(ctx, 'italic 28px serif', FAINT);
  ctx.fillText(`${d.rarity} · ${d.category}`, MARGIN + 50, y - 6);
  y += 22;
  rule(ctx, y);
  y += 52;

  if (d.description) {
    ink(ctx, 'italic 31px serif', INK);
    for (const line of wrap(ctx, d.description, column).slice(0, 5)) {
      ctx.fillText(line, MARGIN, y);
      y += 40;
    }
    y += 14;
  }
  if (d.veil) {
    ink(ctx, 'italic 31px serif', FAINT);
    for (const line of wrap(ctx, d.veil, column)) {
      ctx.fillText(line, MARGIN, y);
      y += 40;
    }
    y += 14;
  }

  if (d.conditions.length) {
    ink(ctx, 'bold 30px serif', INK);
    ctx.fillText('Условия', MARGIN, y);
    y += 44;
    for (const c of d.conditions.slice(0, 4)) {
      ink(ctx, '29px serif', c.met ? GILT : INK);
      const text = c.text ?? 'Скрытое условие';
      const lines = wrap(ctx, text, column - 120).slice(0, 2);
      lines.forEach((line, i) => ctx.fillText(line, MARGIN, y + i * 36));
      ctx.textAlign = 'right';
      ink(ctx, 'italic 28px serif', c.met ? GILT : FAINT);
      const required = Math.max(1, c.required);
      ctx.fillText(
        c.text ? `${c.current} / ${c.required}` : `${Math.min(100, Math.round((c.current / required) * 100))}%`,
        w - MARGIN,
        y,
      );
      ctx.textAlign = 'left';
      y += (lines.length - 1) * 36 + 14;
      bar(ctx, y, c.current / required, c.met ? GILT : colour);
      y += 50;
    }
    y += 4;
  }

  if (d.bonuses.length) {
    ink(ctx, 'bold 30px serif', INK);
    ctx.fillText('Награда', MARGIN, y);
    y += 42;
    ink(ctx, '30px serif', GILT);
    for (const b of d.bonuses.slice(0, 5)) {
      if (y > h - 130) break;
      ctx.fillText(`— ${b}`, MARGIN, y);
      y += 38;
    }
  }

  rule(ctx, h - 108);
  ink(ctx, 'italic 29px serif', d.unlocked ? GILT : FAINT);
  const date = formatDate(d.unlockedAt);
  ctx.fillText(d.unlocked ? `Звезда зажжена${date ? ` ${date}` : ''}` : 'Звезда ещё не зажжена', MARGIN, h - 64);
  if (d.custom) {
    ctx.textAlign = 'right';
    ink(ctx, 'italic 24px serif', FAINT);
    ctx.fillText('дар администрации', w - MARGIN, h - 64);
    ctx.textAlign = 'left';
  }
};

/** Draws the note for the chosen perk, or the tally when none is chosen. */
export const drawPerkNote = (
  canvas: HTMLCanvasElement,
  perks: CharacterPerk[],
  selected: CharacterPerk | null,
  /** What the hint asks to turn: the sphere on the table, or the flat chart (FEAT-270). */
  turn = 'сферу',
) => {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  paper(ctx);
  if (selected) perkPage(ctx, selected);
  else overview(ctx, perks, turn);
};

export const createPerkNoteCanvas = () => {
  const canvas = document.createElement('canvas');
  canvas.width = NOTE_PX.w;
  canvas.height = NOTE_PX.h;
  return canvas;
};

export const noteTexture = (canvas: HTMLCanvasElement) => {
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = 8;
  return texture;
};
