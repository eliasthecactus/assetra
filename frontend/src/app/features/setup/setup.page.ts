import { Component, computed, ElementRef, inject, OnInit, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { PasswordModule } from 'primeng/password';
import { AuthApi, SetupApi } from '../../api/auth.api';
import { AuthSourceAdmin, ModuleInfo, TotpEnrolment } from '../../api/models';
import { Session } from '../../core/auth/session.service';
import { I18n, LANGS, TranslatePipe } from '../../core/i18n/i18n.service';
import { fieldErrors, problemMessage, problemOf } from '../../core/problem';
import { CopyButtonComponent } from '../../ui/copy/copy-button.component';
import { QrCodeComponent } from '../../ui/qr/qr-code.component';
import { AuthSourceFormComponent } from '../admin/auth-source-form.component';

export type SetupStep = 'loading' | 'token' | 'admin' | 'totp' | 'signin' | 'configure' | 'oidc' | 'done' | 'locked';

const STEPS: { step: SetupStep; label: string }[] = [
  { step: 'token', label: 'setup.steps.token' },
  { step: 'admin', label: 'setup.steps.admin' },
  { step: 'totp', label: 'setup.steps.totp' },
  { step: 'configure', label: 'setup.steps.configure' },
  { step: 'oidc', label: 'setup.steps.oidc' },
  { step: 'done', label: 'setup.steps.done' },
];

export const MIN_PASSWORD = 12;

/** Module id of a dependency spec such as `assets-it>=1.0`. */
export function dependencyId(spec: string): string {
  return spec.split(/[<>=!~\s]/)[0].trim();
}

/** Selected modules plus all their (transitive) dependencies that exist in `modules`. */
export function withDependencies(selected: Iterable<string>, modules: ModuleInfo[]): Set<string> {
  const byId = new Map(modules.map((m) => [m.id, m]));
  const out = new Set<string>();
  const visit = (id: string) => {
    if (out.has(id) || !byId.has(id)) return;
    out.add(id);
    for (const dep of byId.get(id)!.depends_on) visit(dependencyId(dep));
  };
  for (const id of selected) visit(id);
  return out;
}

/** Selected modules minus `removed` and everything that (transitively) depends on it. */
export function withoutDependants(selected: Iterable<string>, removed: string, modules: ModuleInfo[]): Set<string> {
  const out = new Set(selected);
  const drop = (id: string) => {
    out.delete(id);
    for (const m of modules) {
      if (out.has(m.id) && m.depends_on.some((d) => dependencyId(d) === id)) drop(m.id);
    }
  };
  drop(removed);
  return out;
}

/**
 * First-start wizard: setup token → local admin (password ≥ 12) → TOTP enrolment →
 * base URL and modules → optional first OIDC source → complete (locks setup forever).
 */
@Component({
  selector: 'app-setup-page',
  imports: [
    FormsModule,
    RouterLink,
    ButtonModule,
    CheckboxModule,
    InputTextModule,
    MessageModule,
    PasswordModule,
    TranslatePipe,
    CopyButtonComponent,
    QrCodeComponent,
    AuthSourceFormComponent,
  ],
  templateUrl: './setup.page.html',
  styles: `
    .totp {
      display: flex;
      gap: 1.25rem;
      flex-wrap: wrap;
      align-items: flex-start;
    }
    .module {
      display: flex;
      gap: 0.6rem;
      align-items: flex-start;
      padding: 0.5rem 0;
      border-bottom: 1px solid var(--p-content-border-color);
      label {
        font-weight: 600;
      }
    }
    .module-text {
      display: flex;
      flex-direction: column;
      gap: 0.15rem;
    }
    .modules {
      list-style: none;
      margin: 0;
      padding: 0;
    }
    .secret {
      letter-spacing: 0.08em;
    }
  `,
})
export class SetupPage implements OnInit {
  private readonly setupApi = inject(SetupApi);
  private readonly authApi = inject(AuthApi);
  private readonly session = inject(Session);
  private readonly router = inject(Router);
  private readonly toast = inject(MessageService);
  protected readonly i18n = inject(I18n);

  protected readonly langs = LANGS;
  protected readonly steps = STEPS;
  protected readonly minPassword = MIN_PASSWORD;
  protected readonly step = signal<SetupStep>('loading');
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly errors = signal<Record<string, string>>({});
  protected readonly enrolment = signal<TotpEnrolment | null>(null);
  protected readonly modules = signal<ModuleInfo[]>([]);
  protected readonly selected = signal<Set<string>>(new Set());
  protected readonly sources = signal<AuthSourceAdmin[]>([]);
  protected readonly addingSource = signal(false);

  private readonly heading = viewChild<ElementRef<HTMLElement>>('heading');

  protected token = '';
  protected username = 'admin';
  protected displayName = '';
  protected email = '';
  protected password = '';
  protected passwordRepeat = '';
  protected code = '';
  protected baseUrl = '';
  protected signinUser = '';
  protected signinPassword = '';
  protected signinCode = '';

  protected readonly stepIndex = computed(() => {
    const s = this.step();
    const key = s === 'signin' ? 'configure' : s;
    return STEPS.findIndex((x) => x.step === key);
  });

  protected readonly formattedSecret = computed(() => (this.enrolment()?.secret ?? '').replace(/(.{4})/g, '$1 ').trim());

  ngOnInit(): void {
    void this.init();
  }

  private async init(): Promise<void> {
    this.step.set('loading');
    try {
      const status = await this.setupApi.status();
      if (!status.required || status.stage === 'done') {
        this.session.markSetupDone();
        this.go('locked');
        return;
      }
      if (status.stage === 'configure') {
        const me = await this.session.ensureLoaded(true);
        if (me) await this.loadConfig();
        else this.go('signin');
        return;
      }
      this.go('token');
    } catch {
      // 410 gone: setup completed and locked.
      this.session.markSetupDone();
      this.go('locked');
    }
  }

  protected go(step: SetupStep): void {
    this.step.set(step);
    this.error.set(null);
    this.errors.set({});
    // Move focus to the new step's heading for screen reader and keyboard users.
    queueMicrotask(() => this.heading()?.nativeElement.focus());
  }

  protected tokenNext(): void {
    this.token = this.token.trim();
    if (!this.token) {
      this.errors.set({ setup_token: this.i18n.t('validation.required') });
      return;
    }
    this.go('admin');
  }

  protected passwordError(): string | null {
    if (this.password && this.password.length < MIN_PASSWORD) return this.i18n.t('setup.passwordTooShort', { n: MIN_PASSWORD });
    if (this.passwordRepeat && this.password !== this.passwordRepeat) return this.i18n.t('setup.passwordMismatch');
    return null;
  }

  protected async createAdmin(): Promise<void> {
    const errs: Record<string, string> = {};
    if (!this.username.trim()) errs['username'] = this.i18n.t('validation.required');
    if (!this.displayName.trim()) errs['display_name'] = this.i18n.t('validation.required');
    if (this.password.length < MIN_PASSWORD) errs['password'] = this.i18n.t('setup.passwordTooShort', { n: MIN_PASSWORD });
    else if (this.password !== this.passwordRepeat) errs['password_repeat'] = this.i18n.t('setup.passwordMismatch');
    this.errors.set(errs);
    if (Object.keys(errs).length) return;

    this.busy.set(true);
    this.error.set(null);
    try {
      const enrolment = await this.setupApi.createAdmin({
        setup_token: this.token,
        username: this.username.trim(),
        display_name: this.displayName.trim(),
        email: this.email.trim() || null,
        password: this.password,
      });
      this.enrolment.set(enrolment);
      this.code = '';
      this.go('totp');
    } catch (err) {
      const p = problemOf(err);
      if (p?.status === 401) {
        this.go('token');
        this.errors.set({ setup_token: this.i18n.t('setup.invalidToken') });
      } else if (p?.status === 429) {
        this.error.set(this.i18n.t('setup.tooManyAttempts'));
      } else if (p?.status === 410) {
        this.go('locked');
      } else {
        this.errors.set(fieldErrors(p));
        this.error.set(problemMessage(p) || p?.title || this.i18n.t('errors.generic'));
      }
    } finally {
      this.busy.set(false);
    }
  }

  protected async verify(): Promise<void> {
    const code = this.code.replace(/\s/g, '');
    if (!/^\d{6,8}$/.test(code)) {
      this.errors.set({ code: this.i18n.t('setup.codeFormat') });
      return;
    }
    this.busy.set(true);
    this.error.set(null);
    try {
      const me = await this.setupApi.verifyAdmin(this.token, code);
      this.password = '';
      this.passwordRepeat = '';
      await this.session.signedIn(me);
      await this.loadConfig();
    } catch (err) {
      const p = problemOf(err);
      this.code = '';
      if (p?.status === 422) this.errors.set({ code: this.i18n.t('setup.codeInvalid') });
      else if (p?.status === 401) {
        this.go('token');
        this.errors.set({ setup_token: this.i18n.t('setup.invalidToken') });
      } else this.error.set(problemMessage(p) || p?.title || this.i18n.t('errors.generic'));
    } finally {
      this.busy.set(false);
    }
  }

  protected async signIn(): Promise<void> {
    this.busy.set(true);
    this.error.set(null);
    try {
      const me = await this.authApi.login(this.signinUser.trim(), this.signinPassword, this.signinCode.replace(/\s/g, ''));
      this.signinPassword = '';
      this.signinCode = '';
      await this.session.signedIn(me);
      await this.loadConfig();
    } catch (err) {
      const p = problemOf(err);
      this.signinCode = '';
      this.error.set(this.i18n.t(p?.status === 429 ? 'login.locked' : 'login.failed'));
    } finally {
      this.busy.set(false);
    }
  }

  private async loadConfig(): Promise<void> {
    try {
      const cfg = await this.setupApi.config();
      this.baseUrl = cfg.base_url || globalThis.location.origin;
      this.modules.set(cfg.modules);
      this.selected.set(new Set(cfg.modules.filter((m) => m.enabled).map((m) => m.id)));
      this.go('configure');
    } catch (err) {
      const p = problemOf(err);
      if (p?.status === 401 || p?.status === 403) this.go('signin');
      else if (p?.status === 410) this.go('locked');
      else {
        this.go('configure');
        this.error.set(this.i18n.t('errors.loadFailed'));
      }
    }
  }

  protected isSelected(id: string): boolean {
    return this.selected().has(id);
  }

  protected toggleModule(id: string, on: boolean): void {
    this.selected.set(
      on ? withDependencies([...this.selected(), id], this.modules()) : withoutDependants(this.selected(), id, this.modules()),
    );
  }

  protected depNames(m: ModuleInfo): string {
    const names = new Map(this.modules().map((x) => [x.id, x.name]));
    return m.depends_on
      .map(dependencyId)
      .filter((id) => names.has(id))
      .map((id) => names.get(id))
      .join(', ');
  }

  protected async saveConfig(): Promise<void> {
    const url = this.baseUrl.trim().replace(/\/+$/, '');
    if (!/^https?:\/\/[^/\s]+/i.test(url)) {
      this.errors.set({ base_url: this.i18n.t('validation.url') });
      return;
    }
    this.busy.set(true);
    this.error.set(null);
    try {
      const cfg = await this.setupApi.saveConfig(url, [...this.selected()]);
      this.modules.set(cfg.modules);
      await this.session.reloadModules();
      this.go('oidc');
    } catch (err) {
      const p = problemOf(err);
      this.errors.set(fieldErrors(p));
      this.error.set(problemMessage(p) || p?.title || this.i18n.t('errors.generic'));
    } finally {
      this.busy.set(false);
    }
  }

  protected sourceSaved(source: AuthSourceAdmin): void {
    this.sources.update((list) => [...list.filter((s) => s.id !== source.id), source]);
    this.addingSource.set(false);
    this.toast.add({ severity: 'success', summary: this.i18n.t('setup.sourceAdded', { name: source.name }), life: 4000 });
  }

  protected async complete(): Promise<void> {
    this.busy.set(true);
    this.error.set(null);
    try {
      await this.setupApi.complete();
      this.session.markSetupDone();
      await this.session.ensureLoaded(true);
      this.go('done');
    } catch (err) {
      const p = problemOf(err);
      this.error.set(problemMessage(p) || p?.title || this.i18n.t('errors.generic'));
    } finally {
      this.busy.set(false);
    }
  }

  protected async finish(): Promise<void> {
    await this.router.navigateByUrl('/assets');
  }
}
