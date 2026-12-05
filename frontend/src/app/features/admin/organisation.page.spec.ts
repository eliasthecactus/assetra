import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ConfirmationService, MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { AdminApi } from '../../api/admin.api';
import { DirectoryApi } from '../../api/directory.api';
import { AssetType, TagInfo } from '../../api/models';
import { TypesApi } from '../../api/types.api';
import { I18n } from '../../core/i18n/i18n.service';
import { orgUnitPath, OrganisationPage } from './organisation.page';

function type(key: string, name: string): AssetType {
  return {
    key,
    name,
    description: '',
    icon: 'box',
    parent_key: null,
    module: null,
    is_abstract: false,
    version: 1,
    fields: {},
    custom_fields: {},
    effective_fields: [],
    statuses: [],
    lineage: [key],
    subtypes: [],
    editable: true,
    enabled: true,
    asset_count: 0,
  };
}

const tag = (id: string, name: string, scope: string | null): TagInfo => ({ id, name, colour: '#123456', scope, usage: 0 });

/** Protected members the template binds to. */
interface Internals {
  tag: { id: string | null; name: string; colour: string; scope: string | null };
  scopeOptions(): { value: string; label: string }[];
  saveTag(): Promise<void>;
  editTag(t: TagInfo): void;
}

describe('OrganisationPage tag scope', () => {
  let fixture: ComponentFixture<OrganisationPage>;
  let page: Internals;
  const createTag = vi.fn().mockResolvedValue(tag('t9', 'x', null));
  const updateTag = vi.fn().mockResolvedValue(tag('t1', 'x', null));
  const el = () => fixture.nativeElement as HTMLElement;

  beforeEach(async () => {
    createTag.mockClear();
    updateTag.mockClear();
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        ConfirmationService,
        MessageService,
        {
          provide: DirectoryApi,
          useValue: {
            orgUnits: () => Promise.resolve({ items: [] }),
            tags: () => Promise.resolve({ items: [tag('t1', 'pci', 'laptop'), tag('t2', 'legacy', 'gone_type'), tag('t3', 'any', null)] }),
          },
        },
        { provide: AdminApi, useValue: { createTag, updateTag } },
        { provide: TypesApi, useValue: { list: () => Promise.resolve({ items: [type('server', 'Server'), type('laptop', 'Laptop')] }) } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    fixture = TestBed.createComponent(OrganisationPage);
    page = fixture.componentInstance as unknown as Internals;
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await fixture.whenStable();
  });

  it('picks the scope from the asset types instead of free text and explains it', () => {
    expect(el().querySelector('input#tag-scope')).toBeNull();
    expect(el().querySelector('p-select[data-testid="tag-scope"]')).not.toBeNull();
    expect(page.scopeOptions()).toEqual([
      { value: 'laptop', label: 'Laptop (laptop)' },
      { value: 'server', label: 'Server (server)' },
    ]);
    expect(el().querySelector('#tag-scope-help')!.textContent).toContain('Restricts the tag to assets of this type and its subtypes');
  });

  it('shows the scope type by name in the tag list, or that the tag applies to all types', () => {
    const rows = [...el().querySelectorAll('tr')].map((r) => r.textContent ?? '');
    expect(rows.find((r) => r.includes('pci'))).toContain('Laptop (laptop)');
    expect(rows.find((r) => r.includes('any'))).toContain('All asset types');
  });

  it('sends the type key as scope, or null without one', async () => {
    page.tag = { id: null, name: 'pci', colour: '#123456', scope: 'server' };
    await page.saveTag();
    expect(createTag).toHaveBeenLastCalledWith({ name: 'pci', colour: '#123456', scope: 'server' });

    page.tag = { id: null, name: 'all', colour: '#123456', scope: null };
    await page.saveTag();
    expect(createTag).toHaveBeenLastCalledWith({ name: 'all', colour: '#123456', scope: null });
  });

  it('keeps a scope whose type is not in the catalog selectable while editing', async () => {
    page.editTag(tag('t2', 'legacy', 'gone_type'));
    expect(page.scopeOptions()[0]).toEqual({ value: 'gone_type', label: 'gone_type' });
    await page.saveTag();
    expect(updateTag).toHaveBeenCalledWith('t2', { name: 'legacy', colour: '#123456', scope: 'gone_type' });
  });
});

describe('orgUnitPath', () => {
  const units = [
    { id: 'a', name: 'IT', kind: 'department', parent_id: null },
    { id: 'b', name: 'Infra  structure', kind: 'team', parent_id: 'a' },
    { id: 'c', name: 'Loop', kind: 'team', parent_id: 'd' },
    { id: 'd', name: 'Back', kind: 'team', parent_id: 'c' },
  ];

  it('joins the names from the root with "/" like assetra.yaml', () => {
    expect(orgUnitPath(units[0], units)).toBe('IT');
    expect(orgUnitPath(units[1], units)).toBe('IT/Infra structure');
  });

  it('stops at cycles', () => {
    expect(orgUnitPath(units[2], units)).toBe('Back/Loop');
  });
});
