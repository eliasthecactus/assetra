import { NgTemplateOutlet } from '@angular/common';
import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { MessageModule } from 'primeng/message';
import { SelectModule } from 'primeng/select';
import { AssetsApi } from '../../api/assets.api';
import { Impact, ImpactNode } from '../../api/models';
import { Catalog } from '../../core/catalog.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';

export interface ImpactRow {
  node: ImpactNode;
  /** Relation labels connecting the node towards the root. */
  via: string[];
}

/** Splits an impact graph into dependencies and dependents, ordered by depth then name. */
export function impactRows(impact: Impact): { dependencies: ImpactRow[]; dependents: ImpactRow[] } {
  const via = (id: string) => [...new Set(impact.edges.filter((e) => e.from_id === id || e.to_id === id).map((e) => e.label))];
  const sorted = (side: ImpactNode['side']) =>
    impact.nodes
      .filter((n) => n.side === side)
      .sort((a, b) => a.depth - b.depth || a.name.localeCompare(b.name))
      .map((node) => ({ node, via: via(node.id) }));
  return { dependencies: sorted('dependency'), dependents: sorted('dependent') };
}

/** Upstream and downstream dependencies of an asset (`/assets/{id}/impact`). */
@Component({
  selector: 'app-impact-panel',
  imports: [NgTemplateOutlet, FormsModule, RouterLink, MessageModule, SelectModule, TranslatePipe],
  template: `
    <div class="stack" data-testid="impact-panel">
      <div class="row">
        <label for="impact-depth">{{ 'assets.impact.depth' | t }}</label>
        <p-select inputId="impact-depth" [options]="depths" [ngModel]="depth()" (ngModelChange)="depth.set($event)" size="small" />
        @if (loading()) {
          <i class="pi pi-spin pi-spinner" [attr.aria-label]="'common.loading' | t"></i>
        }
      </div>
      @if (error()) {
        <p-message severity="error">{{ 'errors.loadFailed' | t }}</p-message>
      }
      <div class="cols">
        <section>
          <h3>{{ 'assets.impact.dependencies' | t }}</h3>
          <p class="muted small">{{ 'assets.impact.dependenciesHint' | t }}</p>
          <ng-container *ngTemplateOutlet="list; context: { $implicit: rows().dependencies }" />
        </section>
        <section>
          <h3>{{ 'assets.impact.dependents' | t }}</h3>
          <p class="muted small">{{ 'assets.impact.dependentsHint' | t }}</p>
          <ng-container *ngTemplateOutlet="list; context: { $implicit: rows().dependents }" />
        </section>
      </div>
    </div>

    <ng-template #list let-items>
      <ul class="impact">
        @for (r of items; track r.node.id) {
          <li [style.padding-left.rem]="(r.node.depth - 1) * 1.1">
            <a [routerLink]="['/assets', r.node.id]">{{ r.node.name }}</a>
            <span class="muted small">
              {{ catalog.typeName(r.node.type_key) }} · {{ i18n.status(r.node.status) }}
              @if (r.node.criticality) {
                · {{ i18n.criticality(r.node.criticality) }}
              }
              @if (r.via.length) {
                · {{ r.via.join(', ') }}
              }
            </span>
          </li>
        } @empty {
          <li class="muted">{{ 'assets.impact.none' | t }}</li>
        }
      </ul>
    </ng-template>
  `,
  styles: `
    .cols {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(18rem, 1fr));
      gap: 1rem;
    }
    .impact {
      list-style: none;
      margin: 0.5rem 0 0;
      padding: 0;
      li {
        display: flex;
        flex-wrap: wrap;
        gap: 0.4rem;
        align-items: baseline;
        padding-top: 0.2rem;
        padding-bottom: 0.2rem;
        border-bottom: 1px solid var(--p-content-border-color);
      }
    }
  `,
})
export class ImpactPanelComponent {
  private readonly assetsApi = inject(AssetsApi);
  protected readonly catalog = inject(Catalog);
  protected readonly i18n = inject(I18n);

  readonly assetId = input.required<string>();

  protected readonly depths = [1, 2, 3, 4, 5, 6];
  protected readonly depth = signal(3);
  protected readonly impact = signal<Impact>({ nodes: [], edges: [] });
  protected readonly loading = signal(false);
  protected readonly error = signal(false);
  protected readonly rows = computed(() => impactRows(this.impact()));
  private seq = 0;

  constructor() {
    effect(() => {
      const id = this.assetId();
      const depth = this.depth();
      untracked(() => void this.load(id, depth));
    });
  }

  private async load(id: string, depth: number): Promise<void> {
    const seq = ++this.seq;
    this.loading.set(true);
    this.error.set(false);
    try {
      const impact = await this.assetsApi.impact(id, depth, { silent: true });
      if (seq === this.seq) this.impact.set(impact);
    } catch {
      if (seq === this.seq) this.error.set(true);
    } finally {
      if (seq === this.seq) this.loading.set(false);
    }
  }
}
