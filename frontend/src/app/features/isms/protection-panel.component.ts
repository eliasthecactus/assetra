import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { MessageModule } from 'primeng/message';
import { SelectModule } from 'primeng/select';
import { TextareaModule } from 'primeng/textarea';
import { CIA, IsmsScaleLevel, Protection } from '../../api/models';
import { IsmsApi } from '../../api/isms.api';
import { CanDirective } from '../../core/auth/can.directive';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { fieldErrors, problemMessage, problemOf } from '../../core/problem';

export const CIA_KEYS: (keyof CIA)[] = ['confidentiality', 'integrity', 'availability'];

/** Protection requirements (CIA) of one asset: manual, inherited, effective; editable with `isms:write`. */
@Component({
  selector: 'app-protection-panel',
  imports: [
    FormsModule,
    RouterLink,
    ButtonModule,
    CheckboxModule,
    MessageModule,
    SelectModule,
    TextareaModule,
    CanDirective,
    TranslatePipe,
  ],
  template: `
    @if (loading()) {
      <p class="muted">{{ 'common.loading' | t }}</p>
    } @else if (loadError()) {
      <p-message severity="error">{{ 'errors.loadFailed' | t }}</p-message>
    } @else if (protection(); as p) {
      <div class="stack" data-testid="protection-panel">
        <p class="muted small">
          {{ (p.is_primary ? 'isms.primaryHint' : 'isms.supportingHint') | t }}
        </p>
        <table class="cia">
          <caption class="sr-only">{{ 'isms.protectionTitle' | t }}</caption>
          <thead>
            <tr>
              <th scope="col">{{ 'isms.objective' | t }}</th>
              <th scope="col">{{ 'isms.manual' | t }}</th>
              <th scope="col">{{ 'isms.inherited' | t }}</th>
              <th scope="col">{{ 'isms.effective' | t }}</th>
            </tr>
          </thead>
          <tbody>
            @for (k of keys; track k) {
              <tr>
                <th scope="row">{{ 'isms.' + k | t }}</th>
                <td>{{ level(p.manual?.[k] ?? null) }}</td>
                <td>{{ level(p.inherited[k]) }}</td>
                <td><strong [class]="'lvl lvl-' + (p.effective[k] ?? 0)">{{ level(p.effective[k]) }}</strong></td>
              </tr>
            }
          </tbody>
        </table>

        @if (p.override || p.justification) {
          <dl class="kv">
            @if (p.override) {
              <dt>{{ 'isms.override' | t }}</dt>
              <dd>{{ 'common.yes' | t }}</dd>
            }
            @if (p.justification) {
              <dt>{{ 'isms.justification' | t }}</dt>
              <dd>{{ p.justification }}</dd>
            }
          </dl>
        }
        @if (p.updated_at) {
          <p class="muted small">{{ 'isms.updated' | t: { at: i18n.dateTime(p.updated_at), by: p.updated_by ?? '' } }}</p>
        }

        @if (p.inherited.sources.length) {
          <section>
            <h3>{{ 'isms.sources' | t }}</h3>
            <ul class="sources">
              @for (s of p.inherited.sources; track s.asset_id) {
                <li>
                  <a [routerLink]="['/assets', s.asset_id]">{{ s.name }}</a>
                  <span class="muted small">
                    C {{ level(s.confidentiality) }} · I {{ level(s.integrity) }} · A {{ level(s.availability) }}
                  </span>
                </li>
              }
            </ul>
          </section>
        }

        <ng-container *can="'isms:write'">
          @if (!editing()) {
            <div>
              <p-button [label]="'isms.editProtection' | t" icon="pi pi-pencil" [outlined]="true" (onClick)="startEdit()" data-testid="protection-edit" />
            </div>
          } @else {
            <form class="panel stack" (ngSubmit)="save()" data-testid="protection-form">
              <div class="form-grid">
                @for (k of keys; track k) {
                  <div class="field">
                    <label [for]="'prot-' + k">{{ 'isms.' + k | t }}</label>
                    <p-select
                      [inputId]="'prot-' + k"
                      [name]="k"
                      [options]="levels()"
                      optionLabel="label"
                      optionValue="value"
                      [showClear]="true"
                      [placeholder]="'common.notSet' | t"
                      [(ngModel)]="draft[k]"
                      [invalid]="!!errors()[k]"
                      appendTo="body"
                      [fluid]="true"
                    />
                    @if (errors()[k]) {
                      <span class="error-text" role="alert">{{ errors()[k] }}</span>
                    }
                  </div>
                }
              </div>
              @if (!p.is_primary) {
                <div class="field-check">
                  <p-checkbox inputId="prot-override" name="override" [binary]="true" [(ngModel)]="override" />
                  <label for="prot-override">{{ 'isms.overrideLabel' | t }}</label>
                </div>
              }
              <div class="field">
                <label for="prot-justification" [class.required]="justificationRequired()">{{ 'isms.justification' | t }}</label>
                <textarea
                  pTextarea
                  id="prot-justification"
                  name="justification"
                  rows="3"
                  [(ngModel)]="justification"
                  [invalid]="!!errors()['justification']"
                  aria-describedby="prot-justification-help"
                  [fluid]="true"
                ></textarea>
                <span class="help" id="prot-justification-help">{{ 'isms.justificationHelp' | t }}</span>
                @if (errors()['justification']) {
                  <span class="error-text" role="alert">{{ errors()['justification'] }}</span>
                }
              </div>
              @if (formError()) {
                <p-message severity="error">{{ formError() }}</p-message>
              }
              <div class="form-actions">
                <p-button type="button" [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="editing.set(false)" />
                <p-button type="submit" [label]="'common.save' | t" icon="pi pi-check" [loading]="busy()" />
              </div>
            </form>
          }
        </ng-container>
      </div>
    }
  `,
  styles: `
    table.cia {
      border-collapse: collapse;
      width: 100%;
      max-width: 40rem;
      th,
      td {
        text-align: left;
        padding: 0.4rem 0.6rem;
        border-bottom: 1px solid var(--p-content-border-color);
      }
      thead th {
        font-size: 0.85rem;
        color: var(--p-text-muted-color);
      }
    }
    .lvl-3 {
      color: var(--p-orange-600);
    }
    .lvl-4 {
      color: var(--p-red-600);
    }
    .sources {
      margin: 0.35rem 0 0;
      padding-left: 1.2rem;
    }
  `,
})
export class ProtectionPanelComponent {
  private readonly isms = inject(IsmsApi);
  private readonly toast = inject(MessageService);
  protected readonly i18n = inject(I18n);

  readonly assetId = input.required<string>();

  protected readonly keys = CIA_KEYS;
  protected readonly loading = signal(true);
  protected readonly loadError = signal(false);
  protected readonly protection = signal<Protection | null>(null);
  protected readonly levels = signal<IsmsScaleLevel[]>([]);
  protected readonly editing = signal(false);
  protected readonly busy = signal(false);
  protected readonly errors = signal<Record<string, string>>({});
  protected readonly formError = signal<string | null>(null);

  protected draft: CIA = { confidentiality: null, integrity: null, availability: null };
  protected override = false;
  protected justification = '';

  protected readonly justificationRequired = computed(() => !this.protection()?.is_primary);

  constructor() {
    effect(() => {
      const id = this.assetId();
      untracked(() => void this.load(id));
    });
  }

  private async load(id: string): Promise<void> {
    this.loading.set(true);
    this.loadError.set(false);
    try {
      const [scale, protection] = await Promise.all([
        this.levels().length ? Promise.resolve({ levels: this.levels() }) : this.isms.scale(),
        this.isms.protection(id),
      ]);
      this.levels.set(scale.levels);
      this.protection.set(protection);
    } catch {
      this.loadError.set(true);
    } finally {
      this.loading.set(false);
    }
  }

  protected level(value: number | null | undefined): string {
    if (value === null || value === undefined) return '–';
    const lvl = this.levels().find((l) => l.value === value);
    return lvl ? lvl.label : String(value);
  }

  protected startEdit(): void {
    const p = this.protection();
    if (!p) return;
    const base = p.manual ?? (p.override ? p.effective : null);
    this.draft = {
      confidentiality: base?.confidentiality ?? null,
      integrity: base?.integrity ?? null,
      availability: base?.availability ?? null,
    };
    this.override = p.override;
    this.justification = p.justification ?? '';
    this.errors.set({});
    this.formError.set(null);
    this.editing.set(true);
  }

  protected async save(): Promise<void> {
    const p = this.protection();
    if (!p) return;
    const anyValue = CIA_KEYS.some((k) => this.draft[k] !== null);
    const override = p.is_primary ? false : this.override;
    if (!p.is_primary && anyValue && !override) {
      this.errors.set({ justification: this.i18n.t('isms.overrideRequired') });
      return;
    }
    if (!p.is_primary && override && !this.justification.trim()) {
      this.errors.set({ justification: this.i18n.t('validation.required') });
      return;
    }
    this.busy.set(true);
    this.errors.set({});
    this.formError.set(null);
    try {
      const saved = await this.isms.setProtection(
        p.asset_id,
        { ...this.draft, override, justification: this.justification.trim() || null },
        { silent: true },
      );
      this.protection.set(saved);
      this.editing.set(false);
      this.toast.add({ severity: 'success', summary: this.i18n.t('common.saved'), life: 3000 });
    } catch (err) {
      const problem = problemOf(err);
      this.errors.set(fieldErrors(problem));
      this.formError.set(problemMessage(problem) || problem?.title || this.i18n.t('errors.generic'));
    } finally {
      this.busy.set(false);
    }
  }
}
