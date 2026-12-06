import { Component, inject, input, output } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ButtonModule } from 'primeng/button';
import { TableModule } from 'primeng/table';
import { TagModule } from 'primeng/tag';
import { AssetConnectorLink, AssetSources } from '../../api/models';
import { CanDirective } from '../../core/auth/can.directive';
import { Session } from '../../core/auth/session.service';
import { Catalog } from '../../core/catalog.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { ContextListComponent } from '../connectors/context-list.component';

/** Connector links of an asset (`GET /assets/{id}/sources`): connector, external id, first/last seen, stale state. */
@Component({
  selector: 'app-sources-panel',
  imports: [RouterLink, ButtonModule, TableModule, TagModule, CanDirective, TranslatePipe, ContextListComponent],
  template: `
    <section class="panel" data-testid="sources-panel">
      <h2 class="panel-title">{{ 'assets.sourcesPanel.title' | t }}</h2>
      @if (sources(); as s) {
        @if (s.stale) {
          <p class="small"><i class="pi pi-clock" aria-hidden="true"></i> {{ 'assets.stale.explain' | t }}</p>
        }
        <p-table [value]="s.links" styleClass="dense" data-testid="sources-table">
          <ng-template #header>
            <tr>
              <th scope="col">{{ 'connectors.review.connector' | t }}</th>
              <th scope="col">{{ 'connectors.externalId' | t }}</th>
              <th scope="col">{{ 'assets.sourcesPanel.firstSeen' | t }}</th>
              <th scope="col">{{ 'connectors.lastSeen' | t }}</th>
              <th scope="col">{{ 'connectors.stale' | t }}</th>
              <th scope="col">{{ 'connectors.context' | t }}</th>
              <th scope="col"><span class="sr-only">{{ 'common.actions' | t }}</span></th>
            </tr>
          </ng-template>
          <ng-template #body let-l>
            <tr [attr.data-link]="l.connector.id + ':' + l.external_id">
              <td>
                @if (canReadConnectors()) {
                  <a [routerLink]="['/connectors', l.connector.id]">{{ l.connector.name }}</a>
                } @else {
                  {{ l.connector.name }}
                }
                <div class="muted small">{{ l.connector.kind }} · {{ catalog.typeName(l.type_key) }}</div>
                @if (!l.connector.enabled) {
                  <p-tag severity="secondary" [value]="'common.disabled' | t" />
                }
                @if (!l.connector.kind_available) {
                  <p-tag severity="warn" [value]="'connectors.unavailable' | t" />
                }
              </td>
              <td class="mono small">{{ l.external_id }}</td>
              <td class="nowrap">{{ i18n.dateTime(l.first_seen_at) }}</td>
              <td class="nowrap">
                {{ i18n.dateTime(l.last_seen_at) }}
                @if (l.last_seen_run_id && canReadConnectors()) {
                  <div><a class="small" [routerLink]="['/connectors', l.connector.id, 'runs', l.last_seen_run_id]">{{ 'assets.sourcesPanel.run' | t }}</a></div>
                }
              </td>
              <td>
                @if (l.stale) {
                  <p-tag severity="warn" [value]="'assets.stale.badge' | t" data-testid="link-stale" />
                  @if (l.stale_since) {
                    <div class="muted small">{{ 'assets.stale.since' | t: { at: i18n.dateTime(l.stale_since) } }}</div>
                  }
                } @else {
                  <p-tag severity="success" [value]="'assets.sourcesPanel.reported' | t" />
                }
                @if (l.missed_runs) {
                  <div class="muted small">{{ 'assets.sourcesPanel.missed' | t: { n: l.missed_runs } }}</div>
                }
              </td>
              <td><app-context-list [context]="l.context" /></td>
              <td>
                @if (l.supports_refresh && !deleted()) {
                  <p-button
                    *can="'connectors:run'"
                    icon="pi pi-refresh"
                    [label]="'assets.sourcesPanel.refresh' | t"
                    size="small"
                    [text]="true"
                    [disabled]="!l.connector.enabled || !l.connector.kind_available"
                    (onClick)="refresh.emit(l)"
                    [attr.data-testid]="'source-refresh-' + l.connector.id"
                  />
                }
              </td>
            </tr>
          </ng-template>
          <ng-template #emptymessage>
            <tr>
              <td colspan="7" class="empty">{{ 'assets.sourcesPanel.empty' | t }}</td>
            </tr>
          </ng-template>
        </p-table>
      } @else {
        <p class="muted">{{ 'common.loading' | t }}</p>
      }
    </section>
  `,
})
export class SourcesPanelComponent {
  private readonly session = inject(Session);
  protected readonly catalog = inject(Catalog);
  protected readonly i18n = inject(I18n);

  readonly sources = input<AssetSources | null>(null);
  readonly deleted = input(false);
  readonly refresh = output<AssetConnectorLink>();

  protected canReadConnectors(): boolean {
    return this.session.has('connectors:read');
  }
}
