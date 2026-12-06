import { inject } from '@angular/core';
import { CanActivateFn, Router, Routes } from '@angular/router';
import { permissionGuard } from '../../core/auth/guards';
import { Session } from '../../core/auth/session.service';

/** Admin pages in menu order with the permission each requires. */
export const ADMIN_PAGES: { path: string; permission: string }[] = [
  { path: 'settings', permission: 'admin.auth:manage' },
  { path: 'auth-sources', permission: 'admin.auth:manage' },
  { path: 'roles', permission: 'admin.roles:manage' },
  { path: 'users', permission: 'admin.users:manage' },
  { path: 'service-accounts', permission: 'admin.users:manage' },
  { path: 'organisation', permission: 'org:write' },
  { path: 'modules', permission: 'admin.modules:manage' },
  { path: 'audit', permission: 'audit:read' },
  { path: 'jobs', permission: 'admin.jobs:read' },
];

/** `/admin` → first admin page the principal may open (or `/forbidden`). */
export const adminHomeGuard: CanActivateFn = async () => {
  const session = inject(Session);
  const router = inject(Router);
  await session.ensureLoaded();
  const page = ADMIN_PAGES.find((p) => session.has(p.permission));
  return router.createUrlTree(page ? ['/admin', page.path] : ['/forbidden']);
};

export const ADMIN_ROUTES: Routes = [
  { path: '', pathMatch: 'full', canActivate: [adminHomeGuard], children: [] },
  {
    path: 'settings',
    title: 'Settings · Assetra',
    canActivate: [permissionGuard],
    data: { permissions: ['admin.auth:manage'] },
    loadComponent: () => import('./settings.page').then((m) => m.SettingsPage),
  },
  {
    path: 'auth-sources',
    title: 'Auth sources · Assetra',
    canActivate: [permissionGuard],
    data: { permissions: ['admin.auth:manage'] },
    loadComponent: () => import('./auth-sources.page').then((m) => m.AuthSourcesPage),
  },
  {
    path: 'roles',
    title: 'Roles · Assetra',
    canActivate: [permissionGuard],
    data: { permissions: ['admin.roles:manage'] },
    loadComponent: () => import('./roles.page').then((m) => m.RolesPage),
  },
  {
    path: 'users',
    title: 'Users · Assetra',
    canActivate: [permissionGuard],
    data: { permissions: ['admin.users:manage'] },
    loadComponent: () => import('./users.page').then((m) => m.UsersPage),
  },
  {
    path: 'service-accounts',
    title: 'Service accounts · Assetra',
    canActivate: [permissionGuard],
    data: { permissions: ['admin.users:manage'] },
    loadComponent: () => import('./service-accounts.page').then((m) => m.ServiceAccountsPage),
  },
  {
    path: 'organisation',
    title: 'Organisation · Assetra',
    canActivate: [permissionGuard],
    data: { permissions: ['org:write'] },
    loadComponent: () => import('./organisation.page').then((m) => m.OrganisationPage),
  },
  {
    path: 'modules',
    title: 'Modules · Assetra',
    canActivate: [permissionGuard],
    data: { permissions: ['admin.modules:manage'] },
    loadComponent: () => import('./modules.page').then((m) => m.ModulesPage),
  },
  {
    path: 'audit',
    title: 'Audit log · Assetra',
    canActivate: [permissionGuard],
    data: { permissions: ['audit:read'] },
    loadComponent: () => import('./audit.page').then((m) => m.AuditPage),
  },
  {
    path: 'jobs',
    title: 'Jobs · Assetra',
    canActivate: [permissionGuard],
    data: { permissions: ['admin.jobs:read'] },
    loadComponent: () => import('./jobs.page').then((m) => m.JobsPage),
  },
];
