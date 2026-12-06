import { Component, computed, effect, inject, input, model, OnDestroy, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { InputTextModule } from 'primeng/inputtext';
import { SelectModule } from 'primeng/select';
import { MetaApi } from '../api/auth.api';
import { CronPreview } from '../api/models';
import { I18n, TranslatePipe } from '../core/i18n/i18n.service';
import { timeZones } from './json-schema';
import { composeCron, parseCron, ScheduleParts, SchedulePreset, switchPreset } from './schedule';

/**
 * Cron schedule editor: presets (manual only, every n hours, daily, weekly, custom), time zone picker and a
 * live preview of the next runs from `GET /meta/cron` (validation message from the server's parser).
 */
@Component({
  selector: 'app-schedule-editor',
  imports: [FormsModule, InputTextModule, SelectModule, TranslatePipe],
  template: `
    @let p = parts();
    <div class="schedule" [attr.data-preset]="p.preset">
      <div class="form-grid">
        <div class="field">
          <label [for]="idPrefix() + 'preset'">{{ 'schedule.preset' | t }}</label>
          <p-select
            [inputId]="idPrefix() + 'preset'"
            [options]="presetOptions()"
            optionLabel="label"
            optionValue="value"
            [ngModel]="p.preset"
            (ngModelChange)="setPreset($event)"
            [disabled]="disabled()"
            data-testid="schedule-preset"
          />
        </div>
        @switch (p.preset) {
          @case ('hours') {
            <div class="field">
              <label [for]="idPrefix() + 'hours'">{{ 'schedule.everyHours' | t }}</label>
              <input
                pInputText
                type="number"
                min="1"
                max="23"
                [id]="idPrefix() + 'hours'"
                [ngModel]="p.everyHours"
                (ngModelChange)="patch({ everyHours: $event })"
                [disabled]="disabled()"
              />
            </div>
            <div class="field">
              <label [for]="idPrefix() + 'minute'">{{ 'schedule.minute' | t }}</label>
              <input
                pInputText
                type="number"
                min="0"
                max="59"
                [id]="idPrefix() + 'minute'"
                [ngModel]="p.minute"
                (ngModelChange)="patch({ minute: $event })"
                [disabled]="disabled()"
              />
            </div>
          }
          @case ('weekly') {
            <div class="field">
              <label [for]="idPrefix() + 'weekday'">{{ 'schedule.weekday' | t }}</label>
              <p-select
                [inputId]="idPrefix() + 'weekday'"
                [options]="weekdayOptions()"
                optionLabel="label"
                optionValue="value"
                [ngModel]="p.weekday"
                (ngModelChange)="patch({ weekday: $event })"
                [disabled]="disabled()"
              />
            </div>
            <div class="field">
              <label [for]="idPrefix() + 'time'">{{ 'schedule.time' | t }}</label>
              <input pInputText type="time" [id]="idPrefix() + 'time'" [ngModel]="p.time" (ngModelChange)="patch({ time: $event })" [disabled]="disabled()" />
            </div>
          }
          @case ('daily') {
            <div class="field">
              <label [for]="idPrefix() + 'time'">{{ 'schedule.time' | t }}</label>
              <input pInputText type="time" [id]="idPrefix() + 'time'" [ngModel]="p.time" (ngModelChange)="patch({ time: $event })" [disabled]="disabled()" />
            </div>
          }
          @case ('custom') {
            <div class="field">
              <label [for]="idPrefix() + 'cron'">{{ 'schedule.cron' | t }}</label>
              <input
                pInputText
                class="mono"
                [id]="idPrefix() + 'cron'"
                [ngModel]="p.custom"
                (ngModelChange)="patch({ custom: $event })"
                placeholder="0 */6 * * *"
                [attr.aria-describedby]="idPrefix() + 'cron-help'"
                [invalid]="!!errorText()"
                [disabled]="disabled()"
                data-testid="schedule-cron"
              />
              <span class="help" [id]="idPrefix() + 'cron-help'">{{ 'schedule.cronHelp' | t }}</span>
            </div>
          }
        }
        @if (showTimezone()) {
          <div class="field">
            <label [for]="idPrefix() + 'tz'">{{ 'schedule.timezone' | t }}</label>
            <p-select
              [inputId]="idPrefix() + 'tz'"
              [options]="zones"
              [ngModel]="timezone()"
              (ngModelChange)="timezone.set($event ?? 'UTC')"
              [filter]="true"
              [disabled]="disabled()"
              appendTo="body"
              data-testid="schedule-timezone"
            />
          </div>
        }
      </div>
      <div class="preview small" aria-live="polite" data-testid="schedule-preview">
        <span class="summary">{{ summary() }}</span>
        @if (cron()) {
          <code class="mono muted">{{ cron() }}</code>
        }
        @if (errorText(); as err) {
          <span class="error-text" role="alert" data-testid="schedule-error">{{ err }}</span>
        } @else if (preview()?.next?.length) {
          <span class="muted">{{ 'schedule.nextRuns' | t: { zone: timezone() } }}</span>
          <ul class="next">
            @for (at of preview()!.next; track at) {
              <li>{{ formatRun(at) }}</li>
            }
          </ul>
        }
      </div>
    </div>
  `,
  styles: `
    .preview {
      display: flex;
      flex-direction: column;
      gap: 0.2rem;
      margin-top: 0.5rem;
    }
    .summary {
      font-weight: 500;
    }
    .next {
      margin: 0;
      padding-left: 1.2rem;
    }
  `,
})
export class ScheduleEditorComponent implements OnDestroy {
  private readonly meta = inject(MetaApi);
  private readonly i18n = inject(I18n);

  /** Cron expression; null = manual runs only. */
  readonly cron = model<string | null>(null);
  readonly timezone = model<string>('UTC');
  readonly allowManual = input(true);
  readonly showTimezone = input(true);
  readonly disabled = input(false);
  readonly idPrefix = input('schedule-');
  /** Server validation message for the schedule (422 `schedule`). */
  readonly serverError = input<string | null>(null);

  protected readonly zones = timeZones();
  protected readonly parts = signal<ScheduleParts>(parseCron(null));
  protected readonly preview = signal<CronPreview | null>(null);
  private timer: ReturnType<typeof setTimeout> | undefined;
  private seq = 0;

  protected readonly presetOptions = computed(() => {
    this.i18n.lang();
    const presets: SchedulePreset[] = ['manual', 'hours', 'daily', 'weekly', 'custom'];
    return presets
      .filter((p) => p !== 'manual' || this.allowManual())
      .map((value) => ({ value, label: this.i18n.t(`schedule.presets.${value}`) }));
  });

  protected readonly weekdayOptions = computed(() => {
    const locale = this.i18n.lang() === 'de' ? 'de-CH' : 'en-GB';
    const fmt = new Intl.DateTimeFormat(locale, { weekday: 'long', timeZone: 'UTC' });
    // 2023-01-01 was a Sunday (cron day 0).
    return [1, 2, 3, 4, 5, 6, 0].map((d) => ({ value: d, label: fmt.format(new Date(Date.UTC(2023, 0, 1 + d))) }));
  });

  protected readonly summary = computed(() => {
    const p = this.parts();
    switch (p.preset) {
      case 'manual':
        return this.i18n.t('schedule.summary.manual');
      case 'hours':
        return p.everyHours === 1
          ? this.i18n.t('schedule.summary.hourly', { minute: p.minute })
          : this.i18n.t('schedule.summary.hours', { n: p.everyHours, minute: p.minute });
      case 'daily':
        return this.i18n.t('schedule.summary.daily', { time: p.time });
      case 'weekly':
        return this.i18n.t('schedule.summary.weekly', {
          day: this.weekdayOptions().find((o) => o.value === p.weekday)?.label ?? '',
          time: p.time,
        });
      default:
        return this.i18n.t('schedule.summary.custom');
    }
  });

  protected readonly errorText = computed(() => {
    const p = this.parts();
    if (p.preset === 'custom' && !p.custom.trim()) return this.i18n.t('schedule.cronRequired');
    const preview = this.preview();
    if (preview && !preview.valid) return preview.error || this.i18n.t('schedule.invalid');
    return this.serverError();
  });

  constructor() {
    // External value → parts (only when it differs from what the parts produce, so typing is not reset).
    effect(() => {
      const cron = this.cron();
      untracked(() => {
        const parts = this.parts();
        const stale = composeCron(parts) !== (cron ?? null) || (cron === null && parts.preset !== 'manual');
        if (stale || (!this.allowManual() && parts.preset === 'manual')) {
          const parsed = parseCron(cron);
          this.parts.set(!this.allowManual() && parsed.preset === 'manual' ? { ...parsed, preset: 'daily' } : parsed);
          if (!this.allowManual() && parsed.preset === 'manual') this.cron.set(composeCron(this.parts()));
        }
      });
    });
    // Debounced server preview.
    effect(() => {
      const expr = this.cron();
      const tz = this.timezone() || 'UTC';
      clearTimeout(this.timer);
      if (!expr) {
        this.preview.set(null);
        return;
      }
      this.timer = setTimeout(() => void this.loadPreview(expr, tz), 300);
    });
  }

  ngOnDestroy(): void {
    clearTimeout(this.timer);
  }

  private async loadPreview(expr: string, tz: string): Promise<void> {
    const seq = ++this.seq;
    try {
      const res = await this.meta.cron(expr, tz, 5, { silent: true });
      if (seq === this.seq) this.preview.set(res);
    } catch {
      // Older backend (404) or a transient error: no preview, the server validates on save.
      if (seq === this.seq) this.preview.set(null);
    }
  }

  protected setPreset(preset: SchedulePreset): void {
    this.apply(switchPreset(this.parts(), preset));
  }

  protected patch(change: Partial<ScheduleParts>): void {
    this.apply({ ...this.parts(), ...change });
  }

  private apply(parts: ScheduleParts): void {
    this.parts.set(parts);
    this.preview.set(null);
    this.cron.set(composeCron(parts));
  }

  /** A next-run timestamp in the schedule's time zone. */
  protected formatRun(iso: string): string {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    try {
      return d.toLocaleString(this.i18n.lang() === 'de' ? 'de-CH' : 'en-GB', {
        dateStyle: 'medium',
        timeStyle: 'short',
        timeZone: this.timezone() || 'UTC',
      });
    } catch {
      return this.i18n.dateTime(iso);
    }
  }
}
