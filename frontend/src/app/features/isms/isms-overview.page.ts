import { Component, computed, inject, OnInit, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ButtonModule } from 'primeng/button';
import { MessageModule } from 'primeng/message';
import { TableModule } from 'primeng/table';
import { IsmsApi } from '../../api/isms.api';
import { CIA, IsmsOverview, IsmsScaleLevel, UnclassifiedAsset } from '../../api/models';
import { Catalog } from '../../core/catalog.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { CIA_KEYS } from './protection-panel.component';

/** Share in percent (0 when the total is 0), rounded to one decimal. */
export function percent(part: number, total: number): number {
  return total > 0 ? Math.round((part / total) * 1000) / 10 : 0;
}

const UNCLASSIFIED_PAGE = 25;

/** ISMS basics: ownership and classification coverage, unclassified primary assets, crown jewels. */
@Component({
  selector: 'app-isms-overview-page',
  imports: [RouterLink, ButtonModule, MessageModule, TableModule, TranslatePipe],
  template: `
    <section class="page">
      <header class="page-header">
        <div class="title">
          <i class="pi pi-shield" aria-hidden="true"></i>
          <h1>{{ 'isms.overviewTitle' | t }}</h1>
        </div>
        <div class="actions">
          <a routerLink="/isms/approvals" class="approvals-link" data-testid="isms-approvals-link">
            <i class="pi pi-check-square" aria-hidden="true"></i>
            {{ (pendingCount() ? 'isms.approvalsPending' : 'isms.approvalsTitle') | t: { n: pendingCount() } }}
          </a>
          <p-button [label]="'common.refresh' | t" icon="pi pi-refresh" severity="secondary" [text]="true" (onClick)="load()" />
        </div>
      </header>

      @if (error()) {
        <p-message severity="error">{{ 'errors.loadFailed' | t }}</p-message>
      }

      @if (data(); as d) {
        <div class="cards" role="list">
          <div class="panel card" role="listitem">
            <span class="muted small">{{ 'isms.assetsTotal' | t }}</span>
            <strong class="num">{{ d.assets_total }}</strong>
          </div>
          <div class="panel card" role="listitem">
            <span class="muted small">{{ 'isms.withOwner' | t }}</span>
            <strong class="num">{{ ownerPct() }} %</strong>
            <span class="muted small">{{ 'isms.ofAssets' | t: { n: d.with_owner, total: d.assets_total } }}</span>
            <progress [value]="d.with_owner" [max]="d.assets_total || 1" [attr.aria-label]="'isms.withOwner' | t"></progress>
          </div>
          <div class="panel card" role="listitem">
            <span class="muted small">{{ 'isms.withClassification' | t }}</span>
            <strong class="num">{{ classifiedPct() }} %</strong>
            <span class="muted small">{{ 'isms.ofAssets' | t: { n: d.with_classification, total: d.assets_total } }}</span>
            <progress
              [value]="d.with_classification"
              [max]="d.assets_total || 1"
              [attr.aria-label]="'isms.withClassification' | t"
            ></progress>
          </div>
          <div class="panel card" role="listitem" [class.warn]="d.unclassified_primary > 0">
            <span class="muted small">{{ 'isms.unclassifiedPrimary' | t }}</span>
            <strong class="num">{{ d.unclassified_primary }}</strong>
            @if (d.unclassified_primary > 0) {
              <button type="button" class="link small" (click)="showUnclassified()" data-testid="show-unclassified">
                {{ 'isms.showPrimary' | t }}
              </button>
            }
          </div>
        </div>

        @if (d.unclassified_primary > 0) {
          <section class="panel" aria-labelledby="isms-unclassified-title" data-testid="unclassified-list">
            <h2 class="panel-title" id="isms-unclassified-title" tabindex="-1">{{ 'isms.unclassifiedTitle' | t }}</h2>
            <p class="muted small">{{ 'isms.unclassifiedHint' | t }}</p>
            <p-table [value]="unclassified()" styleClass="dense" [tableStyle]="{ 'min-width': '30rem' }" dataKey="id">
              <ng-template #header>
                <tr>
                  <th scope="col">{{ 'common.name' | t }}</th>
                  <th scope="col">{{ 'common.type' | t }}</th>
                </tr>
              </ng-template>
              <ng-template #body let-row>
                <tr>
                  <td>
                    <a [routerLink]="['/assets', row.id]" [queryParams]="{ tab: 'protection' }" data-testid="unclassified-link">{{
                      row.name
                    }}</a>
                  </td>
                  <td>{{ catalog.typeName(row.type_key) }}</td>
                </tr>
              </ng-template>
              <ng-template #emptymessage>
                <tr>
                  <td colspan="2" class="empty">{{ (unclassifiedError() ? 'errors.loadFailed' : 'common.loading') | t }}</td>
                </tr>
              </ng-template>
            </p-table>
            @if (unclassifiedCursor()) {
              <p-button
                [label]="'common.loadMore' | t"
                severity="secondary"
                [outlined]="true"
                size="small"
                [loading]="unclassifiedLoading()"
                (onClick)="loadUnclassified(true)"
              />
            }
          </section>
        }

        <section class="panel">
          <h2 class="panel-title">{{ 'isms.crownJewels' | t }}</h2>
          <p class="muted small">{{ 'isms.crownJewelsHint' | t }}</p>
          <p-table [value]="d.crown_jewels" styleClass="dense" [tableStyle]="{ 'min-width': '40rem' }" dataKey="id">
            <ng-template #header>
              <tr>
                <th scope="col">{{ 'common.name' | t }}</th>
                <th scope="col">{{ 'common.type' | t }}</th>
                @for (k of keys; track k) {
                  <th scope="col">{{ 'isms.' + k | t }}</th>
                }
              </tr>
            </ng-template>
            <ng-template #body let-row>
              <tr>
                <td><a [routerLink]="['/assets', row.id]">{{ row.name }}</a></td>
                <td>{{ catalog.typeName(row.type_key) }}</td>
                @for (k of keys; track k) {
                  <td>{{ level(row.effective, k) }}</td>
                }
              </tr>
            </ng-template>
            <ng-template #emptymessage>
              <tr>
                <td [attr.colspan]="2 + keys.length" class="empty">{{ 'isms.noCrownJewels' | t }}</td>
              </tr>
            </ng-template>
          </p-table>
        </section>
      } @else if (!error()) {
        <p class="muted">{{ 'common.loading' | t }}</p>
      }
    </section>
  `,
  styles: `
    .cards {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(13rem, 1fr));
      gap: 0.75rem;
    }
    .card {
      display: flex;
      flex-direction: column;
      gap: 0.25rem;
      &.warn {
        border-color: var(--p-orange-400);
      }
    }
    .num {
      font-size: 1.6rem;
    }
    progress {
      width: 100%;
      accent-color: var(--p-primary-color);
    }
    .approvals-link {
      display: inline-flex;
      align-items: center;
      gap: 0.35rem;
    }
    button.link {
      align-self: flex-start;
      padding: 0;
      border: 0;
      background: none;
      color: var(--p-primary-color);
      text-decoration: underline;
      cursor: pointer;
      font: inherit;
    }
  `,
})
export class IsmsOverviewPage implements OnInit {
  private readonly isms = inject(IsmsApi);
  protected readonly catalog = inject(Catalog);
  private readonly i18n = inject(I18n);

  protected readonly keys = CIA_KEYS;
  protected readonly data = signal<IsmsOverview | null>(null);
  protected readonly unclassified = signal<UnclassifiedAsset[]>([]);
  protected readonly unclassifiedCursor = signal<string | null>(null);
  protected readonly unclassifiedLoading = signal(false);
  protected readonly unclassifiedError = signal(false);
  protected readonly pendingCount = signal(0);
  protected readonly levels = signal<IsmsScaleLevel[]>([]);
  protected readonly error = signal(false);

  protected readonly ownerPct = computed(() => {
    const d = this.data();
    return d ? percent(d.with_owner, d.assets_total).toLocaleString(this.locale()) : '0';
  });
  protected readonly classifiedPct = computed(() => {
    const d = this.data();
    return d ? percent(d.with_classification, d.assets_total).toLocaleString(this.locale()) : '0';
  });

  ngOnInit(): void {
    void this.catalog.loadTypes().catch(() => undefined);
    void this.load();
  }

  private locale(): string {
    return this.i18n.lang() === 'de' ? 'de-CH' : 'en-CH';
  }

  protected async load(): Promise<void> {
    this.error.set(false);
    try {
      const [overview, scale] = await Promise.all([this.isms.overview(), this.isms.scale()]);
      this.levels.set(scale.levels);
      this.data.set(overview);
      if (overview.unclassified_primary > 0) void this.loadUnclassified(false);
      else this.unclassified.set([]);
    } catch {
      this.error.set(true);
    }
    this.isms
      .changeRequests({ status: 'pending', limit: 1 }, { silent: true })
      .then((p) => this.pendingCount.set(p.total))
      .catch(() => this.pendingCount.set(0));
  }

  /** Exactly the primary assets counted as unclassified (server list, by name). */
  protected async loadUnclassified(more: boolean): Promise<void> {
    this.unclassifiedLoading.set(true);
    this.unclassifiedError.set(false);
    try {
      const page = await this.isms.unclassifiedPrimary({
        limit: UNCLASSIFIED_PAGE,
        cursor: more ? this.unclassifiedCursor() : null,
      });
      this.unclassified.update((list) => (more ? [...list, ...page.items] : page.items));
      this.unclassifiedCursor.set(page.next_cursor);
    } catch {
      this.unclassifiedError.set(true);
    } finally {
      this.unclassifiedLoading.set(false);
    }
  }

  protected showUnclassified(): void {
    const heading = globalThis.document?.getElementById('isms-unclassified-title');
    heading?.scrollIntoView?.({ block: 'start' });
    heading?.focus();
  }

  protected level(cia: CIA, key: keyof CIA): string {
    const v = cia[key];
    if (v === null) return '–';
    return this.levels().find((l) => l.value === v)?.label ?? String(v);
  }
}
