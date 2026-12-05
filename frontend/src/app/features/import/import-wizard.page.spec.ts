import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { ImportApi, ImportRequest } from '../../api/directory.api';
import { AssetType, ImportResult } from '../../api/models';
import { TypesApi } from '../../api/types.api';
import { I18n } from '../../core/i18n/i18n.service';
import { ImportWizardPage } from './import-wizard.page';

const laptop: AssetType = {
  key: 'laptop',
  name: 'Laptop',
  description: '',
  icon: 'desktop',
  parent_key: null,
  module: 'assets_it',
  is_abstract: false,
  version: 1,
  fields: {},
  custom_fields: {},
  effective_fields: [{ name: 'serial_number', type: 'string', unique: true, inherited_from: 'laptop', custom: false }],
  statuses: [],
  lineage: ['laptop'],
  subtypes: [],
  editable: false,
  enabled: true,
  asset_count: 0,
};

const RESULT: ImportResult = { dry_run: true, total: 1, created: 0, updated: 1, unchanged: 0, failed: 0, errors: [], preview: [] };

/** Protected members used by the template. */
interface Wizard {
  load(file: File): Promise<void>;
  selectType(key: string): void;
  setMode(mode: 'create' | 'upsert'): void;
  setMatchOn(value: string): void;
  setTarget(column: string, target: string | null): void;
  dryRun(): Promise<void>;
  mapping(): Record<string, string>;
  targets(): { value: string; label: string }[];
  matchOnChoices(): string[];
  optionsProblem(): string | null;
  idIgnored(): boolean;
}

describe('ImportWizardPage: id as mapping target', () => {
  let fixture: ComponentFixture<ImportWizardPage>;
  let wizard: Wizard;
  const run = vi.fn<(req: ImportRequest) => Promise<ImportResult>>();

  beforeEach(async () => {
    run.mockReset().mockResolvedValue(RESULT);
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        MessageService,
        { provide: ImportApi, useValue: { run } },
        { provide: TypesApi, useValue: { list: () => Promise.resolve({ items: [laptop] }) } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    fixture = TestBed.createComponent(ImportWizardPage);
    wizard = fixture.componentInstance as unknown as Wizard;
    await fixture.whenStable();
    const csv = 'id,name,serial_number\n0190a1b2-0000-7000-8000-000000000001,web01,SN1\n';
    await wizard.load(new File([csv], 'export.csv', { type: 'text/csv' }));
    wizard.selectType('laptop');
    await fixture.whenStable();
  });

  it('offers id as a target and maps a column named id to it', () => {
    expect(wizard.targets().map((t) => t.value)).toContain('id');
    expect(wizard.targets().find((t) => t.value === 'id')!.label).toBe('ID (matches existing assets)');
    expect(wizard.mapping()).toEqual({ id: 'id', name: 'name', serial_number: 'attr.serial_number' });
    expect(wizard.matchOnChoices()).toEqual(['id', 'name', 'attr.serial_number']);
  });

  it('upserts with match_on=id and sends the id mapping', async () => {
    wizard.setMode('upsert');
    wizard.setMatchOn('id');
    expect(wizard.optionsProblem()).toBeNull();
    await wizard.dryRun();
    expect(run).toHaveBeenCalledTimes(1);
    const req = run.mock.calls[0][0];
    expect(req.mode).toBe('upsert');
    expect(req.match_on).toBe('id');
    expect(req.mapping).toEqual({ id: 'id', name: 'name', serial_number: 'attr.serial_number' });
  });

  it('needs a column mapped to id for match_on=id', () => {
    wizard.setMode('upsert');
    wizard.setMatchOn('id');
    wizard.setTarget('id', '');
    expect(wizard.optionsProblem()).toBe('import.needIdColumn');
  });

  it('skips the id column in create mode and says so', async () => {
    wizard.setMode('create');
    expect(wizard.idIgnored()).toBe(true);
    await wizard.dryRun();
    expect(run.mock.calls[0][0].mapping).toEqual({ id: '', name: 'name', serial_number: 'attr.serial_number' });
    expect(run.mock.calls[0][0].match_on).toBe('name');
  });
});
