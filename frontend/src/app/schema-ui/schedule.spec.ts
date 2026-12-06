import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { providePrimeNG } from 'primeng/config';
import { MetaApi } from '../api/auth.api';
import { CronPreview } from '../api/models';
import { I18n } from '../core/i18n/i18n.service';
import { composeCron, defaultParts, parseCron, switchPreset } from './schedule';
import { ScheduleEditorComponent } from './schedule-editor.component';

describe('schedule presets <-> cron', () => {
  it('parses the preset shapes', () => {
    expect(parseCron(null).preset).toBe('manual');
    expect(parseCron('  ').preset).toBe('manual');
    expect(parseCron('15 * * * *')).toMatchObject({ preset: 'hours', everyHours: 1, minute: 15 });
    expect(parseCron('0 */6 * * *')).toMatchObject({ preset: 'hours', everyHours: 6, minute: 0 });
    expect(parseCron('30 2 * * *')).toMatchObject({ preset: 'daily', time: '02:30' });
    expect(parseCron('0 7 * * 1')).toMatchObject({ preset: 'weekly', weekday: 1, time: '07:00' });
    expect(parseCron('0 7 * * 7')).toMatchObject({ preset: 'weekly', weekday: 0 });
    expect(parseCron('@daily')).toMatchObject({ preset: 'daily', time: '00:00' });
    expect(parseCron('@hourly')).toMatchObject({ preset: 'hours', everyHours: 1 });
    expect(parseCron('@weekly')).toMatchObject({ preset: 'weekly', weekday: 0 });
  });

  it('treats everything else as custom and keeps the expression', () => {
    for (const expr of ['0 2 1 * *', '0 2 * * 1-5', '*/5 * * * *', '0 */30 * * *', '0 25 * * *', '@yearly', '0 2 * *']) {
      expect(parseCron(expr)).toMatchObject({ preset: 'custom', custom: expr });
    }
  });

  it('composes expressions from the parts', () => {
    expect(composeCron(defaultParts('manual'))).toBeNull();
    expect(composeCron({ ...defaultParts('hours'), everyHours: 1, minute: 5 })).toBe('5 * * * *');
    expect(composeCron({ ...defaultParts('hours'), everyHours: 4, minute: 0 })).toBe('0 */4 * * *');
    expect(composeCron({ ...defaultParts('hours'), everyHours: 99, minute: -3 })).toBe('0 */23 * * *');
    expect(composeCron({ ...defaultParts('daily'), time: '03:45' })).toBe('45 3 * * *');
    expect(composeCron({ ...defaultParts('weekly'), time: '06:00', weekday: 5 })).toBe('0 6 * * 5');
    expect(composeCron({ ...defaultParts('custom'), custom: ' 0 2 1 * * ' })).toBe('0 2 1 * *');
  });

  it('round-trips preset shapes', () => {
    for (const expr of ['15 * * * *', '0 */6 * * *', '30 2 * * *', '0 7 * * 1']) expect(composeCron(parseCron(expr))).toBe(expr);
  });

  it('switching to custom starts from the current expression', () => {
    const daily = parseCron('30 2 * * *');
    expect(switchPreset(daily, 'custom')).toMatchObject({ preset: 'custom', custom: '30 2 * * *' });
    expect(switchPreset(daily, 'weekly')).toMatchObject({ preset: 'weekly', time: '02:30' });
  });
});

describe('ScheduleEditorComponent', () => {
  let fixture: ComponentFixture<ScheduleEditorComponent>;
  let cron: ReturnType<typeof vi.fn<(expr: string, tz: string) => Promise<CronPreview>>>;
  const el = () => fixture.nativeElement as HTMLElement;
  const preview = () => el().querySelector('[data-testid="schedule-preview"]')!;
  const debounce = async () => {
    await new Promise((r) => setTimeout(r, 350));
    await fixture.whenStable();
  };

  async function render(inputs: Record<string, unknown>): Promise<void> {
    TestBed.configureTestingModule({
      providers: [provideZonelessChangeDetection(), providePrimeNG({ theme: 'none' }), { provide: MetaApi, useValue: { cron } }],
    });
    TestBed.inject(I18n).setLang('en');
    fixture = TestBed.createComponent(ScheduleEditorComponent);
    for (const [k, v] of Object.entries(inputs)) fixture.componentRef.setInput(k, v);
    await fixture.whenStable();
  }

  beforeEach(() => {
    cron = vi.fn<(expr: string, tz: string) => Promise<CronPreview>>().mockResolvedValue({
      valid: true,
      error: null,
      next: ['2026-12-07T01:30:00Z', '2026-12-08T01:30:00Z'],
    });
  });

  it('summarises the schedule and previews the next runs in its time zone', async () => {
    await render({ cron: '30 2 * * *', timezone: 'Europe/Zurich' });
    expect(preview().textContent).toContain('Daily at 02:30');
    expect(preview().textContent).toContain('30 2 * * *');
    await debounce();
    expect(cron).toHaveBeenCalledWith('30 2 * * *', 'Europe/Zurich', 5, { silent: true });
    expect(preview().textContent).toContain('Next runs (Europe/Zurich)');
    expect(preview().querySelectorAll('li').length).toBe(2);
    // 01:30 UTC is 02:30 in Zurich (winter time).
    expect(preview().querySelector('li')!.textContent).toContain('02:30');
  });

  it('shows the parser error of the server', async () => {
    cron.mockResolvedValue({ valid: false, error: 'bad minute field', next: [] });
    await render({ cron: '61 * * * 1-5' });
    expect(preview().textContent).toContain('Custom schedule');
    await debounce();
    expect(el().querySelector('[data-testid="schedule-error"]')!.textContent).toContain('bad minute field');
  });

  it('asks for nothing when runs are manual only, and edits a custom expression', async () => {
    await render({ cron: null });
    expect(preview().textContent).toContain('Manual only');
    await debounce();
    expect(cron).not.toHaveBeenCalled();
  });

  it('writes typed custom expressions back to the model', async () => {
    await render({ cron: '0 2 1 * *' });
    const input = el().querySelector<HTMLInputElement>('[data-testid="schedule-cron"]')!;
    expect(input.value).toBe('0 2 1 * *');
    input.value = '0 3 1 * *';
    input.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    expect(fixture.componentInstance.cron()).toBe('0 3 1 * *');
    input.value = '';
    input.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    expect(el().querySelector('[data-testid="schedule-error"]')!.textContent).toContain('Enter a cron expression.');
  });

  it('never offers manual-only where a schedule is required', async () => {
    await render({ allowManual: false, cron: null });
    expect(fixture.componentInstance.cron()).toBe('0 2 * * *');
    expect(preview().textContent).toContain('Daily at 02:00');
  });

  it('survives a missing preview endpoint (older backend)', async () => {
    cron.mockRejectedValue(new Error('404'));
    await render({ cron: '0 */6 * * *' });
    await debounce();
    expect(preview().textContent).toContain('Every 6 hours at minute 0');
    expect(el().querySelector('[data-testid="schedule-error"]')).toBeNull();
  });
});
