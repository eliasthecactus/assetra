import { Component, computed, inject, input, model, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { AutoCompleteCompleteEvent, AutoCompleteModule } from 'primeng/autocomplete';
import { MultiSelectModule } from 'primeng/multiselect';
import { AssetsApi } from '../../api/assets.api';
import { Scope } from '../../api/models';
import { Catalog } from '../../core/catalog.service';
import { TranslatePipe } from '../../core/i18n/i18n.service';
import { RefCache } from '../../schema-ui/ref-cache.service';
import { emptyScope, normalizeScope } from './scope';

interface LocationOption {
  id: string;
  name: string;
}

/**
 * Editor for a role scope (types, org units, locations, tags). All non-empty dimensions must match;
 * an empty scope means unrestricted. Two-way binding: `[(value)]`.
 */
@Component({
  selector: 'app-scope-editor',
  imports: [FormsModule, AutoCompleteModule, MultiSelectModule, TranslatePipe],
  template: `
    <fieldset class="group">
      <legend>{{ legend() || ('admin.scope.title' | t) }}</legend>
      <p class="help muted small">{{ 'admin.scope.help' | t }}</p>
      <div class="form-grid">
        <div class="field">
          <label [for]="idPrefix() + '-types'">{{ 'admin.scope.types' | t }}</label>
          <p-multiselect
            [inputId]="idPrefix() + '-types'"
            [options]="typeOptions()"
            optionLabel="label"
            optionValue="value"
            [ngModel]="current().types"
            (ngModelChange)="patch('types', $event)"
            display="chip"
            [filter]="true"
            [placeholder]="'common.any' | t"
            appendTo="body"
            [fluid]="true"
          />
        </div>
        <div class="field">
          <label [for]="idPrefix() + '-org'">{{ 'admin.scope.orgUnits' | t }}</label>
          <p-multiselect
            [inputId]="idPrefix() + '-org'"
            [options]="catalog.orgUnits()"
            optionLabel="name"
            optionValue="id"
            [ngModel]="current().org_units"
            (ngModelChange)="patch('org_units', $event)"
            display="chip"
            [filter]="true"
            [placeholder]="'common.any' | t"
            appendTo="body"
            [fluid]="true"
          />
        </div>
        <div class="field">
          <label [for]="idPrefix() + '-loc'">{{ 'admin.scope.locations' | t }}</label>
          <p-autocomplete
            [inputId]="idPrefix() + '-loc'"
            [multiple]="true"
            [ngModel]="locationOptions()"
            (ngModelChange)="setLocations($event)"
            [suggestions]="suggestions()"
            optionLabel="name"
            dataKey="id"
            [forceSelection]="true"
            [dropdown]="true"
            [minLength]="0"
            (completeMethod)="searchLocations($event)"
            [placeholder]="'common.any' | t"
            appendTo="body"
            [fluid]="true"
          />
        </div>
        <div class="field">
          <label [for]="idPrefix() + '-tags'">{{ 'admin.scope.tags' | t }}</label>
          <p-multiselect
            [inputId]="idPrefix() + '-tags'"
            [options]="catalog.tags()"
            optionLabel="name"
            optionValue="name"
            [ngModel]="current().tags"
            (ngModelChange)="patch('tags', $event)"
            display="chip"
            [filter]="true"
            [placeholder]="'common.any' | t"
            appendTo="body"
            [fluid]="true"
          />
        </div>
      </div>
    </fieldset>
  `,
})
export class ScopeEditorComponent implements OnInit {
  protected readonly catalog = inject(Catalog);
  private readonly assets = inject(AssetsApi);
  private readonly refs = inject(RefCache);

  readonly value = model<Scope | null>(null);
  readonly idPrefix = input('scope');
  readonly legend = input('');

  protected readonly current = computed(() => this.value() ?? emptyScope());
  protected readonly suggestions = signal<LocationOption[]>([]);
  private readonly names = signal<Record<string, string>>({});

  protected readonly typeOptions = computed(() =>
    this.catalog
      .types()
      .map((t) => ({ value: t.key, label: `${t.name} (${t.key})` }))
      .sort((a, b) => a.label.localeCompare(b.label)),
  );

  protected readonly locationOptions = computed<LocationOption[]>(() => {
    const names = this.names();
    return this.current().locations.map((id) => ({ id, name: names[id] ?? id }));
  });

  ngOnInit(): void {
    void this.catalog.loadTypes().catch(() => undefined);
    void this.catalog.loadOrgUnits().catch(() => undefined);
    void this.catalog.loadTags().catch(() => undefined);
    for (const id of this.current().locations) {
      void this.refs.assetName(id).then((name) => this.names.update((n) => ({ ...n, [id]: name })));
    }
  }

  protected patch(key: keyof Scope, values: string[] | null): void {
    this.value.set(normalizeScope({ ...this.current(), [key]: values ?? [] }));
  }

  protected setLocations(options: LocationOption[] | null): void {
    const list = options ?? [];
    this.names.update((n) => ({ ...n, ...Object.fromEntries(list.map((o) => [o.id, o.name])) }));
    this.patch(
      'locations',
      list.map((o) => o.id),
    );
  }

  protected async searchLocations(event: AutoCompleteCompleteEvent): Promise<void> {
    try {
      const res = await this.assets.list(
        { type: 'location', q: event.query?.trim() || null, sort: 'name', limit: 20 },
        { silent: true },
      );
      this.suggestions.set(res.items.map((a) => ({ id: a.id, name: a.name })));
    } catch {
      this.suggestions.set([]);
    }
  }
}
