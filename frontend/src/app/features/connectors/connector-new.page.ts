import { Component, effect, inject, input, signal, untracked } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { ButtonModule } from 'primeng/button';
import { MessageModule } from 'primeng/message';
import { TagModule } from 'primeng/tag';
import { ConnectorsApi } from '../../api/connectors.api';
import { ConnectorInstance, ConnectorKind } from '../../api/models';
import { CanDirective } from '../../core/auth/can.directive';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import { ConnectorFormComponent } from './connector-form.component';

/** `/connectors/new?kind=`: kind picker, then the generic create form of the chosen kind. */
@Component({
  selector: 'app-connector-new-page',
  imports: [RouterLink, ButtonModule, MessageModule, TagModule, CanDirective, TranslatePipe, ConnectorFormComponent],
  template: `
    <section class="page">
      <nav class="small" [attr.aria-label]="'connectors.breadcrumb' | t">
        <a routerLink="/connectors">{{ 'connectors.title' | t }}</a>
        <span aria-hidden="true"> / </span>
        <span>{{ 'connectors.new' | t }}</span>
      </nav>
      @if (selected(); as k) {
        <header class="page-header">
          <div class="title">
            <h1>{{ 'connectors.newOfKind' | t: { kind: k.name } }}</h1>
          </div>
          <div class="actions">
            <a class="p-button p-component p-button-secondary p-button-text" routerLink="/connectors/new">{{ 'connectors.otherKind' | t }}</a>
          </div>
        </header>
        <p class="muted">{{ k.description }}</p>
        <app-connector-form [kind]="k" (saved)="onSaved($event)" (cancelled)="back()" />
      } @else {
        <header class="page-header">
          <div class="title"><h1>{{ 'connectors.pickKind' | t }}</h1></div>
        </header>
        @if (error()) {
          <p-message severity="error" [text]="error()!" />
        }
        @if (loading()) {
          <p class="muted">{{ 'common.loading' | t }}</p>
        }
        <ul class="kinds" data-testid="kind-picker">
          @for (k of kinds(); track k.key) {
            <li class="panel kind" [class.unavailable]="!k.available" [attr.data-kind]="k.key">
              <div class="row">
                <h2>{{ k.name }}</h2>
                <span class="muted small mono">{{ k.key }} · {{ k.module }} {{ k.version }}</span>
                @if (!k.available) {
                  <p-tag severity="warn" [value]="'connectors.unavailable' | t" />
                }
              </div>
              <p class="small">{{ k.description }}</p>
              <p class="muted small">{{ k.outbound_summary }}</p>
              <div class="muted small">
                {{ 'connectors.writes' | t }}
                @for (t of k.targets; track t.type_key; let last = $last) {
                  {{ t.type_name }}{{ last ? '' : ', ' }}
                }
              </div>
              @if (k.available) {
                <p-button [label]="'connectors.choose' | t" icon="pi pi-arrow-right" iconPos="right" size="small" (onClick)="choose(k)" [attr.data-testid]="'kind-' + k.key" />
              } @else {
                <p class="small">
                  {{ 'connectors.unavailableHint' | t: { module: k.module } }}
                  <a *can="'admin.modules:manage'" routerLink="/admin/modules">{{ 'nav.modules' | t }}</a>
                </p>
              }
            </li>
          } @empty {
            @if (!loading()) {
              <li class="muted">{{ 'connectors.noKinds' | t }}</li>
            }
          }
        </ul>
      }
    </section>
  `,
  styles: `
    .kinds {
      list-style: none;
      margin: 0;
      padding: 0;
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(20rem, 1fr));
      gap: 1rem;
    }
    .kind {
      display: flex;
      flex-direction: column;
      gap: 0.4rem;
      align-items: flex-start;
      h2 {
        font-size: 1.05rem;
      }
      p {
        margin: 0;
      }
      &.unavailable {
        opacity: 0.75;
      }
    }
  `,
})
export class ConnectorNewPage {
  private readonly api = inject(ConnectorsApi);
  private readonly router = inject(Router);
  private readonly i18n = inject(I18n);

  /** `?kind=` (component input binding). */
  readonly kind = input<string | undefined>();

  protected readonly kinds = signal<ConnectorKind[]>([]);
  protected readonly selected = signal<ConnectorKind | null>(null);
  protected readonly loading = signal(true);
  protected readonly error = signal<string | null>(null);

  constructor() {
    effect(() => {
      const key = this.kind();
      untracked(() => void this.load(key ?? null));
    });
  }

  private async load(key: string | null): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      if (key) {
        const kind = await this.api.kind(key, { silent: true });
        if (!kind.available) {
          this.selected.set(null);
          this.error.set(this.i18n.t('connectors.unavailableHint', { module: kind.module }));
          this.kinds.set([kind]);
        } else this.selected.set(kind);
      } else {
        this.selected.set(null);
        this.kinds.set((await this.api.kinds(true, { silent: true })).items);
      }
    } catch (err) {
      const p = problemOf(err);
      this.selected.set(null);
      this.error.set(p?.status === 404 ? this.i18n.t('connectors.kindNotFound', { kind: key ?? '' }) : problemMessage(p) || this.i18n.t('errors.loadFailed'));
      if (key) this.kinds.set((await this.api.kinds(true, { silent: true }).catch(() => ({ items: [] }))).items);
    } finally {
      this.loading.set(false);
    }
  }

  protected choose(k: ConnectorKind): void {
    void this.router.navigate(['/connectors/new'], { queryParams: { kind: k.key } });
  }

  protected onSaved(c: ConnectorInstance): void {
    void this.router.navigate(['/connectors', c.id]);
  }

  protected back(): void {
    void this.router.navigate(['/connectors']);
  }
}
