import { Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { ConfirmationService, MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { DialogModule } from 'primeng/dialog';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { MultiSelectModule } from 'primeng/multiselect';
import { SelectModule } from 'primeng/select';
import { TableModule } from 'primeng/table';
import { TagModule } from 'primeng/tag';
import { TooltipModule } from 'primeng/tooltip';
import { map } from 'rxjs';
import { AssetsApi } from '../../api/assets.api';
import { ConnectorsApi } from '../../api/connectors.api';
import { DirectoryApi } from '../../api/directory.api';
import { Asset, BulkOperation, ConnectorInstance, CRITICALITIES, DEFAULT_STATUSES, EffectiveField, SavedView } from '../../api/models';
import { CanDirective } from '../../core/auth/can.directive';
import { Session } from '../../core/auth/session.service';
import { Catalog, iconClass } from '../../core/catalog.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import { fieldLabel } from '../../schema-ui/attributes-form';
import { FieldValueComponent } from '../../schema-ui/field-value.component';
import {
  activeFilterCount,
  combinedFilter,
  emptyListState,
  ListState,
  listStateToParams,
  listStateToQuery,
  listStateToView,
  nextSort,
  PAGE_SIZES,
  parseListState,
  sameQuery,
  viewToListState,
} from '../../schema-ui/list-state';
import { attributeColumns, attributeFields, ColumnDef, CORE_COLUMNS, DEFAULT_COLUMNS, resolveColumns } from './asset-columns';
import { BulkEditDialogComponent, BulkEditResult } from './bulk-edit-dialog.component';

interface Option {
  label: string;
  value: string;
}

/** Generic asset list: URL-synced filters, column picker, saved views, cursor paging, bulk edit, export. */
@Component({
  selector: 'app-asset-list-page',
  imports: [
    FormsModule,
    RouterLink,
    ButtonModule,
    CheckboxModule,
    DialogModule,
    InputTextModule,
    MessageModule,
    MultiSelectModule,
    SelectModule,
    TableModule,
    TagModule,
    TooltipModule,
    CanDirective,
    TranslatePipe,
    FieldValueComponent,
    BulkEditDialogComponent,
  ],
  templateUrl: './asset-list.page.html',
  styleUrl: './asset-list.page.scss',
})
export class AssetListPage {
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly assetsApi = inject(AssetsApi);
  private readonly directory = inject(DirectoryApi);
  private readonly connectorsApi = inject(ConnectorsApi);
  private readonly confirm = inject(ConfirmationService);
  private readonly toast = inject(MessageService);
  protected readonly catalog = inject(Catalog);
  protected readonly session = inject(Session);
  protected readonly i18n = inject(I18n);

  protected readonly pageSizes = PAGE_SIZES.map((n) => ({ label: String(n), value: n }));
  protected readonly iconClass = iconClass;

  /** Single source of truth: the URL. */
  protected readonly state = toSignal(this.route.queryParams.pipe(map((p) => parseListState(p))), {
    initialValue: emptyListState(),
  });

  protected readonly items = signal<Asset[]>([]);
  protected readonly total = signal(0);
  protected readonly loading = signal(false);
  protected readonly loadError = signal<string | null>(null);
  protected readonly filterError = signal<string | null>(null);
  private readonly cursors = signal<(string | null)[]>([null]);
  protected readonly pageIndex = signal(0);
  private readonly nextCursor = signal<string | null>(null);
  protected readonly selection = signal<Asset[]>([]);
  protected readonly views = signal<SavedView[]>([]);
  protected readonly connectors = signal<ConnectorInstance[]>([]);
  protected readonly filtersOpen = signal(false);
  protected readonly saveViewOpen = signal(false);
  protected readonly bulkOpen = signal(false);
  protected readonly bulkBusy = signal(false);
  protected readonly bulkError = signal<string | null>(null);

  // Local text inputs (committed on Enter / debounce).
  protected qText = '';
  protected filterText = '';
  protected attrField: string | null = null;
  protected attrValue = '';
  protected viewName = '';
  protected viewShared = false;
  private qTimer: ReturnType<typeof setTimeout> | undefined;
  private loadSeq = 0;

  protected readonly attrFields = computed(() => attributeFields(this.catalog.types(), this.state().type));
  protected readonly columnIds = computed(() => this.state().columns ?? DEFAULT_COLUMNS);
  protected readonly columns = computed<ColumnDef[]>(() => resolveColumns(this.columnIds(), this.attrFields()));
  protected readonly columnOptions = computed(() => {
    this.i18n.lang();
    return [...CORE_COLUMNS, ...attributeColumns(this.attrFields())].map((c) => ({
      label: c.translate ? this.i18n.t(c.label) : c.label,
      value: c.id,
      group: c.field ? this.i18n.t('assets.attributesGroup') : this.i18n.t('assets.coreGroup'),
    }));
  });

  protected readonly typeOptions = computed<Option[]>(() => {
    const out: Option[] = [];
    const visit = (nodes: ReturnType<Catalog['typeTree']>, depth: number) => {
      for (const n of nodes) {
        out.push({ label: `${' '.repeat(depth)}${n.label}`, value: n.key! });
        visit(n.children ?? [], depth + 1);
      }
    };
    visit(this.catalog.typeTree((t) => t.enabled), 0);
    return out;
  });
  protected readonly statusOptions = computed<Option[]>(() => {
    this.i18n.lang();
    const type = this.catalog.type(this.state().type);
    return (type?.statuses?.length ? type.statuses : DEFAULT_STATUSES).map((s) => ({ label: this.i18n.status(s), value: s }));
  });
  protected readonly criticalityOptions = computed<Option[]>(() => {
    this.i18n.lang();
    return CRITICALITIES.map((c) => ({ label: this.i18n.criticality(c), value: c }));
  });
  protected readonly orgUnitOptions = computed<Option[]>(() =>
    this.catalog
      .orgUnits()
      .map((o) => ({ label: o.name, value: o.id }))
      .sort((a, b) => a.label.localeCompare(b.label)),
  );
  protected readonly staleOptions = computed<Option[]>(() => {
    this.i18n.lang();
    return [
      { value: 'true', label: this.i18n.t('assets.stale.only') },
      { value: 'false', label: this.i18n.t('assets.stale.notStale') },
    ];
  });
  protected readonly connectorOptions = computed<Option[]>(() => {
    const options = this.connectors().map((c) => ({ value: c.id, label: c.name }));
    const current = this.state().connector;
    // A connector from the URL that the list does not know (no connectors:read) still shows by id.
    if (current && !options.some((o) => o.value === current)) options.push({ value: current, label: current });
    return options;
  });
  protected readonly tagOptions = computed<Option[]>(() => this.catalog.tags().map((t) => ({ label: t.name, value: t.name })));
  protected readonly attrFieldOptions = computed<Option[]>(() =>
    this.attrFields().map((f) => ({ label: fieldLabel(f), value: f.name })),
  );
  protected readonly attrChips = computed(() =>
    Object.entries(this.state().attrs).map(([name, value]) => {
      const f = this.attrFields().find((x) => x.name === name);
      return { name, value, label: f ? fieldLabel(f) : name };
    }),
  );
  protected readonly viewOptions = computed(() =>
    this.views().map((v) => ({ label: v.shared ? `${v.name} (${this.i18n.t('assets.views.sharedShort')})` : v.name, value: v.id })),
  );
  protected readonly currentView = computed(() => this.views().find((v) => v.id === this.state().view) ?? null);
  protected readonly ownView = computed(() => {
    const v = this.currentView();
    return !!v && v.owner_id === this.session.me()?.id;
  });
  protected readonly activeFilters = computed(() => activeFilterCount(this.state()));
  protected readonly hasMore = computed(() => !!this.nextCursor());
  protected readonly rangeStart = computed(() => (this.items().length ? this.pageIndex() * this.state().limit + 1 : 0));
  protected readonly rangeEnd = computed(() => this.pageIndex() * this.state().limit + this.items().length);
  protected readonly canBulk = computed(() => this.session.has('assets:bulk'));

  protected readonly exportCsv = computed(() =>
    this.assetsApi.exportUrl('csv', { type: this.state().type, filter: combinedFilter(this.state()), q: this.state().q }),
  );
  protected readonly exportJson = computed(() =>
    this.assetsApi.exportUrl('json', { type: this.state().type, filter: combinedFilter(this.state()), q: this.state().q }),
  );

  /** Fields editable in bulk: those of the type filter, else the ones all selected assets' types share. */
  protected readonly bulkFields = computed<EffectiveField[]>(() => {
    const typeKey = this.state().type;
    if (typeKey) return this.catalog.type(typeKey)?.effective_fields ?? [];
    const sel = this.selection();
    if (!sel.length) return [];
    const lists = [...new Set(sel.map((a) => a.type_key))].map((k) => this.catalog.type(k)?.effective_fields ?? []);
    const [firstList, ...rest] = lists;
    return firstList.filter((f) => rest.every((l) => l.some((x) => x.name === f.name && x.type === f.type)));
  });

  constructor() {
    void this.catalog.loadTypes().catch(() => undefined);
    void this.catalog.loadOrgUnits().catch(() => undefined);
    void this.catalog.loadTags().catch(() => undefined);
    void this.loadViews();
    if (this.session.has('connectors:read')) {
      this.connectorsApi.list({}, { silent: true }).then(
        (r) => this.connectors.set(r.items),
        () => this.connectors.set([]),
      );
    }

    // A URL change that affects the rows → reset paging and reload.
    let previous: ListState | null = null;
    effect(() => {
      const state = this.state();
      untracked(() => {
        this.qText = state.q ?? '';
        this.filterText = state.filter ?? '';
        if (previous && sameQuery(previous, state)) return;
        previous = state;
        this.cursors.set([null]);
        this.pageIndex.set(0);
        this.selection.set([]);
        void this.load();
      });
    });
  }

  private async loadViews(): Promise<void> {
    try {
      this.views.set((await this.directory.views()).items);
    } catch {
      this.views.set([]);
    }
  }

  protected async load(): Promise<void> {
    const seq = ++this.loadSeq;
    const state = this.state();
    const cursor = this.cursors()[this.pageIndex()] ?? null;
    this.loading.set(true);
    this.loadError.set(null);
    this.filterError.set(null);
    try {
      const page = await this.assetsApi.list(listStateToQuery(state, cursor), { silent: true });
      if (seq !== this.loadSeq) return;
      this.items.set(page.items);
      this.total.set(page.total);
      this.nextCursor.set(page.next_cursor);
    } catch (err) {
      if (seq !== this.loadSeq) return;
      const p = problemOf(err);
      this.items.set([]);
      this.total.set(0);
      this.nextCursor.set(null);
      const msg = problemMessage(p) || p?.title || this.i18n.t('errors.loadFailed');
      if (p?.status === 422 && state.filter) {
        this.filterError.set(msg);
        this.filtersOpen.set(true);
      } else this.loadError.set(msg);
    } finally {
      if (seq === this.loadSeq) this.loading.set(false);
    }
  }

  /** Writes a new list state into the URL (the effect above reloads). */
  protected update(patch: Partial<ListState>, keepView = false): void {
    const next: ListState = { ...this.state(), ...patch };
    if (!keepView && !('view' in patch)) next.view = null;
    void this.router.navigate([], { relativeTo: this.route, queryParams: listStateToParams(next) });
  }

  protected onSearchInput(value: string): void {
    this.qText = value;
    clearTimeout(this.qTimer);
    this.qTimer = setTimeout(() => this.update({ q: value.trim() || null }), 350);
  }

  protected applyFilterExpression(): void {
    this.update({ filter: this.filterText.trim() || null });
  }

  protected addAttrFilter(): void {
    if (!this.attrField || !this.attrValue.trim()) return;
    this.update({ attrs: { ...this.state().attrs, [this.attrField]: this.attrValue.trim() } });
    this.attrField = null;
    this.attrValue = '';
  }

  protected removeAttrFilter(name: string): void {
    const attrs = { ...this.state().attrs };
    delete attrs[name];
    this.update({ attrs });
  }

  protected resetFilters(): void {
    const s = this.state();
    this.update({ ...emptyListState(), columns: s.columns, sort: s.sort, limit: s.limit });
  }

  protected setColumns(ids: string[]): void {
    this.update({ columns: ids.length ? ids : null }, true);
  }

  protected sortBy(col: string): void {
    this.update({ sort: nextSort(this.state().sort, col) }, true);
  }

  protected ariaSort(col: string): 'ascending' | 'descending' | 'none' {
    const s = this.state().sort;
    if (s === col) return 'ascending';
    if (s === `-${col}`) return 'descending';
    return 'none';
  }

  protected nextPage(): void {
    const cursor = this.nextCursor();
    if (!cursor) return;
    const cursors = this.cursors().slice(0, this.pageIndex() + 1);
    cursors.push(cursor);
    this.cursors.set(cursors);
    this.pageIndex.update((i) => i + 1);
    this.selection.set([]);
    void this.load();
  }

  protected prevPage(): void {
    if (this.pageIndex() === 0) return;
    this.pageIndex.update((i) => i - 1);
    this.selection.set([]);
    void this.load();
  }

  protected applyView(id: string | null): void {
    if (!id) {
      this.update({ view: null }, true);
      return;
    }
    const view = this.views().find((v) => v.id === id);
    if (!view) return;
    const next = viewToListState(view.query, view.id, this.state().limit);
    void this.router.navigate([], { relativeTo: this.route, queryParams: listStateToParams(next) });
  }

  protected openSaveView(): void {
    const v = this.currentView();
    this.viewName = this.ownView() && v ? v.name : '';
    this.viewShared = this.ownView() && v ? v.shared : false;
    this.saveViewOpen.set(true);
  }

  protected async saveView(asNew: boolean): Promise<void> {
    const name = this.viewName.trim();
    if (!name) return;
    const query = listStateToView(this.state());
    const shared = this.canBulk() && this.viewShared;
    const current = this.currentView();
    const view =
      !asNew && current && this.ownView()
        ? await this.directory.updateView(current.id, { name, query, shared })
        : await this.directory.createView({ name, query, shared });
    this.saveViewOpen.set(false);
    await this.loadViews();
    this.update({ view: view.id }, true);
    this.toast.add({ severity: 'success', summary: this.i18n.t('assets.views.saved', { name }), life: 3000 });
  }

  protected deleteView(): void {
    const view = this.currentView();
    if (!view) return;
    this.confirm.confirm({
      header: this.i18n.t('common.confirmTitle'),
      message: this.i18n.t('assets.views.deleteConfirm', { name: view.name }),
      icon: 'pi pi-trash',
      acceptButtonProps: { severity: 'danger', label: this.i18n.t('common.delete') },
      rejectButtonProps: { severity: 'secondary', text: true, label: this.i18n.t('common.cancel') },
      accept: async () => {
        await this.directory.deleteView(view.id);
        await this.loadViews();
        this.update({ view: null }, true);
      },
    });
  }

  protected bulkDelete(): void {
    const selected = this.selection();
    if (!selected.length) return;
    this.confirm.confirm({
      header: this.i18n.t('assets.bulk.deleteTitle'),
      message: this.i18n.t('assets.bulk.deleteConfirm', { n: selected.length }),
      icon: 'pi pi-trash',
      acceptButtonProps: { severity: 'danger', label: this.i18n.t('common.delete') },
      rejectButtonProps: { severity: 'secondary', text: true, label: this.i18n.t('common.cancel') },
      accept: () => {
        const ops: BulkOperation[] = selected.map((a) => ({ op: 'delete', id: a.id }));
        void this.runBulk(ops, '', 'assets.bulk.deleted');
      },
    });
  }

  protected async applyBulkEdit(result: BulkEditResult): Promise<void> {
    const ops: BulkOperation[] = this.selection().map((a) => {
      const data = { ...result.patch };
      if (result.addTags.length || result.removeTags.length) {
        const names = new Set(a.tags.map((t) => t.name));
        for (const t of result.addTags) names.add(t);
        for (const t of result.removeTags) names.delete(t);
        data.tags = [...names];
      }
      return { op: 'update', id: a.id, version: a.version, data };
    });
    const ok = await this.runBulk(ops, result.reason, 'assets.bulk.updated');
    if (ok) this.bulkOpen.set(false);
  }

  private async runBulk(ops: BulkOperation[], reason: string, doneKey: string): Promise<boolean> {
    this.bulkBusy.set(true);
    this.bulkError.set(null);
    try {
      const res = await this.assetsApi.bulk(ops, reason, { silent: true });
      this.toast.add({ severity: 'success', summary: this.i18n.t(doneKey, { n: res.results.length }), life: 4000 });
      this.selection.set([]);
      await this.load();
      return true;
    } catch (err) {
      const p = problemOf(err);
      const names = this.selection();
      const lines = (p?.errors ?? []).map((e) => {
        const asset = e.index != null ? names[e.index] : undefined;
        return `${asset ? asset.name : e.index != null ? `#${e.index + 1}` : ''}${e.field ? ` (${e.field})` : ''}: ${e.message}`;
      });
      const msg = lines.length ? lines.slice(0, 8).join('\n') : problemMessage(p) || p?.title || this.i18n.t('errors.generic');
      this.bulkError.set(msg);
      if (!this.bulkOpen()) this.toast.add({ severity: 'error', summary: this.i18n.t('assets.bulk.failed'), detail: msg, life: 8000 });
      return false;
    } finally {
      this.bulkBusy.set(false);
    }
  }

  protected attrValueOf(asset: Asset, col: ColumnDef): unknown {
    return col.field ? asset.attributes[col.field.name] : null;
  }

  protected isRedacted(asset: Asset, col: ColumnDef): boolean {
    return !!col.field && asset.redacted_fields.includes(col.field.name);
  }

  protected severity(c: string | null): 'secondary' | 'info' | 'warn' | 'danger' {
    switch (c) {
      case 'very_high':
        return 'danger';
      case 'high':
        return 'warn';
      case 'medium':
        return 'info';
      default:
        return 'secondary';
    }
  }

  protected orgUnitName(id: string): string {
    return this.catalog.orgUnitName(id) || id;
  }
}
