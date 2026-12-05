import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { AdminApi } from '../../api/admin.api';
import { OidcPreset } from '../../api/models';
import { I18n } from '../../core/i18n/i18n.service';
import { AuthSourceFormComponent } from './auth-source-form.component';

/** Protected members used by the template. */
interface Form {
  draft: { id: string; name: string; preset: OidcPreset; tenant: string; issuer: string; client_id: string };
  applyPreset(preset: OidcPreset): void;
  tenantChanged(): void;
  save(): Promise<void>;
  errors(): Record<string, string>;
}

describe('AuthSourceFormComponent validation', () => {
  let fixture: ComponentFixture<AuthSourceFormComponent>;
  let form: Form;
  const createAuthSource = vi.fn();
  const el = () => fixture.nativeElement as HTMLElement;

  beforeEach(async () => {
    createAuthSource.mockReset().mockImplementation((body: unknown) => Promise.resolve(body));
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        MessageService,
        { provide: AdminApi, useValue: { roles: () => Promise.resolve({ items: [] }), createAuthSource } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    fixture = TestBed.createComponent(AuthSourceFormComponent);
    form = fixture.componentInstance as unknown as Form;
    await fixture.whenStable();
  });

  async function entra(tenant: string): Promise<void> {
    form.draft.preset = 'entra';
    form.applyPreset('entra');
    form.draft.tenant = tenant;
    form.tenantChanged();
    form.draft.client_id = 'app-id';
    await form.save();
    await fixture.whenStable();
  }

  it('requires the Directory (tenant) ID as a GUID for Entra and rejects a domain', async () => {
    await entra('contoso.onmicrosoft.com');
    expect(createAuthSource).not.toHaveBeenCalled();
    expect(form.errors()['tenant']).toContain('as a GUID');
    expect(el().querySelector('#as-tenant-help')!.textContent).toContain('as a GUID');
    expect(el().querySelector('label[for="as-tenant"]')!.textContent).toContain('Directory (tenant) ID');
  });

  it('builds the issuer from the tenant GUID', async () => {
    await entra('3f2504e0-4f89-11d3-9a0c-0305e82c3301');
    expect(form.errors()).toEqual({});
    expect(createAuthSource).toHaveBeenCalledWith(
      expect.objectContaining({
        id: 'microsoft-entra-id',
        preset: 'entra',
        issuer: 'https://login.microsoftonline.com/3f2504e0-4f89-11d3-9a0c-0305e82c3301/v2.0',
      }),
      { silent: true },
    );
  });

  it('explains where to find the tenant GUID', () => {
    form.draft.preset = 'entra';
    fixture.changeDetectorRef.markForCheck();
    fixture.detectChanges();
    expect(el().querySelector('#as-tenant-help')!.textContent).toContain('overview page of the app registration');
  });

  it('accepts "_" and "-" in the identifier like the server, but not a leading digit', async () => {
    form.draft.name = 'Corp SSO';
    form.draft.issuer = 'https://sso.example.org/realms/corp';
    form.draft.client_id = 'assetra';
    form.draft.id = 'corp_sso-1';
    await form.save();
    expect(form.errors()['id']).toBeUndefined();
    form.draft.id = '1corp';
    await form.save();
    expect(form.errors()['id']).toContain('starting with a letter');
  });
});
