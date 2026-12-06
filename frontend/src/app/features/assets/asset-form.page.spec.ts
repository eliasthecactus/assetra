import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { ConfirmationService, MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { AssetsApi } from '../../api/assets.api';
import { DirectoryApi } from '../../api/directory.api';
import { Asset, AssetType, FieldProvenance } from '../../api/models';
import { Catalog } from '../../core/catalog.service';
import { I18n } from '../../core/i18n/i18n.service';
import { problem } from '../connectors/connector.fixture';
import { AssetFormPage } from './asset-form.page';

const fromConnector: FieldProvenance = {
  source: 'connector:tls-dmz',
  observed_at: '2026-12-05T10:00:05Z',
  locked: false,
  connector: { id: 'tls-dmz', name: 'DMZ certificates', kind: 'conn_tls' },
  run_id: 'run-1',
};

const type = {
  key: 'certificate',
  name: 'Certificate',
  description: '',
  icon: 'pi pi-lock',
  parent_key: null,
  module: 'conn_tls',
  is_abstract: false,
  version: 1,
  fields: {},
  custom_fields: {},
  effective_fields: [
    { name: 'serial', type: 'string', label: 'Serial', inherited_from: 'certificate', custom: false },
    { name: 'issuer', type: 'string', label: 'Issuer', inherited_from: 'certificate', custom: false },
    { name: 'note', type: 'string', label: 'Note', inherited_from: 'certificate', custom: false, source_of_truth: 'manual' },
  ],
  statuses: [],
  lineage: ['certificate'],
  subtypes: [],
  editable: false,
  enabled: true,
  asset_count: 1,
} as unknown as AssetType;

function asset(overrides: Partial<Asset> = {}): Asset {
  return {
    id: 'a1',
    type_key: 'certificate',
    type_name: 'Certificate',
    name: 'mail.example.ch',
    status: 'in_use',
    owner: null,
    org_unit: null,
    location: null,
    criticality: null,
    attributes: { serial: '01', issuer: 'Example CA', note: 'n' },
    redacted_fields: [],
    sources: {
      name: fromConnector,
      serial: fromConnector,
      issuer: { ...fromConnector, locked: true },
      note: fromConnector,
      criticality: { source: 'ui', observed_at: '2026-12-04T09:00:00Z', locked: false },
      org_unit: { ...fromConnector, connector: null },
    },
    stale: false,
    tags: [],
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-05T10:00:05Z',
    created_by: null,
    updated_by: null,
    version: 2,
    deleted_at: null,
    ...overrides,
  };
}

describe('AssetFormPage connector hints and lock after save', () => {
  let fixture: ComponentFixture<AssetFormPage>;
  let assetsApi: Record<string, ReturnType<typeof vi.fn>>;
  let toast: MessageService;
  let navigate: ReturnType<typeof vi.spyOn>;
  const el = () => fixture.nativeElement as HTMLElement;
  const q = (sel: string) => el().querySelector<HTMLElement>(sel);
  const settle = async () => {
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await fixture.whenStable();
  };

  async function render(a: Asset = asset()): Promise<void> {
    assetsApi = {
      get: vi.fn().mockResolvedValue(a),
      update: vi.fn().mockImplementation((_id: string, _v: number, patch: Partial<Asset>) => Promise.resolve({ ...a, ...patch, version: 3 })),
      locks: vi.fn().mockResolvedValue(a),
    };
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        ConfirmationService,
        MessageService,
        { provide: AssetsApi, useValue: assetsApi },
        { provide: DirectoryApi, useValue: {} },
        {
          provide: Catalog,
          useValue: {
            loadTypes: () => Promise.resolve(),
            loadOrgUnits: () => Promise.resolve(),
            loadTags: () => Promise.resolve(),
            type: (key: string | null) => (key === type.key ? type : undefined),
            concreteTypes: signal([type]),
            orgUnits: signal([]),
            tags: signal([]),
          },
        },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    toast = TestBed.inject(MessageService);
    navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    fixture = TestBed.createComponent(AssetFormPage);
    fixture.componentRef.setInput('id', a.id);
    await settle();
  }

  function tick(field: string): void {
    q(`[data-testid="lock-after-save-${field}"] input`)!.click();
  }

  function enter(id: string, value: string): void {
    const input = q(`#${id}`) as HTMLInputElement;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  async function change(id: string, value: string): Promise<void> {
    enter(id, value);
    await fixture.whenStable();
  }

  /** Sets a core form control directly (for selects that are awkward to drive in jsdom). */
  async function setCore(name: string, value: unknown): Promise<void> {
    const page = fixture.componentInstance as unknown as { form(): { controls: Record<string, { setValue(v: unknown): void }> } };
    page.form().controls[name].setValue(value);
    await fixture.whenStable();
  }

  const hint = (field: string) => q(`[data-testid="connector-hint-${field}"]`);

  async function save(): Promise<void> {
    q('[data-testid="asset-save"] button')!.click();
    await settle();
  }

  it('shows no connector hint on load', async () => {
    await render();
    expect(el().querySelector('app-connector-hint')).toBeNull();
  });

  it('warns once the user changes a field whose value a connector wrote', async () => {
    await render();
    await change('attr-serial', '02');
    expect(hint('serial')!.textContent).toContain(
      'Set by connector DMZ certificates; the next run will overwrite your change unless you lock the field.',
    );
    expect(q('#attr-serial')!.getAttribute('aria-describedby')).toContain('attr-serial-connector');
    expect(hint('name')).toBeNull();

    await change('asset-name', 'mail2.example.ch');
    expect(hint('name')!.textContent).toContain('DMZ certificates');
  });

  it('hides the hint again and drops the tick when the value is changed back', async () => {
    await render();
    await change('attr-serial', '02');
    tick('serial');
    await fixture.whenStable();
    await change('attr-serial', '01');
    expect(hint('serial')).toBeNull();

    await change('attr-serial', '03');
    expect((q('[data-testid="lock-after-save-serial"] input') as HTMLInputElement).checked).toBe(false);
    await save();
    expect(assetsApi['update']).toHaveBeenCalledWith('a1', 2, { attributes: { serial: '03' } }, { silent: true });
    expect(assetsApi['locks']).not.toHaveBeenCalled();
  });

  it('treats whitespace around the loaded name as unchanged', async () => {
    await render();
    await change('asset-name', ' mail.example.ch ');
    expect(hint('name')).toBeNull();
  });

  it('falls back to the connector id when the instance is gone', async () => {
    await render();
    await setCore('org_unit_id', 'ou-2');
    expect(hint('org_unit_id')!.textContent).toContain('tls-dmz');
  });

  it('shows no hint for locked fields, manual values or a "manual only" source of truth', async () => {
    await render();
    await change('attr-issuer', 'Other CA');
    await change('attr-note', 'changed');
    await setCore('criticality', 'high');
    await setCore('status', 'retired');
    expect(el().querySelector('app-connector-hint')).toBeNull();
  });

  it('locks the ticked fields after saving the change, with the change reason', async () => {
    await render();
    await change('attr-serial', '02');
    await change('asset-name', 'mail2.example.ch');
    tick('serial');
    tick('name');
    await change('asset-reason', 'Confirmed manually');
    await save();
    expect(assetsApi['update']).toHaveBeenCalledWith(
      'a1',
      2,
      { name: 'mail2.example.ch', attributes: { serial: '02' }, reason: 'Confirmed manually' },
      { silent: true },
    );
    expect(assetsApi['locks']).toHaveBeenCalledWith('a1', { lock: ['name', 'serial'], reason: 'Confirmed manually' }, { silent: true });
    expect(assetsApi['update'].mock.invocationCallOrder[0]).toBeLessThan(assetsApi['locks'].mock.invocationCallOrder[0]);
    expect(navigate).toHaveBeenCalledWith(['/assets', 'a1']);
  });

  it('does not lock anything when nothing is ticked', async () => {
    await render();
    await change('attr-serial', '02');
    await save();
    expect(assetsApi['update']).toHaveBeenCalled();
    expect(assetsApi['locks']).not.toHaveBeenCalled();
  });

  it('unticking removes the field again', async () => {
    await render();
    await change('attr-serial', '02');
    await setCore('org_unit_id', 'ou-2');
    tick('serial');
    await fixture.whenStable();
    tick('serial');
    tick('org_unit_id');
    await fixture.whenStable();
    await save();
    expect(assetsApi['locks']).toHaveBeenCalledWith('a1', { lock: ['org_unit_id'], reason: null }, { silent: true });
  });

  it('keeps the saved change and warns when locking fails', async () => {
    await render();
    assetsApi['locks'].mockRejectedValue(problem(403, { detail: 'Missing permission' }));
    const add = vi.spyOn(toast, 'add');
    await change('attr-serial', '02');
    tick('serial');
    await fixture.whenStable();
    await save();
    expect(assetsApi['update']).toHaveBeenCalled();
    expect(add).toHaveBeenCalledWith(
      expect.objectContaining({ severity: 'warn', summary: 'Saved, but the fields could not be locked', detail: 'Missing permission' }),
    );
    expect(navigate).toHaveBeenCalledWith(['/assets', 'a1']);
    expect(q('[data-testid="asset-form-error"]')).toBeNull();
  });
});
