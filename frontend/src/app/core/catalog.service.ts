import { computed, inject, Injectable, signal } from '@angular/core';
import { TreeNode } from 'primeng/api';
import { DirectoryApi } from '../api/directory.api';
import { AssetType, OrgUnit, RelationType, TagInfo } from '../api/models';
import { TypesApi } from '../api/types.api';

/** PrimeIcons class for a type icon name (`server` → `pi pi-server`). */
export function iconClass(icon: string | null | undefined): string {
  if (!icon) return 'pi pi-box';
  return icon.startsWith('pi ') ? icon : `pi pi-${icon.replace(/^pi-/, '')}`;
}

/** Cached reference data: asset types, relation types, org units and tags. */
@Injectable({ providedIn: 'root' })
export class Catalog {
  private readonly typesApi = inject(TypesApi);
  private readonly directory = inject(DirectoryApi);

  readonly types = signal<AssetType[]>([]);
  readonly relationTypes = signal<RelationType[]>([]);
  readonly orgUnits = signal<OrgUnit[]>([]);
  readonly tags = signal<TagInfo[]>([]);

  readonly typeMap = computed(() => new Map(this.types().map((t) => [t.key, t])));
  readonly concreteTypes = computed(() => this.types().filter((t) => !t.is_abstract && t.enabled));

  private readonly loads = new Map<string, Promise<void>>();

  /** Single-flight cached load; a failed load is retried on the next call. */
  private cached<T>(name: string, force: boolean, fetch: () => Promise<{ items: T[] }>, target: { set(v: T[]): void }): Promise<void> {
    let load = this.loads.get(name);
    if (force || !load) {
      load = fetch().then(
        (r) => target.set(r.items),
        (e: unknown) => {
          this.loads.delete(name);
          throw e;
        },
      );
      this.loads.set(name, load);
    }
    return load;
  }

  loadTypes(force = false): Promise<void> {
    return this.cached('types', force, () => this.typesApi.list(), this.types);
  }

  loadRelationTypes(force = false): Promise<void> {
    return this.cached('relationTypes', force, () => this.typesApi.relationTypes(), this.relationTypes);
  }

  loadOrgUnits(force = false): Promise<void> {
    return this.cached('orgUnits', force, () => this.directory.orgUnits(), this.orgUnits);
  }

  loadTags(force = false): Promise<void> {
    return this.cached('tags', force, () => this.directory.tags(), this.tags);
  }

  type(key: string | null | undefined): AssetType | undefined {
    return key ? this.typeMap().get(key) : undefined;
  }

  typeName(key: string | null | undefined): string {
    return (key && this.typeMap().get(key)?.name) || key || '';
  }

  /** `key` and all its transitive subtypes. */
  descendants(key: string): string[] {
    const out: string[] = [];
    const visit = (k: string) => {
      out.push(k);
      for (const t of this.types()) if (t.parent_key === k) visit(t.key);
    };
    visit(key);
    return out;
  }

  /** True when `key` equals `ancestor` or inherits from it. */
  isA(key: string, ancestor: string): boolean {
    const t = this.type(key);
    return t ? t.lineage.includes(ancestor) : key === ancestor;
  }

  /** Types as a PrimeNG tree (roots = types without parent, sorted by name). */
  typeTree(filter: (t: AssetType) => boolean = () => true): TreeNode<AssetType>[] {
    const types = this.types().filter(filter);
    const keys = new Set(types.map((t) => t.key));
    const build = (parent: string | null): TreeNode<AssetType>[] =>
      types
        .filter((t) => (parent === null ? !t.parent_key || !keys.has(t.parent_key) : t.parent_key === parent))
        .sort((a, b) => a.name.localeCompare(b.name))
        .map((t) => {
          const children = build(t.key);
          return {
            key: t.key,
            label: t.name,
            data: t,
            icon: iconClass(t.icon),
            children,
            leaf: children.length === 0,
            expanded: true,
          };
        });
    return build(null);
  }

  orgUnitName(id: string | null | undefined): string {
    return (id && this.orgUnits().find((o) => o.id === id)?.name) || '';
  }
}
