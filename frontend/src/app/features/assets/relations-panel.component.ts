import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { ConfirmationService, MessageService } from 'primeng/api';
import { AutoCompleteCompleteEvent, AutoCompleteModule, AutoCompleteSelectEvent } from 'primeng/autocomplete';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { SelectModule } from 'primeng/select';
import { TableModule } from 'primeng/table';
import { AssetsApi } from '../../api/assets.api';
import { Asset, AssetType, RelationType, RelationView } from '../../api/models';
import { Catalog } from '../../core/catalog.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';

export interface RelationChoice {
  id: string;
  label: string;
  relationType: RelationType;
  direction: 'out' | 'in';
  /** Allowed type keys of the other end (`[]` = any). */
  targetTypes: string[];
}

/** True when `type` (by lineage) is accepted by an allow-list (`[]` = any type). */
export function typeAllowed(allowed: string[], type: AssetType | undefined, typeKey: string): boolean {
  if (!allowed.length) return true;
  const lineage = type?.lineage ?? [typeKey];
  return allowed.some((a) => lineage.includes(a));
}

/**
 * Relation types usable from an asset: outgoing where its type is an allowed `from` type
 * (label = name), incoming where it is an allowed `to` type (label = inverse name).
 */
export function relationChoices(relationTypes: RelationType[], type: AssetType | undefined, typeKey: string): RelationChoice[] {
  const out: RelationChoice[] = [];
  for (const rt of relationTypes) {
    if (typeAllowed(rt.from_types, type, typeKey)) {
      out.push({ id: `out:${rt.key}`, label: rt.name, relationType: rt, direction: 'out', targetTypes: rt.to_types });
    }
    if (typeAllowed(rt.to_types, type, typeKey)) {
      out.push({ id: `in:${rt.key}`, label: rt.inverse_name, relationType: rt, direction: 'in', targetTypes: rt.from_types });
    }
  }
  return out.sort((a, b) => a.label.localeCompare(b.label));
}

interface TargetOption {
  id: string;
  name: string;
  hint: string;
}

/** Relations of one asset: list, add (type picker respecting from/to types), remove. */
@Component({
  selector: 'app-relations-panel',
  imports: [
    FormsModule,
    RouterLink,
    AutoCompleteModule,
    ButtonModule,
    InputTextModule,
    MessageModule,
    SelectModule,
    TableModule,
    TranslatePipe,
  ],
  template: `
    <div class="stack" data-testid="relations-panel">
      @if (loadError()) {
        <p-message severity="error">{{ 'errors.loadFailed' | t }}</p-message>
      }
      <p-table [value]="relations()" styleClass="dense" dataKey="id" [loading]="loading()">
        <ng-template #header>
          <tr>
            <th scope="col">{{ 'assets.relations.relation' | t }}</th>
            <th scope="col">{{ 'assets.relations.asset' | t }}</th>
            <th scope="col">{{ 'common.type' | t }}</th>
            <th scope="col">{{ 'common.status' | t }}</th>
            <th scope="col">{{ 'assets.relations.validity' | t }}</th>
            @if (editable()) {
              <th scope="col"><span class="sr-only">{{ 'common.actions' | t }}</span></th>
            }
          </tr>
        </ng-template>
        <ng-template #body let-r>
          <tr>
            <td>
              <i [class]="r.direction === 'out' ? 'pi pi-arrow-right' : 'pi pi-arrow-left'" aria-hidden="true"></i>
              {{ r.label }}
              @if (r.origin === 'connector') {
                <span class="source-badge connector-origin" [title]="reportedBy(r)" data-testid="relation-origin">
                  <i class="pi pi-sync" aria-hidden="true"></i> {{ 'assets.relations.fromConnector' | t }}
                </span>
              }
            </td>
            <td><a [routerLink]="['/assets', r.other.id]">{{ r.other.name }}</a></td>
            <td>{{ catalog.typeName(r.other.type_key) }}</td>
            <td>{{ i18n.status(r.other.status) }}</td>
            <td class="small">
              @if (r.valid_from || r.valid_to) {
                {{ i18n.date(r.valid_from) || '…' }} – {{ i18n.date(r.valid_to) || '…' }}
              }
            </td>
            @if (editable()) {
              <td class="actions-col">
                <p-button
                  icon="pi pi-times"
                  [text]="true"
                  severity="danger"
                  size="small"
                  [ariaLabel]="'assets.relations.remove' | t: { label: r.label, name: r.other.name }"
                  (onClick)="remove(r)"
                />
              </td>
            }
          </tr>
        </ng-template>
        <ng-template #emptymessage>
          <tr>
            <td colspan="6" class="empty">{{ 'assets.relations.none' | t }}</td>
          </tr>
        </ng-template>
      </p-table>

      @if (editable()) {
        <form class="panel stack" (ngSubmit)="add()" data-testid="relation-form">
          <h3>{{ 'assets.relations.add' | t }}</h3>
          <div class="form-grid">
            <div class="field">
              <label for="rel-type" class="required">{{ 'assets.relations.relation' | t }}</label>
              <p-select
                inputId="rel-type"
                name="relationType"
                [options]="choices()"
                optionLabel="label"
                optionValue="id"
                [ngModel]="choiceId()"
                (ngModelChange)="selectChoice($event)"
                [filter]="choices().length > 8"
                [placeholder]="'common.select' | t"
                [emptyMessage]="'assets.relations.noTypes' | t"
                appendTo="body"
                [fluid]="true"
                data-testid="relation-type"
              />
            </div>
            <div class="field">
              <label for="rel-target" class="required">{{ 'assets.relations.asset' | t }}</label>
              <p-autocomplete
                inputId="rel-target"
                name="target"
                [ngModel]="target()"
                [suggestions]="targets()"
                optionLabel="name"
                [forceSelection]="true"
                [dropdown]="true"
                [minLength]="0"
                [delay]="200"
                [disabled]="!choice()"
                (completeMethod)="searchTargets($event)"
                (onSelect)="selectTarget($event)"
                (onClear)="target.set(null)"
                appendTo="body"
                [fluid]="true"
                data-testid="relation-target"
              >
                <ng-template #item let-o>
                  <div class="opt">
                    <span>{{ o.name }}</span>
                    <span class="muted small">{{ o.hint }}</span>
                  </div>
                </ng-template>
              </p-autocomplete>
            </div>
            <div class="field">
              <label for="rel-from">{{ 'assets.relations.validFrom' | t }}</label>
              <input pInputText type="date" id="rel-from" name="validFrom" [(ngModel)]="validFrom" [fluid]="true" />
            </div>
            <div class="field">
              <label for="rel-to">{{ 'assets.relations.validTo' | t }}</label>
              <input pInputText type="date" id="rel-to" name="validTo" [(ngModel)]="validTo" [fluid]="true" />
            </div>
            <div class="field wide">
              <label for="rel-reason">{{ 'common.reason' | t }}</label>
              <input pInputText id="rel-reason" name="reason" [(ngModel)]="reason" [fluid]="true" />
            </div>
          </div>
          @if (formError()) {
            <p-message severity="error">{{ formError() }}</p-message>
          }
          <div class="form-actions">
            <p-button
              type="submit"
              [label]="'assets.relations.addButton' | t"
              icon="pi pi-plus"
              [disabled]="!choice() || !target()"
              [loading]="busy()"
              data-testid="relation-add"
            />
          </div>
        </form>
      }
    </div>
  `,
  styles: `
    .opt {
      display: flex;
      flex-direction: column;
    }
    .actions-col {
      width: 3rem;
      text-align: right;
    }
  `,
})
export class RelationsPanelComponent {
  private readonly assetsApi = inject(AssetsApi);
  private readonly confirm = inject(ConfirmationService);
  private readonly toast = inject(MessageService);
  protected readonly catalog = inject(Catalog);
  protected readonly i18n = inject(I18n);

  readonly asset = input.required<Asset>();
  /** False for deleted assets or users without `assets:write`. */
  readonly editable = input(false);

  protected readonly relations = signal<RelationView[]>([]);
  protected readonly loading = signal(false);
  protected readonly loadError = signal(false);
  protected readonly busy = signal(false);
  protected readonly formError = signal<string | null>(null);
  protected readonly choiceId = signal<string | null>(null);
  protected readonly target = signal<TargetOption | null>(null);
  protected readonly targets = signal<TargetOption[]>([]);

  protected validFrom = '';
  protected validTo = '';
  protected reason = '';
  private searchSeq = 0;

  protected readonly choices = computed(() => {
    const a = this.asset();
    return relationChoices(this.catalog.relationTypes(), this.catalog.type(a.type_key), a.type_key);
  });
  protected readonly choice = computed(() => this.choices().find((c) => c.id === this.choiceId()) ?? null);

  constructor() {
    void this.catalog.loadRelationTypes().catch(() => undefined);
    effect(() => {
      const id = this.asset().id;
      untracked(() => void this.load(id));
    });
  }

  private async load(id: string): Promise<void> {
    this.loading.set(true);
    this.loadError.set(false);
    try {
      this.relations.set((await this.assetsApi.relations(id)).items);
    } catch {
      this.loadError.set(true);
    } finally {
      this.loading.set(false);
    }
  }

  protected selectChoice(id: string | null): void {
    this.choiceId.set(id);
    const t = this.target();
    // Keep the chosen asset only if it still fits the new relation type.
    if (t && this.choice() && !this.fits(this.choice()!, t)) this.target.set(null);
    this.targets.set([]);
  }

  private fits(choice: RelationChoice, option: TargetOption & { typeKey?: string }): boolean {
    return !option.typeKey || typeAllowed(choice.targetTypes, this.catalog.type(option.typeKey), option.typeKey);
  }

  protected async searchTargets(event: AutoCompleteCompleteEvent): Promise<void> {
    const choice = this.choice();
    if (!choice) return;
    const seq = ++this.searchSeq;
    const q = (event.query ?? '').trim();
    const types = choice.targetTypes;
    try {
      // One query per allowed target type (subtypes are included server-side), merged by name.
      const queries = (types.length ? types : [null]).map((type) =>
        this.assetsApi.list({ type, q: q || null, sort: 'name', limit: 20 }, { silent: true }),
      );
      const pages = await Promise.all(queries);
      if (seq !== this.searchSeq) return;
      const self = this.asset().id;
      const seen = new Set<string>();
      const options: (TargetOption & { typeKey: string })[] = [];
      for (const page of pages) {
        for (const a of page.items) {
          if (a.id === self || seen.has(a.id)) continue;
          seen.add(a.id);
          options.push({ id: a.id, name: a.name, hint: a.type_name, typeKey: a.type_key });
        }
      }
      this.targets.set(options.sort((a, b) => a.name.localeCompare(b.name)).slice(0, 30));
    } catch {
      if (seq === this.searchSeq) this.targets.set([]);
    }
  }

  protected selectTarget(event: AutoCompleteSelectEvent): void {
    this.target.set(event.value as TargetOption);
  }

  protected async add(): Promise<void> {
    const choice = this.choice();
    const target = this.target();
    if (!choice || !target) return;
    this.busy.set(true);
    this.formError.set(null);
    try {
      await this.assetsApi.addRelation(
        this.asset().id,
        {
          type_key: choice.relationType.key,
          target_id: target.id,
          direction: choice.direction,
          valid_from: this.validFrom || null,
          valid_to: this.validTo || null,
          reason: this.reason.trim() || undefined,
        },
        { silent: true },
      );
      this.target.set(null);
      this.validFrom = '';
      this.validTo = '';
      this.reason = '';
      this.toast.add({ severity: 'success', summary: this.i18n.t('assets.relations.added'), life: 3000 });
      await this.load(this.asset().id);
    } catch (err) {
      const p = problemOf(err);
      this.formError.set(problemMessage(p) || p?.title || this.i18n.t('errors.generic'));
    } finally {
      this.busy.set(false);
    }
  }

  protected reportedBy(r: RelationView): string {
    const names = (r.reported_by ?? []).map((c) => c.name).join(', ');
    return names ? this.i18n.t('assets.relations.reportedBy', { names }) : this.i18n.t('assets.relations.fromConnector');
  }

  protected remove(r: RelationView): void {
    this.confirm.confirm({
      header: this.i18n.t('common.confirmTitle'),
      message:
        this.i18n.t('assets.relations.removeConfirm', { label: r.label, name: r.other.name }) +
        (r.origin === 'connector' && r.reported_by?.length
          ? ` ${this.i18n.t('assets.relations.recreatedWarning', { names: r.reported_by.map((c) => c.name).join(', ') })}`
          : ''),
      icon: 'pi pi-exclamation-triangle',
      acceptButtonProps: { severity: 'danger', label: this.i18n.t('common.remove') },
      rejectButtonProps: { severity: 'secondary', text: true, label: this.i18n.t('common.cancel') },
      accept: async () => {
        await this.assetsApi.removeRelation(r.id);
        this.toast.add({ severity: 'success', summary: this.i18n.t('assets.relations.removed'), life: 3000 });
        await this.load(this.asset().id);
      },
    });
  }
}
