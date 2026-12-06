/*
 * Schedule editor model: presets for the common cron shapes, anything else is a custom expression. The cron
 * syntax is the contract's ("Jobs and events"): five fields or a macro; the server validates and previews it
 * (`GET /meta/cron`).
 */

export type SchedulePreset = 'manual' | 'hours' | 'daily' | 'weekly' | 'custom';

export interface ScheduleParts {
  preset: SchedulePreset;
  /** `hours`: every n hours (1..23). */
  everyHours: number;
  /** `hours`: minute of the hour (0..59). */
  minute: number;
  /** `daily` / `weekly`: `HH:MM`. */
  time: string;
  /** `weekly`: 0 = Sunday ... 6 = Saturday. */
  weekday: number;
  /** `custom`: the expression as typed. */
  custom: string;
}

const NUM = /^\d{1,2}$/;

function pad(n: number): string {
  return String(n).padStart(2, '0');
}

export function defaultParts(preset: SchedulePreset = 'manual'): ScheduleParts {
  return { preset, everyHours: 6, minute: 0, time: '02:00', weekday: 1, custom: '' };
}

function inRange(v: string, max: number): boolean {
  return NUM.test(v) && Number(v) <= max;
}

/** Recognises preset shapes; everything else is `custom`. `null` / empty = manual runs only. */
export function parseCron(expr: string | null | undefined): ScheduleParts {
  const parts = defaultParts();
  const e = (expr ?? '').trim();
  if (!e) return parts;
  parts.custom = e;
  const macro: Record<string, Partial<ScheduleParts>> = {
    '@hourly': { preset: 'hours', everyHours: 1, minute: 0 },
    '@daily': { preset: 'daily', time: '00:00' },
    '@midnight': { preset: 'daily', time: '00:00' },
    '@weekly': { preset: 'weekly', weekday: 0, time: '00:00' },
  };
  if (macro[e.toLowerCase()]) return { ...parts, ...macro[e.toLowerCase()] };
  const f = e.split(/\s+/);
  if (f.length !== 5) return { ...parts, preset: 'custom' };
  const [m, h, dom, mon, dow] = f;
  if (!inRange(m, 59) || dom !== '*' || mon !== '*') return { ...parts, preset: 'custom' };
  const minute = Number(m);
  if (dow === '*' && h === '*') return { ...parts, preset: 'hours', everyHours: 1, minute };
  const step = /^\*\/(\d{1,2})$/.exec(h);
  if (dow === '*' && step && Number(step[1]) >= 1 && Number(step[1]) <= 23) {
    return { ...parts, preset: 'hours', everyHours: Number(step[1]), minute };
  }
  if (!inRange(h, 23)) return { ...parts, preset: 'custom' };
  const time = `${pad(Number(h))}:${pad(minute)}`;
  if (dow === '*') return { ...parts, preset: 'daily', time };
  if (/^[0-7]$/.test(dow)) return { ...parts, preset: 'weekly', weekday: Number(dow) % 7, time };
  return { ...parts, preset: 'custom' };
}

function splitTime(time: string): [number, number] {
  const m = /^(\d{1,2}):(\d{2})$/.exec(time.trim());
  if (!m) return [0, 0];
  return [Math.min(23, Number(m[1])), Math.min(59, Number(m[2]))];
}

/** Cron expression of the parts; `null` = manual runs only. */
export function composeCron(p: ScheduleParts): string | null {
  switch (p.preset) {
    case 'manual':
      return null;
    case 'hours': {
      const n = Math.max(1, Math.min(23, Math.trunc(p.everyHours) || 1));
      const minute = Math.max(0, Math.min(59, Math.trunc(p.minute) || 0));
      return n === 1 ? `${minute} * * * *` : `${minute} */${n} * * *`;
    }
    case 'daily': {
      const [h, m] = splitTime(p.time);
      return `${m} ${h} * * *`;
    }
    case 'weekly': {
      const [h, m] = splitTime(p.time);
      return `${m} ${h} * * ${p.weekday}`;
    }
    default:
      return p.custom.trim();
  }
}

/** Parts after switching the preset, keeping what can be kept. */
export function switchPreset(current: ScheduleParts, preset: SchedulePreset): ScheduleParts {
  const next = { ...current, preset };
  if (preset === 'custom' && current.preset !== 'custom') next.custom = composeCron(current) ?? current.custom;
  return next;
}
