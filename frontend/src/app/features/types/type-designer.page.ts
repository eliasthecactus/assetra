import { Component, computed, inject, OnInit, signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { ConfirmationService, MessageService, PrimeTemplate, TreeNode } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { MessageModule } from 'primeng/message';
import { TableModule } from 'primeng/table';
import { TabsModule } from 'primeng/tabs';
import { TagModule } from 'primeng/tag';
import { TreeModule, TreeNodeSelectEvent } from 'primeng/tree';
import { AssetType, EffectiveField } from '../../api/models';
import { TypesApi } from '../../api/types.api';
import { CanDirective } from '../../core/auth/can.directive';
import { Session } from '../../core/auth/session.service';
import { Catalog, iconClass } from '../../core/catalog.service';
import { ConfigStatusService } from '../../core/config-status.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { fieldLabel } from '../../schema-ui/attributes-form';
import { ManagedBadgeComponent, ManagedWarningComponent } from '../../ui/config/managed-badge.component';
import { RelationTypesComponent } from './relation-types.component';
import { TypeEditorComponent } from './type-editor.component';
import { buildTypeTree, findNode } from './type-model';

type Tab = 'types' | 'relations';
type Mode = 'view' | 'new' | 'edit';

/** Type designer: type tree, type details, create/edit types and fields, relation types. */
@Component({
  selector: 'app-type-designer-page',
  imports: [
    RouterLink,
    PrimeTemplate,
    ButtonModule,
    MessageModule,
    TableModule,
    TabsModule,
    TagModule,
    TreeModule,
    CanDirective,
    TranslatePipe,
    RelationTypesComponent,
    TypeEditorComponent,
    ManagedBadgeComponent,
    ManagedWarningComponent,
  ],
  templateUrl: './type-designer.page.html',
  styleUrl: './type-designer.page.scss',
})
export class TypeDesignerPage implements OnInit {
  private readonly api = inject(TypesApi);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly confirm = inject(ConfirmationService);
  private readonly toast = inject(MessageService);
  private readonly session = inject(Session);
  private readonly config = inject(ConfigStatusService);
  protected readonly catalog = inject(Catalog);
  protected readonly i18n = inject(I18n);

  private readonly params = toSignal(this.route.queryParamMap, {
    initialValue: this.route.snapshot.queryParamMap,
  });
  protected readonly tab = computed<Tab>(() => (this.params().get('tab') === 'relations' ? 'relations' : 'types'));
  protected readonly selectedKey = computed(() => this.params().get('type'));
  protected readonly mode = computed<Mode>(() => {
    const m = this.params().get('mode');
    if (!this.session.has('types:write')) return 'view';
    return m === 'new' || m === 'edit' ? m : 'view';
  });
  protected readonly newParent = computed(() => this.params().get('parent'));

  protected readonly types = signal<AssetType[]>([]);
  protected readonly loading = signal(true);
  protected readonly loadError = signal(false);
  protected readonly tree = computed(() => buildTypeTree(this.types()));
  protected readonly selected = computed(() => this.types().find((t) => t.key === this.selectedKey()) ?? null);
  protected readonly selectedNode = computed<TreeNode<AssetType> | null>(() => findNode(this.tree(), this.selectedKey()));
  protected readonly canDelete = computed(() => {
    const t = this.selected();
    return !!t && t.editable && t.asset_count === 0 && t.subtypes.length === 0;
  });

  async ngOnInit(): Promise<void> {
    // Administrators see what assetra.yaml defines; everyone else gets a silent 403 and no badges.
    void this.config.load();
    await this.load();
  }

  private async load(): Promise<void> {
    this.loading.set(true);
    this.loadError.set(false);
    try {
      const res = await this.api.list(true);
      this.types.set(res.items);
    } catch {
      this.loadError.set(true);
    } finally {
      this.loading.set(false);
    }
  }

  protected icon(t: AssetType): string {
    return iconClass(t.icon);
  }

  protected typeName(key: string | null): string {
    if (!key) return '';
    return this.types().find((t) => t.key === key)?.name ?? key;
  }

  protected label(f: EffectiveField): string {
    return fieldLabel(f);
  }

  protected flags(f: EffectiveField): string[] {
    const out: string[] = [];
    if (f.required) out.push(this.i18n.t('types.field.required'));
    if (f.unique) out.push(this.i18n.t('types.field.unique'));
    if (f.many) out.push(this.i18n.t('types.field.many'));
    if (f.ai_excluded) out.push(this.i18n.t('types.field.aiExcluded'));
    return out;
  }

  private navigate(params: Record<string, string | null>): void {
    void this.router.navigate([], { relativeTo: this.route, queryParams: params, queryParamsHandling: 'merge' });
  }

  protected setTab(value: string | number | undefined): void {
    this.navigate({ tab: value === 'relations' ? 'relations' : null, mode: null, parent: null });
  }

  protected onSelect(event: TreeNodeSelectEvent): void {
    const key = event.node.key;
    if (key) this.navigate({ type: key, mode: null, parent: null });
  }

  protected newType(parent: string | null = null): void {
    this.navigate({ mode: 'new', parent, type: null });
  }

  protected edit(): void {
    this.navigate({ mode: 'edit', parent: null });
  }

  protected closeEditor(): void {
    this.navigate({ mode: null, parent: null });
  }

  protected async onSaved(key: string): Promise<void> {
    await this.load();
    this.navigate({ type: key, mode: null, parent: null });
  }

  protected remove(): void {
    const t = this.selected();
    if (!t) return;
    this.confirm.confirm({
      header: this.i18n.t('common.confirmTitle'),
      message: `${this.i18n.t('common.deleteConfirm', { name: t.name })} ${this.i18n.t('common.irreversible')}`,
      icon: 'pi pi-exclamation-triangle',
      acceptLabel: this.i18n.t('common.delete'),
      rejectLabel: this.i18n.t('common.cancel'),
      acceptButtonProps: { severity: 'danger' },
      rejectButtonProps: { severity: 'secondary', text: true },
      accept: () => void this.doRemove(t),
    });
  }

  private async doRemove(t: AssetType): Promise<void> {
    try {
      await this.api.delete(t.key);
    } catch {
      // The global error handler shows why (assets or subtypes exist).
      return;
    }
    this.toast.add({ severity: 'success', summary: this.i18n.t('common.deleted'), life: 3000 });
    await Promise.all([this.load(), this.catalog.loadTypes(true)]);
    this.navigate({ type: t.parent_key, mode: null });
  }
}
