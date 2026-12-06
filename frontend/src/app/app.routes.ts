import { Routes } from '@angular/router';
import { anonymousGuard, authGuard, permissionGuard } from './core/auth/guards';

export const routes: Routes = [
  {
    path: 'setup',
    title: 'Setup · Assetra',
    loadComponent: () => import('./features/setup/setup.page').then((m) => m.SetupPage),
  },
  {
    path: 'login',
    title: 'Sign in · Assetra',
    canActivate: [anonymousGuard],
    loadComponent: () => import('./features/login/login.page').then((m) => m.LoginPage),
  },
  {
    path: '',
    canActivate: [authGuard],
    loadComponent: () => import('./ui/shell/shell.component').then((m) => m.ShellComponent),
    children: [
      { path: '', pathMatch: 'full', redirectTo: 'assets' },
      {
        path: 'assets',
        canActivate: [permissionGuard],
        data: { permissions: ['assets:read'] },
        loadChildren: () => import('./features/assets/assets.routes').then((m) => m.ASSET_ROUTES),
      },
      {
        path: 'types',
        title: 'Types · Assetra',
        canActivate: [permissionGuard],
        data: { permissions: ['types:read'] },
        loadComponent: () => import('./features/types/type-designer.page').then((m) => m.TypeDesignerPage),
      },
      {
        path: 'import',
        title: 'Import · Assetra',
        canActivate: [permissionGuard],
        data: { permissions: ['assets:import'] },
        loadComponent: () => import('./features/import/import-wizard.page').then((m) => m.ImportWizardPage),
      },
      {
        path: 'connectors',
        canActivate: [permissionGuard],
        data: { permissions: ['connectors:read'] },
        loadChildren: () => import('./features/connectors/connectors.routes').then((m) => m.CONNECTOR_ROUTES),
      },
      {
        path: 'isms',
        canActivate: [permissionGuard],
        data: { permissions: ['isms:read'], module: 'isms' },
        children: [
          {
            path: '',
            pathMatch: 'full',
            title: 'ISMS · Assetra',
            loadComponent: () => import('./features/isms/isms-overview.page').then((m) => m.IsmsOverviewPage),
          },
          {
            path: 'approvals',
            title: 'ISMS approvals · Assetra',
            loadComponent: () => import('./features/isms/isms-approvals.page').then((m) => m.IsmsApprovalsPage),
          },
        ],
      },
      {
        path: 'admin',
        loadChildren: () => import('./features/admin/admin.routes').then((m) => m.ADMIN_ROUTES),
      },
      {
        path: 'profile',
        title: 'Profile · Assetra',
        loadComponent: () => import('./features/profile/profile.page').then((m) => m.ProfilePage),
      },
      {
        path: 'forbidden',
        loadComponent: () => import('./ui/status/status.page').then((m) => m.ForbiddenPage),
      },
      {
        path: 'not-found',
        loadComponent: () => import('./ui/status/status.page').then((m) => m.NotFoundPage),
      },
      {
        path: '**',
        loadComponent: () => import('./ui/status/status.page').then((m) => m.NotFoundPage),
      },
    ],
  },
];
