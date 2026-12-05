import { Component, computed, inject, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { MessageModule } from 'primeng/message';
import { RadioButtonModule } from 'primeng/radiobutton';
import { SelectModule } from 'primeng/select';
import { TableModule } from 'primeng/table';
import { TagModule } from 'primeng/tag';
import { ImportApi } from '../../api/directory.api';
import { ImportAction, ImportResult } from '../../api/models';
import { Catalog } from '../../core/catalog.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import {
  autoMatch,
  formatOf,
  matchOnOptions,
  parseCsv,
  parseJsonRecords,
  targetOptions,
} from './import-mapping';

type Step = 'upload' | 'type' | 'mapping' | 'options' | 'preview' | 'done';
const STEPS: Step[] = ['upload', 'type', 'mapping', 'options', 'preview', 'done'];

interface ImportError {
  row: number | null;
  field: string | null;
  message: string;
}

const ACTION_SEVERITY: Record<ImportAction, 'success' | 'info' | 'secondary' | 'danger'> = {
  create: 'success',
  update: 'info',
  unchanged: 'secondary',
  error: 'danger',
};

/** Import wizard: upload CSV/JSON → type → column mapping → mode → dry run → apply. */
@Component({
  selector: 'app-import-wizard-page',
  imports: [
    FormsModule,
    RouterLink,
    ButtonModule,
    MessageModule,
    RadioButtonModule,
    SelectModule,
    TableModule,
    TagModule,
    TranslatePipe,
  ],
  templateUrl: './import-wizard.page.html',
  styleUrl: './import-wizard.page.scss',
})
export class ImportWizardPage implements OnInit {
  private readonly api = inject(ImportApi);
  private readonly route = inject(ActivatedRoute);
  private readonly toast = inject(MessageService);
  protected readonly catalog = inject(Catalog);
  protected readonly i18n = inject(I18n);

  protected readonly steps = STEPS;
  protected readonly step = signal<Step>('upload');
  protected readonly stepIndex = computed(() => STEPS.indexOf(this.step()));

  protected readonly file = signal<File | null>(null);
  protected readonly format = signal<'csv' | 'json'>('csv');
  protected readonly headers = signal<string[]>([]);
  protected readonly samples = signal<Record<string, string>>({});
  protected readonly parseError = signal<string | null>(null);
  protected readonly dragging = signal(false);

  protected readonly typeKey = signal<string | null>(null);
  protected readonly type = computed(() => this.catalog.type(this.typeKey()));
  protected readonly typeOptions = computed(() =>
    this.catalog
      .concreteTypes()
      .map((t) => ({ value: t.key, label: `${t.name} (${t.key})` }))
      .sort((a, b) => a.label.localeCompare(b.label)),
  );

  protected readonly mapping = signal<Record<string, string>>({});
  protected readonly targets = computed(() => {
    this.i18n.lang();
    return [
      { value: '', label: this.i18n.t('import.skip') },
      ...targetOptions(this.type()).map((o) => ({
        value: o.value,
        label: o.group === 'core' ? this.i18n.t(`import.target.${o.value}`) : o.label,
      })),
    ];
  });
  protected readonly mappedCount = computed(() => Object.values(this.mapping()).filter(Boolean).length);
  protected readonly duplicateTargets = computed(() => {
    const seen = new Set<string>();
    const dup = new Set<string>();
    for (const t of Object.values(this.mapping())) {
      if (!t) continue;
      if (seen.has(t)) dup.add(t);
      seen.add(t);
    }
    return [...dup];
  });

  protected readonly mode = signal<'create' | 'upsert'>('create');
  protected readonly matchOn = signal('name');
  protected readonly matchOnChoices = computed(() => matchOnOptions(this.type()));
  /** Why the options step cannot continue (i18n key), or null. */
  protected readonly optionsProblem = computed(() => {
    const mapped = new Set(Object.values(this.mapping()));
    if (this.mode() === 'create' && !mapped.has('name')) return 'import.needName';
    if (this.mode() === 'upsert') {
      const on = this.matchOn();
      if (on === 'id') {
        if (!mapped.has('id')) return 'import.needIdColumn';
      } else if (!mapped.has(on)) {
        return 'import.needMatchColumn';
      }
    }
    return null;
  });

  /** The file has a column mapped to `id` although the mode only creates (the column is not sent). */
  protected readonly idIgnored = computed(
    () => this.mode() === 'create' && Object.values(this.mapping()).includes('id'),
  );
  /** Mapping sent to the server: `id` only identifies existing assets, so create mode skips it. */
  protected readonly requestMapping = computed(() =>
    this.mode() === 'create'
      ? Object.fromEntries(Object.entries(this.mapping()).map(([c, t]) => [c, t === 'id' ? '' : t]))
      : this.mapping(),
  );

  protected readonly busy = signal(false);
  protected readonly preview = signal<ImportResult | null>(null);
  protected readonly result = signal<ImportResult | null>(null);
  protected readonly errors = signal<ImportError[]>([]);
  protected readonly errorSummary = signal<string | null>(null);

  async ngOnInit(): Promise<void> {
    await this.catalog.loadTypes();
    const pre = this.route.snapshot.queryParamMap.get('type');
    if (pre && this.catalog.concreteTypes().some((t) => t.key === pre)) this.typeKey.set(pre);
  }

  protected actionSeverity(action: ImportAction): 'success' | 'info' | 'secondary' | 'danger' {
    return ACTION_SEVERITY[action];
  }

  protected changeList(changes: Record<string, { old: unknown; new: unknown }>): { key: string; old: string; new: string }[] {
    return Object.entries(changes ?? {}).map(([key, c]) => ({ key, old: this.show(c?.old), new: this.show(c?.new) }));
  }

  protected show(v: unknown): string {
    if (v === null || v === undefined || v === '') return '–';
    return typeof v === 'object' ? JSON.stringify(v) : String(v);
  }

  protected onFileInput(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (file) void this.load(file);
  }

  protected onDragOver(event: DragEvent): void {
    event.preventDefault();
    this.dragging.set(true);
  }

  protected onDrop(event: DragEvent): void {
    event.preventDefault();
    this.dragging.set(false);
    const file = event.dataTransfer?.files?.[0];
    if (file) void this.load(file);
  }

  private async load(file: File): Promise<void> {
    this.reset();
    this.file.set(file);
    const format = formatOf(file.name);
    this.format.set(format);
    try {
      const text = await file.text();
      let headers: string[];
      let sample: Record<string, string> = {};
      if (format === 'json') {
        const records = parseJsonRecords(text);
        const keys = new Set<string>();
        for (const r of records) for (const k of Object.keys(r)) keys.add(k);
        headers = [...keys];
        const first = records[0] ?? {};
        sample = Object.fromEntries(headers.map((h) => [h, this.show(first[h])]));
      } else {
        const [head, row] = parseCsv(text, 2);
        headers = (head ?? []).map((h) => h.trim()).filter(Boolean);
        sample = Object.fromEntries((head ?? []).map((h, i) => [h.trim(), row?.[i] ?? '']));
      }
      if (!headers.length) {
        this.parseError.set(this.i18n.t('import.noColumns'));
        return;
      }
      this.headers.set(headers);
      this.samples.set(sample);
      if (this.typeKey()) this.mapping.set(autoMatch(headers, this.type()));
    } catch (e) {
      this.parseError.set(this.i18n.t('import.parseFailed', { error: e instanceof Error ? e.message : String(e) }));
    }
  }

  private reset(): void {
    this.headers.set([]);
    this.samples.set({});
    this.parseError.set(null);
    this.mapping.set({});
    this.preview.set(null);
    this.result.set(null);
    this.errors.set([]);
    this.errorSummary.set(null);
  }

  protected selectType(key: string | null): void {
    this.typeKey.set(key);
    this.mapping.set(autoMatch(this.headers(), this.type()));
    if (!this.matchOnChoices().includes(this.matchOn())) this.matchOn.set('name');
    this.preview.set(null);
  }

  protected setTarget(column: string, target: string | null): void {
    this.mapping.update((m) => ({ ...m, [column]: target ?? '' }));
    this.preview.set(null);
  }

  protected rematch(): void {
    this.mapping.set(autoMatch(this.headers(), this.type()));
  }

  protected setMode(mode: 'create' | 'upsert'): void {
    this.mode.set(mode);
    this.preview.set(null);
  }

  protected setMatchOn(value: string): void {
    this.matchOn.set(value);
    this.preview.set(null);
  }

  protected go(step: Step): void {
    if (step === 'mapping' && !Object.keys(this.mapping()).length) this.mapping.set(autoMatch(this.headers(), this.type()));
    this.step.set(step);
    globalThis.document?.getElementById('import-step-title')?.focus();
  }

  protected canEnter(step: Step): boolean {
    switch (step) {
      case 'upload':
        return this.step() !== 'done';
      case 'type':
        return this.headers().length > 0 && this.step() !== 'done';
      case 'mapping':
      case 'options':
        return this.headers().length > 0 && !!this.typeKey() && this.step() !== 'done';
      case 'preview':
        return !!this.preview() && this.step() !== 'done';
      case 'done':
        return !!this.result();
    }
  }

  protected async dryRun(): Promise<void> {
    if (await this.run(true)) this.go('preview');
  }

  protected async apply(): Promise<void> {
    if (await this.run(false)) {
      this.toast.add({ severity: 'success', summary: this.i18n.t('import.applied'), life: 4000 });
      void this.catalog.loadTypes(true);
      this.go('done');
    }
  }

  private async run(dryRun: boolean): Promise<boolean> {
    const file = this.file();
    const typeKey = this.typeKey();
    if (!file || !typeKey) return false;
    this.busy.set(true);
    this.errors.set([]);
    this.errorSummary.set(null);
    try {
      const res = await this.api.run(
        {
          file,
          type_key: typeKey,
          format: this.format(),
          mapping: this.requestMapping(),
          mode: this.mode(),
          match_on: this.mode() === 'upsert' ? this.matchOn() : 'name',
          dry_run: dryRun,
        },
        { silent: true },
      );
      if (dryRun) this.preview.set(res);
      else this.result.set(res);
      this.errors.set(res.errors.map((e) => ({ row: e.row, field: e.field, message: e.message })));
      return true;
    } catch (err) {
      const p = problemOf(err);
      this.errors.set((p?.errors ?? []).map((e) => ({ row: e.row ?? null, field: e.field, message: e.message })));
      const detail = p ? problemMessage({ ...p, errors: [] }) : '';
      const summary =
        p?.status === 413
          ? this.i18n.t('import.tooLarge')
          : p?.status === 0
            ? this.i18n.t('errors.network')
            : [p?.title || this.i18n.t('errors.generic'), detail].filter(Boolean).join(': ');
      this.errorSummary.set(summary);
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  protected restart(): void {
    this.file.set(null);
    this.reset();
    this.step.set('upload');
  }
}
