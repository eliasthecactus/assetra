import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Router, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { ConfirmationService, MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { AssetQuery, AssetsApi } from '../../api/assets.api';
import { DirectoryApi } from '../../api/directory.api';
import { Asset, Page } from '../../api/models';
import { TypesApi } from '../../api/types.api';
import { I18n } from '../../core/i18n/i18n.service';
import { ListState } from '../../schema-ui/list-state';
import { AssetListPage } from './asset-list.page';

const asset = (id: string, name: string): Asset => ({
  id,
  type_key: 'server',
  type_name: 'Server',
  name,
  status: 'active',
  owner: null,
  org_unit: null,
  location: null,
  criticality: null,
  attributes: {},
  redacted_fields: [],
  sources: {},
  stale: false,
  tags: [],
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  created_by: null,
  updated_by: null,
  version: 1,
  deleted_at: null,
});

const page = (items: Asset[], next: string | null = null): Page<Asset> => ({ items, total: items.length, next_cursor: next });

/** The page's protected `update` used by its controls. */
interface Updatable {
  update(patch: Partial<ListState>, keepView?: boolean): void;
}

describe('AssetListPage URL sync', () => {
  let list: ReturnType<typeof vi.fn<(q: AssetQuery) => Promise<Page<Asset>>>>;
  let harness: RouterTestingHarness;
  let router: Router;

  const lastQuery = (): AssetQuery => list.mock.calls.at(-1)![0];
  const settle = async () => {
    await harness.fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    await harness.fixture.whenStable();
  };
  const el = () => harness.routeNativeElement as HTMLElement;

  async function open(url: string): Promise<AssetListPage> {
    harness = await RouterTestingHarness.create();
    const component = await harness.navigateByUrl(url, AssetListPage);
    await settle();
    return component;
  }

  beforeEach(() => {
    list = vi.fn<(q: AssetQuery) => Promise<Page<Asset>>>().mockResolvedValue(page([asset('a1', 'web01')]));
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([{ path: 'assets', component: AssetListPage }], withComponentInputBinding()),
        providePrimeNG({ theme: 'none' }),
        ConfirmationService,
        MessageService,
        { provide: AssetsApi, useValue: { list, exportUrl: (f: string) => `/api/v1/assets/export?format=${f}` } },
        {
          provide: DirectoryApi,
          useValue: {
            views: () => Promise.resolve({ items: [] }),
            orgUnits: () => Promise.resolve({ items: [] }),
            tags: () => Promise.resolve({ items: [] }),
          },
        },
        { provide: TypesApi, useValue: { list: () => Promise.resolve({ items: [] }) } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    router = TestBed.inject(Router);
  });

  it('loads the list with the filters, sort and paging from the URL', async () => {
    await open('/assets?type=server&status=active&q=web&sort=-name&limit=25&attr.os=Linux&filter=criticality%3Dhigh');
    expect(list).toHaveBeenCalledTimes(1);
    expect(lastQuery()).toMatchObject({
      type: 'server',
      status: 'active',
      q: 'web',
      sort: '-name',
      limit: 25,
      attrs: { os: 'Linux' },
      filter: 'criticality=high',
      cursor: null,
    });
    expect(el().querySelector('[data-testid="asset-link"]')!.textContent).toContain('web01');
  });

  it('writes changes into the URL and reloads from it', async () => {
    const component = (await open('/assets?type=server&view=v1')) as unknown as Updatable;
    component.update({ status: 'retired' });
    await settle();
    expect(router.url).toBe('/assets?type=server&status=retired');
    expect(list).toHaveBeenCalledTimes(2);
    expect(lastQuery()).toMatchObject({ type: 'server', status: 'retired' });

    component.update({ sort: 'updated_at', columns: ['type', 'attr.os'] }, true);
    await settle();
    expect(router.url).toBe('/assets?type=server&status=retired&sort=updated_at&cols=type,attr.os');
    expect(lastQuery().sort).toBe('updated_at');
  });

  it('does not reload when only presentation state changes', async () => {
    const component = (await open('/assets?type=server')) as unknown as Updatable;
    component.update({ columns: ['name', 'status'] }, true);
    await settle();
    expect(router.url).toBe('/assets?type=server&cols=name,status');
    expect(list).toHaveBeenCalledTimes(1);
  });

  it('debounces the search box into the q parameter', async () => {
    await open('/assets');
    const search = el().querySelector<HTMLInputElement>('[data-testid="asset-search"]')!;
    search.value = 'db';
    search.dispatchEvent(new Event('input'));
    search.value = 'db0';
    search.dispatchEvent(new Event('input'));
    await new Promise((resolve) => setTimeout(resolve, 400));
    await settle();
    expect(router.url).toBe('/assets?q=db0');
    expect(list).toHaveBeenCalledTimes(2);
    expect(lastQuery().q).toBe('db0');
  });

  it('pages forward with the cursor of the previous response', async () => {
    list.mockResolvedValueOnce(page([asset('a1', 'web01')], 'cursor-2'));
    await open('/assets?sort=name');
    list.mockResolvedValueOnce(page([asset('a2', 'web02')]));
    el().querySelector<HTMLButtonElement>('[data-testid="asset-next-page"] button')!.click();
    await settle();
    expect(lastQuery()).toMatchObject({ sort: 'name', cursor: 'cursor-2' });
    expect(el().querySelector('[data-testid="asset-link"]')!.textContent).toContain('web02');
  });

  it('passes the stale and connector filters from the URL to the API and shows the stale badge', async () => {
    list.mockResolvedValue(page([{ ...asset('a1', 'web01'), stale: true }, asset('a2', 'web02')]));
    await open('/assets?stale=true&connector=tls-internal');
    expect(lastQuery()).toMatchObject({ stale: true, connector: 'tls-internal' });
    const badges = el().querySelectorAll('[data-testid="asset-stale-badge"]');
    expect(badges.length).toBe(1);
  });

  it('writes the stale filter into the URL', async () => {
    const component = (await open('/assets')) as unknown as Updatable;
    component.update({ stale: 'false' });
    await settle();
    expect(router.url).toBe('/assets?stale=false');
    expect(lastQuery().stale).toBe(false);
  });

  it('shows a rejected filter expression next to the filter input', async () => {
    list.mockRejectedValueOnce(
      new HttpErrorResponse({
        status: 422,
        error: { type: 'https://assetra.dev/problems/invalid-filter', title: 'Invalid filter', status: 422, detail: 'unknown field "foo"' },
      }),
    );
    await open('/assets?filter=foo%3D1');
    expect(el().textContent).toContain('unknown field "foo"');
  });
});
