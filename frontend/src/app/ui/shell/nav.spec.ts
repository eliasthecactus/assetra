import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ModuleInfo } from '../../api/models';
import { Session } from '../../core/auth/session.service';
import { I18n } from '../../core/i18n/i18n.service';
import { ReviewCount } from '../../features/connectors/review-count.service';
import { moduleLabelKey, Navigation } from './nav';

const isms = (enabled: boolean, menu: ModuleInfo['ui']['menu']): ModuleInfo => ({
  id: 'isms',
  name: 'ISMS',
  version: '1.0.0',
  description: '',
  depends_on: [],
  default_enabled: true,
  enabled,
  ui: { menu },
});

describe('Navigation module entries', () => {
  const modules = signal<ModuleInfo[]>([]);
  const perms = signal(new Set<string>(['isms:read']));
  const items = () => TestBed.inject(Navigation).items().filter((i) => i.section === 'modules');

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: Session, useValue: { modules, loggedIn: () => false, has: (...p: string[]) => p.every((x) => perms().has(x)) } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    perms.set(new Set(['isms:read']));
  });

  it('derives label keys per route', () => {
    expect(moduleLabelKey('isms', '/isms')).toBe('modules.isms.menu');
    expect(moduleLabelKey('isms', '/isms/approvals')).toBe('modules.isms.approvals');
  });

  it('adds the ISMS approvals page below the module entry; the parent is only active on its exact route', () => {
    modules.set([isms(true, [{ label: 'ISMS', route: '/isms', icon: 'shield', permission: 'isms:read' }])]);
    expect(items().map((i) => [i.label, i.route, !!i.exact])).toEqual([
      ['ISMS', '/isms', true],
      ['ISMS approvals', '/isms/approvals', false],
    ]);
  });

  it('does not duplicate an approvals entry the manifest already lists', () => {
    modules.set([
      isms(true, [
        { label: 'ISMS', route: '/isms', icon: 'shield', permission: 'isms:read' },
        { label: 'Approvals', route: '/isms/approvals', icon: 'check', permission: 'isms:read' },
      ]),
    ]);
    expect(items().filter((i) => i.route === '/isms/approvals')).toHaveLength(1);
  });

  it('shows nothing for a disabled module or without isms:read', () => {
    modules.set([isms(false, [{ label: 'ISMS', route: '/isms', icon: 'shield', permission: 'isms:read' }])]);
    expect(items()).toEqual([]);
    modules.set([isms(true, [{ label: 'ISMS', route: '/isms', icon: 'shield', permission: 'isms:read' }])]);
    perms.set(new Set());
    expect(items()).toEqual([]);
  });
});

describe('Navigation connector and jobs entries (1.2)', () => {
  const perms = signal(new Set<string>());
  const open = signal(0);
  const routes = () =>
    TestBed.inject(Navigation)
      .items()
      .filter((i) => ['/connectors', '/connectors/review', '/admin/jobs'].includes(i.route))
      .map((i) => [i.label, i.route, i.section, i.badge ?? null]);

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: Session, useValue: { modules: signal([]), loggedIn: () => false, has: (...p: string[]) => p.every((x) => perms().has(x)) } },
        { provide: ReviewCount, useValue: { open, refresh: () => undefined } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    perms.set(new Set());
    open.set(0);
  });

  it('hides the entries without permissions', () => {
    expect(routes()).toEqual([]);
  });

  it('shows connectors and the review queue with connectors:read, the open count as badge', () => {
    perms.set(new Set(['connectors:read']));
    open.set(4);
    expect(routes()).toEqual([
      ['Connectors', '/connectors', 'main', null],
      ['Review queue', '/connectors/review', 'main', 4],
    ]);
  });

  it('shows jobs in the admin section with admin.jobs:read', () => {
    perms.set(new Set(['admin.jobs:read']));
    expect(routes()).toEqual([['Jobs', '/admin/jobs', 'admin', null]]);
  });
});
