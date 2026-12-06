import { JsonPipe } from '@angular/common';
import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { ConfirmationService, MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { DialogModule } from 'primeng/dialog';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { TabsModule } from 'primeng/tabs';
import { TagModule } from 'primeng/tag';
import { AssetsApi } from '../../api/assets.api';
import { Asset, AssetConnectorLink, AssetSources, EffectiveField, FieldProvenance } from '../../api/models';
import { ConnectorsApi } from '../../api/connectors.api';
import { CanDirective } from '../../core/auth/can.directive';
import { Session } from '../../core/auth/session.service';
import { Catalog, iconClass } from '../../core/catalog.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import { startRun } from '../connectors/run-actions';
import { fieldLabel, groupFields } from '../../schema-ui/attributes-form';
import { FieldValueComponent } from '../../schema-ui/field-value.component';
import { ProtectionPanelComponent } from '../isms/protection-panel.component';
import { HistoryPanelComponent } from './history-panel.component';
import { ImpactPanelComponent } from './impact-panel.component';
import { RelationsPanelComponent } from './relations-panel.component';
import { FieldLockComponent } from './field-lock.component';
import { SourceBadgeComponent } from './source-badge.component';
import { SourcesPanelComponent } from './sources-panel.component';

export type DetailTab = 'attributes' | 'relations' | 'impact' | 'history' | 'protection' | 'sources';
const TABS: DetailTab[] = ['attributes', 'relations', 'impact', 'history', 'protection', 'sources'];

/** Lock key of a displayed core field (`Asset.sources` keys). */
const LOCK_KEYS: Record<string, string> = { owner: 'owner_id', org_unit: 'org_unit_id', location: 'location_id' };

interface LockDraft {
  field: string;
  label: string;
  lock: boolean;
  reason: string;
}

/** Generic asset detail: attributes with sources, relations, impact, history and ISMS protection. */
@Component({
  selector: 'app-asset-detail-page',
  imports: [
    JsonPipe,
    FormsModule,
    RouterLink,
    ButtonModule,
    DialogModule,
    InputTextModule,
    MessageModule,
    TabsModule,
    TagModule,
    CanDirective,
    TranslatePipe,
    FieldValueComponent,
    SourceBadgeComponent,
    FieldLockComponent,
    SourcesPanelComponent,
    RelationsPanelComponent,
    ImpactPanelComponent,
    HistoryPanelComponent,
    ProtectionPanelComponent,
  ],
  templateUrl: './asset-detail.page.html',
  styles: `
    .head-meta {
      display: flex;
      gap: 0.5rem;
      flex-wrap: wrap;
      align-items: center;
    }
    .tags {
      display: flex;
      gap: 0.75rem;
      flex-wrap: wrap;
    }
    .attr-groups {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(22rem, 1fr));
      gap: 1rem;
      align-items: start;
    }
    .conf {
      margin-left: 0.35rem;
      color: var(--p-text-muted-color);
      font-size: 0.8rem;
    }
  `,
})
export class AssetDetailPage {
  private readonly assetsApi = inject(AssetsApi);
  private readonly connectorsApi = inject(ConnectorsApi);
  private readonly router = inject(Router);
  private readonly confirm = inject(ConfirmationService);
  private readonly toast = inject(MessageService);
  protected readonly catalog = inject(Catalog);
  protected readonly session = inject(Session);
  protected readonly i18n = inject(I18n);

  /** Route param and `?tab=` query param (component input binding). */
  readonly id = input.required<string>();
  readonly tab = input<string | undefined>();

  protected readonly asset = signal<Asset | null>(null);
  protected readonly loading = signal(true);
  protected readonly notFound = signal(false);
  protected readonly loadError = signal<string | null>(null);
  protected readonly historyRevision = signal(0);
  protected readonly deleteOpen = signal(false);
  protected readonly busy = signal(false);
  protected deleteReason = '';
  protected readonly sources = signal<AssetSources | null>(null);
  protected readonly lockDraft = signal<LockDraft | null>(null);
  protected readonly lockBusy = signal(false);
  protected readonly lockError = signal<string | null>(null);
  /** Newest `stale_since` of the asset's links (stale assets only). */
  protected readonly staleSince = computed(() => {
    const links = this.sources()?.links ?? [];
    const since = links.map((l) => l.stale_since).filter((s): s is string => !!s).sort();
    return since.at(-1) ?? null;
  });
  protected readonly iconClass = iconClass;

  protected readonly type = computed(() => this.catalog.type(this.asset()?.type_key));
  protected readonly groups = computed(() => groupFields(this.type()?.effective_fields ?? []));
  /** Attributes stored on the asset that the type no longer defines. */
  protected readonly orphanAttributes = computed(() => {
    const a = this.asset();
    if (!a) return [];
    const known = new Set((this.type()?.effective_fields ?? []).map((f) => f.name));
    return Object.keys(a.attributes)
      .filter((k) => !known.has(k))
      .map((name) => ({ name, value: a.attributes[name] }));
  });
  protected readonly showHistory = computed(() => this.session.hasAny(['history:read', 'history.own:read']));
  protected readonly showProtection = computed(() => this.session.moduleEnabled('isms') && this.session.has('isms:read'));
  protected readonly canWrite = computed(() => this.session.has('assets:write') && !this.asset()?.deleted_at);
  protected readonly activeTab = computed<DetailTab>(() => {
    const t = this.tab() as DetailTab | undefined;
    if (!t || !TABS.includes(t)) return 'attributes';
    if (t === 'history' && !this.showHistory()) return 'attributes';
    if (t === 'protection' && !this.showProtection()) return 'attributes';
    return t;
  });

  constructor() {
    void this.catalog.loadTypes().catch(() => undefined);
    effect(() => {
      const id = this.id();
      untracked(() => void this.load(id));
    });
  }

  protected async load(id: string): Promise<void> {
    this.loading.set(true);
    this.notFound.set(false);
    this.loadError.set(null);
    try {
      this.asset.set(await this.assetsApi.get(id, { silent: true }));
      void this.loadSources(id);
    } catch (err) {
      const p = problemOf(err);
      this.asset.set(null);
      if (p?.status === 404) this.notFound.set(true);
      else this.loadError.set(problemMessage(p) || p?.title || this.i18n.t('errors.loadFailed'));
    } finally {
      this.loading.set(false);
    }
  }

  /** Connector links and provenance; missing on backends before 1.2 (the panel then shows nothing). */
  protected async loadSources(id: string): Promise<void> {
    try {
      this.sources.set(await this.assetsApi.sources(id, { silent: true }));
    } catch {
      this.sources.set({ stale: this.asset()?.stale ?? false, links: [], fields: this.asset()?.sources ?? {} });
    }
  }

  protected selectTab(tab: string | number | undefined): void {
    void this.router.navigate([], { queryParams: { tab: tab === 'attributes' ? null : tab }, queryParamsHandling: 'merge', replaceUrl: true });
  }

  protected label(f: EffectiveField): string {
    return fieldLabel(f);
  }

  protected source(key: string): FieldProvenance | undefined {
    const sources = this.asset()?.sources ?? {};
    return sources[key] ?? sources[`${key}_id`];
  }

  protected lockKey(key: string): string {
    return LOCK_KEYS[key] ?? key;
  }

  protected openLock(field: string, label: string, lock: boolean): void {
    this.lockError.set(null);
    this.lockDraft.set({ field: this.lockKey(field), label, lock, reason: '' });
  }

  protected async applyLock(): Promise<void> {
    const a = this.asset();
    const d = this.lockDraft();
    if (!a || !d) return;
    this.lockBusy.set(true);
    this.lockError.set(null);
    try {
      const reason = d.reason.trim() || null;
      const body = d.lock ? { lock: [d.field], reason } : { unlock: [d.field], reason };
      this.asset.set(await this.assetsApi.locks(a.id, body, { silent: true }));
      this.lockDraft.set(null);
      this.historyRevision.update((n) => n + 1);
      this.toast.add({
        severity: 'success',
        summary: this.i18n.t(d.lock ? 'assets.locks.locked' : 'assets.locks.unlocked', { field: d.label }),
        life: 3000,
      });
    } catch (err) {
      const p = problemOf(err);
      this.lockError.set(problemMessage(p) || p?.title || this.i18n.t('errors.generic'));
    } finally {
      this.lockBusy.set(false);
    }
  }

  /** Partial run of the connector limited to this asset (kinds with `supports_partial`). */
  protected async refreshFrom(link: AssetConnectorLink): Promise<void> {
    const a = this.asset();
    if (!a) return;
    await startRun(this.connectorsApi, this.toast, this.i18n, link.connector, false, { asset_ids: [a.id] });
  }

  protected isRedacted(name: string): boolean {
    return this.asset()?.redacted_fields.includes(name) ?? false;
  }

  protected criticalitySeverity(c: string | null): 'secondary' | 'info' | 'warn' | 'danger' {
    return c === 'very_high' ? 'danger' : c === 'high' ? 'warn' : c === 'medium' ? 'info' : 'secondary';
  }

  protected async doDelete(): Promise<void> {
    const a = this.asset();
    if (!a) return;
    this.busy.set(true);
    try {
      await this.assetsApi.delete(a.id, this.deleteReason.trim() || undefined);
      this.deleteOpen.set(false);
      this.deleteReason = '';
      this.toast.add({ severity: 'success', summary: this.i18n.t('assets.deletedToast', { name: a.name }), life: 4000 });
      await this.load(a.id);
      this.historyRevision.update((n) => n + 1);
    } finally {
      this.busy.set(false);
    }
  }

  protected async restore(): Promise<void> {
    const a = this.asset();
    if (!a) return;
    this.busy.set(true);
    try {
      this.asset.set(await this.assetsApi.restore(a.id));
      this.historyRevision.update((n) => n + 1);
      this.toast.add({ severity: 'success', summary: this.i18n.t('assets.restoredToast', { name: a.name }), life: 4000 });
    } finally {
      this.busy.set(false);
    }
  }

  protected purge(): void {
    const a = this.asset();
    if (!a) return;
    this.confirm.confirm({
      header: this.i18n.t('assets.purgeTitle'),
      message: `${this.i18n.t('assets.purgeConfirm', { name: a.name })} ${this.i18n.t('common.irreversible')}`,
      icon: 'pi pi-exclamation-triangle',
      acceptButtonProps: { severity: 'danger', label: this.i18n.t('assets.purge') },
      rejectButtonProps: { severity: 'secondary', text: true, label: this.i18n.t('common.cancel') },
      accept: async () => {
        await this.assetsApi.delete(a.id, undefined, true);
        this.toast.add({ severity: 'success', summary: this.i18n.t('assets.purgedToast', { name: a.name }), life: 4000 });
        await this.router.navigate(['/assets'], { queryParams: { type: a.type_key } });
      },
    });
  }
}
